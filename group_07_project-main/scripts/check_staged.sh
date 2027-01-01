#!/usr/bin/env bash
# Validate the index, without stashing or changing the user's working tree.
set -euo pipefail
repo=$(git rev-parse --show-toplevel)
cd "$repo"
node_bin=${NODE:-}
if [[ -z "$node_bin" ]]; then
  if command -v node >/dev/null; then
    node_bin=$(command -v node)
  elif command -v node.exe >/dev/null; then
    node_bin=$(command -v node.exe)
  else
    echo 'Node.js 18+ is required for frontend commit tests.' >&2
    exit 1
  fi
fi
# The snapshot and its build go on Linux storage, not into the checkout: under WSL the checkout is
# on the Windows drive, which is slow and may be nearly full. A Windows node.exe still reads the
# files there through \\wsl.localhost. KVM_COMMIT_TEST_DIR picks another place.
base=${KVM_COMMIT_TEST_DIR:-${TMPDIR:-/tmp}}
# Remove snapshots a killed run left behind (the EXIT trap never ran), older than 4 hours.
find "$base" -maxdepth 1 -name 'kvm-commit-tests.*' -user "$(id -u)" -mmin +240 \
  -exec rm -rf -- {} + 2>/dev/null || true
snapshot=$(mktemp -d "$base/kvm-commit-tests.XXXXXXXX")
trap 'rm -rf -- "$snapshot"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP
git checkout-index --all --prefix="$snapshot/"
cd "$snapshot/group_07_project-main"
# The Makefile sets KVM_TEST_BINARY itself; drop an inherited one anyway so nothing tests a stale binary.
unset KVM_TEST_BINARY
# A test that skips for want of a tool or file this machine should have fails instead (tests/required.py).
export KVM_TEST_REQUIRE=1
# Everything below tests Linux services, so give the suite a Linux PATH. In WSL the inherited
# PATH carries dozens of Windows /mnt/c directories; every PATH walk a service or fixture does
# (pinctrl detection, shutil.which) then stats each of them through the 9P bridge, and a stall
# there hangs the process in D-state — intermittent "did not become ready" and response timeouts
# (ShadoHax/ie421fa26#399). node is already resolved to an absolute path above.
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
echo 'Running the full regression suite against staged files...'
make test NODE="$node_bin"
