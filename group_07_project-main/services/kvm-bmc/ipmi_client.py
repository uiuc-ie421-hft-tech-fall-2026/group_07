"""Adapt the shared MCP IPMI driver to the sidecar's normalized telemetry."""

from pathlib import Path
import re
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "kvm-mcp"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import detect  # noqa: E402
import ipmi  # noqa: E402
import targets  # noqa: E402
from fans import bounded_sensors  # noqa: E402


POWER = {"on": "on", "off": "soft", "force_off": "off", "cycle": "cycle", "reset": "reset"}
# Each poll reads the SDR (`sdr elist`: quick, no thresholds). The slow `sensor` listing that carries
# the upper critical thresholds (20-60 s on an X9) runs at the second poll (the first shows telemetry
# quickly) and then this seldom, so the fan controller can keep its limits under the BMC's own; a
# failed read is tried again sooner.
THRESHOLDS_S = 3600
THRESHOLDS_RETRY_S = 600


def sel_time(item):
    """(ts, time_note) for one `sel elist` row. A dated row becomes the BMC's clock time, written like the
    Redfish events' Created but without a zone (IPMI does not say which). A Pre-Init row was logged before
    the BMC's clock was set: it only counts seconds since the BMC started, so it has no date."""
    date = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", str(item.get("date") or "").strip())
    clock = str(item.get("time") or "").strip()
    if date and re.fullmatch(r"\d{2}:\d{2}:\d{2}", clock):
        month, day, year = date.groups()
        return f"{year}-{month}-{day}T{clock}", None
    if str(item.get("date") or "").strip().lower() == "pre-init":
        return None, "logged before the BMC clock was set"
    return None, None


class IpmiClient:
    def __init__(self, config, driver=None):
        self.config = config
        if driver is None:
            target = targets.make_target("sidecar", {
                "host": config["host"], "user": config["user"], "password": config["password"],
                "driver": config.get("ipmi_driver", "ipmi"), "access": "read", "redfish": "off"})
            driver = detect.make_driver(target)
        self.driver = driver
        self.cached_events = None
        self.events_at = 0.0
        self.cached_info = None
        self.critical = {}          # sensor name -> upper critical threshold, from the slow listing
        self.thresholds_at = None
        self.thresholds_ok = False
        self.polls = 0

    def thresholds(self):
        """Refresh the upper critical thresholds when due. Never fails the poll."""
        now = time.monotonic()
        self.polls += 1
        wait = THRESHOLDS_S if self.thresholds_ok else THRESHOLDS_RETRY_S
        if self.polls < 2 or self.thresholds_at is not None and now - self.thresholds_at < wait:
            return self.critical
        self.thresholds_at = now
        try:
            listed = self.driver.sensors(thresholds=True)
        except ipmi.IpmiError:
            self.thresholds_ok = False
            return self.critical
        critical = {}
        for item in listed:
            limits = item.get("thresholds") if isinstance(item, dict) else None
            value = limits.get("upper_critical") if isinstance(limits, dict) else None
            if isinstance(value, (int, float)) and not isinstance(value, bool) and isinstance(item.get("name"), str):
                critical[item["name"]] = value
        self.critical, self.thresholds_ok = critical, True
        return critical

    def snapshot(self):
        try:
            power = self.driver.power_state()
            raw_sensors = self.driver.sensors(thresholds=False, max_age=30)
            now = time.monotonic()
            if self.cached_events is None or now - self.events_at >= 60:
                self.cached_events = self.driver.event_log(last=100)
                self.events_at = now
            if self.cached_info is None:
                self.cached_info = self.driver.bmc_info()
            event_log = self.cached_events
            info = self.cached_info
        except ipmi.IpmiError as error:
            from probe import ProbeError
            raise ProbeError("IPMI telemetry unavailable") from error
        critical = self.thresholds()
        sensors = []
        seen = {}       # name -> how many sensors so far have it
        for item in raw_sensors:
            if not isinstance(item, dict):
                continue
            name = item.get("name") or "sensor"
            seen[name] = count = seen.get(name, 0) + 1
            # Not the row number: `sensor` lists records that `sdr elist full` leaves out.
            result = {"id": f"ipmi-{name}" if count == 1 else f"ipmi-{name}#{count}", "name": name, "value": item.get("value"),
                      "unit": item.get("unit"), "status": item.get("status", "unknown"),
                      "locator": None}
            threshold = item.get("thresholds")
            if isinstance(threshold, dict) and threshold.get("upper_critical") is not None:
                result["upper_critical"] = threshold["upper_critical"]
            elif name in critical:
                result["upper_critical"] = critical[name]
            sensors.append(result)
        sensors, dropped = bounded_sensors(sensors)
        events = []
        for item in (event_log.get("events") or [])[:100]:
            if not isinstance(item, dict):
                continue
            message = " ".join(str(item.get(key) or "") for key in ("sensor", "event", "detail")).strip()
            ts, note = sel_time(item)
            event = {"id": item.get("id"), "ts": ts, "severity": "unknown", "message": message[:512]}
            if note:
                event["time_note"] = note
            events.append(event)
        return {"reachable": True, "protocol": "ipmi",
                "power": {"state": power if power in ("on", "off") else "unknown", "source": "bmc"},
                "firmwareVersion": info.get("firmware"), "sensors": sensors, "events": events,
                **({"sensors_dropped": dropped} if dropped else {})}

    def probe(self):
        data = self.snapshot()
        return {"reachable": True, "protocol": "ipmi", "power": data["power"],
                "firmwareVersion": data["firmwareVersion"],
                "capabilities": {"power": True, "sensors": bool(data["sensors"]),
                                 "events": bool(data["events"])}}

    def dump_sections(self):
        """Fresh reads for a diagnostic dump, cheapest first. No users, LAN settings or secrets.

        Every section wrapper remembers in its `reads` attribute which driver operations
        the section caused, so the dump can say where each section came from."""
        from probe import tracked_section
        reads_log = []

        def tracked(operation, read):
            def labeled():
                reads_log.append(operation)
                return read()
            return tracked_section(reads_log, labeled)

        def inventory():
            found = self.driver.inventory()
            return {"bmc": found.get("bmc"), "fru": found.get("fru")}

        def sel():
            log = self.driver.event_log(last=256)
            summary = {key: log.get(key) for key in ("entries", "percent_used", "overflow", "last_add_time")}
            return {**summary, "events": (log.get("events") or [])[:256]}

        return [("power", tracked("power_state", self.driver.power_state)),
                ("chassis", tracked("chassis_status", getattr(self.driver, "chassis_status", lambda: None))),
                ("inventory", tracked("inventory", inventory)),
                ("sensors", tracked("sensors(thresholds)", lambda: self.driver.sensors(thresholds=True)[:128])),
                ("sel", tracked("event_log(last=256)", sel))]

    def power_action(self, action):
        from probe import ProbeError
        if action not in POWER:
            raise ProbeError("unsupported power action")
        try:
            result = self.driver.power(POWER[action])
        except ipmi.IpmiError as error:
            raise ProbeError("IPMI power action failed") from error
        return {"action": action, "ipmi_action": POWER[action], "power_before": result.get("power_before")}
