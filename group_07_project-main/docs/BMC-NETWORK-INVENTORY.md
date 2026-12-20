# BMC network inventory reads (PAR03)

`services/kvm-mcp/network_inventory.py` combines the network facts that the
existing Supermicro/IPMI drivers can read without changing configuration:

1. standard `ipmitool lan print` IPv4 inventory through `parse_lan_config`;
2. standard `ipmitool lan6 print` IPv6 inventory through `parse_lan6_config`
   when the BMC and installed ipmitool support it;
3. the read-only ATEN `CONFIG_INFO.XML` and `CONFIG_IPV6.XML` forms used by
   Supermicro X9/X10 web firmware when the target's web interface is enabled;
4. the existing Supermicro raw LAN-interface mode read, which the
   `get_bmc_network` tool merges into `lan.lan_mode` while preserving its
   existing top-level `interface_mode` compatibility field.

The normalized result keeps the original IPv4 fields and compatibility keys,
and adds independent nullable sections for hostname, DNS, IPv6, LAN mode,
link state and the RMCP management port. Missing or truncated data stays null;
it is never replaced with a guessed value. RMCP ports outside 1–65535 are
treated as invalid and become null. VLAN numeric zero remains real numeric
data rather than being confused with an absent or disabled VLAN.

## Per-generation availability

| Generation/source | Available offline model | Boundary |
|---|---|---|
| Generic IPMI BMC | IPv4 source/address/mask/MAC, gateways, VLAN, authentication/cipher, ARP and lockout fields from `lan print`; IPv6 sections when `lan6 print` answers. | Hostname, DNS, LAN mode, link state and management-port details remain unknown unless the BMC emits safe fields in the standard report. |
| Supermicro X9/ATEN | The generic IPv4 read plus hostname, IPv4 DNS, VLAN, LAN-interface selection, RMCP port and dedicated/shared link state from the read-only web form when web access is enabled. | IPv6 availability is unknown from the offline fixture; no live X9 claim is made. |
| Supermicro X10+/ATEN | The same ATEN inventory, plus the IPv6 address list, autoconfiguration/DHCPv6 mode and IPv6 DNS server from `CONFIG_IPV6.XML`; standard `lan6 print` can independently report static/dynamic IPv6 addresses when supported. | Redfish-only network inventory is not modeled in this slice. |
| Redfish-only driver | Unchanged: `lan_config` is not offered. | A future adapter must model standard Redfish EthernetInterface resources separately. |

The web-form parser selects only attributes used for public network inventory.
It does not copy unknown XML attributes, SNMP community strings, credentials
or credential-shaped fixture sentinels. The read performs no network writes.

## Migration notes

Existing `get_bmc_network` consumers keep the original flat IPv4 keys and the
existing nested IPv4/gateway/VLAN/authentication/cipher/lockout fields. New
consumers should use the nullable nested fields instead of inferring absence
from an empty string:

- `hostname`;
- `dns.ipv4_server`, `dns.ipv6_server` and `dns.domain_name`;
- `ipv6` support/address/router details;
- `lan_mode.mode` and `lan_mode.code`;
- `link.active_interface`, `link.dedicated` and `link.shared`;
- `management_ports.rmcp`;
- `sources` and bounded `source_errors`.

An absent gateway remains `null`; `0.0.0.0` is a reported value, not a missing
value. LAN mode values that do not map to dedicated/shared/failover are reported
as `unknown (<code>)` with the numeric code retained. Link state is independent
of mode where the BMC reports it, so an unknown mode does not erase direct link
evidence.
