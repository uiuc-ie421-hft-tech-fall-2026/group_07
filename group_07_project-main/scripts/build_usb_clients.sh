#!/usr/bin/env bash
# Rebuild the downloadable Linux and Windows disk clients with WSS support.
# Run on x86_64 Linux with the MinGW-w64 cross compiler installed. The Linux
# client is linked statically, so it runs on any x86_64 distribution whatever
# its glibc. USB_CLIENT_OUT_DIR picks another output folder than web/.
# `--verify MANIFEST [ROOT]` only checks the sidecar and never needs a compiler.
set -euo pipefail

caller_pwd=$PWD
cd "$(dirname "${BASH_SOURCE[0]}")/.."
out=${USB_CLIENT_OUT_DIR:-web}

from_caller() {
    case "$1" in
        /*) printf '%s\n' "$1" ;;
        *) printf '%s/%s\n' "$caller_pwd" "$1" ;;
    esac
}

if [[ "${1:-}" == --verify ]]; then
    if [[ $# -gt 3 ]]; then
        echo "usage: build_usb_clients.sh [--verify MANIFEST [ROOT]]" >&2
        exit 2
    fi
    # Explicit paths belong to the caller's directory; only the defaults belong to the app root.
    if [[ -n "${2:-}" ]]; then manifest=$(from_caller "$2"); else manifest=$out/usb_client.manifest.json; fi
    if [[ -n "${3:-}" ]]; then root=$(from_caller "$3"); else root=$PWD; fi
    python3 scripts/usb_client_manifest.py verify "$manifest" "$root"
    exit
elif [[ $# -ne 0 ]]; then
    echo "usage: build_usb_clients.sh [--verify MANIFEST [ROOT]]" >&2
    exit 2
fi

cross_cc=${WIN_CC:-x86_64-w64-mingw32-gcc}
cross_cxx=${WIN_CXX:-x86_64-w64-mingw32-g++}

# The downloads are for x86_64 PCs: a build on the Pi would make an ARM client.
target=$(gcc -dumpmachine)
case "$target" in
    x86_64-*linux*) ;;
    *) echo "build_usb_clients.sh: gcc here builds for $target; build the disk clients on an x86_64 Linux machine." >&2
       exit 1 ;;
esac
for tool in "$cross_cc" "$cross_cxx"; do
    if ! command -v "$tool" >/dev/null; then
        echo "build_usb_clients.sh: $tool not found; install the MinGW-w64 cross compiler (apt install g++-mingw-w64-x86-64)." >&2
        exit 1
    fi
done

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

# IPv6 for hubs reached over it; V6ONLY so the IPv4 and IPv6 NBD listeners
# can share port 10809 on Linux and Windows alike.
ipv6=(-DMG_ENABLE_IPV6=1 -DMG_IPV6_V6ONLY=1)
# Room for the largest NBD write (32 MiB) the hub may send.
recv=(-DMG_MAX_RECV_SIZE=34603008)
common=(-std=c11 -O2 -DMG_TLS=MG_TLS_BUILTIN "${ipv6[@]}" "${recv[@]}" -Iclient/vendor)
gcc "${common[@]}" -D_GNU_SOURCE -include alloca.h -MMD -MP -MF "$work/mongoose.d" -c client/vendor/mongoose.c -o "$work/mongoose.o"
gcc "${common[@]}" -c client/vendor/cJSON.c -MMD -MP -MF "$work/cJSON.d" -o "$work/cJSON.o"
g++ -std=c++17 -O2 -static -DMG_TLS=MG_TLS_BUILTIN "${ipv6[@]}" "${recv[@]}" -Iclient -Iclient/vendor \
    -MMD -MP -MF "$work/clientside.d" client/clientside_usb.cpp "$work/mongoose.o" "$work/cJSON.o" -pthread -lm -o "$work/usb_client"

"$cross_cc" "${common[@]}" -c client/vendor/mongoose.c -MMD -MP -MF "$work/mongoose-win.d" -o "$work/mongoose-win.o"
"$cross_cc" "${common[@]}" -c client/vendor/cJSON.c -MMD -MP -MF "$work/cJSON-win.d" -o "$work/cJSON-win.o"
"$cross_cxx" -std=c++17 -O2 -static -DMG_TLS=MG_TLS_BUILTIN "${ipv6[@]}" "${recv[@]}" -Iclient -Iclient/vendor \
    -MMD -MP -MF "$work/clientside-win.d" client/clientside_usb.cpp "$work/mongoose-win.o" "$work/cJSON-win.o" \
    -lws2_32 -liphlpapi -o "$work/usb_client.exe"

tool_version() {
    ("$1" --version 2>/dev/null || true) | sed -n '1p'
}

# Build the manifest while both artifacts are still in the temporary directory:
# an input-enumeration or hashing failure cannot replace one download without the other.
python3 scripts/usb_client_manifest.py write "$PWD" "$work" "$target" \
    "$(tool_version gcc)" "$(tool_version g++)" \
    "$(tool_version "$cross_cc")" "$(tool_version "$cross_cxx")" "$work"

install -m 755 "$work/usb_client" "$out/usb_client"
install -m 644 "$work/usb_client.exe" "$out/usb_client.exe"
install -m 644 "$work/usb_client.manifest.json" "$out/usb_client.manifest.json"
