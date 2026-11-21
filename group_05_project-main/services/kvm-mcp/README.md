# BMC MCP server

`server.py` is a [Model Context Protocol](https://modelcontextprotocol.io) server that gives an
agent control of every BMC on the hub's management switch: health checks, sensors, event logs,
power, boot device, fans, the serial console and (on Supermicro X9) a screenshot of the host's
VGA output. It runs on the hub, speaks MCP over stdio, and needs only Python 3.10 and `ipmitool`
(`install.sh` installs it).

It sits next to the kvm-bmc sidecar rather than replacing it: the sidecar feeds the web console
from one Redfish BMC, while this server is the agent's control path to any number of BMCs, with
IPMI as its common language so it also reaches BMCs that have no Redfish, such as the X9.

## BMC detection

The first time a server is used (or on `detect_bmc` with `refresh: true`) the hub works out what
it is talking to, cheapest and least intrusive probe first:

| Step | Needs credentials | Tells us |
| --- | --- | --- |
| RMCP presence ping, UDP 623 | no | an IPMI BMC is at that address |
| Get Channel Authentication Capabilities | no | IPMI 1.5/2.0 support; anonymous or null-user logins |
| Web landing page | no | firmware family: ATEN/Supermicro, iDRAC, iLO, XClarity, MegaRAC, OpenBMC |
| Redfish service root | no | Redfish present (X10+ Supermicro firmware, most current BMCs) or absent (X9) |
| IPMI `mc info` + FRU | yes | IANA manufacturer ID, firmware revision, board model (e.g. `X9DRi-LN4+`) |

The board model settles the generation (`X9…` is generation 9). Without credentials, ATEN web
firmware with no Redfish is taken to be an X9 at medium confidence. The result names a driver:

| Driver | For | Adds to generic IPMI |
| --- | --- | --- |
| `supermicro-x9` | X9 boards (Nuvoton WPCM450, ATEN firmware) | cipher suite 3; fan mode; fan duty via `0x30 0x91 0x5A 0x03`; console screenshot via the ATEN web CGI; dedicated/shared LAN mode |
| `supermicro` | X10, X11, H11, H12 | fan mode; fan duty via `0x30 0x70 0x66`; LAN mode |
| `ipmi` | anything else that speaks IPMI | power, boot device, sensors, SEL, FRU, identify, SOL, BMC reset, users, LAN settings, raw |

`discover_bmcs` RMCP-pings a whole subnet (up to /22) to find BMCs on the switch before they are
configured. Without a network it uses the hub's management network from `docs/HUB-NETWORK.md`.

## Tools

| Tool | Access | What it does |
| --- | --- | --- |
| `list_servers` | read | configured servers and what was detected |
| `discover_bmcs` | read | find BMCs on a subnet (default: the hub's management network), with DHCP leases |
| `hub_network` | read | the hub's mode (one or two ports), interfaces, addresses, BMC leases, warnings |
| `detect_bmc` | read | BMC type, evidence, active driver and capabilities |
| `server_overview` | read | power, chassis faults, problem sensors, hottest sensor, recent events, fan mode, and an `attention` list |
| `get_sensors` | read | readings with status and, by default, thresholds |
| `get_event_log` | read | newest SEL entries and fill level |
| `get_inventory` | read | BMC firmware, FRU (board, serials) |
| `get_bmc_network` | read | BMC LAN settings, IPMI users, dedicated/shared mode |
| `get_boot_device` | read | pending boot override |
| `get_fan_status` | read | fan mode, zone duties, fan speeds |
| `console_screenshot` | read | the host's VGA screen as an image (X9) |
| `serial_console` | read without input, control with input | open SOL briefly, send keys, return the rendered 80x25 screen |
| `power` | control | on, soft (ACPI), off, cycle, reset, diag (NMI) |
| `set_boot_device` | control | pxe, disk, cdrom, bios, ... once or persistent, legacy or UEFI |
| `identify_led` | control | blink, force on, or off |
| `set_fan_mode` | control | standard, full, optimal, heavy_io (pue on X10+) |
| `set_fan_duty` | control | zone 0 (FAN1..) or 1 (FANA..) duty in percent, in full mode, above `min_fan_duty` |
| `reset_bmc` | full | cold/warm BMC restart (host keeps running) |
| `clear_event_log` | full | erase the SEL |
| `ipmi_raw` | full | any raw IPMI request |
| `recent_actions` | read | tail of the hub's audit log |

Each target's `access` (read, control, full) caps what the agent can do there. Tools are also
annotated (`readOnlyHint`, `destructiveHint`) so MCP clients can ask before destructive calls.
Everything above read access is appended to the audit log as JSON lines.

## Setup

```sh
sudo install -D -m 0600 config/bmc-targets.ini.example /etc/kvm/bmc-targets.ini
sudoedit /etc/kvm/bmc-targets.ini        # host, user, password, access per server
python3 /opt/pikvm/services/kvm-mcp/server.py --list-tools
```

If `/etc/kvm/bmc-targets.ini` is absent the server falls back to the sidecar's
`/etc/kvm/bmc.conf` as one target named `default`. `KVM_BMC_TARGETS` or `--config` point
elsewhere.

Agents on other machines normally connect over HTTPS to the hub's `/mcp` with a token from the
console's Hub page (`services/kvm-hub`, `docs/HUB-NETWORK.md`), which also gives each PC a one-paste
setup. Over SSH instead (the hub user needs to read the targets file and write the audit log; root, or
a `kvm` group owning both):

```sh
claude mcp add bmc -- ssh -T admin@hub sudo python3 /opt/pikvm/services/kvm-mcp/server.py
```

## Trying it on an X9

Without an MCP client, `--detect` and `--call` run one tool and print its JSON:

```sh
cd /opt/pikvm/services/kvm-mcp
sudo python3 server.py --detect x9-lab
sudo python3 server.py --call server_overview '{"server": "x9-lab"}'
sudo python3 server.py --call get_sensors '{"server": "x9-lab", "thresholds": false}'
sudo python3 server.py --call get_fan_status '{"server": "x9-lab"}'
sudo python3 server.py --call console_screenshot '{"server": "x9-lab"}'   # writes x9-lab-screenshot.png
sudo python3 server.py --call serial_console '{"server": "x9-lab", "seconds": 5}'
```

Things to confirm on the real board, in this order (each is a guess until seen working):

1. `--detect` reports `family: supermicro-x9`, confidence high, the right board and firmware, and
   `identity.cipher_suite: 3`. If identity fails with `auth`, check the user and password; with
   `unreachable`, check that IPMI over LAN is enabled in the BMC's web UI (Configuration > Port).
2. `server_overview` and `get_sensors` match the BMC web UI's Server Health page.
3. `set_fan_mode` to `full`, then `set_fan_duty` zone 0 at 50: fans should slow audibly. The X9
   duty command differs between X9 boards; if the BMC accepts it but nothing changes, try
   the X10 form, `ipmi_raw` with `{"netfn": 48, "command": 112, "data": [102, 1, 0, 50]}`
   (0x30 0x70 0x66 0x01 zone duty; needs access=full), and note which one worked. Set the mode back to `standard` (or `optimal`) afterwards. Quiet aftermarket fans
   can fall under the BMC's lower thresholds and make it ramp everything to full; see the fan
   control branch for the threshold fix.
4. `console_screenshot` returns the current screen. If it says no preview was produced, check
   the BMC web UI's Remote Control page shows a preview; the CGI path differs between firmware
   releases, so note the firmware version.
5. `serial_console` shows POST/BIOS output only when BIOS > Advanced > Serial Port Console
   Redirection is enabled on COM2/SOL. Send `["ami-del"]` or `["delete"]` during POST to enter
   setup.
6. `power` with `soft`, then `on`, while watching the host.

## Tests

`make test-bmc-mcp` runs everything against a fake X9: a UDP responder for the unauthenticated
probes, a fake `ipmitool` that answers like an X9DRi-LN4+ and refuses cipher suite 17, and an
HTTP server imitating the ATEN CGI. No hardware or network access is needed.
