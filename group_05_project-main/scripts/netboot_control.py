#!/usr/bin/env python3
"""Atomically toggle the isolated netboot services and their ENABLE flag."""

import argparse
import fcntl
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile


class ControlError(Exception):
    pass


def config_path():
    if os.environ.get("NETBOOT_CONTROL_TEST_MODE") == "1":
        return Path(os.environ["NETBOOT_CONTROL_TEST_CONFIG"])
    return Path("/etc/pikvm/netboot.conf")


def systemctl_path():
    if os.environ.get("NETBOOT_CONTROL_TEST_MODE") == "1":
        return os.environ["NETBOOT_CONTROL_TEST_SYSTEMCTL"]
    return "/usr/bin/systemctl"


def read_config(path):
    metadata = path.lstat()
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_mode & 0o077:
        raise ControlError("netboot config must be a private regular file")
    if os.environ.get("NETBOOT_CONTROL_TEST_MODE") != "1" and metadata.st_uid != 0:
        raise ControlError("netboot config must be root owned")
    lines = path.read_text().splitlines(keepends=True)
    positions = [index for index, line in enumerate(lines) if line.startswith("ENABLE=")]
    if len(positions) != 1 or lines[positions[0]].strip() not in ("ENABLE=0", "ENABLE=1"):
        raise ControlError("netboot config must contain one literal ENABLE=0 or ENABLE=1")
    return lines, positions[0], lines[positions[0]].strip() == "ENABLE=1"


def write_config(path, lines, position, enabled):
    lines = list(lines)
    lines[position] = "ENABLE=1\n" if enabled else "ENABLE=0\n"
    descriptor, temporary = tempfile.mkstemp(prefix=".netboot-conf-", dir=path.parent)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w") as stream:
            stream.writelines(lines)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def service(*args):
    try:
        subprocess.run([systemctl_path(), *args], check=True, timeout=20,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
        raise ControlError("netboot service action failed") from error


def set_enabled(path, desired):
    # Lock a separate persistent file because replacing the config changes its inode.
    lock_path = path.parent / ".netboot-control.lock"
    with open(lock_path, "a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        lines, position, previous = read_config(path)
        if previous == desired:
            return previous
        write_config(path, lines, position, desired)
        try:
            if desired:
                service("enable", "--now", "kvm-netboot.service")
                service("enable", "--now", "kvm-boot-http.service")
            else:
                service("disable", "--now", "kvm-netboot.service")
                service("disable", "--now", "kvm-boot-http.service")
        except ControlError:
            write_config(path, lines, position, previous)
            # Best effort: restore service state consistent with the old config.
            for unit in ("kvm-netboot.service", "kvm-boot-http.service"):
                try:
                    service("enable" if previous else "disable", "--now", unit)
                except ControlError:
                    pass
            raise
        return desired


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("state", choices=("enable", "disable"))
    args = parser.parse_args(argv)
    try:
        enabled = set_enabled(config_path(), args.state == "enable")
        print(json.dumps({"enabled": enabled}))
        return 0
    except (ControlError, OSError, KeyError) as error:
        print(f"netboot control: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
