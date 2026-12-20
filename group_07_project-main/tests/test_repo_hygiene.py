"""Transfer receipts and Python caches stay out of commits.

Runs where the repository root is present (CI, the pre-commit snapshot); a
release copy of group_07_project-main has no root .gitignore and skips.
"""
import os
import io
import shutil
import subprocess
import tarfile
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

    def test_release_archive_and_linux_inputs_ignore_checkout_line_endings(self):
        text_paths = (
            "group_07_project-main/system/kvm-hub.service",
            "group_07_project-main/system/kvm-routine.timer",
            "group_07_project-main/system/capture-node/kvm-capture-node.service",
            "group_07_project-main/config/Caddyfile",
            "group_07_project-main/config/netboot.conf",
            "group_07_project-main/web/usb_client.manifest.json",
        )
        binary_paths = ("group_07_project-main/web/usb_client",
                        "group_07_project-main/web/usb_client.exe")

        with tempfile.TemporaryDirectory() as scratch:
            env = git_env(scratch)
            origin = Path(scratch, "origin")
            subprocess.run(["git", "init", "-q", "--template=", str(origin)],
                           check=True, env=env)
            samples = {name: (ROOT / name).read_bytes().replace(b"\r\n", b"\n")
                       for name in text_paths}
            samples.update({name: (ROOT / name).read_bytes() for name in binary_paths})
            samples["probe.txt"] = b"line one\nline two\n"
            samples[".gitattributes"] = (ROOT / ".gitattributes").read_bytes()
            for name, content in samples.items():
                path = origin / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            subprocess.run(["git", "-C", str(origin), "-c", "core.autocrlf=false",
                            "add", "--all"], check=True, env=env)
            subprocess.run(["git", "-C", str(origin), "-c", "user.name=Test",
                            "-c", "user.email=test@example.invalid", "commit", "-qm", "fixture"],
                           check=True, env=env)

            archives = []
            for setting in ("false", "true"):
                clone = Path(scratch, setting)
                subprocess.run(["git", "clone", "-q", "--no-checkout", str(origin), str(clone)],
                               check=True, env=env)
                subprocess.run(["git", "-C", str(clone), "config", "core.autocrlf", setting],
                               check=True, env=env)
                subprocess.run(["git", "-C", str(clone), "checkout", "-q", "HEAD"],
                               check=True, env=env)
                for name in text_paths:
                    self.assertEqual((clone / name).read_bytes(), samples[name], name)
                for name in binary_paths:
                    self.assertEqual((clone / name).read_bytes(), samples[name], name)
                self.assertEqual((clone / "probe.txt").read_bytes(),
                                 samples["probe.txt"] if setting == "false"
                                 else samples["probe.txt"].replace(b"\n", b"\r\n"))
                archive = subprocess.run(["git", "-C", str(clone), "archive", "--format=tar",
                                          "HEAD", "group_07_project-main"],
                                         check=True, capture_output=True, env=env).stdout
                with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
                    for name in text_paths + binary_paths:
                        self.assertEqual(tar.extractfile(name).read(), samples[name], name)
                archives.append(archive)
            self.assertEqual(archives[0], archives[1])


if __name__ == "__main__":
    unittest.main()
