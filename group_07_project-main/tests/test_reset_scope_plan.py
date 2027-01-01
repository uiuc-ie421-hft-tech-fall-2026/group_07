"""Offline unit tests for ADM10 reset-scope maintenance planning."""

from copy import deepcopy
import pathlib
import sys
import unittest

HUB_DIR = pathlib.Path(__file__).resolve().parents[1] / "services" / "kvm-hub"
if str(HUB_DIR) not in sys.path:
    sys.path.insert(0, str(HUB_DIR))

import reset_scope_plan as rsp  # noqa: E402


class MockResetHandlers:
    """Tracks calls to ensure planning/evaluation never invokes live resets."""

    def __init__(self):
        self.ikvm_calls = 0
        self.bridge_calls = 0
        self.bmc_controller_calls = 0
        self.host_calls = 0

    def reset_ikvm(self, *_args, **_kwargs):
        self.ikvm_calls += 1

    def reset_bridge(self, *_args, **_kwargs):
        self.bridge_calls += 1

    def reset_bmc(self, *_args, **_kwargs):
        self.bmc_controller_calls += 1

    def reset_host(self, *_args, **_kwargs):
        self.host_calls += 1


def _healthy_target_state():
    return {
        "supported_scopes": {
            "ikvm_viewer": {"supported": True, "modes": ("soft",)},
            "console_bridge": {"supported": True, "modes": ("restart",)},
            "bmc_controller": {"supported": True, "modes": ("warm", "cold")},
            "host": {"supported": True, "modes": ("graceful", "hard")},
        },
        "observers": {
            "bmc_health_probe": {"available": True, "healthy": True},
            "hub_service_monitor": {"available": True, "healthy": True},
            "independent_hub_monitor": {"available": True, "healthy": True},
            "bmc_power_and_post_probe": {"available": True, "healthy": True},
        },
        "recovery_paths": {
            "ikvm_viewer": {"available": True, "path": "bmc_redfish_or_ipmi_health"},
            "console_bridge": {"available": True, "path": "systemd_kvm_bmc_video"},
            "bmc_controller": {"available": True, "path": "hub_monitor_and_physical_power"},
            "host": {"available": True, "path": "bmc_sol_and_chassis_control"},
        },
        "active_sessions": [],
        "active_media": [],
    }


class ResetScopePlanTest(unittest.TestCase):
    def test_scopes_are_distinct_and_non_overlapping_where_expected(self):
        catalog = rsp.describe_reset_scopes()
        self.assertEqual(
            tuple(catalog.keys()),
            ("ikvm_viewer", "console_bridge", "bmc_controller", "host"),
        )
        self.assertIn("host_os", catalog["ikvm_viewer"]["unaffected_services"])
        self.assertIn("bmc_controller", catalog["console_bridge"]["unaffected_services"])
        self.assertIn("host_power", catalog["bmc_controller"]["unaffected_services"])
        self.assertIn("bmc_controller", catalog["host"]["unaffected_services"])

    def test_clean_simulated_plan_is_non_executable_and_preserves_inputs(self):
        state = _healthy_target_state()
        original = deepcopy(state)
        request = {"target_id": "srv-01", "scope": "ikvm_viewer", "mode": "soft"}

        plan = rsp.plan_reset_maintenance(request, state)

        self.assertEqual(state, original)
        self.assertTrue(plan["simulated"])
        self.assertFalse(plan["executable"])
        self.assertEqual(plan["status"], "planned")
        self.assertIsNone(plan["substituted_scope"])
        self.assertFalse(plan["fallback_allowed"])
        self.assertEqual(plan["reasons"], [])
        self.assertEqual(len(plan["plan_digest"]), 32)

    def test_unsupported_viewer_reset_returns_unavailable_with_zero_fallback(self):
        handlers = MockResetHandlers()
        state = _healthy_target_state()
        state["supported_scopes"]["ikvm_viewer"] = {"supported": False, "modes": ()}

        plan = rsp.plan_reset_maintenance(
            {"target_id": "srv-x9", "scope": "ikvm_viewer", "mode": "soft"},
            state,
        )

        self.assertEqual(plan["status"], "unavailable")
        self.assertIn("unsupported_subsystem_reset", plan["reasons"])
        self.assertIsNone(plan["substituted_scope"])
        self.assertFalse(plan["fallback_allowed"])

        outcome = rsp.evaluate_reset_outcome(plan, {"state": "acknowledged"})
        self.assertEqual(outcome["outcome"], "not_run")
        self.assertIsNone(outcome["escalate_to"])
        self.assertFalse(outcome["fallback_triggered"])
        self.assertEqual(handlers.bmc_controller_calls, 0)
        self.assertEqual(handlers.host_calls, 0)

    def test_busy_console_enumerates_sessions_and_blocks_until_acknowledged(self):
        state = _healthy_target_state()
        state["active_sessions"] = [
            {"session_id": "ws-1", "kind": "bmc_vnc", "user": "alice", "active": True},
            {"session_id": "sol-1", "kind": "serial_sol", "user": "bob", "active": True},
        ]

        blocked = rsp.plan_reset_maintenance(
            {"target_id": "srv-01", "scope": "console_bridge"},
            state,
        )
        self.assertEqual(blocked["status"], "blocked")
        self.assertIn("busy_console_sessions", blocked["reasons"])
        self.assertTrue(blocked["interrupts_busy_console"])
        # console_bridge interrupts bmc_vnc but NOT serial_sol
        self.assertEqual(len(blocked["affected_sessions"]), 1)
        self.assertEqual(blocked["affected_sessions"][0]["session_id"], "ws-1")

        acked = rsp.plan_reset_maintenance(
            {
                "target_id": "srv-01",
                "scope": "console_bridge",
                "acknowledge_session_interruption": True,
            },
            state,
        )
        self.assertEqual(acked["status"], "requires_attention")
        self.assertIn("busy_console_sessions_acknowledged", acked["reasons"])
        self.assertFalse(acked["executable"])

    def test_active_remote_media_blocks_bmc_reset_but_not_bridge_restart(self):
        state = _healthy_target_state()
        state["active_media"] = [
            {
                "media_id": "iso-1",
                "kind": "smb_cdrom",
                "source": "smb://fixture/rescue.iso",
                "mounted": True,
                "read_only": True,
            }
        ]

        bridge_plan = rsp.plan_reset_maintenance(
            {"target_id": "srv-01", "scope": "console_bridge"},
            state,
        )
        self.assertEqual(bridge_plan["status"], "planned")
        self.assertFalse(bridge_plan["interrupts_active_media"])
        self.assertEqual(bridge_plan["affected_media"], [])

        bmc_plan = rsp.plan_reset_maintenance(
            {"target_id": "srv-01", "scope": "bmc_controller", "mode": "warm"},
            state,
        )
        self.assertEqual(bmc_plan["status"], "blocked")
        self.assertIn("active_remote_media", bmc_plan["reasons"])
        self.assertTrue(bmc_plan["interrupts_active_media"])
        self.assertEqual(bmc_plan["affected_media"][0]["media_id"], "iso-1")

    def test_unavailable_observer_and_missing_recovery_block_plan(self):
        state = _healthy_target_state()
        state["observers"]["independent_hub_monitor"] = {
            "available": False,
            "healthy": False,
            "reason": "monitor_offline",
        }
        state["recovery_paths"]["bmc_controller"] = {"available": False, "path": None}

        plan = rsp.plan_reset_maintenance(
            {"target_id": "srv-01", "scope": "bmc_controller", "mode": "cold"},
            state,
        )
        self.assertEqual(plan["status"], "blocked")
        self.assertIn("observer_unavailable", plan["reasons"])
        self.assertIn("recovery_unavailable", plan["reasons"])
        self.assertEqual(plan["required_observer"]["reason"], "monitor_offline")
        self.assertIsNone(plan["substituted_scope"])

    def test_lost_controller_acknowledgement_stays_unknown_with_zero_escalation(self):
        handlers = MockResetHandlers()
        state = _healthy_target_state()
        plan = rsp.plan_reset_maintenance(
            {"target_id": "srv-01", "scope": "bmc_controller", "mode": "warm"},
            state,
        )
        self.assertEqual(plan["status"], "planned")

        outcome = rsp.evaluate_reset_outcome(plan, {"state": "ack_timeout"})
        self.assertEqual(outcome["outcome"], "unknown")
        self.assertTrue(outcome["requires_readback"])
        self.assertIsNone(outcome["escalate_to"])
        self.assertFalse(outcome["fallback_triggered"])
        self.assertIn("acknowledgement_lost_or_timed_out", outcome["reasons"])
        self.assertEqual(handlers.bmc_controller_calls, 0)
        self.assertEqual(handlers.host_calls, 0)

    def test_recovery_readback_confirms_or_rejects_without_fallback(self):
        state = _healthy_target_state()
        plan = rsp.plan_reset_maintenance(
            {"target_id": "srv-01", "scope": "bmc_controller", "mode": "warm"},
            state,
        )

        pending = rsp.evaluate_reset_outcome(plan, {"state": "acknowledged"}, readback=None)
        self.assertEqual(pending["outcome"], "pending_readback")

        stale = rsp.evaluate_reset_outcome(
            plan,
            {"state": "ack_timeout"},
            readback={
                "observer": "independent_hub_monitor",
                "observer_available": True,
                "target_id": "srv-01",
                "condition": plan["recovery"]["condition"],
                "condition_met": True,
                "healthy": True,
                "stale": True,
            },
        )
        self.assertEqual(stale["outcome"], "unknown")
        self.assertIn("stale_readback", stale["reasons"])

        wrong_target = rsp.evaluate_reset_outcome(
            plan,
            {"state": "acknowledged"},
            readback={
                "observer": "independent_hub_monitor",
                "observer_available": True,
                "target_id": "srv-other",
                "condition": plan["recovery"]["condition"],
                "condition_met": True,
                "healthy": True,
                "stale": False,
            },
        )
        self.assertEqual(wrong_target["outcome"], "unknown")
        self.assertIn("target_identity_mismatch", wrong_target["reasons"])

        degraded = rsp.evaluate_reset_outcome(
            plan,
            {"state": "acknowledged"},
            readback={
                "observer": "independent_hub_monitor",
                "observer_available": True,
                "target_id": "srv-01",
                "condition": plan["recovery"]["condition"],
                "condition_met": False,
                "healthy": False,
                "stale": False,
            },
        )
        self.assertEqual(degraded["outcome"], "degraded")
        self.assertIsNone(degraded["escalate_to"])
        self.assertFalse(degraded["fallback_triggered"])

        recovered = rsp.evaluate_reset_outcome(
            plan,
            {"state": "ack_timeout"},
            readback={
                "observer": "independent_hub_monitor",
                "observer_available": True,
                "target_id": "srv-01",
                "condition": plan["recovery"]["condition"],
                "condition_met": True,
                "healthy": True,
                "stale": False,
            },
        )
        self.assertEqual(recovered["outcome"], "recovered")
        self.assertFalse(recovered["requires_readback"])
        self.assertIsNone(recovered["escalate_to"])
        self.assertFalse(recovered["fallback_triggered"])


if __name__ == "__main__":
    unittest.main()
