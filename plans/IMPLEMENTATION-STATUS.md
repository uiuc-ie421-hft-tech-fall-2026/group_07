# Implementation status and integration order

Reviewed 2026-11-15 against `SEMESTER-MVP.md`, the alternate dashboard plan, and all remote branch tips. This is a code and documentation inventory, not a claim of hardware acceptance. `main` remains the original prototype; feature branches have not been merged into it.

| MVP | Code status | Remaining evidence or work |
|---|---|---|
| M1 TLS, login, audit, `/control` auth | Implemented on `integration/semester-mvp` through auth, Caddy, and upload integration. | Run on a Pi with trusted TLS, verify WHEP and all mutation paths through the proxy. |
| M2 GPIO reset, LED state, CMOS interlock | Implemented on `feature/3-gpio-bios-control` and included in integration. | Confirm actual pinout, electrical isolation, LED polarity, and powered-on CMOS rejection on target hardware. |
| M3 PXE/iPXE and boot catalog | Authenticated catalog, isolated firmware asset listener, root-only service control helper, asynchronous `PATCH /api/netboot`, and operator toggle UI integrated on `codex/semester-platform`. | Verify service toggling, DHCP isolation, and BIOS/UEFI boots on target hardware. |
| M4 Alpine rescue and NFS work storage | Builder, NFS tooling, iPXE chain entry, asset serving, and a preparation-status API integrated. | Deploy bundle and NFS export on Pi, boot real target, verify marker after reboot. NVMe backing depends on hardware. |
| M5 Dashboard | Existing console/media/boot UI, activity history, session controls, video frame status, report download, and Control/Boot/Media/Inventory/Activity navigation integrated. A Monitoring tab appears when BMC is explicitly verified. | Vite/TypeScript dashboard shell, broader capability handling, and full operator workflow remain. |
| M6 BMC power, sensors, SEL | A read-only Redfish probe, optional loopback telemetry-cache sidecar, authenticated proxy, and capability-gated Monitoring view exist; no target BMC has been probed. | Run the probe against the actual server, retain sanitized fixtures, then add supported power actions. Until verified, keep `KVM_BMC_VERIFIED=0` and report `bmc:false`. |
| M7 Triage agent and supervised playbook | A deterministic read-only recommendation prototype exists. The capture path publishes an atomic still image and an authenticated endpoint rejects stale images. A live read-only observation endpoint combines GPIO power LED state and video heartbeat. | Connect BMC and memory telemetry, build image interpretation, one non-destructive test/playbook, session state, takeover, and approval flow. |
| M8 Evaluation | A validated run-record scorer calculates TTR and agent first-test correctness; no hardware run data found. | Inject two faults on target hardware, review expected tests, measure recovery, and retain reproducible evidence. |

The alternate dashboard plan also calls for inventory, monitoring, clock diagnostics, JTAG feasibility, maintenance findings, and reports. Rescue EDAC and DMI collectors can emit read-only snapshots, a PTP sysfs probe lists visible clock devices, and a Pi USB allowlist probe detects unverified JTAG adapter candidates. An operator can review and import DMI inventory or record a memory finding; an authenticated JSON report exports these records with recent audit events. There is no automatic collector-to-API bridge, boot-net inventory ingestion, BMC/SMBIOS merge, component map, diagnostic runner, offset/drift measurement, or verified JTAG operation. Clock and JTAG still need a target/probe capability matrix and API contracts. The VGA PCB branches are hardware design work and do not satisfy the management dashboard or BMC items.

## Integration sequence

1. Deploy `codex/semester-platform` on the Pi and verify TLS, control, GPIO, DHCP isolation, BIOS/UEFI boot, and USB media on the target.
2. Build and deploy the pinned Alpine bundle; register its `meta.json` boot URL, boot the target, then verify an NFS marker after reboot. Record hardware evidence before marking M3/M4 complete.
3. Finish the dashboard shell, capability-driven panels, and remaining boot/NFS status APIs against the authenticated backend.
4. Probe BMC and other hardware capabilities, then implement only supported adapters. Agent and evaluation work follows trusted observations and direct operator controls.
