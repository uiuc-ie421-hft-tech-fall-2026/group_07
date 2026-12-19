from test_hub_gateway import GatewayCase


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
