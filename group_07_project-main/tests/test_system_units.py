"""Static checks on the systemd units in system/: what each sandbox lets the service reach."""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SYSTEM = ROOT / "system"
STARTUP_SCRIPT = ROOT / "scripts" / "startup_state_report.py"
startup_spec = importlib.util.spec_from_file_location("startup_state_report", STARTUP_SCRIPT)
startup_state_report = importlib.util.module_from_spec(startup_spec)
startup_spec.loader.exec_module(startup_state_report)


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


class StartupStateReportTest(unittest.TestCase):
    """scripts/startup_state_report.py with injected systemctl output."""

    SENTINEL = "S3cr3t-startup-token-lowercase-9f8e"
    PRIVATE_LAYOUT = "private-layout-that-must-not-leak"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.releases = self.tmp / "releases"
        self.release = self.releases / "fixture-release"
        system = self.release / "system"
        system.mkdir(parents=True)
        for name, text in {
            "kvm-bmc.service": "[Service]\nType=simple\n",
            "kvm-monitor.service": "[Service]\nType=simple\n",
            "kvm-stream.service": "[Service]\nType=simple\n",
            "kvm-usb.service": "[Service]\nType=oneshot\nRemainAfterExit=yes\n",
            "kvm-storage.service": "[Service]\nType=oneshot\n",
            "kvm-routine.service": "[Service]\nType=oneshot\n",
            "kvm-storage.timer": "[Timer]\nUnit=kvm-storage.service\n",
            "kvm-routine.timer": "[Timer]\nUnit=kvm-routine.service\n",
        }.items():
            (system / name).write_text(text)
        (self.release / ".release").write_text(
            "name=fixture-release\n"
            "seq=7\n"
            "installed=2026-12-19T00:00:00+00:00\n"
            f"source=/home/operator/{self.SENTINEL}/checkout\n"
        )
        (self.releases / "previous").write_text(
            f"/opt/{self.PRIVATE_LAYOUT}/{self.SENTINEL}/previous-release\n")
        heartbeat_dir = self.tmp / f"heartbeat-{self.SENTINEL}"
        heartbeat_dir.mkdir()
        self.heartbeat = heartbeat_dir / "last_frame"
        self.now = 1_700_000_000.0

    def systemctl_text(self, *, load="loaded", unit_file="enabled", active="active",
                       sub="running", result="success", timer=False, unit="",
                       next_elapse=0, next_elapse_monotonic=0, last_trigger=0):
        lines = [
            f"LoadState={load}",
            f"UnitFileState={unit_file}",
            f"ActiveState={active}",
            f"SubState={sub}",
            f"Result={result}",
            f"Environment=PASSWORD={self.SENTINEL}",
            f"ExecStart=/opt/example/run --token={self.SENTINEL}",
            f"UntrackedField={self.SENTINEL}",
        ]
        if timer:
            lines.extend([
                f"NextElapseUSecRealtime={next_elapse}",
                f"NextElapseUSecMonotonic={next_elapse_monotonic}",
                f"LastTriggerUSec={last_trigger}",
                f"Unit={unit}",
            ])
        return "\n".join(lines) + "\n"

    def fixture_records(self):
        not_found = self.systemctl_text(load="not-found", unit_file="", active="inactive",
                                        sub="dead", result="")
        return {
            # A running BMC sidecar that would not come back by itself after a restart.
            "kvm-bmc.service": self.systemctl_text(unit_file="disabled", active="active", sub="running"),
            # oneshot + RemainAfterExit: active/exited/enabled is success, not a stuck service.
            "kvm-usb.service": self.systemctl_text(unit_file="enabled", active="active", sub="exited"),
            "kvm-monitor.service": self.systemctl_text(unit_file="disabled", active="inactive", sub="dead"),
            "kvm-stream.service": self.systemctl_text(unit_file="enabled", active="active", sub="running"),
            "kvm-fancontrol.service": not_found,
            "kvm-storage.timer": self.systemctl_text(
                timer=True, unit="kvm-storage.service", active="active", sub="waiting",
                next_elapse=0, next_elapse_monotonic="2min 3s", last_trigger=1_699_999_900_000_000),
            # A oneshot timer job is normally inactive between runs; its result is separate.
            "kvm-storage.service": self.systemctl_text(unit_file="disabled", active="inactive", sub="dead"),
            "kvm-routine.timer": self.systemctl_text(
                timer=True, unit="kvm-routine.service", active="failed", sub="failed", result="exit-code",
                next_elapse=0, last_trigger=1_699_999_800_000_000),
            "kvm-routine.service": self.systemctl_text(unit_file="disabled", active="failed",
                                                       sub="failed", result="exit-code"),
        }

    def fake_show(self, calls=None, records=None):
        records = self.fixture_records() if records is None else records

        def show(unit):
            if calls is not None:
                calls.append(unit)
            text = records.get(unit)
            if text is None:
                text = self.systemctl_text(load="not-found", unit_file="", active="inactive",
                                           sub="dead", result="")
            # systemctl diagnostics are untrusted and deliberately discarded by the report.
            return startup_state_report.CommandResult(0, text, f"systemctl says {self.SENTINEL}")

        return show

    def collect_fixture(self, **kwargs):
        options = dict(project_root=self.release, pikvm_link=self.release, releases_dir=self.releases,
                       heartbeat_path=self.heartbeat, show=self.fake_show(), now=self.now)
        options.update(kwargs)
        return startup_state_report.collect(**options)

    def test_systemctl_parser_uses_allowlisted_fields_and_closed_values(self):
        parsed = startup_state_report.parse_systemctl_show(
            self.systemctl_text(unit_file="disabled", active="active", sub="running"), "service")
        self.assertEqual(parsed["load_state"], "loaded")
        self.assertEqual(parsed["unit_file_state"], "disabled")
        self.assertEqual(parsed["active_state"], "active")
        self.assertEqual(parsed["sub_state"], "running")
        self.assertEqual(parsed["result"], "success")
        self.assertEqual(set(parsed), {"load_state", "unit_file_state", "active_state", "sub_state", "result"})
        self.assertNotIn(self.SENTINEL, json.dumps(parsed))

        poisoned_values = (
            f"LoadState=loaded\nUnitFileState=enabled\nActiveState=active\n"
            f"SubState=running-{self.SENTINEL}\nResult=success {self.SENTINEL}\n"
        )
        poisoned = startup_state_report.parse_systemctl_show(poisoned_values, "service")
        self.assertIsNone(poisoned["sub_state"])
        self.assertIsNone(poisoned["result"])
        self.assertNotIn(self.SENTINEL, json.dumps(poisoned))

    def test_systemctl_timer_timestamps_accept_numeric_unix_and_utc_text_forms(self):
        timer = startup_state_report.parse_systemctl_show(
            "LoadState=loaded\n"
            "UnitFileState=enabled\n"
            "ActiveState=active\n"
            "SubState=waiting\n"
            "Result=success\n"
            "NextElapseUSecRealtime=Tue 2023-11-14 22:13:20.123456 UTC\n"
            "NextElapseUSecMonotonic=1d 22min 31.000574s\n"
            "LastTriggerUSec=@1700000000.123\n"
            "Unit=kvm-storage.service\n",
            "timer")
        self.assertEqual(timer["next_elapse_usec_realtime"], 1_700_000_000_123_456)
        self.assertEqual(timer["next_elapse_usec_monotonic"], 87_751_000_574)
        self.assertEqual(timer["last_trigger_usec"], 1_700_000_000_123_000)
        self.assertEqual(timer["unit"], "kvm-storage.service")
        # systemctl versions that ignore --timestamp still print whole-second local-time
        # text; TZ=UTC in the query makes that text the UTC form accepted here.
        self.assertEqual(startup_state_report._usec_value("Sat 2026-12-19 16:27:55 UTC"),
                         1_797_697_675_000_000)
        self.assertIsNone(startup_state_report._usec_value("Sat 2026-12-19 16:27:55 CST"))

    def test_query_systemctl_retries_without_timestamp_on_old_systemd_and_drops_stderr(self):
        calls = []

        def fake_run(args, **_kwargs):
            calls.append(args)
            if "--timestamp=us+utc" in args:
                return subprocess.CompletedProcess(
                    args, 1, "", f"Unknown option --timestamp; diagnostic {self.SENTINEL}")
            return subprocess.CompletedProcess(args, 0, "LoadState=loaded\n", "")

        with mock.patch.object(startup_state_report.subprocess, "run", side_effect=fake_run):
            result = startup_state_report.query_systemctl("kvm-web.service", "systemctl")
        self.assertEqual(len(calls), 2)
        self.assertIn("--timestamp=us+utc", calls[0])
        self.assertNotIn("--timestamp=us+utc", calls[1])
        self.assertEqual(result.stdout, "LoadState=loaded\n")
        self.assertEqual(result.stderr, "")
        self.assertNotIn(self.SENTINEL, result.stderr)

    def test_fixture_report_distinguishes_startup_states_and_summarizes_risks(self):
        calls = []
        report = self.collect_fixture(show=self.fake_show(calls))
        services = report["services"]
        timers = report["timers"]

        self.assertEqual(services["kvm-bmc.service"]["classification"], "active_disabled")
        self.assertTrue(services["kvm-bmc.service"]["restart_risk"])
        self.assertEqual(services["kvm-usb.service"]["classification"], "exited_enabled")
        self.assertEqual(services["kvm-usb.service"]["health"], "ok")
        self.assertEqual(services["kvm-monitor.service"]["classification"], "optional_disabled")
        self.assertEqual(services["kvm-fancontrol.service"]["classification"], "missing_optional")
        self.assertEqual(services["kvm-stream.service"]["classification"], "running_without_heartbeat")

        storage_timer = timers["kvm-storage.timer"]
        self.assertEqual(storage_timer["classification"], "timer_waiting")
        self.assertEqual(storage_timer["job"]["classification"], "inactive_timer_job")
        self.assertEqual(storage_timer["unit"], "kvm-storage.service")
        self.assertEqual(storage_timer["next_elapse_usec_realtime"], 0)
        self.assertEqual(storage_timer["next_elapse_usec_monotonic"], 123_000_000)
        self.assertTrue(storage_timer["next_elapse_pending"])
        self.assertEqual(storage_timer["last_trigger_usec"], 1_699_999_900_000_000)
        self.assertEqual(timers["kvm-routine.timer"]["classification"], "timer_failed")
        self.assertEqual(timers["kvm-routine.timer"]["job"]["classification"], "failed_last_job")

        summary = report["summary"]
        self.assertEqual(summary["service_count"], 7)
        self.assertEqual(summary["timer_count"], 2)
        self.assertIn("kvm-bmc.service", summary["restart_risks"])
        self.assertIn("kvm-routine.timer", summary["failed_units"])
        self.assertIn("kvm-routine.service", summary["failed_units"])
        self.assertIn("kvm-fancontrol.service", summary["missing_optional_dependencies"])
        self.assertIn("kvm-monitor.service", summary["disabled_optional_units"])
        self.assertIn("kvm-storage.timer", calls)
        self.assertIn("kvm-storage.service", calls)
        self.assertNotIn(self.SENTINEL, json.dumps(report))

    def test_missing_web_is_core_failure_while_optional_fan_unit_is_not(self):
        for unit in ("kvm-web.service", "kvm-hub.service", "kvm-thermal-camera.service"):
            (self.release / "system" / unit).write_text("[Service]\nType=simple\n")
        records = self.fixture_records()
        records["kvm-web.service"] = self.systemctl_text(unit_file="enabled", active="active")
        records["kvm-hub.service"] = self.systemctl_text(unit_file="enabled", active="active")
        healthy = self.collect_fixture(show=self.fake_show(records=records))
        self.assertNotIn("kvm-web.service", healthy["summary"]["missing_required_units"])
        self.assertNotIn("kvm-hub.service", healthy["summary"]["missing_required_units"])
        self.assertIn("kvm-fancontrol.service", healthy["summary"]["missing_optional_dependencies"])
        self.assertIn("kvm-thermal-camera.service", healthy["summary"]["missing_optional_dependencies"])
        self.assertIn("kvm-bmc.service", healthy["summary"]["restart_risks"])

        del records["kvm-web.service"]
        missing_web = self.collect_fixture(show=self.fake_show(records=records))
        self.assertIn("kvm-web.service", missing_web["summary"]["missing_required_units"])
        self.assertIn("kvm-fancontrol.service", missing_web["summary"]["missing_optional_dependencies"])
        self.assertIn("kvm-thermal-camera.service", missing_web["summary"]["missing_optional_dependencies"])

    def test_stream_heartbeat_reports_missing_stale_and_fresh_without_contents(self):
        missing = self.collect_fixture()
        self.assertFalse(missing["heartbeat"]["present"])
        self.assertEqual(missing["services"]["kvm-stream.service"]["classification"],
                         "running_without_heartbeat")

        self.heartbeat.write_text(f"jpeg-looking bytes plus {self.SENTINEL}")
        old = self.now - 10
        os.utime(self.heartbeat, (old, old))
        stale = self.collect_fixture()
        self.assertTrue(stale["heartbeat"]["present"])
        self.assertFalse(stale["heartbeat"]["fresh"])
        self.assertGreaterEqual(stale["heartbeat"]["age_seconds"], 9.9)
        self.assertEqual(stale["heartbeat"]["max_age_seconds"], 2.5)
        self.assertEqual(stale["services"]["kvm-stream.service"]["classification"],
                         "running_with_stale_heartbeat")
        self.assertNotIn(self.SENTINEL, json.dumps(stale))

        os.utime(self.heartbeat, (self.now, self.now))
        fresh = self.collect_fixture()
        self.assertTrue(fresh["heartbeat"]["fresh"])
        self.assertEqual(fresh["services"]["kvm-stream.service"]["classification"],
                         "running_with_fresh_heartbeat")

    def test_release_metadata_is_limited_to_names_sequence_install_time_and_basenames(self):
        report = self.collect_fixture()
        release = report["release"]
        self.assertEqual(release, {
            "name": "fixture-release",
            "seq": 7,
            "installed": "2026-12-19T00:00:00+00:00",
            "current": "fixture-release",
            "previous": "previous-release",
        })
        encoded = json.dumps(report)
        self.assertNotIn("source", encoded)
        self.assertNotIn(self.PRIVATE_LAYOUT, encoded)
        self.assertNotIn(self.SENTINEL, encoded)

    def test_systemctl_failures_become_collection_errors_without_stderr(self):
        def failing_show(_unit):
            return startup_state_report.CommandResult(1, "", f"systemctl stderr {self.SENTINEL}")

        report = self.collect_fixture(show=failing_show)
        errors = report["summary"]["collection_errors"]
        self.assertTrue(errors)
        self.assertTrue(all(error["error"] == "systemctl_show_failed" for error in errors))
        self.assertEqual(report["services"]["kvm-bmc.service"]["classification"], "state_unknown")
        self.assertEqual(report["summary"]["status"], "unknown")
        self.assertNotIn(self.SENTINEL, json.dumps(report))

    def test_cli_outputs_only_sanitized_json_when_systemctl_and_paths_contain_sentinels(self):
        records = self.fixture_records()
        not_found = self.systemctl_text(load="not-found", unit_file="", active="inactive",
                                        sub="dead", result="")
        fake = self.tmp / "systemctl"
        fake.write_text(
            "#!/usr/bin/env python3\n"
            "import sys\n"
            f"records = {records!r}\n"
            f"not_found = {not_found!r}\n"
            f"sys.stderr.write('fake systemctl {self.SENTINEL}\\n')\n"
            "sys.stdout.write(records.get(sys.argv[-1], not_found))\n"
        )
        fake.chmod(0o755)
        result = subprocess.run(
            [sys.executable, str(STARTUP_SCRIPT),
             "--project-root", str(self.release),
             "--pikvm-link", str(self.release),
             "--releases-dir", str(self.releases),
             "--heartbeat-file", str(self.heartbeat),
             "--systemctl", str(fake)],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        report = json.loads(result.stdout)
        self.assertEqual(report["schema"], 1)
        self.assertEqual(report["services"]["kvm-bmc.service"]["classification"], "active_disabled")
        combined = result.stdout + result.stderr
        self.assertNotIn(self.SENTINEL, combined)
        self.assertNotIn(str(self.heartbeat), combined)
        self.assertNotIn(str(fake), combined)

    def test_unit_names_are_strictly_limited_before_querying(self):
        for valid in ("kvm-web.service", "kvm-storage.timer", "kvm-instance@x9.service"):
            with self.subTest(valid=valid):
                self.assertTrue(startup_state_report.valid_unit_name(valid))
        for invalid in ("", "../kvm-web.service", "kvm web.service", "kvm-web.service\x00",
                        "kvm-web.service\nLoadState=loaded", "kvm-web"):
            with self.subTest(invalid=invalid):
                self.assertFalse(startup_state_report.valid_unit_name(invalid))


if __name__ == "__main__":
    unittest.main()
