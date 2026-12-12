"""One read-only first-test run, with durable operator takeover state."""

import importlib.util
import json
import os
from pathlib import Path
import threading
import time
import urllib.error
import urllib.request

TRIAGE_PATH = Path(__file__).resolve().parents[2] / "agent" / "triage.py"
spec = importlib.util.spec_from_file_location("kvm_triage", TRIAGE_PATH)
triage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(triage)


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

    def _verify(self, test, result, cookie, actor, servers):
        """Repeat a read after the first test; never infer that a fault was repaired."""
        if result["status"] != "observed":
            return {"status": "not_run", "detail": "The first test produced no observation."}
        try:
            if test["id"] == "check_power_state":
                request = urllib.request.Request(self.auth_url + test["path"], headers={"Cookie": cookie})
                with urllib.request.urlopen(request, timeout=8) as response:
                    repeated = json.loads(response.read(1 << 20))
                first = result["data"]
                if not isinstance(repeated, dict) or not isinstance(first, dict):
                    raise ValueError("power endpoint returned an invalid object")
                stable = repeated.get("state") == first.get("state") and repeated.get("source") == first.get("source")
                return {"status": "confirmed" if stable else "changed", "data": repeated,
                        "detail": "Power reading repeated." if stable else "Power reading changed between checks."}
            if len(servers) != 1:
                return {"status": "not_run", "detail": "No single BMC target was selected."}
            tool = "get_event_log" if test["id"] == "read_bmc_events" else "get_sensors"
            repeated, _ = self.hub.call(tool, {"server": servers[0]},
                                        caller={"name": "playbook:" + actor, "access": "read"})
            stable = (self.sensor_warning_states(repeated) ==
                      self.sensor_warning_states(result["data"])) if tool == "get_sensors" else repeated == result["data"]
            subject = "Sensor warning states" if tool == "get_sensors" else "BMC event log"
            return {"status": "confirmed" if stable else "changed", "data": repeated,
                    "detail": f"{subject} repeated." if stable else f"{subject} changed between checks."}
        except Exception as error:
            return {"status": "inconclusive", "detail": str(error)[:300]}

    def _observe(self, cookie, actor):
        # The signed-in session is forwarded only to the local kvm-web read API.
        request = urllib.request.Request(self.auth_url + "/api/agent/observation",
                                         headers={"Cookie": cookie})
        with urllib.request.urlopen(request, timeout=8) as response:
            observation = json.loads(response.read(1 << 20))
        if not isinstance(observation, dict):
            raise ValueError("observation endpoint returned an invalid object")
        servers = list(self.hub.targets)
        if len(servers) == 1:
            try:
                overview, _ = self.hub.call("server_overview", {"server": servers[0], "events": 0},
                                            caller={"name": "playbook:" + actor, "access": "read"})
                observation["bmc_health"] = {"reachable": True, "stale": False}
                observation["bmc_sensors"] = (overview.get("sensors") or {}).get("problems", [])
            except Exception:
                observation["bmc_health"] = {"reachable": False, "stale": True}
        return observation, servers

    def preview(self, cookie, actor):
        observation, _ = self._observe(cookie, actor)
        return triage.recommend(observation)

    def _run_test(self, test, cookie, actor, servers):
        try:
            if test["method"] == "manual":
                return {"status": "needs_operator", "detail": "Run rescue-edac on the target rescue console."}
            if test["id"] == "check_power_state":
                request = urllib.request.Request(self.auth_url + test["path"], headers={"Cookie": cookie})
                with urllib.request.urlopen(request, timeout=8) as response:
                    return {"status": "observed", "data": json.loads(response.read(1 << 20))}
            if len(servers) != 1:
                return {"status": "needs_operator", "detail": "Select a server before reading its BMC."}
            tool = "get_event_log" if test["id"] == "read_bmc_events" else "get_sensors"
            data, _ = self.hub.call(tool, {"server": servers[0]},
                                    caller={"name": "playbook:" + actor, "access": "read"})
            return {"status": "observed", "server": servers[0], "data": data}
        except Exception as error:
            return {"status": "failed", "detail": str(error)[:300]}

    @staticmethod
    def _followup(test, result, servers):
        if result["status"] != "observed" or len(servers) != 1:
            return None
        next_id = {"read_bmc_sensors": "read_bmc_events",
                   "read_bmc_events": "read_bmc_sensors"}.get(test["id"])
        return {"id": next_id, **triage.TESTS[next_id]} if next_id else None

    def _session_servers(self, session):
        first = (session.get("steps") or [{"result": session.get("result")}])[0]
        result = first.get("result") or {}
        target = result.get("server")
        if target:
            return [target] if target in self.hub.targets else []
        return list(self.hub.targets)

    def start(self, cookie, actor, expected_test=None):
        observation, servers = self._observe(cookie, actor)
        decision = triage.recommend(observation)
        test = decision["next_test"]
        if expected_test is not None and expected_test != test["id"]:
            raise ValueError(f"recommendation changed to {test['id']}; review it before running a test")
        session = {"id": f"p{time.time_ns():x}", "started": time.time(), "actor": actor,
                   "state": "running", "hypothesis": decision["hypotheses"][0],
                   "test": test, "result": None}
        with self.lock:
            if self.session and self.session["state"] == "running":
                raise ValueError("a diagnostic test is already running")
            self._save(session)
        result = self._run_test(test, cookie, actor, servers)
        verification = self._verify(test, result, cookie, actor, servers)
        followup = self._followup(test, result, servers)
        with self.lock:
            # An operator may take over while the read is in progress.
            if self.session["id"] == session["id"]:
                finished = dict(self.session, result=result, verification=verification,
                                steps=[{"test": test, "result": result, "verification": verification}],
                                next_test=followup)
                if finished["state"] != "taken_over":
                    finished["state"] = "needs_operator" if result["status"] != "observed" else (
                        "awaiting_next_test" if followup else "observed")
                self._save(finished)
            return self.session

    def continue_test(self, session_id, expected_test, cookie, actor):
        with self.lock:
            if not self.session or self.session["id"] != session_id or self.session["state"] != "awaiting_next_test":
                raise ValueError("diagnostic session is not awaiting a follow-up test")
            test = self.session.get("next_test")
            if not test or test["id"] != expected_test:
                raise ValueError("follow-up test changed; review the session before running it")
            self._save(dict(self.session, state="running"))
        servers = self._session_servers(self.session)
        if not servers:
            with self.lock:
                if self.session["id"] == session_id:
                    self._save(dict(self.session, state="awaiting_next_test"))
            raise ValueError("the diagnostic target is no longer configured; review the session")
        result = self._run_test(test, cookie, actor, servers)
        verification = self._verify(test, result, cookie, actor, servers)
        with self.lock:
            if self.session["id"] == session_id:
                finished = dict(self.session, test=test, result=result, verification=verification,
                                steps=[*self.session.get("steps", []),
                                       {"test": test, "result": result, "verification": verification}],
                                next_test=None)
                if finished["state"] != "taken_over":
                    finished["state"] = "observed" if result["status"] == "observed" else "needs_operator"
                self._save(finished)
            return self.session

    def verify_outcome(self, session_id, cookie, actor):
        """Re-read the first observation after operator work; never claim a repair."""
        with self.lock:
            session = self.session
            if not session or session["id"] != session_id or session["state"] not in (
                    "observed", "taken_over", "needs_operator"):
                raise ValueError("diagnostic session is not ready for an outcome check")
            first = (session.get("steps") or [{"test": session["test"], "result": session["result"]}])[0]
            if first["result"]["status"] != "observed":
                raise ValueError("the first test has no observation to compare")
            self._save(dict(session, state="verifying"))
        servers = self._session_servers(session)
        result = self._run_test(first["test"], cookie, actor, servers)
        if result["status"] != "observed":
            detail = ("The original BMC target is no longer configured; no other target was compared."
                      if first["result"].get("server") and not servers else "The follow-up read failed.")
            outcome = {"status": "inconclusive", "detail": detail, "result": result}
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
            if self.session["id"] == session_id:
                state = "taken_over" if self.session.get("taken_over_by") else session["state"]
                self._save(dict(self.session, state=state, outcome=outcome))
            return self.session

    def inspect_image(self, session_id, cookie, actor):
        """Interpret only a fresh authenticated capture frame at the operator's request."""
        with self.lock:
            session = self.session
            if not session or session["id"] != session_id or session["state"] in (
                    "running", "verifying", "inspecting_image"):
                raise ValueError("diagnostic session is not ready for image inspection")
            self._save(dict(session, state="inspecting_image"))
        try:
            request = urllib.request.Request(self.auth_url + "/api/agent/snapshot",
                                             headers={"Cookie": cookie})
            with urllib.request.urlopen(request, timeout=8) as response:
                mime = response.headers.get_content_type()
                image = response.read(2 * 1024 * 1024 + 1)
            if mime not in ("image/jpeg", "image/png") or not 0 < len(image) <= 2 * 1024 * 1024:
                raise ValueError("capture returned an invalid or oversized image")
            if self.agents is None:
                raise ValueError("the hub agent is unavailable")
            interpreted = self.agents.interpret_image(
                image, mime, "Describe only visible facts in this current console frame. "
                "Identify readable text and uncertainty. Do not infer the cause of a fault or suggest "
                "a power action from one image.")
            record = {"status": "observed", **interpreted}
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
            if self.session["id"] == session_id:
                state = "taken_over" if self.session.get("taken_over_by") else session["state"]
                self._save(dict(self.session, state=state, image_inspection=record))
            return self.session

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
