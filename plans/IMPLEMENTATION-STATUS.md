# Implementation status and integration order

Reviewed 2026-11-15 against `SEMESTER-MVP.md`, the alternate dashboard plan, and all remote branch tips. This is a code and documentation inventory, not a claim of hardware acceptance. `main` remains the original prototype; feature branches have not been merged into it.

| MVP | Code status | Remaining evidence or work |
|---|---|---|
| M1 TLS, login, audit, `/control` auth | Implemented on `integration/semester-mvp` through auth, Caddy, and upload integration. | Run on a Pi with trusted TLS, verify WHEP and all mutation paths through the proxy. |
| M2 GPIO reset, LED state, CMOS interlock | Implemented on `feature/3-gpio-bios-control` and included in integration. | Confirm actual pinout, electrical isolation, LED polarity, and powered-on CMOS rejection on target hardware. |
| M3 PXE/iPXE and boot catalog | Implemented on `feature/netboot-image-sources`; hardening and iPXE script entries are on `codex/netboot-hardening` and `codex/ipxe-script-catalog`. | Integrate with secure server and decide how firmware reaches public boot assets on the isolated NIC while management APIs remain authenticated. Verify DHCP isolation and BIOS/UEFI boots. |
| M4 Alpine rescue and NFS work storage | Standalone builder, package staging, NFS config, and test tooling on `feature/alpine-rescue-nfs`. | Deploy on Pi, boot real target, verify NFS marker after reboot; connect its script to M3 catalog. NVMe backing depends on hardware. |
| M5 Dashboard | Existing console/media UI; netboot UI on its branch; activity history and session controls added on `codex/audit-dashboard`. | Vite/TypeScript dashboard shell, Control/Boot/Media tabs, unified capability handling, and full operator workflow remain. |
| M6 BMC power, sensors, SEL | No adapter found on current branches. | Probe the actual server BMC first; implement a sidecar and normalized APIs only if present, otherwise report `bmc:false`. |
| M7 Triage agent and supervised playbook | Plans only. | Build observations after reliable snapshot/telemetry, one non-destructive test/playbook, takeover and approval flow. |
| M8 Evaluation | Plans define metrics; no hardware run data found. | Inject two faults, measure time to recovery and first-test correctness, retain reproducible evidence. |

The alternate dashboard plan also calls for inventory, monitoring, clock diagnostics, JTAG feasibility, maintenance findings, and reports. These are not present as integrated features. Clock and JTAG need a specific target/probe capability matrix and API contract before implementation. The VGA PCB branches are hardware design work and do not satisfy the management dashboard or BMC items.

## Integration sequence

1. Finish secure management UI on `integration/semester-mvp` while preserving video, HID, USB media, and audit behavior.
2. Define the boot-network HTTP boundary: anonymous firmware GETs for menu/assets only on the isolated interface; authenticated catalog selection/import/delete on the management interface. Add tests that reject anonymous management requests and allow firmware asset requests from the boot listener.
3. Integrate the netboot catalog with auth/audit/upload handling. Keep upload receive limits bounded and avoid reintroducing the earlier in-memory USB upload implementation.
4. Register the Alpine `boot.ipxe` script after its bundle is deployed. Verify target boot and NFS persistence before marking M4 complete.
5. Probe BMC and other hardware capabilities, then implement only supported adapters. Agent and evaluation work follows trusted observations and direct operator controls.

Directly merging netboot into `integration/semester-mvp` currently conflicts in the installer, Makefile, HTTP server, and frontend. The two branches also disagree on listener/auth assumptions, so resolving text conflicts alone does not produce a working PXE path.
