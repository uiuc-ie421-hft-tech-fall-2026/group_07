#include "upload_handler.hpp"
#include "vendor/mongoose.h"

#include <csignal>
#include <cstdio>
#include <cstdlib>
#include <sys/resource.h>

namespace {
volatile std::sig_atomic_t running = 1;

void stop(int) { running = 0; }

void handle_event(mg_connection *connection, int event, void *event_data) {
  const auto *upload_dir = static_cast<const char *>(connection->fn_data);
  if (upload_handle_event(connection, event, event_data, upload_dir)) return;
  if (event == MG_EV_HTTP_MSG) {
    mg_http_reply(connection, 404, "Content-Type: text/plain\r\n", "Not found\n");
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
  return 0;
}
