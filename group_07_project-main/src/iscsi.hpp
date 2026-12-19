#pragma once

#include "auth.hpp"
#include "vendor/mongoose.h"

#include <functional>
#include <string>

// iSCSI LUNs on the hub, served by tgt and changed through the root helper
// scripts/iscsi_luns.py. Settings come from /etc/pikvm/netboot.conf (ISCSI_*).

// True when ISCSI_ENABLE=1, ISCSI_ALLOWED_INITIATORS lists an address, and the helper and
// tgtadm are installed. It does not check that tgt is running.
bool iscsi_configured();

// Runs only the read-only rescue listing on a worker. Evidence is borrowed during the callback,
// or null when collection failed. The caller must never forward the private inventory verbatim.
struct cJSON;
void iscsi_rescue_status(struct mg_connection *c,
                         std::function<void(struct mg_connection *, const cJSON *)> done);

// GET/POST /api/iscsi/luns and DELETE /api/iscsi/luns/<name>. Any signed-in user may list;
// creating and deleting need an admin, and deleting also a confirm token for
// "iscsi_lun_delete". Returns true when the request was handled.
bool iscsi_handle_http(struct mg_connection *c, struct mg_http_message *hm, bool have_session,
                       const AuthUser &session, const std::string &audit_user);
