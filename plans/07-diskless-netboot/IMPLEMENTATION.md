# Diskless / Hybrid Netboot — Implementation Guide

## Goal

Preferred boot: small PXE kernel/initramfs → NFS and/or iSCSI backed by **NVMe on Pi**. RO content known (squashfs/nfs RO); persistent writes on netdisk. Compare modes for eval.

## Dependency

Feature 1 PXE/HTTP working; storage not on microSD for RW.

## WP1 — Pi NVMe

1. USB3 NVMe enclosure on blue USB3 port (bus-powered check)
2. Partition + label: `kvm-images`, `kvm-nfs`, `kvm-iscsi` (LVM thin for iscsi)
3. fstab by UUID; `x-systemd.before=kvm-netboot.service`
4. `GET /api/device/storage` → size, % used, SMART summary

## WP2 — NFS diskless

### Export example

```
/exports/roots/alpine-rescue  192.168.66.0/24(ro,sync,no_subtree_check,no_root_squash)
/exports/rw/machine1          192.168.66.0/24(rw,sync,no_subtree_check,no_root_squash)
```

### Client cmdline

```
root=/dev/nfs nfsroot=192.168.66.1:/exports/roots/alpine-rescue,vers=4.2,tcp ip=dhcp
```

Or initramfs that:

1. dhcp
2. mount squashfs from HTTP into tmpfs (RO)
3. mount NFS rw overlay for `/var` `/home` `/work`

**Build:** Alpine `mkinitfs` or Debian `dracut` with `nfs` module; store under catalog id `alpine-nfs`.

## WP3 — iSCSI root / data

1. `targetcli` LUN from LVM thin volume
2. CHAP
3. dracut `iscsi` module **or** iPXE `sanboot iscsi:...`
4. For “less preferred but simple”: entire root on LUN
5. For hybrid: OS in RAM/NFS RO + `/var` on small iSCSI

## WP4 — Catalog metadata

```json
{
  "id": "alpine-nfs",
  "mode": "nfs",
  "kernel": "vmlinuz",
  "initrd": "initrd",
  "cmdline": "root=/dev/nfs nfsroot=...",
  "ram_mb": 512,
  "requires_iscsi": false,
  "requires_nfs": true
}
```

GUI Boot tab shows mode badges (Feature 13).

## WP5 — Link drop behavior

Document and test:

| Mode | Unplug mid-session |
|---|---|
| RAM live | Continues until reboot need net |
| nfsroot | Hang/IO errors |
| iSCSI | SCSI timeouts; may remount |

Agent should warn before long NFS sessions on flaky 5G-only paths.

## Metrics

Record boot mode in eval JSON: `mode`, `t_shell`, `bytes_from_pi`, `persist_ok`.

## Implementation order

NVMe → NFS export of static root → PXE cmdline test → overlay RW → iSCSI LUN → GUI badges → metrics

## Acceptance

- Reboot target twice; files in NFS RW persist
- Installer on iSCSI completes without SD thrashing
- Mode comparison table filled with real numbers for report
