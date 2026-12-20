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
        self.assertEqual(set(parsed), {"load_state", "unit_file_state", "active_state", "sub_state",
                                       "result", "main_pid", "control_group"})
        self.assertNotIn(self.SENTINEL, json.dumps(parsed))

        poisoned_values = (
            f"LoadState=loaded\nUnitFileState=enabled\nActiveState=active\n"
            f"SubState=running-{self.SENTINEL}\nResult=success {self.SENTINEL}\n"
        )
        poisoned = startup_state_report.parse_systemctl_show(poisoned_values, "service")
        self.assertIsNone(poisoned["sub_state"])
        self.assertIsNone(poisoned["result"])
        self.assertNotIn(self.SENTINEL, json.dumps(poisoned))

    def test_process_membership_properties_validate_but_never_reach_the_output(self):
        text = self.systemctl_text(unit_file="enabled", active="active", sub="running")
        text += f"MainPID=4321\nControlGroup=/system.slice/kvm-bmc.service\n"
        parsed = startup_state_report.parse_systemctl_show(text, "service")
        self.assertEqual(parsed["main_pid"], 4321)
        self.assertEqual(parsed["control_group"], "/system.slice/kvm-bmc.service")
        formatted = startup_state_report.format_unit_record(parsed, {"optional": False}, "running_enabled")
        self.assertNotIn("main_pid", formatted)
        self.assertNotIn("control_group", formatted)

        # Shape-invalid values are dropped: whitespace, relative paths, dotdot components.
        for bad in (f"MainPID={self.SENTINEL}\n", "MainPID=12 34\n"):
            self.assertIsNone(startup_state_report.parse_systemctl_show(bad, "service")["main_pid"])
        for bad in ("ControlGroup=relative/no-root\n", "ControlGroup=/system.slice/../x.service\n",
                    "ControlGroup=/system.slice/has space\n"):
            self.assertIsNone(startup_state_report.parse_systemctl_show(bad, "service")["control_group"])
        # A shape-valid control group still never reaches the output even when an attacker
        # controls its text: format_unit_record strips the plumbing keys entirely.
        sneaky = startup_state_report.parse_systemctl_show(
            f"ControlGroup=/system.slice/{self.SENTINEL}.service\n", "service")
        self.assertIsNotNone(sneaky["control_group"])
        formatted = startup_state_report.format_unit_record(sneaky, {"optional": False}, "running_enabled")
        self.assertNotIn(self.SENTINEL, json.dumps(formatted))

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


class ReleaseResidencyTest(unittest.TestCase):
    """startup_state_report release residency: which release tree a running process still uses.

    Every fixture uses a fake proc root and a fake cgroup root; no test ever inspects the
    host's real processes.  Symlink targets are built from the realpath of the fake
    releases root because the report compares lexically the way the kernel resolves cwd.
    """

    SENTINEL = "S3cr3t-residency-token-7d31"

    def setUp(self):
        outer = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, outer, True)
        # The sentinel-named layout directory proves operational paths never reach the JSON.
        self.tmp = outer / f"private-{self.SENTINEL}-layout"
        self.tmp.mkdir()
        self.releases = self.tmp / "releases"
        self.releases.mkdir()
        for name in ("cur", "prev", "old"):
            tree = self.releases / name
            tree.mkdir()
            (tree / ".release").write_text(f"name={name}\nseq=1\ninstalled=2026-12-19T00:00:00+00:00\n")
        (self.releases / "previous").write_text(str(self.releases / "prev") + "\n")
        os.symlink(self.releases / "cur", self.tmp / "pikvm")
        system = self.cur / "system"
        system.mkdir()
        for name, text in {
            "kvm-web.service": "[Service]\nType=simple\n",
            "kvm-stream.service": "[Service]\nType=simple\n",
            "kvm-bmc.service": "[Service]\nType=simple\n",
            "kvm-usb.service": "[Service]\nType=oneshot\nRemainAfterExit=yes\n",
            "kvm-routine.service": "[Service]\nType=oneshot\n",
            "kvm-routine.timer": "[Timer]\nUnit=kvm-routine.service\n",
        }.items():
            (system / name).write_text(text)
        self.proc = self.tmp / "proc"
        self.proc.mkdir()
        self.cgroups = self.tmp / "cgroups"
        self.cgroups.mkdir()
        self.heartbeat = self.tmp / "last_frame"
        self.now = 1_700_000_000.0
        self.rroot = os.path.realpath(str(self.releases))

    @property
    def cur(self):
        return self.releases / "cur"

    def in_release(self, release, *parts):
        return str(os.path.join(self.rroot, release, *parts))

    def fake_cgroup(self, unit, pids):
        group = self.cgroups / "system.slice" / unit
        group.mkdir(parents=True, exist_ok=True)
        (group / "cgroup.procs").write_text("".join(f"{pid}\n" for pid in pids))
        return group

    def fake_proc(self, pid, cwd=None, exe=None):
        directory = self.proc / str(pid)
        directory.mkdir(parents=True, exist_ok=True)
        if cwd is not None:
            (directory / "cwd").symlink_to(str(cwd))
        if exe is not None:
            (directory / "exe").symlink_to(str(exe))
        return directory

    def service_text(self, unit, pid=None, active="active", sub="running",
                     unit_file="enabled", result="success", cgroup=True):
        lines = [
            "LoadState=loaded",
            f"UnitFileState={unit_file}",
            f"ActiveState={active}",
            f"SubState={sub}",
            f"Result={result}",
            f"ExecStart=/opt/example/run --token={self.SENTINEL}",
        ]
        if pid is not None:
            lines.append(f"MainPID={pid}")
        if cgroup:
            lines.append(f"ControlGroup=/system.slice/{unit}")
        return "\n".join(lines) + "\n"

    def timer_text(self, job):
        return (f"LoadState=loaded\nUnitFileState=enabled\nActiveState=active\nSubState=waiting\n"
                f"Result=success\nNextElapseUSecRealtime=0\nNextElapseUSecMonotonic=0\n"
                f"LastTriggerUSec=0\nUnit={job}\n")

    def not_found_text(self):
        return "LoadState=not-found\nUnitFileState=\nActiveState=inactive\nSubState=dead\nResult=\n"

    def collect_fixture(self, records, **overrides):
        def show(unit):
            return startup_state_report.CommandResult(0, records.get(unit, self.not_found_text()), "")
        options = dict(project_root=self.cur, pikvm_link=self.tmp / "pikvm",
                       releases_dir=self.releases, heartbeat_path=self.heartbeat,
                       show=show, now=self.now, proc_root=self.proc, cgroup_root=self.cgroups)
        options.update(overrides)
        return startup_state_report.collect(**options)

    def quiet_records(self):
        """Everything inactive except what a test explicitly makes run."""
        records = {}
        for unit in ("kvm-web.service", "kvm-stream.service", "kvm-bmc.service"):
            records[unit] = self.service_text(unit, active="inactive", sub="dead")
        records["kvm-usb.service"] = self.service_text(unit="kvm-usb.service", active="active",
                                                       sub="exited", cgroup=False)
        records["kvm-routine.service"] = self.service_text(unit="kvm-routine.service", active="inactive",
                                                           sub="dead", cgroup=False)
        records["kvm-routine.timer"] = self.timer_text("kvm-routine.service")
        return records

    def test_current_release_residency_is_clean_and_sanitized(self):
        records = self.quiet_records()
        records["kvm-web.service"] = self.service_text("kvm-web.service", pid=100)
        self.fake_cgroup("kvm-web.service", [100])
        self.fake_proc(100, cwd=self.in_release("cur"), exe=self.in_release("cur", "build", "kvm-web"))
        report = self.collect_fixture(records)
        residency = report["services"]["kvm-web.service"]["release_residency"]
        self.assertEqual(residency, {"state": "current_release", "releases": [], "kinds": [], "processes": 1})
        self.assertEqual(report["summary"]["stale_release_residents"], [])
        self.assertNotIn("kvm-web.service", report["summary"]["unverified_release_residents"])
        self.assertEqual(report["summary"]["collection_errors"], [])
        encoded = json.dumps(report)
        self.assertNotIn(self.SENTINEL, encoded)
        self.assertNotIn(str(self.tmp), encoded)
        self.assertNotIn("/proc", encoded)
        self.assertNotIn("system.slice", encoded)

    def test_previous_and_old_release_residency_are_distinguished(self):
        records = self.quiet_records()
        records["kvm-web.service"] = self.service_text("kvm-web.service", pid=100)
        records["kvm-stream.service"] = self.service_text("kvm-stream.service", pid=200)
        self.fake_cgroup("kvm-web.service", [100])
        self.fake_cgroup("kvm-stream.service", [200])
        self.fake_proc(100, cwd=self.in_release("prev"), exe="/usr/bin/python3")
        # Mixed references aggregate worst-first: exe in an old release outranks the
        # current-release cwd even though both belong to the same process.
        self.fake_proc(200, cwd=self.in_release("cur"), exe=self.in_release("old", "bin", "mediamtx"))
        report = self.collect_fixture(records)
        web = report["services"]["kvm-web.service"]["release_residency"]
        self.assertEqual(web["state"], "previous_release")
        self.assertEqual(web["releases"], ["prev"])
        self.assertEqual(web["kinds"], ["cwd"])
        stream = report["services"]["kvm-stream.service"]["release_residency"]
        self.assertEqual(stream["state"], "old_release")
        self.assertEqual(stream["releases"], ["old"])
        self.assertEqual(stream["kinds"], ["exe"])
        stale = report["summary"]["stale_release_residents"]
        self.assertIn("kvm-web.service", stale)
        self.assertIn("kvm-stream.service", stale)

    def test_missing_and_kernel_deleted_release_references_are_the_headline_case(self):
        records = self.quiet_records()
        records["kvm-stream.service"] = self.service_text("kvm-stream.service", pid=200)
        records["kvm-web.service"] = self.service_text("kvm-web.service", pid=100)
        self.fake_cgroup("kvm-stream.service", [200])
        self.fake_cgroup("kvm-web.service", [100])
        # The production observation: a working directory inside a release tree that no
        # longer exists on disk at all.
        self.fake_proc(200, cwd=self.in_release("gone-release", "scripts"),
                       exe=self.in_release("gone-release", "bin", "mediamtx"))
        # The kernel's own deleted marker is evidence even when the release directory
        # itself still exists: the exact backing file is gone.
        self.fake_proc(100, cwd=self.in_release("cur") + " (deleted)", exe="/usr/bin/python3")
        report = self.collect_fixture(records)
        stream = report["services"]["kvm-stream.service"]["release_residency"]
        self.assertEqual(stream["state"], "missing_release")
        self.assertEqual(stream["releases"], ["gone-release"])
        self.assertEqual(stream["kinds"], ["cwd", "exe"])
        web = report["services"]["kvm-web.service"]["release_residency"]
        self.assertEqual(web["state"], "missing_release")
        self.assertEqual(web["releases"], ["cur"])
        self.assertEqual(web["kinds"], ["cwd"])
        stale = report["summary"]["stale_release_residents"]
        self.assertIn("kvm-stream.service", stale)
        self.assertIn("kvm-web.service", stale)

    def test_multiple_workers_in_one_cgroup_aggregate_worst_first(self):
        records = self.quiet_records()
        records["kvm-stream.service"] = self.service_text("kvm-stream.service", pid=200)
        self.fake_cgroup("kvm-stream.service", [200, 201])
        self.fake_proc(200, cwd=self.in_release("cur"), exe="/bin/bash")
        # A helper process whose binary still comes from an old release makes the whole
        # service an old-release resident, exactly what activation pruning protects.
        self.fake_proc(201, cwd="/run/kvm", exe=self.in_release("old", "bin", "mediamtx"))
        report = self.collect_fixture(records)
        residency = report["services"]["kvm-stream.service"]["release_residency"]
        self.assertEqual(residency["state"], "old_release")
        self.assertEqual(residency["processes"], 2)
        self.assertEqual(residency["releases"], ["old"])

    def test_nested_cgroup_membership_is_enumerated_like_activation_does(self):
        records = self.quiet_records()
        records["kvm-stream.service"] = self.service_text("kvm-stream.service", pid=200)
        group = self.fake_cgroup("kvm-stream.service", [200])
        # systemd can place service helpers in a sub-cgroup; activation's membership walk
        # recurses, so the report does the same rather than certifying from the main pid.
        nested = group / "helper"
        nested.mkdir()
        (nested / "cgroup.procs").write_text("202\n")
        self.fake_proc(200, cwd=self.in_release("cur"), exe="/bin/bash")
        self.fake_proc(202, cwd=self.in_release("prev"), exe="/bin/bash")
        report = self.collect_fixture(records)
        residency = report["services"]["kvm-stream.service"]["release_residency"]
        self.assertEqual(residency["state"], "previous_release")
        self.assertEqual(residency["processes"], 2)
        self.assertEqual(residency["releases"], ["prev"])

    def test_malformed_cgroup_procs_fails_membership_rather_than_truncating(self):
        records = self.quiet_records()
        records["kvm-stream.service"] = self.service_text("kvm-stream.service", pid=200)
        group = self.fake_cgroup("kvm-stream.service", [200])
        # A line that is not a positive decimal pid means the membership snapshot cannot
        # be trusted complete; a clean main pid must not certify the service anyway.
        (group / "cgroup.procs").write_text(f"200\n0xnotapid{self.SENTINEL}\n")
        self.fake_proc(200, cwd=self.in_release("cur"), exe=self.in_release("cur", "bin", "mediamtx"))
        report = self.collect_fixture(records)
        residency = report["services"]["kvm-stream.service"]["release_residency"]
        self.assertEqual(residency["state"], "unknown")
        self.assertIn("kvm-stream.service", report["summary"]["unverified_release_residents"])
        self.assertNotIn(self.SENTINEL, json.dumps(report))

    def test_runtime_only_references_are_not_flagged(self):
        records = self.quiet_records()
        records["kvm-web.service"] = self.service_text("kvm-web.service", pid=100)
        self.fake_cgroup("kvm-web.service", [100])
        # A virtualenv interpreter and a runtime-directory cwd are ordinary operational
        # state outside release trees, not staleness evidence.
        self.fake_proc(100, cwd="/run/kvm", exe="/var/lib/kvm/hub-venv/bin/python3")
        report = self.collect_fixture(records)
        residency = report["services"]["kvm-web.service"]["release_residency"]
        self.assertEqual(residency["state"], "runtime_only")
        self.assertEqual(residency["releases"], [])
        self.assertEqual(report["summary"]["stale_release_residents"], [])
        self.assertNotIn("kvm-web.service", report["summary"]["unverified_release_residents"])

    def test_inactive_and_exited_units_have_no_running_process(self):
        report = self.collect_fixture(self.quiet_records())
        services = report["services"]
        self.assertEqual(services["kvm-web.service"]["release_residency"]["state"], "not_running")
        self.assertEqual(services["kvm-usb.service"]["release_residency"]["state"], "not_running")
        self.assertEqual(services["kvm-fancontrol.service"]["release_residency"]["state"], "not_running")
        self.assertEqual(report["summary"]["collection_errors"], [])
        self.assertEqual(report["summary"]["unverified_release_residents"], [])

    def test_exited_oneshot_lingering_helper_still_pins_its_release(self):
        records = self.quiet_records()
        # kvm-usb's oneshot exits, but a cgroup helper it spawned keeps running from the
        # tree it started in — the same membership evidence activation pruning protects.
        records["kvm-usb.service"] = self.service_text("kvm-usb.service", pid=None, active="active",
                                                       sub="exited", cgroup=True)
        self.fake_cgroup("kvm-usb.service", [501])
        self.fake_proc(501, cwd=self.in_release("old"), exe="/bin/bash")
        report = self.collect_fixture(records)
        residency = report["services"]["kvm-usb.service"]["release_residency"]
        self.assertEqual(residency["state"], "old_release")
        self.assertEqual(residency["releases"], ["old"])
        self.assertIn("kvm-usb.service", report["summary"]["stale_release_residents"])

    def test_unreadable_proc_links_and_missing_proc_root_are_unknown_never_clean(self):
        records = self.quiet_records()
        records["kvm-web.service"] = self.service_text("kvm-web.service", pid=100)
        self.fake_cgroup("kvm-web.service", [100])
        # The process exists but neither link can be read: visibility gap, not cleanliness.
        (self.proc / "100").mkdir()
        report = self.collect_fixture(records)
        residency = report["services"]["kvm-web.service"]["release_residency"]
        self.assertEqual(residency["state"], "unknown")
        self.assertIn("kvm-web.service", report["summary"]["unverified_release_residents"])
        errors = report["summary"]["collection_errors"]
        self.assertTrue(any(e["error"] == "reference_unreadable" and e.get("unit") == "kvm-web.service"
                            for e in errors), errors)

        # A missing proc root entirely is the same kind of gap, on every running unit.
        missing_proc = self.collect_fixture(records, proc_root=self.tmp / "no-such-proc")
        residency = missing_proc["services"]["kvm-web.service"]["release_residency"]
        self.assertEqual(residency["state"], "unknown")
        self.assertIn("kvm-web.service", missing_proc["summary"]["unverified_release_residents"])

    def test_unreadable_cgroup_is_incomplete_but_positive_findings_still_report(self):
        records = self.quiet_records()
        records["kvm-web.service"] = self.service_text("kvm-web.service", pid=100)
        records["kvm-stream.service"] = self.service_text("kvm-stream.service", pid=200)
        # No cgroup directories at all: helpers cannot be enumerated, so a clean main
        # process cannot certify the service; a positive missing-release find still stands.
        self.fake_proc(100, cwd=self.in_release("cur"), exe=self.in_release("cur", "build", "kvm-web"))
        self.fake_proc(200, cwd=self.in_release("gone-release"), exe="/bin/bash")
        report = self.collect_fixture(records)
        web = report["services"]["kvm-web.service"]["release_residency"]
        self.assertEqual(web["state"], "unknown")
        stream = report["services"]["kvm-stream.service"]["release_residency"]
        self.assertEqual(stream["state"], "missing_release")
        self.assertEqual(stream["releases"], ["gone-release"])
        errors = report["summary"]["collection_errors"]
        self.assertTrue(any(e["error"] == "membership_incomplete" and e.get("unit") == "kvm-web.service"
                            for e in errors), errors)
        self.assertIn("kvm-stream.service", report["summary"]["stale_release_residents"])
        self.assertNotIn("kvm-stream.service", report["summary"]["unverified_release_residents"])

    def test_missing_main_pid_and_control_group_properties_are_incomplete(self):
        records = self.quiet_records()
        # A running unit whose systemctl output carries no process membership at all.
        records["kvm-web.service"] = ("LoadState=loaded\nUnitFileState=enabled\nActiveState=active\n"
                                      "SubState=running\nResult=success\n")
        report = self.collect_fixture(records)
        residency = report["services"]["kvm-web.service"]["release_residency"]
        self.assertEqual(residency["state"], "unknown")
        self.assertEqual(residency["processes"], 0)
        self.assertIn("kvm-web.service", report["summary"]["unverified_release_residents"])
        # Nothing outside the fake roots was consulted: the fixture proc root stays empty.
        self.assertEqual([p.name for p in self.proc.iterdir()], [])

    def test_process_exit_race_is_benign_when_remaining_processes_are_current(self):
        records = self.quiet_records()
        records["kvm-stream.service"] = self.service_text("kvm-stream.service", pid=200)
        self.fake_cgroup("kvm-stream.service", [200, 299])
        self.fake_proc(200, cwd=self.in_release("cur"), exe=self.in_release("cur", "bin", "mediamtx"))
        # pid 299 exited between membership enumeration and inspection: no proc entry at
        # all.  It holds nothing anymore, so it is neither a finding nor an error.
        report = self.collect_fixture(records)
        residency = report["services"]["kvm-stream.service"]["release_residency"]
        self.assertEqual(residency["state"], "current_release")
        self.assertEqual(residency["processes"], 1)
        self.assertEqual(report["summary"]["collection_errors"], [])

    def test_optional_and_required_services_get_uniform_residency_vocabulary(self):
        records = self.quiet_records()
        # kvm-bmc is the inventory's optional service; kvm-web is required.  Running stale
        # is the same fact for both: optional only governs missing-unit severity.
        records["kvm-bmc.service"] = self.service_text("kvm-bmc.service", pid=300, unit_file="disabled")
        records["kvm-web.service"] = self.service_text("kvm-web.service", pid=100)
        self.fake_cgroup("kvm-bmc.service", [300])
        self.fake_cgroup("kvm-web.service", [100])
        self.fake_proc(300, cwd=self.in_release("gone-release"), exe="/usr/bin/python3")
        self.fake_proc(100, cwd=self.in_release("gone-release"), exe="/usr/bin/python3")
        report = self.collect_fixture(records)
        for unit in ("kvm-bmc.service", "kvm-web.service"):
            with self.subTest(unit=unit):
                self.assertEqual(report["services"][unit]["release_residency"]["state"], "missing_release")
        stale = report["summary"]["stale_release_residents"]
        self.assertIn("kvm-bmc.service", stale)
        self.assertIn("kvm-web.service", stale)
        # The stale-resident list is disjoint from restart_risks even though the optional
        # BMC sidecar is also active-but-disabled here.
        self.assertIn("kvm-bmc.service", report["summary"]["restart_risks"])
        self.assertNotIn("kvm-web.service", report["summary"]["restart_risks"])
        self.assertNotIn("kvm-bmc.service", report["summary"]["unverified_release_residents"])

    def test_timer_job_residency_is_reported_while_the_timer_itself_has_none(self):
        records = self.quiet_records()
        # A oneshot timer job caught mid-run still references whatever it started from.
        records["kvm-routine.service"] = self.service_text("kvm-routine.service", pid=400, cgroup=True)
        self.fake_cgroup("kvm-routine.service", [400])
        self.fake_proc(400, cwd=self.in_release("old"), exe="/usr/bin/python3")
        report = self.collect_fixture(records)
        timer = report["timers"]["kvm-routine.timer"]
        # The timer unit itself runs no process, so it carries no residency record at all.
        self.assertNotIn("release_residency", timer)
        job = timer["job"]["release_residency"]
        self.assertEqual(job["state"], "old_release")
        self.assertEqual(job["releases"], ["old"])
        self.assertIn("kvm-routine.service", report["summary"]["stale_release_residents"])

    def test_summary_propagates_stale_and_unverified_as_disjoint_sorted_lists(self):
        records = self.quiet_records()
        records["kvm-web.service"] = self.service_text("kvm-web.service", pid=100)
        records["kvm-stream.service"] = self.service_text("kvm-stream.service", pid=200)
        records["kvm-bmc.service"] = self.service_text("kvm-bmc.service", pid=300)
        self.fake_cgroup("kvm-web.service", [100])
        self.fake_cgroup("kvm-stream.service", [200])
        self.fake_proc(100, cwd=self.in_release("cur"), exe=self.in_release("cur", "build", "kvm-web"))
        self.fake_proc(200, cwd=self.in_release("prev"), exe="/bin/bash")
        # kvm-bmc has no cgroup directory: membership incomplete, so unverified.
        self.fake_proc(300, cwd=self.in_release("cur"), exe="/usr/bin/python3")
        report = self.collect_fixture(records)
        summary = report["summary"]
        self.assertEqual(summary["stale_release_residents"], ["kvm-stream.service"])
        self.assertEqual(summary["unverified_release_residents"], ["kvm-bmc.service"])
        self.assertNotIn("kvm-web.service", summary["stale_release_residents"])
        self.assertNotIn("kvm-web.service", summary["unverified_release_residents"])

    def test_reference_state_unit_edges(self):
        root = self.rroot
        ref = startup_state_report.reference_state
        self.assertEqual(ref("/elsewhere/entirely", root, "cur", "prev"), ("runtime", None))
        self.assertEqual(ref("relative/path", root, "cur", "prev"), ("unknown", None))
        self.assertEqual(ref("", root, "cur", "prev"), ("unknown", None))
        self.assertEqual(ref(None, root, "cur", "prev"), ("unknown", None))
        self.assertEqual(ref(root, root, "cur", "prev"), ("runtime", None))
        self.assertEqual(ref(self.in_release("cur", "x"), root, "cur", "prev"), ("current_release", "cur"))
        self.assertEqual(ref(self.in_release("prev"), root, "cur", "prev"), ("previous_release", "prev"))
        self.assertEqual(ref(self.in_release("old"), root, "cur", "prev"), ("old_release", "old"))
        self.assertEqual(ref(self.in_release("vanished"), root, "cur", "prev"), ("missing_release", "vanished"))
        self.assertEqual(ref(self.in_release("cur") + " (deleted)", root, "cur", "prev"),
                         ("missing_release", "cur"))
        # Without the installed release's name, existing trees cannot be told current from old.
        self.assertEqual(ref(self.in_release("cur"), root, None, "prev"), ("unknown", None))
        self.assertEqual(ref(self.in_release("prev"), root, None, "prev"), ("previous_release", "prev"))
        # A reference into the releases root that is not a release-shaped name pins nothing.
        self.assertEqual(ref(os.path.join(root, "not a release!"), root, "cur", "prev"), ("runtime", None))
        encoded = json.dumps(startup_state_report.reference_state(
            f"/home/operator/{self.SENTINEL}/checkout", root, "cur", "prev"))
        self.assertNotIn(self.SENTINEL, encoded)

    def test_cli_end_to_end_with_fake_proc_and_cgroup_roots_leaks_no_paths(self):
        records = self.quiet_records()
        records["kvm-stream.service"] = self.service_text("kvm-stream.service", pid=200)
        self.fake_cgroup("kvm-stream.service", [200])
        self.fake_proc(200, cwd=self.in_release("gone-release"), exe=self.in_release("gone-release", "bin", "m"))
        fake = self.tmp / "systemctl"
        fake.write_text(
            "#!/usr/bin/env python3\n"
            "import sys\n"
            f"records = {records!r}\n"
            f"not_found = {self.not_found_text()!r}\n"
            "sys.stdout.write(records.get(sys.argv[-1], not_found))\n"
        )
        fake.chmod(0o755)
        environment = dict(os.environ)
        environment["KVM_PROC_ROOT"] = str(self.proc)
        environment["KVM_CGROUP_ROOT"] = str(self.cgroups)
        result = subprocess.run(
            [sys.executable, str(STARTUP_SCRIPT),
             "--project-root", str(self.cur),
             "--pikvm-link", str(self.tmp / "pikvm"),
             "--releases-dir", str(self.releases),
             "--heartbeat-file", str(self.heartbeat),
             "--systemctl", str(fake)],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20, env=environment)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        report = json.loads(result.stdout)
        residency = report["services"]["kvm-stream.service"]["release_residency"]
        self.assertEqual(residency["state"], "missing_release")
        self.assertEqual(residency["releases"], ["gone-release"])
        self.assertIn("kvm-stream.service", report["summary"]["stale_release_residents"])
        combined = result.stdout + result.stderr
        self.assertNotIn(self.SENTINEL, combined)
        self.assertNotIn(str(self.tmp), combined)
        self.assertNotIn(str(self.proc), combined)
        self.assertNotIn("system.slice", combined)
        self.assertNotIn("/proc/", combined)


if __name__ == "__main__":
    unittest.main()
