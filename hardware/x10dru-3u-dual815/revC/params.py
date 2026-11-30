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

# ---------------------------------------------------------------- stock
T = 0.79375             # [DES] SHELL sheet: 1/32 in steel (22 ga = 0.76 also fine; measure, M13)
T_DIV = T               # [DES] bay dividers: same 1/32 gauge (one stock, one bend calibration).
                        #       Set to 0.396875 to go back to 1/64 dividers.


def gauge_name(t):
    return {0.79375: "1/32 in", 0.396875: "1/64 in"}.get(round(t, 6), f"{t:.3f} mm")


GAUGE = {T: gauge_name(T), T_DIV: gauge_name(T_DIV)}
HOLE_D = 3.4            # [DES] universal fastener hole: 1/8 in blind rivet OR M3 screw
HEAD_BELOW_FLOOR = 1.0  # [DES] max head height under the floor (domed rivet / M3 wafer head)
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
NEST_GAP = NEST_GAP_MIN
BEND_TOL = 0.4                  # [EST] +/- bend-line position of a perforated fold
SLOT_FLOAT = 2 * BEND_TOL       # [DES] flange holes are slotted this much along the bend normal;
                                #       the mating flat hole is round and locates the joint
RELIEF_W = 1.5                  # [DES] bend-relief notch width (>= kerf, >= t, >= WJ_MIN_HOLE)
# ---- perforated fold lines (user decision: no brake) -----------------------------------------
# Every panel bend >= PERF_MIN_LEN gets a row of slots on its centre line, cut by the waterjet,
# so it folds by hand exactly on the line (angle clamp + block, or a hand seamer).
PERF_W = 1.5                    # [DES] slot width across the bend (>= WJ_MIN_HOLE)
PERF_L = 6.0                    # [DES] slot length along the bend
PERF_BRIDGE = 4.0               # [DES] metal left between slots: 60 % of the line removed
PERF_END = 3.0                  # [DES] solid metal kept at each end of a bend
PERF_MIN_LEN = 25.0             # [DES] shorter bends (small parts) are folded in a vise
TAB_W = 10.0                    # [DES] locating tab width (dividers, fan wall, PSU divider)
TOP_RAIL_Y1 = 160.0     # [DES] top side rails stop here: the motherboard (431.8) and backplanes
                        #       must drop in past the skins, and full rails leave only 404 mm
SKIN_LIP = 4.0          # [DES] inward top lip on the skins = lid seat behind the rails (< 5.6 board gap)
A = 19.05               # [DES] 3/4 in angle leg
AT = 3.175              # [DES] 1/8 in angle wall
SHEET_STOCK = (609.6, 1219.2)   # [DES] nominal 24 x 48 in sheet, verify on purchase
ANGLE_STOCK_LEN = 2438.4        # [DES] 8 ft angle lengths
KERF = 3.0                      # [DES] saw kerf allowance

# Bend allowance for the perforated folds: inside radius ~= t, K = 0.44 (calibrate with the
# fit-test coupons, one per gauge)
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
D = 692.0               # [DES] (OEM CSE-119UTS is 704.85); set by bay+fan+board stack
H = 132.0               # [DES] 3U = 133.35; 1.35 mm rack clearance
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
SLIDE_CLR = 0.30        # [DES] per side, sled wall to divider face (1/32 dividers)
SW = PITCH - T_DIV - 2 * SLIDE_CLR      # sled width 106.556
SLED_X_OFF = T_DIV / 2 + SLIDE_CLR      # sled left edge from its left divider centreline
BEZEL_CLR = 0.45        # [DES] extra per-side clearance at the bezel (divider hem)
BEZEL_W = SW - 2 * BEZEL_CLR

DRIVE_W, DRIVE_L, DRIVE_H = 101.85, 147.0, 26.11   # [PUB] max envelope (Seagate example)
DRIVE_SIDE_HOLES_Y = (28.5, 130.1)      # [PUB] SFF-8301 side holes from drive front
DRIVE_SIDE_HOLE_Z = 6.35                # [PUB] above drive bottom
DRIVE_INNER = 102.1                     # [DES] sled pocket width
WALL_T = (SW - DRIVE_INNER) / 2         # 2.228 sled wall

SLED_FLOOR = 1.2        # [DES] bottom cross-rib thickness under the drive
SLED_WALL_H = 30.1      # [DES] wall top (fibre spine sits on the right wall)
BEZEL_H = ROW_P - 1.0   # 31.0: 1 mm gap between bezels
BEZEL_D = 9.0           # [DES] bezel depth (y)
DRIVE_FRONT_Y = 10.0    # [DES] drive front face, sled-local y
SLED_LEN = 163.0        # [DES] incl. rear light-pickup block

ROW_BASE = [DECK_TOP + k * ROW_P for k in range(NR)]   # row 0 slides on the floor itself
ROOF_Z = ROW_BASE[-1] + BEZEL_H + 1.0   # 96.79: underside of cage roof
DIV_Y0, DIV_Y1 = 0.5, 163.5             # divider front/rear edge (rear: 2 mm ahead of the PCB face)
DIV_HEM = 0.0                           # [DES] no hem: a hem would eat the 0.30 slide clearance
LEDGE_PROTRUDE = 2.2                    # [DES] lanced ledge tab width into lane
LEDGE_LEN = 14.0
LEDGE_Y_RIGHT = [16, 74, 128]           # tabs bent toward +x (lane on right)
LEDGE_Y_LEFT = [34, 92, 146]            # tabs bent toward -x (lane on left)
HOOK_WIN = dict(y0=2.5, y1=5.5, dz0=3.2, dz1=12.2)    # [DES] cam window (handle-bar height), 2.0 mm ligament ahead

# Backplane (BPN-SAS-815TQ) [EST] from Astra's scaled manual reconstruction
BP_W, BP_H, BP_T = 422.603, 29.183, 1.6
BP_X = (W - BP_W) / 2
BP_CONN_X = [64.567, 172.543, 280.610, 388.586]     # housing centres from PCB left
BP_CONN_Z = 4.469                                   # above PCB bottom
BP_LED_X = [96.303, 204.279, 312.438, 420.414]
BP_LED_Z = (13.862, 19.334)                         # fault (D5..), activity (D12..)
DRIVE_CONN_Z = 4.5      # [HOLD] SATA connector centreline above drive bottom (M05)
MATE_GAP = 8.5          # [HOLD] drive rear face to PCB front face when mated (M05)
BP_Y = DRIVE_FRONT_Y + DRIVE_L + MATE_GAP   # 165.5 PCB front face (not slotted in y; only the clip slot, +/-1.3 in z)
BP_PAD = 2.0            # [DES] insulating pad between PCB and post
# rear-side (cable side) clear zones read off the manual's placement drawing [EST]
BP_POST_FV = [72.0, 185.0, 296.0, 374.5]   # post centres, from PCB left (front view)

# ---------------------------------------------------------------- fans / airflow
FAN = dict(size=120.0, depth=25.0, hole_pitch=105.0, hole_d=4.5, bore=116.0)  # [PUB]
FAN_X = [W / 2 - 136.0, W / 2, W / 2 + 136.0]
FAN_WALL_Y = 212.0
FAN_Z = DECK_TOP + 3.0 + FAN["size"] / 2   # fans clear the fan-wall flange screw heads

# ---------------------------------------------------------------- motherboard
MB_W, MB_D = 431.8, 426.72      # [PUB] X10DRU-X/XLL manual p.1-9
MB_REAR_GAP = 7.0               # [HOLD] PCB rear edge to inside of rear panel
MB_X = (W - MB_W) / 2
MB_Y1 = D - T - MB_REAR_GAP
MB_Y0 = MB_Y1 - MB_D
STANDOFF = 8.0                  # [DES] M3 x 8 F-F standoff on the flat floor, M3 wafer screw from below (<= 1 mm)
PCB_T = 2.0                     # [HOLD] measure (M03)
IHS_ABOVE_PCB = 8.0             # [HOLD] measure (M04)
PCB_Z = DECK_TOP + STANDOFF
COOLER = dict(w=95.0, d=95.0, h=110.0)          # [PUB] NH-D9DX i4 3U
COOLER_XY = [(157.0, 350.0), (299.0, 350.0)]    # [HOLD] x scaled from the OEM top photo; y kept
                                                #        ahead of the 266.7 mm FH cards (M04)
COOLER_TOP = PCB_Z + PCB_T + IHS_ABOVE_PCB + COOLER["h"]

# ---------------------------------------------------------------- lid support bridges
BRIDGE_Y = [275.0, 405.0, 540.0]   # [DES] front faces; outside cooler footprints (M04)
TOP_RAIL_Z0 = LID_IN - A        # 112.55 bottom of top side rails

# ---------------------------------------------------------------- PSU / rear
PSU = dict(w=73.5, h=40.0, l=203.0)   # [PUB] PWS-751P-1R
REAR_DX = -1.0                  # R1 was laid out in a 445 panel; ours is 443 (centred OEM band)
REAR_DZ = PCB_Z - 9.42          # rear ports keep their Rev C relation to the BOARD (was 9.354 / -0.066)
PSU_SKID_LAYERS = 4             # [DES] PSUs ride on stacked 1/32 strips (no formed rails)


def rear_to_front(x_rear: float, w: float = 0.0) -> float:
    """Convert an R1 rear-view x (left edge of a feature, 445 panel) to Rev C front-view x."""
    return W - (x_rear + REAR_DX) - w


# ---------------------------------------------------------------- front control panel
BAND_Z0 = ROOF_Z + T            # front band (intake + controls) bottom
BAND_Z1 = 128.0                 # band face top (lid front flange covers to 132)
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
EAR_HOLE_Z = [22.225 - 0.675, 66.675 - 0.675, 111.125 - 0.675]   # centred 3U, 132 body

# ---------------------------------------------------------------- printed sled
GRILLE_COLS, GRILLE_ROWS = 5, 3         # [DES] user choice: 5 wide x 3 tall, in the FIXED bezel
GRILLE_SLOT = (13.0, 3.4)               #       above the handle bar (OEM arrangement).
GRILLE_PITCH = (15.0, 4.6)              #       GRILLE_ROWS = 4 gives 2.4 mm slots (0.8 mm ribs)
FIBRE_D = 1.0                           # [DES] 1.0 mm PMMA end-glow fibre, x2 per sled
SIDE_SCREW = "6-32 x 3/16 in 82 deg flat head"   # [PUB] check drive penetration <= 3.56

# ---------------------------------------------------------------- rows/backplane derived
def bp_z0(row: int) -> float:
    """PCB bottom edge for a row, from drive bottom + connector offsets."""
    drive_bottom = ROW_BASE[row] + SLED_FLOOR
    return drive_bottom + DRIVE_CONN_Z - BP_CONN_Z


def lane_x(lane: int) -> float:
    """Sled-left-edge x in chassis coordinates for a lane."""
    return DIV_X[lane] + SLED_X_OFF
