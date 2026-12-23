# BMC Dynamic DNS inventory reads (PAR19)

`services/kvm-mcp/ddns_inventory.py` is a small offline read model for the
Dynamic DNS configuration surface shown by Supermicro's X10-era ATEN firmware.
It is fixture-tested only: there is no write path, no key upload, no MCP gateway
registration, no UI and no live-hardware claim in this slice.

## Read surfaces modeled

| Surface | Read-only evidence modeled | Boundary |
|---|---|---|
| ATEN web firmware | The BMC's own Dynamic DNS page reads `DDNS_INFO.XML=(0,0)` from `/cgi/ipmi.cgi`. The reply carries a `DDNS` element with lowercase `enable`, `dns_server`, `hostname` and `enable_auth` attributes. | The parser copies only those four attributes. TSIG `.key`/`.private` file contents, file names and unknown vendor attributes are never copied. The adapter itself does not perform the web request. |
| Supermicro OEM command | `ipmi oem x10cfg ddns list` prints `Dynamic Update State`, `Dynamic DNS Server IP`, `BMC Host Name` and `TSIG Authentication`. | This is a Supermicro OEM command surface, not a generic IPMI LAN parameter. Truncated output leaves absent lines null; unrelated output is rejected. |
| Generic IPMI `lan print` | No Dynamic DNS state is published there. | The adapter does not infer DDNS state from hostname, DNS server or DHCP inventory. |
| Redfish/network-protocol inventory | PAR08 may expose dynamic-DNS enablement when a vendor publishes it. | That enablement is not a complete DDNS inventory and is not treated as a substitute for server/hostname/TSIG detail. |

The ATEN configuration page checks date/time/NTP state before displaying its
form because TSIG is time-sensitive. That navigation dependency is not itself
proof that dynamic updates are configured, so this adapter does not infer NTP
or update health from it.

## Normalized shape

Independent reports can be merged with `normalize()`. Every fact carries its
own provenance list:

```json
{
  "update": {
    "enabled": true,
    "state": "reported",
    "sources": ["aten-web-ddns-info", "smcipmitool-x10cfg-ddns-list"]
  },
  "dns_server": {"address": "192.0.2.53", "state": "reported", "sources": ["aten-web-ddns-info"]},
  "hostname": {"value": "bmc-example", "state": "reported", "sources": ["aten-web-ddns-info"]},
  "tsig": {
    "authentication_enabled": false,
    "state": "reported",
    "sources": ["aten-web-ddns-info"],
    "key_material_exposure": "not published"
  },
  "sources": ["aten-web-ddns-info", "smcipmitool-x10cfg-ddns-list"],
  "conflict_count": 0,
  "conflicts": []
}
```

Semantics are deliberately conservative:

- `enable`/`Dynamic Update State` is the only required field at the PAR02 read
  boundary. Disabled configurations commonly leave the server and hostname
  empty, so those fields are optional inventory rather than required data.
- Empty strings and the ATEN literal `null` mean unpublished/absent and become
  JSON `null`. They are not rewritten into defaults.
- `0.0.0.0` is preserved as a reported value because the firmware uses it in
  the form when enabling the feature; it is not treated as missing.
- The literal `#host.#domain` template, if published, is preserved verbatim.
  The adapter does not expand it or guess the effective hostname.
- Equal values from several sources reinforce one another. Different non-null
  values produce `state: "conflict"`, a null top-level value and a bounded
  `conflicts` entry containing the safe observations. Source order never
  arbitrates the disagreement.
- `key_material_exposure: "not published"` is a boundary statement, not a claim
  about whether key files are installed. Neither read surface exposes enough
  information to make that claim.

`read_ddns_inventory()` wraps an already-normalized driver read in the PAR02
result envelope (`supported`, `unsupported`, `partial`, `denied` or
`unavailable`) and recursive allowlist. Policy denial and capability absence
are classified before the driver callback runs. Driver exception text is never
copied into the result.

## Fixture boundary

The synthetic fixtures use documentation-only addresses and sentinel strings:

- `tests/fixtures/aten_ddns_info.xml` — ATEN form response with ignored
  key-material-shaped attributes;
- `tests/fixtures/smc_x10cfg_ddns_list.txt` — Supermicro OEM command output;
- `tests/fixtures/read_adapter/x10-ddns-inventory.json` — normalized read and
  exact allowlisted PAR02 output, including unexpected secret-shaped fields
  that must not survive the boundary.

Offline tests prove parsing, conflict handling, null handling, policy/capability
classification and redaction only. They are **Built** evidence at most: no BMC
was contacted and no live status is claimed.
