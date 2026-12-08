#!/usr/bin/env bash
# Re-list every name and address the hub answers to in Caddy's site address and
# reload Caddy: run after the hub's IP changes or after joining Tailscale.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
KVM_HOST=${KVM_HOST:-}
if [[ -z "$KVM_HOST" && -r /etc/kvm/hub.env ]]; then
    KVM_HOST=$(sed -n 's/^KVM_HOST=//p' /etc/kvm/hub.env | head -n1)
fi
KVM_HOST=${KVM_HOST:-kvm.lab}
sites=$(python3 services/kvm-mcp/hub_network.py sites --host "$KVM_HOST")
[[ -n "$sites" ]] || sites="$KVM_HOST"
tmp=$(mktemp)
trap 'rm -f -- "$tmp"' EXIT
sed "s/^kvm.lab {/$sites {/" config/Caddyfile > "$tmp"
caddy validate --config "$tmp" --adapter caddyfile >/dev/null
install -m 644 "$tmp" /etc/caddy/Caddyfile
systemctl reload caddy 2>/dev/null || systemctl restart caddy
echo "Hub answers on: $sites"
