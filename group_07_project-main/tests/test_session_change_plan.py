"""Offline fixtures for the ADM06 session-timeout change plan."""

import unittest

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "kvm-mcp"))

import session_change_plan as plan  # noqa: E402

NOW = 1_000_000.0


def state(timeout=1800, sessions=(), observed_at=NOW - 60):
    return {"session": {"present": True, "web_timeout_seconds": timeout,
                        "source": "NetworkProtocol.SessionTimeout"},
            "observed_at": observed_at,
            "sessions": list(sessions)}


def viewer(age, label="viewer-1"):
    return {"kind": "viewer", "label": label, "age_seconds": age}


def change(timeout=900, reviewed_at=NOW - 30, acknowledge=None):
    result = {"timeout_seconds": timeout, "owner": "operator-1", "reviewed_at": reviewed_at}
    if acknowledge is not None:
        result["acknowledge_disruption"] = acknowledge
    return result


class PreviewTest(unittest.TestCase):
    def test_clean_lengthening_is_accepted(self):
        result = plan.preview_timeout_change(state(), change(timeout=3600), NOW)
        self.assertEqual(result["decision"], "accepted", result)
        preview = result["preview"]
        self.assertEqual(preview["direction"], "lengthen")
        self.assertEqual(preview["current_seconds"], 1800)
        self.assertEqual(preview["requested_seconds"], 3600)
        self.assertEqual(preview["inventory_source"], "NetworkProtocol.SessionTimeout")

    def test_shortening_below_session_age_requires_acknowledgement(self):
        st = state(sessions=[viewer(1200)])
        result = plan.preview_timeout_change(st, change(timeout=900), NOW)
        self.assertEqual(result["decision"], "refused")
        self.assertIn("disruption_not_acknowledged", result["reasons"])
        result = plan.preview_timeout_change(st, change(timeout=900, acknowledge=True), NOW)
        self.assertEqual(result["decision"], "accepted", result)
        interrupted = result["preview"]["interrupted_sessions"]
        self.assertEqual(len(interrupted), 1)
        self.assertEqual(interrupted[0]["kind"], "viewer")
        self.assertIn("sessions_older_than_timeout_will_be_cut", result["preview"]["warnings"])

    def test_unknown_session_age_is_uncertain_disruption(self):
        st = state(sessions=[{"kind": "serial", "label": "sol-1"}])
        result = plan.preview_timeout_change(st, change(timeout=900), NOW)
        self.assertEqual(result["decision"], "refused")
        self.assertIn("disruption_uncertain", result["reasons"])
        result = plan.preview_timeout_change(st, change(timeout=900, acknowledge=True), NOW)
        self.assertEqual(result["decision"], "accepted", result)
        self.assertIn("some_session_ages_are_unknown", result["preview"]["warnings"])

    def test_shortening_without_interrupted_sessions_needs_no_acknowledgement(self):
        st = state(sessions=[viewer(100)])
        result = plan.preview_timeout_change(st, change(timeout=900), NOW)
        self.assertEqual(result["decision"], "accepted", result)

    def test_stale_inventory_refuses(self):
        result = plan.preview_timeout_change(state(observed_at=NOW - 400), change(), NOW)
        self.assertEqual(result["decision"], "refused")
        self.assertIn("inventory_stale", result["reasons"])

    def test_future_inventory_refuses(self):
        result = plan.preview_timeout_change(state(observed_at=NOW + 10), change(), NOW)
        self.assertEqual(result["decision"], "refused")
        self.assertIn("inventory_in_future", result["reasons"])

    def test_expired_review_requires_renewal(self):
        result = plan.preview_timeout_change(state(), change(reviewed_at=NOW - 1000), NOW)
        self.assertEqual(result["decision"], "refused")
        self.assertIn("review_expired", result["reasons"])

    def test_backward_clock_requires_renewal(self):
        result = plan.preview_timeout_change(state(), change(reviewed_at=NOW + 5), NOW)
        self.assertEqual(result["decision"], "refused")
        self.assertIn("clock_moved_backward", result["reasons"])

    def test_out_of_range_and_missing_fields(self):
        for bad in (0, 10, 90000, "900", True, None):
            result = plan.preview_timeout_change(state(), change(timeout=bad), NOW)
            self.assertEqual(result["decision"], "refused", bad)
            self.assertIn("timeout_out_of_range", result["reasons"], bad)
        result = plan.preview_timeout_change(state(), {"timeout_seconds": 900, "reviewed_at": NOW}, NOW)
        self.assertIn("missing_owner", result["reasons"])

    def test_no_change_refuses(self):
        result = plan.preview_timeout_change(state(timeout=1800), change(timeout=1800), NOW)
        self.assertEqual(result["decision"], "refused")
        self.assertIn("no_change", result["reasons"])

    def test_missing_inventory_refuses(self):
        st = state()
        st["session"] = {"present": False}
        result = plan.preview_timeout_change(st, change(), NOW)
        self.assertEqual(result["decision"], "refused")
        self.assertIn("timeout_not_inventoried", result["reasons"])


class ConfirmTest(unittest.TestCase):
    def test_applied(self):
        outcome = plan.confirm_commit(change(), {"web_timeout_seconds": 900}, NOW)
        self.assertEqual(outcome["outcome"], "applied")
        self.assertFalse(outcome["retry_allowed"])

    def test_diverged_never_confirms_or_retries(self):
        outcome = plan.confirm_commit(change(), {"web_timeout_seconds": 1800}, NOW)
        self.assertEqual(outcome["outcome"], "diverged")
        self.assertEqual(outcome["observed_seconds"], 1800)
        self.assertFalse(outcome["retry_allowed"])
        self.assertFalse(outcome["rollback_allowed"])

    def test_unanswered_is_unresolved_not_failed_write(self):
        outcome = plan.confirm_commit(change(), {}, NOW)
        self.assertEqual(outcome["outcome"], "unanswered")
        self.assertFalse(outcome["retry_allowed"])


if __name__ == "__main__":
    unittest.main()


class ConfirmCommitHardeningTest(unittest.TestCase):
    def test_malformed_pending_is_unresolved_never_crashes(self):
        result = plan.confirm_commit({}, {"web_timeout_seconds": 300}, 1_000_000.0)
        self.assertEqual(result["outcome"], "unresolved")
