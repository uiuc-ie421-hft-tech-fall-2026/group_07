"""Sheet-metal flat patterns, waterjet design rules, nesting and cut files for the 1U and 2U chassis.

Follows the 3U chassis's fabrication rules (hardware/x10dru-3u-dual815/revC, Rev C.1): the user's OMAX
2652 waterjet cuts every sheet part; there is no brake, so every fold is a waterjet-perforated line;
mating holes are all cut (round on the locating part, slotted across the fold on the flange side);
parts locate by tab-and-slot where they can; bend allowance r = t, K = 0.44.  The rule values live in
design.json -> "fab" and are copied from revC/params.py.

    flats.check(d, ck)      add waterjet / fold / nesting checks to a build.Checks
    flats.write_outputs(d)  write cut/waterjet/<variant>/*.dxf, cut/*.csv, cut/*.svg

Coordinates: chassis X from the left outer wall face seen from the front, Y from the front edge,
z from the outer bottom.  "floor" coordinates (design.json floor items) are inner: x = X - t, y = Y - t.
Standard library plus numpy only.
"""
from __future__ import annotations

import csv
import math
from html import escape
from pathlib import Path

import numpy as np

import nest

ROOT = Path(__file__).resolve().parents[1]
VARIANTS = ("1U", "2U")


# ------------------------------------------------------------------ bend arithmetic (revC/params.py)
class Fab:
    def __init__(self, d):
        f = d["fab"]
        self.f = f
        self.t = t = d["stock"]["sheet_t"]
        self.ba = math.pi / 2 * (t + f["k_factor"] * t)    # bend allowance, 90 deg, r = t
        self.ossb = 2 * t                                  # outside setback
        self.bd = 2 * self.ossb - self.ba                  # bend deduction
        self.cr = self.ossb + 0.5                          # relief depth from the base's outer line
        self.q = self.cr + f["relief_w"]                   # corner notch where two flanges meet


# ------------------------------------------------------------------ flat-pattern builder
EDGES = ("B", "R", "T", "L")


class Flat:
    """A base rectangle [0,bw] x [0,bh] (outer-face coordinates) with folded flanges and flat tabs.

    flanges: {edge: [(a, b, h)]}  a..b along the edge's base axis (x for B/T, y for R/L), outer height h.
    tabs:    {edge: [(a, b, length)]}  unfolded locating tabs.
    """

    def __init__(self, fab, name, bw, bh, flanges=None, tabs=None, qty=1, note=""):
        self.fab, self.name, self.bw, self.bh, self.qty, self.note = fab, name, bw, bh, qty, note
        self.flanges = {e: list(v) for e, v in (flanges or {}).items()}
        self.tabs = {e: list(v) for e, v in (tabs or {}).items()}
        self.holes = []          # ("circle", (x, y), d, label) | ("poly", [pts], label) | ("perf", [pts], label)
        self.bends = []          # (p0, p1, edge, h)

    # edge parametrisation: s runs CCW, offset is outward from the base outline
    def _L(self, e):
        return self.bw if e in "BT" else self.bh

    def _s(self, e, a):        # base-axis coordinate -> s
        return {"B": a, "R": a, "T": self.bw - a, "L": self.bh - a}[e]

    def _xy(self, e, s, off):
        return {"B": (s, -off), "R": (self.bw + off, s), "T": (self.bw - s, self.bh + off),
                "L": (-off, self.bh - s)}[e]

    def flange_pt(self, e, a, h):
        """Flat position of a point on edge e's flange, base-axis coordinate a, h from the base's outer face."""
        return self._xy(e, self._s(e, a), h - self.fab.bd)

    def _spans(self, e):
        out = []
        for a, b, h in self.flanges.get(e, []):
            s0, s1 = sorted((self._s(e, a), self._s(e, b)))
            out.append((s0, s1, h))
        return sorted(out)

    def corner_notched(self, k):
        """Corner k sits at the end of EDGES[k] and the start of EDGES[k+1]."""
        e0, e1 = EDGES[k], EDGES[(k + 1) % 4]
        L0 = self._L(e0)
        near0 = any(s1 > L0 - self.fab.q - 1e-6 for _, s1, _ in self._spans(e0))
        near1 = any(s0 < self.fab.q + 1e-6 for s0, _, _ in self._spans(e1))
        return near0 and near1

    def outline(self):
        fb, pts = self.fab, []
        for k, e in enumerate(EDGES):
            L = self._L(e)
            start_notch = self.corner_notched((k - 1) % 4)
            end_notch = self.corner_notched(k)
            sa = fb.q if start_notch else 0.0
            sb = L - fb.q if end_notch else L
            # step profile: list of (s0, s1, off)
            zones = []
            for s0, s1, h in self._spans(e):
                s0, s1 = max(s0, sa), min(s1, sb)
                zones.append((s0, s1, h - fb.bd))
                if s0 > sa + 1e-6:
                    zones.append((max(sa, s0 - fb.f["relief_w"]), s0, -fb.cr))
                if s1 < sb - 1e-6:
                    zones.append((s1, min(sb, s1 + fb.f["relief_w"]), -fb.cr))
            for a, b, ln in self.tabs.get(e, []):
                s0, s1 = sorted((self._s(e, a), self._s(e, b)))
                zones.append((s0, s1, ln))
            zones.sort()
            prof, s = [], sa
            if start_notch:
                pts.append(self._xy(e, sa, -fb.q))
            for z0, z1, off in zones:
                if z0 > s + 1e-9:
                    prof += [(s, 0.0), (z0, 0.0)]
                prof += [(z0, off), (z1, off)]
                s = z1
            if s < sb - 1e-9:
                prof += [(s, 0.0), (sb, 0.0)]
            for si, off in prof:
                pts.append(self._xy(e, si, off))
            if end_notch:
                pts.append(self._xy(e, sb, -fb.q))
        clean = []
        for p in pts:
            p = (round(p[0], 4), round(p[1], 4))
            if not clean or (abs(p[0] - clean[-1][0]) > 1e-6 or abs(p[1] - clean[-1][1]) > 1e-6):
                clean.append(p)
        if clean[0] == clean[-1]:
            clean.pop()
        # drop collinear points
        out = []
        n = len(clean)
        for i in range(n):
            a, b, c = clean[i - 1], clean[i], clean[(i + 1) % n]
            if abs((b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])) > 1e-9:
                out.append(b)
        return out

    def finish(self):
        """Add bend lines and their perforation slots."""
        fb, pf = self.fab, self.fab.f["perf"]
        for k, e in enumerate(EDGES):
            L = self._L(e)
            sa = fb.q if self.corner_notched((k - 1) % 4) else 0.0
            sb = L - fb.q if self.corner_notched(k) else L
            for s0, s1, h in self._spans(e):
                s0, s1 = max(s0, sa), min(s1, sb)
                off = -(fb.ossb - fb.ba / 2)
                self.bends.append((self._xy(e, s0, off), self._xy(e, s1, off), e, h))
                L = s1 - s0
                if L < pf["min_len"]:
                    continue
                n = int((L - 2 * pf["end"] + pf["bridge"]) // (pf["l"] + pf["bridge"]))
                used = n * pf["l"] + (n - 1) * pf["bridge"]
                a = s0 + pf["end"] + (L - 2 * pf["end"] - used) / 2
                for i in range(n):
                    u0 = a + i * (pf["l"] + pf["bridge"])
                    u1 = u0 + pf["l"]
                    q = [self._xy(e, u0, off - pf["w"] / 2), self._xy(e, u1, off - pf["w"] / 2),
                         self._xy(e, u1, off + pf["w"] / 2), self._xy(e, u0, off + pf["w"] / 2)]
                    self.holes.append(("perf", q, "perf"))
        return self

    @property
    def folds(self):
        """Fold lines: a flange split around an obstruction is still one clamp-and-fold line."""
        return len({e for _, _, e, _ in self.bends})

    # hole helpers ---------------------------------------------------------
    def circle(self, p, d, label):
        self.holes.append(("circle", (round(p[0], 4), round(p[1], 4)), d, label))

    def rect(self, cx, cy, w, h, label):
        self.holes.append(("poly", [(cx - w / 2, cy - h / 2), (cx + w / 2, cy - h / 2), (cx + w / 2, cy + h / 2),
                                    (cx - w / 2, cy + h / 2)], label))

    def flange_slot(self, e, a, h, d, label):
        """Fastener hole in a flange: d wide, slotted across the fold by flange_slot_extra."""
        c = self.flange_pt(e, a, h)
        L = d + self.fab.f["flange_slot_extra"]
        if e in "BT":
            self.rect(c[0], c[1], d, L, label)
        else:
            self.rect(c[0], c[1], L, d, label)

    def bbox(self):
        o = np.array(self.outline())
        return o.min(0), o.max(0)


# ------------------------------------------------------------------ waterjet design rules (revC/waterjet.py)
def _circle_pts(c, d, n=32):
    return np.array([(c[0] + d / 2 * math.cos(2 * math.pi * k / n), c[1] + d / 2 * math.sin(2 * math.pi * k / n))
                     for k in range(n)])


def _contours(fl):
    out = [("outline", np.array(fl.outline(), float), "outline")]
    for h in fl.holes:
        if h[0] == "circle":
            out.append(("hole", _circle_pts(h[1], h[2]), f"{h[3]} d{h[2]}"))
        else:
            out.append(("perf" if h[0] == "perf" else "hole", np.array(h[1], float), h[2]))
    return out


def _pt_seg(p, a, b):
    ab = b - a
    L2 = (ab ** 2).sum(1)
    L2[L2 == 0] = 1e-12
    ap = p[:, None, :] - a[None, :, :]
    tt = np.clip((ap * ab[None]).sum(2) / L2[None], 0, 1)
    proj = a[None] + tt[..., None] * ab[None]
    return np.sqrt(((p[:, None, :] - proj) ** 2).sum(2))


def _poly_dist(A, B):
    return min(_pt_seg(A, B, np.roll(B, -1, 0)).min(), _pt_seg(B, A, np.roll(A, -1, 0)).min())


def _inside(pt, poly):
    x, y = pt
    c = False
    for i in range(len(poly)):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % len(poly)]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1 + 1e-15) + x1:
            c = not c
    return c


def dfm(fl):
    """Waterjet and fold findings for one flat (same rules as revC/waterjet.dfm)."""
    f, fb, F = fl.fab.f, fl.fab, []
    cs = _contours(fl)
    out = cs[0][1]
    size = out.max(0) - out.min(0)
    E = sorted(f["envelope"])
    if sorted(size)[1] > E[1] or sorted(size)[0] > E[0]:
        F.append(dict(rule="envelope", where="part", value=round(float(max(size)), 1), limit=E[1]))
    for k, pts, lab in cs[1:]:
        if k == "hole":
            w = float(min(pts.max(0) - pts.min(0)))
            if w < f["min_hole"] - 1e-6:
                F.append(dict(rule="min_hole", where=lab, value=round(w, 3), limit=f["min_hole"]))
        if not all(_inside(p, out) for p in pts):
            F.append(dict(rule="hole_outside_part", where=lab, value=0, limit=0))
    bbs = [(p.min(0), p.max(0)) for _, p, _ in cs]
    reach = f["min_web"] + f["kerf"]
    for i in range(len(cs)):
        for j in range(i + 1, len(cs)):
            (lo1, hi1), (lo2, hi2) = bbs[i], bbs[j]
            if i > 0 and (np.any(lo1 > hi2 + reach) or np.any(lo2 > hi1 + reach)):
                continue
            if cs[i][0] == "perf" and cs[j][0] == "perf":
                continue                    # perforation bridges are set by the perf rule itself
            dd = _poly_dist(cs[i][1], cs[j][1])
            if dd < f["min_web"] - 1e-6:
                F.append(dict(rule="min_web", where=f"{cs[i][2]} <-> {cs[j][2]}", value=round(float(dd), 3),
                              limit=f["min_web"]))
    for p0, p1, e, h in fl.bends:
        p0, p1 = np.array(p0, float), np.array(p1, float)
        dv = (p1 - p0) / (np.linalg.norm(p1 - p0) + 1e-12)
        nrm = np.array([-dv[1], dv[0]])
        for k, pts, lab in cs[1:]:
            if k != "hole":
                continue
            dist = _pt_seg(pts, p0[None], p1[None]).min() - fb.ba / 2
            if dist < f["hole_bend_min"] - 1e-6:
                F.append(dict(rule="hole_to_bend", where=lab, value=round(float(dist), 3), limit=f["hole_bend_min"]))
        for end, sgn in ((p0, -1), (p1, +1)):
            for off in (-fb.ba / 2 + 0.05, fb.ba / 2 - 0.05):
                q = end + sgn * dv * 0.3 + nrm * off
                if _inside(q, out) and not any(k in ("hole", "perf") and _inside(q, pts) for k, pts, _ in cs[1:]):
                    F.append(dict(rule="bend_relief", where=f"{e} bend end ({end[0]:.1f},{end[1]:.1f})", value=0,
                                  limit=1))
                    break
        # flange must be long enough to clamp and fold: at least the slot row plus 3 mm
        if h - fb.bd < 3.0 + f["perf"]["w"]:
            F.append(dict(rule="flange_too_short", where=f"{e} flange", value=round(h, 2), limit=round(fb.bd + 4.5, 2)))
    if max(size) < f["micro_tab_below"]:
        F.append(dict(rule="micro_tab", where="part", value=round(float(max(size)), 1), limit=f["micro_tab_below"],
                      info=True))
    return F


# ------------------------------------------------------------------ panel features
def panel_items(d, key):
    import build
    return build.expand_panel(d, key)


def add_feature(fl, it, ty, u, v, slot_w=2.5, slot_pitch=6.0, slot_l=40.0, bridge=6.0):
    sh = ty.get("shape", {})
    kind = sh.get("kind")
    lab = it["id"]
    if kind == "circle":
        fl.circle((u, v), ty["cut"][0], lab)
    elif kind == "dsub":
        a, b, hh = sh["w_top"], sh["w_bot"], sh["h"]
        quad = [(-b / 2, -hh / 2), (b / 2, -hh / 2), (a / 2, hh / 2), (-a / 2, hh / 2)]   # wide side up
        if sh["axis"] == "v":       # rotated 90 deg: long axis vertical
            quad = [(-y, x) for x, y in quad]
            holes = [(0, -sh["hole_pitch"] / 2), (0, sh["hole_pitch"] / 2)]
        else:
            holes = [(-sh["hole_pitch"] / 2, 0), (sh["hole_pitch"] / 2, 0)]
        fl.holes.append(("poly", [(u + x, v + y) for x, y in quad], lab))
        for x, y in holes:
            fl.circle((u + x, v + y), sh["hole_d"], f"{lab} screw")
    elif kind == "fan":
        r = sh["grille_d"] / 2
        n = int((sh["grille_d"] - slot_w) // (slot_w + 2.5)) + 1
        x0 = -(n - 1) * (slot_w + 2.5) / 2
        for i in range(n):
            x = x0 + i * (slot_w + 2.5)
            xe = abs(x) + slot_w / 2
            if xe >= r:
                continue
            half = math.sqrt(r * r - xe * xe)
            if half < 3:
                continue
            fl.rect(u + x, v, slot_w, 2 * half, f"{lab} grille")
        p = sh["hole_pitch"] / 2
        for sx in (-1, 1):
            for sy in (-1, 1):
                fl.circle((u + sx * p, v + sy * p), sh["hole_d"], f"{lab} fan screw")
    elif it["type"] == "VENT":
        w, h = it["w"], it["h"]
        n = int((w - slot_w) // slot_pitch) + 1
        x0 = u - (n - 1) * slot_pitch / 2
        rows, y = [], v - h / 2
        while y + 10 <= v + h / 2 + 1e-9:
            y1 = min(y + slot_l, v + h / 2)
            rows.append((y, y1))
            y = y1 + bridge
        for i in range(n):
            for ya, yb in rows:
                fl.rect(x0 + i * slot_pitch, (ya + yb) / 2, slot_w, yb - ya, f"{lab} vent")
    else:
        fl.rect(u, v, ty["cut"][0], ty["cut"][1], lab)


# ------------------------------------------------------------------ the parts
def geometry(d, variant):
    t = d["stock"]["sheet_t"]
    c = d["chassis"]
    W, D, H = c["width_ext"], c["depth_ext"], c["variants"][variant]["height_ext"]
    sb, pf = c["panel_setback"], c["panel_flange"]
    cx, cz = c["panel_clearance"]
    return dict(t=t, W=W, D=D, H=H, Wi=W - 2 * t, sb=sb, pf=pf, cx=cx, cz=cz,
                bp=W - 2 * t - 2 * cx, hp=H - 2 * t - cz)


def tab_xs(g):
    """Panel bottom-tab centres, chassis X."""
    return [g["t"] + g["cx"] + u for u in (40.0, 150.0, g["bp"] - 150.0, g["bp"] - 40.0)]


def tab_slot(fab, fl, cx, cy, along_x, i, label):
    """1.6 mm tab slot (revC review V03): snug on one face, alternating along the row."""
    f = fab.f
    L = f["tab_w"] + 2 * f["tab_slot_end"]
    sw = f["tab_slot_w"]
    shift = (sw / 2 - f["tab_slot_snug"] - fab.t / 2) * (1 if i % 2 else -1)
    if along_x:
        fl.rect(cx, cy + shift, L, sw, label)
    else:
        fl.rect(cx + shift, cy, sw, L, label)


def shelf_tab_xs(d, g, variant):
    """Shelf rear-tab centres (floor x) placed in the gaps between rear-panel cut-outs."""
    import build
    sh = d["chassis"]["variants"][variant].get("shelf")
    if not sh:
        return []
    f = d["fab"]
    v = sh["z"] + g["t"] / 2
    rects = []
    for it in build.expand_panel(d, f"{variant}_rear"):
        cut = it["cut"]
        if cut:
            rects.append(build.rect(it["x"] - g["cx"], it["y"] - g["t"], cut))
    half = (f["tab_w"] - 2.0) / 2 + f["tab_slot_end"] + 0.5       # 8 mm tabs, slot 8.8 long
    ok = []
    for x in np.arange(40.0, g["Wi"] - 40.0, 0.5):
        u = g["Wi"] - x - g["cx"]
        r = (u - half, v - 1.3, u + half, v + 1.3)
        if all(build.gap2(r, q) >= f["min_web"] + 0.6 for q in rects):
            ok.append(float(x))
    picks = []
    for frac in (0.1, 0.3, 0.5, 0.7, 0.9):
        target = frac * g["Wi"]
        cand = [x for x in ok if all(abs(x - p) > 30 for p in picks)]
        if cand:
            picks.append(min(cand, key=lambda x: abs(x - target)))
    return sorted(picks)


def parts(d, variant):
    """Every sheet part of one variant as finished Flat objects, plus the joint list."""
    fab = Fab(d)
    g = geometry(d, variant)
    t, W, D, H, Wi, sb, pf = g["t"], g["W"], g["D"], g["H"], g["Wi"], g["sb"], g["pf"]
    V = d["chassis"]["variants"][variant]
    f, M3, M4 = d["fab"], d["fab"]["screw_hole"]["M3"], d["fab"]["screw_hole"]["M4"]
    lid = d["lid"]
    rh = lid["return_h"]
    sh = V.get("shelf")
    ear_y = (d["stock"]["angle"]["t"] + d["stock"]["angle"]["leg"]) / 2
    ear_z = V["ear_bolt_z"]
    lid_y = [60.0 + i * (D - 120.0) / 4 for i in range(5)]
    lid_z = H - rh / 2
    rear_y = D - sb - pf / 2
    two_segments = bool(sh)
    rear_z = [t + 15.0, H - 20.0] if two_segments else [t + 12.0, H - t - 12.0]
    shelf_top = (sh["z"] + 2 * t) if sh else None              # chassis z of the shelf top surface
    shelf_y = [460.0, 520.0, 568.0] if sh else []
    shelf_screw_z = shelf_top - 6.5 if sh else None
    pan_y = [40.0 + i * (rear_y - pf / 2 - 20.0 - 40.0) / 6 for i in range(7)]
    joints = []

    def wall_holes(fl, to_flat):
        """to_flat(Y, z) -> flat point on a wall (outer face)."""
        for y in [ear_y]:
            for z in ear_z:
                fl.circle(to_flat(y, z), M4, "ear bolt")
        for y in lid_y:
            fl.circle(to_flat(y, lid_z), M3, "lid screw")
        for z in rear_z:
            fl.circle(to_flat(rear_y, z), M3, "rear panel screw")
        for y in shelf_y:
            fl.circle(to_flat(y, shelf_screw_z), M3, "shelf screw")

    out = []
    one_piece = (W - 2 * fab.ossb) + 2 * (H - t - fab.ossb) + 2 * fab.ba + 2 * f["sheet_edge"] <= \
        min(s[1] for s in f["sheet_catalog"])
    # ---- tray (floor + walls) or floor pan + skins
    if one_piece:
        fl = Flat(fab, f"{variant}_C01_tray", W, D, flanges={"L": [(0, D, H - t)], "R": [(0, D, H - t)]},
                  note="floor plus both side walls, folded up")
        for e in "LR":
            wall_holes(fl, lambda y, z, e=e: fl.flange_pt(e, y, z))
        floor_off = (0.0, 0.0)
        out.append(fl)
        floor = fl
    else:
        span = (20.0, rear_y - pf / 2 - 1.5)
        fl = Flat(fab, f"{variant}_C01_floor", Wi, D, flanges={"L": [(*span, 12.0)], "R": [(*span, 12.0)]},
                  note="floor pan; 12 mm flanges up inside the skins (revC S01 style)")
        for e in "LR":
            for y in pan_y:
                fl.flange_slot(e, y, 6.5, M3, "floor screw")
        floor_off = (-t, 0.0)
        out.append(fl)
        floor = fl
        sk = Flat(fab, f"{variant}_C07_skin", D, H - t, qty=2, note="flat side skin, no folds (L and R identical)")
        wall_holes(sk, lambda y, z: (y, z))
        for y in pan_y:
            sk.circle((y, 6.5), M3, "floor screw")
        out.append(sk)
        joints.append(("J04", "floor pan flanges -> skins", 2 * len(pan_y), "M3x6 button + 7 mm washer + M3 nut, head outside"))
    for i, X in enumerate(tab_xs(g)):
        tab_slot(fab, floor, X + floor_off[0], sb + t / 2, True, i, "front panel tab slot")
        tab_slot(fab, floor, X + floor_off[0], D - sb - t / 2, True, i, "rear panel tab slot")
    # ---- lid
    lw = W + 2 * t
    fl = Flat(fab, f"{variant}_C02_lid", lw, D,
              flanges={"L": [(lid["ear_notch_y"], D, rh)], "R": [(lid["ear_notch_y"], D, rh)]},
              note="returns fold down outside the walls; notched clear of the ear legs")
    import build
    for x0, y0, x1, y1 in [s for fld in lid["vents"][variant] for s in build.lid_slots(fld, lid)]:
        fl.rect((x0 + x1) / 2 + 2 * t, (y0 + y1) / 2 + t, x1 - x0, y1 - y0, "lid vent")
    for e in "LR":
        for y in lid_y:
            fl.flange_slot(e, y, H - lid_z, M3, "lid screw")
    out.append(fl)
    # ---- front and rear panels
    for side, code in (("front", "C03"), ("rear", "C04")):
        if side == "front":
            spans = [(0, g["hp"], pf)]
        elif two_segments:
            spans = [(0, sh["z"] - 14.0, pf), (sh["z"] + 3.0, g["hp"], pf)]
        else:
            spans = [(0, g["hp"], pf)]
        tabs = {"B": [(X - t - g["cx"] - f["tab_w"] / 2, X - t - g["cx"] + f["tab_w"] / 2, t) for X in tab_xs(g)]}
        fl = Flat(fab, f"{variant}_{code}_{side}_panel", g["bp"], g["hp"], flanges={"L": spans, "R": spans},
                  tabs=tabs, note="flanges fold inward; bottom tabs drop into floor slots (viewed from outside)")
        for it in panel_items(d, f"{variant}_{side}"):
            add_feature(fl, it, d["panel_types"][it["type"]], it["x"] - g["cx"], it["y"] - t)
        for e in "LR":
            if side == "front":
                for z in ear_z:
                    fl.flange_slot(e, z - t, ear_y - sb, M4, "ear bolt")
            else:
                for z in rear_z:
                    fl.flange_slot(e, z - t, sb + pf / 2 - sb, M3, "rear panel screw")
        if side == "rear" and sh:
            for i, x in enumerate(shelf_tab_xs(d, g, variant)):
                u = Wi - x - g["cx"]
                L = f["tab_w"] - 2.0 + 2 * f["tab_slot_end"]
                shift = (f["tab_slot_w"] / 2 - f["tab_slot_snug"] - t / 2) * (1 if i % 2 else -1)
                fl.rect(u, sh["z"] + t / 2 + shift, L, f["tab_slot_w"], "shelf tab slot")
        out.append(fl)
    # ---- 2U shelf
    if sh:
        y_front = sh["y"][0]
        y_rear = D - sb - t - 0.2 - t                      # floor y of the plate's rear edge
        bh = y_rear - y_front
        txs = shelf_tab_xs(d, g, variant)
        fl = Flat(fab, f"{variant}_C06_shelf", Wi, bh,
                  flanges={"L": [(0, bh, 12.0)], "R": [(0, bh, 12.0)], "B": [(0, Wi, 12.0)]},
                  tabs={"T": [(x - 4.0, x + 4.0, 0.2 + t + 0.5) for x in txs]},
                  note="flanges and front lip fold down; rear tabs lock into the rear panel")
        for e in "LR":
            for y in shelf_y:
                fl.flange_slot(e, y - t - y_front, 6.5, M3, "shelf screw")
        out.append(fl)
        joints.append(("J05", "shelf side flanges -> walls", 2 * len(shelf_y), "M3x6 button + washer + M3 nut, head outside"))
        joints.append(("T02", "shelf rear tabs -> rear panel slots", 0, f"tab-and-slot, {len(txs)} tabs, no fasteners"))
    joints = [("J01", "lid returns -> walls", 2 * len(lid_y), "M3x6 button into an M3 U-clip (speed) nut on the wall's top edge"),
              ("J02", "rear panel flanges -> walls", 2 * len(rear_z), "M3x6 button + 7 mm washer + M3 nut, head outside"),
              ("J03", "rack ears + front panel flanges -> walls", 2 * len(ear_z),
               "M4x8 flat head countersunk in the ear leg, through wall and panel flange, M4 nyloc inside"),
              ("T01", "panel bottom tabs -> floor slots", 0, f"tab-and-slot, {2 * len(tab_xs(g))} tabs, no fasteners")] + joints
    return [p.finish() for p in out], joints


# ------------------------------------------------------------------ nesting
def nesting(d, plist):
    f = d["fab"]
    items = []
    for p in plist:
        lo, hi = p.bbox()
        for k in range(p.qty):
            items.append((f"{p.name}#{k + 1}" if p.qty > 1 else p.name, float(hi[0] - lo[0]), float(hi[1] - lo[1])))
    cat = [tuple(c) for c in f["sheet_catalog"]]
    best, tried = nest.purchase(items, cat, f["nest_gap_min"], f["sheet_edge"])
    if not best:
        return None, items, tried
    packing, gap = nest.spread(items, best["sheets"], f["nest_gap_min"], f["nest_gap_max"], f["sheet_edge"])
    best["packing"], best["gap"] = packing, gap
    return best, items, tried


# ------------------------------------------------------------------ checks
def check(d, ck):
    f = d["fab"]
    for v in VARIANTS:
        plist, _ = parts(d, v)
        for p in plist:
            fs = [x for x in dfm(p) if not x.get("info")]
            ck.add("waterjet", f"{p.name}: waterjet and fold rules", not fs,
                   "; ".join(f"{x['rule']} {x['where']} {x['value']} (limit {x['limit']})" for x in fs[:4]) or "clear")
            ck.add("waterjet", f"{p.name}: <= {f['max_folds']} folds", p.folds <= f["max_folds"], f"{p.folds} folds")
            lo, hi = p.bbox()
            w, h = sorted((float(hi[0] - lo[0]), float(hi[1] - lo[1])))
            sw = min(c[1] for c in f["sheet_catalog"]) - 2 * f["sheet_edge"]
            ck.add("waterjet", f"{p.name}: fits a stocked sheet", w <= sw, f"{w:.1f} x {h:.1f} mm, usable width {sw:.1f}")
        best, items, _ = nesting(d, plist)
        ck.add("waterjet", f"{v}: all parts nest on stocked sheets", best is not None,
               f"{best['combo']} ${best['cost']}" if best else f"{len(items)} parts do not fit the catalog")


# ------------------------------------------------------------------ writers
LAYERS = {"CUT_OUTSIDE": 7, "CUT_INSIDE": 1, "SHEET_EDGE": 8, "LABEL_NO_CUT": 9}


def _dxf(entities):
    out = ["0", "SECTION", "2", "HEADER", "9", "$ACADVER", "1", "AC1009", "9", "$INSUNITS", "70", "4", "0", "ENDSEC",
           "0", "SECTION", "2", "TABLES", "0", "TABLE", "2", "LAYER", "70", str(len(LAYERS))]
    for n, col in LAYERS.items():
        out += ["0", "LAYER", "2", n, "70", "0", "62", str(col), "6", "CONTINUOUS"]
    out += ["0", "ENDTAB", "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES"]
    for e in entities:
        if e[0] == "circle":
            _, layer, c, r = e
            out += ["0", "CIRCLE", "8", layer, "10", f"{c[0]:.4f}", "20", f"{c[1]:.4f}", "30", "0", "40", f"{r:.4f}"]
        elif e[0] == "poly":
            _, layer, pts = e
            out += ["0", "POLYLINE", "8", layer, "66", "1", "70", "1", "10", "0", "20", "0", "30", "0"]
            for x, y in pts:
                out += ["0", "VERTEX", "8", layer, "10", f"{x:.4f}", "20", f"{y:.4f}", "30", "0"]
            out += ["0", "SEQEND", "8", layer]
        elif e[0] == "text":
            _, layer, p, h, s = e
            out += ["0", "TEXT", "8", layer, "10", f"{p[0]:.2f}", "20", f"{p[1]:.2f}", "30", "0", "40", f"{h}", "1", s]
    out += ["0", "ENDSEC", "0", "EOF"]
    return "\n".join(out) + "\n"


def _entities(p, tf):
    ents = [("poly", "CUT_OUTSIDE", [tf(q) for q in p.outline()])]
    for h in p.holes:
        if h[0] == "circle":
            ents.append(("circle", "CUT_INSIDE", tf(h[1]), h[2] / 2))
        else:
            ents.append(("poly", "CUT_INSIDE", [tf(q) for q in h[1]]))
    return ents


def _place(p, pl):
    lo, hi = p.bbox()
    w = hi[0] - lo[0]
    if pl["rotated"]:
        return lambda q: (pl["x"] + (q[1] - lo[1]), pl["y"] + (w - (q[0] - lo[0])))
    return lambda q: (pl["x"] + q[0] - lo[0], pl["y"] + q[1] - lo[1])


def _svg_part(p, tf, s):
    out = []
    pts = " ".join(f"{tf(q)[0] * s:.1f},{-tf(q)[1] * s:.1f}" for q in p.outline())
    out.append(f'<polygon points="{pts}" fill="#dfe5ea" stroke="#172d42" stroke-width="0.8"/>')
    for h in p.holes:
        if h[0] == "circle":
            c = tf(h[1])
            out.append(f'<circle cx="{c[0] * s:.1f}" cy="{-c[1] * s:.1f}" r="{h[2] / 2 * s:.2f}" fill="#172d42"/>')
        else:
            pts = " ".join(f"{tf(q)[0] * s:.1f},{-tf(q)[1] * s:.1f}" for q in h[1])
            col = "#c0392b" if h[0] == "perf" else "#172d42"
            out.append(f'<polygon points="{pts}" fill="{col}"/>')
    for a, b, e, hh in p.bends:
        a, b = tf(a), tf(b)
        out.append(f'<line x1="{a[0] * s:.1f}" y1="{-a[1] * s:.1f}" x2="{b[0] * s:.1f}" y2="{-b[1] * s:.1f}" '
                   'stroke="#c0392b" stroke-width="0.6" stroke-dasharray="4 3"/>')
    lo, hi = p.bbox()
    c = tf(((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2))
    out.append(f'<text x="{c[0] * s:.1f}" y="{-c[1] * s:.1f}" font-size="13" text-anchor="middle" '
               f'font-family="Arial" fill="#2d6fbc">{escape(p.name)}</text>')
    return out


def write_outputs(d):
    f = d["fab"]
    cut = ROOT / "cut"
    (cut / "waterjet").mkdir(parents=True, exist_ok=True)
    rows_parts, rows_bends, rows_nest, rows_dfm, rows_joint = [], [], [], [], []
    for v in VARIANTS:
        plist, joints = parts(d, v)
        vd = cut / "waterjet" / v
        vd.mkdir(exist_ok=True)
        for old in vd.glob("*.dxf"):
            old.unlink()
        by = {p.name: p for p in plist}
        for p in plist:
            lo, hi = p.bbox()
            (vd / f"{p.name}.dxf").write_text(_dxf(_entities(p, lambda q, lo=lo: (q[0] - lo[0], q[1] - lo[1]))))
            fs = dfm(p)
            rows_parts.append([v, p.name, p.qty, round(float(hi[0] - lo[0]), 1), round(float(hi[1] - lo[1]), 1),
                               p.folds, sum(h[0] != "perf" for h in p.holes),
                               sum(h[0] == "perf" for h in p.holes), p.note])
            for x in fs:
                rows_dfm.append([v, p.name, x["rule"], x["where"], x["value"], x["limit"], "info" if x.get("info") else "FAIL"])
            fb = p.fab
            for k, (a, b, e, h) in enumerate(p.bends, 1):
                L = math.dist(a, b)
                rows_bends.append([v, p.name, k, e, round(L, 1), round(h, 2), "90 deg, flange away from the drawn face",
                                   round(h - fb.bd + fb.ossb - fb.ba / 2 + f["perf"]["w"] / 2, 2),
                                   "perforated: angle clamp + fold block" if L >= f["perf"]["min_len"] else "vise"])
        for j in joints:
            rows_joint.append([v, *j])
        best, items, tried = nesting(d, plist)
        if not best:
            continue
        svg_sheets = []
        for k, (label, sw, shh) in enumerate(best["sheets"], 1):
            ents = [("poly", "SHEET_EDGE", [(0, 0), (sw, 0), (sw, shh), (0, shh)])]
            sv = [f'<rect x="0" y="{-shh * 0.5:.1f}" width="{sw * 0.5:.1f}" height="{shh * 0.5:.1f}" fill="white" stroke="#9aa5b1"/>']
            for pl in best["packing"]["placements"]:
                if pl["sheet"] != k:
                    continue
                p = by[pl["part"].split("#")[0]]
                tf = _place(p, pl)
                ents += _entities(p, tf)
                ents.append(("text", "LABEL_NO_CUT", tf(p.bbox()[0] + 8), 6, pl["part"]))
                sv += _svg_part(p, tf, 0.5)
                rows_nest.append([v, k, label, pl["part"], pl["x"], pl["y"], pl["w"], pl["h"], pl["rotated"]])
            (vd / f"SHEET_{k}_{label}.dxf").write_text(_dxf(ents))
            svg_sheets.append((label, sw, shh, sv))
        # one reference sheet drawing with bend lines (do not cut from it)
        wtot = sum(s[1] * 0.5 + 30 for s in svg_sheets) + 30
        htot = max(s[2] for s in svg_sheets) * 0.5 + 90
        out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{wtot:.0f}" height="{htot:.0f}" '
               f'viewBox="0 0 {wtot:.0f} {htot:.0f}"><rect width="100%" height="100%" fill="#f6f8fb"/>',
               f'<text x="30" y="30" font-family="Arial" font-size="18" font-weight="bold">{v} sheet nesting: '
               f'{escape(str(best["combo"]))}, ${best["cost"]}, {best["gap"]:.0f} mm between parts</text>',
               '<text x="30" y="52" font-family="Arial" font-size="13">reference only: red dashes are fold lines, '
               'red slots are the perforations. Cut from cut/waterjet/*.dxf, which carry no fold lines.</text>']
        x = 30
        for label, sw, shh, sv in svg_sheets:
            out.append(f'<g transform="translate({x:.1f},{70 + shh * 0.5:.1f})">' + "".join(sv) + "</g>")
            x += sw * 0.5 + 30
        out.append("</svg>")
        (cut / f"{v.lower()}-sheet-nesting.svg").write_text("\n".join(out) + "\n", encoding="utf-8")
    coupon = fit_coupon(d)
    (cut / "waterjet" / "FIT_COUPON.dxf").write_text(_dxf(_entities(coupon, lambda q: q)))
    for name, header, rows in (
            ("sheet_parts.csv", ["variant", "part", "qty", "flat_w_mm", "flat_h_mm", "folds", "holes", "perf_slots", "note"], rows_parts),
            ("bend_table.csv", ["variant", "part", "bend", "edge", "length_mm", "flange_outer_mm", "fold",
                                "clamp_edge_from_flange_edge_mm", "method"], rows_bends),
            ("sheet_nesting.csv", ["variant", "sheet", "type", "part", "x_mm", "y_mm", "w_mm", "h_mm", "rotated"], rows_nest),
            ("waterjet_dfm.csv", ["variant", "part", "rule", "where", "value", "limit", "status"], rows_dfm),
            ("fastening_schedule.csv", ["variant", "joint", "what", "qty", "hardware"], rows_joint)):
        with open(cut / name, "w", newline="", encoding="utf-8") as fh:
            wr = csv.writer(fh)
            wr.writerow(header)
            wr.writerows(rows)


def fit_coupon(d):
    """Cut first, from any offcut: one of each panel cut-out, the fastener holes and slots, a tab slot and
    a perforated fold, so the real connectors, screws and a fold can be tried before the panels are cut."""
    fab = Fab(d)
    fl = Flat(fab, "FIT_COUPON", 180.0, 60.0, flanges={"T": [(0, 180.0, 15.0)]}, note="cut first")
    T = d["panel_types"]
    feats = [("VGA_V", 14, 30), ("VGA_H", 48, 30), ("RJ45_KEYSTONE", 80, 30), ("DC_JACK", 102, 30), ("LED5", 118, 30)]
    for ty, u, v in feats:
        add_feature(fl, {"id": ty, "type": ty}, T[ty], u, v)
    M3, M4 = d["fab"]["screw_hole"]["M3"], d["fab"]["screw_hole"]["M4"]
    fl.circle((135, 42), M3, "M3 round")
    fl.rect(135, 18, M3, M3 + d["fab"]["flange_slot_extra"], "M3 flange slot")
    fl.circle((150, 42), M4, "M4 round")
    fl.rect(150, 18, M4, M4 + d["fab"]["flange_slot_extra"], "M4 flange slot")
    tab_slot(fab, fl, 168, 30, False, 0, "tab slot")
    fl.flange_slot("T", 60.0, 7.5, M3, "flange screw")
    return fl.finish()
