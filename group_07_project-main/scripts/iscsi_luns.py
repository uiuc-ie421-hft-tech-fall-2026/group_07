#!/usr/bin/env python3
"""Manage the hub's file-backed iSCSI LUNs with tgt (tgtadm).

    iscsi_luns.py list               the LUNs, their sessions and the tgt portal, as JSON
    iscsi_luns.py create NAME MIB    a sparse NAME.img of MIB MiB, exported as BASE:NAME
    iscsi_luns.py delete NAME        remove the target and its file; refused while a session is open
    iscsi_luns.py restore            export every LUN file again, bind tgt to the boot address only

tgt keeps targets in memory only. The LUN files under ISCSI_ROOT are the record of what exists,
and kvm-iscsi.service runs `restore` each time tgt starts. Settings come from
/etc/pikvm/netboot.conf. Every command prints one JSON object; on failure it is {"error": ...}
and the exit status says what kind (see the EXIT_* values).
"""

import argparse
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time
from typing import NamedTuple

EXIT_FAILED = 1
EXIT_INVALID = 2
EXIT_CONFLICT = 3
EXIT_NOT_FOUND = 4
EXIT_UNAVAILABLE = 5
EXIT_NO_SPACE = 6

MIB = 1024 * 1024
MIN_LUN_MIB = 16
ISCSI_PORT = 3260
# tgt's LUN 0 is its controller; the disk is LUN 1, so the iPXE URI names LUN 1.
DISK_LUN = 1
NAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?$")
IQN_BASE_RE = re.compile(r"^iqn\.\d{4}-\d{2}\.[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?(?::[a-z0-9][a-z0-9.-]*)?$")
MOUNT_UUID_RE = re.compile(r"^[0-9A-Fa-f-]{4,128}$")
MOUNT_FSTYPE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,30}$")
DEFAULTS = {
    "ISCSI_ENABLE": "0",
    "ISCSI_ROOT": "/var/lib/kvm/iscsi",
    "ISCSI_EXPECTED_MOUNT": "",
    "ISCSI_IQN_BASE": "iqn.2026-12.lan.kvm-hub",
    "ISCSI_MAX_LUN_BYTES": str(32 * 1024 * MIB),
    "ISCSI_ALLOWED_INITIATORS": "",
    "ADDR": "",
}


class LunError(Exception):
    def __init__(self, message, code=EXIT_FAILED):
        super().__init__(message)
        self.code = code


def test_mode():
    return os.environ.get("ISCSI_LUNS_TEST_MODE") == "1"


def config_path():
    if test_mode():
        return Path(os.environ["ISCSI_LUNS_TEST_CONFIG"])
    return Path("/etc/pikvm/netboot.conf")


def tgtadm_path():
    if test_mode():
        return os.environ["ISCSI_LUNS_TEST_TGTADM"]
    return "/usr/sbin/tgtadm"


def netboot_run_dir():
    override = os.environ.get("ISCSI_LUNS_TEST_RUN_DIR")
    return Path(override if override and test_mode() else "/run/kvm-netboot")


# --- optional external backing identity ------------------------------------------------------

class ExpectedMount(NamedTuple):
    uuid: str
    mountpoint: str
    fstype: str


class MountEntry(NamedTuple):
    source: str
    mountpoint: str
    fstype: str


def normalize_path(path):
    return os.path.normpath(str(path))


def path_within(path, mountpoint):
    """Whether the normalized absolute path is mountpoint or one of its children."""
    path = normalize_path(path)
    mountpoint = normalize_path(mountpoint)
    if mountpoint == "/":
        return path.startswith("/")
    return path == mountpoint or path.startswith(mountpoint.rstrip(os.sep) + os.sep)


def parse_expected_mount(text):
    """Parse 'UUID=<filesystem-uuid> <mountpoint> <fstype>' without mounting anything."""
    parts = text.split()
    if len(parts) != 3:
        raise ValueError("use 'UUID=<filesystem-uuid> <mountpoint> <fstype>'")
    identity, mountpoint, fstype = parts
    if not identity.startswith("UUID="):
        raise ValueError("the identity must be UUID=<filesystem-uuid>")
    uuid = identity[len("UUID="):]
    if not MOUNT_UUID_RE.match(uuid) or not re.search(r"[0-9A-Fa-f]", uuid):
        raise ValueError("the filesystem UUID must be 4 to 128 hexadecimal characters or hyphens")
    if not mountpoint.startswith("/"):
        raise ValueError("the mountpoint must be an absolute path")
    mountpoint = normalize_path(mountpoint)
    if mountpoint == "/":
        raise ValueError("the root filesystem is not an external backing mount")
    if not MOUNT_FSTYPE_RE.match(fstype):
        raise ValueError("the filesystem type must be a short filesystem name such as ext4")
    return ExpectedMount(uuid.lower(), mountpoint, fstype)


def mount_table_path():
    override = os.environ.get("ISCSI_LUNS_TEST_MOUNTS")
    return Path(override if override and test_mode() else "/proc/self/mounts")


def uuid_dir_path():
    override = os.environ.get("ISCSI_LUNS_TEST_UUID_DIR")
    return Path(override if override and test_mode() else "/dev/disk/by-uuid")


def mount_unescape(value):
    # /proc/self/mounts octal-escapes spaces and other unsafe bytes (\040, \011, \012, \134).
    return re.sub(r"\\([0-7]{3})", lambda match: chr(int(match.group(1), 8)), value)


def parse_mount_table(text):
    entries = []
    for line in text.splitlines():
        fields = line.split()
        if len(fields) < 3:
            continue
        source, mountpoint, fstype = (mount_unescape(field) for field in fields[:3])
        if not mountpoint.startswith("/"):
            continue
        entries.append(MountEntry(source, normalize_path(mountpoint), fstype))
    return entries


def symlink_problem(path):
    """Why an expected-external root path is unsafe because of a link, or ''."""
    normalized = Path(normalize_path(path))
    if not normalized.is_absolute():
        return ""
    current = Path(normalized.anchor)
    for part in normalized.parts[1:]:
        current = current / part
        try:
            metadata = current.lstat()
        except FileNotFoundError:
            break
        except OSError as error:
            return f"could not inspect every component of ISCSI_ROOT ({current}: {error})"
        if stat.S_ISLNK(metadata.st_mode):
            return f"ISCSI_ROOT must not contain a symbolic link when ISCSI_EXPECTED_MOUNT is set ({current})"
    return ""


def mounted_source_uuid(source):
    """(filesystem UUID, problem) for a mount-table source, using only read-only udev links."""
    if source.startswith("UUID="):
        return source[len("UUID="):].lower(), ""
    if not source.startswith("/"):
        return None, f"mounted source {source!r} is not a block-device path"
    uuid_root = os.path.abspath(str(uuid_dir_path()))
    source_path = normalize_path(source)
    direct_prefix = uuid_root.rstrip(os.sep) + os.sep
    if source_path.startswith(direct_prefix):
        direct = source_path[len(direct_prefix):]
        if direct and os.sep not in direct:
            return direct.lower(), ""
    try:
        entries = list(os.scandir(uuid_root))
    except OSError as error:
        return None, f"could not inspect {uuid_root}: {error}"
    source_real = os.path.realpath(source)
    matches = []
    for entry in entries:
        try:
            if entry.is_symlink() and os.path.realpath(entry.path) == source_real:
                matches.append(entry.name)
        except OSError:
            continue
    matches = sorted(set(matches))
    if len(matches) == 1:
        return matches[0].lower(), ""
    if matches:
        return None, f"multiple filesystem UUID links in {uuid_root} name {source}"
    return None, f"no filesystem UUID link in {uuid_root} names {source}"


def effective_mount(entries, path):
    """The mount a lookup of path actually resolves on: the last covering entry in table order.

    A mount is attached to a dentry of the filesystem visible at its mountpoint when it was
    mounted. A later mount on the same or an ancestor mountpoint therefore hides every earlier
    mount beneath it: path resolution crosses into the covering filesystem and never reaches
    the hidden entries. Anything that would shadow an entry necessarily covers the path too,
    so the last covering entry in /proc/self/mounts order is the one resolution ends on —
    mountpoint depth is irrelevant once stacking order is accounted for.
    """
    best = None
    for entry in entries:
        if path_within(path, entry.mountpoint):
            best = entry
    return best


def backing_problem(settings):
    """Why the configured external backing is absent or different, or '' when it is verified.

    This deliberately reads mount state only. It never mounts, formats, creates or otherwise
    initializes the volume. With no ISCSI_EXPECTED_MOUNT the legacy opt-out lab behavior is used.
    """
    expected = settings.expected_mount
    if expected is None:
        return ""
    problem = symlink_problem(settings.root)
    if problem:
        return problem
    try:
        entries = parse_mount_table(mount_table_path().read_text())
    except OSError as error:
        return f"could not read the mount table to verify ISCSI_EXPECTED_MOUNT: {error}"
    effective = effective_mount(entries, settings.root)
    exact = any(entry.mountpoint == expected.mountpoint for entry in entries)
    if effective is None or effective.mountpoint != expected.mountpoint:
        if exact:
            return (f"ISCSI_ROOT is covered by another mount over {expected.mountpoint}; "
                    "refusing to use fallback storage")
        return (f"expected iSCSI backing UUID={expected.uuid} is not mounted as {expected.fstype} "
                f"at {expected.mountpoint}; refusing to use fallback storage")
    if effective.fstype != expected.fstype:
        return (f"backing mount {expected.mountpoint} is {effective.fstype}, not expected "
                f"{expected.fstype}; refusing to use fallback storage")
    uuid, problem = mounted_source_uuid(effective.source)
    if uuid is None:
        return (f"could not verify the backing filesystem identity for {effective.source}: {problem}; "
                "refusing to use fallback storage")
    if uuid != expected.uuid:
        return (f"backing mount {expected.mountpoint} has filesystem UUID={uuid}, not expected "
                f"UUID={expected.uuid}; refusing to use fallback storage")
    return ""


def require_backing(settings):
    problem = backing_problem(settings)
    if problem:
        raise LunError(problem, EXIT_UNAVAILABLE)


def published_boot_address():
    """The host part of kvm-netboot's http-host file (host:port), or "" while it is missing."""
    try:
        text = (netboot_run_dir() / "http-host").read_text().strip()
    except OSError:
        return ""
    host = text.rsplit(":", 1)[0] if ":" in text else text
    try:
        return str(ipaddress.IPv4Address(host))
    except ValueError:
        return ""


def wait_for_published_address(values, seconds=None, sleep=time.sleep):
    """kvm-iscsi runs again when kvm-netboot restarts (a new lease), and kvm-netboot publishes its
    address a moment after it starts: with ADDR=auto, wait for it so tgt listens on the new one."""
    enabled = values.get("ISCSI_ENABLE", "").strip().lower() in ("1", "yes", "true", "on")
    if values.get("ADDR", "").split("/", 1)[0].strip() != "auto" or not enabled:
        return
    if seconds is None:
        try:
            seconds = float(os.environ.get("ISCSI_LUNS_ADDRESS_WAIT", "30"))
        except ValueError as error:
            raise LunError("ISCSI_LUNS_ADDRESS_WAIT must be a number of seconds", EXIT_INVALID) from error
    deadline = time.monotonic() + seconds
    while not published_boot_address() and time.monotonic() < deadline:
        sleep(0.5)


def read_config(path):
    try:
        metadata = path.lstat()
    except FileNotFoundError as error:
        raise LunError(f"{path} is missing", EXIT_UNAVAILABLE) from error
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_mode & 0o022:
        raise LunError("netboot config must be a regular file that only root can change", EXIT_UNAVAILABLE)
    if not test_mode() and metadata.st_uid != 0:
        raise LunError("netboot config must be root owned", EXIT_UNAVAILABLE)
    values = dict(DEFAULTS)
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


class Settings:
    """The iSCSI settings, checked. `problem` says why LUNs cannot be changed, or is empty."""

    def __init__(self, values):
        self.enabled = values["ISCSI_ENABLE"].strip().lower() in ("1", "yes", "true", "on")
        self.root = Path(values["ISCSI_ROOT"])
        self.iqn_base = values["ISCSI_IQN_BASE"].strip()
        self.problem = ""
        self.boot_address = ""
        self.follows_hub = False
        self.initiators = []
        self.expected_mount = None
        try:
            self.max_bytes = int(values["ISCSI_MAX_LUN_BYTES"])
        except ValueError:
            self.max_bytes = 0
        address = values["ADDR"].split("/", 1)[0].strip()
        problems = []
        if address == "auto":
            # Proxy netboot with ADDR=auto: kvm-netboot publishes the address it found on IFACE.
            self.follows_hub = True
            address = published_boot_address()
            if not address:
                problems.append(f"ADDR is auto and kvm-netboot has not published the hub's address in {netboot_run_dir() / 'http-host'}; start netboot first")
        try:
            self.boot_address = str(ipaddress.IPv4Address(address)) if address else ""
        except ValueError:
            self.boot_address = ""
        for raw in values["ISCSI_ALLOWED_INITIATORS"].replace(",", " ").split():
            try:
                self.initiators.append(str(ipaddress.ip_address(raw)))
            except ValueError:
                problems.append(f"ISCSI_ALLOWED_INITIATORS has {raw!r}, which is not an IP address")
        raw_expected = values["ISCSI_EXPECTED_MOUNT"].strip()
        if raw_expected:
            try:
                self.expected_mount = parse_expected_mount(raw_expected)
            except ValueError as error:
                problems.append(f"ISCSI_EXPECTED_MOUNT is invalid: {error}")
        if not self.enabled:
            problems.insert(0, "ISCSI_ENABLE is not 1")
        if not self.root.is_absolute():
            problems.append("ISCSI_ROOT must be an absolute path")
        elif self.expected_mount is not None and not path_within(self.root, self.expected_mount.mountpoint):
            problems.append("ISCSI_ROOT must be the ISCSI_EXPECTED_MOUNT mountpoint or a directory beneath it")
        if not IQN_BASE_RE.match(self.iqn_base) or len(self.iqn_base) > 180:
            problems.append("ISCSI_IQN_BASE must look like iqn.2026-12.lan.example")
        if self.max_bytes < MIN_LUN_MIB * MIB:
            problems.append(f"ISCSI_MAX_LUN_BYTES must be at least {MIN_LUN_MIB} MiB")
        if not self.boot_address and not problems:
            problems.append("ADDR must hold the hub's IPv4 address on the boot network, or auto")
        if not self.initiators:
            problems.append("ISCSI_ALLOWED_INITIATORS lists no target address")
        self.problem = "; ".join(problems)

    @property
    def portal(self):
        return f"{self.boot_address}:{ISCSI_PORT}"

    def iqn(self, name):
        return f"{self.iqn_base}:{name}"

    def uri(self, name):
        # iscsi:<server>:<protocol>:<port>:<lun>:<target>; empty fields take iPXE's defaults. With
        # ADDR=auto the server is "hub": kvm-web's menu puts in the address kvm-netboot last
        # published (${boot-host}), so the entry still works after the hub's lease changes.
        server = "hub" if self.follows_hub else self.boot_address
        return f"iscsi:{server}:::{DISK_LUN}:{self.iqn(name)}"


def check_name(name):
    if not NAME_RE.match(name or ""):
        raise LunError("name must be 1 to 32 lowercase letters, digits or inner hyphens", EXIT_INVALID)
    return name


# --- tgtadm ---------------------------------------------------------------------------------

def tgtadm(*args, check=True):
    try:
        result = subprocess.run([tgtadm_path(), "--lld", "iscsi", *args], text=True,
                                capture_output=True, timeout=20)
    except FileNotFoundError as error:
        raise LunError("tgtadm is not installed (apt install tgt)", EXIT_UNAVAILABLE) from error
    except (OSError, subprocess.TimeoutExpired) as error:
        raise LunError(f"tgtadm did not run: {error}") from error
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout).strip().splitlines()
        message = detail[-1] if detail else f"exit status {result.returncode}"
        if "not connected" in message or "can't connect" in message.lower():
            raise LunError("tgt is not running (systemctl start tgt)", EXIT_UNAVAILABLE)
        raise LunError(f"tgtadm {' '.join(args[:4])} failed: {message}")
    return result


def parse_targets(text):
    """Read target inventory, preserving LUN numbers and connection evidence separately from ACLs."""
    targets = {}
    current = None
    section = ""
    lun = None
    lun_readonly = None
    lun_swp = None
    for line in text.splitlines():
        header = re.match(r"^Target (\d+): (\S+)\s*$", line)
        if header:
            current = {"tid": int(header.group(1)), "sessions": 0, "acl": [], "backing": [],
                       "lun_numbers": [], "write_protected": [], "clients": [], "peers": [],
                       "duplicate": header.group(2) in targets}
            lun = None
            lun_readonly = None
            lun_swp = None
            targets[header.group(2)] = current
            section = ""
            continue
        if current is None or not line.strip():
            continue
        stripped = line.strip()
        indent = len(line) - len(line.lstrip())
        if indent <= 4 and stripped.endswith("information:"):
            section = stripped
            continue
        if section == "I_T nexus information:" and re.match(r"^I_T nexus: \d+", stripped):
            current["sessions"] += 1
        elif section == "I_T nexus information:" and stripped.startswith("Initiator:"):
            current["clients"].append(stripped.partition(":")[2].strip().partition(" ")[0])
        elif section == "I_T nexus information:" and stripped.startswith("IP Address:"):
            current["peers"].append(stripped.partition(":")[2].strip())
        elif section == "LUN information:" and stripped.startswith("LUN:"):
            lun = stripped.partition(":")[2].strip()
            lun_readonly = None
            lun_swp = None
        elif section == "LUN information:" and stripped.startswith("Readonly:"):
            lun_readonly = stripped.rpartition(":")[2].strip() == "Yes"
        elif section == "LUN information:" and stripped.startswith("SWP:"):
            lun_swp = stripped.rpartition(":")[2].strip() == "Yes"
        elif section == "ACL information:":
            current["acl"].append(stripped)
        elif section == "LUN information:" and stripped.startswith("Backing store path:"):
            path = stripped.split(":", 1)[1].strip()
            if path and path != "None":
                current["backing"].append(path)
                current["lun_numbers"].append(lun)
                current["write_protected"].append(lun_readonly is not False or lun_swp is not False)
    return targets


def live_targets():
    return parse_targets(tgtadm("--mode", "target", "--op", "show").stdout)


def live_portals():
    shown = tgtadm("--mode", "portal", "--op", "show").stdout
    return [m.group(1) for m in re.finditer(r"^\s*Portal:\s*(\S+?)(?:,\d+)?\s*$", shown, re.M)]


def free_tid(targets):
    used = {target["tid"] for target in targets.values()}
    tid = 1
    while tid in used:
        tid += 1
    return tid


def export(settings, name, path, targets):
    """Create the target for one LUN file. Removes what it made if a step fails."""
    require_backing(settings)
    tid = free_tid(targets)
    iqn = settings.iqn(name)
    tgtadm("--mode", "target", "--op", "new", "--tid", str(tid), "--targetname", iqn)
    try:
        tgtadm("--mode", "logicalunit", "--op", "new", "--tid", str(tid), "--lun", str(DISK_LUN),
               "--backing-store", str(path))
        for address in settings.initiators:
            tgtadm("--mode", "target", "--op", "bind", "--tid", str(tid), "--initiator-address", address)
    except LunError:
        tgtadm("--mode", "target", "--op", "delete", "--tid", str(tid), check=False)
        raise
    targets[iqn] = {"tid": tid, "sessions": 0, "acl": list(settings.initiators), "backing": [str(path)]}


def match_acl(settings, target):
    """Bind the configured initiator addresses and unbind any other."""
    tid = str(target["tid"])
    for address in settings.initiators:
        if address not in target["acl"]:
            tgtadm("--mode", "target", "--op", "bind", "--tid", tid, "--initiator-address", address)
    for address in target["acl"]:
        if address not in settings.initiators:
            tgtadm("--mode", "target", "--op", "unbind", "--tid", tid, "--initiator-address", address)
    target["acl"] = list(settings.initiators)


def bind_portal(settings):
    """Listen on the boot address alone. tgtd starts on every address, so remove those first:
    Linux refuses the specific address while the wildcard holds the port. Returns whether the
    boot address is the only portal."""
    portals = live_portals()
    ok = True
    for portal in portals:
        if portal != settings.portal:
            if tgtadm("--mode", "portal", "--op", "delete", "--param", f"portal={portal}",
                      check=False).returncode != 0:
                ok = False
    if settings.portal not in portals:
        if tgtadm("--mode", "portal", "--op", "new", "--param", f"portal={settings.portal}",
                  check=False).returncode != 0:
            ok = False
    return ok


# --- LUN files ------------------------------------------------------------------------------

def prepare_root(settings):
    # With an expected external mount, prove the path is that mount before even creating a
    # missing directory: an empty directory on the root filesystem is not usable backing.
    require_backing(settings)
    try:
        settings.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        metadata = settings.root.lstat()
    except OSError as error:
        raise LunError(f"could not prepare {settings.root}: {error}") from error
    if not stat.S_ISDIR(metadata.st_mode):
        raise LunError(f"{settings.root} is not a directory")
    # Directory creation can complete a previously missing path. Prove that the path that now
    # exists is still the verified mount, and that no link appeared in it, before it is used.
    require_backing(settings)


def lun_files(settings):
    """{name: (path, stat)} for every regular NAME.img in the root. Links are ignored."""
    found = {}
    try:
        entries = list(os.scandir(settings.root))
    except FileNotFoundError:
        return found
    for entry in entries:
        if not entry.name.endswith(".img") or not NAME_RE.match(entry.name[:-4]):
            continue
        try:
            metadata = entry.stat(follow_symlinks=False)
        except OSError:
            continue  # the entry vanished or changed between the scan and the stat
        if stat.S_ISREG(metadata.st_mode):
            found[entry.name[:-4]] = (Path(entry.path), metadata)
    return found


def allocated(metadata):
    return metadata.st_blocks * 512


def describe(settings, name, metadata, target, others=None):
    """One LUN's row. `others` are targets under other names that serve its file."""
    others = others or {}
    row = {
        "name": name,
        "iqn": settings.iqn(name),
        "target": settings.uri(name),
        "size": metadata.st_size,
        "allocated": allocated(metadata),
        "exported": target is not None,
        "sessions": sum(item["sessions"] for item in ([target] if target else []) + list(others.values())),
        "initiators": target["acl"] if target else [],
    }
    if others:
        row["servedAs"] = sorted(others)
    return row


def locked(settings):
    prepare_root(settings)
    lock = open(settings.root / ".iscsi-luns.lock", "a+b")
    fcntl.flock(lock, fcntl.LOCK_EX)
    return lock


def require_usable(settings):
    if settings.problem:
        raise LunError(f"iSCSI is not configured: {settings.problem}", EXIT_UNAVAILABLE)


# --- one image, one name --------------------------------------------------------------------

def same_file(one, other):
    """Whether two paths name the same file, however each is spelled or linked."""
    try:
        return os.path.samefile(one, other)
    except OSError:
        return os.path.realpath(one) == os.path.realpath(other)


def serves(target, path):
    return any(same_file(backing, path) for backing in target["backing"])


def other_names(settings, name, path, targets):
    """{iqn: target} serving the LUN's file under any name but its current one."""
    return {iqn: target for iqn, target in targets.items() if iqn != settings.iqn(name) and serves(target, path)}


def made_here(settings, name, iqn, target):
    """Whether this helper made a target that serves NAME.img: one disk, at its LUN, under that name
    with any base (ISCSI_IQN_BASE may have changed since) or under the current base."""
    base, _, suffix = iqn.rpartition(":")
    return (target["lun_numbers"] == [str(DISK_LUN)] and bool(IQN_BASE_RE.match(base))
            and (suffix == name or base == settings.iqn_base))


def remove_idle(iqn, targets):
    """Remove a target that has no session, from tgt and from `targets`. Returns whether it went."""
    target = targets[iqn]
    # Without --force tgtd also refuses a target that gained a session meanwhile.
    if target["sessions"] or tgtadm("--mode", "target", "--op", "delete", "--tid", str(target["tid"]),
                                    check=False).returncode != 0:
        return False
    del targets[iqn]
    return True


def free_image(settings, name, path, targets):
    """Remove this helper's idle targets that serve the file under another name. Returns the names
    removed, and the targets that stay because they are in use or were not made here."""
    dropped, holding = [], {}
    for iqn, target in sorted(other_names(settings, name, path, targets).items()):
        if made_here(settings, name, iqn, target) and remove_idle(iqn, targets):
            dropped.append(iqn)
        else:
            holding[iqn] = target
    return dropped, holding


# --- commands -------------------------------------------------------------------------------

def rescue_evidence(settings, files, targets):
    """Only the private rescue query needs a target ID. Do not include raw session data in the LUN API."""
    rows = []
    for name, (path, _) in files.items():
        iqn = settings.iqn(name)
        target = targets.get(iqn)
        if (not target or target["duplicate"] or target["backing"] != [str(path)]
                or target["lun_numbers"] != [str(DISK_LUN)]):
            continue
        row = {"iqn": iqn}
        if len(settings.initiators) == 1 and target["acl"] == settings.initiators:
            row["initiator"] = settings.initiators[0]
            if target["sessions"] == 1 and target["peers"] == settings.initiators and len(target["clients"]) == 1:
                match = re.fullmatch(r"iqn[.]2026-12[.]lan[.]kvm-rescue:([a-z0-9][a-z0-9_-]{0,62})",
                                     target["clients"][0])
                if match:
                    row["sessionTarget"] = match[1]
        rows.append(row)
    return rows


def cmd_list(settings, rescue=False):
    backing = backing_problem(settings)
    # Fallback storage never counts as LUN inventory: a stray NAME.img in an unmounted
    # mountpoint directory is not one of the hub's backing files.
    files = {} if backing else lun_files(settings)
    targets, portals, daemon = {}, [], False
    if settings.enabled and not backing:
        try:
            targets = live_targets()
            portals = live_portals()
            daemon = True
        except LunError:
            targets, portals, daemon = {}, [], False
    if rescue:
        return {"configurationValid": not settings.problem, "backingProblem": bool(backing),
                "daemonRunning": daemon, "portal": settings.portal if settings.boot_address else "",
                "actualPortals": portals, "exports": rescue_evidence(settings, files, targets)}
    free = None
    if not backing:
        try:
            usage = os.statvfs(settings.root)
            free = usage.f_bavail * usage.f_frsize
        except OSError:
            free = None
    portal_problem = ""
    if daemon and settings.boot_address and sorted(portals) != [settings.portal]:
        actual = ", ".join(portals) if portals else "no portal"
        portal_problem = (f"tgt listens on {actual}, not the current boot portal {settings.portal} alone; "
                          "restart kvm-iscsi after kvm-netboot publishes its address")
    problem = "; ".join(part for part in (settings.problem, backing, portal_problem) if part)
    return {
        "enabled": settings.enabled,
        "problem": problem,
        "daemonRunning": daemon,
        "portal": settings.portal if settings.boot_address else "",
        "actualPortals": portals,
        "iqnBase": settings.iqn_base,
        "allowedInitiators": settings.initiators,
        "maxLunBytes": settings.max_bytes,
        "freeBytes": free,
        "luns": [describe(settings, name, files[name][1], targets.get(settings.iqn(name)),
                          other_names(settings, name, files[name][0], targets))
                 for name in sorted(files)],
    }


def cmd_create(settings, name, size_mib):
    check_name(name)
    require_usable(settings)
    if size_mib < MIN_LUN_MIB:
        raise LunError(f"size must be at least {MIN_LUN_MIB} MiB", EXIT_INVALID)
    size = size_mib * MIB
    if size > settings.max_bytes:
        raise LunError(f"size is over ISCSI_MAX_LUN_BYTES ({settings.max_bytes // MIB} MiB)", EXIT_INVALID)
    with locked(settings):
        files = lun_files(settings)
        path = settings.root / f"{name}.img"
        if name in files or os.path.lexists(path):
            raise LunError(f"a LUN named {name} already exists", EXIT_CONFLICT)
        targets = live_targets()
        if settings.iqn(name) in targets:
            raise LunError(f"tgt already has a target {settings.iqn(name)}", EXIT_CONFLICT)
        # A target can outlive its file. Clear it before a new file takes the same path.
        _, holding = free_image(settings, name, path, targets)
        if holding:
            raise LunError(f"tgt target {', '.join(holding)} still uses {path.name}; shut down whatever "
                           "is logged in to it, or remove it, then try again", EXIT_CONFLICT)
        # Each sparse file may still grow to its full size, so what is free must hold this one
        # and the rest of every other.
        promised = sum(max(0, meta.st_size - allocated(meta)) for _, meta in files.values())
        usage = os.statvfs(settings.root)
        free = usage.f_bavail * usage.f_frsize
        if size + promised > free:
            raise LunError(f"not enough free space: {size // MIB} MiB asked, {max(0, free - promised) // MIB} MiB "
                           "left once the other LUNs are full", EXIT_NO_SPACE)
        # The identity is checked again immediately before bytes are allocated, not only when
        # the lock was opened. Verification is read-only; it never mounts or initializes a volume.
        require_backing(settings)
        temporary = settings.root / f".{name}.img.part"
        try:
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        except FileExistsError:
            os.unlink(temporary)
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            os.ftruncate(descriptor, size)
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        try:
            # link refuses an existing name, so nothing is ever overwritten.
            os.link(temporary, path)
        finally:
            os.unlink(temporary)
        try:
            export(settings, name, path, targets)
        except LunError as error:
            # A tgt failure happens after the verified file was made, so clean it up. If backing
            # itself became unverifiable, the same pathname may now belong to another volume;
            # leave it alone rather than deleting uncertain storage.
            if error.code != EXIT_UNAVAILABLE:
                path.unlink()
            raise
        try:
            portal = bind_portal(settings)
        except LunError:
            portal = False
        result = describe(settings, name, path.stat(), targets[settings.iqn(name)])
        result["portalBound"] = portal
        return result


def cmd_delete(settings, name):
    check_name(name)
    require_usable(settings)
    with locked(settings):
        files = lun_files(settings)
        targets = live_targets()
        iqn = settings.iqn(name)
        if name not in files and iqn not in targets:
            raise LunError(f"no LUN named {name}", EXIT_NOT_FOUND)
        # Every target serving this image goes, under whatever name: an earlier ISCSI_IQN_BASE leaves
        # its target behind until tgt restarts. So does this name's own target when it has no disk
        # (a half-made export) or there is no image left.
        serving = {}
        for other, target in targets.items():
            if ((other == iqn and (name not in files or not target["backing"]))
                    or (name in files and any(same_file(path, files[name][0]) for path in target["backing"]))):
                serving[other] = target
        busy = [f"{other} ({target['sessions']})" for other, target in serving.items() if target["sessions"]]
        if busy:
            raise LunError(f"{name} has open session(s) on {', '.join(busy)}; shut the target down "
                           "or log it out first", EXIT_CONFLICT)
        require_backing(settings)
        removed = []
        for other, target in sorted(serving.items(), key=lambda item: item[1]["tid"]):
            try:
                # Without --force tgtd also refuses a target that gained a session meanwhile.
                gone = tgtadm("--mode", "target", "--op", "delete", "--tid", str(target["tid"]),
                              check=False).returncode == 0
            except LunError:
                gone = False
            if not gone:
                done = f"; already removed: {', '.join(removed)}" if removed else ""
                raise LunError(f"tgt did not remove {other}; it may have just gained a session. "
                               f"{name}.img is kept{done}", EXIT_CONFLICT)
            removed.append(other)
        if name in files:
            files[name][0].unlink()
        return {"deleted": name, "iqn": iqn, "target": settings.uri(name)}


def cmd_restore(settings):
    if not settings.enabled:
        return {"enabled": False, "exported": [], "updated": [], "removed": []}
    require_usable(settings)
    with locked(settings):
        files = lun_files(settings)
        targets = live_targets()
        # Verify the backing again inside the lock, immediately before tgt is touched: when no
        # LUN files are visible nothing else re-checks it, and restore must never bind portals
        # or drop session-less in-memory exports of files it cannot actually see.
        require_backing(settings)
        portal = bind_portal(settings)
        exported, updated, removed, failed = [], [], [], []
        dropped, held = [], []
        for name in sorted(files):
            iqn = settings.iqn(name)
            try:
                gone, holding = free_image(settings, name, files[name][0], targets)
                dropped += gone
                if holding:
                    # Another name has the file and keeps it, so this name must not serve it too.
                    target = targets.get(iqn)
                    if target and serves(target, files[name][0]) and remove_idle(iqn, targets):
                        dropped.append(iqn)
                    # An address taken off the list loses its access under the old name as well.
                    for other, kept in holding.items():
                        if made_here(settings, name, other, kept) and sorted(kept["acl"]) != sorted(settings.initiators):
                            match_acl(settings, kept)
                            updated.append(name)
                    held.append({"name": name, "servedAs": sorted(holding),
                                 "sessions": sum(kept["sessions"] for kept in holding.values())})
                    continue
                target = targets.get(iqn)
                if target is None:
                    export(settings, name, files[name][0], targets)
                    exported.append(name)
                elif sorted(target["acl"]) != sorted(settings.initiators):
                    require_backing(settings)
                    match_acl(settings, target)
                    updated.append(name)
            except LunError as error:
                if error.code == EXIT_UNAVAILABLE:
                    raise
                failed.append(f"{name}: {error}")
        # A target of ours whose file is gone was removed by hand; drop it unless in use.
        prefix = settings.iqn_base + ":"
        for iqn, target in sorted(targets.items()):
            name = iqn[len(prefix):] if iqn.startswith(prefix) else None
            if name is None or name in files or target["sessions"]:
                continue
            if tgtadm("--mode", "target", "--op", "delete", "--tid", str(target["tid"]),
                      check=False).returncode == 0:
                removed.append(name)
        if failed:
            raise LunError("could not export " + "; ".join(failed))
        if not portal:
            raise LunError(f"tgt could not listen on {settings.portal} alone; is {settings.boot_address} "
                           "on the boot interface yet?", EXIT_UNAVAILABLE)
        result = {"enabled": True, "portal": settings.portal, "exported": exported,
                  "updated": updated, "removed": removed}
        if dropped:
            result["dropped"] = dropped
        # Not a failure: every other LUN is up, and the unit must not fail at each hub start.
        if held:
            result["held"] = held
            for item in held:
                print(f"iscsi_luns: {item['name']}.img is not exported as {settings.iqn(item['name'])}: "
                      f"{', '.join(item['servedAs'])} still serves it ({item['sessions']} open session(s)). "
                      "Log that server out or remove that target, then restart kvm-iscsi.", file=sys.stderr)
        return result


class Parser(argparse.ArgumentParser):
    """Usage errors are JSON too, so kvm-web can pass them on."""

    def error(self, message):
        print(json.dumps({"error": message}))
        self.exit(EXIT_INVALID, f"iscsi_luns: {message}\n")


def main(argv=None):
    parser = Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list").add_argument("--rescue", action="store_true")
    create = commands.add_parser("create")
    create.add_argument("name")
    create.add_argument("size_mib", type=int)
    delete = commands.add_parser("delete")
    delete.add_argument("name")
    commands.add_parser("restore")
    args = parser.parse_args(argv)
    try:
        values = read_config(config_path())
        if args.command == "restore":
            wait_for_published_address(values)
        settings = Settings(values)
        if args.command == "list":
            result = cmd_list(settings, rescue=args.rescue)
        elif args.command == "create":
            result = cmd_create(settings, args.name, args.size_mib)
        elif args.command == "delete":
            result = cmd_delete(settings, args.name)
        else:
            result = cmd_restore(settings)
    except LunError as error:
        print(json.dumps({"error": str(error)}))
        print(f"iscsi_luns: {error}", file=sys.stderr)
        return error.code
    except (OSError, KeyError) as error:
        print(json.dumps({"error": f"iSCSI helper failed: {error}"}))
        print(f"iscsi_luns: {error}", file=sys.stderr)
        return EXIT_FAILED
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
