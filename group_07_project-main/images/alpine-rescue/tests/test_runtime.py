#!/usr/bin/env python3
"""Host-side tests: fake mount table/commands, no root or NFS server needed."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "runtime/rescue-work"
OPTIONS = "rw,hard,vers=4.2,sec=sys,nodev,nosuid,noexec,proto=tcp"


def mount_escape(value):
    return str(value).replace("\\", "\\134").replace(" ", "\\040").replace("\t", "\\011").replace("\n", "\\012")


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="rescue-runtime-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.work = self.root / "work"
        self.work.mkdir()
        self.config = self.root / "rescue.conf"
        self.mounts = self.root / "mounts"
        self.calls = self.root / "mount.calls"
        self.mounts.write_text("")
        self.write_config()
        self.fake_mount = self.root / "fake-mount"
        self.fake_mount.write_text(
            '#!/bin/sh\nset -eu\nprintf "%s\\n" "$@" > "$TEST_MOUNT_CALLS"\n'
            'if [ "${TEST_MOUNT_FAIL:-0}" = 1 ]; then exit 1; fi\n'
            'if [ "${TEST_MOUNT_UPDATE:-1}" = 1 ]; then\n'
            '  printf "%s\\n" "$TEST_MOUNT_LINE" > "$RESCUE_WORK_TEST_MOUNTS"\n'
            'fi\n'
        )
        self.fake_mount.chmod(0o700)
        self.fake_sync = self.root / "fake-sync"
        self.fake_sync.write_text('#!/bin/sh\nexit "${TEST_SYNC_FAIL:-0}"\n')
        self.fake_sync.chmod(0o700)
        self.fake_inventory = self.root / "fake-inventory"
        self.fake_inventory.write_text('#!/bin/sh\nprintf "%s\\n" "${TEST_INVENTORY_DATA:-snapshot-one}"\n')
        self.fake_inventory.chmod(0o700)
        self.fake_edac = self.root / "fake-edac"
        self.fake_edac.write_text('#!/bin/sh\nprintf "%s\\n" "${TEST_EDAC_DATA:-edac-one}"\n')
        self.fake_edac.chmod(0o700)
        self.fake_clock = self.root / "fake-clock"
        self.fake_clock.write_text('#!/bin/sh\nprintf "%s\\n" "${TEST_CLOCK_DATA:-clock-one}"\n')
        self.fake_clock.chmod(0o700)
        self.fake_addresses = self.root / "fake-ip"
        self.fake_addresses.write_text(
            '#!/bin/sh\n[ "$*" = "-4 -o addr show" ] || exit 9\n'
            'printf "%s\\n" "1: lo    inet 127.0.0.1/8 scope host lo" '
            '"2: eth0    inet ${TEST_TARGET_ADDRESS:-192.168.66.10}/24 brd 192.168.66.255 scope global eth0"\n')
        self.fake_addresses.chmod(0o700)
        self.env = os.environ.copy()
        self.env.update({
            "RESCUE_WORK_TEST_MODE": "1",
            "RESCUE_WORK_TEST_CONFIG": str(self.config),
            "RESCUE_WORK_TEST_MOUNTS": str(self.mounts),
            "RESCUE_WORK_TEST_MOUNT": str(self.fake_mount),
            "RESCUE_WORK_TEST_SYNC": str(self.fake_sync),
            "RESCUE_WORK_TEST_INVENTORY": str(self.fake_inventory),
            "RESCUE_WORK_TEST_EDAC": str(self.fake_edac),
            "RESCUE_WORK_TEST_CLOCK": str(self.fake_clock),
            "RESCUE_WORK_TEST_ADDRESSES": str(self.fake_addresses),
            "RESCUE_WORK_TEST_WORK_DIR": str(self.work),
            "TEST_MOUNT_CALLS": str(self.calls),
            "TEST_MOUNT_LINE": self.mount_line(),
            "TEST_MOUNT_FAIL": "0",
            "TEST_MOUNT_UPDATE": "1",
            "TEST_SYNC_FAIL": "0",
        })

    def write_config(self, **overrides):
        fields = {"NFS_SERVER": "192.168.66.1", "NFS_EXPORT": "/srv/kvm-rescue",
                  "WORK_DIR": "/work", "TARGET_ID": "target-01"}
        fields.update(overrides)
        self.config.write_text("# Literal values, never sourced\n\n" + "".join(
            f"{key}={value}\n" for key, value in fields.items()
        ))

    def mount_line(self, source="192.168.66.1:/srv/kvm-rescue", kind="nfs4", options=OPTIONS, path=None):
        return f"{mount_escape(source)} {mount_escape(path or self.work)} {kind} {options} 0 0"

    def mounted(self):
        self.mounts.write_text(self.mount_line() + "\n")

    def run_cli(self, *arguments, ok=True):
        result = subprocess.run(["sh", str(SCRIPT), *arguments], env=self.env,
                                text=True, capture_output=True, timeout=5)
        if ok:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def marker(self, token="before-reboot"):
        return self.work / "target-01" / f".rescue-probe-{token}" / "marker"

    def test_iscsi_work_storage_is_bound_to_portal_lun_and_iqn(self):
        iqn = "iqn.2026-12.lan.kvm-hub:rescue"
        self.write_config(ISCSI_IQN=iqn)
        session = self.root / "class/iscsi_session/session3"
        connection = self.root / "class/iscsi_connection/connection3:0"
        connection.mkdir(parents=True)
        (connection / "address").write_text("192.168.66.1\n")
        (connection / "port").write_text("3260\n")
        block = session / "device/target3:0:0/3:0:0:1/block"
        (block / "sdb").mkdir(parents=True)
        login = self.root / "login"
        login.write_text('#!/bin/sh\necho "$@" > "$RESCUE_WORK_TEST_SYS/args"\n'
                         'echo "$4" > "$RESCUE_WORK_TEST_SYS/class/iscsi_session/session3/targetname"\n')
        login.chmod(0o700)
        line = self.mount_line("/dev/sdb", "ext4", "rw,nodev,nosuid,noexec")
        self.env.update(RESCUE_WORK_TEST_SYS=str(self.root), RESCUE_WORK_TEST_LOGIN=str(login), TEST_MOUNT_LINE=line)
        self.run_cli("mount")
        self.assertIn(f"-t {iqn} -g 1 -a 192.168.66.1 -p 3260", (self.root / "args").read_text())
        self.assertIn("/dev/sdb", self.calls.read_text())
        self.assertIn("iSCSI", self.run_cli("status").stdout)
        self.run_cli("probe-write", "test")
        self.run_cli("probe-check", "test")
        for wrong in [line.replace("sdb", "sda"), line.replace("nodev,", ""), line.replace("ext4", "ext3")]:
            self.mounts.write_text(wrong + "\n")
            self.run_cli("inventory", ok=False)
        self.mounts.write_text(line + "\n")
        (block / "sdc").mkdir()
        self.run_cli("status", ok=False)
        (block / "sdc").rmdir()
        (connection / "address").write_text("192.168.66.2")
        self.run_cli("status", ok=False)
        (connection / "address").write_text("192.168.66.1")
        (session / "targetname").write_text(iqn + "-other")
        self.run_cli("probe-check", "test", ok=False)

    def test_no_local_fallback_when_unmounted(self):
        self.run_cli("status", ok=False)
        self.run_cli("inventory", ok=False)
        self.run_cli("edac", ok=False)
        self.run_cli("clock", ok=False)
        self.run_cli("probe-write", "before-reboot", ok=False)
        self.run_cli("probe-check", "before-reboot", ok=False)
        self.assertEqual(list(self.work.iterdir()), [])
        self.assertFalse(self.calls.exists())

    def test_inventory_is_published_only_on_verified_work_storage(self):
        self.mounted()
        target = self.work / "target-01"
        self.run_cli("inventory")
        self.assertEqual((target / "inventory.json").read_text(), "snapshot-one\n")
        self.env["TEST_INVENTORY_DATA"] = "snapshot-two"
        self.run_cli("inventory")
        self.assertEqual((target / "inventory.json").read_text(), "snapshot-two\n")
        self.assertEqual(list(target.iterdir()), [target / "inventory.json"])
        (target / "inventory.json").unlink()
        (target / "inventory.json").symlink_to(self.root / "outside")
        self.run_cli("inventory", ok=False)
        self.assertFalse((self.root / "outside").exists())

    def test_edac_is_atomically_published_on_verified_work_storage(self):
        self.mounted()
        target = self.work / "target-01"
        self.run_cli("edac")
        self.assertEqual((target / "edac.json").read_text(), "edac-one\n")
        self.env["TEST_EDAC_DATA"] = "edac-two"
        self.run_cli("edac")
        self.assertEqual((target / "edac.json").read_text(), "edac-two\n")
        self.env["TEST_EDAC_DATA"] = "x" * 8192
        self.run_cli("edac", ok=False)
        self.assertEqual((target / "edac.json").read_text(), "edac-two\n")
        (target / "edac.json").unlink()
        (target / "edac.json").symlink_to(self.root / "outside")
        self.run_cli("edac", ok=False)
        self.assertFalse((self.root / "outside").exists())

    def test_clock_is_atomically_published_on_verified_work_storage(self):
        self.mounted()
        target = self.work / "target-01"
        self.run_cli("clock")
        self.assertEqual((target / "clock.json").read_text(), "clock-one\n")
        self.env["TEST_CLOCK_DATA"] = "clock-two"
        self.run_cli("clock")
        self.assertEqual((target / "clock.json").read_text(), "clock-two\n")
        self.env["TEST_CLOCK_DATA"] = "x" * 8192
        self.run_cli("clock", ok=False)
        self.assertEqual((target / "clock.json").read_text(), "clock-two\n")
        (target / "clock.json").unlink()
        (target / "clock.json").symlink_to(self.root / "outside")
        self.run_cli("clock", ok=False)
        self.assertFalse((self.root / "outside").exists())

    def test_mount_uses_required_options_and_verifies_result(self):
        self.run_cli("mount")
        # mount.nfs4 itself: busybox mount would drop nodev, nosuid and noexec when it
        # falls back to that helper.
        self.assertEqual(self.calls.read_text().splitlines(), [
            "192.168.66.1:/srv/kvm-rescue", str(self.work),
            "-o", "rw,hard,vers=4,sec=sys,nodev,nosuid,noexec",
        ])
        self.calls.unlink()
        self.run_cli("mount")
        self.assertFalse(self.calls.exists(), "Already mounted storage must not be remounted")
        self.run_cli("status")

    def test_the_boot_menus_hub_address_wins_over_the_built_one(self):
        # boot.ipxe passes kvm_rescue_server=${boot-host}: the hub's address when the menu was
        # served, which follows a new lease (netboot ADDR=auto). A bad value is ignored.
        cmdline = self.root / "cmdline"
        self.env["RESCUE_WORK_TEST_CMDLINE"] = str(cmdline)
        cmdline.write_text("BOOT_IMAGE=vmlinuz-lts ip=dhcp kvm_rescue_server=192.168.66.5 quiet\n")
        self.env["TEST_MOUNT_LINE"] = self.mount_line(source="192.168.66.5:/srv/kvm-rescue")
        self.run_cli("mount")
        self.assertIn("192.168.66.5:/srv/kvm-rescue", self.calls.read_text().splitlines())

        self.mounts.write_text("")
        cmdline.write_text("ip=dhcp kvm_rescue_server=192.168.66.5;reboot kvm_rescue_server=01.2.3.4\n")
        self.env["TEST_MOUNT_LINE"] = self.mount_line()
        self.run_cli("mount")
        self.assertIn("192.168.66.1:/srv/kvm-rescue", self.calls.read_text().splitlines())

    def test_production_mount_uses_the_nfs_utils_helper(self):
        script = SCRIPT.read_text()
        self.assertIn("MOUNT_COMMAND=/sbin/mount.nfs4\n", script)
        self.assertNotIn("MOUNT_COMMAND=/bin/mount\n", script)

    def test_mount_warns_when_this_machine_lacks_the_exported_address(self):
        self.write_config(TARGET_IP="192.168.66.10")
        result = self.run_cli("mount")
        self.assertEqual(result.stderr, "")
        self.mounts.write_text("")
        self.env["TEST_TARGET_ADDRESS"] = "192.168.66.103"
        result = self.run_cli("mount")
        self.assertIn("does not have 192.168.66.10", result.stderr)
        self.assertIn("192.168.66.103/24", result.stderr)
        self.assertIn("--target-ip", result.stderr)
        # A prefix of another address is not a match.
        self.mounts.write_text("")
        self.write_config(TARGET_IP="192.168.66.10")
        self.env["TEST_TARGET_ADDRESS"] = "192.168.66.100"
        self.assertIn("does not have", self.run_cli("mount").stderr)

    def test_target_ip_must_be_canonical_ipv4(self):
        for value in ("192.168.66.010", "192.168.66", "host.example", "192.168.66.10 x"):
            with self.subTest(value=value):
                self.write_config(TARGET_IP=value)
                self.run_cli("mount", ok=False)
                self.assertFalse(self.calls.exists())

    def test_mount_command_success_without_real_mount_is_rejected(self):
        self.env["TEST_MOUNT_UPDATE"] = "0"
        self.run_cli("mount", ok=False)
        self.run_cli("probe-write", "not-persistent", ok=False)
        self.assertEqual(list(self.work.iterdir()), [])
        self.env["TEST_MOUNT_FAIL"] = "1"
        self.run_cli("mount", ok=False)

    def test_wrong_server_export_type_or_options_cannot_pass(self):
        invalid = [
            self.mount_line(source="192.168.66.2:/srv/kvm-rescue"),
            self.mount_line(source="192.168.66.1:/other"),
            self.mount_line(kind="tmpfs"),
            self.mount_line(kind="nfs"),
            self.mount_line(options=OPTIONS.replace("vers=4.2", "vers=3")),
            self.mount_line(options=OPTIONS.replace("hard", "soft")),
            self.mount_line(options=OPTIONS.replace("sec=sys", "sec=krb5")),
            self.mount_line(options=OPTIONS.replace("rw", "ro")),
        ]
        invalid += [self.mount_line(options=OPTIONS.replace("," + option, ""))
                    for option in ("nodev", "nosuid", "noexec")]
        for line in invalid:
            with self.subTest(mount=line):
                self.mounts.write_text(line + "\n")
                self.run_cli("status", ok=False)
                self.run_cli("probe-write", "wrong-mount", ok=False)
                self.run_cli("mount", ok=False)
                self.assertFalse(self.calls.exists(), "Do not stack NFS over an existing mount")
                self.assertEqual(list(self.work.iterdir()), [])

    def test_decodes_kernel_mount_paths_without_newline_aliases(self):
        self.work = self.root / "work with spaces"
        self.work.mkdir()
        self.env["RESCUE_WORK_TEST_WORK_DIR"] = str(self.work)
        self.mounted()
        self.run_cli("status")
        self.run_cli("probe-write", "spaces")
        self.run_cli("probe-check", "spaces")
        self.mounts.write_text(self.mount_line(path=str(self.work) + "\n") + "\n")
        self.run_cli("status", ok=False)

    def test_stacked_and_nested_mounts_are_rejected(self):
        self.mounts.write_text(self.mount_line() + "\n" + self.mount_line() + "\n")
        self.run_cli("status", ok=False)
        self.mounts.write_text(self.mount_line() + "\n" + self.mount_line(
            source="tmpfs", kind="tmpfs", path=self.work / "target-01") + "\n")
        self.run_cli("probe-write", "nested", ok=False)
        self.assertEqual(list(self.work.iterdir()), [])

    def test_probe_survives_new_process_and_mount_then_checks_exact_data(self):
        self.mounted()
        self.run_cli("probe-write", "before-reboot")
        expected = ("rescue-work-v1\nserver=192.168.66.1\nexport=/srv/kvm-rescue\n"
                    "target=target-01\ntoken=before-reboot\n")
        self.assertEqual(self.marker().read_text(), expected)
        # A fresh CLI process has no in-memory state. Requiring remount models
        # the target-side reboot boundary; physical NFS persistence is separate.
        self.mounts.write_text("")
        self.run_cli("probe-check", "before-reboot", ok=False)
        self.run_cli("mount")
        self.run_cli("probe-check", "before-reboot")
        self.run_cli("probe-write", "before-reboot", ok=False)
        self.assertEqual(self.marker().read_text(), expected)
        self.marker().write_text(expected + "corruption\n")
        self.run_cli("probe-check", "before-reboot", ok=False)

    def test_missing_marker_or_failed_flush_is_not_reported_as_success(self):
        self.mounted()
        self.run_cli("probe-check", "missing", ok=False)
        self.env["TEST_SYNC_FAIL"] = "1"
        self.run_cli("probe-write", "flush-failed", ok=False)
        self.env["TEST_SYNC_FAIL"] = "0"
        self.run_cli("probe-write", "flush-failed", ok=False)

    def test_symlink_target_probe_marker_and_mount_paths_are_rejected(self):
        self.mounted()
        outside = self.root / "outside"
        outside.mkdir()
        target = self.work / "target-01"
        target.symlink_to(outside, target_is_directory=True)
        self.run_cli("probe-write", "symlink", ok=False)
        self.assertEqual(list(outside.iterdir()), [])
        target.unlink()
        target.mkdir()
        probe = target / ".rescue-probe-symlink"
        probe.symlink_to(outside, target_is_directory=True)
        self.run_cli("probe-write", "symlink", ok=False)
        self.run_cli("probe-check", "symlink", ok=False)
        probe.unlink()
        self.run_cli("probe-write", "symlink")
        original = self.marker("symlink").read_text()
        self.marker("symlink").unlink()
        external_marker = outside / "marker"
        external_marker.write_text(original)
        self.marker("symlink").symlink_to(external_marker)
        self.run_cli("probe-check", "symlink", ok=False)
        alias = self.root / "alias"
        alias.symlink_to(self.work, target_is_directory=True)
        self.env["RESCUE_WORK_TEST_WORK_DIR"] = str(alias)
        self.mounts.write_text(self.mount_line(path=alias) + "\n")
        self.run_cli("status", ok=False)
        self.run_cli("mount", ok=False)

    def test_config_values_are_validated_and_never_executed(self):
        self.mounted()
        for fields in (
            {"NFS_SERVER": "256.1.2.3"}, {"NFS_SERVER": "127.1"},
            {"NFS_SERVER": "010.1.2.3"}, {"NFS_SERVER": "server.example"},
            {"NFS_EXPORT": "relative"}, {"NFS_EXPORT": "/srv/../private"},
            {"NFS_EXPORT": "/srv//images"}, {"NFS_EXPORT": "/srv/images/"},
            {"NFS_EXPORT": "/srv/./images"}, {"NFS_EXPORT": "/srv with spaces"},
            {"WORK_DIR": "/tmp"}, {"TARGET_ID": "../escape"},
            {"TARGET_ID": "-option"}, {"TARGET_ID": "x" * 65},
            {"TARGET_ID": f"$(touch {self.root}/executed)"},
        ):
            with self.subTest(config=fields):
                self.write_config(**fields)
                self.run_cli("probe-write", "validation", ok=False)
        self.assertFalse((self.root / "executed").exists())
        self.assertEqual(list(self.work.iterdir()), [])
        self.write_config()
        with self.config.open("a") as stream:
            stream.write("TARGET_ID=duplicate\n")
        self.run_cli("status", ok=False)

    def test_token_validation_and_no_overwrite_even_for_incomplete_probe(self):
        self.mounted()
        for token in ("", "../escape", "-option", "token/child", "x" * 65, "two words"):
            with self.subTest(token=token):
                self.run_cli("probe-write", token, ok=False)
        target = self.work / "target-01"
        target.mkdir()
        (target / ".rescue-probe-interrupted").mkdir()
        self.run_cli("probe-write", "interrupted", ok=False)
        self.run_cli("probe-check", "interrupted", ok=False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
