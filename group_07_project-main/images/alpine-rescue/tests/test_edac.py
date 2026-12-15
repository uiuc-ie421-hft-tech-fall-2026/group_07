"""Read-only EDAC collector tests against synthetic sysfs trees."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "runtime/rescue-edac"


class EdacTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="rescue-edac-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = self.root / "rescue.conf"
        self.config.write_text("TARGET_ID=target-01\n")
        self.sysfs = self.root / "edac" / "mc"
        self.sysfs.mkdir(parents=True)
        self.env = os.environ.copy()
        self.env.update({"RESCUE_EDAC_TEST_MODE": "1", "RESCUE_EDAC_TEST_CONFIG": str(self.config),
                         "RESCUE_EDAC_TEST_ROOT": str(self.sysfs)})

    def run_collector(self):
        return subprocess.run(["sh", str(SCRIPT)], env=self.env, text=True,
                              capture_output=True, timeout=5)

    def test_unavailable_is_explicit(self):
        result = self.run_collector()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "unavailable")
        self.assertEqual(report["controllers"], [])

    def test_reads_controller_and_dimm_counters_without_inventing_missing_values(self):
        mc = self.sysfs / "mc0"
        dimm = mc / "dimm0"
        dimm.mkdir(parents=True)
        (mc / "ce_count").write_text("7\n")
        (mc / "ue_count").write_text("0\n")
        (dimm / "dimm_label").write_text("CPU0_DIMM_A2\n")
        (dimm / "dimm_ce_count").write_text("4\n")
        report = json.loads(self.run_collector().stdout)
        self.assertEqual(report["status"], "observed")
        self.assertEqual(report["source"], "linux_edac")
        self.assertEqual(report["controllers"][0]["corrected"], 7)
        self.assertEqual(report["controllers"][0]["uncorrected"], 0)
        self.assertEqual(report["controllers"][0]["dimms"][0]["label"], "CPU0_DIMM_A2")
        self.assertIsNone(report["controllers"][0]["dimms"][0]["uncorrected"])

    def test_rejects_invalid_identity_and_unsafe_label(self):
        self.config.write_text("TARGET_ID=bad\"id\n")
        self.assertNotEqual(self.run_collector().returncode, 0)
        self.config.write_text("TARGET_ID=target-01\n")
        dimm = self.sysfs / "mc0" / "dimm0"
        dimm.mkdir(parents=True)
        (dimm / "dimm_label").write_text('bad"label\n')
        report = json.loads(self.run_collector().stdout)
        self.assertIsNone(report["controllers"][0]["dimms"][0]["label"])

    def test_keeps_the_label_intel_edac_drivers_give_by_default(self):
        dimm = self.sysfs / "mc0" / "dimm0"
        dimm.mkdir(parents=True)
        # sb_edac (the X9's Xeon E5) and its successors name slots this way.
        (dimm / "dimm_label").write_text("CPU_SrcID#0_Ha#0_Chan#0_DIMM#0\n")
        report = json.loads(self.run_collector().stdout)
        self.assertEqual(report["controllers"][0]["dimms"][0]["label"], "CPU_SrcID#0_Ha#0_Chan#0_DIMM#0")


if __name__ == "__main__":
    unittest.main()
