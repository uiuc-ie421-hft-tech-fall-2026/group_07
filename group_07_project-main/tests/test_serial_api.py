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
