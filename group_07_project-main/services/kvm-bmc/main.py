#!/usr/bin/env python3
"""Loopback-only cached BMC telemetry sidecar, with opt-in power and fan control."""

import argparse
from collections import deque
from datetime import datetime, timezone
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import signal
import sys
import threading
import time
import urllib.error
from urllib.parse import parse_qs, urlsplit

from fans import FanController, FanError
from probe import ProbeError, RESET_TYPES, RedfishClient, read_config
from ipmi_client import IpmiClient
import tuning


class SnapshotCache:
    HISTORY_POINTS = 120  # an hour at the default 30 s spacing
    HISTORY_SENSORS = 128  # keeps /history under the 200 000 bytes kvm-web relays

    def __init__(self, config, client_factory=None, clock=time.monotonic, wall=time.time):
        self.config = config
        self.client_factory = client_factory or (IpmiClient if config.get("prefer") == "ipmi" else RedfishClient)
        self.client = self.client_factory(config) if config["enabled"] else None
        self.client_lock = threading.Lock()
        self.clock = clock
        self.wall = wall
        # Numeric sensor readings over time, sampled together so they share one time axis.
        self.history_interval = config.get("history_interval_s", 30)
        self.history = deque(maxlen=self.HISTORY_POINTS)
        self.history_at = None
        self.lock = threading.Lock()
        self.data = None
        self.observed_at = None
        self.updated_at = None
        self.good_at = None      # when the last poll succeeded; power() does not reset it
        self.error = None

    def poll_once(self):
        if not self.config["enabled"]:
            return
        try:
            with self.client_lock:
                data = self.client.snapshot()
            if not isinstance(data, dict):
                raise ProbeError("invalid BMC snapshot")
            with self.lock:
                self.data = data
                self.observed_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
                self.updated_at = self.good_at = self.clock()
                self.error = None
                if self.history_at is None or self.updated_at - self.history_at >= self.history_interval:
                    self.history_at = self.updated_at
                    readings = {}
                    for sensor in data.get("sensors", [])[:self.HISTORY_SENSORS]:
                        if not isinstance(sensor, dict) or not isinstance(sensor.get("id"), str):
                            continue
                        value = sensor.get("value")
                        if isinstance(value, (int, float)) and not isinstance(value, bool):
                            readings[sensor["id"]] = value
                    self.history.append((int(self.wall()), readings))
        except (ProbeError, urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError,
                ValueError, TypeError):
            with self.lock:
                self.error = "BMC telemetry unavailable"

    def stale_after(self):
        """How old in seconds the last good sample may be before it is stale."""
        return max(2 * self.config.get("poll_interval_s", 3), 5)

    def _poll(self, done):
        try:
            self.poll_once()
        except Exception as error:
            print(f"kvm-bmc: BMC poll failed ({type(error).__name__})", file=sys.stderr)
            with self.lock:
                self.error = "BMC telemetry unavailable"
        finally:
            done.set()

    @staticmethod
    def _fan_step(fans, snapshot):
        try:
            fans.tick(snapshot)
        except Exception as error:
            print(f"kvm-bmc: fan control step failed ({type(error).__name__})", file=sys.stderr)
            try:
                fans.release("a fan control step failed")
            except Exception:
                pass

    def run(self, stop, fans=None):
        """Poll the BMC and step the fan controller until `stop` is set.

        Each poll runs on its own thread, one at a time, and every fan step runs on this one:
        one step for each finished poll and, while a poll is overdue, one per interval on the
        stale sample, so a BMC that stops answering still gets the fans back.
        """
        # Nothing may end this loop early: while the hub holds the fans, only fans.tick
        # seeing stale telemetry hands them back to the BMC.
        interval = self.config.get("poll_interval_s", 3)
        controlling = fans is not None and self.config["enabled"]
        started = self.clock()
        while not stop.is_set():
            done = threading.Event()
            try:
                threading.Thread(target=self._poll, args=(done,), daemon=True).start()
            except RuntimeError:    # no thread to spare: poll here rather than not at all
                self._poll(done)
            while not done.wait(interval):
                if stop.is_set():
                    return
                if not controlling:
                    continue
                snapshot = self.snapshot()
                # By the last good sample's age, not the stale flag alone: one failed poll or a
                # power action marks data stale that is still recent.
                since = started if self.good_at is None else self.good_at
                if snapshot["stale"] and self.clock() - since > self.stale_after():
                    self._fan_step(fans, snapshot)
            if stop.is_set():
                return
            if controlling:
                self._fan_step(fans, self.snapshot())
            stop.wait(interval)

    def power(self, action):
        """Run one power action. Raises ProbeError (or a network error) if it could not be sent."""
        with self.client_lock:
            result = self.client.power_action(action)
        with self.lock:
            self.updated_at = None  # the cached power state is out of date until the next poll
        return result

    def identity(self):
        """Which server this sidecar watches: the BMC address from bmc.conf and the hardware its BMC
        reports (board, serial number, system GUID), from the same inventory read as a dump. Read fresh
        each time, so a different board behind the same address shows. Raises ProbeError."""
        sections = getattr(self.client, "dump_sections", None)
        read = dict(sections()).get("inventory") if callable(sections) else None
        if read is None:
            raise ProbeError("this BMC client cannot read the inventory")
        # The poller shares the BMC session; old BMCs answer one client at a time.
        with self.client_lock:
            try:
                inventory = read()
            except ProbeError:
                raise
            except Exception as error:  # the shared drivers raise IpmiError
                raise ProbeError(f"inventory read failed ({getattr(error, 'kind', None) or type(error).__name__})") \
                    from error
        return {"host": self.config.get("host"),
                "protocol": self.config.get("prefer", "redfish"),
                "observed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                **identity_from_inventory(inventory)}

    def trends(self):
        """Recent numeric readings: one shared list of times and a value list per sensor."""
        with self.lock:
            data = self.data
            rows = list(self.history)
        series = []
        for sensor in (data.get("sensors", []) if data else [])[:self.HISTORY_SENSORS]:
            if not isinstance(sensor, dict) or not isinstance(sensor.get("id"), str):
                continue
            values = [readings.get(sensor["id"]) for _, readings in rows]
            if any(value is not None for value in values):
                series.append({"id": sensor["id"], "name": sensor.get("name"),
                               "unit": sensor.get("unit"), "values": values})
        return {"interval_s": self.history_interval, "times": [stamp for stamp, _ in rows], "series": series}

    def snapshot(self):
        with self.lock:
            data = self.data
            observed_at = self.observed_at
            updated_at = self.updated_at
            error = self.error
        age = None if updated_at is None else max(0.0, self.clock() - updated_at)
        stale = updated_at is None or age > self.stale_after() or error is not None
        return {"configured": self.config["enabled"], "reachable": bool(data) and not stale,
                "stale": stale, "observed_at": observed_at, "last_good_sample_at": observed_at,
                "sample_age_s": None if age is None else round(age, 3), "error": error,
                "protocol": self.config.get("prefer", "redfish") if self.config["enabled"] else None,
                "power": data.get("power") if data else None,
                "firmwareVersion": data.get("firmwareVersion") if data else None,
                "sensors": data.get("sensors", []) if data else [],
                "sensors_dropped": data.get("sensors_dropped", 0) if data else 0,
                "events": data.get("events", []) if data else []}


# Values boards ship in empty FRU and SMBIOS fields; they name no machine.
PLACEHOLDERS = {"", "0", "none", "n/a", "na", "unknown", "not specified", "not available", "default string",
                "to be filled by o.e.m.", "to be filled by oem", "0123456789", "1234567890", "system serial number",
                "system product name", "00000000-0000-0000-0000-000000000000",
                "ffffffff-ffff-ffff-ffff-ffffffffffff"}


def identity_value(*values):
    """The first value that names something, trimmed to 128 characters."""
    for value in values:
        if isinstance(value, str) and value.strip().lower() not in PLACEHOLDERS:
            return value.strip()[:128]
    return None


def identity_from_inventory(inventory):
    """Board, manufacturer, serial number and GUID from either client's inventory section: IPMI's
    {"bmc", "fru"} (mc info, mc guid, fru print 0) or Redfish's {"service", "system", "chassis"}."""
    inventory = inventory if isinstance(inventory, dict) else {}

    def part(key):
        value = inventory.get(key)
        return value if isinstance(value, dict) else {}

    bmc, fru, service, system, chassis = (part(key) for key in ("bmc", "fru", "service", "system", "chassis"))
    return {"board": identity_value(fru.get("Board Product"), fru.get("Product Name"), system.get("Model"),
                                    chassis.get("Model")),
            "manufacturer": identity_value(fru.get("Board Mfg"), fru.get("Product Manufacturer"),
                                           bmc.get("manufacturer"), system.get("Manufacturer"),
                                           chassis.get("Manufacturer")),
            "serial": identity_value(fru.get("Board Serial"), fru.get("Product Serial"), system.get("SerialNumber"),
                                     chassis.get("SerialNumber")),
            "guid": identity_value(bmc.get("guid"), service.get("UUID"))}


DUMP_FORMAT = "kvm-bmc-dump/1"
DUMP_MAX_BYTES = 180_000      # kvm-web relays at most 200 000 bytes
DUMP_BUDGET_S = 45            # later sections are skipped once a dump has taken this long
DUMP_INTERVAL_S = 30          # the least time between two dumps
DUMP_LIST_MAX = 512
DUMP_STRING_MAX = 512


def bounded(value, depth=0):
    """A JSON-safe copy with strings, lists and objects cut to size."""
    if depth > 6:
        return None
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value if abs(value) < 1e15 else None
    if isinstance(value, float):
        return value if value == value and abs(value) < 1e15 else None
    if isinstance(value, str):
        return value[:DUMP_STRING_MAX]
    if isinstance(value, (list, tuple)):
        return [bounded(item, depth + 1) for item in list(value)[:DUMP_LIST_MAX]]
    if isinstance(value, dict):
        return {str(key)[:64]: bounded(item, depth + 1) for key, item in list(value.items())[:128]}
    return None


class DumpBusy(Exception):
    def __init__(self, code, retry_after=None):
        super().__init__(code)
        self.code = code
        self.retry_after = retry_after


class Dumper:
    """Bounded diagnostic dumps: one at a time, not more often than DUMP_INTERVAL_S."""

    def __init__(self, cache, clock=time.monotonic, budget_s=DUMP_BUDGET_S, interval_s=DUMP_INTERVAL_S):
        self.cache = cache
        self.clock = clock
        self.budget_s = budget_s
        self.interval_s = interval_s
        self.running = threading.Lock()
        self.last_at = None

    def run(self):
        if not self.running.acquire(blocking=False):
            raise DumpBusy("dump_in_progress")
        try:
            now = self.clock()
            if self.last_at is not None and now - self.last_at < self.interval_s:
                raise DumpBusy("dump_too_soon", int(self.interval_s - (now - self.last_at)) + 1)
            self.last_at = now
            return self.build()
        finally:
            self.running.release()

    def build(self):
        cache = self.cache
        started = self.clock()
        snapshot = cache.snapshot()
        result = {"format": DUMP_FORMAT,
                  "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  "protocol": snapshot["protocol"],
                  "cache": {key: snapshot[key] for key in (
                      "reachable", "stale", "observed_at", "power", "firmwareVersion")},
                  "sections": {}, "errors": {}, "origins": {}, "skipped": [], "truncated": False}
        sections = getattr(cache.client, "dump_sections", None)
        # The poller shares the BMC session; old BMCs answer one client at a time.
        with cache.client_lock:
            for name, read in (sections() if callable(sections) else []):
                if self.clock() - started > self.budget_s:
                    result["skipped"].append(name)
                    continue
                try:
                    result["sections"][name] = bounded(read())
                except Exception as error:  # one section failing must not lose the rest
                    kind = getattr(error, "kind", None)
                    result["errors"][name] = kind if isinstance(kind, str) else type(error).__name__
                # Where the section's data came from, including the partial reads of a
                # section that failed halfway. Bounded here; the reads themselves are
                # already bounded by the section limits.
                reads = getattr(read, "reads", None)
                if isinstance(reads, list):
                    result["origins"][name] = {"reads": [str(item)[:160] for item in reads[:64]]}
        result["duration_s"] = round(self.clock() - started, 1)
        return self.shrink(result)

    @staticmethod
    def shrink(result):
        """Cut the longest lists (SEL first, then sensors) until the dump fits."""
        def size():
            return len(json.dumps(result, separators=(",", ":"), allow_nan=False))
        sections = result["sections"]
        for key, path in (("sel", "events"), ("sensors", None)):
            while size() > DUMP_MAX_BYTES:
                holder = sections.get(key)
                items = holder.get(path) if path and isinstance(holder, dict) else holder
                if not isinstance(items, list) or not items:
                    break
                del items[len(items) // 2:]
                result["truncated"] = True
        if size() > DUMP_MAX_BYTES:
            result["sections"] = {}
            result["errors"]["dump"] = "too_large"
            result["truncated"] = True
        return result


def fan_state(cache, controller):
    """Controller state plus the sidecar target and telemetry evidence it depends on.

    The fan backend and the telemetry poller can use different protocols against the same
    configured BMC. Keep those identities beside each other instead of letting a raw fan-duty
    command or an old sensor sample look like proof of closed-loop control.
    """
    state = controller.state()
    snapshot = cache.snapshot()
    state["sidecar"] = {
        "host": cache.config.get("host"),
        "protocol": snapshot.get("protocol"),
        "backend": state.get("backend"),
        "driver": state.get("driver"),
        "reachable": snapshot.get("reachable"),
        "stale": snapshot.get("stale"),
        "observed_at": snapshot.get("observed_at"),
        "last_good_sample_at": snapshot.get("last_good_sample_at") or snapshot.get("observed_at"),
        "sample_age_s": snapshot.get("sample_age_s"),
        "error": snapshot.get("error"),
    }
    if snapshot.get("stale") or not snapshot.get("reachable"):
        # fans.tick reaches the same conclusion on its next step; this response must not
        # call the loop active merely because the controller has not seen the newer age yet.
        state["closed_loop_active"] = False
        state["sample_fresh"] = False
    return state


def handler_for(cache, fans=None, dumper=None):
    dumper = dumper or Dumper(cache)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urlsplit(self.path)
            if parsed.path == "/fans" and not parsed.query:
                if fans is None or not cache.config.get("enabled"):
                    self.reply(503, {"error": "fans_unavailable"})
                else:
                    self.reply(200, fan_state(cache, fans))
                return
            if parsed.path == "/thermal-policy" and not parsed.query:
                if fans is None or not cache.config.get("enabled"):
                    self.reply(503, {"error": "fans_unavailable"})
                else:
                    self.reply(200, fans.policy())
                return
            if parsed.path == "/thermal-tuning":
                # The tuning history's summary and the rule-based suggestion (tuning.py); with
                # ?since=<unix seconds>, also whether temperatures stayed in bounds since then.
                since = parsed.query[len("since="):] if parsed.query.startswith("since=") else None
                if parsed.query and (since is None or not since.isascii() or not since.isdecimal()
                                     or len(since) > 12):
                    self.send_error(400)
                elif fans is None or not cache.config.get("enabled"):
                    self.reply(503, {"error": "fans_unavailable"})
                else:
                    self.reply(200, tuning.report(fans, int(since) if since is not None else None))
                return
            if parsed.path == "/thermal-samples":
                # The fan controller's tuning history verbatim: the measurement experiment loop's
                # telemetry source (services/kvm-hub/experiment_orchestrator.py). With
                # ?since=<unix seconds>, only the samples after that time.
                since = parsed.query[len("since="):] if parsed.query.startswith("since=") else None
                if parsed.query and (since is None or not since.isascii() or not since.isdecimal()
                                     or len(since) > 12):
                    self.send_error(400)
                elif fans is None or not cache.config.get("enabled"):
                    self.reply(503, {"error": "fans_unavailable"})
                else:
                    data = fans.tuning_data()
                    samples = data["samples"]
                    if since is not None:
                        samples = [sample for sample in samples if sample["t"] > int(since)]
                    self.reply(200, {"samples": samples, "interval_s": data["interval_s"],
                                     "from": samples[0]["t"] if samples else None,
                                     "to": samples[-1]["t"] if samples else None})
                return
            if parsed.path == "/identity":
                # Which server this sidecar watches, for the hub's fan tuning plans (thermal_tuning.py).
                if parsed.query:
                    self.send_error(400)
                elif not cache.config.get("enabled"):
                    self.reply(503, {"error": "bmc_not_configured"})
                else:
                    try:
                        self.reply(200, cache.identity())
                    except (ProbeError, urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError,
                            ValueError, TypeError) as error:
                        self.reply(503, {"error": "identity_unavailable", "detail": str(error)[:200]})
                return
            if parsed.path not in ("/health", "/sensors", "/events", "/history"):
                self.send_error(404)
                return
            try:
                params = parse_qs(parsed.query, strict_parsing=True) if parsed.query else {}
            except ValueError:
                self.send_error(400)
                return
            if parsed.query and (parsed.path != "/events" or set(params) != {"since"} or len(params["since"]) != 1):
                self.send_error(400)
                return
            since = params.get("since", [None])[0]
            if since and (len(since) != 20 or since[4] != "-" or since[7] != "-" or
                          since[10] != "T" or since[13] != ":" or since[16] != ":" or
                          since[19] != "Z" or not all(since[i].isdigit() for i in
                          list(range(4)) + list(range(5, 7)) + list(range(8, 10)) +
                          list(range(11, 13)) + list(range(14, 16)) + list(range(17, 19)))):
                self.send_error(400)
                return
            snapshot = cache.snapshot()
            if parsed.path == "/health":
                result = {key: snapshot[key] for key in (
                    "configured", "reachable", "stale", "observed_at", "error", "protocol",
                    "power", "firmwareVersion")}
                # Whether this sidecar will accept power actions (POWER_ACTIONS=1 in the config).
                result["powerControl"] = bool(cache.config.get("power_actions"))
            elif parsed.path == "/history":
                result = {"reachable": snapshot["reachable"], "stale": snapshot["stale"],
                          "observed_at": snapshot["observed_at"], **cache.trends()}
            else:
                key = parsed.path[1:]
                result = {"reachable": snapshot["reachable"], "stale": snapshot["stale"],
                          "observed_at": snapshot["observed_at"], key: snapshot[key]}
                if key == "events" and since:
                    result[key] = [item for item in result[key] if isinstance(item.get("ts"), str) and item["ts"] >= since]
            body = json.dumps(result, separators=(",", ":"), allow_nan=False).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def reply(self, status, result):
            body = json.dumps(result, separators=(",", ":")).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if urlsplit(self.path).path == "/fans":
                self.post_fans()
                return
            if urlsplit(self.path).path == "/thermal-policy":
                self.post_thermal_policy()
                return
            if urlsplit(self.path).path == "/dump":
                self.post_dump()
                return
            # Power actions are written only when the config opts in.
            if urlsplit(self.path).path != "/power":
                self.send_error(405)
                return
            if not cache.config.get("enabled") or not cache.config.get("power_actions"):
                self.reply(403, {"error": "power_actions_disabled"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 256:
                    raise ValueError("bad length")
                action = json.loads(self.rfile.read(length)).get("action")
                if action not in RESET_TYPES:
                    raise ValueError("bad action")
            except (ValueError, AttributeError):
                self.reply(400, {"error": "invalid_power_action"})
                return
            try:
                self.reply(200, {"status": "ok", **cache.power(action)})
            except (ProbeError, urllib.error.URLError, TimeoutError, OSError, ValueError, TypeError):
                self.reply(502, {"error": "bmc_power_failed"})

        def post_fans(self):
            if fans is None or not cache.config.get("enabled"):
                self.reply(503, {"error": "fans_unavailable"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 256:
                    raise ValueError("bad length")
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict) or not set(body) <= {"mode", "profile"} or not body:
                    raise ValueError("bad body")
            except ValueError:
                self.reply(400, {"error": "invalid_fan_settings"})
                return
            try:
                fans.configure(mode=body.get("mode"), profile=body.get("profile"))
                self.reply(200, fan_state(cache, fans))
            except FanError as error:
                self.fan_error(error)

        def fan_error(self, error):
            code = str(error)
            status = 403 if code in ("fan_control_disabled", "admin_required") else \
                409 if code in ("fan_duty_unsupported", "fan_restore_unconfirmed",
                                "fan_ownership_uncertain") else 400
            self.reply(status, {"error": code, **({"detail": error.detail} if error.detail else {})})

        def post_thermal_policy(self):
            if fans is None or not cache.config.get("enabled"):
                self.reply(503, {"error": "fans_unavailable"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 1024:
                    raise ValueError("bad length")
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict) or not set(body) <= {"mode", "profile", "targets", "admin"} or \
                        not set(body) - {"admin"} or not isinstance(body.get("admin", False), bool):
                    raise ValueError("bad body")
            except ValueError:
                self.reply(400, {"error": "invalid_thermal_policy"})
                return
            targets = body.get("targets")
            try:
                self.reply(200, fans.set_policy(
                    mode=body.get("mode"), profile=body.get("profile"),
                    targets=targets if isinstance(targets, dict) or targets is None else "invalid",
                    clear_targets="targets" in body and targets is None, admin=body.get("admin", False)))
            except FanError as error:
                self.fan_error(error)

        def post_dump(self):
            if not cache.config.get("enabled"):
                self.reply(503, {"error": "bmc_not_configured"})
                return
            length = self.headers.get("Content-Length", "0")
            if not length.isdecimal() or int(length) > 256:
                self.reply(400, {"error": "invalid_dump_request"})
                return
            self.rfile.read(int(length))
            try:
                self.reply(200, dumper.run())
            except DumpBusy as busy:
                result = {"error": busy.code}
                if busy.retry_after:
                    result["retry_after_s"] = busy.retry_after
                self.reply(409 if busy.code == "dump_in_progress" else 429, result)

        def log_message(self, _format, *_args):
            pass

    return Handler


def control_loop(cache, stop, fans, exit=os._exit):
    """The poll thread's last-resort guard. The loop drives every fan tick, so its death must
    never be silent: while the hub holds the fans, only fans.tick seeing stale telemetry hands
    them back, and a dead loop pins the last duty forever. Whatever escapes the loop — or the
    loop returning without being asked to stop — exits the service non-zero: systemd's
    Restart=on-failure brings the controller back up, and ExecStopPost hands the fans to the
    BMC in the meantime. A bug this cannot recover from is still written to the journal."""
    try:
        cache.run(stop, fans)
    except Exception as error:
        # During a requested shutdown the finally in main() already hands the fans back;
        # the forced exit is for a loop that dies while the service runs on.
        print(f"kvm-bmc: the poll loop died ({type(error).__name__}: {error})" +
              ("" if stop.is_set() else "; exiting so systemd restarts it"), file=sys.stderr, flush=True)
        if not stop.is_set():
            exit(1)
        return
    if not stop.is_set():
        print("kvm-bmc: the poll loop ended without being stopped; exiting so systemd restarts it",
              file=sys.stderr, flush=True)
        exit(1)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="/etc/kvm/bmc.conf")
    parser.add_argument("--port", type=int, default=8002)
    args = parser.parse_args(argv)
    config = read_config(args.config)
    cache = SnapshotCache(config)
    fans = FanController(config) if config["enabled"] else None
    stop = threading.Event()
    thread = threading.Thread(target=control_loop, args=(cache, stop, fans), daemon=True)
    thread.start()

    def terminate(_signal, _frame):
        raise SystemExit(0)

    # SIGTERM must unwind through `finally` so the fans are handed back.
    signal.signal(signal.SIGTERM, terminate)
    try:
        with ThreadingHTTPServer(("127.0.0.1", args.port), handler_for(cache, fans)) as server:
            server.serve_forever()
    finally:
        stop.set()
        thread.join(timeout=5)
        if fans is not None:
            fans.shutdown("the BMC sidecar stopped")


if __name__ == "__main__":
    main()
