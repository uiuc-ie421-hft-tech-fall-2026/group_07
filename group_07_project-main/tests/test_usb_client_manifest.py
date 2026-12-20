"""Read-only verification of the downloadable USB client manifest."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INPUTS = (
    "client/clientside_usb.cpp",
    "client/vendor/cJSON.c",
    "client/vendor/cJSON.h",
    "client/vendor/mongoose.c",
    "client/vendor/mongoose.h",
    "scripts/build_usb_clients.sh",
)


class UsbClientManifestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="usb-client-manifest-"))
        self.addCleanup(shutil.rmtree, self.tmp)
        self.bin_dir = self.tmp / "bin"
        self.bin_dir.mkdir()
        self.compiler_log = self.tmp / "compilers.log"
        for name in ("gcc", "g++", "x86_64-w64-mingw32-gcc", "x86_64-w64-mingw32-g++"):
            tool = self.bin_dir / name
            tool.write_text("#!/bin/bash\necho \"$0 $*\" >> \"$COMPILER_LOG\"\nexit 127\n")
            tool.chmod(0o755)

    def make_fixture(self, name="source"):
        root = self.tmp / name
        for rel in INPUTS:
            source = ROOT / rel
            target = root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        downloads = root / "downloads"
        downloads.mkdir()
        (downloads / "usb_client").write_bytes(b"linux client fixture\n")
        (downloads / "usb_client.exe").write_bytes(b"windows client fixture\n")
        result = subprocess.run(
            ["python3", str(ROOT / "scripts" / "usb_client_manifest.py"), "write", str(root), str(downloads),
             "x86_64-linux-gnu", "gcc test", "g++ test", "mingw gcc test", "mingw g++ test"],
            capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        return root

    def copy_fixture(self, name):
        source = getattr(self, "fixture", None)
        if source is None:
            source = self.fixture = self.make_fixture()
        target = self.tmp / name
        shutil.copytree(source, target)
        return target

    def verify(self, root):
        env = dict(os.environ, PATH=f"{self.bin_dir}:/usr/bin:/bin", COMPILER_LOG=str(self.compiler_log))
        return subprocess.run(
            ["bash", str(ROOT / "scripts" / "build_usb_clients.sh"), "--verify",
             str(root / "downloads" / "usb_client.manifest.json"), str(root)],
            env=env, capture_output=True, text=True, timeout=10)

    def assert_verify_fails(self, root, message):
        before = {p.name: p.read_bytes() for p in (root / "downloads").iterdir() if p.name.startswith("usb_client")}
        result = self.verify(root)
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(message, result.stderr)
        after = {p.name: p.read_bytes() for p in (root / "downloads").iterdir() if p.name.startswith("usb_client")}
        self.assertEqual(after, before, "verification must be read-only")
        return result

    def test_clean_manifest_verifies_at_two_absolute_roots_without_a_compiler(self):
        first = self.copy_fixture("first-root")
        second = self.copy_fixture("second-root")
        self.assertNotEqual(first.resolve(), second.resolve())
        for root in (first, second):
            result = self.verify(root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("6 inputs, 2 outputs", result.stdout)
        self.assertFalse(self.compiler_log.exists(), "verification invoked a compiler")

    def test_default_verify_uses_the_shipped_pair_without_a_compiler(self):
        env = dict(os.environ, PATH=f"{self.bin_dir}:/usr/bin:/bin", COMPILER_LOG=str(self.compiler_log))
        result = subprocess.run(["bash", str(ROOT / "scripts" / "build_usb_clients.sh"), "--verify"],
                                cwd=self.tmp, env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.compiler_log.exists(), "verification invoked a compiler")

    def test_relative_verify_paths_are_resolved_from_the_callers_directory(self):
        root = self.copy_fixture("relative-root")
        cwd = self.tmp
        manifest_rel = os.path.relpath(root / "downloads" / "usb_client.manifest.json", cwd)
        root_rel = os.path.relpath(root, cwd)
        env = dict(os.environ, PATH=f"{self.bin_dir}:/usr/bin:/bin", COMPILER_LOG=str(self.compiler_log))
        result = subprocess.run(
            ["bash", str(ROOT / "scripts" / "build_usb_clients.sh"), "--verify", manifest_rel, root_rel],
            cwd=cwd, env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.compiler_log.exists(), "verification invoked a compiler")

    def test_manifest_records_sorted_inputs_and_tool_versions(self):
        root = self.copy_fixture("metadata-root")
        manifest = json.loads((root / "downloads" / "usb_client.manifest.json").read_text())
        paths = [entry["path"] for entry in manifest["inputs"]]
        self.assertEqual(paths, sorted(INPUTS))
        self.assertEqual(manifest["tools"], {
            "target": "x86_64-linux-gnu", "gcc": "gcc test", "g++": "g++ test",
            "mingw-gcc": "mingw gcc test", "mingw-g++": "mingw g++ test"})
        self.assertEqual([entry["path"] for entry in manifest["outputs"]], ["usb_client", "usb_client.exe"])

    def test_header_change_restore_then_windows_truncation(self):
        root = self.copy_fixture("sequence-root")
        header = root / "client" / "vendor" / "mongoose.h"
        original = header.read_bytes()
        header.write_bytes(original + b"\n/* local edit */\n")
        self.assert_verify_fails(root, "input changed: client/vendor/mongoose.h")

        header.write_bytes(original)
        result = self.verify(root)
        self.assertEqual(result.returncode, 0, result.stderr)

        windows = root / "downloads" / "usb_client.exe"
        data = windows.read_bytes()
        windows.write_bytes(data[:-1])
        self.assert_verify_fails(root, "output changed: usb_client.exe")

    def test_copied_input_vendor_header_and_artifact_byte_each_invalidate_the_manifest(self):
        cases = []
        for rel in ("client/clientside_usb.cpp", "client/vendor/cJSON.h"):
            root = self.copy_fixture("input-" + rel.rsplit("/", 1)[-1].replace(".", "-"))
            path = root / rel
            path.write_bytes(path.read_bytes() + b"\n")
            cases.append((root, "input changed: " + rel))

        root = self.copy_fixture("linux-byte-root")
        artifact = root / "downloads" / "usb_client"
        data = bytearray(artifact.read_bytes())
        data[0] ^= 1
        artifact.write_bytes(data)
        cases.append((root, "output changed: usb_client"))

        for root, message in cases:
            with self.subTest(message=message):
                self.assert_verify_fails(root, message)

    def test_manifest_cannot_drop_one_output_from_verification(self):
        root = self.copy_fixture("missing-output-root")
        manifest_path = root / "downloads" / "usb_client.manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["outputs"] = [entry for entry in manifest["outputs"] if entry["path"] != "usb_client.exe"]
        manifest_path.write_text(json.dumps(manifest))
        self.assert_verify_fails(root, "outputs do not match usb_client and usb_client.exe")

    def test_manifest_cannot_drop_a_required_header_from_verification(self):
        root = self.copy_fixture("missing-input-root")
        manifest_path = root / "downloads" / "usb_client.manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["inputs"] = [entry for entry in manifest["inputs"] if entry["path"] != "client/vendor/cJSON.h"]
        manifest_path.write_text(json.dumps(manifest))
        self.assert_verify_fails(root, "manifest inputs omit required input: client/vendor/cJSON.h")

    def test_manifest_rejects_path_traversal_before_reading_inputs(self):
        root = self.copy_fixture("traversal-root")
        manifest_path = root / "downloads" / "usb_client.manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["inputs"][0]["path"] = "../secret"
        manifest_path.write_text(json.dumps(manifest))
        result = self.verify(root)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unsafe relative path", result.stderr)


if __name__ == "__main__":
    unittest.main()
