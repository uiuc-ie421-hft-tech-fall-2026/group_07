"""scripts/rescue_nfs_test.py against a scratch root, fake systemctl/exportfs/ip, and a real bundle.

The bundle is built by images/alpine-rescue/rescue.py from small synthetic upstream files, the
way the hub's bundle was built for the LAN (100.69.0.120/23, target 100.69.0.117, /srv/kvm-rescue).
"""

import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tarfile
import tempfile
import types
import unittest

PROJECT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT / "scripts" / "rescue_nfs_test.py"
spec = importlib.util.spec_from_file_location("rescue_nfs_test", SCRIPT)
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)
RELEASE = json.loads((PROJECT / "images" / "alpine-rescue" / "release.json").read_text())
BUNDLE = "var/lib/kvm/rescue/alpine"
EXPORT = "srv/kvm-rescue-test"


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class FakeHub(setup.Host):
    def __init__(self, root):
        self.lines = []
        super().__init__(root, out=self.lines.append)
        self.commands = []
        self.units = {}  # name -> [enabled, active]
        self.masked = set()
        self.installed = True
        self.addresses = ["100.69.0.120/23"]
        self.owners = {}
        self.failing = set()

    def unit(self, name):
        return self.units.setdefault(name, [False, False])

    def reply(self, stdout="", code=0):
        return types.SimpleNamespace(returncode=code, stdout=stdout, stderr="")

    def run(self, command, check=True):
        self.commands.append(command)
        name = command[0]
        if name == "systemctl":
            verb, unit = command[1], command[-1]
            state = self.unit(unit)
            if verb == "is-enabled":
                if unit in self.masked:
                    return self.reply("masked", 1)
                return self.reply("enabled" if state[0] else "disabled", 0 if state[0] else 1)
            if verb == "mask":
                self.masked.add(unit)
                state[1] = state[1] and "--now" not in command
            elif verb == "unmask":
                self.masked.discard(unit)
            if verb == "is-active":
                return self.reply("active" if state[1] else "inactive", 0 if state[1] else 3)
            if verb == "enable":
                state[0] = True
                state[1] = state[1] or "--now" in command
            elif verb == "disable":
                state[0] = False
                state[1] = state[1] and "--now" not in command
            elif verb in ("start", "restart"):
                state[1] = unit not in self.failing
                if unit in self.failing:
                    return self.reply(code=1)
            return self.reply()
        if name == "ip":
            return self.reply("".join(f"2: end0    inet {a} brd 100.69.1.255 scope global dynamic end0\\"
                                      "       valid_lft 85000sec preferred_lft 85000sec\n" for a in self.addresses))
        if name == "exportfs":
            path = self.path("/etc/exports.d/kvm-rescue.exports")
            if command[1] == "-v" and path.exists() and self.unit("nfs-server")[1]:
                export, client = path.read_text().splitlines()[-1].split(" ")
                return self.reply(f"{export}\n\t\t{client.replace('(', '(wdelay,')}\n")
            return self.reply()
        if name == "nfsconf":
            path = self.path("/etc/nfs.conf.d/kvm-rescue.conf")
            for line in path.read_text().splitlines() if path.exists() else ():
                if line.startswith("host="):
                    return self.reply(line[5:] + "\n")
            return self.reply(code=1)
        if name == "ss":
            host = self.run(["nfsconf", "--get", "nfsd", "host"]).stdout.strip() or "0.0.0.0"
            self.commands.pop()
            if not self.unit("nfs-server")[1]:
                return self.reply()
            return self.reply(f"LISTEN 0 64 {host}:2049 0.0.0.0:*\n")
        if name == "modprobe":
            return self.reply()
        if name == "apt-get":
            self.installed = True
            self.units["nfs-server"] = [True, True]
            return self.reply()
        raise AssertionError(f"unexpected command {command}")

    def chown(self, path, uid, gid):
        self.owners[str(path)] = (uid, gid)

    def owner(self, path):
        info = path.lstat()
        return self.owners.get(str(path), (info.st_uid, info.st_gid))

    def which(self, name):
        return "/usr/sbin/exportfs" if self.installed and name == "exportfs" else None


class RescueNfsTestScript(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="rescue-nfs-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.hub = FakeHub(self.root)
        self.hub.units["kvm-hub-lan"] = [True, True]
        (self.root / "srv").mkdir()
        (self.root / "proc").mkdir()
        (self.root / "proc/filesystems").write_text("nodev\tsysfs\nnodev\tnfsd\n\text4\n")
        (self.root / "etc/kvm").mkdir(parents=True)
        (self.root / "etc/pikvm").mkdir(parents=True)
        (self.root / "etc/pikvm/netboot.conf").write_text(
            "ENABLE=1\nNETBOOT_MODE=proxy\nIFACE=end0\nADDR=auto\nNETBOOT_HTTP_HOST=auto:8001\n"
            "NETBOOT_RESCUE_ROOT=/var/lib/kvm/rescue/alpine\n")
        self.publish("100.69.0.120:8001")
        self.bundle = self.root / BUNDLE
        self.build_bundle()
        self.original_meta = (self.bundle / "meta.json").read_text()

    def publish(self, host_port):
        path = self.root / "run/kvm-netboot/http-host"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(host_port + "\n")

    def build_bundle(self):
        inputs = self.root / "inputs"
        assets, packages = inputs / "assets", inputs / "packages"
        (packages / "x86_64").mkdir(parents=True)
        assets.mkdir()
        for name in ("vmlinuz-lts", "initramfs-lts", "modloop-lts"):
            (assets / name).write_bytes(b"synthetic " + name.encode())
        with tarfile.open(packages / "x86_64/APKINDEX.tar.gz", "w:gz") as archive:
            data = b"P:alpine-base\n"
            entry = tarfile.TarInfo("APKINDEX")
            entry.size = len(data)
            archive.addfile(entry, io.BytesIO(data))
        (packages / "x86_64/alpine-base-3.24.4-r0.apk").write_bytes(b"synthetic apk")
        (assets / "assets.json").write_text(json.dumps({
            "release": RELEASE["release"], "arch": "x86_64",
            "files": {n: sha256(assets / n) for n in ("vmlinuz-lts", "initramfs-lts", "modloop-lts")}}))
        (packages / "packages.json").write_text(json.dumps({
            "release": RELEASE["release"], "arch": "x86_64",
            "files": {p.relative_to(packages).as_posix(): sha256(p) for p in sorted((packages / "x86_64").iterdir())}}))
        builder = setup.load_builder()
        self.bundle.parent.mkdir(parents=True)
        with contextlib.redirect_stdout(io.StringIO()):
            builder.build(assets, packages, {
                "boot_server": "100.69.0.120", "boot_port": "8001", "target_ip": "100.69.0.117",
                "boot_cidr": "100.69.0.0/23", "target_id": "x9-lab", "nfs_export": "/srv/kvm-rescue"},
                self.bundle)

    def main(self, *argv, ok=True):
        self.hub.lines.clear()
        self.hub.commands.clear()
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors), contextlib.redirect_stdout(io.StringIO()):
            code = setup.main(list(argv), host=self.hub)
        self.assertEqual(code == 0, ok, "\n".join(self.hub.lines) + errors.getvalue())
        return errors.getvalue()

    def changes(self):
        return [line for line in self.hub.lines if line.startswith("changed:")]

    def warnings(self):
        return [line for line in self.hub.lines if line.startswith("warning:")]

    def overlay_config(self):
        with tarfile.open(self.bundle / "rescue.apkovl.tar.gz") as archive:
            return archive.extractfile("etc/kvm-rescue.conf").read().decode()

    def test_first_apply_sets_up_everything_and_a_second_changes_nothing(self):
        self.main("apply")
        export = self.root / EXPORT
        self.assertTrue(export.is_dir())
        self.assertEqual(export.stat().st_mode & 0o777, 0o750)
        self.assertEqual(self.hub.owners[str(export)], (65534, 65534))
        self.assertEqual((self.root / "etc/exports.d/kvm-rescue.exports").read_text().splitlines()[-1],
                         "/srv/kvm-rescue-test 100.69.0.117/32(rw,sync,no_subtree_check,all_squash,"
                         "anonuid=65534,anongid=65534,sec=sys)")
        nfs_conf = (self.root / "etc/nfs.conf.d/kvm-rescue.conf").read_text()
        self.assertIn("[nfsd]\nhost=100.69.0.120\n", nfs_conf)
        self.assertIn("vers3=n\n", nfs_conf)
        self.assertEqual((self.root / "etc/kvm/rescue-inventory.conf").read_text(),
                         "RESCUE_INVENTORY_EXPORT=/srv/kvm-rescue-test\n")
        self.assertEqual(self.hub.units["nfs-server"], [True, True])
        for timer in setup.TIMERS:
            self.assertEqual(self.hub.units[timer], [True, True], timer)
        for service in setup.IMPORTERS:
            self.assertIn(["systemctl", "start", service], self.hub.commands)
        # The served overlay now names the test export and the target's address.
        meta = json.loads((self.bundle / "meta.json").read_text())
        self.assertEqual(meta["config"]["nfs_export"], "/srv/kvm-rescue-test")
        self.assertEqual(meta["boot"]["url"], "http://100.69.0.120:8001/rescue/alpine/boot.ipxe")
        self.assertIn("NFS_EXPORT=/srv/kvm-rescue-test\n", self.overlay_config())
        self.assertIn("TARGET_IP=100.69.0.117\n", self.overlay_config())
        backup = self.root / (BUNDLE + ".before-nfs-test")
        self.assertEqual((backup / "meta.json").read_text(), self.original_meta)
        self.assertTrue((self.bundle / "modloop-lts").samefile(backup / "modloop-lts"))
        self.assertEqual(self.warnings(), [])
        self.assertTrue(any("check ok: nfsd listens on 100.69.0.120:2049" in l for l in self.hub.lines))
        self.assertFalse(list(self.bundle.parent.glob("alpine.new")) + list(self.bundle.parent.glob("alpine.old")))

        # nfsd starts after the network and kvm-netboot; the portmapper is masked (NFSv4 only).
        self.assertIn("After=network-online.target kvm-netboot.service\n",
                      (self.root / "etc/systemd/system/nfs-server.service.d/kvm-rescue.conf").read_text())
        self.assertEqual(self.hub.masked, set(setup.RPC_UNITS))

        self.main("apply")
        self.assertEqual(self.changes(), [])
        self.assertNotIn(["systemctl", "restart", "nfs-server"], self.hub.commands)

    def test_a_new_target_address_rewrites_the_export_and_the_overlay(self):
        self.main("apply")
        self.main("apply", "--target-ip", "100.69.0.130")
        self.assertIn(" 100.69.0.130/32(", (self.root / "etc/exports.d/kvm-rescue.exports").read_text())
        self.assertIn(["exportfs", "-ra"], self.hub.commands)
        self.assertIn("TARGET_IP=100.69.0.130\n", self.overlay_config())
        # The original stays the one undo restores.
        backup = self.root / (BUNDLE + ".before-nfs-test")
        self.assertEqual((backup / "meta.json").read_text(), self.original_meta)
        self.main("apply")
        self.assertEqual(self.changes(), [], "the new address is remembered")

    def test_serial_console_option_rebuilds_the_overlay_and_is_remembered(self):
        self.main("apply", "--serial-console", "ttyS1,115200")
        self.assertIn("console=ttyS1,115200", (self.bundle / "boot.ipxe").read_text())
        with tarfile.open(self.bundle / "rescue.apkovl.tar.gz") as archive:
            self.assertIn("etc/inittab", archive.getnames())
        self.main("apply")
        self.assertEqual(self.changes(), [], "the serial console is remembered")
        self.main("apply", "--serial-console", "off")
        self.assertNotIn("console=", (self.bundle / "boot.ipxe").read_text())
        error = self.main("apply", "--serial-console", "ttyS1", ok=False)
        self.assertIn("serial_console", error)

    def test_a_new_hub_address_rebuilds_the_bundle_and_says_to_register_it(self):
        self.main("apply")
        self.hub.addresses = ["100.69.0.121/23"]
        self.publish("100.69.0.121:8001")
        self.main("apply")
        meta = json.loads((self.bundle / "meta.json").read_text())
        self.assertEqual(meta["boot"]["url"], "http://100.69.0.121:8001/rescue/alpine/boot.ipxe")
        self.assertIn("NFS_SERVER=100.69.0.121\n", self.overlay_config())
        self.assertIn("host=100.69.0.121\n", (self.root / "etc/nfs.conf.d/kvm-rescue.conf").read_text())
        self.assertTrue(any("register the new one in the Boot tab" in line and "follow later leases" in line
                            for line in self.warnings()))

    def test_undo_restores_everything_and_keeps_the_data(self):
        conf = self.root / "etc/kvm/rescue-inventory.conf"
        conf.write_text("RESCUE_INVENTORY_EXPORT=/srv/elsewhere\n")
        self.hub.units["kvm-rescue-clock.timer"] = [True, True]
        self.hub.units["rpcbind.socket"] = [True, True]
        self.hub.masked.add("rpc-statd.service")   # masked before apply: undo leaves it masked
        self.main("apply")
        self.assertEqual(self.hub.units["rpcbind.socket"][1], False)
        marker = self.root / EXPORT / "x9-lab" / "marker"
        marker.parent.mkdir()
        marker.write_text("kept\n")
        self.main("undo")
        self.assertEqual(conf.read_text(), "RESCUE_INVENTORY_EXPORT=/srv/elsewhere\n")
        self.assertFalse((self.root / "etc/exports.d/kvm-rescue.exports").exists())
        self.assertFalse((self.root / "etc/nfs.conf.d/kvm-rescue.conf").exists())
        self.assertEqual((self.bundle / "meta.json").read_text(), self.original_meta)
        self.assertFalse((self.root / (BUNDLE + ".before-nfs-test")).exists())
        self.assertEqual(self.hub.units["kvm-rescue-inventory.timer"], [False, False])
        self.assertEqual(self.hub.units["kvm-rescue-edac.timer"], [False, False])
        self.assertEqual(self.hub.units["kvm-rescue-clock.timer"], [True, True], "enabled before apply")
        self.assertEqual(self.hub.units["nfs-server"], [False, False])
        self.assertFalse((self.root / "etc/systemd/system/nfs-server.service.d/kvm-rescue.conf").exists())
        self.assertEqual(self.hub.masked, {"rpc-statd.service"})
        self.assertEqual(self.hub.units["rpcbind.socket"], [True, True], "running before apply")
        self.assertEqual(marker.read_text(), "kept\n")
        self.assertFalse((self.root / setup.STATE).exists())
        self.main("undo")
        self.assertIn("nothing to undo (no state file)", self.hub.lines)

    def test_undo_leaves_files_apply_did_not_change_and_can_delete_data_it_created(self):
        conf = self.root / "etc/kvm/rescue-inventory.conf"
        conf.write_text("RESCUE_INVENTORY_EXPORT=/srv/kvm-rescue-test\n")
        self.hub.units["nfs-server"] = [True, True]
        self.main("apply")
        self.main("undo", "--remove-data")
        self.assertEqual(conf.read_text(), "RESCUE_INVENTORY_EXPORT=/srv/kvm-rescue-test\n")
        self.assertEqual(self.hub.units["nfs-server"], [True, True], "it was running before apply")
        self.assertFalse((self.root / EXPORT).exists())

    def test_an_existing_directory_owned_by_someone_else_is_refused_untouched(self):
        existing = self.root / EXPORT
        existing.mkdir(mode=0o755)
        (existing / "data").write_text("theirs\n")
        error = self.main("apply", ok=False)
        self.assertIn("does not change existing data", error)
        self.assertFalse((self.root / "etc/exports.d/kvm-rescue.exports").exists())
        self.assertEqual((self.bundle / "meta.json").read_text(), self.original_meta)
        self.assertEqual((existing / "data").read_text(), "theirs\n")
        self.main("undo")
        self.assertTrue(existing.is_dir())

    def test_bad_addresses_and_a_missing_bundle_are_refused(self):
        self.assertIn("not another host", self.main("apply", "--target-ip", "100.69.2.5", ok=False))
        self.assertIn("not another host", self.main("apply", "--target-ip", "100.69.0.120", ok=False))
        self.assertIn("not an address of end0", self.main("apply", "--hub-ip", "100.69.0.99", ok=False))
        self.assertFalse((self.root / "etc/exports.d/kvm-rescue.exports").exists())
        (self.bundle / "meta.json").unlink()
        self.assertIn("deploy it first", self.main("apply", ok=False))

    def test_a_kernel_without_nfsd_is_refused_before_any_change(self):
        (self.root / "proc/filesystems").write_text("nodev\tsysfs\n\text4\n")
        self.assertIn("CONFIG_NFSD", self.main("apply", ok=False))
        self.assertIn(["modprobe", "nfsd"], self.hub.commands)
        self.assertFalse((self.root / setup.STATE).exists())
        self.assertFalse((self.root / EXPORT).exists())

    def test_both_features_absent_refuses_without_installing_or_reporting_success(self):
        # rescue_nfs_test.py gates on modprobe nfsd + /proc/filesystems, not saved kernel configs;
        # the fixture records the absent CONFIG_NFSD and CONFIG_FHANDLE symbols alongside that probe.
        (self.root / "boot").mkdir()
        (self.root / "boot/config-fixture").write_text("# CONFIG_NFSD is not set\n# CONFIG_FHANDLE is not set\n")
        (self.root / "proc/filesystems").write_text("nodev\tsysfs\n\text4\n")
        self.hub.installed = False
        self.assertIn("CONFIG_NFSD", self.main("apply", ok=False))
        self.assertIn(["modprobe", "nfsd"], self.hub.commands)
        self.assertFalse(any(cmd[0] == "apt-get" for cmd in self.hub.commands))
        self.assertFalse((self.root / setup.STATE).exists())
        self.assertFalse((self.root / EXPORT).exists())
        self.assertFalse((self.root / "etc/exports.d/kvm-rescue.exports").exists())
        self.assertNotIn("nfs-server", self.hub.units)
        self.main("status")
        self.assertIn("apply has not run (no state file)", self.hub.lines)

    def test_only_fhandle_without_nfsd_is_refused_even_when_package_is_installed(self):
        # Package presence alone is never successful status when nfsd is unavailable.
        (self.root / "boot").mkdir()
        (self.root / "boot/config-fixture").write_text("# CONFIG_NFSD is not set\nCONFIG_FHANDLE=y\n")
        (self.root / "proc/filesystems").write_text("nodev\tsysfs\n\text4\n")
        self.hub.installed = True
        self.assertIn("CONFIG_NFSD", self.main("apply", ok=False))
        self.assertIn(["modprobe", "nfsd"], self.hub.commands)
        self.assertFalse((self.root / setup.STATE).exists())
        self.assertFalse((self.root / EXPORT).exists())
        self.assertFalse((self.root / "etc/exports.d/kvm-rescue.exports").exists())
        self.assertNotIn("nfs-server", self.hub.units)
        self.main("status")
        self.assertIn("apply has not run (no state file)", self.hub.lines)

    def test_the_package_is_installed_when_missing_unless_told_not_to(self):
        self.hub.installed = False
        self.assertIn("not installed", self.main("apply", "--no-install", ok=False))
        self.main("apply")
        self.assertIn(["apt-get", "install", "-y", "nfs-kernel-server"], self.hub.commands)
        self.main("undo")
        self.assertTrue(any("apt-get remove nfs-kernel-server" in line for line in self.hub.lines))
        self.assertEqual(self.hub.units["nfs-server"], [False, False])

    def test_status_reports_without_changing_anything(self):
        self.main("status")
        self.assertIn("apply has not run (no state file)", self.hub.lines)
        self.main("apply")
        before = sorted(p.relative_to(self.root) for p in self.root.rglob("*"))
        self.main("status")
        self.assertEqual(sorted(p.relative_to(self.root) for p in self.root.rglob("*")), before)
        self.assertTrue(any(line.startswith("check ok: exportfs lists") for line in self.hub.lines))
        self.assertFalse([c for c in self.hub.commands if c[:2] in (["systemctl", "enable"], ["systemctl", "restart"])])

    def test_a_failing_importer_unit_is_reported(self):
        self.hub.failing.add("kvm-rescue-edac.service")
        self.main("apply")
        self.assertTrue(any("kvm-rescue-edac.service failed; see journalctl -u kvm-rescue-edac" in line
                            for line in self.warnings()))


if __name__ == "__main__":
    unittest.main()
