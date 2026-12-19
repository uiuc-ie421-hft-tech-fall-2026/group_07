#!/usr/bin/env python3
"""Check a private R06 plan against the installed bundle and read-only tgt inventory."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import stat
import sys

import iscsi_luns as iscsi

# Reuse the builder's pinned releases, artifact checks and target validation.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "images/alpine-rescue"))
import rescue


def unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate field")
    return obj


def read_record(path, *, expected_digest=None):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= 256 * 1024:
        raise ValueError("expected a bounded regular file")
    data = path.read_bytes()
    if expected_digest is not None and hashlib.sha256(data).hexdigest() != expected_digest:
        raise ValueError("manifest differs from approved build")
    record = json.loads(data.decode("utf-8"), object_pairs_hook=unique_object)
    if not isinstance(record, dict):
        raise ValueError("expected an object")
    return record


def check_bundle(root, digest):
    """Return the builder-validated configuration only for an intact iSCSI RAM bundle."""
    if root.is_symlink():
        return {}
    root = root.resolve(strict=True)
    meta = read_record(root / "meta.json", expected_digest=digest)
    if (type(meta.get("schema_version")) is not int or meta["schema_version"] != 1
            or meta.get("id") != "alpine-rescue" or meta.get("mode") != "ram"
            or meta.get("persistence") != "iscsi-work" or meta.get("arch") != rescue.RELEASE["arch"]
            or meta.get("release") != rescue.RELEASE["release"] or not isinstance(meta.get("config"), dict)):
        return {}
    config = rescue.configuration(meta["config"])
    sources = meta["sources"]
    rescue.check_manifest(root, sources["assets"], "assets")
    repo = root / "repository"
    if repo.is_symlink() or (repo / "x86_64").is_symlink():
        return {}
    _, packages = rescue.check_manifest(repo, sources["packages"], "packages", packages=True)
    if not any(re.fullmatch(r"x86_64/open-iscsi-[0-9].*\.apk", name) for name in packages["files"]):
        return {}
    for name in ("boot.ipxe", "rescue.apkovl.tar.gz"):
        path = root / name
        if (path.is_symlink() or not path.is_file() or not path.stat().st_size
                or rescue.sha256(path) != meta["files"][name]):
            return {}
    return config


def inventory():
    """Collect only mount metadata, file identities, target show and portal show."""
    settings = iscsi.Settings(iscsi.read_config(iscsi.config_path()))
    if settings.problem or not settings.expected_mount or iscsi.backing_problem(settings):
        return {}
    observed = {"uuid": settings.expected_mount.uuid, "portal": settings.portal,
                "initiators": settings.initiators, "exports": {}}
    try:
        targets = iscsi.live_targets()
        observed["portals"] = iscsi.live_portals()
        files = iscsi.lun_files(settings)
        # Count aliases by device and inode, including a second IQN using a symlink.
        backings = Counter()
        for target in targets.values():
            if target["duplicate"]:
                return observed
            for filename in target["backing"]:
                info = Path(filename).stat()
                backings[info.st_dev, info.st_ino] += 1
    except (iscsi.LunError, OSError, ValueError):
        return observed
    observed["inventory"] = True
    for name, (path, info) in files.items():
        iqn = settings.iqn(name)
        target = targets.get(iqn)
        if not target or not info.st_size or info.st_nlink != 1 or backings[info.st_dev, info.st_ino] != 1:
            continue
        if (target["backing"] == [str(path)] and target["lun_numbers"] == [str(iscsi.DISK_LUN)]
                and target.get("write_protected") == [False]):
            observed["exports"][iqn] = target
    return observed


def compare(plan, config, observed):
    """Pure comparison. Manual acknowledgements are never inferred from hub inventory."""
    owner = plan.get("owner")
    if not isinstance(owner, dict):
        owner = {}
    iqn, ip, portal = (plan.get(key) for key in ("iqn", "target_ip", "portal"))
    target = observed.get("exports", {}).get(iqn) if isinstance(iqn, str) else None
    return {
        "bundle": bool(config and config.get("iscsi_iqn") and config["iscsi_iqn"] == iqn
                       and config["target_id"] == plan.get("target_id") and config["target_ip"] == ip
                       and f"{config['boot_server']}:{iscsi.ISCSI_PORT}" == portal),
        "backing": bool(observed.get("uuid") and observed["uuid"] == plan.get("backing_uuid")),
        "inventory": observed.get("inventory") is True,
        "portal": bool(portal and observed.get("portal") == portal and observed.get("portals") == [portal]),
        "lun": type(plan.get("lun")) is int and plan["lun"] == iscsi.DISK_LUN and target is not None,
        "initiator": bool(target and observed["initiators"] == [ip] and target["acl"] == [ip]),
        "idle": bool(target and target["sessions"] == 0 and not target["clients"] and not target["peers"]),
        "filesystem": bool(iqn and owner.get("iqn") == iqn and type(owner.get("lun")) is int
                           and owner["lun"] == iscsi.DISK_LUN and owner.get("filesystem") == "ext4"
                           and all(owner.get(key) is True for key in
                                   ("whole_device", "preprovisioned", "disposable", "exclusive"))),
        "isolation": owner.get("isolated") is True,
        "recovery": owner.get("normal_boot") is True and owner.get("recovery") in ("bmc", "local_console"),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--bundle", type=Path, required=True)
    args = parser.parse_args()
    try:
        plan = read_record(args.plan)
    except (OSError, ValueError, RecursionError):
        print("BLOCK plan (missing, malformed or ambiguous)")
        return 1
    try:
        config = check_bundle(args.bundle, plan.get("bundle_sha256") or "")
    except (KeyError, TypeError, ValueError, OSError, RecursionError, RuntimeError):
        config = {}
    try:
        observed = inventory()
    except (iscsi.LunError, OSError, ValueError):
        observed = {}
    checks = compare(plan, config, observed)
    print("OBSERVED against plan")
    for key, ok in checks.items():
        if key == "filesystem":
            print("OWNER acknowledgements")
        print("PASS" if ok else "BLOCK", key)
    print("MANUAL R06 requires approval, target mount, two-boot marker check and restoration.")
    passed = all(checks.values())
    print("PASS preflight only" if passed else "BLOCK preflight")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
