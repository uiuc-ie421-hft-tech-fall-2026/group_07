"""One read-only first-test run, with durable operator takeover state."""

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import threading
import time
import urllib.error
import urllib.request

from inventory_merge import link_state as inventory_link_state
import racks as rack_layout

TRIAGE_PATH = Path(__file__).resolve().parents[2] / "agent" / "triage.py"
spec = importlib.util.spec_from_file_location("kvm_triage", TRIAGE_PATH)
triage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(triage)

MEMTEST_PATH = Path(__file__).resolve().parents[1] / "kvm-mcp" / "memtest.py"
memtest_spec = importlib.util.spec_from_file_location("kvm_memtest_parser", MEMTEST_PATH)
memtest_parser = importlib.util.module_from_spec(memtest_spec)
memtest_spec.loader.exec_module(memtest_parser)

# Non-secret connection fields and access policy that identify a configured BMC endpoint.
# Credentials (password, password_file, vmedia_user, vmedia_password) are never included.
ENDPOINT_IDENTITY = (
    "host", "ipmi_port", "user", "driver", "access", "interface",
    "cipher_suite", "web", "web_cert_sha256", "redfish", "verify_tls",
    "inventory_id", "capture",
)
READ_ACCESS_LEVELS = ("read", "control", "full")
EVIDENCE_SCOPE = ["selected-bmc", "hub-console-unlinked"]


class PlaybookError(ValueError):
    def __init__(self, code, detail, status=409):
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.status = status


def target_allows_read(target):
    if not isinstance(target, dict):
        return False
    return target.get("access", "read") in READ_ACCESS_LEVELS


def endpoint_revision(target):
    identity = {key: target.get(key) for key in ENDPOINT_IDENTITY}
    if identity["access"] is None:
        identity["access"] = "read"
    if not identity["inventory_id"]:
        identity["inventory_id"] = None
    raw = json.dumps(identity, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def target_reference(server, target):
    return {
        "server": server,
        "inventory_id": target.get("inventory_id") or None,
        "endpoint_revision": endpoint_revision(target),
    }


class Playbook:
    @staticmethod
    def sensor_warning_states(data):
        if not isinstance(data, dict) or not isinstance(data.get("sensors"), list):
            raise ValueError("sensor endpoint returned an invalid list")
        return {(str(item.get("name")), str(item.get("status"))) for item in data["sensors"]
                if isinstance(item, dict) and str(item.get("status", "")).lower()
                not in ("ok", "unavailable")}

    def __init__(self, hub, auth_url, state_dir, agents=None):
        self.hub = hub
        self.agents = agents
        self.auth_url = auth_url
        self.path = Path(state_dir) / "playbook.json"
        self.lock = threading.Lock()
        try:
            self.session = json.loads(self.path.read_text())
        except (OSError, ValueError):
            self.session = None
        self._hand_over_interrupted()

    def _hand_over_interrupted(self):
        """A saved in-progress state has no request left to finish it after a restart, so give
        the session to an operator. Nothing is read from or sent to a server."""
        session = self.session
        if not isinstance(session, dict) or session.get("state") not in (
                "running", "verifying", "inspecting_image"):
            return
        interrupted = {"status": "inconclusive", "reason": "hub_restarted",
                       "detail": "The hub restarted before this finished; nothing was retried."}
        handed = dict(session, state="taken_over" if session.get("taken_over_by") else "needs_operator",
                      stop_reason="hub_restarted")
        if session["state"] == "verifying":
            handed["outcome"] = interrupted
        elif session["state"] == "inspecting_image":
            handed["image_inspection"] = interrupted
        else:
            # A follow-up keeps the earlier steps, so the first observation can still be rechecked.
            test = session.get("next_test") or session.get("test")
            result = dict(interrupted, status="failed")
            verification = {"status": "not_run", "detail": "The test produced no observation."}
            handed.update(test=test, result=result, verification=verification, next_test=None,
                          steps=[*session.get("steps", []),
                                 {"test": test, "result": result, "verification": verification}])
        self.session = handed
        try:
            self._save(handed)
        except OSError:
            pass  # a full or read-only disk must not keep the hub from starting

    def current(self):
        with self.lock:
            return self.session

    def _save(self, session):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(session, separators=(",", ":")))
        os.chmod(temporary, 0o600)
        os.replace(temporary, self.path)
        self.session = session

    def _resolve_target(self, server=None, expected_revision=None):
        targets = getattr(self.hub, "targets", {}) or {}
        if server is not None:
            if not isinstance(server, str) or not server.strip():
                raise PlaybookError("target_missing", "select a valid configured BMC target", 404)
            if server not in targets:
                raise PlaybookError("target_missing", f"unknown BMC target {server!r}", 404)
            cfg = targets[server]
            if not target_allows_read(cfg):
                raise PlaybookError("target_denied", f"target {server!r} does not allow read access", 403)
            ref = target_reference(server, cfg)
        else:
            eligible = [name for name, cfg in targets.items() if target_allows_read(cfg)]
            if len(eligible) != 1:
                detail = ("no eligible BMC target is configured; select a configured server"
                          if not eligible else
                          "multiple BMC targets are configured; select one server explicitly")
                raise PlaybookError("select_target", detail, 409)
            selected = eligible[0]
            ref = target_reference(selected, targets[selected])
        if expected_revision is not None:
            if (not isinstance(expected_revision, str) or not expected_revision
                    or expected_revision != ref["endpoint_revision"]):
                raise PlaybookError(
                    "preview_stale",
                    f"target {ref['server']!r} endpoint changed since preview; review it before starting",
                    409,
                )
        return ref

    def _target_matches(self, target):
        if not isinstance(target, dict):
            return False
        server = target.get("server")
        revision = target.get("endpoint_revision")
        if not isinstance(server, str) or not server or not isinstance(revision, str) or not revision:
            return False
        targets = getattr(self.hub, "targets", {}) or {}
        cfg = targets.get(server)
        if cfg is None or not target_allows_read(cfg):
            return False
        return (endpoint_revision(cfg) == revision
                and (cfg.get("inventory_id") or None) == (target.get("inventory_id") or None))

    def _assert_target_current(self, target):
        if not isinstance(target, dict) or not target.get("server") or not target.get("endpoint_revision"):
            raise PlaybookError(
                "target_changed",
                "the diagnostic session has no bound target identity; start a new session",
                409,
            )
        targets = getattr(self.hub, "targets", {}) or {}
        server = target["server"]
        cfg = targets.get(server)
        if cfg is None:
            raise PlaybookError(
                "target_changed",
                "the diagnostic target is no longer configured; review the session",
                409,
            )
        if not target_allows_read(cfg):
            raise PlaybookError(
                "target_changed",
                "the diagnostic target no longer allows read access; review the session",
                409,
            )
        if not self._target_matches(target):
            raise PlaybookError(
                "target_changed",
                "the diagnostic target endpoint changed; review the session",
                409,
            )

    @staticmethod
    def _session_target(session, server=None, expected_revision=None):
        target = session.get("target") if isinstance(session, dict) else None
        if not isinstance(target, dict) or not target.get("server") or not target.get("endpoint_revision"):
            raise PlaybookError(
                "target_changed",
                "the diagnostic session has no bound target identity; start a new session",
                409,
            )
        if server is not None and server != target["server"]:
            raise PlaybookError(
                "target_changed",
                f"diagnostic session is bound to {target['server']!r}, not {server!r}",
                409,
            )
        if expected_revision is not None and expected_revision != target["endpoint_revision"]:
            raise PlaybookError(
                "target_changed",
                f"diagnostic session endpoint revision does not match {target['server']!r}",
                409,
            )
        return target

    def _is_active_session(self, session_id, target):
        with self.lock:
            return (isinstance(self.session, dict)
                    and self.session.get("id") == session_id
                    and self.session.get("target") == target)

    def _selected_power(self, target, actor):
        overview, _ = self.hub.call("server_overview", {"server": target["server"], "events": 0},
                                    caller={"name": "playbook:" + actor, "access": "read"})
        chassis = overview.get("chassis") if isinstance(overview, dict) else None
        state = chassis.get("power") if isinstance(chassis, dict) else None
        if not isinstance(state, str) or not state.strip() or state.strip().lower() == "unknown":
            raise ValueError("selected BMC did not report chassis power")
        return {"state": state.strip().lower(), "source": "selected-bmc"}

    def _verify(self, test, result, cookie, actor, target):
        """Repeat a read after the first test; never infer that a fault was repaired."""
        if result["status"] != "observed":
            return {"status": "not_run", "detail": "The first test produced no observation."}
        if not self._target_matches(target):
            return {
                "status": "inconclusive",
                "reason": "target_changed",
                "detail": "The original BMC target changed; no verification read was sent to the replacement.",
            }
        try:
            if test["id"] == "check_power_state":
                repeated = self._selected_power(target, actor)
                first = result["data"]
                if not isinstance(first, dict):
                    raise ValueError("power endpoint returned an invalid object")
                stable = repeated.get("state") == first.get("state") and repeated.get("source") == first.get("source")
                return {"status": "confirmed" if stable else "changed", "data": repeated,
                        "server": target["server"], "endpoint_revision": target["endpoint_revision"],
                        "scope": "selected-bmc", "local_led_attributed_to_target": False,
                        "detail": "Power reading repeated." if stable else "Power reading changed between checks."}
            tool = "get_event_log" if test["id"] == "read_bmc_events" else "get_sensors"
            repeated, _ = self.hub.call(tool, {"server": target["server"]},
                                        caller={"name": "playbook:" + actor, "access": "read"})
            stable = (self.sensor_warning_states(repeated) ==
                      self.sensor_warning_states(result["data"])) if tool == "get_sensors" else repeated == result["data"]
            subject = "Sensor warning states" if tool == "get_sensors" else "BMC event log"
            return {"status": "confirmed" if stable else "changed", "data": repeated,
                    "server": target["server"], "endpoint_revision": target["endpoint_revision"],
                    "scope": "selected-bmc",
                    "detail": f"{subject} repeated." if stable else f"{subject} changed between checks."}
        except Exception as error:
            return {"status": "inconclusive", "detail": str(error)[:300]}

    def _observe(self, cookie, actor, target):
        # The signed-in session is forwarded only to the local kvm-web read API.
        request = urllib.request.Request(self.auth_url + "/api/agent/observation",
                                         headers={"Cookie": cookie})
        with urllib.request.urlopen(request, timeout=8) as response:
            local_observation = json.loads(response.read(1 << 20))
        if not isinstance(local_observation, dict):
            raise ValueError("observation endpoint returned an invalid object")
        # Hub-local power/LED observations remain unlinked unless a verified physical mapping exists.
        # Do not attribute an unlinked hub GPIO LED to the selected BMC target.
        observation = dict(local_observation)
        observation.pop("power", None)
        memory = observation.get("memory_finding")
        link = inventory_link_state(target.get("server"), getattr(self.hub, "targets", {}) or {})
        if (not link["linked"] or link["machine_id"] != target.get("inventory_id")
                or not isinstance(memory, dict) or memory.get("machine_id") != link["machine_id"]):
            observation.pop("memory_finding", None)
        self._assert_target_current(target)
        try:
            overview, _ = self.hub.call("server_overview", {"server": target["server"], "events": 0},
                                        caller={"name": "playbook:" + actor, "access": "read"})
            observation["bmc_health"] = {"reachable": True, "stale": False}
            observation["bmc_sensors"] = (overview.get("sensors") or {}).get("problems", [])
            chassis = overview.get("chassis") if isinstance(overview, dict) else None
            state = chassis.get("power") if isinstance(chassis, dict) else None
            if isinstance(state, str) and state:
                observation["power"] = {"state": state, "source": "selected-bmc"}
        except Exception:
            observation["bmc_health"] = {"reachable": False, "stale": True}
        return observation

    def _console_mapping(self):
        """Which machine the hub's own pins physically reach, from the rack layout: the server
        marked as the console's machine, the bare console entry, or None when the layout says
        nothing. Returns (machine, layout_version)."""
        known = [name for name, cfg in (getattr(self.hub, "targets", {}) or {}).items()
                 if target_allows_read(cfg)]
        store = rack_layout.RackStore(self.path.parent)
        view = store.view(known, False)
        return (view.get("console") or {}).get("machine"), view.get("version")

    def cmos_proposal(self, cookie, actor, server=None, endpoint_revision=None):
        """An inert, target-bound CMOS-clear proposal: evidence and context, never a token or
        an actuation path. Everything time-sensitive is re-read on every call, so reloading
        after a target, mapping or evidence change simply produces a different answer — there
        is nothing saved that could go stale or be replayed."""
        target = self._resolve_target(server=server, expected_revision=endpoint_revision)
        machine, layout_version = self._console_mapping()
        base = {"server": target["server"], "endpoint_revision": target["endpoint_revision"]}
        if machine is None or machine == rack_layout.CONSOLE_ID or machine != target["server"]:
            detail = ("the rack layout does not say which machine the console is assigned to"
                      if machine is None else
                      "the console entry is placed but not assigned to a machine"
                      if machine == rack_layout.CONSOLE_ID else
                      f"the console is assigned to {machine!r}, not {target['server']!r}")
            return {"status": "denied", "reason": "unmapped",
                    "detail": "CMOS clear refused as a proposal: " + detail + ".", **base}
        sampled_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        try:
            power = self._selected_power(target, actor)
        except Exception:
            return {"status": "denied", "reason": "power_unknown",
                    "detail": "CMOS clear refused as a proposal: the selected BMC did not report "
                              "chassis power, so the off state cannot be evidenced.",
                    **base}
        if power.get("state") != "off":
            return {"status": "denied", "reason": "power_not_off",
                    "detail": f"CMOS clear refused as a proposal: {target['server']!r} reports power "
                              f"{power.get('state')!r}, not off; clearing CMOS is neither safe nor useful "
                              "while the machine runs.",
                    "power_state": power.get("state"), "sampled_at": sampled_at, **base}
        return {
            "status": "proposal",
            "proposal": {
                "server": target["server"],
                "controller_machine": machine,
                "mapping_revision": target["endpoint_revision"],
                "layout_version": layout_version,
                "power_state": "off",
                "sampled_at": sampled_at,
                "wiring_evidence": "The rack layout assigns the console (its capture and input cabling) "
                                   "to this machine; whether the CMOS pin harness is wired there is a "
                                   "physical fact the operator verifies in the attended review.",
                "reason": "The target is being diagnosed through the supervised playbook and reports "
                          "power off; a CMOS clear may recover corrupt firmware settings.",
                "manual_recovery": "After a clear, expect the machine to lose firmware settings: boot "
                                   "order, clock and network configuration need manual restoration, and "
                                   "the first power-on may take longer.",
                "review": "The decision itself stays in the existing admin flow on the console page "
                          "for this machine; this proposal holds no consent material and actuates nothing.",
            },
            **base,
        }

    def preview(self, cookie, actor, server=None):
        target = self._resolve_target(server=server)
        observation = self._observe(cookie, actor, target)
        decision = triage.recommend(observation)
        return {
            **decision,
            "target": dict(target),
            "expected_test": decision["next_test"]["id"],
            "evidence_scope": list(EVIDENCE_SCOPE),
            "local_evidence_scope": "hub-console-unlinked",
            "local_led_attributed_to_target": False,
        }

    def _run_test(self, test, cookie, actor, target):
        if not self._target_matches(target):
            return {
                "status": "refused",
                "reason": "target_changed",
                "detail": "The original BMC target changed or is no longer configured; no other target was called.",
            }
        try:
            if test["method"] == "manual":
                return {"status": "needs_operator", "detail": "Run rescue-edac on the target rescue console."}
            if test["id"] == "check_power_state":
                return {
                    "status": "observed",
                    "server": target["server"],
                    "endpoint_revision": target["endpoint_revision"],
                    "scope": "selected-bmc",
                    "local_led_attributed_to_target": False,
                    "data": self._selected_power(target, actor),
                }
            tool = "get_event_log" if test["id"] == "read_bmc_events" else "get_sensors"
            data, _ = self.hub.call(tool, {"server": target["server"]},
                                    caller={"name": "playbook:" + actor, "access": "read"})
            return {
                "status": "observed",
                "server": target["server"],
                "endpoint_revision": target["endpoint_revision"],
                "scope": "selected-bmc",
                "data": data,
            }
        except Exception as error:
            return {"status": "failed", "detail": str(error)[:300]}

    @staticmethod
    def _followup(test, result, target, verification=None):
        if result["status"] != "observed" or not isinstance(target, dict) or not target.get("server"):
            return None
        if isinstance(verification, dict) and verification.get("reason") == "target_changed":
            return None
        next_id = {"read_bmc_sensors": "read_bmc_events",
                   "read_bmc_events": "read_bmc_sensors"}.get(test["id"])
        return {"id": next_id, **triage.TESTS[next_id]} if next_id else None

    def start(self, cookie, actor, expected_test=None, server=None, endpoint_revision=None):
        target = self._resolve_target(server=server, expected_revision=endpoint_revision)
        observation = self._observe(cookie, actor, target)
        decision = triage.recommend(observation)
        test = decision["next_test"]
        if expected_test is not None and expected_test != test["id"]:
            raise PlaybookError(
                "preview_stale",
                f"recommendation changed to {test['id']}; review it before running a test",
                409,
            )
        if not self._target_matches(target):
            raise PlaybookError(
                "preview_stale",
                f"target {target['server']!r} endpoint changed before start; review it again",
                409,
            )
        session = {
            "id": f"p{time.time_ns():x}",
            "started": time.time(),
            "actor": actor,
            "state": "running",
            "target": dict(target),
            "evidence_scope": list(EVIDENCE_SCOPE),
            "local_evidence_scope": "hub-console-unlinked",
            "local_led_attributed_to_target": False,
            "hypothesis": decision["hypotheses"][0],
            "test": test,
            "result": None,
        }
        with self.lock:
            if self.session and self.session["state"] == "running":
                raise ValueError("a diagnostic test is already running")
            self._save(session)
        result = self._run_test(test, cookie, actor, target)
        if not self._is_active_session(session["id"], target):
            return dict(session, result=result, state="superseded", stop_reason="session_superseded")
        verification = self._verify(test, result, cookie, actor, target)
        followup = self._followup(test, result, target, verification)
        with self.lock:
            # An operator may take over or start a session for another server while the read is in progress.
            if self.session and self.session["id"] == session["id"] and self.session.get("target") == target:
                finished = dict(self.session, result=result, verification=verification,
                                steps=[{"test": test, "result": result, "verification": verification}],
                                next_test=followup)
                if result.get("reason") == "target_changed" or verification.get("reason") == "target_changed":
                    finished["stop_reason"] = "target_changed"
                if finished["state"] != "taken_over":
                    finished["state"] = (
                        "needs_operator"
                        if result["status"] != "observed" or finished.get("stop_reason") == "target_changed"
                        else ("awaiting_next_test" if followup else "observed")
                    )
                self._save(finished)
                return self.session
            return dict(session, result=result, verification=verification,
                        state="superseded", stop_reason="session_superseded")

    def continue_test(self, session_id, expected_test, cookie, actor, server=None, endpoint_revision=None):
        with self.lock:
            if not self.session or self.session["id"] != session_id or self.session["state"] != "awaiting_next_test":
                raise ValueError("diagnostic session is not awaiting a follow-up test")
            test = self.session.get("next_test")
            if not test or test["id"] != expected_test:
                raise ValueError("follow-up test changed; review the session before running it")
            target = self._session_target(self.session, server=server, expected_revision=endpoint_revision)
            self._assert_target_current(target)
            self._save(dict(self.session, state="running"))
        if not self._target_matches(target):
            with self.lock:
                if self.session and self.session["id"] == session_id and self.session.get("state") == "running":
                    self._save(dict(self.session, state="awaiting_next_test"))
            self._assert_target_current(target)
        result = self._run_test(test, cookie, actor, target)
        if not self._is_active_session(session_id, target):
            return {"id": session_id, "target": dict(target), "test": test, "result": result,
                    "state": "superseded", "stop_reason": "session_superseded"}
        verification = self._verify(test, result, cookie, actor, target)
        with self.lock:
            if self.session and self.session["id"] == session_id and self.session.get("target") == target:
                finished = dict(self.session, test=test, result=result, verification=verification,
                                steps=[*self.session.get("steps", []),
                                       {"test": test, "result": result, "verification": verification}],
                                next_test=None)
                if result.get("reason") == "target_changed" or verification.get("reason") == "target_changed":
                    finished["stop_reason"] = "target_changed"
                if finished["state"] != "taken_over":
                    finished["state"] = (
                        "observed"
                        if result["status"] == "observed" and finished.get("stop_reason") != "target_changed"
                        else "needs_operator"
                    )
                self._save(finished)
                return self.session
            return {"id": session_id, "target": dict(target), "test": test, "result": result,
                    "verification": verification, "state": "superseded", "stop_reason": "session_superseded"}

    def verify_outcome(self, session_id, cookie, actor, server=None, endpoint_revision=None):
        """Re-read the first observation after operator work; never claim a repair."""
        with self.lock:
            session = self.session
            if not session or session["id"] != session_id or session["state"] not in (
                    "observed", "taken_over", "needs_operator"):
                raise ValueError("diagnostic session is not ready for an outcome check")
            first = (session.get("steps") or [{"test": session["test"], "result": session["result"]}])[0]
            if first["result"]["status"] != "observed":
                raise ValueError("the first test has no observation to compare")
            target = self._session_target(session, server=server, expected_revision=endpoint_revision)
            self._save(dict(session, state="verifying"))
        if not self._target_matches(target):
            result = {
                "status": "refused",
                "reason": "target_changed",
                "detail": "The original BMC target changed or is no longer configured; no other target was compared.",
            }
            outcome = {
                "status": "inconclusive",
                "reason": "target_changed",
                "detail": "The original BMC target changed or is no longer configured; no other target was compared.",
                "result": result,
            }
        else:
            result = self._run_test(first["test"], cookie, actor, target)
            if result["status"] != "observed":
                reason = result.get("reason")
                detail = (result.get("detail") if reason == "target_changed" else "The follow-up read failed.")
                outcome = {"status": "inconclusive", "detail": detail, "result": result}
                if reason:
                    outcome["reason"] = reason
            else:
                before, after = first["result"]["data"], result["data"]
                same = None
                subject = "first observation"
                if isinstance(before, dict) and isinstance(after, dict) and first["test"]["id"] == "check_power_state":
                    same = (before.get("state"), before.get("source")) == (
                        after.get("state"), after.get("source"))
                    subject = "power state"
                elif isinstance(before, dict) and isinstance(after, dict) and first["test"]["id"] == "read_bmc_sensors":
                    try:
                        same = self.sensor_warning_states(before) == self.sensor_warning_states(after)
                    except ValueError:
                        same = None
                    subject = "sensor warning states"
                elif isinstance(before, dict) and isinstance(after, dict):
                    same = before == after
                if same is None:
                    outcome = {"status": "inconclusive", "detail": "A reading was not an object.",
                               "result": result}
                else:
                    outcome = {"status": "unchanged" if same else "changed",
                               "detail": f"The {subject} {'are' if subject.endswith('states') else 'is'} unchanged." if same else
                               f"The {subject} changed; review both readings before concluding why.",
                               "result": result}
        outcome.update(checked_at=time.time(), checked_by=actor)
        with self.lock:
            if self.session and self.session["id"] == session_id and self.session.get("target") == target:
                state = "taken_over" if self.session.get("taken_over_by") else session["state"]
                self._save(dict(self.session, state=state, outcome=outcome))
                return self.session
            return dict(session, outcome=outcome, state="superseded", stop_reason="session_superseded")

    def inspect_image(self, session_id, cookie, actor, server=None, endpoint_revision=None):
        """Interpret only a fresh authenticated capture frame at the operator's request."""
        with self.lock:
            session = self.session
            if not session or session["id"] != session_id or session["state"] in (
                    "running", "verifying", "inspecting_image"):
                raise ValueError("diagnostic session is not ready for image inspection")
            target = self._session_target(session, server=server, expected_revision=endpoint_revision)
            self._assert_target_current(target)
            self._save(dict(session, state="inspecting_image"))
        try:
            request = urllib.request.Request(self.auth_url + "/api/agent/snapshot",
                                             headers={"Cookie": cookie})
            with urllib.request.urlopen(request, timeout=8) as response:
                mime = response.headers.get_content_type()
                image = response.read(2 * 1024 * 1024 + 1)
            if mime not in ("image/jpeg", "image/png") or not 0 < len(image) <= 2 * 1024 * 1024:
                raise ValueError("capture returned an invalid or oversized image")
            if not self._is_active_session(session_id, target) or not self._target_matches(target):
                record = {
                    "status": "inconclusive",
                    "reason": "target_changed",
                    "detail": "The original BMC target changed during image inspection; frame discarded.",
                }
            else:
                if self.agents is None:
                    raise ValueError("the hub agent is unavailable")
                interpreted = self.agents.interpret_image(
                    image, mime, "Describe only visible facts in this current console frame. "
                    "Identify readable text and uncertainty. Do not infer the cause of a fault or suggest "
                    "a power action from one image.")
                record = {"status": "observed", "scope": "hub-console-unlinked", **interpreted}
        except urllib.error.HTTPError as error:
            record = {"status": "unavailable" if error.code == 503 else "inconclusive",
                      "detail": "No fresh capture frame is available." if error.code == 503 else
                      "The capture read failed."}
        except (OSError, ValueError) as error:
            record = {"status": "inconclusive", "detail": str(error)[:300]}
        except Exception:
            record = {"status": "inconclusive", "detail": "Image interpretation failed."}
        record.update(checked_at=time.time(), checked_by=actor)
        with self.lock:
            if self.session and self.session["id"] == session_id and self.session.get("target") == target:
                state = "taken_over" if self.session.get("taken_over_by") else session["state"]
                self._save(dict(self.session, state=state, image_inspection=record))
                return self.session
            return dict(session, image_inspection=record, state="superseded", stop_reason="session_superseded")

    def takeover(self, session_id, actor):
        with self.lock:
            if not self.session or self.session["id"] != session_id:
                raise ValueError("diagnostic session not found")
            if self.session["state"] == "taken_over":
                return self.session
            session = dict(self.session, state="taken_over", taken_over_by=actor, taken_over_at=time.time())
            self._save(session)
            return session

    def record_action(self, session_id, note, actor):
        if not isinstance(note, str) or not 1 <= len(note.strip()) <= 512 or any(
                ord(character) < 32 and character not in "\n\t" for character in note):
            raise ValueError("manual work note must be 1 to 512 printable characters")
        with self.lock:
            if not self.session or self.session["id"] != session_id:
                raise ValueError("diagnostic session not found")
            if self.session["state"] != "taken_over":
                raise ValueError("take over the diagnostic session before recording manual work")
            actions = list(self.session.get("manual_actions", []))
            if len(actions) >= 20:
                raise ValueError("manual work record limit reached")
            actions.append({"note": note.strip(), "recorded_by": actor,
                            "recorded_at": time.time(), "status": "operator_reported"})
            session = dict(self.session, manual_actions=actions)
            session.pop("outcome", None)
            self._save(session)
            return session


MEMORY_TRANSCRIPT_LIMIT = 16384
MEMORY_ANSI_SEQUENCE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]")
MEMORY_DIAGNOSTIC_ENTRIES = {
    "memtest86plus": {
        "label": "memtest86+ (x86_64)",
        "boot_entry": "memtest86plus.ipxe",
        "boot_instruction": "Use the existing separately approved boot control to boot exactly "
                            "memtest86plus.ipxe on the bound target. This workflow does not mount "
                            "media, power, reset or boot the target.",
        "normal_instruction": "Use the existing separately approved boot control to return the target "
                              "to its normal local-disk boot, then confirm the expected operating system "
                              "before closing the incident.",
    },
}
MEMORY_REVIEW_DECISIONS = {
    "accept-draft": "The operator reviewed the analyzer output and may use it in Diagnose.",
    "needs-more-evidence": "The operator reviewed the analyzer output and requires more evidence.",
    "reject": "The operator rejected the analyzer output for this run.",
}


def _memory_actor(actor):
    if (not isinstance(actor, str) or not 1 <= len(actor) <= 128
            or any(ord(character) < 32 or ord(character) == 127 for character in actor)):
        raise PlaybookError("invalid_actor", "name the operator for this memory diagnostic run", 400)
    return actor


def _memory_reason(value, field, limit):
    if value is None:
        return None
    if (not isinstance(value, str) or not 1 <= len(value.strip()) <= limit
            or any(ord(character) < 32 and character not in "\n\t" for character in value)):
        raise PlaybookError("invalid_input", f"{field} must be 1 to {limit} printable characters", 400)
    return value.strip()


def _memory_resolve_target(hub, server=None, expected_revision=None):
    targets = getattr(hub, "targets", {}) or {}
    if server is not None:
        if not isinstance(server, str) or not server.strip():
            raise PlaybookError("target_missing", "select a valid configured BMC target", 404)
        if server not in targets:
            raise PlaybookError("target_missing", f"unknown BMC target {server!r}", 404)
        cfg = targets[server]
        if not target_allows_read(cfg):
            raise PlaybookError("target_denied", f"target {server!r} does not allow read access", 403)
        ref = target_reference(server, cfg)
    else:
        eligible = [name for name, cfg in targets.items() if target_allows_read(cfg)]
        if len(eligible) != 1:
            detail = ("no eligible BMC target is configured; select a configured server"
                      if not eligible else
                      "multiple BMC targets are configured; select one server explicitly")
            raise PlaybookError("select_target", detail, 409)
        ref = target_reference(eligible[0], targets[eligible[0]])
    if expected_revision is not None and expected_revision != ref["endpoint_revision"]:
        raise PlaybookError(
            "preview_stale",
            f"target {ref['server']!r} endpoint changed since proposal; review it before continuing",
            409,
        )
    link = inventory_link_state(ref["server"], targets)
    if link["status"] == "missing":
        raise PlaybookError(
            "inventory_link_missing",
            f"target {ref['server']!r} has no reviewed inventory binding; memory evidence cannot be attributed safely",
            409,
        )
    if link["status"] != "explicit":
        raise PlaybookError(
            "inventory_link_ambiguous",
            f"target {ref['server']!r} shares its inventory binding; memory evidence cannot be attributed safely",
            409,
        )
    ref["inventory_id"] = link["machine_id"]
    return ref


def _memory_target_matches(hub, target):
    if not isinstance(target, dict):
        return False
    server = target.get("server")
    revision = target.get("endpoint_revision")
    if not isinstance(server, str) or not server or not isinstance(revision, str) or not revision:
        return False
    targets = getattr(hub, "targets", {}) or {}
    cfg = targets.get(server)
    if cfg is None or not target_allows_read(cfg):
        return False
    link = inventory_link_state(server, targets)
    if not link["linked"] or link["machine_id"] != (cfg.get("inventory_id") or None):
        return False
    return (endpoint_revision(cfg) == revision
            and (cfg.get("inventory_id") or None) == (target.get("inventory_id") or None))


def _memory_assert_target_current(hub, target):
    if not isinstance(target, dict) or not target.get("server") or not target.get("endpoint_revision"):
        raise PlaybookError("target_changed", "the memory diagnostic run has no bound target identity", 409)
    if not _memory_target_matches(hub, target):
        raise PlaybookError(
            "target_changed",
            "the memory diagnostic target changed or no longer allows read access; review the run",
            409,
        )


class MemoryDiagnosticWorkflow:
    """Supervised memtest evidence run. It never boots, powers or executes commands on a target."""

    ACTIVE_STATES = ("proposed", "waiting_for_operator", "transcript_received")
    TERMINAL_STATES = ("reviewed", "canceled")

    def __init__(self, hub, state_dir, analyzer=None, component_map_reader=None):
        self.hub = hub
        self.analyzer = analyzer
        self.component_map_reader = component_map_reader
        self.path = Path(state_dir) / "memory-workflow.json"
        self.lock = threading.Lock()
        try:
            stored = json.loads(self.path.read_text())
        except (OSError, ValueError):
            stored = None
        if not isinstance(stored, dict) or not isinstance(stored.get("history"), list):
            stored = {"current": None, "history": []}
        if stored.get("current") is not None and not isinstance(stored.get("current"), dict):
            stored["current"] = None
        self.store = stored

    def current(self):
        with self.lock:
            return self.store.get("current")

    def history(self):
        with self.lock:
            return list(self.store.get("history", []))

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.store, separators=(",", ":")))
        os.chmod(temporary, 0o600)
        os.replace(temporary, self.path)

    @staticmethod
    def _transition(run, state, actor):
        run.setdefault("transitions", []).append({
            "from": run.get("state"), "to": state, "at": time.time(), "by": actor,
        })
        run["state"] = state

    def _require_current(self, run_id):
        current = self.store.get("current")
        if isinstance(current, dict) and current.get("id") == run_id:
            return current
        if any(isinstance(run, dict) and run.get("id") == run_id for run in self.store.get("history", [])):
            raise PlaybookError("run_state", "that memory diagnostic run is already closed", 409)
        raise PlaybookError("run_missing", "memory diagnostic run not found", 404)

    @staticmethod
    def _assert_run_binding(run, server=None, expected_revision=None):
        target = run.get("target") if isinstance(run, dict) else None
        if not isinstance(target, dict):
            raise PlaybookError("target_changed", "the memory diagnostic run has no bound target identity", 409)
        if server is not None and server != target.get("server"):
            raise PlaybookError(
                "target_changed",
                f"memory diagnostic run is bound to {target.get('server')!r}, not {server!r}",
                409,
            )
        if expected_revision is not None and expected_revision != target.get("endpoint_revision"):
            raise PlaybookError(
                "target_changed",
                f"memory diagnostic endpoint revision does not match {target.get('server')!r}",
                409,
            )
        return target

    def _assert_current_target(self, run, server=None, expected_revision=None):
        target = self._assert_run_binding(run, server=server, expected_revision=expected_revision)
        _memory_assert_target_current(self.hub, target)
        return target

    @staticmethod
    def _check_entry(run, entry_id):
        if entry_id not in MEMORY_DIAGNOSTIC_ENTRIES:
            raise PlaybookError(
                "diagnostic_entry_unknown",
                "select only the approved memtest86plus diagnostic entry; arbitrary boot or shell steps are refused",
                400,
            )
        if entry_id != run.get("entry_id"):
            raise PlaybookError(
                "diagnostic_entry_mismatch",
                "the selected diagnostic entry does not match this run's approved entry",
                409,
            )

    def propose(self, server, entry_id, actor, endpoint_revision=None):
        actor = _memory_actor(actor)
        if entry_id not in MEMORY_DIAGNOSTIC_ENTRIES:
            raise PlaybookError(
                "diagnostic_entry_unknown",
                "select only the approved memtest86plus diagnostic entry; arbitrary boot or shell steps are refused",
                400,
            )
        target = _memory_resolve_target(self.hub, server=server, expected_revision=endpoint_revision)
        entry = MEMORY_DIAGNOSTIC_ENTRIES[entry_id]
        with self.lock:
            current = self.store.get("current")
            if isinstance(current, dict) and current.get("state") in self.ACTIVE_STATES:
                raise PlaybookError("run_state", "a memory diagnostic run is already active", 409)
            if isinstance(current, dict) and current.get("state") in self.TERMINAL_STATES:
                self.store.setdefault("history", []).append(current)
                self.store["history"] = self.store["history"][-20:]
                self.store["current"] = None
            run = {
                "id": f"m{time.time_ns():x}",
                "state": "proposed",
                "entry_id": entry_id,
                "entry": {"label": entry["label"], "boot_entry": entry["boot_entry"]},
                "target": dict(target),
                "machine_id": target["inventory_id"],
                "proposed_by": actor,
                "proposed_at": time.time(),
                "boot": {"status": "not_attested", "approval": "separate-operator-boot"},
                "instructions": {
                    "boot": entry["boot_instruction"],
                    "return_to_normal": entry["normal_instruction"],
                    "boundary": "No arbitrary shell step, power action, media action or reboot is accepted here.",
                },
                "transitions": [{"from": None, "to": "proposed", "at": time.time(), "by": actor}],
                "events": [],
            }
            self.store["current"] = run
            self._save()
            return dict(run)

    def select_entry(self, run_id, entry_id, actor, server=None, endpoint_revision=None,
                     operator_approved=False):
        actor = _memory_actor(actor)
        with self.lock:
            run = self._require_current(run_id)
            if run.get("state") != "proposed":
                raise PlaybookError("run_state", "memory diagnostic run is not awaiting entry selection", 409)
            self._check_entry(run, entry_id)
            self._assert_current_target(run, server=server, expected_revision=endpoint_revision)
            if operator_approved is not True:
                raise PlaybookError(
                    "operator_approval_required",
                    "the operator must explicitly approve the fixed diagnostic entry before the boot pause",
                    409,
                )
            self._transition(run, "waiting_for_operator", actor)
            run["entry_decision"] = {
                "run_id": run_id,
                "decision": "approved_diagnostic_entry", "entry_id": entry_id,
                "decided_by": actor, "decided_at": time.time(),
            }
            self._save()
            return dict(run)

    def record_boot(self, run_id, entry_id, actor, server=None, endpoint_revision=None,
                    operator_attested=False):
        """Record the operator's statement that the separate boot approval happened; never perform it."""
        actor = _memory_actor(actor)
        with self.lock:
            run = self._require_current(run_id)
            if run.get("state") != "waiting_for_operator":
                raise PlaybookError("run_state", "memory diagnostic run is not waiting for the operator boot", 409)
            self._check_entry(run, entry_id)
            self._assert_current_target(run, server=server, expected_revision=endpoint_revision)
            if operator_attested is not True:
                raise PlaybookError(
                    "fake_boot_refused",
                    "boot evidence is refused unless the operator explicitly attests the separately approved boot",
                    409,
                )
            if run.get("boot", {}).get("status") == "operator_attested":
                raise PlaybookError("duplicate_boot", "boot evidence is already recorded for this run", 409)
            run["boot"] = {
                "run_id": run_id,
                "status": "operator_attested",
                "approval": "separate-operator-boot",
                "entry_id": entry_id,
                "attested_by": actor,
                "attested_at": time.time(),
            }
            run.setdefault("events", []).append({
                "event": "boot_attested", "at": time.time(), "by": actor,
                "detail": "Operator attested the separately approved diagnostic boot; no boot action was sent here.",
            })
            self._save()
            return dict(run)

    @staticmethod
    def _valid_transcript(transcript):
        printable = MEMORY_ANSI_SEQUENCE.sub("", transcript) if isinstance(transcript, str) else transcript
        if (not isinstance(transcript, str) or not 0 < len(transcript) <= MEMORY_TRANSCRIPT_LIMIT
                or not printable
                or any((ord(character) < 32 and character not in "\n\r\t") or ord(character) == 127
                       for character in printable)):
            raise PlaybookError(
                "invalid_transcript",
                f"supply 1 to {MEMORY_TRANSCRIPT_LIMIT} printable characters from one memtest run",
                400,
            )

    def _analyze(self, machine_id, transcript, actor):
        if self.analyzer is not None:
            return self.analyzer(machine_id, transcript)
        result, _ = self.hub.call(
            "analyze_memtest", {"machine_id": machine_id, "transcript": transcript},
            caller={"name": "memory-workflow:" + actor, "access": "read"},
        )
        return result

    def _map_match(self, analysis, machine_id):
        if not analysis.get("locator"):
            return {"status": "not_applicable", "draft": None}
        if self.component_map_reader is None:
            return {"status": "unavailable", "draft": None,
                    "detail": "No reviewed component-map reader is configured."}
        try:
            board = self.component_map_reader(machine_id)
        except (FileNotFoundError, KeyError):
            board = None
        except Exception as error:
            return {"status": "unreadable", "draft": None,
                    "detail": "Could not read the reviewed component map: " + str(error)[:160]}
        if not isinstance(board, dict) or not board:
            return {"status": "missing", "draft": None,
                    "detail": "No reviewed component map exists for this machine."}
        try:
            draft = memtest_parser.draft(analysis, board)
        except (AttributeError, TypeError, KeyError) as error:
            return {"status": "unreadable", "draft": None,
                    "detail": "The reviewed component map is malformed: " + str(error)[:160]}
        if not draft:
            return {"status": "no_exact_match", "draft": None,
                    "detail": "The transcript locator has no exact unique reviewed-map match."}
        return {"status": "matched", "draft": draft,
                "machine_id": machine_id, "slot_label": draft["slot_label"], "locator": draft["locator"]}

    def submit_transcript(self, run_id, transcript, transcript_run_id, actor,
                          server=None, endpoint_revision=None):
        actor = _memory_actor(actor)
        with self.lock:
            run = self._require_current(run_id)
            if run.get("state") == "transcript_received":
                raise PlaybookError("duplicate_transcript", "a transcript is already recorded for this run", 409)
            if run.get("state") != "waiting_for_operator":
                raise PlaybookError("run_state", "memory diagnostic run is not waiting for a transcript", 409)
            target = self._assert_current_target(run, server=server, expected_revision=endpoint_revision)
            if run.get("boot", {}).get("status") != "operator_attested":
                raise PlaybookError(
                    "boot_not_attested",
                    "record the separately approved diagnostic boot before submitting its transcript",
                    409,
                )
            if transcript_run_id != run_id:
                raise PlaybookError(
                    "run_mismatch",
                    "the transcript is labelled for a different run; paste evidence only from this run",
                    409,
                )
            self._valid_transcript(transcript)
            machine_id = target["inventory_id"]
            try:
                analysis = self._analyze(machine_id, transcript, actor)
            except ValueError as error:
                raise PlaybookError("invalid_transcript", str(error), 400) from error
            if not isinstance(analysis, dict) or analysis.get("machine_id") != machine_id:
                raise PlaybookError("invalid_analysis", "analyze_memtest returned an invalid result", 502)
            digest = hashlib.sha256(transcript.encode("utf-8")).hexdigest()
            map_match = self._map_match(analysis, machine_id)
            run["evidence"] = {
                "run_id": run_id,
                "machine_id": machine_id,
                "transcript": transcript,
                "transcript_sha256": digest,
                "transcript_chars": len(transcript),
                "received_by": actor,
                "received_at": time.time(),
            }
            run["analysis"] = analysis
            run["map_match"] = map_match
            run["diagnose"] = {
                "machine_id": machine_id,
                "transcript_sha256": digest,
                "instruction": "Review this exact transcript and any proposed slot in Diagnose; no memory finding is saved automatically.",
            }
            self._transition(run, "transcript_received", actor)
            self._save()
            return dict(run)

    def record_review(self, run_id, decision, actor, server=None, endpoint_revision=None, note=None):
        actor = _memory_actor(actor)
        note = _memory_reason(note, "review note", 256)
        if decision not in MEMORY_REVIEW_DECISIONS:
            raise PlaybookError(
                "review_decision_unknown",
                "use accept-draft, needs-more-evidence or reject; arbitrary remediation steps are refused",
                400,
            )
        with self.lock:
            run = self._require_current(run_id)
            if run.get("state") != "transcript_received":
                raise PlaybookError("run_state", "memory diagnostic run has no transcript awaiting review", 409)
            self._assert_current_target(run, server=server, expected_revision=endpoint_revision)
            draft = (run.get("map_match") or {}).get("draft")
            if decision == "accept-draft" and not draft:
                raise PlaybookError(
                    "review_without_draft",
                    "there is no exact reviewed-map draft to accept; choose needs-more-evidence or reject",
                    409,
                )
            run["review_decision"] = {
                "run_id": run_id,
                "decision": decision,
                "detail": MEMORY_REVIEW_DECISIONS[decision],
                "decided_by": actor,
                "decided_at": time.time(),
            }
            if draft:
                run["review_decision"]["reviewed_map"] = {
                    "machine_id": draft["machine_id"], "slot_label": draft["slot_label"],
                    "locator": draft["locator"],
                }
            if note:
                run["review_decision"]["note"] = note
            run["return_to_normal"] = {
                "required": True,
                "status": "operator_check_required",
                "instruction": MEMORY_DIAGNOSTIC_ENTRIES[run["entry_id"]]["normal_instruction"],
            }
            self._transition(run, "reviewed", actor)
            self._save()
            return dict(run)

    def cancel(self, run_id, actor, reason=None):
        actor = _memory_actor(actor)
        reason = _memory_reason(reason, "cancel reason", 256)
        with self.lock:
            run = self._require_current(run_id)
            if run.get("state") == "canceled":
                return dict(run)
            if run.get("state") == "reviewed":
                raise PlaybookError("run_state", "a reviewed memory diagnostic run cannot be canceled", 409)
            booted = run.get("boot", {}).get("status") == "operator_attested"
            run["cancel"] = {
                "run_id": run_id,
                "canceled_by": actor,
                "canceled_at": time.time(),
            }
            if reason:
                run["cancel"]["reason"] = reason
            run["return_to_normal"] = {
                "required": booted,
                "status": "operator_check_required" if booted else "not_required_unless_booted",
                "instruction": MEMORY_DIAGNOSTIC_ENTRIES[run["entry_id"]]["normal_instruction"],
                "boundary": "Cancellation records the check only; it does not reboot or power the target.",
            }
            run.setdefault("events", []).append({
                "event": "canceled", "at": time.time(), "by": actor,
                "detail": "Cancellation recorded without a reboot or power action.",
            })
            self._transition(run, "canceled", actor)
            self._save()
            return dict(run)
