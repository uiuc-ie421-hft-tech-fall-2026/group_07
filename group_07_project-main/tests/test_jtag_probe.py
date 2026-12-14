"""USB JTAG candidate discovery cannot claim verified diagnostics."""

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/jtag_probe.py"
spec = importlib.util.spec_from_file_location("jtag_probe", SCRIPT)
jtag = importlib.util.module_from_spec(spec)
spec.loader.exec_module(jtag)


class JtagProbeTest(unittest.TestCase):
    def test_candidate_is_unverified_and_no_operations_are_offered(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            device = root / "1-2.3"
            device.mkdir()
            (device / "idVendor").write_text("0403\n")
            (device / "idProduct").write_text("6010\n")
            allowlist = [{"name": "Reviewed adapter", "vid": "0403", "pid": "6010"}]
            result = jtag.probe(root, allowlist)
            self.assertEqual(result["status"], "candidate_unverified")
            self.assertFalse(result["candidates"][0]["verified"])
            self.assertEqual(result["diagnostic_operations"], [])
            self.assertEqual(jtag.probe(root, [allowlist[0] | {"pid": "0001"}])["status"], "not_detected")
            self.assertEqual(jtag.probe(root, [])["status"], "not_configured")

    def test_bad_allowlist_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            allowlist = root / "probes.json"
            allowlist.write_text(json.dumps({"probes": [{"name": "bad\"name", "vid": "0403", "pid": "6010"}]}))
            with self.assertRaises(jtag.ProbeError):
                jtag.load_allowlist(allowlist)
            result = subprocess.run([sys.executable, str(SCRIPT), "--allowlist", str(allowlist),
                                     "--sysfs-root", str(root)], text=True, capture_output=True, timeout=5)
            self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
