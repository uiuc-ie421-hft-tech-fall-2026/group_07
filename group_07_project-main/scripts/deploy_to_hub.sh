#!/usr/bin/env bash
# Deploy a commit of this project to a hub, from a development machine.
#
#   scripts/deploy_to_hub.sh [--stage-only] USER@HUB [REF]
#
# Sends REF (default HEAD; committed files only, so uncommitted edits never reach the hub) over SSH,
# then runs scripts/activate_release.sh there with sudo: it builds the release under
# /opt/pikvm-releases/<commit>, points /opt/pikvm at it and restarts only the services whose files
# changed. sudo asks for the hub user's password in this terminal. --stage-only copies without
# activating. Undo on the hub with: sudo /opt/pikvm/scripts/activate_release.sh --rollback
# SSH options: SSH="ssh -o ControlPath=..." scripts/deploy_to_hub.sh ...
set -euo pipefail

STAGE_ONLY=0
if [[ "${1:-}" == "--stage-only" ]]; then
    STAGE_ONLY=1
    shift
fi
HOST=${1:?usage: deploy_to_hub.sh [--stage-only] USER@HUB [REF]}
REF=${2:-HEAD}
SSH=${SSH:-ssh}

cd "$(dirname "${BASH_SOURCE[0]}")/.."
sha=$(git rev-parse --short=12 "$REF^{commit}")
prefix=$(git rev-parse --show-prefix)
strip=$(awk -F/ '{print NF}' <<< "${prefix%/}")
name="$sha"
if ! git diff --quiet "$REF" -- . 2>/dev/null; then
    echo "Note: the working tree differs from $REF; only $REF's committed files are deployed." >&2
fi
echo "Deploying $(git log -1 --format='%h %s' "$sha") to $HOST"

incoming="kvm-releases/incoming-$name"
# Archive from the repository root so root .gitattributes keeps shell scripts
# LF-terminated even when Git runs on Windows. Strip the project prefix on the hub.
git -C "$(git rev-parse --show-toplevel)" archive --format=tar "$sha" "$prefix" |
    $SSH "$HOST" "set -e; rm -rf ~/$incoming; mkdir -p ~/$incoming; tar -x --strip-components=$strip -C ~/$incoming"
echo "Staged in ~/$incoming on the hub"
[[ $STAGE_ONLY == 1 ]] && exit 0

$SSH -t "$HOST" "sudo bash ~/$incoming/scripts/activate_release.sh ~/$incoming $name && rm -rf ~/$incoming"
