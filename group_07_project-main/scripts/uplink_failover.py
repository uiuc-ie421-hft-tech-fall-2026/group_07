#!/usr/bin/env python3
"""Hub uplink failover (S5): keep the WireGuard endpoint reachable over the site LAN, and over the
5G modem while the LAN is down.

WireGuard sends every packet to its endpoint by the routing table, so moving one host route (the
endpoint's /32) moves the tunnel: the next keepalive goes out the other uplink and the VPS follows
the new source address by itself. This script pings a probe address over each uplink, keeps that
route on the LAN while the LAN answers, moves it to the modem after FAIL_AFTER misses in a row
(if the modem answers), and back after RECOVER_AFTER answers in a row from the LAN. It touches
nothing but that one route. Status goes to a JSON file that kvm-hub serves at /hub/api/uplink.

Configuration: /etc/kvm/uplink.conf (KVM_UPLINK_CONF), KEY=value lines; see
config/uplink.conf.example and docs/UPLINK-FAILOVER.md.

  uplink_failover.py run      check every INTERVAL_S seconds (kvm-uplink.service)
  uplink_failover.py once     one round, then print the status
  uplink_failover.py status   print the last status
"""

import argparse
import ipaddress
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

DEFAULTS = {"ENABLE": "0", "PRIMARY_IFACE": "end0", "BACKUP_IFACE": "wwan0", "TARGET": "", "PROBE": "",
            "WG_IFACE": "", "INTERVAL_S": "5", "FAIL_AFTER": "3", "RECOVER_AFTER": "3", "PING_TIMEOUT_S": "2",
            "STATUS_PATH": "/run/kvm-uplink/status.json"}
IFACE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,15}$")
HANDSHAKE_FRESH_S = 180   # WireGuard rekeys every 2 minutes on a live tunnel
SWITCHES_KEPT = 20


class ConfigError(Exception):
    pass


def read_config(path):
    return read_config_text(Path(path).read_text())


def read_config_text(text):
    values = dict(DEFAULTS)
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        key, value = key.strip(), value.strip().strip("'\"")
        if not sep or key not in DEFAULTS:
            raise ConfigError(f"line {number}: unknown setting {key!r}")
        values[key] = value
    return check(values)


def check(values):
    config = dict(values)
    if config["ENABLE"] != "1":   # off: nothing else is read, so the example file as copied is fine
        config["ENABLE"] = False
        return config
    for key in ("PRIMARY_IFACE", "BACKUP_IFACE"):
        if not IFACE_RE.match(config[key]):
            raise ConfigError(f"{key} must be an interface name")
    if config["PRIMARY_IFACE"] == config["BACKUP_IFACE"]:
        raise ConfigError("PRIMARY_IFACE and BACKUP_IFACE must differ")
    if config["WG_IFACE"] and not IFACE_RE.match(config["WG_IFACE"]):
        raise ConfigError("WG_IFACE must be an interface name")
    try:
        config["TARGET"] = str(ipaddress.IPv4Address(config["TARGET"]))
        config["PROBE"] = str(ipaddress.IPv4Address(config["PROBE"] or config["TARGET"]))
    except ValueError as error:
        raise ConfigError("TARGET (the WireGuard endpoint) and PROBE must be IPv4 addresses") from error
    for key, low, high in (("INTERVAL_S", 1, 300), ("FAIL_AFTER", 1, 20), ("RECOVER_AFTER", 1, 100),
                           ("PING_TIMEOUT_S", 1, 10)):
        try:
            config[key] = int(config[key])
        except ValueError as error:
            raise ConfigError(f"{key} must be a whole number") from error
        if not low <= config[key] <= high:
            raise ConfigError(f"{key} must be between {low} and {high}")
    config["ENABLE"] = True
    return config


def iso(seconds):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(seconds))


class Uplinks:
    def __init__(self, config, run=subprocess.run, clock=time.time):
        self.config = config
        self.run = run
        self.clock = clock
        self.status_path = Path(config["STATUS_PATH"])
        self.state = self.load()

    def load(self):
        try:
            state = json.loads(self.status_path.read_text())
        except (OSError, ValueError):
            state = {}
        state.setdefault("active", None)
        state.setdefault("since", None)
        state.setdefault("switches", [])
        state.setdefault("interfaces", {})
        return state

    def command(self, *argv, timeout=15):
        try:
            return self.run(list(argv), capture_output=True, text=True, timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired) as error:
            return subprocess.CompletedProcess(list(argv), 255, "", str(error))

    # Probing --------------------------------------------------------------------------------------

    def probe(self, iface):
        """(answered, rtt_ms) for one ping of PROBE out of `iface` alone."""
        result = self.command("ping", "-n", "-c", "1", "-W", str(self.config["PING_TIMEOUT_S"]), "-I", iface,
                              self.config["PROBE"], timeout=self.config["PING_TIMEOUT_S"] + 5)
        match = re.search(r"time[=<]([0-9.]+) ?ms", result.stdout or "")
        return result.returncode == 0, (round(float(match.group(1)), 1) if match else None)

    def gateway(self, iface):
        """The interface's default gateway, or None for a point-to-point link (a raw-IP modem)."""
        result = self.command("ip", "-4", "route", "show", "default", "dev", iface)
        match = re.search(r"\bvia (\d+\.\d+\.\d+\.\d+)", result.stdout or "")
        return match.group(1) if match else None

    def route_device(self):
        """Which interface the endpoint's traffic leaves by now."""
        result = self.command("ip", "-4", "route", "get", self.config["TARGET"])
        match = re.search(r"\bdev (\S+)", result.stdout or "")
        return match.group(1) if match else None

    def handshake_age(self):
        if not self.config["WG_IFACE"]:
            return None
        result = self.command("wg", "show", self.config["WG_IFACE"], "latest-handshakes")
        stamps = [int(part) for line in (result.stdout or "").splitlines()
                  for part in line.split()[1:2] if part.isdigit() and int(part) > 0]
        return int(self.clock() - max(stamps)) if result.returncode == 0 and stamps else None

    # Switching ------------------------------------------------------------------------------------

    def use(self, role, reason):
        iface = self.config["PRIMARY_IFACE" if role == "primary" else "BACKUP_IFACE"]
        route = ["ip", "-4", "route", "replace", self.config["TARGET"] + "/32"]
        gateway = self.gateway(iface)
        if gateway:
            route += ["via", gateway]
        route += ["dev", iface]
        result = self.command(*route)
        now = self.clock()
        entry = {"at": iso(now), "to": role, "iface": iface, "reason": reason, "ok": result.returncode == 0}
        if result.returncode != 0:
            entry["error"] = (result.stderr or result.stdout or "").strip()[:200]
        self.state["switches"] = ([entry] + self.state["switches"])[:SWITCHES_KEPT]
        if result.returncode == 0:
            self.state.update(active=role, since=iso(now))
        print(f"uplink: {role} ({iface}): {reason}" + ("" if entry["ok"] else f"; failed: {entry['error']}"),
              file=sys.stderr, flush=True)
        return entry["ok"]

    def once(self):
        """One round: probe both uplinks, switch if the rule says so, save the status."""
        config, now = self.config, self.clock()
        seen = {}
        for role in ("primary", "backup"):
            iface = config["PRIMARY_IFACE" if role == "primary" else "BACKUP_IFACE"]
            ok, rtt = self.probe(iface)
            entry = self.state["interfaces"].get(role) or {}
            entry.update(iface=iface, ok=ok, rtt_ms=rtt, checked=iso(now),
                         failures=0 if ok else entry.get("failures", 0) + 1,
                         successes=entry.get("successes", 0) + 1 if ok else 0)
            self.state["interfaces"][role] = seen[role] = entry
        primary, backup, active = seen["primary"], seen["backup"], self.state["active"]
        selected_iface = config["PRIMARY_IFACE" if active == "primary" else "BACKUP_IFACE"] if active else None
        if active not in ("primary", "backup") or self.route_device() != selected_iface:
            # Starting, or the route no longer matches the saved state: take the best one now.
            if primary["ok"]:
                self.use("primary", "start: the LAN answers")
            elif backup["ok"]:
                self.use("backup", "start: the LAN does not answer, the modem does")
        elif active == "primary" and primary["failures"] >= config["FAIL_AFTER"] and backup["ok"]:
            self.use("backup", f"the LAN missed {primary['failures']} probes in a row")
        elif active == "backup" and primary["successes"] >= config["RECOVER_AFTER"]:
            self.use("primary", f"the LAN answered {primary['successes']} probes in a row")
        active = self.state["active"]
        age = self.handshake_age()
        self.state.update(
            checked=iso(now), target=config["TARGET"], probe=config["PROBE"],
            active_iface=config["PRIMARY_IFACE" if active == "primary" else "BACKUP_IFACE"] if active else None,
            rtt_ms=seen[active]["rtt_ms"] if active else None,
            reachable=bool(active and seen[active]["ok"]),
            wg={"iface": config["WG_IFACE"], "handshake_age_s": age,
                "up": age is not None and age <= HANDSHAKE_FRESH_S} if config["WG_IFACE"] else None,
            rule={"interval_s": config["INTERVAL_S"], "fail_after": config["FAIL_AFTER"],
                  "recover_after": config["RECOVER_AFTER"]})
        self.save()
        return self.state

    def save(self):
        self.status_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.status_path.with_name("." + self.status_path.name + ".tmp")
        temporary.write_text(json.dumps(self.state, indent=2, sort_keys=True) + "\n")
        os.chmod(temporary, 0o644)
        os.replace(temporary, self.status_path)


def config_path():
    return os.environ.get("KVM_UPLINK_CONF", "/etc/kvm/uplink.conf")


def main(argv=None, run=subprocess.run, sleep=time.sleep):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("run", "once", "status"))
    args = parser.parse_args(argv)
    try:
        config = read_config(config_path())
    except (OSError, ConfigError) as error:
        print(f"uplink_failover: {config_path()}: {error}", file=sys.stderr)
        return 2
    if args.command == "status":
        path = Path(config["STATUS_PATH"])
        print(path.read_text() if path.is_file() else "{}")
        return 0
    if not config["ENABLE"]:
        print("uplink_failover: ENABLE is not 1; nothing to do", file=sys.stderr)
        return 0
    uplinks = Uplinks(config, run=run)
    if args.command == "once":
        print(json.dumps(uplinks.once(), indent=2, sort_keys=True))
        return 0
    stopping = []
    signal.signal(signal.SIGTERM, lambda *_: stopping.append(True))
    while not stopping:
        uplinks.once()
        sleep(config["INTERVAL_S"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
