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
        self.host.handshake = int(self.now[0]) - 400
        self.assertFalse(self.round()["wg"]["up"])
        self.make()   # kvm-uplink restarted: it keeps the active uplink and its history
        self.assertEqual(self.uplinks.state["active"], "primary")
        self.host.handshake = 0
        self.assertEqual(self.round()["wg"], {"iface": "wg0", "handshake_age_s": None, "up": False})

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


def netns_available():
    if os.geteuid() != 0 or not shutil.which("ip") or not shutil.which("ping"):
        return False
    name = f"kvmprobe{os.getpid()}"
    ok = subprocess.run(["ip", "netns", "add", name], capture_output=True).returncode == 0
    subprocess.run(["ip", "netns", "del", name], capture_output=True)
    return ok


@unittest.skipUnless(netns_available(), "needs root and network namespaces")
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
                             f"FAIL_AFTER=2\nRECOVER_AFTER=2\nPING_TIMEOUT_S=1\nSTATUS_PATH={self.status}\n")

    def once(self):
        result = subprocess.run(["ip", "netns", "exec", self.hub, sys.executable, str(SCRIPT), "once"],
                                capture_output=True, text=True, timeout=60,
                                env={**os.environ, "KVM_UPLINK_CONF": str(self.conf)})
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def leaves_by(self):
        route = self.sh("ip", "-n", self.hub, "route", "get", "10.91.9.9").stdout
        return route.split(" dev ")[1].split()[0]

    def reaches_endpoint(self):
        return self.sh("ip", "netns", "exec", self.hub, "ping", "-n", "-c", "1", "-W", "1", "10.91.9.9",
                       check=False).returncode == 0

    def test_cutting_the_lan_moves_the_endpoint_to_the_modem_and_back(self):
        self.assertEqual(self.once()["active"], "primary")
        self.assertEqual(self.leaves_by(), self.eth)

        self.sh("ip", "-n", self.lan, "link", "set", self.router_eth, "down")   # the site LAN fails
        started = time.monotonic()
        self.assertEqual(self.once()["active"], "primary")
        state = self.once()
        self.assertEqual((state["active"], state["active_iface"]), ("backup", self.wwan))
        self.assertEqual(self.leaves_by(), self.wwan)
        self.assertTrue(self.reaches_endpoint(), "the endpoint answers over the modem")
        self.assertLess(time.monotonic() - started, 60, "the plan's acceptance: back within 60 s")

        self.sh("ip", "-n", self.lan, "link", "set", self.router_eth, "up")     # the LAN is back
        # The first probe after the link returns may still miss (carrier, ARP); RECOVER_AFTER answers in
        # a row then bring it back, with no restart of anything.
        self.assertEqual(self.once()["active"], "backup")
        for _ in range(5):
            if self.once()["active"] == "primary":
                break
        self.assertEqual(self.once()["active"], "primary")
        self.assertEqual(self.leaves_by(), self.eth)
        self.assertTrue(self.reaches_endpoint())


if __name__ == "__main__":
    unittest.main()
