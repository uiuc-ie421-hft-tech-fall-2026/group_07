"""The legacy checkout must not stop a working KVM for a failed build or remove a real directory."""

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
        self.env = dict(os.environ, PATH=str(self.bin) + os.pathsep + os.environ["PATH"], TEST_LOG=str(self.log))

    def test_failed_build_does_not_stop_services_or_rotate_credentials(self):
        app = self.root / "app"
        app.mkdir()
        shutil.copy(ROOT / "install.sh", app / "install.sh")
        result = subprocess.run(["bash", str(app / "install.sh")], env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 17)
        log = self.log.read_text()
        self.assertIn("make BUILD_DIR=build-new", log)
        self.assertNotIn("systemctl stop", log)
        self.assertNotIn("auth.conf", log)

    def test_uninstall_leaves_a_real_install_directory(self):
        path = self.root / "pikvm"
        path.mkdir()
        (path / "upload.iso").write_bytes(b"keep")
        env = dict(self.env, PIKVM_LINK=str(path))
        result = subprocess.run(["bash", str(ROOT / "uninstall.sh")], env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0)
        self.assertEqual((path / "upload.iso").read_bytes(), b"keep")
        self.assertNotIn(str(path), self.log.read_text())


if __name__ == "__main__":
    unittest.main()
