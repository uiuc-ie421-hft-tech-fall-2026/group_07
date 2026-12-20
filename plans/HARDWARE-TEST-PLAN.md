# Hardware test plan and gap list (2026-12-14, results 2026-12-15)

This compares the semester targets in [SEMESTER-MVP.md](SEMESTER-MVP.md) with what has actually been tested. It lists every software component with its tests and what it still lacks (section 3), gives a step-by-step test for every path that has never run on hardware, and ends with everything still missing.

Results of the 2026-12-15 test pass are in [section 6](#6-results-2026-12-15), and what only a person can do next is in [USER-TODO.md](USER-TODO.md).

It draws on the dated records in [IMPLEMENTATION-STATUS.md](IMPLEMENTATION-STATUS.md) and [VERIFICATION-2026-12-08.md](VERIFICATION-2026-12-08.md), and on the hub checks of 2026-12-14. It doesn't replace them.

Status words used below:

- **Live**: seen working on the Orange Pi hub or the X9 server.
- **Software only**: built and covered by automated tests on fakes, but never run on hardware.
- **Not built**: the code or the hardware doesn't exist yet.

## 1. Where each target stands

| Target | Live | Software only or not built |
|---|---|---|
| **M1** HTTPS, sign-in, audit, `/control` gate | HTTPS (including the Tailscale certificate), sign-in, lockout and the audit log. A wrong password and a request without a session both get 401. | No live check that every changing route, WHEP and `/control` refuse an unsigned or viewer session. |
| **M2** Reset, power state, CMOS clear through motherboard pins | Nothing. `/api/power/state` reads `unknown`. | Wiring, polarity, CMOS interlock. The Orange Pi pin code now exists (3.1) but has run only against stand-in chips. |
| **M3** PXE/iPXE and boot catalog | Catalog and netboot APIs answer (disabled, 0 images). Proxy mode for the shared LAN is written and was checked against dnsmasq in a pretend LAN (BIOS, UEFI and iPXE requests answered for the listed MAC, others ignored). | Any target boot (T8). The config is still the shipped `IFACE=eth1`, which doesn't exist on the hub; T8a sets proxy mode on `end0`. |
| **M4** Rescue image and persistent network disk | Nothing. | Rescue bundle, NFS export, storage, target boot, persistence. |
| **M5** Console with video and keyboard working together | Console, tabs, rack view, Media/Boot/Control panels. The USB gadget is bound on the hub (`/dev/hidg0` present, profile `kvm`). | VGA capture node is not installed or verified; Pico keyboard and target USB enumeration remain unverified. |
| **M6** BMC power, sensors, event log | X9: power state, sensors, event log, inventory. Console video and keyboard/mouse through the BMC, with two sessions at once. | BMC power on/off/reset, serial console (SOL), virtual media, fan duty (X9 firmware 3.19 refuses it), any other BMC vendor, the X10DRU BMC. |
| **M7** Agent: observe, triage, one safe playbook, CMOS approval gate | Read-only two-step playbook (battery sensor, event log, recheck), fleet summary, diagnostic snapshot. | Screen-image interpretation (no capture feed), CMOS approval on real pins, any real fix action. |
| **M8** Evaluation: time to recovery on 2 injected faults, plus agent first-test accuracy | **Nothing.** | Both fault runs. The scorer (`evaluation/score.py`) is tested only on sample data. |

Platform: **P1** hub is live. **P2** capture and **P3** Pico are not built or not run. **P4** pins are untested. In **P5** the BMC path over `end0.10` is live; the boot and capture networks don't exist.

Also live, outside the MVP table:

- Release deploy with rollback.
- The drive client resolving the hub, checking its certificate and connecting (with fake drives).
- A bad-token `/mcp` request being refused, and `console_screenshot` over `/mcp`.

## 2. Parts and decisions needed first

| Need | For | Have it? |
|---|---|---|
| A Type-C cable from the hub's OTG port to a target USB port, with the hub powered some other way so the port is free | Hub keyboard, Pi drive, net drive (tests T1–T3) | Check: one source lists the port as power input only |
| Pico (RP2040) and 3 jumper wires | Pico keyboard (T4), only if T1 shows the hub can't do it itself | |
| Optocoupler board for the front-panel header, plus header jumper leads | Pins (T5) | |
| VGA→HDMI converter, HDMI→CSI bridge (TC358743 type), Raspberry Pi 3B+ with a power supply | VGA video (T6) | |
| USB Ethernet adapter for the boot network, and a cable straight to the target NIC (no shared switch) | Isolated-mode netboot (T8e) only. Proxy mode (T8a–T8d) uses the X9's existing VLAN 1 port. | |
| USB Ethernet adapter for the capture node link (or a decision to share one, BOM option B) | VGA video (T6) | |
| NVMe in a USB 3 enclosure, or a USB SSD | Persistent network disk (T9) | |
| A spare USB stick with nothing on it you need | Net drive (T3) | |
| Photos of every X9 BIOS setup page | Before any CMOS clear or BIOS work (T5) | |

Decisions to record in [BOM-AND-PORTS.md](BOM-AND-PORTS.md):

1. Where the pins are wired. The recommendation is the hub's 40-pin header.
2. Whether virtual media uses the hub's Type-C port (T1 decides).
3. Pico or the hub's own USB gadget for keyboard and mouse (T1 decides).
4. A dedicated boot adapter.
5. Capture-node power, from a measured power budget.

## 3. Software: every component

All paths below are under `group_07_project-main/`. "Tests" names the `make` target that covers each component. All of them run in the commit hook: 546 Python tests and the Node UI tests. "Live" means the component has run on the hub against real hardware.

| Component | Code | What works now | Tests | Live | Missing in software |
|---|---|---|---|---|---|
| Sign-in, sessions, roles, audit, HTTPS proxy | `src/auth.cpp`, `src/audit.cpp`, `config/Caddyfile` | Argon2 passwords, admin/operator/viewer roles, lockout, confirm tokens, append-only audit, Caddy `forward_auth` for WHEP and `/control` | `test-integration`, `test-audit`, `test-kvm-api`, auth adapter | Yes | Built 2026-12-15: `GET /api/video/token` and `POST /api/audit/internal`, and `docs/AUTH.md` "Deferred" brought up to date. Still to check on the hub: that Caddy's `forward_auth` passes the token's query string, and that MediaMTX ignores it. |
| Motherboard pins | `src/gpio.cpp`, `config/gpio_pinout.conf` | Power, reset, CMOS pulses; LED sense; CMOS interlock; one action at a time; release on error; Linux GPIO v2 backend with line-name and chip selection | Stand-in GPIO chips in `test-kvm-api`; `test-system` (pinctrl) | No | Verify the Orange Pi chip/line mapping, opto wiring, polarity and pulses. Release-on-silence if pins move off the hub. |
| Keyboard and mouse | `src/main.cpp` (`/control`), `config/hid_mappings.csv` | Gadget transport (`/dev/hidg0/1`) or Pico UART transport (`KVM_HID_UART`); release when the last socket closes | `test-system`, `test-pico-hid` | Gadget bound on the hub; never seen by a target | Pico status channel (enumerated, lock LEDs). Absolute mouse mode. |
| Pico firmware | `firmware/pico-hid/` | CircuitPython boot keyboard and mouse, frame parser, release after 1 s of silence | `test-pico-hid` (host only) | No | Nothing known until it runs on a Pico. |
| USB gadget and profiles | `scripts/usb_gadget.sh`, `usb_gadget_apply.py`, `usb_gadget_boot_profile.py`, `probe_usb_ncm.py` | `kvm`/`netboot`/`full` profiles with rollback; profile API (admin, off by default); `usb0` netboot config uses the existing DHCP/TFTP service | `test-usb-ncm`, `test-scripts`, `test-netboot` | `kvm` profile bound; NCM never switched on | Verify NCM enumeration and target PXE over USB live. |
| Uploads and virtual media | `src/kvm_server.cpp`, `src/main.cpp` | Streaming uploads with crash recovery; mount/eject an image as a USB drive | `test-upload`, `test-integration` | Uploads yes; target never saw the drive | Nothing known. One unreproduced flake in `test_simultaneous_uploads`. |
| Network drive (NBD) | `client/clientside_usb.cpp`, `web/usb_client(.exe)`, `src/kvm_server.cpp`, hub `/hub/nbd-auth` | PC shares a drive over WSS with a hub token; hub attaches `/dev/nbd0` to the USB gadget; accepts IPv4 or IPv6 client addresses | `test-usb-client`, `test-hub-gateway` | Client connects and checks TLS with fake drives | Live IPv6 NBD round trip and target enumeration remain unverified. |
| Video capture | `scripts/stream_loop.sh`, `init_csi.sh`, `start_stream.sh`, `config/mediamtx.yml`, `config/edid.txt` | FFmpeg from CSI to MediaMTX on the same board; configurable remote publish URL; 3B+ install script and service; hub remote receiver and snapshot/heartbeat worker; health and snapshot APIs; optional remote-capture alert | `test-video-health`, `test-video-snapshot`, `test-monitor` | No (no capture device) | Live capture verification. |
| Netboot | `src/netboot.cpp`, `scripts/netboot_setup.sh`, `netboot_control.py`, `boot_asset_server.py` | Boot catalog (local, URL, iSCSI, iPXE entries), iPXE menu, isolated DHCP/TFTP, boot HTTP listener, toggle API | `test-netboot`, `test-netboot-control`, `test-netboot-toggle` | APIs answer; services off | Built 2026-12-15: iSCSI LUNs with tgt (`/api/iscsi/luns`, off by default, `docs/ISCSI.md`); not yet run on the hub. `ADDR=auto` for a hub without a reserved lease. |
| Rescue image and collectors | `images/alpine-rescue/`, `scripts/import_rescue_*.py`, `system/kvm-rescue-*` | Pinned Alpine bundle builder; inventory, EDAC and PTP collectors; NFS work storage; hub import timers and APIs; bearer-only boot report ingress and verified-HTTPS rescue client | `test-rescue`, `test-inventory`, `test-memory-findings` | Importers ran; no snapshot yet | Protected CA/token provisioning to the rescue machine and live report verification. |
| BMC sidecar | `services/kvm-bmc/` | Redfish or IPMI probe and cache, sensors/events proxy, opt-in power actions, fan controller (advise by default) | `test-bmc`, `test-bmc-sidecar`, `test-bmc-proxy`, `test-bmc-fans` | IPMI mode live on the X9 since 2026-12-15 (sensors, events, power state) | `/api/bmc/dump` and `/api/bmc/thermal-policy` built 2026-12-15; the dump's time on the X9 is unmeasured. |
| BMC drivers and MCP server | `services/kvm-mcp/` | Detection; drivers for Supermicro X9 and X10+, Dell iDRAC 7/8, generic IPMI and Redfish; power, boot device, identify LED, fans, PCIe, SOL | `test-bmc-mcp` | X9 reads yes; power, SOL, boot device never run | Dell and Redfish PCIe checked only against fakes. |
| BMC console bridge | `services/kvm-bmc-video/`, `web/bmc-console.html` | ATEN iKVM relay to the browser with certificate pinning, stall detection, display wake | `test-bmc-video` | Yes (X9 video and input) | Other vendors' consoles. Long-run reliability unmeasured. The X9 screenshot CGI is unverified. |
| Hub gateway | `services/kvm-hub/hub.py`, `tokens.py`, `fleet.py` | Single web entry, `/mcp` with hub tokens, `/ca.crt` (Tailscale root for `*.ts.net`), fleet view and summary, alerts list | `test-hub-gateway` | Yes | Nothing known. |
| Hub agent and playbook | `services/kvm-hub/agent.py`, `playbook.py`, `diagnostic_run.py`, `agent_memory.py` | Hosted agent (Claude or OpenAI-compatible), approvals, read-only two-step playbook, takeover, manual-work notes, outcome recheck, bounded screen read, diagnostic snapshot | `test-hub-gateway`, `test-playbook`, `test-diagnostic-run` | Read-only steps yes | **Any fix action** in the playbook (D3). BIOS optimize mode (`/api/agent/mode`, S7). |
| Triage rules and observation | `web/triage_rules.js`, `src/main.cpp` `/api/agent/observation` | Deterministic first-test suggestion from power, video, BMC and findings | `test-triage`, `test-agent-observation` | Yes | Nothing known. |
| Monitor and alerts | `services/kvm-monitor/` | Rules, escalation, webhook (JSON, Slack, Discord, ntfy) and email | `test-monitor` | Service runs; nothing delivered yet | Nothing known. |
| Web console | `web/*.html`, `web/*.js` | Rack, servers, hub, console with Overview, Control, Boot, Media, Inventory, Diagnose, Monitoring, BMC and Activity tabs; FRU map SVG | `test-frontend` | Yes | Vite/TypeScript migration is optional. The Thermal tab (S4) has only run against the simulated camera. |
| Evaluation scorer | `evaluation/score.py` | Time to recovery and first-test correctness from run records | `test-evaluation` | Not applicable | Nothing; it needs run data (T12). |
| Install and release | `install.sh`, `scripts/deploy_to_hub.sh`, `activate_release.sh`, `system/*.service` | Release build, switch, changed-unit restarts, rollback; separate 3B+ capture-node installer | `test-install-scripts`, `test-release-deploy` | Hub release yes; capture-node install not live | Verify the 3B+ installer on capture hardware. |
| Hub networking | `system/kvm-hub-net.service`, `services/kvm-mcp/hub_network.py` | One- or two-port layouts, BMC VLAN, forwarding off | `test-hub-gateway` | BMC VLAN yes | Boot and capture adapter config, once bought. |
| Local storage status | `scripts/storage_status.py`, `system/kvm-storage.*`, `src/main.cpp` | Periodic local disk inventory and SMART health at `/api/device/storage` | `test-storage-status` | Collector and timer run on the hub; authenticated API returned 200 with 21 local devices | Verify SMART data for an attached SMART-capable drive. This does not inspect target disks. |
| Virtual lab | `lab/` | Compose stack with a fake BMC for development | `lab/check.py` | Not applicable | Nothing known. |
| JTAG probe | `scripts/jtag_probe.py` | Allowlisted USB adapter detection | `test-jtag-probe` | No adapter chosen | Any JTAG operation (R2). |
| Thermal camera | `services/kvm-thermal-camera/`, `src/thermal_camera.cpp`, `web/thermal_camera.js`, `system/kvm-thermal-camera.service` | Loopback sidecar with a simulated camera and a USB (TC001-style) backend; `/api/thermal-camera/*` relayed by kvm-web: status, reading with named regions, polled false-colour PNG, operator snapshots (audited); monitor alerts per region; agent tool `read_thermal_camera`; console Thermal tab. Off by default (`docs/THERMAL-CAMERA.md`) | `test-thermal-camera`, `test-frontend` | No (no camera chosen) | The USB backend is unverified against any camera; accuracy against a reference and the hub's CPU load are unmeasured. |
| Not started | (none) | | | | Site API (`/api/site`, S8: replaced by `/hub/api/racks`, `docs/RACK.md`). Android IR (R3). |

### Blockers for the hardware tests

1. **Orange Pi pin verification (blocks M2, T5).** The GPIO v2 backend is implemented and tested with stand-in chips, but has not been exercised on the Orange Pi. Select and verify chip/line names or offsets, wire the opto board, check idle-high polarity, then run T5. If the pins end up on the 3B+ or the Pico instead, that board needs a pin service that releases every output when the hub goes quiet (ARCHITECTURE.md, "Hub → pins").
2. **Capture node live verification (blocks P2, M5 video, T6).** The configurable publisher, 3B+ service, hub receiver, frame heartbeat/snapshot worker, and stale-stream alert are implemented. Install them on the capture hardware, verify the stream and snapshots, and test recovery after a node restart.
3. **Config, not code.** Hub UART device for the Pico (`KVM_HID_UART`). The real boot adapter name in `/etc/pikvm/netboot.conf`. A target MAC reservation in `NETBOOT_RESERVATIONS`.
4. **Optional:**
   - A status channel back from the Pico, so `ready` means more than "port opened".
   - Provision the CA certificate and report token securely on a rescue machine, then verify `POST /api/inventory/report` from it.
   - Verify IPMI sidecar temperatures and fan advice against the X9.
   - Run an IPv6 network-drive round trip with a real client.

## 4. Test checklist

Order matters: each test lists what it needs. Before every hardware session:

- Deploy current `main` and write down the release id.
- Back up `/etc/pikvm/`, `/etc/kvm/gpio_pinout.conf` when present, and `/opt/pikvm/config/gpio_pinout.conf` on the hub. The override is release-independent; old packaged files can still carry local edits.
- Have an operator at the target.

Record results in a dated section of IMPLEMENTATION-STATUS.md: what was run, the release, what you saw, and pass/fail.

### T0. Pre-flight (no hardware risk)

1. `systemctl --failed` on the hub shows nothing. `kvm-web`, `kvm-hub`, `kvm-usb`, `kvm-bmc-video` and `caddy` are active.
2. `bash scripts/verify_auth.sh https://<hub> admin` passes.
3. Sign in as a `viewer` account in a browser. Keyboard, mouse, uploads, power and the BMC console are all refused or hidden.
4. Without a cookie, `curl -k -X POST` to each changing route in `plans/API-CATALOG.md` returns 401. WHEP and `/control` refuse too. This closes **M1**.

### T1. Hub USB device mode (unlocks T2, T3, and possibly replaces the Pico)

Needs: the hub powered other than through Type-C, and a Type-C to USB-A cable to the target.

1. On the hub: `ls /sys/class/udc`, and `python3 /opt/pikvm/scripts/usb_gadget_apply.py kvm` (read-only plan).
2. Plug in. On the target (Debian): `lsusb` and `dmesg | tail` show a keyboard, a mouse and a mass-storage device from the hub.
3. Type in the console. Keys appear on the target's text console.
4. Reboot the target with an operator present. Keys work in the BIOS setup screen and the boot menu.
5. Hold a key in the console, then close the tab. The key releases on the target.

**Pass:** steps 2–5 work. If they do, the hub can be the keyboard and the Pico is optional. Record that in the BOM.

### T2. Boot from the Pi drive (needs T1)

1. Media tab: upload a small bootable image, such as the Alpine "standard" ISO (hybrid images work as a disk).
2. Mount it. The target sees a USB disk (`lsblk`).
3. Reboot the target and pick the USB disk in the boot menu. It boots.
4. Eject from the Media tab while the target is off. Delete the image. Both are in the audit log.

**Pass:** the target boots from the hub's drive.

### T3. Network drive from a PC (needs T1)

Needs: a hub token with `nbd` scope, the `/ca.crt` file, and a **spare** USB stick on the PC. Never point `--drive` at a disk you need.

1. On the PC: `usb_client --server wss://<hub>/ws/client --token-file token.txt --ca-file ca.crt --drive <stick>`. On Windows the stick is like `\\.\E:`; on Linux, `/dev/sdX`.
2. Media tab: the drive is listed. Mount it. The target sees a USB disk and can read a file you put on the stick.
3. Unmount. Then mount again and kill the client. The hub detaches the drive cleanly, and the target sees it vanish without a hang.

**Pass:** the target reads the PC's drive, and both disconnect paths are clean.

### T4. Pico keyboard (only if T1 failed, or as a backup)

1. Flash CircuitPython 8 or newer. Copy `firmware/pico-hid/boot.py` and `code.py`, then power-cycle.
2. Wire hub UART TX to Pico GP1 and GND to GND. Plug the Pico's USB into the target. Never connect hub 5 V to the Pico.
3. Add a kvm-web drop-in with `KVM_HID_UART=/dev/ttyS?`, the UART you chose. Restart kvm-web. `/api/agent/observation` shows `transport: uart, ready: true`.
4. Run the checks in `firmware/pico-hid/README.md`:
   - Only a keyboard and mouse enumerate.
   - Keys work in BIOS setup.
   - The LED goes out within 1 s of stopping kvm-web, and a held key releases within 1 s.

**Pass:** all four checks.

### T5. Motherboard pins (the operator must be present)

**December 19 correction for X9SPU-F and X10DRU-XLL.** Use [W08 for the board manuals, wiring, dummy-load checks and return to a safe state](MANUAL-CHECKLIST-2026-12-19.md#gpio). The earlier procedure assumed that a host reporting off was sufficient to clear CMOS. Both manuals require AC removal. The X10 also requires battery removal.

1. Keep the target physically disconnected. Confirm the 40-pin orientation, kernel offset, optically isolated normally open outputs and controller-side electrical levels. Use a dummy circuit to observe individual pulses and release. Test supply loss and stuck input on a separate bench fixture. Do not pull power on the production hub.
2. On a verified passive front-panel breakout, install one qualified isolated contact in parallel with the corresponding case switch. Follow W08 for isolation and service sequencing. Check the original button, then each separately authorized product action, with an observer and a known return to normal boot. Never assume the server picker reroutes a physical cable.
3. Compare LED sense with actual known on and off states. If ambiguous leave the input disabled. Never connect a front-panel LED rail directly to the hub. Keep concurrent-operation, busy refusal and failure-path tests on fakes.
4. Leave JBT1 disconnected and `CMOS_CLEAR_PIN=-1`. Exercise on, unknown, stale state, expired confirmation and release on the hardware shim. Keep actual CMOS recovery in the board-specific local service procedure.

**Record each result separately.** A working power switch does not close reset, LED, release-on-loss or the CMOS requirement. Keep M2 partial until the remaining scope is resolved.

### T6. VGA video through the capture node (needs 3.2 written and the capture parts)

1. On the 3B+ with the bridge: `init_csi.sh` loads `config/edid.txt`, and `v4l2-ctl --query-dv-timings` sees the signal from the VGA→HDMI converter.
2. Start publishing to the hub. In the console, select Capture and see the target screen.
3. `/api/video/health` returns `ok: true` with an age under 2.5 s. `/api/agent/snapshot` returns a fresh JPEG.
4. Reboot the target. POST, BIOS setup (text modes), the boot menu and the OS desktop or login all show, with the resolution changes followed.
5. Pull the VGA cable. Health goes stale within 3 s and the console says so. Plug it back and video recovers by itself.
6. Measure delay: film a stopwatch shown on the target next to the console, and record the median of 10.

**Pass:** steps 2–5. This closes **P2**; with T1 or T4 it closes **M5**.

### T7. BMC power and serial console on the X9

1. Save work on the target. Through the hub agent or the `/mcp` `power` tool (it asks for approval), or `ipmitool` from the hub: read the state, soft off, on, then reset. Time each until the login prompt.
2. Open SOL (`services/kvm-mcp/sol.py`) and see the serial console, if the BIOS redirects it.
3. Set the next boot device to PXE through the `/mcp` `set_boot_device` tool. This is needed for T8.

**Pass:** each action works, and its time is recorded. This closes the **M6** power row. It is also the fastest route to M8 (T12).

### T8. Netboot

There are two ways to wire it; see [netboot modes](../group_07_project-main/docs/NETBOOT-CONTROL.md#network-modes). The X9's NIC is already on VLAN 1 with the hub, so start with **proxy mode** (T8a–T8d), which needs no extra parts. Isolated mode (T8e) needs the USB Ethernet adapter.

None of these steps installs anything on the X9's disks. Close the Debian installer and the Ubuntu installer at their first screen.

#### T8a. Proxy mode setup

1. Find the MAC of the X9 NIC that is plugged into the switch: the router's lease list, the X9's OS (`ip link`), or the BIOS setup screen. In the BIOS, turn on the PXE option ROM for that NIC, and note whether the X9 boots legacy, UEFI, or both.
2. Reserve the hub's LAN address on the router, so `ADDR` stays right.
3. On the hub: `sudo apt install ipxe dnsmasq-base` (the installer already lists both). In `/etc/pikvm/netboot.conf` set:
   - `NETBOOT_MODE=proxy`
   - `IFACE=end0`
   - `ADDR=<hub LAN address>/<prefix>`, exactly as `ip -4 addr show end0` prints it
   - `NETBOOT_HTTP_HOST=<hub LAN address>:8001`
   - `NETBOOT_PROXY_MACS="<X9 MAC>"`
4. Restart kvm-web: `sudo systemctl restart kvm-web`. kvm-web reads `NETBOOT_HTTP_HOST` only at startup.
5. Enable netboot from the Boot tab. `GET /api/netboot` shows enabled with no `controlError`. `journalctl -u kvm-netboot` shows `DHCP, proxy on subnet …`.
6. **Nothing else on the LAN changes:**
   - A laptop renewing its lease still gets the router's address, and no boot offer from the hub. Check with `sudo tcpdump -ni end0 port 67 or port 68` on the hub, or the kvm-netboot log, which shows `proxy-ignored` for any other machine that PXE-boots.
   - The hub and the X9 keep their internet and their Tailscale or Cloudflare tunnels.
7. With no images registered, PXE-boot the X9 (one-time boot via T7 step 3, or F12 at POST). Expected sequence:
   1. The firmware PXE loads `undionly.kpxe` (or `ipxe.efi`).
   2. iPXE prints "No netboot images are registered. Booting from the local disk."
   3. The X9 boots its normal OS.

   This proves the whole chain without any image.

#### T8b. An official image straight from the internet (Debian installer)

In proxy mode the router gives the X9 DNS and a gateway, so iPXE can fetch official files itself.

1. On the hub, create `/var/lib/kvm/images/debian-netinst.ipxe`:
   ```
   #!ipxe
   set mirror http://deb.debian.org/debian/dists/stable/main/installer-amd64/current/images/netboot/debian-installer/amd64
   kernel ${mirror}/linux
   initrd ${mirror}/initrd.gz
   boot
   ```
2. In the Boot tab, add an "iPXE script" entry with URL `http://<hub LAN address>:8001/boot-images/debian-netinst.ipxe`, and select it.
3. PXE-boot the X9. Expected sequence:
   1. The menu shows the entry as the default.
   2. iPXE downloads the kernel and initrd from deb.debian.org.
   3. The Debian installer's language screen appears.

   **Pass:** the language screen shows on the X9 console. Watch it through BMC video or the capture node. Power off or reboot there; do not run the installer.

#### T8c. An official image stored on the Pi (Ubuntu live server, loaded into RAM)

This needs about 3 GB free on the hub's SD card (`df -h /var/lib/kvm`), and at least 8 GB of RAM on the X9.

1. On the hub, download the current Ubuntu live-server ISO (amd64) from releases.ubuntu.com into `/var/lib/kvm/images/ubuntu-live.iso`, and check it against the release's `SHA256SUMS`.
2. Copy its kernel and initrd out:
   ```
   sudo mount -o loop,ro /var/lib/kvm/images/ubuntu-live.iso /mnt
   sudo cp /mnt/casper/vmlinuz /var/lib/kvm/images/ubuntu-vmlinuz
   sudo cp /mnt/casper/initrd /var/lib/kvm/images/ubuntu-initrd
   sudo umount /mnt
   ```
3. Create `/var/lib/kvm/images/ubuntu-live.ipxe`. `cloud-config-url=/dev/null` stops the installer from downloading the ISO a second time.
   ```
   #!ipxe
   kernel http://<hub LAN address>:8001/boot-images/ubuntu-vmlinuz ip=dhcp url=http://<hub LAN address>:8001/boot-images/ubuntu-live.iso cloud-config-url=/dev/null
   initrd http://<hub LAN address>:8001/boot-images/ubuntu-initrd
   boot
   ```
4. Add it as an "iPXE script" entry (`…/boot-images/ubuntu-live.ipxe`), select it, and PXE-boot the X9.
   - **Pass:** the X9 downloads the whole ISO from the hub, and the Ubuntu installer's first screen appears. Record how long the download takes; the SD card and the hub's network port set the speed.
5. Optional, legacy BIOS only: register a small ISO that runs entirely from RAM, such as Tiny Core Linux's `Core-current.iso`, as a "Pi storage" entry (`local`), and boot it. That entry boots the ISO as a disk with iPXE `sanboot`. Large distro ISOs (Ubuntu, Alpine) reach their kernel that way and then fail to find their install media, so use T8c steps 1–4 for those.

#### T8d. Alpine rescue

1. Build the rescue bundle: `images/alpine-rescue/rescue.py fetch --output …`, then `build`. In its `target.json`, set the boot subnet to the LAN, `boot_ip` to the hub's LAN address, and `target_ip` to an address reserved for the X9 on the router.
2. Register `http://<hub LAN address>:8001/rescue/alpine/boot.ipxe` in the Boot tab, and select it.
3. PXE-boot the X9. Alpine rescue starts in RAM.
4. Disable netboot. Both boot services stop, and the X9's next PXE attempt finds nothing and falls through to its disk.

**Pass (proxy mode):** T8a, then T8b or T8c, then T8d. This closes **M3** and the boot part of **P5**.

#### T8e. Isolated mode (needs the boot adapter)

1. Plug the adapter into the hub, and cable it directly to the target's NIC. Set `NETBOOT_MODE=isolated` and `IFACE` to the adapter name. Check `ADDR`, and add the target's MAC to `NETBOOT_RESERVATIONS`.
2. `netboot_setup.sh` refuses an interface with a default route in this mode. Point it at `end0` once to check, then back.
3. **Isolation:** on the LAN side, `tcpdump -i end0 port 67 or port 68` shows no offers from the hub. A LAN laptop does not get a `192.168.66.x` lease.
4. Repeat T8c (with the boot address) and T8d. Try legacy BIOS and UEFI if the X9 offers both.

### T9. Rescue with a persistent network disk (needs T8 and storage)

1. Attach the NVMe or SSD to the hub. Create the NFS export for the target's reserved address only.
   - To try it before the drive arrives, export a small directory on the SD card instead, for example `/srv/kvm-rescue-test`. Keep it to a few hundred MB of test files. The SD card works but is slow, and steady writes wear it out, so move to the NVMe or SSD for real use. The export, `rescue-work` and the marker check are the same either way.
2. Boot rescue. Run `rescue-work` to mount the work storage. Write a marker file.
3. Reboot into rescue again. The marker is still there.
4. Run the `rescue-inventory`, `rescue-edac` and `rescue-clock` collectors. Enable their hub timers. Inventory and Diagnose show the imported snapshots, and the BMC/SMBIOS comparison has real data.
5. Record the time from power-on to the rescue shell, for the evaluation.

**Pass:** steps 2–4. This closes **M4**.

### T10. Alerts reach a person

1. Copy `config/monitor.conf.example` and set an ntfy or Discord webhook.
2. Cause a harmless alert, for example by stopping `kvm-bmc-video` or pulling the capture cable. A notification arrives. Restore it, and a "cleared" notification arrives.

**Pass:** both notifications arrive. This closes **D2**.

### T11. Agent on another PC, and the agent with a live screen

1. On a second PC, follow the Hub page's setup for that OS: hub token, `/ca.crt`, MCP config. The agent lists servers and reads X9 sensors.
2. With T6 working: ask the hub agent to read the screen. It describes the live frame and refuses a stale one.
3. CMOS approval gate (needs T5): the agent proposes a CMOS clear. Refuse it first and check that nothing happens. Approving it is optional, since it repeats T5.

**Pass:** steps 1 and 2. Step 3 closes the CMOS part of **M7**.

### T12. M8 evaluation: two injected faults (needs T7, plus T6 or the BMC console)

Decide with the team which target may be crashed. Do not reboot the Debian X9 just to fill the table (`docs/eval-methodology.md`). For each fault, before injecting:

- Write a run record in the shape of `evaluation/example.json`.
- Fill in `expected_first_tests` from the catalog: `check_power_state`, `read_bmc_events`, `collect_edac`.
- Fix the recovery criterion, for example "login prompt answers over SSH".

Suggested faults:

1. **Hung OS.** On the target, `echo c > /proc/sysrq-trigger` (kernel panic). Record the agent's first suggested test. Recover with a BMC reset (T7), or pins (T5).
2. **Won't boot.** Set the next boot to a device with no bootable media, or to PXE with netboot disabled. Recover by fixing the boot device through `/mcp`, or by netbooting rescue (T8) and repairing.

Then run `python3 evaluation/score.py runs.json --output report.json`, and keep the report and raw evidence.

**Pass:** two reviewed hardware runs with time to recovery and first-test correctness. This closes **M8**.

## 5. Everything still missing

### MVP (binding)

| ID | Missing |
|---|---|
| M1 | The no-cookie sweep passed. A temporary viewer account signed in on the live hub: read routes returned 200; power, virtual-media change, USB profile change, and keyboard socket returned 403. The account was removed. Browser visibility still needs a manual check ([USER-TODO](USER-TODO.md) item 4). |
| M2 | Opto board, wiring, polarity, interlock and pulse tests (T5). The Orange Pi pin backend (3.1) is written but untested on the hub. |
| M3 | ~~A target PXE boot.~~ Proxy mode on VLAN 1 passed T8a–T8d on the X9, 2026-12-15. Isolated mode (T8e) still needs the boot adapter. |
| M4 | Storage, NFS export, target boot, persistence marker (T9). `scripts/rescue_nfs_test.py apply` stopped on the hub before changing state: the vendor kernel has neither NFSD nor file handles. A Ganesha VFS trial failed for the same kernel reason. A compatible kernel is needed before the checklist in `plans/07-diskless-netboot/04-t9-live-test.md` can run. |
| M5 | VGA capture (3.2, T6). Hub keyboard or Pico keyboard on a target (T1/T4). |
| M6 | ~~BMC power actions~~ (timed 2026-12-15, T7). SOL works for GRUB and BIOS setup. X9 virtual-media insert/status/eject passed live through the console route with a dedicated SMB1 share; target OS recognition and checksum remain. Fan duty: X9 refuses it; try the X10DRU's BMC. No vendor other than Supermicro X9 has been seen live. |
| M7 | Screen interpretation on a live frame, CMOS approval gate on real pins (T11). A fix-action playbook exists since 2026-12-15 (hung host: propose a BMC reset, act on approval; `docs/HUNG-HOST-RECOVERY.md`) and has not yet run on the X9 (T12). |
| M8 | Both fault runs (T12). |

### Platform and direction

| ID | Missing |
|---|---|
| P2 | Capture node software and hardware (3.2, T6). |
| P3 | Pico run on hardware (T4), or T1 showing it isn't needed. Firmware 1.1 (2026-12-15) reports status back over UART; that needs GP0 wired to the hub's RX. |
| P4 | Pins (3.1, T5). |
| P5 | Boot and capture network adapters. |
| D1 | BMC power and virtual media as the preferred path (T7). |
| D2 | ~~Alert delivery~~ to a webhook passed 2026-12-15 (T10). Pointing it at a phone (ntfy or Discord) is a person's choice. |
| D3 | Built 2026-12-15 (`docs/ROUTINE-CHECKS.md`): a daily read-only sweep (`kvm-routine.timer`) with dated reports and new-finding alerts. A manual sweep completed on the hub and reported the X9 VBAT finding. When a BMC event log is nearly full, it saves the log and proposes a clear that an admin approves; that approval flow has only run on fakes. |
| D4 | Fan control on a BMC that accepts it (X10DRU), by hand and then with tuning (USER-TODO 40, 41). Built and tested on fakes 2026-12-15 (`docs/FANS.md`): auto mode end to end on a simulated X10DRU (Redfish `Chassis/Thermal` plus the X10 IPMI fan commands), advice from IPMI SDR temperatures on IPMI-only boards like the X9 (auto mode refused where the duty write is unknown or refused), and agent-proposed thermal-policy changes that an admin approves, checked after 30 min and reverted if a slower-fan change lets a sensor reach its limit. Not yet run on the X10. |

### Stretch and research

| ID | Missing |
|---|---|
| S1 / S9 | USB NCM: a target enumerating the `netboot` profile, and cable-free PXE. The software switch exists but is off. |
| S2 | The Redfish probe run on a real Redfish BMC (the X9 has none). |
| S3 | A reviewed X9 board map: the map API and SVG view exist, with no X9 map installed. |
| S4 | Software built 2026-12-15 against a simulated camera (`docs/THERMAL-CAMERA.md`): sidecar, `/api/thermal-camera/*`, region alerts, snapshots, agent tool and console tab. Missing: choosing and buying a camera, mounting it, and checking the unverified USB backend and its temperatures against a reference (the S4 items in USER-TODO.md). |
| S5 | 5G and WireGuard failover. The software half is built (`kvm-uplink`, `GET /hub/api/uplink`, `docs/UPLINK-FAILOVER.md`) and tested in network namespaces. Not yet tested with a real modem, VPS or WireGuard handshake. |
| S6 | Remote VLM, built 2026-12-15 (`docs/SCREEN-READING.md`): `read_screen` turns a BMC screenshot (or, for a server marked `capture = 1`, the capture frame) into a state, the visible text, key fields and a summary. Blank frames are recognised without a model; a cache and a rate limit bound the cost. It is evidence in hung-host recovery and the diagnostic run, and the Servers page has a Screen card. Tested on fakes only: not yet run on the X9's screenshot, and the capture path needs T6. |
| S7 | BIOS optimize mode, built 2026-12-15 (`docs/BIOS-OPTIMIZE.md`). It compares settings with a profile and plans the changes; only an admin can approve. The X9 gets a checklist and Redfish boards get pending settings. Off by default and untested on hardware. |
| S8 | Rack map with a physical layout, built 2026-12-15 (`docs/RACK.md`): admins set each rack's height and place every BMC server (and switches, PDUs, panels) at its U range; the 2D view draws the racks to scale with each server's state and power, and the 3D aisle uses the same layout. `GET`/`PUT /hub/api/racks`, versioned against overwrites, admin-only writes. Tested on fakes and in a browser against the test hub; not yet laid out for the real rack. |
| R1 / R2 / R3 | Chip sparing, JTAG and Android IR: notes or a probe only, with no hardware operation. |
| R4 | Science primer: written (docs/), done. |

### Hardware branch

No board or chassis in `hardware/` has a build or bring-up record in the repo. Each has passed its design checks only:

- the 3- and 4-input VGA switchers;
- the KVM16 VGA and USB selectors and the appliance;
- the X10DRU 3U chassis (Rev C.4).

The next step for each is ordering or cutting the first article and following its `BRING-UP.md` or `ASSEMBLY-AND-TEST.md` where it has one (the 3-input and 4-input VGA switchers do).

### Known small issues

- ~~`test_simultaneous_uploads` failed once.~~ Fixed 2026-12-15: a stalled event loop could answer 408 to a client whose bytes were waiting. There is a test that stops the server to reproduce it.
- ~~The drive client's client-IP header has no IPv6 support.~~ Fixed 2026-12-15, including the rebuilt downloads. A live IPv6 round trip is untested.
- The checked-in `config/netboot.conf` names `eth1`, which doesn't exist on the Orange Pi. For the X9 on VLAN 1, use proxy mode on `end0` (T8a).

## 6. Results (2026-12-15)

Run on the Orange Pi hub (release e194dbc, plus the fixes noted) and the X9 test server. The X9 boots UEFI on its Intel 82574L port `0c:c4:7a:01:59:96`, on VLAN 1; the router, which the team does not control, gives it 100.69.0.117 and the hub 100.69.0.120/23.

| Test | Result | Notes |
|---|---|---|
| T0 step 1 | Pass | No failed units; kvm-web, kvm-hub, kvm-usb, kvm-bmc-video, kvm-stream and caddy active. |
| T0 step 4 | **Pass** | Without a cookie, all 31 changing routes in API-CATALOG.md answered 401, and so did `/control`, `/ws/client` and WHEP (as WebSocket upgrades and as a POST). |
| T0 steps 2–3 | Partial | Admin sign-in and read APIs passed. A temporary viewer account could read files, capabilities and virtual-media status (200); power, virtual-media change, USB profile change and the keyboard WebSocket were refused (403). The account was removed. The browser's hidden controls and the exact `verify_auth.sh` script remain unchecked. |
| T7 power | **Pass** | Through `ipmitool` from the hub. ACPI soft-off 12 s to "off". Power on: 3 s to "on", 56 s until Debian answers ping. Reset: ping lost after 5 s, back after 48 s. |
| T7 SOL | Pass | Shows BIOS setup and GRUB at 115.2 kbps. |
| X9 screenshot | **Pass** | kvm-mcp `console_screenshot` (ATEN `CapturePreview.cgi`) returned a 1024×768 PNG of the X9's Debian login screen in a few seconds. This closes the "screenshot CGI unverified" note. |
| T7 boot device | Partial | `bootdev bios` works. `bootdev pxe`, with or without `options=efiboot`, is ignored by this board, so netboot used the BIOS one-time boot override. |
| BMC sidecar | **Pass** | `kvm-bmc` set to `PREFER=ipmi`, `IPMI_DRIVER=supermicro-x9`, power actions off. Through kvm-web: health (BMC firmware 3.19, power on), 18 sensors (temperatures, fan RPM) and the event log. With `KVM_BMC_VERIFIED=1` (a drop-in on the hub), `/api/capabilities` reports the BMC and the fan controller answers in `advise` mode with control off. Its unit also needed `/var/lib/kvm/fans`, which b8853c6 now declares. |
| T8a | **Pass** | Empty catalog: UEFI PXE → proxy offer → `snponly.efi` → menu → "No netboot images are registered. Booting from the local disk." |
| T8b | **Pass** | Debian netinst kernel and initrd straight from deb.debian.org reached the installer's language screen. |
| T8c | **Pass** | Ubuntu 26.04 live server stored on the Pi's SD card: the 2.9 GB ISO went to the X9 in about 40 s (about 70 MB/s), and the installer's first screen appeared. |
| T8d | **Pass** | Alpine 3.24 rescue bundle, built for the LAN, served from `/var/lib/kvm/rescue/alpine`: 64 packages from the hub's repository, overlay applied, `kvm-rescue` login prompt. With netboot disabled through `PATCH /api/netboot`, both boot services stopped and the X9's PXE got no offer. Both boots logged `df: /tmp/rescue.apkovl.tar.gz: can't find mount point` before OpenRC started; the boot was not affected. |
| Release 97f5a00 | **Pass** | All seven merged features deployed to the hub. All units active, `caddy validate` passes with the new `/api/audit/internal` block, the tmpfiles folders exist, and kvm-web writes `/run/kvm/audit.token`. |
| `kvm-hub-lan` | **Pass** | Enabled once with `systemctl enable --now kvm-hub-lan`. It put `-s 100.69.0.0/23 -i end0` and `-s 100.69.0.120/32 -i lo` ACCEPT rules ahead of `ts-input`. The temporary MAC rules were then removed. The hub reached its own LAN address (HTTPS 302), and the X9 loaded the boot menu over HTTP through the guard alone. |
| `ADDR=auto` | **Pass** | `ADDR=auto` and `NETBOOT_HTTP_HOST=auto:8001` in `/etc/pikvm/netboot.conf`. kvm-netboot published `100.69.0.120:8001`, `GET /api/netboot` reported `hostStatus: ok`, and the X9 netbooted the rescue bundle again from that address. |
| iSCSI (release 7b988c9) | **Pass** | Turned on for the test with `tgt` 1.0.85 and `ADDR=auto`. A 64 MiB LUN was exported as `iscsi:100.69.0.120:::1:iqn.2026-12.lan.kvm-hub:live-test`, with an ACL for the X9 only. The portal was bound to `100.69.0.120:3260` alone, and `kvm-iscsi` exported the LUN again after a tgt restart. Then turned off again and the LUN deleted. No target has booted from a LUN yet. |
| Video token, internal audit | Partial | Without a cookie, `/api/video/token` and a WHEP POST with no token, a made-up token, or an encoded `..` path all got 401. `/api/audit/internal` got Caddy's 404 from outside. A signed-in session obtained a real WHEP token after release `5a11e4903b64`; logout ended the session. The token has not been used to negotiate a stream. The Activity API contains the live `kvm-mcp` mount/eject and `kvm-hub` routine records. |
| T8e | Not run | Needs the USB Ethernet adapter. |
| T10 | **Pass** | `kvm-monitor` posted to a webhook listener on the hub. Stopping kvm-web raised "Hub status unavailable"; starting it sent "cleared". It also raised a real alert: `fleet:x9-lab:vbat`. |
| T1–T6, T9, T11, T12 | Not run | Need parts, a person's password or a team decision; see [USER-TODO.md](USER-TODO.md). |

Fixed on the way, all on `main`:

- **iSCSI refused to work with `ADDR=auto`.** The two features were built apart. The helper now reads the address kvm-netboot publishes. This was found after the deploy; release 7b988c9 has it.

- **iPXE hung on the X9.** The full `ipxe.efi` hung at "Configuring (net0 …)" on two of four boots. UEFI clients now get `snponly.efi`, which uses the firmware's network driver and worked every time after (0b72cbf).
- **kvm-monitor never started on the hub.** Its `ReadWritePaths=/var/lib/kvm/alerts` did not exist on a hub installed before install.sh made it. tmpfiles.d now declares every such folder, and release activation applies it (b8853c6).
- **The rescue builder refused the LAN**, which is numbered from 100.64.0.0/10. It now accepts RFC 6598 space. `rescue-inventory-report` lacked `eol=lf` and shipped with CRLF from a Windows checkout (743f1ee).
- **The hub cannot reach its own LAN address, and LAN clients cannot reach the hub,** because Tailscale drops 100.64.0.0/10 from any other interface. During the tests, two temporary iptables rules let the X9's MACs in. The `kvm-hub-lan` service is the lasting fix.

## 7. Work that needs no hardware access (2026-12-15)

Software that can be built and tested on fakes now, without the hub, the X9 or new parts. Grouped by what it touches; the source of each is in brackets.

**Status (2026-12-15, late).**

- **Done on `codex/mvp-followups` (Aarav):** items 1, 3, 5, 8, 10, 12 and 17; also item 2's kvm-web proxy and BMC-tab control (`cf80c49`, `684e3fd`). The X9's firmware reports virtual-media IDs `0` and `1`; `5a11e49` supports both that and the older `1`/`2` layout. Deployed as `5a11e4903b64`. A signed-in insert/status/eject cycle through the new route passed with `smb://192.168.50.2/vmedia/probe.iso`: `VMCOMCODE=001`, CD status `255 → 4 → 255`. The dedicated read-only SMB share remains on `end0.10`, and `[x9-lab]` is back to `access=read`. The X9 OS still needs to verify `srN` and the image checksum.
- **Done on `claude/mvp-followups-rest`:** items 2, 4, 6, 9, 11, 13, 14, 15 and 16. Each was tested on fakes; item 16 was also tested with a real route switch between network namespaces. Notes:
  - **Item 2:** a "BMC virtual media" card on the hub's Servers page, using `GET`/`POST /hub/api/vmedia/<server>`. The kvm-web BMC tab now forwards to this API through `GET`/`POST /api/bmc/virtual-media`.
  - **Item 4:** kvm-hub and kvm-mcp still write their JSONL files, and also post each record to the console log.
  - **Item 16:** `docs/UPLINK-FAILOVER.md`.
- **Built, unverified on hardware:** item 7, on `claude/x10-oem-vmedia`. Supermicro [FAQ 32432](https://www.supermicro.com/en/support/faqs/faq.php?faq=32432) and [FAQ 33539](https://www.supermicro.com/en/support/faqs/faq.php?faq=33539) confirm that X10 (Redfish 1.0) uses `VM1/CfgCD`, `IsoConfig.Mount` and `IsoConfig.UnMount`, not the standard `VirtualMedia` URIs. They give no methods, field names or status reads, so the CfgCD fields (`Host`, `Path`, `Username`, `Password`), the `\SHARE\FILE.iso` path form and the `VM1/CD<n>` status are assumptions; `docs/BMC-VIRTUAL-MEDIA.md` lists them. The `supermicro` driver uses the OEM interface on an X10 or Redfish 1.0, and when the standard collection is missing or empty; otherwise it prefers the standard one. Tested against a fake X10 in `test_bmc_vmedia.py`. The X10DRU check is `plans/USER-TODO.md` item 42.
- **Still needs hardware:** the X10 Redfish tree and OEM virtual media (no X10 target is configured), target-side CD checksum, rescue boot/SOL and fault injection. T9's hub setup is also blocked by its vendor kernel (`CONFIG_NFSD` is unset); `rescue_nfs_test.py apply` made no state change.

### Finish what the 2026-12-15 features left open

1. **Hub page labels for the new proposal kinds.** BIOS plans and routine event-log clears show as plain "[recovery]" conversations. Add `bios` and `routine` kinds to `hub.js` (`conversationLabel`, `runReplyNote`) and `agent.py` (`_continue_as_chat`). [S7, D3]
2. **A console route and button for virtual media.** Implemented on both the Servers page and the kvm-web BMC tab; live mounting still needs the X9 test. [M6]
3. **A button that uses the WHEP video token**, for opening the stream in another player. [catalog routes]
4. **Move kvm-hub and kvm-mcp audit records to `POST /api/audit/internal`**, so the console's Activity view shows them; today each keeps its own JSONL file. [catalog routes]
5. **A narrower grant for the routine task.** Proposing an event-log clear needs the agent's `ACCESS=full`, which widens what its chat may do too. A routine-only permission would avoid that. [D3]
6. **Redfish BIOS `If-Match`/ETag** for Supermicro BMCs that need it on PATCH. [S7]
7. **Supermicro X10/X11 OEM virtual media** (`/redfish/v1/Managers/1/VM1/CfgCD`), for the X10DRU if its standard VirtualMedia is missing. [M6] *Built on fakes; unverified on hardware (`plans/USER-TODO.md` item 42).*

### Robustness

8. **Login lockout on a monotonic clock.** `src/auth.cpp` uses `time()`, so a clock step can extend or end a lockout early. The system test failed once just after WSL started. [2026-12-15 hook run]
9. **Follow a changed hub address everywhere.** `ADDR=auto` updates the menu, but iSCSI boot entries and the rescue bundle's NFS server keep the old address until re-registered or rebuilt, and `nfs-server` can fail if the hub boots before its lease. Re-register or rebuild on change, and order `nfs-server` after the address. [iSCSI, M4]
10. **Rollback leaves new units behind.** Rolling back to a release without `kvm-routine` leaves its timer failing daily. `activate_release.sh --rollback` could disable units the target release does not ship. [D3]
11. **IPv6 leftovers:** build kvm-web with `MG_ENABLE_IPV6=1` for a direct `LISTEN_ADDR=[::]`, and let the drive client accept the hub's connect-back from another of its IPv6 addresses (privacy addresses). [nbd-ipv6]
12. **`.gitattributes` `eol=lf` for `*.html`, `*.js`, `*.css`, `*.md`**, so Windows checkouts stop converting them (the rescue script broke this way). [2026-12-15]

### Smaller items

13. **An option to put the rescue shell on SOL** (`console=ttyS1,115200` per target), so the agent can use it and boot timing can be read over IPMI. [M4]
14. **Mask `rpcbind`** when the hub serves NFSv4 only. [M4]
15. **A T12 fault-run harness:** script both injected faults and their scoring against the fake X9, so the live run is one command. [M8]
16. **WireGuard failover (S5), software half:** the tunnel config, health check and switch-over, testable in network namespaces. The 5G modem stays hardware.
17. **Stale text:** `services/kvm-bmc/README.md` still says power is the only write the sidecar makes.

Everything else in section 5 needs the hub, the X9, a person's password or decision, or new parts.
