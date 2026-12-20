#!/usr/bin/env python3
"""Read-only report of the installed release, unit startup intent and stream heartbeat.

The report is intentionally narrow: systemd values are parsed through an allowlist,
systemctl stderr is discarded, unit command lines and environment are never emitted,
and filesystem paths supplied by the caller are used only for reading state.  stdout is
JSON so it can be copied into a handoff without first redacting operational noise.

Release residency
-----------------
Each service record also carries a ``release_residency`` object: whether the unit's
running processes still reference a release tree other than the installed one.  The
mechanism mirrors the read-only half of ``activate_release.sh``'s pruning guard —
processes are found through the unit's reported main pid and its cgroup's
``cgroup.procs`` entries, then each process's ``/proc/<pid>/cwd`` and ``exe`` symlink
text is classified lexically against the releases directory.  Nothing is resolved
strictly, because a dangling target is exactly what this report exists to surface, and
nothing is written, restarted or signalled.  The per-service ``state`` is one of:

- ``current_release`` — every release-tree reference points into the installed release
- ``previous_release`` — some reference points into the release ``releases/previous``
  names (the normal shape right after a selective-restart deploy)
- ``old_release`` — some reference points into a release that is neither current nor
  previous but still on disk
- ``missing_release`` — some reference points into a release tree that is deleted or
  dangling (including the kernel's own `` (deleted)`` link marker); the process is
  running on borrowed time and a restart moves it onto the installed release
- ``runtime_only`` — running, but no cwd/exe reference lands inside any release tree
  (for example ``/run`` or a virtualenv interpreter); not a staleness signal by itself
- ``not_running`` — the unit has no running process, so nothing can reside anywhere
- ``unknown`` — the unit appears non-idle but process membership or the proc links
  could not be read; lack of visibility is never reported as clean residency

``releases`` names only the non-current releases referenced (release names are already
part of the report contract) and ``kinds`` which of ``cwd``/``exe`` carry those
references.  ``processes`` counts the unit's processes at least one of whose links
could be read — evidence of how much of the unit was visible, never a pid or a path.
The summary's ``stale_release_residents`` list is the restart-hint
counterpart of ``restart_risks``: disjoint from it, since ``restart_risk`` means
"running but disabled at boot" while a stale resident means "running now, but from a
release tree other than the installed one".  ``unverified_release_residents`` lists
units whose residency is ``unknown``.  Residency never changes the startup-intent
``classification`` or ``health`` axes; it is additive observability only.
"""

import argparse
import calendar
from datetime import datetime
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import time
from typing import NamedTuple


SCHEMA = 1
DEFAULT_HEARTBEAT = "/run/kvm/last_frame"
DEFAULT_HEARTBEAT_MAX_AGE_S = 2.5
SYSTEMCTL_TIMEOUT_S = 5

# Optional means not part of every hub installation.  An optional unit can still be a
# restart risk when it is running now but disabled at boot (notably kvm-bmc).
OPTIONAL_SERVICES = frozenset({
    "kvm-bmc.service",
    "kvm-boot-http.service",
    "kvm-fancontrol.service",      # legacy standalone unit; current fan control is in kvm-bmc
    "kvm-iscsi.service",
    "kvm-monitor.service",
    "kvm-netboot.service",
    "kvm-remote-snapshot.service",
    "kvm-thermal-camera.service",
    "kvm-uplink.service",
})
EXTRA_OPTIONAL_SERVICES = ("kvm-fancontrol.service",)

# activate_release.sh accepts a clean immediate exit from these units when their local
# configuration leaves them nothing to do.
MAY_EXIT_CLEANLY = frozenset({"kvm-hub-net.service", "kvm-hub-lan.service", "kvm-monitor.service"})

SERVICE_PROPERTIES = {
    "LoadState": "load_state",
    "UnitFileState": "unit_file_state",
    "ActiveState": "active_state",
    "SubState": "sub_state",
    "Result": "result",
    # MainPID and ControlGroup are internal plumbing for release-residency inspection:
    # they are validated here, consumed by service_residency, and stripped before the
    # record is emitted (see format_unit_record).
    "MainPID": "main_pid",
    "ControlGroup": "control_group",
}
TIMER_PROPERTIES = {
    **SERVICE_PROPERTIES,
    "NextElapseUSecRealtime": "next_elapse_usec_realtime",
    "NextElapseUSecMonotonic": "next_elapse_usec_monotonic",
    "LastTriggerUSec": "last_trigger_usec",
    "Unit": "unit",
}

LOAD_STATES = frozenset({"stub", "loaded", "not-found", "bad-setting", "error", "merged", "masked"})
UNIT_FILE_STATES = frozenset({
    "enabled", "enabled-runtime", "disabled", "static", "indirect", "generated", "transient",
    "masked", "masked-runtime", "linked", "linked-runtime", "alias", "bad",
})
ACTIVE_STATES = frozenset({
    "active", "inactive", "failed", "activating", "deactivating", "reloading", "maintenance", "refreshing",
})
SUB_STATES = frozenset({
    # Service and timer states from systemd's unit state tables.  Keeping this as a closed
    # vocabulary is deliberate: malformed or unexpected text is reported as absent rather
    # than copied into the JSON.
    "dead", "condition", "start-pre", "start", "start-post", "running", "running-revalidating",
    "exited", "refresh-extensions", "refresh-credentials", "mounting", "reload", "reload-signal",
    "reload-notify", "reload-post", "stop", "stop-watchdog",
    "stop-sigterm", "stop-sigkill", "stop-post", "final-watchdog", "final-sigterm", "final-sigkill",
    "failed", "dead-before-auto-restart", "failed-before-auto-restart", "dead-resources-pinned",
    "auto-restart", "auto-restart-queued", "cleaning", "waiting", "elapsed",
})
RESULTS = frozenset({
    "success", "resources", "protocol", "timeout", "exit-code", "signal", "core-dump", "watchdog",
    "start-limit-hit", "oom-kill", "exec-condition",
})
FAILED_RESULTS = frozenset({
    "resources", "protocol", "timeout", "exit-code", "signal", "core-dump", "watchdog",
    "start-limit-hit", "oom-kill",
})
ENABLED_STATES = frozenset({"enabled", "enabled-runtime"})
ACTIVE_OR_RELOADING_STATES = frozenset({"active", "reloading", "refreshing"})

UNIT_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.@-]{0,127}\.(?:service|timer)")
RELEASE_NAME_RE = re.compile(r"[A-Za-z0-9._-]{1,128}")
MAIN_PID_RE = re.compile(r"[0-9]{1,10}")
# systemd control-group paths are unit names under slices: no whitespace, no control
# characters, no relative components.  Anything else is dropped rather than trusted.
CONTROL_GROUP_RE = re.compile(r"/[A-Za-z0-9_/.@:+-]{0,255}")
DELETED_SUFFIX = " (deleted)"
INSTALLED_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.+Z-]{6,56}")
USEC_RE = re.compile(r"[0-9]{1,20}")
UNIX_TIMESTAMP_RE = re.compile(r"@([0-9]{1,16})(?:\.([0-9]{1,6}))?")
SYSTEMD_UTC_TIMESTAMP_RE = re.compile(
    r"[A-Z][a-z]{2} ([0-9]{4})-([0-9]{2})-([0-9]{2}) "
    r"([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.([0-9]{1,6}))? UTC"
)
TIMESPAN_PART_RE = re.compile(r"([0-9]{1,20})(?:\.([0-9]{1,6}))?(y|month|w|d|h|min|s|ms|us)")
TIMESPAN_FACTORS_USEC = {
    "y": 31_557_600_000_000,
    "month": 2_629_800_000_000,
    "w": 604_800_000_000,
    "d": 86_400_000_000,
    "h": 3_600_000_000,
    "min": 60_000_000,
    "s": 1_000_000,
    "ms": 1_000,
    "us": 1,
}


class CommandResult(NamedTuple):
    returncode: int
    stdout: str
    stderr: str = ""


def valid_unit_name(name, suffix=None):
    """Whether NAME is a conservative systemd unit filename safe to query and emit."""
    if not isinstance(name, str) or not UNIT_NAME_RE.fullmatch(name):
        return False
    return suffix is None or name.endswith(suffix)


def _enum_value(value, allowed):
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if value in allowed else None


def _usec_value(value):
    """Normalize numeric, @epoch-second, and systemctl UTC timestamp forms to microseconds."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if USEC_RE.fullmatch(value):
        return int(value)
    unix = UNIX_TIMESTAMP_RE.fullmatch(value)
    if unix:
        fraction = unix.group(2) or ""
        return int(unix.group(1)) * 1_000_000 + (int(fraction.ljust(6, "0")) if fraction else 0)
    formatted = SYSTEMD_UTC_TIMESTAMP_RE.fullmatch(value)
    if not formatted:
        return None
    year, month, day, hour, minute, second = (int(part) for part in formatted.groups()[:6])
    fraction = formatted.group(7) or ""
    microsecond = int(fraction.ljust(6, "0")) if fraction else 0
    try:
        moment = datetime(year, month, day, hour, minute, second, microsecond)
    except ValueError:
        return None
    return calendar.timegm(moment.timetuple()) * 1_000_000 + moment.microsecond


def _timespan_value(value):
    """Normalize systemctl's timespan display (or a raw usec integer) to microseconds."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or value == "infinity":
        return None
    if USEC_RE.fullmatch(value):
        return int(value)
    if len(value) > 128:
        return None

    total = 0
    previous_factor = None
    for part in value.split(" "):
        match = TIMESPAN_PART_RE.fullmatch(part)
        if not match:
            return None
        whole, fraction, unit = match.groups()
        factor = TIMESPAN_FACTORS_USEC[unit]
        # systemctl formats descending, non-repeated components.  Enforcing that shape
        # keeps ambiguous hand-written text from being treated as machine output.
        if previous_factor is not None and factor >= previous_factor:
            return None
        previous_factor = factor
        component = int(whole) * factor
        if fraction:
            component += factor * int(fraction) // (10 ** len(fraction))
        total += component
        if total >= 1 << 64:
            return None
    return total


def _unit_value(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if valid_unit_name(value, ".service") else None


def _main_pid_value(value):
    """A numeric main pid, or None when absent or malformed.  0 means no main process."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    return int(value) if MAIN_PID_RE.fullmatch(value) else None


def _control_group_value(value):
    """A systemd control-group path used only to locate cgroup.procs; never emitted."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value:
        return None
    if not CONTROL_GROUP_RE.fullmatch(value):
        return None
    parts = value.split("/")
    if ".." in parts or value == "/":
        return None
    return value


def blank_record(kind):
    """An all-unknown service or timer record with exactly the allowlisted keys."""
    keys = SERVICE_PROPERTIES.values() if kind == "service" else TIMER_PROPERTIES.values()
    return {key: None for key in keys}


def parse_systemctl_show(output, kind):
    """Parse systemctl show key=value text through the strict allowlist for KIND.

    Unrecognized properties are dropped before values are examined.  Recognized properties
    still use closed vocabularies (or integer/unit-name validation), so sentinel text in a
    spoofed property cannot flow through merely because its key is allowlisted.
    """
    if kind not in ("service", "timer"):
        raise ValueError("kind must be service or timer")
    properties = SERVICE_PROPERTIES if kind == "service" else TIMER_PROPERTIES
    record = blank_record(kind)
    for line in str(output).splitlines():
        key, separator, value = line.partition("=")
        if not separator or key not in properties:
            continue
        out_key = properties[key]
        if key in ("LoadState",):
            record[out_key] = _enum_value(value, LOAD_STATES)
        elif key in ("UnitFileState",):
            record[out_key] = _enum_value(value, UNIT_FILE_STATES)
        elif key in ("ActiveState",):
            record[out_key] = _enum_value(value, ACTIVE_STATES)
        elif key in ("SubState",):
            record[out_key] = _enum_value(value, SUB_STATES)
        elif key in ("Result",):
            record[out_key] = _enum_value(value, RESULTS)
        elif key in ("NextElapseUSecRealtime", "LastTriggerUSec"):
            record[out_key] = _usec_value(value)
        elif key == "NextElapseUSecMonotonic":
            record[out_key] = _timespan_value(value)
        elif key == "Unit":
            record[out_key] = _unit_value(value)
        elif key == "MainPID":
            record[out_key] = _main_pid_value(value)
        elif key == "ControlGroup":
            record[out_key] = _control_group_value(value)
    return record


def query_systemctl(unit, systemctl):
    """Run one systemctl show query.  stderr is deliberately never propagated."""
    # Older systemctl versions ignore --timestamp in show output.  TZ=UTC keeps even
    # that fallback in the one textual form this report accepts; no local path or zone
    # name is copied into the report either way.
    environment = dict(os.environ)
    environment["TZ"] = "UTC"
    properties = TIMER_PROPERTIES if unit.endswith(".timer") else SERVICE_PROPERTIES
    selected = [argument for key in properties for argument in ("-p", key)]
    try:
        completed = subprocess.run(
            [systemctl, "show", "--timestamp=us+utc", *selected, unit],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=SYSTEMCTL_TIMEOUT_S,
            check=False,
            env=environment,
        )
        # --timestamp exists in systemd 247 and newer.  On an older system, fall back to
        # the default format; the parser still accepts integer usec and UTC text forms.
        # stderr is used only for this local compatibility decision and is never emitted.
        if completed.returncode != 0 and "timestamp" in completed.stderr.lower():
            completed = subprocess.run(
                [systemctl, "show", *selected, unit],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=SYSTEMCTL_TIMEOUT_S,
                check=False,
                env=environment,
            )
        return CommandResult(completed.returncode, completed.stdout, "")
    except subprocess.TimeoutExpired:
        return CommandResult(124, "", "")
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return CommandResult(127, "", "")


def _coerce_result(value):
    if isinstance(value, CommandResult):
        return CommandResult(value.returncode, value.stdout, "")
    if isinstance(value, tuple) and len(value) in (2, 3):
        returncode, stdout = value[:2]
        return CommandResult(int(returncode), str(stdout), "")
    return CommandResult(127, "", "")


def _collection_error(errors, scope, error, unit=None):
    item = {"scope": scope, "error": error}
    if unit is not None and valid_unit_name(unit):
        item["unit"] = unit
    errors.append(item)


def query_unit(unit, kind, show, errors, scope):
    """Query and parse one unit, returning an unknown record on collection failure."""
    if not valid_unit_name(unit, f".{kind}"):
        _collection_error(errors, scope, "invalid_unit_name")
        return blank_record(kind)
    try:
        result = _coerce_result(show(unit))
    except Exception:
        # A report used during a broken boot must degrade to explicit unknowns rather than
        # a traceback containing local paths or caller-supplied command locations.
        _collection_error(errors, scope, "systemctl_unavailable", unit)
        return blank_record(kind)
    if result.returncode != 0:
        _collection_error(errors, scope, "systemctl_show_failed", unit)
        return blank_record(kind)
    return parse_systemctl_show(result.stdout, kind)


def unit_file_settings(path):
    settings = {}
    try:
        lines = path.read_text().splitlines()
    except (OSError, UnicodeError):
        return None
    for line in lines:
        line = line.strip()
        if not line or line.startswith(("#", ";", "[")) or "=" not in line:
            continue
        key, value = line.split("=", 1)
        settings.setdefault(key.strip(), []).append(value.strip())
    return settings


def service_expectation(settings):
    unit_type = (settings.get("Type") or ["simple"])[-1].lower()
    remain = (settings.get("RemainAfterExit") or ["no"])[-1].lower() in ("1", "yes", "true", "on")
    if unit_type == "oneshot" and remain:
        return "oneshot_remain_after_exit"
    if unit_type == "oneshot":
        return "oneshot"
    return "long_running"


def optional_timer(name):
    # Rescue import timers are installed intentionally off until a person enables them.
    return name.startswith("kvm-rescue-")


def load_inventory(system_dir):
    """Return service/timer expectations from a release's system/ directory."""
    services = {}
    timers = {}
    errors = []
    try:
        if not system_dir.is_dir():
            _collection_error(errors, "inventory", "system_dir_unreadable")
            return services, timers, errors
        service_paths = sorted(system_dir.glob("*.service"))
        timer_paths = sorted(system_dir.glob("*.timer"))
    except OSError:
        _collection_error(errors, "inventory", "system_dir_unreadable")
        return services, timers, errors

    for path in service_paths:
        name = path.name
        if not valid_unit_name(name, ".service"):
            _collection_error(errors, "inventory", "invalid_unit_filename")
            continue
        settings = unit_file_settings(path)
        if settings is None:
            _collection_error(errors, "inventory", "unit_file_unreadable", name)
            continue
        services[name] = {
            "expectation": service_expectation(settings),
            "optional": name in OPTIONAL_SERVICES,
        }
    for path in timer_paths:
        name = path.name
        if not valid_unit_name(name, ".timer"):
            _collection_error(errors, "inventory", "invalid_unit_filename")
            continue
        settings = unit_file_settings(path)
        if settings is None:
            _collection_error(errors, "inventory", "unit_file_unreadable", name)
            continue
        default_job = name[:-len(".timer")] + ".service"
        job = (settings.get("Unit") or [default_job])[-1]
        if not valid_unit_name(job, ".service"):
            _collection_error(errors, "inventory", "invalid_timer_target", name)
            job = default_job
        timers[name] = {
            "unit": job,
            "optional": optional_timer(name),
        }

    # Some operational knowledge is deliberately outside the current unit set: the old
    # standalone fan-control service is absent on current releases, and that absence must
    # be visible instead of being mistaken for a fan-control failure.
    for name in EXTRA_OPTIONAL_SERVICES:
        if valid_unit_name(name, ".service") and name not in services:
            services[name] = {"expectation": "long_running", "optional": True}
    return services, timers, errors


def valid_release_name(name):
    return (isinstance(name, str) and bool(RELEASE_NAME_RE.fullmatch(name))
            and name not in (".", ".."))


def release_basename(path_text):
    if not isinstance(path_text, str):
        return None
    first = path_text.splitlines()[0].strip() if path_text.splitlines() else ""
    if not first:
        return None
    name = Path(first).name
    return name if valid_release_name(name) else None


def read_release_metadata(pikvm_link, releases_dir):
    """Read only the approved release metadata fields; .release source is dropped."""
    metadata = {"name": None, "seq": None, "installed": None, "current": None, "previous": None}
    try:
        current_name = Path(os.path.realpath(str(pikvm_link))).name
        if valid_release_name(current_name):
            metadata["current"] = current_name
    except (OSError, ValueError):
        pass

    try:
        release_text = (pikvm_link / ".release").read_text(errors="replace")
    except (OSError, UnicodeError, ValueError):
        release_text = ""
    for line in release_text.splitlines():
        key, separator, value = line.partition("=")
        if not separator:
            continue
        value = value.strip()
        if key == "name" and valid_release_name(value):
            metadata["name"] = value
        elif key == "seq" and value.isdigit() and len(value) <= 12:
            metadata["seq"] = int(value)
        elif key == "installed" and INSTALLED_RE.fullmatch(value):
            metadata["installed"] = value
        # Deliberately ignore source= and every other key.  The checkout path can identify
        # a user or operational layout and is not part of the report contract.

    try:
        previous_text = (releases_dir / "previous").read_text(errors="replace")
    except (OSError, UnicodeError, ValueError):
        previous_text = ""
    metadata["previous"] = release_basename(previous_text)
    return metadata


def cgroup_members(group):
    """All pids in one cgroup directory tree, or None when any part is unreadable.

    Mirrors the membership half of activate_release.sh's release_references: a partial
    answer is worse than none, so any malformed line or unreadable level fails the whole
    enumeration instead of silently truncating it.
    """
    try:
        procs = (group / "cgroup.procs").read_text()
    except (OSError, ValueError):
        return None
    members = []
    for raw in procs.splitlines():
        if not raw.isdecimal() or int(raw) <= 0:
            return None
        members.append(int(raw))
    try:
        children = list(group.iterdir())
    except OSError:
        return None
    for child in children:
        try:
            if not child.is_dir():
                continue
        except OSError:
            return None
        nested = cgroup_members(child)
        if nested is None:
            return None
        members.extend(nested)
    return members


def process_link_target(proc_root, pid, kind):
    """(text, outcome) for one /proc/<pid>/<kind> symlink; outcome is ok/exited/unreadable.

    A process that exits between membership enumeration and inspection no longer holds
    anything, so its absence is a benign race rather than a visibility gap.  A link that
    is missing or unreadable under a still-present process is a gap.
    """
    link = Path(proc_root) / str(pid) / kind
    try:
        return os.readlink(link), "ok"
    except FileNotFoundError:
        try:
            if not (Path(proc_root) / str(pid)).is_dir():
                return None, "exited"
        except OSError:
            pass
        return None, "unreadable"
    except (OSError, ValueError):
        return None, "unreadable"


def reference_state(target, releases_root, current, previous):
    """(state, release_name) for one cwd/exe symlink target text.

    The comparison is lexical against the resolved releases root, the same shape the
    kernel writes into proc links.  Strict resolution is deliberately avoided: a target
    inside a deleted release is the finding this report exists for, and the kernel's own
    " (deleted)" suffix is positive evidence rather than noise.
    """
    if not isinstance(target, str) or len(target) > 1024 or not target.startswith("/"):
        return "unknown", None
    deleted = target.endswith(DELETED_SUFFIX)
    text = target[:-len(DELETED_SUFFIX)] if deleted else target
    try:
        relative = PurePosixPath(text).relative_to(PurePosixPath(releases_root))
    except ValueError:
        return "runtime", None
    if not relative.parts:
        return "runtime", None
    name = relative.parts[0]
    if not valid_release_name(name):
        return "runtime", None
    if deleted:
        return "missing_release", name
    try:
        info = os.stat(os.path.join(releases_root, name))
    except FileNotFoundError:
        return "missing_release", name
    except NotADirectoryError:
        return "missing_release", name
    except OSError:
        # Existence itself cannot be confirmed; never invent either a clean or a stale verdict.
        return "unknown", None
    if not stat.S_ISDIR(info.st_mode):
        return "missing_release", name
    if current is not None and name == current:
        return "current_release", name
    if previous is not None and name == previous:
        return "previous_release", name
    if current is None:
        # Without the installed release's name, current and old cannot be told apart.
        return "unknown", None
    return "old_release", name


# Positive findings dominate uncertainty (a known stale reference is true no matter what
# else is unreadable); uncertainty dominates the clean states (blindness is never clean).
RESIDENCY_RANK = {
    "missing_release": 5,
    "old_release": 4,
    "previous_release": 3,
    "unknown": 2,
    "current_release": 1,
    "runtime": 0,
}


def service_residency(record, proc_root, cgroup_root, releases_root, current, previous):
    """Sanitized release-tree residency for the running processes of one service.

    Returns (residency, errors): the residency dict carries only a state word, release
    names, reference kinds and a process count; errors are collection-error words for
    the report's existing error list.  Read-only throughout.
    """
    residency = {"state": "unknown", "releases": [], "kinds": [], "processes": 0}
    errors = []
    active = record.get("active_state")
    if active is None:
        # systemctl collection already failed or the record is empty; that error says why.
        return residency, errors
    idle = active in ("inactive", "failed") or (active, record.get("sub_state")) == ("active", "exited")

    pids = set()
    incomplete = False
    main_pid = record.get("main_pid")
    if isinstance(main_pid, int) and not isinstance(main_pid, bool) and main_pid > 0:
        pids.add(main_pid)
    group = record.get("control_group")
    if group:
        members = cgroup_members(Path(cgroup_root) / group.lstrip("/"))
        if members is None:
            # For an idle unit the cgroup being gone is the normal shape of "nothing
            # running"; for a non-idle one it means helpers cannot be enumerated.
            if not idle:
                incomplete = True
        else:
            # cgroup.procs is read even for an exited oneshot, as activation does: a
            # helper the main process left behind still pins whatever release it runs from.
            pids.update(members)
    elif not idle:
        # Without the control group only the main pid is visible; helpers stay invisible.
        incomplete = True
    if idle and not pids:
        residency["state"] = "not_running"
        return residency, errors
    if incomplete:
        errors.append("membership_incomplete")
    if not pids:
        # A non-idle unit with no visible process is a visibility gap, not a clean service.
        return residency, errors

    references = []
    unreadable = False
    inspected = 0
    if not Path(proc_root).is_dir():
        unreadable = True
    else:
        for pid in sorted(pids):
            seen = False
            for kind in ("cwd", "exe"):
                text, outcome = process_link_target(proc_root, pid, kind)
                if outcome == "exited":
                    continue
                if outcome == "unreadable":
                    unreadable = True
                    continue
                seen = True
                state, name = reference_state(text, releases_root, current, previous)
                references.append((kind, state, name))
            if seen:
                inspected += 1
    if unreadable:
        errors.append("reference_unreadable")
    # Unknown slots keep incomplete membership or unreadable links from certifying a
    # clean state; positive findings still outrank them in RESIDENCY_RANK.
    unknown_slots = int(unreadable) + int(incomplete)
    references.extend((None, "unknown", None) for _ in range(unknown_slots))

    if not references:
        return residency, errors
    worst = max(RESIDENCY_RANK.get(state, 2) for _kind, state, _name in references)
    by_rank = {rank: state for state, rank in RESIDENCY_RANK.items()}
    state = by_rank[worst]
    residency["state"] = "runtime_only" if state == "runtime" else state
    stale = [(kind, name) for kind, state, name in references
             if state in ("missing_release", "old_release", "previous_release") and name]
    residency["releases"] = sorted({name for _kind, name in stale})
    residency["kinds"] = sorted({kind for kind, _name in stale})
    residency["processes"] = inspected
    return residency, errors


def heartbeat_status(expected, heartbeat_path, max_age, now, errors):
    """Report heartbeat existence and mtime freshness without opening the file."""
    result = {
        "expected": bool(expected),
        "present": None,
        "fresh": None,
        "age_seconds": None,
        "max_age_seconds": max_age,
    }
    try:
        info = Path(heartbeat_path).stat()
    except FileNotFoundError:
        result["present"] = False
        result["fresh"] = False
        return result
    except (OSError, ValueError):
        _collection_error(errors, "heartbeat", "stat_failed")
        return result

    result["present"] = True
    # A directory or device still has an mtime, but only a regular file is a frame heartbeat.
    if not stat.S_ISREG(info.st_mode):
        result["fresh"] = False
        return result
    age = max(0.0, float(now) - float(info.st_mtime))
    result["age_seconds"] = round(age, 3)
    result["fresh"] = age <= max_age
    return result


def failed_record(record):
    return record.get("active_state") == "failed" or record.get("result") in FAILED_RESULTS


def classify_service(name, record, info, heartbeat):
    optional = bool(info.get("optional"))
    load_state = record.get("load_state")
    unit_file_state = record.get("unit_file_state")
    active_state = record.get("active_state")
    sub_state = record.get("sub_state")
    enabled = unit_file_state in ENABLED_STATES

    if load_state is None and not any(record.values()):
        return "state_unknown"
    if load_state == "not-found":
        return "missing_optional" if optional else "missing_required"
    if failed_record(record):
        return "failed_last_job"
    if active_state in ACTIVE_OR_RELOADING_STATES:
        if unit_file_state == "disabled":
            return "active_disabled"
        if name == "kvm-stream.service" and sub_state == "running":
            if heartbeat.get("present") is False:
                return "running_without_heartbeat"
            if heartbeat.get("present") is None:
                return "running_with_unknown_heartbeat"
            if heartbeat.get("fresh") is False:
                return "running_with_stale_heartbeat"
            if heartbeat.get("fresh") is True:
                return "running_with_fresh_heartbeat"
        if sub_state == "exited" and enabled:
            return "exited_enabled"
        if sub_state == "running" and enabled:
            return "running_enabled"
        if enabled:
            return "active_enabled"
        return "active_not_enabled"
    if active_state == "inactive":
        if optional and unit_file_state == "disabled":
            return "optional_disabled"
        if enabled and record.get("result") == "success" and name in MAY_EXIT_CLEANLY:
            return "inactive_clean_exit"
        if enabled:
            return "inactive_enabled"
        if unit_file_state == "disabled":
            return "inactive_disabled"
    return "state_unrecognized"


def classify_timer(record, optional):
    load_state = record.get("load_state")
    unit_file_state = record.get("unit_file_state")
    active_state = record.get("active_state")
    enabled = unit_file_state in ENABLED_STATES

    if load_state is None and not any(record.values()):
        return "state_unknown"
    if load_state == "not-found":
        return "missing_optional" if optional else "missing_required"
    if failed_record(record):
        return "timer_failed"
    if active_state in ACTIVE_OR_RELOADING_STATES:
        if unit_file_state == "disabled":
            return "active_disabled"
        if enabled and record.get("sub_state") == "waiting":
            return "timer_waiting"
        if enabled:
            return "timer_active"
        return "active_not_enabled"
    if active_state == "inactive":
        if optional and unit_file_state == "disabled":
            return "optional_disabled"
        if enabled:
            return "inactive_enabled"
        if unit_file_state == "disabled":
            return "inactive_disabled"
    return "state_unrecognized"


def classify_timer_job(record, optional):
    load_state = record.get("load_state")
    if load_state is None and not any(record.values()):
        return "state_unknown"
    if load_state == "not-found":
        return "missing_optional" if optional else "missing_required"
    if failed_record(record):
        return "failed_last_job"
    if record.get("active_state") == "inactive":
        # Timer jobs are oneshots: inactive between runs is the normal shape.  The timer's
        # LastTriggerUSec and the job Result carry the evidence separately.
        return "inactive_timer_job"
    if record.get("active_state") in ACTIVE_OR_RELOADING_STATES:
        return "timer_job_running"
    return "state_unrecognized"


def health_for(classification):
    if classification in ("failed_last_job", "timer_failed", "missing_required"):
        return "failed"
    if classification in ("state_unknown", "state_unrecognized", "running_with_unknown_heartbeat"):
        return "unknown"
    if classification in ("active_disabled", "inactive_enabled", "inactive_disabled", "active_not_enabled",
                          "running_without_heartbeat", "running_with_stale_heartbeat"):
        return "attention"
    if classification == "missing_optional":
        return "optional_missing"
    if classification == "optional_disabled":
        return "optional_off"
    return "ok"


def format_unit_record(record, info, classification, timer_job=False):
    formatted = dict(record)
    # Process membership plumbing feeds release-residency inspection only; pids and
    # control-group paths are not part of the sanitized output contract.
    formatted.pop("main_pid", None)
    formatted.pop("control_group", None)
    formatted.update({
        "optional": bool(info.get("optional")),
        "expectation": info.get("expectation", "timer"),
        "startup_expected": False if timer_job else record.get("unit_file_state") in ENABLED_STATES,
        "restart_risk": classification == "active_disabled",
        "health": health_for(classification),
        "classification": classification,
    })
    return formatted


def summarize(service_records, timer_records, collection_errors, timer_job_names=None):
    entries = []
    timer_job_names = timer_job_names or {}
    for name, record in service_records.items():
        entries.append((name, record))
    for name, record in timer_records.items():
        entries.append((name, record))
        job = record.get("job")
        job_name = timer_job_names.get(name) or record.get("unit")
        if isinstance(job, dict) and isinstance(job_name, str):
            entries.append((job_name, job))

    restart_risks = sorted({name for name, record in entries if record.get("restart_risk")})
    failed_units = sorted({name for name, record in entries
                           if record.get("classification") in ("failed_last_job", "timer_failed")})
    missing_optional = sorted({name for name, record in entries
                               if record.get("classification") == "missing_optional"})
    missing_required = sorted({name for name, record in entries
                               if record.get("classification") == "missing_required"})
    optional_disabled = sorted({name for name, record in entries
                                if record.get("classification") == "optional_disabled"})
    attention = sorted({name for name, record in entries
                        if record.get("health") in ("attention", "unknown")})

    def residency_state(record):
        residency = record.get("release_residency")
        return residency.get("state") if isinstance(residency, dict) else None

    stale_residents = sorted({name for name, record in entries
                              if residency_state(record) in ("previous_release", "old_release",
                                                             "missing_release")})
    unverified_residents = sorted({name for name, record in entries
                                   if residency_state(record) == "unknown"})

    rank = {"ok": 0, "optional_off": 1, "optional_missing": 1,
            "attention": 2, "unknown": 3, "failed": 4}
    worst = 0
    for _, record in entries:
        worst = max(worst, rank.get(record.get("health"), 3))
    if collection_errors:
        worst = max(worst, 3)
    status = {
        0: "ok",
        1: "ok_with_optional_gaps",
        2: "attention",
        3: "unknown",
        4: "failed",
    }[worst]
    all_service_names = set(service_records)
    all_service_names.update(name for name in timer_job_names.values() if valid_unit_name(name, ".service"))
    return {
        "status": status,
        "service_count": len(all_service_names),
        "timer_count": len(timer_records),
        "restart_risks": restart_risks,
        "failed_units": failed_units,
        "missing_optional_dependencies": missing_optional,
        "missing_required_units": missing_required,
        "disabled_optional_units": optional_disabled,
        "units_requiring_attention": attention,
        "stale_release_residents": stale_residents,
        "unverified_release_residents": unverified_residents,
        "collection_errors": collection_errors,
    }


def clean_max_age(value):
    try:
        age = float(value)
    except (TypeError, ValueError):
        return DEFAULT_HEARTBEAT_MAX_AGE_S
    return age if math.isfinite(age) and age > 0 else DEFAULT_HEARTBEAT_MAX_AGE_S


def collect(*, project_root=None, pikvm_link="/opt/pikvm", releases_dir="/opt/pikvm-releases",
            heartbeat_path=None, heartbeat_max_age=DEFAULT_HEARTBEAT_MAX_AGE_S,
            systemctl=None, show=None, now=None, proc_root=None, cgroup_root=None):
    """Collect the complete sanitized report.

    show is a test hook taking a unit name and returning CommandResult (or a tuple).  It is
    invoked once for each timer and separately for that timer's triggered service.
    proc_root and cgroup_root are test hooks for release-residency inspection; the real
    /proc and /sys/fs/cgroup are the operational defaults and nothing is ever written.
    """
    root = Path(project_root) if project_root is not None else Path(__file__).resolve().parents[1]
    link = Path(pikvm_link)
    releases = Path(releases_dir)
    heartbeat_file = Path(heartbeat_path or os.environ.get("KVM_FRAME_HEARTBEAT", DEFAULT_HEARTBEAT))
    max_age = clean_max_age(heartbeat_max_age)
    timestamp = time.time() if now is None else float(now)
    proc = Path(proc_root or os.environ.get("KVM_PROC_ROOT", "/proc"))
    cgroups = Path(cgroup_root or os.environ.get("KVM_CGROUP_ROOT", "/sys/fs/cgroup"))
    # The kernel resolves every symlink in a process's cwd, so the comparison root is the
    # resolved releases path.  The resolution is non-strict on purpose: references into a
    # deleted tree must still classify lexically, as missing rather than as absent data.
    releases_root = os.path.realpath(str(releases))
    if show is None:
        command = systemctl or os.environ.get("SYSTEMCTL", "systemctl")

        def show(unit):
            return query_systemctl(unit, command)

    collection_errors = []
    service_info, timer_info, inventory_errors = load_inventory(root / "system")
    collection_errors.extend(inventory_errors)
    heartbeat = heartbeat_status("kvm-stream.service" in service_info, heartbeat_file, max_age,
                                 timestamp, collection_errors)
    release_metadata = read_release_metadata(link, releases)

    def add_residency(name, raw, record):
        residency, residency_errors = service_residency(
            raw, proc, cgroups, releases_root,
            release_metadata.get("current"), release_metadata.get("previous"))
        for error in residency_errors:
            _collection_error(collection_errors, "residency", error, name)
        record["release_residency"] = residency

    timer_jobs = {info["unit"] for info in timer_info.values()}
    service_records = {}
    for name in sorted(name for name in service_info if name not in timer_jobs):
        info = service_info[name]
        raw = query_unit(name, "service", show, collection_errors, "service")
        classification = classify_service(name, raw, info, heartbeat)
        record = format_unit_record(raw, info, classification)
        add_residency(name, raw, record)
        service_records[name] = record

    timer_records = {}
    timer_job_names = {}
    for name in sorted(timer_info):
        info = timer_info[name]
        raw_timer = query_unit(name, "timer", show, collection_errors, "timer")
        # Prefer the timer's own validated Unit property; use the installed unit file when
        # systemd did not report one.  Either way the service is a separate systemctl query.
        job_name = raw_timer.get("unit") or info["unit"]
        timer_job_names[name] = job_name
        job_info = service_info.get(job_name, {
            "expectation": "oneshot",
            "optional": bool(info.get("optional")),
        })
        job_info = {**job_info, "optional": bool(info.get("optional"))}
        raw_job = query_unit(job_name, "service", show, collection_errors, "timer-service")
        job_classification = classify_timer_job(raw_job, job_info["optional"])
        job_record = format_unit_record(raw_job, job_info, job_classification, timer_job=True)
        # A timer's oneshot job is a service too: while it runs, its residency is evidence.
        add_residency(job_name, raw_job, job_record)

        timer_classification = classify_timer(raw_timer, bool(info.get("optional")))
        timer_shell_info = {"optional": bool(info.get("optional")), "expectation": "timer"}
        timer_record = format_unit_record(raw_timer, timer_shell_info, timer_classification)
        timer_record["triggered"] = bool(raw_timer.get("last_trigger_usec"))
        timer_record["next_elapse_pending"] = bool(raw_timer.get("next_elapse_usec_realtime")
                                                    or raw_timer.get("next_elapse_usec_monotonic"))
        timer_record["job"] = job_record
        timer_records[name] = timer_record

    stream = service_records.get("kvm-stream.service")
    if stream is not None:
        if stream.get("active_state") in ACTIVE_OR_RELOADING_STATES and stream.get("sub_state") == "running":
            heartbeat["expected"] = True
        elif stream.get("active_state") is None:
            heartbeat["expected"] = None
        else:
            heartbeat["expected"] = False

    return {
        "schema": SCHEMA,
        "generated_at_unix": int(timestamp),
        "release": release_metadata,
        "heartbeat": heartbeat,
        "services": service_records,
        "timers": timer_records,
        "summary": summarize(service_records, timer_records, collection_errors, timer_job_names),
    }


def minimal_error_report():
    return {
        "schema": SCHEMA,
        "generated_at_unix": int(time.time()),
        "release": {"name": None, "seq": None, "installed": None, "current": None, "previous": None},
        "heartbeat": {"expected": False, "present": None, "fresh": None, "age_seconds": None,
                      "max_age_seconds": DEFAULT_HEARTBEAT_MAX_AGE_S},
        "services": {},
        "timers": {},
        "summary": {
            "status": "unknown",
            "service_count": 0,
            "timer_count": 0,
            "restart_risks": [],
            "failed_units": [],
            "missing_optional_dependencies": [],
            "missing_required_units": [],
            "disabled_optional_units": [],
            "units_requiring_attention": [],
            "stale_release_residents": [],
            "unverified_release_residents": [],
            "collection_errors": [{"scope": "report", "error": "collection_failed"}],
        },
    }


def positive_float(text):
    try:
        value = float(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be a positive finite number") from exc
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError("must be a positive finite number")
    return value


def write_json(report, output):
    json.dump(report, output, indent=2, sort_keys=True, allow_nan=False)
    output.write("\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root",
                        help="release tree containing system/ (defaults to this script's parent project)")
    parser.add_argument("--pikvm-link", default="/opt/pikvm", help="installed release link used for metadata")
    parser.add_argument("--releases-dir", default="/opt/pikvm-releases", help="release metadata directory")
    parser.add_argument("--heartbeat-file", default=os.environ.get("KVM_FRAME_HEARTBEAT", DEFAULT_HEARTBEAT),
                        help="frame heartbeat path; the path itself is not reported")
    parser.add_argument("--heartbeat-max-age", type=positive_float, default=DEFAULT_HEARTBEAT_MAX_AGE_S,
                        help="freshness threshold in seconds")
    parser.add_argument("--systemctl", default=os.environ.get("SYSTEMCTL", "systemctl"),
                        help="systemctl executable used for read-only show queries")
    parser.add_argument("--proc-root", default=os.environ.get("KVM_PROC_ROOT", "/proc"),
                        help="proc root for read-only residency links; the path is not reported")
    parser.add_argument("--cgroup-root", default=os.environ.get("KVM_CGROUP_ROOT", "/sys/fs/cgroup"),
                        help="cgroup root for read-only membership; the path is not reported")
    args = parser.parse_args(argv)

    try:
        report = collect(
            project_root=args.project_root,
            pikvm_link=args.pikvm_link,
            releases_dir=args.releases_dir,
            heartbeat_path=args.heartbeat_file,
            heartbeat_max_age=args.heartbeat_max_age,
            systemctl=args.systemctl,
            proc_root=args.proc_root,
            cgroup_root=args.cgroup_root,
        )
    except Exception:
        # Operational paths and exception text can carry local sensitive detail.  The JSON
        # contract remains machine-readable even when collection itself is broken.
        report = minimal_error_report()
    write_json(report, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
