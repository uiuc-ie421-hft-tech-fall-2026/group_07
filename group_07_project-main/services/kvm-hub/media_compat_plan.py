"""Generation-specific virtual media compatibility matrix and conflict guard (ADM09).

Classifies remaining media compatibility gaps — virtual floppy, BMC USB image
upload, and client-streamed virtual storage — alongside the existing supported
network CD/DVD and hub-mediated NBD remote drive paths.

Invariants:
- Unverified transports and unknown firmware generations remain explicitly
  ``unavailable`` (never guessed as supported).
- Java runtime applets and browser-exposed BMC credentials are explicitly
  ``out_of_scope``.
- Selecting an unavailable, deferred, out-of-scope, or conflicting transport
  never remaps an existing drive, never falls back automatically to another
  disk/transport, and never detaches a concurrent viewer session.
- Caller ``active_media`` and ``active_viewers`` structures are never mutated.
"""

from __future__ import annotations

import copy

FIRMWARE_GENERATIONS = (
    "supermicro_x9_aten",
    "supermicro_x10_aten",
    "redfish_standard",
    "dell_idrac",
)

TRANSPORTS = (
    "network_cd",
    "nbd_remote_drive",
    "virtual_floppy",
    "usb_image_upload",
    "client_streamed_storage",
)

OUT_OF_SCOPE_MECHANISMS = frozenset((
    "java_ikvm_applet",
    "browser_direct_bmc_creds",
    "client_streamed_storage",
))


def _row(
    generation: str,
    transport: str,
    *,
    device_type: str,
    source_ownership: str,
    attach_semantics: str,
    read_only_supported: bool | None,
    status: str,
    decision: str,
    conflicts_with: tuple[str, ...],
    ui_state: str,
    interoperability_fixtures_needed: tuple[str, ...],
    notes: str,
) -> dict:
    return {
        "generation": generation,
        "transport": transport,
        "device_type": device_type,
        "source_ownership": source_ownership,
        "attach_semantics": attach_semantics,
        "read_only_supported": read_only_supported,
        "status": status,
        "decision": decision,
        "conflicts_with": list(conflicts_with),
        "ui_state": ui_state,
        "interoperability_fixtures_needed": list(interoperability_fixtures_needed),
        "notes": notes,
    }


COMPATIBILITY_MATRIX: tuple[dict, ...] = (
    # --- Supermicro X9 (ATEN WPCM450) ---
    _row(
        "supermicro_x9_aten",
        "network_cd",
        device_type="cdrom",
        source_ownership="hub_share",
        attach_semantics="BMC mounts ISO over SMB1/NTLMv1 from hub allowlisted share via ATEN CGI",
        read_only_supported=True,
        status="supported",
        decision="support",
        conflicts_with=("mounted_cd",),
        ui_state="enabled",
        interoperability_fixtures_needed=("aten_vmstatus_xml", "aten_share_path_validation"),
        notes="Existing supported path (vmedia.py / aten_web.py); device IDs vary by firmware (0/1 vs 1/2).",
    ),
    _row(
        "supermicro_x9_aten",
        "nbd_remote_drive",
        device_type="usb_mass_storage",
        source_ownership="hub_nbd_client",
        attach_semantics="Hub USB gadget exposes client-backed NBD block device over host USB port",
        read_only_supported=True,
        status="supported",
        decision="support",
        conflicts_with=("attached_remote_drive",),
        ui_state="enabled",
        interoperability_fixtures_needed=("usb_gadget_lun_switch", "nbd_client_session"),
        notes="Existing hub-mediated USB gadget/NBD path; independent of BMC optical slot.",
    ),
    _row(
        "supermicro_x9_aten",
        "virtual_floppy",
        device_type="floppy",
        source_ownership="bmc_upload",
        attach_semantics="ATEN CGI floppy image upload/attach (unverified across 3.17/3.19)",
        read_only_supported=None,
        status="unavailable",
        decision="defer",
        conflicts_with=("active_floppy", "mounted_cd"),
        ui_state="disabled_unavailable",
        interoperability_fixtures_needed=("x9_floppy_cgi_status_fixture", "x9_floppy_upload_limit_fixture"),
        notes="Deferred: ATEN floppy upload CGI semantics and size limits are unverified.",
    ),
    _row(
        "supermicro_x9_aten",
        "usb_image_upload",
        device_type="usb_disk",
        source_ownership="bmc_upload",
        attach_semantics="Direct BMC flash/RAM USB image upload",
        read_only_supported=None,
        status="unavailable",
        decision="defer",
        conflicts_with=("mounted_cd", "attached_remote_drive"),
        ui_state="disabled_unavailable",
        interoperability_fixtures_needed=("x9_usb_upload_capability_probe",),
        notes="Unavailable on X9 WPCM450; use hub NBD remote drive or allowlisted SMB ISO instead.",
    ),
    _row(
        "supermicro_x9_aten",
        "client_streamed_storage",
        device_type="streamed_block",
        source_ownership="browser_client",
        attach_semantics="Java iKVM Virtual Storage applet streaming directly to BMC",
        read_only_supported=None,
        status="out_of_scope",
        decision="out_of_scope",
        conflicts_with=("active_viewer", "mounted_cd"),
        ui_state="hidden_out_of_scope",
        interoperability_fixtures_needed=(),
        notes="Out of scope: requires Java runtime and direct browser-to-BMC credentials.",
    ),

    # --- Supermicro X10 (ATEN AST2400 / Redfish 1.0) ---
    _row(
        "supermicro_x10_aten",
        "network_cd",
        device_type="cdrom",
        source_ownership="hub_share",
        attach_semantics="Redfish OEM VM1/CfgCD or ATEN op.cgi SMB ISO mount from allowlisted share",
        read_only_supported=True,
        status="supported",
        decision="support",
        conflicts_with=("mounted_cd",),
        ui_state="enabled",
        interoperability_fixtures_needed=("x10_vm1_redfish_fixture", "x10_op_cgi_vm_status_fixture"),
        notes="Existing supported path with Redfish-first and ATEN op.cgi fallback.",
    ),
    _row(
        "supermicro_x10_aten",
        "nbd_remote_drive",
        device_type="usb_mass_storage",
        source_ownership="hub_nbd_client",
        attach_semantics="Hub USB gadget exposes client-backed NBD block device over host USB port",
        read_only_supported=True,
        status="supported",
        decision="support",
        conflicts_with=("attached_remote_drive",),
        ui_state="enabled",
        interoperability_fixtures_needed=("usb_gadget_lun_switch", "nbd_client_session"),
        notes="Existing hub-mediated USB gadget/NBD path; independent of BMC optical slot.",
    ),
    _row(
        "supermicro_x10_aten",
        "virtual_floppy",
        device_type="floppy",
        source_ownership="bmc_upload",
        attach_semantics="ATEN op.cgi floppy/IMG attach (unverified on live X10 firmware)",
        read_only_supported=None,
        status="unavailable",
        decision="defer",
        conflicts_with=("active_floppy",),
        ui_state="disabled_unavailable",
        interoperability_fixtures_needed=("x10_floppy_op_cgi_fixture", "x10_floppy_readback_fixture"),
        notes="Deferred until X10 floppy attach/detach readback is captured and fixture-tested.",
    ),
    _row(
        "supermicro_x10_aten",
        "usb_image_upload",
        device_type="usb_disk",
        source_ownership="bmc_upload",
        attach_semantics="ATEN web multipart USB image upload (unverified)",
        read_only_supported=None,
        status="unavailable",
        decision="defer",
        conflicts_with=("mounted_cd", "attached_remote_drive"),
        ui_state="disabled_unavailable",
        interoperability_fixtures_needed=("x10_usb_upload_cgi_fixture", "x10_usb_slot_conflict_fixture"),
        notes="Deferred: unverified transport; hub NBD remote drive covers writable/large images.",
    ),
    _row(
        "supermicro_x10_aten",
        "client_streamed_storage",
        device_type="streamed_block",
        source_ownership="browser_client",
        attach_semantics="Java/HTML5 direct client-streamed virtual storage to BMC",
        read_only_supported=None,
        status="out_of_scope",
        decision="out_of_scope",
        conflicts_with=("active_viewer", "mounted_cd"),
        ui_state="hidden_out_of_scope",
        interoperability_fixtures_needed=(),
        notes="Out of scope: Java runtime and browser BMC credential exposure are prohibited.",
    ),

    # --- Standard Redfish ---
    _row(
        "redfish_standard",
        "network_cd",
        device_type="cdrom",
        source_ownership="hub_share",
        attach_semantics="Redfish VirtualMedia.InsertMedia over allowlisted HTTP/HTTPS/CIFS/NFS URL",
        read_only_supported=True,
        status="supported",
        decision="support",
        conflicts_with=("mounted_cd",),
        ui_state="enabled",
        interoperability_fixtures_needed=("redfish_vmedia_cd_fixture",),
        notes="Existing supported path via standard Redfish VirtualMedia.",
    ),
    _row(
        "redfish_standard",
        "nbd_remote_drive",
        device_type="usb_mass_storage",
        source_ownership="hub_nbd_client",
        attach_semantics="Hub USB gadget exposes client-backed NBD block device over host USB port",
        read_only_supported=True,
        status="supported",
        decision="support",
        conflicts_with=("attached_remote_drive",),
        ui_state="enabled",
        interoperability_fixtures_needed=("usb_gadget_lun_switch", "nbd_client_session"),
        notes="Existing hub-mediated NBD path.",
    ),
    _row(
        "redfish_standard",
        "virtual_floppy",
        device_type="floppy",
        source_ownership="hub_share",
        attach_semantics="Redfish VirtualMedia slot advertising MediaTypes=['Floppy']",
        read_only_supported=True,
        status="unavailable",
        decision="defer",
        conflicts_with=("active_floppy",),
        ui_state="disabled_unavailable",
        interoperability_fixtures_needed=("redfish_floppy_slot_fixture", "redfish_floppy_write_protect_fixture"),
        notes="Deferred: no target board in the fleet requires floppy media; slot discovery unverified.",
    ),
    _row(
        "redfish_standard",
        "usb_image_upload",
        device_type="usb_disk",
        source_ownership="hub_share",
        attach_semantics="Redfish VirtualMedia slot advertising MediaTypes=['USBStick'] via network URL",
        read_only_supported=True,
        status="unavailable",
        decision="defer",
        conflicts_with=("attached_remote_drive",),
        ui_state="disabled_unavailable",
        interoperability_fixtures_needed=("redfish_usbstick_slot_fixture", "redfish_write_protected_readback"),
        notes="Deferred until vendor USBStick slot semantics and WriteProtected readback are fixture-verified.",
    ),
    _row(
        "redfish_standard",
        "client_streamed_storage",
        device_type="streamed_block",
        source_ownership="browser_client",
        attach_semantics="Direct browser streaming to BMC virtual media endpoint",
        read_only_supported=None,
        status="out_of_scope",
        decision="out_of_scope",
        conflicts_with=("active_viewer",),
        ui_state="hidden_out_of_scope",
        interoperability_fixtures_needed=(),
        notes="Out of scope: browser must never hold direct BMC credentials.",
    ),

    # --- Dell iDRAC ---
    _row(
        "dell_idrac",
        "network_cd",
        device_type="cdrom",
        source_ownership="hub_share",
        attach_semantics="iDRAC Redfish VirtualMedia CD/DVD mount over allowlisted HTTP/HTTPS/CIFS/NFS URL",
        read_only_supported=True,
        status="supported",
        decision="support",
        conflicts_with=("mounted_cd",),
        ui_state="enabled",
        interoperability_fixtures_needed=("idrac_vmedia_cd_fixture",),
        notes="Supported through the Redfish VirtualMedia path.",
    ),
    _row(
        "dell_idrac",
        "nbd_remote_drive",
        device_type="usb_mass_storage",
        source_ownership="hub_nbd_client",
        attach_semantics="Hub USB gadget exposes client-backed NBD block device over host USB port",
        read_only_supported=True,
        status="supported",
        decision="support",
        conflicts_with=("attached_remote_drive",),
        ui_state="enabled",
        interoperability_fixtures_needed=("usb_gadget_lun_switch", "nbd_client_session"),
        notes="Existing hub-mediated NBD path.",
    ),
    _row(
        "dell_idrac",
        "virtual_floppy",
        device_type="floppy",
        source_ownership="hub_share",
        attach_semantics="iDRAC VirtualMedia RemovableDisk/Floppy slot",
        read_only_supported=True,
        status="unavailable",
        decision="defer",
        conflicts_with=("active_floppy",),
        ui_state="disabled_unavailable",
        interoperability_fixtures_needed=("idrac_floppy_slot_fixture",),
        notes="Deferred: unverified on lab hardware.",
    ),
    _row(
        "dell_idrac",
        "usb_image_upload",
        device_type="usb_disk",
        source_ownership="bmc_upload",
        attach_semantics="iDRAC direct USB image upload",
        read_only_supported=None,
        status="unavailable",
        decision="defer",
        conflicts_with=("attached_remote_drive",),
        ui_state="disabled_unavailable",
        interoperability_fixtures_needed=("idrac_usb_upload_fixture",),
        notes="Deferred: unverified transport.",
    ),
    _row(
        "dell_idrac",
        "client_streamed_storage",
        device_type="streamed_block",
        source_ownership="browser_client",
        attach_semantics="Java/HTML5 virtual console direct media streaming",
        read_only_supported=None,
        status="out_of_scope",
        decision="out_of_scope",
        conflicts_with=("active_viewer",),
        ui_state="hidden_out_of_scope",
        interoperability_fixtures_needed=(),
        notes="Out of scope: Java runtime and browser BMC credential exposure remain excluded.",
    ),
)

_ROW_INDEX = {(row["generation"], row["transport"]): row for row in COMPATIBILITY_MATRIX}


def get_compatibility_matrix(generation: str | None = None) -> list[dict]:
    """Return a deep copy of the compatibility matrix, optionally filtered by generation."""
    if generation is None:
        return copy.deepcopy(list(COMPATIBILITY_MATRIX))
    return copy.deepcopy([row for row in COMPATIBILITY_MATRIX if row["generation"] == generation])


def lookup_capability(generation: str, transport: str) -> dict:
    """Look up a single (generation, transport) row, returning explicit unavailable/out_of_scope for unknowns."""
    if transport in OUT_OF_SCOPE_MECHANISMS and (generation, transport) not in _ROW_INDEX:
        return _row(
            generation,
            transport,
            device_type="unknown",
            source_ownership="browser_client",
            attach_semantics="Excluded mechanism (Java runtime or browser BMC credentials)",
            read_only_supported=None,
            status="out_of_scope",
            decision="out_of_scope",
            conflicts_with=(),
            ui_state="hidden_out_of_scope",
            interoperability_fixtures_needed=(),
            notes="Explicitly out of scope: Java runtime and browser credential exposure are prohibited.",
        )
    row = _ROW_INDEX.get((generation, transport))
    if row is not None:
        return copy.deepcopy(row)
    return _row(
        generation,
        transport,
        device_type="unknown",
        source_ownership="unknown",
        attach_semantics="Unverified firmware generation or transport combination",
        read_only_supported=None,
        status="unavailable",
        decision="defer",
        conflicts_with=(),
        ui_state="disabled_unavailable",
        interoperability_fixtures_needed=("generation_transport_probe_fixture",),
        notes="Unverified combination remains explicitly unavailable with no automatic fallback.",
    )


def evaluate_media_selection(
    *,
    generation: str,
    transport: str,
    active_media: dict | None = None,
    active_viewers: list[dict] | None = None,
) -> dict:
    """Evaluate selecting a media transport against active disks and concurrent viewers.

    Never remaps an existing drive, never automatically falls back to another
    disk/transport, never detaches a concurrent viewer, and never mutates caller
    state.
    """
    media_snap = copy.deepcopy(active_media) if isinstance(active_media, dict) else {}
    viewers_snap = copy.deepcopy(active_viewers) if isinstance(active_viewers, list) else []

    capability = lookup_capability(generation, transport)
    conflicts: list[dict] = []

    # Check conflicts with currently attached media and concurrent viewers.
    for conflict_key in capability["conflicts_with"]:
        if conflict_key == "active_viewer":
            if viewers_snap:
                conflicts.append({
                    "kind": "active_viewer",
                    "detail": (
                        f"{len(viewers_snap)} concurrent viewer session(s) active; "
                        "media selection must never detach viewers"
                    ),
                })
        else:
            existing = media_snap.get(conflict_key)
            if isinstance(existing, dict) and existing.get("attached", True):
                device_kind = existing.get("device_type") or conflict_key
                conflicts.append({
                    "kind": conflict_key,
                    "existing_device_type": device_kind,
                    "detail": (
                        f"existing {device_kind} ({conflict_key}) is already attached; "
                        "cannot remap or silently replace"
                    ),
                })

    if capability["status"] == "out_of_scope":
        allowed = False
        result_status = "out_of_scope"
        status_text = (
            f"Transport {transport!r} is out of scope on {generation!r} "
            "(Java runtime and browser credential exposure are excluded); "
            "existing media and viewers remain unchanged."
        )
    elif capability["status"] != "supported":
        allowed = False
        result_status = "unavailable"
        status_text = (
            f"Transport {transport!r} ({capability['device_type']}) is unavailable on "
            f"{generation!r}; existing media and viewers remain unchanged with no fallback."
        )
    elif conflicts:
        allowed = False
        result_status = "conflict"
        status_text = (
            f"Transport {transport!r} ({capability['device_type']}) conflicts with active "
            f"session/media on {generation!r}; existing media and viewers remain unchanged."
        )
    else:
        allowed = True
        result_status = "ready"
        status_text = (
            f"Transport {transport!r} ({capability['device_type']}) is supported on "
            f"{generation!r} with no active conflicts."
        )

    return {
        "generation": generation,
        "transport": transport,
        "device_type": capability["device_type"],
        "allowed": allowed,
        "status": result_status,
        "decision": capability["decision"],
        "ui_state": capability["ui_state"],
        "status_text": status_text,
        "conflicts": conflicts,
        "remapped_existing_drive": False,
        "fallback_transport": None,
        "detached_viewers": [],
        "preserved_media": media_snap,
        "preserved_viewers": viewers_snap,
        "capability": capability,
    }
