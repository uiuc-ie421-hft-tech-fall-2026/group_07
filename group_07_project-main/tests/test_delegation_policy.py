import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services/kvm-hub"))
import delegation_policy  # noqa: E402


def grant(**overrides):
    value = {
        "id": "grant-1",
        "owner": "casey",
        "target": {"uuid": "host-a", "revision": 3},
        "grant_revision": 7,
        "trigger": "chat",
        "expires_at": 1200,
        "access": "control",
        "tasks": ["read_sensors", "collect_inventory", "identify_led"],
        "data_consent": {"local": True},
        "limits": {"tool_calls": 10, "model_turns": 4, "changes": 1, "elapsed_seconds": 120},
    }
    value.update(overrides)
    return value


def context(**overrides):
    value = {
        "now": 1000,
        "trigger": "chat",
        "grant_revision": 7,
        "target": {"uuid": "host-a", "revision": 3},
        "actor": {"name": "casey", "role": "operator", "effective_access": "control"},
        "ceilings": {"agent_access": "control", "mcp": "control", "target": "control"},
        "pauses": {},
        "usage": {},
        "provider_enabled": True,
        "provider_consent": {"local": True},
        "evidence": {"trusted": True, "target_uuid": "host-a", "target_revision": 3},
    }
    value.update(overrides)
    return value


DEFAULT = object()


def evaluate(current_grant=DEFAULT, task=None, current_context=None):
    return delegation_policy.evaluate_delegation(
        copy.deepcopy(grant() if current_grant is DEFAULT else current_grant),
        copy.deepcopy({"type": "read_sensors", "arguments": {"sensor": "CPU Temp"}} if task is None else task),
        copy.deepcopy(context() if current_context is None else current_context))


class DelegationPolicyTest(unittest.TestCase):
    def reason(self, result):
        self.assertEqual(result["decision"], "review")
        self.assertFalse(result["write"])
        return result["reason"]

    def test_smallest_valid_read_scope_proposes_one_bounded_step(self):
        result = evaluate()
        self.assertEqual(result["decision"], "propose")
        step = result["step"]
        self.assertEqual(step["task"], "read_sensors")
        self.assertEqual(step["access"], "read")
        self.assertFalse(step["write"])
        self.assertEqual(step["arguments"], {"sensor": "CPU Temp"})
        self.assertEqual(step["cost"], {"tool_calls": 1, "model_turns": 1, "changes": 0, "elapsed_seconds": 30})
        self.assertEqual(step["grant_revision"], 7)
        self.assertEqual(step["target"], {"uuid": "host-a", "revision": 3})

    def test_missing_grant_defaults_to_nothing(self):
        self.assertEqual(self.reason(evaluate(None)), "missing_grant")

    def test_expired_grant_stops_proposal(self):
        self.assertEqual(self.reason(evaluate(grant(expires_at=1000))), "grant_expired")

    def test_changed_target_identity_stops_proposal(self):
        changed = context(target={"uuid": "host-b", "revision": 3})
        self.assertEqual(self.reason(evaluate(current_context=changed)), "target_changed")

    def test_changed_target_revision_stops_proposal(self):
        changed = context(target={"uuid": "host-a", "revision": 4})
        self.assertEqual(self.reason(evaluate(current_context=changed)), "target_revision_changed")

    def test_grant_revision_drift_requires_review(self):
        self.assertEqual(self.reason(evaluate(current_context=context(grant_revision=8))), "policy_drift")

    def test_withdrawn_data_consent_stops_even_read_scope(self):
        self.assertEqual(self.reason(evaluate(grant(data_consent={"local": False}))), "data_consent_withdrawn")
        withdrawn = context(provider_consent={"local": False})
        self.assertEqual(self.reason(evaluate(current_context=withdrawn)), "data_consent_withdrawn")

    def test_broad_grant_never_supersedes_read_only_actor(self):
        broad = grant(access="full")
        read_only = context(actor={"name": "casey", "role": "viewer", "effective_access": "control"},
                            ceilings={"agent_access": "control", "mcp": "full", "target": "full"})
        result = evaluate(broad, {"type": "identify_led", "arguments": {"duration_seconds": 5}}, read_only)
        self.assertEqual(self.reason(result), "access_ceiling")

    def test_control_write_within_all_ceilings_is_bounded(self):
        result = evaluate(task={"type": "identify_led", "arguments": {"duration_seconds": 5}})
        self.assertEqual(result["decision"], "propose")
        self.assertTrue(result["step"]["write"])
        self.assertEqual(result["step"]["arguments"]["duration_seconds"], 5)
        self.assertEqual(result["step"]["cost"]["changes"], 1)

    def test_untrusted_evidence_prevents_write(self):
        untrusted = context(evidence={"trusted": False, "target_uuid": "host-a", "target_revision": 3})
        result = evaluate(task={"type": "identify_led", "arguments": {}}, current_context=untrusted)
        self.assertEqual(self.reason(result), "untrusted_evidence")

    def test_provider_disabled_prevents_write(self):
        disabled = context(provider_enabled=False)
        result = evaluate(task={"type": "identify_led", "arguments": {}}, current_context=disabled)
        self.assertEqual(self.reason(result), "provider_disabled")

    def test_limit_consumption_stops_proposal(self):
        exhausted = context(usage={"tool_calls": 10, "model_turns": 0, "changes": 0, "elapsed_seconds": 0})
        self.assertEqual(self.reason(evaluate(current_context=exhausted)), "limit_exceeded")

    def test_pauses_stop_proposal(self):
        for pause in ("global", "target", "manual_takeover", "grant"):
            self.assertEqual(self.reason(evaluate(current_context=context(pauses={pause: True}))), "paused")

    def test_ungranted_or_unknown_typed_tasks_are_rejected(self):
        self.assertEqual(self.reason(evaluate(task={"type": "power_cycle", "arguments": {}})), "unknown_task")
        not_granted = grant(tasks=["collect_inventory"])
        result = evaluate(not_granted, {"type": "identify_led", "arguments": {}}, None)
        self.assertEqual(self.reason(result), "task_not_granted")

    def test_uncertain_time_and_boolean_revisions_are_rejected(self):
        import math
        self.assertEqual(self.reason(evaluate(grant(expires_at=math.nan))), "invalid_grant")
        boolean_revision = grant(target={"uuid": "host-a", "revision": True})
        self.assertEqual(self.reason(evaluate(boolean_revision)), "invalid_grant")
        boolean_evidence = context(evidence={"trusted": True, "target_uuid": "host-a", "target_revision": True})
        result = evaluate(task={"type": "identify_led", "arguments": {}}, current_context=boolean_evidence)
        self.assertEqual(self.reason(result), "untrusted_evidence")

    def test_non_list_typed_tasks_are_invalid(self):
        self.assertEqual(self.reason(evaluate(grant(tasks="read_sensors"))), "invalid_grant")

    def test_invalid_task_arguments_are_rejected(self):
        result = evaluate(task={"type": "identify_led", "arguments": {"duration_seconds": 60}})
        self.assertEqual(self.reason(result), "invalid_task_arguments")
        result = evaluate(task={"type": "read_sensors", "arguments": {"unexpected": True}})
        self.assertEqual(self.reason(result), "invalid_task_arguments")

    def test_negative_usage_or_limits_cannot_bypass_budgets(self):
        zero_limit = grant(limits={"tool_calls": 0, "model_turns": 4, "changes": 1, "elapsed_seconds": 120})
        negative_usage = context(usage={"tool_calls": -50})
        self.assertEqual(self.reason(evaluate(zero_limit, current_context=negative_usage)), "invalid_grant")
        negative_limit = grant(limits={"tool_calls": -1, "model_turns": 4, "changes": 1, "elapsed_seconds": 120})
        self.assertEqual(self.reason(evaluate(negative_limit, current_context=negative_usage)), "invalid_grant")

    def test_boolean_context_and_grant_revisions_are_rejected(self):
        self.assertEqual(self.reason(evaluate(grant(grant_revision=True), current_context=context(grant_revision=1))),
                         "invalid_grant")
        self.assertEqual(self.reason(evaluate(grant(grant_revision=1), current_context=context(grant_revision=True))),
                         "policy_drift")
        target_rev_one = grant(target={"uuid": "host-a", "revision": 1})
        bool_target_ctx = context(target={"uuid": "host-a", "revision": True})
        self.assertEqual(self.reason(evaluate(target_rev_one, current_context=bool_target_ctx)),
                         "target_revision_changed")

    def test_falsy_non_dict_pauses_and_usage_are_rejected(self):
        for bad in ([], "", False, 0):
            with self.subTest(field="pauses", bad=bad):
                self.assertEqual(self.reason(evaluate(current_context=context(pauses=bad))), "invalid_request")
            with self.subTest(field="usage", bad=bad):
                self.assertEqual(self.reason(evaluate(current_context=context(usage=bad))), "invalid_grant")


if __name__ == "__main__":
    unittest.main()
