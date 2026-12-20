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
    sequence = _number(entry.get("Sequence"))
    if sequence is None:
        sequence = _number(entry.get("SequenceNumber"))
    return {
        "position": position,
        "sequence": sequence,
        "code": _text(entry.get("Code")) or _text(entry.get("PostCode")),
        "code_hex": _text(entry.get("CodeHex")),
        "description": _text(entry.get("Description")) or _text(entry.get("Message")),
        "timestamp": _text(entry.get("Timestamp")) or _text(entry.get("Created")),
        "source": source,
    }


def normalize(system_resources, log_entries=()):
    """Normalize POST entries across systems, in published order per system.

    `log_entries` are (source, entries-in-published-order) pairs from POST log services.
    """
    entries = []
    boot_progress = []
    for system in system_resources:
        system = _obj(system)
        source = _text(system.get("@odata.id")) or "System"
        progress = _obj(system.get("BootProgress"))
        if progress:
            boot_progress.append({
                "last_state": _text(progress.get("LastState")),
                "last_boot_time": (_text(progress.get("LastStateTime"))
                                   or _text(system.get("BootProgressTimestamp"))
                                   or _text(progress.get("LastBootTime"))),
                "source": source,
            })
        container = _obj(system.get("PostCodes")) or _obj(_obj(system.get("Oem")).get("PostCodes"))
        raw_entries = _items(container.get("Entries")) or _items(container.get("PostCodes"))
        for position, entry in enumerate(raw_entries, start=1):
            entries.append(normalize_entry(entry, position, source))
    for source, raw_entries in log_entries:
        for position, entry in enumerate(raw_entries, start=len(entries) + 1):
            entry = _obj(entry)
            args = [_text(item) for item in _items(entry.get("MessageArgs"))]
            entries.append({
                "position": position,
                "sequence": None,
                "code": _text(entry.get("EntryCode")) or (args[0] if args and args[0] else None),
                "code_hex": None,
                "description": _text(entry.get("Message")),
                "timestamp": _text(entry.get("Created")),
                "source": source,
            })
    return {
        "entry_count": len(entries),
        "entries": entries,
        "boot_progress_count": len(boot_progress),
        "boot_progress": boot_progress,
    }


def _post_log_entries(client, system, max_age, max_entries=64):
    """Entries of any system log service whose identity says POST. BMC-local links only."""
    link = _obj(system.get("LogServices")).get("@odata.id")
    if not (isinstance(link, str) and link.startswith("/")):
        return []
    members = client.members(link, max_age)
    found = []
    for service in members:
        service = _obj(service)
        identity = " ".join(filter(None, (_text(service.get("Id")), _text(service.get("Name"))))).lower()
        if "post" not in identity:
            continue
        source = _text(service.get("@odata.id")) or "LogService"
        entries_link = _obj(service.get("Entries")).get("@odata.id")
        if not (isinstance(entries_link, str) and entries_link.startswith("/")):
            continue
        entries = []
        references = []
        page = entries_link
        for _page in range(8):
            if len(references) >= max_entries:
                break
            try:
                collection = client.get(page, max_age)
            except IpmiError as error:
                if error.kind == "unsupported":
                    break
                raise
            references += [_obj(member).get("@odata.id") for member in _items(_obj(collection).get("Members"))]
            page = _obj(collection).get("Members@odata.nextLink")
            if not (isinstance(page, str) and page.startswith("/")):
                break
        for reference in references[:max_entries]:
            if not (isinstance(reference, str) and reference.startswith("/")):
                continue
            try:
                entry = client.get(reference, max_age)
            except IpmiError:
                continue
            if isinstance(entry, dict):
                entries.append(entry)
        if entries:
            found.append((source, entries))
    return found


def collect_redfish(client, *, max_age=0):
    """Collect POST sequences. A system publishing neither entries nor boot progress is unsupported."""
    systems = [system for system in client.systems(max_age)]
    log_entries = []
    for system in systems:
        log_entries += _post_log_entries(client, system, max_age)
    result = normalize(systems, log_entries)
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
