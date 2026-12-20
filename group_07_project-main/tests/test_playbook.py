import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import urllib.error
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services/kvm-hub"))
from playbook import Playbook, PlaybookError, endpoint_revision  # noqa: E402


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


class LocalOnlyHub:
    """Single configured target whose BMC is unreachable so triage falls back to local observations."""

    def __init__(self, server="x9", target=None):
        self.targets = {server: dict(target or {"host": "192.0.2.10", "access": "read"})}
        self.calls = []

    def call(self, name, arguments, caller):
        self.calls.append((name, arguments, caller))
        raise RuntimeError("bmc unreachable")


class PowerBmcHub(LocalOnlyHub):
    """Selected-BMC power fixture; each server_overview consumes the next scripted state."""

    def __init__(self, states, server="x9", target=None):
        super().__init__(server=server, target=target)
        self.states = list(states)

    def call(self, name, arguments, caller):
        self.calls.append((name, arguments, caller))
        if name == "server_overview" and self.states:
            state = self.states.pop(0)
            return {"sensors": {"problems": []}, "chassis": {"power": state}}, []
        raise RuntimeError("bmc unreachable")


class MultiBmcHub:
    def __init__(self, targets):
        self.targets = {name: dict(cfg) for name, cfg in targets.items()}
        self.calls = []
        self.warning_servers = set(targets)
        self.power_states = {}
        self.on_call = None

    def call(self, name, arguments, caller):
        server = arguments["server"]
        host = (self.targets.get(server) or {}).get("host")
        self.calls.append((name, dict(arguments), dict(caller), host))
        if self.on_call:
            self.on_call(name, arguments, caller, host)
        if name == "server_overview":
            problems = ([{"name": "VBAT", "unit": "V", "status": "warning"}]
                        if server in self.warning_servers else [])
            overview = {"sensors": {"problems": problems}}
            if server in self.power_states:
                overview["chassis"] = {"power": self.power_states[server]}
            return overview, []
        if name == "get_event_log":
            return {"events": [{"event": f"{server} VBAT low"}]}, []
        if name == "get_sensors":
            return {"sensors": [{"name": "VBAT", "unit": "V", "status": "warning"}]}, []
        raise AssertionError(name)

    def calls_for(self, server):
        return [entry for entry in self.calls if entry[1].get("server") == server]

    def calls_for_host(self, host):
        return [entry for entry in self.calls if entry[3] == host]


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
            playbook = Playbook(LocalOnlyHub(), "http://127.0.0.1:8000", directory, agent)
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

            hub = PowerBmcHub(["off", "off", "off"])
            playbook = Playbook(hub, "http://127.0.0.1:8000", directory)
            with patch("playbook.urllib.request.urlopen", side_effect=open_request):
                session = playbook.start("sid=local", "operator")
            self.assertEqual(session["state"], "observed")
            self.assertEqual(session["test"]["id"], "check_power_state")
            self.assertEqual(session["result"]["data"], {"state": "off", "source": "selected-bmc"})
            self.assertEqual(session["result"]["scope"], "selected-bmc")
            self.assertEqual(session["result"]["server"], "x9")
            self.assertFalse(session["local_led_attributed_to_target"])
            self.assertEqual(len(calls), 1)
            self.assertEqual([call[0] for call in hub.calls], ["server_overview"] * 3)
            self.assertEqual(session["verification"]["status"], "confirmed")
            self.assertTrue(all(cookie == "sid=local" for _, cookie in calls))
            self.assertNotIn("sid=local", (Path(directory) / "playbook.json").read_text())
            restored = Playbook(hub, "http://127.0.0.1:8000", directory)
            self.assertEqual(restored.current()["id"], session["id"])
            self.assertEqual(restored.takeover(session["id"], "human")["state"], "taken_over")

    def test_manual_test_does_not_run_a_command(self):
        with tempfile.TemporaryDirectory() as directory:
            observation = {"power": {"state": "on"}, "memory_finding": {
                "machine_id": "target-01", "confidence": 0.9, "evidence": ["ECC"]}}
            playbook = Playbook(LocalOnlyHub(target={"host": "192.0.2.10", "access": "read",
                                                   "inventory_id": "target-01"}),
                                "http://127.0.0.1:8000", directory)
            with patch("playbook.urllib.request.urlopen", return_value=Response(observation)) as opened:
                session = playbook.start("sid=local", "operator")
            self.assertEqual(opened.call_count, 1)
            self.assertEqual(session["state"], "needs_operator")
            self.assertEqual(session["test"]["id"], "collect_edac")
            self.assertEqual(session["verification"]["status"], "not_run")

    def test_memory_finding_for_another_machine_is_not_attributed_to_the_target(self):
        with tempfile.TemporaryDirectory() as directory:
            observation = {"memory_finding": {"machine_id": "other-machine", "confidence": 0.9,
                                              "evidence": ["ECC"]}}
            playbook = Playbook(LocalOnlyHub(target={"host": "192.0.2.10", "access": "read",
                                                   "inventory_id": "target-01"}),
                                "http://127.0.0.1:8000", directory)
            with patch("playbook.urllib.request.urlopen", return_value=Response(observation)):
                preview = playbook.preview("sid=local", "operator")
            self.assertEqual(preview["hypotheses"][0]["cause"], "unknown")

    def test_selected_bmc_power_off_drives_and_answers_the_power_check(self):
        with tempfile.TemporaryDirectory() as directory:
            hub = MultiBmcHub({"lab-a": {"host": "192.0.2.1", "access": "read"}})
            hub.warning_servers.clear()
            hub.power_states["lab-a"] = "off"
            playbook = Playbook(hub, "http://127.0.0.1:8000", directory)
            with patch("playbook.urllib.request.urlopen",
                       side_effect=lambda *a, **k: Response({"power": {"state": "on", "source": "gpio_led"}})):
                preview = playbook.preview("sid=local", "operator", server="lab-a")
                self.assertEqual(preview["hypotheses"][0]["cause"], "power_path")
                self.assertEqual(preview["next_test"]["id"], "check_power_state")
                session = playbook.start("sid=local", "operator", expected_test="check_power_state",
                                         server="lab-a",
                                         endpoint_revision=preview["target"]["endpoint_revision"])
            self.assertEqual(session["result"]["data"], {"state": "off", "source": "selected-bmc"})
            self.assertEqual(session["result"]["scope"], "selected-bmc")
            self.assertEqual(session["verification"]["status"], "confirmed")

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

    def test_preview_uses_same_bmc_context_and_stale_choice_runs_no_test(self):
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
            def open_request(request, timeout):
                return Response({"power": {"state": "off"}})

            playbook = Playbook(PowerBmcHub(["off", "off", "on"]), "http://127.0.0.1:8000", directory)
            with patch("playbook.urllib.request.urlopen", side_effect=open_request):
                session = playbook.start("sid=local", "operator")
            self.assertEqual(session["verification"]["status"], "changed")
            self.assertEqual(session["verification"]["data"], {"state": "on", "source": "selected-bmc"})

    def test_unknown_power_is_not_confirmed_as_a_reading(self):
        with tempfile.TemporaryDirectory() as directory:
            def open_request(request, timeout):
                return Response({"power": {"state": "off"}})

            playbook = Playbook(PowerBmcHub(["off", "off", "unknown"]), "http://127.0.0.1:8000", directory)
            with patch("playbook.urllib.request.urlopen", side_effect=open_request):
                session = playbook.start("sid=local", "operator")
            self.assertEqual(session["result"]["data"], {"state": "off", "source": "selected-bmc"})
            self.assertEqual(session["verification"]["status"], "inconclusive")
            self.assertIn("did not report chassis power", session["verification"]["detail"])

    def test_zero_or_multiple_targets_require_explicit_selection_with_zero_bmc_calls(self):
        with tempfile.TemporaryDirectory() as directory:
            empty_hub = MultiBmcHub({})
            playbook = Playbook(empty_hub, "http://127.0.0.1:8000", directory)
            with self.assertRaises(PlaybookError) as preview_err:
                playbook.preview("sid=local", "operator")
            self.assertEqual((preview_err.exception.status, preview_err.exception.code), (409, "select_target"))
            with self.assertRaises(PlaybookError) as start_err:
                playbook.start("sid=local", "operator")
            self.assertEqual((start_err.exception.status, start_err.exception.code), (409, "select_target"))
            self.assertEqual(empty_hub.calls, [])

            two_hub = MultiBmcHub({
                "lab-a": {"host": "192.0.2.1", "access": "read"},
                "lab-b": {"host": "192.0.2.2", "access": "read"},
            })
            playbook_two = Playbook(two_hub, "http://127.0.0.1:8000", directory)
            with self.assertRaises(PlaybookError) as two_preview:
                playbook_two.preview("sid=local", "operator")
            self.assertEqual((two_preview.exception.status, two_preview.exception.code), (409, "select_target"))
            with self.assertRaises(PlaybookError) as two_start:
                playbook_two.start("sid=local", "operator")
            self.assertEqual((two_start.exception.status, two_start.exception.code), (409, "select_target"))
            with self.assertRaises(PlaybookError) as missing_err:
                playbook_two.preview("sid=local", "operator", server="gone")
            self.assertEqual((missing_err.exception.status, missing_err.exception.code), (404, "target_missing"))
            self.assertEqual(two_hub.calls, [])

    def test_two_bmcs_explicit_selection_isolates_calls_and_excludes_secrets_from_revision(self):
        with tempfile.TemporaryDirectory() as directory:
            hub = MultiBmcHub({
                "lab-a": {"host": "192.0.2.1", "user": "ADMIN", "password": "secret-a", "access": "read"},
                "lab-b": {"host": "192.0.2.2", "user": "ADMIN", "password": "secret-b", "access": "control",
                          "inventory_id": "inv-b", "vmedia_password": "vm-secret"},
            })
            rev_before_pw_rotate = endpoint_revision(hub.targets["lab-b"])
            hub.targets["lab-b"]["password"] = "rotated-secret-b"
            self.assertEqual(endpoint_revision(hub.targets["lab-b"]), rev_before_pw_rotate)
            self.assertNotIn("secret", rev_before_pw_rotate)

            playbook = Playbook(hub, "http://127.0.0.1:8000", directory)
            with patch("playbook.urllib.request.urlopen",
                       side_effect=lambda *a, **k: Response({"power": {"state": "on"}})):
                preview = playbook.preview("sid=local", "operator", server="lab-b")
                self.assertEqual(preview["target"], {
                    "server": "lab-b",
                    "inventory_id": "inv-b",
                    "endpoint_revision": rev_before_pw_rotate,
                })
                self.assertEqual(preview["expected_test"], "read_bmc_sensors")
                self.assertEqual(preview["evidence_scope"], ["selected-bmc", "hub-console-unlinked"])
                self.assertFalse(preview["local_led_attributed_to_target"])

                started = playbook.start(
                    "sid=local", "operator",
                    expected_test=preview["expected_test"],
                    server="lab-b",
                    endpoint_revision=preview["target"]["endpoint_revision"],
                )
            self.assertEqual(started["target"]["server"], "lab-b")
            self.assertEqual(started["state"], "awaiting_next_test")

            continued = playbook.continue_test(
                started["id"], "read_bmc_events", "sid=local", "operator",
                server="lab-b", endpoint_revision=rev_before_pw_rotate,
            )
            self.assertEqual(continued["state"], "observed")
            verified = playbook.verify_outcome(
                started["id"], "sid=local", "operator",
                server="lab-b", endpoint_revision=rev_before_pw_rotate,
            )
            self.assertEqual(verified["outcome"]["status"], "unchanged")
            self.assertEqual(len(hub.calls_for("lab-a")), 0)
            self.assertEqual([entry[0] for entry in hub.calls_for("lab-b")], [
                "server_overview", "server_overview",
                "get_sensors", "get_sensors",
                "get_event_log", "get_event_log",
                "get_sensors",
            ])
            persisted = (Path(directory) / "playbook.json").read_text()
            self.assertNotIn("rotated-secret-b", persisted)
            self.assertNotIn("vm-secret", persisted)

    def test_endpoint_drift_between_preview_and_start_returns_preview_stale_with_zero_bmc_calls(self):
        with tempfile.TemporaryDirectory() as directory:
            hub = MultiBmcHub({
                "lab-a": {"host": "192.0.2.1", "access": "read"},
            })
            playbook = Playbook(hub, "http://127.0.0.1:8000", directory)
            with patch("playbook.urllib.request.urlopen",
                       side_effect=lambda *a, **k: Response({"power": {"state": "on"}})):
                preview = playbook.preview("sid=local", "operator", server="lab-a")
                calls_after_preview = len(hub.calls)
                hub.targets["lab-a"]["host"] = "192.0.2.99"
                with self.assertRaises(PlaybookError) as stale:
                    playbook.start(
                        "sid=local", "operator",
                        expected_test=preview["expected_test"],
                        server="lab-a",
                        endpoint_revision=preview["target"]["endpoint_revision"],
                    )
            self.assertEqual((stale.exception.status, stale.exception.code), (409, "preview_stale"))
            self.assertEqual(len(hub.calls), calls_after_preview)
            self.assertIsNone(playbook.current())

            # Access policy change also changes endpoint_revision.
            hub.targets["lab-a"]["host"] = "192.0.2.1"
            hub.targets["lab-a"]["access"] = "control"
            with patch("playbook.urllib.request.urlopen",
                       side_effect=lambda *a, **k: Response({"power": {"state": "on"}})):
                with self.assertRaises(PlaybookError) as access_drift:
                    playbook.start(
                        "sid=local", "operator",
                        expected_test=preview["expected_test"],
                        server="lab-a",
                        endpoint_revision=preview["target"]["endpoint_revision"],
                    )
            self.assertEqual((access_drift.exception.status, access_drift.exception.code), (409, "preview_stale"))
            self.assertEqual(len(hub.calls), calls_after_preview)

    def test_unlinked_local_power_led_is_never_attributed_to_selected_bmc_target(self):
        with tempfile.TemporaryDirectory() as directory:
            hub = MultiBmcHub({
                "lab-a": {"host": "192.0.2.1", "access": "read"},
            })
            playbook = Playbook(hub, "http://127.0.0.1:8000", directory)
            with patch("playbook.urllib.request.urlopen",
                       side_effect=lambda *a, **k: Response({"power": {"state": "off", "source": "gpio_led"}})):
                preview = playbook.preview("sid=local", "operator", server="lab-a")
            self.assertEqual(preview["target"]["server"], "lab-a")
            self.assertIsNone(preview["target"]["inventory_id"])
            self.assertFalse(preview["local_led_attributed_to_target"])
            self.assertEqual(preview["local_evidence_scope"], "hub-console-unlinked")
            # Sensor warning on selected BMC is not masked by an unlinked hub LED reading off.
            self.assertEqual(preview["next_test"]["id"], "read_bmc_sensors")

            # Even without sensor warnings, unlinked LED off is not attributed as target power_path.
            hub.warning_servers.clear()
            with patch("playbook.urllib.request.urlopen",
                       side_effect=lambda *a, **k: Response({"power": {"state": "off", "source": "gpio_led"}})):
                quiet_preview = playbook.preview("sid=local", "operator", server="lab-a")
            self.assertFalse(quiet_preview["local_led_attributed_to_target"])
            self.assertEqual(quiet_preview["hypotheses"][0]["cause"], "unknown")

    def test_followup_image_inspection_and_verify_refuse_target_switch_and_in_place_replacement(self):
        with tempfile.TemporaryDirectory() as directory:
            class Agent:
                def __init__(self):
                    self.calls = 0

                def interpret_image(self, image, mime, prompt):
                    self.calls += 1
                    return {"text": "frame", "model": "fake"}

            hub = MultiBmcHub({
                "lab-a": {"host": "192.0.2.1", "access": "read"},
                "lab-b": {"host": "192.0.2.2", "access": "read"},
            })
            agent = Agent()
            playbook = Playbook(hub, "http://127.0.0.1:8000", directory, agent)
            rev_a1 = endpoint_revision(hub.targets["lab-a"])
            rev_b1 = endpoint_revision(hub.targets["lab-b"])
            with patch("playbook.urllib.request.urlopen",
                       side_effect=lambda *a, **k: Response({"power": {"state": "on"}})):
                session = playbook.start("sid=local", "operator", expected_test="read_bmc_sensors",
                                         server="lab-a", endpoint_revision=rev_a1)
            calls_after_start = len(hub.calls)

            # Follow-up cannot switch to lab-b.
            with self.assertRaises(PlaybookError) as switch_err:
                playbook.continue_test(session["id"], "read_bmc_events", "sid=local", "operator",
                                       server="lab-b", endpoint_revision=rev_b1)
            self.assertEqual((switch_err.exception.status, switch_err.exception.code), (409, "target_changed"))
            self.assertEqual(len(hub.calls), calls_after_start)

            # In-place replacement of lab-a's host invalidates follow-up and image inspection.
            hub.targets["lab-a"]["host"] = "192.0.2.99"
            with self.assertRaises(PlaybookError) as replace_err:
                playbook.continue_test(session["id"], "read_bmc_events", "sid=local", "operator")
            self.assertEqual((replace_err.exception.status, replace_err.exception.code), (409, "target_changed"))
            self.assertEqual(playbook.current()["state"], "awaiting_next_test")
            self.assertEqual(len(hub.calls_for_host("192.0.2.99")), 0)

            with patch("playbook.urllib.request.urlopen", return_value=ImageResponse()) as snap:
                with self.assertRaises(PlaybookError) as img_err:
                    playbook.inspect_image(session["id"], "sid=local", "operator")
            self.assertEqual((img_err.exception.status, img_err.exception.code), (409, "target_changed"))
            self.assertEqual(snap.call_count, 0)
            self.assertEqual(agent.calls, 0)

            # Restore lab-a, complete step 2, then replace lab-a before verify_outcome.
            hub.targets["lab-a"]["host"] = "192.0.2.1"
            playbook.continue_test(session["id"], "read_bmc_events", "sid=local", "operator",
                                   server="lab-a", endpoint_revision=rev_a1)
            with self.assertRaises(PlaybookError) as verify_switch:
                playbook.verify_outcome(session["id"], "sid=local", "operator", server="lab-b")
            self.assertEqual((verify_switch.exception.status, verify_switch.exception.code), (409, "target_changed"))

            hub.targets["lab-a"]["host"] = "192.0.2.99"
            calls_before_verify = len(hub.calls)
            checked = playbook.verify_outcome(session["id"], "sid=local", "operator")
            self.assertEqual(checked["outcome"]["status"], "inconclusive")
            self.assertEqual(checked["outcome"]["reason"], "target_changed")
            self.assertIn("no other target was compared", checked["outcome"]["detail"])
            self.assertEqual(len(hub.calls), calls_before_verify)
            self.assertEqual(len(hub.calls_for_host("192.0.2.99")), 0)
            self.assertEqual(len(hub.calls_for("lab-b")), 0)

    def test_paused_read_on_replaced_a_while_switching_to_b_never_appends_to_b_or_calls_replacement(self):
        with tempfile.TemporaryDirectory() as directory:
            hub = MultiBmcHub({
                "lab-a": {"host": "192.0.2.1", "access": "read"},
                "lab-b": {"host": "192.0.2.2", "access": "read"},
            })
            entered_a = threading.Event()
            release_a = threading.Event()

            def on_call(name, arguments, caller, host):
                if name == "get_sensors" and arguments["server"] == "lab-a" and host == "192.0.2.1":
                    entered_a.set()
                    self.assertTrue(release_a.wait(timeout=5))

            hub.on_call = on_call
            playbook = Playbook(hub, "http://127.0.0.1:8000", directory)
            rev_a1 = endpoint_revision(hub.targets["lab-a"])
            rev_b1 = endpoint_revision(hub.targets["lab-b"])
            thread_out = {}

            def run_a():
                with patch("playbook.urllib.request.urlopen",
                           side_effect=lambda *a, **k: Response({"power": {"state": "on"}})):
                    thread_out["session"] = playbook.start(
                        "sid=local", "operator-a", expected_test="read_bmc_sensors",
                        server="lab-a", endpoint_revision=rev_a1,
                    )

            worker = threading.Thread(target=run_a)
            worker.start()
            self.assertTrue(entered_a.wait(timeout=5))
            session_a_id = playbook.current()["id"]

            # Replace A's endpoint, take over A, and start a fresh session on B while A's read is still paused.
            hub.targets["lab-a"]["host"] = "192.0.2.99"
            playbook.takeover(session_a_id, "operator-b")
            with patch("playbook.urllib.request.urlopen",
                       side_effect=lambda *a, **k: Response({"power": {"state": "on"}})):
                session_b = playbook.start(
                    "sid=local", "operator-b", expected_test="read_bmc_sensors",
                    server="lab-b", endpoint_revision=rev_b1,
                )
            calls_b_after_start = len(hub.calls_for("lab-b"))

            # Finish the paused read of A.
            release_a.set()
            worker.join(timeout=5)
            self.assertFalse(worker.is_alive())

            # Zero calls to replacement A, zero extra calls to B, and no A result appended to B.
            self.assertEqual(len(hub.calls_for_host("192.0.2.99")), 0)
            self.assertEqual(len(hub.calls_for("lab-b")), calls_b_after_start)
            self.assertEqual(thread_out["session"]["state"], "superseded")
            current = playbook.current()
            self.assertEqual(current["id"], session_b["id"])
            self.assertEqual(current["target"]["server"], "lab-b")
            self.assertEqual(len(current["steps"]), 1)
            self.assertEqual(current["steps"][0]["result"]["server"], "lab-b")

            # The valid unchanged session on B continues cleanly.
            finished_b = playbook.continue_test(
                session_b["id"], "read_bmc_events", "sid=local", "operator-b",
                server="lab-b", endpoint_revision=rev_b1,
            )
            self.assertEqual(finished_b["state"], "observed")
            self.assertEqual([step["result"]["server"] for step in finished_b["steps"]], ["lab-b", "lab-b"])

    def test_paused_read_on_replaced_a_without_takeover_skips_verification_on_replacement(self):
        with tempfile.TemporaryDirectory() as directory:
            hub = MultiBmcHub({
                "lab-a": {"host": "192.0.2.1", "access": "read"},
            })
            entered_a = threading.Event()
            release_a = threading.Event()

            def on_call(name, arguments, caller, host):
                if name == "get_sensors" and host == "192.0.2.1":
                    entered_a.set()
                    self.assertTrue(release_a.wait(timeout=5))

            hub.on_call = on_call
            playbook = Playbook(hub, "http://127.0.0.1:8000", directory)
            rev_a1 = endpoint_revision(hub.targets["lab-a"])
            result_box = {}

            def run_a():
                with patch("playbook.urllib.request.urlopen",
                           side_effect=lambda *a, **k: Response({"power": {"state": "on"}})):
                    result_box["session"] = playbook.start(
                        "sid=local", "operator", expected_test="read_bmc_sensors",
                        server="lab-a", endpoint_revision=rev_a1,
                    )

            worker = threading.Thread(target=run_a)
            worker.start()
            self.assertTrue(entered_a.wait(timeout=5))
            hub.targets["lab-a"]["host"] = "192.0.2.99"
            release_a.set()
            worker.join(timeout=5)

            session = result_box["session"]
            self.assertEqual(len(hub.calls_for_host("192.0.2.99")), 0)
            self.assertEqual(session["verification"]["status"], "inconclusive")
            self.assertEqual(session["verification"]["reason"], "target_changed")
            self.assertIsNone(session["next_test"])
            self.assertEqual(session["state"], "needs_operator")
            self.assertEqual(session["stop_reason"], "target_changed")

    def test_legacy_session_without_bound_target_never_infers_host_from_current_list(self):
        with tempfile.TemporaryDirectory() as directory:
            legacy = {
                "id": "p-legacy",
                "state": "awaiting_next_test",
                "test": {"id": "read_bmc_sensors", "method": "GET", "path": "/api/bmc/sensors"},
                "result": {"status": "observed", "data": {"sensors": []}},
                "steps": [{"test": {"id": "read_bmc_sensors", "method": "GET", "path": "/api/bmc/sensors"},
                           "result": {"status": "observed", "data": {"sensors": []}}}],
                "next_test": {"id": "read_bmc_events", "method": "GET", "path": "/api/bmc/events"},
            }
            (Path(directory) / "playbook.json").write_text(json.dumps(legacy))
            hub = MultiBmcHub({"x9": {"host": "192.0.2.1", "access": "read"}})
            playbook = Playbook(hub, "http://127.0.0.1:8000", directory)
            with self.assertRaises(PlaybookError) as cont_err:
                playbook.continue_test("p-legacy", "read_bmc_events", "sid=local", "operator")
            self.assertEqual((cont_err.exception.status, cont_err.exception.code), (409, "target_changed"))
            with self.assertRaises(PlaybookError) as img_err:
                playbook.inspect_image("p-legacy", "sid=local", "operator")
            self.assertEqual((img_err.exception.status, img_err.exception.code), (409, "target_changed"))
            legacy["state"] = "observed"
            (Path(directory) / "playbook.json").write_text(json.dumps(legacy))
            playbook_obs = Playbook(hub, "http://127.0.0.1:8000", directory)
            with self.assertRaises(PlaybookError) as verify_err:
                playbook_obs.verify_outcome("p-legacy", "sid=local", "operator")
            self.assertEqual((verify_err.exception.status, verify_err.exception.code), (409, "target_changed"))
            self.assertEqual(hub.calls, [])

    @staticmethod
    def _warning_call(hub):
        original = hub.call

        def call(name, arguments, caller):
            result, extra = original(name, arguments, caller)
            if name == "server_overview":
                result["sensors"]["problems"][0]["status"] = "warning"
            return result, extra

        return call



    def test_cmos_proposal_binds_target_mapping_and_fresh_off_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            hub = MultiBmcHub({"lab-a": {"host": "192.0.2.1", "access": "read"}})
            hub.warning_servers.clear()
            hub.power_states["lab-a"] = "off"
            (Path(directory) / "racks.json").write_text(json.dumps({
                "version": 3, "updated": None, "updated_by": None,
                "racks": [{"name": "rack-1", "height": 12,
                           "items": [{"server": "lab-a", "bottom": 2, "height": 2, "console": True}]}]}))
            playbook = Playbook(hub, "http://127.0.0.1:8000", directory)
            answer = playbook.cmos_proposal("sid=local", "operator", server="lab-a")
            self.assertEqual(answer["status"], "proposal")
            proposal = answer["proposal"]
            self.assertEqual(proposal["server"], "lab-a")
            self.assertEqual(proposal["controller_machine"], "lab-a")
            self.assertEqual(proposal["mapping_revision"], answer["endpoint_revision"])
            self.assertEqual(proposal["layout_version"], 3)
            self.assertEqual(proposal["power_state"], "off")
            self.assertTrue(proposal["sampled_at"])
            self.assertIn("manual", proposal["manual_recovery"])
            # Nothing in the proposal may actuate or be reused as proof of consent.
            blob = json.dumps(answer).lower()
            self.assertNotIn("token", blob)
            self.assertNotIn("confirm", blob)
            self.assertFalse((Path(directory) / "playbook.json").exists(),
                             "an inert proposal must not persist playbook state")

    def test_cmos_proposal_denies_unmapped_wrong_machine_on_and_unknown_power(self):
        with tempfile.TemporaryDirectory() as directory:
            hub = MultiBmcHub({"lab-a": {"host": "192.0.2.1", "access": "read"},
                               "lab-b": {"host": "192.0.2.2", "access": "read"}})
            hub.warning_servers.clear()
            hub.power_states.update({"lab-a": "off", "lab-b": "off"})
            playbook = Playbook(hub, "http://127.0.0.1:8000", directory)

            # No layout at all: the mapping is unknown, and unknown mapping never acts.
            answer = playbook.cmos_proposal("sid=local", "operator", server="lab-a")
            self.assertEqual((answer["status"], answer["reason"]), ("denied", "unmapped"))

            # The pins reach a different machine: lab-a must not be proposed.
            (Path(directory) / "racks.json").write_text(json.dumps({
                "version": 4, "updated": None, "updated_by": None,
                "racks": [{"name": "rack-1", "height": 12,
                           "items": [{"server": "lab-b", "bottom": 2, "height": 2, "console": True}]}]}))
            answer = playbook.cmos_proposal("sid=local", "operator", server="lab-a")
            self.assertEqual((answer["status"], answer["reason"]), ("denied", "unmapped"))
            self.assertIn("lab-b", answer["detail"])
            # ...while lab-b, the machine actually reached, is fine.
            answer = playbook.cmos_proposal("sid=local", "operator", server="lab-b")
            self.assertEqual(answer["status"], "proposal")

            # Power on: refused however well mapped.
            hub.power_states["lab-b"] = "on"
            answer = playbook.cmos_proposal("sid=local", "operator", server="lab-b")
            self.assertEqual((answer["status"], answer["reason"]), ("denied", "power_not_off"))
            self.assertEqual(answer["power_state"], "on")

            # Power unreadable: refused, never assumed off.
            del hub.power_states["lab-b"]
            answer = playbook.cmos_proposal("sid=local", "operator", server="lab-b")
            self.assertEqual((answer["status"], answer["reason"]), ("denied", "power_unknown"))

    def test_cmos_proposal_reflects_mapping_changes_immediately_and_stale_revision_refuses(self):
        with tempfile.TemporaryDirectory() as directory:
            hub = MultiBmcHub({"lab-a": {"host": "192.0.2.1", "access": "read"}})
            hub.warning_servers.clear()
            hub.power_states["lab-a"] = "off"
            layout = {"version": 3, "updated": None, "updated_by": None,
                      "racks": [{"name": "rack-1", "height": 12,
                                 "items": [{"server": "lab-a", "bottom": 2, "height": 2, "console": True}]}]}
            (Path(directory) / "racks.json").write_text(json.dumps(layout))
            playbook = Playbook(hub, "http://127.0.0.1:8000", directory)
            first = playbook.cmos_proposal("sid=local", "operator", server="lab-a")
            self.assertEqual(first["status"], "proposal")
            # The layout is reassigned away: the very next call is obsolete-aware, nothing cached.
            layout["racks"][0]["items"] = []
            layout["version"] = 4
            (Path(directory) / "racks.json").write_text(json.dumps(layout))
            answer = playbook.cmos_proposal("sid=local", "operator", server="lab-a")
            self.assertEqual((answer["status"], answer["reason"]), ("denied", "unmapped"))
            # A caller carrying an old endpoint revision is refused before any evidence is read.
            with self.assertRaises(PlaybookError) as raised:
                playbook.cmos_proposal("sid=local", "operator", server="lab-a",
                                       endpoint_revision="0" * 24)
            self.assertEqual(raised.exception.code, "preview_stale")
            with self.assertRaises(PlaybookError) as raised:
                playbook.cmos_proposal("sid=local", "operator", server="no-such-machine")
            self.assertEqual(raised.exception.code, "target_missing")


if __name__ == "__main__":
    unittest.main()
