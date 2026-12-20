"""hub_network.py network evidence and lan-guard.

The forwarding-policy tests use injected sysctl readers and a recording runner. The lan-guard tests
run the real script with a fake `ip` (the interfaces in a JSON file) and a fake `iptables` that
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
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "services/kvm-mcp/hub_network.py"
sys.path.insert(0, str(ROOT / "services/kvm-mcp"))

import hub_network  # noqa: E402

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


# NET01 fixtures use documentation-only addresses. The runner records every argv so the tests can
# prove the report is built from read-only `-S` and `route show` commands alone.
def policy_link(name, ipv4=(), ipv6=()):
    addr_info = [{"family": "inet", "local": address.split("/")[0], "prefixlen": int(address.split("/")[1])}
                 for address in ipv4]
    addr_info += [{"family": "inet6", "local": address.split("/")[0], "prefixlen": int(address.split("/")[1])}
                  for address in ipv6]
    return {"ifname": name, "name": name, "kind": "wired", "mac": "02:00:00:00:00:01",
            "address": "02:00:00:00:00:01", "operstate": "UP", "state": "up", "flags": ["UP", "LOWER_UP"],
            "carrier": True, "ipv4": list(ipv4), "ipv6": list(ipv6), "addr_info": addr_info}


POLICY_UPLINK = policy_link("end0", ("192.0.2.10/24",), ("2001:db8:1::1/64",))
POLICY_MANAGEMENT = policy_link("enx1", ("198.51.100.1/24",), ("2001:db8:2::1/64",))
POLICY_FOUND = [POLICY_UPLINK, POLICY_MANAGEMENT]
READ_ONLY_POLICY_CALLS = [["iptables", "-w", "-S"], ["ip6tables", "-w", "-S"],
                          ["ip", "-j", "-4", "route", "show"], ["ip", "-j", "-6", "route", "show"]]


def forward_output(*rules, policy="ACCEPT"):
    lines = ["-P INPUT ACCEPT", f"-P FORWARD {policy}", "-P OUTPUT ACCEPT"]
    lines += ["-A FORWARD " + rule for rule in rules]
    return "\n".join(lines) + "\n"


def deny_both(first, second):
    return forward_output(f"-i {first} -o {second} -j DROP", f"-i {second} -o {first} -j DROP")


def reader(value):
    if isinstance(value, BaseException):
        def fail():
            raise value
        return fail
    return lambda: value


class PolicyRunner:
    def __init__(self, ipv4_filter, ipv6_filter, ipv4_routes, ipv6_routes):
        self.filters = {("iptables", "-w", "-S"): ipv4_filter,
                        ("ip6tables", "-w", "-S"): ipv6_filter}
        self.routes = {("ip", "-j", "-4", "route", "show"): ipv4_routes,
                       ("ip", "-j", "-6", "route", "show"): ipv6_routes}
        self.calls = []

    def __call__(self, argv):
        argv = list(argv)
        self.calls.append(argv)
        key = tuple(argv)
        if key in self.filters:
            return self.filters[key]
        if key in self.routes:
            value = self.routes[key]
            return "" if value is None else json.dumps(list(value))
        return ""


class ForwardingPolicyTest(unittest.TestCase):
    def report(self, runner, ipv4="1", ipv6="1", found=None, uplink="end0", management="enx1"):
        return hub_network.forwarding_policy(uplink, management, list(found or POLICY_FOUND), runner,
                                             ipv4_reader=reader(ipv4), ipv6_reader=reader(ipv6),
                                             management_network="198.51.100.0/24")

    def direction(self, report, family, direction):
        return report["families"][family]["directions"][direction]

    def assert_directions(self, report, filter_verdict, isolation):
        for family in ("ipv4", "ipv6"):
            for direction in ("uplink_to_management", "management_to_uplink"):
                item = self.direction(report, family, direction)
                self.assertEqual(item["filter_verdict"], filter_verdict, item)
                self.assertEqual(item["isolation"], isolation, item)
                self.assertEqual(item["packet_reachability"], "untested", item)

    def test_interfaces_retain_ipv6_addresses(self):
        raw = {"ifname": "end0", "address": "02:00:00:00:00:01", "operstate": "UP",
               "flags": ["UP", "LOWER_UP"],
               "addr_info": [{"family": "inet", "local": "192.0.2.10", "prefixlen": 24},
                             {"family": "inet6", "local": "2001:db8:1::1", "prefixlen": 64},
                             {"family": "inet6", "local": "fe80::1", "prefixlen": 64}]}
        with tempfile.TemporaryDirectory() as temp:
            found = hub_network.interfaces(lambda argv: json.dumps([raw]), Path(temp))
        self.assertEqual(found[0]["ipv4"], ["192.0.2.10/24"])
        self.assertEqual(found[0]["ipv6"], ["2001:db8:1::1/64", "fe80::1/64"])

    def test_explicit_ipv4_and_ipv6_denies_establish_every_direction(self):
        rules = deny_both("end0", "enx1")
        runner = PolicyRunner(rules, rules, (), ())
        report = self.report(runner)
        self.assertEqual(report["summary"], "established")
        self.assert_directions(report, "denied", "established")
        for family in ("ipv4", "ipv6"):
            for direction in ("uplink_to_management", "management_to_uplink"):
                item = self.direction(report, family, direction)
                self.assertEqual(item["forwarding_switch"], "enabled", item)
                self.assertEqual(item["uncertainties"], [], item)
        self.assertEqual(report["ambiguous_interfaces"], [])
        self.assertEqual(report["interface_roles"]["uplink"]["networks"]["ipv6"], ["2001:db8:1::/64"])
        self.assertEqual(report["interface_roles"]["management"]["networks"]["ipv4"], ["198.51.100.0/24"])
        self.assertEqual(runner.calls, READ_ONLY_POLICY_CALLS)

    def test_empty_accept_forward_chains_contradict_isolation_when_forwarding_is_enabled(self):
        runner = PolicyRunner(forward_output(), forward_output(), (), ())
        report = self.report(runner)
        self.assertEqual(report["summary"], "contradicted")
        self.assertEqual(report["packet_reachability"], "untested")
        self.assert_directions(report, "allowed", "contradicted")
        item = self.direction(report, "ipv4", "uplink_to_management")
        self.assertTrue(any("chain policy is ACCEPT" in line for line in item["basis"]), item)

    def test_ipv4_deny_with_ipv6_firewall_unreadable_leaves_the_summary_unknown(self):
        runner = PolicyRunner(deny_both("end0", "enx1"), "", (), ())
        report = self.report(runner)
        self.assertEqual(report["summary"], "unknown")
        for direction in ("uplink_to_management", "management_to_uplink"):
            self.assertEqual(self.direction(report, "ipv4", direction)["isolation"], "established")
            item = self.direction(report, "ipv6", direction)
            self.assertEqual(item["filter_verdict"], "unreadable", item)
            self.assertEqual(item["isolation"], "unknown", item)
            self.assertTrue(any("firewall data is unreadable" in line for line in item["uncertainties"]), item)

    def test_invalid_or_unreadable_sysctls_are_never_treated_as_disabled(self):
        runner = PolicyRunner(deny_both("end0", "enx1"), deny_both("end0", "enx1"), (), ())
        report = self.report(runner, ipv4=PermissionError("denied"), ipv6="2")
        self.assertEqual(report["summary"], "unknown")
        ipv4 = report["families"]["ipv4"]["forwarding"]
        ipv6 = report["families"]["ipv6"]["forwarding"]
        self.assertEqual((ipv4["state"], ipv4["error"]), ("unknown", "unreadable"))
        self.assertEqual((ipv6["state"], ipv6["raw"], ipv6["error"]), ("unknown", "2", "invalid"))
        self.assert_directions(report, "denied", "unknown")

    def test_vpn_overlay_route_overlap_is_named_and_only_read_commands_run(self):
        ipv4_routes = ({"dst": "198.51.100.0/24", "dev": "tailscale0"},)
        ipv6_routes = ({"dst": "2001:db8:2::/64", "dev": "wg0"},)
        rules = deny_both("end0", "enx1")
        runner = PolicyRunner(rules, rules, ipv4_routes, ipv6_routes)
        report = self.report(runner)
        self.assertEqual(report["summary"], "unknown")
        self.assert_directions(report, "denied", "unknown")
        self.assertEqual({item["interface"] for item in report["ambiguous_interfaces"]}, {"tailscale0", "wg0"})
        self.assertEqual({item["family"] for item in report["ambiguous_interfaces"]}, {"ipv4", "ipv6"})
        self.assertEqual(runner.calls, READ_ONLY_POLICY_CALLS)
        mutating = ("-I", "-A", "-D", "-F", "-X", "add", "del", "replace", "set")
        self.assertFalse(any(token in mutating for argv in runner.calls for token in argv), runner.calls)

    def test_reject_options_and_multipath_overlay_routes_stay_conservative(self):
        reject = (forward_output() +
                  "-A FORWARD -i end0 -o enx1 -j REJECT --reject-with icmp-port-unreachable\n"
                  "-A FORWARD -i enx1 -o end0 -j REJECT --reject-with icmp-port-unreachable\n")
        ipv4_routes = ({"dst": "198.51.100.0/24",
                        "nexthops": ({"dev": "end0"}, {"dev": "ovpn0"})},)
        ipv6_routes = ({"dst": "2001:db8:2::/64",
                        "nexthops": ({"dev": "end0"}, {"dev": "xfrm0"})},)
        report = self.report(PolicyRunner(reject, reject, ipv4_routes, ipv6_routes))
        self.assertEqual(report["summary"], "unknown")
        self.assert_directions(report, "denied", "unknown")
        self.assertEqual({item["interface"] for item in report["ambiguous_interfaces"]}, {"ovpn0", "xfrm0"})
        item = self.direction(report, "ipv4", "uplink_to_management")
        self.assertTrue(any("unconditional REJECT" in line for line in item["basis"]), item)

    def test_disabled_forwarding_establishes_isolation_even_when_firewall_and_routes_are_unreadable(self):
        runner = PolicyRunner("", "", None, None)
        report = self.report(runner, ipv4="0", ipv6="0")
        self.assertEqual(report["summary"], "established")
        self.assert_directions(report, "unreadable", "established")
        for family in ("ipv4", "ipv6"):
            self.assertEqual(report["families"][family]["forwarding"]["state"], "disabled")
            self.assertEqual(report["families"][family]["routes"]["state"], "unreadable")
            item = self.direction(report, family, "uplink_to_management")
            self.assertTrue(any("firewall data is unreadable" in line for line in item["uncertainties"]), item)
            self.assertTrue(any("routes are unreadable" in line for line in item["uncertainties"]), item)

    def test_status_includes_the_read_only_forwarding_report(self):
        rules = deny_both("end0", "enx1")
        policy_runner = PolicyRunner(rules, rules, (), ())

        def runner(argv):
            argv = list(argv)
            if argv == ["ip", "-j", "addr", "show"]:
                return json.dumps([POLICY_UPLINK, POLICY_MANAGEMENT])
            if argv == ["ip", "-j", "-4", "route", "show", "default"]:
                return json.dumps([{"dst": "default", "dev": "end0"}])
            return policy_runner(argv)

        with tempfile.TemporaryDirectory() as temp:
            sysfs = Path(temp)
            for name in ("end0", "enx1"):
                (sysfs / name / "device").mkdir(parents=True)
            config = dict(hub_network.DEFAULTS, MODE="dual", MGMT_IF="enx1",
                          MGMT_ADDR="198.51.100.1/24", source="fixture")
            report = hub_network.status(config, runner, sysfs,
                                        ipv4_reader=reader("1"), ipv6_reader=reader("1"))
        self.assertEqual(report["forwarding"]["summary"], "established")
        roles = report["forwarding"]["interface_roles"]
        self.assertEqual((roles["uplink"]["interface"], roles["management"]["interface"]), ("end0", "enx1"))
        self.assertEqual(report["forwarding"]["families"]["ipv6"]["directions"]["management_to_uplink"]["isolation"],
                         "established")

    def test_same_interface_or_same_lan_contradicts_isolation_independently(self):
        rules = deny_both("end0", "enx1")
        same = self.report(PolicyRunner(rules, rules, (), ()), ipv4="0", ipv6="0",
                           found=[POLICY_UPLINK], management="end0")
        self.assertEqual(same["summary"], "contradicted")
        item = self.direction(same, "ipv4", "uplink_to_management")
        self.assertTrue(any("same interface" in line for line in item["basis"]), item)

        overlapping_management = policy_link("enx1", ("192.0.2.20/24",), ("2001:db8:1::2/64",))
        overlapping = self.report(PolicyRunner(rules, rules, (), ()), ipv4="0", ipv6="0",
                                  found=[POLICY_UPLINK, overlapping_management])
        self.assertEqual(overlapping["summary"], "contradicted")
        item = self.direction(overlapping, "ipv4", "management_to_uplink")
        self.assertTrue(any("overlaps the management network" in line for line in item["basis"]), item)


class FakeNetfilter:
    """Small in-memory iptables/ip6tables FORWARD chains for NET03 policy tests."""

    def __init__(self, ipv4_rules=(), ipv6_rules=(), fail_on_mutation=None):
        self.rules = {"ipv4": [list(rule) for rule in ipv4_rules],
                      "ipv6": [list(rule) for rule in ipv6_rules]}
        self.fail_on_mutation = fail_on_mutation
        self.calls = []
        self.mutations = []

    def __call__(self, family, *args):
        args = [str(part) for part in args]
        self.calls.append((family, args))
        if args[:2] == ["-S", "FORWARD"]:
            lines = ["-P FORWARD ACCEPT"]
            lines += [" ".join(["-A", "FORWARD", *rule]) for rule in self.rules[family]]
            return "\n".join(lines) + "\n"
        mutation_number = len(self.mutations) + 1
        if mutation_number == self.fail_on_mutation:
            self.fail_on_mutation = None
            raise hub_network.NetworkError(f"injected failure at mutation {mutation_number}")
        if args[:2] == ["-D", "FORWARD"] and len(args) == 3 and args[2].isdigit():
            index = int(args[2]) - 1
            if not 0 <= index < len(self.rules[family]):
                raise hub_network.NetworkError("bad numbered delete")
            del self.rules[family][index]
        elif args[:2] == ["-D", "FORWARD"] and len(args) > 3:
            target = list(args[2:])
            if target not in self.rules[family]:
                raise hub_network.NetworkError("bad exact delete")
            self.rules[family].remove(target)
        elif args[:2] == ["-I", "FORWARD"] and len(args) >= 4 and args[2].isdigit():
            index = int(args[2]) - 1
            if not 0 <= index <= len(self.rules[family]):
                raise hub_network.NetworkError("bad numbered insert")
            self.rules[family].insert(index, list(args[3:]))
        else:
            raise hub_network.NetworkError("unsupported fake netfilter operation " + " ".join(args))
        self.mutations.append((family, args))
        return ""


ISOLATION_ROLES = {
    "uplink": "end0",
    "management": "enx1",
    "boot": "enx2",
    "capture": "enx3",
}
ISOLATION_FOUND = [
    policy_link("end0", ("192.0.2.1/24",), ("2001:db8:1::1/64",)),
    policy_link("enx1", ("198.51.100.1/24",), ("2001:db8:2::1/64",)),
    policy_link("enx2", ("203.0.113.1/24",), ("2001:db8:3::1/64",)),
    policy_link("enx3", ("10.67.1.1/24",), ("2001:db8:4::1/64",)),
]
OVERLAY_SENTINEL = ["-i", "end0", "-o", "tailscale0", "-j", "ACCEPT"]
UNRELATED_SENTINEL = ["-s", "203.0.113.99/32", "-j", "DROP"]
OBSOLETE_OWNED = ["-i", "old0", "-o", "old1", "-m", "comment", "--comment",
                  "kvm-hub-isolation", "-j", "DROP"]
OBSOLETE_KEY = ["old0", "old1", "DROP"]
BASE_UNRELATED = [OVERLAY_SENTINEL, UNRELATED_SENTINEL]


def isolation_family(previous=(), unrelated=None):
    """Deep-copied v2 family fixture, defaulting to the unrelated base chain."""
    table = {"previous": list(previous),
             "unrelated": list(BASE_UNRELATED if unrelated is None else unrelated)}
    return json.loads(json.dumps(table))


def desired_isolation_specs():
    return [hub_network.isolation_spec(key) for key in hub_network.desired_isolation_keys(ISOLATION_ROLES)]


class IsolationPolicyTest(unittest.TestCase):
    def test_cli_requires_both_lab_markers_before_touching_netfilter(self):
        with tempfile.TemporaryDirectory() as temp:
            roles = Path(temp) / "roles.json"
            roles.write_text(json.dumps({"lab": True, "roles": dict(ISOLATION_ROLES)}))
            without_flag = subprocess.run(
                [sys.executable, str(SCRIPT), "isolation-policy", "preview", "--roles", str(roles)],
                capture_output=True, text=True, timeout=10)
            self.assertEqual(without_flag.returncode, 2)
            self.assertIn("requires --lab", without_flag.stderr)

            roles.write_text(json.dumps({"lab": False, "roles": dict(ISOLATION_ROLES)}))
            nonlab = subprocess.run(
                [sys.executable, str(SCRIPT), "isolation-policy", "preview", "--lab", "--roles", str(roles)],
                capture_output=True, text=True, timeout=10)
            self.assertEqual(nonlab.returncode, 2)
            self.assertIn("outside a disposable lab", nonlab.stderr)

    def test_preview_renders_the_net02_role_table_without_mutating_or_adding_a_broad_accept(self):
        fake = FakeNetfilter([OVERLAY_SENTINEL], [OVERLAY_SENTINEL])
        report = hub_network.preview_isolation_policy(ISOLATION_ROLES, ISOLATION_FOUND, fake)
        self.assertEqual(report["errors"], [])
        self.assertTrue(report["apply_safe"])
        self.assertEqual(fake.mutations, [])
        desired = desired_isolation_specs()
        self.assertEqual(len(desired), 12)
        for family in ("ipv4", "ipv6"):
            self.assertEqual(len(report["families"][family]["desired"]), 12)
            self.assertEqual(len(report["families"][family]["add"]), 12)
        for spec in desired:
            text = " ".join(spec)
            self.assertIn("--comment kvm-hub-isolation", text)
            self.assertTrue(text.endswith("-j DROP"), text)
            self.assertNotIn(" -i +", text)
            self.assertNotIn(" -o +", text)
            self.assertNotIn("-j ACCEPT", text)

    def test_missing_interface_and_overlap_are_blocked_before_any_mutation(self):
        missing = FakeNetfilter()
        roles = dict(ISOLATION_ROLES, management="missing0")
        report = hub_network.preview_isolation_policy(roles, ISOLATION_FOUND, missing)
        self.assertFalse(report["apply_safe"])
        self.assertTrue(any("missing0 is not present" in error for error in report["errors"]))
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(hub_network.NetworkError):
                hub_network.apply_isolation_policy(roles, ISOLATION_FOUND, Path(temp) / "state.json", missing)
        self.assertEqual(missing.mutations, [])

        overlapping_found = [dict(ISOLATION_FOUND[0]),
                             policy_link("enx1", ("192.0.2.20/24",), ("2001:db8:1::2/64",)),
                             *ISOLATION_FOUND[2:]]
        overlap = FakeNetfilter()
        report = hub_network.preview_isolation_policy(ISOLATION_ROLES, overlapping_found, overlap)
        self.assertFalse(report["apply_safe"])
        self.assertTrue(any("overlap" in error for error in report["errors"]))
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(hub_network.NetworkError):
                hub_network.apply_isolation_policy(ISOLATION_ROLES, overlapping_found,
                                                   Path(temp) / "state.json", overlap)
        self.assertEqual(overlap.mutations, [])

    def test_apply_is_idempotent_and_rollback_restores_the_previous_owned_policy(self):
        initial = [OVERLAY_SENTINEL, OBSOLETE_OWNED, UNRELATED_SENTINEL]
        fake = FakeNetfilter(initial, list(initial))
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp) / "isolation-state.json"
            result = hub_network.apply_isolation_policy(ISOLATION_ROLES, ISOLATION_FOUND, state, fake)
            self.assertEqual(result["changed"], {"ipv4": True, "ipv6": True})
            self.assertTrue(result["state_created"])
            self.assertTrue(state.exists())
            saved = json.loads(state.read_text())
            self.assertEqual(saved["schema"], hub_network.ISOLATION_SCHEMA)
            for family in ("ipv4", "ipv6"):
                self.assertEqual(saved["families"][family]["unrelated"],
                                 json.loads(json.dumps(BASE_UNRELATED)))
                self.assertEqual(saved["families"][family]["previous"][0]["key"], OBSOLETE_KEY)
                self.assertEqual(saved["families"][family]["previous"][0]["unrelated_before"], 1)
            desired = desired_isolation_specs()
            for family in ("ipv4", "ipv6"):
                self.assertEqual(fake.rules[family][:len(desired)], desired)
                self.assertIn(OVERLAY_SENTINEL, fake.rules[family])
                self.assertIn(UNRELATED_SENTINEL, fake.rules[family])
                self.assertNotIn(OBSOLETE_OWNED, fake.rules[family])
            normalized = [list(rule) for rule in fake.rules["ipv4"]]
            mutation_count = len(fake.mutations)

            second = hub_network.apply_isolation_policy(ISOLATION_ROLES, ISOLATION_FOUND, state, fake)
            self.assertEqual(second["changed"], {"ipv4": False, "ipv6": False})
            self.assertEqual(len(fake.mutations), mutation_count)
            self.assertEqual(fake.rules["ipv4"], normalized)

            rollback = hub_network.rollback_isolation_policy(state, fake)
            self.assertEqual(rollback["changed"], {"ipv4": True, "ipv6": True})
            for family in ("ipv4", "ipv6"):
                self.assertEqual(fake.rules[family], initial)

    def test_partial_install_rolls_back_to_the_exact_previous_chain(self):
        initial = [OVERLAY_SENTINEL, OBSOLETE_OWNED, UNRELATED_SENTINEL]
        # Mutation one inserts the first replacement ahead of the old policy and mutation two
        # fails before the rest of the rendered policy exists.
        fake = FakeNetfilter(initial, list(initial), fail_on_mutation=2)
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp) / "isolation-state.json"
            with self.assertRaises(hub_network.NetworkError):
                hub_network.apply_isolation_policy(ISOLATION_ROLES, ISOLATION_FOUND, state, fake)
            self.assertTrue(state.exists(), "the pre-mutation snapshot must survive a partial install")
            owned_after_failure = [rule for rule in fake.rules["ipv4"]
                                   if hub_network.isolation_rule(rule)]
            self.assertEqual(len(owned_after_failure), 2)
            self.assertIn(OBSOLETE_OWNED, fake.rules["ipv4"])

            hub_network.rollback_isolation_policy(state, fake)
            self.assertEqual(fake.rules["ipv4"], initial)
            self.assertEqual(fake.rules["ipv6"], initial)

    def test_shared_interface_and_malformed_owned_rules_are_refused_before_any_mutation(self):
        shared = FakeNetfilter()
        roles = dict(ISOLATION_ROLES, management="end0")
        report = hub_network.preview_isolation_policy(roles, ISOLATION_FOUND, shared)
        self.assertFalse(report["apply_safe"])
        self.assertTrue(any("share interface end0" in error for error in report["errors"]))
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(hub_network.NetworkError):
                hub_network.apply_isolation_policy(roles, ISOLATION_FOUND, Path(temp) / "state.json", shared)
        self.assertEqual(shared.mutations, [])

        malformed_owned = ["-i", "end0", "-o", "enx1", "-p", "tcp", "-m", "comment",
                           "--comment", "kvm-hub-isolation", "-j", "DROP"]
        fake = FakeNetfilter([malformed_owned], [])
        report = hub_network.preview_isolation_policy(ISOLATION_ROLES, ISOLATION_FOUND, fake)
        self.assertFalse(report["apply_safe"])
        self.assertTrue(any("unsupported extra matches" in error for error in report["errors"]))
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(hub_network.NetworkError):
                hub_network.apply_isolation_policy(ISOLATION_ROLES, ISOLATION_FOUND,
                                                   Path(temp) / "state.json", fake)
        self.assertEqual(fake.mutations, [])

    def valid_state(self):
        entry = {"ordinal": 0, "unrelated_before": 1, "key": list(OBSOLETE_KEY),
                 "spec": list(OBSOLETE_OWNED)}
        return {"schema": hub_network.ISOLATION_SCHEMA,
                "families": {"ipv4": isolation_family([entry]),
                             "ipv6": isolation_family([entry])}}

    def assert_rollback_refused_without_mutations(self, state_data, fragment=None):
        fake = FakeNetfilter([OVERLAY_SENTINEL], [OVERLAY_SENTINEL])
        chains = {family: [list(rule) for rule in fake.rules[family]] for family in ("ipv4", "ipv6")}
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp) / "isolation-state.json"
            state.write_text(state_data if isinstance(state_data, str) else json.dumps(state_data))
            with self.assertRaises(hub_network.NetworkError) as caught:
                hub_network.rollback_isolation_policy(state, fake)
            if fragment:
                self.assertIn(fragment, str(caught.exception))
        self.assertEqual(fake.mutations, [])
        for family in ("ipv4", "ipv6"):
            self.assertEqual(fake.rules[family], chains[family])

    def test_malformed_or_incomplete_rollback_state_is_refused_before_any_mutation(self):
        self.assert_rollback_refused_without_mutations("not json {")
        self.assert_rollback_refused_without_mutations({"schema": hub_network.ISOLATION_SCHEMA,
                                                        "families": {"ipv4": isolation_family()}},
                                                       "ipv6")
        legacy = self.valid_state()
        legacy["schema"] = "kvm-hub-isolation-v1"
        self.assert_rollback_refused_without_mutations(legacy, hub_network.ISOLATION_SCHEMA)

        def owned_entry(**changes):
            item = {"ordinal": 0, "unrelated_before": 1, "key": list(OBSOLETE_KEY),
                    "spec": list(OBSOLETE_OWNED)}
            item.update(changes)
            return item

        malformed_owned_spec = ["-i", "old0", "-o", "old1", "-p", "tcp", "-m", "comment",
                                "--comment", "kvm-hub-isolation", "-j", "DROP"]
        missing_key = owned_entry()
        del missing_key["key"]
        valid_empty = isolation_family()
        broken = [
            ("missing previous table", {"ipv4": {}, "ipv6": valid_empty}, "ipv4"),
            ("missing unrelated table", {"ipv4": {"previous": []}, "ipv6": valid_empty}, "ipv4"),
            ("entry not an object", {"ipv4": isolation_family(["x"]), "ipv6": valid_empty}, "object"),
            ("unrelated table not a list",
             {"ipv4": {"previous": [], "unrelated": "x"}, "ipv6": valid_empty}, "ipv4"),
            ("empty unrelated spec",
             {"ipv4": isolation_family([], [[]]), "ipv6": valid_empty}, "unrelated entry 0"),
            ("unrelated spec with non-string token",
             {"ipv4": isolation_family([], [["-j", 9]]), "ipv6": valid_empty}, "unrelated entry 0"),
            ("owned rule recorded as unrelated",
             {"ipv4": isolation_family([], [OBSOLETE_OWNED]), "ipv6": valid_empty}, "not an unrelated rule"),
            ("string ordinal",
             {"ipv4": isolation_family([owned_entry(ordinal="0")]), "ipv6": valid_empty}, "ordinal"),
            ("negative ordinal",
             {"ipv4": isolation_family([owned_entry(ordinal=-1)]), "ipv6": valid_empty}, "ordinal"),
            ("bool unrelated_before",
             {"ipv4": isolation_family([owned_entry(unrelated_before=True)]), "ipv6": valid_empty},
             "unrelated_before"),
            ("float unrelated_before",
             {"ipv4": isolation_family([owned_entry(unrelated_before=0.5)]), "ipv6": valid_empty},
             "unrelated_before"),
            ("unrelated_before beyond the recorded sequence",
             {"ipv4": isolation_family([owned_entry(unrelated_before=3)]), "ipv6": valid_empty},
             "exceeds"),
            ("spec not a list",
             {"ipv4": isolation_family([owned_entry(spec="DROP")]), "ipv6": valid_empty}, "spec"),
            ("spec with non-string token",
             {"ipv4": isolation_family([owned_entry(spec=["-j", 9])]), "ipv6": valid_empty}, "spec"),
            ("empty spec",
             {"ipv4": isolation_family([owned_entry(spec=[])]), "ipv6": valid_empty}, "spec"),
            ("malformed owned spec",
             {"ipv4": isolation_family([owned_entry(spec=malformed_owned_spec)]), "ipv6": valid_empty},
             "well-formed owned isolation rule"),
            ("spec without ownership",
             {"ipv4": isolation_family([owned_entry(spec=list(OVERLAY_SENTINEL))]), "ipv6": valid_empty},
             "well-formed owned isolation rule"),
            ("malformed key",
             {"ipv4": isolation_family([owned_entry(key=["old0"])]), "ipv6": valid_empty}, "key"),
            ("missing key",
             {"ipv4": isolation_family([missing_key]), "ipv6": valid_empty}, "key"),
            ("key and spec mismatch",
             {"ipv4": isolation_family([owned_entry(key=["end0", "enx1", "DROP"])]),
              "ipv6": valid_empty}, "does not exactly match"),
            ("positions out of chain order", {"ipv4": isolation_family([
                owned_entry(ordinal=0, unrelated_before=2),
                owned_entry(ordinal=1, unrelated_before=1)]), "ipv6": valid_empty}, "chain order"),
            ("gap in ordinals",
             {"ipv4": isolation_family([owned_entry(ordinal=1)]), "ipv6": valid_empty}, "ordering"),
            ("duplicate ordinals", {"ipv4": isolation_family([
                owned_entry(ordinal=0), owned_entry(ordinal=0)]), "ipv6": valid_empty}, "ordering"),
        ]
        for name, families, fragment in broken:
            with self.subTest(name=name):
                state = {"schema": hub_network.ISOLATION_SCHEMA, "families": families}
                self.assert_rollback_refused_without_mutations(state, fragment)

    def test_unparseable_forward_output_is_refused_before_any_mutation(self):
        valid = "-P FORWARD ACCEPT\n-A FORWARD -i end0 -o end0 -j ACCEPT\n"

        def runner(family, *args):
            if list(args)[:2] == ["-S", "FORWARD"]:
                if family == "ipv4":
                    return "-A FORWARD -i 'unterminated\n"
                return valid
            raise hub_network.NetworkError("unexpected netfilter mutation")

        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp) / "isolation-state.json"
            state.write_text(json.dumps(self.valid_state()))
            with self.assertRaises(hub_network.NetworkError) as caught:
                hub_network.rollback_isolation_policy(state, runner)
            self.assertIn("unparseable line", str(caught.exception))
            self.assertFalse(Path(str(state) + ".before-rollback").exists())

    def test_structurally_invalid_forward_output_is_refused_before_any_mutation(self):
        valid = "-P FORWARD ACCEPT\n-A FORWARD -i end0 -o end0 -j ACCEPT\n"
        outputs = [
            ("empty output", "", "policy line"),
            ("missing policy", "-A FORWARD -i end0 -o end0 -j ACCEPT\n", "policy line"),
            ("wrong policy chain", "-P INPUT ACCEPT\n", "policy line"),
            ("policy with extra tokens", "-P FORWARD ACCEPT extra\n", "policy line"),
            ("empty policy target", "-P FORWARD \"\"\n", "policy line"),
            ("unexpected chain operation", valid + "-A INPUT -j ACCEPT\n", "unexpected line"),
            ("empty append operation", "-P FORWARD ACCEPT\n-A FORWARD\n", "unexpected line"),
            ("blank output line", "-P FORWARD ACCEPT\n\n", "unexpected line"),
        ]
        for name, ipv4_output, fragment in outputs:
            with self.subTest(name=name):
                def runner(family, *args, ipv4_output=ipv4_output):
                    if list(args)[:2] == ["-S", "FORWARD"]:
                        return ipv4_output if family == "ipv4" else valid
                    raise hub_network.NetworkError("unexpected netfilter mutation")

                with tempfile.TemporaryDirectory() as temp:
                    state = Path(temp) / "isolation-state.json"
                    state.write_text(json.dumps(self.valid_state()))
                    with self.assertRaises(hub_network.NetworkError) as caught:
                        hub_network.rollback_isolation_policy(state, runner)
                    self.assertIn(fragment, str(caught.exception))
                    self.assertFalse(Path(str(state) + ".before-rollback").exists())

    def test_unreadable_family_during_rollback_is_refused_before_any_mutation(self):
        initial = [OVERLAY_SENTINEL, OBSOLETE_OWNED, UNRELATED_SENTINEL]
        for unreadable in ("ipv4", "ipv6"):
            with self.subTest(unreadable=unreadable):
                fake = FakeNetfilter(initial, list(initial))
                original = fake.__call__

                def runner(family, *args, fake=fake, original=original):
                    if family == unreadable and list(args)[:2] == ["-S", "FORWARD"]:
                        raise hub_network.NetworkError("permission denied")
                    return original(family, *args)

                with tempfile.TemporaryDirectory() as temp:
                    state = Path(temp) / "isolation-state.json"
                    state.write_text(json.dumps(self.valid_state()))
                    with self.assertRaises(hub_network.NetworkError) as caught:
                        hub_network.rollback_isolation_policy(state, runner)
                    self.assertIn("unreadable during rollback", str(caught.exception))
                self.assertEqual(fake.mutations, [])
                for family in ("ipv4", "ipv6"):
                    self.assertEqual(fake.rules[family], initial)

    def test_rollback_journals_the_current_state_and_survives_an_injected_failure(self):
        initial = [OVERLAY_SENTINEL, OBSOLETE_OWNED, UNRELATED_SENTINEL]
        fake = FakeNetfilter(initial, list(initial), fail_on_mutation=2)
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp) / "isolation-state.json"
            state.write_text(json.dumps(self.valid_state()))
            with self.assertRaises(hub_network.NetworkError) as caught:
                hub_network.rollback_isolation_policy(state, fake)
            self.assertIn("injected failure", str(caught.exception))
            journal = Path(str(state) + ".before-rollback")
            self.assertTrue(journal.exists(), "the pre-rollback journal must be written before mutating")
            journaled = json.loads(journal.read_text())
            owned_specs = [item["spec"] for item in journaled["families"]["ipv4"]["previous"]]
            self.assertEqual(owned_specs, [OBSOLETE_OWNED], journaled)
            # Recovery snapshots carry the exact unrelated sequence too, so a follow-up rollback
            # is held to the same positional boundary as the original state.
            self.assertEqual(journaled["families"]["ipv4"]["unrelated"],
                             json.loads(json.dumps(BASE_UNRELATED)), journaled)

            recovery = hub_network.rollback_isolation_policy(journal, fake)
            self.assertEqual(recovery["state"], str(journal))
            for family in ("ipv4", "ipv6"):
                self.assertEqual(fake.rules[family], initial)

    def test_journal_write_failure_is_refused_before_any_mutation(self):
        chain = [OVERLAY_SENTINEL, UNRELATED_SENTINEL]
        fake = FakeNetfilter(chain, list(chain))
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp) / "isolation-state.json"
            state.write_text(json.dumps(self.valid_state()))
            blocker = Path(temp) / "not-a-directory"
            blocker.write_text("x")
            with self.assertRaises(hub_network.NetworkError) as caught:
                hub_network.rollback_isolation_policy(state, fake, journal_path=blocker / "journal.json")
            self.assertIn("isolation rollback journal", str(caught.exception))
        self.assertEqual(fake.mutations, [])
        self.assertEqual(fake.rules["ipv4"], chain)
        self.assertEqual(fake.rules["ipv6"], chain)

    def test_journal_file_fsync_failure_is_refused_before_any_mutation(self):
        chain = [OVERLAY_SENTINEL, UNRELATED_SENTINEL]
        fake = FakeNetfilter(chain, list(chain))
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp) / "isolation-state.json"
            state.write_text(json.dumps(self.valid_state()))
            with mock.patch.object(hub_network.os, "fsync", side_effect=OSError("sync failed")):
                with self.assertRaises(hub_network.NetworkError) as caught:
                    hub_network.rollback_isolation_policy(state, fake)
            self.assertIn("isolation rollback journal", str(caught.exception))
            self.assertFalse(Path(str(state) + ".before-rollback").exists())
        self.assertEqual(fake.mutations, [])
        self.assertEqual(fake.rules["ipv4"], chain)
        self.assertEqual(fake.rules["ipv6"], chain)

    def test_malformed_current_owned_rule_is_refused_because_it_cannot_be_journaled(self):
        malformed_owned = ["-i", "end0", "-o", "enx1", "-p", "tcp", "-m", "comment",
                           "--comment", "kvm-hub-isolation", "-j", "DROP"]
        chain = [OVERLAY_SENTINEL, malformed_owned, UNRELATED_SENTINEL]
        fake = FakeNetfilter(chain, list(chain))
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp) / "isolation-state.json"
            state.write_text(json.dumps(self.valid_state()))
            with self.assertRaises(hub_network.NetworkError) as caught:
                hub_network.rollback_isolation_policy(state, fake)
            self.assertIn("well-formed owned isolation rule", str(caught.exception))
            self.assertFalse(Path(str(state) + ".before-rollback").exists())
        self.assertEqual(fake.mutations, [])
        self.assertEqual(fake.rules["ipv4"], chain)
        self.assertEqual(fake.rules["ipv6"], chain)

    def test_changed_unrelated_sequence_is_refused_before_journaling_or_mutation(self):
        replacement = ["-s", "198.51.100.99/32", "-j", "DROP"]
        addition = ["-s", "192.0.2.99/32", "-j", "DROP"]
        cases = [
            ("reordered", [UNRELATED_SENTINEL, OVERLAY_SENTINEL]),
            ("replaced", [OVERLAY_SENTINEL, replacement]),
            ("added", [OVERLAY_SENTINEL, addition, UNRELATED_SENTINEL]),
            ("removed", [OVERLAY_SENTINEL]),
        ]
        for name, chain in cases:
            with self.subTest(name=name):
                fake = FakeNetfilter(chain, list(chain))
                before = {family: [list(rule) for rule in fake.rules[family]]
                          for family in ("ipv4", "ipv6")}
                with tempfile.TemporaryDirectory() as temp:
                    state = Path(temp) / "isolation-state.json"
                    state.write_text(json.dumps(self.valid_state()))
                    with self.assertRaises(hub_network.NetworkError) as caught:
                        hub_network.rollback_isolation_policy(state, fake)
                    self.assertIn("unrelated rules changed", str(caught.exception))
                    self.assertFalse(Path(str(state) + ".before-rollback").exists())
                self.assertEqual(fake.mutations, [])
                for family in ("ipv4", "ipv6"):
                    self.assertEqual(fake.rules[family], before[family])

    def test_successful_rollback_restores_the_exact_chain_and_deletes_owned_rules_by_spec(self):
        current_owned = hub_network.isolation_spec(("end0", "enx1", "DROP"))
        initial = [OVERLAY_SENTINEL, current_owned, UNRELATED_SENTINEL]
        fake = FakeNetfilter(initial, list(initial))
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp) / "isolation-state.json"
            state.write_text(json.dumps(self.valid_state()))
            result = hub_network.rollback_isolation_policy(state, fake)
            self.assertEqual(result["journal"], str(state) + ".before-rollback")
            self.assertEqual(result["changed"], {"ipv4": True, "ipv6": True})
            exact = [OVERLAY_SENTINEL, OBSOLETE_OWNED, UNRELATED_SENTINEL]
            for family in ("ipv4", "ipv6"):
                self.assertEqual(fake.rules[family], exact)
            deletes = [args for _, args in fake.mutations if args[:2] == ["-D", "FORWARD"]]
            self.assertEqual([args[2:] for args in deletes], [current_owned, current_owned])
            self.assertFalse(any(len(args) == 3 and args[2].isdigit() for args in deletes), deletes)

    def test_successful_rollback_restores_interleaved_owned_rules_in_exact_chain_order(self):
        unrelated_a = ["-s", "192.0.2.10/32", "-j", "DROP"]
        unrelated_b = ["-s", "198.51.100.10/32", "-j", "DROP"]
        unrelated_c = ["-s", "203.0.113.10/32", "-j", "DROP"]
        first = hub_network.isolation_spec(("end0", "enx1", "DROP"))
        second = hub_network.isolation_spec(("enx1", "end0", "DROP"))
        current_first = hub_network.isolation_spec(("end0", "enx2", "DROP"))
        current_second = hub_network.isolation_spec(("enx2", "end0", "DROP"))
        current = [current_first, unrelated_a, current_second, unrelated_b, unrelated_c]
        entries = [
            {"ordinal": 0, "unrelated_before": 1, "key": ["end0", "enx1", "DROP"], "spec": first},
            {"ordinal": 1, "unrelated_before": 2, "key": ["enx1", "end0", "DROP"], "spec": second},
        ]
        state_data = {"schema": hub_network.ISOLATION_SCHEMA,
                      "families": {"ipv4": isolation_family(entries, [unrelated_a, unrelated_b, unrelated_c]),
                                   "ipv6": isolation_family(entries, [unrelated_a, unrelated_b, unrelated_c])}}
        fake = FakeNetfilter(current, list(current))
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp) / "isolation-state.json"
            state.write_text(json.dumps(state_data))
            hub_network.rollback_isolation_policy(state, fake)
        exact = [unrelated_a, first, unrelated_b, second, unrelated_c]
        for family in ("ipv4", "ipv6"):
            self.assertEqual(fake.rules[family], exact)

    def test_missing_state_file_is_a_network_error_before_any_mutation(self):
        fake = FakeNetfilter([OVERLAY_SENTINEL], [OVERLAY_SENTINEL])
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(hub_network.NetworkError):
                hub_network.rollback_isolation_policy(Path(temp) / "absent.json", fake)
        self.assertEqual(fake.mutations, [])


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
