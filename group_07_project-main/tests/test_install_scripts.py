"""install.sh and uninstall.sh against a fake sudo and make.

A failed build leaves the running install alone, and uninstall only unlinks the
install path. Every sudo command is recorded instead of run, except rm inside the
test directory, so nothing outside a temporary directory is touched, even when
the tests run as root.
"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UNIT_FILES = sorted(p.name for pattern in ("*.service", "*.timer") for p in (ROOT / "system").glob(pattern))

# Answers the installer's checks the way an existing install with an admin account would;
# FAIL_WEBSOCKETS_IMPORT=1 makes the Python import check fail. rm runs only when every
# path it names is inside TEST_ROOT.
FAKE_SUDO = r"""#!/bin/bash
echo "$*" >> "$SUDO_LOG"
case "$1" in
    tee) cat > /dev/null ;;
    # Every file the installer probes exists in this model, and none is a symlink.
    test) [[ "$2" == -L ]] && exit 1; exit 0 ;;
    grep) [[ "$*" == *':admin$'* ]] && exit 0; exit 1 ;;
    /usr/bin/python3)
        [[ -z "${FAIL_WEBSOCKETS_IMPORT:-}" ]] && exit 0
        exit 1 ;;
    rm)
        [[ -n "${TEST_ROOT:-}" ]] || exit 0
        shift
        for arg in "$@"; do
            [[ "$arg" == -* ]] && continue
            [[ "$arg" == "$TEST_ROOT"/* && "$arg" != *..* ]] || exit 0
        done
        exec rm "$@" ;;
    ln)
        # Only the install link, and only when a test names a stand-in for /opt/pikvm.
        [[ -n "${PIKVM_STAND_IN:-}" && "$2" == -sfn && "$4" == /opt/pikvm ]] &&
            exec ln -sfn "$3" "$PIKVM_STAND_IN" ;;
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
        shutil.copytree(ROOT / "system", self.project / "system")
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

    def install(self, root=None, **env):
        return subprocess.run(["bash", str((root or self.project) / "install.sh")], env={**self.env, **env},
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

    def test_installs_every_unit_in_system(self):
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        installed = set()
        for command in self.sudo_commands():
            args = command.split()
            if args[:1] == ["install"] and args[-1] == "/etc/systemd/system/":
                installed.update(Path(a).name for a in args[1:-1] if not a.startswith("-") and a != "644")
        self.assertIn("kvm-rescue-clock.timer", UNIT_FILES)
        self.assertEqual(sorted(installed), UNIT_FILES)

    def test_the_storage_and_routine_timers_are_on_and_the_rescue_timers_stay_off(self):
        # Storage reads local disk health, the routine check only reads the BMCs
        # (docs/ROUTINE-CHECKS.md), and the importers wait for a person.
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        commands = self.sudo_commands()
        for timer in ("kvm-storage.timer", "kvm-routine.timer"):
            with self.subTest(timer=timer):
                self.assertIn(timer, UNIT_FILES)
                self.assertLess(commands.index("systemctl daemon-reload"),
                                commands.index(f"systemctl enable --now {timer}"))
        self.assertFalse([c for c in commands if c.startswith("systemctl enable") and "kvm-rescue" in c])

    def test_run_folders_are_declared_for_every_boot_before_services_start(self):
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        commands = self.sudo_commands()
        install = next(i for i, c in enumerate(commands)
                       if c.split()[:1] == ["install"] and c.split()[-1] == "/etc/tmpfiles.d/")
        self.assertIn("system/tmpfiles.d/kvm.conf", commands[install].split())
        create = commands.index("systemd-tmpfiles --create /etc/tmpfiles.d/kvm.conf")
        self.assertLess(install, create)
        self.assertLess(create, commands.index("systemctl restart kvm-web"))

    def test_installs_the_video_tools_the_stream_scripts_run(self):
        # stream_loop.sh runs ffmpeg; init_csi.sh and stream_loop.sh run v4l2-ctl (v4l-utils).
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        installs = [c.split() for c in self.sudo_commands() if c.startswith("apt-get install")]
        self.assertEqual(len(installs), 1, installs)
        for package in ("ffmpeg", "v4l-utils"):
            self.assertIn(package, installs[0])

    def test_the_video_bridge_websockets_import_is_checked_with_the_unit_python(self):
        # kvm-bmc-video.service runs /usr/bin/python3, and main.py imports websockets.asyncio.server.
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        commands = self.sudo_commands()
        check = "/usr/bin/python3 -c from websockets.asyncio.server import serve"
        self.assertIn(check, commands)
        install = next(i for i, c in enumerate(commands) if c.startswith("apt-get install"))
        self.assertLess(install, commands.index(check))

    def test_a_missing_video_bridge_websockets_import_stops_before_the_build(self):
        result = self.install(FAIL_WEBSOCKETS_IMPORT="1")
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("/usr/bin/python3 cannot import websockets.asyncio.server", result.stderr)
        self.assertIn("websockets 13 or newer", result.stderr)
        self.assertFalse(self.make_log.exists())
        self.assertEqual([c for c in self.sudo_commands() if c.startswith("systemctl")], [])

    def test_the_video_bridge_is_always_enabled_without_grepping_the_targets_ini(self):
        # Whether any configured target is eligible is the bridge's runtime decision; it idles with none.
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        commands = self.sudo_commands()
        self.assertIn("systemctl enable kvm-bmc-video", commands)
        self.assertIn("systemctl restart kvm-bmc-video", commands)
        self.assertNotIn("systemctl disable --now kvm-bmc-video", commands)
        self.assertFalse([c for c in commands if c.startswith("grep") and "bmc-targets.ini" in c])

    def test_the_video_config_group_and_permissions_are_normalized_before_service_start(self):
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        commands = self.sudo_commands()
        self.assertIn("groupadd --system kvmconf", commands)
        self.assertIn("chown root:kvmconf /etc/kvm /etc/kvm/secrets", commands)
        self.assertIn("chmod 0710 /etc/kvm", commands)
        self.assertIn("chmod 2750 /etc/kvm/secrets", commands)
        self.assertIn("chown root:kvmconf /etc/kvm/bmc-targets.ini", commands)
        self.assertIn("chmod 0640 /etc/kvm/bmc-targets.ini", commands)
        self.assertIn("find /etc/kvm/secrets -type f -exec chmod 0640 {} +", commands)
        self.assertLess(commands.index("groupadd --system kvmconf"),
                        commands.index("systemctl daemon-reload"))
        self.assertLess(commands.index("groupadd --system kvmconf"),
                        commands.index("systemctl restart kvm-bmc-video"))
        # The normalization is a migration, not a one-time install step: a repeat is safe.
        repeat = self.install()
        self.assertEqual(repeat.returncode, 0, repeat.stdout + repeat.stderr)

    def test_gpio_override_is_never_seeded_but_an_existing_one_is_kept_private(self):
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        commands = self.sudo_commands()
        self.assertIn("chown root:root /etc/kvm/gpio_pinout.conf", commands)
        self.assertIn("chmod 0600 /etc/kvm/gpio_pinout.conf", commands)
        self.assertLess(commands.index("chmod 0600 /etc/kvm/gpio_pinout.conf"),
                        commands.index("systemctl restart kvm-web"))
        writers = [c for c in commands
                   if c.split()[:1] in (["install"], ["cp"], ["tee"])
                   and c.split()[-1] == "/etc/kvm/gpio_pinout.conf"]
        self.assertEqual(writers, [], "the installer must not write deployment-specific GPIO wiring")

    def test_tgt_is_installed_but_kept_stopped_until_iscsi_is_enabled(self):
        # tgt starts listening on every address when installed; ISCSI_ENABLE=0 is the shipped default.
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        commands = self.sudo_commands()
        installs = [c.split() for c in commands if c.startswith("apt-get install")]
        self.assertIn("tgt", installs[0])
        self.assertIn("systemctl disable --now kvm-iscsi tgt", commands)
        self.assertNotIn("systemctl start tgt", commands)
        self.assertIn("install -d -m 0700 /var/lib/kvm/iscsi", commands)

    def test_a_rerun_through_the_install_link_keeps_it_pointing_at_the_project(self):
        link = self.tmp / "opt-pikvm"  # Stands in for /opt/pikvm.
        link.symlink_to(self.project, target_is_directory=True)
        result = self.install(root=link, PIKVM_STAND_IN=str(link))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(os.readlink(link), os.path.realpath(self.project))


class UninstallScriptTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        fakes = self.tmp / "bin"
        fakes.mkdir()
        (fakes / "sudo").write_text(FAKE_SUDO)
        (fakes / "sudo").chmod(0o755)
        self.sudo_log = self.tmp / "sudo.log"
        # Stands in for /opt/pikvm.
        self.link = self.tmp / "opt" / "pikvm"
        self.link.parent.mkdir()
        self.env = dict(os.environ, PATH=f"{fakes}{os.pathsep}{os.environ['PATH']}",
                        SUDO_LOG=str(self.sudo_log), TEST_ROOT=str(self.tmp), PIKVM_LINK=str(self.link))

    def uninstall(self):
        return subprocess.run(["bash", str(ROOT / "uninstall.sh")], env=self.env,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)

    def recursive_removals(self):
        commands = self.sudo_log.read_text().splitlines() if self.sudo_log.exists() else []
        return [c for c in commands if c.split()[:1] == ["rm"] and
                any(re.fullmatch(r"-[a-zA-Z]*[rR][a-zA-Z]*|--recursive", arg) for arg in c.split()[1:])]

    def test_ordinary_directory_at_the_install_path_is_left_in_place(self):
        (self.link / "uploads").mkdir(parents=True)
        (self.link / "uploads" / "keep.iso").write_text("only copy")
        result = self.uninstall()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.recursive_removals(), [])
        self.assertEqual((self.link / "uploads" / "keep.iso").read_text(), "only copy")
        self.assertIn("not a symlink", result.stderr)

    def test_install_symlink_is_unlinked_and_its_target_kept(self):
        checkout = self.tmp / "checkout"
        (checkout / "uploads").mkdir(parents=True)
        (checkout / "uploads" / "keep.iso").write_text("only copy")
        self.link.symlink_to(checkout, target_is_directory=True)
        result = self.uninstall()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(os.path.lexists(self.link))
        self.assertEqual((checkout / "uploads" / "keep.iso").read_text(), "only copy")

    def test_bmc_and_rescue_units_stop_before_the_link_goes_and_are_removed(self):
        # kvm-bmc's ExecStopPost hands the fans back by running a script through the link.
        checkout = self.tmp / "checkout"
        checkout.mkdir()
        self.link.symlink_to(checkout, target_is_directory=True)
        result = self.uninstall()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        commands = self.sudo_log.read_text().splitlines()
        unlink = commands.index(f"rm -f -- {self.link}")
        units = ["kvm-bmc.service"] + [f"kvm-rescue-{name}.{kind}" for name in ("inventory", "edac", "clock")
                                       for kind in ("timer", "service")]
        for unit in units:
            with self.subTest(unit=unit):
                stops = [i for i, c in enumerate(commands)
                         if c in (f"systemctl disable --now {unit}", f"systemctl disable --now {unit.removesuffix('.service')}")]
                self.assertTrue(stops, f"{unit} is never stopped")
                self.assertLess(stops[0], unlink)
                self.assertTrue(any(c.split()[:2] == ["rm", "-f"] and f"/etc/systemd/system/{unit}" in c.split()
                                    for c in commands), f"{unit} is not removed")
        for name in ("inventory", "edac", "clock"):
            self.assertLess(commands.index(f"systemctl disable --now kvm-rescue-{name}.timer"),
                            commands.index(f"systemctl disable --now kvm-rescue-{name}.service"))

    def test_every_unit_in_system_is_stopped_and_removed(self):
        result = self.uninstall()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        commands = self.sudo_log.read_text().splitlines()
        for unit in UNIT_FILES:
            with self.subTest(unit=unit):
                self.assertIn(f"systemctl disable --now {unit}", commands)
                self.assertIn(f"rm -f /etc/systemd/system/{unit}", commands)
        self.assertIn("rm -f /etc/tmpfiles.d/kvm.conf", commands)


class UsbGadgetScriptTest(unittest.TestCase):
    """scripts/usb_gadget.sh against a plain folder standing in for configfs."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.gadgets = self.tmp / "usb_gadget"
        self.udc = self.tmp / "udc"
        # Where systemd starts the script; nothing may be written here.
        self.cwd = self.tmp / "cwd"
        self.cwd.mkdir()
        self.env = dict(os.environ, USB_GADGET_ROOT=str(self.gadgets), UDC_DIR=str(self.udc), MODPROBE="true")

    def run_gadget(self, **env):
        return subprocess.run(["bash", str(ROOT / "scripts" / "usb_gadget.sh")], env={**self.env, **env},
                              cwd=self.cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)

    def test_missing_configfs_fails_and_creates_nothing(self):
        result = self.run_gadget()
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("configured successfully", result.stdout)
        self.assertEqual(list(self.cwd.iterdir()), [])
        self.assertFalse(self.gadgets.exists())

    def test_failed_modprobe_fails(self):
        self.gadgets.mkdir()
        self.udc.mkdir()
        (self.udc / "fe980000.usb").touch()
        result = self.run_gadget(MODPROBE="false")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(list(self.gadgets.iterdir()), [])

    def test_binds_only_the_first_controller(self):
        self.gadgets.mkdir()
        self.udc.mkdir()
        for name in ("fe980000.usb", "ff000000.usb"):
            (self.udc / name).touch()
        result = self.run_gadget()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.gadgets / "pikvm" / "UDC").read_text(), "fe980000.usb\n")
        self.assertEqual(list(self.cwd.iterdir()), [])

    def test_no_controller_fails(self):
        self.gadgets.mkdir()
        self.udc.mkdir()
        result = self.run_gadget()
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("configured successfully", result.stdout)

    def test_busy_controller_fails(self):
        self.gadgets.mkdir()
        self.udc.mkdir()
        (self.udc / "fe980000.usb").touch()
        # A write to UDC that the kernel refuses (EBUSY) stands as a UDC that cannot be written.
        (self.gadgets / "pikvm" / "UDC").mkdir(parents=True)
        result = self.run_gadget()
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("configured successfully", result.stdout)

    def make_configfs(self):
        self.gadgets.mkdir()
        self.udc.mkdir()
        (self.udc / "fe980000.usb").touch()

    def configfs_fixture_env(self):
        """PATH with an rmdir shim that models configfs object lifetime.

        Plain directories are not configfs: in configfs, removing a function or
        object also removes its kernel-owned attribute files and default child
        objects, while explicitly created child objects must first be removed.
        The shim models that narrow behavior so reinitialization tests exercise
        the script's real teardown ordering instead of a plain-filesystem false
        failure.
        """
        bindir = self.tmp / "configfs-bin"
        if not (bindir / "rmdir").exists():
            bindir.mkdir(exist_ok=True)
            shim = bindir / "rmdir"
            shim.write_text("""#!/bin/bash
set -euo pipefail
path="${!#}"
# Model a kernel refusal independently of the test runner's UID (including root).
if [[ -n "${CONFIGFS_FIXTURE_FAIL_RMDIR:-}" && "$path" == "$CONFIGFS_FIXTURE_FAIL_RMDIR" ]]; then
    echo "configfs fixture: injected rmdir failure for $path" >&2
    exit 1
fi
if [[ "$path" == functions/mass_storage.usb0 ]]; then
    if compgen -G "$path/lun.[1-9]*" >/dev/null; then
        echo "configfs fixture: additional LUNs must be removed first" >&2
        exit 1
    fi
    rm -rf -- "$path"
    exit 0
fi
if [[ "$path" == functions/* ]]; then
    rm -rf -- "$path"
    exit 0
fi
if [[ "$path" == configs/* || "$path" == strings/* || "$path" == pikvm ]]; then
    # Plain directories leave empty default-group parents behind; configfs owns
    # those lifecycle objects and removes them with the parent.
    /usr/bin/rmdir "$path/strings" 2>/dev/null || true
    if [[ "$path" == pikvm ]]; then
        /usr/bin/rmdir "$path/functions" "$path/configs" 2>/dev/null || true
    fi
    if find "$path" -mindepth 1 \( -type d -o -type l \) -print -quit | grep -q .; then
        echo "configfs fixture: child objects remain in $path" >&2
        exit 1
    fi
    rm -rf -- "$path"
    exit 0
fi
exec /usr/bin/rmdir "$@"
""")
            shim.chmod(0o755)
        return {"PATH": str(bindir) + os.pathsep + os.environ.get("PATH", "")}

    def test_default_storage_profile_remains_single_lun(self):
        self.make_configfs()
        result = self.run_gadget()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        function = self.gadgets / "pikvm" / "functions/mass_storage.usb0"
        self.assertTrue((function / "lun.0").is_dir())
        self.assertFalse((function / "lun.1").exists())
        self.assertEqual((function / "lun.0/ro").read_text(), "0\n")

    def test_dual_storage_profile_creates_independent_read_only_luns(self):
        self.make_configfs()
        result = self.run_gadget(USB_GADGET_STORAGE_PROFILE="dual")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        function = self.gadgets / "pikvm" / "functions/mass_storage.usb0"
        for index in (0, 1):
            lun = function / f"lun.{index}"
            self.assertEqual((lun / "ro").read_text(), "1\n")
            self.assertEqual((lun / "removable").read_text(), "1\n")
            self.assertEqual((lun / "cdrom").read_text(), "0\n")
            self.assertEqual((lun / "file").read_text(), "\n")

    def test_dual_to_dual_reinitialization_does_not_reuse_stale_luns(self):
        self.make_configfs()
        env = self.configfs_fixture_env()
        first = self.run_gadget(USB_GADGET_STORAGE_PROFILE="dual", **env)
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        function = self.gadgets / "pikvm" / "functions/mass_storage.usb0"
        (function / "lun.0/file").write_text("/stale-a.iso")
        (function / "lun.1/file").write_text("/stale-b.iso")
        (function / "lun.1/ro").write_text("0")
        second = self.run_gadget(USB_GADGET_STORAGE_PROFILE="dual", **env)
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertEqual((function / "lun.0/file").read_text(), "\n")
        self.assertEqual((function / "lun.1/file").read_text(), "\n")
        self.assertEqual((function / "lun.1/ro").read_text(), "1\n")

    def test_dual_to_single_reinitialization_removes_the_second_lun(self):
        self.make_configfs()
        env = self.configfs_fixture_env()
        first = self.run_gadget(USB_GADGET_STORAGE_PROFILE="dual", **env)
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        function = self.gadgets / "pikvm" / "functions/mass_storage.usb0"
        self.assertTrue((function / "lun.1").is_dir())
        second = self.run_gadget(USB_GADGET_STORAGE_PROFILE="single", **env)
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertFalse((function / "lun.1").exists())
        self.assertEqual((function / "lun.0/ro").read_text(), "0\n")

    def test_reinitialization_tolerates_an_already_unbound_gadget(self):
        self.make_configfs()
        env = self.configfs_fixture_env()
        first = self.run_gadget(**env)
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        udc = self.gadgets / "pikvm" / "UDC"
        udc.write_text("")
        udc.chmod(0o444)
        second = self.run_gadget(**env)
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertEqual(udc.read_text(), "fe980000.usb\n")

    def test_failed_teardown_stops_before_reusing_stale_functions(self):
        self.make_configfs()
        env = self.configfs_fixture_env()
        first = self.run_gadget(USB_GADGET_STORAGE_PROFILE="dual", **env)
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        function = self.gadgets / "pikvm" / "functions/mass_storage.usb0"
        # chmod a-w does not prevent removal by root. Inject a configfs-like
        # refusal of the additional LUN removal instead, for every runner UID.
        second = self.run_gadget(USB_GADGET_STORAGE_PROFILE="dual", **env,
                                 CONFIGFS_FIXTURE_FAIL_RMDIR="functions/mass_storage.usb0/lun.1")
        self.assertNotEqual(second.returncode, 0)
        self.assertIn("configfs fixture: injected rmdir failure for functions/mass_storage.usb0/lun.1",
                      second.stderr)
        self.assertNotIn("configured successfully", second.stdout)
        self.assertTrue((function / "lun.1").is_dir())
        self.assertEqual((function / "lun.1/ro").read_text(), "1\n")

    def test_reinitialization_removes_an_unmanaged_active_function(self):
        self.make_configfs()
        env = self.configfs_fixture_env()
        first = self.run_gadget(**env)
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        gadget = self.gadgets / "pikvm"
        acm = gadget / "functions/acm.usb0"
        acm.mkdir()
        (gadget / "configs/c.1/acm.usb0").symlink_to(acm)
        second = self.run_gadget(**env)
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertFalse((gadget / "configs/c.1/acm.usb0").exists())
        self.assertFalse((gadget / "functions/acm.usb0").exists())
        self.assertTrue((gadget / "configs/c.1/hid.usb0").is_symlink())

    def test_unknown_storage_profile_fails_before_creating_the_gadget(self):
        self.make_configfs()
        result = self.run_gadget(USB_GADGET_STORAGE_PROFILE="unknown")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("single or dual", result.stderr)
        self.assertFalse((self.gadgets / "pikvm").exists())


# Compilers that log their arguments and write an empty output file and dependency file.
FAKE_COMPILER = r"""#!/bin/bash
echo "$(basename "$0") $*" >> "$COMPILER_LOG"
if [[ "$1" == -dumpmachine ]]; then echo "$FAKE_TARGET"; exit 0; fi
dep=
while [[ $# -gt 0 ]]; do
    if [[ "$1" == -o ]]; then : > "$2"; fi
    if [[ "$1" == -MF ]]; then dep=$2; shift; fi
    shift
done
if [[ -n "$dep" ]]; then
    cat > "$dep" <<'EOF'
fixture.o: client/clientside_usb.cpp client/vendor/cJSON.c client/vendor/cJSON.h client/vendor/mongoose.c client/vendor/mongoose.h
EOF
fi
"""


class BuildUsbClientsTest(unittest.TestCase):
    """scripts/build_usb_clients.sh with fake compilers, writing to a temporary folder."""

    def run_build(self, target, cross=True):
        temp = Path(tempfile.mkdtemp(prefix="usb-client-build-"))
        self.addCleanup(shutil.rmtree, temp)
        bin_dir = temp / "bin"
        bin_dir.mkdir()
        names = ["gcc", "g++"] + (["x86_64-w64-mingw32-gcc", "x86_64-w64-mingw32-g++"] if cross else [])
        for name in names:
            (bin_dir / name).write_text(FAKE_COMPILER)
            (bin_dir / name).chmod(0o755)
        out = temp / "out"
        out.mkdir()
        log = temp / "compilers.log"
        env = dict(os.environ, PATH=f"{bin_dir}:/usr/bin:/bin", COMPILER_LOG=str(log),
                   FAKE_TARGET=target, USB_CLIENT_OUT_DIR=str(out))
        if not cross:
            env.update(WIN_CC="missing-mingw-gcc", WIN_CXX="missing-mingw-g++")
        result = subprocess.run(["bash", str(ROOT / "scripts" / "build_usb_clients.sh")], env=env,
                                capture_output=True, text=True, timeout=60)
        calls = log.read_text().splitlines() if log.exists() else []
        return result, calls, sorted(p.name for p in out.iterdir())

    def test_linux_client_is_static_and_built_for_x86_64(self):
        result, calls, outputs = self.run_build("x86_64-linux-gnu")
        self.assertEqual(result.returncode, 0, result.stderr)
        link = [call for call in calls if call.startswith("g++ ") and "clientside_usb.cpp" in call]
        self.assertEqual(len(link), 1)
        self.assertIn(" -static ", link[0] + " ")
        self.assertEqual(outputs, ["usb_client", "usb_client.exe", "usb_client.manifest.json"])

    def test_clients_are_built_with_ipv6(self):
        # Mongoose and the client must agree; V6ONLY lets the IPv4 and IPv6
        # NBD listeners share their port.
        result, calls, _ = self.run_build("x86_64-linux-gnu")
        self.assertEqual(result.returncode, 0, result.stderr)
        builds = [call for call in calls if "mongoose.c" in call or "clientside_usb.cpp" in call]
        self.assertEqual(len(builds), 4)
        for call in builds:
            self.assertIn(" -DMG_ENABLE_IPV6=1 -DMG_IPV6_V6ONLY=1 ", call + " ")

    def test_clients_can_receive_the_largest_nbd_write(self):
        result, calls, _ = self.run_build("x86_64-linux-gnu")
        self.assertEqual(result.returncode, 0, result.stderr)
        compiles = [call for call in calls if "mongoose.c" in call or "clientside_usb.cpp" in call]
        self.assertEqual(len(compiles), 4, calls)
        for call in compiles:
            self.assertIn("-DMG_MAX_RECV_SIZE=34603008", call)

    def test_build_on_another_architecture_stops_before_compiling(self):
        result, calls, outputs = self.run_build("aarch64-linux-gnu")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("x86_64 Linux machine", result.stderr)
        self.assertEqual(calls, ["gcc -dumpmachine"])
        self.assertEqual(outputs, [])

    def test_missing_cross_compiler_is_named_before_compiling(self):
        result, calls, outputs = self.run_build("x86_64-linux-gnu", cross=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("missing-mingw-gcc not found", result.stderr)
        self.assertEqual(calls, ["gcc -dumpmachine"])
        self.assertEqual(outputs, [])


if __name__ == "__main__":
    unittest.main()
