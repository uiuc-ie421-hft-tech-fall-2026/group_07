"""Authenticated router proxy to a loopback-only fake BMC sidecar."""

import copy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
from pathlib import Path
import sys
import threading
import unittest

import bmc_dump_fixture
from server_fixture import ServerFixture


SERVICE = Path(__file__).resolve().parents[1] / "services/kvm-bmc"
sys.path.insert(0, str(SERVICE))
import probe  # noqa: E402

spec = importlib.util.spec_from_file_location("bmc_sidecar_main", SERVICE / "main.py")
sidecar_main = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sidecar_main)


class SidecarHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"path": self.path, "reachable": True}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    posts = []
    post_status = 200

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        type(self).posts.append((self.path, json.loads(body)))
        reply = json.dumps({"status": "ok"} if self.post_status == 200 else {"error": "x"}).encode()
        self.send_response(self.post_status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(reply)))
        self.end_headers()
        self.wfile.write(reply)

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
                               ("/api/bmc/events", "/events"),
                               ("/api/bmc/history", "/history"),
                               ("/api/bmc/fans", "/fans")):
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


class BmcPowerProxyTest(unittest.TestCase):
    def start(self, verified):
        SidecarHandler.posts = []
        SidecarHandler.post_status = 200
        sidecar = ThreadingHTTPServer(("127.0.0.1", 0), SidecarHandler)
        thread = threading.Thread(target=sidecar.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 1)
        self.addCleanup(sidecar.server_close)
        self.addCleanup(sidecar.shutdown)
        server = ServerFixture(extra_env={"KVM_BMC_TEST_PORT": str(sidecar.server_port),
                                          "KVM_BMC_VERIFIED": "1" if verified else "0"}).start()
        self.addCleanup(server.stop)
        return server

    def power(self, server, body):
        status, _, reply = server.request("/api/power", "POST", body)
        return status, json.loads(reply)

    def test_power_via_bmc_is_forwarded_audited_and_leaves_the_pins_alone(self):
        server = self.start(verified=True)
        gpio_before = server.command_log.read_text() if server.command_log.exists() else ""
        self.assertEqual(self.power(server, {"action": "off", "via": "bmc"}),
                         (200, {"status": "ok", "action": "off", "via": "bmc"}))
        self.assertEqual(self.power(server, {"action": "reset", "via": "bmc"})[0], 200)
        self.assertEqual(self.power(server, {"action": "force_off", "via": "bmc"})[0], 200)
        self.assertEqual(SidecarHandler.posts, [("/power", {"action": "off"}), ("/power", {"action": "reset"}),
                                                ("/power", {"action": "force_off"})])
        self.assertEqual(self.power(server, {"action": "wipe", "via": "bmc"})[0], 400)
        self.assertEqual(self.power(server, {"action": "pulse", "via": "bmc"})[0], 400)
        self.assertEqual(len(SidecarHandler.posts), 3)

        SidecarHandler.post_status = 403
        self.assertEqual(self.power(server, {"action": "on", "via": "bmc"})[1]["error"], "bmc_power_disabled")
        SidecarHandler.post_status = 502
        status, reply = self.power(server, {"action": "on", "via": "bmc"})
        self.assertEqual((status, reply["error"]), (502, "bmc_power_failed"))

        # None of this touched the hub's own power pins.
        gpio_after = server.command_log.read_text() if server.command_log.exists() else ""
        self.assertEqual(gpio_after, gpio_before)
        status, _, body = server.request("/api/audit?action=power")
        events = [(event["target"], event["via"], event["result"]) for event in json.loads(body)]
        self.assertEqual(sorted(events), sorted([("off", "bmc", "ok"), ("reset", "bmc", "ok"),
                                                 ("force_off", "bmc", "ok"), ("on", "bmc", "error"),
                                                 ("on", "bmc", "error")]))

    def test_power_via_bmc_is_refused_until_the_bmc_is_verified(self):
        server = self.start(verified=False)
        status, reply = self.power(server, {"action": "off", "via": "bmc"})
        self.assertEqual((status, reply["error"]), (503, "bmc_unavailable"))
        status, _, reply = server.request("/api/bmc/fans", "POST", {"mode": "advise"})
        self.assertEqual((status, json.loads(reply)["error"]), (503, "bmc_unavailable"))
        self.assertEqual(SidecarHandler.posts, [])

    def test_fan_settings_are_validated_forwarded_relayed_and_audited(self):
        server = self.start(verified=True)

        def fans(body):
            status, _, reply = server.request("/api/bmc/fans", "POST", body)
            return status, json.loads(reply)

        self.assertEqual(fans({"mode": "auto", "profile": "quiet"}), (200, {"status": "ok"}))
        self.assertEqual(fans({"profile": "cool"})[0], 200)
        for bad in ({}, {"mode": "turbo"}, {"profile": "silent"}):
            self.assertEqual(fans(bad)[0], 400, bad)
        # The relayed body carries the caller's admin standing for the sidecar's
        # direction-dependent gate; this fixture runs the auth-disabled lab mode, whose
        # standing is admin.
        self.assertEqual(SidecarHandler.posts, [("/fans", {"mode": "auto", "profile": "quiet", "admin": True}),
                                                ("/fans", {"profile": "cool", "admin": True})])
        SidecarHandler.post_status = 403
        self.assertEqual(fans({"mode": "auto"}), (403, {"error": "x"}))  # the sidecar's answer, as is
        status, _, body = server.request("/api/audit?action=fan_control")
        events = sorted((event["target"], event["via"], event["result"]) for event in json.loads(body))
        self.assertEqual(events, sorted([("mode=auto profile=quiet", "bmc", "ok"),
                                         ("profile=cool", "bmc", "ok"), ("mode=auto", "bmc", "denied")]))

    def test_thermal_policy_is_read_validated_forwarded_with_the_role_and_audited(self):
        server = self.start(verified=True)
        status, _, body = server.request("/api/bmc/thermal-policy")
        self.assertEqual((status, json.loads(body)["path"]), (200, "/thermal-policy"))

        def policy(body):
            status, _, reply = server.request("/api/bmc/thermal-policy", "POST", body)
            return status, json.loads(reply)

        self.assertEqual(policy({"mode": "advise", "profile": "cool", "targets": {"cpu": 65, "disk": None}}),
                         (200, {"status": "ok"}))
        self.assertEqual(policy({"targets": None})[0], 200)
        # The lab user is an admin, so the sidecar is told it may loosen cooling.
        self.assertEqual(SidecarHandler.posts, [
            ("/thermal-policy", {"mode": "advise", "profile": "cool", "targets": {"cpu": 65, "disk": None},
                                 "admin": True}),
            ("/thermal-policy", {"targets": None, "admin": True})])
        for bad in ({}, {"mode": "turbo"}, {"profile": "silent"}, {"targets": {"gpu": 60}},
                    {"targets": {"cpu": 65.5}}, {"targets": {"cpu": "65"}}, {"targets": [65]},
                    {"admin": False, "mode": "advise"}, {"speed": 100}, "[]", "x"):
            with self.subTest(bad=bad):
                status, reply = policy(bad)
                self.assertEqual((status, reply["error"]), (400, "invalid_thermal_policy"))
        self.assertEqual(len(SidecarHandler.posts), 2)
        SidecarHandler.post_status = 403
        self.assertEqual(policy({"targets": {"cpu": 75}}), (403, {"error": "x"}))  # the sidecar's answer
        status, _, body = server.request("/api/audit?action=thermal_policy")
        events = sorted((event["target"], event["via"], event["result"]) for event in json.loads(body))
        self.assertEqual(events, sorted([("mode=advise profile=cool targets=cpu:65,disk:default", "bmc", "ok"),
                                         ("targets=default", "bmc", "ok"), ("targets=cpu:75", "bmc", "denied")]))

    def test_thermal_policy_changes_need_a_verified_bmc(self):
        server = self.start(verified=False)
        status, _, reply = server.request("/api/bmc/thermal-policy", "POST", {"mode": "advise"})
        self.assertEqual((status, json.loads(reply)["error"]), (503, "bmc_unavailable"))
        self.assertEqual(SidecarHandler.posts, [])

    def test_dump_is_forwarded_relayed_and_audited(self):
        server = self.start(verified=False)  # read-only: no verification needed
        status, _, reply = server.request("/api/bmc/dump", "POST", b"")
        self.assertEqual((status, json.loads(reply)), (200, {"status": "ok"}))
        self.assertEqual(SidecarHandler.posts, [("/dump", {})])
        self.assertEqual(server.request("/api/bmc/dump")[0], 405)
        SidecarHandler.post_status = 429
        self.assertEqual(server.request("/api/bmc/dump", "POST", b"")[0], 429)
        status, _, body = server.request("/api/audit?action=bmc_dump")
        self.assertEqual(sorted(event["result"] for event in json.loads(body)), ["busy", "ok"])


class BmcDumpEndToEndTest(unittest.TestCase):
    """The redacted fixture through the real sidecar and the real kvm-web binary:
    dump sections matched to the product response the browser actually receives."""

    def start(self, mutate=None):
        resources = copy.deepcopy(bmc_dump_fixture.redfish_resources())
        if mutate is not None:
            mutate(resources)
        calls = []

        def factory(_config):
            return bmc_dump_fixture.redfish_client(probe, resources, calls)

        cache = sidecar_main.SnapshotCache({"enabled": True, "poll_interval_s": 3},
                                           client_factory=factory)
        cache.poll_once()
        dumper = sidecar_main.Dumper(cache, interval_s=0)
        sidecar = ThreadingHTTPServer(("127.0.0.1", 0), sidecar_main.handler_for(cache, dumper=dumper))
        thread = threading.Thread(target=sidecar.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 1)
        self.addCleanup(server_close_and_shutdown(sidecar))
        server = ServerFixture(extra_env={"KVM_BMC_TEST_PORT": str(sidecar.server_port),
                                          "KVM_BMC_VERIFIED": "0"}).start()
        self.addCleanup(server.stop)
        return server, calls

    def test_product_response_matches_sections_with_origins_and_keeps_sentinels_apart(self):
        server, calls = self.start()
        status, _, reply = server.request("/api/bmc/dump", "POST", b"")
        self.assertEqual(status, 200)
        dump = json.loads(reply)
        self.assertEqual(dump["format"], "kvm-bmc-dump/1")
        self.assertEqual(dump["protocol"], "redfish")
        self.assertEqual(sorted(dump["sections"]), ["inventory", "power", "sel", "sensors"])
        self.assertEqual(dump["errors"], {})
        # Per-section origins survive the whole proxy path into the product response.
        self.assertEqual(sorted(dump["origins"]), ["inventory", "power", "sel", "sensors"])
        self.assertEqual(dump["origins"]["inventory"]["reads"][:2],
                         ["/redfish/v1/", "/redfish/v1/Systems"])
        self.assertIn("/redfish/v1/Chassis/1/Thermal", dump["origins"]["power"]["reads"])
        # Vendor identity, sensor units and the allowed model sentinel arrive intact.
        inventory = dump["sections"]["inventory"]
        self.assertEqual(inventory["system"]["Model"], bmc_dump_fixture.MODEL_SENTINEL)
        self.assertEqual(inventory["service"]["Vendor"], "FixtureOEM")
        self.assertEqual(inventory["manager"]["FirmwareVersion"], "4.61-fixture")
        units = {sensor["name"]: sensor["unit"] for sensor in dump["sections"]["sensors"]}
        self.assertEqual((units["Inlet Temp"], units["FAN1"], units["FAN3"]), ("Cel", "RPM", "Percent"))
        # Sensitive metadata, media paths and credentials are nowhere in the product response.
        body = reply.decode()
        self.assertIn(bmc_dump_fixture.MODEL_SENTINEL, body)
        self.assertNotIn(bmc_dump_fixture.PRIVATE_SENTINEL, body)
        self.assertNotIn(bmc_dump_fixture.FIXTURE_USER, body)
        self.assertNotIn(bmc_dump_fixture.FIXTURE_PASSWORD, body)
        self.assertNotIn("private.iso", body)
        # And nothing disallowed was ever read from the BMC, by the poll or the dump.
        for path in bmc_dump_fixture.NEVER_READ:
            self.assertNotIn(path, calls)
        # The audit record is metadata only: the action, not the dump's content.
        status, _, audit_body = server.request("/api/audit?action=bmc_dump")
        self.assertEqual(status, 200)
        events = json.loads(audit_body)
        self.assertEqual([(event["target"], event["result"]) for event in events], [("bmc", "ok")])
        self.assertNotIn(bmc_dump_fixture.MODEL_SENTINEL, audit_body.decode())
        self.assertNotIn(bmc_dump_fixture.PRIVATE_SENTINEL, audit_body.decode())
        self.assertNotIn("sections", audit_body.decode())

    def test_product_response_missing_collection_keeps_safe_fields(self):
        def remove_entries(resources):
            del resources["/redfish/v1/Managers/1/LogServices/SEL/Entries"]
        server, _calls = self.start(mutate=remove_entries)
        status, _, reply = server.request("/api/bmc/dump", "POST", b"")
        self.assertEqual(status, 200)
        dump = json.loads(reply)
        self.assertEqual(dump["errors"], {})
        self.assertEqual(dump["sections"]["sel"], {"events": []})
        self.assertEqual(dump["sections"]["inventory"]["system"]["Model"], bmc_dump_fixture.MODEL_SENTINEL)
        self.assertEqual(len(dump["sections"]["sensors"]), 6)

    def test_product_response_with_redirected_root_names_the_error_per_section(self):
        def break_root(resources):
            del resources["/redfish/v1/"]
        server, _calls = self.start(mutate=break_root)
        status, _, reply = server.request("/api/bmc/dump", "POST", b"")
        self.assertEqual(status, 200)
        dump = json.loads(reply)
        self.assertEqual(dump["errors"], {name: "http_error" for name in
                                          ("inventory", "power", "sensors", "sel")})
        self.assertNotIn(bmc_dump_fixture.PRIVATE_SENTINEL, reply.decode())


def server_close_and_shutdown(server):
    def cleanup():
        server.shutdown()
        server.server_close()
    return cleanup


if __name__ == "__main__":
    unittest.main()
