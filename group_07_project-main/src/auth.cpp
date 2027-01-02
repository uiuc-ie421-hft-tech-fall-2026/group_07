#include "auth.hpp"
#include "audit.hpp"
#include "deferred.hpp"

#include <argon2.h>

#include <cctype>
#include <chrono>
#include <cerrno>
#include <arpa/inet.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <fstream>
#include <iostream>
#include <iterator>
#include <algorithm>
#include <map>
#include <memory>
#include <mutex>
#include <sstream>
#include <string>
#include <strings.h>
#include <sys/stat.h>
#include <unistd.h>
#include <vector>

namespace {

const char *kCookieName = "kvm_session";
const int kDefaultTtlSec = 24 * 60 * 60;

std::string g_auth_conf;
std::string g_session_dir;
int g_session_ttl = kDefaultTtlSec;
bool g_auth_disabled = false;
std::string g_monitor_token;  // empty: the monitor token is disabled
std::string g_internal_token;  // empty: POST /api/audit/internal is disabled
std::string g_netboot_token;   // empty: the netboot write grant is disabled

// Short-lived WHEP tokens from GET /api/video/token, for players that cannot send
// the session cookie. Each is bound to the session that asked for it and ends with
// it; /api/auth/verify accepts one only for an HDMI WHEP request (see video_token_allows).
struct VideoToken {
  std::string session;  // "" with auth disabled
  std::string user;
  time_t expires = 0;
  uint64_t serial = 0;  // issue order, so the oldest can be dropped first
};
const int kVideoTokenTtlSec = 60;
int g_video_token_ttl_s = kVideoTokenTtlSec;
const size_t kVideoTokensPerSession = 8;
const size_t kVideoTokensMax = 1024;
std::mutex g_video_mu;
std::map<std::string, VideoToken> g_video_tokens;

// Failed sign-ins per client address. Password checks are deliberately slow and
// run on the control loop, so repeated guesses are refused before the check.
struct LoginFailures {
  int count = 0;
  std::chrono::steady_clock::time_point window_start;
  std::chrono::steady_clock::time_point blocked_until;
};
const int kLoginMaxFailures = 5;
const int kLoginWindowSec = 60;
int g_login_lockout_s = 60;
std::map<std::string, LoginFailures> g_login_failures;

std::string trim(std::string s) {
  auto start = s.find_first_not_of(" \t\r\n");
  if (start == std::string::npos) return "";
  auto end = s.find_last_not_of(" \t\r\n");
  return s.substr(start, end - start + 1);
}

bool is_loopback_address(const std::string &address) {
  // 127.0.0.0/8 or ::1, bracketed or not. With LISTEN_ADDR=[::] an IPv4 peer arrives IPv4-mapped,
  // which mongoose may print in hex (::ffff:7f00:1), so parse rather than compare text.
  std::string plain = address;
  if (plain.size() >= 2 && plain.front() == '[' && plain.back() == ']') plain = plain.substr(1, plain.size() - 2);
  struct in_addr v4{};
  if (inet_pton(AF_INET, plain.c_str(), &v4) == 1) return (ntohl(v4.s_addr) >> 24) == 127;
  struct in6_addr v6{};
  if (inet_pton(AF_INET6, plain.c_str(), &v6) != 1) return false;
  if (IN6_IS_ADDR_LOOPBACK(&v6)) return true;
  return IN6_IS_ADDR_V4MAPPED(&v6) && v6.s6_addr[12] == 127;
}

// Caddy is the only remote entry point and reaches us over loopback. It replaces
// X-Forwarded-For with the peer's address, except from the tunnel on loopback
// (trusted_proxies), where it keeps Cloudflare's list and appends the tunnel's
// own address. Entries further left are whatever the client sent, so the client
// is the rightmost address that is not loopback. Anything else is identified by peer.
std::string login_client(struct mg_connection *c, const struct mg_http_message *hm) {
  char peer[64];
  mg_snprintf(peer, sizeof(peer), "%M", mg_print_ip, &c->rem);
  std::string address = peer;
  struct mg_str *forwarded = mg_http_get_header((struct mg_http_message *)hm, "X-Forwarded-For");
  if (is_loopback_address(address) && forwarded && forwarded->len > 0) {
    std::string list(forwarded->buf, forwarded->len);
    size_t end = list.size();
    while (end > 0) {
      size_t comma = list.rfind(',', end - 1);
      size_t begin = comma == std::string::npos ? 0 : comma + 1;
      std::string value = trim(list.substr(begin, end - begin));
      end = comma == std::string::npos ? 0 : comma;
      bool plain = !value.empty() && value.size() <= 45;
      for (unsigned char ch : value) {
        if (!std::isxdigit(ch) && ch != '.' && ch != ':') plain = false;
      }
      if (!plain) break;
      if (!is_loopback_address(value)) return value;
    }
  }
  return address;
}

// The throttle's key for a client address. One IPv6 host usually holds a whole
// /64, so IPv6 addresses share a bucket per /64; IPv4 is per address.
std::string login_bucket(std::string address) {
  if (address.size() > 2 && address.front() == '[' && address.back() == ']')
    address = address.substr(1, address.size() - 2);
  struct in6_addr v6{};
  if (address.find(':') == std::string::npos || inet_pton(AF_INET6, address.c_str(), &v6) != 1)
    return address;
  if (IN6_IS_ADDR_V4MAPPED(&v6)) {
    char v4[INET_ADDRSTRLEN];
    if (inet_ntop(AF_INET, &v6.s6_addr[12], v4, sizeof(v4))) return v4;
  }
  std::memset(&v6.s6_addr[8], 0, 8);
  char text[INET6_ADDRSTRLEN];
  if (!inet_ntop(AF_INET6, &v6, text, sizeof(text))) return address;
  return std::string(text) + "/64";
}

// Seconds the client must still wait, or 0 if it may try.
int login_wait_seconds(const std::string &client) {
  auto it = g_login_failures.find(client);
  if (it == g_login_failures.end()) return 0;
  auto now = std::chrono::steady_clock::now();
  if (it->second.blocked_until <= now) return 0;
  auto remaining = std::chrono::duration_cast<std::chrono::milliseconds>(it->second.blocked_until - now);
  return static_cast<int>((remaining.count() + 999) / 1000);
}

void login_record_failure(const std::string &client) {
  auto now = std::chrono::steady_clock::now();
  if (g_login_failures.size() >= 1024 && !g_login_failures.count(client)) {
    for (auto it = g_login_failures.begin(); it != g_login_failures.end();) {
      bool stale = it->second.blocked_until <= now &&
                   now - it->second.window_start > std::chrono::seconds(kLoginWindowSec);
      it = stale ? g_login_failures.erase(it) : std::next(it);
    }
    // Still full: forget the oldest clients that are not locked out. A lockout
    // is never dropped early, so filling the table cannot lift one.
    while (g_login_failures.size() >= 1024) {
      auto oldest = g_login_failures.end();
      for (auto it = g_login_failures.begin(); it != g_login_failures.end(); ++it) {
        if (it->second.blocked_until > now) continue;
        if (oldest == g_login_failures.end() || it->second.window_start < oldest->second.window_start) oldest = it;
      }
      if (oldest == g_login_failures.end()) break;
      g_login_failures.erase(oldest);
    }
  }
  LoginFailures &entry = g_login_failures[client];
  if (now - entry.window_start > std::chrono::seconds(kLoginWindowSec)) {
    entry.window_start = now;
    entry.count = 0;
  }
  if (++entry.count >= kLoginMaxFailures) {
    entry.blocked_until = now + std::chrono::seconds(g_login_lockout_s);
    entry.count = 0;
    entry.window_start = now;
  }
}

struct ConfirmToken {
  std::string user;
  std::string action;
  time_t expires = 0;
};
std::mutex g_confirm_mu;
std::map<std::string, ConfirmToken> g_confirm_tokens;

bool confirm_token_matches(const ConfirmToken &entry, const std::string &user,
                           const std::string &action, time_t now) {
  return entry.expires > now && entry.user == user && entry.action == action;
}

bool action_allowed_for_confirm(const std::string &action) {
  return action == "cmos_clear" || action == "sanitize_drive" || action == "reinstall_os" ||
         action == "iscsi_lun_delete";
}

// Unused tokens one user may hold at once; they expire within 300 s.
const size_t kConfirmTokensPerUser = 8;

bool mkdir_p(const std::string &path, mode_t mode = 0755) {
  if (path.empty()) return false;
  if (mkdir(path.c_str(), mode) == 0 || errno == EEXIST) return true;
  // Create parents
  size_t pos = 0;
  while ((pos = path.find('/', pos + 1)) != std::string::npos) {
    std::string parent = path.substr(0, pos);
    if (parent.empty()) continue;
    if (mkdir(parent.c_str(), mode) != 0 && errno != EEXIST) return false;
  }
  return mkdir(path.c_str(), mode) == 0 || errno == EEXIST;
}

std::string env_or(const char *key, const char *fallback) {
  const char *v = std::getenv(key);
  return (v && v[0]) ? std::string(v) : std::string(fallback);
}

std::string random_token_hex(size_t nbytes) {
  std::vector<uint8_t> buf(nbytes);
  if (!mg_random(buf.data(), buf.size())) {
    // Tokens are the whole authentication boundary: minting them from mongoose's
    // weak fallback PRNG must never happen, even in a degraded process. A
    // /dev/urandom failure means file descriptors are exhausted or worse, in
    // which case the server cannot serve anyway — refuse to run instead.
    fprintf(stderr, "strong randomness unavailable; refusing to mint tokens\n");
    _exit(1);
  }
  static const char *hex = "0123456789abcdef";
  std::string out;
  out.resize(nbytes * 2);
  for (size_t i = 0; i < nbytes; ++i) {
    out[i * 2] = hex[buf[i] >> 4];
    out[i * 2 + 1] = hex[buf[i] & 0xf];
  }
  return out;
}

std::string session_path(const std::string &token) {
  // Token is hex-only from us; still reject path chars.
  if (token.empty() || token.find('/') != std::string::npos ||
      token.find("..") != std::string::npos) {
    return "";
  }
  return g_session_dir + "/" + token;
}

bool parse_cookie(const struct mg_http_message *hm, std::string *token) {
  struct mg_str *cookie = mg_http_get_header((struct mg_http_message *)hm, "Cookie");
  if (!cookie || !cookie->buf) return false;
  std::string raw(cookie->buf, cookie->len);
  std::string key = std::string(kCookieName) + "=";
  size_t pos = 0;
  while (pos < raw.size()) {
    size_t next = raw.find(';', pos);
    std::string part = trim(raw.substr(pos, next == std::string::npos ? std::string::npos : next - pos));
    if (part.compare(0, key.size(), key) == 0) {
      *token = part.substr(key.size());
      return !token->empty();
    }
    if (next == std::string::npos) break;
    pos = next + 1;
  }
  return false;
}

bool load_session_file(const std::string &token, AuthUser *out, time_t *expires) {
  std::string path = session_path(token);
  if (path.empty()) return false;
  std::ifstream in(path);
  if (!in.is_open()) return false;
  std::string user, role;
  long exp = 0;
  std::string line;
  while (std::getline(in, line)) {
    line = trim(line);
    if (line.compare(0, 5, "user=") == 0) user = line.substr(5);
    else if (line.compare(0, 5, "role=") == 0) role = line.substr(5);
    else if (line.compare(0, 8, "expires=") == 0) {
      try { exp = std::stol(line.substr(8)); } catch (...) { exp = 0; }
    }
  }
  if (user.empty() || role.empty() || exp == 0) return false;
  if (std::time(nullptr) > exp) {
    unlink(path.c_str());
    return false;
  }
  if (out) {
    out->user = user;
    out->role = role;
  }
  if (expires) *expires = exp;
  return true;
}

bool write_session_file(const std::string &token, const AuthUser &user, time_t expires) {
  std::string path = session_path(token);
  if (path.empty()) return false;
  std::string tmp = path + ".tmp";
  std::ofstream out(tmp, std::ios::trunc);
  if (!out.is_open()) return false;
  out << "user=" << user.user << "\n";
  out << "role=" << user.role << "\n";
  out << "expires=" << expires << "\n";
  out.close();
  // close() also reports what could not be written, on a full disk for example.
  if (out && rename(tmp.c_str(), path.c_str()) == 0) return true;
  unlink(tmp.c_str());
  return false;
}

void delete_session_file(const std::string &token) {
  std::string path = session_path(token);
  if (!path.empty()) unlink(path.c_str());
}

// auth.conf line: username:password_hash:role
struct AuthRecord {
  std::string user;
  std::string hash;
  std::string role;
};

bool load_auth_records(std::vector<AuthRecord> *out) {
  out->clear();
  std::ifstream in(g_auth_conf);
  if (!in.is_open()) {
    std::cerr << "auth: cannot open " << g_auth_conf << std::endl;
    return false;
  }
  std::string line;
  while (std::getline(in, line)) {
    line = trim(line);
    if (line.empty() || line[0] == '#') continue;
    // Split into 3 fields on ':' — hash may start with $argon2id$...
    size_t c1 = line.find(':');
    if (c1 == std::string::npos) continue;
    size_t c2 = line.rfind(':');
    if (c2 == std::string::npos || c2 <= c1) continue;
    AuthRecord r;
    r.user = line.substr(0, c1);
    r.hash = line.substr(c1 + 1, c2 - c1 - 1);
    r.role = line.substr(c2 + 1);
    if (!r.user.empty() && !r.hash.empty() && !r.role.empty()) out->push_back(r);
  }
  return !out->empty();
}

// Each user's role in auth.conf now, reread whenever the file changes, so a
// session ends when its user is removed or given another role. The first line
// for a user wins, as at sign-in.
std::mutex g_roles_mu;
std::map<std::string, std::string> g_roles;
bool g_roles_loaded = false;
struct stat g_roles_stat{};

bool session_user_current(const AuthUser &u) {
  std::lock_guard<std::mutex> lock(g_roles_mu);
  struct stat st{};
  if (stat(g_auth_conf.c_str(), &st) == 0 &&
      (!g_roles_loaded || st.st_ino != g_roles_stat.st_ino || st.st_size != g_roles_stat.st_size ||
       st.st_mtim.tv_sec != g_roles_stat.st_mtim.tv_sec ||
       st.st_mtim.tv_nsec != g_roles_stat.st_mtim.tv_nsec)) {
    std::vector<AuthRecord> records;
    // A file that cannot be opened keeps the last roles read, rather than
    // signing everyone out over a passing error; an empty one has no users.
    if (load_auth_records(&records) || std::ifstream(g_auth_conf).is_open()) {
      g_roles.clear();
      for (const auto &r : records) g_roles.emplace(r.user, r.role);
      g_roles_loaded = true;
      g_roles_stat = st;
    }
  }
  auto it = g_roles.find(u.user);
  return it != g_roles.end() && it->second == u.role;
}

bool verify_sha256_hash(const std::string &encoded, const std::string &password) {
  // Format: sha256$<hex_salt>$<hex_digest> where digest = SHA256(salt_bytes || password)
  if (encoded.compare(0, 7, "sha256$") != 0) return false;
  size_t s1 = 7;
  size_t s2 = encoded.find('$', s1);
  if (s2 == std::string::npos) return false;
  std::string salt_hex = encoded.substr(s1, s2 - s1);
  std::string dig_hex = encoded.substr(s2 + 1);
  if (salt_hex.size() % 2 || dig_hex.size() != 64) return false;

  std::vector<uint8_t> salt(salt_hex.size() / 2);
  auto hexval = [](char c) -> int {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
  };
  for (size_t i = 0; i < salt.size(); ++i) {
    int a = hexval(salt_hex[i * 2]);
    int b = hexval(salt_hex[i * 2 + 1]);
    if (a < 0 || b < 0) return false;
    salt[i] = (uint8_t)((a << 4) | b);
  }

  std::vector<uint8_t> data = salt;
  data.insert(data.end(), password.begin(), password.end());
  uint8_t digest[32];
  mg_sha256(digest, data.data(), data.size());

  static const char *hex = "0123456789abcdef";
  std::string got;
  got.resize(64);
  for (int i = 0; i < 32; ++i) {
    got[i * 2] = hex[digest[i] >> 4];
    got[i * 2 + 1] = hex[digest[i] & 0xf];
  }
  // Constant-time-ish compare
  if (got.size() != dig_hex.size()) return false;
  unsigned diff = 0;
  for (size_t i = 0; i < got.size(); ++i) {
    char a = got[i];
    char b = dig_hex[i];
    if (b >= 'A' && b <= 'F') b = (char)(b - 'A' + 'a');
    diff |= (unsigned)(a ^ b);
  }
  return diff == 0;
}

bool verify_password(const std::string &encoded, const std::string &password) {
  if (encoded.compare(0, 10, "$argon2id$") == 0) {
    return argon2id_verify(encoded.c_str(), password.c_str(), password.size()) == ARGON2_OK;
  }
  if (encoded.compare(0, 9, "$argon2i$") == 0) {
    return argon2i_verify(encoded.c_str(), password.c_str(), password.size()) == ARGON2_OK;
  }
  if (encoded.compare(0, 9, "$argon2d$") == 0) {
    return argon2d_verify(encoded.c_str(), password.c_str(), password.size()) == ARGON2_OK;
  }
  if (encoded.compare(0, 7, "sha256$") == 0) {
    return verify_sha256_hash(encoded, password);
  }
  return false;
}

bool lookup_credentials(const std::string &username, const std::string &password,
                        AuthUser *out) {
  std::vector<AuthRecord> records;
  if (!load_auth_records(&records)) return false;
  for (const auto &r : records) {
    if (r.user != username) continue;
    if (!verify_password(r.hash, password)) return false;
    out->user = r.user;
    out->role = r.role;
    return true;
  }
  // An unknown user takes as long as a wrong password, so the answer's timing
  // does not say which usernames exist: check against a real user's hash and
  // ignore the result.
  const AuthRecord *decoy = &records.front();
  for (const auto &r : records) {
    if (r.hash.compare(0, 7, "$argon2") == 0) {
      decoy = &r;
      break;
    }
  }
  (void)verify_password(decoy->hash, password);
  return false;
}

void json_error(struct mg_connection *c, int status, const char *err, const char *msg) {
  mg_http_reply(c, status, "Content-Type: application/json\r\n",
                "{\"error\":\"%s\",\"message\":\"%s\"}\n", err, msg);
}

// A fresh random token for a local service, written to `path` (mode 0600) and
// returned, or "" if it could not be written. Never sent to browsers.
std::string write_service_token(const std::string &path, const char *what) {
  std::string token = random_token_hex(32);
  size_t slash = path.rfind('/');
  if (slash != std::string::npos && slash > 0) mkdir_p(path.substr(0, slash), 0755);
  std::string temporary = path + ".tmp";
  int fd = open(temporary.c_str(), O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC | O_NOFOLLOW, 0600);
  bool written = fd >= 0 && fchmod(fd, 0600) == 0 &&
                 write(fd, token.data(), token.size()) == static_cast<ssize_t>(token.size());
  if (fd >= 0) close(fd);
  if (written && rename(temporary.c_str(), path.c_str()) == 0) return token;
  unlink(temporary.c_str());
  std::cerr << "Warning: could not write the " << what << " token to " << path << std::endl;
  return "";
}

bool token_matches(const struct mg_str *given, const std::string &expected) {
  if (!given || expected.empty() || given->len != expected.size()) return false;
  unsigned char difference = 0;
  for (size_t i = 0; i < given->len; ++i) difference |= given->buf[i] ^ expected[i];
  return difference == 0;
}

// Whether a forwarded URI names the HDMI WHEP offer or its resource, and nothing else: "/whep/" then
// path segments of letters, digits, '-', '_' and '.', with no empty, "." or ".."
// segment and no escapes. Caddy routes such a path to MediaMTX exactly as written,
// so a token cannot be stretched to another route by a path that cleans differently.
bool whep_path(const std::string &path) {
  if (path.size() > 256 || (path != "/whep/hdmi/whep" && path.rfind("/whep/hdmi/whep/", 0) != 0)) return false;
  size_t start = 6;
  while (start <= path.size()) {
    size_t end = path.find('/', start);
    if (end == std::string::npos) end = path.size();
    std::string segment = path.substr(start, end - start);
    if (segment.empty() || segment == "." || segment == "..") return false;
    for (unsigned char ch : segment) {
      if (!std::isalnum(ch) && ch != '-' && ch != '_' && ch != '.') return false;
    }
    start = end + 1;
  }
  return true;
}

// For Caddy's forward_auth: true when the original request (X-Forwarded-Uri) is
// a WHEP request carrying a live video token whose session is still valid.
bool video_token_allows(const struct mg_http_message *hm) {
  struct mg_str *forwarded = mg_http_get_header((struct mg_http_message *)hm, "X-Forwarded-Uri");
  if (!forwarded || forwarded->len == 0 || forwarded->len > 1024) return false;
  std::string uri(forwarded->buf, forwarded->len);
  size_t question = uri.find('?');
  if (question == std::string::npos || !whep_path(uri.substr(0, question))) return false;
  std::string query_text = uri.substr(question + 1);
  struct mg_str query = mg_str_n(query_text.data(), query_text.size());
  char given[80] = {0};
  if (mg_http_get_var(&query, "token", given, sizeof(given)) != 64) return false;
  VideoToken found;
  {
    std::lock_guard<std::mutex> lock(g_video_mu);
    auto it = g_video_tokens.find(given);
    if (it == g_video_tokens.end()) return false;
    if (it->second.expires <= std::time(nullptr)) {
      g_video_tokens.erase(it);
      return false;
    }
    found = it->second;
  }
  // Signing out, or losing the account or its role, ends the token with the session.
  AuthUser current;
  return auth_session_token_valid(found.session, &current) && current.user == found.user;
}

// Issue a video token for the session `session` (user `user`). Expired tokens are
// dropped; a session holding the most tokens loses its oldest.
std::string issue_video_token(const std::string &session, const std::string &user) {
  std::string token = random_token_hex(32);
  std::lock_guard<std::mutex> lock(g_video_mu);
  time_t now = std::time(nullptr);
  auto oldest_of = [&](bool same_session) {
    auto oldest = g_video_tokens.end();
    for (auto it = g_video_tokens.begin(); it != g_video_tokens.end(); ++it) {
      if (same_session && it->second.session != session) continue;
      if (oldest == g_video_tokens.end() || it->second.serial < oldest->second.serial) oldest = it;
    }
    return oldest;
  };
  size_t held = 0;
  for (auto it = g_video_tokens.begin(); it != g_video_tokens.end();) {
    if (it->second.expires <= now) {
      it = g_video_tokens.erase(it);
      continue;
    }
    if (it->second.session == session) ++held;
    ++it;
  }
  if (held >= kVideoTokensPerSession) g_video_tokens.erase(oldest_of(true));
  if (g_video_tokens.size() >= kVideoTokensMax) g_video_tokens.erase(oldest_of(false));
  static uint64_t issued = 0;
  g_video_tokens[token] = VideoToken{session, user, now + g_video_token_ttl_s, ++issued};
  return token;
}

}  // namespace

bool auth_is_loopback_address(const std::string &address) { return is_loopback_address(address); }

void auth_init() {
  g_auth_disabled = false;
  const char *dis = std::getenv("KVM_AUTH_DISABLED");
  if (dis && (strcmp(dis, "1") == 0 || strcmp(dis, "true") == 0 || strcmp(dis, "TRUE") == 0)) {
    g_auth_disabled = true;
    std::cerr << "WARNING: KVM_AUTH_DISABLED=1 — authentication is OFF (lab bring-up only)\n";
  }

  // Prefer production path, then repo lab path.
  const char *env_conf = std::getenv("KVM_AUTH_CONF");
  if (env_conf && env_conf[0]) {
    g_auth_conf = env_conf;
  } else if (access("/etc/kvm/auth.conf", R_OK) == 0) {
    g_auth_conf = "/etc/kvm/auth.conf";
  } else {
    g_auth_conf = "config/auth.conf";
  }

  g_session_dir = env_or("KVM_SESSION_DIR", "");
  if (g_session_dir.empty()) {
    if (access("/var/lib/kvm", F_OK) == 0 || mkdir_p("/var/lib/kvm/sessions")) {
      g_session_dir = "/var/lib/kvm/sessions";
    } else {
      g_session_dir = "data/sessions";
    }
  }
  mkdir_p(g_session_dir, 0700);

  const char *lockout = std::getenv("KVM_LOGIN_LOCKOUT_S");
  if (lockout && *lockout) {
    int value = std::atoi(lockout);
    if (value >= 1 && value <= 3600) g_login_lockout_s = value;
  }
  const char *video_ttl = std::getenv("KVM_VIDEO_TOKEN_TTL_S");
  if (video_ttl && video_ttl[0]) {
    // Test fixture control for token expiry; production uses the 60 s default.
    try { g_video_token_ttl_s = std::stoi(video_ttl); } catch (...) { g_video_token_ttl_s = kVideoTokenTtlSec; }
    if (g_video_token_ttl_s < 1) g_video_token_ttl_s = kVideoTokenTtlSec;
  }
  const char *ttl = std::getenv("KVM_SESSION_TTL_S");
  if (ttl && ttl[0]) {
    try { g_session_ttl = std::stoi(ttl); } catch (...) { g_session_ttl = kDefaultTtlSec; }
    if (g_session_ttl < 60) g_session_ttl = 60;
  }

  // A fresh read-only token for the hub monitor on every start. It is only
  // readable by this service's user and is never sent to browsers.
  const std::string monitor_path = env_or("KVM_MONITOR_TOKEN_PATH", "/run/kvm/monitor.token");
  g_monitor_token = monitor_path != "off" ? write_service_token(monitor_path, "monitor") : "";

  // Likewise a token for local services that append to the audit log through
  // POST /api/audit/internal. By default it sits beside the monitor token.
  size_t monitor_slash = monitor_path.rfind('/');
  const std::string internal_default = monitor_path != "off" && monitor_slash != std::string::npos
      ? monitor_path.substr(0, monitor_slash + 1) + "audit.token" : "/run/kvm/audit.token";
  const std::string internal_path = env_or("KVM_AUDIT_TOKEN_PATH", internal_default.c_str());
  g_internal_token = internal_path != "off" ? write_service_token(internal_path, "audit") : "";

  // Likewise a token for local services that arm and restore the netboot menu through
  // POST /api/boot/select and POST /api/boot/clear -- exactly those two writes and
  // nothing else. By default it sits beside the monitor token.
  const std::string netboot_default = monitor_path != "off" && monitor_slash != std::string::npos
      ? monitor_path.substr(0, monitor_slash + 1) + "netboot.token" : "/run/kvm/netboot.token";
  const std::string netboot_path = env_or("KVM_NETBOOT_TOKEN_PATH", netboot_default.c_str());
  g_netboot_token = netboot_path != "off" ? write_service_token(netboot_path, "netboot") : "";

  std::cout << "Auth: conf=" << g_auth_conf
            << " sessions=" << g_session_dir
            << " disabled=" << (g_auth_disabled ? "yes" : "no") << std::endl;
}

bool auth_disabled() { return g_auth_disabled; }

bool auth_request_is_secure(const struct mg_http_message *hm) {
  const char *force = std::getenv("KVM_COOKIE_SECURE");
  if (force && (strcmp(force, "1") == 0 || strcmp(force, "true") == 0)) return true;
  struct mg_str *proto = mg_http_get_header((struct mg_http_message *)hm, "X-Forwarded-Proto");
  if (proto && proto->len >= 5 &&
      strncasecmp(proto->buf, "https", 5) == 0) {
    return true;
  }
  return false;
}

std::string auth_set_cookie_header(const std::string &token, bool secure) {
  std::ostringstream oss;
  oss << "Set-Cookie: " << kCookieName << "=" << token
      << "; Path=/; HttpOnly; SameSite=Strict";
  if (secure) oss << "; Secure";
  oss << "\r\n";
  return oss.str();
}

std::string auth_clear_cookie_header(bool secure) {
  std::ostringstream oss;
  oss << "Set-Cookie: " << kCookieName
      << "=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0";
  if (secure) oss << "; Secure";
  oss << "\r\n";
  return oss.str();
}

bool auth_is_public(const struct mg_http_message *hm) {
  // Keep this allowlist aligned with Caddy. verify checks the cookie itself.
  return mg_match(hm->uri, mg_str("/api/auth/login"), NULL) ||
         mg_match(hm->uri, mg_str("/api/auth/verify"), NULL) ||
         mg_match(hm->uri, mg_str("/login.html"), NULL) ||
         mg_match(hm->uri, mg_str("/styles.css"), NULL);
}

bool auth_check(const struct mg_http_message *hm, AuthUser *out) {
  // The hub monitor may read status, and nothing else. This is an allowlist
  // rather than "any GET": other GET routes hand out more than status, such as
  // the audit log and video tokens.
  struct mg_str *monitor = mg_http_get_header((struct mg_http_message *)hm, "X-KVM-Monitor-Token");
  if (monitor) {
    static const char *const readable[] = {
      "/api/capabilities", "/api/agent/observation", "/api/netboot", "/api/netdisk/status",
      "/api/inventory", "/api/bmc/health", "/api/bmc/sensors", "/api/alerts", "/api/video/health",
      "/api/thermal-camera/reading",
    };
    bool path_ok = false;
    for (const char *path : readable) path_ok = path_ok || mg_match(hm->uri, mg_str(path), NULL);
    if (!path_ok || g_monitor_token.empty() || mg_strcasecmp(hm->method, mg_str("GET")) != 0 ||
        monitor->len != g_monitor_token.size()) {
      return false;
    }
    unsigned char difference = 0;
    for (size_t i = 0; i < monitor->len; ++i) difference |= monitor->buf[i] ^ g_monitor_token[i];
    if (difference != 0) return false;
    if (out) {
      out->user = "monitor";
      out->role = "monitor";
    }
    return true;
  }
  if (g_auth_disabled) {
    if (out) {
      out->user = "lab";
      out->role = "admin";
    }
    return true;
  }
  std::string token;
  if (!parse_cookie(hm, &token)) return false;
  return auth_session_token_valid(token, out);
}

std::string auth_session_token(const struct mg_http_message *hm) {
  std::string token;
  return parse_cookie(hm, &token) ? token : std::string();
}

bool auth_session_token_valid(const std::string &token, AuthUser *out) {
  if (g_auth_disabled) {
    if (out) *out = AuthUser{"lab", "admin"};
    return true;
  }
  AuthUser u;
  if (!load_session_file(token, &u, nullptr) || !auth_role_known(u.role) || !session_user_current(u))
    return false;
  if (out) *out = u;
  return true;
}

bool auth_handle_http(struct mg_connection *c, struct mg_http_message *hm) {
  bool secure = auth_request_is_secure(hm);

  if (mg_match(hm->uri, mg_str("/api/auth/login"), NULL)) {
    if (mg_strcasecmp(hm->method, mg_str("POST")) != 0) {
      json_error(c, 405, "method_not_allowed", "POST required");
      return true;
    }
    char *username = mg_json_get_str(hm->body, "$.username");
    char *password = mg_json_get_str(hm->body, "$.password");
    std::string user = username ? username : "";
    std::string pass = password ? password : "";
    if (username) mg_free(username);
    if (password) {
      size_t n = strlen(password);
      memset(password, 0, n);
      mg_free(password);
    }

    if (g_auth_disabled) {
      AuthUser u{"lab", "admin"};
      std::string token = random_token_hex(32);
      time_t exp = std::time(nullptr) + g_session_ttl;
      write_session_file(token, u, exp);
      std::string hdr = "Content-Type: application/json\r\n" + auth_set_cookie_header(token, secure);
      mg_http_reply(c, 200, hdr.c_str(),
                    "{\"status\":\"ok\",\"user\":\"%s\",\"role\":\"%s\"}\n",
                    u.user.c_str(), u.role.c_str());
      return true;
    }

    const std::string client = login_client(c, hm);
    const std::string bucket = login_bucket(client);
    if (int wait = login_wait_seconds(bucket)) {
      audit_log("anonymous", "login", client, "api", "throttled");
      char retry[64];
      std::snprintf(retry, sizeof(retry), "Content-Type: application/json\r\nRetry-After: %d\r\n", wait);
      mg_http_reply(c, 429, retry,
                    "{\"error\":\"too_many_attempts\",\"message\":\"too many failed sign-ins; try again later\"}\n");
      return true;
    }
    // Argon2 verification takes long enough on the hub to stall keyboard and
    // mouse traffic, so it runs on a worker thread. Failures are recorded on
    // the loop afterwards even if the client hung up while waiting.
    struct LoginAttempt {
      std::string user;
      std::string pass;
      AuthUser found;
      bool ok = false;
    };
    auto attempt = std::make_shared<LoginAttempt>();
    attempt->user = user;
    attempt->pass = pass;
    std::fill(pass.begin(), pass.end(), '\0');
    DeferredStart started = deferred_background(
        c,
        [attempt] {
          attempt->ok = !attempt->user.empty() && !attempt->pass.empty() &&
                        lookup_credentials(attempt->user, attempt->pass, &attempt->found);
          std::fill(attempt->pass.begin(), attempt->pass.end(), '\0');
        },
        [attempt, client, bucket, secure](struct mg_connection *conn) {
          if (!attempt->ok) {
            // Do not echo username/password
            login_record_failure(bucket);
            audit_log("anonymous", "login", client, "api", "denied");
            if (conn) json_error(conn, 401, "invalid_credentials", "invalid username or password");
            return;
          }
          const AuthUser &u = attempt->found;
          if (!auth_role_known(u.role)) {
            // A role kvm-web does not know would otherwise get the run of everything
            // that is not admin-only.
            audit_log(u.user, "login", client, "api", "denied_role");
            if (conn) json_error(conn, 403, "role_not_allowed", "this account's role cannot sign in");
            return;
          }
          g_login_failures.erase(bucket);
          std::string token = random_token_hex(32);
          time_t exp = std::time(nullptr) + g_session_ttl;
          if (!write_session_file(token, u, exp)) {
            audit_log(u.user, "login", client, "api", "error");
            if (conn) json_error(conn, 500, "session_error",
                                 "could not save the session; the hub's disk may be full");
            return;
          }
          audit_log(u.user, "login", client, "api", "ok");
          if (!conn) return;  // The session expires unused.
          std::string hdr = "Content-Type: application/json\r\n" + auth_set_cookie_header(token, secure);
          mg_http_reply(conn, 200, hdr.c_str(),
                        "{\"status\":\"ok\",\"user\":\"%s\",\"role\":\"%s\"}\n",
                        u.user.c_str(), u.role.c_str());
        });
    if (started != DeferredStart::Started) {
      mg_http_reply(c, 503, "Content-Type: application/json\r\nRetry-After: 1\r\n",
                    "{\"error\":\"busy\",\"message\":\"other sign-ins are being checked; try again\"}\n");
    }
    return true;
  }

  if (mg_match(hm->uri, mg_str("/api/auth/logout"), NULL)) {
    if (mg_strcasecmp(hm->method, mg_str("POST")) != 0) {
      json_error(c, 405, "method_not_allowed", "POST required");
      return true;
    }
    std::string token;
    if (parse_cookie(hm, &token)) delete_session_file(token);
    std::string hdr = "Content-Type: application/json\r\n" + auth_clear_cookie_header(secure);
    mg_http_reply(c, 200, hdr.c_str(), "{\"status\":\"ok\"}\n");
    return true;
  }

  if (mg_match(hm->uri, mg_str("/api/auth/me"), NULL)) {
    AuthUser u;
    if (!auth_check(hm, &u)) {
      json_error(c, 401, "unauthorized", "authentication required");
      return true;
    }
    mg_http_reply(c, 200, "Content-Type: application/json\r\n",
                  "{\"user\":\"%s\",\"role\":\"%s\"}\n", u.user.c_str(), u.role.c_str());
    return true;
  }

  if (mg_match(hm->uri, mg_str("/api/auth/verify"), NULL)) {
    // Caddy forward_auth: 204 if valid, 401 otherwise. No body. A video token
    // counts only for the HDMI WHEP request Caddy is asking about, never as a session.
    if (auth_check(hm, nullptr) || video_token_allows(hm)) {
      mg_http_reply(c, 204, "", "");
    } else {
      mg_http_reply(c, 401, "", "");
    }
    return true;
  }

  if (mg_match(hm->uri, mg_str("/api/video/token"), NULL)) {
    if (mg_strcasecmp(hm->method, mg_str("GET")) != 0) {
      json_error(c, 405, "method_not_allowed", "GET required");
      return true;
    }
    // Any signed-in role may watch the video, as with the session cookie itself.
    AuthUser u;
    if (!auth_check(hm, &u) || u.role == "monitor") {
      json_error(c, 401, "unauthorized", "authentication required");
      return true;
    }
    std::string token = issue_video_token(auth_session_token(hm), u.user);
    // Never written to the audit log or console output.
    mg_http_reply(c, 200, "Content-Type: application/json\r\nCache-Control: no-store\r\n",
                  "{\"url\":\"/whep/hdmi/whep?token=%s\",\"token\":\"%s\",\"expires_in\":%d}\n",
                  token.c_str(), token.c_str(), g_video_token_ttl_s);
    return true;
  }

  if (mg_match(hm->uri, mg_str("/api/auth/confirm"), NULL)) {
    if (mg_strcasecmp(hm->method, mg_str("POST")) != 0) {
      json_error(c, 405, "method_not_allowed", "POST required");
      return true;
    }
    AuthUser u;
    if (!auth_check(hm, &u)) {
      json_error(c, 401, "unauthorized", "authentication required");
      return true;
    }
    char *action = mg_json_get_str(hm->body, "$.action");
    std::string act = action ? action : "";
    if (action) mg_free(action);
    if (!action_allowed_for_confirm(act)) {
      json_error(c, 400, "invalid_action", "unsupported confirm action");
      return true;
    }
    // Every confirmable action (CMOS clear and other destructive ones) is admin-only.
    if (!auth_is_admin(u)) {
      json_error(c, 403, "forbidden", "admin role required");
      return true;
    }
    int ttl = 60;
    double ttl_d = 0;
    // Clamp as a double: converting an out-of-range or non-finite value to int is undefined.
    if (mg_json_get_num(hm->body, "$.ttl_s", &ttl_d)) {
      ttl = ttl_d <= 300 ? (ttl_d >= 5 ? (int)ttl_d : 5) : 300;
      if (ttl_d != ttl_d) ttl = 5;  // NaN
    }

    std::string token = random_token_hex(24);
    {
      std::lock_guard<std::mutex> lock(g_confirm_mu);
      // Drop expired entries opportunistically
      time_t now = std::time(nullptr);
      size_t held = 0;
      for (auto it = g_confirm_tokens.begin(); it != g_confirm_tokens.end();) {
        if (it->second.expires <= now) {
          it = g_confirm_tokens.erase(it);
          continue;
        }
        if (it->second.user == u.user) ++held;
        ++it;
      }
      if (held >= kConfirmTokensPerUser) {
        mg_http_reply(c, 429, "Content-Type: application/json\r\nRetry-After: 60\r\n",
                      "{\"error\":\"too_many_tokens\","
                      "\"message\":\"too many unused confirmation tokens; use or let one expire\"}\n");
        return true;
      }
      g_confirm_tokens[token] = ConfirmToken{u.user, act, now + ttl};
    }
    // Never write the token to audit/logs here
    mg_http_reply(c, 200, "Content-Type: application/json\r\n",
                  "{\"confirm_token\":\"%s\",\"expires_in\":%d}\n", token.c_str(), ttl);
    return true;
  }

  return false;
}

bool auth_internal_token_valid(const struct mg_http_message *hm) {
  return token_matches(mg_http_get_header((struct mg_http_message *)hm, "X-KVM-Internal-Token"),
                       g_internal_token);
}

bool auth_netboot_token_valid(const struct mg_http_message *hm) {
  return token_matches(mg_http_get_header((struct mg_http_message *)hm, "X-KVM-Netboot-Token"),
                       g_netboot_token);
}

bool auth_is_admin(const AuthUser &u) { return u.role == "admin"; }

bool auth_role_known(const std::string &role) {
  return role == "admin" || role == "operator" || role == "viewer";
}

bool auth_can_control(const AuthUser &u) { return u.role == "admin" || u.role == "operator"; }

bool auth_confirm_token_valid(const std::string &token, const std::string &user,
                              const std::string &action) {
  if (token.empty()) return false;
  std::lock_guard<std::mutex> lock(g_confirm_mu);
  auto it = g_confirm_tokens.find(token);
  return it != g_confirm_tokens.end() &&
         confirm_token_matches(it->second, user, action, std::time(nullptr));
}

bool auth_consume_confirm_token(const std::string &token, const std::string &user,
                                const std::string &action) {
  if (token.empty()) return false;
  std::lock_guard<std::mutex> lock(g_confirm_mu);
  auto it = g_confirm_tokens.find(token);
  if (it == g_confirm_tokens.end() ||
      !confirm_token_matches(it->second, user, action, std::time(nullptr))) {
    return false;
  }
  g_confirm_tokens.erase(it);
  return true;
}
