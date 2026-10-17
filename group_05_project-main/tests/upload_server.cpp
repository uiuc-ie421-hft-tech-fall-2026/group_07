#include "upload_handler.hpp"
#include "upload_storage.hpp"
#include "vendor/mongoose.h"

#include <atomic>
#include <csignal>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <mutex>
#include <string>
#include <sys/resource.h>
#include <thread>
#include <unistd.h>

// Compiled only into the portable test harness. The marker lets the client
// probe the event loop while a deterministic slow disk operation is pending.
void upload_test_io_delay(bool syncing) {
  const char *value = std::getenv(syncing ? "UPLOAD_TEST_SYNC_DELAY_MS"
                                        : "UPLOAD_TEST_WRITE_DELAY_MS");
  if (value == nullptr) return;
  const unsigned long delay = std::strtoul(value, nullptr, 10);
  if (delay == 0) return;
  const char *marker = std::getenv("UPLOAD_TEST_IO_MARKER");
  if (marker != nullptr) {
    if (FILE *stream = std::fopen(marker, "w")) {
      std::fputs(syncing ? "sync" : "write", stream);
      std::fclose(stream);
    }
  }
  if (const char *events = std::getenv("UPLOAD_TEST_IO_EVENTS")) {
    static std::atomic<unsigned long> next_id{1};
    static std::mutex event_mutex;
    thread_local const unsigned long worker_id = next_id.fetch_add(1);
    std::lock_guard<std::mutex> lock(event_mutex);
    if (FILE *stream = std::fopen(events, "a")) {
      std::fprintf(stream, "%s %lu\n", syncing ? "sync" : "write", worker_id);
      std::fclose(stream);
    }
  }
  std::this_thread::sleep_for(std::chrono::milliseconds(delay));
  if (marker != nullptr) unlink(marker);
}

namespace {
volatile std::sig_atomic_t running = 1;
std::string upload_directory;

void stop(int) { running = 0; }

// Deliberately tiny fixture, not production authentication. The handler must
// invoke this at HTTP headers, before accepting an upload or sending 100.
bool authorize(const mg_http_message *message, std::string &user) {
  if (std::getenv("UPLOAD_TEST_AUTH") != nullptr) {
    const mg_str *cookie = mg_http_get_header(
        const_cast<mg_http_message *>(message), "Cookie");
    if (cookie == nullptr || std::string(cookie->buf, cookie->len) !=
                                 "test_session=allowed") return false;
  }
  user = "test-user";
  return true;
}

std::string json_string(const std::string &value) {
  std::string encoded = "\"";
  for (unsigned char character : value) {
    if (character == '"' || character == '\\') {
      encoded += '\\';
      encoded += static_cast<char>(character);
    } else if (character < 0x20) {
      char escape[7];
      std::snprintf(escape, sizeof(escape), "\\u%04x", character);
      encoded += escape;
    } else {
      encoded += static_cast<char>(character);
    }
  }
  return encoded + '"';
}

void audit(const std::string &user, const std::string &filename,
           const char *result) {
  const char *path = std::getenv("UPLOAD_TEST_AUDIT_FILE");
  if (path == nullptr) return;
  FILE *stream = std::fopen(path, "a");
  if (stream == nullptr) return;
  const bool published = !filename.empty() &&
      access((upload_directory + "/" + filename).c_str(), F_OK) == 0;
  std::fprintf(stream,
               "{\"user\":%s,\"filename\":%s,\"result\":%s,\"published\":%s}\n",
               json_string(user).c_str(), json_string(filename).c_str(),
               json_string(result).c_str(), published ? "true" : "false");
  std::fclose(stream);
}

void handle_event(mg_connection *connection, int event, void *event_data) {
  const auto *upload_dir = static_cast<const char *>(connection->fn_data);
  const UploadHooks hooks{
      std::getenv("UPLOAD_TEST_NO_AUTH_HOOK") == nullptr ? authorize : nullptr,
      audit};
  if (upload_handle_event(connection, event, event_data, upload_dir, hooks)) return;
  if (event == MG_EV_HTTP_MSG) {
    auto *message = static_cast<mg_http_message *>(event_data);
    if (mg_match(message->uri, mg_str("/health"), nullptr)) {
      mg_http_reply(connection, 200, "Content-Type: text/plain\r\n", "ok\n");
    } else if (mg_match(message->uri, mg_str("/control"), nullptr)) {
      mg_ws_upgrade(connection, message, nullptr);
    } else {
      mg_http_reply(connection, 404, "Content-Type: text/plain\r\n", "Not found\n");
    }
  } else if (event == MG_EV_WS_MSG) {
    auto *message = static_cast<mg_ws_message *>(event_data);
    mg_ws_send(connection, message->data.buf, message->data.len, WEBSOCKET_OP_TEXT);
  }
}
}  // namespace

// This runs the production upload handler and vendored HTTP parser without the
// Raspberry Pi GPIO, USB gadget, or video dependencies.
int main(int argc, char **argv) {
  if (argc != 2) {
    std::fprintf(stderr, "Usage: %s UPLOAD_DIRECTORY\n", argv[0]);
    return 2;
  }
  upload_directory = argv[1];
  UploadDirectory upload_storage;
  std::string storage_error;
  if (!upload_storage.open(argv[1], storage_error)) {
    std::fprintf(stderr, "%s\n", storage_error.c_str());
    return 1;
  }
  std::signal(SIGINT, stop);
  std::signal(SIGTERM, stop);
  std::signal(SIGPIPE, SIG_IGN);
  std::signal(SIGXFSZ, SIG_IGN);

  // A deterministic write failure, including when tests run as root. A full
  // filesystem returns a different errno but must take the same cleanup path.
  if (const char *limit = std::getenv("UPLOAD_TEST_MAX_FILE_BYTES")) {
    const auto bytes = static_cast<rlim_t>(std::strtoull(limit, nullptr, 10));
    struct rlimit bounds = {bytes, bytes};
    if (setrlimit(RLIMIT_FSIZE, &bounds) != 0) {
      std::perror("setrlimit");
      return 2;
    }
  }

  mg_log_set(MG_LL_NONE);
  mg_mgr manager;
  mg_mgr_init(&manager);
  mg_connection *listener =
      mg_http_listen(&manager, "http://127.0.0.1:0", handle_event, argv[1]);
  if (listener == nullptr) {
    std::fprintf(stderr, "Unable to open loopback listener\n");
    mg_mgr_free(&manager);
    return 1;
  }
  std::printf("PORT=%u\n", static_cast<unsigned>(mg_ntohs(listener->loc.port)));
  std::fflush(stdout);
  while (running) mg_mgr_poll(&manager, 10);
  mg_mgr_free(&manager);
  upload_shutdown();
  return 0;
}
