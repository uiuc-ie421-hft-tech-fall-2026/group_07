#pragma once

#include "vendor/mongoose.h"
#include <string>

// Authorization runs on HTTP headers, before consuming them, acknowledging
// 100-continue, or creating a file. A missing authorization hook denies uploads.
// Audit receives the captured user and one final "ok"/"error" outcome.
struct UploadHooks {
    bool (*authorize)(const mg_http_message *, std::string &user) = nullptr;
    void (*audit)(const std::string &user, const std::string &filename,
                  const char *result) = nullptr;
};

// Call before other handlers for every event. POST /api/upload accepts one
// multipart/form-data field named "file". Returns true for upload events.
bool upload_handle_event(struct mg_connection *c, int ev, void *ev_data,
                         const char *upload_dir, const UploadHooks &hooks = {});

// Service worker completions promptly without workers accessing Mongoose.
int upload_poll_timeout_ms();

// Call after mg_mgr_free(), before releasing the upload-directory lock. Waits
// for cancelled workers to clean up and delivers their final audit events.
void upload_shutdown();
