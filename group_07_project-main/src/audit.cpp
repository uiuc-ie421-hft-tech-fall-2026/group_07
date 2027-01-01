#include "audit.hpp"
#include "auth.hpp"
#include "vendor/cJSON.h"

#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <algorithm>
#include <fcntl.h>
#include <fstream>
#include <functional>
#include <iostream>
#include <mutex>
#include <sstream>
#include <string>
#include <sys/stat.h>
#include <unistd.h>
#include <vector>

namespace {

std::string g_audit_path;
// Hardware actions finish on worker threads and audit from there.
std::mutex g_audit_write_mutex;

bool mkdir_p(const std::string &path, mode_t mode = 0755) {
  if (path.empty()) return false;
  size_t pos = 0;
  while ((pos = path.find('/', pos + 1)) != std::string::npos) {
    std::string parent = path.substr(0, pos);
    if (parent.empty()) continue;
    if (mkdir(parent.c_str(), mode) != 0 && errno != EEXIST) return false;
  }
  return mkdir(path.c_str(), mode) == 0 || errno == EEXIST;
}

std::string iso8601_now() {
  time_t t = std::time(nullptr);
  struct tm tm{};
  gmtime_r(&t, &tm);
  char buf[64];
  std::strftime(buf, sizeof(buf), "%Y-%m-%dT%H:%M:%SZ", &tm);
  return buf;
}

std::string random_id() {
  uint8_t buf[8];
  mg_random(buf, sizeof(buf));
  static const char *hex = "0123456789abcdef";
  std::string out(16, '0');
  for (int i = 0; i < 8; ++i) {
    out[i * 2] = hex[buf[i] >> 4];
    out[i * 2 + 1] = hex[buf[i] & 0xf];
  }
  return out;
}

std::string json_escape(const std::string &s) {
  std::string out;
  out.reserve(s.size() + 8);
  for (char c : s) {
    switch (c) {
      case '\\': out += "\\\\"; break;
      case '"': out += "\\\""; break;
      case '\n': out += "\\n"; break;
      case '\r': out += "\\r"; break;
      case '\t': out += "\\t"; break;
      default:
        if ((unsigned char)c < 0x20) {
          char tmp[8];
          snprintf(tmp, sizeof(tmp), "\\u%04x", (unsigned char)c);
          out += tmp;
        } else {
          out += c;
        }
    }
  }
  return out;
}

// Whether a line is one whole JSON object. A crash or full disk can leave part of a record, or two
// run together, and the parser alone accepts text after the object.
bool whole_record(const std::string &line) {
  for (unsigned char ch : line) if (ch < 0x20) return false;
  const char *end = nullptr;
  cJSON *record = cJSON_ParseWithLengthOpts(line.data(), line.size(), &end, false);
  const bool whole = cJSON_IsObject(record) && end == line.data() + line.size();
  cJSON_Delete(record);
  return whole;
}

// Append one record on a line of its own, or leave the log as it was. Called with the write lock held.
bool append_record(const std::string &record) {
  int fd = open(g_audit_path.c_str(), O_RDWR | O_APPEND | O_CREAT | O_CLOEXEC, 0644);
  if (fd < 0) {
    std::cerr << "audit: failed to open " << g_audit_path << std::endl;
    return false;
  }
  struct stat st{};
  bool ok = fstat(fd, &st) == 0;
  // A line cut short earlier must not swallow this record.
  char last = '\n';
  if (ok && S_ISREG(st.st_mode) && st.st_size > 0) ok = pread(fd, &last, 1, st.st_size - 1) == 1;
  if (ok) {
    const std::string line = (last == '\n' ? "" : "\n") + record + "\n";
    size_t written = 0;
    while (written < line.size()) {
      const ssize_t n = write(fd, line.data() + written, line.size() - written);
      if (n < 0 && errno == EINTR) continue;
      if (n <= 0) break;
      written += static_cast<size_t>(n);
    }
    ok = written == line.size();
    if (!ok && written > 0 && S_ISREG(st.st_mode) && ftruncate(fd, st.st_size) != 0)
      std::cerr << "audit: could not remove a partly written record" << std::endl;
  }
  close(fd);
  if (!ok) std::cerr << "audit: failed to write " << g_audit_path << std::endl;
  return ok;
}

// The log is appended to forever, so readers walk it backwards from the end and
// stop once they have enough lines: a request for the newest entry costs one
// small read however long the log has grown.
constexpr size_t kTailBlock = 64 * 1024;
constexpr size_t kTailMaxLine = 1024 * 1024;

std::string join_array(const std::vector<std::string> &lines) {
  std::string body = "[";
  for (size_t i = 0; i < lines.size(); ++i) {
    if (i) body += ',';
    body += lines[i];
  }
  body += ']';
  return body;
}

// Rotate before the log passes KVM_AUDIT_MAX_BYTES (default 16 MiB, 0 = never),
// keeping one previous file as <path>.1.
off_t audit_max_bytes() {
  const char *env = std::getenv("KVM_AUDIT_MAX_BYTES");
  if (!env || !env[0]) return 16 * 1024 * 1024;
  char *end = nullptr;
  long long value = std::strtoll(env, &end, 10);
  return (end && *end == '\0' && value >= 0) ? static_cast<off_t>(value) : 16 * 1024 * 1024;
}

// POST /api/audit/internal: one record from a local service. The body is small
// and every field is checked, so a record reads like kvm-web's own.
constexpr size_t kInternalBodyMax = 8192;
constexpr size_t kInternalMetaMax = 4096;

struct InternalRecord {
  std::string user;
  std::string action;
  std::string target;
  std::string result;
  std::string meta;  // a JSON object with "source" set
};

// Lower-case word: a letter, then up to max-1 of letters, digits and `extra`.
bool word_ok(const std::string &value, size_t max, const char *extra) {
  if (value.empty() || value.size() > max || value[0] < 'a' || value[0] > 'z') return false;
  for (char ch : value) {
    bool ok = (ch >= 'a' && ch <= 'z') || (ch >= '0' && ch <= '9') || std::strchr(extra, ch);
    if (!ok || ch == '\0') return false;
  }
  return true;
}

// Free text for user and target: printable, no control characters.
bool text_ok(const std::string &value, size_t max) {
  if (value.size() > max) return false;
  for (unsigned char ch : value) {
    if (ch < 0x20 || ch == 0x7f) return false;
  }
  return true;
}

bool parse_internal_record(const struct mg_str &body, InternalRecord *out, std::string *problem) {
  cJSON *root = cJSON_ParseWithLength(body.buf, body.len);
  struct Cleanup {
    cJSON *item;
    ~Cleanup() { cJSON_Delete(item); }
  } cleanup{root};
  if (!cJSON_IsObject(root)) {
    *problem = "body must be a JSON object";
    return false;
  }
  for (cJSON *item = root->child; item; item = item->next) {
    const std::string key = item->string ? item->string : "";
    if (key != "source" && key != "action" && key != "result" && key != "user" && key != "target" &&
        key != "meta") {
      *problem = "unknown field";
      return false;
    }
  }
  auto string_field = [&](const char *name, std::string *value) {
    cJSON *item = cJSON_GetObjectItemCaseSensitive(root, name);
    if (!item) return true;
    if (!cJSON_IsString(item) || !item->valuestring) return false;
    *value = item->valuestring;
    return true;
  };
  std::string source;
  if (!string_field("source", &source) || !word_ok(source, 32, "-")) {
    *problem = "source must be a service name such as kvm-hub";
    return false;
  }
  if (!string_field("action", &out->action) || !word_ok(out->action, 64, "_.-")) {
    *problem = "action must be a lower-case name of up to 64 characters";
    return false;
  }
  if (!string_field("result", &out->result) || !word_ok(out->result, 32, "_")) {
    *problem = "result must be a lower-case word such as ok or error";
    return false;
  }
  out->user.clear();
  if (!string_field("user", &out->user) || !text_ok(out->user, 64)) {
    *problem = "user must be text of up to 64 characters";
    return false;
  }
  if (out->user.empty()) out->user = source;
  out->target.clear();
  if (!string_field("target", &out->target) || !text_ok(out->target, 256)) {
    *problem = "target must be text of up to 256 characters";
    return false;
  }
  cJSON *meta = cJSON_GetObjectItemCaseSensitive(root, "meta");
  if (meta && !cJSON_IsObject(meta)) {
    *problem = "meta must be a JSON object";
    return false;
  }
  cJSON *record_meta = meta ? cJSON_Duplicate(meta, 1) : cJSON_CreateObject();
  if (!record_meta) {
    *problem = "meta could not be read";
    return false;
  }
  cJSON_DeleteItemFromObjectCaseSensitive(record_meta, "source");
  cJSON_AddStringToObject(record_meta, "source", source.c_str());
  char *printed = cJSON_PrintUnformatted(record_meta);
  cJSON_Delete(record_meta);
  out->meta = printed ? printed : "";
  if (printed) cJSON_free(printed);
  if (out->meta.empty() || out->meta.size() > kInternalMetaMax) {
    *problem = "meta must be at most 4096 bytes";
    return false;
  }
  return true;
}

}  // namespace

std::vector<std::string> audit_tail_lines(const std::string &path, size_t want,
                                          const std::function<bool(const std::string &)> &keep) {
  std::vector<std::string> out;
  if (want == 0) return out;
  int fd = open(path.c_str(), O_RDONLY | O_CLOEXEC);
  if (fd < 0) return out;
  struct stat st{};
  if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode)) {
    close(fd);
    return out;
  }
  off_t pos = st.st_size;
  std::string tail;  // text between the read position and the oldest line handled so far
  std::vector<char> block(kTailBlock);
  while (pos > 0 && out.size() < want) {
    size_t n = static_cast<size_t>(std::min<off_t>(pos, static_cast<off_t>(kTailBlock)));
    pos -= static_cast<off_t>(n);
    if (pread(fd, block.data(), n, pos) != static_cast<ssize_t>(n)) break;
    tail.insert(0, block.data(), n);
    size_t end = tail.size();
    while (out.size() < want && end > 0) {
      size_t newline = tail.rfind('\n', end - 1);
      if (newline == std::string::npos) break;
      std::string line = tail.substr(newline + 1, end - newline - 1);
      end = newline;
      if (!line.empty() && keep(line)) out.push_back(std::move(line));
    }
    tail.resize(end);
    if (tail.size() > kTailMaxLine) break;  // not a JSONL log; stop rather than buffer it all
  }
  if (pos == 0 && out.size() < want && !tail.empty() && tail.size() <= kTailMaxLine && keep(tail))
    out.push_back(tail);
  close(fd);
  return out;
}

void audit_init() {
  const char *env = std::getenv("KVM_AUDIT_PATH");
  if (env && env[0]) {
    g_audit_path = env;
  } else if (access("/var/lib/kvm", F_OK) == 0 || mkdir_p("/var/lib/kvm/audit")) {
    g_audit_path = "/var/lib/kvm/audit/actions.jsonl";
  } else {
    mkdir_p("data/audit");
    g_audit_path = "data/audit/actions.jsonl";
  }

  // Ensure parent dir exists
  size_t slash = g_audit_path.rfind('/');
  if (slash != std::string::npos) {
    mkdir_p(g_audit_path.substr(0, slash), 0755);
  }

  // Touch file
  std::ofstream out(g_audit_path, std::ios::app);
  std::cout << "Audit: path=" << g_audit_path << std::endl;
}

std::string audit_log(const std::string &user, const std::string &action,
                      const std::string &target, const std::string &via,
                      const std::string &result, const std::string &meta_json) {
  if (g_audit_path.empty()) return "";

  std::string meta = meta_json.empty() ? "{}" : meta_json;
  const std::string request_id = random_id();
  std::ostringstream line;
  line << "{"
       << "\"ts\":\"" << iso8601_now() << "\","
       << "\"request_id\":\"" << request_id << "\","
       << "\"user\":\"" << json_escape(user) << "\","
       << "\"action\":\"" << json_escape(action) << "\","
       << "\"target\":\"" << json_escape(target) << "\","
       << "\"via\":\"" << json_escape(via) << "\","
       << "\"result\":\"" << json_escape(result) << "\","
       << "\"meta\":" << meta
       << "}";

  std::lock_guard<std::mutex> lock(g_audit_write_mutex);
  off_t max_bytes = audit_max_bytes();
  struct stat st{};
  if (max_bytes > 0 && stat(g_audit_path.c_str(), &st) == 0 &&
      st.st_size > 0 && st.st_size + static_cast<off_t>(line.str().size() + 1) > max_bytes) {
    std::string previous = g_audit_path + ".1";
    if (std::rename(g_audit_path.c_str(), previous.c_str()) != 0)
      std::cerr << "audit: failed to rotate " << g_audit_path << std::endl;
  }
  return append_record(line.str()) ? request_id : "";
}

bool audit_handle_internal(struct mg_connection *c, struct mg_http_message *hm) {
  if (!mg_match(hm->uri, mg_str("/api/audit/internal"), NULL)) return false;
  const char *json = "Content-Type: application/json\r\nCache-Control: no-store\r\n";
  if (mg_strcasecmp(hm->method, mg_str("POST")) != 0) {
    mg_http_reply(c, 405, json, "{\"error\":\"method_not_allowed\",\"message\":\"POST required\"}\n");
    return true;
  }
  // Only a service on this machine, talking to kvm-web directly. Caddy is also on
  // loopback but always adds X-Forwarded-For, so anything it forwards is refused
  // here, token or not; a browser's session cookie never counts.
  char peer[64];
  mg_snprintf(peer, sizeof(peer), "%M", mg_print_ip, &c->rem);
  const std::string address = peer;
  const bool loopback = auth_is_loopback_address(address);
  if (!loopback || mg_http_get_header(hm, "X-Forwarded-For") || mg_http_get_header(hm, "X-Forwarded-Host") ||
      mg_http_get_header(hm, "Forwarded")) {
    mg_http_reply(c, 403, json, "{\"error\":\"internal_only\",\"message\":\"local services only\"}\n");
    return true;
  }
  if (!auth_internal_token_valid(hm)) {
    mg_http_reply(c, 401, json,
                  "{\"error\":\"unauthorized\",\"message\":\"the internal audit token is required\"}\n");
    return true;
  }
  if (hm->body.len > kInternalBodyMax) {
    mg_http_reply(c, 413, json, "{\"error\":\"too_large\",\"message\":\"record too large\"}\n");
    return true;
  }
  InternalRecord record;
  std::string problem;
  if (!parse_internal_record(hm->body, &record, &problem)) {
    mg_http_reply(c, 400, json, "{\"error\":\"invalid_record\",\"message\":\"%s\"}\n", problem.c_str());
    return true;
  }
  // ts, request_id and via are kvm-web's own; a service cannot set them.
  const std::string id = audit_log(record.user, record.action, record.target, "internal",
                                   record.result, record.meta);
  if (id.empty()) {
    mg_http_reply(c, 500, json, "{\"error\":\"audit_unavailable\",\"message\":\"the record was not written\"}\n");
    return true;
  }
  mg_http_reply(c, 200, json, "{\"status\":\"ok\",\"request_id\":\"%s\"}\n", id.c_str());
  return true;
}

bool audit_handle_http(struct mg_connection *c, struct mg_http_message *hm) {
  if (!mg_match(hm->uri, mg_str("/api/audit"), NULL)) return false;

  if (mg_strcasecmp(hm->method, mg_str("GET")) != 0) {
    mg_http_reply(c, 405, "Content-Type: application/json\r\n",
                  "{\"error\":\"method_not_allowed\",\"message\":\"GET required\"}\n");
    return true;
  }

  int limit = 50;
  char limbuf[32];
  if (mg_http_get_var(&hm->query, "limit", limbuf, sizeof(limbuf)) > 0) {
    try {
      limit = std::stoi(limbuf);
    } catch (...) {
      limit = 50;
    }
  }
  if (limit < 1) limit = 1;
  if (limit > 500) limit = 500;

  char actbuf[64] = {0};
  bool filter_action = mg_http_get_var(&hm->query, "action", actbuf, sizeof(actbuf)) > 0;
  std::string action_filter = filter_action ? actbuf : "";

  // Newest first, for UI convenience.
  std::string needle = "\"action\":\"" + action_filter + "\"";
  std::vector<std::string> lines = audit_tail_lines(g_audit_path, static_cast<size_t>(limit),
      [&](const std::string &line) {
        return (!filter_action || line.find(needle) != std::string::npos) && whole_record(line);
      });

  mg_http_reply(c, 200, "Content-Type: application/json\r\nCache-Control: no-store\r\n", "%s",
                join_array(lines).c_str());
  return true;
}

std::string audit_recent_json(size_t limit) {
  if (limit > 100) limit = 100;
  return join_array(audit_tail_lines(g_audit_path, limit, [](const std::string &line) {
    return line.size() <= 16384 && whole_record(line);
  }));
}
