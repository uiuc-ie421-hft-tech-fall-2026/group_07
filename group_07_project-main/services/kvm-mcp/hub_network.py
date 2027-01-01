#!/usr/bin/env python3
"""The hub's place on the network: which port faces people, which faces the servers.

Works on any Linux mini PC (Orange Pi, Raspberry Pi, x86 NUC); nothing here
knows the board. Two layouts, picked in /etc/kvm/hub-network.conf:

single  One port. The hub, the servers and their BMCs share one switch/LAN
        whose router hands out addresses. BMCs are found on the hub's LAN subnet.
dual    Two ports. The uplink (often the PoE port) faces people and the web;
        the management port goes to a private switch with the BMCs, where the
        hub is the DHCP server. Nothing routes between the two, so the BMCs are
        reachable only through the hub.

    hub_network.py status          JSON: mode, interfaces, addresses, leases, forwarding-policy
                                   evidence (read-only) and warnings
    hub_network.py sites --host H  the HTTPS names/addresses Caddy should answer to
    hub_network.py apply           (root, dual mode) address the management port and
                                   run DHCP for the BMCs in the foreground
    hub_network.py lan-guard       (root) keep a LAN inside 100.64.0.0/10 reachable while
                                   Tailscale runs; --once, --remove
"""

import argparse
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import socket
import subprocess
import sys
import time

CONFIG_PATH = "/etc/kvm/hub-network.conf"
NETBOOT_CONFIG_PATH = "/etc/pikvm/netboot.conf"
SYSFS_NET = Path("/sys/class/net")
DEFAULTS = {
    "MODE": "auto",            # auto, single, dual
    "UPLINK_IF": "auto",       # auto = the interface holding the default route
    "MGMT_IF": "",             # dual mode: the port wired to the BMC switch; auto = first other wired port
    "MGMT_ADDR": "10.67.0.1/24",
    "MGMT_DHCP": "1",
    "MGMT_DHCP_RANGE": "10.67.0.100,10.67.0.199",
    "MGMT_RESERVATIONS": "",   # mac=ip[=name] separated by spaces
    "LEASE_FILE": "/var/lib/kvm/mgmt-dhcp.leases",
    "EXTRA_HOSTS": "",         # more names/addresses for the HTTPS certificate, space separated
}
VIRTUAL_PREFIXES = ("lo", "docker", "veth", "br-", "virbr", "tailscale", "wg", "tun", "tap", "zt", "dummy")
# Interfaces that can carry the same addresses around the physical uplink/management pair.
# The list intentionally errs on the side of naming tunnels and VPN-like devices: their presence
# does not prove traffic uses them, but it means interface-scoped firewall evidence is ambiguous.
OVERLAY_PREFIXES = ("tailscale", "wg", "tun", "tap", "zt", "vpn", "ppp", "nebula", "zerotier",
                    "wireguard", "openvpn", "ovpn", "ipsec", "xfrm", "l2tp", "pptp",
                    "vxlan", "gre", "ipip", "ip6tnl", "sit")
IP_FORWARD_PATH = Path("/proc/sys/net/ipv4/ip_forward")
IPV6_FORWARD_PATH = Path("/proc/sys/net/ipv6/conf/all/forwarding")
IFNAME_RE = re.compile(r"[A-Za-z0-9_.:@-]{1,15}")
MAC_RE = re.compile(r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}")


class NetworkError(Exception):
    pass


# --- configuration -----------------------------------------------------------

def parse_conf(text):
    values = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.split(" #", 1)[0].strip().strip('"').strip("'")
        values[key.strip()] = value
    return values


def load(path=None):
    path = Path(path or os.environ.get("KVM_HUB_NETWORK_CONF") or CONFIG_PATH)
    config = dict(DEFAULTS)
    try:
        config.update(parse_conf(path.read_text()))
        config["source"] = str(path)
    except OSError:
        config["source"] = None
    return config


# --- what the machine has ------------------------------------------------------

def default_runner(argv):
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return result.stdout if result.returncode == 0 else ""


def interface_kind(name, sysfs=SYSFS_NET):
    if name.startswith(VIRTUAL_PREFIXES):
        return "virtual"
    base = Path(sysfs) / name
    if (base / "wireless").exists() or (base / "phy80211").exists():
        return "wifi"
    if base.exists() and not (base / "device").exists():
        return "virtual"
    return "wired"


def interfaces(runner=default_runner, sysfs=SYSFS_NET):
    """Every interface with its kind, state, MAC and IPv4/IPv6 addresses (from `ip -j addr`)."""
    try:
        raw = json.loads(runner(["ip", "-j", "addr", "show"]) or "[]")
    except ValueError:
        raw = []
    found = []
    for item in raw:
        name = item.get("ifname", "")
        if not name or name == "lo":
            continue
        ipv4, ipv6 = [], []
        for info in item.get("addr_info", []):
            if "local" not in info or "prefixlen" not in info:
                continue
            address = f"{info['local']}/{info['prefixlen']}"
            if info.get("family") == "inet":
                ipv4.append(address)
            elif info.get("family") == "inet6":
                ipv6.append(address)
        found.append({"name": name, "kind": interface_kind(name, sysfs), "mac": item.get("address"),
                      "state": (item.get("operstate") or "UNKNOWN").lower(),
                      "carrier": "LOWER_UP" in item.get("flags", []), "ipv4": ipv4, "ipv6": ipv6})
    return found


def default_route_interfaces(runner=default_runner):
    try:
        routes = json.loads(runner(["ip", "-j", "-4", "route", "show", "default"]) or "[]")
    except ValueError:
        routes = []
    return [route["dev"] for route in routes if route.get("dev")]


def route_interface(host, runner=default_runner):
    """The interface the kernel would use to reach `host` (an IPv4 address), or None."""
    try:
        routes = json.loads(runner(["ip", "-j", "-4", "route", "get", host]) or "[]")
    except ValueError:
        return None
    return routes[0].get("dev") if routes and isinstance(routes[0], dict) else None


def vlan_of(name):
    """`end0.10` -> {"parent": "end0", "id": 10}; None for an interface that is not a VLAN."""
    parent, dot, vid = name.rpartition(".")
    return {"parent": parent, "id": int(vid)} if dot and parent and vid.isdigit() else None


def read_leases(path):
    """dnsmasq lease file lines: expiry mac ip hostname client-id."""
    leases = []
    try:
        lines = Path(path).read_text().splitlines()
    except OSError:
        return leases
    for line in lines:
        parts = line.split()
        if len(parts) >= 4 and MAC_RE.fullmatch(parts[1]):
            leases.append({"expires": int(parts[0]) if parts[0].isdigit() else None, "mac": parts[1].lower(),
                           "ip": parts[2], "hostname": None if parts[3] == "*" else parts[3]})
    return leases


def read_ipv4_forwarding():
    return IP_FORWARD_PATH.read_text()


def read_ipv6_forwarding():
    return IPV6_FORWARD_PATH.read_text()


def forwarding_switch(reader):
    """Normalize one forwarding sysctl without treating an unreadable/invalid value as off."""
    try:
        raw = reader()
    except OSError:
        return {"state": "unknown", "raw": None, "error": "unreadable"}
    if isinstance(raw, bytes):
        try:
            raw = raw.decode()
        except UnicodeDecodeError:
            return {"state": "unknown", "raw": None, "error": "invalid"}
    text = str(raw).strip()
    if text == "1":
        return {"state": "enabled", "raw": text}
    if text == "0":
        return {"state": "disabled", "raw": text}
    return {"state": "unknown", "raw": text, "error": "invalid"}


def ip_forwarding(reader=None):
    state = forwarding_switch(reader or read_ipv4_forwarding)["state"]
    return {"enabled": True, "disabled": False}.get(state)


# --- read-only forwarding-policy evidence -----------------------------------------

def _read_only_output(runner, argv):
    try:
        return runner(list(argv)) or ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _json_list_command(runner, argv):
    output = _read_only_output(runner, argv)
    if not output.strip():
        return None, "unreadable"
    try:
        data = json.loads(output)
    except ValueError:
        return None, "unreadable"
    if not isinstance(data, list):
        return None, "unreadable"
    return data, "readable"


def _interface_pattern_matches(pattern, interface):
    if not pattern or not interface:
        return False
    if pattern == "+":
        return True
    if pattern.endswith("+"):
        return interface.startswith(pattern[:-1])
    return pattern == interface


def _rule_parts(tokens):
    """Split one iptables rule into interface constraints, its target and other conditions.

    Anything beyond interface constraints, a comment and the target is a match condition. Such a
    rule may be important, but it is not unconditional evidence for the whole direction.
    """
    parts = {"input": [], "output": [], "not_input": [], "not_output": [], "target": None,
             "conditional": []}
    i = 0
    while i < len(tokens):
        negated = False
        token = tokens[i]
        if token == "!" and i + 1 < len(tokens):
            negated = True
            i += 1
            token = tokens[i]
        if token in ("-i", "-o") and i + 1 < len(tokens):
            key = ("not_" if negated else "") + ("input" if token == "-i" else "output")
            parts[key].append(tokens[i + 1])
            i += 2
            continue
        if token in ("-j", "-g") and i + 1 < len(tokens) and not negated:
            parts["target"] = tokens[i + 1]
            i += 2
            continue
        if token == "-m" and i + 1 < len(tokens) and tokens[i + 1] == "comment":
            i += 2
            continue
        if token == "--comment" and i + 1 < len(tokens):
            i += 2
            continue
        if token == "--reject-with" and i + 1 < len(tokens):
            i += 2  # a REJECT target option, not an additional packet-match condition
            continue
        if negated:
            parts["conditional"].append("!")
        parts["conditional"].append(token)
        i += 1
    return parts


def _constraint_matches(patterns, negated, interface):
    if patterns:
        return all(_interface_pattern_matches(pattern, interface) for pattern in patterns)
    return not any(_interface_pattern_matches(pattern, interface) for pattern in negated)


def forward_filter_verdict(output, source_interface, target_interface):
    """A conservative verdict for one direction through the filter table's FORWARD chain.

    `denied` means an unconditional terminating deny or a DROP policy covers the direction;
    `allowed` means the same for ACCEPT. Conditional rules and user-chain jumps are evidence we
    cannot resolve statically, so they produce `unknown` rather than a comforting answer.
    """
    empty = {"verdict": "unknown", "policy": None, "basis": None, "uncertainties": []}
    if not (output or "").strip():
        return dict(empty, verdict="unreadable", basis="the FORWARD chain could not be read",
                    uncertainties=["firewall data is unreadable (missing permission or command)"])
    policy, rules, malformed = None, [], []
    for line_number, line in enumerate(output.splitlines(), 1):
        if not line.strip():
            continue
        try:
            tokens = shlex.split(line)
        except ValueError:
            malformed.append(str(line_number))
            continue
        if len(tokens) >= 3 and tokens[:2] == ["-P", "FORWARD"]:
            policy = tokens[2]
        elif len(tokens) >= 2 and tokens[:2] == ["-A", "FORWARD"]:
            rules.append((len(rules) + 1, tokens[2:]))
    direction = f"{source_interface} -> {target_interface}"
    if malformed:
        return dict(empty, policy=policy,
                    uncertainties=["some firewall lines could not be parsed: " + ",".join(malformed)])
    if policy is None and not rules:
        return dict(empty, uncertainties=["the firewall output has no FORWARD chain"])
    nonterminating = {"LOG", "NFLOG", "MARK", "CONNMARK", "SECMARK", "CONNSECMARK", "NOTRACK", "TRACE"}
    for number, spec in rules:
        parts = _rule_parts(spec)
        target = parts["target"]
        if target is None:
            continue  # a match with no target does not terminate the chain
        if not _constraint_matches(parts["input"], parts["not_input"], source_interface):
            continue
        if not _constraint_matches(parts["output"], parts["not_output"], target_interface):
            continue
        upper = target.upper()
        if upper in ("ACCEPT", "DROP", "REJECT"):
            if parts["conditional"]:
                return dict(empty, policy=policy,
                            uncertainties=[f"FORWARD rule {number} can match {direction} but has additional "
                                           "match conditions, so it is not unconditional evidence"])
            verdict = "allowed" if upper == "ACCEPT" else "denied"
            return {"verdict": verdict, "policy": policy,
                    "basis": f"FORWARD rule {number} is the first unconditional {upper} for {direction}",
                    "uncertainties": []}
        if upper in nonterminating:
            continue
        return dict(empty, policy=policy,
                    uncertainties=[f"FORWARD rule {number} jumps to {target}; that target is not decoded"])
    if policy == "ACCEPT":
        return {"verdict": "allowed", "policy": policy,
                "basis": f"no unconditional FORWARD rule decides {direction}; the chain policy is ACCEPT",
                "uncertainties": []}
    if policy == "DROP":
        return {"verdict": "denied", "policy": policy,
                "basis": f"no unconditional FORWARD rule decides {direction}; the chain policy is DROP",
                "uncertainties": []}
    return dict(empty, policy=policy,
                uncertainties=["the FORWARD chain policy is missing or not a deciding target"])


def _networks_of(entry, family):
    key = "ipv4" if family == "ipv4" else "ipv6"
    networks = []
    for address in (entry or {}).get(key, []):
        try:
            interface = ipaddress.ip_interface(address)
        except ValueError:
            continue
        if interface.ip.is_link_local or interface.ip.is_unspecified:
            continue
        if interface.network not in networks:
            networks.append(interface.network)
    return networks


def _configured_network(text, family):
    if not text:
        return None
    try:
        network = ipaddress.ip_network(text, strict=False)
    except ValueError:
        return None
    version = 4 if family == "ipv4" else 6
    return network if network.version == version else None


def is_overlay_interface(name):
    return bool(name) and str(name).lower().startswith(OVERLAY_PREFIXES)


def _route_network(route, family):
    version = 4 if family == "ipv4" else 6
    destination = route.get("dst") or "default"
    if not isinstance(destination, str):
        return None
    destination = destination.strip()
    if destination == "default":
        return ipaddress.ip_network("0.0.0.0/0" if version == 4 else "::/0")
    if not destination or destination.startswith(("local ", "broadcast ", "multicast ")):
        return None
    if "/" not in destination:
        destination += "/32" if version == 4 else "/128"
    try:
        network = ipaddress.ip_network(destination, strict=False)
    except ValueError:
        return None
    return network if network.version == version else None


def _route_interfaces(route):
    """Every egress interface named by a route, including multipath nexthops."""
    names = []
    direct = str(route.get("dev") or "")
    if direct:
        names.append(direct)
    nexthops = route.get("nexthops")
    if isinstance(nexthops, list):
        for hop in nexthops:
            if not isinstance(hop, dict):
                continue
            name = str(hop.get("dev") or "")
            if name and name not in names:
                names.append(name)
    return names


def _overlay_ambiguities(routes, role_networks, family):
    """Overlay routes overlapping either role network. Each item names the ambiguous interface."""
    items, seen = [], set()
    for route in routes or []:
        if not isinstance(route, dict):
            continue
        interfaces = [name for name in _route_interfaces(route) if is_overlay_interface(name)]
        if not interfaces:
            continue
        network = _route_network(route, family)
        overlaps = []
        if network is None:
            overlaps.append("destination unreadable")
            route_text = "unreadable"
        else:
            route_text = str(network)
            if network.prefixlen == 0:
                overlaps.append("default route")
            for role in ("uplink", "management"):
                for role_network in role_networks[role]:
                    if network.overlaps(role_network):
                        overlaps.append(f"{role} {role_network}")
        if overlaps:
            for interface in interfaces:
                key = (interface, route_text)
                if key not in seen:
                    seen.add(key)
                    items.append({"interface": interface, "route": route_text, "overlaps": overlaps})
    return items


def _overlapping_pair(first, second):
    for left in first:
        for right in second:
            if left.overlaps(right):
                return left, right
    return None


def _assess_direction(family, source_role, target_role, source_interface, target_interface,
                      switch, filter_info, same_interface, overlapping_networks,
                      routes_state, ambiguities):
    basis, uncertainties = [], []
    topology_contradiction = False
    if same_interface:
        basis.append(f"uplink and management are the same interface ({source_interface})")
        topology_contradiction = True
    elif overlapping_networks:
        left, right = overlapping_networks
        basis.append(f"the uplink network {left} overlaps the management network {right}")
        topology_contradiction = True
    else:
        basis.append("uplink and management are distinct interfaces with no overlapping role network")
    basis.append(f"{family} forwarding is {switch['state']}")
    if filter_info.get("basis"):
        basis.append(filter_info["basis"])
    uncertainties.extend(filter_info.get("uncertainties", []))
    if routes_state != "readable":
        uncertainties.append(f"{family} routes are unreadable; overlay paths cannot be excluded")
    elif ambiguities:
        names = ", ".join(sorted({item["interface"] for item in ambiguities}))
        uncertainties.append(f"ambiguous overlay interface(s) overlap this family: {names}")
    if switch["state"] == "unknown":
        uncertainties.append(f"the {family} forwarding switch is {switch.get('error', 'unknown')}")

    if topology_contradiction:
        isolation = "contradicted"
        basis.append("the shared interface/LAN contradicts isolation independently of forwarding or filtering")
    elif switch["state"] == "disabled":
        isolation = "established"
        basis.append("distinct interfaces plus disabled forwarding establish isolation for this family")
    elif switch["state"] == "enabled":
        if filter_info["verdict"] == "allowed":
            isolation = "contradicted"
            basis.append("enabled forwarding plus an allowed filter verdict contradicts isolation as configuration evidence")
        elif filter_info["verdict"] == "denied":
            if routes_state == "readable" and not ambiguities:
                isolation = "established"
                basis.append("enabled forwarding is offset by an explicit compatible deny with no route/overlay ambiguity")
            else:
                isolation = "unknown"
        else:
            isolation = "unknown"
    else:
        isolation = "unknown"
    return {"source_role": source_role, "target_role": target_role,
            "source_interface": source_interface, "target_interface": target_interface,
            "forwarding_switch": switch["state"], "filter_verdict": filter_info["verdict"],
            "filter_policy": filter_info.get("policy"), "isolation": isolation,
            "basis": basis, "uncertainties": uncertainties, "packet_reachability": "untested"}


def forwarding_policy(uplink_interface, management_interface, found, runner=default_runner,
                      ipv4_reader=None, ipv6_reader=None, management_network=None):
    """Explain the effective uplink/management forwarding policy without changing the host.

    The report is policy evidence only. It never sends probe packets, so packet reachability is
    always `untested`; NET02's disposable-network test is the boundary for that proof.
    """
    ipv4_reader = ipv4_reader or read_ipv4_forwarding
    ipv6_reader = ipv6_reader or read_ipv6_forwarding
    by_name = {entry.get("name"): entry for entry in found}
    role_names = {"uplink": uplink_interface, "management": management_interface}
    role_entries = {role: by_name.get(name) or {} for role, name in role_names.items()}
    networks = {}
    for family in ("ipv4", "ipv6"):
        per_role = {role: _networks_of(role_entries[role], family) for role in ("uplink", "management")}
        configured = _configured_network(management_network, family)
        if configured is not None and configured not in per_role["management"]:
            per_role["management"].append(configured)
        networks[family] = per_role

    interface_roles = {}
    for role, name in role_names.items():
        entry = role_entries[role]
        interface_roles[role] = {
            "interface": name, "present": bool(entry), "kind": entry.get("kind"),
            "state": entry.get("state"), "carrier": entry.get("carrier"),
            "ipv4": list(entry.get("ipv4", [])), "ipv6": list(entry.get("ipv6", [])),
            "networks": {family: [str(network) for network in networks[family][role]]
                         for family in ("ipv4", "ipv6")},
        }

    switches = {}
    for family, reader, path in (("ipv4", ipv4_reader, IP_FORWARD_PATH),
                                 ("ipv6", ipv6_reader, IPV6_FORWARD_PATH)):
        switches[family] = dict(forwarding_switch(reader), path=str(path))

    filter_commands = {"ipv4": ["iptables", "-w", "-S"], "ipv6": ["ip6tables", "-w", "-S"]}
    route_commands = {"ipv4": ["ip", "-j", "-4", "route", "show"],
                      "ipv6": ["ip", "-j", "-6", "route", "show"]}
    filter_output = {family: _read_only_output(runner, argv) for family, argv in filter_commands.items()}
    routes, route_states = {}, {}
    for family, argv in route_commands.items():
        routes[family], route_states[family] = _json_list_command(runner, argv)
    ambiguities = {family: _overlay_ambiguities(routes[family], networks[family], family)
                   for family in ("ipv4", "ipv6")}

    families, states = {}, []
    for family in ("ipv4", "ipv6"):
        overlapping = _overlapping_pair(networks[family]["uplink"], networks[family]["management"])
        same_interface = uplink_interface == management_interface
        directions = {}
        for source_role, target_role in (("uplink", "management"), ("management", "uplink")):
            source_interface = role_names[source_role]
            target_interface = role_names[target_role]
            filter_info = forward_filter_verdict(filter_output[family], source_interface, target_interface)
            key = f"{source_role}_to_{target_role}"
            directions[key] = _assess_direction(
                family, source_role, target_role, source_interface, target_interface,
                switches[family], filter_info, same_interface, overlapping,
                route_states[family], ambiguities[family])
            states.append(directions[key]["isolation"])
        families[family] = {
            "forwarding": switches[family],
            "filter_command": " ".join(filter_commands[family]),
            "routes": {"command": " ".join(route_commands[family]), "state": route_states[family]},
            "topology": {"same_interface": same_interface,
                         "overlapping_networks": [str(item) for item in overlapping] if overlapping else None},
            "directions": directions,
        }
    if "contradicted" in states:
        summary = "contradicted"
    elif states and all(state == "established" for state in states):
        summary = "established"
    else:
        summary = "unknown"
    ambiguous_interfaces = []
    for family in ("ipv4", "ipv6"):
        ambiguous_interfaces.extend(dict({"family": family}, **item) for item in ambiguities[family])
    return {"packet_reachability": "untested", "summary": summary,
            "interface_roles": interface_roles, "ambiguous_interfaces": ambiguous_interfaces,
            "families": families,
            "note": "policy evidence only; packet reachability requires an isolated packet test"}


# --- deciding the layout ---------------------------------------------------------

def _network_of(addresses):
    for address in addresses:
        iface = ipaddress.ip_interface(address)
        if not iface.ip.is_link_local:
            return str(iface.network)
    return None


def plan(config, found, default_ifs):
    """Resolve the configured roles against the interfaces that exist."""
    by_name = {entry["name"]: entry for entry in found}
    warnings = []
    uplink = config.get("UPLINK_IF", "auto") or "auto"
    if uplink == "auto":
        uplink = next((name for name in default_ifs if name in by_name), None)
        if uplink is None:
            uplink = next((e["name"] for e in found if e["kind"] in ("wired", "wifi") and e["ipv4"]), None)
    elif uplink not in by_name:
        warnings.append(f"UPLINK_IF={uplink} does not exist on this machine")
    mode = (config.get("MODE") or "auto").lower()
    mgmt = (config.get("MGMT_IF") or "").strip()
    if mode not in ("auto", "single", "dual"):
        raise NetworkError("MODE must be auto, single or dual")
    if mode == "auto":
        mode = "dual" if mgmt else "single"
    if mode == "dual" and mgmt in ("", "auto"):
        mgmt = next((e["name"] for e in found if e["kind"] == "wired" and e["name"] != uplink), "")
        if not mgmt:
            warnings.append("two-port mode needs a second wired port (a USB Ethernet adapter); none was found")
    if mode == "dual" and mgmt:
        if mgmt == uplink:
            raise NetworkError(f"MGMT_IF={mgmt} is also the uplink; the management port must be a separate port")
        if mgmt in default_ifs:
            raise NetworkError(f"MGMT_IF={mgmt} holds a default route; refusing to run DHCP towards the uplink")
        if mgmt not in by_name:
            warnings.append(f"MGMT_IF={mgmt} does not exist (is the USB Ethernet adapter plugged in?)")
    result = {"mode": mode, "uplink": uplink, "management_interface": mgmt if mode == "dual" else uplink,
              "warnings": warnings}
    if mode == "dual":
        try:
            address = ipaddress.IPv4Interface(config["MGMT_ADDR"])
        except ValueError as error:
            raise NetworkError(f"MGMT_ADDR: {error}") from error
        result["management_address"] = str(address)
        result["management_network"] = str(address.network)
        uplink_net = _network_of((by_name.get(uplink) or {}).get("ipv4", []))
        if uplink_net and ipaddress.ip_network(uplink_net).overlaps(address.network):
            raise NetworkError(f"MGMT_ADDR {address} overlaps the uplink network {uplink_net}; pick another subnet")
    else:
        result["management_network"] = _network_of((by_name.get(uplink) or {}).get("ipv4", []))
    return result


def dhcp_range(config, network):
    try:
        first, last = (ipaddress.IPv4Address(value.strip()) for value in config["MGMT_DHCP_RANGE"].split(","))
    except ValueError as error:
        raise NetworkError(f"MGMT_DHCP_RANGE: {error}") from error
    net = ipaddress.ip_network(network)
    if first not in net or last not in net or first > last:
        raise NetworkError(f"MGMT_DHCP_RANGE must lie inside {network}")
    return first, last


def reservations(config):
    entries = []
    for item in (config.get("MGMT_RESERVATIONS") or "").split():
        parts = item.split("=")
        if len(parts) not in (2, 3) or not MAC_RE.fullmatch(parts[0]):
            raise NetworkError(f"bad reservation {item!r}; use mac=ip or mac=ip=name")
        ipaddress.IPv4Address(parts[1])
        entries.append(parts)
    return entries


def dnsmasq_config(config, layout):
    """dnsmasq settings for DHCP on the management port only (no DNS)."""
    iface = layout["management_interface"]
    if not IFNAME_RE.fullmatch(iface or ""):
        raise NetworkError("no valid management interface")
    address = ipaddress.IPv4Interface(layout["management_address"])
    first, last = dhcp_range(config, layout["management_network"])
    if first <= address.ip <= last:
        raise NetworkError("MGMT_DHCP_RANGE must not include the hub's own MGMT_ADDR")
    lines = ["# Written by hub_network.py; edit /etc/kvm/hub-network.conf instead.",
             "port=0", f"interface={iface}", "bind-interfaces", "except-interface=lo",
             f"dhcp-range={first},{last},{address.network.netmask},12h",
             # BMCs need no gateway or DNS from us: nothing on this switch should reach the internet.
             "dhcp-option=option:router", "dhcp-option=option:dns-server",
             f"dhcp-leasefile={config['LEASE_FILE']}", "dhcp-authoritative", "log-dhcp"]
    for parts in reservations(config):
        lines.append("dhcp-host=" + ",".join([parts[0], parts[1], *parts[2:]]))
    return "\n".join(lines) + "\n"


def netboot_conflict(layout, netboot_path=NETBOOT_CONFIG_PATH):
    try:
        netboot = parse_conf(Path(netboot_path).read_text())
    except OSError:
        return None
    if netboot.get("ENABLE") == "1" and netboot.get("IFACE") == layout.get("management_interface") \
            and layout["mode"] == "dual":
        return (f"netboot already serves DHCP on {netboot['IFACE']}; give netboot its own port or set "
                "MGMT_DHCP=0 and add the BMCs to netboot's range")
    return None


# --- reporting -------------------------------------------------------------------

def status(config, runner=default_runner, sysfs=SYSFS_NET, bmc_hosts=(),
           ipv4_reader=None, ipv6_reader=None):
    found = interfaces(runner, sysfs)
    defaults = default_route_interfaces(runner)
    try:
        layout = plan(config, found, defaults)
    except NetworkError as error:
        return {"mode": config.get("MODE"), "error": str(error), "interfaces": found, "config": config.get("source")}
    by_name = {entry["name"]: entry for entry in found}
    uplink = by_name.get(layout["uplink"]) or {}
    mgmt_if = by_name.get(layout["management_interface"]) or {}
    report = {
        "mode": layout["mode"], "config": config.get("source"), "hostname": socket.gethostname(),
        "uplink": {"interface": layout["uplink"], "kind": uplink.get("kind"), "ipv4": uplink.get("ipv4", []),
                   "default_route": layout["uplink"] in defaults},
        "management": {"interface": layout["management_interface"], "network": layout.get("management_network"),
                       "ipv4": mgmt_if.get("ipv4", []), "carrier": mgmt_if.get("carrier")},
        "interfaces": found, "warnings": list(layout["warnings"]),
    }
    if layout["mode"] == "dual":
        report["management"].update({"address": layout["management_address"],
                                     "dhcp": config.get("MGMT_DHCP") == "1",
                                     "leases": read_leases(config["LEASE_FILE"])})
        if layout["management_address"] not in mgmt_if.get("ipv4", []):
            report["warnings"].append("the management port does not have its address yet; is kvm-hub-net running?")
        conflict = netboot_conflict(layout)
        if conflict:
            report["warnings"].append(conflict)
    else:
        report["management"]["leases"] = []
    # Where the configured BMCs really are: a one-port hub may reach them over a VLAN
    # sub-interface (end0.10) or a second network rather than the uplink LAN itself.
    routes = []
    for host in bmc_hosts:
        try:
            ipaddress.IPv4Address(host)
        except ValueError:
            continue  # names are not resolved here; that could block the status page
        routes.append({"host": host, "interface": route_interface(host, runner)})
    report["bmc_routes"] = routes
    devices = {route["interface"] for route in routes if route["interface"]}
    if layout["mode"] != "dual" and len(devices) == 1:
        device = devices.pop()
        if device != layout["uplink"]:
            entry = by_name.get(device) or {}
            report["management"].update({"interface": device, "network": _network_of(entry.get("ipv4", [])),
                                         "ipv4": entry.get("ipv4", []), "carrier": entry.get("carrier")})
            if vlan_of(device):
                report["management"]["vlan"] = vlan_of(device)
    if uplink.get("kind") == "wifi":
        report["warnings"].append("the uplink is Wi-Fi; video and SOL are smoother over Ethernet")
    forwarding = forwarding_policy(report["uplink"]["interface"], report["management"]["interface"], found, runner,
                                   ipv4_reader=ipv4_reader, ipv6_reader=ipv6_reader,
                                   management_network=report["management"].get("network"))
    report["forwarding"] = forwarding
    if layout["mode"] == "dual" and forwarding["families"]["ipv4"]["forwarding"]["state"] == "enabled":
        report["warnings"].append("IPv4 forwarding is on (Docker or a router package?); the BMC network "
                                  "may be reachable from the uplink")
    return report


def tailscale_names(runner=default_runner):
    if not shutil.which("tailscale"):
        return []
    try:
        data = json.loads(runner(["tailscale", "status", "--json"]) or "{}")
    except ValueError:
        return []
    me = data.get("Self") or {}
    # Caddy fetches a certificate for any *.ts.net name from tailscaled, whatever the site's `tls`
    # says, and fails every handshake for it when the tailnet has HTTPS certificates turned off.
    # So the name joins only when Tailscale says it can certify it (CertDomains); the 100.x
    # address always works with the hub's own CA.
    dns_name = (me.get("DNSName") or "").rstrip(".")
    names = [dns_name] if dns_name in (data.get("CertDomains") or []) else []
    names += [ip for ip in (me.get("TailscaleIPs") or []) if ":" not in ip]
    return [name for name in names if name]


HOST_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?")


def sites(host, config, report, runner=default_runner):
    """Names and addresses the hub's HTTPS certificate should cover, primary first."""
    names = [host]
    hostname = (report.get("hostname") or socket.gethostname()).split(".")[0]
    if hostname and hostname != "localhost":
        names.append(f"{hostname}.local")
    for key in ("uplink", "management"):
        for address in (report.get(key) or {}).get("ipv4", []):
            names.append(address.split("/")[0])
    names += tailscale_names(runner)
    names += (config.get("EXTRA_HOSTS") or "").split()
    unique = []
    for name in names:
        if name and HOST_RE.fullmatch(name) and name not in unique:
            unique.append(name)
    return unique


# --- applying (dual mode) -----------------------------------------------------------

def apply(config, runner=default_runner, execute=True):
    found = interfaces(runner)
    layout = plan(config, found, default_route_interfaces(runner))
    if layout["mode"] != "dual":
        print("single-port mode: nothing to set up; BMCs share the uplink LAN")
        return 0
    iface = layout["management_interface"]
    if iface not in {entry["name"] for entry in found}:
        raise NetworkError(f"management port {iface} is not present")
    conflict = netboot_conflict(layout)
    if conflict and config.get("MGMT_DHCP") == "1":
        raise NetworkError(conflict)
    if shutil.which("nmcli"):
        # Keep NetworkManager from fighting over the port (and from adding a default route on it).
        subprocess.run(["nmcli", "device", "set", iface, "managed", "no"], capture_output=True)
    subprocess.run(["ip", "link", "set", "dev", iface, "up"], check=True)
    current = {entry["name"]: entry for entry in found}[iface]["ipv4"]
    if layout["management_address"] not in current:
        subprocess.run(["ip", "-4", "addr", "add", layout["management_address"], "dev", iface], check=True)
    if config.get("MGMT_DHCP") != "1":
        print(f"{iface} has {layout['management_address']}; DHCP is off (MGMT_DHCP=0)")
        return 0
    run_dir = Path(os.environ.get("KVM_HUB_NET_RUN_DIR", "/run/kvm-hub-net"))
    run_dir.mkdir(parents=True, exist_ok=True)
    Path(config["LEASE_FILE"]).parent.mkdir(parents=True, exist_ok=True)
    conf = run_dir / "dnsmasq.conf"
    conf.write_text(dnsmasq_config(config, layout))
    argv = ["dnsmasq", "--keep-in-foreground", "--conf-file=" + str(conf), "--pid-file=" + str(run_dir / "pid")]
    print(f"DHCP for BMCs on {iface} ({layout['management_network']})", flush=True)
    if execute:
        os.execvp(argv[0], argv)
    return 0


# --- reproducible role isolation in a disposable lab -------------------------------
#
# The production unit does not install firewall policy. These helpers exist so a lab can render,
# inspect, apply and undo one explicit interface-scoped policy before any operator considers a
# production change. The CLI requires both --lab and a roles file containing "lab": true.

ISOLATION_RULE_COMMENT = "kvm-hub-isolation"
ISOLATION_SCHEMA = "kvm-hub-isolation-v2"
ISOLATION_COMMANDS = {"ipv4": "iptables", "ipv6": "ip6tables"}
ROLE_NAME_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")


def netfilter(family, *args):
    """Run iptables/ip6tables for one address family and raise with its stderr on failure."""
    command = ISOLATION_COMMANDS[family]
    try:
        result = subprocess.run([command, "-w", *args], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise NetworkError(f"{command} {' '.join(args)}: {error}") from error
    if result.returncode != 0:
        raise NetworkError(f"{command} {' '.join(args)}: {result.stderr.strip() or 'exit ' + str(result.returncode)}")
    return result.stdout


def forward_entries(output):
    """FORWARD rules from `iptables -S FORWARD` as token lists, in chain order.

    The command's output has a fixed shape: one `-P FORWARD <target>` policy line followed by
    nonempty `-A FORWARD` rule lines. Anything else is evidence that the input is not the chain
    dump rollback believes it is interpreting, so it is rejected rather than silently ignored.
    """
    entries = []
    lines = (output or "").splitlines()
    if not lines:
        raise NetworkError("netfilter rule output has no -P FORWARD policy line")
    for line_number, line in enumerate(lines, 1):
        try:
            tokens = shlex.split(line)
        except ValueError as error:
            raise NetworkError(f"netfilter rule output has an unparseable line: {line[:120]!r}") from error
        if line_number == 1:
            if len(tokens) != 3 or tokens[:2] != ["-P", "FORWARD"] or not tokens[2]:
                raise NetworkError("netfilter rule output has no -P FORWARD policy line")
            continue
        if len(tokens) > 2 and tokens[:2] == ["-A", "FORWARD"]:
            entries.append(tokens[2:])
            continue
        raise NetworkError(f"netfilter rule output has an unexpected line: {line[:120]!r}")
    return entries


def isolation_rule(tokens):
    """One owned isolation rule's normalized key and original spec, or None for an unrelated rule."""
    if _option(tokens, "--comment") != ISOLATION_RULE_COMMENT:
        return None
    parts = _rule_parts(tokens)
    valid = (not parts["conditional"] and len(parts["input"]) == 1 and len(parts["output"]) == 1
             and not parts["not_input"] and not parts["not_output"] and parts["target"])
    key = (parts["input"][0], parts["output"][0], parts["target"]) if valid else None
    return {"key": key, "spec": list(tokens), "well_formed": bool(key)}


def parse_isolation_entries(entries):
    """Owned rules in chain order, with enough position information to restore them later."""
    owned, unrelated_before = [], 0
    for position, tokens in enumerate(entries):
        rule = isolation_rule(tokens)
        if rule is None:
            unrelated_before += 1
            continue
        owned.append(dict(rule, position=position, unrelated_before=unrelated_before))
    return owned


def unrelated_entries(entries):
    """The complete ordered subsequence of rules rollback must not reinterpret or move."""
    return [list(tokens) for tokens in entries if isolation_rule(tokens) is None]


def isolation_spec(key):
    source, target, verdict = key
    return ["-i", source, "-o", target, "-m", "comment", "--comment", ISOLATION_RULE_COMMENT,
            "-j", verdict]


def desired_isolation_keys(role_interfaces):
    """Every ordered pair of distinct lab roles, in the roles file's stable order."""
    items = list(role_interfaces.items())
    keys = []
    for source_role, source_interface in items:
        for target_role, target_interface in items:
            if source_role != target_role:
                keys.append((source_interface, target_interface, "DROP"))
    return keys


def validate_isolation_roles(role_interfaces, found):
    """Resolve lab role names to present interfaces and reject unsafe topology combinations."""
    errors = []
    if not isinstance(role_interfaces, dict) or len(role_interfaces) < 2:
        errors.append("the lab role table must name at least two roles")
        role_interfaces = {}
    by_name = {entry.get("name"): entry for entry in found}
    used = {}
    roles = []
    for role, interface in (role_interfaces or {}).items():
        if not ROLE_NAME_RE.fullmatch(str(role)):
            errors.append(f"bad role name {role!r}")
        if not IFNAME_RE.fullmatch(str(interface or "")):
            errors.append(f"role {role} has no valid interface name")
            entry = {}
        else:
            entry = by_name.get(interface) or {}
            if not entry:
                errors.append(f"role {role} interface {interface} is not present")
            if interface in used:
                errors.append(f"roles {used[interface]} and {role} share interface {interface}")
            else:
                used[interface] = role
        roles.append({"name": role, "interface": interface, "present": bool(entry),
                      "networks": {family: [str(network) for network in _networks_of(entry, family)]
                                   for family in ("ipv4", "ipv6")}})

    resolved = {entry["name"]: entry for entry in found}
    networks = {}
    for role, interface in (role_interfaces or {}).items():
        networks[role] = {family: _networks_of(resolved.get(interface) or {}, family)
                          for family in ("ipv4", "ipv6")}
    names = list(role_interfaces or {})
    for index, left in enumerate(names):
        for right in names[index + 1:]:
            for family in ("ipv4", "ipv6"):
                overlap = _overlapping_pair(networks[left][family], networks[right][family])
                if overlap:
                    errors.append(f"{family} networks for {left} and {right} overlap: "
                                  f"{overlap[0]} / {overlap[1]}")
    return roles, errors


def _isolation_counter(keys):
    counts = {}
    for key in keys:
        counts[key] = counts.get(key, 0) + 1
    return counts


def _family_isolation_report(family, output, desired_keys):
    entries = forward_entries(output)
    owned = parse_isolation_entries(entries)
    malformed = [item for item in owned if not item["well_formed"]]
    owned_keys = [item["key"] for item in owned if item["key"]]
    expected = list(desired_keys)
    prefix = entries[:len(expected)]
    prefix_keys = []
    for tokens in prefix:
        rule = isolation_rule(tokens)
        prefix_keys.append(rule["key"] if rule else None)
    normalized = (not malformed and len(owned) == len(expected)
                  and prefix_keys == expected and all(item["position"] < len(expected) for item in owned))
    owned_counts = _isolation_counter(owned_keys)
    desired_counts = _isolation_counter(expected)
    add = [key for key in expected if owned_counts.get(key, 0) < desired_counts.get(key, 0)]
    remove = []
    for key, count in owned_counts.items():
        extra = count - desired_counts.get(key, 0)
        remove.extend([key] * max(0, extra))
    move = [] if normalized else [key for key in expected if key in owned_counts]
    return entries, {
        "command": ISOLATION_COMMANDS[family],
        "desired": [" ".join(isolation_spec(key)) for key in expected],
        "current_owned": [" ".join(item["spec"]) for item in owned],
        "add": [" ".join(isolation_spec(key)) for key in add],
        "remove": [" ".join(isolation_spec(key)) for key in remove],
        "move": [" ".join(isolation_spec(key)) for key in move],
        "malformed_owned": [" ".join(item["spec"]) for item in malformed],
        "normalized": normalized,
    }


def _inspect_isolation_policy(role_interfaces, found, run):
    roles, errors = validate_isolation_roles(role_interfaces, found)
    desired_keys = desired_isolation_keys(role_interfaces)
    families, entries_by_family = {}, {}
    for family in ("ipv4", "ipv6"):
        try:
            output = run(family, "-S", "FORWARD")
        except NetworkError as error:
            errors.append(f"{family} FORWARD rules are unreadable: {error}")
            families[family] = {"command": ISOLATION_COMMANDS[family], "read_error": str(error),
                                "normalized": False}
            entries_by_family[family] = []
            continue
        entries, report = _family_isolation_report(family, output, desired_keys)
        families[family] = report
        entries_by_family[family] = entries
        if report["malformed_owned"]:
            errors.append(f"{family} has {ISOLATION_RULE_COMMENT} rules with unsupported extra matches")
    return {"schema": ISOLATION_SCHEMA, "comment": ISOLATION_RULE_COMMENT,
            "roles": roles, "errors": errors, "apply_safe": not errors,
            "families": families,
            "note": "lab policy preview; overlay and unrelated rules are not part of the policy"}, entries_by_family, desired_keys


def preview_isolation_policy(role_interfaces, found, run=netfilter):
    """Render the desired role-scoped policy and its diff without dispatching a mutation."""
    report, _, _ = _inspect_isolation_policy(role_interfaces, found, run)
    return report


def _isolation_snapshot(entries_by_family):
    families = {}
    for family, entries in entries_by_family.items():
        previous = []
        for ordinal, item in enumerate(parse_isolation_entries(entries)):
            previous.append({"ordinal": ordinal, "unrelated_before": item["unrelated_before"],
                             "key": list(item["key"]) if item["key"] else None,
                             "spec": list(item["spec"])})
        families[family] = {"previous": previous, "unrelated": unrelated_entries(entries)}
    return {"schema": ISOLATION_SCHEMA, "families": families}


def _valid_state_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def validate_isolation_state(state, path):
    """Fully validate both families and every recorded entry before netfilter is touched.

    Rollback deletes the current owned rules before interpreting the previous entries, so any
    defect in the snapshot must be caught here — a state missing a family, a malformed ordinal,
    an inconsistent key/spec pair, a malformed unrelated-rule sequence or a non-string spec token
    must never survive past the first mutation. Legacy schema versions fail closed here rather
    than being interpreted as if their positional information had the v2 meaning.
    """
    label = f"isolation state {path}"
    if not isinstance(state, dict) or state.get("schema") != ISOLATION_SCHEMA \
            or not isinstance(state.get("families"), dict):
        raise NetworkError(f"{label} is not a {ISOLATION_SCHEMA} snapshot")
    families = state["families"]
    for family in ("ipv4", "ipv6"):
        table = families.get(family)
        if not isinstance(table, dict) or not isinstance(table.get("previous"), list) \
                or not isinstance(table.get("unrelated"), list):
            raise NetworkError(f"{label} has no valid {family} previous/unrelated-rule table")
        unrelated = table["unrelated"]
        for index, spec in enumerate(unrelated):
            where = f"{label} {family} unrelated entry {index}"
            if not isinstance(spec, list) or not spec \
                    or any(not isinstance(token, str) or not token for token in spec):
                raise NetworkError(f"{where} has no valid spec")
            if isolation_rule(spec) is not None:
                raise NetworkError(f"{where} is not an unrelated rule")
        ordinals = []
        for index, item in enumerate(table["previous"]):
            where = f"{label} {family} entry {index}"
            if not isinstance(item, dict):
                raise NetworkError(f"{where} is not an object")
            if not _valid_state_int(item.get("ordinal")):
                raise NetworkError(f"{where} has no valid ordinal")
            if not _valid_state_int(item.get("unrelated_before")):
                raise NetworkError(f"{where} has no valid unrelated_before")
            if item["unrelated_before"] > len(unrelated):
                raise NetworkError(f"{where} unrelated_before exceeds the recorded unrelated rules")
            spec = item.get("spec")
            if not isinstance(spec, list) or not spec \
                    or any(not isinstance(token, str) or not token for token in spec):
                raise NetworkError(f"{where} has no valid spec")
            parsed = isolation_rule(spec)
            if parsed is None or not parsed["well_formed"]:
                raise NetworkError(f"{where} spec is not a well-formed owned isolation rule")
            if item.get("key") != list(parsed["key"]):
                raise NetworkError(f"{where} key does not exactly match its spec")
            ordinals.append(item["ordinal"])
        if sorted(ordinals) != list(range(len(ordinals))):
            raise NetworkError(f"{label} {family} ordinals are not a contiguous ordering from zero")
        ordered = sorted(table["previous"], key=lambda item: item["ordinal"])
        if any(left["unrelated_before"] > right["unrelated_before"]
               for left, right in zip(ordered, ordered[1:])):
            raise NetworkError(f"{label} {family} unrelated_before counts are not in chain order")
    return state


def load_isolation_state(path):
    try:
        state = json.loads(Path(path).read_text())
    except (OSError, ValueError) as error:
        raise NetworkError(f"isolation state {path}: {error}") from error
    return validate_isolation_state(state, path)


def _write_isolation_state(path, state, label):
    """Write one snapshot with file and directory synchronization before it is relied upon."""
    path = Path(path)
    temporary = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with temporary.open("w", encoding="utf-8") as output:
            output.write(json.dumps(state, indent=1, sort_keys=True) + "\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    except OSError as error:
        raise NetworkError(f"{label}: {error}") from error
    # The directory entry is crash state too. This is best-effort because some platforms and
    # filesystems do not permit opening or fsyncing a directory; the replace itself has already
    # succeeded by this point and must not be retroactively treated as a write failure.
    try:
        directory_fd = os.open(str(path.parent), os.O_RDONLY)
    except (AttributeError, OSError):
        return
    try:
        try:
            os.fsync(directory_fd)
        except OSError:
            pass
    finally:
        os.close(directory_fd)


def prepare_isolation_state(path, entries_by_family):
    """Write the pre-apply snapshot before the first mutation; never overwrite an older one."""
    path = Path(path)
    try:
        return load_isolation_state(path), False
    except NetworkError:
        if path.exists():
            raise
    state = validate_isolation_state(_isolation_snapshot(entries_by_family), path)
    _write_isolation_state(path, state, f"isolation state {path}")
    return state, True


def _delete_owned_rules(family, entries, run):
    """Delete owned rules by their exact specifications, never by a stale numbered position."""
    owned = parse_isolation_entries(entries)
    for item in sorted(owned, key=lambda rule: rule["position"], reverse=True):
        run(family, "-D", "FORWARD", *item["spec"])


def _replace_owned_rules(family, entries, keys, run):
    """Put replacements in first, then retire the old owned copies by their shifted positions."""
    for key in reversed(keys):
        run(family, "-I", "FORWARD", "1", *isolation_spec(tuple(key)))
    shift = len(keys)
    owned = parse_isolation_entries(entries)
    for item in sorted(owned, key=lambda rule: rule["position"], reverse=True):
        run(family, "-D", "FORWARD", str(item["position"] + shift + 1))


def apply_isolation_policy(role_interfaces, found, state_path, run=netfilter):
    """Idempotently install the rendered lab policy after recording its previous state.

    The previous-state snapshot is written before the first firewall mutation, so a partial
    install can be undone even when the apply command itself fails halfway through.
    """
    report, entries_by_family, desired_keys = _inspect_isolation_policy(role_interfaces, found, run)
    if report["errors"]:
        raise NetworkError("unsafe isolation policy: " + "; ".join(report["errors"]))
    _, state_created = prepare_isolation_state(state_path, entries_by_family)
    changed = {}
    for family in ("ipv4", "ipv6"):
        if report["families"][family]["normalized"]:
            changed[family] = False
            continue
        _replace_owned_rules(family, entries_by_family[family], desired_keys, run)
        changed[family] = True
    verification, _, _ = _inspect_isolation_policy(role_interfaces, found, run)
    unnormalized = [family for family in ("ipv4", "ipv6")
                    if changed.get(family) and not verification["families"][family]["normalized"]]
    if unnormalized:
        raise NetworkError("isolation policy did not normalize in " + ", ".join(unnormalized)
                           + "; use isolation-policy rollback with the recorded state")
    return {"action": "apply", "schema": ISOLATION_SCHEMA, "changed": changed,
            "state": str(state_path), "state_created": state_created,
            "normalized": {family: verification["families"][family]["normalized"]
                           for family in ("ipv4", "ipv6")},
            "errors": verification["errors"]}


def rollback_isolation_policy(state_path, run=netfilter, journal_path=None):
    """Restore the owned rules recorded before apply while leaving every unrelated rule alone.

    The snapshot is validated in full — both families, every entry's shape, types, key/spec
    consistency, integer ordering and unrelated-rule sequence — and both current chains are read
    before the first mutation, so a malformed or incomplete state and an unreadable family are
    refused with zero netfilter changes. The current unrelated subsequence must then exactly
    equal the snapshot's ordered unrelated sequence. If it was reordered, replaced, extended or
    truncated, rollback refuses before journaling or mutating because the recorded positions no
    longer denote the same chain. A malformed current owned rule is likewise refused because a
    v2 snapshot cannot represent it as a well-formed previous rule. The pre-rollback chains are
    journaled next to the state file before mutating, so a rollback that fails halfway can itself
    be undone with `--state <journal>`.

    Current owned rules are deleted by exact rule specification rather than numbered chain
    position, so position shifts among owned rules cannot cause an unrelated rule at a stale
    number to be deleted. Rollback is nevertheless not atomic: within each family the current
    owned rules are deleted before the recorded ones are inserted, a failure in between leaves
    the family partially restored, and a concurrent external writer can still interleave after
    the premutation equality check. The journal is the recovery boundary; there is no
    transactional netfilter primitive or cross-writer locking here.
    """
    state = load_isolation_state(state_path)
    entries_by_family, before_by_family = {}, {}
    for family in ("ipv4", "ipv6"):
        try:
            output = run(family, "-S", "FORWARD")
        except NetworkError as error:
            raise NetworkError(f"{family} FORWARD rules are unreadable during rollback: {error}") from error
        entries_by_family[family] = forward_entries(output)
        before_by_family[family] = [" ".join(item["spec"])
                                    for item in parse_isolation_entries(entries_by_family[family])]
    for family in ("ipv4", "ipv6"):
        expected = state["families"][family]["unrelated"]
        current = unrelated_entries(entries_by_family[family])
        if current != expected:
            raise NetworkError(f"{family} FORWARD unrelated rules changed since isolation state {state_path}; "
                               "refusing rollback because recorded positions are no longer exact")
    journal = Path(journal_path) if journal_path else Path(str(state_path) + ".before-rollback")
    # The recovery journal is itself a rollback input. Validate the generated snapshot before
    # writing it so an unrepresentable current chain (for example a malformed owned rule) fails
    # closed here rather than leaving a journal that a later recovery would refuse.
    journal_state = validate_isolation_state(_isolation_snapshot(entries_by_family), journal)
    _write_isolation_state(journal, journal_state, f"isolation rollback journal {journal}")
    changed = {}
    for family in ("ipv4", "ipv6"):
        _delete_owned_rules(family, entries_by_family[family], run)
        previous = sorted(state["families"][family]["previous"], key=lambda item: item["ordinal"])
        for item in previous:
            position = item["unrelated_before"] + item["ordinal"] + 1
            run(family, "-I", "FORWARD", str(position), *item["spec"])
        after_output = run(family, "-S", "FORWARD")
        after = [" ".join(item["spec"]) for item in parse_isolation_entries(forward_entries(after_output))]
        changed[family] = before_by_family[family] != after
    return {"action": "rollback", "schema": ISOLATION_SCHEMA, "state": str(state_path),
            "journal": str(journal), "changed": changed}


def load_isolation_roles(path):
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError) as error:
        raise NetworkError(f"isolation roles {path}: {error}") from error
    if not isinstance(data, dict) or data.get("lab") is not True:
        raise NetworkError('refusing network mutation outside a disposable lab: the roles file must contain "lab": true')
    roles = data.get("roles")
    if not isinstance(roles, dict):
        raise NetworkError("isolation roles file needs a roles object")
    result = {}
    for role, value in roles.items():
        interface = value.get("interface") if isinstance(value, dict) else value
        result[str(role)] = str(interface or "")
    return result


# --- a LAN inside Tailscale's range ---------------------------------------------------
#
# Tailscale's netfilter rules drop every packet from 100.64.0.0/10 that does not arrive on
# tailscale0: a jump to ts-input at the top of INPUT, then `-s 100.64.0.0/10 ! -i tailscale0 -j DROP`
# there. A router that hands the LAN addresses from that range cuts the hub off from its own LAN:
# the web UI, SSH, netboot. lan-guard accepts exactly the LAN subnet on its own interface (and the
# hub's own LAN addresses on lo) ahead of that jump, so tailnet addresses from the LAN stay dropped.

CGNAT = ipaddress.IPv4Network("100.64.0.0/10")
LAN_RULE_COMMENT = "kvm-hub-lan"
LAN_GUARD_SECONDS = 10


def cgnat_lans(config, found):
    """[(interface, network)] to accept: each of the hub's networks inside 100.64.0.0/10 on the
    interface that has it, and each of the hub's own addresses there on lo."""
    named = {config.get(key) for key in ("UPLINK_IF", "MGMT_IF")} - {"", "auto", None}
    wanted, own = [], []
    for entry in found:
        name = entry["name"]
        # Physical ports, VLANs (end0.10) and bridges; not tailscale0, Docker or other tunnels.
        if (name.startswith(VIRTUAL_PREFIXES) and name not in named) or not IFNAME_RE.fullmatch(name):
            continue
        for address in entry["ipv4"]:
            iface = ipaddress.IPv4Interface(address)
            if not iface.network.overlaps(CGNAT):
                continue
            if (name, str(iface.network)) not in wanted:
                wanted.append((name, str(iface.network)))
            if ("lo", f"{iface.ip}/32") not in own:
                own.append(("lo", f"{iface.ip}/32"))
    return wanted + own


def iptables(*args):
    return netfilter("ipv4", *args)


def _option(tokens, name):
    return tokens[tokens.index(name) + 1] if name in tokens[:-1] else None


def lan_rule_key(tokens):
    """(interface, network) of one of lan-guard's INPUT rules, or None for any other rule."""
    if _option(tokens, "--comment") != LAN_RULE_COMMENT:
        return None
    try:
        return (_option(tokens, "-i"), str(ipaddress.ip_network(_option(tokens, "-s") or "", strict=False)))
    except ValueError:
        return (_option(tokens, "-i"), _option(tokens, "-s"))


def lan_rule_spec(key):
    return ["-i", key[0], "-s", key[1], "-m", "comment", "--comment", LAN_RULE_COMMENT, "-j", "ACCEPT"]


def guard_lan(desired, run=iptables):
    """Make INPUT accept each (interface, network) in `desired` ahead of Tailscale's jump to ts-input,
    and drop lan-guard's other rules. Nothing is accepted while there is no such jump. Returns what
    changed."""
    rules = [tokens[2:] for tokens in map(shlex.split, run("-S", "INPUT").splitlines())
             if tokens[:2] == ["-A", "INPUT"]]
    jumps = [i for i, tokens in enumerate(rules) if _option(tokens, "-j") == "ts-input"]
    want = desired if jumps else []
    ours = {}
    for i, tokens in enumerate(rules):
        key = lan_rule_key(tokens)
        if key:
            ours.setdefault(key, []).append((i, tokens))
    changes = []
    # New rules go in before stale ones come out, so a DHCP change never leaves a gap.
    for key in reversed(want):
        found = ours.get(key, [])
        if len(found) == 1 and found[0][0] < jumps[0]:
            continue
        # Missing, duplicated or behind the jump (tailscaled restarted and put its jump on top).
        for _, tokens in found:
            run("-D", "INPUT", *tokens)
        run("-I", "INPUT", "1", *lan_rule_spec(key))
        changes.append(f"accepting {key[1]} on {key[0]} ahead of Tailscale's 100.64.0.0/10 drop")
    for key, found in ours.items():
        if key in want:
            continue
        for _, tokens in found:
            run("-D", "INPUT", *tokens)
        changes.append(f"removed the rule for {key[1]} on {key[0]}")
    return changes


def lan_guard(config, once=False, remove=False, interval=LAN_GUARD_SECONDS, runner=default_runner, run=iptables):
    """Check every `interval` seconds, so a new DHCP subnet or a restarted tailscaled is caught."""
    if not shutil.which("iptables"):
        print("iptables is not installed; nothing to guard")
        return 0
    if remove:
        for change in guard_lan([], run):
            print(change)
        return 0
    last, last_error = None, None
    while True:
        found = interfaces(runner)
        desired = cgnat_lans(config, found) if found else last
        # While no LAN is in the range and lan-guard left no rule, iptables is not even read.
        if desired is not None and (desired or last != []):
            try:
                for change in guard_lan(desired, run):
                    print(change, flush=True)
                last_error = None
            except NetworkError as error:
                if str(error) != last_error:
                    print(f"warning: {error}", file=sys.stderr, flush=True)
                last_error = str(error)
                desired = None   # try again next time
        last = desired
        if once:
            return 0 if last_error is None else 1
        time.sleep(interval)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--config", help=f"default {CONFIG_PATH}")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status")
    sites_parser = sub.add_parser("sites")
    sites_parser.add_argument("--host", default="kvm.lab")
    sites_parser.add_argument("--separator", default=", ")
    sub.add_parser("apply")
    isolation_parser = sub.add_parser("isolation-policy")
    isolation_parser.add_argument("action", choices=("preview", "apply", "rollback"))
    isolation_parser.add_argument("--roles", help="JSON role table for preview/apply")
    isolation_parser.add_argument("--state", help="previous-policy snapshot for apply/rollback")
    isolation_parser.add_argument("--lab", action="store_true",
                                  help="required acknowledgement that this is a disposable lab")
    guard_parser = sub.add_parser("lan-guard")
    guard_parser.add_argument("--once", action="store_true", help="check once and exit")
    guard_parser.add_argument("--remove", action="store_true", help="remove lan-guard's rules and exit")
    guard_parser.add_argument("--interval", type=float, default=LAN_GUARD_SECONDS)
    options = parser.parse_args(argv)
    config = load(options.config)
    try:
        if options.command == "status":
            print(json.dumps(status(config), indent=1))
        elif options.command == "sites":
            print(options.separator.join(sites(options.host, config, status(config))))
        elif options.command == "isolation-policy":
            if not options.lab:
                raise NetworkError("isolation-policy requires --lab; it is not a production network command")
            if options.action == "rollback":
                if not options.state:
                    raise NetworkError("isolation-policy rollback requires --state")
                print(json.dumps(rollback_isolation_policy(options.state), indent=1, sort_keys=True))
                return 0
            if not options.roles:
                raise NetworkError("isolation-policy preview/apply requires --roles")
            roles = load_isolation_roles(options.roles)
            found = interfaces()
            if options.action == "preview":
                report = preview_isolation_policy(roles, found)
                print(json.dumps(report, indent=1, sort_keys=True))
                return 0 if report["apply_safe"] else 2
            if not options.state:
                raise NetworkError("isolation-policy apply requires --state")
            print(json.dumps(apply_isolation_policy(roles, found, options.state), indent=1, sort_keys=True))
            return 0
        elif options.command == "lan-guard":
            return lan_guard(config, once=options.once, remove=options.remove, interval=options.interval)
        else:
            return apply(config)
    except NetworkError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
