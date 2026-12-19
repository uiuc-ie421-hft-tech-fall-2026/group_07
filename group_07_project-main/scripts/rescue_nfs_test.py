#!/usr/bin/env python3
"""Set up the hub for T9: an NFS work export for one rescue target, a matching rescue bundle, and
the import timers. Run it as root on the hub:

    sudo python3 /opt/pikvm/scripts/rescue_nfs_test.py apply     # set up, or bring up to date
    sudo python3 /opt/pikvm/scripts/rescue_nfs_test.py status    # check, change nothing
    sudo python3 /opt/pikvm/scripts/rescue_nfs_test.py undo      # put everything back

apply is idempotent and prints each thing it changes. It records what it found and changed in
/var/lib/kvm/rescue/nfs-test.json, which undo reads. Without options it exports
/srv/kvm-rescue-test (on the SD card) to the target address and ID the served rescue bundle was
built for. Run apply again with --target-ip when the router gives the target another address.

The bundle's overlay holds the hub's address and the export path, so apply rebuilds the served
bundle when either changes, or when the rescue helpers in this checkout differ from the served
ones. The rebuild reuses the served bundle's verified kernel, modloop and packages (hard links),
and keeps the original as <bundle>.before-nfs-test for undo.

undo keeps the export directory and its data unless --remove-data is given. It does not remove a
package that apply installed; it prints the command.
"""

import argparse
import hashlib
import importlib.util
import ipaddress
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

REPO = Path(__file__).resolve().parents[1]
BUILDER = REPO / "images" / "alpine-rescue" / "rescue.py"
NOBODY = 65534
TIMERS = ("kvm-rescue-inventory.timer", "kvm-rescue-edac.timer", "kvm-rescue-clock.timer")
IMPORTERS = ("kvm-rescue-inventory.service", "kvm-rescue-edac.service", "kvm-rescue-clock.service")
DEFAULT_EXPORT = "/srv/kvm-rescue-test"
STATE = "var/lib/kvm/rescue/nfs-test.json"
EXPORTS = "etc/exports.d/kvm-rescue.exports"
NFS_CONF = "etc/nfs.conf.d/kvm-rescue.conf"
NFS_DROPIN = "etc/systemd/system/nfs-server.service.d/kvm-rescue.conf"
# NFSv4 needs no portmapper or lock daemon: masked while the test export is up, so nothing
# answers on port 111. undo unmasks what apply masked.
RPC_UNITS = ("rpcbind.socket", "rpcbind.service", "rpc-statd.service")
IMPORT_CONF = "etc/kvm/rescue-inventory.conf"
NETBOOT_CONF = "etc/pikvm/netboot.conf"
HTTP_HOST = "run/kvm-netboot/http-host"
BACKUP_SUFFIX = ".before-nfs-test"


class SetupError(Exception):
    pass


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        for block in iter(lambda: source.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def load_builder():
    spec = importlib.util.spec_from_file_location("alpine_rescue_builder", BUILDER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Host:
    """The hub's files and commands. Tests replace root, run, chown and which."""

    def __init__(self, root="/", out=print):
        self.root = Path(root)
        self.out = out

    def path(self, absolute):
        return self.root / str(absolute).lstrip("/")

    def run(self, command, check=True):
        result = subprocess.run(command, capture_output=True, text=True)
        if check and result.returncode != 0:
            raise SetupError(f"{' '.join(command)} failed: {(result.stderr or result.stdout).strip()}")
        return result

    def chown(self, path, uid, gid):
        os.chown(path, uid, gid)

    def owner(self, path):
        info = path.lstat()
        return info.st_uid, info.st_gid

    def which(self, name):
        return shutil.which(name)


class Setup:
    def __init__(self, host):
        self.host = host
        self.say = host.out
        self.state_path = host.path(STATE)
        self.state = json.loads(self.state_path.read_text()) if self.state_path.exists() else None

    # --- small helpers -------------------------------------------------------------------------
    def save(self):
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.state_path.with_name(self.state_path.name + ".tmp")
        temporary.write_text(json.dumps(self.state, indent=2, sort_keys=True) + "\n")
        os.chmod(temporary, 0o600)
        os.replace(temporary, self.state_path)

    def netboot_values(self):
        values = {}
        path = self.host.path("/" + NETBOOT_CONF)
        if path.exists():
            for line in path.read_text().splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, value = line.split("=", 1)
                    values[key.strip()] = value.strip().strip('"')
        return values

    def unit(self, verb, name):
        return self.host.run(["systemctl", verb, name], check=False).stdout.strip()

    def write_managed(self, absolute, content, mode=0o644):
        """Write a file apply owns, keeping what was there before for undo. True if it changed."""
        path = self.host.path(absolute)
        current = path.read_text() if path.is_file() else None
        if current == content:
            self.say(f"ok: {absolute}")
            return False
        backups = self.state.setdefault("files", {})
        if absolute not in backups:
            backups[absolute] = current
            self.save()
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name("." + path.name + ".tmp")
        temporary.write_text(content)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
        self.say(f"changed: wrote {absolute}")
        return True

    def restore_managed(self, absolute):
        path = self.host.path(absolute)
        files = self.state.get("files", {})
        if absolute not in files:
            return  # apply never changed it
        before = files[absolute]
        if before is None:
            if path.exists():
                path.unlink()
                self.say(f"changed: removed {absolute}")
        elif not path.is_file() or path.read_text() != before:
            path.write_text(before)
            self.say(f"changed: restored the earlier {absolute}")

    # --- addresses -----------------------------------------------------------------------------
    def interface_networks(self, iface):
        result = self.host.run(["ip", "-4", "-o", "addr", "show", "dev", iface], check=False)
        networks = []
        for line in result.stdout.splitlines():
            words = line.split()
            for index, word in enumerate(words[:-1]):
                if word == "inet":
                    networks.append(ipaddress.IPv4Interface(words[index + 1]))
        return networks

    def published_host(self):
        path = self.host.path("/" + HTTP_HOST)
        if not path.exists():
            return None, None
        host, _, port = path.read_text().strip().rpartition(":")
        return host, port

    def hub_address(self, iface, wanted):
        networks = self.interface_networks(iface)
        if not networks:
            raise SetupError(f"{iface} has no IPv4 address; pass --iface")
        if wanted is None:
            published, _ = self.published_host()
            wanted = published or str(networks[0].ip)
        for network in networks:
            if str(network.ip) == wanted:
                return network
        raise SetupError(f"{wanted} is not an address of {iface} ({', '.join(map(str, networks))})")

    # --- apply ---------------------------------------------------------------------------------
    def apply(self, args):
        values = self.netboot_values()
        iface = args.iface or values.get("IFACE") or "end0"
        bundle = self.host.path(values.get("NETBOOT_RESCUE_ROOT") or "/var/lib/kvm/rescue/alpine")
        meta_path = bundle / "meta.json"
        if not meta_path.is_file():
            raise SetupError(f"no rescue bundle at {bundle}: deploy it first (HARDWARE-TEST-PLAN T8d)")
        meta = json.loads(meta_path.read_text())
        built = meta.get("config", {})
        previous = self.state or {}
        hub = self.hub_address(iface, args.hub_ip)
        target = args.target_ip or previous.get("target_ip") or built.get("target_ip")
        target_id = args.target_id or previous.get("target_id") or built.get("target_id")
        export = args.export or previous.get("export") or DEFAULT_EXPORT
        if not target or not target_id:
            raise SetupError("pass --target-ip and --target-id: the bundle does not name them")
        target_address = ipaddress.IPv4Address(target)
        if target_address not in hub.network or target_address in (hub.ip, hub.network.network_address,
                                                                    hub.network.broadcast_address):
            raise SetupError(f"--target-ip {target} is not another host on {hub.network}")
        if previous.get("export") and previous["export"] != export:
            raise SetupError(f"apply already set up {previous['export']}; run undo before changing --export")
        config = {"boot_server": str(hub.ip), "boot_port": built.get("boot_port", "8001"),
                  "target_ip": target, "boot_cidr": str(hub.network), "target_id": target_id,
                  "nfs_export": export}
        # --serial-console ttyS1,115200 puts the rescue shell on the BMC's serial over LAN too;
        # "off" drops it again. Otherwise keep what the last apply (or the bundle) had.
        serial = args.serial_console or previous.get("serial_console") or built.get("serial_console")
        if serial and serial != "off":
            config["serial_console"] = serial
        builder = load_builder()
        config = builder.configuration(config)  # same checks the bundle build makes
        self.require_nfsd()

        if self.state is None:
            self.state = {"version": 1, "files": {},
                          "nfs_server_enabled_before": self.unit("is-enabled", "nfs-server") == "enabled",
                          "nfs_server_active_before": self.unit("is-active", "nfs-server") == "active",
                          "timers_enabled_before": [t for t in TIMERS if self.unit("is-enabled", t) == "enabled"],
                          "package_installed": False, "export_created": False}
        self.state.update(target_ip=target, target_id=target_id, export=export, hub_ip=str(hub.ip), iface=iface,
                          serial_console=config.get("serial_console") or "off")
        self.save()
        self.say(f"hub {hub.ip} on {iface} ({hub.network}); target {target_id} at {target}; export {export}")

        self.ensure_package(args.no_install)
        self.ensure_export_dir(export)
        exports_changed = self.write_managed(
            "/" + EXPORTS,
            "# Written by scripts/rescue_nfs_test.py for the T9 rescue test; undo removes it.\n"
            f"{export} {target}/32(rw,sync,no_subtree_check,all_squash,anonuid={NOBODY},anongid={NOBODY},sec=sys)\n")
        # NFSv4 over TCP only, on the LAN address: not on tailscale0 or any other interface.
        conf_changed = self.write_managed(
            "/" + NFS_CONF,
            "# Written by scripts/rescue_nfs_test.py for the T9 rescue test; undo removes it.\n"
            f"[nfsd]\nhost={hub.ip}\nport=2049\nvers3=n\nvers4=y\nudp=n\ntcp=y\n")
        # Start nfsd after kvm-netboot and the network, so host= (the LAN address) is already up at
        # boot. kvm-netboot rewrites host= when ADDR=auto finds a new lease (scripts/netboot_setup.sh).
        if self.write_managed(
                "/" + NFS_DROPIN,
                "# Written by scripts/rescue_nfs_test.py for the T9 rescue test; undo removes it.\n"
                "[Unit]\nAfter=network-online.target kvm-netboot.service\nWants=network-online.target\n"):
            self.host.run(["systemctl", "daemon-reload"])
        masked = self.state.setdefault("masked_units", {})
        for name in RPC_UNITS:
            if self.unit("is-enabled", name) == "masked":
                continue
            masked.setdefault(name, self.unit("is-active", name) == "active")
            self.save()
            self.host.run(["systemctl", "mask", "--now", name], check=False)
            self.say(f"changed: masked {name} (NFSv4 needs no portmapper)")
            conf_changed = True
        if conf_changed or self.unit("is-active", "nfs-server") != "active":
            if self.unit("is-enabled", "nfs-server") != "enabled":
                self.host.run(["systemctl", "enable", "nfs-server"])
                self.say("changed: enabled nfs-server")
            self.host.run(["systemctl", "restart", "nfs-server"])
            self.say("changed: restarted nfs-server")
        elif exports_changed:
            self.host.run(["exportfs", "-ra"])
            self.say("changed: re-exported (exportfs -ra)")

        self.ensure_bundle(builder, bundle, meta, config)
        self.write_managed("/" + IMPORT_CONF, f"RESCUE_INVENTORY_EXPORT={export}\n")
        for timer in TIMERS:
            if self.unit("is-enabled", timer) != "enabled" or self.unit("is-active", timer) != "active":
                self.host.run(["systemctl", "enable", "--now", timer])
                self.say(f"changed: enabled and started {timer}")
            else:
                self.say(f"ok: {timer}")
        for service in IMPORTERS:
            # One import now: proves the unit starts (sandbox, config) before any snapshot exists.
            if self.host.run(["systemctl", "start", service], check=False).returncode != 0:
                self.say(f"warning: {service} failed; see journalctl -u {service.removesuffix('.service')}")
        self.checks(config, bundle)
        url = f"http://{hub.ip}" + (f":{config['boot_port']}" if config["boot_port"] != "80" else "") + \
            "/rescue/alpine/boot.ipxe"
        self.say(f"done. Boot tab entry (iPXE rescue script): {url}")
        self.say(f"on the target: rescue-work mount; files land in {export}/{target_id}/ on the hub")

    def require_nfsd(self):
        """Some vendor kernels for small ARM boards are built without the NFS server."""
        self.host.run(["modprobe", "nfsd"], check=False)
        filesystems = self.host.path("/proc/filesystems")
        names = filesystems.read_text().split() if filesystems.exists() else []
        if "nfsd" not in names:
            raise SetupError("this kernel has no NFS server (nfsd is not in /proc/filesystems after "
                             "modprobe nfsd); T9 needs a kernel built with CONFIG_NFSD")
        self.say("ok: the kernel has nfsd")

    def ensure_package(self, no_install):
        if self.host.which("exportfs"):
            self.say("ok: nfs-kernel-server installed")
            return
        if no_install:
            raise SetupError("nfs-kernel-server is not installed (apt-get install nfs-kernel-server)")
        self.host.run(["apt-get", "install", "-y", "nfs-kernel-server"])
        self.state["package_installed"] = True
        self.save()
        self.say("changed: installed nfs-kernel-server")

    def ensure_export_dir(self, export):
        path = self.host.path(export)
        part = self.host.path("/")
        for component in Path(export).parts[1:]:
            part = part / component
            if part.is_symlink():
                raise SetupError(f"{part} is a symlink; refusing to export through it")
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.mkdir(mode=0o750)
            os.chmod(path, 0o750)
            self.host.chown(path, NOBODY, NOBODY)
            self.state["export_created"] = True
            self.save()
            self.say(f"changed: created {export} (owner {NOBODY}:{NOBODY}, mode 0750)")
        else:
            info = path.lstat()
            if not stat.S_ISDIR(info.st_mode):
                raise SetupError(f"{export} exists and is not a directory")
            uid, gid = self.host.owner(path)
            if (uid, gid, stat.S_IMODE(info.st_mode)) != (NOBODY, NOBODY, 0o750):
                if not self.state.get("export_created"):
                    raise SetupError(f"{export} already exists with owner {uid}:{gid}, mode "
                                     f"{stat.S_IMODE(info.st_mode):o}; this script does not change existing "
                                     f"data: pass another --export, or set {NOBODY}:{NOBODY} 0750 by hand")
                os.chmod(path, 0o750)
                self.host.chown(path, NOBODY, NOBODY)
                self.say(f"changed: reset owner and mode of {export}")
            else:
                self.say(f"ok: {export}")
        free = os.statvfs(path)
        self.say(f"   {free.f_bavail * free.f_frsize // (1 << 20)} MiB free there. On the SD card, keep the "
                 "test to a few hundred MB; move to the NVMe or SSD for real use.")

    def ensure_bundle(self, builder, bundle, meta, config):
        with tempfile.TemporaryDirectory() as scratch:
            candidate = Path(scratch) / "overlay.tar.gz"
            builder.overlay(candidate, config)
            overlay = sha256(candidate)
        served = bundle / "rescue.apkovl.tar.gz"
        if (meta.get("config") == config and meta.get("files", {}).get("rescue.apkovl.tar.gz") == overlay
                and served.is_file() and sha256(served) == overlay):
            self.say(f"ok: served rescue bundle {bundle} matches")
            return
        backup = bundle.with_name(bundle.name + BACKUP_SUFFIX)
        recorded = self.state.get("bundle_backup")
        if recorded and sha256(bundle / "meta.json") != self.state.get("bundle_meta_sha"):
            raise SetupError(f"{bundle} changed since apply rebuilt it; undo, or move {backup} away by hand")
        if not recorded and backup.exists():
            raise SetupError(f"{backup} exists already; move it away first")
        fresh = bundle.with_name(bundle.name + ".new")
        old = bundle.with_name(bundle.name + ".old")
        for leftover in (fresh, old):
            if leftover.exists():
                if not recorded:
                    raise SetupError(f"{leftover} exists; move it away first")
                shutil.rmtree(leftover)  # an interrupted earlier run of this script
        self.say(f"rebuilding the rescue bundle for {config['boot_server']} and {config['nfs_export']} ...")
        builder.build(None, None, config, fresh, from_bundle=bundle)
        if recorded:
            os.rename(bundle, old)
        else:
            os.rename(bundle, backup)
            self.state["bundle_backup"] = str(backup)
            self.state["bundle_path"] = str(bundle)
            self.save()
        os.rename(fresh, bundle)
        self.state["bundle_meta_sha"] = sha256(bundle / "meta.json")
        self.save()
        if old.exists():
            shutil.rmtree(old)
        before = meta.get("boot", {}).get("url")
        after = json.loads((bundle / "meta.json").read_text())["boot"]["url"]
        self.say(f"changed: rebuilt {bundle} (the original is kept as {backup})")
        if before != after:
            self.say(f"warning: the boot URL changed from {before} to {after}: register the new one in the Boot tab "
                     "once if the old entry is a pre-alias literal; entries kvm-web stores as http://hub follow later leases")

    # --- checks --------------------------------------------------------------------------------
    def checks(self, config, bundle):
        hub, target, export = config["boot_server"], config["target_ip"], config["nfs_export"]
        exported = self.host.run(["exportfs", "-v"], check=False).stdout
        if any(line.split() and line.split()[0] == export and target in line
               for line in exported.replace("\n\t", " ").splitlines()):
            self.say(f"check ok: exportfs lists {export} for {target}")
        else:
            self.say(f"warning: exportfs -v does not list {export} for {target}")
        host_setting = self.host.run(["nfsconf", "--get", "nfsd", "host"], check=False).stdout.strip()
        if host_setting != hub:
            self.say(f"warning: nfsconf reads nfsd host={host_setting or 'unset'}, not {hub}: this nfs-utils may "
                     "not read /etc/nfs.conf.d, and nfsd may listen on every address (the export still admits "
                     "only the target)")
        listening = self.host.run(["ss", "-Htln", "sport = :2049"], check=False).stdout
        if f"{hub}:2049" in listening:
            self.say(f"check ok: nfsd listens on {hub}:2049")
        else:
            self.say(f"warning: nothing listens on {hub}:2049 ({' '.join(listening.split()) or 'no listener'})")
        published, port = self.published_host()
        if published and (published != hub or port != config["boot_port"]):
            self.say(f"warning: kvm-netboot publishes {published}:{port}, the bundle uses {hub}:{config['boot_port']}")
        elif not published:
            self.say("warning: kvm-netboot has not published its address; is netboot enabled?")
        if self.unit("is-active", "kvm-hub-lan") != "active":
            self.say("warning: kvm-hub-lan is not active; Tailscale drops LAN traffic from 100.64.0.0/10, NFS too")
        if not (bundle / "meta.json").is_file():
            self.say(f"warning: no bundle at {bundle}")

    def status(self):
        if self.state is None:
            self.say("apply has not run (no state file)")
            return
        self.say(json.dumps({k: v for k, v in self.state.items() if k != "files"}, indent=2, sort_keys=True))
        bundle = Path(self.state.get("bundle_path") or self.host.path(
            self.netboot_values().get("NETBOOT_RESCUE_ROOT") or "/var/lib/kvm/rescue/alpine"))
        meta = json.loads((bundle / "meta.json").read_text()) if (bundle / "meta.json").is_file() else {}
        config = dict(meta.get("config", {}))
        if config:
            self.checks(config, bundle)
        for timer in TIMERS:
            self.say(f"{timer}: {self.unit('is-enabled', timer)}, {self.unit('is-active', timer)}")

    # --- undo ----------------------------------------------------------------------------------
    def undo(self, remove_data):
        if self.state is None:
            self.say("nothing to undo (no state file)")
            return
        for timer in TIMERS:
            if timer not in self.state.get("timers_enabled_before", []):
                self.host.run(["systemctl", "disable", "--now", timer], check=False)
                self.say(f"changed: disabled {timer}")
        self.restore_managed("/" + IMPORT_CONF)
        backup = self.state.get("bundle_backup")
        if backup:
            backup, bundle = Path(backup), Path(self.state["bundle_path"])
            if not backup.is_dir():
                self.say(f"warning: {backup} is gone; leaving {bundle} as it is")
            elif bundle.exists() and sha256(bundle / "meta.json") != self.state.get("bundle_meta_sha"):
                self.say(f"warning: {bundle} changed since apply rebuilt it; leaving it and {backup} as they are")
            else:
                old = bundle.with_name(bundle.name + ".old")
                if bundle.exists():
                    os.rename(bundle, old)
                os.rename(backup, bundle)
                if old.exists():
                    shutil.rmtree(old)
                self.say(f"changed: restored the original rescue bundle at {bundle}")
        self.restore_managed("/" + EXPORTS)
        self.restore_managed("/" + NFS_CONF)
        if "/" + NFS_DROPIN in self.state.get("files", {}):
            self.restore_managed("/" + NFS_DROPIN)
            self.host.run(["systemctl", "daemon-reload"], check=False)
        for name, was_active in (self.state.get("masked_units") or {}).items():
            self.host.run(["systemctl", "unmask", name], check=False)
            if was_active:
                self.host.run(["systemctl", "start", name], check=False)
            self.say(f"changed: unmasked {name}")
        if not self.state.get("nfs_server_enabled_before"):
            self.host.run(["systemctl", "disable", "--now", "nfs-server"], check=False)
            self.say("changed: stopped and disabled nfs-server")
        elif self.state.get("nfs_server_active_before"):
            self.host.run(["systemctl", "restart", "nfs-server"], check=False)
            self.say("changed: restarted nfs-server with its earlier settings")
        export = self.state.get("export")
        if export and remove_data and self.state.get("export_created"):
            shutil.rmtree(self.host.path(export))
            self.say(f"changed: deleted {export} and everything in it")
        elif export:
            self.say(f"kept {export} and its data" + ("" if self.state.get("export_created") else
                                                     " (it existed before apply)"))
        if self.state.get("package_installed"):
            self.say("apply installed nfs-kernel-server; remove it with: sudo apt-get remove nfs-kernel-server")
        self.state_path.unlink()
        self.say("undo finished")


def main(argv=None, host=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    apply = commands.add_parser("apply", help="set up or update the test export, bundle and timers")
    apply.add_argument("--target-ip", help="the target's address (default: as before, else the bundle's)")
    apply.add_argument("--target-id", help="the target's rescue ID (default: the bundle's, e.g. x9-lab)")
    apply.add_argument("--export", help=f"export directory (default {DEFAULT_EXPORT})")
    apply.add_argument("--iface", help="the hub's LAN interface (default: IFACE in netboot.conf, else end0)")
    apply.add_argument("--hub-ip", help="the hub's LAN address (default: the one kvm-netboot publishes)")
    apply.add_argument("--serial-console", metavar="ttySN,SPEED",
                       help="also put the rescue's console and a login on this serial port, e.g. ttyS1,115200 for "
                            "the X9's serial over LAN; off to remove it (default: as before)")
    apply.add_argument("--no-install", action="store_true", help="fail instead of installing nfs-kernel-server")
    commands.add_parser("status", help="show what apply set up and check it; changes nothing")
    undo = commands.add_parser("undo", help="put back what apply changed")
    undo.add_argument("--remove-data", action="store_true",
                      help="also delete the export directory apply created, with everything in it")
    args = parser.parse_args(argv)
    if host is None:
        if os.geteuid() != 0:
            print("Run as root: sudo python3 " + " ".join([sys.argv[0], *sys.argv[1:]]), file=sys.stderr)
            return 1
        os.umask(0o022)
        host = Host()
    try:
        setup = Setup(host)
        if args.command == "apply":
            setup.apply(args)
        elif args.command == "status":
            setup.status()
        else:
            setup.undo(args.remove_data)
    except (SetupError, ValueError, OSError) as error:
        print(f"rescue_nfs_test: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
