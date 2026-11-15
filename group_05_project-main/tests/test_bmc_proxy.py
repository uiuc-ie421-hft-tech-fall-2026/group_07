"""Authenticated router proxy to a loopback-only fake BMC sidecar."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import unittest

from server_fixture import ServerFixture


class SidecarHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"path": self.path, "reachable": True}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


class BmcProxyTest(unittest.TestCase):
    def test_proxy_routes_and_unavailable_sidecar(self):
        sidecar = ThreadingHTTPServer(("127.0.0.1", 0), SidecarHandler)
        thread = threading.Thread(target=sidecar.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 1)
        self.addCleanup(sidecar.server_close)
        self.addCleanup(sidecar.shutdown)
        server = ServerFixture(extra_env={"KVM_BMC_TEST_PORT": str(sidecar.server_port),
                                          "KVM_BMC_VERIFIED": "1"}).start()
        self.addCleanup(server.stop)
        status, _, body = server.request("/api/capabilities")
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["bmc"])
        for path, upstream in (("/api/bmc/health", "/health"),
                               ("/api/bmc/sensors", "/sensors"),
                               ("/api/bmc/events", "/events")):
            status, _, body = server.request(path)
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["path"], upstream)
        status, _, body = server.request("/api/bmc/events?since=2026-11-15T12:00:00Z")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["path"], "/events?since=2026-11-15T12:00:00Z")
        self.assertEqual(server.request("/api/bmc/events?since=bad")[0], 400)
        status, _, _ = server.request("/api/bmc/health", "POST", {})
        self.assertEqual(status, 405)
        sidecar.shutdown()
        sidecar.server_close()
        status, _, body = server.request("/api/bmc/health")
        self.assertEqual(status, 503)
        self.assertEqual(json.loads(body)["error"], "bmc_unavailable")


if __name__ == "__main__":
    unittest.main()
