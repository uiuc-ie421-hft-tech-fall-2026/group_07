"""USB profile changes against a disposable ConfigFS-shaped directory."""

import importlib.util
import io
import json
import os
from contextlib import ExitStack
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/usb_gadget_apply.py"
spec = importlib.util.spec_from_file_location("usb_gadget_apply", SCRIPT)
profiles = importlib.util.module_from_spec(spec)
spec.loader.exec_module(profiles)


class UsbProfilesTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "pikvm"
        (self.root / "configs/c.1").mkdir(parents=True)
        for name in ("hid.usb0", "hid.usb1", "mass_storage.usb0"):
            (self.root / "functions" / name).mkdir(parents=True)
            (self.root / "configs/c.1" / name).symlink_to(self.root / "functions" / name)
        (self.root / "functions/mass_storage.usb0/lun.0").mkdir()
        (self.root / "functions/mass_storage.usb0/lun.0/file").write_text("")
        (self.root / "UDC").write_text("test-udc")

    def links(self):
        return sorted(name for name in profiles.MANAGED
                      if (self.root / "configs/c.1" / name).is_symlink())

    def test_plan_is_read_only_and_refuses_a_mounted_image(self):
        before = self.links()
        state = profiles.plan(self.root, "netboot")
        self.assertEqual(state["bound_udc"], "test-udc")
        self.assertEqual(state["network_configuration"], "unchanged")
        self.assertEqual(self.links(), before)
        self.assertFalse((self.root / "functions/ncm.usb0").exists())
        (self.root / "functions/mass_storage.usb0/lun.0/file").write_text("/images/rescue.iso")
        with self.assertRaisesRegex(ValueError, "eject"):
            profiles.plan(self.root, "netboot")

    def test_opt_in_switch_preserves_hid_and_does_not_enable_network(self):
        restarted = []
        state = profiles.apply(self.root, "netboot", modprobe=lambda: None,
                               restart=lambda: restarted.append(True))
        self.assertEqual(self.links(), ["hid.usb0", "hid.usb1", "ncm.usb0"])
        self.assertEqual(state["network_configuration"], "unchanged")
        self.assertEqual((self.root / "UDC").read_text(), "test-udc")
        self.assertEqual(restarted, [True])
        profiles.apply(self.root, "full", restart=lambda: restarted.append(True))
        self.assertEqual(self.links(), sorted(profiles.FUNCTIONS["full"]))

    def test_failed_bind_restores_original_links_and_udc(self):
        original = Path.write_text
        failed = [False]
        udc = self.root / "UDC"

        def write(path, data, *args, **kwargs):
            if path == udc and data == "test-udc" and not failed[0]:
                failed[0] = True
                raise OSError("endpoint exhaustion")
            return original(path, data, *args, **kwargs)

        with patch.object(Path, "write_text", write):
            with self.assertRaisesRegex(OSError, "endpoint exhaustion"):
                profiles.apply(self.root, "full", modprobe=lambda: None)
        self.assertEqual(self.links(), ["hid.usb0", "hid.usb1", "mass_storage.usb0"])
        self.assertEqual(udc.read_text(), "test-udc")
        self.assertFalse((self.root / "functions/ncm.usb0").exists())



    def fail_once(self, method, predicate):
        original = getattr(Path, method)
        fired = []
        def wrapper(path, *args, **kwargs):
            if not fired and predicate(path, *args):
                fired.append(True)
                raise OSError("injected transition failure")
            return original(path, *args, **kwargs)
        return patch.object(Path, method, wrapper), fired

    def assert_profile(self, profile):
        self.assertEqual(self.links(), sorted(profiles.FUNCTIONS[profile]))
        self.assertEqual((self.root / "UDC").read_text(), "test-udc")

    def test_every_profile_pair_including_no_ops(self):
        restarts = []
        restart = lambda: restarts.append(True)
        for source in profiles.FUNCTIONS:
            for destination in profiles.FUNCTIONS:
                with self.subTest(source=source, destination=destination):
                    profiles.apply(self.root, source, modprobe=lambda: None, restart=restart)
                    before = len(restarts)
                    result = profiles.apply(self.root, destination, modprobe=lambda: None, restart=restart)
                    self.assertEqual(result["current_profile"], destination)
                    self.assertEqual(self.links(), sorted(profiles.FUNCTIONS[destination]))
                    self.assertEqual((self.root / "UDC").read_text(), "test-udc")
                    if source == destination:
                        self.assertFalse(result["changed"])
                        self.assertEqual(result["hid_descriptor_reopen"], "not_needed")
                        self.assertEqual(len(restarts), before)
                    else:
                        self.assertTrue(result["changed"])
                        self.assertFalse(result["no_op"])
                        self.assertEqual(result["previous_profile"], source)
                        self.assertEqual(result["transition"], f"{source}->{destination}")
                        self.assertEqual(result["hid_descriptor_reopen"], "web_restart")
                        self.assertEqual(len(restarts), before + 1)

    def test_noop_does_not_write_udc_or_restart(self):
        original = Path.write_text
        writes = []
        udc = self.root / "UDC"
        def write(path, data, *args, **kwargs):
            if path == udc:
                writes.append(data)
            return original(path, data, *args, **kwargs)
        restarted = []
        with patch.object(Path, "write_text", write):
            result = profiles.apply(self.root, "kvm", restart=lambda: restarted.append(True))
        self.assertFalse(result["changed"])
        self.assertEqual(writes, [])
        self.assertEqual(restarted, [])

    def test_removing_ncm_carries_the_operator_network_warning(self):
        profiles.apply(self.root, "netboot", modprobe=lambda: None)
        state = profiles.plan(self.root, "kvm")
        self.assertEqual(state["network_dependency"], "possible_active_use_unknown")
        self.assertIn("removes the target network device", state["network_dependency_warning"])
        self.assertIn("rescue root", state["network_dependency_warning"])
        result = profiles.apply(self.root, "kvm")
        self.assertEqual(result["network_dependency"], "possible_active_use_unknown")
        self.assertIn("removes the target network device", result["network_dependency_warning"])
        self.assertIsNone(profiles.plan(self.root, "full")["network_dependency_warning"])

    def test_missing_required_function_is_refused_before_any_disconnect(self):
        profiles.apply(self.root, "netboot", modprobe=lambda: None)
        # mass_storage is not linked in netboot, so removing its function must not affect the source profile.
        (self.root / "functions/mass_storage.usb0/lun.0/file").unlink()
        (self.root / "functions/mass_storage.usb0/lun.0").rmdir()
        (self.root / "functions/mass_storage.usb0").rmdir()
        original = Path.write_text
        writes = []
        udc = self.root / "UDC"
        def write(path, data, *args, **kwargs):
            if path == udc:
                writes.append(data)
            return original(path, data, *args, **kwargs)
        with patch.object(Path, "write_text", write):
            with self.assertRaisesRegex(ValueError, "mass_storage"):
                profiles.apply(self.root, "full")
        self.assertEqual(writes, [])
        self.assert_profile("netboot")

    def test_attached_image_blocks_apply_before_any_disconnect(self):
        original = Path.write_text
        writes = []
        udc = self.root / "UDC"
        def write(path, data, *args, **kwargs):
            if path == udc:
                writes.append(data)
            return original(path, data, *args, **kwargs)
        (self.root / "functions/mass_storage.usb0/lun.0/file").write_text("/images/rescue.iso")
        noop = profiles.apply(self.root, "kvm")
        self.assertFalse(noop["changed"])
        self.assertTrue(noop["active_media"])
        with patch.object(Path, "write_text", write):
            for destination in ("netboot", "full"):
                with self.subTest(destination=destination):
                    with self.assertRaisesRegex(ValueError, "eject"):
                        profiles.apply(self.root, destination, modprobe=lambda: None)
        self.assertEqual(writes, [])
        self.assert_profile("kvm")

    def test_create_ncm_failure_needs_no_rollback_and_disconnects_nothing(self):
        patcher, fired = self.fail_once("mkdir", lambda path, *args: path.name == "ncm.usb0")
        original = Path.write_text
        writes = []
        udc = self.root / "UDC"
        def write(path, data, *args, **kwargs):
            if path == udc:
                writes.append(data)
            return original(path, data, *args, **kwargs)
        with patcher, patch.object(Path, "write_text", write):
            with self.assertRaises(profiles.ProfileApplyError) as raised:
                profiles.apply(self.root, "netboot", modprobe=lambda: None)
        self.assertTrue(fired)
        self.assertEqual(raised.exception.stage, "create_ncm")
        self.assertFalse(raised.exception.recovery_needed)
        self.assertEqual(writes, [])
        self.assert_profile("kvm")

    def test_unbind_unlink_link_and_bind_failures_restore_the_source_profile(self):
        udc = self.root / "UDC"
        config = self.root / "configs/c.1"
        cases = [
            ("unbind", "write_text", lambda path, data="", *args: path == udc and data == "", "kvm", "netboot"),
            ("unlink_old_functions", "unlink", lambda path, *args: path == config / "hid.usb0", "kvm", "netboot"),
            ("link_new_functions", "symlink_to", lambda path, *args: path == config / "mass_storage.usb0", "netboot", "full"),
            ("bind", "write_text", lambda path, data="", *args: path == udc and data == "test-udc", "kvm", "netboot"),
        ]
        for stage, method, predicate, source, destination in cases:
            with self.subTest(stage=stage):
                profiles.apply(self.root, source, modprobe=lambda: None)
                patcher, fired = self.fail_once(method, predicate)
                with patcher:
                    with self.assertRaises(profiles.ProfileApplyError) as raised:
                        profiles.apply(self.root, destination, modprobe=lambda: None)
                self.assertTrue(fired)
                self.assertEqual(raised.exception.stage, stage)
                self.assertFalse(raised.exception.recovery_needed)
                self.assert_profile(source)

    def test_rollback_restores_links_under_configfs_target_rules(self):
        # ConfigFS resolves a new target against the working directory, but reads
        # it back relative to the folder holding the link.
        def configfs_symlink_to(link, target, target_is_directory=False):
            function = Path(target).resolve()
            if not function.is_dir():
                raise FileNotFoundError(f"no such ConfigFS function: {target}")
            os.symlink(os.path.relpath(function, link.parent.resolve()), link)

        config = self.root / "configs/c.1"
        # A link's own name need not match the name of its function.
        wanted = {"hid.usb0": "hid.usb0", "hid.usb1": "hid.usb1",
                  "mass_storage.usb0": "mass_storage.usb1"}
        (self.root / "functions/mass_storage.usb1").mkdir()
        for name, function in wanted.items():
            (config / name).unlink()
            configfs_symlink_to(config / name, self.root / "functions" / function)
        patcher, fired = self.fail_once(
            "write_text", lambda path, data="", *args: path == self.root / "UDC" and data == "test-udc")
        with patcher, patch.object(Path, "symlink_to", configfs_symlink_to):
            with self.assertRaises(profiles.ProfileApplyError) as raised:
                profiles.apply(self.root, "full", modprobe=lambda: None)
        self.assertTrue(fired)
        self.assertEqual(raised.exception.stage, "bind")
        self.assertFalse(raised.exception.recovery_needed, str(raised.exception))
        self.assert_profile("kvm")
        self.assertEqual({name: (config / name).resolve().name for name in self.links()}, wanted)

    def test_rollback_unwind_order_is_deterministic(self):
        profiles.apply(self.root, "netboot", modprobe=lambda: None)
        udc = self.root / "UDC"
        config = self.root / "configs/c.1"
        events = []
        original_write = Path.write_text
        original_unlink = Path.unlink
        original_symlink = Path.symlink_to
        original_mkdir = Path.mkdir
        failed = []
        def write(path, data="", *args, **kwargs):
            if path == udc:
                events.append(("udc", data))
            return original_write(path, data, *args, **kwargs)
        def unlink(path, *args, **kwargs):
            if path.parent == config:
                events.append(("unlink", path.name))
            return original_unlink(path, *args, **kwargs)
        def symlink(path, target, *args, **kwargs):
            if path.parent == config:
                events.append(("link", path.name))
            if path == config / "mass_storage.usb0" and not failed:
                failed.append(True)
                raise OSError("injected link failure")
            return original_symlink(path, target, *args, **kwargs)
        def mkdir(path, *args, **kwargs):
            if path.name == "ncm.usb0":
                events.append(("create", path.name))
            return original_mkdir(path, *args, **kwargs)
        with ExitStack() as stack:
            stack.enter_context(patch.object(Path, "write_text", write))
            stack.enter_context(patch.object(Path, "unlink", unlink))
            stack.enter_context(patch.object(Path, "symlink_to", symlink))
            stack.enter_context(patch.object(Path, "mkdir", mkdir))
            with self.assertRaises(profiles.ProfileApplyError):
                profiles.apply(self.root, "full")
        self.assertEqual(events, [
            ("udc", ""),
            ("unlink", "hid.usb0"), ("unlink", "hid.usb1"), ("unlink", "ncm.usb0"),
            ("link", "hid.usb0"), ("link", "hid.usb1"), ("link", "mass_storage.usb0"),
            ("udc", ""),
            ("unlink", "hid.usb0"), ("unlink", "hid.usb1"),
            ("link", "hid.usb0"), ("link", "hid.usb1"), ("link", "ncm.usb0"),
            ("udc", "test-udc"),
        ])
        self.assert_profile("netboot")

    def test_failed_web_restart_restores_old_profile(self):
        attempts = []
        def restart():
            attempts.append(True)
            if len(attempts) == 1:
                raise OSError("web did not restart")
        with self.assertRaisesRegex(OSError, "web did not restart"):
            profiles.apply(self.root, "netboot", modprobe=lambda: None, restart=restart)
        self.assert_profile("kvm")
        self.assertEqual(len(attempts), 2)

    def test_rollback_restart_failure_is_explicit_recovery_needed(self):
        attempts = []
        def restart():
            attempts.append(True)
            raise OSError("restart unavailable")
        with self.assertRaises(profiles.ProfileApplyError) as raised:
            profiles.apply(self.root, "netboot", modprobe=lambda: None, restart=restart)
        self.assertEqual(raised.exception.stage, "reopen_hid")
        self.assertTrue(raised.exception.recovery_needed)
        self.assertIn("manual USB gadget recovery", str(raised.exception))
        self.assertEqual(len(attempts), 2)
        self.assert_profile("kvm")

    def test_unmanaged_active_function_is_accurate_and_blocks_before_disconnect(self):
        acm_function = self.root / "functions" / profiles.ACM_FUNCTION
        acm_function.mkdir()
        (self.root / "configs/c.1" / profiles.ACM_FUNCTION).symlink_to(acm_function)
        state = profiles.plan(self.root, "kvm")
        self.assertEqual(state["current_profile"], "custom")
        self.assertFalse(state["no_op"])
        self.assertEqual(state["current"], sorted(profiles.FUNCTIONS["kvm"] + (profiles.ACM_FUNCTION,)))
        self.assertEqual(state["managed_functions"], sorted(profiles.FUNCTIONS["kvm"]))
        self.assertEqual(state["unmanaged_functions"], [profiles.ACM_FUNCTION])
        self.assertTrue(state["apply_blocked"])
        self.assertIn(profiles.ACM_FUNCTION, state["apply_block_reason"])
        original = Path.write_text
        writes = []
        udc = self.root / "UDC"
        def write(path, data, *args, **kwargs):
            if path == udc:
                writes.append(data)
            return original(path, data, *args, **kwargs)
        with patch.object(Path, "write_text", write):
            with self.assertRaisesRegex(ValueError, "custom composition"):
                profiles.apply(self.root, "kvm", modprobe=lambda: None)
        self.assertEqual(writes, [])
        self.assertTrue((self.root / "configs/c.1" / profiles.ACM_FUNCTION).is_symlink())
        self.assertEqual((self.root / "UDC").read_text(), "test-udc")

    def test_unlinked_unmanaged_function_is_inert_inventory_not_active_composition(self):
        (self.root / "functions" / profiles.ACM_FUNCTION).mkdir()
        state = profiles.plan(self.root, "kvm")
        self.assertEqual(state["current_profile"], "kvm")
        self.assertTrue(state["no_op"])
        self.assertEqual(state["unmanaged_functions"], [])
        result = profiles.apply(self.root, "kvm")
        self.assertFalse(result["changed"])

    def capable_controller(self, **endpoints):
        values = {"interrupt_in": 4, "interrupt_out": 2, "bulk_in": 3, "bulk_out": 3}
        values.update(endpoints)
        return {"endpoints": values, "functions": {profiles.ACM_FUNCTION: True}}

    def test_acm_preview_is_disabled_read_only_and_preserves_original_profile(self):
        before = self.links()
        (self.root / "functions" / profiles.ACM_FUNCTION).mkdir()
        result = profiles.acm_assessment(self.root, self.capable_controller())
        self.assertFalse(result["enabled"])
        self.assertFalse(result["apply_supported"])
        self.assertEqual(result["decision"], "preview_feasible_hardware_unverified")
        self.assertEqual(result["endpoint_budget"]["required"],
                         {"interrupt_in": 4, "interrupt_out": 2, "bulk_in": 3, "bulk_out": 3})
        self.assertEqual(result["endpoint_budget"]["pressure"],
                         {"interrupt_in": "4/4", "interrupt_out": "2/2", "bulk_in": "3/3", "bulk_out": "3/3"})
        self.assertEqual(result["endpoint_budget"]["result"], "sufficient")
        self.assertFalse(result["console_ownership"]["shell_attached"])
        self.assertFalse(result["console_ownership"]["hub_shell_attached"])
        self.assertIn("never BMC SOL evidence", result["console_ownership"]["evidence_boundary"])
        acm = next(row for row in result["descriptor_plan"] if row["function"] == profiles.ACM_FUNCTION)
        self.assertEqual(acm["endpoints"], {"interrupt_in": 1, "bulk_in": 1, "bulk_out": 1})
        self.assertIn("no login service", acm["interfaces"])
        self.assertEqual(result["current_profile"], "kvm")
        self.assertTrue(result["original_profile_preserved"])
        self.assertFalse(result["rollback_required"])
        self.assertEqual(result["rollback_plan"]["restore_profile"], "kvm")
        self.assertEqual(result["rollback_plan"]["restore_functions"], before)
        self.assertEqual(result["rollback_plan"]["restore_udc"], "test-udc")
        self.assertFalse(result["rollback_plan"]["executed"])
        self.assertEqual(result["serial_login_services"], "unchanged_not_inspected")
        self.assertEqual(self.links(), before)
        self.assertFalse((self.root / "configs/c.1" / profiles.ACM_FUNCTION).exists())
        self.assertEqual((self.root / "UDC").read_text(), "test-udc")
        for profile in profiles.FUNCTIONS:
            self.assertIn(profile, result["function_table"])

    def test_acm_preview_preserves_unmanaged_functions_in_rollback_inventory(self):
        profiles.apply(self.root, "full", modprobe=lambda: None)
        acm_function = self.root / "functions" / profiles.ACM_FUNCTION
        acm_function.mkdir()
        (self.root / "configs/c.1" / profiles.ACM_FUNCTION).symlink_to(acm_function)
        result = profiles.acm_assessment(self.root, self.capable_controller())
        expected = sorted(profiles.FUNCTIONS["full"] + (profiles.ACM_FUNCTION,))
        self.assertEqual(result["current"], expected)
        self.assertEqual(result["current_profile"], "custom")
        self.assertEqual(result["unmanaged_functions"], [profiles.ACM_FUNCTION])
        self.assertEqual(result["rollback_plan"]["restore_profile"], "custom")
        self.assertEqual(result["rollback_plan"]["restore_functions"], expected)
        self.assertEqual(result["rollback_plan"]["unmanaged_functions"], [profiles.ACM_FUNCTION])
        self.assertFalse(result["rollback_plan"]["inventory_complete"])

    def test_acm_preview_with_a_controller_fixture_does_not_require_a_configured_gadget(self):
        missing = Path(self.temp.name) / "no-such-gadget"
        result = profiles.acm_assessment(missing, self.capable_controller())
        self.assertEqual(result["decision"], "preview_feasible_hardware_unverified")
        self.assertEqual(result["endpoint_budget"]["result"], "sufficient")
        self.assertFalse(result["gadget_available"])
        self.assertEqual(result["current_profile"], "unknown")
        self.assertIsNone(result["rollback_plan"])
        self.assertEqual(result["live_usb_controller"], "unchanged")

    def test_acm_preview_blocks_an_insufficient_endpoint_fixture_without_mutation(self):
        before = self.links()
        fitting = self.capable_controller()["endpoints"]
        for kind, fitting_count in fitting.items():
            with self.subTest(kind=kind):
                controller = self.capable_controller(**{kind: fitting_count - 1})
                result = profiles.acm_assessment(self.root, controller)
                self.assertEqual(result["decision"], "infeasible_insufficient_endpoints")
                self.assertEqual(result["endpoint_budget"]["result"], "insufficient")
                self.assertEqual(result["endpoint_budget"]["shortfalls"], [kind])
                self.assertEqual(self.links(), before)
                self.assertEqual((self.root / "UDC").read_text(), "test-udc")

    def test_acm_preview_blocks_an_unsupported_function_without_mutation(self):
        before = self.links()
        controller = self.capable_controller()
        controller["functions"][profiles.ACM_FUNCTION] = False
        result = profiles.acm_assessment(self.root, controller)
        self.assertEqual(result["decision"], "unsupported_function")
        self.assertEqual(result["function_state"], "unsupported")
        self.assertFalse(result["enabled"])
        self.assertEqual(self.links(), before)

    def test_acm_preview_reports_missing_controller_and_function_data_as_unknown(self):
        result = profiles.acm_assessment(self.root)
        self.assertEqual(result["decision"], "unknown_hardware_capability")
        self.assertEqual(result["function_state"], "unknown")
        self.assertEqual(result["endpoint_budget"]["result"], "unknown")
        self.assertEqual(result["endpoint_budget"]["pressure"]["interrupt_in"], "4/unknown")

    def test_acm_preview_after_netboot_needs_no_original_profile_rollback(self):
        profiles.apply(self.root, "netboot", modprobe=lambda: None)
        before = self.links()
        result = profiles.acm_assessment(self.root, self.capable_controller())
        self.assertEqual(result["current_profile"], "netboot")
        self.assertEqual(result["rollback_state"], "not_applicable_preview_is_read_only")
        self.assertEqual(self.links(), before)
        self.assert_profile("netboot")

    def test_acm_apply_and_cli_plan_are_explicitly_separated(self):
        with patch("sys.stderr", new=io.StringIO()) as stderr:
            with self.assertRaises(SystemExit) as raised:
                profiles.main([profiles.ACM_PROFILE, "--apply", "--root", str(self.root)])
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("disabled read-only assessment", stderr.getvalue())
        fixture = self.root / "controller.json"
        fixture.write_text(json.dumps(self.capable_controller()))
        (self.root / "functions" / profiles.ACM_FUNCTION).mkdir(exist_ok=True)
        with patch("sys.stdout", new=io.StringIO()) as stdout:
            self.assertEqual(profiles.main([profiles.ACM_PROFILE, "--root", str(self.root),
                                            "--controller-json", str(fixture)]), 0)
        result = json.loads(stdout.getvalue())
        self.assertEqual(result["profile"], profiles.ACM_PROFILE)
        self.assertFalse(result["enabled"])

    def test_caller_owned_descriptor_reopen_is_explicit(self):
        result = profiles.apply(self.root, "netboot", modprobe=lambda: None)
        self.assertEqual(result["hid_descriptor_reopen"], "caller_required")

    def make_dual_luns(self):
        base = self.root / "functions/mass_storage.usb0"
        (base / "lun.1").mkdir()
        for index in (0, 1):
            lun = base / f"lun.{index}"
            (lun / "ro").write_text("1")
            (lun / "removable").write_text("1")
            (lun / "cdrom").write_text("0")
            (lun / "file").write_text("")

    def media_files(self):
        first = Path(self.temp.name) / "fixture-a.iso"
        second = Path(self.temp.name) / "fixture-b.iso"
        first.write_bytes(b"first fixture")
        second.write_bytes(b"second fixture")
        return first, second

    def unbind(self):
        (self.root / "UDC").write_text("")

    def rebind(self):
        (self.root / "UDC").write_text("test-udc")

    def test_single_lun_media_request_remains_backward_compatible(self):
        first, _ = self.media_files()
        self.unbind()
        result = profiles.apply_lun_media_fixture(self.root, str(first))
        self.assertTrue(result["applied"])
        self.assertFalse(result["multi_lun"])
        self.assertEqual((self.root / "functions/mass_storage.usb0/lun.0/file").read_text(), str(first))

    def test_dual_luns_attach_and_eject_independently(self):
        self.make_dual_luns()
        first, second = self.media_files()
        self.unbind()
        result = profiles.apply_lun_media_fixture(self.root, {0: str(first), 1: str(second)})
        self.assertTrue(result["applied"])
        self.assertTrue(result["multi_lun"])
        self.rebind()
        base = self.root / "functions/mass_storage.usb0"
        self.assertEqual((base / "lun.0/file").read_text(), str(first))
        self.assertEqual((base / "lun.1/file").read_text(), str(second))
        self.unbind()
        profiles.apply_lun_media_fixture(self.root, {0: ""})
        self.rebind()
        self.assertEqual((base / "lun.0/file").read_text(), "")
        self.assertEqual((base / "lun.1/file").read_text(), str(second))
        state = profiles.mass_storage_luns(self.root)[1]
        self.assertTrue(state["ro"])
        self.assertTrue(state["removable"])
        self.assertFalse(state["cdrom"])

    def test_dual_lun_requires_an_explicit_index(self):
        self.make_dual_luns()
        first, _ = self.media_files()
        with self.assertRaisesRegex(ValueError, "explicit LUN index"):
            profiles.plan_lun_media(self.root, str(first))

    def test_dual_lun_rejects_aliases_before_any_write(self):
        self.make_dual_luns()
        first, _ = self.media_files()
        alias = Path(self.temp.name) / "alias-to-a.iso"
        alias.symlink_to(first)
        self.unbind()
        with self.assertRaisesRegex(ValueError, "same backing file"):
            profiles.apply_lun_media_fixture(self.root, {0: str(first), 1: str(alias)})
        base = self.root / "functions/mass_storage.usb0"
        self.assertEqual((base / "lun.0/file").read_text(), "")
        self.assertEqual((base / "lun.1/file").read_text(), "")

    def test_dual_lun_rejects_alias_of_already_attached_medium(self):
        self.make_dual_luns()
        first, _ = self.media_files()
        alias = Path(self.temp.name) / "alias-to-a.iso"
        alias.symlink_to(first)
        base = self.root / "functions/mass_storage.usb0"
        (base / "lun.0/file").write_text(str(first))
        self.unbind()
        with self.assertRaisesRegex(ValueError, "same backing file"):
            profiles.apply_lun_media_fixture(self.root, {1: str(alias)})
        self.assertEqual((base / "lun.1/file").read_text(), "")

    def test_dual_lun_rejects_hard_link_of_already_attached_medium_in_partial_request(self):
        self.make_dual_luns()
        first, _ = self.media_files()
        alias = Path(self.temp.name) / "hard-link-to-a.iso"
        alias.hardlink_to(first)
        base = self.root / "functions/mass_storage.usb0"
        (base / "lun.0/file").write_text(str(first))
        self.unbind()
        with self.assertRaisesRegex(ValueError, "same backing file"):
            profiles.apply_lun_media_fixture(self.root, {1: str(alias)})
        self.assertEqual((base / "lun.0/file").read_text(), str(first))
        self.assertEqual((base / "lun.1/file").read_text(), "")

    def test_retained_missing_medium_fails_closed_before_any_write(self):
        self.make_dual_luns()
        first, _ = self.media_files()
        missing = Path(self.temp.name) / "missing-existing.iso"
        base = self.root / "functions/mass_storage.usb0"
        (base / "lun.0/file").write_text(str(missing))
        self.unbind()
        with self.assertRaisesRegex(ValueError, "absent"):
            profiles.apply_lun_media_fixture(self.root, {1: str(first)})
        self.assertEqual((base / "lun.0/file").read_text(), str(missing))
        self.assertEqual((base / "lun.1/file").read_text(), "")

    def test_absent_medium_is_rejected_before_any_write(self):
        self.make_dual_luns()
        first, _ = self.media_files()
        missing = Path(self.temp.name) / "missing.iso"
        self.unbind()
        with self.assertRaisesRegex(ValueError, "absent"):
            profiles.apply_lun_media_fixture(self.root, {0: str(first), 1: str(missing)})
        base = self.root / "functions/mass_storage.usb0"
        self.assertEqual((base / "lun.0/file").read_text(), "")
        self.assertEqual((base / "lun.1/file").read_text(), "")

    def test_bound_gadget_rejects_media_writes(self):
        self.make_dual_luns()
        first, _ = self.media_files()
        with self.assertRaisesRegex(ValueError, "unbind"):
            profiles.apply_lun_media_fixture(self.root, {0: str(first)})
        self.assertEqual((self.root / "functions/mass_storage.usb0/lun.0/file").read_text(), "")

    def test_second_lun_media_blocks_a_hot_profile_change(self):
        self.make_dual_luns()
        _, second = self.media_files()
        base = self.root / "functions/mass_storage.usb0"
        (base / "lun.1/file").write_text(str(second))
        before = (self.root / "UDC").read_text()
        with self.assertRaisesRegex(ValueError, "eject"):
            profiles.plan(self.root, "netboot")
        self.assertEqual((self.root / "UDC").read_text(), before)
        self.assertEqual((base / "lun.1/file").read_text(), str(second))

    def test_unexported_media_in_netboot_does_not_block_switching_to_full(self):
        first, _ = self.media_files()
        profiles.apply(self.root, "netboot", modprobe=lambda: None)
        (self.root / "functions/mass_storage.usb0/lun.0/file").write_text(str(first))
        state = profiles.plan(self.root, "full")
        self.assertFalse(state["active_media"])
        result = profiles.apply(self.root, "full", modprobe=lambda: None)
        self.assertTrue(result["changed"])
        self.assertEqual(result["current_profile"], "full")

    def test_dual_lun_requires_read_only_descriptors(self):
        self.make_dual_luns()
        first, second = self.media_files()
        (self.root / "functions/mass_storage.usb0/lun.1/ro").write_text("0")
        self.unbind()
        with self.assertRaisesRegex(ValueError, "read-only"):
            profiles.apply_lun_media_fixture(self.root, {0: str(first), 1: str(second)})



if __name__ == "__main__":
    unittest.main()
