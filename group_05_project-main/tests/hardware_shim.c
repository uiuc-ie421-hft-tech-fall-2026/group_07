/* Test binaries only: replace system(), device opens, ioctls and delays.
 * URL imports still use real curl against the fixture's local HTTP server.
 */
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>
#include <unistd.h>

int __real_open(const char *path, int flags, ...);

int __wrap_open(const char *path, int flags, ...) {
    mode_t mode = 0;
    if (flags & O_CREAT) {
        va_list args;
        va_start(args, flags);
        mode = va_arg(args, int);
        va_end(args);
    }
    if ((!strncmp(path, "/dev/", 5) && strcmp(path, "/dev/null") &&
         strcmp(path, "/dev/urandom") && strcmp(path, "/dev/random")) ||
        !strncmp(path, "/sys/", 5)) {
        errno = ENODEV;
        return -1;
    }
    return __real_open(path, flags, mode);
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

int __wrap_ioctl(int fd, unsigned long request, ...) {
    (void) fd;
    (void) request;
    errno = ENOTTY;
    return -1;
}

int __wrap_usleep(useconds_t usec) { (void) usec; return 0; }
