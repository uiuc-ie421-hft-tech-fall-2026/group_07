"""Offline fixtures for the read-only IP access control inventory adapter."""

import unittest

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "kvm-mcp"))

import ip_access_inventory as inventory  # noqa: E402


ATEN_XML = """<?xml version="1.0"?>
<IPMI>
  <IP_ACCESS_CONTROL STATE="enable" DEFAULT_POLICY="ACCEPT">
    <FW_RULE PRIORITY="1" IP="10.1.102.101/255.255.255.255" POLICY="ACCEPT"/>
    <FW_RULE PRIORITY="2" IP="0.0.0.0/0.0.0.0" POLICY="DROP"/>
    <FW_RULE PRIORITY="3" IP="" POLICY=""/>
  </IP_ACCESS_CONTROL>
</IPMI>
"""

SMC_LIST = """ IP Access Control              |                   On
Rule No | IP Address/Mask                          | Policy
------- | ---------------                          | ------
      1 | 10.1.102.101/255.255.255.255             | Accept
      2 | 0.0.0.0/0.0.0.0                          | Drop
      3 |                                          |
      4 |                                          |
"""


class AtenXmlTest(unittest.TestCase):
    def test_parses_state_default_policy_and_rules(self):
        report = inventory.parse_aten_ip_access_ctrl(ATEN_XML)
        self.assertEqual(report["enabled"], True)
        self.assertEqual(report["default_policy"], "accept")
        self.assertEqual(len(report["rules"]), 2)
        self.assertEqual(report["rules"][0]["address"], "10.1.102.101/255.255.255.255")
        self.assertEqual(report["rules"][1]["policy"], "drop")
        self.assertEqual(report["source"], inventory.ATEN_SOURCE)

    def test_empty_rule_slots_are_absent_not_wildcards(self):
        report = inventory.parse_aten_ip_access_ctrl(ATEN_XML)
        addresses = [rule["address"] for rule in report["rules"]]
        self.assertNotIn("", addresses)
        self.assertEqual(len(addresses), 2)

    def test_disabled_state(self):
        report = inventory.parse_aten_ip_access_ctrl(ATEN_XML.replace('STATE="enable"', 'STATE="disable"'))
        self.assertEqual(report["enabled"], False)

    def test_malformed_xml_raises(self):
        with self.assertRaises(ValueError):
            inventory.parse_aten_ip_access_ctrl("<IPMI><IP_ACCESS_CONTROL")
        with self.assertRaises(ValueError):
            inventory.parse_aten_ip_access_ctrl("<IPMI><OTHER/></IPMI>")

    def test_unknown_policy_is_uncertainty_not_a_guess(self):
        xml = ATEN_XML.replace('POLICY="ACCEPT"/>\n    <FW_RULE PRIORITY="2"', 'POLICY="bogus"/>\n    <FW_RULE PRIORITY="2"', 1)
        report = inventory.parse_aten_ip_access_ctrl(xml)
        self.assertIsNone(report["rules"][0]["policy"])


class SmcListTest(unittest.TestCase):
    def test_parses_state_and_rule_rows(self):
        report = inventory.parse_smc_ipctrl_list(SMC_LIST)
        self.assertEqual(report["enabled"], True)
        self.assertEqual(len(report["rules"]), 2)
        self.assertEqual(report["rules"][0]["priority"], "1")
        self.assertEqual(report["rules"][1]["address"], "0.0.0.0/0.0.0.0")
        self.assertEqual(report["rules"][1]["policy"], "drop")
        self.assertEqual(report["source"], inventory.SMC_SOURCE)

    def test_off_state(self):
        report = inventory.parse_smc_ipctrl_list(SMC_LIST.replace("On", "Off", 1))
        self.assertEqual(report["enabled"], False)

    def test_empty_rows_stay_absent(self):
        report = inventory.parse_smc_ipctrl_list(SMC_LIST)
        self.assertEqual(len(report["rules"]), 2)

    def test_truncated_output_invents_nothing(self):
        truncated = SMC_LIST.splitlines()[0] + "\n"
        report = inventory.parse_smc_ipctrl_list(truncated)
        self.assertEqual(report["enabled"], True)
        self.assertEqual(report["rules"], [])

    def test_unrelated_output_raises(self):
        with self.assertRaises(ValueError):
            inventory.parse_smc_ipctrl_list("something else entirely")


class NormalizeTest(unittest.TestCase):
    def test_agreeing_sources_report(self):
        merged = inventory.normalize(inventory.parse_aten_ip_access_ctrl(ATEN_XML),
                                     inventory.parse_smc_ipctrl_list(SMC_LIST))
        self.assertEqual(merged["control"]["state"], "reported")
        self.assertEqual(merged["control"]["enabled"], True)
        self.assertEqual(merged["control"]["sources"], [inventory.ATEN_SOURCE, inventory.SMC_SOURCE])
        self.assertEqual(merged["rules"]["state"], "reported")
        self.assertEqual(merged["rules"]["count"], 2)
        self.assertEqual(merged["conflict_count"], 0)

    def test_scalar_conflict_is_never_arbitrated(self):
        aten = inventory.parse_aten_ip_access_ctrl(ATEN_XML)
        smc = inventory.parse_smc_ipctrl_list(SMC_LIST.replace("On", "Off", 1))
        merged = inventory.normalize(aten, smc)
        self.assertEqual(merged["control"]["state"], "conflict")
        self.assertIsNone(merged["control"]["enabled"])
        self.assertEqual(merged["conflict_count"], 1)
        self.assertEqual(merged["conflicts"][0]["field"], "control.enabled")
        self.assertEqual(len(merged["conflicts"][0]["observations"]), 2)

    def test_rule_table_conflict_keeps_no_rows(self):
        aten = inventory.parse_aten_ip_access_ctrl(ATEN_XML)
        different = SMC_LIST.replace("Drop", "Accept", 1)
        smc = inventory.parse_smc_ipctrl_list(different)
        merged = inventory.normalize(aten, smc)
        self.assertEqual(merged["rules"]["state"], "conflict")
        self.assertEqual(merged["rules"]["entries"], [])
        self.assertIsNone(merged["rules"]["count"])

    def test_one_silent_source_leaves_unknown_not_empty(self):
        merged = inventory.normalize(inventory.parse_aten_ip_access_ctrl(ATEN_XML))
        self.assertEqual(merged["control"]["state"], "reported")
        self.assertEqual(merged["control"]["sources"], [inventory.ATEN_SOURCE])
        merged = inventory.normalize()
        self.assertEqual(merged["control"]["state"], "unknown")
        self.assertEqual(merged["rules"]["state"], "unknown")

    def test_no_values_invented_in_output_shape(self):
        merged = inventory.normalize(inventory.parse_aten_ip_access_ctrl(ATEN_XML),
                                     inventory.parse_smc_ipctrl_list(SMC_LIST))
        text = repr(merged)
        self.assertNotIn("PASSWORD", text.upper().replace("IP_ACCESS", ""))
        self.assertNotIn("PRIVATE KEY", text)


if __name__ == "__main__":
    unittest.main()
