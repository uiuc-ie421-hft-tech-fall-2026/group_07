"""Experiment run orchestration (EXP03, issue #49): the state machine end to end against fakes.

The sidecar is the real kvm-bmc HTTP handler on loopback with the real fan controller fed sensor
snapshots on a shared fake clock (so /identity and the new /thermal-samples are exercised for
real); approvals go through the real AgentHost; power, boot-device and the netboot menu are
fakes that record everything. Nothing here touches a machine: the whole point of the slice is
that every machine-touching step is a proposal a person approves, and these tests prove the
orchestrator cannot actuate anything without one.
"""

from http.server import ThreadingHTTPServer
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/kvm-bmc"))
sys.path.insert(0, str(ROOT / "services/kvm-mcp"))
sys.path.insert(0, str(ROOT / "services/kvm-hub"))

import fans  # noqa: E402
import agent as hosted  # noqa: E402
import server as mcp  # noqa: E402
import experiment as domain  # noqa: E402
import experiment_orchestrator as orchestration  # noqa: E402
import bios_optimize  # noqa: E402

spec = importlib.util.spec_from_file_location("bmc_sidecar_for_experiments", ROOT / "services/kvm-bmc/main.py")
sidecar_main = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sidecar_main)

START = 1_800_000_000.0
X9 = {"bmc": {"manufacturer": "Supermicro", "guid": "a9a9a9a9-0000-4000-8000-000000000009"},
      "fru": {"Board Mfg": "Supermicro", "Board Product": "X9DRi-LN4+", "Board Serial": "VM12AS000111"}}
X10 = {"bmc": {"manufacturer": "Supermicro", "guid": "a10a10a1-0000-4000-8000-000000000010"},
       "fru": {"Board Mfg": "Supermicro", "Board Product": "X10DRU-i+", "Board Serial": "ZM15BS000222"}}
HOSTS = {"x9": "10.0.0.9", "x10": "10.0.0.10"}
MACHINE_ID = {"x9": "a9a9a9a9-0000-4000-8000-000000000009"}


class Clock:
    def __init__(self, now=START):
        self.now = now

    def __call__(self):
        return self.now


class InventoryClient:
    def __init__(self, inventory):
        self.inventory = inventory

    def dump_sections(self):
        return [("inventory", lambda: self.inventory)]


def sensor(sensor_id, value, unit="Cel", status="ok", name=None):
    return {"id": sensor_id, "name": name or sensor_id, "value": value, "unit": unit, "status": status}


class Feed:
    """The real fan controller fed one snapshot per tick on the shared fake clock."""

    def __init__(self, clock):
        self.clock = clock
        config = {"enabled": True, "fan_control": True, "fan_min_duty": 20,
                  "fan_zones": fans.parse_zones(None)}
        self.controller = fans.FanController(config, backend=fans.DryRunBackend(),
                                             clock=self.clock, wall=self.clock, state_path="")
        self.cpu = 45.0

    def tick(self):
        self.controller.tick({"reachable": True, "stale": False, "observed_at": "now", "sensors": [
            sensor("cpu1", self.cpu, name="CPU1 Temp"), sensor("dimm", 40, name="P1-DIMMA1 Temp"),
            sensor("sys", 28, name="System Temp"), sensor("fan1", 2000, unit="RPM", name="FAN1"),
            sensor("fana", 2000, unit="RPM", name="FANA")]})


class FakeDriver:
    """Power and boot-device commands, recording everything."""

    family = "fake"
    fan_zones = ()

    def __init__(self, state="off"):
        self.state = state
        self.power_calls = []
        self.boot_devices = []

    def capabilities(self):
        return {"power": True, "boot_device": True}

    def power_state(self):
        return self.state

    def power(self, action):
        before = self.state
        self.power_calls.append(action)
        self.state = {"on": "on", "reset": "on", "off": "off", "cycle": "off", "soft": "off"}.get(action, before)
        return {"power_before": before, "action": action}

    def set_boot_device(self, device, persistent=False, efi=False):
        self.boot_devices.append((device, persistent, efi))
        return {"device": device, "persistent": persistent}


class FakeScreen:
    """A screen-reading oracle for failure injection: one caller-controlled reading, no frame or model."""

    def __init__(self):
        self.reading = None
        self.error = None
        self.calls = []

    def read(self, server, source="auto", driver=None):
        self.calls.append((server, source, driver))
        if self.error is not None:
            raise self.error
        if self.reading is None:
            raise RuntimeError("the screen could not be read")
        return json.loads(json.dumps(self.reading))


class FakeBiosRollback:
    """The BIOS optimizer's rollback boundary: a proposal, never an automatic write."""

    def __init__(self):
        self.calls = []
        self.assume_applied = []
        self.error = None

    def rollback(self, plan_id, actor, assume_applied=False):
        self.calls.append((plan_id, actor))
        self.assume_applied.append(assume_applied)
        if self.error is not None:
            raise self.error
        return {"id": "brollback1", "state": "awaiting_approval", "rollback_of": plan_id}


class FakeNetboot:
    """The kvm-web netboot menu: a selection, registered images, and optional write refusal."""

    def __init__(self, images=("alpine-bench",), selected="debian-installer"):
        self.images = set(images) | {"debian-installer"}
        self.selected = selected
        self.refuse_writes = False
        self.writes = []

    def current(self):
        return self.selected

    def select(self, image_id):
        if self.refuse_writes:
            raise orchestration.ExperimentError("kvm-web refused the netboot POST (403: forbidden)")
        if image_id not in self.images:
            raise orchestration.ExperimentError("kvm-web refused the netboot POST (404: image unknown)")
        self.selected = image_id
        self.writes.append(image_id)

    def clear(self):
        if self.refuse_writes:
            raise orchestration.ExperimentError("kvm-web refused the netboot POST (403: forbidden)")
        self.selected = None
        self.writes.append(None)


def iso(epoch):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def report_line(machine_id, workload, recorded, monotonic=True, offset_s=0.0, outcome="completed"):
    """One reports.jsonl record as the ingestion endpoint stores it: the catalog workload's phases
    ending at `recorded`, with epoch windows wrong by offset_s when the target's clock is off."""
    definition = domain.WORKLOADS[workload]
    phases = {}
    end_mono = float(sum(phase["seconds"] for phase in definition["phases"]))
    end_epoch = recorded + offset_s
    mono, epoch = end_mono, end_epoch
    for phase in reversed(definition["phases"]):
        seconds = phase["seconds"]
        entry = {"start": epoch - seconds, "end": epoch, "interrupted": outcome == "aborted"}
        if monotonic:
            entry["monotonic"] = [mono - seconds, mono]
        if phase["kind"] == "load":
            entry.update(work=12300.0, units_per_s=20.5, load_kind=definition["load"]["kind"])
        phases[phase["kind"]] = entry
        mono -= seconds
        epoch -= seconds
    if outcome == "aborted":
        del phases["recovery"]
    return {"machine_id": machine_id, "runner": "rescue-bench/1", "workload": workload,
            "outcome": outcome, "finished_at": iso(recorded + offset_s), "phases": phases,
            "recorded_at": iso(recorded)}


class OrchestratorCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.clock = Clock()
        self.feed = Feed(self.clock)
        self.board = "x9"
        cache = sidecar_main.SnapshotCache(
            {"enabled": True, "poll_interval_s": 3, "prefer": "ipmi", "host": HOSTS["x9"]},
            client_factory=lambda _config: InventoryClient(X9))
        self.cache = cache

        def point(name):
            cache.config["host"] = HOSTS[name]
            cache.client.inventory = {"x9": X9, "x10": X10}[name]
        cache.point = point
        server = ThreadingHTTPServer(("127.0.0.1", 0), sidecar_main.handler_for(cache, self.feed.controller))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.sidecar_url = f"http://127.0.0.1:{server.server_port}"
        targets = {"x9": {"host": HOSTS["x9"], "access": "control", "driver": "auto", "description": ""},
                   "x10": {"host": HOSTS["x10"], "access": "control", "driver": "auto", "description": ""}}
        self.hub = mcp.Hub({"hub": {"audit_log": str(self.dir / "audit.jsonl")}, "targets": targets})
        self.hub.console_audit = None
        self.driver = self.hub.drivers["x9"] = FakeDriver()
        self.config = hosted.AgentConfig(self.dir / "agent.conf", keys_path=self.dir / "keys.json")
        self.agents = hosted.AgentHost(self.hub, self.config, state_dir=self.dir / "agent")
        self.netboot = FakeNetboot()
        self.screen = FakeScreen()
        self.hub.screen_reader = self.screen
        self.bios = FakeBiosRollback()
        self.hub.bios = self.bios
        self.reports_path = self.dir / "reports.jsonl"
        self.orchestrator = self.make()

    def make(self):
        return orchestration.ExperimentOrchestrator(
            self.hub, self.agents, self.dir / "agent",
            sidecar=orchestration.Sidecar(self.sidecar_url),
            netboot=self.netboot,
            telemetry=orchestration.SidecarTelemetry(orchestration.Sidecar(self.sidecar_url)),
            reports=orchestration.ReportStore(self.reports_path),
            clock=self.clock, boot_window_s=600, report_slack_s=120, stale_telemetry_s=90)

    # Helpers -------------------------------------------------------------

    def advance(self, seconds, feed=True, poll=True):
        """Move the shared clock in 30 s steps, feeding telemetry and polling like the deployment."""
        for _ in range(int(seconds // 30)):
            self.clock.now += 30
            if feed:
                self.feed.tick()
            if poll:
                self.orchestrator.poll_once()

    def audit(self):
        try:
            return [json.loads(line) for line in (self.dir / "audit.jsonl").read_text().splitlines()]
        except OSError:
            return []

    def post_report(self, record):
        with self.reports_path.open("a") as handle:
            handle.write(json.dumps(record) + "\n")

    def experiment(self, experiment_id):
        return self.orchestrator.get(experiment_id)

    def create(self, **kwargs):
        self.advance(60, poll=False)   # telemetry history exists and is fresh
        options = {"server": "x9", "workload": "cpu-burn/1", "image": "alpine-bench",
                   "change": {"kind": "manual", "description": "CPU target 70 -> 65 C"}, "actor": "alice"}
        options.update(kwargs)
        return self.orchestrator.create(**options)

    def approve_pending(self, experiment_id, user="alice", role="admin", approve=True):
        experiment = self.experiment(experiment_id)
        conversation = (experiment.get("pending") or {}).get("conversation")
        self.assertIsNotNone(conversation, "no proposal is waiting")
        return self.agents.decide(conversation, approve, user=user, wait=True, role=role)

    def boot_and_report(self, experiment_id, clock_offset=0.0):
        """Approve the waiting boot, run the clock through the bench, post its report, poll it in."""
        self.approve_pending(experiment_id)
        experiment = self.experiment(experiment_id)
        self.assertEqual((experiment["pending"] or {}).get("stage"), "in-flight", experiment.get("detail"))
        self.advance(1500)     # the bench runs; telemetry is continuous
        recorded = self.clock.now
        self.post_report(report_line(self.experiment(experiment_id)["target_id"],
                                     "cpu-burn/1", recorded, offset_s=clock_offset))
        self.orchestrator.poll_once()
        return recorded


class AssemblerTest(unittest.TestCase):
    """The slice's first step: one reports.jsonl line plus a telemetry series in, a validated run
    record out — including the clock cross-check for a target whose clock was wrong."""

    def series(self, start, end, interval=30):
        out = []
        t = start
        while t < end:
            out.append({"t": float(t), "zones": [{"zone": 0, "duty": 35.0, "rpm": 2100.0}],
                        "classes": {"cpu": {"value": 55.0, "target": 70.0, "limit": 85.0}}})
            t += interval
        return out

    def machine(self):
        return {"board": "X9DRi-LN4+", "serial": "VM12AS000111", "guid": MACHINE_ID["x9"]}

    def test_a_correct_clock_assembles_a_valid_completed_run(self):
        recorded = START + 2000
        record = report_line("x9", "cpu-burn/1", recorded)
        samples = self.series(recorded - 1300, recorded + 60)
        run, problems = orchestration.assemble_run(record, samples, self.machine(), "cpu-burn/1")
        self.assertEqual(problems, [])
        self.assertEqual(run["outcome"], "completed")
        self.assertTrue(run["clock"]["crosschecked"])
        self.assertFalse(run["clock"]["corrected"])
        self.assertAlmostEqual(run["clock"]["offset_s"], 0.0, places=1)
        # The monotonic-anchored windows end at recorded_at and span the catalog durations.
        self.assertEqual(run["phases"]["recovery"][1], float(recorded))
        self.assertEqual(run["phases"]["settle"][0], float(recorded - 1200))
        self.assertGreater(len(run["telemetry"]), 20)

    def test_a_wrong_target_clock_is_diagnosed_and_corrected(self):
        recorded = START + 2000
        record = report_line("x9", "cpu-burn/1", recorded, offset_s=3600.0)   # the target is an hour fast
        samples = self.series(recorded - 1300, recorded + 60)
        run, problems = orchestration.assemble_run(record, samples, self.machine(), "cpu-burn/1")
        self.assertEqual(problems, [])
        self.assertTrue(run["clock"]["corrected"])
        self.assertAlmostEqual(run["clock"]["offset_s"], 3600.0, places=1)
        # The windows follow the monotonic anchor, not the wrong epoch: coverage holds.
        self.assertEqual(run["phases"]["recovery"][1], float(recorded))

    def test_without_monotonic_the_epoch_windows_are_used_uncrosschecked(self):
        recorded = START + 2000
        record = report_line("x9", "cpu-burn/1", recorded, monotonic=False)
        samples = self.series(recorded - 1300, recorded + 60)
        run, problems = orchestration.assemble_run(record, samples, self.machine(), "cpu-burn/1")
        self.assertFalse(run["clock"]["crosschecked"])
        self.assertEqual(problems, [])
        self.assertEqual(run["phases"]["recovery"][1], float(recorded))

    def test_missing_coverage_is_invalid_with_the_reason(self):
        recorded = START + 2000
        record = report_line("x9", "cpu-burn/1", recorded)
        run, problems = orchestration.assemble_run(record, [], self.machine(), "cpu-burn/1")
        self.assertEqual(run["outcome"], "invalid")
        self.assertTrue(any("telemetry" in problem for problem in problems), problems)
        self.assertIn("reason", run)

    def test_provision_spec_is_key_value_never_sourced(self):
        spec_text = orchestration.provision_spec("cpu-burn/1", domain.WORKLOADS["cpu-burn/1"])
        self.assertIn("WORKLOAD=cpu-burn/1", spec_text)
        self.assertIn("PHASE=settle:300", spec_text)
        self.assertIn("PHASE=load:600", spec_text)
        self.assertIn("LOAD_KIND=cpu", spec_text)


class LifecycleTest(OrchestratorCase):
    def test_happy_path_full_lifecycle(self):
        experiment = self.create()
        experiment_id = experiment["id"]
        self.assertEqual(experiment["state"], "proposed")
        pending = experiment["pending"]
        self.assertEqual((pending["kind"], pending["arm"], pending["run"]), ("boot", "baseline", 1))
        # The proposal is a real approval of the real tool call: nothing has happened yet.
        conversation = self.agents.get(pending["conversation"])
        self.assertEqual(conversation.kind, "experiment")
        self.assertEqual(conversation.awaiting["name"], "experiment_boot")
        self.assertEqual(conversation.awaiting["arguments"],
                         {"experiment": experiment_id, "arm": "baseline", "run": 1})
        self.assertEqual(self.driver.power_calls, [])
        self.assertEqual(self.netboot.selected, "debian-installer")
        # The tool refuses before approval.
        with self.assertRaises(Exception):
            self.hub.call("experiment_boot", {"experiment": experiment_id, "arm": "baseline", "run": 1},
                          caller={"name": "x", "access": "control"})
        # Boot the baseline run; the composite happened in order.
        self.boot_and_report(experiment_id)
        self.assertEqual(self.netboot.writes[0], "alpine-bench")
        # The experiment expresses no firmware-mode preference: forcing legacy would break
        # UEFI-only netboot images, so the driver receives efi=None (no mode assertion).
        self.assertEqual(self.driver.boot_devices, [("pxe", False, None)])
        self.assertEqual(self.driver.power_calls, ["on"])   # the fake host started off
        experiment = self.experiment(experiment_id)
        self.assertEqual(len(experiment["arms"]["baseline"]), 1)
        run = experiment["arms"]["baseline"][0]
        self.assertEqual(run["outcome"], "completed")
        self.assertEqual(domain.validate_run(run), [])
        self.assertGreater(len(run["telemetry"]), 10)
        # The baseline arm is complete: the change gate proposal is waiting, nothing booted further.
        self.assertEqual(experiment["state"], "awaiting-change")
        self.assertEqual((experiment["pending"] or {}).get("kind"), "change")
        self.assertEqual(len(self.driver.power_calls), 1)
        # The menu was disarmed back to what it was once the report arrived.
        self.assertEqual(self.netboot.selected, "debian-installer")
        # Confirm the change (the person applied it); the batch boot is proposed.
        self.approve_pending(experiment_id)
        experiment = self.experiment(experiment_id)
        self.assertEqual(experiment["state"], "collecting-batch")
        self.assertEqual((experiment["pending"] or {}).get("kind"), "boot")
        self.assertEqual((experiment["pending"] or {}).get("arm"), "batch")
        self.assertEqual(len(self.driver.power_calls), 1)   # the approval itself booted nothing
        # Boot the batch run; comparing follows immediately.
        self.boot_and_report(experiment_id)
        experiment = self.experiment(experiment_id)
        self.assertEqual(experiment["state"], "awaiting-decision", experiment.get("detail"))
        self.assertIsNotNone(experiment["comparison"])
        self.assertIn("result", experiment["summary"])
        self.assertEqual(experiment["problems"], [])
        # The person decides; the state is final.
        decided = self.orchestrator.decide(experiment_id, "keep", "alice")
        self.assertEqual(decided["state"], "kept")
        self.assertEqual(decided["decision"]["by"], "alice")
        tools = [entry["tool"] for entry in self.audit()]
        for expected in ("experiment_create", "experiment_booted", "experiment_run",
                         "experiment_change", "experiment_compare", "experiment_decision"):
            self.assertIn(expected, tools, expected)

    def test_restore_clears_to_local_boot_when_there_was_no_previous_selection(self):
        """The restore-to-local gap closed (#76): when nothing was selected before arming,
        restoring is the clear operation, not a reselection and not the recorded failure it
        was before POST /api/boot/clear existed."""
        self.netboot.selected = None
        experiment = self.create()
        experiment_id = experiment["id"]
        self.boot_and_report(experiment_id)
        experiment = self.experiment(experiment_id)
        self.assertEqual(experiment["state"], "awaiting-change")
        # The write sequence: arm the bench image, then the clear, nothing else.
        self.assertEqual(self.netboot.writes, ["alpine-bench", None])
        self.assertIsNone(self.netboot.selected)
        # The record is honest about what happened: restored, by clearing.
        record = experiment["netboot"]
        self.assertFalse(record["active"])
        self.assertEqual(record["restored"], {"ok": True, "selection": None, "cleared": True})

    def test_noop_change_passes_without_a_proposal(self):
        experiment = self.create(change={"kind": "none"})
        self.boot_and_report(experiment["id"])
        experiment = self.experiment(experiment["id"])
        # No change proposal: straight into the batch arm.
        self.assertEqual(experiment["state"], "collecting-batch")
        self.assertEqual((experiment["pending"] or {}).get("kind"), "boot")

    def test_approval_rejected_at_a_power_step(self):
        experiment = self.create()
        experiment_id = experiment["id"]
        self.approve_pending(experiment_id, approve=False)
        experiment = self.experiment(experiment_id)
        self.assertIsNone(experiment["pending"])
        self.assertEqual(experiment["attempts"][-1]["outcome"], "declined")
        # Nothing touched anything: no power, no boot device, the menu never moved.
        self.assertEqual(self.driver.power_calls, [])
        self.assertEqual(self.driver.boot_devices, [])
        self.assertEqual(self.netboot.writes, [])
        self.assertEqual(self.netboot.selected, "debian-installer")
        # The experiment waits for a person, and retry proposes again.
        retried = self.orchestrator.retry(experiment_id, "alice")
        self.assertEqual((retried["pending"] or {}).get("kind"), "boot")

    def test_report_deadline_expiry_aborts_with_the_reason(self):
        experiment = self.create()
        experiment_id = experiment["id"]
        self.approve_pending(experiment_id)
        self.assertEqual((self.experiment(experiment_id)["pending"] or {})["stage"], "in-flight")
        # Never a report: boot window 600 + workload 1200 + slack 120, then some.
        self.advance(2000)
        experiment = self.experiment(experiment_id)
        self.assertIsNone(experiment["pending"])
        attempt = experiment["attempts"][-1]
        self.assertEqual(attempt["outcome"], "report_missing")
        self.assertIn("report never arrived", attempt["reason"])
        self.assertIn("aborted", experiment["detail"])
        # The deadline abort never enters any arm, and the menu is disarmed.
        self.assertEqual(experiment["arms"]["baseline"], [])
        self.assertEqual(self.netboot.selected, "debian-installer")

    def test_stale_telemetry_mid_run_aborts(self):
        experiment = self.create()
        experiment_id = experiment["id"]
        self.approve_pending(experiment_id)
        self.assertEqual((self.experiment(experiment_id)["pending"] or {})["stage"], "in-flight")
        # Telemetry stops (the fan controller dies): three missed samples and the run is aborted.
        self.advance(150, feed=False)
        experiment = self.experiment(experiment_id)
        self.assertIsNone(experiment["pending"])
        attempt = experiment["attempts"][-1]
        self.assertEqual(attempt["outcome"], "telemetry_stale")
        self.assertIn("stale", attempt["reason"])
        self.assertEqual(experiment["arms"]["baseline"], [])

    def test_identity_mismatch_at_the_change_gate_abandons(self):
        experiment = self.create()
        experiment_id = experiment["id"]
        self.boot_and_report(experiment_id)
        self.assertEqual(self.experiment(experiment_id)["state"], "awaiting-change")
        self.cache.point("x10")   # the sidecar is pointed at another machine, as a re-cable would
        self.approve_pending(experiment_id)
        experiment = self.experiment(experiment_id)
        self.assertEqual(experiment["state"], "abandoned")
        self.assertIn("no longer the one", experiment["detail"])
        self.assertEqual(len(self.driver.power_calls), 1)   # the batch never booted

    def test_identity_mismatch_at_assembly_keeps_the_evidence_out(self):
        experiment = self.create()
        experiment_id = experiment["id"]
        self.approve_pending(experiment_id)
        self.cache.point("x10")
        self.advance(1500)
        recorded = self.clock.now
        self.post_report(report_line("x9", "cpu-burn/1", recorded))
        # The assembling poll runs while the sidecar is still pointed at the other machine.
        self.orchestrator.poll_once()
        experiment = self.experiment(experiment_id)
        self.assertEqual(experiment["arms"]["baseline"], [])
        outcomes = [attempt["outcome"] for attempt in experiment["attempts"]]
        self.assertIn("identity_mismatch", outcomes)
        self.cache.point("x9")

    def test_a_report_outside_the_window_never_matches(self):
        experiment = self.create()
        experiment_id = experiment["id"]
        self.approve_pending(experiment_id)
        booted = self.clock.now
        self.advance(300)
        # A stale report from before this boot (a previous session's) must not count.
        self.post_report(report_line("x9", "cpu-burn/1", booted - 500))
        self.orchestrator.poll_once()
        self.assertEqual((self.experiment(experiment_id)["pending"] or {})["stage"], "in-flight")
        # Nor one for another machine, or another workload.
        self.post_report(report_line("someone-else", "cpu-burn/1", self.clock.now))
        self.post_report(report_line("x9", "mem-burn/1", self.clock.now))
        self.orchestrator.poll_once()
        self.assertEqual((self.experiment(experiment_id)["pending"] or {})["stage"], "in-flight")
        # The real one lands and is consumed exactly once.
        recorded = self.clock.now + 1200
        self.advance(1200)
        self.post_report(report_line("x9", "cpu-burn/1", recorded))
        self.orchestrator.poll_once()
        experiment = self.experiment(experiment_id)
        self.assertEqual(len(experiment["arms"]["baseline"]), 1)
        before = len(experiment["arms"]["baseline"])
        self.orchestrator.poll_once()
        self.assertEqual(len(self.experiment(experiment_id)["arms"]["baseline"]), before)

    def test_netboot_refusal_aborts_the_attempt_before_any_power(self):
        self.netboot.refuse_writes = True
        experiment = self.create()
        experiment_id = experiment["id"]
        self.approve_pending(experiment_id)
        experiment = self.experiment(experiment_id)
        self.assertIsNone(experiment["pending"])
        attempt = experiment["attempts"][-1]
        self.assertEqual(attempt["outcome"], "boot_failed")
        self.assertIn("netboot", attempt["reason"])
        self.assertEqual(self.driver.power_calls, [])
        self.assertEqual(self.driver.boot_devices, [])

    def test_one_live_experiment_per_server(self):
        self.create()
        with self.assertRaises(orchestration.ExperimentError) as caught:
            self.orchestrator.create(server="x9", workload="cpu-burn/1", image="alpine-bench",
                                     change={"kind": "manual", "description": "x"}, actor="alice")
        self.assertIn("already running", str(caught.exception))

    def test_experiments_bind_to_the_sidecars_server_only(self):
        self.advance(60, poll=False)
        with self.assertRaises(orchestration.ExperimentError) as caught:
            self.orchestrator.create(server="x10", workload="cpu-burn/1", image="alpine-bench",
                                     change={"kind": "manual", "description": "x"}, actor="alice")
        self.assertIn("fan controller watches", str(caught.exception))



class PostFailureProtectionTest(OrchestratorCase):
    """EXP07a's offline failure injection: confirmed POST failure rolls back through the BIOS
    plan machinery's own proposal path, while every uncertain screen reading is only uncertainty."""

    def error_screen(self, confidence=0.96, **extra):
        reading = {"state": "error_screen", "text_lines": ["POST ERROR: memory training failed"],
                   "fields": {"error_codes": ["POST-MEM"]}, "confidence": confidence,
                   "summary": "A firmware POST error is visible.", "method": "model",
                   "read_at": iso(self.clock.now)}
        reading.update(extra)
        return reading

    def reach_batch_boot(self, change=None):
        change = change or {"kind": "bios-plan", "plan": "bchange1",
                            "description": "memory settings batch"}
        experiment = self.create(change=change)
        experiment_id = experiment["id"]
        self.boot_and_report(experiment_id)
        self.assertEqual(self.experiment(experiment_id)["state"], "awaiting-change")
        self.approve_pending(experiment_id)       # confirms the BIOS batch is in effect
        self.assertEqual((self.experiment(experiment_id)["pending"] or {}).get("arm"), "batch")
        self.approve_pending(experiment_id)       # boots the batch run
        experiment = self.experiment(experiment_id)
        self.assertEqual((experiment["pending"] or {}).get("stage"), "in-flight")
        return experiment_id

    def test_confirmed_post_failure_after_a_bios_batch_proposes_rollback(self):
        experiment_id = self.reach_batch_boot()
        power_before = len(self.driver.power_calls)
        self.screen.reading = self.error_screen()
        self.advance(90)
        experiment = self.experiment(experiment_id)
        self.assertEqual(experiment["state"], "abandoned")
        self.assertEqual(self.bios.calls, [("bchange1", "experiments")])
        self.assertEqual(self.bios.assume_applied, [True])
        rollback = experiment.get("rollback") or {}
        self.assertEqual((rollback.get("plan"), rollback.get("state"), rollback.get("plan_state"),
                          rollback.get("rollback_of")),
                         ("brollback1", "proposed", "awaiting_approval", "bchange1"))
        self.assertTrue(rollback.get("approval_required"))
        self.assertIn("not yet applied", rollback.get("detail", ""))
        attempt = experiment["attempts"][-1]
        self.assertEqual(attempt["outcome"], "post_failure")
        self.assertEqual((attempt.get("evidence") or {}).get("state"), "error_screen")
        self.assertIn("rollback", experiment["detail"])
        self.assertIn("brollback1", experiment["detail"])
        # Detection stopped the dead run early; it neither powered the machine again nor executed the plan.
        self.assertEqual(len(self.driver.power_calls), power_before)
        self.assertEqual(self.netboot.selected, "debian-installer")
        # Terminal: polling does not resurrect the experiment or duplicate the rollback proposal.
        self.advance(240)
        self.assertEqual(self.bios.calls, [("bchange1", "experiments")])
        self.assertEqual(self.experiment(experiment_id)["state"], "abandoned")

    def test_confirmed_post_failure_composes_with_real_checklist_rollback_machinery(self):
        """The X9 path is a checklist, not Redfish. Its dangerous case is the first boot after the
        person followed the batch: no post-change record can exist when POST fails, so the rollback
        must reverse the approved batch from the plan evidence rather than trust the pre-change
        record. This is the real optimizer at the orchestrator boundary; approval still means a
        person, never an automatic write."""
        optimizer = bios_optimize.BiosOptimizer(self.hub, self.agents, self.dir / "agent", clock=self.clock)
        optimizer.set_mode(True, "alice")
        optimizer.record("x9", {"vt_x": "disabled", "vt_d": "disabled", "hyperthreading": "enabled",
                                "execute_disable": "enabled", "turbo": "enabled", "sriov": "enabled",
                                "power_profile": "balanced"}, "alice", bios_version="2.3a")
        plan = optimizer.propose("x9", "virtualization", "alice")
        self.assertEqual(plan["method"], "checklist")
        self.agents.decide(plan["conversation"], True, user="alice", wait=True, role="admin")
        # No post-change record or verification: the injected POST failure happens on the boot that
        # would have made either possible. The experiment change gate below is the person's
        # confirmation that the checklist batch was in effect.

        experiment_id = self.reach_batch_boot(change={"kind": "bios-plan", "plan": plan["id"],
                                                      "description": "virtualization batch"})
        self.screen.reading = self.error_screen()
        self.advance(90)

        experiment = self.experiment(experiment_id)
        rollback_id = (experiment.get("rollback") or {}).get("plan")
        self.assertIsNotNone(rollback_id)
        rollback = optimizer.get(rollback_id)
        self.assertEqual((rollback["kind"], rollback["method"], rollback["state"], rollback["rollback_of"]),
                         ("rollback", "checklist", "awaiting_approval", plan["id"]))
        self.assertEqual({change["id"]: change["to"] for change in rollback["changes"]},
                         {"power_profile": "balanced", "vt_x": "disabled", "vt_d": "disabled"})
        self.assertTrue((rollback.get("source") or {}).get("assumed_applied"))
        self.assertIn("assumed_current", {warning.get("kind") for warning in rollback["warnings"]})
        self.assertTrue(any(step["kind"] == "change" and step.get("setting") == "vt_x"
                            for step in rollback["steps"]))
        self.assertIsNotNone(rollback.get("conversation"))  # approval is still a separate human decision

    def test_a_failed_rollback_proposal_is_recorded_not_retried_in_a_loop(self):
        experiment_id = self.reach_batch_boot()
        self.bios.error = RuntimeError("current settings unreadable")
        self.screen.reading = self.error_screen()
        self.advance(90)
        experiment = self.experiment(experiment_id)
        self.assertEqual(experiment["state"], "abandoned")
        self.assertEqual(self.bios.calls, [("bchange1", "experiments")])
        rollback = experiment.get("rollback") or {}
        self.assertEqual(rollback.get("state"), "proposal_failed")
        self.assertIn("current settings unreadable", rollback.get("error", ""))
        self.assertIn("rollback proposal failed", experiment["detail"])
        self.advance(240)
        self.assertEqual(self.bios.calls, [("bchange1", "experiments")])

    def test_detection_uncertainty_never_proposes_rollback(self):
        experiment_id = self.reach_batch_boot()
        uncertain = [
            self.error_screen(confidence=0.84),                       # below the conservative gate
            self.error_screen(confidence=float("nan")),                # malformed confidence is uncertainty too
            self.error_screen(confidence="0.99"),                      # wrong type, however high it looks
            self.error_screen(stale=True),                            # an old answer is not evidence
            self.error_screen(rate_limited=True),                     # a substituted answer is not fresh evidence
            self.error_screen(method="none"),                         # not actually read by the model
            self.error_screen(state="unknown", confidence=0.99),
            self.error_screen(state="blank_or_asleep", confidence=0.99),
            self.error_screen(state="bios_post", confidence=0.99),    # ordinary POST is not failure
            self.error_screen(text_lines=["No bootable device found"], fields={},
                              summary="The screen says no bootable device was found."),
        ]
        for reading in uncertain:
            with self.subTest(state=reading["state"], confidence=reading["confidence"]):
                self.screen.reading = reading
                self.advance(120)
                experiment = self.experiment(experiment_id)
                self.assertEqual(experiment["state"], "collecting-batch")
                self.assertEqual((experiment["pending"] or {}).get("stage"), "in-flight")
                self.assertEqual(self.bios.calls, [])
                self.assertIsNone(experiment.get("rollback"))
        # A read failure is uncertainty too: it is recorded as no evidence, never as a revert trigger.
        self.screen.error = RuntimeError("capture unavailable")
        self.advance(120)
        experiment = self.experiment(experiment_id)
        self.assertEqual(experiment["state"], "collecting-batch")
        self.assertEqual(self.bios.calls, [])
        self.assertIsNone(experiment.get("rollback"))

    def test_confirmed_post_failure_before_the_bios_batch_never_rolls_back(self):
        experiment = self.create(change={"kind": "bios-plan", "plan": "bchange1",
                                         "description": "memory settings batch"})
        experiment_id = experiment["id"]
        self.approve_pending(experiment_id)       # baseline boot only; no change has been applied
        self.screen.reading = self.error_screen()
        self.advance(90)
        self.assertEqual(self.bios.calls, [])
        self.assertIsNone(self.experiment(experiment_id).get("rollback"))

    def test_confirmed_post_failure_without_a_bios_plan_has_no_structured_rollback(self):
        experiment_id = self.reach_batch_boot(change={"kind": "manual", "description": "manual BIOS edit"})
        self.screen.reading = self.error_screen()
        self.advance(90)
        self.assertEqual(self.bios.calls, [])
        self.assertIsNone(self.experiment(experiment_id).get("rollback"))

    def test_post_failure_classifier_accepts_only_fresh_confident_error_evidence(self):
        good = self.error_screen()
        self.assertTrue(orchestration.post_failure_evidence(good))
        for mutate in (
            {"confidence": 0.84}, {"confidence": float("nan")}, {"confidence": float("inf")},
            {"confidence": "0.99"}, {"confidence": True}, {"stale": True}, {"rate_limited": True},
            {"method": "none"}, {"state": "unknown"}, {"state": "bios_post"}, {"state": "kernel_panic"},
        ):
            with self.subTest(mutate=mutate):
                reading = dict(good, **mutate)
                self.assertIsNone(orchestration.post_failure_evidence(reading))
        for label, reading in {
            "boot_media_error": self.error_screen(text_lines=["No bootable device found"], fields={},
                                                  summary="The screen says no bootable device was found."),
            "mixed_boot_media_error": self.error_screen(
                text_lines=["POST completed", "No bootable device found"], fields={},
                summary="POST finished and the screen says no bootable device was found."),
            "generic_error": self.error_screen(text_lines=["System error"], fields={},
                                               summary="An error is visible."),
            "summary_alone_is_not_visible_evidence": self.error_screen(
                text_lines=[], fields={}, summary="A firmware POST error is visible."),
        }.items():
            with self.subTest(label=label):
                self.assertIsNone(orchestration.post_failure_evidence(reading))


class PersistenceTest(OrchestratorCase):
    def test_state_survives_a_reload_mid_flight(self):
        experiment = self.create()
        experiment_id = experiment["id"]
        self.approve_pending(experiment_id)
        self.assertEqual((self.experiment(experiment_id)["pending"] or {})["stage"], "in-flight")
        # The hub restarts: a new orchestrator over the same state dir. The run is still owed.
        self.orchestrator = self.make()
        experiment = self.experiment(experiment_id)
        self.assertEqual((experiment["pending"] or {})["stage"], "in-flight")
        self.advance(1500)
        recorded = self.clock.now
        self.post_report(report_line("x9", "cpu-burn/1", recorded))
        self.orchestrator.poll_once()
        experiment = self.experiment(experiment_id)
        self.assertEqual(len(experiment["arms"]["baseline"]), 1)
        self.assertEqual(experiment["state"], "awaiting-change")

    def test_an_undecided_proposal_is_dropped_on_reload(self):
        experiment = self.create()
        experiment_id = experiment["id"]
        self.assertEqual((experiment["pending"] or {}).get("stage"), "awaiting_approval")
        self.orchestrator = self.make()
        experiment = self.experiment(experiment_id)
        self.assertIsNone(experiment["pending"])
        self.assertEqual(experiment["attempts"][-1]["outcome"], "expired")
        self.assertEqual(self.driver.power_calls, [])
        # And the experiment can be retried afterwards.
        retried = self.orchestrator.retry(experiment_id, "alice")
        self.assertEqual((retried["pending"] or {}).get("kind"), "boot")

    def test_a_boot_interrupted_by_the_restart_is_recorded_and_disarmed(self):
        experiment = self.create()
        experiment_id = experiment["id"]
        self.approve_pending(experiment_id)
        # Kill it mid-flight: the reload drops the in-flight-executing states only, so fake the
        # executing stage by hand-editing the state the way a crash during the composite leaves it.
        state = json.loads((self.dir / "agent" / "experiments.json").read_text())
        state["experiments"][0]["pending"]["stage"] = "executing"
        (self.dir / "agent" / "experiments.json").write_text(json.dumps(state))
        self.orchestrator = self.make()
        experiment = self.experiment(experiment_id)
        self.assertIsNone(experiment["pending"])
        self.assertEqual(experiment["attempts"][-1]["outcome"], "interrupted")
        # The poller still disarms what the interrupted boot armed.
        self.orchestrator.poll_once()
        self.assertEqual(self.netboot.selected, "debian-installer")


class AbandonTest(OrchestratorCase):
    """Abandon can arrive at any moment of the boot step; the hub-wide menu must end restored."""

    def abandon_when(self, obj, name, matches, after=True):
        """Abandon the experiment around the first matching call of obj.name."""
        real = getattr(obj, name)
        done = []

        def wrapper(*args, **kwargs):
            hit = not done and matches(*args)
            if hit:
                done.append(True)
                if not after:
                    self.orchestrator.abandon(self.xid, "alice")
            result = real(*args, **kwargs)
            if hit and after:
                self.orchestrator.abandon(self.xid, "alice")
            return result

        setattr(obj, name, wrapper)

    def boot_abandoned(self):
        self.approve_pending(self.xid)
        self.advance(3600)
        experiment = self.experiment(self.xid)
        self.assertEqual(experiment["state"], "abandoned")
        self.assertEqual(self.netboot.selected, "debian-installer")
        self.assertFalse((experiment["netboot"] or {}).get("active"))
        return experiment

    def test_abandon_before_the_menu_is_armed_writes_nothing(self):
        self.xid = self.create()["id"]
        # The first power read comes before anything is written.
        self.abandon_when(self.driver, "power_state", lambda: True)
        self.boot_abandoned()
        self.assertEqual((self.netboot.writes, self.driver.boot_devices, self.driver.power_calls), ([], [], []))

    def test_abandon_while_the_menu_is_being_armed(self):
        for after in (False, True):
            with self.subTest(after=after):
                self.setUp()
                self.xid = self.create()["id"]
                # Abandon takes the netboot lock to restore, so it runs beside the boot step.
                real, threads = self.netboot.select, []

                def select(image):
                    if image == "alpine-bench" and not threads:
                        threads.append(threading.Thread(
                            target=self.orchestrator.abandon, args=(self.xid, "alice")))
                        if after:
                            real(image)
                        threads[0].start()
                        deadline = time.monotonic() + 5
                        while self.experiment(self.xid)["state"] != "abandoned" and time.monotonic() < deadline:
                            time.sleep(0.01)
                        if after:
                            return
                    real(image)

                self.netboot.select = select
                self.approve_pending(self.xid)
                threads[0].join(10)
                self.assertEqual(self.netboot.selected, "debian-installer")
                self.assertFalse(self.experiment(self.xid)["netboot"]["active"])
                self.assertEqual((self.driver.boot_devices, self.driver.power_calls), ([], []))

    def test_abandon_while_the_boot_device_is_set_clears_it_and_sends_no_power(self):
        self.xid = self.create()["id"]
        self.abandon_when(self.driver, "set_boot_device", lambda device, *rest: device == "pxe")
        self.boot_abandoned()
        self.assertEqual([call[0] for call in self.driver.boot_devices], ["pxe", "none"])
        self.assertEqual(self.driver.power_calls, [])

    def test_abandon_during_the_last_power_read_sends_no_power(self):
        self.xid = self.create()["id"]
        reads = []
        self.abandon_when(self.driver, "power_state", lambda: reads.append(1) or len(reads) == 2)
        self.boot_abandoned()
        self.assertEqual([call[0] for call in self.driver.boot_devices], ["pxe", "none"])
        self.assertEqual(self.driver.power_calls, [])

    def failed_abandon(self):
        """An abandoned run whose restore could not be written: the menu still holds the bench."""
        xid = self.create()["id"]
        self.approve_pending(xid)
        self.netboot.refuse_writes = True
        self.orchestrator.abandon(xid, "alice")
        self.netboot.refuse_writes = False
        self.assertEqual(self.netboot.selected, "alpine-bench")
        return xid

    def alerts(self):
        try:
            return (self.dir / "agent" / "alerts.jsonl").read_text().count("netboot menu")
        except OSError:
            return 0

    def test_a_failed_restore_of_an_abandoned_experiment_is_retried_after_a_restart(self):
        xid = self.failed_abandon()
        self.orchestrator = self.make()
        self.orchestrator.poll_once()
        self.assertEqual(self.netboot.selected, "debian-installer")
        self.assertFalse(self.experiment(xid)["netboot"]["active"])

    def test_retries_alert_once_and_wait_while_the_selection_cannot_be_read(self):
        xid = self.failed_abandon()
        real = self.netboot.current

        def unreadable():
            raise orchestration.ExperimentError("kvm-web did not answer the netboot request")

        self.netboot.current = unreadable
        writes = list(self.netboot.writes)
        self.advance(300)
        self.assertEqual((self.netboot.writes, self.alerts()), (writes, 1))
        self.assertTrue(self.experiment(xid)["netboot"]["active"])
        self.netboot.current = real
        self.advance(30)
        self.assertEqual(self.netboot.selected, "debian-installer")

    def test_a_retry_never_overwrites_a_selection_made_since(self):
        xid = self.failed_abandon()
        self.netboot.images.add("memtest")
        self.netboot.selected = "memtest"
        self.advance(60)
        record = self.experiment(xid)["netboot"]
        self.assertEqual((self.netboot.selected, record["active"]), ("memtest", False))
        self.assertIn("not changed", record["restored"]["note"])

    def test_a_later_experiment_on_the_same_image_inherits_the_selection_to_restore(self):
        first = self.failed_abandon()
        second = self.create()["id"]
        self.approve_pending(second)
        self.assertEqual(self.experiment(second)["netboot"]["previous"], "debian-installer")
        self.assertFalse(self.experiment(first)["netboot"]["active"])
        self.advance(60)          # the older record must not disarm the newer run
        self.assertEqual(self.netboot.selected, "alpine-bench")
        self.orchestrator.abandon(second, "alice")
        self.assertEqual(self.netboot.selected, "debian-installer")


class RouteTest(OrchestratorCase):
    def test_routes_gate_roles_and_shape(self):
        status, payload = self.orchestrator.route("GET", "experiments", lambda: {}, "alice", "viewer")
        self.assertEqual(status, 200)
        self.assertIn("experiments", payload)
        # The propose form's server prefill: the fan-controlled machine the experiments bind to.
        self.assertEqual((payload.get("watches") or {}).get("target"), "x9")
        status, _ = self.orchestrator.route("POST", "experiments", lambda: {}, "alice", "viewer")
        self.assertEqual(status, 403)
        self.advance(60, poll=False)
        status, payload = self.orchestrator.route(
            "POST", "experiments",
            lambda: {"server": "x9", "workload": "cpu-burn/1", "image": "alpine-bench",
                     "change": {"kind": "manual", "description": "test"}},
            "alice", "operator")
        self.assertEqual(status, 201)
        experiment_id = payload["experiment"]["id"]
        status, payload = self.orchestrator.route("GET", f"experiments/{experiment_id}",
                                                  lambda: {}, "alice", "viewer")
        self.assertEqual((status, payload["experiment"]["id"]), (200, experiment_id))
        status, _ = self.orchestrator.route("POST", f"experiments/{experiment_id}/decide",
                                            lambda: {"decision": "keep"}, "alice", "operator")
        self.assertEqual(status, 409)   # nothing to decide yet — and it is an honest error, not a crash
        status, payload = self.orchestrator.route("POST", f"experiments/{experiment_id}/abandon",
                                                  lambda: {"reason": "done testing"}, "alice", "operator")
        self.assertEqual((status, payload["experiment"]["state"]), (200, "abandoned"))
        status, _ = self.orchestrator.route("GET", "experiments/nope", lambda: {}, "alice", "viewer")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
