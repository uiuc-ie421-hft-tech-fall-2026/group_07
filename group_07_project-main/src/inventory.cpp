#include "inventory.hpp"
#include "audit.hpp"
#include "vendor/cJSON.h"

#include <cctype>
#include <chrono>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <arpa/inet.h>
#include <fcntl.h>
#include <fstream>
#include <map>
#include <mutex>
#include <string>
#include <sys/stat.h>
#include <unistd.h>

namespace {
std::string path() {
    const char *value = std::getenv("KVM_INVENTORY_PATH");
    return value && *value ? value : "/var/lib/kvm/inventory/snapshots.jsonl";
}

void error(mg_connection *c, int status, const char *code) {
    mg_http_reply(c, status, "Content-Type: application/json\r\n", "{\"error\":\"%s\"}\n", code);
}

bool slug(const char *value) {
    if (!value || !*value || std::strlen(value) > 64 ||
        (!std::islower(static_cast<unsigned char>(*value)) &&
         !std::isdigit(static_cast<unsigned char>(*value)))) return false;
    for (const unsigned char *p = reinterpret_cast<const unsigned char *>(value); *p; ++p)
        if (!std::islower(*p) && !std::isdigit(*p) && *p != '-' && *p != '_') return false;
    return true;
}

bool utc_timestamp(const char *value) {
    if (!value || std::strlen(value) != 20) return false;
    for (int i = 0; i < 20; ++i) {
        if (i == 4 || i == 7) { if (value[i] != '-') return false; }
        else if (i == 10) { if (value[i] != 'T') return false; }
        else if (i == 13 || i == 16) { if (value[i] != ':') return false; }
        else if (i == 19) { if (value[i] != 'Z') return false; }
        else if (!std::isdigit(static_cast<unsigned char>(value[i]))) return false;
    }
    return true;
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
    int fd = open(path().c_str(), O_WRONLY | O_APPEND | O_CREAT | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (fd < 0) return false;
    struct stat st{};
    const std::string line = data + "\n";
    bool okay = fstat(fd, &st) == 0 && S_ISREG(st.st_mode) &&
                write(fd, line.data(), line.size()) == static_cast<ssize_t>(line.size()) &&
                fsync(fd) == 0;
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
std::mutex g_report_mutex;
std::map<std::string, std::pair<std::chrono::steady_clock::time_point, unsigned>> g_report_rates;

bool boot_subnet_contains(const std::string &client) {
    const char *configured = std::getenv("KVM_BOOT_NETBOOT_CONFIG");
    std::ifstream file(configured && *configured ? configured : "/etc/pikvm/netboot.conf");
    std::string line, cidr;
    while (std::getline(file, line)) {
        if (line.rfind("ADDR=", 0) == 0) { cidr = line.substr(5); break; }
    }
    if (cidr.size() >= 2 && (cidr.front() == '\'' || cidr.front() == '"') &&
        cidr.back() == cidr.front()) cidr = cidr.substr(1, cidr.size() - 2);
    auto slash = cidr.find('/');
    if (slash == std::string::npos) return false;
    std::string prefix_text = cidr.substr(slash + 1);
    if (prefix_text.empty() || prefix_text.size() > 2 ||
        prefix_text.find_first_not_of("0123456789") != std::string::npos) return false;
    int prefix = std::atoi(prefix_text.c_str());
    if (prefix < 8 || prefix > 30) return false;
    in_addr network{}, address{};
    if (inet_pton(AF_INET, cidr.substr(0, slash).c_str(), &network) != 1 ||
        inet_pton(AF_INET, client.c_str(), &address) != 1) return false;
    uint32_t mask = 0xffffffffu << (32 - prefix);
    uint32_t host = ntohl(address.s_addr);
    return (ntohl(network.s_addr) & mask) == (host & mask) &&
           (host & ~mask) != 0 && (host & ~mask) != (~mask & 0xffffffffu);
}

bool boot_token_matches(const mg_str *header) {
    if (!header || header->len < 40 || header->len > 135 ||
        std::strncmp(header->buf, "Bearer ", 7) != 0) return false;
    const char *configured = std::getenv("KVM_BOOT_TOKEN_PATH");
    const char *file = configured && *configured ? configured : "/etc/kvm/boot_token";
    int fd = open(file, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0) return false;
    struct stat info{};
    char token[130]{};
    ssize_t count = read(fd, token, sizeof(token));
    bool valid = fstat(fd, &info) == 0 && S_ISREG(info.st_mode) &&
                 (info.st_mode & 0077) == 0 && count >= 32 && count <= 129;
    close(fd);
    if (!valid) return false;
    size_t length = static_cast<size_t>(count);
    while (length && (token[length - 1] == '\n' || token[length - 1] == '\r')) --length;
    if (length < 32 || length > 128 || header->len != length + 7) return false;
    unsigned char difference = 0;
    for (size_t i = 0; i < length; ++i)
        difference |= static_cast<unsigned char>(header->buf[i + 7] ^ token[i]);
    return difference == 0;
}

bool report_rate_ok(const std::string &client) {
    std::lock_guard<std::mutex> lock(g_report_mutex);
    const auto now = std::chrono::steady_clock::now();
    if (g_report_rates.size() > 256) g_report_rates.clear();
    auto &entry = g_report_rates[client];
    if (entry.second == 0 || now - entry.first >= std::chrono::minutes(1)) entry = {now, 0};
    return ++entry.second <= 10;
}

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
                if (cJSON_IsObject(record) && cJSON_IsString(id) && slug(id->valuestring))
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
    const mg_str *forwarded = mg_http_get_header(hm, "X-KVM-Boot-IP");
    std::string client = forwarded && forwarded->len < 64 ?
        std::string(forwarded->buf, forwarded->len) : "";
    if (std::strcmp(peer, "127.0.0.1") != 0 || !boot_subnet_contains(client) ||
        !boot_token_matches(mg_http_get_header(hm, "Authorization"))) {
        error(c, 401, "unauthorized");
        return true;
    }
    if (!report_rate_ok(client)) {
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
        bool valid = cJSON_IsObject(input) && cJSON_IsString(id) && slug(id->valuestring) &&
                     cJSON_IsString(source) && std::strcmp(source->valuestring, "linux_dmi") == 0 &&
                     cJSON_IsString(observed) && utc_timestamp(observed->valuestring) &&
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
        if (!slug(id.c_str()) || !records.count(id)) { error(c, 404, "inventory_not_found"); return true; }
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
