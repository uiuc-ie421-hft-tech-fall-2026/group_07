// Native unit tests for the PiKVM process and KVM API state.
// Include main.cpp so its event handler and configuration helpers can be
// exercised without starting the HTTP server or opening real HID devices.
#define main kvm_web_entry_point
#include "../../src/main.cpp"
#undef main

#include <array>
#include <cerrno>
#include <filesystem>
#include <iostream>
#include <poll.h>
#include <string>
#include <vector>

namespace {

int failures = 0;
size_t assertions = 0;
size_t test_cases = 0;

#define CHECK(condition)                                                       \
  do {                                                                         \
    ++assertions;                                                             \
    if (!(condition)) {                                                        \
      std::cerr << __FILE__ << ':' << __LINE__ << ": check failed: "          \
                << #condition << '\n';                                         \
      ++failures;                                                              \
    }                                                                          \
  } while (false)

class TempWorkspace {
 public:
  TempWorkspace() {
    char pattern[] = "/tmp/pikvm-native-tests-XXXXXX";
    char *created = mkdtemp(pattern);
    if (created == nullptr) throw std::runtime_error("mkdtemp failed");
    path_ = created;
    if (getcwd(previous_.data(), previous_.size()) == nullptr) {
      throw std::runtime_error("getcwd failed");
    }
    if (chdir(path_.c_str()) != 0) throw std::runtime_error("chdir failed");
  }

  ~TempWorkspace() {
    chdir(previous_.data());
    std::error_code error;
    std::filesystem::remove_all(path_, error);
  }

 private:
  std::string path_;
  std::array<char, 4096> previous_{};
};

struct PipePair {
  int read_fd = -1;
  int write_fd = -1;

  PipePair() {
    int fds[2];
    if (pipe(fds) != 0) throw std::runtime_error("pipe failed");
    read_fd = fds[0];
    write_fd = fds[1];
  }

  ~PipePair() {
    if (read_fd >= 0) close(read_fd);
    if (write_fd >= 0) close(write_fd);
  }

  template <size_t N>
  std::array<uint8_t, N> read_report() {
    std::array<uint8_t, N> report{};
    struct pollfd descriptor {read_fd, POLLIN, 0};
    const int ready = poll(&descriptor, 1, 1000);
    CHECK(ready == 1);
    if (ready != 1) return report;
    const ssize_t count = read(read_fd, report.data(), report.size());
    CHECK(count == static_cast<ssize_t>(report.size()));
    return report;
  }
};

std::string response(const mg_connection &connection) {
  if (connection.send.buf == nullptr) return {};
  return std::string(reinterpret_cast<const char *>(connection.send.buf),
                     connection.send.len);
}

std::string response_body(const mg_connection &connection) {
  const std::string raw = response(connection);
  const size_t start = raw.find("\r\n\r\n");
  return start == std::string::npos ? std::string{} : raw.substr(start + 4);
}

int response_status(const mg_connection &connection) {
  const std::string raw = response(connection);
  const size_t first_space = raw.find(' ');
  if (first_space == std::string::npos || first_space + 4 > raw.size()) return 0;
  return std::stoi(raw.substr(first_space + 1, 3));
}

void release_send_buffer(mg_connection &connection) {
  mg_iobuf_free(&connection.send);
}

void test_gpio_config() {
  ++test_cases;
  g_power_pin = 17;
  std::filesystem::create_directories("config");
  {
    std::ofstream config("config/gpio_pinout.conf");
    config << "# use a custom pin\n"
           << "OTHER_SETTING=77\n"
           << "  POWER_PIN = 23  \n"
           << "POWER_PIN=invalid\n";
  }
  load_gpio_config();
  CHECK(g_power_pin == 23);

  std::filesystem::remove("config/gpio_pinout.conf");
  load_gpio_config();
  CHECK(g_power_pin == 23);  // Missing config retains the active setting.
}

void test_hid_report_helpers_and_websocket_dispatch() {
  ++test_cases;
  PipePair keyboard;
  PipePair mouse;
  const int previous_keyboard = g_kybd_fd;
  const int previous_mouse = g_mouse_fd;
  g_kybd_fd = keyboard.write_fd;
  g_mouse_fd = mouse.write_fd;

  const uint8_t keys[6] = {4, 5, 6, 7, 8, 9};
  send_kybd_report(3, keys);
  CHECK((keyboard.read_report<8>() ==
         std::array<uint8_t, 8>{3, 0, 4, 5, 6, 7, 8, 9}));

  send_mouse_report(5, -2, 4, -1);
  CHECK((mouse.read_report<4>() ==
         std::array<uint8_t, 4>{5, 254, 4, 255}));

  const std::string keyboard_json =
      R"({"type":"keyboard","modifiers":7,"keys":[4,5,6,7,8,9]})";
  mg_ws_message keyboard_message{};
  keyboard_message.data = mg_str_n(keyboard_json.data(), keyboard_json.size());
  mg_connection unrelated{};
  ev_handler(&unrelated, MG_EV_WS_MSG, &keyboard_message);
  CHECK((keyboard.read_report<8>() ==
         std::array<uint8_t, 8>{7, 0, 4, 5, 6, 7, 8, 9}));

  const std::string mouse_json =
      R"({"type":"mouse","buttons":5,"movementX":200,"movementY":-180,"deltaY":-300})";
  mg_ws_message mouse_message{};
  mouse_message.data = mg_str_n(mouse_json.data(), mouse_json.size());
  ev_handler(&unrelated, MG_EV_WS_MSG, &mouse_message);
  CHECK((mouse.read_report<4>() ==
         std::array<uint8_t, 4>{5, 127, 129, 129}));

  g_kybd_fd = previous_keyboard;
  g_mouse_fd = previous_mouse;
}

void test_main_http_helpers_and_invalid_usb_path() {
  ++test_cases;
  std::filesystem::create_directories("uploads");
  std::ofstream("uploads/disk.img") << "disk";
  std::ofstream("uploads/other.iso") << "iso";
  std::ofstream("uploads/.hidden") << "hidden";

  mg_connection files_connection{};
  mg_http_message files_request{};
  files_request.uri = mg_str("/api/files");
  ev_handler(&files_connection, MG_EV_HTTP_MSG, &files_request);
  CHECK(response_status(files_connection) == 200);
  const std::string listing = response_body(files_connection);
  CHECK(listing.find("disk.img") != std::string::npos);
  CHECK(listing.find("other.iso") != std::string::npos);
  CHECK(listing.find(".hidden") == std::string::npos);
  release_send_buffer(files_connection);

  mg_connection config_connection{};
  mg_http_message config_request{};
  config_request.uri = mg_str("/api/client_config");
  config_request.headers[0].name = mg_str("Host");
  config_request.headers[0].value = mg_str("pikvm.local:8123");
  ev_handler(&config_connection, MG_EV_HTTP_MSG, &config_request);
  CHECK(response_status(config_connection) == 200);
  CHECK(response_body(config_connection).find(
            "ws://pikvm.local:8123/ws/client") != std::string::npos);
  release_send_buffer(config_connection);

  PipePair keyboard;
  PipePair mouse;
  const int previous_keyboard = g_kybd_fd;
  const int previous_mouse = g_mouse_fd;
  g_kybd_fd = keyboard.write_fd;
  g_mouse_fd = mouse.write_fd;
  CHECK(!set_usb_image("missing.img"));
  CHECK(g_kybd_fd == keyboard.write_fd);
  CHECK(g_mouse_fd == mouse.write_fd);
  g_kybd_fd = previous_keyboard;
  g_mouse_fd = previous_mouse;
}

struct HttpRequest {
  std::string uri;
  std::string body;
  mg_http_message message{};

  HttpRequest(std::string request_uri, std::string request_body = {})
      : uri(std::move(request_uri)), body(std::move(request_body)) {
    message.uri = mg_str_n(uri.data(), uri.size());
    message.body = mg_str_n(body.data(), body.size());
  }
};

void test_kvm_client_cache_and_routes() {
  ++test_cases;
  mg_connection unconnected_api{};
  HttpRequest drives_request("/api/drives");
  CHECK(kvm_try_handle_http(&unconnected_api, &drives_request.message));
  CHECK(response_status(unconnected_api) == 200);
  CHECK(response_body(unconnected_api).find("\"connected\": false") !=
        std::string::npos);
  CHECK(response_body(unconnected_api).find("\"drives\": []") !=
        std::string::npos);
  release_send_buffer(unconnected_api);

  mg_connection no_client_api{};
  HttpRequest mount_request(
      "/api/mount", R"({"path":"/mnt/drive.img"})");
  CHECK(kvm_try_handle_http(&no_client_api, &mount_request.message));
  CHECK(response_status(no_client_api) == 503);
  release_send_buffer(no_client_api);

  mg_connection client{};
  HttpRequest websocket_request("/ws/client");
  websocket_request.message.headers[0].name = mg_str("Sec-WebSocket-Key");
  websocket_request.message.headers[0].value =
      mg_str("dGhlIHNhbXBsZSBub25jZQ==");
  CHECK(kvm_try_handle_http(&client, &websocket_request.message));
  CHECK(client.is_websocket != 0);
  CHECK(response(client).find("101 Switching Protocols") != std::string::npos);
  CHECK(response(client).find("{\"cmd\": \"list\"}") != std::string::npos);

  const std::string drive_message =
      R"({"type":"drives","data":[{"id":"usb-1","name":"Boot Disk"}]})";
  mg_ws_message ws_message{};
  ws_message.data = mg_str_n(drive_message.data(), drive_message.size());
  CHECK(kvm_try_handle_ws(&client, MG_EV_WS_MSG, &ws_message));

  mg_connection connected_api{};
  HttpRequest connected_drives("/api/drives");
  CHECK(kvm_try_handle_http(&connected_api, &connected_drives.message));
  CHECK(response_status(connected_api) == 200);
  CHECK(response_body(connected_api).find("\"connected\": true") !=
        std::string::npos);
  CHECK(response_body(connected_api).find(
            R"("drives": [{"id":"usb-1","name":"Boot Disk"}])") !=
        std::string::npos);
  CHECK(response(client).find("{\"cmd\": \"list\"}") != std::string::npos);
  release_send_buffer(connected_api);

  mg_connection mount_api{};
  CHECK(kvm_try_handle_http(&mount_api, &mount_request.message));
  CHECK(response_status(mount_api) == 200);
  CHECK(response(client).find(
            R"({"cmd": "serve", "path": "/mnt/drive.img"})") !=
        std::string::npos);
  release_send_buffer(mount_api);

  mg_connection unrelated{};
  CHECK(!kvm_try_handle_ws(&unrelated, MG_EV_WS_MSG, &ws_message));

  kvm_on_close(&client);
  mg_connection disconnected_api{};
  HttpRequest disconnected_drives("/api/drives");
  CHECK(kvm_try_handle_http(&disconnected_api,
                            &disconnected_drives.message));
  CHECK(response_body(disconnected_api).find("\"connected\": false") !=
        std::string::npos);
  CHECK(response_body(disconnected_api).find("usb-1") != std::string::npos);
  release_send_buffer(disconnected_api);
  release_send_buffer(client);
}

}  // namespace

int main() {
  try {
    TempWorkspace workspace;
    test_gpio_config();
    test_hid_report_helpers_and_websocket_dispatch();
    test_main_http_helpers_and_invalid_usb_path();
    test_kvm_client_cache_and_routes();
  } catch (const std::exception &error) {
    std::cerr << "Native test setup failed: " << error.what() << '\n';
    return 2;
  }

  if (failures != 0) {
    std::cerr << "Native tests failed (" << test_cases << " cases, "
              << assertions << " assertions, " << failures << " failures)\n";
    return 1;
  }
  std::cout << "Native tests passed (" << test_cases << " cases, "
            << assertions << " assertions)\n";
  return 0;
}
