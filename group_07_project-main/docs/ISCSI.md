# iSCSI LUNs on the hub

The hub can keep disks as files and serve them to the targets over iSCSI. A target boots one with iPXE `sanboot` from the network boot menu. This only makes sense for an OS that was installed onto the LUN: a LUN is a blank disk until something writes an OS to it.

## How it works

- `tgt` serves the LUNs. It runs in user space, so it needs no kernel target modules (vendor Orange Pi kernels often lack the LIO modules `targetcli` needs), and Debian and Ubuntu ship it for arm64. `install.sh` installs the `tgt` package.
- Each LUN is a sparse file, `ISCSI_ROOT/<name>.img`. The files are the record of which LUNs exist. tgt keeps its targets in memory only, so `kvm-iscsi.service` runs `scripts/iscsi_luns.py restore` each time tgt starts. That exports every file again, applies the current address list, and removes targets of ours whose file is gone.
- Each LUN is its own target, `ISCSI_IQN_BASE:<name>`, with the disk at LUN 1 (tgt's LUN 0 is its controller). Its iPXE URI is `iscsi:<ADDR>:::1:<iqn>`.
- tgt starts listening on every address. `restore` (and each create) removes those portals and listens on `ADDR` port 3260 only. If `ADDR` is not on the boot interface yet, tgt is left with no portal at all, and `kvm-iscsi` fails until netboot is up and tgt restarts.
- With `ADDR=auto` (proxy netboot on a hub without a reserved lease, see `NETBOOT-CONTROL.md`), the helper uses the address kvm-netboot published in `/run/kvm-netboot/http-host`, so start netboot before creating or restoring LUNs. A LUN's boot entry then names the hub (`iscsi:hub:::1:<iqn>`), and kvm-web's menu fills in the address kvm-netboot last published (`${boot-host}`), so the entry keeps working after the hub's lease changes. `kvm-iscsi` is part of `kvm-netboot` as well as `tgt`: restarting kvm-netboot after a new lease runs `restore` again, which waits up to 30 s (`ISCSI_LUNS_ADDRESS_WAIT`) for the new address and moves tgt's portal to it. Once enabled it is also wanted by `kvm-netboot`, so `netboot_control enable` starts it again after a disable. Entries made before this change, or with a fixed `ADDR`, hold a literal address: delete and re-add them after the address changes.
- The list command reads tgt's live portals as well as the configured one. During the short window after kvm-netboot publishes a new address and before `restore` finishes, `portal` is the new configured endpoint but `actualPortals` still shows the old one and the LUN list is not configured/healthy. Once they match exactly, the portal is healthy again; an extra wildcard portal is also reported rather than silently trusted.
- Only the addresses in `ISCSI_ALLOWED_INITIATORS` may log in. There is no CHAP: iPXE would need the secret in the boot menu, which any host on the boot network can download. Keep iSCSI on the isolated boot network.
- kvm-web runs the helper as root (kvm-web runs as root) on a worker thread. Creating and deleting a LUN need an admin; deleting also needs a confirm token, and is refused while a target has a session open.

## Settings

In `/etc/pikvm/netboot.conf`, beside the netboot settings it uses (`ADDR`):

| Key | Default | Meaning |
| --- | --- | --- |
| `ISCSI_ENABLE` | `0` | `1` lets kvm-web manage LUNs, and `install.sh` runs tgt. With `0`, `install.sh` stops tgt. |
| `ISCSI_ALLOWED_INITIATORS` | empty | Space-separated target addresses allowed to connect. Required. Use fixed addresses (`NETBOOT_RESERVATIONS`, or the router in proxy mode). |
| `ISCSI_ROOT` | `/var/lib/kvm/iscsi` | Where the LUN files live. Point it at a USB SSD for real installs. |
| `ISCSI_EXPECTED_MOUNT` | empty | Optional external-backing identity: `UUID=<filesystem-uuid> <mountpoint> <fstype>`, for example `UUID=7a3560ef-42c1-4f86-a8f2-b43f35a71111 /mnt/kvm-iscsi ext4`. Empty keeps the unguarded small-lab behavior below. |
| `ISCSI_IQN_BASE` | `iqn.2026-12.lan.kvm-hub` | Target names are `BASE:<name>`. |
| `ISCSI_MAX_LUN_BYTES` | 32 GiB | Largest LUN. A LUN is also refused unless the disk could hold it and every other LUN full. |

kvm-web reads the file when it starts, so restart it after a change (`install.sh` does).

## External backing identity and recovery

`ISCSI_EXPECTED_MOUNT` is opt-in insurance against writing installer images to the hub's removable system card when the intended data disk is absent. Leave it empty only for the small disposable SD-card test below or another deliberate lab setup. For real backing, pre-provision the dedicated volume outside this helper, record its filesystem UUID (for example with `blkid`), mount it at a stable empty whitespace-free mountpoint, and quote the setting because it contains spaces:

```sh
ISCSI_ROOT=/mnt/kvm-iscsi/luns
ISCSI_EXPECTED_MOUNT="UUID=7a3560ef-42c1-4f86-a8f2-b43f35a71111 /mnt/kvm-iscsi ext4"
```

`ISCSI_ROOT` must be the named mountpoint or a directory beneath it. Before creating that directory, allocating or deleting a backing file, or restoring any target, the helper reads `/proc/self/mounts` and requires the deepest mount covering `ISCSI_ROOT` to be exactly the configured mountpoint and filesystem type. It then proves the mounted source's filesystem UUID through the read-only `/dev/disk/by-uuid` links. A mounted filesystem with the same path but a different UUID is a different volume. A missing mount, wrong filesystem type, covering mount, unprovable UUID, or symbolic link in `ISCSI_ROOT` makes the backing unavailable. The helper never mounts, formats, partitions or otherwise initializes the volume.

In that failure state the LUN list is reported as not configured with the reason, create/delete requests fail as `503 iscsi_unavailable`, and `kvm-iscsi`'s `restore` exits nonzero before creating backing files or issuing tgt target commands. A stray `NAME.img` in an unmounted mountpoint directory is not treated as LUN inventory. This fail-closed behavior is deliberate: the empty directory is usually on the hub's root filesystem.

To recover, reattach the originally approved volume and mount the same filesystem at the same mountpoint, then restart `kvm-iscsi` or run the documented `restore` command. Once the exact identity is visible again, startup proceeds normally and the existing LUN files are exported. If the disk was intentionally replaced, first review what happened to the old files, then update the UUID in `ISCSI_EXPECTED_MOUNT`; the helper does not copy or migrate data. If a covering mount caused the refusal, unmount the covering filesystem only through the operator's normal storage procedure. Do not clear the setting as a shortcut around a missing production disk.

## Rescue preflight

Before the [R06 single-writer trial](../../plans/REMOTE-ACCEPTANCE-2026-12-19.md#r06),
complete [W05](../../plans/MANUAL-CHECKLIST-2026-12-19.md#w05) and
[W06](../../plans/MANUAL-CHECKLIST-2026-12-19.md#w06). Use the
[iSCSI work-disk variant](../images/alpine-rescue/README.md#optional-iscsi-work-disk).
Run the [checker](../scripts/rescue_preflight.py) from the reviewed release on the hub
with permission to read the configuration, mount identities, bundle and tgt inventory.
It only asks tgt for target and portal listings. It never opens the backing image,
logs in, exports, formats, mounts, changes boot settings or writes a marker.

Keep a private plan outside the served directory and repository. This fictional example
uses a placeholder digest and cannot pass unchanged. Take the SHA-256 of the approved
build's `meta.json` from an independent build record. Compare it to the installed
bundle. Use the UUID of the hub's dedicated backing volume for `backing_uuid`.
The owner must separately identify the disposable **guest** filesystem on the named
LUN and confirm sole use, network isolation, working BMC or local console recovery
(`bmc` or `local_console`) and an exit to normal boot. Leave unknown facts unset.

```json
{
  "target_id": "trial",
  "target_ip": "192.168.66.20",
  "portal": "192.168.66.1:3260",
  "iqn": "iqn.2026-12.lan.example:rescue",
  "lun": 1,
  "backing_uuid": "11111111-2222-4333-8444-555555555555",
  "bundle_sha256": "<approved manifest SHA-256 in lowercase hex>",
  "owner": {
    "iqn": "iqn.2026-12.lan.example:rescue",
    "lun": 1,
    "filesystem": "ext4",
    "whole_device": true,
    "preprovisioned": true,
    "disposable": true,
    "exclusive": true,
    "isolated": true,
    "recovery": "bmc",
    "normal_boot": true
  }
}
```

```sh
python3 -B scripts/rescue_preflight.py --plan "$PRIVATE_PLAN" --bundle "$NETBOOT_RESCUE_ROOT"
```

A successful synthetic run prints the following.

```text
OBSERVED against plan
PASS bundle
PASS backing
PASS inventory
PASS portal
PASS lun
PASS initiator
PASS idle
OWNER acknowledgements
PASS filesystem
PASS isolation
PASS recovery
MANUAL R06 requires approval, target mount, two-boot marker check and restoration.
PASS preflight only
```

Stop on any block or nonzero exit. An unreadable prerequisite also blocks dependent
checks. For `bundle`, compare the manifest, boot artifacts, repository, overlay and
target tuple. This preflight requires the built-in address to agree with the current
portal even if the boot menu can override it. For `backing`, check the required
`ISCSI_EXPECTED_MOUNT` guard. For `inventory`, check the daemon and readable, unambiguous
exports. Check that the only listener is the intended portal, only one disk is
exported under the intended IQN at LUN 1, the backing file has no second export,
and the configured and effective ACLs name just the intended client. The LUN must
be idle **before** boot. A later matching session is expected during R06.
Recheck immediately before the approved window and after any change. This snapshot
does not reserve the disk, test network reachability or prove persistence.

### R06 capture sheet

Keep the completed sheet private. Publish only a redacted outcome and release reference.

| Stage | Operator record |
|---|---|
| Approval | UTC window, operator, change approval, release, approved manifest digest and target identity |
| Recovery | W05 normal boot and independent console check, W06 isolated link and dedicated volume identity, initial boot and export policy |
| Preflight | Timestamp, intended tuple, owner evidence, check output and exit code, stop reason if blocked |
| Boot 1 | RAM boot duration, one matching session, mount source and status, unique marker reference, retained diagnostic names and byte counts, sync and clean unmount |
| Boot 2 | Same target and bundle, boot duration, mount status, matching marker result, wrong token refused, retained diagnostics and byte counts |
| Restore | Clean unmount, session teardown, original export policy and normal boot confirmed, time and outstanding exceptions |

## API

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/api/iscsi/luns` | `{configured, reason?, daemonRunning, portal, actualPortals, allowedInitiators, maxLunBytes, freeBytes, luns:[{name, iqn, target, size, allocated, exported, sessions, initiators}]}`. Any signed-in user. `portal` is the configured current endpoint; `actualPortals` is what tgt is listening on, and a mismatch makes the list unusable until restore catches up. |
| POST | `/api/iscsi/luns` | `{name, sizeMiB, bootEntry?, bootName?}` → 201 `{lun, image?, bootEntryError?}`. Admin. `bootEntry: true` adds a boot catalog entry for the LUN. |
| DELETE | `/api/iscsi/luns/<name>` | `{confirm_token}` from `POST /api/auth/confirm {"action":"iscsi_lun_delete"}` → `{deleted, iqn, target, removedImages}`. Admin. 409 while a session is open. The LUN's boot entries are removed with it. |

Errors are `{error, message}`: 400 bad request, 403 role or confirmation, 404 no such LUN, 409 exists or in use, 503 not configured, backing unavailable or tgt not running, 507 not enough space. `GET /api/capabilities` reports `iscsi: true` when iSCSI is enabled, an address is listed, and tgtadm and the helper are installed. It does not check that tgt is running or that the optional backing mount is currently present.

The same operations as root on the hub: `sudo /opt/pikvm/scripts/iscsi_luns.py list|create NAME MIB|delete NAME|restore`.

## Test on the hub with a small LUN on the SD card

Every write to the LUN goes to the SD card. Keep the test LUN to a few hundred MB, delete it afterwards, and use a USB SSD (`ISCSI_ROOT`) for real installs. This unguarded arrangement requires `ISCSI_EXPECTED_MOUNT` to stay empty; configure the identity above for real backing.

1. Get netboot working first (docs/NETBOOT-CONTROL.md): the target PXE-boots the hub's menu, and has a fixed address, for example `NETBOOT_RESERVATIONS="<target-mac>=192.168.66.20"`.
2. In `/etc/pikvm/netboot.conf` set `ISCSI_ENABLE=1` and `ISCSI_ALLOWED_INITIATORS="192.168.66.20"`. Rerun `install.sh`, or run `sudo systemctl enable --now tgt kvm-iscsi && sudo systemctl restart kvm-web`.
3. Check tgt: `sudo tgtadm --lld iscsi --mode portal --op show` lists only `ADDR:3260`, and `systemctl status kvm-iscsi` succeeded. The Boot tab's "Network disks (iSCSI)" section shows "0 LUNs".
4. In the Boot tab, create LUN `sdtest`, 512 MiB, with "Add it to the boot menu" ticked. `ls -ls /var/lib/kvm/iscsi` shows `sdtest.img` with almost no blocks used.
5. Put something bootable on it. A quick check without an installer: with no target connected, write a hybrid ISO into the file, for example `sudo dd if=alpine-virt-3.21.0-x86_64.iso of=/var/lib/kvm/iscsi/sdtest.img bs=4M conv=notrunc,fsync`.
6. Select the `sdtest` entry in the boot catalog and PXE-boot the target. iPXE runs `sanboot` and the Alpine loader and kernel start from the LUN. Alpine then stops looking for its boot media, because its initramfs has no iSCSI initiator. That shows the SAN boot works; a full boot needs an OS installed onto the LUN.
7. While the target is on, the LUN shows one open session (`sudo tgtadm --lld iscsi --mode target --op show` lists an I_T nexus), and deleting it is refused.
8. To install an OS onto a LUN, use an installer that understands iBFT, such as the Debian installer. From the boot menu's iPXE shell: `dhcp`, `sanhook iscsi:<ADDR>:::1:<iqn>`, then `sanboot` the installer ISO (for example `http://<NETBOOT_HTTP_HOST>/boot-images/<file>`). The installer finds the hooked disk through iBFT and installs onto it, with open-iscsi in the installed system. Afterwards the LUN's own boot entry starts it.
9. Turn the target off and delete the LUN in the Boot tab (type its name to confirm). Its boot entry goes with it.

To turn iSCSI off again, set `ISCSI_ENABLE=0` and rerun `install.sh`: tgt stops. The LUN files stay in `ISCSI_ROOT`.

## Separating SAN boot from RAM rescue plus work data (DISK09)

The hub supports two distinct recovery/boot patterns that must never be conflated during testing or acceptance:

| Dimension | RAM rescue + work LUN | Opt-in SAN-booted OS root |
| --- | --- | --- |
| Root filesystem | In-memory (`tmpfs` / HTTP-loaded Alpine bundle) | Persistent block device over iSCSI (`root` LUN) |
| Initramfs initiator | Not needed; starts after userspace boot | Required (`open-iscsi` reading iBFT or explicit target params) |
| Installer LUN | Not used | Distinct disposable ISO/image (e.g. `iqn.2026-12.lan.example:installer-iso`) |
| Root LUN | Not used | Dedicated OS root (e.g. `iqn.2026-12.lan.example:guest-root`) |
| Optional work LUN | Separate ext4 data disk (e.g. `iqn.2026-12.lan.example:work-data`) | Optional separate data LUN (never shares the `root` or `installer` IQN) |
| Acceptance pass | RAM boots and mounts `work-data` across reboot | Root device itself resolves to the `guest-root` iSCSI session on **two boots** |

> A RAM root with an attached data LUN **fails** the SAN-root criterion. Keep `installer`, `root`, and `work` LUNs on separate IQNs and backing files.

### Disposable iBFT-aware guest recipe (lab VM only)

This recipe uses synthetic identifiers and a disposable `tgt` export in an isolated lab network. Do not run it against a production target or existing LUN.

1. **Firmware mode selection** — Record whether the guest boots in **UEFI** (`OVMF` / iPXE `.efi`) or **Legacy BIOS** (`iPXE .kpxe`). Do not mix firmware modes between Boot 1 and Boot 2.
2. **Pre-provision three distinct identifiers**:
   - Installer source: `http://<LAB_BOOT_HOST>/boot-images/debian-installer.iso` (HTTP/ISO, read-only; not exported as `guest-root`).
   - Root LUN: `iscsi:<LAB_PORTAL>:::1:iqn.2026-12.lan.example:guest-root` (blank sparse file, single allowed initiator).
   - Optional work LUN: `iscsi:<LAB_PORTAL>:::1:iqn.2026-12.lan.example:guest-work` (separate file and IQN).
3. **Install onto `guest-root` via iBFT**:
   - In the guest's iPXE shell: `dhcp`, `sanhook iscsi:<LAB_PORTAL>:::1:iqn.2026-12.lan.example:guest-root`, then boot the installer ISO.
   - Confirm the installer sees the hooked iBFT target and installs `open-iscsi` into the initramfs so it reconnects after the pivot to Linux.
4. **Boot timeline and handoff checks** (record for both Boot 1 and Boot 2):
   - **Firmware selection** → UEFI or Legacy BIOS confirmed.
   - **iPXE / iBFT discovery** → iBFT table populated with `guest-root` portal and IQN (not `guest-work`).
   - **Loader-only boundary** → Reaching the bootloader or kernel prompt alone is **partial** and does not pass SAN-root handoff.
   - **Initramfs login & reconnect** → Initramfs logs into `guest-root` and exposes the iSCSI block device before mounting `/`.
   - **Root mount** → Verify `/` resolves to the `guest-root` iSCSI session (`findmnt -n -o SOURCE /` + `lsblk -o NAME,TRAN,MOUNTPOINT`).
   - **Active-session delete guard** → While the guest is booted from `guest-root`, attempting deletion must fail (`409` / open I_T nexus).
   - **Marker persistence** → Write a unique marker file on `/` in Boot 1, cleanly shut down, reboot into Boot 2 using the same firmware mode, and verify the exact marker is present on `guest-root`.
   - **Link-loss fail-closed behavior** → Dropping the iSCSI link must stall/fail I/O rather than silently redirecting writes to RAM or an unrelated local disk.
5. **Failure-phase handling** — If any phase fails, stop and record the exact failing phase (`firmware`, `ibft`, `loader`, `initramfs-login`, `root-mount`, `delete-guard`, `marker-boot2`, or `link-loss`). Leave the physical-server SAN-boot path closed until the lab VM passes both boots cleanly.

### Guest trial record template

Keep completed records private; publish only a redacted summary and tested firmware mode.

| Field | Boot 1 | Boot 2 |
| --- | --- | --- |
| Firmware mode (`UEFI` / `Legacy`) | | |
| Root IQN & LUN | | |
| Work IQN (if attached) | | |
| Actual `/` source & transport | | |
| Bytes read / written (repeat-boot cost) | | |
| Active session blocked delete (`yes`/`no`) | | |
| Marker written / verified | | |
| Failure phase (if any) | | |

## Still to verify on hardware

- tgtd's portal removal and rebinding on the hub's tgt version.
- iPXE `sanboot` from tgt LUN 1 on the X9 target, on both BIOS and UEFI.
- Throughput and SD card wear during an install, and an install onto a USB SSD.

For a RAM rescue boot with a separate ext4 data disk, see the
[Alpine iSCSI work disk procedure](../images/alpine-rescue/README.md#optional-iscsi-work-disk).
The HTTP-loaded rescue system starts the initiator after boot. No SAN boot entry is needed.
