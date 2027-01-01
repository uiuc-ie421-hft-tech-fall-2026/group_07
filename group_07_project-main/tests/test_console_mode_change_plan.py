import unittest

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "kvm-mcp"))

from console_mode_change_plan import (  # noqa: E402
    preview_console_mode_change,
    confirm_commit,
)

NOW = 1_700_000_000.0


def state(sessions=(), mouse="absolute", attach="auto_attach", **overrides):
    base = {
        "console": {"present": True, "mouse_mode": mouse, "attach_mode": attach},
        "sessions": list(sessions),
        "observed_at": NOW - 60,
    }
    base.update(overrides)
    return base


def change(**overrides):
    base = {
        "fields": {"mouse_mode": "relative"},
        "owner": "reviewer@example.com",
        "reviewed_at": NOW - 60,
    }
    base.update(overrides)
    return base


def accepted(result):
    assert result["decision"] == "accepted", result
    return result["preview"]


ACTIVE = {"kind": "kvm", "active": True}
INACTIVE = {"kind": "kvm", "active": False}
UNCERTAIN = {"kind": "kvm"}


class PreviewRejectionTest(unittest.TestCase):
    def test_accepts_idle_console_mouse_change(self):
        preview = accepted(preview_console_mode_change(state(), change(), NOW))
        self.assertEqual(preview["mouse_mode_requested"], "relative")
        self.assertEqual(preview["warnings"], [])

    def test_stale_inventory_refuses(self):
        result = preview_console_mode_change(state(observed_at=NOW - 400), change(), NOW)
        self.assertIn("inventory_stale", result["reasons"])

    def test_expired_review_refuses(self):
        result = preview_console_mode_change(state(), change(reviewed_at=NOW - 1000), NOW)
        self.assertIn("review_expired", result["reasons"])

    def test_backward_review_clock_refuses(self):
        result = preview_console_mode_change(state(), change(reviewed_at=NOW + 5), NOW)
        self.assertIn("clock_moved_backward", result["reasons"])

    def test_missing_owner_refuses(self):
        result = preview_console_mode_change(state(), change(owner=""), NOW)
        self.assertIn("missing_owner", result["reasons"])

    def test_unknown_mode_is_never_a_valid_target(self):
        result = preview_console_mode_change(state(), change(fields={"mouse_mode": "unknown"}), NOW)
        self.assertIn("mouse_mode_invalid", result["reasons"])

    def test_invented_mode_refuses(self):
        result = preview_console_mode_change(state(), change(fields={"mouse_mode": "telepathic"}), NOW)
        self.assertIn("mouse_mode_invalid", result["reasons"])

    def test_no_change_refuses(self):
        result = preview_console_mode_change(state(mouse="relative"), change(), NOW)
        self.assertIn("no_change", result["reasons"])

    def test_active_console_blocks_mouse_change_without_acknowledgement(self):
        result = preview_console_mode_change(state(sessions=[ACTIVE]), change(), NOW)
        self.assertIn("console_in_use_not_acknowledged", result["reasons"])

    def test_active_console_warns_when_acknowledged(self):
        c = change(acknowledge_disruption=True)
        preview = accepted(preview_console_mode_change(state(sessions=[ACTIVE]), c, NOW))
        self.assertIn("active_console_pointer_sync_will_break", preview["warnings"])
        self.assertEqual(preview["active_sessions"], 1)

    def test_inactive_sessions_do_not_block(self):
        preview = accepted(preview_console_mode_change(state(sessions=[INACTIVE]), change(), NOW))
        self.assertEqual(preview["active_sessions"], 0)

    def test_detach_with_active_console_requires_eject_acknowledgement(self):
        c = change(fields={"attach_mode": "detach"}, acknowledge_disruption=True)
        result = preview_console_mode_change(state(sessions=[ACTIVE]), c, NOW)
        self.assertIn("unintended_eject_not_acknowledged", result["reasons"])

    def test_detach_noop_does_not_require_eject_acknowledgement(self):
        # Regression: when the attach mode is already detach, re-requesting it
        # introduces no new eject risk — only the mouse change matters here.
        c = change(fields={"mouse_mode": "relative", "attach_mode": "detach"},
                   acknowledge_disruption=True)
        result = preview_console_mode_change(state(sessions=[ACTIVE], attach="detach"), c, NOW)
        self.assertEqual(result["decision"], "accepted", result)
        self.assertNotIn("active_sessions_risk_media_or_input_eject", result["preview"]["warnings"])

    def test_detach_warns_when_eject_acknowledged(self):
        c = change(fields={"attach_mode": "detach"}, acknowledge_disruption=True, acknowledge_eject=True)
        preview = accepted(preview_console_mode_change(state(sessions=[ACTIVE]), c, NOW))
        self.assertIn("active_sessions_risk_media_or_input_eject", preview["warnings"])

    def test_uncertain_session_state_refuses_without_acknowledgement(self):
        result = preview_console_mode_change(state(sessions=[UNCERTAIN]), change(), NOW)
        self.assertIn("session_state_uncertain", result["reasons"])

    def test_uncertain_session_state_warns_when_acknowledged(self):
        c = change(acknowledge_disruption=True)
        preview = accepted(preview_console_mode_change(state(sessions=[UNCERTAIN]), c, NOW))
        self.assertIn("some_session_states_are_unknown", preview["warnings"])

    def test_missing_console_inventory_refuses(self):
        result = preview_console_mode_change({"sessions": [], "observed_at": NOW - 10}, change(), NOW)
        self.assertIn("console_not_inventoried", result["reasons"])

    def test_unknown_current_mode_warns(self):
        preview = accepted(preview_console_mode_change(state(mouse="unknown"), change(), NOW))
        self.assertIn("current_mode_unknown_readback_uncertain", preview["warnings"])


class CommitReadbackTest(unittest.TestCase):
    def pending(self):
        return {"fields": {"mouse_mode": "relative", "attach_mode": "attach"}}

    def test_applied(self):
        observed = {"mouse_mode": "relative", "attach_mode": "attach"}
        self.assertEqual(confirm_commit(self.pending(), observed, NOW)["outcome"], "applied")

    def test_unknown_readback_is_diverged_never_applied(self):
        observed = {"mouse_mode": "unknown", "attach_mode": "attach"}
        result = confirm_commit(self.pending(), observed, NOW)
        self.assertEqual(result["outcome"], "diverged")
        self.assertEqual(result["fields"], ["mouse_mode"])

    def test_diverged_never_licenses_retry(self):
        observed = {"mouse_mode": "absolute", "attach_mode": "attach"}
        result = confirm_commit(self.pending(), observed, NOW)
        self.assertFalse(result["retry_allowed"])
        self.assertFalse(result["rollback_allowed"])

    def test_unanswered_field(self):
        result = confirm_commit(self.pending(), {"mouse_mode": "relative"}, NOW)
        self.assertEqual(result["outcome"], "unanswered")
        self.assertEqual(result["fields"], ["attach_mode"])

    def test_malformed_input_unresolved(self):
        self.assertEqual(confirm_commit(None, {}, NOW)["outcome"], "unresolved")


if __name__ == "__main__":
    unittest.main()
