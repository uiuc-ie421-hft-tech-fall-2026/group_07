"""ADM02: offline BMC account lifecycle review. Fictional slot records only —
no real account changes, no authentication material anywhere."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "services" / "kvm-mcp"))

import account_lifecycle as al


def state(**overrides):
    base = {
        "generation": "supermicro-x9",
        "unresolved": False,
        "slots": [
            {"slot": 1, "name": "", "enabled": False, "privilege": "no_access", "protected": True},
            {"slot": 2, "name": "admin-a", "enabled": True, "privilege": "administrator", "protected": False},
            {"slot": 3, "name": "op-b", "enabled": True, "privilege": "operator", "protected": False},
            {"slot": 4, "name": "recovery-c", "enabled": True, "privilege": "administrator", "protected": False},
        ],
    }
    base.update(overrides)
    return base


def transition(action, slot, **overrides):
    base = {"action": action, "slot": slot,
            "actor": {"name": "admin-a"},
            "alternate_access": {"account": "recovery-c", "verified": True}}
    base.update(overrides)
    return base


class PreviewTransitionTest(unittest.TestCase):

    def test_temporary_disable_of_an_ordinary_account_is_accepted(self):
        result = al.preview_transition(state(), transition("disable", 3))
        self.assertEqual(result["decision"], "accepted")
        slot3 = [s for s in result["expected"] if s["slot"] == 3][0]
        self.assertFalse(slot3["enabled"])

    def test_disabling_the_last_administrator_is_refused(self):
        lonely = state(slots=[s for s in state()["slots"] if s["name"] != "recovery-c"])
        result = al.preview_transition(lonely, transition("disable", 2))
        self.assertEqual(result["decision"], "refused")
        self.assertIn("last_administrator", result["reasons"])

    def test_reserved_slot_is_refused(self):
        result = al.preview_transition(state(), transition("disable", 1))
        self.assertEqual(result["decision"], "refused")
        self.assertIn("protected_slot", result["reasons"])
        result = al.preview_transition(state(), transition("create", 1, account={"name": "x", "privilege": "user"}))
        self.assertIn("protected_slot", result["reasons"])

    def test_disabling_the_current_operator_without_alternate_is_refused(self):
        t = transition("disable", 3, actor={"name": "op-b"},
                       alternate_access={"account": "recovery-c", "verified": False})
        result = al.preview_transition(state(), t)
        self.assertEqual(result["decision"], "refused")
        self.assertIn("alternate_access_required", result["reasons"])
        self.assertIn("self_lockout", result["reasons"])

    def test_account_loss_always_needs_verified_alternate(self):
        t = transition("delete", 3)
        del t["alternate_access"]
        result = al.preview_transition(state(), t)
        self.assertIn("alternate_access_required", result["reasons"])

    def test_create_duplicate_name_is_refused(self):
        t = transition("create", 5, account={"name": "op-b", "privilege": "user"})
        result = al.preview_transition(state(), t)
        self.assertIn("duplicate_name", result["reasons"])

    def test_create_on_occupied_slot_is_refused(self):
        t = transition("create", 3, account={"name": "new", "privilege": "user"})
        result = al.preview_transition(state(), t)
        self.assertIn("slot_occupied", result["reasons"])

    def test_create_reconciles_generation_privilege_names(self):
        t = transition("create", 5, account={"name": "new", "privilege": "admin"})
        result = al.preview_transition(state(), t)
        self.assertEqual(result["decision"], "accepted")
        self.assertEqual(result["expected"][-1]["privilege"], "administrator")
        # A name the generation does not know is refused, not guessed.
        t = transition("create", 6, account={"name": "new2", "privilege": "superuser"})
        result = al.preview_transition(state(), t)
        self.assertIn("privilege_unknown_for_generation", result["reasons"])

    def test_unknown_generation_is_refused(self):
        result = al.preview_transition(state(generation="mystery"), transition("enable", 3))
        self.assertIn("unknown_generation", result["reasons"])

    def test_enable_does_not_need_alternate_access(self):
        st = state()
        st["slots"][2]["enabled"] = False
        t = transition("enable", 3)
        del t["alternate_access"]
        result = al.preview_transition(st, t)
        self.assertEqual(result["decision"], "accepted")

    def test_demotion_below_admin_counts_as_access_loss(self):
        t = transition("change_privilege", 2, account={"privilege": "user"})
        del t["alternate_access"]
        result = al.preview_transition(state(), t)
        self.assertIn("alternate_access_required", result["reasons"])
        t = transition("change_privilege", 3, account={"privilege": "administrator"})
        del t["alternate_access"]
        result = al.preview_transition(state(), t)
        self.assertEqual(result["decision"], "accepted")

    def test_target_account_cannot_be_its_own_recovery_path(self):
        t = transition("disable", 3, actor={"name": "op-b"},
                       alternate_access={"account": "op-b", "verified": True})
        result = al.preview_transition(state(), t)
        self.assertEqual(result["decision"], "refused")
        self.assertIn("alternate_access_required", result["reasons"])
        self.assertIn("self_lockout", result["reasons"])

    def test_authentication_material_is_refused_anywhere(self):
        t = transition("create", 5, account={"name": "x", "privilege": "user", "password": "hunter2"})
        result = al.preview_transition(state(), t)
        self.assertEqual(result["decision"], "refused")
        self.assertIn("auth_material_in_review", result["reasons"])
        st = state()
        st["slots"][2]["secret"] = "x"
        result = al.preview_transition(st, transition("enable", 3))
        self.assertIn("auth_material_in_review", result["reasons"])


class ReadbackTest(unittest.TestCase):

    def test_agreeing_readback_applies(self):
        st = state()
        accepted = al.preview_transition(st, transition("disable", 3))
        result = al.confirm_readback(st, accepted["pending"], accepted["expected"])
        self.assertEqual(result["decision"], "applied")
        self.assertFalse(result["unresolved"])

    def test_disagreeing_readback_stays_unresolved(self):
        st = state()
        accepted = al.preview_transition(st, transition("disable", 3))
        observed = [dict(s, enabled=True) if s["slot"] == 3 else s for s in st["slots"]]
        result = al.confirm_readback(st, accepted["pending"], observed)
        self.assertEqual(result["decision"], "unresolved")
        self.assertTrue(result["unresolved"])

    def test_unresolved_prior_step_blocks_removing_another_account(self):
        st = state(unresolved=True)
        result = al.preview_transition(st, transition("delete", 3))
        self.assertEqual(result["decision"], "refused")
        self.assertIn("unresolved_prior_step", result["reasons"])
        # But a non-destructive step is still allowed.
        self.assertEqual(al.preview_transition(st, transition("enable", 3))["decision"], "accepted")

    def test_unrelated_readback_does_not_clear_earlier_discrepancy(self):
        st = state(unresolved=True)
        st["slots"][2]["enabled"] = False
        accepted = al.preview_transition(st, transition("enable", 3))
        result = al.confirm_readback(st, accepted["pending"], accepted["expected"])
        self.assertEqual(result["decision"], "applied")
        self.assertTrue(result["unresolved"])

    def test_slot_ordered_readback_matches_after_creation(self):
        st = state()
        st["slots"].append({"slot": 6, "name": "aux-d", "enabled": True,
                            "privilege": "user", "protected": False})
        # Creation fills the gap at slot 5; the model appends it after slot 6.
        accepted = al.preview_transition(st, transition("create", 5, account={"name": "new", "privilege": "user"}))
        self.assertEqual(accepted["expected"][-1]["slot"], 5)
        # Firmware readback arrives ordered by slot id, not insertion order.
        observed = sorted(accepted["expected"], key=lambda s: s["slot"])
        result = al.confirm_readback(st, accepted["pending"], observed)
        self.assertEqual(result["decision"], "applied")


class BoundaryTest(unittest.TestCase):

    def test_review_objects_carry_no_secret_fields(self):
        result = al.preview_transition(state(), transition("disable", 3))
        self.assertFalse(al._contains_secret(result))
        self.assertFalse(al._contains_secret(result["expected"]))

    def test_non_object_inputs_are_refused_not_exceptions(self):
        self.assertEqual(al.preview_transition(state(), "x")["decision"], "refused")
        self.assertEqual(al.preview_transition({"slots": {}}, transition("enable", 3))["decision"], "refused")
        self.assertEqual(al.confirm_readback(state(), {}, None)["decision"], "refused")
        accepted = al.preview_transition(state(), transition("disable", 3))
        self.assertEqual(al.confirm_readback(state(), accepted["pending"], None)["decision"], "unresolved")


if __name__ == "__main__":
    unittest.main()
