#!/usr/bin/env bash
set -u

RTSP_URL="${KVM_REMOTE_SNAPSHOT_URL:-rtsp://127.0.0.1:8554/hdmi}"
FRAME_HEARTBEAT="${KVM_FRAME_HEARTBEAT:-/run/kvm/last_frame}"
FRAME_SNAPSHOT="${KVM_FRAME_SNAPSHOT:-/run/kvm/last_frame.jpg}"
command -v ffmpeg >/dev/null || { echo "ffmpeg is not installed" >&2; exit 1; }
mkdir -p "$(dirname "$FRAME_HEARTBEAT")" "$(dirname "$FRAME_SNAPSHOT")"
rm -f "$FRAME_HEARTBEAT" "$FRAME_SNAPSHOT"

child=""
cleanup() {
    if [[ -n "$child" ]] && kill -0 "$child" 2>/dev/null; then
        kill -TERM "$child" 2>/dev/null || true
        wait "$child" 2>/dev/null || true
    fi
}
trap cleanup EXIT
trap 'exit 0' INT TERM

while true; do
    ffmpeg -nostdin -hide_banner -loglevel warning -rtsp_transport tcp \
        -i "$RTSP_URL" -vf fps=1 -c:v mjpeg -q:v 5 \
        -f image2 -update 1 -atomic_writing 1 "$FRAME_SNAPSHOT" &
    child=$!
    while kill -0 "$child" 2>/dev/null; do
        if [[ -f "$FRAME_SNAPSHOT" && ( ! -f "$FRAME_HEARTBEAT" || "$FRAME_SNAPSHOT" -nt "$FRAME_HEARTBEAT" ) ]]; then
            touch "$FRAME_HEARTBEAT"
        fi
        sleep 1
    done
    wait "$child" 2>/dev/null || true
    child=""
    rm -f "$FRAME_HEARTBEAT"
    sleep 2
done
