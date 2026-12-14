"""Makefile: an object is rebuilt when a header it includes changes, and its .d file stays in BUILD_DIR;
the test targets find their own files and tools."""
import os
import re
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


class TestTargetTest(unittest.TestCase):
    def make(self, *args, env=None):
        # Run as if from a shell, not from the make test that runs this file: its MAKEFLAGS
        # would hand down that run's NODE and BUILD_DIR.
        clean = {key: value for key, value in os.environ.items()
                 if key not in ("MAKEFLAGS", "MFLAGS", "MAKELEVEL", "NODE", "KVM_TEST_BINARY")}
        return subprocess.run([shutil.which("make"), "--no-print-directory", *args], cwd=ROOT, capture_output=True,
                              text=True, timeout=60, env={**clean, **(env or {})})

    def test_every_test_target_is_phony(self):
        text = (ROOT / "Makefile").read_text()
        targets = set(re.findall(r"^(test(?:-[\w-]+)?):", text, re.M))
        phony = {name for line in re.findall(r"^\.PHONY:(.*)$", text, re.M) for name in line.split()}
        self.assertEqual(targets - phony, set())

    def test_frontend_runs_every_test_file(self):
        run = self.make("-n", "test-frontend", "NODE=/opt/node")
        self.assertEqual(run.returncode, 0, run.stderr)
        files = sorted(str(path.relative_to(ROOT)) for path in
                       [*ROOT.glob("tests/*.test.cjs"), *ROOT.glob("tests/frontend/*.test.cjs")])
        self.assertTrue(files)
        command = run.stdout.split()
        self.assertEqual(command[:2], ['"/opt/node"', "--test"])
        self.assertEqual(sorted(command[2:]), files)

    def test_node_defaults_to_the_windows_node_under_wsl(self):
        with tempfile.TemporaryDirectory() as bin_dir:
            node = Path(bin_dir, "node.exe")
            node.write_text("#!/bin/sh\n")
            node.chmod(0o755)
            # Only node.exe on PATH; make's shell is /bin/sh, found without it.
            run = self.make("-n", "test-frontend", env={"PATH": bin_dir})
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertTrue(run.stdout.startswith(f'"{node}" --test '), run.stdout)

    def test_without_node_the_suite_stops_before_running_anything(self):
        for goal in ("test", "test-frontend"):
            with self.subTest(goal=goal):
                run = self.make("-n", goal, "NODE=")
                self.assertNotEqual(run.returncode, 0)
                self.assertIn("Node.js 18+ is needed", run.stderr)
                self.assertEqual(run.stdout, "")
        self.assertEqual(self.make("-n", "test-bmc", "NODE=").returncode, 0)  # other targets do not need it

    def test_an_inherited_test_binary_does_not_replace_this_build(self):
        with tempfile.TemporaryDirectory() as build:
            run = self.make(f"BUILD_DIR={build}", "--eval", "show-binary: ; @echo $$KVM_TEST_BINARY",
                            "show-binary", env={"KVM_TEST_BINARY": "/stale/kvm-web-test"})
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(run.stdout.strip(), f"{build}/kvm-web-test")


if __name__ == "__main__":
    unittest.main()
