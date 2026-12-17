# X10 rescue live check — 2026-12-16

The team supplied a console screenshot of a RAM-disk boot on the X10. The
operator's concurrent test record in `USER-TODO.md` item 44 says the X10 BMC
mounted `hello-x10.iso` from the hub's SMB share through its web interface and
the RAM disk printed `RESULT: PASS` after writing and reading a tmpfs file.
Read-only checks on the hub found:

- `kvm-netboot`, `kvm-boot-http`, `kvm-web` and `kvm-stream` active.
- `GET /api/netboot` reported enabled, `hostStatus: ok`, and the menu at
  `http://100.69.0.120:8001/boot/menu.ipxe`.
- The live PXE menu included `Alpine rescue RAM from the Pi`, chaining
  `/rescue/alpine/boot.ipxe`. That script pointed at the hub's rescue kernel and
  initramfs. Range requests for the kernel, initramfs, modloop, overlay and
  repository index each returned HTTP 206. This establishes availability of
  the PXE assets, not that the X10 used them in this test.
- The `x10` target's BMC at `192.168.50.12` identified itself as a Supermicro
  `X10DRU-XLL`, firmware 3.27, and reported host power on. Its sensor overview
  flagged `VBAT` at 0.9 V as non-recoverable. No BIOS change was attempted.

This establishes a RAM-disk virtual-CD boot from a hub-hosted ISO on the X10.
It does **not** close M4's persistent network-disk test: `rescue_nfs_test.py
status` reported `apply has not run`, and `nfs-server`, `tgt` and `kvm-iscsi`
were inactive. The X10 host lacks a NIC until its Ultra riser is installed;
the network-disk write, reboot and persistence check remain to be done.

The X10 BMC's current Redfish service reported version 1.0.0, but read-only GETs
of `/redfish/v1/Managers/1/VirtualMedia`, `/redfish/v1/Managers/1/VM1`, and
`/redfish/v1/Managers/1/VM1/CfgCD` all returned unsupported. The deployed
`virtual_media_status` call likewise returned unsupported. This does not
contradict the operator's successful manual mount through the BMC's CGI web
interface (`/cgi/op.cgi`). The hub's X10 virtual-media driver needs a supported
CGI path for this firmware; its assumed Redfish OEM path did not work. The hub
was running release `8a8ffcd28541` during these read-only checks; this check
made no deployment or BMC mutation.
