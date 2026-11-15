#!/usr/bin/env bash
set -euo pipefail

project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$project_dir"

test_build_dir="$(mktemp -d "${TMPDIR:-/tmp}/pikvm-client-native.XXXXXX")"
trap 'rm -rf -- "$test_build_dir"' EXIT

"${CC:-cc}" -std=c11 -D_GNU_SOURCE -include alloca.h -Wall -O0 -Iclient/vendor \
  -c client/vendor/mongoose.c -o "$test_build_dir/mongoose.o"
"${CC:-cc}" -std=c11 -Wall -O0 -Iclient/vendor \
  -c client/vendor/cJSON.c -o "$test_build_dir/cJSON.o"

"${CXX:-g++}" -std=c++17 -Wall -O0 -g -Iclient -Iclient/vendor \
  -Wno-unused-function -Wno-unused-variable \
  tests/native/test_usb_client.cpp \
  "$test_build_dir/mongoose.o" "$test_build_dir/cJSON.o" \
  -pthread -lm -o "$test_build_dir/test_usb_client"

"$test_build_dir/test_usb_client"
