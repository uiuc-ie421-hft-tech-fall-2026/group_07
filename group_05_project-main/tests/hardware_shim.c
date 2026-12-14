/* Test binaries only: replace system(), device opens, ioctls and delays, and
 * redirect the NBD connection.
 * URL imports still use real curl against the fixture's local HTTP server.
 */
#define _LARGEFILE64_SOURCE
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/fs.h>
#include <linux/nbd.h>
#include <netinet/in.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/types.h>
#include <sys/stat.h>
#include <unistd.h>

/* KVM_TEST_NBD_DEVICE names a 512-byte file that stands in for /dev/nbd0: it
 * opens and stats as a block device, and the NBD ioctls below act on the socket
 * the server hands over. Unset, /dev/nbd0 is missing as before. */
static const char *nbd_stand_in(const char *path) {
    const char *device = getenv("KVM_TEST_NBD_DEVICE");
    return device && *device && !strcmp(path, "/dev/nbd0") ? device : NULL;
}

int __real_open(const char *path, int flags, ...);
int __real_open64(const char *path, int flags, ...);

/* The server is built with _FILE_OFFSET_BITS=64, so its open() calls link to
 * open64. Both names come here; without open64 the test binary would open the
 * real /dev/hidg0 and type into whatever the board is plugged into. */
static int shim_open(int (*real)(const char *, int, ...), const char *path, int flags, mode_t mode) {
    /* KVM_TEST_HID_DIR stands in for the gadget's keyboard and mouse: hidg0 and
     * hidg1 in that directory. A missing file acts like a missing device node. */
    const char *nbd = nbd_stand_in(path);
    if (nbd) return real(nbd, flags & ~O_CREAT, 0);
    const char *hid_dir = getenv("KVM_TEST_HID_DIR");
    if (hid_dir && (!strcmp(path, "/dev/hidg0") || !strcmp(path, "/dev/hidg1"))) {
        char mapped[4096];
        if (snprintf(mapped, sizeof mapped, "%s/%s", hid_dir, path + 5) >= (int) sizeof mapped) {
            errno = ENAMETOOLONG;
            return -1;
        }
        return real(mapped, flags & ~O_CREAT, 0);
    }
    if ((!strncmp(path, "/dev/", 5) && strcmp(path, "/dev/null") &&
         strcmp(path, "/dev/urandom") && strcmp(path, "/dev/random")) ||
        !strncmp(path, "/sys/", 5)) {
        errno = ENODEV;
        return -1;
    }
    return real(path, flags, mode);
}

static mode_t open_mode(int flags, va_list args) {
    return (flags & O_CREAT) ? (mode_t) va_arg(args, int) : 0;
}

int __wrap_open(const char *path, int flags, ...) {
    va_list args;
    va_start(args, flags);
    mode_t mode = open_mode(flags, args);
    va_end(args);
    return shim_open(__real_open, path, flags, mode);
}

int __wrap_open64(const char *path, int flags, ...) {
    va_list args;
    va_start(args, flags);
    mode_t mode = open_mode(flags, args);
    va_end(args);
    return shim_open(__real_open64, path, flags, mode);
}

int __real_access(const char *path, int mode);

/* A test binary must see a predictable missing NBD device even when run on a
 * real Pi with /dev/nbd0. The production binary never links this shim. */
int __real_stat64(const char *path, struct stat64 *buf);
int __wrap_stat64(const char *path, struct stat64 *buf) {
    const char *nbd = nbd_stand_in(path);
    if (nbd) {
        int result = __real_stat64(nbd, buf);
        if (result == 0) buf->st_mode = S_IFBLK | 0660;
        return result;
    }
    if (!strcmp(path, "/dev/nbd0")) { errno = ENOENT; return -1; }
    return __real_stat64(path, buf);
}

/* The server checks for the gadget's UDC attribute before switching media. The
 * gadget is there unless KVM_TEST_NO_USB_GADGET is set, since system() reports
 * every gadget command as done; nothing else under /sys exists. */
int __wrap_access(const char *path, int mode) {
    if (!strncmp(path, "/sys/", 5)) {
        const char *no_gadget = getenv("KVM_TEST_NO_USB_GADGET");
        if (!strcmp(path, "/sys/kernel/config/usb_gadget/pikvm/UDC") && !(no_gadget && *no_gadget))
            return 0;
        errno = ENOENT;
        return -1;
    }
    return __real_access(path, mode);
}

int __wrap_system(const char *command) {
    if (!command) return 1;
    const char *log = getenv("KVM_TEST_COMMAND_LOG");
    if (!log) { errno = EPERM; return -1; }
    FILE *stream = fopen(log, "a");
    if (!stream) return -1;
    fprintf(stream, "%s\n", command);
    fclose(stream);
    const char *fail = getenv("KVM_TEST_FAIL_COMMAND");
    return fail && strstr(command, fail) ? 256 : 0;
}

/* With a stand-in NBD device, NBD_DO_IT serves until the NBD server closes the
 * socket or NBD_DISCONNECT shuts it, as the kernel does. */
static int nbd_socket = -1;

int __wrap_ioctl(int fd, unsigned long request, ...) {
    (void) fd;
    va_list args;
    va_start(args, request);
    unsigned long arg = va_arg(args, unsigned long);
    va_end(args);
    const char *nbd = getenv("KVM_TEST_NBD_DEVICE");
    if (nbd && *nbd) {
        int sock = __atomic_load_n(&nbd_socket, __ATOMIC_SEQ_CST);
        char byte;
        switch (request) {
        case BLKGETSIZE64: *(unsigned long long *) arg = 512; return 0;
        case NBD_SET_SOCK: __atomic_store_n(&nbd_socket, (int) arg, __ATOMIC_SEQ_CST); return 0;
        case NBD_CLEAR_SOCK: __atomic_store_n(&nbd_socket, -1, __ATOMIC_SEQ_CST); return 0;
        case NBD_DISCONNECT: if (sock >= 0) shutdown(sock, SHUT_RDWR); return 0;
        case NBD_DO_IT:
            while (sock >= 0 && recv(sock, &byte, 1, 0) > 0) {}
            return 0;
        default: break;
        }
    }
    errno = ENOTTY;
    return -1;
}

int __wrap_usleep(useconds_t usec) { (void) usec; return 0; }

/* The disk client's NBD server listens on the fixed port 10809, which parallel
 * test runs would share. KVM_TEST_NBD_PORT names the port the test's stand-in
 * NBD server got instead; other connections are left alone. */
int __real_connect(int fd, const struct sockaddr *address, socklen_t length);
int __wrap_connect(int fd, const struct sockaddr *address, socklen_t length) {
    const char *port = getenv("KVM_TEST_NBD_PORT");
    if (port && *port && address && address->sa_family == AF_INET &&
        length >= (socklen_t) sizeof(struct sockaddr_in) &&
        ntohs(((const struct sockaddr_in *) address)->sin_port) == 10809) {
        struct sockaddr_in mapped;
        memcpy(&mapped, address, sizeof mapped);
        mapped.sin_port = htons((unsigned short) atoi(port));
        return __real_connect(fd, (const struct sockaddr *) &mapped, sizeof mapped);
    }
    return __real_connect(fd, address, length);
}
