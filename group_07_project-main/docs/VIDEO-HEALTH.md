# Video frame health

The FFmpeg watchdog updates `/run/kvm/last_frame` only when its observed frame count increases. `GET /api/video/health` reads that timestamp and returns `ok` plus `last_frame_age_s`; a missing heartbeat returns `null` age. Frames older than 2.5 seconds are stale. The endpoint uses the existing session authentication gate.

The stream script removes the prior heartbeat at startup, so a restarted publisher cannot appear healthy from an old capture. Both processes can use `KVM_FRAME_HEARTBEAT` to override the path in a test environment. This is a stream freshness signal, not proof that the target display contains useful video.

The same FFmpeg capture splits frames into the RTSP stream and one JPEG per second at `/run/kvm/last_frame.jpg`. The image muxer atomically replaces the file after each complete frame. Authenticated `GET /api/agent/snapshot` serves it with `Cache-Control: no-store`; it returns 503 when missing, empty, or older than three seconds. `KVM_FRAME_SNAPSHOT` overrides the path in both processes for tests. This endpoint is a read-only input for agent observation. The hub's screen reader (`read_screen`, docs/SCREEN-READING.md) reads the same file directly for a server marked `capture = 1`.

## Stalled remote publisher timeline (VID04)

`tests/test_video_snapshot.py` → `SnapshotLoopTest` exercises `scripts/remote_snapshot_loop.sh`
with a stand-in producer, so the timeline below is pinned offline rather than asserted:

1. **startup** — no heartbeat file and no snapshot exist; readers answer 503 (no evidence at all).
2. **complete frame A** — the snapshot appears atomically (temp file + rename, the way
   `ffmpeg -atomic_writing` writes) and the heartbeat appears with it; both carry the same moment.
3. **truncated frame B** — a frame the producer cannot finish decoding yields no output at all:
   the snapshot still serves A byte-for-byte, the heartbeat timestamp does not move, and no
   partial file is ever visible at the snapshot path.
4. **stall** — while no new frame completes, the heartbeat simply stops advancing; readers
   (the snapshot route, the video-health aggregate, and through it the monitor's single
   `video_stale` alert) cross their freshness windows on the heartbeat's last moment, not on
   wall-clock guesses, so exactly one stale transition occurs and it clears once, on recovery.
5. **valid frame C** — snapshot digest and heartbeat advance together; the stale alert clears.
6. **producer exit** — the loop removes the heartbeat, so readers stop serving immediately even
   though the last image stays on disk (freshness is the heartbeat's job); the loop then restarts
   the producer after its backoff.
7. **shutdown** — terminating the loop kills the child writer: no ffmpeg process survives.

Measuring the resulting stale interval against the real hardware timing budget (T6) remains a
manual acceptance step; the offline fixture proves ordering and exclusivity, not real-time latency.

## Console picker and fallback behavior (VID02)

`web/capture_eligibility.js` holds the single pure eligibility function; the picker in
`web/app.js`, the overview badge in `web/overview.js` and the alerts in
`web/console_status.js` all read capture availability through it. The local device probe
(`hardware.capture_device`) is never treated as proof that capture is absent: in remote mode
there is no local device by design, and in webcam mode the pipeline is the room camera, never
server capture. Across the five states:

- **fresh** — frames arriving: capture stays selectable, the stage reports the connection.
- **stale** — frames arrived but are old: capture stays selectable; freshness is the heartbeat's
  own answer and outranks the device probe even in local mode.
- **recovering** — a configured pipeline (local or remote) with no trustworthy heartbeat yet:
  capture stays selectable because the pipeline may be starting; the stage blames the pipeline
  ("has not written a frame"), never a missing camera.
- **unavailable** — nothing configured, an invalid mode, a webcam-only pipeline, or local mode
  with no device (the one case where the probe is evidence): the picker drops the hub-capture
  choice and the stage says why. With several BMCs and no default the picker asks for a server
  instead of calling BMC video unavailable.
- **unknown** — video health not read yet (startup): capture is not ruled out, stays selectable
  while evidence arrives.

Explicit server selection is preserved throughout: a `#console=<server>` choice is never
rewritten by capture evidence, and a target the capture hardware is not cabled to (the rack
layout's machine mapping) still gets no capture video or HID — eligibility answers whether the
pipeline exists, the mapping answers which machine it shows. HID input remains refused for any
target other than the mapped machine. A backend older than VID01 carries neither capture_mode
nor frame_freshness; eligibility then reads the legacy shape exactly the way the old client did,
except that arrived frames still outrank the probe.
