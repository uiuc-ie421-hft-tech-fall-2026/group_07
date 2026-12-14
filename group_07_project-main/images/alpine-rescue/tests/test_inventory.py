"""Synthetic DMI identity snapshots without a target server."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "runtime/rescue-inventory"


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


if __name__ == "__main__":
    unittest.main()
