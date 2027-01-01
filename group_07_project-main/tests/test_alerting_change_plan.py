import unittest

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "kvm-mcp"))

from alerting_change_plan import (  # noqa: E402
    preview_alerting_change,
    confirm_commit,
)

NOW = 1_700_000_000.0


def state(syslog_dests=("syslog.lab.example",), smtp_dests=("alerts@lab.example",),
          syslog_available=True, smtp_available=True, **overrides):
    base = {
        "syslog": {"available": syslog_available, "destinations": list(syslog_dests)},
        "smtp": {"available": smtp_available, "destinations": list(smtp_dests)},
        "observed_at": NOW - 60,
    }
    base.update(overrides)
    return base


def change(**overrides):
    base = {
        "edits": {"syslog": {"add": ["syslog2.lab.example"], "remove": []}},
        "owner": "reviewer@example.com",
        "reviewed_at": NOW - 60,
    }
    base.update(overrides)
    return base


def accepted(result):
    assert result["decision"] == "accepted", result
    return result["preview"]


class PreviewRejectionTest(unittest.TestCase):
    def test_accepts_a_clean_addition(self):
        preview = accepted(preview_alerting_change(state(), change(), NOW))
        self.assertEqual(preview["channels"]["syslog"]["resulting"],
                         ["syslog.lab.example", "syslog2.lab.example"])
        self.assertEqual(preview["warnings"], [])

    def test_stale_inventory_refuses(self):
        result = preview_alerting_change(state(observed_at=NOW - 400), change(), NOW)
        self.assertIn("inventory_stale", result["reasons"])

    def test_expired_review_refuses(self):
        result = preview_alerting_change(state(), change(reviewed_at=NOW - 1000), NOW)
        self.assertIn("review_expired", result["reasons"])

    def test_backward_review_clock_refuses(self):
        result = preview_alerting_change(state(), change(reviewed_at=NOW + 5), NOW)
        self.assertIn("clock_moved_backward", result["reasons"])

    def test_missing_owner_refuses(self):
        result = preview_alerting_change(state(), change(owner=""), NOW)
        self.assertIn("missing_owner", result["reasons"])

    def test_unavailable_service_refuses(self):
        result = preview_alerting_change(state(syslog_available=False), change(), NOW)
        self.assertIn("syslog_service_unavailable", result["reasons"])

    def test_unknown_service_availability_refuses(self):
        block = {"destinations": ["syslog.lab.example"]}
        result = preview_alerting_change(state(syslog=block), change(), NOW)
        self.assertIn("syslog_service_unavailable", result["reasons"])

    def test_unknown_destinations_refuse(self):
        block = {"available": True, "destinations": "not-a-list"}
        result = preview_alerting_change(state(syslog=block), change(), NOW)
        self.assertIn("syslog_destinations_unknown", result["reasons"])

    def test_removal_not_inventoried_refuses(self):
        c = change(edits={"syslog": {"add": [], "remove": ["ghost.lab.example"]}})
        result = preview_alerting_change(state(), c, NOW)
        self.assertIn("syslog_removal_not_inventoried", result["reasons"])

    def test_removing_everything_requires_silence_acknowledgement(self):
        c = change(edits={"syslog": {"add": [], "remove": ["syslog.lab.example"]}})
        result = preview_alerting_change(state(), c, NOW)
        self.assertIn("syslog_silence_not_acknowledged", result["reasons"])

    def test_removing_everything_warns_when_acknowledged(self):
        c = change(edits={"syslog": {"add": [], "remove": ["syslog.lab.example"]}},
                   acknowledge_silence=True)
        preview = accepted(preview_alerting_change(state(), c, NOW))
        self.assertIn("syslog_left_without_destinations", preview["warnings"])
        self.assertEqual(preview["channels"]["syslog"]["resulting"], [])

    def test_add_remove_overlap_refuses(self):
        c = change(edits={"syslog": {"add": ["x.lab.example"], "remove": ["x.lab.example"]}})
        result = preview_alerting_change(state(), c, NOW)
        self.assertIn("syslog_add_remove_overlap", result["reasons"])

    def test_duplicate_addition_is_no_change(self):
        c = change(edits={"syslog": {"add": ["syslog.lab.example"], "remove": []}})
        result = preview_alerting_change(state(), c, NOW)
        self.assertIn("no_change", result["reasons"])

    def test_empty_edit_is_no_change(self):
        c = change(edits={"syslog": {"add": [], "remove": []}})
        result = preview_alerting_change(state(), c, NOW)
        self.assertIn("no_change", result["reasons"])

    def test_invalid_destination_refuses(self):
        c = change(edits={"syslog": {"add": ["bad host"], "remove": []}})
        result = preview_alerting_change(state(), c, NOW)
        self.assertIn("syslog_edit_invalid", result["reasons"])

    def test_unknown_channel_refuses(self):
        c = change(edits={"pager": {"add": ["x"], "remove": []}})
        result = preview_alerting_change(state(), c, NOW)
        self.assertIn("unknown_channels", result["reasons"])

    def test_missing_channel_inventory_refuses(self):
        result = preview_alerting_change({"observed_at": NOW - 10}, change(), NOW)
        self.assertIn("syslog_not_inventoried", result["reasons"])
        self.assertIn("smtp_not_inventoried", result["reasons"])

    def test_multi_channel_edit_accepted(self):
        c = change(edits={"syslog": {"add": ["syslog2.lab.example"], "remove": []},
                          "smtp": {"add": [], "remove": ["alerts@lab.example"]}},
                   acknowledge_silence=True)
        preview = accepted(preview_alerting_change(state(), c, NOW))
        self.assertEqual(preview["channels"]["smtp"]["resulting"], [])
        self.assertIn("smtp_left_without_destinations", preview["warnings"])


class CommitReadbackTest(unittest.TestCase):
    def pending(self):
        return {"edits": {"syslog": {"add": ["syslog2.lab.example"], "remove": []},
                          "smtp": {"add": [], "remove": ["alerts@lab.example"]}},
                "expected": {"syslog": ["syslog.lab.example", "syslog2.lab.example"],
                             "smtp": []}}

    def test_applied(self):
        observed = {"syslog": {"destinations": ["syslog.lab.example", "syslog2.lab.example"]},
                    "smtp": {"destinations": []}}
        self.assertEqual(confirm_commit(self.pending(), observed, NOW)["outcome"], "applied")

    def test_partial_application_is_diverged_never_applied(self):
        observed = {"syslog": {"destinations": ["syslog.lab.example", "syslog2.lab.example"]},
                    "smtp": {"destinations": ["alerts@lab.example"]}}
        result = confirm_commit(self.pending(), observed, NOW)
        self.assertEqual(result["outcome"], "diverged")
        self.assertEqual(result["channels"], ["smtp"])
        self.assertFalse(result["retry_allowed"])

    def test_missing_addition_is_diverged(self):
        observed = {"syslog": {"destinations": ["syslog.lab.example"]},
                    "smtp": {"destinations": []}}
        result = confirm_commit(self.pending(), observed, NOW)
        self.assertEqual(result["outcome"], "diverged")
        self.assertEqual(result["channels"], ["syslog"])

    def test_unanswered_channel_never_licenses_retry(self):
        observed = {"syslog": {"destinations": ["syslog.lab.example", "syslog2.lab.example"]}}
        result = confirm_commit(self.pending(), observed, NOW)
        self.assertEqual(result["outcome"], "unanswered")
        self.assertEqual(result["channels"], ["smtp"])
        self.assertFalse(result["retry_allowed"])
        self.assertFalse(result["rollback_allowed"])

    def test_malformed_input_unresolved(self):
        self.assertEqual(confirm_commit(None, {}, NOW)["outcome"], "unresolved")

    def test_untouched_destination_loss_is_diverged_never_applied(self):
        # Regression: the readback must compare the full expected set — a BMC
        # that drops a destination the edit never named has diverged.
        pending = {"edits": {"syslog": {"add": [], "remove": ["a.lab.example"]}},
                   "expected": {"syslog": ["b.lab.example"]}}
        result = confirm_commit(pending, {"syslog": {"destinations": []}}, NOW)
        self.assertEqual(result["outcome"], "diverged")
        self.assertEqual(result["channels"], ["syslog"])

    def test_preview_pending_carries_expected_sets(self):
        c = change(edits={"syslog": {"add": ["syslog2.lab.example"], "remove": []}})
        result = preview_alerting_change(state(), c, NOW)
        self.assertEqual(result["decision"], "accepted", result)
        self.assertEqual(result["pending"]["expected"]["syslog"],
                         ["syslog.lab.example", "syslog2.lab.example"])


if __name__ == "__main__":
    unittest.main()
