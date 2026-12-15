# Remote capture node

The Raspberry Pi 3B+ can publish HDMI capture to a hub instead of running
MediaMTX locally. On the 3B+, run `sudo scripts/install_capture_node.sh`, set
`KVM_RTSP_PUBLISH_URL=rtsp://<hub-private-address>:8554/hdmi` in
`/etc/kvm/capture-node.env`, then run
`sudo systemctl enable --now kvm-capture-node`.

The hub must accept RTSP/TCP from the capture node and must not also run the
local `runOnInit` publisher for the `hdmi` path. The checked-in MediaMTX config
listens only on loopback and still starts local capture, so configure the hub
receiver before enabling this unit. Keep the RTSP listener on a private link;
the checked-in configuration does not authenticate publishers.

The node writes its frame heartbeat and snapshot locally. Hub-side health and
snapshot endpoints still read the hub's local files, so they do not yet report
the remote stream correctly. Verify the hub receiver and node with an actual
capture device before using health status as evidence.
