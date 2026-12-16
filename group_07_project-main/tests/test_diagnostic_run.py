import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services/kvm-hub"))
from diagnostic_run import DiagnosticRun


class FakeHub:
    targets = {"x9": {}}

    def __init__(self):
        self.calls = []

    def call(self, tool, args, caller):
        self.calls.append((tool, args, caller))
        if tool == "get_inventory":
            raise OSError("inventory unavailable")
        return {"tool": tool}, None


class Response:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def read(self, limit):
        return json.dumps({"power": {"state": "on"}}).encode()


class DiagnosticRunTest(unittest.TestCase):
    def test_collects_only_read_tools_and_persists_partial_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            hub = FakeHub()
            runner = DiagnosticRun(hub, "http://127.0.0.1:8000", directory)
            with patch("diagnostic_run.urllib.request.urlopen", return_value=Response()):
                result = runner.run("x9", "sid=local", "operator")
            self.assertEqual(result["verification"], "recorded-evidence-only")
            self.assertEqual(result["sources"]["inventory"]["status"], "unavailable")
            self.assertEqual(result["sources"]["local"]["status"], "observed")
            self.assertEqual(result["sources"]["local"]["scope"], "hub-console-unlinked")
            self.assertEqual([call[0] for call in hub.calls],
                             ["server_overview", "get_inventory", "get_event_log"])
            self.assertTrue(all(call[2]["access"] == "read" for call in hub.calls))
            self.assertEqual(DiagnosticRun(hub, "http://127.0.0.1:8000", directory).current(), result)
            with self.assertRaisesRegex(ValueError, "configured"):
                runner.run("other", "sid=local", "operator")
            self.assertEqual(len(hub.calls), 3)

    def test_a_screen_reading_is_added_when_the_hub_has_a_reader(self):
        with tempfile.TemporaryDirectory() as directory:
            hub = FakeHub()
            hub.screen_reader = object()
            runner = DiagnosticRun(hub, "http://127.0.0.1:8000", directory)
            with patch("diagnostic_run.urllib.request.urlopen", return_value=Response()):
                result = runner.run("x9", "sid=local", "operator")
            self.assertEqual(result["sources"]["screen"], {"status": "observed", "data": {"tool": "read_screen"}})
            self.assertEqual(hub.calls[-1], ("read_screen", {"server": "x9"},
                                             {"name": "diagnostic:operator", "access": "read"}))


if __name__ == "__main__":
    unittest.main()
