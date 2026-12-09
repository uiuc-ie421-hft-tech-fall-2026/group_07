"""install.sh against a fake sudo and make: the running install survives a failed build.

Every sudo command is recorded instead of run, so nothing outside a temporary
directory is touched, even when the tests run as root.
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Answers the installer's checks the way an existing install with an admin account would.
FAKE_SUDO = r"""#!/bin/bash
echo "$*" >> "$SUDO_LOG"
case "$1" in
    tee) cat > /dev/null ;;
    grep) [[ "$*" == *':admin$'* ]] && exit 0; exit 1 ;;
esac
exit 0
"""

FAKE_MAKE = r"""#!/bin/bash
echo "$*" >> "$MAKE_LOG"
if [[ "$*" == clean ]]; then rm -rf build; exit 0; fi
[[ -z "${FAIL_BUILD:-}" ]] || exit 2
dir=build
for arg in "$@"; do [[ "$arg" == BUILD_DIR=* ]] && dir=${arg#BUILD_DIR=}; done
mkdir -p "$dir" && printf "new binary" > "$dir/kvm-web" && chmod +x "$dir/kvm-web"
"""


class InstallScriptTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.project = self.tmp / "project"
        (self.project / "config").mkdir(parents=True)
        (self.project / "web").mkdir()
        shutil.copy(ROOT / "install.sh", self.project / "install.sh")
        shutil.copy(ROOT / "config" / "Caddyfile", self.project / "config" / "Caddyfile")
        # The KVM this checkout is already running.
        (self.project / "build").mkdir()
        (self.project / "build" / "kvm-web").write_text("running binary")
        fakes = self.tmp / "bin"
        fakes.mkdir()
        for name, text in (("sudo", FAKE_SUDO), ("make", FAKE_MAKE)):
            (fakes / name).write_text(text)
            (fakes / name).chmod(0o755)
        self.sudo_log = self.tmp / "sudo.log"
        self.make_log = self.tmp / "make.log"
        self.env = dict(os.environ, PATH=f"{fakes}{os.pathsep}{os.environ['PATH']}",
                        SUDO_LOG=str(self.sudo_log), MAKE_LOG=str(self.make_log), KVM_HOST="kvm.lab")

    def install(self, **env):
        return subprocess.run(["bash", str(self.project / "install.sh")], env={**self.env, **env},
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)

    def sudo_commands(self):
        return self.sudo_log.read_text().splitlines() if self.sudo_log.exists() else []

    def test_failed_build_stops_nothing_and_keeps_the_running_binary(self):
        result = self.install(FAIL_BUILD="1")
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual([c for c in self.sudo_commands() if c.startswith("systemctl")], [])
        self.assertEqual((self.project / "build" / "kvm-web").read_text(), "running binary")
        self.assertNotIn("clean", self.make_log.read_text().split())

    def test_successful_build_replaces_the_running_binary(self):
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.project / "build" / "kvm-web").read_text(), "new binary")
        self.assertFalse((self.project / "build-new").exists())
        self.assertFalse((self.project / "build-old").exists())
        self.assertIn("systemctl restart kvm-web", self.sudo_commands())


if __name__ == "__main__":
    unittest.main()
