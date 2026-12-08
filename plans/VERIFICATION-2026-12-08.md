# Plan-wide verification — 2026-12-08

The live observations below were made against the deployed Orange Pi. The code
checks now use `codex/hub-hardware-on-main`, which applies the two hub hardware
commits on top of `origin/main` at `e6f04be`. They have not been redeployed from
this integrated branch. This checks the integrated worktree and the live
Orange Pi 4 Pro at `100.94.42.24` against the [MVP cut line](SEMESTER-MVP.md)
and Feature 1–13 README success criteria. `software tested` means synthetic
fixtures or isolated loopback tests, not target-hardware acceptance. No target
reboot, power action, GPIO pulse, DHCP activation, or target-disk write was performed.
The deployed `/opt/pikvm` tree has tracked HEAD `543dc7c` plus many local
changes and untracked files. Live observations and branch tests are therefore
separate evidence; a branch test does not prove every deployed file matches.

## Platform prerequisites

| ID | Observation | Result |
| --- | --- | --- |
| P1 hub | Caddy, kvm-web, kvm-hub, stream service and BMC bridge run on the Orange Pi; authenticated HTTPS and read-only APIs respond. | Partial: deployment live; capture and netboot paths still absent. |
| P2 capture | `/api/video/health` reports `ok:false`; no capture device or fresh frame observed. | Blocked by capture node/link. |
| P3 Pico input | `/api/agent/observation` reports gadget transport not ready; `/dev/hidg0` absent. Pico firmware has host tests. | Hardware path unverified. |
| P4 front-panel pins | `/api/power/state` is `unknown` from `none`; GPIO configuration is locally modified on the Pi and was not touched. | Wiring, polarity and interlocks unverified on hardware. |
| P5 networks | `end0.10` reaches the X9 BMC at `192.168.50.11`; no `eth1` or boot subnet interface exists. | BMC path live; dedicated boot/capture network incomplete. |

## MVP and feature plans

| Plan | What was verified | Remaining acceptance |
| --- | --- | --- |
| M1 / 4 security | HTTP redirects to HTTPS, signed-in session and read-only audit API work; auth/audit integration tests run in the suite. | Live denial of every mutation and WHEP/control path has not been exercised. 5G/WireGuard failover is absent. |
| M2 / 3 BIOS GPIO | Power/reset/CMOS routes and fake-hardware tests exist. | No live LED state, GPIO wiring, reset pulse or CMOS interlock validation. |
| M3 / 1 network boot | Catalog and netboot APIs respond; both report disabled and zero images. Software tests cover catalog, iPXE, setup and service control. | `ENABLE=0`, configured `eth1` is absent, boot services inactive; no DHCP isolation, BIOS/UEFI boot or image boot acceptance. |
| M4 / 7 rescue/netdisk | Alpine builder and NFS work helper have fixture tests. | No deployed NFS export or rescue bundle, no NVMe/USB SSD, no target boot, persistence or boot-time measurement. |
| M5 / 13 GUI | Signed-in console, rack, tabs, BMC monitoring and audit history render; frontend tests cover controls. | Pi capture and HID parity unverified; CAD/FRU highlight and thermal preview absent. The planned Vite/TypeScript scaffold was not adopted. |
| M6 / 2 and 10 BMC | X9 reachable over `end0.10`; Hub lists power, sensors and SEL. A live browser frame showed the Debian 13 login on 2026-12-08; input was previously observed. Two authenticated bridge sessions stayed open together after the bridge update. | Power mutations, SOL, fan duty, PCIe details, long-run console stability and other vendors unverified. The separate kvm-web BMC sidecar returns 503 and its capability flag is false. |
| M7 / 5 and 11 agent | Read-only observation and deterministic first-test rules exist; hosted agent and approval flow have fixture tests. | No image classifier, end-to-end supervised playbook, BIOS optimization or measured autonomous resolution. Fleet summary currently reports an upstream model API 400, so live agent summary is not accepted. |
| M8 evaluation | Run-record scorer and synthetic tests exist. | No two injected-fault hardware runs or measured TTR/first-test accuracy. |
| 6 USB gadget extensions | JTAG allowlist probe and Pico firmware exist. | No NCM firmware enumeration, cable-free PXE, composite gadget acceptance or verified JTAG operation. |
| 8 memory diagnostics | EDAC and DMI rescue collectors, reviewed inventory import, memory finding forms and report API have software coverage. | Live inventory is empty; no target EDAC snapshot, memtest-to-slot workflow, CAD highlight or sparing/map-out validation. |
| 9 telemetry/thermal/CAD | X9 chassis sensors are visible in the Hub. | Per-DIMM sensors, FRU map, thermal camera and Android IR path absent or unverified. |
| 12 datacenter science | Topics outline exists. | Cited primer, bibliography, feature-to-phenomenon map and eval interpretation notes absent. |

## Stretch and research cut line

| Item | Current evidence |
| --- | --- |
| D1 BMC preferred path | Read-only X9 monitoring and iKVM work; power/virtual media acceptance remains. |
| D2 notifications | The updated main includes a hub monitor and notification service with software tests; delivery to people has not been verified live. |
| D3 routine autonomy | Approval machinery exists in tests; no live unattended reversible playbook accepted. |
| D4 fan policy | The updated main includes adaptive fan control and failsafe logic with software tests; no live tuning or thermal protection acceptance. |
| S1/S9 USB NCM and extra gadgets | Planned only on this platform; no target enumeration. |
| S2 Redfish/fans | Probe and driver code tested with fakes; X9 uses IPMI/ATEN live. |
| S3/S4 CAD and thermal preview | Not implemented in the live console. |
| S5 5G/WireGuard | No live failover evidence. |
| S6 VLM / S7 BIOS optimizer | Not implemented end to end. |
| S8 rack map | A navigable rack view is live. |
| R1 chip sparing / R2 JTAG / R3 Android IR | Research notes or probes exist; no supported hardware operation verified. |
| R4 science primer | Outline only; cited deliverable remains. |

## Netboot decision

Keep netboot disabled until a dedicated boot interface or isolated VLAN and
target port are identified. The current `eth1` setting cannot work on this
Orange Pi. The next safe steps are to select the interface, check DHCP scope
isolation, deploy one rescue image and NFS/SSD backing if required, then run a
target PXE/UEFI acceptance test with an operator present. None of those hardware
acceptance steps was inferred from the software tests.

## Software and live checks

- The new bridge configuration/readiness tests pass, as does the full 29-test
  hub gateway suite on Linux. The live bridge readiness probe returned 200 and
  two authenticated WebSocket clients completed handshakes and remained open.
- The live agent API initially returned 500 because the dirty deployed Hub API
  expected an `AgentHost.memory` object absent from its agent module. A live
  compatibility patch restored that endpoint to 200. The updated main has the
  agent memory module and matching host initialization; the integrated branch
  carries these through, but its clean deployment is not yet verified.
- The full repository `make test STRESS_MIB=64 NODE=node.exe` gate passed in
  WSL Ubuntu on the earlier hub-hardware branch. The UI stage reported 52
  passing tests. On the new main integration, the four BMC video tests, 44 hub
  gateway tests, 15 monitor tests, 25 fan tests, and shell syntax checks pass.
  The release deployment suite passes all seven cases under Ubuntu 22.04 WSL.
  An earlier run used the default Docker Desktop WSL distro, whose BusyBox
  `diff` rejects the script's GNU `--exclude` option; that made every service
  appear changed and caused the reported restart failures. The full
  updated-main aggregate gate has not yet been rerun under Ubuntu.
