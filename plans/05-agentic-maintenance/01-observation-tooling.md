# Agent — Observation Channels & Tool Surface

## Problem

The agent must see and act through the same OOB paths as a human. Those paths are currently human-UI-shaped (browser events, buttons). Expose a stable **tool API** and **observation bus** the agent runtime can consume without driving the DOM.

## Observation bus

| Channel | Source | Rate / trigger |
|---|---|---|
| Video frame | `/run/kvm/last_frame.jpg` via ffmpeg tee (see API catalog) — **not** a second V4L2 open | 1 fps classify |
| HID-less screen text | Optional OCR on frame | On classify miss |
| BMC sensors / SEL | Feature 2 telemetry WS | 2–5s |
| Power state | GPIO LED and/or BMC | On change |
| Serial console ring buffer | SOL proxy | Continuous |
| SMART / inventory | Utility image report | On inventory boot |
| Audit tail | Feature 4 JSONL | For context |

New endpoint: `GET /api/agent/snapshot` → bundled JSON + latest JPEG (auth: agent service role).

## Tool surface (RPC)

Implement as `POST /api/agent/tools/:name` with schema validation (or MCP-style JSON tools internally).

| Tool | Maps to | Risk |
|---|---|---|
| `hid_keys` / `hid_mouse` | WS **`/control`** (or HTTP tool wrapping same HID writers) | Low |
| `power` / `reset` | `/api/power` (JSON body), `/api/reset` | Medium |
| `cmos_clear` | `/api/auth/confirm` + `/api/cmos-clear` | **High** — human approval |
| `boot_select` | `POST /api/boot/select` | Medium |
| `mount_media` | `/api/mount_file` (+ `/api/files`) | Medium |
| `bmc_events` / `sensors` | Feature 2 read APIs | Low |
| `sanitize_drive` | Stretch / wipe image | **High** — approval |
| `reinstall_os` | iSCSI/PXE install | **High** — approval |

Human UI and agent share the same backend handlers so audit + auth stay consistent.

## Agent runtime placement

- Prefer a Python sidecar `kvm-agent` on the Pi (rich ML ecosystem) calling local HTTP tools
- Keep C++ `kvm-web` authoritative for hardware side effects

## Acceptance

- Agent can power-cycle and type BIOS keys without opening a browser
- Snapshot bundle sufficient to reproduce a diagnosis offline in logs
