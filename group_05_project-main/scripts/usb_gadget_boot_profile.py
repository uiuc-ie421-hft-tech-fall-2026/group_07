#!/usr/bin/env python3
"""Apply an optional root-owned USB profile after the baseline gadget starts."""

from pathlib import Path
import subprocess
import sys

from usb_gadget_apply import FUNCTIONS, apply


PROFILE_FILE = Path("/etc/kvm/usb-profile.conf")
GADGET = Path("/sys/kernel/config/usb_gadget/pikvm")


def read_profile(path=PROFILE_FILE, owner_uid=0):
    try:
        stat = path.lstat()
    except FileNotFoundError:
        return "kvm"
    if not path.is_file() or path.is_symlink() or stat.st_uid != owner_uid or stat.st_mode & 0o022:
        raise ValueError("USB profile file must be root-owned, regular, and not group/world writable")
    lines = [line.strip() for line in path.read_text().splitlines()
             if line.strip() and not line.lstrip().startswith("#")]
    if len(lines) != 1 or not lines[0].startswith("PROFILE="):
        raise ValueError("USB profile file must contain one PROFILE=kvm|netboot|full line")
    profile = lines[0].split("=", 1)[1]
    if profile not in FUNCTIONS:
        raise ValueError("invalid USB profile")
    return profile


def main():
    try:
        profile = read_profile()
        if profile != "kvm":
            apply(GADGET, profile, modprobe=lambda: subprocess.run(["modprobe", "usb_f_ncm"], check=True))
        print(f"USB gadget profile: {profile}")
        return 0
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"USB boot profile failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
