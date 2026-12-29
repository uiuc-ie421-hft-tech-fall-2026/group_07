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
#include <iostream>
#include <mutex>
#include <string>
#include <sys/stat.h>
#include <unistd.h>
#include <vector>

namespace {
std::string store_path() {
    const char *value = std::getenv("KVM_MEMORY_FINDINGS_PATH");
    return value && *value ? value : "/var/lib/kvm/diagnostics/memory.jsonl";
}

std::string edac_store_path() {
    const char *value = std::getenv("KVM_EDAC_PATH");
    return value && *value ? value : "/var/lib/kvm/diagnostics/edac.jsonl";
}

std::string clock_store_path() {
    const char *value = std::getenv("KVM_CLOCK_PATH");
    return value && *value ? value : "/var/lib/kvm/diagnostics/clock.jsonl";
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
    int fd = open(path.c_str(), O_RDWR | O_APPEND | O_CREAT | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (fd < 0) return false;
    struct stat st{};
    bool okay = fstat(fd, &st) == 0 && S_ISREG(st.st_mode);
    // A line cut short earlier (crash, full disk) must not swallow this record.
    char last = '\n';
    if (okay && st.st_size > 0) okay = pread(fd, &last, 1, st.st_size - 1) == 1;
    if (okay) {
        const std::string line = (last == '\n' ? "" : "\n") + data + "\n";
        okay = write(fd, line.data(), line.size()) == static_cast<ssize_t>(line.size()) &&
               fsync(fd) == 0;
        // Take back whatever part of a failed record reached the file. Should that
        // fail too, the next append still starts on a new line.
        if (!okay && ftruncate(fd, st.st_size) != 0)
            std::cerr << "Memory findings: could not remove a partly written record" << std::endl;
    }
    close(fd);
    return okay;
}

// Every stored line: findings and the resolutions recorded against them.
std::vector<std::string> read_jsonl_records(const std::string &path, size_t max_line,
                                             size_t max_records, const char *source_filter) {
    std::vector<std::string> result;
    int fd = open(path.c_str(), O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0) return result;
    struct stat st{};
    if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode)) { close(fd); return result; }
    std::string line;
    bool overlong = false;
    char buffer[4096];
    ssize_t count;
    while ((count = read(fd, buffer, sizeof(buffer))) > 0) {
        for (ssize_t i = 0; i < count; ++i) {
            if (buffer[i] == '\n') {
                if (!line.empty() && !overlong) {
                    cJSON *parsed = cJSON_ParseWithLength(line.data(), line.size());
                    const cJSON *source = source_filter ? cJSON_GetObjectItemCaseSensitive(parsed, "source") : nullptr;
                    if (cJSON_IsObject(parsed) && (!source_filter ||
                        (cJSON_IsString(source) && source->valuestring &&
                         std::strcmp(source->valuestring, source_filter) == 0 && valid_rescue_transport(parsed)))) {
                        result.push_back(line);
                        if (result.size() > max_records) result.erase(result.begin());
                    }
                    cJSON_Delete(parsed);
                }
                line.clear();
                overlong = false;
            } else if (line.size() < max_line) line += buffer[i];
            else overlong = true;
        }
    }
    close(fd);
    return result;
}

std::vector<std::string> read_raw_records() {
    return read_jsonl_records(store_path(), 65536, 400, nullptr);
}

std::string text_field(const cJSON *object, const char *key) {
    const cJSON *item = cJSON_GetObjectItemCaseSensitive(object, key);
    return cJSON_IsString(item) && item->valuestring ? item->valuestring : "";
}

bool is_resolution(const cJSON *record) {
    return text_field(record, "type") == "resolution";
}

struct Finding {
    std::string json;   // the finding, with a "resolved" object once it has been closed
    bool resolved = false;
};

// The last 100 findings in file order. A finding is resolved by a later
// resolution record for the same machine and slot; a newer finding for that
// slot is open again.
std::vector<Finding> read_findings() {
    std::vector<cJSON *> records;
    for (const auto &line : read_raw_records()) {
        if (cJSON *parsed = cJSON_ParseWithLength(line.data(), line.size())) records.push_back(parsed);
    }
    std::vector<Finding> findings;
    for (size_t i = 0; i < records.size(); ++i) {
        cJSON *record = records[i];
        if (is_resolution(record)) continue;
        const std::string machine = text_field(record, "machine_id");
        const std::string slot = text_field(record, "slot_label");
        const cJSON *resolution = nullptr;
        for (size_t later = i + 1; later < records.size() && !resolution; ++later) {
            if (is_resolution(records[later]) && text_field(records[later], "machine_id") == machine &&
                text_field(records[later], "slot_label") == slot) resolution = records[later];
        }
        Finding finding;
        if (resolution) {
            cJSON *resolved = cJSON_CreateObject();
            cJSON_AddStringToObject(resolved, "note", text_field(resolution, "note").c_str());
            cJSON_AddStringToObject(resolved, "resolved_at", text_field(resolution, "recorded_at").c_str());
            cJSON_AddStringToObject(resolved, "resolved_by", text_field(resolution, "recorded_by").c_str());
            cJSON_DeleteItemFromObjectCaseSensitive(record, "resolved");
            cJSON_AddItemToObject(record, "resolved", resolved);
            finding.resolved = true;
        } else {
            cJSON_DeleteItemFromObjectCaseSensitive(record, "resolved");
        }
        char *printed = cJSON_PrintUnformatted(record);
        if (printed) {
            finding.json = printed;
            cJSON_free(printed);
            findings.push_back(finding);
        }
    }
    for (cJSON *record : records) cJSON_Delete(record);
    if (findings.size() > 100) findings.erase(findings.begin(), findings.end() - 100);
    return findings;
}

std::vector<std::string> read_records() {
    std::vector<std::string> result;
    for (const auto &finding : read_findings()) result.push_back(finding.json);
    return result;
}
}  // namespace

// The most recent finding that has not been resolved, or "null".
//
// GET /api/agent/observation asks for this on every console status poll (every 3 s per open
// tab, plus the hub monitor), and reading it parses the whole store. The answer is kept until
// the store file changes: findings and resolutions are only ever appended, which changes its
// size and modification time.
std::string memory_findings_latest_json() {
    static std::mutex mutex;
    static bool cached = false;
    static std::string cached_path;
    static struct stat cached_stat{};
    static std::string cached_json;

    const std::string path = store_path();
    struct stat st{};
    const bool have_stat = stat(path.c_str(), &st) == 0;
    {
        std::lock_guard<std::mutex> lock(mutex);
        if (cached && have_stat && path == cached_path && st.st_dev == cached_stat.st_dev &&
            st.st_ino == cached_stat.st_ino && st.st_size == cached_stat.st_size &&
            st.st_mtim.tv_sec == cached_stat.st_mtim.tv_sec && st.st_mtim.tv_nsec == cached_stat.st_mtim.tv_nsec)
            return cached_json;
    }
    std::string latest = "null";
    auto findings = read_findings();
    for (auto it = findings.rbegin(); it != findings.rend(); ++it) {
        if (!it->resolved) { latest = it->json; break; }
    }
    std::lock_guard<std::mutex> lock(mutex);
    cached = have_stat;
    cached_path = path;
    cached_stat = st;
    cached_json = latest;
    return latest;
}

// Capture-time ordering for imported observations. Lines arrive in import order, and a snapshot
// transferred late is older than what follows it in the file; observed_at is an ISO UTC string,
// so plain string comparison is chronological. Records without a valid time sort oldest.
std::string observed_at_of(const std::string &line) {
    cJSON *parsed = cJSON_ParseWithLength(line.data(), line.size());
    std::string value;
    const cJSON *item = parsed ? cJSON_GetObjectItemCaseSensitive(parsed, "observed_at") : nullptr;
    if (cJSON_IsString(item) && item->valuestring) value = item->valuestring;
    cJSON_Delete(parsed);
    return value;
}

void sort_by_observed_at(std::vector<std::string> &records) {
    std::stable_sort(records.begin(), records.end(), [](const std::string &a, const std::string &b) {
        return observed_at_of(a) < observed_at_of(b);
    });
}

// Observation stores are append-only and import-ordered; a snapshot transferred late is older
// than lines that follow it. Scanning therefore keeps a generous window (a memory bound only —
// rescue imports append a handful of lines per run), sorts by capture time, and only then keeps
// the newest max_records, so a burst of late old snapshots can never evict a newer capture.
std::vector<std::string> read_observation_records(const std::string &path, const char *source,
                                                  size_t max_records) {
    auto scanned = read_jsonl_records(path, 16384, 512, source);
    sort_by_observed_at(scanned);
    if (scanned.size() > max_records) scanned.erase(scanned.begin(), scanned.end() - max_records);
    return scanned;
}

bool memory_findings_handle_http(struct mg_connection *c, struct mg_http_message *hm,
                                 const std::string &user) {
    std::string uri(hm->uri.buf, hm->uri.len);
    if (uri != "/api/diagnostics/memory" && uri != "/api/diagnostics/memory/latest" &&
        uri != "/api/diagnostics/memory/resolve" &&
        uri != "/api/diagnostics/memory/history" && uri != "/api/diagnostics/report" &&
        uri != "/api/diagnostics/edac/latest" && uri != "/api/diagnostics/edac/history" &&
        uri != "/api/diagnostics/clock/latest" && uri != "/api/diagnostics/clock/history") return false;
    bool post = mg_strcmp(hm->method, mg_str("POST")) == 0;
    bool get = mg_strcmp(hm->method, mg_str("GET")) == 0;
    if (uri == "/api/diagnostics/edac/latest" || uri == "/api/diagnostics/edac/history" ||
        uri == "/api/diagnostics/clock/latest" || uri == "/api/diagnostics/clock/history") {
        if (!get) { error(c, 405, "method_not_allowed"); return true; }
        const bool clock = uri.find("/clock/") != std::string::npos;
        auto observations = read_observation_records(clock ? clock_store_path() : edac_store_path(),
                                                     clock ? "linux_ptp_sysfs" : "linux_edac", 20);
        if (uri.find("/latest") != std::string::npos) {
            mg_http_reply(c, 200, "Content-Type: application/json\r\nCache-Control: no-store\r\n", "%s\n",
                          observations.empty() ? "null" : observations.back().c_str());
        } else {
            std::string body = "{\"observations\":[";
            for (size_t i = 0; i < observations.size(); ++i) {
                if (i) body += ',';
                body += observations[i];
            }
            body += "]}";
            mg_http_reply(c, 200, "Content-Type: application/json\r\nCache-Control: no-store\r\n", "%s\n", body.c_str());
        }
        return true;
    }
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
        cJSON_DeleteItemFromObjectCaseSensitive(body, "type");
        cJSON_DeleteItemFromObjectCaseSensitive(body, "resolved");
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
    if (uri == "/api/diagnostics/memory/resolve") {
        if (!post) { error(c, 405, "method_not_allowed"); return true; }
        if (hm->body.len == 0 || hm->body.len > 2048) { error(c, 413, "invalid_resolution_size"); return true; }
        cJSON *body = cJSON_ParseWithLength(hm->body.buf, hm->body.len);
        bool valid = cJSON_IsObject(body) && short_string(body, "machine_id", 64, true) &&
                     short_string(body, "slot_label", 64, true) && short_string(body, "note", 512, true);
        if (!valid) { cJSON_Delete(body); error(c, 400, "invalid_resolution"); return true; }
        const std::string machine = text_field(body, "machine_id");
        const std::string slot = text_field(body, "slot_label");
        bool open_finding = false;
        for (const auto &finding : read_findings()) {
            cJSON *parsed = cJSON_ParseWithLength(finding.json.data(), finding.json.size());
            if (!finding.resolved && text_field(parsed, "machine_id") == machine &&
                text_field(parsed, "slot_label") == slot) open_finding = true;
            cJSON_Delete(parsed);
        }
        if (!open_finding) { cJSON_Delete(body); error(c, 404, "no_open_finding"); return true; }
        cJSON *record = cJSON_CreateObject();
        cJSON_AddStringToObject(record, "type", "resolution");
        cJSON_AddStringToObject(record, "machine_id", machine.c_str());
        cJSON_AddStringToObject(record, "slot_label", slot.c_str());
        cJSON_AddStringToObject(record, "note", text_field(body, "note").c_str());
        cJSON_AddStringToObject(record, "recorded_at", now_utc().c_str());
        cJSON_AddStringToObject(record, "recorded_by", user.c_str());
        cJSON_Delete(body);
        char *printed = cJSON_PrintUnformatted(record);
        std::string data = printed ? printed : "";
        cJSON_free(printed);
        cJSON_Delete(record);
        if (data.empty() || !append_record(data)) { error(c, 503, "finding_store_unavailable"); return true; }
        audit_log(user, "memory_finding_resolve", machine + "/" + slot, "api", "ok");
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
        auto add_latest_observation = [report](const char *key, const std::string &path, const char *source) {
            const auto observations = read_observation_records(path, source, 1);
            cJSON *record = observations.empty() ? nullptr :
                cJSON_ParseWithLength(observations.back().data(), observations.back().size());
            cJSON_AddItemToObject(report, key, record ? record : cJSON_CreateNull());
        };
        add_latest_observation("edac_observation", edac_store_path(), "linux_edac");
        add_latest_observation("clock_observation", clock_store_path(), "linux_ptp_sysfs");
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
