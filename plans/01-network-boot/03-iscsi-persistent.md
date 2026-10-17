# Network Boot — iSCSI Persistent Storage

## Problem

RAM-only images lose state on power-off. Unattended OS installs (proposal calls out Proxmox VE) and long repair sessions need a writable disk over the same dedicated NIC.

For the preferred **PXE → small kernel → NFS/iSCSI with RO-in-RAM + RW netdisk** architecture (and Pi NVMe backing), see **[07-diskless-netboot](../07-diskless-netboot/)** — this doc remains the iSCSI LUN mechanics piece.

## Approach

```
iPXE / OS  ──iSCSI──►  tgt / LIO on Pi  ──►  sparse image or LVM volume
```

### Phases

1. **MVP target**
   - Run Linux LIO (`targetcli`) or `tgt` exporting one LUN backed by a sparse file under `/var/lib/kvm/iscsi/`
   - iPXE `sanboot` or installer `cmdline` with `ip=dhcp` + iSCSI initiator params
   - Auth: CHAP at minimum on the dedicated link; never expose on uplink

2. **Catalog integration**
   - Mark images that need an iSCSI LUN (`requires_iscsi: true`)
   - `POST /api/iscsi/luns` create/resize/delete
   - Attach LUN id into boot cmdline when selected

3. **Unattended install path**
   - Document Proxmox VE (or chosen distro) autoinstall over iSCSI
   - Measure network/device load during install (eval metric)

### Relation to existing NBD

| Path | Direction | Use |
|---|---|---|
| NBD (`kvm_server.cpp`) | Engineer PC → Pi → USB gadget | Passthrough physical drive as USB media |
| iSCSI (this plan) | Pi → target NIC | Network disk for OS/installer |

Keep both; do not conflate APIs.

### Risks

- Pi CPU/SD write throughput during installs — use USB SSD for LUN backing
- Accidental wipe of wrong LUN — require confirmation + audit (Feature 4); agent treats as destructive

### Acceptance

- Installer can see and partition an iSCSI LUN
- LUN detach leaves no stale initiator sessions
- Disabled by default until explicitly enabled in `config/netboot.conf`
