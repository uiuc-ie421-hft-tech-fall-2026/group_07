"""Measurement experiment run orchestration (EXP03, umbrella issue #49; design:
plans/EXPERIMENT-LOOP-2026-12-19.md).

An experiment asks one question about one server: does change-set X improve metric M under
workload W? experiment.py is the brain the answer is built from; this module is the state machine
that produces the evidence — proposed → collecting-baseline → awaiting-change → collecting-batch
→ comparing → awaiting-decision → kept | reverted | inconclusive | abandoned — under the loop's
honesty rules:

- NOTHING is automatic. Every machine-touching step is an open_proposal in the agent machinery
  (kind "experiment"): each run's boot — netboot arming, the one-time network boot and the power
  action as one composite approval — and the confirmation that the change is in effect. A state
  transition never actuates anything itself; it only opens proposals, and mutations wait for a
  person's approval. The proposal calls are the real MCP tools experiment_boot and
  experiment_apply_change, so the digest a person approves names exactly what runs.
- A run whose bench report never arrives before its deadline is aborted with the reason recorded;
  a run whose telemetry goes stale mid-run is aborted the same way. Aborted runs never enter
  comparisons: an arm holds only completed runs that validate clean (experiment.validate_run);
  everything else is kept in the experiment's attempts list with its reason — partial evidence is
  evidence, but it is never mistaken for a measurement.
- The machine is bound by hardware identity (board, serial, system GUID) resolved from the BMC
  sidecar the telemetry comes from — the same binding as fan tuning. An experiment runs only on
  the server that sidecar watches, and the identity is re-resolved at the change gate and at
  every assembly: a different machine answering under the same address ends the experiment
  instead of borrowing its evidence.

How a run flows: the boot proposal is approved, the hub arms the netboot menu with the bench
image, points the server's next boot at the network (one-time) and power-cycles it. The netboot
menu is hub-wide — anything else netbooting in the same window would get the bench image too, so
the proposal text says exactly that, and the previous selection is restored when the report
arrives, when the boot window passes, or when the run is aborted, whichever comes first. The
workload spec (the KEY=VALUE file the bench reads) is provisioned into the experiment record and
the proposal text; getting it onto the booted machine and starting the runner there is still a
person's step, because the rescue image has no automated launcher yet — the proposal text says so
plainly. When the report lands in the reports.jsonl store (kvm-web's ingestion endpoint), the run
is assembled: monotonic-anchored phase windows (the clock cross-check against recorded_at), the
sidecar telemetry covering them, the verbatim report. Then the machine advances — never before.

What is deliberately not here: applying the change (the person does it, or the BIOS / fan-tuning
plan machinery with its own approvals), executing a rollback (same), and driving the bench on the
booted machine. The keep/revert/inconclusive decision is the person's record of the outcome,
honestly labelled as a record — a "reverted" decision does not itself roll anything back. The one
automatic rollback step is narrower still: a confident POST-error screen reading during the batch
boot of a BIOS-plan experiment abandons that dead measurement and opens the BIOS machinery's
ordinary rollback proposal. The proposal writes nothing; approval, reset and verification remain
the person's explicit steps. Uncertain screen evidence never opens it.

Integration boundaries, honestly: the netboot selection is read and written through kvm-web's
loopback API. Reading works with the monitor token. Writing is refused by kvm-web in a deployment
with authentication on — there is no service-write grant for it yet — and the refusal aborts the
boot attempt with the exact reason recorded; nothing ever pretends to have happened. Closing that
gap is a kvm-web authz decision outside this slice. The approval, deadline, staleness, assembly
and comparison machinery does not depend on it and is exercised end to end in
tests/test_experiment_orchestrator.py.
"""

import calendar
import json
import math
import os
from pathlib import Path
import re
import sys
import threading
import time
import urllib.error
import urllib.request

import experiment as domain
from experiment import FINAL_STATES, WORKLOADS
from thermal_tuning import MACHINE_KEYS, describe_machine, same_machine
import targets as target_config

STATE_FILE = "experiments.json"
APPROVAL_TTL_S = 4 * 3600
BOOT_WINDOW_S = 15 * 60          # POST + PXE + menu + boot allowance; the arming window too
REPORT_SLACK_S = 5 * 60          # report deadline slack beyond the boot window and the workload
STALE_TELEMETRY_S = 90           # three missed fan-controller samples (30 s apart)
POST_FAILURE_PROBE_DELAY_S = 90  # let ordinary POST/PXE start before spending a screen-model read
POST_FAILURE_PROBE_INTERVAL_S = 120
POST_FAILURE_MIN_CONFIDENCE = 0.85
POST_FAILURE_TEXT_RE = re.compile(
    r"\b(?:post|power[- ]on self[- ]test|memory training|memory test|memory initialization|"
    r"cpu initialization|cmos|firmware|bios|dxe|pei)\b",
    re.IGNORECASE)
BOOT_MEDIA_ERROR_RE = re.compile(
    r"\b(?:no bootable device|boot device not found|operating system not found|pxe boot|grub)\b",
    re.IGNORECASE)
CLOCK_TOLERANCE_S = 60           # beyond this the target's clock is wrong and windows are corrected
MAX_EXPERIMENTS = 50
MAX_ATTEMPTS = 50
MAX_RUNS_PER_ARM = 4
REPORTS_PATH = "/var/lib/kvm/experiments/reports.jsonl"
SIDECAR_URL = "http://127.0.0.1:8002"
MONITOR_TOKEN = "/run/kvm/monitor.token"
NETBOOT_TOKEN = "/run/kvm/netboot.token"
ROLE_RANK = {"viewer": 0, "operator": 1, "admin": 2}
EXPERIMENT_RE = re.compile(r"x[0-9a-f]{8,24}")
TARGET_ID_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}")
CHANGE_KINDS = ("none", "manual", "bios-plan", "thermal-plan")


class ExperimentError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def copy(value):
    return json.loads(json.dumps(value, default=str))


def iso(epoch):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def parse_iso(value):
    """Seconds since the epoch from the store's recorded_at (UTC, YYYY-MM-DDTHH:MM:SSZ), or None."""
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", value):
        return None
    try:
        return float(calendar.timegm(time.strptime(value, "%Y-%m-%dT%H:%M:%SZ")))
    except ValueError:
        return None


def post_failure_evidence(reading):
    """A sanitized evidence record when a screen reading is strong enough to mean POST failure,
    else None. The gate is deliberately one-sided: only a fresh model reading of an explicit
    firmware error screen at high confidence, with POST/firmware/memory evidence in the visible
    text or codes, is failure evidence. Unknown, blank, ordinary POST, kernel/boot states, generic
    boot-media errors, low confidence, stale or rate-limited substituted readings, and non-model
    answers are all uncertainty, and uncertainty never reverts anything."""
    if not isinstance(reading, dict) or reading.get("state") != "error_screen":
        return None
    if reading.get("method") != "model" or reading.get("stale") or reading.get("rate_limited"):
        return None
    confidence = reading.get("confidence")
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) \
            or not math.isfinite(confidence) or confidence < POST_FAILURE_MIN_CONFIDENCE:
        return None
    fields = reading.get("fields") if isinstance(reading.get("fields"), dict) else {}
    codes = fields.get("error_codes") if isinstance(fields.get("error_codes"), list) else []
    lines = reading.get("text_lines") if isinstance(reading.get("text_lines"), list) else []
    copied = " ".join([str(line) for line in lines[:10]] + [str(code) for code in codes[:10]])
    if not POST_FAILURE_TEXT_RE.search(copied):
        return None
    # screen_read's error_screen state also covers ordinary boot-media errors. Those can mean the
    # bench image, PXE or netboot path failed; even when the word POST is nearby they are not evidence
    # that the BIOS batch broke POST, so mixed wording stays uncertainty rather than a revert trigger.
    # The positive match above uses only copied lines/codes: the model's own summary can exclude a
    # reading here, but can never manufacture the required visible evidence on its own.
    visible = " ".join([str(reading.get("summary") or ""), copied])
    if BOOT_MEDIA_ERROR_RE.search(visible):
        return None
    evidence = {"state": "error_screen", "confidence": float(confidence),
                "method": reading.get("method"), "summary": str(reading.get("summary") or "")[:300],
                "read_at": (str(reading.get("read_at"))[:64] if reading.get("read_at") is not None else None)}
    if codes:
        evidence["error_codes"] = [str(code)[:64] for code in codes[:10]]
    if lines:
        evidence["text_lines"] = [str(line)[:160] for line in lines[:5]]
    return evidence


def provision_spec(name, definition):
    """The KEY=VALUE spec the bench reads for a catalog workload (never sourced by the runner)."""
    lines = [f"WORKLOAD={name}"]
    for phase in definition["phases"]:
        lines.append(f"PHASE={phase['kind']}:{int(phase['seconds'])}")
    load = definition.get("load")
    if load:
        lines.append(f"LOAD_KIND={load['kind']}")
        if load.get("workers") is not None:
            lines.append(f"LOAD_WORKERS={load['workers']}")
        if load.get("size_mib") is not None:
            lines.append(f"LOAD_SIZE_MIB={load['size_mib']}")
    return "\n".join(lines) + "\n"


def workload_seconds(definition):
    return sum(int(phase["seconds"]) for phase in definition["phases"])


# ---- the run-record assembler (the slice's first step) ----------------------------------------

def assemble_run(record, samples, machine, workload):
    """One reports.jsonl line plus a telemetry series in, a validated run record out.

    The clock cross-check: a freshly booted target's clock can be wrong, so the report's epoch
    windows are never trusted. When every reported phase carries a usable monotonic pair, the
    windows are rebuilt in monotonic space with the last phase's end anchored at the store's
    recorded_at (the hub's own receive time); the offset between the report's epoch end and
    recorded_at is the target's clock error, recorded as evidence. Without usable monotonic pairs
    the epoch windows are used as reported and the record says they could not be cross-checked.
    """
    record = record if isinstance(record, dict) else {}
    reported = record.get("phases") if isinstance(record.get("phases"), dict) else {}
    received = parse_iso(record.get("recorded_at"))
    clock = {"crosschecked": False, "corrected": False, "offset_s": None}
    windows = {}
    monotonic = {}
    for kind, phase in reported.items():
        pair = phase.get("monotonic") if isinstance(phase, dict) else None
        if (isinstance(pair, list) and len(pair) == 2
                and all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in pair)
                and 0 <= pair[0] < pair[1]):
            monotonic[kind] = (float(pair[0]), float(pair[1]))
    starts = sorted(pair[0] for pair in monotonic.values())
    ordered = all(earlier < later for earlier, later in zip(starts, starts[1:]))
    if reported and set(monotonic) == set(reported) and received is not None and ordered:
        finish = max(pair[1] for pair in monotonic.values())
        for kind, pair in monotonic.items():
            windows[kind] = [round(received - (finish - pair[0]), 3), round(received - (finish - pair[1]), 3)]
        last_kind = max(monotonic, key=lambda kind: monotonic[kind][1])
        last_end = reported[last_kind].get("end")
        if isinstance(last_end, (int, float)) and not isinstance(last_end, bool):
            clock["offset_s"] = round(float(last_end) - received, 1)
            clock["corrected"] = abs(clock["offset_s"]) > CLOCK_TOLERANCE_S
        clock["crosschecked"] = True
    else:
        for kind, phase in reported.items():
            if isinstance(phase, dict) and all(
                    isinstance(phase.get(key), (int, float)) and not isinstance(phase.get(key), bool)
                    for key in ("start", "end")):
                windows[kind] = [float(phase["start"]), float(phase["end"])]
    edges = [value for window in windows.values() for value in window]
    if edges:
        low, high = min(edges) - 2 * domain.EDGE_MARGIN_S, max(edges) + 2 * domain.EDGE_MARGIN_S
        telemetry = [sample for sample in samples
                     if isinstance(sample, dict) and isinstance(sample.get("t"), (int, float))
                     and not isinstance(sample.get("t"), bool) and low <= sample["t"] <= high]
    else:
        telemetry = []
    run = {"workload": workload, "machine": copy(machine), "phases": windows,
           "report": copy(record), "telemetry": copy(telemetry),
           "outcome": record.get("outcome") if record.get("outcome") in ("completed", "aborted") else "invalid",
           "clock": clock}
    problems = domain.validate_run(run)
    if problems:
        run["outcome"] = "invalid"
        run["reason"] = "; ".join(problems)
    elif run["outcome"] == "aborted":
        run["reason"] = "the bench reported an interrupted run"
    return run, problems


# ---- production adapters (faked in tests) ------------------------------------------------------

class Sidecar:
    """The kvm-bmc sidecar's loopback API, reduced to the reads the orchestration needs."""

    def __init__(self, url=None, timeout=15):
        self.url = (url or os.environ.get("KVM_BMC_SIDECAR_URL") or SIDECAR_URL).rstrip("/")
        self.timeout = timeout

    def get(self, path):
        request = urllib.request.Request(self.url + path)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read(4 << 20))
        except urllib.error.HTTPError as error:
            detail = ""
            try:
                reply = json.loads(error.read(4096))
                if isinstance(reply, dict):
                    detail = reply.get("detail") or reply.get("error") or ""
            except ValueError:
                pass
            raise ExperimentError(f"the BMC sidecar refused {path} ({error.code}"
                                  + (f": {detail}" if detail else "") + ")",
                                  503 if error.code >= 500 else 409) from error
        except (urllib.error.URLError, OSError, ValueError) as error:
            raise ExperimentError("the BMC sidecar (kvm-bmc) is not answering", 503) from error


class SidecarTelemetry:
    """The fan controller's tuning history through the sidecar's /thermal-samples."""

    def __init__(self, sidecar=None):
        self.sidecar = sidecar or Sidecar()

    def samples(self):
        reply = self.sidecar.get("/thermal-samples")
        samples = reply.get("samples") if isinstance(reply, dict) else None
        if not isinstance(samples, list):
            raise ExperimentError("the BMC sidecar gave no telemetry samples", 503)
        return samples


class Netboot:
    """kvm-web's netboot API on loopback: the hub-wide menu selection. Reads carry the monitor
    token; the two writes (select and clear) carry the netboot service token, kvm-web's grant for
    exactly those paths. Without the grant file the writes are refused in an authenticated
    deployment, and the refusal aborts the boot attempt with its reason, honestly recorded."""

    def __init__(self, base_url=None, token_path=None, write_token_path=None, timeout=10):
        self.base_url = (base_url or os.environ.get("KVM_WEB_URL") or "http://127.0.0.1:8000").rstrip("/")
        self.token_path = Path(token_path or os.environ.get("KVM_MONITOR_TOKEN_PATH") or MONITOR_TOKEN)
        self.write_token_path = Path(write_token_path or os.environ.get("KVM_NETBOOT_TOKEN_PATH") or NETBOOT_TOKEN)
        self.timeout = timeout

    def _request(self, method, path, body=None):
        headers = {"Accept": "application/json"}
        writes = method not in ("GET", "HEAD")
        token_file = self.write_token_path if writes else self.token_path
        header = "X-KVM-Netboot-Token" if writes else "X-KVM-Monitor-Token"
        try:
            token = token_file.read_text().strip()  # re-read: kvm-web makes a new one on restart
            if token:
                headers[header] = token
        except OSError:
            pass
        data = json.dumps(body).encode() if body is not None else None
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.base_url + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read(1 << 20))
        except urllib.error.HTTPError as error:
            detail = ""
            try:
                reply = json.loads(error.read(4096))
                if isinstance(reply, dict):
                    detail = reply.get("error") or reply.get("detail") or ""
            except ValueError:
                pass
            raise ExperimentError(f"kvm-web refused the netboot {method} ({error.code}"
                                  + (f": {detail}" if detail else "") + ")") from error
        except (urllib.error.URLError, OSError, ValueError) as error:
            raise ExperimentError("kvm-web did not answer the netboot request") from error

    def current(self):
        """The selected image id, or None when the menu falls back to the local disk."""
        reply = self._request("GET", "/api/netboot")
        image = reply.get("current") if isinstance(reply, dict) else None
        return image.get("id") if isinstance(image, dict) else None

    def select(self, image_id):
        self._request("POST", "/api/boot/select", {"id": image_id})

    def clear(self):
        """Empty the selection: the menu falls back to local-disk boot."""
        self._request("POST", "/api/boot/clear", {})


class ReportStore:
    """The reports.jsonl the bench-booted machines post through kvm-web's ingestion endpoint."""

    def __init__(self, path=None):
        self.path = Path(path or os.environ.get("KVM_EXPERIMENT_REPORTS_PATH") or REPORTS_PATH)

    def reports(self):
        try:
            lines = self.path.read_text().splitlines()
        except FileNotFoundError:
            return []
        except OSError as error:
            raise ExperimentError(f"the experiment report store is unreadable: {error}", 503) from error
        records = []
        for line in lines[-500:]:
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict):
                records.append(record)
        return records


# ---- the orchestrator ----------------------------------------------------------------------------

class ExperimentOrchestrator:
    def __init__(self, hub, agents, state_dir, netboot=None, telemetry=None, reports=None, sidecar=None,
                 clock=time.time, approval_ttl=APPROVAL_TTL_S, boot_window_s=BOOT_WINDOW_S,
                 report_slack_s=REPORT_SLACK_S, stale_telemetry_s=STALE_TELEMETRY_S):
        self.hub = hub
        self.agents = agents
        self.sidecar = sidecar or Sidecar()
        self.netboot = netboot or Netboot()
        self.telemetry = telemetry or SidecarTelemetry(self.sidecar)
        self.reports = reports or ReportStore()
        self.clock = clock
        self.approval_ttl = approval_ttl
        self.boot_window_s = boot_window_s
        self.report_slack_s = report_slack_s
        self.stale_telemetry_s = stale_telemetry_s
        self.path = Path(state_dir) / STATE_FILE
        self.lock = threading.Lock()
        # Serialises read-then-write sequences on the netboot menu. Never taken while holding self.lock.
        self.netboot_lock = threading.Lock()
        self._stop = threading.Event()
        self.state = self._load()
        hub.experiments = self  # the MCP tools (experiment_ops.py's specs) reach it through this

    # State ------------------------------------------------------------------------------

    def _load(self):
        empty = {"experiments": []}
        try:
            state = json.loads(self.path.read_text())
            if not isinstance(state, dict) or not isinstance(state.get("experiments"), list):
                raise ValueError("not an experiments state file")
        except FileNotFoundError:
            return empty
        except (OSError, ValueError) as error:
            print(f"kvm-hub: ignoring unreadable {self.path}: {error}", file=sys.stderr, flush=True)
            return empty
        changed = False
        for experiment in state["experiments"]:
            pending = experiment.get("pending")
            if not isinstance(pending, dict):
                continue
            stage = pending.get("stage")
            if stage == "awaiting_approval":
                # As agent.py drops a still-waiting approval of its own: nothing was decided.
                self._close_attempt(experiment, "expired",
                                    "The hub restarted before anyone decided; nothing was done.")
                changed = True
            elif stage in ("approved", "executing"):
                # The boot may or may not have happened; nothing further is automatic. The netboot
                # record survives in the state, so the poller still disarms what was armed.
                self._close_attempt(experiment, "interrupted",
                                    "The hub restarted during the boot step; check the machine before retrying.")
                changed = True
            # A run in flight survives: its report is still owed, the store is on disk, and the
            # deadline, staleness and disarm checks simply continue with the poller.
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
        self.state["experiments"] = self.state["experiments"][-MAX_EXPERIMENTS:]
        self._write(self.state)

    def _experiment(self, experiment_id):
        found = next((item for item in self.state["experiments"] if item["id"] == experiment_id), None)
        if found is None:
            raise ExperimentError("no such experiment", 404)
        return found

    def _audit(self, tool, actor, ok=True, **arguments):
        self.hub.audit({"tool": tool, "actor": actor, "ok": ok, "arguments": arguments})

    def _log(self, experiment, event, detail=""):
        experiment.setdefault("log", []).append({"at": self.clock(), "event": event, "detail": detail})
        experiment["log"] = experiment["log"][-100:]

    def _note(self, experiment, text, kind="assistant"):
        pending = experiment.get("pending") or {}
        conversation = pending.get("conversation") or experiment.get("conversation")
        if conversation:
            self.agents.note(conversation, text, kind=kind)

    # Machine identity ------------------------------------------------------------------------

    def _names(self, host):
        """The hub's names for the server whose BMC is at `host` (kvm-mcp's targets)."""
        targets = getattr(self.hub, "targets", None) or {}
        names = sorted(name for name, target in targets.items()
                       if host and isinstance(target, dict) and target.get("host") == host)
        # /identity supplies a host, not a port or a Redfish base URL. Two different routes on
        # that host cannot be attributed to one board.
        if len({(targets[n].get("ipmi_port", 623), targets[n].get("redfish", "auto"),
                 targets[n].get("web", "auto")) for n in names}) > 1:
            return []
        return names

    def machine(self, server=None):
        """The server the sidecar's fan controller is on, as its BMC reports it now. With `server`,
        refuse unless that is the hub's name for it. Raises ExperimentError when it cannot be told."""
        try:
            found = self.sidecar.get("/identity")
        except ExperimentError as error:
            raise ExperimentError(f"cannot tell which server the fan controller is on: {error}",
                                  error.status) from error
        found = found if isinstance(found, dict) else {}
        machine = {key: found[key][:128] if isinstance(found.get(key), str) and found[key].strip() else None
                   for key in MACHINE_KEYS}
        if not (machine["guid"] or machine["serial"]):
            raise ExperimentError("cannot tell which server the fan controller is on: its BMC reports neither "
                                  "a system GUID nor a serial number", 409)
        names = self._names(machine["host"])
        machine["target"] = names[0] if names else None
        if server is not None and server not in names:
            known = getattr(self.hub, "targets", None) or {}
            if server not in known:
                raise ExperimentError(f"unknown server {server!r}", 404)
            raise ExperimentError(f"experiments measure the server the hub's fan controller watches, which is "
                                  f"{describe_machine(machine)}, not {server}; nothing was done", 409)
        return machine

    # Creation -----------------------------------------------------------------------------------

    def create(self, server, workload, image, change=None, runs_per_arm=1, note=None, target_id=None,
               actor="console"):
        """Store a new experiment and open its first boot proposal. Everything machine-touching
        still waits for the approvals; creating only proposes."""
        self._expire()
        targets = getattr(self.hub, "targets", None) or {}
        target = targets.get(server) if isinstance(server, str) else None
        if target is None:
            raise ExperimentError(f"unknown server {server!r}", 404)
        if not target_config.allows(target, "control"):
            raise ExperimentError(f"experiments need access=control on {server} but it is configured with "
                                  f"access={target['access']} (edit the hub's bmc-targets.ini)", 409)
        if workload not in WORKLOADS:
            raise ExperimentError(f"workload {workload!r} is not in the catalog "
                                  f"({', '.join(sorted(WORKLOADS))})", 400)
        if not isinstance(image, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.+-]{0,127}", image.strip() or " "):
            raise ExperimentError("image must be the netboot image id of the bench image "
                                  "(letters, digits, . + -)", 400)
        image = image.strip()
        if not isinstance(runs_per_arm, int) or isinstance(runs_per_arm, bool) \
                or not 1 <= runs_per_arm <= MAX_RUNS_PER_ARM:
            raise ExperimentError(f"runs_per_arm must be 1 to {MAX_RUNS_PER_ARM}", 400)
        change = dict(change or {})
        kind = change.get("kind", "manual")
        if kind not in CHANGE_KINDS:
            raise ExperimentError(f"change kind must be one of {', '.join(CHANGE_KINDS)}", 400)
        plan = change.get("plan")
        if kind in ("bios-plan", "thermal-plan") and (not isinstance(plan, str) or not plan.strip()):
            raise ExperimentError(f"a {kind} change needs the plan's id", 400)
        description = str(change.get("description") or "").strip()[:500]
        if kind == "manual" and not description:
            raise ExperimentError("a manual change needs a description of what the person applies", 400)
        target_id = target_id if target_id is not None else server
        if not isinstance(target_id, str) or not TARGET_ID_RE.fullmatch(target_id):
            raise ExperimentError("target_id must be the machine_id slug the rescue image reports "
                                  "(lowercase letters, digits, _ and -)", 400)
        machine = self.machine(server)
        with self.lock:
            live = [item for item in self.state["experiments"]
                    if item["server"] == server and item["state"] not in FINAL_STATES]
            if live:
                raise ExperimentError(f"experiment {live[0]['id']} is already running on {server}; "
                                      "finish or abandon it first", 409)
            definition = WORKLOADS[workload]
            experiment = {
                "id": f"x{time.time_ns():x}"[:25], "server": server, "machine": copy(machine),
                "target_id": target_id, "workload": workload, "image": image,
                "spec": provision_spec(workload, definition),
                "state": "proposed", "created_at": self.clock(), "created_by": actor,
                "note": (str(note).strip()[:500] or None) if note else None,
                "runs_per_arm": runs_per_arm,
                "change": {"kind": kind, "plan": plan if kind in ("bios-plan", "thermal-plan") else None,
                           "description": description},
                "arms": {"baseline": [], "batch": []}, "attempts": [],
                "next_index": {"baseline": 1, "batch": 1},
                "pending": None, "netboot": None, "consumed": [],
                "comparison": None, "summary": None, "problems": None,
                "decision": None, "detail": None, "conversation": None, "log": [],
            }
            self.state["experiments"].append(experiment)
            self._log(experiment, "created", f"experiment created by {actor}")
            self._save()
            experiment_id = experiment["id"]
        self._audit("experiment_create", actor, experiment=experiment_id, server=server, workload=workload,
                    image=image, runs_per_arm=runs_per_arm, change=experiment["change"])
        self._advance(experiment_id)
        return self.get(experiment_id)

    # The state machine -----------------------------------------------------------------------------

    def _completed(self, experiment, arm):
        return [run for run in experiment["arms"][arm] if run.get("outcome") == "completed"]

    def _advance(self, experiment_id):
        """Move one experiment as far as it goes without a person. Never actuates: the most it does
        is open a proposal. Safe to call again at any time. An experiment parked by a failure
        (awaiting_person) never moves on its own: only the person's retry un-parks it, because
        after something went wrong the honest question is whether trying again even makes sense."""
        with self.lock:
            experiment = self._experiment(experiment_id)
            if experiment["state"] in FINAL_STATES or experiment.get("pending") is not None \
                    or experiment.get("awaiting_person"):
                return
            state = experiment["state"]
            snapshot = copy(experiment)
        if state in ("proposed", "collecting-baseline", "collecting-batch"):
            arm = "baseline" if state in ("proposed", "collecting-baseline") else "batch"
            if len(self._completed(snapshot, arm)) >= snapshot["runs_per_arm"]:
                # The arm is complete: a synchronous transition, no actuation, then advance again.
                if arm == "baseline":
                    with self.lock:
                        experiment = self._experiment(experiment_id)
                        experiment["state"] = "awaiting-change"
                        experiment["detail"] = None
                        self._log(experiment, "arm-complete", "the baseline arm is complete")
                        self._save()
                else:
                    with self.lock:
                        experiment = self._experiment(experiment_id)
                        experiment["state"] = "comparing"
                        self._save()
                self._advance(experiment_id)
                return
            self._propose_boot(experiment_id, arm)
        elif state == "awaiting-change":
            if snapshot["change"]["kind"] == "none":
                # No change at all: there is nothing to approve, so nothing waits.
                with self.lock:
                    experiment = self._experiment(experiment_id)
                    if experiment["state"] != "awaiting-change" or experiment.get("pending") is not None:
                        return
                    experiment["state"] = "collecting-batch"
                    experiment["detail"] = ("No change (a no-op experiment); the batch arm measures the "
                                            "run-to-run variance.")
                    self._log(experiment, "change-passed", "no-op experiment: straight to the batch arm")
                    self._save()
                self._advance(experiment_id)
            else:
                self._propose_change(experiment_id)
        elif state == "comparing":
            self._compare(experiment_id)

    # Boot proposals --------------------------------------------------------------------------------

    def _telemetry_fresh(self):
        """(fresh, detail): whether the fan controller's newest sample is recent enough to trust a
        run's coverage. Without telemetry there is no measurement, so no boot is proposed."""
        try:
            samples = self.telemetry.samples()
        except ExperimentError as error:
            return False, str(error)
        newest = max((sample.get("t") for sample in samples
                      if isinstance(sample, dict) and isinstance(sample.get("t"), (int, float))
                      and not isinstance(sample.get("t"), bool)), default=None)
        if newest is None:
            return False, "the fan controller has no telemetry samples yet"
        age = self.clock() - newest
        if age > self.stale_telemetry_s:
            return False, (f"the newest telemetry sample is {int(age)} s old (the fan controller samples "
                           "every 30 s); a run could not be measured")
        return True, None

    def _propose_boot(self, experiment_id, arm):
        fresh, why = self._telemetry_fresh()
        if not fresh:
            with self.lock:
                experiment = self._experiment(experiment_id)
                if experiment.get("pending") is None and experiment["state"] not in FINAL_STATES:
                    experiment["detail"] = "Waiting for telemetry before proposing the next run: " + why
                    self._save()
            return
        with self.lock:
            experiment = self._experiment(experiment_id)
            if experiment.get("pending") is not None or experiment["state"] in FINAL_STATES:
                return
            index = experiment["next_index"][arm]
            experiment["next_index"][arm] = index + 1
            experiment["pending"] = {"kind": "boot", "arm": arm, "run": index, "stage": "awaiting_approval",
                                     "conversation": None, "approval": None, "created_at": self.clock(),
                                     "booted_at": None, "deadline": None, "boot": None}
            experiment["detail"] = None
            self._save()
            snapshot = copy(experiment)
        run_total = workload_seconds(WORKLOADS[snapshot["workload"]])
        title = (f"Experiment {experiment_id} ({snapshot['server']}): boot {arm} run {index} "
                 f"of {snapshot['workload']}")
        conversation = self.agents.open_proposal(
            title, self._boot_text(snapshot, arm, index, run_total),
            {"name": "experiment_boot", "arguments": {"experiment": experiment_id, "arm": arm, "run": index}},
            lambda approved, user, _conversation: self.decided_boot(experiment_id, arm, index, approved, user),
            kind="experiment")
        with self.lock:
            experiment = self._experiment(experiment_id)
            pending = experiment.get("pending")
            if pending and pending.get("arm") == arm and pending.get("run") == index \
                    and pending.get("stage") == "awaiting_approval":
                pending["conversation"] = conversation.id
                if not experiment.get("conversation"):
                    experiment["conversation"] = conversation.id
                self._save()
        self._audit("experiment_proposal", "experiments", experiment=experiment_id, step="boot",
                    arm=arm, run=index)

    def _boot_text(self, experiment, arm, index, run_total):
        minutes = max(1, run_total // 60)
        window = self.boot_window_s // 60
        spec_lines = "\n".join("  " + line for line in experiment["spec"].strip().splitlines())
        return (
            f"Server: {describe_machine(experiment['machine'])}\n\n"
            f"Experiment {experiment['id']}: {arm} run {index} of {experiment['runs_per_arm']}, "
            f"workload {experiment['workload']} (about {minutes} min of bench time).\n\n"
            "Approving boots the server into the experiment bench, in this order:\n"
            f"- the hub's netboot menu is armed with the bench image {experiment['image']}. The menu is "
            "hub-wide: anything else netbooting in the same window would get the bench image too. "
            "The previous selection is restored when the report arrives, when the boot window "
            f"({window} min) passes, or when the run is aborted, whichever comes first;\n"
            "- the server's next boot is pointed at the network (one-time, not persistent);\n"
            "- the server is power-cycled now.\n\n"
            "The workload spec provisioned for this run:\n"
            f"{spec_lines}\n\n"
            "On the booted machine the spec still reaches /etc/kvm-bench.conf and the runner is started "
            "by a person at the console (the rescue image has no automated launcher yet); the run's "
            "report is what the hub waits for, and it must arrive before the deadline or the run is "
            "aborted with the reason recorded. Nothing else is automatic: the next boot is its own "
            "approval.")

    def decided_boot(self, experiment_id, arm, index, approved, user):
        """The approval handler of one boot proposal."""
        with self.lock:
            experiment = self._experiment(experiment_id)
            pending = experiment.get("pending")
            if not pending or pending.get("kind") != "boot" or pending.get("arm") != arm \
                    or pending.get("run") != index or pending.get("stage") != "awaiting_approval":
                return
            snapshot = copy(experiment)
        now = self.clock()
        approval = {"decision": "approved" if approved else "declined", "by": user, "at": now}
        if not approved:
            self._fail_boot(experiment_id, arm, index, "declined", f"{user} declined; the run never booted.",
                            approval=approval)
            self._note(snapshot, f"{user} declined. The run never booted; nothing was done.")
            return
        if now - snapshot["pending"]["created_at"] > self.approval_ttl:
            self._fail_boot(experiment_id, arm, index, "expired",
                            "Approved after the proposal expired; nothing was done.", approval=approval)
            self._note(snapshot, "This boot proposal had expired, so nothing was done.", kind="error")
            return
        with self.lock:
            experiment = self._experiment(experiment_id)
            pending = experiment.get("pending")
            if not pending or pending.get("stage") != "awaiting_approval":
                return
            pending["stage"] = "approved"
            pending["approval"] = approval
            self._save()
        self._note(snapshot, f"Approved by {user}. Booting the bench for {arm} run {index}.")
        try:
            self.hub.call("experiment_boot", {"experiment": experiment_id, "arm": arm, "run": index},
                          caller={"name": f"experiments (approved by {user})", "access": "control"})
        except Exception as error:
            # boot_run records its own failures once it has started; this is the early refusal.
            with self.lock:
                experiment = self._experiment(experiment_id)
                pending = experiment.get("pending")
                early = pending is not None and pending.get("kind") == "boot" \
                    and pending.get("stage") == "approved"
            if early:
                self._fail_boot(experiment_id, arm, index, "boot_failed", f"Not booted: {str(error)[:300]}")
                self._note(snapshot, f"The run was not booted: {error}", kind="error")

    def boot_run(self, experiment_id, arm, index):
        """The experiment_boot tool: boot one approved run. Refuses anything a person has not
        approved for exactly this run."""
        if not isinstance(experiment_id, str) or not EXPERIMENT_RE.fullmatch(experiment_id):
            raise ExperimentError("no such experiment", 404)
        with self.lock:
            experiment = self._experiment(experiment_id)
            pending = experiment.get("pending")
            if not pending or pending.get("kind") != "boot" or pending.get("arm") != arm \
                    or pending.get("run") != index:
                raise ExperimentError(f"experiment {experiment_id} is not waiting to boot {arm} run {index}",
                                      409)
            if pending.get("stage") != "approved" or (pending.get("approval") or {}).get("decision") != "approved":
                raise ExperimentError(f"the boot of {arm} run {index} is {pending.get('stage')}; only a boot a "
                                      "person approved on the Hub page runs", 409)
            pending["stage"] = "executing"
            self._save()
            snapshot = copy(experiment)
        return self._execute_boot(snapshot, arm, index)

    def _power_action(self, server, state):
        """The power action that makes a host enter its next boot: never guessed from a transitional
        state (mirrors hub.py's boot_power_action for the virtual-media boot)."""
        if state == "off":
            return "on"
        if state == "on":
            return "reset"
        raise ExperimentError(f"cannot boot {server} safely: its power state is {state or 'unknown'}; "
                              "wait for it to settle and retry")

    def _save_boot(self, experiment_id, boot):
        with self.lock:
            experiment = self._experiment(experiment_id)
            pending = experiment.get("pending")
            if pending is not None:
                pending["boot"] = copy(boot)
                self._save()

    def _execute_boot(self, experiment, arm, index):
        """The composite boot: arm netboot, point the one-time boot at the network, power the machine
        into it. Every step is recorded; a failure part-way rolls back what can be rolled back and
        says exactly how far it got."""
        experiment_id = experiment["id"]
        server = experiment["server"]
        caller = {"name": "experiments (approved by "
                          + str((experiment["pending"].get("approval") or {}).get("by", "?")) + ")",
                  "access": "control"}
        target = (getattr(self.hub, "targets", None) or {}).get(server) or {}
        if not target_config.allows(target, "control"):
            reason = (f"booting needs access=control but {server} is configured with "
                      f"access={target.get('access')}")
            self._fail_boot(experiment_id, arm, index, "boot_failed", reason)
            raise ExperimentError(reason, 409)
        try:
            driver = self.hub.driver(server)
        except Exception as error:
            reason = f"the BMC driver could not be made: {error}"
            self._fail_boot(experiment_id, arm, index, "boot_failed", reason)
            raise ExperimentError(reason, 409) from error
        capabilities = driver.capabilities()
        missing = [name for name in ("power", "boot_device") if not capabilities.get(name)]
        if missing:
            reason = f"the {driver.family} driver cannot {', '.join(missing)}"
            self._fail_boot(experiment_id, arm, index, "boot_failed", reason)
            raise ExperimentError(reason, 409)
        boot = {"netboot_armed": False, "previous": None, "actions": {}, "rollback": {}}
        self._save_boot(experiment_id, boot)
        # Power is read once before changing anything: a transitional state stops before any write.
        try:
            self._power_action(server, driver.power_state())
        except Exception as error:
            self._fail_boot(experiment_id, arm, index, "boot_failed", str(error), boot=boot)
            raise ExperimentError(str(error), 409) from error
        # Abandon can arrive at any moment, so every write below first checks that this same
        # approved step is still the current one.
        approval = experiment["pending"].get("approval")

        def current():
            return self._boot_current(experiment_id, arm, index, approval)

        # 1. Arm the netboot menu, remembering what was selected before.
        failure = None
        with self.netboot_lock:
            try:
                previous = self.netboot.current()
                if current():
                    self.netboot.select(experiment["image"])
                    boot["netboot_armed"] = True
                    # Recorded even if the experiment was just abandoned: the rollback needs it.
                    boot["previous"] = self._arm_netboot_record(experiment_id, experiment["image"], previous)
                    boot["actions"]["netboot"] = {"ok": True, "image": experiment["image"],
                                                  "previous": boot["previous"]}
            except Exception as error:
                failure = error
        if failure is not None:
            boot["actions"]["netboot"] = {"ok": False, "error": str(failure)[:300]}
            self._save_boot(experiment_id, boot)
            reason = f"the netboot menu was not armed: {failure}"
            self._fail_boot(experiment_id, arm, index, "boot_failed", reason, boot=boot)
            raise ExperimentError(reason, 409) from failure
        self._save_boot(experiment_id, boot)
        # 2. The one-time network boot. A failure here still has time to put the menu back.
        if not current():
            self._stop_boot(experiment, arm, index, boot, caller)
        try:
            result, _ = self.hub.call("set_boot_device", {"server": server, "device": "pxe"}, caller=caller)
            boot["actions"]["boot_device"] = {"ok": True, "result": result}
        except Exception as error:
            boot["actions"]["boot_device"] = {"ok": False, "error": str(error)[:300]}
            self._rollback_boot(experiment, boot, caller)
            self._save_boot(experiment_id, boot)
            reason = f"the network boot was not armed: {error}"
            self._fail_boot(experiment_id, arm, index, "boot_failed", reason, boot=boot)
            raise ExperimentError(reason, 409) from error
        self._save_boot(experiment_id, boot)
        # 3. Power the machine into it, re-read first: it can have changed while the menu was armed.
        try:
            action = self._power_action(server, driver.power_state())
        except Exception as error:
            self._rollback_boot(experiment, boot, caller)
            self._save_boot(experiment_id, boot)
            self._fail_boot(experiment_id, arm, index, "boot_failed", str(error), boot=boot)
            raise ExperimentError(str(error), 409) from error
        # The last check, after the slow power read: only the call itself is left unguarded.
        if not current():
            self._stop_boot(experiment, arm, index, boot, caller)
        try:
            result, _ = self.hub.call("power", {"server": server, "action": action}, caller=caller)
            boot["actions"]["power"] = {"ok": True, "action": action, "result": result}
        except Exception as error:
            # A lost answer can mean the machine is resetting anyway. The menu is restored either
            # way: whatever boot happens next is honest about what it finds.
            boot["actions"]["power"] = {"ok": False, "action": action, "error": str(error)[:300]}
            self._rollback_boot(experiment, boot, caller, clear_override=False)
            self._save_boot(experiment_id, boot)
            reason = (f"the power action's answer was lost ({error}); the machine may still have "
                      "booted — check it before retrying")
            self._fail_boot(experiment_id, arm, index, "boot_failed", reason, boot=boot)
            raise ExperimentError(reason, 409) from error
        self._save_boot(experiment_id, boot)
        now = self.clock()
        deadline = now + self.boot_window_s + workload_seconds(WORKLOADS[experiment["workload"]]) \
            + self.report_slack_s
        with self.lock:
            experiment = self._experiment(experiment_id)
            pending = experiment.get("pending")
            booted = bool(pending) and pending.get("stage") == "executing"
            if booted:
                pending.update(stage="in-flight", booted_at=now, deadline=deadline)
                self._log(experiment, "booted", f"{arm} run {index} powered into the bench ({action})")
                self._save()
        if not booted:
            self.agents.record_alert(
                f"Experiment {experiment_id} was abandoned while its power action was being sent: {server} "
                f"was still powered ({action}); check it.", experiment.get("conversation"))
            raise ExperimentError("the experiment moved on while booting; the machine booted regardless", 409)
        self._audit("experiment_booted", caller["name"], experiment=experiment_id, arm=arm, run=index,
                    action=action)
        return {"experiment": experiment_id, "arm": arm, "run": index, "state": "in-flight",
                "power_action": action, "deadline": deadline, "deadline_in_s": int(deadline - now)}

    def _boot_current(self, experiment_id, arm, index, approval):
        """Whether the approved boot step being executed is still the experiment's current step."""
        with self.lock:
            experiment = self._experiment(experiment_id)
            pending = experiment.get("pending") or {}
            return (experiment["state"] not in FINAL_STATES and pending.get("kind") == "boot"
                    and pending.get("arm") == arm and pending.get("run") == index
                    and pending.get("stage") == "executing" and pending.get("approval") == approval)

    def _stop_boot(self, experiment, arm, index, boot, caller):
        """End a boot whose step is no longer current: undo what it wrote, send no power. Raises."""
        experiment_id = experiment["id"]
        self._rollback_boot(experiment, boot, caller)
        with self.lock:
            stored = self._experiment(experiment_id)
            for attempt in stored["attempts"]:
                if attempt.get("arm") == arm and attempt.get("index") == index and attempt["outcome"] == "abandoned":
                    attempt["boot"] = copy(boot)
            self._log(stored, "boot-stopped", f"{arm} run {index} stopped before power; rolled back")
            self._save()
        override = boot["rollback"].get("boot_device")
        if override and not override["ok"]:
            self.agents.record_alert(
                f"Experiment {experiment_id} was abandoned during its boot, but the one-time network boot on "
                f"{experiment['server']} could not be cleared ({override['error']}); check it.",
                experiment.get("conversation"))
        self._audit("experiment_boot_stopped", "experiments", ok=False, experiment=experiment_id, arm=arm,
                    run=index)
        raise ExperimentError("the experiment was abandoned during the boot; no power action was sent", 409)

    def _arm_netboot_record(self, experiment_id, image, previous):
        """Record what was armed; returns the selection to restore later. When the menu still held the
        image of an arming that was never restored (this experiment's or another's), that record's
        previous selection is inherited, so a bench image is never "restored" as the default."""
        with self.lock:
            experiment = self._experiment(experiment_id)
            for other in self.state["experiments"]:
                record = other.get("netboot")
                if record and record.get("active") and record.get("image") == previous:
                    previous = record.get("previous")
                    record["active"] = False
                    record["restored"] = {"ok": True, "superseded_by": experiment_id}
            experiment["netboot"] = {"image": image, "previous": previous, "armed_at": self.clock(),
                                     "active": True, "restored": None, "alerted": False}
            self._save()
        return previous

    def _rollback_boot(self, experiment, boot, caller, clear_override=True):
        """Undo what a failed boot changed, best-effort, every outcome reported. Restoring the netboot
        selection only ever makes the menu safer, so it is always tried."""
        if clear_override and boot.get("actions", {}).get("boot_device", {}).get("ok"):
            try:
                self.hub.call("set_boot_device", {"server": experiment["server"], "device": "none"},
                              caller={"name": "experiments", "access": "control"})
                boot["rollback"]["boot_device"] = {"ok": True}
            except Exception as error:
                boot["rollback"]["boot_device"] = {"ok": False, "error": str(error)[:300]}
        if boot.get("netboot_armed"):
            restored = self._restore_netboot(experiment["id"])
            boot["rollback"]["netboot"] = restored

    def _restore_netboot(self, experiment_id, retry=False):
        """Put the netboot selection back after a run's arming window: report arrival, abort, or the
        window passing. Best-effort, honest about every failure; never raises. Returns the record.

        A retry (a leftover arming, or one whose restore already failed) is late enough that someone
        may have chosen something else since: it writes only if the menu still holds this experiment's
        bench image and no experiment has armed it afterwards."""
        with self.netboot_lock:
            with self.lock:
                experiment = self._experiment(experiment_id)
                netboot = experiment.get("netboot")
                if not netboot or not netboot.get("active"):
                    return {"ok": True, "note": "nothing armed"}
                netboot = copy(netboot)
                retry = retry or (netboot.get("restored") or {}).get("ok") is False
                armed_since = any((other.get("netboot") or {}).get("armed_at", 0) > netboot.get("armed_at", 0)
                                  for other in self.state["experiments"])
            try:
                if retry and armed_since:
                    record = {"ok": True, "left_alone": True,
                              "note": "another experiment armed the menu since, so it was not changed"}
                elif retry and self.netboot.current() != netboot["image"]:
                    record = {"ok": True, "left_alone": True,
                              "note": "the menu no longer held this experiment's bench image, so it was not changed"}
                elif netboot.get("previous"):
                    self.netboot.select(netboot["previous"])
                    record = {"ok": True, "selection": netboot["previous"]}
                else:
                    # No previous selection: restoring means clearing back to the local-disk default,
                    # not reselecting anything.
                    self.netboot.clear()
                    record = {"ok": True, "selection": None, "cleared": True}
            except Exception as error:
                record = {"ok": False, "error": str(error)[:300]}
            with self.lock:
                experiment = self._experiment(experiment_id)
                current_record = experiment.get("netboot")
                alert = False
                if current_record and current_record.get("active") \
                        and current_record.get("armed_at") == netboot.get("armed_at"):
                    current_record["restored"] = record
                    if record["ok"]:
                        current_record["active"] = False
                    elif not current_record.get("alerted"):
                        current_record["alerted"] = alert = True
                    self._save()
        if alert:
            self.agents.record_alert(
                f"Experiment {experiment_id}: the netboot menu may still default to the bench image "
                f"{netboot['image']} ({record['error']}); anything netbooting would get the bench. The hub "
                "keeps retrying; you can also select another image or clear the selection in the console.")
        return record

    def _fail_boot(self, experiment_id, arm, index, outcome, reason, approval=None, boot=None):
        with self.lock:
            experiment = self._experiment(experiment_id)
            pending = experiment.get("pending") or {}
            attempt = {"at": self.clock(), "arm": arm, "index": index, "outcome": outcome, "reason": reason,
                       "evidence": None, "boot": boot if boot is not None else pending.get("boot")}
            if approval is not None:
                attempt["approval"] = approval
            experiment["attempts"].append(attempt)
            experiment["attempts"] = experiment["attempts"][-MAX_ATTEMPTS:]
            experiment["pending"] = None
            experiment["awaiting_person"] = True
            experiment["detail"] = reason + " Use retry to try again, or abandon the experiment."
            self._log(experiment, f"run-{outcome}", reason)
            self._save()
            conversation = pending.get("conversation")
        if conversation:
            self.agents.close_proposal(conversation, reason)
        self._audit("experiment_run", "experiments", ok=False, experiment=experiment_id, arm=arm,
                    run=index, outcome=outcome, reason=reason[:200])

    def _close_attempt(self, experiment, outcome, reason):
        """Restart reconciliation of a dropped pending step, inside _load."""
        pending = experiment.get("pending") or {}
        experiment["attempts"].append({"at": self.clock(), "arm": pending.get("arm"),
                                       "index": pending.get("run"), "outcome": outcome, "reason": reason,
                                       "evidence": None, "boot": pending.get("boot")})
        experiment["attempts"] = experiment["attempts"][-MAX_ATTEMPTS:]
        experiment["pending"] = None
        experiment["awaiting_person"] = True
        experiment["detail"] = reason + " Use retry to try again, or abandon the experiment."
        self._log(experiment, f"run-{outcome}", reason)

    # The change gate ---------------------------------------------------------------------------------

    def _propose_change(self, experiment_id):
        with self.lock:
            experiment = self._experiment(experiment_id)
            if experiment.get("pending") is not None or experiment["state"] != "awaiting-change":
                return
            experiment["pending"] = {"kind": "change", "stage": "awaiting_approval", "conversation": None,
                                     "approval": None, "created_at": self.clock()}
            self._save()
            snapshot = copy(experiment)
        title = f"Experiment {experiment_id} ({snapshot['server']}): the change is in effect"
        conversation = self.agents.open_proposal(
            title, self._change_text(snapshot),
            {"name": "experiment_apply_change", "arguments": {"experiment": experiment_id}},
            lambda approved, user, _conversation: self.decided_change(experiment_id, approved, user),
            kind="experiment")
        with self.lock:
            experiment = self._experiment(experiment_id)
            pending = experiment.get("pending")
            if pending and pending.get("kind") == "change" and pending.get("stage") == "awaiting_approval":
                pending["conversation"] = conversation.id
                if not experiment.get("conversation"):
                    experiment["conversation"] = conversation.id
                self._save()
        self._audit("experiment_proposal", "experiments", experiment=experiment_id, step="change")

    def _change_text(self, experiment):
        change = experiment["change"]
        if change["kind"] in ("bios-plan", "thermal-plan"):
            what = (f"the {change['kind'].replace('-', ' ')} {change['plan']}"
                    + (f" — {change['description']}" if change.get("description") else ""))
            how = ("Apply it through its own page now; the plan machinery asks its own approval there "
                   "and the experiment never mutates anything itself.")
        else:
            what = change.get("description") or "the described change"
            how = "Apply it now; the experiment never mutates anything itself."
        return (
            f"Server: {describe_machine(experiment['machine'])}\n\n"
            f"Experiment {experiment['id']}: the baseline arm is complete. The change under test is "
            f"{what}.\n\n"
            f"{how}\n\n"
            "Approving records your confirmation that the change is in effect and checks that the "
            "machine is still the one the experiment was created on; then the batch runs are proposed "
            "one at a time, each boot its own approval. Declining leaves the experiment waiting — use "
            "abandon if the measurement should stop here.")

    def _clear_change_pending(self, experiment_id, detail, event, close_text=None):
        conversation = None
        with self.lock:
            experiment = self._experiment(experiment_id)
            pending = experiment.get("pending")
            if not pending or pending.get("kind") != "change":
                return None
            conversation = pending.get("conversation")
            experiment["pending"] = None
            experiment["awaiting_person"] = True
            experiment["detail"] = detail
            self._log(experiment, event, detail)
            self._save()
        if conversation and close_text:
            self.agents.close_proposal(conversation, close_text)
        return conversation

    def decided_change(self, experiment_id, approved, user):
        with self.lock:
            experiment = self._experiment(experiment_id)
            pending = experiment.get("pending")
            if not pending or pending.get("kind") != "change" or pending.get("stage") != "awaiting_approval":
                return
            snapshot = copy(experiment)
        now = self.clock()
        approval = {"decision": "approved" if approved else "declined", "by": user, "at": now}
        if not approved:
            self._clear_change_pending(
                experiment_id,
                f"{user} declined the change confirmation; the experiment is still waiting for the "
                "change. Use retry to ask again, or abandon it.",
                "change-declined", f"{user} declined; the experiment keeps waiting.")
            return
        if now - snapshot["pending"]["created_at"] > self.approval_ttl:
            self._clear_change_pending(
                experiment_id, "The change confirmation expired unanswered; use retry to ask again.",
                "change-expired", "This confirmation had expired; nothing was done.")
            self._note(snapshot, "This confirmation had expired, so nothing was done.", kind="error")
            return
        with self.lock:
            experiment = self._experiment(experiment_id)
            pending = experiment.get("pending")
            if not pending or pending.get("kind") != "change":
                return
            pending["stage"] = "approved"
            pending["approval"] = approval
            self._save()
        self._note(snapshot, f"Approved by {user}. Checking the machine, then the batch arm begins.")
        try:
            self.hub.call("experiment_apply_change", {"experiment": experiment_id},
                          caller={"name": f"experiments (approved by {user})", "access": "control"})
        except Exception as error:
            # apply_change records its own outcomes once it has started; this is the early refusal.
            with self.lock:
                experiment = self._experiment(experiment_id)
                pending = experiment.get("pending")
                early = pending is not None and pending.get("kind") == "change" \
                    and pending.get("stage") == "approved" and experiment["state"] == "awaiting-change"
            if early:
                self._clear_change_pending(
                    experiment_id,
                    f"The change could not be confirmed ({str(error)[:200]}); use retry to ask again.",
                    "change-failed")
                self._note(snapshot, f"The change could not be confirmed: {error}", kind="error")

    def apply_change(self, experiment_id):
        """The experiment_apply_change tool: record the person's confirmation and re-check the
        machine's identity. Never mutates the server."""
        if not isinstance(experiment_id, str) or not EXPERIMENT_RE.fullmatch(experiment_id):
            raise ExperimentError("no such experiment", 404)
        with self.lock:
            experiment = self._experiment(experiment_id)
            pending = experiment.get("pending")
            if experiment["state"] != "awaiting-change" or not pending or pending.get("kind") != "change":
                raise ExperimentError(f"experiment {experiment_id} is not waiting for its change", 409)
            if pending.get("stage") != "approved" or (pending.get("approval") or {}).get("decision") != "approved":
                raise ExperimentError("only a change confirmation a person approved on the Hub page applies",
                                      409)
            snapshot = copy(experiment)
        machine = self.machine()
        if not same_machine(snapshot.get("machine"), machine):
            detail = (f"The machine is no longer the one the experiment was created on "
                      f"({describe_machine(snapshot.get('machine'))} then, {describe_machine(machine)} "
                      "now); the measurement would not be about one machine, so the experiment is abandoned.")
            with self.lock:
                experiment = self._experiment(experiment_id)
                experiment["pending"] = None
                experiment["state"] = "abandoned"
                experiment["detail"] = detail
                self._log(experiment, "abandoned", detail)
                self._save()
            self._audit("experiment_abandoned", "experiments", ok=False, experiment=experiment_id,
                        reason="identity-mismatch")
            raise ExperimentError(detail, 409)
        by = (snapshot["pending"].get("approval") or {}).get("by")
        with self.lock:
            experiment = self._experiment(experiment_id)
            pending = experiment.get("pending")
            if not pending or pending.get("kind") != "change":
                raise ExperimentError("the experiment moved on", 409)
            experiment["pending"] = None
            experiment["state"] = "collecting-batch"
            experiment["change"]["confirmed"] = {"by": by, "at": (pending.get("approval") or {}).get("at"),
                                                 "machine": copy(machine)}
            experiment["detail"] = None
            self._log(experiment, "change-confirmed", f"{by} confirmed the change is in effect")
            self._save()
        self._audit("experiment_change", "experiments", experiment=experiment_id,
                    kind=experiment["change"]["kind"], by=by)
        self._note(snapshot, "The change is confirmed in effect. The batch arm's first boot is proposed now.")
        self._advance(experiment_id)
        return {"experiment": experiment_id, "state": "collecting-batch", "confirmed": by}

    # In-flight runs: reports, deadlines, staleness, disarm --------------------------------------------

    def _matching_report(self, experiment, since, until):
        """The first unconsumed store record for this run, or None. Correlation is the machine_id slug,
        the workload and a receive time inside the run's window; a record once consumed never counts
        again, and anything outside the window is some other run's (or noise)."""
        try:
            records = self.reports.reports()
        except ExperimentError:
            return None
        consumed = set(experiment.get("consumed") or [])
        matches = []
        for record in records:
            if record.get("machine_id") != experiment["target_id"] \
                    or record.get("workload") != experiment["workload"]:
                continue
            key = record.get("recorded_at")
            received = parse_iso(key)
            if received is None or key in consumed or not since < received <= until:
                continue
            matches.append((received, key, record))
        if not matches:
            return None
        matches.sort()
        return matches[0]

    def _finish_run(self, experiment_id, key, record):
        """Assemble the run whose report arrived, keep it honestly, and advance the machine."""
        with self.lock:
            experiment = self._experiment(experiment_id)
            pending = experiment.get("pending")
            if not pending or pending.get("kind") != "boot" or pending.get("stage") != "in-flight":
                return
            snapshot = copy(experiment)
        machine, identity_error = None, None
        try:
            machine = self.machine()
        except ExperimentError as error:
            identity_error = str(error)
        if machine is not None and not same_machine(snapshot.get("machine"), machine):
            identity_error = (f"the machine now resolves to {describe_machine(machine)}, not the one the "
                              "experiment was created on")
        samples, telemetry_error = [], None
        try:
            samples = self.telemetry.samples()
        except ExperimentError as error:
            telemetry_error = str(error)
        arm, index = snapshot["pending"]["arm"], snapshot["pending"]["run"]
        if identity_error is not None:
            run, outcome = None, "identity_mismatch"
            reason = f"the run's machine identity could not be confirmed: {identity_error}"
        elif telemetry_error is not None:
            run, outcome = None, "invalid"
            reason = f"the run's telemetry could not be read: {telemetry_error}"
        else:
            run, problems = assemble_run(record, samples, snapshot["machine"], snapshot["workload"])
            outcome = "invalid" if problems else "assembled"
            reason = run.get("reason")
        measured = False
        with self.lock:
            experiment = self._experiment(experiment_id)
            pending = experiment.get("pending")
            if not pending or pending.get("arm") != arm or pending.get("run") != index \
                    or pending.get("stage") != "in-flight":
                return
            experiment.setdefault("consumed", []).append(key)
            experiment["consumed"] = experiment["consumed"][-100:]
            experiment["pending"] = None
            if run is not None and outcome == "assembled" and run.get("outcome") == "completed":
                experiment["arms"][arm].append(run)
                measured = True
                experiment["detail"] = None
                self._log(experiment, "run-measured", f"{arm} run {index} completed and validated")
                if run.get("clock", {}).get("corrected"):
                    self._log(experiment, "clock-corrected",
                              f"the target's clock was off by {run['clock'].get('offset_s')} s; the "
                              "monotonic-anchored windows are used")
            else:
                if run is not None and outcome == "assembled":
                    # A validly assembled but interrupted run: legitimate partial evidence, never a measurement.
                    outcome = "aborted"
                    reason = reason or "the bench reported an interrupted run"
                experiment["attempts"].append({"at": self.clock(), "arm": arm, "index": index,
                                               "outcome": outcome, "reason": reason, "evidence": run,
                                               "boot": pending.get("boot")})
                experiment["attempts"] = experiment["attempts"][-MAX_ATTEMPTS:]
                experiment["awaiting_person"] = True
                experiment["detail"] = (reason or "the run is not a measurement") + \
                    " Use retry to try again, or abandon the experiment."
                self._log(experiment, f"run-{outcome}", reason or outcome)
            self._save()
        self._audit("experiment_run", "experiments", ok=measured, experiment=experiment_id, arm=arm,
                    run=index, outcome=run.get("outcome") if run else outcome,
                    corrected=bool((run or {}).get("clock", {}).get("corrected")))
        self._restore_netboot(experiment_id)
        self._advance(experiment_id)

    # POST-failure protection (EXP07a) -------------------------------------------------------------

    def _record_post_probe(self, experiment_id, arm, index, observation, now):
        """Remember one uncertain probe and back off. An uncertain probe changes no outcome."""
        with self.lock:
            experiment = self._experiment(experiment_id)
            pending = experiment.get("pending") or {}
            if pending.get("kind") != "boot" or pending.get("stage") != "in-flight" \
                    or pending.get("arm") != arm or pending.get("run") != index:
                return
            probe = dict(pending.get("post_failure_probe") or {})
            probe["next_at"] = now + POST_FAILURE_PROBE_INTERVAL_S
            observations = list(probe.get("observations") or [])
            observations.append(observation)
            probe["observations"] = observations[-12:]
            pending["post_failure_probe"] = probe
            self._save()

    def _probe_post_failure(self, experiment_id):
        """Read the screen during the high-risk batch boot of a BIOS-plan experiment. Returns True
        only when the reading crossed the conservative failure gate and the incident was handled.

        This deliberately probes only the batch arm of a BIOS-plan experiment: before the change,
        or without a structured plan to roll back, the same screen is operational evidence for a
        person but is not a rollback trigger. Every read failure or ambiguous answer is recorded
        as uncertainty and leaves the ordinary report/deadline path in charge."""
        with self.lock:
            experiment = self._experiment(experiment_id)
            pending = experiment.get("pending") or {}
            change = experiment.get("change") or {}
            if pending.get("kind") != "boot" or pending.get("stage") != "in-flight" \
                    or pending.get("arm") != "batch" or change.get("kind") != "bios-plan" \
                    or not change.get("plan"):
                return False
            now = self.clock()
            booted_at = pending.get("booted_at") or now
            probe = pending.get("post_failure_probe") or {}
            next_at = probe.get("next_at", booted_at + POST_FAILURE_PROBE_DELAY_S)
            if now < next_at:
                return False
            arm, index, server = pending["arm"], pending["run"], experiment["server"]
        reader = getattr(self.hub, "screen_reader", None)
        if reader is None:
            return False
        driver = None
        try:
            driver = self.hub.driver(server)
        except Exception:
            driver = None       # the reader may still have the hub capture path; failure is uncertainty
        reading, error = None, None
        try:
            reading = reader.read(server, driver=driver)
        except Exception as exc:  # screen reading must never break the experiment poller
            error = exc
        now = self.clock()
        evidence = post_failure_evidence(reading)
        if evidence is not None:
            self._post_failure_incident(experiment_id, arm, index, evidence)
            return True
        observation = {"at": now, "result": "uncertain"}
        if error is not None:
            observation.update(kind="read_failed", reason=str(error)[:200])
        elif isinstance(reading, dict):
            confidence = reading.get("confidence")
            if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) \
                    or not math.isfinite(confidence):
                confidence = None
            observation.update(kind="reading",
                               state=(str(reading.get("state"))[:64]
                                      if reading.get("state") is not None else None),
                               confidence=confidence,
                               method=(str(reading.get("method"))[:64]
                                       if reading.get("method") is not None else None),
                               stale=bool(reading.get("stale")), rate_limited=bool(reading.get("rate_limited")))
        else:
            observation.update(kind="no_reading")
        self._record_post_probe(experiment_id, arm, index, observation, now)
        return False

    def _post_failure_incident(self, experiment_id, arm, index, evidence):
        """End the dead batch run as a boot-failure incident and propose the BIOS plan's rollback.

        The rollback is the BIOS optimizer's ordinary plan: proposing it is automatic because it
        mutates nothing; applying it still requires its own explicit approval, reset and verify.
        The experiment itself is abandoned because the failed boot is not a measurement and the
        machine's firmware state must be recovered before any new experiment can mean anything."""
        now = self.clock()
        with self.lock:
            experiment = self._experiment(experiment_id)
            pending = experiment.get("pending") or {}
            if pending.get("kind") != "boot" or pending.get("stage") != "in-flight" \
                    or pending.get("arm") != arm or pending.get("run") != index:
                return
            plan_id = (experiment.get("change") or {}).get("plan")
            experiment["attempts"].append({"at": now, "arm": arm, "index": index,
                                           "outcome": "post_failure",
                                           "reason": "a confident screen reading showed a firmware POST error",
                                           "evidence": copy(evidence), "boot": pending.get("boot")})
            experiment["attempts"] = experiment["attempts"][-MAX_ATTEMPTS:]
            experiment["pending"] = None
            experiment["state"] = "abandoned"
            experiment["rollback"] = {"rollback_of": plan_id, "state": "needed", "plan": None,
                                      "approval_required": True, "requested_at": now,
                                      "detail": "A BIOS rollback is needed; preparing its proposal."}
            experiment["detail"] = ("A confident screen reading showed a firmware POST error after the BIOS "
                                    "change batch. The measurement is abandoned as a boot-failure incident; "
                                    "preparing the BIOS rollback proposal.")
            self._log(experiment, "post-failure", "confident POST-error screen reading; preparing rollback")
            self._save()
            server = experiment["server"]
        self._restore_netboot(experiment_id)

        rollback_plan, rollback_error = None, None
        optimizer = getattr(self.hub, "bios", None)
        if optimizer is None or not hasattr(optimizer, "rollback"):
            rollback_error = "the BIOS optimizer is not available"
        else:
            try:
                rollback_plan = optimizer.rollback(plan_id, "experiments", assume_applied=True)
            except Exception as error:
                rollback_error = str(error)[:300]

        blocked = rollback_plan is not None and rollback_plan.get("state") == "blocked"
        if blocked:
            rollback_error = str(rollback_plan.get("detail") or "the BIOS rollback plan is blocked")[:300]
        proposed = rollback_plan is not None and not blocked

        now = self.clock()
        with self.lock:
            experiment = self._experiment(experiment_id)
            rollback = experiment.get("rollback") or {}
            if proposed:
                rollback.update({"plan": rollback_plan.get("id"), "state": "proposed",
                                 "plan_state": rollback_plan.get("state"), "proposed_at": now, "error": None,
                                 "detail": ("The BIOS rollback plan is proposed, not yet applied: it still "
                                            "needs its own approval, reset and verification.")})
                detail = (f"A confident screen reading showed a firmware POST error after BIOS plan {plan_id}. "
                          f"The measurement is abandoned as a boot-failure incident. Rollback plan "
                          f"{rollback_plan.get('id')} is proposed, not yet applied; approve, apply, reset and "
                          "verify it through the BIOS plan machinery before starting a new experiment.")
                event = "rollback-proposed"
            elif rollback_plan is not None:
                rollback.update({"plan": rollback_plan.get("id"), "state": "blocked",
                                 "plan_state": rollback_plan.get("state"), "error": rollback_error,
                                 "detail": "The BIOS rollback plan is blocked; use the BIOS page manually."})
                detail = (f"A confident screen reading showed a firmware POST error after BIOS plan {plan_id}. "
                          f"The measurement is abandoned as a boot-failure incident, but the rollback plan "
                          f"is blocked ({rollback_error}); use the BIOS page to roll back before powering again.")
                event = "rollback-proposal-blocked"
            else:
                rollback.update({"plan": None, "state": "proposal_failed", "error": rollback_error,
                                 "detail": "The automatic rollback proposal failed; use the BIOS page manually."})
                detail = (f"A confident screen reading showed a firmware POST error after BIOS plan {plan_id}. "
                          f"The measurement is abandoned as a boot-failure incident, but the rollback proposal "
                          f"failed ({rollback_error}); use the BIOS page to roll back before powering again.")
                event = "rollback-proposal-failed"
            experiment["rollback"] = rollback
            experiment["detail"] = detail
            self._log(experiment, event, detail)
            self._save()
            conversation = experiment.get("conversation")
        self._audit("experiment_post_failure", "experiments", ok=proposed,
                    experiment=experiment_id, arm=arm, run=index, plan=plan_id,
                    rollback=(rollback_plan or {}).get("id") if rollback_plan else None)
        outcome = (f"rollback plan {(rollback_plan or {}).get('id')} is proposed and still needs approval."
                   if proposed else
                   f"the rollback plan is blocked ({rollback_error})." if rollback_plan is not None else
                   f"the automatic rollback proposal failed ({rollback_error}).")
        self.agents.record_alert(
            f"Experiment {experiment_id}: POST failure after BIOS plan {plan_id} on {server}; " + outcome,
            conversation)

    def _abort_in_flight(self, experiment_id, outcome, reason):
        with self.lock:
            experiment = self._experiment(experiment_id)
            pending = experiment.get("pending")
            if not pending or pending.get("kind") != "boot" or pending.get("stage") != "in-flight":
                return
            arm, index = pending["arm"], pending["run"]
            experiment["attempts"].append({"at": self.clock(), "arm": arm, "index": index, "outcome": outcome,
                                           "reason": reason, "evidence": None, "boot": pending.get("boot")})
            experiment["attempts"] = experiment["attempts"][-MAX_ATTEMPTS:]
            experiment["pending"] = None
            experiment["awaiting_person"] = True
            experiment["detail"] = reason + " Use retry to try again, or abandon the experiment."
            self._log(experiment, f"run-{outcome}", reason)
            self._save()
            snapshot = copy(experiment)
        self._audit("experiment_run", "experiments", ok=False, experiment=experiment_id, arm=arm, run=index,
                    outcome=outcome, reason=reason[:200])
        self._note(snapshot, reason, kind="error")
        self._restore_netboot(experiment_id)

    def _poll_experiment(self, experiment_id):
        with self.lock:
            snapshot = copy(self._experiment(experiment_id))
        pending = snapshot.get("pending") or {}
        now = self.clock()
        if pending.get("kind") == "boot" and pending.get("stage") == "in-flight":
            booted_at = pending.get("booted_at") or now
            deadline = pending.get("deadline") or now
            match = self._matching_report(snapshot, booted_at, deadline)
            if match is not None:
                self._finish_run(experiment_id, match[1], match[2])
                return
            if now > deadline:
                waited = int(now - booted_at)
                self._abort_in_flight(experiment_id, "report_missing",
                                      f"the bench report never arrived within {waited} s of the boot; "
                                      "the run is aborted (the machine may still be sitting in the bench "
                                      "image — check it)")
                return
            fresh, why = self._telemetry_fresh()
            if not fresh:
                self._abort_in_flight(experiment_id, "telemetry_stale",
                                      f"telemetry went stale mid-run ({why}); the partial measurement is "
                                      "not evidence, so the run is aborted")
                return
            if self._probe_post_failure(experiment_id):
                return
        # Disarm whenever no boot still needs the menu: the boot window of an in-flight run has
        # passed, or the run ended (aborted, interrupted, failed) with the menu still armed.
        netboot = snapshot.get("netboot") or {}
        if netboot.get("active") and pending.get("stage") not in ("approved", "executing"):
            armed_at = netboot.get("armed_at") or 0
            in_window = pending.get("kind") == "boot" and pending.get("stage") == "in-flight" \
                and now < armed_at + self.boot_window_s
            if not in_window:
                # With no boot pending, this is an arming some earlier step left behind.
                self._restore_netboot(experiment_id, retry=pending.get("kind") != "boot")
        if not snapshot.get("pending") and snapshot["state"] not in FINAL_STATES:
            self._advance(experiment_id)

    # Expiry, polling -----------------------------------------------------------------------------------

    def _expire(self):
        now = self.clock()
        closing = []
        with self.lock:
            changed = False
            for experiment in self.state["experiments"]:
                pending = experiment.get("pending")
                if not isinstance(pending, dict) or pending.get("stage") != "awaiting_approval" \
                        or now - pending.get("created_at", now) <= self.approval_ttl:
                    continue
                if pending.get("kind") == "boot":
                    arm, index = pending.get("arm"), pending.get("run")
                    experiment["attempts"].append({"at": now, "arm": arm, "index": index, "outcome": "expired",
                                                   "reason": f"Nobody decided within {self.approval_ttl // 60} "
                                                   "min; the run never booted.",
                                                   "evidence": None, "boot": pending.get("boot")})
                    experiment["attempts"] = experiment["attempts"][-MAX_ATTEMPTS:]
                    experiment["detail"] = "The boot proposal expired unanswered; use retry to propose it again."
                    self._log(experiment, "run-expired", "nobody decided in time")
                else:
                    experiment["detail"] = ("The change confirmation expired unanswered; use retry to ask "
                                            "again, or abandon the experiment.")
                    self._log(experiment, "change-expired", "nobody decided in time")
                conversation = pending.get("conversation")
                experiment["pending"] = None
                experiment["awaiting_person"] = True
                if conversation:
                    closing.append(conversation)
                changed = True
            if changed:
                self._save()
        for conversation in closing:
            self.agents.close_proposal(conversation, "This experiment step expired; nothing was done.")

    def poll_once(self):
        self._expire()
        with self.lock:
            ids = [item["id"] for item in self.state["experiments"] if item["state"] not in FINAL_STATES]
            # A finished experiment can still own the menu: its restore failed, or the hub restarted.
            leftover = [item["id"] for item in self.state["experiments"]
                        if item["state"] in FINAL_STATES and (item.get("netboot") or {}).get("active")]
        for experiment_id in leftover:
            self._restore_netboot(experiment_id, retry=True)
        for experiment_id in ids:
            try:
                self._poll_experiment(experiment_id)
            except ExperimentError as error:
                print(f"kvm-hub: experiment {experiment_id} poll waits: {error}", file=sys.stderr, flush=True)
        return ids

    def poll_forever(self, interval=30):
        while not self._stop.is_set():
            try:
                self.poll_once()
            except Exception as error:  # never let the poller die
                print(f"experiments: {error}", file=sys.stderr, flush=True)
            self._stop.wait(interval)

    def stop(self):
        self._stop.set()

    # Person-driven actions --------------------------------------------------------------------------------

    def retry(self, experiment_id, actor):
        """Ask the current step again after a decline, an expiry or a failure. Never actuates itself."""
        self._expire()
        with self.lock:
            experiment = self._experiment(experiment_id)
            if experiment["state"] in FINAL_STATES:
                raise ExperimentError(f"experiment {experiment_id} is {experiment['state']}; there is "
                                      "nothing to retry", 409)
            if experiment.get("pending") is not None:
                raise ExperimentError("the experiment is already waiting for a decision or a report", 409)
            if experiment["state"] not in ("proposed", "collecting-baseline", "collecting-batch",
                                           "awaiting-change"):
                raise ExperimentError(f"experiment {experiment_id} is {experiment['state']}; there is "
                                      "nothing to retry", 409)
            experiment["awaiting_person"] = False   # the person's decision to try again un-parks it
            self._log(experiment, "retry", f"{actor} asked the step again")
            self._save()
        self._audit("experiment_retry", actor, experiment=experiment_id)
        self._advance(experiment_id)
        return self.get(experiment_id)

    def decide(self, experiment_id, decision, actor):
        """The person's keep/revert/inconclusive decision of a measured experiment: a record of the
        outcome, honestly labelled — never itself a mutation."""
        decisions = {"keep": "kept", "revert": "reverted", "inconclusive": "inconclusive"}
        if decision not in decisions:
            raise ExperimentError("decision must be keep, revert or inconclusive")
        self._expire()
        with self.lock:
            experiment = self._experiment(experiment_id)
            if experiment["state"] != "awaiting-decision":
                raise ExperimentError(f"experiment {experiment_id} is {experiment['state']}; there is no "
                                      "decision to make", 409)
            experiment["decision"] = {"decision": decision, "by": actor, "at": self.clock()}
            experiment["state"] = decisions[decision]
            if decision == "revert":
                experiment["detail"] = ("Recorded as reverted. The rollback itself is the change's own "
                                        "machinery (a BIOS or fan-tuning rollback plan, which asks its own "
                                        "approval); this record is the experiment's decision, not proof "
                                        "the rollback happened.")
            elif decision == "keep":
                experiment["detail"] = "Recorded as kept: the change stays."
            else:
                experiment["detail"] = ("Recorded as inconclusive: the measurement did not separate the "
                                        "change from the noise. Starting a follow-up experiment with more "
                                        "runs per arm is the honest next step.")
            self._log(experiment, "decision", f"{actor} decided {decision}")
            self._save()
        self._audit("experiment_decision", actor, experiment=experiment_id, decision=decision)
        return self.get(experiment_id)

    def abandon(self, experiment_id, actor, reason=None):
        self._expire()
        with self.lock:
            experiment = self._experiment(experiment_id)
            if experiment["state"] in FINAL_STATES:
                raise ExperimentError(f"experiment {experiment_id} is already {experiment['state']}", 409)
            pending = experiment.get("pending") or {}
            conversation = pending.get("conversation")
            if pending.get("kind") == "boot" and pending.get("arm"):
                experiment["attempts"].append({"at": self.clock(), "arm": pending.get("arm"),
                                               "index": pending.get("run"), "outcome": "abandoned",
                                               "reason": f"{actor} abandoned the experiment",
                                               "evidence": None, "boot": pending.get("boot")})
                experiment["attempts"] = experiment["attempts"][-MAX_ATTEMPTS:]
            experiment["pending"] = None
            experiment["state"] = "abandoned"
            experiment["detail"] = (str(reason).strip()[:300] if reason else "") or f"Abandoned by {actor}."
            self._log(experiment, "abandoned", experiment["detail"])
            self._save()
        if conversation:
            self.agents.close_proposal(conversation, f"{actor} abandoned the experiment; nothing more runs.")
        self._audit("experiment_abandon", actor, experiment=experiment_id)
        self._restore_netboot(experiment_id)
        return self.get(experiment_id)

    # Comparing ------------------------------------------------------------------------------------------------

    def _compare(self, experiment_id):
        with self.lock:
            experiment = self._experiment(experiment_id)
            if experiment["state"] != "comparing":
                return
            snapshot = copy(experiment)
        result = domain.compare_experiment(snapshot)
        with self.lock:
            experiment = self._experiment(experiment_id)
            if experiment["state"] != "comparing":
                return
            experiment["comparison"] = result["comparison"]
            experiment["summary"] = result["summary"]
            experiment["problems"] = result["problems"]
            experiment["state"] = "awaiting-decision"
            verdict = result["summary"]["result"]
            experiment["detail"] = (
                f"The comparison is ready: {verdict}. Decide keep, revert or inconclusive."
                + (" Note: the experiment record has validation problems — read them before acting on "
                   "any verdict." if result["problems"] else ""))
            self._log(experiment, "compared", f"comparison ready: {verdict}")
            self._save()
            snapshot = copy(experiment)
        self._audit("experiment_compare", "experiments", experiment=experiment_id, verdict=verdict,
                    problems=len(result["problems"]))
        summary = result["summary"]
        self._note(snapshot,
                   f"Experiment {experiment_id}: the comparison is ready — {verdict}.\n"
                   f"improvements {summary['improvements']}, regressions {summary['regressions']}, "
                   f"inconclusive {summary['inconclusive']}, no-data {summary['no_data']}.\n"
                   "Decide keep, revert or inconclusive on the experiment page.")

    # Reading -----------------------------------------------------------------------------------------------------

    def status(self):
        self._expire()
        # Which server experiments would bind to, for the UI's propose form. Best-effort: the
        # sidecar can be down, and the list still answers honestly without it.
        try:
            watches = self.machine()
        except ExperimentError:
            watches = None
        with self.lock:
            return {"experiments": copy(self.state["experiments"][-20:][::-1]),
                    "approval_ttl_s": self.approval_ttl, "watches": watches}

    def get(self, experiment_id):
        self._expire()
        with self.lock:
            return copy(self._experiment(experiment_id))

    # HTTP ---------------------------------------------------------------------------------------------------------

    def route(self, method, path, read_json, user, role):
        """Answer /hub/api/<path> for paths under experiments; returns (status, payload)."""
        rank = ROLE_RANK.get(role, -1)

        def need(wanted):
            if rank < ROLE_RANK[wanted]:
                raise ExperimentError(f"{wanted} role required", 403)

        try:
            if path == "experiments" and method == "GET":
                return 200, dict(self.status(), role=role)
            if path == "experiments" and method == "POST":
                need("operator")
                body = read_json()
                experiment = self.create(body.get("server"), body.get("workload"), body.get("image") or "",
                                         change=body.get("change"),
                                         runs_per_arm=body.get("runs_per_arm", 1),
                                         note=body.get("note"), target_id=body.get("target_id"), actor=user)
                return 201, {"experiment": experiment}
            match = re.fullmatch(r"experiments/(x[0-9a-f]{8,24})(?:/(retry|decide|abandon))?", path)
            if match:
                experiment_id, action = match.groups()
                if action is None and method == "GET":
                    return 200, {"experiment": self.get(experiment_id)}
                if action and method == "POST":
                    need("operator")
                    if action == "retry":
                        return 200, {"experiment": self.retry(experiment_id, user)}
                    if action == "decide":
                        return 200, {"experiment": self.decide(experiment_id, read_json().get("decision"), user)}
                    return 200, {"experiment": self.abandon(experiment_id, user,
                                                            reason=read_json().get("reason"))}
            return 404, {"error": "not found"}
        except ExperimentError as error:
            return error.status, {"error": str(error)}
