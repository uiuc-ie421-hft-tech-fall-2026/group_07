#pragma once

#include "vendor/mongoose.h"
#include <string>

// Auth is enforced by the main router before this handler runs.
bool inventory_handle_http(struct mg_connection *c, struct mg_http_message *hm,
                           const std::string &user);

// Bearer-only rescue report ingress, called before the browser session gate.
bool inventory_handle_boot_report(struct mg_connection *c, struct mg_http_message *hm);

// Latest snapshot per machine as a JSON array for authenticated report export.
std::string inventory_latest_json();

// Old observations and human imports predate the optional transport field.
struct cJSON;
bool valid_rescue_transport(const cJSON *record);
