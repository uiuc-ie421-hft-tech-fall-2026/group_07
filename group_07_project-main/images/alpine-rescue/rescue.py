#!/usr/bin/env python3
"""Prepare an independent Alpine rescue bundle; never configure the host."""

import argparse
import gzip
import hashlib
import io
import ipaddress
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sys
import tarfile
import tempfile
import urllib.request

HERE = Path(__file__).resolve().parent
RELEASE = json.loads((HERE / "release.json").read_text())
BOOT_FILES = ("vmlinuz-lts", "initramfs-lts", "modloop-lts")
# RFC 1918 private ranges, plus RFC 6598 shared address space: some campus and
# carrier LANs number their hosts from 100.64.0.0/10, and proxy-mode netboot
# boots targets on that LAN.
PRIVATE = tuple(ipaddress.ip_network(n) for n in
                ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10"))


def series(release):
    """3.24.4 -> 3.24"""
    return ".".join(release.split(".")[:2])


def sha256(path):
    h = hashlib.sha256()
    with path.open("rb") as src:
        for data in iter(lambda: src.read(1024 * 1024), b""):
            h.update(data)
    return h.hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def new_output(path):
    path = Path(os.path.abspath(path))
    if path.exists() or path.is_symlink():
        raise ValueError(f"output already exists: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def publish(stage, output):
    # Recheck after potentially slow downloads. Refuse rather than replacing data.
    if output.exists() or output.is_symlink():
        raise ValueError(f"output already exists: {output}")
    stage.rename(output)


def fetch(output, archive=None):
    output = new_output(output)
    with tempfile.TemporaryDirectory(prefix=".rescue-fetch-", dir=output.parent) as tmp:
        tmp = Path(tmp)
        if archive:
            archive = Path(archive)
        else:
            archive = tmp / "netboot.tar.gz"
            request = urllib.request.Request(RELEASE["url"], headers={"User-Agent": "kvm-rescue/1"})
            with urllib.request.urlopen(request, timeout=60) as src, archive.open("xb") as dst:
                size = 0
                while data := src.read(1024 * 1024):
                    size += len(data)
                    if size > RELEASE["size"]:
                        raise ValueError("upstream archive exceeds pinned size")
                    dst.write(data)
        if archive.stat().st_size != RELEASE["size"] or sha256(archive) != RELEASE["sha256"]:
            raise ValueError("netboot archive does not match the pinned release checksum/size")
        stage = tmp / "assets"
        stage.mkdir()
        found = set()
        # Never extract arbitrary archive paths, symlinks, or device nodes.
        with tarfile.open(archive, "r:gz") as tar:
            for member in tar:
                name = member.name.removeprefix("./")
                base = PurePosixPath(name).name
                if base not in BOOT_FILES:
                    continue
                if name not in (base, "boot/" + base) or not member.isfile() or base in found:
                    raise ValueError("unexpected or duplicate boot artifact in upstream archive")
                with tar.extractfile(member) as src, (stage / base).open("xb") as dst:
                    shutil.copyfileobj(src, dst, 1024 * 1024)
                found.add(base)
        if found != set(BOOT_FILES):
            raise ValueError("release is missing lts kernel/initramfs/modloop")
        write_json(stage / "assets.json", {
            "release": RELEASE["release"], "arch": RELEASE["arch"],
            "source": RELEASE, "files": {n: sha256(stage / n) for n in BOOT_FILES},
        })
        publish(stage, output)
    print(f"Verified boot assets: {output}")


def load_manifest(root, filename, packages=False):
    root = root.resolve(strict=True)
    return check_manifest(root, json.loads((root / filename).read_text()), filename, packages)


def bundle_inputs(bundle):
    """The boot assets and package repository of an earlier bundle, checked against its meta.json.

    Lets a hub that has no Docker or Alpine mirror rebuild the overlay and server files for a new
    address or export, reusing the verified upstream files it already serves.
    """
    bundle = Path(bundle).resolve(strict=True)
    meta = json.loads((bundle / "meta.json").read_text())
    sources = meta.get("sources") if isinstance(meta, dict) else None
    if not isinstance(sources, dict):
        raise ValueError("meta.json: the bundle records no sources")
    assets = check_manifest(bundle, sources.get("assets"), "bundle assets")
    packages = check_manifest((bundle / "repository").resolve(strict=True), sources.get("packages"),
                              "bundle packages", packages=True)
    return assets, packages


def check_manifest(root, meta, filename, packages=False):
    if not isinstance(meta, dict):
        raise ValueError(f"{filename}: manifest must be a JSON object")
    release = meta.get("release")
    if packages:
        # Alpine's v3.24 repository serves only the newest point release, so staged
        # packages may be newer than the pinned netboot archive; same series only.
        matches = isinstance(release, str) and re.fullmatch(r"\d+\.\d+\.\d+", release) is not None \
            and series(release) == series(RELEASE["release"])
    else:
        matches = release == RELEASE["release"]
    if not matches or meta.get("arch") != RELEASE["arch"]:
        raise ValueError(f"{filename}: release/architecture mismatch")
    files = meta.get("files")
    if not isinstance(files, dict) or not files:
        raise ValueError(f"{filename}: missing file checksums")
    if not packages and set(files) != set(BOOT_FILES):
        raise ValueError("assets must contain exactly the lts boot files")
    if packages and ("x86_64/APKINDEX.tar.gz" not in files or not any(n.endswith(".apk") for n in files)):
        raise ValueError("packages require the signed index and dependency APK files")
    for name, checksum in files.items():
        if packages and not re.fullmatch(r"x86_64/(APKINDEX\.tar\.gz|[A-Za-z0-9_.+~\-]+\.apk)", name):
            raise ValueError("unexpected package manifest path")
        path = root / name
        if (not isinstance(checksum, str) or not re.fullmatch(r"[0-9a-f]{64}", checksum)
                or path.is_symlink() or not path.is_file()
                or not path.resolve().is_relative_to(root) or path.stat().st_size == 0
                or sha256(path) != checksum):
            raise ValueError(f"missing, unsafe, or changed artifact: {name}")
    return root, meta


def configuration(source):
    config = dict(source) if isinstance(source, dict) else json.loads(Path(source).read_text())
    required = {"boot_server", "target_ip", "boot_cidr", "target_id"}
    optional = {"nfs_export", "boot_port", "serial_console", "iscsi_iqn"}
    if not isinstance(config, dict) or not required.issubset(config) or set(config) - required - optional:
        raise ValueError("config needs boot_server, target_ip, boot_cidr, target_id, optional nfs_export, boot_port "
                         "serial_console and iscsi_iqn")
    if not all(isinstance(v, str) for v in config.values()):
        raise ValueError("configuration values must be strings")
    net = ipaddress.IPv4Network(config["boot_cidr"], strict=True)
    server = ipaddress.IPv4Address(config["boot_server"])
    target = ipaddress.IPv4Address(config["target_ip"])
    if not any(net.subnet_of(n) for n in PRIVATE) or net.prefixlen > 30:
        raise ValueError("boot_cidr must be a private (RFC 1918) or shared (RFC 6598) IPv4 subnet with host addresses")
    if server == target or any(a not in net or a in (net.network_address, net.broadcast_address) for a in (server, target)):
        raise ValueError("server and target need distinct usable addresses inside boot_cidr")
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", config["target_id"]):
        raise ValueError("target_id must be a lowercase slug, at most 63 characters")
    if "iscsi_iqn" in config:
        iqn = config["iscsi_iqn"]
        if len(iqn) > 223 or not re.fullmatch(r"iqn\.[0-9]{4}-[0-9]{2}\.[a-z0-9][a-z0-9.-]*:[a-z0-9][a-z0-9.:-]*", iqn):
            raise ValueError("iscsi_iqn must be a target IQN from the hub")
    export = config.setdefault("nfs_export", "/srv/kvm-rescue")
    port = config.setdefault("boot_port", "80")
    if not port.isascii() or not port.isdecimal() or not 1 <= int(port) <= 65535:
        raise ValueError("boot_port must be a TCP port between 1 and 65535")
    if not re.fullmatch(r"/(srv|mnt)/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*", export):
        raise ValueError("nfs_export must be a safe directory under /srv or /mnt")
    # Optional: also put the kernel console and a login on this serial port, e.g. ttyS1,115200 for
    # a BMC's serial over LAN (Supermicro X9: COM2), so the agent and IPMI can reach the shell.
    serial = config.get("serial_console")
    if serial is not None and not re.fullmatch(r"ttyS[0-3],(9600|19200|38400|57600|115200)", serial):
        raise ValueError("serial_console must look like ttyS1,115200 (ttyS0 to ttyS3, a standard speed)")
    return config


# Alpine's own /etc/inittab, plus one serial login when serial_console is set (the overlay replaces
# the whole file, so the rest must stay as Alpine ships it).
INITTAB = """::sysinit:/sbin/openrc sysinit
::sysinit:/sbin/openrc boot
::wait:/sbin/openrc default
tty1::respawn:/sbin/getty 38400 tty1
tty2::respawn:/sbin/getty 38400 tty2
tty3::respawn:/sbin/getty 38400 tty3
tty4::respawn:/sbin/getty 38400 tty4
tty5::respawn:/sbin/getty 38400 tty5
tty6::respawn:/sbin/getty 38400 tty6
{serial}::ctrlaltdel:/sbin/reboot
::shutdown:/sbin/openrc shutdown
"""


def serial_parts(config):
    """(device, speed) for serial_console, or None."""
    serial = config.get("serial_console")
    return tuple(serial.split(",")) if serial else None


def overlay(path, config):
    files = {
        "etc/.default_boot_services": (b"", 0o644),
        "etc/hostname": (b"kvm-rescue\n", 0o644),
        "etc/apk/world": (b"alpine-base\nnfs-utils\n", 0o644),
        "etc/kvm-rescue.conf": ((
            f"NFS_SERVER={config['boot_server']}\nNFS_EXPORT={config['nfs_export']}\n"
            f"WORK_DIR=/work\nTARGET_ID={config['target_id']}\nTARGET_IP={config['target_ip']}\n").encode(), 0o644),
        "usr/local/sbin/rescue-work": ((HERE / "runtime/rescue-work").read_bytes(), 0o755),
        "usr/local/sbin/rescue-edac": ((HERE / "runtime/rescue-edac").read_bytes(), 0o755),
        "usr/local/sbin/rescue-inventory": ((HERE / "runtime/rescue-inventory").read_bytes(), 0o755),
        "usr/local/sbin/rescue-inventory-report": ((HERE / "runtime/rescue-inventory-report").read_bytes(), 0o755),
        "usr/local/sbin/rescue-bench": ((HERE / "runtime/rescue-bench").read_bytes(), 0o755),
        "usr/local/sbin/rescue-bench-report": ((HERE / "runtime/rescue-bench-report").read_bytes(), 0o755),
        "usr/local/sbin/rescue-clock": ((HERE / "runtime/rescue-clock").read_bytes(), 0o755),
        **({"etc/inittab": (INITTAB.format(serial=f"{serial_parts(config)[0]}::respawn:/sbin/getty -L "
                                                    f"{serial_parts(config)[1]} {serial_parts(config)[0]} vt100\n").encode(),
                            0o644),
            # busybox login lets root in only on the terminals listed here: Alpine's, plus the port.
            "etc/securetty": (("console\n" + "".join(f"tty{n}\n" for n in range(1, 12)) +
                               f"{serial_parts(config)[0]}\n").encode(), 0o644)}
           if serial_parts(config) else {}),
        "etc/motd": (b"KVM Alpine rescue (RAM root). No target disks are mounted automatically.\n"
                     b"Run rescue-work mount, then rescue-work status before saving to /work.\n"
                     b"Only the NFS work directory persists; changes elsewhere disappear at reboot.\n", 0o644),
    }
    if "iscsi_iqn" in config:
        files["etc/apk/world"] = (b"alpine-base\nopen-iscsi\n", 0o644)
        files["etc/kvm-rescue.conf"] = (files["etc/kvm-rescue.conf"][0] +
                                        f"ISCSI_IQN={config['iscsi_iqn']}\n".encode(), 0o644)
        files["etc/motd"] = (b"RAM rescue. Only /work on the dedicated iSCSI LUN persists.\n"
                             b"Run rescue-work mount and rescue-work status before saving.\n", 0o644)
    # Stable metadata and gzip timestamps make the overlay reproducible.
    with path.open("wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, filename="") as zipped:
        with tarfile.open(fileobj=zipped, mode="w") as tar:
            for name, (data, mode) in sorted(files.items()):
                info = tarfile.TarInfo(name)
                info.size, info.mode, info.mtime = len(data), mode, 0
                info.uid = info.gid = 0
                info.uname = info.gname = "root"
                tar.addfile(info, io.BytesIO(data))


def server_files(stage, config):
    nfs = stage / "nfs"
    nfs.mkdir()
    server, target, export = (config[k] for k in ("boot_server", "target_ip", "nfs_export"))
    (nfs / "kvm-rescue.exports").write_text(
        f"{export} {target}/32(rw,sync,no_subtree_check,all_squash,anonuid=65534,anongid=65534,sec=sys)\n")
    (nfs / "kvm-rescue.conf").write_text(
        f"[nfsd]\nhost={server}\nport=2049\nvers3=n\nvers4=y\nudp=n\ntcp=y\n")
    script = nfs / "prepare-storage.sh"
    script.write_text("""#!/bin/sh
# Run manually on the Pi. Never edits exports, starts services, or changes existing storage.
set -eu
[ "$(id -u)" = 0 ] || { echo 'Run as root on the Pi' >&2; exit 1; }
""" + f"export_dir='{export}'\n" + """part=$export_dir
while [ "$part" != / ]; do
    [ ! -L "$part" ] || { echo 'Refusing a symlink in export path' >&2; exit 1; }
    part=${part%/*}
    [ -n "$part" ] || part=/
done
[ ! -e "$export_dir" ] || { echo 'Export path already exists; inspect and provision it manually' >&2; exit 1; }
mkdir -p "$(dirname "$export_dir")"
mkdir -m 0750 "$export_dir"
chown 65534:65534 "$export_dir"
echo "Created $export_dir; install the reviewed exports/config files separately."
""")
    script.chmod(0o755)
    http_example(stage, config)


def http_example(stage, config):
    server = config["boot_server"]
    # Separate HTTP site, bound only to the boot address. No management/API proxy.
    if config["boot_port"] == "80":
        (stage / "Caddyfile.boot.example").write_text(
            f"http://{server}:80 {{\n    bind {server}\n"
            "    handle_path /rescue/alpine/* {\n"
            "        root * /var/lib/kvm/rescue/alpine\n        file_server\n    }\n"
            "    respond 404\n}\n")


def build(assets, packages, config_path, output, from_bundle=None):
    """Render a bundle from fetched assets and staged packages, or from an earlier bundle.

    With from_bundle, the earlier bundle's upstream files are hard-linked when they are on the same
    filesystem (the files are never changed in place), so a rebuild on the hub's SD card costs
    almost no space; they are copied otherwise. Either way each is checked against its checksum.
    """
    config = configuration(config_path)
    if from_bundle is not None:
        (assets, asset_meta), (packages, package_meta) = bundle_inputs(from_bundle)
    else:
        assets, asset_meta = load_manifest(Path(assets), "assets.json")
        packages, package_meta = load_manifest(Path(packages), "packages.json", packages=True)
    iscsi = "iscsi_iqn" in config
    if iscsi and not any(re.fullmatch(r"x86_64/open-iscsi-[0-9].*\.apk", f) for f in package_meta["files"]):
        raise ValueError("Restage packages with RESCUE_ISCSI=1 before building an iSCSI bundle")
    output = new_output(output)
    with tempfile.TemporaryDirectory(prefix=".rescue-build-", dir=output.parent) as tmp:
        stage = Path(tmp) / "bundle"
        stage.mkdir()
        for root, meta, dest in ((assets, asset_meta, stage), (packages, package_meta, stage / "repository")):
            for name, digest in meta["files"].items():
                target = dest / name
                target.parent.mkdir(parents=True, exist_ok=True)
                linked = False
                if from_bundle is not None:
                    try:
                        os.link(root / name, target, follow_symlinks=False)
                        linked = True
                    except OSError:
                        pass
                if not linked:
                    shutil.copyfile(root / name, target)
                if sha256(target) != digest:
                    raise ValueError(f"artifact changed while copying: {name}")
        overlay(stage / "rescue.apkovl.tar.gz", config)
        boot_host = config["boot_server"] + (":" + config["boot_port"] if config["boot_port"] != "80" else "")
        (stage / "boot.ipxe").write_text(
            # Chained from kvm-web's menu, boot-server and boot-host hold the hub's current address
            # (they follow a new lease with netboot ADDR=auto); booted on its own, the built one.
            f"#!ipxe\nisset ${{boot-server}} || set boot-server {boot_host}\n"
            f"isset ${{boot-host}} || set boot-host {config['boot_server']}\n"
            "set base http://${boot-server}/rescue/alpine\n"
            "kernel ${base}/vmlinuz-lts initrd=initramfs-lts ip=dhcp kvm_rescue_server=${boot-host} "
            + (f"console=tty0 console={config['serial_console']} " if config.get("serial_console") else "") +
            "modules=loop,squashfs,sd-mod,usb-storage "
            "alpine_repo=${base}/repository modloop=${base}/modloop-lts "
            "apkovl=${base}/rescue.apkovl.tar.gz\n"
            "initrd --name initramfs-lts ${base}/initramfs-lts\nboot\n")
        if iscsi:
            http_example(stage, config)
        else:
            server_files(stage, config)
        write_json(stage / "meta.json", {
            "schema_version": 1, "id": "alpine-rescue", "name": "Alpine rescue with iSCSI work storage" if iscsi else "Alpine rescue with NFS work storage",
            "release": RELEASE["release"], "arch": RELEASE["arch"],
            "mode": "ram", "persistence": "iscsi-work" if iscsi else "nfs-work", "config": config,
            "boot": {"type": "ipxe-chain", "url": f"http://{boot_host}/rescue/alpine/boot.ipxe"},
            "hardware_validated": False, "catalog_integration": "manual-registration",
            "sources": {"assets": asset_meta, "packages": package_meta},
            "files": {str(p.relative_to(stage)): sha256(p) for p in sorted(stage.rglob("*")) if p.is_file()},
        })
        publish(stage, output)
    print(f"Prepared standalone rescue bundle: {output}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    get = commands.add_parser("fetch", help="download and verify pinned official Alpine boot assets")
    get.add_argument("--output", required=True, type=Path)
    get.add_argument("--archive", type=Path, help="use an already downloaded, pinned release archive")
    make = commands.add_parser("build", help="verify local inputs and render a standalone bundle")
    for name in ("config", "output"):
        make.add_argument("--" + name, required=True, type=Path)
    make.add_argument("--assets", type=Path, help="fetched boot assets (with --packages)")
    make.add_argument("--packages", type=Path, help="staged package repository (with --assets)")
    make.add_argument("--from-bundle", type=Path,
                      help="reuse the verified boot files and repository of an earlier bundle instead")
    args = parser.parse_args()
    inputs = tuple(getattr(args, name, None) is not None for name in ("assets", "packages", "from_bundle"))
    if args.command == "build" and inputs not in ((True, True, False), (False, False, True)):
        parser.error("build needs either --assets and --packages, or --from-bundle")
    try:
        if args.command == "fetch":
            fetch(args.output, args.archive)
        else:
            build(args.assets, args.packages, args.config, args.output, args.from_bundle)
    except (ValueError, OSError, tarfile.TarError, KeyError, TypeError) as error:
        print(f"rescue: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
