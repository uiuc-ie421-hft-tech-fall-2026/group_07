# Network Boot — Minimal Live Images & Linux Modes

## Problem

Boot catalog images should be as small and purpose-built as possible: faster transfer over USB-gadget-net or 1G link, less RAM pressure, clearer agent verify targets.

## Modes to support

| Mode | Persistence | Use |
|---|---|---|
| **RAM diskless** | None after power-off | memtest, Clonezilla scan, quick shell |
| **nfsroot** | RO root on Pi NFS; optional RW overlay on netdisk | Long repair sessions without huge initramfs |
| **iSCSI root / sanboot** | Block device on Pi NVMe | Installers, “almost installed” OS |
| **Hybrid** | Kernel+initrd via PXE; pivot to NFS/iSCSI | Preferred “not totally RAM-based” path — see [07-diskless-netboot](../07-diskless-netboot/) |

## Tuning checklist (per image)

- Strip firmware blobs not needed for target hardware class
- BusyBox or Alpine `virt`/`lts` minimal; avoid full desktop LiveCDs unless UI testing needs them
- Build with `mkosi` / Alpine `apkovl` / Debian live-build `smallest`
- Measure: image size, PXE TFTP+HTTP time, idle RAM after boot
- Tag in `meta.json`: `ram_mb`, `mode`, `size_bytes`, `agent_friendly`

## MVP catalog (size-ordered)

1. memtest86+ (tiny)
2. Alpine diskless rescue (~50–100MB class)
3. Custom “kvm-agent-helper” initramfs (dmidecode, smartctl, iperf, inventory poster)
4. Clonezilla / wipe (larger; destructive tag)
5. Full installer only when needed (iSCSI-backed)

## Acceptance

- At least one image boots in &lt;30s from Pi on dedicated 1G (or USB NCM) after iPXE
- Document build recipes under `images/` so catalog is reproducible
