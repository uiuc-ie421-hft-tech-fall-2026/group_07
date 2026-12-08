#!/usr/bin/env bash
# Rebuild the downloadable Linux and Windows disk clients with WSS support.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

common=(-std=c11 -O2 -DMG_TLS=MG_TLS_BUILTIN -Iclient/vendor)
gcc "${common[@]}" -D_GNU_SOURCE -include alloca.h -c client/vendor/mongoose.c -o "$work/mongoose.o"
gcc "${common[@]}" -c client/vendor/cJSON.c -o "$work/cJSON.o"
g++ -std=c++17 -O2 -DMG_TLS=MG_TLS_BUILTIN -Iclient -Iclient/vendor \
    client/clientside_usb.cpp "$work/mongoose.o" "$work/cJSON.o" -pthread -lm -o "$work/usb_client"

cross_cc=${WIN_CC:-x86_64-w64-mingw32-gcc}
cross_cxx=${WIN_CXX:-x86_64-w64-mingw32-g++}
command -v "$cross_cc" >/dev/null
command -v "$cross_cxx" >/dev/null
"$cross_cc" "${common[@]}" -c client/vendor/mongoose.c -o "$work/mongoose-win.o"
"$cross_cc" "${common[@]}" -c client/vendor/cJSON.c -o "$work/cJSON-win.o"
"$cross_cxx" -std=c++17 -O2 -static -DMG_TLS=MG_TLS_BUILTIN -Iclient -Iclient/vendor \
    client/clientside_usb.cpp "$work/mongoose-win.o" "$work/cJSON-win.o" \
    -lws2_32 -liphlpapi -o "$work/usb_client.exe"

install -m 755 "$work/usb_client" web/usb_client
install -m 644 "$work/usb_client.exe" web/usb_client.exe
