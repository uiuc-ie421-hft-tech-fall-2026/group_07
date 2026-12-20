"""Rev C parameters: X10DRU-XLL 3U chassis, 4-wide x 3-high 3.5in bay.

Single source of truth for every generated output in revC/.
Units: millimetres.  Coordinate system (NEW in Rev C, differs from Rev B/R1):
    x = 0 at the LEFT outside skin as seen from the FRONT, increasing to the right
    y = 0 at the FRONT face, increasing toward the rear
    z = 0 at the outside bottom, increasing upward
R1 rear-panel coordinates (x measured from the left when looking at the REAR of
a 445 mm panel) are converted with rear_to_front() below.

Every value is tagged in the comment as one of:
    [PUB]  published manufacturer dimension
    [EST]  image-derived estimate inherited from Astra's R1 / C2 reconstruction
    [DES]  Rev C design choice
    [HOLD] placeholder that must be replaced by a measurement before cutting
"""
from __future__ import annotations
import math
import os

# ---------------------------------------------------------------- stock
T = 0.79375             # [DES] SHELL sheet: 1/32 in steel (22 ga = 0.76 also fine; measure, M13)
T_DIV = 0.396875        # [DES] bay dividers: 1/64 in (user decision 2026-12-08: the bay takes the
                        #       real Supermicro trays, 107.1 over the rails, so at the 107.95 lane
                        #       pitch only 0.85 mm is left between trays; 1/32 cannot fit).


def gauge_name(t):
    return {0.79375: "1/32 in", 0.396875: "1/64 in"}.get(round(t, 6), f"{t:.3f} mm")


GAUGE = {T: gauge_name(T), T_DIV: gauge_name(T_DIV)}
HOLE_D = 3.4            # [DES] universal fastener hole: 1/8 in blind rivet OR M3 screw
HEAD_BELOW_FLOOR = 1.0  # [DES] max head height under the floor (domed rivet / M3 wafer head / folded divider tab)
HEAD_ABOVE_LID = 1.0    # [DES] max head height on top of the lid (M3 wafer heads, J11/J12)
U3 = 133.35             # [PUB] EIA-310 3U pitch: body + heads above and below must fit in it
FASTENING = "screw"     # [DES] user choice: "screw" (default) or "rivet"; same cut files either way
SHEET_CATALOG = [       # [DES] supplier quote 2026-11-13: (label, W, H, price USD, in stock)
    ("24x36", 609.6, 914.4, 36.98, 3),
    ("24x48", 609.6, 1219.2, 59.98, 2),
]
# ---- waterjet: the user's OMAX 2652 cuts every sheet part ----------------------------------
WJ_MACHINE = "OMAX 2652"
WJ_ENVELOPE = (1321.0, 660.0)   # [PUB] 4'4" x 2'2" cutting envelope (accessories can reduce it)
WJ_POS_ACC = 0.025              # [PUB] +/-0.001 in linear positional accuracy (machine, at 22 C)
WJ_KERF = 0.85                  # [EST] 0.030 in mixing tube: 0.76 new .. ~1.0 worn. Measure it on the
                                #       first cut and enter it in OMAX Layout (kerf compensation ON)
WJ_PART_TOL = 0.13              # [EST] +/-0.005 in achievable part tolerance on 0.8 mm sheet with kerf
                                #       compensation (kerf drift with tube wear dominates, not the axes)
WJ_MIN_HOLE = 1.5               # [PUB] smallest hole / slot width that pierces reliably (0.060 in)
WJ_MIN_WEB = 2.0                # [DES] min ligament between two cuts on 0.8 mm sheet (>= 2.5 t)
WJ_TAB_BELOW = 60.0             # [DES] parts smaller than this in both directions get micro-tabs
SHEET_EDGE = 12.7               # [DES] clamp / weight margin and sheared-edge trim per sheet side
NEST_GAP_MIN = 6.0              # [DES] required part-to-part gap: kerf + lead-in/out + a skeleton
                                #       stiff enough that 0.8 mm sheet does not flutter
NEST_GAP_MAX = 20.0             # [DES] after choosing the purchase, parts are spread up to this
BEND_TOL = 0.4                  # [EST] +/- fold position on a hand-folded perforated line
SLOT_FLOAT = 2 * BEND_TOL       # [DES] flange holes are slotted this much along the bend normal;
                                #       the mating flat hole is round and locates the joint
RELIEF_W = 1.5                  # [DES] bend-relief notch width (>= kerf, >= t, >= WJ_MIN_HOLE)
# ---- perforated fold lines (user decision: no brake) -----------------------------------------
# Every panel bend >= PERF_MIN_LEN gets a row of slots on its centre line, cut by the waterjet,
# so it folds by hand exactly on the line (angle clamp + block, or a hand seamer).
PERF_W = 1.5                    # [DES] slot width across the bend (>= WJ_MIN_HOLE)
PERF_L = 6.0                    # [DES] slot length along the bend
PERF_BRIDGE = 4.0               # [DES] metal left between slots: 60 % of the line removed
PERF_END = 3.0                  # [DES] solid metal kept at each end of a bend (plus the relief reach at a corner relief)
PERF_MIN_LEN = 25.0             # [DES] shorter bends (small parts) are folded in a vise
TAB_W = 10.0                    # [DES] locating tab width (dividers, fan wall, PSU divider)
TOP_RAIL_Y1 = 160.0     # [DES] top side rails stop here: the motherboard (431.8) and backplanes
                        #       must drop in past the skins, and full rails leave only 404 mm
SKIN_LIP = 4.0          # [DES] inward top lip on the skins = lid seat behind the rails (< 5.6 board gap)
A = 19.05               # [DES] 3/4 in angle leg
AT = 3.175              # [DES] 1/8 in angle wall
ANGLE_STOCK_LEN = 2438.4        # [DES] 8 ft angle lengths
KERF = 3.0                      # [DES] saw kerf allowance

# Bend allowance for hand folds: inside radius ~= t, K = 0.44 (calibrate with the fit-test
# coupons, one per gauge)
K_FACTOR = 0.44


def bend_allow(t):
    return math.pi / 2 * (t + K_FACTOR * t)


def outside_setback(t):
    return 2 * t                      # inside radius t + thickness t


def bend_deduct(t):
    return 2 * outside_setback(t) - bend_allow(t)   # subtract per 90 deg bend


BEND_R = T
BEND_ALLOW_90 = bend_allow(T)
OUTSIDE_SETBACK = outside_setback(T)
BEND_DEDUCT_90 = bend_deduct(T)

# ---------------------------------------------------------------- envelope
W = 443.0               # [DES] OEM SC836 body is 437; +6 for the internal angle frame.
                        #       443 + 2*3.175 ear legs = 449.35 < 450 EIA-310 opening.
H = U3 - HEAD_BELOW_FLOOR - HEAD_ABOVE_LID   # [DES] 131.35: body + 1 mm heads each side = exactly 3U
                        #       (review V05: at 132 the lid screw heads made it 134.65)
W_IN = W - 2 * T
LID_IN = H - T          # underside of lid

# ---------------------------------------------------------------- deck (Rev C.1: flat floor)
# User decision 2026-11-14: no hats.  The floor is one flat 1/32 sheet (OEM-style); the
# motherboard sits on M3 standoffs, the PSUs and the bottom row of sleds sit on the floor,
# and dividers / fan wall / PSU divider locate in waterjet slots (no screws).
DECK_TOP = T                    # floor top = datum for the board, PSUs and the bay

# ---------------------------------------------------------------- drive bay
NL, NR = 4, 3           # [DES] 4 wide x 3 high, 12 x 3.5in
PITCH = 107.95          # [EST] BPN-SAS-815TQ connector pitch (~108.0 +/-1.5 scaled)
ROW_P = 32.0            # [DES] row pitch; >= 815TQ PCB height 29.2 [EST] + clips
X0 = (W - NL * PITCH) / 2               # 5.6: centreline of left outer divider
DIV_X = [X0 + k * PITCH for k in range(NL + 1)]
# ---- drive trays: Supermicro OEM 3.5in hot-swap trays (user decision 2026-12-08) ------------
# Black tray with the red push-button release (MCP-220-00075-0B family; the user named
# 05-SC82708-XX00C104). Values are from a printable replica (Thingiverse 5173252, reported to fit a
# CSE-815) until the user's tray is measured (M14, M19, M20). Tray-local coordinates: x 0..TRAY_W left
# to right seen from the front, y 0 = tray front face (= chassis front when latched), z 0 = underside
# of the side rails (what rests on the floor / ledge tabs).
TRAY_W = 107.1          # [HOLD] width over the side rails = width of the front (M14)
TRAY_RAIL_W = (2.5, 3.0)        # [HOLD] left / right rail thickness beside the drive (M14)
TRAY_FRONT_H = 28.0     # [HOLD] front (handle + grille) height (M14)
TRAY_FRONT_D = 26.25    # [HOLD] front block depth (M14)
TRAY_RAIL_H = 20.7      # [HOLD] side rail height (M14)
TRAY_L = 180.0          # [HOLD] overall length to the rails' rear end (M19)
TRAY_DRIVE_Y = 26.25    # [HOLD] drive front face behind the tray front (M19)
TRAY_DRIVE_Z = 0.0      # [HOLD] drive bottom above the rail underside (replica: level) (M19)
TRAY_HOOK = dict(side=-1, y0=TRAY_FRONT_D + 0.75, y1=TRAY_FRONT_D + 4.75, dz0=15.0, dz1=24.0,
                 reach=0.2)     # [HOLD] latch hook when closed (M20): side -1 = it reaches into the
                                #        LEFT divider of its lane; y/dz = hook extent (tray-local);
                                #        reach = how far its tip may pass the divider's far face
HOOK_WIN = dict(y0=TRAY_FRONT_D + 0.25, y1=TRAY_FRONT_D + 10.25, dz0=13.0, dz1=26.0)   # [HOLD] window in
                                #        the hook-side divider (M20); its FRONT edge is the catch
SLIDE_CLR = (PITCH - T_DIV - TRAY_W) / 2    # 0.227 per side, tray rail to divider face (OEM-like)
SLED_X_OFF = T_DIV / 2 + SLIDE_CLR      # tray left edge from its left divider centreline

DRIVE_W, DRIVE_L, DRIVE_H = 101.85, 147.0, 26.11   # [PUB] max envelope (Seagate example)
DRIVE_INNER = 102.1                     # [DES] PT01 jig: bare-drive guide width
DRIVE_FRONT_Y = TRAY_DRIVE_Y            # chassis y of the drive front (tray front at y = 0)

ROW_BASE = [DECK_TOP + k * ROW_P for k in range(NR)]   # row 0 slides on the floor itself
ROOF_Z = ROW_BASE[-1] + ROW_P           # 96.79: underside of cage roof
DIV_HEM = 0.0                           # [DES] no hem: a hem would eat the 0.23 slide clearance
LEDGE_PROTRUDE = 2.0                    # [DES] lanced ledge tab reach into the lane (beyond the divider face);
                                        #   2.0 keeps the tab tip 0.7 inside the rail, clear of the drive (D6)
LANCE_R = T_DIV                         # [EST] inside radius of a plier-bent ledge tab; measure on T01/T02
                                        #       (FIT_TEST 3) and enter it here. The lance is drawn so the
                                        #       tab TOP lands on ROW_BASE for this radius (review V02).
LEDGE_LEN = 14.0
LEDGE_Y_RIGHT = [24, 80, 136]           # tabs bent toward +x (lane on right): under the tray's left rail; the
                                        #   front one straddles the hook window and stiffens its edge (D2)
LEDGE_Y_LEFT = [42, 100, 158]           # tabs bent toward -x (lane on left): under its right rail

# Backplane (BPN-SAS-815TQ) [EST] from Astra's scaled manual reconstruction
BP_W, BP_H, BP_T = 422.603, 29.183, 1.6
BP_X = (W - BP_W) / 2
BP_CONN_X = [64.567, 172.543, 280.610, 388.586]     # housing centres from PCB left
BP_CONN_Z = 4.469                                   # above PCB bottom
BP_LED_X = [96.303, 204.279, 312.438, 420.414]
BP_LED_Z = (13.862, 19.334)                         # fault (D5..), activity (D12..)
DRIVE_CONN_Z = 4.5      # [HOLD] SATA connector centreline above drive bottom (M05)
MATE_GAP = 8.5          # [HOLD] drive rear face to PCB front face when mated (M05)
BP_Y = DRIVE_FRONT_Y + DRIVE_L + MATE_GAP   # 181.75 PCB front face (set by MATE_GAP; not slotted)
DIV_Y0, DIV_Y1 = 0.5, BP_Y - 2.0        # divider front/rear edge (rear: 2 mm ahead of the PCB face)
BP_PAD = 2.0            # [DES] insulating pad between PCB and post
# rear-side (cable side) clear zones read off the manual's placement drawing [EST]
BP_POST_FV = [72.0, 185.0, 296.0, 374.5]   # post centres, from PCB left (front view)
DRIVE_CONN_DX = 15.3    # [HOLD] SATA plug centre right of the drive centreline, seen from the front
                        #       (M18; 15.3 is only what the scaled 815TQ implies)

# ---------------------------------------------------------------- fans / airflow
FAN = dict(size=120.0, depth=25.0, hole_pitch=105.0, hole_d=4.5, bore=116.0)  # [PUB]
FAN_X = [W / 2 - 136.0, W / 2, W / 2 + 136.0]
BP_CABLE_SPACE = 41.0   # [DES] backplane rear face to fan wall: SATA/power cable space
FAN_MB_GAP = 16.0       # [DES] fan rear face to the motherboard front edge: cable/bend space
FAN_WALL_Y = BP_Y + BP_T + BP_CABLE_SPACE   # 224.35
FAN_Z = DECK_TOP + 3.0 + FAN["size"] / 2   # fans clear the fan-wall flange screw heads

# ---------------------------------------------------------------- motherboard
MB_W, MB_D = 431.8, 426.72      # [PUB] X10DRU-X/XLL manual p.1-9
MB_REAR_GAP = 7.0               # [HOLD] PCB rear edge to inside of rear panel
# depth follows the front-to-rear stack (tray + 815TQ + cables + fans + board), whole mm
# (OEM CSE-119UTS for this board is 704.85; 692 with the printed sleds)
D = float(math.ceil(FAN_WALL_Y + T + FAN["depth"] + FAN_MB_GAP + MB_D + MB_REAR_GAP + T))   # 701
MB_X = (W - MB_W) / 2
MB_Y1 = D - T - MB_REAR_GAP
MB_Y0 = MB_Y1 - MB_D
MB_HOLES = []                   # [HOLD] (u, v) mm of each mounting-hole centre, u from the PCB LEFT edge
                                #        (seen from the front), v forward from the PCB REAR (I/O) edge.
                                #        Supermicro publishes no coordinates (M02). Once filled: the floor
                                #        gets the standoff holes cut, and print kit PT06 gets a peg per hole.


def mb_hole_xy(u: float, v: float):
    """Chassis (x, y) of a motherboard hole given in MB_HOLES coordinates."""
    return MB_X + u, MB_Y1 - v


# Board shape and parts traced from the top-view photo in the X10DRU-X/XLL manual (rev 1.2a, p.1-3),
# scaled to the published 431.8 x 426.72 outline (0.362 / 0.354 mm per pixel): +/-3-4 mm.  [EST] until
# checked on the real board with the 1:1 paper template fit-test/board_check_letter.pdf (M01, M02, M04, M11).
# u from the PCB LEFT edge (seen from the front), v forward from the REAR (I/O) edge, as MB_HOLES.
# The left edge exists only at v > 259 and the rear edge only at u 97-241: u / v are measured from
# those edge LINES extended.
MB_CUTOUTS = [                    # (u0, u1, v0, v1) inside the 431.8 x 426.72 rectangle with no PCB
    (0.0, 97.4, 0.0, 259.0),      # rear-left: the two full-height PCIe cards sit over it
    (241.0, 278.0, 0.0, 64.0),    # notch beside the I/O block
    (278.0, MB_W, 0.0, 181.5),    # rear-right: the two PSUs sit in it (PSU_CONN_V)
]
MB_HOLES_EST = [(105.0, 10.0), (235.0, 23.0), (261.0, 75.0), (212.0, 168.0), (115.0, 179.0),
                (288.0, 208.0), (76.0, 265.0), (202.0, 315.0), (143.0, 420.0), (337.0, 420.0)]
                                  # 10 of the 15 holes visible in the photo: template targets and the
                                  # standoff clash check only; never cut from these (MB_HOLES does that)
CPU_UV = [(104.0, 326.0), (298.0, 315.0)]      # [EST] CPU2 (left) / CPU1 (right) socket centres
DIMM_U = [(21.0, 50.0), (169.0, 199.0), (216.0, 246.0), (364.0, 395.0)]   # [EST] 4 slots per group
DIMM_V = (265.0, 418.0)                        # [EST] slot ends incl. latches
PSU_CONN_V = 181.5                # [EST][HOLD M11] PCB edge at the two PSU card-edge connectors (their open face)
PSU_CONN_U = [(283.0, 352.0), (361.0, 430.0)]  # [EST] PSU2 / PSU1 connector bodies
PSU_CONN_DV, PSU_CONN_H = 22.5, 12.0           # [EST] connector body depth (v) and height above the PCB
STANDOFF = 8.0                  # [DES] M3 x 8 F-F standoff on the flat floor, M3 wafer screw from below (<= 1 mm)
PCB_T = 2.0                     # [HOLD] measure (M03)
IHS_ABOVE_PCB = 8.0             # [HOLD] measure (M04)
PCB_Z = DECK_TOP + STANDOFF
COOLER = dict(w=95.0, d=95.0, h=110.0)          # [PUB] NH-D9DX i4 3U
COOLER_XY = [(MB_X + u, MB_Y1 - v) for (u, v) in CPU_UV]   # [EST] socket centres from the photo (M04);
                                                #   the coolers are symmetric, so cooler centre = socket centre
COOLER_TOP = PCB_Z + PCB_T + IHS_ABOVE_PCB + COOLER["h"]

# ---------------------------------------------------------------- lid support bridges
BRIDGE_Y = [MB_Y1 - v for v in (409.2, 255.0, 144.2)]   # [DES] front faces, v from the PCB rear edge; outside
                                                         #   the coolers (M04).  Bridge 2 moved 279.2 -> 255 so it
                                                         #   clears the real CPU1 cooler and its exhaust (B2, T9)
TOP_RAIL_Z0 = LID_IN - A        # 111.51 bottom of top side rails

# ---------------------------------------------------------------- PSU / rear
PSU = dict(w=73.5, h=40.0, l=203.0)   # [PUB] PWS-751P-1R
PSU_SEAT_GAP = 1.0                # [HOLD M11] PSU body front face to the connector face when seated
PSU_Y0 = MB_Y1 - PSU_CONN_V + PSU_SEAT_GAP   # chassis y of a seated PSU's front face: set by the board, not D
PSU_BAY_Y0 = MB_Y1 - PSU_CONN_V + 1.0        # PSU-bay walls, skids and cage stop 1 mm behind the PCB edge
PSU_REAR_PROUD = PSU_Y0 + PSU["l"] - D       # how far a seated PSU stands out of the rear panel (handle end)
REAR_DX = -1.0                  # R1 was laid out in a 445 panel; ours is 443 (centred OEM band)
REAR_DZ = PCB_Z - 9.42          # rear ports keep their Rev C relation to the BOARD (was 9.354 / -0.066)
PSU_SKID_GAP = 0.15             # [DES] skid top below the PSU underside. The skids are printed (Rev C.2): one
                                #       PETG strip per PSU side, so the height is a slicer number, not a
                                #       count of 0.8 mm sheet layers; reprint to suit once B6/M11 are measured
PSU_SKID_PEG = (3.0, 0.6)       # [DES] locating peg under each skid end: d, length (< T: nothing below the floor)


def rear_to_front(x_rear: float, w: float = 0.0) -> float:
    """Convert an R1 rear-view x (left edge of a feature, 445 panel) to Rev C front-view x."""
    return W - (x_rear + REAR_DX) - w


# ---------------------------------------------------------------- front control panel
BAND_Z0 = ROOF_Z + T            # front band (intake + controls) bottom
BAND_Z1 = LID_IN - AT          # band face top = underside of the A01 rail flange (lid front flange covers to H)
CP_X1 = W - 8.0                 # right end of the control cluster
# Control panel items (front view, x centre measured from W, z centre): [DES]
CONTROLS = [
    # id, kind, dx (centre measured from the right outside skin), z centre, size
    ("USB_A_2", "usb", 16.0, 115.5, (14.0, 6.5)),      # front USB3/4 header (2x5, USB2 pinout)
    ("USB_A_1", "usb", 33.0, 115.5, (14.0, 6.5)),
    ("PWR_SW", "button", 55.0, 116.2, 12.2),        # 12 mm momentary, metal
    ("RST_SW", "button", 72.0, 116.2, 7.2),         # 7 mm momentary, recessed
    ("UID_SW", "button", 85.0, 116.2, 7.2),         # 7 mm momentary (JF1 UID)
    ("LED_PWR", "led", 98.0, 120.5, 5.0),           # 3 mm LED in panel clip
    ("LED_HDD", "led", 98.0, 112.0, 5.0),
    ("LED_NIC1", "led", 107.0, 120.5, 5.0),
    ("LED_NIC2", "led", 107.0, 112.0, 5.0),
    ("LED_INFO", "led", 116.0, 120.5, 5.0),         # OH / fan fail / PWR fail (JF1)
    ("LED_UID", "led", 116.0, 112.0, 5.0),          # blue UID LED (JF1)
]
CP_BRACKET_LEN = 122.0
SKIN_POST_Z0 = 12.5          # posts on the skin start above the 12 mm floor-pan flange

# ---------------------------------------------------------------- rack ears
EIA_HOLE_HALF = 465.1 / 2       # [PUB] EIA-310 hole spacing / 2
RACK_OPENING = 450.0            # [PUB] EIA-310 minimum clear width between the rack rails
RACK_RAIL_CLR = 0.0             # [DES] clearance a side to the rails. 0: no rack (user, 2026-12-08), so the ears
                                #       only have to fit the bare EIA opening; use 1.0 if it ever goes in a rack
EAR_BOLT_M = 4                  # [DES] metric size of the 2 ear screws into the tapped A01 rail (was 5: one
                                #       more tap; the ear carries nothing without a rack)
EAR_SLOT = (10.0, 6.6)          # [DES] rack-screw slot in the ear face: width across (x), height (z)
EAR_EDGE_MIN = 1.5              # [DES] least web from the slot to the free edge of the ear face leg
EAR_U0 = (H + HEAD_ABOVE_LID - HEAD_BELOW_FLOOR - U3) / 2   # rack-unit bottom in chassis z (-1.0)
EAR_HOLE_Z = [EAR_U0 + z for z in (22.225, 66.675, 111.125)]   # [PUB] middle hole of each U
EAR_BOLT_Z = (LID_IN - A + 4.0, LID_IN - AT - 3.5)             # M4 flat head into the tapped A01 web (was M5:
                                                               # Rev C.2 needs only M3 and M4 taps)
EAR_LOW_Z = (20.0, 55.0, 90.0)  # [DES] M4 flat head through ear + skin, low nut inside (review V06)
# ---- fabrication effort (Rev C.2, user 2026-12-09: 'verify everything is very easy to fabricate') ----
FAB_MAX_TAP_SIZES = 2           # [DES] M3 + M4 taps only
FAB_MAX_TAPPED_HOLES = 62       # [DES] hand-tapped holes in the angle (regression limit: do not add more)
FAB_MAX_HW_TYPES = 15           # [DES] distinct screw / nut / washer / standoff items to buy (screw version;
                                #       20 before Rev C.2, 16 before Rev C.3 retired the M3x6 button)
FAB_MAX_SCREWS = 155            # [DES] screws in the screw version (user prefers few; 163 before Rev C.2)
FAB_PRINT_BED = 250.0           # [DES] largest printed footprint (user's printer: 256 mm)
# ---- printed parts and materials (Rev C.3, user 2026-12-09: 'potential use for glass filled petg?') ----
# Glass-filled PETG creeps less and holds size better, but it needs a hardened nozzle and is less tough.
# Use it where a screw clamps the plastic, so creep would loosen the joint. Frame, posts, rails,
# stiffeners and dividers stay metal: GF-PETG is about 1/15 as stiff as aluminium and is not a chassis bond.
# ---- build variants (Rev C.4, user 2026-12-09: 'keep multiple build options open; in one variant do everything
# that can be printed as printed, if it will make assembly easier') ----
#   metal   (default) the sheet-and-angle chassis; outputs in revC/
#   printed the same chassis, but the PSU bay (S13 + S18 + S14 + four P05 skids) is ONE printed P07 cage and the
#           control bracket (A10) is a printed P08 with the LEDs pressed into it; every print in PA612-CF.
#           Outputs in revC/variants/printed/.  python build_all.py --variant printed
# The shell, floor, lid, angle frame, dividers, fan wall and backplane clips stay metal in both: they are
# larger than the 256 mm bed, carry the drives, bond the chassis to earth, or sit in a 2.8 mm gap.
VARIANTS = ("metal", "printed")
VARIANT = os.environ.get("REVC_VARIANT", "metal")
assert VARIANT in VARIANTS, f"REVC_VARIANT must be one of {VARIANTS}"
# [DES] by part prefix. P09 (NVMe clamp-duct, Rev C.5) is PA612-CF in both builds: it sits in the card exhaust,
# too hot for PETG-GF / PETG. Keep the dict on one line: test_build_all.py overrides it line by line.
PRINT_MATERIAL = {"P05": "PETG", "P06": "PETG-GF", "P07": "PA612-CF", "P08": "PA612-CF", "P09": "PA612-CF"}
if VARIANT == "printed":
    PRINT_MATERIAL["P06"] = "PA612-CF"   # one filament for every print of the variant
PRINT_FALLBACK = {"PETG-GF": "PETG"}     # [DES] a part may be printed in this instead (heat margin checked for both)
PRINT_HDT = {"PETG": 68.0, "PETG-GF": 74.0, "PA612-CF": 114.0}   # [EST] heat deflection, typical datasheets
                                # (PA612-CF: Polymaker PolyMide TDS, 1.8 MPa, not annealed; ELEGOO quotes 182 annealed)
PRINT_SERVICE_C = {"P05": 55.0, "P06": 55.0, "P07": 60.0, "P08": 40.0, "P09": 70.0}   # [EST] hottest surface touched at full
                                                     #       load: PSU case (the cage wraps it: +5), intake air,
                                                     #       PCIe exhaust at the rear panel; P09: 22 W NVMe card
                                                     #       exhaust (55 C inlet + about 13 K across the card)
PRINT_HEAT_MARGIN = 10.0        # [DES] HDT minus service temperature, for the fallback material too
CARD_CLAMP = dict(w=11.0, depth=6.0, web=2.0, end=4.0, floor_clr=0.2)   # [DES] P06 printed PCIe clamp bar
                                # (was the S16 folded U-channel): width, depth off the panel, web under the nut
                                # pocket, hole to bar end (less at the bottom, clear of the floor by floor_clr). M3x8 button from outside, nyloc captive in a hex pocket.
CLAMP_LP_LIFT = 1.5             # [DES] S06 lifts the clamp_LP_23 hole: 2 mm web to the COM window
NYLOC3_AF, NYLOC3_H = 5.5, 4.0  # [PUB] M3 nyloc (DIN 985) across flats, height
# ---- Intel NVMe add-in card in the low-profile slot (Rev C.5, user 2026-12-16: "I can put the 1.2 TB Intel card
# into a riser") ----
# The card: Intel SSD 750 Series 1.2 TB add-in card, SSDPEDMW012T4 (identified live on the X10, 2026-12-16: it
# enumerates at 82:00.0, link x4, behind a CPU2 root port). PCIe 3.0 x4, half height, half length (HHHL), single
# slot, full-cover passive heatsink. It goes in the low-profile x8 slot of the RSC-R1UW-E8R riser (the SYS-1028UX-
# CR-LL1 HBA sits in its own "SAS3 integrated" slot, so the LP slot is free; Supermicro QRG-1702 lists that slot as
# PCI-E 3.0 x8 from CPU2, which matches bus 82). On the 1U riser the card lies FLAT: its
# height runs along x (the LP window is exactly its 68.9 height) and its length runs forward from the rear panel.
NVME_CARD = dict(h=68.90, l=167.65, pcb=1.57, top=14.47, bot=2.67, hs_h=56.15, finger=8.25,
                 power_w=22.0, mass_g=195.0, lfm=300.0)
                                # [PUB] Intel SSD 750 product spec 332059-001, fig. 3-2 (the same drawing as the DC
                                #       P3700 spec 330566 fig. 3-2): height incl. the edge fingers, length from the
                                #       bracket, PCB, component envelope on the heatsink / back side (CEM), heatsink
                                #       height (from the top edge), finger depth; table 7: 22 W active write (1.2 TB);
                                #       up to 195 g; 0-55 C ambient "with certain airflow conditions".
                                # [EST] lfm: the 750 spec gives no airflow figure; 300 LFM at 55 C is the DC P3700's
                                #       (330566), the same board and heatsink at up to 25 W
NVME_HS_UP = True               # [HOLD M22] heatsink side faces up (+z) on the RSC-R1UW-E8R. The overall envelope
                                #       is the same either way (the bracket centres it in the window); only the PCB
                                #       moves, so the checks hold for both
NVME_LP_BRACKET = dict(L=79.20, w=18.42, foot_dx=8.9)
                                # [PUB] CEM low-profile bracket length and width; [EST] foot_dx: how far its screw foot
                                #       reaches past the card's top edge (FH: 120.02 - 111.15), M22
RISER_LP = dict(t=11.5, y0=110.0, z1=NVME_CARD["bot"] + NVME_CARD["pcb"] + NVME_CARD["top"])
                                # [HOLD M09] RSC-R1UW-E8R envelope: PCB + x8 connector left of the card's finger edge
                                #       (t, along x), from the rear PCB edge forward y0, top at the card envelope's top
NVME_DUCT = dict(wall=1.6, roof=2.0, clr=1.0, chimney_z=65.0, chimney_d=6.0, mouth=0.0)
                                # [DES] P09 hood over the card, one print with the LP clamp bar: wall and roof
                                #       thickness, clearance to the card envelope, chimney (the roof rises at 45 deg
                                #       near the panel to take in the two vent rows above the LP window; chimney_z is
                                #       the underside of its top, chimney_d its depth at full height), mouth: how far
                                #       the hood runs ahead of the card's front end
NVME_BRACKET_OPEN = 0.40        # [EST] open fraction of Intel's perforated bracket (hex vents, fig. 3-2); M22
CHASSIS_CFM = (32.0, 59.0)      # [EST] chassis airflow, thermal review T1: 3 x NF-A12x25 at 100 % / NF-F12 iPPC-3000
PRINT_POCKET_CLR = 0.3          # [DES] hex pocket across flats over the nut (press the nut in)
# ---- printed-variant parts (Rev C.4) ----
PSU_CAGE = dict(top=2.0, side=1.2, div=2.2, guide=1.6, clr=0.4, web=1.2, skin_gap=0.1, block_z0=20.0, screw_dy=(45.0, 150.0))
                                # [DES] P07 one-piece PSU cage: top plate, left wall, divider and right guide
                                # thicknesses; PSU side clearance; web from the skin to the nut slot; gap to the
                                # skin; the screw block (above the J01 floor-flange nuts) starts at block_z0; M3
                                # screws through the right skin at these distances from the bay front
M3_NUT_AF, M3_NUT_H = 5.5, 2.4  # [PUB] plain M3 hex nut (ISO 4032)
LED_BORE = 3.1                  # [DES] P08: a 3 mm LED pressed in from behind until its 3.8 mm collar stops (no clip)
CP_PRINT = dict(plate=AT, flange=3.0, rib=3.0)   # [DES] P08 printed control bracket: plate behind the band (same
                                # thickness as the A10 angle, so the switch bushings are unchanged), bottom flange, end ribs
# ---- tab-and-slot fit (review V03) ---------------------------------------------------------
TAB_SLOT_W = WJ_MIN_HOLE + 0.1  # slot width across the tab: the jet will not pierce narrower
TAB_SLOT_END = 0.40             # [DES] clearance per end of a slot, along the tab
TAB_SLOT_SNUG = 0.10            # [DES] clearance on the BEARING face; slots alternate which face of
                                #       the tab bears, so a part is held to +/-(SNUG + part tol)


# ---------------------------------------------------------------- rows/backplane derived
BP_FLOOR_TAPE = 0.1    # [DES] Kapton under the bottom 815TQ when it stands on the floor


def bp_z0_design(row: int) -> float:
    """PCB bottom edge for a row, from the drive bottom + connector offsets."""
    return ROW_BASE[row] + TRAY_DRIVE_Z + DRIVE_CONN_Z - BP_CONN_Z


# With the tray's drive bottom level with its rails (TRAY_DRIVE_Z = 0) the bottom board's edge is
# only ~0.03 above the floor: no room for an S15b seat under it, so it stands on the floor on tape.
BP0_ON_FLOOR = bp_z0_design(0) - DECK_TOP < T + 0.3


def bp_z0(row: int) -> float:
    """PCB bottom edge for a row as built (row 0 on the floor when BP0_ON_FLOOR)."""
    if row == 0 and BP0_ON_FLOOR:
        return DECK_TOP + BP_FLOOR_TAPE
    return bp_z0_design(row)


def lane_x(lane: int) -> float:
    """Tray-left-edge x in chassis coordinates for a lane."""
    return DIV_X[lane] + SLED_X_OFF
# ---- fit-test block (review S02) -----------------------------------------------------------
# Pin each gauge's block size here once its RUN 1 has been cut: the build then refuses to change
# it, so RUN 2 stays nested against the real keep-out.  Empty = recompute the smallest block.
FIT_BLOCK_PIN = {"1/32 in": (570.0, 164.0), "1/64 in": (450.0, 51.0)}
