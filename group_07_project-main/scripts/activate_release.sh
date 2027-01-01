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
TMPFILES_DIR=${TMPFILES_DIR:-/etc/tmpfiles.d}
SYSTEMD_TMPFILES=${SYSTEMD_TMPFILES:-systemd-tmpfiles}
SYSTEMCTL=${SYSTEMCTL:-systemctl}
GROUPADD=${GROUPADD:-groupadd}
CHOWN=${CHOWN:-chown}
MAKE=${MAKE:-make}
KEEP=${KEEP_RELEASES:-5}
CADDY_REFRESH=${CADDY_REFRESH:-1}
CURL=${CURL:-curl}
# kvm-web's public login page on loopback (system/kvm-web.service: LISTEN_ADDR, PORT).
READY_URL=${READY_URL:-http://127.0.0.1:8000/login.html}
READY_TIMEOUT=${READY_TIMEOUT:-30}
# Shorter than the units' RestartSec (3 s or more), so a service that died on start is still down.
READY_SETTLE=${READY_SETTLE:-2}

# Services that run from /opt/pikvm, in the order they restart, and the paths whose change needs each
# one restarted: everything it reads when it starts. A running service keeps the old release as its
# working directory, so web/ changes need kvm-web restarted too, and start_stream.sh loads MediaMTX,
# its config and the EDID once. kvm-usb restarts before kvm-web (see restart_services).
SERVICES=(kvm-usb kvm-web kvm-stream kvm-remote-snapshot kvm-hub kvm-hub-net kvm-hub-lan kvm-bmc kvm-bmc-video kvm-thermal-camera kvm-netboot kvm-boot-http kvm-monitor kvm-uplink)
declare -A WATCH=(
    [kvm-web]="build/kvm-web web config/hid_mappings.csv config/gpio_pinout.conf"
    [kvm-stream]="scripts/start_stream.sh scripts/stream_loop.sh scripts/webcam_audio_monitor.py scripts/init_csi.sh bin/mediamtx config/mediamtx.yml config/mediamtx-remote.yml config/mediamtx-webcam.yml config/edid.txt"
    [kvm-remote-snapshot]="scripts/remote_snapshot_loop.sh"
    [kvm-usb]="scripts/usb_gadget.sh"
    [kvm-hub]="services/kvm-hub services/kvm-mcp agent/triage.py"
    [kvm-hub-net]="services/kvm-mcp/hub_network.py"
    [kvm-hub-lan]="services/kvm-mcp/hub_network.py"
    [kvm-bmc]="services/kvm-bmc services/kvm-mcp"
    [kvm-bmc-video]="services/kvm-bmc-video services/kvm-mcp"
    [kvm-thermal-camera]="services/kvm-thermal-camera"
    [kvm-netboot]="scripts/netboot_setup.sh"
    [kvm-boot-http]="scripts/boot_asset_server.py"
    [kvm-monitor]="services/kvm-monitor"
    [kvm-uplink]="scripts/uplink_failover.py"
)
# Services that exit 0 at once, which is not a failed start, when their config in /etc leaves them
# nothing to run: kvm-hub-net in single-port mode (hub_network.py apply), kvm-hub-lan without
# iptables, kvm-monitor with ENABLED=0.
MAY_EXIT=(kvm-hub-net kvm-hub-lan kvm-monitor)
# Timers that are on by default, as install.sh has them: enabled the first time a release installs the
# unit file, and never again, so one a person disabled stays off. kvm-storage only reads local disk
# health. kvm-routine only reads the BMCs (docs/ROUTINE-CHECKS.md); its own setting, ENABLED in
# /etc/kvm/routine.conf, turns it off.
ENABLE_ON_FIRST_INSTALL=(kvm-storage.timer kvm-routine.timer)
UNITS_CHANGED=()   # filled by install_units: a running service with a new unit file restarts too
UNITS_FIRST=()     # filled by install_units: unit filenames this call installed where none existed
UNIT_STATE_BEFORE= # snapshots of same-named units as they were before this activation
WAS_ACTIVE=()      # filled by note_active before the switch
WEB_ANSWERED=0     # set by note_active: kvm-web answered on loopback before the switch
RESTARTED=()       # filled by restart_services

die() { echo "activate_release: $*" >&2; exit 1; }
# The release that is running: where the link leads. Empty when it leads to no folder (a hub with no
# /opt/pikvm yet, or a broken link), where readlink -f alone can answer with the link's own path.
current() { [[ -d "$LINK" ]] && readlink -f "$LINK" 2>/dev/null; true; }
# A path with its folder resolved and its last part, which may be a link, left alone.
location() { printf '%s/%s\n' "$(readlink -m -- "$(dirname -- "$1")")" "$(basename -- "$1")"; }
# What --rollback returns to; empty when nothing is recorded. Earlier versions of this script recorded
# the link's own path on a first install: that is no release, and pointing $LINK at it would leave a
# link to itself.
previous_release() {
    local prev
    [[ -f "$RELEASES/previous" ]] || return 0
    prev=$(cat "$RELEASES/previous")
    [[ "$(location "$prev")" == "$(location "$LINK")" ]] || printf '%s\n' "$prev"
}

switch_to() {
    local target=$1 tmp="$LINK.new.$$"
    ln -sfn "$target" "$tmp"
    mv -Tf "$tmp" "$LINK"
}

# Remember which services run before the switch. A failed restart leaves a service stopped, and it
# must still be restarted when the old release comes back.
note_active() {
    local svc
    WAS_ACTIVE=()
    for svc in "${SERVICES[@]}"; do
        if "$SYSTEMCTL" is-active --quiet "$svc" 2>/dev/null; then
            WAS_ACTIVE+=("$svc")
        fi
    done
    WEB_ANSWERED=0
    if [[ " ${WAS_ACTIVE[*]} " == *" kvm-web "* ]] && web_answers; then WEB_ANSWERED=1; fi
}

# One request for kvm-web's login page, which needs no session (src/auth.cpp).
web_answers() { "$CURL" -fsS -o /dev/null --max-time 2 "$READY_URL" 2>/dev/null; }

# Restart these services in this order, and add each one tried to RESTARTED. kvm-usb's restart
# rebuilds the USB gadget, but kvm-web keeps writing keyboard and mouse reports to the HID devices it
# opened when it started, so a running kvm-web restarts after kvm-usb even when it is not listed.
# Stops at the first service that does not restart, since its release has failed, unless the first
# argument is --keep-going. Fails if any service did not restart.
restart_services() {
    local keep_going=0 svc failed=0 order=()
    if [[ ${1:-} == --keep-going ]]; then keep_going=1; shift; fi
    for svc in "$@"; do
        order+=("$svc")
        if [[ $svc == kvm-usb && " ${WAS_ACTIVE[*]} " == *" kvm-web "* && " $* " != *" kvm-web "* ]]; then
            order+=(kvm-web)
        fi
    done
    for svc in "${order[@]}"; do
        echo "Restarting $svc"
        RESTARTED+=("$svc")
        if ! "$SYSTEMCTL" restart "$svc"; then
            echo "activate_release: $svc did not restart; see journalctl -u $svc" >&2
            failed=1
            [[ $keep_going == 1 ]] || break
        fi
    done
    return "$failed"
}

# Restart the services that were running whose files or unit differ between two trees (all of them
# if either is unknown), in SERVICES order. Further arguments go to restart_services.
restart_changed() {
    local old=$1 new=$2 svc path changed list=()
    shift 2
    for svc in "${WAS_ACTIVE[@]}"; do
        changed=0
        if [[ -z "$old" || ! -d "$old" || " ${UNITS_CHANGED[*]} " == *" $svc "* ]]; then
            changed=1
        else
            for path in ${WATCH[$svc]}; do
                # A watched file that neither release has is not a change.
                [[ -e "$old/$path" || -e "$new/$path" ]] || continue
                if ! diff -rq --exclude=__pycache__ "$old/$path" "$new/$path" >/dev/null 2>&1; then
                    changed=1
                    break
                fi
            done
        fi
        if [[ $changed == 1 ]]; then list+=("$svc"); fi
    done
    restart_services "$@" "${list[@]}"
}

# The services just restarted still run, and kvm-web answers on loopback if it was restarted or
# answered before the switch; one that was already wedged, or listens elsewhere, and was left alone
# does not hold up every deploy. systemctl restart returns as soon as a Type=simple service is
# forked, so a service that dies on start looks active at first: check after READY_SETTLE, while it
# is failed or waiting to restart.
verify_running() {
    local svc down=() deadline
    if (( ${#RESTARTED[@]} )); then
        sleep "$READY_SETTLE"
        for svc in "${RESTARTED[@]}"; do
            if "$SYSTEMCTL" is-active --quiet "$svc" 2>/dev/null; then continue; fi
            if exited_cleanly "$svc"; then
                echo "Note: $svc exited cleanly after its restart; its config leaves it nothing to run"
                continue
            fi
            down+=("$svc")
        done
        if (( ${#down[@]} )); then
            echo "activate_release: not running after its restart: ${down[*]} (see journalctl -u ${down[0]})" >&2
            return 1
        fi
    fi
    if [[ " ${RESTARTED[*]} " != *" kvm-web "* && $WEB_ANSWERED != 1 ]]; then
        if [[ " ${WAS_ACTIVE[*]} " == *" kvm-web "* ]]; then
            echo "Note: kvm-web, not restarted, did not answer $READY_URL before the switch either" >&2
        fi
        return 0
    fi
    deadline=$((SECONDS + READY_TIMEOUT))
    until web_answers; do
        if (( SECONDS >= deadline )); then
            echo "activate_release: kvm-web does not answer $READY_URL" >&2
            return 1
        fi
        sleep 1
    done
}

# Whether a service in MAY_EXIT has stopped after exiting 0. Any other service that stops after its
# restart has failed, however it exited.
exited_cleanly() {
    [[ " ${MAY_EXIT[*]} " == *" $1 "* ]] &&
        [[ $("$SYSTEMCTL" show -p ActiveState --value "$1" 2>/dev/null) == inactive ]] &&
        [[ $("$SYSTEMCTL" show -p Result --value "$1" 2>/dev/null) == success ]]
}

# Every unit in the tree's system/, as install.sh and uninstall.sh have it. UNITS_CHANGED names a
# service without .service, as SERVICES does.
install_units() {
    local dir=$1 file name first=() is_first
    UNITS_CHANGED=()
    UNITS_FIRST=()
    for file in "$dir"/system/*.service "$dir"/system/*.timer; do
        [[ -f $file ]] || continue
        name=${file##*/}
        if ! cmp -s "$file" "$UNIT_DIR/$name"; then
            is_first=0
            [[ -e "$UNIT_DIR/$name" ]] || is_first=1
            install -m 644 "$file" "$UNIT_DIR/$name"
            if (( is_first )); then
                first+=("$name")
                # Record each successful first install at once: even a later install_units
                # failure still rolls back only what this activation added.
                UNITS_FIRST+=("$name")
            fi
            echo "Updated $name"
            UNITS_CHANGED+=("${name%.service}")
        fi
    done
    if (( ${#UNITS_CHANGED[@]} )); then
        "$SYSTEMCTL" daemon-reload
    fi
    for name in "${first[@]}"; do
        if [[ " ${ENABLE_ON_FIRST_INSTALL[*]} " == *" $name "* ]]; then
            echo "Enabling $name (new, on by default)"
            "$SYSTEMCTL" enable --now "$name" || echo "Warning: could not enable $name" >&2
        fi
    done
    # Folders under /run that services need (/run/kvm), made now and at every boot.
    for file in "$dir"/system/tmpfiles.d/*.conf; do
        [[ -f $file ]] || continue
        name=${file##*/}
        if ! cmp -s "$file" "$TMPFILES_DIR/$name"; then
            install -D -m 644 "$file" "$TMPFILES_DIR/$name"
            echo "Updated tmpfiles.d/$name"
        fi
        "$SYSTEMD_TMPFILES" --create "$TMPFILES_DIR/$name"
    done
}

# The activation may overwrite a same-named unit that already existed. Keep a copy
# before touching UNIT_DIR, so an automatic rollback can restore that prior state
# instead of mistaking the new copy for an administrator's own later edit.
snapshot_unit_state() {
    local dir=$1 file name
    UNIT_STATE_BEFORE=$(mktemp -d "${TMPDIR:-/tmp}/kvm-unit-state.XXXXXXXX") || return 1
    for file in "$dir"/system/kvm-*.timer "$dir"/system/kvm-*.service; do
        [[ -f $file && ! -L $file ]] || continue
        name=${file##*/}
        if [[ -e "$UNIT_DIR/$name" || -L "$UNIT_DIR/$name" ]]; then
            cp -a -- "$UNIT_DIR/$name" "$UNIT_STATE_BEFORE/$name" || return 1
        fi
    done
}

# Restore same-named pre-existing units only while the installed file still exactly
# matches the failed release. A mismatch means someone changed it after activation,
# so the exact-match preservation rule leaves that administrator state alone.
restore_preexisting_units_missing_from() {
    local outgoing=$1 target=$2 file name restored=0 temporary
    [[ -n $UNIT_STATE_BEFORE && -d $UNIT_STATE_BEFORE ]] || return 0
    for file in "$outgoing"/system/kvm-*.timer "$outgoing"/system/kvm-*.service; do
        [[ -f $file && ! -L $file ]] || continue
        name=${file##*/}
        [[ -e "$target/system/$name" || -L "$target/system/$name" ]] && continue
        [[ -e "$UNIT_STATE_BEFORE/$name" || -L "$UNIT_STATE_BEFORE/$name" ]] || continue
        # A matching preinstalled unit was never overwritten; leave it completely alone.
        cmp -s -- "$file" "$UNIT_STATE_BEFORE/$name" && continue
        cmp -s -- "$file" "$UNIT_DIR/$name" || continue
        echo "Restoring $name (pre-existing before failed activation)"
        temporary="$UNIT_STATE_BEFORE/.restore-$name.$$"
        rm -f -- "$temporary"
        if cp -a -- "$UNIT_STATE_BEFORE/$name" "$temporary" &&
           mv -Tf -- "$temporary" "$UNIT_DIR/$name"; then
            restored=1
        else
            echo "Warning: could not restore $name" >&2
        fi
        rm -f -- "$temporary"
    done
    if (( restored )); then "$SYSTEMCTL" daemon-reload; fi
}

# A rollback may return to a release that predates a timer or service. Retire only
# kvm units whose installed file still matches the outgoing release; local units
# with the same name but different contents belong to the administrator.
retire_units_missing_from() {
    local outgoing=$1 target=$2 file name removed=0 selected allowed
    shift 2
    local limited=0
    if [[ "${1:-}" == --only ]]; then limited=1; shift; fi
    for file in "$outgoing"/system/kvm-*.timer "$outgoing"/system/kvm-*.service; do
        [[ -f $file && ! -L $file ]] || continue
        name=${file##*/}
        if (( limited )); then
            selected=0
            for allowed in "$@"; do
                [[ $allowed == "$name" ]] && selected=1 && break
            done
            (( selected )) || continue
        fi
        [[ -e "$target/system/$name" || -L "$target/system/$name" ]] && continue
        cmp -s -- "$file" "$UNIT_DIR/$name" || continue
        echo "Retiring $name (absent from rollback target)"
        "$SYSTEMCTL" disable --now "$name"
        rm -f -- "$UNIT_DIR/$name"
        removed=1
    done
    if (( removed )); then "$SYSTEMCTL" daemon-reload; fi
}

# kvm-bmc-video keeps its dynamic user but must re-read this configuration live. kvmconf is
# its narrow read grant: $CONFIG itself is x-only to the group (0710), enough to reach fixed
# paths without listing the other credentials there; bmc-targets.ini and files in the setgid
# secrets folder are group-readable. Normalize every activation: this may be a host's first
# install, or an operator may have created files since the last one.
prepare_video_config() {
    "$GROUPADD" --system kvmconf 2>/dev/null || true
    install -d "$CONFIG" "$CONFIG/secrets"
    "$CHOWN" root:kvmconf "$CONFIG" "$CONFIG/secrets"
    chmod 0710 "$CONFIG"
    chmod 2750 "$CONFIG/secrets"
    if [[ -f "$CONFIG/bmc-targets.ini" && ! -L "$CONFIG/bmc-targets.ini" ]]; then
        "$CHOWN" root:kvmconf "$CONFIG/bmc-targets.ini"
        chmod 0640 "$CONFIG/bmc-targets.ini"
    fi
    find "$CONFIG/secrets" -type d -exec "$CHOWN" root:kvmconf {} +
    find "$CONFIG/secrets" -type d -exec chmod 2750 {} +
    find "$CONFIG/secrets" -type f -exec "$CHOWN" root:kvmconf {} +
    find "$CONFIG/secrets" -type f -exec chmod 0640 {} +
    if [[ ! -e "$CONFIG/boot_token" ]]; then
        local temporary
        temporary=$(mktemp "$CONFIG/.boot-token.XXXXXXXX")
        chmod 0600 "$temporary"
        if ! openssl rand -hex 32 > "$temporary"; then
            rm -f -- "$temporary"
            return 1
        fi
        mv -n -- "$temporary" "$CONFIG/boot_token"
        rm -f -- "$temporary"
    fi
}

# $CONFIG/gpio_pinout.conf is the operator's release-independent GPIO pinout
# override. Activation must never seed, copy or overwrite its site wiring. Keep
# an existing regular file private to root; contents are the operator's alone.
prepare_gpio_override() {
    local file="$CONFIG/gpio_pinout.conf"
    if [[ -f "$file" && ! -L "$file" ]]; then
        "$CHOWN" root:root "$file"
        chmod 0600 "$file"
    fi
}

# Caddy routes the release's pages and APIs; a release whose Caddy config does not apply has failed.
refresh_caddy() {
    [[ $CADDY_REFRESH == 1 ]] || return 0
    bash "$LINK/scripts/hub_refresh.sh" || {
        echo "activate_release: Caddy config not refreshed (scripts/hub_refresh.sh failed)" >&2
        return 1
    }
}

list() {
    local cur prev
    cur=$(current)
    echo "running: ${cur:-nothing}"
    prev=$(previous_release)
    [[ -z $prev ]] || echo "previous: $prev"
    [[ -d "$RELEASES" ]] || return 0
    local d
    for d in $(newest_first); do
        printf '%s %s  %s\n' "$([[ "$RELEASES/$d" == "$cur" ]] && echo '*' || echo ' ')" "$d" \
            "$(sed -n 's/^installed=//p' "$RELEASES/$d/.release")"
    done
}

# One activation or rollback at a time, or one's switch-back undoes what the other reported done. The
# lock is on fd 9 and goes when this process does, however it ends. What runs under it is wrapped in
# 9>&-, so that nothing it starts inherits the lock and keeps it: bash sets fd 9 aside, close-on-exec,
# for as long as the wrapped commands run.
lock_releases() {
    exec 9>>"$RELEASES/.lock" || die "cannot open $RELEASES/.lock"
    flock -n 9 || die "another activation or rollback is running (lock $RELEASES/.lock); nothing was changed, retry when it has finished"
}

# Release names, newest install first: by the seq= each install records, not the folder's time, which
# moves when the clock is stepped (NTP on a hub without a battery-backed clock). Releases installed
# before seq= was recorded count as older, by folder time.
newest_first() {
    local d seq
    for d in "$RELEASES"/*; do
        [[ -f "$d/.release" ]] || continue
        seq=$(sed -n 's/^seq=\([0-9][0-9]*\)$/\1/p' "$d/.release")
        printf '%s %s %s\n' "${seq:-0}" "$(stat -c %Y "$d")" "${d##*/}"
    done | sort -k1,1nr -k2,2nr | cut -d' ' -f3
}

next_seq() {
    local d seq top=0
    for d in "$RELEASES"/*; do
        [[ -f "$d/.release" ]] || continue
        seq=$(sed -n 's/^seq=\([0-9][0-9]*\)$/\1/p' "$d/.release")
        (( ${seq:-0} > top )) && top=$seq
    done
    echo $((top + 1))
}

# Read one systemd snapshot, including helpers in each managed service's cgroup.
# Never print command lines or paths. An incomplete snapshot must not authorize deletion.
release_references() {
    python3 - "$SYSTEMCTL" "$RELEASES" "${KVM_PROC_ROOT:-/proc}" "${KVM_CGROUP_ROOT:-/sys/fs/cgroup}" <<'PY'
from pathlib import Path
import subprocess
import sys

systemctl, releases, proc, cgroups = sys.argv[1:]


def members(group):
    for raw in (group / "cgroup.procs").read_text().splitlines():
        if not raw.isdecimal() or int(raw) <= 0:
            raise ValueError
        yield raw
    for child in group.iterdir():
        if child.is_dir():
            yield from members(child)


def references():
    root = Path(releases).resolve(strict=True)
    result = subprocess.run([systemctl, "show", "--all", "--property=Id,ActiveState,SubState,MainPID,ControlGroup",
                             "kvm-*.service"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            text=True, check=True, timeout=15)
    for block in result.stdout.strip().split("\n\n"):
        info = dict(line.split("=", 1) for line in block.splitlines())
        if not info["Id"].startswith("kvm-") or not info["Id"].endswith(".service"):
            raise ValueError
        state, sub, pid = info["ActiveState"], info["SubState"], info["MainPID"]
        idle = state in ("inactive", "failed") or (state, sub) == ("active", "exited")
        if not pid.isdecimal() or (pid == "0" and not idle):
            raise ValueError
        pids = {pid} if pid != "0" else set()
        group = info["ControlGroup"]
        if group:
            if not group.startswith("/") or ".." in Path(group).parts or group == "/":
                raise ValueError
            pids.update(members(Path(cgroups) / group.lstrip("/")))
        elif pids:
            raise ValueError
        for member in pids:
            for link in ("cwd", "exe"):
                path = Path(proc) / member / link
                if not path.is_symlink():
                    raise ValueError
                target = path.resolve(strict=True)
                if root in target.parents:
                    yield target.relative_to(root).parts[0]


try:
    for release in sorted(set(references())):
        print(release)
except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError):
    sys.exit(1)
PY
}

prune_candidates() {
    local cur prev d n=0
    cur=$(current)
    [[ -n "$cur" ]] || return 1
    prev=$(previous_release) || return 1
    if [[ -n $prev ]]; then
        prev=$(readlink -f "$prev") || return 1
    fi
    local root ordered
    root=$(readlink -e "$RELEASES") || return 1
    ordered=$(newest_first) || return 1
    while IFS= read -r d; do
        [[ -n "$d" ]] || continue
        [[ "$d" =~ ^[A-Za-z0-9._-]+$ && ! -L "$root/$d" ]] || return 1
        n=$((n + 1))
        (( n > KEEP )) || continue
        [[ "$root/$d" == "$cur" || "$root/$d" == "$prev" ]] && continue
        printf '%s\n' "$d"
    done <<< "$ordered"
}

prune() {
    local candidates refs d cost
    if ! candidates=$(prune_candidates); then
        echo "Skipping release pruning: cannot determine release ownership" >&2
        return 0
    fi
    [[ -n "$candidates" ]] || return 0
    if ! refs=$(release_references); then
        echo "Skipping release pruning: managed process references unavailable" >&2
        return 0
    fi
    while IFS= read -r d; do
        if [[ $'\n'"$refs"$'\n' == *$'\n'"$d"$'\n'* ]]; then
            cost=$(du -sk -- "$RELEASES/$d" 2>/dev/null | cut -f1) || cost=unknown
            echo "Keeping in-use release $d ($cost KiB)"
            continue
        fi
        echo "Removing old release $d"
        rm -rf -- "${RELEASES:?}/$d"
    done <<< "$candidates"
}

# kvm-web keeps uploads in uploads/ under its working directory; in a release that links to
# $STATE/uploads. Files in a tree's own uploads/ (an install.sh checkout's) are copied there, each
# through a temporary name: a copy that fails stops the activation and never leaves part of a file
# under a real name, and a retry skips what is already there. When a different file of the same name
# is already there, both are kept: the tree's copy is added as NAME.from-previous.EXT. A link is
# copied as a link to the same place, never followed.
migrate_uploads() {
    local old=$1 src name dest tmp
    install -d -m 0700 "$STATE/uploads"
    # What a copy that was killed part way (a dropped SSH session, a power cut) left behind.
    rm -f -- "$STATE/uploads"/.migrating-*
    [[ -n "$old" && -d "$old/uploads" && ! -L "$old/uploads" ]] || return 0
    while IFS= read -r -d '' src; do
        name=${src##*/}
        # kvm-web writes an upload as .upload-XXXXXX and links it to its name when complete.
        [[ $name != .* ]] || continue
        [[ -f $src || -L $src ]] || die "$src is not a file; copy it into $STATE/uploads yourself and retry"
        dest=$STATE/uploads/$name
        if [[ -e $dest || -L $dest ]] && ! same_upload "$src" "$dest"; then
            if [[ $name == *.* ]]; then dest=$STATE/uploads/${name%.*}.from-previous.${name##*.}
            else dest=$STATE/uploads/$name.from-previous; fi
            if [[ -e $dest || -L $dest ]] && ! same_upload "$src" "$dest"; then
                die "$src differs from $STATE/uploads/$name and from $dest; move one aside and retry"
            fi
        fi
        if [[ -e $dest || -L $dest ]]; then continue; fi
        if [[ -L $src ]]; then
            ln -sT -- "$(link_target "$src")" "$dest"
            echo "Linked upload $name as $dest -> $(readlink -- "$dest")"
            continue
        fi
        tmp=$STATE/uploads/.migrating-$name
        if cp -a -- "$src" "$tmp" && [[ $(stat -c %s -- "$src") == $(stat -c %s -- "$tmp") ]] &&
            sync -- "$tmp"; then
            mv -fT -- "$tmp" "$dest"
            echo "Copied upload $name to $dest"
        else
            rm -f -- "$tmp"
            die "could not copy $src into $STATE/uploads; $LINK still points at $old"
        fi
    done < <(find "$old/uploads" -mindepth 1 -maxdepth 1 -print0)
}

# Where an upload link points, as an absolute path: a relative target is read from the folder the
# link is in, so that a copy of the link in $STATE/uploads still points at the same file.
link_target() {
    local target
    target=$(readlink -- "$1")
    if [[ $target != /* ]]; then target=$(realpath -m -s -- "${1%/*}/$target"); fi
    printf '%s\n' "$target"
}

# Whether DEST already holds what migrate_uploads makes of SRC: a link to the same place (links are
# compared, not followed, since a dangling one has nothing to read), or a file with the same bytes.
same_upload() {
    local src=$1 dest=$2
    if [[ -L $src || -L $dest ]]; then
        [[ -L $src && -L $dest && $(link_target "$src") == "$(link_target "$dest")" ]]
    else
        cmp -s -- "$src" "$dest"
    fi
}

# Runtime files kvm-web writes under its working directory live outside releases.
link_state() {
    local dir=$1
    rm -rf -- "$dir/uploads"
    ln -s "$STATE/uploads" "$dir/uploads"
}

case "${1:-}" in
    --list) list; exit 0 ;;
    --rollback)
        [[ -d "$RELEASES" ]] || die "no previous release recorded"
        lock_releases
        {
        [[ -f "$RELEASES/previous" ]] || die "no previous release recorded"
        target=$(previous_release)
        [[ -n "$target" ]] || die "no previous release to roll back to ($RELEASES/previous names none); $LINK is unchanged"
        [[ -d "$target" ]] || die "previous release $target is gone"
        old=$(current)
        echo "Rolling back: $old -> $target"
        prepare_video_config
        prepare_gpio_override
        note_active
        switch_to "$target"
        if [[ -n "$old" ]]; then printf '%s\n' "$old" > "$RELEASES/previous"; else rm -f "$RELEASES/previous"; fi
        install_units "$target"
        retire_units_missing_from "$old" "$target"
        failed=0
        restart_changed "$old" "$target" --keep-going || failed=1
        verify_running || failed=1
        refresh_caddy || failed=1
        [[ $failed == 0 ]] || die "now on $target, but not everything came up (above)"
        exit 0
        } 9>&- ;;
    -h|--help|"") sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
esac

SRC=$(readlink -f "$1")
NAME=${2:-}
[[ -n "$NAME" && "$NAME" =~ ^[A-Za-z0-9._-]+$ ]] || die "NAME must be letters, digits, dot, dash or underscore"
[[ -f "$SRC/Makefile" && -d "$SRC/services/kvm-hub" ]] || die "$SRC does not look like the project"
[[ $(id -u) == 0 || -n "${ALLOW_NON_ROOT:-}" ]] || die "run as root (sudo)"

install -d -m 0755 "$RELEASES"
lock_releases
{ # to the end of the script: see lock_releases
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
    chmod 0755 "$work"/scripts/*.sh "$work/scripts/netboot_control.py" "$work/scripts/iscsi_luns.py" 2>/dev/null || true
    link_state "$work"
    printf 'name=%s\nseq=%s\ninstalled=%s\nsource=%s\n' "$NAME" "$(next_seq)" "$(date -Is)" "$SRC" > "$work/.release"
    rm -rf -- "$DEST"
    mv -T "$work" "$DEST"
else
    echo "Release $NAME already built; switching to it"
fi

# Once the link moves, any failure (a service that does not restart, or an error that stops this
# script) puts back the release that was running, its units and its services, and prunes nothing.
switch_back() {
    local status=$?
    local back=("${RESTARTED[@]}")
    trap - EXIT
    set +e
    [[ $status != 0 ]] || status=1
    if [[ -z "$OLD" || ! -d "$OLD" ]]; then
        echo "activate_release: $NAME did not start, and there is no release to go back to" >&2
        exit "$status"
    fi
    echo "activate_release: $NAME did not start; switching back to $OLD" >&2
    switch_to "$OLD"
    if [[ -n "$PREVIOUS" ]]; then printf '%s\n' "$PREVIOUS" > "$RELEASES/previous"; else rm -f "$RELEASES/previous"; fi
    # Only units first installed by this activation may be removed again. A matching unit that
    # already existed belongs to the administrator or an earlier installation, not to this attempt.
    local added=("${UNITS_FIRST[@]}")
    install_units "$OLD"
    # Restore what this activation overwrote, then remove only what it newly installed.
    # Exact matches distinguish those activation writes from independent administrator edits.
    restore_preexisting_units_missing_from "$DEST" "$OLD"
    retire_units_missing_from "$DEST" "$OLD" --only "${added[@]}"
    rm -rf -- "$UNIT_STATE_BEFORE"
    # Only what was restarted into $NAME needs restarting; everything else never left $OLD.
    RESTARTED=()
    restart_services --keep-going "${back[@]}" && verify_running ||
        echo "activate_release: $OLD did not fully come back either" >&2
    refresh_caddy || echo "activate_release: Caddy keeps the config it had" >&2
    exit "$status"
}

# Every activation, not only a first build: after --rollback to a checkout, kvm-web uploads there again.
migrate_uploads "$OLD"
echo "Switching $LINK: ${OLD:-nothing} -> $DEST"
prepare_video_config
prepare_gpio_override
note_active
# Snapshot before the link, previous-release marker or any unit changes. If this
# preparation itself fails, activation has not started and there is nothing to roll back.
snapshot_unit_state "$DEST"
PREVIOUS=$(cat "$RELEASES/previous" 2>/dev/null || true)
trap 'switch_back 9>&-' EXIT
# With nothing running there is nothing to roll back to, whatever an earlier run recorded.
if [[ -n "$OLD" ]]; then printf '%s\n' "$OLD" > "$RELEASES/previous"; else rm -f "$RELEASES/previous"; fi
switch_to "$DEST"
install_units "$DEST"
restart_changed "$OLD" "$DEST" || switch_back
verify_running || switch_back
refresh_caddy || switch_back
trap - EXIT
rm -rf -- "$UNIT_STATE_BEFORE"
prune
echo "Running $NAME. Undo with: sudo $DEST/scripts/activate_release.sh --rollback"
} 9>&-
