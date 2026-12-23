#include "upload_handler.hpp"
#include "upload_worker.hpp"

#include <cstdint>
#include <exception>
#include <map>
#include <memory>
#include <string>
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

struct Upload {
    uint64_t expected = 0;
    uint64_t received = 0;
    uint64_t last_activity = 0;
    bool paused = false;
    // The idle limit had passed at the previous service.
    bool overdue = false;
    int failure_status = 0;
    std::string failure_message;
    UploadHooks hooks;
    std::string user;
    std::unique_ptr<UploadWorker> worker;
};

// Only the event-loop thread touches connections, hooks and these containers.
// Disconnected workers still count toward admission until cleanup completes.
std::map<mg_connection *, std::unique_ptr<Upload>> uploads;
std::vector<std::unique_ptr<Upload>> retiring;

void audit(const Upload &upload, const UploadWorker::Result &result) {
    if (upload.hooks.audit)
        upload.hooks.audit(upload.user, result.filename, result.status == 200 ? "ok" : "error");
}

void reap_retired() {
    for (auto it = retiring.begin(); it != retiring.end();) {
        const auto result = (*it)->worker->result();
        if (!result.done) { ++it; continue; }
        audit(**it, result);
        it = retiring.erase(it);
    }
}

void disconnect(mg_connection *c) {
    const auto it = uploads.find(c);
    if (it == uploads.end()) return;
    auto upload = std::move(it->second);
    uploads.erase(it);
    if (upload->worker) {
        upload->worker->cancel();
        retiring.push_back(std::move(upload));
    }
}

void end_response(mg_connection *c) {
    c->is_draining = 1;
    c->is_full = 1;
}

void error_response(mg_connection *c, int status, const char *message) {
    mg_iobuf_del(&c->recv, 0, c->recv.len);
    mg_http_reply(c, status, kResponseHeaders,
                  "{\"status\":\"error\",\"message\":\"%s\"}\n", message);
    end_response(c);
}

void fail(mg_connection *c, int status, const char *message) {
    auto &upload = *uploads.at(c);
    mg_iobuf_del(&c->recv, 0, c->recv.len);
    c->is_full = 1;
    if (upload.worker) {
        // Wait for cleanup asynchronously: never join a busy worker here.
        upload.failure_status = status;
        upload.failure_message = message;
        upload.worker->cancel();
    } else {
        UploadWorker::Result result;
        result.status = status;
        audit(upload, result);
        uploads.erase(c);
        error_response(c, status, message);
    }
}

bool complete(mg_connection *c, Upload &upload) {
    auto result = upload.worker->result();
    if (!result.done) return false;
    // Preserve a completed publication if it won a simultaneous cancellation.
    if (upload.failure_status && result.status != 200) {
        result.status = upload.failure_status;
        result.message = upload.failure_message;
    }
    audit(upload, result);
    uploads.erase(c);
    if (result.status == 200) {
        mg_iobuf_del(&c->recv, 0, c->recv.len);
        // %m with MG_ESC writes a quoted, escaped JSON string: names may contain '"'.
        mg_http_reply(c, 200, kResponseHeaders, "{\"status\":\"ok\",\"filename\":%m,\"size\":%llu}\n",
                      MG_ESC(result.filename.c_str()),
                      static_cast<unsigned long long>(result.size));
        end_response(c);
    } else {
        error_response(c, result.status, result.message.c_str());
    }
    return true;
}

void service(mg_connection *c, Upload &upload) {
    if (complete(c, upload)) return;
    if (upload.failure_status) return;
    if (c->recv.len > upload.expected - upload.received) {
        fail(c, 400, "Upload exceeds its declared Content-Length.");
        return;
    }
    const uint64_t now = mg_millis();
    while (c->recv.len != 0) {
        const size_t accepted = upload.worker->append(
            reinterpret_cast<const char *>(c->recv.buf), c->recv.len);
        if (accepted == 0) break;
        upload.received += accepted;
        upload.last_activity = now;
        mg_iobuf_del(&c->recv, 0, accepted);
    }
    const bool input_complete = upload.received == upload.expected;
    const bool queue_full = !upload.worker->has_capacity();
    const bool paused = input_complete || queue_full;
    // Storage backpressure and final synchronization are not client inactivity.
    if (upload.paused || paused) upload.last_activity = now;
    upload.paused = paused;
    // After the last body byte, keep detecting EOF while the disk finishes so
    // disconnect can cancel an upload that has not committed publication yet.
    c->is_full = !input_complete && queue_full;
    // Mongoose sends the poll event before it reads, and an event loop that
    // was itself held up (a loaded host) has not looked at the socket since:
    // the client's bytes may be waiting there. So the limit has only passed
    // once a later poll, after another look, still finds nothing to read.
    const bool overdue = !paused && now - upload.last_activity >= UPLOAD_IDLE_TIMEOUT_MS;
    const bool idle = overdue && upload.overdue && !c->is_readable;
    upload.overdue = overdue;
    if (idle) fail(c, 408, "Upload timed out waiting for file data.");
}

int header_count(const mg_http_message *hm, const char *name) {
    int count = 0;
    for (const auto &header : hm->headers)
        if (mg_strcasecmp(header.name, mg_str(name)) == 0) ++count;
    return count;
}

void begin_upload(mg_connection *c, mg_http_message *hm, const char *directory,
                  const UploadHooks &hooks) {
    auto upload = std::make_unique<Upload>();
    upload->hooks = hooks;
    const bool authorized = hooks.authorize && hooks.authorize(hm, upload->user);
    const bool post = mg_strcmp(hm->method, mg_str("POST")) == 0;
    const int lengths = header_count(hm, "Content-Length");
    // Reject the parser's full header table rather than miss hidden framing.
    const bool header_table_full = hm->headers[MG_MAX_HTTP_HEADERS - 1].name.len != 0;
    const bool transfer_encoding = header_count(hm, "Transfer-Encoding") != 0;
    const mg_str *content_type = mg_http_get_header(hm, "Content-Type");
    std::string boundary;
    const bool multipart = content_type && header_count(hm, "Content-Type") == 1 &&
        upload_parse_content_type(std::string(content_type->buf, content_type->len), boundary);
    const mg_str *expect = mg_http_get_header(hm, "Expect");
    const bool send_continue = expect != nullptr;
    const bool valid_expect = !expect || (header_count(hm, "Expect") == 1 &&
        mg_strcasecmp(*expect, mg_str("100-continue")) == 0);
    const uint64_t length = hm->body.len;
    const size_t header_bytes = static_cast<size_t>(hm->body.buf - hm->message.buf);
    const size_t headers_end = static_cast<size_t>(
        hm->body.buf - reinterpret_cast<const char *>(c->recv.buf));
    mg_iobuf_del(&c->recv, 0, headers_end);
    // Release Mongoose's full-body parser; subsequent reads enter our queue.
    c->pfn = nullptr;
    const bool overloaded = uploads.size() + retiring.size() >= kMaxActiveUploads;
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
    else if (boundary.empty()) fail(c, 400, "Invalid or missing multipart boundary.");
    else if (!valid_expect) fail(c, 417, "Only Expect: 100-continue is supported.");
    else if (overloaded) fail(c, 503, "Too many uploads in progress. Try again shortly.");
    else {
        state->expected = length;
        state->last_activity = mg_millis();
        try {
            state->worker = std::make_unique<UploadWorker>(directory, boundary, length);
        } catch (const std::exception &) {
            fail(c, 503, "Could not start an upload worker. Try again shortly.");
            return;
        }
        if (send_continue) mg_printf(c, "HTTP/1.1 100 Continue\r\n\r\n");
        service(c, *state);
    }
}
}  // namespace

bool upload_handle_event(mg_connection *c, int ev, void *ev_data,
                         const char *upload_dir, const UploadHooks &hooks) {
    if (ev == MG_EV_POLL) reap_retired();
    const auto active = uploads.find(c);
    if (active != uploads.end()) {
        if (ev == MG_EV_CLOSE || ev == MG_EV_ERROR) disconnect(c);
        else if (ev == MG_EV_READ || ev == MG_EV_POLL) service(c, *active->second);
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

int upload_poll_timeout_ms() {
    return uploads.empty() && retiring.empty() ? 1000 : 10;
}

void upload_shutdown() {
    while (!uploads.empty()) disconnect(uploads.begin()->first);
    for (const auto &upload : retiring) upload->worker->cancel();
    for (const auto &upload : retiring) upload->worker->join();
    reap_retired();
}
