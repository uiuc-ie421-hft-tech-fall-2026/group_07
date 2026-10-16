#pragma once

#include "vendor/mongoose.h"

// Call before other application handlers for every Mongoose event. Uploads use
// POST /api/upload?filename=... with a raw, Content-Length-delimited file body.
// Returns true when this event belongs to an upload.
bool upload_handle_event(struct mg_connection *c, int ev, void *ev_data,
                         const char *upload_dir);
