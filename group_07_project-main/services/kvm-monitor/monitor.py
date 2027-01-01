#!/usr/bin/env python3
"""Hub monitor: watch the target through kvm-web and notify people when something needs attention.

The console only shows problems while someone has it open. This service runs on
the hub, polls the same read-only status the console uses, applies the same
alert rules (web/console_status.js, checked against alert-cases.json), and
sends a notification when an alert is raised, escalates, stays unresolved, or
clears. Its state is written to a file that kvm-web serves as /api/alerts.
"""

import argparse
from datetime import datetime, timezone
from email.message import EmailMessage
import json
import math
import os
from pathlib import Path
import re
import smtplib
import ssl
import sys
import time
import urllib.error
import urllib.request


class MonitorError(Exception):
    pass


# ---------------------------------------------------------------- alert rules
# Mirrors consoleAlerts() in web/console_status.js. Both are checked against
# alert-cases.json, so change them together.

def sensor_tone(status):
    text = status.lower() if isinstance(status, str) else ""
    if "crit" in text or "fail" in text or "fatal" in text or text == "error":
        return "fault"
    if "warn" in text or "degrad" in text:
        return "warn"
    return "ok"


def number_text(value):
    """Format a reading the way JavaScript does: 78.0 -> "78"."""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


# Why the input emulator is not ready, by the observation's input.state
# (docs/HID-LINK.md). The console words them the same way.
INPUT_EMULATOR_PROBLEMS = {
    "closed": "The hub cannot open its link to the input emulator.",
    "no_status": "The input emulator sends no status. Check that it is powered, that its GP0 is wired "
                 "to the hub's RX, and that it runs firmware 1.1 or later.",
    "stale": "The input emulator stopped sending status.",
    "not_enumerated": "The target has not enumerated the input emulator's USB keyboard and mouse.",
    "not_receiving": "The input emulator does not receive the hub's frames. Check the wire from the "
                     "hub's TX to its GP1.",
}


def input_evidence(link):
    """Normalize the newer input evidence table, keeping null as unknown."""
    evidence = link.get("evidence") if isinstance(link.get("evidence"), dict) else {}
    binding = evidence.get("configured_binding") if isinstance(evidence.get("configured_binding"), dict) else {}
    host = evidence.get("host_attachment") if isinstance(evidence.get("host_attachment"), dict) else {}
    local = evidence.get("local_transport") if isinstance(evidence.get("local_transport"), dict) else {}
    return {
        "binding": binding.get("state") or "unknown",
        "controller_available": binding.get("controller_available") if isinstance(
            binding.get("controller_available"), bool) else None,
        "host_state": host.get("state") or "unknown",
        "host_configured": host.get("configured") if isinstance(host.get("configured"), bool) else None,
        "host_suspended": host.get("suspended") if isinstance(host.get("suspended"), bool) else None,
        "local_open": local.get("open") if isinstance(local.get("open"), bool) else None,
        "transport_ready": evidence.get("transport_ready") if isinstance(
            evidence.get("transport_ready"), bool) else None,
    }


def input_problem(link):
    """The first missing input layer, worded as in web/console_status.js."""
    if link.get("transport") == "uart":
        return INPUT_EMULATOR_PROBLEMS.get(link.get("state"), INPUT_EMULATOR_PROBLEMS["closed"])
    evidence = input_evidence(link)
    if evidence["controller_available"] is False or evidence["host_state"] == "unavailable":
        return "No USB device controller is available on the hub for keyboard and mouse output."
    if evidence["binding"] == "unconfigured":
        return "The USB keyboard and mouse gadget is not configured on the hub."
    if evidence["binding"] == "unbound":
        return "The USB keyboard and mouse gadget is not bound to a device controller."
    if evidence["local_open"] is False:
        return "The hub's keyboard and mouse gadget endpoints are not open."
    if evidence["host_state"] == "not attached":
        return "The bound USB gadget reports no attached host; this does not prove that the cable is absent."
    if evidence["host_suspended"] is True:
        return "The USB host has suspended the gadget, so input reports cannot flow now."
    if evidence["host_configured"] is False:
        return "The attached USB host has not configured the keyboard and mouse gadget."
    if evidence["transport_ready"] is None:
        return "The USB host state is unknown, so input readiness is unproven."
    return "The USB gadget input transport is not ready."


def input_needs_attention(link):
    if "evidence" in link:
        return input_evidence(link)["transport_ready"] is not True
    return link.get("ready") is False


def input_alert_title(link):
    if "evidence" in link and input_evidence(link)["transport_ready"] is None:
        return "Keyboard and mouse output readiness unproven"
    return "Keyboard and mouse output unavailable"


def evaluate(state):
    """Return the alerts for one status snapshot, faults first."""
    alerts = []

    def add(alert_id, severity, title, detail, tab=None):
        alerts.append({"id": alert_id, "severity": severity, "title": title, "detail": detail, "tab": tab})

    if "observation" in state and state["observation"] is None:
        add("hub_status", "fault", "Hub status unavailable", "The hub did not return power and video status.")
    observation = state.get("observation") if isinstance(state.get("observation"), dict) else {}
    power = observation.get("power", {}).get("state") if isinstance(observation.get("power"), dict) else None
    video = observation.get("video_health")
    if state.get("capture_node_expected") and isinstance(video, dict) and video.get("ok") is False:
        add("capture_node_stale", "warn", "Capture node stream unavailable",
            "The hub is not receiving fresh frames from the remote capture node.", "monitoring")
    if isinstance(video, dict) and video.get("ok") is False and power != "off" and not state.get("capture_node_expected"):
        add("video_stale", "warn", "No fresh video from the target",
            "The target reports power on but frames are not arriving." if power == "on"
            else "Frames are not arriving and the power state is unknown.")
    link = observation.get("input")
    hardware = observation.get("hardware") if isinstance(observation.get("hardware"), dict) else {}
    if isinstance(link, dict) and input_needs_attention(link):
        detail = input_problem(link) if link.get("transport") == "uart" or "evidence" in link else (
            "The hub USB device port is not attached to a target."
            if hardware.get("usb_udc_state") == "not attached"
            else "The USB gadget endpoints on the hub are not open.")
        add("input_unavailable", "warn", input_alert_title(link), detail, "control")
    netboot = state.get("netboot")
    if isinstance(netboot, dict) and netboot.get("controlStatus") == "failed":
        add("netboot_failed", "fault", "Netboot change failed",
            netboot.get("controlError") or "See the Boot section.", "boot")
    if isinstance(netboot, dict) and netboot.get("catalogStatus") == "degraded":
        add("netboot_catalog", "fault", "Boot catalog not loaded",
            netboot.get("catalogError") or "See the Boot section.", "boot")
    capabilities = state.get("capabilities")
    if isinstance(capabilities, dict) and capabilities.get("bmc") is True and "bmc" in state:
        bmc = state["bmc"]
        if not isinstance(bmc, dict) or bmc.get("reachable") is not True:
            add("bmc_unreachable", "fault", "BMC unreachable", "Falling back to IP-KVM control only.", "monitoring")
        elif bmc.get("stale") is not False:
            add("bmc_stale", "warn", "BMC readings are stale",
                "The last successful poll is too old to trust.", "monitoring")
        else:
            readings = state.get("bmcSensors")
            sensors = readings.get("sensors") if isinstance(readings, dict) else None
            sensors = sensors if isinstance(sensors, list) else []
            flagged = [(sensor, sensor_tone(sensor.get("status") if isinstance(sensor, dict) else None))
                       for sensor in sensors]
            flagged = sorted([item for item in flagged if item[1] != "ok"], key=lambda item: item[1] != "fault")
            for sensor, tone in flagged[:5]:
                value = sensor.get("value")
                reading = f"{number_text(value)} {sensor.get('unit') or ''}".strip() if is_number(value) else "no reading"
                name = sensor.get("name") or sensor.get("id") or "Sensor"
                add(f"sensor:{sensor.get('id') or name}", tone, f"{name} {str(sensor.get('status')).lower()}",
                    f"BMC reports {reading}.", "monitoring")
            if len(flagged) > 5:
                add("sensors_more", "warn", f"{len(flagged) - 5} more sensor(s) flagged",
                    "Open the BMC section for the full list.", "monitoring")
    finding = observation.get("memory_finding")
    if isinstance(finding, dict) and is_number(finding.get("confidence")) and finding["confidence"] >= 0.7:
        add("memory_finding", "fault", f"Memory finding at {finding.get('slot_label') or 'an unknown slot'}",
            f"Recorded {finding.get('recorded_at') or 'at an unknown time'} with confidence {finding['confidence']:.2f}.",
            "diagnose")
    return sorted(alerts, key=lambda alert: alert["severity"] != "fault")


def unreadable_in_status(state):
    """A test for the alert ids this status snapshot cannot decide: their source did not answer, so
    their absence from evaluate() and evaluate_thermal_camera() does not mean they are over. A
    feature reported off is not unreadable, so its alerts still clear."""
    ids, prefixes = set(), []
    if "observation" in state and not isinstance(state["observation"], dict):
        ids |= {"input_unavailable", "memory_finding",
                "capture_node_stale" if state.get("capture_node_expected") else "video_stale"}
    if "netboot" in state and not isinstance(state["netboot"], dict):
        ids |= {"netboot_failed", "netboot_catalog"}
    capabilities = state.get("capabilities")
    if "capabilities" in state and not isinstance(capabilities, dict):
        ids |= {"bmc_unreachable", "bmc_stale", "sensors_more"}
        prefixes = ["sensor:", "thermal_camera:"]
    elif isinstance(capabilities, dict):
        if capabilities.get("bmc") is True:
            bmc, readings = state.get("bmc"), state.get("bmcSensors")
            current = isinstance(bmc, dict) and bmc.get("reachable") is True and bmc.get("stale") is False
            if not current:
                ids.add("bmc_stale")
            if not current or not (isinstance(readings, dict) and isinstance(readings.get("sensors"), list)):
                ids.add("sensors_more")
                prefixes.append("sensor:")
        if capabilities.get("thermal_camera") is True:
            reading = state.get("thermalCamera")
            if not isinstance(reading, dict) or reading.get("stale") is not False:
                prefixes.append("thermal_camera:")
    return lambda alert_id: alert_id in ids or alert_id.startswith(tuple(prefixes))


# ---------------------------------------------------------------- the fleet

FAULT_WORDS = re.compile(r"critical|non-recoverable|fatal|fault|unreachable|bus error|failed", re.IGNORECASE)


def alert_key(item):
    """A stable id for one attention line: drop its detail after a colon, a leading count and a
    trailing status, so
    "2 PCIe bus error(s) in the event log, newest ...: ..." stays one alert as errors accumulate."""
    head = re.sub(r"^\d+\s+", "", item.split(":", 1)[0]).strip().lower()
    # "GPU 0 is warning" and "GPU 0 is critical" are one alert that escalates.
    head = re.sub(r"\s+is\s+[a-z-]+$", "", head)
    return re.sub(r"[^a-z0-9]+", "-", re.sub(r"\bnewest .*$", "", head)).strip("-")[:80]


def evaluate_fleet(fleet, now, stale_after=None, unread=None):
    """Alerts for every server the hub's fleet poller watches (kvm-hub/fleet.py), from
    fleet-servers.json: unreachable BMCs, and each line of a server's attention list.

    `unread`, when given, collects what could not be checked: the names of unreachable servers
    and of those not checked yet (checked is null), or None when the whole snapshot is stale."""
    if not isinstance(fleet, dict) or not isinstance(fleet.get("servers"), list):
        return []
    alerts = []

    def add(alert_id, severity, title, detail):
        alerts.append({"id": alert_id, "severity": severity, "title": title, "detail": detail, "tab": "servers"})

    poll = fleet.get("poll_seconds")
    poll = min(max(poll, 1), 3600) if is_number(poll) and math.isfinite(poll) else 120
    stale_after = stale_after or max(600, 5 * poll)
    updated = fleet.get("updated_epoch")
    # NaN, and a time far in the future (a broken clock), would otherwise never go stale.
    if not is_number(updated) or not math.isfinite(updated) or not -stale_after <= now - updated <= stale_after:
        add("fleet:stale", "warn", "Server checks have stopped",
            "The hub has not checked its BMC servers recently; is kvm-hub running?")
        if unread is not None:
            unread.add(None)
        return alerts
    names = set()
    for server in fleet["servers"][:256]:
        if not isinstance(server, dict) or not isinstance(server.get("name"), str):
            continue
        name = server["name"].strip()[:64]
        if not name or name in names:
            continue
        names.add(name)
        if "checked" in server and server["checked"] is None:    # not checked since kvm-hub started
            if unread is not None:
                unread.add(name)
            continue
        if server.get("state") == "unreachable":
            if unread is not None:
                unread.add(name)
            add(f"fleet:{name}:unreachable", "fault", f"{name}: BMC unreachable",
                str(server.get("error") or "No answer from its BMC.")[:300])
            continue
        seen = set()
        attention = server.get("attention")
        for item in (attention if isinstance(attention, list) else [])[:20]:
            if not isinstance(item, str) or not item.strip():
                continue
            key = alert_key(item) or "attention"
            if key in seen:
                continue
            seen.add(key)
            add(f"fleet:{name}:{key}", "fault" if FAULT_WORDS.search(item) else "warn",
                f"{name}: {item.split(':', 1)[0][:120]}", item[:300])
    return alerts


ROUTINE_STALE_S = 2 * 86400 + 6 * 3600   # a daily sweep, with a day's slack
# The routine sweep's findings that the fleet checks above do not already raise.
ROUTINE_KINDS = {"sel_critical": "New critical BMC events", "sel_full": "BMC event log nearly full"}


def evaluate_routine(state, now):
    """Alerts from the hub agent's daily routine sweep (kvm-hub/routine.py, routine.json): its event-log
    findings, and a sweep that has stopped running while it is enabled. Warnings only: the sweep
    runs once a day, so its findings stay until the next one and must not repeat every hour."""
    if not isinstance(state, dict):
        return []
    alerts = []
    last = state.get("last_run") if isinstance(state.get("last_run"), dict) else {}
    finished = last.get("finished_epoch")
    if state.get("enabled") is True and is_number(finished) and math.isfinite(finished) \
            and now - finished > ROUTINE_STALE_S:
        alerts.append({"id": "routine:stale", "severity": "warn", "title": "The daily routine check has stopped",
                       "detail": f"The hub agent's last sweep finished {last.get('finished') or 'long ago'}; is "
                                 "kvm-routine.timer enabled?", "tab": "servers"})
    findings = state.get("findings") if isinstance(state.get("findings"), dict) else {}
    seen = set()
    for finding in list(findings.values())[:256]:
        if not isinstance(finding, dict) or finding.get("kind") not in ROUTINE_KINDS:
            continue
        server = str(finding.get("server") or "").strip()[:64]
        alert_id = f"routine:{server}:{finding['kind']}"
        if not server or alert_id in seen:
            continue
        seen.add(alert_id)
        alerts.append({"id": alert_id, "severity": "warn", "title": f"{server}: {ROUTINE_KINDS[finding['kind']]}",
                       "detail": str(finding.get("text") or "")[:300], "tab": "servers"})
    return alerts


def evaluate_thermal_camera(state):
    """Alerts from the thermal camera (kvm-thermal-camera, read through kvm-web's
    /api/thermal-camera/reading when /api/capabilities says it is on): each named region whose
    hottest point is over its threshold, and a camera that stopped sending frames. The camera works
    out the region states; this only words them (docs/THERMAL-CAMERA.md)."""
    if "thermalCamera" not in state:
        return []
    reading = state["thermalCamera"]
    if not isinstance(reading, dict) or reading.get("stale") is not False:
        error = reading.get("error") if isinstance(reading, dict) else None
        return [{"id": "thermal_camera:stale", "severity": "warn", "title": "Thermal camera not sending frames",
                 "detail": str(error or "The hub has no fresh frame from its thermal camera.")[:300],
                 "tab": "thermal-camera"}]
    alerts = []
    seen = set()
    for item in (reading.get("alerts") if isinstance(reading.get("alerts"), list) else [])[:16]:
        if not isinstance(item, dict) or item.get("severity") not in ("warning", "critical"):
            continue
        region = item.get("region")
        if not isinstance(region, str) or not re.match(r"^[a-z0-9][a-z0-9_-]{0,31}$", region) or region in seen:
            continue
        seen.add(region)
        hottest = f"{number_text(item['max_c'])} °C" if is_number(item.get("max_c")) else "an unknown temperature"
        limit = f" (threshold {number_text(item['threshold_c'])} °C)" if is_number(item.get("threshold_c")) else ""
        alerts.append({"id": f"thermal_camera:{region}", "severity": "fault" if item["severity"] == "critical" else "warn",
                       "title": f"Thermal camera: {region} is {'critical' if item['severity'] == 'critical' else 'hot'}",
                       "detail": f"The hottest point in {region} reads {hottest}{limit}.", "tab": "thermal-camera"})
    return alerts


UNREADABLE = "unreadable"


def read_fleet(path):
    """The fleet poller's latest snapshot; None when there is none (no kvm-hub, or no servers),
    UNREADABLE when the file is there but cannot be read, is too large or is not JSON."""
    if not path:
        return None
    limit = 2 * 1024 * 1024
    try:
        with open(path, "rb") as handle:
            data = handle.read(limit + 1)     # never read more than the limit into memory
    except FileNotFoundError:
        return None
    except OSError:
        return UNREADABLE
    if len(data) > limit:
        return UNREADABLE
    try:
        return json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return UNREADABLE


# ---------------------------------------------------------------- tracking

class Tracker:
    """Turns per-poll alerts into raised / escalated / reminder / cleared events.

    An alert is raised only after it has been seen on `raise_after` consecutive
    polls and cleared after `clear_after` polls without it, so one bad sample
    does not page anyone. Unresolved faults are repeated every `remind_s`.
    A poll that could not read an alert's source (`unreadable`) is not a poll
    without it: the alert stays open, and its reminder says "last known".
    A pending alert still has to be seen on consecutive polls.
    """

    def __init__(self, raise_after=2, clear_after=2, remind_s=3600):
        self.raise_after = max(1, raise_after)
        self.clear_after = max(1, clear_after)
        self.remind_s = remind_s
        self.seen = {}      # id -> consecutive polls present (not yet raised)
        self.first = {}     # id -> when the current run started
        self.missing = {}   # id -> consecutive polls absent (raised)
        self.active = {}    # id -> alert with since / raised_at / notified_at

    def update(self, alerts, now, unreadable=lambda alert_id: False):
        events = []
        current = {alert["id"]: alert for alert in alerts}
        for alert_id, alert in current.items():
            if alert_id in self.active:
                record = self.active[alert_id]
                self.missing.pop(alert_id, None)
                escalated = record["severity"] == "warn" and alert["severity"] == "fault"
                record.update(severity=alert["severity"], title=alert["title"], detail=alert["detail"], tab=alert["tab"])
                if escalated:
                    record["notified_at"] = now
                    events.append(self._event("escalated", record, now))
                elif self._reminder_due(record, now):
                    record["notified_at"] = now
                    events.append(self._event("reminder", record, now))
                continue
            self.seen[alert_id] = self.seen.get(alert_id, 0) + 1
            self.first.setdefault(alert_id, now)
            if self.seen[alert_id] >= self.raise_after:
                record = {**alert, "since": self.first.pop(alert_id), "raised_at": now, "notified_at": now}
                self.seen.pop(alert_id)
                self.active[alert_id] = record
                events.append(self._event("raised", record, now))
        for alert_id in list(self.seen):
            if alert_id not in current:
                self.seen.pop(alert_id)
                self.first.pop(alert_id, None)
        for alert_id in list(self.active):
            if alert_id in current:
                continue
            if unreadable(alert_id):
                record = self.active[alert_id]
                if self._reminder_due(record, now):
                    record["notified_at"] = now
                    event = self._event("reminder", record, now)
                    event["title"] += " (last known)"
                    events.append(event)
                continue
            self.missing[alert_id] = self.missing.get(alert_id, 0) + 1
            if self.missing[alert_id] >= self.clear_after:
                record = self.active.pop(alert_id)
                self.missing.pop(alert_id)
                events.append(self._event("cleared", record, now))
        return events

    def _reminder_due(self, record, now):
        return record["severity"] == "fault" and self.remind_s > 0 and now - record["notified_at"] >= self.remind_s

    @staticmethod
    def _event(kind, record, now):
        return {"event": kind, "id": record["id"], "severity": record["severity"], "title": record["title"],
                "detail": record["detail"], "at": iso(now), "since": iso(record["since"])}

    def snapshot(self):
        return [{key: (iso(value) if key in ("since", "raised_at", "notified_at") else value)
                 for key, value in record.items()}
                for record in sorted(self.active.values(), key=lambda item: (item["severity"] != "fault", item["since"]))]

    def dump(self):
        return {"active": self.active, "missing": self.missing, "seen": self.seen, "first": self.first}

    def load(self, data):
        """Restore dump() output, skipping anything malformed."""
        active = data.get("active") if isinstance(data.get("active"), dict) else {}
        for alert_id, record in active.items():
            if (isinstance(record, dict) and record.get("id") == alert_id and
                    record.get("severity") in ("fault", "warn") and
                    all(isinstance(record.get(key), str) for key in ("title", "detail")) and
                    (record.get("tab") is None or isinstance(record.get("tab"), str)) and
                    all(is_finite(record.get(key)) for key in ("since", "raised_at", "notified_at"))):
                # "tab" is optional, and legacy state may omit it entirely; validation
                # above deliberately treats that absence as no tab.
                self.active[alert_id] = {key: record.get(key) for key in
                                         ("id", "severity", "title", "detail", "tab", "since", "raised_at", "notified_at")}

        def table(name, check):
            values = data.get(name) if isinstance(data.get(name), dict) else {}
            return {key: value for key, value in values.items() if check(value)}

        counts = lambda value: isinstance(value, int) and not isinstance(value, bool) and value > 0
        self.missing = {key: value for key, value in table("missing", counts).items() if key in self.active}
        self.seen = {key: value for key, value in table("seen", counts).items() if key not in self.active}
        self.first = {key: value for key, value in table("first", is_finite).items() if key in self.seen}
        self.seen = {key: value for key, value in self.seen.items() if key in self.first}


def is_finite(value):
    return is_number(value) and math.isfinite(value)


EVENT_KEYS = ("event", "id", "severity", "title", "detail", "at", "since")


def is_event(value):
    return isinstance(value, dict) and all(isinstance(value.get(key), str) for key in EVENT_KEYS)


def iso(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------- redacted state
# /api/alerts serves the monitor's state file. Everything written there must be
# safe to render: channel types and exception class names only, never endpoint
# URLs, mail addresses, credentials or free-form error text.

def public_channel_name(value):
    """Return the safe public name for one configured channel, or None."""
    if value == "email":
        return "email"
    if isinstance(value, str) and (value == "webhook" or
                                   re.fullmatch(r"webhook:(json|slack|discord|ntfy)", value)):
        return value
    if isinstance(value, str) and value:
        return "channel"
    return None


def public_channels(values):
    """Channel types safe for the state file, deduplicated and never endpoint text."""
    channels = []
    for value in values if isinstance(values, (list, tuple)) else []:
        name = public_channel_name(value)
        if name and name not in channels:
            channels.append(name)
    return channels


def public_result_channel(name, used):
    """A result key that cannot carry an endpoint. Unknown custom names become channel-N."""
    base = name if name in ("webhook", "email", "send") else "channel"
    candidate = base
    number = 2
    while candidate in used:
        candidate = f"{base}-{number}"
        number += 1
    used.add(candidate)
    return candidate


def public_result_text(value):
    """Delivery results are outcome classes only; details can contain endpoints or credentials."""
    if value == "ok":
        return "ok"
    if isinstance(value, str):
        match = re.fullmatch(r"failed:\s*([A-Za-z][A-Za-z0-9_]{0,63})", value)
        if match:
            return f"failed: {match.group(1)}"
    return "failed: DeliveryError"


def public_delivery_results(results):
    clean = {}
    used = set()
    if not isinstance(results, dict):
        return clean
    for name, result in results.items():
        clean[public_result_channel(name, used)] = public_result_text(result)
    return clean


def expected_result_channels(channels):
    """The result keys the configured channel types must account for."""
    expected = []
    for channel in channels if isinstance(channels, (list, tuple)) else []:
        webhook = isinstance(channel, str) and (channel == "webhook" or
                                                re.fullmatch(r"webhook:(json|slack|discord|ntfy)", channel))
        key = "email" if channel == "email" else "webhook" if webhook else None
        if key and key not in expected:
            expected.append(key)
    return expected


def timed_record(wall_now, mono_now, **fields):
    """One wall-clock timestamp paired with the monotonic time used only for ages."""
    return {"at": iso(wall_now), "at_unix_ms": int(wall_now * 1000), "monotonic": mono_now, **fields}


def valid_timed_record(value, delivery=False):
    if not isinstance(value, dict) or not isinstance(value.get("at"), str) \
            or not is_finite(value.get("at_unix_ms")) or not is_finite(value.get("monotonic")):
        return False
    if delivery:
        return isinstance(value.get("results"), dict) and isinstance(value.get("ok"), bool)
    return isinstance(value.get("ok"), bool)


def public_timed(record, mono_now):
    """Public copy of a timed record: no monotonic clock value, just the age derived from it."""
    if not valid_timed_record(record):
        return None
    age = mono_now - record["monotonic"] if is_finite(mono_now) else None
    if not is_finite(age) or age < 0:
        age = None
    public = {"at": record["at"], "at_unix_ms": record["at_unix_ms"],
              "age_s": round(age, 3) if age is not None else None,
              "ok": record["ok"] is True}
    return public


def public_delivery_record(record, mono_now):
    public = public_timed(record, mono_now)
    if public is None or not valid_timed_record(record, delivery=True):
        return None
    public["results"] = public_delivery_results(record["results"])
    return public


# ---------------------------------------------------------------- notifications

def summarize(hub, events):
    """One subject line and a plain-text body for a batch of events."""
    words = {"raised": "", "escalated": "now ", "reminder": "still ", "cleared": "cleared: "}
    lines = []
    for event in events:
        state = "FAULT" if event["severity"] == "fault" else "WARN"
        if event["event"] == "cleared":
            lines.append(f"OK    cleared: {event['title']} (since {event['since']})")
        else:
            lines.append(f"{state:5} {words[event['event']]}{event['title']}: {event['detail']}")
    open_faults = [event for event in events if event["event"] != "cleared" and event["severity"] == "fault"]
    if open_faults:
        subject = f"[{hub}] {open_faults[0]['title']}" + (f" (+{len(events) - 1} more)" if len(events) > 1 else "")
    elif all(event["event"] == "cleared" for event in events):
        subject = f"[{hub}] {len(events)} alert(s) cleared"
    else:
        subject = f"[{hub}] {events[0]['title']}" + (f" (+{len(events) - 1} more)" if len(events) > 1 else "")
    return subject, "\n".join(lines)


class Notifier:
    def __init__(self, config, opener=None, smtp_factory=smtplib.SMTP):
        self.config = config
        self.opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.smtp_factory = smtp_factory

    def channels(self):
        names = []
        if self.config.get("webhook_url"):
            names.append(f"webhook:{self.config.get('webhook_format', 'json')}")
        if self.config.get("smtp_host") and self.config.get("smtp_to"):
            names.append("email")
        return names

    def send(self, events, only=None):
        """Deliver one batch to the selected channels. Returns {channel: "ok" | error text}."""
        results = {}
        for channel in ("webhook", "email"):
            if only is not None and channel not in only:
                continue
            if channel == "webhook" and not self.config.get("webhook_url"):
                continue
            if channel == "email" and not (self.config.get("smtp_host") and self.config.get("smtp_to")):
                continue
            results.update(self.send_channel(events, channel))
        return results

    def send_channel(self, events, channel):
        """Deliver one batch to one canonical channel, without touching its peers.

        The monitor uses this for retries: once a webhook or mail server has accepted a
        batch, only the channels that have not accepted it are tried again.
        """
        hub = self.config.get("hub_name", "hub")
        subject, body = summarize(hub, events)
        if channel == "webhook":
            if not self.config.get("webhook_url"):
                return {"webhook": "failed: NoDestination"}
            return {"webhook": self._attempt("webhook", self._webhook, subject, body, events)}
        if channel == "email":
            if not (self.config.get("smtp_host") and self.config.get("smtp_to")):
                return {"email": "failed: NoDestination"}
            return {"email": self._attempt("email", self._email, subject, body)}
        # Do not echo an unknown name back: a caller mistake must not become a stored key.
        return {"send": "failed: NoDestination"}

    @staticmethod
    def _attempt(channel, deliver, *args):
        # Any error counts as a failed delivery: an unexpected one (a non-ASCII SMTP password,
        # a malformed HTTP reply) must not escape and skip the retry cap and the state file.
        try:
            deliver(*args)
            return "ok"
        except (OSError, urllib.error.URLError, ValueError, smtplib.SMTPException) as error:
            return f"failed: {error.__class__.__name__}"
        except Exception as error:
            # Even unexpected exception text may quote a private endpoint or credential.
            print(f"monitor: {channel} delivery failed: {error.__class__.__name__}", file=sys.stderr)
            return f"failed: {error.__class__.__name__}"

    def _webhook(self, subject, body, events):
        url = self.config["webhook_url"]
        kind = self.config.get("webhook_format", "json")
        headers = {"Content-Type": "application/json"}
        if kind == "slack":
            data = json.dumps({"text": f"*{subject}*\n{body}"}).encode()
        elif kind == "discord":
            data = json.dumps({"content": f"**{subject}**\n{body}"[:2000]}).encode()
        elif kind == "ntfy":
            urgent = any(event["severity"] == "fault" and event["event"] != "cleared" for event in events)
            headers = {"Content-Type": "text/plain; charset=utf-8", "Title": subject.encode("ascii", "replace").decode(),
                       "Priority": "high" if urgent else "default",
                       "Tags": "rotating_light" if urgent else "white_check_mark"}
            data = body.encode()
        else:
            data = json.dumps({"hub": self.config.get("hub_name", "hub"), "subject": subject,
                               "text": body, "events": events}).encode()
        request = urllib.request.Request(url, data=data, headers=headers, method="POST")
        with self.opener.open(request, timeout=10) as response:
            if not 200 <= response.status < 300:
                raise ValueError(f"HTTP {response.status}")

    def _email(self, subject, body):
        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = self.config.get("smtp_from") or self.config.get("smtp_user") or "hub@localhost"
        message["To"] = self.config["smtp_to"]
        message.set_content(body + "\n\nOpen the hub console for details.\n")
        port = int(self.config.get("smtp_port", 587))
        with self.smtp_factory(self.config["smtp_host"], port, timeout=15) as smtp:
            if self.config.get("smtp_starttls", True):
                # smtplib's own default context checks neither the certificate nor the host
                # name, so anyone on the path could take the login that follows.
                smtp.starttls(context=ssl.create_default_context())
            if self.config.get("smtp_user"):
                smtp.login(self.config["smtp_user"], self.config.get("smtp_password", ""))
            smtp.send_message(message)


# ---------------------------------------------------------------- hub client

class HubClient:
    """Read-only access to kvm-web with the token it writes for this service."""

    def __init__(self, base_url, token_path, opener=None):
        self.base_url = base_url.rstrip("/")
        self.token_path = Path(token_path)
        self.opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def get(self, path):
        try:
            token = self.token_path.read_text().strip()  # re-read: kvm-web makes a new one on restart
        except OSError as error:
            raise MonitorError("monitor token unavailable") from error
        request = urllib.request.Request(self.base_url + path,
                                         headers={"Accept": "application/json", "X-KVM-Monitor-Token": token})
        with self.opener.open(request, timeout=5) as response:
            data = response.read(512 * 1024 + 1)
        if len(data) > 512 * 1024:
            raise MonitorError("response too large")
        return json.loads(data)

    def collect(self):
        """The same status the console polls, with None where a request failed."""
        def fetch(path):
            try:
                return self.get(path)
            except (MonitorError, OSError, urllib.error.URLError, ValueError):
                return None
        state = {"capabilities": fetch("/api/capabilities"), "observation": fetch("/api/agent/observation"),
                 "netboot": fetch("/api/netboot")}
        if isinstance(state["capabilities"], dict) and state["capabilities"].get("bmc") is True:
            state["bmc"] = fetch("/api/bmc/health")
            state["bmcSensors"] = fetch("/api/bmc/sensors")
        if isinstance(state["capabilities"], dict) and state["capabilities"].get("thermal_camera") is True:
            state["thermalCamera"] = fetch("/api/thermal-camera/reading")
        return state


# ---------------------------------------------------------------- service

class Monitor:
    RECENT = 50
    MAX_DELIVERY_ATTEMPTS = 5

    def __init__(self, config, client, notifier, clock=time.time, monotonic_clock=time.monotonic):
        self.config = config
        self.client = client
        self.notifier = notifier
        self.clock = clock
        self.monotonic_clock = monotonic_clock
        self.tracker = Tracker(config.get("raise_after", 2), config.get("clear_after", 2), config.get("remind_s", 3600))
        self.recent = []
        # Batches waiting for delivery. New batches are channel-aware mappings;
        # legacy [events, attempts] pairs from version-2 state remain supported.
        self.outbox = []
        self.last_delivery = None            # most recent attempt, successful or not
        self.last_delivery_success = None    # most recent batch every configured channel accepted
        self.last_delivery_failure = None
        self.last_retry_exhausted = None
        self.retry_exhausted_batches = 0
        self.last_check_ok = None
        self.last_poll = None
        self.last_successful_poll = None
        self.last_fleet = None   # the last fleet snapshot that could be read
        # Open alerts and undelivered batches survive a restart, so an ongoing fault is not
        # announced again and one that cleared meanwhile still gets its "cleared".
        self.tracking_path = Path(config["tracking_path"]) if config.get("tracking_path") else None
        self.saved_tracking = None
        self._load_tracking()

    def _selective_channels(self):
        """Canonical channel keys when this notifier can deliver to one channel at a time."""
        if not callable(getattr(self.notifier, "send_channel", None)):
            return []
        configured = self.notifier.channels()
        configured = configured if isinstance(configured, (list, tuple)) else []
        expected = expected_result_channels(configured)
        # Duplicates collapse in expected_result_channels, and unknown custom names do not
        # map to a canonical key. Both use the legacy all-channel retry path instead.
        return expected if expected and len(expected) == len(configured) else []

    def _new_outbox_batch(self, events):
        channels = self._selective_channels()
        if channels:
            return {"events": events, "channels": {channel: {"attempts": 0} for channel in channels},
                    "results": {}, "exhausted": False, "counted": False}
        return [events, 0]

    def _legacy_outbox_batch(self, events, attempts):
        """Move an old batch onto channel-aware retries when the notifier supports them."""
        channels = self._selective_channels()
        if not channels:
            return [events, attempts]
        return {"events": events, "channels": {channel: {"attempts": attempts} for channel in channels},
                "results": {}, "exhausted": False, "counted": False}

    def _load_selective_batch(self, events, meta):
        """Restore the channel-aware half of one saved batch, or None when it is malformed."""
        if not isinstance(meta, dict):
            return None
        raw_channels = meta.get("channels")
        if not isinstance(raw_channels, dict) or not raw_channels:
            return None
        channels = {}
        for channel, state in raw_channels.items():
            attempts = state.get("attempts") if isinstance(state, dict) else None
            if (channel not in ("webhook", "email") or
                    not isinstance(attempts, int) or isinstance(attempts, bool) or
                    not 0 <= attempts < self.MAX_DELIVERY_ATTEMPTS):
                return None
            channels[channel] = {"attempts": attempts}
        results = {}
        raw_results = meta.get("results") if isinstance(meta.get("results"), dict) else {}
        for channel, result in raw_results.items():
            if channel in ("webhook", "email"):
                results[channel] = public_result_text(result)
        return {"events": events, "channels": channels, "results": results,
                "exhausted": meta.get("exhausted") is True, "counted": meta.get("counted") is True}

    def _outbox_for_save(self):
        """Keep version-2 batches readable while saving per-channel retry progress beside them.

        An older monitor reading only ``outbox`` can still deliver the batch (at the cost of
        repeating a channel that may already have accepted it). This monitor reads the companion
        table and retries only channels still marked pending.
        """
        batches = []
        channel_state = []
        any_selective = False
        for batch in self.outbox:
            if isinstance(batch, dict):
                attempts = [state["attempts"] for state in batch["channels"].values()]
                batches.append([batch["events"], max(attempts, default=0)])
                channel_state.append({"channels": batch["channels"], "results": batch["results"],
                                      "exhausted": batch["exhausted"], "counted": batch["counted"]})
                any_selective = True
            else:
                batches.append(batch)
                channel_state.append(None)
        return batches, channel_state if any_selective else []

    def _load_tracking(self):
        if not self.tracking_path:
            return
        try:
            data = json.loads(self.tracking_path.read_text())
            if not isinstance(data, dict):
                raise ValueError("not an object")
        except FileNotFoundError:
            return
        except (OSError, ValueError, RecursionError) as error:
            print(f"monitor: ignoring saved alert state {self.tracking_path}: {error}", file=sys.stderr)
            return
        self.tracker.load(data)
        outbox = data.get("outbox") if isinstance(data.get("outbox"), list) else []
        # Every saved batch is alert mail the operator has not received yet. They are
        # individually retry-capped, so restore them all rather than silently losing the oldest.
        batches = [[batch[0], batch[1]] for batch in outbox
                   if isinstance(batch, list) and len(batch) == 2 and isinstance(batch[0], list) and batch[0]
                   and all(is_event(event) for event in batch[0])
                   and isinstance(batch[1], int) and not isinstance(batch[1], bool)
                   and 0 <= batch[1] < self.MAX_DELIVERY_ATTEMPTS]
        channel_state = data.get("outbox_channels") if isinstance(data.get("outbox_channels"), list) else []
        self.outbox = []
        for index, (events, attempts) in enumerate(batches):
            meta = channel_state[index] if index < len(channel_state) else None
            restored = self._load_selective_batch(events, meta)
            self.outbox.append(restored if restored is not None else self._legacy_outbox_batch(events, attempts))
        recent = data.get("recent") if isinstance(data.get("recent"), list) else []
        self.recent = [event for event in recent if is_event(event)][-self.RECENT:]
        delivery = data.get("delivery") if isinstance(data.get("delivery"), dict) else {}
        for key, attribute in (("last_attempt", "last_delivery"),
                               ("last_success", "last_delivery_success"),
                               ("last_failure", "last_delivery_failure"),
                               ("last_retry_exhausted", "last_retry_exhausted")):
            record = delivery.get(key)
            if valid_timed_record(record, delivery=True):
                clean = dict(record)
                clean["results"] = public_delivery_results(record["results"])
                setattr(self, attribute, clean)
        exhausted = delivery.get("retry_exhausted_batches")
        if isinstance(exhausted, int) and not isinstance(exhausted, bool) and 0 <= exhausted < 1000000:
            self.retry_exhausted_batches = exhausted

    def _save_tracking(self):
        if not self.tracking_path:
            return
        delivery = {"last_attempt": self.last_delivery, "last_success": self.last_delivery_success,
                    "last_failure": self.last_delivery_failure, "last_retry_exhausted": self.last_retry_exhausted,
                    "retry_exhausted_batches": self.retry_exhausted_batches}
        outbox, outbox_channels = self._outbox_for_save()
        saved = {"version": 2, **self.tracker.dump(), "outbox": outbox, "recent": self.recent,
                 "delivery": delivery}
        if outbox_channels:
            saved["outbox_channels"] = outbox_channels
        text = json.dumps(saved, sort_keys=True, separators=(",", ":"))
        if text == self.saved_tracking:
            return      # unchanged: spare the SD card
        path = self.tracking_path
        temporary = path.with_name(path.name + ".tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(temporary, "w") as stream:
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
            try:
                directory = os.open(path.parent, os.O_RDONLY)
            except OSError:
                directory = None
            if directory is not None:
                try:
                    os.fsync(directory)
                except OSError:
                    pass
                finally:
                    os.close(directory)
            self.saved_tracking = text
        except OSError as error:
            print(f"monitor: cannot write {path}: {error}", file=sys.stderr)

    def poll_once(self):
        now = self.clock()
        mono_now = self.monotonic_clock()
        # Write a fresh failed check even when collection itself raises. Otherwise a live
        # daemon with a broken read is indistinguishable from a stopped one: both leave
        # only an aging state file behind.
        self.last_check_ok = False
        self.last_poll = timed_record(now, mono_now, ok=False)
        try:
            state = self.client.collect()
            state["capture_node_expected"] = self.config.get("capture_node", False)
            self.last_check_ok = isinstance(state.get("observation"), dict)
            self.last_poll["ok"] = self.last_check_ok
            if self.last_check_ok:
                self.last_successful_poll = self.last_poll
            alerts = evaluate(state) + evaluate_thermal_camera(state)
            status_unreadable = unreadable_in_status(state)
            fleet_unread, routine = set(), None
            if self.config.get("fleet_path"):
                fleet = read_fleet(self.config["fleet_path"])
                if fleet is not None and not (isinstance(fleet, dict) and isinstance(fleet.get("servers"), list)):
                    fleet = UNREADABLE
                # A damaged file keeps the last good alerts instead of clearing them all; if it stays
                # damaged, that snapshot ages and raises fleet:stale. With no good snapshot to age
                # (after a restart), it is stale at once.
                if fleet is UNREADABLE:
                    fleet = self.last_fleet or {"servers": []}
                else:
                    self.last_fleet = fleet
                alerts += evaluate_fleet(fleet, now, unread=fleet_unread)
            if self.config.get("routine_path"):
                routine = read_fleet(self.config["routine_path"])
                alerts += evaluate_routine(routine, now)

            def unreadable(alert_id):
                if alert_id.startswith("routine:"):
                    return routine is not None and not isinstance(routine, dict)
                if alert_id.startswith("fleet:") and alert_id != "fleet:stale":
                    # fleet:<server>:<key>; only the server name may hold a colon.
                    return None in fleet_unread or alert_id[len("fleet:"):].rsplit(":", 1)[0] in fleet_unread
                return status_unreadable(alert_id)

            events = self.tracker.update(alerts, now, unreadable)
            if not self.config.get("notify_cleared", True):
                notify = [event for event in events if event["event"] != "cleared"]
            else:
                notify = events
            for event in events:
                self.recent.append(event)
                self._history(event)
            self.recent = self.recent[-self.RECENT:]
            if notify and self.notifier.channels():
                self.outbox.append(self._new_outbox_batch(notify))
            self._deliver(now, mono_now)
            return events
        except Exception:
            # A poll that cannot finish is not a successful check, whatever step failed.
            self.last_check_ok = False
            self.last_poll["ok"] = False
            raise
        finally:
            self._write_state(now, mono_now)
            self._save_tracking()

    def _send_channel_once(self, channel, events):
        try:
            results = self.notifier.send_channel(events, channel)
        except Exception as error:  # count it as a failed attempt so the cap still applies
            return f"failed: {error.__class__.__name__}"
        if not isinstance(results, dict) or channel not in results:
            return "failed: NoResult"
        # The normalized form is what may be persisted. Free-form text can quote endpoints
        # or credentials, so only its outcome class survives even inside the private outbox.
        return public_result_text(results[channel])

    def _deliver_selective(self, batch, now, mono_now):
        """Try only the channels that have not accepted this batch yet."""
        newly_exhausted = False
        for channel in list(batch["channels"]):
            state = batch["channels"][channel]
            result = self._send_channel_once(channel, batch["events"])
            batch["results"][channel] = result
            state["attempts"] += 1
            if result == "ok":
                del batch["channels"][channel]
            elif state["attempts"] >= self.MAX_DELIVERY_ATTEMPTS:
                del batch["channels"][channel]
                batch["exhausted"] = True
                newly_exhausted = True
        results = dict(batch["results"])
        complete = not batch["channels"]
        delivered = complete and bool(results) and all(result == "ok" for result in results.values())
        record = timed_record(now, mono_now, results=public_delivery_results(results), ok=delivered)
        self.last_delivery = record
        if delivered:
            self.last_delivery_success = record
        else:
            self.last_delivery_failure = record
        if newly_exhausted:
            self.last_retry_exhausted = record
            if not batch.get("counted"):
                # The counter is per notification batch, not per channel. A batch that
                # reached webhook but exhausted mail is still one lost batch.
                self.retry_exhausted_batches += 1
                batch["counted"] = True

    def _deliver(self, now, mono_now):
        remaining = []
        expected = expected_result_channels(self.notifier.channels())
        # Deliver every queued batch: slicing here would discard the unsent oldest batches
        # without delivery, retry-exhaustion accounting, or any operator-visible record.
        for batch in self.outbox:
            if isinstance(batch, dict):
                self._deliver_selective(batch, now, mono_now)
                if batch["channels"]:
                    remaining.append(batch)
                elif batch["exhausted"] and not batch.get("counted"):
                    # A migrated or hand-written batch may already have had a channel
                    # exhausted before the immediate counter existed.
                    self.retry_exhausted_batches += 1
                continue
            events, attempts = batch
            try:
                results = self.notifier.send(events)
            except Exception as error:  # count it as a failed attempt so the cap still applies
                results = {"send": f"failed: {error.__class__.__name__}"}
            if not isinstance(results, dict):
                results = {"send": "failed: DeliveryError"}
            elif not results:
                # Empty is never success. With configured channels it means none returned a
                # result; without any it means the destination went away after queuing.
                results = ({channel: "failed: NoResult" for channel in expected} if expected
                           else {"send": "failed: NoDestination"})
            else:
                # A missing answer is not acceptance: one quiet channel must not be
                # carried to success by its peer's "ok".
                results = dict(results)
                for channel in expected:
                    if channel not in results:
                        results[channel] = "failed: NoResult"
            delivered = all(result == "ok" for result in results.values())
            record = timed_record(now, mono_now, results=public_delivery_results(results), ok=delivered)
            self.last_delivery = record
            if delivered:
                self.last_delivery_success = record
            else:
                self.last_delivery_failure = record
            if not delivered:
                if attempts + 1 < self.MAX_DELIVERY_ATTEMPTS:
                    remaining.append([events, attempts + 1])
                else:
                    self.retry_exhausted_batches += 1
                    self.last_retry_exhausted = record
        self.outbox = remaining

    def _history(self, event):
        path = self.config.get("history_path")
        if not path:
            return
        path = Path(path)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists() and path.stat().st_size > 1024 * 1024:
                path.replace(path.with_suffix(path.suffix + ".1"))
            with path.open("a") as stream:
                stream.write(json.dumps(event, sort_keys=True) + "\n")
        except OSError:
            pass

    def _write_state(self, now, mono_now, running=True, enabled=None, include_activity=True):
        path = Path(self.config.get("state_path", "/run/kvm/alerts.json"))
        channels = public_channels(self.notifier.channels())
        last_attempt = public_delivery_record(self.last_delivery, mono_now)
        delivery = {
            "configured": bool(channels),
            "channels": channels,
            "last_attempt": last_attempt,
            "last_success": public_delivery_record(self.last_delivery_success, mono_now),
            "last_failure": public_delivery_record(self.last_delivery_failure, mono_now),
            "undelivered_batches": len(self.outbox),
            "retry_exhausted_batches": self.retry_exhausted_batches,
            "last_retry_exhausted": public_delivery_record(self.last_retry_exhausted, mono_now),
            # A webhook 2xx or SMTP acceptance is not a human receipt. It is only the
            # strongest evidence this daemon can observe without an external witness.
            "external_receipt": "unconfirmed",
            "receipt_note": "Channel acceptance means the webhook or mail server accepted a message; "
                            "it cannot prove a person received it.",
        }
        enabled = self.config.get("enabled", True) if enabled is None else enabled
        state = {
            "version": 2,
            "running": running,
            "enabled": enabled is True,
            "stopped_reason": None if running else "disabled",
            "updated_at_unix_ms": int(now * 1000),
            "poll_s": self.config.get("poll_s", 15),
            "hub": self.config.get("hub_name", "hub"),
            "channels": channels,
            "last_check_ok": self.last_check_ok if include_activity else None,
            "last_poll": public_timed(self.last_poll, mono_now) if include_activity else None,
            "last_successful_poll": public_timed(self.last_successful_poll, mono_now) if include_activity else None,
            "active": self.tracker.snapshot() if include_activity else [],
            "recent": list(reversed(self.recent)) if include_activity else [],
            "last_delivery": last_attempt,
            "delivery": delivery,
            "undelivered_batches": len(self.outbox),
        }
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps(state, separators=(",", ":")))
            os.replace(temporary, path)
        except OSError as error:
            print(f"monitor: cannot write {path}: {error}", file=sys.stderr)

    def write_disabled_state(self):
        """Leave an explicit, redacted disabled record before the configured-off process exits."""
        now = self.clock()
        self._write_state(now, self.monotonic_clock(), running=False, enabled=False, include_activity=False)


def read_config(path):
    defaults = {"enabled": False, "base_url": "http://127.0.0.1:8000", "token_path": "/run/kvm/monitor.token",
                "state_path": "/run/kvm/alerts.json", "history_path": "/var/lib/kvm/alerts/history.jsonl",
                "tracking_path": "/var/lib/kvm/alerts/tracking.json",
                "fleet_path": "/var/lib/kvm/agent/fleet-servers.json",
                "routine_path": "/var/lib/kvm/agent/routine.json",
                "poll_s": 15, "raise_after": 2, "clear_after": 2, "remind_s": 3600, "notify_cleared": True,
                "hub_name": "hub", "capture_node": False, "webhook_url": "", "webhook_format": "json", "smtp_host": "", "smtp_port": 587,
                "smtp_user": "", "smtp_password": "", "smtp_from": "", "smtp_to": "", "smtp_starttls": True}
    path = Path(path)
    if not path.exists():
        return defaults
    keys = {key.upper(): key for key in defaults}
    config = dict(defaults)
    for number, raw in enumerate(path.read_text().splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise MonitorError(f"line {number}: expected KEY=VALUE")
        key, value = (part.strip() for part in line.split("=", 1))
        if key not in keys:
            raise MonitorError(f"line {number}: unknown key {key}")
        name = keys[key]
        default = defaults[name]
        if isinstance(default, bool):
            if value not in ("0", "1"):
                raise MonitorError(f"{key} must be 0 or 1")
            config[name] = value == "1"
        elif isinstance(default, int):
            if not value.isdecimal():
                raise MonitorError(f"{key} must be a whole number")
            config[name] = int(value)
        else:
            config[name] = value
    if config["webhook_format"] not in ("json", "slack", "discord", "ntfy"):
        raise MonitorError("WEBHOOK_FORMAT must be json, slack, discord or ntfy")
    if not 5 <= config["poll_s"] <= 3600:
        raise MonitorError("POLL_S must be 5 to 3600 seconds")
    return config


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", default="/etc/kvm/monitor.conf")
    parser.add_argument("--once", action="store_true", help="check once, print the alerts and exit")
    parser.add_argument("--test-notify", action="store_true", help="send a test notification and exit")
    args = parser.parse_args(argv)
    try:
        config = read_config(args.config)
    except (MonitorError, OSError) as error:
        print(f"monitor: {error}", file=sys.stderr)
        return 2
    notifier = Notifier(config)
    if args.test_notify:
        if not notifier.channels():
            print("monitor: no notification channel is configured", file=sys.stderr)
            return 1
        now = iso(time.time())
        results = notifier.send([{"event": "raised", "id": "test", "severity": "warn",
                                  "title": "Test notification", "detail": "Sent with --test-notify.",
                                  "at": now, "since": now}])
        print(json.dumps(results))
        return 0 if all(result == "ok" for result in results.values()) else 1
    client = HubClient(config["base_url"], config["token_path"])
    if args.once:
        state = client.collect()
        state["capture_node_expected"] = config.get("capture_node", False)
        alerts = evaluate(state) + evaluate_thermal_camera(state) + evaluate_fleet(read_fleet(config["fleet_path"]),
                                                                                   time.time())
        if config["routine_path"]:
            alerts += evaluate_routine(read_fleet(config["routine_path"]), time.time())
        print(json.dumps(alerts, indent=2))
        return 0
    if not config["enabled"]:
        # A silently absent state file otherwise looks the same as a crashed daemon. Write
        # one explicit disabled record, then exit as before; it is honest about being the
        # last known configuration rather than a live heartbeat.
        Monitor(config, client, notifier).write_disabled_state()
        print("monitor: ENABLED=0 in the config; nothing to do", file=sys.stderr)
        return 0
    monitor = Monitor(config, client, notifier)
    while True:
        try:
            monitor.poll_once()
        except Exception as error:  # keep watching; one bad poll must not stop the service
            print(f"monitor: poll failed: {error.__class__.__name__}: {error}", file=sys.stderr)
        time.sleep(config["poll_s"])


if __name__ == "__main__":
    sys.exit(main())
