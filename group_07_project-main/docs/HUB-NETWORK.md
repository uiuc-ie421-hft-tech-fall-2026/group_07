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
  never). It chats on the Hub page; an action that needs approval shows Approve/Decline there. With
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

## Files

| File | Purpose |
| --- | --- |
| `services/kvm-mcp/hub_network.py` | roles, interface detection, leases, certificate names; `apply` for two-port mode |
| `services/kvm-hub/hub.py` | the gateway service (`kvm-hub.service`, 127.0.0.1:8003) and its CLI |
| `services/kvm-hub/agent.py` | the hub's own agent: providers, approvals, health checks |
| `services/kvm-hub/agent_keys.py`, `agent_memory.py` | the agent's API key list and its notes about servers |
| `services/kvm-hub/fleet.py` | the fleet poller and the agent-written summary |
| `services/kvm-hub/tokens.py` | bearer tokens (`/etc/kvm/hub-tokens`, hashed) |
| `web/hub.html`, `web/hub.js` | the Hub page |
| `web/console_frames.js` | shares the browser BMC console's frames for `console_screenshot` |
| `scripts/deploy_to_hub.sh`, `scripts/activate_release.sh` | deploying a commit to the hub, rollback |
| `web/servers.html`, `web/servers.js` | the Servers page and the console's All servers block |
| `system/kvm-hub.service`, `system/kvm-hub-net.service` | the services |
| `system/avahi/kvm-hub.service` | mDNS advertisement |
| `/etc/kvm/agent.conf` | the hub agent's settings (0600) |
| `/etc/kvm/agent-keys.json` | the hub agent's API keys (0600, never shown back) |
