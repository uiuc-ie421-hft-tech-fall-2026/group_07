"""Transfer receipts and Python caches stay out of commits.

Runs where the repository root is present (CI, the pre-commit snapshot); a
release copy of group_07_project-main has no root .gitignore and skips.
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from required import needs

ROOT = Path(__file__).resolve().parents[2]
IGNORE_FILES = (".gitignore", "group_07_project-main/.gitignore")
IGNORED = [
    "chassis-review-transfer/transfer.json",
    "__pycache__/conftest.cpython-311.pyc",
    "plans/__pycache__/notes.cpython-311.pyc",
    "hardware/x10dru-3u-dual815/__pycache__/generate.cpython-311.pyc",
    "group_07_project-main/services/kvm-hub/__pycache__/hub.cpython-311.pyc",
]
KEPT = [
    # The hardware branch tracks cut files named like this one. A pattern such
    # as *transfer* would hide new ones where core.ignorecase is true (macOS,
    # Windows), so the check runs with it both ways.
    "hardware/x10dru-3u-dual815/cut/S07_motherboard_tray_TRANSFER_DRILL.dxf",
    "group_07_project-main/services/kvm-hub/hub.py",
    "plans/README.md",
]


def git_env(home):
    # Hooks export GIT_DIR, GIT_INDEX_FILE and friends; never let them point
    # these commands at the developer's own repository. A scratch HOME and
    # GIT_CONFIG_NOSYSTEM keep the user's and the system's settings, and any
    # excludes file they name, out of the result.
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(HOME=home, XDG_CONFIG_HOME=home, GIT_CONFIG_NOSYSTEM="1")
    return env


@needs((ROOT / ".gitattributes").is_file(), "needs the repository root")
class RepositoryLineEndingTest(unittest.TestCase):
    def test_extensionless_rescue_bench_helpers_are_linux_text(self):
        entries = set()
        for line in (ROOT / ".gitattributes").read_text().splitlines():
            fields = line.split()
            if len(fields) >= 3:
                entries.add((fields[0], " ".join(fields[1:])))
        for path in ("group_07_project-main/images/alpine-rescue/runtime/rescue-bench",
                     "group_07_project-main/images/alpine-rescue/runtime/rescue-bench-report"):
            with self.subTest(path=path):
                self.assertIn((path, "text eol=lf"), entries)


@needs(shutil.which("git") and (ROOT / ".gitignore").is_file(), "needs git and the repository root")
class RepositoryIgnoreTest(unittest.TestCase):
    def ignored(self, ignorecase):
        with tempfile.TemporaryDirectory() as scratch:
            env = git_env(scratch)
            repo = Path(scratch, "repo")
            # No template, so no info/exclude besides the files copied below.
            subprocess.run(["git", "init", "-q", "--template=", str(repo)], check=True, env=env)
            for name in IGNORE_FILES:
                target = repo / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(ROOT / name, target)
            result = subprocess.run(
                ["git", "-C", str(repo), "-c", f"core.ignorecase={ignorecase}",
                 "check-ignore", "--no-index", "--stdin"],
                input="\n".join(IGNORED + KEPT) + "\n", capture_output=True, text=True, env=env)
            self.assertIn(result.returncode, (0, 1), result.stderr)
            return set(result.stdout.splitlines())

    def test_receipts_and_caches_are_ignored_and_cad_files_are_not(self):
        for ignorecase in ("false", "true"):
            with self.subTest(ignorecase=ignorecase):
                self.assertEqual(self.ignored(ignorecase), set(IGNORED))


if __name__ == "__main__":
    unittest.main()
