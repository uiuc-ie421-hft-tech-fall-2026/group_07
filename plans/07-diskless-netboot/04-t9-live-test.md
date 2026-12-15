# T9 live test: rescue with a persistent network disk

The step-by-step run of [HARDWARE-TEST-PLAN.md](../HARDWARE-TEST-PLAN.md) § T9 on the team's LAN, as it was on 2026-12-15: the hub (Orange Pi) at 100.69.0.120/23 on `end0`, the X9 at 100.69.0.117 (given by the router, not reserved), netboot in proxy mode with `ADDR=auto`, and no NVMe or SSD on the hub yet. The export is a small directory on the SD card, `/srv/kvm-rescue-test`. Passing steps B–D closes **M4**.

Everything on the hub is done by one script, `scripts/rescue_nfs_test.py` (`apply`, `status`, `undo`). Its tests are in `make test-rescue`.

## What changed for this test (and why it matters live)

| Change | Without it |
|---|---|
| `rescue-work mount` runs nfs-utils' `/sbin/mount.nfs4` | Busybox `mount`, when its own NFS mount call fails, falls back to `mount.nfs4` with only `hard,vers=4,sec=sys,addr=…`. The mount then lacks `nodev,nosuid,noexec`, and `rescue-work` refuses it ("Required mount option missing: nodev"). Checked by running Alpine's busybox 1.37 with a recording helper. |
| `TARGET_IP` in the overlay; `rescue-work mount` warns when this machine lacks it | The router may give the X9 another address. The hub then answers "access denied by server" after a long wait, with no hint why. |
| `rescue.py build --from-bundle` | Changing the hub's address or the export needed Docker and Alpine package staging on a PC. The hub now rebuilds its own bundle from the verified files it serves, using hard links (seconds, almost no space). |
| EDAC labels may contain `#` | The X9's `sb_edac` names slots `CPU_SrcID#0_Ha#0_Chan#0_DIMM#0`; every label became `null`, so the Diagnose draft had no slot. |
| `rescue_nfs_test.py` checks for `nfsd` in the kernel | Vendor kernels for small ARM boards sometimes lack the NFS server; `apply` stops before changing anything. |

The two console lines `df: /tmp/rescue.apkovl.tar.gz: can't find mount point` and `stat: can't stat 'Filesystem'` come from Alpine's initramfs `init`, not from our overlay, and are harmless ([details](../../group_07_project-main/images/alpine-rescue/README.md#two-harmless-console-messages)). They will still appear.

## What you need

- A shell on the hub with sudo (a person types the password).
- The X9's BMC console (the dashboard's BMC console, or the BMC web UI's iKVM). By default the rescue system writes to the VGA console only, and SOL shows BIOS setup but not the rescue shell. `rescue_nfs_test.py apply --serial-console ttyS1,115200` adds a login on the X9's COM2, which SOL carries; then boot timing and the shell can also be read over IPMI (`sol.py`). Check that COM2 is the port SOL redirects in BIOS setup (Serial Port Console Redirection).
- `ipmitool` on the hub with the X9 BMC's address and credentials. Below, `ipmi` stands for
  `ipmitool -I lanplus -C 3 -H <X9 BMC address> -U <BMC user> -f <file holding the BMC password>`.
  For example, in the hub shell: `ipmi() { sudo ipmitool -I lanplus -C 3 -H <addr> -U <user> -f <file> "$@"; }`.
- A clock to note times (a phone stopwatch is enough), and the hub's time: `date -u +%T`.

### Booting the X9 into network boot (used three times below)

`bootdev pxe` is ignored by this board, so use the BIOS one-time override:

1. On the hub: `ipmi chassis bootdev bios`, then `ipmi chassis power reset` (or `power on` if it is off). If you are rebooting from the rescue shell instead, run `ipmi chassis bootdev bios` first and then `reboot` on the X9.
2. On the BMC console, Aptio setup opens. Press **Left** once (the **Save & Exit** tab), **Down** 8 times to the first **UEFI: IP4 Intel(R) 82574L** entry under Boot Override, then **Enter**.
3. The hub's boot menu appears. The rescue entry is the default and starts after 5 seconds (or press Enter).
4. Alpine loads (kernel, initramfs, modloop, overlay, 64 packages from the hub) and shows `kvm-rescue login:`. Log in as `root` (no password at the console, as Alpine's default).

## A. Hub setup (about 10 minutes)

1. Deploy a release that contains this change, from a development machine: `scripts/deploy_to_hub.sh <user>@<hub> <commit>` (it asks for the sudo password on the hub). Until then `/opt/pikvm/scripts/rescue_nfs_test.py` does not exist.
2. On the hub, check the starting point:
   ```
   ip -4 addr show end0                      # inet 100.69.0.120/23
   cat /run/kvm-netboot/http-host            # 100.69.0.120:8001 (only while netboot is enabled)
   ls /var/lib/kvm/rescue/alpine/meta.json   # the T8d bundle, with its meta.json
   df -h /srv                                # a few hundred MB free is plenty
   ```
   If `meta.json` is missing, copy it from the build machine (`S:\kvm-scratch\rescue-20261215\bundle\meta.json`) into `/var/lib/kvm/rescue/alpine/`; the script needs it to check and rebuild the bundle.
3. Turn netboot on (Boot tab, or `PATCH /api/netboot`): T8d left it off. Then run:
   ```
   sudo python3 /opt/pikvm/scripts/rescue_nfs_test.py apply
   ```
   With no options it uses the bundle's target (`x9-lab`, 100.69.0.117) and `/srv/kvm-rescue-test`. If the X9 has another address now, add `--target-ip <address>` (its Debian shows it with `ip -4 addr`, or check the router's lease list).
   Expected: `changed:` lines for the export directory (owner 65534:65534, mode 0750), `/etc/exports.d/kvm-rescue.exports`, `/etc/nfs.conf.d/kvm-rescue.conf`, the nfs-server drop-in that starts it after the network and kvm-netboot, `masked rpcbind.socket`, `rpcbind.service` and `rpc-statd.service` (NFSv4 needs no portmapper; check with `ss -tln | grep :111`, which should print nothing), nfs-server, the rebuilt bundle (the original kept as `/var/lib/kvm/rescue/alpine.before-nfs-test`), `/etc/kvm/rescue-inventory.conf` and the three timers; then `check ok: exportfs lists …` and `check ok: nfsd listens on 100.69.0.120:2049`. It may install `nfs-kernel-server` with apt first.
   Read every `warning:` line. The ones that matter:
   - `nfsconf reads nfsd host=unset`: this nfs-utils ignores `/etc/nfs.conf.d`; nfsd listens on every address. The export still admits only the X9. Note it; the test can go on.
   - `kvm-hub-lan is not active`: start it (`sudo systemctl start kvm-hub-lan`), or Tailscale drops the X9's NFS packets.
   - `the boot URL changed`: re-register the printed URL in the Boot tab.
   - `kvm-rescue-… failed`: `journalctl -u kvm-rescue-…` and stop here.
4. Run `apply` a second time. It must print no `changed:` line.
5. In the Boot tab: the "iPXE rescue script" entry has the URL the script printed (`http://100.69.0.120:8001/rescue/alpine/boot.ipxe`) and is selected. `GET /api/netdisk/status` reports `"nfs": {"status": "ready_for_validation", …}`.

## B. First rescue boot, mount, marker, collectors

1. Save anything open on the X9's Debian. Boot it into network boot (above). Note the time you sent the reset.
2. At the rescue shell:
   ```
   date -u; cat /proc/uptime; ip -4 addr
   ```
   Compare `date -u` with the hub's. If it is off by more than a minute (the X9's BMC has raised a `vbat` alert, so its RTC may be wrong), set it: `date -u -s "2026-12-16 14:05:00"` with the hub's time. The snapshots carry this time.
3. Mount and check:
   ```
   rescue-work mount       # Mounted: 100.69.0.120:/srv/kvm-rescue-test -> /work
   rescue-work status      # Verified NFSv4 work storage: … -> /work/x9-lab
   ```
   - A warning that this machine does not have 100.69.0.117: the router gave it another address. On the hub run `apply --target-ip <the address shown>`, then `rescue-work mount` again (no reboot needed; the warning stays until the next boot, which gets the rebuilt overlay).
   - `access denied by server`: the same cause.
   - It hangs: `hard` mounts retry for about 2 minutes. Check on the hub `systemctl status nfs-server`, `ss -tln | grep 2049`, and `kvm-hub-lan`.
4. Write the marker with a token not used before, for example the date and a letter:
   ```
   rescue-work probe-write t9-20261216a
   ```
   On the hub, `sudo ls -la /srv/kvm-rescue-test/x9-lab/` shows `.rescue-probe-t9-20261216a`, owned by 65534.
5. Collectors:
   ```
   ls /sys/devices/system/edac/mc/   # mc0 … ; if empty: modprobe sb_edac, then look again
   rescue-work inventory
   rescue-work edac
   rescue-work clock
   cat /work/x9-lab/inventory.json
   ```
   **Pass (T9 step 2):** the mount, status and probe-write succeed.

## C. Reboot, marker still there

1. On the hub: `ipmi chassis bootdev bios`. On the X9: `reboot`. Then the Aptio steps above.
2. At the new rescue shell:
   ```
   rescue-work mount
   rescue-work probe-check t9-20261216a    # Probe verified: t9-20261216a on 100.69.0.120:/srv/kvm-rescue-test
   ```
   **Pass (T9 step 3):** `Probe verified`. A different token, or a hub-side copy, does not count.

## D. Hub import, Inventory and Diagnose

1. Wait up to a minute for the timers, or import now:
   ```
   sudo systemctl start kvm-rescue-inventory.service kvm-rescue-edac.service kvm-rescue-clock.service
   journalctl -u kvm-rescue-inventory -u kvm-rescue-edac -u kvm-rescue-clock -n 20 --no-pager
   ```
   Expect `Imported 1 rescue inventory snapshot(s)` and the same for EDAC and clock (later runs say 0 until a newer snapshot). `Skipping x9-lab: …` names the reason (for example a clock more than a day ahead).
2. `sudo tail -n1 /var/lib/kvm/inventory/snapshots.jsonl /var/lib/kvm/diagnostics/edac.jsonl /var/lib/kvm/diagnostics/clock.jsonl` shows records with `"machine_id":"x9-lab"` and `"recorded_by":"rescue_nfs"`.
3. Inventory tab: `x9-lab` with the X9's vendor, product, board and BIOS version. Under the BMC list, **Review rescue matches for x9-lab** compares the BMC's FRU with the snapshot.
4. To get the BMC/SMBIOS comparison, link the two once you agree they are the same machine: in `/etc/kvm/bmc-targets.ini`, section `[x9-lab]`, add `inventory_id = x9-lab`; then `sudo systemctl restart kvm-hub`. The Inventory tab now offers **Compare with BMC x9-lab**: each field with its preferred value, source, and any conflict.
5. Diagnose tab: **Browse imported observations** lists `x9-lab` and its time; **Load latest imported EDAC** fills the review form (do not record a finding unless a counter is above 0). **Review latest clock observation** shows the PTP discovery: a `ptp` device if the NIC driver registered one, otherwise `unavailable`; both are valid results.

   **Pass (T9 step 4):** both tabs show the imported snapshots, and the comparison shows real BMC and DMI values.

## E. Time from power-on to the rescue shell

1. At the rescue shell: `poweroff`. On the hub, wait for `ipmi chassis power status` to say off.
2. On the hub, in one line so the timestamp is the command's: `ipmi chassis bootdev bios && date -u +%T.%3N && ipmi chassis power on`. That printed time is **T0**.
3. Note, from the BMC console: **T1** Aptio setup appears; **T2** you press Enter on the IP4 entry; **T3** `kvm-rescue login:` appears. Log in and run `cat /proc/uptime` (seconds since the kernel started).
4. On the hub, the boot HTTP log gives the network part:
   ```
   journalctl -u kvm-boot-http --since "-15 min" -o short-precise --no-pager | grep -E 'menu.ipxe|boot.ipxe|vmlinuz|initramfs|modloop|apkovl|APKINDEX'
   ```
5. Record: power-on to rescue shell **T3 − T0**; of that, firmware to setup **T1 − T0**, your keystrokes **T2 − T1** (not part of the system's time), and network boot **T3 − T2** (includes the menu's 5-second default unless you pressed Enter), with the first `menu.ipxe` and last request times from the log. Note that the X9 boots through BIOS setup only because `bootdev pxe` is ignored; with a boot order that puts PXE first, T1 and T2 disappear.

## F. Afterwards

- Keep the setup for later runs, or undo it: `sudo python3 /opt/pikvm/scripts/rescue_nfs_test.py undo`. It turns the timers off, removes the export and NFS settings, stops nfs-server if it was not running before, unmasks the RPC units it masked (starting those that ran before), removes the nfs-server drop-in, and puts the original bundle back. It keeps `/srv/kvm-rescue-test` and its data; `undo --remove-data` deletes that directory too. It prints the command to remove `nfs-kernel-server` if `apply` installed it.
- Turn netboot off again in the Boot tab when the X9 should boot its disk.
- Record in HARDWARE-TEST-PLAN § 6: the X9's address, the token, each pass, the times from E, and any warnings `apply` printed.

## Not tested before this run

Everything above that needs the hub or the X9: the NFS server on the Orange Pi kernel, `mount.nfs4` against it, the marker across a real reboot, `sb_edac` and DMI values on the X9, the import units under systemd, and the pages with real data. The host tests cover the script (fake systemctl, exportfs and ip, and a real bundle build), `rescue-work` and the collectors under Alpine's busybox shell, and the rescue-to-hub data path end to end.
