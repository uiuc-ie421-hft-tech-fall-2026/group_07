#!/bin/sh
# Prepare the signed APK repository needed by the isolated rescue boot.
# Run as root inside a disposable Alpine 3.24.3 x86_64 container, for example:
#   docker run --rm --platform linux/amd64 -v "$PWD:/source:ro" \
#     -v "$PWD/staging:/output" alpine:3.24.3 \
#     sh /source/stage-packages.sh /output/packages
# The destination must not exist. No packages are installed into the host root.
# The release is pinned; the stable repository changes over time. Retain the
# output and its manifest to reproduce the exact resolved dependency snapshot.

set -eu
LC_ALL=C
export LC_ALL

release=3.24.3
arch=x86_64
repository=https://dl-cdn.alpinelinux.org/alpine/v3.24/main
base_package=alpine-base=3.24.3-r0

fail() {
    printf 'stage-packages: %s\n' "$*" >&2
    exit 1
}

usage() {
    printf 'Usage: %s OUTPUT_DIRECTORY\n' "$0"
    printf 'Run as root in disposable Alpine %s %s; destination must not exist.\n' "$release" "$arch"
}

if [ "$#" -eq 1 ] && { [ "$1" = --help ] || [ "$1" = -h ]; }; then
    usage
    exit 0
fi
[ "$#" -eq 1 ] || { usage >&2; exit 2; }
[ -n "$1" ] || fail 'output directory cannot be empty'
case "$1" in -*) fail 'use an absolute path or ./ prefix for output';; esac
[ ! -e "$1" ] && [ ! -L "$1" ] || fail 'output already exists; choose a new directory'
[ -r /etc/alpine-release ] || fail "Alpine $release is required"
[ "$(cat /etc/alpine-release)" = "$release" ] || fail "Alpine $release is required"
[ "$(id -u)" -eq 0 ] || fail 'run as root inside a disposable Alpine container'
for command in apk wget sha256sum mktemp cmp mv; do
    command -v "$command" >/dev/null 2>&1 || fail "missing required command: $command"
done
[ "$(apk --print-arch)" = "$arch" ] || fail "Alpine $arch is required"
[ -d /etc/apk/keys ] || fail 'Alpine package signing keys are missing'

parent=$(dirname -- "$1")
name=$(basename -- "$1")
case "$name" in ''|.|..) fail 'invalid output directory';; esac
[ -d "$parent" ] || fail 'output parent directory must already exist'
parent=$(cd -- "$parent" && pwd -P)
output=$parent/$name
# APK repository files use line-based paths. Keep staging paths unambiguous.
case "$output" in *'
'*) fail 'newlines are not allowed in output paths';; esac

work=$(mktemp -d "$parent/.alpine-packages.XXXXXX")
cleanup() { rm -rf -- "$work"; }
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM HUP
payload=$work/packages
resolve_root=$work/resolve
verify_root=$work/verify
mkdir -p "$payload/$arch" "$resolve_root/etc/apk/keys" "$verify_root/etc/apk/keys"
cp /etc/apk/keys/*.pub "$resolve_root/etc/apk/keys/"
cp /etc/apk/keys/*.pub "$verify_root/etc/apk/keys/"
printf '%s\n' "$repository" > "$work/remote.repositories"

# Preserve the upstream signed index, without rebuilding or resigning it.
wget -q -O "$payload/$arch/APKINDEX.tar.gz" "$repository/$arch/APKINDEX.tar.gz"

# An empty root avoids depending on any packages installed in the build image.
# openssl is also requested by mkinitfs when modloop verification keys exist.
apk --root "$resolve_root" --arch "$arch" \
    --repositories-file "$work/remote.repositories" --no-cache \
    fetch --recursive --output "$payload/$arch" \
    "$base_package" nfs-utils openssl

# Detect repository movement during staging. The offline installation below
# additionally proves that the signed snapshot matches every selected package.
wget -q -O "$work/index-after.tar.gz" "$repository/$arch/APKINDEX.tar.gz"
cmp -s "$payload/$arch/APKINDEX.tar.gz" "$work/index-after.tar.gz" \
    || fail 'upstream index changed during staging; rerun into a new directory'
printf '%s\n' "$payload" > "$work/local.repositories"
apk --root "$verify_root" --arch "$arch" \
    --repositories-file "$work/local.repositories" --no-network --no-cache \
    --no-scripts add --initdb "$base_package" nfs-utils openssl

# Ensure this was an installation into the empty verification root, rather
# than a successful solver operation that relied on the running container.
[ "$(cat "$verify_root/etc/alpine-release")" = "$release" ] \
    || fail 'offline root has the wrong Alpine release'
# BusyBox creates /sbin/init in a package script, intentionally skipped here.
[ -x "$verify_root/bin/busybox" ] || fail 'offline root lacks BusyBox'
[ -x "$verify_root/sbin/mount.nfs" ] || [ -x "$verify_root/usr/sbin/mount.nfs" ] \
    || fail 'offline root lacks mount.nfs'

index_sha=$(sha256sum "$payload/$arch/APKINDEX.tar.gz")
index_sha=${index_sha%% *}
manifest=$payload/packages.json
{
    printf '{\n  "format_version": 1,\n'
    printf '  "release": "%s",\n  "arch": "%s",\n' "$release" "$arch"
    printf '  "repository": "%s",\n' "$repository"
    printf '  "requested_packages": ["%s", "nfs-utils", "openssl"],\n' "$base_package"
    printf '  "verified_offline": true,\n'
    printf '  "files": {\n    "%s/APKINDEX.tar.gz": "%s"' "$arch" "$index_sha"
    count=0
    for package in "$payload/$arch/"*.apk; do
        [ -f "$package" ] || fail 'no APK packages were fetched'
        filename=${package##*/}
        case "$filename" in *[!A-Za-z0-9._+~-]*) fail "unexpected APK filename: $filename";; esac
        digest=$(sha256sum "$package")
        digest=${digest%% *}
        printf ',\n    "%s/%s": "%s"' "$arch" "$filename" "$digest"
        count=$((count + 1))
    done
    printf '\n  }\n}\n'
} > "$manifest"

# BusyBox mv -T -n refuses replacement or traversal into a destination that
# appears concurrently. A skipped move leaves payload in place and is a failure.
mv -T -n -- "$payload" "$output"
[ ! -e "$payload" ] || fail 'output appeared during staging; existing output was preserved'
printf 'Staged %s signed APK packages in %s\n' "$count" "$output"
printf 'Offline dependency installation and package signatures verified.\n'
