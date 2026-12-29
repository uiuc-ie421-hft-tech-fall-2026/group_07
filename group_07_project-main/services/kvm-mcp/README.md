# BMC MCP server

`server.py` is a [Model Context Protocol](https://modelcontextprotocol.io) server that gives an
agent control of every BMC on the hub's management switch: health checks, sensors, event logs,
power, boot device, fans, the serial console, virtual media (an ISO as the host's USB CD-ROM) and
(on Supermicro X9 and X10) a screenshot of the host's VGA output. It runs on the hub, speaks MCP over stdio, and needs only Python 3.10 and `ipmitool`
(`install.sh` installs it).

It sits next to the kvm-bmc sidecar rather than replacing it: the sidecar feeds the web console
from one Redfish BMC, while this server is the agent's control path to any number of BMCs, with
IPMI as its common language so it also reaches BMCs that have no Redfish, such as the X9, and
Redfish beside it for BMCs whose IPMI is off or that report more over Redfish.

## BMC detection

The first time a server is used (or on `detect_bmc` with `refresh: true`) the hub works out what
it is talking to, cheapest and least intrusive probe first:

| Step | Needs credentials | Tells us |
| --- | --- | --- |
| RMCP presence ping, UDP 623 | no | an IPMI BMC is at that address |
| Get Channel Authentication Capabilities | no | IPMI 1.5/2.0 support; anonymous or null-user logins |
| Web landing page | no | firmware family: ATEN/Supermicro, iDRAC, iLO, XClarity, MegaRAC, OpenBMC |
| Redfish service root | no | Redfish present (X10+ Supermicro firmware, most current BMCs) or absent (X9). Waits up to 8 s and tries twice (the X10DRU-XLL's root takes 1.4-3.2 s); one 4 s try when nothing else answered |
| IPMI `mc info` + FRU | yes | IANA manufacturer ID, firmware revision, board model (e.g. `X9DRi-LN4+`) |
| Redfish `Systems/1/` | yes | only for a Supermicro BMC whose FRU names no board generation and whose root did not answer: `Model` and `SKU`; any answer means X10 or later |

The board model settles the generation (`X9…` is generation 9), from the FRU or else the Redfish
system's `Model` or `SKU`. Without a board, a Supermicro BMC that answers Redfish at all (the root,
even without a `Vendor`, or the authenticated `Systems/1/`) is X10 or later at medium confidence,
and ATEN firmware with no Redfish is taken to be an X9 at medium confidence. The result names a driver:

| Driver | For | Adds to generic IPMI |
| --- | --- | --- |
| `supermicro-x9` | X9 boards (Nuvoton WPCM450, ATEN firmware) | cipher suite 3; fan mode; fan duty via `0x30 0x91 0x5A 0x03`; console screenshot and virtual media (CD-ROM image from an SMB1 share) via the ATEN web CGI; dedicated/shared LAN mode |
| `supermicro` | X10, X11, H11, H12 | fan mode; fan duty via `0x30 0x70 0x66`; LAN mode; virtual media over Redfish `VirtualMedia`, or the X10's OEM `VM1/CfgCD` (untested on hardware), else the ATEN web CGI `/cgi/op.cgi` (`aten_web.py`; method `aten-web-cgi`, used on the X10DRU-XLL, firmware 3.27); console screenshot via the ATEN web CGI |
| `dell` | Dell iDRAC 7/8 (12th and 13th generation PowerEdge) | fan mode and duty via `0x30 0x30`; iDRAC 9 firmware 3.30+ refuses it and the tools say so. Redfish remains the fallback/media path where the BMC serves it; there is no Dell browser-console dialect |
| `ipmi` | anything else that speaks IPMI | power, boot device, sensors, SEL, FRU, identify, SOL, BMC reset, users, LAN settings, raw |
| `redfish` | a BMC with Redfish and no IPMI answer (IPMI over LAN off, or blocked) | power, boot device, sensors, event log, inventory, identify, PCIe, virtual media; no SOL, fans, users or raw |

### Fallbacks

Each IPMI driver keeps a Redfish client beside it when detection found a Redfish service, so one
board maker's quirks never leave a server without a path:

1. The vendor driver (X9, Supermicro, Dell) for what only its OEM commands do: fan control,
   the Supermicro screenshot, LAN mode.
2. Generic IPMI for everything else.
3. Redfish when IPMI fails. Reads (power state, chassis status, sensors, event log, inventory) fall back
   when IPMI is unreachable, will not open a session, times out or does not support the command.
   Power control falls back only when IPMI never reached the BMC: after a timeout the command
   may already have run, so it is not sent a second time. A rejected password does not fall back.
   A result that came over Redfish says `"via": "redfish"` (power) or `"source": "redfish"` (inventory,
   event log and sensors).
   Once IPMI has been unreachable, reads go straight to Redfish for the next 60 seconds instead of
   waiting out ipmitool's retries on every call, then IPMI is tried again.
4. A BMC with Redfish and no IPMI at all gets the `redfish` driver.

Only standard DMTF Redfish properties are read, so the same code serves iDRAC, iLO, XClarity,
Supermicro, ASRock Rack, Gigabyte and OpenBMC; vendor OEM extensions are ignored. Set
`redfish = off` on a target to keep the hub to IPMI, or give a base URL when Redfish is on
another port.

### PCIe devices

`get_pcie_devices` gathers what the BMC knows about add-in cards, richest source first:

| Source | Gives |
| --- | --- |
| Redfish `PCIeDevices` and `PCIeFunctions` | name, maker, model, serial, firmware, health, slot, vendor and device IDs per function, link generation and width against their maximum, temperature and power from `EnvironmentMetrics` |
| Redfish sensors | sensors whose `PhysicalContext` is a GPU, NIC, storage or other PCIe device, or that point at a PCIe device or slot |
| IPMI SDR | sensors on entity 11 (add-in card), or named like a card (AOC, GPU, NIC, NVMe, M.2, riser, HBA, OCP, slot) |
| IPMI SEL | PCI PERR/SERR and bus correctable, uncorrectable and fatal errors (how AER reaches the BMC) |

Unhealthy devices or functions, card sensors past a threshold and logged bus errors go in
`attention` (and into `server_overview`'s). A link running below its maximum (Gen3 in a Gen4
slot, x8 of x16) is listed under `notes`, since it is often just the slot. IPMI never lists the
devices themselves, so on an X9 only card sensors and bus errors show.

`discover_bmcs` RMCP-pings a whole subnet (up to /22) to find BMCs on the switch before they are
configured. Without a network it uses the hub's management network from `docs/HUB-NETWORK.md`.

## Tools

| Tool | Access | What it does |
| --- | --- | --- |
| `list_servers` | read | configured servers and what was detected |
| `discover_bmcs` | read | find BMCs on a subnet (default: the hub's management network), with DHCP leases |
| `hub_network` | read | the hub's mode (one or two ports), interfaces, addresses, BMC leases, warnings |
| `detect_bmc` | read | BMC type, evidence, active driver and capabilities |
| `server_overview` | read | power, chassis faults, problem sensors, hottest sensor, recent events, PCIe summary, fan mode, and an `attention` list |
| `get_sensors` | read | readings with status and, by default, thresholds |
| `power_supply_status` | read | each power supply's state (IPMI sensor type 0x08 or Redfish), detected against expected, recent supply events; see `docs/HARDWARE-PROFILES.md` |
| `hardware_profile`, `hardware_questions` | read | kvm-hub only: the server's hardware facts with their sources, and the open "info needed" questions |
| `lookup_hardware_profile` | read (audited) | kvm-hub only: one model call to guess missing facts (unconfirmed until an admin confirms) |
| `get_event_log` | read | newest SEL entries and fill level |
| `get_pcie_devices` | read | PCIe devices, link state, card temperatures and power, logged bus errors |
| `get_inventory` | read | BMC firmware, FRU (board, serials) |
| `get_bmc_network` | read | structured BMC LAN settings, IPMI users, dedicated/shared mode |
| `get_bmc_users` | read | IPMI users on a LAN channel (never passwords) |
| `get_boot_device` | read | pending boot override in `set_boot_device` names, valid/persistent/EFI flags |
| `get_fan_status` | read | fan mode, zone duties, fan speeds |
| `console_screenshot` | read | the host's VGA screen as an image (Supermicro X9 and X10) |
| `virtual_media_status` | read | whether the BMC's virtual CD holds an image, and which (X9 web CGI, Redfish VirtualMedia, or the X10's web CGI) |
| `serial_console` | read without input, control with input | open SOL briefly, send keys, return the rendered 80x25 screen |
| `vga_console_input` | control | bounded ATEN keyboard text followed by explicit keys, no takeover; no implicit Enter |
| `power` | control | on, soft (ACPI), off, cycle, reset, diag (NMI) |
| `set_boot_device` | control | pxe, disk, cdrom, bios, ... once or persistent, legacy or UEFI |
| `identify_led` | control | blink, force on, or off |
| `set_fan_mode` | control | standard, full, optimal, heavy_io (pue on X10+) |
| `set_fan_duty` | control | zone 0 (FAN1..) or 1 (FANA..) duty in percent, in full mode, above `min_fan_duty` |
| `mount_virtual_media` | control | insert an ISO (`smb://`, or `http(s)://`/`nfs://` on Redfish BMCs) as the host's USB CD-ROM; only from the target's `vmedia_sources` |
| `unmount_virtual_media` | control | eject the virtual CD image |
| `reset_bmc` | full | cold/warm BMC restart (host keeps running) |
| `clear_event_log` | full | erase the SEL |
| `ipmi_raw` | full | any raw IPMI request |
| `recent_actions` | read | tail of the hub's audit log |
| `bios_profiles`, `get_bios_settings`, `preview_bios_plan` | read | BIOS optimize mode: profiles, settings (Redfish `Bios` attributes, or the hub's records), a plan preview |
| `propose_bios_plan` | read | put a BIOS plan up for an admin's approval on the Hub page (writes nothing to the server) |
| `record_bios_settings` | control | save BIOS values read on the setup screens (unreviewed) |
| `apply_bios_plan` | full | write an approved Redfish BIOS plan to the BMC's pending settings |
| `suggest_thermal_tuning` | read | the fan controller's history, its rule-based thermal-policy suggestion and the server it runs for; optional `server` must be that server |
| `propose_thermal_tuning` | read | put the suggestion up for an admin's approval on the Hub page (changes nothing); the plan records its server |
| `apply_thermal_plan` | full | apply an approved fan tuning plan to the thermal policy, only while the sidecar reports the server it was made for |
| `read_thermal_camera` | read | the hub's thermal camera: frame and per-region temperatures, regions over threshold; `grid`/`image` on request (no BMC involved; `docs/THERMAL-CAMERA.md`) |

Native VGA keyboard input uses the bridge's private root-only Unix socket, not a public HTTP route.
It refuses an active viewer, invalid configuration, read-only target, target drift, and unsupported keys.
Inspect `console_screenshot` immediately before and after input. Text is printable US-ASCII only,
at most 256 characters and named keys combined; `keys: ["enter"]` explicitly submits a line.
A successful result reports delivery and event count, never host execution. Do not retry an
unconfirmed delivery without inspecting the screen. Typed text is redacted from audit history.
Use the existing BIOS, power and media approval rules, even when using the console.

The BIOS tools (`bios.py`) keep their plans and records in kvm-hub; over stdio only `bios_profiles` and the
Redfish read work. See `docs/BIOS-OPTIMIZE.md`.

Each target's `access` (read, control, full) caps what the agent can do there. Mounting virtual
media is also off until the target's `vmedia_sources` lists the URL prefixes images may come from
(for an X9, the hub's SMB1 share from `scripts/bmc_vmedia_share.sh`); see
[docs/BMC-VIRTUAL-MEDIA.md](../../docs/BMC-VIRTUAL-MEDIA.md) for what the X9 needs and the live test. Tools are also
annotated (`readOnlyHint`, `destructiveHint`) so MCP clients can ask before destructive calls.
Everything above read access is appended to the audit log as JSON lines, and a copy goes to the console's audit log through kvm-web's `POST /api/audit/internal` when kvm-web runs on the same machine (`console_audit.py`, docs/AUTH.md).

## Setup

```sh
sudo groupadd --system kvmconf 2>/dev/null || true
sudo install -d -o root -g kvmconf -m 0710 /etc/kvm
sudo install -d -o root -g kvmconf -m 2750 /etc/kvm/secrets
sudo install -m 0640 -o root -g kvmconf config/bmc-targets.ini.example /etc/kvm/bmc-targets.ini
sudoedit /etc/kvm/bmc-targets.ini        # host, user, password, access per server
python3 /opt/pikvm/services/kvm-mcp/server.py --list-tools
```

`kvmconf` is the browser BMC console's read-only grant (services/kvm-bmc-video);
`install.sh` and release activation create it and repair these permissions too.
If `/etc/kvm/bmc-targets.ini` is absent the server falls back to the sidecar's
`/etc/kvm/bmc.conf` as one target named `default`. `KVM_BMC_TARGETS` or `--config` point
elsewhere.

Agents on other machines normally connect over HTTPS to the hub's `/mcp` with a token from the
console's Hub page (`services/kvm-hub`, `docs/HUB-NETWORK.md`), which also gives each PC a one-paste
setup. Over SSH instead (the hub user needs to read the targets file and write the audit log; root, or
a dedicated group owning both):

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
7. Virtual media: the steps in [docs/BMC-VIRTUAL-MEDIA.md](../../docs/BMC-VIRTUAL-MEDIA.md#live-test-on-the-x9-not-run-yet)
   (an SMB1 share on the hub, `vmedia_sources`, then `mount_virtual_media`, the CD seen on the host,
   `unmount_virtual_media`).

## Tests

`make test-bmc-mcp` runs everything against a fake X9: a UDP responder for the unauthenticated
probes, a fake `ipmitool` that answers like an X9DRi-LN4+ and refuses cipher suite 17, and an
HTTP server imitating the ATEN CGI. `test_bmc_fallbacks.py` adds a fake Redfish service (GPU,
NIC, sensors, SEL) for the Redfish driver, the IPMI-to-Redfish fallbacks, PCIe metrics from both
protocols, the Dell fan commands, and a sanitized Dell-like second-vendor fixture proving fallback
inventory/SEL labeling, standard media selection and no ATEN console traffic. `test_bmc_vmedia.py` covers virtual media: image URLs and
`vmedia_sources`, a fake X9 virtual media CGI in both device numberings, a fake Redfish VirtualMedia service,
a fake X10 `VM1/CfgCD` with redirected, missing, contradictory and unavailable member states, the tools' access,
approval hints and audit, and `scripts/bmc_vmedia_share.sh` with fake system commands.
`test_x10_aten_web.py` covers the X10's web CGI fallback (a fake `/cgi/op.cgi`), its screenshot, and
detecting an X10 with and without a FRU board name or a timely Redfish root. No hardware or
network access is needed.
