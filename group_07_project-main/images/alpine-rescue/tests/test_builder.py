#!/usr/bin/env python3
"""Offline contract tests for the Alpine rescue bundle builder.

The small local artifacts exercise packaging and integrity checks. They are
deliberately not a bootable Alpine distribution and do not prove hardware boot.
Run with: python3 -m unittest discover -s images/alpine-rescue/tests -v
"""

import hashlib
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock


BUILDER = Path(__file__).resolve().parents[1] / "rescue.py"
RELEASE = "3.24.3"
ARCH = "x86_64"
ASSET_NAMES = ("vmlinuz-lts", "initramfs-lts", "modloop-lts")


def builder_module():
    spec = importlib.util.spec_from_file_location("alpine_rescue_builder", BUILDER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def eval_ipxe_script(script, menu_vars=None):
    """Evaluate the generated boot.ipxe directives against optional menu variables."""
    env = dict(menu_vars or {})
    kernel = None
    initrd = None
    booted = False

    def expand(text):
        def replace(match):
            name = match.group(1)
            if name not in env:
                raise ValueError(f"unresolved iPXE variable: {name}")
            return env[name]

        expanded = re.sub(r"\$\{([A-Za-z0-9_-]+)\}", replace, text)
        if "${" in expanded:
            raise ValueError(f"unparsed iPXE variable expression: {expanded}")
        return expanded

    lines = [line.strip() for line in script.splitlines() if line.strip()]
    if not lines or lines[0] != "#!ipxe":
        raise ValueError("boot.ipxe must start with #!ipxe")
    for line in lines[1:]:
        if match := re.fullmatch(r"isset \$\{([A-Za-z0-9_-]+)\} \|\| set ([A-Za-z0-9_-]+) (.+)", line):
            checked, target, value = match.groups()
            if checked != target:
                raise ValueError(f"mismatched isset/set target: {line}")
            if target not in env:
                env[target] = expand(value)
        elif match := re.fullmatch(r"set ([A-Za-z0-9_-]+) (.+)", line):
            target, value = match.groups()
            env[target] = expand(value)
        elif line.startswith("kernel "):
            kernel = expand(line[len("kernel "):]).split()
        elif line.startswith("initrd "):
            initrd = expand(line[len("initrd "):]).split()
        elif line == "boot":
            booted = True
        else:
            raise ValueError(f"unexpected iPXE directive: {line}")
    return {"env": env, "kernel": kernel, "initrd": initrd, "boot": booted}


class BuilderTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="rescue-builder-test-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.assets = self.root / "assets"
        self.packages = self.root / "packages"
        self.assets.mkdir()
        (self.packages / ARCH).mkdir(parents=True)
        for name in ASSET_NAMES:
            (self.assets / name).write_bytes(b"synthetic Alpine artifact\x00" + name.encode())
        index_bytes = b"P:alpine-base\nV:3.24.3-r0\nA:x86_64\n\nP:nfs-utils\nV:2.8.4-r0\nA:x86_64\n"
        with tarfile.open(self.packages / ARCH / "APKINDEX.tar.gz", "w:gz") as archive:
            entry = tarfile.TarInfo("APKINDEX")
            entry.size = len(index_bytes)
            archive.addfile(entry, io.BytesIO(index_bytes))
        for filename in ("alpine-base-3.24.3-r0.apk", "nfs-utils-2.8.4-r0.apk"):
            (self.packages / ARCH / filename).write_bytes(b"synthetic cached APK\x00" + filename.encode())
        self.assets_manifest = {
            "release": RELEASE,
            "arch": ARCH,
            "files": {name: sha256(self.assets / name) for name in ASSET_NAMES},
        }
        self.packages_manifest = {
            "release": RELEASE,
            "arch": ARCH,
            "files": {
                path.relative_to(self.packages).as_posix(): sha256(path)
                for path in sorted((self.packages / ARCH).iterdir())
            },
        }
        self.config = {
            "boot_server": "192.168.66.1",
            "target_ip": "192.168.66.10",
            "boot_cidr": "192.168.66.0/24",
            "target_id": "lab-target-01",
            "nfs_export": "/srv/kvm-rescue",
        }
        self.config_path = self.root / "config.json"
        self.output = self.root / "bundle"
        self.save_inputs()

    def save_inputs(self):
        write_json(self.assets / "assets.json", self.assets_manifest)
        write_json(self.packages / "packages.json", self.packages_manifest)
        write_json(self.config_path, self.config)

    def add_initiator_package(self, packages=None, manifest=None):
        packages = self.packages if packages is None else packages
        manifest = self.packages_manifest if manifest is None else manifest
        package = packages / ARCH / "open-iscsi-2.1.13-r0.apk"
        package.write_bytes(b"fixture")
        manifest["files"][f"{ARCH}/{package.name}"] = sha256(package)
        write_json(packages / "packages.json", manifest)
        return package

    def build(self, succeeds=True):
        result = subprocess.run(
            [sys.executable, str(BUILDER), "build", "--assets", str(self.assets),
             "--packages", str(self.packages), "--config", str(self.config_path),
             "--output", str(self.output)],
            capture_output=True, text=True, timeout=15,
        )
        if succeeds:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue((result.stdout + result.stderr).strip(), "Failure needs an explanation")
        return result

    def assert_build_rejected_cleanly(self):
        before = {path.relative_to(self.root) for path in self.root.rglob("*")}
        result = self.build(succeeds=False)
        self.assertFalse(self.output.exists(), "Failed build published a partial bundle")
        after = {path.relative_to(self.root) for path in self.root.rglob("*")}
        self.assertEqual(after, before, "Failed build left staging files behind")
        return result

    def overlay(self):
        result = {}
        with tarfile.open(self.output / "rescue.apkovl.tar.gz", "r:gz") as archive:
            for member in archive.getmembers():
                name = member.name.removeprefix("./")
                path = PurePosixPath(name)
                self.assertFalse(path.is_absolute(), member.name)
                self.assertNotIn("..", path.parts, member.name)
                self.assertFalse(member.issym() or member.islnk(), member.name)
                if member.isfile():
                    result[name] = (archive.extractfile(member).read(), member)
        return result

    def test_iscsi_requires_an_initiator_and_does_not_publish_nfs_exports(self):
        fixture_iqn = "iqn.2026-12.invalid.kvm-rescue:ci-fixture"
        self.config["iscsi_iqn"] = fixture_iqn
        self.save_inputs()

        self.assert_build_rejected_cleanly()

        self.add_initiator_package()
        self.build()
        overlay = self.overlay()
        self.assertIn(b"open-iscsi", overlay["etc/apk/world"][0])
        self.assertIn(f"ISCSI_IQN={fixture_iqn}".encode(), overlay["etc/kvm-rescue.conf"][0])
        self.assertFalse((self.output / "nfs").exists())
        metadata = json.loads((self.output / "meta.json").read_text())
        self.assertEqual(metadata["persistence"], "iscsi-work")
        self.assertEqual(metadata["config"]["iscsi_iqn"], fixture_iqn)
        self.assertEqual(metadata["sources"]["packages"]["files"], self.packages_manifest["files"])
        with self.assertRaises(ValueError):
            builder_module().configuration(dict(self.config, iscsi_iqn="bad\nWORK_DIR=/tmp"))

    def test_another_package_cache_cannot_supply_the_missing_initiator(self):
        # Variant jobs stage independent package directories. Even when a sibling cache
        # has open-iscsi, an iSCSI build pointed at a cache without it must fail.
        other_packages = self.root / "packages-other"
        shutil.copytree(self.packages, other_packages)
        other_manifest = json.loads(json.dumps(self.packages_manifest))
        self.add_initiator_package(other_packages, other_manifest)

        self.config["iscsi_iqn"] = "iqn.2026-12.invalid.kvm-rescue:ci-fixture"
        self.save_inputs()
        rejection = self.assert_build_rejected_cleanly()
        self.assertIn("Restage packages with RESCUE_ISCSI=1", rejection.stderr)
        self.assertTrue((other_packages / ARCH / "open-iscsi-2.1.13-r0.apk").is_file())
        self.assertFalse((self.packages / ARCH / "open-iscsi-2.1.13-r0.apk").exists())

    def test_build_contains_verified_local_artifacts_and_repository(self):
        self.build()
        for name in ASSET_NAMES:
            self.assertEqual((self.output / name).read_bytes(), (self.assets / name).read_bytes())
        for relative in self.packages_manifest["files"]:
            self.assertEqual((self.output / "repository" / relative).read_bytes(),
                             (self.packages / relative).read_bytes())
        metadata = json.loads((self.output / "meta.json").read_text())
        self.assertIsInstance(metadata, dict)
        serialized = json.dumps(metadata)
        self.assertIn(RELEASE, serialized)
        self.assertIn(ARCH, serialized)

    def test_ipxe_boot_uses_local_repository_overlay_and_modloop(self):
        self.build()
        script = (self.output / "boot.ipxe").read_text()
        self.assertTrue(script.startswith("#!ipxe"))
        # Chained from kvm-web's menu, the menu's boot-server and boot-host win (they follow the
        # hub's current address); booted on its own, the address it was built with.
        self.assertIn("isset ${boot-server} || set boot-server 192.168.66.1\n", script)
        self.assertIn("isset ${boot-host} || set boot-host 192.168.66.1\n", script)
        self.assertIn("set base http://${boot-server}/rescue/alpine\n", script)
        self.assertIn(" kvm_rescue_server=${boot-host} ", script)
        expanded = script.replace("${base}", "http://192.168.66.1/rescue/alpine")
        self.assertIn("alpine_repo=http://192.168.66.1/rescue/alpine/repository", expanded)
        self.assertIn("modloop=http://192.168.66.1/rescue/alpine/modloop-lts", expanded)
        self.assertIn("apkovl=http://192.168.66.1/rescue/alpine/rescue.apkovl.tar.gz", expanded)
        self.assertIn("ip=dhcp", script)
        self.assertIn("initrd=initramfs-lts", script)
        self.assertRegex(expanded, r"(?m)^kernel\s+http://192\.168\.66\.1/rescue/alpine/vmlinuz-lts\s")
        self.assertRegex(expanded, r"(?m)^initrd\s+(?:--name initramfs-lts\s+)?http://192\.168\.66\.1/rescue/alpine/initramfs-lts(?:\s|$)")
        self.assertRegex(script, r"(?m)^boot(?:\s|$)")
        self.assertNotIn("dl-cdn.alpinelinux.org", script)

    def test_integrated_boot_listener_uses_configured_port(self):
        self.config["boot_port"] = "8001"
        self.save_inputs()
        self.build()
        script = (self.output / "boot.ipxe").read_text()
        self.assertIn("set boot-server 192.168.66.1:8001\n", script)
        self.assertIn("set boot-host 192.168.66.1\n", script)
        meta = json.loads((self.output / "meta.json").read_text())
        self.assertEqual(meta["boot"]["url"], "http://192.168.66.1:8001/rescue/alpine/boot.ipxe")
        self.assertFalse((self.output / "Caddyfile.boot.example").exists())

    def test_serial_console_puts_the_kernel_and_a_login_on_that_port(self):
        self.build()
        with tarfile.open(self.output / "rescue.apkovl.tar.gz") as archive:
            self.assertNotIn("etc/inittab", archive.getnames(), "without serial_console Alpine's own stays")
        self.assertNotIn("console=", (self.output / "boot.ipxe").read_text())

        self.config["serial_console"] = "ttyS1,115200"
        self.save_inputs()
        self.output = self.output.with_name(self.output.name + "-serial")
        self.build()
        self.assertIn(" console=tty0 console=ttyS1,115200 ", (self.output / "boot.ipxe").read_text())
        with tarfile.open(self.output / "rescue.apkovl.tar.gz") as archive:
            inittab = archive.extractfile("etc/inittab").read().decode()
            securetty = archive.extractfile("etc/securetty").read().decode().splitlines()
        self.assertIn("ttyS1::respawn:/sbin/getty -L 115200 ttyS1 vt100\n", inittab)
        self.assertIn("tty1::respawn:/sbin/getty 38400 tty1\n", inittab)
        self.assertTrue(inittab.startswith("::sysinit:/sbin/openrc sysinit\n"))
        self.assertEqual(securetty[0], "console")
        self.assertEqual(securetty[-1], "ttyS1")
        for bad in ("ttyS1", "ttyS9,115200", "ttyS1,115201", "ttyS1,115200 init=/bin/sh", "/dev/ttyS1,9600"):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "serial_console"):
                builder_module().configuration({**self.config, "serial_console": bad})

    def test_serial_console_diff_in_same_minimal_bundle_only_adds_console_and_login(self):
        module = builder_module()
        self.assertIsNone(module.serial_parts(self.config))
        plain_output = self.output
        self.build()
        plain_script = eval_ipxe_script((plain_output / "boot.ipxe").read_text())
        plain_overlay = self.overlay()
        plain_exports = (plain_output / "nfs" / "kvm-rescue.exports").read_bytes()

        self.config["serial_console"] = "ttyS1,115200"
        self.assertEqual(module.serial_parts(self.config), ("ttyS1", "115200"))
        self.save_inputs()
        serial_output = self.root / "bundle-serial"
        self.output = serial_output
        self.build()
        serial_script = eval_ipxe_script((serial_output / "boot.ipxe").read_text())
        serial_overlay = self.overlay()

        # Kernel URL, initrd line, boot directive, and all other kernel arguments stay identical;
        # only console=tty0 console=ttyS1,115200 is inserted right after kvm_rescue_server.
        self.assertEqual(plain_script["kernel"][0], serial_script["kernel"][0])
        self.assertEqual(plain_script["initrd"], serial_script["initrd"])
        self.assertTrue(plain_script["boot"] and serial_script["boot"])
        plain_args = plain_script["kernel"][1:]
        serial_args = serial_script["kernel"][1:]
        insert_at = plain_args.index("kvm_rescue_server=192.168.66.1") + 1
        self.assertEqual(
            serial_args,
            plain_args[:insert_at] + ["console=tty0", "console=ttyS1,115200"] + plain_args[insert_at:],
        )
        self.assertEqual(set(serial_overlay) - set(plain_overlay), {"etc/inittab", "etc/securetty"})
        self.assertEqual(set(plain_overlay) - set(serial_overlay), set())
        for name in plain_overlay:
            self.assertEqual(serial_overlay[name][0], plain_overlay[name][0], name)
        self.assertEqual((serial_output / "nfs" / "kvm-rescue.exports").read_bytes(), plain_exports)
        for name in ASSET_NAMES:
            self.assertEqual((serial_output / name).read_bytes(), (plain_output / name).read_bytes())

    def test_kvm_rescue_server_prefers_menu_value_and_keeps_builtin_default(self):
        self.config["boot_port"] = "8001"
        self.save_inputs()
        self.build()
        raw_script = (self.output / "boot.ipxe").read_text()

        # Omitted menu variables keep the built-in address and port.
        omitted = eval_ipxe_script(raw_script)
        self.assertEqual(omitted["env"]["boot-server"], "192.168.66.1:8001")
        self.assertEqual(omitted["env"]["boot-host"], "192.168.66.1")
        self.assertIn("kvm_rescue_server=192.168.66.1", omitted["kernel"])
        self.assertIn("alpine_repo=http://192.168.66.1:8001/rescue/alpine/repository", omitted["kernel"])
        self.assertIn("modloop=http://192.168.66.1:8001/rescue/alpine/modloop-lts", omitted["kernel"])
        self.assertIn("apkovl=http://192.168.66.1:8001/rescue/alpine/rescue.apkovl.tar.gz", omitted["kernel"])

        # Distinct menu-provided values override both variables without altering the built overlay.
        menu = eval_ipxe_script(raw_script, {"boot-server": "192.168.66.9:8001", "boot-host": "192.168.66.9"})
        self.assertIn("kvm_rescue_server=192.168.66.9", menu["kernel"])
        self.assertIn("alpine_repo=http://192.168.66.9:8001/rescue/alpine/repository", menu["kernel"])
        self.assertIn("modloop=http://192.168.66.9:8001/rescue/alpine/modloop-lts", menu["kernel"])
        self.assertIn("apkovl=http://192.168.66.9:8001/rescue/alpine/rescue.apkovl.tar.gz", menu["kernel"])
        self.assertEqual(menu["kernel"][0], "http://192.168.66.9:8001/rescue/alpine/vmlinuz-lts")
        self.assertEqual(menu["initrd"][-1], "http://192.168.66.9:8001/rescue/alpine/initramfs-lts")

        # Each variable falls back independently when only one is supplied by the menu.
        only_host = eval_ipxe_script(raw_script, {"boot-host": "192.168.66.9"})
        self.assertEqual(only_host["env"]["boot-server"], "192.168.66.1:8001")
        self.assertIn("kvm_rescue_server=192.168.66.9", only_host["kernel"])
        only_server = eval_ipxe_script(raw_script, {"boot-server": "192.168.66.9:8001"})
        self.assertEqual(only_server["env"]["boot-host"], "192.168.66.1")
        self.assertIn("kvm_rescue_server=192.168.66.1", only_server["kernel"])

        # Exercise the packaged rescue-work helper against the built config and rendered cmdline.
        contents = self.overlay()
        config_bytes = contents["etc/kvm-rescue.conf"][0]
        self.assertIn(b"NFS_SERVER=192.168.66.1\n", config_bytes)
        runtime_dir = self.root / "runtime-check"
        runtime_dir.mkdir()
        work_dir = (runtime_dir / "work").resolve()
        work_dir.mkdir()
        rescue_work = runtime_dir / "rescue-work"
        rescue_work.write_bytes(contents["usr/local/sbin/rescue-work"][0])
        rescue_work.chmod(0o755)
        conf_file = runtime_dir / "kvm-rescue.conf"
        conf_file.write_bytes(config_bytes)
        mounts_file = runtime_dir / "mounts"
        cmdline_file = runtime_dir / "cmdline"
        fake_noop = runtime_dir / "noop"
        fake_noop.write_text("#!/bin/sh\nexit 0\n")
        fake_noop.chmod(0o755)
        env = os.environ.copy()
        env.update({
            "RESCUE_WORK_TEST_MODE": "1",
            "RESCUE_WORK_TEST_CONFIG": str(conf_file),
            "RESCUE_WORK_TEST_MOUNTS": str(mounts_file),
            "RESCUE_WORK_TEST_CMDLINE": str(cmdline_file),
            "RESCUE_WORK_TEST_MOUNT": str(fake_noop),
            "RESCUE_WORK_TEST_SYNC": str(fake_noop),
            "RESCUE_WORK_TEST_WORK_DIR": str(work_dir),
        })
        cases = (
            ("menu-override", " ".join(menu["kernel"][1:]), "192.168.66.9"),
            ("menu-omitted", " ".join(omitted["kernel"][1:]), "192.168.66.1"),
            ("no-cmdline-param", "initrd=initramfs-lts ip=dhcp", "192.168.66.1"),
            ("malformed-ignored", "ip=dhcp kvm_rescue_server=192.168.66.9;bad kvm_rescue_server=01.2.3.4", "192.168.66.1"),
        )
        mount_opts = "rw,hard,vers=4.2,sec=sys,nodev,nosuid,noexec"
        for label, cmdline_text, expected_server in cases:
            with self.subTest(case=label):
                cmdline_file.write_text(cmdline_text + "\n")
                mounts_file.write_text(f"{expected_server}:/srv/kvm-rescue {work_dir} nfs4 {mount_opts} 0 0\n")
                result = subprocess.run(["sh", str(rescue_work), "status"], env=env,
                                        capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn(f"Verified NFSv4 work storage: {expected_server}:/srv/kvm-rescue -> {work_dir}/lab-target-01",
                              result.stdout)

    def test_malformed_serial_console_fails_cli_build_cleanly(self):
        for bad in ("", "ttyS1", "ttyS9,115200", "ttyS1,115201", "ttyS1,115200 init=/bin/sh",
                    "/dev/ttyS1,9600", "ttyS1,115200\n"):
            with self.subTest(bad=bad):
                self.config["serial_console"] = bad
                self.save_inputs()
                rejection = self.assert_build_rejected_cleanly()
                self.assertIn("serial_console", rejection.stderr)

    def test_bundle_preserves_http_overlay_warning_trigger_and_unvalidated_status(self):
        # Alpine mkinitfs 3.14.1 emits two non-fatal console lines when apkovl is fetched over
        # HTTP and the overlay leaves etc/fstab untouched (a reproduction target, not a boot failure).
        # Producing a bundle or serving HTTP bytes without an observed login prompt stays incomplete.
        self.build()
        rendered = eval_ipxe_script((self.output / "boot.ipxe").read_text())
        self.assertIn("apkovl=http://192.168.66.1/rescue/alpine/rescue.apkovl.tar.gz", rendered["kernel"])
        self.assertNotIn("etc/fstab", self.overlay())
        metadata = json.loads((self.output / "meta.json").read_text())
        self.assertIs(metadata["hardware_validated"], False)
        self.assertEqual(metadata["catalog_integration"], "manual-registration")

    def test_a_lan_in_shared_address_space_is_accepted(self):
        # Proxy-mode netboot boots targets on a LAN numbered from 100.64.0.0/10.
        self.config.update(boot_server="100.69.0.120", target_ip="100.69.0.117",
                           boot_cidr="100.69.0.0/23", boot_port="8001")
        self.save_inputs()
        self.build()
        script = (self.output / "boot.ipxe").read_text()
        self.assertIn("set boot-server 100.69.0.120:8001\n", script)
        exports = (self.output / "nfs" / "kvm-rescue.exports").read_text()
        self.assertIn(" 100.69.0.117/32(", exports)

    def test_overlay_installs_base_nfs_and_runtime_without_host_credentials(self):
        self.build()
        contents = self.overlay()
        self.assertIn("etc/.default_boot_services", contents)
        world = contents["etc/apk/world"][0].decode().splitlines()
        self.assertIn("alpine-base", world)
        self.assertIn("nfs-utils", world)
        self.assertNotIn("open-iscsi", world)
        config = contents["etc/kvm-rescue.conf"][0].decode()
        self.assertEqual(config.splitlines(), [
            "NFS_SERVER=192.168.66.1", "NFS_EXPORT=/srv/kvm-rescue", "WORK_DIR=/work",
            "TARGET_ID=lab-target-01", "TARGET_IP=192.168.66.10"])
        self.assertNotIn("ISCSI_IQN", config)
        self.assertFalse(any("open-iscsi" in name for name in self.packages_manifest["files"]))
        self.assertFalse(any("open-iscsi" in path.name for path in (self.output / "repository" / ARCH).iterdir()))
        metadata = json.loads((self.output / "meta.json").read_text())
        self.assertEqual(metadata["persistence"], "nfs-work")
        self.assertNotIn("iscsi_iqn", metadata["config"])
        runtime, member = contents["usr/local/sbin/rescue-work"]
        self.assertTrue(member.mode & 0o111, "rescue-work must be executable")
        self.assertTrue(runtime.startswith(b"#!"))
        edac, edac_member = contents["usr/local/sbin/rescue-edac"]
        self.assertTrue(edac_member.mode & 0o111, "rescue-edac must be executable")
        self.assertTrue(edac.startswith(b"#!/bin/sh\n"), "rescue-edac needs an executable LF shebang")
        inventory, inventory_member = contents["usr/local/sbin/rescue-inventory"]
        self.assertTrue(inventory_member.mode & 0o111, "rescue-inventory must be executable")
        self.assertTrue(inventory.startswith(b"#!/bin/sh\n"), "rescue-inventory needs an executable LF shebang")
        report, report_member = contents["usr/local/sbin/rescue-inventory-report"]
        self.assertTrue(report_member.mode & 0o111)
        self.assertTrue(report.startswith(b"#!/bin/sh\n"))
        bench, bench_member = contents["usr/local/sbin/rescue-bench"]
        self.assertTrue(bench_member.mode & 0o111, "rescue-bench must be executable")
        self.assertTrue(bench.startswith(b"#!/bin/sh\n"), "rescue-bench needs an executable LF shebang")
        bench_report, bench_report_member = contents["usr/local/sbin/rescue-bench-report"]
        self.assertTrue(bench_report_member.mode & 0o111)
        self.assertTrue(bench_report.startswith(b"#!/bin/sh\n"))
        clock, clock_member = contents["usr/local/sbin/rescue-clock"]
        self.assertTrue(clock_member.mode & 0o111, "rescue-clock must be executable")
        self.assertTrue(clock.startswith(b"#!/bin/sh\n"), "rescue-clock needs an executable LF shebang")
        self.assertNotIn("root/.ssh/id_rsa", contents)
        self.assertNotIn("root/.ssh/id_ed25519", contents)
        self.assertNotIn("etc/shadow", contents)

    def test_nfs_export_is_restricted_and_squashes_client_identity(self):
        self.build()
        exports = (self.output / "nfs" / "kvm-rescue.exports").read_text()
        active = [line for line in exports.splitlines() if line.strip() and not line.lstrip().startswith("#")]
        self.assertEqual(len(active), 1)
        entry = active[0]
        self.assertTrue(entry.startswith("/srv/kvm-rescue "), entry)
        self.assertIn("192.168.66.10/32(", entry)
        for option in ("rw", "sync", "no_subtree_check", "all_squash", "anonuid=65534", "anongid=65534"):
            self.assertIn(option, entry.split("(", 1)[1].rstrip(")").split(","))
        self.assertNotIn("no_root_squash", exports)
        self.assertNotIn("*", entry)
        self.assertNotIn("fsid=0", entry)
        prepare = self.output / "nfs" / "prepare-storage.sh"
        self.assertTrue(prepare.is_file())
        syntax = subprocess.run(["sh", "-n", str(prepare)], capture_output=True, text=True)
        self.assertEqual(syntax.returncode, 0, syntax.stderr)

    def test_default_nfs_export_is_documented_server_path(self):
        del self.config["nfs_export"]
        self.save_inputs()
        self.build()
        self.assertIn("/srv/kvm-rescue", (self.output / "nfs" / "kvm-rescue.exports").read_text())

    def rebuild(self, output, *, succeeds=True, extra=()):
        result = subprocess.run(
            [sys.executable, str(BUILDER), "build", "--from-bundle", str(self.output),
             "--config", str(self.config_path), "--output", str(output), *extra],
            capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode == 0, succeeds, result.stdout + result.stderr)
        return result

    def test_rebuild_from_a_bundle_reuses_its_verified_files_for_a_new_address_and_export(self):
        self.build()
        self.config.update(boot_server="192.168.66.2", target_ip="192.168.66.11",
                           nfs_export="/srv/kvm-rescue-test", boot_port="8001")
        self.save_inputs()
        second = self.root / "bundle-2"
        self.rebuild(second)
        first_meta = json.loads((self.output / "meta.json").read_text())
        meta = json.loads((second / "meta.json").read_text())
        self.assertEqual(meta["sources"], first_meta["sources"])
        self.assertEqual(meta["config"]["boot_server"], "192.168.66.2")
        self.assertEqual(meta["boot"]["url"], "http://192.168.66.2:8001/rescue/alpine/boot.ipxe")
        for name in ASSET_NAMES:
            # Same filesystem: hard links, so a rebuild on the hub's SD card costs no space.
            self.assertTrue((second / name).samefile(self.output / name), name)
        for relative in self.packages_manifest["files"]:
            self.assertEqual(sha256(second / "repository" / relative), self.packages_manifest["files"][relative])
        self.assertIn("set boot-server 192.168.66.2:8001\n", (second / "boot.ipxe").read_text())
        self.assertEqual((second / "nfs" / "kvm-rescue.exports").read_text().split(" ")[:2],
                         ["/srv/kvm-rescue-test", "192.168.66.11/32(rw,sync,no_subtree_check,all_squash,"
                          "anonuid=65534,anongid=65534,sec=sys)\n"])
        original_output, self.output = self.output, second
        config = self.overlay()["etc/kvm-rescue.conf"][0].decode()
        self.output = original_output
        self.assertIn("NFS_SERVER=192.168.66.2\nNFS_EXPORT=/srv/kvm-rescue-test\n", config)
        self.assertIn("TARGET_IP=192.168.66.11\n", config)
        self.assertEqual(meta["files"]["rescue.apkovl.tar.gz"], sha256(second / "rescue.apkovl.tar.gz"))

    def test_rebuild_refuses_a_changed_or_incomplete_bundle(self):
        self.build()
        (self.output / "modloop-lts").unlink()
        (self.output / "modloop-lts").write_bytes(b"replaced on the hub")
        second = self.root / "bundle-2"
        self.rebuild(second, succeeds=False)
        self.assertFalse(second.exists())
        meta = json.loads((self.output / "meta.json").read_text())
        del meta["sources"]
        write_json(self.output / "meta.json", meta)
        self.rebuild(second, succeeds=False)
        self.assertFalse(second.exists())

    def test_build_takes_staged_inputs_or_a_bundle_never_both(self):
        self.build()
        second = self.root / "bundle-2"
        for extra in (("--assets", str(self.assets)), ("--assets", str(self.assets), "--packages", str(self.packages))):
            with self.subTest(extra=extra):
                self.rebuild(second, succeeds=False, extra=extra)
                self.assertFalse(second.exists())
        result = subprocess.run([sys.executable, str(BUILDER), "build", "--assets", str(self.assets),
                                 "--config", str(self.config_path), "--output", str(second)],
                                capture_output=True, text=True, timeout=15)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(second.exists())

    def test_existing_output_is_never_replaced(self):
        self.output.mkdir()
        marker = self.output / "keep.txt"
        marker.write_text("existing deployment\n")
        self.build(succeeds=False)
        self.assertEqual(marker.read_text(), "existing deployment\n")
        self.assertEqual(list(self.output.iterdir()), [marker])

    def test_existing_empty_output_is_not_reused(self):
        self.output.mkdir()
        self.build(succeeds=False)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_existing_output_symlink_is_never_replaced(self):
        destination = self.root / "existing-deployment"
        destination.mkdir()
        marker = destination / "keep.txt"
        marker.write_text("existing deployment\n")
        self.output.symlink_to(destination, target_is_directory=True)
        self.build(succeeds=False)
        self.assertTrue(self.output.is_symlink())
        self.assertEqual(marker.read_text(), "existing deployment\n")
        self.assertEqual(list(destination.iterdir()), [marker])

    def test_dangling_output_symlink_is_never_replaced(self):
        destination = self.root / "not-yet-created"
        self.output.symlink_to(destination, target_is_directory=True)
        self.build(succeeds=False)
        self.assertTrue(self.output.is_symlink())
        self.assertFalse(destination.exists())

    def test_malformed_json_leaves_no_output(self):
        self.config_path.write_text('{"boot_server":')
        self.assert_build_rejected_cleanly()

    def test_config_must_be_an_object(self):
        for value in ([], None, "192.168.66.1"):
            with self.subTest(value=value):
                write_json(self.config_path, value)
                self.assert_build_rejected_cleanly()

    def test_invalid_config_values_are_rejected(self):
        invalid = {
            "boot_server": ["example.test", "192.168.66.1;id", "127.0.0.1", "::1", "192.168.67.1"],
            "target_ip": ["*", "192.168.66.1", "192.168.67.10", "192.168.66.0", "192.168.66.255"],
            "boot_cidr": ["*", "192.168.66.1/24", "not-a-network", "::/64", "8.8.8.0/24", "100.128.0.0/24"],
            "target_id": ["", "../escape", "target/child", "target;id", "target\nsecond", "*"],
            "nfs_export": ["/", "relative/path", "/etc/kvm", "/srv/../etc", "/srv/rescue;id", "/srv/one two", "/srv/rescue\n*"],
            "boot_port": ["0", "65536", "80;id", "eighty", ""],
        }
        baseline = self.config.copy()
        for field, values in invalid.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    self.config = dict(baseline, **{field: value})
                    self.save_inputs()
                    self.assert_build_rejected_cleanly()

    def test_required_configuration_fields_cannot_be_omitted(self):
        baseline = self.config.copy()
        for field in ("boot_server", "target_ip", "boot_cidr", "target_id"):
            with self.subTest(field=field):
                self.config = baseline.copy()
                del self.config[field]
                self.save_inputs()
                self.assert_build_rejected_cleanly()

    def test_tampered_asset_is_rejected(self):
        (self.assets / "vmlinuz-lts").write_bytes(b"changed after checksum was recorded")
        self.assert_build_rejected_cleanly()

    def test_missing_asset_is_rejected(self):
        (self.assets / "modloop-lts").unlink()
        self.assert_build_rejected_cleanly()

    def test_tampered_repository_file_is_rejected(self):
        (self.packages / ARCH / "APKINDEX.tar.gz").write_bytes(b"unverified replacement index")
        self.assert_build_rejected_cleanly()

    def test_missing_repository_package_is_rejected(self):
        (self.packages / ARCH / "nfs-utils-2.8.4-r0.apk").unlink()
        self.assert_build_rejected_cleanly()

    def test_repository_requires_an_index(self):
        relative = f"{ARCH}/APKINDEX.tar.gz"
        (self.packages / relative).unlink()
        del self.packages_manifest["files"][relative]
        self.save_inputs()
        self.assert_build_rejected_cleanly()

    def test_repository_requires_cached_packages(self):
        for relative in list(self.packages_manifest["files"]):
            if relative.endswith(".apk"):
                (self.packages / relative).unlink()
                del self.packages_manifest["files"][relative]
        self.save_inputs()
        self.assert_build_rejected_cleanly()

    def test_manifest_release_and_architecture_must_match_supported_build(self):
        for manifest in (self.assets_manifest, self.packages_manifest):
            for field, bad in (("release", "3.23.0"), ("arch", "aarch64")):
                with self.subTest(manifest="assets" if manifest is self.assets_manifest else "packages", field=field):
                    original = manifest[field]
                    manifest[field] = bad
                    self.save_inputs()
                    self.assert_build_rejected_cleanly()
                    manifest[field] = original
                    self.save_inputs()

    def test_packages_may_come_from_a_newer_point_release_of_the_same_series(self):
        # Alpine's v3.24 repository only serves the newest point release (3.24.3 -> 3.24.4).
        self.packages_manifest["release"] = "3.24.4"
        self.save_inputs()
        self.build()

    def test_boot_assets_and_other_series_still_need_an_exact_match(self):
        for manifest, bad in ((self.assets_manifest, "3.24.4"), (self.packages_manifest, "3.25.0"),
                              (self.packages_manifest, "3.24"), (self.packages_manifest, "3.24.4-r0")):
            with self.subTest(manifest="assets" if manifest is self.assets_manifest else "packages", release=bad):
                original = manifest["release"]
                manifest["release"] = bad
                self.save_inputs()
                self.assert_build_rejected_cleanly()
                manifest["release"] = original
                self.save_inputs()

    def test_manifest_path_traversal_is_rejected(self):
        outside = self.root / "outside.apk"
        outside.write_bytes(b"must never become a repository artifact")
        for relative in ("../outside.apk", str(outside), f"{ARCH}/../../outside.apk"):
            with self.subTest(relative=relative):
                self.packages_manifest["files"][relative] = sha256(outside)
                self.save_inputs()
                self.assert_build_rejected_cleanly()
                del self.packages_manifest["files"][relative]

    def test_missing_asset_checksum_is_rejected(self):
        del self.assets_manifest["files"]["initramfs-lts"]
        self.save_inputs()
        self.assert_build_rejected_cleanly()

    def test_invalid_checksum_encoding_is_rejected(self):
        self.assets_manifest["files"]["initramfs-lts"] = "not-sha256"
        self.save_inputs()
        self.assert_build_rejected_cleanly()

    def test_interrupted_copy_leaves_no_partial_output_or_staging_files(self):
        module = builder_module()
        original_copy = module.shutil.copyfile
        copied = []

        def fail_second_copy(source, destination):
            copied.append(destination)
            if len(copied) == 2:
                Path(destination).write_bytes(b"partial write")
                raise OSError("injected storage failure")
            return original_copy(source, destination)

        before = {path.relative_to(self.root) for path in self.root.rglob("*")}
        with mock.patch.object(module.shutil, "copyfile", side_effect=fail_second_copy):
            with self.assertRaisesRegex(OSError, "injected storage failure"):
                module.build(self.assets, self.packages, self.config_path, self.output)
        self.assertEqual(len(copied), 2)
        self.assertFalse(self.output.exists())
        self.assertEqual({path.relative_to(self.root) for path in self.root.rglob("*")}, before)


class FetchTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="rescue-fetch-test-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.archive = self.root / "alpine-netboot.tar.gz"
        self.output = self.root / "assets"
        self.module = builder_module()

    def make_archive(self, extra=(), omit=()):
        with tarfile.open(self.archive, "w:gz") as archive:
            for name in ASSET_NAMES:
                if name in omit:
                    continue
                data = b"synthetic boot artifact " + name.encode()
                entry = tarfile.TarInfo("boot/" + name)
                entry.size = len(data)
                archive.addfile(entry, io.BytesIO(data))
            for entry, data in extra:
                entry.size = len(data)
                archive.addfile(entry, io.BytesIO(data))
        self.pin = dict(self.module.RELEASE, size=self.archive.stat().st_size, sha256=sha256(self.archive))

    def fetch(self):
        with mock.patch.object(self.module, "RELEASE", self.pin), \
             mock.patch.object(self.module.urllib.request, "urlopen", side_effect=AssertionError("unexpected network access")), \
             contextlib.redirect_stdout(io.StringIO()):
            self.module.fetch(self.output, self.archive)

    def assert_fetch_rejected_cleanly(self):
        before = {path.relative_to(self.root) for path in self.root.rglob("*")}
        with self.assertRaises((ValueError, OSError, tarfile.TarError)):
            self.fetch()
        self.assertFalse(self.output.exists())
        self.assertEqual({path.relative_to(self.root) for path in self.root.rglob("*")}, before)

    def test_fetch_extracts_only_named_artifacts_and_records_hashes(self):
        self.make_archive()
        self.fetch()
        self.assertEqual({path.name for path in self.output.iterdir()}, {*ASSET_NAMES, "assets.json"})
        manifest = json.loads((self.output / "assets.json").read_text())
        self.assertEqual(manifest["release"], RELEASE)
        self.assertEqual(manifest["arch"], ARCH)
        self.assertEqual(manifest["files"], {name: sha256(self.output / name) for name in ASSET_NAMES})

    def test_fetch_rejects_wrong_pinned_size_or_checksum(self):
        self.make_archive()
        original = self.pin.copy()
        for key, bad in (("size", self.pin["size"] + 1), ("sha256", "0" * 64)):
            with self.subTest(field=key):
                self.pin = dict(original, **{key: bad})
                self.assert_fetch_rejected_cleanly()

    def test_fetch_rejects_missing_required_artifact(self):
        self.make_archive(omit=("modloop-lts",))
        self.assert_fetch_rejected_cleanly()

    def test_fetch_rejects_symlink_and_hardlink_boot_artifacts(self):
        for kind in (tarfile.SYMTYPE, tarfile.LNKTYPE):
            with self.subTest(type=kind):
                link = tarfile.TarInfo("boot/vmlinuz-lts")
                link.type = kind
                link.linkname = "../../outside"
                self.make_archive(extra=((link, b""),), omit=("vmlinuz-lts",))
                self.assert_fetch_rejected_cleanly()

    def test_fetch_rejects_duplicate_and_traversing_boot_artifact_names(self):
        for name in ("boot/vmlinuz-lts", "../../vmlinuz-lts", "/boot/vmlinuz-lts"):
            with self.subTest(name=name):
                extra = tarfile.TarInfo(name)
                self.make_archive(extra=((extra, b"unexpected duplicate or unsafe path"),))
                self.assert_fetch_rejected_cleanly()

    def test_fetch_never_extracts_unrelated_archive_entries(self):
        traversal = tarfile.TarInfo("../../unwanted-file")
        link = tarfile.TarInfo("unexpected-link")
        link.type = tarfile.SYMTYPE
        link.linkname = "../../outside"
        self.make_archive(extra=((traversal, b"unsafe path"), (link, b"")))
        self.fetch()
        self.assertEqual({path.name for path in self.output.iterdir()}, {*ASSET_NAMES, "assets.json"})
        self.assertEqual({path.name for path in self.root.iterdir()}, {self.archive.name, self.output.name})


if __name__ == "__main__":
    unittest.main()
