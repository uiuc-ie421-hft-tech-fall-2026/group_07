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


class RepairRunTest(unittest.TestCase):
    def setUp(self):
        import tempfile
        from test_hub_gateway import GatewayCase, HubApiTest, hub
        from playbook import endpoint_revision

        fixture = GatewayCase()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.media, _, url = HubApiTest.install_boot_media(fixture)
        self.gateway = fixture.service.hub
        self.execute = hub.repair_executor(self.gateway)
        self.cfg = self.gateway.target("x9-lab")
        revision = endpoint_revision(self.cfg)
        self.req = request(target_revision=revision)
        self.req["image"]["url"] = url
        self.req["approval"]["target_revision"] = revision
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.now = 30
        self.open = lambda: repair_plan.RepairRun(directory.name, "approval-1", lambda: self.now)
        self.runbook = self.open()
        plan = self.runbook.prepare(self.req, "previous")
        self.assertEqual(plan["state"], "pending")
        self.approval = dict(plan_id=plan["plan_id"], approval_id="approval-1",
                             actor="operator", approved=True, kind="repair")
        self.power = dict(self.approval, kind="reset", id="reset-1", expires_at=90)
        self.screen = dict(server="x9-lab", target_revision=revision, boot_id="next",
                           source="console", label="rescue_login", observed_at=31)

    def dispatch(self, executor=None):
        return self.runbook.dispatch(self.req, "operator", "operator", self.approval, self.power,
                                     executor or self.execute)

    def resets(self):
        return [call for call in self.media.trace() if call[0] == "power"]

    def test_gateway_waits_for_independent_boot(self):
        result = self.dispatch()
        self.assertEqual(result["state"], "observing")
        self.assertEqual([entry["phase"] for entry in result["evidence"]],
                         ["mount-image", "arm-boot", "power-into-image"])
        self.now = 32
        self.assertEqual(self.open().observe(self.screen)["state"], "verified")
        with self.assertRaises(ValueError):
            self.dispatch()
        self.assertEqual(len(self.resets()), 1)
        self.assertNotIn(self.req["image"]["url"], str(self.open().status()))

    def test_separate_power_approval(self):
        self.power["approved"] = False
        self.assertEqual(self.dispatch()["state"], "denied")
        self.assertEqual(self.media.trace(), [])

    def test_plan_drift_after_review(self):
        self.req["boot"]["efi"] = False
        self.assertEqual(self.dispatch()["state"], "denied")
        self.assertEqual(self.media.trace(), [])

    def test_endpoint_drift(self):
        self.cfg["inventory_id"] = "changed"
        self.assertEqual(self.dispatch()["state"], "unknown")
        self.assertFalse(self.resets())
        self.assertFalse(self.media.inserted)

    def test_takeover_while_waiting(self):
        self.dispatch()
        self.open().takeover("alice")
        self.now = 32
        self.assertEqual(self.runbook.observe(self.screen)["state"], "taken_over")
        self.assertEqual(len(self.resets()), 1)

    def test_stops_before_next_write_on_takeover(self):
        original = self.media.mount_virtual_media

        def take(image):
            result = original(image)
            self.open().takeover("alice")
            return result

        self.media.mount_virtual_media = take
        self.assertEqual(self.dispatch()["state"], "taken_over")
        self.assertEqual(self.media.trace()[-1][0], "mount")

    def test_wrong_screen_is_not_success(self):
        self.dispatch()
        self.now = 32
        self.assertEqual(self.open().observe(dict(self.screen, server="other"))["state"], "unknown")

    def test_stale_screen(self):
        self.dispatch()
        self.now = 32
        self.assertEqual(self.open().observe(dict(self.screen, boot_id="previous"))["state"], "unknown")

    def test_expired_window(self):
        self.dispatch()
        self.now = 330
        self.assertEqual(self.open().status()["reason"], "timeout")
        self.assertEqual(self.runbook.observe(self.screen)["state"], "unknown")

    def test_lost_power_reply_preserves_media(self):
        self.media.fail_power = True
        result = self.dispatch()
        self.assertEqual(result["state"], "unknown")
        self.assertEqual(result["rollback"], "left_inserted_after_uncertain_power")
        self.assertTrue(self.media.inserted)
        with self.assertRaises(ValueError):
            self.dispatch()
        self.assertEqual(len(self.resets()), 1)

    def test_failed_arm_ejects_only_our_new_media(self):
        self.media.fail_boot = True
        self.assertEqual(self.dispatch()["state"], "unknown")
        self.assertIn(("unmount",), self.media.trace())
        self.assertFalse(self.resets())

    def test_restart_after_dispatch_can_only_observe(self):
        def crash(*args):
            self.execute(*args)
            raise SystemExit()

        with self.assertRaises(SystemExit):
            self.dispatch(crash)
        self.runbook = self.open()
        self.assertEqual(self.runbook.status()["state"], "dispatched")
        with self.assertRaises(ValueError):
            self.dispatch()
        self.now = 32
        self.assertEqual(self.runbook.observe(self.screen)["state"], "verified")
        self.assertEqual(len(self.resets()), 1)

    def test_takeover_prevents_rollback_after_lost_mount_reply(self):
        original = self.media.mount_virtual_media

        def lose_reply(image):
            original(image)
            self.open().takeover("operator")
            raise TimeoutError()

        self.media.mount_virtual_media = lose_reply
        self.assertEqual(self.dispatch()["state"], "taken_over")
        self.assertEqual(self.media.trace()[-1][0], "mount")

    def test_reset_cannot_turn_into_power_on(self):
        self.media.state = "off"
        self.assertEqual(self.dispatch()["state"], "unknown")
        self.assertEqual(self.media.trace(), [("power_state", "off")])


if __name__ == "__main__":
    unittest.main()
