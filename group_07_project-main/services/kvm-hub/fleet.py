"""The fleet view: every configured server's health at a glance, plus an agent-written summary.

A poller runs server_overview on every server in bmc-targets.ini (read-only, in
parallel) every `poll_seconds` (the [hub] section; default 120) and keeps the
latest snapshot of each. The console's Servers page and the Overview tab read
those snapshots, so opening the page never waits on a slow BMC. Each server's
state and attention list also go to fleet-servers.json, which the hub monitor
reads to notify people.

The summary comes from the hub's own agent (agent.py): it gets the snapshots,
may look closer with read-only tools, and answers with a headline, one line
per server and up to three next steps. It is written again when a person asks,
and on its own (SUMMARY_AUTO=1) when a server's state or attention list
changes, at most once every MIN_SUMMARY_GAP_S.
"""

import json
import os
from pathlib import Path
import re
import threading
import time

import node_metrics
import telemetry_history
import server as mcp  # services/kvm-mcp/server.py
from ipmi import IpmiError

DEFAULT_POLL_S = 120
MIN_SUMMARY_GAP_S = 300
SUMMARY_STEPS = 6
CHECK_TIMEOUT_S = 90
CALLER = {"name": "fleet-monitor", "access": "read"}
STATES = ("unreachable", "attention", "off", "ok", "unknown")  # most to least urgent

SUMMARY_PROMPT = """\
Write the fleet summary shown at the top of the hub's Servers page, for the person who looks after these
servers. Below is the latest health snapshot of every server, gathered moments ago (JSON). Rely on it; call
a read-only tool only if something in it is unclear and one call would settle it (for example the event
log behind an alert). Do not repeat raw numbers that are fine.

Reply in exactly this plain-text format, no markdown:
HEADLINE: <one sentence on the fleet as a whole: how many servers are fine, and what needs a person first>
<server name>: <one short line: its state and the single thing worth knowing>
(one such line for every server, in the order given)
NEXT: <a concrete next step>   (zero to three NEXT lines, most urgent first; none if all is well)

Snapshot:
"""


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def classify(snapshot):
    """unreachable / attention / off / ok, from one server_overview."""
    if snapshot.get("error"):
        return "unreachable"
    if snapshot.get("attention"):
        return "attention"
    power = snapshot.get("power")
    if power == "off":
        return "off"
    if power == "on":
        return "ok"
    return "unknown"


def fingerprint(servers):
    """What the summary depends on: each server's state and attention list (not readings that drift)."""
    return json.dumps([[s["name"], s["state"], sorted(s.get("attention") or [])] for s in servers])


def parse_summary(text, names):
    """HEADLINE / per-server / NEXT lines -> parts. Unparsable lines go to `other`."""
    headline, notes, steps, other = "", {}, [], []
    lookup = {name.lower(): name for name in names}
    for raw in (text or "").splitlines():
        line = raw.strip().lstrip("-*• ").strip()
        if not line:
            continue
        key, sep, rest = line.partition(":")
        rest = rest.strip().strip("*`").strip()
        key_clean = key.strip().strip("*`").strip()
        if sep and key_clean.upper() == "HEADLINE" and not headline:
            headline = rest.strip()
        elif sep and key_clean.upper() == "NEXT":
            if rest.strip() and len(steps) < 3:
                steps.append(rest.strip())
        elif sep and key_clean.lower() in lookup and rest.strip():
            notes[lookup[key_clean.lower()]] = rest.strip()
        else:
            other.append(line)
    if not headline and other:
        headline = other.pop(0)
    return {"headline": headline, "servers": notes, "next": steps, "other": other}


class Fleet:
    def __init__(self, hub, agents=None, state_dir=None, poll_seconds=None, clock=time.time):
        self.hub = hub
        self.agents = agents
        self.clock = clock
        configured = (hub.config.get("hub") or {}).get("poll_seconds")
        self.poll_seconds = int(poll_seconds or configured or os.environ.get("KVM_FLEET_POLL_S") or DEFAULT_POLL_S)
        self.state_dir = Path(state_dir or (agents.state_dir if agents else "/var/lib/kvm/agent"))
        self.snapshots = {}
        self.checking = set()
        self.lock = threading.Lock()
        self.summary_lock = threading.Lock()
        self.summary_running = False
        self.summary = self._load_summary()
        self.last_poll = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        # Set by kvm-hub (hardware_profile.py): name -> {open, questions} for the "info needed" marker,
        # and hooks run in the background after each check (name, snapshot).
        self.info_needed = None
        self.after_check = []
        self.telemetry = telemetry_history.TelemetryHistory(self.state_dir, clock=clock)
        self.node_metrics = node_metrics.NodeMetrics(hub, clock=clock, recorder=self.telemetry.record_usage)
        self._metrics_thread = None

    # Snapshots ------------------------------------------------------------------------

    def describe(self, name):
        target = self.hub.targets[name]
        entry = {"name": name, "host": target["host"], "description": target.get("description") or "",
                 "access": target["access"], "endpoint": mcp.target_config.control_endpoint(target),
                 "memtest_image": target.get("memtest_image") or None}
        found = self.hub.detections.get(name) or {}
        driver = self.hub.drivers.get(name)
        entry["bmc"] = (driver.family if driver else None) or found.get("family")
        entry["vendor"] = found.get("vendor")
        entry["board"] = (found.get("identity") or {}).get("board")
        return entry

    def check(self, name):
        """One server_overview, reduced to what the fleet view shows."""
        started = self.clock()
        snapshot = self.describe(name)
        try:
            overview, _ = self.hub.call("server_overview", {"server": name, "events": 5}, caller=CALLER)
        except (IpmiError, mcp.ToolError) as error:
            snapshot.update(error=str(error), attention=[], power=None)
        except Exception as error:  # a broken driver must not stop the poller
            snapshot.update(error=f"{type(error).__name__}: {error}", attention=[], power=None)
        else:
            chassis = overview.get("chassis") or {}
            sensors = overview.get("sensors") or {}
            events = overview.get("recent_events") or {}
            snapshot.update(self.describe(name))  # detection may have just happened
            snapshot["power"] = chassis.get("power") if not chassis.get("error") else None
            snapshot["attention"] = list(overview.get("attention") or [])
            if chassis.get("error"):
                snapshot["error"] = chassis["error"]
            snapshot["hottest"] = sensors.get("hottest") if isinstance(sensors, dict) else None
            snapshot["sensor_count"] = sensors.get("count") if isinstance(sensors, dict) else None
            if isinstance(sensors, dict) and sensors.get("error") and not snapshot.get("error"):
                snapshot["attention"].append("sensors unreadable: " + sensors["error"])
            if isinstance(sensors, dict):
                try:
                    self.telemetry.record_sensors(name, sensors.get("readings"), at=self.clock())
                except Exception:
                    pass  # history must never break the fleet check
            fan = overview.get("fan_mode")
            snapshot["fan_mode"] = fan if isinstance(fan, str) else None
            if isinstance(events, dict) and not events.get("error"):
                snapshot["events"] = [{key: event.get(key) for key in ("date", "time", "sensor", "event")}
                                      for event in (events.get("events") or [])[-3:]]
                snapshot["sel_percent_used"] = events.get("percent_used")
            self.check_power_supplies(name, snapshot)
        snapshot["state"] = classify(snapshot)
        snapshot["checked"] = now_iso()
        snapshot["checked_epoch"] = self.clock()
        snapshot["duration_s"] = round(self.clock() - started, 1)
        with self.lock:
            self.snapshots[name] = snapshot
            self.checking.discard(name)
        self.publish()
        for hook in self.after_check:
            threading.Thread(target=hook, args=(name, dict(snapshot)), daemon=True).start()
        return snapshot

    def check_power_supplies(self, name, snapshot):
        """Add the power supply summary (power_supply_status) and its attention items to a snapshot.
        A fault, or fewer supplies detected than expected, puts the server in attention."""
        try:
            summary, _ = self.hub.call("power_supply_status", {"server": name, "events": 0}, caller=CALLER)
        except (IpmiError, mcp.ToolError) as error:
            snapshot["power_supplies"] = {"error": str(error)}
            return
        except Exception as error:  # a broken driver must not stop the poller
            snapshot["power_supplies"] = {"error": f"{type(error).__name__}: {error}"}
            return
        snapshot["power_supplies"] = {key: summary.get(key) for key in (
            "expected", "expected_source", "expected_confirmed", "desired", "desired_source",
            "desired_confirmed", "bay_count", "bay_count_source",
            "bay_count_confirmed", "detected", "installed", "assessment", "numbering_disagreement",
            "ok", "fault", "warning", "not_detected", "unknown", "text", "source")}
        fields = ("name", "status", "detail", "state", "model", "capacity_w", "source")
        snapshot["power_supplies"]["supplies"] = [
            {key: row[key] for key in fields if key in row} for row in summary.get("supplies") or []]
        for item in summary.get("attention") or []:
            if item not in snapshot["attention"]:
                snapshot["attention"].append(item)

    def publish(self):
        """Write each server's state and attention list to fleet-servers.json for the hub monitor
        (services/kvm-monitor), which turns them into notifications. Best effort, atomic.
        A server not checked yet is listed with checked = None, so it is not taken as removed."""
        servers = [{key: server.get(key) for key in ("name", "host", "state", "attention", "error", "checked")}
                   for server in self.servers()]
        record = {"updated_epoch": self.clock(), "poll_seconds": self.poll_seconds, "servers": servers}
        temp = self.state_dir / f"fleet-servers.json.{threading.get_ident()}.tmp"
        try:
            text = json.dumps(record, default=str)      # an odd value from a driver must not stop the check
            self.state_dir.mkdir(parents=True, exist_ok=True)
            temp.write_text(text)
            os.replace(temp, self.state_dir / "fleet-servers.json")
        except (OSError, TypeError, ValueError):
            try:
                temp.unlink()
            except OSError:
                pass

    def refresh(self, names=None, wait=True):
        """Check servers in parallel. wait=False returns at once; the page polls."""
        names = [name for name in (names or sorted(self.hub.targets)) if name in self.hub.targets]
        with self.lock:
            names = [name for name in names if name not in self.checking]
            self.checking.update(names)
        threads = [threading.Thread(target=self.check, args=(name,), daemon=True) for name in names]
        for thread in threads:
            thread.start()
        if wait:
            deadline = time.monotonic() + CHECK_TIMEOUT_S
            for thread in threads:
                thread.join(max(0.1, deadline - time.monotonic()))
        self.last_poll = now_iso()
        return names

    def servers(self):
        """Every configured server, worst first, with its latest snapshot (or a placeholder)."""
        with self.lock:
            snapshots = dict(self.snapshots)
            checking = set(self.checking)
        out = []
        for name in sorted(self.hub.targets):
            snapshot = dict(snapshots.get(name) or {**self.describe(name), "state": "unknown", "attention": [],
                                                    "checked": None})
            snapshot["checking"] = name in checking
            if self.info_needed is not None:
                snapshot["info_needed"] = self.info_needed(name)
            metrics = self.node_metrics.snapshot(name)
            if metrics is not None:
                snapshot.update(metrics)
            out.append(snapshot)
        out.sort(key=lambda s: (STATES.index(s["state"]) if s["state"] in STATES else len(STATES), s["name"]))
        return out

    def status(self):
        servers = self.servers()
        counts = {state: 0 for state in STATES}
        for server in servers:
            counts[server["state"]] = counts.get(server["state"], 0) + 1
        values = self.agents.config.load() if self.agents else {"PROVIDER": "off"}
        summary = dict(self.summary or {})
        if summary:
            summary["stale"] = summary.get("fingerprint") != fingerprint(servers)
            summary.pop("fingerprint", None)
        supplies = [server.get("power_supplies") or {} for server in servers]
        def intended(entry):
            desired = entry.get("desired")
            return entry.get("expected") if desired is None else desired
        power = {"servers_with_fault": sum(1 for entry in supplies if entry.get("fault")),
                 "servers_short": sum(1 for entry in supplies if intended(entry) is not None
                                      and (entry.get("detected") or 0) < intended(entry)),
                 "faults": sum(entry.get("fault") or 0 for entry in supplies),
                 "warnings": sum(entry.get("warning") or 0 for entry in supplies),
                 "expected_unknown": sum(1 for entry in supplies if entry and not entry.get("error")
                                         and intended(entry) is None)}
        info = sum(1 for server in servers if (server.get("info_needed") or {}).get("open"))
        return {"servers": servers, "counts": counts, "total": len(servers), "poll_seconds": self.poll_seconds,
                "power_supplies": power, "info_needed": info,
                "last_poll": self.last_poll,
                "summary": summary or None, "summary_running": self.summary_running,
                "agent": {"provider": values.get("PROVIDER", "off"), "auto": values.get("SUMMARY_AUTO", "1") == "1"}}

    # The agent's summary ------------------------------------------------------------

    def _load_summary(self):
        try:
            return json.loads((self.state_dir / "fleet-summary.json").read_text())
        except (OSError, ValueError):
            return None

    def _save_summary(self, record):
        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            temp = self.state_dir / "fleet-summary.json.tmp"
            temp.write_text(json.dumps(record))
            os.replace(temp, self.state_dir / "fleet-summary.json")
        except OSError:
            pass

    def agent_ready(self):
        return bool(self.agents) and self.agents.config.load().get("PROVIDER", "off") != "off"

    def start_summary(self, requested_by="console", wait=False):
        """Ask the agent for a new summary. Returns False if one is already being written."""
        if not self.agent_ready():
            raise ValueError("the hub agent is off; pick a model provider on the Hub page")
        with self.summary_lock:
            if self.summary_running:
                return False
            self.summary_running = True
        if wait:
            self._summarize(requested_by)
        else:
            threading.Thread(target=self._summarize, args=(requested_by,), daemon=True).start()
        return True

    def _summarize(self, requested_by):
        try:
            servers = self.servers()
            shown = [{key: value for key, value in server.items()
                      if key not in ("checking", "checked_epoch", "duration_s", "access")} for server in servers]
            prompt = SUMMARY_PROMPT + json.dumps(shown, indent=1, default=str)
            label = f"Write the Servers page summary ({len(servers)} servers; asked by {requested_by})"
            record = {"time": now_iso(), "epoch": self.clock(), "requested_by": requested_by,
                      "fingerprint": fingerprint(servers), "snapshot_time": self.last_poll}
            try:
                conversation = self.agents.run_once("summary", prompt, label=label, max_steps=SUMMARY_STEPS)
            except Exception as error:
                conversation, failure = None, str(error) or type(error).__name__
            else:
                failure = None
            if conversation is not None:
                text = conversation.result_text.strip()
                errors = [event["text"] for event in conversation.events if event["type"] == "error"]
                record.update(conversation=conversation.id, model=conversation.model,
                              provider=conversation.provider_name, text=text)
                if text and not errors:
                    record.update(status="ok", **parse_summary(text, [s["name"] for s in servers]))
                else:
                    failure = errors[-1] if errors else "the agent wrote nothing"
            elif failure is None:
                failure = "the hub agent is off"
            if failure:
                # Keep the last good summary on screen; record why this attempt failed.
                previous = self.summary or {}
                failed = {"error": failure, "error_time": record["time"], "error_epoch": self.clock()}
                record = {**previous, **failed} if previous.get("status") == "ok" else \
                    {**record, "status": "error", **failed}
            self.summary = record
            self._save_summary(record)
            return record
        finally:
            self.summary_running = False

    def maybe_summarize(self, wait=False):
        """After a poll: rewrite the summary if the fleet changed and the agent may do so on its own."""
        if not self.agent_ready() or self.agents.config.load().get("SUMMARY_AUTO", "1") != "1":
            return False
        servers = self.servers()
        if any(server["checked"] is None for server in servers):
            return False  # wait for a full first pass
        current = self.summary or {}
        if current.get("fingerprint") == fingerprint(servers):
            return False
        last_try = max(current.get("epoch") or 0, current.get("error_epoch") or 0)
        if last_try and self.clock() - last_try < MIN_SUMMARY_GAP_S:
            return False
        return self.start_summary("fleet change", wait=wait)

    # Poller ------------------------------------------------------------------------

    def poll_forever(self):
        if self._metrics_thread is None and self.node_metrics.configured_targets():
            self._metrics_thread = threading.Thread(target=self.node_metrics.poll_forever, daemon=True)
            self._metrics_thread.start()
        while not self._stop.is_set():
            if self.hub.targets:
                self.refresh()
                try:
                    self.maybe_summarize()
                except Exception as error:  # never let the poller die
                    print(f"fleet summary: {error}", flush=True)
            self._wake.wait(self.poll_seconds)
            self._wake.clear()

    def stop(self):
        self._stop.set()
        self._wake.set()
        self.node_metrics.stop()
        self.telemetry.stop()
