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
import threading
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
    def __init__(self, config, run=subprocess.run, clock=time.time, probe=None, gateway=None,
                 route_device=None, handshake_age=None):
        self.config = config
        self.run = run
        self.clock = clock
        self.injected_probe = probe
        self.injected_gateway = gateway
        self.injected_route_device = route_device
        self.injected_handshake_age = handshake_age
        self.status_path = Path(config["STATUS_PATH"])
        self.state = self.load()

    def load(self):
        try:
            state = json.loads(self.status_path.read_text())
        except (OSError, ValueError):
            state = {}
        if not isinstance(state, dict):
            state = {}
        if state.get("active") not in ("primary", "backup"):
            state["active"] = None
        if not isinstance(state.get("since"), str):
            state["since"] = None
        switches = state.get("switches")
        state["switches"] = [entry for entry in switches if isinstance(entry, dict)] if isinstance(switches, list) else []
        interfaces = state.get("interfaces")
        if not isinstance(interfaces, dict):
            interfaces = {}
        clean_interfaces = {}
        for role, entry in interfaces.items():
            if not isinstance(entry, dict):
                continue
            entry = dict(entry)
            # Counters are consecutive evidence, not durable state. A restart cannot tell whether
            # rounds were missed while the service was down, so stale counters must never satisfy
            # FAIL_AFTER or RECOVER_AFTER on the first fresh tick.
            entry["failures"] = 0
            entry["successes"] = 0
            clean_interfaces[role] = entry
        state["interfaces"] = clean_interfaces
        path_since = state.get("path_since_epoch", 0)
        state["path_since_epoch"] = path_since if isinstance(path_since, (int, float)) and path_since > 0 else 0
        return state

    def command(self, *argv, timeout=15):
        try:
            return self.run(list(argv), capture_output=True, text=True, timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired) as error:
            return subprocess.CompletedProcess(list(argv), 255, "", str(error))

    # Probing --------------------------------------------------------------------------------------

    def probe(self, iface):
        """(answered, rtt_ms) for one ping of PROBE out of `iface` alone."""
        if self.injected_probe is not None:
            return self.injected_probe(iface)
        result = self.command("ping", "-n", "-c", "1", "-W", str(self.config["PING_TIMEOUT_S"]), "-I", iface,
                              self.config["PROBE"], timeout=self.config["PING_TIMEOUT_S"] + 5)
        match = re.search(r"time[=<]([0-9.]+) ?ms", result.stdout or "")
        return result.returncode == 0, (round(float(match.group(1)), 1) if match else None)

    def gateway(self, iface):
        """The interface's default gateway, or None for a point-to-point link (a raw-IP modem)."""
        if self.injected_gateway is not None:
            return self.injected_gateway(iface)
        result = self.command("ip", "-4", "route", "show", "default", "dev", iface)
        match = re.search(r"\bvia (\d+\.\d+\.\d+\.\d+)", result.stdout or "")
        return match.group(1) if match else None

    def route_observation(self):
        """(interface, error) for the endpoint route lookup; (None, error) means unknown."""
        if self.injected_route_device is not None:
            device = self.injected_route_device()
            return device, None if device else "route probe returned no interface"
        result = self.command("ip", "-4", "route", "get", self.config["TARGET"])
        if result.returncode != 0:
            return None, "ip route get failed"
        match = re.search(r"\bdev (\S+)", result.stdout or "")
        if not match:
            return None, "ip route get returned no interface"
        return match.group(1), None

    def route_device(self):
        """Which interface the endpoint's traffic leaves by now, or None when unknown."""
        return self.route_observation()[0]

    def handshake_age(self):
        if not self.config["WG_IFACE"]:
            return None
        if self.injected_handshake_age is not None:
            return self.injected_handshake_age()
        result = self.command("wg", "show", self.config["WG_IFACE"], "latest-handshakes")
        stamps = [int(part) for line in (result.stdout or "").splitlines()
                  for part in line.split()[1:2] if part.isdigit() and int(part) > 0]
        return self.clock() - max(stamps) if result.returncode == 0 and stamps else None

    # Switching ------------------------------------------------------------------------------------

    def use(self, role, reason, route_before=None):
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
            path_since = self.state.get("path_since_epoch", 0)
            active_before = self.state.get("active")
            if route_before != iface or (active_before in ("primary", "backup") and active_before != role):
                path_since = now
            self.state.update(active=role, since=iso(now), path_since_epoch=path_since)
        print(f"uplink: {role} ({iface}): {reason}" + ("" if entry["ok"] else f"; failed: {entry['error']}"),
              file=sys.stderr, flush=True)
        return entry["ok"]

    def _finish_status(self, now, route_evidence=None):
        config = self.config
        active = self.state["active"]
        interfaces = self.state["interfaces"]
        age = self.handshake_age()
        if age is not None and age < 0:
            # A backward clock step puts the latest handshake in the future. That cannot prove
            # freshness on a Pi without a battery-backed RTC, so report it as unknown evidence.
            age = None
        handshake_at = (self.clock() - age) if age is not None else None
        # A handshake is evidence for this path only when it is newer than the last actual interface
        # change. WireGuard does not say which uplink a handshake used and reports whole seconds, so a
        # handshake in the same second as the change is ambiguous and is not proof either.
        path_since = self.state.get("path_since_epoch", 0)
        proof_after = int(path_since) + 1 if path_since else 0
        new_for_path = handshake_at is not None and handshake_at >= proof_after
        tunnel_up = age is not None and age <= HANDSHAKE_FRESH_S and new_for_path
        active_entry = interfaces.get(active) if active else None
        path_ok = bool(active_entry and active_entry.get("ok"))
        # Link/ICMP evidence says only that this uplink can reach the probe. With a tunnel configured,
        # service health also needs a fresh WireGuard handshake; otherwise a carrier or an answering
        # endpoint host can make a dead peer look recovered.
        reachable = bool(path_ok and (tunnel_up or not config["WG_IFACE"]))
        update = dict(
            checked=iso(now), target=config["TARGET"], probe=config["PROBE"],
            active_iface=config["PRIMARY_IFACE" if active == "primary" else "BACKUP_IFACE"] if active else None,
            rtt_ms=active_entry.get("rtt_ms") if active_entry else None,
            reachable=reachable,
            wg={"iface": config["WG_IFACE"], "handshake_age_s": int(age) if age is not None else None,
                "up": tunnel_up} if config["WG_IFACE"] else None,
            rule={"interval_s": config["INTERVAL_S"], "fail_after": config["FAIL_AFTER"],
                  "recover_after": config["RECOVER_AFTER"]})
        if route_evidence is not None:
            route_device, route_error = route_evidence
            update["route_probe"] = {"checked": iso(now), "device": route_device,
                                     "ok": route_device is not None and route_error is None,
                                     "error": route_error}
        self.state.update(update)
        self.save()
        return self.state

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
        route_before, route_error = self.route_observation()
        route_known = route_before is not None
        if active not in ("primary", "backup") or (route_known and route_before != selected_iface):
            # Starting, or the route no longer matches the saved state: take the best one now.
            # When the route lookup fails the route is unknown, so there is no mismatch to reconcile;
            # rewriting it every tick would only create spurious route changes and path boundaries.
            if primary["ok"]:
                self.use("primary", "start: the LAN answers", route_before)
            elif backup["ok"]:
                self.use("backup", "start: the LAN does not answer, the modem does", route_before)
        elif active == "primary" and primary["failures"] >= config["FAIL_AFTER"] and backup["ok"]:
            self.use("backup", f"the LAN missed {primary['failures']} probes in a row", route_before)
        elif active == "backup" and primary["successes"] >= config["RECOVER_AFTER"]:
            self.use("primary", f"the LAN answered {primary['successes']} probes in a row", route_before)
        return self._finish_status(now, (route_before, route_error))

    def stop(self):
        """On clean stop while on the modem, move the route back to the LAN only if the LAN answers."""
        config, now = self.config, self.clock()
        route_before, route_error = self.route_observation()
        if self.state.get("active") != "backup" and route_before != config["BACKUP_IFACE"]:
            return self.state
        primary_iface = config["PRIMARY_IFACE"]
        ok, rtt = self.probe(primary_iface)
        entry = self.state["interfaces"].get("primary") or {}
        entry.update(iface=primary_iface, ok=ok, rtt_ms=rtt, checked=iso(now),
                     failures=0 if ok else entry.get("failures", 0) + 1,
                     successes=entry.get("successes", 0) + 1 if ok else 0)
        self.state["interfaces"]["primary"] = entry
        if ok:
            self.use("primary", "stop: the LAN answers", route_before)
        return self._finish_status(now, (route_before, route_error))

    def save(self):
        self.status_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.status_path.with_name("." + self.status_path.name + ".tmp")
        temporary.write_text(json.dumps(self.state, indent=2, sort_keys=True) + "\n")
        os.chmod(temporary, 0o644)
        os.replace(temporary, self.status_path)


def config_path():
    return os.environ.get("KVM_UPLINK_CONF", "/etc/kvm/uplink.conf")


def main(argv=None, run=subprocess.run, sleep=None, clock=time.time):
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
    uplinks = Uplinks(config, run=run, clock=clock)
    if args.command == "once":
        print(json.dumps(uplinks.once(), indent=2, sort_keys=True))
        return 0
    stopping = threading.Event()
    in_sleep = [False]
    if sleep is None:
        # Event.wait is level-triggered: a stop requested just before the wait is entered is
        # still observed, and a signal during the wait wakes it without depending on PEP 475
        # exception delivery or on restarting an interruptible time.sleep().
        sleep = stopping.wait

    def _request_stop(*_):
        stopping.set()

    previous = {}
    for sig in (signal.SIGTERM, signal.SIGINT):
        previous[sig] = signal.signal(sig, _request_stop)
    try:
        while not stopping.is_set():
            uplinks.once()
            if stopping.is_set():
                break
            in_sleep[0] = True
            try:
                sleep(config["INTERVAL_S"])
            finally:
                in_sleep[0] = False
        uplinks.stop()
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    return 0


if __name__ == "__main__":
    sys.exit(main())
