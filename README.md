# Out-of-Band Server Recovery Hub · IE 421 Group 7

When a server hangs or will not boot, SSH and monitoring disappear together, and someone usually has to drive to the rack. This project gives an operator, or a supervised AI agent, several independent ways back in from a browser:

- **The server's BMC.** Power, sensors, event logs, fans, console and virtual media over Redfish and IPMI.
- **Network boot.** A PXE/iPXE catalog and an Alpine rescue system that runs entirely from RAM.
- **The hub's own KVM.** A Raspberry Pi capture node for video and a Pico for keyboard and mouse.

Everything sits behind one HTTPS front door with roles, per-server authorization and an audit log. A recovery counts as done only after a fresh, independent check.

**[Read the project writeup →](plans/PROJECT-WRITEUP.md)**

![Which recovery path still works for each kind of failure](plans/figures/recovery-paths.png)

## Results at a glance

- **Supermicro X9.** Power control, serial console, live sensors and event log, plus four network boots: Debian installer, Ubuntu installer (2.9 GB in about 40 s) and the RAM rescue image.
- **Supermicro X10.** The hub swapped virtual media, armed a one-time boot, reset the server, confirmed the test image from a fresh screenshot, then restored the original state.
- **Still open.** Hardware keyboard input on a real target, front-panel pin wiring, persistent rescue storage, and timed operator-versus-agent trials.

Details, charts and evidence links are in the [writeup](plans/PROJECT-WRITEUP.md#6-results).

![Operator interface: fleet dashboard, 3D rack and per-server console](plans/figures/operator-interface.png)

## Try it

**Virtual lab (no hardware).** Runs the real hub software beside four fake BMCs. From `group_07_project-main/`:

```sh
docker compose -f lab/compose.yaml up --build
```

Open `http://localhost:8080` and sign in with the account in the [lab instructions](group_07_project-main/lab/README.md). Stop the lab with `docker compose -f lab/compose.yaml down`.

**Build and test** on Linux with a C/C++ toolchain, Make, Argon2 headers, Python 3 and Node.js:

```sh
cd group_07_project-main
make -j2
make test-repo test-frontend
```

**Deploy to hardware** using the [installation checklist](plans/MANUAL-CHECKLIST-2026-12-19.md), [architecture notes](plans/ARCHITECTURE.md) and [operator acceptance plan](plans/REMOTE-ACCEPTANCE-2026-12-19.md).

## Repository layout

| Path | Contents |
| --- | --- |
| [group_07_project-main/](group_07_project-main/) | Hub services, browser console, virtual lab, rescue images, evaluation tools |
| [hardware/](hardware/) | VGA switch PCBs, the KVM16 selector concept, the X10 3U chassis CAD |
| [plans/](plans/) | Writeup, architecture, verification records, acceptance plans |

## Team

Aarav Agarwal · Roger Zhou · Alan Shi
