"""Printed test-fit kit (PT01-PT06): check the HOLD / [EST] interfaces against the real hardware
with a few cheap PLA+/PETG prints BEFORE the production sheets are cut.

Every part is generated from params.py / chassis.py, so a parameter change regenerates the kit.
The waterjet fit test (fit_test.py, T01-T08) checks the SHEET (kerf, folds, lances, slots); this kit
checks the PURCHASED parts the sheet has to match, which no cut coupon can:

  PT01  lane mating jig + PT01b PCB stand + PT01c shims   M05 drive mating depth, M18 plug x, conn z
  PT02  PSU bay rings (left + right bay)                  M11 PWS-751P-1R in the skid/divider/cage + rear window
  PT03  rear I/O template, one piece laid diagonally      M12 port and card apertures against the board
  PT04  control-panel plate (band + A10 stack)            switches, LEDs and USB modules in their holes
  PT05  drive-bay lane (lane 0, rows 0-2) + roof plate    the real Supermicro tray + drive (M14, M19, M20):
                                                          slide, rails on the ledges, latch hook in a window
                                                          (both walls), drive-rear scale, roof + screw heads
  PT06  motherboard frame, 4 tiles + 12 splices           M01 outline, M02 holes (a peg per MB_HOLES entry,
                                                          at standoff height), M03 underside clearance

Each part is a single flat-bottomed print within BED (256 mm printer), no supports.
Engraved tick scales read 1 mm per tick; long ticks at 0 and +/-5.  Procedure: fit-test/FIT_TEST.md
section 7.  Outputs: fit-test/print/PT*.stl + .step, fit-test/print/print_fit_report.json.

Run on its own (python print_fit.py) or through build_all.py.
"""
from __future__ import annotations
import json
import os
import sys

import math
from build123d import Text, extrude, export_stl, export_step, Location, Axis
from params import *            # noqa: F401,F403
from geom import box, cyl, union, cut
import chassis as CH
from repro import pin_step

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "fit-test", "print")
BED = 250.0                     # [DES] largest footprint allowed (user's printer: 256 mm each way)
PRINT_CLR = 0.20                # [EST] per-side allowance for FDM shrink/elephant foot on sliding fits
TICK_W, TICK_D = 0.5, 0.6       # engraved tick width / depth
PIECES = {"PT01c_pcb_shims": 3}  # prints that are meant to be several loose pieces (the shim set)
PLA_G_CM3 = 1.24


# ------------------------------------------------------------------ helpers
def label(s, size, x, y, z_top, depth=0.6, rot=0.0):
    """Text solid to SUBTRACT from a face at z_top (reads from +z)."""
    t = extrude(Text(s, font_size=size), depth + 0.01)
    if rot:
        t = t.rotate(Axis.Z, rot)
    return t.moved(Location((x, y, z_top - depth)))


def ticks_x(x0, y0, z_top, n=5, short=2.0, long_=4.0, along_y=+1):
    """Tick marks every 1 mm at x = x0 + k (k = -n..n), starting at y0 and running along +/-y."""
    out = []
    for k in range(-n, n + 1):
        L = long_ if k % 5 == 0 else short
        ya, yb = sorted((y0, y0 + along_y * L))
        out.append(box(x0 + k - TICK_W / 2, x0 + k + TICK_W / 2, ya, yb, z_top - TICK_D, z_top + 0.01))
    return out


def ticks_y(y0, x0, z_top, n=5, short=2.0, long_=4.0, along_x=+1):
    out = []
    for k in range(-n, n + 1):
        L = long_ if k % 5 == 0 else short
        xa, xb = sorted((x0, x0 + along_x * L))
        out.append(box(xa, xb, y0 + k - TICK_W / 2, y0 + k + TICK_W / 2, z_top - TICK_D, z_top + 0.01))
    return out


def footprint(s):
    bb = s.bounding_box()
    return (round(bb.max.X - bb.min.X, 1), round(bb.max.Y - bb.min.Y, 1), round(bb.max.Z - bb.min.Z, 1))


def to_bed(s):
    """Move a solid so its bounding box starts at the origin (z = 0 on the bed)."""
    bb = s.bounding_box()
    return s.moved(Location((-bb.min.X, -bb.min.Y, -bb.min.Z)))


# ------------------------------------------------------------------ PT01 lane mating jig
# Jig frame: x = 0 on the lane-0 drive centreline, y = 0 at the DESIGN drive-front position,
# z = 0 at the drive bottom.  Everything below comes from the chassis numbers for lane 0, row 0.
LANE0_C = DIV_X[0] + PITCH / 2
DRIVE_FRONT_CH = DRIVE_FRONT_Y                       # chassis y of the drive front (tray front at y = 0)
DRIVE_BOT_CH = ROW_BASE[0] + TRAY_DRIVE_Z
J_PCB_Y0 = BP_Y - DRIVE_FRONT_CH                    # PCB front face in jig y (155.5)
J_PCB_Y1 = J_PCB_Y0 + BP_T
J_PCB_Z = bp_z0(0) - DRIVE_BOT_CH                    # PCB bottom edge above the drive bottom (design)
J_PCB_X0 = BP_X - LANE0_C                            # PCB LEFT edge (front view) in jig x
J_CONN_X = BP_X + BP_CONN_X[0] - LANE0_C             # connector housing centre in jig x
J_PCB_X1_L3 = BP_X + BP_W - (DIV_X[NL - 1] + PITCH / 2)   # PCB RIGHT edge for lane 3, in the same jig x
SHIM_NOM = 1.0                                       # [DES] slot floor sits this far below design: shim up
SLOT_CLR = 0.15                                      # PCB slot clearance per face
BASE_T = 3.0
RAIL_W, RAIL_H = 4.0, 8.0
RAIL_IN = DRIVE_INNER / 2 + PRINT_CLR                # rail inner face (bare drive, guided)
FRONT_RIB = 2.5                                      # thin: the drive must reach a short mating gap
CONN_CLEAR = 27.0                                    # front ribs stay this far from the housing centre
J_X0, J_X1 = -(RAIL_IN + RAIL_W), RAIL_IN + RAIL_W
J_Y0, J_Y1 = -14.0, J_PCB_Y1 + SLOT_CLR + 5.0


def pt01():
    slot_floor = J_PCB_Z - SHIM_NOM
    base = box(J_X0, J_X1, J_Y0, J_Y1, -BASE_T, 0.0)
    rails = [box(s * RAIL_IN, s * (RAIL_IN + RAIL_W), J_Y0, 138.0, 0.0, RAIL_H) for s in (-1, 1)]
    fy0, fy1 = J_PCB_Y0 - SLOT_CLR - FRONT_RIB, J_PCB_Y0 - SLOT_CLR
    ry0, ry1 = J_PCB_Y1 + SLOT_CLR, J_PCB_Y1 + SLOT_CLR + 4.0
    front = [box(J_X0, J_CONN_X - CONN_CLEAR, fy0, fy1, 0.0, RAIL_H),
             box(J_CONN_X + CONN_CLEAR, J_X1, fy0, fy1, 0.0, RAIL_H)]
    rear = [box(J_X0, J_X1, ry0, ry1, 0.0, 3.0)]               # low: the 815TQ rear face has parts
    body = union([base] + rails + front + rear)
    pocket = box(J_X0 - 1, J_X1 + 1, fy1, ry0, slot_floor, 0.01)    # PCB slot floor, open both ends
    cuts = [pocket]
    cuts += ticks_y(0.0, -(RAIL_IN + RAIL_W), RAIL_H, n=10, along_x=+1)     # depth scale +/-10, left rail top
    cuts += ticks_y(0.0, RAIL_IN + RAIL_W, RAIL_H, n=10, along_x=-1)        # and right rail top (F12)
    cuts += ticks_x(J_PCB_X0, ry1, 3.0, along_y=-1)                         # PCB-edge scale, rear rib top
    cuts += ticks_x(J_PCB_X1_L3, ry1, 3.0, along_y=-1)                      # lane 3: board's right end in the jig
    cuts += [label("PT01 lane 0", 4, 0.0, 60.0, 0.0),
             label(f"shim {SHIM_NOM:.1f} = design", 3, 0.0, 52.0, 0.0),
             label("0 = design drive front", 3, 0.0, 6.0, 0.0),
             label("L edge lane 0", 2.5, J_PCB_X0 + 20.0, (ry0 + ry1) / 2, 3.0),
             label("R edge lane 3", 2.5, J_PCB_X1_L3 - 20.0, (ry0 + ry1) / 2, 3.0)]
    jig = cut(body, cuts)
    return jig


def pt01b():
    """Free stand for the far end of the 815TQ (same slot height above the bench as PT01)."""
    slot_floor = J_PCB_Z - SHIM_NOM + BASE_T            # above the bench
    w, ys = 40.0, FRONT_RIB
    ye = ys + BP_T + 2 * SLOT_CLR
    return union([box(0, w, 0, ye + 4.0, 0, slot_floor),
                  box(0, w, 0, ys, 0, slot_floor + RAIL_H),
                  box(0, w, ye, ye + 4.0, 0, slot_floor + 3.0)])


def pt01c():
    """Shims for the PCB slot: thickness tells by length (0.6 = 30, 1.0 = 40, 1.4 = 50 mm)."""
    out, x = [], 0.0
    for t_, L in ((0.6, 30.0), (1.0, 40.0), (1.4, 50.0)):
        out.append(box(x, x + 4.0, 0, L, 0, t_))
        x += 8.0
    return union(out)


# ------------------------------------------------------------------ PT02 PSU bay rings
RING_WALL, RING_D, RING_PANEL = 4.0, 12.0, 2.0


def psu_bays():
    """Free cross-section of each PSU bay from the sheet parts, plus the rear window."""
    P = {p.name: p for p in CH.sheet_parts()}
    s14 = P["S14_PSU_cage_top"]
    cage_x0 = s14.origin[0]                                  # outside face of the S14 left wall
    psu_top = s14.origin[2]                                  # underside of S14
    div_x0, div_x1 = CH.PSU_DIV_X - T, CH.PSU_DIV_X
    skin_in = W - T
    if "S18_PSU_guide_R" in P:                               # right-bay guide wall (S18)
        skin_in = P["S18_PSU_guide_R"].origin[0]
    skid_top = DECK_TOP + PSU_SKID_LAYERS * T
    s6 = P["S06_rear_panel"]
    win = [f for f in s6.features if f[0] == "rect" and f[3] - f[1] > 140][0]   # merged PSU window
    wx0, wz0, wx1, wz1 = win[1] + T, win[2], win[3] + T, win[4]
    bays = [dict(name="L", x0=cage_x0 + T, x1=div_x0), dict(name="R", x0=div_x1, x1=skin_in)]
    for b in bays:
        b.update(z0=skid_top, z1=psu_top, wx0=max(wx0, b["x0"]), wx1=min(wx1, b["x1"]), wz0=wz0, wz1=wz1,
                 skids=[x for x in CH.psu_skid_x() if b["x0"] < x < b["x1"]])
    return bays


def pt02(b):
    """Ring printed lying on its rear face: y = 0 rear-panel outside face, ring runs to RING_D."""
    x0, x1, z0, z1 = b["x0"], b["x1"], DECK_TOP, b["z1"]
    outer = box(x0 - RING_WALL, x1 + RING_WALL, 0, RING_D, z0 - RING_WALL, z1 + RING_WALL)
    cav = box(x0, x1, RING_PANEL, RING_D + 1, z0, z1)                     # bay: floor top to S14
    win = box(b["wx0"], b["wx1"], -1, RING_PANEL + 0.01, b["wz0"], b["wz1"])  # rear-panel window
    skids = [box(x - CH.SKID_W / 2, x + CH.SKID_W / 2, RING_PANEL, RING_D, z0, b["z0"]) for x in b["skids"]]
    ring = cut(outer, [cav, win]) + union(skids) if skids else cut(outer, [cav, win])
    ring = cut(ring, [label(f"PT02{b['name']}", 3.0, (x0 + x1) / 2 - 22.0, RING_D / 2, z1 + RING_WALL, depth=0.5)])
    ring = cut(ring, ticks_x((x0 + x1) / 2, RING_D, z1 + RING_WALL, along_y=-1))   # latch position scale
    return ring.rotate(Axis.X, 90)           # rear face (y = 0) down on the bed


# ------------------------------------------------------------------ PT03 rear I/O template
PT03_T = 3.0                                 # 3 mm: a 2 mm plate warps over 282 mm (fit review F11)
PT03_U1 = 282.0                              # stop short of the PSU window


def pt03():
    """One piece (no joint error): 282 x 51 mm, exported turned 45 deg so it fits the bed diagonally."""
    P = {p.name: p for p in CH.sheet_parts()}
    s6 = P["S06_rear_panel"]
    feats = [f for f in s6.features
             if (f[0] == "circle" and f[1] < PT03_U1 and f[2] < 60) or
                (f[0] == "rect" and f[3] < PT03_U1 and f[4] < 60)]
    z_lo, z_hi = DECK_TOP, 52.0                      # bottom edge = floor top: stands on the bench
    holes = []
    for f in feats:
        if f[0] == "circle":
            holes.append(cyl((f[1], f[2], -1), (f[1], f[2], PT03_T + 1), f[3]))
        else:
            holes.append(box(f[1], f[3], f[2], f[4], -1, PT03_T + 1))
    pcb_u = MB_X - T                                 # PCB left edge (front view) in panel u
    edge = box(pcb_u - TICK_W / 2, pcb_u + TICK_W / 2, z_lo - 0.01, z_lo + 8.0, PT03_T - TICK_D, PT03_T + 0.01)
    plate = box(0, PT03_U1, z_lo, z_hi, 0, PT03_T)
    marks = [box(u - TICK_W / 2, u + TICK_W / 2, z_hi - 6.0, z_hi + 0.01, PT03_T - TICK_D, PT03_T + 0.01)
             for u in (15.0, 265.0)]               # 250.0 apart: measure them and scale-correct the print (F11)
    plate = cut(plate, holes + marks + [edge, label("PT03  INSIDE: this face to the board", 2.5, 60.0, 48.0, PT03_T),
                                label("250.0 between marks", 2.0, 140.0, z_hi - 4.0, PT03_T),
                                label("PCB edge", 2.0, 11.0, 21.0, PT03_T, rot=90)])
    return plate.rotate(Axis.Z, 45), feats


# ------------------------------------------------------------------ PT04 control-panel plate
PT04_T = T + 3.2                              # band sheet + A10 aluminium bracket
PT04_MARGIN = 4.0


def pt04():
    P = {p.name: p for p in CH.sheet_parts()}
    s7 = P["S07_front_band"]
    ctrl = [f for f in s7.features if not (f[0] == "rect" and abs(f[3] - f[1] - 20.0) < 0.01)]
    u0 = min((f[1] - f[3] / 2) if f[0] == "circle" else f[1] for f in ctrl) - PT04_MARGIN
    u1 = s7.w
    holes = []
    for f in ctrl:
        if f[0] == "circle":
            holes.append(cyl((f[1], f[2], -1), (f[1], f[2], PT04_T + 1), f[3]))
        else:
            holes.append(box(f[1], f[3], f[2], f[4], -1, PT04_T + 1))
    plate = box(u0, u1, 0, s7.h, 0, PT04_T)
    plate = cut(plate, holes + [label("PT04 front", 2.5, (u0 + u1) / 2 - 30.0, 4.0, PT04_T)])
    return plate, ctrl


# ------------------------------------------------------------------ PT05 drive-bay lane
PT05_WALL, PT05_BASE, PT05_ROOF = 2.4, 2.4, 2.0
PT05_LIP = (2.0, 5.0)                          # roof locating lips outside the walls: thickness, depth


def pt05():
    """Lane 0, all three rows, at the production 1/64 divider faces / ledge heights / roof, for the
    user's real Supermicro tray. The latch-hook window is cut in BOTH walls (production has it on the
    TRAY_HOOK side only), so the print also shows which side the hook is on. A tick scale on the base
    reads where the drive's rear face lands with the handle closed (0 = design, M19/M20).
    Printed in one piece standing up (walls vertical); the 2.5 mm ledges print as short overhangs.
    The roof is a separate plate (printed upside down) carrying the J07 wafer-head bumps."""
    xL = DIV_X[0] + T_DIV / 2                  # left divider lane face
    xR = DIV_X[1] - T_DIV / 2                  # right divider lane face
    y0, y1 = DIV_Y0, DIV_Y1
    base = box(xL - PT05_WALL, xR + PT05_WALL, 0.0, y1, DECK_TOP - PT05_BASE, DECK_TOP)
    walls = [box(xL - PT05_WALL, xL, y0, y1, DECK_TOP, ROOF_Z), box(xR, xR + PT05_WALL, y0, y1, DECK_TOP, ROOF_Z)]
    ledges = []
    for r in range(1, NR):
        zt = ROW_BASE[r]
        ledges += [box(xL, xL + LEDGE_PROTRUDE, y, y + LEDGE_LEN, zt - T_DIV, zt) for y in LEDGE_Y_RIGHT]
        ledges += [box(xR - LEDGE_PROTRUDE, xR, y, y + LEDGE_LEN, zt - T_DIV, zt) for y in LEDGE_Y_LEFT]
        n_, st = 5, LEDGE_PROTRUDE / 5         # 45 deg stepped gusset under each ledge: prints without
        for i in range(n_):                    # drooping, top face unchanged (fit review F9)
            w_ = LEDGE_PROTRUDE * (1 - (i + 1) / n_) + st
            z_a, z_b = zt - T_DIV - (i + 1) * st, zt - T_DIV - i * st
            ledges += [box(xL, xL + w_, y, y + LEDGE_LEN, z_a, z_b) for y in LEDGE_Y_RIGHT]
            ledges += [box(xR - w_, xR, y, y + LEDGE_LEN, z_a, z_b) for y in LEDGE_Y_LEFT]
    lane = union([base] + walls + ledges)
    wins = []
    for r in range(NR):
        for xa, xb in ((xL - PT05_WALL - 1, xL + 0.01), (xR - 0.01, xR + PT05_WALL + 1)):
            wins.append(box(xa, xb, HOOK_WIN["y0"], HOOK_WIN["y1"],
                            ROW_BASE[r] + HOOK_WIN["dz0"], ROW_BASE[r] + HOOK_WIN["dz1"]))
    y_rear = DRIVE_FRONT_Y + DRIVE_L                 # design drive rear face (chassis y)
    xc = (xL + xR) / 2
    scale = ticks_y(y_rear, xc - 30.0, DECK_TOP, n=5, along_x=+1) + ticks_y(y_rear, xc + 30.0, DECK_TOP, n=5, along_x=-1)
    lane = cut(lane, wins + scale + [label("PT05 lane 0", 4, xc, 90.0, DECK_TOP),
                                     label("drive rear 0", 3, xc, y_rear - 4.0, DECK_TOP)])
    # roof: underside at ROOF_Z, lips hug the walls; J07 band-screw heads under it (row-2 clearance)
    ry1 = min(y1, CH.ROOF_Y1)
    roof = box(xL - PT05_WALL - PT05_LIP[0], xR + PT05_WALL + PT05_LIP[0], y0, ry1, ROOF_Z, ROOF_Z + PT05_ROOF)
    lips = [box(xL - PT05_WALL - PT05_LIP[0], xL - PT05_WALL - 0.3, y0, ry1, ROOF_Z - PT05_LIP[1], ROOF_Z),
            box(xR + PT05_WALL + 0.3, xR + PT05_WALL + PT05_LIP[0], y0, ry1, ROOF_Z - PT05_LIP[1], ROOF_Z)]   # 0.3: F9
    P = {p.name: p for p in CH.sheet_parts()}
    heads = []
    for hp_ in P["S07_front_band"].flange_hole_points():
        x_, y_, _ = hp_["outer"]
        if hp_["edge"] == "S" and xL < x_ < xR:
            heads.append(cyl((x_, y_, ROOF_Z - 1.0), (x_, y_, ROOF_Z + 0.01), 6.0))   # M3 wafer head <= 1.0
    roof = union([roof] + lips + heads)
    roof = cut(roof, [label("PT05r roof", 3, (xL + xR) / 2, 100.0, ROOF_Z + PT05_ROOF)])
    return lane, roof, len(heads)


def pt05_sled_check(lane, roof):
    """The Supermicro tray envelope (handle closed, hook out) with a drive, seated in every row of
    the printed lane: any overlap with the print means the print, not the chassis, is wrong."""
    import sled as SL
    parts_ = [SL.tray(True), SL.drive_envelope()]
    worst = 0.0
    for r in range(NR):
        loc = Location((lane_x(0), 0.0, ROW_BASE[r]))
        for sp_ in parts_:
            sm = sp_.moved(loc)
            for obst in (lane, roof):
                v = sm & obst
                worst = max(worst, 0.0 if v is None else v.volume)
    return round(worst, 3)


# ------------------------------------------------------------------ PT06 motherboard frame
PT06_RIB = (3.0, 1.6)                          # lattice rib width, height (board underside must clear 1.6)
PT06_FENCE = (3.0, 12.0, 40.0)                 # corner fence: width, height, leg length
PT06_FENCE_CLR = 0.3                           # fence inner face outside the PCB edge
PT06_PITCH = 54.0                              # lattice spacing
PT06_PEG = (6.0, 3.0, 2.0)                     # peg OD (standoff), pin d (#6 / M3 hole), pin length
PT06_TARGET = (20.0, 0.5, (2.0, 4.0, 6.0, 8.0))  # hole target pad: size, gap under the board, ring radii
PT06_LEDGE = (4.0, 25.0)                       # board-edge ledge at standoff height: depth under the PCB, length
PT06_SCALE = (16.0, 26.0, 2.0)                 # edge scale pad: width, length (across the edge), height


def pt06():
    """Board-sized lattice in 2 x 2 tiles: corner fences locate the real PCB (outline, M01); once
    MB_HOLES is filled every hole gets a peg exactly STANDOFF tall with a pin, so the board seating on
    all pegs proves the hole map (M02) and that nothing underneath is taller than the standoff (M03)."""
    m = PT06_FENCE[0] + PT06_FENCE_CLR
    x0, x1 = MB_X - m, MB_X + MB_W + m
    y0, y1 = MB_Y0 - m, MB_Y1 + m
    xs, ys = (x0 + x1) / 2, (y0 + y1) / 2                       # tile seams
    rw, rh = PT06_RIB
    py0 = D - T - PSU["l"]
    recess_x0 = rear_to_front(84.221, 74.5) - 2.0              # placeholder PSU recess (M01), as in chassis
    ribs = [box(x0, x1, y, y + rw, 0, rh) for y in (y0, y1 - rw)]
    ribs += [box(x, x + rw, y0, y1, 0, rh) for x in (x0, x1 - rw)]
    nx, ny = max(1, round((x1 - x0) / PT06_PITCH)), max(1, round((y1 - y0) / PT06_PITCH))
    ribs += [box(x0 + i * (x1 - x0) / nx - rw / 2, x0 + i * (x1 - x0) / nx + rw / 2, y0, y1, 0, rh) for i in range(1, nx)]
    ribs += [box(x0, x1, y0 + j * (y1 - y0) / ny - rw / 2, y0 + j * (y1 - y0) / ny + rw / 2, 0, rh) for j in range(1, ny)]
    fw, fh, fl = PT06_FENCE
    fences = []
    # Locate on edges that EXIST (board review B4): the front-left and front-right corners, and the
    # rear edge between the rear-left cut-out and the I/O notch (u 97-241).  The rear-left corner of
    # the 431.8 x 426.72 rectangle is empty air (cut-out), so no fence there.
    for (cx, cy, sx, sy) in ((MB_X, MB_Y0, -1, -1), (MB_X + MB_W, MB_Y0, 1, -1)):
        ex = cx + sx * PT06_FENCE_CLR                            # fence inner face
        ey = cy + sy * PT06_FENCE_CLR
        fences.append(box(ex, ex + sx * fw, ey + sy * fw, ey - sy * fl, 0, fh))
        fences.append(box(ex + sx * fw, ex - sx * fl, ey, ey + sy * fw, 0, fh))
    ua, ub = MB_CUTOUTS[0][1] + 15.0, MB_CUTOUTS[1][0] - 15.0
    fences.append(box(MB_X + ua, MB_X + ub, MB_Y1 + PT06_FENCE_CLR, MB_Y1 + PT06_FENCE_CLR + fw, 0, fh))
    pegs, engr = [], []
    def tie(hx, hy):                                             # tie a feature to the nearest lattice rib
        gx = min([x0, x1 - rw] + [x0 + i * (x1 - x0) / nx for i in range(1, nx)], key=lambda g: abs(g - hx))
        return box(min(hx, gx), max(hx, gx), hy - rw / 2, hy + rw / 2, 0, rh)
    for (u, v) in MB_HOLES:
        hx, hy = mb_hole_xy(u, v)
        pegs.append(cyl((hx, hy, 0), (hx, hy, STANDOFF), PT06_PEG[0]))
        pegs.append(cyl((hx, hy, STANDOFF), (hx, hy, STANDOFF + PT06_PEG[2]), PT06_PEG[1]))
        pegs.append(tie(hx, hy))
    if not MB_HOLES:
        # Hole targets at the photo estimates (M02 not measured yet): a pad 0.5 mm under the board,
        # crosshair on the estimate, rings every 2 mm. Mark through each board hole with a fine marker,
        # lift the board and read the mark: u+ is right, v+ is toward the front (FIT_TEST 7, PT06).
        ts, tg, rings = PT06_TARGET
        zt = STANDOFF - tg
        for k, (u, v) in enumerate(MB_HOLES_EST):
            hx, hy = mb_hole_xy(u, v)
            pegs += [box(hx - ts / 2, hx + ts / 2, hy - ts / 2, hy + ts / 2, 0, zt), tie(hx, hy)]
            engr += [box(hx - ts / 2 - 1, hx + ts / 2 + 1, hy - TICK_W / 2, hy + TICK_W / 2, zt - TICK_D, zt + 0.01),
                     box(hx - TICK_W / 2, hx + TICK_W / 2, hy - ts / 2 - 1, hy + ts / 2 + 1, zt - TICK_D, zt + 0.01)]
            for r_ in rings:
                engr.append(cut(cyl((hx, hy, zt - TICK_D), (hx, hy, zt + 0.01), 2 * r_ + TICK_W),
                                [cyl((hx, hy, zt - TICK_D - 1), (hx, hy, zt + 1), 2 * r_ - TICK_W)]))
            engr += [label(f"H{k + 1}", 2.5, hx - 7.0, hy + 7.5, zt), label("u+", 2.2, hx + 7.5, hy + 1.8, zt),
                     label("v+", 2.2, hx + 1.8, hy - 8.0, zt)]
    # ledges under the board edge at standoff height (the fences only locate; these carry the board level,
    # so the hole marks and the edge readings are taken with the board where the standoffs will put it)
    ld, ll = PT06_LEDGE
    fc = PT06_FENCE_CLR                                          # ledges run out to the fence faces (joined)
    pegs += [box(MB_X - fc, MB_X + ll, MB_Y0 - fc, MB_Y0 + ld, 0, STANDOFF),
             box(MB_X + MB_W - ll, MB_X + MB_W + fc, MB_Y0 - fc, MB_Y0 + ld, 0, STANDOFF),
             box(MB_X + (ua + ub) / 2 - ll / 2, MB_X + (ua + ub) / 2 + ll / 2, MB_Y1 - ld, MB_Y1 + fc, 0, STANDOFF)]
    # tick scales (1 mm, long every 5, +/-10) under the three estimated cut-out edges: read where the
    # board edge lands, looking straight down (M01; PSU-connector edge = M11)
    sw, sl, sh = PT06_SCALE
    scales = [("y", MB_X + (MB_CUTOUTS[2][0] + MB_W) / 2, MB_Y1 - MB_CUTOUTS[2][3], "PSU edge"),   # front edge of the PSU cut-out
              ("y", MB_X + MB_CUTOUTS[0][1] / 2, MB_Y1 - MB_CUTOUTS[0][3], "card cut-out"),         # front edge of the card cut-out
              ("x", MB_X + MB_CUTOUTS[0][1], MB_Y1 - MB_CUTOUTS[0][3] / 2, "cut-out side")]         # its right edge
    for ax_, cx, cy, txt in scales:
        if ax_ == "y":
            pegs += [box(cx - sw / 2, cx + sw / 2, cy - sl / 2, cy + sl / 2, 0, sh), tie(cx, cy)]
            engr += ticks_y(cy, cx - sw / 2, sh, n=10, along_x=+1) + [label("0 = est", 2.0, cx + 3.0, cy + 2.5, sh)]
        else:
            pegs += [box(cx - sl / 2, cx + sl / 2, cy - sw / 2, cy + sw / 2, 0, sh), tie(cx, cy)]
            engr += ticks_x(cx, cy - sw / 2, sh, n=10, along_y=+1) + [label("0", 2.0, cx + 2.5, cy + 4.5, sh)]
    # splice pads + pin holes across both seams (3 per seam half)
    pads, pinholes = [], []
    sp = 12.0
    # one pad straddles the seam, so after the tile cut each half stays joined to its half of the seam
    # rib (two separate pads 2 mm off the seam floated 0.5 mm clear of the 1.5 mm half-rib)
    for t in (0.2, 0.5, 0.8):
        for (ya, yb) in ((y0, ys), (ys, y1)):
            yy = ya + t * (yb - ya)
            pads.append(box(xs - sp / 2 - 4, xs + sp / 2 + 4, yy - 4, yy + 4, 0, rh))
            pinholes += [cyl((xx, yy, -1), (xx, yy, rh + 1), 3.2) for xx in (xs - sp / 2, xs + sp / 2)]
        for (xa, xb) in ((x0, xs), (xs, x1)):
            xx = xa + t * (xb - xa)
            pads.append(box(xx - 4, xx + 4, ys - sp / 2 - 4, ys + sp / 2 + 4, 0, rh))
            pinholes += [cyl((xx, yy, -1), (xx, yy, rh + 1), 3.2) for yy in (ys - sp / 2, ys + sp / 2)]
    frame = cut(union(ribs + fences + pegs + pads), pinholes + engr)
    tiles = {}
    for (nm, bx, by) in (("FL", (x0 - 1, xs), (y0 - 1, ys)), ("FR", (xs, x1 + 1), (y0 - 1, ys)),
                         ("RL", (x0 - 1, xs), (ys, y1 + 1)), ("RR", (xs, x1 + 1), (ys, y1 + 1))):
        tiles[nm] = frame & box(bx[0], bx[1], by[0], by[1], -1, 30)
    splice = union([box(-sp / 2 - 4, sp / 2 + 4, -4, 4, 0, 2.0)] +
                   [cyl((x, 0, 2.0), (x, 0, 2.0 + rh - 0.2), 3.0) for x in (-sp / 2, sp / 2)])   # pins stop above the bench
    return tiles, splice, dict(x0=x0, x1=x1, y0=y0, y1=y1, recess=(recess_x0, py0 - 2.0), holes=len(MB_HOLES),
                               hole_targets=0 if MB_HOLES else len(MB_HOLES_EST), edge_scales=len(scales))


# ------------------------------------------------------------------ preview
CALLOUT = {"PT01": "PT01 lane mating jig (+ b stand, c shims): M05 depth, M18 side, conn height",
           "PT02": "PT02 L/R PSU bay rings: PSU through window + skid/S13/S14/S18 section (M11)",
           "PT03": "PT03 rear I/O template, one piece, laid diagonally: ports vs board (M12)",
           "PT04": "PT04 control plate, band + A10 stack: switches, LEDs, USB",
           "PT05": "PT05 drive-bay lane 0, rows 0-2 + roof: Supermicro tray + drive slide, ledges, hook windows, drive-rear scale",
           "PT06": "PT06 motherboard frame, 4 tiles + splices: outline, holes (pegs from MB_HOLES), underside"}


def preview(placed):
    """All kit parts laid out as printed, one render (fit-test/drawings/print_kit.png)."""
    from render import Scene, annotate_numbered
    sc, x, y, row_h, callouts, seen = Scene(), 0.0, 0.0, 0.0, [], set()
    for name, s in placed.items():
        bb = s.bounding_box()
        w_, d_ = bb.max.X - bb.min.X, bb.max.Y - bb.min.Y
        if x + w_ > 900.0:
            x, y, row_h = 0.0, y + row_h + 20.0, 0.0
        sc.add(s.moved(Location((x, y, 0))), "#d98c2b" if name.startswith("PT01") else "#4f7fb0", 0.1)
        key = next(k for k in CALLOUT if name.startswith(k))
        if key not in seen:
            seen.add(key)
            callouts.append((CALLOUT[key], (x + w_ / 2, y + d_ / 2, bb.max.Z - bb.min.Z), (40, -60)))
        x += w_ + 20.0
        row_h = max(row_h, d_)
    img, info = sc.render(-25, 55, 1800, 1150)
    os.makedirs(os.path.join(HERE, "fit-test", "drawings"), exist_ok=True)
    annotate_numbered(img, "Rev C printed test-fit kit PT01-PT06 (as laid on the bed)",
                      f"PLA+, 0.2 mm layers, no supports; every part fits a {BED + 6:.0f} mm bed. Procedure: FIT_TEST.md section 7.",
                      callouts, info).save(os.path.join(HERE, "fit-test", "drawings", "print_kit.png"))


# ------------------------------------------------------------------ main
def main():
    os.makedirs(OUT, exist_ok=True)
    for f in os.listdir(OUT):
        if f.startswith("PT0"):
            os.remove(os.path.join(OUT, f))
    parts = {}
    parts["PT01_lane_mating_jig"] = pt01()
    parts["PT01b_pcb_stand"] = pt01b()
    parts["PT01c_pcb_shims"] = pt01c()
    bays = psu_bays()
    for b in bays:
        parts[f"PT02{b['name']}_psu_bay_ring"] = pt02(b)
    parts["PT03_rear_io_template"], rear_feats = pt03()
    plate, ctrl = pt04()
    parts["PT04_control_plate"] = plate
    lane, roof, n_heads = pt05()
    sled_overlap = pt05_sled_check(lane, roof)
    parts["PT05_drive_bay_lane"], parts["PT05r_drive_bay_roof"] = lane, roof.rotate(Axis.X, 180)   # roof face down
    tiles, splice, mb = pt06()
    for k, t_ in tiles.items():
        parts[f"PT06{k}_mb_frame_tile"] = t_
    parts["PT06s_mb_frame_splice_x12"] = splice

    rep = dict(generated_by="print_fit.py", bed_limit_mm=BED, print_clearance_mm=PRINT_CLR, parts={}, checks={})
    placed = {}
    for name, s in parts.items():
        s = to_bed(s)
        placed[name] = s
        export_stl(s, os.path.join(OUT, name + ".stl"), tolerance=0.02, angular_tolerance=0.15)
        export_step(s, os.path.join(OUT, name + ".step"))
        pin_step(os.path.join(OUT, name + ".step"))
        fp = footprint(s)
        rep["parts"][name] = dict(size_mm=fp, volume_cm3=round(s.volume / 1000, 1),
                                  pla_g=round(s.volume / 1000 * PLA_G_CM3, 1))
        rep["checks"][f"{name}_fits_bed"] = dict(value=max(fp[0], fp[1]), limit=BED, ok=max(fp[0], fp[1]) <= BED)
        n_pc = len(s.solids())          # every print must be one connected body (loose islands print as debris)
        rep["checks"][f"{name}_one_piece"] = dict(value=n_pc, limit=PIECES.get(name, 1), ok=n_pc == PIECES.get(name, 1))
    rep["pt01"] = dict(pcb_front_face_y=round(J_PCB_Y0, 3), pcb_bottom_above_drive_bottom=round(J_PCB_Z, 3),
                       slot_floor=round(J_PCB_Z - SHIM_NOM, 3), shim_nominal=SHIM_NOM,
                       pcb_left_edge_x=round(J_PCB_X0, 3), pcb_right_edge_x_lane3=round(J_PCB_X1_L3, 3),
                       connector_x=round(J_CONN_X, 3),
                       mate_gap=MATE_GAP, drive_conn_z=DRIVE_CONN_Z, drive_conn_dx=DRIVE_CONN_DX,
                       read=("depth tick d at the drive front (+ = further back): MATE_GAP_real = MATE_GAP - d; "
                             "PCB-edge tick r (+ = right, front view): BP_X must move by r for lane 0 (M18); "
                             "shim s that mates freely: DRIVE_CONN_Z - BP_CONN_Z is off by s - 1.0 (M05)"))
    rep["pt02"] = [{k: (round(v, 3) if isinstance(v, float) else v) for k, v in b.items()} for b in bays]
    for b in bays:
        w_, h_ = b["x1"] - b["x0"], b["z1"] - b["z0"]
        rep["checks"][f"psu_bay_{b['name']}_width_margin"] = dict(value=round(w_ - PSU["w"], 3), limit=0.4, ok=w_ - PSU["w"] >= 0.4)
        rep["checks"][f"psu_bay_{b['name']}_height_margin"] = dict(value=round(h_ - PSU["h"], 3), limit=0.4, ok=h_ - PSU["h"] >= 0.4)
    rep["pt03_apertures"] = len(rear_feats)
    rep["pt04_controls"] = len(ctrl)
    rep["pt05"] = dict(lane_inner_gap=round(DIV_X[1] - DIV_X[0] - T_DIV, 3), tray_width_hold=TRAY_W,
                       design_side_clearance=round(SLIDE_CLR, 3), hook_window_y=(round(HOOK_WIN["y0"], 3), round(HOOK_WIN["y1"], 3)),
                       hook_window_dz=(HOOK_WIN["dz0"], HOOK_WIN["dz1"]), drive_rear_scale_zero_y=round(DRIVE_FRONT_Y + DRIVE_L, 3),
                       ledge_tops=[round(ROW_BASE[r], 3) for r in range(1, NR)], roof_underside=round(ROOF_Z, 3),
                       band_screw_heads_under_roof=n_heads, tray_overlap_mm3=sled_overlap)
    rep["checks"]["pt05_tray_fits_printed_lane"] = dict(value=sled_overlap, limit=0.05, ok=sled_overlap <= 0.05)
    rep["pt06"] = {k: (round(v, 2) if isinstance(v, float) else v) for k, v in mb.items()}
    rep["pt06"]["status"] = ("pegs at every MB_HOLES entry" if MB_HOLES else
                             "MB_HOLES is empty (M02 HOLD): target pads at the 10 photo-estimated holes (mark through "
                             "each board hole, read the offset), edge scales under the cut-outs; enter the measured "
                             "holes in params.MB_HOLES and rebuild to get pegs")
    json.dump(rep, open(os.path.join(OUT, "print_fit_report.json"), "w"), indent=1)
    preview(placed)
    bad = [k for k, v in rep["checks"].items() if not v["ok"]]
    for name, p in rep["parts"].items():
        print(f"  {name}: {p['size_mm']} mm, {p['pla_g']} g")
    if bad:
        print("print_fit FAIL:", bad)
    return rep


if __name__ == "__main__":
    r = main()
    sys.exit(1 if any(not v["ok"] for v in r["checks"].values()) else 0)
