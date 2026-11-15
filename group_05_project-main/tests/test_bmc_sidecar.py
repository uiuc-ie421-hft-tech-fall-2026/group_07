"""Loopback BMC sidecar cache and endpoint contracts without hardware."""

import importlib.util
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading
import unittest
import urllib.error
import urllib.request


SERVICE = Path(__file__).resolve().parents[1] / "services/kvm-bmc"
sys.path.insert(0, str(SERVICE))
spec = importlib.util.spec_from_file_location("bmc_sidecar", SERVICE / "main.py")
sidecar = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sidecar)


class BmcSidecarTest(unittest.TestCase):
    def test_cached_endpoints_staleness_and_read_only_methods(self):
        ticks = [100.0]
        class FakeClient:
            fail = False
            def __init__(self, _config):
                pass
            def snapshot(self):
                if self.fail:
                    raise sidecar.ProbeError("secret BMC failure")
                return {"power": {"state": "on", "source": "bmc"},
                        "firmwareVersion": "1.2.3", "sensors": [{"id": "inlet", "value": 24.1}],
                        "events": [{"id": "1", "ts": "2026-11-15T12:00:00Z", "message": "Fan low"}]}

        cache = sidecar.SnapshotCache({"enabled": True, "poll_interval_s": 3},
                                     client_factory=FakeClient, clock=lambda: ticks[0])
        server = ThreadingHTTPServer(("127.0.0.1", 0), sidecar.handler_for(cache))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 1)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}"
        def get(path):
            with urllib.request.urlopen(base + path, timeout=2) as response:
                return json.load(response)

        self.assertFalse(get("/health")["reachable"])
        cache.poll_once()
        health = get("/health")
        self.assertTrue(health["reachable"])
        self.assertEqual(health["power"]["state"], "on")
        self.assertEqual(get("/sensors")["sensors"][0]["value"], 24.1)
        self.assertEqual(get("/events")["events"][0]["message"], "Fan low")
        self.assertEqual(get("/events?since=2026-11-15T13:00:00Z")["events"], [])
        ticks[0] += 7
        self.assertTrue(get("/health")["stale"])
        FakeClient.fail = True
        cache.poll_once()
        error = get("/health")
        self.assertFalse(error["reachable"])
        self.assertNotIn("secret", json.dumps(error))
        with self.assertRaises(urllib.error.HTTPError) as post:
            urllib.request.urlopen(urllib.request.Request(base + "/health", data=b"{}"), timeout=2)
        self.assertEqual(post.exception.code, 405)


if __name__ == "__main__":
    unittest.main()
