#pragma once

#include "vendor/mongoose.h"

// Bearer-only experiment bench report ingress, called before the browser session gate.
// Mirrors the inventory boot report: boot token plus boot-subnet source, never a session.
bool experiment_handle_boot_report(struct mg_connection *c, struct mg_http_message *hm);
