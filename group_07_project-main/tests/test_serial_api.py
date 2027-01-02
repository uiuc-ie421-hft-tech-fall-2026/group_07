from unittest import mock

from test_hub_gateway import GatewayCase, hub


class SerialTest(GatewayCase):
    def test_roles_input_and_output(self):
        endpoint = self.service.fleet.describe("x9-lab")["endpoint"]

        def send(role="op", **fields):
            return self.json_request("POST", "/hub/api/bmc/x9-lab/serial",
                                     {"host": "127.0.0.1", "endpoint": endpoint, **fields}, {"Cookie": "session=" + role})

        self.assertEqual(send("gone")[0], 401)
        self.assertEqual(send("view", key="down")[0], 403)
        for bad in ({"key": "ctrl-alt-del"}, {"takeover": True}, {"text": "~."}, {"text": "x\r"},
                    {"host": "other"}, {"text": "a", "key": "enter"}):
            self.assertEqual(send(**bad)[0], 400)
        with self.service.serial_locks["x9-lab"]:
            self.assertEqual(send()[0], 409)
        self.assertIn("Aptio", send("view")[1]["screen"])
        self.assertIn("Advanced selected", send(key="down")[1]["screen"])
        self.assertEqual(send(text="test-input")[0], 200)
        self.assertEqual(self.work.read_state()["sol_input"], ["\x1b[B", "test-input"])
        self.assertNotIn("test-input", self.work.audit.read_text())
        self.service.hub.targets["x9-lab"]["access"] = "read"
        self.assertEqual(send("admin", text="example")[0], 403)

    def test_stale_endpoint_and_revoked_role_send_no_input(self):
        endpoint = self.service.fleet.describe("x9-lab")["endpoint"]
        path = "/hub/api/bmc/x9-lab/serial"
        body = {"host": "127.0.0.1", "endpoint": endpoint, "key": "enter"}
        self.service.hub.targets["x9-lab"]["ipmi_port"] = 6623
        self.assertEqual(self.json_request("POST", path, body,
                                           {"Cookie": "session=op"})[0], 409)
        self.assertFalse(self.work.read_state().get("sol_input"))

        body["endpoint"] = self.service.fleet.describe("x9-lab")["endpoint"]
        users = self.console.USERS
        previous = users["session=op"]
        users["session=op"] = {"user": "bob", "role": "viewer"}
        self.addCleanup(lambda: users.__setitem__("session=op", previous))
        self.assertEqual(self.json_request("POST", path, body,
                                           {"Cookie": "session=op"})[0], 403)
        self.assertFalse(self.work.read_state().get("sol_input"))


class SerialReadCacheTest(GatewayCase):
    """Read-only console requests reuse one very recent SOL result instead of holding the
    exclusive BMC session open again for every click or scripted request."""

    def setUp(self):
        super().setUp()
        self.endpoint = self.service.fleet.describe("x9-lab")["endpoint"]
        self.calls = []

        def fake_call(name, args, caller=None):
            self.calls.append((name, dict(args), dict(caller or {})))
            return {"server": args["server"], "screen": f"screen {len(self.calls)}"}, []

        self.service.hub.call = fake_call

    def send(self, role="view", **fields):
        return self.json_request("POST", "/hub/api/bmc/x9-lab/serial",
                                 {"host": "127.0.0.1", "endpoint": self.endpoint, **fields},
                                 {"Cookie": "session=" + role})

    def test_repeated_reads_share_one_session_until_the_cache_expires(self):
        clock = [1000.0]
        with mock.patch.object(hub.time, "monotonic", side_effect=lambda: clock[0]):
            first = self.send()
            second = self.send()
            self.assertEqual((first[0], second[0]), (200, 200))
            self.assertEqual(first[1], second[1])
            self.assertEqual(len(self.calls), 1)
            self.assertEqual(self.calls[0][2]["access"], "read")

            # A hit does not need the exclusive console lock: an operator's session in
            # progress is not a reason to open another one, nor to fail the viewer.
            with self.service.serial_locks["x9-lab"]:
                self.assertEqual(self.send()[0], 200)
            self.assertEqual(len(self.calls), 1)

            clock[0] += getattr(hub, "SERIAL_READ_CACHE_TTL", 5.0) + 0.1
            self.assertEqual(self.send()[0], 200)
            self.assertEqual(len(self.calls), 2)

    def test_control_input_invalidates_the_read_cache(self):
        self.assertEqual(self.send()[0], 200)
        self.assertEqual(self.send()[0], 200)
        self.assertEqual(len(self.calls), 1)

        self.assertEqual(self.send("op", key="enter")[0], 200)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.calls[-1][2]["access"], "control")

        # The pre-input screen is stale once input went to the host. The next read
        # opens a fresh session rather than replaying it.
        self.assertEqual(self.send()[0], 200)
        self.assertEqual(len(self.calls), 3)

        self.assertEqual(self.send("op", text="ls")[0], 200)
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(self.send()[0], 200)
        self.assertEqual(len(self.calls), 5)
