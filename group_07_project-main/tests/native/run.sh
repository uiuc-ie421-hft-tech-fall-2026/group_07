#!/usr/bin/env bash
set -euo pipefail

project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$project_dir"

test_build_dir="$(mktemp -d "${TMPDIR:-/tmp}/pikvm-native-build.XXXXXX")"
trap 'rm -rf "$test_build_dir"' EXIT

"${CC:-cc}" -Wall -O0 -Isrc/vendor -include alloca.h \
  -DMG_IO_SIZE=65536 \
  -DMG_MAX_RECV_SIZE=10737418240 \
  -DMG_MAX_HTTP_SIZE=10737418240 \
  -c src/vendor/mongoose.c -o "$test_build_dir/mongoose.o"
"${CC:-cc}" -Wall -O0 -Isrc/vendor \
  -c src/vendor/cJSON.c -o "$test_build_dir/cJSON.o"
"${CC:-cc}" -Wall -O0 -c tests/hardware_shim.c \
  -o "$test_build_dir/hardware_shim.o"

"${CXX:-g++}" -std=c++17 -Wall -O0 -g -Isrc -Isrc/vendor \
  -DMG_IO_SIZE=262144 \
  -DMG_MAX_RECV_SIZE=10737418240 \
  -DMG_MAX_HTTP_SIZE=10737418240 \
  -Wno-unknown-pragmas \
  tests/native/native_tests.cpp src/kvm_server.cpp src/netboot.cpp \
  "$test_build_dir/mongoose.o" "$test_build_dir/cJSON.o" \
  "$test_build_dir/hardware_shim.o" -pthread -lm \
  -Wl,--wrap=open,--wrap=system,--wrap=ioctl,--wrap=usleep \
  -o "$test_build_dir/native_tests"

"$test_build_dir/native_tests"
