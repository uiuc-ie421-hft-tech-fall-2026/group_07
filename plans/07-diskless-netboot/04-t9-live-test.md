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

## Kernel support and alternate-kernel decision (DISK08)

**Decision:** Do **not** run T9 NFS exports on the hub's current vendor kernel, and do **not** modify the production kernel or original boot medium in place. Proceed with an **isolated alternate boot-medium trial** only after confirming **both** `CONFIG_NFSD` (present and loadable as `nfsd`) and `CONFIG_FHANDLE=y` on that candidate kernel. Until such a kernel is tested separately, use the approved user-space iSCSI path ([docs/ISCSI.md](../../group_07_project-main/docs/ISCSI.md)) as the target persistence alternative.

### Why the current kernel and Ganesha both failed

On 2026-12-15, `scripts/rescue_nfs_test.py apply` stopped before making any state change on the hub's `6.6.98-vendor-sun60iw2` kernel because `# CONFIG_NFSD is not set`. A follow-up user-space NFS trial using Ganesha 6.5 VFS also failed to export the ext4 directory with `Function not implemented` (`ENOSYS`) because the same kernel has `# CONFIG_FHANDLE is not set` (open-by-handle file-handle syscalls are compiled out). The Ganesha trial packages and files were removed. Switching to a user-space NFS server does not bypass missing `CONFIG_FHANDLE` support.

### Read-only pre-check before any changes

Before running `apply` or installing any packages, inspect the running or candidate kernel's saved config and module metadata without changing hub state:

```sh
uname -r
grep -E '^(# )?CONFIG_(NFSD|FHANDLE)\b' "/boot/config-$(uname -r)" 2>/dev/null \
  || zgrep -E '^(# )?CONFIG_(NFSD|FHANDLE)\b' /proc/config.gz 2>/dev/null \
  || echo "kernel build config unreadable or absent"
modinfo nfsd 2>/dev/null || echo "nfsd module unavailable"
grep -w nfsd /proc/filesystems || echo "nfsd not currently registered"
```

What `rescue_nfs_test.py apply` checks automatically vs. manually: `apply` runs `modprobe nfsd` and checks `"nfsd"` in `/proc/filesystems` before writing its state file, installing `nfs-kernel-server`, creating the export directory, editing `/etc/exports.d/` or `/etc/nfs.conf.d/`, masking RPC units, enabling timers, or rebuilding the rescue bundle. It does **not** parse `/boot/config-$(uname -r)` or `/proc/config.gz`, and it does **not** test `CONFIG_FHANDLE` or user-space export backends such as Ganesha. Operators must confirm `CONFIG_FHANDLE=y` and saved build config manually using the table below.

### Kernel and export decision table

| Case | Saved kernel config | Observed module / export backend | Decision | Stop reason / next step |
|---|---|---|---|---|
| Absent `CONFIG_NFSD` symbol | `# CONFIG_NFSD is not set` (with or without `CONFIG_FHANDLE=y`) | `nfsd` absent from `/proc/filesystems` after `modprobe nfsd` | **Stop — preserve original boot medium** | Kernel has no NFSD compiled in. Do not install packages or modify the production kernel. If `CONFIG_FHANDLE=y` alone is set, kernel-backed `rescue_nfs_test.py apply` still refuses before any change. |
| Unavailable module | `CONFIG_NFSD=m` | `modinfo nfsd` / `modprobe nfsd` fails, or `nfsd` stays absent from `/proc/filesystems` | **Stop — preserve original boot medium** | Module is missing, mismatched, or unavailable for the running kernel. Supply a matching kernel/module set on an isolated alternate boot medium instead of patching the production kernel. |
| Missing file-handle support | `# CONFIG_FHANDLE is not set` (even if `CONFIG_NFSD` were checked separately) | User-space VFS export (e.g. Ganesha) fails with `Function not implemented` (`ENOSYS`) | **Stop — preserve original boot medium** | Without `CONFIG_FHANDLE`, user-space NFS VFS exports fail with the same missing kernel capability. Do not retry Ganesha on this kernel; see [docs/ISCSI.md](../../group_07_project-main/docs/ISCSI.md). |
| Unreadable / unknown build config | Neither `/boot/config-$(uname -r)` nor `/proc/config.gz` is readable or present | `CONFIG_NFSD` or `CONFIG_FHANDLE` cannot be confirmed | **Stop — preserve original boot medium** | Capabilities are unknown; do not assume support from installed packages or start a trial. Obtain and verify the exact kernel build config first. |
| Confirmed support for both | `CONFIG_NFSD=y` or `CONFIG_NFSD=m`, **and** `CONFIG_FHANDLE=y` | `nfsd` present in `/proc/filesystems` (after `modprobe nfsd` if modular) and export backend ready | **Eligible for isolated alternate boot-medium trial** | Boot the candidate kernel from a separate removable medium off the production boot path, keeping the original boot medium and production kernel untouched, then run the T9 steps below. |

### Table walk-through

- **Both symbols absent** (`# CONFIG_NFSD is not set`, `# CONFIG_FHANDLE is not set` — the observed `6.6.98-vendor-sun60iw2` hub kernel): **Stop.** `rescue_nfs_test.py apply` refuses before state or package changes, Ganesha VFS fails with `Function not implemented`, and the original boot medium stays untouched.
- **Only file handles present** (`CONFIG_FHANDLE=y`, `# CONFIG_NFSD is not set` or module unavailable): **Stop.** Kernel-backed `rescue_nfs_test.py apply` still refuses before package or state changes because `nfsd` is absent from `/proc/filesystems`.
- **Configuration unknown / unreadable**: **Stop.** Without a readable saved config confirming both symbols, no alternate-medium trial is authorized.
- **Both supported**: **Eligible for an isolated trial only.** Passing the table does not approve modifying the production kernel or declaring T9/M4 live; steps B–D still have to pass on real hardware from the isolated medium.

### Approved alternative: user-space iSCSI (`tgt`)

For persistent rescue work storage without replacing the vendor kernel, use the approved iSCSI alternative documented in [docs/ISCSI.md](../../group_07_project-main/docs/ISCSI.md). `tgt` runs in user space and needs no kernel target modules, `CONFIG_NFSD`, or `CONFIG_FHANDLE`. Enabling persistent work still requires a dedicated data device (not the SD card for real workloads) and separate live checks for export, login, mount, reboot persistence, and diagnostic import; iSCSI is currently off and not yet live-verified on hardware.

### Package installation is never successful status

Installing `nfs-kernel-server` (or `nfs-ganesha`) alone is **never** successful T9 or M4 status:

- `rescue_nfs_test.py apply` verifies `nfsd` in `/proc/filesystems` before calling `apt-get install -y nfs-kernel-server`. If `nfsd` is missing, `apply` exits nonzero without creating `/var/lib/kvm/rescue/nfs-test.json`, exports, or timers.
- `rescue_nfs_test.py status` reports `apply has not run (no state file)` when no state file exists — even if `nfs-kernel-server` is already installed.
- Only a dated live run of steps B–D (mount, marker write, marker verified after reboot, hub import) establishes T9/M4 persistence evidence.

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

- **Rollback conditions:** Stop and roll back immediately if the kernel/export decision table above stops, if an isolated alternate boot-medium trial fails to boot or mismatches its expected config/modules, if `exportfs` or the `nfsd` listener check warns/fails, if any `kvm-rescue-*.service` importer fails, or when the T9 test run finishes.
  - On the hub, if `apply` stopped during `require_nfsd()`, no state file was created and no hub NFS rollback is needed (confirm no trial packages were installed manually).
  - After `apply` has written `/var/lib/kvm/rescue/nfs-test.json`, run `sudo python3 /opt/pikvm/scripts/rescue_nfs_test.py undo`. It disables and stops the three `kvm-rescue-*.timer` units unless they were enabled before `apply`; removes or restores `/etc/kvm/rescue-inventory.conf`, `/etc/exports.d/kvm-rescue.exports`, `/etc/nfs.conf.d/kvm-rescue.conf`, and `/etc/systemd/system/nfs-server.service.d/kvm-rescue.conf` (with `systemctl daemon-reload` when managed); puts `<bundle>.before-nfs-test` back when `meta.json` still matches the hash `apply` recorded; unmasks the RPC units `apply` masked (`rpcbind.socket`, `rpcbind.service`, `rpc-statd.service`) and starts any that were active before `apply` (leaving previously masked units masked); disables/stops `nfs-server` if it was not enabled before `apply` (or restarts it if it was enabled and active before); and deletes `/var/lib/kvm/rescue/nfs-test.json`. It keeps `/srv/kvm-rescue-test` and its data unless `--remove-data` is passed for a directory `apply` created, and prints `sudo apt-get remove nfs-kernel-server` if `apply` installed it.
  - For an isolated alternate boot-medium trial, power down, deselect or remove the alternate boot medium, and boot back into the untouched original boot medium (removing any trial-only packages or files from the alternate medium).
- Turn netboot off again in the Boot tab when the X9 should boot its disk.
- Record in HARDWARE-TEST-PLAN § 6: the X9's address, the token, each pass, the times from E, and any warnings `apply` printed.

## Not tested before this run

Everything above that needs the hub or the X9: the NFS server on the Orange Pi kernel, `mount.nfs4` against it, the marker across a real reboot, `sb_edac` and DMI values on the X9, the import units under systemd, and the pages with real data. The host tests cover the script (fake systemctl, exportfs and ip, and a real bundle build), `rescue-work` and the collectors under Alpine's busybox shell, and the rescue-to-hub data path end to end.
