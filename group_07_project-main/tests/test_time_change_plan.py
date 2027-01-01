import unittest

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "kvm-mcp"))

from time_change_plan import (  # noqa: E402
    LARGE_JUMP_SECONDS,
    preview_time_change,
    confirm_commit,
)

NOW = 1_700_000_000.0
CLOCK_ISO = "2023-11-14T22:13:20+00:00"  # exactly NOW


def state(**overrides):
    base = {
        "clock": {"present": True, "utc_instant": CLOCK_ISO,
                  "provenance": {"datetime": "Manager.DateTime"}},
        "ntp": {"present": True, "enabled": True, "server_count": 1},
        "restricted": {"ntp": {"servers": ["0.pool.ntp.org"]}},
        "observed_at": NOW - 60,
    }
    base.update(overrides)
    return base


def change(**overrides):
    base = {
        "fields": {"ntp_servers": ["time.example.com", "0.pool.ntp.org"]},
        "owner": "reviewer@example.com",
        "reviewed_at": NOW - 60,
    }
    base.update(overrides)
    return base


def accepted(result):
    assert result["decision"] == "accepted", result
    return result["preview"]


class PreviewRejectionTest(unittest.TestCase):
    def test_accepts_a_clean_ntp_server_change(self):
        preview = accepted(preview_time_change(state(), change(), NOW))
        self.assertEqual(preview["fields"], ["ntp_servers"])
        self.assertEqual(preview["warnings"], [])

    def test_stale_inventory_refuses(self):
        result = preview_time_change(state(observed_at=NOW - 400), change(), NOW)
        self.assertIn("inventory_stale", result["reasons"])

    def test_expired_review_refuses(self):
        result = preview_time_change(state(), change(reviewed_at=NOW - 1000), NOW)
        self.assertIn("review_expired", result["reasons"])

    def test_backward_review_clock_refuses(self):
        result = preview_time_change(state(), change(reviewed_at=NOW + 5), NOW)
        self.assertIn("clock_moved_backward", result["reasons"])

    def test_missing_owner_refuses(self):
        self.assertIn("missing_owner", preview_time_change(state(), change(owner=""), NOW)["reasons"])

    def test_unknown_field_refuses(self):
        result = preview_time_change(state(), change(fields={"bogus": 1}), NOW)
        self.assertIn("unknown_fields", result["reasons"])

    def test_manual_time_under_ntp_refuses_without_acknowledgement(self):
        result = preview_time_change(state(), change(fields={"datetime": "2023-11-14T22:30:00+00:00"}), NOW)
        self.assertIn("manual_time_under_ntp_not_acknowledged", result["reasons"])

    def test_manual_time_under_ntp_warns_when_acknowledged(self):
        c = change(fields={"datetime": "2023-11-14T22:30:00+00:00"}, acknowledge_ntp_override=True)
        preview = accepted(preview_time_change(state(), c, NOW))
        self.assertIn("ntp_will_override_manual_time", preview["warnings"])

    def test_backward_jump_refuses_without_acknowledgement(self):
        c = change(fields={"datetime": "2023-11-14T21:00:00+00:00", "ntp_enabled": False},
                   acknowledge_ntp_override=True)
        result = preview_time_change(state(), c, NOW)
        self.assertIn("backward_jump_not_acknowledged", result["reasons"])

    def test_backward_jump_warns_when_acknowledged(self):
        c = change(fields={"datetime": "2023-11-14T21:00:00+00:00", "ntp_enabled": False},
                   acknowledge_ntp_override=True, acknowledge_backward_jump=True)
        preview = accepted(preview_time_change(state(), c, NOW))
        self.assertIn("backward_jump_breaks_audit_ordering", preview["warnings"])
        self.assertLess(preview["clock_jump_seconds"], 0)

    def test_large_forward_jump_warns(self):
        future = "2023-11-15T00:00:00+00:00"  # ~1.7h ahead, past the one-hour bound
        self.assertGreater(1_700_004_000 - NOW, LARGE_JUMP_SECONDS - 1)
        c = change(fields={"datetime": future, "ntp_enabled": False}, acknowledge_ntp_override=True)
        preview = accepted(preview_time_change(state(), c, NOW))
        self.assertIn("large_jump_skews_session_expiry", preview["warnings"])

    def test_disabling_ntp_warns_free_running(self):
        c = change(fields={"ntp_enabled": False})
        preview = accepted(preview_time_change(state(), c, NOW))
        self.assertIn("clock_left_free_running", preview["warnings"])

    def test_no_change_refuses(self):
        c = change(fields={"ntp_servers": ["0.pool.ntp.org"]})
        self.assertIn("no_change", preview_time_change(state(), c, NOW)["reasons"])

    def test_invalid_server_refuses(self):
        c = change(fields={"ntp_servers": ["bad host name"]})
        self.assertIn("ntp_servers_invalid", preview_time_change(state(), c, NOW)["reasons"])

    def test_unparseable_datetime_refuses(self):
        c = change(fields={"datetime": "not-a-date"})
        self.assertIn("datetime_unparseable", preview_time_change(state(), c, NOW)["reasons"])

    def test_naive_datetime_refuses(self):
        c = change(fields={"datetime": "2023-11-14T22:30:00"})
        self.assertIn("datetime_lacks_offset", preview_time_change(state(), c, NOW)["reasons"])

    def test_backward_jump_gate_fires_with_real_inventory_schema(self):
        # Regression: the adapter must read utc_instant (the key clock_inventory
        # actually emits), or the backward-jump refusal is dead code.
        c = change(fields={"datetime": "2023-11-14T21:00:00+00:00", "ntp_enabled": False},
                   acknowledge_ntp_override=True)
        result = preview_time_change(state(), c, NOW)
        self.assertIn("backward_jump_not_acknowledged", result["reasons"])

    def test_unknown_current_servers_warn_and_count_as_change(self):
        no_detail = state(restricted=None)
        c = change(fields={"ntp_servers": ["0.pool.ntp.org"]})
        preview = accepted(preview_time_change(no_detail, c, NOW))
        self.assertIn("current_ntp_servers_unknown", preview["warnings"])

    def test_missing_inventory_refuses(self):
        result = preview_time_change({"observed_at": NOW - 10}, change(), NOW)
        self.assertIn("clock_not_inventoried", result["reasons"])
        self.assertIn("ntp_not_inventoried", result["reasons"])


class CommitReadbackTest(unittest.TestCase):
    def pending(self):
        return {"fields": {"ntp_servers": ["time.example.com"], "ntp_enabled": True}}

    def test_applied(self):
        observed = {"ntp_servers": ["time.example.com"], "ntp_enabled": True}
        self.assertEqual(confirm_commit(self.pending(), observed, NOW)["outcome"], "applied")

    def test_diverged_server_list(self):
        observed = {"ntp_servers": ["other.example.com"], "ntp_enabled": True}
        result = confirm_commit(self.pending(), observed, NOW)
        self.assertEqual(result["outcome"], "diverged")
        self.assertEqual(result["fields"], ["ntp_servers"])
        self.assertFalse(result["retry_allowed"])

    def test_diverged_server_list_is_order_insensitive(self):
        observed = {"ntp_servers": ["time.example.com"], "ntp_enabled": True}
        pending = {"fields": {"ntp_servers": ["time.example.com"]}}
        self.assertEqual(confirm_commit(pending, observed, NOW)["outcome"], "applied")

    def test_unanswered_never_licenses_retry(self):
        result = confirm_commit(self.pending(), {"ntp_enabled": True}, NOW)
        self.assertEqual(result["outcome"], "unanswered")
        self.assertFalse(result["retry_allowed"])
        self.assertFalse(result["rollback_allowed"])

    def test_malformed_input_unresolved(self):
        self.assertEqual(confirm_commit(None, {}, NOW)["outcome"], "unresolved")


if __name__ == "__main__":
    unittest.main()
