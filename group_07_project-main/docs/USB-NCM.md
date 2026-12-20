# USB NCM profile experiment

`scripts/usb_gadget_apply.py` supports three explicit ConfigFS profiles:

| Profile | Functions |
|---|---|
| `kvm` | keyboard, mouse, mass storage |
| `netboot` | keyboard, mouse, NCM |
| `full` | keyboard, mouse, mass storage, NCM |

The default command only prints the plan. For example, run
`python3 /opt/pikvm/scripts/usb_gadget_apply.py netboot` on the Pi to check
the current UDC and function links without changing them. `--apply` is a live
operator experiment: it unbinds the USB gadget, changes function links,
rebinds the same UDC, and restarts `kvm-web` so its HID descriptors reopen.
It refuses a mounted mass-storage image before any real profile switch
because the transition unbinds the whole gadget. A bind
or web restart failure restores the previous function links and UDC binding.
If rollback itself cannot complete, `ProfileApplyError.recovery_needed` is
true and the message says manual USB gadget recovery is needed rather than
claiming a clean restoration.

## Disabled ACM console assessment

USB07 adds a separate **preview-only** `acm-console` descriptor assessment.
It is not in the three applicable profiles, does not create or link
`acm.usb0`, never writes the UDC, and cannot be used with `--apply`. A
controller fixture is enough for the endpoint calculation even when no
configured PiKVM gadget exists; the current profile and rollback target are
then explicitly unknown. Its
console design attaches no login shell: neither a hub shell nor a target
shell exists by default. USB host access to the ACM device is not
authorization. Any future byte-stream bridge must be owned by an audited hub
operator session with target-control authorization; until that product path
exists the authorized owner is `none`. ACM enumeration or bytes are serial
gadget evidence only and must stay separate from BMC SOL evidence.

The conservative endpoint model allocates endpoints independently by type
and direction. Real controllers can pack endpoints differently, so the model
is a screening budget rather than a live feasibility proof. Missing
controller endpoint data or missing ACM kernel/function evidence is reported
as `unknown`, not as support.

| Function | Interfaces | Interrupt IN | Interrupt OUT | Bulk IN | Bulk OUT |
|---|---|---:|---:|---:|---:|
| `hid.usb0` | keyboard HID | 1 | 1 | 0 | 0 |
| `hid.usb1` | mouse HID | 1 | 1 | 0 | 0 |
| `mass_storage.usb0` | virtual storage | 0 | 0 | 1 | 1 |
| `ncm.usb0` | CDC NCM control + data | 1 | 0 | 1 | 1 |
| `acm.usb0` (preview only) | CDC ACM control + data, no login service | 1 | 0 | 1 | 1 |

| Profile | Composition | Interrupt IN | Interrupt OUT | Bulk IN | Bulk OUT |
|---|---|---:|---:|---:|---:|
| `kvm` | keyboard, mouse, storage | 2 | 2 | 1 | 1 |
| `netboot` | keyboard, mouse, NCM | 3 | 2 | 1 | 1 |
| `full` | keyboard, mouse, storage, NCM | 3 | 2 | 2 | 2 |
| `acm-console` (disabled preview) | `full` plus ACM | 4 | 2 | 3 | 3 |

Run the read-only assessment with an offline controller fixture:

```sh
python3 scripts/usb_gadget_apply.py acm-console --controller-json controller.json
```

The fixture shape is:

```json
{
  "endpoints": {"interrupt_in": 4, "interrupt_out": 2, "bulk_in": 3, "bulk_out": 3},
  "functions": {"acm.usb0": true}
}
```

With exactly those values and available ACM function evidence the endpoint
pressure is `4/4` interrupt-IN, `2/2` interrupt-OUT, `3/3` bulk-IN and `3/3`
bulk-OUT. One fewer interrupt-IN endpoint makes the preview
`infeasible_insufficient_endpoints`.
An explicit unsupported ACM function is `unsupported_function`. Missing
controller or function data is `unknown_hardware_capability`. **Feasibility
decision: do not enable ACM now.** The descriptor composition is feasible
only as an offline preview under the conservative budget; real hardware
capability, kernel function support, target enumeration, authorization UX,
and rollback on the production controller remain unverified. The assessment
itself is read-only, so the original profile never needs rollback; its JSON
still carries the source functions and UDC as `rollback_plan` so any future
explicit experiment starts from a recorded restoration target. Serial login
services are reported as unchanged and are not inspected or altered.

## Transition matrix and safe-to-switch constraints

Every ordered `kvm`/`netboot`/`full` pair is covered by the offline ConfigFS
fixture. A same-profile transition is a no-op: it does not write the UDC,
unlink functions, restart `kvm-web`, or reopen HID descriptors. A real
transition reports `previous_profile`, `transition`, `changed`, and whether
HID reopening happened through `web_restart` or remains `caller_required`.
Failure injection after creation, unbind, unlink, link, bind, and HID reopen
must restore the source links and UDC or surface `recovery_needed`.

| Constraint | Required behavior |
|---|---|
| Mass-storage image attached | Refuse every real profile switch before unbinding; the operator must eject it deliberately. |
| No-op profile | No disconnect, no restart, no descriptor reopen. |
| NCM removal (`netboot`/`full` to `kvm`) | Show the warning that the target network device will disappear and netboot/rescue/operator use must be ruled out. |
| Bind or HID reopen failure | Restore original function links and UDC, then reopen HID again. |
| Rollback failure | Return an explicit recovery-needed error; never claim clean rollback. |
| Unmanaged active function links | Report the composition as `custom`, list the unmanaged functions, and refuse profile mutation before any UDC write. Do not treat the managed subset as an exact managed profile or a no-op. |
| Network/DHCP configuration | Always unchanged here; target enumeration remains unverified. |

For a persistent profile, place exactly one line, `PROFILE=netboot` or
`PROFILE=full`, in a regular root-owned `/etc/kvm/usb-profile.conf` with mode
0600, then restart `kvm-usb` followed by `kvm-web` during a maintenance
window. `kvm-usb` creates the default gadget first and applies the configured
profile; without that file it remains `kvm`.

Reinitialization through `kvm-usb`/`scripts/usb_gadget.sh` is the explicit
recovery path for a custom product-gadget composition. Teardown unbinds the
gadget, removes every active function link and every function object in the
product-owned `pikvm` gadget (including an unmanaged `acm.usb0`), removes extra
mass-storage LUNs before their function, and only then recreates the selected
baseline. An already-unbound gadget is valid partial teardown state and does not
receive a redundant unbind. Missing optional objects are tolerated as partial
teardown state, but malformed state, unexpected objects, or any failed
unbind/removal exits nonzero
instead of letting `mkdir -p` reuse stale functions. The offline fixture covers
dual-to-dual and dual-to-single reinitialization; this is still not hardware
evidence.

For USB netboot, copy `config/netboot-usb.conf.example` to
`/etc/pikvm/netboot.conf` after selecting the `netboot` or `full` gadget
profile. The existing `kvm-netboot` service now waits for `kvm-usb`; its
`netboot_setup.sh` assigns `192.168.68.1/24` to `usb0` and starts an isolated
dnsmasq DHCP/TFTP instance there. `kvm-boot-http` serves the matching boot
assets at `192.168.68.1:8001`. Use this as an alternative to a dedicated
wired netboot port, not alongside a second DHCP service on the same wire.
The configured interface is refused if it carries the default route.
NCM enumeration and target firmware PXE support still need live testing.

This helper does not configure NFS. Do not assign the same subnet to `usb0`
and another boot interface. `GET /api/usb/profile` reports the current function links
and whether actions are enabled. Like the helper, it reports an active unmanaged
function as `custom` and lists it in `unmanaged_functions` rather than flattening
the composition into a managed profile. `POST /api/usb/profile` accepts a `profile`
of `kvm`, `netboot`, or `full` from an authenticated admin only when
`KVM_USB_PROFILE_ACTIONS=1` is set for `kvm-web`. The route serializes hardware
actions, reopens HID input, and audits the result. It does not persist the
choice; use the root-owned config file for that. The flag defaults to 0.

`--apply` is an operator CLI experiment. Record target firmware and OS
enumeration before treating NCM as a usable boot path. The read-only
`scripts/probe_usb_ncm.py` reports kernel
and gadget capability without requiring `--apply`.

## Dual-LUN storage prototype

`scripts/usb_gadget.sh` keeps its default `single` storage layout. Setting
`USB_GADGET_STORAGE_PROFILE=dual` before running it is an opt-in prototype
layout: it creates `mass_storage.usb0/lun.1`, marks both LUNs read-only and
removable, and leaves both backing files empty. It does not change any HID or
NCM function and does not enable the layout in the web UI or persistent boot
profile configuration.

`scripts/usb_gadget_apply.py` now understands every mass-storage LUN when a
profile transition is planned, so media exported through either LUN blocks a
hot profile switch before the UDC write. A backing path staged while the
mass-storage function is not linked is not exported and does not block
leaving `netboot`. Be blunt about the other side of that rule: the staged medium
remains in the mass-storage descriptor and **becomes exported as soon as a
storage-bearing `kvm` or `full` profile is selected**. Treat such media as
pre-exported operator state, not as an inert file. Its media prototype keeps the legacy
single-LUN scalar request for a one-LUN gadget. Once a second LUN exists,
requests must name explicit numeric LUNs. Backing identities are resolved
before any fixture write; two names for the same file, an absent medium, a
non-read-only dual-LUN descriptor, or a still-bound gadget are refused with
no partial writes. `apply_lun_media_fixture` is deliberately fixture-only:
production callers must own the UDC unbind/rebind and this helper performs no
live USB-controller action.

A second LUN is a SCSI-level descriptor difference inside the same USB mass
storage interface. It does not add interrupt or bulk endpoints and does not
increase the endpoint budget; the device still uses the mass-storage bulk-IN
and bulk-OUT pair. That calculation is not hardware proof. Real controller
endpoint evidence, kernel multi-LUN behavior, target firmware boot-menu
behavior, and OS enumeration must be captured before enabling this layout.

Remaining UI work is deliberately open: `src/main.cpp` still writes only
`lun.0`; there is no per-LUN API or media-page selection, no independent
eject controls, no label/identity display, no persistent configuration, and
no production serialization of media writes with the gadget rebind. Those
pieces need one design before any admin UI exposes the prototype.

T2 acceptance remains manual. Under the approved R07 procedure, use two
disposable read-only fixture files on an approved target, record controller
endpoint evidence and exact board/firmware/port identity, confirm both LUN
identities through the target USB/SCSI view, eject A while B remains
unchanged, and test normal restoration plus an abrupt client disconnect.
No part of that acceptance has run; this card is offline fixture evidence
only.

## Check Linux enumeration on the target

Copy the standalone `scripts/probe_usb_ncm.py` to the Linux server attached
to the gadget. Run `python3 probe_usb_ncm.py --target`. It only reads sysfs.
It looks for the KVM gadget's USB IDs and product strings, then checks the
NCM control interface for the `cdc_ncm` driver and a network device.

| Result | Meaning |
|---|---|
| `unknown` | USB sysfs is unavailable. |
| `not_observed` | No matching readable interface. Check cabling, descriptors and permissions. |
| `descriptor_seen` | The gadget advertises NCM. A bound network device was not confirmed. |
| `linux_netdev` | Linux exposes a matching network interface. Check link and DHCP separately. |

USB strings can be duplicated. Match the reported USB path to the physical
port. Firmware boot remains unverified in every result. The probe also emits
`unknown` for board, firmware, physical port, DHCP, loader, Alpine and wired
fallback because those are separate observations, not sysfs facts. Multiple
matching NCM control interfaces are listed separately; an unrelated interface
named `usb0` is not evidence for this gadget. See the
[board matrix and test procedure](../../plans/06-usb-gadget-extensions/NCM-COMPATIBILITY-2026-12-18.md).

## Redacted evidence intake

Generate the offline intake skeleton with:

```sh
python3 scripts/probe_usb_ncm.py --intake-template > ncm-intake.json
```

Keep the completed file in private evidence storage. Fill exact board model
and revision, firmware version and boot mode, physical target port and cable
label, gadget profile and composition, USB tree match, Linux driver and lease
source, firmware entry, firmware DHCP, loader, Alpine network continuity,
restoration, and whether wired fallback was excluded. Every stage starts as
`unknown`; use `not_observed` only when the approved check actually looked and
did not find that stage. Do not paste hostnames, IP or MAC addresses, serial
numbers, credentials, raw `lsusb` dumps, console images or photographs into
the JSON. Use short private evidence references instead.

Check the transcription with:

```sh
python3 scripts/probe_usb_ncm.py --validate-intake ncm-intake.json
```

Validation is offline and read-only. Its `stages` preserve the transcribed
claims, while `matrix_statuses` stays `unknown` unless the capture is complete,
the exact board/firmware/port identity is present and verified, and the gadget
composition is known to include NCM. `linux_only`, `firmware_negative`,
`firmware_entry_without_lease`, `wrong_physical_device`, `missing_capture` and
`inconclusive_wired_fallback` are deliberately different outcomes. Even
`alpine_usb_network_observed` is one bounded observation, not a general board
compatibility claim.

Collect physical observations only through the authorized W07/R08 procedures.
This helper does not request, approve or perform any device work.
