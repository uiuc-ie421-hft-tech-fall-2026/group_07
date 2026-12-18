# Console capability flags

`GET /api/capabilities` describes features **configured on this hub now**. A true flag is
not proof that a connected target enumerated the feature or that an end-to-end operation
worked. The response is recomputed on each request, so settings and USB profile changes
are reflected without restarting kvm-web.

- `usb_ncm`: the PiKVM gadget has an NCM function linked into its active configuration
  and is bound to a USB device controller. Target-side enumeration is not implied.
- `agent`: `/etc/kvm/agent.conf` selects a provider other than `off`. The selected
  provider may still fail a model call or lack a usable key.
- `wireguard`: `/etc/kvm/uplink.conf` enables uplink failover and names an endpoint.
  This does not assert a current WireGuard handshake or modem availability.

The other flags retain their existing definitions; in particular `bmc` requires the
separate hardware-verification setting.
