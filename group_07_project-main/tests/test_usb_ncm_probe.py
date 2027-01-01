"""Separate hub capability, target observations and redacted intake evidence."""

import gzip
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/probe_usb_ncm.py"
spec = importlib.util.spec_from_file_location("probe_usb_ncm", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class NcmProbeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.udc = root / "udc"
        self.functions = root / "functions"
        self.net = root / "net"
        self.config = root / "config.gz"
        for directory in (self.udc, self.functions, self.net):
            directory.mkdir()

    def report(self):
        return module.probe(self.udc, self.config, self.functions, self.net)

    def test_reports_built_in_support_without_claiming_enumeration(self):
        (self.udc / "controller0").mkdir()
        (self.functions / "hid.usb0").mkdir()
        with gzip.open(self.config, "wt") as stream:
            stream.write("CONFIG_USB_F_NCM=y\nCONFIG_USB_CONFIGFS_NCM=y\n")
        result = self.report()
        self.assertEqual(result["udc_controllers"], ["controller0"])
        self.assertEqual(result["kernel_ncm"], "built_in")
        self.assertFalse(result["ncm_function_present"])
        self.assertFalse(result["usb0_present"])
        self.assertEqual(result["target_enumeration"], "unverified")
        (self.functions / "ncm.usb0").mkdir()
        (self.net / "usb0").mkdir()
        self.assertTrue(self.report()["ncm_function_present"])
        self.assertTrue(self.report()["usb0_present"])
        self.assertEqual(self.report()["target_enumeration"], "unverified")

    def test_missing_config_is_unknown_and_disabled_config_is_unavailable(self):
        self.assertEqual(self.report()["kernel_ncm"], "unknown")
        with gzip.open(self.config, "wt") as stream:
            stream.write("# CONFIG_USB_CONFIGFS_NCM is not set\n")
        self.assertEqual(self.report()["kernel_ncm"], "unavailable")

    def add_device(self, host, device_name, interface_name=None, product="Composite KVM Device"):
        device = host / device_name
        device.mkdir(parents=True)
        for key, value in dict(idVendor="1d6b", idProduct="0104", manufacturer="PiKVM",
                               product=product, serial="fedcba98765432-v3").items():
            (device / key).write_text(value + "\n")
        interface = host / (interface_name or f"{device_name}:1.2")
        interface.mkdir()
        (interface / "bInterfaceClass").write_text("02")
        (interface / "bInterfaceSubClass").write_text("0d")
        return device, interface

    def bind(self, interface, driver_name, *netnames):
        driver = Path(self.temp.name) / driver_name
        driver.mkdir(exist_ok=True)
        (interface / "driver").symlink_to(driver)
        for name in netnames:
            (interface / "net" / name).mkdir(parents=True)

    def target_fixture(self):
        host = Path(self.temp.name) / "devices"
        host.mkdir()
        device, interface = self.add_device(host, "1-2.3")
        return host, device, interface

    def test_target_distinguishes_descriptor_from_bound_nic(self):
        host, _, interface = self.target_fixture()
        self.assertEqual(module.target_probe(host)["target_enumeration"], "descriptor_seen")
        self.bind(interface, "cdc_ncm")
        self.assertEqual(module.target_probe(host)["target_enumeration"], "descriptor_seen")
        (interface / "net/enx123").mkdir(parents=True)
        result = module.target_probe(host)
        self.assertEqual(result["interfaces"], [
            {"interface": interface.name, "usb_device": "1-2.3",
             "driver": "cdc_ncm", "net": ["enx123"]}])
        self.assertEqual(result["linux_driver"], "cdc_ncm")
        self.assertEqual(result["target_enumeration"], "linux_netdev")
        self.assertEqual(result["firmware_boot"], "unverified")
        for key in ("board", "firmware", "physical_port", "dhcp", "loader",
                    "alpine", "wired_fallback_excluded"):
            self.assertEqual(result[key], "unknown", key)

    def test_target_ignores_other_gadgets_and_non_ncm_interfaces(self):
        host, device, interface = self.target_fixture()
        (interface / "bInterfaceSubClass").write_text("06")
        self.assertEqual(module.target_probe(host)["target_enumeration"], "not_observed")
        (interface / "bInterfaceSubClass").write_text("0D")
        (device / "product").write_text("Another composite gadget")
        self.assertEqual(module.target_probe(host)["interfaces"], [])
        (device / "product").write_text("Composite KVM Device")
        (device / "serial").write_text("another-shared-gadget")
        self.assertEqual(module.target_probe(host)["interfaces"], [])
        self.assertEqual(module.target_probe(host / "missing")["target_enumeration"], "unknown")

    def test_target_identity_uses_the_kernel_sysfs_serial_attribute(self):
        host, device, _ = self.target_fixture()
        # The host-side USB sysfs ABI calls this string descriptor "serial". "serialnumber"
        # is the gadget-side configfs key, not a file a kernel creates under /sys/bus/usb/devices.
        (device / "serialnumber").unlink(missing_ok=True)
        (device / "serial").write_text("fedcba98765432-v3\n")
        self.assertEqual(module.target_probe(host)["target_enumeration"], "descriptor_seen")

        (device / "serial").write_text("another-shared-gadget\n")
        (device / "serialnumber").write_text("fedcba98765432-v3\n")
        self.assertEqual(module.target_probe(host)["interfaces"], [],
                         "the probe must not fall back to the gadget configfs key name")

    def test_sysfs_fixture_uses_only_abi_documented_identity_filenames(self):
        _, device, _ = self.target_fixture()
        self.assertTrue((device / "serial").is_file())
        self.assertFalse((device / "serialnumber").exists(),
                         "Linux exposes the USB serial string as serial, not serialnumber")

    def test_unplug_or_missing_driver_does_not_claim_a_bound_nic(self):
        host, device, interface = self.target_fixture()
        (interface / "net/usb0").mkdir(parents=True)
        (interface / "driver").symlink_to(host / "gone")
        self.assertEqual(module.target_probe(host)["target_enumeration"], "descriptor_seen")
        (device / "idVendor").unlink()
        self.assertEqual(module.target_probe(host)["interfaces"], [])

    def test_multiple_candidates_are_listed_and_unrelated_usb0_is_ignored(self):
        host = Path(self.temp.name) / "multi-devices"
        host.mkdir()
        _, first = self.add_device(host, "1-2.3")
        _, second = self.add_device(host, "1-2.4")
        self.bind(second, "cdc_ncm", "enxabc")
        other_device, other = self.add_device(
            host, "2-1", "2-1:1.0", product="Another composite gadget")
        self.assertEqual((other_device / "product").read_text().strip(),
                         "Another composite gadget")
        self.bind(other, "cdc_ncm", "usb0")

        result = module.target_probe(host)
        self.assertEqual([row["interface"] for row in result["interfaces"]],
                         [first.name, second.name])
        self.assertEqual([row["usb_device"] for row in result["interfaces"]], ["1-2.3", "1-2.4"])
        self.assertTrue(result["multiple_candidates"])
        self.assertEqual(result["linux_driver"], "cdc_ncm")
        self.assertEqual(result["target_enumeration"], "linux_netdev")
        self.assertNotIn("2-1:1.0", [row["interface"] for row in result["interfaces"]])

    def intake_fixture(self):
        record = module.intake_template()
        record["capture"].update({
            "status": "complete",
            "observed_at": "2026-12-19T12:30:00Z",
            "operator_ref": "operator-redacted",
            "evidence_ref": "private-evidence/fixture-capture",
        })
        record["board"].update({
            "alias": "fixture-board",
            "exact_model": "FixtureBoard FB-1",
            "revision": "rev-A",
            "firmware_version": "fw-test-1",
            "firmware_date": "2026-01-01",
            "boot_mode": "uefi",
        })
        record["physical"].update({
            "target_port": "rear USB port labeled fixture-A",
            "target_port_verified": "yes",
            "hub_port": "OTG port labeled fixture-hub",
            "cable_label": "fixture-cable-A",
            "gadget_profile": "netboot",
        })
        record["physical"]["gadget_composition"].update({
            "keyboard": "present",
            "mouse": "present",
            "mass_storage": "absent",
            "ncm": "present",
        })
        record["linux"]["usb_tree_match"].update({
            "status": "matched",
            "usb_device": "1-2.3",
            "interface": "1-2.3:1.2",
            "evidence_ref": "private-evidence/lsusb-tree",
        })
        record["linux"]["driver"].update({
            "status": "cdc_ncm",
            "name": "cdc_ncm",
            "netdev": "enx-fixture",
            "evidence_ref": "private-evidence/target-probe",
        })
        record["linux"]["dhcp"].update({
            "status": "usb",
            "detail": "lease arrived on the matching USB netdev",
            "evidence_ref": "private-evidence/linux-lease",
        })
        return record

    def test_template_is_valid_and_every_stage_is_explicitly_unknown(self):
        record = module.intake_template()
        self.assertEqual(module.validate_intake(record), [])
        assessment = module.assess_intake(record)
        self.assertEqual(assessment["capture"], "missing")
        self.assertEqual(assessment["outcome"], "missing_capture")
        self.assertFalse(assessment["matrix_ready"])
        self.assertEqual(set(assessment["matrix_statuses"].values()), {"unknown"})
        self.assertEqual(record["wired_fallback"]["excluded"], "unknown")
        self.assertEqual(record["firmware"]["loader"]["status"], "unknown")

    def test_linux_driver_match_without_firmware_evidence_is_linux_only(self):
        assessment = module.assess_intake(self.intake_fixture())
        self.assertEqual(assessment["errors"], [])
        self.assertTrue(assessment["matrix_ready"])
        self.assertEqual(assessment["stages"]["linux_driver"], "linux_netdev")
        self.assertEqual(assessment["stages"]["firmware_entry"], "unknown")
        self.assertEqual(assessment["matrix_statuses"]["linux_lease"], "usb")
        self.assertEqual(assessment["outcome"], "linux_only")

    def test_firmware_entry_without_lease_is_distinct_from_linux_only(self):
        record = self.intake_fixture()
        record["firmware"]["entry"].update({
            "status": "observed",
            "name": "fixture USB network boot entry",
            "evidence_ref": "private-evidence/firmware-menu",
        })
        assessment = module.assess_intake(record)
        self.assertEqual(assessment["stages"]["firmware_entry"], "observed")
        self.assertEqual(assessment["stages"]["firmware_dhcp"], "unknown")
        self.assertEqual(assessment["outcome"], "firmware_entry_without_lease")

    def test_firmware_negative_is_not_reported_as_unknown(self):
        record = self.intake_fixture()
        record["firmware"]["entry"]["status"] = "not_observed"
        assessment = module.assess_intake(record)
        self.assertEqual(assessment["matrix_statuses"]["firmware_entry"], "not_observed")
        self.assertEqual(assessment["outcome"], "firmware_negative")

    def test_boot_with_wired_fallback_possible_is_inconclusive(self):
        record = self.intake_fixture()
        record["firmware"]["entry"]["status"] = "observed"
        record["firmware"]["dhcp"]["status"] = "usb"
        record["firmware"]["loader"]["status"] = "fetched"
        record["firmware"]["alpine"]["status"] = "usb_network_continuity"
        record["wired_fallback"]["excluded"] = "no"
        assessment = module.assess_intake(record)
        self.assertEqual(assessment["matrix_statuses"]["alpine"], "usb_network_continuity")
        self.assertEqual(assessment["matrix_statuses"]["wired_fallback_excluded"], "no")
        self.assertEqual(assessment["outcome"], "inconclusive_wired_fallback")

    def test_excluded_wired_fallback_is_required_for_usb_boot_observation(self):
        record = self.intake_fixture()
        record["firmware"]["entry"]["status"] = "observed"
        record["firmware"]["dhcp"]["status"] = "usb"
        record["firmware"]["loader"]["status"] = "fetched"
        record["firmware"]["alpine"]["status"] = "usb_network_continuity"
        record["wired_fallback"]["excluded"] = "yes"
        assessment = module.assess_intake(record)
        self.assertEqual(assessment["outcome"], "alpine_usb_network_observed")

    def test_wrong_physical_device_does_not_count_toward_the_target_row(self):
        for mode in ("usb_tree", "port"):
            with self.subTest(mode=mode):
                record = self.intake_fixture()
                if mode == "usb_tree":
                    record["linux"]["usb_tree_match"]["status"] = "wrong_physical_device"
                else:
                    record["physical"]["target_port_verified"] = "no"
                assessment = module.assess_intake(record)
                self.assertEqual(assessment["identity"], "wrong_physical_device")
                self.assertEqual(assessment["outcome"], "wrong_physical_device")
                self.assertFalse(assessment["matrix_ready"])
                self.assertEqual(set(assessment["matrix_statuses"].values()), {"unknown"})

    def test_missing_capture_leaves_claimed_observations_out_of_the_matrix(self):
        record = self.intake_fixture()
        record["capture"]["status"] = "missing"
        assessment = module.assess_intake(record)
        self.assertEqual(assessment["stages"]["linux_driver"], "linux_netdev")
        self.assertEqual(assessment["outcome"], "missing_capture")
        self.assertFalse(assessment["matrix_ready"])
        self.assertEqual(set(assessment["matrix_statuses"].values()), {"unknown"})

    def test_redaction_rejects_network_identifiers_but_accepts_an_iso_timestamp(self):
        record = self.intake_fixture()
        self.assertEqual(module.validate_intake(record), [])
        record["notes"] = "lease source 192.0.2.10"
        errors = module.validate_intake(record)
        self.assertTrue(any("network identifier" in error for error in errors), errors)
        assessment = module.assess_intake(record)
        self.assertEqual(assessment["outcome"], "invalid_intake")
        self.assertFalse(assessment["matrix_ready"])

    def test_compressed_ipv6_forms_are_redacted(self):
        for token in ("::1", "::", "::ffff:c000:0280", "2001:db8::", "fe80::", "fe80::1%25eth0".split("%")[0]):
            record = self.intake_fixture()
            record["notes"] = f"lease source {token} end"
            errors = module.validate_intake(record)
            self.assertTrue(any("network identifier" in error for error in errors), (token, errors))

    def test_long_hex_run_after_compressed_ipv6_does_not_backtrack(self):
        import time
        record = self.intake_fixture()
        record["notes"] = "token fe80::" + "ab" * 40 + " end"
        start = time.monotonic()
        module.validate_intake(record)
        self.assertLess(time.monotonic() - start, 5)

    def test_observed_at_rejects_non_date_characters(self):
        record = self.intake_fixture()
        record["capture"]["observed_at"] = "2026-12-29T@FOOBAR;???"
        errors = module.validate_intake(record)
        self.assertTrue(any("observed_at" in error for error in errors), errors)
        for good in ("2026-12-19", "2026-12-19T12:30:00Z", "2026-12-19T12:30:00+00:00", "2026-12-19 12:30:00"):
            record["capture"]["observed_at"] = good
            self.assertEqual(module.validate_intake(record), [], good)

    def test_validate_intake_cli_returns_machine_readable_assessment(self):
        intake = Path(self.temp.name) / "intake.json"
        intake.write_text(json.dumps(self.intake_fixture()))
        output = io.StringIO()
        with mock.patch("sys.stdout", output):
            status = module.main(["--validate-intake", str(intake)])
        self.assertEqual(status, 0)
        payload = json.loads(output.getvalue())
        self.assertTrue(payload["valid"])
        self.assertEqual(payload["assessment"]["outcome"], "linux_only")

        output = io.StringIO()
        with mock.patch("sys.stdout", output):
            status = module.main(["--intake-template"])
        self.assertEqual(status, 0)
        template = json.loads(output.getvalue())
        self.assertEqual(template["schema"], module.SCHEMA_VERSION)
        self.assertEqual(template["capture"]["status"], "missing")


if __name__ == "__main__":
    unittest.main()
