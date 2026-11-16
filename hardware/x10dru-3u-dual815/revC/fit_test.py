"""Rev C first-article fit test: one sled in one lane, plus a bend-calibration coupon.

    python fit_test.py

Writes revC/fit-test/: DXF/SVG cut files, a 1:1 letter-size PDF template, the bezel
print coupon, a render of the rig and a solid interference report.  Every dimension
comes from params.py, so the test reproduces the production lane exactly: the same
divider pitch, ledge tabs, cam window, sled and handle.
"""
from __future__ import annotations
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from params import *          # noqa: F401,F403
import sled as SL
from sheetpart import SheetPart
import chassis as CH
from geom import box
import flatio
from build123d import export_stl, export_step, Location

OUT = os.path.join(HERE, "fit-test")
for sub in ("", "cut", "print", "drawings"):
    os.makedirs(os.path.join(OUT, sub), exist_ok=True)

X, Y, Z = (1, 0, 0), (0, 1, 0), (0, 0, 1)
LANE = 1                                   # the rig reproduces lane 1 (between dividers 1 and 2)
XL, XR = DIV_X[LANE], DIV_X[LANE + 1]
H_TEST = round(ROW_BASE[1] - DECK_TOP + LEDGE_PROTRUDE + 0.4 + 6.5, 1)   # row-0 seat + row-1 hold-down
BASE_Y0, BASE_Y1 = -5.0, DIV_Y1 + 5.0
BASE_X0, BASE_X1 = XL - 15.0, XR + 15.0


def divider(name, xd, side):
    """Short divider with the production features: row 0 rides on the base, row-1 lanced tabs,
    bottom tabs into base slots, top tabs through the tie (folded) - exactly like the chassis."""
    feats = []
    ys = LEDGE_Y_RIGHT if side > 0 else LEDGE_Y_LEFT
    vb = ROW_BASE[1] - DECK_TOP
    for y in ys:
        feats.append(("lance", y - DIV_Y0, y - DIV_Y0 + LEDGE_LEN, vb, LEDGE_PROTRUDE, side))
    if side > 0:          # cam window lives on the lane's LEFT divider
        vb = ROW_BASE[0] - DECK_TOP
        feats.append(("rect", HOOK_WIN["y0"] - DIV_Y0, vb + HOOK_WIN["dz0"],
                      HOOK_WIN["y1"] - DIV_Y0, vb + HOOK_WIN["dz1"]))
    feats += [("tab_s", y - DIV_Y0 - TAB_W / 2, y - DIV_Y0 + TAB_W / 2, T) for y in CH.DIV_TAB_Y_BOT]
    feats += [("tongue_n", y - DIV_Y0 - TAB_W / 2, y - DIV_Y0 + TAB_W / 2, T + CH.DIV_TAB_FOLD)
              for y in CH.DIV_TAB_Y_TOP]
    return SheetPart(name, 1, DIV_Y1 - DIV_Y0, H_TEST, (xd - T_DIV / 2, DIV_Y0, DECK_TOP), Y, X, t=T_DIV,
                     features=feats, note="Production divider features for rows 0-1 of the test lane.")


def plate(name, z, legs_dir, window):
    feats = []
    if window:
        feats.append(("rect", 22.0, 25.0, (BASE_X1 - BASE_X0) - 22.0, 140.0))
    return SheetPart(name, 1, BASE_X1 - BASE_X0, BASE_Y1 - BASE_Y0, (BASE_X0, BASE_Y0, z), X, Z,
                     flanges=dict(W=dict(L=12.0, dir=legs_dir, holes=[]), E=dict(L=12.0, dir=legs_dir, holes=[])),
                     features=feats,
                     note="Holds the two dividers at the production pitch (107.95) through waterjet slots.")


specs = [
    divider("T01_test_divider_left", XL, +1),
    divider("T02_test_divider_right", XR, -1),
    plate("T03_test_base", DECK_TOP - T, -1, False),
    plate("T04_test_top_tie", DECK_TOP + H_TEST, +1, True),
    SheetPart("T05_bend_coupon_1-32", 1, 60.0, 35.0, (XR + 60, 0, 0), X, Y, flanges=dict(N=dict(L=15.0)),
              rivets=False, note="1/32 shell gauge: fold once on the perforated line; measure both legs (FIT_TEST.md)."),
    SheetPart("T07_hole_fit_coupon", 1, 60.0, 30.0, (XR + 140, 0, 0), X, Y,
              features=[("circle", 8.0, 10.0, HOLE_D), ("rect", 16.0, 6.0, 16.0 + TAB_W + 2 * CH.FIT_CLR,
                                                          6.0 + T + 2 * CH.FIT_CLR),
                        ("circle", 38.0, 10.0, 6.8), ("circle", 50.0, 10.0, 4.5), ("rect", 5.0, 18.0, 55.0, 19.5)],
              rivets=False, note="Kerf / fit coupon: M3 hole, tab slot, skid nut recess, M4 hole, 1.5 mm perf width."),
    SheetPart("T08_bend_coupon_4mm_lip", 1, 100.0, 25.0, (XR + 60, 80, 0), X, Y, flanges=dict(N=dict(L=SKIN_LIP)),
              rivets=False, note="Practice for the 4 mm skin / lid lips: fold with the hand seamer, check 4.0 +/-0.3 and straightness."),
] + ([SheetPart("T06_bend_coupon_1-64", 1, 60.0, 35.0, (XR + 140, 0, 0), X, Y, flanges=dict(N=dict(L=15.0)),
              rivets=False, t=T_DIV, note="1/64 divider gauge: bend once; measure both legs.")] if T_DIV != T else [])
SLOTS = CH.add_tab_slots(specs)


def main():
    # ------------------------------------------------------------------ cut files
    flats = {}
    for sp in specs:
        fl = sp.flat()
        flats[sp.name] = fl
        flatio.write_flat(sp.name, fl, sp.qty, os.path.join(OUT, "cut"), GAUGE[sp.t])

    # ------------------------------------------------------------------ print coupon + production sled parts
    body = SL.sled_body()
    coupon = body & box(-1, SW + 1, -1, 24.0, -1, BEZEL_H + 1)
    export_stl(coupon, os.path.join(OUT, "print", "P01T_bezel_coupon.stl"), tolerance=0.02, angular_tolerance=0.15)
    export_step(coupon, os.path.join(OUT, "print", "P01T_bezel_coupon.step"))
    print_info = dict(P01T_bezel_coupon=dict(volume_cm3=round(coupon.volume / 1000, 2),
                                             petg_g=round(coupon.volume / 1000 * 1.27, 1)))

    # ------------------------------------------------------------------ rig solids + interference
    rig = {sp.name: sp.solids()[0] for sp in specs if "bend_coupon" not in sp.name}
    lx = lane_x(LANE)


    def sled_parts(dy=0.0, angle=0.0):
        loc = Location((lx, dy, ROW_BASE[0]))
        return {"P01_sled_body": body.moved(loc), "P02_handle": SL.handle(angle).moved(loc),
                "P03_latch": SL.latch().moved(loc), "P04_fibre_spine": SL.fibre_spine().moved(loc),
                "HDD_envelope": SL.drive_envelope().moved(loc)}


    def interference(solids):
        names = list(solids)
        hits = []
        for i in range(len(names)):
            for j in range(i + 1, len(names)):
                r_ = solids[names[i]] & solids[names[j]]
                v = 0.0 if r_ is None else r_.volume
                if v > 0.05:
                    hits.append(dict(a=names[i], b=names[j], volume_mm3=round(v, 3)))
        return hits


    closed = dict(rig, **sled_parts())
    pulled = dict(rig, **sled_parts(-40.0, SL.HANDLE_MAX_DEG))
    report = dict(
        lane=LANE, divider_centrelines=[round(XL, 3), round(XR, 3)],
        divider_inner_face_gap=round(XR - XL - T_DIV, 3), sled_width=round(SW, 3),
        expected_side_clearance=SLIDE_CLR,
        tab_top_above_base=[round(ROW_BASE[r] - DECK_TOP, 3) for r in (0, 1)],
        hold_down_gap_above_wall=round(ROW_BASE[1] - T_DIV - (ROW_BASE[0] + SLED_WALL_H), 3),
        cam=dict(stroke_mm=SL.cam_report()["stroke_at_disengage"], engages_below_deg=SL.cam_report()["hook_leaves_window_deg"],
                 handle_max_deg=SL.HANDLE_MAX_DEG),
        interference_closed=interference(closed),
        interference_withdrawn_open=interference(pulled),
        print=print_info,
        bend_coupons={GAUGE[t]: dict(flat_length=round(35 + 15 - bend_deduct(t), 3), expected_legs=[35.0, 15.0],
                                      assumed_bend_deduction=round(bend_deduct(t), 3), K=K_FACTOR, t=t)
                      for t in dict.fromkeys((T, T_DIV))},
    )
    json.dump(report, open(os.path.join(OUT, "fit_test_report.json"), "w"), indent=1)
    print("interference closed:", report["interference_closed"])
    print("interference withdrawn/open:", report["interference_withdrawn_open"])

    # ------------------------------------------------------------------ render
    from render import Scene, annotate_numbered
    sc = Scene()
    col = {"T0": "#a9b4bd", "P01": "#2f3438", "P02": "#3a4046", "P03": "#c0392b", "P04": "#4a5056", "HDD": "#c7ccd1"}
    for n, s in dict(rig, **sled_parts(-25.0, SL.HANDLE_MAX_DEG)).items():
        sc.add(s, next(v for k, v in col.items() if n.startswith(k)), 0.08)
    img, info = sc.render(-40, 26, 1800, 1150)
    annotate_numbered(img, "Rev C fit test - one lane, one sled",
                      "T01/T02 dividers at the production 107.95 pitch on a T03 base and T04 tie; sled shown 25 mm out, handle open.",
                      [("T01 left divider: row-1 ledge tabs + cam window", (XL, 4.0, ROW_BASE[0] + 15), (-60, -60)),
                       ("T02 right divider: row-1 ledge tabs (row-0 hold-down)", (XR, 120, ROW_BASE[1]), (60, -60)),
                       ("T03 base (legs down) = floor, with tab slots", (XR + 10, 150, DECK_TOP), (60, 40)),
                       ("T04 top tie with viewing window", (XL + 60, 100, DECK_TOP + H_TEST), (40, -60)),
                       ("P01-P04 sled with a drive (or a 3.5in dummy)", (lx + 60, 40, ROW_BASE[0] + 31), (-40, -80)),
                       ("Handle open 35 deg; close to cam the sled in", (lx + 40, -25 - 30, ROW_BASE[0] + 20), (-60, 60))],
                      info).save(os.path.join(OUT, "drawings", "fit_test_rig.png"))

    # ------------------------------------------------------------------ 1:1 letter templates
    # One drawing description, two backends: a vector PDF (exact mm, prints 1:1) and a PNG preview.
    import zlib
    from PIL import Image, ImageDraw
    from render import font

    PAGE_W, PAGE_H = 215.9, 279.4          # US letter, mm
    MM2PT = 72.0 / 25.4
    BLACK, RED, GREEN, BLUE, PURPLE = (0, 0, 0), (0.82, 0, 0), (0, 0.55, 0), (0, 0.27, 0.82), (0.67, 0, 0.67)


    class PdfPage:
        def __init__(self):
            self.ops = []

        def _p(self, x, y):
            return f"{x * MM2PT:.3f} {(PAGE_H - y) * MM2PT:.3f}"

        def poly(self, pts, rgb=BLACK, w=0.25, dash=None, close=False):
            self.ops.append(f"{rgb[0]} {rgb[1]} {rgb[2]} RG {w * MM2PT:.3f} w " + (f"[{dash[0] * MM2PT:.2f} {dash[1] * MM2PT:.2f}] 0 d " if dash else "[] 0 d "))
            self.ops.append(f"{self._p(*pts[0])} m " + " ".join(f"{self._p(*p)} l" for p in pts[1:]) + (" h S" if close else " S"))

        def circle(self, cx, cy, r, rgb=BLACK, w=0.25):
            k = 0.5523 * r
            X, Y = cx, cy
            segs = [((X + r, Y), (X + r, Y - k), (X + k, Y - r), (X, Y - r)), ((X, Y - r), (X - k, Y - r), (X - r, Y - k), (X - r, Y)),
                    ((X - r, Y), (X - r, Y + k), (X - k, Y + r), (X, Y + r)), ((X, Y + r), (X + k, Y + r), (X + r, Y + k), (X + r, Y))]
            s = f"{rgb[0]} {rgb[1]} {rgb[2]} RG {w * MM2PT:.3f} w [] 0 d {self._p(*segs[0][0])} m "
            s += " ".join(f"{self._p(*a)} {self._p(*b)} {self._p(*c_)} c" for (_, a, b, c_) in segs) + " h S"
            self.ops.append(s)

        def fill_rect(self, x0, y0, x1, y1, rgb=BLACK):
            self.ops.append(f"{rgb[0]} {rgb[1]} {rgb[2]} rg {x0 * MM2PT:.3f} {(PAGE_H - y1) * MM2PT:.3f} "
                            f"{(x1 - x0) * MM2PT:.3f} {(y1 - y0) * MM2PT:.3f} re f")

        def text(self, x, y, size_mm, s, rgb=BLACK):
            s = s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            self.ops.append(f"BT {rgb[0]} {rgb[1]} {rgb[2]} rg /F1 {size_mm * MM2PT:.2f} Tf {self._p(x, y)} Td ({s}) Tj ET")


    class PngPage:
        S = 300 / 25.4                       # preview at 300 dpi then thumbnail

        def __init__(self):
            self.im = Image.new("RGB", (int(PAGE_W * self.S), int(PAGE_H * self.S)), (255, 255, 255))
            self.dr = ImageDraw.Draw(self.im)

        def _c(self, rgb):
            return tuple(int(v * 255) for v in rgb)

        def poly(self, pts, rgb=BLACK, w=0.25, dash=None, close=False):
            P = [(x * self.S, y * self.S) for x, y in (pts + [pts[0]] if close else pts)]
            self.dr.line(P, fill=self._c(rgb), width=max(1, int(w * self.S)))

        def circle(self, cx, cy, r, rgb=BLACK, w=0.25):
            S = self.S
            self.dr.ellipse([(cx - r) * S, (cy - r) * S, (cx + r) * S, (cy + r) * S], outline=self._c(rgb), width=max(1, int(w * S)))

        def fill_rect(self, x0, y0, x1, y1, rgb=BLACK):
            self.dr.rectangle([x0 * self.S, y0 * self.S, x1 * self.S, y1 * self.S], fill=self._c(rgb))

        def text(self, x, y, size_mm, s, rgb=BLACK):
            self.dr.text((x * self.S, (y - size_mm) * self.S), s, fill=self._c(rgb), font=font(int(size_mm * self.S * 1.15)))


    def draw_flat(pg, fl, ox, oy, label):
        """Flat pattern with its min corner at page (ox, oy) mm from the top-left; flat +y = page up."""
        xs = [p[0] for p in fl["outline"]]
        ys = [p[1] for p in fl["outline"]]
        x0, y1 = min(xs), max(ys)

        def P(p):
            return (ox + p[0] - x0, oy + y1 - p[1])
        pg.poly([P(p) for p in fl["outline"]], close=True, w=0.3)
        for h in fl["holes"]:
            if h[0] == "circle":
                cx, cy = P(h[1])
                pg.circle(cx, cy, h[2] / 2, w=0.2)
                pg.poly([(cx - 0.6, cy), (cx + 0.6, cy)], w=0.1)
                pg.poly([(cx, cy - 0.6), (cx, cy + 0.6)], w=0.1)
            else:
                pg.poly([P(p) for p in h[1]], close=True, w=0.2)
        for o in fl["opens"]:
            pg.poly([P(p) for p in o], rgb=RED, w=0.3)
        for (p0, p1, d) in fl["bends"]:
            col = {"UP": GREEN, "DOWN": BLUE, "TAB_+N": GREEN, "TAB_-N": BLUE}.get(d, PURPLE)
            pg.poly([P(p0), P(p1)], rgb=col, w=0.25, dash=(2.0, 1.5))
        pg.text(ox, oy - 2.0, 3.0, label)
        return (max(xs) - x0, y1 - min(ys))


    def frame(pg, title):
        m = 12.0
        pg.text(m, m + 4, 4.2, title)
        pg.text(m, m + 10, 3.0, "PRINT AT 100% / ACTUAL SIZE (do not use fit-to-page). Check the 100 mm bar with a ruler first.", RED)
        pg.text(m, m + 15, 2.6, "Black = cut   Red = lance (cut 3 sides, leave the straight side)   "
                                "Green dashed = bend TOWARD you   Blue dashed = bend AWAY")
        yb = PAGE_H - m - 4
        pg.fill_rect(m, yb, m + 100, yb + 1.2)
        for k in range(11):
            pg.poly([(m + 10 * k, yb - 2.5), (m + 10 * k, yb)], w=0.25)
        pg.text(m + 103, yb + 1, 3.0, "100 mm")


    def layout(pg):
        yield ("title", "Rev C fit test - sheet 1/3: dividers + bend coupon (glue the template to the sheet)")
        y = 36.0
        for nm, lab in (("T01_test_divider_left", f"T01 left divider, {GAUGE[T_DIV]}  (front edge = LEFT end; this face = lane side)"),
                        ("T02_test_divider_right", f"T02 right divider, {GAUGE[T_DIV]}  (front edge = LEFT end; this face = away from lane)")):
            w, h = draw_flat(pg, flats[nm], 14.0, y, lab)
            y += h + 14
        draw_flat(pg, flats["T05_bend_coupon_1-32"], 14.0, y, "T05 coupon, 1/32 sheet")
        if "T06_bend_coupon_1-64" in flats:
            draw_flat(pg, flats["T06_bend_coupon_1-64"], 104.0, y, "T06 coupon, 1/64 sheet")


    pages_pdf, pages_png = [], []
    for k, (nm, t) in enumerate((("dividers", "1/3"), ("T03_test_base", "2/3"), ("T04_test_top_tie", "3/3"))):
        pdf_pg, png_pg = PdfPage(), PngPage()
        for pg in (pdf_pg, png_pg):
            if k == 0:
                frame(pg, f"Rev C fit test - sheet 1/3: dividers + bend coupon, all {GAUGE[T]} (glue templates to the sheet)")
                list(layout(pg))
            else:
                frame(pg, f"Rev C fit test - sheet {t}: {nm} (1/32 sheet)")
                draw_flat(pg, flats[nm], 24.0, 44.0, f"{nm}  (front = BOTTOM edge of this page; legs {'down' if k == 1 else 'up'})")
        pages_pdf.append(pdf_pg)
        pages_png.append(png_pg)

    for i, pg in enumerate(pages_png):
        pv = pg.im.copy()
        pv.thumbnail((1275, 1650))
        pv.save(os.path.join(OUT, "drawings", f"template_page{i + 1}_preview.png"))

    # minimal PDF writer (Helvetica is a standard font, no embedding needed)
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", None, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for pg in pages_pdf:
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
    open(os.path.join(OUT, "fit_test_templates_letter.pdf"), "wb").write(out)
    print("written", OUT)



if __name__ == "__main__":
    main()
