#!/bin/bash

# Stop the script if any command fails
set -e

# 1. Get the true Project Root (Go up one level from scripts/)
PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

echo "----------------------------------------"

if [[ "${KVM_CAPTURE_MODE:-local}" == "remote" ]]; then
    echo "Remote capture mode: starting hub receiver"
    # mediamtx-remote.yml lets only this hub read the stream. Who may publish it comes from
    # /etc/kvm/capture-hub.env, handed to MediaMTX as its override for the hdmi path's publishIPs.
    publishers="${KVM_CAPTURE_NODE_IP:-}"
    publishers="${publishers//[[:space:]]/}"
    if [[ -n "$publishers" ]]; then
        echo "Only $publishers may publish the console video (KVM_CAPTURE_NODE_IP)"
        export MTX_PATHS_HDMI_PUBLISHIPS="$publishers"
    elif [[ -z "${MTX_PATHS_HDMI_PUBLISHIPS:-}" ]]; then
        echo "WARNING: KVM_CAPTURE_NODE_IP is not set in /etc/kvm/capture-hub.env:" \
             "any host that can reach port 8554 can publish the console video" >&2
    fi
    exec "$PROJECT_ROOT/bin/mediamtx" "$PROJECT_ROOT/config/mediamtx-remote.yml"
fi

if [[ "${KVM_CAPTURE_MODE:-local}" != "local" ]]; then
    echo "KVM_CAPTURE_MODE must be local or remote" >&2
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
