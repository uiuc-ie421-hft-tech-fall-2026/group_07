"""USB profile changes against a disposable ConfigFS-shaped directory."""

import importlib.util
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

    def test_failed_web_restart_restores_old_profile(self):
        attempts = []
        def restart():
            attempts.append(True)
            if len(attempts) == 1:
                raise OSError("web did not restart")
        with self.assertRaisesRegex(OSError, "web did not restart"):
            profiles.apply(self.root, "netboot", modprobe=lambda: None, restart=restart)
        self.assertEqual(self.links(), ["hid.usb0", "hid.usb1", "mass_storage.usb0"])
        self.assertEqual((self.root / "UDC").read_text(), "test-udc")
        self.assertEqual(len(attempts), 2)


if __name__ == "__main__":
    unittest.main()
