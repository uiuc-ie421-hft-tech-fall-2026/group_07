#include "component_map.hpp"
#include "vendor/cJSON.h"

#include <cctype>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <set>
#include <string>
#include <sys/stat.h>
#include <unistd.h>

namespace {
bool slug(const std::string &value) {
    if (value.empty() || value.size() > 64 ||
        !(std::islower(static_cast<unsigned char>(value[0])) || std::isdigit(static_cast<unsigned char>(value[0]))))
        return false;
    for (unsigned char ch : value)
        if (!std::islower(ch) && !std::isdigit(ch) && ch != '-' && ch != '_') return false;
    return true;
}

bool text(const cJSON *object, const char *key, size_t limit, bool required) {
    const cJSON *value = cJSON_GetObjectItemCaseSensitive(object, key);
    if (!value) return !required;
    if (!cJSON_IsString(value) || !value->valuestring) return false;
    size_t length = std::strlen(value->valuestring);
    if (length > limit || (required && length == 0)) return false;
    for (const unsigned char *p = reinterpret_cast<const unsigned char *>(value->valuestring); *p; ++p)
        if (*p < 0x20 || *p == 0x7f) return false;
    return true;
}

void error(mg_connection *c, int status, const char *code) {
    mg_http_reply(c, status, "Content-Type: application/json\r\nCache-Control: no-store\r\n",
                  "{\"error\":\"%s\"}\n", code);
}
}  // namespace

bool component_map_handle_http(mg_connection *c, mg_http_message *hm) {
    const std::string uri(hm->uri.buf, hm->uri.len);
    const std::string prefix = "/api/component-map/";
    if (uri.rfind(prefix, 0) != 0) return false;
    if (mg_strcmp(hm->method, mg_str("GET")) != 0) {
        error(c, 405, "method_not_allowed");
        return true;
    }
    const std::string machine = uri.substr(prefix.size());
    if (!slug(machine)) { error(c, 404, "component_map_not_found"); return true; }
    const char *configured = std::getenv("KVM_COMPONENT_MAP_DIR");
    const std::string directory = configured && *configured ? configured : "/etc/kvm/component-maps";
    int root = open(directory.c_str(), O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
    if (root < 0) { error(c, 404, "component_map_not_found"); return true; }
    int fd = openat(root, (machine + ".json").c_str(), O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    close(root);
    if (fd < 0) { error(c, 404, "component_map_not_found"); return true; }
    struct stat st{};
    if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode) || st.st_size <= 0 || st.st_size > 16384) {
        close(fd); error(c, 422, "invalid_component_map"); return true;
    }
    std::string data;
    char buffer[4096];
    ssize_t count;
    while ((count = read(fd, buffer, sizeof(buffer))) > 0 && data.size() <= 16384)
        data.append(buffer, count);
    close(fd);
    if (count < 0 || data.size() > 16384) { error(c, 422, "invalid_component_map"); return true; }
    cJSON *map = cJSON_ParseWithLength(data.data(), data.size());
    const cJSON *id = cJSON_GetObjectItemCaseSensitive(map, "machine_id");
    const cJSON *frus = cJSON_GetObjectItemCaseSensitive(map, "frus");
    bool valid = cJSON_IsObject(map) && cJSON_IsString(id) && id->valuestring &&
                 machine == id->valuestring && text(map, "model", 128, true) &&
                 text(map, "reviewed_source", 512, true) && cJSON_IsArray(frus) &&
                 cJSON_GetArraySize(frus) <= 128;
    std::set<std::string> seen;
    std::set<std::string> seen_slots;
    std::set<std::string> seen_locators;
    const cJSON *fru = nullptr;
    if (valid) cJSON_ArrayForEach(fru, frus) {
        const cJSON *fru_id = cJSON_GetObjectItemCaseSensitive(fru, "id");
        valid = cJSON_IsObject(fru) && cJSON_IsString(fru_id) && fru_id->valuestring &&
                slug(fru_id->valuestring) && seen.insert(fru_id->valuestring).second &&
                text(fru, "label", 128, true) && text(fru, "slot_label", 64, false) &&
                text(fru, "source_locator", 128, false);
        const cJSON *slot = cJSON_GetObjectItemCaseSensitive(fru, "slot_label");
        const cJSON *locator = cJSON_GetObjectItemCaseSensitive(fru, "source_locator");
        const cJSON *region = cJSON_GetObjectItemCaseSensitive(fru, "region");
        if (valid && region) {
            valid = cJSON_IsObject(region);
            const char *keys[] = {"x", "y", "width", "height"};
            int values[4] = {};
            for (int i = 0; valid && i < 4; ++i) {
                const cJSON *value = cJSON_GetObjectItemCaseSensitive(region, keys[i]);
                valid = cJSON_IsNumber(value) && value->valuedouble == value->valueint &&
                        value->valueint >= 0 && value->valueint <= 1000;
                if (valid) values[i] = value->valueint;
            }
            if (valid) valid = values[2] > 0 && values[3] > 0 &&
                               values[0] + values[2] <= 1000 && values[1] + values[3] <= 1000;
        }
        if (valid && cJSON_IsString(slot) && slot->valuestring && *slot->valuestring)
            valid = seen_slots.insert(slot->valuestring).second;
        if (valid && cJSON_IsString(locator) && locator->valuestring && *locator->valuestring)
            valid = seen_locators.insert(locator->valuestring).second;
        if (!valid) break;
    }
    if (!valid) { cJSON_Delete(map); error(c, 422, "invalid_component_map"); return true; }
    char *printed = cJSON_PrintUnformatted(map);
    cJSON_Delete(map);
    if (!printed) { error(c, 503, "component_map_unavailable"); return true; }
    mg_http_reply(c, 200, "Content-Type: application/json\r\nCache-Control: no-store\r\n", "%s\n", printed);
    cJSON_free(printed);
    return true;
}
