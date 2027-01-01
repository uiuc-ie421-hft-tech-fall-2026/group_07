"""Operator-assigned custom fan labels (services/kvm-hub/fan_labels.py) and /hub/api/fan-labels."""

import errno
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/kvm-mcp"))
sys.path.insert(0, str(ROOT / "services/kvm-hub"))

import fan_labels  # noqa: E402
from test_hub_gateway import GatewayCase  # noqa: E402


class FanLabelStoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.store = fan_labels.FanLabelStore(self.dir.name, clock=lambda: 0)

    def test_set_persist_reload_and_clear(self):
        self.assertEqual(self.store.get("@bmc")["labels"], {})
        view, key, clean = self.store.set_label("@bmc", " FAN1 ", "  Front\n intake  ", "bob")
        self.assertEqual((key, clean), ("FAN1", "Front intake"))
        self.assertEqual(view["labels"], {"FAN1": "Front intake"})
        self.assertEqual(view["updated_by"], "bob")

        # Persists across a fresh store instance (restart) and leaves no temp file.
        reloaded = fan_labels.FanLabelStore(self.dir.name, clock=lambda: 10)
        self.assertEqual(reloaded.get("@bmc")["labels"], {"FAN1": "Front intake"})
        self.assertEqual(list(Path(self.dir.name).glob("*.tmp")), [])

        # Clearing with empty string or None removes the label and tidies the empty server map.
        cleared, _, cleared_label = reloaded.set_label("@bmc", "FAN1", "", "alice")
        self.assertEqual((cleared["labels"], cleared_label), ({}, ""))
        self.assertFalse(reloaded.has_server("@bmc"))
        reloaded.set_label("x9-lab", "FANA", "Rear exhaust", "bob")
        reloaded.set_label("x9-lab", "FANA", None, "bob")
        self.assertEqual(reloaded.get("x9-lab")["labels"], {})

    def test_malformed_or_odd_file_is_tolerated(self):
        path = Path(self.dir.name) / fan_labels.FILE_NAME
        for text in ("{not json", "[]", '{"servers": []}', '{"servers": {"@bmc": {"FAN1": 123}}}'):
            with self.subTest(text=text):
                path.write_text(text, encoding="utf-8")
                self.assertEqual(self.store.get("@bmc")["labels"], {})

    def test_a_file_that_cannot_be_read_is_never_saved_over(self):
        self.store.set_label("x9-lab", "FAN1", "CPU intake", "alice")
        path = Path(self.dir.name) / fan_labels.FILE_NAME
        good = path.read_bytes()
        with mock.patch.object(Path, "read_text", side_effect=OSError(errno.EIO, "Input/output error")):
            with self.assertRaisesRegex(Exception, "cannot be read"):
                self.store.set_label("x10-lab", "FAN2", "PSU side", "bob")
        self.assertEqual(path.read_bytes(), good)
        for damaged in (good[:-10], b"[]", b'{"servers": []}', b"\xff\xfe", b"[" * 100000):
            with self.subTest(damaged=damaged[:20]):
                path.write_bytes(damaged)
                self.assertEqual(self.store.get("x9-lab")["labels"], {})
                with self.assertRaisesRegex(Exception, "cannot be read"):
                    self.store.set_label("x10-lab", "FAN2", "PSU side", "bob")
                self.assertEqual(path.read_bytes(), damaged)

    def test_validation_rejects_invalid_inputs_and_preserves_plain_text(self):
        for server in ("", "bad server", "../x9", 123):
            with self.subTest(server=server):
                with self.assertRaises(ValueError):
                    self.store.set_label(server, "FAN1", "ok", "bob")
        for fan in ("", "   ", "FAN\x001", "F" * (fan_labels.MAX_FAN_KEY + 1), None):
            with self.subTest(fan=fan):
                with self.assertRaises(ValueError):
                    self.store.set_label("@bmc", fan, "ok", "bob")
        for label in ("a" * (fan_labels.MAX_LABEL + 1), "bad\x00label", 42, True, ["x"]):
            with self.subTest(label=label):
                with self.assertRaises(ValueError):
                    self.store.set_label("@bmc", "FAN1", label, "bob")
        self.assertFalse((Path(self.dir.name) / fan_labels.FILE_NAME).exists())

        # HTML-like strings are stored verbatim as plain text; the UI renders them with textContent.
        payload = "<img src=x onerror=alert(1)>"
        view, _, clean = self.store.set_label("@bmc", "FAN2", payload, "bob")
        self.assertEqual((clean, view["labels"]["FAN2"]), (payload, payload))

    def test_per_server_fan_limit_is_enforced(self):
        for index in range(fan_labels.MAX_FANS_PER_SERVER):
            self.store.set_label("@bmc", f"FAN{index}", f"Label {index}", "bob")
        with self.assertRaises(ValueError):
            self.store.set_label("@bmc", "OVERFLOW", "One too many", "bob")


class FanLabelsApiTest(GatewayCase):
    ADMIN = {"Cookie": "session=admin"}
    OPERATOR = {"Cookie": "session=op"}
    VIEWER = {"Cookie": "session=view"}

    def test_anonymous_is_401_and_viewer_is_read_only(self):
        self.assertEqual(self.json_request("GET", "/hub/api/fan-labels")[0], 401)
        self.assertEqual(self.json_request("PUT", "/hub/api/fan-labels", {"fan": "FAN1", "label": "Intake"})[0], 401)

        for headers, can_edit in ((self.VIEWER, False), (self.OPERATOR, True), (self.ADMIN, True)):
            status, body = self.json_request("GET", "/hub/api/fan-labels", headers=headers)
            self.assertEqual((status, body["server"], body["labels"], body["can_edit"]), (200, "@bmc", {}, can_edit))

        status, body = self.json_request("PUT", "/hub/api/fan-labels",
                                         {"server": "@bmc", "fan": "FAN1", "label": "Intake"}, self.VIEWER)
        self.assertEqual((status, body), (403, {"error": "operator role required"}))
        self.assertFalse((self.temp / "agent" / fan_labels.FILE_NAME).exists())

    def test_operator_and_admin_set_persist_and_clear_with_audit(self):
        status, body = self.json_request(
            "PUT", "/hub/api/fan-labels",
            {"server": "@bmc", "fan": "FAN1", "label": "Front intake"},
            self.OPERATOR,
        )
        self.assertEqual((status, body["server"], body["labels"], body["can_edit"]),
                         (200, "@bmc", {"FAN1": "Front intake"}, True))

        # Viewer reads updated label back read-only.
        status, viewer_body = self.json_request("GET", "/hub/api/fan-labels?server=%40bmc", headers=self.VIEWER)
        self.assertEqual((status, viewer_body["labels"], viewer_body["can_edit"]),
                         (200, {"FAN1": "Front intake"}, False))

        # Server-scoped labels stay isolated from @bmc.
        status, body = self.json_request(
            "PUT", "/hub/api/fan-labels",
            {"server": "x9-lab", "fan": "FAN4", "label": "Drive bay"},
            self.ADMIN,
        )
        self.assertEqual((status, body["labels"]), (200, {"FAN4": "Drive bay"}))
        self.assertEqual(self.json_request("GET", "/hub/api/fan-labels?server=%40bmc", headers=self.ADMIN)[1]["labels"],
                         {"FAN1": "Front intake"})

        # Clearing an existing label succeeds and is audited.
        status, body = self.json_request(
            "PUT", "/hub/api/fan-labels",
            {"server": "@bmc", "fan": "FAN1", "label": ""},
            self.OPERATOR,
        )
        self.assertEqual((status, body["labels"]), (200, {}))
        audit = [json.loads(line) for line in self.work.audit.read_text().splitlines()]
        self.assertEqual((audit[-1]["tool"], audit[-1]["arguments"]),
                         ("fan_labels", {"server": "@bmc", "fan": "FAN1", "label": ""}))

    def test_clearing_removed_server_label_is_allowed_while_setting_unknown_is_404(self):
        self.service.fan_labels.set_label("retired-box", "FAN2", "Old label", "bob")
        status, body = self.json_request("GET", "/hub/api/fan-labels?server=retired-box", headers=self.VIEWER)
        self.assertEqual((status, body["labels"]), (200, {"FAN2": "Old label"}))

        status, _ = self.json_request("PUT", "/hub/api/fan-labels",
                                      {"server": "retired-box", "fan": "FAN3", "label": "Nope"}, self.OPERATOR)
        self.assertEqual(status, 404)

        status, body = self.json_request("PUT", "/hub/api/fan-labels",
                                         {"server": "retired-box", "fan": "FAN2", "label": ""}, self.OPERATOR)
        self.assertEqual((status, body["labels"]), (200, {}))

    def test_save_over_a_damaged_file_is_refused_with_the_reason(self):
        path = self.temp / "agent" / fan_labels.FILE_NAME
        path.parent.mkdir(exist_ok=True)
        path.write_text("{not json", encoding="utf-8")
        status, body = self.json_request("PUT", "/hub/api/fan-labels", {"fan": "FAN1", "label": "Intake"},
                                         self.OPERATOR)
        self.assertEqual(status, 503)
        self.assertIn("Label not saved", body["error"])
        self.assertEqual(path.read_text(encoding="utf-8"), "{not json")
        status, body = self.json_request("GET", "/hub/api/fan-labels", headers=self.VIEWER)
        self.assertEqual((status, body["labels"]), (200, {}))

    def test_invalid_requests_are_rejected(self):
        for query in ("?server=", "?server=a&server=b", "?extra=1", "?server=../bad"):
            with self.subTest(query=query):
                self.assertEqual(self.json_request("GET", f"/hub/api/fan-labels{query}", headers=self.VIEWER)[0], 400)
        self.assertEqual(self.json_request("GET", "/hub/api/fan-labels?server=missing", headers=self.VIEWER)[0], 404)
        for body in ({}, {"fan": "FAN1"}, {"label": "Intake"},
                     {"fan": "FAN1", "label": "x" * 65},
                     {"fan": "FAN1", "label": "ok", "extra": True}):
            with self.subTest(body=body):
                self.assertEqual(self.json_request("PUT", "/hub/api/fan-labels", body, self.OPERATOR)[0], 400)
        self.assertEqual(self.json_request("PUT", "/hub/api/fan-labels",
                                           {"server": "missing", "fan": "FAN1", "label": "ok"}, self.OPERATOR)[0], 404)
        self.assertEqual(self.json_request("POST", "/hub/api/fan-labels", {}, self.OPERATOR)[0], 405)


if __name__ == "__main__":
    unittest.main()
