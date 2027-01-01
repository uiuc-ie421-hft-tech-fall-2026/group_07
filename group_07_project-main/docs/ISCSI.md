# iSCSI LUNs on the hub

The hub can keep disks as files and serve them to the targets over iSCSI. A target boots one with iPXE `sanboot` from the network boot menu. This only makes sense for an OS that was installed onto the LUN: a LUN is a blank disk until something writes an OS to it.

## How it works

- `tgt` serves the LUNs. It runs in user space, so it needs no kernel target modules (vendor Orange Pi kernels often lack the LIO modules `targetcli` needs), and Debian and Ubuntu ship it for arm64. `install.sh` installs the `tgt` package.
- Each LUN is a sparse file, `ISCSI_ROOT/<name>.img`. The files are the record of which LUNs exist. tgt keeps its targets in memory only, so `kvm-iscsi.service` runs `scripts/iscsi_luns.py restore` each time tgt starts. That exports every file again, applies the current address list, and removes targets of ours whose file is gone.
- Each LUN is its own target, `ISCSI_IQN_BASE:<name>`, with the disk at LUN 1 (tgt's LUN 0 is its controller). Its iPXE URI is `iscsi:<ADDR>:::1:<iqn>`.
- A LUN's file is served under one name. After `ISCSI_IQN_BASE` changes, `restore` removes the idle target under the old name and exports the new one. While a server is still logged in to the old name, that target stays, the new name is not exported, and `restore` reports it under `held` (the Boot tab shows it on the LUN). Log the server out, then restart `kvm-iscsi`.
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
| Installer LUN | Not used | Distinct disposable ISO/image (for example `iqn.2026-12.kvm-lab.invalid:installer-iso` as a pseudonym) |
| Root LUN | Not used | Dedicated OS root (for example `iqn.2026-12.kvm-lab.invalid:guest-root` as a pseudonym) |
| Optional work LUN | Separate ext4 data disk (for example `iqn.2026-12.kvm-lab.invalid:work-data` as a pseudonym) | Optional separate data LUN (never shares the `root` or `installer` IQN) |
| Acceptance pass | RAM boots and mounts `work-data` across reboot | Root device itself resolves to the `guest-root` iSCSI session on **two boots** |

> A RAM root with an attached data LUN **fails** the SAN-root criterion. Keep `installer`, `root`, and `work` LUNs on separate IQNs and backing files.

### Disposable iBFT-aware guest recipe (lab VM only)

This recipe is the evidence gate for a future DISK09 lab-VM trial. It is documentation and offline validation only: merging or running the validator does **not** perform the lab trial, does **not** satisfy the live lab-VM/hardware gate, and does not make SAN root Live. Do not use production hub state, X9/X10 or any other real server for it. Use a disposable VM, disposable backing/export and an isolated lab network, with owner approval for the lab window.

Use synthetic identifiers and keep the private mapping outside the repository. Do not copy real portal addresses, hostnames, serials, credentials or unredacted console captures into the JSON. Redacted IQN pseudonyms must use the reserved `.invalid` suffix in normal DNS order, for example `iqn.2026-12.kvm-lab.invalid:os-root-a`; `iqn.2026-12.invalid.kvm-lab:...` is **not** a reserved `.invalid` name.

The quick hybrid-ISO test above is not OS-root evidence. It can prove that a loader started from a LUN, but a loader-only or installer-only boot is partial evidence even when iPXE output looks successful.

#### Identities that must remain distinct

| Artifact | Intended role | Must not become |
| --- | --- | --- |
| Installer ISO/image, usually HTTP or virtual optical media | Temporary installation source | The OS root LUN, or evidence that the installed system boots from SAN |
| OS-root iSCSI LUN | The disposable VM's installed `/` filesystem | The installer image, RAM rescue root, or a work-data mount |
| Optional work-data iSCSI LUN | A separately mounted data disk | The OS root simply because it is attached to the same guest |
| Alpine RAM-rescue work disk | Persistence for a RAM-root rescue workflow | SAN-root evidence; its root is still RAM |

If a work LUN is present, give it a different synthetic backing identifier and a different target/LUN tuple from the OS root. The validator treats shared identifiers or tuples as contradictions, not as convenience aliases.

#### Firmware matrix

Run the recipe once per firmware mode. A UEFI result says nothing about legacy BIOS, and a legacy result says nothing about UEFI. Record `uefi` or `legacy`; `unknown` is never success. Both rows must have their own complete evidence document before firmware-matrix support is claimed.

| Row | Firmware selection | Required distinct observations |
| --- | --- | --- |
| UEFI | UEFI firmware entry/iPXE invocation used for the trial | iBFT discovery, initramfs iSCSI login, initramfs reconnect/handoff, root mount, later runtime |
| Legacy | Legacy/BIOS firmware entry/iPXE invocation used for the trial | Same phases, independently recorded |

#### Guest procedure

iPXE's iSCSI URI grammar is `iscsi:<servername>:<protocol>:<port>:<lun>:<target-iqn>`. `<servername>` must be a bare IPv4 address or hostname (or bracketed `[<ipv6>]`) with **no** `:port` suffix — placing `host:port` in `<servername>` shifts the colon-delimited fields and produces an invalid URI. Put the TCP port in the fourth field (for example `iscsi:<portal-ip>::3260:1:<root-iqn>`, or `iscsi:<portal-ip>:::1:<root-iqn>` for default port 3260).

1. Create a new disposable VM on the isolated lab network. Give it no meaningful local disk; a throwaway installer scratch disk must be labeled separately and must never be accepted as root evidence.
2. Create or select a disposable OS-root LUN and optionally a separate work-data LUN. Restrict access to the one lab guest. The backing must be disposable and not shared with any production or rescue workflow.
3. **Install boot (iPXE drive + installer sequence):** Boot the VM into the approved iPXE path in the selected firmware mode and run `dhcp`. Hook the OS-root LUN explicitly onto primary SAN drive `0x80` so iBFT describes that target:
   `sanhook --drive 0x80 iscsi:<portal-ip>::3260:1:<root-iqn>`
   Then boot the separate iBFT-aware installer (such as the Debian installer) **without** overwriting drive `0x80` or adding the installer to iBFT — either via HTTP kernel/initrd netboot (`kernel http://<lab-http-host>/.../linux ...`, `initrd ...`, `boot`) or via an ISO on a distinct drive with `--no-describe` (`sanboot --no-describe --drive 0x81 http://<lab-http-host>/boot-images/<installer>.iso`). Let the installer configure `open-iscsi` and the initramfs in the installed guest.
4. **Install and detach installer:** Install to the hooked `0x80` root LUN only. Do not write the installer ISO into the root LUN and then mistake that hybrid image for an installed OS. Shut down cleanly when installation finishes and ensure no installer ISO/netboot media remains attached for repeat boots.
5. **Repeat boots (Boot 1 and Boot 2):** With no installer media attached, boot the same VM directly from the installed root LUN twice using `sanboot --drive 0x80 iscsi:<portal-ip>::3260:1:<root-iqn>` (or the equivalent firmware iPXE boot entry) in the same firmware mode. Capture firmware selection, iBFT discovery, initramfs login, initramfs reconnect/handoff, root mount and later runtime as separate timestamped phases for each boot. Use one normalized UTC clock or record the clock correction explicitly. Do not mix firmware modes between the two boots.
6. **Root-device, IQN, and session verification:** Inside each boot, prove that `/` resolves to the intended portal, active session, target IQN, LUN, and backing identity (a bare block device name such as `/dev/sda2` is insufficient):
   - Resolve `/` to its backing block device and parent disk (`findmnt -no SOURCE,FSTYPE /`, then `lsblk -s -no NAME,PKNAME,TRAN <root-dev>` to confirm `TRAN=iscsi` through any partition/LVM/DM layer).
   - Map that exact parent disk `<disk>` through sysfs (`/sys/block/<disk>/device` -> `session<N>/iscsi_session/session<N>/targetname`, `connection<N>:0/iscsi_connection/connection<N>:0/persistent_address` and `persistent_port`, and the SCSI `H:C:T:L` LUN), and correlate it with `iscsiadm -m session -P 3` (matching session ID, target IQN, portal `ip:port`, LUN, and attached SCSI disk `<disk>`) and iBFT sysfs (`/sys/firmware/ibft/target0/target-name`, `ip-addr`, `port`, `lun`).
   - On the disposable lab hub, confirm via `tgtadm --lld iscsi --mode target --op show` that the active I_T nexus matches the intended root IQN, LUN, and disposable backing file, and that Boot 1 and Boot 2 produced independent session identities (never copied).
   Keep raw command output privately and record the redacted proof in the evidence document. Root in RAM, an installer image, a local disk, the work-data LUN or an unrelated disk is a failure; an unreadable or uncorrelated answer is unknown/partial.
7. On boot 1 write a small unique marker whose token starts with the trial identifier, sync it, and record its exact bytes, byte length and SHA-256. On boot 2 read the same path and record the exact bytes again. The marker is synthetic and small, so the redacted document carries its hex bytes rather than relying on an operator assertion.
8. While exactly one root session is active, attempt the normal product-path delete for that root object in the disposable lab. The attempt must be refused because of the active second-boot session, and the same object identity must remain afterward. Do not force deletion or bypass the guard.
9. Interrupt and restore the disposable lab link. Attempt a distinct write probe while the link is down. After recovery, prove that the root session is the same pre-loss session and the same intended portal/IQN/LUN/backing identity. A write is acceptable evidence only when it failed or remained absent, or when its bytes are byte-identical after that same-identity reconnect. Different bytes, different backing or a different session are failures; missing reconnect or byte evidence is partial.
10. Perform and verify a post-reconnect write on the same session/identity, then shut down the disposable VM and retire the lab backing according to the approved lab plan.

If boot stops after the loader or installer, record exactly how far it went and stop. That is useful partial evidence, not a failed validator run and not SAN-root success. Preserve the failure phase (`firmware`, `ibft`, `loader`, `initramfs-login`, `root-mount`, `delete-guard`, `marker-boot2`, or `link-loss`) and leave the physical-server SAN-boot path closed until the lab VM passes both boots cleanly.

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

### Redacted offline evidence validation

Print the structurally complete machine-readable template with:

```sh
python3 scripts/iscsi_sanboot_evidence.py --template
```

Fill every field even when the truthful value is `unknown`. Missing fields are malformed; `unknown` or `not_reached` values are partial. Complete the redacted document within one hour of trial completion. The validator rejects stale, internally time-inconsistent, contradictory, duplicate-key, oversized or redaction-breaking documents. Keep raw console logs and the private pseudonym mapping outside the repository.

| Section | Required operator record |
| --- | --- |
| Capture/trial | Complete/partial capture state, normalized capture timestamp, redacted operator/reference, trial id, start/completion, explicit `uefi` or `legacy`, and explicit yes/no evidence that VM, backing and network are disposable/lab-isolated |
| Artifact identities | Distinct synthetic ids for installer, OS root and optional work data; installer kind; root/work portal pseudonym, `.invalid` IQN pseudonym and LUN |
| Boot 1 and boot 2 timelines | Independent status, UTC timestamp and private evidence reference for firmware selection, iBFT discovery, initramfs login, initramfs reconnect, root mount and runtime |
| Boot 1 and boot 2 root resolution | Source class plus portal/session/IQN/LUN/backing evidence; boot sessions must not be copied from one boot to the other |
| Repeat marker | Boot 1 write status, sync state, unique token, exact hex bytes, byte length, SHA-256 and evidence reference; boot 2 readback of exactly the same byte values |
| Delete guard | Timestamp, object/session identity, exactly-one-session count, attempted delete, refusal reason, surviving object identity and evidence reference |
| Link loss | Down/up timestamps, distinct write-probe bytes and system result, post-reconnect byte state, reconnect session/target/backing evidence, and verified post-reconnect write |

Validate the finished redacted document offline:

```sh
python3 scripts/iscsi_sanboot_evidence.py redacted-sanboot-evidence.json
```

The output is one JSON object with per-check `pass`, `partial` or `fail` states and precise reasons. Exit status is `0` only for a complete internally consistent document, `2` for partial/unknown evidence, and `1` for malformed or contradictory/failing evidence. The validator is read-only: it does not contact a target, inspect iSCSI state, mount anything, alter power or touch the host system. A pass means only that the redacted document is complete and internally consistent enough to review as DISK09 evidence; the actual disposable lab VM trial and operator evidence review remain open gates.

## Still to verify on hardware

- tgtd's portal removal and rebinding on the hub's tgt version.
- iPXE `sanboot` from tgt LUN 1 on the X9 target, on both BIOS and UEFI.
- Throughput and SD card wear during an install, and an install onto a USB SSD.

For a RAM rescue boot with a separate ext4 data disk, see the
[Alpine iSCSI work disk procedure](../images/alpine-rescue/README.md#optional-iscsi-work-disk).
The HTTP-loaded rescue system starts the initiator after boot. No SAN boot entry is needed.
