# Video frame health

The FFmpeg watchdog updates `/run/kvm/last_frame` only when its observed frame count increases. `GET /api/video/health` reads that timestamp and returns `ok` plus `last_frame_age_s`; a missing heartbeat returns `null` age. Frames older than 2.5 seconds are stale. The endpoint uses the existing session authentication gate.

The stream script removes the prior heartbeat at startup, so a restarted publisher cannot appear healthy from an old capture. Both processes can use `KVM_FRAME_HEARTBEAT` to override the path in a test environment. This is a stream freshness signal, not proof that the target display contains useful video. The agent snapshot endpoint and still-image tee remain separate work.
