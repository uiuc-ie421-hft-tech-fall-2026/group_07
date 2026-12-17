# X10 rescue live check — 2026-12-16

The team supplied a console screenshot of the X10 booted into the Alpine RAM
rescue image from the hub. Read-only checks on the hub during that boot found:

- `kvm-netboot`, `kvm-boot-http`, `kvm-web` and `kvm-stream` active.
- `GET /api/netboot` reported enabled, `hostStatus: ok`, and the menu at
  `http://100.69.0.120:8001/boot/menu.ipxe`.
- The live menu included `Alpine rescue RAM from the Pi`, chaining
  `/rescue/alpine/boot.ipxe`. That script pointed at the hub's rescue kernel and
  initramfs. Range requests for the kernel, initramfs, modloop, overlay and
  repository index each returned HTTP 206.
- The `x10` target's BMC at `192.168.50.12` identified itself as a Supermicro
  `X10DRU-XLL`, firmware 3.27, and reported host power on. Its sensor overview
  flagged `VBAT` at 0.9 V as non-recoverable. No BIOS change was attempted.

This establishes a RAM-rescue network boot on the X10. It does **not** close M4's
persistent network-disk test: `rescue_nfs_test.py status` reported `apply has not
run`, and `nfs-server`, `tgt` and `kvm-iscsi` were inactive. A file write,
reboot and persistence check on the target remain to be done.

The X10 BMC's current Redfish service reported version 1.0.0, but read-only GETs
of `/redfish/v1/Managers/1/VirtualMedia`, `/redfish/v1/Managers/1/VM1`, and
`/redfish/v1/Managers/1/VM1/CfgCD` all returned unsupported. The deployed
`virtual_media_status` call likewise returned unsupported. The screenshot is
evidence of PXE/iPXE boot, not BMC virtual media. The assumed X10 OEM virtual
media path in `docs/BMC-VIRTUAL-MEDIA.md` needs investigation on this firmware
before any mount test. The hub was running release `8a8ffcd28541` during this
check; no deployment or BMC mutation was made.
