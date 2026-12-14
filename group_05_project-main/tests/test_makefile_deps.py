"""Makefile: an object is rebuilt when a header it includes changes, and its .d file stays in BUILD_DIR."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class HeaderDependencyTest(unittest.TestCase):
    def setUp(self):
        self.build = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.build, True)

    def make(self, *args):
        return subprocess.run(["make", "--no-print-directory", f"BUILD_DIR={self.build}", *args], cwd=ROOT,
                              capture_output=True, text=True, timeout=300)

    def test_changed_header_rebuilds_the_objects_that_include_it(self):
        target = f"{self.build}/src/hid_link.o"
        built = self.make(target)
        self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
        deps = self.build / "src" / "hid_link.d"
        self.assertTrue(deps.is_file(), "no dependency file beside the object")
        self.assertIn("src/hid_link.hpp", deps.read_text())
        # Up to date until a header it includes changes (-W: as if src/hid_link.hpp were just edited).
        self.assertEqual(self.make("-q", target).returncode, 0)
        rebuild = self.make("-n", "-W", "src/hid_link.hpp", target)
        self.assertEqual(rebuild.returncode, 0, rebuild.stdout + rebuild.stderr)
        self.assertIn("hid_link.cpp", rebuild.stdout)
        # Nothing is written outside BUILD_DIR.
        self.assertEqual(list(ROOT.glob("src/*.d")), [])


if __name__ == "__main__":
    unittest.main()
