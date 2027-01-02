"""Agent-driven fan tuning (SEMESTER-MVP D4): the hub suggests a thermal-policy change from the fan
controller's history, an admin approves it, the hub applies it and checks the result.

Where things live:

- The history and the rule-based suggestion are the BMC sidecar's (services/kvm-bmc: fans.py keeps a
  six-hour history per zone and sensor class, tuning.py turns it into a suggestion). The hub reads
  them from the sidecar's loopback API, GET /thermal-tuning, which the hosted agent reaches through
  the suggest_thermal_tuning tool and explains in chat. Reading changes nothing.
- A plan is a suggestion an operator, or the agent (propose_thermal_tuning), put up for approval. It
  goes to a person through the same approval as the hosted agent's own actions
  (AgentHost.open_proposal); the call is apply_thermal_plan, which needs access=full, so only an admin
  may approve, whether the change tightens or loosens cooling.
- After approval the hub posts the change to the sidecar's /thermal-policy with admin=true, the same
  route kvm-web proxies as /api/bmc/thermal-policy. The sidecar checks every target against the
  controller's bounds again; class limits, the 100 % overrides and the hand-back rules never change.
- After the settling window (SETTLE_S) the hub asks the sidecar whether every sensor stayed under its
  limit with nothing forced to full speed and no hand-back since the change. If not, and the change
  loosened cooling, the hub puts the previous policy back at once (that only tightens cooling again)
  and raises an alert. A rollback of a verified plan is a new plan, approved the same way.

Each plan records the server it was made for (the plan's `machine`): the sidecar's BMC address, the
hub's name for that address and the hardware the BMC reports (board, serial number, system GUID; the
sidecar's GET /identity). The proposal shows it, and the plan is applied, checked or rolled back only
while the sidecar still reports the same hardware: a plan made for one server is never sent to another
after the sidecar is pointed elsewhere. A tool call that names a server is refused unless the sidecar
watches that server; the fan controller runs only for the server in the sidecar's /etc/kvm/bmc.conf.

Nothing is proposed while tuning mode is off (the default); an admin turns it on in the console's BMC tab
(Tuning suggestion, Allow tuning proposals).
Every proposal, decision, apply, check and revert is in the hub's audit log, which kvm-mcp copies to
the console's audit log (console_audit.py). A plan nobody decides within APPROVAL_TTL_S expires, and
one still waiting when the hub restarts is dropped.
"""

import http.client
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
import urllib.error
import urllib.request

from ipmi import IpmiError

STATE_FILE = "thermal-tuning.json"
APPROVAL_TTL_S = 4 * 3600
SETTLE_S = 30 * 60
MAX_PLANS = 50
SIDECAR_URL = "http://127.0.0.1:8002"
ROLE_RANK = {"viewer": 0, "operator": 1, "admin": 2}
PLAN_RE = re.compile(r"t[0-9a-f]{8,24}")
FINAL = ("declined", "expired", "superseded", "withdrawn", "verified", "out_of_bounds", "reverted",
         "apply_failed")


class TuningError(Exception):
    def __init__(self, message, status=400, ambiguous=False):
        super().__init__(message)
        self.status = status
        self.ambiguous = ambiguous  # a request that may have reached the sidecar and taken effect


def copy(value):
    return json.loads(json.dumps(value, default=str))


def label(name):
    return name.upper() if name in ("cpu", "vrm", "pch") else name.capitalize()


MACHINE_KEYS = ("host", "board", "manufacturer", "serial", "guid")


def same_machine(made_for, now):
    """Whether two identities name the same hardware: they share a system GUID or a serial number, and
    every one of GUID, serial and board that both report agrees. Anything less is not the same."""
    if not isinstance(made_for, dict) or not isinstance(now, dict):
        return False

    def value(identity, key):
        found = identity.get(key)
        return found.strip().lower() if isinstance(found, str) and found.strip() else None

    shared = [key for key in ("guid", "serial", "board") if value(made_for, key) and value(now, key)]
    if not {"guid", "serial"} & set(shared):
        return False
    return all(value(made_for, key) == value(now, key) for key in shared)


def describe_machine(machine):
    """"x10 (Supermicro X10DRU-i+, GUID ..., BMC 10.0.0.10)", for proposals and errors."""
    if not machine:
        return "an unrecorded server"
    facts = [" ".join(part for part in (machine.get("manufacturer"), machine.get("board")) if part)]
    facts.append(f"GUID {machine['guid']}" if machine.get("guid") else f"serial {machine.get('serial')}")
    if machine.get("host"):
        facts.append(f"BMC {machine['host']}")
    name = machine.get("target") or "the sidecar's server"
    return f"{name} (" + ", ".join(fact for fact in facts if fact) + ")"


class Sidecar:
    """The kvm-bmc sidecar's loopback API (services/kvm-bmc/main.py)."""

    def __init__(self, url=None, timeout=15):
        self.url = (url or os.environ.get("KVM_BMC_SIDECAR_URL") or SIDECAR_URL).rstrip("/")
        self.timeout = timeout

    def request(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(self.url + path, data=data, method=method,
                                         headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read(1 << 20))
        except urllib.error.HTTPError as error:
            try:
                reply = json.loads(error.read(4096))
            except ValueError:
                reply = {}
            code = reply.get("error") if isinstance(reply, dict) else None
            detail = reply.get("detail") if isinstance(reply, dict) else None
            if code == "fans_unavailable":
                raise TuningError("fan control is not set up on this hub (ENABLED=1 in /etc/kvm/bmc.conf)", 503) \
                    from error
            raise TuningError(f"the BMC sidecar refused it ({code or error.code}" + (f": {detail}" if detail else "")
                              + ")", 409 if error.code in (400, 403, 409) else 502,
                              ambiguous=error.code in (500, 502, 504)) from error
        except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException) as error:
            # Only a refused connection is known never to have delivered the request.
            refused = isinstance(getattr(error, "reason", None), ConnectionRefusedError)
            raise TuningError("the BMC sidecar (kvm-bmc) is not answering", 503, ambiguous=not refused) from error


class ThermalTuner:
    def __init__(self, hub, agents, state_dir, sidecar=None, clock=time.time, approval_ttl=APPROVAL_TTL_S,
                 settle_s=SETTLE_S):
        self.hub = hub
        self.agents = agents
        self.sidecar = sidecar or Sidecar()
        self.clock = clock
        self.approval_ttl = approval_ttl
        self.settle_s = settle_s
        self.path = Path(state_dir) / STATE_FILE
        self.lock = threading.Lock()
        self.checking = threading.Lock()
        self._stop = threading.Event()
        self.state = self._load()
        hub.thermal = self  # the MCP tools (thermal.py's tool specs in server.py) reach the plans through this

    # State ----------------------------------------------------------------------------------

    def _load(self):
        empty = {"mode": {"enabled": False, "changed_by": None, "changed_at": None}, "plans": []}
        try:
            state = json.loads(self.path.read_text())
            if not isinstance(state, dict) or not isinstance(state.get("plans"), list):
                raise ValueError("not a thermal tuning state file")
        except FileNotFoundError:
            return empty
        except (OSError, ValueError) as error:
            print(f"kvm-hub: ignoring unreadable {self.path}: {error}", file=sys.stderr, flush=True)
            return empty
        state.setdefault("mode", empty["mode"])
        changed = False
        for plan in state["plans"]:
            if plan.get("state") == "awaiting_approval":
                plan.update(state="expired", detail="The hub restarted before anyone decided; nothing was done.")
                changed = True
            elif plan.get("state") == "approved":
                # apply() records "applying" before it posts to the sidecar, so a plan still in
                # "approved" across the restart never reached the BMC: expiring it costs nothing,
                # while leaving it would let a later apply resurrect a stale decision.
                plan.update(state="expired", detail="The hub restarted before the approved change was "
                                                    "applied; nothing was done.")
                changed = True
            elif plan.get("state") == "applying":
                # apply() records `apply` before it posts, so the change may be live: settle it unconfirmed
                # and let verify() read the policy. Older files have no record to check against.
                sent = plan.get("apply")
                if isinstance(sent, dict) and all(isinstance(sent.get(key), (int, float))
                                                  for key in ("at", "check_at")):
                    plan.update(state="settling", detail="Outcome unknown: the hub restarted while applying. It reads "
                                                         "the policy and checks the temperatures after the settling "
                                                         "window; look at the BMC tab.")
                else:
                    plan.update(state="apply_failed", detail="The hub restarted while applying; read the policy on "
                                                             "the BMC tab before trying again.")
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
        self.state["plans"] = self.state["plans"][-MAX_PLANS:]
        self._write(self.state)

    def _plan(self, plan_id):
        plan = next((p for p in self.state["plans"] if p["id"] == plan_id), None)
        if plan is None:
            raise TuningError("no such plan", 404)
        return plan

    def _update(self, plan_id, **fields):
        with self.lock:
            plan = self._plan(plan_id)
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
                # Approved plans live under the same timeout: state "approved" means the apply never
                # started ("applying" is written before the sidecar is touched), so expiry is safe.
                if plan["state"] not in ("awaiting_approval", "approved") or \
                        now - plan["created_at"] <= self.approval_ttl:
                    continue
                if plan["state"] == "awaiting_approval":
                    detail = f"Nobody decided within {self.approval_ttl // 60} min; nothing was done."
                else:
                    detail = "The approval was never applied before the plan expired; nothing was done."
                plan.update(state="expired", detail=detail)
                expired.append(plan)
            if expired:
                self._save()
        for plan in expired:
            if plan.get("conversation"):
                self.agents.close_proposal(plan["conversation"], "This fan tuning plan expired; nothing was done.")

    # Reading ----------------------------------------------------------------------------------

    def report(self, since=None):
        return self.sidecar.request("GET", "/thermal-tuning" + (f"?since={int(since)}" if since is not None else ""))

    def _names(self, host):
        """The hub's names for the server whose BMC is at `host` (kvm-mcp's targets)."""
        targets = getattr(self.hub, "targets", None) or {}
        names = sorted(name for name, target in targets.items()
                       if host and isinstance(target, dict) and target.get("host") == host)
        # /identity supplies a host, not a port or a Redfish base URL. Two
        # different routes on that host cannot be attributed to one board.
        if len({(targets[n].get("ipmi_port", 623), targets[n].get("redfish", "auto"),
                 targets[n].get("web", "auto")) for n in names}) > 1:
            return []
        return names

    def machine(self, server=None):
        """The server the sidecar's fan controller is on, as its BMC reports it now. With `server`, refuse
        unless that is the hub's name for it. Raises TuningError when the server cannot be told."""
        try:
            found = self.sidecar.request("GET", "/identity")
        except TuningError as error:
            raise TuningError(f"cannot tell which server the fan controller is on: {error}", error.status) from error
        found = found if isinstance(found, dict) else {}
        machine = {key: found[key][:128] if isinstance(found.get(key), str) and found[key].strip() else None
                   for key in MACHINE_KEYS}
        if not (machine["guid"] or machine["serial"]):
            raise TuningError("cannot tell which server the fan controller is on: its BMC reports neither a "
                              "system GUID nor a serial number", 409)
        names = self._names(machine["host"])
        machine["target"] = names[0] if names else None
        if server is not None and server not in names:
            known = getattr(self.hub, "targets", None) or {}
            if server not in known:
                raise TuningError(f"unknown server {server!r}", 404)
            raise TuningError(f"fan tuning runs only for the server in the hub's BMC sidecar, which is "
                              f"{describe_machine(machine)}, not {server}; nothing was done", 409)
        return machine

    def _same(self, plan, now, legacy=False, then="; ask for a new suggestion"):
        """Raise TuningError unless the sidecar still reports the server `plan` was made for. With `legacy`,
        a plan saved before plans recorded their server passes, so its check and rollback work as before."""
        if legacy and "machine" not in plan:
            return
        if not same_machine(plan.get("machine"), now):
            raise TuningError(f"plan {plan['id']} was made for {describe_machine(plan.get('machine'))}, but the "
                              f"fan controller is now on {describe_machine(now)}{then}", 409)

    def suggest(self, actor="console", server=None):
        """The sidecar's suggestion, the figures behind it and the server they are for. Changes nothing.
        A suggestion still reads when the server cannot be told, unless the caller named one."""
        machine, unknown = None, None
        try:
            machine = self.machine(server)
        except TuningError as error:
            if server is not None:
                raise
            unknown = str(error)
        report = self.report()
        with self.lock:
            enabled = self.state["mode"]["enabled"]
        return {"mode_enabled": enabled, "suggestion": report["proposal"], "policy": report["policy"],
                "history": report["history"], "fault": report.get("fault"), "engaged": report.get("engaged"),
                "machine": machine, "machine_error": unknown}

    # Plans ------------------------------------------------------------------------------------

    def propose(self, actor="console", note=None, server=None):
        """Store the current suggestion as a plan for the sidecar's server and put it up for an admin's
        approval. With `server`, refuse unless the sidecar watches that server."""
        self._expire()
        with self.lock:
            enabled = self.state["mode"]["enabled"]
        if not enabled:
            raise TuningError("fan tuning is off; an admin allows tuning proposals in the console's BMC tab "
                              "(Tuning suggestion)", 409)
        machine = self.machine(server)
        report = self.report()
        suggestion = report["proposal"]
        if suggestion["status"] != "change":
            raise TuningError("nothing to propose: " + " ".join(suggestion["reasons"] or ["no change suggested"]), 409)
        policy = report["policy"]
        plan = self._new_plan("tune", suggestion["changes"], policy, actor, note, machine,
                              reasons=suggestion["reasons"], warnings=suggestion["warnings"],
                              loosens=suggestion["loosens"], summary=suggestion["summary"])
        return self._propose(plan, actor)

    def validate(self, actor, workload, image, runs_per_arm=2, note=None, server=None):
        """Validate the current rule-based suggestion by measurement (EXP05): the suggestion becomes the
        change-set of a measurement experiment instead of going straight to application approval.

        The choreography, honestly: the plan is stored in preview and the experiment starts measuring
        the baseline at once. The plan's application approval surfaces only when the experiment reaches
        its change gate — never before, so the baseline always measures the pre-change policy. The person
        applies the change through the plan's own approval (the only way any thermal change happens),
        the experiment measures the batch arm, and when the person records the decision the validation
        ends: validated on keep, refuted on revert (the rollback is proposed, approval-gated like
        everything else), inconclusive on inconclusive. If the measurement never happens — the plan is
        declined, the experiment is abandoned — the validation ends incomplete with the reason, and the
        suggestion is never applied. Nothing here mutates anything itself."""
        self._expire()
        with self.lock:
            enabled = self.state["mode"]["enabled"]
            busy = [p["id"] for p in self.state["plans"]
                    if isinstance(p.get("validation"), dict) and p["validation"].get("state") == "measuring"]
        if not enabled:
            raise TuningError("fan tuning is off; an admin allows tuning proposals in the console's BMC tab "
                              "(Tuning suggestion)", 409)
        if busy:
            raise TuningError(f"plan {busy[0]} is already being validated by measurement; wait for it or "
                              "abandon its experiment first", 409)
        machine = self.machine(server)
        report = self.report()
        suggestion = report["proposal"]
        if suggestion["status"] != "change":
            raise TuningError("nothing to validate: " + " ".join(suggestion["reasons"] or ["no change suggested"]),
                              409)
        policy = report["policy"]
        note = (str(note).strip()[:500] or None) if note else None
        plan = self._new_plan("tune", suggestion["changes"], policy, actor, note, machine,
                              reasons=suggestion["reasons"], warnings=suggestion["warnings"],
                              loosens=suggestion["loosens"], summary=suggestion["summary"])
        plan["validation"] = {"experiment": None, "state": "measuring", "detail": None, "evidence": None}
        self._store(plan)
        experiments = getattr(self.hub, "experiments", None)
        if experiments is None:
            with self.lock:
                stored = self._plan(plan["id"])
                stored["state"] = "withdrawn"
                stored["detail"] = "Not validated: the hub has no experiment orchestrator."
                stored["validation"] = {"experiment": None, "state": "incomplete",
                                        "detail": "no experiment orchestrator; the measurement never began",
                                        "evidence": None}
                self._save()
            raise TuningError("the experiment loop is not part of this hub; validation is impossible", 503)
        description = (f"Fan tuning plan {plan['id']}: {self.describe(plan['changes'])}. When the experiment "
                       "reaches the change gate, the plan's own approval opens on the Hub page — applying it "
                       "is the only way the change happens — and approving the experiment's confirmation "
                       "then records that the change is in effect.")
        try:
            experiment = experiments.create(machine.get("target"), workload, image,
                                            change={"kind": "thermal-plan", "plan": plan["id"],
                                                    "description": description},
                                            runs_per_arm=runs_per_arm, note=note, actor=actor)
        except Exception as error:
            status = getattr(error, "status", 400)
            with self.lock:
                stored = self._plan(plan["id"])
                stored["state"] = "withdrawn"
                stored["detail"] = f"Not validated: the experiment could not be created ({str(error)[:200]})"
                stored["validation"] = {"experiment": None, "state": "incomplete",
                                        "detail": "the experiment could not be created; the measurement never began",
                                        "evidence": None}
                self._save()
            raise TuningError(f"the validation experiment could not be created: {error}", status) from error
        experiment_id = experiment["id"]
        plan = self._update(plan["id"], validation={"experiment": experiment_id, "state": "measuring",
                                                    "detail": None, "evidence": None})
        self._audit("thermal_validate", actor, plan=plan["id"], experiment=experiment_id,
                    changes=plan["changes"], workload=workload, image=image, runs_per_arm=runs_per_arm)
        self._note(plan, f"Validating by measurement: experiment {experiment_id} measures the baseline "
                         "first; the application approval opens when the change gate is reached.")
        return {"plan": plan, "experiment": experiment}

    def _new_plan(self, kind, changes, policy, actor, note, machine, reasons, warnings, loosens, summary=None,
                  rollback_of=None):
        # The full current override map, not only the keys this change touches: the revert
        # must restore the whole before-state, including pre-existing owner overrides.
        before = {"profile": policy["profile"],
                  "targets": dict(policy.get("targets") or {})}
        note = (str(note).strip()[:500] or None) if note else None
        return {"id": f"t{time.time_ns():x}"[:25], "kind": kind, "state": "preview", "created_at": self.clock(),
                "created_by": actor, "note": note, "machine": copy(machine), "changes": copy(changes),
                "before": before,
                "mode": policy["mode"], "loosens": bool(loosens), "reasons": list(reasons),
                "warnings": list(warnings), "summary": summary, "rollback_of": rollback_of, "conversation": None,
                "approval": None, "apply": None, "verification": None, "detail": None,
                "settle_s": self.settle_s}

    def _store(self, plan):
        with self.lock:
            self.state["plans"].append(plan)
            self._save()

    def _propose(self, plan, actor):
        self._store(plan)
        return self._open_approval(plan, actor)

    def _open_approval(self, plan, actor):
        """Put a stored plan up for an admin's approval, superseding whatever still waits. Split from
        _propose so a validation's plan can be stored long before its approval surfaces: the approval
        of a change under measurement opens only when the experiment's baseline is complete."""
        superseded = []
        with self.lock:
            for old in self.state["plans"]:
                if old["state"] == "awaiting_approval":
                    old.update(state="superseded", detail=f"Replaced by plan {plan['id']}.")
                    superseded.append(old)
            stored = self._plan(plan["id"])
            stored["state"] = "awaiting_approval"
            self._save()
        for old in superseded:
            if old.get("conversation"):
                self.agents.close_proposal(old["conversation"], f"Replaced by a newer fan tuning plan ({plan['id']}).")
        where = (plan.get("machine") or {}).get("target") or (plan.get("machine") or {}).get("board") or "server"
        title = (f"Fan tuning ({where}): " + self.describe(plan["changes"]) if plan["kind"] == "tune"
                 else f"Fan tuning ({where}): roll back plan {plan['rollback_of']}")
        conversation = self.agents.open_proposal(
            title, self.proposal_text(plan), {"name": "apply_thermal_plan", "arguments": {"plan": plan["id"]}},
            lambda approved, user, _conversation: self.decided(plan["id"], approved, user), kind="thermal")
        plan = self._update(plan["id"], conversation=conversation.id)
        self._audit("thermal_proposal", actor, plan=plan["id"], kind=plan["kind"], changes=plan["changes"],
                    before=plan["before"], loosens=plan["loosens"], machine=plan["machine"])
        return plan

    @staticmethod
    def describe(changes):
        parts = []
        if changes.get("profile"):
            parts.append(f"profile {changes['profile']}")
        for name, value in sorted((changes.get("targets") or {}).items()):
            parts.append(f"{label(name)} target " + (f"{value} °C" if value is not None else "back to default"))
        return ", ".join(parts) or "no change"

    def proposal_text(self, plan):
        lines = []
        before = plan["before"]
        if plan["changes"].get("profile"):
            lines.append(f"- Profile: {before['profile']} -> {plan['changes']['profile']}")
        for name, value in sorted((plan["changes"].get("targets") or {}).items()):
            old = before["targets"].get(name)
            lines.append(f"- {label(name)} target: {old if old is not None else 'built-in'} -> "
                         f"{value if value is not None else 'built-in'}" + (" °C" if value is not None else ""))
        why = "\n".join("- " + reason for reason in plan["reasons"])
        text = (f"Server: {describe_machine(plan.get('machine'))}\n\n"
                "Change the fan controller's thermal policy:\n" + "\n".join(lines))
        if why:
            text += "\n\nWhy:\n" + why
        if plan.get("note"):
            text += "\n\nThe agent adds: " + plan["note"]
        effect = ("This runs the fans slower (it loosens cooling)." if plan["loosens"] else
                  "This runs the fans harder (it tightens cooling).")
        if plan["mode"] != "auto":
            effect += (f" Fan control is in {plan['mode']} mode, so the change shows in the hub's advice and takes "
                       "effect on the fans only in auto mode.")
        minutes = max(1, plan["settle_s"] // 60)
        text += (f"\n\n{effect} Approving sends it to the sidecar's thermal policy. Class limits, full speed on a "
                 f"critical sensor and the hand-back to the BMC do not change. After {minutes} min the hub checks "
                 "that every sensor stayed under its limit" +
                 (" and, if one did not, puts the previous policy back by itself." if plan["loosens"] else "."))
        if plan["warnings"]:
            text += "\n\nNote:\n" + "\n".join("- " + warning for warning in plan["warnings"])
        return text

    def _close_decision(self, plan_id, approval, **fields):
        """The terminal writes of a decision, CAS-style under the lock (mirroring decided_boot in
        experiment_orchestrator.py): only a plan still waiting leaves awaiting_approval, so a late or
        doubled decision never resurrects one that was withdrawn, superseded or expired meanwhile."""
        with self.lock:
            plan = self._plan(plan_id)
            if plan["state"] != "awaiting_approval":
                return False
            plan.update(fields, approval=approval)
            self._save()
            return True

    def decided(self, plan_id, approved, user):
        with self.lock:
            plan = next((p for p in self.state["plans"] if p["id"] == plan_id), None)
            if plan is None or plan["state"] != "awaiting_approval":
                return
            plan = copy(plan)
        now = self.clock()
        approval = {"decision": "approved" if approved else "declined", "by": user, "at": now}
        if not approved:
            self._close_decision(plan_id, approval, state="declined", detail=f"{user} declined; nothing was done.")
            self._note(plan, f"{user} declined. The thermal policy was not changed.")
            return
        if now - plan["created_at"] > self.approval_ttl:
            self._close_decision(plan_id, approval, state="expired",
                                 detail="Approved after the plan expired; nothing was done.")
            self._note(plan, "This plan had expired, so nothing was done. Ask for a new suggestion.", kind="error")
            return
        # The approval write is compare-and-swap under the lock: between the check above and here the
        # plan may have been superseded or expired, and writing "approved" then would resurrect it.
        if not self._close_decision(plan_id, approval, state="approved"):
            return
        self._note(plan, f"Approved by {user}. Applying: {self.describe(plan['changes'])}.")
        try:
            self.hub.call("apply_thermal_plan", {"plan": plan_id},
                          caller={"name": f"thermal-tuning (approved by {user})", "access": "full"})
        except Exception as error:  # apply() records its own failures once it has started
            with self.lock:
                current = self._plan(plan_id)
                early = current["state"] == "approved"
                if early:
                    current.update(state="apply_failed", detail=f"Not applied: {str(error)[:300]}")
                    self._save()
            if early:
                self._note(plan, f"The thermal policy was not changed: {error}", kind="error")

    def apply(self, plan_id):
        """Send an approved plan to the sidecar's thermal policy. Refuses any plan a person has not
        approved on the Hub page; called through the apply_thermal_plan tool."""
        if not isinstance(plan_id, str) or not PLAN_RE.fullmatch(plan_id):
            raise IpmiError("no such fan tuning plan", "invalid")
        # An approved plan is not a standing permission: past the approval timeout it expires
        # instead of applying, exactly as one nobody decided does.
        self._expire()
        with self.lock:
            try:
                plan = self._plan(plan_id)
            except TuningError as error:
                raise IpmiError(str(error), "invalid") from error
            if plan["state"] != "approved" or (plan.get("approval") or {}).get("decision") != "approved":
                raise IpmiError(f"plan {plan_id} is {plan['state']}; only a plan an admin approved on the Hub page "
                                "can be applied", "denied")
            plan["state"] = "applying"
            self._save()
            plan = copy(plan)
        try:
            self._same(plan, self.machine())
            policy = self.sidecar.request("GET", "/thermal-policy")
            drifted = []
            if plan["changes"].get("profile") and policy["profile"] != plan["before"]["profile"]:
                drifted.append(f"profile is {policy['profile']}")
            live_targets = policy.get("targets") or {}
            for name, old in plan["before"]["targets"].items():
                if live_targets.get(name) != old:
                    drifted.append(f"{name} target")
            for name in live_targets:
                if name not in plan["before"]["targets"]:
                    drifted.append(f"{name} target added")
            if drifted:
                raise TuningError("the thermal policy changed since the plan was made (" + ", ".join(drifted) +
                                  "); ask for a new suggestion", 409)
        except TuningError as error:
            raise self._not_applied(plan_id, error) from error
        sent, lost = self.clock(), None
        # Saved before the POST, so that a hub restart from here on can still check and revert the change.
        self._update(plan_id, apply=dict(self._expected_policy(plan), at=sent, check_at=sent + plan["settle_s"],
                                         mode=plan["mode"], confirmed=False))
        try:
            result = self.sidecar.request("POST", "/thermal-policy", {**plan["changes"], "admin": True})
        except TuningError as error:
            if not error.ambiguous:
                raise self._not_applied(plan_id, error) from error
            lost, result = error, None
        if lost is not None:
            expected = self._expected_policy(plan)
            try:
                live = self.sidecar.request("GET", "/thermal-policy")
                if not self._drift(live, expected):
                    result = live
            except TuningError:
                pass
        confirmed = result is not None
        if not confirmed:
            result = dict(self._expected_policy(plan), mode=plan["mode"])
        now = self.clock()
        check = (f"{time.strftime('%H:%M', time.localtime(now + plan['settle_s']))}"
                 f" ({plan['settle_s'] // 60} min)")
        apply = {"at": sent, "check_at": now + plan["settle_s"], "profile": result.get("profile"),
                 "targets": result.get("targets"), "mode": result.get("mode")}
        if confirmed:
            detail = f"Applied. The hub checks the temperatures at {check}."
        else:
            apply["confirmed"] = False
            detail = (f"Outcome unknown: the change was sent but no reply came back ({lost}), and the policy "
                      f"does not show it yet or cannot be read. It may still take effect. The hub reads the "
                      f"policy again and checks the temperatures at {check}; look at the BMC tab.")
        plan = self._update(plan_id, state="settling", detail=detail, apply=apply)
        self._note(plan, detail, kind="assistant" if confirmed else "error")
        if not confirmed:
            self.agents.record_alert(f"Fan tuning plan {plan_id}: {detail}", plan.get("conversation"))
        return {"plan": plan_id, "state": "settling", "profile": result.get("profile"),
                "targets": result.get("targets"), "check_at": plan["apply"]["check_at"]}

    def _not_applied(self, plan_id, error):
        plan = self._update(plan_id, state="apply_failed", apply=None, detail=f"Not applied: {error}")
        self._note(plan, f"The thermal policy was not changed: {error}", kind="error")
        return IpmiError(str(error), "failed")

    @staticmethod
    def _expected_policy(plan):
        """The {profile, targets} the sidecar would report once the plan's change is in effect."""
        targets = dict(plan["before"]["targets"])
        for name, value in (plan["changes"].get("targets") or {}).items():
            if value is None:
                targets.pop(name, None)
            else:
                targets[name] = value
        return {"profile": plan["changes"].get("profile") or plan["before"]["profile"], "targets": targets}

    def verify(self, plan_id, actor):
        """Did the temperatures stay in bounds since the plan was applied? A loosening change that let a
        sensor reach its limit is reverted at once."""
        with self.checking:
            with self.lock:
                plan = copy(self._plan(plan_id))
            if plan["state"] not in ("settling", "unverified", "verified", "out_of_bounds"):
                raise TuningError(f"plan {plan_id} is {plan['state']}; nothing to check", 409)
            first = plan["state"] in ("settling", "unverified")  # a later re-check never reverts
            # A plan saved before plans recorded their server is checked as before. When the server cannot
            # be told right now (sidecar down, or an IPMI read that briefly lost the GUID and serial),
            # machine() raises and the poller tries again later; only a different server ends the check.
            now = self.machine() if "machine" in plan else None
            try:
                self._same(plan, now, legacy=True, then="")
            except TuningError as error:
                if not first:
                    raise  # a re-check: keep the earlier result
                # Another server's temperatures say nothing about this plan, and its policy is not reverted.
                detail = f"Not checked, and nothing reverted: {error}."
                plan = self._update(plan_id, state="unverified", detail=detail)
                self._audit("thermal_verify", actor, ok=False, plan=plan_id, state="unverified", problems=[str(error)])
                self.agents.record_alert(f"Fan tuning plan {plan_id}: {detail}", plan.get("conversation"))
                self._note(plan, detail, kind="error")
                return plan
            unconfirmed = plan["apply"].get("confirmed") is False
            if unconfirmed:
                # The reply to the apply was lost: find out what is live before judging it. An
                # unreadable policy raises, so the poller keeps the check and tries again.
                if not self._policy_drift(self._expected_policy(plan)):
                    unconfirmed = False
                    plan = self._update(plan_id, apply=dict(plan["apply"], confirmed=True))
                elif not self._policy_drift(plan["before"]):
                    if self.clock() < plan["apply"]["check_at"]:     # it can still land: do not close it early
                        raise TuningError(f"plan {plan_id}: the policy has not changed yet; the hub decides after "
                                          "the settling window", 409)
                    detail = "Not applied: the reply was lost and the policy never changed."
                    plan = self._update(plan_id, state="apply_failed", detail=detail)
                    self._audit("thermal_verify", actor, ok=False, plan=plan_id, state="apply_failed",
                                problems=[detail])
                    self._note(plan, detail, kind="error")
                    return plan
            report = self.report(since=plan["apply"]["at"])
            check = report["check"]
            result = {"at": self.clock(), "by": actor, "status": check["status"], "problems": check["problems"],
                      "samples": check["samples"], "summary": check["summary"]}
            if check["status"] == "in_bounds" and unconfirmed:
                state = "unverified"
                detail = ("The temperatures stayed in bounds, but the live policy is neither this plan's nor the one "
                          "before it; read it on the BMC tab.")
            elif check["status"] == "in_bounds":
                state = "verified"
                detail = (f"Every sensor stayed under its limit over {check['samples']} samples since the change, with "
                          "nothing forced to full speed.")
            elif check["status"] == "not_enough_data":
                state = "unverified"
                detail = (f"Only {check['samples']} samples since the change (telemetry missing?); press Verify again "
                          "later.")
            else:
                state = "out_of_bounds"
                detail = "Out of bounds since the change: " + "; ".join(check["problems"][:5]) + "."
            plan = self._update(plan_id, state=state, detail=detail, verification=result)
            self._audit("thermal_verify", actor, ok=state == "verified", plan=plan_id, state=state,
                        problems=check["problems"][:5])
            self._note(plan, f"Check ({actor}): {detail}", kind="assistant" if state != "out_of_bounds" else "error")
            if state == "unverified" and unconfirmed:
                self.agents.record_alert(f"Fan tuning plan {plan_id}: {detail}", plan.get("conversation"))
            if state == "out_of_bounds" and first and plan["loosens"]:
                plan = self._revert(plan)
            elif state == "out_of_bounds":
                self.agents.record_alert(f"Fan tuning plan {plan_id}: {detail}", plan.get("conversation"))
            return plan

    @staticmethod
    def _restoration_targets(before_targets, applied_targets):
        """The target map that exactly restores a before-state through the sidecar's merge semantics:
        overrides the apply introduced are named with a null value, clearing them back to default."""
        targets = dict(before_targets or {})
        for name in applied_targets or {}:
            if name not in targets:
                targets[name] = None
        return targets

    def _policy_drift(self, expected):
        """How the live policy differs from `expected` ({profile, targets}); [] when it matches."""
        try:
            policy = self.sidecar.request("GET", "/thermal-policy")
        except TuningError as error:
            raise TuningError(f"the current policy cannot be read ({error})") from error
        return self._drift(policy, expected)

    @staticmethod
    def _drift(policy, expected):
        drifted = []
        if expected.get("profile") and policy.get("profile") != expected["profile"]:
            drifted.append(f"profile is {policy.get('profile')}")
        live = policy.get("targets") or {}
        wanted_targets = expected.get("targets") or {}
        for name, wanted in wanted_targets.items():
            if live.get(name) != wanted:
                drifted.append(f"{name} target")
        # An owner edit can add a target the plan never touched: missing keys drift both ways.
        for name in live:
            if name not in wanted_targets:
                drifted.append(f"{name} target added")
        return drifted

    def _fail_revert(self, plan, why):
        detail = f"{plan['detail']} Putting the previous policy back failed ({why}): restore it on the BMC tab."
        self._audit("thermal_revert", "thermal-tuning", ok=False, plan=plan["id"], error=why)
        self.agents.record_alert(f"ALERT: fan tuning plan {plan['id']} went out of bounds and could not be "
                                 f"reverted: {why}", plan.get("conversation"))
        plan = self._update(plan["id"], detail=detail)
        self._note(plan, detail, kind="error")
        return plan

    def _revert(self, plan):
        """Put the policy from before a loosening plan back. It only tightens cooling again — but never
        over an intervening edit: if the live policy no longer is the one this plan applied, someone
        else owns it now and the failed revert stays visible instead of overwriting them."""
        # The sidecar merges posted targets, so restoring exactly means naming every override the
        # apply added that the before-policy did not have — a null value clears it back to default.
        targets = self._restoration_targets(plan["before"]["targets"], (plan.get("apply") or {}).get("targets"))
        body = {"targets": targets} if targets else {}
        if plan["changes"].get("profile"):
            body["profile"] = plan["before"]["profile"]
        applied = plan.get("apply") or {}
        if applied.get("targets") is not None or applied.get("profile"):
            expected = {"profile": applied.get("profile"), "targets": applied.get("targets") or {}}
            try:
                drifted = self._policy_drift(expected)
            except TuningError as error:
                return self._fail_revert(plan, str(error))
            if drifted:
                return self._fail_revert(plan, "the policy changed since this plan was applied (" +
                                         ", ".join(drifted) + "); not overwriting an intervening edit")
        try:
            self.sidecar.request("POST", "/thermal-policy", {**body, "admin": True})
        except TuningError as error:
            return self._fail_revert(plan, str(error))
        # Readback: a write the controller cannot confirm is a failed revert, not a restore.
        try:
            drifted = self._policy_drift({"profile": body.get("profile"), "targets": body.get("targets") or {}})
        except TuningError as error:
            return self._fail_revert(plan, f"readback after the revert failed: {error}")
        if drifted:
            return self._fail_revert(plan, "readback after the revert disagrees (" + ", ".join(drifted) + ")")
        detail = f"{plan['detail']} The previous policy is back ({self.describe(body)})."
        self._audit("thermal_revert", "thermal-tuning", plan=plan["id"], restored=body)
        self.agents.record_alert(f"Fan tuning plan {plan['id']} let a sensor reach its limit; the previous policy is "
                                 "back.", plan.get("conversation"), status="warn")
        plan = self._update(plan["id"], state="reverted", detail=detail)
        self._note(plan, detail)
        return plan

    def rollback(self, plan_id, actor):
        """Propose a new plan that puts the policy from before `plan_id` back."""
        self._expire()
        with self.lock:
            plan = copy(self._plan(plan_id))
        if plan["state"] not in ("settling", "verified", "unverified", "out_of_bounds") or plan["kind"] != "tune":
            raise TuningError(f"plan {plan_id} is {plan['state']}; there is nothing to roll back", 409)
        machine = self.machine()
        self._same(plan, machine, legacy=True)
        policy = self.sidecar.request("GET", "/thermal-policy")
        applied = plan.get("apply") or {}
        if applied.get("targets") is not None or applied.get("profile"):
            # The inversion below is only honest when the live policy still is what the original plan
            # applied: undoing then restores exactly the inverse. Once it drifted, absolute before-values
            # can loosen cooling in a class the plan never touched, so the same evidence rule as the
            # apply and the revert applies — a rollback never acts on a policy someone else changed.
            drifted = self._policy_drift({"profile": applied.get("profile"), "targets": applied.get("targets") or {}})
            if drifted:
                raise TuningError("the thermal policy changed since this plan was applied (" +
                                  ", ".join(drifted) + "); roll back by editing the policy on the BMC tab instead", 409)
        changes = {}
        if plan["changes"].get("profile"):
            changes["profile"] = plan["before"]["profile"]
        restoration = self._restoration_targets(plan["before"]["targets"], (plan.get("apply") or {}).get("targets"))
        if restoration:
            changes["targets"] = restoration
        # A suggestion either tightens or loosens cooling (tuning.py never mixes the two), so undoing it
        # does the opposite.
        rollback = self._new_plan("rollback", changes, policy, actor, None, machine,
                                  reasons=[f"Back to the policy from before plan {plan_id}."], warnings=[],
                                  loosens=not plan["loosens"], rollback_of=plan_id)
        return self._propose(rollback, actor)

    def cancel(self, plan_id, actor):
        with self.lock:
            plan = self._plan(plan_id)
            if plan["state"] != "awaiting_approval":
                raise TuningError(f"plan {plan_id} is {plan['state']}, not waiting for approval", 409)
            plan.update(state="withdrawn", detail=f"Withdrawn by {actor}; nothing was done.")
            self._save()
            plan = copy(plan)
        if plan.get("conversation"):
            self.agents.close_proposal(plan["conversation"], f"{actor} withdrew this fan tuning plan; nothing was done.")
        self._audit("thermal_withdraw", actor, plan=plan_id)
        return plan

    def set_mode(self, enabled, actor):
        if not isinstance(enabled, bool):
            raise TuningError("enabled must be true or false")
        with self.lock:
            self.state["mode"] = {"enabled": enabled, "changed_by": actor, "changed_at": self.clock()}
            self._save()
            mode = dict(self.state["mode"])
        self._audit("thermal_tuning_mode", actor, enabled=enabled)
        return mode

    def status(self):
        self._expire()
        with self.lock:
            return {"mode": dict(self.state["mode"]), "approval_ttl_s": self.approval_ttl, "settle_s": self.settle_s,
                    "plans": copy(self.state["plans"][-20:][::-1])}

    def get(self, plan_id):
        self._expire()
        with self.lock:
            return copy(self._plan(plan_id))

    # Measurement validation (EXP05) --------------------------------------------------------------

    # The states a plan passes through only once the change is actually on the machine. A decision
    # recorded while the plan never reached one means the measurement never included the change.
    APPLIED_STATES = ("applying", "settling", "unverified", "verified", "out_of_bounds", "reverted")

    def _end_validation(self, plan_id, state, detail, evidence=None):
        with self.lock:
            current = self._plan(plan_id)
            validation = dict(current.get("validation") or {})
            validation.update(state=state, detail=detail)
            if evidence is not None:
                validation["evidence"] = copy(evidence)
            current["validation"] = validation
            self._save()
            out = copy(current)
        self._audit("thermal_validation", "thermal-tuning", plan=plan_id, validation=state, detail=detail)
        self._note(out, f"Measurement validation {state}: {detail}",
                   kind="error" if state in ("refuted", "incomplete") else "assistant")
        return out

    def _reconcile_validation(self, plan, experiments):
        """One validation's step: open the application approval when the experiment reaches its change
        gate, and end the validation honestly when the experiment or the plan reaches an end. Reconciling
        never actuates anything — the rollback it proposes on a refuted measurement waits for its own
        approval like every other thermal change."""
        validation = plan["validation"]
        experiment_id = validation.get("experiment")
        try:
            experiment = experiments.get(experiment_id)
        except Exception as error:
            self._end_validation(plan["id"], "incomplete",
                                 f"the validation experiment {experiment_id} cannot be read ({str(error)[:150]}); "
                                 "nothing more happens by itself")
            return
        state = experiment.get("state")
        experiment_final = state in ("kept", "reverted", "inconclusive", "abandoned")
        if experiment_final:
            decision = ((experiment.get("decision") or {}).get("decision"))
            evidence = {"experiment": experiment_id, "decision": decision,
                        "verdict": (experiment.get("summary") or {}).get("result"),
                        "comparison": experiment.get("comparison")}
            if state == "abandoned" or decision is None:
                self._end_validation(plan["id"], "incomplete",
                                     f"the experiment was {state} before a decision; the measurement does not "
                                     "exist", evidence)
                return
            if plan["state"] not in self.APPLIED_STATES or (plan.get("apply") or {}).get("confirmed") is False:
                self._end_validation(plan["id"], "incomplete",
                                     f"the experiment ended {state} but the change was never applied, so the "
                                     "measurement does not include it", evidence)
                return
            if decision == "keep":
                self._end_validation(plan["id"], "validated",
                                     "the measured verdicts support the change and the person recorded keep",
                                     evidence)
                return
            if decision == "revert":
                ended = self._end_validation(plan["id"], "refuted",
                                             "the person recorded revert on the measured evidence; the change "
                                             "never stands", evidence)
                try:
                    self.rollback(plan["id"], "thermal-tuning")
                except TuningError as error:
                    self._note(ended, f"The rollback could not be proposed: {error}", kind="error")
                return
            self._end_validation(plan["id"], "inconclusive",
                                 "the measurement did not separate the change from the noise", evidence)
            return
        if plan["state"] in ("declined", "expired", "withdrawn", "superseded"):
            self._end_validation(plan["id"], "incomplete",
                                 f"the plan was {plan['state']} before the change was applied; the experiment "
                                 "cannot measure it — abandon the experiment or it waits at the change gate")
            return
        if state == "awaiting-change" and plan["state"] == "preview":
            with self.lock:
                current = self._plan(plan["id"])
                if current["state"] != "preview":
                    return
            self._open_approval(current, "thermal-tuning")
            self._note(current, f"The experiment's baseline is measured. Applying this plan is the change the "
                                f"batch arm measures — approve it here, then confirm at the experiment's gate.")

    def _reconcile_validations(self):
        experiments = getattr(self.hub, "experiments", None)
        if experiments is None:
            return
        with self.lock:
            watching = [copy(p) for p in self.state["plans"]
                        if isinstance(p.get("validation"), dict) and p["validation"].get("state") == "measuring"]
        for plan in watching:
            try:
                self._reconcile_validation(plan, experiments)
            except TuningError as error:
                print(f"thermal-tuning: validation of {plan['id']} waits: {error}", file=sys.stderr, flush=True)

    # Background: check plans whose settling window has passed ------------------------------------

    def poll_once(self):
        self._expire()
        self._reconcile_validations()
        now = self.clock()
        with self.lock:
            due = [p["id"] for p in self.state["plans"] if p["state"] == "settling" and now >= p["apply"]["check_at"]]
        for plan_id in due:
            try:
                self.verify(plan_id, "thermal-tuning")
            except TuningError as error:  # the sidecar is down: try again at the next poll
                print(f"kvm-hub: fan tuning check of {plan_id} waits: {error}", file=sys.stderr, flush=True)
        return due

    def poll_forever(self, interval=60):
        while not self._stop.is_set():
            try:
                self.poll_once()
            except Exception as error:  # never let the poller die
                print(f"thermal-tuning: {error}", file=sys.stderr, flush=True)
            self._stop.wait(interval)

    def stop(self):
        self._stop.set()

    # HTTP --------------------------------------------------------------------------------------

    def route(self, method, path, read_json, user, role):
        """Answer /hub/api/<path> for paths under thermal; returns (status, payload)."""
        rank = ROLE_RANK.get(role, -1)

        def need(wanted):
            if rank < ROLE_RANK[wanted]:
                raise TuningError(f"{wanted} role required", 403)

        try:
            if path == "thermal" and method == "GET":
                return 200, dict(self.status(), role=role)
            if path == "thermal/mode" and method == "PUT":
                need("admin")
                return 200, {"mode": self.set_mode(read_json().get("enabled"), user)}
            if path == "thermal/suggest" and method == "GET":
                return 200, self.suggest(user)
            if path == "thermal/plans" and method == "POST":
                need("operator")
                body = read_json()
                server = body.get("server")
                if server is not None and not isinstance(server, str):
                    raise TuningError("server must be a server name")
                return 201, {"plan": self.propose(user, body.get("note"), server)}
            if path == "thermal/validate" and method == "POST":
                need("operator")
                body = read_json()
                server = body.get("server")
                if server is not None and not isinstance(server, str):
                    raise TuningError("server must be a server name")
                runs = body.get("runs_per_arm", 2)
                if not isinstance(runs, int) or isinstance(runs, bool):
                    raise TuningError("runs_per_arm must be a count of runs")
                return 201, self.validate(user, body.get("workload"), body.get("image") or "",
                                          runs_per_arm=runs, note=body.get("note"), server=server)
            match = re.fullmatch(r"thermal/plans/(t[0-9a-f]{8,24})(?:/(verify|rollback|cancel))?", path)
            if match:
                plan_id, action = match.groups()
                if action is None and method == "GET":
                    return 200, {"plan": self.get(plan_id)}
                if action and method == "POST":
                    need("operator")
                    if action == "verify":
                        return 200, {"plan": self.verify(plan_id, user)}
                    if action == "rollback":
                        return 201, {"plan": self.rollback(plan_id, user)}
                    return 200, {"plan": self.cancel(plan_id, user)}
            return 404, {"error": "not found"}
        except TuningError as error:
            return error.status, {"error": str(error)}
        except IpmiError as error:
            return 503, {"error": str(error)}
