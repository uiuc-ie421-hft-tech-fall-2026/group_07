"""Offline metadata-only unit tests for ADM12 disruptive maintenance decisions."""

from copy import deepcopy
import hashlib
import pathlib
import sys
import unittest

HUB_DIR = pathlib.Path(__file__).resolve().parents[1] / "services" / "kvm-hub"
if str(HUB_DIR) not in sys.path:
    sys.path.insert(0, str(HUB_DIR))

import maintenance_decisions as md  # noqa: E402


def _sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _valid_record(operation):
    brief = md.DECISION_BRIEFS[operation]
    board = brief["compatible_boards"][0]
    record = {
        "target_board": board,
        "requested_by": "operator-alice",
        "prior_operation_state": "clean",
        "package": {
            "package_id": f"pkg-{operation}-001",
            "version": "1.0.0-fixture",
            "compatible_boards": list(brief["compatible_boards"]),
        },
        "provenance": {
            "vendor_verified": True,
            "signature_verified": True,
            "source": "vendor-advisory-fixture",
            "sha256": _sha256(f"{operation}-fixture"),
        },
        "recovery": {
            "medium": brief["recovery_medium"],
            "verified": True,
            "authorized_operator": "admin-bob",
        },
        "preservation_choices": [brief["preservation_choices"][0]],
    }
    if brief["requires_entitlement"]:
        record["entitlement"] = {
            "status": "active",
            "license_kind": brief["allowed_license_kinds"][0],
        }
    return record


class MaintenanceDecisionsTest(unittest.TestCase):
    def test_five_independent_briefs_have_distinct_issue_boundaries(self):
        briefs = md.describe_decision_briefs()
        self.assertEqual(
            tuple(briefs.keys()),
            ("factory_restore", "sdr_package", "bmc_firmware", "uefi_bios_update", "license_activation"),
        )
        boundaries = {b["future_issue_boundary"] for b in briefs.values()}
        self.assertEqual(len(boundaries), 5)
        for brief in briefs.values():
            self.assertEqual(brief["decision"], "defer")
            self.assertTrue(brief["compatible_boards"])
            self.assertTrue(brief["recovery_medium"])
            self.assertTrue(brief["vendor_support"])

    def test_valid_metadata_requests_human_review_without_creating_executable_action(self):
        for op in md.DISRUPTIVE_OPERATIONS:
            record = _valid_record(op)
            original = deepcopy(record)

            res = md.validate_maintenance_readiness(op, record)

            self.assertEqual(record, original)
            self.assertEqual(res["status"], "needs_human_review")
            self.assertTrue(res["can_request_human_review"])
            self.assertFalse(res["independent_approval_satisfied"])
            self.assertIn("independent_approval_required", res["reasons"])
            self.assertFalse(res["executable"])
            self.assertFalse(res["creates_update_action"])
            self.assertFalse(res["creates_reset_action"])

    def test_rejects_wrong_board_unknown_provenance_and_interrupted_prior_operation(self):
        # Wrong board
        wrong_board = _valid_record("uefi_bios_update")
        wrong_board["target_board"] = "X9DRi-F"
        res_board = md.validate_maintenance_readiness("uefi_bios_update", wrong_board)
        self.assertEqual(res_board["status"], "blocked")
        self.assertIn("incompatible_board", res_board["reasons"])
        self.assertFalse(res_board["can_request_human_review"])

        # Unknown provenance
        bad_prov = _valid_record("bmc_firmware")
        bad_prov["provenance"]["signature_verified"] = False
        res_prov = md.validate_maintenance_readiness("bmc_firmware", bad_prov)
        self.assertEqual(res_prov["status"], "blocked")
        self.assertIn("unknown_or_unverified_provenance", res_prov["reasons"])

        # Interrupted prior operation
        interrupted = _valid_record("sdr_package")
        interrupted["prior_operation_state"] = "interrupted_flash"
        res_int = md.validate_maintenance_readiness("sdr_package", interrupted)
        self.assertEqual(res_int["status"], "blocked")
        self.assertIn("interrupted_prior_operation", res_int["reasons"])

    def test_rejects_unsupported_license_and_missing_recovery(self):
        bad_license = _valid_record("uefi_bios_update")
        bad_license["entitlement"] = {"status": "active", "license_kind": "UNSUPPORTED-TRIAL"}
        res_lic = md.validate_maintenance_readiness("uefi_bios_update", bad_license)
        self.assertEqual(res_lic["status"], "blocked")
        self.assertIn("missing_or_unsupported_entitlement", res_lic["reasons"])

        missing_lic = _valid_record("license_activation")
        del missing_lic["entitlement"]
        res_no_lic = md.validate_maintenance_readiness("license_activation", missing_lic)
        self.assertEqual(res_no_lic["status"], "blocked")
        self.assertIn("missing_or_unsupported_entitlement", res_no_lic["reasons"])

        missing_rec = _valid_record("factory_restore")
        missing_rec["recovery"]["verified"] = False
        missing_rec["recovery"]["authorized_operator"] = ""
        res_rec = md.validate_maintenance_readiness("factory_restore", missing_rec)
        self.assertEqual(res_rec["status"], "blocked")
        self.assertIn("missing_recovery_medium", res_rec["reasons"])
        self.assertIn("missing_authorized_operator", res_rec["reasons"])

    def test_independent_approval_blocks_self_approval_and_wrong_operation_and_stays_non_executable(self):
        # Self-approval rejected
        self_app = _valid_record("bmc_firmware")
        self_app["independent_approval"] = {
            "independent": True,
            "approved": True,
            "operation": "bmc_firmware",
            "reviewer": "operator-alice",
        }
        res_self = md.validate_maintenance_readiness("bmc_firmware", self_app)
        self.assertEqual(res_self["status"], "blocked")
        self.assertIn("self_approval_forbidden", res_self["reasons"])

        # Approval bound to another operation rejected
        wrong_op = _valid_record("bmc_firmware")
        wrong_op["independent_approval"] = {
            "independent": True,
            "approved": True,
            "operation": "sdr_package",
            "reviewer": "admin-carol",
        }
        res_wrong = md.validate_maintenance_readiness("bmc_firmware", wrong_op)
        self.assertEqual(res_wrong["status"], "blocked")
        self.assertIn("approval_operation_mismatch", res_wrong["reasons"])

        # Valid independent approval still never creates an executable updater/reset
        approved = _valid_record("bmc_firmware")
        approved["independent_approval"] = {
            "independent": True,
            "approved": True,
            "operation": "bmc_firmware",
            "reviewer": "admin-carol",
        }
        res_ok = md.validate_maintenance_readiness("bmc_firmware", approved)
        self.assertEqual(res_ok["status"], "approved_for_independent_issue")
        self.assertTrue(res_ok["independent_approval_satisfied"])
        self.assertFalse(res_ok["executable"])
        self.assertFalse(res_ok["creates_update_action"])
        self.assertFalse(res_ok["creates_reset_action"])


if __name__ == "__main__":
    unittest.main()
