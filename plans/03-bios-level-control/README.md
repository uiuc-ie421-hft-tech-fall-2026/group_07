# Feature 3 — BIOS-Level Control

**Science hook:** GPIO pulses change electrical machine state and need verified polarity and interlocks; see the [datacenter science primer](../../group_07_project-main/docs/datacenter-science.md).

> **Platform note (2026-11-16):** written for a single Raspberry Pi 4. The platform is now an Orange Pi 4 Pro hub with a Raspberry Pi 3B+ capture node and a Pico input emulator; see [ARCHITECTURE.md](../ARCHITECTURE.md) and [BOM-AND-PORTS.md](../BOM-AND-PORTS.md). Which board drives the pins is an open decision, and `pinctrl` is specific to Raspberry Pi.

**Proposal goal:** Opto-isolated GPIO for power, reset, and CMOS-clear; read power LED for state confirmation; software interlock so CMOS clear only while off. Stretch: drive bay power or firmware-level drive disable.

**Baseline:** Only `POWER_PIN=17` short-press via `pinctrl` in `main.cpp` (`/api/power`). No reset, no CMOS, no input sense, no opto-isolation docs in-repo.

## Sub-plans

| Doc | Scope |
|---|---|
| [01-gpio-reset-cmos-sense.md](01-gpio-reset-cmos-sense.md) | Pinout expansion, reset, CMOS clear + interlock, LED sense |
| [02-drive-control-stretch.md](02-drive-control-stretch.md) | Stretch goal: bay power / firmware disable |

## Success criteria

- [ ] Remote reset pulse (equivalent to front-panel reset)
- [ ] CMOS clear only when power LED indicates off (interlock enforced in software + documented hardware)
- [ ] Power state from LED sense exposed as `GET /api/power/state` when BMC unavailable
- [ ] Opto-isolated wiring documented with pin map in `config/gpio_pinout.conf`
- [ ] All actions audit-logged (Feature 4)

## Dependencies

- Opto-isolator board / MOSFET circuit between Pi GPIO and ATX headers
- Feature 4 for destructive-action confirmation UX
- Agent (Feature 5) must treat CMOS clear as **approval-required**
