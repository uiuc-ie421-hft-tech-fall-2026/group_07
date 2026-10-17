#pragma once

#include "vendor/mongoose.h"
#include <string>

struct AuthUser {
  std::string user;
  std::string role;
};

// Load password file, create session/audit dirs. Call once at startup.
void auth_init();

// True when KVM_AUTH_DISABLED=1 (lab bring-up only).
bool auth_disabled();

// Public login document/stylesheet and auth endpoints that check their own session.
bool auth_is_public(const struct mg_http_message *hm);

// Validate Cookie kvm_session (or auth disabled). Fills out if non-null.
bool auth_check(const struct mg_http_message *hm, AuthUser *out);

// Handle /api/auth/* routes. Returns true if handled.
bool auth_handle_http(struct mg_connection *c, struct mg_http_message *hm);

// Build Set-Cookie / clear-Cookie header fragments (includes trailing CRLF pairs as needed).
std::string auth_set_cookie_header(const std::string &token, bool secure);
std::string auth_clear_cookie_header(bool secure);

// True if request arrived (or is destined) over TLS — for Secure cookie flag.
bool auth_request_is_secure(const struct mg_http_message *hm);

// One-time confirm tokens (CMOS / destructive). Never log the token value.
// Returns false if missing/expired/wrong user/action (does not consume on mismatch).
bool auth_consume_confirm_token(const std::string &token, const std::string &user,
                                const std::string &action);

// True if role is admin (case-sensitive per catalog: "admin").
bool auth_is_admin(const AuthUser &u);
