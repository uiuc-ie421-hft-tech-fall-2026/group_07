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
from geom import box, cyl, cone, angle_x, angle_y, angle_z, union, cut
from sheetpart import SheetPart
import sled as SL
from build123d import Location, Axis, Polygon, Pos, extrude

PSU_TONGUE_Y = (PSU_BAY_Y0 + 55.0, PSU_BAY_Y0 + 110.0)   # bottom tabs of S13 / S18 (bay set by the board, B3)
PSU_TONGUE_W = 6.0
PSU_TOP_TONGUE_Y = (PSU_BAY_Y0 + 12.0, PSU_BAY_Y0 + 140.0)  # fold over S14 (no fasteners inside the PSU slots)
EAR_Y = 11.1                       # ear-to-skin fasteners, y (centre of the ear side leg)
EAR_CSK = {4.5: 8.0, 5.3: 10.0}    # hole d -> 90 deg countersink head d (ISO 10642), flush in the 3.2 leg
EAR_BOLT_D = {4: 4.5, 5: 5.3}[EAR_BOLT_M]
EAR_NUT = (3.0, 9.0)               # M4 DIN 439 low nut + washer inside the skin (length, d)
SCREW_L = dict(J01=5.0, J15b=8.0)  # under-head lengths of the skin screws beside the bay: tips stay
                                   # clear of the outer dividers (M3x5: 0.5 past the nut; M4x8: 1.0)
J07_DX = 6.0                       # band-to-roof screw beside each divider (review V01)
ROOF_FLANGE_L = 12.0               # roof side flanges, screwed to the skins (structure review S2)
ROOF_SKIN_SCREWS = [40.0, 100.0, 160.0]   # along the roof side flange, from its front edge (J21)
SCREW_L["J21"] = 5.0               # M3x5: like J01 the tip must stop short of the outer divider
BAND_FLANGE_L = 24.0               # band bottom flange: its screws clear the row-2 bezels (y <= 9)
REAR_TOP_X = (W / 2 - 110.0, W / 2, W / 2 + 110.0)   # rear panel -> A03 screws (review V07)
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
    # ---- S01: J17 standoff holes, cut once MB_HOLES is measured (M02); until then transfer-drilled
    P[0].features += [("circle", x - T, y, HOLE_D) for (x, y) in (mb_hole_xy(u, v) for (u, v) in MB_HOLES)]
    psu_div_x = PSU_DIV_X

    # ---- S04 side skins -----------------------------------------------------------
    ear_bolts = [("circle", EAR_Y, z, EAR_BOLT_D) for z in EAR_BOLT_Z]           # J15 ear -> tapped A01
    ear_bolts += [("circle", EAR_Y, z, 4.5) for z in EAR_LOW_Z]                  # J15b ear -> skin, nut inside
    ear_bolts += [("circle", y, 116.0, HOLE_D) for y in J03_Y]                    # J03 -> tapped A01
    ear_bolts += [("circle", y, z, HOLE_D) for y in J04_Y for z in J04_Z]          # J04 -> tapped A06/A07
    ear_bolts += [("circle", y, z, HOLE_D) for (y, z) in CLIP_SKIN_YZ]           # J13 A11 clips (M3)
    lip_span = (232.0, D - T - AT - A - 4.0)        # stops ahead of the A03 corner clips
    P.append(SheetPart("S04_side_skin_L", 1, D, LID_IN, (0, 0, 0), Y, X, features=list(ear_bolts),
                       flanges=dict(N=dict(L=SKIN_LIP, dir=+1, span=lip_span)),
                       note="Outside skin with a 4 mm inward top lip (lid seat). Ear bolts M4 into the tapped top rail.",
                       color=C_SHEET, rivets=False))
    P.append(SheetPart("S04_side_skin_R", 1, D, LID_IN, (W - T, 0, 0), Y, X, features=list(ear_bolts),
                       flanges=dict(N=dict(L=SKIN_LIP, dir=-1, span=lip_span)),
                       note="Mirror of left: the lip folds the other way.", color=C_SHEET, rivets=False))

    # ---- S05 lid -------------------------------------------------------------------
    lid_holes = []
    LID_CLR = 0.5                    # lid side flanges clear the skins / screw heads (structure review S4)
    for x in (T + A / 2 + T, W - T - A / 2 + T):
        for y in (40, 120):
            lid_holes.append(("circle", x + LID_CLR, y, 3.4))
    for y in [b + A / 2 for b in BRIDGE_Y] + [BP_Y + BP_T + BP_PAD + AT + A / 2, D - T - A / 2]:
        for x in (W / 2 - 110, W / 2, W / 2 + 110):
            lid_holes.append(("circle", x + T + LID_CLR, y, 3.4))
    P.append(SheetPart("S05_lid", 1, W + 2 * T + 2 * LID_CLR, D, (-T - LID_CLR, 0, H - T), X, Z,
                       flanges=dict(W=dict(L=10.0, dir=-1, span=(A + 0.5, D)),
                                    E=dict(L=10.0, dir=-1, span=(A + 0.5, D)),
                                    S=dict(L=H - BAND_Z1, dir=-1, span=(2 * T + LID_CLR, W + LID_CLR))),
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
            dz_ = CLAMP_LP_LIFT if fid == "clamp_LP_23" else 0.0      # 2 mm web to the COM window
            feats.append(("circle", xf, f["z"] + REAR_DZ + dz_, f["d"]))
        elif f["shape"] == "poly":
            feats.append(("poly", [(rear_to_front(p[0]) - T, p[1] + REAR_DZ) for p in f["points"]]))
    fixed = [f for f in feats]
    def _clear(x0, z0, x1, z1, web=2.5):
        for (nx0, nx1, nz) in notches:            # PSU windows open at the floor
            if x0 < nx1 + web and nx0 - web < x1 and z0 < nz + web:
                return False
        for r_ in rects:
            if x0 < r_[2] + web and r_[0] - web < x1 and z0 < r_[3] + web and r_[1] - web < z1:
                return False
        for f in fixed:
            if f[0] == "circle":
                r_ = f[3] / 2 + web
                if x0 - r_ < f[1] < x1 + r_ and z0 - r_ < f[2] < z1 + r_:
                    return False
        return True
    for r, z0 in enumerate((56.0, 68.0, 80.0, 92.0)):
        for c in range(20):
            x0 = 14.0 + c * 20.6 + (10.3 if r % 2 else 0)
            if x0 + 14 < W_IN - 10:
                feats.append(("rect", x0, z0, x0 + 14.0, z0 + 8.0))
    for r, z0 in ((1, 45.5), (0, 102.0)):      # more exhaust (thermal review T8): only where nothing else is cut
        for c in range(20):
            x0 = 14.0 + c * 20.6 + (10.3 if r % 2 else 0)
            if x0 + 14 < W_IN - 10 and _clear(x0, z0, x0 + 14.0, z0 + 8.0):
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
    feats += [("circle", x - T, REAR_TOP_Z, HOLE_D) for x in REAR_TOP_X]       # J20 -> tapped A03 web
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
    # (no bottom flange: the low card windows, clamp holes and IPMI/LAN ports leave no room for a
    #  fold along the bottom edge; the floor's rear edge is free, see deck_sag in build_all)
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
                       flanges=dict(S=dict(L=BAND_FLANGE_L, dir=-1, holes=[x - (T + AT) for x in j07_x()]),
                                    N=dict(L=15.0, dir=-1, holes=[8.0, W_IN - 2 * AT - 8.0])),
                       fasten=dict(S=dict(inner=NUT, outer=HEAD_WAFER), N=dict(inner=HEAD_BTN)),
                       features=bfeat,
                       note="Perforated intake strip above the bay + OEM-position control cluster at the right. "
                            "Bottom flange screwed to the roof beside every divider: the bay hangs from it.",
                       color=C_SHEET))

    # ---- S08 cage roof -------------------------------------------------------------
    P.append(SheetPart("S08_cage_roof", 1, W_IN, ROOF_Y1 - T, (T, T, ROOF_Z), X, Z,
                       flanges=dict(W=dict(L=ROOF_FLANGE_L, holes=ROOF_SKIN_SCREWS), E=dict(L=ROOF_FLANGE_L, holes=ROOF_SKIN_SCREWS),
                                    N=dict(L=8.0, holes=[])),
                       fasten=dict(W=dict(inner=NUT, outer=HEAD_BTN), E=dict(inner=NUT, outer=HEAD_BTN)),
                       note="Top of the bay box. Lowered onto the dividers; their top tabs pass through its slots and fold flat. "
                            "Side flanges screwed to the skins (J21): the bay hangs from the skins, not only from the band.",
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
            # tray latch-hook window, in the divider on the hook side of each lane (M20)
            if (right_lane and TRAY_HOOK["side"] < 0) or (left_lane and TRAY_HOOK["side"] > 0):
                feats.append(("rect", HOOK_WIN["y0"] - DIV_Y0, vb + HOOK_WIN["dz0"],
                              HOOK_WIN["y1"] - DIV_Y0, vb + HOOK_WIN["dz1"]))
            if left_lane and r > 0:
                for y in LEDGE_Y_LEFT:
                    feats.append(("lance", y - DIV_Y0, y - DIV_Y0 + LEDGE_LEN, vb, LEDGE_PROTRUDE, -1))
        feats += [("tab_s", y - DIV_Y0 - TAB_W / 2, y - DIV_Y0 + TAB_W / 2, T + DIV_TAB_FOLD_BOT) for y in DIV_TAB_Y_BOT]
        feats += [("tongue_n", y - DIV_Y0 - TAB_W / 2, y - DIV_Y0 + TAB_W / 2, T + DIV_TAB_FOLD) for y in DIV_TAB_Y_TOP]
        name = ("S10_divider_outer_L" if k == 0 else
                "S11_divider_outer_R" if k == NL else f"S09_divider_inner_{k}")
        P.append(SheetPart(name, 1, DIV_Y1 - DIV_Y0, hgt, (xd - T_DIV / 2, DIV_Y0, DECK_TOP), Y, X, t=T_DIV,
                           features=feats,
                           note="Flat divider: bottom tabs pass the floor and fold flat under it, top tabs pass the roof "
                                "and fold flat (no screws; lane width set by the waterjet). Lanced tabs carry rows 1-2. "
                                "Deburr/round the front edge.",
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
    for uc in (20.0, W_IN - 20.0):                                # (12 wide: 2.5 mm webs to the post and fan holes)
        fw.append(("notch_s", uc - 6.0, uc + 6.0, 30.0))          # side cable passes, open at the floor so the
    for uc in ((FAN_X[0] + FAN_X[1]) / 2 - T, (FAN_X[1] + FAN_X[2]) / 2 - T):   # cables are laid in before the
        fw.append(("notch_s", uc - 7.0, uc + 7.0, 35.0))          # wall drops over them (power review E2); edge grommet
    fw = [(f[0], f[1] - AT - 0.2, *f[2:]) if f[0] == "circle" else
          (f[0], f[1] - AT - 0.2, f[2] - AT - 0.2, f[3]) if f[0] == "notch_s" else
          (f[0], f[1] - AT - 0.2, f[2], f[3] - AT - 0.2, f[4]) for f in fw]
    fw += [("tab_s", u - TAB_W / 2, u + TAB_W / 2, T + DIV_TAB_FOLD_BOT)        # folded under the floor: the
           for u in (45.0, 110.0, fw_w / 2, fw_w - 110.0, fw_w - 45.0)]         # floor is carried here too (S3)
    P.append(SheetPart("S12_fan_wall", 1, fw_w, LID_IN - DECK_TOP, (T + AT + 0.2, FAN_WALL_Y + T, DECK_TOP), X, NY,
                       flanges=dict(N=dict(L=12.0, dir=+1, holes=[60.0, fw_w / 2, fw_w - 60.0])),
                       fasten=dict(N=dict(inner=SPEED, outer=HEAD_BTN)),
                       features=fw,
                       note="1/32 fan bulkhead: bottom tabs in floor slots, 6 x M4 to the fan posts, top flange to the lid. "
                            "3 x NF-A12x25 on the rear face, pulling through.",
                       color=C_SHEET2))

    # ---- S13 PSU divider (pair) and S14 PSU cage top -----------------------------
    # The PSUs plug into card-edge connectors on the board (v PSU_CONN_V), so the bay is set by the
    # board: walls, skids and cage run from 1 mm behind the PCB edge to the rear panel (review B3/E1).
    py0 = PSU_BAY_Y0
    dy = PSU_BAY_Y0
    bay_l = D - T - PSU_BAY_Y0
    psu_top = PSU_Z0 + PSU["h"] + 0.5                 # PSUs ride on the skids now
    if VARIANT == "metal":           # Rev C.4: the printed variant makes the whole bay one P07 print
        P.append(SheetPart("S13_PSU_divider", 1, bay_l, psu_top - DECK_TOP,
                           (psu_div_x - T, dy, DECK_TOP), Y, X,
                           features=[("tab_s", y - TAB_W / 2 - dy, y + TAB_W / 2 - dy, T) for y in PSU_TONGUE_Y] +
                                    [("tongue_n", y - dy, y + 12.0 - dy, T + 3.0) for y in PSU_TOP_TONGUE_Y],
                           note="1/32 wall between the PSU bays: bottom tabs in floor slots, top tongues through S14, folded flat.",
                           color=C_SHEET2))
        # S18: the right PSU had S13 on its left but 6 mm of air to the skin on its right, so only the
        # rear window steered its inner (connector) end.  Same screwless tab-and-tongue wall as S13.
        P.append(SheetPart("S18_PSU_guide_R", 1, bay_l, psu_top - DECK_TOP,
                           (PSU_GUIDE_X, dy, DECK_TOP), Y, X,
                           features=[("tab_s", y - TAB_W / 2 - dy, y + TAB_W / 2 - dy, T) for y in PSU_TONGUE_Y] +
                                    [("tongue_n", y - dy, y + 12.0 - dy, T + 3.0) for y in PSU_TOP_TONGUE_Y],
                           note="1/32 outer guide of the right PSU bay (0.5 mm from the PSU): bottom tabs in floor "
                                "slots, top tongues through S14, folded flat. Same pattern as S13, no screws.",
                           color=C_SHEET2))
        psu2_x0 = rear_to_front(84.221, 74.5)
        cage_x0 = psu2_x0 - T - 0.1
        P.append(SheetPart("S14_PSU_cage_top", 1, W - T - cage_x0, bay_l,
                           (cage_x0, py0, psu_top), X, Z,
                           flanges=dict(W=dict(L=psu_top - DECK_TOP + T, dir=-1, holes=[]), E=dict(L=12.0, dir=-1)),
                           fasten=dict(E=dict(inner=NUT, outer=HEAD_BTN)),
                           note="Top + left wall of the PSU bay; S13 top tongues fold over it. Latch slot transfer-cut (M11).",
                           color=C_SHEET2))
    else:
        skin_r = next(sp for sp in P if sp.name == "S04_side_skin_R")
        skin_r.features += [("circle", y, z, HOLE_D) for (y, z) in psu_cage_screws()]

    # ---- P05 PSU skids (Rev C.2): printed, located by two pegs in the floor holes, no screws --
    P[0].features += [("circle", x - T, y, HOLE_D) for (x, y) in psu_skid_pegs()]

    # ---- S15 backplane clips ----------------------------------------------------
    # (kept as a simple formed strip; see BUILD.md for the bend sequence)
    return P


DIV_TAB_Y_BOT = (8.0, 30.0, 90.0, 150.0)       # divider bottom tabs (through the floor, folded under it); the
                                               # one at y 8 stiffens the front edge the tray rails enter (D7)
DIV_TAB_Y_TOP = (31.0, 95.0, 135.0)            # divider top tabs (through the roof, folded); the front one sits
                                               # just behind the band flange so the divider hangs from J07
DIV_TAB_FOLD = 4.0                             # folded length lying on the roof
DIV_TAB_FOLD_BOT = 4.0                         # folded length lying under the floor (0.8 thick < HEAD_BELOW_FLOOR)
REAR_TOP_Z = LID_IN - (A + AT) / 2             # middle of the A03 vertical leg
PSU_DIV_X = (rear_to_front(84.221, 74.5) + 74.5 + rear_to_front(7.746, 74.5)) / 2
PSU_GUIDE_X = rear_to_front(7.746, 74.5) + 74.5 + 0.5   # S18 inner face: 0.5 mm outside the R1 PSU opening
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


def _tabs(sp):
    """(kind, u0, u1, v0, v1) of every tab: S-edge tab_s, N-edge tongue_n (local coordinates)."""
    out = []
    for ft in sp.features:
        if ft[0] == "tab_s":
            out.append((ft[0], ft[1], ft[2], -ft[3], 0.0))
        elif ft[0] == "tongue_n":
            out.append((ft[0], ft[1], ft[2], sp.h, sp.h + ft[3]))
    return out


def slot_width(t):
    return max(TAB_SLOT_W, t + 2 * TAB_SLOT_SNUG)


def _trim_to_folds(tg, box_, tab):
    """Keep a tab slot HOLE_BEND_MIN clear of the target's flange folds (waterjet DFM rule; the
    flat's bend line sits outside_setback(t) in from the folded edge).  Only the slot's NARROW side
    facing the fold moves, only while the slot stays >= WJ_MIN_HOLE wide and still clears the tab,
    so the bearing face keeps TAB_SLOT_SNUG.  With 1/64 dividers this is what lets the two outer
    dividers keep alternating slots next to the floor and roof side folds."""
    from waterjet import HOLE_BEND_MIN
    u_lo, u_hi, v_lo, v_hi = box_
    tu = (min(q[0] for q in tab), max(q[0] for q in tab))
    tv = (min(q[1] for q in tab), max(q[1] for q in tab))
    lim = outside_setback(tg.t) + HOLE_BEND_MIN + 0.005
    trim = 0.0
    for edge in tg.flanges:
        a, b = tg._span(edge)
        if edge in "WE" and u_hi - u_lo < v_hi - v_lo and not (v_hi < a or v_lo > b):
            if edge == "W" and u_lo < lim and u_hi - lim >= WJ_MIN_HOLE and lim <= tu[0] - 0.05:
                trim += lim - u_lo; u_lo = lim
            if edge == "E" and u_hi > tg.w - lim and tg.w - lim - u_lo >= WJ_MIN_HOLE and tg.w - lim >= tu[1] + 0.05:
                trim += u_hi - (tg.w - lim); u_hi = tg.w - lim
        if edge in "SN" and v_hi - v_lo < u_hi - u_lo and not (u_hi < a or u_lo > b):
            if edge == "S" and v_lo < lim and v_hi - lim >= WJ_MIN_HOLE and lim <= tv[0] - 0.05:
                trim += lim - v_lo; v_lo = lim
            if edge == "N" and v_hi > tg.h - lim and tg.h - lim - v_lo >= WJ_MIN_HOLE and tg.h - lim >= tv[1] + 0.05:
                trim += v_hi - (tg.h - lim); v_hi = tg.h - lim
    return (u_lo, u_hi, v_lo, v_hi), trim


def add_tab_slots(specs):
    """Cut a slot wherever a tab passes through another sheet part (review V03).  The slot is
    TAB_SLOT_W wide (the jet's minimum) but NOT centred: along each tab row the slots alternate
    which face of the tab they hold to TAB_SLOT_SNUG, so the part is located to +/-SNUG instead
    of floating +/-(slot - t)/2.  TAB_SLOT_END clearance at each end along the tab."""
    rep_ = []
    for sp in specs:
        hits = []
        for (kind, u0, u1, v0, v1) in _tabs(sp):
            corners = [sp.to_global((u, v, n)) for u in (u0, u1) for v in (v0, v1) for n in (0.0, sp.t)]
            for tg in specs:
                if tg is sp:
                    continue
                loc = [tg.to_local(g) for g in corners]
                n_lo, n_hi = min(q[2] for q in loc), max(q[2] for q in loc)
                u_lo, u_hi = min(q[0] for q in loc), max(q[0] for q in loc)
                v_lo, v_hi = min(q[1] for q in loc), max(q[1] for q in loc)
                if n_lo <= 0.02 and n_hi >= tg.t - 0.02 and u_lo >= 0 and u_hi <= tg.w and v_lo >= 0 and v_hi <= tg.h:
                    hits.append((tg, kind, u0, u1, v0, v1))
                    break
        groups = {}
        for h_ in hits:
            groups.setdefault((h_[0].name, h_[1]), []).append(h_)
        for _, hs in groups.items():
            hs.sort(key=lambda h_: h_[2])
            ws = slot_width(sp.t)
            for i, (tg, kind, u0, u1, v0, v1) in enumerate(hs):
                if i % 2 == 0:
                    n0, n1, face = -TAB_SLOT_SNUG, -TAB_SLOT_SNUG + ws, "-n"
                else:
                    n0, n1, face = sp.t + TAB_SLOT_SNUG - ws, sp.t + TAB_SLOT_SNUG, "+n"
                corners = [sp.to_global((u, v, n)) for u in (u0 - TAB_SLOT_END, u1 + TAB_SLOT_END)
                           for v in (v0, v1) for n in (n0, n1)]
                loc = [tg.to_local(g) for g in corners]
                u_lo, u_hi = min(q[0] for q in loc), max(q[0] for q in loc)
                v_lo, v_hi = min(q[1] for q in loc), max(q[1] for q in loc)
                tab = [tg.to_local(sp.to_global((u, v, n))) for u in (u0, u1) for v in (v0, v1) for n in (0.0, sp.t)]
                (u_lo, u_hi, v_lo, v_hi), trim = _trim_to_folds(tg, [u_lo, u_hi, v_lo, v_hi], tab)
                tg.features.append(("rect", round(u_lo, 3), round(v_lo, 3), round(u_hi, 3), round(v_hi, 3)))
                rep_.append(dict(part=sp.name, tab=kind, target=tg.name, bears_on=face,
                                 slot_mm=[round(u_hi - u_lo, 2), round(v_hi - v_lo, 2)],
                                 **({"trimmed_from_fold_mm": round(trim, 3)} if trim else {})))
    return rep_


def j07_x():
    """Band-to-roof screws: one beside each divider, on the lane side (inside the bay box)."""
    return [xd + (J07_DX if k < NL else -J07_DX) for k, xd in enumerate(DIV_X)]


SKID_W = 12.0
PSU_Z0 = 4.16 + REAR_DZ + 0.5                     # PSU underside (R1 window + 0.5), on the skids
SKID_TOP = PSU_Z0 - PSU_SKID_GAP                  # printed skid top (the PSUs slide over it)
SKID_Y = (PSU_BAY_Y0 + 3.0, D - T - 5.0)


def psu_skid_x():
    xs = []
    for xr in (7.746, 84.221):
        x0 = rear_to_front(xr, 74.5) + 0.5
        xs += [x0 + 10.0, x0 + PSU["w"] - 10.0]
    return xs


def psu_skid_pegs():
    """Floor holes the skid pegs drop into (the old J18 screw holes)."""
    y0, y1 = SKID_Y
    return [(x, y) for x in psu_skid_x() for y in (y0 + 30.0, y1 - 30.0)]


def psu_skid_solid(x=None, print_pose=False):
    """One P05 skid: a PETG strip SKID_W wide, floor top to SKID_TOP, two pegs into the floor.
    print_pose: top face down on the bed, pegs up (flat, no supports)."""
    y0, y1 = SKID_Y
    h = SKID_TOP - DECK_TOP
    pd, pl = PSU_SKID_PEG
    if print_pose:
        s = box(0, SKID_W, 0, y1 - y0, 0, h)
        for v in (30.0, y1 - y0 - 30.0):
            s = s + cyl((SKID_W / 2, v, h - 0.01), (SKID_W / 2, v, h + pl), pd)
        return s
    s = box(x - SKID_W / 2, x + SKID_W / 2, y0, y1, DECK_TOP, SKID_TOP)
    for y in (y0 + 30.0, y1 - 30.0):
        s = s + cyl((x, y, DECK_TOP + 0.01), (x, y, DECK_TOP - pl), pd)
    return s


# ============================================================== Rev C.4 printed variant: P07 PSU cage, P08 bracket
def psu_cage_box():
    """x edges of the P07 cage: left wall, divider, right guide, screw block (the two PSU bodies sit
    PSU_CAGE['clr'] inside them); y, z extents.  Same PSU positions as the metal bay (R1 windows + 0.5)."""
    c = PSU_CAGE
    a0 = rear_to_front(84.221, 74.5) + 0.5            # left PSU body
    b0 = rear_to_front(7.746, 74.5) + 0.5             # right PSU body
    a1, b1 = a0 + PSU["w"], b0 + PSU["w"]
    xm = (a1 + b0) / 2
    zt = PSU_Z0 + PSU["h"] + 0.5                       # same inside height as the metal S14
    return dict(left=(a0 - c["clr"] - c["side"], a0 - c["clr"]), div=(xm - c["div"] / 2, xm + c["div"] / 2),
                guide=(b1 + c["clr"], b1 + c["clr"] + c["guide"]), block_x1=W - T - c["skin_gap"],
                y=(PSU_BAY_Y0, D - T), z_in=zt, z_top=zt + c["top"], psu=((a0, a1), (b0, b1)))


def psu_cage_screws():
    """(y, z) of the M3x5 screws through the right skin into the cage's nut slots."""
    cb = psu_cage_box()
    zc = (PSU_CAGE["block_z0"] + cb["z_in"]) / 2
    return [(cb["y"][0] + dy_, zc) for dy_ in PSU_CAGE["screw_dy"]]


def _nut_slot(x0, x1, yc, zc, z_open, af):
    """Hex nut slot (axis x, flats facing +-y) open upward to z_open: the nut drops in from the top and
    lands centred on the screw axis in the slot's V bottom."""
    a = af / 2
    r = af / math.sqrt(3.0)
    prof = Polygon((yc - a, z_open), (yc - a, zc - r / 2), (yc, zc - r), (yc + a, zc - r / 2), (yc + a, z_open),
                   align=None)
    from build123d import Plane
    return extrude(Plane.YZ.offset(x0) * prof, amount=x1 - x0)


def psu_cage_solid(print_pose=False):
    """P07: the whole PSU bay in one PA612-CF print (replaces S13, S18, S14 and the four P05 skids).
    Two tunnels: top plate, left wall, divider, right guide, and skid ledges along the floor under each
    PSU edge (top at SKID_TOP, like the skids).  Eight pegs drop into the skid holes in the floor.
    A screw block on the right reaches the skin above the J01 floor-flange nuts; two M3x5 buttons
    through the skin go into plain nuts dropped into slots from the top (no washer, no wrench).
    print_pose: rear end down on the bed, tunnels vertical: every face is a wall, no supports."""
    c, cb = PSU_CAGE, psu_cage_box()
    y0, y1 = cb["y"]
    zf, zi, zt = DECK_TOP, cb["z_in"], cb["z_top"]
    xl0, xl1 = cb["left"]
    xg0, xg1 = cb["guide"]
    xs = cb["block_x1"]
    s = box(xl0, xs, y0, y1, zi, zt)                                   # top plate
    for x0_, x1_ in (cb["left"], cb["div"], cb["guide"]):
        s = s + box(x0_, x1_, y0, y1, zf, zi + 0.01)                     # walls
    s = s + box(xg1 - 0.01, xs, y0, y1, c["block_z0"], zi + 0.01)        # screw block
    sx = psu_skid_x()                                                  # skid centres: PSU1 l, r, PSU2 l, r
    hw = SKID_W / 2
    sy0, sy1 = SKID_Y
    for x0_, x1_ in ((xl0, sx[2] + hw), (sx[3] - hw, sx[0] + hw), (sx[1] - hw, xg1)):
        s = s + box(x0_, x1_, sy0, sy1, zf, SKID_TOP)                    # skid ledges
    pd, pl = PSU_SKID_PEG
    for (x, y) in psu_skid_pegs():
        s = s + cyl((x, y, zf + 0.01), (x, y, zf - pl), pd)
    tools = []
    nx1 = xs - c["web"]
    nx0 = nx1 - (M3_NUT_H + PRINT_POCKET_CLR)
    for (y, z) in psu_cage_screws():
        tools.append(_nut_slot(nx0, nx1, y, z, zt + 1.0, M3_NUT_AF + PRINT_POCKET_CLR))
        tools.append(cyl((nx0 - 1.5, y, z), (xs + 1.0, y, z), HOLE_D))
    s = cut(s, tools)
    if print_pose:
        s = s.rotate(Axis.X, -90)
        bb = s.bounding_box()
        s = s.moved(Location((-bb.min.X, -bb.min.Y, -bb.min.Z)))
    return s


def control_bracket_solid(print_pose=False):
    """P08: printed control bracket in the A10 angle's place (plate behind the band, bottom flange, end
    ribs).  Switch, button and USB holes are printed to the S07 positions, so nothing is drilled through
    the band; the six 3 mm LEDs press into LED_BORE holes from behind (their collar stops them; no clips).
    print_pose: front face down."""
    c = CP_PRINT
    xb1 = W - T - 3.6
    xb0 = xb1 - CP_BRACKET_LEN
    z0 = BAND_Z1 - A - 3.15
    y0 = T
    s = box(xb0, xb1, y0, y0 + c["plate"], z0, z0 + A) + box(xb0, xb1, y0, y0 + A, z0, z0 + c["flange"])
    for xa in (xb0, xb1 - c["rib"]):
        s = s + box(xa, xa + c["rib"], y0, y0 + A, z0, z0 + A / 2)
    tools = []
    for (cid, kind, dx, zc, size) in CONTROLS:
        xc = W - dx
        if kind == "usb":
            tools.append(box(xc - size[0] / 2, xc + size[0] / 2, y0 - 1, y0 + A + 1, zc - size[1] / 2, zc + size[1] / 2))
        else:
            tools.append(cyl((xc, y0 - 1, zc), (xc, y0 + c["plate"] + 1, zc), LED_BORE if kind == "led" else size))
    s = cut(s, tools)
    if print_pose:
        s = s.rotate(Axis.X, 90)
        bb = s.bounding_box()
        s = s.moved(Location((-bb.min.X, -bb.min.Y, -bb.min.Z)))
    return s


# ============================================================== P06 printed PCIe card clamps (Rev C.3)
def rear_clamp_holes():
    """{'LP' | 'FH_left' | 'FH_right': [(x, z) low, (x, z) high]}: the M3 clamp holes as S06 cuts them
    (world x, z), including the CLAMP_LP_LIFT of clamp_LP_23. The clamp bars take their holes from here,
    so a moved panel hole moves the clamp hole with it (the S16 strips had 25 mm against the panel's 23.5)."""
    groups = {}
    for f in json.load(open(R1_JSON))["features"]:
        if f["id"].startswith("clamp_"):
            g = f["id"][len("clamp_"):].rsplit("_", 1)[0]
            dz_ = CLAMP_LP_LIFT if f["id"] == "clamp_LP_23" else 0.0
            groups.setdefault(g, []).append((rear_to_front(f["x"]), f["z"] + REAR_DZ + dz_))
    return {g: sorted(v, key=lambda p: p[1]) for g, v in groups.items()}


def _hex_prism(cx, cy, z0, z1, af):
    r = af / math.sqrt(3.0)
    pts = [(cx + r * math.cos(math.radians(60 * k)), cy + r * math.sin(math.radians(60 * k))) for k in range(6)]
    return Pos(0, 0, z0) * extrude(Polygon(*pts), amount=z1 - z0)


def card_clamp_end_low(holes):
    """Bar length below the low hole: CARD_CLAMP end, cut back to stand clear of the floor top."""
    return min(CARD_CLAMP["end"], holes[0][1] - DECK_TOP - CARD_CLAMP["floor_clr"])


def card_clamp_solid(holes, print_pose=False):
    """One P06 clamp bar on the inside face of the rear panel, over the card brackets.
    print_pose: panel face down on the bed, the two nut pockets open upward (no supports)."""
    c = CARD_CLAMP
    (x, za), (_, zb) = holes
    lo = card_clamp_end_low(holes)                 # the low FH hole is 4.4 above the floor underside
    L = zb - za + lo + c["end"]
    if print_pose:
        s = box(0, c["w"], 0, L, 0, c["depth"])
        for v in (lo, L - c["end"]):
            s = s - cyl((c["w"] / 2, v, -1.0), (c["w"] / 2, v, c["depth"] + 1.0), HOLE_D)
            s = s - _hex_prism(c["w"] / 2, v, c["web"], c["depth"] + 1.0, NYLOC3_AF + PRINT_POCKET_CLR)
        return s
    y1 = D - T                                     # rear panel inside face
    s = box(x - c["w"] / 2, x + c["w"] / 2, y1 - c["depth"], y1, za - lo, zb + c["end"])
    for z in (za, zb):
        s = s - cyl((x, y1 + 1.0, z), (x, y1 - c["depth"] - 1.0, z), HOLE_D)
    return s


# ============================================================== Rev C.5: NVMe card in the LP slot, P09 duct
def lp_window():
    """(x0, x1, z0, z1) of the low-profile card window that S06 cuts (world x, z)."""
    f = next(ff for ff in json.load(open(R1_JSON))["features"] if ff["id"] == "PCIe_LP")
    x0 = rear_to_front(f["x"], f["w"])
    return x0, x0 + f["w"], f["z"] + REAR_DZ, f["z"] + REAR_DZ + f["h"]


def nvme_geom():
    """The Intel NVMe add-in card lying flat on the RSC-R1UW-E8R (NVME_CARD [PUB]): its finger edge on the LP
    window's left edge, its height along +x, its length forward from the rear panel, and its CEM envelope
    (back side + PCB + heatsink side, 18.71 mm) centred on the window like the bracket that holds it."""
    c = NVME_CARD
    wx0, wx1, wz0, wz1 = lp_window()
    x0 = wx0
    x1 = x0 + c["h"]
    env = c["bot"] + c["pcb"] + c["top"]
    zb = (wz0 + wz1) / 2 - env / 2
    zt = zb + env
    pcb0 = zb + (c["bot"] if NVME_HS_UP else c["top"])
    return dict(x0=x0, x1=x1, y0=D - T - c["l"], y1=D - T - 1.0, zb=zb, zt=zt, pcb=(pcb0, pcb0 + c["pcb"]),
                window=(wx0, wx1, wz0, wz1), foot_x1=x1 + NVME_LP_BRACKET["foot_dx"])


def nvme_card_solid():
    """Envelope of the card (ends 1 mm inside the panel, like the other card envelopes): the PCB over its full
    height, the heatsink-side envelope over the heatsink's 56.15 from the top edge, the back-side envelope
    clear of the edge fingers (they sit in the riser's connector)."""
    g, c = nvme_geom(), NVME_CARD
    p0, p1 = g["pcb"]
    up = NVME_HS_UP
    s = box(g["x0"], g["x1"], g["y0"], g["y1"], p0, p1)
    s = s + box(g["x1"] - c["hs_h"], g["x1"], g["y0"], g["y1"], p1 if up else p0, (p1 + c["top"]) if up else (p0 - c["top"]))
    s = s + box(g["x0"] + c["finger"], g["x1"], g["y0"], g["y1"], p0 if up else p1, (p0 - c["bot"]) if up else (p1 + c["bot"]))
    return s


def lp_riser_solid():
    """RSC-R1UW-E8R envelope [HOLD M09]: riser PCB + x8 connector, standing in the board's WIO slot left of the
    card's finger edge, from the PCB rear edge forward RISER_LP['y0']."""
    g = nvme_geom()
    return box(g["x0"] - RISER_LP["t"], g["x0"], MB_Y1 - RISER_LP["y0"], MB_Y1, PCB_Z + PCB_T + 0.05,
               g["zb"] + RISER_LP["z1"])


def nvme_duct_geom():
    """P09 hood: x of the walls, z of the roof and chimney, y where the roof starts to rise (ya) and reaches
    the chimney (yb), and the clamp bar x (the LP clamp holes)."""
    g, d = nvme_geom(), NVME_DUCT
    hx = rear_clamp_holes()["LP"][0][0]
    bar_x0 = hx - CARD_CLAMP["w"] / 2
    zr0 = g["zt"] + d["clr"]
    zc0 = d["chimney_z"]
    yb = D - T - d["chimney_d"]
    ya = yb - (zc0 - zr0)
    xr0 = g["x1"] + d["clr"]
    xl1 = g["x0"] - 4.0                     # left wall over the riser (chimney only), inner face
    return dict(xl0=xl1 - d["wall"], xl1=xl1, xr0=xr0, xr1=max(xr0 + d["wall"], bar_x0 + 0.5),
                zr0=zr0, zr1=zr0 + d["roof"], zc0=zc0, zc1=zc0 + d["roof"], ya=ya, yb=yb,
                ym=g["y0"] - d["mouth"], zw0=g["zb"], bar=(bar_x0, bar_x0 + CARD_CLAMP["w"]))


def _yz_prism(pts, x0, x1):
    from build123d import Plane
    return extrude(Plane.YZ.offset(x0) * Polygon(*pts, align=None), amount=x1 - x0)


def nvme_duct_solid(print_pose=False):
    """P09: the LP card clamp bar and a hood over the NVMe card in ONE PA612-CF print (replaces P06b).
    The bar is the P06 bar on the same two S06 holes (J19: M3x8 button from outside, nyloc in a hex pocket).
    The hood is a roof 1 mm over the card envelope from its front end to the panel and a right-hand wall
    down to the card's underside; the riser and the board close the other two sides. Near the panel the
    roof rises at 45 deg into a chimney over the vent rows above the LP window, so the air the hood takes in
    at the card's front end leaves through the card's own bracket and those vents, and passes the heatsink
    on the way (thermal review T7: the open PCIe zone gets about a quarter of the chassis' exit velocity).
    print_pose: panel face down: every wall stands up, the ramp is a 45 deg overhang, the nut pockets
    open upward (no supports)."""
    h, c = nvme_duct_geom(), CARD_CLAMP
    k = 0.4142 * NVME_DUCT["roof"]                     # tan 22.5: the ramp keeps its thickness
    y1 = D - T

    def top(zbot, ystart):
        return [(ystart, zbot), (y1, zbot), (y1, h["zc1"]), (h["yb"] - k, h["zc1"]), (h["ya"] - k, h["zr1"]),
                (ystart, h["zr1"])]

    roof = [(h["ym"], h["zr0"]), (h["ya"], h["zr0"]), (h["yb"], h["zc0"]), (y1, h["zc0"]), (y1, h["zc1"]),
            (h["yb"] - k, h["zc1"]), (h["ya"] - k, h["zr1"]), (h["ym"], h["zr1"])]
    s = _yz_prism(roof, h["xl0"], h["xr1"])
    s = s + _yz_prism(top(h["zw0"], h["ym"]), h["xr0"], h["xr1"])                 # right wall
    s = s + _yz_prism(top(h["zr0"], h["ya"] - k - 2.0), h["xl0"], h["xl1"])       # chimney left wall
    (x, za), (_, zb) = rear_clamp_holes()["LP"]
    lo = card_clamp_end_low([(x, za), (x, zb)])
    s = s + box(h["bar"][0], h["bar"][1], y1 - c["depth"], y1, za - lo, zb + c["end"])
    tools = []
    for z in (za, zb):
        tools.append(cyl((x, y1 + 1.0, z), (x, y1 - c["depth"] - 1.0, z), HOLE_D))
        pk = _hex_prism(0.0, 0.0, 0.0, c["depth"] - c["web"] + 1.0, NYLOC3_AF + PRINT_POCKET_CLR)
        tools.append(pk.rotate(Axis.X, 90).moved(Location((x, y1 - c["web"], z))))
    s = cut(s, tools)
    if print_pose:
        s = s.rotate(Axis.X, -90)
        bb = s.bounding_box()
        s = s.moved(Location((-bb.min.X, -bb.min.Y, -bb.min.Z)))
    return s


def nvme_duct_mouth_keepout(depth=25.0):
    """Air approach to the hood mouth: a box in front of it that nothing may occupy (checked in build_all)."""
    h = nvme_duct_geom()
    return box(h["xl1"], h["xr0"], h["ym"] - depth, h["ym"] - 0.5, nvme_geom()["zb"], h["zr0"])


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
    for xs, sgn in ((T, +1), (W - T, -1)):  # J15b ear bolts: low nut + washer inside the skin
        for z in EAR_LOW_Z:
            env.append(cyl((xs + sgn * 0.05, EAR_Y, z), (xs + sgn * EAR_NUT[0], EAR_Y, z), EAR_NUT[1]))
    for x in REAR_TOP_X:                  # J20 rear panel -> A03: button head outside the panel
        env.append(cyl((x, D + 0.05, REAR_TOP_Z), (x, D + HEAD_BTN[0], REAR_TOP_Z), HEAD_BTN[1]))
    for cd in clip_defs():                # J13 A11 clips: M4 heads and nylocs
        for (h0, hax, hs, n0, nax, ns) in cd["screws"]:
            env.append(_env(h0, hax, hs))
            if n0 is not None:
                env.append(_env(n0, nax, ns))
    for (xc, zs) in bp_clip_screws():     # J16 S15: M3 wafer head in front of the clip, tapped post
        env.append(cyl((xc, YB_POST - T - 0.05, zs), (xc, YB_POST - T - HEAD_WAFER[0], zs), HEAD_WAFER[1]))
    # thread tips past the nut for the screws driven in from outside the skins beside the bay
    # (structure review 2026-12-08: at M3x6 / M4x10 they reached the outer dividers and the tray path)
    P_ = {sp.name: sp for sp in specs}
    for hp_ in P_["S01_floor_pan"].flange_hole_points():          # J01: button head outside the skin
        gx, gy, gz = hp_["outer"]
        ox = hp_["out"][0]
        nut_end, tip = gx - ox * (T + NUT[0]), gx + ox * T - ox * SCREW_L["J01"]
        if (tip - nut_end) * -ox > 0.05:
            env.append(cyl((nut_end, gy, gz), (tip, gy, gz), 3.0))
    for hp_ in P_["S08_cage_roof"].flange_hole_points():          # J21: button head outside the skin
        gx, gy, gz = hp_["outer"]
        ox = hp_["out"][0]
        nut_end, tip = gx - ox * (T + NUT[0]), gx + ox * T - ox * SCREW_L["J21"]
        if (tip - nut_end) * -ox > 0.05:
            env.append(cyl((nut_end, gy, gz), (tip, gy, gz), 3.0))
    for x_head, sgn in ((-AT, +1), (W + AT, -1)):                 # J15b: flat head flush in the ear leg
        for z in EAR_LOW_Z:
            nut_end = (T if sgn > 0 else W - T) + sgn * EAR_NUT[0]
            tip = x_head + sgn * SCREW_L["J15b"]
            if (tip - nut_end) * sgn > 0.05:
                env.append(cyl((nut_end, EAR_Y, z), (tip, EAR_Y, z), 4.0))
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
            f"tap M3: skin screws at z~116 (y 30..150 @40), 2 lid holes, band end hole; tap M{EAR_BOLT_M} x2 for the ear")

    def bridge(name, yface, vert_front=True, note=""):
        """Transverse lid-support angle, flush with the top rails, coped ends."""
        hdir = +1 if vert_front else -1
        y = yface
        xa, xb = T + AT, W - T - AT          # vertical leg between rail webs
        vert = box(xa, xb, y, y + hdir * AT, LID_IN - A, LID_IN - AT)
        vert = vert + box(T + A, W - T - A, y, y + hdir * AT, LID_IN - AT, LID_IN)
        hori = box(T + A, W - T - A, y, y + hdir * A, LID_IN - AT, LID_IN)
        add(name, vert + hori, note, xb - xa, "end clips A11 x2; lid M3 holes x3"
            + ("; rear panel M3 x3 tapped in the vertical leg (J20)" if name.startswith("A03") else ""))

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
            tools.append(box(xh - EAR_SLOT[0] / 2, xh + EAR_SLOT[0] / 2, -1, AT + 1, z - EAR_SLOT[1] / 2, z + EAR_SLOT[1] / 2))
        for d, zs in ((EAR_BOLT_D, EAR_BOLT_Z), (4.5, EAR_LOW_Z)):
            for z in zs:              # through the side leg, countersunk on its outer face (flush heads)
                tools.append(cyl((x - ax * 1, EAR_Y, z), (x + ax * (AT + 1), EAR_Y, z), d))
                k = (EAR_CSK[d] - d) / 2
                tools.append(cone((x + ax * (AT + 0.01), EAR_Y, z), (x + ax * (AT - k), EAR_Y, z), EAR_CSK[d], d))
        add(f"A09_rack_ear_{side}", cut(ear, tools),
            "Ear flange in front of the rack post; side leg (behind) keeps 449.35 mm < 450 (heads countersunk flush).",
            H, f"3 x 10x6.6 rack slots; 2 x M{EAR_BOLT_M} csk into the tapped rail, 3 x M4 csk through the skin (90 deg)")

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
    if VARIANT == "metal":            # printed variant: P08_control_bracket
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
    """(gap, z) of every clip row fitted: gap 0 = the S15b seat under row 0 (none when the bottom
    board stands on the floor, BP0_ON_FLOOR), gaps 1..NR = Z-clips above each board."""
    zs = [] if BP0_ON_FLOOR else [(0, bp_z0(0) - T / 2)]
    zs += [(r + 1, (bp_z0(r) + BP_H + bp_z0(r + 1)) / 2) for r in range(NR - 1)]
    return zs + [(NR, bp_z0(NR - 1) + BP_H + 0.7)]


CLIP_BASE, CLIP_SCREW = 14.0, 6.5      # S15 base height; screw 6.5 from the tongue: slot >= 2 mm from the fold (V08)


def _clip_dir(i):
    """-1: the base stands ABOVE the tongue, behind where the UPPER board will sit, so the clip
    slides in from the front over the lower board and its screw is driven from the front before
    the upper board drops in (a base behind the lower board could never be reached)."""
    return -1


def bp_clip_screws():
    """(x, z) of each S15 screw: slot centre, CLIP_SCREW from the tongue on the base side."""
    return [(xc, zc - _clip_dir(g) * CLIP_SCREW) for xc in bp_post_x() for g, zc in _bp_clip_z()]


# ============================================================== backplane clips (sheet, small)
def bp_clips():
    """Formed clip in each inter-board gap at every interior post: seat tongue + top lip."""
    sols = []
    yb = BP_Y + BP_T + BP_PAD
    zs = _bp_clip_z()
    for xc in bp_post_x():
        for i, zc in zs:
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
IO_OVERHANG = dict(LAN=4.4, USB=4.4, IPMI=4.4, DSUB=7.4)   # [EST] port face past the PCB rear edge (photo, B7)


def io_ports():
    """Rear I/O connector bodies on the board: each sits 1.0 mm inside its rear-panel window and
    overhangs the PCB rear edge as in the photo, so step 17b (board slid back) checks them."""
    out = []
    r1 = json.load(open(R1_JSON))["features"]
    for f in r1:
        fid = f["id"]
        kind = next((k for k in ("LAN", "USB", "IPMI") if fid.startswith(k)), None)
        if kind and f.get("shape") == "rect":
            x0 = rear_to_front(f["x"], f["w"]) + 1.0
            z0 = f["z"] + REAR_DZ + 1.0
            out.append(box(x0, x0 + f["w"] - 2.0, MB_Y1 - 14.0, MB_Y1 + IO_OVERHANG[kind],
                           max(z0, PCB_Z + PCB_T), z0 + f["h"] - 2.0))
        elif fid in ("COM", "VGA") and f.get("shape") == "poly":
            xs = [rear_to_front(p[0]) for p in f["points"]]
            zs = [p[1] + REAR_DZ for p in f["points"]]
            out.append(box(min(xs) + 1.0, max(xs) - 1.0, MB_Y1 - 12.0, MB_Y1 + IO_OVERHANG["DSUB"],
                           max(min(zs) + 1.0, PCB_Z + PCB_T), max(zs) - 1.0))
    return out


def purchased():
    out = []
    # motherboard: published 431.8 x 426.72 with the three cut-outs traced from the manual photo
    mb = box(MB_X, MB_X + MB_W, MB_Y0, MB_Y1, PCB_Z, PCB_Z + PCB_T)
    for (u0, u1, v0, v1) in MB_CUTOUTS:
        mb = mb - box(MB_X + u0, MB_X + u1 + (1.0 if u1 >= MB_W else 0.0), MB_Y1 - v1,
                      MB_Y1 - v0 + 1.0, PCB_Z - 1, PCB_Z + PCB_T + 1)
    for (u0, u1) in PSU_CONN_U:          # PSU card-edge connectors, open toward the rear (B3)
        mb = mb + box(MB_X + u0, MB_X + u1, MB_Y1 - PSU_CONN_V - PSU_CONN_DV, MB_Y1 - PSU_CONN_V,
                      PCB_Z + PCB_T, PCB_Z + PCB_T + PSU_CONN_H)
    mb = mb + union(io_ports())          # rear I/O overhang past the PCB edge (B7): step 17b now tests it
    out.append(Part("MB_X10DRU-XLL_envelope", "buy", 1, [mb], C_BUY["mb"],
                    note="431.8 x 426.72 [PUB] with the cut-outs, PSU connectors and rear ports [EST, M01/M11/M12]."))
    sts = [cyl((x, y, DECK_TOP), (x, y, PCB_Z), 6.35) for (x, y) in (mb_hole_xy(u, v) for (u, v) in (MB_HOLES or MB_HOLES_EST))]
    out.append(Part("MB_standoffs_M3x8", "buy", len(sts), sts, C_BUY["mb"],
                    note=("at MB_HOLES" if MB_HOLES else "at the 10 photo-estimated holes MB_HOLES_EST (clash check only)")
                    + "; 5.5 AF x 8 F-F, M3 wafer from below (J17)"))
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
    for (u0, u1) in DIMM_U:              # 4 slots per group, from the manual photo [EST]
        for i in range(4):
            x = MB_X + u0 + 3.5 + i * (u1 - u0 - 7.0) / 3
            dimms.append(box(x - 0.7, x + 0.7, MB_Y1 - DIMM_V[1], MB_Y1 - DIMM_V[0], PCB_Z + PCB_T, PCB_Z + PCB_T + 31.0))
    out.append(Part("DDR4_RDIMM_envelopes", "buy", 16, dimms, C_BUY["dimm"],
                    note="16 RDIMMs in the 4 slot groups traced from the manual photo [EST]."))
    psus = []
    for xr in (7.746, 84.221):
        x0 = rear_to_front(xr, 74.5) + 0.5
        z0 = 4.16 + REAR_DZ + 0.5
        psus.append(box(x0, x0 + PSU["w"], PSU_Y0, PSU_Y0 + PSU["l"], z0, z0 + PSU["h"]))
    out.append(Part("PWS-751P-1R_envelope", "buy", 2, psus, C_BUY["psu"],
                    note=f"73.5 x 40 x 203 [PUB]; seated in the board connectors, {PSU_REAR_PROUD:.1f} mm proud of the rear panel (M11)"))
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
    for fid, L in (("PCIe_FH_lower", 266.7), ("PCIe_FH_upper", 266.7)):
        f = next(ff for ff in json.load(open(R1_JSON))["features"] if ff["id"] == fid)
        x0 = rear_to_front(f["x"], f["w"]) + 2.0
        x1 = x0 + f["w"] - 4.0
        zc = f["z"] + REAR_DZ + f["h"] / 2
        cards.append(box(x0, x1, D - T - L, D - T - 1.0, zc - 1.0, zc + 1.0) +
                     box(x0 + 8, x1 - 8, D - T - L + 20, D - T - 20, zc + 1.0, zc + 9.0))
    out.append(Part("PCIe_card_envelopes", "buy", 2, cards, C_BUY["card"],
                    note="FH cards 266.7 long on RSC-R1UW-2E16; riser supports HOLD (M08-M10)."))
    out.append(Part("NVMe_Intel_AIC_envelope", "buy", 1, [nvme_card_solid()], C_BUY["card"],
                    note="Intel SSD 750 1.2 TB add-in card (SSDPEDMW012T4), HHHL, x4, 22 W [PUB envelope] on the "
                         "RSC-R1UW-E8R low-profile slot, low-profile bracket under the P09 clamp (M22)."))
    out.append(Part("RSC-R1UW-E8R_envelope", "buy", 1, [lp_riser_solid()], C_BUY["card"],
                    note="Low-profile riser, PCB + x8 connector envelope [HOLD M09]; riser support A12 at fit-up."))
    return out


# ============================================================== drive trays (Supermicro OEM)
def sled_set(open_lane=None):
    """The 12 Supermicro trays with drives; open_lane=(row, lane) is drawn 40 mm out, handle open."""
    t_closed, t_open = SL.tray(True), SL.tray(False)
    drv = SL.drive_envelope()
    trays, drives = [], []
    for r in range(NR):
        for k in range(NL):
            pulled = (open_lane == (r, k))
            l2 = Location((lane_x(k), -40.0 if pulled else 0.0, ROW_BASE[r]))
            trays.append((t_open if pulled else t_closed).moved(l2))
            drives.append(drv.moved(l2))
    return [
        Part("TRAY_SM_3.5in", "buy", NR * NL, trays, C_PRINT,
             note="Supermicro 3.5in hot-swap tray, red push-button release (MCP-220-00075-0B family); envelope [HOLD M14/M19/M20]"),
        Part("HDD_3.5in_envelope", "buy", NR * NL, drives, C_BUY["drive"], note="101.6 x 147 x 26.11 in the tray [PUB]"),
    ], dict(tray=t_closed, tray_open=t_open, drive=drv)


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
    if VARIANT == "metal":
        parts.append(Part("P05_PSU_skid", "print", len(psu_skid_x()), [psu_skid_solid(x) for x in psu_skid_x()],
                          C_PRINT, note="Printed PETG skid, one per PSU side: two pegs drop into the floor holes; "
                                        "the PSU on top holds it down. No screws (was 4 stacked sheet strips + J18).",
                          extra=dict(print_solid=psu_skid_solid(print_pose=True))))
    else:
        parts.append(Part("P07_PSU_cage", "print", 1, [psu_cage_solid()], C_PRINT,
                          note="The whole PSU bay in one PA612-CF print (was S13 + S18 + S14 + four P05 skids, 5 "
                               "screws and 8 folded tongues): pegs into the floor holes, 2 x M3x5 through the right "
                               "skin into nuts dropped into its slots.",
                          extra=dict(print_solid=psu_cage_solid(print_pose=True))))
        parts.append(Part("P08_control_bracket", "print", 1, [control_bracket_solid()], C_PRINT,
                          note="Printed control bracket (was the A10 angle, drilled through the band): holes printed "
                               "to the band's positions, LEDs pressed in from behind, no clips.",
                          extra=dict(print_solid=control_bracket_solid(print_pose=True))))
        env = next(p for p in parts if p.name == "FASTENER_ENVELOPES")
        env.solids += [cyl((W, y, z), (W + HEAD_BTN[0], y, z), HEAD_BTN[1]) for (y, z) in psu_cage_screws()]
    clamps = rear_clamp_holes()
    for name, groups in (("P06_card_clamp_FH", ("FH_left", "FH_right")),):
        parts.append(Part(name, "print", len(groups), [card_clamp_solid(clamps[g]) for g in groups], C_PRINT,
                          note="Printed PCIe card clamp bar (was the folded S16 strip): M3x8 button from outside, "
                               "nyloc pressed into the bar's hex pocket, so no wrench is needed behind the cards.",
                          extra=dict(print_solid=card_clamp_solid(clamps[groups[0]], print_pose=True))))
    parts.append(Part("P09_LP_clamp_duct", "print", 1, [nvme_duct_solid()], C_PRINT,
                      note="Rev C.5: LP card clamp bar + hood over the NVMe card, one PA612-CF print (replaces "
                           "P06b): the same two J19 screws, no new fastener. The hood makes the card's bracket and "
                           "the vents above it the exit for the air at card height (thermal review T7).",
                      extra=dict(print_solid=nvme_duct_solid(print_pose=True))))
    sl, uniq = sled_set(open_lane)
    parts += sl
    parts += purchased()
    return parts, uniq
