"""Offline DEL02 role, identity and persistence boundaries."""
from unittest.mock import patch
import time

from test_hub_gateway import FakeConsole, GatewayCase
from delegation_store import GrantStore


class Grants(GatewayCase):
    def setUp(self):
        super().setUp()
        self.path = "/hub/api/agent/grants"
        self.admin = {"Cookie": "session=admin"}
        spy = patch.object(self.service.hub, "call", side_effect=AssertionError("device call"))
        self.calls = spy.start()
        self.addCleanup(spy.stop)
        self.addCleanup(self.calls.assert_not_called)
        self.addCleanup(self.assertEqual, self.anthropic.requests, [])
        self.cfg = self.service.hub.targets
        self.original = self.view()
        self.save = dict(action="save", server="x9-lab", binding=self.original["binding"],
                         revision=0, tasks=["read_sensors", "collect_inventory"], expires_at=int(time.time()) + 300)

    def view(self):
        status, body = self.json_request("GET", self.path, headers=self.admin)
        self.assertEqual(status, 200)
        return next(row for row in body["grants"] if row["server"] == "x9-lab")

    def post(self, body, expected=200, session="admin"):
        status, data = self.json_request("POST", self.path, body, headers={"Cookie": "session=" + session})
        self.assertEqual(status, expected, data)
        return data

    def test_revision_owner_and_fresh_role(self):
        self.post(self.save, 403, "view")
        self.post(self.save, 403, "op")
        self.post(dict(self.save, owner="bob"), 400)
        self.post(self.save)
        narrow = dict(self.save, revision=1, tasks=["read_sensors"])
        with patch.dict(FakeConsole.USERS, {"session=admin": {"user": "alice", "role": "operator"}}):
            self.post(narrow)
            self.post(dict(self.save, revision=1), 409)
            self.post(dict(self.save, revision=2), 403)
            self.post(dict(narrow, revision=2, expires_at=narrow["expires_at"] + 1), 403)
            self.post(dict(action="pause", server="x9-lab", revision=2))
            self.post(dict(narrow, revision=3), 403)
        self.service.delegation = GrantStore(self.service.agents.state_dir)
        self.assertEqual(self.view()["decisions"]["read_sensors"], "paused")
        self.post(dict(self.save, revision=2), 409)
        self.assertEqual(self.service.delegation.path.stat().st_mode & 0o777, 0o600)

    def test_rename_expiry_and_rebinding(self):
        self.post(self.save)
        self.assertEqual(self.view()["decisions"]["read_sensors"], "propose")
        with patch("delegation_store.time.time", return_value=self.save["expires_at"]):
            self.assertEqual(self.view()["decisions"]["read_sensors"], "grant_expired")
        self.cfg["other"] = self.cfg.pop("x9-lab")
        self.assertEqual(self.view()["decisions"]["read_sensors"], "target_changed")
        self.cfg["x9-lab"] = dict(self.cfg["other"], host="replacement")
        self.assertEqual(self.view()["decisions"]["read_sensors"], "target_revision_changed")
        self.post(dict(self.save, revision=1), 409)

    def test_no_chat_inheritance_and_manual_takeover(self):
        self.service.agents.config.update({"ACCESS": "full", "CONFIRM": "never"})
        self.post(dict(self.save, tasks=["identify_led"]), 400)
        self.post(dict(self.save, tasks=["read_sensors"]))
        self.assertEqual(self.view()["decisions"]["collect_inventory"], "task_not_granted")
        playbook = self.service.playbook
        playbook.session = {"id": "test", "state": "observed", "target": {"server": "x9-lab"}}
        status, _ = self.json_request("POST", "/hub/api/agent/playbook/takeover", {"id": "test"}, self.admin)
        self.assertEqual(status, 200)
        self.post(dict(self.save, revision=2), 409)
        self.assertTrue(self.view()["paused"])
        self.assertEqual(self.view()["revision"], 2)
        self.assertNotIn("host", str(self.view()))
