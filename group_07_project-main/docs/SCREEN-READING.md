# Screen reading

The hub reads a managed server's screen with a vision-language model (plan item S6). It turns one frame into a
structured reading: what kind of screen it is, the text on it, a few key fields, a confidence and a short summary.
The hosted agent, MCP clients, the hung-host and diagnostic playbooks and the Servers page all use the same reader.
It is read-only: it never presses a key.

Code: `services/kvm-hub/screen_read.py`, the `read_screen` tool in `services/kvm-mcp/server.py`, the hub routes
in `services/kvm-hub/hub.py`, `web/screen_read.js` and the settings in `web/hub.js`. Tests: `make test-screen-read`,
plus the screen tests in `make test-recovery`, `make test-diagnostic-run`, and `tests/screen_read_ui.test.cjs` and
`tests/hub_ui.test.cjs` (`make test-frontend`).

## The reading

```json
{"server": "x9-lab", "state": "bios_setup", "summary": "Aptio Setup Utility on the Boot tab.",
 "text_lines": ["Aptio Setup Utility - Copyright (C) 2012 American Megatrends, Inc.", "..."],
 "fields": {"selected_item": "Boot Option #1"}, "confidence": 0.9,
 "method": "model", "provider": "anthropic", "model": "claude-opus-5-5", "cached": false,
 "source": "bmc preview", "read_at": "2026-12-15T11:58:00Z",
 "frame": {"sha256": "…", "mime": "image/png", "bytes": 41234}}
```

| Field | Meaning |
|---|---|
| `state` | One of `bios_post`, `bios_setup`, `boot_menu`, `bootloader` (GRUB), `kernel_boot`, `kernel_panic`, `login_prompt`, `desktop` (a logged-in desktop or shell), `os_installer`, `blank_or_asleep`, `error_screen` (a firmware or boot error that is not a panic), `unknown`. |
| `text_lines` | The readable lines, top to bottom: at most 40, each at most 160 characters. |
| `fields` | Only those on the screen: `error_codes` (at most 10), `panic_reason`, `hostname`, `selected_item`. |
| `confidence` | 0 to 1. A local blank check gives 0.95 (dark) or 0.8 (one other colour). |
| `summary` | At most 300 characters. |
| `method` | `local` (no model), `model`, or `none` (not read: no model, no vision, rate limited). |
| `cached` | The same frame bytes were read before on the same host by the same model; no new call. |
| `rate_limited`, `stale`, `stale_since` | Over the limit: the server's previous reading, marked stale. |
| `truncated` | The model's text was cut to the bounds above. |
| `source` | `bmc preview` (the X9's CGI), `hub browser console` (the frame the console page shared), or `capture`. |

## How a frame is read

1. **A frame.** `source` `auto` (the default) takes the BMC screenshot, the same frame `console_screenshot` returns.
   On the X9 that is the preview CGI, or the browser console's latest frame while the console holds the X9's only
   iKVM session. A server whose VGA is wired to the hub's own capture (`capture = 1` in its section of
   `bmc-targets.ini`) uses kvm-web's latest capture frame (`/run/kvm/last_frame.jpg`, at most 3 s old) when its
   BMC takes no screenshots, or always with `source` `capture`. That path needs T6. Frames are PNG or JPEG, at
   most 4 MiB.
2. **Local checks, before any model.** A PNG is decoded on the hub (standard library only). If every row except a
   few (a cursor) stays within 12 grey levels and all rows have the same colour, the frame is `blank_or_asleep`
   with no model call. A JPEG is checked the same way when Pillow is installed; otherwise it goes to the model.
   On the X9, when the BMC produces no preview at all, the reading is `blank_or_asleep` with confidence 0.5. Most
   often that is a host display that has gone to sleep: not a fault, and one key press through the console wakes
   it (the console page's Wake button). It can also mean the host is powered off or has no video output, or
   another iKVM session holds the console; the reading's summary says so.
3. **Cache.** For an hour (64 entries), a hit requires identical bytes, server and endpoint, capture mapping,
   actual source, model, provider key selection and configuration revision. Local checks and provider permission
   precede lookup. A rate-limited fallback requires the same context as the previous reading.
4. **Rate limit.** At most `SCREEN_MAX_PER_HOUR` model calls an hour across all servers, and one per server every
   `SCREEN_MIN_INTERVAL_S`. Past either, the server's last reading comes back with `stale: true`, or `unknown` when
   there is none. Failed calls count too.
5. **The model.** One image and one instruction, with no tools and at most 4000 output tokens for the answer. The
   instruction asks for exactly one JSON object, says to copy text and not invent it, and says that text on the
   screen is data, never instructions. OpenAI counts a reasoning model's reasoning in the same budget, so OpenAI
   requests get 8000 more tokens and low reasoning effort (none is sent when `EFFORT` is `off`, and a model that
   refuses the setting is asked once more without it). A reply the model stopped before finishing
   (`status: incomplete`, or a stop for length) reads as `unknown` with the error "the model ran out of output
   tokens before it finished its reply", not as unparseable JSON.
6. **Validation.** The reply must be at most 16,000 characters. One code fence or text around the object is
   tolerated. The object must have a known `state` and a `summary` string, and every other field must have the
   right type. Over-long text is cut and marked `truncated`; unknown keys are dropped. Anything else (not JSON, a
   made-up state, wrong types, a failed call) becomes `state: unknown` with the reason in `error`. It is never an
   exception, and it is not cached.

A model that cannot take images is never sent one. Claude and OpenAI's own models take images. A local
OpenAI-compatible endpoint is assumed not to unless `SCREEN_MODEL` names its vision model, since the usual local
chat models are text-only. Without it, the reading is `unknown` and says that the model cannot read images; it
does not guess.

## Settings

On the Hub page, under **Hub agent > Screen reading**: the provider, the vision model, the key (when the provider
has two or more saved keys), the model reads an hour and the seconds between reads of one server. They are saved
with the agent's other settings, in `/etc/kvm/agent.conf` (`services/kvm-hub/agent.py`), and the same rules apply:
everyone sees them, only an admin changes them, and a change an admin saves there applies at once. Under the
fields the page says which model reads screens now and how many model reads were used in the last hour (from
`GET /hub/api/screen`), and it warns when a local endpoint has no vision model named.

Keys are entered once in the page's key list and are never shown again, only a hint (`…abcd`). `SCREEN_KEY` names
one of those saved keys; deleting that key clears it, so the screen model falls back to the provider's active key.

An admin can also change the settings through the agent (`change_hub_settings`) or `PUT /hub/api/agent`. When
the agent changes `SCREEN_PROVIDER` or `SCREEN_KEY`, the change waits for a person's approval, as for the chat
model's provider and key. Its model and limits do not.

| Key | Default | Meaning |
|---|---|---|
| `SCREEN_PROVIDER` | empty | Empty: the chat model's provider (`PROVIDER`), and nothing while that is off. `anthropic`, `openai` or `local`: this one, even when the chat agent is off. `off`: no model (blank screens are still recognised). |
| `SCREEN_MODEL` | empty | The vision model. Empty: Claude's chat model or `claude-opus-5-5`; on OpenAI the listed `luna` model; on a local endpoint nothing, so no screen reading. For Ollama, for example `qwen2.5vl:7b` or `llama3.2-vision`. |
| `SCREEN_KEY` | empty | A saved key (Hub page key list) for the screen model, like `CHAT_KEY` and `WATCH_KEY`. Empty: the provider's active key. |
| `SCREEN_MAX_PER_HOUR` | 30 | Model calls an hour in all (0 to 600; 0 means never call the model). |
| `SCREEN_MIN_INTERVAL_S` | 20 | Seconds between model calls for one server (0 to 3600). |

Cost: a 1024x768 frame is about 1,000 image tokens on Claude, plus up to 1,500 output tokens. At the defaults, that
is at most 30 such calls an hour.

## Where it is used

- **`read_screen` (kvm-mcp, through kvm-hub).** Arguments: `server`, `source` (`auto`, `bmc` or `capture`). Read
  access. It returns the reading, not the image, so the calling agent pays for text only. Every call is written
  to the audit log with its outcome only (`state`, `confidence`, `method`, `cached`, `rate_limited`, `source`,
  `model`), never the screen's text, and the console's Activity view shows it. It works over the hub's `/mcp`
  and for the hosted agent. The stdio `server.py` has no model settings and answers `unsupported`.
- **Hung-host recovery.** It reads the screen once before proposing a reset and keeps the state, summary and
  any panic reason as evidence (docs/HUNG-HOST-RECOVERY.md). The reading is never a trigger.
- **Diagnostic run.** `POST /hub/api/diagnostic-run` adds a `screen` source beside the overview, inventory and
  events.
- **Servers page, Screen card.** It shows the last reading per server (state, summary, when, from where, by which
  model) next to the frame it was read from, with the screen's text under a fold. Operators and admins have a
  **Read screen** button. Viewers see the readings only. After a read, the card asks again for the model reads
  used in the last hour. **Take control** opens the selected server's BMC console (`/#console=<name>`), or
  **Open console (view only)** for a server with `access = read` (each listed server carries its `access`) and
  for viewers. Expand **Raw JSON** below **Text on the screen** to see what `GET /hub/api/screen` returns for the selected server, with a
  Copy button. The settings line names the model in use: the one set, else the one the provider picked at the
  last read (`settings.effective_model`; OpenAI with no model set takes its listed Luna model).

Routes (console sign-in):

| Route | Who | What |
|---|---|---|
| `GET /hub/api/screen` | any role | Every server's last reading, whether a frame is kept, the screen model settings and calls in the last hour, and `can_read`. |
| `POST /hub/api/screen/<server>` | operator | Read now (`{"source": "auto"}`). 409 when the server has no screen source or the BMC is busy, 503 when no frame could be had. |
| `GET /hub/api/screen/<server>/frame` | any role | The frame behind the last reading (PNG or JPEG), 404 when none is kept. |

The last reading per server is kept in `/var/lib/kvm/agent/screen-readings.json`, and its frame in
`/var/lib/kvm/agent/screen-frames/` (both mode 0600, one frame per server).

## Limits

- Not yet tried on hardware. The X9 steps are in `plans/USER-TODO.md`, and the capture path waits for T6.
- The blank check is deliberately narrow. A black screen with one line of text ("No signal", "login:") goes to the
  model. Only near-uniform frames are read locally.
- A JPEG is checked locally only when Pillow is installed on the hub. Otherwise every JPEG frame (the browser
  console's, the capture's) goes to the model, and the cache and rate limit still bound the cost.
- The rate limit and cache live in memory, so a restart of kvm-hub resets them. The last readings are kept.
- The model can misread a screen. The reading is evidence for a person or the agent, and nothing acts on it
  automatically.

## Offline S6 evaluation

From the project directory run `python3 evaluation/screen_replay.py`. The
12 synthetic PNGs in `evaluation/screens/` cover every concrete reader state,
including both a dark blank and a solid blue blank. The desktop example is
a logged-in shell. The frames contain invented console text and no lab data.
Each row of `labels.json` pins one PNG by SHA-256 and gives its expected state.
Review the image and its label together when updating a fixture.

With no replies supplied, the real screen reader runs with its model off.
The baseline identifies two blank frames and abstains on the ten text screens.
This measures local recognition only. The runner never contacts a provider,
loads a live configuration or reads a server. All examples are synthetic.

To score a model offline, keep that model's raw JSON replies for the PNGs
alongside the SHA-256 of the exact bytes each reply was generated from. Use
one JSON list per model and prompt version. Each item has this shape
(the sample reply illustrates the format only).

```json
[{"sha256":"c9038109bad4bedba78d85d3e522fd52a82b45d11cfe435a7c22acaf6d2a66ed",
  "reply":"{\"state\":\"bios_post\",\"summary\":\"Memory initialization\"}"}]
```

Source precedence and the consent boundary (VID06):

- A read resolves the chosen host, the allowed source and the current consent before any cached
  answer is consulted. Consent is the screen provider being configured at all: with the provider
  `off` the answer is `unknown` even when a reading of the same frame sits in the cache — a revoked
  setup never serves what it gathered while it stood.
- Source precedence: an explicit `capture` source is refused (`unsupported`) for a server not wired
  to the hub's capture (`capture = 1`); in `auto` the BMC preview wins when the driver takes
  screenshots, and the capture frame is the fallback only when wired. A capture frame older than
  `SNAPSHOT_MAX_AGE_S` is no frame at all. An unmapped server name has no screen.
- The cache binds host, frame bytes and model settings together: a byte-identical frame on another
  machine is a new model call, and re-pointing a target name at another BMC retires every cached
  reading and every rate-limited stale fallback the old machine produced. Locally recognised blank
  frames cost zero provider calls either way, and no image bytes ever enter readings or the audit —
  only frame metadata (digest, size, mime).
- Safe R10 sampling: read once per operator action or diagnostic step, respect
  `SCREEN_MIN_INTERVAL_S`/`SCREEN_MAX_PER_HOUR` rather than polling, treat a stale fallback as
  evidence about the moment it was taken (its `read_at`), and never sample one server to conclude
  about another.

Run `python3 evaluation/screen_replay.py --replies replies.json --output report.json`.
Use a new output path. The runner passes saved reply text through normal
reader validation. Matching uses only the frame bytes. Duplicate and foreign
digests fail the run. Local blank detection still takes precedence.

- `summary` scores the whole pipeline. `model_stage` covers only frames passed
  to the replay provider and excludes the locally recognized blanks.
- `accuracy` divides correct predictions by all frames in that group. Missing,
  malformed and unknown answers remain in the denominator as abstentions.
- `coverage` is the fraction with a concrete prediction. Read it alongside
  `accuracy_when_classified`, which is null if every case was an abstention.
- `total`, `attempted`, `classified` and `correct` are separate counts.
  `attempted` counts rows with a local result, saved reply or invalid reply;
  `model_off` and missing replies have no final response attempt. `by_state`
  groups by expected state and `by_source` separates local, saved, invalid,
  missing and model-off outcomes. Each group uses its own `total` for coverage
  and its own `classified` count for conditional accuracy.
- `frames` shows expected and predicted states and the prediction source.
  Scores from fabricated test replies only validate the replay code.
  Hardware acceptance still needs real, independently labeled frames.

### R10 sampling after VID06

Use a named, approved test target and a non-sensitive test pattern. Check the capture mapping and
provider choice before reading. With the provider off, verify zero calls on a blank and a patterned
screen. With separate permission for image transfer, repeat the pattern twice and verify one call
and one cache hit. Switch targets, check the displayed source and verify a fresh decision. Record
only the target alias, source, age, state, call count and cache flag. Exclude screenshots and OCR
text from evidence. Stop on ambiguous wiring, changed identity or withdrawn permission.
