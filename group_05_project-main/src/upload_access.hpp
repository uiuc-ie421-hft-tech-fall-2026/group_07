#pragma once

#include "upload_handler.hpp"

// Feature 4 owns authentication and auditing. Use its existing interfaces when
// they are present so streaming at HTTP_HDRS cannot bypass its HTTP_MSG gate.
// Both modules are present in the integration build. The anonymous fallback is
// retained only for standalone prototype builds without either module.
#if __has_include("auth.hpp") != __has_include("audit.hpp")
#error "Streaming uploads require both auth.hpp and audit.hpp when integrating Feature 4"
#endif

#if __has_include("auth.hpp") && __has_include("audit.hpp")
#include "auth.hpp"
#include "audit.hpp"

inline UploadHooks upload_access_hooks() {
    return {
        [](const mg_http_message *hm, std::string &user) {
            AuthUser session;
            if (!auth_check(hm, &session) || !auth_can_control(session)) return false;
            user = session.user;
            return true;
        },
        [](const std::string &user, const std::string &filename,
           const char *result) {
            audit_log(user, "upload", filename, "usb", result);
        }
    };
}
#else
inline UploadHooks upload_access_hooks() {
    return {
        [](const mg_http_message *, std::string &user) {
            user = "anonymous";
            return true;
        },
        nullptr
    };
}
#endif
