"""Rev C chassis: every sheet, angle, printed and purchased-envelope part, placed.

build() returns a list of Part records.  Sheet parts carry their SheetPart spec so the
flat pattern is generated from the same numbers as the folded solid.
"""
from __future__ import annotations
import json
import math
import os
from dataclasses import dataclass, field
from params import *            # noqa: F401,F403
from params import outside_setback
from geom import box, cyl, angle_x, angle_y, angle_z, union, cut
from sheetpart import SheetPart
import sled as SL
from build123d import Location, Axis

PSU_TONGUE_Y = (570.0, 620.0)   # 6 mm tongues centred on the crowns at 570 / 620 (clear of the bend zones)
PSU_TONGUE_W = 6.0
FIT_CLR = max(0.25, (WJ_MIN_HOLE + 0.1 - T) / 2)   # per side, tongue-in-slot (slot >= 1.6 wide to pierce)
PSU_TOP_TONGUE_Y = (520.0, 640.0)  # fold over S14 (no fasteners inside the PSU slots)
EAR_BOLT_Z = (116.0, 125.0)        # M5 into the tapped top rail web
ROOF_Y1 = BP_Y - 6.5 - 1.0         # roof ends 1 mm ahead of the 815TQ connector housings (boards drop past it)
NUT, NUT_BARE, HEAD_BTN, HEAD_WAFER, TIP_TF, SPEED = (2.9, 7.0), (2.4, 6.4), (1.65, 5.7), (1.0, 6.0), (2.4, 3.0), (2.0, 9.0)
HEAD_BTN4, NYLOC4, WAFER4 = (2.2, 7.6), (5.0, 8.1), (1.5, 8.0)      # M4 button head, M4 nyloc, M4 wafer head
M4_HOLE, TF_PILOT = 4.5, 2.7                                        # M4 clearance; M3 thread-forming pilot
CLIP_L = 15.7                                                       # A11 clip angle length
HERE = os.path.dirname(os.path.abspath(__file__))
R1_JSON = os.path.join(HERE, "..", "rear-module", "rear_dimensions.json")

C_SHEET, C_SHEET2, C_ANGLE = "#a9b4bd", "#8e9aa5", "#6f8191"
C_PRINT, C_HANDLE, C_LATCH = "#2f3438", "#3a4046", "#c0392b"
C_BUY = dict(mb="#2e6b4f", bp="#2f7d5b", drive="#9fa8b0", fan="#3b3f44", psu="#b9bec2",
             cooler="#c8cdd1", card="#3d8a5e", dimm="#25523c")


@dataclass
class Part:
    name: str
    kind: str                 # sheet | hat | angle | print | buy | hw
    qty: int
    solids: list
    color: str
    spec: object = None
    note: str = ""
    collide: bool = True      # include in the interference check
    extra: dict = field(default_factory=dict)


# ============================================================== sheet parts
def sheet_parts():
    P = []
    X, Y, Z = (1, 0, 0), (0, 1, 0), (0, 0, 1)
    NX, NY, NZ = (-1, 0, 0), (0, -1, 0), (0, 0, -1)

    # ---- S01 floor pan (deck bottom skin) -------------------------------------
    side_holes = [40.0, 125.0, 185.0, 270.0, 370.0, 470.0, 570.0, 650.0]   # 8 a side; nuts clear the fan wall
    P.append(SheetPart("S01_floor_pan", 1, W_IN, D - T, (T, 0, 0), X, Z,
                       flanges=dict(W=dict(L=12.0, holes=side_holes), E=dict(L=12.0, holes=side_holes)),
                       fasten=dict(W=dict(inner=NUT, outer=HEAD_BTN), E=dict(inner=NUT, outer=HEAD_BTN)),
                       note="Flat floor (OEM-style, no hats): side flanges to the skins (J01); locating slots for "
                            "the dividers, fan wall and PSU divider; standoff holes transfer-drilled (M02).",
                       color=C_SHEET2))

    # ---- S01: A11 foot-clip screws (M3 wafer head under the floor, nut on the clip) ----
    P[0].features += [("circle", x - T, y, HOLE_D) for (x, y) in post_foot_xy()]
    psu_div_x = PSU_DIV_X

    # ---- S04 side skins -----------------------------------------------------------
    ear_bolts = [("circle", 11.1, z, 5.3) for z in EAR_BOLT_Z]
    ear_bolts += [("circle", y, 116.0, HOLE_D) for y in J03_Y]                    # J03 -> tapped A01
    ear_bolts += [("circle", y, z, HOLE_D) for y in J04_Y for z in J04_Z]          # J04 -> tapped A06/A07
    ear_bolts += [("circle", y, z, HOLE_D) for (y, z) in CLIP_SKIN_YZ]           # J13 A11 clips (M3)
    lip_span = (232.0, D - T - AT - A - 4.0)        # stops ahead of the A03 corner clips
    P.append(SheetPart("S04_side_skin_L", 1, D, LID_IN, (0, 0, 0), Y, X, features=list(ear_bolts),
                       flanges=dict(N=dict(L=SKIN_LIP, dir=+1, span=lip_span)),
                       note="Outside skin with a 4 mm inward top lip (lid seat). Ear bolts M5 into the tapped top rail.",
                       color=C_SHEET, rivets=False))
    P.append(SheetPart("S04_side_skin_R", 1, D, LID_IN, (W - T, 0, 0), Y, X, features=list(ear_bolts),
                       flanges=dict(N=dict(L=SKIN_LIP, dir=-1, span=lip_span)),
                       note="Mirror of left: the lip folds the other way.", color=C_SHEET, rivets=False))

    # ---- S05 lid -------------------------------------------------------------------
    lid_holes = []
    for x in (T + A / 2 + T, W - T - A / 2 + T):
        for y in (40, 120):
            lid_holes.append(("circle", x, y, 3.4))
    for y in [b + A / 2 for b in BRIDGE_Y] + [BP_Y + BP_T + BP_PAD + AT + A / 2, D - T - A / 2]:
        for x in (W / 2 - 110, W / 2, W / 2 + 110):
            lid_holes.append(("circle", x + T, y, 3.4))
    P.append(SheetPart("S05_lid", 1, W + 2 * T, D, (-T, 0, H - T), X, Z,
                       flanges=dict(W=dict(L=12.0, dir=-1, span=(A + 0.5, D)),
                                    E=dict(L=12.0, dir=-1, span=(A + 0.5, D)),
                                    S=dict(L=H - BAND_Z1, dir=-1, span=(2 * T, W))),
                       features=lid_holes, rivets=False,
                       note="Lid assembly: carries the A02 stiffeners. Seats on the front rails, skin lips, BP bridge, fan-wall flange and rear rail.",
                       color=C_SHEET))

    # ---- S06 rear panel (R1 layout converted to Rev C coordinates) -------------
    feats, notches, rects = [], [], []
    r1 = json.load(open(R1_JSON))["features"]
    for f in r1:
        fid = f["id"]
        if fid.startswith(("vent", "seam", "upper_mount")):
            continue
        if f["shape"] == "rect":
            xf = rear_to_front(f["x"], f["w"]) - T
            z0 = f["z"] + REAR_DZ
            if z0 < WJ_MIN_WEB + 1.0:            # PSU windows: the PSUs sit on the floor now
                notches.append([xf, xf + f["w"], z0 + f["h"]])
            else:
                rects.append([xf, z0, xf + f["w"], z0 + f["h"]])
        elif f["shape"] == "circle":
            xf = rear_to_front(f["x"]) - T
            dz_ = 1.5 if fid == "clamp_LP_23" else 0.0      # 2 mm web to the COM window
            feats.append(("circle", xf, f["z"] + REAR_DZ + dz_, f["d"]))
        elif f["shape"] == "poly":
            feats.append(("poly", [(rear_to_front(p[0]) - T, p[1] + REAR_DZ) for p in f["points"]]))
    for r, z0 in enumerate((56.0, 68.0, 80.0, 92.0)):
        for c in range(20):
            x0 = 14.0 + c * 20.6 + (10.3 if r % 2 else 0)
            if x0 + 14 < W_IN - 10:
                feats.append(("rect", x0, z0, x0 + 14.0, z0 + 8.0))
    rects.sort()
    mr = []
    for r_ in rects:                           # windows < WJ_MIN_WEB apart at the same height -> one window
        for m in mr:
            if 0 <= r_[0] - m[2] < WJ_MIN_WEB and abs(r_[1] - m[1]) < 0.6 and abs(r_[3] - m[3]) < 0.6:
                m[2] = max(m[2], r_[2])
                m[1], m[3] = min(m[1], r_[1]), max(m[3], r_[3])
                break
        else:
            mr.append(list(r_))
    feats += [("rect", *r_) for r_ in mr]
    # D-sub shells + their jackscrew holes (1.2 mm web) -> one clearance window each
    polys = [f for f in feats if f[0] == "poly"]
    for pf in polys:
        xs = [q[0] for q in pf[1]]; zs = [q[1] for q in pf[1]]
        cx, cz = (min(xs) + max(xs)) / 2, (min(zs) + max(zs)) / 2
        near = [f for f in feats if f[0] == "circle" and abs(f[1] - cx) < 16 and abs(f[2] - cz) < 8]
        if near:
            x0 = min([min(xs)] + [f[1] - f[3] / 2 - 0.5 for f in near]); x1 = max([max(xs)] + [f[1] + f[3] / 2 + 0.5 for f in near])
            feats = [f for f in feats if f is not pf and f not in near]
            feats.append(("rect", x0, min(zs), x1, max(zs)))
    notches.sort()
    merged = []
    for n_ in notches:                         # two PSU windows 2 mm apart -> one notch (S13 separates them)
        if merged and n_[0] - merged[-1][1] < 5.0:
            merged[-1][1] = max(merged[-1][1], n_[1])
            merged[-1][2] = max(merged[-1][2], n_[2])
        else:
            merged.append(list(n_))
    feats += [("notch_s", a, b, z1) for a, b, z1 in merged]
    P.append(SheetPart("S06_rear_panel", 1, W_IN, LID_IN, (T, D, 0), X, NY,
                       flanges=dict(W=dict(L=12.0, dir=+1, span=(12.5, 108.0)),
                                    E=dict(L=12.0, dir=+1, span=(50.0, 108.0))),
                       fasten=dict(W=dict(inner=NUT, outer=HEAD_BTN), E=dict(inner=NUT, outer=HEAD_BTN)),
                       features=feats,
                       note="R1 apertures (QRG/photo-scaled, +/-1..1.5 mm) shifted to the 443 body. Cardboard fit pattern first (M13).",
                       color=C_SHEET))

    # ---- S07 front band (intake + control panel) ---------------------------------
    bfeat = []
    for (cid, kind, dx, zc, size) in CONTROLS:
        u = W - dx - (T + AT)
        v = zc - BAND_Z0
        if kind == "usb":
            bfeat.append(("rect", u - size[0] / 2, v - size[1] / 2, u + size[0] / 2, v + size[1] / 2))
            for s in (-1, 1):
                bfeat.append(("circle", u + s * 0, v + s * 0, 0.0))  # placeholder removed below
        else:
            bfeat.append(("circle", u, v, size))
    bfeat = [f for f in bfeat if not (f[0] == "circle" and f[3] == 0.0)]
    # intake slots across the rest of the band (OEM-style rows), stop before the controls
    cp_left = W - max(c[2] for c in CONTROLS) - 10.0
    for r, v0 in enumerate((4.0, 10.5, 17.0)):
        for c in range(40):
            u0 = 8.0 + c * 26.0 + (13.0 if r % 2 else 0)
            if u0 + 20.0 < cp_left - T - AT:
                bfeat.append(("rect", u0, v0, u0 + 20.0, v0 + 4.0))
    P.append(SheetPart("S07_front_band", 1, W_IN - 2 * AT, BAND_Z1 - BAND_Z0, (T + AT, T, BAND_Z0), X, NY,
                       flanges=dict(S=dict(L=22.0, dir=-1, holes=[DIV_X[k] + PITCH / 2 - (T + AT) for k in range(3)]),
                                    N=dict(L=15.0, dir=-1, holes=[8.0, W_IN - 2 * AT - 8.0])),
                       fasten=dict(S=dict(inner=NUT, outer=HEAD_WAFER), N=dict(inner=HEAD_BTN)),
                       features=bfeat,
                       note="Perforated intake strip above the bay + OEM-position control cluster at the right.",
                       color=C_SHEET))

    # ---- S08 cage roof -------------------------------------------------------------
    P.append(SheetPart("S08_cage_roof", 1, W_IN, ROOF_Y1 - T, (T, T, ROOF_Z), X, Z,
                       flanges=dict(W=dict(L=8.0, holes=[]), E=dict(L=8.0, holes=[]),
                                    N=dict(L=8.0, holes=[])),
                       note="Top of the bay box. Lowered onto the dividers; their top tabs pass through its slots and fold flat (no screws).",
                       color=C_SHEET2))

    # ---- S09/S10/S11 dividers -----------------------------------------------------
    hgt = ROOF_Z - DECK_TOP
    for k, xd in enumerate(DIV_X):
        feats = []
        right_lane = k < NL
        left_lane = k > 0
        for r in range(NR):
            vb = ROW_BASE[r] - DECK_TOP
            if right_lane:
                if r > 0:                       # row 0 slides on the floor
                    for y in LEDGE_Y_RIGHT:
                        feats.append(("lance", y - DIV_Y0, y - DIV_Y0 + LEDGE_LEN, vb, LEDGE_PROTRUDE, +1))
                feats.append(("rect", HOOK_WIN["y0"] - DIV_Y0, vb + HOOK_WIN["dz0"],
                              HOOK_WIN["y1"] - DIV_Y0, vb + HOOK_WIN["dz1"]))
            if left_lane and r > 0:
                for y in LEDGE_Y_LEFT:
                    feats.append(("lance", y - DIV_Y0, y - DIV_Y0 + LEDGE_LEN, vb, LEDGE_PROTRUDE, -1))
        feats += [("tab_s", y - DIV_Y0 - TAB_W / 2, y - DIV_Y0 + TAB_W / 2, T) for y in DIV_TAB_Y_BOT]
        feats += [("tongue_n", y - DIV_Y0 - TAB_W / 2, y - DIV_Y0 + TAB_W / 2, T + DIV_TAB_FOLD) for y in DIV_TAB_Y_TOP]
        name = ("S10_divider_outer_L" if k == 0 else
                "S11_divider_outer_R" if k == NL else f"S09_divider_inner_{k}")
        P.append(SheetPart(name, 1, DIV_Y1 - DIV_Y0, hgt, (xd - T_DIV / 2, DIV_Y0, DECK_TOP), Y, X, t=T_DIV,
                           features=feats,
                           note="Flat divider: bottom tabs locate in floor slots, top tabs pass the roof and fold flat "
                                "(no screws; lane width set by the waterjet). Lanced tabs carry rows 1-2. Deburr/round the front edge.",
                           color=C_SHEET))

    # ---- S12 fan wall (pair) -------------------------------------------------------
    fw = []
    fw_w = W_IN - 2 * AT - 0.4
    for xc in FAN_X:
        u, v = xc - T, FAN_Z - DECK_TOP
        fw.append(("circle", u, v, FAN["bore"]))
        hp = FAN["hole_pitch"] / 2
        for sx in (-1, 1):
            for sz in (-1, 1):
                fw.append(("circle", u + sx * hp, v + sz * hp, FAN["hole_d"]))
    for u in (A / 2, W_IN - A / 2):
        for v in (25.0, 65.0, 100.0):
            fw.append(("circle", u, v, 4.3))
    for uc in (22.0, W_IN - 22.0):
        fw.append(("notch_s", uc - 6.0, uc + 6.0, 9.0))           # side cable passes at floor level
    for uc in ((FAN_X[0] + FAN_X[1]) / 2 - T, (FAN_X[1] + FAN_X[2]) / 2 - T):
        fw.append(("rect", uc - 5.0, 4.0, uc + 5.0, 18.0))        # centre cable passes
    fw = [(f[0], f[1] - AT - 0.2, *f[2:]) if f[0] == "circle" else
          (f[0], f[1] - AT - 0.2, f[2] - AT - 0.2, f[3]) if f[0] == "notch_s" else
          (f[0], f[1] - AT - 0.2, f[2], f[3] - AT - 0.2, f[4]) for f in fw]
    fw += [("tab_s", u - TAB_W / 2, u + TAB_W / 2, T) for u in (45.0, 140.0, fw_w / 2, fw_w - 140.0, fw_w - 45.0)]
    P.append(SheetPart("S12_fan_wall", 1, fw_w, LID_IN - DECK_TOP, (T + AT + 0.2, FAN_WALL_Y + T, DECK_TOP), X, NY,
                       flanges=dict(N=dict(L=12.0, dir=+1, holes=[60.0, fw_w / 2, fw_w - 60.0])),
                       fasten=dict(N=dict(inner=SPEED, outer=HEAD_BTN)),
                       features=fw,
                       note="1/32 fan bulkhead: bottom tabs in floor slots, 6 x M4 to the fan posts, top flange to the lid. "
                            "3 x NF-A12x25 on the rear face, pulling through.",
                       color=C_SHEET2))

    # ---- S13 PSU divider (pair) and S14 PSU cage top -----------------------------
    py0 = D - T - PSU["l"]
    dy = py0 + 2.0
    psu_top = PSU_Z0 + PSU["h"] + 0.5                 # PSUs ride on the skids now
    P.append(SheetPart("S13_PSU_divider", 1, PSU["l"] - 2.0, psu_top - DECK_TOP,
                       (psu_div_x - T, dy, DECK_TOP), Y, X,
                       features=[("tab_s", y - TAB_W / 2 - dy, y + TAB_W / 2 - dy, T) for y in PSU_TONGUE_Y] +
                                [("tongue_n", y - dy, y + 12.0 - dy, T + 3.0) for y in PSU_TOP_TONGUE_Y],
                       note="1/32 wall between the PSU bays: bottom tabs in floor slots, top tongues through S14, folded flat.",
                       color=C_SHEET2))
    psu2_x0 = rear_to_front(84.221, 74.5)
    cage_x0 = psu2_x0 - T - 0.1
    P.append(SheetPart("S14_PSU_cage_top", 1, W - T - cage_x0, PSU["l"],
                       (cage_x0, py0, psu_top), X, Z,
                       flanges=dict(W=dict(L=psu_top - DECK_TOP + T, dir=-1, holes=[]), E=dict(L=12.0, dir=-1)),
                       fasten=dict(E=dict(inner=NUT, outer=HEAD_BTN)),
                       note="Top + left wall of the PSU bay; S13 top tongues fold over it. Latch slot transfer-cut (M11).",
                       color=C_SHEET2))

    # ---- S17 PSU skids: 4 stacked flat strips under each PSU side ---------------------
    sk_y0, sk_y1 = py0 + 5.0, D - T - 5.0
    places = [((x - SKID_W / 2, sk_y0, DECK_TOP), X, Z) for x in psu_skid_x()]
    scr = [(SKID_W / 2, y - sk_y0) for y in (sk_y0 + 30.0, sk_y1 - 30.0)]
    P.append(SheetPart("S17a_PSU_skid_base", 4, SKID_W, sk_y1 - sk_y0, *places[0],
                       placements=places[1:], features=[("circle", u, v, HOLE_D) for u, v in scr],
                       note="Bottom layer of a PSU skid (M3 wafer screw from below).", color=C_SHEET2))
    places2 = [((x - SKID_W / 2, sk_y0, DECK_TOP + T), X, Z) for x in psu_skid_x()]
    P.append(SheetPart("S17b_PSU_skid_layer", 4 * (PSU_SKID_LAYERS - 1), SKID_W, sk_y1 - sk_y0, *places2[0],
                       placements=places2[1:], layers=PSU_SKID_LAYERS - 1,
                       features=[("circle", u, v, 6.8) for u, v in scr],
                       note="Upper skid layers: 6.8 mm holes recess a DIN 439 M3 low nut below the PSU.", color=C_SHEET2))
    P[0].features += [("circle", x - T, sk_y0 + v, HOLE_D) for x in psu_skid_x() for (_, v) in scr]

    # ---- S15 backplane clips ----------------------------------------------------
    # (kept as a simple formed strip; see BUILD.md for the bend sequence)
    return P


DIV_TAB_Y_BOT = (30.0, 90.0, 150.0)            # divider bottom tabs (floor slots)
DIV_TAB_Y_TOP = (40.0, 95.0, 135.0)            # divider top tabs (through the roof, folded)
DIV_TAB_FOLD = 4.0                             # folded length lying on the roof
PSU_DIV_X = (rear_to_front(84.221, 74.5) + 74.5 + rear_to_front(7.746, 74.5)) / 2
YB_POST = BP_Y + BP_T + BP_PAD                    # BP post front face
POST_FOOT_DX = A / 2 - 2 * AT - (A - AT) / 2       # A11 foot-clip screw x, from the post centre
J03_Y = (30.0, 70.0, 110.0, 150.0)
J04_Y = (YB_POST + AT + (A - AT) / 2, FAN_WALL_Y - AT - (A - AT) / 2)
J04_Z = (SKIN_POST_Z0 + 15.0, (SKIN_POST_Z0 + LID_IN - A) / 2, LID_IN - A - 15.0)
ZSK = H - 12.0 - HEAD_BTN[1] / 2 - 0.35          # clip skin screw: button head under the lid side flange
NYLOC3 = (4.0, 6.4)
CLIP_SKIN_YZ = [(YB_POST + 2 * AT + AT + (A - AT) / 2, ZSK), (D - T - 2 * AT - (A - AT) / 2, ZSK)]


def clip_defs():
    """A11 clip angles, modelled: 2 per bridge (A04, A03 ends) + one foot per BP post.
    Each returns its solid and its two M4 screws as (head_start, axis, head, nut_or_None)."""
    out = []
    zc0, zc1 = LID_IN - A, LID_IN - AT
    zm = (zc0 + zc1) / 2
    for side, sx in (("L", +1), ("R", -1)):
        xs = T if sx > 0 else W - T                   # skin inner face
        def xb(a, b):
            return (xs + sx * a, xs + sx * b)
        # A04 ends: clip behind the bridge web
        yw0, yw1 = YB_POST + AT, YB_POST + 2 * AT
        s = box(*xb(0, AT), yw1, yw1 + A, zc0, zc1) + box(*xb(0, A), yw1, yw1 + AT, zc0, zc1)
        ys = CLIP_SKIN_YZ[0][0]
        xw = xs + sx * (AT + (A - AT) / 2)
        out.append(dict(name=f"A11_clip_A04_{side}", solid=s, screws=[
            (((xs - sx * T), ys, ZSK), (-sx, 0, 0), HEAD_BTN, ((xs + sx * AT), ys, ZSK), (sx, 0, 0), NYLOC3),
            ((xw, yw0, zm), (0, -1, 0), HEAD_BTN4, (xw, yw1 + AT, zm), (0, 1, 0), NYLOC4)]))
        # A03 ends: clip in front of the rear-rail web; web screw taps into A03 (rear panel behind)
        yr = D - T - AT
        s = box(*xb(0, AT), yr - A, yr, zc0, zc1) + box(*xb(0, A), yr - AT, yr, zc0, zc1)
        ys = CLIP_SKIN_YZ[1][0]
        out.append(dict(name=f"A11_clip_A03_{side}", solid=s, screws=[
            (((xs - sx * T), ys, ZSK), (-sx, 0, 0), HEAD_BTN, ((xs + sx * AT), ys, ZSK), (sx, 0, 0), NYLOC3),
            ((xw, yr - AT, zm), (0, -1, 0), HEAD_BTN4, None, None, None)]))
    for i, xc in enumerate(bp_post_x()):
        y0, y1 = YB_POST + AT + 0.2, YB_POST + AT + 0.2 + CLIP_L
        xv = xc + A / 2 - AT
        s = box(xv - AT, xv, y0, y1, DECK_TOP, DECK_TOP + A) + box(xv - A, xv, y0, y1, DECK_TOP, DECK_TOP + AT)
        xf = xc + POST_FOOT_DX
        zp = DECK_TOP + AT + (A - AT) / 2
        out.append(dict(name=f"A11_clip_post_foot_{i+1}", solid=s, screws=[
            ((xf, (y0 + y1) / 2, DECK_TOP - T), (0, 0, -1), HEAD_WAFER, (xf, (y0 + y1) / 2, DECK_TOP + AT), (0, 0, 1), NUT),
            ((xc + A / 2, (y0 + y1) / 2, zp), (1, 0, 0), HEAD_BTN4, (xv - AT, (y0 + y1) / 2, zp), (-1, 0, 0), NYLOC4)]))
    return out


def _env(p0, ax, size):
    L, Dd = size
    a0 = tuple(p0[i] + ax[i] * 0.05 for i in range(3))
    a1 = tuple(p0[i] + ax[i] * L for i in range(3))
    return cyl(a0, a1, Dd)


def add_mate_holes(specs):
    """Every flange fastener gets a ROUND hole in the part it lands on (the flange hole is the
    slot).  Returns a report: target, distance to any existing hole it replaced, or 'angle'."""
    rep_ = []
    for sp in specs:
        for fp in sp.flange_hole_points():
            p, o, cfg = fp["outer"], fp["out"], fp["cfg"]
            d_m = cfg.get("mate_d", HOLE_D)
            hit = None
            for tg in specs:
                if tg is sp:
                    continue
                _, U, V, N = tg.frame()
                if abs(sum(o[i] * N[i] for i in range(3))) < 0.999:
                    continue
                mid = tuple(p[i] + o[i] * tg.t / 2 for i in range(3))
                u, v, n = tg.to_local(mid)
                if -0.02 <= n <= tg.t + 0.02 and 0 <= u <= tg.w and 0 <= v <= tg.h:
                    near = [f for f in tg.features if f[0] == "circle" and math.hypot(f[1] - u, f[2] - v) < 3.0]
                    if near:
                        dist = min(math.hypot(f[1] - u, f[2] - v) for f in near)
                        tg.features = [f for f in tg.features if f not in near]
                    else:
                        dist = None
                    tg.features.append(("circle", round(u, 3), round(v, 3), d_m))
                    hit = (tg.name, dist)
                    break
            rep_.append(dict(part=sp.name, edge=fp["edge"], at=[round(q_, 2) for q_ in p],
                             target=hit[0] if hit else "angle/tapped (transfer-drill)",
                             replaced_hole_offset_mm=None if not hit or hit[1] is None else round(hit[1], 3)))
    return rep_


def _tab_boxes(sp):
    """Global boxes (8 corners) of every straight / fold tab: S-edge tab_s, N-edge tongue_n."""
    out = []
    t, h = sp.t, sp.h
    for ft in sp.features:
        if ft[0] == "tab_s":
            u0, u1, L = ft[1:]
            v0, v1 = -L, 0.0
        elif ft[0] == "tongue_n":
            u0, u1, L = ft[1:]
            v0, v1 = h, h + L
        else:
            continue
        corners = [sp.to_global((u, v, n)) for u in (u0, u1) for v in (v0, v1) for n in (0.0, t)]
        out.append((ft[0], corners))
    return out


def add_tab_slots(specs):
    """Cut a slot (FIT_CLR per side) wherever a tab passes through another sheet part."""
    rep_ = []
    for sp in specs:
        for kind, corners in _tab_boxes(sp):
            for tg in specs:
                if tg is sp:
                    continue
                loc = [tg.to_local(g) for g in corners]
                n_lo, n_hi = min(q[2] for q in loc), max(q[2] for q in loc)
                u_lo, u_hi = min(q[0] for q in loc), max(q[0] for q in loc)
                v_lo, v_hi = min(q[1] for q in loc), max(q[1] for q in loc)
                if n_lo <= 0.02 and n_hi >= tg.t - 0.02 and u_lo >= 0 and u_hi <= tg.w and v_lo >= 0 and v_hi <= tg.h:
                    tg.features.append(("rect", round(u_lo - FIT_CLR, 3), round(v_lo - FIT_CLR, 3),
                                        round(u_hi + FIT_CLR, 3), round(v_hi + FIT_CLR, 3)))
                    rep_.append(dict(part=sp.name, tab=kind, target=tg.name,
                                     slot_mm=[round(u_hi - u_lo + 2 * FIT_CLR, 2), round(v_hi - v_lo + 2 * FIT_CLR, 2)]))
                    break
    return rep_


SKID_W = 12.0
PSU_Z0 = 4.16 + REAR_DZ + 0.5                     # PSU underside (R1 window + 0.5), on the skids


def psu_skid_x():
    xs = []
    for xr in (7.746, 84.221):
        x0 = rear_to_front(xr, 74.5) + 0.5
        xs += [x0 + 10.0, x0 + PSU["w"] - 10.0]
    return xs


def post_foot_xy():
    y0 = YB_POST + AT + 0.2
    return [(xc + POST_FOOT_DX, y0 + CLIP_L / 2) for xc in bp_post_x()]


def fastener_envelopes(specs):
    """Clearance solids for every screw head / nut: sheet flanges + angle screws."""
    env = []
    for sp in specs:
        env += sp.fastener_envelopes()
    for xs, sgn in ((0.0, -1), (W, +1)):  # J03 / J04 skin -> tapped angle: button heads outside the skin
        for y in J03_Y:
            env.append(cyl((xs + sgn * 0.05, y, 116.0), (xs + sgn * HEAD_BTN[0], y, 116.0), HEAD_BTN[1]))
        for y in J04_Y:
            for z in J04_Z:
                env.append(cyl((xs + sgn * 0.05, y, z), (xs + sgn * HEAD_BTN[0], y, z), HEAD_BTN[1]))
    for cd in clip_defs():                # J13 A11 clips: M4 heads and nylocs
        for (h0, hax, hs, n0, nax, ns) in cd["screws"]:
            env.append(_env(h0, hax, hs))
            if n0 is not None:
                env.append(_env(n0, nax, ns))
    py0 = D - T - PSU["l"]
    for x in psu_skid_x():                # J18 PSU skids: wafer head under the floor, low nut in the recess
        for y in (py0 + 35.0, D - T - 35.0):
            env.append(cyl((x, y, -0.05), (x, y, -HEAD_WAFER[0]), HEAD_WAFER[1]))
            env.append(cyl((x, y, DECK_TOP + T + 0.05), (x, y, DECK_TOP + T + 1.8), 6.4))
    for (xc, zs) in bp_clip_screws():     # J16 S15: M3 wafer head in front of the clip, tapped post
        env.append(cyl((xc, YB_POST - T - 0.05, zs), (xc, YB_POST - T - HEAD_WAFER[0], zs), HEAD_WAFER[1]))
    return env


def bp_post_x():
    return [BP_X + fv for fv in BP_POST_FV]


# ============================================================== angle parts
def angle_parts():
    out = []
    yb = BP_Y + BP_T + BP_PAD             # post front face

    def add(name, solid, note, length, holes=""):
        out.append(Part(name, "angle", 1, [solid], C_ANGLE, note=note,
                        extra=dict(length=round(length, 1), holes=holes)))

    # A01 top side rails (web against skin, flange under the lid)
    for side, x, h in (("L", T, +1), ("R", W - T, -1)):
        s = angle_y(T, TOP_RAIL_Y1, x, LID_IN, dict(v=-1, h=h))
        add(f"A01_top_rail_{side}", s, "Front top rail over the bay only (ears, band, lid front).", TOP_RAIL_Y1 - T,
            "tap M3: skin screws at z~116 (y 30..150 @40), 2 lid holes, band end hole; tap M5 x2 for the ear")

    def bridge(name, yface, vert_front=True, note=""):
        """Transverse lid-support angle, flush with the top rails, coped ends."""
        hdir = +1 if vert_front else -1
        y = yface
        xa, xb = T + AT, W - T - AT          # vertical leg between rail webs
        vert = box(xa, xb, y, y + hdir * AT, LID_IN - A, LID_IN - AT)
        vert = vert + box(T + A, W - T - A, y, y + hdir * AT, LID_IN - AT, LID_IN)
        hori = box(T + A, W - T - A, y, y + hdir * A, LID_IN - AT, LID_IN)
        add(name, vert + hori, note, xb - xa, "end clips A10 x2; lid M3 holes x3")

    for i, yb_ in enumerate(BRIDGE_Y):
        xa, xb = T + SKIN_LIP + 0.4, W - T - SKIN_LIP - 0.4      # clear the skin lips as the lid drops
        s = box(xa, xb, yb_, yb_ + AT, LID_IN - A, LID_IN - AT) + box(T + A, W - T - A, yb_, yb_ + A, LID_IN - AT, LID_IN)
        add(f"A02_lid_stiffener_{i+1}", s,
            "Screwed UNDER the lid (part of the lid assembly) outside the cooler footprints; lifts out with the lid.",
            xb - xa, "3 x M3 tapped from the lid; vertical leg 433 long, horizontal leg trimmed to 403")
    bridge("A03_rear_top_rail", D - T, False, "Rear top cross rail, fitted AFTER the motherboard; clip angles to the skins.")
    bridge("A04_BP_bridge", yb + AT, True, "Backplane bridge; the BP posts bolt to its web.")

    # A05 backplane posts (interior): x-z leg runs up to the BP bridge, y-z leg stops below it
    for i, xc in enumerate(bp_post_x()):
        s = box(xc - A / 2, xc + A / 2, yb, yb + AT, DECK_TOP, LID_IN - AT)
        s = s + box(xc + A / 2 - AT, xc + A / 2, yb, yb + A, DECK_TOP, TOP_RAIL_Z0)
        add(f"A05_BP_post_{i+1}", s, "Backs the backplanes through insulating pads; clip-angle foot to the deck.",
            LID_IN - AT - DECK_TOP, "M3 slots for S15 clips at each inter-board gap; 2 x M4 to A04; y-z leg trimmed 15.9 at top")
    for side, x, ax in (("L", T, +1), ("R", W - T, -1)):
        s = angle_z(SKIN_POST_Z0, TOP_RAIL_Z0, x, yb, dict(ax=ax, ay=+1))
        add(f"A06_BP_end_post_{side}", s, "End post on the skin; left one takes the 815TQ corner mounting hole.",
            TOP_RAIL_Z0 - SKIN_POST_Z0, "M3 at each board's corner hole (transfer, M07); skin rivets")

    # A07 fan-wall posts
    for side, x, ax in (("L", T, +1), ("R", W - T, -1)):
        s = angle_z(SKIN_POST_Z0, TOP_RAIL_Z0, x, FAN_WALL_Y, dict(ax=ax, ay=-1))
        add(f"A07_fan_post_{side}", s, "Fan wall bolts to the inward leg; outer leg riveted to the skin.",
            TOP_RAIL_Z0 - SKIN_POST_Z0, "3 x M4 to S12 at z+25/65/100; skin rivets")

    # A09 rack ears
    for side, x, ax in (("L", 0.0, -1), ("R", W, +1)):
        ear = angle_z(0.0, LID_IN, x, 0.0, dict(ax=ax, ay=+1))
        tools = []
        xh = (W / 2 - EIA_HOLE_HALF) if side == "L" else (W / 2 + EIA_HOLE_HALF)
        for z in EAR_HOLE_Z:
            tools.append(box(xh - 5.0, xh + 5.0, -1, AT + 1, z - 3.3, z + 3.3))
        for z in EAR_BOLT_Z:
            tools.append(cyl((x - ax * 5, 11.1, z), (x + ax * 1, 11.1, z), 5.3))
        add(f"A09_rack_ear_{side}", cut(ear, tools),
            "Ear flange in front of the rack post; side leg (behind) keeps 449.35 mm < 450.",
            H, "3 x 10x6.6 rack slots; 3 x M5 through skin")

    # A10 control panel bracket (behind the band, right end)
    xb1 = W - T - 3.6
    xb0 = xb1 - CP_BRACKET_LEN
    z0 = BAND_Z1 - A - 3.15
    s = angle_x(xb0, xb1, T, z0, dict(v=+1, h=+1))
    tools = []
    for (cid, kind, dx, zc, size) in CONTROLS:
        xc = W - dx
        if kind == "usb":
            tools.append(box(xc - size[0] / 2, xc + size[0] / 2, -1, AT + 2, zc - size[1] / 2, zc + size[1] / 2))
        else:
            tools.append(cyl((xc, -1, zc), (xc, AT + 2, zc), size))
    add("A10_control_bracket", cut(s, tools),
        "3.2 mm aluminium panel behind the band: gives switch/USB nuts real thread engagement.",
        CP_BRACKET_LEN, "match S07 control holes (drill through both together)")
    for cd in clip_defs():
        add(cd["name"], cd["solid"], "Clip angle (or bought 3/4 in corner brace): 2 x M4.", CLIP_L,
            "2 x M4 clearance, one per leg (transfer from the skin / crown hole)")
    return out


def clip_angles():
    """A11 clip angles (or bought 3/4 in corner braces): A03/A04 ends to skins, BP post feet."""
    return len(clip_defs())


def _bp_clip_z():
    return [bp_z0(0) - T / 2] + [(bp_z0(r) + BP_H + bp_z0(r + 1)) / 2 for r in range(NR - 1)] + \
           [bp_z0(NR - 1) + BP_H + 0.7]


CLIP_BASE, CLIP_SCREW = 14.0, 6.0      # S15 base height; screw 6 mm from the tongue (head clears it)


def _clip_dir(i):
    """-1: the base stands ABOVE the tongue, behind where the UPPER board will sit, so the clip
    slides in from the front over the lower board and its screw is driven from the front before
    the upper board drops in (a base behind the lower board could never be reached)."""
    return -1


def bp_clip_screws():
    """(x, z) of each S15 screw: slot centre, CLIP_SCREW from the tongue on the base side."""
    return [(xc, zc - _clip_dir(i) * CLIP_SCREW) for xc in bp_post_x() for i, zc in enumerate(_bp_clip_z())]


# ============================================================== backplane clips (sheet, small)
def bp_clips():
    """Formed clip in each inter-board gap at every interior post: seat tongue + top lip."""
    sols = []
    yb = BP_Y + BP_T + BP_PAD
    zs = _bp_clip_z()
    for xc in bp_post_x():
        for i, zc in enumerate(zs):
            s = _clip_dir(i)                       # one flat part; the bottom clip is fitted upside down
            base = box(xc - 6, xc + 6, yb - T, yb, zc + s * T / 2, zc - s * CLIP_BASE)
            tongue = box(xc - 6, xc + 6, BP_Y - T, yb - T, zc - T / 2, zc + T / 2)
            if i == 0:                             # S15b seat: a lip here would hit row-0's SATA housings
                sols.append(base + tongue)
                continue
            lip = box(xc - 6, xc + 6, BP_Y - T, BP_Y, zc - 2.2, zc - T / 2)    # Z-clip: lip DOWN over the lower board
            sols.append(base + tongue + lip)
    return sols


# ============================================================== purchased envelopes
def purchased():
    out = []
    # motherboard with PSU recess
    py0 = D - T - PSU["l"]
    psu2_x0 = rear_to_front(84.221, 74.5)
    mb = box(MB_X, MB_X + MB_W, MB_Y0, MB_Y1, PCB_Z, PCB_Z + PCB_T)
    mb = mb - box(psu2_x0 - 2.0, W, py0 - 2.0, D, PCB_Z - 1, PCB_Z + PCB_T + 1)
    out.append(Part("MB_X10DRU-XLL_envelope", "buy", 1, [mb], C_BUY["mb"],
                    note="431.8 x 426.72 [PUB]; PSU recess outline is a placeholder (M01)."))
    coolers = []
    for (xc, yc) in COOLER_XY:
        z0 = PCB_Z + PCB_T + IHS_ABOVE_PCB
        c = box(xc - COOLER["w"] / 2, xc + COOLER["w"] / 2, yc - COOLER["d"] / 2, yc + COOLER["d"] / 2,
                z0 + 25.0, z0 + COOLER["h"])
        c = c + box(xc - 22, xc + 22, yc - 22, yc + 22, z0, z0 + 25.0)
        coolers.append(c)
    out.append(Part("NH-D9DX_i4_3U_envelope", "buy", 2, coolers, C_BUY["cooler"],
                    note="Socket centres are placeholders scaled from the OEM top photo (M04)."))
    dimms = []
    for (xc, yc) in COOLER_XY:
        for side in (-1, 1):
            for i in range(4):
                x = xc + side * (50.0 + i * 6.0)
                dimms.append(box(x - 0.7, x + 0.7, yc - 70, yc + 70, PCB_Z + PCB_T, PCB_Z + PCB_T + 31.0))
    out.append(Part("DDR4_RDIMM_envelopes", "buy", 16, dimms, C_BUY["dimm"],
                    note="Illustrative DIMM banks beside each socket (placeholder positions)."))
    psus = []
    for xr in (7.746, 84.221):
        x0 = rear_to_front(xr, 74.5) + 0.5
        z0 = 4.16 + REAR_DZ + 0.5
        psus.append(box(x0, x0 + PSU["w"], D - PSU["l"] + 2.0, D + 4.0, z0, z0 + PSU["h"]))
    out.append(Part("PWS-751P-1R_envelope", "buy", 2, psus, C_BUY["psu"], note="73.5 x 40 x 203 [PUB]"))
    fans = []
    for xc in FAN_X:
        f = box(xc - 60, xc + 60, FAN_WALL_Y + T, FAN_WALL_Y + T + FAN["depth"], FAN_Z - 60, FAN_Z + 60)
        f = f - cyl((xc, FAN_WALL_Y, FAN_Z), (xc, FAN_WALL_Y + 40, FAN_Z), 112.0)
        f = f + cyl((xc, FAN_WALL_Y + T + 1, FAN_Z), (xc, FAN_WALL_Y + T + FAN["depth"] - 1, FAN_Z), 40.0)
        fans.append(f)
    out.append(Part("NF-A12x25_PWM", "buy", 3, fans, C_BUY["fan"], note="120 x 120 x 25 [PUB]"))
    bps = []
    for r in range(NR):
        z0 = bp_z0(r)
        b = box(BP_X, BP_X + BP_W, BP_Y, BP_Y + BP_T, z0, z0 + BP_H)
        for cx in BP_CONN_X:
            b = b + box(BP_X + cx - 21.8, BP_X + cx + 21.8, BP_Y - 6.5, BP_Y, z0 + BP_CONN_Z - 3.2, z0 + BP_CONN_Z + 3.2)
        bps.append(b)
    out.append(Part("BPN-SAS-815TQ_envelope", "buy", NR, bps, C_BUY["bp"],
                    note="~422.6 x 29.2 [EST]; connector housings at scaled centres."))
    # PCIe cards (horizontal, on the factory risers), envelopes only
    cards = []
    for fid, L in (("PCIe_FH_lower", 266.7), ("PCIe_FH_upper", 266.7), ("PCIe_LP", 168.0)):
        f = next(ff for ff in json.load(open(R1_JSON))["features"] if ff["id"] == fid)
        x0 = rear_to_front(f["x"], f["w"]) + 2.0
        x1 = x0 + f["w"] - 4.0
        zc = f["z"] + REAR_DZ + f["h"] / 2
        cards.append(box(x0, x1, D - T - L, D - T - 1.0, zc - 1.0, zc + 1.0) +
                     box(x0 + 8, x1 - 8, D - T - L + 20, D - T - 20, zc + 1.0, zc + 9.0))
    out.append(Part("PCIe_card_envelopes", "buy", 3, cards, C_BUY["card"],
                    note="FH cards 266.7 long on RSC-R1UW-2E16, LP card on RSC-R1UW-E8R; riser supports HOLD (M08-M10)."))
    return out


# ============================================================== sleds
def sled_set(open_lane=None):
    body = SL.sled_body()
    hnd = SL.handle(0.0)
    hnd_open = SL.handle(SL.HANDLE_MAX_DEG)
    lat = SL.latch()
    spn = SL.fibre_spine()
    drv = SL.drive_envelope()
    bodies, handles, latches, spines, drives = [], [], [], [], []
    for r in range(NR):
        for k in range(NL):
            loc = Location((lane_x(k), 0.0, ROW_BASE[r]))
            pulled = (open_lane == (r, k))
            dy = -40.0 if pulled else 0.0
            l2 = Location((lane_x(k), dy, ROW_BASE[r]))
            bodies.append(body.moved(l2))
            handles.append((hnd_open if pulled else hnd).moved(l2))
            latches.append(lat.moved(l2))
            spines.append(spn.moved(l2))
            drives.append(drv.moved(l2))
    return [
        Part("P01_sled_body", "print", NR * NL, bodies, C_PRINT, note="PETG, upright, 0.2 mm layers, 5 walls"),
        Part("P02_handle", "print", NR * NL, handles, C_HANDLE, note="PETG, face down"),
        Part("P03_latch", "print", NR * NL, latches, C_LATCH, note="PETG (red), flat; replaceable flexure"),
        Part("P04_fibre_spine", "print", NR * NL, spines, C_PRINT, note="PETG/PLA+, flat; 2 x 1 mm PMMA fibre"),
        Part("HDD_3.5in_envelope", "buy", NR * NL, drives, C_BUY["drive"], note="101.85 x 147 x 26.11 [PUB]"),
    ], dict(body=body, handle=hnd, latch=lat, spine=spn)


MATE_REPORT, SLOT_REPORT = [], []


def prepared_specs():
    """Sheet specs with generated mating holes and tab slots (used by build and the fit test)."""
    global MATE_REPORT, SLOT_REPORT
    specs = sheet_parts()
    MATE_REPORT = add_mate_holes(specs)
    SLOT_REPORT = add_tab_slots(specs)
    return specs


def build(open_lane=(1, 2)):
    parts = []
    global MATE_REPORT, SLOT_REPORT
    specs = prepared_specs()
    for sp in specs:
        parts.append(Part(sp.name, "sheet", sp.qty * sp.layers, sp.solids(), sp.color, spec=sp, note=sp.note))
    parts.append(Part("FASTENER_ENVELOPES", "env", 0, fastener_envelopes(specs), "#ff00ff", collide=False))
    parts.append(Part("S15_BP_clip", "sheet", len(bp_clips()), bp_clips(), C_SHEET2,
                      note="Seat tongue + lip at each inter-board gap on each interior post; slotted M3."))
    parts += angle_parts()
    sl, uniq = sled_set(open_lane)
    parts += sl
    parts += purchased()
    return parts, uniq
