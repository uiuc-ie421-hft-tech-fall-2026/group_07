"""Build the BMC board with KiCad's own Python (run inside the KiCad environment).

Writes the local footprint library (front-side definitions), then assembles
kvm16-bmc.kicad_pcb: footprints are loaded from that library, SMD parts are
flipped to the bottom by KiCad itself, nets and schematic paths are set, and
saved routing (routing.json) is re-applied. Pass --routing-base to omit routing.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pcbnew as k

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_schematic import LIBRARY, pcb_path  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
LIBDIR = ROOT / "footprints" / f"{LIBRARY}.pretty"
mm = k.FromMM


def V(x, y):
    return k.VECTOR2I(mm(x), mm(y))


def q(s):
    return json.dumps(str(s))


# --------------------------------------------------------------------------- footprint text
def footprint_text(name, f):
    pads = f["pads"]
    kinds = {p["kind"] for p in pads}
    attr = ("board_only exclude_from_pos_files exclude_from_bom" if kinds == {"npth"}
            else "smd" if kinds == {"smd"} else "through_hole")
    x0, y0, x1, y1 = f["body"]
    out = [f"(footprint {q(name)} (version 20241229) (generator kvm16_bmc) (layer \"F.Cu\")",
           f"(descr {q(f.get('note', ''))})", f"(attr {attr})",
           f'(property "Reference" "REF**" (at 0 {y0 - 1.2}) (layer "F.Fab") '
           '(effects (font (size 0.8 0.8) (thickness 0.12))))',
           f'(property "Value" {q(name)} (at 0 {y1 + 1.2}) (layer "F.Fab") '
           '(effects (font (size 0.8 0.8) (thickness 0.12))))',
           f'(fp_rect (start {x0} {y0}) (end {x1} {y1}) (stroke (width 0.1) (type default)) '
           '(fill no) (layer "F.Fab"))']
    px0 = min(p["x"] - p["w"] / 2 for p in pads)
    px1 = max(p["x"] + p["w"] / 2 for p in pads)
    py0 = min(p["y"] - p["h"] / 2 for p in pads)
    py1 = max(p["y"] + p["h"] / 2 for p in pads)
    m = 0.25
    out.append(f'(fp_rect (start {min(x0, px0) - m} {min(y0, py0) - m}) (end {max(x1, px1) + m} '
               f'{max(y1, py1) + m}) (stroke (width 0.05) (type default)) (fill no) (layer "F.CrtYd"))')
    if attr == "through_hole":
        # Leads are soldered on the bottom: keep bottom SMD parts off the joints.
        out.append(f'(fp_rect (start {px0 - m} {py0 - m}) (end {px1 + m} {py1 + m}) '
                   '(stroke (width 0.05) (type default)) (fill no) (layer "B.CrtYd"))')
    for p in pads:
        if p["kind"] == "smd":
            out.append(f'(pad {q(p["num"])} smd roundrect (at {p["x"]} {p["y"]}) (size {p["w"]} {p["h"]}) '
                       '(layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.15))')
        elif p["kind"] == "tht_unplated":
            # Unplated hole with a land on B.Cu only (shop convention). KiCad keeps a
            # through-hole pad on *.Cu, so the F.Cu ring is removed as an unused layer:
            # nothing may connect to these pads on F.Cu (the F.Cu pour ignores pads and
            # route.py hides F.Cu from the router). check_shop.py verifies this.
            out.append(f'(pad {q(p["num"])} thru_hole circle (at {p["x"]} {p["y"]}) (size {p["w"]} {p["h"]}) '
                       f'(drill {p["drill"]}) (layers "*.Cu" "B.Mask") (remove_unused_layers yes) '
                       f'(keep_end_layers no))')
        else:
            out.append(f'(pad "" np_thru_hole circle (at {p["x"]} {p["y"]}) (size {p["w"]} {p["h"]}) '
                       f'(drill {p["drill"]}) (layers "*.Cu" "*.Mask"))')
    out.append(")")
    return "\n".join(out) + "\n"


def write_library(design):
    LIBDIR.mkdir(parents=True, exist_ok=True)
    for name, f in design["footprints"].items():
        (LIBDIR / f"{name}.kicad_mod").write_text(footprint_text(name, f), encoding="utf-8")
    (ROOT / "fp-lib-table").write_text(
        f'(fp_lib_table (version 7) (lib (name "{LIBRARY}") (type "KiCad") '
        f'(uri "${{KIPRJMOD}}/footprints/{LIBRARY}.pretty") (options "") '
        '(descr "KVM16 BMC footprints generated from design.json")))\n', encoding="utf-8")


# --------------------------------------------------------------------------- board
def pin_net(part, num):
    pin = part["pins"].get(num)
    if pin is None:
        return None
    return pin["net"] or f'unconnected-({part["ref"]}-{pin["name"]}-Pad{num})'


def netname(n):
    return n if n.startswith("unconnected-") else "/" + n


def zone(board, layers, points, *, net=None, rule_area=False, pads=None, no_copper=False):
    z = k.ZONE(board)
    ls = k.LSET()
    for layer in layers:
        ls.AddLayer(layer)
    z.SetLayerSet(ls)
    outline = z.Outline()
    outline.NewOutline()
    for x, y in points:
        outline.Append(mm(x), mm(y))
    if rule_area:
        z.SetIsRuleArea(True)
        z.SetDoNotAllowVias(True)
        z.SetDoNotAllowTracks(no_copper)
        z.SetDoNotAllowPads(False)
        z.SetDoNotAllowCopperPour(no_copper)
        z.SetDoNotAllowFootprints(False)
    else:
        z.SetNetCode(net.GetNetCode())
        z.SetLocalClearance(mm(0.4))
        z.SetMinThickness(mm(0.3))
        z.SetThermalReliefGap(mm(0.4))
        z.SetThermalReliefSpokeWidth(mm(0.5))
        z.SetPadConnection(pads)
    board.Add(z)
    return z


def edge(board, a, b):
    s = k.PCB_SHAPE(board)
    s.SetShape(k.SHAPE_T_SEGMENT)
    s.SetStart(V(*a))
    s.SetEnd(V(*b))
    s.SetLayer(k.Edge_Cuts)
    s.SetWidth(mm(0.05))
    board.Add(s)


def build(design, routing, out_path):
    board = k.BOARD()
    board.SetCopperLayerCount(2)
    ds = board.GetDesignSettings()
    ds.SetBoardThickness(mm(design["board"]["thickness"]))
    parts = design["parts"]
    names = sorted({pin_net(p, n) for p in parts for n in p["pins"]} - {None})
    nets = {}
    for n in names:
        ni = k.NETINFO_ITEM(board, netname(n))
        board.Add(ni)
        nets[n] = ni
    for p in parts:
        f = k.FootprintLoad(str(LIBDIR), p["footprint"])
        f.SetFPID(k.LIB_ID(LIBRARY, p["footprint"]))
        f.SetReference(p["ref"])
        f.SetValue(p["value"])
        f.SetPosition(V(p["x"], p["y"]))
        f.SetOrientationDegrees(p["rotation"])
        board.Add(f)
        if p["side"] == "bottom":
            f.Flip(f.GetPosition(), k.FLIP_DIRECTION_LEFT_RIGHT)
        if p["group"] != "mechanical":
            f.SetPath(k.KIID_PATH(pcb_path(p["ref"])))
        for pad in f.Pads():
            n = pin_net(p, pad.GetNumber())
            if n:
                pad.SetNet(nets[n])
        for pad in f.Pads():
            if pad.GetAttribute() == k.PAD_ATTRIB_PTH:
                # Keep F.Cu pour and tracks off the unplated hole, so its F.Cu ring is never flashed.
                c, r = pad.GetPosition(), k.ToMM(pad.GetDrillSize().x) / 2 + .3
                pts = [(k.ToMM(c.x) + r / math.cos(math.pi / 8) * math.cos(math.pi / 8 + i * math.pi / 4),
                        k.ToMM(c.y) + r / math.cos(math.pi / 8) * math.sin(math.pi / 8 + i * math.pi / 4))
                       for i in range(8)]
                zone(board, [k.F_Cu], pts, rule_area=True, no_copper=True)
        if p["group"] != "mechanical":
            # Rivet flanges may not sit under any component body, on either face.
            bb = next(g for g in f.GraphicalItems()
                      if g.GetLayer() in (k.F_Fab, k.B_Fab) and g.GetShape() == k.SHAPE_T_RECT).GetBoundingBox()
            x0, y0 = k.ToMM(bb.GetLeft()) - .15, k.ToMM(bb.GetTop()) - .15
            x1, y1 = k.ToMM(bb.GetRight()) + .15, k.ToMM(bb.GetBottom()) + .15
            zone(board, [k.F_Cu, k.B_Cu], [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], rule_area=True)
    w, h = design["board"]["width"], design["board"]["height"]
    for a, b in [((0, 0), (w, 0)), ((w, 0), (w, h)), ((w, h), (0, h)), ((0, h), (0, 0))]:
        edge(board, a, b)
    # F.Cu pour never joins a pad (all lands are on B.Cu); rivets join it solid.
    for layer, pads in ((k.F_Cu, k.ZONE_CONNECTION_NONE), (k.B_Cu, k.ZONE_CONNECTION_THERMAL)):
        zone(board, [layer], [(.5, .5), (w - .5, .5), (w - .5, h - .5), (.5, h - .5)], net=nets["GND"],
             pads=pads)
    if routing:
        for t in routing["tracks"]:
            s = k.PCB_TRACK(board)
            s.SetStart(V(t["x1"], t["y1"]))
            s.SetEnd(V(t["x2"], t["y2"]))
            s.SetWidth(mm(t["width"]))
            s.SetLayer(board.GetLayerID(t["layer"]))
            s.SetNet(nets[t["net"]])
            board.Add(s)
        for v in routing["vias"]:
            s = k.PCB_VIA(board)
            s.SetPosition(V(v["x"], v["y"]))
            s.SetWidth(mm(v["size"]))
            s.SetDrill(mm(v["drill"]))
            s.SetNet(nets[v["net"]])
            board.Add(s)
    k.SaveBoard(str(out_path), board)
    # The zone filler needs a board loaded with its project; fill after reloading.
    board = k.LoadBoard(str(out_path))
    board.BuildConnectivity()
    k.ZONE_FILLER(board).Fill(board.Zones())
    k.SaveBoard(str(out_path), board)
    return board


def write_project():
    rules = dict(min_clearance=.3, min_track_width=.3, min_via_diameter=1.4, min_via_annular_width=.25,
                 min_through_hole_diameter=.9, min_hole_clearance=.3, min_hole_to_hole=.5,
                 min_copper_edge_clearance=.5)
    pro = {"meta": {"filename": "kvm16-bmc.kicad_pro", "version": 1},
           "board": {"design_settings": {"rules": rules}},
           "net_settings": {"classes": [{"name": "Default", "clearance": .3, "track_width": .3,
                                         "via_diameter": 1.4, "via_drill": .9, "microvia_diameter": .3,
                                         "microvia_drill": .1, "bus_width": 12, "wire_width": 6,
                                         "schematic_color": "rgba(0, 0, 0, 0.000)",
                                         "pcb_color": "rgba(0, 0, 0, 0.000)"}], "version": 3}}
    (ROOT / "kvm16-bmc.kicad_pro").write_text(json.dumps(pro, indent=2) + "\n", encoding="utf-8")
    # SOT-23 middle pins sit between neighbours: one thermal spoke is enough there.
    (ROOT / "kvm16-bmc.kicad_dru").write_text(
        '(version 1)\n(rule "one_spoke_ok" (constraint min_resolved_spokes 1))\n', encoding="utf-8")


def main():
    base = "--routing-base" in sys.argv
    design = json.loads((ROOT / "design.json").read_text(encoding="utf-8"))
    write_library(design)
    write_project()
    rpath = ROOT / "routing.json"
    routing = None if base or not rpath.exists() else json.loads(rpath.read_text())
    out = ROOT / ("kvm16-bmc-routing-base.kicad_pcb" if base else "kvm16-bmc.kicad_pcb")
    board = build(design, routing, out)
    vias = sum(isinstance(t, k.PCB_VIA) for t in board.GetTracks())
    print(f"Wrote {out.name}: {len(design['parts'])} footprints, {board.GetNetCount() - 1} nets, "
          f"{len(board.GetTracks()) - vias} tracks, {vias} rivets")


if __name__ == "__main__":
    main()
