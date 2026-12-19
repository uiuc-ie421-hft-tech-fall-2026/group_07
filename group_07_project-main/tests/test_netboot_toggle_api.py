"""Asynchronous netboot control through the authenticated server router."""

import json
from pathlib import Path
import tempfile
import time
import unittest

from server_fixture import ServerFixture


class NetbootToggleApiTest(unittest.TestCase):
    def test_toggle_validation_progress_and_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            log = root / "calls"
            fail = root / "fail"
            script = root / "control.sh"
            script.write_text("#!/bin/sh\nprintf '%s\\n' \"$1\" >> '" + str(log) + "'\n"
                              "sleep 0.2\n[ ! -f '" + str(fail) + "' ]\n")
            script.chmod(0o755)
            server = ServerFixture(extra_env={"KVM_NETBOOT_CONTROL_SCRIPT": str(script)}).start()
            self.addCleanup(server.stop)

            def state():
                status, _, body = server.request("/api/netboot")
                self.assertEqual(status, 200)
                return json.loads(body)

            def wait_for_status(expected):
                for _ in range(60):
                    result = state()
                    if result["controlStatus"] == expected:
                        return result
                    time.sleep(0.05)
                self.fail(f"control did not reach {expected}")

            status, _, _ = server.request("/api/netboot", "PATCH", {"enabled": "false"})
            self.assertEqual(status, 400)
            status, _, body = server.request("/api/netboot", "PATCH", {"enabled": False})
            self.assertEqual(status, 202)
            self.assertEqual(json.loads(body)["status"], "applying")
            status, _, _ = server.request("/api/netboot", "PATCH", {"enabled": True})
            self.assertEqual(status, 409)
            result = wait_for_status("succeeded")
            self.assertFalse(result["enabled"])
            self.assertEqual(log.read_text().splitlines(), ["disable"])

            status, _, _ = server.request("/api/netboot", "PATCH", {"enabled": True})
            self.assertEqual(status, 202)
            result = wait_for_status("succeeded")
            self.assertTrue(result["enabled"])
            self.assertEqual(log.read_text().splitlines(), ["disable", "enable"])

            fail.touch()
            status, _, _ = server.request("/api/netboot", "PATCH", {"enabled": False})
            self.assertEqual(status, 202)
            result = wait_for_status("failed")
            self.assertTrue(result["enabled"])
            self.assertIn("Service control failed", result["controlError"])
            self.assertEqual(log.read_text().splitlines(), ["disable", "enable", "disable"])

            audit_events = [json.loads(line)
                            for line in (server.root / "audit.jsonl").read_text().splitlines()
                            if line.strip()]
            netboot_events = [event for event in audit_events if event["action"] == "netboot_request"]
            # The invalid 400, the concurrent 409, and all three accepted transitions share one
            # receipt-oriented audit shape; `controlStatus` carries success or failure instead.
            self.assertEqual(len(netboot_events), 5)
            for event in netboot_events:
                self.assertEqual((event["user"], event["target"], event["via"], event["result"]),
                                 ("lab", "/api/netboot", "api", "submitted"))


if __name__ == "__main__":
    unittest.main()
