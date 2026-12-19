"""USB JTAG candidate discovery cannot claim verified diagnostics."""

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/jtag_probe.py"
EXAMPLE_ALLOWLIST = Path(__file__).resolve().parents[1] / "config/jtag-probes.json.example"
spec = importlib.util.spec_from_file_location("jtag_probe", SCRIPT)
jtag = importlib.util.module_from_spec(spec)
spec.loader.exec_module(jtag)


def snapshot_tree(root):
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(Path(root).rglob("*"))
        if path.is_file()
    }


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
            self.assertEqual(set(result), {"status", "candidates", "diagnostic_operations"})
            self.assertEqual(result["status"], "candidate_unverified")
            self.assertEqual(set(result["candidates"][0]), {"name", "usb_path", "vid", "pid", "verified"})
            self.assertFalse(result["candidates"][0]["verified"])
            self.assertEqual(result["diagnostic_operations"], [])
            not_detected = jtag.probe(root, [allowlist[0] | {"pid": "0001"}])
            self.assertEqual(not_detected, {"status": "not_detected", "candidates": [], "diagnostic_operations": []})
            not_configured = jtag.probe(root, [])
            self.assertEqual(not_configured, {"status": "not_configured", "candidates": [], "diagnostic_operations": []})

    def test_absent_allowlist_and_absent_probe_never_imply_session(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            missing_allowlist = root / "missing-probes.json"
            with self.assertRaises(FileNotFoundError):
                jtag.load_allowlist(missing_allowlist)
            missing_cli = subprocess.run([sys.executable, str(SCRIPT), "--allowlist", str(missing_allowlist),
                                          "--sysfs-root", str(root)], text=True, capture_output=True, timeout=5)
            self.assertNotEqual(missing_cli.returncode, 0)
            self.assertEqual(missing_cli.stdout, "")

            absent_root = root / "no-usb-sysfs"
            allowlist = [{"name": "Fixture adapter", "vid": "0403", "pid": "6010"}]
            self.assertEqual(
                jtag.probe(absent_root, allowlist),
                {"status": "not_detected", "candidates": [], "diagnostic_operations": []},
            )

    def test_unknown_device_and_unreviewed_descriptors_do_not_leak_or_write(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sysfs = root / "usb"
            known = sysfs / "1-2.3"
            known.mkdir(parents=True)
            (known / "idVendor").write_text("0403\n")
            (known / "idProduct").write_text("6010\n")
            (known / "serial").write_text("UNREVIEWED-KNOWN-SERIAL\n")
            (known / "product").write_text("Unreviewed Known Product\n")
            (known / "manufacturer").write_text("Unreviewed Known Vendor\n")

            unknown = sysfs / "1-2.4"
            unknown.mkdir()
            (unknown / "idVendor").write_text("1234\n")
            (unknown / "idProduct").write_text("5678\n")
            (unknown / "serial").write_text("UNREVIEWED-UNKNOWN-SERIAL\n")
            (unknown / "product").write_text("Unreviewed Unknown Product\n")

            allowlist_file = root / "probes.json"
            allowlist_file.write_text(json.dumps({"probes": [{"name": "Fixture adapter", "vid": "0403", "pid": "6010"}]}))
            before = snapshot_tree(root)

            empty_cli = subprocess.run([sys.executable, str(SCRIPT), "--allowlist", str(EXAMPLE_ALLOWLIST),
                                        "--sysfs-root", str(sysfs)], text=True, capture_output=True, timeout=5)
            self.assertEqual(empty_cli.returncode, 0)
            empty_payload = json.loads(empty_cli.stdout)
            self.assertEqual(empty_payload, {"status": "not_configured", "candidates": [], "diagnostic_operations": []})

            fixture_cli = subprocess.run([sys.executable, str(SCRIPT), "--allowlist", str(allowlist_file),
                                          "--sysfs-root", str(sysfs)], text=True, capture_output=True, timeout=5)
            self.assertEqual(fixture_cli.returncode, 0)
            fixture_payload = json.loads(fixture_cli.stdout)
            self.assertEqual(set(fixture_payload), {"status", "candidates", "diagnostic_operations"})
            self.assertEqual(fixture_payload["status"], "candidate_unverified")
            self.assertEqual(fixture_payload["diagnostic_operations"], [])
            self.assertEqual(
                fixture_payload["candidates"],
                [{"name": "Fixture adapter", "usb_path": "1-2.3", "vid": "0403", "pid": "6010", "verified": False}],
            )
            for secret in ("UNREVIEWED-KNOWN-SERIAL", "Unreviewed Known Product", "Unreviewed Known Vendor",
                           "1234", "5678", "UNREVIEWED-UNKNOWN-SERIAL", "Unreviewed Unknown Product"):
                self.assertNotIn(secret, empty_cli.stdout)
                self.assertNotIn(secret, fixture_cli.stdout)

            unknown_allowlist = root / "unknown.json"
            unknown_allowlist.write_text(json.dumps({"probes": [{"name": "Other adapter", "vid": "0403", "pid": "0001"}]}))
            before_unknown = snapshot_tree(root)
            unknown_cli = subprocess.run([sys.executable, str(SCRIPT), "--allowlist", str(unknown_allowlist),
                                          "--sysfs-root", str(sysfs)], text=True, capture_output=True, timeout=5)
            self.assertEqual(unknown_cli.returncode, 0)
            unknown_payload = json.loads(unknown_cli.stdout)
            self.assertEqual(unknown_payload, {"status": "not_detected", "candidates": [], "diagnostic_operations": []})
            for leaked in ("0403", "6010", "1234", "5678", "UNREVIEWED-KNOWN-SERIAL", "UNREVIEWED-UNKNOWN-SERIAL"):
                self.assertNotIn(leaked, unknown_cli.stdout)

            self.assertEqual(snapshot_tree(root), before_unknown)
            self.assertEqual(snapshot_tree(sysfs), {k.removeprefix("usb/"): v for k, v in before.items() if k.startswith("usb/")})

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
