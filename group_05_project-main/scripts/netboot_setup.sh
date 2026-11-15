#!/usr/bin/env bash
set -euo pipefail

config=${NETBOOT_CONFIG_FILE:-/etc/pikvm/netboot.conf}
run_dir=${NETBOOT_RUN_DIR:-/run/kvm-netboot}
if [[ ! -r "$config" ]]; then
  echo "Missing $config" >&2
  exit 1
fi
# The configuration is installed root-owned by install.sh.
source "$config"

if [[ "${ENABLE:-0}" != 1 ]]; then
  echo "Netboot disabled in $config"
  exit 0
fi

for command in ip dnsmasq install; do
  command -v "$command" >/dev/null || { echo "Missing command: $command" >&2; exit 1; }
done

# Do not bind DHCP to the Pi's management/uplink interface.
[[ "${IFACE:-}" =~ ^[a-zA-Z0-9_.-]+$ ]] || { echo "Invalid IFACE" >&2; exit 1; }
ip link show dev "$IFACE" >/dev/null || { echo "Boot interface $IFACE does not exist" >&2; exit 1; }
if ! default_routes=$(ip -4 route show default dev "$IFACE"); then
  echo "Failed to query default routes for $IFACE" >&2
  exit 1
fi
if grep -q '^default' <<< "$default_routes"; then
  echo "Refusing to serve DHCP on default-route interface $IFACE" >&2
  exit 1
fi
[[ "${ADDR:-}" =~ ^[0-9.]+/[0-9]+$ ]] || { echo "Invalid ADDR" >&2; exit 1; }
[[ "${NETMASK:-}" =~ ^[0-9.]+$ ]] || { echo "Invalid NETMASK" >&2; exit 1; }
[[ "${DHCP_RANGE:-}" =~ ^[0-9.]+,[0-9.]+$ ]] || { echo "Invalid DHCP_RANGE" >&2; exit 1; }
[[ "${NETBOOT_HTTP_HOST:-}" =~ ^[0-9.]+:[0-9]+$ ]] || { echo "Invalid NETBOOT_HTTP_HOST" >&2; exit 1; }
[[ "${TFTP_ROOT:-}" =~ ^/[a-zA-Z0-9_./-]+$ && "${TFTP_ROOT}" != *..* ]] || { echo "Invalid TFTP_ROOT" >&2; exit 1; }

ip link set dev "$IFACE" up
if ! ip -o -4 addr show dev "$IFACE" | grep -Fq " $ADDR "; then
  ip -4 addr add "$ADDR" dev "$IFACE"
fi

install -d -m 0755 "$TFTP_ROOT" "$run_dir"
copy_ipxe() {
  local filename="$1" candidate
  for candidate in "/usr/lib/ipxe/$filename" "/usr/share/ipxe/$filename" "/usr/lib/ipxe/boot/$filename"; do
    if [[ -r "$candidate" ]]; then
      install -m 0644 "$candidate" "$TFTP_ROOT/$filename"
      return
    fi
  done
  echo "Missing $filename; install the ipxe package or copy it into $TFTP_ROOT" >&2
  [[ -r "$TFTP_ROOT/$filename" ]]
}
copy_ipxe undionly.kpxe
copy_ipxe ipxe.efi

cat > "$run_dir/dnsmasq.conf" <<EOF
port=0
interface=$IFACE
bind-dynamic
dhcp-authoritative
dhcp-range=$DHCP_RANGE,$NETMASK,12h
dhcp-option=option:router
dhcp-option=option:dns-server
enable-tftp
tftp-root=$TFTP_ROOT
dhcp-match=set:ipxe,175
dhcp-match=set:efi64,option:client-arch,7
dhcp-match=set:efi64,option:client-arch,9
dhcp-boot=tag:!ipxe,tag:efi64,ipxe.efi
dhcp-boot=tag:!ipxe,tag:!efi64,undionly.kpxe
dhcp-boot=tag:ipxe,http://$NETBOOT_HTTP_HOST/boot/menu.ipxe
log-dhcp
EOF

dnsmasq --test --conf-file="$run_dir/dnsmasq.conf"
exec dnsmasq --no-daemon --conf-file="$run_dir/dnsmasq.conf"
