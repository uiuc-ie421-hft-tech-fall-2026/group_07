#include "upload_worker.hpp"

#include <algorithm>
#include <atomic>
#include <cerrno>
#include <condition_variable>
#include <cstdlib>
#include <deque>
#include <exception>
#include <fcntl.h>
#include <map>
#include <mutex>
#include <set>
#include <sys/stat.h>
#include <thread>
#include <unistd.h>
#include <utility>

#ifdef UPLOAD_TEST_IO
// Defined only by the test harness to model slow storage deterministically.
void upload_test_io_delay(bool syncing);
#endif

#ifndef UPLOAD_MAX_FILE_BYTES
#define UPLOAD_MAX_FILE_BYTES (10ULL * 1024 * 1024 * 1024)
#endif

namespace {
constexpr uint64_t kMaxUploadBytes = UPLOAD_MAX_FILE_BYTES;
constexpr size_t kMaxHeaders = 8192;
constexpr size_t kMaxInputBytes = 256 * 1024;
constexpr size_t kMaxChunkBytes = 64 * 1024;
constexpr size_t kMaxQueuedChunks = 4;

// Workers reserve names before opening files. Disk I/O never holds this mutex.
std::mutex reservations_mutex;
std::set<std::string> reservations;

struct Failure {
    int status;
    const char *message;
};

[[noreturn]] void disk_error(int error) {
    const bool full = error == ENOSPC || error == EDQUOT || error == EFBIG;
    throw Failure{full ? 507 : 500, full ? "Insufficient storage for this image."
                                       : "Could not save the uploaded image."};
}

bool alphanumeric(unsigned char ch) {
    return (ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z') ||
           (ch >= '0' && ch <= '9');
}

std::string lower(std::string value) {
    for (char &ch : value) if (ch >= 'A' && ch <= 'Z') ch += 'a' - 'A';
    return value;
}

std::string trim(const std::string &value) {
    const size_t first = value.find_first_not_of(" \t");
    if (first == std::string::npos) return "";
    return value.substr(first, value.find_last_not_of(" \t") - first + 1);
}

bool token(unsigned char ch) {
    return alphanumeric(ch) || std::string("!#$%&'*+-.^_`|~").find(ch) != std::string::npos;
}

// Parse MIME parameters with quoted-string support and no duplicate keys.
bool parameters(const std::string &text, std::string &kind,
                std::map<std::string, std::string> &values) {
    size_t pos = text.find(';');
    kind = lower(trim(text.substr(0, pos)));
    while (pos != std::string::npos && pos < text.size()) {
        ++pos;
        while (pos < text.size() && (text[pos] == ' ' || text[pos] == '\t')) ++pos;
        const size_t start = pos;
        while (pos < text.size() && token(text[pos])) ++pos;
        const std::string name = lower(text.substr(start, pos - start));
        while (pos < text.size() && (text[pos] == ' ' || text[pos] == '\t')) ++pos;
        if (name.empty() || pos == text.size() || text[pos++] != '=') return false;
        while (pos < text.size() && (text[pos] == ' ' || text[pos] == '\t')) ++pos;
        std::string value;
        if (pos < text.size() && text[pos] == '"') {
            ++pos;
            bool closed = false;
            while (pos < text.size()) {
                unsigned char ch = text[pos++];
                if (ch == '"') { closed = true; break; }
                if (ch == '\\') {
                    if (pos == text.size()) return false;
                    ch = text[pos++];
                }
                if (ch < 32 || ch == 127) return false;
                value.push_back(static_cast<char>(ch));
            }
            if (!closed) return false;
        } else {
            const size_t from = pos;
            while (pos < text.size() && token(text[pos])) ++pos;
            value = text.substr(from, pos - from);
            if (value.empty()) return false;
        }
        while (pos < text.size() && (text[pos] == ' ' || text[pos] == '\t')) ++pos;
        if (pos < text.size() && text[pos] != ';') return false;
        if (!values.emplace(name, value).second) return false;
    }
    return !kind.empty();
}

bool valid_boundary(const std::string &value) {
    if (value.empty() || value.size() > 70 || value.back() == ' ') return false;
    for (unsigned char ch : value) {
        if (!alphanumeric(ch) && std::string("'()+_,-./:=? ").find(ch) == std::string::npos)
            return false;
    }
    return true;
}

bool valid_filename(const std::string &name) {
    if (!upload_name_is_safe(name) || name.size() < 5) return false;
    const std::string ext = lower(name.substr(name.size() - 4));
    return ext == ".iso" || ext == ".img";
}
}  // namespace

bool upload_name_is_safe(const std::string &name) {
    if (name.empty() || name.size() > 255 || !alphanumeric(name[0]) ||
        name.find("..") != std::string::npos) return false;
    for (unsigned char ch : name) {
        if (!alphanumeric(ch) && std::string(" ._-()\"").find(static_cast<char>(ch)) == std::string::npos)
            return false;
    }
    return true;
}

bool upload_parse_content_type(const std::string &value, std::string &boundary) {
    boundary.clear();
    std::string kind;
    std::map<std::string, std::string> params;
    if (!parameters(value, kind, params) || kind != "multipart/form-data") return false;
    if (valid_boundary(params["boundary"])) boundary = params["boundary"];
    return true;
}

struct UploadWorker::Impl {
    enum class State { Running, Cancelled, Committing };
    enum class Phase { PartHeaders, File, End };

    mutable std::mutex mutex;
    std::condition_variable ready;
    std::deque<std::string> queue;
    // Includes queued bytes, the in-flight chunk and retained parser bytes.
    size_t outstanding_bytes = 0;
    uint64_t accepted = 0;
    Result completed;
    std::atomic<State> state{State::Running};

    // Below, only the worker thread reads or changes parser/storage state.
    const std::string directory;
    const std::string boundary;
    const uint64_t expected;
    uint64_t received = 0;
    uint64_t file_bytes = 0;
    Phase phase = Phase::PartHeaders;
    std::string pending;
    std::string filename;
    std::string temporary_path;
    std::string target_path;
    bool reserved = false;
    int fd = -1;
    std::thread thread;  // Started only after every field above is initialized.

    Impl(const std::string &dir, const std::string &delimiter, uint64_t bytes)
        : directory(dir), boundary(delimiter), expected(bytes),
          thread([this] { run(); }) {}

    void check_cancelled() const {
        if (state.load() == State::Cancelled)
            throw Failure{400, "Upload cancelled."};
    }

    void cleanup() {
        if (fd >= 0) {
            close(fd);
            fd = -1;
        }
        if (!temporary_path.empty()) {
            while (unlink(temporary_path.c_str()) != 0 && errno == EINTR) {}
            temporary_path.clear();
        }
        if (reserved) {
            std::lock_guard<std::mutex> lock(reservations_mutex);
            reservations.erase(target_path);
            reserved = false;
        }
    }

    void open_file(const std::string &headers) {
        std::map<std::string, std::string> fields;
        size_t pos = 0;
        while (pos < headers.size()) {
            const size_t end = headers.find("\r\n", pos);
            const std::string line = headers.substr(pos, end == std::string::npos ? end : end - pos);
            const size_t colon = line.find(':');
            if (colon == std::string::npos || colon == 0)
                throw Failure{400, "Malformed multipart part headers."};
            const std::string key = lower(line.substr(0, colon));
            for (unsigned char ch : key) {
                if (!token(ch)) throw Failure{400, "Malformed multipart header name."};
            }
            const std::string value = trim(line.substr(colon + 1));
            for (unsigned char ch : value) {
                if ((ch < 32 && ch != '\t') || ch == 127)
                    throw Failure{400, "Malformed multipart header value."};
            }
            if (!fields.emplace(key, value).second)
                throw Failure{400, "Duplicate multipart part header."};
            if (end == std::string::npos) break;
            pos = end + 2;
        }
        std::string kind;
        std::map<std::string, std::string> disposition;
        if (!parameters(fields["content-disposition"], kind, disposition) ||
            kind != "form-data" || disposition["name"] != "file" ||
            disposition.count("filename*") || fields.count("content-transfer-encoding") ||
            !valid_filename(disposition["filename"]))
            throw Failure{400, "Send one file field with a safe ISO or IMG filename."};
        filename = disposition["filename"];
        target_path = directory + "/" + filename;
        {
            std::lock_guard<std::mutex> lock(reservations_mutex);
            if (!reservations.insert(target_path).second)
                throw Failure{409, "An upload with this filename is already in progress."};
            reserved = true;
        }
        check_cancelled();
        struct stat st;
        if (lstat(target_path.c_str(), &st) == 0)
            throw Failure{409, "An image with this filename already exists."};
        if (errno != ENOENT) disk_error(errno);
        // Allocate the path before creating the file so an allocation failure
        // cannot leave a newly created file without a recorded cleanup path.
        temporary_path = directory + "/.upload-XXXXXX";
        fd = mkstemp(&temporary_path[0]);
        if (fd < 0) {
            const int error = errno;
            temporary_path.clear();
            disk_error(error);
        }
        if (fcntl(fd, F_SETFD, FD_CLOEXEC) != 0) disk_error(errno);
    }

    void write_data(size_t size) {
        if (size > kMaxUploadBytes - file_bytes)
            throw Failure{413, "The image exceeds the 10 GiB upload limit."};
        size_t written = 0;
        while (written < size) {
            check_cancelled();
#ifdef UPLOAD_TEST_IO
            upload_test_io_delay(false);
#endif
            check_cancelled();
            const ssize_t n = write(fd, pending.data() + written, size - written);
            if (n < 0 && errno == EINTR) continue;
            if (n <= 0) disk_error(n < 0 ? errno : EIO);
            written += static_cast<size_t>(n);
        }
        file_bytes += written;
        pending.erase(0, written);
    }

    void finish() {
        if (file_bytes == 0) throw Failure{400, "The image must not be empty."};
        check_cancelled();
#ifdef UPLOAD_TEST_IO
        upload_test_io_delay(true);
#endif
        check_cancelled();
        if (fchmod(fd, 0644) != 0 || fsync(fd) != 0) disk_error(errno);
        const int file = fd;
        fd = -1;
        if (close(file) != 0) disk_error(errno);
        // Cancellation and publication have one explicit ordering point. Never
        // hold an event-loop-visible mutex during any filesystem operation.
        State running = State::Running;
        if (!state.compare_exchange_strong(running, State::Committing))
            throw Failure{400, "Upload cancelled."};
        // Atomic no-overwrite publication, including races with other writers.
        if (link(temporary_path.c_str(), target_path.c_str()) != 0) {
            if (errno == EEXIST)
                throw Failure{409, "An image with this filename already exists."};
            disk_error(errno);
        }
    }

    void parse_body() {
        if (phase == Phase::PartHeaders) {
            const std::string opening = "--" + boundary + "\r\n";
            const size_t have = std::min(opening.size(), pending.size());
            if (pending.compare(0, have, opening, 0, have) != 0)
                throw Failure{400, "Malformed opening multipart boundary."};
            if (pending.size() < opening.size()) return;
            const size_t end = pending.find("\r\n\r\n", opening.size());
            if (end == std::string::npos) {
                // Up to three bytes may belong to an incomplete CRLFCRLF marker.
                if (pending.size() > opening.size() + kMaxHeaders + 3)
                    throw Failure{400, "Multipart part headers are too large."};
                return;
            }
            if (end - opening.size() > kMaxHeaders)
                throw Failure{400, "Multipart part headers are too large."};
            open_file(pending.substr(opening.size(), end - opening.size()));
            pending.erase(0, end + 4);
            phase = Phase::File;
        }
        if (phase == Phase::File) {
            const std::string marker = "\r\n--" + boundary;
            size_t from = 0;
            for (;;) {
                const size_t at = pending.find(marker, from);
                if (at == std::string::npos) {
                    // Retain enough bytes to recognize a delimiter split over reads.
                    const size_t keep = marker.size() + 3;
                    write_data(pending.size() > keep ? pending.size() - keep : 0);
                    return;
                }
                const size_t after = at + marker.size();
                const size_t left = pending.size() - after;
                if (left < 2) { write_data(at); return; }
                if (pending.compare(after, 2, "\r\n") == 0)
                    throw Failure{400, "Only one multipart file field is supported."};
                if (pending.compare(after, 2, "--") == 0) {
                    const bool with_crlf = left >= 4 && pending.compare(after + 2, 2, "\r\n") == 0;
                    const bool at_end = left == 2 && received == expected;
                    if (with_crlf || at_end) {
                        write_data(at);
                        pending.erase(0, marker.size() + (with_crlf ? 4 : 2));
                        phase = Phase::End;
                        break;
                    }
                    if (received < expected &&
                        (left == 2 || (left == 3 && pending[after + 2] == '\r'))) {
                        write_data(at);
                        return;
                    }
                }
                // A boundary lookalike with an invalid suffix is ordinary file data.
                from = at + 1;
            }
        }
        if (phase == Phase::End && !pending.empty())
            throw Failure{400, "Unexpected data after the closing multipart boundary."};
    }

    void run() {
        Result outcome;
        try {
            while (received < expected) {
                std::string chunk;
                {
                    std::unique_lock<std::mutex> lock(mutex);
                    ready.wait(lock, [this] {
                        return !queue.empty() || state.load() == State::Cancelled;
                    });
                    check_cancelled();
                    chunk = std::move(queue.front());
                    queue.pop_front();
                }
                const size_t before = pending.size();
                pending.append(chunk);
                received += chunk.size();
                parse_body();
                {
                    std::lock_guard<std::mutex> lock(mutex);
                    outstanding_bytes -= before + chunk.size() - pending.size();
                }
            }
            if (phase != Phase::End) throw Failure{400, "Incomplete multipart upload."};
            finish();
            outcome.status = 200;
        } catch (const Failure &failure) {
            outcome.status = failure.status;
            outcome.message = failure.message;
        } catch (const std::exception &) {
            outcome.status = 500;
            outcome.message = "Could not process the uploaded image.";
        } catch (...) {
            outcome.status = 500;
            outcome.message = "Could not process the uploaded image.";
        }
        cleanup();
        outcome.filename = std::move(filename);
        outcome.size = file_bytes;
        outcome.done = true;
        {
            std::lock_guard<std::mutex> lock(mutex);
            queue.clear();
            outstanding_bytes = 0;
            completed = std::move(outcome);
        }
    }
};

UploadWorker::UploadWorker(const std::string &directory, const std::string &boundary,
                           uint64_t expected)
    : impl_(std::make_unique<Impl>(directory, boundary, expected)) {}

UploadWorker::~UploadWorker() {
    cancel();
    join();
}

size_t UploadWorker::append(const char *data, size_t size) {
    size_t accepted = 0;
    {
        std::lock_guard<std::mutex> lock(impl_->mutex);
        if (impl_->completed.done || impl_->state.load() != Impl::State::Running ||
            impl_->queue.size() >= kMaxQueuedChunks) return 0;
        accepted = static_cast<size_t>(std::min<uint64_t>(
            std::min({size, kMaxChunkBytes, kMaxInputBytes - impl_->outstanding_bytes}),
            impl_->expected - impl_->accepted));
        if (accepted == 0) return 0;
        impl_->queue.emplace_back(data, accepted);
        impl_->outstanding_bytes += accepted;
        impl_->accepted += accepted;
    }
    impl_->ready.notify_one();
    return accepted;
}

bool UploadWorker::has_capacity() const {
    std::lock_guard<std::mutex> lock(impl_->mutex);
    return !impl_->completed.done && impl_->state.load() == Impl::State::Running &&
        impl_->outstanding_bytes < kMaxInputBytes &&
        impl_->queue.size() < kMaxQueuedChunks && impl_->accepted < impl_->expected;
}

UploadWorker::Result UploadWorker::result() const {
    std::lock_guard<std::mutex> lock(impl_->mutex);
    return impl_->completed;
}

void UploadWorker::cancel() {
    {
        // Match the wait predicate's mutex so cancellation cannot notify in
        // between its predicate check and the worker actually going to sleep.
        std::lock_guard<std::mutex> lock(impl_->mutex);
        Impl::State running = Impl::State::Running;
        impl_->state.compare_exchange_strong(running, Impl::State::Cancelled);
    }
    impl_->ready.notify_one();
}

void UploadWorker::join() {
    if (impl_->thread.joinable()) impl_->thread.join();
}
