#include "bmc_proxy.hpp"
#include "audit.hpp"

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
    bool relay = false;       // fan settings: pass the sidecar's status and body through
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

// Fan settings: audit the outcome and pass the sidecar's answer through.
void relay_result(mg_connection *upstream, Request *request, int status, mg_str body) {
    if (request->answered) return;
    request->answered = true;
    const bool ok = status == 200;
    audit_log(request->audit_user, "fan_control", request->audit_action, "bmc",
              ok ? "ok" : status == 403 ? "denied" : "error");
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
            mg_printf(upstream, "GET %s HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n", request->path.c_str());
        } else {
            mg_printf(upstream, "POST %s HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n"
                                "Content-Type: application/json\r\nContent-Length: %lu\r\n\r\n%s",
                      request->path.c_str(), static_cast<unsigned long>(request->body.size()), request->body.c_str());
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

void bmc_proxy_fans(mg_connection *c, const std::string &body, const std::string &summary,
                    const std::string &user) {
    char url[64];
    std::snprintf(url, sizeof(url), "http://127.0.0.1:%u", sidecar_port());
    auto *request = new Request{c->id, mg_millis(), false, "/fans"};
    request->body = body;
    request->relay = true;
    request->audit_user = user;
    request->audit_action = summary;
    request->timeout_ms = 15000;  // engaging can wait on several IPMI round trips
    if (!mg_http_connect(c->mgr, url, upstream_handler, request)) {
        delete request;
        audit_log(user, "fan_control", summary, "bmc", "error");
        mg_http_reply(c, 503, "Content-Type: application/json\r\n", "{\"error\":\"bmc_unavailable\"}\n");
    }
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
