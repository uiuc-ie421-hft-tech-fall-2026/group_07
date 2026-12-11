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

This helper does not configure `usb0`, DHCP, NFS, or the boot network. Do not
assign `192.168.66.1/24` to `usb0` while the same subnet is active on another
boot interface. An authenticated profile API is not implemented; `--apply`
is an operator CLI experiment. Record target firmware and OS enumeration before treating NCM
as a usable boot path. The read-only `scripts/probe_usb_ncm.py` reports kernel
and gadget capability without requiring `--apply`.
