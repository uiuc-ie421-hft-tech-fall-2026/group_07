# Things only a person can do

Written 2026-12-15, after the hardware test pass on the X9 and the Orange Pi hub. Each item says why it needs you, and which test or plan row it unblocks. Results of the tests that did run are in [HARDWARE-TEST-PLAN.md § 6](HARDWARE-TEST-PLAN.md#6-results-2026-12-15).

## Now

1. **Change the hub's `sshin` password.** It was pasted into a chat on 2026-12-15. Run `passwd` on the hub.
2. ~~**Remove Claude's temporary sudo rule.**~~ Removed by Claude at the end of the 2026-12-15 session, with its expiry timer.
3. **Check the X9's CMOS battery.** The hub monitor raised `fleet:x9-lab:vbat`: the X9's BMC flags its battery sensor. A flat CMOS battery loses BIOS settings at power loss, which may be why a saved BIOS change did not stick (item 7).

## Tests that need a password typed by you

4. **T0 browser check.** A temporary `viewer` account passed live API checks on 2026-12-15: reads returned 200; power, virtual-media change, USB profile change and the keyboard socket returned 403. It was removed. In a browser, still check that keyboard, mouse, uploads, power and the BMC console controls are hidden or refused. The exact `verify_auth.sh` script remains to be run if desired; admin sign-in and its read APIs were exercised separately.
5. **T11 step 1: an agent client on a second PC.** A hub token is an access key, so create it yourself on the Hub page, then follow the page's setup for that PC (`/ca.crt`, MCP config). Check that the agent lists servers and reads X9 sensors. Revoke the token afterwards if it was only for the test.

## X9 settings

6. **Boot order, if netboot should be automatic.** Netboot was tested with the BIOS one-time boot override (Save & Exit → "UEFI: IP4 Intel 82574L", first entry, MAC …:59:96). For unattended netboot, move that entry above the disk in Boot → Boot Option Priorities. The BMC's `bootdev pxe` (legacy or `options=efiboot`) was ignored on this board.
7. **Legacy PXE, only if you want BIOS-mode netboot.** Advanced → PCIe/PCI/PnP → "Launch PXE OpROM policy" is UEFI only. Setting it to Legacy only and saving did not survive the reboot (see item 3). UEFI netboot works, so this is optional.

## Network

8. **A stable address for the X9, for rescue with NFS (T9).** The rescue bundle's NFS export allows exactly one address. The router gave the X9 100.69.0.117 each time today, but it is not reserved. Ask whoever runs the router for a reservation, or move the X9 to an isolated boot VLAN on the switch (T8e, needs the USB Ethernet adapter).
9. **Tailscale or Cloudflare.** The LAN (100.69.0.0/23) sits inside Tailscale's 100.64.0.0/10, so Tailscale drops LAN traffic to the hub. The `kvm-hub-lan` service, enabled on the hub on 2026-12-15, fixes that while Tailscale stays. If the team moves to Cloudflare Tunnel instead, start the proposed "Cloudflare Tunnel access" session.

## Parts and wiring

10. **Opto board, wiring and polarity (T5, M2, P4).** The Orange Pi pin backend is written; it needs the board to test.
11. **Capture node and VGA capture (T6, P2, M5).** Needed for screen reading (T11 step 2) and video alerts.
12. **Pico wiring (T4, P3).** Firmware 1.1 reports its state back to the hub: wire the Pico's GP0 (UART TX) to the hub's UART RX as well as GP1 to TX. Then work through `firmware/pico-hid/README.md` "First checks".
13. **USB Ethernet adapter (T8e, P5).** Only for isolated-mode netboot.

## Decisions

14. **T12 fault runs.** The X9 is the test device, so it may be crashed. Fault 1 needs a login on the X9 to run `echo c > /proc/sysrq-trigger`; the recovery playbook (`docs/HUNG-HOST-RECOVERY.md`) then proposes the BMC reset. Give the hub an `os_check` for `[x9-lab]` first, for example `ssh:100.69.0.117`.
15. **Keep proxy netboot running on the hub, or turn it off.** It is on now, in proxy mode with `ADDR=auto`, answering only the X9's two MACs, and the menu holds Debian, Ubuntu and the Alpine rescue. Turn it off from the Boot page, or with `PATCH /api/netboot {"enabled":false}`. Earlier configs: `netboot.conf.pre-proxy-20261215` (before proxy mode), `netboot.conf.pre-auto-20261215` (fixed address).
16. **Who may pick the `quiet` fan profile.** Decided on 2026-12-19 in [#194](https://github.com/ShadoHax/ie421fa26/issues/194). Operators and admins may select `quiet` on both `/api/bmc/fans` and `/api/bmc/thermal-policy`. Automatic takeover and above-default temperature targets require an admin.
17. **Turn on iSCSI, if wanted.** It passed a live test on 2026-12-15 and was turned off again (`ISCSI_ENABLE=0`, tgt installed but stopped and disabled). To use it, set `ISCSI_ENABLE=1` and `ISCSI_ALLOWED_INITIATORS` in `/etc/pikvm/netboot.conf` and run `sudo systemctl enable --now tgt kvm-iscsi`. The LUNs live on the SD card unless `ISCSI_ROOT` points at other storage.
18. **Keep the BMC sidecar as configured.** On 2026-12-15 `/etc/kvm/bmc.conf` was set to read the X9 over IPMI (`PREFER=ipmi`, `IPMI_DRIVER=supermicro-x9`, power actions off), and a drop-in, `/etc/systemd/system/kvm-web.service.d/bmc-verified.conf`, sets `KVM_BMC_VERIFIED=1` so the console shows the BMC tab. The old file is `/etc/kvm/bmc.conf.pre-sidecar-20261215`. To turn on BMC power buttons in the console, set `POWER_ACTIONS=1` yourself.

## Left on the hub after 2026-12-15

19. ~~**Deploy the iSCSI `ADDR=auto` fix.**~~ Deployed as release 7b988c9 and tested live on 2026-12-15.
20. **Check a real WHEP video token.** Every refusal was checked live: no token, a made-up one, a path outside `/whep/`. What is left needs a signed-in session. Call `GET /api/video/token`, then POST an SDP offer to the returned `url` with no cookie. It should get past auth (anything but 401), which shows that Caddy's `forward_auth` passes the query string and that MediaMTX ignores it.
21. **Alerts: give `kvm-monitor` a real destination.** For T10, `/etc/kvm/monitor.conf` was created to post to a test listener on the hub. The monitor is now stopped with `ENABLED=0`. Point `WEBHOOK_URL` at ntfy or Discord (D2), set `ENABLED=1` and run `sudo systemctl enable --now kvm-monitor`. It will keep alerting on the X9's `vbat` sensor until item 3 is dealt with.
22. **Test leftovers.** The SOL logger, the webhook listener and the X9 boot-device flag were cleared on 2026-12-15. The logs `~/x9-sol.log`, `~/webhook.log` and `~/t7.log` are still in the hub's home folder. The test downloads in `/var/lib/kvm/images/` (Ubuntu ISO 2.9 GB, kernels) and `/var/lib/kvm/rescue/alpine` (353 MB) back the netboot menu entries; delete them, and the entries, if netboot is turned off.

## The four features built on 2026-12-15 evening

Deploy `main` to the hub first (it has all four). Each item needs the hub with sudo, and the X9.

23. **T9, rescue with a network disk (M4).** On 2026-12-15, `rescue_nfs_test.py apply` stopped before changing state: the Pi's `6.6.98-vendor-sun60iw2` kernel has `# CONFIG_NFSD is not set`. A Ganesha 6.5 VFS trial also failed to export the ext4 directory (`Function not implemented`) because this kernel has `# CONFIG_FHANDLE is not set`. The trial packages and files were removed. A kernel with NFSD or file handles is needed before the export can run. Then follow `plans/07-diskless-netboot/04-t9-live-test.md`: boot rescue, `rescue-work mount`, write a probe, reboot into rescue again, check the probe, run the collectors, look at Inventory and Diagnose, and time power-on to the shell. Netboot is already on. Undo: `… rescue_nfs_test.py undo`.
24. **BMC virtual media (M6).** The hub now has a dedicated share at `/var/lib/kvm/vmedia-test`, served to the X9 alone on `192.168.50.2:445`, and `[x9-lab]` has `vmedia_sources = smb://192.168.50.2/vmedia/`. A small `probe.iso` was inserted and ejected through the BMC tab route on 2026-12-15; the X9 BMC returned `VMCOMCODE=001` and CD status `255 → 4 → 255`. The target is back to `access=read`, so another insert needs a deliberate temporary `access=control` grant. Remaining:
    - While an image is inserted, on the X9 OS check that a new `srN` appears and its sha256 matches the hub's ISO (`probe.iso` SHA-256: `8d9179bca9278e1beac4ec20298cafe0bc4db39c1dee056cd087f31039a04c24`).
    - If retaining the share is unnecessary, undo with `sudo bash /opt/pikvm/scripts/bmc_vmedia_share.sh undo` and remove `vmedia_sources` from `[x9-lab]`.

    The share is SMB1, the only protocol the X9's BMC speaks. It is limited to the BMC's address on the BMC VLAN and is read-only.
25. **The daily routine check (D3).** The timer was enabled and active after deployment. A manual `systemctl start kvm-routine.service` completed with `Result=success` on 2026-12-15 and wrote `/var/lib/kvm/agent/routine.json`. The Activity API shows the sweep with one new `x9-lab:attention:vbat` finding; it also shows the successful `mount_virtual_media` and `unmount_virtual_media` records from `kvm-mcp`. The Servers page card still needs a person to inspect it. Event-log clear proposals require the separate `ROUTINE_CLEAR_GRANT=1` plus target `access=full`; admin approval remains required.
26. **BIOS optimize mode (S7).** Do this after item 3 (the battery), since a saved BIOS change was already lost once.
    - Open `/bios.html`, turn the mode on (admin), and record the X9's settings from BIOS setup.
    - Compare with the `netboot` profile and propose. Approve on the Hub page, then follow the checklist in the BMC console.
    - Do a full power cycle, record the settings again, and press Verify.
27. **Decide the PXE OpROM value in the `netboot` profile.** It recommends `uefi`, which matches how the X9 netboots today. On 2026-12-15 it was set to Legacy only, which did not stick.
28. **Decide how much access the routine task gets.** The software now has `ROUTINE_CLEAR_GRANT=1` for approved routine clears without widening chat access. It is off by default; the X9 target also needs `access=full` before a clear can be proposed, and an admin must approve each clear. Leave the grant off until that policy is chosen.
29. **Virtual-media share scope decided:** use the dedicated `/var/lib/kvm/vmedia-test` folder (`--dir`), not the full boot-image collection. It holds only `probe.iso` for the live test; add an installer there only when needed.

## The no-hardware follow-ups (2026-12-15, late)

These come from `claude/mvp-followups-rest` and `codex/mvp-followups`. Deploy them first, then run `scripts/hub_refresh.sh` so that Caddy picks up the new `X-KVM-Hub-IP` header.

30. **Read the X10's Redfish tree, so virtual media can be built for it** (plan § 7, item 7). The hub currently configures only `[x9-lab]`; it has no X10 address or credentials. The command asks for the X10 BMC password; type it yourself:

    ```
    curl -sk -u ADMIN https://<x10-bmc>/redfish/v1/Managers/1 | python3 -m json.tool
    ```

    Save the output, and the `VirtualMedia` link or any `Oem` → `Supermicro` virtual-media links it lists, to a file for the next session.
31. **The rescue shell on SOL.** In the X9's BIOS, turn on Serial Port Console Redirection on the port that SOL uses (usually COM2 = `ttyS1`) at 115200. Then:
    - Run `sudo python3 /opt/pikvm/scripts/rescue_nfs_test.py apply --serial-console ttyS1,115200`.
    - Boot rescue.
    - `ipmitool … sol activate` should show the kernel log and a login prompt.
    - `--serial-console off` removes it.
32. **Re-run `rescue_nfs_test.py apply` once after deploying.** This orders `nfs-server` after the hub's address and masks `rpcbind`/`rpc-statd` while the test export is up. Afterwards:
    - `systemctl is-enabled rpcbind.socket` should print `masked`.
    - After `undo`, it should be back to what it was before.

    To check that the address is followed, renew the hub's lease with a different address (or change its reservation), then confirm that the iPXE menu, the iSCSI portal (`tgtadm --mode target --op show`) and `/etc/nfs.conf.d/kvm-rescue.conf` all moved.
33. **T12 with the harness.** Do this after T9 works. First a dry run:

    ```
    python3 evaluation/fault_run.py hung-os --hub https://<hub> --server x9-lab --expect <reviewed tests> --inject "<command>" --cookie-file <file> --out runs/t12-1
    ```

    Then run it again with `--yes`. It never approves anything itself: approve on the Hub page when it says so. Score with `fault_run.py score` (`evaluation/README.md`).
34. **IPv6 on the hub, if wanted.** Set `LISTEN_ADDR=[::]` only behind a firewall: it exposes HTTP on every address. Mount a drive from a PC that reaches the hub over IPv6. The hub's log should say "Dialling from <the address the PC used>", and the mount should work even while the hub has privacy addresses.
35. **S5, the hardware half.** Buy or choose the 5G modem and a VPS. Set up `wg-quick@wg0` with `PersistentKeepalive = 25`, then follow `docs/UPLINK-FAILOVER.md`:
    - `/etc/kvm/uplink.conf` with `ENABLE=1` and `TARGET`;
    - `systemctl enable --now kvm-uplink`.

    Then unplug the site LAN and time how long until the console works again (the plan says under 60 s). Plug it back in and confirm that traffic returns to the LAN.

## Screen reading (S6, 2026-12-15)

From `claude/s6-vlm` (`docs/SCREEN-READING.md`). Deploy it first. The hub agent's provider must be set, and for a local endpoint `SCREEN_MODEL` must name a vision model. Each read costs one model call unless the screen is blank or unchanged.

36. **Read the X9's screen in BIOS setup.** Reboot the X9 into setup (Del during POST, through the BMC console). Then, on the Servers page's **Screen** card, pick `x9-lab` and press **Read screen**. Check that:
    - the state is `bios_setup`;
    - the text lines match the screen;
    - `selected_item` names the highlighted entry.

    Also try it with the browser BMC console open: the reading should say it came from the `hub browser console`.
37. **Read it at GRUB and at a login prompt.** Read the screen again at the GRUB menu (expect `bootloader`, with the highlighted entry) and at the text login prompt (expect `login_prompt`, and `hostname` if the prompt shows one). Then leave the server idle until its display sleeps and read once more. Expect `blank_or_asleep` with `method` `local` or the "no preview" note, and no model call. Note any misreadings and the confidence of each, and press **Read screen** twice on an unchanged screen to confirm that the second answer is `cached`.
38. **Ask the hub agent.** In a Hub page chat, ask "what is on x9-lab's screen?". It should call `read_screen`, and the audit log (Activity) should show a `read_screen` record with the state but no screen text. If you use a local endpoint, try it once without `SCREEN_MODEL` too: the reading should say that the model cannot read images.
39. **Later, on VGA capture (after T6).** Set `capture = 1` in the X9's section of `/etc/kvm/bmc-targets.ini` and restart kvm-hub. Repeat 36 and 37 with `source` `capture` (through the agent: "read x9-lab's screen from the capture"). Note whether a black capture frame is caught locally: JPEG frames are checked on the hub only when `python3-pil` is installed.

## Fan control on the X10DRU (D4, `claude/d4-fan-tuning`)

40. **Auto mode on the X10DRU, by hand.** In `/etc/kvm/bmc.conf` on the hub, point the sidecar at the X10's BMC with `PREFER=redfish` and leave `FAN_CONTROL=0`. Then:
    - `python3 /opt/pikvm/services/kvm-bmc/probe.py --snapshot` should list the CPU, PCH, DIMM, system and peripheral temperatures with `upper_critical`, and the FAN rows. If it lists none, note which Redfish paths the BMC has.
    - Check the fan commands by hand (type the password yourself): `ipmitool -I lanplus -H <x10-bmc> -U ADMIN -E raw 0x30 0x45 0x00` prints the mode (`01` = full). Note it.
    - Watch the BMC tab's Advise only recommendations for a while at idle and under load (for example `stress-ng --cpu 0` on the host).
    - Set `FAN_CONTROL=1`, restart `kvm-bmc` and click Hub controls (admin). The BMC should switch to full mode, and the duties should follow the temperatures. Check the fans audibly and their RPM on the BMC tab.
    - Then test each hand-back: click BMC decides; unplug the BMC's network cable for 30 s (stale telemetry); and `systemctl stop kvm-bmc`. Each time, `raw 0x30 0x45 0x00` should print the mode you noted.
41. **Let tuning propose a change.** Leave the hub in control for at least an hour with some load. On the BMC tab, open Tuning suggestion, tick Allow tuning proposals, then click Propose for approval (or ask the hub agent "is there a fan tuning change worth making?"). Approve it on the Hub page. Thirty minutes later the plan on `GET /hub/api/thermal` should say `verified`. If it says `reverted`, note which sensor reached its limit.

## X10 virtual media (plan § 7 item 7, `claude/x10-oem-vmedia`)

42. **Try the X10 OEM virtual media on the X10DRU** (plan § 7, item 7; `docs/BMC-VIRTUAL-MEDIA.md`, "Supermicro X10"). It is built on `claude/x10-oem-vmedia` and tested only on a fake X10; the CfgCD field names, the `\SHARE\FILE.iso` path form and how a mounted CD shows up are guesses. Each `curl` asks for the X10 BMC password; type it yourself.
    1. Read the tree and save both outputs for the next session (item 30 covers the first):

       ```
       curl -sk -u ADMIN https://<x10-bmc>/redfish/v1/Managers/1 | python3 -m json.tool
       curl -sk -u ADMIN https://<x10-bmc>/redfish/v1/Managers/1/VM1/CfgCD | python3 -m json.tool
       ```

       Check that `CfgCD` has `Host`, `Path`, `Username` and `Password` (or other spellings), and which `Actions` it lists.
    2. Set up the share for the X10's BMC address: `sudo bash /opt/pikvm/scripts/bmc_vmedia_share.sh setup --bmc <x10-bmc> --iface <iface>`. Put a small ISO in it. Add an `[x10]` section to `/etc/kvm/bmc-targets.ini` with `vmedia_sources = smb://<hub addr>/vmedia/` and, for the test only, `access = control`.
    3. Mount it, then read the status:

       ```
       cd /opt/pikvm/services/kvm-mcp
       sudo python3 server.py --call mount_virtual_media '{"server": "x10", "image": "smb://<hub addr>/vmedia/<small>.iso"}'
       sudo python3 server.py --call virtual_media_status '{"server": "x10"}'
       ```

       Expect `"method": "redfish-smc-oem"` and `"inserted": true`. Save the status's `bmc_fields`, and `curl … /redfish/v1/Managers/1/VM1` while it is mounted.
    4. Boot it: reset the X10, press F11 at POST and pick the virtual CD-ROM. The ISO's boot menu should appear.
    5. Unmount, then set `access` back:

       ```
       sudo python3 server.py --call unmount_virtual_media '{"server": "x10"}'   # "inserted": false
       ```

    If a step fails, save the error and the `curl` outputs; the fix is probably a field name or the path form.

## Power supplies and server info (`claude/psu-overview`)

43. **Check the power supply summary and answer the server-info questions** (`docs/HARDWARE-PROFILES.md`). Built and tested against fake BMCs. Live, the X9's `PS1 Status` was read (`Presence detected`). These items may need renumbering when the branch merges.
    1. **Count the X9's supply bays.** Look at the back of the X9 and note the chassis label (a part number with an R before the wattage, such as `-R700`, means redundant). On the Servers page, click the x9-lab card's **Info** triangle and answer the chassis and power supply questions, then confirm or skip the rest (fans, VGA capture). The card should then read, for example, "1 of 2 detected · 1 OK, 1 not detected" (attention) or "1 of 1 detected · 1 OK".
    2. **Fault decode, on a redundant box only.** With the server running on its other supply, unplug one supply's power cord for a minute. The card should show that supply as a fault ("input lost") and the server in attention. Plug it back in; the fault should clear on the next check, with the event kept as detail. Do not do this on a single-supply server.
    3. **X10 supplies.** Once the X10 is configured on the hub, check whether its card lists `PS1 Status`/`PS2 Status` (IPMI) or Redfish supplies, and whether an empty bay shows as "not detected".
    4. **AI lookup with a real key.** With a key or local endpoint saved on the Hub page, open a server's info panel and press **Look up with AI** (or enter a board model, which starts one). Check that the guesses are marked "AI guess · unconfirmed", that nothing you entered was replaced, and that Activity shows a `lookup_hardware_profile` record with the model but no key. Without a key, sign in again: the "To turn on AI features" banner should show once and go away when dismissed.
    5. **Rack view.** On the console's rack view, a server with open questions shows a ⚠ in its 2D label and its 3D faceplate; clicking it (or "Fill in server info" in the 3D detail) opens the panel on the Servers page.
44. **X10 boot tests from the hub's image share (no disk, no host network).** On 2026-12-16 the X10's BMC (firmware 3.27, no Redfish virtual media) mounted ISOs from the hub's SMB share (`/var/lib/kvm/vmedia-test`, now open to `192.168.50.11` and `.12`) through its web interface (`/cgi/op.cgi`: `config_iso`, `mount_iso`, `vm_status`), and booted the Ubuntu Server ISO to its installer. That was done by hand; `claude/x10-vmedia` makes the hub's `supermicro` driver do it (method `aten-web-cgi`), and makes `driver = auto` pick `supermicro` for the X10 instead of `supermicro-x9`. Tested on fakes only. Remaining:
    0. **Check the hub does it** (after that branch is deployed; `docs/BMC-VIRTUAL-MEDIA.md`, "Live check on the X10"). Set `[x10]` back to `driver = auto` (or `supermicro`) in `/etc/kvm/bmc-targets.ini` and `sudo systemctl restart kvm-hub`. The x10 card on the Servers page should say `BMC supermicro` (x9-lab still `supermicro-x9`). Then `cd /opt/pikvm/services/kvm-mcp` and `sudo python3 server.py --call mount_virtual_media '{"server": "x10", "image": "smb://192.168.50.2/vmedia/hello-x10.iso"}'`: expect `"method": "aten-web-cgi"` and `"inserted": true`. Check `virtual_media_status` (if it fails, save its `detail`: the real `vm_status` reply), then `unmount_virtual_media`.
    1. **Hello world on a RAM disk: passed 2026-12-16.** `hello-x10.iso` (Ubuntu kernel plus a busybox RAM disk, built on the hub; it needs both a BIOS and a UEFI El Torito entry, since the X10 boots the virtual CD in legacy mode) wrote `hello world` to a tmpfs file, read it back and printed `RESULT: PASS`, 12 CPUs (Xeon E5-2643 v3) and 161,858 MiB.
    2. **Memtest: not needed** (the user's call, 2026-12-16). memtest86+ 6.10 ran for about 10 minutes with 0 errors before the X10 was powered off; `memtest-x10.iso` stays in the share if it is ever wanted.
    3. **Later: write hello world to a network disk.** Not possible yet: the X10DRU-XLL has no onboard LAN, so the host has no network until the Ultra riser NIC (AOC-UR-i4G or similar) is in. Then boot the RAM disk image with a network-disk client, attach one of the hub's iSCSI/NBD exports, write `hello world` to it, reboot, and read it back from the hub side to prove it persisted.
    4. **Boot from the Intel 1.2 TB NVMe card** in a riser (bracket on the `hardware` branch). A RAM-disk probe on 2026-12-16 saw it as `8086:0953` (DC P3600/P3700 family) at `82:00.0`, link x4, with BIOS 2.0 (02/11/2016) booting in legacy mode, 2 sockets and 12 CPUs (Hyper-Threading off). Debian 13 with XFCE is being installed onto it from the hub's share.
    5. **Not for the codebase: the hub's temperature guard.** While the X10 sits on an open testbench, a throwaway guard runs on the hub (`claude-temp-guard`, a transient systemd unit running `/var/tmp/temp-guard-bin/tempguard.py`, log `/var/log/kvm/temp-guard.log`): fans to full at 85 °C, soft shutdown at 95 °C, hard off 60 s later. It exists only because the bench may not move enough air over the add-in cards and heatsinks. **Do not port it into the repository or the hub's services**; the hub's fan control (`kvm-bmc`, D4 tuning) is the real mechanism. It stops when the hub reboots, or with `sudo systemctl stop claude-temp-guard`.

## Two BMC consoles at once (`claude/multi-bmc-console`)

45. **Open both consoles and check the X9 is view only.** Built and tested against two fake ATEN BMCs; not yet run live. It needs `x10` (driver `auto` or `supermicro`, `access = control`) and `x9-lab` (`access = read`) in `/etc/kvm/bmc-targets.ini`, the new `/bmc-video-servers` route in the hub's Caddyfile, and `sudo systemctl restart kvm-bmc-video caddy`.
    1. **Both at once.** Sign in as an operator. Open `https://<hub>/#console=x10` in one tab and `https://<hub>/#console=x9-lab` in another. Both should show their server's screen; the bottom bar's **Server** picker names each, and the status reads `BMC console · x10` and `BMC console · x9-lab`.
    2. **The X9 is view only.** In the X9 tab the BMC page says `· view only`, the bar says "View only: keyboard and mouse do not reach x9-lab", and there is no Wake button. Click into the picture and type, and move the mouse: nothing may change on the X9's screen (watch it on a monitor or in the BMC's own web preview). In the X10 tab typing does reach the X10.
    3. **One viewer per server.** Open a third tab on `#console=x10`: it takes the X10 over and the first X10 tab says "in use elsewhere"; the X9 tab keeps running.
    4. **The rack.** With x10 and x9-lab placed and one marked as the IP-KVM console's machine, the legend counts two servers and nothing unplaced. Clicking the marked one opens `#console=<its name>`. If capture video is not cabled to the server shown, the hub's keyboard and mouse stay off and say why.

## S4, the thermal camera (software built 2026-12-15)

The software runs against a simulated camera; see `group_07_project-main/docs/THERMAL-CAMERA.md`. To see it before buying anything, copy `config/thermal-camera.conf.example` to `/etc/kvm/thermal-camera.conf`, set `ENABLED=1` (keep `SOURCE=fake`) and run `sudo systemctl enable --now kvm-thermal-camera`: a Thermal tab appears in the console.

46. **Choose and buy the camera.** The software expects a radiometric USB (UVC) camera of the Topdon TC001 / InfiRay P2 kind: 256×192, about USD 200 to 250. Before buying, check that the model sends temperature data over plain UVC on Linux (a 256x384 YUYV mode in `v4l2-ctl --list-formats-ext`) without a phone app or vendor command. An MLX90640 (32×24, I²C) is the cheaper fallback, but it has no backend yet. The camera needs a USB port, which means a powered hub (BOM-AND-PORTS.md).
47. **Mount it and point it at the board.** Fix it above the open chassis, or at the grille, so that the CPUs, VRMs, DIMMs and PSU are all in view. Note the distance and field of view in `docs/THERMAL-CAMERA.md`. Then set `SOURCE=uvc`, `UVC_DEVICE` and `SERVER` in `/etc/kvm/thermal-camera.conf`, run `sudo python3 /opt/pikvm/services/kvm-thermal-camera/main.py --check`, and restart the service. If `--check` says "implausible temperatures" or the frame size is wrong, the camera's layout differs from the unverified backend: save one raw frame (`ffmpeg -f v4l2 -input_format yuyv422 -video_size 256x384 -i /dev/video0 -frames:v 1 -f rawvideo frame.raw`) for the parser.
48. **Draw the regions.** With the server under load, open the Thermal tab, find each part in the picture, and add `REGION_<name>=x,y,w,h,warn_c,crit_c` lines (fractions of the frame) for at least the CPUs and the PSU. Choose thresholds after item 39, not before.
49. **Check the temperatures against a reference.** Hold a thermocouple or a calibrated spot thermometer on two or three surfaces in view (a heat sink, a DIMM, the PSU grille), and compare with the camera at the same spots. Record the offsets and the emissivity the camera assumes. Then set the thresholds, and the monitor will alert on them (`thermal_camera:<region>`).
