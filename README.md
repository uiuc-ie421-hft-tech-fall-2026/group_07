# Out-of-Band Server Recovery Hub

**IE 421 · Group 7 · Fall 2026 · University of Illinois Urbana-Champaign**

Aarav Agarwal · Roger Zhou · Alan Shi — [Team and contact](#team)

> **In one sentence:** when a server stops answering, our hub gives an operator, or a supervised AI agent, several independent ways back in: the server's management controller, a network-booted rescue system, and our own hardware console. Every action is checked against a fresh observation before it counts as done.

| | |
|---|---|
| **The problem** | When a server hangs or will not boot, SSH and monitoring disappear together. Someone has to drive to the rack to see the screen and press a button. |
| **What we built** | An Orange Pi hub that manages Supermicro servers over their BMCs, network-boots a rescue OS into RAM, carries a Pi-based hardware KVM, and wraps it all in a secure fleet dashboard with a supervised AI agent. |
| **Result** | On real hardware we power-cycled and network-booted an X9, and remotely booted an X10 into a known-good image, then restored it, all through our own software. Persistent rescue storage, hardware input, and timed recovery trials are still open. |

---

## Contents

1. [Why it matters](#1-why-it-matters)
2. [What we built](#2-what-we-built)
3. [How it works](#3-how-it-works)
4. [The interface](#4-the-interface)
5. [Hardware we designed](#5-hardware-we-designed)
6. [Results](#6-results)
7. [What went wrong, and what we learned](#7-what-went-wrong-and-what-we-learned)
8. [Future work](#8-future-work)
9. [Team](#team)
10. [Try it](#try-it) · [References](#references)

---

## 1. Why it matters

Downtime is expensive. Splunk and Oxford Economics estimated that downtime cost the Global 2000 about **$400B a year in 2024**, roughly **$9,000 a minute** per company. Their 2026 update puts the total at **$600B a year** [[1]](#references). Much of it is not dramatic: a server stuck in its firmware, a bad update that leaves it unbootable, or a lost network link. Fixing these usually means a "truck roll": a technician drives to the site to plug in a monitor and keyboard, press a button, or insert a USB stick.

The reason is that each failure removes a different set of tools. Servers ship with a **BMC** (baseboard management controller, a small independent computer on the motherboard) that helps, but BMCs vary by vendor and generation, and older or locked-down ones fail too. No single path covers everything.

![Matrix showing which recovery path still works for each failure: SSH, BMC, network boot and the hub's own KVM](plans/figures/recovery-paths.png)

Our approach stacks the paths on one hub so that losing one is not the end of the session. This matters most where physical access is slow or costly:

- **Datacenters and GPU clusters**, where on-site labor is scarce and racks are dense.
- **Trading infrastructure and research labs**, where a hung host should be diagnosed in minutes, not hours.
- **Remote and edge sites**, where a visit can mean a flight.
- **Mixed fleets**, where old and new servers expose different management features. The hub detects each BMC's capabilities and uses what exists.

## 2. What we built

We started from the **Group 5** prototype (Fall 2025): a Raspberry Pi 4 that streamed another Pi's screen to a browser and emulated its keyboard, mouse and USB drive. Group 7 kept that console and rebuilt the system around real rack servers.

![Group 5 inherited features compared with Group 7 additions](plans/figures/group5-to-group7.png)

The physical system has three small boards and the servers they manage:

![Group 7 hardware topology: browser, Orange Pi hub, Raspberry Pi capture node, Pico input emulator and target server](plans/figures/recovery-hardware.png)

| Board | Job |
|---|---|
| **Orange Pi 4 Pro (hub)** | Everything a person or agent talks to: HTTPS, login, audit log, BMC client, network boot, video relay, agent. |
| **Raspberry Pi 3B+ (capture node)** | Captures the server's VGA output (VGA → HDMI → CSI) and streams it to the hub. |
| **Raspberry Pi Pico** | Appears to the server as a USB keyboard and mouse, replaying input the hub sends over UART. It releases every key if the link goes quiet. |

We tested against two real Supermicro servers. The **X9** is older, IPMI-only, and cannot speak Redfish. The **X10DRU-XLL** supports Redfish and lives in a 3U chassis we designed (Section 5).

![Supermicro X10DRU-XLL motherboard with the hardware paths the hub uses](plans/figures/server-hardware.png)

### The 20 feature groups

The engineering plan splits the project into 20 feature groups, plus RUN for evidence collection and handoffs. ✓ marks a group with a dated test on real hardware.

| Group | What it delivers |
|---|---|
| **REL** · Release engineering ✓ | Staged releases, selective restarts, rollback, startup-state reports, build provenance |
| **NET** · Network isolation ✓ | Separate management, BMC, boot and peripheral networks; LAN guard; uplink heartbeat |
| **UI** · Authorization and dashboard ✓ | Viewer/operator/admin roles, capability-driven panels, signed video, keyboard-friendly walkthrough |
| **CON** · Console and per-server controls ✓ | Browser BMC KVM, serial-over-LAN, screenshots, target-bound power controls |
| **VID** · Capture and interpretation ✓ | Capture relay, signed WebRTC video, webcam with audio, consent-bound screen reading |
| **MED** · Images and virtual media ✓ | BMC image mount/eject, one-time boot, image status |
| **BOOT** · PXE and RAM rescue ✓ | Boot catalog, proxy and isolated PXE, iPXE menus, Alpine RAM rescue, boot-cost traces |
| **DISK** · Rescue storage | NFS and iSCSI work disks, validated report handoff, SAN-root design |
| **USB** · Input, drives, networking | Pico and direct HID, client-backed drives, gadget rollback, NCM/ACM assessment |
| **PIN** · Front-panel hardware | Power/reset outputs, power-LED sensing, CMOS power-off interlock |
| **INV** · Inventory and memory | FRU, DMI and ECC evidence, DIMM-slot maps, supervised Memtest86+, rack layout |
| **OPS** · Fleet operations ✓ | Monitoring and alerts, routine sweeps, event archive, telemetry history, Grafana |
| **FAN** · Cooling and safeguards ✓ | Fan telemetry, ownership and hand-back, thermal policy, stale-data guards |
| **EXP** · Controlled experiments | Baseline-versus-repeat measurements, thermal and BIOS tuning proposals, rollback |
| **AG** · Diagnosis and recovery | Evidence-ranked hypotheses, bounded tools, playbooks, approvals, independent verification |
| **EV** · Evaluation | Fault-run recorder and scorer, replay fixtures, operator-vs-agent comparison tooling |
| **DEL** · Optional delegation | Scoped grants with preview and revocation, budgets, scheduling, crash recovery |
| **PAR** · BMC parity | Reads for network, identity, certificates, clocks, alerts, thresholds, storage, power, POST codes |
| **ADM** · Administration designs | Change-review designs for accounts, certificates, alerts, backup and firmware |
| **OPT** · Optional research | Thermal imaging, Android IR capture, memory sparing, datacenter science |

Full task cards: [engineering assignments](plans/AGENT-TASKS-2026-12-19.md) · [feature map](plans/FEATURE-MAP-2026-12-19.md)

## 3. How it works

### Software on the hub

![Layered diagram of the hub's software: Caddy, kvm-web, kvm-hub, device services and four separate networks](plans/figures/hub-software.png)

Three design rules shape the software:

1. **One front door.** Browsers never talk to internal services directly. Caddy terminates TLS, and every API, WebSocket and video route requires a signed-in session. The AI agent goes through the same door with the same roles as a person.
2. **Separate networks.** The boot network serves only firmware files and has no login page. The BMC network carries only management traffic. A mistake on one cannot expose another.
3. **Capability-aware drivers.** `kvm-mcp` probes each BMC: an anonymous IPMI ping, the web landing page, the Redfish root, then the board model. It picks a driver (Supermicro X9, Supermicro X10+, Dell, generic IPMI or Redfish). The UI only shows the controls a server actually supports. The same drivers are exposed as an **MCP server**, so any MCP-compatible AI agent can use them.

### Recovering a server

Every recovery follows the same loop. The key idea is the last step: **a command's "OK" is not proof**. The hub marks a server recovered only after a fresh, independent observation, such as a new screenshot or a re-read setting.

```mermaid
flowchart LR
    A["Select and confirm<br/>the server"] --> B["Read power, screen,<br/>sensors, event log"]
    B --> C["Choose a supported<br/>path"]
    C --> D{"Changes state?"}
    D -->|"Yes"| E["Operator approves<br/>or declines"]
    D -->|"No"| F
    E -->|"Approved"| F["Run one bounded<br/>action"]
    E -->|"Declined / expired"| G["Stop and record"]
    F --> H["Fresh, independent<br/>check"]
    H -->|"Matches"| J["Record recovery<br/>and timing"]
    H -->|"Doesn't"| G
```

Safety rails built into that loop:

- **Roles.** Viewers can look, operators can act, and admins can change configuration. On the live hub, a temporary viewer account was refused every power, media and keyboard action.
- **Target binding.** Each action is tied to the server the operator selected. If the operator switches servers, late results for the old one are dropped instead of being shown under the new one.
- **Audit log.** An append-only record of who did what to which machine.
- **Interlocks.** CMOS clear requires the server to be powered off, and fan changes never switch off the BMC's thermal protection.

### The supervised agent

The hub can run an AI agent (Claude or a local model). It combines the screen, sensors, inventory and recent events, ranks likely causes, and proposes **one low-risk first test**. Read-only tests can run automatically and are repeated to confirm the reading. Anything that changes state waits for an operator. Screen reading uses a vision model on the BMC screenshot. It only looks and never presses keys.

![Twelve labeled console frames used to test screen reading: BIOS POST, setup, boot menu, GRUB, kernel boot, kernel panic, login, shell, installer, blank, error](plans/figures/screen-states.png)

### Network boot and rescue

When a disk or OS is broken, the hub can boot the server over the network. Proxy DHCP answers the server's PXE request without replacing the site's DHCP server. iPXE then loads a menu from the hub, and the server can boot an installer or our **Alpine rescue image, which runs entirely from RAM**. The rescue image collects hardware evidence (inventory, memory error counters, clock data) and sends it back to the hub. Persistent work storage over iSCSI is built but not yet proven on a server (see [Results](#6-results)).

```mermaid
flowchart LR
    S["Server firmware<br/>PXE request"] --> P["Hub proxy DHCP"] --> I["iPXE menu<br/>from hub"]
    I --> R["Alpine rescue<br/>runs in RAM"]
    I --> N["Debian / Ubuntu<br/>installer"]
    R --> C["Inventory, ECC errors,<br/>clock reports"] --> H["Validated upload<br/>to hub"]
    R -.-> W["Optional iSCSI<br/>work disk"]
```

## 4. The interface

![Operator interface: fleet dashboard, 3D rack view and per-server console](plans/figures/operator-interface.png)

The dashboard, 3D rack and per-server console share one state. Pick a server anywhere and the console, boot media, diagnostics and activity follow it. The Servers page adds a daily routine check, virtual media per server, and the agent's fleet summary. These screenshots come from our virtual lab: the real hub software running against four fake BMCs.

## 5. Hardware we designed

A hub with one capture input can watch one server. To scale to a rack we designed switching hardware and, separately, a chassis for our X10 board.

<table>
<tr>
<td width="430"><img src="hardware/kvm16/vga-16in/preview/system-overview.png" width="420" alt="KVM16: four 4:1 VGA bank boards feeding a final 4:1 board"></td>
<td><b>KVM16 VGA selector.</b> Sixteen servers' VGA outputs feed one capture node through two stages of our 4:1 switch board (four banks plus one final board). All seven VGA signals are switched, including DDC, so only the selected server sees the capture side. PCB geometry is checked. Signal quality through four switch stages and the matching USB selector still need qualification.</td>
</tr>
<tr>
<td width="430"><img src="hardware/vga-switcher/4in-eshop/preview/assembly.png" width="420" alt="Assembly drawing of the 4:1 VGA switch PCB"></td>
<td><b>4:1 VGA switch PCB</b> (KiCad). The building block of KVM16, with a BOM, harness map and draft variants with and without ESD protection.</td>
</tr>
<tr>
<td width="430"><img src="hardware/x10dru-3u-dual815/revC/drawings/revC_assembly.png" width="420" alt="Rev C 3U chassis CAD for the X10DRU-XLL"></td>
<td><b>3U X10 chassis, Rev C.</b> A waterjet-cut sheet-metal chassis generated from parametric CAD (build123d): 12 hot-swap bays, a three-fan bulkhead, dual PSUs and two Noctua 3U coolers. Cooler clearance is modeled at 1.76 mm. Fit is confirmed in CAD and awaits a physical test.</td>
</tr>
</table>

## 6. Results

### What worked on real servers

**Supermicro X9, 15 December.** Power control, the serial console, telemetry and four network boots all worked through the hub.

![Bar chart of X9 timings: soft-off 12 s, power-on 3 s, power-on to OS 56 s, reset ping loss 5 s, reset to OS 48 s, 2.9 GB PXE transfer 40 s](plans/figures/x9-timings.png)

**Supermicro X10, 18 December.** We ran the full remote-boot chain through the same authenticated route the Servers page uses, then put everything back.

![Six-step X10 recovery chain from recording the starting state to restoring it, each confirmed by an independent reading](plans/figures/x10-recovery-chain.png)

**Hub.** Releases deploy with staged activation, selective service restarts and one-command rollback. The live hub refused anonymous requests on **31 of 31** state-changing routes. A USB webcam with microphone streams H.264 and Opus video for a room view, alongside a five-minute audio spectrum.

### Where each goal stands

We used a strict status scale. "Live" means it worked end to end on real hardware through our own software, with a dated record. Running on the hub, or passing tests against fakes, does not count.

![Status of the eight semester goals: M1, M3 and M6 Live; M5 Deployed; M7 Built; M2, M4 and M8 Partial](plans/figures/goal-status.png)

### What the software tests add

Real servers are slow to reset and risky to break on purpose. The virtual lab and about 2,400 automated tests cover cases that are hard to stage on a rack. Examples include a diagnostic arriving after the operator switched servers, a viewer trying an operator action, a missing sensor, an interrupted upload, and replays of recorded screens and faults. A Chromium walkthrough at desktop and phone widths confirmed server switching and keyboard-only setup.

![Project in numbers: about 13k lines of C++, 46k Python, 35k JavaScript, 2,400 tests, 26 systemd units, 2 servers, 1,170 commits, 50 documents](plans/figures/project-numbers.png)

### What is still open

- **Hardware console input.** The Pico firmware is written and tested in software but has not driven a real server. Its keystrokes have not yet produced a visible reaction on a target.
- **Front-panel pins.** Interlocks pass in software, but the isolated wiring is not verified, so the power output ships disabled.
- **Persistent rescue storage.** The board's vendor kernel has no NFS server. iSCSI is the fallback and has not yet kept a file across a real reboot.
- **Timed comparisons.** The fault recorder and scorer exist, but we have not yet run matched operator-versus-agent trials, so **we make no claim about faster recovery yet**.

## 7. What went wrong, and what we learned

| Problem | Fix |
|---|---|
| The full iPXE build hung on the X9 in two of four boots. | Switched UEFI clients to `snponly.efi`, which uses the firmware's own network driver. It worked every time after that. |
| The X9 ignores IPMI "boot from PXE". | Used the BIOS one-time boot override instead. Per-board quirks like this are why drivers are capability-aware. |
| The site network numbers itself in 100.64.0.0/10, which our VPN drops on other interfaces, so the hub could not reach its own LAN. | Added a small `kvm-hub-lan` firewall service. The rescue builder also had to accept that address range. |
| The browser console reported "waiting for a frame" while video was visibly moving. | The BMC decoder sent partial screen updates the page ignored. We fixed it and added tests. |
| AI coding agents (Codex, Claude, Devin) worked in parallel and sometimes overstated what worked. | GitHub Issues became the shared ledger of claimed work, and we enforced the strict Built / Deployed / Live vocabulary. Hardware approvals stayed with humans. |

The biggest lesson: **hardware acceptance, not code, was the bottleneck.** Software reached "built and tested" quickly. Each "Live" required a person, an approval window and a server we could afford to reboot. Planning those windows early matters as much as writing code.

## 8. Future work

Ideas for us or a future group, roughly in priority order:

1. **Prove hardware input and pins.** Wire the Pico and the isolated front-panel board to the X10, then confirm a visible keystroke and a real power press.
2. **Run timed recovery trials.** Inject two faults (for example a hung OS and a broken boot order), then measure time to recovery and first-test accuracy for an operator alone versus the supervised agent.
3. **Persistent rescue disks.** Get iSCSI work storage, or NFS on a compatible kernel, to keep data across two reboots.
4. **Second uplink with failover.** An LTE or 5G link so the hub stays reachable when the site network is down, the one row in our matrix that is still all red.
5. **Build KVM16.** Fabricate the VGA tree and the matching USB selector, so one hub console can serve a full rack.
6. **Thermal and memory overlays.** Calibrated thermal imaging and reviewed DIMM-slot maps, so a hot spot or memory error points to a physical part.
7. **Guarded BMC administration.** Account, certificate and configuration backup changes behind the same preview, approve and verify loop.

---

## Team

<table>
<tr><td><b>Aarav Agarwal</b><br>
Aarav is a senior at the University of Illinois Urbana-Champaign studying Mathematics and Computer Science. He was also on Group 5, whose KVM prototype this project grew out of.<br>
<a href="mailto:reachaarav@gmail.com">reachaarav@gmail.com</a> · <a href="https://github.com/AaravAgarwal">GitHub</a></td></tr>
<tr><td><b>Roger Zhou</b><br>
Roger studies Mathematics and Computer Science at the University of Illinois Urbana-Champaign.<br>
<a href="mailto:rogerz3@illinois.edu">rogerz3@illinois.edu</a> · <a href="https://github.com/Roger-Zhou0">GitHub</a></td></tr>
<tr><td><b>Alan Shi</b><br>
Alan is a sophomore at the University of Illinois Urbana-Champaign studying Electrical and Computer Engineering.<br>
<a href="mailto:arshi2@illinois.edu">arshi2@illinois.edu</a></td></tr>
</table>

---

## Try it

**Virtual lab (no hardware).** This runs the real hub software beside four fake BMCs. From `group_07_project-main/`:

```sh
docker compose -f lab/compose.yaml up --build
# open http://localhost:8080 and sign in with the account in lab/README.md
```

**Build and test.**

```sh
cd group_07_project-main
make -j2
make test-repo test-frontend
```

**Deploy to hardware.** See the [installation checklist](plans/MANUAL-CHECKLIST-2026-12-19.md), [architecture](plans/ARCHITECTURE.md) and [operator acceptance plan](plans/REMOTE-ACCEPTANCE-2026-12-19.md).

**Evidence behind every claim:** [X9 test record](plans/HARDWARE-TEST-PLAN.md#6-results-2026-12-15) · [X10 record](plans/X10-LIVE-VERIFICATION-2026-12-18.md) · [Project progress](plans/PROJECT-PROGRESS-2026-12-19.md) · [Scope ledger](plans/SCOPE-VS-IMPLEMENTATION-2026-12-17.md)

<img src="plans/figures/qr-writeup.png" width="140" alt="QR code linking to this writeup"><br>
<sub>QR code: this writeup on GitHub.</sub>

## References

1. Splunk and Oxford Economics, *The Hidden Costs of Downtime* (2024), and *The Hidden Costs of Downtime 2026*. [2024 report](https://oxfordeconomics.com/resource/the-hidden-costs-of-downtime-the-400b-problem-facing-the-global-2000) · [2026 report](https://www.oxfordeconomics.com/resource/the-hidden-costs-of-downtime-2026/) · [per-minute figure](https://www.splunk.com/en_us/blog/cio-office/cost-of-downtime-from-global-executives.html)
2. DMTF, *Redfish Specification* DSP0266. <https://redfish.dmtf.org/schemas/DSP0266_1.20.1.html>
3. NIST SP 800-193, *Platform Firmware Resiliency Guidelines*. <https://csrc.nist.gov/pubs/sp/800/193/final>
4. Supermicro, *X10DRU-XLL motherboard manual*. <https://www.supermicro.com/manuals/motherboard/C600/MNL-1689.pdf>
5. Group 5 (Fall 2025), *KVM-over-IP prototype*, the starting point for this project.
