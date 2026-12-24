/* Test binaries only: replace system(), device opens, ioctls and delays, and
 * redirect the NBD connection.
 * URL imports still use real curl against the fixture's local HTTP server.
 */
#define _LARGEFILE64_SOURCE
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/fs.h>
#include <linux/gpio.h>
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
int __real_access(const char *path, int mode);
int __real_usleep(useconds_t usec);

/* KVM_TEST_GPIO_DIR stands in for the GPIO character devices: a file named
 * gpiochipN there is /dev/gpiochipN, one kernel line name per text line, and
 * the file "level" holds the level ("0" or "1") every input line reads.
 * Requests, level changes and reads are appended to KVM_TEST_GPIO_LOG as
 * "request gpiochipN:L out=1", "request gpiochipN:L in", "set gpiochipN:L V"
 * and "get gpiochipN:L". An entry containing KVM_TEST_GPIO_FAIL fails. */
#define GPIO_FDS 1024
static struct { int chip; int line; } gpio_fds[GPIO_FDS];  /* chip+1, 0 = not ours */

static void gpio_reset_fd(int fd) {
    if (fd >= 0 && fd < GPIO_FDS) gpio_fds[fd].chip = 0;
}

static int gpio_chip_number(const char *path) {
    const char *dir = getenv("KVM_TEST_GPIO_DIR");
    if (!dir || !*dir || strncmp(path, "/dev/gpiochip", 13) || !path[13]) return -1;
    for (const char *p = path + 13; *p; p++)
        if (*p < '0' || *p > '9') return -1;
    return atoi(path + 13);
}

/* Copy the name of line `line` of chip `chip` into out; returns the line count. */
static int gpio_chip_lines(int chip, int line, char *out, size_t size) {
    char path[4096];
    snprintf(path, sizeof path, "%s/gpiochip%d", getenv("KVM_TEST_GPIO_DIR"), chip);
    FILE *stream = fopen(path, "r");
    if (!stream) return 0;
    char text[256];
    int count = 0;
    while (fgets(text, sizeof text, stream)) {
        text[strcspn(text, "\r\n")] = 0;
        if (count == line && out) snprintf(out, size, "%.*s", (int) size - 1, text);
        count++;
    }
    fclose(stream);
    return count;
}

/* Log one event; returns -1 with errno set when KVM_TEST_GPIO_FAIL names it. */
static int gpio_event(const char *format, int chip, int line, int value) {
    char entry[128];
    snprintf(entry, sizeof entry, format, chip, line, value);
    const char *log = getenv("KVM_TEST_GPIO_LOG");
    if (log && *log) {
        FILE *stream = fopen(log, "a");
        if (stream) { fprintf(stream, "%s\n", entry); fclose(stream); }
    }
    const char *fail = getenv("KVM_TEST_GPIO_FAIL");
    if (fail && *fail && strstr(entry, fail)) { errno = EBUSY; return -1; }
    return 0;
}

static int gpio_ioctl(int fd, unsigned long request, unsigned long arg, int *result) {
    if (fd < 0 || fd >= GPIO_FDS || !gpio_fds[fd].chip) return 0;
    if (request != GPIO_GET_CHIPINFO_IOCTL && request != GPIO_V2_GET_LINEINFO_IOCTL &&
        request != GPIO_V2_GET_LINE_IOCTL && request != GPIO_V2_LINE_SET_VALUES_IOCTL &&
        request != GPIO_V2_LINE_GET_VALUES_IOCTL)
        return 0;
    int chip = gpio_fds[fd].chip - 1, line = gpio_fds[fd].line;
    *result = -1;
    if (line < 0 && request == GPIO_GET_CHIPINFO_IOCTL) {
        struct gpiochip_info *info = (struct gpiochip_info *) arg;
        snprintf(info->name, sizeof info->name, "gpiochip%d", chip);
        snprintf(info->label, sizeof info->label, "test");
        info->lines = (unsigned) gpio_chip_lines(chip, -1, NULL, 0);
        *result = 0;
    } else if (line < 0 && request == GPIO_V2_GET_LINEINFO_IOCTL) {
        struct gpio_v2_line_info *info = (struct gpio_v2_line_info *) arg;
        memset(info->name, 0, sizeof info->name);
        if ((int) info->offset >= gpio_chip_lines(chip, (int) info->offset, info->name, sizeof info->name))
            errno = EINVAL;
        else
            *result = 0;
    } else if (line < 0 && request == GPIO_V2_GET_LINE_IOCTL) {
        struct gpio_v2_line_request *req = (struct gpio_v2_line_request *) arg;
        int offset = (int) req->offsets[0];
        int output = (req->config.flags & GPIO_V2_LINE_FLAG_OUTPUT) != 0;
        int initial = output && req->config.num_attrs == 1 &&
                      req->config.attrs[0].attr.id == GPIO_V2_LINE_ATTR_ID_OUTPUT_VALUES &&
                      (req->config.attrs[0].attr.values & 1);
        if (req->num_lines != 1 || offset >= gpio_chip_lines(chip, -1, NULL, 0)) {
            errno = EINVAL;
        } else if (gpio_event(output ? "request gpiochip%d:%d out=%d" : "request gpiochip%d:%d in",
                              chip, offset, initial) == 0) {
            int line_fd = __real_open("/dev/null", O_RDWR);
            if (line_fd >= 0 && line_fd < GPIO_FDS) {
                gpio_fds[line_fd].chip = chip + 1;
                gpio_fds[line_fd].line = offset;
                req->fd = line_fd;
                *result = 0;
            }
        }
    } else if (line >= 0 && request == GPIO_V2_LINE_SET_VALUES_IOCTL) {
        struct gpio_v2_line_values *values = (struct gpio_v2_line_values *) arg;
        *result = gpio_event("set gpiochip%d:%d %d", chip, line, (int) (values->bits & 1));
    } else if (line >= 0 && request == GPIO_V2_LINE_GET_VALUES_IOCTL) {
        struct gpio_v2_line_values *values = (struct gpio_v2_line_values *) arg;
        if (gpio_event("get gpiochip%d:%d", chip, line, 0) == 0) {
            char path[4096], level[8] = "";
            snprintf(path, sizeof path, "%s/level", getenv("KVM_TEST_GPIO_DIR"));
            FILE *stream = fopen(path, "r");
            if (stream) { if (!fgets(level, sizeof level, stream)) level[0] = 0; fclose(stream); }
            if (level[0] == '0' || level[0] == '1') {
                values->bits = level[0] == '1';
                *result = 0;
            } else {
                errno = EIO;
            }
        }
    } else {
        errno = ENOTTY;
    }
    return 1;
}

/* The server is built with _FILE_OFFSET_BITS=64, so its open() calls link to
 * open64. Both names come here; without open64 the test binary would open the
 * real /dev/hidg0 and type into whatever the board is plugged into. */
static int shim_open(int (*real)(const char *, int, ...), const char *path, int flags, mode_t mode) {
    /* KVM_TEST_HID_DIR stands in for the gadget's keyboard and mouse: hidg0 and
     * hidg1 in that directory. A missing file acts like a missing device node. */
    const char *nbd = nbd_stand_in(path);
    if (nbd) return real(nbd, flags & ~O_CREAT, 0);
    int chip = gpio_chip_number(path);
    if (chip >= 0) {
        char mapped[4096];
        snprintf(mapped, sizeof mapped, "%s/gpiochip%d", getenv("KVM_TEST_GPIO_DIR"), chip);
        int fd = real(mapped, O_RDONLY, 0);
        if (fd >= 0 && fd < GPIO_FDS) {
            gpio_fds[fd].chip = chip + 1;
            gpio_fds[fd].line = -1;
        }
        return fd;
    }
    const char *hid_dir = getenv("KVM_TEST_HID_DIR");
    if (hid_dir && (!strcmp(path, "/dev/hidg0") || !strcmp(path, "/dev/hidg1"))) {
        char mapped[4096];
        if (snprintf(mapped, sizeof mapped, "%s/%s", hid_dir, path + 5) >= (int) sizeof mapped) {
            errno = ENAMETOOLONG;
            return -1;
        }
        int fd = real(mapped, flags & ~O_CREAT, 0);
        gpio_reset_fd(fd);
        return fd;
    }
    if ((!strncmp(path, "/dev/", 5) && strcmp(path, "/dev/null") &&
         strcmp(path, "/dev/urandom") && strcmp(path, "/dev/random")) ||
        !strncmp(path, "/sys/", 5)) {
        errno = ENODEV;
        return -1;
    }
    int fd = real(path, flags, mode);
    gpio_reset_fd(fd);  /* a reused number is no longer a GPIO stand-in */
    return fd;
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
    va_list args;
    va_start(args, request);
    unsigned long arg = va_arg(args, unsigned long);
    va_end(args);
    int gpio_result;
    if (gpio_ioctl(fd, request, arg, &gpio_result)) return gpio_result;
    const char *nbd = getenv("KVM_TEST_NBD_DEVICE");
    if (nbd && *nbd) {
        int sock = __atomic_load_n(&nbd_socket, __ATOMIC_SEQ_CST);
        char byte;
        switch (request) {
        case BLKGETSIZE64: *(unsigned long long *) arg = 512; return 0;
        case NBD_SET_SOCK: __atomic_store_n(&nbd_socket, (int) arg, __ATOMIC_SEQ_CST); return 0;
        case NBD_CLEAR_SOCK: /* the kernel shuts the socket, failing what waits on it */
            if (sock >= 0) shutdown(sock, SHUT_RDWR);
            __atomic_store_n(&nbd_socket, -1, __ATOMIC_SEQ_CST);
            return 0;
        case NBD_DISCONNECT: if (sock >= 0) shutdown(sock, SHUT_RDWR); return 0;
        case NBD_DO_IT:
            /* Ask the disposable image for one sector. The regular file standing
             * in for the kernel device records what arrived, never the source. */
            if (sock >= 0 && getenv("KVM_TEST_NBD_READ_SECTOR")) {
                const unsigned char request[28] = {
                    0x25, 0x60, 0x95, 0x13, [15] = 1, [26] = 2
                };
                const unsigned char reply[16] = {0x67, 0x44, 0x66, 0x98, [15] = 1};
                unsigned char data[16 + 512];
                struct stat st;
                if (fstat(fd, &st) || !S_ISREG(st.st_mode) ||
                    send(sock, request, sizeof(request), MSG_NOSIGNAL) != sizeof(request) ||
                    recv(sock, data, sizeof(data), MSG_WAITALL) != sizeof(data) ||
                    memcmp(reply, data, sizeof(reply)) || pwrite(fd, data + 16, 512, 0) != 512)
                    return -1;
            }
            while (sock >= 0 && recv(sock, &byte, 1, 0) > 0) {}
            return 0;
        default: break;
        }
    }
    errno = ENOTTY;
    return -1;
}

/* Tests normally skip delays. KVM_TEST_USLEEP_BLOCK names a file instead: a
 * delay that starts while it exists waits in short slices until the test removes
 * it (bounded, so a broken test cannot hang the server forever). That gives the
 * concurrency tests a deterministic slow hardware action without making the
 * ordinary suite slow. */
int __wrap_usleep(useconds_t usec) {
    (void) usec;
    const char *block = getenv("KVM_TEST_USLEEP_BLOCK");
    if (block && *block && __real_access(block, F_OK) == 0) {
        for (int slice = 0; slice < 500 && __real_access(block, F_OK) == 0; ++slice)
            __real_usleep(10000);
    }
    return 0;
}

/* A flush of the stand-in NBD device is logged with the commands. While the file named by
 * KVM_TEST_NBD_FLUSH_FAIL exists it fails; while KVM_TEST_NBD_FLUSH_HANG's does, it waits as
 * one for a hung client would: until the connection is cut (bounded). */
int __real_fsync(int fd);
int __wrap_fsync(int fd) {
    const char *nbd = getenv("KVM_TEST_NBD_DEVICE");
    struct stat opened, device;
    if (!nbd || !*nbd || fstat(fd, &opened) || stat(nbd, &device) ||
        opened.st_dev != device.st_dev || opened.st_ino != device.st_ino)
        return __real_fsync(fd);
    const char *log = getenv("KVM_TEST_COMMAND_LOG");
    FILE *stream = log ? fopen(log, "a") : NULL;
    if (stream) {
        fputs("nbd flush\n", stream);
        fclose(stream);
    }
    const char *hang = getenv("KVM_TEST_NBD_FLUSH_HANG");
    if (hang && *hang && __real_access(hang, F_OK) == 0) {
        for (int slice = 0; slice < 2000 && __atomic_load_n(&nbd_socket, __ATOMIC_SEQ_CST) >= 0; ++slice)
            __real_usleep(10000);
        errno = EIO;
        return -1;
    }
    const char *fail = getenv("KVM_TEST_NBD_FLUSH_FAIL");
    if (fail && *fail && __real_access(fail, F_OK) == 0) {
        errno = EIO;
        return -1;
    }
    return __real_fsync(fd);
}

/* The disk client's NBD server listens on the fixed port 10809, which parallel
 * test runs would share. KVM_TEST_NBD_PORT names the port the test's stand-in
 * NBD server got instead, over IPv4 or IPv6; other connections are left alone. */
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
    if (port && *port && address && address->sa_family == AF_INET6 &&
        length >= (socklen_t) sizeof(struct sockaddr_in6) &&
        ntohs(((const struct sockaddr_in6 *) address)->sin6_port) == 10809) {
        struct sockaddr_in6 mapped;
        memcpy(&mapped, address, sizeof mapped);
        mapped.sin6_port = htons((unsigned short) atoi(port));
        return __real_connect(fd, (const struct sockaddr *) &mapped, sizeof mapped);
    }
    return __real_connect(fd, address, length);
}
