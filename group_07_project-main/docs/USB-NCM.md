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
| Network/DHCP configuration | Always unchanged here; target enumeration remains unverified. |

For a persistent profile, place exactly one line, `PROFILE=netboot` or
`PROFILE=full`, in a regular root-owned `/etc/kvm/usb-profile.conf` with mode
0600, then restart `kvm-usb` followed by `kvm-web` during a maintenance
window. `kvm-usb` creates the default gadget first and applies the configured
profile; without that file it remains `kvm`.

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
and whether actions are enabled. `POST /api/usb/profile` accepts a `profile`
of `kvm`, `netboot`, or `full` from an authenticated admin only when
`KVM_USB_PROFILE_ACTIONS=1` is set for `kvm-web`. The route serializes hardware
actions, reopens HID input, and audits the result. It does not persist the
choice; use the root-owned config file for that. The flag defaults to 0.

`--apply` is an operator CLI experiment. Record target firmware and OS
enumeration before treating NCM as a usable boot path. The read-only
`scripts/probe_usb_ncm.py` reports kernel
and gadget capability without requiring `--apply`.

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
