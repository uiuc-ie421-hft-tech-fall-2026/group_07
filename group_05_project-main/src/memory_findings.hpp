#pragma once

#include "vendor/mongoose.h"
#include <string>

// Auth is enforced by the main router before this handler runs.
bool memory_findings_handle_http(struct mg_connection *c, struct mg_http_message *hm,
                                 const std::string &user);
