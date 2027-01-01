#include "iscsi.hpp"

#include "audit.hpp"
#include "deferred.hpp"
#include "netboot.hpp"
#include "vendor/cJSON.h"

#include <cctype>
#include <cerrno>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <memory>
#include <string>
#include <sys/wait.h>
#include <unistd.h>
#include <vector>

namespace {

constexpr const char *kLunsPath = "/api/iscsi/luns";
constexpr size_t kMaxHelperOutput = 256 * 1024;

// Test servers (KVM_AUTH_DISABLED=1) may point at a stand-in helper and tgtadm.
std::string lab_override(const char *key, const char *fallback) {
    const char *value = std::getenv(key);
    const char *lab = std::getenv("KVM_AUTH_DISABLED");
    return value && *value && lab && std::strcmp(lab, "1") == 0 ? value : fallback;
}

std::string helper_path() { return lab_override("KVM_ISCSI_HELPER", "/opt/pikvm/scripts/iscsi_luns.py"); }
std::string tgtadm_path() { return lab_override("KVM_ISCSI_TGTADM", "/usr/sbin/tgtadm"); }

bool env_true(const char *key) {
    const char *value = std::getenv(key);
    if (!value) return false;
    std::string v(value);
    for (char &ch : v) ch = static_cast<char>(std::tolower(static_cast<unsigned char>(ch)));
    return v == "1" || v == "true" || v == "yes" || v == "on";
}

// Why LUNs cannot be managed, or "" when they can.
std::string not_configured_reason() {
    if (!env_true("ISCSI_ENABLE")) return "ISCSI_ENABLE is not 1 in /etc/pikvm/netboot.conf";
    const char *initiators = std::getenv("ISCSI_ALLOWED_INITIATORS");
    bool listed = false;
    for (const char *p = initiators ? initiators : ""; *p; ++p) {
        if (!std::isspace(static_cast<unsigned char>(*p)) && *p != '"' && *p != '\'' && *p != ',') listed = true;
    }
    if (!listed) return "ISCSI_ALLOWED_INITIATORS lists no target address";
    if (access(tgtadm_path().c_str(), X_OK) != 0) return "tgtadm is not installed (apt install tgt)";
    if (access(helper_path().c_str(), X_OK) != 0) return "The iSCSI helper scripts/iscsi_luns.py is not installed";
    return "";
}

bool valid_lun_name(const std::string &name) {
    if (name.empty() || name.size() > 32 || name.front() == '-' || name.back() == '-') return false;
    for (unsigned char ch : name) if (!(std::islower(ch) || std::isdigit(ch) || ch == '-')) return false;
    return true;
}

struct HelperResult {
    int exit_code = -1;
    std::string output;
};

// Runs the helper with args and collects its stdout (one JSON object). Its stderr goes to
// kvm-web's log. Call from a worker thread only.
HelperResult run_helper(const std::vector<std::string> &args) {
    HelperResult result;
    const std::string script = helper_path();
    // Everything the child needs is built before fork: only exec-safe calls follow it.
    std::vector<std::string> owned{script};
    owned.insert(owned.end(), args.begin(), args.end());
    std::vector<char *> argv;
    for (auto &arg : owned) argv.push_back(&arg[0]);
    argv.push_back(nullptr);
    long close_limit = sysconf(_SC_OPEN_MAX);
    if (close_limit < 0 || close_limit > 65536) close_limit = 65536;

    int pipefd[2];
    if (pipe2(pipefd, O_CLOEXEC) != 0) return result;
    pid_t pid = fork();
    if (pid == 0) {
        if (dup2(pipefd[1], STDOUT_FILENO) < 0) _exit(126);
        int nullfd = open("/dev/null", O_RDONLY);
        if (nullfd >= 0) dup2(nullfd, STDIN_FILENO);
        for (int fd = 3; fd < close_limit; ++fd) close(fd);
        execv(script.c_str(), argv.data());
        _exit(127);
    }
    close(pipefd[1]);
    if (pid < 0) { close(pipefd[0]); return result; }
    char buffer[8192];
    while (true) {
        ssize_t n = read(pipefd[0], buffer, sizeof(buffer));
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) break;
        if (result.output.size() < kMaxHelperOutput) result.output.append(buffer, static_cast<size_t>(n));
    }
    close(pipefd[0]);
    int status = 0;
    pid_t waited;
    do { waited = waitpid(pid, &status, 0); } while (waited < 0 && errno == EINTR);
    if (waited == pid && WIFEXITED(status)) result.exit_code = WEXITSTATUS(status);
    return result;
}

void reply(struct mg_connection *c, int status, cJSON *body) {
    char *text = cJSON_PrintUnformatted(body);
    mg_http_reply(c, status, "Content-Type: application/json; charset=utf-8\r\nCache-Control: no-store\r\n",
                  "%s\n", text ? text : "{}");
    if (text) std::free(text);
    cJSON_Delete(body);
}

void reply_error(struct mg_connection *c, int status, const char *code, const std::string &message) {
    cJSON *body = cJSON_CreateObject();
    cJSON_AddStringToObject(body, "error", code);
    cJSON_AddStringToObject(body, "message", message.c_str());
    reply(c, status, body);
}

// The helper's exit status as an HTTP status and error code (scripts/iscsi_luns.py EXIT_*).
int http_status(int exit_code, const char **code) {
    switch (exit_code) {
    case 2: *code = "invalid_request"; return 400;
    case 3: *code = "conflict"; return 409;
    case 4: *code = "not_found"; return 404;
    case 5: *code = "iscsi_unavailable"; return 503;
    case 6: *code = "insufficient_storage"; return 507;
    default: *code = "iscsi_failed"; return 500;
    }
}

// The helper's JSON object, or null. A failure's message is its "error" field.
cJSON *parse_output(const HelperResult &result, std::string *message) {
    cJSON *parsed = cJSON_ParseWithLength(result.output.data(), result.output.size());
    if (!cJSON_IsObject(parsed)) {
        cJSON_Delete(parsed);
        *message = result.exit_code == 127 ? "The iSCSI helper could not be started" : "The iSCSI helper gave no answer";
        return nullptr;
    }
    const cJSON *error = cJSON_GetObjectItemCaseSensitive(parsed, "error");
    if (cJSON_IsString(error)) *message = error->valuestring;
    return parsed;
}

void reply_busy(struct mg_connection *c) {
    reply_error(c, 503, "busy", "The hub is busy with other slow requests; try again shortly");
}

// Runs the helper off the event loop; done(conn, result) runs on the loop afterwards.
void run_deferred(struct mg_connection *c, std::vector<std::string> args,
                  std::function<void(struct mg_connection *, const HelperResult &)> done) {
    auto result = std::make_shared<HelperResult>();
    DeferredStart started = deferred_background(
        c, [result, args] { *result = run_helper(args); },
        [result, done](struct mg_connection *conn) { done(conn, *result); });
    if (started != DeferredStart::Started) reply_busy(c);
}

bool route_list(struct mg_connection *c) {
    std::string reason = not_configured_reason();
    if (!reason.empty()) {
        cJSON *body = cJSON_CreateObject();
        cJSON_AddBoolToObject(body, "configured", false);
        cJSON_AddStringToObject(body, "reason", reason.c_str());
        cJSON_AddItemToObject(body, "luns", cJSON_CreateArray());
        reply(c, 200, body);
        return true;
    }
    run_deferred(c, {"list"}, [](struct mg_connection *conn, const HelperResult &result) {
        if (!conn) return;
        std::string message;
        cJSON *body = parse_output(result, &message);
        if (!body || result.exit_code != 0) {
            cJSON_Delete(body);
            const char *code = nullptr;
            int status = http_status(result.exit_code, &code);
            reply_error(conn, status, code, message);
            return;
        }
        const cJSON *problem = cJSON_GetObjectItemCaseSensitive(body, "problem");
        const bool usable = !cJSON_IsString(problem) || !problem->valuestring || !problem->valuestring[0];
        cJSON_AddBoolToObject(body, "configured", usable);
        if (!usable) cJSON_AddStringToObject(body, "reason", problem->valuestring);
        reply(conn, 200, body);
    });
    return true;
}

bool route_create(struct mg_connection *c, struct mg_http_message *hm, const std::string &user) {
    if (hm->body.len == 0 || hm->body.len > 4096) {
        reply_error(c, 400, "invalid_request", "A small JSON body with name and sizeMiB is required");
        return true;
    }
    cJSON *body = cJSON_ParseWithLength(hm->body.buf, hm->body.len);
    const cJSON *name_item = cJSON_GetObjectItemCaseSensitive(body, "name");
    const cJSON *size_item = cJSON_GetObjectItemCaseSensitive(body, "sizeMiB");
    const cJSON *boot_item = cJSON_GetObjectItemCaseSensitive(body, "bootEntry");
    const cJSON *boot_name_item = cJSON_GetObjectItemCaseSensitive(body, "bootName");
    const bool shape = cJSON_IsObject(body) && cJSON_IsString(name_item) && cJSON_IsNumber(size_item) &&
                       (!boot_item || cJSON_IsBool(boot_item)) && (!boot_name_item || cJSON_IsString(boot_name_item));
    const std::string name = shape ? name_item->valuestring : "";
    const double size = shape ? size_item->valuedouble : 0;
    const bool boot_entry = shape && cJSON_IsTrue(boot_item);
    std::string boot_name = shape && boot_name_item ? boot_name_item->valuestring : "";
    cJSON_Delete(body);
    if (!shape || !valid_lun_name(name)) {
        reply_error(c, 400, "invalid_request",
                    "name must be 1 to 32 lowercase letters, digits or inner hyphens, and sizeMiB a number");
        return true;
    }
    if (!(size >= 1 && size <= 1e9) || std::floor(size) != size) {
        reply_error(c, 400, "invalid_request", "sizeMiB must be a whole number of MiB");
        return true;
    }
    if (boot_name.empty()) boot_name = name;
    if (boot_entry) {
        std::string error;
        int refused = netboot_check_iscsi_entry(boot_name, &error);
        if (refused) { reply_error(c, refused, refused == 503 ? "catalog_unavailable" : "invalid_request", error); return true; }
    }
    const std::string size_text = std::to_string(static_cast<long long>(size));
    run_deferred(c, {"create", "--", name, size_text},
                 [name, boot_entry, boot_name, user](struct mg_connection *conn, const HelperResult &result) {
        std::string message;
        cJSON *lun = parse_output(result, &message);
        if (!lun || result.exit_code != 0) {
            cJSON_Delete(lun);
            audit_log(user, "iscsi_lun_create", name, "api", "error");
            const char *code = nullptr;
            int status = http_status(result.exit_code, &code);
            if (conn) reply_error(conn, status, code, message);
            return;
        }
        audit_log(user, "iscsi_lun_create", name, "api", "ok");
        cJSON *response = cJSON_CreateObject();
        if (boot_entry) {
            // The LUN exists now even if its boot entry cannot be added; say which part failed.
            const cJSON *target = cJSON_GetObjectItemCaseSensitive(lun, "target");
            std::string error;
            cJSON *image = cJSON_IsString(target) ? netboot_add_iscsi_entry(boot_name, target->valuestring, &error) : nullptr;
            if (image) cJSON_AddItemToObject(response, "image", image);
            else cJSON_AddStringToObject(response, "bootEntryError", error.empty() ? "The helper gave no iSCSI URI" : error.c_str());
        }
        cJSON_AddItemToObject(response, "lun", lun);
        if (conn) reply(conn, 201, response);
        else cJSON_Delete(response);
    });
    return true;
}

bool route_delete(struct mg_connection *c, struct mg_http_message *hm, const std::string &name,
                  const AuthUser &session, const std::string &user) {
    if (!valid_lun_name(name)) { reply_error(c, 404, "not_found", "No LUN by that name"); return true; }
    char *token = hm->body.len <= 4096 ? mg_json_get_str(hm->body, "$.confirm_token") : nullptr;
    std::string confirm = token ? token : "";
    if (token) {
        std::memset(token, 0, std::strlen(token));
        mg_free(token);
    }
    // The token is used up only by a delete that starts, so it can be sent again after "busy".
    const bool busy = deferred_background_full();
    if (!(busy ? auth_confirm_token_valid : auth_consume_confirm_token)(confirm, session.user, "iscsi_lun_delete")) {
        audit_log(user, "iscsi_lun_delete", name, "api", "denied_token");
        reply_error(c, 403, "confirm_required", "valid confirm_token required");
        return true;
    }
    if (busy) { reply_busy(c); return true; }
    run_deferred(c, {"delete", "--", name}, [name, user](struct mg_connection *conn, const HelperResult &result) {
        std::string message;
        cJSON *deleted = parse_output(result, &message);
        if (!deleted || result.exit_code != 0) {
            cJSON_Delete(deleted);
            audit_log(user, "iscsi_lun_delete", name, "api", result.exit_code == 3 ? "denied_in_use" : "error");
            const char *code = nullptr;
            int status = http_status(result.exit_code, &code);
            if (conn) reply_error(conn, status, code, message);
            return;
        }
        audit_log(user, "iscsi_lun_delete", name, "api", "ok");
        // Boot entries that sanboot this LUN would now fail, so they go with it.
        const cJSON *iqn = cJSON_GetObjectItemCaseSensitive(deleted, "iqn");
        std::vector<std::string> removed;
        std::string error;
        cJSON *ids = cJSON_CreateArray();
        if (cJSON_IsString(iqn) && netboot_remove_iscsi_entries(iqn->valuestring, &removed, &error)) {
            for (const auto &id : removed) cJSON_AddItemToArray(ids, cJSON_CreateString(id.c_str()));
        } else if (!error.empty()) {
            cJSON_AddStringToObject(deleted, "bootEntryError", error.c_str());
        }
        cJSON_AddItemToObject(deleted, "removedImages", ids);
        if (conn) reply(conn, 200, deleted);
        else cJSON_Delete(deleted);
    });
    return true;
}

}  // namespace

bool iscsi_configured() { return not_configured_reason().empty(); }

void iscsi_rescue_status(struct mg_connection *c,
                         std::function<void(struct mg_connection *, const cJSON *)> done) {
    run_deferred(c, {"list", "--rescue"}, [done](struct mg_connection *conn, const HelperResult &result) {
        if (!conn) return;
        std::string message;
        cJSON *listing = result.exit_code == 0 ? parse_output(result, &message) : nullptr;
        done(conn, listing);
        cJSON_Delete(listing);
    });
}

bool iscsi_handle_http(struct mg_connection *c, struct mg_http_message *hm, bool have_session,
                       const AuthUser &session, const std::string &audit_user) {
    const std::string uri(hm->uri.buf ? hm->uri.buf : "", hm->uri.len);
    const std::string prefix = std::string(kLunsPath) + "/";
    const bool collection = uri == kLunsPath;
    const bool item = uri.size() > prefix.size() && uri.compare(0, prefix.size(), prefix) == 0;
    if (!collection && !item) return false;
    const bool get = mg_strcasecmp(hm->method, mg_str("GET")) == 0;
    const bool post = mg_strcasecmp(hm->method, mg_str("POST")) == 0;
    const bool del = mg_strcasecmp(hm->method, mg_str("DELETE")) == 0;
    if (collection && get) return route_list(c);
    if (!(collection && post) && !(item && del)) {
        reply_error(c, 405, "method_not_allowed", collection ? "GET or POST required" : "DELETE required");
        return true;
    }
    // A LUN holds a whole disk, so making and removing one is for an admin, as with the USB profile.
    if (!have_session || !auth_is_admin(session)) {
        audit_log(audit_user, post ? "iscsi_lun_create" : "iscsi_lun_delete",
                  item ? uri.substr(prefix.size()) : "", "api", "denied");
        reply_error(c, 403, "forbidden", "admin role required");
        return true;
    }
    std::string reason = not_configured_reason();
    if (!reason.empty()) { reply_error(c, 503, "iscsi_not_configured", reason); return true; }
    if (post) return route_create(c, hm, audit_user);
    return route_delete(c, hm, uri.substr(prefix.size()), session, audit_user);
}
