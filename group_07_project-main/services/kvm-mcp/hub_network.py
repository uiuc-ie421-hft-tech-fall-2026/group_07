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

    hub_network.py status          JSON: mode, interfaces, addresses, leases, warnings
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
    """Every interface with its kind, state, MAC and IPv4 addresses (from `ip -j addr`)."""
    try:
        raw = json.loads(runner(["ip", "-j", "addr", "show"]) or "[]")
    except ValueError:
        raw = []
    found = []
    for item in raw:
        name = item.get("ifname", "")
        if not name or name == "lo":
            continue
        addresses = [f"{info['local']}/{info['prefixlen']}" for info in item.get("addr_info", [])
                     if info.get("family") == "inet" and "local" in info]
        found.append({"name": name, "kind": interface_kind(name, sysfs), "mac": item.get("address"),
                      "state": (item.get("operstate") or "UNKNOWN").lower(),
                      "carrier": "LOWER_UP" in item.get("flags", []), "ipv4": addresses})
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


def ip_forwarding():
    try:
        return Path("/proc/sys/net/ipv4/ip_forward").read_text().strip() == "1"
    except OSError:
        return None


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

def status(config, runner=default_runner, sysfs=SYSFS_NET, bmc_hosts=()):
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
        if ip_forwarding():
            report["warnings"].append("IPv4 forwarding is on (Docker or a router package?); the BMC network "
                                      "may be reachable from the uplink")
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
    names += [ip for ip in me.get("TailscaleIPs", []) if ":" not in ip]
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
    try:
        result = subprocess.run(["iptables", "-w", *args], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise NetworkError(f"iptables {' '.join(args)}: {error}") from error
    if result.returncode != 0:
        raise NetworkError(f"iptables {' '.join(args)}: {result.stderr.strip() or 'exit ' + str(result.returncode)}")
    return result.stdout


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
