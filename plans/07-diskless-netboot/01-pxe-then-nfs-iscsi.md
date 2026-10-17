# Diskless — PXE → Kernel → NFS / iSCSI

## Preferred flow (mentor)

```
Firmware PXE/iPXE
    → TFTP/HTTP: kernel + small initramfs (drivers: NIC or USB-NCM, nfs/iscsi)
        → dhcp
            → mount RO root (nfsroot or squashfs-in-RAM)
                → mount RW netdisk (NFS overlay or iSCSI LUN) for /var, logs, work
```

### Variant A — Classic diskless NFS

- Kernel cmdline: `root=/dev/nfs nfsroot=192.168.66.1:/exports/alpine-root,vers=4 ip=dhcp`
- Export on Pi: `nfs-kernel-server`, RO base + optional `overlayfs` with upperdir on NVMe
- Pros: familiar Unix diskless model; easy to update root on Pi side
- Cons: chatty; needs decent link; lock/permission care

### Variant B — Squashfs in RAM + NFS/iSCSI data

- Initramfs loads squashfs RO into tmpfs (known contents, no persist)
- Separate mount `192.168.66.1:/exports/work` or iSCSI for persistent writes
- Pros: matches “RO known image in RAM; writes to netdisk”
- Cons: still some RAM use for squashfs

### Variant C — iSCSI root (less preferred but simpler block semantics)

- iPXE `sanboot` or initramfs logs into iSCSI LUN on Pi
- Entire rootfs is the LUN (ext4/xfs on NVMe-backed file)
- Pros: looks like a normal disk; installers love it
- Cons: heavier; less “elegant” than NFS diskless; still excellent for Proxmox-style installs

## Implementation notes

- Reuse Feature 1 HTTP catalog to hand out kernel/initrd pairs tagged `mode: nfs|iscsi|ram`
- Initramfs hooks: `dracut` network + `nfs`/`iscsi` modules; build once per arch
- Auth: NFS `sec=sys` only on isolated link; iSCSI CHAP; never on uplink

## Acceptance

- Alpine (or Debian) reaches a login prompt with `/` or `/work` backed by Pi without full RAM live image
- Document cmdline snippets per variant in catalog `meta.json`
