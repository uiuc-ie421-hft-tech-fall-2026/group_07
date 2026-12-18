#include "bmc_proxy.hpp"
#include "audit.hpp"
#include "vendor/cJSON.h"

#include <cctype>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>

namespace {
struct Request {
    unsigned long browser_id;
    uint64_t started_ms;
    bool answered = false;
    std::string path;
    std::string body;         // non-empty for the power action and fan settings POSTs
    std::string audit_user;
    std::string audit_action;
    uint64_t timeout_ms = 1500;
    bool relay = false;       // fan settings, thermal policy, dump: pass the sidecar's status and body through
    std::string audit_kind = "fan_control";  // the audit action for a relayed request
    std::string cookie;  // forwarded only to the hub's own console-authenticated API
};

mg_connection *browser_for(mg_mgr *mgr, unsigned long id);

unsigned sidecar_port() {
    unsigned port = 8002;
    const char *lab = std::getenv("KVM_AUTH_DISABLED");
    const char *override = std::getenv("KVM_BMC_TEST_PORT");
    if (lab && std::strcmp(lab, "1") == 0 && override && *override) {
        char *end = nullptr;
        unsigned long parsed = std::strtoul(override, &end, 10);
        if (end && *end == 0 && parsed >= 1 && parsed <= 65535) port = static_cast<unsigned>(parsed);
    }
    return port;
}

unsigned hub_port() {
    unsigned port = 8003;
    const char *lab = std::getenv("KVM_AUTH_DISABLED");
    const char *override = std::getenv("KVM_HUB_TEST_PORT");
    if (lab && std::strcmp(lab, "1") == 0 && override && *override) {
        char *end = nullptr;
        unsigned long parsed = std::strtoul(override, &end, 10);
        if (end && *end == 0 && parsed >= 1 && parsed <= 65535) port = static_cast<unsigned>(parsed);
    }
    return port;
}

void power_result(mg_connection *upstream, Request *request, int status) {
    if (request->answered) return;
    request->answered = true;
    const bool ok = status == 200;
    audit_log(request->audit_user, "power", request->audit_action, "bmc", ok ? "ok" : "error");
    mg_connection *browser = browser_for(upstream->mgr, request->browser_id);
    if (!browser) return;
    if (ok) {
        mg_http_reply(browser, 200, "Content-Type: application/json\r\n",
                      "{\"status\":\"ok\",\"action\":\"%s\",\"via\":\"bmc\"}\n", request->audit_action.c_str());
    } else if (status == 403) {
        mg_http_reply(browser, 503, "Content-Type: application/json\r\n",
                      "{\"error\":\"bmc_power_disabled\",\"message\":\"BMC power actions are not enabled\"}\n");
    } else {
        mg_http_reply(browser, 502, "Content-Type: application/json\r\n",
                      "{\"error\":\"bmc_power_failed\",\"message\":\"the BMC did not accept the power action\"}\n");
    }
}

// Fan settings, thermal policy and dumps: audit the outcome and pass the sidecar's answer through.
void relay_result(mg_connection *upstream, Request *request, int status, mg_str body) {
    if (request->answered) return;
    request->answered = true;
    const bool ok = status == 200;
    if (!request->audit_kind.empty())
        audit_log(request->audit_user, request->audit_kind, request->audit_action, "bmc",
                  ok ? "ok" : status == 403 ? "denied" : status == 409 || status == 429 ? "busy" : "error");
    mg_connection *browser = browser_for(upstream->mgr, request->browser_id);
    if (!browser) return;
    if (status == 0 || body.len == 0 || body.len > 200000) {
        mg_http_reply(browser, 503, "Content-Type: application/json\r\nCache-Control: no-store\r\n",
                      "{\"error\":\"bmc_unavailable\"}\n");
        return;
    }
    mg_http_reply(browser, status, "Content-Type: application/json\r\nCache-Control: no-store\r\n",
                  "%.*s", static_cast<int>(body.len), body.buf);
}

mg_connection *browser_for(mg_mgr *mgr, unsigned long id) {
    for (mg_connection *item = mgr->conns; item; item = item->next)
        if (item->id == id && !item->is_closing) return item;
    return nullptr;
}

void unavailable(mg_connection *upstream, Request *request) {
    if (request->relay) { relay_result(upstream, request, 0, mg_str("")); return; }
    if (!request->body.empty()) { power_result(upstream, request, 0); return; }
    if (request->answered) return;
    request->answered = true;
    if (mg_connection *browser = browser_for(upstream->mgr, request->browser_id)) {
        mg_http_reply(browser, 503, "Content-Type: application/json\r\nCache-Control: no-store\r\n",
                      "{\"error\":\"bmc_unavailable\"}\n");
    }
}

void upstream_handler(mg_connection *upstream, int event, void *event_data) {
    auto *request = static_cast<Request *>(upstream->fn_data);
    if (event == MG_EV_CONNECT) {
        if (request->body.empty()) {
            mg_printf(upstream, "GET %s HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n%s\r\n",
                      request->path.c_str(), request->cookie.c_str());
        } else {
            mg_printf(upstream, "POST %s HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n"
                                "%sContent-Type: application/json\r\nContent-Length: %lu\r\n\r\n%s",
                      request->path.c_str(), request->cookie.c_str(),
                      static_cast<unsigned long>(request->body.size()), request->body.c_str());
        }
    } else if (event == MG_EV_HTTP_MSG) {
        auto *message = static_cast<mg_http_message *>(event_data);
        if (request->relay) {
            relay_result(upstream, request, mg_http_status(message), message->body);
        } else if (!request->body.empty()) {
            power_result(upstream, request, mg_http_status(message));
        } else if (mg_http_status(message) != 200 || message->body.len > 200000) {
            unavailable(upstream, request);
        } else if (!request->answered) {
            request->answered = true;
            if (mg_connection *browser = browser_for(upstream->mgr, request->browser_id)) {
                mg_http_reply(browser, 200, "Content-Type: application/json\r\nCache-Control: no-store\r\n",
                              "%.*s", static_cast<int>(message->body.len), message->body.buf);
            }
        }
        upstream->is_closing = 1;
    } else if (event == MG_EV_POLL) {
        if (mg_millis() - request->started_ms > request->timeout_ms) {
            unavailable(upstream, request);
            upstream->is_closing = 1;
        }
    } else if (event == MG_EV_ERROR) {
        unavailable(upstream, request);
        upstream->is_closing = 1;
    } else if (event == MG_EV_CLOSE) {
        unavailable(upstream, request);
        delete request;
    }
}
}  // namespace

bool bmc_proxy_handle_http(mg_connection *c, mg_http_message *hm) {
    std::string uri(hm->uri.buf, hm->uri.len);
    const char *path = nullptr;
    if (uri == "/api/bmc/health") path = "/health";
    else if (uri == "/api/bmc/sensors") path = "/sensors";
    else if (uri == "/api/bmc/events") path = "/events";
    else if (uri == "/api/bmc/history") path = "/history";
    else if (uri == "/api/bmc/fans") path = "/fans";
    else if (uri == "/api/bmc/thermal-policy") path = "/thermal-policy";
    else return false;
    if (mg_strcmp(hm->method, mg_str("GET")) != 0) {
        mg_http_reply(c, 405, "Content-Type: application/json\r\n", "{\"error\":\"method_not_allowed\"}\n");
        return true;
    }
    std::string upstream_path = path;
    if (hm->query.len) {
        char since[64] = {};
        int length = uri == "/api/bmc/events" ? mg_http_get_var(&hm->query, "since", since, sizeof(since)) : -1;
        bool valid = length == 20 && since[4] == '-' && since[7] == '-' && since[10] == 'T' &&
                     since[13] == ':' && since[16] == ':' && since[19] == 'Z';
        for (int i = 0; valid && i < 20; ++i) {
            if (i == 4 || i == 7 || i == 10 || i == 13 || i == 16 || i == 19) continue;
            if (!std::isdigit(static_cast<unsigned char>(since[i]))) valid = false;
        }
        if (!valid) {
            mg_http_reply(c, 400, "Content-Type: application/json\r\n", "{\"error\":\"invalid_since\"}\n");
            return true;
        }
        upstream_path += "?since=";
        upstream_path += since;
    }
    char url[64];
    std::snprintf(url, sizeof(url), "http://127.0.0.1:%u", sidecar_port());
    auto *request = new Request{c->id, mg_millis(), false, upstream_path};
    mg_connection *upstream = mg_http_connect(c->mgr, url, upstream_handler, request);
    if (!upstream) {
        delete request;
        mg_http_reply(c, 503, "Content-Type: application/json\r\n", "{\"error\":\"bmc_unavailable\"}\n");
        return true;
    }
    return true;
}

bool bmc_proxy_handle_vmedia(mg_connection *c, mg_http_message *hm) {
    if (!mg_match(hm->uri, mg_str("/api/bmc/virtual-media"), NULL)) return false;
    const bool read = mg_strcasecmp(hm->method, mg_str("GET")) == 0;
    const bool change = mg_strcasecmp(hm->method, mg_str("POST")) == 0;
    if (!read && !change) {
        mg_http_reply(c, 405, "Content-Type: application/json\r\n", "{\"error\":\"method_not_allowed\"}\n");
        return true;
    }
    std::string server;
    if (read) {
        char value[65] = {};
        if (mg_http_get_var(&hm->query, "server", value, sizeof(value)) > 0) server = value;
    } else {
        if (hm->body.len == 0 || hm->body.len > 2048) {
            mg_http_reply(c, 400, "Content-Type: application/json\r\n", "{\"error\":\"invalid_body\"}\n");
            return true;
        }
        char *value = mg_json_get_str(hm->body, "$.server");
        if (value) { server = value; mg_free(value); }
    }
    bool valid = !server.empty() && server.size() <= 64;
    for (unsigned char ch : server)
        if (!std::isalnum(ch) && ch != '_' && ch != '-' && ch != '.') valid = false;
    if (!valid) {
        mg_http_reply(c, 400, "Content-Type: application/json\r\n", "{\"error\":\"invalid_server\"}\n");
        return true;
    }
    mg_str *header = mg_http_get_header(hm, "Cookie");
    std::string cookie = header ? std::string(header->buf, header->len) : "";
    if (cookie.size() > 4096 || cookie.find_first_of("\r\n") != std::string::npos) {
        mg_http_reply(c, 400, "Content-Type: application/json\r\n", "{\"error\":\"invalid_cookie\"}\n");
        return true;
    }
    auto *request = new Request{c->id, mg_millis(), false, "/hub/api/vmedia/" + server};
    request->body = change ? std::string(hm->body.buf, hm->body.len) : "";
    request->cookie = cookie.empty() ? "" : "Cookie: " + cookie + "\r\n";
    request->relay = true;
    request->audit_kind.clear();  // Hub.call records and forwards the action audit.
    char *action = change ? mg_json_get_str(hm->body, "$.action") : nullptr;
    const bool boot = action && std::strcmp(action, "boot") == 0;
    if (action) mg_free(action);
    // A boot waits for the mount, boot override, power command and any rollback in one hub call.
    request->timeout_ms = boot ? 150000 : 45000;
    char url[64];
    std::snprintf(url, sizeof(url), "http://127.0.0.1:%u", hub_port());
    if (!mg_http_connect(c->mgr, url, upstream_handler, request)) {
        delete request;
        mg_http_reply(c, 503, "Content-Type: application/json\r\n", "{\"error\":\"hub_unavailable\"}\n");
    }
    return true;
}

namespace {
// POST `body` to the sidecar's `path` and relay its status and answer, audited as
// `kind` with `summary` as the target.
void relay_post(mg_connection *c, const char *path, const std::string &body, const char *kind,
                const std::string &summary, const std::string &user, uint64_t timeout_ms) {
    char url[64];
    std::snprintf(url, sizeof(url), "http://127.0.0.1:%u", sidecar_port());
    auto *request = new Request{c->id, mg_millis(), false, path};
    request->body = body;
    request->relay = true;
    request->audit_kind = kind;
    request->audit_user = user;
    request->audit_action = summary;
    request->timeout_ms = timeout_ms;
    if (!mg_http_connect(c->mgr, url, upstream_handler, request)) {
        delete request;
        audit_log(user, kind, summary, "bmc", "error");
        mg_http_reply(c, 503, "Content-Type: application/json\r\n", "{\"error\":\"bmc_unavailable\"}\n");
    }
}

void reply_error(mg_connection *c, int status, const char *error, const char *message) {
    mg_http_reply(c, status, "Content-Type: application/json\r\n",
                  "{\"error\":\"%s\",\"message\":\"%s\"}\n", error, message);
}

// The fan controller's sensor classes (services/kvm-bmc/fans.py SENSOR_CLASSES).
bool sensor_class(const std::string &name) {
    static const char *const names[] = {"cpu", "vrm", "dimm", "pch", "disk", "pcie", "peripheral", "system"};
    for (const char *known : names)
        if (name == known) return true;
    return false;
}

// Check a thermal-policy body and build the canonical one for the sidecar, with
// `admin` added; the sidecar holds the default targets, so it decides which
// target changes loosen cooling. False with `problem` set if the body is invalid.
bool thermal_policy_body(const mg_str &raw, bool admin, std::string *body, std::string *summary,
                         std::string *mode, std::string *problem) {
    cJSON *root = raw.len <= 2048 ? cJSON_ParseWithLength(raw.buf, raw.len) : nullptr;
    struct Cleanup {
        cJSON *item;
        ~Cleanup() { cJSON_Delete(item); }
    } cleanup{root};
    if (!cJSON_IsObject(root) || !root->child) {
        *problem = "mode, profile or targets required";
        return false;
    }
    cJSON *out = cJSON_CreateObject();
    Cleanup out_cleanup{out};
    for (cJSON *item = root->child; item; item = item->next) {
        const std::string key = item->string ? item->string : "";
        if (key == "mode" || key == "profile") {
            const std::string value = cJSON_IsString(item) && item->valuestring ? item->valuestring : "";
            const bool ok = key == "mode" ? value == "bmc" || value == "advise" || value == "auto"
                                          : value == "quiet" || value == "balanced" || value == "cool";
            if (!ok) {
                *problem = key == "mode" ? "mode must be bmc, advise or auto" : "profile must be quiet, balanced or cool";
                return false;
            }
            if (key == "mode") *mode = value;
            cJSON_AddStringToObject(out, key.c_str(), value.c_str());
            *summary += (summary->empty() ? "" : " ") + key + "=" + value;
        } else if (key == "targets") {
            if (cJSON_IsNull(item)) {
                cJSON_AddNullToObject(out, "targets");
                *summary += std::string(summary->empty() ? "" : " ") + "targets=default";
                continue;
            }
            if (!cJSON_IsObject(item)) {
                *problem = "targets must be an object of sensor class to degrees C, or null";
                return false;
            }
            cJSON *targets = cJSON_AddObjectToObject(out, "targets");
            std::string listed;
            for (cJSON *target = item->child; target; target = target->next) {
                const std::string name = target->string ? target->string : "";
                const bool whole = cJSON_IsNumber(target) && target->valuedouble >= 0 &&
                                   target->valuedouble <= 150 &&
                                   target->valuedouble == static_cast<double>(static_cast<int>(target->valuedouble));
                if (!sensor_class(name) || (!whole && !cJSON_IsNull(target)) ||
                    cJSON_GetObjectItemCaseSensitive(targets, name.c_str())) {
                    *problem = "targets must map sensor classes to whole degrees C, or null for the default";
                    return false;
                }
                if (cJSON_IsNull(target)) {
                    cJSON_AddNullToObject(targets, name.c_str());
                    listed += (listed.empty() ? "" : ",") + name + ":default";
                } else {
                    const int degrees = static_cast<int>(target->valuedouble);
                    cJSON_AddNumberToObject(targets, name.c_str(), degrees);
                    listed += (listed.empty() ? "" : ",") + name + ":" + std::to_string(degrees);
                }
            }
            *summary += std::string(summary->empty() ? "" : " ") + "targets=" + (listed.empty() ? "unchanged" : listed);
        } else {
            *problem = "only mode, profile and targets may be set";
            return false;
        }
    }
    cJSON_AddBoolToObject(out, "admin", admin);
    char *printed = cJSON_PrintUnformatted(out);
    *body = printed ? printed : "";
    if (printed) cJSON_free(printed);
    return !body->empty();
}
}  // namespace

bool bmc_proxy_handle_post(mg_connection *c, mg_http_message *hm, const std::string &user, bool admin) {
    const bool dump = mg_match(hm->uri, mg_str("/api/bmc/dump"), NULL);
    const bool policy = mg_match(hm->uri, mg_str("/api/bmc/thermal-policy"), NULL);
    const bool post = mg_strcasecmp(hm->method, mg_str("POST")) == 0;
    if (dump && !post) {
        mg_http_reply(c, 405, "Content-Type: application/json\r\n", "{\"error\":\"method_not_allowed\"}\n");
        return true;
    }
    if (!post || (!dump && !policy)) return false;  // GET thermal-policy goes through the read proxy
    if (dump) {
        // Read-only, but it queries the BMC afresh (sensor thresholds, the whole SEL,
        // FRU), which takes a while on old BMCs; the sidecar bounds the time and size.
        relay_post(c, "/dump", "{}", "bmc_dump", "bmc", user, 120000);
        return true;
    }
    const char *verified = std::getenv("KVM_BMC_VERIFIED");
    if (!verified || std::strcmp(verified, "1") != 0) {
        reply_error(c, 503, "bmc_unavailable", "BMC not enabled");
        return true;
    }
    std::string body, summary, mode, problem;
    if (!thermal_policy_body(hm->body, admin, &body, &summary, &mode, &problem)) {
        reply_error(c, 400, "invalid_thermal_policy", problem.c_str());
        return true;
    }
    // As with /api/bmc/fans: only an admin may hand the hub the fans.
    if (mode == "auto" && !admin) {
        audit_log(user, "thermal_policy", summary, "bmc", "denied");
        reply_error(c, 403, "forbidden", "admin role required");
        return true;
    }
    relay_post(c, "/thermal-policy", body, "thermal_policy", summary, user, 15000);
    return true;
}

void bmc_proxy_fans(mg_connection *c, const std::string &body, const std::string &summary,
                    const std::string &user) {
    // Engaging can wait on several IPMI round trips.
    relay_post(c, "/fans", body, "fan_control", summary, user, 15000);
}

void bmc_proxy_power(mg_connection *c, const std::string &action, const std::string &user) {
    char url[64];
    std::snprintf(url, sizeof(url), "http://127.0.0.1:%u", sidecar_port());
    auto *request = new Request{c->id, mg_millis(), false, "/power"};
    request->body = "{\"action\":\"" + action + "\"}";
    request->audit_user = user;
    request->audit_action = action;
    request->timeout_ms = 20000;  // the sidecar makes several BMC round trips
    if (!mg_http_connect(c->mgr, url, upstream_handler, request)) {
        delete request;
        audit_log(user, "power", action, "bmc", "error");
        mg_http_reply(c, 502, "Content-Type: application/json\r\n",
                      "{\"error\":\"bmc_power_failed\",\"message\":\"the BMC sidecar is not reachable\"}\n");
    }
}
