"""Live agent observations contain only measured, read-only signals."""

import json
import os
from pathlib import Path
import tempfile
import time
import unittest

from server_fixture import ServerFixture


class AgentObservationTest(unittest.TestCase):
    def test_live_power_and_video_signals(self):
        with tempfile.TemporaryDirectory() as directory:
            heartbeat = Path(directory) / "last_frame"
            gadget = Path(directory) / "gadget"
            udcs = Path(directory) / "udc"
            devices = Path(directory) / "dev"
            gadget.mkdir()
            udcs.mkdir()
            devices.mkdir()
            server = ServerFixture(extra_env={
                "KVM_FRAME_HEARTBEAT": str(heartbeat),
                "KVM_MEMORY_FINDINGS_PATH": str(Path(directory) / "memory.jsonl"),
                "KVM_USB_GADGET_ROOT": str(gadget),
                "KVM_UDC_ROOT": str(udcs),
                "KVM_DEV_ROOT": str(devices),
                "KVM_CAPTURE_MODE": "",
                "KVM_CAPTURE_HUB_ENV": str(Path(directory) / "missing-capture.env"),
            }).start()
            self.addCleanup(server.stop)

            def observation():
                status, headers, body = server.request("/api/agent/observation")
                self.assertEqual(status, 200)
                self.assertEqual(headers.get("Cache-Control"), "no-store")
                return json.loads(body)

            missing = observation()
            self.assertIn(missing["power"]["state"], ("on", "off", "unknown"))
            self.assertIsInstance(missing["observed_at_unix_ms"], int)
            missing_video = missing["video_health"]
            self.assertEqual(missing_video["ok"], False)
            self.assertIsNone(missing_video["last_frame_age_s"])
            self.assertEqual(missing_video["capture_mode"], "unknown")
            self.assertEqual(missing_video["capture_mode_state"], "missing")
            self.assertEqual(missing_video["frame_freshness"], "missing")
            self.assertNotIn("bmc_health", missing)
            self.assertIsNone(missing["memory_finding"])
            input_status = missing["input"]
            self.assertEqual((input_status["transport"], input_status["ready"]), ("gadget", False))
            evidence = input_status["evidence"]
            self.assertEqual(evidence["configured_binding"],
                             {"state": "unconfigured", "controller_available": False})
            self.assertEqual(evidence["host_attachment"]["state"], "unavailable")
            self.assertIs(evidence["transport_ready"], False)
            self.assertEqual(evidence["target_effect"], {"keystroke": "unobserved", "evidence": None})

            heartbeat.touch()
            fresh = observation()
            self.assertTrue(fresh["video_health"]["ok"])
            self.assertLess(fresh["video_health"]["last_frame_age_s"], 2.5)

            old = time.time() - 10
            os.utime(heartbeat, (old, old))
            stale = observation()
            self.assertFalse(stale["video_health"]["ok"])
            self.assertGreater(stale["video_health"]["last_frame_age_s"], 2.5)

            finding = {"machine_id": "target-01", "slot_label": "A2",
                       "evidence": ["rescue-edac: mc0/dimm0 uncorrected=1"],
                       "actionable": [], "confidence": 0.8}
            status, _, _ = server.request("/api/diagnostics/memory", "POST", finding)
            self.assertEqual(status, 201)
            recorded = observation()["memory_finding"]
            self.assertEqual(recorded["slot_label"], "A2")
            self.assertEqual(recorded["confidence"], 0.8)
            self.assertIn("recorded_at", recorded)
            self.assertIn("recorded_by", recorded)
            self.assertIn("video_health", observation())

            status, _, _ = server.request("/api/agent/observation", "POST", {})
            self.assertEqual(status, 405)

    def test_capture_mode_local_probe_and_frame_freshness_are_independent(self):
        with tempfile.TemporaryDirectory() as directory:
            heartbeat = Path(directory) / "last_frame"
            capture_conf = Path(directory) / "capture-hub.env"
            devices = Path(directory) / "dev"
            devices.mkdir()
            server = ServerFixture(extra_env={
                "KVM_FRAME_HEARTBEAT": str(heartbeat),
                "KVM_DEV_ROOT": str(devices),
                "KVM_CAPTURE_MODE": "",
                "KVM_CAPTURE_HUB_ENV": str(capture_conf),
            }).start()
            self.addCleanup(server.stop)

            def observation():
                status, _, body = server.request("/api/agent/observation")
                self.assertEqual(status, 200)
                return json.loads(body)

            missing = observation()
            self.assertIs(missing["hardware"]["capture_device"], False)
            self.assertEqual(missing["video_health"]["capture_mode"], "unknown")
            self.assertEqual(missing["video_health"]["capture_mode_state"], "missing")
            self.assertEqual(missing["video_health"]["frame_freshness"], "missing")

            capture_conf.write_text("KVM_CAPTURE_MODE=remote\n")
            heartbeat.touch()
            remote_fresh = observation()
            self.assertIs(remote_fresh["hardware"]["capture_device"], False)
            self.assertEqual(remote_fresh["video_health"]["capture_mode"], "remote")
            self.assertEqual(remote_fresh["video_health"]["frame_freshness"], "fresh")
            self.assertIs(remote_fresh["video_health"]["ok"], True)

            (devices / "video0").touch()
            capture_conf.write_text("KVM_CAPTURE_MODE=local\n")
            old = time.time() - 10
            os.utime(heartbeat, (old, old))
            local_stale = observation()
            self.assertIs(local_stale["hardware"]["capture_device"], True)
            self.assertEqual(local_stale["video_health"]["capture_mode"], "local")
            self.assertEqual(local_stale["video_health"]["frame_freshness"], "stale")
            self.assertIs(local_stale["video_health"]["ok"], False)

            heartbeat.unlink()
            local_missing = observation()
            self.assertIs(local_missing["hardware"]["capture_device"], True)
            self.assertEqual(local_missing["video_health"]["capture_mode"], "local")
            self.assertEqual(local_missing["video_health"]["frame_freshness"], "missing")
            self.assertIsNone(local_missing["video_health"]["last_frame_age_s"])


if __name__ == "__main__":
    unittest.main()
