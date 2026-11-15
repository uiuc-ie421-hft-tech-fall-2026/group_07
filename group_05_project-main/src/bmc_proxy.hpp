#pragma once

#include "vendor/mongoose.h"

// Auth is enforced by the main router before this handler runs.
bool bmc_proxy_handle_http(struct mg_connection *c, struct mg_http_message *hm);
