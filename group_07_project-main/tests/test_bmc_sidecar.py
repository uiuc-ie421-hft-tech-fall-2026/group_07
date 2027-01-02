"""Loopback BMC sidecar cache and endpoint contracts without hardware."""

import contextlib
import copy
import http.client
import importlib.util
from http.server import ThreadingHTTPServer
import io
import json
from pathlib import Path
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request

import bmc_dump_fixture


SERVICE = Path(__file__).resolve().parents[1] / "services/kvm-bmc"
sys.path.insert(0, str(SERVICE))
spec = importlib.util.spec_from_file_location("bmc_sidecar", SERVICE / "main.py")
sidecar = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sidecar)
import fans  # noqa: E402
import probe  # noqa: E402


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
        self.assertEqual(cache.snapshot()["sample_age_s"], 0.0)
        self.assertEqual(cache.snapshot()["last_good_sample_at"], cache.snapshot()["observed_at"])
        self.assertEqual(get("/sensors")["sensors"][0]["value"], 24.1)
        self.assertEqual(get("/events")["events"][0]["message"], "Fan low")
        self.assertEqual(get("/events?since=2026-11-15T13:00:00Z")["events"], [])
        ticks[0] += 7
        self.assertTrue(get("/health")["stale"])
        self.assertEqual(cache.snapshot()["sample_age_s"], 7.0)
        FakeClient.fail = True
        cache.poll_once()
        error = get("/health")
        self.assertFalse(error["reachable"])
        self.assertNotIn("secret", json.dumps(error))
        with self.assertRaises(urllib.error.HTTPError) as post:
            urllib.request.urlopen(urllib.request.Request(base + "/health", data=b"{}"), timeout=2)
        self.assertEqual(post.exception.code, 405)


class BmcPollThreadTest(unittest.TestCase):
    def test_a_cut_off_bmc_reply_does_not_kill_the_poll_thread_or_strand_the_fans(self):
        polls = []
        class TruncatingClient:
            def __init__(self, _config):
                pass
            def snapshot(self):
                polls.append(1)
                raise http.client.IncompleteRead(b"")

        backend = fans.DryRunBackend()
        controller = fans.FanController({"enabled": True, "fan_control": True}, backend=backend,
                                        state_path="")
        controller.configure(mode="auto")
        with controller.lock:
            controller.engage()
        self.assertEqual(backend.mode, "full")
        cache = sidecar.SnapshotCache({"enabled": True, "poll_interval_s": 0.01},
                                      client_factory=TruncatingClient)
        stop = threading.Event()
        thread = threading.Thread(target=cache.run, args=(stop, controller), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(stop.set)
        for _ in range(200):
            if not controller.engaged and len(polls) > fans.STALE_TICKS:
                break
            threading.Event().wait(0.01)
        self.assertTrue(thread.is_alive())
        self.assertGreater(len(polls), fans.STALE_TICKS)
        self.assertFalse(controller.engaged)
        self.assertEqual(backend.writes[-1], ("mode", "standard"))
        self.assertEqual(cache.snapshot()["error"], "BMC telemetry unavailable")


class BmcControlLoopWatchdogTest(unittest.TestCase):
    """The poll loop drives every fan tick; its death exits the service for systemd's restart."""

    class Run:
        """A stand-in poll loop whose behavior the test scripts."""

        def __init__(self, behavior):
            self.behavior = behavior

        def run(self, stop, fans):
            if isinstance(self.behavior, Exception):
                raise self.behavior

    def exercise(self, behavior, stopped):
        exits = []
        stop = threading.Event()
        if stopped:
            stop.set()
        sidecar.control_loop(self.Run(behavior), stop, fans=None, exit=exits.append)
        return exits

    def test_an_escaping_error_exits_non_zero(self):
        self.assertEqual(self.exercise(RuntimeError("loop broke"), stopped=False), [1])

    def test_an_escaping_error_during_shutdown_stays_a_normal_stop(self):
        self.assertEqual(self.exercise(RuntimeError("loop broke"), stopped=True), [])

    def test_an_unasked_return_exits_non_zero(self):
        self.assertEqual(self.exercise(None, stopped=False), [1])

    def test_a_stopped_return_is_the_normal_shutdown(self):
        self.assertEqual(self.exercise(None, stopped=True), [])


class BmcPowerTest(unittest.TestCase):
    def serve(self, config, client):
        cache = sidecar.SnapshotCache(config, client_factory=client)
        server = ThreadingHTTPServer(("127.0.0.1", 0), sidecar.handler_for(cache))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 1)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}"

        def post(path, payload):
            request = urllib.request.Request(base + path, data=json.dumps(payload).encode(),
                                             headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(request, timeout=2) as response:
                    return response.status, json.load(response)
            except urllib.error.HTTPError as error:
                try:
                    return error.code, json.loads(error.read())
                except ValueError:
                    return error.code, None

        def health():
            with urllib.request.urlopen(base + "/health", timeout=2) as response:
                return json.load(response)

        return cache, post, health

    def test_power_is_refused_unless_enabled_and_reports_bmc_failures_plainly(self):
        actions = []

        class FakeClient:
            fail = False

            def __init__(self, _config):
                pass

            def snapshot(self):
                return {"power": {"state": "on"}, "sensors": [], "events": []}

            def power_action(self, action):
                if self.fail:
                    raise sidecar.ProbeError("secret BMC failure")
                actions.append(action)
                return {"action": action, "reset_type": "GracefulShutdown"}

        _, post, health = self.serve({"enabled": True, "poll_interval_s": 3}, FakeClient)
        self.assertFalse(health()["powerControl"])
        self.assertEqual(post("/power", {"action": "off"}), (403, {"error": "power_actions_disabled"}))
        self.assertEqual(actions, [])

        cache, post, health = self.serve({"enabled": True, "poll_interval_s": 3, "power_actions": True}, FakeClient)
        cache.poll_once()
        self.assertTrue(health()["powerControl"])
        self.assertTrue(health()["reachable"])
        self.assertEqual(post("/power", {"action": "off"}),
                         (200, {"status": "ok", "action": "off", "reset_type": "GracefulShutdown"}))
        self.assertEqual(actions, ["off"])
        # The cached power state is no longer trusted until the next poll.
        self.assertTrue(health()["stale"])
        for bad in ({"action": "wipe"}, {}, [], {"action": "off", "padding": "x" * 300}):
            self.assertEqual(post("/power", bad)[0], 400)
        self.assertEqual(actions, ["off"])
        FakeClient.fail = True
        status, body = post("/power", {"action": "on"})
        self.assertEqual((status, body), (502, {"error": "bmc_power_failed"}))
        self.assertEqual(post("/sensors", {"action": "on"})[0], 405)


class BmcHistoryTest(unittest.TestCase):
    def test_numeric_readings_are_sampled_on_one_time_axis(self):
        ticks = [100.0]
        readings = {"inlet": 24.0, "fan1": 4200}

        class FakeClient:
            def __init__(self, _config):
                pass

            def snapshot(self):
                sensors = [{"id": name, "name": name.title(), "unit": "Cel" if name == "inlet" else "RPM",
                            "value": value} for name, value in readings.items()]
                sensors.append({"id": "ps1", "name": "PS1 Status", "unit": None, "value": None})
                return {"power": {"state": "on"}, "sensors": sensors, "events": []}

        cache = sidecar.SnapshotCache({"enabled": True, "poll_interval_s": 3, "history_interval_s": 30},
                                     client_factory=FakeClient, clock=lambda: ticks[0],
                                     wall=lambda: 1794873600 + ticks[0])
        self.assertEqual(cache.trends()["series"], [])
        cache.poll_once()
        ticks[0] += 3   # a poll inside the history interval adds no point
        readings["inlet"] = 99.0
        cache.poll_once()
        ticks[0] += 30
        readings.update(inlet=25.5, fan1=4100)
        cache.poll_once()
        ticks[0] += 30
        del readings["fan1"]    # a sensor that stops reporting leaves a gap, not a zero
        cache.poll_once()

        trends = cache.trends()
        self.assertEqual(trends["interval_s"], 30)
        self.assertEqual(trends["times"], [1794873700, 1794873733, 1794873763])
        self.assertEqual(trends["series"], [
            {"id": "inlet", "name": "Inlet", "unit": "Cel", "values": [24.0, 25.5, 25.5]}])
        readings["fan1"] = 4000
        ticks[0] += 30
        cache.poll_once()
        by_id = {item["id"]: item["values"] for item in cache.trends()["series"]}
        self.assertEqual(by_id["fan1"], [4200, 4100, None, 4000])
        self.assertNotIn("ps1", by_id)

        for _ in range(200):
            ticks[0] += 30
            cache.poll_once()
        self.assertEqual(len(cache.trends()["times"]), sidecar.SnapshotCache.HISTORY_POINTS)

        server = ThreadingHTTPServer(("127.0.0.1", 0), sidecar.handler_for(cache))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 1)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/history", timeout=2) as response:
            body = response.read()
            payload = json.loads(body)
        self.assertTrue(payload["reachable"])
        self.assertEqual(len(payload["series"]), 2)
        self.assertLess(len(body), 200000)  # the kvm-web proxy refuses larger replies


class BmcDumpTest(unittest.TestCase):
    def make_client(self, reads, sel_size=3):
        class FakeClient:
            def __init__(self, _config):
                pass

            def snapshot(self):
                return {"power": {"state": "on", "source": "bmc"}, "firmwareVersion": "3.19",
                        "sensors": [], "events": []}

            def dump_sections(self):
                def failing():
                    error = RuntimeError("secret BMC detail")
                    error.kind = "timeout"
                    raise error

                def sel():
                    reads.append("sel")
                    return {"entries": sel_size, "events": [{"id": str(i), "event": "x" * 400}
                                                             for i in range(sel_size)]}

                return [("power", lambda: reads.append("power") or "on"),
                        ("chassis", failing),
                        ("inventory", lambda: reads.append("inventory") or {"fru": {"Board Product": "X9DRL",
                                                                                     "Junk": object()}}),
                        ("sel", sel)]
        return FakeClient

    def test_dump_collects_sections_bounds_them_and_reports_failures_plainly(self):
        reads = []
        cache = sidecar.SnapshotCache({"enabled": True, "poll_interval_s": 3},
                                      client_factory=self.make_client(reads))
        cache.poll_once()
        dump = sidecar.Dumper(cache).run()
        self.assertEqual(dump["format"], "kvm-bmc-dump/1")
        self.assertEqual(dump["cache"]["firmwareVersion"], "3.19")
        self.assertEqual(dump["sections"]["power"], "on")
        self.assertEqual(dump["sections"]["inventory"], {"fru": {"Board Product": "X9DRL", "Junk": None}})
        self.assertEqual(dump["errors"], {"chassis": "timeout"})
        self.assertNotIn("secret", json.dumps(dump))
        self.assertEqual((dump["skipped"], dump["truncated"]), ([], False))
        self.assertEqual(reads, ["power", "inventory", "sel"])

    def test_dump_stops_at_its_time_budget_and_fits_the_proxy_limit(self):
        ticks = [0.0]
        reads = []
        cache = sidecar.SnapshotCache({"enabled": True, "poll_interval_s": 3},
                                      client_factory=self.make_client(reads, sel_size=5000))

        def clock():
            ticks[0] += 20   # every read of the clock is twenty seconds later
            return ticks[0]

        dump = sidecar.Dumper(cache, clock=clock, budget_s=45).run()
        self.assertEqual(reads, ["power"])
        self.assertEqual(dump["skipped"], ["inventory", "sel"])
        big = sidecar.Dumper(cache, interval_s=0).run()
        self.assertTrue(big["truncated"])
        self.assertLessEqual(len(json.dumps(big, separators=(",", ":"))), sidecar.DUMP_MAX_BYTES)
        self.assertGreater(len(big["sections"]["sel"]["events"]), 0)

    def test_dump_endpoint_runs_one_at_a_time_and_not_too_often(self):
        reads = []
        cache = sidecar.SnapshotCache({"enabled": True, "poll_interval_s": 3},
                                      client_factory=self.make_client(reads))
        dumper = sidecar.Dumper(cache, interval_s=30)
        server = ThreadingHTTPServer(("127.0.0.1", 0), sidecar.handler_for(cache, dumper=dumper))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 1)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}"

        def post(data=b"{}"):
            request = urllib.request.Request(base + "/dump", data=data, method="POST")
            try:
                with urllib.request.urlopen(request, timeout=5) as response:
                    return response.status, json.load(response)
            except urllib.error.HTTPError as error:
                return error.code, json.load(error)

        status, dump = post()
        self.assertEqual((status, dump["sections"]["power"]), (200, "on"))
        status, busy = post()
        self.assertEqual((status, busy["error"]), (429, "dump_too_soon"))
        self.assertGreaterEqual(busy["retry_after_s"], 1)
        with dumper.running:
            dumper.last_at = None
            self.assertEqual(post(), (409, {"error": "dump_in_progress"}))
        self.assertEqual(post(b"x" * 300)[0], 400)
        with self.assertRaises(urllib.error.HTTPError) as read:
            urllib.request.urlopen(base + "/dump", timeout=2)
        self.assertEqual(read.exception.code, 404)

        off = sidecar.SnapshotCache({"enabled": False})
        self.assertEqual(sidecar.Dumper(off).build()["sections"], {})

    def test_redfish_dump_is_a_bounded_summary_without_credentials(self):
        resources = {
            "/redfish/v1/": {"RedfishVersion": "1.6.0", "Systems": {"@odata.id": "/redfish/v1/Systems"},
                             "Chassis": {"@odata.id": "/redfish/v1/Chassis"},
                             "Managers": {"@odata.id": "/redfish/v1/Managers"}},
            "/redfish/v1/Systems": {"Members": [{"@odata.id": "/redfish/v1/Systems/1"}]},
            "/redfish/v1/Systems/1": {"Id": "1", "Model": "X10DRU-i+", "SerialNumber": "S1",
                                      "PowerState": "On", "Boot": {"BootSourceOverrideTarget": "Pxe"}},
            "/redfish/v1/Chassis": {"Members": [{"@odata.id": "/redfish/v1/Chassis/1"}]},
            "/redfish/v1/Chassis/1": {"Id": "1", "ChassisType": "RackMount"},
            "/redfish/v1/Managers": {"Members": [{"@odata.id": "/redfish/v1/Managers/1"}]},
            "/redfish/v1/Managers/1": {"Id": "1", "FirmwareVersion": "3.80"},
        }
        client = sidecar.RedfishClient({"host": "192.0.2.1", "user": "admin", "password": "secret",
                                        "verify_tls": True}, transport=lambda path: resources[path])
        sections = dict(client.dump_sections())
        inventory = sections["inventory"]()
        self.assertEqual(inventory["system"], {"Id": "1", "Model": "X10DRU-i+", "SerialNumber": "S1",
                                               "PowerState": "On"})
        self.assertEqual(inventory["manager"]["FirmwareVersion"], "3.80")
        self.assertEqual(sections["power"](), {"state": "on", "source": "bmc"})
        self.assertEqual(sections["sel"](), {"events": []})
        self.assertNotIn("secret", json.dumps(inventory))


class BmcDumpProductTest(unittest.TestCase):
    """The redacted fixture through the dumper: what the product response actually carries."""

    def make_cache(self, resources, calls, redirecting=()):
        def factory(_config):
            return bmc_dump_fixture.redfish_client(probe, resources, calls, redirecting)
        return sidecar.SnapshotCache({"enabled": True, "poll_interval_s": 3}, client_factory=factory)

    def test_product_dump_matches_sections_with_per_section_origins_and_no_sentinels(self):
        resources = copy.deepcopy(bmc_dump_fixture.redfish_resources())
        calls = []
        cache = self.make_cache(resources, calls)
        dump = sidecar.Dumper(cache, interval_s=0).run()
        self.assertEqual(dump["format"], "kvm-bmc-dump/1")
        self.assertEqual(dump["protocol"], "redfish")
        self.assertEqual(sorted(dump["sections"]), ["inventory", "power", "sel", "sensors"])
        self.assertEqual(dump["errors"], {})
        # The origins say where every section came from: the inventory is its own shallow
        # chain, the telemetry sections share one read whose resources appear under power.
        origins = dump["origins"]
        self.assertEqual(sorted(origins), ["inventory", "power", "sel", "sensors"])
        self.assertEqual(origins["inventory"]["reads"], [
            "/redfish/v1/", "/redfish/v1/Systems", "/redfish/v1/Systems/1",
            "/redfish/v1/Chassis", "/redfish/v1/Chassis/1", "/redfish/v1/Managers",
            "/redfish/v1/Managers/1"])
        self.assertIn("/redfish/v1/Chassis/1/Thermal", origins["power"]["reads"])
        self.assertEqual((origins["sensors"]["reads"], origins["sel"]["reads"]), ([], []))
        # The union of the sections' origin reads in execution order is exactly what the
        # transport was asked for (sensors and sel contribute no further reads).
        self.assertEqual(origins["inventory"]["reads"] + origins["power"]["reads"] +
                         origins["sensors"]["reads"] + origins["sel"]["reads"], calls)
        # Vendor identity and the allowed model sentinel survive; sensitive metadata does not.
        inventory = dump["sections"]["inventory"]
        self.assertEqual(inventory["system"]["Model"], bmc_dump_fixture.MODEL_SENTINEL)
        self.assertEqual(inventory["service"]["Vendor"], "FixtureOEM")
        body = json.dumps(dump)
        self.assertIn(bmc_dump_fixture.MODEL_SENTINEL, body)
        self.assertNotIn(bmc_dump_fixture.PRIVATE_SENTINEL, body)
        self.assertNotIn(bmc_dump_fixture.FIXTURE_USER, body)
        self.assertNotIn(bmc_dump_fixture.FIXTURE_PASSWORD, body)
        self.assertLessEqual(len(body), sidecar.DUMP_MAX_BYTES)

    def test_section_errors_carry_kinds_and_partial_origins_but_never_error_messages(self):
        resources = copy.deepcopy(bmc_dump_fixture.redfish_resources())
        calls = []
        cache = self.make_cache(resources, calls, redirecting=("/redfish/v1/",))
        dump = sidecar.Dumper(cache, interval_s=0).run()
        # A redirecting service root costs every section; the kind is named per section
        # and the failed read still shows in the section's origin.
        self.assertEqual(dump["errors"], {name: "redirected" for name in
                                          ("inventory", "power", "sensors", "sel")})
        self.assertEqual(dump["sections"], {})
        self.assertEqual(dump["origins"]["inventory"]["reads"], ["/redfish/v1/"])

        # A section failure whose message carries sensitive detail is still just its kind.
        resources = copy.deepcopy(bmc_dump_fixture.redfish_resources())
        calls = []

        class LeakyClient:
            def __init__(self, _config):
                pass

            def snapshot(self):
                return {"power": {"state": "on"}, "sensors": [], "events": []}

            def dump_sections(self):
                def failing():
                    raise RuntimeError(f"detail {bmc_dump_fixture.PRIVATE_SENTINEL} detail")
                return [("power", lambda: "on"), ("chassis", failing)]

        cache = sidecar.SnapshotCache({"enabled": True, "poll_interval_s": 3}, client_factory=LeakyClient)
        dump = sidecar.Dumper(cache, interval_s=0).run()
        self.assertEqual(dump["errors"], {"chassis": "RuntimeError"})
        self.assertNotIn(bmc_dump_fixture.PRIVATE_SENTINEL, json.dumps(dump))
        # A client whose sections predate origin tracking simply has no origins entries.
        self.assertEqual(dump["origins"], {})

    def test_product_dump_missing_collection_keeps_safe_sections_and_names_no_error(self):
        resources = copy.deepcopy(bmc_dump_fixture.redfish_resources())
        del resources["/redfish/v1/Managers/1/LogServices/SEL/Entries"]
        calls = []
        cache = self.make_cache(resources, calls)
        dump = sidecar.Dumper(cache, interval_s=0).run()
        self.assertEqual(dump["errors"], {})
        self.assertEqual(dump["sections"]["sel"], {"events": []})
        self.assertEqual(dump["sections"]["power"], {"state": "on", "source": "bmc"})
        self.assertEqual(len(dump["sections"]["sensors"]), 6)
        self.assertEqual(dump["sections"]["inventory"]["system"]["Model"], bmc_dump_fixture.MODEL_SENTINEL)
        # The missing collection was attempted and nothing below it was read.
        self.assertIn("/redfish/v1/Managers/1/LogServices/SEL/Entries",
                      dump["origins"]["power"]["reads"])
        self.assertNotIn("/redfish/v1/Managers/1/LogServices/SEL/Entries/1",
                         dump["origins"]["power"]["reads"])

    def test_service_log_carries_only_error_types_never_message_content(self):
        """The logs leg of the redaction contract: the sidecar's only content-adjacent
        logging is the poll loop's failure line, and it prints the exception type only,
        so whatever an error message carries never reaches the service log."""

        class LeakyClient:
            def __init__(self, _config):
                pass

            def snapshot(self):
                # Outside the types poll_once catches, so the loop's own failure line runs.
                raise RuntimeError(f"detail {bmc_dump_fixture.PRIVATE_SENTINEL} detail")

        cache = sidecar.SnapshotCache({"enabled": True, "poll_interval_s": 0.01},
                                      client_factory=LeakyClient)
        stop = threading.Event()
        captured = io.StringIO()
        with contextlib.redirect_stderr(captured):
            thread = threading.Thread(target=cache.run, args=(stop,), daemon=True)
            thread.start()
            for _ in range(300):
                if "RuntimeError" in captured.getvalue():
                    break
                time.sleep(0.01)
            stop.set()
            thread.join(2)
        logged = captured.getvalue()
        # The type name is the whole disclosure; the message and its content are not logged.
        self.assertIn("kvm-bmc: BMC poll failed (RuntimeError)", logged)
        self.assertNotIn(bmc_dump_fixture.PRIVATE_SENTINEL, logged)
        self.assertNotIn("detail", logged)


if __name__ == "__main__":
    unittest.main()
