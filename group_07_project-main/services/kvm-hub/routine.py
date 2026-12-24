"""Routine work the hub agent does on its own (SEMESTER-MVP D3): a daily health sweep of every server,
and event-log housekeeping whose one change waits for a person's approval.

The sweep (`Sweep`) is read-only. kvm-routine.timer runs it once a day as `hub.py routine-sweep`, and an
operator can run it from the Servers page. For every server in bmc-targets.ini it reads power, sensors
and chassis faults (server_overview) and the BMC's event log (get_event_log), and compares them with
the last sweep. It then:

- writes a dated report to <state>/routine/reports/ (the newest KEEP_REPORTS are kept);
- files its findings in routine.json, each marked new, ongoing or cleared against the last sweep;
- records an alert on the Hub page only for a finding the last sweep did not have, so a problem that
  lasts for days is announced once (kvm-monitor also reads routine.json and notifies people);
- audits the run in the hub's audit log and, when kvm-web gives it a token, in the console's.

The event log is the housekeeping part. A Supermicro BMC whose SEL is full stops recording events, so
the next fault leaves no trace. When the log is SEL_FULL_PERCENT full or has overflowed, the sweep
archives every entry to <state>/routine/sel/ (reading the log changes nothing on the BMC) and, with
SEL_CLEAR=propose, makes it a candidate for a clear.

The clear itself (`RoutineActions`, in kvm-hub) goes to a person through the same approval as the hosted
agent's own actions (AgentHost.open_proposal), whatever CONFIRM says. Clearing the log needs access=full,
so only an admin can approve it. The server's access in bmc-targets.ini must be full; the hub may use
the separate ROUTINE_CLEAR_GRANT instead of raising the hosted chat agent's ACCESS. After approval the
hub looks again, archives the whole log once more, clears it, reads it back to check, and records the
run for evaluation/score.py. A declined, expired or blocked proposal is not repeated while the log stays
full (an operator can ask again).

The approval is for exactly what the admin was shown: the approval is bound to the sweep archive's
digest, the server's identity in bmc-targets.ini and the generation of the log the archive came from
(log_fingerprint/target_fingerprint). At the decision boundary the hub rechecks all three against the
current evidence: a replaced or missing archive, a target whose connection settings changed, or a log
that gained or lost entries since the archive voids the approval — nothing is cleared, and the changed
log is still archived whole so no evidence is lost. Only when every recheck matches does the one clear
go out, and a decide for the same conversation can never run twice.

Settings live in /etc/kvm/routine.conf (KVM_ROUTINE_CONF), edited by admins on the Servers page:
ENABLED, SEL_FULL_PERCENT, SEL_CLEAR (propose or off), ROUTINE_CLEAR_GRANT and KEEP_REPORTS.
"""

import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import threading
import time

try:
    import fcntl
except ImportError:  # not on Windows; the hub is Linux
    fcntl = None

import console_audit as console_audit_module
import targets as target_config
from playbook import triage
from recovery import iso, parse_iso, slug

CONF_PATH = "/etc/kvm/routine.conf"
DEFAULTS = {"ENABLED": "1", "SEL_FULL_PERCENT": "80", "SEL_CLEAR": "propose",
            "ROUTINE_CLEAR_GRANT": "0", "KEEP_REPORTS": "60"}
SEL_CLEAR_POLICIES = ("propose", "off")
STATE_FILE = "routine.json"            # the sweep's: findings, candidates, last runs (written under the lock)
ACTIONS_FILE = "routine-actions.json"  # kvm-hub's: proposals and what came of them
LOCK_FILE = "routine.lock"
RECENT_EVENTS = 100        # event-log entries each sweep reads to find new ones
MAX_ARCHIVE = 500          # the most get_event_log returns; a longer log cannot be archived whole
ARCHIVES_PER_SERVER = 50
HISTORY = 30
APPROVAL_TTL_S = 20 * 3600   # the next daily sweep finds a still-full log again
CANDIDATE_MAX_AGE_S = 36 * 3600
MAX_SESSIONS = 100
FAULT = "sel_nearly_full"
FIRST_TEST = "read_bmc_events"   # what the sweep reads first about the event log (agent/triage.py catalog)
CLOSED = ("declined", "expired", "blocked", "done", "not_needed", "not_cleared", "not_run", "action_failed",
          "interrupted")
FAULT_WORDS = re.compile(r"critical|non-recoverable|fatal|fault|unreachable|bus error|failed", re.IGNORECASE)
CRITICAL_EVENT = re.compile(r"critical|non-recoverable|uncorrectable|failure|fault|ierr|machine check|"
                            r"thermal trip|ac lost|predictive", re.IGNORECASE)
REPORT_NAME = re.compile(r"\d{4}-\d\d-\d\dT\d{6}Z\.json")


class RoutineError(Exception):
    pass


class SweepBusy(RoutineError):
    pass


def short(error, limit=200):
    return (str(error) or type(error).__name__)[:limit]


def stamp(seconds):
    return time.strftime("%Y-%m-%dT%H%M%SZ", time.gmtime(seconds))


def percent(value):
    """85 from "85%", 85 or "85"; None when the BMC did not say."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    match = re.fullmatch(r"\s*(\d{1,3})\s*%?\s*", str(value or ""))
    return int(match.group(1)) if match else None


def fullness_unknown(log):
    """Whether a get_event_log reply says nothing about how full the log is: no overflow and no percentage
    at all (`sel info` failed, or Redfish answered). ipmitool's "unknown" percentage is an answer: it
    prints that for a BMC with 64 KB or more free."""
    return log.get("percent_used") is None and log.get("overflow") is not True


def event_key(event):
    return [str(event.get("id", "")), str(event.get("date", "")), str(event.get("time", ""))]


def event_text(event):
    return " ".join(str(event.get(key) or "") for key in ("date", "time", "sensor", "event")).strip()


def critical(event):
    if str(event.get("direction", "")).lower().startswith("deassert"):
        return False
    text = re.sub(r"non-critical", "", f"{event.get('sensor', '')} {event.get('event', '')}", flags=re.IGNORECASE)
    return bool(CRITICAL_EVENT.search(text))


def attention_key(item):
    """A stable id for an attention line: "FANA is warning" and "FANA is critical" are one finding."""
    head = re.sub(r"^\d+\s+", "", item.split(":", 1)[0]).strip().lower()
    head = re.sub(r"\s+is\s+[a-z-]+$", "", head)
    return re.sub(r"[^a-z0-9]+", "-", re.sub(r"\bnewest .*$", "", head)).strip("-")[:60] or "attention"


def write_json(path, data, mode=0o600):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".{os.getpid()}.{threading.get_ident()}.tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w") as handle:
        json.dump(data, handle, separators=(",", ":"), default=str)
    os.replace(temporary, path)


def read_json(path, default=None):
    try:
        data = json.loads(Path(path).read_text())
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as error:
        print(f"routine: ignoring unreadable {path}: {error}", file=sys.stderr, flush=True)
        return default
    return data if isinstance(data, dict) else default


def file_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def log_fingerprint(events, entries):
    """Names one generation of the log: how many entries the BMC reported, and which entries in which
    order. An entry that arrived, left or moved since makes another generation, so an approval bound
    to one generation never clears another."""
    keys = [event_key(event) for event in events]
    text = json.dumps({"entries": entries, "events": keys}, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode()).hexdigest()


# What makes a target the same machine for an approved clear: where the BMC is reached, how and as whom.
# Not the password — rotating one does not make another server, and even hashed it has no place in a
# state file — and not settings the clear never uses (fan floor, virtual media, the rescue inventory).
TARGET_IDENTITY = ("host", "ipmi_port", "user", "driver", "access", "interface", "cipher_suite",
                   "redfish", "verify_tls")


def target_fingerprint(target):
    """Names the exact target a clear would go to. Editing bmc-targets.ini so the name points at
    another BMC, another login or another transport voids approvals based on the old one."""
    identity = {key: target.get(key) for key in TARGET_IDENTITY}
    text = json.dumps(identity, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode()).hexdigest()


# Settings -----------------------------------------------------------------------------------

class RoutineConfig:
    def __init__(self, path=None):
        self.path = Path(path or os.environ.get("KVM_ROUTINE_CONF") or CONF_PATH)

    def load(self):
        values = dict(DEFAULTS)
        try:
            text = self.path.read_text()
        except OSError:
            return values
        for line in text.splitlines():
            line = line.split("#", 1)[0].strip()
            key, sep, value = line.partition("=")
            if sep and key.strip() in DEFAULTS:
                values[key.strip()] = value.strip()
        try:
            self.validate(values)
        except RoutineError as error:
            print(f"routine: {self.path}: {error}; using the defaults", file=sys.stderr, flush=True)
            return dict(DEFAULTS)
        return values

    @staticmethod
    def validate(values):
        if values["ENABLED"] not in ("0", "1"):
            raise RoutineError("ENABLED must be 0 or 1")
        if values["SEL_CLEAR"] not in SEL_CLEAR_POLICIES:
            raise RoutineError("SEL_CLEAR must be propose or off")
        if values["ROUTINE_CLEAR_GRANT"] not in ("0", "1"):
            raise RoutineError("ROUTINE_CLEAR_GRANT must be 0 or 1")
        for key, low, high in (("SEL_FULL_PERCENT", 50, 100), ("KEEP_REPORTS", 7, 365)):
            if not values[key].isdigit() or not low <= int(values[key]) <= high:
                raise RoutineError(f"{key} must be a whole number from {low} to {high}")

    def update(self, changes):
        values = self.load()
        for key, value in (changes or {}).items():
            key = str(key).upper()
            if key not in DEFAULTS:
                raise RoutineError(f"unknown setting {key}")
            if isinstance(value, bool):
                value = "1" if value else "0"
            values[key] = str(value).strip()
        self.validate(values)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + ".tmp")
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as handle:
            handle.write("# Routine checks by the hub agent (kvm-routine.timer, docs/ROUTINE-CHECKS.md).\n"
                         "# Edited from the Servers page.\n")
            for key in DEFAULTS:
                handle.write(f"{key}={values[key]}\n")
        os.replace(temporary, self.path)
        return values


# Records outside kvm-hub ------------------------------------------------------------------------

class AlertLog:
    """The Hub page's alert list (alerts.jsonl), as AgentHost.record_alert writes it, for the sweep
    when it runs outside kvm-hub (the timer)."""

    def __init__(self, state_dir):
        self.state_dir = Path(state_dir)

    def record_alert(self, text, conversation_id=None, status="alert"):
        record = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "status": status, "text": text,
                  "conversation": conversation_id}
        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            with (self.state_dir / "alerts.jsonl").open("a") as handle:
                handle.write(json.dumps(record) + "\n")
        except OSError:
            pass
        return record


def console_audit(action, result, target, meta, user="routine (hub agent)"):
    """One record in kvm-web's audit log (POST /api/audit/internal, docs/AUTH.md), so the console's
    Activity view shows the agent's routine work. Best effort: "ok", or why it was not written."""
    return console_audit_module.send("kvm-hub", action, result, target, meta, user)


# The sweep --------------------------------------------------------------------------------------

class Sweep:
    """One read-only pass over every server. Safe to run from the timer and from kvm-hub at once: a
    lock file lets one run at a time, and the other gets SweepBusy."""

    CALLER = {"name": "routine", "access": "read"}

    def __init__(self, hub, state_dir, config=None, alerts=None, clock=time.time, console_audit=console_audit):
        self.hub = hub
        self.state_dir = Path(state_dir)
        self.config = config or RoutineConfig()
        self.alerts = alerts or AlertLog(state_dir)
        self.clock = clock
        self.console_audit = console_audit
        self.path = self.state_dir / STATE_FILE
        self.reports = self.state_dir / "routine" / "reports"
        self.archives = self.state_dir / "routine" / "sel"

    @contextlib.contextmanager
    def locked(self):
        self.state_dir.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.state_dir / LOCK_FILE, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            if fcntl is not None:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as error:
                    raise SweepBusy("a routine sweep is already running") from error
            yield
        finally:
            os.close(fd)   # closing the file releases the lock

    def run(self, trigger="timer"):
        """Sweep every server once; returns the run's summary. With ENABLED=0 a timer run only records
        that it was skipped (a person may still run one from the Servers page)."""
        with self.locked():
            values = self.config.load()
            state = read_json(self.path, {}) or {}
            if values["ENABLED"] != "1" and trigger == "timer":
                state.update(enabled=False, last_skipped=iso(self.clock()))
                write_json(self.path, state)
                return {"status": "skipped", "reason": "ENABLED=0 in " + str(self.config.path)}
            return self._sweep(state, values, trigger)

    def _sweep(self, state, values, trigger):
        started = self.clock()
        threshold = int(values["SEL_FULL_PERCENT"])
        previous_servers = state.get("servers") or {}
        previous_findings = state.get("findings") or {}
        servers, findings, candidates, report_servers = {}, {}, [], []
        for name in sorted(self.hub.targets):
            entry = self._read(name)
            prior = previous_servers.get(name)
            sel = entry.get("sel")
            if sel is not None:
                seen = {tuple(key) for key in (prior or {}).get("sel_seen") or []}
                if prior is None or "sel_seen" not in prior:
                    sel["baseline"] = True   # first look at this log: nothing in it counts as new
                    sel["new_events"] = []
                else:
                    sel["new_events"] = [event for event in sel["events"] if tuple(event_key(event)) not in seen]
                sel["new_critical"] = [event for event in sel["new_events"] if critical(event)]
            for finding in self._findings(name, entry, threshold):
                findings[finding["id"]] = finding
            # What could not be looked at this time is not gone: carry the last sweep's findings forward,
            # marked unconfirmed, so they neither clear today nor come back as new tomorrow.
            if entry.get("error"):
                carried = ("power", "attention", "sel_full")
            elif sel is None or sel["fullness_unknown"]:
                carried = ("sel_full",)
            else:
                carried = ()
            for fid, finding in previous_findings.items():
                if finding.get("server") != name or fid in findings:
                    continue
                if (finding.get("kind") in carried or self._unread(finding, entry.get("unread"))
                        or self._no_reading(finding, entry.get("read_sensors"))):
                    findings[fid] = dict(finding, unconfirmed=True)
            if sel is not None and self._full(sel, threshold):
                archive = self._archive(name, sel, started)
                entry["archive"] = archive
                full = findings[f"{name}:sel-full"]
                if archive.get("error"):
                    full["text"] += f"; the archive failed ({archive['error']}), so no clear is proposed"
                elif not archive["complete"]:
                    full["text"] += (f"; only {archive['events']} of {sel.get('entries') or '?'} entries could be "
                                     "archived, so no clear is proposed (save it with ipmitool sel save first)")
                elif values["SEL_CLEAR"] != "propose":
                    full["text"] += "; archived (SEL_CLEAR=off, so no clear is proposed)"
                else:
                    full["text"] += "; archived on the hub, and a clear will be proposed for approval"
                    candidates.append({"id": f"sel-{slug(name)}-{stamp(started)}", "kind": "sel_clear",
                                       "server": name, "detected_at": started, "percent_used": sel.get("percent"),
                                       "entries": sel.get("entries"), "overflow": sel.get("overflow"),
                                       "archive": archive, "finding": full["id"],
                                       # The exact target this archive came from, as it is configured now:
                                       # an approval is for this machine, not for whatever the name means
                                       # after a later edit of bmc-targets.ini.
                                       "target": target_fingerprint(self.hub.targets[name])})
            servers[name] = {"read_at": started, "power": entry.get("power"), "error": entry.get("error")}
            if sel is not None:
                servers[name].update(sel_seen=[event_key(event) for event in sel["events"]],
                                     sel_entries=sel.get("entries"), sel_percent=sel.get("percent"))
            elif prior and "sel_seen" in prior:
                # The log could not be read this time: keep the last look, or every entry would count as new.
                servers[name].update({key: prior[key] for key in ("sel_seen", "sel_entries", "sel_percent")
                                      if key in prior})
            report_servers.append(self._report_entry(name, entry))

        # New, ongoing and cleared, against the last sweep. A finding keeps its first_seen while it lasts.
        new, ongoing = [], []
        for fid, finding in findings.items():
            before = previous_findings.get(fid)
            finding["first_seen"] = before["first_seen"] if before else started
            if not finding.get("unconfirmed"):
                finding["last_seen"] = started
            finding["new"] = before is None
            (new if before is None else ongoing).append(finding)
        cleared = [dict(finding, cleared_at=started) for fid, finding in previous_findings.items()
                   if fid not in findings]
        for candidate in candidates:
            candidate["episode"] = findings[candidate["finding"]]["first_seen"]

        alerts = []
        for finding in sorted(new, key=lambda f: (f["severity"] != "fault", f["id"])):
            if finding["severity"] not in ("fault", "warn"):
                continue
            if len(alerts) == 10:
                more = len([f for f in new if f["severity"] in ("fault", "warn")]) - 10
                alerts.append(self.alerts.record_alert(f"Routine check: {more} more new finding(s); see the "
                                                       "Servers page", status="warn")["text"])
                break
            prefix = "ALERT: " if finding["severity"] == "fault" else ""
            alerts.append(self.alerts.record_alert(f"{prefix}Routine check: {finding['text']}",
                                                   status="alert" if finding["severity"] == "fault" else "warn")["text"])

        finished = self.clock()
        unread = [s["name"] for s in report_servers if s.get("error")]
        summary = {"servers": len(report_servers), "unreachable": len(unread), "findings": len(findings),
                   "new": len(new), "ongoing": len(ongoing), "cleared": len(cleared),
                   "candidates": len(candidates), "alerts": len(alerts)}
        status = "ok" if not findings else "findings"
        report_name = stamp(started) + ".json"
        run = {"id": f"s{int(started * 1000):x}", "trigger": trigger, "started": iso(started),
               "started_epoch": started, "finished": iso(finished), "finished_epoch": finished,
               "duration_s": round(finished - started, 1), "status": status, "report": report_name,
               "summary": summary}
        report = {"run": run, "settings": {key: values[key] for key in ("SEL_FULL_PERCENT", "SEL_CLEAR")},
                  "servers": report_servers,
                  "findings": {"new": new, "ongoing": ongoing, "cleared": cleared},
                  "candidates": candidates, "alerts": alerts}
        write_json(self.reports / report_name, report)
        self._prune_reports(int(values["KEEP_REPORTS"]))
        history = ([dict(run)] + list(state.get("history") or []))[:HISTORY]
        state = {"version": 1, "enabled": values["ENABLED"] == "1", "last_run": run, "servers": servers,
                 "findings": findings, "cleared": cleared, "candidates": candidates, "history": history}
        write_json(self.path, state)
        self.hub.audit({"tool": "routine_sweep", "actor": "routine", "ok": True,
                        "arguments": {"trigger": trigger, "report": report_name, **summary}})
        run["console_audit"] = self.console_audit(
            "routine_sweep", "ok", "fleet", {"trigger": trigger, "report": report_name, **summary,
                                             "new_findings": [f["id"] for f in new][:20]})
        return run

    # Reading one server ---------------------------------------------------------------------

    def _read(self, name):
        entry = {"name": name}
        try:
            overview, _ = self.hub.call("server_overview", {"server": name, "events": 0}, caller=self.CALLER)
        except Exception as error:  # an unreadable BMC, whatever the cause, is a finding, not a crash
            entry["error"] = short(error)
            return entry
        chassis = overview.get("chassis") or {}
        if chassis.get("error"):
            entry["error"] = short(chassis["error"])
            return entry
        sensors = overview.get("sensors") if isinstance(overview.get("sensors"), dict) else {}
        entry["power"] = str(chassis.get("power", "unknown")).lower()
        entry["attention"] = [item for item in overview.get("attention") or [] if isinstance(item, str)]
        if sensors.get("error"):
            entry["attention"].append("sensors unreadable: " + short(sensors["error"]))
        # Which part of the overview each attention line came from, and which parts went unread, so a
        # finding is not reported cleared by a sweep that never looked.
        pcie = overview.get("pcie") if isinstance(overview.get("pcie"), dict) else {}
        reported = {"chassis": {key.replace("_", " ") for key, value in chassis.items() if value},
                    "sensors": {f"{s.get('name')} is {s.get('status')}" for s in sensors.get("problems") or []},
                    "pcie": set(pcie.get("attention") or [])}
        entry["sections"] = {item: {section for section, items in reported.items() if item in items}
                             for item in entry["attention"]}
        entry["unread"] = set()
        if sensors.get("error"):
            entry["unread"].add("sensors")
        # pcie.py reports a source it could not read as a note, not as an error.
        if pcie.get("error") or any("unavailable:" in str(note) for note in pcie.get("notes") or []):
            entry["unread"].add("pcie")
        # The sensors that gave a reading, by finding key: one with "no reading" (or gone from the list) was
        # not looked at. None when the overview lists no readings at all, as when the section failed.
        readings = sensors.get("readings")
        entry["read_sensors"] = None if not isinstance(readings, list) else {
            attention_key(f"{s.get('name')} is {s.get('status')}") for s in readings if s.get("status") != "unavailable"}
        entry["sensor_count"] = sensors.get("count")
        entry["hottest"] = sensors.get("hottest")
        try:
            log, _ = self.hub.call("get_event_log", {"server": name, "last": RECENT_EVENTS}, caller=self.CALLER)
        except Exception as error:  # no event log on this BMC, or it did not answer
            entry["sel_error"] = short(error)
            return entry
        events = [event for event in log.get("events") or [] if isinstance(event, dict)]
        entries = log.get("entries")
        entry["sel"] = {"entries": entries if isinstance(entries, int) and not isinstance(entries, bool) else None,
                        "percent": percent(log.get("percent_used")), "overflow": log.get("overflow") is True,
                        "last_add_time": log.get("last_add_time"), "events": events,
                        "fullness_unknown": fullness_unknown(log)}
        return entry

    @staticmethod
    def _unread(finding, unread):
        """Whether every part of the overview that reported this attention finding went unread."""
        if finding.get("kind") != "attention" or not unread:
            return False
        sections = finding.get("sections")
        if sections is None:   # filed before sections were recorded: tell by the wording
            sections = ["pcie" if ": PCIe " in finding.get("text", "") else "sensors"]
        return bool(sections) and set(sections) <= unread

    @staticmethod
    def _no_reading(finding, read_sensors):
        """Whether this is a sensor's finding and that sensor gave no reading this time."""
        if read_sensors is None or "sensors" not in (finding.get("sections") or ()):
            return False
        return finding["id"].rsplit(":attention:", 1)[-1] not in read_sensors

    @staticmethod
    def _full(sel, threshold):
        return sel.get("overflow") or (sel.get("percent") is not None and sel["percent"] >= threshold)

    def _findings(self, name, entry, threshold):
        found = []

        def add(key, severity, text, kind):
            found.append({"id": f"{name}:{key}", "server": name, "kind": kind, "severity": severity, "text": text})

        if entry.get("error"):
            add("unreachable", "fault", f"{name}: its BMC did not answer ({entry['error']})", "unreachable")
            return found
        if entry.get("power") == "off":
            add("power-off", "warn", f"{name} is powered off", "power")
        keys = {}
        for item in entry.get("attention") or []:
            key = attention_key(item)
            sections = entry["sections"].get(item) or set()
            if key in keys:
                keys[key]["sections"] = sorted(sections.union(keys[key]["sections"]))
                continue
            add(f"attention:{key}", "fault" if FAULT_WORDS.search(item) else "warn", f"{name}: {item}", "attention")
            keys[key] = found[-1]
            keys[key]["sections"] = sorted(sections)
        sel = entry.get("sel")
        if sel is None:
            return found
        if sel["new_critical"]:
            newest = sel["new_critical"][-1]
            count = len(sel["new_critical"])
            add(f"sel-critical:{'-'.join(event_key(newest))}", "fault",
                f"{name}: {count} new critical BMC event{'s' if count > 1 else ''} since the last sweep, newest "
                f"{event_text(newest)}", "sel_critical")
        if self._full(sel, threshold):
            how = "has overflowed" if sel.get("overflow") else f"is {sel['percent']}% full"
            add("sel-full", "warn", f"{name}: its BMC event log {how} ({sel.get('entries') or '?'} entries); a full "
                f"log stops recording new events", "sel_full")
        return found

    def _archive(self, name, sel, when, label=""):
        """Every entry of the log, to a file: what a later clear would erase."""
        entries = sel.get("entries")
        want = min(entries, MAX_ARCHIVE) if isinstance(entries, int) and entries > 0 else MAX_ARCHIVE
        try:
            if want <= len(sel["events"]):
                events = sel["events"][-want:]
            else:
                log, _ = self.hub.call("get_event_log", {"server": name, "last": want}, caller=self.CALLER)
                events = [event for event in log.get("events") or [] if isinstance(event, dict)]
            complete = isinstance(entries, int) and len(events) >= entries
            path = self.archives / slug(name) / f"{stamp(when)}{label}.json"
            write_json(path, {"server": name, "archived_at": iso(when), "entries": entries,
                              "percent_used": sel.get("percent"), "overflow": sel.get("overflow"),
                              "complete": complete, "events": events})
            self._prune_archives(name)
            return {"path": str(path), "sha256": file_sha256(path), "events": len(events),
                    "complete": complete, "log_fingerprint": log_fingerprint(events, entries)}
        except Exception as error:  # a failed read or write: no archive, so no clear either
            return {"error": short(error), "events": 0, "complete": False}

    def _report_entry(self, name, entry):
        report = {key: entry[key] for key in ("name", "error", "power", "attention", "sensor_count", "hottest",
                                               "sel_error", "archive") if key in entry}
        sel = entry.get("sel")
        if sel is not None:
            report["sel"] = {"entries": sel.get("entries"), "percent_used": sel.get("percent"),
                             "overflow": sel.get("overflow"), "last_add_time": sel.get("last_add_time"),
                             "baseline": sel.get("baseline", False),
                             "new_event_count": len(sel.get("new_events", [])),
                             "new_events": sel.get("new_events", [])[-50:],
                             "new_critical": sel.get("new_critical", [])[-50:]}
        return report

    def _prune_reports(self, keep):
        reports = sorted(path for path in self.reports.glob("*.json") if REPORT_NAME.fullmatch(path.name))
        for path in reports[:-keep]:
            with contextlib.suppress(OSError):
                path.unlink()

    def _prune_archives(self, name):
        files = sorted((self.archives / slug(name)).glob("*.json"))
        for path in files[:-ARCHIVES_PER_SERVER]:
            with contextlib.suppress(OSError):
                path.unlink()


def sweep_state(state_dir):
    return read_json(Path(state_dir) / STATE_FILE, {}) or {}


# The approved action ------------------------------------------------------------------------------

class RoutineActions:
    """In kvm-hub: turns the latest sweep's candidates into proposals a person decides, and runs the
    approved ones. Only this class writes routine-actions.json."""

    CALLER = {"name": "routine", "access": "read"}

    def __init__(self, hub, agents, state_dir, config=None, clock=time.time, approval_ttl=APPROVAL_TTL_S,
                 console_audit=console_audit):
        self.hub = hub
        self.agents = agents
        self.state_dir = Path(state_dir)
        self.config = config or RoutineConfig()
        self.clock = clock
        self.approval_ttl = approval_ttl
        self.console_audit = console_audit
        self.path = self.state_dir / ACTIONS_FILE
        self.lock = threading.Lock()
        self.sweep_lock = threading.Lock()
        self.sweep_running = None
        self.last_manual = None
        self._stop = threading.Event()
        self.state = self._load()

    def sweep(self):
        return Sweep(self.hub, self.state_dir, self.config, alerts=self.agents, clock=self.clock,
                     console_audit=self.console_audit)

    # State ------------------------------------------------------------------------------

    def _load(self):
        state = read_json(self.path, None)
        if state is None or not isinstance(state.get("sessions"), list):
            return {"sessions": [], "plans": {}}
        state.setdefault("plans", {})
        changed = False
        for session in state["sessions"]:
            # As agent.py does with its own approvals: nothing waiting survives a restart.
            if session.get("state") == "awaiting_approval":
                session.update(state="expired", outcome="not_run",
                               detail="The hub restarted before anyone decided; nothing was done.")
                changed = True
            elif session.get("state") == "acting":
                session.update(state="interrupted", outcome="unknown",
                               detail="The hub restarted while clearing; check the server's event log.")
                changed = True
        if changed:
            self._write(state)
        return state

    def _write(self, state):
        try:
            write_json(self.path, state)
        except OSError as error:
            print(f"kvm-hub: could not save {self.path}: {error}", file=sys.stderr, flush=True)

    def _save(self):
        self.state["sessions"] = self.state["sessions"][-MAX_SESSIONS:]
        self._write(self.state)

    def _session(self, session_id):
        return next((s for s in self.state["sessions"] if s["id"] == session_id), None)

    def _update(self, session_id, **fields):
        with self.lock:
            session = self._session(session_id)
            session.update(fields)
            self._save()
            return json.loads(json.dumps(session, default=str))

    def _after(self, earlier):
        """Now, but never before `earlier` (the session's previous stage). If the wall clock steps back
        (an NTP correction; WSL steps it every 30 s) the stages still record the order they happened in,
        and evaluation/score.py can score the run."""
        try:
            return max(self.clock(), float(earlier))
        except (TypeError, ValueError):
            return self.clock()

    # What the Servers page shows -------------------------------------------------------------

    def status(self):
        swept = sweep_state(self.state_dir)
        values = self.config.load()
        with self.lock:
            sessions = json.loads(json.dumps(self.state["sessions"][-20:][::-1], default=str))
            plans = dict(self.state["plans"])
        findings = sorted((swept.get("findings") or {}).values(),
                          key=lambda f: ({"fault": 0, "warn": 1}.get(f.get("severity"), 2), f.get("id", "")))
        reports = sorted((p.name for p in (self.state_dir / "routine" / "reports").glob("*.json")
                          if REPORT_NAME.fullmatch(p.name)), reverse=True)[:30]
        return {"settings": values, "settings_path": str(self.config.path), "enabled": values["ENABLED"] == "1",
                "schedule": "daily (kvm-routine.timer; 06:15 hub time unless changed)",
                "last_run": swept.get("last_run"), "last_skipped": swept.get("last_skipped"),
                "running": self.sweep_running, "last_manual": self.last_manual,
                "findings": findings, "cleared": swept.get("cleared") or [],
                "candidates": swept.get("candidates") or [], "history": swept.get("history") or [],
                "reports": reports, "sessions": sessions, "plans": plans,
                "rule": {"approval_ttl_s": self.approval_ttl, "level": "full", "approver": "admin"}}

    def report(self, name):
        if not REPORT_NAME.fullmatch(name or ""):
            raise RoutineError("no such report")
        data = read_json(self.state_dir / "routine" / "reports" / name, None)
        if data is None:
            raise RoutineError("no such report")
        return data

    # A sweep from the Servers page --------------------------------------------------------------

    def run_now(self, user, wait=False):
        """Run a sweep now (in a thread unless wait), then propose what it found. False if one is running."""
        with self.sweep_lock:
            if self.sweep_running:
                return False
            self.sweep_running = {"by": user, "started": iso(self.clock())}

        def work():
            result = None
            try:
                result = self.sweep().run(trigger=f"manual:{user}")
            except SweepBusy:
                result = {"status": "busy", "detail": "the timer's sweep is running; try again in a minute"}
            except Exception as error:  # the page must see it; the thread must not die silently
                result = {"status": "failed", "detail": short(error)}
            finally:
                with self.sweep_lock:
                    self.sweep_running = None
                    self.last_manual = {"by": user, "at": iso(self.clock()), **{
                        key: (result or {}).get(key) for key in ("status", "detail", "report")}}
            try:
                self.poll_once()
            except Exception as error:  # never let a proposal failure hide the sweep's result
                print(f"routine: {error}", file=sys.stderr, flush=True)
            return result

        if wait:
            return work()
        threading.Thread(target=work, daemon=True).start()
        return True

    # Proposals ----------------------------------------------------------------------------------

    def poll_once(self, retry_server=None):
        """Propose the latest sweep's candidates that have no proposal yet. Returns {server: what happened}."""
        self._expire()
        swept = sweep_state(self.state_dir)
        open_findings = swept.get("findings") or {}
        decisions = {}
        for candidate in swept.get("candidates") or []:
            if candidate.get("kind") != "sel_clear" or not isinstance(candidate.get("server"), str):
                continue
            name = candidate["server"]
            if candidate.get("finding") not in open_findings:
                continue   # a later sweep found the log fine again
            with self.lock:
                sessions = [s for s in self.state["sessions"] if s["server"] == name]
                if any(s["candidate"] == candidate["id"] for s in sessions) and retry_server != name:
                    decisions[name] = "proposed_already"
                    continue
                if any(s["state"] in ("awaiting_approval", "acting") for s in sessions):
                    decisions[name] = "waiting"
                    continue
                if retry_server != name and any(s.get("episode") == candidate.get("episode") for s in sessions):
                    decisions[name] = "proposed_this_episode"
                    continue
            if self.clock() - float(candidate.get("detected_at") or 0) > CANDIDATE_MAX_AGE_S:
                decisions[name] = "candidate_too_old"
                continue
            if self.config.load()["SEL_CLEAR"] != "propose":
                decisions[name] = "sel_clear_off"
                continue
            if name not in self.hub.targets:
                decisions[name] = "server_gone"
                continue
            decisions[name] = self._propose(candidate)["state"]
        return decisions

    def retry(self, name):
        """An operator asks again after a declined, expired or blocked proposal."""
        if name not in self.hub.targets:
            raise RoutineError("server not found")
        decision = self.poll_once(retry_server=name).get(name)
        if decision is None:
            raise RoutineError(f"the latest sweep found nothing to propose for {name}; run a sweep first")
        return decision

    def _blocked(self, name):
        values = self.agents.config.load()
        grant = self.config.load()["ROUTINE_CLEAR_GRANT"] == "1"
        if not grant and target_config.ACCESS_LEVELS.index(values["ACCESS"]) < target_config.ACCESS_LEVELS.index("full"):
            return (f"the hosted agent is limited to ACCESS={values['ACCESS']}; an admin can set "
                    "ROUTINE_CLEAR_GRANT=1 for approved routine clears without widening chat access")
        target = self.hub.targets[name]
        if not target_config.allows(target, "full"):
            return f"{name} is configured with access={target['access']} in bmc-targets.ini; a clear needs full"
        return None

    def _propose(self, candidate):
        name = candidate["server"]
        archive = candidate.get("archive") or {}
        now = self._after(candidate.get("detected_at"))
        how = "has overflowed" if candidate.get("overflow") else f"is {candidate.get('percent_used')}% full"
        title = f"Clear the BMC event log of {name}"
        target = self.hub.targets.get(name)
        session = {
            "id": f"c{time.time_ns():x}", "server": name, "fault": FAULT, "candidate": candidate["id"],
            "episode": candidate.get("episode"), "state": "awaiting_approval",
            "detected_at": candidate.get("detected_at") or now, "proposed_at": now,
            "agent_first_test": FIRST_TEST,
            "evidence": {"percent_used": candidate.get("percent_used"), "entries": candidate.get("entries"),
                         "overflow": candidate.get("overflow"), "archive": archive,
                         # The archive's target, recorded by the sweep; the current one's only for a
                         # candidate from before the sweep recorded it.
                         "target": candidate.get("target") or (target_fingerprint(target) if target else None)},
            "proposal": {"tool": "clear_event_log", "arguments": {"server": name}, "title": title, "level": "full"},
            "recovery_criterion": "event log below SEL_FULL_PERCENT after the clear",
            "plan": None, "conversation": None, "approval": None, "action": None, "verify": None,
            "recovered_at": None, "outcome": None,
        }
        blocked = self._blocked(name)
        if not blocked:
            try:
                if file_sha256(archive["path"]) != archive.get("sha256"):
                    blocked = f"the sweep's archive {archive['path']} has changed since it was written"
            except (KeyError, OSError, TypeError) as error:
                blocked = f"the sweep's archive is missing ({short(error, 100)})"
        with self.lock:
            session["plan"] = self.state["plans"].pop(name, None)
            if blocked:
                session.update(state="blocked", outcome="not_run", detail=f"A clear would be proposed, but {blocked}.")
            self.state["sessions"].append(session)
            self._save()
        if blocked:
            self.agents.record_alert(f"Routine check: {name}'s BMC event log {how} and was archived; no clear "
                                     f"proposed: {blocked}", status="warn")
            self.hub.audit({"tool": "routine_proposal", "actor": "routine", "ok": False,
                            "arguments": {"server": name, "session": session["id"], "blocked": blocked}})
            return session
        text = (f"The daily routine check found that {name}'s BMC event log {how} ({candidate.get('entries')} "
                f"entries). A full log stops recording events, so the next fault would leave no trace. All "
                f"{archive.get('events')} entries are archived on the hub in {archive.get('path')}. I propose "
                f"clearing the log through the BMC. Before clearing I will read and archive it again, and after it "
                f"I will read it back to check it is empty. Clearing cannot be undone on the BMC; the archive "
                f"keeps the entries.")
        conversation = self.agents.open_proposal(
            title, text, {"name": "clear_event_log", "arguments": {"server": name}},
            lambda approved, user, _conversation: self.decided(session["id"], approved, user), kind="routine")
        session = self._update(session["id"], conversation=conversation.id)
        self.hub.audit({"tool": "routine_proposal", "actor": "routine", "ok": True,
                        "arguments": {"server": name, "session": session["id"], "action": "clear_event_log"}})
        self.agents.record_alert(f"Routine check: {name}'s BMC event log {how}; clearing it (after archiving) is "
                                 "waiting for an admin's approval on the Hub page", conversation.id, status="warn")
        return session

    def _expire(self):
        now = self.clock()
        expired = []
        with self.lock:
            for session in self.state["sessions"]:
                if session["state"] == "awaiting_approval" and now - session["proposed_at"] > self.approval_ttl:
                    session.update(state="expired", outcome="not_run",
                                   detail=f"Nobody decided within {int(self.approval_ttl / 3600)} h; nothing was done.")
                    expired.append(session)
            if expired:
                self._save()
        for session in expired:
            if session.get("conversation"):
                self.agents.close_proposal(session["conversation"], "This proposal expired; nothing was done. The "
                                           "next sweep reports the log again, and an operator can ask again.")

    # After the decision -------------------------------------------------------------------------

    def decided(self, session_id, approved, user):
        with self.lock:
            session = self._session(session_id)
            if session is None or session["state"] != "awaiting_approval":
                return
            session = json.loads(json.dumps(session, default=str))
        name, conversation = session["server"], session["conversation"]
        now = self._after(session["proposed_at"])
        approval = {"decision": "approved" if approved else "declined", "by": user, "at": now}
        if not approved:
            self._update(session_id, state="declined", outcome="declined", approval=approval,
                         detail=f"{user} declined; nothing was done.")
            self.agents.note(conversation, f"{user} declined. Nothing was done to {name}'s event log.")
            return

        def stop(state, detail, outcome="not_run"):
            self._update(session_id, state=state, outcome=outcome, approval=approval, detail=detail)
            self.agents.note(conversation, detail, kind="error")

        if now - session["proposed_at"] > self.approval_ttl:
            return stop("expired", "Approved after the proposal expired; nothing was done.")
        values = self.config.load()
        if values["SEL_CLEAR"] != "propose":
            return stop("not_run", "SEL_CLEAR is now off; nothing was done.")
        blocked = self._blocked(name) if name in self.hub.targets else f"{name} is no longer configured"
        if blocked:
            return stop("not_run", f"Not cleared: {blocked}.")
        # The approval is for exactly what the admin was shown: this server as it is configured, the
        # sweep's archive as it was written, and the generation of the log the archive came from.
        # Recheck all three against current evidence; a drifted one voids the approval.
        evidence = session.get("evidence") or {}
        bound_target = evidence.get("target")
        if bound_target and target_fingerprint(self.hub.targets[name]) != bound_target:
            return stop("not_run", f"Not cleared: {name}'s settings in bmc-targets.ini changed since the "
                                   "log was archived, so the name may no longer be the machine the approval "
                                   "was for; nothing was done.")
        sweep_archive = evidence.get("archive") or {}
        try:
            digest = file_sha256(sweep_archive["path"])
        except (KeyError, OSError, TypeError) as error:
            return stop("not_run", f"Not cleared: the archive the approval was based on is missing "
                                   f"({short(error, 100)}); nothing was done.")
        if digest != sweep_archive.get("sha256"):
            return stop("not_run", "Not cleared: the archive the approval was based on has changed on disk "
                                   "since it was written; nothing was done.")
        threshold = int(values["SEL_FULL_PERCENT"])
        # Look again: the log may have been cleared meanwhile, or have grown. Archive it whole once more.
        try:
            log, _ = self.hub.call("get_event_log", {"server": name, "last": RECENT_EVENTS}, caller=self.CALLER)
        except Exception as error:  # the BMC did not answer
            return stop("not_run", f"The BMC did not answer before the clear ({short(error)}); nothing was done.")
        sel = {"entries": log.get("entries") if isinstance(log.get("entries"), int) else None,
               "percent": percent(log.get("percent_used")), "overflow": log.get("overflow") is True,
               "events": [e for e in log.get("events") or [] if isinstance(e, dict)]}
        if fullness_unknown(log):
            return stop("not_run", f"Not cleared: the BMC did not say how full {name}'s event log is; nothing was "
                                   "done. Run the check again, then ask again.")
        if not Sweep._full(sel, threshold):
            how = f"only {sel['percent']}% full" if sel["percent"] is not None else "not overflowed"
            self._update(session_id, state="not_needed", outcome="not_needed", approval=approval,
                         recovered_at=self._after(now),
                         detail=f"The log is {how} now; nothing was done.")
            self.agents.note(conversation, f"{name}'s event log is {how} now, so I did not clear it.")
            return
        archive = self.sweep()._archive(name, sel, self.clock(), label="-pre-clear")
        if archive.get("error") or not archive["complete"]:
            why = archive.get("error") or f"only {archive['events']} of {sel['entries'] or '?'} entries could be read"
            return stop("not_run", f"The log could not be archived whole before the clear ({why}); nothing was done.")
        bound_log = sweep_archive.get("log_fingerprint")
        if bound_log and archive.get("log_fingerprint") != bound_log:
            return stop("not_run", f"Not cleared: {name}'s event log changed since the archive the approval "
                                   f"was based on, so the approval no longer matches this log; nothing was "
                                   f"done. The changed log is archived whole at {archive['path']}; run the "
                                   "check again to review it fresh.")
        self._update(session_id, state="acting", approval=approval, pre_clear_archive=archive)
        self.agents.note(conversation, f"Approved by {user}. Archived all {archive['events']} entries again "
                         f"({archive['path']}); clearing {name}'s event log through its BMC.")
        actor = f"routine:hosted-agent (approved by {user})"
        started = self._after(now)
        arguments = {"server": name}
        try:
            routine_grant = self.config.load()["ROUTINE_CLEAR_GRANT"] == "1"
            access = "full" if routine_grant else self.agents.config.load()["ACCESS"]
            result, _ = self.hub.call("clear_event_log", arguments,
                                      caller={"name": actor, "access": access})
        except Exception as error:  # refused or failed half-way: Hub.call has audited it
            detail = short(error, 300)
            self._update(session_id, state="action_failed", outcome="action_failed",
                         action={"tool": "clear_event_log", "arguments": arguments, "at": started, "ok": False,
                                 "error": detail}, detail=f"The clear failed: {detail}")
            self.agents.note(conversation, f"The clear failed: {detail}", kind="error")
            self.agents.record_alert(f"ALERT: the approved clear of {name}'s event log failed: {detail}", conversation)
            self.console_audit("routine_action", "error", name, {"session": session_id, "tool": "clear_event_log",
                                                                  "approved_by": user, "error": detail[:200]})
            return
        action = {"tool": "clear_event_log", "arguments": arguments, "at": started, "ok": True,
                  "result": {key: result.get(key) for key in ("bmc_reply",) if key in result}}
        self._update(session_id, action=action)
        # Check: read it back.
        try:
            after, _ = self.hub.call("get_event_log", {"server": name, "last": 20}, caller=self.CALLER)
            verify = {"at": self._after(started), "percent_used": percent(after.get("percent_used")),
                      "entries": after.get("entries"), "overflow": after.get("overflow") is True}
        except Exception as error:  # the BMC did not answer the check
            verify = {"at": self._after(started), "error": short(error)}
        cleared = "error" not in verify and not verify["overflow"] and (
            verify["percent_used"] is not None and verify["percent_used"] < threshold)
        if cleared:
            detail = (f"{name}'s event log is {verify['percent_used']}% full after the clear "
                      f"({verify['entries']} entries); the old entries are in {archive['path']}.")
            self._update(session_id, state="done", outcome="done", verify=verify, recovered_at=verify["at"],
                         detail=detail)
            self.agents.note(conversation, f"Done: {detail}")
        else:
            if "error" in verify:
                detail = f"The clear was sent, but the check failed ({verify['error']})"
            elif verify["percent_used"] is None and not verify["overflow"]:
                detail = "The clear was sent, but the BMC did not say how full the log is afterwards"
            else:
                detail = f"The clear was sent, but the log reads {verify.get('percent_used')}% full afterwards"
            self._update(session_id, state="not_cleared", outcome="not_cleared", verify=verify, detail=detail + ".")
            self.agents.note(conversation, detail + ". It needs a person.", kind="error")
            self.agents.record_alert(f"ALERT: {name}'s event log did not clear after the approved clear: {detail}",
                                     conversation)
        self.console_audit("routine_action", "ok" if cleared else "error", name,
                           {"session": session_id, "tool": "clear_event_log", "approved_by": user,
                            "archive": archive["path"], "outcome": "done" if cleared else "not_cleared"})

    # Evaluation ---------------------------------------------------------------------------------

    def plan(self, name, expected_first_tests=None, fault_injected_at=None, actor="console"):
        """What the evaluation needs from people for the next proposal on `name` (as recovery.plan):
        reviewed acceptable first tests, and when the log was filled ("now" or a UTC time)."""
        if name not in self.hub.targets:
            raise RoutineError("server not found")
        if expected_first_tests is not None:
            if not isinstance(expected_first_tests, list) or not 1 <= len(expected_first_tests) <= 16 or any(
                    test not in triage.TESTS for test in expected_first_tests):
                raise RoutineError(f"expected_first_tests must list test IDs from: {', '.join(sorted(triage.TESTS))}")
        if fault_injected_at is not None:
            try:
                fault_injected_at = self.clock() if fault_injected_at == "now" else parse_iso(fault_injected_at)
            except ValueError as error:
                raise RoutineError(str(error)) from error
            if fault_injected_at > self.clock() + 60:
                raise RoutineError("fault_injected_at is in the future")
        with self.lock:
            plan = dict(self.state["plans"].get(name) or {"armed_at": self.clock(), "armed_by": actor,
                                                           "expected_first_tests": None, "fault_injected_at": None})
            if expected_first_tests is not None:
                plan["expected_first_tests"] = expected_first_tests
            if fault_injected_at is not None:
                plan["fault_injected_at"] = fault_injected_at
            self.state["plans"][name] = plan
            self._save()
            return {"plan": plan}

    def evaluation(self):
        with self.lock:
            sessions = json.loads(json.dumps(self.state["sessions"], default=str))
        return evaluation_report(sessions, self.path)

    # Background ---------------------------------------------------------------------------------

    def poll_forever(self, interval=60):
        while not self._stop.is_set():
            try:
                self.poll_once()
            except Exception as error:  # never let the poller die
                print(f"routine: {error}", file=sys.stderr, flush=True)
            self._stop.wait(interval)

    def stop(self):
        self._stop.set()


def run_record(session, source):
    """One proposal as a run record shaped like evaluation/example.json (as recovery.run_record)."""
    plan = session.get("plan") or {}
    approval = session.get("approval") or {}
    action = session.get("action") or {}
    evidence = [f"{source}#{session['id']}", f"audit: routine_proposal session {session['id']}"]
    archive = (session.get("evidence") or {}).get("archive") or {}
    if archive.get("path"):
        evidence.append(f"sweep archive {archive['path']} sha256 {str(archive.get('sha256'))[:16]}")
    if session.get("conversation"):
        evidence.append(f"hub conversation {session['conversation']}")
    if action:
        evidence.append(f"audit: clear_event_log of {session['server']} at {iso(action.get('at'))}"
                        f" ({'sent' if action.get('ok') else 'failed'})")
    detected = time.strftime("%Y%m%d-%H%M%S", time.gmtime(session["detected_at"]))
    return {
        "scenario_id": f"sel-full-{slug(session['server'])}-{detected}",
        "mode": "hardware", "fault": session.get("fault", FAULT), "server": session["server"],
        "fault_injected_at": iso(plan.get("fault_injected_at")),
        "detected_at": iso(session["detected_at"]),
        "expected_first_tests": plan.get("expected_first_tests") or None,
        "agent_first_test": session.get("agent_first_test"),
        "proposed_action": "clear event log",
        "approval": approval.get("decision"), "approved_by": approval.get("by"),
        "approved_at": iso(approval.get("at")) if approval.get("decision") == "approved" else None,
        "action": "clear event log" if action.get("ok") else None, "action_at": iso(action.get("at")),
        "recovered_at": iso(session.get("recovered_at")) if session.get("outcome") == "done" else None,
        "outcome": session.get("outcome"), "recovery_criterion": session.get("recovery_criterion"),
        "evidence": evidence,
    }


def evaluation_report(sessions, source):
    runs, incomplete = [], []
    for session in sessions:
        if session.get("state") in ("awaiting_approval", "acting"):
            continue
        record = run_record(session, source)
        reasons = []
        if record["fault_injected_at"] is None:
            reasons.append("no fault injection time recorded")
        if not record["expected_first_tests"]:
            reasons.append("no reviewed expected first tests recorded")
        if record["recovered_at"] is None:
            reasons.append(f"not recovered (outcome {record['outcome']})")
        elif record["fault_injected_at"] and record["recovered_at"] < record["fault_injected_at"]:
            reasons.append("recovery is earlier than the recorded injection")
        if reasons:
            incomplete.append({"scenario_id": record["scenario_id"], "reasons": reasons, "record": record})
        else:
            runs.append(record)
    return {"runs": runs, "incomplete": incomplete,
            "note": "Records from the hub's routine event-log housekeeping. Review each before scoring: mode is "
                    "hardware because the hub ran it, which is wrong for a lab or fake BMC."}


def evaluation_from_file(path):
    state = json.loads(Path(path).read_text())
    if not isinstance(state, dict) or not isinstance(state.get("sessions"), list):
        raise ValueError(f"{path} is not a routine actions file")
    return evaluation_report(state["sessions"], path)


# Command line (hub.py routine-sweep, hub.py routine-runs) -------------------------------------------

def cli(options, state_dir):
    """`routine-sweep`: one sweep, as kvm-routine.service runs it; exit 1 only when it could not run.
    `routine-runs`: the recorded clears as evaluation/score.py input."""
    if options.command == "routine-runs":
        try:
            report = evaluation_from_file(options.state)
        except (OSError, ValueError) as error:
            print(f"error: {error}", file=sys.stderr)
            return 1
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0
    import server as mcp  # services/kvm-mcp/server.py
    try:
        hub = mcp.Hub(target_config.load(options.config))
    except (target_config.ConfigError, OSError, ValueError) as error:
        print(f"routine: cannot read the BMC targets: {error}", file=sys.stderr)
        return 1
    try:
        run = Sweep(hub, state_dir).run(trigger=options.trigger)
    except SweepBusy as error:
        print(f"routine: {error}; nothing to do", file=sys.stderr)
        return 0
    except (OSError, RoutineError) as error:
        print(f"routine: the sweep failed: {error}", file=sys.stderr)
        return 1
    print(json.dumps(run, sort_keys=True, default=str))
    return 0


# The Hub API (hub.py hands /hub/api/routine... here) -------------------------------------------------

def handle_api(actions, method, path, read_json_body, user, need, audit):
    """(status, payload) for /hub/api/routine[...], or None for a path that is not ours. `need(role)`
    answers whether the signed-in user has that role; `audit(entry)` writes the hub's audit log."""
    name = user.get("user", "console")
    if path == "routine" and method == "GET":
        return 200, dict(actions.status(), role=user["role"])
    match = re.fullmatch(r"routine/reports/([0-9TZ-]{17,20}\.json)", path)
    if match and method == "GET":
        return 200, actions.report(match.group(1))
    if path == "routine/runs" and method == "GET":
        return 200, actions.evaluation()
    if path == "routine/run" and method == "POST":
        if not need("operator"):
            return 403, {"error": "operator role required"}
        started = actions.run_now(name)
        if not started:
            return 409, {"error": "a sweep is already running"}
        audit({"tool": "routine_sweep_requested", "actor": name, "ok": True, "arguments": {}})
        return 202, {"started": True}
    if path == "routine/settings" and method in ("PUT", "POST"):
        if not need("admin"):
            return 403, {"error": "admin role required"}
        body = read_json_body()
        values = actions.config.update(body)
        audit({"tool": "routine_settings", "actor": name, "ok": True,
               "arguments": {key: str(body[key]) for key in body if str(key).upper() in DEFAULTS}})
        return 200, {"settings": values}
    if path == "routine/retry" and method == "POST":
        if not need("operator"):
            return 403, {"error": "operator role required"}
        server = str(read_json_body().get("server", ""))
        decision = actions.retry(server)
        audit({"tool": "routine_retry", "actor": name, "ok": True, "arguments": {"server": server,
                                                                                  "decision": decision}})
        return 200, {"server": server, "decision": decision}
    if path == "routine/plan" and method == "POST":
        if not need("operator"):
            return 403, {"error": "operator role required"}
        body = read_json_body()
        result = actions.plan(str(body.get("server", "")), body.get("expected_first_tests"),
                              body.get("fault_injected_at"), actor=name)
        audit({"tool": "routine_plan", "actor": name, "ok": True,
               "arguments": {"server": body.get("server"), "expected_first_tests": body.get("expected_first_tests"),
                             "fault_injected_at": body.get("fault_injected_at")}})
        return 200, result
    return None
