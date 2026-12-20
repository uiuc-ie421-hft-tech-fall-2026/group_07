"""Read-only BIOS POST code sequence inventory.

A POST sequence is evidence about boot progress: the order and timing are the
information. Entries keep their firmware-published sequence position and original
timestamp verbatim — the model never reorders by sequence number, never sorts by
time and never deduplicates repeated codes: the same code at two sequence positions
is two events, and a firmware that publishes entries out of order is reported as
published, not "corrected".
"""

import time

from ipmi import IpmiError
import read_adapter


def _obj(value):
    return value if isinstance(value, dict) else {}


def _items(value):
    return value if isinstance(value, list) else []


def _text(value):
    return value if isinstance(value, str) and value.strip() else None


def _number(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    return None


def normalize_entry(entry, position, source):
    """One POST entry at its published position. `position` is the array order, never a sort key."""
    entry = _obj(entry)
    return {
        "position": position,
        "sequence": _number(entry.get("Sequence")) or _number(entry.get("SequenceNumber")),
        "code": _text(entry.get("Code")) or _text(entry.get("PostCode")),
        "code_hex": _text(entry.get("CodeHex")),
        "description": _text(entry.get("Description")) or _text(entry.get("Message")),
        "timestamp": _text(entry.get("Timestamp")) or _text(entry.get("Created")),
        "source": source,
    }


def normalize(system_resources):
    """Normalize POST entries across systems, in published order per system."""
    entries = []
    boot_progress = []
    for system in system_resources:
        system = _obj(system)
        source = _text(system.get("@odata.id")) or "System"
        progress = _obj(system.get("BootProgress"))
        if progress:
            boot_progress.append({
                "last_state": _text(progress.get("LastState")),
                "last_boot_time": _text(system.get("BootProgressTimestamp"))
                                  or _text(progress.get("LastBootTime")),
                "source": source,
            })
        container = _obj(system.get("PostCodes")) or _obj(_obj(system.get("Oem")).get("PostCodes"))
        raw_entries = _items(container.get("Entries")) or _items(container.get("PostCodes"))
        for position, entry in enumerate(raw_entries, start=1):
            entries.append(normalize_entry(entry, position, source))
    return {
        "entry_count": len(entries),
        "entries": entries,
        "boot_progress_count": len(boot_progress),
        "boot_progress": boot_progress,
    }


def collect_redfish(client, *, max_age=0):
    """Collect POST sequences. A system publishing neither entries nor boot progress is unsupported."""
    systems = [system for system in client.systems(max_age)]
    result = normalize(systems)
    if not result["entries"] and not result["boot_progress"]:
        raise IpmiError("Redfish publishes no POST code surface", "unsupported")
    return result


POST_ALLOWLIST = {
    "entry_count": True,
    "entries": [{
        "position": True, "sequence": True, "code": True, "code_hex": True,
        "description": True, "timestamp": True, "source": True,
    }],
    "boot_progress_count": True,
    "boot_progress": [{
        "last_state": True, "last_boot_time": True, "source": True,
    }],
}


def read_post_codes(driver, *, server, driver_family, permitted=True,
                    supported=None, clock=time.time):
    """Run the POST code inventory through the shared PAR02 read boundary."""
    if supported is None:
        supported = callable(getattr(driver, "post_codes", None))
        capabilities = getattr(driver, "capabilities", None)
        if supported and callable(capabilities):
            supported = bool(capabilities().get("post_codes"))
    return read_adapter.adapt_read(
        "post_codes",
        lambda: driver.post_codes(),
        server=server,
        driver=driver_family,
        source="driver.post_codes",
        allowlist=POST_ALLOWLIST,
        required=("entry_count",),
        permitted=permitted,
        supported=supported,
        clock=clock,
    )
