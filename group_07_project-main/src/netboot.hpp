#pragma once

#include "vendor/mongoose.h"

// Initialize the persistent netboot catalog and generated iPXE menu.
bool netboot_init();
bool netboot_enabled();

// Reject oversized catalog JSON and upload chunks at header time, before
// Mongoose buffers their request bodies.
bool netboot_handle_http_headers(struct mg_connection *c, struct mg_http_message *hm);

// Handle netboot catalog APIs and the generated menu/image HTTP paths.
// Returns true when the request was handled.
bool netboot_try_handle_http(struct mg_connection *c, struct mg_http_message *hm);

// Register URL imports whose download has finished. Call from the event loop (a timer), so an
// import lands in the catalog even when no browser polls its job.
void netboot_poll();
