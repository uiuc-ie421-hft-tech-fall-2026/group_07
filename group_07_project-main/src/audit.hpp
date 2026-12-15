#pragma once

#include "vendor/mongoose.h"
#include <functional>
#include <string>
#include <vector>

// Create audit directory / open path. Call once at startup.
void audit_init();

// Append one JSONL record and return its request_id. Never pass secrets in meta/target.
// meta_json should be a JSON object string (e.g. "{}") or empty.
std::string audit_log(const std::string &user, const std::string &action,
               const std::string &target, const std::string &via,
               const std::string &result, const std::string &meta_json = "{}");

// Handle GET /api/audit?limit=&action= — returns true if handled.
bool audit_handle_http(struct mg_connection *c, struct mg_http_message *hm);

// Handle POST /api/audit/internal, where local services append records. Runs
// before the session gate: it needs the internal audit token (auth.hpp) from a
// loopback peer, with no reverse-proxy headers. Returns true if handled.
bool audit_handle_internal(struct mg_connection *c, struct mg_http_message *hm);

// Recent audit events as a JSON array, newest first, for report snapshots.
std::string audit_recent_json(size_t limit);

// Up to `want` non-empty lines of a JSONL file that pass `keep`, newest first,
// read backwards from the end so the cost does not grow with the file.
std::vector<std::string> audit_tail_lines(const std::string &path, size_t want,
                                          const std::function<bool(const std::string &)> &keep);
