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

## Backend flag to browser reader · 2026-12-19

`src/main.cpp` emits all nine keys below. “No reader” means the browser does not use
that `/api/capabilities` field to control a panel; the feature may have its own
status endpoint. A missing key is unknown, not permission to enable a control.

| Key | Backend predicate | First browser reader and visible effect when false or missing |
|---|---|---|
| `gpio` | Power pin configured in `src/main.cpp` | `power_controls.js` enables pin actions only for explicit true; `console_status.js` does not claim an active IP-KVM path from this flag alone. Setup remains reachable. |
| `bmc` | `KVM_BMC_VERIFIED=1` | `console_status.js`, `bmc_monitoring.js`, `overview.js`, `power_controls.js` and `fan_control.js` gate BMC reads and controls. The console may still show a single fleet BMC as monitoring only. A true flag waits for fresh health before showing reachability or routing power through BMC. |
| `netboot` | `netboot_enabled()` | No direct flag reader. `console_status.js` and `app.js` use `/api/netboot`; the boot UI remains available for setup and status. |
| `iscsi` | Enable setting, nonempty initiator allowlist, executable `tgtadm` and helper | No direct flag reader. `console_status.js` uses `/api/netdisk/status`; rescue setup remains reachable. |
| `nfs` | Constant false | No direct flag reader. Netdisk status reports its own backend availability. |
| `usb_ncm` | Linked NCM function and bound UDC | No direct flag reader. This says nothing about target enumeration; the USB profile/setup path remains reachable. |
| `thermal_camera` | Last `ENABLED` entry in camera config is `1` | No direct flag reader. `thermal_camera.js` uses `/api/thermal-camera/status` and reading responses; the tab remains available to explain setup or service errors. |
| `agent` | Agent config provider is nonempty and not `off` | No direct flag reader. `hub.js` reads `/hub/api/agent` for provider, role and settings; the Hub setup form stays reachable while off. |
| `wireguard` | Uplink config enables failover and names a target | No direct flag reader. Hub network status uses its own response; configuration alone does not assert a handshake. |

The direct omissions are `netboot`, `iscsi`, `nfs`, `usb_ncm`, `thermal_camera`,
`agent` and `wireguard`. They are candidates for UI04 only where a panel needs
the configured bit in addition to its runtime status. UI03 fixtures cover a
missing key, explicit false, true with absent video/input or unreachable BMC,
and true with fresh observed health. A configured GPIO pin is not evidence of
electrical connection or successful target actuation.

## Refresh semantics · 2026-12-19 (UI04)

`console_status.js` now re-reads `/api/capabilities` on every slow poll cycle, on
`console:refresh` (which settings saves and profile switches already dispatch), on
`pageshow` when the browser restores the page from its cache, and when a hidden tab
becomes visible again. Replies are generation-tracked: a slow older answer resolving
after a newer one is dropped, so a flag that flipped off cannot be re-enabled by a
stale reply. When `bmc` is not exactly true — off, missing, or the read failed — the
console clears any BMC health and sensor evidence it gathered under the earlier
configuration rather than acting on last-known-true; affected panels show their
unknown state with the setup route still reachable. Before UI04 the first successful
read was kept for the lifetime of the page, so a same-session settings change never
reached any capability-driven control.

