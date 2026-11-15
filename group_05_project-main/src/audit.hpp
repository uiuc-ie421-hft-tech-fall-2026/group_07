#pragma once

#include "vendor/mongoose.h"
#include <string>

// Create audit directory / open path. Call once at startup.
void audit_init();

// Append one JSONL record. Never pass secrets in meta/target.
// meta_json should be a JSON object string (e.g. "{}") or empty.
void audit_log(const std::string &user, const std::string &action,
               const std::string &target, const std::string &via,
               const std::string &result, const std::string &meta_json = "{}");

// Handle GET /api/audit?limit=&action= — returns true if handled.
bool audit_handle_http(struct mg_connection *c, struct mg_http_message *hm);

// Recent audit events as a JSON array, newest first, for report snapshots.
std::string audit_recent_json(size_t limit);
