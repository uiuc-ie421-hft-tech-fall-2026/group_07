"""hub_network.py lan-guard: a hub LAN inside 100.64.0.0/10 stays reachable while Tailscale runs.

Runs the real script with a fake `ip` (the interfaces in a JSON file) and a fake `iptables` that
keeps INPUT in a file and prints it the way `iptables -S` does. Nothing on the machine is touched.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "services/kvm-mcp/hub_network.py"

FAKE_IP = """#!/usr/bin/env python3
import os, sys
if sys.argv[1:4] == ["-j", "addr", "show"]:
    print(open(os.environ["FAKE_IP_ADDR"]).read())
else:
    print("[]")
"""

# Rules are kept as token lists; -S prints them in iptables' own order (-s before -i), and -D
# matches a rule whatever the order of its options, as iptables does.
FAKE_IPTABLES = """#!/usr/bin/env python3
import json, os, sys
state = os.environ["FAKE_IPTABLES_STATE"]
args = sys.argv[1:]
with open(os.environ["FAKE_IPTABLES_LOG"], "a") as log:
    log.write(" ".join(args) + "\\n")
if args[:1] == ["-w"]:
    args = args[1:]
rules = json.load(open(state))

def canonical(spec):
    pairs, i = [], 0
    while i < len(spec):
        pairs.append((spec[i], spec[i + 1]))
        i += 2
    order = {"-s": 0, "-i": 1, "-m": 2, "--comment": 3, "-j": 4}
    return [token for pair in sorted(pairs, key=lambda p: order.get(p[0], 9)) for token in pair]

if args[:2] == ["-S", "INPUT"]:
    print("-P INPUT ACCEPT")
    for rule in rules:
        print(" ".join(["-A", "INPUT", *rule]))
elif args[:2] == ["-I", "INPUT"]:
    rules.insert(int(args[2]) - 1, canonical(args[3:]))
elif args[:2] == ["-D", "INPUT"]:
    target = canonical(args[2:])
    if target not in rules:
        print("iptables: Bad rule (does a matching rule exist in that chain?).", file=sys.stderr)
        sys.exit(1)
    rules.remove(target)
else:
    sys.exit(2)
json.dump(rules, open(state, "w"))
"""

TS_JUMP = ["-j", "ts-input"]
OTHER = ["-s", "10.0.0.0/8", "-j", "ACCEPT"]


def lan_rule(network, iface):
    return ["-s", network, "-i", iface, "-m", "comment", "--comment", "kvm-hub-lan", "-j", "ACCEPT"]


def link(name, *addresses):
    return {"ifname": name, "address": "02:00:00:00:00:01", "operstate": "UP", "flags": ["UP", "LOWER_UP"],
            "addr_info": [{"family": "inet", "local": a.split("/")[0], "prefixlen": int(a.split("/")[1])}
                          for a in addresses]}


# The hub as found: its router hands the LAN 100.69.0.0/23, BMCs on a VLAN, and Tailscale.
HUB = [link("lo", "127.0.0.1/8"), link("end0", "100.69.0.120/23"), link("end0.10", "10.10.0.2/24"),
       link("tailscale0", "100.94.42.24/32"), link("docker0", "100.70.0.1/16")]
WANTED = [lan_rule("100.69.0.0/23", "end0"), lan_rule("100.69.0.120/32", "lo")]


class LanGuardTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="kvm-lan-guard-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        for name, text in (("ip", FAKE_IP), ("iptables", FAKE_IPTABLES)):
            (self.bin / name).write_text(text.replace("/usr/bin/env python3", sys.executable))
            (self.bin / name).chmod(0o755)
        self.addr = self.root / "addr.json"
        self.state = self.root / "iptables.json"
        self.log = self.root / "iptables.log"
        self.config = self.root / "hub-network.conf"
        self.config.write_text("MODE=single\nUPLINK_IF=auto\n")
        self.env = {**os.environ, "PATH": str(self.bin), "FAKE_IP_ADDR": str(self.addr),
                    "FAKE_IPTABLES_STATE": str(self.state), "FAKE_IPTABLES_LOG": str(self.log)}
        self.links(HUB)
        self.rules([TS_JUMP])

    def links(self, found):
        self.addr.write_text(json.dumps(found))

    def rules(self, rules=None):
        if rules is not None:
            self.state.write_text(json.dumps(rules))
        return json.loads(self.state.read_text())

    def guard(self, *args):
        self.log.unlink(missing_ok=True)
        return subprocess.run([sys.executable, str(SCRIPT), "--config", str(self.config), "lan-guard", *args],
                              env=self.env, capture_output=True, text=True, timeout=20)

    def changes(self):
        """Every iptables call that is not a read."""
        lines = self.log.read_text().splitlines() if self.log.exists() else []
        return [line for line in lines if " -S " not in f" {line} "]

    def test_lan_inside_the_tailscale_range_is_accepted_ahead_of_the_jump(self):
        result = self.guard("--once")
        self.assertEqual(result.returncode, 0, result.stderr)
        # Only the LAN subnet on its own port, and the hub's own LAN address on lo; not the
        # VLAN (outside the range), tailscale0 or Docker's bridge.
        self.assertEqual(self.rules(), [*WANTED, TS_JUMP])
        self.assertIn("accepting 100.69.0.0/23 on end0", result.stdout)
        # Already in place: nothing changes.
        result = self.guard("--once")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.changes(), [])
        self.assertEqual(self.rules(), [*WANTED, TS_JUMP])

    def test_jump_put_back_on_top_by_a_restarted_tailscaled_is_overtaken(self):
        self.rules([TS_JUMP, OTHER, *WANTED])
        result = self.guard("--once")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.rules(), [*WANTED, TS_JUMP, OTHER])
        # A rule someone else put ahead of the jump may stay there.
        self.rules([OTHER, *WANTED, TS_JUMP])
        self.guard("--once")
        self.assertEqual(self.changes(), [])

    def test_duplicates_are_collapsed(self):
        self.rules([WANTED[0], WANTED[0], WANTED[1], TS_JUMP])
        self.assertEqual(self.guard("--once").returncode, 0)
        self.assertEqual(self.rules(), [*WANTED, TS_JUMP])

    def test_new_dhcp_subnet_replaces_the_old_rule_without_a_gap(self):
        self.guard("--once")
        self.links([link("end0", "100.71.4.9/24"), link("tailscale0", "100.94.42.24/32")])
        result = self.guard("--once")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.rules(), [lan_rule("100.71.4.0/24", "end0"), lan_rule("100.71.4.9/32", "lo"),
                                        TS_JUMP])
        changes = self.changes()
        # The new rules go in before the old ones come out.
        self.assertTrue(changes[0].startswith("-w -I INPUT 1"), changes)
        self.assertTrue(changes[-1].startswith("-w -D INPUT"), changes)

    def test_lan_outside_the_range_changes_nothing_and_leftovers_go(self):
        self.links([link("end0", "192.168.1.20/24"), link("tailscale0", "100.94.42.24/32")])
        self.assertEqual(self.guard("--once").returncode, 0)
        self.assertEqual(self.changes(), [])
        self.assertEqual(self.rules(), [TS_JUMP])
        self.rules([*WANTED, TS_JUMP])
        self.guard("--once")
        self.assertEqual(self.rules(), [TS_JUMP])

    def test_nothing_is_accepted_without_tailscale_jump(self):
        # Tailscale absent, stopped, or in nodivert mode: its drop is not in INPUT's path.
        self.rules([OTHER])
        self.assertEqual(self.guard("--once").returncode, 0)
        self.assertEqual(self.changes(), [])
        self.rules([*WANTED, OTHER])
        self.guard("--once")
        self.assertEqual(self.rules(), [OTHER])

    def test_management_port_and_vlan_in_the_range_are_covered_too(self):
        self.links([link("end0", "192.168.1.20/24"), link("end0.10", "100.100.10.1/24"),
                    link("enx00e04c680001", "100.67.0.1/24")])
        self.guard("--once")
        self.assertEqual(self.rules(), [lan_rule("100.100.10.0/24", "end0.10"),
                                        lan_rule("100.67.0.0/24", "enx00e04c680001"),
                                        lan_rule("100.100.10.1/32", "lo"), lan_rule("100.67.0.1/32", "lo"),
                                        TS_JUMP])

    def test_remove_takes_out_only_its_own_rules(self):
        self.rules([*WANTED, TS_JUMP, OTHER])
        result = self.guard("--remove")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.rules(), [TS_JUMP, OTHER])

    def test_without_iptables_it_exits_cleanly_and_reads_nothing(self):
        (self.bin / "iptables").unlink()
        for args in (["--once"], [], ["--remove"]):
            result = self.guard(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("iptables is not installed", result.stdout)

    def test_iptables_failure_is_reported_and_the_check_fails(self):
        (self.bin / "iptables").write_text("#!/bin/sh\necho 'Permission denied (you must be root)' >&2\nexit 4\n")
        result = self.guard("--once")
        self.assertEqual(result.returncode, 1)
        self.assertIn("you must be root", result.stderr)

    def test_the_loop_keeps_checking(self):
        # The service's own mode: it notices tailscaled putting its jump back on top.
        process = subprocess.Popen([sys.executable, str(SCRIPT), "--config", str(self.config), "lan-guard",
                                    "--interval", "0.1"], env=self.env, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        self.wait_for(lambda: self.rules() == [*WANTED, TS_JUMP])
        self.state.write_text(json.dumps([TS_JUMP, *WANTED]))
        self.wait_for(lambda: self.rules() == [*WANTED, TS_JUMP])

    def wait_for(self, check, seconds=10):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            try:
                if check():
                    return
            except ValueError:
                pass   # read while the fake was writing
            time.sleep(0.05)
        self.fail(f"not reached: {self.rules()}")


class LanGuardUnitTest(unittest.TestCase):
    def test_unit_runs_the_guard_and_removes_its_rules_on_stop(self):
        unit = (ROOT / "system/kvm-hub-lan.service").read_text()
        self.assertIn("ExecStart=/usr/bin/python3 /opt/pikvm/services/kvm-mcp/hub_network.py lan-guard\n", unit)
        self.assertIn("ExecStopPost=/usr/bin/python3 /opt/pikvm/services/kvm-mcp/hub_network.py lan-guard --remove",
                      unit)
        self.assertIn("tailscaled.service", unit)

    def test_install_and_release_scripts_run_it(self):
        install = (ROOT / "install.sh").read_text()
        self.assertRegex(install, r"for service in [^;]*\bkvm-hub-lan\b")
        release = (ROOT / "scripts/activate_release.sh").read_text()
        self.assertRegex(release, r"SERVICES=\([^)]*\bkvm-hub-lan\b")
        self.assertIn('[kvm-hub-lan]="services/kvm-mcp/hub_network.py"', release)
        self.assertRegex(release, r"MAY_EXIT=\([^)]*\bkvm-hub-lan\b")


if __name__ == "__main__":
    unittest.main()
