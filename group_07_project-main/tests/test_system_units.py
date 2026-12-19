"""Static checks on the systemd units in system/: what each sandbox lets the service reach."""
import os
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SYSTEM = ROOT / "system"


def unit_settings(path):
    """{key: [values]} from a unit file, every section together; later lines append."""
    settings = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith(("#", ";", "[")) or "=" not in line:
            continue
        key, value = line.split("=", 1)
        settings.setdefault(key.strip(), []).append(value.strip())
    return settings


def units(pattern="*.service"):
    found = sorted(SYSTEM.glob(pattern))
    assert found, f"no {pattern} in {SYSTEM}"
    return found


class ProtectHomeTest(unittest.TestCase):
    def test_units_that_run_from_the_install_link_can_read_home(self):
        # install.sh links /opt/pikvm to the checkout, which is often under /home (/home/pi/...).
        # ProtectHome=yes empties /home inside the unit, so that link points at nothing there.
        for path in units():
            settings = unit_settings(path)
            runs_from_link = any("/opt/pikvm" in v for key in ("ExecStart", "ExecStartPre", "ExecStartPost",
                                                                "ExecStopPost", "WorkingDirectory")
                                 for v in settings.get(key, []))
            if not runs_from_link:
                continue
            with self.subTest(unit=path.name):
                for value in settings.get("ProtectHome", []):
                    self.assertIn(value, ("read-only", "no", "false"),
                                  f"{path.name} hides /home from a service that may run from a checkout there")


class StartCommandTest(unittest.TestCase):
    def test_every_script_a_unit_runs_is_executable(self):
        # systemd runs the command itself, so a script without the executable bit fails the unit
        # (203/EXEC). A release activation sets the bit on scripts/*.sh; a checkout that install.sh
        # links to /opt/pikvm has only the bits the repository records.
        checked = 0
        for path in units():
            settings = unit_settings(path)
            for key in ("ExecStart", "ExecStartPre", "ExecStartPost", "ExecStopPost"):
                for value in settings.get(key, []):
                    command = (value.lstrip("-+!@:").split() or [""])[0]
                    if not command.startswith("/opt/pikvm/scripts/"):
                        continue
                    script = ROOT / command[len("/opt/pikvm/"):]
                    checked += 1
                    with self.subTest(unit=path.name, script=script.name):
                        self.assertTrue(script.is_file(), f"{path.name} runs {command}, which is not in the repository")
                        self.assertTrue(os.access(script, os.X_OK), f"{path.name} runs {command}, which is not executable")
        self.assertTrue(checked, "no unit runs a script from /opt/pikvm/scripts")


class RunFolderTest(unittest.TestCase):
    def test_every_run_folder_a_unit_writes_is_made_at_boot(self):
        # /run is emptied at boot, and a hub installed before a unit gained a /var/lib folder never ran
        # the install.sh line that makes it. A ReadWritePaths= folder that is missing fails the unit
        # (226/NAMESPACE), so tmpfiles.d, which every release activation applies, must declare it.
        declared = set()
        for conf in SYSTEM.glob("tmpfiles.d/*.conf"):
            for line in conf.read_text().splitlines():
                fields = line.split()
                if len(fields) >= 2 and fields[0] in ("d", "D"):
                    declared.add(fields[1].rstrip("/"))
        for path in units():
            settings = unit_settings(path)
            runtime = {"/run/" + name for value in settings.get("RuntimeDirectory", []) for name in value.split()}
            for value in settings.get("ReadWritePaths", []):
                for folder in value.split():
                    if not folder.startswith(("/run/", "/var/lib/")):
                        continue   # a "-" prefix already lets the unit start without it
                    with self.subTest(unit=path.name, folder=folder):
                        self.assertIn(folder.rstrip("/"), declared | runtime)


class RescueImporterSandboxTest(unittest.TestCase):
    # The importers parse files a rescued target wrote, as root, with the standard library only.
    REQUIRED = {"NoNewPrivileges": "yes", "PrivateNetwork": "yes", "PrivateTmp": "yes",
                "RestrictAddressFamilies": "AF_UNIX", "ProtectKernelTunables": "yes", "ProtectSystem": "strict"}

    def test_rescue_importers_are_sandboxed(self):
        for path in units("kvm-rescue-*.service"):
            settings = unit_settings(path)
            for key, value in self.REQUIRED.items():
                with self.subTest(unit=path.name, key=key):
                    self.assertEqual(settings.get(key, [None])[-1], value)

    def test_rescue_importers_use_no_network_or_subprocess(self):
        for path in units("kvm-rescue-*.service"):
            script = next(v for v in unit_settings(path)["ExecStart"]).split()[-1]
            source = (ROOT / script.removeprefix("/opt/pikvm/")).read_text()
            for module in ("socket", "subprocess", "urllib", "http", "ssl"):
                with self.subTest(script=script, module=module):
                    self.assertNotRegex(source, rf"(?m)^\s*(import|from)\s+{module}\b")


class RoutineSweepUnitTest(unittest.TestCase):
    # The agent's unattended routine check runs as root with the BMC passwords, so its sandbox lets it
    # write only its own state and the hub's audit log; it changes nothing on a BMC (routine.py).
    def test_the_sweep_is_a_sandboxed_oneshot_on_a_daily_timer(self):
        service = unit_settings(SYSTEM / "kvm-routine.service")
        self.assertEqual(service["Type"], ["oneshot"])
        self.assertTrue(service["ExecStart"][0].endswith("hub.py routine-sweep --trigger timer"))
        for key, value in {"NoNewPrivileges": "yes", "ProtectSystem": "strict", "PrivateTmp": "yes",
                           "CapabilityBoundingSet": ""}.items():
            with self.subTest(key=key):
                self.assertEqual(service.get(key, [None])[-1], value)
        self.assertEqual(service["ReadWritePaths"], ["/var/lib/kvm/agent /var/log/kvm"])
        timer = unit_settings(SYSTEM / "kvm-routine.timer")
        self.assertEqual(timer["Unit"], ["kvm-routine.service"])
        self.assertEqual(timer["Persistent"], ["true"])
        self.assertEqual(len(timer["OnCalendar"]), 1)


class BmcVideoUnitTest(unittest.TestCase):
    # The browser-facing bridge parses hostile BMC traffic, so it keeps DynamicUser and reads only
    # the BMC console configuration through the kvmconf group instead of static credentials.
    def test_the_video_bridge_has_live_config_access_without_credentials(self):
        service = unit_settings(SYSTEM / "kvm-bmc-video.service")
        self.assertNotIn("ConditionPathExists", service)
        self.assertNotIn("LoadCredential", service)
        self.assertEqual(service["SupplementaryGroups"], ["kvmconf"])
        for key, value in {"DynamicUser": "yes", "NoNewPrivileges": "yes", "PrivateTmp": "yes",
                           "ProtectHome": "read-only", "ProtectSystem": "strict",
                           "CapabilityBoundingSet": "",
                           "RestrictAddressFamilies": "AF_INET AF_INET6 AF_UNIX"}.items():
            with self.subTest(key=key):
                self.assertEqual(service.get(key, [None])[-1], value)


class UplinkUnitTest(unittest.TestCase):
    # kvm-uplink moves one route as root: it is off until configured, and holds only the network capabilities.
    def test_failover_is_opt_in_and_holds_only_network_capabilities(self):
        service = unit_settings(SYSTEM / "kvm-uplink.service")
        self.assertEqual(service["ConditionPathExists"], ["/etc/kvm/uplink.conf"])
        self.assertTrue(service["ExecStart"][0].endswith("scripts/uplink_failover.py run"))
        self.assertEqual(service["CapabilityBoundingSet"], ["CAP_NET_ADMIN CAP_NET_RAW"])
        self.assertEqual(service["ProtectSystem"], ["strict"])
        self.assertEqual(service["RuntimeDirectory"], ["kvm-uplink"])
        self.assertTrue((ROOT / "config" / "uplink.conf.example").is_file())


class ThermalCameraUnitTest(unittest.TestCase):
    # The thermal camera reads a USB camera and answers kvm-web on loopback; it never reaches a BMC or server.
    def test_the_camera_is_opt_in_loopback_only_and_reaches_only_video_devices(self):
        service = unit_settings(SYSTEM / "kvm-thermal-camera.service")
        self.assertEqual(service["ConditionPathExists"], ["/etc/kvm/thermal-camera.conf"])
        self.assertTrue(service["ExecStart"][0].endswith("services/kvm-thermal-camera/main.py "
                                                         "--config /etc/kvm/thermal-camera.conf"))
        for key, value in {"CapabilityBoundingSet": "", "NoNewPrivileges": "yes", "ProtectSystem": "strict",
                           "ProtectHome": "read-only", "PrivateTmp": "yes", "DevicePolicy": "closed",
                           "IPAddressDeny": "any", "IPAddressAllow": "localhost"}.items():
            with self.subTest(key=key):
                self.assertEqual(service.get(key, [None])[-1], value)
        self.assertEqual(service["DeviceAllow"], ["char-video4linux rw"])
        self.assertEqual(service["ReadWritePaths"], ["/var/lib/kvm/thermal-camera"])
        self.assertTrue((ROOT / "config" / "thermal-camera.conf.example").is_file())


if __name__ == "__main__":
    unittest.main()
