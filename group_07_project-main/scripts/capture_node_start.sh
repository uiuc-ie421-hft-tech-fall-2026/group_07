#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
: "${KVM_RTSP_PUBLISH_URL:?Set KVM_RTSP_PUBLISH_URL to the hub RTSP publish URL}"

"$ROOT/scripts/init_csi.sh" "$ROOT/config/edid.txt"
exec "$ROOT/scripts/stream_loop.sh"
