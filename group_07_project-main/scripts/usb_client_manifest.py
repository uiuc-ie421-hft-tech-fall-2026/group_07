#!/usr/bin/env python3
"""Write and verify the sidecar manifest for the downloadable USB clients."""
import hashlib
import json
import os
import posixpath
import sys
import tempfile
from pathlib import Path

SCHEMA = 1
MANIFEST_NAME = "usb_client.manifest.json"
INPUTS = (
    "client/clientside_usb.cpp",
    "client/vendor/cJSON.c",
    "client/vendor/cJSON.h",
    "client/vendor/mongoose.c",
    "client/vendor/mongoose.h",
    "scripts/build_usb_clients.sh",
)
OUTPUTS = ("usb_client", "usb_client.exe")


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def valid_relative(path):
    return (isinstance(path, str) and path and posixpath.normpath(path) == path and
            not posixpath.isabs(path) and not path.startswith("../") and path != "..")


def digest_entries(paths, base):
    entries = []
    for rel in sorted(paths):
        if not valid_relative(rel):
            raise ValueError(f"unsafe relative path in manifest inputs: {rel!r}")
        entries.append({"path": rel, "sha256": sha256(base / rel)})
    return entries


def dependency_inputs(dep_dir, root):
    dep_dir = Path(dep_dir)
    files = sorted(dep_dir.glob("*.d"))
    if not files:
        raise ValueError(f"no compiler dependency files in {dep_dir}")
    paths = {"scripts/build_usb_clients.sh"}
    for file in files:
        # -MP adds empty phony rules after the real one. Joining continuations first
        # makes every real rule one line; phony rules have an empty right-hand side.
        logical = file.read_text(encoding="utf-8").replace("\\\n", " ")
        for line in logical.splitlines():
            if ":" not in line:
                continue
            _, dependencies = line.split(":", 1)
            for token in dependencies.split():
                if valid_relative(token) and (root / token).is_file():
                    paths.add(token)
    return sorted(paths)


def write_manifest(root, out_dir, target, versions, dep_dir=None):
    root = Path(root)
    out_dir = Path(out_dir)
    input_paths = dependency_inputs(dep_dir, root) if dep_dir else INPUTS
    inputs = digest_entries(input_paths, root)
    outputs = []
    for rel in OUTPUTS:
        outputs.append({"path": rel, "sha256": sha256(out_dir / rel)})
    manifest = {
        "schema": SCHEMA,
        "inputs": inputs,
        "tools": {
            "target": target,
            "gcc": versions[0],
            "g++": versions[1],
            "mingw-gcc": versions[2],
            "mingw-g++": versions[3],
        },
        "outputs": outputs,
    }
    fd, temporary = tempfile.mkstemp(prefix=MANIFEST_NAME + ".", dir=out_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
        os.chmod(temporary, 0o644)
        os.replace(temporary, out_dir / MANIFEST_NAME)
    except Exception:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def read_entry_list(manifest, key):
    entries = manifest.get(key)
    if not isinstance(entries, list):
        raise ValueError(f"manifest {key} is not a list")
    seen = set()
    result = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError(f"manifest {key} entry is not an object")
        path = entry.get("path")
        digest = entry.get("sha256")
        if not valid_relative(path):
            raise ValueError(f"unsafe relative path in manifest {key}: {path!r}")
        if path in seen:
            raise ValueError(f"duplicate relative path in manifest {key}: {path}")
        if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise ValueError(f"invalid sha256 in manifest {key}: {path}")
        seen.add(path)
        result.append((path, digest))
    return result


def verify_manifest(manifest_path, root):
    manifest_path = Path(manifest_path)
    root = Path(root)
    errors = []
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        print(f"usb client manifest error: cannot read {manifest_path}: {error}", file=sys.stderr)
        return 1
    if not isinstance(manifest, dict) or manifest.get("schema") != SCHEMA:
        print(f"usb client manifest error: unsupported schema in {manifest_path}", file=sys.stderr)
        return 1
    try:
        inputs = read_entry_list(manifest, "inputs")
        outputs = read_entry_list(manifest, "outputs")
        input_paths = {path for path, _ in inputs}
        missing_inputs = sorted(set(INPUTS) - input_paths)
        if missing_inputs:
            raise ValueError("manifest inputs omit required input: " + missing_inputs[0])
        if {path for path, _ in outputs} != set(OUTPUTS):
            raise ValueError("manifest outputs do not match usb_client and usb_client.exe")
    except ValueError as error:
        print(f"usb client manifest error: {error}", file=sys.stderr)
        return 1

    for path, expected in inputs:
        try:
            actual = sha256(root / path)
        except OSError:
            actual = None
        if actual != expected:
            errors.append(f"input changed: {path}")
    for path, expected in outputs:
        try:
            actual = sha256(manifest_path.parent / path)
        except OSError:
            actual = None
        if actual != expected:
            errors.append(f"output changed: {path}")

    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        return 1
    print(f"usb client manifest OK: {len(inputs)} inputs, {len(outputs)} outputs")
    return 0


def main(argv):
    if len(argv) >= 2 and argv[1] == "verify":
        if len(argv) not in (3, 4):
            print("usage: usb_client_manifest.py verify MANIFEST [ROOT]", file=sys.stderr)
            return 2
        return verify_manifest(argv[2], argv[3] if len(argv) == 4 else os.getcwd())
    if len(argv) in (9, 10) and argv[1] == "write":
        write_manifest(argv[2], argv[3], argv[4], argv[5:9], argv[9] if len(argv) == 10 else None)
        return 0
    print("usage: usb_client_manifest.py write ROOT OUT_DIR TARGET GCC_VERSION G++_VERSION "
          "MINGW_GCC_VERSION MINGW_G++_VERSION [DEPENDENCY_DIR]", file=sys.stderr)
    print("   or: usb_client_manifest.py verify MANIFEST [ROOT]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
