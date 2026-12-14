#!/usr/bin/env python3
"""Check the optional Feature 4 adapter without importing its implementation."""

import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest


PROJECT = Path(__file__).resolve().parents[2]

# Relevant declarations from feature/4-auth-audit-mvp. Test implementations below
# only record calls; production always delegates to Feature 4's real modules.
AUTH_HEADER = """#pragma once
#include "vendor/mongoose.h"
#include <string>
struct AuthUser { std::string user; std::string role; };
bool auth_check(const mg_http_message *, AuthUser *);
bool auth_can_control(const AuthUser &);
"""
AUDIT_HEADER = """#pragma once
#include <string>
void audit_log(const std::string &, const std::string &, const std::string &,
               const std::string &, const std::string &,
               const std::string & = "{}");
"""
TEST_SOURCE = r"""
#include "upload_access.hpp"
#include <cassert>

#ifdef EXPECT_AUTH
static mg_http_message request{};
static bool allow = false;
static unsigned checks = 0;
static unsigned records = 0;
static std::string role = "admin";
bool auth_check(const mg_http_message *hm, AuthUser *out) {
    assert(hm == &request);
    ++checks;
    if (!allow) return false;
    out->user = "operator";
    out->role = role;
    return true;
}
bool auth_can_control(const AuthUser &user) { return user.role == "admin" || user.role == "operator"; }
void audit_log(const std::string &user, const std::string &action,
               const std::string &target, const std::string &via,
               const std::string &result, const std::string &meta) {
    assert(user == "operator");
    assert(action == "upload" && target == "disk.iso" && via == "usb");
    assert(result == (records == 0 ? "ok" : "error"));
    assert(meta == "{}");
    ++records;
}
#endif

int main() {
    const UploadHooks hooks = upload_access_hooks();
    assert(hooks.authorize != nullptr);
    std::string user;
#ifdef EXPECT_AUTH
    assert(!hooks.authorize(&request, user));
    assert(checks == 1);
    allow = true;
    assert(hooks.authorize(&request, user));
    assert(checks == 2 && user == "operator");
    role = "viewer";  // signed in, but may not change anything
    std::string viewer;
    assert(!hooks.authorize(&request, viewer));
    assert(checks == 3);
    role = "admin";
    assert(hooks.audit != nullptr);
    hooks.audit(user, "disk.iso", "ok");
    hooks.audit(user, "disk.iso", "error");
    assert(records == 2);
#else
    assert(hooks.authorize(nullptr, user));
    assert(user == "anonymous");
    assert(hooks.audit == nullptr);
#endif
}
"""


class AdapterTests(unittest.TestCase):
    def compile_adapter(self, auth=False, audit=False):
        temporary = tempfile.TemporaryDirectory(prefix="upload-adapter-")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        (root / "vendor").mkdir()
        for name in ("upload_handler.hpp", "upload_access.hpp"):
            shutil.copyfile(PROJECT / "src" / name, root / name)
        shutil.copyfile(PROJECT / "src/vendor/mongoose.h", root / "vendor/mongoose.h")
        if auth:
            (root / "auth.hpp").write_text(AUTH_HEADER)
        if audit:
            (root / "audit.hpp").write_text(AUDIT_HEADER)
        (root / "test.cpp").write_text(TEST_SOURCE)
        binary = root / "adapter-test"
        command = shlex.split(os.environ.get("CXX", "c++"))
        command += ["-std=c++17", "-Wall", "-Wextra", "-Werror"]
        if auth and audit:
            command.append("-DEXPECT_AUTH")
        command += [str(root / "test.cpp"), "-o", str(binary)]
        result = subprocess.run(command, capture_output=True, text=True)
        return result, binary

    def test_prototype_access_is_explicitly_anonymous(self):
        result, binary = self.compile_adapter()
        self.assertEqual(result.returncode, 0, result.stderr)
        subprocess.run([str(binary)], check=True)

    def test_integrated_adapter_delegates_auth_and_audit(self):
        result, binary = self.compile_adapter(auth=True, audit=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        subprocess.run([str(binary)], check=True)

    def test_partial_integration_fails_to_build(self):
        for auth, audit in ((True, False), (False, True)):
            with self.subTest(auth=auth, audit=audit):
                result, _ = self.compile_adapter(auth=auth, audit=audit)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Streaming uploads require both", result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
