# BMC — Telemetry, Event Logs & Console

## Problem

Diagnosis today is “watch the HDMI stream.” BMC sensors and SEL provide hardware ground truth (thermal, PSU, fans) even when the OS is dead. Serial console survives when graphics do not.

## Approach

### Telemetry

- Poll Redfish `Chassis` / `Thermal` / `Power` (or IPMI SDR) every 2–5s while dashboard is open; slower when idle
- Normalize to:

```json
{
  "sensors": [
    {"id": "inlet_temp", "unit": "C", "value": 24.5, "status": "ok"},
    {"id": "fan1", "unit": "rpm", "value": 4200, "status": "ok"}
  ],
  "ts": "..."
}
```

- WebSocket or SSE push to UI (`/ws/telemetry`) — separate from HID WebSocket **`/control`** (prototype path in `main.cpp`; not `/ws`)

### Event logs

- `GET /api/bmc/events?since=` — SEL / Redfish LogServices
- Persist a rolling local copy under `/var/lib/kvm/audit/bmc-events.jsonl` for agent context offline

### Serial / virtual console

1. **SOL / Redfish serial:** terminal in browser (xterm.js) over WS proxy
2. **BMC KVM/virtual console:** vendor-specific; treat as stretch — document HTML5 vs Java viewers; where HTML5 exists, iframe or deep-link with SSO token; where not, mark “open vendor console” with copied session URL

### HDMI failure fallback UX

- Server exposes stall via `GET /api/video/health` (`last_frame_age_s` from ffmpeg tee mtime); UI banners when stale
- Stream process watchdog remains in `stream_loop.sh` (server-side restart) — complementary, not a UI signal by itself
- Banner: “Video capture stalled — open BMC console”
- Agent should automatically weight BMC serial + sensors higher when frames are stale

### Acceptance

- Live sensor panel updates without refreshing the page
- SEL entries visible and filterable
- Engineer can type on serial console and see output
- Documented procedure when only BMC console works
