#!/usr/bin/env bash
set -euo pipefail

project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$project_dir"

test_build_dir="$(mktemp -d "${TMPDIR:-/tmp}/pikvm-client-native.XXXXXX")"
trap 'rm -rf -- "$test_build_dir"' EXIT

# As scripts/build_usb_clients.sh builds the clients: with IPv6, and room for the largest NBD write.
ipv6=(-DMG_ENABLE_IPV6=1 -DMG_IPV6_V6ONLY=1 -DMG_MAX_RECV_SIZE=34603008)
"${CC:-cc}" -std=c11 -D_GNU_SOURCE -include alloca.h -Wall -O0 "${ipv6[@]}" -Iclient/vendor \
  -c client/vendor/mongoose.c -o "$test_build_dir/mongoose.o"
"${CC:-cc}" -std=c11 -Wall -O0 -Iclient/vendor \
  -c client/vendor/cJSON.c -o "$test_build_dir/cJSON.o"

"${CXX:-g++}" -std=c++17 -Wall -O0 -g "${ipv6[@]}" -Iclient -Iclient/vendor \
  -Wno-unused-function -Wno-unused-variable \
  tests/native/test_usb_client.cpp \
  "$test_build_dir/mongoose.o" "$test_build_dir/cJSON.o" \
  -pthread -lm -o "$test_build_dir/test_usb_client"

"$test_build_dir/test_usb_client"
