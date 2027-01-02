// kvm_server.cpp - Updated sections

#include "vendor/mongoose.h"
#include "vendor/cJSON.h"
#include "kvm_server.hpp"
#include "audit.hpp"

#include <pthread.h>
#include <fcntl.h>
#include <linux/nbd.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <netinet/tcp.h>
#include <arpa/inet.h>
#include <net/if.h>
#include <signal.h>
#include <stdarg.h>
#include <unistd.h>
#include <algorithm>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <fstream>
#include <limits>
#include <mutex>
#include <cerrno>
#include <poll.h>
#include <thread>
#include <utility>

#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <cstring>
#include <string>

#include <sys/stat.h>
#include <linux/fs.h>

// Kernel Defs
#ifndef BLKRASET
#define BLKRASET _IO(0x12, 98)
#endif
#define NBD_PORT 10809
#define NBD_DEV "/dev/nbd0"
#ifndef NBD_SET_SIZE_BLOCKS
#define NBD_SET_SIZE_BLOCKS _IO(0xab, 7)
#endif

// Global State
static struct mg_connection *g_client_ws = nullptr;
static std::string g_drive_cache;
static std::string g_client_ip;
// This server's own address as the disk client reached it: the NBD connection back leaves from
// it, so a client that checks the hub's address sees the same one (an IPv6 hub can have several,
// and the kernel may pick a temporary privacy address). Empty: let the kernel choose.
static std::string g_hub_source_ip;
// Numbers each adopted disk client, so that a mount can name the client
// whose drive list it was picked from.
static unsigned long g_client_number = 0, g_serving_client = 0;

// Event loop only. A replacement control client need not own the mounted
// drive. Keep only the TokenStore digest, never the bearer or a reusable name.
static std::string g_client_digest, g_serving_digest;

static std::string disk_digest(struct mg_http_message *hm) {
  const auto *header = mg_http_get_header(hm, "Authorization");
  if (!header || header->len <= 7 || mg_strcasecmp(mg_str_n(header->buf, 7), mg_str("Bearer ")) != 0) return {};
  auto token = mg_str_n(header->buf + 7, header->len - 7);
  while (token.len && (token.buf[0] == ' ' || token.buf[0] == '\t')) {
    ++token.buf;
    --token.len;
  }
  while (token.len && (token.buf[token.len - 1] == ' ' || token.buf[token.len - 1] == '\t')) --token.len;
  if (token.len <= 5 || std::memcmp(token.buf, "khub_", 5) != 0) return {};
  unsigned char digest[32];
  mg_sha256(digest, reinterpret_cast<uint8_t *>(token.buf), token.len);
  static const char hex[] = "0123456789abcdef";
  std::string result;
  result.reserve(64);
  for (auto byte : digest) {
    result.push_back(hex[byte >> 4]);
    result.push_back(hex[byte & 15]);
  }
  return result;
}

// services/kvm-hub/tokens.py atomically publishes name:hash:access:created.
// An unreadable store cannot confirm continued access.
static bool disk_authorized(const std::string &digest) {
  if (digest.empty()) return false;
  const char *path = std::getenv("KVM_HUB_TOKENS");
  std::ifstream file(path && *path ? path : "/etc/kvm/hub-tokens");
  std::string line;
  while (std::getline(file, line)) {
    line.erase(line.find_last_not_of(" \r\t") + 1);
    const auto start = line.find(':');
    if (start == std::string::npos || line.empty() || line[0] == '#') continue;
    const auto end = line.find(':', start + 1);
    if (end == std::string::npos || line.compare(start + 1, end - start - 1, digest) != 0) continue;
    const auto access = line.substr(end + 1, line.find(':', end + 1) - end - 1);
    return access == "nbd" || access == "control" || access == "full";
  }
  return false;
}

static bool nbd_device_available() {
  struct stat st{};
  return stat(NBD_DEV, &st) == 0 && S_ISBLK(st.st_mode);
}

// Whether the gadget's media is this server's NBD device. The image switch
// keeps it current (kvm_usb_media_changed), so mounting another image clears it.
static volatile bool g_nbd_is_mounted = false;
static pthread_mutex_t g_nbd_mutex = PTHREAD_MUTEX_INITIALIZER;

// One network drive at a time: there is one /dev/nbd0. A second NBD thread on
// it would be torn down by the first one's cleanup, along with its drive.
// Idle -> Requested (/api/mount asked the client to serve) -> Serving (the
// client said "ready"; an NBD thread runs) -> Idle (that thread has cleaned up).
enum NbdSession : int { kNbdIdle, kNbdRequested, kNbdServing };
static std::atomic<int> g_nbd_session{kNbdIdle};
// A detached eject worker must finish before another mount can claim the device.
static std::atomic<bool> g_ejecting{false};
static std::mutex g_attach_lock;

// Counts unmount requests. A session started before the latest one must not
// go on to attach its drive: the unmount found nothing to disconnect yet.
static std::atomic<unsigned> g_nbd_unmounts{0};
static std::atomic<unsigned> g_nbd_session_unmounts{0};
static bool nbd_unmounted_since_ready() {
  return g_nbd_unmounts.load() != g_nbd_session_unmounts.load();
}

// A mount the client was asked for but has not started is dropped, so a
// client that goes away or never answers does not block the next mount.
static void nbd_forget_request() {
  int requested = kNbdRequested;
  g_nbd_session.compare_exchange_strong(requested, kNbdIdle);
}

// When the current request was sent (event-loop thread only). A client that
// neither says "ready" nor reports an error within this time is not coming.
static uint64_t g_nbd_requested_at = 0;
static uint64_t nbd_request_timeout_ms() {
  static const uint64_t timeout = [] {
    const char *configured = std::getenv("KVM_NBD_REQUEST_TIMEOUT_MS");
    const long long value = configured ? std::atoll(configured) : 0;
    return value > 0 ? static_cast<uint64_t>(value) : 30000ULL;
  }();
  return timeout;
}

// How long ejecting and flushing the drive may take before its connection is cut.
static std::chrono::milliseconds nbd_flush_limit() {
  static const long long limit = [] {
    const char *configured = std::getenv("KVM_NBD_FLUSH_TIMEOUT_MS");
    const long long value = configured ? std::atoll(configured) : 0;
    return value > 0 ? value : 120000LL;
  }();
  return std::chrono::milliseconds(limit);
}
// At exit the limit is shorter: systemd kills a service that takes 90 s to stop.
static constexpr auto kNbdShutdownLimit = std::chrono::milliseconds(30000);

// The last drive ended without its writes known to be on the disk client. /api/drives says so
// until the next mount.
static std::atomic<bool> g_nbd_unflushed{false};

static void nbd_report_unflushed(const char *result, const char *why) {
  g_nbd_unflushed = true;
  MG_ERROR(("NBD: %s; the last writes to the network drive may be lost", why));
  audit_log("system", "disk_flush", "", "nbd", result);
}

// Ejecting and flushing the drive wait on the disk client, and the kernel waits for one that
// has hung for ever. Past the limit, this cuts the connection, which fails the waiting I/O.
class NbdWatchdog {
 public:
  NbdWatchdog(int fd, std::chrono::milliseconds limit)
      : thread_([this, fd, deadline = std::chrono::steady_clock::now() + limit] {
          std::unique_lock<std::mutex> lock(mutex_);
          if (done_changed_.wait_until(lock, deadline, [this] { return done_; })) return;
          fired_ = true;
          MG_ERROR(("NBD: The disk client did not finish in time; cutting its connection"));
          ioctl(fd, NBD_CLEAR_SOCK);
        }) {}
  ~NbdWatchdog() { disarm(); }
  // Whether the connection was cut.
  bool disarm() {
    if (thread_.joinable()) {
      {
        std::lock_guard<std::mutex> lock(mutex_);
        done_ = true;
      }
      done_changed_.notify_all();
      thread_.join();
    }
    return fired_;
  }

 private:
  std::mutex mutex_;
  std::condition_variable done_changed_;
  bool done_ = false, fired_ = false;
  std::thread thread_;  // last: it uses the members above
};

static std::string json_quote(const std::string &value) {
  cJSON *item = cJSON_CreateString(value.c_str());
  char *printed = item ? cJSON_PrintUnformatted(item) : nullptr;
  std::string result = printed ? printed : "\"\"";
  if (printed) cJSON_free(printed);
  cJSON_Delete(item);
  return result;
}

// The picker needs only small string labels and paths. Bound the whole answer too: it is
// echoed into /api/drives and parsed again for every mount. A malformed replacement must
// never displace the last good list.
static constexpr size_t kDriveListBytes = 16 * 1024;
static constexpr size_t kDriveListEntries = 64;
static constexpr size_t kDriveObjectFields = 8;
static constexpr size_t kDriveFieldNameBytes = 32;
static constexpr size_t kDriveStringBytes = 256;

static bool valid_drive_list(const std::string &text) {
  if (text.empty() || text.size() > kDriveListBytes) return false;
  cJSON *drives = cJSON_ParseWithLength(text.data(), text.size());
  bool valid = cJSON_IsArray(drives);
  size_t entries = 0;
  if (valid) {
    const cJSON *drive = nullptr;
    cJSON_ArrayForEach(drive, drives) {
      ++entries;
      if (entries > kDriveListEntries || !cJSON_IsObject(drive)) {
        valid = false;
        break;
      }
      const cJSON *path = cJSON_GetObjectItemCaseSensitive(drive, "path");
      if (!cJSON_IsString(path) || !path->valuestring || !path->valuestring[0] ||
          std::strlen(path->valuestring) > kDriveStringBytes) {
        valid = false;
        break;
      }
      size_t fields = 0;
      for (const cJSON *field = drive->child; field; field = field->next) {
        ++fields;
        if (fields > kDriveObjectFields || !field->string || !field->string[0] ||
            std::strlen(field->string) > kDriveFieldNameBytes ||
            !cJSON_IsString(field) || !field->valuestring ||
            std::strlen(field->valuestring) > kDriveStringBytes) {
          valid = false;
          break;
        }
      }
      if (!valid) break;
    }
  }
  cJSON_Delete(drives);
  return valid;
}

// Whether the connected disk client's drive list (g_drive_cache, the JSON array it sent) offers
// this path.
static bool client_offers_drive(const std::string &path) {
  cJSON *drives = cJSON_ParseWithLength(g_drive_cache.data(), g_drive_cache.size());
  bool offered = false;
  if (cJSON_IsArray(drives)) {
    const cJSON *drive = nullptr;
    cJSON_ArrayForEach(drive, drives) {
      const cJSON *listed = cJSON_GetObjectItemCaseSensitive(drive, "path");
      if (cJSON_IsString(listed) && listed->valuestring && path == listed->valuestring) {
        offered = true;
        break;
      }
    }
  }
  cJSON_Delete(drives);
  return offered;
}

static uint64_t mg_ntohll(uint64_t n) {
#if defined(__GNUC__) || defined(__clang__)
  return __builtin_bswap64(n);
#else
  return (((uint64_t)mg_ntohl(n)) << 32) | mg_ntohl(n >> 32);
#endif
}

static bool wait_for_nbd_ready(const char* dev, int timeout_ms) {
    const int step_ms = 50;
    int waited = 0;
    
    MG_INFO(("DEBUG: waiting for %s...", dev));

    while (waited < timeout_ms) {
        struct stat st{};
        if (stat(dev, &st) == 0 && S_ISBLK(st.st_mode)) {
            int fd = open(dev, O_RDONLY | O_NONBLOCK);
            if (fd >= 0) {
                unsigned long long bytes = 0;
                if (ioctl(fd, BLKGETSIZE64, &bytes) == 0 && bytes >= 512) {
                    unsigned char sector[512];
                    ssize_t r = pread(fd, sector, sizeof(sector), 0);
                    close(fd);

                    if (r == (ssize_t)sizeof(sector)) {
                        MG_INFO(("DEBUG: %s is ready. Size: %llu, Read probe: OK", dev, bytes));
                        return true;
                    } else {
                         if (waited % 1000 == 0) MG_INFO(("DEBUG: Read probe failed on %s (r=%ld, err=%s)", dev, r, strerror(errno)));
                    }
                } else {
                    close(fd);
                    if (waited % 1000 == 0) MG_INFO(("DEBUG: Size check failed on %s (bytes=%llu)", dev, bytes));
                }
            } else {
                 if (waited % 1000 == 0) MG_INFO(("DEBUG: Open failed on %s: %s", dev, strerror(errno)));
            }
        } else {
             if (waited % 1000 == 0) MG_INFO(("DEBUG: Stat failed or not block device: %s", dev));
        }

        usleep(step_ms * 1000);
        waited += step_ms;
    }
    
    MG_ERROR(("DEBUG: Timed out waiting for %s", dev));
    return false;
}

static void* delayed_mount_func(void* arg) {
    (void)arg;

    MG_INFO(("Delayed Mount: Thread started. Waiting for /dev/nbd0..."));

    if (!wait_for_nbd_ready("/dev/nbd0", 5000)) {
        MG_ERROR(("Delayed Mount: /dev/nbd0 not ready in time; not attaching gadget"));
        return nullptr;
    }

    std::lock_guard<std::mutex> guard(g_attach_lock);
    if (nbd_unmounted_since_ready()) {
        MG_INFO(("Delayed Mount: unmounted meanwhile; not attaching gadget"));
        return nullptr;
    }

    MG_INFO(("Delayed Mount: /dev/nbd0 ready, attaching to USB gadget..."));

    if (set_usb_image(NBD_DEV)) {
        MG_INFO(("Delayed Mount: set_usb_image Success!"));
    } else {
        MG_ERROR(("Delayed Mount: Failed to set USB image. Attempting recovery eject..."));
        eject_usb_image_if_current(NBD_DEV);
        return nullptr;
    }
    // The target can write to the drive from here on.
    return const_cast<char *>(NBD_DEV);
}

// A disk client's address, as Caddy's {remote_host} or a peer address gives
// it: IPv4, or IPv6 with or without brackets and with an optional zone, by
// interface name or index (fe80::1%eth0, for a client on a link-local
// address). An IPv4-mapped IPv6 address is the IPv4 address it maps. The
// port is left 0.
static bool parse_client_address(std::string text, struct sockaddr_storage &addr,
                                 socklen_t &addr_len) {
  if (text.size() > 2 && text.front() == '[' && text.back() == ']')
    text = text.substr(1, text.size() - 2);
  addr = {};
  auto *v4 = reinterpret_cast<struct sockaddr_in *>(&addr);
  auto *v6 = reinterpret_cast<struct sockaddr_in6 *>(&addr);
  if (inet_pton(AF_INET, text.c_str(), &v4->sin_addr) == 1) {
    v4->sin_family = AF_INET;
    addr_len = sizeof(*v4);
    return true;
  }
  const size_t percent = text.find('%');
  struct in6_addr parsed{};
  if (inet_pton(AF_INET6, text.substr(0, percent).c_str(), &parsed) != 1) return false;
  if (IN6_IS_ADDR_V4MAPPED(&parsed)) {
    if (percent != std::string::npos) return false;
    v4->sin_family = AF_INET;
    std::memcpy(&v4->sin_addr, &parsed.s6_addr[12], sizeof(v4->sin_addr));
    addr_len = sizeof(*v4);
    return true;
  }
  v6->sin6_family = AF_INET6;
  v6->sin6_addr = parsed;
  if (percent != std::string::npos) {
    const std::string zone = text.substr(percent + 1);
    unsigned long index = if_nametoindex(zone.c_str());
    if (index == 0) {
      if (zone.empty() || zone.find_first_not_of("0123456789") != std::string::npos) return false;
      index = std::strtoul(zone.c_str(), nullptr, 10);
      if (index == 0 || index > UINT32_MAX) return false;
    }
    v6->sin6_scope_id = static_cast<uint32_t>(index);
  }
  addr_len = sizeof(*v6);
  return true;
}

// The address as the NBD thread is given it and the log shows it: IPv4, or
// IPv6 without brackets and with its zone as an interface index.
static std::string client_address_text(const struct sockaddr_storage &addr) {
  char text[INET6_ADDRSTRLEN] = {0};
  if (addr.ss_family == AF_INET) {
    const auto *v4 = reinterpret_cast<const struct sockaddr_in *>(&addr);
    return inet_ntop(AF_INET, &v4->sin_addr, text, sizeof(text)) ? text : "";
  }
  const auto *v6 = reinterpret_cast<const struct sockaddr_in6 *>(&addr);
  if (!inet_ntop(AF_INET6, &v6->sin6_addr, text, sizeof(text))) return "";
  std::string result = text;
  if (v6->sin6_scope_id) result += "%" + std::to_string(v6->sin6_scope_id);
  return result;
}

static std::string normalized_client_address(const std::string &text) {
  struct sockaddr_storage addr{};
  socklen_t addr_len = 0;
  return parse_client_address(text, addr, addr_len) ? client_address_text(addr) : "";
}

// The address a connection came from, in the same form.
static std::string peer_address(const struct mg_connection *c) {
  struct sockaddr_storage addr{};
  if (c->rem.is_ip6) {
    auto *v6 = reinterpret_cast<struct sockaddr_in6 *>(&addr);
    v6->sin6_family = AF_INET6;
    std::memcpy(&v6->sin6_addr, c->rem.ip, sizeof(v6->sin6_addr));
    v6->sin6_scope_id = c->rem.scope_id;
  } else {
    auto *v4 = reinterpret_cast<struct sockaddr_in *>(&addr);
    v4->sin_family = AF_INET;
    std::memcpy(&v4->sin_addr, &c->rem.ip4, sizeof(v4->sin_addr));
  }
  // Through the text form, so that an IPv4-mapped peer becomes IPv4.
  return normalized_client_address(client_address_text(addr));
}

// This end of a connection, in the same form.
static std::string local_address(const struct mg_connection *c) {
  struct sockaddr_storage addr{};
  if (c->loc.is_ip6) {
    auto *v6 = reinterpret_cast<struct sockaddr_in6 *>(&addr);
    v6->sin6_family = AF_INET6;
    std::memcpy(&v6->sin6_addr, c->loc.ip, sizeof(v6->sin6_addr));
    v6->sin6_scope_id = c->loc.scope_id;
  } else {
    auto *v4 = reinterpret_cast<struct sockaddr_in *>(&addr);
    v4->sin_family = AF_INET;
    std::memcpy(&v4->sin_addr, &c->loc.ip4, sizeof(v4->sin_addr));
  }
  return normalized_client_address(client_address_text(addr));
}

// The client of a session that ended before the kernel took it over. That client holds its
// drive open and locked until told to stop, which only the event loop can do.
static std::atomic<unsigned long> g_nbd_abandoned{0};

// Event loop only. A client that has since been replaced is left alone: the stop was never
// meant for the new one. A mount calls this before its "serve", so a stop cannot follow it.
static void nbd_send_abandoned_stop() {
  const unsigned long number = g_nbd_abandoned.exchange(0);
  if (number && g_client_ws && number == g_client_number)
    mg_ws_send(g_client_ws, "{\"cmd\": \"stop\"}", 15, WEBSOCKET_OP_TEXT);
}

// Connecting back to the disk client. On its own connect() waits about two minutes for a
// peer that drops packets (a firewall on the NBD port), so each try and the whole dial are
// bounded. Refused tries come back at once and are retried 100 ms apart.
static constexpr int kNbdDialTries = 50;
static constexpr auto kNbdDialTryLimit = std::chrono::seconds(2);
static constexpr auto kNbdDialLimit = std::chrono::seconds(10);
// The disk client speaks its fixed 152-byte greeting: the ASCII NBD preamble,
// the old-style magic, size, flags and padding. Sizes far past any drive this
// feature can physically serve are treated as a broken peer rather than a
// geometry to hand the kernel. 2^54 bytes is 16 PiB.
static constexpr uint64_t kNbdPreambleMagic = 0x4e42444d41474943ULL;  // "NBDMAGIC"
static constexpr uint64_t kNbdOldStyleMagic = 0x00420281861253ULL;
static constexpr uint64_t kNbdMaxBytes = 1ULL << 54;

// One try on a socket of its own: the connected socket, blocking again, or -1 with errno set.
// Gives up at the deadline or on an unmount.
static int nbd_dial_once(const struct sockaddr_storage &addr, socklen_t addr_len,
                         const std::string &source,
                         std::chrono::steady_clock::time_point deadline, bool first) {
  const int sock = ::socket(addr.ss_family, SOCK_STREAM, 0);
  if (sock < 0) return -1;
  if (!source.empty()) {
    struct sockaddr_storage from{};
    socklen_t from_len = 0;
    if (parse_client_address(source, from, from_len) && from.ss_family == addr.ss_family) {
      // Port 0: any local port, from this address only.
      if (::bind(sock, reinterpret_cast<struct sockaddr *>(&from), from_len) == 0) {
        if (first) MG_INFO(("NBD Thread: Dialling from %s, the address the disk client reached", source.c_str()));
      } else if (first) {
        MG_ERROR(("NBD Thread: Cannot dial from %s (%s); letting the kernel choose", source.c_str(), strerror(errno)));
      }
    }
  }
  const int flags = fcntl(sock, F_GETFL, 0);
  int error = 0;
  if (flags < 0 || fcntl(sock, F_SETFL, flags | O_NONBLOCK) < 0) {
    error = errno;
  } else if (::connect(sock, reinterpret_cast<const struct sockaddr *>(&addr), addr_len) != 0) {
    error = errno;
    if (error == EINPROGRESS) {
      error = ETIMEDOUT;
      while (std::chrono::steady_clock::now() < deadline && !nbd_unmounted_since_ready()) {
        struct pollfd waiting{sock, POLLOUT, 0};
        const int ready = ::poll(&waiting, 1, 100);
        if (ready == 0 || (ready < 0 && errno == EINTR)) continue;
        socklen_t size = sizeof(error);
        if (ready < 0 || getsockopt(sock, SOL_SOCKET, SO_ERROR, &error, &size) != 0) error = errno;
        break;
      }
    }
  }
  if (!error && fcntl(sock, F_SETFL, flags) < 0) error = errno;
  if (error) {
    close(sock);
    errno = error;
    return -1;
  }
  return sock;
}

// NBD thread
static void *nbd_thread_func(void *arg) {
  // However it ends, the session is over once this thread is.
  struct SessionEnd {
    bool served = false;
    ~SessionEnd() {
      // g_serving_client cannot change until the session is idle again.
      if (!served) g_nbd_abandoned = g_serving_client;
      g_nbd_session = kNbdIdle;
    }
  } session_end;
  // A stop signal delivered to the thread in NBD_DO_IT would cut the connection before
  // kvm_shutdown() has flushed the drive.
  sigset_t stop_signals;
  sigemptyset(&stop_signals);
  sigaddset(&stop_signals, SIGINT);
  sigaddset(&stop_signals, SIGTERM);
  pthread_sigmask(SIG_BLOCK, &stop_signals, nullptr);
  // "target" or "target\nsource": the disk client's address, and this server's address to dial from.
  char *ip = static_cast<char *>(arg);
  std::string source;
  if (char *newline = std::strchr(ip, '\n')) {
    source = newline + 1;
    *newline = '\0';
  }
  int sock = -1, nbd = -1;

  MG_INFO(("NBD Thread: Connecting to %s port %d...", ip, NBD_PORT));

  struct sockaddr_storage addr{};
  socklen_t addr_len = 0;
  if (!parse_client_address(ip, addr, addr_len)) {
      MG_ERROR(("NBD Thread: Invalid IP address format: %s", ip));
      free(ip); return nullptr;
  }
  if (addr.ss_family == AF_INET6)
    reinterpret_cast<struct sockaddr_in6 *>(&addr)->sin6_port = htons(NBD_PORT);
  else
    reinterpret_cast<struct sockaddr_in *>(&addr)->sin_port = htons(NBD_PORT);
  const auto dial_deadline = std::chrono::steady_clock::now() + kNbdDialLimit;
  for (int i = 0; i < kNbdDialTries && !nbd_unmounted_since_ready(); i++) {
    const auto now = std::chrono::steady_clock::now();
    if (now >= dial_deadline) break;
    sock = nbd_dial_once(addr, addr_len, source,
                         std::min(now + kNbdDialTryLimit, dial_deadline), i == 0);
    if (sock >= 0) break;
    // A try that timed out has waited long enough; say so each time.
    if (i % 10 == 0 || errno == ETIMEDOUT)
      MG_INFO(("NBD Thread: Connect attempt %d failed: %s", i, strerror(errno)));
    usleep(100000);
  }

  if (sock < 0) {
      MG_ERROR(("NBD Thread: Failed to connect after retries. Aborting."));
      free(ip); return nullptr;
  }

  MG_INFO(("NBD Thread: TCP Connection established. Setting socket options..."));

  int one = 1;
  int buf = 1024 * 1024;
  setsockopt(sock, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
  setsockopt(sock, SOL_SOCKET, SO_RCVBUF, &buf, sizeof(buf));
  setsockopt(sock, SOL_SOCKET, SO_SNDBUF, &buf, sizeof(buf));

  char tmp[152];
  // A silent peer must not pin a revoked drive in the handshake forever.
  timeval timeout{5, 0};
  setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout));
  ssize_t received = recv(sock, tmp, sizeof(tmp), MSG_WAITALL);
  timeout = {};
  setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout));
  if (received < static_cast<ssize_t>(sizeof(tmp))) {
    MG_ERROR(("NBD Thread: Short read during handshake. Got %ld bytes, expected %lu. Err: %s", received, sizeof(tmp), strerror(errno)));
    close(sock); free(ip); return nullptr;
  }

  uint64_t net_preamble, net_magic, net_size;
  std::memcpy(&net_preamble, tmp, sizeof(net_preamble));
  std::memcpy(&net_magic, tmp + 8, sizeof(net_magic));
  std::memcpy(&net_size, tmp + 16, sizeof(net_size));
  const uint64_t preamble = mg_ntohll(net_preamble);
  const uint64_t magic = mg_ntohll(net_magic);
  const uint64_t size_bytes = mg_ntohll(net_size);

  if (preamble != kNbdPreambleMagic || magic != kNbdOldStyleMagic) {
    MG_ERROR(("NBD Thread: Invalid handshake magic %016llx/%016llx; closing",
              (unsigned long long)preamble, (unsigned long long)magic));
    close(sock); free(ip); return nullptr;
  }
  const uint64_t blocks = size_bytes / 512;
  if (size_bytes < 512 || size_bytes > kNbdMaxBytes ||
      blocks > std::numeric_limits<unsigned long>::max()) {
    MG_ERROR(("NBD Thread: Implausible drive size %llu bytes; closing", (unsigned long long)size_bytes));
    close(sock); free(ip); return nullptr;
  }
  const unsigned long nbd_blocks = static_cast<unsigned long>(blocks);

  MG_INFO(("NBD Thread: Handshake complete. Drive Size: %llu bytes", (unsigned long long)size_bytes));

  std::unique_lock<std::mutex> setup(g_attach_lock);
  if (nbd_unmounted_since_ready()) {
      MG_INFO(("NBD Thread: Unmounted while connecting; not starting the drive"));
      close(sock); free(ip); return nullptr;
  }

  nbd = open(NBD_DEV, O_RDWR);
  if (nbd < 0) { 
      MG_ERROR(("NBD Thread: Failed to open %s: %s", NBD_DEV, strerror(errno))); 
      close(sock); free(ip); return nullptr; 
  }

  MG_INFO(("NBD Thread: Configuring IOCTLs..."));

  if (ioctl(nbd, NBD_CLEAR_SOCK) < 0) MG_ERROR(("IOCTL CLEAR_SOCK failed: %s", strerror(errno)));
  if (ioctl(nbd, NBD_SET_SOCK, sock) < 0) MG_ERROR(("IOCTL SET_SOCK failed: %s", strerror(errno)));
  if (ioctl(nbd, NBD_SET_BLKSIZE, (uint32_t)512) < 0) MG_ERROR(("IOCTL SET_BLKSIZE failed: %s", strerror(errno)));
  if (ioctl(nbd, NBD_SET_SIZE_BLOCKS, nbd_blocks) < 0) MG_ERROR(("IOCTL SET_SIZE_BLOCKS failed: %s", strerror(errno)));
  if (ioctl(nbd, BLKRASET, 256) < 0) MG_INFO(("IOCTL BLKRASET failed (non-critical): %s", strerror(errno)));

  setup.unlock();
  MG_INFO(("NBD Thread: Spawning delayed mount thread..."));
  pthread_t m_tid;
  const bool mount_started = pthread_create(&m_tid, nullptr, delayed_mount_func, nullptr) == 0;
  if (!mount_started) MG_ERROR(("NBD Thread: Failed to create mount thread: %s", strerror(errno)));

  MG_INFO(("NBD Thread: Entering NBD_DO_IT (Blocking Kernel Loop)..."));
  session_end.served = true;

  // Start processing requests (BLOCKING)
  int err = ioctl(nbd, NBD_DO_IT);
  
  MG_INFO(("NBD Thread: Exited NBD_DO_IT. Return code: %d, Error: %s", err, strerror(errno)));
  // Let the mount attempt finish (it gives up within seconds once the device
  // is gone), so the cleanup below knows whether this drive was attached.
  void *attached = nullptr;
  if (mount_started) pthread_join(m_tid, &attached);
  // Ending without an unmount, the connection was lost: nothing could be flushed.
  if (attached && !nbd_unmounted_since_ready())
    nbd_report_unflushed("connection_lost", "The connection to the disk client ended unasked");

  // --- PROPER CLEANUP SEQUENCE ---
  MG_INFO(("NBD Thread: Starting cleanup sequence..."));
  
  // 1. Check if we're mounted before trying to eject
  pthread_mutex_lock(&g_nbd_mutex);
  bool was_mounted = g_nbd_is_mounted;
  g_nbd_is_mounted = false;
  pthread_mutex_unlock(&g_nbd_mutex);
  
  // 2. Give time for any pending operations to complete
  usleep(500000); // 500ms
  
  // 3. Clear NBD device BEFORE ejecting USB
  MG_INFO(("NBD Thread: Clearing NBD device..."));
  ioctl(nbd, NBD_CLEAR_SOCK);
  ioctl(nbd, NBD_CLEAR_QUE);
  close(nbd);
  
  // 4. Give NBD time to fully release
  usleep(500000); // 500ms
  
  // 5. NOW eject from USB gadget, if the drive is still the attached media:
  // an image mounted since then stays.
  if (was_mounted) {
      MG_INFO(("NBD Thread: Ejecting from USB gadget..."));
      if (!eject_usb_image_if_current(NBD_DEV)) {
          MG_ERROR(("NBD Thread: Failed to eject USB image"));
      }
  } else {
      MG_INFO(("NBD Thread: Skipping USB eject (was not mounted)"));
  }
  
  // 6. Close network socket
  close(sock);
  free(ip);
  
  MG_INFO(("NBD Thread: Cleanup complete."));
  return nullptr;
}

void kvm_usb_media_changed(const std::string &media) {
  pthread_mutex_lock(&g_nbd_mutex);
  g_nbd_is_mounted = media == NBD_DEV;
  pthread_mutex_unlock(&g_nbd_mutex);
}

static struct mg_str unquote(struct mg_str s) {
  if (s.len >= 2 && s.buf[0] == '"') { s.buf++; s.len -= 2; }
  return s;
}

void kvm_startup() {
    // Startup logic now in main
}

// Unmount in a safe order, off the event loop (the gadget switch takes seconds): eject the
// drive from the gadget, so the target writes no more; flush what /dev/nbd0 still caches to
// the disk client; only then disconnect, which sends the client NBD_CMD_DISC, makes NBD_DO_IT
// return and leaves nbd_thread_func to clear the device. Ejecting alone flushes nothing: the
// NBD thread still holds the device open, and a block device is flushed on its last close.
static void nbd_eject_flush_disconnect(std::chrono::milliseconds limit) {
    std::lock_guard<std::mutex> guard(g_attach_lock);
    pthread_mutex_lock(&g_nbd_mutex);
    const bool mounted = g_nbd_is_mounted;
    pthread_mutex_unlock(&g_nbd_mutex);
    // Opened first: opening a device with a hung client might not return.
    const int fd = open(NBD_DEV, O_RDWR);
    if (fd < 0) {
        MG_ERROR(("Unmount: Failed to open device for disconnect: %s", strerror(errno)));
        return;
    }
    NbdWatchdog watchdog(fd, limit);
    if (mounted) {
        MG_INFO(("Unmount: Ejecting the network drive from the USB gadget..."));
        if (!eject_usb_image_if_current(NBD_DEV) && !watchdog.disarm()) {
            MG_ERROR(("Unmount: Eject failed; retaining the backing connection for a safe retry"));
            close(fd);
            return;
        }
    }
    MG_INFO(("Unmount: Flushing the network drive..."));
    const int flush_error = fsync(fd) == 0 ? 0 : errno;
    if (watchdog.disarm()) {
        nbd_report_unflushed("timeout", "The disk client did not take the writes in time");
    } else if (flush_error) {
        MG_ERROR(("Unmount: Flush failed: %s", strerror(flush_error)));
        nbd_report_unflushed("failed", "Flushing the drive failed");
    }
    MG_INFO(("Unmount: Disconnecting NBD device..."));
    if (ioctl(fd, NBD_DISCONNECT) < 0) {
        MG_ERROR(("Unmount: IOCTL DISCONNECT failed: %s", strerror(errno)));
    } else {
        MG_INFO(("Unmount: NBD_DISCONNECT successful"));
    }
    close(fd);
}

static std::atomic<long long> g_eject_limit_ms{0};

static void *nbd_unmount_func(void *) {
    struct EjectEnd {
        ~EjectEnd() { g_ejecting = false; }
    } done;
    nbd_eject_flush_disconnect(std::chrono::milliseconds(g_eject_limit_ms.load()));
    return nullptr;
}

static void start_disk_eject(std::chrono::milliseconds limit = nbd_flush_limit()) {
  if (g_ejecting.exchange(true)) return;
  ++g_nbd_unmounts;
  g_eject_limit_ms = limit.count();
  pthread_t tid;
  if (pthread_create(&tid, nullptr, nbd_unmount_func, nullptr) == 0) {
    pthread_detach(tid);
  } else {
    nbd_unmount_func(nullptr);
  }
}

void kvm_shutdown() {
  if (g_nbd_session.load() != kNbdServing) return;
  const auto limit = std::min(nbd_flush_limit(), kNbdShutdownLimit);
  const auto deadline = std::chrono::steady_clock::now() + limit + std::chrono::seconds(5);
  const auto wait_while = [deadline](auto busy) {
    while (busy() && std::chrono::steady_clock::now() < deadline)
      std::this_thread::sleep_for(std::chrono::milliseconds(20));
    return !busy();
  };
  start_disk_eject(limit);  // or wait for the one already running
  const bool ejected = wait_while([] { return g_ejecting.load(); });
  pthread_mutex_lock(&g_nbd_mutex);
  const bool still_attached = g_nbd_is_mounted;
  pthread_mutex_unlock(&g_nbd_mutex);
  if (!ejected || still_attached) {
    nbd_report_unflushed("shutdown", "Exiting with the drive not ejected");
    return;
  }
  // The NBD thread clears the device and closes the connection.
  wait_while([] { return g_nbd_session.load() == kNbdServing; });
}

void kvm_recheck_disk(void *) {
  nbd_send_abandoned_stop();
  if (!g_client_digest.empty() && !disk_authorized(g_client_digest)) {
    auto *client = g_client_ws;
    mg_ws_send(client, "{\"cmd\": \"stop\"}", 15, WEBSOCKET_OP_TEXT);
    client->is_draining = 1;
    kvm_on_close(client);  // forget inventory and any unanswered request now
    audit_log("system", "disk_revoke", "", "nbd", "control_closed");
  }
  if (g_nbd_session.load() != kNbdServing) {
    g_serving_digest.clear();
  } else if (!g_serving_digest.empty() && !disk_authorized(g_serving_digest)) {
    // Keep checking until the worker actually retires the session. A failed
    // eject is not a successful disconnect. Never send stop to a replacement.
    start_disk_eject();
  }
}

// Mounting and unmounting change what the target sees, so a GET (a link, a
// prefetch) must not do either.
static bool require_post(struct mg_connection *c, struct mg_http_message *hm) {
  if (mg_strcasecmp(hm->method, mg_str("POST")) == 0) return true;
  mg_http_reply(c, 405, "Content-Type: application/json\r\n",
                "{\"error\":\"method_not_allowed\",\"message\":\"POST required\"}\n");
  return false;
}

bool kvm_try_handle_http(struct mg_connection *c, struct mg_http_message *hm,
                         const char *audit_user, bool proxy_disk_client) {
  const char *auser = (audit_user && audit_user[0]) ? audit_user : "anonymous";

  if (mg_match(hm->uri, mg_str("/ws/client"), nullptr) || 
      mg_match(hm->uri, mg_str("/api/*"), nullptr)) {
      // The raw request target can carry formatting characters into the journal.
      // ASCII controls are rejected by the HTTP parser, but multi-byte UTF-8
      // passes — including U+2028/U+2029, which journal viewers render as line
      // breaks, and bidi overrides that reshape what an admin reads. Every
      // legitimate target here is plain ASCII; print nothing else.
      std::string uri(hm->uri.buf, hm->uri.len);
      for (char &ch : uri) if (static_cast<unsigned char>(ch) < 0x20 || static_cast<unsigned char>(ch) >= 0x7f) ch = '?';
      MG_INFO(("HTTP Request: %s", uri.c_str()));
  }

  if (mg_match(hm->uri, mg_str("/ws/client"), nullptr)) {
    const auto digest = proxy_disk_client ? disk_digest(hm) : std::string{};
    if (proxy_disk_client && !disk_authorized(digest)) {
      mg_http_reply(c, 401, "Content-Type: application/json\r\n", "{\"error\":\"unauthorized\"}\n");
      return true;
    }
    mg_ws_upgrade(c, hm, nullptr);
    // A request without a WebSocket handshake has just been refused with
    // 426 and will close: it must not displace the connected disk client.
    if (!c->is_websocket) return true;
    // Caddy names the disk client's address; a client that reached this
    // server directly is the connection's peer.
    g_client_ip.clear();
    const struct mg_str *client_ip = mg_http_get_header(hm, "X-KVM-Client-IP");
    if (client_ip && client_ip->len <= INET6_ADDRSTRLEN + IF_NAMESIZE + 2) {
      g_client_ip = normalized_client_address(std::string(client_ip->buf, client_ip->len));
    }
    if (client_ip && g_client_ip.empty()) {
      MG_ERROR(("WS: Ignoring X-KVM-Client-IP %.*s: not an IP address",
                (int) std::min<size_t>(client_ip->len, 64), client_ip->buf));
    }
    if (g_client_ip.empty()) g_client_ip = peer_address(c);
    // Through Caddy, X-KVM-Hub-IP is the address the client reached ({http.request.local.host});
    // directly, it is this connection's own end. Behind a proxy that does not say, none.
    g_hub_source_ip.clear();
    const struct mg_str *hub_ip = mg_http_get_header(hm, "X-KVM-Hub-IP");
    if (hub_ip && hub_ip->len <= INET6_ADDRSTRLEN + IF_NAMESIZE + 2) {
      g_hub_source_ip = normalized_client_address(std::string(hub_ip->buf, hub_ip->len));
    }
    if (!client_ip && !hub_ip) g_hub_source_ip = local_address(c);
    g_client_digest = digest;
    g_client_ws = c;
    ++g_client_number;
    nbd_forget_request();  // the client that was asked to serve has been replaced
    // A replacing client starts with no inventory: the previous client's
    // disks are not this client's. It answers the list request below.
    g_drive_cache.clear();
    const char *msg = "{\"cmd\": \"list\"}";
    mg_ws_send(c, msg, strlen(msg), WEBSOCKET_OP_TEXT);
    MG_INFO(("WS: Upgraded client connection"));
    return true;
  }
  else if (mg_match(hm->uri, mg_str("/api/drives"), nullptr)) {
    kvm_recheck_disk(nullptr);
    if (g_client_ws) mg_ws_send(g_client_ws, "{\"cmd\": \"list\"}", 15, WEBSOCKET_OP_TEXT);
    pthread_mutex_lock(&g_nbd_mutex);
    const bool mounted = g_nbd_is_mounted;
    pthread_mutex_unlock(&g_nbd_mutex);
    // pending: a client is connected but has not listed its drives yet.
    const bool pending = g_client_ws && g_drive_cache.empty();
    mg_http_reply(c, 200, "Content-Type: application/json\r\n",
                  "{\"available\": %s, \"connected\": %s, \"mounted\": %s, \"pending\": %s, "
                  "\"client\": %lu, %s\"drives\": %s}",
                  nbd_device_available() ? "true" : "false",
                  g_client_ws ? "true" : "false", mounted ? "true" : "false",
                  pending ? "true" : "false", g_client_ws ? g_client_number : 0UL,
                  g_nbd_unflushed ? "\"unflushed\": true, " : "",
                  g_client_ws && !g_drive_cache.empty() ? g_drive_cache.c_str() : "[]");
    return true;
  }
  else if (mg_match(hm->uri, mg_str("/api/mount"), nullptr)) {
    if (!require_post(c, hm)) return true;
    kvm_recheck_disk(nullptr);
    char *requested_path = mg_json_get_str(hm->body, "$.path");
    const std::string target = requested_path ? requested_path : "";
    if (requested_path) mg_free(requested_path);
    if (target.empty()) {
      audit_log(auser, "mount", "", "nbd", "invalid");
      mg_http_reply(c, 400, "Content-Type: application/json\r\n",
                    "{\"error\": \"path must be a non-empty string\"}");
      return true;
    }
    // The page names the client whose list it picked the path from. Another
    // PC can have the same path for a different disk, so a path picked from
    // an earlier client's list is refused rather than sent to this client.
    double listed_by = 0;
    if (g_client_ws && mg_json_get_tok(hm->body, "$.client").len > 0 &&
        !(mg_json_get_num(hm->body, "$.client", &listed_by) &&
          listed_by == (double) g_client_number)) {
      audit_log(auser, "mount", "", "nbd", "stale");
      mg_http_reply(c, 409, "Content-Type: application/json\r\n",
                    "{\"error\": \"The disk client has changed; refresh the drive list\"}");
      return true;
    }
    if (!nbd_device_available()) {
      audit_log(auser, "mount", "", "nbd", "unavailable");
      mg_http_reply(c, 503, "Content-Type: application/json\r\n",
                    "{\"error\":\"/dev/nbd0 is unavailable; check kernel NBD support and kvm-nbd\"}");
      return true;
    }
    if (!g_client_ws) {
      MG_ERROR(("API Mount: No WS client connected to forward request to"));
      audit_log(auser, "mount", "", "nbd", "error");
      mg_http_reply(c, 503, "", "{\"error\": \"No Client Connected\"}");
      return true;
    }
    // Only a drive in the client's own list is asked for. The client opens the path it is sent
    // read-write with its own rights (root or Administrator), so any other path could be a file
    // on that PC. Clients check this themselves; this covers one built before they did.
    if (!client_offers_drive(target)) {
      audit_log(auser, "mount", target, "nbd", "unlisted");
      mg_http_reply(c, 409, "Content-Type: application/json\r\n",
                    "{\"error\": \"unlisted\", \"message\": \"That drive is not in the disk client's "
                    "list; refresh the drive list\"}");
      return true;
    }
    if (g_nbd_session.load() == kNbdRequested &&
        mg_millis() - g_nbd_requested_at > nbd_request_timeout_ms()) {
      MG_ERROR(("API Mount: The client never answered the last mount request; dropping it"));
      nbd_forget_request();
    }
    int idle = kNbdIdle;
    if (g_ejecting || !g_nbd_session.compare_exchange_strong(idle, kNbdRequested)) {
      audit_log(auser, "mount", target, "nbd", "busy");
      mg_http_reply(c, 409, "Content-Type: application/json\r\n",
                    "{\"error\": \"busy\", \"message\": \"A network drive is already mounted or "
                    "being mounted; unmount it first\"}");
      return true;
    }
    g_nbd_requested_at = mg_millis();
    g_nbd_unflushed = false;
    nbd_send_abandoned_stop();  // one that arrived since the check above goes first
    MG_INFO(("API Mount: Requesting mount for path: %s", target.c_str()));
    const std::string msg = "{\"cmd\": \"serve\", \"path\": " + json_quote(target) + "}";
    mg_ws_send(g_client_ws, msg.data(), msg.size(), WEBSOCKET_OP_TEXT);
    audit_log(auser, "mount", target, "nbd", "ok");
    mg_http_reply(c, 200, "", "{\"status\": \"init\"}");
    return true;
  }
  else if (mg_match(hm->uri, mg_str("/api/unmount"), nullptr)) {
    if (!require_post(c, hm)) return true;
    MG_INFO(("API Unmount received"));
    // A mount the client has not started yet ends here; a running one ends
    // when its NBD thread has cleaned up.
    const bool serving = g_nbd_session.load() == kNbdServing;
    nbd_forget_request();
    if (g_client_ws && (!serving || g_client_number == g_serving_client)) {
        mg_ws_send(g_client_ws, "{\"cmd\": \"stop\"}", 15, WEBSOCKET_OP_TEXT);
    }
    if (serving) start_disk_eject();

    audit_log(auser, "unmount", "", "nbd", "ok");
    mg_http_reply(c, 200, "", "{\"status\": \"ok\"}");
    return true;
  }
  return false;
}

bool kvm_try_handle_ws(struct mg_connection *c, int ev, void *ev_data) {
  if (c != g_client_ws) return false;
  if (ev == MG_EV_WS_MSG) {
    auto *wm = (struct mg_ws_message *)ev_data;
    struct mg_str type = unquote(mg_json_get_tok(wm->data, "$.type"));
    
    MG_INFO(("WS Message received. Type: %.*s", (int)type.len, type.buf));

    if (mg_strcmp(type, mg_str("drives")) == 0) {
      struct mg_str data = mg_json_get_tok(wm->data, "$.data");
      std::string drives(data.buf ? data.buf : "", data.len);
      if (!data.buf || !valid_drive_list(drives)) {
        MG_ERROR(("WS: ignoring malformed drive list"));
        return true;
      }
      g_drive_cache = std::move(drives);
      MG_INFO(("WS: Drive cache updated. Len: %lu", g_drive_cache.length()));
      return true;
    } else if (mg_strcmp(type, mg_str("error")) == 0) {
      // The client could not serve the drive it was asked for (in use, or
      // its NBD port taken): the request is over and the next mount may go.
      struct mg_str message = unquote(mg_json_get_tok(wm->data, "$.message"));
      MG_ERROR(("WS: Disk client cannot serve the drive: %.*s", (int) message.len, message.buf));
      nbd_forget_request();
      return true;
    } else if (mg_strcmp(type, mg_str("ready")) == 0) {
      kvm_recheck_disk(nullptr);
      if (c != g_client_ws) return true;
      std::string target = g_client_ip;
      MG_INFO(("WS: Client ready signal from IP: %s", target.c_str()));
      // Only a mount this server asked for starts serving, and only one NBD
      // thread may own /dev/nbd0: a "ready" with no request pending, or a
      // repeated one, is ignored.
      int requested = kNbdRequested;
      if (!g_nbd_session.compare_exchange_strong(requested, kNbdServing)) {
          MG_ERROR(("WS: Ignoring ready signal; no mount is waiting for one"));
          return true;
      }
      g_serving_digest = g_client_digest;
      g_serving_client = g_client_number;
      g_nbd_session_unmounts = g_nbd_unmounts.load();
      pthread_t tid;
      const std::string dial = g_hub_source_ip.empty() ? target : target + "\n" + g_hub_source_ip;
      char *ip = strdup(dial.c_str());
      if (pthread_create(&tid, nullptr, nbd_thread_func, ip) != 0) {
          MG_ERROR(("WS: Failed to spawn NBD thread: %s", strerror(errno)));
          free(ip);
          g_nbd_abandoned = g_serving_client;
          g_nbd_session = kNbdIdle;
      } else {
          pthread_detach(tid);
      }
      return true;
    }
  }
  return false;
}

void kvm_on_close(struct mg_connection *c) {
  if (c == g_client_ws) {
      MG_INFO(("WS: Client disconnected"));
      nbd_forget_request();
      g_drive_cache.clear();
      g_client_ip.clear();
      g_hub_source_ip.clear();
      g_client_digest.clear();
      g_client_ws = nullptr;
  }
}
