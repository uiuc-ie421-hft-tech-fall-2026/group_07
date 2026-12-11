"""Read-only NCM capability report never asserts target enumeration."""

import gzip
import importlib.util
from pathlib import Path
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/probe_usb_ncm.py"
spec = importlib.util.spec_from_file_location("probe_usb_ncm", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class NcmProbeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.udc = root / "udc"
        self.functions = root / "functions"
        self.net = root / "net"
        self.config = root / "config.gz"
        for directory in (self.udc, self.functions, self.net):
            directory.mkdir()

    def report(self):
        return module.probe(self.udc, self.config, self.functions, self.net)

    def test_reports_built_in_support_without_claiming_enumeration(self):
        (self.udc / "controller0").mkdir()
        (self.functions / "hid.usb0").mkdir()
        with gzip.open(self.config, "wt") as stream:
            stream.write("CONFIG_USB_F_NCM=y\nCONFIG_USB_CONFIGFS_NCM=y\n")
        result = self.report()
        self.assertEqual(result["udc_controllers"], ["controller0"])
        self.assertEqual(result["kernel_ncm"], "built_in")
        self.assertFalse(result["ncm_function_present"])
        self.assertFalse(result["usb0_present"])
        self.assertEqual(result["target_enumeration"], "unverified")
        (self.functions / "ncm.usb0").mkdir()
        (self.net / "usb0").mkdir()
        self.assertTrue(self.report()["ncm_function_present"])
        self.assertTrue(self.report()["usb0_present"])
        self.assertEqual(self.report()["target_enumeration"], "unverified")

    def test_missing_config_is_unknown_and_disabled_config_is_unavailable(self):
        self.assertEqual(self.report()["kernel_ncm"], "unknown")
        with gzip.open(self.config, "wt") as stream:
            stream.write("# CONFIG_USB_CONFIGFS_NCM is not set\n")
        self.assertEqual(self.report()["kernel_ncm"], "unavailable")


if __name__ == "__main__":
    unittest.main()
