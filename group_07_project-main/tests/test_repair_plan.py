"""Preview-only repair-image planning; no device or executor is involved."""

import inspect
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services/kvm-hub"))
import repair_plan  # noqa: E402


DIGEST = "a" * 64
OTHER_DIGEST = "b" * 64


def request(**changes):
    value = {
        "server": "x9-lab",
        "target_revision": "endpoint-rev-1",
        "image": {"name": "rescue.iso", "url": "https://images.example/rescue.iso", "sha256": DIGEST},
        "boot": {"method": "virtual-media-cdrom", "efi": True, "persistent": False,
                 "expect_label": "rescue_login", "timeout_seconds": 300},
        "approval": {"id": "approval-1", "server": "x9-lab", "target_revision": "endpoint-rev-1",
                     "image_sha256": DIGEST, "boot_method": "virtual-media-cdrom", "expires_at": 120},
        "capabilities": {"virtual_media": True, "boot_device": True, "power": True},
        "allowed_images": {"rescue.iso": DIGEST},
        "now": 30,
    }
    for key, replacement in changes.items():
        value[key] = replacement
    return value


class RepairPlanTest(unittest.TestCase):
    def test_valid_preview_is_bounded_stable_and_device_free(self):
        first = repair_plan.build_repair_preview(request())
        second = repair_plan.build_repair_preview(request())
        self.assertEqual(first["state"], "ready")
        self.assertEqual(first["review_reasons"], [])
        self.assertEqual(first["plan_id"], second["plan_id"])
        upper = request()
        upper["image"] = dict(upper["image"], sha256=DIGEST.upper())
        upper["allowed_images"] = {"rescue.iso": DIGEST.upper()}
        self.assertEqual(repair_plan.build_repair_preview(upper)["plan_id"], first["plan_id"])
        self.assertEqual(first["impact"], {"name": "repair-image-boot", "level": "control", "destructive": True})
        self.assertEqual(first["device_calls"], 0)
        self.assertEqual([phase["kind"] for phase in first["phases"]], ["mount", "arm", "power", "observe"])
        self.assertEqual(first["phases"][1]["args"]["persistent"], False)
        self.assertEqual(first["approval"]["id"], "approval-1")
        self.assertTrue(first["approval"]["separate_from_preview"])
        self.assertIn("exact plan_id", first["approval_boundary"]["manual_checkpoint"])
        self.assertEqual(list(inspect.signature(repair_plan.build_repair_preview).parameters), ["request"])

    def test_image_bytes_change_under_the_same_name_blocks_approval(self):
        changed = request()
        changed["image"] = dict(changed["image"], sha256=OTHER_DIGEST)
        changed["allowed_images"] = {"rescue.iso": OTHER_DIGEST}
        result = repair_plan.build_repair_preview(changed)
        self.assertEqual(result["state"], "blocked")
        self.assertIn("image_drift", result["review_reasons"])
        self.assertEqual(result["image"]["sha256"], OTHER_DIGEST)

    def test_allowlist_mismatch_also_blocks_image_substitution(self):
        changed = request(allowed_images={"rescue.iso": OTHER_DIGEST})
        result = repair_plan.build_repair_preview(changed)
        self.assertEqual(result["state"], "blocked")
        self.assertIn("image_drift", result["review_reasons"])

    def test_each_required_boot_capability_is_required(self):
        for capability in ("virtual_media", "boot_device", "power"):
            with self.subTest(capability=capability):
                capabilities = {"virtual_media": True, "boot_device": True, "power": True}
                capabilities[capability] = False
                result = repair_plan.build_repair_preview(request(capabilities=capabilities))
                self.assertEqual(result["state"], "blocked")
                self.assertIn("missing_capability_" + capability, result["review_reasons"])

    def test_unknown_reordered_or_missing_steps_block_the_fixed_plan(self):
        for steps, reason in ((["mount", "arm", "power", "observe", "flash_bios"], "unknown_step"),
                              (["arm", "mount", "power", "observe"], "reordered_or_missing_step"),
                              (["mount", "arm", "power"], "reordered_or_missing_step")):
            with self.subTest(steps=steps):
                result = repair_plan.build_repair_preview(request(steps=steps))
                self.assertEqual(result["state"], "blocked")
                self.assertIn(reason, result["review_reasons"])

    def test_expired_or_malformed_approval_time_blocks(self):
        expired = request()
        expired["approval"] = dict(expired["approval"], expires_at=30)
        result = repair_plan.build_repair_preview(expired)
        self.assertEqual(result["state"], "blocked")
        self.assertIn("approval_expired", result["review_reasons"])
        malformed = request()
        malformed["approval"] = dict(malformed["approval"], expires_at="soon")
        result = repair_plan.build_repair_preview(malformed)
        self.assertEqual(result["state"], "blocked")
        self.assertIn("invalid_approval_time", result["review_reasons"])

    def test_unrelated_target_or_target_revision_drift_blocks(self):
        unrelated = request()
        unrelated["approval"] = dict(unrelated["approval"], server="x10-db")
        result = repair_plan.build_repair_preview(unrelated)
        self.assertEqual(result["state"], "blocked")
        self.assertIn("unrelated_target", result["review_reasons"])
        drift = request()
        drift["approval"] = dict(drift["approval"], target_revision="endpoint-rev-2")
        result = repair_plan.build_repair_preview(drift)
        self.assertEqual(result["state"], "blocked")
        self.assertIn("target_changed", result["review_reasons"])

    def test_unavailable_or_persistent_boot_method_blocks(self):
        result = repair_plan.build_repair_preview(request(boot={"method": "local-disk", "efi": True, "persistent": False}))
        self.assertEqual(result["state"], "blocked")
        self.assertIn("unavailable_boot_method", result["review_reasons"])
        persistent = request()
        persistent["boot"] = dict(persistent["boot"], persistent=True)
        result = repair_plan.build_repair_preview(persistent)
        self.assertEqual(result["state"], "blocked")
        self.assertIn("persistent_boot_not_allowed", result["review_reasons"])
        self.assertEqual(result["phases"][1]["args"]["persistent"], True)

    def test_driver_spy_is_never_touched_even_for_a_valid_preview(self):
        class DriverSpy:
            def __getattr__(self, name):
                raise AssertionError(f"preview invoked device attribute {name}")

        attempted = request(driver=DriverSpy())
        result = repair_plan.build_repair_preview(attempted)
        self.assertEqual(result["state"], "ready")
        self.assertEqual(result["device_calls"], 0)

    def test_observable_recovery_and_uncertain_power_boundary_are_explicit(self):
        result = repair_plan.build_repair_preview(request())
        self.assertIn("rescue_login is observed", result["phases"][3]["success_observation"])
        self.assertIn("do not retry automatically", result["recovery"]["uncertain_power"])
        self.assertEqual(result["recovery"]["failure_owner"], "operator")
        self.assertEqual(len(result["recovery"]["observable_criteria"]), 4)


if __name__ == "__main__":
    unittest.main()
