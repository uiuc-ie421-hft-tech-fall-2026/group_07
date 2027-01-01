"""Offline Dynamic DNS inventory parser and PAR02 read-adapter tests."""

import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
SERVICE = ROOT / "services/kvm-mcp"
sys.path.insert(0, str(SERVICE))

import ddns_inventory  # noqa: E402


FIXTURES = Path(__file__).resolve().parent / "fixtures"
ATEN_XML = (FIXTURES / "aten_ddns_info.xml").read_text()
SMC_LIST = (FIXTURES / "smc_x10cfg_ddns_list.txt").read_text()


class DdnsInventoryParserTest(unittest.TestCase):
    def test_aten_ddns_info_selects_public_fields_and_never_copies_key_material(self):
        report = ddns_inventory.parse_aten_ddns_info(ATEN_XML)
        self.assertEqual(report, {
            "enabled": True,
            "server_ip": "192.0.2.53",
            "hostname": "bmc-example",
            "tsig_authentication": False,
            "source": "aten-web-ddns-info",
        })
        encoded = json.dumps(report)
        self.assertNotIn("PAR19_TSIG_KEY_SENTINEL", encoded)
        self.assertNotIn("PAR19_TSIG_PRIVATE_SENTINEL", encoded)

    def test_aten_nulls_empty_values_and_preserves_zero_zero_zero_zero(self):
        report = ddns_inventory.parse_aten_ddns_info(
            '<IPMI><DDNS enable="false" dns_server="null" hostname="null" enable_auth="true"/></IPMI>')
        self.assertFalse(report["enabled"])
        self.assertIsNone(report["server_ip"])
        self.assertIsNone(report["hostname"])
        self.assertTrue(report["tsig_authentication"])

        zero = ddns_inventory.parse_aten_ddns_info(ATEN_XML.replace('dns_server="192.0.2.53"', 'dns_server="0.0.0.0"'))
        self.assertEqual(zero["server_ip"], "0.0.0.0")

    def test_aten_malformed_or_absent_ddns_xml_is_rejected(self):
        with self.assertRaises(ValueError):
            ddns_inventory.parse_aten_ddns_info("<IPMI><DDNS>")
        with self.assertRaises(ValueError):
            ddns_inventory.parse_aten_ddns_info("<IPMI><CONFIG_INFO/></IPMI>")

    def test_smc_x10cfg_ddns_list_normalizes_states_without_guessing_missing_fields(self):
        report = ddns_inventory.parse_smc_ddns_list(SMC_LIST)
        self.assertEqual(report, {
            "enabled": True,
            "server_ip": "192.0.2.53",
            "hostname": "bmc-example",
            "tsig_authentication": False,
            "source": "smcipmitool-x10cfg-ddns-list",
        })

        partial = ddns_inventory.parse_smc_ddns_list(
            "Dynamic Update State : Disable\nDynamic DNS Server IP : 0.0.0.0\n")
        self.assertFalse(partial["enabled"])
        self.assertEqual(partial["server_ip"], "0.0.0.0")
        self.assertIsNone(partial["hostname"])
        self.assertIsNone(partial["tsig_authentication"])

    def test_smc_unrecognized_or_empty_output_is_rejected(self):
        with self.assertRaises(ValueError):
            ddns_inventory.parse_smc_ddns_list("unrelated command output\n")

    def test_matching_sources_merge_with_per_field_provenance(self):
        merged = ddns_inventory.normalize(
            ddns_inventory.parse_aten_ddns_info(ATEN_XML),
            ddns_inventory.parse_smc_ddns_list(SMC_LIST),
        )
        self.assertEqual(merged["update"], {
            "enabled": True,
            "state": "reported",
            "sources": ["aten-web-ddns-info", "smcipmitool-x10cfg-ddns-list"],
        })
        self.assertEqual(merged["dns_server"]["address"], "192.0.2.53")
        self.assertEqual(merged["hostname"]["value"], "bmc-example")
        self.assertFalse(merged["tsig"]["authentication_enabled"])
        self.assertEqual(merged["tsig"]["key_material_exposure"], "not published")
        self.assertEqual(merged["conflict_count"], 0)
        self.assertEqual(merged["conflicts"], [])
        self.assertEqual(merged["sources"], ["aten-web-ddns-info", "smcipmitool-x10cfg-ddns-list"])

    def test_conflicting_sources_are_reported_not_arbitrated(self):
        aten = ddns_inventory.parse_aten_ddns_info(ATEN_XML)
        smc = ddns_inventory.parse_smc_ddns_list(SMC_LIST.replace("State : Enable", "State : Disable"))
        merged = ddns_inventory.normalize(aten, smc)
        self.assertIsNone(merged["update"]["enabled"])
        self.assertEqual(merged["update"]["state"], "conflict")
        self.assertEqual(merged["conflict_count"], 1)
        self.assertEqual(merged["conflicts"][0]["field"], "update.enabled")
        self.assertEqual(merged["conflicts"][0]["observations"], [
            {"source": "aten-web-ddns-info", "value": True},
            {"source": "smcipmitool-x10cfg-ddns-list", "value": False},
        ])
        self.assertEqual(merged["dns_server"]["state"], "reported")

    def test_absent_optional_values_stay_null_and_empty_inventory_is_unknown_not_disabled(self):
        report = ddns_inventory.parse_aten_ddns_info(
            '<IPMI><DDNS enable="true" dns_server="" hostname="" enable_auth="maybe"/></IPMI>')
        merged = ddns_inventory.normalize(report)
        self.assertIsNone(merged["dns_server"]["address"])
        self.assertEqual(merged["dns_server"]["state"], "unknown")
        self.assertIsNone(merged["hostname"]["value"])
        self.assertIsNone(merged["tsig"]["authentication_enabled"])
        self.assertEqual(merged["tsig"]["state"], "unknown")

        empty = ddns_inventory.normalize()
        self.assertIsNone(empty["update"]["enabled"])
        self.assertEqual(empty["update"]["state"], "unknown")
        self.assertNotEqual(empty["update"]["enabled"], False)

    def test_no_write_or_key_upload_entry_point_exists(self):
        self.assertFalse(hasattr(ddns_inventory, "set_ddns"))
        self.assertFalse(hasattr(ddns_inventory, "upload_tsig_key"))
        self.assertFalse(hasattr(ddns_inventory, "save_ddns_config"))


class DdnsInventoryAdapterTest(unittest.TestCase):
    FIXTURE = ROOT / "tests/fixtures/read_adapter/x10-ddns-inventory.json"

    def fixture(self):
        return json.loads(self.FIXTURE.read_text())

    class Driver:
        def __init__(self, payload):
            self.payload = payload
            self.calls = 0

        def ddns_inventory(self):
            self.calls += 1
            return self.payload

    def test_x10_fixture_is_supported_exactly_allowlisted_and_secret_free(self):
        fixture = self.fixture()
        driver = self.Driver(fixture["raw"])
        result = ddns_inventory.read_ddns_inventory(
            driver, server=fixture["server"], driver_family=fixture["driver"], clock=lambda: 1700000000.25)
        output = result.as_dict()
        self.assertEqual(set(output), {"status", "operation", "provenance", "observed_at", "fields", "reason", "missing"})
        self.assertEqual(output["status"], "supported")
        self.assertEqual(output["operation"], "ddns_inventory")
        self.assertEqual(output["fields"], fixture["expected_fields"])
        self.assertEqual(output["observed_at"], 1700000000.25)
        encoded = json.dumps(output)
        self.assertNotIn("PAR19_TSIG_KEY_SENTINEL", encoded)
        self.assertNotIn("fixture-secret", encoded)
        self.assertEqual(driver.calls, 1)

    def test_policy_denial_and_capability_absence_are_classified_before_driver_invocation(self):
        fixture = self.fixture()
        driver = self.Driver(fixture["raw"])
        denied = ddns_inventory.read_ddns_inventory(
            driver, server=fixture["server"], driver_family=fixture["driver"], permitted=False,
            clock=lambda: 1700000000.25)
        self.assertEqual((denied.status, denied.reason), ("denied", "policy_denied"))
        absent = ddns_inventory.read_ddns_inventory(
            driver, server=fixture["server"], driver_family=fixture["driver"], supported=False,
            clock=lambda: 1700000000.25)
        self.assertEqual((absent.status, absent.reason), ("unsupported", "capability_absent"))
        self.assertEqual(driver.calls, 0)

    def test_missing_enablement_is_partial_and_wrong_field_shape_is_bounded(self):
        fixture = self.fixture()
        missing = json.loads(json.dumps(fixture["raw"]))
        missing["update"]["enabled"] = None
        result = ddns_inventory.adapt_ddns_inventory(
            lambda: missing, server=fixture["server"], driver=fixture["driver"], source="fixture",
            clock=lambda: 1700000000.25)
        self.assertEqual((result.status, result.reason), ("partial", "missing_fields"))
        self.assertEqual(result.missing, ("update.enabled",))

        malformed = json.loads(json.dumps(fixture["raw"]))
        malformed["update"]["enabled"] = {"unexpected": True}
        result = ddns_inventory.adapt_ddns_inventory(
            lambda: malformed, server=fixture["server"], driver=fixture["driver"], source="fixture",
            clock=lambda: 1700000000.25)
        self.assertEqual((result.status, result.reason), ("partial", "malformed_fields"))


if __name__ == "__main__":
    unittest.main()
