# Remote capture node

The Raspberry Pi 3B+ can publish HDMI capture to a hub instead of running
MediaMTX locally. On the 3B+, run `sudo scripts/install_capture_node.sh`, set
`KVM_RTSP_PUBLISH_URL=rtsp://<hub-private-address>:8554/hdmi` in
`/etc/kvm/capture-node.env`, then run
`sudo systemctl enable --now kvm-capture-node`.

On the hub, copy `config/capture-hub.env.example` to
`/etc/kvm/capture-hub.env`, set `KVM_CAPTURE_NODE_IP` in it to the address the
capture node connects from, then restart `kvm-stream` and enable
`kvm-remote-snapshot`. This selects `config/mediamtx-remote.yml`, which accepts
RTSP/TCP publishers on port 8554 without launching local capture.

The receiver checks addresses, not passwords:

- Only the hub itself can read the stream from MediaMTX: the snapshot service,
  and Caddy for signed-in browsers. A reader from any other address is refused.
- Only entries in the publisher allowlist may publish. `KVM_CAPTURE_NODE_IP`
  is that list: one address, or comma-separated addresses and ranges such as
  `192.168.50.2,10.0.0.0/24`. A host name is not accepted.
- Remote mode requires that list. If it is missing, whitespace-only or
  malformed, `start_stream.sh` refuses before launching MediaMTX, so port 8554
  is never opened to every publisher. The reason is in the `kvm-stream`
  journal.

**Migration from warning-only releases.** Populate `KVM_CAPTURE_NODE_IP` in
`/etc/kvm/capture-hub.env` before restarting `kvm-stream` or activating a
release containing this change. Without that prerequisite the remote receiver
does not start at all; earlier releases started it with a warning and left
publishing open. `KVM_CAPTURE_NODE_IP` is the documented setting. An existing
explicit `MTX_PATHS_HDMI_PUBLISHIPS` override remains valid only as a fallback
when the documented setting is empty or whitespace-only, must pass the same
validation, and should be migrated; when both are set, `KVM_CAPTURE_NODE_IP` wins.

The stream is not encrypted, and an address is weak proof of who is sending on a
shared network, so still keep port 8554 on a private link to the capture node.

The node writes its own heartbeat and snapshot locally. The hub's
`kvm-remote-snapshot` process independently reads the incoming RTSP stream and
writes `/run/kvm/last_frame.jpg` and `/run/kvm/last_frame`, which the existing
snapshot and health APIs read. A stalled or disconnected stream stops updating
the hub heartbeat. Verify the receiver and node with an actual capture device
before using health status as evidence.

Set `CAPTURE_NODE=1` in `/etc/kvm/monitor.conf` and enable `kvm-monitor` to
receive a capture-node alert when the incoming frames go stale, regardless of
target power state. Configure a webhook or email channel there for delivery.

## USB webcam attached to the hub

For an ordinary USB camera, set `KVM_CAPTURE_MODE=webcam` in
`/etc/kvm/capture-hub.env` and select its capture device with `KVM_VIDEO_DEVICE`
(prefer a stable `/dev/v4l/by-id/` path). During an authorized change window,
restart `kvm-stream` to apply the configuration. Webcam mode uses the separate
`webcam` stream and runtime frame files under `/run/kvm/webcam_frame*`.

Open **Hub → View camera** in a signed-in browser. The server console's `hdmi`
stream is unavailable in this mode. The separate webcam frame files keep room
imagery out of server screen observations, and signed HDMI player URLs cannot
authorize the webcam reader. Restore the previous capture configuration before
returning to a server HDMI capture device or rolling back to a release without
webcam mode.

### Webcam microphone and audio history

Set `KVM_AUDIO_DEVICE` in the webcam-mode environment file to the USB camera's
stable ALSA capture device, for example `plughw:CARD=webcam,DEV=0`. Set the native
`KVM_AUDIO_SAMPLE_RATE` and `KVM_AUDIO_CHANNELS` if they differ from 16000 and 2.
Leave the device option unset for video only. The webcam publishes Opus audio
alongside video; unmute the browser player to hear it. If microphone startup
fails, the camera falls back to video only until the stream is restarted or the
camera is reattached. Server-console capture never opens this microphone.

The Camera section of the Hub page displays volume (RMS and peak dBFS) and a
0–8 kHz spectrogram over the previous five minutes. An audio-only local reader
computes one measurement per second, then discards the PCM. Its bounded JSON
history lives under `/run/kvm/` and is accessible to signed-in Hub sessions only.
Missing samples leave gaps. The level is relative to digital full scale, so an
acoustic dB SPL reading would require separate microphone calibration. Grafana
installation and dashboard integration are deferred.
