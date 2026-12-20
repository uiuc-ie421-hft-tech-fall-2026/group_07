# Video frame health

The FFmpeg watchdog updates `/run/kvm/last_frame` only when its observed frame count increases. `GET /api/video/health` reads that timestamp and returns the compatibility fields `ok` plus `last_frame_age_s`; a missing heartbeat returns `null` age. Frames older than 2.5 seconds are stale. The endpoint uses the existing session authentication gate. The same health object is nested as `video_health` in `GET /api/agent/observation`.

The response separates three facts that were previously easy to conflate:

| Fact | Source of information | Meaning |
|---|---|---|
| `hardware.capture_device` | Names matching `video[0-9]` in the hub's local device directory | A local capture device was observed. This boolean says nothing about remote capture or whether frames are arriving. It appears in `/api/agent/observation`, not in the standalone health object. |
| `video_health.capture_mode` | `KVM_CAPTURE_MODE` in the web process environment, otherwise that key in `/etc/kvm/capture-hub.env` | The operator-configured capture pipeline: `local`, `remote` or `webcam`. It is configuration, not proof that the pipeline is running. `capture_mode_state` is `configured` for those three values, `missing` when no setting is available, or `invalid` for any other value; both failure states report mode `unknown` rather than guessing the stream script's default. |
| `video_health.last_frame_age_s` / `video_health.frame_freshness` | Modification time of the heartbeat file, updated only after a complete frame | Stream freshness independent of the local device probe and configured mode: `fresh` at 2.5 seconds or newer, `stale` when older, `missing` when no regular heartbeat file exists, and `unknown` when a file exists but its age cannot be trusted. `ok` remains the boolean form of `frame_freshness == "fresh"`. |

Fixture examples, trimmed to the fields being distinguished:

```json
{"hardware":{"capture_device":false},"video_health":{"ok":true,"last_frame_age_s":0.4,"capture_mode":"remote","capture_mode_state":"configured","frame_freshness":"fresh"}}
```

```json
{"hardware":{"capture_device":true},"video_health":{"ok":false,"last_frame_age_s":8.0,"capture_mode":"local","capture_mode_state":"configured","frame_freshness":"stale"}}
```

```json
{"hardware":{"capture_device":false},"video_health":{"ok":false,"last_frame_age_s":null,"capture_mode":"unknown","capture_mode_state":"missing","frame_freshness":"missing"}}
```

A remote capture can therefore be healthy with no local video device, while a local capture device with no completed frames remains distinct from a stale heartbeat. Webcam mode uses separate room-camera frame files, so the server-console heartbeat normally remains missing in that mode.

The stream script removes the prior heartbeat at startup, so a restarted publisher cannot appear healthy from an old capture. Both processes can use `KVM_FRAME_HEARTBEAT` to override the path in a test environment. `KVM_CAPTURE_HUB_ENV` similarly points the web process at a fixture copy of `capture-hub.env`, and `KVM_DEV_ROOT` points the local probe at a fixture device directory; production reads `/etc/kvm/capture-hub.env` and `/dev` directly. This is a stream freshness signal, not proof that the target display contains useful video.

The compatibility behavior is additive: `ok` is still a boolean, `last_frame_age_s` is still a number or `null`, and `hardware.capture_device` is still a boolean. Older JSON clients can parse the payload unchanged and ignore `capture_mode`, `capture_mode_state` and `frame_freshness`.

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
