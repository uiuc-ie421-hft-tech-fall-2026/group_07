#pragma once

#include "vendor/mongoose.h"
#include <string>
// Returns true if the request was handled by KVM code.
// audit_user is the authenticated username (for mutation audit lines); may be null.
bool kvm_try_handle_http(struct mg_connection *c, struct mg_http_message *hm,
                         const char *audit_user, bool proxy_disk_client);

// Revalidate the native disk control channel and its independent data session.
void kvm_recheck_disk(void *);

// Returns true if the websocket event was handled by KVM code.
bool kvm_try_handle_ws(struct mg_connection *c, int ev, void *ev_data);

// let KVM clear state if its client socket closes
void kvm_on_close(struct mg_connection *c);

// call once at startup (kernel modules)
void kvm_startup();

// Call once before exit: ejects, flushes and disconnects a network drive, within a limit.
void kvm_shutdown();

extern bool set_usb_image(const std::string& filename);
// Ejects only if `media` is still attached; true once it is not.
extern bool eject_usb_image_if_current(const std::string& media);
// Called by the image switch, under its lock, whenever the attached media changes.
void kvm_usb_media_changed(const std::string& media);
