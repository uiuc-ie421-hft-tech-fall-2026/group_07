"""Offline unit tests for ADM11 diagnostic export & configuration backup scoping."""

from copy import deepcopy
import hashlib
import pathlib
import sys
import unittest

HUB_DIR = pathlib.Path(__file__).resolve().parents[1] / "services" / "kvm-hub"
if str(HUB_DIR) not in sys.path:
    sys.path.insert(0, str(HUB_DIR))

import backup_bundle_plan as bbp  # noqa: E402


def _sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _valid_snapshot():
    return {
        "schema_version": "1.0",
        "board_identity": "X10DRU-i+",
        "firmware_version": "3.88",
        "power_state": "on",
        "sensor_summary": {"cpu_temp_c": 42, "fan1_rpm": 3200},
        "sel_summary": {"entries": 12, "critical": 0},
        "fan_mode_summary": {"mode": "standard"},
        "service_health": {"kvm_web": "active", "kvm_hub": "active"},
        "network_summary": {"dhcp": False, "vlan_enabled": False},
        "collected_at": "2026-12-31T00:00:00Z",
        # Sensitive & private-only fields that must be stripped/excluded from export
        "bmc_passwords": "REDACTED-FIXTURE-SECRET",
        "tls_private_keys": "REDACTED-FIXTURE-KEY",
        "private_config_blob": "ENCRYPTED-FIXTURE-BLOB",
        "bmc_accounts_config": {"users": ["admin"]},
    }


def _valid_members():
    return [
        {"name": "manifest.json", "size": 512, "sha256": _sha256("manifest-v1")},
        {"name": "bmc_config.enc", "size": 4096, "sha256": _sha256("bmc-config-v1")},
        {"name": "fan_policy.enc", "size": 1024, "sha256": _sha256("fan-policy-v1")},
    ]


class BackupBundlePlanTest(unittest.TestCase):
    def test_diagnostic_export_omits_private_backup_and_confers_no_restore_authority(self):
        snapshot = _valid_snapshot()
        original = deepcopy(snapshot)

        out = bbp.export_redacted_diagnostic(snapshot, bbp.DEFAULT_SENSITIVE_FIELD_POLICY)

        self.assertEqual(snapshot, original)
        self.assertEqual(out["status"], "ok")
        self.assertFalse(out["applied"])
        self.assertFalse(out["executable"])
        self.assertFalse(out["restore_authority"])
        self.assertFalse(out["contains_private_backup"])
        self.assertIn("board_identity", out["export"])
        self.assertIn("firmware_version", out["export"])
        self.assertIn("schema_version", out["export"])
        self.assertNotIn("bmc_passwords", out["export"])
        self.assertNotIn("tls_private_keys", out["export"])
        self.assertNotIn("private_config_blob", out["export"])
        self.assertNotIn("bmc_accounts_config", out["export"])
        self.assertIn("bmc_passwords", out["redacted_fields"])
        self.assertIn("bmc_accounts_config", out["excluded_private_fields"])

        # Attempting to restore from a diagnostic export must be denied.
        restore_plan = bbp.plan_bundle_action(
            "config_restore",
            target_board="X10DRU-i+",
            artifact=out,
            archive_validation={"verified": True},
            restore_approved=True,
        )
        self.assertEqual(restore_plan["status"], "denied")
        self.assertIn("diagnostic_export_cannot_restore", restore_plan["reasons"])
        self.assertFalse(restore_plan["applied"])

    def test_diagnostic_export_rejects_unclassified_private_field_and_missing_policy(self):
        snapshot = _valid_snapshot()
        snapshot["vendor_raw_nvram_dump"] = "unknown-private-data"

        rejected = bbp.export_redacted_diagnostic(snapshot, bbp.DEFAULT_SENSITIVE_FIELD_POLICY)
        self.assertEqual(rejected["status"], "rejected")
        self.assertTrue(any(r.startswith("unclassified_private_fields:") for r in rejected["reasons"]))
        self.assertIsNone(rejected["export"])

        no_policy = bbp.export_redacted_diagnostic(_valid_snapshot(), None)
        self.assertEqual(no_policy["status"], "rejected")
        self.assertIn("missing_sensitive_field_policy", no_policy["reasons"])

    def test_diagnostic_export_rejects_unsupported_schema_and_nested_credential_key(self):
        bad_schema = _valid_snapshot()
        bad_schema["schema_version"] = "9.9"
        out = bbp.export_redacted_diagnostic(bad_schema, bbp.DEFAULT_SENSITIVE_FIELD_POLICY)
        self.assertEqual(out["status"], "rejected")
        self.assertIn("unsupported_schema_version", out["reasons"])

        leaking = _valid_snapshot()
        leaking["network_summary"] = {"dhcp": False, "proxy_password": "leak"}
        leaked_out = bbp.export_redacted_diagnostic(leaking, bbp.DEFAULT_SENSITIVE_FIELD_POLICY)
        self.assertEqual(leaked_out["status"], "rejected")
        self.assertIn("credential_leak_in_allowlisted_field:network_summary", leaked_out["reasons"])

    def test_backup_archive_validation_passes_on_matching_synthetic_listing_without_restoring(self):
        members = _valid_members()
        built = bbp.build_backup_manifest(
            board_identity="X10DRU-i+",
            firmware_version="3.88",
            schema_version="1.0",
            members=members,
            sensitive_policy=bbp.DEFAULT_SENSITIVE_FIELD_POLICY,
            encrypted=True,
        )
        self.assertEqual(built["status"], "ok")
        manifest = built["manifest"]

        listing = deepcopy(members)
        validation = bbp.validate_backup_archive(
            manifest, listing, target_board="X10DRU-i+", sensitive_policy=bbp.DEFAULT_SENSITIVE_FIELD_POLICY
        )
        self.assertEqual(validation["status"], "verified")
        self.assertTrue(validation["verified"])
        self.assertFalse(validation["restored"])
        self.assertFalse(validation["applied"])
        self.assertFalse(validation["executable"])

    def test_backup_archive_rejects_partial_archive_digest_change_board_mismatch_and_bad_schema(self):
        members = _valid_members()
        manifest = bbp.build_backup_manifest(
            board_identity="X10DRU-i+",
            firmware_version="3.88",
            schema_version="1.0",
            members=members,
            sensitive_policy=bbp.DEFAULT_SENSITIVE_FIELD_POLICY,
        )["manifest"]

        # 1. Delete one archive member (partial archive)
        partial = deepcopy(members[:-1])
        res_partial = bbp.validate_backup_archive(
            manifest, partial, target_board="X10DRU-i+", sensitive_policy=bbp.DEFAULT_SENSITIVE_FIELD_POLICY
        )
        self.assertEqual(res_partial["status"], "rejected")
        self.assertIn("partial_archive_missing_members", res_partial["reasons"])
        self.assertEqual(res_partial["missing_members"], ["fan_policy.enc"])

        # 2. Change one digest
        tampered = deepcopy(members)
        tampered[1]["sha256"] = _sha256("tampered-config")
        res_digest = bbp.validate_backup_archive(
            manifest, tampered, target_board="X10DRU-i+", sensitive_policy=bbp.DEFAULT_SENSITIVE_FIELD_POLICY
        )
        self.assertEqual(res_digest["status"], "rejected")
        self.assertIn("member_digest_mismatch:bmc_config.enc", res_digest["reasons"])

        # 3. Substitute a different board
        res_board = bbp.validate_backup_archive(
            manifest, deepcopy(members), target_board="X9DRi-F", sensitive_policy=bbp.DEFAULT_SENSITIVE_FIELD_POLICY
        )
        self.assertEqual(res_board["status"], "rejected")
        self.assertIn("board_mismatch", res_board["reasons"])

        # 4. Unsupported schema version
        bad_schema_manifest = deepcopy(manifest)
        bad_schema_manifest["schema_version"] = "2.0-unreviewed"
        res_schema = bbp.validate_backup_archive(
            bad_schema_manifest, deepcopy(members), target_board="X10DRU-i+", sensitive_policy=bbp.DEFAULT_SENSITIVE_FIELD_POLICY
        )
        self.assertEqual(res_schema["status"], "rejected")
        self.assertIn("unsupported_schema_version", res_schema["reasons"])

        # 5. Unclassified private field inside archive member
        unclassified_listing = deepcopy(members)
        unclassified_listing[0]["unclassified_fields"] = ["raw_secret_blob"]
        res_unclass = bbp.validate_backup_archive(
            manifest, unclassified_listing, target_board="X10DRU-i+", sensitive_policy=bbp.DEFAULT_SENSITIVE_FIELD_POLICY
        )
        self.assertEqual(res_unclass["status"], "rejected")
        self.assertIn("unclassified_private_fields:manifest.json", res_unclass["reasons"])

    def test_denied_restore_and_separate_actions_remain_isolated(self):
        members = _valid_members()
        manifest = bbp.build_backup_manifest(
            board_identity="X10DRU-i+",
            firmware_version="3.88",
            schema_version="1.0",
            members=members,
            sensitive_policy=bbp.DEFAULT_SENSITIVE_FIELD_POLICY,
        )["manifest"]
        verified = bbp.validate_backup_archive(
            manifest, members, target_board="X10DRU-i+", sensitive_policy=bbp.DEFAULT_SENSITIVE_FIELD_POLICY
        )

        # Denied restore without explicit approval
        denied = bbp.plan_bundle_action(
            "config_restore",
            target_board="X10DRU-i+",
            archive_validation=verified,
            restore_approved=False,
        )
        self.assertEqual(denied["status"], "denied")
        self.assertIn("restore_denied_unapproved", denied["reasons"])
        self.assertFalse(denied["applied"])

        # Factory defaults is always separated into ADM12 disruptive decision
        factory = bbp.plan_bundle_action("factory_defaults", target_board="X10DRU-i+")
        self.assertEqual(factory["status"], "denied")
        self.assertIn("factory_defaults_requires_independent_disruptive_decision", factory["reasons"])

        # Event logging enablement does not bundle backup or restore
        logging_plan = bbp.plan_bundle_action("event_logging_enable")
        self.assertEqual(logging_plan["status"], "planned")
        self.assertFalse(logging_plan["bundles_backup_or_restore"])
        self.assertFalse(logging_plan["executable"])


if __name__ == "__main__":
    unittest.main()
