# Remote capture node

The Raspberry Pi 3B+ can publish HDMI capture to a hub instead of running
MediaMTX locally. On the 3B+, run `sudo scripts/install_capture_node.sh`, set
`KVM_RTSP_PUBLISH_URL=rtsp://<hub-private-address>:8554/hdmi` in
`/etc/kvm/capture-node.env`, then run
`sudo systemctl enable --now kvm-capture-node`.

On the hub, copy `config/capture-hub.env.example` to
`/etc/kvm/capture-hub.env`, then restart `kvm-stream` and enable
`kvm-remote-snapshot`. This selects `config/mediamtx-remote.yml`, which accepts
RTSP/TCP publishers on port 8554 without launching local capture. Restrict
that port to the capture node on a private network; this receiver configuration
does not authenticate publishers.

The node writes its own heartbeat and snapshot locally. The hub's
`kvm-remote-snapshot` process independently reads the incoming RTSP stream and
writes `/run/kvm/last_frame.jpg` and `/run/kvm/last_frame`, which the existing
snapshot and health APIs read. A stalled or disconnected stream stops updating
the hub heartbeat. Verify the receiver and node with an actual capture device
before using health status as evidence.

Set `CAPTURE_NODE=1` in `/etc/kvm/monitor.conf` and enable `kvm-monitor` to
receive a capture-node alert when the incoming frames go stale, regardless of
target power state. Configure a webhook or email channel there for delivery.
