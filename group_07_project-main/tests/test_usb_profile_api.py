"""Authenticated USB profile status and disabled-by-default switch API."""

import json
from pathlib import Path
import tempfile
import unittest

from server_fixture import ServerFixture


class UsbProfileApiTest(unittest.TestCase):
    def test_profile_status_and_default_mutation_gate(self):
        with ServerFixture() as server:
            status, _, body = server.request("/api/usb/profile")
            self.assertEqual(status, 200)
            state = json.loads(body)
            self.assertFalse(state["actions_enabled"])
            self.assertEqual(state["network_configuration"], "unchanged")
            self.assertEqual(state["target_enumeration"], "unverified")
            self.assertEqual(server.request("/api/usb/profile", "POST", {"profile": "netboot"})[0], 503)
            self.assertEqual(server.request("/api/usb/profile", "DELETE")[0], 405)
            # No log at all means nothing ran.
            calls = server.command_log.read_text() if server.command_log.exists() else ""
            self.assertNotIn("usb_gadget_apply.py", calls)

    def test_unmanaged_active_function_is_reported_as_custom_not_a_managed_profile(self):
        with tempfile.TemporaryDirectory() as temp:
            gadget = Path(temp) / "gadget"
            config = gadget / "configs/c.1"
            functions = gadget / "functions"
            config.mkdir(parents=True)
            for name in ("hid.usb0", "hid.usb1", "mass_storage.usb0", "acm.usb0"):
                (functions / name).mkdir(parents=True)
            for name in ("hid.usb0", "hid.usb1", "mass_storage.usb0"):
                (config / name).symlink_to(functions / name)
            (gadget / "UDC").write_text("fixture-udc")
            with ServerFixture(extra_env={"KVM_USB_GADGET_ROOT": str(gadget)}) as server:
                status, _, body = server.request("/api/usb/profile")
                self.assertEqual(status, 200)
                state = json.loads(body)
                self.assertEqual(state["profile"], "kvm")
                self.assertEqual(state["unmanaged_functions"], [])
                (config / "acm.usb0").symlink_to(functions / "acm.usb0")
                status, _, body = server.request("/api/usb/profile")
                self.assertEqual(status, 200)
                state = json.loads(body)
                self.assertEqual(state["profile"], "custom")
                self.assertEqual(state["unmanaged_functions"], ["acm.usb0"])

    def test_explicit_gate_validates_profile_and_serializes_switch(self):
        with ServerFixture(extra_env={"KVM_USB_PROFILE_ACTIONS": "1"}) as server:
            self.assertTrue(json.loads(server.request("/api/usb/profile")[2])["actions_enabled"])
            for invalid in ({}, {"profile": "other"}, {"profile": "netboot;true"}):
                self.assertEqual(server.request("/api/usb/profile", "POST", invalid)[0], 400)
            status, _, body = server.request("/api/usb/profile", "POST", {"profile": "netboot"})
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["profile"], "netboot")
            calls = server.command_log.read_text()
            self.assertIn("usb_gadget_apply.py netboot --apply --no-web-restart", calls)
            self.assertNotIn("netboot;true", calls)

    def test_failed_switch_is_reported_and_input_switch_is_released(self):
        with ServerFixture(extra_env={"KVM_USB_PROFILE_ACTIONS": "1",
                                      "KVM_TEST_FAIL_COMMAND": "usb_gadget_apply.py"}) as server:
            status, _, body = server.request("/api/usb/profile", "POST", {"profile": "full"})
            self.assertEqual(status, 500)
            self.assertEqual(json.loads(body)["error"], "usb_profile_failed")
            self.assertEqual(server.request("/api/usb/profile")[0], 200)


if __name__ == "__main__":
    unittest.main()
