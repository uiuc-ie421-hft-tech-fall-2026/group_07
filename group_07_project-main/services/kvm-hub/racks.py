"""The rack layout: where each server physically sits (docs/RACK.md).

A site has up to MAX_RACKS racks, each with a name and a height in U. Each rack holds
items, every one a U range (its bottom U and its height in U):

    server items   {"server": "x9-lab", "bottom": 10, "height": 2}
                   the server is a bmc-targets.ini section name, or "@console" for the
                   local IP-KVM console's machine; "console": true marks the BMC target
                   whose screen the IP-KVM console shows (at most one item has it).
    other items    {"kind": "switch", "label": "Core switch", "bottom": 42, "height": 1}
                   kind is one of DEVICE_KINDS; the label is free text.

The layout is kept in <state dir>/racks.json, written atomically. Every save carries the
version it was edited from; a save from an older version is refused (409), so two admins
editing at once do not overwrite each other. A server named in the layout that is no
longer in bmc-targets.ini stays in place and is reported as missing, so a renamed target
can be put back by hand rather than silently lost.
"""

import json
import os
from pathlib import Path
import re
import threading
import time

MAX_RACKS = 16
MAX_ITEMS = 240
MIN_HEIGHT_U = 1
MAX_HEIGHT_U = 60
MIN_GRID = 1
MAX_GRID = 8
MAX_NAME = 48
DEVICE_KINDS = ("switch", "pdu", "patch-panel", "blank", "other")
CONSOLE_ID = "@console"
SERVER_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")  # targets.NAME_RE
RACK_ID_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
FILE_NAME = "racks.json"


class RackError(ValueError):
    """A layout that cannot be saved; `problems` lists every reason, for the editor."""

    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__(self.problems[0] if self.problems else "invalid rack layout")


class RackConflict(Exception):
    """The layout changed since the editor loaded it."""


def limits():
    return {"racks": MAX_RACKS, "items": MAX_ITEMS, "min_height": MIN_HEIGHT_U, "max_height": MAX_HEIGHT_U,
            "min_grid": MIN_GRID, "max_grid": MAX_GRID,
            "kinds": list(DEVICE_KINDS), "console_id": CONSOLE_ID, "name_length": MAX_NAME}


def _int(value):
    """A whole number, from JSON (no booleans, no fractions); None otherwise."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _text(value):
    return " ".join(value.split()) if isinstance(value, str) else None


def describe_item(item):
    return item["server"] if "server" in item else (item.get("label") or item["kind"])


def _validate_grid(raw, problems):
    """Validate optional floor grid {depth, width}; returns clean dict or None."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        problems.append("grid must be an object with depth and width")
        return None
    depth = _int(raw.get("depth"))
    width = _int(raw.get("width"))
    ok = True
    if depth is None or not MIN_GRID <= depth <= MAX_GRID:
        problems.append(f"grid depth must be {MIN_GRID} to {MAX_GRID}")
        ok = False
    if width is None or not MIN_GRID <= width <= MAX_GRID:
        problems.append(f"grid width must be {MIN_GRID} to {MAX_GRID}")
        ok = False
    return {"depth": depth, "width": width} if ok else None


def validate(data, known=()):
    """A layout from the editor -> (clean layout, notes). Raises RackError with every problem.

    `known` is the set of server ids that exist now; a server outside it is kept and noted,
    not refused, so a target that was renamed in bmc-targets.ini is not lost. CONSOLE_ID is
    a connection, not a target, and is never noted."""
    problems, notes = [], []
    if not isinstance(data, dict) or not isinstance(data.get("racks"), list):
        raise RackError(["the layout must be an object with a racks list"])
    racks_in = data["racks"]
    if len(racks_in) > MAX_RACKS:
        raise RackError([f"at most {MAX_RACKS} racks"])
    if sum(len(r.get("items") or []) if isinstance(r, dict) and isinstance(r.get("items") or [], list) else 0
           for r in racks_in) > MAX_ITEMS:
        raise RackError([f"at most {MAX_ITEMS} items across all racks"])
    grid = _validate_grid(data.get("grid"), problems)
    if grid and len(racks_in) > grid["depth"] * grid["width"]:
        problems.append(f"grid {grid['depth']}x{grid['width']} cannot hold {len(racks_in)} racks")
    known = set(known)
    racks, ids, placed, console_items, cells = [], set(), {}, [], {}
    for index, raw in enumerate(racks_in):
        where = f"rack {index + 1}"
        if not isinstance(raw, dict):
            problems.append(f"{where}: must be an object")
            continue
        name = _text(raw.get("name"))
        if not name:
            problems.append(f"{where}: needs a name")
            name = ""
        elif len(name) > MAX_NAME:
            problems.append(f"{where}: name is longer than {MAX_NAME} characters")
        else:
            where = f"rack {name!r}"
        rack_id = raw.get("id")
        if rack_id in (None, ""):
            rack_id = None
        elif not isinstance(rack_id, str) or not RACK_ID_RE.fullmatch(rack_id):
            problems.append(f"{where}: id must be lower-case letters, digits and dashes")
            rack_id = None
        elif rack_id in ids:
            problems.append(f"{where}: id {rack_id!r} is used twice")
        height = _int(raw.get("height"))
        if height is None or not MIN_HEIGHT_U <= height <= MAX_HEIGHT_U:
            problems.append(f"{where}: height must be {MIN_HEIGHT_U} to {MAX_HEIGHT_U} U")
            height = None
        items_in = raw.get("items") if raw.get("items") is not None else []
        if not isinstance(items_in, list):
            problems.append(f"{where}: items must be a list")
            items_in = []
        items, used = [], {}
        for number, item in enumerate(items_in):
            clean = _item(item, f"{where}, item {number + 1}", height, problems)
            if clean is None:
                continue
            label = describe_item(clean)
            if "server" in clean:
                server = clean["server"]
                if server in placed:
                    problems.append(f"{where}: {server} is already placed in {placed[server]}")
                placed[server] = where
                if known and server not in known and server != CONSOLE_ID:
                    notes.append(f"{server} is not in bmc-targets.ini (renamed or removed?)")
                if clean.get("console"):
                    console_items.append(server)
            for u in range(clean["bottom"], clean["bottom"] + clean["height"]):
                if u in used:
                    problems.append(f"{where}: {label} overlaps {used[u]} at U{u}")
                    break
            for u in range(clean["bottom"], clean["bottom"] + clean["height"]):
                used.setdefault(u, label)
            items.append(clean)
        if rack_id:
            ids.add(rack_id)
        items.sort(key=lambda entry: entry["bottom"])
        entry = {"id": rack_id, "name": name, "height": height, "items": items}
        raw_row = raw.get("row")
        raw_col = raw.get("col")
        if raw_row is not None or raw_col is not None:
            row = _int(raw_row)
            col = _int(raw_col)
            if grid is None:
                problems.append(f"{where}: row and col require a grid")
            elif row is None or col is None:
                problems.append(f"{where}: specify both row and col as whole numbers")
            elif not (1 <= row <= grid["depth"] and 1 <= col <= grid["width"]):
                problems.append(f"{where}: cell ({row}, {col}) is outside grid {grid['depth']}x{grid['width']}")
            elif (row, col) in cells:
                problems.append(f"{where}: cell ({row}, {col}) is already used by {cells[(row, col)]}")
            else:
                cells[(row, col)] = where
                entry["row"] = row
                entry["col"] = col
        racks.append(entry)
    if len(console_items) + (CONSOLE_ID in placed) > 1:
        problems.append("only one server can be the IP-KVM console's machine")
    if problems:
        raise RackError(problems)
    number = 1
    for rack in racks:  # new racks get the next free rack-N id
        if rack["id"] is None:
            while f"rack-{number}" in ids:
                number += 1
            rack["id"] = f"rack-{number}"
            ids.add(rack["id"])
    result = {"racks": racks}
    if grid is not None:
        result["grid"] = grid
    return result, notes


def _item(item, where, rack_height, problems):
    if not isinstance(item, dict):
        problems.append(f"{where}: must be an object")
        return None
    bottom, height = _int(item.get("bottom")), _int(item.get("height"))
    clean = {}
    if "server" in item:
        server = item["server"]
        if not isinstance(server, str) or not (server == CONSOLE_ID or SERVER_RE.fullmatch(server)):
            problems.append(f"{where}: server must be a bmc-targets.ini name or {CONSOLE_ID}")
            return None
        where = f"{where} ({server})"
        clean["server"] = server
        if item.get("console") is True and server != CONSOLE_ID:
            clean["console"] = True
    else:
        kind = item.get("kind")
        if kind not in DEVICE_KINDS:
            problems.append(f"{where}: kind must be one of {', '.join(DEVICE_KINDS)}")
            return None
        label = _text(item.get("label")) or ""
        if len(label) > MAX_NAME:
            problems.append(f"{where}: label is longer than {MAX_NAME} characters")
            return None
        clean.update(kind=kind, label=label)
        if label:
            where = f"{where} ({label})"
    if height is None or not MIN_HEIGHT_U <= height <= MAX_HEIGHT_U:
        problems.append(f"{where}: height must be {MIN_HEIGHT_U} to {MAX_HEIGHT_U} U")
        return None
    if bottom is None or bottom < 1:
        problems.append(f"{where}: bottom U must be 1 or more")
        return None
    if rack_height is not None and bottom + height - 1 > rack_height:
        problems.append(f"{where}: U{bottom}-U{bottom + height - 1} does not fit a {rack_height}U rack")
        return None
    clean.update(bottom=bottom, height=height)
    return clean


def etag(version):
    return f'"racks-{int(version)}"'


def parse_version(value):
    """An If-Match header ("racks-3", W/"racks-3", 3) or a JSON version -> int, or None."""
    if value is None:
        return None
    number = _int(value)
    if number is not None:
        return number if number >= 0 else None
    match = re.fullmatch(r'\s*(?:W/)?"?(?:racks-)?(\d{1,12})"?\s*', str(value))
    return int(match.group(1)) if match else None


class RackStore:
    def __init__(self, state_dir, clock=time.time):
        self.path = Path(state_dir) / FILE_NAME
        self.lock = threading.Lock()
        self.clock = clock

    def load(self):
        try:
            record = json.loads(self.path.read_text())
        except FileNotFoundError:
            return {"version": 0, "racks": [], "updated": None, "updated_by": None}
        except (OSError, ValueError) as error:
            # Keep the file for a person to look at; the next save from version 0 replaces it.
            return {"version": 0, "racks": [], "updated": None, "updated_by": None,
                    "load_error": f"{FILE_NAME} is unreadable ({type(error).__name__}); saving replaces it"}
        if not isinstance(record, dict) or not isinstance(record.get("racks"), list):
            return {"version": 0, "racks": [], "updated": None, "updated_by": None,
                    "load_error": f"{FILE_NAME} has no racks list; saving replaces it"}
        version = _int(record.get("version", 0))
        valid = (version is not None and version >= 0
                 and all(isinstance(rack, dict) and
                         ("items" not in rack or isinstance(rack["items"], list))
                         for rack in record["racks"]))
        if not valid:
            # view() and save() rely on these container types and on a monotonic integer
            # version; serving a partial record can crash them or let corruption choose
            # the next version. The file stays in place until the next save replaces it.
            return {"version": 0, "racks": [], "updated": None, "updated_by": None,
                    "load_error": f"{FILE_NAME} is corrupt; saving replaces it"}
        record["version"] = version
        return record

    def view(self, known, can_edit):
        """What GET /hub/api/racks returns: the layout plus who is placed, unplaced or missing.

        `known` are the bmc-targets.ini names. servers, unplaced and missing list machines only:
        CONSOLE_ID is a way to reach the console, not a machine, so it is never counted. console
        names the IP-KVM console's machine: the server marked "console", else CONSOLE_ID when
        that entry is placed, else None."""
        record = self.load()
        known = [server for server in known if server != CONSOLE_ID]
        items = [item for rack in record["racks"] for item in rack.get("items") or []
                 if isinstance(item, dict) and "server" in item]
        placed = [item["server"] for item in items]
        machine = next((item["server"] for item in items
                        if item.get("console") is True and item["server"] != CONSOLE_ID), None)
        if machine is None and CONSOLE_ID in placed:
            machine = CONSOLE_ID
        payload = {key: record.get(key) for key in ("version", "grid", "racks", "updated", "updated_by")}
        payload.update(servers=known, unplaced=[server for server in known if server not in placed],
                       missing=[server for server in placed if server not in known and server != CONSOLE_ID],
                       console={"id": CONSOLE_ID, "machine": machine},
                       can_edit=bool(can_edit), limits=limits())
        if record.get("load_error"):
            payload["load_error"] = record["load_error"]
        return payload

    def save(self, data, expected_version, known, actor):
        """Validate and store. Returns (record, notes). Raises RackError or RackConflict."""
        layout, notes = validate(data, known)
        with self.lock:
            current = self.load()
            if expected_version != current["version"]:
                raise RackConflict(f"the rack layout was changed (version {current['version']}, "
                                   f"by {current.get('updated_by') or 'someone'}) since this edit began")
            record = {"version": current["version"] + 1, "racks": layout["racks"],
                      "updated": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(self.clock())),
                      "updated_by": actor}
            if "grid" in layout:
                record["grid"] = layout["grid"]
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_name(f"{FILE_NAME}.{threading.get_ident()}.tmp")
            try:
                with open(temp, "w", encoding="utf-8") as handle:
                    handle.write(json.dumps(record, indent=1) + "\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp, self.path)
            finally:
                try:
                    temp.unlink()
                except OSError:
                    pass
        return record, notes
