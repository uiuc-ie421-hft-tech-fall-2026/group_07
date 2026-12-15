"""Adapt the shared MCP IPMI driver to the sidecar's normalized telemetry."""

from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "kvm-mcp"))
import detect  # noqa: E402
import ipmi  # noqa: E402
import targets  # noqa: E402


POWER = {"on": "on", "off": "soft", "force_off": "off", "cycle": "cycle", "reset": "reset"}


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
        sensors = []
        for index, item in enumerate(raw_sensors[:64]):
            if not isinstance(item, dict):
                continue
            name = item.get("name") or f"sensor{index}"
            result = {"id": f"ipmi-{index}", "name": name, "value": item.get("value"),
                      "unit": item.get("unit"), "status": item.get("status", "unknown"),
                      "locator": None}
            threshold = item.get("thresholds")
            if isinstance(threshold, dict) and threshold.get("upper_critical") is not None:
                result["upper_critical"] = threshold["upper_critical"]
            sensors.append(result)
        events = []
        for item in (event_log.get("events") or [])[:100]:
            if not isinstance(item, dict):
                continue
            message = " ".join(str(item.get(key) or "") for key in ("sensor", "event", "detail")).strip()
            events.append({"id": item.get("id"), "ts": None, "severity": "unknown", "message": message[:512]})
        return {"reachable": True, "protocol": "ipmi",
                "power": {"state": power if power in ("on", "off") else "unknown", "source": "bmc"},
                "firmwareVersion": info.get("firmware"), "sensors": sensors, "events": events}

    def probe(self):
        data = self.snapshot()
        return {"reachable": True, "protocol": "ipmi", "power": data["power"],
                "firmwareVersion": data["firmwareVersion"],
                "capabilities": {"power": True, "sensors": bool(data["sensors"]),
                                 "events": bool(data["events"])}}

    def dump_sections(self):
        """Fresh reads for a diagnostic dump, cheapest first. No users, LAN settings or secrets."""
        def inventory():
            found = self.driver.inventory()
            return {"bmc": found.get("bmc"), "fru": found.get("fru")}

        def sel():
            log = self.driver.event_log(last=256)
            summary = {key: log.get(key) for key in ("entries", "percent_used", "overflow", "last_add_time")}
            return {**summary, "events": (log.get("events") or [])[:256]}

        return [("power", self.driver.power_state),
                ("chassis", getattr(self.driver, "chassis_status", lambda: None)),
                ("inventory", inventory),
                ("sensors", lambda: self.driver.sensors(thresholds=True)[:128]),
                ("sel", sel)]

    def power_action(self, action):
        from probe import ProbeError
        if action not in POWER:
            raise ProbeError("unsupported power action")
        try:
            result = self.driver.power(POWER[action])
        except ipmi.IpmiError as error:
            raise ProbeError("IPMI power action failed") from error
        return {"action": action, "ipmi_action": POWER[action], "power_before": result.get("power_before")}
