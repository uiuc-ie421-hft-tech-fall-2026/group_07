#include "inventory.hpp"
#include "audit.hpp"
#include "boot_report.hpp"
#include "vendor/cJSON.h"

#include <cctype>
#include <chrono>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <arpa/inet.h>
#include <fcntl.h>
#include <fstream>
#include <iostream>
#include <map>
#include <mutex>
#include <string>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>

bool valid_rescue_transport(const cJSON *record) {
    const cJSON *via = cJSON_GetObjectItemCaseSensitive(record, "transport");
    if (!via) return true;
    const cJSON *actor = cJSON_GetObjectItemCaseSensitive(record, "recorded_by");
    if (!cJSON_IsString(via) || !cJSON_IsString(actor)) return false;
    return (std::strcmp(via->valuestring, "rescue_nfs") == 0 ||
            std::strcmp(via->valuestring, "rescue_iscsi") == 0) &&
           std::strcmp(via->valuestring, actor->valuestring) == 0;
}

namespace {
std::string path() {
    const char *value = std::getenv("KVM_INVENTORY_PATH");
    return value && *value ? value : "/var/lib/kvm/inventory/snapshots.jsonl";
}

void error(mg_connection *c, int status, const char *code) {
    mg_http_reply(c, status, "Content-Type: application/json\r\n", "{\"error\":\"%s\"}\n", code);
}

bool field(const cJSON *source, const char *key, cJSON *target) {
    const cJSON *item = cJSON_GetObjectItemCaseSensitive(source, key);
    if (!item || cJSON_IsNull(item)) { cJSON_AddNullToObject(target, key); return true; }
    if (!cJSON_IsString(item) || !item->valuestring || std::strlen(item->valuestring) > 128) return false;
    for (const unsigned char *p = reinterpret_cast<const unsigned char *>(item->valuestring); *p; ++p)
        if (*p < 0x20 || *p == 0x7f) return false;
    cJSON_AddStringToObject(target, key, item->valuestring);
    return true;
}

std::string now_utc() {
    std::time_t now = std::time(nullptr);
    struct tm utc{};
    gmtime_r(&now, &utc);
    char result[32];
    std::strftime(result, sizeof(result), "%Y-%m-%dT%H:%M:%SZ", &utc);
    return result;
}

bool append(const std::string &data) {
    int fd = open(path().c_str(), O_RDWR | O_APPEND | O_CREAT | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (fd < 0) return false;
    struct stat st{};
    bool okay = fstat(fd, &st) == 0 && S_ISREG(st.st_mode);
    // The rescue importers append to this store too, under this lock. Never wait for
    // it: this thread also carries keyboard and mouse input. Without it the record is
    // still appended; only the truncate below, which could take one of their lines,
    // is skipped.
    const bool locked = okay && flock(fd, LOCK_EX | LOCK_NB) == 0;
    if (okay) okay = fstat(fd, &st) == 0;
    // A line cut short earlier (crash, full disk) must not swallow this record.
    char last = '\n';
    if (okay && st.st_size > 0) okay = pread(fd, &last, 1, st.st_size - 1) == 1;
    if (okay) {
        const std::string line = (last == '\n' ? "" : "\n") + data + "\n";
        okay = write(fd, line.data(), line.size()) == static_cast<ssize_t>(line.size()) &&
               fsync(fd) == 0;
        // Take back whatever part of a failed record reached the file. Should that
        // not be possible, the next append still starts on a new line.
        if (!okay && (!locked || ftruncate(fd, st.st_size) != 0))
            std::cerr << "Inventory: could not remove a partly written record" << std::endl;
    }
    close(fd);
    return okay;
}

// The console asks for the inventory every 15 s but it only changes on import,
// so the parsed snapshot is reused until the file's identity, size or mtime moves.
struct LatestCache {
    std::string path;
    dev_t dev = 0;
    ino_t ino = 0;
    off_t size = -1;
    struct timespec mtime{};
    std::map<std::string, std::string> records;
};
LatestCache g_latest_cache;
std::mutex g_latest_mutex;

bool same_file(const LatestCache &cache, const std::string &file, const struct stat &st) {
    return cache.path == file && cache.dev == st.st_dev && cache.ino == st.st_ino &&
           cache.size == st.st_size && cache.mtime.tv_sec == st.st_mtim.tv_sec &&
           cache.mtime.tv_nsec == st.st_mtim.tv_nsec;
}

std::map<std::string, std::string> latest() {
    std::map<std::string, std::string> result;
    std::string file = path();
    int fd = open(file.c_str(), O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0) return result;
    struct stat st{};
    if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode)) { close(fd); return result; }
    std::lock_guard<std::mutex> lock(g_latest_mutex);
    if (same_file(g_latest_cache, file, st)) { close(fd); return g_latest_cache.records; }
    char buffer[4096];
    std::string line;
    ssize_t count;
    while ((count = read(fd, buffer, sizeof(buffer))) > 0) {
        for (ssize_t i = 0; i < count; ++i) {
            if (buffer[i] == '\n') {
                cJSON *record = cJSON_ParseWithLength(line.data(), line.size());
                const cJSON *id = record ? cJSON_GetObjectItemCaseSensitive(record, "machine_id") : nullptr;
                if (cJSON_IsObject(record) && valid_rescue_transport(record) && cJSON_IsString(id) && boot_report_slug(id->valuestring))
                    result[id->valuestring] = line;
                cJSON_Delete(record);
                line.clear();
            } else if (line.size() < 16384) line += buffer[i];
        }
    }
    close(fd);
    g_latest_cache = LatestCache{file, st.st_dev, st.st_ino, st.st_size, st.st_mtim, result};
    return result;
}
}  // namespace

bool inventory_handle_boot_report(mg_connection *c, mg_http_message *hm) {
    if (!mg_match(hm->uri, mg_str("/api/inventory/report"), nullptr)) return false;
    if (mg_strcmp(hm->method, mg_str("POST")) != 0) {
        error(c, 405, "method_not_allowed");
        return true;
    }
    char peer[64]{};
    mg_snprintf(peer, sizeof(peer), "%M", mg_print_ip, &c->rem);
    std::string client = boot_report_client(c, hm);
    if (std::strcmp(peer, "127.0.0.1") != 0 || !boot_subnet_contains(client) ||
        !boot_token_matches(mg_http_get_header(hm, "Authorization"))) {
        error(c, 401, "unauthorized");
        return true;
    }
    if (!boot_report_rate_ok("inventory", client)) {
        error(c, 429, "rate_limited");
        return true;
    }
    return inventory_handle_http(c, hm, "rescue_boot");
}

bool inventory_handle_http(mg_connection *c, mg_http_message *hm, const std::string &user) {
    std::string uri(hm->uri.buf, hm->uri.len);
    if (uri != "/api/inventory" && uri != "/api/inventory/manual" &&
        uri.rfind("/api/inventory/", 0) != 0) return false;
    bool get = mg_strcmp(hm->method, mg_str("GET")) == 0;
    bool post = mg_strcmp(hm->method, mg_str("POST")) == 0;
    if (uri == "/api/inventory/manual" || uri == "/api/inventory/report") {
        if (!post) { error(c, 405, "method_not_allowed"); return true; }
        if (hm->body.len == 0 || hm->body.len > 8192) { error(c, 413, "invalid_inventory_size"); return true; }
        cJSON *input = cJSON_ParseWithLength(hm->body.buf, hm->body.len);
        const cJSON *id = input ? cJSON_GetObjectItemCaseSensitive(input, "machine_id") : nullptr;
        const cJSON *source = input ? cJSON_GetObjectItemCaseSensitive(input, "source") : nullptr;
        const cJSON *observed = input ? cJSON_GetObjectItemCaseSensitive(input, "observed_at") : nullptr;
        const cJSON *status = input ? cJSON_GetObjectItemCaseSensitive(input, "status") : nullptr;
        const cJSON *system = input ? cJSON_GetObjectItemCaseSensitive(input, "system") : nullptr;
        const cJSON *board = input ? cJSON_GetObjectItemCaseSensitive(input, "board") : nullptr;
        const cJSON *bios = input ? cJSON_GetObjectItemCaseSensitive(input, "bios") : nullptr;
        bool valid = cJSON_IsObject(input) && cJSON_IsString(id) && boot_report_slug(id->valuestring) &&
                     cJSON_IsString(source) && std::strcmp(source->valuestring, "linux_dmi") == 0 &&
                     cJSON_IsString(observed) && boot_report_utc_timestamp(observed->valuestring) &&
                     cJSON_IsString(status) && (std::strcmp(status->valuestring, "observed") == 0 ||
                     std::strcmp(status->valuestring, "unavailable") == 0) &&
                     cJSON_IsObject(system) && cJSON_IsObject(board) && cJSON_IsObject(bios);
        cJSON *record = cJSON_CreateObject();
        if (valid) {
            cJSON_AddStringToObject(record, "machine_id", id->valuestring);
            cJSON_AddStringToObject(record, "source", "linux_dmi");
            cJSON_AddStringToObject(record, "observed_at", observed->valuestring);
            cJSON_AddStringToObject(record, "status", status->valuestring);
            cJSON *normalized_system = cJSON_CreateObject();
            cJSON *normalized_board = cJSON_CreateObject();
            cJSON *normalized_bios = cJSON_CreateObject();
            valid = field(system, "vendor", normalized_system) && field(system, "product", normalized_system) &&
                    field(system, "serial", normalized_system) && field(system, "uuid", normalized_system) &&
                    field(board, "vendor", normalized_board) && field(board, "name", normalized_board) &&
                    field(board, "serial", normalized_board) && field(bios, "version", normalized_bios);
            cJSON_AddItemToObject(record, "system", normalized_system);
            cJSON_AddItemToObject(record, "board", normalized_board);
            cJSON_AddItemToObject(record, "bios", normalized_bios);
            cJSON_AddStringToObject(record, "recorded_at", now_utc().c_str());
            cJSON_AddStringToObject(record, "recorded_by", user.c_str());
        }
        char *printed = valid ? cJSON_PrintUnformatted(record) : nullptr;
        std::string data = printed ? printed : "";
        cJSON_free(printed);
        cJSON_Delete(record);
        cJSON_Delete(input);
        if (!valid || data.empty()) { error(c, 400, "invalid_inventory"); return true; }
        if (!append(data)) { error(c, 503, "inventory_store_unavailable"); return true; }
        audit_log(user, uri == "/api/inventory/report" ? "inventory_boot_report" : "inventory_manual_import",
                  "inventory", "api", "ok");
        mg_http_reply(c, 201, "Content-Type: application/json\r\n", "%s\n", data.c_str());
        return true;
    }
    if (!get) { error(c, 405, "method_not_allowed"); return true; }
    auto records = latest();
    if (uri == "/api/inventory") {
        std::string body = "{\"machines\":[";
        bool first = true;
        for (const auto &entry : records) {
            if (!first) body += ',';
            first = false;
            body += entry.second;
        }
        body += "]}";
        mg_http_reply(c, 200, "Content-Type: application/json\r\n", "%s\n", body.c_str());
    } else {
        std::string id = uri.substr(std::strlen("/api/inventory/"));
        if (!boot_report_slug(id.c_str()) || !records.count(id)) { error(c, 404, "inventory_not_found"); return true; }
        mg_http_reply(c, 200, "Content-Type: application/json\r\n", "%s\n", records[id].c_str());
    }
    return true;
}

std::string inventory_latest_json() {
    auto records = latest();
    std::string body = "[";
    bool first = true;
    for (const auto &entry : records) {
        if (!first) body += ',';
        first = false;
        body += entry.second;
    }
    body += "]";
    return body;
}
