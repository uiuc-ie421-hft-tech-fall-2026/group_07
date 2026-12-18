# X10 live verification — 2026-12-18

Issue [#4](https://github.com/ShadoHax/ie421fa26/issues/4). These checks were made through
the hub's deployed product code on release `bbb5278cef67`. They are read-only evidence;
they do not complete the issue's mutation or reboot acceptance checks.

| Path | Observation | Degree |
|---|---|---|
| `kvm-mcp` `get_fan_status` → X10 | Mode `optimal` read; zone duties 44% and 50%; populated FAN2 and FAN6 readings. | Live readback only. Mode and duty writes untested. |
| `kvm-mcp` `virtual_media_status` → X10 | ATEN web-CGI reported a mounted CD image and an inserted device. | Live status read. No hub-driven mount/eject performed here. |
| `kvm-mcp` `console_screenshot` → X10 | Returned a 17,245-byte PNG from the BMC preview. | Live screenshot capture. Browser video, input, and Wake untested. |
| `kvm-bmc-video` `/bmc-video-servers` and `/bmc-video-ready?server=x10` | X10 listed with control access; readiness returned HTTP 200. | Live bridge readiness only, not an opened browser session. |
| `kvm-mcp` `get_boot_device` → X10 | No active boot override; next-boot-only legacy flags reported. | Live boot-setting read. No image boot or persistence test. |

The hub's BMC sidecar was active and reachable but targets the other server; it is not
evidence of X10 fan control. The standalone `kvm-fancontrol` unit was absent on this
release. X10 fan data above came from `kvm-mcp` and the X10 BMC directly.

## Still required for issue #4

1. Set and read back a safe X10 fan mode; test zone duty only after checking the thermal
   policy and current temperatures. Restore the previous mode and duty.
2. Open the X10 browser console and verify moving video, benign input, and Wake behavior.
3. Use the hub UI to mount an approved image and boot the X10 into it; verify the visible
   result and the intended next-boot override.
4. Check reboot persistence against the issue's intended behavior.

Per `AGENTS.md`, fan experiments on the production hub and every X10 power, reboot, or
virtual-media state change need the required live-system approval. This record makes no
claim that those steps passed.
