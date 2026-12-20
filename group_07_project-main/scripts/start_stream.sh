#!/bin/bash

# Stop the script if any command fails
set -e

# 1. Get the true Project Root (Go up one level from scripts/)
PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# Print nothing when every comma-separated entry is an IP address or CIDR range MediaMTX can
# parse. Print the first problem otherwise. Python's ipaddress matches Go's syntax closely here:
# no host names, zones, dotted netmasks, empty entries, or prefix lengths outside the address family.
publisher_list_error() {
    python3 - "$1" <<'PY'
import ipaddress
import sys

for entry in sys.argv[1].split(","):
    problem = None
    if not entry:
        problem = "empty entry in comma-separated list"
    elif "%" in entry:
        problem = f"invalid IP/CIDR {entry!r}"
    else:
        address, slash, bits = entry.partition("/")
        try:
            parsed = ipaddress.ip_address(address)
            if slash and (not bits.isascii() or not bits.isdecimal() or int(bits) > parsed.max_prefixlen):
                problem = f"invalid IP/CIDR {entry!r}"
        except ValueError:
            problem = f"invalid IP/CIDR {entry!r}"
    if problem:
        print(problem)
        raise SystemExit(1)
PY
}

echo "----------------------------------------"

if [[ "${KVM_CAPTURE_MODE:-local}" == "remote" ]]; then
    echo "Remote capture mode: starting hub receiver"
    # mediamtx-remote.yml lets only this hub read the stream. Remote publishing must fail closed:
    # without an explicit, parseable allowlist MediaMTX would accept every host that can reach 8554.
    publishers="${KVM_CAPTURE_NODE_IP:-}"
    publishers="${publishers//[[:space:]]/}"
    publisher_source="KVM_CAPTURE_NODE_IP"
    if [[ -z "$publishers" && -n "${MTX_PATHS_HDMI_PUBLISHIPS:-}" ]]; then
        # Compatibility for an installation that already made the MediaMTX override explicit.
        # Unlike the documented setting, this override is passed exactly as MediaMTX would receive it.
        # The documented setting above wins whenever both are present.
        publishers="${MTX_PATHS_HDMI_PUBLISHIPS}"
        publisher_source="MTX_PATHS_HDMI_PUBLISHIPS"
    fi
    if [[ -z "$publishers" ]]; then
        echo "ERROR: remote capture requires a publisher allowlist." \
             "Set KVM_CAPTURE_NODE_IP in /etc/kvm/capture-hub.env before upgrading or restarting;" \
             "refusing to open port 8554 to every publisher." >&2
        exit 1
    fi
    if ! publisher_error=$(publisher_list_error "$publishers"); then
        echo "ERROR: $publisher_source must be a comma-separated list of IP addresses or CIDR ranges" \
             "(${publisher_error:-validation failed}); refusing to start the remote receiver." >&2
        exit 1
    fi
    echo "Only $publishers may publish the console video ($publisher_source)"
    export MTX_PATHS_HDMI_PUBLISHIPS="$publishers"
    exec "$PROJECT_ROOT/bin/mediamtx" "$PROJECT_ROOT/config/mediamtx-remote.yml"
fi

if [[ "${KVM_CAPTURE_MODE:-local}" == "webcam" ]]; then
    echo "Webcam mode: starting the separate hub camera stream"
    # The rolling microphone history belongs only to the current webcam session.
    rm -f "${KVM_WEBCAM_AUDIO_HISTORY:-/run/kvm/webcam_audio.json}"
    # A physical webcam may show the room. Retire any old console frames and
    # keep its new frames out of the server-console and agent snapshot APIs.
    rm -f -- "${KVM_FRAME_HEARTBEAT:-/run/kvm/last_frame}" \
        "${KVM_FRAME_SNAPSHOT:-/run/kvm/last_frame.jpg}"
    export KVM_FRAME_HEARTBEAT=/run/kvm/webcam_frame
    export KVM_FRAME_SNAPSHOT=/run/kvm/webcam_frame.jpg
    export KVM_RTSP_PUBLISH_URL=rtsp://127.0.0.1:8554/webcam
    exec "$PROJECT_ROOT/bin/mediamtx" "$PROJECT_ROOT/config/mediamtx-webcam.yml"
fi

if [[ "${KVM_CAPTURE_MODE:-local}" != "local" ]]; then
    echo "KVM_CAPTURE_MODE must be local, remote or webcam" >&2
    exit 1
fi
echo "Starting HDMI-CSI Bridge & Streaming Setup"
echo "Project Root: $PROJECT_ROOT"
echo "----------------------------------------"

# 2. Initialize the CSI Bridge
echo "[1/2] Initializing HDMI-CSI Bridge..."

if [ -f "$PROJECT_ROOT/scripts/init_csi.sh" ]; then
    sudo "$PROJECT_ROOT/scripts/init_csi.sh" "$PROJECT_ROOT/config/edid.txt" || echo "WARNING: Bridge init failed, but continuing..."
else
    echo "Error: $PROJECT_ROOT/scripts/init_csi.sh not found!"
    exit 1
fi

# 3. Start MediaMTX with proper signal handling
echo "[2/2] Starting MediaMTX..."

if [ -f "$PROJECT_ROOT/bin/mediamtx" ]; then
    echo "Binary found. Launching..."
    
    # Trap SIGINT and SIGTERM to ensure clean shutdown
    trap 'echo "Shutting down..."; kill -TERM $MEDIAMTX_PID 2>/dev/null; exit' INT TERM
    
    # Start mediamtx in background so we can handle signals
    "$PROJECT_ROOT/bin/mediamtx" "$PROJECT_ROOT/config/mediamtx.yml" &
    MEDIAMTX_PID=$!
    
    # Wait for mediamtx to exit
    wait $MEDIAMTX_PID
else
    echo "Error: mediamtx binary not found in $PROJECT_ROOT/bin!"
    exit 1
fi
