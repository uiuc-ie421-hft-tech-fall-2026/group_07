#pragma once

#include "vendor/cJSON.h"
#include "vendor/mongoose.h"

#include <string>
#include <vector>

// Initialize the persistent netboot catalog and generated iPXE menu.
bool netboot_init();
bool netboot_enabled();

// Reject oversized catalog JSON and upload chunks at header time, before
// Mongoose buffers their request bodies.
bool netboot_handle_http_headers(struct mg_connection *c, struct mg_http_message *hm);

// The netboot service credential's exact scope: POST /api/boot/select and POST
// /api/boot/clear. 0 no usable header (the normal session flow decides), 1 a valid
// service write, -1 a bad token on a scoped write (must be rejected, never fall through).
int netboot_service_auth(struct mg_connection *c, const struct mg_http_message *hm);

// Handle netboot catalog APIs and the generated menu/image HTTP paths.
// Returns true when the request was handled.
bool netboot_try_handle_http(struct mg_connection *c, struct mg_http_message *hm);

// Register URL imports whose download has finished. Call from the event loop (a timer), so an
// import lands in the catalog even when no browser polls its job.
void netboot_poll();

// Boot entries for the hub's own iSCSI LUNs (src/iscsi.cpp), with the catalog's own checks.
// Whether an entry with this name could be added now: 0, or the HTTP status of the refusal.
int netboot_check_iscsi_entry(const std::string &name, std::string *error);
// Add an entry that sanboots target. Returns the new image's JSON, or null with *error set.
cJSON *netboot_add_iscsi_entry(const std::string &name, const std::string &target, std::string *error);
// Remove every iSCSI entry whose URI names target iqn; *removed gets their ids.
bool netboot_remove_iscsi_entries(const std::string &iqn, std::vector<std::string> *removed, std::string *error);
