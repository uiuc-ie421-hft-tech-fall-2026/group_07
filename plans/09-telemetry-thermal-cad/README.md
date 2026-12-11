# Feature 9 — Fine Telemetry, Thermal Camera & CAD UI

**Science hook:** Chassis temperature and local DIMM heat are different observations; see the [datacenter science primer](../../group_05_project-main/docs/datacenter-science.md).

**Ideas:**
- Tighter granularity than chassis inlet temp — e.g. **temperature of every memory DIMM**
- **CAD / diagram of the machine** with the DIMM (or FRU) that needs swap highlighted in red
- **USB thermal camera** aimed at the chassis/board for independent visual heat evidence
- Stretch: **Android emulator** + manufacturer IR app, with the USB thermal camera fed into the emulator

## Sub-plans

| Doc | Scope |
|---|---|
| [01-per-dimm-sensors.md](01-per-dimm-sensors.md) | Per-DIMM / per-CPU fine sensors via Redfish/IPMI |
| [02-cad-fru-highlight.md](02-cad-fru-highlight.md) | Board diagram UI + red highlight from diagnostics |
| [03-thermal-camera.md](03-thermal-camera.md) | USB thermal camera on Pi; stream to dashboard |
| [04-android-ir-emulator-stretch.md](04-android-ir-emulator-stretch.md) | Emulator + vendor IR app + USB passthrough |

## Success criteria

- [ ] Dashboard lists per-DIMM temps when BMC exposes them
- [ ] SVG/CAD view highlights failing slot from MemoryFinding
- [ ] Thermal camera preview available in UI (even if low FPS)
- [ ] Stretch path researched; ship only if camera needs Android stack
