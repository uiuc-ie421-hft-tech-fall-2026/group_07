# Feature 7 — Diskless / Hybrid Netboot (NFS + iSCSI + Pi NVMe)

**Science hook:** RAM rescue and remote storage have different persistence and failure properties; see the [datacenter science primer](../../group_07_project-main/docs/datacenter-science.md).

**Idea (mentor preference):** PXE should **not** have to be totally RAM-based. Prefer: PXE a small kernel/initramfs → enough drivers to talk to the network → mount **NFS or iSCSI** backed by an **NVMe on the Raspberry Pi**. Read-only root can live in local RAM (or nfsroot RO); **persistent writes go to a netdisk**.

**Less preferred (still useful):** skip ramdrive; get just enough networking to iSCSI the whole root over the link (“sanboot style”).

This extends [01-network-boot](../01-network-boot/) with the persistence architecture that makes long sessions and agent tooling practical.

## Sub-plans

| Doc | Scope |
|---|---|
| [01-pxe-then-nfs-iscsi.md](01-pxe-then-nfs-iscsi.md) | Two-stage boot; RO RAM vs nfsroot; RW netdisk |
| [02-pi-nvme-backing.md](02-pi-nvme-backing.md) | NVMe on Pi as NFS/iSCSI backing store |
| [03-boot-mode-comparison.md](03-boot-mode-comparison.md) | RAM-only vs NFS vs iSCSI tradeoffs + eval metrics |
| [04-t9-live-test.md](04-t9-live-test.md) | Step-by-step live T9 run on the LAN: SD-card export, rescue boot, marker across a reboot, collectors, import timers, timing |

## Success criteria

- [ ] Target PXE-boots small kernel, then mounts root or data from Pi
- [ ] Power cycle of target does not require re-copying multi‑GB image into RAM
- [ ] Persistent writes survive target reboot (netdisk)
- [ ] Pi NVMe (or USB3 SSD) used as backing — not microSD for RW load
- [ ] Measured: boot time and link utilization for each mode
