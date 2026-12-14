"""Dell PowerEdge BMC driver (iDRAC 7 and 8, generations 12 and 13).

Dell's fan override is an OEM IPMI command, documented by the community and
used widely on R620/R720/R730-class servers:

- 0x30 0x30 0x01 0x00 turns the iDRAC's automatic fan control off (manual),
  0x30 0x30 0x01 0x01 turns it back on.
- 0x30 0x30 0x02 0xff <duty> sets every fan to <duty> percent (0-100).

The iDRAC cannot report which of the two it is in, so the driver reports what this
hub last set. iDRAC 9 firmware 3.30 and later refuses the override; the driver then
reports fan control as unsupported. Everything else is generic IPMI, with Redfish
as the fallback on iDRAC 8 and 9.
"""

from ipmi import IpmiDriver, IpmiError


class DellDriver(IpmiDriver):
    family = "dell"
    description = "Dell iDRAC (fan override on iDRAC 7/8; generic IPMI and Redfish otherwise)"
    # The set_fan_mode vocabulary is shared with Supermicro: standard = iDRAC automatic control,
    # full = manual, so set_fan_duty applies.
    fan_modes = {"standard": 0x01, "full": 0x00}
    fan_zones = (0,)

    def __init__(self, target, runner=None, ipmitool=None, http=None, redfish=None):
        super().__init__(target, runner=runner, ipmitool=ipmitool, http=http, redfish=redfish)
        self.mode = None
        self.duty = None

    def capabilities(self):
        caps = super().capabilities()
        caps.update({"fan_mode": True, "fan_duty": True})
        return caps

    def fan_mode(self):
        return {"mode": self.mode or "unknown", "code": self.fan_modes.get(self.mode), "modes": list(self.fan_modes),
                "note": "the iDRAC cannot report its fan mode; this is the last mode this hub set, if any"}

    def _raw(self, *data):
        try:
            return self.ipmi.raw(0x30, 0x30, *data)
        except IpmiError as error:
            if error.kind in ("unsupported", "invalid"):
                raise IpmiError("this iDRAC refuses the fan override (iDRAC 9 firmware 3.30 and later removed it)",
                                "unsupported", error.detail) from error
            raise

    def set_fan_mode(self, mode):
        if mode not in self.fan_modes:
            raise IpmiError(f"fan mode must be one of {', '.join(self.fan_modes)}", "invalid")
        before = self.mode or "unknown"
        self._raw(0x01, self.fan_modes[mode])
        self.mode = mode
        if mode == "standard":
            self.duty = None
        return {"mode": mode, "mode_before": before}

    def fan_duty(self, zone):
        if zone not in self.fan_zones:
            raise IpmiError("Dell has one fan zone: 0 (all fans)", "invalid")
        return {"zone": zone, "percent": self.duty,
                "note": "the iDRAC cannot report the duty; this is the last value this hub set, if any"}

    def set_fan_duty(self, zone, percent, force_low=False):
        if zone not in self.fan_zones:
            raise IpmiError("Dell has one fan zone: 0 (all fans)", "invalid")
        if not 0 <= percent <= 100:
            raise IpmiError("fan duty must be 0 to 100 percent", "invalid")
        floor = self.target.get("min_fan_duty", 25)
        if percent < floor and not force_low:
            raise IpmiError(f"refusing {percent}% (below this target's min_fan_duty of {floor}%); "
                            "pass force_low to override", "invalid")
        if self.mode != "full":
            raise IpmiError("set the fan mode to full first (this hub has not switched the iDRAC to manual "
                            "fan control), or the iDRAC overrides the duty", "invalid")
        self._raw(0x02, 0xFF, int(percent))
        self.duty = int(percent)
        return {"zone": zone, "percent": int(percent)}
