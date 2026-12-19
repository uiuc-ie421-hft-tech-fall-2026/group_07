# JTAG feasibility inventory

After selecting a target-specific USB JTAG adapter, copy [`config/jtag-probes.json.example`](../config/jtag-probes.json.example) to a private local allowlist and enter its reviewed vendor/product IDs. Run `python3 scripts/jtag_probe.py --allowlist PATH` on the hub. [`scripts/jtag_probe.py`](../scripts/jtag_probe.py) reads only `idVendor` and `idProduct` from Linux USB sysfs device directories and reports an allowlisted match as `candidate_unverified` with `verified: false`. A VID/PID match does not prove that the adapter is connected to the target server, that the target exposes a supported JTAG chain, or that any diagnostic command is safe.

The `diagnostic_operations` array is always empty, and no output field represents an attached debug session. This probe never opens a USB device, reads unreviewed descriptor files (such as `manufacturer`, `product`, or `serial`), writes to hardware, or drives JTAG pins.

## Recognized identifiers versus diagnostic capabilities

Probe presence (USB VID/PID observation) and target compatibility are tracked separately. The shipped allowlist recognizes **no** real hardware IDs; `0403:6010` exists solely as a synthetic offline fixture in [`tests/test_jtag_probe.py`](../tests/test_jtag_probe.py) and is not an approved adapter.

| Identifier / case | Source in repo | Allowlist status | Probe presence (USB inventory) | Target compatibility | Diagnostic capability (separate evidence) |
| --- | --- | --- | --- | --- | --- |
| Empty allowlist (`{"probes": []}`) | [`config/jtag-probes.json.example`](../config/jtag-probes.json.example) | Shipped; 0 IDs recognized | `not_configured`, `candidates: []` | None verified | None (`diagnostic_operations: []`) |
| Absent allowlist file (e.g., default `/etc/kvm/jtag-probes.json` missing) | [`scripts/jtag_probe.py`](../scripts/jtag_probe.py) (`load_allowlist`) | File missing | Not run; exits `1` with stderr error and no JSON output | None verified | None (no session implied) |
| Absent probe / missing sysfs directory | Fake test fixture only ([`tests/test_jtag_probe.py`](../tests/test_jtag_probe.py)) | Requires non-empty local allowlist | `not_detected`, `candidates: []` | None verified | None (`diagnostic_operations: []`) |
| `0403:6010` (`"Reviewed adapter"`) | Synthetic offline fixture only ([`tests/test_jtag_probe.py`](../tests/test_jtag_probe.py)) | **Not** in shipped allowlist; unapproved | `candidate_unverified` (`verified: false`) only against fake sysfs | Unverified; no target header, voltage, or chain tested | None (`diagnostic_operations: []`) |
| Unknown / non-allowlisted USB VID/PID | Any ID absent from the local allowlist | Not recognized | Omitted (`not_detected` if no IDs match); extra sysfs descriptors are not read or emitted | None verified | None (`diagnostic_operations: []`) |
| External USB-host debug probe (e.g., CMSIS-DAP) | Research note ([`02-jtag-debug-protocols.md`](../../plans/06-usb-gadget-extensions/02-jtag-debug-protocols.md)) | None selected | No hardware probe observed | Unverified; preferred direction over gadget emulation if revisited | None (`diagnostic_operations: []`) |
| Pi OTG ConfigFS JTAG gadget (R2) | Research notes ([`02-jtag-debug-protocols.md`](../../plans/06-usb-gadget-extensions/02-jtag-debug-protocols.md), [`IMPLEMENTATION.md`](../../plans/06-usb-gadget-extensions/IMPLEMENTATION.md)) | Not applicable (not a host probe) | Not implemented | Unsupported / deferred (ConfigFS cannot usefully emulate CMSIS-DAP on Pi 4) | None |

## R2 defer decision

**R2 (JTAG-as-gadget) remains deferred.** No approved debug interface, physical JTAG adapter, target header/pinout, logic voltage, host toolchain, or verified read-only command exists in the repository. Both the [semester MVP](../../plans/SEMESTER-MVP.md) and the [alternate dashboard plan](../../plans/ALTERNATE-PARALLEL-DASHBOARD-PLAN.md) treat JTAG as conditional on verified hardware support (deferred/parked when unsupported), and the [USB gadget debug research note](../../plans/06-usb-gadget-extensions/02-jtag-debug-protocols.md) recommends hosting an external probe on a USB host port rather than emulating JTAG as a USB gadget.

Before revisiting R2 or adding any entry to `diagnostic_operations`, record:

1. The selected adapter hardware and reviewed VID/PID placed only in a private local allowlist.
2. The target board's debug header/pinout, voltage level, and electrical safety review.
3. The host toolchain and a single verified read-only command with dated target evidence.
4. Contract updates to [`plans/API-CATALOG.md`](../../plans/API-CATALOG.md) and [`plans/ARCHITECTURE.md`](../../plans/ARCHITECTURE.md) as required by the [alternate dashboard plan](../../plans/ALTERNATE-PARALLEL-DASHBOARD-PLAN.md).

## Missing clock and JTAG demonstrations

For the [alternate dashboard plan](../../plans/ALTERNATE-PARALLEL-DASHBOARD-PLAN.md) (dependency order 7–8 and acceptance workflow 4):

- **JTAG demonstration (missing):** No real adapter/target capability matrix, no attached debug session, no captured JTAG logs, no verified read-only diagnostic operation, and no JTAG API contract.
- **Clock / PTP demonstration (missing):** Software discovery (`rescue-work clock`), opt-in import (`kvm-rescue-clock.service`/`.timer`), and read-only APIs (`/api/diagnostics/clock/latest`, `/api/diagnostics/clock/history`, and inclusion in `/api/diagnostics/report`) exist to record visible PTP sysfs devices only (see [`INVENTORY.md`](INVENTORY.md)). No target PTP capability matrix, measured synchronization state, offset/drift measurement, documented synchronization procedure, or dated target demonstration exists yet. An unavailable PTP device must stay distinct from a measured offset of zero.

## Science-primer link check (2026-12-19)

Rechecked [`datacenter-science.md`](datacenter-science.md), [`references.md`](references.md), [`eval-methodology.md`](eval-methodology.md), and the feature-README links pointing to `datacenter-science.md` during OPT05 verification:

- All 7 external bibliography URLs matched identically between `datacenter-science.md` and `references.md` and returned HTTP `200` (`HEAD`).
- All 127 relative links and anchors checked across root `README.md`, `datacenter-science.md`, `references.md`, `eval-methodology.md`, `JTAG-FEASIBILITY.md`, `02-jtag-debug-protocols.md`, and `plans/[0-9][0-9]-*/README.md` (including the links added above) resolved cleanly with no broken links found.
- No edits to `datacenter-science.md` or `references.md` were required.
