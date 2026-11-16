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
            server = ServerFixture(extra_env={"KVM_FRAME_HEARTBEAT": str(heartbeat)}).start()
            self.addCleanup(server.stop)

            def observation():
                status, headers, body = server.request("/api/agent/observation")
                self.assertEqual(status, 200)
                self.assertEqual(headers.get("Cache-Control"), "no-store")
                return json.loads(body)

            missing = observation()
            self.assertIn(missing["power"]["state"], ("on", "off", "unknown"))
            self.assertIsInstance(missing["observed_at_unix_ms"], int)
            self.assertEqual(missing["video_health"], {"ok": False, "last_frame_age_s": None})
            self.assertNotIn("bmc_health", missing)

            heartbeat.touch()
            fresh = observation()
            self.assertTrue(fresh["video_health"]["ok"])
            self.assertLess(fresh["video_health"]["last_frame_age_s"], 2.5)

            old = time.time() - 10
            os.utime(heartbeat, (old, old))
            stale = observation()
            self.assertFalse(stale["video_health"]["ok"])
            self.assertGreater(stale["video_health"]["last_frame_age_s"], 2.5)

            status, _, _ = server.request("/api/agent/observation", "POST", {})
            self.assertEqual(status, 405)


if __name__ == "__main__":
    unittest.main()
