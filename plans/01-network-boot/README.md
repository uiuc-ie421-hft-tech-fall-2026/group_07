# Feature 1 — Network Boot

**Science hook:** Network boot trades local media for an isolated network failure domain; see the [datacenter science primer](../../group_07_project-main/docs/datacenter-science.md).

**Proposal goal:** Serve RAM-resident distro and utility images over the target’s NIC, with iSCSI for persistent storage. Stop relying solely on USB-emulated boot media.

**Why it matters:** The prototype already boots targets from uploaded ISOs / NBD via USB mass storage (`set_usb_image`, UDC rebind). That works but is slow on large images, depends on USB enumeration, and cannot serve a curated catalog of known-good RAM images the way PXE/iPXE can.

## Sub-plans

| Doc | Scope |
|---|---|
| [01-proxy-dhcp-tftp-ipxe.md](01-proxy-dhcp-tftp-ipxe.md) | Isolated NIC, proxy-DHCP, TFTP, iPXE chainload, UEFI HTTP Boot |
| [02-image-catalog-http.md](02-image-catalog-http.md) | Image store, HTTP file server, menu / selection API |
| [03-iscsi-persistent.md](03-iscsi-persistent.md) | iSCSI targets for persistent disks / unattended installs |
| [04-minimal-live-images.md](04-minimal-live-images.md) | Tiny LiveCD/rescue modes; size tuning |
| [05-utility-image-recipes.md](05-utility-image-recipes.md) | Reproducible Debian Live, memtest86+, and Clonezilla recipes; catalog gaps and R07 criteria |

**Related (extended):** [07-diskless-netboot](../07-diskless-netboot/) (PXE→NFS/iSCSI on Pi NVMe), [06-usb-gadget-extensions](../06-usb-gadget-extensions/) (PXE over USB-NCM, no Ethernet cable).

## Success criteria

- [ ] Target can PXE/UEFI-HTTP boot into Alpine diskless, Debian Live, memtest86+, Clonezilla without USB media
- [ ] Images run from RAM by default; power-off leaves no residual network dependency
- [ ] Engineer (or agent) can pick an image via `/api/boot-images` + Boot tab (MVP M3/M5)
- [ ] Optional iSCSI/NFS persist path when NVMe present (MVP M4 / Feature 7)
- [ ] Boot select audit-logged (Feature 4)
- [ ] `GET|PATCH /api/netboot` controls service without colliding with USB `/api/files`

## Dependencies

- Dedicated Ethernet between Pi and target NIC (not the site uplink)
- Feature 4 auth before exposing boot/image APIs beyond lab network
- Complements (does not replace) existing USB virtual media

## Out of scope (for now)

- Multi-target fleet PXE across VLANs
- Signed image attestation (nice-to-have later)
