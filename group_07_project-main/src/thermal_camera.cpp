#include "thermal_camera.hpp"
#include "audit.hpp"
#include "vendor/cJSON.h"

#include <cctype>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <string>

namespace {
// Bigger than any answer the sidecar gives (a 256x192 PNG is under 150 000 bytes), and under
// MG_MAX_RECV_SIZE, which bounds what mongoose will read from it.
constexpr size_t kMaxBody = 240000;

struct Relay {
    unsigned long browser_id;
    uint64_t started_ms;
    uint64_t timeout_ms;
    std::string method;
    std::string path;
    std::string user;
    bool snapshot = false;
    bool answered = false;
};

unsigned sidecar_port() {
    unsigned port = 8005;
    const char *configured = std::getenv("KVM_THERMAL_CAMERA_PORT");
    if (configured && *configured) {
        char *end = nullptr;
        unsigned long parsed = std::strtoul(configured, &end, 10);
        if (end && *end == 0 && parsed >= 1 && parsed <= 65535) port = static_cast<unsigned>(parsed);
    }
    return port;
}

mg_connection *browser_for(mg_mgr *mgr, unsigned long id) {
    for (mg_connection *item = mgr->conns; item; item = item->next)
        if (item->id == id && !item->is_closing) return item;
    return nullptr;
}

const char *reason(int status) {
    switch (status) {
        case 200: return "OK";
        case 400: return "Bad Request";
        case 404: return "Not Found";
        case 409: return "Conflict";
        case 429: return "Too Many Requests";
        case 500: return "Internal Server Error";
        case 503: return "Service Unavailable";
        default: return "Error";
    }
}

// The audit record for a snapshot: its id as the target, and the hottest reading and any
// regions over their thresholds as meta.
void audit_snapshot(const Relay *relay, int status, mg_str body) {
    std::string target = "thermal-camera";
    std::string meta = "{}";
    cJSON *root = status == 200 ? cJSON_ParseWithLength(body.buf, body.len) : nullptr;
    if (cJSON_IsObject(root)) {
        cJSON *id = cJSON_GetObjectItemCaseSensitive(root, "id");
        if (cJSON_IsString(id) && id->valuestring && std::strlen(id->valuestring) <= 40) target = id->valuestring;
        cJSON *out = cJSON_CreateObject();
        cJSON *max = cJSON_GetObjectItemCaseSensitive(root, "max_c");
        if (cJSON_IsNumber(max)) cJSON_AddNumberToObject(out, "max_c", max->valuedouble);
        cJSON *regions = cJSON_AddArrayToObject(out, "alerts");
        cJSON *alerts = cJSON_GetObjectItemCaseSensitive(root, "alerts");
        int count = 0;
        cJSON *alert = nullptr;
        cJSON_ArrayForEach(alert, alerts) {
            cJSON *region = cJSON_GetObjectItemCaseSensitive(alert, "region");
            if (cJSON_IsString(region) && region->valuestring && std::strlen(region->valuestring) <= 32 && count++ < 16)
                cJSON_AddItemToArray(regions, cJSON_CreateString(region->valuestring));
        }
        char *printed = cJSON_PrintUnformatted(out);
        if (printed) {
            meta = printed;
            cJSON_free(printed);
        }
        cJSON_Delete(out);
    }
    cJSON_Delete(root);
    const char *result = status == 200 ? "ok" : status == 409 || status == 429 ? "busy" : "error";
    audit_log(relay->user, "thermal_camera_snapshot", target, "thermal-camera", result, meta);
}

void answer(mg_connection *upstream, Relay *relay, int status, mg_str body, mg_str type) {
    if (relay->answered) return;
    relay->answered = true;
    if (relay->snapshot) audit_snapshot(relay, status, body);
    mg_connection *browser = browser_for(upstream->mgr, relay->browser_id);
    if (!browser) return;
    const bool png = mg_strcmp(type, mg_str("image/png")) == 0;
    const bool json = type.len >= 16 && std::strncmp(type.buf, "application/json", 16) == 0;
    if (status < 200 || status > 599 || body.len == 0 || body.len > kMaxBody || (!png && !json)) {
        mg_http_reply(browser, 503, "Content-Type: application/json\r\nCache-Control: no-store\r\n",
                      "{\"error\":\"thermal_camera_unavailable\"}\n");
        return;
    }
    mg_printf(browser, "HTTP/1.1 %d %s\r\nContent-Type: %s\r\nCache-Control: no-store\r\n"
                       "X-Content-Type-Options: nosniff\r\nContent-Length: %lu\r\n\r\n",
              status, reason(status), png ? "image/png" : "application/json", static_cast<unsigned long>(body.len));
    mg_send(browser, body.buf, body.len);
}

void unavailable(mg_connection *upstream, Relay *relay) {
    answer(upstream, relay, 0, mg_str(""), mg_str(""));
}

void upstream_handler(mg_connection *upstream, int event, void *event_data) {
    auto *relay = static_cast<Relay *>(upstream->fn_data);
    if (event == MG_EV_CONNECT) {
        if (relay->method == "POST") {
            mg_printf(upstream, "POST %s HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n"
                                "Content-Type: application/json\r\nContent-Length: 2\r\n\r\n{}",
                      relay->path.c_str());
        } else {
            mg_printf(upstream, "GET %s HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n", relay->path.c_str());
        }
    } else if (event == MG_EV_HTTP_MSG) {
        auto *message = static_cast<mg_http_message *>(event_data);
        mg_str *type = mg_http_get_header(message, "Content-Type");
        answer(upstream, relay, mg_http_status(message), message->body, type ? *type : mg_str(""));
        upstream->is_closing = 1;
    } else if (event == MG_EV_POLL) {
        if (mg_millis() - relay->started_ms > relay->timeout_ms) {
            unavailable(upstream, relay);
            upstream->is_closing = 1;
        }
    } else if (event == MG_EV_ERROR) {
        unavailable(upstream, relay);
        upstream->is_closing = 1;
    } else if (event == MG_EV_CLOSE) {
        unavailable(upstream, relay);
        delete relay;
    }
}

void reply_error(mg_connection *c, int status, const char *error) {
    mg_http_reply(c, status, "Content-Type: application/json\r\nCache-Control: no-store\r\n",
                  "{\"error\":\"%s\"}\n", error);
}

// A saved snapshot's file: <yyyymmdd>T<hhmmss>Z-<4 hex>.png or .json, as the sidecar names them.
bool snapshot_file(const std::string &name) {
    const size_t dot = name.rfind('.');
    if (dot == std::string::npos) return false;
    const std::string stem = name.substr(0, dot), suffix = name.substr(dot + 1);
    if (suffix != "png" && suffix != "json") return false;
    if (stem.size() != 21 || stem[8] != 'T' || stem[15] != 'Z' || stem[16] != '-') return false;
    for (size_t i = 0; i < stem.size(); ++i) {
        const unsigned char ch = static_cast<unsigned char>(stem[i]);
        if (i == 8 || i == 15 || i == 16) continue;
        if (i < 15 ? !std::isdigit(ch) : !(std::isdigit(ch) || (ch >= 'a' && ch <= 'f'))) return false;
    }
    return true;
}
}  // namespace

bool thermal_camera_enabled() {
    const char *configured = std::getenv("KVM_THERMAL_CAMERA_CONF");
    std::ifstream file(configured && *configured ? configured : "/etc/kvm/thermal-camera.conf");
    std::string line;
    bool enabled = false;
    for (int count = 0; count < 512 && std::getline(file, line); ++count) {
        size_t start = line.find_first_not_of(" \t");
        size_t end = line.find_last_not_of(" \t\r");
        if (start == std::string::npos) continue;
        line = line.substr(start, end - start + 1);
        if (line.rfind("ENABLED", 0) != 0) continue;
        std::string value = line.substr(7);
        size_t equals = value.find_first_not_of(" \t");
        if (equals == std::string::npos || value[equals] != '=') continue;
        value = value.substr(equals + 1);
        size_t first = value.find_first_not_of(" \t");
        enabled = first != std::string::npos && value.substr(first) == "1";  // the last ENABLED line wins
    }
    return enabled;
}

bool thermal_camera_handle_http(mg_connection *c, mg_http_message *hm, const std::string &user) {
    static const char prefix[] = "/api/thermal-camera/";
    const std::string uri(hm->uri.buf, hm->uri.len);
    if (uri.compare(0, sizeof(prefix) - 1, prefix) != 0) return false;
    const std::string rest = uri.substr(sizeof(prefix) - 2);  // keeps the leading "/"
    const bool get = mg_strcasecmp(hm->method, mg_str("GET")) == 0;
    const bool post = mg_strcasecmp(hm->method, mg_str("POST")) == 0;

    auto *relay = new Relay{c->id, mg_millis(), 3000, "GET", rest, user};
    if (rest == "/snapshot") {
        if (!post) {
            delete relay;
            reply_error(c, 405, "method_not_allowed");
            return true;
        }
        relay->method = "POST";
        relay->snapshot = true;
        relay->timeout_ms = 10000;   // it writes two files to the SD card
    } else if (rest == "/status" || rest == "/reading" || rest == "/frame.png" || rest == "/snapshots" ||
               (rest.rfind("/snapshots/", 0) == 0 && snapshot_file(rest.substr(11)))) {
        if (!get) {
            delete relay;
            reply_error(c, 405, "method_not_allowed");
            return true;
        }
        if (hm->query.len) {
            // The browser changes the frame URL on each refresh. Consume its
            // timestamp here so the sidecar still receives exactly /frame.png.
            const std::string query(hm->query.buf, hm->query.len);
            if (rest == "/reading" && query == "grid=1") {
                relay->path += "?grid=1";
            } else if (rest != "/frame.png" || query.size() < 3 || query.size() > 18 ||
                       query.compare(0, 2, "t=") != 0 || query.find_first_not_of("0123456789", 2) != std::string::npos) {
                delete relay;
                reply_error(c, 400, "invalid_query");
                return true;
            }
        }
    } else {
        delete relay;
        reply_error(c, 404, "not_found");
        return true;
    }
    char url[64];
    std::snprintf(url, sizeof(url), "http://127.0.0.1:%u", sidecar_port());
    if (!mg_http_connect(c->mgr, url, upstream_handler, relay)) {
        if (relay->snapshot) audit_log(user, "thermal_camera_snapshot", "thermal-camera", "thermal-camera", "error");
        delete relay;
        reply_error(c, 503, "thermal_camera_unavailable");
    }
    return true;
}
