"""BIOS optimize mode (SEMESTER-MVP S7): compare a server's BIOS settings with a recommended
profile, and turn the difference into a reviewed change plan that a person approves.

Where the settings come from:

- A BMC with Redfish `Bios` attributes (X10 and later Supermicro, iDRAC, iLO, XClarity, ...):
  read live, with the BMC's attribute registry when it publishes one.
- A board without them (Supermicro X9: IPMI only): the latest *record*, a structured list of
  values a person read in BIOS setup, or the agent read from the screen during a guided walk
  (marked unreviewed until a person records them again).

What a plan does once an admin approves it on the Hub page (the same approval as the hub agent's
own actions, `AgentHost.open_proposal`; the call is `apply_bios_plan`, which needs access=full,
so only an admin may approve):

- Redfish: the changed attributes are written to the BIOS settings object
  (`@Redfish.Settings`, ApplyTime OnReset where offered) and the plan waits in `pending_reboot`.
  The hub never resets the server for it; a reset is a separate power action with its own
  approval. Verify reads the attributes back after the reset.
- Checklist (X9): nothing is sent. The approval lets a person follow the keystroke checklist in
  the BMC console, ticking steps on the BIOS page; Verify compares a record made afterwards,
  ideally after a full power cycle (the X9 flags its CMOS battery, and a setting saved on
  2026-12-15 did not survive a reboot).

Nothing is applied unattended: plans are made only while an admin has turned the mode on, every
proposal, decision, apply, step and verification is in the hub's audit log, and a plan that
waits longer than APPROVAL_TTL_S expires. A rollback is a new plan back to the previous values,
approved the same way.
"""

import hashlib
import json
import os
from pathlib import Path
import re
import sys
import threading
import time

import bios
from ipmi import IpmiError
import server as mcp  # services/kvm-mcp/server.py
import targets as target_config
from thermal_tuning import same_machine, TuningError

STATE_FILE = "bios.json"
APPROVAL_TTL_S = 4 * 3600
REGISTRY_TTL_S = 600
MAX_PLANS = 100
MAX_RECORDS = 20
RECORD_STALE_S = 30 * 86400
CALLER = {"name": "bios-optimize", "access": "read"}
ROLE_RANK = {"viewer": 0, "operator": 1, "admin": 2}
SERVER_RE = re.compile(r"[A-Za-z0-9_.-]{1,64}")
PLAN_RE = re.compile(r"b[0-9a-f]{8,24}")
BATTERY_RE = re.compile(r"vbat|battery|cmos", re.I)
# Plan states. awaiting_approval is the only one a decision can change.
FINAL = ("declined", "expired", "superseded", "withdrawn", "blocked", "verified")


class BiosError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def iso(seconds):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(seconds)) if seconds else None


def copy(value):
    return json.loads(json.dumps(value, default=str))


def json_digest(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    return hashlib.sha256(encoded).hexdigest()


def record_digest(record):
    """A stable fingerprint of the structured BIOS evidence a checklist review used."""
    if not isinstance(record, dict):
        return None
    material = {key: record.get(key) for key in
                ("id", "server", "source", "reviewed", "recorded_by", "recorded_at", "bios_version", "note",
                 "settings", "paths")}
    return json_digest(material)


def protected_difference(reviewed, reviewed_fingerprints, current, current_fingerprints):
    """Attribute names whose protected maps cannot be proven identical.

    Safe values compare directly. Redacted values compare through the optimizer-local keyed
    fingerprints; when either side lacks the fingerprint needed for that comparison, the attribute is
    treated as drifted rather than silently assumed unchanged.
    """
    reviewed = reviewed or {}
    current = current or {}
    reviewed_fingerprints = reviewed_fingerprints or {}
    current_fingerprints = current_fingerprints or {}
    drifted = set(reviewed) ^ set(current)
    for key in set(reviewed) & set(current):
        if reviewed.get(key) != current.get(key):
            drifted.add(key)
    for key in set(reviewed_fingerprints) | set(current_fingerprints):
        if reviewed_fingerprints.get(key) != current_fingerprints.get(key):
            drifted.add(key)
    for key in set(reviewed) & set(current):
        redacted = reviewed.get(key) == bios.REDACTED or current.get(key) == bios.REDACTED
        if redacted and (key not in reviewed_fingerprints or key not in current_fingerprints):
            drifted.add(key)
    return sorted(drifted)


def plan_batch(plan):
    """A stable fingerprint of the exact reviewed batch an approval belongs to."""
    material = {"server": plan.get("server"), "method": plan.get("method"), "changes": [
        {key: change.get(key) for key in ("id", "attribute", "from", "to", "raw_from", "raw_to", "check_only")}
        for change in plan.get("changes") or []]}
    material["cooling"] = plan.get("cooling")
    material["source"] = {key: (plan.get("source") or {}).get(key) for key in
                          ("kind", "record", "record_digest", "recorded_at", "recorded_by", "reviewed", "bios_version")}
    if plan.get("method") == "redfish":
        redfish = plan.get("redfish") or {}
        material["write"] = redfish.get("changes")
        material["settings_path"] = redfish.get("settings_path")
        material["settings_etag"] = redfish.get("settings_etag")
        material["apply_times"] = redfish.get("apply_times")
        material["bios_version"] = redfish.get("bios_version")
        material["pending"] = redfish.get("pending")
        material["pending_fingerprints"] = redfish.get("pending_fingerprints")
        material["snapshot"] = redfish.get("snapshot")
        material["snapshot_fingerprints"] = redfish.get("snapshot_fingerprints")
    else:
        material["steps"] = [{key: step.get(key) for key in ("n", "kind", "text", "how", "keys", "check", "setting")}
                             for step in plan.get("steps") or []]
    return json_digest(material)[:24]


class BiosOptimizer:
    def __init__(self, hub, agents, state_dir, clock=time.time, approval_ttl=APPROVAL_TTL_S):
        self.hub = hub
        self.agents = agents
        self.clock = clock
        self.approval_ttl = approval_ttl
        self.path = Path(state_dir) / STATE_FILE
        self.lock = threading.RLock()
        self.redaction_key = os.urandom(32)  # process-local; waiting approvals do not survive restarts
        self.registry_cache = {}  # server -> (time, registry name, entries)
        self.state = self._load()
        hub.bios = self  # the MCP tools (bios.py's tool specs in server.py) reach the plans through this

    # State ------------------------------------------------------------------------------

    def _load(self):
        empty = {"mode": {"enabled": False, "changed_by": None, "changed_at": None}, "records": {}, "plans": []}
        try:
            state = json.loads(self.path.read_text())
            if not isinstance(state, dict) or not isinstance(state.get("plans"), list):
                raise ValueError("not a BIOS optimizer state file")
        except FileNotFoundError:
            return empty
        except (OSError, ValueError) as error:
            print(f"kvm-hub: ignoring unreadable {self.path}: {error}", file=sys.stderr, flush=True)
            return empty
        state.setdefault("mode", empty["mode"])
        state.setdefault("records", {})
        changed = False
        for plan in state["plans"]:
            # Scrub sensitive-looking raw values left by releases before redacted snapshots. Review-state
            # maps also gain local fingerprints; if that makes an old batch no longer reproducible, the
            # batch correctly fails closed instead of treating unverifiable evidence as current.
            redfish_state = plan.get("redfish") or {}
            values = redfish_state.get("changes")
            if isinstance(values, dict):
                redacted = bios.redact_attributes(values)
                if redacted != values:
                    # Replacing a persisted write payload intentionally invalidates the old batch:
                    # apply() recomputes its fingerprint and fails closed rather than writing REDACTED.
                    redfish_state["changes"] = redacted
                    changed = True
            for item in plan.get("items") or []:
                if isinstance(item, dict):
                    before = copy(item)
                    bios.redact_plan_item(item)
                    changed = changed or item != before
            for change in plan.get("changes") or []:
                if isinstance(change, dict):
                    before = copy(change)
                    bios.redact_plan_change(change)
                    changed = changed or change != before
            for field in ("snapshot", "pending"):
                values = redfish_state.get(field)
                if isinstance(values, dict) and any(value != bios.REDACTED and bios.sensitive_attribute(key, value)
                                                    for key, value in values.items()):
                    redacted, fingerprints = self._protect_attributes(values)
                    redfish_state[field] = redacted
                    redfish_state[field + "_fingerprints"] = fingerprints
                    changed = True
            apply_evidence = plan.get("apply") or {}
            for field in ("snapshot", "sent", "pending", "pending_state"):
                values = apply_evidence.get(field)
                if isinstance(values, dict):
                    redacted = bios.redact_attributes(values)
                    if redacted != values:
                        apply_evidence[field] = redacted
                        changed = True
            # As with the agent's own approvals, nothing waiting survives a restart.
            if plan.get("state") == "awaiting_approval":
                plan.update(state="expired", detail="The hub restarted before anyone decided; nothing was done.")
                changed = True
            elif plan.get("state") == "applying":
                plan.update(state="apply_failed", detail="The hub restarted while writing the settings; read them "
                                                         "again (Verify) before trying anything else.")
                changed = True
        if changed:
            self._write(state)
        return state

    def _write(self, state):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as handle:
                json.dump(state, handle, separators=(",", ":"), default=str)
            os.replace(temporary, self.path)
        except OSError as error:
            print(f"kvm-hub: could not save {self.path}: {error}", file=sys.stderr, flush=True)

    def _save(self):
        """Write the state; the caller holds self.lock."""
        self.state["plans"] = self.state["plans"][-MAX_PLANS:]
        self._write(self.state)

    def _plan(self, plan_id):
        plan = next((p for p in self.state["plans"] if p["id"] == plan_id), None)
        if plan is None:
            raise BiosError("no such plan", 404)
        return plan

    def _update(self, plan_id, **fields):
        with self.lock:
            plan = self._plan(plan_id)
            plan.update(fields)
            self._save()
            return copy(plan)

    def _decision_transition(self, plan_id, expected_batch, **fields):
        """Atomically move an awaiting plan to its decision state, or return None when lost.

        The decision callback validates outside the lock because cooling and record checks can call
        other hub machinery. This compare-and-set is the synchronization point: a concurrent expire,
        withdrawal, supersede or first decision wins by changing the state, and the loser must not
        resurrect the plan or start a write.
        """
        with self.lock:
            plan = self._plan(plan_id)
            if plan.get("state") != "awaiting_approval" or plan.get("batch") != expected_batch:
                return None
            plan.update(fields)
            self._save()
            return copy(plan)

    def _audit(self, tool, actor, ok=True, **arguments):
        self.hub.audit({"tool": tool, "actor": actor, "ok": ok, "arguments": arguments})

    def _note(self, plan, text, kind="assistant"):
        if plan.get("conversation"):
            self.agents.note(plan["conversation"], text, kind=kind)

    def _expire(self):
        now = self.clock()
        expired = []
        with self.lock:
            for plan in self.state["plans"]:
                if plan["state"] == "awaiting_approval" and now - plan["created_at"] > self.approval_ttl:
                    plan.update(state="expired", detail=f"Nobody decided within {self.approval_ttl // 60} min; "
                                                        "nothing was done.")
                    expired.append(plan)
            if expired:
                self._save()
        for plan in expired:
            if plan.get("conversation"):
                self.agents.close_proposal(plan["conversation"], "This BIOS plan expired; nothing was done.")

    # Reading -------------------------------------------------------------------------------

    def _target(self, server):
        if not isinstance(server, str) or not SERVER_RE.fullmatch(server) or server not in self.hub.targets:
            raise BiosError("server not found", 404)
        return self.hub.targets[server]

    def _driver(self, server):
        try:
            return self.hub.driver(server)
        except (IpmiError, mcp.ToolError) as error:
            raise BiosError(f"the BMC of {server} is not available: {error}", 503) from error

    def _redfish_client(self, server, driver):
        target = self.hub.targets[server]
        client = getattr(driver, "redfish", None)
        return client if client is not None and target.get("redfish", "auto") != "off" else None

    def _registry(self, server, client, name):
        cached = self.registry_cache.get(server)
        if cached and cached[1] == name and self.clock() - cached[0] < REGISTRY_TTL_S:
            return cached[2]
        entries = bios.attribute_registry(client, name)
        self.registry_cache[server] = (self.clock(), name, entries)
        return entries

    def latest_record(self, server):
        with self.lock:
            records = self.state["records"].get(server) or []
            return copy(records[-1]) if records else None

    def _record_by_id(self, server, record_id):
        with self.lock:
            record = next((item for item in self.state["records"].get(server) or []
                           if item.get("id") == record_id), None)
            return copy(record) if record else None

    def _protect_attributes(self, attributes):
        """Redacted values plus local equality fingerprints for drift comparison."""
        return (bios.redact_attributes(attributes),
                bios.attribute_fingerprints(attributes, self.redaction_key))

    def _current(self, server, driver=None):
        """(source, {setting id: found}, redfish info or None, record or None)."""
        self._target(server)
        driver = driver or self._driver(server)
        client = self._redfish_client(server, driver)
        if client is not None:
            try:
                info = bios.read_redfish(client, registry=False)
            except IpmiError as error:
                if error.kind != "unsupported":
                    raise BiosError(f"reading the BIOS settings of {server} over Redfish failed: {error}",
                                    503) from error
            else:
                info["registry_entries"] = self._registry(server, client, info.get("attribute_registry"))
                return "redfish", bios.redfish_current(info), info, None
        record = self.latest_record(server)
        if record is None:
            return "none", {}, None, None
        found = {key: {"status": "recorded", "value": value} for key, value in record["settings"].items()}
        return "record", found, None, record

    def settings(self, server, driver=None, raw=False):
        """A server's BIOS settings as the catalog names them, and where they came from."""
        source, found, info, record = self._current(server, driver)
        def presented(key, value):
            item = {k: v for k, v in value.items() if k in
                    ("status", "value", "attribute", "raw", "pending", "pending_raw", "read_only",
                     "display", "candidates")}
            attribute = item.get("attribute") or key
            if any(bios.sensitive_attribute(attribute, item.get(field))
                   for field in ("value", "raw", "pending", "pending_raw")):
                for field in ("value", "raw", "pending", "pending_raw"):
                    if field in item:
                        item[field] = bios.REDACTED
            return item

        result = {"server": server, "source": source, "record": record,
                  "settings": {key: presented(key, value) for key, value in found.items()}}
        if info is not None:
            result.update({"bios_version": info.get("bios_version"),
                           "attribute_registry": info.get("attribute_registry"),
                           "registry": info.get("registry_entries") is not None,
                           "settings_path": info.get("settings_path"), "apply_times": info.get("apply_times"),
                           "pending": bios.redact_attributes(info.get("pending")),
                           "attribute_count": len(info["attributes"])})
            if raw:
                result["attributes"] = dict(list(bios.redact_attributes(info["attributes"]).items())[:400])
                result["redacted"] = any(value == bios.REDACTED for value in result["attributes"].values())
        elif source == "none":
            result["note"] = (f"{server} has no Redfish BIOS attributes and no recorded settings. Record them from "
                              "a walk through BIOS setup on the BIOS page (or let the agent record what it reads).")
        return result

    # Plans -------------------------------------------------------------------------------------

    def _overview(self, server):
        try:
            overview, _ = self.hub.call("server_overview", {"server": server, "events": 0}, caller=CALLER)
            return overview, None
        except Exception as error:  # a slow or absent BMC only costs the plan its warnings
            return None, str(error)[:200]

    def _cooling_policy(self, server):
        """(snapshot, warning) for the fan controller's current intent.

        The snapshot is the policy the person reviews with the BIOS batch. It deliberately excludes
        measurements, engagement and fault telemetry: a control mode, profile, target, limit, duty
        floor or protection change makes the review stale, while ordinary temperature movement does not."""
        tuner = getattr(self.hub, "thermal", None)
        if tuner is None:
            return {"available": False, "reason": "unconfigured"}, (
                "fan_policy", f"No fan controller is configured for {server}: cooling intent is unverified. "
                "Check cooling on this machine before approving a BIOS change.", "warning")
        try:
            before = copy(tuner.machine(server))
            report = copy(tuner.report())
            if not same_machine(before, copy(tuner.machine(server))):
                raise ValueError("controller changed")
            policy = report["policy"]
            mode, profile = policy["mode"], policy["profile"]
            if mode not in ("auto", "advise", "bmc") or not isinstance(profile, str) or not profile:
                raise ValueError("unknown policy")
            snapshot = {"available": True, "machine": before, "mode": mode, "profile": profile,
                        "control_enabled": policy.get("control_enabled"), "classes": policy.get("classes") or [],
                        "targets": policy.get("targets") or {}, "min_duty": policy.get("min_duty"),
                        "fan_min_duty": policy.get("fan_min_duty"), "zones": policy.get("zones") or [],
                        "safety": policy.get("safety") or {}}
            text = f"Fan policy for {server}: {mode}, {profile[:40]} profile."
            cpu = next((c for c in policy["classes"] if c["class"] == "cpu"), None)
            if cpu:
                text += f" CPU target {cpu['effective_target']:g} °C, limit {cpu['limit']:g} °C."
            if report.get("fault"):
                warning = ("fan_policy", text + " Fan controller fault. Check cooling before approval.", "high")
            elif mode == "auto" and (report.get("engaged") is not True or policy.get("control_enabled") is not True):
                warning = ("fan_policy", text + " Automatic control is not confirmed active. Check cooling before approval.")
            else:
                warning = ("fan_policy", text, "info")
            return snapshot, warning
        except (TuningError, KeyError, ValueError, TypeError, AttributeError, OSError):
            return {"available": False, "reason": "unverified"}, (
                "fan_policy", f"No verified fan policy for {server}: cooling intent is unverified. Check cooling "
                "on this machine before approving a BIOS change.", "warning")

    def _fan_policy(self, server, warn):
        """Check the identity around the read. The sidecar controls only one machine."""
        snapshot, warning = self._cooling_policy(server)
        if warning:
            warn(*warning)
        return snapshot

    @staticmethod
    def _same_cooling(reviewed, now):
        if not isinstance(reviewed, dict) or not isinstance(now, dict):
            return False
        if reviewed.get("available") is not True or now.get("available") is not True:
            return reviewed == now
        if not same_machine(reviewed.get("machine"), now.get("machine")):
            return False
        compare = lambda value: {key: item for key, item in value.items() if key != "machine"}
        return compare(reviewed) == compare(now)

    def _cooling_difference(self, plan):
        now, _ = self._cooling_policy(plan["server"])
        if not self._same_cooling(plan.get("cooling"), now):
            return ("the fan policy or its target changed since this batch was reviewed; make a new plan so an "
                    "admin reviews the current cooling intent")
        return None

    def _record_review_difference(self, plan, require_latest=False):
        """Validate the frozen source record behind a checklist plan.

        At approval `require_latest` also closes the plan when any newer record exists: that newer
        evidence may contradict what the admin reviewed, so it needs a fresh plan rather than a guess
        about which record was correct. After approval the approval's `after_record` boundary is the
        comparison point, because verification intentionally requires a newer post-change record.
        """
        if plan.get("method") != "checklist":
            return None
        source = plan.get("source") or {}
        if source.get("kind") != "record":
            return "the checklist has no reviewed BIOS record to validate; make a new plan"
        record_id = source.get("record")
        digest = source.get("record_digest")
        if not record_id or not digest:
            return "the reviewed BIOS record was not frozen with this plan; make a new plan"
        if require_latest:
            latest = self.latest_record(plan["server"])
            if latest is None:
                return "the reviewed BIOS record is no longer available; make a new plan"
            if latest.get("id") != record_id:
                return ("a newer BIOS record exists since this batch was reviewed; make a new plan so an admin "
                        "reviews that evidence")
        record = self._record_by_id(plan["server"], record_id)
        if record is None:
            return "the reviewed BIOS record is no longer available; make a new plan"
        if record_digest(record) != digest:
            return "the reviewed BIOS record no longer matches the approved evidence; make a new plan"
        return None

    def _approved_record_difference(self, plan, for_verification=False):
        difference = self._record_review_difference(plan)
        if difference:
            return difference
        source = plan.get("source") or {}
        approval = plan.get("approval") or {}
        boundary = approval.get("after_record")
        if boundary and boundary != source.get("record"):
            return "the approval is not bound to the reviewed BIOS record; make a new plan"
        if (approval.get("after_record_digest") is not None and
                approval.get("after_record_digest") != source.get("record_digest")):
            return "the approval's BIOS record evidence no longer matches the reviewed record; make a new plan"
        if not for_verification and plan.get("state") == "approved":
            latest = self.latest_record(plan["server"])
            if boundary:
                newer = latest is None or latest.get("id") != boundary
            else:
                # Approvals written before after_record existed have only their timestamp as a boundary.
                # A different latest record is unreviewed pre-verification evidence even when its clock
                # value is not newer; verification itself may use a post-approval timestamped record.
                approved_at = approval.get("at") or plan.get("created_at") or 0
                newer = (latest is None or latest.get("id") != source.get("record") or
                         (latest.get("recorded_at") or 0) > approved_at)
            if newer:
                return ("a newer BIOS record exists since this checklist was approved; make a new plan so an "
                        "admin reviews that evidence")
        return None

    def _review_difference(self, plan):
        if plan.get("batch") != plan_batch(plan):
            return "the reviewed batch no longer matches the plan; make a new plan"
        return (self._cooling_difference(plan) or
                self._record_review_difference(plan, require_latest=True))

    def _use_difference(self, plan, for_verification=False):
        if plan.get("batch") != plan_batch(plan):
            return "the reviewed batch no longer matches the plan; make a new plan"
        return (self._cooling_difference(plan) or
                self._approved_record_difference(plan, for_verification=for_verification))

    def _warnings(self, server, settings_list, items, source, info, record):
        warnings = []

        def warn(kind, text, severity="warning"):
            warnings.append({"kind": kind, "severity": severity, "text": text})

        cooling = self._fan_policy(server, warn)
        overview, error = self._overview(server)
        battery = False
        if overview is None:
            warn("bmc", f"The BMC's health could not be read ({error}); the battery and fan checks did not run.")
        else:
            power = str((overview.get("chassis") or {}).get("power", "unknown")).lower()
            problems = (overview.get("sensors") or {}).get("problems") or []
            flagged = [p for p in problems if BATTERY_RE.search(str(p.get("name", "")))]
            if flagged:
                battery = True
                warn("cmos_battery", f"The BMC flags {flagged[0]['name']} ({flagged[0].get('status')}): the CMOS "
                     "battery may be weak, so BIOS settings can be lost at the next power loss. Replace it first, and "
                     "check the settings after a full power cycle.", "high")
            if power == "off":
                warn("power", f"{server} is off: " + ("pending changes apply when it next starts."
                                                      if source == "redfish" else "power it on to enter setup."),
                     "info")
            fan_mode = overview.get("fan_mode")
            targets = {setting: target for setting, target, *_ in settings_list}
            if isinstance(fan_mode, str):
                if targets.get("power_profile") == "power_saving" and fan_mode == "full":
                    warn("fans", "The BMC runs the fans at full speed: they draw more than a low-power BIOS profile "
                         "saves. Check the controller and thermal limits before changing fan mode (docs/FANS.md).")
                turbo = next((i for i in items if i["id"] == "turbo" and i["status"] == "change"), None)
                if turbo and turbo["target"] == "enabled" and fan_mode in ("standard", "optimal"):
                    warn("thermal", f"Turbo raises peak heat while the BMC fan mode is {fan_mode}; watch the CPU "
                         "temperatures after the change.", "info")
        if info is not None:
            if info.get("pending"):
                names = ", ".join(sorted(info["pending"])[:6])
                warn("pending", f"The BMC already holds pending BIOS changes ({names}); they apply at the same "
                     "reset as this plan.")
            if info.get("registry_entries") is None:
                warn("registry", "The BMC publishes no attribute registry the hub could read: target values follow "
                     "the style of the current ones and the BMC may refuse them.", "info")
            if not info.get("settings_path"):
                warn("settings_object", "The BMC names no BIOS settings object, so it cannot take changes over "
                     "Redfish.", "high")
            elif not info.get("settings_etag"):
                warn("settings_etag", "The BMC's BIOS settings object exposes no ETag, so an approved write cannot "
                     "be anchored against the reviewed snapshot and will be refused.", "high")
        if record is not None:
            if not record.get("reviewed"):
                warn("unreviewed", "These settings were read from the screen by the agent and nobody has confirmed "
                     "them yet: check the values on the BIOS page before approving.", "high")
            if self.clock() - record["recorded_at"] > RECORD_STALE_S:
                warn("stale_record", f"The record is from {iso(record['recorded_at'])}; settings may have changed "
                     "since.")
        for item in items:
            if item.get("sensitive_write_refused"):
                warn("sensitive_setting", f"{item['label']} resolves to sensitive-looking BIOS data. This "
                     "optimizer only writes performance and boot settings, so it will not write that attribute.", "high")
            if item["importance"] == "required" and item["status"] in ("unsupported", "ambiguous", "read_only"):
                detail = {"unsupported": "was not found on this board",
                          "ambiguous": "matches several attributes (" + ", ".join(item.get("candidates", [])) + ")",
                          "read_only": "is read-only on this BMC"}[item["status"]]
                warn("setting", f"{item['label']} {detail}; check it by hand.")
        return warnings, battery, cooling

    def _build(self, server, settings_list, profile, kind, actor, driver=None):
        source, found, info, record = self._current(server, driver)
        items = bios.compare_targets(settings_list, found, source)
        notes = []
        redfish = None
        if source == "redfish":
            changes, notes = bios.redfish_changes(items, info)
            snapshot, snapshot_fingerprints = self._protect_attributes(info.get("attributes") or {})
            pending, pending_fingerprints = self._protect_attributes(info.get("pending") or {})
            redfish = {"settings_path": info.get("settings_path"), "settings_etag": info.get("settings_etag"),
                       "apply_times": info.get("apply_times"), "changes": changes,
                       "registry": info.get("registry_entries") is not None,
                       "bios_version": info.get("bios_version"), "pending": pending,
                       "pending_fingerprints": pending_fingerprints, "snapshot": snapshot,
                       "snapshot_fingerprints": snapshot_fingerprints}
        for item in items:
            bios.redact_plan_item(item)
        warnings, battery, cooling = self._warnings(server, settings_list, items, source, info, record)
        method = "redfish" if source == "redfish" else "checklist"
        steps = None
        if method == "checklist":
            steps = bios.checklist(items, server, battery_flagged=battery, record_paths=(record or {}).get("paths"))
        actionable = [i for i in items if i["status"] == "change" and (method == "checklist" or "raw_target" in i)]
        if method == "checklist" and source != "none":  # a check step only where some values are known
            actionable += [i for i in items if i["status"] == "unknown"]
        changes = [{"id": i["id"], "label": i["label"], "from": i.get("current"), "to": i["target"],
                    **({"attribute": i["attribute"], "raw_from": i.get("raw"), "raw_to": i["raw_target"]}
                       if "raw_target" in i else {}),
                    **({"check_only": True} if i["status"] == "unknown" else {})}
                   for i in sorted(actionable, key=lambda i: i["order"])]
        return {
            "id": None, "server": server, "profile": profile, "kind": kind, "method": method, "state": "preview",
            "created_at": self.clock(), "created_by": actor, "source": {
                "kind": source, "record": (record or {}).get("id"), "record_digest": record_digest(record),
                "recorded_at": (record or {}).get("recorded_at"),
                "recorded_by": (record or {}).get("recorded_by"), "reviewed": (record or {}).get("reviewed"),
                "bios_version": (record or {}).get("bios_version") or (info or {}).get("bios_version")},
            "items": items, "changes": changes, "notes": notes, "warnings": warnings, "redfish": redfish,
            "cooling": cooling, "steps": steps, "conversation": None, "approval": None, "apply": None,
            "verification": None,
            "rollback_of": None, "detail": None,
        }

    def preview(self, server, profile, actor="console", driver=None):
        self._expire()
        if profile not in bios.PROFILES:
            raise BiosError(f"unknown profile {profile!r}; known: {', '.join(bios.PROFILES)}")
        plan = self._build(server, bios.PROFILES[profile]["settings"], profile, "optimize", actor, driver)
        plan["mode_enabled"] = self.state["mode"]["enabled"]
        return plan

    def propose(self, server, profile, actor="console", driver=None):
        """Store a plan and put it up for approval on the Hub page."""
        self._expire()
        if not self.state["mode"]["enabled"]:
            raise BiosError("BIOS optimize mode is off; an admin turns it on on the BIOS page", 409)
        plan = self.preview(server, profile, actor, driver)
        plan.pop("mode_enabled", None)
        return self._propose(plan, actor)

    def _propose(self, plan, actor):
        server = plan["server"]
        if not plan["changes"]:
            reason = ("the settings already match" if plan["source"]["kind"] != "none" else
                      "no settings are known: record them first")
            raise BiosError(f"nothing to change on {server}: {reason}", 409)
        plan["id"] = f"b{time.time_ns():x}"[:25]
        plan["batch"] = plan_batch(plan)
        target = self.hub.targets[server]
        blocked = None
        if plan["method"] == "redfish" and not plan["redfish"]["settings_path"]:
            blocked = "the BMC names no BIOS settings object, so it cannot take changes over Redfish"
        elif plan["method"] == "redfish" and not target_config.allows(target, "full"):
            blocked = (f"{server} is configured with access={target['access']} in bmc-targets.ini; writing BIOS "
                       "settings needs access=full")
        superseded = []
        with self.lock:
            for old in self.state["plans"]:
                if old["server"] == server and old["state"] == "awaiting_approval":
                    old.update(state="superseded", detail=f"Replaced by plan {plan['id']}.")
                    superseded.append(old)
            plan["state"] = "blocked" if blocked else "awaiting_approval"
            if blocked:
                plan["detail"] = f"Not proposed: {blocked}."
            self.state["plans"].append(plan)
            self._save()
        for old in superseded:
            if old.get("conversation"):
                self.agents.close_proposal(old["conversation"], f"Replaced by a newer BIOS plan ({plan['id']}).")
        summary = {"server": server, "plan": plan["id"], "profile": plan["profile"], "kind": plan["kind"],
                   "method": plan["method"], "changes": [c["id"] for c in plan["changes"]]}
        if blocked:
            self._audit("bios_proposal", actor, ok=False, blocked=blocked, **summary)
            return copy(plan)
        title = (f"BIOS plan for {server}: " + (bios.PROFILES[plan["profile"]]["label"] if plan["profile"]
                                               else "roll back plan " + str(plan["rollback_of"])))
        conversation = self.agents.open_proposal(
            title, self.proposal_text(plan),
            {"name": "apply_bios_plan", "arguments": {"server": server, "plan": plan["id"]}},
            lambda approved, user, _conversation: self.decided(plan["id"], approved, user), kind="bios")
        plan = self._update(plan["id"], conversation=conversation.id)
        self.agents.note(conversation.id, f"Plan {plan['id']}; details and the checklist are on the BIOS page "
                                          f"(/bios.html?plan={plan['id']}).")
        self._audit("bios_proposal", actor, **summary)
        return plan

    @staticmethod
    def proposal_text(plan):
        lines = []
        for change in plan["changes"]:
            if change.get("check_only"):
                lines.append(f"- {change['label']}: not recorded; check it and set it to {change['to']}")
            else:
                raw = (f" ({change['attribute']}: {change['raw_from']!r} -> {change['raw_to']!r})"
                       if change.get("attribute") else "")
                lines.append(f"- {change['label']}: {change['from']} -> {change['to']}{raw}")
        if plan["method"] == "redfish":
            how = ("Approving writes these values to the BMC's pending BIOS settings. They take effect at the next "
                   "reset, which this plan does not do: reset the server separately, then press Verify on the BIOS "
                   "page.")
        else:
            how = ("This board's BIOS can only be changed on its setup screens. Approving lets a person (or a "
                   "supervised agent, one approved keystroke at a time) follow the checklist on the BIOS page in the "
                   "BMC console; the hub sends nothing itself.")
        text = f"{plan['server']}: {len(plan['changes'])} BIOS change(s).\n" + "\n".join(lines) + "\n\n" + how
        serious = [w["text"] for w in plan["warnings"] if w["severity"] in ("high", "warning")]
        if serious:
            text += "\n\nBefore approving:\n" + "\n".join("- " + text_ for text_ in serious)
        return text

    def decided(self, plan_id, approved, user):
        with self.lock:
            plan = next((p for p in self.state["plans"] if p["id"] == plan_id), None)
            if plan is None or plan["state"] != "awaiting_approval":
                return
            plan = copy(plan)
        now = self.clock()
        approval = {"decision": "approved" if approved else "declined", "by": user, "at": now,
                    "batch": plan.get("batch"), "cooling": copy(plan.get("cooling")),
                    "cooling_verified": (plan.get("cooling") or {}).get("available") is True,
                    "source": copy(plan.get("source"))}
        if not approved:
            decided_plan = self._decision_transition(
                plan_id, plan.get("batch"), state="declined", approval=approval,
                detail=f"{user} declined; nothing was done.")
            if decided_plan is None:
                return
            self._note(plan, f"{user} declined. Nothing was changed on {plan['server']}.")
            return
        if now - plan["created_at"] > self.approval_ttl:
            decided_plan = self._decision_transition(
                plan_id, plan.get("batch"), state="expired", approval=approval,
                detail="Approved after the plan expired; nothing was done.")
            if decided_plan is None:
                return
            self._note(plan, "This plan had expired, so nothing was done. Make a new one.", kind="error")
            return
        if plan["method"] == "checklist":
            review_difference = self._review_difference(plan)
            if review_difference:
                detail = "Not approved for use: " + review_difference + "."
                decided_plan = self._decision_transition(
                    plan_id, plan.get("batch"), state="apply_failed", approval=approval, stale=True, detail=detail)
                if decided_plan is None:
                    return
                self._note(plan, detail, kind="error")
                return
            # Verify wants a record made after this; which one was latest says so even if the clock steps.
            boundary = self.latest_record(plan["server"]) or {}
            approval["after_record"] = boundary.get("id")
            approval["after_record_digest"] = record_digest(boundary) if boundary else None
            decided_plan = self._decision_transition(
                plan_id, plan.get("batch"), state="approved", approval=approval,
                detail=f"Approved by {user}: follow the checklist on the BIOS page, then record the "
                       "settings again and press Verify.")
            if decided_plan is None:
                return
            self._note(plan, f"Approved by {user}. Follow the checklist on the BIOS page (/bios.html?plan={plan_id}); "
                             "the hub changes nothing itself.")
            return
        decided_plan = self._decision_transition(plan_id, plan.get("batch"), state="approved", approval=approval)
        if decided_plan is None:
            return
        self._note(plan, f"Approved by {user}. Writing {len(plan['changes'])} setting(s) to the BMC.")
        try:
            self.hub.call("apply_bios_plan", {"server": plan["server"], "plan": plan_id},
                          caller={"name": f"bios-optimize (approved by {user})", "access": "full"})
        except Exception as error:  # apply() records and reports its own failures once it has started
            with self.lock:
                current = self._plan(plan_id)
                early = current["state"] == "approved"
                if early:
                    current.update(state="apply_failed", detail=f"Not written: {str(error)[:300]}")
                    self._save()
            if early:
                self._note(plan, f"The BIOS settings were not written: {error}", kind="error")

    def apply(self, plan_id, server=None, driver=None):
        """Write an approved Redfish plan's changes to the BMC's pending BIOS settings. Refuses any plan
        a person has not approved on the Hub page; called through the apply_bios_plan tool."""
        if not isinstance(plan_id, str) or not PLAN_RE.fullmatch(plan_id):
            raise IpmiError("no such BIOS plan", "invalid")
        with self.lock:
            try:
                plan = self._plan(plan_id)
            except BiosError as error:
                raise IpmiError(str(error), "invalid") from error
            if server is not None and plan["server"] != server:
                raise IpmiError(f"plan {plan_id} is for {plan['server']}, not {server}", "invalid")
            if plan["method"] != "redfish":
                raise IpmiError("this plan is a checklist for a person to follow in BIOS setup; the hub cannot apply "
                                "it", "unsupported")
            if plan["state"] not in ("approved", "apply_failed") or (plan.get("approval") or {}).get(
                    "decision") != "approved":
                raise IpmiError(f"plan {plan_id} is {plan['state']}; only a plan a person approved on the Hub page "
                                "can be applied", "denied")
            if plan.get("stale"):
                raise IpmiError(f"plan {plan_id} is stale; make a new plan so an admin reviews the current state",
                                "denied")
            plan["state"] = "applying"
            self._save()
            plan = copy(plan)
        try:
            if driver is None:
                try:
                    driver = self._driver(plan["server"])
                except BiosError as error:
                    raise IpmiError(str(error), "unreachable") from error
            client = self._redfish_client(plan["server"], driver)
            if client is None:
                raise IpmiError("the BMC no longer answers over Redfish", "unsupported")
            if plan.get("batch") != plan_batch(plan) or (plan.get("approval") or {}).get("batch") != plan.get("batch"):
                raise IpmiError("the approved batch no longer matches the plan; make a new plan", "conflict")
            cooling_difference = self._cooling_difference(plan)
            if cooling_difference:
                raise IpmiError(cooling_difference, "conflict")
            info = bios.read_redfish(client, registry=False)
            if (info.get("settings_path") != plan["redfish"].get("settings_path") or
                    list(info.get("apply_times") or ()) != list(plan["redfish"].get("apply_times") or ()) or
                    info.get("bios_version") != plan["redfish"].get("bios_version")):
                raise IpmiError("the BMC's BIOS version, settings endpoint or supported apply times changed since "
                                "the plan was made; make a new plan", "conflict")
            reviewed_etag = plan["redfish"].get("settings_etag")
            current_etag = info.get("settings_etag")
            if not reviewed_etag or not current_etag:
                raise IpmiError("the BMC's BIOS settings resource did not expose comparable ETags both at review "
                                "and now; refusing an unanchored write, make a new plan", "conflict")
            if current_etag != reviewed_etag:
                raise IpmiError("the BMC's BIOS settings ETag changed since the plan was made; make a new plan "
                                "so an admin reviews the current pending state", "conflict")
            reviewed_snapshot = (plan["redfish"].get("snapshot") or
                                 {c["attribute"]: c["raw_from"] for c in plan["changes"]})
            current_snapshot, current_snapshot_fingerprints = self._protect_attributes(info["attributes"])
            drifted = protected_difference(reviewed_snapshot, plan["redfish"].get("snapshot_fingerprints"),
                                           current_snapshot, current_snapshot_fingerprints)
            if drifted:
                raise IpmiError("the settings changed since the plan was made (" + ", ".join(drifted) +
                                "); make a new plan", "conflict")
            reviewed_pending = plan["redfish"].get("pending") or {}
            current_pending, current_pending_fingerprints = self._protect_attributes(info.get("pending") or {})
            pending_drift = protected_difference(reviewed_pending, plan["redfish"].get("pending_fingerprints"),
                                                 current_pending, current_pending_fingerprints)
            if pending_drift:
                raise IpmiError("the BMC's pending BIOS writes changed since the plan was made (" +
                                ", ".join(pending_drift[:8]) + "); make a new plan", "conflict")
            result = bios.apply_redfish(client, info.get("settings_path") or plan["redfish"]["settings_path"],
                                        plan["redfish"]["changes"], info.get("apply_times") or (),
                                        if_match=reviewed_etag)
        except IpmiError as error:
            stale = error.kind == "conflict"
            detail = f"Not written: {error}"
            if stale and "make a new plan" not in detail:
                detail += "; make a new plan so an admin reviews the current state"
            fields = {"state": "apply_failed", "detail": detail}
            if stale:
                fields["stale"] = True
            plan = self._update(plan_id, **fields)
            self._note(plan, f"The BIOS settings were not written: {error}", kind="error")
            raise
        missing = [key for key, value in plan["redfish"]["changes"].items()
                   if result["pending"] is not None and result["pending"].get(key) != value]
        expected_pending = dict(reviewed_pending)
        expected_fingerprints = dict(plan["redfish"].get("pending_fingerprints") or {})
        for key, value in plan["redfish"]["changes"].items():
            if bios.sensitive_attribute(key, value):
                expected_pending[key] = bios.REDACTED
                expected_fingerprints.update(bios.attribute_fingerprints({key: value}, self.redaction_key))
            else:
                expected_pending[key] = value
                expected_fingerprints.pop(key, None)
        actual_pending = result.get("pending_all")
        # Some firmware's settings resource is a complete future BIOS resource rather than a delta.
        # Compare the same effective-pending projection read_redfish reviews before approval.
        actual_effective_raw = ({key: value for key, value in actual_pending.items()
                                 if info["attributes"].get(key) != value}
                                if isinstance(actual_pending, dict) else None)
        unconfirmed = None
        actual_effective = actual_effective_fingerprints = None
        if actual_effective_raw is None:
            unconfirmed = "the BMC did not expose its pending BIOS settings after the write"
        else:
            actual_effective, actual_effective_fingerprints = self._protect_attributes(actual_effective_raw)
            different = protected_difference(expected_pending, expected_fingerprints,
                                             actual_effective, actual_effective_fingerprints)
            if different:
                unconfirmed = ("the BMC's pending BIOS settings do not match the approved batch (" +
                               ", ".join(different[:8]) + ")")
        apply_evidence = {"at": self.clock(), "sent": bios.redact_attributes(result["sent"]),
                          "apply_time": result["apply_time"], "pending": bios.redact_attributes(result["pending"]),
                          "pending_state": actual_effective, "not_pending": missing,
                          "snapshot": current_snapshot, "cooling": copy(plan.get("cooling")),
                          "cooling_verified": (plan.get("cooling") or {}).get("available") is True,
                          "settings_etag": reviewed_etag}
        if unconfirmed:
            detail = ("The approved write is not confirmed: " + unconfirmed + ". Do not retry this batch; make a "
                      "new plan so an admin reviews the BMC's actual pending state.")
            plan = self._update(plan_id, state="apply_failed", stale=True, detail=detail, apply=apply_evidence)
            self._note(plan, detail, kind="error")
            raise IpmiError("the BMC did not confirm the approved pending BIOS values; make a new plan", "conflict")
        detail = ("Written to the BMC's pending BIOS settings; they take effect at the next reset. Reset the server "
                  "(a power action with its own approval), then press Verify.")
        plan = self._update(plan_id, state="pending_reboot", detail=detail, apply=apply_evidence)
        self._note(plan, detail)
        return {"server": plan["server"], "plan": plan_id, "state": plan["state"],
                "sent": bios.redact_attributes(result["sent"]), "pending": bios.redact_attributes(result["pending"])}

    def step(self, plan_id, number, done, note, actor):
        with self.lock:
            plan = self._plan(plan_id)
            if plan["method"] != "checklist" or plan["state"] not in ("approved", "mismatch"):
                raise BiosError("only an approved checklist's steps can be ticked", 409)
            difference = self._use_difference(plan)
            if difference:
                detail = "Checklist not used: " + difference + "."
                plan.update(state="apply_failed", stale=True, detail=detail)
                self._save()
                raise BiosError(detail, 409)
            step = next((s for s in plan["steps"] if s["n"] == number), None)
            if step is None:
                raise BiosError("no such step", 404)
            note = str(note or "").strip()[:300] or None
            step.update(done=bool(done), done_by=actor if done else None, done_at=self.clock() if done else None,
                        note=note)
            self._save()
            plan = copy(plan)
        self._audit("bios_step", actor, server=plan["server"], plan=plan_id, step=number, done=bool(done))
        return plan

    def verify(self, plan_id, actor, driver=None):
        with self.lock:
            plan = copy(self._plan(plan_id))
        allowed = ("pending_reboot", "verified", "mismatch", "apply_failed") if plan["method"] == "redfish" else \
            ("approved", "verified", "mismatch")
        if plan["state"] not in allowed:
            raise BiosError(f"plan {plan_id} is {plan['state']}; nothing to verify", 409)
        difference = self._use_difference(plan, for_verification=True)
        if difference:
            raise BiosError("verification is not accepted: " + difference, 409)

        def evidence_value(attribute, value):
            return bios.REDACTED if bios.sensitive_attribute(attribute, value) else value

        results = []
        if plan["method"] == "redfish":
            client = self._redfish_client(plan["server"], driver or self._driver(plan["server"]))
            if client is None:
                raise BiosError("the BMC does not answer over Redfish", 503)
            try:
                info = bios.read_redfish(client, registry=False)
            except IpmiError as error:
                raise BiosError(f"reading the BIOS settings failed: {error}", 503) from error
            for change in plan["changes"]:
                now = info["attributes"].get(change["attribute"])
                status = "applied" if now == change["raw_to"] else \
                    "pending" if info["pending"].get(change["attribute"]) == change["raw_to"] else "mismatch"
                results.append({"id": change["id"], "attribute": change["attribute"],
                                "expected": evidence_value(change["attribute"], change["raw_to"]),
                                "now": evidence_value(change["attribute"], now), "status": status})
            source = {"kind": "redfish", "bios_version": info.get("bios_version")}
        else:
            record = self.latest_record(plan["server"])
            approval = plan.get("approval") or {}
            if approval.get("after_record"):   # the record list is in the order they were made
                stale = record is None or record["id"] == approval["after_record"]
            else:   # approved before after_record was kept
                stale = record is None or record["recorded_at"] <= (approval.get("at") or plan["created_at"])
            if stale:
                raise BiosError("record the settings as they are now (after following the checklist and a full power "
                                "cycle) before verifying", 409)
            for change in plan["changes"]:
                now = record["settings"].get(change["id"])
                status = "applied" if now == change["to"] else "not_recorded" if now is None else "mismatch"
                results.append({"id": change["id"], "expected": evidence_value(change["id"], change["to"]),
                                "now": evidence_value(change["id"], now), "status": status})
            source = {"kind": "record", "record": record["id"], "record_digest": record_digest(record),
                      "reviewed": record.get("reviewed"), "recorded_at": record["recorded_at"]}
        statuses = {r["status"] for r in results}
        if statuses == {"applied"}:
            state, detail = "verified", "Every change is in effect."
            if source.get("reviewed") is False:
                state, detail = "mismatch", "The values match, but the record is the agent's and is not reviewed."
        elif plan["method"] == "redfish" and statuses <= {"applied", "pending"}:
            state, detail = "pending_reboot", "Still pending: reset the server so the BMC applies them, then verify."
        else:
            bad = [r["id"] for r in results if r["status"] not in ("applied",)]
            state, detail = "mismatch", "Not in effect: " + ", ".join(bad) + "."
            if plan["method"] == "checklist":
                detail += (" If they were saved, the CMOS battery may have lost them; if a value was never "
                           "recorded, record it.")
        cooling_now, _ = self._cooling_policy(plan["server"])
        plan = self._update(plan_id, state=state, detail=detail,
                            verification={"at": self.clock(), "by": actor, "results": results, "source": source,
                                          "reviewed_cooling": copy(plan.get("cooling")), "cooling": cooling_now,
                                          "cooling_verified": cooling_now.get("available") is True})
        self._audit("bios_verify", actor, ok=state == "verified", server=plan["server"], plan=plan_id, state=state)
        self._note(plan, f"Verify ({actor}): {detail}")
        return plan

    def rollback(self, plan_id, actor, driver=None, assume_applied=False):
        """Propose a new plan that sets the changed settings back to their earlier values.

        Ordinary rollback re-reads what can be read and leaves already-restored values out. A boot
        failure is different: the experiment's change gate is the person's confirmation that the batch
        went in, but the failed boot can leave the newest checklist record impossible to make. With
        `assume_applied`, a checklist rollback therefore reverses every recorded batch change instead
        of trusting the pre-change record as proof that there is nothing to do. It is still only a
        proposal; the person reviewing it owns the drift judgment and every machine-touching step."""
        self._expire()
        with self.lock:
            plan = copy(self._plan(plan_id))
        if plan["state"] not in ("pending_reboot", "verified", "mismatch", "apply_failed", "approved"):
            raise BiosError(f"plan {plan_id} is {plan['state']}; there is nothing to roll back", 409)
        settings_list = [(c["id"], c["from"], "required", f"Back to its value before plan {plan_id}.")
                         for c in plan["changes"] if c.get("from") and not c.get("check_only")]
        if not settings_list:
            raise BiosError("the plan recorded no earlier values to go back to", 409)
        rollback = self._build(plan["server"], settings_list, None, "rollback", actor, driver)
        required = {setting for setting, _target, _importance, _why in settings_list}
        covered = {change["id"] for change in rollback["changes"] if not change.get("check_only")}
        if assume_applied and plan["method"] == "checklist" and rollback["method"] == "checklist" \
                and covered != required:
            assumed = {c["id"]: {"status": "recorded", "value": c["to"]}
                       for c in plan["changes"] if c.get("from") and not c.get("check_only")}
            items = bios.compare_targets(settings_list, assumed, "record")
            changes = [{"id": i["id"], "label": i["label"], "from": i.get("current"), "to": i["target"]}
                       for i in sorted((item for item in items if item["status"] == "change"),
                                       key=lambda item: item["order"])]
            if changes:
                record = self.latest_record(plan["server"])
                battery = any(w.get("kind") == "cmos_battery" for w in rollback["warnings"])
                rollback["items"] = items
                rollback["changes"] = changes
                rollback["steps"] = bios.checklist(items, plan["server"], battery_flagged=battery,
                                                   record_paths=(record or {}).get("paths"))
                rollback["source"] = dict(rollback["source"], assumed_applied=True)
                rollback["notes"].append(
                    f"Boot-failure rollback: the batch of plan {plan_id} was confirmed in effect, but the "
                    "current settings could not be proven after the failed boot; every recorded change is "
                    "reversed rather than trusting the pre-change record.")
                rollback["warnings"].append(
                    {"kind": "assumed_current", "severity": "warning",
                     "text": "This rollback assumes the confirmed batch was applied. Review any BIOS changes "
                             "made outside the plan before approving; verification after the power cycle is "
                             "still required."})
        rollback["rollback_of"] = plan_id
        return self._propose(rollback, actor)

    def cancel(self, plan_id, actor):
        with self.lock:
            plan = self._plan(plan_id)
            if plan["state"] != "awaiting_approval":
                raise BiosError(f"plan {plan_id} is {plan['state']}, not waiting for approval", 409)
            plan.update(state="withdrawn", detail=f"Withdrawn by {actor}; nothing was done.")
            self._save()
            plan = copy(plan)
        if plan.get("conversation"):
            self.agents.close_proposal(plan["conversation"], f"{actor} withdrew this BIOS plan; nothing was done.")
        self._audit("bios_withdraw", actor, server=plan["server"], plan=plan_id)
        return plan

    # Records and mode --------------------------------------------------------------------------

    def record(self, server, settings, actor, source="manual", bios_version=None, note=None, paths=None):
        """Keep a structured record of a server's BIOS settings, read on its setup screens."""
        self._target(server)
        try:
            clean = bios.validate_record(settings)
        except ValueError as error:
            raise BiosError(str(error)) from error
        clean_paths = {}
        for key, value in (paths or {}).items():
            if key not in bios.SETTINGS or not isinstance(value, dict):
                raise BiosError(f"paths.{key} must name a catalog setting and be an object")
            path = value.get("path")
            if not isinstance(path, list) or not 1 <= len(path) <= 6 or not all(
                    isinstance(p, str) and 0 < len(p) <= 80 for p in path):
                raise BiosError(f"paths.{key}.path must list 1 to 6 menu names")
            item = value.get("item")
            if item is not None and (not isinstance(item, str) or not 0 < len(item) <= 80):
                raise BiosError(f"paths.{key}.item must be a menu item's name")
            clean_paths[key] = {"path": path, "item": item}
        entry = {"id": f"r{time.time_ns():x}"[:25], "server": server, "source": source,
                 "reviewed": source == "manual", "recorded_by": actor, "recorded_at": self.clock(),
                 "bios_version": (str(bios_version).strip()[:64] or None) if bios_version else None,
                 "note": (str(note).strip()[:500] or None) if note else None, "settings": clean,
                 "paths": clean_paths or None}
        with self.lock:
            records = self.state["records"].setdefault(server, [])
            records.append(entry)
            del records[:-MAX_RECORDS]
            self._save()
        self._audit("bios_record", actor, server=server, record=entry["id"], source=source,
                    settings=sorted(clean))
        return copy(entry)

    def set_mode(self, enabled, actor):
        if not isinstance(enabled, bool):
            raise BiosError("enabled must be true or false")
        with self.lock:
            self.state["mode"] = {"enabled": enabled, "changed_by": actor, "changed_at": self.clock()}
            self._save()
            mode = dict(self.state["mode"])
        self._audit("bios_optimize_mode", actor, enabled=enabled)
        return mode

    def status(self):
        self._expire()
        with self.lock:
            plans = copy(self.state["plans"][-30:][::-1])
            records = {name: copy(items[-1]) for name, items in self.state["records"].items() if items}
            mode = dict(self.state["mode"])
        servers = []
        for name, target in sorted(self.hub.targets.items()):
            detection = (getattr(self.hub, "detections", None) or {}).get(name) or {}
            redfish = target.get("redfish", "auto") != "off" and (
                target.get("driver") == "redfish" or bool(detection.get("redfish")))
            servers.append({"name": name, "driver": target.get("driver"), "redfish_detected": redfish,
                            "record": records.get(name)})
        return {"mode": mode, "approval_ttl_s": self.approval_ttl, **bios.catalog(), "servers": servers,
                "plans": plans}

    def get(self, plan_id):
        self._expire()
        with self.lock:
            return copy(self._plan(plan_id))

    # HTTP ------------------------------------------------------------------------------------------

    def route(self, method, path, read_json, user, role):
        """Answer /hub/api/<path> for paths under bios; returns (status, payload)."""
        rank = ROLE_RANK.get(role, -1)

        def need(wanted):
            if rank < ROLE_RANK[wanted]:
                raise BiosError(f"{wanted} role required", 403)

        try:
            if path == "bios" and method == "GET":
                return 200, self.status()
            if path == "bios/mode" and method == "PUT":
                need("admin")
                return 200, {"mode": self.set_mode(read_json().get("enabled"), user)}
            match = re.fullmatch(r"bios/servers/([^/]+)/(settings|record|preview)", path)
            if match:
                server, action = match.groups()
                if action == "settings" and method == "GET":
                    return 200, self.settings(server)
                if action == "record" and method == "POST":
                    need("operator")
                    body = read_json()
                    return 201, {"record": self.record(server, body.get("settings"), user, "manual",
                                                       body.get("bios_version"), body.get("note"), body.get("paths"))}
                if action == "preview" and method == "POST":
                    return 200, {"plan": self.preview(server, read_json().get("profile"), user)}
            if path == "bios/plans" and method == "GET":
                return 200, {"plans": self.status()["plans"]}
            if path == "bios/plans" and method == "POST":
                need("operator")
                body = read_json()
                return 201, {"plan": self.propose(body.get("server"), body.get("profile"), user)}
            match = re.fullmatch(r"bios/plans/(b[0-9a-f]{8,24})(?:/(step|verify|rollback|cancel))?", path)
            if match:
                plan_id, action = match.groups()
                if action is None and method == "GET":
                    return 200, {"plan": self.get(plan_id)}
                if method == "POST" and action:
                    need("operator")
                    body = read_json()
                    if action == "step":
                        number = body.get("step")
                        if not isinstance(number, int) or isinstance(number, bool):
                            raise BiosError("step must be a step number")
                        return 200, {"plan": self.step(plan_id, number, body.get("done", True), body.get("note"),
                                                       user)}
                    if action == "verify":
                        return 200, {"plan": self.verify(plan_id, user)}
                    if action == "rollback":
                        return 201, {"plan": self.rollback(plan_id, user)}
                    return 200, {"plan": self.cancel(plan_id, user)}
            return 404, {"error": "not found"}
        except BiosError as error:
            return error.status, {"error": str(error)}
        except IpmiError as error:
            return 503, {"error": str(error)}
