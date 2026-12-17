# Agentic Maintenance — Implementation Guide

## Goal

Supervised agent sidecar that observes (frames, BMC, power) and acts through the same APIs as humans. Default policy: **triage → quick test → remediate** (see Feature 11 for triage detail). This guide covers runtime, tools, playbooks, and wiring.

## Process layout

```
kvm-agent (Python, venv)
  ├── observers/   video_snap, telemetry, sel, serial_tail
  ├── classify/    local heuristics + optional remote VLM
  ├── triage/      hypothesis engine (Feature 11)
  ├── tools/       HTTP clients to kvm-web APIs
  ├── playbooks/   YAML loader + executor
  ├── supervise/   approval wait
  └── main.py      state machine
```

systemd: `kvm-agent.service` after `kvm-web`, `kvm-bmc`.

## State machine

```
IDLE → OBSERVE → TRIAGE → (await human?) → TEST → TRIAGE
                 ↓
            REMEDIATE ↔ WAIT_APPROVAL
                 ↓
              VERIFY → DONE | ESCALATE
```

Human **Take over** → `IDLE` (cancel playbook).

## Tool adapter rules

Every tool:

1. Calls existing REST (no raw GPIO from agent)
2. Passes agent service user for audit (`user=agent`)
3. Declares `risk: low|medium|high`
4. High → must have `approval_id` granted

Tool list: see `01-observation-tooling.md`.

## Video observation

- `GET /api/agent/snapshot` reads **`/run/kvm/last_frame.jpg`** produced by ffmpeg tee in `kvm-stream` (atomic rename). **Never** open a second V4L2 capture on `/dev/video0`.
- Stale file (&gt;3s) → 503 `video_stale`
- Rate limit classify to ≤1 fps
- Do not scrape MediaMTX from the browser for agent logic

## Classification MVP

1. OCR (tesseract) keywords: `BIOS`, `PXE`, `GRUB`, `Kernel panic`, `Blue Screen`, `No Signal`
2. Label enum from Feature 5.02
3. If unknown and uplink up → remote multimodal API with redacted prompt + JPEG
4. Store classifications in session log

## Playbook executor

```python
impact = plan_impact(playbook.steps)  # from every step and its arguments, never a label (kvm-mcp server.py)
for step in playbook.steps:
    if impact["destructive"] and not approved: wait_approval()
    result = run_tool(step)
    if step.wait: wait_until(expect, timeout) or fail→escalate
```

Playbooks directory `/etc/kvm/playbooks/*.yaml` — version in git under `agent/playbooks/`.

## APIs for GUI

| Path | Role |
|---|---|
| `GET /api/agent/session` | current state, triage, step |
| `POST /api/agent/start` | begin observe/triage on machine |
| `POST /api/agent/tests/:id/run` | run suggested test |
| `POST /api/agent/approvals/:id` | `{decide: allow|deny}` |
| `POST /api/agent/takeover` | cancel |
| `WS /ws/agent` | push updates |

## Safety defaults (`agent.conf`)

```
AUTO_REMEDIATE_AFTER_TRIAGE=0   # off until triage gate; never skip triage by default
AUTO_DESTRUCTIVE=0
MAX_STEPS=20
MAX_SESSION_S=1800
REMOTE_VLM=0                    # stretch; heuristics first (MVP)
```

## Stream tee (prerequisite for snapshot)

Edit `scripts/start_stream.sh` / ffmpeg args to periodically write `/run/kvm/last_frame.jpg` (e.g. `fps=1` branch + atomic rename). Document in script comments. Without this, do not ship agent classify.

## Implementation order

1. ffmpeg tee + `/api/video/health` + `/api/agent/snapshot`
2. Session stub UI / TriageCard shell
3. Tools: power (JSON), boot_select, hid via `/control` writers
4. Heuristic classifier (OCR/rules) — remote VLM stretch
5. Triage engine (Feature 11)
6. One playbook: boot alpine after grub-class fail
7. Approval + CMOS gated
8. Eval harness

## Eval harness

Script injects fault class label; records agent hypothesis@t0, tests run, success, ttr. Output CSV for report.

## Dependencies on other features

| Need | Feature |
|---|---|
| Auth service user | 4 |
| boot_select | 1 |
| sensors/SEL | 2 |
| cmos/reset | 3 |
| Triage policy | 11 |
| UI | 13 |
