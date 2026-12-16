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
# The boot listener's host:port, for kvm-boot-http and kvm-web. It is published once dnsmasq's
# configuration is ready, so drop the last one first: nobody should use an old address meanwhile.
http_host_file="$run_dir/http-host"
rm -f "$http_host_file"

if [[ "${ENABLE:-0}" != 1 ]]; then
  echo "Netboot disabled in $config"
  exit 0
fi

for command in ip dnsmasq install python3; do
  command -v "$command" >/dev/null || { echo "Missing command: $command" >&2; exit 1; }
done

# isolated: the hub is the only DHCP server on a port wired to the targets alone.
# proxy: the hub shares a LAN with a router that keeps handing out addresses, and answers only the
# boot requests of the machines in NETBOOT_PROXY_MACS (proxy DHCP). It never offers a lease.
mode=${NETBOOT_MODE:-isolated}
[[ "$mode" == isolated || "$mode" == proxy ]] || { echo "Invalid NETBOOT_MODE" >&2; exit 1; }

[[ "${IFACE:-}" =~ ^[a-zA-Z0-9_.-]+$ ]] || { echo "Invalid IFACE" >&2; exit 1; }
ip link show dev "$IFACE" >/dev/null || { echo "Boot interface $IFACE does not exist" >&2; exit 1; }
# In proxy mode ADDR=auto takes the hub's LAN address from IFACE, for a router lease that cannot be
# reserved. A new lease needs a restart of kvm-netboot.
addr_auto=0
if [[ "${ADDR:-}" == auto ]]; then
  addr_auto=1
  [[ "$mode" == proxy ]] || { echo "Invalid ADDR (auto works only with NETBOOT_MODE=proxy)" >&2; exit 1; }
  if ! lan_addrs=$(ip -o -4 addr show dev "$IFACE" scope global); then
    echo "Failed to query the addresses of $IFACE" >&2
    exit 1
  fi
  if [[ ! "$lan_addrs" =~ inet\ ([0-9./]+) ]]; then
    echo "ADDR=auto, but $IFACE has no IPv4 address. Wait for its DHCP lease, then restart kvm-netboot." >&2
    exit 1
  fi
  ADDR=${BASH_REMATCH[1]}
  echo "ADDR=auto: using $ADDR from $IFACE"
fi
# NETBOOT_HTTP_HOST=auto or auto:<port> (proxy mode only) is that address, on port 8001 or <port>.
case "${NETBOOT_HTTP_HOST:-}" in
  auto|auto:*)
    [[ "$mode" == proxy ]] || { echo "Invalid NETBOOT_HTTP_HOST (auto works only with NETBOOT_MODE=proxy)" >&2; exit 1; }
    http_port=8001
    [[ "$NETBOOT_HTTP_HOST" == auto:* ]] && http_port=${NETBOOT_HTTP_HOST#auto:}
    http_host="${ADDR:-}"
    http_host="${http_host%%/*}:$http_port" ;;
  *) http_host=${NETBOOT_HTTP_HOST:-} ;;
esac
if [[ "$mode" == isolated ]]; then
  # Do not bind a DHCP server to the Pi's management/uplink interface.
  if ! default_routes=$(ip -4 route show default dev "$IFACE"); then
    echo "Failed to query default routes for $IFACE" >&2
    exit 1
  fi
  if grep -q '^default' <<< "$default_routes"; then
    echo "Refusing to serve DHCP on default-route interface $IFACE (set NETBOOT_MODE=proxy to share a LAN with its router)" >&2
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
fi
# Validate address relationships before changing the interface or starting DHCP. Prints the
# dnsmasq lines that depend on the mode: in isolated mode one dhcp-host line per
# NETBOOT_RESERVATIONS entry ("mac=ip ...", e.g. the rescue target's NFS address); in proxy mode
# the proxy range and the MAC allow-list.
mode_lines=$(python3 - "$mode" "${ADDR:-}" "${NETMASK:-}" "${DHCP_RANGE:-}" "$http_host" \
    "${NETBOOT_RESERVATIONS:-}" "${NETBOOT_PROXY_MACS:-}" <<'PY'
import ipaddress
import re
import sys

mode, addr, mask, pool, http_host, reservations, proxy_macs = sys.argv[1:]
MAC = re.compile(r"[0-9a-f]{2}(:[0-9a-f]{2}){5}")

def invalid(field):
    raise SystemExit(f"Invalid {field}")

try:
    iface = ipaddress.IPv4Interface(addr)
    if iface.network.prefixlen > 30 or iface.ip in (iface.network.network_address, iface.network.broadcast_address):
        invalid("ADDR")
except ValueError:
    invalid("ADDR")

try:
    host, port = http_host.rsplit(":", 1)
    if ipaddress.IPv4Address(host) != iface.ip or not port.isascii() or not port.isdecimal() or not 1 <= int(port) <= 65535:
        invalid("NETBOOT_HTTP_HOST")
except (ValueError, TypeError):
    invalid("NETBOOT_HTTP_HOST")

if mode == "proxy":
    # The router assigns addresses, so fixed addresses belong in its reservations.
    if reservations.strip():
        invalid("NETBOOT_RESERVATIONS (proxy mode: reserve the target's address on the router)")
    macs = [mac.lower() for mac in proxy_macs.split()]
    if not macs or len(set(macs)) != len(macs) or not all(MAC.fullmatch(mac) for mac in macs):
        invalid("NETBOOT_PROXY_MACS")
    print(f"dhcp-range={iface.network.network_address},proxy,{iface.network.netmask}")
    for mac in macs:
        print(f"dhcp-host={mac},set:kvmtarget")
    # Every other machine on the LAN gets no answer from the hub at all.
    print("dhcp-ignore=tag:!kvmtarget")
    raise SystemExit(0)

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

print("dhcp-authoritative")
print(f"dhcp-range={pool},{mask},12h")
print("dhcp-option=option:router")
print("dhcp-option=option:dns-server")
seen = set()
for entry in reservations.split():
    mac, _, ip = entry.partition("=")
    mac = mac.lower()
    try:
        ip = ipaddress.IPv4Address(ip)
    except ValueError:
        invalid("NETBOOT_RESERVATIONS")
    if (not MAC.fullmatch(mac) or ip not in iface.network or ip == iface.ip or
            ip in (iface.network.network_address, iface.network.broadcast_address) or mac in seen or ip in seen):
        invalid("NETBOOT_RESERVATIONS")
    seen.update((mac, ip))
    print(f"dhcp-host={mac},{ip}")
PY
)
[[ "${TFTP_ROOT:-}" =~ ^/[a-zA-Z0-9_./-]+$ && "${TFTP_ROOT}" != *..* ]] || { echo "Invalid TFTP_ROOT" >&2; exit 1; }

if [[ "$mode" == proxy ]]; then
  # The LAN address comes from the router or the system's network setup; never change it here.
  # (Not `ip ... | grep -q`: with pipefail, grep leaving at the first match can kill ip with SIGPIPE.)
  if [[ "$(ip -o -4 addr show dev "$IFACE")" != *" $ADDR "* ]]; then
    echo "$IFACE does not have the address $ADDR. In proxy mode ADDR must be the hub's current LAN" \
      "address on $IFACE. Reserve it on the router so it does not change, or set ADDR=auto." >&2
    exit 1
  fi
else
  ip link set dev "$IFACE" up
  if [[ "$(ip -o -4 addr show dev "$IFACE")" != *" $ADDR "* ]]; then
    ip -4 addr add "$ADDR" dev "$IFACE"
  fi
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
# Both loaders drive the NIC through the firmware's own network driver (UNDI on BIOS, SNP on
# UEFI). The full ipxe.efi brings its own NIC drivers, and on the X9's Intel 82574 it hung while
# configuring the port on about half the boots.
copy_ipxe undionly.kpxe
copy_ipxe snponly.efi

{
  cat <<EOC
port=0
interface=$IFACE
bind-dynamic
enable-tftp
tftp-root=$TFTP_ROOT
dhcp-match=set:ipxe,175
EOC
  printf '%s\n' "$mode_lines"
  if [[ "$mode" == proxy ]]; then
    # A firmware PXE client asks the proxy for its boot file on port 4011. The names have a dot,
    # so dnsmasq sends them as they are. 7 and 9 are both x86-64 UEFI.
    cat <<EOC
pxe-service=tag:!ipxe,x86PC,"KVM hub network boot",undionly.kpxe
pxe-service=tag:!ipxe,X86-64_EFI,"KVM hub network boot",snponly.efi
pxe-service=tag:!ipxe,BC_EFI,"KVM hub network boot",snponly.efi
dhcp-boot=tag:ipxe,http://$http_host/boot/menu.ipxe
EOC
  else
    cat <<EOC
dhcp-match=set:efi64,option:client-arch,7
dhcp-match=set:efi64,option:client-arch,9
dhcp-boot=tag:!ipxe,tag:efi64,snponly.efi
dhcp-boot=tag:!ipxe,tag:!efi64,undionly.kpxe
dhcp-boot=tag:ipxe,http://$http_host/boot/menu.ipxe
EOC
  fi
  echo log-dhcp
} > "$run_dir/dnsmasq.conf"

dnsmasq --test --conf-file="$run_dir/dnsmasq.conf"
printf '%s\n' "$http_host" > "$http_host_file.tmp"
mv -f "$http_host_file.tmp" "$http_host_file"

# The rescue's NFS work export listens on the hub's LAN address alone (host= in the nfsd config that
# scripts/rescue_nfs_test.py writes). With ADDR=auto a new lease moves that address: follow it, or
# nfsd would keep listening on (or fail to start on) the old one. Only that file is touched.
nfs_conf=${NETBOOT_NFS_CONF:-/etc/nfs.conf.d/kvm-rescue.conf}
if [[ "$addr_auto" == 1 && -f "$nfs_conf" && ! -L "$nfs_conf" ]] &&
   grep -q '^# Written by scripts/rescue_nfs_test.py' "$nfs_conf"; then
  boot_ip=${http_host%:*}
  if ! grep -qx "host=$boot_ip" "$nfs_conf"; then
    sed "s/^host=.*/host=$boot_ip/" "$nfs_conf" > "$nfs_conf.tmp"
    mv -f "$nfs_conf.tmp" "$nfs_conf"
    echo "Moved the rescue NFS export to $boot_ip"
    systemctl --no-block try-restart nfs-server.service || echo "Could not restart nfs-server" >&2
  fi
fi
exec dnsmasq --no-daemon --conf-file="$run_dir/dnsmasq.conf"
