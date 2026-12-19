#!/usr/bin/env python3
"""Offline validation for a reviewed component map before installation.

The runtime reader in src/component_map.cpp deliberately returns one generic
invalid-map response.  This validator is the pre-install check: it mirrors the
reader's bounds, adds target/model expectations and reports the exact field
that needs attention.  A pass means the file is internally safe to serve; it
never proves that the cited physical review actually happened.
"""

import argparse
import errno
import json
import math
import os
from pathlib import Path
import re
import stat
import sys

MAX_MAP_BYTES = 16384
MAX_FRUS = 128
CANVAS = 1000
SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}\Z")
PLACEHOLDER_PROVENANCE = {"", "unknown", "unreviewed", "tbd", "todo", "none", "n/a", "placeholder"}


class DuplicateKeyError(ValueError):
    def __init__(self, key):
        self.key = key
        super().__init__(f"duplicate JSON object key {key!r}")


class InvalidConstantError(ValueError):
    pass


def reject_json_constant(value):
    raise InvalidConstantError(f"non-standard JSON constant {value}")


def object_without_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise DuplicateKeyError(key)
        result[key] = value
    return result


def has_unpaired_surrogate(value):
    """Find text Python accepts but the runtime cJSON parser rejects."""
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            if any(0xD800 <= ord(char) <= 0xDFFF for char in item):
                return True
        elif isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, dict):
            pending.extend(item.keys())
            pending.extend(item.values())
    return False


def diagnostic(field, code, message):
    return {"field": field, "code": code, "message": message}


def normalized(value):
    """Conservative identifier comparison: case-fold and collapse whitespace."""
    return " ".join(value.casefold().split())


def utf8_length(value):
    try:
        return len(value.encode("utf-8"))
    except UnicodeEncodeError:
        return None


def text_value(obj, key, limit, required, path, diagnostics):
    field = f"{path}.{key}" if path else key
    if key not in obj:
        if required:
            diagnostics.append(diagnostic(field, "missing_field", f"{key} is required"))
        return None
    value = obj[key]
    if not isinstance(value, str):
        diagnostics.append(diagnostic(field, "wrong_type", f"{key} must be a string"))
        return None
    length = utf8_length(value)
    if length is None:
        diagnostics.append(diagnostic(field, "invalid_text", f"{key} is not valid Unicode text"))
        return None
    if required and length == 0:
        diagnostics.append(diagnostic(field, "empty_field", f"{key} must not be empty"))
    if length > limit:
        diagnostics.append(diagnostic(field, "text_too_long",
                                      f"{key} is {length} bytes; the limit is {limit}"))
    controls = sorted({ord(char) for char in value if ord(char) < 0x20 or ord(char) == 0x7F})
    if controls:
        diagnostics.append(diagnostic(field, "control_character",
                                      f"{key} contains control character(s): "
                                      + ", ".join(f"0x{char:02x}" for char in controls)))
    return value


def integer_number(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return int(value)
    return None


def region_diagnostics(fru, path):
    diagnostics = []
    if "region" not in fru:
        return diagnostics
    region = fru["region"]
    field = f"{path}.region"
    if not isinstance(region, dict):
        return [diagnostic(field, "wrong_type", "region must be an object")]
    values = {}
    for key in ("x", "y", "width", "height"):
        key_field = f"{field}.{key}"
        if key not in region:
            diagnostics.append(diagnostic(key_field, "missing_field", f"region.{key} is required"))
            continue
        number = integer_number(region[key])
        if number is None:
            diagnostics.append(diagnostic(key_field, "wrong_type",
                                          f"region.{key} must be an integer number"))
            continue
        if number < 0 or number > CANVAS:
            diagnostics.append(diagnostic(key_field, "coordinate_out_of_range",
                                          f"region.{key}={number} is outside 0..{CANVAS}"))
            continue
        values[key] = number
    if len(values) != 4:
        return diagnostics
    for key in ("width", "height"):
        if values[key] == 0:
            diagnostics.append(diagnostic(f"{field}.{key}", "empty_region",
                                          f"region.{key} must be greater than zero"))
    if values["width"] and values["x"] + values["width"] > CANVAS:
        diagnostics.append(diagnostic(f"{field}.width", "region_exceeds_canvas",
                                      f"right edge is {values['x'] + values['width']}, "
                                      f"outside the {CANVAS} by {CANVAS} board canvas"))
    if values["height"] and values["y"] + values["height"] > CANVAS:
        diagnostics.append(diagnostic(f"{field}.height", "region_exceeds_canvas",
                                      f"bottom edge is {values['y'] + values['height']}, "
                                      f"outside the {CANVAS} by {CANVAS} board canvas"))
    return diagnostics


def track_identifier(raw, exact, normalized_seen, grouped, entry, field, kind, diagnostics):
    """Track exact runtime uniqueness and stricter normalized offline uniqueness."""
    if raw is None or raw == "":
        return
    norm = normalized(raw)
    if not norm:
        diagnostics.append(diagnostic(field, "empty_field",
                                      f"{kind} contains only whitespace and cannot identify a FRU"))
        return
    index = entry["index"]
    if raw in exact:
        first = exact[raw]
        diagnostics.append(diagnostic(field, f"duplicate_{kind}",
                                      f"{kind} {raw!r} is already used by frus[{first}]"))
    elif norm in normalized_seen:
        first = normalized_seen[norm]
        diagnostics.append(diagnostic(field, f"duplicate_normalized_{kind}",
                                      f"{kind} {raw!r} normalizes to {norm!r}, already used by "
                                      f"frus[{first}]"))
    exact.setdefault(raw, index)
    normalized_seen.setdefault(norm, index)
    grouped.setdefault(norm, []).append(entry)


def conflict_diagnostics(grouped, group_kind, diagnostics):
    """Explain when one normalized identifier is given incompatible text."""
    for norm, entries in grouped.items():
        if len(entries) < 2:
            continue
        first = entries[0]
        for entry in entries[1:]:
            if first["slot_norm"] and entry["slot_norm"] and first["slot_norm"] != entry["slot_norm"]:
                diagnostics.append(diagnostic(
                    f"frus[{entry['index']}].slot_label", "conflicting_slot_label",
                    f"normalized {group_kind} {norm!r} is labeled {entry['slot']!r} here but "
                    f"{first['slot']!r} at frus[{first['index']}]"))
            if first["locator_norm"] and entry["locator_norm"] and first["locator_norm"] != entry["locator_norm"]:
                diagnostics.append(diagnostic(
                    f"frus[{entry['index']}].source_locator", "conflicting_source_locator",
                    f"normalized {group_kind} {norm!r} uses source locator {entry['locator']!r} here but "
                    f"{first['locator']!r} at frus[{first['index']}]"))
            if first["label_norm"] and entry["label_norm"] and first["label_norm"] != entry["label_norm"]:
                diagnostics.append(diagnostic(
                    f"frus[{entry['index']}].label", "conflicting_label",
                    f"normalized {group_kind} {norm!r} has display label {entry['label']!r} here but "
                    f"{first['label']!r} at frus[{first['index']}]"))


def validate_data(data, machine_id, model):
    diagnostics = []
    if not isinstance(data, dict):
        return [diagnostic("map", "wrong_type", "the top-level component map must be a JSON object")]

    actual_machine = text_value(data, "machine_id", 64, True, "", diagnostics)
    if actual_machine is not None:
        if not SLUG.fullmatch(actual_machine):
            diagnostics.append(diagnostic("machine_id", "invalid_machine_id",
                                          "machine_id must be a lowercase slug of 1 to 64 characters"))
        elif machine_id is not None and actual_machine != machine_id:
            diagnostics.append(diagnostic("machine_id", "machine_mismatch",
                                          f"machine_id {actual_machine!r} does not match expected "
                                          f"machine {machine_id!r}"))

    actual_model = text_value(data, "model", 128, True, "", diagnostics)
    if actual_model is not None and model is not None and actual_model != model:
        diagnostics.append(diagnostic("model", "model_mismatch",
                                      f"model {actual_model!r} does not match expected reviewed "
                                      f"model {model!r}"))

    reviewed_source = text_value(data, "reviewed_source", 512, True, "", diagnostics)
    if reviewed_source is not None and normalized(reviewed_source) in PLACEHOLDER_PROVENANCE:
        diagnostics.append(diagnostic("reviewed_source", "missing_provenance",
                                      "reviewed_source must name the review evidence; placeholder "
                                      "provenance is not enough"))

    if "frus" not in data:
        diagnostics.append(diagnostic("frus", "missing_field", "frus is required"))
        return diagnostics
    frus = data["frus"]
    if not isinstance(frus, list):
        diagnostics.append(diagnostic("frus", "wrong_type", "frus must be an array"))
        return diagnostics
    if len(frus) > MAX_FRUS:
        diagnostics.append(diagnostic("frus", "too_many_frus",
                                      f"frus has {len(frus)} entries; the limit is {MAX_FRUS}"))
        return diagnostics

    seen_ids = {}
    exact_slots = {}
    normalized_slots = {}
    exact_locators = {}
    normalized_locators = {}
    slot_entries = {}
    locator_entries = {}

    for index, fru in enumerate(frus):
        path = f"frus[{index}]"
        if not isinstance(fru, dict):
            diagnostics.append(diagnostic(path, "wrong_type", "each FRU must be an object"))
            continue

        fru_id = text_value(fru, "id", 64, True, path, diagnostics)
        if fru_id:
            if not SLUG.fullmatch(fru_id):
                diagnostics.append(diagnostic(f"{path}.id", "invalid_id",
                                              "FRU id must be a lowercase slug of 1 to 64 characters"))
            elif fru_id in seen_ids:
                diagnostics.append(diagnostic(f"{path}.id", "duplicate_id",
                                              f"FRU id {fru_id!r} is already used by "
                                              f"frus[{seen_ids[fru_id]}]"))
            else:
                seen_ids[fru_id] = index

        label = text_value(fru, "label", 128, True, path, diagnostics)
        slot = text_value(fru, "slot_label", 64, False, path, diagnostics)
        locator = text_value(fru, "source_locator", 128, False, path, diagnostics)
        diagnostics.extend(region_diagnostics(fru, path))

        entry = {
            "index": index,
            "label": label or "",
            "slot": slot or "",
            "locator": locator or "",
            "label_norm": normalized(label or ""),
            "slot_norm": normalized(slot or ""),
            "locator_norm": normalized(locator or ""),
        }
        track_identifier(slot, exact_slots, normalized_slots, slot_entries, entry,
                         f"{path}.slot_label", "slot_label", diagnostics)
        track_identifier(locator, exact_locators, normalized_locators, locator_entries, entry,
                         f"{path}.source_locator", "source_locator", diagnostics)

    conflict_diagnostics(slot_entries, "slot label", diagnostics)
    conflict_diagnostics(locator_entries, "source locator", diagnostics)
    return diagnostics


def read_candidate(path):
    """Read one bounded regular file without following a final symlink."""
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    if not nofollow:
        # Windows Python has no O_NOFOLLOW.  This is only a portability fallback;
        # the authoritative path is Linux, where the open itself is no-follow.
        try:
            mode = os.lstat(path).st_mode
        except (FileNotFoundError, NotADirectoryError):
            return None, [diagnostic("path", "missing_map",
                                     f"no candidate component map exists at {path}")], "missing"
        except OSError as exc:
            return None, [diagnostic("path", "unreadable_map",
                                     f"cannot inspect {path}: {exc.strerror or exc}")], "invalid"
        if stat.S_ISLNK(mode):
            return None, [diagnostic("path", "symlink_rejected",
                                     f"{path} is a symlink; install a regular reviewed file instead")], "invalid"
    try:
        fd = os.open(os.fspath(path), flags | nofollow)
    except (FileNotFoundError, NotADirectoryError):
        return None, [diagnostic("path", "missing_map",
                                 f"no candidate component map exists at {path}")], "missing"
    except OSError as exc:
        if exc.errno == getattr(errno, "ELOOP", -1):
            return None, [diagnostic("path", "symlink_rejected",
                                     f"{path} is a symlink; install a regular reviewed file instead")], "invalid"
        return None, [diagnostic("path", "unreadable_map",
                                 f"cannot open {path}: {exc.strerror or exc}")], "invalid"

    with os.fdopen(fd, "rb") as handle:
        try:
            info = os.fstat(handle.fileno())
        except OSError as exc:
            return None, [diagnostic("path", "unreadable_map",
                                     f"cannot stat {path}: {exc.strerror or exc}")], "invalid"
        if not stat.S_ISREG(info.st_mode):
            return None, [diagnostic("path", "not_regular_file",
                                     f"{path} is not a regular file")], "invalid"
        if info.st_size <= 0:
            return None, [diagnostic("path", "empty_map", f"{path} is empty")], "invalid"
        if info.st_size > MAX_MAP_BYTES:
            return None, [diagnostic("path", "map_too_large",
                                     f"{path} is {info.st_size} bytes; the limit is "
                                     f"{MAX_MAP_BYTES}")], "invalid"
        try:
            data = handle.read(MAX_MAP_BYTES + 1)
        except OSError as exc:
            return None, [diagnostic("path", "unreadable_map",
                                     f"cannot read {path}: {exc.strerror or exc}")], "invalid"
    if len(data) > MAX_MAP_BYTES:
        return None, [diagnostic("path", "map_too_large",
                                 f"{path} grew beyond {MAX_MAP_BYTES} bytes while reading")], "invalid"
    return data, [], "invalid"


def make_result(path, machine_id, model, diagnostics, status=None):
    status = status or ("valid" if not diagnostics else "invalid")
    return {
        "path": str(path),
        "machine_id": machine_id,
        "model": model,
        "valid": not diagnostics,
        "status": status,
        "diagnostics": diagnostics,
    }


def validate_file(path, machine_id=None, model=None):
    """Validate one candidate file and return a machine-readable result dict."""
    path = Path(path)
    data, diagnostics, io_status = read_candidate(path)
    if diagnostics:
        return make_result(path, machine_id, model, diagnostics, io_status)
    try:
        parsed = json.loads(data.decode("utf-8-sig"), object_pairs_hook=object_without_duplicates,
                            parse_constant=reject_json_constant)
    except DuplicateKeyError as exc:
        return make_result(path, machine_id, model,
                           [diagnostic("map", "duplicate_key",
                                       f"{exc}; the runtime reader and validator must not diverge")])
    except (InvalidConstantError, UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        return make_result(path, machine_id, model,
                           [diagnostic("map", "invalid_json", f"map is not valid JSON: {exc}")])
    if has_unpaired_surrogate(parsed):
        return make_result(path, machine_id, model,
                           [diagnostic("map", "invalid_unicode",
                                       "map contains an unpaired UTF-16 surrogate, which the "
                                       "runtime cJSON parser rejects")])
    return make_result(path, machine_id, model, validate_data(parsed, machine_id, model))


def format_human(result):
    if result["valid"]:
        lines = [f"VALID component map: {result['path']} for {result['machine_id']} "
                 f"({result['model']})",
                 "Offline validation only: a person must still verify the cited provenance "
                 "against the physical board."]
    elif result["status"] == "missing":
        lines = [f"MISSING component map: no candidate file at {result['path']}.",
                 "This is distinct from an invalid map: absence means nothing reviewed is available."]
    else:
        lines = [f"INVALID component map: {result['path']} is not safe to install for "
                 f"{result['machine_id']}."]
    for item in result["diagnostics"]:
        lines.append(f"- {item['field']} [{item['code']}]: {item['message']}")
    return "\n".join(lines)


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("map", help="candidate component-map JSON file")
    result.add_argument("--machine", required=True,
                        help="expected target machine_id (the installed file name without .json)")
    result.add_argument("--model", required=True,
                        help="expected exact board model/revision string from the review")
    result.add_argument("--json", action="store_true", help="print machine-readable diagnostics")
    return result


def main(argv=None):
    args = parser().parse_args(argv)
    if not SLUG.fullmatch(args.machine):
        parser().error("--machine must be a lowercase slug of 1 to 64 characters")
    result = validate_file(args.map, args.machine, args.model)
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(format_human(result))
    return 0 if result["valid"] else 1


if __name__ == "__main__":
    sys.exit(main())
