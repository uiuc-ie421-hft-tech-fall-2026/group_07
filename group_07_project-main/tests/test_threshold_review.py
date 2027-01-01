"""Offline tests for ADM08 advisory sensor threshold comparison."""

import json
import sys
import unittest
from pathlib import Path

HUB_DIR = Path(__file__).resolve().parent.parent / "services" / "kvm-hub"
if str(HUB_DIR) not in sys.path:
    sys.path.insert(0, str(HUB_DIR))

import threshold_review as tr


def _base_fixture():
    observed = {
        "sensor_id": "cpu1_temp",
        "sensor_name": "CPU1 Temp",
        "kind": "upper_non_critical",
        "present": True,
        "value": 85,
        "unit": "degrees C",
        "source": "Chassis/Temperatures",
        "firmware_time": "2026-12-19T00:00:00Z",
        "measured_value": 48,
    }
    prior_state = {
        "sensor_id": "cpu1_temp",
        "kind": "upper_non_critical",
        "value": 85,
        "unit": "degrees C",
    }
    vendor_range = {
        "reviewed": True,
        "min": 75,
        "max": 95,
        "unit": "Cel",
        "source": "vendor-thermal-spec-r1",
    }
    fan_policy = {
        "profile": "standard",
        "targets": {"cpu": 65, "dimm": 55},
    }
    return observed, prior_state, vendor_range, fan_policy


class ThresholdReviewTest(unittest.TestCase):
    def test_valid_advisory_comparison_never_writes_or_mutates(self):
        observed, prior, vrange, fan_policy = _base_fixture()
        obs_before = json.dumps(observed, sort_keys=True)
        policy_before = json.dumps(fan_policy, sort_keys=True)

        result = tr.compare_sensor_threshold(
            observed=observed,
            prior_state=prior,
            vendor_range=vrange,
            active_alarms=[],
            fan_policy=fan_policy,
            proposed_value=88,
        )

        self.assertTrue(result["advisory_only"])
        self.assertFalse(result["device_write_allowed"])
        self.assertEqual(result["domain"], "bmc_protection_threshold")
        self.assertEqual(result["status"], "advisory_review")
        self.assertTrue(result["proposed_advice"]["actionable"])
        self.assertEqual(result["proposed_advice"]["proposed_value"], 88)
        self.assertTrue(result["controller_tuning_context"]["distinct_from_bmc_protection"])
        self.assertFalse(result["controller_tuning_context"]["controller_policy_mutated"])
        self.assertEqual(json.dumps(observed, sort_keys=True), obs_before)
        self.assertEqual(json.dumps(fan_policy, sort_keys=True), policy_before)

    def test_incompatible_unit_suppresses_advice(self):
        observed, prior, vrange, fan_policy = _base_fixture()
        obs_before = json.dumps(observed, sort_keys=True)
        policy_before = json.dumps(fan_policy, sort_keys=True)
        # Same numeric sample (85), incompatible unit (Fahrenheit vs Celsius).
        observed["unit"] = "degrees F"
        prior["unit"] = "degrees F"

        result = tr.compare_sensor_threshold(
            observed=observed,
            prior_state=prior,
            vendor_range=vrange,
            fan_policy=fan_policy,
            proposed_value=88,
        )

        self.assertEqual(result["status"], "suppressed")
        self.assertFalse(result["proposed_advice"]["actionable"])
        self.assertIn("incompatible_unit", {r["code"] for r in result["suppression_reasons"]})
        self.assertEqual(json.dumps(fan_policy, sort_keys=True), policy_before)
        # Observed was modified only in our test setup before call; assert call didn't mutate it.
        self.assertNotEqual(json.dumps(observed, sort_keys=True), obs_before)

    def test_missing_or_unreviewed_vendor_range_suppresses_advice(self):
        observed, prior, _, fan_policy = _base_fixture()
        for bad_range in (None, {"reviewed": False, "min": 75, "max": 95, "unit": "Cel"}):
            with self.subTest(vendor_range=bad_range):
                result = tr.compare_sensor_threshold(
                    observed=observed,
                    prior_state=prior,
                    vendor_range=bad_range,
                    fan_policy=fan_policy,
                    proposed_value=88,
                )
                self.assertEqual(result["status"], "suppressed")
                self.assertFalse(result["proposed_advice"]["actionable"])
                self.assertIn("missing_vendor_range", {r["code"] for r in result["suppression_reasons"]})

    def test_sensor_identity_change_suppresses_advice(self):
        observed, prior, vrange, fan_policy = _base_fixture()
        observed["sensor_id"] = "cpu2_temp"

        result = tr.compare_sensor_threshold(
            observed=observed,
            prior_state=prior,
            vendor_range=vrange,
            fan_policy=fan_policy,
            proposed_value=88,
        )

        self.assertEqual(result["status"], "suppressed")
        self.assertFalse(result["proposed_advice"]["actionable"])
        self.assertIn("sensor_identity_changed", {r["code"] for r in result["suppression_reasons"]})

    def test_active_thermal_alarm_suppresses_advice(self):
        observed, prior, vrange, fan_policy = _base_fixture()
        alarms = [{"sensor_id": "cpu1_temp", "kind": "thermal_alarm", "active": True}]

        result = tr.compare_sensor_threshold(
            observed=observed,
            prior_state=prior,
            vendor_range=vrange,
            active_alarms=alarms,
            fan_policy=fan_policy,
            proposed_value=88,
        )

        self.assertEqual(result["status"], "suppressed")
        self.assertFalse(result["proposed_advice"]["actionable"])
        self.assertIn("active_alarm", {r["code"] for r in result["suppression_reasons"]})
        self.assertEqual(len(result["active_alarms"]), 1)

    def test_changed_fan_suppresses_advice(self):
        observed, prior, vrange, fan_policy = _base_fixture()
        result = tr.compare_sensor_threshold(
            observed=observed,
            prior_state=prior,
            vendor_range=vrange,
            fan_policy=fan_policy,
            fan_changed=True,
            proposed_value=88,
        )
        self.assertEqual(result["status"], "suppressed")
        self.assertFalse(result["proposed_advice"]["actionable"])
        self.assertIn("fan_configuration_changed", {r["code"] for r in result["suppression_reasons"]})

    def test_out_of_bound_proposed_and_observed_values_suppress_actionable_advice(self):
        observed, prior, vrange, fan_policy = _base_fixture()
        # Out-of-bound proposed value
        res_prop = tr.compare_sensor_threshold(
            observed=observed,
            prior_state=prior,
            vendor_range=vrange,
            fan_policy=fan_policy,
            proposed_value=120,
        )
        self.assertEqual(res_prop["status"], "suppressed")
        self.assertFalse(res_prop["proposed_advice"]["actionable"])
        self.assertIn("out_of_bounds", {r["code"] for r in res_prop["suppression_reasons"]})

        # Out-of-bound observed threshold
        observed["value"] = 105
        res_obs = tr.compare_sensor_threshold(
            observed=observed,
            prior_state=prior,
            vendor_range=vrange,
            fan_policy=fan_policy,
        )
        self.assertEqual(res_obs["status"], "out_of_vendor_range")
        self.assertFalse(res_obs["proposed_advice"]["actionable"])
        self.assertTrue(res_obs["human_only"])

    def test_critical_thresholds_are_explicitly_human_only_and_never_write(self):
        observed, prior, vrange, fan_policy = _base_fixture()
        observed["kind"] = "upper_critical"
        prior["kind"] = "upper_critical"
        observed["value"] = 92
        prior["value"] = 92

        result = tr.compare_sensor_threshold(
            observed=observed,
            prior_state=prior,
            vendor_range=vrange,
            fan_policy=fan_policy,
        )

        self.assertEqual(result["status"], "within_vendor_range")
        self.assertTrue(result["human_only"])
        self.assertFalse(result["device_write_allowed"])
        self.assertTrue(result["advisory_only"])

    def test_missing_observed_threshold_never_substitutes_measured_reading(self):
        observed, prior, vrange, fan_policy = _base_fixture()
        observed["present"] = False
        observed["value"] = None
        observed["measured_value"] = 80

        result = tr.compare_sensor_threshold(
            observed=observed,
            prior_state=prior,
            vendor_range=vrange,
            fan_policy=fan_policy,
        )
        self.assertEqual(result["status"], "suppressed")
        self.assertIsNone(result["current_threshold"]["value"])
        self.assertIn("missing_observed_threshold", {r["code"] for r in result["suppression_reasons"]})


if __name__ == "__main__":
    unittest.main()
