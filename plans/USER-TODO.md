# Things only a person can do

Written 2026-12-15, after the hardware test pass on the X9 and the Orange Pi hub. Each item says why it needs you, and which test or plan row it unblocks. Results of the tests that did run are in [HARDWARE-TEST-PLAN.md § 6](HARDWARE-TEST-PLAN.md#6-results-2026-12-15).

## Now

1. **Change the hub's `sshin` password.** It was pasted into a chat on 2026-12-15. Run `passwd` on the hub.
2. ~~**Remove Claude's temporary sudo rule.**~~ Removed by Claude at the end of the 2026-12-15 session, with its expiry timer.
3. **Check the X9's CMOS battery.** The hub monitor raised `fleet:x9-lab:vbat`: the X9's BMC flags its battery sensor. A flat CMOS battery loses BIOS settings at power loss, which may be why a saved BIOS change did not stick (item 7).

## Tests that need a password typed by you

4. **T0 steps 2 and 3.** `bash scripts/verify_auth.sh https://orangepi4pro.taild8fc1b.ts.net admin` prompts for the admin password. Then make a `viewer` account, sign in with it, and check that keyboard, mouse, uploads, power and the BMC console are refused or hidden. Step 4, the no-cookie sweep, passed.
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
16. **Who may pick the `quiet` fan profile.** The role table says quiet overrides are admin-only, but `/api/bmc/fans` already lets an operator choose `quiet`, and the new `/api/bmc/thermal-policy` does the same for consistency. Say if `quiet` should need an admin on both.
17. **Turn on iSCSI, if wanted.** It passed a live test on 2026-12-15 and was turned off again (`ISCSI_ENABLE=0`, tgt installed but stopped and disabled). To use it, set `ISCSI_ENABLE=1` and `ISCSI_ALLOWED_INITIATORS` in `/etc/pikvm/netboot.conf` and run `sudo systemctl enable --now tgt kvm-iscsi`. The LUNs live on the SD card unless `ISCSI_ROOT` points at other storage.
18. **Keep the BMC sidecar as configured.** On 2026-12-15 `/etc/kvm/bmc.conf` was set to read the X9 over IPMI (`PREFER=ipmi`, `IPMI_DRIVER=supermicro-x9`, power actions off), and a drop-in, `/etc/systemd/system/kvm-web.service.d/bmc-verified.conf`, sets `KVM_BMC_VERIFIED=1` so the console shows the BMC tab. The old file is `/etc/kvm/bmc.conf.pre-sidecar-20261215`. To turn on BMC power buttons in the console, set `POWER_ACTIONS=1` yourself.

## Left on the hub after 2026-12-15

19. ~~**Deploy the iSCSI `ADDR=auto` fix.**~~ Deployed as release 7b988c9 and tested live on 2026-12-15.
20. **Check a real WHEP video token.** Every refusal was checked live: no token, a made-up one, a path outside `/whep/`. What is left needs a signed-in session. Call `GET /api/video/token`, then POST an SDP offer to the returned `url` with no cookie. It should get past auth (anything but 401), which shows that Caddy's `forward_auth` passes the query string and that MediaMTX ignores it.
21. **Alerts: give `kvm-monitor` a real destination.** For T10, `/etc/kvm/monitor.conf` was created to post to a test listener on the hub. The monitor is now stopped with `ENABLED=0`. Point `WEBHOOK_URL` at ntfy or Discord (D2), set `ENABLED=1` and run `sudo systemctl enable --now kvm-monitor`. It will keep alerting on the X9's `vbat` sensor until item 3 is dealt with.
22. **Test leftovers.** The SOL logger, the webhook listener and the X9 boot-device flag were cleared on 2026-12-15. The logs `~/x9-sol.log`, `~/webhook.log` and `~/t7.log` are still in the hub's home folder. The test downloads in `/var/lib/kvm/images/` (Ubuntu ISO 2.9 GB, kernels) and `/var/lib/kvm/rescue/alpine` (353 MB) back the netboot menu entries; delete them, and the entries, if netboot is turned off.
