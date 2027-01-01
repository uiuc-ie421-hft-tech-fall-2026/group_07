"""ADM03: offline BMC network/interface change planning. Dry-run diffs only —
no live routing changes, no retry or rollback on an unconfirmed machine."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "services" / "kvm-mcp"))

import network_change_plan as nc


def state(**overrides):
    base = {
        "interface": {"address_source": "dhcp", "address": "100.64.9.9",
                      "netmask": "255.255.254.0", "gateway": "100.64.8.1",
                      "vlan": None, "dns": ["100.64.8.1"], "hostname": "bmc-a",
                      "ipv6_mode": "disabled", "interface_mode": "dedicated"},
        "identity": {"board": "x9dri", "guid": "guid-a"},
        "sessions": [{"who": "operator-a", "age_s": 300}],
    }
    base.update(overrides)
    return base


def change(**overrides):
    base = {"field": "address_source", "to": "static", "with_address": "100.64.9.9",
            "owner": "operator-a", "recovery_contact": "console@lab",
            "alternate_path": "serial via pdu-2", "backup": "lan-backup-2026-12-20",
            "observation_window_s": 600}
    base.update(overrides)
    return base


class PreviewTest(unittest.TestCase):

    def test_single_address_source_change_renders_the_full_plan(self):
        result = nc.preview_change(state(), change())
        self.assertEqual(result["decision"], "accepted")
        plan = result["preview"]
        self.assertEqual(plan["old"], {"address": "100.64.9.9", "address_source": "dhcp"})
        self.assertEqual(plan["proposed"], {"address": "100.64.9.9", "address_source": "static"})
        self.assertEqual(plan["expected_identity"]["board"], "x9dri")
        self.assertEqual(plan["affected_sessions"][0]["who"], "operator-a")
        self.assertEqual(plan["recovery_route"], "serial via pdu-2")
        self.assertEqual(plan["owner"], "operator-a")
        self.assertEqual(plan["observation_window_s"], 600)
        # Unrelated settings stay unchanged in the proposed state.
        self.assertEqual(result["expected"]["gateway"], "100.64.8.1")
        self.assertIn("hostname", plan["unchanged"])

    def test_required_safety_fields_are_each_refused_when_missing(self):
        for field, reason in [("recovery_contact", "missing_recovery_contact"),
                              ("alternate_path", "missing_alternate_path"),
                              ("backup", "missing_backup"),
                              ("owner", "missing_owner")]:
            c = change()
            del c[field]
            self.assertIn(reason, nc.preview_change(state(), c)["reasons"], field)

    def test_unbounded_or_missing_window_is_refused(self):
        for bad in (None, 30, 7200, "600", True):
            self.assertIn("unbounded_window",
                          nc.preview_change(state(), change(observation_window_s=bad))["reasons"], bad)

    def test_one_operation_per_preview(self):
        c = change(changes={"address_source": "static", "hostname": "bmc-b"})
        self.assertIn("multiple_fields", nc.preview_change(state(), c)["reasons"])
        self.assertIn("unknown_field", nc.preview_change(state(), change(field="cpu_speed"))["reasons"])

    def test_static_without_address_and_no_change_are_refused(self):
        c = change()
        del c["with_address"]
        self.assertIn("static_without_address", nc.preview_change(state(), c)["reasons"])
        c = change(field="hostname", to="bmc-a")
        self.assertIn("no_change", nc.preview_change(state(), c)["reasons"])
        c = change(to="telnet")
        self.assertIn("address_source_invalid", nc.preview_change(state(), c)["reasons"])


class MalformedInputTest(unittest.TestCase):

    def test_non_object_changes_is_refused_not_iterated(self):
        for bad in (None, 3, "address_source", ["address_source"]):
            with self.subTest(changes=bad):
                result = nc.preview_change(state(), change(changes=bad))
                self.assertEqual(result["decision"], "refused")
                self.assertIn("changes_not_object", result["reasons"])

    def test_confirm_commit_with_malformed_pending_is_refused_not_raised(self):
        result = nc.confirm_commit(state(), change(changes=None), {"reachable": False})
        self.assertEqual(result["decision"], "refused")
        self.assertIn("changes_not_object", result["reasons"])
        self.assertEqual(nc.confirm_commit(state(), None, {"reachable": False})["decision"], "refused")

    def test_malformed_state_shape_is_refused_not_raised(self):
        broken = state()
        broken["sessions"] = None
        self.assertEqual(nc.preview_change(broken, change())["decision"], "refused")
        self.assertEqual(nc.confirm_commit(broken, change(), {"reachable": False})["decision"], "refused")

    def test_rollback_with_malformed_state_identity_is_refused_not_raised(self):
        broken = state()
        broken["identity"] = ["x9dri"]
        observed = {"reachable": True, "identity": dict(state()["identity"])}
        result = nc.preview_rollback(broken, change(), observed)
        self.assertEqual(result["decision"], "refused")
        self.assertIn("unconfirmed_machine", result["reasons"])

    def test_rollback_with_malformed_state_is_refused_not_raised(self):
        observed = {"reachable": True, "identity": {"board": None}}
        for broken in (None, {}, {"interface": None}, {"interface": {}, "identity": {}},
                       {"interface": {}, "identity": {"board": None}}):
            with self.subTest(state=broken):
                result = nc.preview_rollback(broken, change(), observed)
                self.assertEqual(result["decision"], "refused")
                self.assertIn("unconfirmed_machine", result["reasons"])


class ConfirmTest(unittest.TestCase):

    def _accepted(self):
        return nc.preview_change(state(), change())

    def test_no_endpoint_is_distinct_unresolved(self):
        accepted = self._accepted()
        result = nc.confirm_commit(state(), accepted["pending"], {"reachable": False})
        self.assertEqual(result["decision"], "unresolved")
        self.assertEqual(result["outcome"], "no_endpoint")

    def test_wrong_board_is_distinct_unresolved(self):
        accepted = self._accepted()
        observed = {"reachable": True, "identity": {"board": "other", "guid": "guid-z"},
                    "settings": accepted["expected"]}
        result = nc.confirm_commit(state(), accepted["pending"], observed)
        self.assertEqual(result["outcome"], "wrong_board")

    def test_drifted_settings_are_distinct_unresolved(self):
        accepted = self._accepted()
        drifted = dict(accepted["expected"], gateway="9.9.9.9")
        observed = {"reachable": True, "identity": dict(state()["identity"]),
                    "settings": drifted}
        result = nc.confirm_commit(state(), accepted["pending"], observed)
        self.assertEqual(result["outcome"], "settings_diverged")

    def test_intended_board_with_expected_settings_applies(self):
        accepted = self._accepted()
        observed = {"reachable": True, "identity": dict(state()["identity"]),
                    "settings": accepted["expected"]}
        result = nc.confirm_commit(state(), accepted["pending"], observed)
        self.assertEqual(result["decision"], "applied")

    def test_dhcp_lease_address_is_not_a_mismatch(self):
        st = state()
        st["interface"]["address_source"] = "static"
        accepted = nc.preview_change(st, change(to="dhcp"))
        self.assertEqual(accepted["decision"], "accepted")
        settings = dict(accepted["expected"], address="100.64.9.77")  # fresh lease
        observed = {"reachable": True, "identity": dict(state()["identity"]),
                    "settings": settings}
        result = nc.confirm_commit(st, accepted["pending"], observed)
        self.assertEqual(result["decision"], "applied")


class RollbackTest(unittest.TestCase):

    def test_rollback_on_unconfirmed_machine_is_refused(self):
        self.assertIn("unconfirmed_machine",
                      nc.preview_rollback(state(), change(), {"reachable": False})["reasons"])
        observed = {"reachable": True, "identity": {"board": "other"}}
        self.assertIn("unconfirmed_machine",
                      nc.preview_rollback(state(), change(), observed)["reasons"])
        # Same board model but a different machine (wrong guid) is also unconfirmed.
        observed = {"reachable": True, "identity": {"board": "x9dri", "guid": "guid-z"}}
        self.assertIn("unconfirmed_machine",
                      nc.preview_rollback(state(), change(), observed)["reasons"])

    def test_rollback_on_confirmed_machine_restores_prior_state(self):
        observed = {"reachable": True, "identity": dict(state()["identity"])}
        result = nc.preview_rollback(state(), change(), observed)
        self.assertEqual(result["decision"], "accepted")
        self.assertEqual(result["restores"]["address_source"], "dhcp")


if __name__ == "__main__":
    unittest.main()
