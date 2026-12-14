"""PTP capability discovery using a fake sysfs tree."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "runtime/rescue-clock"


class ClockTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="rescue-clock-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = self.root / "rescue.conf"
        self.config.write_text("TARGET_ID=target-01\n")
        self.ptp = self.root / "ptp"
        self.ptp.mkdir()
        self.env = os.environ.copy()
        self.env.update({"RESCUE_CLOCK_TEST_MODE": "1", "RESCUE_CLOCK_TEST_CONFIG": str(self.config),
                         "RESCUE_CLOCK_TEST_ROOT": str(self.ptp)})

    def collect(self):
        return subprocess.run(["sh", str(SCRIPT)], env=self.env, text=True,
                              capture_output=True, timeout=5)

    def test_no_ptp_device_is_unavailable(self):
        report = json.loads(self.collect().stdout)
        self.assertEqual(report["status"], "unavailable")
        self.assertEqual(report["clocks"], [])

    def test_reports_ptp_device_metadata_without_clock_claims(self):
        clock = self.ptp / "ptp0"
        clock.mkdir()
        (clock / "clock_name").write_text("eth0 PHC\n")
        (clock / "max_adjustment").write_text("500000000\n")
        (clock / "n_pins").write_text("2\n")
        report = json.loads(self.collect().stdout)
        self.assertEqual(report["status"], "discovered")
        self.assertEqual(report["clocks"], [{"id": "ptp0", "name": "eth0 PHC",
                                              "max_adjustment": 500000000, "pins": 2}])
        self.assertNotIn("offset", report)
        self.assertNotIn("drift", report)

    def test_unsafe_name_is_null_and_bad_identity_fails(self):
        clock = self.ptp / "ptp0"
        clock.mkdir()
        (clock / "clock_name").write_text('bad"name\n')
        self.assertIsNone(json.loads(self.collect().stdout)["clocks"][0]["name"])
        self.config.write_text("TARGET_ID=bad\"id\n")
        self.assertNotEqual(self.collect().returncode, 0)


if __name__ == "__main__":
    unittest.main()
