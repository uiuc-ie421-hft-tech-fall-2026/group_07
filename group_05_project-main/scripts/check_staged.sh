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
# A Windows Node executable needs a Windows-accessible directory under WSL.
snapshot=$(mktemp -d "$repo/.commit-tests.XXXXXXXX")
trap 'rm -rf -- "$snapshot"' EXIT
git checkout-index --all --prefix="$snapshot/"
cd "$snapshot/group_05_project-main"
echo 'Running the full regression suite against staged files...'
make test NODE="$node_bin"
