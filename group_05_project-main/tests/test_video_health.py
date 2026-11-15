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
            server = ServerFixture(extra_env={"KVM_FRAME_HEARTBEAT": str(heartbeat)}).start()
            self.addCleanup(server.stop)

            def health():
                status, _, body = server.request("/api/video/health")
                self.assertEqual(status, 200)
                return json.loads(body)

            self.assertEqual(health(), {"ok": False, "last_frame_age_s": None})
            heartbeat.touch()
            fresh = health()
            self.assertTrue(fresh["ok"])
            self.assertLess(fresh["last_frame_age_s"], 2.5)
            old = time.time() - 10
            os.utime(heartbeat, (old, old))
            stale = health()
            self.assertFalse(stale["ok"])
            self.assertGreater(stale["last_frame_age_s"], 2.5)
            status, _, _ = server.request("/api/video/health", "POST", {})
            self.assertEqual(status, 405)


if __name__ == "__main__":
    unittest.main()
