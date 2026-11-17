#include "memory_findings.hpp"
#include "audit.hpp"
#include "inventory.hpp"
#include "vendor/cJSON.h"

#include <algorithm>
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <fcntl.h>
#include <string>
#include <sys/stat.h>
#include <unistd.h>
#include <vector>

namespace {
std::string store_path() {
    const char *value = std::getenv("KVM_MEMORY_FINDINGS_PATH");
    return value && *value ? value : "/var/lib/kvm/diagnostics/memory.jsonl";
}

void error(struct mg_connection *c, int status, const char *code) {
    mg_http_reply(c, status, "Content-Type: application/json\r\n", "{\"error\":\"%s\"}\n", code);
}

bool short_string(const cJSON *object, const char *key, size_t limit, bool required) {
    const cJSON *item = cJSON_GetObjectItemCaseSensitive(object, key);
    return (!item && !required) || (cJSON_IsString(item) && item->valuestring &&
           std::strlen(item->valuestring) <= limit && (item->valuestring[0] || !required));
}

bool string_array(const cJSON *object, const char *key, size_t max_items) {
    const cJSON *array = cJSON_GetObjectItemCaseSensitive(object, key);
    if (!cJSON_IsArray(array) || cJSON_GetArraySize(array) > static_cast<int>(max_items)) return false;
    const cJSON *item = nullptr;
    cJSON_ArrayForEach(item, array) {
        if (!cJSON_IsString(item) || !item->valuestring || std::strlen(item->valuestring) > 512) return false;
    }
    return true;
}

std::string now_utc() {
    std::time_t now = std::time(nullptr);
    struct tm utc{};
    gmtime_r(&now, &utc);
    char value[32];
    std::strftime(value, sizeof(value), "%Y-%m-%dT%H:%M:%SZ", &utc);
    return value;
}

bool append_record(const std::string &data) {
    std::string path = store_path();
    int fd = open(path.c_str(), O_WRONLY | O_APPEND | O_CREAT | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (fd < 0) return false;
    struct stat st{};
    bool okay = fstat(fd, &st) == 0 && S_ISREG(st.st_mode) &&
                write(fd, data.data(), data.size()) == static_cast<ssize_t>(data.size()) &&
                write(fd, "\n", 1) == 1 && fsync(fd) == 0;
    close(fd);
    return okay;
}

std::vector<std::string> read_records() {
    std::vector<std::string> result;
    std::string path = store_path();
    int fd = open(path.c_str(), O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0) return result;
    struct stat st{};
    if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode)) { close(fd); return result; }
    std::string line;
    char buffer[4096];
    ssize_t count;
    while ((count = read(fd, buffer, sizeof(buffer))) > 0) {
        for (ssize_t i = 0; i < count; ++i) {
            if (buffer[i] == '\n') {
                if (!line.empty()) {
                    cJSON *parsed = cJSON_ParseWithLength(line.data(), line.size());
                    if (cJSON_IsObject(parsed)) {
                        result.push_back(line);
                        if (result.size() > 100) result.erase(result.begin());
                    }
                    cJSON_Delete(parsed);
                }
                line.clear();
            } else if (line.size() < 65536) line += buffer[i];
        }
    }
    close(fd);
    return result;
}
}  // namespace

std::string memory_findings_latest_json() {
    auto records = read_records();
    return records.empty() ? "null" : records.back();
}

bool memory_findings_handle_http(struct mg_connection *c, struct mg_http_message *hm,
                                 const std::string &user) {
    std::string uri(hm->uri.buf, hm->uri.len);
    if (uri != "/api/diagnostics/memory" && uri != "/api/diagnostics/memory/latest" &&
        uri != "/api/diagnostics/memory/history" && uri != "/api/diagnostics/report") return false;
    bool post = mg_strcmp(hm->method, mg_str("POST")) == 0;
    bool get = mg_strcmp(hm->method, mg_str("GET")) == 0;
    if (uri == "/api/diagnostics/memory") {
        if (!post) { error(c, 405, "method_not_allowed"); return true; }
        if (hm->body.len == 0 || hm->body.len > 8192) { error(c, 413, "invalid_finding_size"); return true; }
        cJSON *body = cJSON_ParseWithLength(hm->body.buf, hm->body.len);
        const cJSON *confidence = body ? cJSON_GetObjectItemCaseSensitive(body, "confidence") : nullptr;
        bool valid = cJSON_IsObject(body) && short_string(body, "machine_id", 64, true) &&
                     short_string(body, "slot_label", 64, true) &&
                     short_string(body, "locator", 128, false) &&
                     short_string(body, "part_number", 128, false) &&
                     short_string(body, "serial", 128, false) &&
                     string_array(body, "evidence", 16) && string_array(body, "actionable", 8) &&
                     cJSON_IsNumber(confidence) && confidence->valuedouble >= 0 && confidence->valuedouble <= 1;
        if (!valid) { cJSON_Delete(body); error(c, 400, "invalid_memory_finding"); return true; }
        cJSON_DeleteItemFromObjectCaseSensitive(body, "recorded_at");
        cJSON_DeleteItemFromObjectCaseSensitive(body, "recorded_by");
        cJSON_AddStringToObject(body, "recorded_at", now_utc().c_str());
        cJSON_AddStringToObject(body, "recorded_by", user.c_str());
        char *printed = cJSON_PrintUnformatted(body);
        std::string data = printed ? printed : "";
        cJSON_free(printed);
        cJSON_Delete(body);
        if (data.empty() || !append_record(data)) { error(c, 503, "finding_store_unavailable"); return true; }
        audit_log(user, "memory_finding_create", "memory", "api", "ok");
        mg_http_reply(c, 201, "Content-Type: application/json\r\n", "%s\n", data.c_str());
        return true;
    }
    if (!get) { error(c, 405, "method_not_allowed"); return true; }
    auto records = read_records();
    if (uri == "/api/diagnostics/report") {
        cJSON *report = cJSON_CreateObject();
        cJSON_AddStringToObject(report, "generated_at", now_utc().c_str());
        cJSON_AddStringToObject(report, "scope", "single-machine-maintenance-snapshot");
        cJSON_AddStringToObject(report, "verification", "recorded-evidence-only");
        cJSON *findings = cJSON_CreateArray();
        for (const auto &line : records) {
            cJSON *finding = cJSON_ParseWithLength(line.data(), line.size());
            if (finding) cJSON_AddItemToArray(findings, finding);
        }
        cJSON_AddItemToObject(report, "memory_findings", findings);
        std::string audit_json = audit_recent_json(100);
        cJSON *events = cJSON_ParseWithLength(audit_json.data(), audit_json.size());
        cJSON_AddItemToObject(report, "audit_events", events ? events : cJSON_CreateArray());
        std::string inventory_json = inventory_latest_json();
        cJSON *inventory = cJSON_ParseWithLength(inventory_json.data(), inventory_json.size());
        cJSON_AddItemToObject(report, "inventory", inventory ? inventory : cJSON_CreateArray());
        char *printed = cJSON_PrintUnformatted(report);
        std::string data = printed ? printed : "{}";
        cJSON_free(printed);
        cJSON_Delete(report);
        mg_http_reply(c, 200, "Content-Type: application/json\r\nContent-Disposition: attachment; filename=maintenance-report.json\r\nCache-Control: no-store\r\n",
                      "%s\n", data.c_str());
        return true;
    }
    if (uri == "/api/diagnostics/memory/latest") {
        mg_http_reply(c, 200, "Content-Type: application/json\r\n", "%s\n",
                      records.empty() ? "null" : records.back().c_str());
    } else {
        std::string body = "{\"findings\":[";
        for (size_t i = 0; i < records.size(); ++i) {
            if (i) body += ',';
            body += records[i];
        }
        body += "]}";
        mg_http_reply(c, 200, "Content-Type: application/json\r\n", "%s\n", body.c_str());
    }
    return true;
}
