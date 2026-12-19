# Supermicro ATEN/IPMI console parity inventory — 2026-12-18

Issue #18 asks how far this product is from the Supermicro ATEN BMC web console on the X9/X10 generation, and then asks for a first backend slice. This document is the inventory. It is not a live verification record: no BMC mutation, reboot, firmware action, user change, or network change was made for it.

Status words here are deliberately narrow:

- **have** — a useful equivalent exists through at least one supported product interface. It may still be backend-only; the notes say when there is no general UI.
- **partial** — a meaningful subset exists, but an important console behavior, write path, generation, or core interaction is absent.
- **missing** — no real product implementation. `ipmi_raw` is not counted as parity: it is an audited full-access escape hatch, not a safe modeled feature.

## Sources, in the order trusted here

1. This repository's implementation and dated hardware records. In particular `services/kvm-mcp/`, `services/kvm-bmc-video/main.py`, `docs/BMC-VIRTUAL-MEDIA.md`, `docs/CONSOLE.md`, `docs/FANS.md`, `docs/SCREEN-READING.md`, `plans/X10-RESCUE-LIVE-CHECK-2026-12-16.md`, and `plans/X10-LIVE-VERIFICATION-2026-12-18.md`.
2. Supermicro's X9 ATEN GPL web/source artifacts already interpreted in `docs/BMC-VIRTUAL-MEDIA.md`, plus the X9 and X10+ IPMI user manuals for menu structure and privilege semantics.
3. `ipmitool` behavior and IPMI boot/LAN output for protocol semantics.
4. Community BMC clients only for endpoints the repo has not verified, especially bmclib's X10 form models. Those entries are marked third-party and are not treated as ready-to-write facts.

The manual's configuration surface varies by board and firmware. The widest X10-era list is: Alerts, Date and Time, LDAP, Active Directory, RADIUS, Mouse Mode, Network, Dynamic DNS, Remote Session, SMTP, SSL Certificate, Users, Port, IP Access Control, SNMP, Fan Mode, Web Session, Syslog, KCS Control, and SSDP. X9 firmware has a smaller list; some rows below are therefore X10-era rather than guaranteed on the lab X9.

## The important baseline finding

Most of the first backend slice was **not actually missing** when issue #18 was opened:

- Boot-device read/write already existed as `get_boot_device` and `set_boot_device` in `services/kvm-mcp/server.py`, implemented over IPMI boot parameter 5 and Redfish where available.
- Fan mode and duty reads/writes already existed as `get_fan_status`, `set_fan_mode`, and `set_fan_duty`. The X9 driver already remembered a BMC refusal and reported `fan_duty` unsupported instead of pretending the write worked.
- IPMI user listing already existed in `IpmiDriver.users()` but was only embedded in `get_bmc_network`; there was no standalone users tool.
- LAN configuration reading already existed in `IpmiDriver.lan_config()` and was exposed through `get_bmc_network`, but only as a small flat subset of `lan print`.

The first slice therefore closes real representation and coverage gaps rather than duplicating control logic: canonical boot-flag parsing, a fuller sanitized LAN parser, a dedicated read-only users tool, and protocol-level tests for the existing fan/boot access and error behavior.

## Capability matrix

| Supermicro console capability | Product status | What exists, and what does not |
|---|---|---|
| System dashboard / system information | **partial** | `detect_bmc`, `server_overview`, `get_inventory`, fleet cards, and the inventory UI expose firmware, board/system inventory, power, sensors, events, and capability state. There is no single BMC-style system page that also presents every network/power-supply detail in the console's layout. |
| FRU reading | **have** | IPMI `fru print 0` is modeled in `get_inventory`; the Inventory page can read BMC identity fields. No FRU write exists, which is appropriate for this slice. |
| Sensor readings | **have** | `get_sensors` parses `sensor` and SDR output, Redfish sensor paths exist, the sidecar records trends, and the BMC tab/fleet views show readings and attention. |
| Sensor threshold display | **partial** | IPMI threshold fields are parsed and used by fan control. There is no console-equivalent threshold table/editor. Fan-threshold adjustment is documented as manual `ipmitool sensor thresh` work, not automated. |
| Sensor threshold writes | **missing** | No modeled write. This is a safety-sensitive later slice, not a read-inventory gap. |
| Health event log / SEL read | **have** | `get_event_log` parses SEL entries; overview and UI paths use recent events. Filtering/saving as in the BMC page is not reproduced. |
| Health event log clear | **have** | `clear_event_log` exists as a full-access destructive MCP tool and is audited. There is no general operator UI button; routine-check flows can surface the need without becoming an uncontrolled erase path. |
| Event acknowledgement | **missing** | Newer ATEN pages can mark and clear acknowledgements; no product model exists. |
| Power consumption / power-source health | **partial** | Generic sensor and power-supply inventory paths expose what the BMC publishes. There is no dedicated PMBus/power-consumption page equivalent. |
| Storage monitoring | **missing** | X10-era BMC storage monitoring and RAID/storage detail are not implemented. |
| iKVM video, keyboard, and mouse | **partial** | `kvm-bmc-video` bridges ATEN's RFB-like iKVM into the browser without exposing BMC credentials, with view-only filtering and optional wake. X9 moving video has dated 2026-12-08 product evidence; an earlier X9 input observation is not dated in that record. X10 has dated 2026-12-18 automated handshake, framebuffer-update, and benign input-transport evidence, but not human browser observation of moving video or a visible host response. The X9 single-session/busy behavior is represented honestly. |
| Console preview / screenshot | **have** | `console_screenshot` uses the ATEN preview path or a browser-console frame, with BMP conversion and busy/placeholder detection. The Servers page and screen-reading pipeline use the same source. |
| SOL console | **partial** | `serial_console` can read and type through IPMI SOL with strict control gating. There is no browser SOL terminal UI; this issue's first pass intentionally does not add one. |
| Power control | **have** | MCP `power` covers on, immediate off, graceful shutdown, cycle, reset, and diagnostic interrupt, with auditing and access tiers. The management console uses BMC power when the verified sidecar path is available and otherwise uses hub pins; fleet-wide generic BMC power buttons are not a full console clone. |
| Boot-device override read/write | **have** | `get_boot_device`/`set_boot_device` support none, PXE, disk, safe, diagnostic partition, CD, BIOS setup, and floppy with one-shot/persistent and EFI/legacy flags. The X10 live record includes a one-time legacy CD override armed through the virtual-media boot workflow and later read as consumed. The only general UI exposure is that deliberate workflow; there is no standalone boot-device editor. |
| Virtual CD/DVD network image | **have** | Status/mount/eject exist for X9 ATEN CGI, X10 ATEN `op.cgi`, Redfish standard virtual media, and the older Supermicro OEM Redfish shape, with source allow-listing and audited mutations. UI and MCP both expose it. |
| Virtual floppy/USB image | **missing** | The product models the CD/DVD use case. It does not implement ATEN floppy image upload/mount semantics. |
| Java iKVM Virtual Storage streaming | **missing** | The client-streamed virtual-storage protocol is not implemented. The hub's network-share CD path is the supported substitute, not protocol parity. |
| Virtual Media Attach Mode / remote session settings | **missing** | The product depends on the BMC already permitting virtual media; it cannot inspect or change attach mode or related remote-session settings. |
| Alerts / alert destinations | **missing** | ATEN alert tables, test alerts, and deletion are absent. The hub monitor can notify people, but that is a product feature, not BMC alert parity. |
| Platform event filters/actions (PEF) | **missing** | No event-filter, alert-policy, or action model exists. |
| Date, time, and NTP | **missing** | No read or write. |
| LDAP authentication | **missing** | No read or write. |
| Active Directory authentication | **missing** | No read or write. |
| RADIUS authentication | **missing** | No read or write. |
| Mouse mode setting | **missing** | The browser console sends input through the existing ATEN session but cannot read or change absolute/relative/single-mouse configuration. |
| Network configuration read | **partial** | `get_bmc_network` reads `lan print` plus Supermicro dedicated/shared/failover mode. The first slice expands parsing to IPv4, gateways, VLAN, ARP, authentication/cipher, and lockout fields. IPv6, hostname, DNS, RMCP port, link details, and the web-only network form are not fully modeled. |
| Network configuration write | **missing** | No static/DHCP, VLAN, DNS, hostname, IPv6, or LAN-interface write exists. |
| Dynamic DNS | **missing** | No read or write. |
| SMTP server settings | **missing** | No read or write. Again, hub notifications are not BMC SMTP parity. |
| SSL certificate inspect/upload | **missing** | No certificate expiry/identity read and no upload. This is one of the clearest remaining operational gaps. |
| User list | **partial** | IPMI `user list` is modeled. Before this branch it was only embedded in `get_bmc_network`; the slice adds dedicated read-only `get_bmc_users`. It reports IDs, names, channel privilege, callin, link-auth, and IPMI-messaging flags, never passwords. |
| User add/modify/delete | **missing** | No write path. The ATEN form and IPMI user commands both need careful privilege and password handling before this is safe. |
| Port/service enable settings | **missing** | HTTP/HTTPS/iKVM/virtual-media/SSH/WSMAN/SNMP ports, service enables, and SSL redirect are not modeled. |
| IP access control rules | **missing** | No read or write. |
| SNMP settings | **missing** | No read or write. The LAN parser deliberately omits the SNMP community string even when `lan print` exposes it. |
| Fan mode read/set | **have** | Supermicro Standard/Full/Optimal/Heavy I/O and, where offered, PUE are modeled through OEM IPMI commands. The X10 live record includes full/optimal writes with fresh readback and restoration. The sidecar UI offers fan control for the one verified server it manages; there is no direct per-fleet-server fan-mode editor. |
| Per-zone fan duty read/write | **partial** | X10+ read/write exists through the Supermicro command surface; the X10 live record includes 100% writes to both zones with readback and restoration, but lower manual duty was not tested. X9 has no documented duty readback; the driver reports only what this hub last set. Some X9 firmware refuses the write (`rsp=0x82` on the test board); that refusal is cached and reported as unsupported rather than hidden. |
| Web session timeout/settings | **missing** | No read or write. |
| Syslog | **missing** | No read or write. |
| KCS control | **missing** | No read or write. |
| SSDP | **missing** | No read or write. |
| BMC firmware update | **missing** | No upload/update workflow. This must remain a separate high-risk slice with image validation, preservation choices, rollback expectations, and explicit live approval. |
| SDR update | **missing** | No implementation. |
| BMC unit reset | **have** | `reset_bmc` exists as audited full access. There is no general maintenance UI. |
| iKVM reset | **missing** | No modeled reset of the iKVM/virtual-media subsystem. A BMC reset is a coarser operation and is not presented as equivalent. |
| Factory default restore | **missing** | No implementation; appropriately destructive if ever added. |
| IPMI configuration save/reload | **missing** | No backup/restore model. |
| Maintenance/system event log enablement | **missing** | No implementation. |
| UEFI BIOS update through BMC | **missing** | No implementation. License, image format, power state, and recovery semantics make this a separate project. |
| License activation | **missing** | No implementation. It is only relevant where licensed features such as BIOS update are pursued. |
| POST snooping | **missing** | No Port80/POST-code read model. Screen reading can infer visible POST state, but that is not the same capability. |
| SMC RAKP toggle | **missing** | No read or write. |
| Troubleshooting archive/download | **missing** | No implementation. The hub maintenance report is not the BMC vendor bundle. |
| UID/chassis locator | **have** | `identify_led` wraps IPMI chassis identify with control access and audit. There is no fleet/server UI button. |

## ATEN endpoint and protocol inventory

Confidence labels are deliberately separate: **implemented** means product code implements the behavior (possibly with fake tests only); **live evidence** means a dated hardware record through the product path exists; **GPL/manual** means the X9 GPL artifacts or Supermicro manual establish the console behavior; **third-party** means a community implementation or public report is the best current source and the exact firmware behavior still needs validation before a write tool is built.

| Surface | Endpoint / protocol | Key semantics | Confidence and product use |
|---|---|---|---|
| Web login/session | POST `/cgi/login.cgi` with form fields `name` and `pwd`; SID cookie; `/cgi/logout.cgi` | Login replies alone are not a reliable success signal on every firmware; an authenticated XML endpoint or cookie behavior must be checked. HTTPS is required for `web = auto`; plain HTTP must be explicitly configured. | **implemented; live evidence** for the X9/X10 web paths that use it. Used by `aten_web.py`, `supermicro.py`, and `kvm-bmc-video`. Passwords stay server-side. |
| iKVM token | `/cgi/url_redirect.cgi?url_name=man_ikvm`, then `url_name=ikvm&url_type=jwsk` | XML arguments carry the host, a short-lived token user/password, and port 5900. Tokens are never logged. | **implemented; live evidence** through `kvm-bmc-video/main.py` on the X9 and the automated X10 transport check. |
| iKVM transport | TCP 5900, ATEN RFB variant | ATEN key/pointer messages are 18 bytes; video start is the `0x37 0x07 0x07 0x80` sequence. View-only mode must filter input messages byte-exactly rather than merely hiding controls. | **implemented; live evidence** for frame/input transport, with the X10 human-browser caveat in the matrix above. Frame sharing, heartbeat, input filtering, and wake gating are in `kvm-bmc-video`. |
| Console preview | `/cgi/CapturePreview.cgi` | Returns a small BMP preview; a tiny placeholder is not a real console frame, and the X9 can refuse while its one iKVM session is occupied. | **implemented; live evidence** for X10 screenshot capture, with PNG conversion and busy detection in the shared preview code. |
| SMBIOS inventory | POST `/cgi/ipmi.cgi` with `SMBIOS_INFO.XML=(0,0)` | XML contains system/BIOS/CPU/DIMM/PSU fields. The product keeps explicit non-secret inventory fields and drops serial-heavy raw XML. | **implemented** in `supermicro.smbios_inventory`; this inventory does not assert separate dated live acceptance for that endpoint. |
| Sensors | `/cgi/ipmi.cgi` sensor XML requests such as `SENSOR_INFO.XML` / `SENSOR_INFO_FOR_SYS_HEALTH.XML` | Web console renders readings and thresholds from XML. | **GPL/third-party for endpoint details.** Product intentionally uses standard IPMI `sensor`/`sdr` instead. |
| Health event log | `/cgi/ipmi.cgi` `SEL_INFO.XML=(start,end)` fragments | Web console paginates raw SEL records and decodes sensor/event types. | **GPL/third-party for endpoint details.** Product uses standard IPMI `sel`. |
| Power | `/cgi/ipmi.cgi` `POWER_INFO.XML=(0,0)` read and `(1,n)` action forms | Numeric action mappings differ in community examples, so this web path should not be copied blindly. Standard IPMI chassis power commands are the safer implemented interface. | **third-party** for the web endpoint; **implemented with live evidence** for the standard IPMI power path. |
| X9 virtual media share | `/cgi/virtual_media_share_img.cgi`, `/cgi/uisopin.cgi`, `/cgi/uisopout.cgi`, `/cgi/vmstatus.cgi`; stored share readable through `VIRTUAL_MEDIA_SHARE_IMAGE.XML` | Host plus `\SHARE\[FOLDER\]FILE.iso`; restricted path characters; SMB1/NTLMv1 on the X9; status `255` means no disk and device numbering varies by firmware. | **implemented** in `aten_web.py`/`vmedia.py`; X9 mount-cycle evidence exists, with OS-visible media acceptance scoped carefully in the docs. |
| X10 virtual media | POST `/cgi/op.cgi` with `op=umount_iso`, `config_iso`, `mount_iso`, `vm_status` | `VMCOMCODE=001` is acceptance, not proof the host booted. Config takes host/path/user/pwd; passwords are redacted in product replies. | **implemented with live evidence.** The X10 media route and image-boot sequence were validated on hardware; implementation is Redfish-first with the web CGI fallback. |
| Supermicro OEM Redfish virtual media | `/redfish/v1/Managers/1/VM1/CfgCD` and mount/unmount actions | Present only on some Redfish 1.0 firmware. The X10 firmware in the dated hardware record lacked it. | **implemented and fake-tested; hardware-negative evidence on the X10.** |
| Users | Read inventory through IPMI `user list`; ATEN web user inventory can come from `CONFIG_INFO.XML`; writes use `/cgi/config_user.cgi` on documented X10-era firmware | Web form fields are `username`, numeric `original_username`, optional `password`, and `new_privilege` (`4` administrator, `3` operator). Empty username with an ID is reported as deletion. Later firmware may require a CSRF token. | **implemented** for IPMI reads; **third-party** for the write form. No product write exists. |
| Network/LAN | Standard IPMI `lan print`; Supermicro LAN mode raw `0x30 0x70 0x0c` | `lan print` exposes IPv4 source/address/mask/MAC/gateways, VLAN, cipher/authentication, ARP, lockout fields, and sometimes the SNMP community string. LAN mode values are dedicated `0`, shared/onboard `1`, failover `2`. | **implemented** for reads. Product has no network writes. |
| Fan mode | Supermicro OEM raw `0x30 0x45` | Read and write Standard, Full, Optimal, Heavy I/O, plus PUE on firmware/boards that expose it. Manual fan duty requires full mode or the BMC automatic controller overrides it. | **implemented with live evidence** for X10 full/optimal writes and restoration. |
| X10+ fan duty | Supermicro OEM raw `0x30 0x70 0x66` | Zone duty read/write in percent. | **implemented with live evidence** for X10 readback and 100% writes/restoration; lower-duty writes not live-tested. |
| X9 fan duty | Supermicro OEM raw `0x30 0x91 0x5A 0x03` with zone registers `0x10`/`0x11` | Duty is byte-scaled; no documented readback. Firmware may refuse with `rsp=0x82`/`c1`/`cc`; refusal means unsupported, not success. | **implemented and fake-tested; refusal observed on the X9 test board.** |
| SSL certificate | `/cgi/upload_ssl.cgi` multipart upload; `/cgi/ipmi.cgi` `SSL_STATUS.XML` and related validate/status requests | Certificate and key are uploaded together; SHA2/RSA-2048 support is manual-documented. Later firmware uses CSRF tokens. | **third-party/manual.** No product implementation. |
| Alert destinations | POST `/cgi/op.cgi` `op=config_alert` | Community form fields include destination `ip`, severity bitmap/number, one-based `index`, and modify/delete function flags. Exact severity encoding must be validated against the target firmware before implementation. | **third-party.** No product implementation. |
| Service ports | POST `/cgi/op.cgi` `op=config_port` | bmclib models HTTP/HTTPS/iKVM/virtual-media/SSH/WSMAN/SNMP port fields plus service-enable booleans and SSL redirect. | **third-party.** No product implementation. |
| Syslog/date-time/LDAP | POST `/cgi/op.cgi` operation-specific forms | bmclib has models for syslog, date/time, and LDAP, but this inventory did not validate every field or failure mode. | **third-party.** No product implementation. |
| Firmware/SDR/BIOS update | Firmware-specific upload CGIs and maintenance flows | Preservation options, update mode, reboot behavior, licensing, and rollback differ enough that endpoint copying is unsafe without hardware-specific validation. | **manual only here.** No product implementation. |

## ATEN user-privilege semantics worth preserving

The X9 manual allows at most ten user profiles and maps three web-visible roles across functions. In broad terms:

- read-only system/FRU/sensor information is available even to User;
- Operator can control power/KVM and view configuration but cannot perform firmware or SDR updates;
- Administrator owns user, network, SSL, alert, firmware, and SDR configuration;
- several configuration surfaces are view-only to Operator and absent for User.

The product's `read`/`control`/`full` target tiers are not a one-to-one copy of those roles. They are a hub-side least-privilege boundary: read tools never mutate; control covers power, console input, boot overrides, virtual media, identify, and fan writes; full is reserved for BMC reset, SEL erase, and raw IPMI. Any future user/network/certificate/firmware tools should default to `full` unless there is a compelling reason otherwise, and all mutations must remain audited.

## Boot-flag semantics implemented in this slice

`ipmitool chassis bootparam get 5` reports more than a device string:

- **Boot Flag Valid** vs **Invalid** is the bit that makes an override active. `Boot Device Selector: No override` with valid flags is not the same state as invalidated flags.
- **Options apply to only next boot** vs **all future boots** is the persistence bit.
- **BIOS EFI boot** vs **BIOS PC Compatible (legacy) boot** is the requested mode bit. It is a request to the host firmware, not proof of the host's actual boot mode.
- Selector strings such as `Force PXE`, `Force Boot from CD/DVD`, and `Force Boot into BIOS Setup` need canonical product names.
- The same report carries console-redirection, BIOS verbosity, and mux-control settings. They should be retained as data, not silently dropped, but also not interpreted beyond what the bits say.

The backend now returns canonical `device` values matching `set_boot_device` (`none`, `pxe`, `disk`, `safe`, `diag`, `cdrom`, `bios`, `floppy`) plus `device_label`, `valid`, `persistent`, `efi`, `boot_mode`, `flags`, and `settings`. Unknown IPMI selectors remain visible through `device_label` with `device` null rather than being guessed; unknown Redfish enum values are handled the same way. Redfish cannot distinguish a safe-mode hard-disk override from an ordinary hard-disk override, so its `Hdd` readback is honestly `disk`.

## LAN semantics implemented in this slice

The backend now structures non-secret `lan print` fields into stable sections: IPv4, gateways, VLAN, authentication methods, RMCP+ cipher data, ARP behavior, IP header, and password-lockout settings. The retained exact original keys remain under `fields` for firmware differences, and the small flat subset returned by the first version of `get_bmc_network` is kept at top level for compatibility. `SNMP Community String` is deliberately excluded because several BMCs treat it as a shared credential and MCP replies/logs must not carry it.

This is still only IPv4-oriented IPMI LAN inventory. It does not claim the X10 web page's full IPv6, hostname, DNS, RMCP-port, or link-state surface.

## First backend slice delivered with this inventory

1. **Canonical boot-device readback.** `services/kvm-mcp/ipmi.py` now parses boot parameter 5 into the canonical fields above, and `services/kvm-mcp/redfish.py` maps Redfish override targets back to the same setter names where the enum is unambiguous. `set_boot_device` behavior is unchanged, including the important raw write that invalidates flags for `none`.
2. **Dedicated user inventory.** New read-only MCP tool `get_bmc_users(server, channel=1)` returns count, channel, and parsed users. `get_bmc_network` still embeds users for backward compatibility.
3. **Structured LAN inventory.** `get_bmc_network` now receives the fuller sanitized parser output instead of the former small flat subset.
4. **Fan surface left intact.** No fan-control logic was rewritten because the requested behavior already existed. The slice adds end-to-end coverage that proves read-tier denial, successful X9 duty write shape on a permissive fake, and honest `unsupported` propagation with `rsp=0x82` when the BMC refuses.
5. **Stateful protocol fixture.** The fake X9 now reports boot flags that follow `chassis bootdev` options and raw invalidation, and its `lan print` fixture includes realistic continuation, VLAN, ARP, cipher, lockout, and SNMP-secret fields so the sanitizer is tested.
6. **No UI and no SOL expansion.** Those are explicitly later slices.

## External references consulted

- Supermicro, [X9 SMT IPMI User's Guide, revision 1.0](https://www.supermicro.com/manuals/other/X9_SMT_IPMI.pdf): X9 menu structure, user privilege matrix, fan/network/user/configuration surfaces, POST snooping and UID control.
- Supermicro, [BMC/IPMI User's Guide, revision 1.1b](https://www.supermicro.com/manuals/other/IPMI_Users_Guide.pdf): X10-era server-health, remote-control, configuration, maintenance, miscellaneous, network, fan, SSL, alert, and event-log surfaces.
- Supermicro FAQ 16758: X10 Heavy I/O and PUE fan modes; Supermicro FAQ 11695/24061: LAN-interface raw command values.
- bmclib v0.2.6 `providers/supermicro/supermicrox10`: third-party form models for `config_user.cgi`, `op=config_port`, syslog, date/time, and LDAP. Used only as unvalidated leads.
- `ipmitool` source and issue reports for `chassis bootparam get 5` and `lan print` field semantics.

## Recommended remaining slices, in dependency order

1. **Read-only configuration inventory.** Add safe models for date/time/NTP, SMTP, alerts, syslog, ports/services, remote session, mouse mode, IP access rules, SNMP non-secret settings, SSL certificate status, and web-session settings. Reads expose the exact firmware shapes needed before any writes and carry little operational risk.
2. **UI for existing backend parity.** Surface boot override, users, LAN inventory, UID, direct fan actions, and SOL deliberately. This should not be coupled to dangerous writes.
3. **User management writes.** Decide whether IPMI commands or ATEN CGI is authoritative per generation, implement CSRF handling where required, never log passwords, validate privilege semantics, and test add/modify/disable/delete rollback behavior on a non-production account.
4. **Network writes.** Model static/DHCP/VLAN/DNS/hostname/IPv6 and LAN-interface changes as separate explicit operations. These can cut the hub off from the BMC, so they need preflight rollback instructions and full-access gating.
5. **Certificate lifecycle.** First inspect expiry/status, then upload certificate+key with validation and a recovery path. Treat firmware-specific CSRF and web-server restart behavior as required parts, not edge cases.
6. **BMC alerting and PEF.** Separate hub notifications from BMC-native alert destinations and event actions so operators understand which system is notifying them.
7. **Maintenance operations.** iKVM reset, configuration backup/restore, and maintenance logging before factory default or firmware/SDR/BIOS update. Firmware and BIOS update should be their own issue with image provenance, licensing, power interruption behavior, and live-owner approval.
8. **Low-priority/miscellaneous parity.** POST snooping, troubleshooting bundles, SMC RAKP, license activation, storage monitoring, and power-consumption detail. These are useful but should not displace the safety-relevant inventory and write paths above.

Every one of those slices needs fake-first MCP tests, access-tier tests, audit tests, and a dated hardware record before the word **live** is used.
