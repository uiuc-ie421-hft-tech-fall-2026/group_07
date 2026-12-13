"""Loopback BMC sidecar cache and endpoint contracts without hardware."""

import http.client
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
import fans  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
