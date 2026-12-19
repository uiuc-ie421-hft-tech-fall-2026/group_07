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
It refuses a mounted mass-storage image when switching to `netboot`. A bind
or web restart failure restores the previous function links and UDC binding.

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
port. Firmware boot remains unverified in every result. See the
[board matrix and test procedure](../../plans/06-usb-gadget-extensions/NCM-COMPATIBILITY-2026-12-18.md).
