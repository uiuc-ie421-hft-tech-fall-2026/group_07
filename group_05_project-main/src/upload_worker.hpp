#pragma once

#include <cstddef>
#include <cstdint>
#include <memory>
#include <string>

// A plain name for a file in the upload directory, the one rule for upload,
// mount and delete: it starts with a letter or digit (so never names a dotfile
// such as an in-progress ".upload-XXXXXX"), has at most 255 bytes, no "..", and
// only letters, digits, space and . _ - ( ) " characters. Uploads also need an
// .iso or .img extension.
bool upload_name_is_safe(const std::string &name);

// A valid multipart media type returns true. An empty boundary then means its
// boundary is missing or invalid; false identifies a malformed/other media type.
bool upload_parse_content_type(const std::string &value, std::string &boundary);

// Owns multipart parsing and disk I/O on one thread. The caller owns network
// events and must retain cancelled jobs until result().done before retiring them.
class UploadWorker {
public:
    struct Result {
        bool done = false;
        int status = 0;
        std::string message;
        std::string filename;
        uint64_t size = 0;
    };

    UploadWorker(const std::string &directory, const std::string &boundary,
                 uint64_t expected);
    ~UploadWorker();
    UploadWorker(const UploadWorker &) = delete;
    UploadWorker &operator=(const UploadWorker &) = delete;

    // Never waits for storage. Copies at most 64 KiB, with at most 256 KiB of
    // accepted but unprocessed input and four waiting chunks per worker.
    size_t append(const char *data, size_t size);
    bool has_capacity() const;
    Result result() const;
    void cancel();
    void join();

private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};
