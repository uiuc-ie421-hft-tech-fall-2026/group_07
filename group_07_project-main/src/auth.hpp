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

// 127.0.0.0/8 or ::1, bracketed or not, also IPv4-mapped (::ffff:127.0.0.1, as on a [::] listener).
bool auth_is_loopback_address(const std::string &address);

// Public login document/stylesheet and auth endpoints that check their own session.
bool auth_is_public(const struct mg_http_message *hm);

// Validate Cookie kvm_session (or auth disabled). Fills out if non-null.
// A session counts only while its user is still in auth.conf with the same role.
bool auth_check(const struct mg_http_message *hm, AuthUser *out);

// The request's session token ("" if none), and whether a token is still a valid
// session, so long-lived sockets can be closed once theirs has ended.
std::string auth_session_token(const struct mg_http_message *hm);
bool auth_session_token_valid(const std::string &token, AuthUser *out = nullptr);

// Handle /api/auth/* routes and GET /api/video/token. Returns true if handled.
bool auth_handle_http(struct mg_connection *c, struct mg_http_message *hm);

// Build Set-Cookie / clear-Cookie header fragments (includes trailing CRLF pairs as needed).
std::string auth_set_cookie_header(const std::string &token, bool secure);
std::string auth_clear_cookie_header(bool secure);

// True if request arrived (or is destined) over TLS — for Secure cookie flag.
bool auth_request_is_secure(const struct mg_http_message *hm);

// One-time confirm tokens (CMOS / destructive). Never log the token value.
// auth_confirm_token_valid is the non-consuming preflight check; final dispatch must
// still use auth_consume_confirm_token so expiry, actor, action and replay are rechecked.
bool auth_confirm_token_valid(const std::string &token, const std::string &user,
                              const std::string &action);
// Returns false if missing/expired/wrong user/action (does not consume on mismatch).
bool auth_consume_confirm_token(const std::string &token, const std::string &user,
                                const std::string &action);

// True if the request carries the local services' audit token (X-KVM-Internal-Token),
// which kvm-web writes to KVM_AUDIT_TOKEN_PATH at startup. A session never counts.
bool auth_internal_token_valid(const struct mg_http_message *hm);

// True if the request carries the netboot service token (X-KVM-Netboot-Token), which
// kvm-web writes to KVM_NETBOOT_TOKEN_PATH at startup. The token authorizes exactly the
// netboot menu writes (select and clear) and nothing else; a session never counts.
bool auth_netboot_token_valid(const struct mg_http_message *hm);

// True if role is admin (case-sensitive per catalog: "admin").
bool auth_is_admin(const AuthUser &u);

// The roles that may sign in: admin, operator and viewer.
bool auth_role_known(const std::string &role);

// True if the user may change anything (admin or operator); a viewer only reads.
bool auth_can_control(const AuthUser &u);
