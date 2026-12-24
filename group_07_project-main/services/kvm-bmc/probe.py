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

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fans import (MAX_CONTROL_SENSORS, MAX_OTHER_SENSORS, FanError, bounded_sensors,  # noqa: E402
                  fan_config, steers_fans)  # (fans.py sits beside this file)


class ProbeError(Exception):
    def __init__(self, message, kind=None):
        super().__init__(message)
        # A short static label the diagnostic dump can report without the message.
        if kind is not None:
            self.kind = kind


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        raise ProbeError("BMC redirected the Redfish request", kind="redirected")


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
    prefer = values.get("PREFER", "redfish")
    if values.get("ENABLED") != "1" or prefer not in ("redfish", "ipmi"):
        raise ProbeError("PREFER must be redfish or ipmi")
    ipmi_driver = values.get("IPMI_DRIVER", "ipmi")
    if ipmi_driver not in ("ipmi", "supermicro-x9", "supermicro", "dell"):
        raise ProbeError("unsupported IPMI_DRIVER")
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
    interval = values.get("POLL_INTERVAL_S", "30" if prefer == "ipmi" else "3")
    if not interval.isascii() or not interval.isdecimal() or not 1 <= int(interval) <= 60:
        raise ProbeError("POLL_INTERVAL_S must be 1 to 60 seconds")
    power_actions = values.get("POWER_ACTIONS", "0")
    if power_actions not in ("0", "1"):
        raise ProbeError("POWER_ACTIONS must be 0 or 1")
    try:
        fans = fan_config(values)
    except FanError as error:
        raise ProbeError(str(error)) from error
    return {"enabled": True, "host": host, "user": user, "password": password,
            "prefer": prefer, "ipmi_driver": ipmi_driver,
            "verify_tls": verify == "1", "poll_interval_s": int(interval),
            "power_actions": power_actions == "1", **fans}


def safe_redfish_path(link):
    if not isinstance(link, str) or not re.fullmatch(r"/redfish/v1(?:/[A-Za-z0-9_.~/-]*)?", link):
        raise ProbeError("BMC returned an unsafe Redfish link", kind="unsafe_link")
    if "//" in link or ".." in link.split("/"):
        raise ProbeError("BMC returned an unsafe Redfish link", kind="unsafe_link")
    return link


def tracked_section(reads_log, read):
    """One dump-section read remembering which entries of the dump's shared read log it caused.

    The wrapper is a callable like the bare read, with a `reads` attribute the dumper can
    collect afterwards — including the partial reads of a section that failed halfway.
    """
    def run():
        mark = len(reads_log)
        try:
            return read()
        finally:
            run.reads = list(reads_log[mark:])
    run.reads = []
    return run


# Console action -> Redfish ResetType values to try, in order of preference.
RESET_TYPES = {
    "on": ("On",),
    "off": ("GracefulShutdown",),
    "force_off": ("ForceOff",),
    "cycle": ("PowerCycle", "ForceRestart"),
    "reset": ("ForceRestart", "GracefulRestart"),
}


class RedfishClient:
    def __init__(self, config, transport=None, post_transport=None):
        self.config = config
        self.transport = transport or self._request
        self.post_transport = post_transport or self._post
        # While a dump section runs this is the dump's shared read log; otherwise None,
        # so the poller's snapshot reads accumulate nothing.
        self.reads_log = None
        # Chassis/Sensors members past the other-sensor allowance that turned out to be neither a
        # temperature nor a fan: not fetched again, so a large board's polls stay short.
        self.skipped_sensors = set()

    def _opener(self):
        context = ssl.create_default_context() if self.config["verify_tls"] else ssl._create_unverified_context()
        return urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                           urllib.request.HTTPSHandler(context=context), NoRedirect())

    def _post(self, path, body):
        token = base64.b64encode((self.config["user"] + ":" + self.config["password"]).encode()).decode()
        request = urllib.request.Request(
            "https://" + self.config["host"] + path, data=json.dumps(body).encode(), method="POST",
            headers={"Accept": "application/json", "Content-Type": "application/json",
                     "Authorization": "Basic " + token},
        )
        with self._opener().open(request, timeout=10) as response:
            if response.status not in (200, 202, 204):
                raise ProbeError(f"BMC returned HTTP {response.status}")
            response.read(64 * 1024)

    def power_action(self, action):
        """Ask the BMC to change the first system's power state. The only write this client makes."""
        if action not in RESET_TYPES:
            raise ProbeError("unsupported power action")
        system = self.first_member(self.get("/redfish/v1/"), "Systems")
        actions = system.get("Actions") if system else None
        reset = actions.get("#ComputerSystem.Reset") if isinstance(actions, dict) else None
        if not isinstance(reset, dict) or not reset.get("target"):
            raise ProbeError("BMC does not offer power control")
        target = safe_redfish_path(reset["target"])
        choices = RESET_TYPES[action]
        allowed = reset.get("ResetType@Redfish.AllowableValues")
        if isinstance(allowed, list):
            choices = [choice for choice in choices if choice in allowed]
            if not choices:
                raise ProbeError("BMC does not offer that power action")
        self.post_transport(target, {"ResetType": choices[0]})
        return {"action": action, "reset_type": choices[0]}

    def _request(self, path):
        token = base64.b64encode((self.config["user"] + ":" + self.config["password"]).encode()).decode()
        request = urllib.request.Request(
            "https://" + self.config["host"] + path,
            headers={"Accept": "application/json", "Authorization": "Basic " + token},
        )
        context = ssl.create_default_context() if self.config["verify_tls"] else ssl._create_unverified_context()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                             urllib.request.HTTPSHandler(context=context), NoRedirect())
        try:
            with opener.open(request, timeout=5) as response:
                if response.status != 200:
                    raise ProbeError(f"BMC returned HTTP {response.status}", kind="http_error")
                data = response.read(1024 * 1024 + 1)
                if len(data) > 1024 * 1024:
                    raise ProbeError("BMC response is too large", kind="too_large")
        except urllib.error.HTTPError as error:
            raise ProbeError(f"BMC returned HTTP {error.code}", kind="http_error") from error
        return json.loads(data)

    def get(self, path):
        path = safe_redfish_path(path)
        if self.reads_log is not None:
            self.reads_log.append(path)
        result = self.transport(path)
        if not isinstance(result, dict):
            raise ProbeError("BMC returned a non-object resource", kind="invalid_resource")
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

    def members(self, parent, key, limit=64, annotate_path=False):
        link = parent.get(key) if isinstance(parent, dict) else None
        if not isinstance(link, dict) or not link.get("@odata.id"):
            return []
        collection = self.get(link["@odata.id"])
        entries = collection.get("Members")
        if not isinstance(entries, list):
            raise ProbeError("BMC returned an invalid collection", kind="invalid_collection")
        resources = []
        for entry in entries[:limit]:
            if isinstance(entry, dict) and entry.get("@odata.id"):
                try:
                    resource = self.get(entry["@odata.id"])
                    if annotate_path and isinstance(resource, dict):
                        resource = {**resource, "_kvm_resource_path": entry["@odata.id"]}
                    resources.append(resource)
                except ProbeError:
                    continue  # one broken member does not blind the rest of the collection
        return resources

    def try_member(self, parent, key):
        """first_member for telemetry: a resource the BMC answers badly (missing collection,
        redirect, non-local reference) degrades to absent rather than blinding the rest.
        Only transport failures propagate, so a dying BMC still fails the whole snapshot."""
        try:
            return self.first_member(parent, key)
        except ProbeError:
            return None

    def try_members(self, parent, key, limit=64, annotate_path=False):
        """members() with the same degradation: a broken collection contributes nothing."""
        try:
            return self.members(parent, key, limit, annotate_path=annotate_path)
        except ProbeError:
            return []

    def sensor_resources(self, chassis):
        """(Chassis/Sensors members, how many were past the bound), degrading like try_members."""
        link = chassis.get("Sensors") if isinstance(chassis, dict) else None
        if not isinstance(link, dict) or not link.get("@odata.id"):
            return [], 0
        try:
            entries = self.get(link["@odata.id"]).get("Members")
        except ProbeError:
            return [], 0
        if not isinstance(entries, list):
            return [], 0
        bound = MAX_CONTROL_SENSORS + MAX_OTHER_SENSORS
        resources, other = [], 0
        for entry in entries[:bound]:
            path = entry.get("@odata.id") if isinstance(entry, dict) else None
            if not path or path in self.skipped_sensors:
                continue
            try:
                resource = self.get(path)
            except ProbeError:
                continue
            unit = self.short_string(resource.get("ReadingUnits"), 32)
            kind = resource.get("ReadingType")
            if kind not in ("Temperature", "Rotational") and \
                    not steers_fans({"name": self.short_string(resource.get("Name")), "unit": unit}):
                other += 1
                if other > MAX_OTHER_SENSORS:
                    self.skipped_sensors.add(path)
                    continue
            resources.append(resource)
        return resources, max(0, len(entries) - bound)

    @staticmethod
    def health(value):
        value = value.get("Health") if isinstance(value, dict) else None
        return {"OK": "ok", "Warning": "warn", "Critical": "crit"}.get(value, "unknown") if isinstance(value, str) else "unknown"

    @staticmethod
    def sensor_state(value):
        state = value.get("State") if isinstance(value, dict) else None
        return "absent" if isinstance(state, str) and state.strip().lower() == "absent" else None

    @staticmethod
    def short_string(value, limit=256):
        return value[:limit] if isinstance(value, str) else None

    @staticmethod
    def number(value):
        if (isinstance(value, bool) or not isinstance(value, (int, float)) or
                abs(value) > 1e12 or (isinstance(value, float) and not math.isfinite(value))):
            return None
        return value

    @classmethod
    def sensor_locator(cls, item):
        """Use only an explicitly named DIMM resource, never a generic Memory context."""
        related = item.get("RelatedItem")
        if isinstance(related, dict):
            related = [related]
        if isinstance(related, list):
            for link in related[:16]:
                uri = link.get("@odata.id") if isinstance(link, dict) else None
                if not isinstance(uri, str) or not re.fullmatch(r"/redfish/v1/[A-Za-z0-9_./-]{1,256}", uri):
                    continue
                if "//" in uri or ".." in uri.split("/"):
                    continue
                if "/Memory/" not in uri:
                    continue
                locator = uri.rsplit("/", 1)[-1]
                if re.search(r"(?:^|[^A-Za-z0-9])DIMM[_-]?[A-Za-z]+[0-9]+(?:$|[^A-Za-z0-9])", locator, re.I):
                    return locator[:64]
        return cls.short_string(item.get("PhysicalContext"), 64)

    def thermal_sensors(self, chassis):
        """Older BMCs (Supermicro X10/X11 among them) publish Chassis/Thermal instead of Sensors."""
        link = chassis.get("Thermal") if isinstance(chassis, dict) else None
        if not isinstance(link, dict) or not link.get("@odata.id"):
            return []
        try:
            thermal = self.get(link["@odata.id"])
        except ProbeError:
            return []  # a broken Thermal resource means no thermal sensors, not blind telemetry
        sensors = []
        for index, item in enumerate(thermal.get("Temperatures") or []):
            if not isinstance(item, dict):
                continue
            entry = {
                "id": self.short_string(item.get("MemberId")) or f"temp{index}",
                "name": self.short_string(item.get("Name")),
                "value": self.number(item.get("ReadingCelsius")),
                "unit": "Cel",
                "status": self.health(item.get("Status")),
                "locator": self.sensor_locator(item),
            }
            critical = self.number(item.get("UpperThresholdCritical"))
            if critical is not None:
                entry["upper_critical"] = critical
            if self.sensor_state(item.get("Status")) == "absent":
                entry["state"] = "absent"
            sensors.append(entry)
        for index, item in enumerate(thermal.get("Fans") or []):
            if not isinstance(item, dict):
                continue
            entry = {
                "id": self.short_string(item.get("MemberId")) or f"fan{index}",
                "name": self.short_string(item.get("Name") or item.get("FanName")),
                "value": self.number(item.get("Reading")),
                "unit": self.short_string(item.get("ReadingUnits"), 32) or "RPM",
                "status": self.health(item.get("Status")),
                "locator": self.sensor_locator(item),
            }
            if self.sensor_state(item.get("Status")) == "absent":
                entry["state"] = "absent"
            sensors.append(entry)
        return sensors

    def snapshot(self):
        """Normalized telemetry. A BMC that answers but serves broken or missing resources
        degrades piece by piece — absent fields, empty lists — because partial telemetry
        beats none and the fan controller already treats a vanished sensor as failed.
        A BMC that stops answering at all raises, and the cache goes stale instead."""
        root = self.get("/redfish/v1/")
        system = self.try_member(root, "Systems")
        chassis = self.try_member(root, "Chassis")
        manager = self.try_member(root, "Managers")
        sensors = []
        resources, unread = self.sensor_resources(chassis)
        for item in resources:
            entry = {
                "id": self.short_string(item.get("Id")),
                "name": self.short_string(item.get("Name")),
                "value": self.number(item.get("Reading")),
                "unit": self.short_string(item.get("ReadingUnits"), 32),
                "status": self.health(item.get("Status")),
                "locator": self.sensor_locator(item),
            }
            limits = item.get("Thresholds")
            critical = limits.get("UpperCritical") if isinstance(limits, dict) else None
            if isinstance(critical, dict) and self.number(critical.get("Reading")) is not None:
                entry["upper_critical"] = critical["Reading"]
            if self.sensor_state(item.get("Status")) == "absent":
                entry["state"] = "absent"
            sensors.append(entry)
        if not sensors:
            sensors = self.thermal_sensors(chassis)
        sensors, dropped = bounded_sensors(sensors)
        dropped += unread
        events = []
        log_indexes = {}
        log_sequence = 0
        for owner in (manager, system, chassis):
            for log in self.try_members(owner, "LogServices", limit=8, annotate_path=True):
                log_sequence += 1
                base_log_name = (self.short_string(log.get("Id"), 64) or self.short_string(log.get("Name"), 64) or
                                 self.short_string(log.get("@odata.id"), 128) or "log")
                canonical = log.get("_kvm_resource_path") if isinstance(log.get("_kvm_resource_path"), str) else f"unlinked-{log_sequence}"
                if canonical not in log_indexes:
                    log_indexes[canonical] = len(log_indexes) + 1
                log_name = f"{base_log_name}#{log_indexes[canonical]}"
                for entry in self.try_members(log, "Entries", limit=50):
                    events.append({
                        "id": self.short_string(entry.get("Id")),
                        "log": log_name,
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
            **({"sensors_dropped": dropped} if dropped else {}),
        }

    def dump_sections(self):
        """Fresh reads for a diagnostic dump: a bounded summary, not a crawl of the whole tree.

        Every section is wrapped so the wrapper's `reads` attribute afterwards lists the
        Redfish resources the section read — even when it failed halfway. power, sensors
        and sel all derive from one normalized telemetry read, so the resource reads
        appear on the section that runs first (power) and the other two list no reads
        of their own. Discovery (probe) is a separate, shallower set of reads.
        """
        reads_log = []

        def tracked(read):
            def armed():
                previous = self.reads_log
                self.reads_log = reads_log
                try:
                    return read()
                finally:
                    self.reads_log = previous
            return tracked_section(reads_log, armed)

        def pick(resource, keys):
            return {key: resource.get(key) for key in keys if key in resource} if resource else None

        def inventory():
            root = self.get("/redfish/v1/")
            # Each top-level member degrades on its own: one missing, redirected or non-local
            # branch costs that branch only, and the degradation is named in the payload.
            degraded = {}

            def member(key, label):
                try:
                    return self.first_member(root, key)
                except ProbeError as error:
                    degraded[label] = getattr(error, "kind", None) or "read_failed"
                    return None

            system = member("Systems", "system")
            chassis = member("Chassis", "chassis")
            manager = member("Managers", "manager")
            result = {
                "service": pick(root, ("RedfishVersion", "UUID", "Vendor", "Product")),
                "system": pick(system, ("Id", "Name", "Manufacturer", "Model", "SKU", "SerialNumber",
                                        "PartNumber", "BiosVersion", "PowerState", "Status",
                                        "ProcessorSummary", "MemorySummary")),
                "chassis": pick(chassis, ("Id", "Name", "ChassisType", "Manufacturer", "Model",
                                          "SerialNumber", "PartNumber", "Status")),
                "manager": pick(manager, ("Id", "Name", "ManagerType", "Model", "FirmwareVersion",
                                          "Status")),
            }
            if degraded:
                result["degraded"] = degraded
            return result

        snapshot = {}

        def telemetry(key):
            if not snapshot:
                snapshot.update(self.snapshot())
            return snapshot.get(key)

        return [("inventory", tracked(inventory)),
                ("power", tracked(lambda: telemetry("power"))),
                ("sensors", tracked(lambda: telemetry("sensors"))),
                ("sel", tracked(lambda: {"events": telemetry("events")}))]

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
                if config["prefer"] == "ipmi":
                    from ipmi_client import IpmiClient
                    client = IpmiClient(config)
                else:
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
