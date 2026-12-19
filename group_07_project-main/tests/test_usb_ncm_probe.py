"""Separate the hub capability report from target-side Linux observations."""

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

    def target_fixture(self):
        host = Path(self.temp.name) / "devices"
        device = host / "1-2.3"
        device.mkdir(parents=True)
        for key, value in dict(idVendor="1d6b", idProduct="0104", manufacturer="PiKVM",
                               product="Composite KVM Device").items():
            (device / key).write_text(value + "\n")
        interface = host / "1-2.3:1.2"
        interface.mkdir()
        (interface / "bInterfaceClass").write_text("02")
        (interface / "bInterfaceSubClass").write_text("0d")
        return host, device, interface

    def test_target_distinguishes_descriptor_from_bound_nic(self):
        host, _, interface = self.target_fixture()
        self.assertEqual(module.target_probe(host)["target_enumeration"], "descriptor_seen")
        driver = Path(self.temp.name) / "cdc_ncm"
        driver.mkdir()
        (interface / "driver").symlink_to(driver)
        self.assertEqual(module.target_probe(host)["target_enumeration"], "descriptor_seen")
        (interface / "net/enx123").mkdir(parents=True)
        result = module.target_probe(host)
        self.assertEqual(result["interfaces"], [
            {"interface": interface.name, "driver": "cdc_ncm", "net": ["enx123"]}])
        self.assertEqual(result["target_enumeration"], "linux_netdev")
        self.assertEqual(result["firmware_boot"], "unverified")

    def test_target_ignores_other_gadgets_and_non_ncm_interfaces(self):
        host, device, interface = self.target_fixture()
        (interface / "bInterfaceSubClass").write_text("06")
        self.assertEqual(module.target_probe(host)["target_enumeration"], "not_observed")
        (interface / "bInterfaceSubClass").write_text("0D")
        (device / "product").write_text("Another composite gadget")
        self.assertEqual(module.target_probe(host)["interfaces"], [])
        self.assertEqual(module.target_probe(host / "missing")["target_enumeration"], "unknown")

    def test_unplug_or_missing_driver_does_not_claim_a_bound_nic(self):
        host, device, interface = self.target_fixture()
        (interface / "net/usb0").mkdir(parents=True)
        (interface / "driver").symlink_to(host / "gone")
        self.assertEqual(module.target_probe(host)["target_enumeration"], "descriptor_seen")
        (device / "idVendor").unlink()
        self.assertEqual(module.target_probe(host)["interfaces"], [])


if __name__ == "__main__":
    unittest.main()
