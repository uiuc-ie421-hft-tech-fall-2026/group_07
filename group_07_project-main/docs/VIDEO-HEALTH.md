# Video frame health

The FFmpeg watchdog updates `/run/kvm/last_frame` only when its observed frame count increases. `GET /api/video/health` reads that timestamp and returns `ok` plus `last_frame_age_s`; a missing heartbeat returns `null` age. Frames older than 2.5 seconds are stale. The endpoint uses the existing session authentication gate.

The stream script removes the prior heartbeat at startup, so a restarted publisher cannot appear healthy from an old capture. Both processes can use `KVM_FRAME_HEARTBEAT` to override the path in a test environment. This is a stream freshness signal, not proof that the target display contains useful video.

The same FFmpeg capture splits frames into the RTSP stream and one JPEG per second at `/run/kvm/last_frame.jpg`. The image muxer atomically replaces the file after each complete frame. Authenticated `GET /api/agent/snapshot` serves it with `Cache-Control: no-store`; it returns 503 when missing, empty, or older than three seconds. `KVM_FRAME_SNAPSHOT` overrides the path in both processes for tests. This endpoint is a read-only input for agent observation. The hub's screen reader (`read_screen`, docs/SCREEN-READING.md) reads the same file directly for a server marked `capture = 1`.
