#!/usr/bin/env python3
"""Create the editable, self-contained VGA4 KiCad 9 draft schematic.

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
NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "https://github.com/IE421FA26/vga4-eshop")
PROJECT = "vga4"
LIBRARY = "VGA_Switch4"
GRID = 2.54


def uid(name: str) -> str:
    return str(uuid.uuid5(NAMESPACE, name))


def pcb_path(ref: str) -> str:
    return f"/{uid('sheet/root')}/{uid('symbol/' + ref)}"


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
        p = self.part
        ref = p["ref"]
        body = [f"(symbol (lib_id {q(LIBRARY + ':' + self.name)})",
                f"(at {n(self.x)} {n(self.y)} 0) (unit 1)",
                "(exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no)",
                f"(uuid {uid('symbol/' + ref)})",
                property_text("Reference", ref, self.x, self.y - self.top - 5.08),
                property_text("Value", p["value"], self.x, self.y - self.top - 2.54),
                property_text("Footprint", p.get("footprint", ""), self.x, self.y, hide=True),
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

    if part["group"] == "mux":
        # This is the TI TS3V340 SOIC-16 pin map, arranged by signal flow.
        inputs = [2, 3, 5, 6, 11, 10, 14, 13]
        outputs = [4, 7, 9, 12, 1, 15, 16, 8]
        for index, number in enumerate(inputs):
            pin(number, -20.32, 22.86 - index * 6.35, 0)
        for index, number in enumerate(outputs):
            pin(number, 20.32, 22.86 - index * 6.35, 180)
        top = 27.94
        graphics.append(rectangle(-15.24, top, 15.24, -26.67))
    elif ref.startswith(("R", "C", "F")) and len(data) == 2:
        pin("1", -7.62, 0, 0, 5.08)
        pin("2", 7.62, 0, 180, 5.08)
        top = 2.54
        if ref.startswith("C"):
            graphics += [line((-2.54, -2.54), (-2.54, 2.54)),
                         line((2.54, -2.54), (2.54, 2.54))]
        else:
            graphics.append(rectangle(-2.54, 1.27, 2.54, -1.27, "none"))
            if ref.startswith("F"):
                graphics.append(line((-2.54, 0), (2.54, 0)))
    elif part["group"] == "esd":
        pin("1", -7.62, 0, 0, 3.81)
        pin("2", 7.62, 0, 180, 3.81)
        top = 2.54
        # Bidirectional TVS: opposing avalanche diodes, no misleading polarity.
        graphics += [line((-3.81, 0), (-2.54, 0)),
                     line((-2.54, -2.54), (0, 0), (-2.54, 2.54), (-2.54, -2.54)),
                     line((2.54, -2.54), (0, 0), (2.54, 2.54), (2.54, -2.54)),
                     line((2.54, 0), (3.81, 0)),
                     line((-0.762, -2.54), (0, -1.778), (0, 1.778), (0.762, 2.54))]
    elif part["group"] in ("inputs", "output"):
        # Every HD15 electrical contact plus shell is visible and numbered.
        nums = sorted(data, key=int)
        top = (len(nums) - 1) * GRID + 2.54
        bottom = -(len(nums) - 1) * GRID - 2.54
        for index, number in enumerate(nums):
            pin(number, 15.24, (len(nums) - 1 - 2 * index) * GRID, 180)
        graphics.append(rectangle(-10.16, top, 10.16, bottom))
    else:
        # Small support ICs and headers have all pin names in one compact box.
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


def layout(symbols):
    by_ref = {s.part["ref"]: s for s in symbols}
    centers = [99.06, 259.08, 419.1, 579.12, 739.14]
    for index in range(5):
        by_ref[f"J{index + 1}"].x = centers[index]
        by_ref[f"J{index + 1}"].y = 96.52
    for index in range(6):
        by_ref[f"U{index + 1}"].x = 86.36 + index * 132.08
        by_ref[f"U{index + 1}"].y = 205.74
    power = ["J6", "F1", "U7", "C7", "C8", "C9", "C1", "C2", "C3", "C4", "C5", "C6"]
    control = ["J7", "R1", "R4", "R2", "R5", "R3", "R6", "R7", "Q1"]
    for index, ref in enumerate(power):
        by_ref[ref].x = 55.88 + index * 66.04
        by_ref[ref].y = 292.1
    for index, ref in enumerate(control):
        by_ref[ref].x = 55.88 + index * 88.9
        by_ref[ref].y = 350.52
    for index in range(35):
        by_ref[f"D{index + 1}"].x = centers[index // 7]
        by_ref[f"D{index + 1}"].y = 414.02 + (index % 7) * 20.32
    for symbol in symbols:
        assert symbol.x and symbol.y, f"No schematic layout for {symbol.part['ref']}"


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
                   x=584.2 + index * 60.96, y=378.46)
        result.append(s)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=ROOT / "design.json")
    parser.add_argument("--output", type=Path, default=ROOT / "vga4.kicad_sch")
    args = parser.parse_args()
    design = json.loads(args.manifest.read_text(encoding="utf-8"))
    symbols = [make_symbol(p) for p in design["parts"] if p.get("group") != "mechanical"]
    layout(symbols)
    flags = power_flags(symbols)
    all_symbols = symbols + flags
    header = ["(kicad_sch (version 20250114) (generator vga_switcher)",
              f"(uuid {uid('sheet/root')})", '(paper "A1")',
              f"(title_block (title {q(design['title'])}) (date \"2026-10-30\") "
              f"(rev {q(design['revision'])}) "
              '(comment 1 "4:1 VGA / sync / DDC switching; external 5 V; panel harnesses") '
              '(comment 2 "DRAFT - NOT FABRICATION QUALIFIED; board thickness 1.6 mm UNCONFIRMED"))',
              "(lib_symbols", *[s.definition(embedded=True) for s in all_symbols], ")"]
    annotations = [
        text("VGA 4:1 SWITCHER - RGB, sync and DDC - DRAFT / NOT FABRICATION QUALIFIED", 25.4, 19.05, size=2.6, bold=True),
        text("1. Panel HD15 sockets via shielded harnesses to top SMT wire pads; pin 16 is shell / drain", 25.4, 33.02, size=2, bold=True),
        text("Input pin 9 and reserved pins 4 / 11 are NC; output pin 9 uses fused external 5 V. Pins 5 / 6 / 7 / 8 / 10 / 16 join GND.", 25.4, 147.32),
        text("2. Balanced two-stage tree - six TS3V340D, exact SOIC-16 pins; all seven channels traverse two switches", 25.4, 160.02, size=2, bold=True),
        text("PAIR A: I1 / I2 RGB+HS", 35.56, 245.11),
        text("PAIR A: I1 / I2 VS+DDC", 167.64, 245.11),
        text("PAIR B: I3 / I4 RGB+HS", 299.72, 245.11),
        text("PAIR B: I3 / I4 VS+DDC", 431.8, 245.11),
        text("OUT: PAIR A / B RGB+HS", 563.88, 245.11),
        text("OUT: PAIR A / B VS+DDC", 695.96, 245.11),
        text("Enable=1: (SEL_B, SEL_A) = 00 -> I1, 01 -> I2, 10 -> I3, 11 -> I4. Enable=0: all paths open. Spare D channels NC.", 25.4, 254),
        text("3. External power, 3.3 V regulator and local bypass capacitors", 25.4, 269.24, size=2, bold=True),
        text("4. Raspberry Pi control - series resistors, defined defaults, NMOS enable isolation", 25.4, 325.12, size=2, bold=True),
        text("ENABLE high turns Q1 on and enables switches. GPIO low / unpowered disables all paths.", 25.4, 378.46),
        text("5. Bidirectional ESD clamps - seven per port. Harness length, soldering, DDC and video performance require physical qualification.", 25.4, 393.7, size=2, bold=True),
        text("Shop draft: two copper layers; top SMT component and harness pads; NPTH mounting holes. No mask / silk. 1.6 mm thickness UNCONFIRMED.", 25.4, 558.8),
        drawing_line(25.4, 154.94, 812.8, 154.94),
        drawing_line(25.4, 261.62, 812.8, 261.62),
        drawing_line(25.4, 317.5, 812.8, 317.5),
        drawing_line(25.4, 386.08, 812.8, 386.08),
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
    library = ['(kicad_symbol_lib (version 20241209) (generator vga_switcher)',
               *[s.definition() for s in all_symbols], ')']
    (args.output.parent / "VGA_Switch4.kicad_sym").write_text("\n".join(library) + "\n", encoding="utf-8")
    (args.output.parent / "sym-lib-table").write_text(
        '(sym_lib_table\n  (version 7)\n'
        '  (lib (name "VGA_Switch4") (type "KiCad") '
        '(uri "${KIPRJMOD}/VGA_Switch4.kicad_sym") (options "") '
        '(descr "VGA4 draft project symbols generated from design.json"))\n)\n', encoding="utf-8")
    print(f"Wrote {args.output.name}: {len(symbols)} components, {len(flags)} power flags, "
          f"{sum(len(s.pins) for s in symbols)} electrical pins")
    print(f"Schematic root UUID: {uid('sheet/root')}")


if __name__ == "__main__":
    main()
