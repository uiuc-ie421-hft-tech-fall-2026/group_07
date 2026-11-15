#!/usr/bin/env python3
"""Read-only Redfish capability probe for one configured BMC."""

import argparse
import base64
import ipaddress
import json
import math
from pathlib import Path
import re
import ssl
import stat
import sys
import urllib.error
import urllib.request


class ProbeError(Exception):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        raise ProbeError("BMC redirected the Redfish request")


def read_config(path):
    path = Path(path)
    if not path.exists():
        return {"enabled": False}
    values = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise ProbeError("invalid BMC config line")
        key, value = line.split("=", 1)
        if key in values:
            raise ProbeError(f"duplicate BMC config key: {key}")
        values[key] = value.strip()
    if values.get("ENABLED", "0") == "0":
        return {"enabled": False}
    if values.get("ENABLED") != "1" or values.get("PREFER", "redfish") != "redfish":
        raise ProbeError("only enabled Redfish probing is supported")
    host = values.get("HOST", "")
    try:
        ipaddress.IPv4Address(host)
    except ValueError as error:
        raise ProbeError("HOST must be a BMC IPv4 address") from error
    user, password = values.get("USER", ""), values.get("PASSWORD", "")
    if not user or not password or ":" in user or any(ord(ch) < 0x20 for ch in user + password):
        raise ProbeError("BMC credentials are missing or invalid")
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ProbeError("BMC config containing credentials must be mode 0600")
    verify = values.get("VERIFY_TLS", "1")
    if verify not in ("0", "1"):
        raise ProbeError("VERIFY_TLS must be 0 or 1")
    interval = values.get("POLL_INTERVAL_S", "3")
    if not interval.isascii() or not interval.isdecimal() or not 1 <= int(interval) <= 60:
        raise ProbeError("POLL_INTERVAL_S must be 1 to 60 seconds")
    return {"enabled": True, "host": host, "user": user, "password": password,
            "verify_tls": verify == "1", "poll_interval_s": int(interval)}


def safe_redfish_path(link):
    if not isinstance(link, str) or not re.fullmatch(r"/redfish/v1(?:/[A-Za-z0-9_.~/-]*)?", link):
        raise ProbeError("BMC returned an unsafe Redfish link")
    if "//" in link or ".." in link.split("/"):
        raise ProbeError("BMC returned an unsafe Redfish link")
    return link


class RedfishClient:
    def __init__(self, config, transport=None):
        self.config = config
        self.transport = transport or self._request

    def _request(self, path):
        token = base64.b64encode((self.config["user"] + ":" + self.config["password"]).encode()).decode()
        request = urllib.request.Request(
            "https://" + self.config["host"] + path,
            headers={"Accept": "application/json", "Authorization": "Basic " + token},
        )
        context = ssl.create_default_context() if self.config["verify_tls"] else ssl._create_unverified_context()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                             urllib.request.HTTPSHandler(context=context), NoRedirect())
        with opener.open(request, timeout=5) as response:
            if response.status != 200:
                raise ProbeError(f"BMC returned HTTP {response.status}")
            data = response.read(1024 * 1024 + 1)
            if len(data) > 1024 * 1024:
                raise ProbeError("BMC response is too large")
        return json.loads(data)

    def get(self, path):
        result = self.transport(safe_redfish_path(path))
        if not isinstance(result, dict):
            raise ProbeError("BMC returned a non-object resource")
        return result

    def first_member(self, parent, key):
        link = parent.get(key)
        if not isinstance(link, dict) or not link.get("@odata.id"):
            return None
        collection = self.get(link["@odata.id"])
        members = collection.get("Members")
        if not isinstance(members, list) or not members:
            return None
        first = members[0]
        if not isinstance(first, dict) or not first.get("@odata.id"):
            return None
        return self.get(first["@odata.id"])

    def members(self, parent, key, limit=64):
        link = parent.get(key) if isinstance(parent, dict) else None
        if not isinstance(link, dict) or not link.get("@odata.id"):
            return []
        collection = self.get(link["@odata.id"])
        entries = collection.get("Members")
        if not isinstance(entries, list):
            raise ProbeError("BMC returned an invalid collection")
        resources = []
        for entry in entries[:limit]:
            if isinstance(entry, dict) and entry.get("@odata.id"):
                resources.append(self.get(entry["@odata.id"]))
        return resources

    @staticmethod
    def health(value):
        value = value.get("Health") if isinstance(value, dict) else None
        return {"OK": "ok", "Warning": "warn", "Critical": "crit"}.get(value, "unknown") if isinstance(value, str) else "unknown"

    @staticmethod
    def short_string(value, limit=256):
        return value[:limit] if isinstance(value, str) else None

    def snapshot(self):
        root = self.get("/redfish/v1/")
        system = self.first_member(root, "Systems")
        chassis = self.first_member(root, "Chassis")
        manager = self.first_member(root, "Managers")
        sensors = []
        for item in self.members(chassis, "Sensors"):
            reading = item.get("Reading")
            if (isinstance(reading, bool) or not isinstance(reading, (int, float)) or
                    abs(reading) > 1e12 or (isinstance(reading, float) and not math.isfinite(reading))):
                reading = None
            sensors.append({
                "id": self.short_string(item.get("Id")),
                "name": self.short_string(item.get("Name")),
                "value": reading,
                "unit": self.short_string(item.get("ReadingUnits"), 32),
                "status": self.health(item.get("Status")),
                "locator": self.short_string(item.get("PhysicalContext"), 64),
            })
        events = []
        for owner in (manager, system, chassis):
            for log in self.members(owner, "LogServices", limit=8):
                for entry in self.members(log, "Entries", limit=50):
                    events.append({
                        "id": self.short_string(entry.get("Id")),
                        "ts": self.short_string(entry.get("Created"), 64),
                        "severity": {"OK": "ok", "Warning": "warn", "Critical": "crit"}.get(
                            entry.get("Severity"), "unknown") if isinstance(entry.get("Severity"), str) else "unknown",
                        "message": self.short_string(entry.get("Message"), 512),
                    })
                if len(events) >= 100:
                    break
            if len(events) >= 100:
                break
        return {
            "reachable": True, "protocol": "redfish",
            "power": {"state": {"On": "on", "Off": "off"}.get(
                system.get("PowerState"), "unknown") if system and isinstance(system.get("PowerState"), str)
                else "unknown", "source": "bmc"},
            "firmwareVersion": self.short_string(manager.get("FirmwareVersion")) if manager else None,
            "sensors": sensors,
            "events": events[:100],
        }

    def probe(self):
        root = self.get("/redfish/v1/")
        system = self.first_member(root, "Systems")
        chassis = self.first_member(root, "Chassis")
        manager = self.first_member(root, "Managers")
        actions = system.get("Actions") if system else None
        reset = actions.get("#ComputerSystem.Reset") if isinstance(actions, dict) else None
        return {
            "reachable": True,
            "protocol": "redfish",
            "system": {"id": system.get("Id"), "name": system.get("Name"),
                       "powerState": system.get("PowerState", "Unknown")} if system else None,
            "chassis": {"id": chassis.get("Id"), "name": chassis.get("Name")} if chassis else None,
            "manager": {"id": manager.get("Id"), "firmwareVersion": manager.get("FirmwareVersion")} if manager else None,
            "capabilities": {
                "power": isinstance(reset, dict) and bool(reset.get("target")),
                "sensors": bool(chassis and (chassis.get("Sensors") or chassis.get("Thermal"))),
                "events": bool((system and system.get("LogServices")) or
                               (manager and manager.get("LogServices")) or
                               (chassis and chassis.get("LogServices"))),
            },
        }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="/etc/kvm/bmc.conf")
    parser.add_argument("--snapshot", action="store_true", help="read normalized sensor and event snapshot")
    args = parser.parse_args(argv)
    try:
        config = read_config(args.config)
        if not config["enabled"]:
            result = {"reachable": False, "configured": False, "capabilities": {
                "power": False, "sensors": False, "events": False}}
        else:
            try:
                client = RedfishClient(config)
                result = client.snapshot() if args.snapshot else client.probe()
                result["configured"] = True
            except (ProbeError, urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
                result = {"reachable": False, "configured": True, "error": str(error),
                          "capabilities": {"power": False, "sensors": False, "events": False}}
        print(json.dumps(result, sort_keys=True))
        return 0
    except ProbeError as error:
        print(f"BMC probe: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
