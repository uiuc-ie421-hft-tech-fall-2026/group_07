#pragma once

#include "vendor/mongoose.h"

// Root-managed, read-only FRU map. Auth is enforced by the main router.
bool component_map_handle_http(struct mg_connection *c, struct mg_http_message *hm);
