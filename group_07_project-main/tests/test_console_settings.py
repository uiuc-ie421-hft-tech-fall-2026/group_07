"""Hub-wide console settings (services/kvm-hub/console_settings.py): the store, the Settings
menu's /hub/api/console/settings and kvm-bmc-video's loopback /hub/bmc-video-settings."""

import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/kvm-mcp"))
sys.path.insert(0, str(ROOT / "services/kvm-hub"))

import console_settings  # noqa: E402
from test_hub_gateway import GatewayCase  # noqa: E402


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.store = console_settings.ConsoleSettings(self.dir.name, clock=lambda: 0)

    def test_view_only_wake_is_off_until_turned_on(self):
        self.assertEqual(self.store.load(), {"view_only_wake": False, "updated": None, "updated_by": None})
        record = self.store.save({"view_only_wake": True}, "alice")
        self.assertEqual((record["view_only_wake"], record["updated_by"]), (True, "alice"))
        self.assertIs(self.store.load()["view_only_wake"], True)
        self.store.save({"view_only_wake": False}, "dave")
        self.assertEqual((self.store.load()["view_only_wake"], self.store.load()["updated_by"]), (False, "dave"))

    def test_an_unreadable_or_odd_file_leaves_it_off(self):
        path = Path(self.dir.name) / console_settings.FILE_NAME
        for text in ("{not json", "[]", '{"view_only_wake": "yes"}', '{"view_only_wake": 1}'):
            with self.subTest(text=text):
                path.write_text(text)
                self.assertIs(self.store.load()["view_only_wake"], False)

    def test_unknown_names_and_non_booleans_are_refused_and_change_nothing(self):
        for changes in ({}, {"view_only_wake": "true"}, {"view_only_wake": 1}, {"view_only_wake": None},
                        {"other": True}, {"view_only_wake": True, "other": True}, ["view_only_wake"]):
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    self.store.save(changes, "alice")
        self.assertFalse((Path(self.dir.name) / console_settings.FILE_NAME).exists())


class ConsoleSettingsApiTest(GatewayCase):
    ADMIN = {"Cookie": "session=admin"}
    OPERATOR = {"Cookie": "session=op"}
    VIEWER = {"Cookie": "session=view"}

    def bridge_setting(self):
        """What kvm-bmc-video gets on loopback, with no cookie."""
        status, body = self.json_request("GET", "/hub/bmc-video-settings")
        self.assertEqual(status, 200)
        return body

    def test_default_off_and_every_role_reads_it(self):
        self.assertEqual(self.bridge_setting(), {"view_only_wake": False})
        self.assertEqual(self.json_request("GET", "/hub/api/console/settings")[0], 401)
        for headers, can_change in ((self.VIEWER, False), (self.OPERATOR, False), (self.ADMIN, True)):
            status, body = self.json_request("GET", "/hub/api/console/settings", headers=headers)
            self.assertEqual((status, body["view_only_wake"], body["can_change"]), (200, False, can_change))

    def test_only_an_admin_changes_it(self):
        for headers in (self.VIEWER, self.OPERATOR):
            status, body = self.json_request("PUT", "/hub/api/console/settings", {"view_only_wake": True}, headers)
            self.assertEqual((status, body), (403, {"error": "admin role required"}))
        self.assertEqual(self.json_request("PUT", "/hub/api/console/settings", {"view_only_wake": True})[0], 401)
        self.assertFalse((self.temp / "agent" / console_settings.FILE_NAME).exists())
        self.assertEqual(self.bridge_setting(), {"view_only_wake": False})

    def test_an_admin_turns_it_on_and_off_audited_and_the_bridge_sees_it_at_once(self):
        status, body = self.json_request("PUT", "/hub/api/console/settings", {"view_only_wake": True}, self.ADMIN)
        self.assertEqual((status, body["view_only_wake"], body["updated_by"], body["can_change"]),
                         (200, True, "alice", True))
        self.assertEqual(self.bridge_setting(), {"view_only_wake": True})
        audit = [json.loads(line) for line in self.work.audit.read_text().splitlines()]
        self.assertEqual((audit[-1]["tool"], audit[-1]["actor"], audit[-1]["arguments"]),
                         ("console_settings", "alice", {"view_only_wake": True}))
        status, body = self.json_request("GET", "/hub/api/console/settings", headers=self.VIEWER)
        self.assertEqual((body["view_only_wake"], body["can_change"]), (True, False))
        self.json_request("PUT", "/hub/api/console/settings", {"view_only_wake": False}, self.ADMIN)
        self.assertEqual(self.bridge_setting(), {"view_only_wake": False})

    def test_a_bad_change_is_refused(self):
        for body in ({}, {"view_only_wake": "yes"}, {"view_only_wake": 1}, {"wake_everything": True}):
            with self.subTest(body=body):
                status, reply = self.json_request("PUT", "/hub/api/console/settings", body, self.ADMIN)
                self.assertEqual(status, 400)
                self.assertIn("error", reply)
        self.assertEqual(self.json_request("POST", "/hub/api/console/settings", {}, self.ADMIN)[0], 405)
        self.assertEqual(self.json_request("PUT", "/hub/bmc-video-settings", {"view_only_wake": True})[0], 404)
        self.assertEqual(self.bridge_setting(), {"view_only_wake": False})


if __name__ == "__main__":
    unittest.main()
