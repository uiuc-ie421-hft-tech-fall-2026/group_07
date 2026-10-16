# Diskless — NVMe (or USB3 SSD) on the Pi

## Problem

Serving NFS/iSCSI from the Pi microSD will thrash and die under installer or overlay writes. Persistent netdisk needs real storage on the KVM device.

## Approach

1. Attach NVMe via USB3 enclosure or CM4/Pi5 PCIe path (Pi 4: USB3 enclosure is the realistic path)
2. Partition example:
   - `nvme0n1p1` — image catalog / ISO store
   - `nvme0n1p2` — NFS exports (`/exports`)
   - `nvme0n1p3` — iSCSI LIO backing store (LVM thin pool preferred)
3. systemd mounts before `kvm-netboot.service`
4. Monitor SMART on the Pi’s own NVMe (`GET /api/device/storage`)

## Sizing (lab)

| Role | Suggested |
|---|---|
| Catalog images | 64–128 GB |
| NFS roots + overlays | 64 GB |
| iSCSI LUNs for installs | 128+ GB thin |

## Acceptance

- fio or installer write test does not stall video/HID path unacceptably
- SD card only for Pi OS root (or move Pi root to NVMe too if time allows)
