"""Rev C printed 3.5in sled (OEM-style open tray), handle, latch and fibre spine.

Sled-local coordinates: x 0..SW left->right seen from the front, y 0 = bezel front
(chassis front when latched) increasing rearward, z 0 = underside of the side walls
(rests on the divider ledge tabs).

Printed parts (PETG):
  P01 sled body    - side walls, bottom ribs, bezel frame, pivot ears, latch block,
                     rear light-pickup block.  Prints upright (ribs on the bed).
  P02 handle       - perforated cam handle, 5 x 3 grille, hook + tongue. Prints face-down.
  P03 latch        - replaceable flexure release button.  Prints flat.
  P04 fibre spine  - two 1 mm PMMA fibre grooves, screws onto the right wall top.
"""
from __future__ import annotations
import math
from params import *            # noqa: F401,F403
from geom import box, cyl, cone, union, cut

# ------------------------------------------------------------------ derived sled geometry
PIVOT = (9.0, 4.0)              # handle pivot axis (x, y), vertical; long hook lever
PIVOT_BORE = 3.3                # M3 x 16 screw (or 3 mm shoulder pin) as the pivot
# Bezel layout (OEM): handle bar across the bottom, fixed grille above it.
EAR_LO = (0.0, 2.4)             # lower pivot ear / bottom rail
HANDLE_Z = (2.7, 12.7)          # 10 mm handle bar
EAR_MID = (13.0, 15.4)          # upper pivot ear / rail between handle and grille
GRILLE_Z = (15.4, 29.2)         # fixed grille band
TOP_RAIL = (29.2, BEZEL_H)
RIGHT_BLOCK_W = 15.0
RB_X0 = SW - BEZEL_CLR - RIGHT_BLOCK_W          # right latch block left face
HANDLE_X1 = RB_X0 - 0.6                          # handle face right end
TONGUE = dict(x0=HANDLE_X1 - 1.0, x1=RB_X0 + 2.8, z0=5.0, z1=10.5)
FIBRE_X = (99.9, 102.4)          # groove / bore centres
SPINE_X0 = SW - WALL_T - 5.9     # fibre spine inner edge
RIGHT_WALL_TOP = DRIVE_H + SLED_FLOOR + 0.3      # 27.61 (spine sits on it)
SPINE_TOP = SLED_WALL_H
LED_LOCAL_X = 100.35            # [EST] LED x in sled coords (lanes 0..3 = 100.21..100.46)
LED_LOCAL_Z = [SLED_FLOOR + DRIVE_CONN_Z - BP_CONN_Z + z for z in BP_LED_Z]  # fault, act
SCREW_Z = SLED_FLOOR + DRIVE_SIDE_HOLE_Z
SCREW_Y = [DRIVE_FRONT_Y + y for y in DRIVE_SIDE_HOLES_Y]
HOOK_Z = (4.2, 11.2)            # hook height, sled-local (window dz 3.2..12.2)
HOOK_TIP_X = -(SLIDE_CLR + T_DIV + 0.2)   # tip may pass the divider far face by <= 0.2
HOOK_R_TIP = PIVOT[0] - HOOK_TIP_X
HANDLE_MAX_DEG = 35.0           # opening limit (hook must stay ahead of the drive face)
LATCH_SCREW_Z = (4.4, 11.1)


def _grille_cuts(x0, x1, z0, z1, y0, y1):
    cols, rows = GRILLE_COLS, GRILLE_ROWS
    sw, sh = GRILLE_SLOT
    px, pz = GRILLE_PITCH
    if rows == 4:                    # optional 5 x 4 variant: thinner slots, same band
        sh, pz = 2.4, 3.4
    span_x = (cols - 1) * px + sw
    span_z = (rows - 1) * pz + sh
    cx, cz = (x0 + x1) / 2, (z0 + z1) / 2
    out = []
    for c in range(cols):
        for r in range(rows):
            xa = cx - span_x / 2 + c * px
            za = cz - span_z / 2 + r * pz
            out.append(box(xa, xa + sw, y0 - 0.1, y1 + 0.1, za, za + sh))
    return out


def sled_body():
    wl = box(0, WALL_T, BEZEL_D - 0.5, 152.0, 0, SLED_WALL_H)
    wr = box(SW - WALL_T, SW, BEZEL_D - 0.5, SLED_LEN, 0, RIGHT_WALL_TOP)
    ribs = [box(0, SW, y0, y0 + 8, 0, SLED_FLOOR) for y0 in (12.0, 74.0, 138.0)]
    # rear tie under the pickup block keeps the open tray square before a drive is fitted
    rear_tie = box(0, SW, 150.0, 154.0, 0, SLED_FLOOR)
    # bezel back plate (airflow window behind the grille band only)
    plate = box(BEZEL_CLR, SW - BEZEL_CLR, 6.0, BEZEL_D, 0, BEZEL_H)
    # fixed front grille plate above the handle bar, spanning pivot ear to latch block
    grille = box(BEZEL_CLR, RB_X0, 0, 2.5, EAR_MID[0], BEZEL_H)
    # pivot ears (left) and latch block (right)
    ear_lo = box(BEZEL_CLR, 14.0, 0, BEZEL_D, *EAR_LO)
    ear_hi = box(BEZEL_CLR, 14.0, 0, BEZEL_D, *EAR_MID)
    rblock = box(RB_X0, SW - BEZEL_CLR, 0, BEZEL_D, 0, BEZEL_H)
    # rails closing the bezel frame
    rail_lo = box(BEZEL_CLR, SW - BEZEL_CLR, 3.5, BEZEL_D, *EAR_LO)
    rail_mid = box(BEZEL_CLR, SW - BEZEL_CLR, 2.4, BEZEL_D, *EAR_MID)
    rail_hi = box(BEZEL_CLR, SW - BEZEL_CLR, 2.4, BEZEL_D, *TOP_RAIL)
    # rear light-pickup block on the right wall extension (behind the drive)
    pickup = box(97.6, SW - WALL_T, DRIVE_FRONT_Y + DRIVE_L + 0.4, SLED_LEN,
                 11.0, RIGHT_WALL_TOP)
    body = union([wl, wr, *ribs, rear_tie, plate, grille, ear_lo, ear_hi, rblock,
                  rail_lo, rail_mid, rail_hi, pickup])

    tools = []
    # grille slots in the fixed front plate + airflow window through the back plate behind them
    tools += _grille_cuts(15.0, RB_X0 - 1.0, GRILLE_Z[0], GRILLE_Z[1], 0.0, 2.5)
    tools.append(box(15.0, RB_X0 - 1.0, 2.4, BEZEL_D + 0.1, GRILLE_Z[0] + 0.3, GRILLE_Z[1] - 0.3))
    # sweep pocket for the cam hook (handle opens to HANDLE_MAX_DEG)
    tools.append(cyl((PIVOT[0], PIVOT[1], HOOK_Z[0] - 0.6), (PIVOT[0], PIVOT[1], HOOK_Z[1] + 0.6),
                     2 * (HOOK_R_TIP + 0.8)))
    # wall lightening/airflow windows between the screw positions
    for x0, x1, top in ((-.1, WALL_T + .1, SLED_WALL_H), (SW - WALL_T - .1, SW + .1, RIGHT_WALL_TOP)):
        tools.append(box(x0, x1, 48.0, 130.0, 3.5, top - 4.0))
    # drive side screws: clearance + 82 deg countersink from the outside face
    for y in SCREW_Y:
        tools.append(cyl((-1, y, SCREW_Z), (SW + 1, y, SCREW_Z), 3.7))
        tools.append(cone((-0.01, y, SCREW_Z), (1.95, y, SCREW_Z), 7.0, 3.6))
        tools.append(cone((SW + 0.01, y, SCREW_Z), (SW - 1.95, y, SCREW_Z), 7.0, 3.6))
    # handle pivot bore through both ears
    tools.append(cyl((PIVOT[0], PIVOT[1], -1), (PIVOT[0], PIVOT[1], BEZEL_H + 1), PIVOT_BORE))
    # clearance for the swinging handle barrel between the ears
    tools.append(cyl((PIVOT[0], PIVOT[1], EAR_LO[1]), (PIVOT[0], PIVOT[1], EAR_MID[0]), 9.0))
    # latch (handle-bar height): front button aperture and rear spring pocket in the right block
    tools.append(box(RB_X0 + 3.0, SW - BEZEL_CLR - 2.5, -0.1, 6.5, 3.2, 12.2))
    tools.append(box(RB_X0 + 2.0, SW - BEZEL_CLR - 1.5, 6.5 - 0.01, BEZEL_D + 0.1, 2.6, 12.9))
    # tongue slot on the latch block's left face (receives the handle tongue)
    tools.append(box(RB_X0 - 0.1, TONGUE["x1"] + 0.4, 0.4, 4.0, TONGUE["z0"] - 0.4, TONGUE["z1"] + 0.4))
    # latch screw holes (2 x M2 self-tapping from the rear)
    for z in LATCH_SCREW_Z:
        tools.append(cyl((SW - BEZEL_CLR - 1.0, 7.5, z), (SW - BEZEL_CLR - 1.0, BEZEL_D + .1, z), 1.6))
    # fibre bores through the bezel (front indicator windows) at the spine groove height
    zf = SPINE_TOP - 0.9
    for xf in FIBRE_X:
        tools.append(cyl((xf, -0.1, zf), (xf, BEZEL_D + 0.1, zf), 1.25))
    # fibre channels in the pickup block: one straight sloped bore per fibre, from the spine
    # groove at the top to the rear face, aimed at its LED (activity upper, fault lower)
    for xf, y_top, zl in ((FIBRE_X[0], 158.2, LED_LOCAL_Z[1]), (FIBRE_X[1], 159.5, LED_LOCAL_Z[0])):
        p0 = (xf, y_top, RIGHT_WALL_TOP + 0.3)
        p1 = (LED_LOCAL_X, SLED_LEN, zl)
        d = [b - a for a, b in zip(p0, p1)]
        n = sum(v * v for v in d) ** 0.5
        p0e = tuple(a - 0.5 * v / n for a, v in zip(p0, d))
        p1e = tuple(b + 0.5 * v / n for b, v in zip(p1, d))
        tools.append(cyl(p0e, p1e, 1.3))
    # spine screw pilots (M2 self-tapping) in the right wall top
    for y in (30.0, 90.0, 145.0):
        tools.append(cyl((SW - WALL_T / 2, y, RIGHT_WALL_TOP - 6), (SW - WALL_T / 2, y, RIGHT_WALL_TOP + 1), 1.6))
    return cut(body, tools)


def handle(angle_deg: float = 0.0):
    """Handle in sled coordinates, rotated open by angle_deg about the pivot."""
    z0, z1 = HANDLE_Z
    face = box(PIVOT[0], HANDLE_X1, 0.0, 3.2, z0, z1)
    barrel = cyl((PIVOT[0], PIVOT[1], z0), (PIVOT[0], PIVOT[1], z1), 8.4)
    # cam hook: a lever leaving the barrel toward -x; tip passes through the divider window
    hook = box(HOOK_TIP_X, PIVOT[0], PIVOT[1] - 0.9, PIVOT[1] + 0.9, HOOK_Z[0], HOOK_Z[1])
    tongue = box(TONGUE["x0"], TONGUE["x1"], 0.8, 3.2, TONGUE["z0"], TONGUE["z1"])
    # finger pull lip along the top of the bar (sits just under the fixed grille)
    lip = box(PIVOT[0] + 10, HANDLE_X1 - 2, -2.0, 0.01, z1 - 2.5, z1)
    h = union([face, barrel, hook, tongue, lip])
    tools = []
    # shallow grip grooves on the bar face (cosmetic, OEM-like)
    for k in range(4):
        x = PIVOT[0] + 14 + k * 16.0
        tools.append(box(x, x + 10.0, -0.1, 0.6, z0 + 2.0, z0 + 5.0))
    tools.append(cyl((PIVOT[0], PIVOT[1], z0 - 1), (PIVOT[0], PIVOT[1], z1 + 1), PIVOT_BORE))
    # latch notch in the tongue's rear face (partial depth keeps the tip attached)
    tools.append(box(TONGUE["x1"] - 2.2, TONGUE["x1"] - 0.8, 2.2, 3.3, TONGUE["z0"] - 0.1, TONGUE["z1"] + 0.1))
    h = cut(h, tools)
    if angle_deg:
        from build123d import Axis, Location
        h = h.moved(Location((-PIVOT[0], -PIVOT[1], 0)))
        h = h.rotate(Axis.Z, -angle_deg)
        h = h.moved(Location((PIVOT[0], PIVOT[1], 0)))
    return h


def latch():
    """Flexure latch: red button at the front, cantilever spring, catch tooth."""
    x0, x1 = RB_X0 + 3.4, SW - BEZEL_CLR - 2.9
    button = box(x0, x1, 0.4, 6.5, 3.6, 11.8)
    arm = box(x1 - 1.2, x1 + 0.4, 6.5, 8.7, 2.8, 12.7)
    base = box(SW - BEZEL_CLR - 2.6, SW - BEZEL_CLR - 1.6, 7.0, 8.7, 2.8, 12.7)
    root = box(x1 - 1.2, SW - BEZEL_CLR - 1.6, 7.6, 8.7, 2.8, 12.7)
    # catch tooth sits in the tongue notch from behind; pressing the button (+y) frees it
    catch = box(TONGUE["x1"] - 2.0, TONGUE["x1"] - 1.0, 2.35, 3.7, TONGUE["z0"] + 0.5, TONGUE["z1"] - 0.5)
    bridge_ = box(TONGUE["x1"] - 1.1, x0 + 0.01, 3.35, 3.7, TONGUE["z0"] + 0.5, TONGUE["z1"] - 0.5)
    l = union([button, arm, base, root, catch, bridge_])
    for z in LATCH_SCREW_Z:
        l = l - cyl((SW - BEZEL_CLR - 1.0, 6.9, z), (SW - BEZEL_CLR - 1.0, 8.8, z), 2.2)
    return l


def fibre_spine():
    y0, y1 = BEZEL_D, DRIVE_FRONT_Y + DRIVE_L + 0.4
    s = box(SPINE_X0, SW, y0, y1, RIGHT_WALL_TOP, SPINE_TOP)
    tools = []
    for xf in FIBRE_X:
        tools.append(box(xf - 0.6, xf + 0.6, y0 - 0.1, y1 + 0.1, SPINE_TOP - 1.5, SPINE_TOP + 0.1))
    for y in (30.0, 90.0, 145.0):
        tools.append(cyl((SW - WALL_T / 2, y, RIGHT_WALL_TOP - 0.1), (SW - WALL_T / 2, y, SPINE_TOP + 0.1), 2.2))
        tools.append(cyl((SW - WALL_T / 2, y, SPINE_TOP - 1.2), (SW - WALL_T / 2, y, SPINE_TOP + 0.1), 4.0))
    return cut(s, tools)


def drive_envelope():
    x0 = (SW - DRIVE_W) / 2
    return box(x0, x0 + DRIVE_W, DRIVE_FRONT_Y, DRIVE_FRONT_Y + DRIVE_L,
               SLED_FLOOR, SLED_FLOOR + DRIVE_H)


def cam_report():
    """Kinematics of the hook in the divider window (sled-local; closed sled y = 0)."""
    hx, hy = -(SLIDE_CLR + T_DIV / 2), PIVOT[1]   # hook contact (mid-sheet) when closed
    px, py = PIVOT
    r = math.hypot(hx - px, hy - py)
    a0 = math.atan2(hy - py, hx - px)
    rows = []
    for deg in range(0, int(HANDLE_MAX_DEG) + 1, 1):
        a = a0 - math.radians(deg)          # opening rotates the hook clockwise from above
        x, y = px + r * math.cos(a), py + r * math.sin(a)
        tip_x = px + (HOOK_TIP_X - px) * math.cos(math.radians(deg))
        rows.append(dict(open_deg=deg, hook_x=round(x, 3), hook_y=round(y, 3),
                         sled_travel_out=round(y - hy, 3),
                         hook_in_window=tip_x < -SLIDE_CLR - 0.05))
    disengage = next((r_["open_deg"] for r_ in rows if not r_["hook_in_window"]), None)
    return dict(pivot=PIVOT, contact_radius=round(r, 3), table=rows,
                hook_leaves_window_deg=disengage,
                stroke_at_disengage=next((r_["sled_travel_out"] for r_ in rows
                                          if r_["open_deg"] == disengage), None))
