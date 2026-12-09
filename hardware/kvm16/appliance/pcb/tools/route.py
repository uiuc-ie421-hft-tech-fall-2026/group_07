"""Routing trial with freerouting (run in the KiCad Python environment).

  route.py export   rebuild the unrouted base board and write kvm16-bmc.dsn
  route.py import   load kvm16-bmc.ses into the base board and save routing.json

Shop rules are forced into the DSN: 0.30 mm track/clearance everywhere, wider
power classes, and only the 1.4 / 0.9 mm rivet padstack. Every land is on B.Cu,
so a route on F.Cu costs two rivets: the router is told vias are expensive.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

import pcbnew as k

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "kvm16-bmc-routing-base.kicad_pcb"
DSN, SES = ROOT / "kvm16-bmc.dsn", ROOT / "kvm16-bmc.ses"
POWER_WIDTH_UM = {"AUX_IN": 2000, "POE_IN": 2000, "BUS12_RAW": 2000, "BUS12_F": 2000, "BUS12": 2000,
                  "SW12": 2000, "5V": 1200, "GND": 800}


def export():
    subprocess.run([sys.executable, str(ROOT / "tools/make_board.py"), "--routing-base"], check=True)
    board = k.LoadBoard(str(BASE))
    assert k.ExportSpecctraDSN(board, str(DSN))
    dsn = DSN.read_text()
    for a, b in [("(clearance 75 (type smd_smd))", "(clearance 300 (type smd_smd))"),
                 ("(clearance 50 (type smd_smd))", "(clearance 300 (type smd_smd))"),
                 ("(width 200)", "(width 300)"), ("(clearance 200)", "(clearance 300)"),
                 ("Via[0-1]_600:300_um", "Via[0-1]_1400:900_um"),
                 ("(shape (circle F.Cu 600))", "(shape (circle F.Cu 1400))"),
                 ("(shape (circle B.Cu 600))", "(shape (circle B.Cu 1400))")]:
        dsn = dsn.replace(a, b)
    # Ground is a routed net too (the pours are added afterwards); drop plane statements.
    # With GND_PLANE=1 the B.Cu pour stays a plane: GND pins on B.Cu join it without
    # routing, and stitch_ground.py later rivets any B.Cu island to the F.Cu pour.
    keep_plane = sys.argv[2:3] == ["--gnd-plane"]
    dsn = re.sub(r"^\s*\(plane .*\n" if not keep_plane else r"^\s*\(plane [^\n]*F\.Cu[^\n]*\n", "", dsn, flags=re.M)
    # Through-hole lands exist on B.Cu only: hide F.Cu from the router for them and
    # keep F.Cu copper 0.30 mm off every unplated hole instead.
    dsn = re.sub(r"(\(padstack Round\[A\]Pad_[^\n]*\n)\s*\(shape \(circle F\.Cu \d+\)\)\n", r"\1", dsn)
    keep = []
    for pad in board.GetPads():
        if pad.GetAttribute() == k.PAD_ATTRIB_PTH:
            p, d = pad.GetPosition(), pad.GetDrillSize().x
            keep.append(f"    (keepout \"\" (circle F.Cu {round(k.ToMM(d) * 1000) + 800} "
                        f"{round(k.ToMM(p.x) * 1000)} {-round(k.ToMM(p.y) * 1000)}))\n")
    # Copper stays 0.6 mm inside the board edge (the shop asks 0.5 mm).
    w, h = 120000, 100000
    for x0, y0, x1, y1 in ((0, 0, w, 600), (0, h - 600, w, h), (0, 0, 600, h), (w - 600, 0, w, h)):
        poly = f"{x0} {-y0}  {x1} {-y0}  {x1} {-y1}  {x0} {-y1}"
        for kind in ("keepout", "via_keepout"):
            for layer in ("F.Cu", "B.Cu"):
                keep.append(f"    ({kind} \"\" (polygon {layer} 0  {poly}))\n")
    # Rivet cost is set on the freerouting command line (router.scoring.via_costs):
    # an autoroute_settings scope in the DSN makes freerouting 2.5 drop the netlist.
    dsn = dsn.replace("    (via_keepout", "".join(keep) + "    (via_keepout", 1)
    classes = []
    for width in sorted(set(POWER_WIDTH_UM.values())):
        members = [f"/{n}" for n, w in POWER_WIDTH_UM.items() if w == width]
        for m in members:
            dsn = re.sub(rf"(\(class kicad_default[^\n]*?) {re.escape(m)}(?=[ )\n])", r"\1", dsn)
        classes.append(f"    (class PWR{width} {' '.join(members)} (circuit (use_via \"Via[0-1]_1400:900_um\")) "
                       f"(rule (width {width}) (clearance 300)))\n")
    dsn = dsn.replace("    (class kicad_default", "".join(classes) + "    (class kicad_default", 1)
    DSN.write_text(dsn)
    print("exported", DSN.name)


def import_ses():
    board = k.LoadBoard(str(BASE))
    assert k.ImportSpecctraSES(board, str(SES))
    tracks, vias = [], []
    for t in board.GetTracks():
        net = t.GetNetname().lstrip("/")
        if isinstance(t, k.PCB_VIA):
            p = t.GetPosition()
            vias.append(dict(net=net, x=k.ToMM(p.x), y=k.ToMM(p.y), size=1.4, drill=0.9))
        else:
            a, z = t.GetStart(), t.GetEnd()
            tracks.append(dict(net=net, x1=k.ToMM(a.x), y1=k.ToMM(a.y), x2=k.ToMM(z.x), y2=k.ToMM(z.y),
                               width=k.ToMM(t.GetWidth()), layer=board.GetLayerName(t.GetLayer())))
    (ROOT / "routing.json").write_text(json.dumps(dict(router="freerouting 2.5.0", tracks=tracks, vias=vias),
                                                  separators=(",", ":")) + "\n")
    print(f"imported: {len(tracks)} tracks, {len(vias)} rivets (limit 50)")


if __name__ == "__main__":
    {"export": export, "import": import_ses}[sys.argv[1]]()
