# ADM09 — Virtual Media Compatibility Gaps and Conflict Model

Offline generation-specific classification and conflict guard in
`services/kvm-hub/media_compat_plan.py` (tested by
`tests/test_media_compat_plan.py`).

## Scope Boundary

- **Supported existing paths**: allowlisted network CD/DVD ISO mounts
  (`network_cd`, via `services/kvm-mcp/vmedia.py`) and hub-mediated USB gadget
  NBD drives (`nbd_remote_drive`).
- **Deferred gaps**: `virtual_floppy` and direct BMC `usb_image_upload` remain
  explicitly `unavailable` (`ui_state: "disabled_unavailable"`) until
  generation-specific interoperability fixtures are captured and verified.
- **Explicitly out of scope**: `client_streamed_storage`, Java iKVM Virtual
  Storage applets (`java_ikvm_applet`), and any browser-direct BMC credential
  exposure (`browser_direct_bmc_creds`) are `out_of_scope`
  (`ui_state: "hidden_out_of_scope"`).
- **No silent fallback or disruption**: selecting an unavailable, out-of-scope,
  or conflicting transport never remaps an existing drive, never falls back
  automatically to a different disk/transport, and never detaches a concurrent
  viewer session.

## Generation-Specific Matrix

| Generation | `network_cd` (CD-ROM) | `nbd_remote_drive` (USB Mass Storage) | `virtual_floppy` (Floppy) | `usb_image_upload` (USB Disk) | `client_streamed_storage` (Streamed Block) |
|---|---|---|---|---|---|
| `supermicro_x9_aten` | **Support** (hub SMB1 share via ATEN CGI; RO) | **Support** (hub USB gadget NBD; RO/RW) | **Defer** (`unavailable`; CGI semantics unverified) | **Defer** (`unavailable` on WPCM450) | **Out of scope** (Java runtime / browser creds) |
| `supermicro_x10_aten` | **Support** (Redfish OEM VM1 or ATEN `op.cgi`; RO) | **Support** (hub USB gadget NBD; RO/RW) | **Defer** (`unavailable`; `op.cgi` readback unverified) | **Defer** (`unavailable`; multipart upload unverified) | **Out of scope** (Java runtime / browser creds) |
| `redfish_standard` | **Support** (Redfish `VirtualMedia.InsertMedia`; RO) | **Support** (hub USB gadget NBD; RO/RW) | **Defer** (`unavailable`; Floppy slot discovery unverified) | **Defer** (`unavailable`; USBStick `WriteProtected` unverified) | **Out of scope** (browser creds) |
| `dell_idrac` | **Support** (iDRAC Redfish VirtualMedia CD/DVD; RO) | **Support** (hub USB gadget NBD; RO/RW) | **Defer** (`unavailable`; RemovableDisk slot unverified) | **Defer** (`unavailable`; direct upload unverified) | **Out of scope** (Java runtime / browser creds) |

## Interoperability Fixtures Needed Before Promoting Any Deferred Transport

1. **Virtual floppy (`virtual_floppy`)**:
   - X9: `x9_floppy_cgi_status_fixture`, `x9_floppy_upload_limit_fixture`
   - X10: `x10_floppy_op_cgi_fixture`, `x10_floppy_readback_fixture`
   - Redfish / iDRAC: `redfish_floppy_slot_fixture`, `redfish_floppy_write_protect_fixture`, `idrac_floppy_slot_fixture`
2. **USB image upload (`usb_image_upload`)**:
   - X9: `x9_usb_upload_capability_probe`
   - X10: `x10_usb_upload_cgi_fixture`, `x10_usb_slot_conflict_fixture`
   - Redfish / iDRAC: `redfish_usbstick_slot_fixture`, `redfish_write_protected_readback`, `idrac_usb_upload_fixture`

## Verification Scope

Offline unit tests only (`tests/test_media_compat_plan.py`). No live BMC media
action, deployment, or hardware verification is claimed.
