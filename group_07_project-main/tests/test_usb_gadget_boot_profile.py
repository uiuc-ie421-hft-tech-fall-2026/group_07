"""Persistent USB profile config validation without changing the host gadget."""

import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("usb_gadget_boot_profile", SCRIPTS / "usb_gadget_boot_profile.py")
boot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(boot)


class BootProfileTest(unittest.TestCase):
    def test_missing_config_keeps_default_kvm(self):
        with tempfile.TemporaryDirectory() as temp:
            self.assertEqual(boot.read_profile(Path(temp) / "missing"), "kvm")

    def test_only_root_owned_regular_restricted_profile_is_accepted(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "profile.conf"
            path.write_text("# USB mode\nPROFILE=netboot\n")
            path.chmod(0o600)
            self.assertEqual(boot.read_profile(path, owner_uid=os.getuid()), "netboot")
            with self.assertRaisesRegex(ValueError, "root-owned"):
                boot.read_profile(path, owner_uid=os.getuid() + 1)
            path.chmod(0o666)
            with self.assertRaisesRegex(ValueError, "not group/world writable"):
                boot.read_profile(path, owner_uid=os.getuid())
            path.chmod(0o600)
            path.write_text("PROFILE=netboot\nEXTRA=1\n")
            with self.assertRaisesRegex(ValueError, "one PROFILE"):
                boot.read_profile(path, owner_uid=os.getuid())
            path.write_text("PROFILE=unknown\n")
            with self.assertRaisesRegex(ValueError, "invalid USB profile"):
                boot.read_profile(path, owner_uid=os.getuid())
            path.unlink()
            path.symlink_to(Path(temp) / "target")
            with self.assertRaisesRegex(ValueError, "regular"):
                boot.read_profile(path, owner_uid=os.getuid())


if __name__ == "__main__":
    unittest.main()
