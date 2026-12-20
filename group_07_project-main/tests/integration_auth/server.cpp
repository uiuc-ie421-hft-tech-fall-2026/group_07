#include "auth.hpp"
#include "audit.hpp"
#include "upload_access.hpp"
#include "upload_storage.hpp"

#include <argon2.h>
#include <csignal>
#include <cstdio>
#include <cstring>
#include <ctime>
#include <atomic>
#include <string>

// Only this test binary links --wrap=time. An acknowledgement on stdout
// lets the loopback test advance past the token TTL without sleeping.
static volatile std::sig_atomic_t advance_clock = 0;
static std::atomic<std::time_t> offset{0};
extern "C" std::time_t __real_time(std::time_t *);
extern "C" std::time_t __wrap_time(std::time_t *out) {
    auto now = __real_time(nullptr) + offset;
    if (out) *out = now;
    return now;
}

namespace {
volatile std::sig_atomic_t running = 1;
void stop(int) { running = 0; }

// Exercise the production auth/audit modules and upload adapter together,
// without opening GPIO, HID, or NBD devices. The parser-only harness remains
// separate so its synthetic authorization fixtures cannot hide integration bugs.
void handle_event(mg_connection *connection, int event, void *event_data) {
    static const UploadHooks hooks = upload_access_hooks();
    const auto *directory = static_cast<const char *>(connection->fn_data);
    if (upload_handle_event(connection, event, event_data, directory, hooks)) return;
    if (event != MG_EV_HTTP_MSG) return;
    auto *message = static_cast<mg_http_message *>(event_data);
    if (auth_handle_http(connection, message)) return;
    if (!auth_check(message, nullptr)) {
        mg_http_reply(connection, 401, "Content-Type: application/json\r\n",
                      "{\"error\":\"unauthorized\"}\n");
        return;
    }
    if (audit_handle_http(connection, message)) return;
    if (mg_match(message->uri, mg_str("/control"), nullptr)) {
        mg_ws_upgrade(connection, message, nullptr);
    } else {
        mg_http_reply(connection, 404, "", "Not found\n");
    }
}

int fixture_hash() {
    // Fixed, public test credentials: never used outside temporary test dirs.
    const char password[] = "integration-password";
    const char salt[] = "integration-salt";
    char encoded[256];
    const int result = argon2id_hash_encoded(
        1, 8192, 1, password, std::strlen(password), salt, std::strlen(salt),
        32, encoded, sizeof(encoded));
    if (result != ARGON2_OK) return 1;
    std::puts(encoded);
    return 0;
}
}  // namespace

int main(int argc, char **argv) {
    if (argc == 2 && std::strcmp(argv[1], "--fixture-hash") == 0) return fixture_hash();
    if (argc != 2) {
        std::fprintf(stderr, "Usage: %s UPLOAD_DIRECTORY\n", argv[0]);
        return 2;
    }
    UploadDirectory storage;
    std::string error;
    if (!storage.open(argv[1], error)) {
        std::fprintf(stderr, "%s\n", error.c_str());
        return 1;
    }
    auth_init();
    audit_init();
    std::signal(SIGINT, stop);
    std::signal(SIGTERM, stop);
    std::signal(SIGUSR1, [](int) { advance_clock = 1; });
    std::signal(SIGPIPE, SIG_IGN);
    mg_log_set(MG_LL_NONE);
    mg_mgr manager;
    mg_mgr_init(&manager);
    mg_connection *listener = mg_http_listen(
        &manager, "http://127.0.0.1:0", handle_event, argv[1]);
    if (!listener) {
        mg_mgr_free(&manager);
        return 1;
    }
    std::printf("PORT=%u\n", static_cast<unsigned>(mg_ntohs(listener->loc.port)));
    std::fflush(stdout);
    while (running) {
        mg_mgr_poll(&manager, 10);
        if (advance_clock) {
            advance_clock = 0;
            offset += 61;
            std::puts("CLOCK_ADVANCED");
            std::fflush(stdout);
        }
    }
    mg_mgr_free(&manager);
    upload_shutdown();
    return 0;
}
