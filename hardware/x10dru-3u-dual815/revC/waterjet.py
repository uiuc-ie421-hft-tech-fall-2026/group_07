"""Waterjet preparation for the user's OMAX 2652 and design-for-manufacture checks.

* dfm(name, flat, t)   -> list of findings for one flat pattern (empty = clean)
* write_part(...)       -> cut/waterjet/<part>.dxf : cut geometry only, by layer
* write_sheet(...)      -> cut/waterjet/sheet_<n>_<stock>.dxf : a whole nested sheet
* bend_rows(...)        -> rows for cut/bend_table.csv (where to put the clamp edge)

Layers in the waterjet DXFs (OMAX Layout: assign quality / kerf side per layer):
    CUT_OUTSIDE  part outline, kerf compensation to the OUTSIDE (scrap side)
    CUT_INSIDE   holes / slots / notches, kerf compensation to the INSIDE
    CUT_ON_LINE  lance U-cuts (open), NO kerf compensation (kerf/2 already allowed for)
    SHEET_EDGE, LABEL_NO_CUT   reference only - turn off before pathing
Bend lines are NOT in these files (the jet would cut them); see bend_table.csv and the
reference DXFs in cut/.
"""
from __future__ import annotations
import math
import os
import numpy as np
import ezdxf
from params import (WJ_ENVELOPE, WJ_KERF, WJ_MIN_HOLE, WJ_MIN_WEB, WJ_TAB_BELOW, WJ_PART_TOL,
                    bend_allow, outside_setback, bend_deduct)

HOLE_BEND_MIN = 2.0      # hole edge to the bend tangent on its own side (1.5 t + R, R = t, 0.8 mm)


# ------------------------------------------------------------------ geometry helpers
def circle_pts(c, d, n=32):
    return np.array([(c[0] + d / 2 * math.cos(2 * math.pi * k / n), c[1] + d / 2 * math.sin(2 * math.pi * k / n))
                     for k in range(n)])


def contours(fl):
    """[(kind, closed, Nx2 array, label)] for outline, holes and lances."""
    out = [("outline", True, np.array(fl["outline"], float), "outline")]
    for i, h in enumerate(fl["holes"]):
        if h[0] == "circle":
            out.append(("hole", True, circle_pts(h[1], h[2]), f"hole d{h[2]:.2f} @({h[1][0]:.1f},{h[1][1]:.1f})"))
        else:
            pts = np.array(h[1], float)
            kind = "perf" if len(h) > 2 and h[2] == "perf" else "hole"
            out.append((kind, True, pts, f"{'perf slot' if kind == 'perf' else 'cut-out'} @({pts[:, 0].mean():.1f},{pts[:, 1].mean():.1f})"))
    for o in fl["opens"]:
        pts = np.array(o, float)
        out.append(("lance", False, pts, f"lance @({pts[:, 0].mean():.1f},{pts[:, 1].mean():.1f})"))
    return out


def _segs(pts, closed):
    a = pts
    b = np.roll(pts, -1, axis=0) if closed else pts[1:]
    if not closed:
        a = pts[:-1]
    return a, b


def _pt_seg(p, a, b):
    """distances (len(p) x len(a)) from points to segments."""
    ab = b - a
    L2 = (ab ** 2).sum(1)
    L2[L2 == 0] = 1e-12
    ap = p[:, None, :] - a[None, :, :]
    t = np.clip((ap * ab[None]).sum(2) / L2[None], 0, 1)
    proj = a[None] + t[..., None] * ab[None]
    return np.sqrt(((p[:, None, :] - proj) ** 2).sum(2))


def poly_dist(A, ca, B, cb):
    a0, a1 = _segs(A, ca)
    b0, b1 = _segs(B, cb)
    return min(_pt_seg(A, b0, b1).min(), _pt_seg(B, a0, a1).min())


def inside(pt, poly):
    x, y = pt
    n = len(poly)
    c = False
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1 + 1e-15) + x1:
            c = not c
    return c


def _min_width(pts):
    w = pts.max(0) - pts.min(0)
    return float(min(w))


# ------------------------------------------------------------------ checks
def dfm(name, fl, t):
    """Design-for-waterjet + bend checks on one flat.  Returns a list of finding dicts."""
    F = []
    ba = bend_allow(t)
    cs = contours(fl)
    out_pts = cs[0][2]
    size = out_pts.max(0) - out_pts.min(0)
    E = sorted(WJ_ENVELOPE)
    if sorted(size)[1] > E[1] or sorted(size)[0] > E[0]:
        F.append(dict(rule="envelope", where="part", value=round(float(max(size)), 1), limit=E[1]))
    # hole size
    for k, closed, pts, lab in cs[1:]:
        if k == "hole" and _min_width(pts) < WJ_MIN_HOLE - 1e-6:
            F.append(dict(rule="min_hole", where=lab, value=round(_min_width(pts), 3), limit=WJ_MIN_HOLE))
    # webs between cuts (lances are cut on the line: the jet removes kerf/2 each side)
    bbs = [(p.min(0), p.max(0)) for _, _, p, _ in cs]
    for i in range(len(cs)):
        for j in range(i + 1, len(cs)):
            (lo1, hi1), (lo2, hi2) = bbs[i], bbs[j]
            if i == 0:
                pass                       # outline vs everything (holes sit inside its bbox)
            elif np.any(lo1 > hi2 + WJ_MIN_WEB + WJ_KERF) or np.any(lo2 > hi1 + WJ_MIN_WEB + WJ_KERF):
                continue
            d = poly_dist(cs[i][2], cs[i][1], cs[j][2], cs[j][1])
            d -= WJ_KERF / 2 * (cs[i][0] == "lance") + WJ_KERF / 2 * (cs[j][0] == "lance")
            if d < WJ_MIN_WEB - 1e-6:
                F.append(dict(rule="min_web", where=f"{cs[i][3]} <-> {cs[j][3]}", value=round(d, 3), limit=WJ_MIN_WEB))
    # holes near bends, bends without relief
    for (p0, p1, kind) in fl["bends"]:
        if kind not in ("UP", "DOWN"):
            continue
        p0, p1 = np.array(p0, float), np.array(p1, float)
        dvec = (p1 - p0) / (np.linalg.norm(p1 - p0) + 1e-12)
        nrm = np.array([-dvec[1], dvec[0]])
        for k, closed, pts, lab in cs[1:]:
            if k != "hole":
                continue
            if _pt_seg(pts.mean(0)[None], p0[None], p1[None])[0, 0] > 30:
                continue
            d = _pt_seg(pts, p0[None], p1[None]).min() - ba / 2
            if d < HOLE_BEND_MIN - 1e-6:
                F.append(dict(rule="hole_to_bend", where=lab, value=round(float(d), 3), limit=HOLE_BEND_MIN))
        for end, sgn in ((p0, -1), (p1, +1)):
            for off in (-ba / 2 + 0.05, ba / 2 - 0.05):
                q = end + sgn * dvec * 0.3 + nrm * off
                mat = inside(q, out_pts) and not any(k in ("hole", "perf") and inside(q, pts) for k, _, pts, _ in cs[1:])
                if mat:
                    F.append(dict(rule="bend_relief", where=f"bend end ({end[0]:.1f},{end[1]:.1f})", value=0, limit=1))
                    break
    if max(size) < WJ_TAB_BELOW:
        F.append(dict(rule="micro_tab", where="part", value=round(float(max(size)), 1), limit=WJ_TAB_BELOW,
                      info=True))
    return F


# ------------------------------------------------------------------ DXF writers
LAYERS = {"CUT_OUTSIDE": 7, "CUT_INSIDE": 1, "CUT_ON_LINE": 3, "SHEET_EDGE": 8, "LABEL_NO_CUT": 9}


def _doc():
    doc = ezdxf.new("R2010", setup=True)
    doc.units = ezdxf.units.MM
    for ln, col in LAYERS.items():
        if ln not in doc.layers:
            doc.layers.add(ln, color=col)
    return doc


def _add(msp, fl, tf=lambda p: p):
    msp.add_lwpolyline([tf(p) for p in fl["outline"]], close=True, dxfattribs={"layer": "CUT_OUTSIDE"})
    for h in fl["holes"]:
        if h[0] == "circle":
            c = tf(h[1])
            msp.add_circle(c, h[2] / 2, dxfattribs={"layer": "CUT_INSIDE"})
        else:
            msp.add_lwpolyline([tf(p) for p in h[1]], close=True, dxfattribs={"layer": "CUT_INSIDE"})
    for o in fl["opens"]:
        msp.add_lwpolyline([tf(p) for p in o], close=False, dxfattribs={"layer": "CUT_ON_LINE"})


def write_part(name, fl, out_dir):
    doc = _doc()
    xs = [p[0] for p in fl["outline"]]
    ys = [p[1] for p in fl["outline"]]
    x0, y0 = min(xs), min(ys)
    _add(doc.modelspace(), fl, lambda p: (p[0] - x0, p[1] - y0))
    doc.saveas(os.path.join(out_dir, f"{name}.dxf"))


def write_sheet(path, label, Wd, Ht, placements, flats, keepout=None):
    """placements: nest rows (part, x, y, w, h, rotated) in sheet mm from the lower-left corner.
    keepout: (x0, y0, x1, y1, text) drawn on the no-cut layer (area already cut in an earlier run)."""
    doc = _doc()
    msp = doc.modelspace()
    msp.add_lwpolyline([(0, 0), (Wd, 0), (Wd, Ht), (0, Ht)], close=True, dxfattribs={"layer": "SHEET_EDGE"})
    if keepout is not None:
        x0, y0, x1, y1, txt = keepout
        msp.add_lwpolyline([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], close=True, dxfattribs={"layer": "LABEL_NO_CUT"})
        msp.add_text(txt, dxfattribs={"layer": "LABEL_NO_CUT", "height": 6}).set_placement((x0 + 5, (y0 + y1) / 2))
    for n in placements:
        fl = flats[n["part"]]
        xs = [p[0] for p in fl["outline"]]
        ys = [p[1] for p in fl["outline"]]
        mx, my, fw = min(xs), min(ys), max(xs) - min(xs)

        def tf(p, n=n, mx=mx, my=my, fw=fw):
            x, y = p[0] - mx, p[1] - my
            if n["rotated"]:
                x, y = y, fw - x
            return (n["x"] + x, n["y"] + y)
        _add(msp, fl, tf)
        msp.add_text(n["part"].replace("FIT:", "FIT "), dxfattribs={"layer": "LABEL_NO_CUT", "height": 5}
                     ).set_placement((n["x"] + 3, n["y"] + 3))
    msp.add_text(label, dxfattribs={"layer": "LABEL_NO_CUT", "height": 8}).set_placement((5, Ht + 5))
    doc.saveas(path)


# ------------------------------------------------------------------ bend table
def bend_rows(name, spec=None, fl=None, t=None, hat=None):
    """Clamp-edge positions for the angle-clamp brake (BUILD.md section 2).  The clamp edge goes on
    the BASE side of the bend: clamp_from_flange_edge = L - OSB + BA (outside flange length L)."""
    rows = []
    if spec is not None:
        t = spec.t
        osb, ba = outside_setback(t), bend_allow(t)
        for k, (edge, f) in enumerate(sorted(spec.flanges.items(), key=lambda e: e[1]["L"])):
            L = f["L"]
            perf = getattr(spec, "perforate", False)
            rows.append(dict(part=name, order=k + 1, bend=f"{edge} flange", direction="UP" if f.get("dir", 1) > 0 else "DOWN",
                             outside_flange_mm=round(L, 2),
                             clamp_edge_from_flange_edge_mm=(f"{L - osb + ba:.2f} = base-side edge of the slot row"
                                                             if perf else round(L - osb + ba, 2)),
                             check_after_bend=f"flange outside = {L:.2f} +/-0.3"))
        for ft in spec.features:
            if ft[0] == "lance":
                rows.append(dict(part=name, order=0, bend="lanced tabs (all)", direction="TAB_+N/-N layers",
                                 outside_flange_mm=ft[4], clamp_edge_from_flange_edge_mm="pliers on the uncut side",
                                 check_after_bend="straightedge along each row"))
                break
            if ft[0] == "tongue_n":
                rows.append(dict(part=name, order=99, bend="top tongues", direction="fold flat over S14 at assembly",
                                 outside_flange_mm="", clamp_edge_from_flange_edge_mm="", check_after_bend=""))
                break
    elif hat is not None:
        t = hat["t"]
        osb, ba = outside_setback(t), bend_allow(t)
        for k, (seg, d) in enumerate(hat["segs"]):
            rows.append(dict(part=name, order=k + 1, bend=seg, direction=d, outside_flange_mm=hat["L"][k],
                             clamp_edge_from_flange_edge_mm=round(hat["clamp"][k], 2),
                             check_after_bend=hat["check"][k]))
    return rows
