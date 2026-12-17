"""Regenerate every Rev C output from params.py.

    python build_all.py            # everything (about 3-6 minutes)
    python build_all.py --fast     # skip the solid interference check and STEP assembly
    python build_all.py --variant printed   # the printed build option (params.VARIANTS), written to
                                            # variants/printed/; the fit-test kit is shared and comes from metal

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
if "--variant" in sys.argv:                 # before params is imported: chassis.py reads it there too
    os.environ["REVC_VARIANT"] = sys.argv[sys.argv.index("--variant") + 1]

from params import *          # noqa: F401,F403
import params as PR
from repro import pin_step
import chassis as CH
import sled as SL
from build123d import Compound, export_step, export_stl, Color

OUTROOT = HERE if VARIANT == "metal" else os.path.join(HERE, "variants", VARIANT)   # Rev C.4 build options
METAL = VARIANT == "metal"                  # only the metal build writes the shared fit-test kit
OUT = {k: os.path.join(OUTROOT, k) for k in ("cad", "print", "cut", "drawings", "reports")}
for p in OUT.values():
    os.makedirs(p, exist_ok=True)
FAST = "--fast" in sys.argv
CHECKS_ONLY = "--checks-only" in sys.argv   # arithmetic + DFM checks, then stop (test_build_all.py)
FAST = FAST or CHECKS_ONLY
t0 = time.time()


def log(msg):
    print(f"[{time.time() - t0:6.1f}s] {msg}", flush=True)


# ====================================================================== build
log("building solids")
parts, uniq = CH.build(open_lane=(1, 2))
log(f"{len(parts)} part records, {sum(len(p.solids) for p in parts)} solids")

# ====================================================================== printed parts
log("exporting printed parts")
# Rev C.2: the PSU skids are printed; Rev C.3 adds the PCIe card clamps (the drive trays are Supermicro OEM;
# fit-test prints: print_fit.py). Material per part prefix: params.PRINT_MATERIAL.
DENSITY = {"PETG": 1.27, "PETG-GF": 1.35, "PA612-CF": 1.12}   # g/cm3 [EST]


def print_material(name):
    return PRINT_MATERIAL[name[:3]]



printed = {p.name: p.extra["print_solid"] for p in parts if p.kind == "print"}
print_qty = {p.name: p.qty for p in parts if p.kind == "print"}
for f_ in os.listdir(OUT["print"]):
    if f_.startswith(("P01_", "P02_", "P03_", "P04_")) or (f_.startswith("P") and f_.split(".")[0] not in printed):
        os.remove(os.path.join(OUT["print"], f_))
print_rows = []
for name, s in printed.items():
    export_stl(s, os.path.join(OUT["print"], f"{name}.stl"), tolerance=0.02, angular_tolerance=0.15)
    export_step(s, os.path.join(OUT["print"], f"{name}.step"))
    pin_step(os.path.join(OUT["print"], f"{name}.step"))
    bb = s.bounding_box()
    print_rows.append(dict(part=name, qty=print_qty[name], volume_cm3=round(s.volume / 1000, 2),
                           material=print_material(name),
                           mass_g=round(s.volume / 1000 * DENSITY[print_material(name)], 1),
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
for _f in (_glob.glob(os.path.join(HERE, "fit-test", "cut", "*")) if METAL else []):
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
# S15 / S15b are generated from the parameters with the bend deduction (review V08). The S16 card-clamp
# strips became printed bars in Rev C.3 (P06, chassis.card_clamp_solid).
from sheetpart import strip_flat
CLIP_SEGS = (CH.CLIP_BASE + T / 2, BP_T + BP_PAD + T, 2.2 + T / 2)   # base, tongue, lip: outside lengths
CLIP_SLOT_V = CH.CLIP_BASE - CH.CLIP_SCREW                            # slot centre from the base's free edge
clip_slot = ("poly", [(4.3, CLIP_SLOT_V - 3.0), (7.7, CLIP_SLOT_V - 3.0), (7.7, CLIP_SLOT_V + 3.0), (4.3, CLIP_SLOT_V + 3.0)])
clip, CLIP_BC, _ = strip_flat(12.0, CLIP_SEGS, ("UP", "DOWN"))
clip["holes"].append(clip_slot)
size = write_flat("S15_BP_clip", clip, 12, "bp clip")
flat_rows.append(row("S15_BP_clip", 12, size, clip, SHELL,
                     "Gaps 1-3 (Z-clip): base stands above the tongue behind the upper board; M3 x 4 wafer into the tapped post, driven from the front before the upper board goes in; lip holds the lower board. Fold in a vise."))
if not BP0_ON_FLOOR:
    seat, _, _ = strip_flat(12.0, CLIP_SEGS[:2], ("UP",))
    seat["holes"].append(clip_slot)
    size = write_flat("S15b_BP_seat", seat, 4, "bp seat")
    flat_rows.append(row("S15b_BP_seat", 4, size, seat, SHELL,
                         "Under row 0: seat tongue only, fitted base-up (a lip would hit the SATA housings). Fold in a vise."))
else:                   # the bottom 815TQ stands on the floor on Kapton: no seats
    for f_ in ("S15b_BP_seat.dxf", "S15b_BP_seat.svg"):
        if os.path.exists(os.path.join(OUT["cut"], f_)):
            os.remove(os.path.join(OUT["cut"], f_))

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
fit_items = {}                       # gauge -> [(name, w, h)]: one block per gauge (review S01)
for name in [n for n in FLATS if n.startswith("FIT:")]:
    fl = FLATS[name]
    xs = [q[0] for q in fl["outline"]]; ys = [q[1] for q in fl["outline"]]
    g_ = GAUGE[next((sp.t for sp in FT.specs if "FIT:" + sp.name == name), T)]
    fit_items.setdefault(g_, []).append((name, max(xs) - min(xs), max(ys) - min(ys)))
FIT_BLOCKS = {}                      # gauge -> ((w, h), packing)
for g_, its in fit_items.items():
    pin = FIT_BLOCK_PIN.get(g_)
    if pin:                          # review S02: once RUN 1 is cut the block must not move or grow
        pk_ = NEST.pack(its, [("B", pin[0], pin[1])], FIT_GAP, 0.0)
        if pk_ is None:
            raise SystemExit(f"the {g_} fit-test parts no longer fit the pinned {pin[0]:.0f} x {pin[1]:.0f} block "
                             f"(FIT_BLOCK_PIN): RUN 2 would be nested against the wrong keep-out")
        FIT_BLOCKS[g_] = ((float(pin[0]), float(pin[1])), pk_)
    else:
        FIT_BLOCKS[g_] = NEST.block(its, FIT_GAP)
    if g_ not in GAUGES:
        GAUGES.append(g_)
MULTI_FIT = len(FIT_BLOCKS) > 1
purchase = {}
nest = []
sheet_labels = []          # (label, W, H)
fit_sheets = {}            # gauge -> sheet number that carries its RUN 1 block
for g in GAUGES:
    items = [(r["part"], r["flat_w"], r["flat_h"]) for r in flat_rows if r["gauge"] == g for _ in range(r["qty"])]
    rsv = FIT_BLOCKS[g][0] if g in FIT_BLOCKS else None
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
        fit_sheets[g] = len(sheet_labels)
        for pl in FIT_BLOCKS[g][1]["placements"]:
            nest.append(dict(sheet=fit_sheets[g], gauge=g, sheet_type=best["sheets"][-1][0], part=pl["part"],
                             x=round(pl["x"] + SHEET_EDGE, 2), y=round(pl["y"] + SHEET_EDGE, 2), w=pl["w"], h=pl["h"],
                             rotated=pl["rotated"], run=1))


def _gtag(g):
    return ("_" + g.split()[0].replace("/", "-")) if MULTI_FIT else ""


def _keepout(g):
    b = FIT_BLOCKS[g][0]
    return (SHEET_EDGE, SHEET_EDGE, SHEET_EDGE + b[0], SHEET_EDGE + b[1])


FIT_SHEET_GAUGE = {s: g for g, s in fit_sheets.items()}
cut_runs = []


def write_cut_run(sheet, gauge, stage, filename, label, width, height, rows, **options):
    WJ.write_sheet(os.path.join(WJ_DIR, filename), label, width, height, rows, FLATS, **options)
    cut_runs.append((stage, sheet, gauge, filename))


for k, (lab_s, Wd, Ht) in enumerate(sheet_labels):
    stem = f"SHEET_{k + 1}_{lab_s.split(': ')[1].split()[0]}"
    rows_k = [n for n in nest if n["sheet"] == k + 1]
    if k + 1 in FIT_SHEET_GAUGE:
        g = FIT_SHEET_GAUGE[k + 1]
        write_cut_run(k + 1, g, "fit test", stem + "_RUN1_fit_test.dxf", lab_s + " - RUN 1: fit-test block only",
                       Wd, Ht, [n for n in rows_k if n["run"] == 1])
        write_cut_run(k + 1, g, "production", stem + "_RUN2.dxf", lab_s + " - RUN 2: after the fit test", Wd, Ht,
                       [n for n in rows_k if n["run"] == 2],
                       keepout=_keepout(g) + ("RUN 1 (fit test) - already cut, do not cut",))
    else:
        write_cut_run(k + 1, rows_k[0]["gauge"], "production", stem + ".dxf", lab_s, Wd, Ht, rows_k)
with open(os.path.join(OUT["cut"], "waterjet_runs.csv"), "w", newline="") as run_file:
    writer = csv.writer(run_file, lineterminator="\n")
    writer.writerow(("stage", "sheet", "gauge", "waterjet_file"))
    writer.writerows(sorted(cut_runs))

# each block on its own (origin = block corner) for cutting from an offcut, in fit-test/cut too
for g, ((bw, bh), _pk) in FIT_BLOCKS.items():
    _blk = [dict(n, x=round(n["x"] - SHEET_EDGE, 2), y=round(n["y"] - SHEET_EDGE, 2))
            for n in nest if n["run"] == 1 and n["gauge"] == g]
    _blk_name = f"FIT_BLOCK{_gtag(g)}_{bw:.0f}x{bh:.0f}.dxf"
    for d_ in (WJ_DIR,) + ((os.path.join(HERE, "fit-test", "cut"),) if METAL else ()):
        WJ.write_sheet(os.path.join(d_, _blk_name), f"Fit-test block {bw:.0f} x {bh:.0f} mm {g} "
                       f"(add {SHEET_EDGE} mm margin each side)", bw, bh, _blk, FLATS)
    log(f"fit-test block {g}: {bw:.0f} x {bh:.0f} mm ({len(fit_items[g])} parts"
        f"{', pinned' if FIT_BLOCK_PIN.get(g) else ', NOT pinned: pin it in FIT_BLOCK_PIN once RUN 1 is cut'}) "
        f"in the lower-left corner of sheet {fit_sheets[g]}: cut first as RUN 1")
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
    _fg = FIT_SHEET_GAUGE.get(len(sheet_ox))
    dr.text((ox, 80 + Ht * S + 8), lab_s + ("   (orange = RUN 1, fit test, cut first)" if _fg else ""),
            fill=(60, 60, 60), font=_font(22))
    if _fg:
        ko = _keepout(_fg)
        dr.rectangle([ox + ko[0] * S, 80 + ko[1] * S, ox + ko[2] * S, 80 + ko[3] * S],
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

J07_Y = next(fp["outer"][1] for fp in SPECS["S07_front_band"].flange_hole_points() if fp["edge"] == "S")
# ====================================================================== geometric checks
# ====================================================================== joints and hardware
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
    ("T03", "PSU divider S13 + right guide S18 -> floor (bottom tabs) and -> PSU cage top (top tongues folded)",
     sum(1 for r in CH.SLOT_REPORT if r["part"].startswith(("S13", "S18")))),
]
tab_locked = [t_ for t_ in tab_locked if t_[2]]     # printed variant: no S13/S18 (T03)
joints = [
    # id, joint, qty, rivet version, screw version, access
    ("J01", "S01 floor side flanges -> side skins", hp("S01"), "1/8 dome rivet, head outside",
     "M3x5 button outside + washer + plain M3 nut inside, threadlocker (x5: a longer tip reaches the outer divider)", "inside, before the bay"),
    ("J07", "S07 band bottom flange -> roof (beside each divider: the bay hangs from it); top flange ends -> rails", hp("S07"), "1/8 rivet",
     "bottom: M3x6 wafer head under the roof + washer + nut on the flange; top: M3x4 button into tapped rail (a 6 mm tip reaches the lid)", "before the trays"),
    ("J21", "S08 roof side flanges -> skins (the bay hangs from the skins as well as the band)", hp("S08"), "1/8 rivet",
     "M3x5 button outside + washer + plain M3 nut inside, threadlocker (x5: tip clear of the outer divider)", "from above, before the lid"),
    ("J09", "S06 rear panel side flanges -> skins", hp("S06"), "1/8 rivet",
     "M3x5 button outside + washer + nut inside; one of them gets an internal-tooth washer under the head "
     "(chassis bond, power review E8)", "inside, before the motherboard"),
    ("J10", "S14 PSU-cage side flange -> right skin", hp("S14"), "1/8 rivet",
     "M3x5 button outside + washer + nut inside", "before the PSUs") if METAL else
    ("J10", "Printed P07 PSU cage -> right skin", len(CH.psu_cage_screws()), "M3x5 button (not a rivet: plastic)",
     "M3x5 button outside, plain M3 nut dropped into the cage's slot from the top (no washer, no wrench)",
     "drop the nuts in before lowering the cage"),
]
always_screw = [
    ("J03", "Skins -> A01 front top rails (z 116, y 30-150)", len(CH.J03_Y) * 2, "M3x5 button into tapped rail web", "outside"),
    ("J04", "Skins -> A06/A07 posts", len(CH.J04_Y) * len(CH.J04_Z) * 2, "M3x5 button into tapped post leg", "outside"),
    ("J11", "Lid -> front rails, A04 BP bridge, A03 rear rail (tapped) + fan-wall top flange (speed nuts)",
     lid_holes - 3 * len(BRIDGE_Y), "M3x6 wafer (head <= 1.0 mm, keeps the 3U height)", ""),
    ("J12", "Lid -> its own A02 stiffeners (lid assembly)", 3 * len(BRIDGE_Y), "M3x6 wafer into tapped stiffener", ""),
    ("J13", "A11 clip angles: A03/A04 ends (M3 to the skin under the lid flange, M4 to the bridge web), BP post feet (M4 to post, M3 wafer to floor)",
     2 * CH.clip_angles(), "M3x8 button + nyloc / M4x10 + nyloc / M4x6 into tapped A03 / M3x4 wafer + nut", ""),
    ("J14", "Fan wall -> fan posts", 6, "M4x10 + nyloc", ""),
    ("J15", "Rack ears -> tapped front top rail (2 per ear, top)", 2 * len(EAR_BOLT_Z), f"M{EAR_BOLT_M}x8 flat head (countersunk in the ear) into tapped rail", "after the rails"),
    ("J15b", "Rack ears -> skins (3 per ear, lower)", 2 * len(EAR_LOW_Z),
     "M4x8 flat head (countersunk in the ear) + washer + DIN 439 low nut inside the skin (x8: a longer tip reaches the tray path)", "with the skins, BEFORE the bay (nuts unreachable later)"),
    ("J20", "Rear panel top edge -> A03 rear rail web (tapped)", len(CH.REAR_TOP_X), "M3x5 button into tapped A03", "after A03"),
    ("J16", "Backplane clips S15" + ("" if BP0_ON_FLOOR else "/S15b") + " -> tapped posts (row by row, from the front, BEFORE the bay)", n_s15,
     "M3x4 wafer head (<= 1.0 mm) into the tapped post", "driven before the board above goes in; the head then sits in the 1.2 mm PCB-to-clip gap"),
    ("J17", "Motherboard: M3x8 F-F standoffs on the floor", 15,
     "M3x4 wafer from below (head <= 1 mm) + M3x6 pan through the board",
     "standoff holes cut from params.MB_HOLES once M02 is measured (transfer-drilled until then)"),
    ("J19", "Control bracket, printed card clamps (P06 x2, P09 LP clamp-duct)" if METAL else
     "Printed card clamps (P06 x2, P09 LP clamp-duct; P08 control bracket: held by the switch nuts)", 12 if METAL else 6,
     "M3x8 button + nyloc (same screw as the J13 skin clips)",
     "card clamps: head outside the rear panel, the nyloc pressed into the bar's hex pocket (no wrench behind the cards)"),
]
with open(os.path.join(OUTROOT, "fastening_schedule.csv"), "w", newline="") as f:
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
    ("Supermicro 3.5in hot-swap drive tray, red push-button release (MCP-220-00075-0B family)", NR * NL,
     "user's own OEM trays; drive screws come with them"),
    ("M3 x 8 hex standoff F-F, steel", 15, "motherboard (J17)"),
    ("M3 x 4 wafer / ultra-low-head screw (head <= 1.0 mm)", int((15 + n_s15 + 4) * 1.1),
     "J17 standoffs from below, J16 backplane clips, J13 post feet (+10%)"),
    ("M3 x 6 pan screw", 15, "motherboard to standoffs (#6 board holes)"),
    ("M3 x 5 button-head screw (into tapped angle)", q["J03"] + q["J04"] + q["J20"],
     "J03, J04, J20 (Rev C.3: one button length for every sheet joint, x6 retired)"),
    ("M3 x 4 button-head screw (into tapped rail)", 2, "J07 top: a 6 mm tip would reach the lid"),
    ("M3 x 6 wafer / ultra-low-head screw (head <= 1.0 mm)", q["J11"] + q["J12"], "J11, J12 lid (keeps the 3U height)"),
    ("M3 speed nut (U-clip) for 0.8 mm sheet", 3, "fan-wall top flange, lid screws"),
    ("M4 x 10 screw + nyloc", 2 + 4 + 6, "J13 A04-end clips and post feet, J14 fan wall"),
    ("M3 x 8 button screw + M3 nyloc", 4 + q["J19"], "J13 bridge-end clips to the skins, J19 control bracket and card clamps"),
    ("M4 x 6 button screw", 2, "J13 A03-end clips into the tapped rear rail"),
    ("M3 plain hex nut (J13 post feet)", 4, "same nut as the screw-version through-joints"),
    *([(f"M{EAR_BOLT_M} x 8 flat-head screw, 90 deg (ISO 10642)", q["J15"], "J15 rack ears into the tapped rail, flush in the ear")]
      if EAR_BOLT_M != 4 else []),
    ("M4 x 8 flat-head screw, 90 deg (ISO 10642)", q["J15b"] + (q["J15"] if EAR_BOLT_M == 4 else 0),
     "J15 rack ears into the tapped rail and J15b through the skin, flush in the ear (not longer: J15b tip)"),
    ("M4 low hex nut DIN 439 + M4 washer", q["J15b"], "J15b, inside the skin"),
    ("M3 tap + 2.5 mm drill; M4 tap + 3.3 mm drill" + ("; M5 tap + 4.2 mm drill" if EAR_BOLT_M == 5 else ""), 1,
     "tapping the angle (a spiral-point machine tap in a cordless drill, cutting oil; aluminium angle taps easily)"),
    ("90 deg countersink bit, 10 mm", 1, "rack-ear screw holes (flush heads)"),
    ("hand seamer (sheet-metal folding pliers) + smooth-jaw pliers", 1, "perforated folds, 4 mm lips, folding tabs"),
    ("insulating pad 2 mm (PCB to post), notched at the clips", 4 * NR, "rigid G10/FR4, not foam (a soft pad lets the "
     "board move back and the drive under-mate, D4); on a copper-free land (M06)"),
    ("12 mm momentary pushbutton, metal, NO", 1, "PWR (JF1 PWR_ON)"),
    ("7 mm momentary pushbutton, NO", 2, "RST (recessed, JF1), UID (to the JUIDB2 header: JF1 has no UID switch pin)"),
    ("3 mm LED + panel clip (green x4, amber/red x1, blue x1)" if METAL else
     "3 mm LED, pressed into the printed P08 bracket from behind (no clip; green x4, amber/red x1, blue x1)", 6,
     "one JF1 signal per LED (PWR, HDD, NIC1, NIC2, OH/fan/PWR-fail); check each pin's voltage first. Series resistor "
     "330 ohm for green/amber on 5 V, 47-68 ohm for the blue UID LED (power review E5)"),
    ("dual USB-A panel cable for the front USB3/4 header", 1,
     "CHECK the header first: photo shows a 20-pin USB 3.0 header under the lower full-height card -> low-profile "
     "right-angle 20-pin cable; a 2x5 USB 2.0 header -> 2x5 cable (board review B8)"),
    ("JF1 harness length", 1, "JF1 is at the board's front-left corner: 0.9-1.0 m to the right-hand panel, routed under "
     "the A04 bridge (13.9 mm) and over the roof; mock it with string first (B9, E9)"),
    ("2x10 2.54 mm IDC/Dupont housing + wire", 1, "JF1 front-panel harness"),
    ("BPN-SAS-815TQ backplane", 1, "THIRD board for the new 4x3 bay (two already owned)"),
    ("Supermicro CBL-PWEX-0650 (8-pin JPW board header -> backplane power)", 1,
     "third backplane; the board's JPW19/21/22/23 are 8-pin with an unpublished pinout: genuine cable only, meter "
     "every JPW before plugging (a wrong 8-pin can put 12 V on 5 V). Budget 8-10 A per backplane at spin-up (E3)"),
    ("forward breakout, 4-lane SATA (mini-SAS SFF-8087) to 4 x SATA with SGPIO sideband", 3,
     "I-SATA0~3 and S-SATA0~3 are 4-lane connectors, not single ports; the sideband lead goes to the 815TQ so its "
     "fault LEDs work (I-SGPIO2 -> JP51), third for the HBA (E6)"),
    ("rubber edge grommet strip, 1 m", 1, "on every cable pass and perforated edge a cable crosses (E7)"),
    ("M3 internal-tooth lock washer", 4, "chassis bond: one J09 screw, PSU-cage J10 screw (E8); check < 0.1 ohm" if METAL else
     "chassis bond: J09 screws (E8). The printed cage does not bond the PSUs: check PSU case to chassis < 0.1 ohm "
     "through the board's mounting holes, or add a ring lug from a J10 screw to the PSU earth"),
    ("Kapton tape, 25 mm", 1, "under the bottom 815TQ, on every S15 clip face that touches a board (E4)"),
    ("G10/FR4 sheet 0.25 and 0.5 mm", 1, "shim the bottom 815TQ to its design height (D8); rigid post pads (D4)"),
    ("Noctua NF-F12 industrialPPC-3000 PWM (optional upgrade)", 3,
     "thermal review T1: the NF-A12x25 run near stall against this chassis (~32 CFM total); same 120 x 25 frame"),
    ("light machine oil / rust preventive", 1, "waterjet-cut mild steel: dry and oil the same day"),
]
rivet_hw = [("1/8 in steel blind rivet, dome head, grip 1.6-3.2 mm + backup washers", int(n_joint * 1.15), "J01, J07, J09, J10 (+15%)"),
            ("hand rivet tool + 3.4 mm (#29/#30) drill", 1, "")]
n_btn_nut = q["J09"] + q["J10"]
screw_hw = [
    ("M3 x 5 button-head screw (ISO 7380)", int((q["J01"] + q["J21"] + n_btn_nut) * 1.1),
     "J01 floor flanges, J21 roof flanges, J09, J10 (+10%; not longer, the J01/J21 tips would reach the outer dividers)"),
    ("M3 x 6 wafer / ultra-low-head screw (head <= 1.0 mm)", len(CH.j07_x()), "J07 bottom"),
    ("M3 plain hex nut", int((n_btn_nut + q["J01"] + q["J21"] + len(CH.j07_x())) * 1.1), "through-joints"),
    ("M3 flat washer, 7 mm OD", int((n_btn_nut + q["J01"] + q["J21"] + len(CH.j07_x())) * 1.1), "over every flange slot (nut side)"),
    ("medium-strength threadlocker (blue)", 1, "on every plain nut"),
    ("2 mm hex key + 5.5 mm nut driver", 1, ""),
]

log("arithmetic checks")
checks = {}
def chk(name, value, limit, cmp, unit="mm", note=""):
    ok = value >= limit if cmp == ">=" else value <= limit
    checks[name] = dict(value=round(value, 3), limit=limit, rule=cmp, unit=unit, ok=bool(ok), note=note)

# rack width at every section (checks ported from the KVM16 chassis): everything that goes through the
# rail opening must clear it by RACK_RAIL_CLR a side, not just fit the bare 450
RACK_LIM = RACK_OPENING - 2 * RACK_RAIL_CLR
chk("rack_width_behind_ears", W + 2 * AT, RACK_LIM, "<=",
    note=f"ear heel legs (flush M4/M5 heads) in the {RACK_OPENING:.0f} EIA-310 opening less {RACK_RAIL_CLR} a side "
         "(structure review S5: 0.33 a side to the bare opening at W 443)")
_xlo, _xhi, _who = math.inf, -math.inf, ["", ""]
for p_ in parts:                         # every part and fastener envelope except the ears themselves
    if p_.name.startswith("A09_rack_ear"):
        continue
    for s_ in p_.solids:
        bb_ = s_.bounding_box()
        if bb_.min.X < _xlo:
            _xlo, _who[0] = bb_.min.X, p_.name
        if bb_.max.X > _xhi:
            _xhi, _who[1] = bb_.max.X, p_.name
chk("rack_width_over_outside_heads", _xhi - _xlo, RACK_LIM, "<=",
    note=f"widest solid or screw-head envelope behind the ears: {_who[0]} / {_who[1]} "
         "(button heads 1.65 on J01/J03/J09/J10/J21 and the clip angles, lid flange + its heads)")
_eia = EIA_HOLE_HALF - W / 2                 # rack-hole centre from the skin face
chk("eia_slot_clear_of_ear_heel", _eia - EAR_SLOT[0] / 2 - AT, 0.0, ">=",
    note=f"rack slot ({_eia - EAR_SLOT[0] / 2:.2f}..{_eia + EAR_SLOT[0] / 2:.2f} from the skin) must sit on the ear face, past the heel leg")
chk("eia_slot_web_to_ear_edge", A - (_eia + EAR_SLOT[0] / 2), EAR_EDGE_MIN, ">=",
    note="web from the rack slot to the free edge of the ear face leg")
chk("height_incl_heads", H + HEAD_BELOW_FLOOR + HEAD_ABOVE_LID, U3, "<=",
    note="3U incl. wafer heads / folded divider tabs under the floor and wafer lid screws on top (review V05)")
chk("overall_width_over_ears", W + 2 * A, 482.6, "<=")
chk("cooler_to_lid_clearance", LID_IN - COOLER_TOP, 1.5, ">=", note="nominal stack, PCB 2.0 / IHS 8.0 assumed (M03/M04)")
chk("tray_front_gap_between_rows", ROW_P - TRAY_FRONT_H, 0.8, ">=")
chk("drive_top_to_next_ledge", ROW_P - T_DIV - (TRAY_DRIVE_Z + DRIVE_H), 3.0, ">=", note="airflow gap above each drive")
chk("tray_front_to_next_ledge", ROW_P - T_DIV - TRAY_FRONT_H, 1.0, ">=", note="next row's ledge tabs pass over the tray front")
chk("backplane_vertical_gap", ROW_P - BP_H, 2.0, ">=", note="815TQ height is an estimate")
chk("bp0_connector_height_error", abs(bp_z0(0) - bp_z0_design(0)), 0.5, "<=",
    note=("bottom 815TQ stands on the floor on Kapton (no S15b seat): its connector sits this far from the drive plug"
          if BP0_ON_FLOOR else "bottom 815TQ on S15b seats"))
chk("top_backplane_to_roof", ROOF_Z - (bp_z0(NR - 1) + BP_H), 1.0, ">=")
chk("tray_side_clearance", SLIDE_CLR, 0.2, ">=", note="per side, OEM-like; tray width is HOLD (M14)")
chk("ledge_bearing_under_rail", LEDGE_PROTRUDE - max(LANCE_R, SLIDE_CLR), 1.5, ">=",
    note="flat part of the bent tab under the tray rail (the bend radius is round, review V02)")
chk("ledge_inside_rail", min(TRAY_RAIL_W) - (LEDGE_PROTRUDE - SLIDE_CLR), 0.1, ">=",
    note="the tab stays under the rail, clear of the drive")
_wc = 2 * SLIDE_CLR - 2 * (TAB_SLOT_SNUG + WJ_PART_TOL)
chk("lane_clearance_stack_rss", 2 * SLIDE_CLR - (2 * TAB_SLOT_SNUG + 2 ** 0.5 * WJ_PART_TOL), 0.05, ">=",
    note=f"designed snug faces worst case + the two cut tolerances RSS; plain worst case {_wc:.3f} mm "
         "(the 1/64 dividers are held only at their tabs and flex aside; checked on T01-T04 and PT05)")
_hk = SL.hook_report()
chk("hook_catch_margin", _hk["catch_margin_front"], 0.25, ">=", note="hook to the window's front (catch) edge, M20")
chk("hook_travel_margin", _hk["travel_margin_rear"], 0.5, ">=", note="window room behind the hook, M20")
chk("hook_window_margin_z", _hk["margin_z"], 1.0, ">=")
chk("tray_rail_end_to_backplane", BP_Y - TRAY_L, 1.0, ">=", note="tray rails' rear end vs the 815TQ PCB face (M19)")
_cx = [BP_X + cx for cx in BP_CONN_X]
chk("bp_connector_pitch_vs_lane_pitch", max(abs((b - a) - PITCH) for a, b in zip(_cx, _cx[1:])), 0.5, "<=",
    note="815TQ connector spacing (scaled estimate) against the divider pitch")
chk("bp_connector_to_drive_plug", max(abs(_cx[k] - (DIV_X[k] + PITCH / 2 + DRIVE_CONN_DX)) for k in range(NL)), 1.0, "<=",
    note="side-to-side connector misalignment; DRIVE_CONN_DX and BP_CONN_X are HOLD/EST (M06, M18, review V09)")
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
chk("FH_card_front_to_DIMMs", (D - T - 266.7) - (MB_Y1 - DIMM_V[0]), 3.0, ">=", note="DIMM slot ends from the photo [EST]")
chk("psu_bay_clear_of_pcb", PSU_BAY_Y0 - (MB_Y1 - PSU_CONN_V), 0.5, ">=",
    note="PSU walls / skids / cage stop behind the PCB edge at the PSU connectors (B3)")
chk("psu_rear_proud", PSU_REAR_PROUD, 25.0, "<=", note="seated PSU handle end past the rear panel (M11)")
for i, (xc, yc) in enumerate(COOLER_XY):
    cu0, cu1 = xc - COOLER["w"] / 2 - MB_X, xc + COOLER["w"] / 2 - MB_X
    chk(f"cooler_{i + 1}_to_DIMM_slots", min(min(abs(cu0 - g1), abs(g0 - cu1)) if (g1 <= cu0 or g0 >= cu1) else -1.0
                                             for (g0, g1) in DIMM_U), 3.0, ">=", note="side clearance [EST]")
# lanced tabs: keep >= 3 mm of sheet to the divider ends and between neighbouring lances
spans = sorted([(y, y + LEDGE_LEN) for y in LEDGE_Y_RIGHT + LEDGE_Y_LEFT])
chk("lance_margin_rear_edge", DIV_Y1 - spans[-1][1], 3.0, ">=")
chk("lance_margin_front_edge", spans[0][0] - DIV_Y0, 3.0, ">=")
chk("lance_web_between_tabs", min(b[0] - a[1] for a, b in zip(spans, spans[1:])), 3.0, ">=")
chk("divider_to_backplane_face", BP_Y - DIV_Y1, 1.5, ">=")
# deck stiffness (composite sandwich, rivet-connected), uniform load across the width
E = 200000.0
# flat floor (no hats): plate estimate, motherboard zone simply supported on skins / fan wall /
# rear panel, floor + board counted as separate plates (no standoff coupling = pessimistic)
D_floor = E * T ** 3 / (12 * (1 - 0.3 ** 2))
D_board = 20000.0 * PCB_T ** 3 / (12 * (1 - 0.15 ** 2))
q_mb = 40.0 / (W_IN * (D - T - FAN_WALL_Y))
sag = 5.0 / 384.0 * q_mb * W_IN ** 4 / (D_floor + D_board)       # one-way span between the skins (S3)
chk("deck_sag_one_way_estimate", sag, 5.0, "<=",
    note="40 N board+coolers+RAM on the flat 1/32 floor + PCB, spanning skin to skin (J01) with the rear edge free: "
         "the honest worst case (structure review S3; the old 4-edge plate estimate gave ~1.3). The real limit is the "
         "board strain below. In the rack the chassis stands on a shelf (M17), which carries the floor")
chk("board_strain_from_sag_ue", 8 * sag / (D - T - FAN_WALL_Y) ** 2 * PCB_T / 2 * 1e6, 300.0, "<=", unit="ue",
    note="PCB bending strain from the floor sag (BGA concern starts ~500-1000 ue)")
chk("psu_on_skid_gap", CH.PSU_Z0 - CH.SKID_TOP, 0.0, ">=",
    note=f"PSU underside over the printed skid top ({CH.SKID_TOP - DECK_TOP:.2f} mm skid)")
chk("psu_skid_peg_inside_floor", T - PSU_SKID_PEG[1], 0.1, ">=",
    note="skid pegs stop inside the floor sheet: nothing stands proud under the chassis")
chk("psu_skid_peg_in_hole", HOLE_D - PSU_SKID_PEG[0], 0.2, ">=", note="peg clearance in the 3.4 floor hole")
chk("roof_flange_to_top_rail", TOP_RAIL_Z0 - (ROOF_Z + CH.ROOF_FLANGE_L), BEND_TOL, ">=", note="roof slides/lowers under the rails")
chk("outer_divider_to_J15b_tip", (DIV_X[0] - T_DIV / 2) - (-AT + CH.SCREW_L["J15b"]), 0.3, ">=",
    note="rack-ear screw tip vs the outer divider; falls if the 815TQ pitch (PITCH, M18) comes out large (bay review D1)")
chk("outer_divider_to_J01_J21_tip", (DIV_X[0] - T_DIV / 2) - max(CH.SCREW_L["J01"], CH.SCREW_L["J21"]), 0.3, ">=",
    note="floor / roof flange screw tips vs the outer divider")
chk("hook_tip_to_neighbour_rail", SLIDE_CLR - TRAY_HOOK["reach"], 0.0, ">=",
    note="hook reach past the divider vs the next tray's rail; HOLD M20 (the real rail may have a relief there, bay review D3)")
chk("folded_divider_tab_to_rail", TOP_RAIL_Z0 - (ROOF_Z + 2 * T), 1.0, ">=")
# bay load path (review V01): floor -> divider bottom tabs (folded under the floor) -> dividers ->
# top tabs (front one just behind the band flange) -> roof -> J07 screws beside each divider -> band
# channel -> top rails.  Hand estimates; the rear of each divider is assumed carried by the floor
# near the A05 post feet, and the skins carry the floor's side flanges.
load = NR * NL * 9.0                                   # 12 x 0.9 kg drives + trays
hw = BAND_Z1 - BAND_Z0
segs_ = [(hw * T, hw / 2, T * hw ** 3 / 12),          # web: (area, centroid z, own I)
         (CH.BAND_FLANGE_L * T, 0.0, 0.0), (15.0 * T, hw, 0.0)]
zc_ = sum(a * z for a, z, _ in segs_) / sum(a for a, _, _ in segs_)
I_band = sum(i + a * (z - zc_) ** 2 for a, z, i in segs_)
L_band = W_IN - 2 * AT
chk("band_beam_deflection", 5 * (load / L_band) * L_band ** 4 / (384 * E * I_band), 0.2, "<=",
    note="band channel spanning the top rails with the whole bay hung from it")
L_cant = CH.DIV_TAB_Y_TOP[0] - TAB_W / 2 - J07_Y
P_div = NR * 9.0 / 2                                    # front half of one inner divider's share
chk("roof_hanger_deflection", P_div * L_cant ** 3 / (3 * E * (30.0 * T ** 3 / 12)), 0.3, "<=",
    note="roof strip from the J07 screw to the front divider tab, 30 mm effective width")
chk("floor_between_dividers", 5 * (9.0 / PITCH) * PITCH ** 4 / (384 * E * (140.0 * T ** 3 / 12)), 0.3, "<=",
    note="row-0 tray on the floor between two divider tab lines (140 mm strip)")
# checks whose inputs are still [HOLD] measurements: "provisional" until those are measured (code review C4)
# fabrication effort (Rev C.2, user 2026-12-09: "verify everything is very easy to fabricate")
SPEED_NUTS = 3                                     # J11 lid screws into the fan-wall top flange
TAPPED = {                                         # joint -> (metric size, hand-tapped holes in the angle)
    "J03": (3, q["J03"]), "J04": (3, q["J04"]), "J07 top": (3, 2), "J11": (3, q["J11"] - SPEED_NUTS),
    "J12": (3, q["J12"]), "J13 A03 ends": (4, 2), "J15": (EAR_BOLT_M, q["J15"]), "J20": (3, q["J20"]),
    "J16": (3, q["J16"]),
}
tap_sizes = sorted({m for m, n in TAPPED.values() if n})
n_tapped = sum(n for _, n in TAPPED.values())
hw_types = sorted({n.split(" (")[0] for n, _, _ in common_hw + (screw_hw if FASTENING == "screw" else rivet_hw)
                   if (n[:2] in ("M3", "M4", "M5") and " tap " not in n) or n.startswith("1/8 in steel blind rivet")})
laminated = [sp.name for sp in SPECS.values() if getattr(sp, "layers", 1) > 1]
print_fp = {n: max(sld.bounding_box().size.X, sld.bounding_box().size.Y, sld.bounding_box().size.Z)
            for n, sld in printed.items()}
chk("fab_tap_sizes", len(tap_sizes), FAB_MAX_TAP_SIZES, "<=", unit="sizes",
    note=f"taps needed: {', '.join(f'M{m}' for m in tap_sizes)}")
chk("fab_tapped_holes", n_tapped, FAB_MAX_TAPPED_HOLES, "<=", unit="holes",
    note="hand-tapped holes in the angle, by joint: " + ", ".join(f"{k} {n}" for k, (_, n) in TAPPED.items()))
chk("fab_hardware_types", len(hw_types), FAB_MAX_HW_TYPES, "<=", unit="items",
    note=f"distinct screws / nuts / washers / standoffs to buy ({FASTENING} version)")
chk("fab_screws_total", n_screws_total, FAB_MAX_SCREWS, "<=", unit="screws",
    note=f"{FASTENING} version, every joint in fastening_schedule.csv")
chk("fab_laminated_sheet_parts", len(laminated), 0, "<=", unit="parts",
    note="no part made of stacked sheet layers (the PSU skids are printed since Rev C.2)" + (f": {laminated}" if laminated else ""))
chk("fab_printed_parts_fit_bed", max(print_fp.values(), default=0.0), FAB_PRINT_BED, "<=",
    note="largest printed size (bed and height): " + ", ".join(f"{n} {v:.1f}" for n, v in print_fp.items()))
chk("psu_skid_printable_height", CH.SKID_TOP - DECK_TOP, 1.0, ">=",
    note="printed skid at least 5 layers of 0.2 mm")
# printed parts: heat, and the P06 card clamps against the holes S06 actually cuts (Rev C.3)
for pre in sorted({n[:3] for n in printed}):
    mat = PRINT_MATERIAL[pre]
    fb = PRINT_FALLBACK.get(mat)
    worst = min(PRINT_HDT[mat], PRINT_HDT[fb] if fb else math.inf)   # PETG-GF parts may be printed in plain PETG
    chk(f"print_heat_margin_{pre}", worst - PRINT_SERVICE_C[pre], PRINT_HEAT_MARGIN, ">=", unit="C",
        note=f"{mat}{f' (or {fb})' if fb else ''} HDT {worst:.0f} C vs {PRINT_SERVICE_C[pre]:.0f} C service [EST]")
_s06 = SPECS["S06_rear_panel"]
_panel_holes = [(_s06.origin[0] + f[1], f[2]) for f in _s06.features if f[0] == "circle" and abs(f[3] - HOLE_D) < 1e-6]
_clamp_holes = [h for hs in CH.rear_clamp_holes().values() for h in hs]
chk("card_clamp_holes_on_panel", max(min(math.hypot(cx - px, cz - pz) for px, pz in _panel_holes)
                                      for cx, cz in _clamp_holes), 0.05, "<=",
    note="every P06 clamp hole sits on a 3.4 hole that S06 cuts (the S16 LP strip was 1.5 mm off)")
_fh = [hs[1][1] - hs[0][1] for g, hs in CH.rear_clamp_holes().items() if g.startswith("FH")]
chk("card_clamp_FH_pair_identical", max(_fh) - min(_fh), 0.01, "<=",
    note="both FH clamps are printed from one P06_card_clamp_FH file")
# Rev C.3: every M3 button screw on a sheet joint is x5 (the x6 looked the same and was easy to swap)
WASHER_T = 0.5
chk("m3x5_thread_in_tapped_angle", 5.0 - T, AT, ">=",
    note="J03 / J04 / J20: skin + M3x5 still engages the full 3.2 mm angle leg")
chk("m3x5_past_nut_two_sheets", 5.0 - (2 * T + WASHER_T + CH.NUT_BARE[0]), 0.3, ">=",
    note="J01 / J09 / J10 / J21: two sheets + washer + plain nut, thread showing past the nut")
chk("card_clamp_pocket_end_wall", min(CH.card_clamp_end_low(hs) for hs in CH.rear_clamp_holes().values())
    - (NYLOC3_AF + PRINT_POCKET_CLR) / 2, 0.4, ">=",
    note="wall between a nut pocket and the bar end (the low FH hole is close to the floor)")
chk("card_clamp_nut_captive", CARD_CLAMP["depth"] - CARD_CLAMP["web"] - NYLOC3_H, 0.0, ">=",
    note="the M3 nyloc sits wholly inside its hex pocket")
chk("card_clamp_thread_past_nyloc", 8.0 - (T + CARD_CLAMP["web"] + NYLOC3_H), 1.0, ">=",
    note="M3x8 (J19 screw) through panel + bar web: thread showing past the nylon ring")
# Rev C.5: Intel NVMe add-in card in the low-profile slot, held by the P09 clamp-duct
_by = {p_.name: p_ for p_ in parts}
_ng, _nd = CH.nvme_geom(), CH.nvme_duct_geom()
_card = _by["NVMe_Intel_AIC_envelope"].solids[0]
_duct = _by["P09_LP_clamp_duct"].solids[0]


def _min_dist(solid, names, reach=40.0):
    """Least distance from solid to any solid of the named parts (bounding boxes within reach), and which."""
    bb, best = solid.bounding_box(), (math.inf, "")
    for n_ in names:
        for s_ in _by[n_].solids:
            b_ = s_.bounding_box()
            if (b_.min.X > bb.max.X + reach or bb.min.X > b_.max.X + reach or b_.min.Y > bb.max.Y + reach or
                    bb.min.Y > b_.max.Y + reach or b_.min.Z > bb.max.Z + reach or bb.min.Z > b_.max.Z + reach):
                continue
            d_ = s_.distance_to(solid)
            if d_ < best[0]:
                best = (d_, n_)
    return best if best[1] else (reach, "nothing within reach")


_wx0, _wx1, _wz0, _wz1 = _ng["window"]
_br_x0 = _ng["foot_x1"] - NVME_LP_BRACKET["L"]          # bracket end below the finger edge
chk("nvme_bracket_covers_lp_window", min((NVME_LP_BRACKET["w"] - (_wz1 - _wz0)) / 2, _wx0 - _br_x0,
                                         _ng["foot_x1"] - _wx1), 0.5, ">=",
    note=f"CEM low-profile bracket ({NVME_LP_BRACKET['L']} x {NVME_LP_BRACKET['w']}) over the S06 LP window "
         f"({_wx1 - _wx0:.2f} x {_wz1 - _wz0:.2f}): least overlap at an edge, so the clamp presses it flat all round")
chk("nvme_bracket_under_clamp_bar", _ng["foot_x1"] - _nd["bar"][0], 3.0, ">=",
    note="the bracket's foot end reaches this far under the P09 clamp bar (foot position [EST], M22)")
chk("nvme_card_finger_edge_on_window", abs(_ng["x1"] - _wx1), 0.5, "<=",
    note="the card's 68.9 height against the QRG window width: the riser slot puts the card where the window is")
for _lab, _names, _lim in (("coolers", ["NH-D9DX_i4_3U_envelope"], 10.0), ("FH_cards", ["PCIe_card_envelopes"], 3.0),
                           ("FH_clamps", ["P06_card_clamp_FH"], 2.0),
                           ("board_and_rear_ports", ["MB_X10DRU-XLL_envelope"], 2.0),
                           ("DIMMs", ["DDR4_RDIMM_envelopes"], 3.0), ("PSUs", ["PWS-751P-1R_envelope"], 3.0),
                           ("lid_and_rear_rail", ["S05_lid", "A03_rear_top_rail"] + [n_ for n_ in _by if n_.startswith("A02_")], 10.0)):
    _d, _who = _min_dist(_card, _names, reach=1.0e4)
    chk(f"nvme_card_clear_of_{_lab}", _d, _lim, ">=", note=f"card envelope [PUB] to the nearest {_who}")
_d, _who = _min_dist(_duct, [n_ for n_ in _by if n_ not in ("P09_LP_clamp_duct", "S06_rear_panel", "FASTENER_ENVELOPES",
                                                          "NVMe_Intel_AIC_envelope", "RSC-R1UW-E8R_envelope")], reach=20.0)
chk("nvme_duct_clear_of_neighbours", _d, 1.0, ">=", note=f"P09 hood to the nearest other part: {_who}")
chk("nvme_duct_to_card", _duct.distance_to(_card), 0.8, ">=", note="air gap all round the card envelope (roof and wall)")
chk("nvme_duct_to_riser", _duct.distance_to(_by["RSC-R1UW-E8R_envelope"].solids[0]), 0.5, ">=",
    note="roof over the riser top (riser height HOLD M09)")
_ko = CH.nvme_duct_mouth_keepout()
_kob = _ko.bounding_box()
_ko_hits = []
for p_ in parts:
    if p_.kind == "env":
        continue
    for s_ in p_.solids:
        b_ = s_.bounding_box()
        if (b_.min.X < _kob.max.X and _kob.min.X < b_.max.X and b_.min.Y < _kob.max.Y and _kob.min.Y < b_.max.Y and
                b_.min.Z < _kob.max.Z and _kob.min.Z < b_.max.Z):
            _i = s_ & _ko
            if _i is not None and _i.volume > 0.05:
                _ko_hits.append(p_.name)
chk("nvme_duct_mouth_unobstructed", len(_ko_hits), 0, "<=", unit="parts",
    note="nothing in the 25 mm of air ahead of the hood mouth" + (f": {sorted(set(_ko_hits))}" if _ko_hits else ""))
# airflow (rough orifice picture, thermal review T7): the hood's exits are the card's own vented bracket and the
# vent slots its chimney covers; the velocity over the card is about the chassis' mean rear-exit velocity times
# (hood exit area / hood cross-section at the mouth)
_s06 = SPECS["S06_rear_panel"]
_ox = _s06.origin[0]
_vents = [(f[1] + _ox, f[2], f[3] + _ox, f[4]) for f in _s06.features
          if f[0] == "rect" and abs((f[3] - f[1]) - 14.0) < 0.01 and abs((f[4] - f[2]) - 8.0) < 0.01]
_cardwin = [(f[1] + _ox, f[2], f[3] + _ox, f[4]) for f in _s06.features
            if f[0] == "rect" and abs((f[4] - f[2]) - 16.5) < 0.6 and (f[3] - f[1]) > 60.0]
_a_vent_all = sum((x1_ - x0_) * (z1_ - z0_) for x0_, z0_, x1_, z1_ in _vents)
_a_cards = sum((x1_ - x0_) * (z1_ - z0_) for x0_, z0_, x1_, z1_ in _cardwin) * NVME_BRACKET_OPEN
_a_hood_vents = sum(max(0.0, min(x1_, _nd["xr0"]) - max(x0_, _nd["xl1"])) * max(0.0, min(z1_, _nd["zc0"]) - max(z0_, _nd["zr0"]))
                    for x0_, z0_, x1_, z1_ in _vents)
_a_exit = _a_hood_vents + (_wx1 - _wx0) * (_wz1 - _wz0) * NVME_BRACKET_OPEN
_a_in = (_nd["xr0"] - _nd["xl1"]) * (_nd["zr0"] - (PCB_Z + PCB_T))
_ratio = _a_exit / _a_in
_v_mean = [q_ * 0.000471947 / ((_a_vent_all + _a_cards) * 1e-6) * 196.85 for q_ in CHASSIS_CFM]     # LFM
NVME_AIRFLOW = dict(hood_exit_mm2=round(_a_exit), hood_vent_slots_mm2=round(_a_hood_vents), hood_inlet_mm2=round(_a_in),
                    exit_to_inlet=round(_ratio, 3), rear_open_mm2=round(_a_vent_all + _a_cards),
                    chassis_cfm=list(CHASSIS_CFM), mean_rear_exit_lfm=[round(v_) for v_ in _v_mean],
                    card_approach_lfm_est=[round(v_ * _ratio) for v_ in _v_mean], card_needs_lfm=NVME_CARD["lfm"],
                    note="rough orifice estimate (+/-40 %, thermal review T7); the DC P3700 (same board and heatsink) asks "
                         "300 LFM at 55 C inlet; the SSD 750 spec gives none; log the card temperature under a sustained write (BUILD.md 7)")
chk("nvme_duct_exit_to_inlet", _ratio, 0.45, ">=", unit="ratio",
    note=f"hood exit area (bracket at {NVME_BRACKET_OPEN:.0%} open + {_a_hood_vents:.0f} mm2 of vent slots) over its "
         f"mouth: about twice the open PCIe zone's 0.24 (T7). Estimated "
         f"{NVME_AIRFLOW['card_approach_lfm_est'][0]} / {NVME_AIRFLOW['card_approach_lfm_est'][1]} LFM over the card "
         f"with NF-A12x25 / NF-F12 iPPC fans, against the 300 Intel gives for the same card as the DC P3700")
if not METAL:                               # Rev C.4 printed variant: P07 cage, P08 bracket
    _cb = CH.psu_cage_box()
    (_a0, _a1), (_b0, _b1) = _cb["psu"]
    chk("psu_cage_side_clearance", min(_a0 - _cb["left"][1], _cb["div"][0] - _a1, _b0 - _cb["div"][1],
                                       _cb["guide"][0] - _b1), 0.3, ">=",
        note="each PSU body to the printed walls either side (printed walls are less exact than sheet)")
    chk("psu_cage_left_wall_to_board", _cb["left"][0] - (MB_X + MB_CUTOUTS[-1][0]), 0.3, ">=",
        note="cage left wall to the board edge at the PSU cut-out")
    chk("psu_cage_thread_past_nut", 5.0 - (T + PSU_CAGE["skin_gap"] + PSU_CAGE["web"] + M3_NUT_H), 0.3, ">=",
        note="J10 M3x5 through the skin and the cage web: thread showing past the dropped-in nut")
    chk("psu_cage_nut_slot_inside_block", (_cb["block_x1"] - PSU_CAGE["web"] - M3_NUT_H - PRINT_POCKET_CLR)
        - _cb["guide"][0], 1.2, ">=", note="plastic between the nut slot and the PSU side of the guide wall")
    _zc = CH.psu_cage_screws()[0][1]
    chk("psu_cage_nut_above_block_floor", _zc - (M3_NUT_AF + PRINT_POCKET_CLR) / math.sqrt(3.0) - PSU_CAGE["block_z0"],
        1.2, ">=", note="plastic under the V bottom of each nut slot")
    chk("control_led_reaches_band_face", 4.3 - (CP_PRINT["plate"] + T), 0.0, ">=",
        note="3 mm LED: ~4.3 mm from collar to dome tip must reach through the printed plate + band")

PROVISIONAL = {
    "top_backplane_to_roof": "DRIVE_CONN_Z", "divider_to_backplane_face": "MATE_GAP", "bp_rear_to_fanwall": "MATE_GAP",
    "max_unsupported_lid_span": "MATE_GAP", "fan_to_motherboard_gap": "MB_REAR_GAP", "FH_card_front_to_DIMMs": "DIMM_V",
    "lid_bridge_1_to_cooler": "CPU_UV", "lid_bridge_2_to_cooler": "CPU_UV", "lid_bridge_3_to_cooler": "CPU_UV",
    "deck_sag_one_way_estimate": "PCB_T", "board_strain_from_sag_ue": "PCB_T", "cooler_to_lid_clearance": "PCB_T, IHS_ABOVE_PCB",
    "tray_side_clearance": "TRAY_W", "lane_clearance_stack_rss": "TRAY_W", "hook_catch_margin": "TRAY_HOOK",
    "hook_travel_margin": "TRAY_HOOK", "hook_tip_to_neighbour_rail": "TRAY_HOOK", "outer_divider_to_J15b_tip": "PITCH",
    "bp_connector_pitch_vs_lane_pitch": "BP_CONN_X", "bp_connector_to_drive_plug": "BP_CONN_X, DRIVE_CONN_DX",
    "psu_bay_clear_of_pcb": "PSU_CONN_V", "psu_rear_proud": "PSU_CONN_V, PSU_SEAT_GAP",
    "cooler_1_to_DIMM_slots": "CPU_UV, DIMM_U", "cooler_2_to_DIMM_slots": "CPU_UV, DIMM_U",
    "bp0_connector_height_error": "TRAY_DRIVE_Z", "tray_rail_end_to_backplane": "TRAY_L",
    "rack_width_behind_ears": "RACK_RAIL_CLR (M17)", "rack_width_over_outside_heads": "RACK_RAIL_CLR (M17)",
    "nvme_bracket_covers_lp_window": "NVME_LP_BRACKET (M22)", "nvme_bracket_under_clamp_bar": "NVME_LP_BRACKET (M22)",
    "nvme_card_finger_edge_on_window": "RISER_LP (M09)", "nvme_duct_to_riser": "RISER_LP (M09)",
    "nvme_card_clear_of_board_and_rear_ports": "M12, M22", "nvme_card_clear_of_coolers": "CPU_UV",
    "nvme_card_clear_of_DIMMs": "DIMM_V", "nvme_duct_exit_to_inlet": "NVME_BRACKET_OPEN (M22), thermal T7",
}
for k_, hold_ in PROVISIONAL.items():
    if k_ in checks:
        checks[k_]["provisional"] = hold_
fails = [k for k, v in checks.items() if not v["ok"]]
log(f"arithmetic checks: {len(checks)} run, failing: {fails or 'none'}")
if CHECKS_ONLY:
    print("CHECKS_JSON " + json.dumps(dict(checks=checks, failed=fails,
                                           dfm=[f"{r['part']} {r['rule']}" for r in dfm_fail])), flush=True)
    sys.exit(1 if (fails or dfm_fail) else 0)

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

# ====================================================================== one piece, and attached
connect = "skipped (--fast)"
if not FAST:
    log("one-piece and attachment check (every made part touches the frame)")
    import connect_check as CC
    connect = dict(one_piece=CC.one_piece(parts, WJ_DIR), contacts=CC.contacts(parts))
    _c = connect["contacts"]
    log(f"connected: {_c['parts']} made parts, {_c['contacts']} contacts, {_c['groups']} group(s), "
        f"{len(_c['isolated'])} isolated; {len(connect['one_piece']['split'])} split part(s) "
        f"of {connect['one_piece']['flats']} flats")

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
    pin_step(os.path.join(OUT["cad"], "X10DRU_3U_RevC_assembly.step"))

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
    ("4 x 3 bay of Supermicro 3.5in hot-swap trays", (60, 0, 50), (-30, -60)),
    ("Control panel: PWR / RST / UID buttons, 6 LEDs, 2 x USB", (W - 60, 0, 118), (30, -70)),
    ("3 x BPN-SAS-815TQ backplanes, 107.95 lane pitch", (300, BP_Y, 101.5), (40, -80)),
    ("Backplane posts + bridge (angle)", (BP_X + BP_POST_FV[2], BP_Y + 7, 126), (-40, -70)),
    ("Fan bulkhead, 3 x NF-A12x25", (FAN_X[2], FAN_WALL_Y + 1, 126), (40, -60)),
    ("NH-D9DX i4 3U coolers (2)", (COOLER_XY[1][0], COOLER_XY[1][1], 129.5), (40, -60)),
    ("Lid stiffeners: screwed to the lid, lift out with it", (221, BRIDGE_Y[1] + 9, 131.2), (-50, -60)),
    ("PSU bay: 2 x PWS-751P-1R", (400, 600, 46.5), (40, -50)),
    ("Rear panel: CSE-119UTS layout (R1)", (150, D, 110), (-40, -50)),
    ("Flat floor (no hats); PSUs on printed skids", (0.5, 560, 0.5), (-40, 40)),
    ("Rack ear from 3/4 angle", (W + 15, 0, 125), (40, -30)),
    ("Tray withdrawn 40 mm, handle open", (lane_x(2) + 60, -40, ROW_BASE[1] + 20), (-60, 60)),
]
from render import annotate_numbered
annotate_numbered(img, "X10DRU-XLL 3U chassis - Rev C",
                  "Lid sheet and left skin hidden (lid stiffeners shown). Sheet = 1/32 in (dividers 1/64), frame = 3/4 x 1/8 angle, dark = trays.",
                  lab, info, notes=("Rendered from the build123d B-rep solids; purchased parts are envelopes.",)
                  ).save(os.path.join(OUT["drawings"], "revC_assembly.png"))

sc_full = scene(lambda p: True)
img, info = sc_full.render(-30, 22, 1800, 1000)
annotate(img, "Rev C - enclosed", "Lid, both skins, rack ears. One tray shown withdrawn with its handle open.",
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

# single tray close-up: one lane of the bay with its Supermicro tray (envelope) and drive
ss = Scene()
from build123d import Location
from geom import box as _bx
_x0 = DIV_X[0] - 3
_clip = _bx(_x0, DIV_X[1] + 3, -1, BP_Y + 3, -1, ROW_BASE[1])
for p in parts:
    if p.name.startswith(("S10", "S09_divider_inner_1", "S01")):
        for s_ in p.solids:
            pc = s_ & _clip
            if pc is not None and pc.volume > 1e-3:
                ss.add(pc, p.color, 0.08)
_loc = Location((lane_x(0), 0, ROW_BASE[0]))
ss.add(uniq["tray"].moved(_loc), CH.C_PRINT, 0.05)
ss.add(uniq["drive"].moved(_loc), "#c7ccd1", 0.05)
img, info = ss.render(-35, 30, 1600, 1100)
_h = SL.hook_report()
annotate(img, "Supermicro 3.5in tray in lane 0, row 0 (envelope)",
         f"{TRAY_W} over the rails x {TRAY_FRONT_H} front x {TRAY_L} long; {SLIDE_CLR:.2f} mm per side to the 1/64 dividers.",
         [("front block (handle + red release)", (lane_x(0) + 60, 0, TRAY_FRONT_H), (-60, -80)),
          (f"latch hook -> {_h['side']} divider window", (lane_x(0) - 0.3, TRAY_HOOK["y0"], ROW_BASE[0] + 20), (-80, 80)),
          ("side rail on the floor / ledge tabs", (lane_x(0) + 1, 120, ROW_BASE[0] + TRAY_RAIL_H), (60, -60)),
          ("drive", (lane_x(0) + 50, 120, ROW_BASE[0] + DRIVE_H), (60, -40))],
         info, notes=("All tray dimensions are HOLD (replica-derived) until measured: M14, M19, M20.",)
         ).save(os.path.join(OUT["drawings"], "revC_tray.png"))
_old = os.path.join(OUT["drawings"], "revC_sled.png")
if os.path.exists(_old):
    os.remove(_old)

# bay detail: true section through the middle of lane 1 (x = 165)
from geom import box as _box
clipper = _box(-30, 165, -60, BP_Y + 40, -1, 140)
sb = Scene()
keep = ("S09", "S10", "S08", "S01", "S02", "S03", "S07", "S04_side_skin_L", "A09_rack_ear_L", "A01_top_rail_L",
        "A04", "A05", "A06_BP_end_post_L", "S15", "TRAY", "BPN")
for p in parts:
    if not p.name.startswith(keep):
        continue
    for s in p.solids:
        bb = s.bounding_box()
        if bb.min.X > 165 or bb.min.Y > BP_Y + 40:
            continue
        piece = s if (bb.max.X <= 165 and bb.max.Y <= BP_Y + 40) else (s & clipper)
        if piece is None or piece.volume < 1e-3:
            continue
        sb.add(piece, "#c7ccd1" if p.name.startswith("HDD") else p.color, 0.08)
img, info = sb.render(52, 24, 1900, 1200)
annotate_numbered(img, "Bay detail - section through lane 1",
                  "Cut at x = 165 mm (mid-lane). Row 0 on the floor, rows 1-2 on lanced 1/64 tabs; the bay hangs from the band.",
                  [(f"Lanced ledge tab under each tray rail ({LEDGE_PROTRUDE} mm)", (DIV_X[1] + 1.2, LEDGE_Y_RIGHT[1] + 7, ROW_BASE[1] - 0.2), (60, 60)),
                   ("Tray latch-hook window in the divider", (DIV_X[1], (HOOK_WIN["y0"] + HOOK_WIN["y1"]) / 2, ROW_BASE[2] + HOOK_WIN["dz1"]), (-60, -70)),
                   ("Supermicro tray + drive (envelope)", (DIV_X[1] + 50, 60, ROW_BASE[2] + TRAY_FRONT_H), (60, -60)),
                   ("815TQ board on padded posts; clip seat + lip per gap", (BP_X + BP_POST_FV[0], BP_Y - 0.2, bp_z0(1) - 1.4), (70, 40)),
                   ("Divider top tabs pass the roof and fold flat (no screws)", (DIV_X[1], CH.DIV_TAB_Y_TOP[1], ROOF_Z + T), (40, -60)),
                   ("Cage roof; intake band + controls above", (100, 60, ROOF_Z + T), (-40, -60)),
                   ("Flat floor: row 0 slides on it; divider tabs fold under it", (160, 120, DECK_TOP), (60, 40))],
                  info).save(os.path.join(OUT["drawings"], "revC_bay_detail.png"))

# Rev C.5: the NVMe card in the low-profile slot, under its P09 clamp-duct (rear corner, lid off)
_nv_keep = ("S06", "S01", "P06", "P09", "NVMe", "RSC-R1UW", "PCIe_card", "MB_X10DRU", "NH-D9DX", "DDR4")
_NV_X, _NV_Y0 = (40.0, 320.0), 300.0
_nv_clip = _box(_NV_X[0], _NV_X[1], _NV_Y0, D + 2.0, -1.0, 140.0)
for _pose, _hide, _fn, _sub in (
        ((30, 40), (), "revC_nvme_duct.png",
         "Rear half seen from the front, lid off. The P09 hood (dark) covers the card from its front end to the panel."),
        ((30, 40), ("P09",), "revC_nvme_card.png",
         "Same view without P09: the card (blue) lies flat on the RSC-R1UW-E8R, its bracket in the LP window.")):
    _sn = Scene()
    for p_ in parts:
        if p_.kind == "env" or not p_.name.startswith(_nv_keep) or (_hide and p_.name.startswith(_hide)):
            continue
        for s_ in p_.solids:
            b_ = s_.bounding_box()
            if b_.max.Y < _NV_Y0 or b_.min.X > _NV_X[1] or b_.max.X < _NV_X[0]:
                continue
            pc_ = s_ if (b_.min.Y >= _NV_Y0 and b_.min.X >= _NV_X[0] and b_.max.X <= _NV_X[1]) else (s_ & _nv_clip)
            if pc_ is not None and pc_.volume > 1e-3:
                _sn.add(pc_, "#2b6cb0" if p_.name.startswith("NVMe") else p_.color, 0.1)
    img, info = _sn.render(*_pose, 1700, 1200)
    _lab = [("Intel SSD 750 1.2 TB add-in card (HHHL, x4, 22 W) [PUB envelope]", (_ng["x0"] + 20, _ng["y0"], _ng["zb"] + 6), (-90, 60)),
            ("RSC-R1UW-E8R riser (envelope, HOLD M09)", (_ng["x0"] - 6, MB_Y1 - 100, _ng["zt"]), (-90, -40)),
            ("Rear panel S06: LP window below, vent rows above", (_ng["x0"] + 40, D - T, 95.0), (60, -60)),
            ("FH cards on the RSC-R1UW-2E16, P06 clamps at the panel", (70.0, D - 120, 43.0), (-80, -60)),
            ("CPU2 cooler (fins exhaust above the card)", (COOLER_XY[0][0], COOLER_XY[0][1], COOLER_TOP), (-60, -60))]
    if "P09" not in _hide:
        _lab += [("P09 clamp bar on the two LP holes (J19, as before)", (_nd["bar"][1], D - T - 3, 50.0), (70, -40)),
                 ("P09 roof 1 mm over the card; 45 deg chimney over two vent rows", ((_nd["xl1"] + _nd["xr0"]) / 2, _nd["ya"] + 10, _nd["zr1"] + 10), (60, -70)),
                 ("Hood mouth: air in along the heatsink", ((_nd["xl1"] + _nd["xr0"]) / 2, _nd["ym"], _nd["zr1"]), (60, 40))]
    else:
        _lab += [("LP bracket foot end: under the P09 bar here", (_ng["x1"] + 4, D - T - 2, (_ng["zb"] + _ng["zt"]) / 2), (70, -40))]
    annotate_numbered(img, "Rev C.5 - NVMe card in the low-profile slot", _sub, _lab, info,
                      notes=(f"Estimated {NVME_AIRFLOW['card_approach_lfm_est'][0]} LFM over the card with NF-A12x25 "
                             f"(DC P3700 figure: 300 LFM at 55 C). Envelopes for bought parts; renders from the B-rep solids.",)
                      ).save(os.path.join(OUT["drawings"], _fn))

# ====================================================================== BOM / reports
log("writing BOM and reports")
bom = []
for r in print_rows:
    bom.append(dict(item=r["part"], qty=r["qty"], category="print", spec=f"{r['material']}, {r['bbox_mm']}",
                    note=f"{r['mass_g']} g each"))
for r in flat_rows:
    bom.append(dict(item=r["part"], qty=r["qty"], category=f"sheet {r['gauge']}", spec=f"flat {r['flat_w']} x {r['flat_h']}",
                    note=r["note"]))
for r in angle_rows:
    bom.append(dict(item=r["part"], qty=r["qty"], category="angle 3/4x3/4x1/8", spec=f"{r['length_mm']} mm",
                    note=r["note"]))
for name, qn, note in common_hw:
    bom.append(dict(item=name, qty=qn, category="hardware/purchase (both versions)", spec="", note=note))
for name, qn, note in rivet_hw:
    bom.append(dict(item=name, qty=qn, category="hardware: RIVET version", spec="", note=note))
for name, qn, note in screw_hw:
    bom.append(dict(item=name, qty=qn, category="hardware: SCREW version", spec="", note=note))
with open(os.path.join(OUTROOT, "bom.csv"), "w", newline="") as f:
    wr = csv.DictWriter(f, fieldnames=["item", "qty", "category", "spec", "note"])
    wr.writeheader()
    wr.writerows(bom)
# shopping list for the chosen fastening version: stock + common + that version's hardware
shop = [dict(item=f"steel sheet {g}, {lab} in", qty=k, category="stock", spec=f"${next(cc[3] for cc in SHEET_CATALOG if cc[0] == lab):.2f} each",
             note=f"cheapest stocked combination that nests all parts incl. the fit test ({sheet_mass[g]} kg of chassis parts); see drawings/revC_sheet_nesting.png")
        for g in GAUGES for lab, k in purchase[g]["buy"].items() if k]
shop.append(dict(item="angle 3/4 x 3/4 x 1/8 in, 8 ft", qty=len(bars), category="stock",
                 spec="aluminium 6061/6063 (recommended: far easier to saw, drill and tap than steel; steel also works)",
                 note=f"{total_angle / 1000:.2f} m cut; see cut/angle_stock_layout.csv"))
shop += [b for b in bom if b["category"].startswith("hardware") and
         ("both" in b["category"] or FASTENING.upper() in b["category"])]
with open(os.path.join(OUTROOT, f"shopping_list_{FASTENING}_version.csv"), "w", newline="") as f:
    wr = csv.DictWriter(f, fieldnames=["item", "qty", "category", "spec", "note"])
    wr.writeheader()
    wr.writerows(shop)

# fabrication operations, by tool (Rev C.2): reports/fabrication_ops.csv
n_notch = 2 * len(BRIDGE_Y) + 2 * 2 + len(CH.bp_post_x())
fab_ops = [
    ("waterjet", "sheet parts cut (every hole, slot, tab and fold perforation is cut by the jet)",
     sum(r["qty"] for r in flat_rows), "OMAX; deburr, dry and oil the same day"),
    ("hand seamer", "perforated folds + folded tabs (bend_table.csv)", len(bend_rows), "hand seamer, smooth-jaw pliers"),
    ("tab-and-slot", "screwless tab joints (T01-T03)", sum(n for _, _, n in tab_locked), "pliers"),
    ("saw", "angle pieces cut square", len(cuts), "hacksaw or chop saw + stop block"),
    ("saw", "angle notches (A02 x2 ends, A03/A04 coped ends, A05 top)", n_notch, "two saw cuts + file each"),
] + [("drill + tap", f"M{m} tapped holes in the angle", sum(n for mm, n in TAPPED.values() if mm == m),
      f"{ {3: 2.5, 4: 3.3, 5: 4.2}[m]} mm drill, M{m} spiral-point tap")
     for m in tap_sizes] + [
    ("countersink", "rack-ear screw holes (flush heads)", 2 * (len(EAR_BOLT_Z) + len(EAR_LOW_Z)), "90 deg countersink"),
    ("print", "printed parts", sum(r["qty"] for r in print_rows),
     ", ".join(f"{r['part']} x{r['qty']} ({r['material']})" for r in print_rows)),
    ("assemble", f"screws ({FASTENING} version)", n_screws_total, f"{len(hw_types)} distinct hardware items"),
]
with open(os.path.join(OUT["reports"], "fabrication_ops.csv"), "w", newline="") as f:
    wr = csv.writer(f)
    wr.writerow(["tool", "operation", "count", "how"])
    wr.writerows(fab_ops)

report = dict(revision="C", generated_by="build_all.py", fabrication_release=False,
              params=dict(W=W, D=D, H=H, lanes=NL, rows=NR, lane_pitch=PITCH, row_pitch=ROW_P,
                          tray_width=TRAY_W, tray_side_clearance=round(SLIDE_CLR, 3), tray_front_height=TRAY_FRONT_H,
                          divider_gauge=gauge_name(T_DIV), deck_top=round(DECK_TOP, 3),
                          cooler_top=round(COOLER_TOP, 3), lid_inside=round(LID_IN, 3)),
              arithmetic_checks=checks,
              assembly=assembly, connect=(connect if FAST else dict(one_piece=connect["one_piece"], contacts={k: v for k, v in connect["contacts"].items() if k != "neighbours"}, neighbours=connect["contacts"]["neighbours"])),
              fastening=dict(joints_rivet_or_screw=n_joint, screws_total=n_screws_total,
                             tab_locked=[dict(id=a, joint=b, tabs=n) for a, b, n in tab_locked],
                             schedule="fastening_schedule.csv"),
              waterjet=dict(machine=WJ_MACHINE, kerf_mm=WJ_KERF, part_tol_mm=WJ_PART_TOL, min_hole_mm=WJ_MIN_HOLE,
                            min_web_mm=WJ_MIN_WEB, findings=dfm_fail, perforation_slots=n_perf,
                            micro_tab_parts=[r["part"] for r in dfm_rows if r["rule"] == "micro_tab"],
                            mate_holes=CH.MATE_REPORT, tab_slots=CH.SLOT_REPORT), interference=inter if not FAST else "skipped (--fast)",
              tray_hook=SL.hook_report(), printed=print_rows, nvme_airflow=NVME_AIRFLOW,
              sheets=dict(purchase={g: {k: v for k, v in purchase[g].items()} for g in GAUGES},
                          steel_kg=sheet_mass, catalog=SHEET_CATALOG, parts=len(flat_rows)),
              angle=dict(pieces=len(cuts), total_m=round(total_angle / 1000, 2), bars_8ft=len(bars)),
              fabrication=dict(ops=[dict(tool=a, operation=b, count=c, how=d) for a, b, c, d in fab_ops],
                               tapped_by_joint={k: dict(size=f"M{m}", holes=n) for k, (m, n) in TAPPED.items()},
                               hardware_items=hw_types))
json.dump(report, open(os.path.join(OUT["reports"], "checks.json"), "w"), indent=1, default=str)

# ====================================================================== fit-test outputs (review S03)
if METAL:
    log("fit test: cut files, report, rig render, letter templates")
    ft_rep = FT.main()
    log("board check: 1:1 paper template (fit-test/board_check_letter.pdf)")
    import board_check as BC
    BC.main()
    log("printed test-fit kit PT01-PT06 (fit-test/print/)")
    import print_fit as PF
    print_kit = PF.main()
else:
    log(f"{VARIANT} variant: the fit-test kit is shared; build the metal variant to regenerate fit-test/")
    ft_rep, print_kit = None, dict(checks={})

# ====================================================================== pass / fail (review S04)
problems = [f"check {k}" for k in fails] + [f"DFM {r['part']} {r['rule']}" for r in dfm_fail]
problems += [f"print kit {k}" for k, v in print_kit["checks"].items() if not v["ok"]]
problems += [f"fit-test rig {k}: {v}" for k in ("interference_closed", "interference_withdrawn_open")
             for v in (ft_rep or {}).get(k, [])]          # code review C7
if not FAST:
    problems += [f"overlap {i['a']} / {i['b']}" for i in inter if not i["expected"]]
    problems += [f"assembly {s_['step']}" for s_ in assembly["insertion"] if not s_["ok"]]
    problems += [f"fastener {c_['hits']} at {c_['at']}" for c_ in assembly["fasteners"]["conflicts"]]
    problems += [f"split {x}" for x in connect["one_piece"]["split"]]
    problems += [f"floating part {x}" for x in connect["contacts"]["isolated"]]
    problems += [f"detached group {g}" for g in connect["contacts"]["detached"]]
    log("picture sheets: drawings/revC_cut_parts.png, revC_printed_parts.png")
    import parts_atlas
    parts_atlas.main(OUTROOT)
if problems:
    log(f"FAIL: {len(problems)} problem(s): " + "; ".join(problems[:12]))
    sys.exit(1)
log("done: all checks pass")
