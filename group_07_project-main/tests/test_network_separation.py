"""NET02: prove hub network-role separation inside disposable Linux network namespaces.

The fixture creates one namespace for the hub and one for each attached role: independent
uplink, BMC management, boot target and capture node. Both ends of every veth pair are
inside those namespaces; nothing is enslaved to, routed by, or firewalled on the host.

The module is also its own tiny DHCP probe when invoked as::

    python3 test_network_separation.py --dhcp-probe IFACE TIMEOUT

so the test does not need dhclient/udhcpc or an IP address on the client interface.
"""

import concurrent.futures
import contextlib
import ipaddress
import json
import os
from pathlib import Path
import random
import select
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[1]
THIS_FILE = Path(__file__).resolve()
HUB_NETWORK = ROOT / "services" / "kvm-mcp" / "hub_network.py"
NETBOOT_SETUP = ROOT / "scripts" / "netboot_setup.sh"

# ULA IPv6 and RFC1918 IPv4 inside namespaces cannot collide with the host. The uplink is
# deliberately inside 100.64.0.0/10 so the real LAN guard gets a meaningful input test.
ROLE_NETWORKS = {
    "uplink": {
        "ipv4": {"network": "100.69.0.0/24", "hub": "100.69.0.1", "client": "100.69.0.2"},
        "ipv6": {"network": "fd97:1::/64", "hub": "fd97:1::1", "client": "fd97:1::2"},
    },
    "management": {
        "ipv4": {"network": "10.97.2.0/24", "hub": "10.97.2.1", "client": "10.97.2.2"},
        "ipv6": {"network": "fd97:2::/64", "hub": "fd97:2::1", "client": "fd97:2::2"},
    },
    "boot": {
        "ipv4": {"network": "10.97.3.0/24", "hub": "10.97.3.1", "client": "10.97.3.2"},
        "ipv6": {"network": "fd97:3::/64", "hub": "fd97:3::1", "client": "fd97:3::2"},
    },
    "capture": {
        "ipv4": {"network": "10.97.4.0/24", "hub": "10.97.4.1", "client": "10.97.4.2"},
        "ipv6": {"network": "fd97:4::/64", "hub": "fd97:4::1", "client": "fd97:4::2"},
    },
}
ROLE_ORDER = tuple(ROLE_NETWORKS)
CROSS_ZONE_PAIRS = (
    ("uplink", "management"),
    ("uplink", "boot"),
    ("uplink", "capture"),
    ("management", "boot"),
    ("management", "capture"),
    ("boot", "capture"),
)
# The role table NET03 renders from: every distinct role pair is denied in each family.
# Hub-terminated/hub-initiated traffic is tested separately because it is not forwarding.
CROSS_ZONE_MATRIX = tuple(
    {"source": source, "destination": destination, "family": family, "expected": "denied"}
    for family in ("ipv4", "ipv6") for source, destination in CROSS_ZONE_PAIRS
)
DHCP_POOLS = {
    "management": ("10.97.2.50", "10.97.2.100"),
    "boot": ("10.97.3.50", "10.97.3.100"),
}
FAMILY_FLAG = {"ipv4": "-4", "ipv6": "-6"}
FORWARDING_SYSCTLS = {
    "ipv4": "/proc/sys/net/ipv4/ip_forward",
    "ipv6": "/proc/sys/net/ipv6/conf/all/forwarding",
}


class FixtureError(Exception):
    pass


class ForcedFixtureFailure(FixtureError):
    pass


def run_command(argv, check=True, timeout=30, env=None):
    argv = [str(part) for part in argv]
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=env)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise FixtureError(f"{' '.join(argv)}: {error}") from error
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout or "exit " + str(result.returncode)).strip()
        raise FixtureError(f"{' '.join(argv)}: {detail}")
    return result


def netns_names():
    if not shutil.which("ip"):
        return set()
    result = run_command(["ip", "netns", "list"], check=False)
    return {line.split()[0] for line in result.stdout.splitlines() if line.strip()}


def delete_namespace(name):
    subprocess.run(["ip", "netns", "del", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def unique_tag():
    return f"{os.getpid() & 0xffff:04x}{uuid.uuid4().hex[:6]}"


def netns_available():
    if os.name != "posix" or getattr(os, "geteuid", lambda: 1)() != 0:
        return False
    if not shutil.which("ip") or not shutil.which("ping"):
        return False
    name = f"n2probe{unique_tag()}"
    ok = subprocess.run(["ip", "netns", "add", name], capture_output=True).returncode == 0
    subprocess.run(["ip", "netns", "del", name], capture_output=True)
    return ok


def ipv6_netns_available():
    if not NETNS_AVAILABLE:
        return False
    name = f"n2v6{unique_tag()}"
    if subprocess.run(["ip", "netns", "add", name], capture_output=True).returncode != 0:
        return False
    try:
        run_command(["ip", "-n", name, "link", "set", "lo", "up"], check=False)
        address = run_command(["ip", "-n", name, "-6", "addr", "add", "fd97::1/128", "dev", "lo", "nodad"],
                              check=False)
        # The forwarding write is inside the probe namespace, which is deleted immediately.
        forwarding = subprocess.run(["ip", "netns", "exec", name, sys.executable, str(THIS_FILE),
                                     "--set-forwarding", "ipv6", "0"], capture_output=True)
        return address.returncode == 0 and forwarding.returncode == 0
    finally:
        subprocess.run(["ip", "netns", "del", name], capture_output=True)


# Helper invocations run inside a fixture namespace. Do not let their module import create
# another generation of probe namespaces before reaching the helper entry point.
HELPER_MODE = sys.argv[1:2] in (["--dhcp-probe"], ["--set-forwarding"])
if HELPER_MODE:
    NETNS_AVAILABLE = IPV6_NETNS_AVAILABLE = False
else:
    NETNS_AVAILABLE = netns_available()
    IPV6_NETNS_AVAILABLE = ipv6_netns_available()
DNSMASQ_AVAILABLE = shutil.which("dnsmasq") is not None
IPTABLES_AVAILABLE = shutil.which("iptables") is not None
IP6TABLES_AVAILABLE = shutil.which("ip6tables") is not None


def stop_process(process):
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=3)


class NamespaceTopology:
    """A hub namespace connected point-to-point to one client namespace per network role."""

    def __init__(self, ipv6=True, fail_after=None):
        self.tag = unique_tag()
        self.namespaces = {"hub": f"n2h{self.tag}"}
        self.namespaces.update({role: f"n2{letter}{self.tag}"
                                for role, letter in (("uplink", "u"), ("management", "m"),
                                                     ("boot", "b"), ("capture", "c"))})
        self.hub = self.namespaces["hub"]
        self.hub_interfaces = {role: f"h{role[0]}{self.tag}" for role in ROLE_ORDER}
        self.client_interfaces = {role: f"{role[0]}p{self.tag}" for role in ROLE_ORDER}
        self.ipv6 = ipv6
        self.created = []
        self.cleaner = contextlib.ExitStack()
        self.closed = False
        try:
            self._create(fail_after)
        except Exception:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()
        return False

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.cleaner.close()

    def _create(self, fail_after):
        for name in (self.hub, self.namespaces["uplink"], self.namespaces["management"],
                     self.namespaces["boot"], self.namespaces["capture"]):
            run_command(["ip", "netns", "add", name])
            self.created.append(name)
            # Registered immediately: a failure on the very next statement still tears down.
            self.cleaner.callback(delete_namespace, name)
            if fail_after == len(self.created):
                raise ForcedFixtureFailure(f"forced after creating {name}")
            run_command(["ip", "-n", name, "link", "set", "lo", "up"])
        for role in ROLE_ORDER:
            self._link_role(role)
        uplink = ROLE_NETWORKS["uplink"]["ipv4"]
        run_command(["ip", "-n", self.hub, "-4", "route", "add", "default", "via", uplink["client"],
                     "dev", self.hub_interfaces["uplink"], "metric", "100"])
        self.wait_ipv6_ready()

    def wait_ipv6_ready(self, timeout=8):
        """Wait for veth carrier/address finalization before the first IPv6 probe."""
        if not self.ipv6:
            return
        deadline = time.monotonic() + timeout
        while True:
            failures = {}
            for role in ROLE_ORDER:
                target = ROLE_NETWORKS[role]["ipv6"]["client"]
                result = self.ping(self.hub, target, "ipv6")
                if result.returncode != 0:
                    failures[role] = (result.stdout + result.stderr).strip().splitlines()[-1:]
            if not failures:
                return
            if time.monotonic() >= deadline:
                detail = "; ".join(f"{role}: {' '.join(lines)}" for role, lines in failures.items())
                raise FixtureError("IPv6 fixture links did not become ready: " + detail)
            time.sleep(0.1)

    def _link_role(self, role):
        client = self.client_ns(role)
        hub_if = self.hub_interfaces[role]
        client_if = self.client_interfaces[role]
        run_command(["ip", "link", "add", hub_if, "netns", self.hub, "type", "veth", "peer",
                     "name", client_if, "netns", client])
        for family in ("ipv4", "ipv6"):
            if family == "ipv6" and not self.ipv6:
                continue
            addresses = ROLE_NETWORKS[role][family]
            prefix = ipaddress.ip_network(addresses["network"]).prefixlen
            flag = FAMILY_FLAG[family]
            run_command(["ip", "-n", self.hub, flag, "addr", "add", f"{addresses['hub']}/{prefix}",
                         "dev", hub_if] + (["nodad"] if family == "ipv6" else []))
            run_command(["ip", "-n", client, flag, "addr", "add", f"{addresses['client']}/{prefix}",
                         "dev", client_if] + (["nodad"] if family == "ipv6" else []))
        run_command(["ip", "-n", self.hub, "link", "set", hub_if, "up"])
        run_command(["ip", "-n", client, "link", "set", client_if, "up"])

    def client_ns(self, role):
        return self.namespaces[role]

    def run_ns(self, namespace, *argv, check=True, timeout=30, env=None):
        return run_command(["ip", "netns", "exec", namespace, *argv], check=check, timeout=timeout, env=env)

    def run_role(self, role, *argv, check=True, timeout=30, env=None):
        return self.run_ns(self.client_ns(role), *argv, check=check, timeout=timeout, env=env)

    def start_in_namespace(self, namespace, argv, env, output_path):
        with open(output_path, "ab") as output:
            process = subprocess.Popen(["ip", "netns", "exec", namespace, *[str(part) for part in argv]],
                                       stdout=output, stderr=subprocess.STDOUT, env=env)
        self.cleaner.callback(stop_process, process)
        return process

    def set_forwarding(self, family, enabled):
        value = "1" if enabled else "0"
        self.run_ns(self.hub, sys.executable, THIS_FILE, "--set-forwarding", family, value)

    def ping(self, source_namespace, target, family, count=1, source=None):
        argv = ["ping", FAMILY_FLAG[family], "-n", "-c", str(count), "-W", "1"]
        if source:
            argv += ["-I", source]
        argv.append(target)
        return self.run_ns(source_namespace, *argv, check=False, timeout=max(5, count + 3))

    def ping_role_pair(self, source_role, target_role, family, count=1):
        return self.ping(self.client_ns(source_role), ROLE_NETWORKS[target_role][family]["client"], family,
                         count=count)

    def ping_pairs(self, pairs, family, count=1):
        """Ping every pair concurrently; denied probes otherwise cost one second per pair."""
        results = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(pairs))) as pool:
            futures = {pool.submit(self.ping_role_pair, source, target, family, count): (source, target)
                       for source, target in pairs}
            for future in concurrent.futures.as_completed(futures):
                results[futures[future]] = future.result()
        return results

    def install_cross_routes(self, family):
        for source, target in CROSS_ZONE_PAIRS:
            for origin, destination in ((source, target), (target, source)):
                namespace = self.client_ns(origin)
                route = ROLE_NETWORKS[destination][family]["network"]
                gateway = ROLE_NETWORKS[origin][family]["hub"]
                interface = self.client_interfaces[origin]
                run_command(["ip", "-n", namespace, FAMILY_FLAG[family], "route", "replace", route,
                             "via", gateway, "dev", interface])

    def install_role_denies(self, family):
        command = "iptables" if family == "ipv4" else "ip6tables"
        for source in ROLE_ORDER:
            for target in ROLE_ORDER:
                if source == target:
                    continue
                self.run_ns(self.hub, command, "-w", "-A", "FORWARD",
                            "-i", self.hub_interfaces[source], "-o", self.hub_interfaces[target], "-j", "DROP")

    def write_isolation_roles(self, path):
        """The lab-only role table consumed by hub_network.py isolation-policy."""
        path = Path(path)
        path.write_text(json.dumps({
            "lab": True,
            "roles": {role: {"interface": self.hub_interfaces[role]} for role in ROLE_ORDER},
        }, indent=1) + "\n")
        return path

    def isolation_policy(self, action, roles_path=None, state_path=None, check=True):
        argv = [sys.executable, HUB_NETWORK, "isolation-policy", action, "--lab"]
        if roles_path is not None:
            argv += ["--roles", roles_path]
        if state_path is not None:
            argv += ["--state", state_path]
        return self.run_ns(self.hub, *argv, check=check)

    def dhcp_probe(self, role, timeout=0.8):
        result = self.run_role(role, sys.executable, THIS_FILE, "--dhcp-probe", self.client_interfaces[role],
                               str(timeout), check=False, timeout=timeout + 8)
        if result.returncode != 0:
            raise FixtureError(f"DHCP probe on {role} failed: {result.stderr or result.stdout}")
        try:
            return json.loads(result.stdout.strip().splitlines()[-1])
        except (IndexError, ValueError) as error:
            raise FixtureError(f"DHCP probe on {role} did not return JSON: {result.stdout}") from error

    def start_dhcp_servers(self, root):
        """Run the production management and boot dnsmasq launchers inside the hub namespace."""
        root = Path(root)
        root.chmod(0o755)  # dnsmasq drops privileges after opening its configured fixture files
        real_dnsmasq = shutil.which("dnsmasq")
        if not real_dnsmasq:
            raise FixtureError("dnsmasq is not on PATH")
        hub_net_run = root / "hub-net-run"
        netboot_run = root / "netboot-run"
        boot_leases = root / "boot.leases"
        boot_pid = root / "boot-dnsmasq.pid"

        fakebin = root / "bin"
        fakebin.mkdir()
        nmcli = fakebin / "nmcli"
        nmcli.write_text("#!/bin/sh\nexit 0\n")
        nmcli.chmod(0o755)
        # netboot_setup has no lease-file setting. Redirect only its server's leases into the
        # temporary fixture root; the management server already has its own configured file.
        dnsmasq_wrapper = fakebin / "dnsmasq"
        dnsmasq_wrapper.write_text(
            "#!/usr/bin/env python3\n"
            "import os, sys\n"
            f"real = {str(real_dnsmasq)!r}\n"
            f"lease = {str(boot_leases)!r}\n"
            f"pid = {str(boot_pid)!r}\n"
            f"boot_conf = {str(netboot_run / 'dnsmasq.conf')!r}\n"
            "args = sys.argv[1:]\n"
            "if any(arg == boot_conf or arg == '--conf-file=' + boot_conf for arg in args):\n"
            "    args = ['--dhcp-leasefile=' + lease, '--pid-file=' + pid] + args\n"
            "os.execv(real, [real, *args])\n")
        dnsmasq_wrapper.chmod(0o755)
        base_env = dict(os.environ)
        base_env["PATH"] = str(fakebin) + os.pathsep + base_env.get("PATH", "")

        mgmt_leases = root / "mgmt.leases"
        mgmt_conf = root / "hub-network.conf"
        mgmt_conf.write_text(
            "MODE=dual\n"
            f"UPLINK_IF={self.hub_interfaces['uplink']}\n"
            f"MGMT_IF={self.hub_interfaces['management']}\n"
            "MGMT_ADDR=10.97.2.1/24\n"
            "MGMT_DHCP=1\n"
            "MGMT_DHCP_RANGE=10.97.2.50,10.97.2.100\n"
            f"LEASE_FILE={mgmt_leases}\n")
        mgmt_env = dict(base_env)
        mgmt_env["KVM_HUB_NET_RUN_DIR"] = str(hub_net_run)
        mgmt_log = root / "mgmt-dnsmasq.log"
        mgmt = self.start_in_namespace(
            self.hub, [sys.executable, HUB_NETWORK, "--config", mgmt_conf, "apply"], mgmt_env, mgmt_log)

        tftp = root / "tftp"
        for directory in (tftp, root / "images", root / "http" / "boot", root / "rescue"):
            directory.mkdir(parents=True, exist_ok=True)
        # netboot_setup copies a system iPXE binary when one exists; these readable placeholders
        # satisfy its fallback otherwise. dnsmasq never reads them during this DHCP test.
        for filename in ("undionly.kpxe", "snponly.efi"):
            path = tftp / filename
            if not path.exists():
                path.write_bytes(b"fixture loader\n")
        netboot_conf = root / "netboot.conf"
        netboot_conf.write_text(
            "ENABLE=1\n"
            "NETBOOT_MODE=isolated\n"
            f"IFACE={self.hub_interfaces['boot']}\n"
            "ADDR=10.97.3.1/24\n"
            "NETMASK=255.255.255.0\n"
            "DHCP_RANGE=10.97.3.50,10.97.3.100\n"
            "NETBOOT_RESERVATIONS=\n"
            f"TFTP_ROOT={tftp}\n"
            f"NETBOOT_IMAGE_ROOT={root / 'images'}\n"
            f"NETBOOT_MENU_PATH={root / 'http' / 'boot' / 'menu.ipxe'}\n"
            f"NETBOOT_RESCUE_ROOT={root / 'rescue'}\n"
            "NETBOOT_HTTP_HOST=10.97.3.1:8001\n")
        boot_env = dict(base_env)
        boot_env["NETBOOT_CONFIG_FILE"] = str(netboot_conf)
        boot_env["NETBOOT_RUN_DIR"] = str(netboot_run)
        boot_env["KVM_HUB_NET_RUN_DIR"] = str(hub_net_run)
        boot_log = root / "boot-dnsmasq.log"
        boot = self.start_in_namespace(self.hub, ["bash", NETBOOT_SETUP], boot_env, boot_log)
        return {"management": {"process": mgmt, "run": hub_net_run, "log": mgmt_log},
                "boot": {"process": boot, "run": netboot_run, "log": boot_log, "leases": boot_leases}}


def read_log_tail(path, limit=1200):
    try:
        return Path(path).read_text(errors="replace")[-limit:]
    except OSError as error:
        return f"<log unreadable: {error}>"


def wait_for_file(path, process, log, seconds=5):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if Path(path).exists():
            return
        if process.poll() is not None:
            raise FixtureError(f"server exited with {process.returncode}: {read_log_tail(log)}")
        time.sleep(0.05)
    raise FixtureError(f"timed out waiting for {path}: {read_log_tail(log)}")


def acks(result):
    return [message for message in result.get("messages", []) if message.get("message_type") == 5]


def wait_for_dhcp(topology, role, seconds=6):
    deadline = time.monotonic() + seconds
    last = None
    while time.monotonic() < deadline:
        last = topology.dhcp_probe(role, timeout=0.5)
        if acks(last):
            return last
    raise FixtureError(f"no DHCP ack on {role}: {json.dumps(last, sort_keys=True)}")


# --- a tiny raw DHCP client, used only through --dhcp-probe -------------------------

def checksum(data):
    if len(data) % 2:
        data += b"\0"
    total = sum(struct.unpack("!" + "H" * (len(data) // 2), data))
    total = (total & 0xffff) + (total >> 16)
    total = (total & 0xffff) + (total >> 16)
    return (~total) & 0xffff


def interface_mac(interface):
    import fcntl
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        request = struct.pack("256s", interface.encode()[:15])
        return fcntl.ioctl(sock.fileno(), 0x8927, request)[18:24]  # SIOCGIFHWADDR


def dhcp_option(code, value):
    return bytes((code, len(value))) + value


def dhcp_payload(mac, xid, request=None):
    header = struct.pack("!BBBBIHH", 1, 1, 6, 0, xid, 0, 0x8000)
    header += b"\0" * 16                      # ciaddr, yiaddr, siaddr, giaddr
    header += mac + b"\0" * 10                # chaddr is 16 bytes
    header += b"\0" * 64                      # sname
    header += b"\0" * 128                     # boot file
    options = dhcp_option(53, b"\x01" if request is None else b"\x03")
    options += dhcp_option(55, bytes((1, 3, 6, 15, 51, 54, 66, 67)))
    options += dhcp_option(57, struct.pack("!H", 576))
    if request is not None:
        requested, server = request
        options += dhcp_option(50, ipaddress.IPv4Address(requested).packed)
        options += dhcp_option(54, ipaddress.IPv4Address(server).packed)
    return (header + b"\x63\x82\x53\x63" + options + b"\xff").ljust(300, b"\0")


def dhcp_frame(mac, xid, request=None):
    payload = dhcp_payload(mac, xid, request)
    total_length = 20 + 8 + len(payload)
    base = struct.pack("!BBHHHBBH4s4s", 0x45, 0, total_length, random.getrandbits(16), 0, 64, 17, 0,
                       b"\0" * 4, b"\xff" * 4)
    ip_header = base[:10] + struct.pack("!H", checksum(base)) + base[12:]
    udp_header = struct.pack("!HHHH", 68, 67, 8 + len(payload), 0)
    return b"\xff" * 6 + mac + b"\x08\x00" + ip_header + udp_header + payload


def parse_options(payload):
    options = {}
    index = 240
    while index < len(payload):
        code = payload[index]
        index += 1
        if code == 0:
            continue
        if code == 255 or index >= len(payload):
            break
        length = payload[index]
        index += 1
        value = payload[index:index + length]
        if len(value) != length:
            break
        options.setdefault(code, []).append(value)
        index += length
    return options


def ipv4_text(raw):
    return str(ipaddress.IPv4Address(raw)) if len(raw) == 4 else None


def parse_dhcp(frame, xid):
    if len(frame) < 14 + 20 + 8 + 240 or frame[12:14] != b"\x08\x00":
        return None
    if frame[14] >> 4 != 4 or frame[23] != 17:
        return None
    header_length = (frame[14] & 0x0f) * 4
    udp_start = 14 + header_length
    if len(frame) < udp_start + 8:
        return None
    sport, dport, udp_length, _ = struct.unpack("!HHHH", frame[udp_start:udp_start + 8])
    if (sport, dport) != (67, 68) or udp_length < 8 + 240:
        return None
    payload = frame[udp_start + 8:udp_start + udp_length]
    if len(payload) < 240 or payload[0] != 2 or payload[4:8] != xid.to_bytes(4, "big"):
        return None
    if payload[236:240] != b"\x63\x82\x53\x63":
        return None
    options = parse_options(payload)

    def one(code):
        values = options.get(code) or []
        return values[0] if values else b""

    message_type = one(53)
    lease = one(51)
    boot_file = payload[108:236].split(b"\0", 1)[0].decode(errors="replace")
    valued_codes = sorted(code for code, values in options.items() if any(values))
    return {"message_type": message_type[0] if message_type else None,
            "yiaddr": ipv4_text(payload[16:20]), "siaddr": ipv4_text(payload[20:24]),
            "server_id": ipv4_text(one(54)), "lease_time": struct.unpack("!I", lease)[0] if len(lease) == 4 else None,
            "boot_file": boot_file, "valued_option_codes": valued_codes}


def probe_dhcp(interface, timeout):
    result = {"interface": interface, "messages": [], "error": None}
    try:
        mac = interface_mac(interface)
        sock = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(0x0003))
        sock.bind((interface, 0))
    except (OSError, AttributeError, ValueError) as error:
        result["error"] = str(error)
        print(json.dumps(result, sort_keys=True))
        return 2
    xid = random.getrandbits(32)
    try:
        sock.send(dhcp_frame(mac, xid))
        deadline = time.monotonic() + timeout
        requested = False
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            readable, _, _ = select.select([sock], [], [], remaining)
            if not readable:
                break
            message = parse_dhcp(sock.recv(65535), xid)
            if message is None:
                continue
            result["messages"].append(message)
            if message["message_type"] == 2 and not requested and message["server_id"] and message["yiaddr"]:
                sock.send(dhcp_frame(mac, xid, (message["yiaddr"], message["server_id"])))
                requested = True
    except OSError as error:
        result["error"] = str(error)
        sock.close()
        print(json.dumps(result, sort_keys=True))
        return 2
    sock.close()
    print(json.dumps(result, sort_keys=True))
    return 0


def set_forwarding_main(argv):
    if len(argv) != 2 or argv[0] not in FORWARDING_SYSCTLS or argv[1] not in ("0", "1"):
        return 2
    path = Path(FORWARDING_SYSCTLS[argv[0]])
    try:
        path.write_text(argv[1] + "\n")
        return 0 if path.read_text().strip() == argv[1] else 1
    except OSError:
        return 1


class NamespaceFixtureTest(unittest.TestCase):
    def assert_ping(self, result, what):
        self.assertEqual(result.returncode, 0,
                         f"{what} did not complete\nstdout:{result.stdout}\nstderr:{result.stderr}")

    def assert_no_ping(self, result, what):
        self.assertNotEqual(result.returncode, 0, f"{what} unexpectedly completed\nstdout:{result.stdout}")

    def assert_cleanup(self, topology):
        remaining = [name for name in topology.created if name in netns_names()]
        self.assertEqual(remaining, [])

    def assert_positive_control(self, topology, family):
        positive = topology.ping_pairs(CROSS_ZONE_PAIRS, family, count=2)
        for (source, target), result in positive.items():
            self.assert_ping(result, f"positive control {source}->{target} {family}")

    def assert_cross_zone_denied(self, topology, family):
        expected = [entry for entry in CROSS_ZONE_MATRIX if entry["family"] == family]
        pairs = [(entry["source"], entry["destination"]) for entry in expected]
        denied = topology.ping_pairs(pairs, family, count=1)
        for entry in expected:
            result = denied[(entry["source"], entry["destination"])]
            self.assert_no_ping(result,
                                f"{entry['source']}->{entry['destination']} {family} ({entry['expected']})")

    def cross_zone_forwarding_check(self, family):
        with NamespaceTopology(ipv6=(family == "ipv6")) as topology:
            topology.install_cross_routes(family)
            topology.set_forwarding(family, True)
            self.assert_positive_control(topology, family)
            topology.set_forwarding(family, False)
            self.assert_cross_zone_denied(topology, family)
        self.assert_cleanup(topology)

    def explicit_deny_check(self, family, netfilter_command):
        with NamespaceTopology(ipv6=(family == "ipv6")) as topology:
            if not self.netfilter_works(topology, netfilter_command):
                self.skipTest(f"{netfilter_command} is present but its kernel tables are unavailable")
            topology.install_cross_routes(family)
            topology.set_forwarding(family, True)
            self.assert_positive_control(topology, family)
            topology.install_role_denies(family)
            self.assert_cross_zone_denied(topology, family)
        self.assert_cleanup(topology)

    def forward_rules(self, topology, family):
        command = "iptables" if family == "ipv4" else "ip6tables"
        return topology.run_ns(topology.hub, command, "-w", "-S", "FORWARD").stdout

    def assert_isolation_policy_check(self, family):
        command = "iptables" if family == "ipv4" else "ip6tables"
        with tempfile.TemporaryDirectory(prefix="kvm-net03-") as temp, \
                NamespaceTopology(ipv6=(family == "ipv6")) as topology:
            for probe in ("iptables", "ip6tables"):
                if not self.netfilter_works(topology, probe):
                    self.skipTest(f"{probe} is present but its kernel tables are unavailable")
            topology.install_cross_routes(family)
            topology.set_forwarding(family, True)
            self.assert_positive_control(topology, family)

            # Unrelated overlay-shaped ACCEPT and destination DROP sentinels are deliberately
            # already present. NET03 may move ahead of them, but must never delete or broaden them.
            # Routes are likewise a baseline.
            topology.run_ns(topology.hub, command, "-w", "-A", "FORWARD",
                            "-i", topology.hub_interfaces["uplink"], "-o", "tailscale0", "-j", "ACCEPT")
            topology.run_ns(topology.hub, command, "-w", "-A", "FORWARD",
                            "-d", "198.51.100.99/32" if family == "ipv4" else "2001:db8::99/128",
                            "-j", "DROP")
            routes_before = topology.run_ns(topology.hub, "ip", FAMILY_FLAG[family], "route", "show").stdout
            roles = topology.write_isolation_roles(Path(temp) / "roles.json")
            state = Path(temp) / "isolation-state.json"

            preview = topology.isolation_policy("preview", roles, state)
            rendered = json.loads(preview.stdout)
            self.assertTrue(rendered["apply_safe"], rendered)
            self.assertEqual(rendered["errors"], [])
            self.assertEqual(len(rendered["families"][family]["desired"]), 12)
            self.assertNotIn("kvm-hub-isolation", self.forward_rules(topology, family))

            first = topology.isolation_policy("apply", roles, state)
            first_result = json.loads(first.stdout)
            self.assertTrue(first_result["changed"]["ipv4"])
            self.assertTrue(first_result["changed"]["ipv6"])
            self.assertTrue(state.exists())
            normalized = self.forward_rules(topology, family)
            forward_lines = [line for line in normalized.splitlines() if line.startswith("-A FORWARD ")]
            self.assertEqual(len(forward_lines), 14, normalized)
            self.assertTrue(all("kvm-hub-isolation" in line for line in forward_lines[:12]), normalized)
            self.assertNotIn("kvm-hub-isolation", forward_lines[12], normalized)
            self.assertNotIn("kvm-hub-isolation", forward_lines[13], normalized)
            self.assertIn("-o tailscale0", forward_lines[12], normalized)
            self.assertIn("198.51.100.99" if family == "ipv4" else "2001:db8::99",
                          forward_lines[13], normalized)
            policy_lines = forward_lines[:12]
            self.assertTrue(all(line.endswith("-j DROP") for line in policy_lines), normalized)
            self.assertFalse(any("-j ACCEPT" in line for line in policy_lines), normalized)
            self.assertFalse(any(" -i + " in f" {line} " or " -o + " in f" {line} "
                                 for line in policy_lines), normalized)
            self.assertEqual(topology.run_ns(topology.hub, "ip", FAMILY_FLAG[family], "route", "show").stdout,
                             routes_before)

            second = topology.isolation_policy("apply", roles, state)
            second_result = json.loads(second.stdout)
            self.assertFalse(second_result["changed"]["ipv4"])
            self.assertFalse(second_result["changed"]["ipv6"])
            self.assertEqual(self.forward_rules(topology, family), normalized)

            # The policy is a forwarding boundary only. The operator's mediated path through the hub
            # still works while forwarding remains enabled and every cross-zone pair is denied.
            self.assert_ping(topology.ping(topology.client_ns("uplink"),
                                           ROLE_NETWORKS["uplink"][family]["hub"], family),
                             f"uplink client->hub with NET03 policy {family}")
            self.assert_ping(topology.ping(topology.hub,
                                           ROLE_NETWORKS["management"][family]["client"], family),
                             f"hub->management client with NET03 policy {family}")
            self.assert_cross_zone_denied(topology, family)

            rollback = topology.isolation_policy("rollback", state_path=state)
            rollback_result = json.loads(rollback.stdout)
            self.assertTrue(rollback_result["changed"]["ipv4"])
            self.assertTrue(rollback_result["changed"]["ipv6"])
            restored = self.forward_rules(topology, family)
            self.assertNotIn("kvm-hub-isolation", restored)
            self.assertIn("-o tailscale0", restored)
            self.assertIn("198.51.100.99" if family == "ipv4" else "2001:db8::99", restored)
            self.assertEqual(topology.run_ns(topology.hub, "ip", FAMILY_FLAG[family], "route", "show").stdout,
                             routes_before)
            self.assert_positive_control(topology, family)
        self.assert_cleanup(topology)

    def netfilter_works(self, topology, command):
        chain = f"n2p{self._testMethodName[-6:].replace('_', '')}{topology.tag}"[:28]
        created = topology.run_ns(topology.hub, command, "-w", "-N", chain, check=False)
        if created.returncode != 0:
            return False
        topology.run_ns(topology.hub, command, "-w", "-F", chain, check=False)
        topology.run_ns(topology.hub, command, "-w", "-X", chain, check=False)
        return True

    def assert_dhcp_result(self, result, role):
        pool_first, pool_last = (ipaddress.IPv4Address(value) for value in DHCP_POOLS[role])
        server = ROLE_NETWORKS[role]["ipv4"]["hub"]
        self.assertIsNone(result.get("error"), result)
        self.assertTrue(acks(result), result)
        for message in result["messages"]:
            self.assertEqual(message["server_id"], server, message)
            self.assertNotIn(3, message["valued_option_codes"], "isolated DHCP must not offer a router")
            self.assertNotIn(6, message["valued_option_codes"], "isolated DHCP must not offer a DNS server")
            offered = ipaddress.IPv4Address(message["yiaddr"])
            self.assertLessEqual(pool_first, offered, message)
            self.assertLessEqual(offered, pool_last, message)


@unittest.skipUnless(NETNS_AVAILABLE, "needs root and network namespaces")
class NamespaceCleanupTest(NamespaceFixtureTest):
    def test_forced_failure_after_the_second_namespace_leaves_the_list_unchanged(self):
        before = netns_names()
        with self.assertRaises(ForcedFixtureFailure):
            NamespaceTopology(ipv6=False, fail_after=2)
        self.assertEqual(netns_names(), before)


@unittest.skipUnless(NETNS_AVAILABLE, "needs root and network namespaces")
class NamespaceTrafficTest(NamespaceFixtureTest):
    def test_authorized_hub_mediated_management_path_still_works(self):
        families = ["ipv4"] + (["ipv6"] if IPV6_NETNS_AVAILABLE else [])
        with NamespaceTopology(ipv6=IPV6_NETNS_AVAILABLE) as topology:
            topology.set_forwarding("ipv4", False)
            if IPV6_NETNS_AVAILABLE:
                topology.set_forwarding("ipv6", False)
            for family in families:
                uplink_hub = ROLE_NETWORKS["uplink"][family]["hub"]
                management_client = ROLE_NETWORKS["management"][family]["client"]
                management_hub = ROLE_NETWORKS["management"][family]["hub"]
                # The product path is mediated, not routed: the operator reaches the hub on the
                # uplink, and the hub itself reaches the BMC on the management interface.
                self.assert_ping(topology.ping(topology.client_ns("uplink"), uplink_hub, family),
                                 f"uplink client->hub {family}")
                self.assert_ping(topology.ping(topology.hub, management_client, family),
                                 f"hub->management client {family}")
                self.assert_ping(topology.ping(topology.client_ns("management"), management_hub, family),
                                 f"management client->hub {family}")
        self.assert_cleanup(topology)

    def test_ipv4_cross_zone_forwarding_is_denied(self):
        self.cross_zone_forwarding_check("ipv4")

    @unittest.skipUnless(IPV6_NETNS_AVAILABLE, "needs IPv6 in network namespaces")
    def test_ipv6_cross_zone_forwarding_is_denied(self):
        self.cross_zone_forwarding_check("ipv6")

    @unittest.skipUnless(IPTABLES_AVAILABLE, "needs iptables")
    def test_ipv4_explicit_forward_denies_contain_cross_zone_traffic(self):
        self.explicit_deny_check("ipv4", "iptables")

    @unittest.skipUnless(IPV6_NETNS_AVAILABLE and IP6TABLES_AVAILABLE, "needs IPv6 and ip6tables")
    def test_ipv6_explicit_forward_denies_contain_cross_zone_traffic(self):
        self.explicit_deny_check("ipv6", "ip6tables")

    @unittest.skipUnless(IPTABLES_AVAILABLE and IP6TABLES_AVAILABLE, "needs iptables and ip6tables")
    def test_net03_ipv4_policy_apply_idempotent_and_rollback(self):
        self.assert_isolation_policy_check("ipv4")

    @unittest.skipUnless(IPV6_NETNS_AVAILABLE and IPTABLES_AVAILABLE and IP6TABLES_AVAILABLE,
                         "needs IPv6, iptables and ip6tables")
    def test_net03_ipv6_policy_apply_idempotent_and_rollback(self):
        self.assert_isolation_policy_check("ipv6")


@unittest.skipUnless(NETNS_AVAILABLE and DNSMASQ_AVAILABLE, "needs root, network namespaces and dnsmasq")
class NamespaceDhcpTest(NamespaceFixtureTest):
    def test_management_and_boot_dhcp_stay_on_their_own_interfaces(self):
        with tempfile.TemporaryDirectory(prefix="kvm-net02-") as temp, \
                NamespaceTopology(ipv6=False) as topology:
            servers = topology.start_dhcp_servers(temp)
            wait_for_file(Path(servers["management"]["run"]) / "dnsmasq.conf",
                          servers["management"]["process"], servers["management"]["log"])
            wait_for_file(Path(servers["boot"]["run"]) / "http-host",
                          servers["boot"]["process"], servers["boot"]["log"])

            management = wait_for_dhcp(topology, "management")
            self.assert_dhcp_result(management, "management")
            boot = wait_for_dhcp(topology, "boot")
            self.assert_dhcp_result(boot, "boot")

            for role in ("uplink", "capture"):
                leaked = topology.dhcp_probe(role, timeout=0.7)
                self.assertEqual(leaked["messages"], [], f"DHCP leaked to {role}: {leaked}")
        self.assert_cleanup(topology)
        for role, server in servers.items():
            self.assertIsNotNone(server["process"].poll(), f"{role} dnsmasq is still running")


@unittest.skipUnless(NETNS_AVAILABLE and IPTABLES_AVAILABLE, "needs root, network namespaces and iptables")
class NamespaceLanGuardTest(NamespaceFixtureTest):
    def netfilter_comment_works(self, topology):
        chain = f"n2c{topology.tag}"[:28]
        created = topology.run_ns(topology.hub, "iptables", "-w", "-N", chain, check=False)
        if created.returncode != 0:
            return False
        added = topology.run_ns(topology.hub, "iptables", "-w", "-A", chain,
                                "-m", "comment", "--comment", "net02-probe", "-j", "RETURN", check=False)
        topology.run_ns(topology.hub, "iptables", "-w", "-F", chain, check=False)
        topology.run_ns(topology.hub, "iptables", "-w", "-X", chain, check=False)
        return added.returncode == 0

    def install_tailscale_drop(self, topology):
        topology.run_ns(topology.hub, "iptables", "-w", "-N", "ts-input")
        topology.run_ns(topology.hub, "iptables", "-w", "-A", "ts-input",
                        "-s", "100.64.0.0/10", "!", "-i", "tailscale0", "-j", "DROP")
        topology.run_ns(topology.hub, "iptables", "-w", "-I", "INPUT", "1", "-j", "ts-input")

    def test_lan_guard_preserves_the_numbered_lan_but_not_a_tailnet_source(self):
        with tempfile.TemporaryDirectory(prefix="kvm-net02-guard-") as temp, \
                NamespaceTopology(ipv6=False) as topology:
            if not self.netfilter_comment_works(topology):
                self.skipTest("iptables is present but the comment match/kernel tables are unavailable")
            self.install_tailscale_drop(topology)
            uplink = ROLE_NETWORKS["uplink"]["ipv4"]
            self.assert_no_ping(topology.ping(topology.client_ns("uplink"), uplink["hub"], "ipv4"),
                                "CGNAT LAN before lan-guard")
            self.assert_no_ping(topology.ping(topology.hub, uplink["hub"], "ipv4"),
                                "hub to its own CGNAT address before lan-guard")

            config = Path(temp) / "hub-network.conf"
            config.write_text("MODE=single\n"
                              f"UPLINK_IF={topology.hub_interfaces['uplink']}\n")
            result = topology.run_ns(topology.hub, sys.executable, HUB_NETWORK,
                                     "--config", config, "lan-guard", "--once", check=False)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            self.assertIn("accepting 100.69.0.0/24", result.stdout)

            self.assert_ping(topology.ping(topology.client_ns("uplink"), uplink["hub"], "ipv4"),
                             "CGNAT LAN after lan-guard")
            self.assert_ping(topology.ping(topology.hub, uplink["hub"], "ipv4"),
                             "hub to its own CGNAT address after lan-guard")

            # A tailnet-shaped source is not part of the announced LAN subnet. Give the hub a
            # route back first, so failure proves the input drop rather than missing reverse routing.
            tailnet_source = "100.94.42.25"
            client_if = topology.client_interfaces["uplink"]
            hub_if = topology.hub_interfaces["uplink"]
            topology.run_role("uplink", "ip", "addr", "add", tailnet_source + "/32", "dev", client_if)
            topology.run_ns(topology.hub, "ip", "route", "add", tailnet_source + "/32", "via", uplink["client"],
                            "dev", hub_if)
            self.assert_no_ping(topology.ping(topology.client_ns("uplink"), uplink["hub"], "ipv4",
                                              source=tailnet_source),
                                "tailnet-shaped source from the LAN")

            rules = topology.run_ns(topology.hub, "iptables", "-w", "-S", "INPUT").stdout
            self.assertIn("-s 100.69.0.0/24", rules)
            self.assertIn(hub_if, rules)
            self.assertIn("-s 100.69.0.1/32", rules)
            self.assertIn("-i lo", rules)
        self.assert_cleanup(topology)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--dhcp-probe"]:
        raise SystemExit(probe_dhcp(sys.argv[2], float(sys.argv[3])))
    if sys.argv[1:2] == ["--set-forwarding"]:
        raise SystemExit(set_forwarding_main(sys.argv[2:4]))
    unittest.main()
