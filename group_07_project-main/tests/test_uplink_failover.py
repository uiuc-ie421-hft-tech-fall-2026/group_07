"""scripts/uplink_failover.py: the rule with fake commands, then a real switch-over between two
uplinks built from network namespaces (root only; skipped elsewhere)."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "uplink_failover.py"
sys.path.insert(0, str(SCRIPT.parent))
import uplink_failover as uplink  # noqa: E402


def config(**changes):
    values = {"ENABLE": "1", "PRIMARY_IFACE": "end0", "BACKUP_IFACE": "wwan0", "TARGET": "203.0.113.7",
              "WG_IFACE": "wg0", "STATUS_PATH": changes.pop("STATUS_PATH")}
    values.update(changes)
    return uplink.check({**uplink.DEFAULTS, **values})


class FakeHost:
    """Answers ping, ip and wg like a hub whose LAN can be cut."""

    def __init__(self):
        self.up = {"end0": True, "wwan0": True}
        self.route = None
        self.calls = []
        self.handshake = 0

    def __call__(self, argv, **kwargs):
        self.calls.append(argv)
        reply = lambda out="", code=0: subprocess.CompletedProcess(argv, code, out, "")
        if argv[0] == "ping":
            iface = argv[argv.index("-I") + 1]
            return reply("64 bytes: icmp_seq=1 ttl=64 time=12.3 ms\n") if self.up[iface] else reply(code=1)
        if argv[:4] == ["ip", "-4", "route", "show"]:
            return reply("default via 192.168.1.1 dev end0 proto dhcp\n" if argv[-1] == "end0" else "")
        if argv[:4] == ["ip", "-4", "route", "get"]:
            return reply(f"203.0.113.7 dev {self.route or 'end0'} src 192.168.1.20\n")
        if argv[:4] == ["ip", "-4", "route", "replace"]:
            self.route = argv[argv.index("dev") + 1]
            return reply()
        if argv[0] == "wg":
            return reply(f"pubkey=\t{self.handshake}\n")
        raise AssertionError(argv)


class ScriptedEvidence:
    """Independent probe, gateway, route and handshake evidence for the injected-clock rule tests.

    Only `ip route replace` goes through the command runner; every other observation is injected
    directly so a test can contradict one piece of evidence (for example, a saved backup selection
    while the real route is primary) without constructing a special shell transcript.
    """

    def __init__(self):
        self.probe_queue = {"end0": [], "wwan0": []}
        self.probe_default = {"end0": (True, 12.3), "wwan0": (True, 45.6)}
        self.gateways = {"end0": "192.168.1.1", "wwan0": None}
        self.route = "end0"
        self.handshake = 20
        self.route_commands = []
        self.probe_calls = []

    def probe(self, iface):
        self.probe_calls.append(iface)
        outcome = self.probe_queue[iface].pop(0) if self.probe_queue[iface] else self.probe_default[iface]
        if isinstance(outcome, tuple):
            return outcome
        return outcome, ((self.probe_default[iface][1]) if outcome else None)

    def gateway(self, iface):
        return self.gateways[iface]

    def route_device(self):
        return self.route

    def handshake_age(self):
        return self.handshake

    def run(self, argv, **kwargs):
        if argv[:4] == ["ip", "-4", "route", "replace"]:
            self.route = argv[argv.index("dev") + 1]
            self.route_commands.append(list(argv))
            return subprocess.CompletedProcess(argv, 0, "", "")
        raise AssertionError(argv)


class RuleTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.status = Path(self.temp.name) / "status.json"
        self.host = FakeHost()
        self.now = [1_800_000_000.0]
        self.make()

    def make(self, **changes):
        self.uplinks = uplink.Uplinks(config(STATUS_PATH=str(self.status), **changes), run=self.host,
                                      clock=lambda: self.now[0])

    def round(self):
        self.now[0] += 5
        return self.uplinks.once()

    def test_switches_after_misses_and_back_after_answers(self):
        state = self.round()
        self.assertEqual((state["active"], state["active_iface"], self.host.route), ("primary", "end0", "end0"))
        self.assertIn(["ip", "-4", "route", "replace", "203.0.113.7/32", "via", "192.168.1.1", "dev", "end0"],
                      self.host.calls)
        self.host.up["end0"] = False
        self.round()
        self.round()
        self.assertEqual(self.uplinks.state["active"], "primary", "two misses are not enough")
        state = self.round()
        self.assertEqual((state["active"], self.host.route), ("backup", "wwan0"))
        # A modem without a gateway gets the route on the device alone.
        self.assertIn(["ip", "-4", "route", "replace", "203.0.113.7/32", "dev", "wwan0"], self.host.calls)
        self.assertEqual(state["switches"][0]["reason"], "the LAN missed 3 probes in a row")
        self.host.up["end0"] = True
        self.round()
        self.round()
        self.assertEqual(self.uplinks.state["active"], "backup")
        state = self.round()
        self.assertEqual((state["active"], self.host.route), ("primary", "end0"))
        self.assertEqual([s["to"] for s in state["switches"]], ["primary", "backup", "primary"])
        self.assertEqual(json.loads(self.status.read_text())["active"], "primary")

    def test_no_switch_to_a_modem_that_does_not_answer_either(self):
        self.round()
        self.host.up.update(end0=False, wwan0=False)
        for _ in range(5):
            state = self.round()
        self.assertEqual((state["active"], state["reachable"]), ("primary", False))

    def test_status_reports_the_tunnel_and_survives_a_restart(self):
        self.host.handshake = int(self.now[0]) - 40
        state = self.round()
        self.assertEqual(state["wg"], {"iface": "wg0", "handshake_age_s": 45, "up": True})
        self.assertEqual(state["rtt_ms"], 12.3)
        self.assertTrue(state["reachable"])
        self.host.handshake = int(self.now[0]) - 400
        state = self.round()
        self.assertFalse(state["wg"]["up"])
        self.assertFalse(state["reachable"], "a live carrier or ICMP answer is not service health")
        self.make()   # kvm-uplink restarted: it keeps the active uplink and its history
        self.assertEqual(self.uplinks.state["active"], "primary")
        self.host.handshake = 0
        state = self.round()
        self.assertEqual(state["wg"], {"iface": "wg0", "handshake_age_s": None, "up": False})
        self.assertFalse(state["reachable"])

    def test_route_changed_to_other_uplink_is_reconciled(self):
        self.round()
        self.host.route = "wwan0"  # A manual change or lost host route now selects the backup.
        state = self.round()
        self.assertEqual((state["active"], state["active_iface"], self.host.route),
                         ("primary", "end0", "end0"))
        self.assertEqual(state["switches"][0]["reason"], "start: the LAN answers")

    def test_config_is_checked(self):
        for changes, message in (({"TARGET": "vpn.example"}, "IPv4"), ({"BACKUP_IFACE": "end0"}, "differ"),
                                 ({"PRIMARY_IFACE": "eth0; reboot"}, "interface"), ({"FAIL_AFTER": "0"}, "between")):
            with self.subTest(changes=changes), self.assertRaisesRegex(uplink.ConfigError, message):
                config(STATUS_PATH="x", **changes)
        path = Path(self.temp.name) / "uplink.conf"
        example = (ROOT / "config" / "uplink.conf.example").read_text()
        self.assertFalse(uplink.read_config_text(example)["ENABLE"], "the example as copied is off and valid")
        with self.assertRaisesRegex(uplink.ConfigError, "TARGET"):
            uplink.read_config_text(example.replace("ENABLE=0", "ENABLE=1"))
        path.write_text("ENABLE=1\nTARGET=203.0.113.7\nPASSWORD=x\n")
        with self.assertRaisesRegex(uplink.ConfigError, "unknown setting 'PASSWORD'"):
            uplink.read_config(path)

    def test_stop_while_on_modem_restores_lan_when_lan_answers(self):
        self.round()
        self.host.up["end0"] = False
        for _ in range(3):
            state = self.round()
        self.assertEqual((state["active"], self.host.route), ("backup", "wwan0"))
        self.host.up["end0"] = True
        self.now[0] += 5
        state = self.uplinks.stop()
        self.assertEqual((state["active"], state["active_iface"], self.host.route),
                         ("primary", "end0", "end0"))
        self.assertEqual(state["switches"][0]["reason"], "stop: the LAN answers")
        self.assertEqual(json.loads(self.status.read_text())["active"], "primary")

    def test_stop_while_on_modem_keeps_modem_when_lan_is_still_down(self):
        self.round()
        self.host.up["end0"] = False
        for _ in range(3):
            state = self.round()
        self.assertEqual((state["active"], self.host.route), ("backup", "wwan0"))
        switches_before = len(state["switches"])
        self.now[0] += 5
        state = self.uplinks.stop()
        self.assertEqual((state["active"], state["active_iface"], self.host.route),
                         ("backup", "wwan0", "wwan0"))
        self.assertEqual(len(state["switches"]), switches_before,
                         "stopping during a live LAN outage must not move the route to a dead LAN")
        self.assertEqual(json.loads(self.status.read_text())["active"], "backup")

    def test_stop_while_already_on_primary_does_nothing(self):
        state = self.round()
        calls_before = len(self.host.calls)
        self.uplinks.stop()
        # Only route_device() is checked; no probe or route replace is issued.
        self.assertEqual(len(self.host.calls), calls_before + 1)
        self.assertEqual(self.host.calls[-1][:4], ["ip", "-4", "route", "get"])
        self.assertEqual(self.host.route, "end0")

    def test_main_run_sigterm_while_on_modem_moves_route_back_if_lan_answers(self):
        import signal
        conf = Path(self.temp.name) / "uplink.conf"
        conf.write_text(
            f"ENABLE=1\nPRIMARY_IFACE=end0\nBACKUP_IFACE=wwan0\nTARGET=203.0.113.7\n"
            f"INTERVAL_S=5\nFAIL_AFTER=2\nRECOVER_AFTER=5\nPING_TIMEOUT_S=1\n"
            f"STATUS_PATH={self.status}\n"
        )
        rounds = [0]

        def fake_sleep(_seconds):
            rounds[0] += 1
            self.now[0] += 5
            if rounds[0] == 1:
                self.host.up["end0"] = False
            elif rounds[0] == 3:
                # Now on backup (wwan0); bring LAN back and stop the service immediately.
                self.assertEqual(self.host.route, "wwan0")
                self.host.up["end0"] = True
                os.kill(os.getpid(), signal.SIGTERM)

        old_env = os.environ.get("KVM_UPLINK_CONF")
        os.environ["KVM_UPLINK_CONF"] = str(conf)
        try:
            rc = uplink.main(["run"], run=self.host, sleep=fake_sleep, clock=lambda: self.now[0])
        finally:
            if old_env is None:
                os.environ.pop("KVM_UPLINK_CONF", None)
            else:
                os.environ["KVM_UPLINK_CONF"] = old_env
        self.assertEqual(rc, 0)
        self.assertEqual(self.host.route, "end0")
        saved = json.loads(self.status.read_text())
        self.assertEqual((saved["active"], saved["active_iface"]), ("primary", "end0"))
        self.assertEqual(saved["switches"][0]["reason"], "stop: the LAN answers")

    def test_main_run_sigterm_while_on_modem_keeps_modem_if_lan_still_down(self):
        import signal
        conf = Path(self.temp.name) / "uplink.conf"
        conf.write_text(
            f"ENABLE=1\nPRIMARY_IFACE=end0\nBACKUP_IFACE=wwan0\nTARGET=203.0.113.7\n"
            f"INTERVAL_S=5\nFAIL_AFTER=2\nRECOVER_AFTER=5\nPING_TIMEOUT_S=1\n"
            f"STATUS_PATH={self.status}\n"
        )
        rounds = [0]

        def fake_sleep(_seconds):
            rounds[0] += 1
            self.now[0] += 5
            if rounds[0] == 1:
                self.host.up["end0"] = False
            elif rounds[0] == 3:
                self.assertEqual(self.host.route, "wwan0")
                os.kill(os.getpid(), signal.SIGTERM)

        old_env = os.environ.get("KVM_UPLINK_CONF")
        os.environ["KVM_UPLINK_CONF"] = str(conf)
        try:
            rc = uplink.main(["run"], run=self.host, sleep=fake_sleep, clock=lambda: self.now[0])
        finally:
            if old_env is None:
                os.environ.pop("KVM_UPLINK_CONF", None)
            else:
                os.environ["KVM_UPLINK_CONF"] = old_env
        self.assertEqual(rc, 0)
        self.assertEqual(self.host.route, "wwan0")
        saved = json.loads(self.status.read_text())
        self.assertEqual((saved["active"], saved["active_iface"]), ("backup", "wwan0"))

    def test_sigterm_before_the_wait_does_not_sleep_the_full_interval(self):
        import inspect
        import signal
        conf = Path(self.temp.name) / "uplink.conf"
        conf.write_text(
            f"ENABLE=1\nPRIMARY_IFACE=end0\nBACKUP_IFACE=wwan0\nTARGET=203.0.113.7\n"
            f"INTERVAL_S=2\nFAIL_AFTER=2\nRECOVER_AFTER=5\nPING_TIMEOUT_S=1\n"
            f"STATUS_PATH={self.status}\n"
        )
        lines, start = inspect.getsourcelines(uplink.main)
        target = [start + i for i, line in enumerate(lines)
                  if line.strip() == "in_sleep[0] = True"][-1]
        fired = []

        def tracer(frame, event, _arg):
            if frame.f_code is not uplink.main.__code__:
                return None
            # The stop request lands after the loop has decided to wait but before the wait
            # is entered. A level-triggered stop event must still make that wait return at once.
            if event == "line" and frame.f_lineno == target and not fired:
                fired.append(1)
                os.kill(os.getpid(), signal.SIGTERM)
            return tracer

        old_env = os.environ.get("KVM_UPLINK_CONF")
        old_trace = sys.gettrace()
        os.environ["KVM_UPLINK_CONF"] = str(conf)
        started = time.monotonic()
        try:
            sys.settrace(tracer)
            rc = uplink.main(["run"], run=self.host, clock=lambda: self.now[0])
        finally:
            sys.settrace(old_trace)
            if old_env is None:
                os.environ.pop("KVM_UPLINK_CONF", None)
            else:
                os.environ["KVM_UPLINK_CONF"] = old_env
        elapsed = time.monotonic() - started
        self.assertTrue(fired)
        self.assertEqual(rc, 0)
        self.assertLess(elapsed, 1.5, "an already-requested stop must not wait for INTERVAL_S")

    def test_sigterm_as_sleep_ends_still_restores_the_lan_route(self):
        import inspect
        import signal
        conf = Path(self.temp.name) / "uplink.conf"
        conf.write_text(
            f"ENABLE=1\nPRIMARY_IFACE=end0\nBACKUP_IFACE=wwan0\nTARGET=203.0.113.7\n"
            f"INTERVAL_S=5\nFAIL_AFTER=2\nRECOVER_AFTER=5\nPING_TIMEOUT_S=1\n"
            f"STATUS_PATH={self.status}\n"
        )
        rounds = [0]

        def fake_sleep(_seconds):
            rounds[0] += 1
            self.now[0] += 5
            if rounds[0] == 1:
                self.host.up["end0"] = False
            elif rounds[0] == 3:
                self.assertEqual(self.host.route, "wwan0")
                self.host.up["end0"] = True

        lines, start = inspect.getsourcelines(uplink.main)
        target = [start + i for i, line in enumerate(lines)
                  if line.strip() == "in_sleep[0] = False"][-1]
        fired = []

        def tracer(frame, event, _arg):
            if frame.f_code is not uplink.main.__code__:
                return None
            if event == "line" and frame.f_lineno == target and rounds[0] == 3 and not fired:
                fired.append(1)
                os.kill(os.getpid(), signal.SIGTERM)
            return tracer

        old_env = os.environ.get("KVM_UPLINK_CONF")
        old_trace = sys.gettrace()
        os.environ["KVM_UPLINK_CONF"] = str(conf)
        try:
            sys.settrace(tracer)
            rc = uplink.main(["run"], run=self.host, sleep=fake_sleep, clock=lambda: self.now[0])
        finally:
            sys.settrace(old_trace)
            if old_env is None:
                os.environ.pop("KVM_UPLINK_CONF", None)
            else:
                os.environ["KVM_UPLINK_CONF"] = old_env
        self.assertTrue(fired)
        self.assertEqual(rc, 0)
        self.assertEqual(self.host.route, "end0")
        saved = json.loads(self.status.read_text())
        self.assertEqual((saved["active"], saved["active_iface"]), ("primary", "end0"))


class InjectedEvidenceTest(unittest.TestCase):
    """The same rule replayed one tick at a time with independently controlled evidence."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.status = Path(self.temp.name) / "status.json"
        self.evidence = ScriptedEvidence()
        self.now = [1_800_000_000.0]
        self.make()

    def make(self):
        self.uplinks = uplink.Uplinks(config(STATUS_PATH=str(self.status)), run=self.evidence.run,
                                      clock=lambda: self.now[0], probe=self.evidence.probe,
                                      gateway=self.evidence.gateway, route_device=self.evidence.route_device,
                                      handshake_age=self.evidence.handshake_age)

    def round(self):
        self.now[0] += 5
        return self.uplinks.once()

    def start_primary(self):
        state = self.round()
        self.assertEqual((state["active"], state["active_iface"], self.evidence.route), ("primary", "end0", "end0"))
        return state

    def assert_only_target_host_route_written(self):
        for command in self.evidence.route_commands:
            self.assertEqual(command[:4], ["ip", "-4", "route", "replace"])
            self.assertEqual(command[4], "203.0.113.7/32")
            self.assertNotIn("default", command, "the primary management/default route must be untouched")

    def test_transient_failure_and_sustained_changes_each_make_one_transition(self):
        state = self.start_primary()
        transitions = len(state["switches"])

        self.evidence.probe_queue["end0"] += [False, True, False, True]
        for _ in range(4):
            state = self.round()
            self.assertEqual(state["active"], "primary")
            self.assertEqual(len(state["switches"]), transitions, "a transient miss must not oscillate")

        self.evidence.probe_queue["end0"] += [False] * 5
        for tick in range(5):
            state = self.round()
            self.assertEqual(state["active"], "primary" if tick < 2 else "backup")
            self.assertEqual(len(state["switches"]), transitions + (1 if tick >= 2 else 0))
        self.assertEqual(state["switches"][0]["reason"], "the LAN missed 3 probes in a row")

        before_recovery = len(state["switches"])
        self.evidence.probe_queue["end0"] += [True] * 5
        for tick in range(5):
            state = self.round()
            self.assertEqual(state["active"], "backup" if tick < 2 else "primary")
            self.assertEqual(len(state["switches"]), before_recovery + (1 if tick >= 2 else 0))
        self.assertEqual(state["switches"][0]["reason"], "the LAN answered 3 probes in a row")
        self.assert_only_target_host_route_written()

    def test_restart_discards_stale_failure_and_recovery_counts(self):
        self.start_primary()
        self.evidence.probe_queue["end0"] += [False, False]
        self.round()
        state = self.round()
        self.assertEqual(state["interfaces"]["primary"]["failures"], 2)

        self.make()   # process restart: the status file remains, but its consecutive counts are stale
        self.assertEqual(self.uplinks.state["interfaces"]["primary"]["failures"], 0)
        self.evidence.probe_queue["end0"].append(False)
        state = self.round()
        self.assertEqual(state["active"], "primary", "one fresh miss added to two stale misses must not fail over")
        self.evidence.probe_queue["end0"] += [False, False]
        self.round()
        state = self.round()
        self.assertEqual(state["active"], "backup")

        self.evidence.probe_queue["end0"] += [True, True]
        self.round()
        state = self.round()
        self.assertEqual(state["interfaces"]["primary"]["successes"], 2)
        self.make()
        self.assertEqual(self.uplinks.state["interfaces"]["primary"]["successes"], 0)
        self.evidence.probe_queue["end0"].append(True)
        state = self.round()
        self.assertEqual(state["active"], "backup", "one fresh answer added to two stale answers must not recover")
        state = self.round()
        state = self.round()
        self.assertEqual(state["active"], "primary")

    def test_restart_preserves_the_path_boundary_for_handshake_evidence(self):
        self.start_primary()
        self.evidence.probe_queue["end0"] += [False, False, False]
        self.round()
        self.round()
        state = self.round()
        self.assertEqual(state["active"], "backup")

        self.make()   # a restart must not make the pre-failover handshake look like backup evidence
        state = self.round()
        self.assertEqual(state["active"], "backup")
        self.assertFalse(state["wg"]["up"])
        self.assertFalse(state["reachable"])
        self.evidence.handshake = 2
        state = self.round()
        self.assertEqual(state["active"], "backup")
        self.assertTrue(state["wg"]["up"])
        self.assertTrue(state["reachable"])

    def test_saved_backup_state_with_primary_route_is_reconciled_once(self):
        self.status.write_text(json.dumps({
            "active": "backup", "since": "2026-12-19T00:00:00Z", "switches": [],
            "interfaces": {
                "primary": {"iface": "end0", "ok": False, "failures": 99, "successes": 0},
                "backup": {"iface": "wwan0", "ok": True, "failures": 0, "successes": 99}}}))
        self.make()
        self.assertEqual(self.uplinks.state["interfaces"]["primary"]["failures"], 0)
        self.assertEqual(self.uplinks.state["interfaces"]["backup"]["successes"], 0)

        state = self.round()
        self.assertEqual((state["active"], state["active_iface"], self.evidence.route), ("primary", "end0", "end0"))
        self.assertEqual(len(state["switches"]), 1)
        state = self.round()
        self.assertEqual(len(state["switches"]), 1, "the same sustained evidence must not be reconciled repeatedly")
        self.assert_only_target_host_route_written()

    def test_external_route_change_is_reconciled_once_without_touching_default_routes(self):
        self.start_primary()
        self.evidence.route = "wwan0"   # an operator, DHCP script or other tool moved the endpoint route
        state = self.round()
        self.assertEqual((state["active"], state["active_iface"], self.evidence.route), ("primary", "end0", "end0"))
        self.assertEqual(len(state["switches"]), 2)
        state = self.round()
        self.assertEqual(len(state["switches"]), 2)
        self.assert_only_target_host_route_written()

    def test_negative_handshake_age_is_not_fresh_evidence(self):
        # A backward clock step on a Pi without a battery-backed RTC can make the newest
        # handshake timestamp appear to be in the future. That is unknown evidence, not freshness.
        self.evidence.handshake = -5
        state = self.round()
        self.assertIsNone(state["wg"]["handshake_age_s"])
        self.assertFalse(state["wg"]["up"])
        self.assertFalse(state["reachable"])

    def test_failed_route_probe_does_not_reconcile_or_rewrite_the_route(self):
        state = self.start_primary()
        transitions = len(state["switches"])
        commands_before = len(self.evidence.route_commands)

        self.evidence.route = None   # ip route get failed or returned no device: the route is unknown
        state = self.round()
        self.assertEqual(len(state["switches"]), transitions)
        self.assertEqual(len(self.evidence.route_commands), commands_before)
        self.assertEqual(state["active"], "primary")
        self.assertEqual(state["route_probe"]["device"], None)
        self.assertFalse(state["route_probe"]["ok"])
        self.assertIn("error", state["route_probe"])

        state = self.round()
        self.assertEqual(len(state["switches"]), transitions,
                         "an unknown route must not cause the same reconciliation every tick")
        self.assertEqual(len(self.evidence.route_commands), commands_before)

    def test_dead_tunnel_peer_is_not_healthy_and_does_not_oscillate(self):
        self.evidence.handshake = None   # both uplinks answer ICMP, but the WireGuard peer never completes a handshake
        state = self.round()
        self.assertEqual((state["active"], state["active_iface"]), ("primary", "end0"))
        self.assertTrue(state["interfaces"]["primary"]["ok"])
        self.assertEqual(state["wg"], {"iface": "wg0", "handshake_age_s": None, "up": False})
        self.assertFalse(state["reachable"], "carrier/ICMP health must not be reported as service health")
        transitions = len(state["switches"])
        for _ in range(6):
            state = self.round()
            self.assertEqual((state["active"], state["reachable"]), ("primary", False))
            self.assertEqual(len(state["switches"]), transitions, "a dead peer is not evidence that flapping helps")

    def test_fresh_handshake_from_before_failover_does_not_prove_the_backup(self):
        self.start_primary()
        self.evidence.probe_queue["end0"] += [False, False, False]
        self.round()
        self.round()
        state = self.round()
        self.assertEqual((state["active"], state["active_iface"]), ("backup", "wwan0"))
        self.assertEqual(state["wg"]["handshake_age_s"], 20)
        self.assertFalse(state["wg"]["up"], "the fresh handshake predates the backup path")
        self.assertFalse(state["reachable"])

    def test_stale_backup_handshake_does_not_count_as_service_recovery(self):
        self.start_primary()
        cut_at = self.now[0]
        self.evidence.handshake = 300
        self.evidence.probe_queue["end0"] += [False, False, False]
        self.round()
        self.round()
        state = self.round()
        self.assertEqual((state["active"], state["active_iface"]), ("backup", "wwan0"))
        self.assertTrue(state["interfaces"]["backup"]["ok"])
        self.assertFalse(state["reachable"], "a stale backup handshake is not recovered service")

        self.evidence.probe_queue["end0"] += [True, True, True]
        state = self.round()
        self.assertEqual((state["active"], state["reachable"]), ("backup", False))
        state = self.round()
        self.assertEqual((state["active"], state["reachable"]), ("backup", False))
        state = self.round()
        self.assertEqual(state["active"], "primary")
        self.assertFalse(state["reachable"], "moving the host route back is not by itself service recovery")
        self.evidence.handshake = 2   # newer than the restoration; a 20 s-old handshake would predate it
        state = self.round()
        self.assertTrue(state["reachable"])
        self.assertEqual(self.now[0] - cut_at, 35,
                         "5 s ticks: three failure probes, three recovery probes and one fresh-handshake observation")


def netns_availability():
    """(available, exact skip reason) without touching any host route or real tunnel."""
    if not hasattr(os, "geteuid"):
        return False, "network namespaces need a Linux/Unix effective uid"
    missing = [tool for tool in ("ip", "ping") if not shutil.which(tool)]
    if missing:
        return False, "missing required namespace tools: " + ", ".join(missing)
    if os.geteuid() != 0:
        return False, f"needs root/CAP_SYS_ADMIN for disposable network namespaces (effective uid {os.geteuid()})"
    name = f"kvmprobe{os.getpid()}"
    add = subprocess.run(["ip", "netns", "add", name], capture_output=True, text=True)
    if add.returncode != 0:
        reason = (add.stderr or add.stdout or "unknown ip netns add failure").strip()
        return False, f"cannot create disposable network namespace {name!r}: {reason}"
    delete = subprocess.run(["ip", "netns", "del", name], capture_output=True, text=True)
    if delete.returncode != 0:
        reason = (delete.stderr or delete.stdout or "unknown ip netns del failure").strip()
        return False, f"created but could not delete disposable network namespace {name!r}: {reason}"
    return True, ""


SERVICE_SOURCE = (
    "import socket, sys\n"
    "label = sys.argv[1]\n"
    "listener = socket.socket()\n"
    "listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)\n"
    "listener.bind(('10.91.9.9', 9191))\n"
    "listener.listen(8)\n"
    "while True:\n"
    "    conn, _ = listener.accept()\n"
    "    try:\n"
    "        conn.sendall(label.encode() + b'\\n')\n"
    "    finally:\n"
    "        conn.close()\n"
)
CLIENT_SOURCE = (
    "import socket\n"
    "conn = socket.create_connection(('10.91.9.9', 9191), timeout=1)\n"
    "try:\n"
    "    print(conn.recv(32).decode().strip())\n"
    "finally:\n"
    "    conn.close()\n"
)

NETNS_AVAILABLE, NETNS_SKIP_REASON = netns_availability()


@unittest.skipUnless(NETNS_AVAILABLE, NETNS_SKIP_REASON or "network namespaces unavailable")
class NamespaceFailoverTest(unittest.TestCase):
    """hub --(lan)-- router A, hub --(wwan)-- router B; both answer as the WireGuard endpoint
    10.91.9.9. Cutting the LAN link moves the endpoint's route to the modem; restoring it moves it back."""

    def sh(self, *argv, check=True):
        result = subprocess.run(list(argv), capture_output=True, text=True, timeout=30)
        if check and result.returncode != 0:
            self.fail(f"{' '.join(argv)}: {result.stderr}")
        return result

    def setUp(self):
        tag = str(os.getpid() % 100000)
        self.hub, self.lan, self.wan = f"kvh{tag}", f"kvl{tag}", f"kvw{tag}"
        for ns in (self.hub, self.lan, self.wan):
            self.sh("ip", "netns", "add", ns)
            self.addCleanup(subprocess.run, ["ip", "netns", "del", ns], capture_output=True)
            self.sh("ip", "-n", ns, "link", "set", "lo", "up")
        self.eth, self.wwan = f"he{tag}", f"hw{tag}"
        for hub_side, router_side, router, subnet in ((self.eth, f"re{tag}", self.lan, "10.91.1"),
                                                      (self.wwan, f"rw{tag}", self.wan, "10.91.2")):
            self.sh("ip", "link", "add", hub_side, "netns", self.hub, "type", "veth", "peer", "name", router_side,
                    "netns", router)
            self.sh("ip", "-n", self.hub, "addr", "add", f"{subnet}.2/24", "dev", hub_side)
            self.sh("ip", "-n", router, "addr", "add", f"{subnet}.1/24", "dev", router_side)
            self.sh("ip", "-n", router, "addr", "add", "10.91.9.9/32", "dev", "lo")
            self.sh("ip", "-n", self.hub, "link", "set", hub_side, "up")
            self.sh("ip", "-n", router, "link", "set", router_side, "up")
        self.router_eth = f"re{tag}"
        self.sh("ip", "-n", self.hub, "route", "add", "default", "via", "10.91.1.1", "dev", self.eth, "metric", "100")
        self.sh("ip", "-n", self.hub, "route", "add", "default", "via", "10.91.2.1", "dev", self.wwan, "metric", "200")
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.conf = Path(self.temp.name) / "uplink.conf"
        self.status = Path(self.temp.name) / "status.json"
        self.conf.write_text(f"ENABLE=1\nPRIMARY_IFACE={self.eth}\nBACKUP_IFACE={self.wwan}\nTARGET=10.91.9.9\n"
                             f"INTERVAL_S=1\nFAIL_AFTER=2\nRECOVER_AFTER=2\nPING_TIMEOUT_S=1\nSTATUS_PATH={self.status}\n")
        self.services = [self.start_service(self.lan, "lan"), self.start_service(self.wan, "wan")]

    @staticmethod
    def stop_service(process):
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)

    def start_service(self, namespace, label):
        process = subprocess.Popen(["ip", "netns", "exec", namespace, sys.executable, "-c", SERVICE_SOURCE, label],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(self.stop_service, process)
        return process

    def once(self):
        result = subprocess.run(["ip", "netns", "exec", self.hub, sys.executable, str(SCRIPT), "once"],
                                capture_output=True, text=True, timeout=60,
                                env={**os.environ, "KVM_UPLINK_CONF": str(self.conf)})
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    @staticmethod
    def stop_failover(process, log):
        if process.poll() is None:
            process.terminate()
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        log.close()

    def start_failover(self):
        log = open(Path(self.temp.name) / "kvm-uplink.log", "w")
        process = subprocess.Popen(["ip", "netns", "exec", self.hub, sys.executable, str(SCRIPT), "run"],
                                   stdout=log, stderr=subprocess.STDOUT,
                                   env={**os.environ, "KVM_UPLINK_CONF": str(self.conf)})
        self.addCleanup(self.stop_failover, process, log)
        return process

    def read_status(self):
        try:
            return json.loads(self.status.read_text())
        except (OSError, ValueError):
            return {}

    def wait_for_active_service(self, active, service, timeout):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            state = self.read_status()
            if state.get("active") == active and self.service_role() == service:
                return state
            time.sleep(0.05)
        return None

    def wait_for_primary_count(self, key, target, timeout=20):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            state = self.read_status()
            entry = (state.get("interfaces") or {}).get("primary") or {}
            if entry.get(key, 0) >= target:
                return state
            time.sleep(0.05)
        return None

    def leaves_by(self):
        route = self.sh("ip", "-n", self.hub, "route", "get", "10.91.9.9").stdout
        return route.split(" dev ")[1].split()[0]

    def reaches_endpoint(self):
        return self.sh("ip", "netns", "exec", self.hub, "ping", "-n", "-c", "1", "-W", "1", "10.91.9.9",
                       check=False).returncode == 0

    def service_role(self):
        result = self.sh("ip", "netns", "exec", self.hub, sys.executable, "-c", CLIENT_SOURCE,
                         check=False)
        return result.stdout.strip() if result.returncode == 0 else None

    def wait_for_service(self, expected, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.service_role() == expected:
                return True
            time.sleep(0.05)
        return False

    def default_routes(self):
        return self.sh("ip", "-n", self.hub, "-4", "route", "show", "default").stdout

    def test_cutting_the_lan_moves_the_endpoint_to_the_modem_and_back(self):
        self.assertTrue(self.wait_for_service("lan"), "the LAN fixture service did not start")
        initial_defaults = self.default_routes()
        process = self.start_failover()
        state = self.wait_for_active_service("primary", "lan", timeout=8)
        self.assertIsNotNone(state, "the failover daemon did not select the primary service")
        self.assertEqual(process.poll(), None, "the failover daemon exited during startup")
        self.assertEqual(self.leaves_by(), self.eth)
        self.assertEqual(self.service_role(), "lan")

        cut_started = time.monotonic()
        self.sh("ip", "-n", self.lan, "link", "set", self.router_eth, "down")   # the site LAN fails
        state = self.wait_for_active_service("backup", "wan", timeout=60)
        failover_elapsed = time.monotonic() - cut_started if state else None
        self.assertIsNotNone(failover_elapsed, "the backup service never answered after the LAN cut")
        self.assertLess(failover_elapsed, 60, "the plan's acceptance: reachable over backup within 60 s")
        self.assertEqual((state["active"], state["active_iface"]), ("backup", self.wwan))
        self.assertEqual(self.leaves_by(), self.wwan)
        self.assertTrue(self.reaches_endpoint(), "the endpoint also answers ICMP over the modem")
        transitions_after_cut = len(state["switches"])
        failures_at_cut = state["interfaces"]["primary"]["failures"]
        state = self.wait_for_primary_count("failures", failures_at_cut + 2)
        self.assertIsNotNone(state, "the sustained outage did not complete two further probe rounds")
        self.assertEqual(state["active"], "backup")
        self.assertEqual(len(state["switches"]), transitions_after_cut,
                         "a sustained LAN outage must cause exactly one failover transition")

        restore_started = time.monotonic()
        self.sh("ip", "-n", self.lan, "link", "set", self.router_eth, "up")     # the LAN is back
        state = self.wait_for_active_service("primary", "lan", timeout=60)
        restoration_elapsed = time.monotonic() - restore_started if state else None
        self.assertIsNotNone(restoration_elapsed, "the primary service never answered after LAN restoration")
        self.assertLess(restoration_elapsed, 60, "the plan's acceptance: restored within 60 s")
        self.assertEqual(self.leaves_by(), self.eth)
        self.assertTrue(self.reaches_endpoint())
        self.assertEqual([entry["to"] for entry in state["switches"][:3]], ["primary", "backup", "primary"])
        transitions_after_restore = len(state["switches"])
        successes_at_restore = state["interfaces"]["primary"]["successes"]
        state = self.wait_for_primary_count("successes", successes_at_restore + 2)
        self.assertIsNotNone(state, "the sustained recovery did not complete two further probe rounds")
        self.assertEqual(len(state["switches"]), transitions_after_restore,
                         "a sustained LAN recovery must cause exactly one restoration transition")
        self.assertEqual(self.default_routes(), initial_defaults,
                         "the failover host route must not replace the primary management/default route")
        print(f"uplink namespace timing: backup service after LAN cut {failover_elapsed:.2f}s; "
              f"primary service after LAN return {restoration_elapsed:.2f}s")


if __name__ == "__main__":
    unittest.main()
