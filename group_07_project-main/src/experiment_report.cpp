#include "experiment_report.hpp"
#include "audit.hpp"
#include "boot_report.hpp"
#include "vendor/cJSON.h"

#include <chrono>
#include <cstring>
#include <ctime>
#include <fcntl.h>
#include <iostream>
#include <string>
#include <sys/stat.h>
#include <unistd.h>

// Experiment bench report ingestion (EXP02, umbrella issue #49). This endpoint is the
// untrusted-input boundary only: it checks the transport envelope — shape, bounds, types —
// then appends the normalized report to the JSONL store. Domain validation (workload
// semantics, window consistency, telemetry coverage, honesty rules) belongs to the hub's
// Python experiment model when it consumes the store; nothing here decides what a run means.
//
// Clock truth is a boot-network problem: a freshly booted target may have no correct time.
// The endpoint therefore accepts any positive epoch windows and records its own receive time
// (recorded_at); the runner's monotonic phase pairs plus recorded_at give the orchestration
// slice what it needs to notice and correct clock nonsense instead of trusting it.

namespace {
std::string path() {
    const char *value = std::getenv("KVM_EXPERIMENT_REPORTS_PATH");
    return value && *value ? value : "/var/lib/kvm/experiments/reports.jsonl";
}

void error(mg_connection *c, int status, const char *code) {
    mg_http_reply(c, status, "Content-Type: application/json\r\n", "{\"error\":\"%s\"}\n", code);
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
            std::cerr << "Experiment reports: could not remove a partly written record" << std::endl;
    }
    close(fd);
    return okay;
}

// The runner identity is a short printable token like rescue-bench/1.
bool printable_token(const char *value) {
    if (!value || !*value || std::strlen(value) > 64) return false;
    for (const unsigned char *p = reinterpret_cast<const unsigned char *>(value); *p; ++p)
        if (*p < 0x21 || *p > 0x7e) return false;
    return true;
}

// name/version, like cpu-burn/1: [a-z][a-z0-9-]{0,30} "/" [1-9][0-9]*
bool workload_name(const char *value) {
    if (!value) return false;
    const unsigned char *p = reinterpret_cast<const unsigned char *>(value);
    if (!std::islower(*p)) return false;
    size_t length = 0;
    while (std::islower(*p) || std::isdigit(*p) || *p == '-') {
        if (++length > 31) return false;
        ++p;
    }
    if (*p++ != '/') return false;
    if (*p < '1' || *p > '9') return false;
    while (std::isdigit(*p)) ++p;
    return *p == '\0';
}

bool bounded_number(const cJSON *item, double low, double high) {
    return cJSON_IsNumber(item) && item->valuedouble >= low && item->valuedouble <= high;
}

// One phase object in, normalized copy out. False when a required field is missing or a
// present field is malformed; unknown keys are dropped, not fatal, so a newer runner can
// add detail without breaking ingestion.
bool normalize_phase(const cJSON *input, cJSON *output) {
    const cJSON *start = cJSON_GetObjectItemCaseSensitive(input, "start");
    const cJSON *end = cJSON_GetObjectItemCaseSensitive(input, "end");
    if (!bounded_number(start, 0, 4e12) || !bounded_number(end, 1, 4e12) ||
        end->valuedouble <= start->valuedouble || end->valuedouble - start->valuedouble > 4 * 3600)
        return false;
    cJSON_AddNumberToObject(output, "start", start->valuedouble);
    cJSON_AddNumberToObject(output, "end", end->valuedouble);
    const cJSON *monotonic = cJSON_GetObjectItemCaseSensitive(input, "monotonic");
    if (cJSON_IsArray(monotonic)) {
        const cJSON *first = monotonic->child;
        const cJSON *second = first ? first->next : nullptr;
        if (!first || !second || second->next || !bounded_number(first, 0, 4e12) ||
            !bounded_number(second, 0, 4e12)) return false;
        cJSON *copy = cJSON_AddArrayToObject(output, "monotonic");
        cJSON_AddItemToArray(copy, cJSON_CreateNumber(first->valuedouble));
        cJSON_AddItemToArray(copy, cJSON_CreateNumber(second->valuedouble));
    }
    const cJSON *interrupted = cJSON_GetObjectItemCaseSensitive(input, "interrupted");
    if (cJSON_IsBool(interrupted)) {
        if (!cJSON_IsTrue(interrupted)) return false;  // false is noise; the key means interruption
        cJSON_AddTrueToObject(output, "interrupted");
    }
    for (const char *key : {"work", "units_per_s"}) {
        const cJSON *value = cJSON_GetObjectItemCaseSensitive(input, key);
        if (cJSON_IsNumber(value)) {
            if (!bounded_number(value, 0, 1e15)) return false;
            cJSON_AddNumberToObject(output, key, value->valuedouble);
        }
    }
    const cJSON *workers = cJSON_GetObjectItemCaseSensitive(input, "workers");
    if (cJSON_IsNumber(workers)) {
        if (!bounded_number(workers, 1, 128)) return false;
        cJSON_AddNumberToObject(output, "workers", workers->valuedouble);
    }
    const cJSON *size_mib = cJSON_GetObjectItemCaseSensitive(input, "size_mib");
    if (cJSON_IsNumber(size_mib)) {
        if (!bounded_number(size_mib, 64, 262144)) return false;
        cJSON_AddNumberToObject(output, "size_mib", size_mib->valuedouble);
    }
    const cJSON *load_kind = cJSON_GetObjectItemCaseSensitive(input, "load_kind");
    if (cJSON_IsString(load_kind)) {
        if (std::strcmp(load_kind->valuestring, "cpu") != 0 &&
            std::strcmp(load_kind->valuestring, "memory") != 0) return false;
        cJSON_AddStringToObject(output, "load_kind", load_kind->valuestring);
    }
    return true;
}
}  // namespace

bool experiment_handle_boot_report(mg_connection *c, mg_http_message *hm) {
    if (!mg_match(hm->uri, mg_str("/api/experiment/report"), nullptr)) return false;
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
    if (!boot_report_rate_ok("experiment", client)) {
        error(c, 429, "rate_limited");
        return true;
    }
    if (hm->body.len == 0 || hm->body.len > 16384) {
        error(c, 413, "invalid_report_size");
        return true;
    }
    cJSON *input = cJSON_ParseWithLength(hm->body.buf, hm->body.len);
    const cJSON *id = input ? cJSON_GetObjectItemCaseSensitive(input, "machine_id") : nullptr;
    const cJSON *runner = input ? cJSON_GetObjectItemCaseSensitive(input, "runner") : nullptr;
    const cJSON *workload = input ? cJSON_GetObjectItemCaseSensitive(input, "workload") : nullptr;
    const cJSON *outcome = input ? cJSON_GetObjectItemCaseSensitive(input, "outcome") : nullptr;
    const cJSON *finished = input ? cJSON_GetObjectItemCaseSensitive(input, "finished_at") : nullptr;
    const cJSON *phases = input ? cJSON_GetObjectItemCaseSensitive(input, "phases") : nullptr;
    bool valid = cJSON_IsObject(input) && cJSON_IsString(id) && boot_report_slug(id->valuestring) &&
                 cJSON_IsString(runner) && printable_token(runner->valuestring) &&
                 cJSON_IsString(workload) && workload_name(workload->valuestring) &&
                 cJSON_IsString(outcome) && (std::strcmp(outcome->valuestring, "completed") == 0 ||
                                             std::strcmp(outcome->valuestring, "aborted") == 0) &&
                 cJSON_IsString(finished) && boot_report_utc_timestamp(finished->valuestring) &&
                 cJSON_IsObject(phases);
    cJSON *record = cJSON_CreateObject();
    if (valid) {
        cJSON_AddStringToObject(record, "machine_id", id->valuestring);
        cJSON_AddStringToObject(record, "runner", runner->valuestring);
        cJSON_AddStringToObject(record, "workload", workload->valuestring);
        cJSON_AddStringToObject(record, "outcome", outcome->valuestring);
        cJSON_AddStringToObject(record, "finished_at", finished->valuestring);
        cJSON *normalized = cJSON_CreateObject();
        int count = 0;
        for (const cJSON *member = phases->child; valid && member; member = member->next) {
            if (++count > 3 || !member->string ||
                (std::strcmp(member->string, "settle") != 0 &&
                 std::strcmp(member->string, "load") != 0 &&
                 std::strcmp(member->string, "recovery") != 0) ||
                cJSON_GetObjectItemCaseSensitive(normalized, member->string) ||
                !cJSON_IsObject(member)) {
                valid = false;
                break;
            }
            cJSON *phase_out = cJSON_CreateObject();
            valid = normalize_phase(member, phase_out);
            cJSON_AddItemToObject(normalized, member->string, phase_out);
        }
        cJSON_AddItemToObject(record, "phases", normalized);
        cJSON_AddStringToObject(record, "recorded_at", now_utc().c_str());
        cJSON_AddStringToObject(record, "recorded_by", "rescue_boot");
    }
    char *printed = valid ? cJSON_PrintUnformatted(record) : nullptr;
    std::string data = printed ? printed : "";
    cJSON_free(printed);
    cJSON_Delete(record);
    cJSON_Delete(input);
    if (!valid || data.empty()) { error(c, 400, "invalid_report"); return true; }
    if (!append(data)) { error(c, 503, "report_store_unavailable"); return true; }
    audit_log("rescue_boot", "experiment_boot_report", "experiment", "api", "ok");
    mg_http_reply(c, 201, "Content-Type: application/json\r\n", "%s\n", data.c_str());
    return true;
}
