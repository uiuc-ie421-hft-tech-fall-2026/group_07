#!/usr/bin/env bash
# Install a copy of the project as a release and make it the running one.
#
#   sudo activate_release.sh SOURCE_DIR NAME   copy SOURCE_DIR to /opt/pikvm-releases/NAME, build it,
#                                              point /opt/pikvm at it, restart what runs from it
#   sudo activate_release.sh --rollback        point /opt/pikvm back at the release before
#   activate_release.sh --list                 releases, and which one is running
#
# scripts/deploy_to_hub.sh runs this for a commit from a development machine. Releases are root-owned
# copies nobody edits, so the hub always runs exactly a commit. Whatever /opt/pikvm pointed at before
# (an install.sh checkout, say) is left where it is; --rollback returns to it.
set -euo pipefail

RELEASES=${RELEASES_DIR:-/opt/pikvm-releases}
LINK=${PIKVM_LINK:-/opt/pikvm}
STATE=${STATE_DIR:-/var/lib/kvm}
CONFIG=${CONFIG_DIR:-/etc/kvm}
UNIT_DIR=${UNIT_DIR:-/etc/systemd/system}
SYSTEMCTL=${SYSTEMCTL:-systemctl}
MAKE=${MAKE:-make}
KEEP=${KEEP_RELEASES:-5}
CADDY_REFRESH=${CADDY_REFRESH:-1}

# Services that run from /opt/pikvm, in the order they restart, and the paths whose change needs each
# one restarted: everything it reads when it starts. A running service keeps the old release as its
# working directory, so web/ changes need kvm-web restarted too, and start_stream.sh loads MediaMTX,
# its config and the EDID once. kvm-usb comes before kvm-web, which restarts after it (restart_changed).
SERVICES=(kvm-usb kvm-web kvm-stream kvm-hub kvm-hub-net kvm-bmc kvm-bmc-video kvm-netboot kvm-boot-http)
declare -A WATCH=(
    [kvm-web]="build/kvm-web web config/hid_mappings.csv"
    [kvm-stream]="scripts/start_stream.sh scripts/stream_loop.sh scripts/init_csi.sh bin/mediamtx config/mediamtx.yml config/edid.txt"
    [kvm-usb]="scripts/usb_gadget.sh"
    [kvm-hub]="services/kvm-hub services/kvm-mcp agent/triage.py"
    [kvm-hub-net]="services/kvm-mcp/hub_network.py"
    [kvm-bmc]="services/kvm-bmc services/kvm-mcp"
    [kvm-bmc-video]="services/kvm-bmc-video services/kvm-mcp"
    [kvm-netboot]="scripts/netboot_setup.sh"
    [kvm-boot-http]="scripts/boot_asset_server.py"
)
UNITS=(kvm-stream kvm-usb kvm-web kvm-nbd kvm-netboot kvm-boot-http kvm-bmc kvm-bmc-video kvm-hub kvm-hub-net)
UNITS_CHANGED=()   # filled by install_units: a running service with a new unit file restarts too

die() { echo "activate_release: $*" >&2; exit 1; }
current() { readlink -f "$LINK" 2>/dev/null || true; }

switch_to() {
    local target=$1 tmp="$LINK.new.$$"
    ln -sfn "$target" "$tmp"
    mv -Tf "$tmp" "$LINK"
}

# Restart running services whose files or unit differ between two trees (all of them if either is
# unknown). kvm-usb's restart rebuilds the USB gadget, but kvm-web keeps writing keyboard and mouse
# reports to the HID devices it opened when it started, so a running kvm-web restarts after kvm-usb.
restart_changed() {
    local old=$1 new=$2 svc path changed restarted=()
    for svc in "${SERVICES[@]}"; do
        "$SYSTEMCTL" is-active --quiet "$svc" 2>/dev/null || continue
        changed=0
        if [[ -z "$old" || ! -d "$old" || " ${UNITS_CHANGED[*]} " == *" $svc "* ]]; then
            changed=1
        elif [[ $svc == kvm-web && " ${restarted[*]} " == *" kvm-usb "* ]]; then
            changed=1
        else
            for path in ${WATCH[$svc]}; do
                if ! diff -rq --exclude=__pycache__ "$old/$path" "$new/$path" >/dev/null 2>&1; then
                    changed=1
                    break
                fi
            done
        fi
        if [[ $changed == 1 ]]; then
            echo "Restarting $svc"
            "$SYSTEMCTL" restart "$svc" || echo "Warning: $svc did not restart; see journalctl -u $svc" >&2
            restarted+=("$svc")
        fi
    done
}

install_units() {
    local dir=$1 unit
    UNITS_CHANGED=()
    for unit in "${UNITS[@]}"; do
        [[ -f "$dir/system/$unit.service" ]] || continue
        if ! cmp -s "$dir/system/$unit.service" "$UNIT_DIR/$unit.service"; then
            install -m 644 "$dir/system/$unit.service" "$UNIT_DIR/$unit.service"
            echo "Updated $unit.service"
            UNITS_CHANGED+=("$unit")
        fi
    done
    if (( ${#UNITS_CHANGED[@]} )); then
        "$SYSTEMCTL" daemon-reload
    fi
}

# kvm-bmc-video gets the password files in $CONFIG/secrets as systemd credentials, and a unit
# whose LoadCredential= folder is missing fails to start. Make it, root only, before any unit can
# start; one already there is left as it is.
make_secrets_dir() {
    [[ -d "$CONFIG/secrets" ]] || (umask 077 && mkdir -p "$CONFIG/secrets")
}

refresh_caddy() {
    [[ $CADDY_REFRESH == 1 ]] || return 0
    bash "$LINK/scripts/hub_refresh.sh" || echo "Warning: Caddy config not refreshed; the old one stays" >&2
}

list() {
    local cur
    cur=$(current)
    echo "running: ${cur:-nothing}"
    [[ -f "$RELEASES/previous" ]] && echo "previous: $(cat "$RELEASES/previous")"
    [[ -d "$RELEASES" ]] || return 0
    local d
    for d in $(ls -1t "$RELEASES"); do
        [[ -f "$RELEASES/$d/.release" ]] || continue
        printf '%s %s  %s\n' "$([[ "$RELEASES/$d" == "$cur" ]] && echo '*' || echo ' ')" "$d" \
            "$(sed -n 's/^installed=//p' "$RELEASES/$d/.release")"
    done
}

prune() {
    local cur prev d n=0
    cur=$(current)
    prev=$(cat "$RELEASES/previous" 2>/dev/null || true)
    for d in $(ls -1t "$RELEASES"); do
        [[ -f "$RELEASES/$d/.release" ]] || continue
        n=$((n + 1))
        (( n > KEEP )) || continue
        [[ "$RELEASES/$d" == "$cur" || "$RELEASES/$d" == "$prev" ]] && continue
        echo "Removing old release $d"
        rm -rf -- "${RELEASES:?}/$d"
    done
}

# Runtime files kvm-web writes under its working directory live outside releases.
link_state() {
    local dir=$1 old
    install -d -m 0700 "$STATE/uploads"
    old=$(current)
    if [[ -n "$old" && -d "$old/uploads" && ! -L "$old/uploads" ]] && [[ -z "$(ls -A "$STATE/uploads")" ]]; then
        cp -a "$old/uploads/." "$STATE/uploads/" 2>/dev/null || true
    fi
    rm -rf -- "$dir/uploads"
    ln -s "$STATE/uploads" "$dir/uploads"
}

case "${1:-}" in
    --list) list; exit 0 ;;
    --rollback)
        [[ -f "$RELEASES/previous" ]] || die "no previous release recorded"
        target=$(cat "$RELEASES/previous")
        [[ -d "$target" ]] || die "previous release $target is gone"
        old=$(current)
        echo "Rolling back: $old -> $target"
        make_secrets_dir
        switch_to "$target"
        printf '%s\n' "$old" > "$RELEASES/previous"
        install_units "$target"
        restart_changed "$old" "$target"
        refresh_caddy
        exit 0 ;;
    -h|--help|"") sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
esac

SRC=$(readlink -f "$1")
NAME=${2:-}
[[ -n "$NAME" && "$NAME" =~ ^[A-Za-z0-9._-]+$ ]] || die "NAME must be letters, digits, dot, dash or underscore"
[[ -f "$SRC/Makefile" && -d "$SRC/services/kvm-hub" ]] || die "$SRC does not look like the project"
[[ $(id -u) == 0 || -n "${ALLOW_NON_ROOT:-}" ]] || die "run as root (sudo)"

install -d -m 0755 "$RELEASES"
DEST="$RELEASES/$NAME"
OLD=$(current)
[[ "$DEST" != "$OLD" ]] || die "$NAME is already running"

if [[ ! -f "$DEST/.release" ]]; then
    work="$RELEASES/.$NAME.partial"
    rm -rf -- "$work"
    cp -a "$SRC" "$work"
    rm -rf -- "$work/build" "$work/.git"
    chown -R root:root "$work" 2>/dev/null || true
    echo "Building $NAME..."
    (cd "$work" && "$MAKE" >/dev/null)
    ln -sfn ../config/hid_mappings.csv "$work/web/hid_mappings.csv"
    chmod 0755 "$work"/scripts/*.sh "$work/scripts/netboot_control.py" 2>/dev/null || true
    link_state "$work"
    printf 'name=%s\ninstalled=%s\nsource=%s\n' "$NAME" "$(date -Is)" "$SRC" > "$work/.release"
    rm -rf -- "$DEST"
    mv -T "$work" "$DEST"
else
    echo "Release $NAME already built; switching to it"
fi

echo "Switching $LINK: ${OLD:-nothing} -> $DEST"
make_secrets_dir
[[ -z "$OLD" ]] || printf '%s\n' "$OLD" > "$RELEASES/previous"
switch_to "$DEST"
install_units "$DEST"
restart_changed "$OLD" "$DEST"
refresh_caddy
prune
echo "Running $NAME. Undo with: sudo $DEST/scripts/activate_release.sh --rollback"
