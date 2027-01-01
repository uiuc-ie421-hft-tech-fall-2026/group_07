# The hub as gateway

The hub is a small Linux computer (an Orange Pi 4 Pro here, but nothing depends on the board: any mini
PC or SBC running Debian/Ubuntu works) on the same Ethernet switch as the servers. It is the one thing
people and agents talk to. Servers and their BMCs never need to be reachable from anywhere else.

```
 PCs, phones, agents                         servers
 (browser, Claude Code,        ┌──────────┐   ┌───────────────┐
  your scripts)  ── HTTPS ───▶ │   hub    │──▶│ BMC (IPMI)    │  sensors, power, fans, SOL,
                   :443        │ Caddy    │   │ host / OS     │  screenshots
 anywhere: Tailscale /         │ kvm-web  │   └───────────────┘
 Cloudflare Tunnel (optional)  │ kvm-hub  │   ┌───────────────┐
                               │ agent    │──▶│ next server … │
                               └──────────┘   └───────────────┘
```

Everything enters through Caddy on port 443:

| Path | Who | Auth |
| --- | --- | --- |
| `/`, `/api/*`, `/whep/*` | the web console | console sign-in |
| `/hub.html`, `/hub/api/*` | the Hub page: connect PCs, tokens, hub agent, network | console sign-in (kvm-hub asks kvm-web) |
| `/servers.html`, `/hub/api/fleet*` | every server's health and the hub agent's summary | console sign-in |
| `/bios.html`, `/hub/api/bios*` | BIOS optimize mode: settings, profiles, change plans (`docs/BIOS-OPTIMIZE.md`) | console sign-in |
| `/mcp` | AI agents on other machines (MCP, streamable HTTP) | hub-issued bearer token |
| `/ca.crt` | any PC setting itself up | public (it is a certificate, not a secret) |

## One port or two

`/etc/kvm/hub-network.conf` (from `config/hub-network.conf.example`) picks the layout. Interface names
are whatever `ip link` shows on that machine; `hub_network.py status` lists them with their roles.

**Single port** (`MODE=single`, or `auto` with no `MGMT_IF`): the hub, the servers and the BMCs share one
switch and LAN. The LAN's router hands out addresses. `discover_bmcs` sweeps the hub's subnet (its /24
if the LAN is bigger). Simple, and fine for a lab.

**Two ports** (`MODE=dual`, or set `MGMT_IF`): the uplink (the PoE port on the Orange Pi) faces people;
a second port, usually a USB Ethernet adapter, goes to a private switch with only the BMCs on it.
`kvm-hub-net` gives that port `MGMT_ADDR` (default 10.67.0.1/24) and runs DHCP there (dnsmasq, DHCP
only, no gateway or DNS handed out). The hub does not route between the two, so the BMCs, whose
firmware is old and rarely patched, are reachable only through the hub. Pin addresses with
`MGMT_RESERVATIONS=mac=ip=name`; the Hub page and `hub_network` tool list the leases.

The hub refuses a management port that is also the uplink, holds a default route, or overlaps the
uplink's subnet, and warns if IP forwarding is on (Docker turns it on). If netboot is enabled on the
same port, give netboot its own port or set `MGMT_DHCP=0`.

## Reproducible isolation policy in a disposable lab

NET03's firewall renderer is a lab tool, not a production service. It makes the two-port promise
explicit and testable: every ordered pair of distinct role interfaces gets its own identifiable
`FORWARD` DROP rule in both IPv4 and IPv6. It does not set either family-wide forwarding sysctl,
does not change the FORWARD chain policy, does not add a broad ACCEPT, and does not touch overlay,
Tailscale, input, output, NAT or unrelated forwarding rules. The hub-mediated path remains the
allowed path: a client reaches the hub on the uplink, and the hub itself reaches a BMC or boot or
capture device on that role's interface.

The command needs two explicit lab markers: the `--lab` flag and a roles JSON file containing
`"lab": true`. The roles file maps role names to interface names. This is the shape used by the
disposable namespace fixture; substitute only names visible inside that fixture:

```json
{
  "lab": true,
  "roles": {
    "uplink": {"interface": "hu0"},
    "management": {"interface": "hm0"},
    "boot": {"interface": "hb0"},
    "capture": {"interface": "hc0"}
  }
}
```

Preview is read-only and prints the desired rules plus add/remove/move differences:

```sh
python3 services/kvm-mcp/hub_network.py isolation-policy preview --lab \
  --roles /tmp/netlab/roles.json
```

Apply records the pre-existing owned rules in the state file before its first firewall mutation,
then normalizes the identifiable rules at the top of FORWARD:

```sh
python3 services/kvm-mcp/hub_network.py isolation-policy apply --lab \
  --roles /tmp/netlab/roles.json --state /tmp/netlab/isolation-state.json
```

Running the same apply again is a no-op. Missing role interfaces, two roles sharing an interface,
overlapping role networks, unreadable firewall state, or an owned rule with unsupported extra
matches block the apply before any mutation. If a failure interrupts an apply partway through,
use the recorded state to remove the partial policy and restore the owned rules that were present
before the first apply:

```sh
python3 services/kvm-mcp/hub_network.py isolation-policy rollback --lab \
  --state /tmp/netlab/isolation-state.json
```

Rollback uses the saved rule positions relative to unrelated rules; it does not flush or replace
the chain, so unrelated sentinel rules and overlay access rules survive in their original order.
The versioned state records that complete ordered unrelated-rule sequence as well as the owned
rules. If unrelated rules have since been reordered, replaced, added or removed, rollback refuses
before touching netfilter rather than guessing at a different chain. Before mutating it writes a
`<state>.before-rollback` journal that can itself be passed as `--state` after an interrupted
rollback. Rollback is still not atomic: owned rules are removed and reinserted one command at a
time, and concurrent external firewall writers are outside this recovery boundary. The
disposable-namespace NET02 checks are the verification boundary: baseline routes are compared
before and after apply/rollback, cross-zone traffic is denied while forwarding remains enabled,
and cross-zone positive control passes again after rollback. This is not authorization to install
or test the policy on the production hub; that requires the physical installation and operator
acceptance gates.

## Connecting another PC

The hub advertises itself over mDNS, so every PC on the LAN can reach it as `https://<hostname>.local/`
(Windows 10+, macOS and most Linux desktops resolve `.local` names out of the box). Its HTTPS
certificate covers that name, `KVM_HOST`, every IP address it has, a Tailscale name if it has one, and
`EXTRA_HOSTS`. After the hub's IP changes, or after joining Tailscale, run
`sudo /opt/pikvm/scripts/hub_refresh.sh`.

Caddy signs that certificate with its own local CA, so each PC trusts the CA once. The Hub page's
**Connect a PC** section gives one paste per OS that does everything:

1. downloads `/ca.crt` and trusts it (Windows: CurrentUser Root store; macOS: login keychain; Linux:
   system store), and shows the CA's SHA-256 so you can compare it with the page;
2. sets `NODE_EXTRA_CA_CERTS`, because Node-based agents (Claude Code, `npx` MCP tools) don't use the OS
   trust store;
3. runs `claude mcp add --transport http hub https://<host>/mcp --header "Authorization: Bearer …"`
   once you create a token in **Agent tokens**.

Other MCP clients get the same thing as `.mcp.json`. On the hub itself, `hub.py token add laptop
--access control` prints the token and the same commands, and `hub.py connect` prints the addresses.

## Agents

There are two ways to put an agent on the servers, and both use the same tools (list in
`services/kvm-mcp/README.md`) and the same audit log:

- **Bring your own agent.** Any MCP client on another machine connects to `https://<hub>/mcp` with a
  token. A token's access (read, control, full) caps what it can do, on top of each server's own
  `access` in `bmc-targets.ini`. Tools above the cap are not even listed to it.
- **The hub's own agent.** Runs on the hub, so it works with no PC connected. On the Hub page add API
  keys to its key list: **Claude** or **OpenAI** keys, or **another OpenAI-compatible API** by address,
  such as a server on your network (Ollama `192.168.1.50:11434`, llama.cpp, vLLM, LM Studio) or another
  hosted provider. Pick one active key per provider; every provider with a key adds its models to the
  model lists. Then pick two models (or type any name): one for chat and the Servers summary, a cheaper
  one for health checks, from the same provider or different ones. A model can use another key of its
  provider. The lists show the newest model of each tier unless **Show older models** is ticked. On
  OpenAI the models default to the Sol and Luna models. Set its access and when it must ask a person (any change, only destructive actions, or
  no server action; changes to its providers, keys, address, access or approval policy, some notes and
  playbook actions always ask). **In effect now** lists
  what it may do in chat, health checks and event runs. It chats on the Hub page; an action that needs
  approval shows Approve/Decline there. With
  **Health check every N minutes** it runs a read-only check on that interval and records an alert only
  when something needs a person.

## Every server at a glance

The **Servers** page (`/servers.html`, linked from the console's top bar) shows one card per server in
`bmc-targets.ini`, worst first: unreachable, needs attention, off, healthy. Each card has power, what
needs attention, the hottest sensor, fan mode and the last BMC events, plus **Check now** and **Ask the
agent** (opens the hub agent's chat with a question about that server). The hub checks every server
every `poll_seconds` (the `[hub]` section, default 120), so the page never waits on a slow BMC.

At the top, the hub agent writes a summary of the whole fleet: a headline, a line per server and what to
do next. **Rewrite summary** asks for a new one; the agent also rewrites it when a server's state
changes (at most every 5 minutes; turn this off on the Hub page). The console's Overview tab shows the
same headline and a one-line status per server under **All servers**.

A link to one server (`/servers.html#server-x10`, as the rack view and the console use) focuses the page
on it: its card moves to the top, the summary card becomes **Agent summary · x10** with that server's own
line from the fleet summary and the next steps that name it or name no server (a whole-name match on the
step text, since steps carry no server field; steps naming only other servers are left out and counted),
and the **Daily routine check** card lists only that server's findings and
proposals with its own counts. **Rewrite fleet summary**, **Run the check now (all servers)** and the
report still cover every server; **Ask the agent about x10** opens the Hub chat with a question to send,
so a summary of one server never costs a model call on its own. **Show all servers** clears the focus,
and a name that is not a configured server shows the whole fleet.

The selected card shows the configured BMC address next to the name. Operators and admins
can send power commands to targets with control or full access. Check the name and address
in the confirmation before proceeding. **Shut down** requests an orderly OS shutdown.
**Reboot** resets immediately. **Power cycle** and **Force off** cut power.
The BMC reply acknowledges the command. Use **Check now** to verify the final state.

`POST /hub/api/bmc/<server>/power` takes JSON with `action` (on, soft, reset, cycle, off)
and `confirm` containing the same action, server name as `server` and configured address as
`host`, plus the fleet entry’s `endpoint` (IPMI port, Redfish base and driver). A changed route requires a fresh confirmation. The hub checks the console role and passes the command through the audited MCP
power tool, which also enforces target access.

Focused, the page reads top to bottom: the server's card, its agent summary and routine check side by
side (one column on narrow screens), Virtual media, Screen, and at the bottom the fleet's counts line
with **Needs attention only** and **Check all now**, then the other servers' cards. Clicking anywhere on
another server's card that is not one of its own controls (or its name, a link) focuses the page on it.
A summary step, routine finding or attention line longer than two lines ends in an ellipsis; a click,
Enter or Space shows it in full, and again cuts it back (`web/page_controls.js`). Buttons whose label
changes (**Rewrite summary** / **Writing…**, **Take control** /
**Open console (view only)**) keep the width of their longest label. The Screen card follows the focused
server, and its **Take control** button opens that server's BMC console on the home page
(`/#console=x10`); it reads **Open console (view only)** for a server with `access = read` in
`bmc-targets.ini`, and for viewers, whose keyboard and mouse the console refuses.

## Updating the hub

`install.sh` links `/opt/pikvm` to the checkout it runs from. After that, deploy commits instead of
editing files on the hub, so the hub always runs exactly a commit:

```sh
scripts/deploy_to_hub.sh user@hub          # HEAD; or name a branch, tag or commit after the host
```

It sends the commit's files (never uncommitted edits) over SSH and runs `scripts/activate_release.sh`
there with sudo, which builds it in `/opt/pikvm-releases/<commit>`, points `/opt/pikvm` at it and
restarts only the services whose files changed. Uploads live in `/var/lib/kvm/uploads`, outside
releases. The last five releases are kept. `sudo /opt/pikvm/scripts/activate_release.sh --rollback`
returns to the one before (the first rollback returns to the old checkout), and `--list` shows them.

The offline upgrade-gap fixture in `tests/test_release_deploy.py` models the activation-relevant
changes from `a19176d14592` to current main. Forward activation and rollback restart the same set,
in activation order:

| Unit | Restarted | Fixture reason |
|---|---:|---|
| `kvm-web` | yes | web payload and binary changed |
| `kvm-stream` | yes | webcam MediaMTX configuration changed |
| `kvm-hub` | yes | hub and MCP code changed |
| `kvm-bmc` | yes | shared MCP code changed |
| `kvm-bmc-video` | yes | shared MCP code changed |
| `kvm-usb` | no | USB gadget profile unchanged |
| `kvm-netboot`, `kvm-boot-http` | no | boot inputs unchanged |
| `kvm-uplink` | no | implementation changed, but the opt-in service was deliberately disabled |
| `kvm-thermal-camera` | no | new optional unit; first installation does not enable or start it |

Rollback installs the target release's units, retires a new packaged unit only while it exactly
matches the outgoing release, and never removes an administrator's modified unit or drop-in. An
automatic rollback after a failed restart, readiness check or Caddy refresh restores a
pre-existing unit that the failed activation overwrote and retires only units first installed by
that activation. It cannot delete a matching unit that already existed, but the failed release
cannot leave its new camera unit installed while the old release is running.

## Reaching the hub from outside the LAN

Neither option needs a port forward or a public IP.

**Tailscale** (simplest): install Tailscale on the hub and on your PC (`curl -fsSL
https://tailscale.com/install.sh | sh`, then `sudo tailscale up`), then run `sudo
/opt/pikvm/scripts/hub_refresh.sh`. The hub's 100.x address joins its certificate, and the Hub page
offers it in its address list. The setup paste works unchanged.

The Tailscale name (`<host>.<tailnet>.ts.net`) joins only when the tailnet issues certificates for it:
Caddy always asks tailscaled for a `*.ts.net` certificate and refuses the connection when it gets none.
To use the name, turn on HTTPS Certificates in the Tailscale admin console (DNS page), add
`TS_PERMIT_CERT_UID=caddy` to `/etc/default/tailscaled`, `sudo systemctl restart tailscaled`, then run
`hub_refresh.sh` again. Browsers trust that certificate without the CA step.

**Cloudflare Tunnel** (a public `https://hub.example.com`): see `config/cloudflared.yml.example`.
Cloudflare serves a public certificate, so PCs need no CA step. Put Cloudflare Access in front for
people, and bypass it for `/mcp`: agents authenticate there with their hub token. Add the public
name to `EXTRA_HOSTS` and restart `kvm-bmc-video`, or the BMC console refuses the tunnel's pages.

## A LAN inside 100.64.0.0/10

Some routers (carrier gear, phone hotspots, some campus networks) hand the LAN addresses from
100.64.0.0/10, the range Tailscale uses for its own addresses. Tailscale's firewall rules drop every
packet from that range that does not arrive on `tailscale0`: a jump to `ts-input` at the top of
INPUT, then `-s 100.64.0.0/10 ! -i tailscale0 -j DROP` there. On such a LAN the hub stops answering
its LAN as soon as Tailscale runs: the web UI on its LAN address and `<hostname>.local`, SSH, and
netboot TFTP and HTTP in proxy mode. Even the hub cannot reach its own LAN address.

`kvm-hub-lan` (`hub_network.py lan-guard`) fixes this. It finds each of the hub's networks inside
that range (the uplink, a VLAN such as `end0.10`, a management or boot port) and puts this rule
ahead of Tailscale's jump:

```sh
iptables -I INPUT 1 -i end0 -s 100.69.0.0/23 -m comment --comment kvm-hub-lan -j ACCEPT
```

Only that subnet on that port is accepted, so a tailnet address arriving from the LAN is still
dropped. A second rule accepts the hub's own LAN address on `lo`. It works in one-port and two-port
mode, and does nothing while no network is in the range or INPUT has no jump to `ts-input`
(Tailscale absent, stopped, or in nodivert mode). Without iptables it exits at once. Stopping it
removes its rules.

It checks every 10 seconds. A restarted tailscaled puts its jump back on top, and only once it has
its configuration, some seconds after systemd reports it started. So ordering the unit after
`tailscaled` or tying it to tailscaled's restarts would still race. DHCP may also move the LAN; the
new rule goes in before the old one comes out. Each check is one `ip` and one `iptables -S`.

On a hub that is already running, the first deploy installs the unit but does not start it:
`sudo systemctl enable --now kvm-hub-lan` (or run `install.sh` again). `journalctl -u kvm-hub-lan`
shows each rule it adds or removes.

**Why not `tailscale set --netfilter-mode=nodivert`?** In that mode tailscaled keeps its chains but
adds no jumps to them, so its drop never applies. But nothing then jumps to `ts-forward` or
`ts-postrouting` either, which subnet routing and exit nodes need, unless the hub adds every jump
itself, with the same ordering problem. It is also a setting on the node, outside the release:
`tailscale up --reset` puts it back to `on` and the LAN goes dark again. kvm-hub-lan
needs no Tailscale settings and leaves everything else of Tailscale's alone.

## Files

| File | Purpose |
| --- | --- |
| `services/kvm-mcp/hub_network.py` | roles, interface detection, leases, certificate names; `apply` for two-port mode; lab-only `isolation-policy`; `lan-guard` for a LAN inside 100.64.0.0/10 |
| `services/kvm-hub/hub.py` | the gateway service (`kvm-hub.service`, 127.0.0.1:8003) and its CLI |
| `services/kvm-hub/agent.py` | the hub's own agent: providers, approvals, health checks |
| `services/kvm-hub/agent_keys.py`, `agent_memory.py` | the agent's API key list and its notes about servers |
| `services/kvm-hub/fleet.py` | the fleet poller and the agent-written summary |
| `services/kvm-hub/tokens.py` | bearer tokens (`/etc/kvm/hub-tokens`, hashed) |
| `web/hub.html`, `web/hub.js` | the Hub page |
| `web/console_frames.js` | shares the browser BMC console's frames for `console_screenshot` |
| `scripts/deploy_to_hub.sh`, `scripts/activate_release.sh` | deploying a commit to the hub, rollback |
| `web/servers.html`, `web/servers.js`, `web/page_controls.js` | the Servers page (and its clamped lists and fixed-width buttons) and the console's All servers block |
| `services/kvm-mcp/bios.py`, `services/kvm-hub/bios_optimize.py`, `web/bios.html`, `web/bios_optimize.js` | BIOS optimize mode |
| `system/kvm-hub.service`, `system/kvm-hub-net.service`, `system/kvm-hub-lan.service` | the services |
| `system/avahi/kvm-hub.service` | mDNS advertisement |
| `/etc/kvm/agent.conf` | the hub agent's settings (0600) |
| `/etc/kvm/agent-keys.json` | the hub agent's API keys (0600, never shown back) |

## Serial over LAN

Select a server on the Servers page and expand **Serial over LAN**. **Read screen** opens
an IPMI SOL session, listens for two seconds after startup, then closes it. Enable BIOS or
OS serial redirection first. Quiet hosts may return no output. The screen and scrolled text
are snapshots. This is a fallback when graphical video is unavailable.

Operators and admins on control or full targets may send a named key or printable ASCII
text after confirmation. Enter is a separate key. Avoid secrets because the host may echo
input. The audit records the actor and key or redacted text. A busy session has no takeover
button. Wait for its owner to disconnect.

The browser posts JSON to `/hub/api/bmc/<server>/serial` with the fleet entry’s `host` and `endpoint`, plus
optionally one of `key` or `text`. The hub uses the same bounded serial_console tool as MCP.
