#include "upload_handler.hpp"

#include <algorithm>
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
#ifndef UPLOAD_MAX_FILE_BYTES
#define UPLOAD_MAX_FILE_BYTES (10ULL * 1024 * 1024 * 1024)
#endif

namespace {
constexpr uint64_t kMaxUploadBytes = UPLOAD_MAX_FILE_BYTES;
constexpr uint64_t kMaxEnvelopeBytes = 64 * 1024;
constexpr size_t kMaxHeaders = 8192;
constexpr size_t kMaxActiveUploads = 4;
constexpr const char *kResponseHeaders =
    "Content-Type: application/json\r\nConnection: close\r\n";

enum class Phase { PartHeaders, File, End };

struct Upload {
    int fd = -1;
    uint64_t expected = 0;       // Entire multipart body, including its framing.
    uint64_t received = 0;
    uint64_t file_bytes = 0;
    uint64_t last_activity = 0;
    Phase phase = Phase::PartHeaders;
    UploadHooks hooks;
    std::string user = "anonymous";
    std::string directory;
    std::string boundary;
    std::string pending;         // One network chunk plus a bounded parser tail.
    std::string filename;
    std::string temporary_path;
    std::string target_path;

    ~Upload() {
        if (fd >= 0) close(fd);
        if (!temporary_path.empty()) unlink(temporary_path.c_str());
    }
};

// Accessed exclusively by the Mongoose event-loop thread.
std::map<mg_connection *, std::unique_ptr<Upload>> uploads;

void retire(mg_connection *c, const char *result) {
    auto it = uploads.find(c);
    if (it == uploads.end()) return;
    auto state = std::move(it->second);
    uploads.erase(it);
    const auto audit = state->hooks.audit;
    const std::string user = state->user, filename = state->filename;
    state.reset();               // Remove the partial/temporary file first.
    if (audit) audit(user, filename, result);
}

void end_response(mg_connection *c) {
    // Close after the response so leftover body bytes cannot become requests.
    c->is_draining = 1;
    c->is_full = 1;
}

void fail(mg_connection *c, int status, const char *message) {
    retire(c, "error");
    mg_iobuf_del(&c->recv, 0, c->recv.len);
    mg_http_reply(c, status, kResponseHeaders,
                  "{\"status\":\"error\",\"message\":\"%s\"}\n", message);
    end_response(c);
}

void disk_error(mg_connection *c, int error) {
    MG_ERROR(("Upload disk operation failed: errno=%d", error));
    const bool full = error == ENOSPC || error == EDQUOT || error == EFBIG;
    fail(c, full ? 507 : 500, full ? "Insufficient storage for this image."
                                 : "Could not save the uploaded image.");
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
    if (name.empty() || name.size() > 255 || !alphanumeric(name[0]) ||
        name.find("..") != std::string::npos) return false;
    for (unsigned char ch : name) {
        if (!alphanumeric(ch) && ch != ' ' && ch != '.' && ch != '_' && ch != '-')
            return false;
    }
    if (name.size() < 5) return false;
    const std::string ext = lower(name.substr(name.size() - 4));
    return ext == ".iso" || ext == ".img";
}

int header_count(const mg_http_message *hm, const char *name) {
    int count = 0;
    for (const auto &header : hm->headers)
        if (mg_strcasecmp(header.name, mg_str(name)) == 0) ++count;
    return count;
}

bool open_file(mg_connection *c, Upload &upload, const std::string &headers) {
    std::map<std::string, std::string> fields;
    size_t pos = 0;
    while (pos < headers.size()) {
        const size_t end = headers.find("\r\n", pos);
        const std::string line = headers.substr(pos, end == std::string::npos ? end : end - pos);
        const size_t colon = line.find(':');
        if (colon == std::string::npos || colon == 0) {
            fail(c, 400, "Malformed multipart part headers."); return false;
        }
        const std::string key = lower(line.substr(0, colon));
        for (unsigned char ch : key) {
            if (!token(ch)) { fail(c, 400, "Malformed multipart header name."); return false; }
        }
        const std::string value = trim(line.substr(colon + 1));
        for (unsigned char ch : value) {
            if ((ch < 32 && ch != '\t') || ch == 127) {
                fail(c, 400, "Malformed multipart header value."); return false;
            }
        }
        if (!fields.emplace(key, value).second) {
            fail(c, 400, "Duplicate multipart part header."); return false;
        }
        if (end == std::string::npos) break;
        pos = end + 2;
    }
    std::string kind;
    std::map<std::string, std::string> disposition;
    if (!parameters(fields["content-disposition"], kind, disposition) ||
        kind != "form-data" || disposition["name"] != "file" ||
        disposition.count("filename*") || fields.count("content-transfer-encoding") ||
        !valid_filename(disposition["filename"])) {
        fail(c, 400, "Send one file field with a safe ISO or IMG filename."); return false;
    }
    upload.filename = disposition["filename"];
    upload.target_path = upload.directory + "/" + upload.filename;
    for (const auto &entry : uploads) {
        if (entry.first != c && entry.second->target_path == upload.target_path) {
            fail(c, 409, "An upload with this filename is already in progress."); return false;
        }
    }
    struct stat st;
    if (lstat(upload.target_path.c_str(), &st) == 0) {
        fail(c, 409, "An image with this filename already exists."); return false;
    }
    if (errno != ENOENT) { disk_error(c, errno); return false; }
    const std::string pattern = upload.directory + "/.upload-XXXXXX";
    std::vector<char> temporary(pattern.begin(), pattern.end());
    temporary.push_back('\0');
    upload.fd = mkstemp(temporary.data());
    if (upload.fd < 0) { disk_error(c, errno); return false; }
    upload.temporary_path = temporary.data();
    if (fcntl(upload.fd, F_SETFD, FD_CLOEXEC) != 0) { disk_error(c, errno); return false; }
    return true;
}

bool write_data(mg_connection *c, Upload &upload, size_t size) {
    if (size > kMaxUploadBytes - upload.file_bytes) {
        fail(c, 413, "The image exceeds the 10 GiB upload limit."); return false;
    }
    size_t written = 0;
    while (written < size) {
        const ssize_t n = write(upload.fd, upload.pending.data() + written, size - written);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) { disk_error(c, n < 0 ? errno : EIO); return false; }
        written += static_cast<size_t>(n);
    }
    upload.file_bytes += written;
    upload.pending.erase(0, written);
    return true;
}

void finish(mg_connection *c, Upload &upload) {
    if (upload.file_bytes == 0) { fail(c, 400, "The image must not be empty."); return; }
    if (fchmod(upload.fd, 0644) != 0 || fsync(upload.fd) != 0) { disk_error(c, errno); return; }
    const int fd = upload.fd;
    upload.fd = -1;
    if (close(fd) != 0) { disk_error(c, errno); return; }
    // Atomic no-overwrite publication, including races with other writers.
    if (link(upload.temporary_path.c_str(), upload.target_path.c_str()) != 0) {
        const int error = errno;
        if (error == EEXIST) fail(c, 409, "An image with this filename already exists.");
        else disk_error(c, error);
        return;
    }
    const std::string response = "{\"status\":\"ok\",\"filename\":\"" + upload.filename +
        "\",\"size\":" + std::to_string(upload.file_bytes) + "}\n";
    retire(c, "ok");             // Audit only after the complete image is visible.
    mg_http_reply(c, 200, kResponseHeaders, "%s", response.c_str());
    end_response(c);
}

// Return false when the connection state was retired by an error.
bool parse_body(mg_connection *c, Upload &upload) {
    if (upload.phase == Phase::PartHeaders) {
        const std::string opening = "--" + upload.boundary + "\r\n";
        const size_t have = std::min(opening.size(), upload.pending.size());
        if (upload.pending.compare(0, have, opening, 0, have) != 0) {
            fail(c, 400, "Malformed opening multipart boundary."); return false;
        }
        if (upload.pending.size() < opening.size()) return true;
        const size_t end = upload.pending.find("\r\n\r\n", opening.size());
        if (end == std::string::npos) {
            // Up to three bytes may belong to an incomplete CRLFCRLF marker.
            if (upload.pending.size() > opening.size() + kMaxHeaders + 3) {
                fail(c, 400, "Multipart part headers are too large."); return false;
            }
            return true;
        }
        if (end - opening.size() > kMaxHeaders) {
            fail(c, 400, "Multipart part headers are too large."); return false;
        }
        if (!open_file(c, upload, upload.pending.substr(opening.size(), end - opening.size())))
            return false;
        upload.pending.erase(0, end + 4);
        upload.phase = Phase::File;
    }
    if (upload.phase == Phase::File) {
        const std::string marker = "\r\n--" + upload.boundary;
        size_t from = 0;
        for (;;) {
            const size_t at = upload.pending.find(marker, from);
            if (at == std::string::npos) {
                // Retain enough bytes to recognize a delimiter split over reads.
                const size_t keep = marker.size() + 3;
                return write_data(c, upload, upload.pending.size() > keep ? upload.pending.size() - keep : 0);
            }
            const size_t after = at + marker.size();
            const size_t left = upload.pending.size() - after;
            if (left < 2) return write_data(c, upload, at);
            if (upload.pending.compare(after, 2, "\r\n") == 0) {
                fail(c, 400, "Only one multipart file field is supported."); return false;
            }
            if (upload.pending.compare(after, 2, "--") == 0) {
                const bool with_crlf = left >= 4 && upload.pending.compare(after + 2, 2, "\r\n") == 0;
                const bool at_end = left == 2 && upload.received == upload.expected;
                if (with_crlf || at_end) {
                    if (!write_data(c, upload, at)) return false;
                    upload.pending.erase(0, marker.size() + (with_crlf ? 4 : 2));
                    upload.phase = Phase::End;
                    break;
                }
                if (upload.received < upload.expected &&
                    (left == 2 || (left == 3 && upload.pending[after + 2] == '\r')))
                    return write_data(c, upload, at);
            }
            // A boundary lookalike with an invalid suffix is ordinary file data.
            from = at + 1;
        }
    }
    if (upload.phase == Phase::End && !upload.pending.empty()) {
        fail(c, 400, "Unexpected data after the closing multipart boundary."); return false;
    }
    return true;
}

void receive_body(mg_connection *c, Upload &upload) {
    if (c->recv.len == 0) return;
    if (c->recv.len > upload.expected - upload.received) {
        fail(c, 400, "Upload exceeds its declared Content-Length."); return;
    }
    upload.pending.append(reinterpret_cast<const char *>(c->recv.buf), c->recv.len);
    upload.received += c->recv.len;
    upload.last_activity = mg_millis();
    mg_iobuf_del(&c->recv, 0, c->recv.len);
    if (!parse_body(c, upload)) return;
    if (upload.received == upload.expected) {
        if (upload.phase != Phase::End) fail(c, 400, "Incomplete multipart upload.");
        else finish(c, upload);
    }
}

void begin_upload(mg_connection *c, mg_http_message *hm, const char *directory,
                  const UploadHooks &hooks) {
    // Authenticate while HTTP headers are intact, before 100 Continue/file I/O.
    auto upload = std::make_unique<Upload>();
    upload->hooks = hooks;
    const bool authorized = hooks.authorize && hooks.authorize(hm, upload->user);
    const bool post = mg_strcmp(hm->method, mg_str("POST")) == 0;
    const int lengths = header_count(hm, "Content-Length");
    // This vendored parser silently stops recording headers when its table is
    // full. Reject that case so a hidden duplicate length/transfer header cannot
    // escape validation. Leave one table slot unused to detect truncation.
    const bool header_table_full = hm->headers[MG_MAX_HTTP_HEADERS - 1].name.len != 0;
    const bool transfer_encoding = header_count(hm, "Transfer-Encoding") != 0;
    const mg_str *content_type = mg_http_get_header(hm, "Content-Type");
    std::string kind;
    std::map<std::string, std::string> params;
    const bool multipart = content_type && header_count(hm, "Content-Type") == 1 &&
        parameters(std::string(content_type->buf, content_type->len), kind, params) &&
        kind == "multipart/form-data";
    const std::string boundary = params["boundary"];
    const mg_str *expect = mg_http_get_header(hm, "Expect");
    const bool send_continue = expect != nullptr;
    const bool valid_expect = !expect || (header_count(hm, "Expect") == 1 &&
        mg_strcasecmp(*expect, mg_str("100-continue")) == 0);
    const uint64_t length = hm->body.len;
    const size_t header_bytes = static_cast<size_t>(hm->body.buf - hm->message.buf);
    const size_t headers_end = static_cast<size_t>(
        hm->body.buf - reinterpret_cast<const char *>(c->recv.buf));
    mg_iobuf_del(&c->recv, 0, headers_end);
    // Vendored Mongoose detects recv.len changed in HTTP_HDRS and relinquishes
    // its full-body parser. Future reads are drained by this streaming handler.
    c->pfn = nullptr;
    const bool overloaded = uploads.size() >= kMaxActiveUploads;
    auto *state = upload.get();
    uploads.emplace(c, std::move(upload));

    if (!authorized) fail(c, 401, "Authentication required.");
    else if (header_bytes > kMaxHeaders) fail(c, 431, "Upload headers are too large.");
    else if (header_table_full) fail(c, 431, "Too many upload headers.");
    else if (!post) fail(c, 405, "Use POST to upload an image.");
    else if (transfer_encoding || lengths > 1)
        fail(c, 400, "Use one Content-Length header without Transfer-Encoding.");
    else if (lengths == 0) fail(c, 411, "Content-Length is required.");
    else if (length == 0) fail(c, 400, "The multipart body must not be empty.");
    else if (length > kMaxUploadBytes + kMaxEnvelopeBytes)
        fail(c, 413, "The upload exceeds the 10 GiB image limit plus multipart overhead.");
    else if (!multipart) fail(c, 415, "Send the image using multipart/form-data.");
    else if (!valid_boundary(boundary)) fail(c, 400, "Invalid or missing multipart boundary.");
    else if (!valid_expect) fail(c, 417, "Only Expect: 100-continue is supported.");
    else if (overloaded) fail(c, 503, "Too many uploads in progress. Try again shortly.");
    else {
        state->expected = length;
        state->last_activity = mg_millis();
        state->directory = directory;
        state->boundary = boundary;
        if (send_continue) mg_printf(c, "HTTP/1.1 100 Continue\r\n\r\n");
        receive_body(c, *state);
    }
}
}  // namespace

bool upload_handle_event(mg_connection *c, int ev, void *ev_data,
                         const char *upload_dir, const UploadHooks &hooks) {
    const auto active = uploads.find(c);
    if (active != uploads.end()) {
        if (ev == MG_EV_CLOSE || ev == MG_EV_ERROR) retire(c, "error");
        else if (ev == MG_EV_READ) receive_body(c, *active->second);
        else if (ev == MG_EV_POLL &&
                 mg_millis() - active->second->last_activity >= UPLOAD_IDLE_TIMEOUT_MS)
            fail(c, 408, "Upload timed out waiting for file data.");
        return true;
    }
    if (ev == MG_EV_HTTP_HDRS) {
        auto *hm = static_cast<mg_http_message *>(ev_data);
        if (mg_strcmp(hm->uri, mg_str("/api/upload")) == 0) {
            if (c->is_closing) {
                mg_iobuf_del(&c->recv, 0, c->recv.len);
                c->pfn = nullptr;
                return true;
            }
            begin_upload(c, hm, upload_dir, hooks);
            return true;
        }
    }
    return false;
}
