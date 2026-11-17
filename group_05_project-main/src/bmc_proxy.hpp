#pragma once

#include "vendor/mongoose.h"
#include <string>

// Auth is enforced by the main router before this handler runs.
bool bmc_proxy_handle_http(struct mg_connection *c, struct mg_http_message *hm);

// Forward one power action to the sidecar and answer the browser when it replies.
// The action is audited as `power` via `bmc` with the outcome. `action` must
// already be one of on, off, force_off, cycle or reset.
void bmc_proxy_power(struct mg_connection *c, const std::string &action, const std::string &user);

// Forward fan settings (`body`, a validated JSON object) and relay the sidecar's
// status and answer. Audited as `fan_control` with `summary` as the target.
void bmc_proxy_fans(struct mg_connection *c, const std::string &body, const std::string &summary,
                    const std::string &user);
