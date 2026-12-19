#!/bin/sh
# Package the three completed rescue snapshots into the bounded DISK05 handoff archive.
# This helper reads WORK_DIR/TARGET_ALIAS/{inventory,edac,clock}.json only. It writes
# its scratch files and archive outside that work tree; it never mounts, unmounts or
# writes the work filesystem.
set -eu

fail() {
    printf 'export-rescue-report: %s\n' "$*" >&2
    exit 1
}

usage() {
    printf 'Usage: export_rescue_report.sh WORK_DIR TARGET_ALIAS OUTPUT.tar\n' >&2
    printf 'WORK_DIR and OUTPUT.tar must be absolute paths; OUTPUT.tar must be outside WORK_DIR.\n' >&2
    exit 2
}

canonical_path() {
    case "$1" in
        /*) ;;
        *) return 1 ;;
    esac
    case "$1/" in
        *'/../'* | *'/./'*) return 1 ;;
    esac
    case "$1" in
        *'//'*) return 1 ;;
        /) ;;
        */) return 1 ;;
    esac
}

check_no_symlinks() {
    canonical_path "$1" || fail "Invalid absolute directory path: $1"
    path_rest=${1#/}
    path_prefix=
    while [ -n "$path_rest" ]; do
        path_component=${path_rest%%/*}
        path_prefix=$path_prefix/$path_component
        [ ! -L "$path_prefix" ] || fail "Refusing symlink directory: $path_prefix"
        case "$path_rest" in
            */*) path_rest=${path_rest#*/} ;;
            *) path_rest= ;;
        esac
    done
}

valid_utc_seconds() {
    printf '%s\n' "$1" | LC_ALL=C grep -Eq '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$'
}

snapshot_observed_at() {
    value=$(sed -n 's/.*"observed_at":"\([^"]*\)".*/\1/p' "$1" | head -n 1)
    if ! valid_utc_seconds "$value"; then
        return 1
    fi
    printf '%s\n' "$value"
}

[ "$#" -eq 3 ] || usage
WORK_DIR=$1
TARGET_ID=$2
OUTPUT=$3

case "$WORK_DIR" in /*) ;; *) fail "WORK_DIR must be an absolute path" ;; esac
case "$OUTPUT" in /*) ;; *) fail "OUTPUT.tar must be an absolute path" ;; esac
printf '%s\n' "$TARGET_ID" | LC_ALL=C grep -Eq '^[a-z0-9][a-z0-9_-]{0,63}$' \
    || fail "TARGET_ALIAS must be a safe lowercase slug"
check_no_symlinks "$WORK_DIR"
[ -d "$WORK_DIR" ] || fail "Work directory does not exist: $WORK_DIR"
work_physical=$(cd -P "$WORK_DIR" 2>/dev/null && pwd -P) || fail "Cannot resolve work directory"
target_dir=$work_physical/$TARGET_ID
[ -d "$target_dir" ] && [ ! -L "$target_dir" ] || fail "Missing or unsafe target directory"

out_dir=${OUTPUT%/*}
out_base=${OUTPUT##*/}
[ -n "$out_dir" ] || out_dir=/
[ "$out_dir" != "$OUTPUT" ] && [ -n "$out_base" ] && [ "$out_base" != . ] && [ "$out_base" != .. ] \
    || fail "OUTPUT.tar must name a file"
[ -d "$out_dir" ] || fail "Output directory does not exist: $out_dir"
check_no_symlinks "$out_dir"
out_dir_physical=$(cd -P "$out_dir" 2>/dev/null && pwd -P) || fail "Cannot resolve output directory"
case "$out_dir_physical" in
    "$work_physical" | "$work_physical"/*)
        fail "OUTPUT.tar must stay outside the work storage tree" ;;
esac
[ ! -e "$OUTPUT" ] && [ ! -L "$OUTPUT" ] || fail "Output archive already exists: $OUTPUT"

for kind in inventory edac clock; do
    source_file=$target_dir/$kind.json
    [ -f "$source_file" ] && [ ! -L "$source_file" ] || fail "Missing or unsafe completed $kind.json"
    size=$(wc -c < "$source_file" | tr -d '[:space:]')
    case "$size" in
        '' | *[!0-9]*) fail "Cannot measure $kind.json" ;;
    esac
    [ "$size" -gt 0 ] && [ "$size" -le 8192 ] || fail "$kind.json is empty or exceeds 8192 bytes"
done

tmp=$(mktemp -d /tmp/rescue-report.XXXXXX) || fail "Cannot create temporary staging directory"
trap 'rm -rf -- "$tmp"' EXIT HUP INT TERM

for kind in inventory edac clock; do
    cp "$target_dir/$kind.json" "$tmp/$kind.json" || fail "Cannot copy completed $kind.json"
    size=$(wc -c < "$tmp/$kind.json" | tr -d '[:space:]')
    [ "$size" -gt 0 ] && [ "$size" -le 8192 ] || fail "$kind.json changed outside the size bound"
done

if command -v sha256sum >/dev/null 2>&1; then
    digest_command=sha256sum
elif command -v openssl >/dev/null 2>&1; then
    digest_command=openssl
else
    fail "Neither sha256sum nor openssl is available"
fi

entries=
inventory_observed=
edac_observed=
clock_observed=
for kind in inventory edac clock; do
    size=$(wc -c < "$tmp/$kind.json" | tr -d '[:space:]')
    if [ "$digest_command" = sha256sum ]; then
        digest=$(sha256sum "$tmp/$kind.json" | awk '{print $1}')
    else
        digest=$(openssl dgst -sha256 -r "$tmp/$kind.json" | awk '{print $1}')
    fi
    printf '%s\n' "$digest" | LC_ALL=C grep -Eq '^[0-9a-f]{64}$' || fail "Cannot digest $kind.json"
    observed=$(snapshot_observed_at "$tmp/$kind.json") || fail "$kind.json lacks a bounded UTC observed_at"
    case "$kind" in
        inventory) inventory_observed=$observed ;;
        edac) edac_observed=$observed ;;
        clock) clock_observed=$observed ;;
    esac
    entry=$(printf '{"kind":"%s","path":"%s.json","size":%s,"sha256":"%s"}' \
        "$kind" "$kind" "$size" "$digest")
    if [ -z "$entries" ]; then
        entries=$entry
    else
        entries=$entries,$entry
    fi
done

# The three payloads are collected in one deliberate quiescent interval. ISO UTC seconds
# sort chronologically, so the bundle observation time is the newest component observation.
observed_at=$(printf '%s\n' "$inventory_observed" "$edac_observed" "$clock_observed" | LC_ALL=C sort | tail -n 1)
valid_utc_seconds "$observed_at" || fail "Cannot derive the bundle observation time"
{
    printf '{"format":"kvm-rescue-report/v1","target_alias":"%s","observed_at":"%s","files":[' \
        "$TARGET_ID" "$observed_at"
    printf '%s' "$entries"
    printf ']}\n'
} > "$tmp/manifest.json" || fail "Cannot write manifest"
[ "$(wc -c < "$tmp/manifest.json" | tr -d '[:space:]')" -le 8192 ] || fail "Manifest exceeds 8192 bytes"

tar -cf "$tmp/archive.tar" -C "$tmp" manifest.json inventory.json edac.json clock.json \
    || fail "Cannot create bounded tar archive"
archive_size=$(wc -c < "$tmp/archive.tar" | tr -d '[:space:]')
[ "$archive_size" -gt 0 ] && [ "$archive_size" -le 65536 ] || fail "Archive exceeds 65536 bytes"
chmod 600 "$tmp/archive.tar" || fail "Cannot protect archive"
[ ! -e "$OUTPUT" ] && [ ! -L "$OUTPUT" ] || fail "Output archive appeared while packaging: $OUTPUT"
mv "$tmp/archive.tar" "$OUTPUT" || fail "Cannot publish output archive"
trap - EXIT HUP INT TERM
rm -rf -- "$tmp"
printf 'Rescue report archive written: %s\n' "$OUTPUT"
