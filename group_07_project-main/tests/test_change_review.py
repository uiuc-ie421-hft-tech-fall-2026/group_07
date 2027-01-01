"""ADM01: the offline change-review contract validates typed envelopes and
binds confirmations to their exact content. No execution transport exists:
the best possible outcome anywhere in this module is a preview or an
acknowledgement."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "services" / "kvm-hub"))

import change_review

NOW = 1_700_000_000


def envelope(**overrides):
    base = {
        "operation": "identify_led",
        "actor": {"name": "operator-a", "role": "operator"},
        "target": {"machine": "server-a", "revision": "inv-2026-12-19T00:00:00Z"},
        "current": {"identify": "off"},
        "requested": {"duration_seconds": 10},
        "evidence": ["inventory:server-a:identify-capable"],
        "expires_at": NOW + 600,
        "audit": "audit-0001",
        "recovery": "identify blinking expires on its own within duration_seconds",
    }
    base.update(overrides)
    return base


def confirmation(env, **overrides):
    base = {
        "actor": dict(env["actor"]),
        "digest": change_review.envelope_digest(env),
        "approve": True,
        "at": NOW,
    }
    base.update(overrides)
    return base


class PreviewValidationTest(unittest.TestCase):

    def test_complete_envelope_is_reviewable_and_nothing_more(self):
        result = change_review.validate_preview(envelope(), NOW)
        self.assertEqual(result["decision"], "reviewable")
        self.assertNotIn("execute", change_review.validate_preview.__doc__.split("executable")[0][-40:])

    def test_unspecified_arguments_are_denied(self):
        result = change_review.validate_preview(envelope(requested={"duration_seconds": 10, "force": True}), NOW)
        self.assertEqual(result["decision"], "denied")
        self.assertIn("unspecified_arguments:force", result["reasons"])

    def test_out_of_range_field_is_denied(self):
        result = change_review.validate_preview(envelope(requested={"duration_seconds": 30}), NOW)
        self.assertEqual(result["decision"], "denied")
        self.assertIn("invalid_field:duration_seconds", result["reasons"])

    def test_unknown_operation_is_denied(self):
        self.assertEqual(change_review.validate_preview(envelope(operation="power_off"), NOW)["decision"], "denied")

    def test_missing_recovery_path_is_denied_for_writes(self):
        env = envelope()
        del env["recovery"]
        result = change_review.validate_preview(env, NOW)
        self.assertEqual(result["decision"], "denied")
        self.assertIn("missing_recovery_path", result["reasons"])

    def test_ambiguous_timeout_is_denied(self):
        env = envelope()
        del env["expires_at"]
        self.assertEqual(change_review.validate_preview(env, NOW)["decision"], "denied")
        result = change_review.validate_preview(envelope(expires_at="soon"), NOW)
        self.assertIn("ambiguous_timeout", result["reasons"])

    def test_already_expired_and_unbounded_expiry_are_denied(self):
        self.assertIn("already_expired",
                      change_review.validate_preview(envelope(expires_at=NOW - 1), NOW)["reasons"])
        self.assertIn("expiry_beyond_bound",
                      change_review.validate_preview(envelope(expires_at=NOW + 7200), NOW)["reasons"])

    def test_missing_evidence_or_current_state_needs_reconciliation(self):
        result = change_review.validate_preview(envelope(evidence=[]), NOW)
        self.assertEqual(result["decision"], "needs-reconciliation")
        self.assertIn("evidence_missing", result["reasons"])
        env = envelope()
        del env["current"]
        result = change_review.validate_preview(env, NOW)
        self.assertEqual(result["decision"], "needs-reconciliation")
        self.assertIn("current_state_unrecorded", result["reasons"])

    def test_stale_state_marker_means_reconciliation_not_denial(self):
        env = envelope(current={})
        self.assertEqual(change_review.validate_preview(env, NOW)["decision"], "needs-reconciliation")

    def test_write_with_no_requested_change_is_denied(self):
        result = change_review.validate_preview(envelope(requested={}), NOW)
        self.assertEqual(result["decision"], "denied")
        self.assertIn("no_change_specified", result["reasons"])

    def test_missing_evidence_or_audit_keys_reconcile_like_empty_ones(self):
        env = envelope()
        del env["evidence"]
        del env["audit"]
        result = change_review.validate_preview(env, NOW)
        self.assertEqual(result["decision"], "needs-reconciliation")
        self.assertIn("evidence_missing", result["reasons"])
        self.assertIn("audit_unrecorded", result["reasons"])

    def test_non_string_operation_is_denied_not_an_exception(self):
        for bad in (["identify_led"], {"op": "identify_led"}, 7, None):
            self.assertEqual(change_review.validate_preview(envelope(operation=bad), NOW)["decision"], "denied")

    def test_viewer_cannot_author_a_control_operation(self):
        env = envelope(actor={"name": "viewer-a", "role": "viewer"})
        result = change_review.validate_preview(env, NOW)
        self.assertEqual(result["decision"], "denied")
        self.assertIn("insufficient_access", result["reasons"])

    def test_read_operation_accepts_a_viewer_actor(self):
        env = envelope(operation="read_sensors",
                       actor={"name": "viewer-a", "role": "viewer"},
                       requested={"sensor": "fan1"})
        result = change_review.validate_preview(env, NOW)
        self.assertEqual(result["decision"], "reviewable")


class ConfirmationBindingTest(unittest.TestCase):

    def test_exact_confirmation_is_acknowledged_only(self):
        env = envelope()
        result = change_review.validate_confirmation(confirmation(env), env, NOW)
        self.assertEqual(result["decision"], "acknowledged")
        self.assertNotEqual(result["decision"], "executable")

    def test_field_change_after_review_invalidates_the_confirmation(self):
        env = envelope()
        conf = confirmation(env)
        changed = envelope(requested={"duration_seconds": 5})
        result = change_review.validate_confirmation(conf, changed, NOW)
        self.assertEqual(result["decision"], "non-executable")
        self.assertIn("digest_mismatch", result["reasons"])

    def test_another_actor_cannot_use_the_confirmation(self):
        env = envelope()
        conf = confirmation(env, actor={"name": "operator-b", "role": "operator"})
        result = change_review.validate_confirmation(conf, env, NOW)
        self.assertIn("actor_mismatch", result["reasons"])

    def test_expired_approval_is_non_executable(self):
        env = envelope()
        result = change_review.validate_confirmation(confirmation(env), env, NOW + 601)
        self.assertIn("approval_expired", result["reasons"])

    def test_replayed_approval_is_non_executable(self):
        env = envelope()
        digest = change_review.envelope_digest(env)
        result = change_review.validate_confirmation(confirmation(env), env, NOW, acknowledged=[digest])
        self.assertIn("approval_replayed", result["reasons"])

    def test_rejection_is_not_an_acknowledgement(self):
        env = envelope()
        result = change_review.validate_confirmation(confirmation(env, approve=False), env, NOW)
        self.assertIn("not_approved", result["reasons"])

    def test_actor_role_change_invalidates_the_confirmation(self):
        env = envelope()
        conf = confirmation(env, actor={"name": "operator-a", "role": "viewer"})
        result = change_review.validate_confirmation(conf, env, NOW)
        self.assertIn("actor_mismatch", result["reasons"])

    def test_confirmation_requires_a_valid_time(self):
        env = envelope()
        conf = confirmation(env)
        del conf["at"]
        result = change_review.validate_confirmation(conf, env, NOW)
        self.assertIn("confirmation_time_invalid", result["reasons"])
        conf = confirmation(env, at="soon")
        result = change_review.validate_confirmation(conf, env, NOW)
        self.assertIn("confirmation_time_invalid", result["reasons"])

    def test_confirmation_dated_after_expiry_is_non_executable(self):
        env = envelope()
        conf = confirmation(env, at=NOW + 601)
        result = change_review.validate_confirmation(conf, env, NOW)
        self.assertIn("confirmation_after_expiry", result["reasons"])

    def test_expiry_boundary_is_expired_on_both_sides(self):
        env = envelope()  # expires_at == NOW + 600
        result = change_review.validate_confirmation(confirmation(env), env, NOW + 600)
        self.assertIn("approval_expired", result["reasons"])
        self.assertIn("already_expired",
                      change_review.validate_preview(env, NOW + 600)["reasons"])


class SchemaCoverageTest(unittest.TestCase):

    def test_every_operation_schema_types_its_fields(self):
        for name, spec in change_review.OPERATIONS.items():
            self.assertIn(spec["access"], change_review.ACCESS_ORDER, name)
            self.assertIsInstance(spec["write"], bool, name)
            self.assertIsInstance(spec["fields"], dict, name)
            if spec["write"]:
                self.assertTrue(spec["recovery_required"], name)

    def test_no_universal_passthrough_exists(self):
        self.assertNotIn("*", change_review.OPERATIONS)
        self.assertNotIn("passthrough", change_review.OPERATIONS)


if __name__ == "__main__":
    unittest.main()
