#include "audit.hpp"
#include "vendor/cJSON.h"

#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <ctime>
#include <deque>
#include <fstream>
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

}  // namespace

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

void audit_log(const std::string &user, const std::string &action,
               const std::string &target, const std::string &via,
               const std::string &result, const std::string &meta_json) {
  if (g_audit_path.empty()) return;

  std::string meta = meta_json.empty() ? "{}" : meta_json;
  std::ostringstream line;
  line << "{"
       << "\"ts\":\"" << iso8601_now() << "\","
       << "\"request_id\":\"" << random_id() << "\","
       << "\"user\":\"" << json_escape(user) << "\","
       << "\"action\":\"" << json_escape(action) << "\","
       << "\"target\":\"" << json_escape(target) << "\","
       << "\"via\":\"" << json_escape(via) << "\","
       << "\"result\":\"" << json_escape(result) << "\","
       << "\"meta\":" << meta
       << "}\n";

  std::lock_guard<std::mutex> lock(g_audit_write_mutex);
  std::ofstream out(g_audit_path, std::ios::app);
  if (!out.is_open()) {
    std::cerr << "audit: failed to open " << g_audit_path << std::endl;
    return;
  }
  out << line.str();
  out.flush();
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

  std::ifstream in(g_audit_path);
  std::deque<std::string> lines;
  if (in.is_open()) {
    std::string line;
    while (std::getline(in, line)) {
      if (line.empty()) continue;
      if (filter_action) {
        std::string needle = "\"action\":\"" + action_filter + "\"";
        if (line.find(needle) == std::string::npos) continue;
      }
      lines.push_back(line);
      if ((int)lines.size() > limit) lines.pop_front();
    }
  }

  // Keep last `limit` entries; return newest-last (file order) as array
  // Prefer newest-first for UI convenience
  std::ostringstream body;
  body << "[";
  bool first = true;
  for (auto it = lines.rbegin(); it != lines.rend(); ++it) {
    if (!first) body << ",";
    body << *it;
    first = false;
  }
  body << "]";

  mg_http_reply(c, 200, "Content-Type: application/json\r\n", "%s", body.str().c_str());
  return true;
}

std::string audit_recent_json(size_t limit) {
  if (limit > 100) limit = 100;
  std::ifstream in(g_audit_path);
  std::deque<std::string> lines;
  std::string line;
  while (in.is_open() && std::getline(in, line)) {
    if (line.empty() || line.size() > 16384) continue;
    cJSON *record = cJSON_ParseWithLength(line.data(), line.size());
    if (cJSON_IsObject(record)) {
      lines.push_back(line);
      if (lines.size() > limit) lines.pop_front();
    }
    cJSON_Delete(record);
  }
  std::ostringstream result;
  result << '[';
  bool first = true;
  for (auto it = lines.rbegin(); it != lines.rend(); ++it) {
    if (!first) result << ',';
    result << *it;
    first = false;
  }
  result << ']';
  return result.str();
}
