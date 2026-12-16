#!/usr/bin/env bash
# A read-only SMB1 share of the hub's ISO images for one BMC's virtual media.
#
# A Supermicro X9 BMC (ATEN firmware) can insert an ISO as a virtual USB CD-ROM without the Java
# console, but only from an SMB share that it mounts itself with its Linux 2.6.17 CIFS client:
# SMB1 and NTLMv1, nothing newer (docs/BMC-VIRTUAL-MEDIA.md). Modern Samba refuses both by
# default, so this runs a separate smbd for the BMC alone, and leaves any other Samba setup alone:
#
#   - its own config (/etc/kvm/vmedia-smb.conf) and unit (kvm-vmedia-smb.service);
#   - listening only on the hub's address on the BMC's network (the route to the BMC, which
#     must not go through a gateway), port 445;
#   - one read-only guest share (default [vmedia] = /var/lib/kvm/images) that only the BMC's
#     address may open; no users, no passwords, no printers, no NetBIOS.
#
#   sudo bash bmc_vmedia_share.sh setup --bmc 192.168.50.11 [--dir DIR] [--name NAME] [--iface IF]
#   sudo bash bmc_vmedia_share.sh status
#   sudo bash bmc_vmedia_share.sh undo
#
# setup can run again at any time (a new BMC address, folder or hub address); it restarts the
# share only when something changed. If Samba is not installed it installs it, keeps the distro's
# smbd/nmbd from starting, and undo removes it again. If Samba was already installed and its own
# smbd runs or is enabled, setup refuses: the two would fight over port 445.
set -euo pipefail

ETC_DIR=${KVM_VMEDIA_ETC_DIR:-/etc/kvm}
UNIT_DIR=${KVM_VMEDIA_UNIT_DIR:-/etc/systemd/system}
LIB_DIR=${KVM_VMEDIA_LIB_DIR:-/var/lib/kvm-vmedia-smb}
RUN_DIR=${KVM_VMEDIA_RUN_DIR:-/run/kvm-vmedia-smb}   # the unit's RuntimeDirectory
LOG_FILE=${KVM_VMEDIA_LOG:-/var/log/kvm/vmedia-smb.log}
POLICY_RC=${KVM_VMEDIA_POLICY_RC:-/usr/sbin/policy-rc.d}
UNIT=kvm-vmedia-smb.service
CONF="$ETC_DIR/vmedia-smb.conf"
STATE="$ETC_DIR/vmedia-smb.state"
UNIT_FILE="$UNIT_DIR/$UNIT"
DISTRO_UNITS=(smbd.service nmbd.service samba-ad-dc.service)
DEFAULT_DIR=/var/lib/kvm/images
DEFAULT_NAME=vmedia
# The X9 web page's own check of an image path (\share\file.iso): these characters only.
ISO_NAME_RE='^[A-Za-z0-9_.$ -]+\.[iI][sS][oO]$'
SHARE_NAME_RE='^[A-Za-z0-9_.$-]{1,32}$'

die() { echo "bmc_vmedia_share: $*" >&2; exit 1; }
say() { echo "bmc_vmedia_share: $*"; }

usage() {
    cat >&2 <<'EOF'
usage: bmc_vmedia_share.sh setup --bmc BMC_IPV4 [--dir DIR] [--name NAME] [--iface IF]
       bmc_vmedia_share.sh status
       bmc_vmedia_share.sh undo
EOF
    exit 2
}

need_root() {
    [[ $(id -u) == 0 ]] || die "run as root (sudo bash $0 ...)"
}

valid_ipv4() {
    local IFS=. octet
    [[ $1 =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || return 1
    for octet in $1; do
        (( 10#$octet <= 255 )) || return 1
    done
}

read_state() {
    INSTALLED_SAMBA=0 BMC="" ADDR="" IFACE="" DIR="" NAME=""
    if [[ -f "$STATE" ]]; then
        # Our own KEY=value file; read it without sourcing it.
        local key value
        while IFS='=' read -r key value; do
            case "$key" in
                INSTALLED_SAMBA|BMC|ADDR|IFACE|DIR|NAME) printf -v "$key" '%s' "$value" ;;
            esac
        done < "$STATE"
    fi
}

write_state() {
    local tmp="$STATE.tmp.$$"
    printf 'INSTALLED_SAMBA=%s\nBMC=%s\nADDR=%s\nIFACE=%s\nDIR=%s\nNAME=%s\n' \
        "$INSTALLED_SAMBA" "$bmc" "$addr" "$iface" "$dir" "$name" > "$tmp"
    chmod 0644 "$tmp"
    mv -f "$tmp" "$STATE"
}

unit_known() {
    systemctl cat "$1" >/dev/null 2>&1
}

install_samba() {
    command -v apt-get >/dev/null || die "smbd is missing and there is no apt-get to install Samba with"
    say "installing Samba (smbd); the distro's own smbd and nmbd are kept from starting"
    local made_policy=0
    if [[ ! -e "$POLICY_RC" ]]; then
        # Debian starts a new package's services at once, and the stock smb.conf shares home folders
        # on every interface. policy-rc.d (exit 101) stops that for the length of the install.
        printf '#!/bin/sh\nexit 101\n' > "$POLICY_RC"
        chmod 0755 "$POLICY_RC"
        made_policy=1
    fi
    local status=0
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends samba || status=$?
    if (( made_policy )); then
        rm -f "$POLICY_RC"
    fi
    (( status == 0 )) || die "apt-get install samba failed"
    INSTALLED_SAMBA=1
}

# Keep the distro's Samba services off: masked when this script installed Samba, refused otherwise.
quiet_distro_samba() {
    local unit active enabled
    for unit in "${DISTRO_UNITS[@]}"; do
        unit_known "$unit" || continue
        if [[ $INSTALLED_SAMBA == 1 ]]; then
            systemctl disable --now "$unit" >/dev/null 2>&1 || true
            systemctl mask "$unit" >/dev/null
            continue
        fi
        active=$(systemctl is-active "$unit" 2>/dev/null || true)
        enabled=$(systemctl is-enabled "$unit" 2>/dev/null || true)
        if [[ $active == active || $active == activating || $enabled == enabled ]]; then
            die "$unit is $active/$enabled: this hub already runs Samba. This script runs its own smbd for " \
                "the BMC and needs port 445; stop and disable $unit first, or serve the BMC from that Samba " \
                "(SMB1 and NTLMv1 for the BMC's address; see docs/BMC-VIRTUAL-MEDIA.md)"
        fi
    done
}

smb_conf() {
    cat <<EOF
# Written by scripts/bmc_vmedia_share.sh: a read-only SMB1 share for the BMC's virtual media.
# Do not edit; run the script again. docs/BMC-VIRTUAL-MEDIA.md explains each setting.
[global]
   server role = standalone server
   # The X9 BMC's CIFS client (Linux 2.6.17) speaks only SMB1 (NT1) and NTLMv1.
   server min protocol = NT1
   ntlm auth = ntlmv1-permitted
   # It logs in as "administrator" with an empty password when no user is set; no such user
   # exists here, so it becomes the guest.
   map to guest = Bad User
   guest account = nobody
   # Only the hub's address on the BMC's network, only the BMC.
   interfaces = $addr
   bind interfaces only = yes
   hosts allow = $bmc
   hosts deny = ALL
   smb ports = 445
   disable netbios = yes
   load printers = no
   printing = bsd
   printcap name = /dev/null
   disable spoolss = yes
   usershare max shares = 0
   # Everything this smbd keeps lives apart from the distro's Samba.
   pid directory = $RUN_DIR
   lock directory = $RUN_DIR
   ncalrpc dir = $RUN_DIR/ncalrpc
   state directory = $LIB_DIR/state
   cache directory = $LIB_DIR/cache
   private dir = $LIB_DIR/private
   log file = $LOG_FILE
   max log size = 1000
   log level = 1

[$name]
   comment = ISO images for the BMC's virtual media (read-only)
   path = $dir
   read only = yes
   guest ok = yes
   guest only = yes
   browseable = no
   follow symlinks = no
   wide links = no
   hosts allow = $bmc
EOF
}

unit_text() {
    cat <<EOF
# Written by scripts/bmc_vmedia_share.sh; undo removes it.
[Unit]
Description=KVM hub: read-only SMB1 share of ISO images for the BMC's virtual media
Documentation=file:///opt/pikvm/docs/BMC-VIRTUAL-MEDIA.md
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
RuntimeDirectory=kvm-vmedia-smb
ExecStart=$smbd --foreground --no-process-group --configfile=$CONF
ExecReload=/bin/kill -HUP \$MAINPID
# The hub's address on the BMC's network may come up after this starts.
Restart=on-failure
RestartSec=10
ProtectHome=yes
PrivateTmp=yes

[Install]
WantedBy=multi-user.target
EOF
}

list_images() {
    local file base size
    shopt -s nullglob
    for file in "$1"/*; do
        [[ -f $file && ! -L $file ]] || continue
        base=${file##*/}
        [[ ${base,,} == *.iso ]] || continue
        size=$(stat -c %s "$file" 2>/dev/null || echo 0)
        if [[ $base =~ $ISO_NAME_RE ]]; then
            echo "  smb://$2/$3/$base  ($(( size / 1048576 )) MiB)"
        else
            echo "  $base: the X9 refuses this name (letters, digits, spaces and _ \$ . - only); rename it"
        fi
    done
}

cmd_setup() {
    local bmc="" dir=$DEFAULT_DIR name=$DEFAULT_NAME want_iface=""
    while (( $# )); do
        case "$1" in
            --bmc) bmc=${2:-}; shift 2 ;;
            --dir) dir=${2:-}; shift 2 ;;
            --name) name=${2:-}; shift 2 ;;
            --iface) want_iface=${2:-}; shift 2 ;;
            *) usage ;;
        esac
    done
    need_root
    valid_ipv4 "$bmc" || die "--bmc must be the BMC's IPv4 address"
    [[ $name =~ $SHARE_NAME_RE ]] || die "--name must be 1-32 letters, digits or _ . \$ -"
    case "${name,,}" in global|homes|printers|print\$|ipc\$) die "--name $name is reserved by Samba" ;; esac
    [[ $dir == /* && -d $dir && ! -L $dir ]] || die "--dir must be an existing absolute folder, not a link"
    [[ $dir != *[[:space:]]* && $dir != *'%'* ]] || die "--dir must not contain spaces or %"
    [[ -z $want_iface || $want_iface =~ ^[A-Za-z0-9_.-]+$ ]] || die "invalid --iface"
    for command in ip systemctl; do
        command -v "$command" >/dev/null || die "missing command: $command"
    done

    # The hub's address on the BMC's own network: the route to the BMC, with no gateway.
    local route iface addr
    route=$(ip -4 -o route get "$bmc" 2>/dev/null) || die "no route to $bmc"
    [[ $route != *" via "* ]] || die "the route to $bmc goes through a gateway ($route); the share must be " \
        "on the BMC's own network (e.g. end0.10)"
    [[ $route =~ \ dev\ ([^ ]+) ]] && iface=${BASH_REMATCH[1]} || die "cannot read the interface from: $route"
    [[ $route =~ \ src\ ([0-9.]+) ]] && addr=${BASH_REMATCH[1]} || die "cannot read the hub's address from: $route"
    [[ $iface != lo && $iface != tailscale* ]] || die "the route to $bmc uses $iface, not the BMC's network"
    [[ -z $want_iface || $iface == "$want_iface" ]] || die "the route to $bmc uses $iface, not $want_iface"

    read_state
    if ! command -v smbd >/dev/null; then
        install_samba
    fi
    local smbd
    smbd=$(command -v smbd) || die "smbd is still missing"
    command -v testparm >/dev/null || die "missing command: testparm (package samba-common-bin)"
    quiet_distro_samba

    install -d -m 0755 "$ETC_DIR" "$UNIT_DIR" "$(dirname "$LOG_FILE")"
    install -d -m 0700 "$LIB_DIR" "$LIB_DIR/state" "$LIB_DIR/cache" "$LIB_DIR/private"
    # testparm checks that the lock directory exists; the unit's RuntimeDirectory makes it at start.
    install -d -m 0755 "$RUN_DIR"
    local tmp="$CONF.tmp.$$" changed=0
    smb_conf > "$tmp"
    if ! testparm -s "$tmp" >/dev/null 2>"$tmp.err"; then
        cat "$tmp.err" >&2
        rm -f "$tmp" "$tmp.err"
        die "testparm rejected the generated Samba config"
    fi
    rm -f "$tmp.err"
    if cmp -s "$tmp" "$CONF"; then
        rm -f "$tmp"
    else
        chmod 0644 "$tmp"
        mv -f "$tmp" "$CONF"
        changed=1
    fi
    tmp="$UNIT_FILE.tmp.$$"
    unit_text > "$tmp"
    if cmp -s "$tmp" "$UNIT_FILE"; then
        rm -f "$tmp"
    else
        chmod 0644 "$tmp"
        mv -f "$tmp" "$UNIT_FILE"
        systemctl daemon-reload
        changed=1
    fi
    write_state
    systemctl enable --quiet "$UNIT"
    if (( changed )) || ! systemctl is-active --quiet "$UNIT"; then
        systemctl restart "$UNIT"
        say "kvm-vmedia-smb (re)started"
    else
        say "nothing changed; kvm-vmedia-smb keeps running"
    fi
    say "share [$name] = $dir, read-only, SMB1 guest, on $addr ($iface), for $bmc only"
    echo "In the hub's /etc/kvm/bmc-targets.ini, in that BMC's section:"
    echo "  vmedia_sources = smb://$addr/$name/"
    echo "Images the BMC can use now:"
    list_images "$dir" "$addr" "$name"
}

cmd_status() {
    read_state
    if [[ ! -f $STATE ]]; then
        say "not set up (no $STATE)"
        return 3
    fi
    echo "BMC $BMC; share [$NAME] = $DIR on $ADDR ($IFACE); Samba installed by this script: $INSTALLED_SAMBA"
    local active enabled
    active=$(systemctl is-active "$UNIT" 2>/dev/null || true)
    enabled=$(systemctl is-enabled "$UNIT" 2>/dev/null || true)
    echo "$UNIT: ${active:-unknown}, ${enabled:-unknown}"
    if command -v ss >/dev/null; then
        if [[ "$(ss -Htln "sport = :445" 2>/dev/null || true)" == *"$ADDR:445"* ]]; then
            echo "listening on $ADDR:445"
        else
            echo "NOT listening on $ADDR:445"
        fi
    fi
    echo "Images:"
    list_images "$DIR" "$ADDR" "$NAME"
    if [[ -r $LOG_FILE ]]; then
        echo "Last lines of $LOG_FILE:"
        tail -n 5 "$LOG_FILE"
    fi
    [[ $active == active ]]
}

cmd_undo() {
    need_root
    read_state
    if unit_known "$UNIT" || [[ -e $UNIT_FILE ]]; then
        systemctl disable --now "$UNIT" >/dev/null 2>&1 || true
    fi
    if [[ -e $UNIT_FILE ]]; then
        rm -f "$UNIT_FILE"
        systemctl daemon-reload
    fi
    rm -f "$CONF"
    [[ $LIB_DIR == */kvm-vmedia-smb ]] && rm -rf -- "$LIB_DIR"
    if [[ $INSTALLED_SAMBA == 1 ]]; then
        local unit
        for unit in "${DISTRO_UNITS[@]}"; do
            systemctl unmask "$unit" >/dev/null 2>&1 || true
        done
        say "removing Samba, which setup installed (its dependencies stay; apt-get autoremove lists them)"
        DEBIAN_FRONTEND=noninteractive apt-get remove -y samba || die "apt-get remove samba failed"
    fi
    rm -f "$STATE"
    say "removed the BMC share; its log stays in $LOG_FILE. Remove vmedia_sources from bmc-targets.ini too."
}

case "${1:-}" in
    setup) shift; cmd_setup "$@" ;;
    status) shift; cmd_status "$@" ;;
    undo) shift; cmd_undo "$@" ;;
    *) usage ;;
esac
