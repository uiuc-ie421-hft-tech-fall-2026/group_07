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
  g_nbd_client_count = 0;
  std::fill(std::begin(g_nbd_clients), std::end(g_nbd_clients), nullptr);
  g_drive_is_open = false;
  g_drive_size = 0;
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

  FakeConnection second;
  nbd_handler(&second.connection, MG_EV_ACCEPT, nullptr);
  CHECK(!second.connection.is_closing);
  CHECK(g_nbd_client_count == 2);
  CHECK(g_drive_is_open);
  CHECK(second.connection.send.len == 152);

  nbd_handler(&first.connection, MG_EV_CLOSE, nullptr);
  CHECK(g_nbd_client_count == 1);
  CHECK(g_drive_is_open);
  CHECK(g_fd >= 0);
  nbd_handler(&second.connection, MG_EV_CLOSE, nullptr);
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

  g_active_drive = image.path() + ".missing";
  FakeConnection no_drive;
  nbd_handler(&no_drive.connection, MG_EV_ACCEPT, nullptr);
  CHECK(no_drive.connection.is_closing);
  CHECK(no_drive.connection.send.len == 0);
  CHECK(g_nbd_client_count == 1);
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
  std::cout << test_cases << " test cases, " << checks << " checks, " << failures
            << " failure(s)\n";
  return failures == 0 ? 0 : 1;
}
