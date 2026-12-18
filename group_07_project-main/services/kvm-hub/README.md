# kvm-hub

The hub's front door for agents and other PCs; see `docs/HUB-NETWORK.md` for the whole picture.

`hub.py serve` (as `kvm-hub.service`, on 127.0.0.1:8003 behind Caddy) serves:

- `/mcp`: the BMC tools from `services/kvm-mcp` over MCP streamable HTTP (JSON responses, no sessions),
  for agents on other machines. Each request needs `Authorization: Bearer <token>`; the token's access
  (read, control, full) caps the call on top of the server's own access, and tools above the cap are not
  listed. Calls above read are audited with `actor: token:<name>`.
- `/ca.crt`: Caddy's local root certificate, for trusting the hub from a new PC.
- `/hub/api/*`: the Hub page (`web/hub.html`). kvm-hub forwards the request's cookie to kvm-web's
  `/api/auth/me` to learn the user and role: operators can chat with the hub agent and approve its
  actions; admins also manage tokens and the agent's settings. `/hub/api/fleet` feeds the Servers page
  (`web/servers.html`) and the console's "All servers" block.
  `/hub/api/console/frame` takes the frames the browser BMC console decodes (`web/console_frames.js`,
  every 4 s while that console is visible, on its first picture and as it closes): an X9 serves one
  iKVM session, so while the console holds it `console_screenshot` returns the latest frame (under
  30 s old) instead of the blank BMC preview. The dashboard's snapshots also get each frame, by server
  name, at any age.
  Only operators and admins may post frames, since agents treat them as the server's screen; a
  viewer's console stops sharing after the first refusal.
  `?server=<name>` names the server the frame shows (kvm-bmc-video serves several); it must be one the
  bridge can show, and a blank or repeated name is refused. Without a name the frame is the one X9.
  `/hub/api/console/settings` holds hub-wide console settings, shown in the Hub section of every
  page's Settings menu (the gear): any signed-in role reads them, only an admin changes them
  (`PUT {"view_only_wake": true}`, audited as `console_settings`), and they are kept in
  `<state dir>/console-settings.json` (`console_settings.py`). `view_only_wake`, off by default, lets
  a view-only BMC console wake a sleeping host display with one Left Shift tap; it is off by default
  because waking can raise a server's power draw or change its fan curve by changing its power state.
- `/hub/bmc-video-settings`: the same setting for kvm-bmc-video, which asks for it on loopback each
  time it matters, so a change needs no restart. It needs no sign-in and Caddy does not proxy it.

`agent.py` is the hub's own agent. Its model is Claude through the Anthropic API with the owner's key
(official `anthropic` SDK, installed into `/var/lib/kvm/hub-venv` by `install.sh`; defaults to
`claude-opus-5-5` with server-side refusal fallback), OpenAI through its Responses API with the owner's
key (`PROVIDER=openai`; stateless, reasoning kept across tool calls, `EFFORT` sets the reasoning effort), or any OpenAI-compatible API given by address (`PROVIDER=local`: Ollama, llama.cpp,
vLLM, LM Studio, or another hosted provider). `MODEL` serves chat and the Servers page summary and
`WATCH_MODEL` the health checks; left empty on OpenAI they take the listed model whose id contains
`sol` and `luna` respectively (`MODEL_HINTS`). API keys are a list (`agent_keys.py`,
`/etc/kvm/agent-keys.json`, 0600; secrets are never returned to the browser): `POST /hub/api/agent/keys`
checks a key by listing its models before saving it, `DELETE /hub/api/agent/keys/<id>` removes one. Each
provider has one active key (`KEY_ANTHROPIC`, `KEY_OPENAI`, `KEY_LOCAL`; a local "key" is an address
plus an optional key), and the chat or health-check model may use another key of its provider
(`CHAT_KEY`, `WATCH_KEY`). The chat and health checks may use different providers (`PROVIDER`,
`WATCH_PROVIDER`). `GET /hub/api/agent/catalog` lists the models of every active key, newest first,
marking the newest model of each tier (Sol, Luna, Opus, Sonnet, Haiku, ...); the Hub page shows only
those unless **Show older models** is ticked, and accepts any typed model name. A key saved in
`agent.conf` by an older version moves into the list on start. Other settings live in
`/etc/kvm/agent.conf` (0600). Tool calls the `CONFIRM` policy covers pause the conversation until a person
approves or declines on the Hub page; the decision and the call are both audited.

Approvals are strict:

- Each paused call gets a server-issued, one-use proposal id and a digest of its exact name and arguments.
  `POST /hub/api/agent/decide` must send `{"conversation", "proposal", "digest", "approve"}` with `approve`
  a literal `true` or `false`; a missing or mistyped field is a 400, and a decision for a card that is no
  longer waiting (another tab, a repeated click) is a 409. A model reply that gives two tool calls the same
  id runs neither.
- A decline is final, whatever the settings say by the time the run resumes.
- Before every call that changes something (a server, the settings or the memory), the hub re-reads the
  settings and asks kvm-web for the person's current role. The lower access, the stricter `CONFIRM`, and
  the lower of the role they wrote with and their role now apply. If the agent was turned off or their
  session has ended, nothing is changed.
- A person's message starts a job: at most `MAX_STEPS` model turns, `TOOL_CALLS_PER_TURN` x `MAX_STEPS`
  tool calls and `JOB_MAX_SECONDS` of work (`agent.py`). Waiting for an approval does not count, and
  resuming after one does not refill the budget.

`PUT /hub/api/agent` may send `REVISION` (from `GET /hub/api/agent`'s `config`); if the settings changed
since, the save is refused with a 409. The Hub page always sends it. Saves are serialized and written
through a unique temporary file. `GET /hub/api/agent` also returns `scopes`: what the agent may do in
chat, in health checks and in event runs with the current settings, shown on the Hub page. `WATCH_INTERVAL_MIN`
runs a read-only health check on a timer and records alerts in `/var/lib/kvm/agent/alerts.jsonl`.
The last 40 conversations are saved in `/var/lib/kvm/agent/conversations.json` (0600; text only, no
API keys, model history or screenshots) and come back after a restart. A run cut short by the restart, or
an action still waiting for approval, is not resumed: the conversation says so, and replying carries on
with the chat model, which gets the conversation's record as text.

The agent also has tools for itself. `hub_settings` and `change_hub_settings` read and change its own
settings from chat (admins only; provider, address, access and approval-policy changes wait for an admin's
approval; the API key stays on the Hub page). `remember` and `forget` keep short notes people tell it
about servers in `/var/lib/kvm/agent/memory.json` (`agent_memory.py`); every chat and health check sees
them, only chats with a person change them, and the Hub page lists them with Forget buttons. Health
checks, summaries, image checks and playbooks never change them. A person's request covers a note only
while the conversation holds no tool output: tool output from any earlier turn stays in the model's
context, so once the agent has read any, each note it makes waits for a person's approval. A health
check started from the Hub page opens in the chat; replying turns it into a chat with the chat model and
the agent's normal access, carrying the check's record.

`fleet.py` is the fleet view. A poller runs `server_overview` on every server in `bmc-targets.ini`, in
parallel and read-only, every `poll_seconds` (the `[hub]` section; default 120), and keeps each server's
latest snapshot: state (unreachable, attention, off, ok), power, what needs attention, the hottest
sensor, fan mode, the last few BMC events. The hub agent turns the snapshots into a summary: a
headline, one line per server and up to three next steps. It runs read-only, may look closer with a
few tool calls, and is saved to `/var/lib/kvm/agent/fleet-summary.json`. A person can ask for a new one
(operator role); with `SUMMARY_AUTO=1` (the default, a checkbox on the Hub page) the hub also rewrites it
when a server's state or attention list changes, at most once every 5 minutes. A failed rewrite keeps
the last good summary on screen with the error beside it.

`recovery.py` is the agent's first fix playbook, hung host recovery (`docs/HUNG-HOST-RECOVERY.md`). For each
server with an `os_check` in `bmc-targets.ini` it runs that OS health check every `os_check_seconds` (default 15).
When the check keeps failing while the BMC reports power on, it proposes a BMC power reset. The reset waits on the
Hub page as a `[recovery]` conversation and goes through the same approval as the agent's own actions
(`AgentHost.open_proposal`), whatever `CONFIRM` says. After an approved reset the playbook rechecks the server
until it recovers or `recovery_timeout` runs out. Sessions are kept in `/var/lib/kvm/agent/recovery.json`;
`GET /hub/api/agent/recovery/runs` and `hub.py recovery-runs` return them as `evaluation/score.py` records.

`racks.py` is the rack layout (`docs/RACK.md`): racks with a height in U and each server (a `bmc-targets.ini`
name, or the `@console` connection, which is never counted as a server) or other equipment at a U range.
`GET /hub/api/racks` (any role) feeds the console's 2D and 3D rack views; `PUT` (admin) validates bounds and
overlaps, refuses a stale version (409) and is audited
`rack_layout_save`. Stored in `/var/lib/kvm/agent/racks.json`.

`snapshots.py` gives the home page's dashboard the latest picture of each server's screen (`docs/RACK.md`,
`GET /hub/api/snapshots`, any role). It grabs a frame the way the screen reader does, at most once a minute per
server, never asks the model, and otherwise serves the newest frame the hub already holds, with its age.

`hardware_profile.py` keeps each server's hardware facts (board, chassis, power supply bays, fans, VGA capture)
with where each came from, the "info needed" questions, and the one-off model lookup that guesses missing facts
(`docs/HARDWARE-PROFILES.md`, `/hub/api/hardware`, `/hub/api/ai-status`). `fleet.py` adds each server's power
supply summary (kvm-mcp's `power_supply_status`) to the fleet. Stored in `/var/lib/kvm/agent/hardware-profiles.json`.

`screen_read.py` reads a server's screen (`docs/SCREEN-READING.md`): kvm-mcp's `read_screen` tool, which the
hosted agent, `/mcp` clients, the recovery and diagnostic playbooks and the Servers page's **Screen** card
(`web/screen_read.js`, `/hub/api/screen`) use. A vision model turns one BMC screenshot (or capture frame) into a
state, the visible text and a summary. A blank frame is recognised on the hub without a model, a frame read
before comes from a cache, and `SCREEN_MAX_PER_HOUR` / `SCREEN_MIN_INTERVAL_S` cap the model calls.

`routine.py` is the agent's unattended routine work (`docs/ROUTINE-CHECKS.md`). `kvm-routine.timer` runs
`hub.py routine-sweep` once a day: a read-only sweep of every server (power, sensors, chassis faults, the event
log) that writes a dated report to `/var/lib/kvm/agent/routine/reports/`, files findings in `routine.json`
marked new, ongoing or cleared, and alerts only on new ones. A nearly full event log is archived, and kvm-hub
proposes clearing it through the same approval as the agent's own actions; a clear needs access `full`, so only
an admin can approve it. The Servers page shows the last check and has the switch (`/etc/kvm/routine.conf`,
`ENABLED`); `GET /hub/api/routine/runs` and `hub.py routine-runs` return the clears as `evaluation/score.py`
records.

```sh
sudo hub.py token add laptop --access control   # prints the token once, plus per-OS setup
sudo hub.py token list
sudo hub.py token rm laptop
sudo hub.py connect                             # addresses and setup without a token
```

`bios_optimize.py` is BIOS optimize mode (`docs/BIOS-OPTIMIZE.md`, the BIOS page `web/bios.html`,
`/hub/api/bios`). It compares a server's BIOS settings (Redfish `Bios` attributes, or a recorded walk through
BIOS setup on boards without them, like the X9) with a profile and proposes the difference as a plan through
`AgentHost.open_proposal`; only an admin can approve it. An approved Redfish plan is written to the BMC's pending
settings (the reset stays a separate approved action); an X9 plan is a checklist a person follows. Plans and
records are kept in `/var/lib/kvm/agent/bios.json`.

`thermal_tuning.py` is fan tuning (`docs/FANS.md`, "Tuning", `/hub/api/thermal`). It reads the BMC sidecar's
rule-based suggestion (`GET /thermal-tuning` on loopback, `KVM_BMC_SIDECAR_URL`), puts it up for an admin's
approval through `AgentHost.open_proposal` (kind `thermal`), applies an approved plan through the sidecar's
`/thermal-policy`, checks the temperatures after 30 min and reverts a slower-fan change that let a sensor reach
its limit. Off by default; plans are kept in `/var/lib/kvm/agent/thermal-tuning.json`.

Tests: `make test-bios-optimize` (fake Redfish BIOS, plans, approval, the API), `make test-thermal-tuning` (the suggestion rules, plans, approval, check and revert against a real sidecar on loopback, the API), `make test-recovery` (the playbook with a fake BMC, health check and clock), `make test-routine` (the sweep and the clear, then end to end: the timer's command, the Hub API, an admin's approval and the fake X9), `make test-hub-gateway` (fake X9, stub console sign-in, fake Anthropic client and a fake
OpenAI-compatible server) and `tests/hub_ui.test.cjs`, `tests/servers_ui.test.cjs` in `make test-frontend`.
