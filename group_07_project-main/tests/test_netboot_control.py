"""Service toggle tests with a private config and fake systemctl."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/netboot_control.py"


class NetbootControlTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="netboot-control-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = self.root / "netboot.conf"
        self.config.write_text("# isolated boot network\nENABLE=0\nIFACE=boot0\n")
        self.config.chmod(0o600)
        self.log = self.root / "systemctl.log"
        self.fake = self.root / "systemctl"
        self.fake.write_text("#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$NETBOOT_CONTROL_TEST_LOG\"\n"
                             "case \"$*\" in *\"$NETBOOT_CONTROL_TEST_FAIL\"*) "
                             "[ -z \"$NETBOOT_CONTROL_TEST_FAIL\" ] || exit 1 ;; esac\n")
        self.fake.chmod(0o755)

    def run_control(self, state, fail=""):
        env = os.environ.copy()
        env.update({"NETBOOT_CONTROL_TEST_MODE": "1",
                    "NETBOOT_CONTROL_TEST_CONFIG": str(self.config),
                    "NETBOOT_CONTROL_TEST_SYSTEMCTL": str(self.fake),
                    "NETBOOT_CONTROL_TEST_LOG": str(self.log),
                    "NETBOOT_CONTROL_TEST_FAIL": fail})
        return subprocess.run([sys.executable, str(SCRIPT), state], env=env,
                              text=True, capture_output=True, timeout=5)

    def test_enable_disable_and_idempotence(self):
        self.assertEqual(self.run_control("enable").returncode, 0)
        self.assertIn("ENABLE=1\n", self.config.read_text())
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.run_control("enable").returncode, 0)
        self.assertEqual(len(self.log.read_text().splitlines()), 2)
        self.assertEqual(self.run_control("disable").returncode, 0)
        self.assertIn("ENABLE=0\n", self.config.read_text())
        self.assertEqual(len(self.log.read_text().splitlines()), 4)

    def test_failed_start_rolls_back_config_and_services(self):
        result = self.run_control("enable", "enable --now kvm-boot-http.service")
        self.assertEqual(result.returncode, 1)
        self.assertIn("service action failed", result.stderr)
        self.assertIn("ENABLE=0\n", self.config.read_text())
        self.assertIn("disable --now kvm-netboot.service", self.log.read_text())

    def test_rejects_symlink_and_ambiguous_flag(self):
        original = self.root / "original.conf"
        self.config.rename(original)
        self.config.symlink_to(original)
        self.assertEqual(self.run_control("enable").returncode, 1)
        self.config.unlink()
        original.rename(self.config)
        self.config.write_text("ENABLE=0\nENABLE=1\n")
        self.config.chmod(0o600)
        self.assertEqual(self.run_control("enable").returncode, 1)
        self.assertFalse(self.log.exists())


if __name__ == "__main__":
    unittest.main()
