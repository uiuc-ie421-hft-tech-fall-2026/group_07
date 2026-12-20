"""1:1 paper board check for the X10DRU-XLL: print it, tape the pages together, lay the REAL board on
it and see whether the chassis numbers fit the board BEFORE anything is cut or printed.

Everything is drawn in board coordinates (u from the PCB left edge seen from the front, v forward
from the rear I/O edge; params.MB_HOLES convention), top view, I/O edge at the top of the sheet:

  black      board outline as modelled (431.8 x 426.72 [PUB] with the three cut-outs [EST])
  purple     mounting holes: dashed = photo estimate MB_HOLES_EST (+/-4), solid = measured MB_HOLES
  blue       CPU socket centres + the 95 x 95 cooler footprints
  green      DIMM slot groups
  orange     PSU card-edge connectors; grey dashed = the seated PSU bodies (they stand out of the rear)
  magenta    lid stiffener A02 bands (nothing under them may be taller than the cooler-to-lid margin)
  red        chassis limits: skin inner faces, skin lips the board drops past, rear panel, fan faces
  grey grid  1 mm ticks on the 10 mm lines, labelled every 50 mm: read real positions off it

Writes fit-test/board_check_letter.pdf (US letter, print at 100 %) and fit-test/drawings/board_check_overview.png.
Run on its own (python board_check.py) or through build_all.py.
"""
from __future__ import annotations
import math
import os
import zlib

from params import *            # noqa: F401,F403


HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "fit-test")
PAGE_W, PAGE_H = 215.9, 279.4   # US letter, mm
MARGIN = 9.0                    # unprintable border allowance
HEAD = 16.0                     # title strip at the top of each page
OVERLAP = 12.0                  # drawing repeated on both neighbouring pages
MM2PT = 72.0 / 25.4

K, RED, GREEN, BLUE, PURPLE, ORANGE, GREY, MAG, LGREY = ((0, 0, 0), (0.85, 0, 0), (0, 0.55, 0.1), (0, 0.3, 0.85),
                                                        (0.5, 0, 0.7), (0.95, 0.5, 0), (0.45, 0.45, 0.45),
                                                        (0.85, 0, 0.55), (0.78, 0.78, 0.78))

# ------------------------------------------------------------------ what to draw (board u, v)
U_MIN, U_MAX = -14.0, MB_W + 14.0
V_FAN = MB_Y1 - (FAN_WALL_Y + T + FAN["depth"])          # fan rear face
V_MIN, V_MAX = -24.0, V_FAN + 8.0


def outline():
    """Board outline polygon (u, v) walking the cut-outs (MB_CUTOUTS, all touching the rear edge)."""
    (a0, a1, _, av), (n0, n1, _, nv), (p0, _, _, pv) = sorted(MB_CUTOUTS)
    return [(0, MB_D), (0, av), (a1, av), (a1, 0), (n0, 0), (n0, nv), (n1, nv), (n1, pv) if n1 == p0 else (p0, nv),
            (MB_W, pv), (MB_W, MB_D)]


def elements():
    """List of (kind, args, rgb, width, dash, label) in board mm."""
    E = []
    L = lambda pts, rgb, w=0.3, dash=None, close=False: E.append(("poly", (pts, close), rgb, w, dash))
    C = lambda u, v, r, rgb, w=0.3, dash=None: E.append(("circle", (u, v, r), rgb, w, dash))
    X = lambda u, v, s, rgb, w=0.25: (L([(u - s, v), (u + s, v)], rgb, w), L([(u, v - s), (u, v + s)], rgb, w))
    Tt = lambda u, v, size, s, rgb=K: E.append(("text", (u, v, size, s), rgb, 0, None))
    R = lambda u0, v0, u1, v1, rgb, w=0.3, dash=None: L([(u0, v0), (u1, v0), (u1, v1), (u0, v1)], rgb, w, dash, True)

    # grid: 10 mm lines, 1 mm ticks along them, labels every 50
    for u in range(int(math.ceil(U_MIN / 10)) * 10, int(U_MAX) + 1, 10):
        L([(u, V_MIN), (u, V_MAX)], LGREY if u % 50 else GREY, 0.12 if u % 50 else 0.2)
    for v in range(int(math.ceil(V_MIN / 10)) * 10, int(V_MAX) + 1, 10):
        L([(U_MIN, v), (U_MAX, v)], LGREY if v % 50 else GREY, 0.12 if v % 50 else 0.2)
    for u in range(0, int(MB_W) + 1, 50):
        for v in range(0, int(V_MAX), 50):
            Tt(u + 0.8, v - 0.8, 2.2, f"u{u} v{v}", GREY)
    for u in range(0, int(U_MAX) + 1, 50):                          # 1 mm ticks on every 50 mm line
        for v10 in range(int(V_MIN), int(V_MAX)):
            L([(u - 0.8, v10), (u + 0.8, v10)], GREY, 0.08)
    for v in range(0, int(V_MAX) + 1, 50):
        for u1 in range(int(U_MIN), int(U_MAX)):
            L([(u1, v - 0.8), (u1, v + 0.8)], GREY, 0.08)

    # chassis limits (red)
    for u, lab in ((T - MB_X, "skin inner face"), (W - T - MB_X, "skin inner face")):
        L([(u, V_MIN), (u, V_MAX)], RED, 0.35)
    for u in (T + SKIN_LIP - MB_X, W - T - SKIN_LIP - MB_X):
        L([(u, V_MIN), (u, V_MAX)], RED, 0.25, (2.0, 1.5))
    Tt(T + SKIN_LIP - MB_X + 0.8, V_MAX - 3, 2.4, f"skin lip edge: board drops past ({MB_X - T - SKIN_LIP:.1f} a side)", RED)
    L([(U_MIN, -MB_REAR_GAP), (U_MAX, -MB_REAR_GAP)], RED, 0.35)
    Tt(110, -MB_REAR_GAP - 1.5, 2.6, f"rear panel inside face (v = -{MB_REAR_GAP:g}): the ports reach it", RED)
    L([(U_MIN, V_FAN), (U_MAX, V_FAN)], RED, 0.35)
    Tt(110, V_FAN + 3.5, 2.6, f"fan rear faces (v {V_FAN:.1f}): {V_FAN - MB_D:.1f} mm of cable space in front of the board", RED)

    # board outline (black) + cut-out notes
    L(outline(), K, 0.6, None, True)
    Tt(8, 120, 3.0, "NO PCB here (cut-out): FH cards above", GREY)
    Tt(330, 90, 3.0, "NO PCB: PSU bays", GREY)

    # lid stiffener bands (magenta), coolers (blue), DIMMs (green)
    for i, by in enumerate(BRIDGE_Y):
        v1 = MB_Y1 - by
        v0 = v1 - A
        for v in (v0, v1):
            L([(U_MIN + 6, v), (U_MAX - 6, v)], MAG, 0.3, (3.0, 2.0))
        Tt(U_MAX - 80, v0 + 3.5, 2.4, f"lid stiffener A02_{i + 1} (z {LID_IN - A:.1f} up)", MAG)
    for i, (u, v) in enumerate(CPU_UV):
        X(u, v, 8.0, BLUE, 0.35)
        C(u, v, 2.0, BLUE)
        R(u - COOLER["w"] / 2, v - COOLER["d"] / 2, u + COOLER["w"] / 2, v + COOLER["d"] / 2, BLUE, 0.35, (3.0, 1.5))
        Tt(u - 30, v - COOLER["d"] / 2 + 4, 2.6, f"CPU{2 - i} socket centre ({u:g}, {v:g}) est; cooler 95 x 95", BLUE)
    for (u0, u1) in DIMM_U:
        R(u0, DIMM_V[0], u1, DIMM_V[1], GREEN, 0.3)
        Tt(u0 + 0.5, DIMM_V[0] + 4, 2.2, "DIMMs", GREEN)

    # PSU connectors (orange) and seated PSU bodies (grey dashed)
    for k, (u0, u1) in enumerate(PSU_CONN_U):
        R(u0, PSU_CONN_V, u1, PSU_CONN_V + PSU_CONN_DV, ORANGE, 0.4)
        Tt(u0 + 1, PSU_CONN_V + 5, 2.4, f"PSU{2 - k} connector, open face v {PSU_CONN_V:g}", ORANGE)
    for xr in (7.746, 84.221):
        x0 = rear_to_front(xr, 74.5) + 0.5 - MB_X
        vf = MB_Y1 - PSU_Y0
        R(x0, vf - PSU["l"], x0 + PSU["w"], vf, GREY, 0.3, (2.5, 1.5))
    Tt(285, -MB_REAR_GAP - 10, 2.4, f"seated PSUs stand {PSU_REAR_PROUD:.1f} mm out of the rear panel", GREY)
    # PCIe card fronts over the rear-left cut-out
    card_v = MB_Y1 - (D - T - 266.7)
    L([(U_MIN + 4, card_v), (110, card_v)], GREY, 0.3, (2.0, 1.5))
    Tt(2, card_v + 3.5, 2.4, f"full-height card front edge (v {card_v:.1f})", GREY)

    # holes (purple): estimates dashed with a 6.35 standoff ring, measured solid
    for k, (u, v) in enumerate(MB_HOLES_EST):
        C(u, v, 3.175, PURPLE, 0.3, (1.0, 0.8))
        C(u, v, 6.0, PURPLE, 0.15, (1.0, 0.8))
        X(u, v, 2.0, PURPLE, 0.15)
        Tt(u + 4.0, v - 4.0, 2.6, f"H{k + 1} ({u:g}, {v:g}) est", PURPLE)
    for k, (u, v) in enumerate(MB_HOLES):
        C(u, v, 1.6, PURPLE, 0.35)
        X(u, v, 4.0, PURPLE, 0.25)
        Tt(u + 4.0, v + 5.0, 2.4, f"M{k + 1} measured", PURPLE)
    return E


# ------------------------------------------------------------------ PDF backend
class Page:
    def __init__(self):
        self.ops = []

    def _p(self, x, y):
        return f"{x * MM2PT:.3f} {(PAGE_H - y) * MM2PT:.3f}"

    def _pen(self, rgb, w, dash):
        return (f"{rgb[0]} {rgb[1]} {rgb[2]} RG {w * MM2PT:.3f} w " +
                (f"[{dash[0] * MM2PT:.2f} {dash[1] * MM2PT:.2f}] 0 d " if dash else "[] 0 d "))

    def poly(self, pts, rgb=K, w=0.25, dash=None, close=False):
        self.ops.append(self._pen(rgb, w, dash) + f"{self._p(*pts[0])} m " +
                        " ".join(f"{self._p(*p)} l" for p in pts[1:]) + (" h S" if close else " S"))

    def circle(self, cx, cy, r, rgb=K, w=0.25, dash=None):
        k = 0.5523 * r
        segs = [((cx + r, cy), (cx + r, cy - k), (cx + k, cy - r), (cx, cy - r)),
                ((cx, cy - r), (cx - k, cy - r), (cx - r, cy - k), (cx - r, cy)),
                ((cx - r, cy), (cx - r, cy + k), (cx - k, cy + r), (cx, cy + r)),
                ((cx, cy + r), (cx + k, cy + r), (cx + r, cy + k), (cx + r, cy))]
        self.ops.append(self._pen(rgb, w, dash) + f"{self._p(*segs[0][0])} m " +
                        " ".join(f"{self._p(*a)} {self._p(*b)} {self._p(*c)} c" for (_, a, b, c) in segs) + " h S")

    def rect_fill(self, x0, y0, x1, y1, rgb=K):
        self.ops.append(f"{rgb[0]} {rgb[1]} {rgb[2]} rg {x0 * MM2PT:.3f} {(PAGE_H - y1) * MM2PT:.3f} "
                        f"{(x1 - x0) * MM2PT:.3f} {(y1 - y0) * MM2PT:.3f} re f")

    def text(self, x, y, size, s, rgb=K):
        s = s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        self.ops.append(f"BT {rgb[0]} {rgb[1]} {rgb[2]} rg /F1 {size * MM2PT:.2f} Tf {self._p(x, y)} Td ({s}) Tj ET")

    def clip(self, x0, y0, x1, y1):
        self.ops.append(f"q {x0 * MM2PT:.3f} {(PAGE_H - y1) * MM2PT:.3f} {(x1 - x0) * MM2PT:.3f} "
                        f"{(y1 - y0) * MM2PT:.3f} re W n")

    def unclip(self):
        self.ops.append("Q")


def write_pdf(pages, path):
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", None, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for pg in pages:
        data = zlib.compress("\n".join(pg.ops).encode("latin-1"))
        objs.append(f"<< /Length {len(data)} /Filter /FlateDecode >>".encode() + b"\nstream\n" + data + b"\nendstream")
        cidx = len(objs)
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> "
                    f"/Contents {cidx} 0 R >>")
        kids.append(len(objs))
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {len(kids)} >>"
    out = bytearray(b"%PDF-1.4\n")
    offs = []
    for n, o in enumerate(objs, 1):
        offs.append(len(out))
        body = o if isinstance(o, bytes) else o.encode("latin-1")
        out += f"{n} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offs)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    open(path, "wb").write(out)


def draw(pg, E, ox, oy):
    """Draw elements with board (u, v) at page (ox + u, oy + v)."""
    for kind, a, rgb, w, dash in E:
        if kind == "poly":
            pts, close = a
            pg.poly([(ox + u, oy + v) for u, v in pts], rgb, w, dash, close)
        elif kind == "circle":
            u, v, r = a
            pg.circle(ox + u, oy + v, r, rgb, w, dash)
        else:
            u, v, size, s = a
            pg.text(ox + u, oy + v, size, s, rgb)


def scale_bars(pg, x, y):
    pg.rect_fill(x, y, x + 100, y + 0.8)
    for k in range(11):
        pg.poly([(x + 10 * k, y - 2.0), (x + 10 * k, y)], K, 0.2)
    pg.text(x + 102, y + 0.8, 2.6, "100 mm: measure it")


INSTRUCTIONS = [
    "X10DRU-XLL board check, 1:1.  Do this BEFORE cutting steel or printing the big parts.",
    "",
    "1. Print every page at 100 % / Actual size (NOT fit to page).  Check each page's 100 mm bar with a ruler;",
    "   if it is off by more than 0.5 mm, fix the printer scaling and print again.",
    "2. Trim each page on its CUT edge (solid line at the left and top of the drawing area) and lay it over its",
    "   neighbour so the grid lines and the + marks run straight on.  Tape.  Page map below.",
    "3. Ground yourself, then lay the board on the sheet component side UP, I/O edge at the top.  Push its rear",
    "   edge (between u 97 and 241) onto the v 0 line and its front-left corner onto u 0 / v 426.7.",
    "4. Check, and write the real numbers in the table on the last page:",
    "   - outline: does the board follow the black line?  Mark any edge that is off by more than 2 mm.",
    "   - holes: poke a sharp pencil through EVERY mounting hole (there are 15; the 10 purple ones are photo",
    "     estimates).  Lift the board and read each mark's u / v off the grid (1 mm ticks).",
    "   - CPUs: mark the middle of each socket (the 4 ILM screws make a square: middle of its diagonals).",
    "   - PSU connectors: mark the PCB edge in front of their slots and each connector's ends.",
    "   - DIMM slots, card front edge: mark where they really are.",
    "5. Red lines are the chassis.  The board must sit inside the skin inner faces and drop past the dashed lip",
    "   lines; the ports reach the rear-panel line; the fans sit on the bottom red line.  The magenta bands are",
    "   lid stiffeners: nothing tall (coolers, cards) may be under them.",
    "6. Enter the numbers in params.py (MB_HOLES, MB_CUTOUTS, CPU_UV, PSU_CONN_V / PSU_CONN_U, DIMM_U / DIMM_V)",
    "   and run build_all.py: the floor gets the standoff holes, PT06 gets a peg per hole, and every clearance",
    "   check reruns on the real numbers.  Then print PT06 to prove the holes.",
    "",
    "Colours: black board outline (est cut-outs) | purple holes (dashed = estimate) | blue CPU + cooler |",
    "green DIMMs | orange PSU connectors, grey dashed PSU bodies | magenta lid stiffeners | red chassis limits",
]


def main():
    os.makedirs(os.path.join(OUT, "drawings"), exist_ok=True)
    E = elements()
    aw, ah = PAGE_W - 2 * MARGIN, PAGE_H - 2 * MARGIN - HEAD        # drawing area per page
    cols = math.ceil((U_MAX - U_MIN - OVERLAP) / (aw - OVERLAP))
    rows = math.ceil((V_MAX - V_MIN - OVERLAP) / (ah - OVERLAP))
    pages = []

    cover = Page()
    y = MARGIN + 6
    for line in INSTRUCTIONS:
        cover.text(MARGIN, y, 3.1 if line and not line.startswith(" ") and y == MARGIN + 6 else 2.7, line)
        y += 5.2
    # page map
    mx, my, ms = MARGIN + 20, y + 6, 0.28
    cover.text(MARGIN, my - 2, 3.0, f"Page map ({cols} x {rows} sheets; pages 2-{1 + cols * rows}):")
    cover.poly([(mx + (u - U_MIN) * ms, my + 4 + (v - V_MIN) * ms) for u, v in outline()], K, 0.4, None, True)
    for r in range(rows):
        for c in range(cols):
            u0 = U_MIN + c * (aw - OVERLAP)
            v0 = V_MIN + r * (ah - OVERLAP)
            px0, py0 = mx + (u0 - U_MIN) * ms, my + 4 + (v0 - V_MIN) * ms
            cover.poly([(px0, py0), (px0 + aw * ms, py0), (px0 + aw * ms, py0 + ah * ms), (px0, py0 + ah * ms)],
                       BLUE, 0.25, (1.5, 1.0), True)
            cover.text(px0 + 3, py0 + 7, 4.0, f"{chr(65 + c)}{r + 1}", BLUE)
    scale_bars(cover, MARGIN, PAGE_H - MARGIN - 4)
    pages.append(cover)

    for r in range(rows):
        for c in range(cols):
            pg = Page()
            u0 = U_MIN + c * (aw - OVERLAP)
            v0 = V_MIN + r * (ah - OVERLAP)
            x0, y0 = MARGIN, MARGIN + HEAD
            pg.text(MARGIN, MARGIN + 4, 3.6, f"X10DRU-XLL board check 1:1 - page {chr(65 + c)}{r + 1} of "
                                             f"{cols} x {rows}   (u {u0:.0f}..{u0 + aw:.0f}, v {v0:.0f}..{v0 + ah:.0f})")
            pg.text(MARGIN, MARGIN + 9.5, 2.6, "PRINT AT 100 %.  Cut on the solid black edge at left/top (not on A-column "
                                               "or row-1 pages), overlap the neighbour, line up grid + marks, tape.", RED)
            scale_bars(pg, MARGIN + 60, MARGIN + 14.2)
            pg.clip(x0, y0, x0 + aw, y0 + ah)
            draw(pg, E, x0 - u0, y0 - v0)
            pg.unclip()
            if c > 0:                                    # cut lines and overlap marks
                pg.poly([(x0 + OVERLAP, y0), (x0 + OVERLAP, y0 + ah)], K, 0.4)
            if r > 0:
                pg.poly([(x0, y0 + OVERLAP), (x0 + aw, y0 + OVERLAP)], K, 0.4)
            pg.poly([(x0, y0), (x0 + aw, y0), (x0 + aw, y0 + ah), (x0, y0 + ah)], GREY, 0.15, (1.0, 1.0), True)
            pages.append(pg)

    sheet = Page()                                       # answer sheet
    y = MARGIN + 6
    sheet.text(MARGIN, y, 3.4, "Board check - write the measured numbers here (mm, u from the left edge line, v from the rear edge line)")
    y += 9
    rows_ = [f"H{k + 1}  est ({u:g}, {v:g})" for k, (u, v) in enumerate(MB_HOLES_EST)] + \
            [f"H{k}  (not in the photo)" for k in range(len(MB_HOLES_EST) + 1, 16)] + \
            [f"CPU2 socket centre  est {CPU_UV[0]}", f"CPU1 socket centre  est {CPU_UV[1]}",
             f"PSU connector PCB edge v  est {PSU_CONN_V:g}",
             f"PSU2 connector u ends  est {PSU_CONN_U[0]}", f"PSU1 connector u ends  est {PSU_CONN_U[1]}",
             f"rear-left cut-out: front edge v / right edge u  est {MB_CUTOUTS[0][3]:g} / {MB_CUTOUTS[0][1]:g}",
             f"I/O notch: u ends / depth v  est {MB_CUTOUTS[1][0]:g}-{MB_CUTOUTS[1][1]:g} / {MB_CUTOUTS[1][3]:g}",
             f"DIMM slot ends v  est {DIMM_V}", "board outline off by > 2 mm anywhere? where:",
             "front USB header type (10 or 20 pin) and position:", "JF1 position:"]
    for line in rows_:
        sheet.text(MARGIN, y, 2.9, line)
        sheet.poly([(MARGIN + 95, y + 0.6), (MARGIN + 140, y + 0.6)], GREY, 0.15)
        sheet.poly([(MARGIN + 145, y + 0.6), (PAGE_W - MARGIN, y + 0.6)], GREY, 0.15)
        y += 7.4
    sheet.text(MARGIN + 105, MARGIN + 13, 2.6, "u", GREY)
    sheet.text(MARGIN + 160, MARGIN + 13, 2.6, "v", GREY)
    pages.append(sheet)
    write_pdf(pages, os.path.join(OUT, "board_check_letter.pdf"))

    # overview PNG (whole sheet, scaled)
    from PIL import Image, ImageDraw
    S = 3.0
    im = Image.new("RGB", (int((U_MAX - U_MIN) * S), int((V_MAX - V_MIN) * S)), (255, 255, 255))
    dr = ImageDraw.Draw(im)
    c8 = lambda rgb: tuple(int(v * 255) for v in rgb)
    P = lambda u, v: ((u - U_MIN) * S, (v - V_MIN) * S)
    for kind, a, rgb, w, dash in E:
        if kind == "poly":
            pts, close = a
            if rgb == GREY and w < 0.1:
                continue
            q = [P(*p) for p in (pts + [pts[0]] if close else pts)]
            dr.line(q, fill=c8(rgb), width=max(1, int(w * S * 1.5)))
        elif kind == "circle":
            u, v, r = a
            x, y = P(u, v)
            dr.ellipse([x - r * S, y - r * S, x + r * S, y + r * S], outline=c8(rgb), width=max(1, int(w * S * 1.5)))
        else:
            u, v, size, s = a
            try:
                from render import font
                f = font(int(size * S * 1.2))
            except Exception:           # noqa: BLE001
                f = None
            x, y = P(u, v - size)
            dr.text((x, y), s, fill=c8(rgb), font=f)
    im.save(os.path.join(OUT, "drawings", "board_check_overview.png"))
    rep = dict(pages=len(pages), tiles=[cols, rows], area_u=[U_MIN, U_MAX], area_v=[round(V_MIN, 1), round(V_MAX, 1)],
               holes_estimated=len(MB_HOLES_EST), holes_measured=len(MB_HOLES))
    print("board check:", rep)
    return rep


if __name__ == "__main__":
    main()
