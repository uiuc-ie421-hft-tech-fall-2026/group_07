"""The agent snapshot route serves only a recent still frame."""

import os
from pathlib import Path
import tempfile
import time
import unittest

from server_fixture import ServerFixture


class VideoSnapshotTest(unittest.TestCase):
    def test_missing_fresh_stale_and_method(self):
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory) / "last_frame.jpg"
            server = ServerFixture(extra_env={"KVM_FRAME_SNAPSHOT": str(snapshot)}).start()
            self.addCleanup(server.stop)

            status, _, _ = server.request("/api/agent/snapshot")
            self.assertEqual(status, 503)

            snapshot.write_bytes(b"\xff\xd8test\xff\xd9")
            status, headers, body = server.request("/api/agent/snapshot")
            self.assertEqual(status, 200)
            self.assertEqual(headers.get("Content-Type"), "image/jpeg")
            self.assertEqual(body, b"\xff\xd8test\xff\xd9")
            self.assertEqual(headers.get("Cache-Control"), "no-store")

            old = time.time() - 10
            os.utime(snapshot, (old, old))
            status, _, _ = server.request("/api/agent/snapshot")
            self.assertEqual(status, 503)
            status, _, _ = server.request("/api/agent/snapshot", "POST", {})
            self.assertEqual(status, 405)


if __name__ == "__main__":
    unittest.main()
