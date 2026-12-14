#include "upload_storage.hpp"

#include <cerrno>
#include <cstring>
#include <dirent.h>
#include <fcntl.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>

namespace {
bool temporary_name(const char *name) {
    constexpr size_t prefix_size = sizeof(".upload-") - 1;
    if (std::strlen(name) != prefix_size + 6 ||
        std::strncmp(name, ".upload-", prefix_size) != 0) return false;
    for (const char *ch = name + prefix_size; *ch; ++ch) {
        if (!((*ch >= 'a' && *ch <= 'z') || (*ch >= 'A' && *ch <= 'Z') ||
              (*ch >= '0' && *ch <= '9'))) return false;
    }
    return true;
}
}  // namespace

UploadDirectory::~UploadDirectory() {
    if (fd_ >= 0) close(fd_);  // Closing also releases the process's flock.
}

bool UploadDirectory::open(const char *path, std::string &error) {
    error.clear();
    if (fd_ >= 0) {
        error = "Upload directory is already open.";
        return false;
    }
    recovered_files_ = 0;
    const int fd = ::open(path, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (fd < 0) {
        error = std::string("Could not open upload directory: ") + std::strerror(errno);
        return false;
    }
    // Lock the directory itself: no lock file to race with, delete, or list as
    // an image. The kernel releases this lock even after SIGKILL or a crash.
    if (flock(fd, LOCK_EX | LOCK_NB) != 0) {
        error = std::string("Could not lock upload directory (it may be in use): ") +
                std::strerror(errno);
        close(fd);
        return false;
    }
    const int scan_fd = openat(fd, ".", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (scan_fd < 0) {
        error = std::string("Could not scan upload directory: ") + std::strerror(errno);
        close(fd);
        return false;
    }
    DIR *directory = fdopendir(scan_fd);
    if (directory == nullptr) {
        error = std::string("Could not scan upload directory: ") + std::strerror(errno);
        close(scan_fd);
        close(fd);
        return false;
    }
    for (;;) {
        errno = 0;
        const dirent *entry = readdir(directory);
        if (entry == nullptr) {
            if (errno != 0)
                error = std::string("Could not read upload directory: ") + std::strerror(errno);
            break;
        }
        if (!temporary_name(entry->d_name)) continue;
        struct stat st;
        if (fstatat(fd, entry->d_name, &st, AT_SYMLINK_NOFOLLOW) != 0) {
            if (errno == ENOENT) continue;
            error = std::string("Could not inspect abandoned upload: ") + std::strerror(errno);
            break;
        }
        if (!S_ISREG(st.st_mode) || st.st_uid != geteuid()) continue;
        if (unlinkat(fd, entry->d_name, 0) != 0) {
            if (errno == ENOENT) continue;
            error = std::string("Could not remove abandoned upload: ") + std::strerror(errno);
            break;
        }
        ++recovered_files_;
    }
    closedir(directory);
    if (!error.empty()) {
        close(fd);
        return false;
    }
    fd_ = fd;
    return true;
}
