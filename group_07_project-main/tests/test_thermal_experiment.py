"""Thermal tuning validated by measurement (EXP05, umbrella issue #49): the integration of the
tuning machinery (thermal_tuning.py) with the experiment loop (experiment_orchestrator.py) end
to end against fakes.

One fake world serves both components: the real kvm-bmc sidecar handler on loopback with the
real fan controller fed sensor snapshots on a shared fake clock (/identity, /thermal-tuning,
/thermal-policy and /thermal-samples are all exercised for real), the real AgentHost approval
machinery, fake power/boot/netboot that record everything. Nothing here touches a machine:
the tuning change is applied only when a person approves it, the experiment's boots likewise,
and the tests prove the choreography — the plan's approval surfaces only after the baseline is
measured, never before.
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
import thermal_tuning  # noqa: E402

spec = importlib.util.spec_from_file_location("bmc_sidecar_for_validation", ROOT / "services/kvm-bmc/main.py")
sidecar_main = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sidecar_main)

START = 1_800_000_000.0
X9 = {"bmc": {"manufacturer": "Supermicro", "guid": "a9a9a9a9-0000-4000-8000-000000000009"},
      "fru": {"Board Mfg": "Supermicro", "Board Product": "X9DRi-LN4+", "Board Serial": "VM12AS000111"}}
HOSTS = {"x9": "10.0.0.9"}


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
    """The real fan controller fed one snapshot per tick on the shared fake clock; `cpu` is the
    temperature the fake machine currently reports, so a test decides what each arm measures."""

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


class FakeNetboot:
    def __init__(self, images=("alpine-bench",), selected="debian-installer"):
        self.images = set(images) | {"debian-installer"}
        self.selected = selected
        self.writes = []

    def current(self):
        return self.selected

    def select(self, image_id):
        if image_id not in self.images:
            raise orchestration.ExperimentError("kvm-web refused the netboot POST (404: image unknown)")
        self.selected = image_id
        self.writes.append(image_id)


def iso(epoch):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def report_line(machine_id, workload, recorded):
    """One reports.jsonl record as the ingestion endpoint stores it, monotonic-anchored."""
    definition = domain.WORKLOADS[workload]
    phases = {}
    end_mono = float(sum(phase["seconds"] for phase in definition["phases"]))
    mono, epoch = end_mono, float(recorded)
    for phase in reversed(definition["phases"]):
        seconds = phase["seconds"]
        entry = {"start": epoch - seconds, "end": epoch, "interrupted": False,
                 "monotonic": [mono - seconds, mono]}
        if phase["kind"] == "load":
            entry.update(work=12300.0, units_per_s=20.5, load_kind=definition["load"]["kind"])
        phases[phase["kind"]] = entry
        mono -= seconds
        epoch -= seconds
    return {"machine_id": machine_id, "runner": "rescue-bench/1", "workload": workload,
            "outcome": "completed", "finished_at": iso(recorded), "phases": phases,
            "recorded_at": iso(recorded)}


class ValidationCase(unittest.TestCase):
    """The tuner and the orchestrator sharing one fake world, exactly as hub.py wires them."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.clock = Clock()
        self.feed = Feed(self.clock)
        cache = sidecar_main.SnapshotCache(
            {"enabled": True, "poll_interval_s": 3, "prefer": "ipmi", "host": HOSTS["x9"]},
            client_factory=lambda _config: InventoryClient(X9))
        self.cache = cache
        server = ThreadingHTTPServer(("127.0.0.1", 0), sidecar_main.handler_for(cache, self.feed.controller))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.sidecar_url = f"http://127.0.0.1:{server.server_port}"
        targets = {"x9": {"host": HOSTS["x9"], "access": "control", "driver": "auto", "description": ""}}
        self.hub = mcp.Hub({"hub": {"audit_log": str(self.dir / "audit.jsonl")}, "targets": targets})
        self.hub.console_audit = None
        self.driver = self.hub.drivers["x9"] = FakeDriver()
        self.config = hosted.AgentConfig(self.dir / "agent.conf", keys_path=self.dir / "keys.json")
        self.agents = hosted.AgentHost(self.hub, self.config, state_dir=self.dir / "agent")
        self.netboot = FakeNetboot()
        self.reports_path = self.dir / "reports.jsonl"
        # hub.py constructs the tuner first, the orchestrator second; the test world does the same.
        self.tuner = thermal_tuning.ThermalTuner(
            self.hub, self.agents, self.dir / "agent",
            sidecar=thermal_tuning.Sidecar(self.sidecar_url), clock=self.clock, settle_s=600)
        self.orchestrator = orchestration.ExperimentOrchestrator(
            self.hub, self.agents, self.dir / "agent",
            sidecar=orchestration.Sidecar(self.sidecar_url),
            netboot=self.netboot,
            telemetry=orchestration.SidecarTelemetry(orchestration.Sidecar(self.sidecar_url)),
            reports=orchestration.ReportStore(self.reports_path),
            clock=self.clock, boot_window_s=600, report_slack_s=120, stale_telemetry_s=90)

    # Helpers -------------------------------------------------------------

    def advance(self, seconds):
        """Move the shared clock in 30 s steps, feeding telemetry and polling both services like
        the deployment's two pollers do."""
        for _ in range(int(seconds // 30)):
            self.clock.now += 30
            self.feed.tick()
            self.orchestrator.poll_once()
            self.tuner.poll_once()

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

    def approve_experiment_step(self, experiment_id, user="alice", role="admin", approve=True):
        experiment = self.experiment(experiment_id)
        conversation = (experiment.get("pending") or {}).get("conversation")
        self.assertIsNotNone(conversation, "no experiment proposal is waiting")
        return self.agents.decide(conversation, approve, user=user, wait=True, role=role)

    def approve_plan(self, plan, user="alice", role="admin", approve=True):
        return self.agents.decide(plan["conversation"], approve, user=user, wait=True, role=role)

    def boot_and_report(self, experiment_id, cpu):
        """Approve the waiting boot, run the bench at the given temperature, post its report."""
        self.feed.cpu = cpu
        self.approve_experiment_step(experiment_id)
        experiment = self.experiment(experiment_id)
        self.assertEqual((experiment["pending"] or {}).get("stage"), "in-flight", experiment.get("detail"))
        self.advance(1500)
        recorded = self.clock.now
        self.post_report(report_line(self.experiment(experiment_id)["target_id"], "cpu-burn/1", recorded))
        self.advance(30)
        return recorded

    def suggest_and_validate(self, **kwargs):
        """A hot history produces the rule-based suggestion; validate it by measurement."""
        self.feed.cpu = 86.0        # CPU limit 85: the rule-based suggestion is cpu target 65
        self.advance(25 * 30)
        self.feed.cpu = 60.0
        options = {"workload": "cpu-burn/1", "image": "alpine-bench", "runs_per_arm": 1}
        options.update(kwargs)
        return self.tuner.validate("agent", **options)

    def drive_arm(self, experiment_id, state, cpus):
        """Drive one arm's runs: each entry in `cpus` is one boot's machine temperature, so a test
        controls exactly what each run of the arm measures."""
        for cpu in cpus:
            self.boot_and_report(experiment_id, cpu)
            self.advance(60)
        self.assertEqual(self.experiment(experiment_id)["state"],
                         "awaiting-change" if state == "baseline" else "awaiting-decision")

    def drive_baseline(self, experiment_id, cpu=66.0):
        self.boot_and_report(experiment_id, cpu)
        self.advance(60)

    def drive_to_decision(self, plan, experiment_id, baseline_cpu=66.0, batch_cpu=62.0, apply_change=True):
        """The full choreography: baseline measured cold-ish, the plan approval surfacing only at
        the change gate, the change applied by the person's approval, batch measured."""
        baseline = baseline_cpu if isinstance(baseline_cpu, (list, tuple)) else [baseline_cpu]
        batch = batch_cpu if isinstance(batch_cpu, (list, tuple)) else [batch_cpu]
        self.drive_arm(experiment_id, "baseline", baseline)
        experiment = self.experiment(experiment_id)
        self.assertEqual(experiment["state"], "awaiting-change")
        # The choreography opened the plan's approval after the baseline completed, not before.
        plan = self.tuner.get(plan["id"])
        self.assertEqual(plan["state"], "awaiting_approval")
        if apply_change:
            self.approve_plan(plan)
            plan = self.tuner.get(plan["id"])
            self.assertEqual(plan["state"], "settling")
        # The person confirms the change is in effect; the batch run measures it.
        self.approve_experiment_step(experiment_id)
        self.drive_arm(experiment_id, "batch", batch)
        experiment = self.experiment(experiment_id)
        self.assertEqual(experiment["state"], "awaiting-decision")
        return experiment


class ValidateTest(ValidationCase):
    def test_a_rule_based_suggestion_becomes_an_experiment_end_to_end(self):
        """The card's first step: the suggestion is the experiment's change-set, linked both ways,
        and the experiment — not the tuning machinery — owns the measurement."""
        self.tuner.set_mode(True, "alice")
        result = self.suggest_and_validate(note="CPU hit its limit under the nightly build")
        plan, experiment = result["plan"], result["experiment"]
        self.assertEqual(plan["state"], "preview")
        self.assertEqual(plan["validation"]["state"], "measuring")
        self.assertEqual(plan["validation"]["experiment"], experiment["id"])
        self.assertEqual(experiment["change"]["kind"], "thermal-plan")
        self.assertEqual(experiment["change"]["plan"], plan["id"])
        self.assertIn("65", experiment["change"]["description"])
        self.assertEqual(experiment["machine"]["board"], "X9DRi-LN4+")
        # The experiment owns the first step already: a boot proposal waits for a person, and
        # nothing — no power call, no netboot write — happened by itself.
        self.assertEqual((experiment["pending"] or {}).get("stage"), "awaiting_approval")
        self.assertEqual(self.driver.power_calls, [])
        self.assertEqual(self.netboot.writes, [])
        # And the tuning plan does NOT ask for application approval yet: the baseline must measure
        # the pre-change policy first, so the approval surfaces only when the change gate opens.
        self.assertIsNone(plan["conversation"])
        self.assertEqual((self.feed.controller.policy().get("targets") or {}), {})

    def test_validate_refuses_without_mode_without_suggestion_and_with_bad_arguments(self):
        with self.assertRaises(thermal_tuning.TuningError):
            self.tuner.validate("agent", workload="cpu-burn/1", image="alpine-bench")
        self.tuner.set_mode(True, "alice")
        with self.assertRaises(thermal_tuning.TuningError):     # no history yet: no suggestion
            self.tuner.validate("agent", workload="cpu-burn/1", image="alpine-bench")
        self.advance(25 * 30)
        self.feed.cpu = 86.0
        self.advance(25 * 30)
        with self.assertRaises(thermal_tuning.TuningError):     # not a catalog workload
            self.tuner.validate("agent", workload="disk-burn/1", image="alpine-bench")
        with self.assertRaises(thermal_tuning.TuningError):     # bad image id
            self.tuner.validate("agent", workload="cpu-burn/1", image="../etc")
        self.tuner.validate("agent", workload="cpu-burn/1", image="alpine-bench", runs_per_arm=1)
        with self.assertRaises(thermal_tuning.TuningError):     # one live experiment per server already
            self.tuner.validate("agent", workload="cpu-burn/1", image="alpine-bench")

    def test_measurement_supported_validation_records_the_evidence(self):
        self.tuner.set_mode(True, "alice")
        result = self.suggest_and_validate()
        plan, experiment_id = result["plan"], result["experiment"]["id"]
        experiment = self.drive_to_decision(plan, experiment_id, baseline_cpu=66.0, batch_cpu=60.0)
        # The batch ran measurably cooler: temperature improves, nothing regresses.
        self.assertEqual(experiment["summary"]["result"], "clean-improvement")
        self.orchestrator.decide(experiment_id, "keep", "alice")
        self.advance(30)
        plan = self.tuner.get(plan["id"])
        self.assertEqual(plan["validation"]["state"], "validated")
        evidence = plan["validation"]["evidence"]
        self.assertEqual(evidence["experiment"], experiment_id)
        self.assertEqual(evidence["decision"], "keep")
        self.assertIn("comparison", evidence)
        # The plan itself continues its normal lifecycle — applied mid-experiment, the settling
        # check still runs as the safety net; measurement validated improvement, rules watch bounds.
        # (It is usually already verified: the fake settle window passes inside the experiment's
        # boot cycles. Either way the change stays on the machine.)
        self.assertIn(plan["state"], ("settling", "verified", "unverified"))
        self.assertEqual((self.feed.controller.policy().get("targets") or {}), {"cpu": 65})

    def test_measurement_refuted_validation_is_withdrawn_with_evidence_and_never_stands(self):
        """The card's check: a suggestion the measurement refutes is withdrawn with the evidence
        attached, and the machine's policy ends where it started — the change never stands."""
        self.tuner.set_mode(True, "alice")
        before = copy_policy = dict(self.feed.controller.policy().get("targets") or {})
        result = self.suggest_and_validate()
        plan, experiment_id = result["plan"], result["experiment"]["id"]
        # The batch runs 20 °C hotter: the change made things worse, far beyond the noise floor.
        experiment = self.drive_to_decision(plan, experiment_id, baseline_cpu=66.0, batch_cpu=86.0)
        self.assertEqual(experiment["summary"]["result"], "clean-regression")
        self.orchestrator.decide(experiment_id, "revert", "alice")
        self.advance(30)
        plan = self.tuner.get(plan["id"])
        self.assertEqual(plan["validation"]["state"], "refuted")
        evidence = plan["validation"]["evidence"]
        self.assertEqual((evidence["experiment"], evidence["decision"]), (experiment_id, "revert"))
        # The rollback is proposed, not applied: restoring is the change machinery's own approval.
        rollback = next((p for p in self.tuner.status()["plans"] if p["kind"] == "rollback"), None)
        self.assertIsNotNone(rollback, "a refuted validation must propose the rollback")
        self.assertEqual(rollback["state"], "awaiting_approval")
        self.assertEqual(rollback["rollback_of"], plan["id"])
        # Approving it puts the pre-experiment policy back: the suggestion never stands.
        self.approve_plan(rollback)
        self.assertEqual(dict(self.feed.controller.policy().get("targets") or {}), before)
        self.assertEqual(copy_policy, {})

    def test_an_inconclusive_measurement_is_an_outcome_not_a_failure(self):
        """A machine too noisy to measure honestly: two runs per arm 12 °C apart inside each arm,
        so the run-to-run spread raises every noise floor past every delta. The verdict is
        inconclusive — a measurement outcome, not a failure — and nothing is rolled back."""
        self.tuner.set_mode(True, "alice")
        result = self.suggest_and_validate(runs_per_arm=2)
        plan, experiment_id = result["plan"], result["experiment"]["id"]
        experiment = self.drive_to_decision(plan, experiment_id,
                                            baseline_cpu=[60.0, 72.0], batch_cpu=[61.0, 73.0])
        self.assertEqual(experiment["summary"]["result"], "inconclusive")
        self.orchestrator.decide(experiment_id, "inconclusive", "alice")
        self.advance(30)
        plan = self.tuner.get(plan["id"])
        self.assertEqual(plan["validation"]["state"], "inconclusive")
        self.assertEqual(plan["validation"]["evidence"]["decision"], "inconclusive")
        # No rollback is proposed on an inconclusive outcome: nothing was refuted.
        self.assertFalse(any(p["kind"] == "rollback" for p in self.tuner.status()["plans"]))

    def test_a_confirmation_approved_without_applying_measures_nothing_and_says_so(self):
        """The self-honesty property: if the person confirms at the change gate without ever
        applying the plan, the batch arm measures the same policy as the baseline — and the
        validation cannot end validated or refuted, because the measurement never included
        the change. It ends incomplete with the reason."""
        self.tuner.set_mode(True, "alice")
        result = self.suggest_and_validate()
        plan, experiment_id = result["plan"], result["experiment"]["id"]
        # The plan approval surfaces at the gate but the person never approves it; they only
        # confirm at the experiment's gate. The batch runs the unchanged policy.
        experiment = self.drive_to_decision(plan, experiment_id, apply_change=False)
        self.orchestrator.decide(experiment_id, "inconclusive", "alice")
        self.advance(30)
        plan = self.tuner.get(plan["id"])
        self.assertEqual(plan["validation"]["state"], "incomplete")
        self.assertIn("never applied", plan["validation"]["detail"])
        # And the policy never changed anywhere in the flow.
        self.assertEqual((self.feed.controller.policy().get("targets") or {}), {})

    def test_a_declined_application_ends_the_validation_incomplete(self):
        """The person does not want the change at all: the experiment can never measure, and the
        validation says so honestly instead of waiting forever."""
        self.tuner.set_mode(True, "alice")
        result = self.suggest_and_validate()
        plan, experiment_id = result["plan"], result["experiment"]["id"]
        self.drive_baseline(experiment_id)
        plan = self.tuner.get(plan["id"])
        self.assertEqual(plan["state"], "awaiting_approval")
        self.approve_plan(plan, approve=False)
        self.advance(30)
        plan = self.tuner.get(plan["id"])
        self.assertEqual(plan["validation"]["state"], "incomplete")
        self.assertIn("declined", plan["validation"]["detail"])
        # And nothing automatic happened to the experiment: abandoning it is the person's call.
        self.assertEqual(self.experiment(experiment_id)["state"], "awaiting-change")

    def test_an_abandoned_experiment_ends_the_validation_incomplete(self):
        self.tuner.set_mode(True, "alice")
        result = self.suggest_and_validate()
        plan, experiment_id = result["plan"], result["experiment"]["id"]
        self.drive_baseline(experiment_id)
        self.orchestrator.abandon(experiment_id, "alice", reason="machine needed elsewhere")
        self.advance(30)
        plan = self.tuner.get(plan["id"])
        self.assertEqual(plan["validation"]["state"], "incomplete")
        self.assertIn("abandoned", plan["validation"]["detail"])

    def test_the_change_approval_never_surfaces_before_the_baseline_is_measured(self):
        """The ordering guarantee that keeps the baseline honest: even with the poller running,
        the tuning approval does not exist while the baseline arm is incomplete."""
        self.tuner.set_mode(True, "alice")
        result = self.suggest_and_validate()
        plan, experiment_id = result["plan"], result["experiment"]["id"]
        # Mid-baseline: the boot is in flight, the change gate is nowhere near.
        self.approve_experiment_step(experiment_id)
        self.advance(600)
        plan = self.tuner.get(plan["id"])
        self.assertEqual(plan["state"], "preview")
        self.assertIsNone(plan["conversation"])
        self.assertEqual((self.feed.controller.policy().get("targets") or {}), {})


class ValidateRouteTest(ValidationCase):
    def route(self, method, path, body=None, role="operator", user="alice"):
        return self.tuner.route(method, path, lambda: body or {}, user, role)

    def test_validate_route_creates_and_gates(self):
        self.tuner.set_mode(True, "alice")
        self.feed.cpu = 86.0
        self.advance(25 * 30)
        status, body = self.route("POST", "thermal/validate",
                                  {"workload": "cpu-burn/1", "image": "alpine-bench", "runs_per_arm": 1})
        self.assertEqual(status, 201)
        self.assertEqual(body["experiment"]["change"]["kind"], "thermal-plan")
        # A viewer cannot start a validation.
        self.feed.cpu = 86.0
        self.advance(25 * 30)
        status, _ = self.route("POST", "thermal/validate",
                               {"workload": "cpu-burn/1", "image": "alpine-bench"}, role="viewer")
        self.assertEqual(status, 403)
        # The plan reads back with its validation link.
        plan_id = body["plan"]["id"]
        status, fetched = self.route("GET", f"thermal/plans/{plan_id}", role="viewer")
        self.assertEqual(status, 200)
        self.assertEqual(fetched["plan"]["validation"]["experiment"], body["experiment"]["id"])


if __name__ == "__main__":
    unittest.main()
