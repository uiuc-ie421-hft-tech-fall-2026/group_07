#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ $EUID -ne 0 ]]; then
    echo "Run as root on the capture node" >&2
    exit 1
fi

apt-get update
apt-get install -y ffmpeg v4l-utils
install -d -m 0755 /opt/pikvm-capture/scripts /opt/pikvm-capture/config /etc/kvm
install -m 0755 "$ROOT/scripts/init_csi.sh" "$ROOT/scripts/stream_loop.sh" \
    "$ROOT/scripts/capture_node_start.sh" /opt/pikvm-capture/scripts/
install -m 0644 "$ROOT/config/edid.txt" /opt/pikvm-capture/config/edid.txt
if [[ ! -e /etc/kvm/capture-node.env ]]; then
    install -m 0600 "$ROOT/config/capture-node.env.example" /etc/kvm/capture-node.env
fi
install -m 0644 "$ROOT/system/capture-node/kvm-capture-node.service" /etc/systemd/system/
systemctl daemon-reload
echo "Set KVM_RTSP_PUBLISH_URL in /etc/kvm/capture-node.env, then enable kvm-capture-node.service."
