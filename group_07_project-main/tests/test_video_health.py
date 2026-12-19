"""Frame heartbeat health reports freshness without opening the capture device."""

import json
import os
from pathlib import Path
import tempfile
import time
import unittest

from server_fixture import ServerFixture


class VideoHealthTest(unittest.TestCase):
    def test_missing_fresh_and_stale_frame(self):
        with tempfile.TemporaryDirectory() as directory:
            heartbeat = Path(directory) / "last_frame"
            capture_conf = Path(directory) / "capture-hub.env"
            server = ServerFixture(extra_env={
                "KVM_FRAME_HEARTBEAT": str(heartbeat),
                "KVM_CAPTURE_MODE": "",
                "KVM_CAPTURE_HUB_ENV": str(capture_conf),
            }).start()
            self.addCleanup(server.stop)

            def health():
                status, _, body = server.request("/api/video/health")
                self.assertEqual(status, 200)
                return json.loads(body)

            missing_config = health()
            self.assertEqual(missing_config["ok"], False)
            self.assertIsNone(missing_config["last_frame_age_s"])
            self.assertEqual(missing_config["capture_mode"], "unknown")
            self.assertEqual(missing_config["capture_mode_state"], "missing")
            self.assertEqual(missing_config["frame_freshness"], "missing")

            capture_conf.write_text("KVM_CAPTURE_MODE=local\n")
            heartbeat.touch()
            fresh = health()
            self.assertTrue(fresh["ok"])
            self.assertLess(fresh["last_frame_age_s"], 2.5)
            self.assertEqual(fresh["capture_mode"], "local")
            self.assertEqual(fresh["capture_mode_state"], "configured")
            self.assertEqual(fresh["frame_freshness"], "fresh")

            capture_conf.write_text("KVM_CAPTURE_MODE=\"remote\"\n")
            old = time.time() - 10
            os.utime(heartbeat, (old, old))
            stale = health()
            self.assertFalse(stale["ok"])
            self.assertGreater(stale["last_frame_age_s"], 2.5)
            self.assertEqual(stale["capture_mode"], "remote")
            self.assertEqual(stale["capture_mode_state"], "configured")
            self.assertEqual(stale["frame_freshness"], "stale")

            capture_conf.write_text("KVM_CAPTURE_MODE=bogus\n")
            invalid = health()
            self.assertEqual(invalid["capture_mode"], "unknown")
            self.assertEqual(invalid["capture_mode_state"], "invalid")

            future = time.time() + 10
            os.utime(heartbeat, (future, future))
            unknown_age = health()
            self.assertFalse(unknown_age["ok"])
            self.assertIsNone(unknown_age["last_frame_age_s"])
            self.assertEqual(unknown_age["frame_freshness"], "unknown")

            status, _, _ = server.request("/api/video/health", "POST", {})
            self.assertEqual(status, 405)

    def test_old_fields_keep_their_types(self):
        with tempfile.TemporaryDirectory() as directory:
            heartbeat = Path(directory) / "last_frame"
            heartbeat.touch()
            server = ServerFixture(extra_env={
                "KVM_FRAME_HEARTBEAT": str(heartbeat),
                "KVM_CAPTURE_MODE": "remote",
                "KVM_CAPTURE_HUB_ENV": str(Path(directory) / "missing.env"),
            }).start()
            self.addCleanup(server.stop)

            status, _, body = server.request("/api/video/health")
            self.assertEqual(status, 200)
            health = json.loads(body)
            self.assertIsInstance(health["ok"], bool)
            self.assertIsInstance(health["last_frame_age_s"], float)
            os.remove(heartbeat)
            status, _, body = server.request("/api/video/health")
            self.assertEqual(status, 200)
            health = json.loads(body)
            self.assertIsInstance(health["ok"], bool)
            self.assertIsNone(health["last_frame_age_s"])


if __name__ == "__main__":
    unittest.main()
