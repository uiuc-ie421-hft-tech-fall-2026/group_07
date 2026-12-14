import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
import urllib.error
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services/kvm-hub"))
from playbook import Playbook  # noqa: E402


class Response:
    def __init__(self, value):
        self.body = io.BytesIO(json.dumps(value).encode())

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self, size):
        return self.body.read(size)


class Hub:
    targets = {}


class ImageResponse:
    def __init__(self, image=b"\xff\xd8frame"):
        self.image = image
        self.headers = self

    def get_content_type(self):
        return "image/jpeg"

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self, size):
        return self.image[:size]


class BmcHub:
    targets = {"x9": {}}

    def __init__(self):
        self.calls = []

    def call(self, name, arguments, caller):
        self.calls.append((name, arguments, caller))
        if name == "server_overview":
            return {"sensors": {"problems": [{"name": "VBAT", "unit": "V", "status": "critical"}]}}, []
        if name == "get_event_log":
            return {"events": [{"event": "VBAT low"}]}, []
        if name == "get_sensors":
            return {"sensors": [{"name": "VBAT", "unit": "V", "status": "warning"}]}, []
        raise AssertionError(name)


class PlaybookTest(unittest.TestCase):
    def test_image_inspection_requires_fresh_frame_and_keeps_bytes_out_of_state(self):
        with tempfile.TemporaryDirectory() as directory:
            class Agent:
                calls = []

                def interpret_image(self, image, mime, prompt):
                    self.calls.append((image, mime, prompt))
                    return {"text": "Debian login visible; cause unknown.", "model": "fake"}

            agent = Agent()
            playbook = Playbook(Hub(), "http://127.0.0.1:8000", directory, agent)
            with patch("playbook.urllib.request.urlopen", side_effect=lambda *a, **k:
                       Response({"power": {"state": "off"}}) if a[0].full_url.endswith("observation") else
                       Response({"state": "off", "source": "gpio_led"})):
                session = playbook.start("sid=local", "operator")
            with patch("playbook.urllib.request.urlopen", return_value=ImageResponse()):
                checked = playbook.inspect_image(session["id"], "sid=local", "operator")
            self.assertEqual(checked["image_inspection"]["status"], "observed")
            self.assertEqual(agent.calls[0][0], b"\xff\xd8frame")
            self.assertNotIn("frame", (Path(directory) / "playbook.json").read_text())
            unavailable = urllib.error.HTTPError("snapshot", 503, "unavailable", {}, None)
            with patch("playbook.urllib.request.urlopen", side_effect=unavailable):
                checked = playbook.inspect_image(session["id"], "sid=local", "operator")
            self.assertEqual(checked["image_inspection"]["status"], "unavailable")
            self.assertEqual(len(agent.calls), 1)

    def test_runs_read_only_power_check_and_survives_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            calls = []

            def open_request(request, timeout):
                calls.append((request.full_url, request.get_header("Cookie")))
                if request.full_url.endswith("observation"):
                    return Response({"power": {"state": "off"}})
                return Response({"state": "off", "source": "gpio_led"})

            playbook = Playbook(Hub(), "http://127.0.0.1:8000", directory)
            with patch("playbook.urllib.request.urlopen", side_effect=open_request):
                session = playbook.start("sid=local", "operator")
            self.assertEqual(session["state"], "observed")
            self.assertEqual(session["test"]["id"], "check_power_state")
            self.assertEqual(session["result"]["data"]["state"], "off")
            self.assertEqual(len(calls), 3)
            self.assertEqual(session["verification"]["status"], "confirmed")
            self.assertTrue(all(cookie == "sid=local" for _, cookie in calls))
            self.assertNotIn("sid=local", (Path(directory) / "playbook.json").read_text())
            restored = Playbook(Hub(), "http://127.0.0.1:8000", directory)
            self.assertEqual(restored.current()["id"], session["id"])
            self.assertEqual(restored.takeover(session["id"], "human")["state"], "taken_over")

    def test_manual_test_does_not_run_a_command(self):
        with tempfile.TemporaryDirectory() as directory:
            observation = {"power": {"state": "on"}, "memory_finding": {
                "confidence": 0.9, "evidence": ["ECC"]}}
            playbook = Playbook(Hub(), "http://127.0.0.1:8000", directory)
            with patch("playbook.urllib.request.urlopen", return_value=Response(observation)) as opened:
                session = playbook.start("sid=local", "operator")
            self.assertEqual(opened.call_count, 1)
            self.assertEqual(session["state"], "needs_operator")
            self.assertEqual(session["test"]["id"], "collect_edac")
            self.assertEqual(session["verification"]["status"], "not_run")

    def test_live_bmc_warning_runs_read_only_sensor_read(self):
        with tempfile.TemporaryDirectory() as directory:
            hub = BmcHub()
            hub.call = self._warning_call(hub)
            playbook = Playbook(hub, "http://127.0.0.1:8000", directory)
            with patch("playbook.urllib.request.urlopen",
                       side_effect=lambda *args, **kwargs: Response({"power": {"state": "on"}})):
                session = playbook.start("sid=local", "operator")
            self.assertEqual(session["test"]["id"], "read_bmc_sensors")
            self.assertEqual(session["result"]["data"]["sensors"][0]["status"], "warning")
            self.assertEqual([call[0] for call in hub.calls], ["server_overview", "get_sensors", "get_sensors"])
            self.assertEqual(session["verification"]["status"], "confirmed")
            self.assertTrue(all(call[2]["access"] == "read" for call in hub.calls))
            self.assertEqual(session["state"], "awaiting_next_test")
            self.assertEqual(session["next_test"]["id"], "read_bmc_events")

    def test_sensor_value_drift_does_not_change_a_stable_warning(self):
        with tempfile.TemporaryDirectory() as directory:
            hub = BmcHub()
            hub.call = self._warning_call(hub)
            original = hub.call
            sensor_reads = iter([2.91, 2.90])

            def call(name, arguments, caller):
                result, extra = original(name, arguments, caller)
                if name == "get_sensors":
                    result["sensors"][0]["reading"] = next(sensor_reads)
                return result, extra

            hub.call = call
            playbook = Playbook(hub, "http://127.0.0.1:8000", directory)
            with patch("playbook.urllib.request.urlopen",
                       side_effect=lambda *args, **kwargs: Response({"power": {"state": "on"}})):
                session = playbook.start("sid=local", "operator")
            self.assertEqual(session["verification"]["status"], "confirmed")
            self.assertIn("Sensor warning states", session["verification"]["detail"])

    def test_operator_runs_one_followup_and_history_survives_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            hub = BmcHub()
            hub.call = self._warning_call(hub)
            playbook = Playbook(hub, "http://127.0.0.1:8000", directory)
            with patch("playbook.urllib.request.urlopen",
                       side_effect=lambda *args, **kwargs: Response({"power": {"state": "on"}})):
                first = playbook.start("sid=local", "operator")
            with self.assertRaisesRegex(ValueError, "follow-up test changed"):
                playbook.continue_test(first["id"], "power", "sid=local", "operator")
            finished = playbook.continue_test(first["id"], "read_bmc_events", "sid=local", "operator")
            self.assertEqual(finished["state"], "observed")
            self.assertEqual([step["test"]["id"] for step in finished["steps"]],
                             ["read_bmc_sensors", "read_bmc_events"])
            self.assertEqual(finished["verification"]["status"], "confirmed")
            self.assertEqual([call[0] for call in hub.calls],
                             ["server_overview", "get_sensors", "get_sensors", "get_event_log", "get_event_log"])
            with self.assertRaisesRegex(ValueError, "not awaiting"):
                playbook.continue_test(first["id"], "read_bmc_events", "sid=local", "operator")
            restored = Playbook(hub, "http://127.0.0.1:8000", directory)
            self.assertEqual(len(restored.current()["steps"]), 2)

    def test_outcome_rechecks_first_warning_without_claiming_repair(self):
        with tempfile.TemporaryDirectory() as directory:
            hub = BmcHub()
            hub.call = self._warning_call(hub)
            playbook = Playbook(hub, "http://127.0.0.1:8000", directory)
            with patch("playbook.urllib.request.urlopen",
                       side_effect=lambda *args, **kwargs: Response({"power": {"state": "on"}})):
                first = playbook.start("sid=local", "operator")
            with self.assertRaisesRegex(ValueError, "not ready"):
                playbook.verify_outcome(first["id"], "sid=local", "operator")
            playbook.continue_test(first["id"], "read_bmc_events", "sid=local", "operator")
            checked = playbook.verify_outcome(first["id"], "sid=local", "operator")
            self.assertEqual(checked["outcome"]["status"], "unchanged")
            self.assertIn("sensor warning states are unchanged", checked["outcome"]["detail"])
            self.assertEqual(checked["outcome"]["result"]["data"]["sensors"][0]["status"], "warning")
            self.assertEqual(checked["state"], "observed")
            self.assertEqual(len(checked["steps"]), 2)
            self.assertEqual(Playbook(hub, "http://127.0.0.1:8000", directory)
                             .current()["outcome"]["status"], "unchanged")
            old_call = hub.call

            def cleared_call(name, arguments, caller):
                result, extra = old_call(name, arguments, caller)
                if name == "get_sensors":
                    result["sensors"][0]["status"] = "ok"
                return result, extra

            hub.call = cleared_call
            changed = playbook.verify_outcome(first["id"], "sid=local", "operator")
            self.assertEqual(changed["outcome"]["status"], "changed")
            self.assertIn("sensor warning states changed", changed["outcome"]["detail"])

    def test_manual_work_requires_takeover_and_persists_without_bmc_action(self):
        with tempfile.TemporaryDirectory() as directory:
            hub = BmcHub()
            hub.call = self._warning_call(hub)
            playbook = Playbook(hub, "http://127.0.0.1:8000", directory)
            with patch("playbook.urllib.request.urlopen",
                       side_effect=lambda *args, **kwargs: Response({"power": {"state": "on"}})):
                first = playbook.start("sid=local", "operator")
            playbook.continue_test(first["id"], "read_bmc_events", "sid=local", "operator")
            calls = len(hub.calls)
            with self.assertRaisesRegex(ValueError, "take over"):
                playbook.record_action(first["id"], "Checked cable", "operator")
            playbook.takeover(first["id"], "operator")
            playbook.verify_outcome(first["id"], "sid=local", "operator")
            with self.assertRaisesRegex(ValueError, "1 to 512"):
                playbook.record_action(first["id"], " ", "operator")
            saved = playbook.record_action(first["id"], " Checked cable ", "operator")
            self.assertEqual(saved["manual_actions"][0]["note"], "Checked cable")
            self.assertEqual(saved["manual_actions"][0]["status"], "operator_reported")
            self.assertNotIn("outcome", saved)
            self.assertEqual(len(hub.calls), calls + 1)
            restored = Playbook(hub, "http://127.0.0.1:8000", directory)
            self.assertEqual(restored.current()["manual_actions"], saved["manual_actions"])

    def test_followup_and_outcome_never_switch_to_a_different_bmc_target(self):
        with tempfile.TemporaryDirectory() as directory:
            hub = BmcHub()
            hub.targets = {"x9": {}}
            hub.call = self._warning_call(hub)
            playbook = Playbook(hub, "http://127.0.0.1:8000", directory)
            with patch("playbook.urllib.request.urlopen",
                       side_effect=lambda *args, **kwargs: Response({"power": {"state": "on"}})):
                first = playbook.start("sid=local", "operator")
            self.assertEqual(first["result"]["server"], "x9")
            hub.targets = {"replacement": {}}
            calls = len(hub.calls)
            with self.assertRaisesRegex(ValueError, "target is no longer configured"):
                playbook.continue_test(first["id"], "read_bmc_events", "sid=local", "operator")
            self.assertEqual(playbook.current()["state"], "awaiting_next_test")
            self.assertEqual(len(hub.calls), calls)
            # A completed session can be rechecked, but it must report the
            # missing original target instead of comparing the replacement.
            hub.targets = {"x9": {}}
            playbook.continue_test(first["id"], "read_bmc_events", "sid=local", "operator")
            hub.targets = {"replacement": {}}
            calls = len(hub.calls)
            checked = playbook.verify_outcome(first["id"], "sid=local", "operator")
            self.assertEqual(checked["outcome"]["status"], "inconclusive")
            self.assertIn("no other target was compared", checked["outcome"]["detail"])
            self.assertEqual(len(hub.calls), calls)

    def test_preview_uses_same_bmc_context_and_stale_choice_runs_nothing(self):
        with tempfile.TemporaryDirectory() as directory:
            hub = BmcHub()
            hub.call = self._warning_call(hub)
            playbook = Playbook(hub, "http://127.0.0.1:8000", directory)
            with patch("playbook.urllib.request.urlopen",
                       side_effect=lambda *args, **kwargs: Response({"power": {"state": "on"}})):
                preview = playbook.preview("sid=local", "operator")
                self.assertEqual(preview["next_test"]["id"], "read_bmc_sensors")
                with self.assertRaisesRegex(ValueError, "recommendation changed"):
                    playbook.start("sid=local", "operator", expected_test="check_power_state")
            self.assertIsNone(playbook.current())
            self.assertEqual([call[0] for call in hub.calls], ["server_overview", "server_overview"])

    def test_changed_power_reading_is_not_claimed_as_confirmed(self):
        with tempfile.TemporaryDirectory() as directory:
            readings = iter([{"state": "off", "source": "gpio_led"},
                             {"state": "unknown", "source": "gpio_led"}])

            def open_request(request, timeout):
                if request.full_url.endswith("observation"):
                    return Response({"power": {"state": "off"}})
                return Response(next(readings))

            playbook = Playbook(Hub(), "http://127.0.0.1:8000", directory)
            with patch("playbook.urllib.request.urlopen", side_effect=open_request):
                session = playbook.start("sid=local", "operator")
            self.assertEqual(session["verification"]["status"], "changed")
            self.assertEqual(session["verification"]["data"]["state"], "unknown")

    @staticmethod
    def _warning_call(hub):
        original = hub.call

        def call(name, arguments, caller):
            result, extra = original(name, arguments, caller)
            if name == "server_overview":
                result["sensors"]["problems"][0]["status"] = "warning"
            return result, extra

        return call


if __name__ == "__main__":
    unittest.main()
