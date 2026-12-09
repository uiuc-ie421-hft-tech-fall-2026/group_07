#!/usr/bin/env python3
"""Generate the USB16 placement board, project, local footprints and CSVs.

No routing is synthesized: absent routing.json, the output is explicitly an
unrouted placement draft. An optional routing.json may supply tracks and rivets;
its coordinates, net names and shop limits are validated before use. No DRC
errors are suppressed and no manufacturing exports are produced by this tool.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path

from make_schematic import LIBRARY, PROJECT, ROOT, natural, pcb_path, q, uid


def n(value):
    return f"{float(value):.6f}".rstrip("0").rstrip(".") or "0"


def pin_net(part, number):
    pin = part["pins"].get(str(number))
    if pin is None:
        return None
    return pin["net"] or f'unconnected-({part["ref"]}-{pin["name"]}-Pad{number})'


def xy(part, dx, dy):
    angle = math.radians(part.get("rotation", 0))
    cosine, sine = math.cos(angle), math.sin(angle)
    return (round(part["x"] + cosine * dx + sine * dy, 6),
            round(part["y"] - sine * dx + cosine * dy, 6))


def text(value, x, y, layer="F.Fab", size=1):
    return (f'(gr_text {q(value)} (at {n(x)} {n(y)}) (layer "{layer}") '
            f'(effects (font (size {n(size)} {n(size)}) (thickness 0.15))))')


def footprint(part, nets, standalone=False):
    ref = part["ref"]
    name = part["footprint"].split(":", 1)[1]
    angle = 0 if standalone else part.get("rotation", 0)
    result = [f'(footprint {q(name if standalone else part["footprint"])} (layer "F.Cu")']
    if standalone:
        result.append('(version 20240108) (generator usb16_generator)')
    else:
        result.extend([f'(at {n(part["x"])} {n(part["y"])} {n(angle)})',
                       f'(uuid {uid("footprint/" + ref)})'])
        if part["group"] != "mechanical":
            result.append(f'(path {q(pcb_path(ref, part))})')
    minx, miny, maxx, maxy = part["body"]
    mechanical = part["group"] == "mechanical"
    attr = "board_only exclude_from_pos_files exclude_from_bom" if mechanical else "smd"
    result.append(f'(attr {attr})')
    result.extend([
        f'(property "Reference" {q("REF**" if standalone else ref)} '
        f'(at 0 {n(miny - 1.3)} {n(angle)}) (layer "F.Fab") '
        '(effects (font (size 0.8 0.8) (thickness 0.12))))',
        f'(property "Value" {q(name if standalone else part["value"])} '
        f'(at 0 {n(maxy + 1.3)} {n(angle)}) (layer "F.Fab") '
        '(effects (font (size 0.8 0.8) (thickness 0.12))))'])
    if not standalone:
        result.append(f'(property "MPN" {q(part.get("mpn", ""))} '
                      '(at 0 0 0) (layer "F.Fab") hide '
                      '(effects (font (size 1 1) (thickness 0.15))))')
    pads = part["pads"]
    for layer, margin, width in [("F.Fab", 0, .1), ("F.CrtYd", .25, .05)]:
        # Harness pads are separate wire solder sites, not one solid connector.
        distributed = part.get("distributed_lands") or part.get("mpn") == "WIRE-SOLDER-PADS"
        if distributed:
            rectangles = [(p["x"] - p["w"] / 2, p["y"] - p["h"] / 2,
                           p["x"] + p["w"] / 2, p["y"] + p["h"] / 2) for p in pads]
        else:
            rectangles = [(min(minx, *(p["x"] - p["w"] / 2 for p in pads)),
                           min(miny, *(p["y"] - p["h"] / 2 for p in pads)),
                           max(maxx, *(p["x"] + p["w"] / 2 for p in pads)),
                           max(maxy, *(p["y"] + p["h"] / 2 for p in pads)))]
        for x0, y0, x1, y1 in rectangles:
            result.append(f'(fp_rect (start {n(x0 - margin)} {n(y0 - margin)}) '
                          f'(end {n(x1 + margin)} {n(y1 + margin)}) '
                          f'(stroke (width {n(width)}) (type default)) '
                          f'(fill none) (layer "{layer}"))')
    # The fabrication body outline and pin-one marker assist assembly. There
    # are deliberately no silkscreen graphics or bottom-side component pads.
    if not mechanical and len(pads) > 2 and part.get("mpn") != "WIRE-SOLDER-PADS":
        result.append(f'(fp_rect (start {n(minx)} {n(miny)}) (end {n(maxx)} {n(maxy)}) '
                      '(stroke (width 0.1) (type default)) (fill none) (layer "F.Fab"))')
        result.append(f'(fp_circle (center {n(minx + .35)} {n(miny + .35)}) '
                      f'(end {n(minx + .55)} {n(miny + .35)}) '
                      '(stroke (width 0.1) (type default)) (fill solid) (layer "F.Fab"))')
    for pad in pads:
        number = str(pad["num"])
        net = pin_net(part, number)
        connection = f'(net {nets[net]} {q(net)})' if net and not standalone else ""
        drill = f'(drill {n(pad["drill"])})' if pad.get("drill") else ""
        layers = '"F.Cu" "F.Paste" "F.Mask"' if pad["kind"] == "smd" else '"*.Cu" "*.Mask"'
        result.append(f'(pad {q(number)} {pad["kind"]} {pad["shape"]} '
                      f'(at {n(pad["x"])} {n(pad["y"])} {n(angle)}) '
                      f'(size {n(pad["w"])} {n(pad["h"])}) {drill} '
                      f'(layers {layers}) {connection})')
    return "\n".join(result + [")"])


def validate(design):
    parts = design["parts"]
    refs = [p["ref"] for p in parts]
    if len(refs) != len(set(refs)):
        raise ValueError("Duplicate reference designator")
    for part in parts:
        if not part["footprint"].startswith(LIBRARY + ":"):
            raise ValueError(f'{part["ref"]}: nonlocal footprint library')
        pads = part["pads"]
        electrical = {str(p["num"]) for p in pads if p["kind"] != "np_thru_hole"}
        if electrical != set(part["pins"]):
            raise ValueError(f'{part["ref"]}: symbol pins / footprint pad numbers differ')
        for pad in pads:
            if pad["kind"] != ("np_thru_hole" if part["group"] == "mechanical" else "smd"):
                raise ValueError(f'{part["ref"]}: only top SMD and NPTH mounting pads are allowed')
    if design["board"].get("layers", 2) != 2:
        raise ValueError("USB16 shop draft requires exactly two copper layers")


def append_routing(result, route, nets, design):
    """Consume deliberate route geometry; never create provisional fake joins."""
    board = design["board"]
    for index, track in enumerate(route.get("tracks", [])):
        if track["net"] not in nets or track["layer"] not in ("F.Cu", "B.Cu"):
            raise ValueError(f"Invalid track net/layer: {track}")
        if track["width"] < max(.3, board.get("min_track_width", .3)):
            raise ValueError(f"Track below shop minimum: {track}")
        result.append(f'(segment (start {n(track["x1"])} {n(track["y1"])}) '
                      f'(end {n(track["x2"])} {n(track["y2"])}) '
                      f'(width {n(track["width"])}) (layer {q(track["layer"])}) '
                      f'(net {nets[track["net"]]}) (uuid {uid("track/" + str(index))}))')
    vias = [v for v in route.get("vias", []) if not v.get("seed")]
    if len(vias) > board.get("max_rivets", 50):
        raise ValueError("Routing exceeds manifest rivet-count limit")
    for index, via in enumerate(vias):
        size, drill = via.get("size", 1.4), via.get("drill", .9)
        if via["net"] not in nets or size < 1.4 or drill < .9 or size - drill < .5 - 1e-9:
            raise ValueError(f"Invalid shop rivet geometry: {via}")
        result.append(f'(via (at {n(via["x"])} {n(via["y"])}) '
                      f'(size {n(size)}) (drill {n(drill)}) '
                      f'(layers "F.Cu" "B.Cu") (net {nets[via["net"]]}) '
                      f'(uuid {uid("rivet/" + str(index))}))')
    return len(vias)


def project_file(design):
    board = design["board"]
    clearance = max(.3, board.get("min_clearance", .3))
    track = max(.3, board.get("min_track_width", .3))
    return {
        "meta": {"filename": PROJECT + ".kicad_pro", "version": 1},
        "board": {"design_settings": {
            "rules": {"min_clearance": clearance, "min_track_width": track,
                      "min_via_diameter": 1.4, "min_via_annular_width": .25,
                      "min_through_hole_diameter": .9, "min_hole_clearance": .3,
                      "min_copper_edge_clearance": .5},
            "track_widths": [0.0, .3, .4, .5, .8, 1.0],
            "via_dimensions": [{"diameter": 1.4, "drill": .9}],
            "pcbplotparams": {"plot_on_all_layers_selection": "0x0000000000000000",
                              "plot_frame_ref": False, "usegerberattributes": True,
                              "usegerberadvancedattributes": True,
                              "creategerberjobfile": True}}},
        "net_settings": {"version": 3, "classes": [{
            "name": "Default", "clearance": clearance, "track_width": track,
            "via_diameter": 1.4, "via_drill": .9,
            "microvia_diameter": .3, "microvia_drill": .1,
            "bus_width": 12, "wire_width": 6,
            "schematic_color": "rgba(0, 0, 0, 0.000)",
            "pcb_color": "rgba(0, 0, 0, 0.000)"}]}}


def write_csvs(output, parts, rivets):
    with (output / "bom.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["References", "Quantity", "Value", "Manufacturer part number", "Footprint", "Assembly type"])
        groups = {}
        for part in parts:
            if part["group"] == "mechanical":
                continue
            key = (part["value"], part.get("mpn", ""), part["footprint"])
            groups.setdefault(key, []).append(part["ref"])
        for key, refs in groups.items():
            category = "PCB WIRE TERMINATION" if key[1] == "WIRE-SOLDER-PADS" else "TOP SMD COMPONENT"
            writer.writerow([", ".join(sorted(refs, key=natural)), len(refs), *key, category])
        writer.writerow(["Rivets", rivets, "Interlayer rivets actually present in routing.json",
                         "Shop stock; verify length against measured board thickness",
                         "0.9 mm drill / 1.4 mm land minimum", "SOLDER BOTH FACES"])
    with (output / "placement.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Ref", "Value", "X_mm", "Y_mm", "Rotation_deg", "Side", "Status"])
        for part in sorted(parts, key=lambda p: natural(p["ref"])):
            writer.writerow([part["ref"], part["value"], part["x"], part["y"],
                             part.get("rotation", 0), "Top", "PRELIMINARY PLACEMENT"])
    with (output / "harness-land-map.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["PCB land", "Signal", "Net", "X_mm", "Y_mm", "Instruction"])
        for part in sorted(parts, key=lambda p: natural(p["ref"])):
            if not part["ref"].startswith("J"):
                continue
            for pad in sorted(part["pads"], key=lambda p: natural(p["num"])):
                number = str(pad["num"])
                pin = part["pins"][number]
                x, y = xy(part, pad["x"], pad["y"])
                writer.writerow([part["ref"] + "." + number, pin["name"], pin["net"] or "NC", x, y,
                                 "Leave unwired / insulate" if pin["net"] is None else "Connect per harness documentation"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=ROOT / "design.json")
    parser.add_argument("--output", type=Path, default=ROOT / (PROJECT + ".kicad_pcb"))
    parser.add_argument("--routing", type=Path, default=ROOT / "routing.json")
    args = parser.parse_args()
    design = json.loads(args.manifest.read_text(encoding="utf-8"))
    validate(design)
    parts, board = design["parts"], design["board"]
    netnames = {pin_net(p, number) for p in parts for number in p["pins"]}
    nets = {name: index for index, name in enumerate(sorted(netnames), 1)}
    width, height = board["width"], board["height"]
    route = json.loads(args.routing.read_text(encoding="utf-8")) if args.routing.exists() else {}
    result = ['(kicad_pcb (version 20240108) (generator usb16_generator)',
              f'(general (thickness {n(board.get("thickness", 1.6))})) (paper "A4")',
              '(layers (0 "F.Cu" signal) (31 "B.Cu" signal) '
              '(34 "B.Paste" user) (35 "F.Paste" user) '
              '(36 "B.SilkS" user "B.Silkscreen") (37 "F.SilkS" user "F.Silkscreen") '
              '(38 "B.Mask" user) (39 "F.Mask" user) (44 "Edge.Cuts" user) '
              '(46 "B.CrtYd" user "B.Courtyard") (47 "F.CrtYd" user "F.Courtyard") '
              '(48 "B.Fab" user) (49 "F.Fab" user))',
              '(setup (pad_to_mask_clearance 0))', '(net 0 "")']
    result.extend(f'(net {index} {q(name)})' for name, index in nets.items())
    libraries = {}
    for part in parts:
        result.append(footprint(part, nets))
        name = part["footprint"].split(":", 1)[1]
        definition = footprint(part, nets, standalone=True)
        if name in libraries and libraries[name] != definition:
            raise ValueError(f"Conflicting footprint geometry under shared library name: {name}")
        libraries[name] = definition
    corners = [(0, 0), (width, 0), (width, height), (0, height), (0, 0)]
    for index, (a, b) in enumerate(zip(corners, corners[1:])):
        result.append(f'(gr_line (start {n(a[0])} {n(a[1])}) (end {n(b[0])} {n(b[1])}) '
                      '(stroke (width 0.05) (type default)) (layer "Edge.Cuts") '
                      f'(uuid {uid("edge/" + str(index))}))')
    routed = bool(route.get("tracks") or route.get("vias"))
    result.extend([
        text("USB 16:1 | DRAFT - NOT FABRICATION RELEASED", width / 2, 3.0, size=1.2),
        text("PRELIMINARY ROUTING" if routed else "PLACEMENT ONLY - UNROUTED", width / 2, 5.5),
        text("NO PRINTED SILK / NO MASK IN SHOP EXPORTS", width / 2, height - 3.0, size=.85)])
    rivets = append_routing(result, route, nets, design)
    result.append(")")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text("\n".join(result) + "\n", encoding="utf-8")
    directory = args.output.parent / "footprints" / (LIBRARY + ".pretty")
    directory.mkdir(parents=True, exist_ok=True)
    for name, definition in libraries.items():
        (directory / (name + ".kicad_mod")).write_text(definition + "\n", encoding="utf-8")
    (args.output.parent / "fp-lib-table").write_text(
        f'(fp_lib_table (version 7) (lib (name "{LIBRARY}") (type "KiCad") '
        f'(uri "${{KIPRJMOD}}/footprints/{LIBRARY}.pretty") (options "") '
        '(descr "USB16 local component lands and unplated harness solder pads")))\n', encoding="utf-8")
    (args.output.parent / (PROJECT + ".kicad_pro")).write_text(
        json.dumps(project_file(design), indent=2) + "\n", encoding="utf-8")
    write_csvs(args.output.parent, parts, rivets)
    print(f'Wrote {args.output.name}: {len(parts)} footprints, {len(nets)} nets, '
          f'{len(route.get("tracks", []))} tracks, {rivets} rivets; '
          f'{width} x {height} mm provisional board')


if __name__ == "__main__":
    main()
