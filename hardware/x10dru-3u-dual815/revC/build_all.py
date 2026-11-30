"""Regenerate every Rev C output from params.py.

    python build_all.py            # everything (about 3-6 minutes)
    python build_all.py --fast     # skip the solid interference check and STEP assembly

Requires: build123d, ezdxf, numpy, Pillow  (see requirements.txt)
"""
from __future__ import annotations
import csv
import json
import math
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from params import *          # noqa: F401,F403
import params as PR
import chassis as CH
import sled as SL
from build123d import Compound, export_step, export_stl, Color

OUT = {k: os.path.join(HERE, k) for k in ("cad", "print", "cut", "drawings", "reports")}
for p in OUT.values():
    os.makedirs(p, exist_ok=True)
FAST = "--fast" in sys.argv
t0 = time.time()


def log(msg):
    print(f"[{time.time() - t0:6.1f}s] {msg}", flush=True)


# ====================================================================== build
log("building solids")
parts, uniq = CH.build(open_lane=(1, 2))
log(f"{len(parts)} part records, {sum(len(p.solids) for p in parts)} solids")

# ====================================================================== printed parts
log("exporting printed parts")
printed = {"P01_sled_body": uniq["body"], "P02_handle": uniq["handle"],
           "P03_latch": uniq["latch"], "P04_fibre_spine": uniq["spine"]}
print_rows = []
for name, s in printed.items():
    export_stl(s, os.path.join(OUT["print"], f"{name}.stl"), tolerance=0.02, angular_tolerance=0.15)
    export_step(s, os.path.join(OUT["print"], f"{name}.step"))
    bb = s.bounding_box()
    print_rows.append(dict(part=name, volume_cm3=round(s.volume / 1000, 2),
                           petg_g=round(s.volume / 1000 * 1.27, 1),
                           bbox_mm=f"{bb.size.X:.1f} x {bb.size.Y:.1f} x {bb.size.Z:.1f}",
                           valid=bool(s.is_valid)))

# ====================================================================== flat patterns
log("writing flat patterns")
import flatio
import glob as _glob
import shutil as _sh
import waterjet as WJ

for _f in _glob.glob(os.path.join(OUT["cut"], "*")):      # every file here is generated
    if os.path.isdir(_f):
        _sh.rmtree(_f)
    else:
        os.remove(_f)
WJ_DIR = os.path.join(OUT["cut"], "waterjet")
os.makedirs(WJ_DIR, exist_ok=True)
SPECS = {p.name: p.spec for p in parts if p.kind == "sheet" and p.spec is not None}
FLATS = {}
SHELL, DIVG = GAUGE[T], GAUGE[T_DIV]
GAUGES = list(dict.fromkeys([SHELL, DIVG]))


def write_flat(name, fl, qty, note, gauge=None):
    FLATS[name] = fl
    return flatio.write_flat(name, fl, qty, OUT["cut"], gauge or SHELL)


def row(part, qty, size, fl, gauge, note, bends=None):
    rivets = sum(1 for h in fl["holes"] if h[0] == "circle" and abs(h[2] - HOLE_D) < 1e-6)
    xs = [p[0] for p in fl["outline"]]
    ys = [p[1] for p in fl["outline"]]
    area = 0.5 * abs(sum(xs[i] * ys[i - 1] - xs[i - 1] * ys[i] for i in range(len(xs))))
    t = T if gauge == SHELL else T_DIV
    return dict(part=part, qty=qty, gauge=gauge, flat_w=round(size[0], 2), flat_h=round(size[1], 2),
                bends=bends if bends is not None else sum(1 for b in fl["bends"] if b[2] in ("UP", "DOWN")),
                lanced_tabs=len(fl["opens"]), rivet_holes=rivets,
                steel_kg_each=round(area * t * 7.85e-6, 3), note=note)


flat_rows = []
for p in parts:
    if p.kind == "sheet" and p.spec is not None:
        fl = p.spec.flat()
        g = GAUGE[p.spec.t]
        size = write_flat(p.name, fl, p.spec.qty, p.note, g)
        flat_rows.append(row(p.name, p.spec.qty, size, fl, g, p.note))
clip = dict(outline=[(0, 0), (12, 0), (12, 14 + 3.6 + 2.2), (0, 14 + 3.6 + 2.2)],
            holes=[("poly", [(4.3, 5.0), (7.7, 5.0), (7.7, 11.0), (4.3, 11.0)])], opens=[],
            bends=[((0, 14.0), (12, 14.0), "UP"), ((0, 14 + 3.6), (12, 14 + 3.6), "DOWN")])
size = write_flat("S15_BP_clip", clip, 12, "bp clip")
flat_rows.append(row("S15_BP_clip", 12, size, clip, SHELL,
                     "Gaps 1-3 (Z-clip): base stands above the tongue behind the upper board; M3 x 4 wafer into the tapped post, driven from the front before the upper board goes in; lip holds the lower board. Fold in a vise."))
seat = dict(outline=[(0, 0), (12, 0), (12, 14 + 3.6), (0, 14 + 3.6)],
            holes=[("poly", [(4.3, 5.0), (7.7, 5.0), (7.7, 11.0), (4.3, 11.0)])], opens=[],
            bends=[((0, 14.0), (12, 14.0), "UP")])
size = write_flat("S15b_BP_seat", seat, 4, "bp seat")
flat_rows.append(row("S15b_BP_seat", 4, size, seat, SHELL,
                     "Under row 0: seat tongue only, fitted base-up (a lip would hit the SATA housings). Fold in a vise."))
strip = dict(outline=[(0, 0), (51, 0), (51, 20), (0, 20)], holes=[("circle", (4, 10), 3.4), ("circle", (47, 10), 3.4)],
             opens=[], bends=[((0, 5), (51, 5), "UP"), ((0, 15), (51, 15), "UP")])
size = write_flat("S16_card_clamp_FH", strip, 2, "FH clamp")
flat_rows.append(row("S16_card_clamp_FH", 2, size, strip, SHELL, "U-channel clamp strip (replaces R1's 1.5 mm strip). Fold in a vise."))
strip2 = dict(outline=[(0, 0), (33, 0), (33, 20), (0, 20)], holes=[("circle", (4, 10), 3.4), ("circle", (29, 10), 3.4)],
              opens=[], bends=[((0, 5), (33, 5), "UP"), ((0, 15), (33, 15), "UP")])
size = write_flat("S16_card_clamp_LP", strip2, 1, "LP clamp")
flat_rows.append(row("S16_card_clamp_LP", 1, size, strip2, SHELL, "U-channel clamp strip. Fold in a vise."))

# ---- waterjet files, design-for-waterjet checks, bend table --------------------------------------
dfm_rows, bend_rows = [], []
import fit_test as FT
for name, fl in list(FLATS.items()):
    WJ.write_part(name, fl, WJ_DIR)
    t_ = SPECS[name].t if name in SPECS else T
    for fnd in WJ.dfm(name, fl, t_):
        dfm_rows.append(dict(part=name, **{k: fnd.get(k, "") for k in ("rule", "where", "value", "limit")},
                             info=bool(fnd.get("info", False))))
    if name in SPECS:
        bend_rows += WJ.bend_rows(name, spec=SPECS[name])
    elif any(b[2] in ("UP", "DOWN") for b in fl["bends"]):
        bend_rows.append(dict(part=name, order=1, bend="all (small part)", direction="see DXF",
                              outside_flange_mm="", clamp_edge_from_flange_edge_mm="vise, smooth jaws",
                              check_after_bend="against the drawing"))
for sp in FT.specs:
    fl = sp.flat()
    FLATS["FIT:" + sp.name] = fl
    WJ.write_part("FIT_" + sp.name, fl, WJ_DIR)
    for fnd in WJ.dfm(sp.name, fl, sp.t):
        dfm_rows.append(dict(part="FIT:" + sp.name, **{k: fnd.get(k, "") for k in ("rule", "where", "value", "limit")},
                             info=bool(fnd.get("info", False))))
    bend_rows += WJ.bend_rows("FIT:" + sp.name, spec=sp)
with open(os.path.join(OUT["cut"], "waterjet_dfm.csv"), "w", newline="") as f:
    wr = csv.DictWriter(f, fieldnames=["part", "rule", "where", "value", "limit", "info"])
    wr.writeheader()
    wr.writerows(dfm_rows)
with open(os.path.join(OUT["cut"], "bend_table.csv"), "w", newline="") as f:
    wr = csv.DictWriter(f, fieldnames=["part", "order", "bend", "direction", "outside_flange_mm",
                                       "clamp_edge_from_flange_edge_mm", "check_after_bend"])
    wr.writeheader()
    wr.writerows(bend_rows)
dfm_fail = [r for r in dfm_rows if not r["info"]]
n_perf = sum(1 for fl in FLATS.values() for h in fl["holes"] if len(h) > 2 and h[2] == "perf")
log(f"waterjet: {len(FLATS)} parts, {len(dfm_fail)} DFM findings, {n_perf} perforation slots, "
    f"{sum(1 for r in dfm_rows if r['rule'] == 'micro_tab')} parts need micro-tabs")

# ---- sheet purchase + nesting per gauge ------------------------------------------------------
# The fit-test parts are cut FIRST, in their own run, from a fixed block in the lower-left corner
# of the last sheet (inside the edge margin).  The production nest keeps that block free, so after
# the fit test (and any kerf / K-factor update) the rest of that sheet is cut around it from the
# same sheet corner.  The block can also be cut from any offcut of at least the block + 2 x edge.
import nest as NEST
FIT_GAP = 12.0                       # [DES] between fit-test parts inside their block
FLATS["FIT:S15_BP_clip_sample"] = FLATS["S15_BP_clip"]     # one extra Z-clip to practise the small folds
fit_items = []
for name in [n for n in FLATS if n.startswith("FIT:")]:
    fl = FLATS[name]
    xs = [q[0] for q in fl["outline"]]; ys = [q[1] for q in fl["outline"]]
    g_ = GAUGE[next((sp.t for sp in FT.specs if "FIT:" + sp.name == name), T)]
    fit_items.append((g_, name, max(xs) - min(xs), max(ys) - min(ys)))
FIT_GAUGE = SHELL
assert all(g_ == FIT_GAUGE for (g_, *_r) in fit_items)
FIT_BLOCK, fit_pack = NEST.block([(n, w, h) for (_, n, w, h) in fit_items], FIT_GAP)
purchase = {}
nest = []
sheet_labels = []          # (label, W, H)
fit_sheet = None
for g in GAUGES:
    items = [(r["part"], r["flat_w"], r["flat_h"]) for r in flat_rows if r["gauge"] == g for _ in range(r["qty"])]
    rsv = FIT_BLOCK if g == FIT_GAUGE else None
    best, tried = NEST.purchase(items, SHEET_CATALOG, NEST_GAP_MIN, SHEET_EDGE, reserve=rsv)
    if best is None:
        raise SystemExit(f"no stocked sheet combination fits the {g} parts")
    packing, gap_used = NEST.spread(items, best["sheets"], NEST_GAP_MIN, NEST_GAP_MAX, SHEET_EDGE, reserve=rsv)
    purchase[g] = dict(buy=best["combo"], cost_usd=best["cost"], parts_area_m2=best["need_m2"],
                       tried=tried, heuristic=f"{packing['order']}/{packing['rule']}",
                       part_gap_mm=round(gap_used, 1), edge_margin_mm=SHEET_EDGE)
    base = len(sheet_labels)
    for (lab, Wd, Ht) in best["sheets"]:
        sheet_labels.append((f"sheet {len(sheet_labels) + 1}: {lab} {g}", Wd, Ht))
    for pl in packing["placements"]:
        nest.append(dict(sheet=base + pl["sheet"], gauge=g, sheet_type=pl["sheet_type"], part=pl["part"],
                         x=pl["x"], y=pl["y"], w=pl["w"], h=pl["h"], rotated=pl["rotated"], run=2))
    if rsv is not None:
        fit_sheet = len(sheet_labels)
        for pl in fit_pack["placements"]:
            nest.append(dict(sheet=fit_sheet, gauge=g, sheet_type=best["sheets"][-1][0], part=pl["part"],
                             x=round(pl["x"] + SHEET_EDGE, 2), y=round(pl["y"] + SHEET_EDGE, 2), w=pl["w"], h=pl["h"],
                             rotated=pl["rotated"], run=1))
FIT_KEEPOUT = (SHEET_EDGE, SHEET_EDGE, SHEET_EDGE + FIT_BLOCK[0], SHEET_EDGE + FIT_BLOCK[1])
for k, (lab_s, Wd, Ht) in enumerate(sheet_labels):
    stem = f"SHEET_{k + 1}_{lab_s.split(': ')[1].split()[0]}"
    rows_k = [n for n in nest if n["sheet"] == k + 1]
    if k + 1 == fit_sheet:
        WJ.write_sheet(os.path.join(WJ_DIR, stem + "_RUN1_fit_test.dxf"), lab_s + " - RUN 1: fit-test block only",
                       Wd, Ht, [n for n in rows_k if n["run"] == 1], FLATS)
        WJ.write_sheet(os.path.join(WJ_DIR, stem + "_RUN2.dxf"), lab_s + " - RUN 2: after the fit test", Wd, Ht,
                       [n for n in rows_k if n["run"] == 2], FLATS,
                       keepout=FIT_KEEPOUT + ("RUN 1 (fit test) - already cut, do not cut",))
    else:
        WJ.write_sheet(os.path.join(WJ_DIR, stem + ".dxf"), lab_s, Wd, Ht, rows_k, FLATS)
# the same block on its own (origin = block corner) for cutting from an offcut, in fit-test/cut too
_blk = [dict(n, x=round(n["x"] - SHEET_EDGE, 2), y=round(n["y"] - SHEET_EDGE, 2)) for n in nest if n["run"] == 1]
_blk_name = f"FIT_BLOCK_{FIT_BLOCK[0]:.0f}x{FIT_BLOCK[1]:.0f}.dxf"
for d_ in (WJ_DIR, os.path.join(HERE, "fit-test", "cut")):
    WJ.write_sheet(os.path.join(d_, _blk_name), f"Fit-test block {FIT_BLOCK[0]:.0f} x {FIT_BLOCK[1]:.0f} mm {FIT_GAUGE} "
                   f"(add {SHEET_EDGE} mm margin each side)", FIT_BLOCK[0], FIT_BLOCK[1], _blk, FLATS)
log(f"fit-test block {FIT_BLOCK[0]:.0f} x {FIT_BLOCK[1]:.0f} mm ({len(fit_items)} parts) in the lower-left corner of "
    f"sheet {fit_sheet}: cut first as RUN 1")
sheet_count = {g: sum(purchase[g]["buy"].values()) for g in GAUGES}
with open(os.path.join(OUT["cut"], "sheet_nesting.csv"), "w", newline="") as f:
    wr = csv.DictWriter(f, fieldnames=list(nest[0].keys()))
    wr.writeheader()
    wr.writerows(nest)
# nesting drawing: every flat pattern drawn at its nest position
from PIL import Image, ImageDraw
from render import font as _font
S = 0.9
img_w = int(sum(Wd * S + 40 for (_, Wd, _) in sheet_labels) + 40)
img_h = int(max(Ht for (_, _, Ht) in sheet_labels) * S + 140)
im = Image.new("RGB", (img_w, img_h), (250, 250, 250))
dr = ImageDraw.Draw(im)
dr.text((40, 20), f"Rev C.1 sheet purchase + nesting ({SHEET_EDGE} mm edge margin, "
         f"{purchase[GAUGES[0]]['part_gap_mm']} mm between parts): " + "; ".join(
    f"{g}: " + ", ".join(f"{k} x {lab}" for lab, k in purchase[g]["buy"].items() if k) +
    f"  (${purchase[g]['cost_usd']:.2f})" for g in GAUGES) + "   [FIT = fit-test parts]",
    fill=(20, 30, 40), font=_font(26))
sheet_ox = []
ox = 40
for (lab_s, Wd, Ht) in sheet_labels:
    sheet_ox.append(ox)
    dr.rectangle([ox, 80, ox + Wd * S, 80 + Ht * S], outline=(120, 120, 120), width=2, fill=(236, 239, 242))
    dr.rectangle([ox + SHEET_EDGE * S, 80 + SHEET_EDGE * S, ox + (Wd - SHEET_EDGE) * S, 80 + (Ht - SHEET_EDGE) * S],
                 outline=(190, 190, 190), width=1)
    dr.text((ox, 80 + Ht * S + 8), lab_s + ("   (orange = RUN 1, fit test, cut first)" if len(sheet_ox) == fit_sheet else ""),
            fill=(60, 60, 60), font=_font(22))
    if len(sheet_ox) == fit_sheet:
        dr.rectangle([ox + FIT_KEEPOUT[0] * S, 80 + FIT_KEEPOUT[1] * S, ox + FIT_KEEPOUT[2] * S, 80 + FIT_KEEPOUT[3] * S],
                     outline=(200, 120, 20), width=3, fill=(255, 244, 214))
    ox += Wd * S + 40
for n in nest:
    fl = FLATS[n["part"]]
    xs = [q[0] for q in fl["outline"]]; ys = [q[1] for q in fl["outline"]]
    fw = max(xs) - min(xs)
    rot = n["rotated"]
    ox, oy = sheet_ox[n["sheet"] - 1], 80
    def T_(pt):
        x, y = pt[0] - min(xs), pt[1] - min(ys)
        if rot:
            x, y = y, fw - x
        return (ox + (n["x"] + x) * S, oy + (n["y"] + y) * S)
    fill = (255, 250, 225) if n["part"].startswith("FIT:") else (255, 255, 255)
    dr.polygon([T_(q) for q in fl["outline"]], outline=(0, 0, 0), fill=fill)
    for h_ in fl["holes"]:
        if h_[0] == "circle":
            cx, cy = T_(h_[1]); r = max(h_[2] / 2 * S, 0.6)
            dr.ellipse([cx - r, cy - r, cx + r, cy + r], outline=(0, 0, 0))
        else:
            dr.polygon([T_(q) for q in h_[1]], outline=(0, 120, 0) if len(h_) > 2 and h_[2] == "perf" else (0, 0, 0))
    for o in fl["opens"]:
        dr.line([T_(q) for q in o], fill=(210, 0, 0), width=1)
    for (p0, p1, d) in fl["bends"]:
        col = {"UP": (0, 140, 0), "DOWN": (0, 70, 210)}.get(d, (170, 0, 170))
        dr.line([T_(p0), T_(p1)], fill=col, width=1)
    cx = sum(T_(q)[0] for q in fl["outline"]) / len(fl["outline"])
    cy = sum(T_(q)[1] for q in fl["outline"]) / len(fl["outline"])
    lab_ = n["part"].replace("FIT:", "FIT ").split("_", 1)[0]
    dr.text((cx - 12, cy - 8), lab_, fill=(150, 60, 20), font=_font(14))
im.save(os.path.join(OUT["drawings"], "revC_sheet_nesting.png"))

with open(os.path.join(OUT["cut"], "sheet_parts.csv"), "w", newline="") as f:
    wr = csv.DictWriter(f, fieldnames=list(flat_rows[0].keys()))
    wr.writeheader()
    wr.writerows(flat_rows)
sheet_mass = {g: round(sum(r["steel_kg_each"] * r["qty"] for r in flat_rows if r["gauge"] == g), 2) for g in GAUGES}
sheets = sheet_labels
log(f"{len(flat_rows)} flat patterns; buy {[(g, purchase[g]['buy'], purchase[g]['cost_usd']) for g in GAUGES]}; steel mass {sheet_mass} kg")

# ====================================================================== angle cut list
angle_rows = []
for p in parts:
    if p.kind == "angle":
        angle_rows.append(dict(part=p.name, qty=1, length_mm=p.extra["length"], holes=p.extra["holes"], note=p.note))
angle_rows.append(dict(part="A12_riser_upright_HOLD", qty=3, length_mm=60.0, holes="transfer from risers (M08-M10)",
                       note="Riser PCB supports; length/holes set at fit-up"))
cuts = []
for r in angle_rows:
    cuts += [(r["part"], r["length_mm"])] * r["qty"]
bars = []
for name, L in sorted(cuts, key=lambda c: -c[1]):
    for b in bars:
        if b["left"] >= L + KERF:
            b["cuts"].append((name, L))
            b["left"] -= L + KERF
            break
    else:
        bars.append(dict(cuts=[(name, L)], left=ANGLE_STOCK_LEN - L - KERF))
with open(os.path.join(OUT["cut"], "angle_cut_list.csv"), "w", newline="") as f:
    wr = csv.DictWriter(f, fieldnames=list(angle_rows[0].keys()))
    wr.writeheader()
    wr.writerows(angle_rows)
with open(os.path.join(OUT["cut"], "angle_stock_layout.csv"), "w", newline="") as f:
    wr = csv.writer(f)
    wr.writerow(["bar", "cuts (part:length)", "remnant_mm"])
    for i, b in enumerate(bars):
        wr.writerow([i + 1, "; ".join(f"{n}:{L}" for n, L in b["cuts"]), round(b["left"], 1)])
total_angle = sum(L for _, L in cuts)
log(f"angle: {len(cuts)} pieces, {total_angle/1000:.2f} m, {len(bars)} x 8 ft bars")

# ====================================================================== geometric checks
log("arithmetic checks")
checks = {}
def chk(name, value, limit, cmp, unit="mm", note=""):
    ok = value >= limit if cmp == ">=" else value <= limit
    checks[name] = dict(value=round(value, 3), limit=limit, rule=cmp, unit=unit, ok=bool(ok), note=note)

chk("rack_width_behind_ears", W + 2 * AT, 450.0, "<=", note="EIA-310 opening")
chk("height_incl_heads_under_floor", H + HEAD_BELOW_FLOOR, 133.35, "<=", note="3U incl. domed rivet / wafer screw heads")
chk("overall_width_over_ears", W + 2 * A, 482.6, "<=")
chk("cooler_to_lid_clearance", LID_IN - COOLER_TOP, 1.5, ">=", note="nominal stack, PCB 2.0 / IHS 8.0 assumed (M03/M04)")
chk("bezel_gap_between_rows", ROW_P - BEZEL_H, 0.8, ">=")
chk("top_bezel_to_roof", ROOF_Z - (ROW_BASE[-1] + BEZEL_H), 0.8, ">=")
chk("drive_top_to_next_ledge", ROW_P - T_DIV - (SLED_FLOOR + DRIVE_H), 3.0, ">=", note="airflow gap above each drive")
chk("sled_wall_to_next_ledge", ROW_P - T_DIV - SLED_WALL_H, 1.0, ">=")
chk("backplane_vertical_gap", ROW_P - BP_H, 2.0, ">=", note="815TQ height is an estimate")
chk("top_backplane_to_roof", ROOF_Z - (bp_z0(NR - 1) + BP_H), 1.0, ">=")
chk("sled_side_clearance", SLIDE_CLR, 0.3, ">=")
chk("sled_wall_thickness", WALL_T, 2.2, ">=")
chk("drive_screw_engagement_max", 4.763 - WALL_T, 3.56, "<=", note="#6-32 x 3/16 FH, Seagate max penetration")
chk("drive_screw_engagement_min", 4.763 - WALL_T, 1.8, ">=", note=">= ~3 threads")
chk("ledge_bearing_under_wall", LEDGE_PROTRUDE - SLIDE_CLR, 1.5, ">=")
chk("fan_to_skin_post", FAN_X[0] - 60 - (T + A), 2.0, ">=")
chk("fan_top_to_lid", LID_IN - (FAN_Z + 60), 2.0, ">=")
chk("fan_to_motherboard_gap", MB_Y0 - (FAN_WALL_Y + T + FAN["depth"]), 15.0, ">=", note="cable/bend space")
chk("bp_rear_to_fanwall", FAN_WALL_Y - (BP_Y + BP_T), 40.0, ">=", note="SATA/power cable space")
for i, by in enumerate(BRIDGE_Y):
    gaps = []
    for (xc, yc) in COOLER_XY:
        y0, y1 = yc - COOLER["d"] / 2, yc + COOLER["d"] / 2
        gaps.append(max(y0 - (by + A), by - y1))
    chk(f"lid_bridge_{i+1}_to_cooler", min(gaps), 3.0, ">=")
spans = sorted([0.0, FAN_WALL_Y, BP_Y + BP_T + BP_PAD + AT] + list(BRIDGE_Y) + [D - T - A])
chk("max_unsupported_lid_span", max(b - a for a, b in zip(spans, spans[1:])), 200.0, "<=")
fh = next(f for f in json.load(open(CH.R1_JSON))["features"] if f["id"] == "PCIe_FH_lower")
chk("FH_card_front_to_DIMMs", (D - T - 266.7) - (COOLER_XY[0][1] + 70), 3.0, ">=", note="DIMM placeholder +/-70")
# lanced tabs: keep >= 3 mm of sheet to the divider ends and between neighbouring lances
spans = sorted([(y, y + LEDGE_LEN) for y in LEDGE_Y_RIGHT + LEDGE_Y_LEFT])
chk("lance_margin_rear_edge", DIV_Y1 - spans[-1][1], 3.0, ">=")
chk("lance_margin_front_edge", spans[0][0] - DIV_Y0, 3.0, ">=")
chk("lance_web_between_tabs", min(b[0] - a[1] for a, b in zip(spans, spans[1:])), 3.0, ">=")
chk("divider_to_backplane_face", BP_Y - DIV_Y1, 1.5, ">=")
cam = SL.cam_report()
chk("cam_assisted_seating_stroke", cam["stroke_at_disengage"], 2.0, ">=", note="before the hook leaves the window")
# deck stiffness (composite sandwich, rivet-connected), uniform load across the width
E = 200000.0
# flat floor (no hats): plate estimate, motherboard zone simply supported on skins / fan wall /
# rear panel, floor + board counted as separate plates (no standoff coupling = pessimistic)
D_floor = E * T ** 3 / (12 * (1 - 0.3 ** 2))
D_board = 20000.0 * PCB_T ** 3 / (12 * (1 - 0.15 ** 2))
q_mb = 40.0 / (W_IN * (D - T - FAN_WALL_Y))
sag = 0.00406 * q_mb * W_IN ** 4 / (D_floor + D_board)
chk("deck_sag_plate_estimate", sag, 2.0, "<=",
    note="40 N board+coolers+RAM, flat 1/32 floor + PCB as separate plates (accepted trade for no hats)")
chk("board_strain_from_sag_ue", 8 * sag / (D - T - FAN_WALL_Y) ** 2 * PCB_T / 2 * 1e6, 300.0, "<=", unit="ue",
    note="PCB bending strain from the floor sag (BGA concern starts ~500-1000 ue)")
chk("psu_on_skid_gap", (4.16 + REAR_DZ + 0.5) - (DECK_TOP + PSU_SKID_LAYERS * T), 0.0, ">=",
    note=f"PSU on {PSU_SKID_LAYERS} stacked strips")
chk("roof_flange_to_top_rail", TOP_RAIL_Z0 - (ROOF_Z + 8.0), BEND_TOL, ">=", note="roof slides/lowers under the rails")
chk("folded_divider_tab_to_rail", TOP_RAIL_Z0 - (ROOF_Z + 2 * T), 1.0, ">=")
# bay box as a beam (roof + deck flanges, dividers as webs)
I_cage = 2 * (BP_Y - 1) * T * ((ROOF_Z - DECK_TOP) / 2) ** 2
load = NR * NL * 9.0
chk("bay_box_deflection", 5 * (load / W_IN) * W_IN ** 4 / (384 * E * I_cage), 0.2, "<=", note="12 x 0.9 kg drives+sleds")
fails = [k for k, v in checks.items() if not v["ok"]]
log(f"arithmetic checks: {len(checks)} run, failing: {fails or 'none'}")

# ====================================================================== solid interference
inter = []
if not FAST:
    log("solid interference check (pairwise boolean, bbox-filtered)")
    expected = set()          # Rev C.1: every tab has a real slot
    flat_list = []
    for p in parts:
        if not p.collide:
            continue
        for i, s in enumerate(p.solids):
            flat_list.append((p.name, p.kind, i, s, s.bounding_box()))
    def bb_overlap(a, b, tol=0.01):
        return (a.min.X < b.max.X - tol and b.min.X < a.max.X - tol and a.min.Y < b.max.Y - tol and
                b.min.Y < a.max.Y - tol and a.min.Z < b.max.Z - tol and b.min.Z < a.max.Z - tol)
    n_pairs = 0
    for i in range(len(flat_list)):
        for j in range(i + 1, len(flat_list)):
            a, b = flat_list[i], flat_list[j]
            if a[0] == b[0] and a[1] == "buy":
                continue
            if not bb_overlap(a[4], b[4]):
                continue
            n_pairs += 1
            import assembly_check as _AC
            v = _AC._vol(a[3], b[3])        # None (empty) -> 0
            if not (v <= 0.05):
                inter.append(dict(a=f"{a[0]}[{a[2]}]", b=f"{b[0]}[{b[2]}]", volume_mm3=round(v, 3),
                                  expected=frozenset((a[0], b[0])) in expected))
    log(f"interference: {n_pairs} candidate pairs, {len(inter)} overlaps "
        f"({sum(1 for i in inter if not i['expected'])} unexpected)")

# ====================================================================== assembly feasibility
assembly = "skipped (--fast)"
if not FAST:
    import assembly_check as AC
    log("fastener clearance check (heads, nuts, thread tips)")
    fc = AC.fastener_check(parts)
    log(f"fasteners: {fc['envelopes']} envelopes, {len(fc['conflicts'])} conflicts")
    log("insertion-path check (BUILD.md sequence)")
    ins = AC.insertion_check(parts, uniq)
    for s_ in ins:
        log(f"  {'OK  ' if s_['ok'] else 'FAIL'} {s_['step']}" + ("" if s_['ok'] else f"  -> {s_['first_hit']}"))
    assembly = dict(fasteners=fc, insertion=ins,
                    ok=not fc["conflicts"] and all(s_["ok"] for s_ in ins))

# ====================================================================== STEP assembly
if not FAST:
    log("exporting STEP assembly")
    children = []
    for p in parts:
        if p.kind == "env":
            continue
        for i, s in enumerate(p.solids):
            s.label = f"{p.name}_{i+1}" if len(p.solids) > 1 else p.name
            try:
                s.color = Color(p.color)
            except Exception:       # noqa: BLE001
                pass
            children.append(s)
    asm = Compound(children=children)
    asm.label = "X10DRU_3U_RevC"
    export_step(asm, os.path.join(OUT["cad"], "X10DRU_3U_RevC_assembly.step"))

# ====================================================================== renders
log("rendering")
from render import Scene, annotate
def scene(filter_fn, tol=0.25):
    sc = Scene()
    for p in parts:
        if p.kind != "env" and filter_fn(p):
            for s in p.solids:
                sc.add(s, p.color, tol)
    return sc

no_lid = lambda p: p.name not in ("S05_lid", "S04_side_skin_L")
sc = scene(no_lid)
img, info = sc.render(-38, 28, 2000, 1250)
lab = [
    ("4 x 3 bay of 3.5in hot-swap sleds (printed PETG)", (60, 0, 50), (-30, -60)),
    ("Control panel: PWR / RST / UID buttons, 6 LEDs, 2 x USB", (W - 60, 0, 118), (30, -70)),
    ("3 x BPN-SAS-815TQ backplanes, 107.95 lane pitch", (300, 166, 101.5), (40, -80)),
    ("Backplane posts + bridge (angle)", (BP_X + BP_POST_FV[2], 172, 126), (-40, -70)),
    ("Fan bulkhead, 3 x NF-A12x25", (FAN_X[2], 213, 126), (40, -60)),
    ("NH-D9DX i4 3U coolers (2)", (COOLER_XY[1][0], COOLER_XY[1][1], 129.5), (40, -60)),
    ("Lid stiffeners: screwed to the lid, lift out with it", (221, BRIDGE_Y[1] + 9, 131.2), (-50, -60)),
    ("PSU bay: 2 x PWS-751P-1R", (400, 600, 46.5), (40, -50)),
    ("Rear panel: CSE-119UTS layout (R1)", (150, 692, 110), (-40, -50)),
    ("Flat floor (no hats); PSUs on stacked skids", (0.5, 560, 0.5), (-40, 40)),
    ("Rack ear from 3/4 angle", (W + 15, 0, 125), (40, -30)),
    ("Sled withdrawn, cam handle open", (lane_x(2) + 60, -40, ROW_BASE[1] + 20), (-60, 60)),
]
from render import annotate_numbered
annotate_numbered(img, "X10DRU-XLL 3U chassis - Rev C",
                  "Lid sheet and left skin hidden (lid stiffeners shown). Sheet = 1/32 in formed, frame = 3/4 x 1/8 angle, dark = PETG.",
                  lab, info, notes=("Rendered from the build123d B-rep solids; purchased parts are envelopes.",)
                  ).save(os.path.join(OUT["drawings"], "revC_assembly.png"))

sc_full = scene(lambda p: True)
img, info = sc_full.render(-30, 22, 1800, 1000)
annotate(img, "Rev C - enclosed", "Lid, both skins, rack ears. One sled shown withdrawn with its handle open.",
         [], info).save(os.path.join(OUT["drawings"], "revC_enclosed.png"))

img, info = sc_full.render(0, 0, 2000, 700, edge=True)
annotate(img, "Rev C - front elevation", "4 lanes x 3 rows at the 815TQ pitch; intake band and OEM-position control cluster at upper right.",
         [("PWR", (W - 55, 0, 116.2), (0, -60)), ("UID", (W - 85, 0, 116.2), (-40, -90)),
          ("USB x2", (W - 25, 0, 115.5), (40, -60)), ("status LEDs", (W - 107, 0, 116), (-80, -110)),
          ("fixed 5 x 3 grille", (60, 0, 30), (0, 120)), ("handle bar below", (40, 0, 12), (-120, 95)),
          ("red release latch", (110, 0, 14), (40, 160))],
         info).save(os.path.join(OUT["drawings"], "revC_front.png"))

img, info = sc_full.render(180, 0, 2000, 700)
annotate(img, "Rev C - rear elevation", "R1 (CSE-119UTS / LL1) aperture set mirrored into the 443 mm body; exhaust slots above.",
         [], info).save(os.path.join(OUT["drawings"], "revC_rear.png"))

sc_top = scene(lambda p: p.name not in ("S05_lid",))
img, info = sc_top.render(0, 90, 1400, 2000)
annotate(img, "Rev C - plan, lid removed", "Front at the bottom. Lid bridges, fan wall, BP posts and PSU bay.", [], info
         ).save(os.path.join(OUT["drawings"], "revC_plan.png"))

# single sled close-up
ss = Scene()
from build123d import Location
ss.add(uniq["body"], CH.C_PRINT, 0.05)
ss.add(SL.handle(SL.HANDLE_MAX_DEG), CH.C_HANDLE, 0.05)
ss.add(uniq["latch"], CH.C_LATCH, 0.05)
ss.add(uniq["spine"], "#4a5056", 0.05)
img, info = ss.render(-35, 30, 1600, 1100)
annotate(img, "P01-P04 printed sled (PETG)", f"{SW:.2f} wide x {BEZEL_H:.0f} high bezel; handle shown {SL.HANDLE_MAX_DEG:.0f} deg (fully) open; drive omitted.",
         [("pivot: M3 pin", (SL.PIVOT[0], SL.PIVOT[1], BEZEL_H), (-60, -80)),
          ("cam hook -> divider window", (-1.0, 5.0, 15.5), (-80, 80)),
          ("release latch", (SW - 8, 0, 14), (-60, 120)),
          ("2 x 1 mm fibre spine", (SW - 3, 80, SL.SPINE_TOP), (60, -60)),
          ("LED pickup block", (100.5, 160, 20), (60, -40)),
          ("#6-32 FH countersinks", (0, SL.SCREW_Y[1], SL.SCREW_Z), (90, 70))],
         info, notes=(f"Print: body upright on the ribs; handle face-down; latch & spine flat. "
                      f"Body {print_rows[0]['petg_g']} g PETG.",)).save(os.path.join(OUT["drawings"], "revC_sled.png"))

# bay detail: true section through the middle of lane 1 (x = 165)
from geom import box as _box
clipper = _box(-30, 165, -60, 205, -1, 140)
sb = Scene()
keep = ("S09", "S10", "S08", "S01", "S02", "S03", "S07", "S04_side_skin_L", "A09_rack_ear_L", "A01_top_rail_L",
        "A04", "A05", "A06_BP_end_post_L", "S15", "P0", "BPN")
for p in parts:
    if not p.name.startswith(keep):
        continue
    for s in p.solids:
        bb = s.bounding_box()
        if bb.min.X > 165 or bb.min.Y > 205:
            continue
        piece = s if (bb.max.X <= 165 and bb.max.Y <= 205) else (s & clipper)
        if piece is None or piece.volume < 1e-3:
            continue
        sb.add(piece, "#c7ccd1" if p.name.startswith("HDD") else p.color, 0.08)
img, info = sb.render(52, 24, 1900, 1200)
annotate_numbered(img, "Bay detail - section through lane 1",
                  "Cut at x = 165 mm (mid-lane). Row 0 on the floor, rows 1-2 on lanced tabs; no screws in the bay.",
                  [("Lanced ledge tab under each sled wall (2.2 mm)", (DIV_X[1] + 1.2, LEDGE_Y_RIGHT[1] + 7, ROW_BASE[1] - 0.2), (60, 60)),
                   ("Divider front with cam-hook window (2 mm ligament)", (DIV_X[1], 1.0, ROW_BASE[2] + 15), (-60, -70)),
                   ("Next row's tabs also hold the sled below down", (DIV_X[1] + 1.2, LEDGE_Y_RIGHT[2] + 7, ROW_BASE[2] - 0.2), (60, -60)),
                   ("815TQ board on padded posts; clip seat + lip per gap", (BP_X + BP_POST_FV[0], BP_Y - 0.2, bp_z0(1) - 1.4), (70, 40)),
                   ("Divider top tabs pass the roof and fold flat (no screws)", (DIV_X[1], CH.DIV_TAB_Y_TOP[1], ROOF_Z + T), (40, -60)),
                   ("Cage roof; intake band + controls above", (100, 60, ROOF_Z + T), (-40, -60)),
                   ("Flat floor: row 0 slides on it; divider tabs in floor slots", (160, 120, DECK_TOP), (60, 40))],
                  info).save(os.path.join(OUT["drawings"], "revC_bay_detail.png"))

# ====================================================================== BOM / reports
log("writing BOM and reports")
bom = []
for r in print_rows:
    q = NR * NL
    bom.append(dict(item=r["part"], qty=q, category="print", spec=f"PETG, {r['bbox_mm']}",
                    note=f"{r['petg_g']} g each"))
for r in flat_rows:
    bom.append(dict(item=r["part"], qty=r["qty"], category=f"sheet {r['gauge']}", spec=f"flat {r['flat_w']} x {r['flat_h']}",
                    note=r["note"]))
for r in angle_rows:
    bom.append(dict(item=r["part"], qty=r["qty"], category="angle 3/4x3/4x1/8", spec=f"{r['length_mm']} mm",
                    note=r["note"]))
def _slots(name):
    fl = FLATS[name]
    return sum(1 for h in fl["holes"] if len(h) > 2 and h[2] == "slot")


def hp(prefix):
    return sum(_slots(r["part"]) * r["qty"] for r in flat_rows if r["part"].startswith(prefix))


lid_holes = sum(1 for f in SPECS["S05_lid"].features if f[0] == "circle")
n_s15 = len(CH.bp_clip_screws())
# ---- joint schedule (Rev C.1).  Tab-locked joints have NO fasteners: ----------------------
tab_locked = [
    ("T01", "Dividers -> floor (bottom tabs in slots) and -> roof (top tabs through slots, folded flat)",
     sum(1 for r in CH.SLOT_REPORT if r["part"].startswith(("S09", "S10", "S11")))),
    ("T02", "Fan wall -> floor (bottom tabs in slots)", sum(1 for r in CH.SLOT_REPORT if r["part"].startswith("S12"))),
    ("T03", "PSU divider -> floor (bottom tabs) and -> PSU cage top (top tongues folded)",
     sum(1 for r in CH.SLOT_REPORT if r["part"].startswith("S13"))),
]
joints = [
    # id, joint, qty, rivet version, screw version, access
    ("J01", "S01 floor side flanges -> side skins", hp("S01"), "1/8 dome rivet, head outside",
     "M3x6 button outside + washer + plain M3 nut inside, threadlocker", "inside, before the bay"),
    ("J07", "S07 band bottom flange -> roof (mid-lane 0-2); top flange ends -> rails", hp("S07"), "1/8 rivet",
     "bottom: M3x6 wafer head under the roof + washer + nut on the flange; top: M3x6 button into tapped rail", "before the sleds"),
    ("J09", "S06 rear panel side flanges -> skins", hp("S06"), "1/8 rivet",
     "M3x6 button outside + washer + nut inside", "inside, before the motherboard"),
    ("J10", "S14 PSU-cage side flange -> right skin", hp("S14"), "1/8 rivet",
     "M3x6 button outside + washer + nut inside", "before the PSUs"),
]
always_screw = [
    ("J03", "Skins -> A01 front top rails (z 116, y 30-150)", len(CH.J03_Y) * 2, "M3x6 button into tapped rail web", "outside"),
    ("J04", "Skins -> A06/A07 posts", len(CH.J04_Y) * len(CH.J04_Z) * 2, "M3x6 button into tapped post leg", "outside"),
    ("J11", "Lid -> front rails, A04 BP bridge, A03 rear rail (tapped) + fan-wall top flange (speed nuts)",
     lid_holes - 3 * len(BRIDGE_Y), "M3x6 button", ""),
    ("J12", "Lid -> its own A02 stiffeners (lid assembly)", 3 * len(BRIDGE_Y), "M3x6 button into tapped stiffener", ""),
    ("J13", "A11 clip angles: A03/A04 ends (M3 to the skin under the lid flange, M4 to the bridge web), BP post feet (M4 to post, M3 wafer to floor)",
     2 * CH.clip_angles(), "M3x8 button + nyloc / M4x10 + nyloc / M4x6 into tapped A03 / M3x4 wafer + nut", ""),
    ("J14", "Fan wall -> fan posts", 6, "M4x10 + nyloc", ""),
    ("J15", "Rack ears -> tapped front top rail (z 116 / 125)", 4, "M5x10 into tapped rail", ""),
    ("J16", "Backplane clips S15/S15b -> tapped posts (row by row, from the front, BEFORE the bay)", n_s15,
     "M3x4 wafer head (<= 1.0 mm) into the tapped post", "driven before the board above goes in; the head then sits in the 1.2 mm PCB-to-clip gap"),
    ("J17", "Motherboard: M3x8 F-F standoffs on the floor", 15,
     "M3x4 wafer from below (head <= 1 mm) + M3x6 pan through the board", "standoff holes transfer-drilled (M02)"),
    ("J18", "PSU skids: 4 stacked strips per skid, 4 skids", 8,
     "M3x3 wafer from below + DIN 439 M3 low nut recessed in the upper layers", "tip stays under the PSU"),
    ("J19", "Control bracket, card clamps", 12, "M3x8 + nut", ""),
]
with open(os.path.join(HERE, "fastening_schedule.csv"), "w", newline="") as f:
    wr = csv.writer(f)
    wr.writerow(["id", "joint", "qty", "RIVET version", "SCREW version", "access / note"])
    for j_ in tab_locked:
        wr.writerow([j_[0], j_[1], j_[2], "tab-and-slot, no fastener", "tab-and-slot, no fastener",
                     "waterjet slots set the position" + ("; fold the top tabs flat with pliers" if j_[0] != "T02" else "")])
    for j_ in joints:
        wr.writerow(j_)
    for j_ in always_screw:
        wr.writerow([j_[0], j_[1], j_[2], j_[3], j_[3], (j_[4] + "; " if j_[4] else "") + "screwed in both versions"])
n_joint = sum(j_[2] for j_ in joints)
n_screws_total = n_joint + sum(j_[2] for j_ in always_screw)
q = {j_[0]: j_[2] for j_ in joints + [(a[0], a[1], a[2]) for a in always_screw]}
common_hw = [
    ("#6-32 x 3/16 in 82 deg flat-head screw", 4 * NR * NL + 8, "drive side screws"),
    ("M3 x 8 hex standoff F-F, steel", 15, "motherboard (J17)"),
    ("M3 x 4 wafer / ultra-low-head screw (head <= 1.0 mm)", int((15 + n_s15 + 4) * 1.1),
     "J17 standoffs from below, J16 backplane clips, J13 post feet (+10%)"),
    ("M3 x 3 wafer / ultra-low-head screw", 10, "J18 PSU skids, from below"),
    ("M3 low hex nut DIN 439 (1.8 mm)", 10, "J18 PSU skids (recessed)"),
    ("M3 x 6 pan screw", 15, "motherboard to standoffs (#6 board holes)"),
    ("M3 x 16 screw + nyloc (handle pivot)", NR * NL, "or 3 mm shoulder pin"),
    ("M2 x 6 self-tapping screw", 5 * NR * NL, "latch (2) + spine (3) per sled"),
    ("1.0 mm PMMA end-glow optical fibre", round(NR * NL * 2 * 0.2, 1), "metres; 2 per sled"),
    ("M3 x 6 button-head screw (into tapped angle)", q["J03"] + q["J04"] + q["J11"] + q["J12"] + 2,
     "J03, J04, J07 top, J11, J12"),
    ("M3 speed nut (U-clip) for 0.8 mm sheet", 3, "fan-wall top flange, lid screws"),
    ("M3 x 8 screw + nut", q["J19"], "J19: control bracket, card clamps"),
    ("M4 x 10 screw + nyloc", 2 + 4 + 6, "J13 A04-end clips and post feet, J14 fan wall"),
    ("M3 x 8 button screw + M3 nyloc", 4, "J13 bridge-end clips to the skins"),
    ("M4 x 6 button screw", 2, "J13 A03-end clips into the tapped rear rail"),
    ("M3 plain nut (for J13 post feet)", 4, ""),
    ("M5 x 10 screw", 4, "J15 rack ears into the tapped rail"),
    ("M3 tap + 2.5 mm drill; M4 tap + 3.3 mm drill; M5 tap + 4.2 mm drill", 1, "tapping the angle"),
    ("hand seamer (sheet-metal folding pliers) + smooth-jaw pliers", 1, "perforated folds, 4 mm lips, folding tabs"),
    ("insulating pad 2 mm (PCB to post), notched at the clips", 4 * NR, "e.g. silicone/Nomex, component-free land"),
    ("12 mm momentary pushbutton, metal, NO", 1, "PWR (JF1 PWR_ON)"),
    ("7 mm momentary pushbutton, NO", 2, "RST (recessed), UID"),
    ("3 mm LED + panel clip (green x4, amber/red x1, blue x1)", 6, "JF1 LEDs; series resistor 330 ohm if JF1 pin is unbuffered"),
    ("dual USB-A panel jack to 2x5 2.54 mm header cable", 1, "board header USB3/4 (USB 2.0 pinout)"),
    ("2x10 2.54 mm IDC/Dupont housing + wire", 1, "JF1 front-panel harness"),
    ("BPN-SAS-815TQ backplane", 1, "THIRD board for the new 4x3 bay (two already owned)"),
    ("4-pin peripheral power cable for backplane", 1, "third JPW connector (JPW19/21/22/23 on board)"),
    ("SATA cables (4) or SFF-8643 to 4 x SATA forward breakout", 1, "row 3; see BUILD.md wiring"),
    ("light machine oil / rust preventive", 1, "waterjet-cut mild steel: dry and oil the same day"),
]
rivet_hw = [("1/8 in steel blind rivet, dome head, grip 1.6-3.2 mm + backup washers", int(n_joint * 1.15), "J01, J07, J09, J10 (+15%)"),
            ("hand rivet tool + 3.4 mm (#29/#30) drill", 1, "")]
n_btn_nut = q["J01"] + q["J09"] + q["J10"]
screw_hw = [
    ("M3 x 6 button-head screw (ISO 7380)", int(n_btn_nut * 1.1), "J01, J09, J10 (+10%)"),
    ("M3 x 6 wafer / ultra-low-head screw (head <= 1.0 mm)", 4, "J07 bottom"),
    ("M3 plain hex nut", int((n_btn_nut + 3) * 1.1), "through-joints"),
    ("M3 flat washer, 7 mm OD", int((n_btn_nut + 3) * 1.1), "over every flange slot (nut side)"),
    ("medium-strength threadlocker (blue)", 1, "on every plain nut"),
    ("2 mm hex key + 5.5 mm nut driver", 1, ""),
]
for name, qn, note in common_hw:
    bom.append(dict(item=name, qty=qn, category="hardware/purchase (both versions)", spec="", note=note))
for name, qn, note in rivet_hw:
    bom.append(dict(item=name, qty=qn, category="hardware: RIVET version", spec="", note=note))
for name, qn, note in screw_hw:
    bom.append(dict(item=name, qty=qn, category="hardware: SCREW version", spec="", note=note))
with open(os.path.join(HERE, "bom.csv"), "w", newline="") as f:
    wr = csv.DictWriter(f, fieldnames=["item", "qty", "category", "spec", "note"])
    wr.writeheader()
    wr.writerows(bom)
# shopping list for the chosen fastening version: stock + common + that version's hardware
shop = [dict(item=f"steel sheet {g}, {lab} in", qty=k, category="stock", spec=f"${next(cc[3] for cc in SHEET_CATALOG if cc[0] == lab):.2f} each",
             note=f"cheapest stocked combination that nests all parts incl. the fit test ({sheet_mass[g]} kg of chassis parts); see drawings/revC_sheet_nesting.png")
        for g in GAUGES for lab, k in purchase[g]["buy"].items() if k]
shop.append(dict(item="angle 3/4 x 3/4 x 1/8 in, 8 ft", qty=len(bars), category="stock", spec="steel or aluminium",
                 note=f"{total_angle / 1000:.2f} m cut; see cut/angle_stock_layout.csv"))
shop += [b for b in bom if b["category"].startswith("hardware") and
         ("both" in b["category"] or FASTENING.upper() in b["category"])]
with open(os.path.join(HERE, f"shopping_list_{FASTENING}_version.csv"), "w", newline="") as f:
    wr = csv.DictWriter(f, fieldnames=["item", "qty", "category", "spec", "note"])
    wr.writeheader()
    wr.writerows(shop)

report = dict(revision="C", generated_by="build_all.py", fabrication_release=False,
              params=dict(W=W, D=D, H=H, lanes=NL, rows=NR, lane_pitch=PITCH, row_pitch=ROW_P,
                          sled_width=round(SW, 3), bezel_height=BEZEL_H, deck_top=round(DECK_TOP, 3),
                          cooler_top=round(COOLER_TOP, 3), lid_inside=round(LID_IN, 3)),
              arithmetic_checks=checks,
              assembly=assembly,
              fastening=dict(joints_rivet_or_screw=n_joint, screws_total=n_screws_total,
                             tab_locked=[dict(id=a, joint=b, tabs=n) for a, b, n in tab_locked],
                             schedule="fastening_schedule.csv"),
              waterjet=dict(machine=WJ_MACHINE, kerf_mm=WJ_KERF, part_tol_mm=WJ_PART_TOL, min_hole_mm=WJ_MIN_HOLE,
                            min_web_mm=WJ_MIN_WEB, findings=dfm_fail, perforation_slots=n_perf,
                            micro_tab_parts=[r["part"] for r in dfm_rows if r["rule"] == "micro_tab"],
                            mate_holes=CH.MATE_REPORT, tab_slots=CH.SLOT_REPORT), interference=inter if not FAST else "skipped (--fast)",
              cam=cam, printed=print_rows,
              sheets=dict(purchase={g: {k: v for k, v in purchase[g].items()} for g in GAUGES},
                          steel_kg=sheet_mass, catalog=SHEET_CATALOG, parts=len(flat_rows)),
              angle=dict(pieces=len(cuts), total_m=round(total_angle / 1000, 2), bars_8ft=len(bars)))
json.dump(report, open(os.path.join(OUT["reports"], "checks.json"), "w"), indent=1, default=str)
failed = [f"arithmetic: {k}" for k, v in checks.items() if not v["ok"]]
failed += [f"waterjet DFM: {r['part']} {r['rule']}" for r in dfm_fail]
failed += [f"interference: {i['a']} x {i['b']}" for i in inter if not i["expected"]]
if isinstance(assembly, dict) and not assembly["ok"]:
    failed.append("assembly: fastener conflicts or a blocked insertion step")
if failed:
    log(f"FAIL: {len(failed)} check(s) failed, see reports/checks.json")
    for f_ in failed:
        log(f"  {f_}")
    sys.exit(1)
log("done: all checks pass")
