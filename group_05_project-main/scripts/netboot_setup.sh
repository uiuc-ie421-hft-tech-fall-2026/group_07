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

for command in ip dnsmasq install python3; do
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
# A two-port hub's kvm-hub-net may already serve the BMCs' DHCP on this port (both default to
# eth1). Two DHCP servers on one wire hand out conflicting leases, so leave that one running.
hub_net_dir=${KVM_HUB_NET_RUN_DIR:-/run/kvm-hub-net}
if [[ -r "$hub_net_dir/dnsmasq.conf" ]] && grep -qxF "interface=$IFACE" "$hub_net_dir/dnsmasq.conf" &&
    hub_pid=$(cat "$hub_net_dir/pid" 2>/dev/null) && [[ "$hub_pid" =~ ^[0-9]+$ ]] && kill -0 "$hub_pid" 2>/dev/null; then
  echo "Refusing to serve DHCP on $IFACE: kvm-hub-net already serves BMC DHCP there." \
    "Give netboot its own port (IFACE in $config), or set MGMT_DHCP=0 in /etc/kvm/hub-network.conf" \
    "and add the BMCs to netboot's range." >&2
  exit 1
fi
# Validate address relationships before changing the interface or starting DHCP. Prints one
# dhcp-host line per NETBOOT_RESERVATIONS entry ("mac=ip ..."), e.g. for the rescue target's NFS address.
dhcp_hosts=$(python3 - "${ADDR:-}" "${NETMASK:-}" "${DHCP_RANGE:-}" "${NETBOOT_HTTP_HOST:-}" "${NETBOOT_RESERVATIONS:-}" <<'PY'
import ipaddress
import re
import sys

addr, mask, pool, http_host, reservations = sys.argv[1:]

def invalid(field):
    raise SystemExit(f"Invalid {field}")

try:
    iface = ipaddress.IPv4Interface(addr)
    if iface.network.prefixlen > 30 or iface.ip in (iface.network.network_address, iface.network.broadcast_address):
        invalid("ADDR")
except ValueError:
    invalid("ADDR")

try:
    if ipaddress.IPv4Address(mask) != iface.network.netmask:
        invalid("NETMASK")
except ValueError:
    invalid("NETMASK")

try:
    first, last = (ipaddress.IPv4Address(value) for value in pool.split(","))
    if (first not in iface.network or last not in iface.network or first > last or
            first <= iface.ip <= last or
            first in (iface.network.network_address, iface.network.broadcast_address) or
            last in (iface.network.network_address, iface.network.broadcast_address)):
        invalid("DHCP_RANGE")
except (ValueError, TypeError):
    invalid("DHCP_RANGE")

try:
    host, port = http_host.rsplit(":", 1)
    if ipaddress.IPv4Address(host) != iface.ip or not port.isascii() or not port.isdecimal() or not 1 <= int(port) <= 65535:
        invalid("NETBOOT_HTTP_HOST")
except (ValueError, TypeError):
    invalid("NETBOOT_HTTP_HOST")

seen = set()
for entry in reservations.split():
    mac, _, ip = entry.partition("=")
    mac = mac.lower()
    try:
        ip = ipaddress.IPv4Address(ip)
    except ValueError:
        invalid("NETBOOT_RESERVATIONS")
    if (not re.fullmatch(r"[0-9a-f]{2}(:[0-9a-f]{2}){5}", mac) or ip not in iface.network or ip == iface.ip or
            ip in (iface.network.network_address, iface.network.broadcast_address) or mac in seen or ip in seen):
        invalid("NETBOOT_RESERVATIONS")
    seen.update((mac, ip))
    print(f"dhcp-host={mac},{ip}")
PY
)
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
if [[ -n "$dhcp_hosts" ]]; then
  printf '%s\n' "$dhcp_hosts" >> "$run_dir/dnsmasq.conf"
fi

dnsmasq --test --conf-file="$run_dir/dnsmasq.conf"
exec dnsmasq --no-daemon --conf-file="$run_dir/dnsmasq.conf"
