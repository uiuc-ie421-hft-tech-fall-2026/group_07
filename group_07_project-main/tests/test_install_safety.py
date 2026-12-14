"""The historical installer must not run by accident, stop a working KVM for a
failed build, or delete a real directory on uninstall."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class InstallSafetyTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.log = self.root / "commands.log"
        (self.bin / "sudo").write_text('#!/bin/sh\nprintf "sudo %s\\n" "$*" >> "$TEST_LOG"\n')
        (self.bin / "make").write_text('#!/bin/sh\nprintf "make %s\\n" "$*" >> "$TEST_LOG"\nexit 17\n')
        for name in ("sudo", "make"):
            (self.bin / name).chmod(0o755)
        self.env = dict(os.environ, PATH=str(self.bin) + os.pathsep + os.environ["PATH"],
                        TEST_LOG=str(self.log))
        self.env.pop("KVM_LEGACY_INSTALL", None)
        self.app = self.root / "app"
        self.app.mkdir()
        shutil.copy(ROOT / "install.sh", self.app / "install.sh")

    def logged(self):
        return self.log.read_text() if self.log.exists() else ""

    def test_install_refuses_without_explicit_legacy_opt_in(self):
        result = subprocess.run(["bash", "install.sh"], cwd=self.app, env=self.env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("main branch", result.stderr)
        self.assertEqual(self.logged(), "")

    def test_failed_build_does_not_stop_services(self):
        env = dict(self.env, KVM_LEGACY_INSTALL="1")
        result = subprocess.run(["bash", "install.sh"], cwd=self.app, env=env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        log = self.logged()
        self.assertIn("make BUILD_DIR=build-new", log)
        self.assertNotIn("systemctl stop", log)
        self.assertNotIn("ln -sfn", log)
        self.assertFalse((self.app / "build-new").exists())

    def test_uninstall_leaves_a_real_install_directory(self):
        path = self.root / "pikvm"
        path.mkdir()
        (path / "upload.iso").write_bytes(b"keep")
        env = dict(self.env, PIKVM_LINK=str(path))
        result = subprocess.run(["bash", str(ROOT / "uninstall.sh")], env=env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0)
        self.assertEqual((path / "upload.iso").read_bytes(), b"keep")
        self.assertIn("not a symlink", result.stderr)
        self.assertNotIn(str(path), self.logged())

    def test_uninstall_removes_only_the_link(self):
        target = self.root / "checkout"
        target.mkdir()
        (target / "keep").write_text("x")
        link = self.root / "pikvm"
        link.symlink_to(target)
        env = dict(self.env, PIKVM_LINK=str(link))
        result = subprocess.run(["bash", str(ROOT / "uninstall.sh")], env=env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0)
        self.assertIn(f"sudo rm -f -- {link}", self.logged())
        self.assertTrue((target / "keep").exists())


if __name__ == "__main__":
    unittest.main()
