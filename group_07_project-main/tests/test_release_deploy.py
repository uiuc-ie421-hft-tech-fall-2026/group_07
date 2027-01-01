"""scripts/activate_release.sh: releases, the /opt/pikvm switch, selective restarts, rollback."""
import hashlib
import os
import resource
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "activate_release.sh"

FAKE_SYSTEMCTL = """#!/bin/bash
echo "$*" >> "$SYSTEMCTL_LOG"
# The video bridge's password-file folder should exist before it is restarted.
[[ -d "$CONFIG_DIR/secrets" ]] || echo "$*" >> "$SYSTEMCTL_LOG.no-secrets"
release=$(readlink -f "$PIKVM_LINK")
if [[ "$1" == is-active ]]; then
    # DOWN="SERVICE RELEASE": that service is down at once after a restart into RELEASE.
    [[ "$DOWN" == "${@: -1} ${release##*/}" ]] && exit 3
    # CLEAN_EXIT="SERVICE RELEASE": restarted into RELEASE, it exits 0 at once.
    [[ "$CLEAN_EXIT" == "${@: -1} ${release##*/}" ]] && exit 3
    # DIES="SERVICE RELEASE": restarted into RELEASE, it runs for half a second, then dies.
    # Timed on /proc/uptime (centiseconds), not the wall clock, which may step back meanwhile.
    died="$SYSTEMCTL_LOG.dies-${@: -1}"
    read -r up _ < /proc/uptime
    [[ -f "$died" ]] && (( ${up/./} - $(cat "$died") > 50 )) && exit 3
    for s in $ACTIVE; do [[ "$s" == "${@: -1}" ]] && exit 0; done
    exit 3
fi
if [[ "$1" == show && "$2" == --all ]]; then
    [[ "$FAIL_LOOKUP" == 1 ]] && exit 1
    echo "Id=kvm-stream.service"
    echo "MainPID=${STREAM_PID:-0}"
    if [[ -n "$STREAM_PID" ]]; then
        echo ActiveState=active
        echo SubState=running
        echo ControlGroup=/system.slice/kvm-stream.service
    else
        echo ActiveState=inactive
        echo SubState=dead
        echo ControlGroup=
    fi
    exit 0
fi
if [[ "$1" == show && "$2" == -p ]]; then
    # Asked only of a service that is not active: stopped after a clean exit, or failed.
    if [[ "$CLEAN_EXIT" == "${@: -1} ${release##*/}" ]]; then
        case "$3" in ActiveState) echo inactive ;; Result) echo success ;; esac
    else
        case "$3" in ActiveState) echo failed ;; Result) echo exit-code ;; esac
    fi
    exit 0
fi
if [[ "$1" == restart ]]; then
    rm -f "$SYSTEMCTL_LOG.dies-$2"
    read -r up _ < /proc/uptime
    [[ "$DIES" == "$2 ${release##*/}" ]] && echo "${up/./}" > "$SYSTEMCTL_LOG.dies-$2"
    echo "$2 ${release##*/}" >> "$SYSTEMCTL_LOG.where"
    # FAIL_RESTART="SERVICE RELEASE": that service does not restart while the link points at RELEASE.
    [[ "$FAIL_RESTART" == "$2 ${release##*/}" ]] && exit 1
fi
exit 0
"""

# kvm-web's answer on loopback: none while the link points at a release NO_ANSWER names, or at the
# release DOWN names kvm-web in.
FAKE_CURL = """#!/bin/bash
release=$(readlink -f "$PIKVM_LINK")
release=${release##*/}
[[ "$DOWN" == "kvm-web $release" || " $NO_ANSWER " == *" $release "* ]] && exit 7
exit 0
"""

# cp, except that a copy to a .migrating- name comes out a byte short and still succeeds.
SHORT_CP = """#!/bin/bash
/bin/cp "$@" || exit
dest=${@: -1}
if [[ ${dest##*/} == .migrating-* ]]; then truncate -s -1 -- "$dest"; fi
"""


class ActivateReleaseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.log = self.tmp / "systemctl.log"
        fake = self.tmp / "systemctl"
        fake.write_text(FAKE_SYSTEMCTL)
        fake.chmod(0o755)
        fake_curl = self.tmp / "curl"
        fake_curl.write_text(FAKE_CURL)
        fake_curl.chmod(0o755)
        fake_tmpfiles = self.tmp / "systemd-tmpfiles"
        fake_tmpfiles.write_text('#!/bin/bash\necho "tmpfiles $*" >> "$SYSTEMCTL_LOG"\n')
        fake_tmpfiles.chmod(0o755)
        fake_make = self.tmp / "make"
        fake_make.write_text("#!/bin/bash\nmkdir -p build && cp src/kvm-web build/kvm-web\n")
        fake_make.chmod(0o755)
        self.permissions_log = self.tmp / "permissions.log"
        fake_groupadd = self.tmp / "groupadd"
        fake_groupadd.write_text('#!/bin/bash\necho "groupadd $*" >> "$PERMISSIONS_LOG"\n')
        fake_groupadd.chmod(0o755)
        fake_chown = self.tmp / "chown"
        fake_chown.write_text('#!/bin/bash\necho "chown $*" >> "$PERMISSIONS_LOG"\n')
        fake_chown.chmod(0o755)
        (self.tmp / "units").mkdir()
        self.env = dict(
            os.environ,
            RELEASES_DIR=str(self.tmp / "releases"),
            PIKVM_LINK=str(self.tmp / "pikvm"),
            STATE_DIR=str(self.tmp / "state"),
            CONFIG_DIR=str(self.tmp / "etc-kvm"),
            UNIT_DIR=str(self.tmp / "units"),
            TMPFILES_DIR=str(self.tmp / "tmpfiles.d"),
            SYSTEMD_TMPFILES=str(fake_tmpfiles),
            SYSTEMCTL=str(fake),
            SYSTEMCTL_LOG=str(self.log),
            KVM_PROC_ROOT=str(self.tmp / "proc"),
            KVM_CGROUP_ROOT=str(self.tmp / "cgroups"),
            STREAM_PID="", FAIL_LOOKUP="",
            GROUPADD=str(fake_groupadd),
            CHOWN=str(fake_chown),
            PERMISSIONS_LOG=str(self.permissions_log),
            MAKE=str(fake_make),
            CADDY_REFRESH="0",
            ALLOW_NON_ROOT="1",
            ACTIVE="kvm-web kvm-hub kvm-usb",
            KEEP_RELEASES="2",
            FAIL_RESTART="",
            DOWN="",
            CLEAN_EXIT="",
            DIES="",
            NO_ANSWER="",
            CURL=str(fake_curl),
            READY_TIMEOUT="0",
            READY_SETTLE="0",
        )
        # The tree that runs before the first release: an edited checkout with an upload in it.
        self.old = self.tmp / "checkout"
        self.make_tree(self.old, hub="v0", binary="bin0")
        (self.old / "uploads").mkdir()
        (self.old / "uploads" / "disk.img").write_text("image")
        os.symlink(self.old, self.tmp / "pikvm")

    def make_tree(self, path, hub="v1", binary="bin1", web="page", pins="POWER_PIN=17\n"):
        for rel, text in {
            "Makefile": "all:\n",
            "services/kvm-hub/hub.py": hub,
            "agent/triage.py": "rules-v1",
            "services/kvm-mcp/server.py": "mcp",
            "web/index.html": web,
            "src/kvm-web": binary,
            "config/hid_mappings.csv": "map",
            "config/gpio_pinout.conf": pins,
            "scripts/usb_gadget.sh": "usb",
            "system/kvm-hub.service": "[Service]\n",
        }.items():
            f = path / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text)
        (path / "build").mkdir(exist_ok=True)
        (path / "build" / "kvm-web").write_text(binary)
        return path

    def stream_tree(self, name, **changes):
        """A tree with what kvm-stream loads when it starts: its scripts, MediaMTX, its config, the EDID."""
        path = self.make_tree(self.tmp / f"in-{name}")
        files = {
            "scripts/start_stream.sh": "start",
            "scripts/stream_loop.sh": "loop",
            "scripts/init_csi.sh": "csi",
            "bin/mediamtx": "mediamtx",
            "config/mediamtx.yml": "paths: {}\n",
            "config/mediamtx-remote.yml": "paths: {}\n",
            "config/mediamtx-webcam.yml": "paths: {}\n",
            "config/edid.txt": "edid",
            "system/kvm-stream.service": "[Service]\n",
        }
        files.update(changes)
        for rel, text in files.items():
            (path / rel).parent.mkdir(parents=True, exist_ok=True)
            (path / rel).write_text(text)
        return str(path)

    def upgrade_gap_tree(self, name, generation):
        """The a19176d14592-to-main upgrade reduced to its activation-relevant edges.

        The real gap changes the web payload/binary, hub and MCP code, webcam stream
        configuration, uplink implementation and tmpfiles; it adds kvm-thermal-camera.
        Boot HTTP/netboot and the USB profile are deliberately constant sentinels.
        """
        path = self.make_tree(self.tmp / f"gap-{name}", hub=f"hub-{generation}",
                              binary=f"bin-{generation}", web=f"web-{generation}")
        files = {
            "scripts/start_stream.sh": "start",
            "scripts/stream_loop.sh": "loop",
            "scripts/init_csi.sh": "csi",
            "bin/mediamtx": "mediamtx",
            "config/mediamtx.yml": "paths: {}\n",
            "config/mediamtx-remote.yml": "paths: {}\n",
            "config/mediamtx-webcam.yml": f"webcam: {generation}\n",
            "config/edid.txt": "edid",
            "services/kvm-mcp/server.py": f"mcp-{generation}",
            "services/kvm-bmc/main.py": "bmc-unchanged",
            "services/kvm-bmc-video/main.py": "bmc-video-unchanged",
            "system/kvm-bmc.service": "[Service]\n",
            "system/kvm-bmc-video.service": "[Service]\n",
            "scripts/uplink_failover.py": f"uplink-{generation}",
            "scripts/boot_asset_server.py": "boot-http-unchanged",
            "scripts/netboot_setup.sh": "netboot-unchanged",
            "system/kvm-storage.timer": "[Timer]\nOnBootSec=2min\n",
            "system/kvm-stream.service": "[Service]\n",
            "system/tmpfiles.d/kvm.conf": f"d /run/kvm-{generation} 0755 root root -\n",
        }
        if generation == "new":
            files["system/kvm-thermal-camera.service"] = "[Service]\n"
            files["services/kvm-thermal-camera/main.py"] = "camera"
        for rel, text in files.items():
            target = path / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
        return str(path)

    def run_script(self, *args, check=True, preexec_fn=None):
        self.log.write_text("")
        self.permissions_log.write_text("")
        Path(str(self.log) + ".where").write_text("")
        result = subprocess.run(["bash", str(SCRIPT), *args], env=self.env, capture_output=True, text=True,
                                preexec_fn=preexec_fn)
        if check:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def restarted(self):
        return [line.split()[1] for line in self.log.read_text().splitlines() if line.startswith("restart ")]

    def restarts(self):
        """(service, release the link pointed at) for each restart."""
        return [tuple(line.split()) for line in Path(str(self.log) + ".where").read_text().splitlines()]

    @staticmethod
    def digests(folder):
        return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.iterdir()}

    def releases(self):
        return sorted(p.name for p in (self.tmp / "releases").iterdir() if (p / ".release").exists())

    def running(self):
        return Path(os.path.realpath(self.tmp / "pikvm"))

    def test_upgrade_gap_restart_matrix_and_rollback_preserves_local_choices(self):
        self.env["ACTIVE"] += " kvm-stream kvm-netboot kvm-boot-http kvm-bmc kvm-bmc-video"
        # The storage timer file already exists, as it does after an operator disables the
        # timer: activation may update it but must never enable it again.
        (self.tmp / "units" / "kvm-storage.timer").write_text("[Timer]\n# locally disabled\n")
        dropin = self.tmp / "units" / "kvm-thermal-camera.service.d" / "10-local.conf"
        dropin.parent.mkdir(parents=True)
        dropin.write_text("[Service]\nEnvironment=LOCAL=1\n")

        self.run_script(self.upgrade_gap_tree("old", "old"), "aaa")
        self.assertNotIn("enable --now kvm-storage.timer", self.log.read_text().splitlines())
        self.run_script(self.upgrade_gap_tree("new", "new"), "bbb")
        calls = self.log.read_text().splitlines()
        self.assertNotIn("enable --now kvm-storage.timer", calls)
        self.assertNotIn("enable --now kvm-thermal-camera.service", calls)
        self.assertEqual(self.restarted(), ["kvm-web", "kvm-stream", "kvm-hub", "kvm-bmc", "kvm-bmc-video"])
        self.assertTrue((self.tmp / "units" / "kvm-thermal-camera.service").exists())
        self.assertEqual((self.tmp / "tmpfiles.d" / "kvm.conf").read_text(),
                         "d /run/kvm-new 0755 root root -\n")
        self.assertEqual(dropin.read_text(), "[Service]\nEnvironment=LOCAL=1\n")

        self.run_script("--rollback")
        self.assertEqual(self.running(), self.tmp / "releases" / "aaa")
        self.assertEqual(self.restarted(), ["kvm-web", "kvm-stream", "kvm-hub", "kvm-bmc", "kvm-bmc-video"])
        self.assertFalse((self.tmp / "units" / "kvm-thermal-camera.service").exists(),
                         "rollback retires the unmodified new camera unit")
        self.assertEqual(dropin.read_text(), "[Service]\nEnvironment=LOCAL=1\n",
                         "retiring the packaged unit must not remove the local drop-in")
        self.assertEqual((self.tmp / "tmpfiles.d" / "kvm.conf").read_text(),
                         "d /run/kvm-old 0755 root root -\n")

    def test_upgrade_gap_failed_caddy_refresh_restores_release_and_retires_new_unit(self):
        self.env["CADDY_REFRESH"] = "1"
        self.env["ACTIVE"] += " kvm-stream kvm-netboot kvm-boot-http kvm-bmc kvm-bmc-video"
        caddy_log = self.tmp / "caddy.log"
        old = Path(self.upgrade_gap_tree("caddy-old", "old"))
        new = Path(self.upgrade_gap_tree("caddy-new", "new"))
        (old / "scripts" / "hub_refresh.sh").write_text(f"echo old >> {caddy_log}\n")
        (new / "scripts" / "hub_refresh.sh").write_text(f"echo new >> {caddy_log}\nexit 1\n")
        dropin = self.tmp / "units" / "kvm-thermal-camera.service.d" / "10-local.conf"
        dropin.parent.mkdir(parents=True)
        dropin.write_text("[Service]\nEnvironment=LOCAL=1\n")

        self.run_script(str(old), "aaa")
        result = self.run_script(str(new), "bbb", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Caddy config not refreshed", result.stderr)
        self.assertEqual(self.running(), self.tmp / "releases" / "aaa")
        self.assertEqual(caddy_log.read_text().split(), ["old", "new", "old"])
        self.assertFalse((self.tmp / "units" / "kvm-thermal-camera.service").exists(),
                         "automatic rollback must not leave the failed release's new unit installed")
        self.assertEqual(dropin.read_text(), "[Service]\nEnvironment=LOCAL=1\n")
        self.assertEqual((self.tmp / "tmpfiles.d" / "kvm.conf").read_text(),
                         "d /run/kvm-old 0755 root root -\n")

    def test_failed_activation_keeps_a_preinstalled_matching_new_unit(self):
        self.env["CADDY_REFRESH"] = "1"
        old = Path(self.upgrade_gap_tree("pre-caddy-old", "old"))
        new = Path(self.upgrade_gap_tree("pre-caddy-new", "new"))
        caddy_log = self.tmp / "caddy.log"
        (old / "scripts" / "hub_refresh.sh").write_text(f"echo old >> {caddy_log}\n")
        (new / "scripts" / "hub_refresh.sh").write_text(f"echo new >> {caddy_log}\nexit 1\n")
        self.run_script(str(old), "aaa")
        # This exact unit already existed before the upgrade attempt (installed by the operator
        # or left by earlier maintenance), so the failed attempt must not delete it.
        (self.tmp / "units" / "kvm-thermal-camera.service").write_text("[Service]\n")

        result = self.run_script(str(new), "bbb", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.running(), self.tmp / "releases" / "aaa")
        self.assertEqual((self.tmp / "units" / "kvm-thermal-camera.service").read_text(), "[Service]\n")
        self.assertNotIn("disable --now kvm-thermal-camera.service", self.log.read_text().splitlines())

    def test_failed_activation_restores_a_preexisting_unit_it_overwrote(self):
        self.env["CADDY_REFRESH"] = "1"
        old = Path(self.upgrade_gap_tree("overwrite-caddy-old", "old"))
        new = Path(self.upgrade_gap_tree("overwrite-caddy-new", "new"))
        caddy_log = self.tmp / "caddy.log"
        (old / "scripts" / "hub_refresh.sh").write_text(f"echo old >> {caddy_log}\n")
        (new / "scripts" / "hub_refresh.sh").write_text(f"echo new >> {caddy_log}\nexit 1\n")
        self.run_script(str(old), "aaa")
        local_text = "[Service]\nEnvironment=LOCAL_CAMERA=1\n"
        (self.tmp / "units" / "kvm-thermal-camera.service").write_text(local_text)

        result = self.run_script(str(new), "bbb", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.running(), self.tmp / "releases" / "aaa")
        self.assertEqual((self.tmp / "units" / "kvm-thermal-camera.service").read_text(), local_text)
        self.assertNotIn("disable --now kvm-thermal-camera.service", self.log.read_text().splitlines())

    def test_snapshot_failure_before_activation_preserves_local_unit_edits(self):
        self.run_script(str(self.make_tree(self.tmp / "before-snapshot-old")), "aaa")
        local_text = "[Service]\nEnvironment=LOCAL_HUB=1\n"
        (self.tmp / "units" / "kvm-hub.service").write_text(local_text)
        self.log.write_text("")
        self.env["TMPDIR"] = str(self.tmp / "missing-tmpdir")

        result = self.run_script(str(self.make_tree(self.tmp / "before-snapshot-new", hub="v2")), "bbb", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.running(), self.tmp / "releases" / "aaa")
        self.assertEqual((self.tmp / "units" / "kvm-hub.service").read_text(), local_text)
        self.assertFalse(any(line.startswith(("restart ", "disable ", "enable ")) for line in self.log.read_text().splitlines()))

    def test_first_release_switches_link_and_keeps_old_tree(self):
        src = self.make_tree(self.tmp / "incoming-a", hub="v1", binary="bin1")
        self.run_script(str(src), "aaa")
        release = self.tmp / "releases" / "aaa"
        self.assertEqual(self.running(), release)
        self.assertTrue((release / ".release").exists())
        self.assertEqual((release / "build" / "kvm-web").read_text(), "bin1")
        self.assertEqual(os.readlink(release / "web" / "hid_mappings.csv"), "../config/hid_mappings.csv")
        self.assertTrue((self.old / "services" / "kvm-hub" / "hub.py").exists(), "old tree left alone")
        self.assertEqual((self.tmp / "releases" / "previous").read_text().strip(), str(self.old))
        # Uploads move out of the tree and survive.
        self.assertEqual((release / "uploads" / "disk.img").read_text(), "image")
        self.assertTrue((release / "uploads").is_symlink())
        # Only active services restart; kvm-usb's script is unchanged; the unit file is installed.
        self.assertEqual(self.restarted(), ["kvm-web", "kvm-hub"])
        self.assertIn("daemon-reload", self.log.read_text())
        self.assertTrue((self.tmp / "units" / "kvm-hub.service").exists())

    def test_hub_only_change_restarts_only_hub(self):
        self.run_script(str(self.make_tree(self.tmp / "in-a")), "aaa")
        self.run_script(str(self.make_tree(self.tmp / "in-b", hub="v2")), "bbb")
        self.assertEqual(self.restarted(), ["kvm-hub"])
        self.assertNotIn("daemon-reload", self.log.read_text())

    def test_triage_rule_change_restarts_hub(self):
        self.run_script(str(self.make_tree(self.tmp / "in-a")), "aaa")
        changed = self.make_tree(self.tmp / "in-b")
        (changed / "agent/triage.py").write_text("rules-v2")
        self.run_script(str(changed), "bbb")
        self.assertEqual(self.restarted(), ["kvm-hub"])

    def test_web_change_restarts_web(self):
        self.run_script(str(self.make_tree(self.tmp / "in-a")), "aaa")
        self.run_script(str(self.make_tree(self.tmp / "in-b", web="new page")), "bbb")
        self.assertEqual(self.restarted(), ["kvm-web"])

    def test_pin_map_change_restarts_web(self):
        # kvm-web reads config/gpio_pinout.conf from its working directory when it starts
        # unless the release-independent override exists.
        self.run_script(str(self.make_tree(self.tmp / "in-a")), "aaa")
        self.run_script(str(self.make_tree(self.tmp / "in-b", pins="POWER_PIN=27\n")), "bbb")
        self.assertEqual(self.restarted(), ["kvm-web"])

    def test_gpio_override_stays_outside_releases_and_survives_rollback(self):
        self.run_script(str(self.make_tree(self.tmp / "in-a")), "aaa")
        override = self.tmp / "etc-kvm" / "gpio_pinout.conf"
        self.assertFalse(override.exists(), "activation must not seed a local pinout")
        contents = "GPIO_BACKEND=chardev\nPOWER_PIN=gpiochip0:4\nPOWER_PRESS_MS=200\n"
        override.write_text(contents)
        override.chmod(0o644)

        self.run_script(str(self.make_tree(self.tmp / "in-b", hub="v2")), "bbb")
        self.assertEqual(override.read_text(), contents)
        self.assertEqual(stat.S_IMODE(override.stat().st_mode), 0o600)
        self.assertIn(f"chown root:root {override}", self.permissions_log.read_text())
        for name in ("aaa", "bbb"):
            packaged = self.tmp / "releases" / name / "config" / "gpio_pinout.conf"
            self.assertNotEqual(packaged.read_text(), contents,
                                "local pin values must not be copied into a release")

        self.run_script("--rollback")
        self.assertEqual(self.running(), self.tmp / "releases" / "aaa")
        self.assertEqual(override.read_text(), contents)
        self.assertEqual(stat.S_IMODE(override.stat().st_mode), 0o600)

    def test_usb_gadget_change_restarts_web_after_usb(self):
        # usb_gadget.sh rebuilds the keyboard and mouse that kvm-web opened when it started.
        self.run_script(str(self.make_tree(self.tmp / "in-a")), "aaa")
        src = self.make_tree(self.tmp / "in-b")
        (src / "scripts" / "usb_gadget.sh").write_text("usb v2")
        self.run_script(str(src), "bbb")
        self.assertEqual(self.restarted(), ["kvm-usb", "kvm-web"])
        # A stopped kvm-web stays stopped.
        self.env["ACTIVE"] = "kvm-hub kvm-usb"
        src = self.make_tree(self.tmp / "in-c")
        (src / "scripts" / "usb_gadget.sh").write_text("usb v3")
        self.run_script(str(src), "ccc")
        self.assertEqual(self.restarted(), ["kvm-usb"])

    def test_monitor_unit_installed_and_code_change_restarts_it(self):
        self.env["ACTIVE"] += " kvm-monitor"

        def tree(name, monitor):
            path = self.make_tree(self.tmp / f"in-{name}")
            for rel, text in {"services/kvm-monitor/monitor.py": monitor,
                              "system/kvm-monitor.service": "[Service]\n"}.items():
                (path / rel).parent.mkdir(parents=True, exist_ok=True)
                (path / rel).write_text(text)
            return str(path)

        self.run_script(tree("a", "v1"), "aaa")
        self.assertTrue((self.tmp / "units" / "kvm-monitor.service").exists())
        self.run_script(tree("b", "v1"), "bbb")
        self.assertNotIn("kvm-monitor", self.restarted())
        self.run_script(tree("c", "v2"), "ccc")
        self.assertEqual(self.restarted(), ["kvm-monitor"])
        # With ENABLED=0 in /etc/kvm/monitor.conf it has nothing to do, and exits 0 at once.
        self.env["CLEAN_EXIT"] = "kvm-monitor ddd"
        self.run_script(tree("d", "v3"), "ddd")
        self.assertEqual(self.running(), self.tmp / "releases" / "ddd")

    def test_uplink_change_restarts_it_while_running_but_not_when_disabled(self):
        self.env["ACTIVE"] += " kvm-uplink"

        def tree(name, failover):
            path = self.make_tree(self.tmp / f"in-{name}")
            for rel, text in {"scripts/uplink_failover.py": failover,
                              "system/kvm-uplink.service": "[Service]\n"}.items():
                (path / rel).parent.mkdir(parents=True, exist_ok=True)
                (path / rel).write_text(text)
            return str(path)

        self.run_script(tree("a", "v1"), "aaa")
        self.run_script(tree("b", "v1"), "bbb")
        self.assertEqual(self.restarted(), [], "unchanged uplink code must not restart it")
        self.run_script(tree("c", "v2"), "ccc")
        self.assertEqual(self.restarted(), ["kvm-uplink"])
        # The same comparison applies on the way back to the older release.
        self.run_script("--rollback")
        self.assertEqual(self.restarted(), ["kvm-uplink"])
        # kvm-uplink is opt-in; one that is not running is not started by a release change.
        self.env["ACTIVE"] = "kvm-web kvm-hub kvm-usb"
        self.run_script(tree("d", "v3"), "ddd")
        self.assertEqual(self.restarted(), [])

    def test_every_unit_in_the_release_is_installed(self):
        path = self.make_tree(self.tmp / "in-units")
        names = ["kvm-rescue-clock.service", "kvm-rescue-clock.timer", "kvm-new.service", "kvm-new.timer"]
        for name in names:
            (path / "system" / name).write_text("[Unit]\n")
        self.run_script(str(path), "units")
        for name in names + ["kvm-hub.service"]:
            self.assertTrue((self.tmp / "units" / name).exists(), name)

    def test_rollback_retires_new_units_but_keeps_locally_modified_units(self):
        path = self.make_tree(self.tmp / "in-routine")
        for name in ("kvm-routine.service", "kvm-routine.timer", "kvm-local.timer"):
            (path / "system" / name).write_text("[Unit]\n")
        self.run_script(str(path), "routine")
        units = self.tmp / "units"
        (units / "kvm-local.timer").write_text("[Unit]\nDescription=local override\n")

        self.run_script("--rollback")
        self.assertFalse((units / "kvm-routine.service").exists())
        self.assertFalse((units / "kvm-routine.timer").exists())
        self.assertTrue((units / "kvm-local.timer").exists())
        calls = self.log.read_text().splitlines()
        self.assertIn("disable --now kvm-routine.timer", calls)
        self.assertIn("disable --now kvm-routine.service", calls)
        self.assertNotIn("disable --now kvm-local.timer", calls)

    def test_the_storage_timer_is_enabled_when_it_first_arrives(self):
        # On by default, as install.sh enables it: an upgrade that introduces storage monitoring
        # starts the timer when its unit file first appears.
        path = self.make_tree(self.tmp / "in-storage")
        (path / "system" / "kvm-storage.timer").write_text("[Timer]\n")
        self.run_script(str(path), "storage")
        log = self.log.read_text().splitlines()
        self.assertIn("enable --now kvm-storage.timer", log)
        self.assertLess(log.index("daemon-reload"), log.index("enable --now kvm-storage.timer"))

    def test_a_storage_timer_left_disabled_is_not_enabled_again(self):
        # systemctl disable leaves the unit file in UNIT_DIR. With it already present,
        # activation updates the file but must not undo the person's choice.
        (self.tmp / "units" / "kvm-storage.timer").write_text("[Timer]\n")
        path = self.make_tree(self.tmp / "in-storage")
        (path / "system" / "kvm-storage.timer").write_text("[Timer]\nOnBootSec=2min\n")
        self.run_script(str(path), "storage")
        self.assertNotIn("enable --now kvm-storage.timer", self.log.read_text().splitlines())
        self.assertIn("OnBootSec=2min", (self.tmp / "units" / "kvm-storage.timer").read_text())

    def test_the_routine_timer_is_enabled_once_when_it_first_arrives(self):
        # On by default as install.sh has it, but a later release must not turn it back on after a
        # person disabled it; other new timers (the rescue importers) stay off until enabled.
        def tree(name, text):
            path = self.make_tree(self.tmp / f"in-{name}")
            for unit in ("kvm-routine.timer", "kvm-rescue-clock.timer"):
                (path / "system" / unit).write_text(text)
            return str(path)

        self.run_script(tree("a", "[Timer]\n"), "aaa")
        log = self.log.read_text().splitlines()
        self.assertIn("enable --now kvm-routine.timer", log)
        self.assertLess(log.index("daemon-reload"), log.index("enable --now kvm-routine.timer"))
        self.assertFalse([line for line in log if "kvm-rescue-clock" in line])
        self.run_script(tree("b", "[Timer]\nOnCalendar=daily\n"), "bbb")
        self.assertNotIn("enable --now kvm-routine.timer", self.log.read_text().splitlines())
        self.assertIn("OnCalendar=daily", (self.tmp / "units" / "kvm-routine.timer").read_text())

    def test_run_folders_are_declared_and_made_before_any_restart(self):
        path = self.make_tree(self.tmp / "in-tmpfiles")
        (path / "system" / "tmpfiles.d").mkdir()
        (path / "system" / "tmpfiles.d" / "kvm.conf").write_text("d /run/kvm 0755 root root -\n")
        self.run_script(str(path), "tmpfiles")
        installed = self.tmp / "tmpfiles.d" / "kvm.conf"
        self.assertEqual(installed.read_text(), "d /run/kvm 0755 root root -\n")
        log = self.log.read_text().splitlines()
        self.assertIn(f"tmpfiles --create {installed}", log)
        restarts = [i for i, line in enumerate(log) if line.startswith("restart ")]
        self.assertTrue(restarts)
        self.assertLess(log.index(f"tmpfiles --create {installed}"), restarts[0])

    def test_stream_restarts_when_mediamtx_its_config_or_the_edid_changes(self):
        self.env["ACTIVE"] += " kvm-stream"
        self.run_script(self.stream_tree("a"), "a")
        self.run_script(self.stream_tree("b"), "b")
        self.assertEqual(self.restarted(), [], "nothing kvm-stream loads changed")
        for rel in ("bin/mediamtx", "config/mediamtx.yml", "config/mediamtx-remote.yml",
                    "config/mediamtx-webcam.yml", "config/edid.txt"):
            name = rel.replace("/", "-")
            self.run_script(self.stream_tree(name, **{rel: "changed"}), name)
            self.assertEqual(self.restarted(), ["kvm-stream"], rel)
            self.run_script(self.stream_tree(name + "-back"), name + "-back")
            self.assertEqual(self.restarted(), ["kvm-stream"], rel)

    def test_a_watched_file_neither_release_has_is_not_a_change(self):
        self.env["ACTIVE"] += " kvm-stream"
        for name in ("a", "b"):
            tree = Path(self.stream_tree(name))
            (tree / "config/mediamtx-remote.yml").unlink()
            self.run_script(str(tree), name)
        self.assertEqual(self.restarted(), [])

    def test_unit_change_restarts_a_running_service_after_daemon_reload(self):
        self.env["ACTIVE"] += " kvm-stream"
        self.run_script(self.stream_tree("a"), "aaa")
        self.run_script(self.stream_tree("b", **{"system/kvm-stream.service": "[Service]\nNice=-5\n"}), "bbb")
        calls = self.log.read_text().splitlines()
        self.assertEqual(self.restarted(), ["kvm-stream"])
        self.assertLess(calls.index("daemon-reload"), calls.index("restart kvm-stream"))
        # Rolling back puts the old unit back, and that restarts the service again.
        self.run_script("--rollback")
        self.assertEqual(self.restarted(), ["kvm-stream"])
        self.assertEqual((self.tmp / "units" / "kvm-stream.service").read_text(), "[Service]\n")

    def test_usb_unit_change_restarts_web_after_usb(self):
        self.run_script(str(self.make_tree(self.tmp / "in-a")), "aaa")
        src = self.make_tree(self.tmp / "in-b")
        (src / "system" / "kvm-usb.service").write_text("[Service]\nType=oneshot\n")
        self.run_script(str(src), "bbb")
        self.assertEqual(self.restarted(), ["kvm-usb", "kvm-web"])

    def test_unit_change_leaves_a_stopped_service_stopped(self):
        self.run_script(self.stream_tree("a"), "aaa")
        self.run_script(self.stream_tree("b", **{"system/kvm-stream.service": "[Service]\nNice=-5\n"}), "bbb")
        self.assertIn("daemon-reload", self.log.read_text())
        self.assertEqual(self.restarted(), [])

    def test_failed_restart_switches_back_and_fails(self):
        self.run_script(str(self.make_tree(self.tmp / "in-a")), "aaa")
        previous = (self.tmp / "releases" / "previous").read_text()
        self.env["FAIL_RESTART"] = "kvm-web bbb"
        result = self.run_script(str(self.make_tree(self.tmp / "in-b", web="new page", hub="v2")), "bbb",
                                 check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("Running bbb", result.stdout)
        self.assertIn("kvm-web did not restart", result.stderr)
        self.assertEqual(self.running(), self.tmp / "releases" / "aaa")
        self.assertEqual((self.tmp / "releases" / "previous").read_text(), previous)
        # kvm-web, stopped by the failed restart, starts again from the release that worked. kvm-hub
        # changed too, but is not restarted into a release that has already failed.
        self.assertEqual(self.restarts(), [("kvm-web", "bbb"), ("kvm-web", "aaa")])

    def test_failed_usb_restart_switches_back_and_restarts_web_after_usb(self):
        self.run_script(str(self.make_tree(self.tmp / "in-a")), "aaa")
        self.env["FAIL_RESTART"] = "kvm-usb bbb"
        src = self.make_tree(self.tmp / "in-b")
        (src / "scripts" / "usb_gadget.sh").write_text("usb v2")
        self.assertNotEqual(self.run_script(str(src), "bbb", check=False).returncode, 0)
        self.assertEqual(self.running(), self.tmp / "releases" / "aaa")
        # The failed restart may have taken the gadget apart, so kvm-web follows kvm-usb on the way back.
        self.assertEqual(self.restarts(), [("kvm-usb", "bbb"), ("kvm-usb", "aaa"), ("kvm-web", "aaa")])

    def test_service_that_stops_after_its_restart_switches_back(self):
        self.run_script(str(self.make_tree(self.tmp / "in-a")), "aaa")
        self.env["DOWN"] = "kvm-hub bbb"
        result = self.run_script(str(self.make_tree(self.tmp / "in-b", hub="v2")), "bbb", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not running after its restart: kvm-hub", result.stderr)
        self.assertEqual(self.running(), self.tmp / "releases" / "aaa")
        self.assertEqual(self.restarts(), [("kvm-hub", "bbb"), ("kvm-hub", "aaa")])

    def test_service_that_dies_a_moment_after_its_restart_switches_back(self):
        # systemctl restart returns once a Type=simple service is forked; it looks active until it dies.
        self.run_script(str(self.make_tree(self.tmp / "in-a")), "aaa")
        self.env.update(DIES="kvm-hub bbb", READY_SETTLE="1")
        result = self.run_script(str(self.make_tree(self.tmp / "in-b", hub="v2")), "bbb", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.running(), self.tmp / "releases" / "aaa")

    def test_hub_net_may_exit_cleanly_after_its_restart(self):
        # In single-port mode hub_network.py apply has nothing to run, and exits 0 at once.
        self.env["ACTIVE"] += " kvm-hub-net"
        self.run_script(str(self.make_tree(self.tmp / "in-a")), "aaa")
        for name, effect in (("bbb", "CLEAN_EXIT"), ("ccc", "DOWN")):
            src = self.make_tree(self.tmp / f"in-{name}")
            (src / "services" / "kvm-mcp" / "hub_network.py").write_text(name)
            self.env.update(CLEAN_EXIT="", DOWN="")
            self.env[effect] = f"kvm-hub-net {name}"
            result = self.run_script(str(src), name, check=False)
            self.assertIn(("kvm-hub-net", name), self.restarts())
            if effect == "CLEAN_EXIT":
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("kvm-hub-net exited cleanly", result.stdout)
            else:
                self.assertNotEqual(result.returncode, 0)
            self.assertEqual(self.running(), self.tmp / "releases" / "bbb")
        # Any other service that stops after its restart has failed to start, even with exit 0.
        self.env.update(CLEAN_EXIT="kvm-hub ddd", DOWN="")
        result = self.run_script(str(self.make_tree(self.tmp / "in-ddd", hub="v4")), "ddd", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not running after its restart: kvm-hub", result.stderr)
        self.assertEqual(self.running(), self.tmp / "releases" / "bbb")

    def test_services_not_restarted_are_not_checked(self):
        # Only what this activation restarted (and kvm-web's answer) decides; kvm-usb did not change.
        self.run_script(str(self.make_tree(self.tmp / "in-a")), "aaa")
        self.env["DOWN"] = "kvm-usb bbb"
        self.run_script(str(self.make_tree(self.tmp / "in-b", hub="v2")), "bbb")
        self.assertEqual(self.running(), self.tmp / "releases" / "bbb")

    def test_web_that_does_not_answer_switches_back(self):
        self.run_script(str(self.make_tree(self.tmp / "in-a")), "aaa")
        self.env["NO_ANSWER"] = "bbb"
        result = self.run_script(str(self.make_tree(self.tmp / "in-b", web="new page")), "bbb", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("kvm-web does not answer", result.stderr)
        self.assertEqual(self.running(), self.tmp / "releases" / "aaa")
        self.assertEqual(self.restarts(), [("kvm-web", "bbb"), ("kvm-web", "aaa")])

    def test_web_left_running_is_checked_only_if_it_answered_before_the_switch(self):
        self.run_script(str(self.make_tree(self.tmp / "in-a")), "aaa")
        # It answered on aaa and stops answering once the link is on bbb, though only kvm-hub restarts.
        self.env["NO_ANSWER"] = "bbb"
        result = self.run_script(str(self.make_tree(self.tmp / "in-b", hub="v2")), "bbb", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("kvm-web does not answer", result.stderr)
        self.assertEqual(self.running(), self.tmp / "releases" / "aaa")
        self.assertEqual(self.restarts(), [("kvm-hub", "bbb"), ("kvm-hub", "aaa")])
        # One that did not answer before the switch either, and is not restarted, does not hold it up.
        self.env["NO_ANSWER"] = "aaa bbb"
        result = self.run_script(str(self.make_tree(self.tmp / "in-b2", hub="v2")), "bbb")
        self.assertIn("did not answer", result.stderr)
        self.assertEqual(self.running(), self.tmp / "releases" / "bbb")

    def test_failed_caddy_refresh_switches_back(self):
        self.env["CADDY_REFRESH"] = "1"
        caddy_log = self.tmp / "caddy.log"
        for name, status in (("a", 0), ("b", 1)):
            tree = self.make_tree(self.tmp / f"in-{name}", hub=f"v{name}")
            (tree / "scripts" / "hub_refresh.sh").write_text(f"echo {name} >> {caddy_log}; exit {status}\n")
            if name == "a":
                self.run_script(str(tree), "aaa")
        result = self.run_script(str(tree), "bbb", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Caddy config not refreshed", result.stderr)
        self.assertEqual(self.running(), self.tmp / "releases" / "aaa")
        # The release that worked writes its own Caddy config back.
        self.assertEqual(caddy_log.read_text().split(), ["a", "b", "a"])
        # A rollback whose Caddy config does not apply stays where it went, and says it failed.
        (self.old / "scripts" / "hub_refresh.sh").write_text(f"echo old >> {caddy_log}; exit 1\n")
        result = self.run_script("--rollback", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Caddy config not refreshed", result.stderr)
        self.assertEqual(self.running(), self.old)

    def test_failed_activation_prunes_nothing(self):
        for name in ("r1", "r2", "r3"):
            self.run_script(str(self.make_tree(self.tmp / f"in-{name}", web=name)), name)
        self.assertEqual(self.releases(), ["r2", "r3"])
        self.env["FAIL_RESTART"] = "kvm-web r4"
        self.run_script(str(self.make_tree(self.tmp / "in-r4", web="r4")), "r4", check=False)
        self.assertEqual(self.running(), self.tmp / "releases" / "r3")
        self.assertEqual(self.releases(), ["r2", "r3", "r4"])
        self.assertEqual((self.tmp / "releases" / "previous").read_text().strip(), str(self.tmp / "releases" / "r2"))

    def test_prune_follows_install_order_not_folder_times(self):
        # A clock stepped back between two installs leaves the newer release's folder looking older.
        for name in ("r1", "r2"):
            self.run_script(str(self.make_tree(self.tmp / f"in-{name}", web=name)), name)
        older = (self.tmp / "releases" / "r1").stat().st_mtime - 60
        os.utime(self.tmp / "releases" / "r2", (older, older))
        self.run_script(str(self.make_tree(self.tmp / "in-r3", web="r3")), "r3")
        self.assertEqual(self.releases(), ["r2", "r3"])
        listed = self.run_script("--list").stdout.splitlines()
        self.assertEqual([line.split()[-2] for line in listed if line.startswith(("*", " "))], ["r3", "r2"])

    def test_error_after_the_switch_switches_back(self):
        self.run_script(str(self.make_tree(self.tmp / "in-a")), "aaa")
        # Installing units fails once the link has moved: the unit folder is a file.
        shutil.rmtree(self.tmp / "units")
        (self.tmp / "units").write_text("")
        result = self.run_script(str(self.make_tree(self.tmp / "in-b", hub="v2")), "bbb", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.running(), self.tmp / "releases" / "aaa")
        # Nothing had been restarted into bbb, so nothing is restarted to come back.
        self.assertEqual(self.restarted(), [])

    def test_rollback_fails_when_a_service_does_not_restart(self):
        self.run_script(str(self.make_tree(self.tmp / "in-a")), "aaa")
        self.run_script(str(self.make_tree(self.tmp / "in-b", hub="v2", web="new page")), "bbb")
        self.env["FAIL_RESTART"] = "kvm-web aaa"
        result = self.run_script("--rollback", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("kvm-web did not restart", result.stderr)
        # A rollback has nowhere else to go, so it still restarts the other services into aaa.
        self.assertEqual(self.running(), self.tmp / "releases" / "aaa")
        self.assertEqual(self.restarts(), [("kvm-web", "aaa"), ("kvm-hub", "aaa")])

    def test_rollback_returns_to_previous(self):
        self.run_script(str(self.make_tree(self.tmp / "in-a")), "aaa")
        self.run_script(str(self.make_tree(self.tmp / "in-b", hub="v2")), "bbb")
        self.run_script("--rollback")
        self.assertEqual(self.running(), self.tmp / "releases" / "aaa")
        self.assertEqual(self.restarted(), ["kvm-hub"])
        self.run_script("--rollback")
        self.assertEqual(self.running(), self.tmp / "releases" / "bbb")

    def test_rollback_to_the_original_checkout(self):
        self.run_script(str(self.make_tree(self.tmp / "in-a")), "aaa")
        self.run_script("--rollback")
        self.assertEqual(self.running(), self.old)

    def first_install(self):
        """A hub with no /opt/pikvm yet."""
        (self.tmp / "pikvm").unlink()
        self.env["ACTIVE"] = ""

    def assert_rollback_refused(self, name):
        result = self.run_script("--rollback", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no previous release", result.stderr)
        self.assertEqual(os.readlink(self.tmp / "pikvm"), str(self.tmp / "releases" / name))
        self.assertEqual(self.restarted(), [])
        self.assertNotIn("previous:", self.run_script("--list").stdout)

    def test_rollback_after_a_first_install_refuses(self):
        self.first_install()
        self.assertIn("running: nothing", self.run_script("--list").stdout)
        self.run_script(str(self.make_tree(self.tmp / "in-a")), "aaa")
        self.assertFalse((self.tmp / "releases" / "previous").exists())
        self.assert_rollback_refused("aaa")

    def test_rollback_refuses_the_link_path_an_earlier_version_recorded(self):
        self.first_install()
        self.run_script(str(self.make_tree(self.tmp / "in-a")), "aaa")
        (self.tmp / "releases" / "previous").write_text(f"{self.tmp / 'pikvm'}\n")
        self.assert_rollback_refused("aaa")

    def test_a_first_install_drops_a_stale_previous_release(self):
        self.first_install()
        (self.tmp / "releases").mkdir()
        (self.tmp / "releases" / "previous").write_text(f"{self.tmp / 'pikvm'}\n")
        self.run_script(str(self.make_tree(self.tmp / "in-a")), "aaa")
        self.assert_rollback_refused("aaa")

    def test_a_failed_first_install_does_not_link_to_itself(self):
        self.first_install()
        self.env["CADDY_REFRESH"] = "1"
        path = self.make_tree(self.tmp / "in-a")
        (path / "scripts" / "hub_refresh.sh").write_text("exit 1\n")
        result = self.run_script(str(path), "aaa", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no release to go back to", result.stderr)
        self.assertEqual(os.readlink(self.tmp / "pikvm"), str(self.tmp / "releases" / "aaa"))

    def hook_systemctl(self, body):
        """Run BODY (bash) on every systemctl call, then the usual fake."""
        hook = self.tmp / "systemctl-hook"
        hook.write_text(f"#!/bin/bash\n{body}\nexec {self.env['SYSTEMCTL']} \"$@\"\n")
        hook.chmod(0o755)
        return str(hook)

    def test_a_second_activation_or_rollback_is_refused_while_one_runs(self):
        self.run_script(str(self.make_tree(self.tmp / "in-a")), "aaa")
        other = self.make_tree(self.tmp / "in-c", hub="v3")
        seen = self.tmp / "second"
        # While bbb restarts kvm-hub: an activation, a rollback, --list and --help. bbb then fails.
        plain = self.env["SYSTEMCTL"]
        run = f"SYSTEMCTL={plain} timeout 30 bash {SCRIPT}"
        self.env["SYSTEMCTL"] = self.hook_systemctl(f"""
if [[ "$1 $2" == "restart kvm-hub" && $(readlink -f "$PIKVM_LINK") == */bbb && ! -e {seen}.done ]]; then
    touch {seen}.done
    previous=$(cat "$RELEASES_DIR/previous")
    {run} {other} ccc >{seen}.activate 2>&1; echo "exit $?" >>{seen}.activate
    {run} --rollback >{seen}.rollback 2>&1; echo "exit $?" >>{seen}.rollback
    {run} --list >{seen}.list 2>&1; echo "exit $?" >>{seen}.list
    {run} --help >{seen}.help 2>&1; echo "exit $?" >>{seen}.help
    [[ $(cat "$RELEASES_DIR/previous") == "$previous" && $(readlink -f "$PIKVM_LINK") == */bbb ]] && touch {seen}.untouched
    exit 1
fi""")
        first = self.run_script(str(self.make_tree(self.tmp / "in-b", hub="v2")), "bbb", check=False)
        self.assertNotEqual(first.returncode, 0)
        for attempt in ("activate", "rollback"):
            output = Path(f"{seen}.{attempt}").read_text()
            self.assertIn("another activation or rollback is running", output)
            self.assertIn("exit 1", output)
        for harmless in ("list", "help"):
            self.assertIn("exit 0", Path(f"{seen}.{harmless}").read_text())
        self.assertTrue(Path(f"{seen}.untouched").exists())
        self.assertFalse((self.tmp / "releases" / "ccc").exists())
        self.assertFalse((self.tmp / "releases" / ".ccc.partial").exists())
        self.assertEqual(self.running(), self.tmp / "releases" / "aaa")

    def test_nothing_the_script_starts_inherits_the_lock(self):
        leaks = self.tmp / "leaks"
        # Also leaves a process running behind, as a build or a refresh script might.
        pids = self.tmp / "pids"
        plain = self.env["SYSTEMCTL"]
        self.env["SYSTEMCTL"] = self.hook_systemctl(f"""
ls -l /proc/$$/fd | grep -q '/releases/\\.lock$' && echo "$*" >>{leaks}
if [[ "$1" == restart ]]; then sleep 60 >/dev/null 2>&1 </dev/null & echo $! >>{pids}; fi""")
        self.addCleanup(lambda: [subprocess.run(["kill", pid], capture_output=True)
                                 for pid in (pids.read_text().split() if pids.exists() else [])])
        self.env["CADDY_REFRESH"] = "1"
        for name, hub, status in (("aaa", "v1", 0), ("bbb", "v2", 0), ("ccc", "v3", 1)):
            path = self.make_tree(self.tmp / f"in-{name}", hub=hub)
            (path / "scripts" / "hub_refresh.sh").write_text(
                f"ls -l /proc/$$/fd | grep -q '/releases/\\.lock$' && echo refresh >>{leaks}\nexit {status}\n")
            self.assertEqual(self.run_script(str(path), name, check=False).returncode, status)
        self.run_script("--rollback")
        self.assertTrue(pids.read_text().split())
        self.assertFalse(leaks.exists(), leaks.exists() and leaks.read_text())

    def test_the_lock_goes_when_the_script_is_killed(self):
        self.run_script(str(self.make_tree(self.tmp / "in-a")), "aaa")
        plain = self.env["SYSTEMCTL"]
        self.env["SYSTEMCTL"] = self.hook_systemctl('[[ "$1" == restart ]] && { kill -9 $PPID; exit 1; }')
        killed = self.run_script(str(self.make_tree(self.tmp / "in-b", hub="v2")), "bbb", check=False)
        self.assertEqual(killed.returncode, -9)
        self.env["SYSTEMCTL"] = plain
        self.run_script("--rollback")
        self.assertEqual(self.running(), self.tmp / "releases" / "aaa")

    def test_refuses_bad_input_and_running_release(self):
        self.assertNotEqual(self.run_script(str(self.tmp), "x", check=False).returncode, 0)
        src = self.make_tree(self.tmp / "in-a")
        self.assertNotEqual(self.run_script(str(src), "../x", check=False).returncode, 0)
        self.run_script(str(src), "aaa")
        self.assertNotEqual(self.run_script(str(src), "aaa", check=False).returncode, 0)

    def test_video_config_permissions_are_migrated_before_any_systemctl_call(self):
        config = self.tmp / "etc-kvm"
        secrets = config / "secrets"
        no_secrets = Path(str(self.log) + ".no-secrets")
        self.env["ACTIVE"] += " kvm-bmc-video"
        tree = self.make_tree(self.tmp / "in-a")
        # A change to its code is what restarts it.
        (Path(tree) / "services/kvm-bmc-video").mkdir(parents=True, exist_ok=True)
        (Path(tree) / "services/kvm-bmc-video/main.py").write_text("# new\n")
        self.run_script(str(tree), "aaa")
        self.assertEqual(stat.S_IMODE(config.stat().st_mode), 0o710)
        self.assertEqual(stat.S_IMODE(secrets.stat().st_mode), 0o2750)
        self.assertIn("restart kvm-bmc-video", self.log.read_text())
        self.assertFalse(no_secrets.exists(), "systemctl ran before the folder was there")
        permissions = self.permissions_log.read_text()
        self.assertIn("groupadd --system kvmconf", permissions)
        self.assertIn(f"chown root:kvmconf {config} {secrets}", permissions)

        # A rollback makes the folder again.
        shutil.rmtree(secrets)
        self.run_script("--rollback")
        self.assertIn("restart kvm-bmc-video", self.log.read_text())
        self.assertEqual(stat.S_IMODE(secrets.stat().st_mode), 0o2750)
        self.assertFalse(no_secrets.exists(), "systemctl ran before the folder was there")

        # Every activation normalizes what the operator added, without changing its contents.
        config.chmod(0o700)
        targets = config / "bmc-targets.ini"
        targets.write_text("[x9]\nhost = 192.0.2.9\n")
        targets.chmod(0o600)
        secret = secrets / "x9-lab"
        secret.write_text("password")
        secret.chmod(0o600)
        nested = secrets / "lab"
        nested.mkdir()
        nested.chmod(0o700)
        (nested / "x9").write_text("nested-password")
        (nested / "x9").chmod(0o600)
        secrets.chmod(0o750)
        self.run_script(str(self.make_tree(self.tmp / "in-b", hub="v2")), "bbb")
        self.assertEqual(stat.S_IMODE(config.stat().st_mode), 0o710)
        self.assertEqual(stat.S_IMODE(secrets.stat().st_mode), 0o2750)
        self.assertEqual(stat.S_IMODE(targets.stat().st_mode), 0o640)
        self.assertEqual(stat.S_IMODE(secret.stat().st_mode), 0o640)
        self.assertEqual(stat.S_IMODE(nested.stat().st_mode), 0o2750)
        self.assertEqual(stat.S_IMODE((nested / "x9").stat().st_mode), 0o640)
        self.assertEqual(secret.read_text(), "password")
        self.assertEqual((nested / "x9").read_text(), "nested-password")
        self.assertIn(f"chown root:kvmconf {targets}", self.permissions_log.read_text())

    def test_failed_upload_copy_stops_before_the_switch_and_a_retry_finishes(self):
        (self.old / "uploads" / "big.img").write_bytes(os.urandom(256 * 1024))
        src = str(self.make_tree(self.tmp / "in-a"))
        uploads = self.tmp / "state" / "uploads"
        # Writes past 64 KiB fail, as they do on a disk that fills up.
        result = self.run_script(src, "aaa", check=False,
                                 preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_FSIZE, (65536, 65536)))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("could not copy", result.stderr)
        self.assertEqual(self.running(), self.old)
        self.assertNotIn("big.img", self.digests(uploads), "no partial file under the real name")
        self.assertEqual([name for name in self.digests(uploads) if name.startswith(".")], [])
        # A copy killed part way, as by a dropped SSH session, leaves its temporary file; the retry
        # clears it.
        (uploads / ".migrating-gone.img").write_text("part of an upload")
        self.run_script(src, "aaa")
        self.assertEqual(self.digests(uploads), self.digests(self.old / "uploads"))

    def test_upload_copied_short_stops_before_the_switch(self):
        # cp reports success, but the copy is a byte short (the file shrank as it was read, say).
        fake_bin = self.tmp / "bin"
        fake_bin.mkdir()
        (fake_bin / "cp").write_text(SHORT_CP)
        (fake_bin / "cp").chmod(0o755)
        self.env["PATH"] = f"{fake_bin}:{self.env['PATH']}"
        result = self.run_script(str(self.make_tree(self.tmp / "in-a")), "aaa", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("could not copy", result.stderr)
        self.assertEqual(self.running(), self.old)
        self.assertEqual(self.digests(self.tmp / "state" / "uploads"), {})

    def test_uploads_merge_into_a_state_folder_that_has_files_and_keep_both_on_a_clash(self):
        uploads = self.tmp / "state" / "uploads"
        uploads.mkdir(parents=True)
        (uploads / "disk.img").write_text("uploaded to a release")
        (self.old / "uploads" / "extra.iso").write_text("extra")
        # An upload kvm-web is still writing; it links the file to its name once it is complete.
        (self.old / "uploads" / ".upload-abc123").write_text("half an upload")
        self.run_script(str(self.make_tree(self.tmp / "in-a")), "aaa")
        self.assertEqual(sorted(self.digests(uploads)), ["disk.from-previous.img", "disk.img", "extra.iso"])
        self.assertEqual((uploads / "disk.img").read_text(), "uploaded to a release")
        self.assertEqual((uploads / "disk.from-previous.img").read_text(), "image")
        self.assertEqual((uploads / "extra.iso").read_text(), "extra")
        self.assertEqual((self.old / "uploads" / "disk.img").read_text(), "image", "the checkout keeps its files")

    def test_uploads_symlink_is_copied_as_a_link_and_a_folder_stops_the_activation(self):
        os.symlink("/srv/isos/big.iso", self.old / "uploads" / "big.iso")
        self.run_script(str(self.make_tree(self.tmp / "in-a")), "aaa")
        self.assertEqual(os.readlink(self.tmp / "state" / "uploads" / "big.iso"), "/srv/isos/big.iso")
        self.run_script("--rollback")
        (self.old / "uploads" / "drivers").mkdir()
        result = self.run_script(str(self.make_tree(self.tmp / "in-b")), "bbb", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("drivers is not a file", result.stderr)
        self.assertEqual(self.running(), self.old)

    def test_upload_links_are_copied_once_and_still_point_at_the_same_files(self):
        uploads, state = self.old / "uploads", self.tmp / "state" / "uploads"
        os.symlink("/srv/isos/big.iso", uploads / "big.iso")
        (self.old / "isos").mkdir()
        (self.old / "isos" / "win.iso").write_text("windows")
        os.symlink("../isos/win.iso", uploads / "win.iso")
        # Each new release copies the checkout's uploads again, after a rollback to the checkout.
        for name in ("aaa", "bbb", "ccc"):
            if name != "aaa":
                self.run_script("--rollback")
            self.run_script(str(self.make_tree(self.tmp / f"in-{name}")), name)
            self.assertEqual(sorted(os.listdir(state)), ["big.iso", "disk.img", "win.iso"], name)
        self.assertEqual(os.readlink(state / "big.iso"), "/srv/isos/big.iso")
        # The relative link would point elsewhere from the state folder, so its copy points by full path.
        self.assertTrue(os.readlink(state / "win.iso").startswith("/"))
        self.assertEqual(os.path.realpath(state / "win.iso"), os.path.realpath(self.old / "isos" / "win.iso"))
        self.assertEqual((state / "win.iso").read_text(), "windows")

    def test_uploads_made_on_the_checkout_after_a_rollback_are_copied(self):
        self.run_script(str(self.make_tree(self.tmp / "in-a")), "aaa")
        self.run_script("--rollback")
        (self.old / "uploads" / "new.img").write_text("uploaded on the checkout")
        result = self.run_script(str(self.make_tree(self.tmp / "in-a2")), "aaa")
        self.assertIn("already built", result.stdout)
        self.assertEqual(self.digests(self.tmp / "state" / "uploads"), self.digests(self.old / "uploads"))

    def fake_stream(self, cwd, exe):
        self.env["STREAM_PID"] = "123"
        proc = self.tmp / "proc/123"
        proc.mkdir(parents=True)
        (proc / "cwd").symlink_to(cwd)
        (proc / "exe").symlink_to(exe)
        group = self.tmp / "cgroups/system.slice/kvm-stream.service"
        group.mkdir(parents=True)
        (group / "cgroup.procs").write_text("123\n")
        return group

    def test_pruning_protects_unchanged_stream_and_reclaims_after_stop(self):
        self.env["ACTIVE"] += " kvm-stream"
        self.env["KEEP_RELEASES"] = "3"
        for name in ("A", "A-long", "B"):
            self.run_script(self.stream_tree(name), name)
        releases = self.tmp / "releases"
        self.fake_stream(releases / "A/scripts", releases / "C/bin/mediamtx")
        self.env["KEEP_RELEASES"] = "2"
        result = self.run_script(self.stream_tree("C"), "C")
        self.assertEqual(self.releases(), ["A", "B", "C"])
        self.assertIn("Keeping in-use release A", result.stdout)
        self.assertIn("KiB", result.stdout)
        self.assertEqual(self.restarted(), [])
        self.env.update(STREAM_PID="", ACTIVE="kvm-web kvm-hub kvm-usb")
        self.run_script(self.stream_tree("D"), "D")
        self.assertEqual(self.releases(), ["C", "D"])
        self.run_script("--rollback")
        self.assertEqual(self.running(), releases / "C")

    def test_pruning_protects_worker_executable_and_main_cwd(self):
        self.env["KEEP_RELEASES"] = "3"
        for name in ("A", "B", "C"):
            self.run_script(self.stream_tree(name), name)
        releases = self.tmp / "releases"
        group = self.fake_stream(releases / "A", releases / "C/bin/mediamtx")
        worker = self.tmp / "proc/456"
        worker.mkdir()
        (worker / "cwd").symlink_to(self.tmp)
        (worker / "exe").symlink_to(releases / "B/bin/mediamtx")
        (group / "cgroup.procs").write_text("123\n456\n")
        self.env["KEEP_RELEASES"] = "2"
        self.run_script(self.stream_tree("D"), "D")
        self.assertEqual(self.releases(), ["A", "B", "C", "D"])

    def test_unknown_process_ownership_skips_all_pruning(self):
        for name in ("A", "B"):
            self.run_script(self.stream_tree(name), name)
        self.env["FAIL_LOOKUP"] = "1"
        result = self.run_script(self.stream_tree("C"), "C")
        self.assertIn("Skipping release pruning", result.stderr)
        self.env["FAIL_LOOKUP"] = ""
        self.fake_stream(self.tmp, self.tmp / "missing-exe")
        result = self.run_script(self.stream_tree("D"), "D")
        self.assertIn("Skipping release pruning", result.stderr)
        self.assertEqual(self.releases(), ["A", "B", "C", "D"])

    def test_old_releases_pruned_but_running_and_previous_kept(self):
        for i, name in enumerate(["r1", "r2", "r3", "r4"]):
            self.run_script(str(self.make_tree(self.tmp / f"in-{name}", hub=f"v{i}")), name)
        kept = sorted(p.name for p in (self.tmp / "releases").iterdir() if (p / ".release").exists())
        self.assertEqual(kept, ["r3", "r4"])
        self.assertIn("* r4", self.run_script("--list").stdout)


# ssh HOST COMMAND: the hub's shell runs COMMAND with the archive on stdin.
FAKE_SSH = """#!/bin/bash
if [[ "$1" == -t ]]; then shift; fi
exec bash -c "$2"
"""


class DeployToHubTest(unittest.TestCase):
    """scripts/deploy_to_hub.sh staging a monorepo subdirectory through a fake ssh."""

    def test_archive_is_built_from_the_repository_root(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        repo = tmp / "repo"
        project = repo / "group_07_project-main"
        script = project / "scripts" / "deploy_to_hub.sh"
        script.parent.mkdir(parents=True)
        shutil.copy(ROOT / "scripts" / "deploy_to_hub.sh", script)
        (project / "marker.txt").write_text("project file\n")
        home = tmp / "home"
        home.mkdir()
        fake_ssh = tmp / "ssh"
        fake_ssh.write_text(FAKE_SSH)
        fake_ssh.chmod(0o755)

        # Fixture repositories are independent of any outer one: without this the variables
        # the pre-commit hook exports (GIT_DIR, GIT_WORK_TREE, GIT_INDEX_FILE) redirect
        # every fixture command at the outer worktree.
        clean_env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}

        def git(*args):
            return subprocess.run(["git", "-C", str(repo), *args], check=True,
                                  capture_output=True, text=True, env=clean_env)

        subprocess.run(["git", "init", str(repo)], check=True, capture_output=True, text=True, env=clean_env)
        git("config", "user.email", "test@example.com")
        git("config", "user.name", "Test User")
        git("add", ".")
        git("commit", "--no-gpg-sign", "-m", "initial")

        env = dict(clean_env, HOME=str(home), SSH=str(fake_ssh))
        result = subprocess.run(["bash", str(script), "--stage-only", "user@example"], env=env,
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        sha = git("rev-parse", "--short=12", "HEAD").stdout.strip()
        incoming = home / "kvm-releases" / f"incoming-{sha}"
        self.assertEqual((incoming / "marker.txt").read_text(), "project file\n")
        self.assertEqual((incoming / "scripts" / "deploy_to_hub.sh").read_bytes(), script.read_bytes())


if __name__ == "__main__":
    unittest.main()
