#pragma once

#include <cstddef>
#include <string>

// Hold this for the server's lifetime, from before accepting connections until
// after upload cleanup. Cooperating servers cannot share an upload directory.
class UploadDirectory {
public:
    UploadDirectory() = default;
    ~UploadDirectory();
    UploadDirectory(const UploadDirectory &) = delete;
    UploadDirectory &operator=(const UploadDirectory &) = delete;

    // Lock the existing directory and remove abandoned, owned upload files.
    // Completed images, symlinks, subdirectories and unrelated files are kept.
    bool open(const char *path, std::string &error);
    size_t recovered_files() const { return recovered_files_; }

private:
    int fd_ = -1;
    size_t recovered_files_ = 0;
};
