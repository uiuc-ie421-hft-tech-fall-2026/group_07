"""Hung host recovery: the hub agent's first fix playbook (SEMESTER-MVP D3).

A server whose power is on but whose operating system has stopped answering is
proposed for a BMC power reset. A person approves or declines the reset on the
Hub page, through the same approval as the hosted agent's own control actions
(agent.py decide); nothing changes without that. After an approved reset the
playbook rechecks power, the BMC event log and the OS health check until the
check passes again or recovery_timeout runs out, and says which.

Detection is deliberately conservative. A proposal needs all of:

1. An OS health check for the server (`os_check` in bmc-targets.ini: an SSH
   banner, a TCP connect or a ping to the server's own address). Without one the
   playbook never proposes anything.
2. That check failing MISSES times in a row (default 3, every `os_check_seconds`,
   default 15), the first failure at least MIN_SPAN_S (45 s) before the last. A
   check that could not be made (the checker broke or gave no result, or the hub
   could not resolve or route to the address) is unknown: it neither counts as a
   failure nor ends the run, and nothing is decided on it.
3. The BMC answering and reporting chassis power on. Off is not hung, and a BMC
   that does not answer could not reset the host anyway.
4. No power action on the server in the hub's audit log for GRACE_S (600 s): it
   may be booting, or a person may be working on it. An audit log that cannot be
   read, or does not reach back that far, is not evidence that nobody acted.
5. When several servers have checks, not all of them failing (or unknown) at once,
   which points at the hub's own network instead.

The console's video (a frozen or black frame), a reading of the screen
(read_screen: its state and summary, docs/SCREEN-READING.md) and new BMC events
are recorded as evidence only, never as a trigger: a host whose display has gone
to sleep looks the same as a hung one on the screen. One proposal is made per outage: a
declined or unsuccessful one is not repeated until the check has passed again
(or an operator asks for a new check).

Before an approved reset is sent the playbook looks again, and does nothing
unless a fresh OS check fails outright (not passes, not unknown) in the same
outage the proposal was made for, the BMC reports power on, and the audit log
shows no power action on the server since the proposal or within GRACE_S.
The target route and access must still match the proposal. When multiple OS
checks are configured, another host must still answer to distinguish a target
failure from a hub-side outage.

Every proposal is kept in recovery.json in the agent's state directory with
the times the evaluation needs (docs/eval-methodology.md); `evaluation()`
turns them into the shape of evaluation/example.json for evaluation/score.py.
"""

import calendar
import errno
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import threading
import time

import supermicro
import targets as target_config
from ipmi import IpmiError
from playbook import triage

MISSES = 3
MIN_SPAN_S = 45
DEFAULT_INTERVAL_S = 15
GRACE_S = 600
APPROVAL_TTL_S = 900
REEVALUATE_S = 60          # a server found off, unreachable or recently power-cycled is read again after this
MAX_SESSIONS = 100
MAX_RECHECKS = 120
HISTORY = 200              # audit log entries read for the recent power action guard
STATE_FILE = "recovery.json"
FAULT = "hung_os"
CLOSED = ("declined", "expired", "blocked", "recovered", "recovered_without_action", "not_recovered",
          "not_run", "action_failed", "interrupted")


def iso(seconds):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(seconds)) if seconds is not None else None


def parse_iso(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", value):
        raise ValueError("times must be UTC, YYYY-MM-DDTHH:MM:SSZ")
    return float(calendar.timegm(time.strptime(value, "%Y-%m-%dT%H:%M:%SZ")))


def audit_time(text):
    """Seconds since the epoch from an audit line's time (local time with its UTC offset), or None."""
    match = re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)([+-])(\d\d)(\d\d)", text or "")
    if not match:
        return None
    try:
        local = calendar.timegm(time.strptime(match.group(1), "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        return None
    offset = int(match.group(3)) * 3600 + int(match.group(4)) * 60
    return float(local - offset if match.group(2) == "+" else local + offset)


def describe_check(check):
    if not check:
        return None
    host = f"[{check['host']}]" if ":" in check["host"] else check["host"]
    return f"{check['kind']}:{host}" + (f":{check['port']}" if check.get("port") else "")


def target_binding(target):
    """Non-secret route and authority fields that must still identify the proposed target."""
    return {key: target.get(key) for key in ("host", "driver", "interface", "ipmi_port",
                                             "os_check", "access", "inventory_id", "recovery_timeout")}


class HistoryUnavailable(Exception):
    """The hub's audit log could not say whether anyone acted on a server recently."""


# Socket errors that mean the hub could not make the check, not that the server failed it.
HUB_SIDE_ERRNOS = {errno.ENETUNREACH, errno.EACCES, errno.EPERM}


def probe(check, timeout=3.0):
    """One OS health check: {"ok": True or False, "detail": text}, or "ok": None when the hub could not
    make the check (no ping program, a name it cannot resolve, no route of its own). Never raises."""
    try:
        if check["kind"] == "ping":
            try:
                result = subprocess.run(["ping", "-c", "1", "-W", str(max(1, int(timeout))), check["host"]],
                                        capture_output=True, text=True, timeout=timeout + 2)
            except OSError as error:
                return {"ok": None, "detail": f"ping could not run: {error}"[:120]}
            if result.returncode not in (0, 1):  # ping exits 1 for no reply, 2 for any other error
                return {"ok": None, "detail": ("ping failed: " + (result.stderr or "").strip())[:120]}
            return {"ok": result.returncode == 0,
                    "detail": "echo reply" if result.returncode == 0 else "no echo reply"}
        with socket.create_connection((check["host"], check["port"]), timeout=timeout) as connection:
            if check["kind"] == "tcp":
                return {"ok": True, "detail": "connected"}
            connection.settimeout(timeout)
            banner = connection.recv(256)
        if banner.startswith(b"SSH-"):
            return {"ok": True, "detail": banner.split(b"\n")[0].strip().decode("ascii", "replace")[:80]}
        return {"ok": False, "detail": "connected, but no SSH banner"}
    except subprocess.TimeoutExpired:
        return {"ok": False, "detail": "ping timed out"}
    except socket.gaierror as error:
        return {"ok": None, "detail": f"the hub could not resolve {check['host']}: {error}"[:120]}
    except (OSError, ValueError) as error:
        unknown = isinstance(error, OSError) and error.errno in HUB_SIDE_ERRNOS
        return {"ok": None if unknown else False, "detail": (str(error) or type(error).__name__)[:120]}


def screen_note(screen):
    """One sentence on what the screen showed, for the proposal's text; empty without a reading."""
    if not screen:
        return ""
    if screen.get("state") == "unavailable":
        return f" The screen could not be read ({screen.get('detail', 'no frame')})."
    note = f" The screen reads {screen.get('state')}: {screen.get('summary', '')}".rstrip()
    if screen.get("state") == "blank_or_asleep":
        note += " A sleeping display alone is not a sign of a hang."
    if screen.get("stale"):
        note += " (an earlier reading: the screen model is rate limited)"
    return note


def slug(text):
    return re.sub(r"[^a-z0-9_-]+", "-", text.lower()).strip("-_")[:40] or "server"


class HungHostRecovery:
    CALLER = {"name": "recovery", "access": "read"}

    def __init__(self, hub, agents, state_dir, checker=probe, clock=time.time, sleep=time.sleep,
                 interval=None, misses=MISSES, min_span=MIN_SPAN_S, grace=GRACE_S, approval_ttl=APPROVAL_TTL_S):
        self.hub = hub
        self.agents = agents
        self.checker = checker
        self.clock = clock
        self.sleep = sleep
        configured = (getattr(hub, "config", None) or {}).get("hub", {}).get("os_check_seconds")
        self.interval = int(interval or configured or DEFAULT_INTERVAL_S)
        self.misses = misses
        self.min_span = min_span
        self.grace = grace
        self.approval_ttl = approval_ttl
        self.path = Path(state_dir) / STATE_FILE
        self.lock = threading.Lock()
        self.monitor = {}   # server -> {"failures": [times], "last": check result, "episode": session id, ...}
        self._stop = threading.Event()
        self.state = self._load()
        for name, session_id in self.state["outages"].items():   # still open across a restart
            self.monitor[name] = {"failures": [], "episode": session_id}

    # State ------------------------------------------------------------------------------

    def _load(self):
        try:
            state = json.loads(self.path.read_text())
            if not isinstance(state, dict) or not isinstance(state.get("sessions"), list):
                raise ValueError("not a recovery state file")
        except FileNotFoundError:
            return {"sessions": [], "plans": {}, "outages": {}}
        except (OSError, ValueError) as error:
            print(f"kvm-hub: ignoring unreadable {self.path}: {error}", file=sys.stderr, flush=True)
            return {"sessions": [], "plans": {}, "outages": {}}
        state.setdefault("plans", {})
        outages = state.get("outages") if isinstance(state.get("outages"), dict) else {}
        # A server no longer checked has no outage to keep open.
        state["outages"] = {name: outages[name] for name in outages if name in self.checked()}
        changed = state["outages"] != outages
        for session in state["sessions"]:
            # Nothing of a run survives a restart: the approval is dropped (as agent.py drops its own),
            # and a recheck that was under way did not finish, so its result is unknown.
            if session.get("state") == "awaiting_approval":
                session.update(state="expired", outcome="not_run",
                               detail="The hub restarted before anyone decided; nothing was done.")
                # Nobody answered, so the outage may be proposed again (it still needs an approval).
                state["outages"] = {name: session_id for name, session_id in state["outages"].items()
                                    if session_id != session.get("id")}
                changed = True
            elif session.get("state") == "recovering":
                session.update(state="interrupted", outcome="unknown",
                               detail="The hub restarted during the recheck after the reset; check the server.")
                changed = True
        if changed:
            try:
                self._write(state)
            except OSError as error:
                print(f"kvm-hub: could not save {self.path}: {error}", file=sys.stderr, flush=True)
        return state

    def _write(self, state):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as handle:
            json.dump(state, handle, separators=(",", ":"), default=str)
        os.replace(temporary, self.path)

    def _save(self):
        """Write the state; the caller holds self.lock."""
        self.state["sessions"] = self.state["sessions"][-MAX_SESSIONS:]
        try:
            self._write(self.state)
        except OSError as error:
            print(f"kvm-hub: could not save {self.path}: {error}", file=sys.stderr, flush=True)

    def _session(self, session_id):
        return next((s for s in self.state["sessions"] if s["id"] == session_id), None)

    def _close_outage(self, name):
        with self.lock:
            if self.state["outages"].pop(name, None) is not None:
                self._save()

    def _update(self, session_id, **fields):
        with self.lock:
            session = self._session(session_id)
            session.update(fields)
            self._save()
            return json.loads(json.dumps(session, default=str))

    def status(self):
        with self.lock:
            sessions = json.loads(json.dumps(self.state["sessions"][-20:][::-1], default=str))
            plans = dict(self.state["plans"])
        monitor = {}
        for name in self.checked():
            entry = self.monitor.get(name, {})
            monitor[name] = {"os_check": describe_check(self.hub.targets[name]["os_check"]),
                             "consecutive_failures": entry.get("failed", 0),
                             "last_check": entry.get("last"), "last_decision": entry.get("decision"),
                             "episode": entry.get("episode")}
        for session in sessions:
            session["scenario_id"] = scenario_id(session)
        return {"sessions": sessions, "plans": plans, "monitor": monitor, "interval_s": self.interval,
                "rule": {"misses": self.misses, "min_span_s": self.min_span, "grace_s": self.grace,
                         "approval_ttl_s": self.approval_ttl}}

    def checked(self):
        return sorted(name for name, target in self.hub.targets.items() if target.get("os_check"))

    # Detection --------------------------------------------------------------------------

    def _check(self, name):
        """One OS check: "ok" is True (passed), False (failed) or None (unknown: the check could not be
        made, so it says nothing about the server)."""
        try:
            result = dict(self.checker(self.hub.targets[name]["os_check"]))
        except Exception as error:  # a broken checker is a probe outage, not a failed host
            result = {"ok": None, "detail": f"the check could not run: {str(error) or type(error).__name__}"[:120]}
        if not isinstance(result.get("ok"), bool):
            result["ok"] = None
            result.setdefault("detail", "the check gave no result")
        result["time"] = iso(self.clock())
        return result

    def poll_once(self, names=None):
        """One round of OS health checks; propose a reset where the rule holds. Returns decisions."""
        names = [name for name in (names or self.checked()) if name in self.hub.targets
                 and self.hub.targets[name].get("os_check")]
        for name in names:
            result = self._check(name)
            now = self.clock()
            entry = self.monitor.setdefault(name, {"failures": []})
            entry["last"] = result
            if result["ok"] is None:
                # Unknown: the run of failures neither grows nor ends.
                entry["decision"] = "check_unknown"
            elif result["ok"]:
                entry.update(failures=[], failed=0, first_failure=None, episode=None, decision="healthy",
                             next_eval=0)
                self._close_outage(name)
            else:
                # The run of consecutive failures: its start and length, and the latest few times.
                if not entry["failures"]:
                    entry["first_failure"] = now
                entry["failed"] = entry.get("failed", 0) + 1
                entry["failures"] = (entry["failures"] + [now])[-20:]
        self._expire_proposals()
        # Only a check that passes shows the hub's own network works: one it could not make does not.
        all_failing = len(self.checked()) > 1 and all(
            self.monitor.get(name, {}).get("failures")
            or (self.monitor.get(name, {}).get("last") or {}).get("ok", False) is None
            for name in self.checked())
        decisions = {}
        for name in names:
            entry = self.monitor[name]
            if entry["last"]["ok"] is None:
                decisions[name] = "check_unknown"
            elif not entry["failures"]:
                decisions[name] = "healthy"
            elif all_failing:
                entry["decision"] = decisions[name] = "all_checks_failing"
            else:
                decisions[name] = self._evaluate(name, entry)
        return decisions

    def _evaluate(self, name, entry):
        failures = entry["failures"]
        now = self.clock()
        if entry.get("episode"):
            return "proposed_this_outage"
        if entry["failed"] < self.misses or failures[-1] - entry["first_failure"] < self.min_span:
            entry["decision"] = "waiting"
            return "waiting"
        if now < entry.get("next_eval", 0):
            return entry.get("decision") or "waiting"
        decision, evidence = self._assess(name, now)
        entry["decision"] = decision
        if decision != "propose":
            entry["next_eval"] = now + REEVALUATE_S
            return decision
        session = self._propose(name, entry, evidence, now)
        entry["episode"] = session["id"]
        return session["state"]

    def _overview(self, name):
        overview, _ = self.hub.call("server_overview", {"server": name, "events": 0}, caller=self.CALLER)
        chassis = overview.get("chassis") or {}
        if chassis.get("error"):
            raise IpmiError(chassis["error"], chassis.get("kind", "failed"))
        return overview, str(chassis.get("power", "unknown")).lower()

    def _events(self, name, last=30):
        try:
            log, _ = self.hub.call("get_event_log", {"server": name, "last": last}, caller=self.CALLER)
            return [event for event in log.get("events") or [] if isinstance(event, dict)]
        except Exception:
            return None

    def _recent_power_action(self, name, now, since=None):
        """The latest power action on `name` in the audit log within the grace period (or since `since`,
        when that is earlier), or None. Raises HistoryUnavailable when the log cannot say: an unreadable
        log, or one whose entries do not reach back to the start of the window, is not "nobody acted"."""
        cutoff = now - self.grace if since is None else min(since, now - self.grace)
        try:
            actions = self.hub.tool_recent_actions(HISTORY)["actions"]
        except Exception as error:
            raise HistoryUnavailable(f"the audit log could not be read: {str(error) or type(error).__name__}"[:200])
        if not isinstance(actions, list):
            raise HistoryUnavailable("the audit log gave no list of actions")
        for action in reversed(actions):
            if not isinstance(action, dict) or action.get("tool") != "power":
                continue
            if (action.get("arguments") or {}).get("server") != name:
                continue
            when = audit_time(action.get("time"))
            if when is None:
                raise HistoryUnavailable(f"a power action on {name} in the audit log has no readable time")
            if when >= cutoff:
                return action
        if len(actions) >= HISTORY:
            oldest = audit_time(actions[0].get("time")) if isinstance(actions[0], dict) else None
            if oldest is None or oldest > cutoff:
                raise HistoryUnavailable(f"the last {HISTORY} audit entries do not reach back far enough")
        return None

    def _frame_age(self, name):
        target = self.hub.targets[name]
        if target.get("driver") not in ("supermicro-x9", "auto"):
            return None
        try:
            return round(time.time() - supermicro.console_frame_path(target["host"]).stat().st_mtime, 1)
        except (OSError, ValueError):
            return None

    def _assess(self, name, now):
        """(decision, evidence) for a server whose OS check keeps failing."""
        try:
            overview, power = self._overview(name)
        except Exception as error:  # an unreadable BMC, whatever the cause
            return "bmc_unreachable", {"error": str(error)[:200]}
        if power != "on":
            return "powered_off" if power == "off" else "power_unknown", {"power": power}
        try:
            recent = self._recent_power_action(name, now)
        except HistoryUnavailable as error:
            return "power_history_unknown", {"error": str(error)}
        if recent:
            return "recent_power_action", {"action": recent}
        sensors = (overview.get("sensors") or {}).get("problems") or []
        observation = {"power": {"state": "on", "source": "bmc"},
                       "bmc_health": {"reachable": True, "stale": False}, "bmc_sensors": sensors}
        return "propose", {"power": power, "attention": overview.get("attention") or [],
                           "sensor_problems": sensors[:20], "observation": observation,
                           "console_frame_age_s": self._frame_age(name), "screen": self._screen(name)}

    def _screen(self, name):
        """What the screen shows before a reset is proposed (read_screen), as evidence; None when the hub
        has no screen reader. Never raises: a failed read is recorded as unavailable."""
        if getattr(self.hub, "screen_reader", None) is None:
            return None
        try:
            reading, _ = self.hub.call("read_screen", {"server": name}, caller=self.CALLER)
        except Exception as error:
            return {"state": "unavailable", "detail": (str(error) or type(error).__name__)[:200]}
        keys = ("state", "summary", "confidence", "method", "source", "read_at", "cached", "rate_limited", "stale")
        shown = {key: reading[key] for key in keys if key in reading}
        if (reading.get("fields") or {}).get("panic_reason"):
            shown["panic_reason"] = reading["fields"]["panic_reason"]
        return shown

    def _propose(self, name, entry, evidence, now):
        target = self.hub.targets[name]
        check = describe_check(target["os_check"])
        decision = triage.recommend(evidence["observation"])
        events = self._events(name)
        failures = entry["failures"]
        values = self.agents.config.load()
        title = f"BMC power reset of {name}"
        session = {
            "id": f"r{time.time_ns():x}", "server": name, "fault": FAULT, "state": "awaiting_approval",
            "target_binding": target_binding(target),
            "detected_at": now, "first_failed_check_at": entry["first_failure"], "failed_checks": entry["failed"],
            "os_check": check, "recovery_criterion": f"{check} passes again",
            "recovery_timeout_s": target.get("recovery_timeout") or 600,
            "agent_first_test": decision["next_test"]["id"], "triage": decision,
            "evidence": {"power": evidence["power"], "attention": evidence["attention"],
                         "sensor_problems": evidence["sensor_problems"],
                         "console_frame_age_s": evidence["console_frame_age_s"],
                         "screen": evidence.get("screen"),
                         "last_check": entry.get("last"), "events_before": events},
            "proposal": {"tool": "power", "arguments": {"server": name, "action": "reset"}, "title": title,
                         "level": "control"},
            "plan": None, "conversation": None, "approval": None, "action": None, "rechecks": [],
            "recovered_at": None, "outcome": None,
        }
        blocked = None
        if target_config.ACCESS_LEVELS.index(values["ACCESS"]) < 1:
            blocked = (f"the hosted agent is limited to ACCESS={values['ACCESS']}; an admin can raise it to "
                       "control on the Hub page")
        elif not target_config.allows(target, "control"):
            blocked = f"{name} is configured with access={target['access']} in bmc-targets.ini"
        with self.lock:
            plan = self.state["plans"].pop(name, None)
            session["plan"] = plan
            if blocked:
                session.update(state="blocked", outcome="not_run", detail=f"A reset would be proposed, but {blocked}.")
            self.state["sessions"].append(session)
            self.state["outages"][name] = session["id"]
            self._save()
        span = int(failures[-1] - entry["first_failure"])
        text = (f"{name} looks hung: its power is on (BMC), but {check} failed {entry['failed']} times in a row "
                f"over {span} s. First test: {decision['next_test']['id']}. I propose a hard reset through the "
                f"BMC. A reset loses anything unsaved on {name}. After it I will watch {check} for up to "
                f"{session['recovery_timeout_s']} s." + screen_note(evidence.get("screen")))
        if blocked:
            self.agents.record_alert(f"ALERT: {name} looks hung (power on, {check} failing); no reset proposed: "
                                     f"{blocked}")
            self.hub.audit({"tool": "recovery_proposal", "actor": "recovery", "ok": False,
                            "arguments": {"server": name, "session": session["id"], "blocked": blocked}})
            return session
        conversation = self.agents.open_proposal(
            title, text, {"name": "power", "arguments": session["proposal"]["arguments"]},
            lambda approved, user, _conversation: self.decided(session["id"], approved, user))
        session = self._update(session["id"], conversation=conversation.id)
        self.hub.audit({"tool": "recovery_proposal", "actor": "recovery", "ok": True,
                        "arguments": {"server": name, "session": session["id"], "action": "reset"}})
        self.agents.record_alert(f"ALERT: {name} looks hung (power on, {check} failing); a BMC power reset "
                                 "is waiting for approval on the Hub page", conversation.id)
        return session

    def _expire_proposals(self):
        now = self.clock()
        expired = []
        with self.lock:
            for session in self.state["sessions"]:
                if session["state"] == "awaiting_approval" and now - session["detected_at"] > self.approval_ttl:
                    session.update(state="expired", outcome="not_run",
                                   detail=f"Nobody decided within {self.approval_ttl} s; nothing was done.")
                    expired.append(session)
            if expired:
                self._save()
        for session in expired:
            if session.get("conversation"):
                self.agents.close_proposal(session["conversation"], "This proposal expired; nothing was done. "
                                           "Ask for a new check if the server is still hung.")

    def check_now(self, name):
        """An operator asks again: forget this outage's proposal, check now, and propose if the rule holds."""
        if name not in self.hub.targets:
            raise ValueError("server not found")
        if not self.hub.targets[name].get("os_check"):
            raise ValueError(f"{name} has no os_check in bmc-targets.ini")
        with self.lock:
            if any(s["server"] == name and s["state"] in ("awaiting_approval", "recovering")
                   for s in self.state["sessions"]):
                raise ValueError(f"a recovery for {name} is already waiting or running")
        entry = self.monitor.setdefault(name, {"failures": []})
        entry.update(episode=None, next_eval=0)
        self._close_outage(name)
        return self.poll_once([name])[name]

    # After the decision -------------------------------------------------------------------

    def decided(self, session_id, approved, user):
        with self.lock:
            session = self._session(session_id)
            if session is None or session["state"] != "awaiting_approval":
                return
        now = self.clock()
        approval = {"decision": "approved" if approved else "declined", "by": user, "at": now}
        if not approved:
            self._update(session_id, state="declined", outcome="declined", approval=approval,
                         detail=f"{user} declined; nothing was done.")
            self.agents.note(session["conversation"], f"{user} declined. Nothing was done to {session['server']}.")
            return
        name = session["server"]
        if now - session["detected_at"] > self.approval_ttl:
            self._update(session_id, state="expired", outcome="not_run", approval=approval,
                         detail="Approved after the proposal expired; nothing was done.")
            self.agents.note(session["conversation"], "This proposal had expired, so nothing was done. Ask for a "
                             "new check if the server is still hung.", kind="error")
            return
        values = self.agents.config.load()
        if target_config.ACCESS_LEVELS.index(values["ACCESS"]) < 1:
            self._update(session_id, state="not_run", outcome="not_run", approval=approval,
                         detail=f"The hosted agent's ACCESS is now {values['ACCESS']}; nothing was done.")
            self.agents.note(session["conversation"], f"ACCESS is now {values['ACCESS']}, so the reset was not "
                             "sent.", kind="error")
            return
        target = self.hub.targets.get(name)
        if (target is None or session.get("target_binding") != target_binding(target)
                or not target_config.allows(target, "control")):
            self._update(session_id, state="not_run", outcome="not_run", approval=approval,
                         detail="The target configuration changed since the proposal; nothing was done.")
            self.agents.note(session["conversation"], "The target configuration changed; nothing was done.",
                             kind="error")
            return
        # The situation may have changed while the proposal waited: look again before acting. A reset needs
        # fresh evidence from both sides (the OS check failing outright in the same outage, the BMC reporting
        # power on) and no sign in the audit log that someone acted on the server meanwhile.
        before = self._check(name)
        try:
            _, power = self._overview(name)
        except Exception as error:  # an unreadable BMC, whatever the cause
            power = None
            power_error = str(error)[:200]
        if before["ok"] is True:
            self._update(session_id, state="recovered_without_action", outcome="recovered_without_action",
                         approval=approval, recovered_at=self.clock(), rechecks=[before],
                         detail="The OS check passed again before the reset; nothing was done.")
            self.agents.note(session["conversation"], f"{session['os_check']} answers again, so I did not reset "
                             f"{name}.")
            return
        detail = None
        if before["ok"] is None:
            detail = (f"{session['os_check']} could not be checked before the reset ({before.get('detail')}), "
                      "so the hang is not confirmed; nothing was done.")
        elif self.monitor.get(name, {}).get("episode") != session_id:
            detail = (f"{session['os_check']} passed while the proposal waited, so this is not the outage it was "
                      "made for; nothing was done.")
        elif power != "on":
            detail = (f"The BMC did not answer before the reset ({power_error}); nothing was done."
                      if power is None else f"Power is now {power}; nothing was done.")
        elif len(self.checked()) > 1 and not any(
                self._check(other)["ok"] is True for other in self.checked() if other != name):
            detail = "No other configured OS checks passed before the reset; hub reachability is uncertain; nothing was done."
        else:
            try:  # last, right before acting: has anyone used power on it since the proposal?
                recent = self._recent_power_action(name, self.clock(), since=session["detected_at"])
            except HistoryUnavailable as error:
                recent = None
                detail = f"Whether anyone acted on {name} since the proposal is unknown ({error}); nothing was done."
            if recent:
                what = (recent.get("arguments") or {}).get("action") or "a power action"
                detail = (f"{recent.get('actor') or 'Someone'} ran {what} on {name} at {recent.get('time')}, "
                          f"since the proposal or within {self.grace} s; nothing was done.")
        if detail:
            self._update(session_id, state="not_run", outcome="not_run", approval=approval, detail=detail)
            self.agents.note(session["conversation"], detail, kind="error")
            return
        self._update(session_id, state="recovering", approval=approval)
        self.agents.note(session["conversation"], f"Approved by {user}. Resetting {name} through its BMC.")
        actor = f"recovery:hosted-agent (approved by {user})"
        started = self.clock()
        try:
            result, _ = self.hub.call("power", session["proposal"]["arguments"],
                                      caller={"name": actor, "access": values["ACCESS"]})
        except Exception as error:
            detail = str(error)[:300] or type(error).__name__
            self._update(session_id, state="action_failed", outcome="action_failed",
                         action={"tool": "power", "arguments": session["proposal"]["arguments"], "at": started,
                                 "ok": False, "error": detail},
                         detail=f"The reset failed: {detail}")
            self.agents.note(session["conversation"], f"The reset failed: {detail}", kind="error")
            self.agents.record_alert(f"ALERT: the approved reset of {name} failed: {detail}", session["conversation"])
            return
        action = {"tool": "power", "arguments": session["proposal"]["arguments"], "at": started, "ok": True,
                  "result": {key: result.get(key) for key in ("action", "power_before", "bmc_reply", "via")
                             if key in result}}
        self._update(session_id, action=action)
        self._recheck(session_id, name, started, session["recovery_timeout_s"])

    def _recheck(self, session_id, name, started, timeout):
        rechecks, recovered_at = [], None
        while self.clock() - started < timeout and not self._stop.is_set():
            self.sleep(self.interval)
            result = self._check(name)
            try:
                _, result["power"] = self._overview(name)
            except Exception as error:  # an unreadable BMC, whatever the cause
                result["power"] = None
                result["power_error"] = str(error)[:120]
            rechecks = (rechecks + [result])[-MAX_RECHECKS:]
            self._update(session_id, rechecks=rechecks)
            if result["ok"]:
                recovered_at = self.clock()
                break
        with self.lock:
            before = self._session(session_id)["evidence"].get("events_before")
        after = self._events(name)
        known = {(e.get("id"), e.get("date"), e.get("time")) for e in before or []}
        new_events = None if after is None else [e for e in after if (e.get("id"), e.get("date"), e.get("time"))
                                                 not in known]
        elapsed = int(self.clock() - started)
        session = self._session(session_id)
        if recovered_at is not None:
            detail = f"{session['os_check']} passed {int(recovered_at - started)} s after the reset."
            self._update(session_id, state="recovered", outcome="recovered", recovered_at=recovered_at,
                         events_after=new_events, detail=detail)
            self.agents.note(session["conversation"], f"Recovered: {detail}")
        else:
            last = rechecks[-1] if rechecks else {}
            detail = (f"{session['os_check']} still fails {elapsed} s after the reset (last: "
                      f"{last.get('detail') or 'no check ran'}; power {last.get('power') or 'unknown'}). "
                      "The server has not recovered; it needs a person.")
            self._update(session_id, state="not_recovered", outcome="not_recovered", events_after=new_events,
                         detail=detail)
            self.agents.note(session["conversation"], f"Not recovered: {detail}", kind="error")
            self.agents.record_alert(f"ALERT: {name} did not recover after the approved reset: {detail}",
                                     session["conversation"])
        if new_events:
            self.agents.note(session["conversation"], f"{len(new_events)} new BMC event(s) since the proposal, "
                             f"newest: {new_events[-1].get('sensor', '')} {new_events[-1].get('event', '')}".strip())

    # Evaluation ------------------------------------------------------------------------------

    def plan(self, name, expected_first_tests=None, fault_injected_at=None, actor="console"):
        """Record what the evaluation needs from people, for the next proposal on `name`: the reviewed
        acceptable first tests (write them before injecting the fault) and when the fault was injected
        ("now" or a UTC time). An injection time earlier than the latest proposal's detection, when
        that proposal has none, belongs to it instead and is marked as recorded late."""
        if name not in self.hub.targets:
            raise ValueError("server not found")
        if expected_first_tests is not None:
            if not isinstance(expected_first_tests, list) or not 1 <= len(expected_first_tests) <= 16 or any(
                    test not in triage.TESTS for test in expected_first_tests):
                raise ValueError(f"expected_first_tests must list test IDs from: {', '.join(sorted(triage.TESTS))}")
        if fault_injected_at is not None:
            fault_injected_at = self.clock() if fault_injected_at == "now" else parse_iso(fault_injected_at)
            if fault_injected_at > self.clock() + 60:
                raise ValueError("fault_injected_at is in the future")
        with self.lock:
            latest = next((s for s in reversed(self.state["sessions"]) if s["server"] == name), None)
            if (fault_injected_at is not None and expected_first_tests is None and latest is not None
                    and not (latest.get("plan") or {}).get("fault_injected_at")
                    and fault_injected_at <= latest["detected_at"]):
                latest["plan"] = dict(latest.get("plan") or {"expected_first_tests": None},
                                      fault_injected_at=fault_injected_at, injected_recorded_late=True,
                                      injected_recorded_by=actor)
                self._save()
                return {"session": latest["id"], "plan": latest["plan"]}
            plan = dict(self.state["plans"].get(name) or {"armed_at": self.clock(), "armed_by": actor,
                                                           "expected_first_tests": None, "fault_injected_at": None})
            if expected_first_tests is not None:
                plan["expected_first_tests"] = expected_first_tests
            if fault_injected_at is not None:
                plan["fault_injected_at"] = fault_injected_at
            self.state["plans"][name] = plan
            self._save()
            return {"session": None, "plan": plan}

    def evaluation(self):
        """The proposals as fault-run records for evaluation/score.py (see evaluation_report)."""
        with self.lock:
            sessions = json.loads(json.dumps(self.state["sessions"], default=str))
        return evaluation_report(sessions, self.path)

    # Background ---------------------------------------------------------------------------

    def poll_forever(self):
        while not self._stop.is_set():
            if self.checked():
                try:
                    self.poll_once()
                except Exception as error:  # never let the poller die
                    print(f"recovery: {error}", file=sys.stderr, flush=True)
                self._stop.wait(self.interval)
            else:
                self._stop.wait(60)

    def stop(self):
        self._stop.set()


def scenario_id(session):
    detected = time.strftime("%Y%m%d-%H%M%S", time.gmtime(session["detected_at"]))
    return f"hung-os-{slug(session['server'])}-{detected}"


def run_record(session, source):
    """One proposal as a fault-run record shaped like evaluation/example.json, with the intervals'
    times (detection, approval, action) and the outcome beside the fields score.py requires."""
    plan = session.get("plan") or {}
    approval = session.get("approval") or {}
    action = session.get("action") or {}
    evidence = [f"{source}#{session['id']}", f"audit: recovery_proposal session {session['id']}"]
    if session.get("conversation"):
        evidence.append(f"hub conversation {session['conversation']}")
    if action:
        evidence.append(f"audit: power reset of {session['server']} at {iso(action.get('at'))}"
                        f" ({'sent' if action.get('ok') else 'failed'})")
    if plan.get("injected_recorded_late"):
        evidence.append(f"fault_injected_at was recorded after the detection, by {plan.get('injected_recorded_by')}")
    return {
        "scenario_id": scenario_id(session), "session_id": session["id"],
        "mode": "hardware", "fault": session.get("fault", FAULT), "server": session["server"],
        "fault_injected_at": iso(plan.get("fault_injected_at")),
        "detected_at": iso(session["detected_at"]),
        "expected_first_tests": plan.get("expected_first_tests") or None,
        "agent_first_test": session.get("agent_first_test"),
        "proposed_action": "power reset",
        "approval": approval.get("decision"), "approved_by": approval.get("by"),
        "approved_at": iso(approval.get("at")) if approval.get("decision") == "approved" else None,
        "action": "power reset" if action.get("ok") else None, "action_at": iso(action.get("at")),
        "recovered_at": iso(session.get("recovered_at")), "outcome": session.get("outcome"),
        "recovery_criterion": session.get("recovery_criterion"),
        "evidence": evidence,
    }


def evaluation_report(sessions, source):
    """Complete records in `runs` (score.py scores them); the rest in `incomplete`, each with why: no
    injection time, no reviewed first tests, or no recovery (declined, expired, not recovered)."""
    runs, incomplete = [], []
    for session in sessions:
        if session.get("state") in ("awaiting_approval", "recovering"):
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
            incomplete.append({"scenario_id": record["scenario_id"], "session_id": record["session_id"],
                               "reasons": reasons, "record": record})
        else:
            runs.append(record)
    return {"runs": runs, "incomplete": incomplete,
            "note": "Records from the hub's hung-host recovery playbook. Review each before scoring: mode is "
                    "hardware because the hub ran it, which is wrong for a lab or fake BMC."}


def evaluation_from_file(path):
    """evaluation_report for a saved recovery.json, without a running hub."""
    state = json.loads(Path(path).read_text())
    if not isinstance(state, dict) or not isinstance(state.get("sessions"), list):
        raise ValueError(f"{path} is not a recovery state file")
    return evaluation_report(state["sessions"], path)
