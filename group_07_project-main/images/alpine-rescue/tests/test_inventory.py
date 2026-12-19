"""Synthetic DMI identity snapshots without a target server."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "runtime/rescue-inventory"
REPORT = SCRIPT.with_name("rescue-inventory-report")


class InventoryTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="rescue-inventory-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = self.root / "rescue.conf"
        self.config.write_text("TARGET_ID=target-01\n")
        self.dmi = self.root / "dmi"
        self.dmi.mkdir()
        self.env = os.environ.copy()
        self.env.update({"RESCUE_INVENTORY_TEST_MODE": "1",
                         "RESCUE_INVENTORY_TEST_CONFIG": str(self.config),
                         "RESCUE_INVENTORY_TEST_ROOT": str(self.dmi)})

    def collect(self):
        return subprocess.run(["sh", str(SCRIPT)], env=self.env, text=True,
                              capture_output=True, timeout=5)

    def test_missing_identity_is_unavailable(self):
        result = self.collect()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "unavailable")
        self.assertIsNone(report["system"]["uuid"])

    def test_reads_safe_dmi_fields_and_rejects_unsafe_values(self):
        (self.dmi / "sys_vendor").write_text("Example Corp\n")
        (self.dmi / "product_name").write_text("Server (Rev 2)\n")
        (self.dmi / "product_uuid").write_text("12345678-abcd-1234-abcd-123456789abc\n")
        (self.dmi / "board_serial").write_text('bad"serial\n')
        report = json.loads(self.collect().stdout)
        self.assertEqual(report["machine_id"], "target-01")
        self.assertEqual(report["status"], "observed")
        self.assertEqual(report["system"]["product"], "Server (Rev 2)")
        self.assertEqual(report["system"]["uuid"], "12345678-abcd-1234-abcd-123456789abc")
        self.assertIsNone(report["board"]["serial"])

    def test_rejects_config_identity_injection(self):
        self.config.write_text("TARGET_ID=bad\"id\n")
        self.assertNotEqual(self.collect().returncode, 0)


class InventoryReportTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="rescue-report-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = self.root / "rescue.conf"
        self.config.write_text("NFS_SERVER=192.168.66.1\n")
        self.token = self.root / "token"
        self.token.write_text("a" * 64 + "\n")
        self.ca = self.root / "ca.crt"
        self.ca.write_text("test CA")
        self.collector = self.root / "collector"
        self.collector.write_text("#!/bin/sh\nprintf '{\"machine_id\":\"target-01\"}\\n'\n")
        self.collector.chmod(0o755)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        openssl = self.bin / "openssl"
        openssl.write_text("#!/bin/sh\nprintf '%s\\n' \"$*\" > \"$REPORT_ARGS\"\n"
                           "cat > \"$REPORT_REQUEST\"\n"
                           "printf 'HTTP/1.1 %s test\\r\\nContent-Length: 0\\r\\n\\r\\n' \"$REPORT_STATUS\"\n")
        openssl.chmod(0o755)
        self.env = {**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}",
                    "RESCUE_REPORT_TEST_MODE": "1", "RESCUE_REPORT_TEST_CONFIG": str(self.config),
                    "RESCUE_REPORT_TEST_TOKEN": str(self.token), "RESCUE_REPORT_TEST_CA": str(self.ca),
                    "RESCUE_REPORT_TEST_COLLECTOR": str(self.collector),
                    "REPORT_ARGS": str(self.root / "args"), "REPORT_REQUEST": str(self.root / "request"),
                    "REPORT_STATUS": "201"}

    def run_report(self):
        return subprocess.run(["sh", str(REPORT)], env=self.env, text=True,
                              capture_output=True, timeout=5)

    def test_verified_https_post_and_refusal(self):
        self.assertEqual(self.run_report().returncode, 0)
        args = (self.root / "args").read_text()
        self.assertIn("-verify_return_error -verify_ip 192.168.66.1", args)
        self.assertIn(f"-CAfile {self.ca}", args)
        request = (self.root / "request").read_text()
        self.assertIn("POST /api/inventory/report HTTP/1.1", request)
        self.assertIn("Authorization: Bearer " + "a" * 64, request)
        self.env["REPORT_STATUS"] = "401"
        self.assertNotEqual(self.run_report().returncode, 0)

    def test_the_boot_menus_hub_address_wins_over_the_stale_built_one(self):
        # boot.ipxe passes kvm_rescue_server=${boot-host}; after the hub's lease changes the
        # bundle's NFS_SERVER can therefore be older than the hub the target actually booted from.
        cmdline = self.root / "cmdline"
        self.env["RESCUE_REPORT_TEST_CMDLINE"] = str(cmdline)
        cmdline.write_text("BOOT_IMAGE=vmlinuz-lts ip=dhcp kvm_rescue_server=192.168.66.9 quiet\n")
        self.assertEqual(self.run_report().returncode, 0)
        args = (self.root / "args").read_text()
        self.assertIn("-verify_ip 192.168.66.9", args)
        self.assertIn("-connect 192.168.66.9:443", args)
        self.assertIn(b"Host: 192.168.66.9\r\n", (self.root / "request").read_bytes())

        # A malformed or non-canonical value is not a server; the built-in configuration remains.
        cmdline.write_text("ip=dhcp kvm_rescue_server=192.168.66.9;reboot kvm_rescue_server=01.2.3.4\n")
        self.assertEqual(self.run_report().returncode, 0)
        self.assertIn("-verify_ip 192.168.66.1", (self.root / "args").read_text())

    def test_missing_trusted_ca_stops_before_network(self):
        self.ca.unlink()
        self.assertNotEqual(self.run_report().returncode, 0)
        self.assertFalse((self.root / "request").exists())


if __name__ == "__main__":
    unittest.main()
