"""Offline tests for BMC alert destination and PEF edit previews (ADM05)."""

from copy import deepcopy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/kvm-mcp"))
sys.path.insert(0, str(ROOT / "services/kvm-hub"))

import alert_pef_plan  # noqa: E402


NOW = 1766232000.0


def _sample_snapshot():
    return {
        "inventory_source": "bmc-native",
        "delivery": "inventory-only",
        "hub_monitor_notifications": "separate",
        "destinations": [
            {
                "slot": 1,
                "channel": 1,
                "type": "pet_trap",
                "ip_address": "192.0.2.50",
                "enabled": True,
                "empty": False,
                "configured": True,
                "duplicate": False,
            },
            {
                "slot": 2,
                "channel": 1,
                "type": "pet_trap",
                "ip_address": "192.0.2.51",
                "enabled": False,
                "empty": False,
                "configured": True,
                "duplicate": False,
            },
            {
                "slot": 3,
                "channel": 1,
                "type": None,
                "ip_address": "0.0.0.0",
                "enabled": False,
                "empty": True,
                "configured": False,
                "duplicate": False,
            },
        ],
        "policies": [
            {
                "slot": 1,
                "policy_set": 1,
                "enabled": True,
                "rule": "always_send",
                "channel": 1,
                "destination_slot": 1,
                "destination_type": "pet_trap",
                "ip_address": "192.0.2.50",
                "duplicate": False,
            },
            {
                "slot": 2,
                "policy_set": 2,
                "enabled": False,
                "rule": "match_first",
                "channel": 1,
                "destination_slot": 2,
                "destination_type": "pet_trap",
                "ip_address": "192.0.2.51",
                "duplicate": False,
            },
        ],
        "filters": [
            {
                "slot": 1,
                "enabled": True,
                "sensor_type": "temperature",
                "event_severity": "critical",
                "actions": ["alert"],
                "policy_set": 1,
                "duplicate": False,
            }
        ],
    }


class DestinationPreviewTest(unittest.TestCase):
    def test_empty_vs_occupied_disabled_slot_distinction(self):
        snap = _sample_snapshot()
        original = deepcopy(snap)

        # Adding into empty slot 3 succeeds as reviewable
        ok = alert_pef_plan.preview_destination_edit(
            target_id="srv-x10-01",
            target_revision="rev-7",
            generation="supermicro_x10",
            actor="operator-alice",
            snapshot=snap,
            snapshot_observed_at=NOW - 10,
            operation="add",
            slot=3,
            proposed={
                "channel": 1,
                "type": "pet_trap",
                "ip_address": "192.0.2.52",
                "enabled": True,
                "severity": "warning",
                "gateway": "default",
            },
            now=NOW,
        )
        self.assertEqual(ok["status"], "reviewable", ok["reasons"])
        self.assertEqual(ok["envelope"]["slot_state_before"], "empty")
        self.assertFalse(ok["external_dispatch"])

        # Adding into occupied-but-disabled slot 2 is denied
        blocked = alert_pef_plan.preview_destination_edit(
            target_id="srv-x10-01",
            target_revision="rev-7",
            generation="supermicro_x10",
            actor="operator-alice",
            snapshot=snap,
            snapshot_observed_at=NOW - 10,
            operation="add",
            slot=2,
            proposed={
                "channel": 1,
                "type": "pet_trap",
                "ip_address": "192.0.2.52",
                "enabled": True,
            },
            now=NOW,
        )
        self.assertEqual(blocked["status"], "denied")
        self.assertIn("slot_already_occupied:occupied_disabled", blocked["reasons"])
        # Original snapshot is byte-for-byte unchanged
        self.assertEqual(snap, original)

    def test_deleting_referenced_destination_is_blocked_with_reference_count(self):
        snap = _sample_snapshot()
        res = alert_pef_plan.preview_destination_edit(
            target_id="srv-x10-01",
            target_revision="rev-7",
            generation="supermicro_x10",
            actor="operator-alice",
            snapshot=snap,
            snapshot_observed_at=NOW - 10,
            operation="delete",
            slot=1,
            now=NOW,
        )
        self.assertEqual(res["status"], "denied")
        self.assertEqual(res["envelope"]["reference_count"], 1)
        self.assertIn("dangling_policy_references:1", res["reasons"])

    def test_duplicate_slot_index_and_unknown_flags_rejected(self):
        snap = _sample_snapshot()
        snap["destinations"].append(deepcopy(snap["destinations"][0]))
        dup = alert_pef_plan.preview_destination_edit(
            target_id="srv-x10-01",
            target_revision="rev-7",
            generation="supermicro_x10",
            actor="operator-alice",
            snapshot=snap,
            snapshot_observed_at=NOW - 5,
            operation="change",
            slot=1,
            proposed={"ip_address": "192.0.2.60"},
            now=NOW,
        )
        self.assertEqual(dup["status"], "denied")
        self.assertTrue(any(r.startswith("duplicate_destination_slots:") for r in dup["reasons"]))

        clean = _sample_snapshot()
        bad_flags = alert_pef_plan.preview_destination_edit(
            target_id="srv-x9-01",
            target_revision="rev-2",
            generation="supermicro_x9",
            actor="operator-alice",
            snapshot=clean,
            snapshot_observed_at=NOW - 5,
            operation="add",
            slot=3,
            proposed={
                "channel": 1,
                "type": "snmp_v2c_trap",  # not valid on supermicro_x9
                "ip_address": "192.0.2.60",
                "unknown_flag": True,
            },
            now=NOW,
        )
        self.assertEqual(bad_flags["status"], "denied")
        self.assertIn("unknown_destination_type:snmp_v2c_trap", bad_flags["reasons"])
        self.assertIn("unknown_fields:unknown_flag", bad_flags["reasons"])

    def test_secret_fields_rejected_before_preview(self):
        with self.assertRaises(ValueError):
            alert_pef_plan.preview_destination_edit(
                target_id="srv-x10-01",
                target_revision="rev-7",
                generation="supermicro_x10",
                actor="operator-alice",
                snapshot=_sample_snapshot(),
                snapshot_observed_at=NOW - 5,
                operation="add",
                slot=3,
                proposed={"type": "pet_trap", "ip_address": "192.0.2.60", "snmp_community": "private"},
                now=NOW,
            )


class PolicyAndFilterPreviewTest(unittest.TestCase):
    def test_policy_to_disabled_or_empty_destination_is_blocked(self):
        snap = _sample_snapshot()
        to_empty = alert_pef_plan.preview_policy_edit(
            target_id="srv-x10-01",
            target_revision="rev-7",
            generation="supermicro_x10",
            actor="operator-alice",
            snapshot=snap,
            snapshot_observed_at=NOW - 5,
            operation="add",
            slot=3,
            proposed={"policy_set": 3, "enabled": True, "rule": "always_send", "destination_slot": 3},
            now=NOW,
        )
        self.assertEqual(to_empty["status"], "denied")
        self.assertIn("dangling_destination_reference:3", to_empty["reasons"])

        to_disabled = alert_pef_plan.preview_policy_edit(
            target_id="srv-x10-01",
            target_revision="rev-7",
            generation="supermicro_x10",
            actor="operator-alice",
            snapshot=snap,
            snapshot_observed_at=NOW - 5,
            operation="add",
            slot=3,
            proposed={"policy_set": 3, "enabled": True, "rule": "always_send", "destination_slot": 2},
            now=NOW,
        )
        self.assertEqual(to_disabled["status"], "denied")
        self.assertIn("destination_disabled:2", to_disabled["reasons"])

    def test_disruptive_and_unknown_filter_actions_are_rejected(self):
        snap = _sample_snapshot()
        for action in ("power_off", "reset", "power_cycle", "diagnostic_interrupt"):
            with self.subTest(action=action):
                res = alert_pef_plan.preview_filter_edit(
                    target_id="srv-x10-01",
                    target_revision="rev-7",
                    generation="supermicro_x10",
                    actor="operator-alice",
                    snapshot=snap,
                    snapshot_observed_at=NOW - 5,
                    operation="add",
                    slot=2,
                    proposed={
                        "enabled": True,
                        "sensor_type": "temperature",
                        "event_severity": "critical",
                        "actions": ["alert", action],
                        "policy_set": 1,
                    },
                    now=NOW,
                )
                self.assertEqual(res["status"], "denied")
                self.assertIn(f"disruptive_action_disabled:{action}", res["reasons"])

        unk = alert_pef_plan.preview_filter_edit(
            target_id="srv-x10-01",
            target_revision="rev-7",
            generation="supermicro_x10",
            actor="operator-alice",
            snapshot=snap,
            snapshot_observed_at=NOW - 5,
            operation="add",
            slot=2,
            proposed={
                "enabled": True,
                "actions": ["0x80_mystery_bit"],
                "policy_set": 99,
            },
            now=NOW,
        )
        self.assertEqual(unk["status"], "denied")
        self.assertIn("unknown_action_flag:0x80_mystery_bit", unk["reasons"])
        self.assertIn("dangling_policy_set_reference:99", unk["reasons"])

    def test_valid_filter_preview_and_sender_spy_stays_idle(self):
        sender_calls = []

        def fake_sender(*args, **kwargs):
            sender_calls.append((args, kwargs))

        snap = _sample_snapshot()
        preview = alert_pef_plan.preview_filter_edit(
            target_id="srv-x10-01",
            target_revision="rev-7",
            generation="supermicro_x10",
            actor="operator-alice",
            snapshot=snap,
            snapshot_observed_at=NOW - 5,
            operation="add",
            slot=2,
            proposed={
                "enabled": True,
                "sensor_type": "fan",
                "event_severity": "warning",
                "actions": ["alert"],
                "policy_set": 1,
            },
            now=NOW,
        )
        self.assertEqual(preview["status"], "reviewable", preview["reasons"])
        self.assertEqual(preview["hub_monitor_notifications"], "separate")
        self.assertFalse(preview["external_dispatch"])

        used = set()
        approval = alert_pef_plan.validate_preview_approval(
            preview,
            approver="operator-alice",
            confirmation_digest=preview["confirmation_digest"],
            now=NOW + 10,
            used_digests=used,
        )
        self.assertTrue(approval["approved"])
        self.assertFalse(approval["external_dispatch"])
        self.assertEqual(sender_calls, [])

        # Replayed approval is rejected
        replay = alert_pef_plan.validate_preview_approval(
            preview,
            approver="operator-alice",
            confirmation_digest=preview["confirmation_digest"],
            now=NOW + 11,
            used_digests=used,
        )
        self.assertFalse(replay["approved"])
        self.assertIn("replayed_approval", replay["reasons"])


if __name__ == "__main__":
    unittest.main()
