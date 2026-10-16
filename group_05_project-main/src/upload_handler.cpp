#include "upload_handler.hpp"

#include <cerrno>
#include <cstdint>
#include <cstdlib>
#include <fcntl.h>
#include <map>
#include <memory>
#include <string>
#include <sys/stat.h>
#include <unistd.h>
#include <vector>

#ifndef UPLOAD_IDLE_TIMEOUT_MS
#define UPLOAD_IDLE_TIMEOUT_MS 30000
#endif

namespace {
constexpr uint64_t kMaxUploadBytes = 10ULL * 1024 * 1024 * 1024;
constexpr size_t kMaxActiveUploads = 4;
constexpr const char *kResponseHeaders =
    "Content-Type: application/json\r\nConnection: close\r\n";

struct Upload {
    int fd = -1;
    uint64_t expected = 0;
    uint64_t received = 0;
    uint64_t last_activity = 0;
    std::string filename;
    std::string temporary_path;
    std::string target_path;

    ~Upload() {
        if (fd >= 0) close(fd);
        if (!temporary_path.empty()) unlink(temporary_path.c_str());
    }
};

// Only the Mongoose event-loop thread accesses this state.
std::map<mg_connection *, std::unique_ptr<Upload>> uploads;

void end_response(mg_connection *c) {
    // Upload connections are deliberately not reused: no buffered file bytes
    // can be interpreted as another request after success or rejection.
    c->is_draining = 1;
    c->is_full = 1;
}

void fail(mg_connection *c, int status, const char *message) {
    uploads.erase(c);  // Close and remove the partial file before responding.
    mg_iobuf_del(&c->recv, 0, c->recv.len);
    mg_http_reply(c, status, kResponseHeaders,
                  "{\"status\":\"error\",\"message\":\"%s\"}\n", message);
    end_response(c);
}

void disk_error(mg_connection *c, int error) {
    MG_ERROR(("Upload disk operation failed: errno=%d", error));
    const bool full = error == ENOSPC || error == EDQUOT || error == EFBIG;
    fail(c, full ? 507 : 500,
         full ? "Insufficient storage for this image."
              : "Could not save the uploaded image.");
}

bool alphanumeric(unsigned char ch) {
    return (ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z') ||
           (ch >= '0' && ch <= '9');
}

bool valid_filename(const std::string &name) {
    if (name.empty() || name.size() > 255 || !alphanumeric(name[0]) ||
        name.find("..") != std::string::npos) return false;
    for (unsigned char ch : name) {
        if (!alphanumeric(ch) && ch != ' ' && ch != '.' && ch != '_' &&
            ch != '-') return false;
    }
    if (name.size() < 5) return false;
    const mg_str extension = mg_str_n(name.data() + name.size() - 4, 4);
    return mg_strcasecmp(extension, mg_str(".iso")) == 0 ||
           mg_strcasecmp(extension, mg_str(".img")) == 0;
}

int header_count(const mg_http_message *hm, const char *name) {
    int count = 0;
    for (const auto &header : hm->headers) {
        if (mg_strcasecmp(header.name, mg_str(name)) == 0) ++count;
    }
    return count;
}

void finish(mg_connection *c, Upload &upload) {
    // Check delayed write failures before making the image visible. Hard-link
    // publication is atomic and fails if another upload created this filename.
    if (fchmod(upload.fd, 0644) != 0 || fsync(upload.fd) != 0) {
        disk_error(c, errno);
        return;
    }
    const int fd = upload.fd;
    upload.fd = -1;
    if (close(fd) != 0) {
        disk_error(c, errno);
        return;
    }
    if (link(upload.temporary_path.c_str(), upload.target_path.c_str()) != 0) {
        const int error = errno;
        if (error == EEXIST) fail(c, 409, "An image with this filename already exists.");
        else disk_error(c, error);
        return;
    }
    // Filename validation excludes quotes, backslashes, and control bytes.
    const std::string response = "{\"status\":\"ok\",\"filename\":\"" +
        upload.filename + "\",\"size\":" + std::to_string(upload.received) + "}\n";
    uploads.erase(c);
    mg_http_reply(c, 200, kResponseHeaders, "%s", response.c_str());
    end_response(c);
}

void receive_body(mg_connection *c, Upload &upload) {
    if (c->recv.len == 0) return;
    if (c->recv.len > upload.expected - upload.received) {
        fail(c, 400, "Upload exceeds its declared Content-Length.");
        return;
    }
    size_t written = 0;
    while (written < c->recv.len) {
        const ssize_t n = write(upload.fd, c->recv.buf + written,
                                c->recv.len - written);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) {
            disk_error(c, n < 0 ? errno : EIO);
            return;
        }
        written += static_cast<size_t>(n);
    }
    upload.received += written;
    upload.last_activity = mg_millis();
    mg_iobuf_del(&c->recv, 0, written);
    if (upload.received == upload.expected) finish(c, upload);
}

void begin_upload(mg_connection *c, mg_http_message *hm, const char *directory) {
    // Copy header values before consuming them. In this vendored Mongoose,
    // changing recv.len during HTTP_HDRS detaches the full-body HTTP parser.
    const bool post = mg_strcmp(hm->method, mg_str("POST")) == 0;
    const int length_headers = header_count(hm, "Content-Length");
    const bool transfer_encoding = header_count(hm, "Transfer-Encoding") != 0;
    const mg_str *content_type = mg_http_get_header(hm, "Content-Type");
    const bool raw_body = content_type != nullptr &&
        header_count(hm, "Content-Type") == 1 &&
        mg_strcasecmp(*content_type, mg_str("application/octet-stream")) == 0;
    const mg_str *expect = mg_http_get_header(hm, "Expect");
    const bool send_continue = expect != nullptr;
    const bool valid_expect = !expect ||
        (header_count(hm, "Expect") == 1 &&
         mg_strcasecmp(*expect, mg_str("100-continue")) == 0);
    const uint64_t length = hm->body.len;
    char name[256];
    const int name_length = mg_http_get_var(&hm->query, "filename", name, sizeof(name));
    const std::string filename = name_length > 0
        ? std::string(name, static_cast<size_t>(name_length)) : "";
    const size_t headers_end = static_cast<size_t>(
        hm->body.buf - reinterpret_cast<const char *>(c->recv.buf));
    mg_iobuf_del(&c->recv, 0, headers_end);
    c->pfn = nullptr;

    if (!post) {
        fail(c, 405, "Use POST to upload an image.");
    } else if (transfer_encoding || length_headers > 1) {
        fail(c, 400, "Use one Content-Length header without Transfer-Encoding.");
    } else if (length_headers == 0) {
        fail(c, 411, "Content-Length is required.");
    } else if (length == 0) {
        fail(c, 400, "The image must not be empty.");
    } else if (length > kMaxUploadBytes) {
        fail(c, 413, "The image exceeds the 10 GiB upload limit.");
    } else if (!raw_body) {
        fail(c, 415, "Send the file body as application/octet-stream.");
    } else if (!valid_filename(filename)) {
        fail(c, 400, "Use an ISO or IMG filename starting with a letter or digit, containing only letters, digits, spaces, dots, underscores, or hyphens, without consecutive dots.");
    } else if (!valid_expect) {
        fail(c, 417, "Only Expect: 100-continue is supported.");
    } else if (uploads.size() >= kMaxActiveUploads) {
        fail(c, 503, "Too many uploads in progress. Try again shortly.");
    } else {
        auto upload = std::make_unique<Upload>();
        upload->filename = filename;
        upload->target_path = std::string(directory) + "/" + filename;
        for (const auto &entry : uploads) {
            if (entry.second->target_path == upload->target_path) {
                fail(c, 409, "An upload with this filename is already in progress.");
                return;
            }
        }
        struct stat st;
        if (lstat(upload->target_path.c_str(), &st) == 0) {
            fail(c, 409, "An image with this filename already exists.");
            return;
        }
        if (errno != ENOENT) {
            disk_error(c, errno);
            return;
        }
        std::string pattern = std::string(directory) + "/.upload-XXXXXX";
        std::vector<char> temporary(pattern.begin(), pattern.end());
        temporary.push_back('\0');
        upload->fd = mkstemp(temporary.data());
        if (upload->fd < 0) {
            disk_error(c, errno);
            return;
        }
        upload->temporary_path = temporary.data();
        if (fcntl(upload->fd, F_SETFD, FD_CLOEXEC) != 0) {
            disk_error(c, errno);
            return;
        }
        upload->expected = length;
        upload->last_activity = mg_millis();
        auto *state = upload.get();
        uploads.emplace(c, std::move(upload));
        if (send_continue) mg_printf(c, "HTTP/1.1 100 Continue\r\n\r\n");
        receive_body(c, *state);
    }
}
}  // namespace

bool upload_handle_event(mg_connection *c, int ev, void *ev_data,
                         const char *upload_dir) {
    const auto active = uploads.find(c);
    if (active != uploads.end()) {
        if (ev == MG_EV_CLOSE || ev == MG_EV_ERROR) {
            uploads.erase(active);
        } else if (ev == MG_EV_READ) {
            receive_body(c, *active->second);
        } else if (ev == MG_EV_POLL &&
                   mg_millis() - active->second->last_activity >= UPLOAD_IDLE_TIMEOUT_MS) {
            fail(c, 408, "Upload timed out waiting for file data.");
        }
        return true;
    }
    if (ev == MG_EV_HTTP_HDRS) {
        auto *hm = static_cast<mg_http_message *>(ev_data);
        if (mg_strcmp(hm->uri, mg_str("/api/upload")) == 0) {
            // HTTP_HDRS can also be emitted while closing a partial request.
            if (c->is_closing) {
                mg_iobuf_del(&c->recv, 0, c->recv.len);
                c->pfn = nullptr;
                return true;
            }
            begin_upload(c, hm, upload_dir);
            return true;
        }
    }
    return false;
}
