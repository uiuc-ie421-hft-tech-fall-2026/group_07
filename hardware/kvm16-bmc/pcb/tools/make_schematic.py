#!/usr/bin/env python3
"""Create the editable, self-contained KVM16 BMC KiCad 9 draft schematic.

The manifest is the electrical source of truth. This script uses only Python's
standard library, embeds every symbol, and also writes a project symbol library
so KiCad can resolve the symbols during ERC. All generated identifiers are
stable; pcb_path(ref) is shared with the board generator for schematic linking.
"""
from __future__ import annotations

import argparse
import json
import re
import uuid
from dataclasses import dataclass
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "https://github.com/IE421FA26/kvm16-bmc")
PROJECT = "kvm16-bmc"
LIBRARY = "KVM16_BMC"
GRID = 2.54


def uid(name: str) -> str:
    return str(uuid.uuid5(NAMESPACE, name))


def pcb_path(ref: str) -> str:
    return f"/{uid('sheet/root')}/{uid('symbol/' + ref)}"


def fpid(part):
    return f"{LIBRARY}:{part['footprint']}" if part.get("footprint") else ""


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
        body = [f"(symbol {q(name)}", "(pin_names (offset 1.016))",
                "(exclude_from_sim no) (in_bom yes) (on_board yes)",
                property_text("Reference", re.sub(r"\d+$", "", p["ref"]), 0, self.top + 5.08),
                property_text("Value", p["value"], 0, self.top + 2.54),
                property_text("Footprint", fpid(p), 0, 0, hide=True),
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
        p = self.part
        ref = p["ref"]
        body = [f"(symbol (lib_id {q(LIBRARY + ':' + self.name)})",
                f"(at {n(self.x)} {n(self.y)} 0) (unit 1)",
                "(exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no)",
                f"(uuid {uid('symbol/' + ref)})",
                property_text("Reference", ref, self.x, self.y - self.top - 5.08),
                property_text("Value", p["value"], self.x, self.y - self.top - 2.54),
                property_text("Footprint", fpid(p), self.x, self.y, hide=True),
                property_text("Datasheet", p.get("datasheet", ""), self.x, self.y, hide=True),
                property_text("MPN", p.get("mpn", ""), self.x, self.y, hide=True)]
        for pin in self.pins:
            body.append(f"(pin {q(pin.num)} (uuid {uid('pin/' + ref + '/' + pin.num)}))")
        body.append(f"(instances (project {q(PROJECT)} (path {q('/' + uid('sheet/root'))} "
                    f"(reference {q(ref)}) (unit 1))))")
        return "\n".join(body + [")"])

    def connections(self):
        body = []
        for pin in self.pins:
            x, y = self.x + pin.x, self.y - pin.y
            tag = f"{self.part['ref']}/{pin.num}"
            if pin.net is None:
                body.append(f"(no_connect (at {n(x)} {n(y)}) (uuid {uid('nc/' + tag)}))")
                continue
            # All generated pins are horizontal. The labels face away from the
            # symbol and their anchor is exactly on the wire's outer endpoint.
            end = x - 7.62 if pin.angle == 0 else x + 7.62
            align = "right bottom" if pin.angle == 0 else "left bottom"
            body.append(f"(wire (pts (xy {n(x)} {n(y)}) (xy {n(end)} {n(y)})) "
                        f"(stroke (width 0) (type default)) (uuid {uid('wire/' + tag)}))")
            body.append(f"(label {q(pin.net)} (at {n(end)} {n(y)} 0) "
                        f"{effects(1.27, align)} (uuid {uid('label/' + tag)}))")
        return body


def rectangle(x1, y1, x2, y2, fill="background"):
    return (f"(rectangle (start {n(x1)} {n(y1)}) (end {n(x2)} {n(y2)}) "
            f"(stroke (width 0.254) (type default)) (fill (type {fill})))")


def line(*points, width=0.254):
    coords = " ".join(f"(xy {n(x)} {n(y)})" for x, y in points)
    return (f"(polyline (pts {coords}) (stroke (width {n(width)}) "
            "(type default)) (fill (type none)))")


def make_symbol(part):
    """Use explicit pin numbers and names from the manifest, never inferred nets."""
    ref, data = part["ref"], part["pins"]
    name = re.sub(r"[^A-Za-z0-9_]", "_", ref + "_" + part["value"])
    graphics = []
    pins = []

    def pin(number, x, y, angle, length=5.08):
        info = data[str(number)]
        pins.append(Pin(str(number), info["name"], info["type"],
                        info["net"], x, y, angle, length))

    if len(data) == 2 and ref[0] in "RCDF":
        pin("1", -7.62, 0, 0, 5.08)
        pin("2", 7.62, 0, 180, 5.08)
        top = 2.54
        if ref.startswith("C"):
            graphics += [line((-1.27, -2.54), (-1.27, 2.54)), line((1.27, -2.54), (1.27, 2.54))]
        elif ref.startswith("D"):
            graphics += [line((1.27, -2.54), (1.27, 2.54)),
                         line((-1.27, -2.54), (1.27, 0), (-1.27, 2.54), (-1.27, -2.54))]
        else:
            graphics.append(rectangle(-2.54, 1.27, 2.54, -1.27, "none"))
            if ref.startswith("F"):
                graphics.append(line((-2.54, 0), (2.54, 0)))
    else:
        # ICs, modules and headers: every pin numbered and named in one box and headers have all pin names in one compact box.
        nums = sorted(data, key=int)
        count_left = (len(nums) + 1) // 2
        count_right = len(nums) - count_left
        rows = max(count_left, count_right)
        top = max(5.08, (rows - 1) * 2.54 + 3.81)
        for index, number in enumerate(nums[:count_left]):
            pin(number, -15.24, (rows - 1) * 2.54 - index * 5.08, 0)
        for index, number in enumerate(nums[count_left:]):
            pin(number, 15.24, (rows - 1) * 2.54 - index * 5.08, 180)
        graphics.append(rectangle(-10.16, top, 10.16, -top))
    assert {pin.num for pin in pins} == set(data), f"Missing pins in {ref}"
    return Symbol(part, name, pins, graphics, top)


def text(value, x, y, *, size=1.6, bold=False):
    return (f"(text {q(value)} (at {n(x)} {n(y)} 0) "
            f"{effects(size, 'left', bold=bold)} "
            f"(uuid {uid('text/' + value + '/' + n(x) + '/' + n(y))}))")


def drawing_line(x1, y1, x2, y2):
    return (f"(polyline (pts (xy {n(x1)} {n(y1)}) (xy {n(x2)} {n(y2)})) "
            f"(stroke (width 0.254) (type default)) "
            f"(uuid {uid('divider/' + '/'.join(map(n, [x1,y1,x2,y2])))}))")


ORDER = ["connector", "power", "monitor", "buffer", "fan", "passive"]


def snap(v):
    return round(v / GRID) * GRID


def extent(symbol):
    longest = max((len(p.net or "") for p in symbol.pins), default=0)
    reach = max(abs(p.x) for p in symbol.pins) + 7.62 + longest * 1.3 + 5
    return 2 * reach, 2 * symbol.top + 17.78


def layout(symbols):
    """Row-wrapped placement on A0, grouped by function, on the 2.54 mm grid."""
    symbols.sort(key=lambda s: (ORDER.index(s.part["group"]), s.part["ref"][0],
                                int("".join(c for c in s.part["ref"] if c.isdigit()) or 0)))
    x, y, row_h, group = 25.4, 45.72, 0, None
    for s in symbols:
        w, h = extent(s)
        if group is not None and (s.part["group"] != group or x + w > 1150):
            x, y, row_h = 25.4, y + row_h, 0
        group = s.part["group"]
        s.x, s.y = snap(x + w / 2), snap(y + s.top + 7.62)
        x += w
        row_h = max(row_h, h)
    assert y + row_h < 820, "schematic does not fit on A0"
    return snap(y + row_h)


FLAG_Y = 0.0


def power_flags(symbols):
    """External / passive-fed rails need power-out declarations for KiCad ERC."""
    required = {p.net for s in symbols for p in s.pins if p.kind == "power_in" and p.net}
    driven = {p.net for s in symbols for p in s.pins if p.kind == "power_out" and p.net}
    result = []
    for index, net in enumerate(sorted(required - driven)):
        ref = f"#FLG0{index + 1}"
        part = {"ref": ref, "value": "PWR_FLAG", "mpn": "", "footprint": ""}
        s = Symbol(part, f"PWR_FLAG_{index + 1}",
                   [Pin("1", "pwr", "power_out", net, -5.08, 0, 0, 5.08)],
                   [line((0, 0), (0, 2.54), (2.54, 1.27), (0, 0))], 2.54,
                   x=50.8 + index * 50.8, y=FLAG_Y)
        result.append(s)
    return result


def main():
    global FLAG_Y
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=ROOT / "design.json")
    parser.add_argument("--output", type=Path, default=ROOT / "kvm16-bmc.kicad_sch")
    args = parser.parse_args()
    design = json.loads(args.manifest.read_text(encoding="utf-8"))
    symbols = [make_symbol(p) for p in design["parts"] if p.get("group") != "mechanical"]
    FLAG_Y = layout(symbols) + 12.7
    flags = power_flags(symbols)
    all_symbols = symbols + flags
    header = ["(kicad_sch (version 20250114) (generator kvm16_bmc)",
              f"(uuid {uid('sheet/root')})", '(paper "A0")',
              f"(title_block (title {q(design['title'])}) (date \"2026-12-08\") "
              f"(rev {q(design['revision'])}) "
              '(comment 1 "Pi 4B carrier: AUX/PoE ideal-diode OR, INA219, 5 V module, LVC244 control buffers, fans") '
              '(comment 2 "DRAFT - NOT FABRICATION QUALIFIED; THT bodies top, SMD bottom, unplated holes"))',
              "(lib_symbols", *[s.definition(embedded=True) for s in all_symbols], ")"]
    annotations = [
        text("KVM16 BMC BOARD - DRAFT / NOT FABRICATION QUALIFIED", 25.4, 19.05, size=2.6, bold=True),
        text("Back-power rule: every line into the Pi is pulled to PI_3V3 (J1 pin 1/17), never to the board 3V3. "
             "Pi-driven lines enter 5 V-tolerant LVC244 inputs with 100k pull-downs.", 25.4, 27.94),
        text("LM74700 pinout (DBV): 1 VCAP, 2 GND, 3 EN, 4 CATHODE, 5 GATE, 6 ANODE - recheck against the TI datasheet "
             "before release. 2U only: F2 + J4. 1U: leave F2/J4 unfitted.", 25.4, 33.02),
    ]
    body = header + annotations
    for s in all_symbols:
        instance = s.instance()
        if s in flags:
            instance = instance.replace("(in_bom yes) (on_board yes)", "(in_bom no) (on_board no)")
        body.extend(s.connections())
        body.append(instance)
    body += ['(sheet_instances (path "/" (page "1")))', "(embedded_fonts no)", ")"]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text("\n".join(body) + "\n", encoding="utf-8")
    library = ['(kicad_symbol_lib (version 20241209) (generator kvm16_bmc)',
               *[s.definition() for s in all_symbols], ')']
    (args.output.parent / f"{LIBRARY}.kicad_sym").write_text("\n".join(library) + "\n", encoding="utf-8")
    (args.output.parent / "sym-lib-table").write_text(
        '(sym_lib_table\n  (version 7)\n'
        f'  (lib (name "{LIBRARY}") (type "KiCad") '
        f'(uri "${{KIPRJMOD}}/{LIBRARY}.kicad_sym") (options "") '
        '(descr "KVM16 BMC symbols generated from design.json"))\n)\n', encoding="utf-8")
    print(f"Wrote {args.output.name}: {len(symbols)} components, {len(flags)} power flags, "
          f"{sum(len(s.pins) for s in symbols)} electrical pins")


if __name__ == "__main__":
    main()
