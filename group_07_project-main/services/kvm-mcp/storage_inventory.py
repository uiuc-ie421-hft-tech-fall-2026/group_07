"""Read-only BMC storage/RAID inventory.

Three independent record families — controllers, volumes, drives — each
preserving firmware identity, original units and source path. A missing
controller never becomes an empty inventory: if the BMC publishes no storage
surface at all the read is unsupported. An inactive drive keeps its record
with `active: false`; it is never silently dropped and never joined to the
hub's host SMART data — this inventory is the BMC's own view only.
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


def _health(status):
    state = _text(_obj(status).get("Health"))
    return state.lower() if state else None


def _state(status):
    return _text(_obj(status).get("State"))


def normalize_controller(member, position):
    member = _obj(member)
    identifiers = _items(member.get("Identifiers"))
    durable = next((_text(entry.get("DurableName")) for entry in identifiers
                    if _text(_obj(entry).get("DurableName"))), None)
    controller_id = _text(member.get("Id")) or _text(member.get("MemberId")) or f"controller-{position}"
    name = _text(member.get("Name")) or controller_id
    speed = _number(member.get("SpeedGbps"))
    return {
        "controller_id": controller_id,
        "name": name,
        "present": True,
        "health": _health(member.get("Status")),
        "state": _state(member.get("Status")),
        "speed_gbps": speed,
        "protocol": _text(member.get("SupportedControllerProtocols") and None) or None,
        "durable_name": durable,
        "firmware_version": _text(member.get("FirmwareVersion")),
    }


def normalize_volume(member, source):
    member = _obj(member)
    volume_id = _text(member.get("Id")) or _text(member.get("MemberId"))
    capacity = _number(member.get("CapacityBytes"))
    return {
        "volume_id": volume_id,
        "name": _text(member.get("Name")) or volume_id,
        "present": True,
        # Zero bytes is a real published capacity, distinct from a missing one.
        "capacity_bytes": capacity,
        "capacity_known": capacity is not None,
        "raid_type": _text(member.get("RAIDType")),
        "state": _state(member.get("Status")),
        "health": _health(member.get("Status")),
        "source": source,
    }


def normalize_drive(member, source):
    member = _obj(member)
    drive_id = _text(member.get("Id")) or _text(member.get("MemberId"))
    state = _state(member.get("Status"))
    capacity = _number(member.get("CapacityBytes"))
    return {
        "drive_id": drive_id,
        "name": _text(member.get("Name")) or drive_id,
        "present": True,
        # An inactive drive keeps its record: absent means no record at all.
        "active": state == "Enabled" if state else None,
        "state": state,
        "health": _health(member.get("Status")),
        "capacity_bytes": capacity,
        "capacity_known": capacity is not None,
        "protocol": _text(member.get("Protocol")),
        "media_type": _text(member.get("MediaType")),
        "source": source,
    }


def normalize(storage_members):
    """Normalize a list of Redfish Storage resources into the three families."""
    controllers = []
    volumes = []
    drives = []
    for position, member in enumerate(storage_members, 1):
        member = _obj(member)
        source = _text(member.get("@odata.id")) or "Systems/Storage"
        if isinstance(member.get("StorageControllers"), list) and member["StorageControllers"]:
            for controller in member["StorageControllers"]:
                controllers.append(normalize_controller(controller, position))
        else:
            # The Storage resource itself is the controller record (simple BMCs).
            controllers.append(normalize_controller(member, position))
        for volume in _items(member.get("Volumes")):
            if isinstance(volume, dict) and set(volume) != {"@odata.id"}:
                volumes.append(normalize_volume(volume, source))
        for drive in _items(member.get("Drives")):
            if isinstance(drive, dict) and set(drive) != {"@odata.id"}:
                drives.append(normalize_drive(drive, source))
    return {
        "controller_count": len(controllers),
        "volume_count": len(volumes),
        "drive_count": len(drives),
        "inactive_drive_count": sum(1 for drive in drives if drive["active"] is False),
        # Advertised but unreadable linked resources: distinct from absent hardware.
        "unresolved_controller_count": sum(_obj(member.get("_unresolved")).get("controllers", 0)
                                           for member in storage_members),
        "unresolved_volume_count": sum(_obj(member.get("_unresolved")).get("volumes", 0)
                                       for member in storage_members),
        "unresolved_drive_count": sum(_obj(member.get("_unresolved")).get("drives", 0)
                                      for member in storage_members),
        "controllers": controllers,
        "volumes": volumes,
        "drives": drives,
    }


def _local_path(value):
    """A BMC-local resource path. Anything else (absolute URLs, userinfo tricks) is never fetched."""
    return value if isinstance(value, str) and value.startswith("/") else None


def _get_optional(client, path, max_age):
    if not _local_path(path):
        return None
    try:
        return client.get(path, max_age)
    except IpmiError as error:
        if error.kind == "unsupported":
            return None
        raise


def _linked_members(client, link, max_age, max_pages=8):
    """Fetch a collection's member resources, following pagination.

    The count is only meaningful when the collection itself was read. An advertised
    collection that 404s may have any number of members, so it makes the inventory
    unavailable rather than either empty or one fabricated unresolved member.
    """
    references = []
    page = link
    for _page in range(max_pages):
        collection = _get_optional(client, page, max_age)
        if collection is None:
            raise IpmiError(f"Redfish collection {link} is unreadable", "unavailable")
        references += [_obj(member).get("@odata.id") for member in _items(collection.get("Members"))]
        page = _obj(collection).get("Members@odata.nextLink")
        if not _local_path(page):
            break
    advertised = len(references)
    references = [reference for reference in references if _local_path(reference)]
    # Rejected (non-local) references were still advertised: count them as unreadable,
    # never as absent hardware.
    unresolved = advertised - len(references)
    items = []
    for reference in references:
        resource = _get_optional(client, reference, max_age)
        if isinstance(resource, dict):
            items.append(resource)
        else:
            unresolved += 1
    return items, advertised, unresolved


def _resolve_member(client, member, max_age):
    """Return a copy of one Storage resource with linked controllers, volumes and drives inlined.

    Redfish commonly publishes `Controllers`/`Volumes` as collection links and `Drives`
    as object references rather than inline objects; without resolution those entries
    would normalize into blank phantom records.
    """
    member = dict(member)
    unresolved = {"controllers": 0, "volumes": 0, "drives": 0}
    controllers_link = _obj(member.get("Controllers")).get("@odata.id")
    if _local_path(controllers_link):
        controllers, _advertised, unresolved["controllers"] = _linked_members(client, controllers_link, max_age)
        member["StorageControllers"] = controllers
    volumes_link = _obj(member.get("Volumes")).get("@odata.id")
    if _local_path(volumes_link):
        volumes, _advertised, unresolved["volumes"] = _linked_members(client, volumes_link, max_age)
        member["Volumes"] = volumes
    drives = []
    for drive in _items(member.get("Drives")):
        if isinstance(drive, dict) and set(drive) == {"@odata.id"}:
            resolved = _get_optional(client, drive["@odata.id"], max_age)
            if isinstance(resolved, dict):
                drives.append(resolved)
            elif _local_path(drive["@odata.id"]):
                unresolved["drives"] += 1
        else:
            drives.append(drive)
    member["Drives"] = drives
    member["_unresolved"] = unresolved
    return member


def collect_redfish(client, *, max_age=0):
    """Collect storage from Systems/<id>/Storage, following collection links.

    A missing surface is unsupported. So is a surface whose advertised member
    resources are all unreadable — `Members: []` is the only honest empty inventory.
    """
    members = []
    saw_link = False
    saw_members = False
    unreadable_only = False
    for system in client.systems(max_age):
        storage_link = _local_path(_obj(system.get("Storage")).get("@odata.id"))
        if not storage_link:
            continue
        saw_link = True
        resources, advertised, unresolved = _linked_members(client, storage_link, max_age)
        if advertised:
            saw_members = True
            if not resources:
                unreadable_only = True
        if unresolved and not resources:
            unreadable_only = True
            saw_members = True
        members += resources
    if not saw_link:
        raise IpmiError("Redfish publishes no storage surface", "unsupported")
    if saw_members and unreadable_only and not members:
        raise IpmiError("Redfish storage members are unreadable", "unavailable")
    return normalize([_resolve_member(client, member, max_age) for member in members])


STORAGE_ALLOWLIST = {
    "controller_count": True,
    "volume_count": True,
    "drive_count": True,
    "inactive_drive_count": True,
    "unresolved_controller_count": True,
    "unresolved_volume_count": True,
    "unresolved_drive_count": True,
    "controllers": [{
        "controller_id": True, "name": True, "present": True, "health": True, "state": True,
        "speed_gbps": True, "protocol": True, "durable_name": True, "firmware_version": True,
    }],
    "volumes": [{
        "volume_id": True, "name": True, "present": True, "capacity_bytes": True,
        "capacity_known": True, "raid_type": True, "state": True, "health": True, "source": True,
    }],
    "drives": [{
        "drive_id": True, "name": True, "present": True, "active": True, "state": True,
        "health": True, "capacity_bytes": True, "capacity_known": True, "protocol": True,
        "media_type": True, "source": True,
    }],
}


def read_storage_inventory(driver, *, server, driver_family, permitted=True,
                           supported=None, clock=time.time):
    """Run the storage inventory through the shared PAR02 read boundary."""
    if supported is None:
        supported = callable(getattr(driver, "storage_inventory", None))
        capabilities = getattr(driver, "capabilities", None)
        if supported and callable(capabilities):
            supported = bool(capabilities().get("storage_inventory"))
    return read_adapter.adapt_read(
        "storage_inventory",
        lambda: driver.storage_inventory(),
        server=server,
        driver=driver_family,
        source="driver.storage_inventory",
        allowlist=STORAGE_ALLOWLIST,
        required=("controller_count",),
        permitted=permitted,
        supported=supported,
        clock=clock,
    )
