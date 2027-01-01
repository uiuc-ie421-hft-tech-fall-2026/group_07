// Exercise the NBD client event handler without starting the interactive
// client or touching any device. All drive I/O targets a temporary regular file.
#define main usb_client_entry_point
#include "../../client/clientside_usb.cpp"
#undef main

#include <algorithm>
#include <array>
#include <cerrno>
#include <cstdint>
#include <cstring>
#include <fcntl.h>
#include <iostream>
#include <netinet/in.h>
#include <sys/socket.h>
#include <stdexcept>
#include <string>
#include <vector>
#include <unistd.h>

namespace {

int checks = 0;
int failures = 0;
int test_cases = 0;

#define CHECK(condition)                                                        \
  do {                                                                          \
    ++checks;                                                                    \
    if (!(condition)) {                                                         \
      std::cerr << __FILE__ << ':' << __LINE__ << ": check failed: "           \
                << #condition << '\n';                                          \
      ++failures;                                                               \
    }                                                                           \
  } while (false)

class TemporaryImage {
 public:
  TemporaryImage() {
    char pattern[] = "/tmp/pikvm-usb-client-image-XXXXXX";
    const int fd = mkstemp(pattern);
    if (fd < 0) throw std::runtime_error("mkstemp failed");
    path_ = pattern;
    contents_.resize(64);
    for (size_t i = 0; i < contents_.size(); ++i) {
      contents_[i] = static_cast<char>('A' + (i % 26));
    }
    const ssize_t written = write(fd, contents_.data(), contents_.size());
    const int saved_errno = errno;
    close(fd);
    errno = saved_errno;
    if (written != static_cast<ssize_t>(contents_.size())) {
      unlink(path_.c_str());
      throw std::runtime_error("could not initialize temporary image");
    }
  }

  ~TemporaryImage() {
    if (g_fd >= 0) close_drive();
    unlink(path_.c_str());
  }

  const std::string &path() const { return path_; }
  const std::string &contents() const { return contents_; }

  std::string read_at(size_t offset, size_t length) const {
    const int fd = open(path_.c_str(), O_RDONLY);
    if (fd < 0) return {};
    std::string result(length, '\0');
    const ssize_t count = pread(fd, result.data(), length, static_cast<off_t>(offset));
    close(fd);
    if (count < 0) return {};
    result.resize(static_cast<size_t>(count));
    return result;
  }

 private:
  std::string path_;
  std::string contents_;
};

class FakeConnection {
 public:
  mg_connection connection{};

  FakeConnection() {
    mg_iobuf_init(&connection.recv, 0, 1);
    mg_iobuf_init(&connection.send, 0, 1);
  }

  ~FakeConnection() {
    mg_iobuf_free(&connection.recv);
    mg_iobuf_free(&connection.send);
  }

  void push(const void *data, size_t length) {
    CHECK(mg_iobuf_add(&connection.recv, connection.recv.len, data, length) == length);
  }

  void push(const std::vector<unsigned char> &data) { push(data.data(), data.size()); }

  void clear_sent() { mg_iobuf_del(&connection.send, 0, connection.send.len); }
};

std::vector<unsigned char> make_request(uint32_t type, uint64_t offset,
                                       const std::string &payload,
                                       const std::array<char, 8> &handle,
                                       uint32_t request_length = UINT32_MAX) {
  nbd_req request{};
  request.magic = htonl(NBD_MAGIC_REQ);
  request.type = htonl(type);
  std::memcpy(request.h, handle.data(), handle.size());
  request.from = my_htonll(offset);
  const uint32_t length = request_length == UINT32_MAX
                              ? static_cast<uint32_t>(payload.size())
                              : request_length;
  request.len = htonl(length);
  std::vector<unsigned char> frame(sizeof(request) + payload.size());
  std::memcpy(frame.data(), &request, sizeof(request));
  if (!payload.empty()) {
    std::memcpy(frame.data() + sizeof(request), payload.data(), payload.size());
  }
  return frame;
}

std::array<char, 8> handle(const char *value) {
  std::array<char, 8> result{};
  std::memcpy(result.data(), value, std::min<size_t>(8, std::strlen(value)));
  return result;
}

void check_reply(const FakeConnection &fake, size_t offset,
                 const std::array<char, 8> &expected_handle,
                 uint32_t expected_error = 0) {
  CHECK(fake.connection.send.len >= offset + sizeof(nbd_rep));
  if (fake.connection.send.len < offset + sizeof(nbd_rep)) return;
  nbd_rep reply{};
  std::memcpy(&reply, fake.connection.send.buf + offset, sizeof(reply));
  CHECK(ntohl(reply.magic) == NBD_MAGIC_REP);
  CHECK(ntohl(reply.err) == expected_error);
  CHECK(std::memcmp(reply.h, expected_handle.data(), expected_handle.size()) == 0);
}

void reset_nbd_state() {
  close_drive();
  g_nbd_listener = nullptr;
  g_nbd_listener6 = nullptr;
  g_nbd_client_count = 0;
  std::fill(std::begin(g_nbd_clients), std::end(g_nbd_clients), nullptr);
  g_drive_is_open = false;
  g_drive_size = 0;
  g_hub_addr = mg_addr{};
}

mg_addr ipv4(const char *text) {
  mg_addr address{};
  CHECK(mg_aton(mg_str(text), &address));
  return address;
}

void test_raw_file_io() {
  TemporaryImage image;
  g_active_drive = image.path();
  uint64_t size = 0;
  CHECK(open_drive_exclusive(g_active_drive.c_str(), &size));
  CHECK(size == image.contents().size());

  std::array<char, 6> sample{};
  CHECK(read_sector(3, sample.data(), sample.size()) == static_cast<int>(sample.size()));
  CHECK(std::string(sample.data(), sample.size()) == image.contents().substr(3, sample.size()));

  const std::string replacement = "write";
  CHECK(write_sector(12, replacement.data(), replacement.size()) == static_cast<int>(replacement.size()));
  CHECK(image.read_at(12, replacement.size()) == replacement);
  close_drive();
  CHECK(g_fd == -1);
  reset_nbd_state();
}

void test_mock_drive_has_backing_storage() {
  reset_nbd_state();
  g_mock_drives = true;
  g_active_drive = "MOCK:\\\\USB0";
  g_mock_data.clear();
  CHECK(open_session_drive());

  FakeConnection fake;
  nbd_handler(&fake.connection, MG_EV_ACCEPT, nullptr);
  CHECK(!fake.connection.is_closing);
  CHECK(g_drive_size == kMockDriveBytes);
  CHECK(fake.connection.send.len == 152);

  const std::string payload = "fake-drive-data";
  const auto request_handle = handle("mockdisk");
  fake.clear_sent();
  fake.push(make_request(1, 4096, payload, request_handle));
  nbd_handler(&fake.connection, MG_EV_READ, nullptr);
  check_reply(fake, 0, request_handle);
  CHECK(g_mock_data.size() == kMockDriveBytes);
  CHECK(std::memcmp(g_mock_data.data() + 4096, payload.data(), payload.size()) == 0);

  fake.clear_sent();
  fake.push(make_request(0, 4096, "", request_handle, payload.size()));
  nbd_handler(&fake.connection, MG_EV_READ, nullptr);
  check_reply(fake, 0, request_handle);
  CHECK(fake.connection.send.len == sizeof(nbd_rep) + payload.size());
  if (fake.connection.send.len == sizeof(nbd_rep) + payload.size())
    CHECK(std::memcmp(fake.connection.send.buf + sizeof(nbd_rep), payload.data(), payload.size()) == 0);

  nbd_handler(&fake.connection, MG_EV_CLOSE, nullptr);
  g_mock_drives = false;
  g_mock_data.clear();
  reset_nbd_state();
}

void test_nbd_handshake_and_framed_io() {
  TemporaryImage image;
  reset_nbd_state();
  g_active_drive = image.path();
  CHECK(open_session_drive());

  FakeConnection first;
  nbd_handler(&first.connection, MG_EV_ACCEPT, nullptr);
  CHECK(!first.connection.is_closing);
  CHECK(g_nbd_client_count == 1);
  CHECK(g_drive_is_open);
  CHECK(g_drive_size == image.contents().size());
  CHECK(first.connection.send.len == 152);
  if (first.connection.send.len == 152) {
    uint64_t preamble = 0;
    uint64_t option_magic = 0;
    uint64_t advertised_size = 0;
    uint32_t flags = 0;
    const unsigned char *bytes = first.connection.send.buf;
    std::memcpy(&preamble, bytes, sizeof(preamble));
    std::memcpy(&option_magic, bytes + 8, sizeof(option_magic));
    std::memcpy(&advertised_size, bytes + 16, sizeof(advertised_size));
    std::memcpy(&flags, bytes + 24, sizeof(flags));
    CHECK(my_ntohll(preamble) == 0x4e42444d41474943ULL);
    CHECK(my_ntohll(option_magic) == 0x00420281861253ULL);
    CHECK(my_ntohll(advertised_size) == image.contents().size());
    CHECK(ntohl(flags) == 1);
    CHECK(std::all_of(bytes + 28, bytes + 152,
                      [](unsigned char byte) { return byte == 0; }));
  }
  first.clear_sent();

  // A request split before the end of its header must remain buffered.
  const auto read_frame = make_request(0, 3, "", handle("read-001"), 5);
  first.push(read_frame.data(), 11);
  nbd_handler(&first.connection, MG_EV_READ, nullptr);
  CHECK(first.connection.recv.len == 11);
  CHECK(first.connection.send.len == 0);
  first.push(read_frame.data() + 11, sizeof(nbd_req) - 11);
  nbd_handler(&first.connection, MG_EV_READ, nullptr);
  CHECK(first.connection.recv.len == 0);
  CHECK(first.connection.send.len == sizeof(nbd_rep) + 5);
  check_reply(first, 0, handle("read-001"));
  CHECK(std::string(reinterpret_cast<char *>(first.connection.send.buf + sizeof(nbd_rep)), 5) ==
        image.contents().substr(3, 5));
  first.clear_sent();

  // A write with a fragmented payload must wait until every byte is buffered.
  const std::string write_payload = "WXYZ";
  const auto write_frame = make_request(1, 20, write_payload, handle("write001"));
  first.push(write_frame.data(), sizeof(nbd_req) + 2);
  nbd_handler(&first.connection, MG_EV_READ, nullptr);
  CHECK(first.connection.recv.len == sizeof(nbd_req) + 2);
  CHECK(first.connection.send.len == 0);
  first.push(write_frame.data() + sizeof(nbd_req) + 2, 2);
  nbd_handler(&first.connection, MG_EV_READ, nullptr);
  CHECK(first.connection.recv.len == 0);
  CHECK(first.connection.send.len == sizeof(nbd_rep));
  check_reply(first, 0, handle("write001"));
  CHECK(image.read_at(20, write_payload.size()) == write_payload);
  first.clear_sent();

  // Multiple complete requests in one receive buffer produce separate replies.
  const auto read_a = make_request(0, 0, "", handle("read-A"), 2);
  const auto read_b = make_request(0, 30, "", handle("read-B"), 3);
  std::vector<unsigned char> combined = read_a;
  combined.insert(combined.end(), read_b.begin(), read_b.end());
  first.push(combined);
  nbd_handler(&first.connection, MG_EV_READ, nullptr);
  CHECK(first.connection.recv.len == 0);
  CHECK(first.connection.send.len == 2 * sizeof(nbd_rep) + 5);
  check_reply(first, 0, handle("read-A"));
  check_reply(first, sizeof(nbd_rep) + 2, handle("read-B"));
  const size_t second_data_offset = 2 * sizeof(nbd_rep) + 2;
  CHECK(std::string(reinterpret_cast<char *>(first.connection.send.buf + second_data_offset), 3) ==
        image.contents().substr(30, 3));
  first.clear_sent();

  // A read that passes the end of the image is an error with no payload, not
  // the available bytes padded with zeros.
  const auto short_read = make_request(0, 62, "", handle("short001"), 5);
  first.push(short_read);
  nbd_handler(&first.connection, MG_EV_READ, nullptr);
  CHECK(first.connection.send.len == sizeof(nbd_rep));
  check_reply(first, 0, handle("short001"), EIO);
  first.clear_sent();

  // The drive is not shared: a second connection gets nothing.
  FakeConnection second;
  nbd_handler(&second.connection, MG_EV_ACCEPT, nullptr);
  CHECK(second.connection.is_closing);
  CHECK(second.connection.send.len == 0);
  CHECK(g_nbd_client_count == 1);
  nbd_handler(&second.connection, MG_EV_CLOSE, nullptr);
  CHECK(g_nbd_client_count == 1);
  CHECK(g_drive_is_open);
  CHECK(g_fd >= 0);

  nbd_handler(&first.connection, MG_EV_CLOSE, nullptr);
  CHECK(g_nbd_client_count == 0);
  CHECK(!g_drive_is_open);
  CHECK(g_drive_size == 0);
  CHECK(g_fd == -1);
  reset_nbd_state();
}

void test_invalid_and_unopenable_requests_close() {
  TemporaryImage image;
  reset_nbd_state();
  g_active_drive = image.path();
  FakeConnection invalid_magic;
  nbd_req bad{};
  bad.magic = htonl(0xdeadbeefU);
  bad.type = htonl(0);
  bad.len = htonl(0);
  invalid_magic.push(&bad, sizeof(bad));
  nbd_handler(&invalid_magic.connection, MG_EV_READ, nullptr);
  CHECK(invalid_magic.connection.is_closing);

  FakeConnection unknown_type;
  bad.magic = htonl(NBD_MAGIC_REQ);
  bad.type = htonl(7);
  unknown_type.push(&bad, sizeof(bad));
  nbd_handler(&unknown_type.connection, MG_EV_READ, nullptr);
  CHECK(unknown_type.connection.is_closing);

  // A connection while no drive is being served gets nothing.
  FakeConnection no_drive;
  nbd_handler(&no_drive.connection, MG_EV_ACCEPT, nullptr);
  CHECK(no_drive.connection.is_closing);
  CHECK(no_drive.connection.send.len == 0);
  CHECK(g_nbd_client_count == 0);
  nbd_handler(&no_drive.connection, MG_EV_CLOSE, nullptr);
  CHECK(g_nbd_client_count == 0);
  CHECK(!g_drive_is_open);
  CHECK(g_fd == -1);
  reset_nbd_state();
}

// Swap the open drive for another descriptor on the same image, so the next
// read or write fails the way a failing disk does.
void reopen_drive_as(const TemporaryImage &image, int flags) {
  const int fd = open(image.path().c_str(), flags);
  CHECK(fd >= 0);
  close(g_fd);
  g_fd = fd;
}

void test_drive_errors_reach_the_hub() {
  TemporaryImage image;
  reset_nbd_state();
  g_active_drive = image.path();
  CHECK(open_session_drive());
  FakeConnection hub;
  nbd_handler(&hub.connection, MG_EV_ACCEPT, nullptr);
  CHECK(g_drive_is_open);
  hub.clear_sent();

  // A read error is reported as EIO before any data, never as success.
  reopen_drive_as(image, O_WRONLY);
  hub.push(make_request(0, 0, "", handle("rd-error"), 8));
  nbd_handler(&hub.connection, MG_EV_READ, nullptr);
  CHECK(hub.connection.send.len == sizeof(nbd_rep));
  check_reply(hub, 0, handle("rd-error"), EIO);
  hub.clear_sent();

  // So is a write the drive refuses; the image is unchanged.
  reopen_drive_as(image, O_RDONLY);
  hub.push(make_request(1, 0, "lost", handle("wr-error")));
  nbd_handler(&hub.connection, MG_EV_READ, nullptr);
  CHECK(hub.connection.recv.len == 0);
  CHECK(hub.connection.send.len == sizeof(nbd_rep));
  check_reply(hub, 0, handle("wr-error"), EIO);
  CHECK(image.read_at(0, 4) == image.contents().substr(0, 4));
  hub.clear_sent();

  // The connection stays in step: the next request on it succeeds.
  reopen_drive_as(image, O_RDWR);
  hub.push(make_request(0, 0, "", handle("rd-again"), 4));
  nbd_handler(&hub.connection, MG_EV_READ, nullptr);
  CHECK(hub.connection.send.len == sizeof(nbd_rep) + 4);
  check_reply(hub, 0, handle("rd-again"));
  CHECK(!hub.connection.is_closing);

  nbd_handler(&hub.connection, MG_EV_CLOSE, nullptr);
  reset_nbd_state();
}

void test_mock_drive_write_past_the_end_fails() {
  reset_nbd_state();
  g_mock_drives = true;
  g_active_drive = "MOCK:\\\\USB0";
  g_mock_data.clear();
  CHECK(open_session_drive());
  FakeConnection hub;
  nbd_handler(&hub.connection, MG_EV_ACCEPT, nullptr);
  hub.clear_sent();
  hub.push(make_request(1, kMockDriveBytes - 2, "tail", handle("pastend")));
  nbd_handler(&hub.connection, MG_EV_READ, nullptr);
  CHECK(hub.connection.send.len == sizeof(nbd_rep));
  check_reply(hub, 0, handle("pastend"), EIO);
  nbd_handler(&hub.connection, MG_EV_CLOSE, nullptr);
  g_mock_drives = false;
  g_mock_data.clear();
  reset_nbd_state();
}

// A loopback port nothing listens on, for a listener under test: IPv4
// (tcp://127.0.0.1:port) or IPv6 (tcp://[::1]:port).
std::string free_listen_url(bool ipv6 = false) {
  const int probe = socket(ipv6 ? AF_INET6 : AF_INET, SOCK_STREAM, 0);
  sockaddr_storage address{};
  socklen_t length = 0;
  if (ipv6) {
    auto *v6 = reinterpret_cast<sockaddr_in6 *>(&address);
    v6->sin6_family = AF_INET6;
    v6->sin6_addr = in6addr_loopback;
    length = sizeof(*v6);
  } else {
    auto *v4 = reinterpret_cast<sockaddr_in *>(&address);
    v4->sin_family = AF_INET;
    v4->sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    length = sizeof(*v4);
  }
  if (probe < 0 || bind(probe, reinterpret_cast<sockaddr *>(&address), length) != 0 ||
      getsockname(probe, reinterpret_cast<sockaddr *>(&address), &length) != 0) {
    throw std::runtime_error("no free port");
  }
  close(probe);
  const uint16_t port = ipv6 ? reinterpret_cast<sockaddr_in6 *>(&address)->sin6_port
                             : reinterpret_cast<sockaddr_in *>(&address)->sin_port;
  return std::string(ipv6 ? "tcp://[::1]:" : "tcp://127.0.0.1:") + std::to_string(ntohs(port));
}

// The client's hub WebSocket, with a real event manager behind it.
struct HubSession {
  mg_mgr manager{};
  FakeConnection hub;
  std::string listen_url = free_listen_url();
  std::string listen6_url = free_listen_url(true);

  HubSession() {
    reset_nbd_state();
    g_offered_drives.clear();
    mg_mgr_init(&manager);
    hub.connection.mgr = &manager;
    hub.connection.rem = ipv4("127.0.0.1");
    g_nbd_listen_url = listen_url.c_str();
    g_nbd_listen6_url = listen6_url.c_str();
  }

  ~HubSession() {
    mg_mgr_free(&manager);
    reset_nbd_state();
    g_nbd_listen_url = "tcp://0.0.0.0:10809";
    g_nbd_listen6_url = "tcp://[::]:10809";
    g_configured_drive.clear();
    g_offered_drives.clear();
  }

  // Run the client as `--drive <path>` does and let the hub list its drives:
  // from then on the hub may ask for that path.
  void offer(const std::string &path) {
    g_configured_drive = path;
    command("{\"cmd\":\"list\"}");
    hub.clear_sent();
  }

  void command(const std::string &json) {
    mg_ws_message message{};
    message.data = mg_str_n(json.data(), json.size());
    ws_handler(&hub.connection, MG_EV_WS_MSG, &message);
  }

  std::string sent() const {
    return std::string(reinterpret_cast<const char *>(hub.connection.send.buf), hub.connection.send.len);
  }

  size_t count_sent(const std::string &text) const {
    const std::string all = sent();
    size_t count = 0;
    for (size_t at = all.find(text); at != std::string::npos; at = all.find(text, at + 1)) ++count;
    return count;
  }

  // Connect to the client's NBD port as the hub does, over IPv4 or IPv6; the
  // bytes of the handshake that arrive (152 when served), or 0 when refused.
  size_t nbd_handshake_bytes(bool ipv6 = false) {
    const std::string &url = ipv6 ? listen6_url : listen_url;
    const uint16_t port = htons(static_cast<uint16_t>(std::stoi(url.substr(url.rfind(':') + 1))));
    const int fd = socket(ipv6 ? AF_INET6 : AF_INET, SOCK_STREAM, 0);
    sockaddr_storage address{};
    socklen_t length = 0;
    if (ipv6) {
      auto *v6 = reinterpret_cast<sockaddr_in6 *>(&address);
      v6->sin6_family = AF_INET6;
      v6->sin6_port = port;
      v6->sin6_addr = in6addr_loopback;
      length = sizeof(*v6);
    } else {
      auto *v4 = reinterpret_cast<sockaddr_in *>(&address);
      v4->sin_family = AF_INET;
      v4->sin_port = port;
      v4->sin_addr.s_addr = htonl(INADDR_LOOPBACK);
      length = sizeof(*v4);
    }
    size_t received = 0;
    if (fd >= 0 && connect(fd, reinterpret_cast<sockaddr *>(&address), length) == 0) {
      fcntl(fd, F_SETFL, O_NONBLOCK);
      char buffer[256];
      for (int i = 0; i < 400 && received < 152; ++i) {
        mg_mgr_poll(&manager, 5);
        const ssize_t count = recv(fd, buffer, sizeof(buffer), 0);
        if (count == 0) break;
        if (count > 0) received += static_cast<size_t>(count);
      }
    }
    if (fd >= 0) close(fd);
    for (int i = 0; i < 5; ++i) mg_mgr_poll(&manager, 5);
    return received;
  }
};

void test_serve_holds_the_drive_for_the_session() {
  TemporaryImage image;
  HubSession session;
  session.offer(image.path());
  session.command("{\"cmd\":\"serve\",\"path\":\"" + image.path() + "\"}");
  // The drive is opened when the hub asks for it, before any NBD connection.
  CHECK(session.sent().find("\"type\":\"ready\"") != std::string::npos);
  CHECK(g_drive_is_open);
  CHECK(g_fd >= 0);
  CHECK(g_drive_size == image.contents().size());

  FakeConnection nbd;
  nbd_handler(&nbd.connection, MG_EV_ACCEPT, nullptr);
  CHECK(nbd.connection.send.len == 152);
  CHECK(!nbd.connection.is_closing);
  nbd_handler(&nbd.connection, MG_EV_CLOSE, nullptr);
  CHECK(!g_drive_is_open);
  CHECK(g_fd == -1);
}

void test_serve_of_an_unopenable_drive_is_refused() {
  TemporaryImage image;
  HubSession session;
  session.offer(image.path() + ".missing");
  session.command("{\"cmd\":\"serve\",\"path\":\"" + image.path() + ".missing\"}");
  const std::string sent = session.sent();
  CHECK(sent.find("\"type\":\"ready\"") == std::string::npos);
  CHECK(sent.find("\"type\":\"error\"") != std::string::npos);
  CHECK(!g_drive_is_open);
  CHECK(g_nbd_listener == nullptr);
}

// The hub names the path to serve, and this program opens it read-write with
// its own rights: a path it did not offer could be any file on this PC.
void test_only_an_offered_drive_is_served() {
  TemporaryImage image;
  TemporaryImage other;  // stands for a file on this PC that is no drive
  HubSession session;
  const std::string serve_image = "{\"cmd\":\"serve\",\"path\":\"" + image.path() + "\"}";
  const std::string serve_other = "{\"cmd\":\"serve\",\"path\":\"" + other.path() + "\"}";

  // Before the hub has been sent a drive list it may ask for nothing, not
  // even the --drive path.
  g_configured_drive = image.path();
  session.command(serve_image);
  CHECK(session.count_sent("\"type\":\"error\"") == 1);
  CHECK(session.count_sent("\"type\":\"ready\"") == 0);
  CHECK(!g_drive_is_open);
  CHECK(g_fd == -1);
  CHECK(g_nbd_listener == nullptr);

  // A path that is not in the list is refused with an error, so that the hub
  // does not wait for a "ready"; the file is neither opened nor changed.
  session.offer(image.path());
  session.command(serve_other);
  CHECK(session.count_sent("\"type\":\"error\"") == 1);
  CHECK(session.count_sent("\"type\":\"ready\"") == 0);
  CHECK(!g_drive_is_open);
  CHECK(g_fd == -1);
  CHECK(g_nbd_listener == nullptr);
  for (const char *path : {"/etc/passwd", "", "/", "../../etc/shadow"}) {
    session.command(std::string("{\"cmd\":\"serve\",\"path\":\"") + path + "\"}");
    CHECK(!g_drive_is_open);
    CHECK(g_fd == -1);
  }
  // A longer or shorter path than the one offered is a different path.
  session.command("{\"cmd\":\"serve\",\"path\":\"" + image.path() + "/\"}");
  session.command("{\"cmd\":\"serve\",\"path\":\"" + image.path().substr(0, image.path().size() - 1) + "\"}");
  CHECK(session.count_sent("\"type\":\"ready\"") == 0);
  CHECK(!g_drive_is_open);
  session.hub.clear_sent();

  // The offered drive is served, and a refused request leaves that session alone.
  session.command(serve_image);
  CHECK(session.count_sent("\"type\":\"ready\"") == 1);
  CHECK(g_drive_is_open);
  const int served_fd = g_fd;
  session.command(serve_other);
  CHECK(session.count_sent("\"type\":\"error\"") == 1);
  CHECK(g_drive_is_open);
  CHECK(g_fd == served_fd);
  CHECK(g_active_drive == image.path());
  CHECK(other.read_at(0, 8) == other.contents().substr(0, 8));
  session.command("{\"cmd\":\"stop\"}");
  CHECK(!g_drive_is_open);

  // A new list replaces the old one: a drive no longer offered is refused.
  session.offer(other.path());
  session.command(serve_image);
  CHECK(session.count_sent("\"type\":\"error\"") == 1);
  CHECK(!g_drive_is_open);
  session.command(serve_other);
  CHECK(session.count_sent("\"type\":\"ready\"") == 1);
  session.command("{\"cmd\":\"stop\"}");
  session.hub.clear_sent();

  // A new hub connection starts with nothing offered, until it asks for the list.
  ws_handler(&session.hub.connection, MG_EV_WS_OPEN, nullptr);
  session.command(serve_other);
  CHECK(session.count_sent("\"type\":\"error\"") == 1);
  CHECK(session.count_sent("\"type\":\"ready\"") == 0);
  CHECK(!g_drive_is_open);
  g_hub_opened = false;
}

// The mock drive is offered and served like any other.
void test_the_mock_drive_is_served_once_listed() {
  HubSession session;
  g_mock_drives = true;
  g_mock_data.clear();
  const std::string serve = "{\"cmd\":\"serve\",\"path\":\"MOCK:\\\\\\\\USB0\"}";
  session.command(serve);
  CHECK(session.count_sent("\"type\":\"error\"") == 1);
  CHECK(!g_drive_is_open);
  session.hub.clear_sent();
  session.command("{\"cmd\":\"list\"}");
  session.command(serve);
  CHECK(session.count_sent("\"type\":\"ready\"") == 1);
  CHECK(g_drive_is_open);
  CHECK(g_drive_size == kMockDriveBytes);
  session.command("{\"cmd\":\"stop\"}");
  g_mock_drives = false;
  g_mock_data.clear();
}

// A drive the scan offers is a disk: anything else at that path is refused.
// Only a --drive path, which this PC's own user chose, may be an image file.
void test_a_scanned_drive_must_be_a_disk() {
  TemporaryImage image;
  HubSession session;
  g_offered_drives.push_back(image.path());  // as if the scan had listed it
  session.command("{\"cmd\":\"serve\",\"path\":\"" + image.path() + "\"}");
  CHECK(session.count_sent("\"type\":\"error\"") == 1);
  CHECK(session.count_sent("\"type\":\"ready\"") == 0);
  CHECK(!g_drive_is_open);
  CHECK(g_fd == -1);
  CHECK(image.read_at(0, 8) == image.contents().substr(0, 8));
}

void test_every_serve_request_is_served() {
  TemporaryImage image;
  HubSession session;
  session.offer(image.path());
  const std::string serve = "{\"cmd\":\"serve\",\"path\":\"" + image.path() + "\"}";
  session.command(serve);
  CHECK(session.count_sent("\"type\":\"ready\"") == 1);
  CHECK(session.nbd_handshake_bytes() == 152);

  // Unmount, then mount again: the NBD port must be listening again at once.
  session.command("{\"cmd\":\"stop\"}");
  CHECK(!g_drive_is_open);
  session.command(serve);
  CHECK(session.count_sent("\"type\":\"ready\"") == 2);
  CHECK(session.nbd_handshake_bytes() == 152);

  // So must a request that replaces a session the hub never stopped.
  session.command(serve);
  session.command(serve);
  CHECK(session.count_sent("\"type\":\"ready\"") == 4);
  CHECK(session.count_sent("\"type\":\"error\"") == 0);
  CHECK(session.nbd_handshake_bytes() == 152);
}

void test_stop_lets_the_hub_finish_with_the_drive() {
  TemporaryImage image;
  HubSession session;
  session.offer(image.path());
  session.command("{\"cmd\":\"serve\",\"path\":\"" + image.path() + "\"}");
  FakeConnection nbd;
  nbd_handler(&nbd.connection, MG_EV_ACCEPT, nullptr);
  nbd.clear_sent();

  // The hub sends stop before it has ejected and disconnected the drive:
  // its connection, and the drive, must stay up until then.
  session.command("{\"cmd\":\"stop\"}");
  CHECK(!nbd.connection.is_closing);
  CHECK(g_drive_is_open);
  const std::string payload = "last";
  nbd.push(make_request(1, 8, payload, handle("lastwrit")));
  nbd_handler(&nbd.connection, MG_EV_READ, nullptr);
  check_reply(nbd, 0, handle("lastwrit"));
  CHECK(image.read_at(8, payload.size()) == payload);
  nbd.clear_sent();

  // No one else gets in meanwhile.
  FakeConnection late;
  nbd_handler(&late.connection, MG_EV_ACCEPT, nullptr);
  CHECK(late.connection.is_closing);
  nbd_handler(&late.connection, MG_EV_CLOSE, nullptr);
  CHECK(g_drive_is_open);

  // NBD_CMD_DISC: queued replies go out, then the connection and session end.
  std::vector<unsigned char> frames = make_request(0, 0, "", handle("read-end"), 4);
  const auto disconnect = make_request(2, 0, "", handle("disc"), 0);
  frames.insert(frames.end(), disconnect.begin(), disconnect.end());
  nbd.push(frames);
  nbd_handler(&nbd.connection, MG_EV_READ, nullptr);
  CHECK(nbd.connection.is_draining);
  CHECK(!nbd.connection.is_closing);
  CHECK(nbd.connection.send.len == sizeof(nbd_rep) + 4);
  check_reply(nbd, 0, handle("read-end"));
  nbd_handler(&nbd.connection, MG_EV_CLOSE, nullptr);
  CHECK(!g_drive_is_open);
  CHECK(g_fd == -1);
}

void test_hub_names_resolve_with_the_system_resolver() {
  CHECK(resolve_host("localhost") == "127.0.0.1");
  CHECK(hub_connect_url("wss://localhost:8443/ws/client") == "wss://127.0.0.1:8443/ws/client");
  CHECK(hub_connect_url("wss://localhost/ws/client") == "wss://127.0.0.1/ws/client");
  CHECK(hub_connect_url("wss://192.168.1.50/ws/client") == "wss://192.168.1.50/ws/client");
  CHECK(hub_connect_url("wss://[::1]:443/ws/client") == "wss://[::1]:443/ws/client");
  CHECK(with_host_header("GET / HTTP/1.1\r\nUpgrade: websocket\r\nHost: 10.0.0.2\r\nX: y\r\n\r\n",
                         "10.0.0.2", "kvm.lab") ==
        "GET / HTTP/1.1\r\nUpgrade: websocket\r\nHost: kvm.lab\r\nX: y\r\n\r\n");

  // The connection goes to the resolved address and still names the hub.
  const int listener = socket(AF_INET, SOCK_STREAM, 0);
  sockaddr_in address{};
  address.sin_family = AF_INET;
  address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
  socklen_t length = sizeof(address);
  CHECK(bind(listener, reinterpret_cast<sockaddr *>(&address), sizeof(address)) == 0);
  CHECK(getsockname(listener, reinterpret_cast<sockaddr *>(&address), &length) == 0);
  CHECK(listen(listener, 1) == 0);
  fcntl(listener, F_SETFL, O_NONBLOCK);
  const std::string saved_url = g_server_url;
  g_server_url = "ws://localhost:" + std::to_string(ntohs(address.sin_port)) + "/ws/client";
  mg_mgr manager{};
  mg_mgr_init(&manager);
  CHECK(connect_hub(&manager) != nullptr);
  std::string request;
  int accepted = -1;
  for (int i = 0; i < 400 && request.find("\r\n\r\n") == std::string::npos; ++i) {
    mg_mgr_poll(&manager, 5);
    if (accepted < 0) {
      accepted = accept(listener, nullptr, nullptr);
      if (accepted >= 0) fcntl(accepted, F_SETFL, O_NONBLOCK);
      continue;
    }
    char buffer[1024];
    const ssize_t count = recv(accepted, buffer, sizeof(buffer), 0);
    if (count > 0) request.append(buffer, static_cast<size_t>(count));
  }
  CHECK(request.rfind("GET /ws/client HTTP/1.1\r\n", 0) == 0);
  CHECK(request.find("\r\nHost: localhost\r\n") != std::string::npos);
  if (accepted >= 0) close(accepted);
  close(listener);
  mg_mgr_free(&manager);
  g_server_url = saved_url;
  g_client_done = false;
}

void test_only_the_hub_gets_the_drive() {
  TemporaryImage image;
  HubSession session;
  session.hub.connection.rem = ipv4("10.0.0.5");
  session.offer(image.path());
  session.command("{\"cmd\":\"serve\",\"path\":\"" + image.path() + "\"}");
  CHECK(g_drive_is_open);

  FakeConnection stranger;
  stranger.connection.rem = ipv4("10.0.0.9");
  nbd_handler(&stranger.connection, MG_EV_ACCEPT, nullptr);
  CHECK(stranger.connection.is_closing);
  CHECK(stranger.connection.send.len == 0);
  nbd_handler(&stranger.connection, MG_EV_CLOSE, nullptr);
  CHECK(g_drive_is_open);

  FakeConnection hub;
  hub.connection.rem = ipv4("10.0.0.5");
  nbd_handler(&hub.connection, MG_EV_ACCEPT, nullptr);
  CHECK(!hub.connection.is_closing);
  CHECK(hub.connection.send.len == 152);

  // Not even the hub's address gets a second connection while one is open,
  // and its closing leaves the session's drive open.
  FakeConnection again;
  again.connection.rem = ipv4("10.0.0.5");
  nbd_handler(&again.connection, MG_EV_ACCEPT, nullptr);
  CHECK(again.connection.is_closing);
  nbd_handler(&again.connection, MG_EV_CLOSE, nullptr);
  CHECK(g_drive_is_open);
  CHECK(g_nbd_client_count == 1);

  nbd_handler(&hub.connection, MG_EV_CLOSE, nullptr);
  CHECK(!g_drive_is_open);
}

// A stand-in hub that accepts the client's WebSocket and then drops it.
int hub_upgrades = 0;
void dropping_hub(mg_connection *c, int ev, void *ev_data) {
  if (ev == MG_EV_HTTP_MSG) {
    mg_ws_upgrade(c, static_cast<mg_http_message *>(ev_data), nullptr);
    ++hub_upgrades;
    c->is_draining = 1;
  }
}

void test_client_reconnects_after_losing_the_hub() {
  mg_mgr manager{};
  mg_mgr_init(&manager);
  const std::string hub_url = free_listen_url();
  CHECK(mg_http_listen(&manager, ("http://" + hub_url.substr(6)).c_str(), dropping_hub, nullptr) != nullptr);
  const std::string saved_url = g_server_url;
  g_server_url = "ws://" + hub_url.substr(6) + "/ws/client";
  hub_upgrades = 0;
  CHECK(run_hub_client(&manager, 50, 3) == 1);
  CHECK(hub_upgrades == 3);
  mg_mgr_free(&manager);

  // A hub that is not there at all is reported once, not retried for ever.
  mg_mgr_init(&manager);
  g_server_url = "ws://" + free_listen_url().substr(6) + "/ws/client";
  const uint64_t started = mg_millis();
  CHECK(run_hub_client(&manager, 60000, 3) == 1);
  CHECK(mg_millis() - started < 30000);
  mg_mgr_free(&manager);
  g_server_url = saved_url;
  g_client_done = false;
}

void test_configured_drive_is_the_only_one_offered() {
  g_configured_drive = "/tmp/pikvm-configured.img";
  char *json = scan_drives_json();
  cJSON *message = cJSON_Parse(json);
  std::free(json);
  const cJSON *drives = cJSON_GetObjectItem(message, "data");
  CHECK(cJSON_GetArraySize(drives) == 1);
  const cJSON *path = cJSON_GetObjectItem(cJSON_GetArrayItem(drives, 0), "path");
  CHECK(cJSON_IsString(path) && std::string(path->valuestring) == g_configured_drive);
  cJSON_Delete(message);
  g_configured_drive.clear();
}

void test_disks_in_use_are_recognised() {
  const std::string mounts =
      "/dev/sda2 / ext4 rw 0 0\n"
      "tmpfs /run tmpfs rw 0 0\n"
      "/dev/nvme0n1p1 /boot/efi vfat rw 0 0\n";
  CHECK(mount_table_uses_disk(mounts, "sda"));
  CHECK(mount_table_uses_disk(mounts, "nvme0n1"));
  CHECK(!mount_table_uses_disk(mounts, "sdb"));
  CHECK(!mount_table_uses_disk("/dev/sdab1 /data ext4 rw 0 0\n", "sda"));
  CHECK(mount_table_uses_disk("/dev/sdc /mnt ext4 rw 0 0", "sdc"));
  const std::string swaps =
      "Filename\t\t\t\tType\t\tSize\tUsed\tPriority\n/dev/sdd3\t\t\t\tpartition\t1\t0\t-2\n";
  CHECK(mount_table_uses_disk(swaps, "sdd"));
}

// An address as an accepted connection has it. Mongoose's mg_aton cannot
// read a zone (fe80::1%3), so one is parsed here.
mg_addr address(const char *text) {
  mg_addr result{};
  const std::string host = text;
  const size_t percent = host.find('%');
  if (percent == std::string::npos) {
    CHECK(mg_aton(mg_str(text), &result));
    return result;
  }
  CHECK(inet_pton(AF_INET6, host.substr(0, percent).c_str(), result.ip) == 1);
  result.is_ip6 = true;
  result.scope_id = static_cast<uint8_t>(std::stoi(host.substr(percent + 1)));
  return result;
}

// Whether an NBD connection from `from` gets the drive of a hub at `hub`.
bool hub_gets_the_drive(const char *hub, const char *from) {
  TemporaryImage image;
  HubSession session;
  session.hub.connection.rem = address(hub);
  session.offer(image.path());
  session.command("{\"cmd\":\"serve\",\"path\":\"" + image.path() + "\"}");
  CHECK(session.count_sent("\"type\":\"ready\"") == 1);
  FakeConnection nbd;
  nbd.connection.rem = address(from);
  nbd_handler(&nbd.connection, MG_EV_ACCEPT, nullptr);
  const bool served = !nbd.connection.is_closing && nbd.connection.send.len == 152;
  nbd_handler(&nbd.connection, MG_EV_CLOSE, nullptr);
  return served;
}

void test_only_the_hub_gets_the_drive_over_ipv6() {
  CHECK(hub_gets_the_drive("2001:db8::5", "2001:db8::5"));
  CHECK(hub_gets_the_drive("[2001:db8::5]", "2001:db8:0:0:0:0:0:5"));
  CHECK(!hub_gets_the_drive("2001:db8::5", "2001:db8::9"));
  CHECK(!hub_gets_the_drive("2001:db8::5", "10.0.0.5"));
  // A link-local hub: the zone is this PC's interface, not part of the address.
  CHECK(hub_gets_the_drive("fe80::5%3", "fe80::5%3"));
  CHECK(hub_gets_the_drive("fe80::5%3", "fe80::5"));
  CHECK(!hub_gets_the_drive("fe80::5%3", "fe80::9%3"));
  // An IPv4-mapped address is the IPv4 address, whichever side has it.
  CHECK(hub_gets_the_drive("10.0.0.5", "::ffff:10.0.0.5"));
  CHECK(hub_gets_the_drive("::ffff:10.0.0.5", "10.0.0.5"));
  CHECK(!hub_gets_the_drive("::ffff:10.0.0.5", "10.0.0.9"));
  // A hub on this PC may connect from any local address, in either family.
  CHECK(hub_gets_the_drive("::1", "10.0.0.9"));
  CHECK(hub_gets_the_drive("::ffff:127.0.0.1", "2001:db8::9"));
}

void test_the_drive_is_served_over_ipv4_and_ipv6() {
  TemporaryImage image;
  HubSession session;
  session.offer(image.path());
  const std::string serve = "{\"cmd\":\"serve\",\"path\":\"" + image.path() + "\"}";
  session.command(serve);
  CHECK(g_nbd_listener != nullptr);
  CHECK(g_nbd_listener6 != nullptr);
  CHECK(session.nbd_handshake_bytes(true) == 152);
  session.command(serve);
  CHECK(session.nbd_handshake_bytes(false) == 152);

  // A hub reached over IPv6 needs the IPv6 listener; one over IPv4 does not.
  session.command("{\"cmd\":\"stop\"}");
  mg_mgr_free(&session.manager);
  mg_mgr_init(&session.manager);
  g_nbd_listener = g_nbd_listener6 = nullptr;
  // Something else holds the IPv6 port.
  const int holder = socket(AF_INET6, SOCK_STREAM, 0);
  sockaddr_in6 held{};
  held.sin6_family = AF_INET6;
  held.sin6_addr = in6addr_loopback;
  socklen_t held_length = sizeof(held);
  CHECK(bind(holder, reinterpret_cast<sockaddr *>(&held), sizeof(held)) == 0);
  CHECK(getsockname(holder, reinterpret_cast<sockaddr *>(&held), &held_length) == 0);
  CHECK(listen(holder, 1) == 0);
  const std::string held_url = "tcp://[::1]:" + std::to_string(ntohs(held.sin6_port));
  g_nbd_listen6_url = held_url.c_str();
  session.hub.connection.rem = address("::1");
  session.hub.clear_sent();
  session.command(serve);
  CHECK(g_nbd_listener6 == nullptr);
  CHECK(session.count_sent("\"type\":\"error\"") == 1);
  CHECK(!g_drive_is_open);
  session.hub.connection.rem = address("127.0.0.1");
  session.hub.clear_sent();
  session.command(serve);
  CHECK(session.count_sent("\"type\":\"ready\"") == 1);
  CHECK(session.nbd_handshake_bytes(false) == 152);
  close(holder);
}

void test_hub_urls_with_ipv6_addresses() {
  CHECK(is_ip_literal("192.168.1.50"));
  CHECK(is_ip_literal("[::1]"));
  CHECK(is_ip_literal("[2001:db8::abcd]"));
  CHECK(is_ip_literal("[fe80::1%25eth0]"));
  CHECK(!is_ip_literal("kvm.lab"));
  CHECK(!is_ip_literal("abcd"));
  CHECK(!is_ip_literal("[kvm.lab]"));


  CHECK(hub_connect_url("wss://[2001:db8::1]/ws/client") == "wss://[2001:db8::1]/ws/client");
  CHECK(hub_connect_url("wss://[2001:db8::1]:8443/ws/client") == "wss://[2001:db8::1]:8443/ws/client");
  // Mongoose drops a zone, so a link-local hub is refused rather than dialled
  // at the wrong address.
  CHECK(hub_connect_url("wss://[fe80::1%25eth0]/ws/client").empty());
  const std::string saved_url = g_server_url;
  g_server_url = "wss://[fe80::1%25eth0]/ws/client";
  mg_mgr manager{};
  mg_mgr_init(&manager);
  CHECK(connect_hub(&manager) == nullptr);
  mg_mgr_free(&manager);
  g_server_url = saved_url;
}

// The client reaches a hub at an IPv6 address, naming it in the Host header.
void test_client_connects_to_an_ipv6_hub() {
  const int listener = socket(AF_INET6, SOCK_STREAM, 0);
  sockaddr_in6 address{};
  address.sin6_family = AF_INET6;
  address.sin6_addr = in6addr_loopback;
  socklen_t length = sizeof(address);
  CHECK(bind(listener, reinterpret_cast<sockaddr *>(&address), sizeof(address)) == 0);
  CHECK(getsockname(listener, reinterpret_cast<sockaddr *>(&address), &length) == 0);
  CHECK(listen(listener, 1) == 0);
  fcntl(listener, F_SETFL, O_NONBLOCK);
  const std::string saved_url = g_server_url;
  g_server_url = "ws://[::1]:" + std::to_string(ntohs(address.sin6_port)) + "/ws/client";
  mg_mgr manager{};
  mg_mgr_init(&manager);
  CHECK(connect_hub(&manager) != nullptr);
  std::string request;
  int accepted = -1;
  for (int i = 0; i < 400 && request.find("\r\n\r\n") == std::string::npos; ++i) {
    mg_mgr_poll(&manager, 5);
    if (accepted < 0) {
      accepted = accept(listener, nullptr, nullptr);
      if (accepted >= 0) fcntl(accepted, F_SETFL, O_NONBLOCK);
      continue;
    }
    char buffer[1024];
    const ssize_t count = recv(accepted, buffer, sizeof(buffer), 0);
    if (count > 0) request.append(buffer, static_cast<size_t>(count));
  }
  CHECK(request.rfind("GET /ws/client HTTP/1.1\r\n", 0) == 0);
  CHECK(request.find("\r\nHost: [::1]\r\n") != std::string::npos);
  if (accepted >= 0) close(accepted);
  close(listener);
  mg_mgr_free(&manager);
  g_server_url = saved_url;
  g_client_done = false;
}

// The hub's end of a real NBD connection, so that mongoose's own buffering is
// what takes the bytes. Both ends run on this thread.
struct HubNbd {
  mg_mgr &manager;
  int fd;

  HubNbd(HubSession &session) : manager(session.manager), fd(socket(AF_INET, SOCK_STREAM, 0)) {
    sockaddr_in address{};
    address.sin_family = AF_INET;
    address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    address.sin_port = htons(static_cast<uint16_t>(
        std::stoi(session.listen_url.substr(session.listen_url.rfind(':') + 1))));
    CHECK(connect(fd, reinterpret_cast<sockaddr *>(&address), sizeof(address)) == 0);
    fcntl(fd, F_SETFL, O_NONBLOCK);
    CHECK(receive(152).size() == 152);
  }
  ~HubNbd() {
    close(fd);
    for (int i = 0; i < 5; ++i) mg_mgr_poll(&manager, 5);
  }

  // Fewer bytes than asked for when the client closes or stalls.
  std::string receive(size_t wanted) {
    std::string result;
    for (int idle = 0; result.size() < wanted && idle < 1000;) {
      mg_mgr_poll(&manager, 1);
      char buffer[65536];
      const ssize_t n = recv(fd, buffer, std::min(sizeof(buffer), wanted - result.size()), 0);
      if (n == 0) break;
      if (n > 0) result.append(buffer, static_cast<size_t>(n)), idle = 0;
      else ++idle;
    }
    return result;
  }

  // The reply's error number, or -1 without a reply.
  int request(uint32_t type, uint64_t offset, const std::string &payload, uint32_t length) {
    const auto frame = make_request(type, offset, payload, handle("large"), length);
    size_t sent = 0;
    for (int idle = 0; sent < frame.size() && idle < 1000;) {
      const ssize_t n = send(fd, frame.data() + sent, frame.size() - sent, MSG_NOSIGNAL);
      if (n > 0) sent += static_cast<size_t>(n), idle = 0;
      else if (errno != EAGAIN) break;
      else ++idle;
      mg_mgr_poll(&manager, 1);
    }
    const std::string bytes = receive(sizeof(nbd_rep));
    if (bytes.size() != sizeof(nbd_rep)) return -1;
    nbd_rep reply{};
    std::memcpy(&reply, bytes.data(), sizeof(reply));
    return static_cast<int>(ntohl(reply.err));
  }
};

void serve_mock_drive(HubSession &session) {
  g_mock_drives = true;
  g_mock_data.clear();
  session.command("{\"cmd\":\"list\"}");
  session.command("{\"cmd\":\"serve\",\"path\":\"MOCK:\\\\\\\\USB0\"}");
  CHECK(g_drive_is_open);
}

// Linux sends writes of several MiB when it flushes its cache; nbd allows 32.
void test_large_writes_are_taken_whole() {
  {
    HubSession session;
    serve_mock_drive(session);
    HubNbd hub(session);
    const std::string payload(4u << 20, 'x');
    CHECK(hub.request(1, 512, payload, payload.size()) == 0);
    CHECK(hub.request(0, 4u << 20, "", 512) == 0);
    CHECK(hub.receive(512) == std::string(512, 'x'));
    // The largest there is does not fit this 16 MiB drive: an I/O error, and
    // the connection goes on.
    const std::string largest(32u << 20, 'y');
    CHECK(hub.request(1, 0, largest, largest.size()) == 5);
    CHECK(hub.request(0, 0, "", 512) == 0);
    CHECK(hub.receive(512).size() == 512);
  }
  g_mock_drives = false;
  g_mock_data.clear();
}

void test_requests_over_the_limit_are_refused() {
  const uint32_t too_long = (32u << 20) + 1;
  for (const uint32_t type : {0u, 1u}) {
    reset_nbd_state();
    TemporaryImage image;
    g_fd = open(image.path().c_str(), O_RDWR);
    g_drive_is_open = true;
    g_drive_size = image.contents().size();
    FakeConnection fake;
    fake.push(make_request(type, 0, type == 1 ? "abc" : "", handle("toolong"), too_long));
    nbd_handler(&fake.connection, MG_EV_READ, nullptr);
    check_reply(fake, 0, handle("toolong"), 22);
    CHECK(fake.connection.send.len == sizeof(nbd_rep));
    CHECK(fake.connection.recv.len == 0);
    // A refused write ends the connection: its payload was not taken.
    CHECK(static_cast<bool>(fake.connection.is_draining) == (type == 1));
    CHECK(!fake.connection.is_closing);
    CHECK(image.read_at(0, image.contents().size()) == image.contents());
    close_drive();
  }
}

void run_test(const char *name, void (*test)()) {
  ++test_cases;
  const int before = failures;
  try {
    test();
  } catch (const std::exception &error) {
    std::cerr << name << ": unexpected exception: " << error.what() << '\n';
    ++failures;
  }
  std::cout << (failures == before ? "PASS " : "FAIL ") << name << '\n';
}

}  // namespace

int main() {
  run_test("temporary-file raw drive I/O", test_raw_file_io);
  run_test("mock drive NBD backing storage", test_mock_drive_has_backing_storage);
  run_test("NBD handshake, fragmented framing, read/write, and disconnect", test_nbd_handshake_and_framed_io);
  run_test("invalid NBD requests and drive-open failure", test_invalid_and_unopenable_requests_close);
  run_test("drive read and write errors are reported as EIO", test_drive_errors_reach_the_hub);
  run_test("mock drive write past the end is reported as EIO", test_mock_drive_write_past_the_end_fails);
  run_test("serve opens the drive and holds it for the session", test_serve_holds_the_drive_for_the_session);
  run_test("serve of a drive that cannot be opened reports an error", test_serve_of_an_unopenable_drive_is_refused);
  run_test("only a drive the client offered is served", test_only_an_offered_drive_is_served);
  run_test("the mock drive is served once it has been listed", test_the_mock_drive_is_served_once_listed);
  run_test("a scanned drive that is not a disk is refused", test_a_scanned_drive_must_be_a_disk);
  run_test("disks with mounted or swap partitions are in use", test_disks_in_use_are_recognised);
  run_test("every serve request is answered and served", test_every_serve_request_is_served);
  run_test("stop waits for the hub's NBD disconnect", test_stop_lets_the_hub_finish_with_the_drive);
  run_test("hub names resolve with the system resolver", test_hub_names_resolve_with_the_system_resolver);
  run_test("only the hub gets one NBD connection", test_only_the_hub_gets_the_drive);
  run_test("only the hub gets the drive over IPv6 and mapped IPv4", test_only_the_hub_gets_the_drive_over_ipv6);
  run_test("the drive is served over IPv4 and IPv6", test_the_drive_is_served_over_ipv4_and_ipv6);
  run_test("hub URLs with IPv6 addresses and zones", test_hub_urls_with_ipv6_addresses);
  run_test("the client connects to an IPv6 hub", test_client_connects_to_an_ipv6_hub);
  run_test("the client reconnects after losing the hub", test_client_reconnects_after_losing_the_hub);
  run_test("--drive offers only the configured drive", test_configured_drive_is_the_only_one_offered);
  run_test("large NBD writes are taken whole", test_large_writes_are_taken_whole);
  run_test("NBD requests over 32 MiB are refused", test_requests_over_the_limit_are_refused);
  std::cout << test_cases << " test cases, " << checks << " checks, " << failures
            << " failure(s)\n";
  return failures == 0 ? 0 : 1;
}
