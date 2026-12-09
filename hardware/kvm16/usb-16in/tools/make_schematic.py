#!/usr/bin/env python3
"""Generate the editable USB16 KiCad 9 schematic and local symbol library.

All pin numbers, pin types and nets come from design.json. The six-page native
hierarchy uses global net labels; the PCB generator shares pcb_path() so every
board footprint links to the correct symbol instance, including child sheets.
Only standard-library Python is required.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import uuid
from dataclasses import dataclass
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PROJECT = "usb16"
LIBRARY = "USB_Switch16"
NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "https://github.com/IE421FA26/usb-switcher-16in")
GRID = 2.54
ROOT_SHEET = "usb-tree"
SHEET_ORDER = [ROOT_SHEET, "hosts-01-04", "hosts-05-08", "hosts-09-12",
               "hosts-13-16", "signals-and-control"]
SHEET_TITLES = {
    ROOT_SHEET: "USB 2.0 data selection - four-stage 16:1 tree",
    "hosts-01-04": "Host 01-04 harnesses and VBUS sensing",
    "hosts-05-08": "Host 05-08 harnesses and VBUS sensing",
    "hosts-09-12": "Host 09-12 harnesses and VBUS sensing",
    "hosts-13-16": "Host 13-16 harnesses and VBUS sensing",
    "signals-and-control": "VBUS selection, control logic and power",
}


def uid(name: str) -> str:
    return str(uuid.uuid5(NAMESPACE, name))


def natural(value: object):
    return tuple(int(s) if s.isdigit() else s.lower()
                 for s in re.split(r"(\d+)", str(value)))


def sheet_key(part: dict) -> str:
    """Optional manifest metadata wins over the deterministic USB16 defaults."""
    if part.get("schematic_sheet"):
        value = str(part["schematic_sheet"])
        key = re.sub(r"[^a-z0-9-]+", "-", value.lower()).strip("-")
        return "signals-and-control" if key == "sense-and-control" else key
    if part.get("group") in ("usb_mux", "mux"):
        return ROOT_SHEET
    if part.get("group") == "host_sense":
        host = part.get("host")
        if host is None:
            match = re.search(r"\d+", part["ref"])
            host = int(match.group()) % 100 if match else None
        if host is not None and 1 <= int(host) <= 16:
            first = (int(host) - 1) // 4 * 4 + 1
            return f"hosts-{first:02d}-{first + 3:02d}"
    return "signals-and-control"


def sheet_instance_path(key: str) -> str:
    base = "/" + uid("sheet/root")
    return base if key == ROOT_SHEET else base + "/" + uid("sheet/" + key)


def pcb_path(ref: str, part: dict | None = None) -> str:
    if part is None:
        data = json.loads((ROOT / "design.json").read_text(encoding="utf-8"))
        part = next(p for p in data["parts"] if p["ref"] == ref)
    return sheet_instance_path(sheet_key(part)) + "/" + uid("symbol/" + ref)


def q(value: object) -> str:
    return json.dumps(str(value), ensure_ascii=False)


def n(value: float) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".") or "0"


def effects(size=1.27, justify="", hide=False, bold=False) -> str:
    return (f"(effects (font (size {n(size)} {n(size)})"
            f"{' bold' if bold else ''})"
            f"{' (justify ' + justify + ')' if justify else ''}"
            f"{' hide' if hide else ''})")


def property_text(name, value, x, y, *, hide=False, size=1.27):
    return (f"(property {q(name)} {q(value)} (at {n(x)} {n(y)} 0) "
            f"{effects(size, hide=hide)})")


def rectangle(x1, y1, x2, y2, fill="background"):
    return (f"(rectangle (start {n(x1)} {n(y1)}) (end {n(x2)} {n(y2)}) "
            f"(stroke (width 0.254) (type default)) (fill (type {fill})))")


def line(*points, width=0.254):
    coords = " ".join(f"(xy {n(x)} {n(y)})" for x, y in points)
    return (f"(polyline (pts {coords}) (stroke (width {n(width)}) "
            "(type default)) (fill (type none)))")


@dataclass(frozen=True)
class Pin:
    num: str
    name: str
    kind: str
    net: str | None
    x: float
    y: float
    angle: int
    length: float = 5.08


@dataclass
class Symbol:
    part: dict
    name: str
    pins: list[Pin]
    graphics: list[str]
    top: float
    x: float = 0
    y: float = 0

    def definition(self, embedded=False):
        name = f"{LIBRARY}:{self.name}" if embedded else self.name
        p = self.part
        on_board = not p.get("power_flag", False)
        body = [f"(symbol {q(name)}", "(pin_names (offset 0.762))",
                f"(exclude_from_sim no) (in_bom {'yes' if on_board else 'no'}) "
                f"(on_board {'yes' if on_board else 'no'})",
                property_text("Reference", re.sub(r"\d+$", "", p["ref"]), 0, self.top + 5.08),
                property_text("Value", p["value"], 0, self.top + 2.54),
                property_text("Footprint", p.get("footprint", ""), 0, 0, hide=True),
                property_text("Datasheet", p.get("datasheet", ""), 0, 0, hide=True),
                property_text("MPN", p.get("mpn", ""), 0, 0, hide=True),
                f"(symbol {q(self.name + '_0_1')} {' '.join(self.graphics)})",
                f"(symbol {q(self.name + '_1_1')}"]
        for pin in self.pins:
            body.append(f"(pin {pin.kind} line (at {n(pin.x)} {n(pin.y)} {pin.angle}) "
                        f"(length {n(pin.length)}) "
                        f"(name {q(pin.name)} {effects(1.016)}) "
                        f"(number {q(pin.num)} {effects(1.016)}))")
        return "\n".join(body + [")", ")"])

    def instance(self):
        p, ref = self.part, self.part["ref"]
        onboard = not p.get("power_flag", False)
        body = [f"(symbol (lib_id {q(LIBRARY + ':' + self.name)})",
                f"(at {n(self.x)} {n(self.y)} 0) (unit 1)",
                f"(exclude_from_sim no) (in_bom {'yes' if onboard else 'no'}) "
                f"(on_board {'yes' if onboard else 'no'}) (dnp no)",
                f"(uuid {uid('symbol/' + ref)})",
                property_text("Reference", ref, self.x, self.y - self.top - 5.08),
                property_text("Value", p["value"], self.x, self.y - self.top - 2.54),
                property_text("Footprint", p.get("footprint", ""), self.x, self.y, hide=True),
                property_text("Datasheet", p.get("datasheet", ""), self.x, self.y, hide=True),
                property_text("MPN", p.get("mpn", ""), self.x, self.y, hide=True)]
        for pin in self.pins:
            body.append(f"(pin {q(pin.num)} (uuid {uid('pin/' + ref + '/' + pin.num)}))")
        body.append(f"(instances (project {q(PROJECT)} "
                    f"(path {q(sheet_instance_path(sheet_key(p)))} "
                    f"(reference {q(ref)}) (unit 1))))")
        return "\n".join(body + [")"])

    def connections(self):
        result = []
        for pin in self.pins:
            x, y = self.x + pin.x, self.y - pin.y
            tag = f"{self.part['ref']}/{pin.num}"
            if pin.net is None:
                result.append(f"(no_connect (at {n(x)} {n(y)}) (uuid {uid('nc/' + tag)}))")
                continue
            end = x - 7.62 if pin.angle == 0 else x + 7.62
            angle = 0 if pin.angle == 0 else 180
            # Native global labels join identical names across every page.
            result.append(f"(wire (pts (xy {n(x)} {n(y)}) (xy {n(end)} {n(y)})) "
                          f"(stroke (width 0) (type default)) (uuid {uid('wire/' + tag)}))")
            result.append(f"(global_label {q(pin.net)} (shape bidirectional) "
                          f"(at {n(end)} {n(y)} {angle}) "
                          f"{effects(1.016, 'right' if angle == 0 else 'left')} "
                          f"(uuid {uid('label/' + tag)}))")
        return result


def make_symbol(part):
    """Draw discrete symbols, explicit USB switch pins, or full numbered ICs."""
    ref, data = part["ref"], part["pins"]
    name = re.sub(r"[^A-Za-z0-9_]", "_", ref + "_" + part["value"])
    graphics, pins = [], []

    def pin(number, x, y, angle, length=5.08):
        info = data[str(number)]
        pins.append(Pin(str(number), info["name"], info["type"],
                        info["net"], x, y, angle, length))

    names = {str(v["name"]).upper(): k for k, v in data.items()}
    if ref.startswith("Q") and {"G", "S", "D"} <= set(names):
        # Enhancement NMOS, bulk internally joined to source. The three
        # manufacturer-numbered pins retain visible G, D and S labels.
        pin(names["G"], -10.16, 0, 0)
        pin(names["D"], 10.16, 5.08, 180)
        pin(names["S"], 10.16, -5.08, 180)
        graphics = [line((-5.08, 0), (-2.54, 0)),
                    line((-2.54, -3.81), (-2.54, 3.81)),
                    line((0, -3.81), (0, -1.27)),
                    line((0, -.635), (0, .635)),
                    line((0, 1.27), (0, 3.81)),
                    line((0, 2.54), (2.54, 2.54), (2.54, 5.08), (5.08, 5.08)),
                    line((0, -2.54), (2.54, -2.54), (2.54, -5.08), (5.08, -5.08)),
                    line((2.54, -2.54), (2.54, 0), (0, 0)),
                    line((1.27, .762), (0, 0), (1.27, -.762))]
        top = 7.62
    elif ref.startswith(("R", "C", "F")) and len(data) == 2:
        nums = sorted(data, key=natural)
        pin(nums[0], -7.62, 0, 0)
        pin(nums[1], 7.62, 0, 180)
        top = 2.54
        if ref.startswith("C"):
            graphics = [line((-2.54, -2.54), (-2.54, 2.54)),
                        line((2.54, -2.54), (2.54, 2.54))]
        else:
            graphics = [rectangle(-2.54, 1.27, 2.54, -1.27, "none")]
            if ref.startswith("F"):
                graphics.append(line((-2.54, 0), (2.54, 0)))
    elif "TC7USB40" in (part["value"] + part.get("mpn", "")).upper():
        # Explicit physical numbers are deliberately taken from the manifest;
        # numbers are never guessed from a package's visual pin sequence.
        if set(data) != {str(i) for i in range(1, 15)}:
            raise ValueError(f"{ref}: TC7USB40FT requires all fourteen physical pins")
        left = ["3", "11", "4", "10", "2", "12", "1"]
        right = ["5", "9", "13", "6", "7", "8", "14"]
        rows = max(len(left), len(right))
        top = (rows - 1) * 2.54 + 3.81
        for side, angle, values in [(-1, 0, left), (1, 180, right)]:
            for index, number in enumerate(values):
                pin(number, side * 20.32, (rows - 1) * 2.54 - index * 5.08, angle)
        graphics = [rectangle(-15.24, top, 15.24, -top)]
    elif ref.startswith("J"):
        nums = sorted(data, key=natural)
        top = max(5.08, (len(nums) - 1) * 2.54 + 3.81)
        for index, number in enumerate(nums):
            pin(number, 15.24, (len(nums) - 1) * 2.54 - index * 5.08, 180)
        graphics = [rectangle(-10.16, top, 10.16, -top)]
    else:
        nums = sorted(data, key=natural)
        count_left = (len(nums) + 1) // 2
        rows = count_left
        longest = max((len(v["name"]) for v in data.values()), default=1)
        half_width = max(10.16, math.ceil((longest * .7 + 3) / 2.54) * 2.54)
        top = max(5.08, (rows - 1) * 2.54 + 3.81)
        for values, side, angle in [(nums[:count_left], -1, 0), (nums[count_left:], 1, 180)]:
            for index, number in enumerate(values):
                pin(number, side * (half_width + 5.08),
                    (rows - 1) * 2.54 - index * 5.08, angle)
        graphics = [rectangle(-half_width, top, half_width, -top)]
    assert {p.num for p in pins} == set(data), f"Missing symbol pins: {ref}"
    return Symbol(part, name, pins, graphics, top)


def text(value, x, y, *, size=1.6, bold=False):
    return (f"(text {q(value)} (at {n(x)} {n(y)} 0) "
            f"{effects(size, 'left', bold=bold)} "
            f"(uuid {uid('text/' + value + '/' + n(x) + '/' + n(y))}))")


def power_flags(design, symbols):
    """Declare only rails explicitly supplied through an external connector.

    An explicit power_flag_nets manifest list overrides automatic external-rail
    detection. Internal unpowered rails remain visible to native ERC.
    """
    required = {p.net for s in symbols for p in s.pins if p.kind == "power_in" and p.net}
    driven = {p.net for s in symbols for p in s.pins if p.kind == "power_out" and p.net}
    external = {p.net for s in symbols if s.part["ref"].startswith("J")
                for p in s.pins if p.net}
    declared = set(design.get("power_flag_nets", required & external)) - driven
    result = []
    for index, net in enumerate(sorted(declared)):
        part = {"ref": f"#FLG{index + 1:03d}", "value": "PWR_FLAG", "mpn": "",
                "footprint": "", "power_flag": True,
                "schematic_sheet": "signals-and-control"}
        result.append(Symbol(part, f"PWR_FLAG_{index + 1}",
                             [Pin("1", "pwr", "power_out", net, -5.08, 0, 0)],
                             [line((0, 0), (0, 2.54), (2.54, 1.27), (0, 0))], 2.54))
    return result


def layout(symbols, key):
    """Use circuit-oriented pages, then wide shelves for miscellaneous support."""
    by_ref = {s.part["ref"]: s for s in symbols}
    if key.startswith("hosts-"):
        hosts = sorted(int(s.part["ref"][1:]) for s in symbols
                       if re.fullmatch(r"J\d+", s.part["ref"]))
        expected = {f"{prefix}{index + offset}" for index in hosts
                    for prefix, offset in [("J", 0), ("Q", 0), ("R", 100), ("R", 200), ("R", 300)]}
        if expected == set(by_ref):
            annotations = []
            columns = [("Harness / physical USB lead", "J", 0, 83.82),
                       ("VBUS input resistance", "R", 100, 241.3),
                       ("NMOS presence detector", "Q", 0, 398.78),
                       ("Gate default to ground", "R", 200, 556.26),
                       ("Absence pullup to local 3.3 V", "R", 300, 713.74)]
            for caption, _, _, x in columns:
                annotations.append(text(caption, x - 43.18, 55.88, size=1.27, bold=True))
            for row, host in enumerate(hosts):
                y = 101.6 + row * 101.6
                annotations.append(text(f"HOST {host:02d}", 25.4, y - 27.94, bold=True))
                for _, prefix, offset, x in columns:
                    symbol = by_ref[f"{prefix}{host + offset}"]
                    symbol.x, symbol.y = x, y
            return 841.0, 594.0, 508.0, annotations
    if key == ROOT_SHEET:
        muxes = [s for s in symbols if s.part.get("group") == "usb_mux"]
        if muxes and all("select_bit" in s.part for s in muxes):
            width, annotations, placed = 1092.2, [], set()
            for stage, bit in enumerate(sorted({s.part["select_bit"] for s in muxes})):
                stage_symbols = sorted((s for s in muxes if s.part["select_bit"] == bit),
                                       key=lambda s: natural(s.part["ref"]))
                y = 101.6 + stage * 119.38
                annotations.append(text(f"STAGE {stage + 1} - SELECT S{bit}", 25.4, y - 33.02,
                                        size=1.6, bold=True))
                pitch = (width - 76.2) / len(stage_symbols)
                for column, symbol in enumerate(stage_symbols):
                    x = round((38.1 + (column + .5) * pitch) / GRID) * GRID
                    symbol.x, symbol.y = x, y
                    placed.add(symbol.part["ref"])
                    index = int(re.search(r"\d+", symbol.part["ref"]).group())
                    for ref, dy in [(f"C{index}", 38.1), (f"R{400 + index}", 55.88)]:
                        if ref in by_ref:
                            by_ref[ref].x, by_ref[ref].y = x, y + dy
                            placed.add(ref)
            remaining = [s for s in symbols if s.part["ref"] not in placed]
            base_y = 101.6 + (len({s.part["select_bit"] for s in muxes}) - 1) * 119.38
            for index, symbol in enumerate(remaining):
                symbol.x, symbol.y = width - 160.02 + (index % 2) * 91.44, base_y + (index // 2) * 60.96
            end_y = base_y + 83.82 + max(0, (len(remaining) - 2) // 2) * 60.96
            return width, math.ceil((end_y + 120) / 25.4) * 25.4, end_y, annotations
    width, y = 841.0, 63.5
    annotations = []
    ordered = sorted(symbols, key=lambda s: (s.part.get("schematic_order", 0),
                     natural(s.part.get("group", "power_flags")),
                     natural(s.part["ref"])))
    for offset in range(0, len(ordered), 5):
        row = ordered[offset:offset + 5]
        top = max(s.top for s in row)
        for col, symbol in enumerate(row):
            symbol.x = 83.82 + col * 157.48
            symbol.y = round((y + top + 10.16) / GRID) * GRID
            note = symbol.part.get("schematic_label") or symbol.part.get("description")
            if note:
                # Short optional captions only; lengthy assembly notes stay in
                # the manifest and BOM rather than crossing adjacent symbols.
                annotations.append(text(str(note)[:65], symbol.x - 48.26,
                                        symbol.y + top + 8.89, size=1.016))
        y += 2 * top + 33.02
    height = max(594.0, math.ceil((y + 80) / 25.4) * 25.4)
    return width, height, y, annotations


def child_sheet(key, index, x, y):
    return "\n".join([
        f"(sheet (at {n(x)} {n(y)}) (size 149.86 15.24)",
        "(stroke (width 0.254) (type default)) (fill (color 0 0 0 0.0000))",
        f"(uuid {uid('sheet/' + key)})",
        f"(property \"Sheetname\" {q(SHEET_TITLES.get(key, key))} "
        f"(at {n(x)} {n(y - 1.27)} 0) {effects(1.27, 'left bottom')})",
        f"(property \"Sheetfile\" {q(PROJECT + '-' + key + '.kicad_sch')} "
        f"(at {n(x)} {n(y + 16.51)} 0) {effects(1.016, 'left top')})",
        f"(instances (project {q(PROJECT)} (path {q('/' + uid('sheet/root'))} "
        f"(page {q(index)}))))", ")"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=ROOT / "design.json")
    parser.add_argument("--output", type=Path, default=ROOT / f"{PROJECT}.kicad_sch")
    args = parser.parse_args()
    design = json.loads(args.manifest.read_text(encoding="utf-8"))
    symbols = [make_symbol(p) for p in design["parts"]
               if p.get("group") != "mechanical"]
    flags = power_flags(design, symbols)
    all_symbols = symbols + flags
    keys = set(sheet_key(s.part) for s in all_symbols) | {ROOT_SHEET}
    order = [s for s in SHEET_ORDER if s in keys] + sorted(keys - set(SHEET_ORDER))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    for page, key in enumerate(order, 1):
        local = [s for s in all_symbols if sheet_key(s.part) == key]
        width, height, end_y, annotations = layout(local, key)
        children = [s for s in order if s != ROOT_SHEET] if key == ROOT_SHEET else []
        if children:
            height = max(height, math.ceil((end_y + 120) / 25.4) * 25.4)
        file_uuid = uid("sheet/root") if key == ROOT_SHEET else uid("sheet-file/" + key)
        body = ["(kicad_sch (version 20250114) (generator usb16_generator)",
                f"(uuid {file_uuid})", f'(paper "User" {n(width)} {n(height)})',
                f"(title_block (title {q(design['title'])}) "
                f"(date {q(design.get('date', '2026-11-05'))}) "
                f"(rev {q(design.get('revision', 'DRAFT'))}) "
                '(comment 1 "DRAFT - NOT FABRICATION QUALIFIED") '
                '(comment 2 "Preliminary placement; native global labels connect pages"))',
                "(lib_symbols", *[s.definition(embedded=True) for s in local], ")",
                text("USB16 - " + SHEET_TITLES.get(key, key), 25.4, 20.32, size=2.54, bold=True),
                text("DRAFT - pin numbers are physical package / harness identities; global labels join identical nets on every page.",
                     25.4, 33.02),
                *annotations]
        if key == ROOT_SHEET:
            body.append(text("D+ and D- traverse four TC7USB40FT stages. VBUS sensing / output gating is shown on the control sheet.",
                             25.4, 43.18))
        for symbol in local:
            body.extend(symbol.connections())
            body.append(symbol.instance())
        for index, child in enumerate(children):
            body.append(child_sheet(child, order.index(child) + 1,
                                    25.4 + (index % 3) * 259.08,
                                    end_y + 17.78 + (index // 3) * 30.48))
        body.append(text("Two copper layers; top-side SMD / wire lands; no plated component holes. Board dimensions and thickness are provisional.",
                         25.4, height - 35.56, size=1.27))
        if key == ROOT_SHEET:
            body.append('(sheet_instances (path "/" (page "1")))')
        body.extend(["(embedded_fonts no)", ")"])
        target = args.output if key == ROOT_SHEET else args.output.with_name(f"{PROJECT}-{key}.kicad_sch")
        target.write_text("\n".join(body) + "\n", encoding="utf-8")
    library = ['(kicad_symbol_lib (version 20241209) (generator usb16_generator)',
               *[s.definition() for s in all_symbols], ')']
    (args.output.parent / f"{LIBRARY}.kicad_sym").write_text("\n".join(library) + "\n", encoding="utf-8")
    (args.output.parent / "sym-lib-table").write_text(
        f'(sym_lib_table\n  (version 7)\n  (lib (name "{LIBRARY}") (type "KiCad") '
        f'(uri "${{KIPRJMOD}}/{LIBRARY}.kicad_sym") (options "") '
        '(descr "USB16 manifest-derived symbols; explicit manufacturer pin numbers"))\n)\n', encoding="utf-8")
    print(f"Wrote {len(order)} native sheets: {len(symbols)} components, {len(flags)} external-power flags, "
          f"{sum(len(s.pins) for s in symbols)} electrical pins")
    print(f"Schematic root UUID: {uid('sheet/root')}")


if __name__ == "__main__":
    main()
