#pragma once

#include "vendor/mongoose.h"
#include <string>

// Shared ingress machinery for reports posted by machines booted on the isolated
// boot network (rescue inventory, experiment bench runs). These endpoints are called
// before the browser session gate; authorization here is the boot token plus the
// source being inside the boot subnet, never a session.

// The forwarded boot client address, or empty when the header is absent or oversized.
std::string boot_report_client(struct mg_connection *c, struct mg_http_message *hm);

// client is inside the boot subnet configured in netboot.conf (ADDR=), excluding the
// network and broadcast addresses.
bool boot_subnet_contains(const std::string &client);

// Constant-time bearer comparison against the boot token file; the file must be a
// regular file with no group/other permissions or nothing matches.
bool boot_token_matches(const mg_str *header);

// Per-(endpoint, client) posting budget: 10 per minute, same as before the split.
bool boot_report_rate_ok(const char *endpoint, const std::string &client);

// Validation helpers shared by the report endpoints: machine id shape and strict
// UTC timestamp shape.
bool boot_report_slug(const char *value);
bool boot_report_utc_timestamp(const char *value);
