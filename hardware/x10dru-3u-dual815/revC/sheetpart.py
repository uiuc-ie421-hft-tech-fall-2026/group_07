"""Sheet-metal part definition: one spec drives the folded 3D solid AND the flat pattern.

Local frame: base face lies in u-v (0..w, 0..h), material occupies 0..T along +n.
Flanges are 90 deg bends on base edges:
    'S' (v = 0), 'N' (v = h), 'W' (u = 0), 'E' (u = w)
    value: dict(L=outside length, dir=+1/-1 (toward +n or -n), span=(a, b) optional)
Hems are 180 deg folds (flat back against the base) on an edge.
Features on the base: ('circle', u, v, d) ('rect', u0, v0, u1, v1) ('poly', [(u,v)..])
                      ('lance', u0, u1, v_bend, depth, side)  -> tab bent toward side*n
                      ('tongue', u0, u1, length)   -> tab extending past the S edge, bent -n
                      ('tab_s', u0, u1, length)    -> STRAIGHT locating tab past the S edge
                      ('tongue_n', u0, u1, length) -> tab past the N edge, folded at assembly
                      ('notch_s', u0, u1, depth)   -> open notch into the S edge
Rivet holes (d 3.3, 1/8 in blind rivet) are generated along flanges automatically.
"""
from __future__ import annotations
import math
from dataclasses import dataclass, field
from params import T, BEND_DEDUCT_90, OUTSIDE_SETBACK, BEND_ALLOW_90, bend_deduct, outside_setback, bend_allow
from geom import box, cut, cyl
from build123d import Location, Plane, Solid, Vector, Cylinder, Align, Polyline, make_face, extrude

from params import HOLE_D, SLOT_FLOAT, RELIEF_W, WJ_KERF, PERF_W, PERF_L, PERF_BRIDGE, PERF_END, PERF_MIN_LEN
RIVET_D = HOLE_D        # 3.4: fits a 1/8 in blind rivet or an M3 screw


def perf_slots(s0, s1):
    """(start, end) of each perforation slot on a bend running s0..s1, centred, PERF_END kept."""
    L = s1 - s0
    if L < PERF_MIN_LEN:
        return []
    n = int((L - 2 * PERF_END + PERF_BRIDGE) // (PERF_L + PERF_BRIDGE))
    if n < 1:
        return []
    used = n * PERF_L + (n - 1) * PERF_BRIDGE
    a = s0 + (L - used) / 2
    return [(a + i * (PERF_L + PERF_BRIDGE), a + i * (PERF_L + PERF_BRIDGE) + PERF_L) for i in range(n)]


def stadium(cx, cy, d, length, along_x, n=10):
    """Closed polygon of an obround slot (d wide, `length` long) centred at (cx, cy)."""
    a = (length - d) / 2
    pts = []
    for k in range(n + 1):                       # +end cap
        th = -math.pi / 2 + math.pi * k / n
        pts.append((a + d / 2 * math.cos(th), d / 2 * math.sin(th)))
    for k in range(n + 1):                       # -end cap
        th = math.pi / 2 + math.pi * k / n
        pts.append((-a + d / 2 * math.cos(th), d / 2 * math.sin(th)))
    if not along_x:
        pts = [(-y, x) for x, y in pts]
    return [(round(cx + x, 4), round(cy + y, 4)) for x, y in pts]
RIVET_PITCH = 50.0


@dataclass
class SheetPart:
    name: str
    qty: int
    w: float
    h: float
    origin: tuple
    u_dir: tuple
    n_dir: tuple
    flanges: dict = field(default_factory=dict)
    hems: dict = field(default_factory=dict)
    features: list = field(default_factory=list)
    note: str = ""
    color: str = "#9aa7b2"
    layers: int = 1            # identical stacked layers (stitch-riveted pairs)
    rivets: bool = True
    placements: list = None    # optional extra placements [(origin,u_dir,n_dir), ...]
    t: float = None            # sheet thickness (default: shell gauge T)
    fasten: dict = None        # {edge: {"inner": (L, D), "outer": (L, D), "mate": t}} clearance envelopes
    slot_flange_holes: bool = True   # flange holes become SLOT_FLOAT slots across the bend (bend tol)
    perforate: bool = True           # perforated fold line on every flange bend >= PERF_MIN_LEN

    def __post_init__(self):
        if self.t is None:
            self.t = T

    # ------------------------------------------------------------ 3D
    def _local_solid(self, with_features=True, with_flanges=True):
        w, h = self.w, self.h
        T = self.t
        s = box(0, w, 0, h, 0, T)
        adds, tools = [], []
        for edge, f in (self.flanges.items() if with_flanges else []):
            L, d = f["L"], f.get("dir", 1)
            a, b = f.get("span", (0, w if edge in "SN" else h))
            n0, n1 = (0, L) if d > 0 else (T - L, T)
            if edge == "S":
                adds.append(box(a, b, 0, T, n0, n1))
            elif edge == "N":
                adds.append(box(a, b, h - T, h, n0, n1))
            elif edge == "W":
                adds.append(box(0, T, a, b, n0, n1))
            elif edge == "E":
                adds.append(box(w - T, w, a, b, n0, n1))
        for edge, f in self.hems.items():
            L, d = f["L"], f.get("dir", 1)
            n0, n1 = (T, 2 * T) if d > 0 else (-T, 0)
            if edge == "W":
                adds.append(box(0, L, 0, h, n0, n1))
            elif edge == "E":
                adds.append(box(w - L, w, 0, h, n0, n1))
            elif edge == "S":
                adds.append(box(0, w, 0, L, n0, n1))
            elif edge == "N":
                adds.append(box(0, w, h - L, h, n0, n1))
        for ft in self.features if with_features else []:
            k = ft[0]
            if k == "circle":
                _, u, v, d = ft
                tools.append(Cylinder(d / 2, 10 * T + 4, align=(Align.CENTER, Align.CENTER, Align.CENTER))
                             .moved(Location((u, v, T / 2))))
            elif k == "rect":
                _, u0, v0, u1, v1 = ft
                tools.append(box(u0, u1, v0, v1, -2, T + 2))
            elif k == "poly":
                pts = ft[1]
                face = make_face(Polyline(*[(p[0], p[1], -2) for p in pts], close=True))
                tools.append(extrude(face, amount=T + 4))
            elif k == "lance":
                _, u0, u1, vb, depth, side = ft
                tools.append(box(u0, u1, vb, vb + depth + 0.4, -2, T + 2))
                n0, n1 = (T, T + depth) if side > 0 else (-depth, 0)
                adds.append(box(u0 + 0.3, u1 - 0.3, vb - T, vb, n0, n1))
            elif k == "tongue":
                _, u0, u1, L = ft
                adds.append(box(u0, u1, -L, 0, 0, T))
            elif k == "tongue_n":
                _, u0, u1, L = ft
                adds.append(box(u0, u1, h, h + L, 0, T))
            elif k == "tab_s":
                _, u0, u1, L = ft
                adds.append(box(u0, u1, -L, 0, 0, T))
            elif k == "notch_s":
                _, u0, u1, dpt = ft
                tools.append(box(u0, u1, -1, dpt, -2, T + 2))
        for a in adds:
            s = s + a
        # hole features also go through hems
        return cut(s, tools)

    def _plane(self, origin=None, u_dir=None, n_dir=None):
        return Plane(origin=Vector(*(origin or self.origin)),
                     x_dir=Vector(*(u_dir or self.u_dir)),
                     z_dir=Vector(*(n_dir or self.n_dir)))

    def solids(self):
        """All placed instances (layers and extra placements)."""
        T = self.t
        local = self._local_solid()
        flat_layer = self._local_solid(with_flanges=False) if self.layers > 1 else None
        out = []
        places = [(self.origin, self.u_dir, self.n_dir)] + list(self.placements or [])
        for (o, u, n) in places:
            pl = self._plane(o, u, n)
            for k in range(self.layers):
                off = Vector(*n) * (k * T)
                src = local if k == 0 else flat_layer
                out.append(src.moved(Location(pl)).moved(Location(off)))
        return out

    def instance_count(self):
        return (1 + len(self.placements or [])) * self.layers

    # ------------------------------------------------------------ flat pattern
    def flat(self):
        """Return dict(outline=[[(x,y)...]], holes=[...], open=[...], bends=[(p0,p1,dir)])."""
        T = self.t
        BEND_DEDUCT_90 = bend_deduct(T)
        OUTSIDE_SETBACK = outside_setback(T)
        BEND_ALLOW_90 = bend_allow(T)
        def ext(edge):
            f = self.flanges.get(edge)
            hm = self.hems.get(edge)
            e = 0.0
            if f:
                e += f["L"] - BEND_DEDUCT_90
            if hm:
                e += hm["L"] - 0.5 * T
            return e
        eW, eE, eS, eN = ext("W"), ext("E"), ext("S"), ext("N")
        w, h = self.w, self.h
        ox, oy = eW, eS                         # flat coords of base (u=0, v=0)

        def P(u, v):
            return (round(ox + u, 4), round(oy + v, 4))
        # ---- outline: walk S, E, N, W counter-clockwise in edge coordinates (s along the
        # edge, d inward).  Flange tabs get a RELIEF_W notch where the bend would otherwise
        # run into flat base material, and corners where two bends meet get a round relief.
        osb, ba = OUTSIDE_SETBACK, BEND_ALLOW_90
        cb = osb - ba / 2                      # bend centre line, inside the base edge
        d_rel = osb + RELIEF_W / 2             # relief notch depth (past the bend tangent)
        Ledge = dict(S=w, E=h, N=w, W=h)

        def E2(edge, s, d):
            if edge == "S":
                return P(s, d)
            if edge == "E":
                return P(w - d, s)
            if edge == "N":
                return P(w - s, h - d)
            return P(d, h - s)

        def s_span(edge, a, b):
            if edge in ("S", "E"):
                return (a, b)
            return ((w - b, w - a) if edge == "N" else (h - b, h - a))

        prot = {e: [] for e in "SENW"}
        for edge in "SENW":
            f = self.flanges.get(edge)
            hm = self.hems.get(edge)
            e = (f["L"] - BEND_DEDUCT_90 if f else 0.0) + (hm["L"] - 0.5 * T if hm else 0.0)
            if e:
                a, b = self._span(edge)
                s0, s1 = s_span(edge, a, b)
                prot[edge].append((s0, s1, e, "flange" if f else "hem"))
        for ft in self.features:
            if ft[0] == "tongue":
                prot["S"].append((ft[1], ft[2], ft[3] - 0.5 * T, "tongue"))
            elif ft[0] == "tab_s":
                prot["S"].append((ft[1], ft[2], ft[3], "tab"))
            elif ft[0] == "notch_s":
                prot["S"].append((ft[1], ft[2], -ft[3], "notch"))
            elif ft[0] == "tongue_n":
                assert "N" not in self.flanges, "tongue_n and an N flange on the same edge"
                prot["N"].append((w - ft[2], w - ft[1], ft[3] - 0.5 * T, "tongue"))
        order = "SENW"

        def corner_relief(k):
            cur, prev = order[k], order[k - 1]
            c0 = [p for p in prot[cur] if p[3] == "flange" and abs(p[0]) < 1e-6]
            p1 = [p for p in prot[prev] if p[3] == "flange" and abs(p[1] - Ledge[prev]) < 1e-6]
            return bool(c0 and p1)

        r_c = ba / 2 * math.sqrt(2) + 0.15
        q = math.sqrt(r_c ** 2 - cb ** 2)
        th0, th1 = math.atan2(-cb, -q), math.atan2(-q, -cb) - 2 * math.pi
        clean = []
        self._reliefs = []
        for k, edge in enumerate(order):
            Le = Ledge[edge]
            if corner_relief(k):
                n_arc = 24
                for i in range(n_arc + 1):
                    th = th0 + (th1 - th0) * i / n_arc
                    clean.append(E2(edge, cb + r_c * math.cos(th), cb + r_c * math.sin(th)))
                self._reliefs.append(("corner", edge))
                skip_first = True
            else:
                clean.append(E2(edge, 0.0, 0.0))
                skip_first = False
            for (s0, s1, e, kind) in sorted(prot[edge]):
                if kind == "flange" and s0 > 1e-6:
                    clean += [E2(edge, s0 - RELIEF_W, 0), E2(edge, s0 - RELIEF_W, d_rel), E2(edge, s0, d_rel)]
                    self._reliefs.append(("notch", edge, s0))
                elif not (skip_first and abs(s0) < 1e-6):
                    clean.append(E2(edge, s0, 0))
                clean += [E2(edge, s0, -e), E2(edge, s1, -e)]
                if kind == "flange" and s1 < Le - 1e-6:
                    clean += [E2(edge, s1, d_rel), E2(edge, s1 + RELIEF_W, d_rel), E2(edge, s1 + RELIEF_W, 0)]
                    self._reliefs.append(("notch", edge, s1))
                elif s1 < Le - 1e-6:
                    clean.append(E2(edge, s1, 0))
        dedup = []
        for p in clean:
            if not dedup or (abs(p[0] - dedup[-1][0]) > 1e-6 or abs(p[1] - dedup[-1][1]) > 1e-6):
                dedup.append(p)
        if len(dedup) > 1 and dedup[0] == dedup[-1]:
            dedup.pop()
        clean = dedup
        tongues = [f for f in self.features if f[0] == "tongue"]
        tongues_n = [f for f in self.features if f[0] == "tongue_n"]
        holes, opens, bends = [], [], []
        for edge, f in self.flanges.items():
            d = "UP" if f.get("dir", 1) > 0 else "DOWN"
            a, b = self._span(edge)
            s0, s1 = s_span(edge, a, b)
            bends.append((E2(edge, s0, cb), E2(edge, s1, cb), d))     # bend CENTRE line
            if self.rivets and f["L"] >= 7.0:
                L = f["L"]
                cflat = -(L - BEND_DEDUCT_90) + (L - OUTSIDE_SETBACK) / 2  # centre of flat flange
                for t in self.flange_hole_ts(edge):
                    if edge == "S":
                        (cx, cy), ax = P(t, cflat), False
                    elif edge == "N":
                        (cx, cy), ax = P(t, h - cflat), False
                    elif edge == "W":
                        (cx, cy), ax = P(cflat, t), True
                    else:
                        (cx, cy), ax = P(w - cflat, t), True
                    if self.slot_flange_holes and SLOT_FLOAT > 0:
                        holes.append(("poly", stadium(cx, cy, RIVET_D, RIVET_D + SLOT_FLOAT, ax), "slot"))
                    else:
                        holes.append(("circle", (cx, cy), RIVET_D))
        if self.perforate:
            for edge, f in self.flanges.items():
                a, b = self._span(edge)
                s0, s1 = s_span(edge, a, b)
                for (sa, sb) in perf_slots(s0, s1):
                    sc = (sa + sb) / 2
                    p = E2(edge, sc, cb)
                    holes.append(("poly", stadium(p[0], p[1], PERF_W, PERF_L, edge in ("S", "N")), "perf"))
        for edge, hm in self.hems.items():
            if edge == "W":
                bends.append((P(-0.25, 0), P(-0.25, h), "HEM"))
            elif edge == "E":
                bends.append((P(w + 0.25, 0), P(w + 0.25, h), "HEM"))
        for _, u0, u1, L in tongues_n:
            bends.append((P(u0, h + 1.0), P(u1, h + 1.0), "DOWN"))
        for ft in self.features:
            k = ft[0]
            if k == "circle":
                holes.append(("circle", P(ft[1], ft[2]), ft[3]))
                # mirrored copy in a hem (folded back over the same location)
                for edge, hm in self.hems.items():
                    if edge == "W" and ft[1] < hm["L"]:
                        holes.append(("circle", P(-ft[1] - 0.5 * T, ft[2]), ft[3]))
            elif k == "rect":
                _, u0, v0, u1, v1 = ft
                holes.append(("poly", [P(u0, v0), P(u1, v0), P(u1, v1), P(u0, v1)]))
                for edge, hm in self.hems.items():
                    if edge == "W" and u0 < hm["L"]:
                        a0, a1 = -min(u1, hm["L"]) - 0.5 * T, -u0 - 0.5 * T
                        holes.append(("poly", [P(a0, v0), P(a1, v0), P(a1, v1), P(a0, v1)]))
            elif k == "poly":
                holes.append(("poly", [P(*p) for p in ft[1]]))
            elif k == "lance":
                _, u0, u1, vb, depth, side = ft
                top = vb + depth + WJ_KERF / 2       # cut on the line: the jet removes kerf/2 of the tab tip
                leg = T                               # legs run past the bend line = bend relief
                opens.append([P(u0, vb - leg), P(u0, top), P(u1, top), P(u1, vb - leg)])
                bends.append((P(u0, vb), P(u1, vb), "TAB_+N" if side > 0 else "TAB_-N"))
        return dict(outline=clean, holes=holes, opens=opens, bends=bends)

    def flange_hole_ts(self, edge):
        """Fastener positions along a flange (edge coordinate): explicit `holes` or auto pitch."""
        f = self.flanges[edge]
        if not self.rivets or f["L"] < 7.0:
            return []
        if "holes" in f:
            return list(f["holes"])
        a, b = self._span(edge)
        n = max(2, int(math.ceil((b - a - 20) / RIVET_PITCH)) + 1)
        return [a + 10 + i * (b - a - 20) / (n - 1) for i in range(n)]

    def fastener_envelopes(self):
        """Head / nut clearance solids (global) at every flange hole, per `fasten` config."""
        if not self.fasten:
            return []
        T, w, h = self.t, self.w, self.h
        osb = outside_setback(T)
        out = []
        for edge, cfg in self.fasten.items():
            f = self.flanges.get(edge)
            if not f:
                continue
            L, d = f["L"], f.get("dir", 1)
            nc = (L - (L - osb) / 2) if d > 0 else (T - L + (L - osb) / 2)
            mt = cfg.get("mate", T)
            for t in self.flange_hole_ts(edge):
                if edge == "S":
                    p, inner, s_in, s_out = (t, 0.0, nc), (0, 1, 0), T, 0.0
                elif edge == "N":
                    p, inner, s_in, s_out = (t, h, nc), (0, -1, 0), T, 0.0
                elif edge == "W":
                    p, inner, s_in, s_out = (0.0, t, nc), (1, 0, 0), T, 0.0
                else:
                    p, inner, s_in, s_out = (w, t, nc), (-1, 0, 0), T, 0.0
                for side, sgn, start in (("inner", 1, s_in), ("outer", -1, mt)):
                    if side not in cfg or cfg[side][0] <= 0:
                        continue
                    Lc, D = cfg[side]
                    a0 = tuple(pp + sgn * ii * (start + 0.05) for pp, ii in zip(p, inner))   # off the seat face
                    a1 = tuple(pp + sgn * ii * (start + Lc) for pp, ii in zip(p, inner))
                    out.append(cyl(a0, a1, D).moved(Location(self._plane())))
        return out

    def frame(self):
        """(origin, U, V, N) of the base plane, as 3-tuples."""
        o, u, n = self.origin, self.u_dir, self.n_dir
        v = (n[1] * u[2] - n[2] * u[1], n[2] * u[0] - n[0] * u[2], n[0] * u[1] - n[1] * u[0])
        return o, u, v, n

    def to_global(self, p):
        o, U, V, N = self.frame()
        return tuple(o[i] + p[0] * U[i] + p[1] * V[i] + p[2] * N[i] for i in range(3))

    def to_local(self, g):
        o, U, V, N = self.frame()
        d = [g[i] - o[i] for i in range(3)]
        return tuple(sum(d[i] * A[i] for i in range(3)) for A in (U, V, N))

    def flange_hole_points(self):
        """Every flange fastener: dict(edge, t, outer=global point on the flange OUTER face,
        out=global unit vector pointing away from the flange (toward the mating part))."""
        T, w, h = self.t, self.w, self.h
        osb = outside_setback(T)
        _, U, V, N = self.frame()
        out = []
        for edge, f in self.flanges.items():
            L, d = f["L"], f.get("dir", 1)
            nc = (L - (L - osb) / 2) if d > 0 else (T - L + (L - osb) / 2)
            for t in self.flange_hole_ts(edge):
                if edge == "S":
                    p, o = (t, 0.0, nc), (0, -1, 0)
                elif edge == "N":
                    p, o = (t, h, nc), (0, 1, 0)
                elif edge == "W":
                    p, o = (0.0, t, nc), (-1, 0, 0)
                else:
                    p, o = (w, t, nc), (1, 0, 0)
                g = self.to_global(p)
                og = tuple(o[0] * U[i] + o[1] * V[i] + o[2] * N[i] for i in range(3))
                out.append(dict(edge=edge, t=t, outer=g, out=og,
                                cfg=(self.fasten or {}).get(edge, {})))
        return out

    def _span(self, edge):
        f = self.flanges.get(edge)
        full = (0, self.w if edge in "SN" else self.h)
        if not f:
            return full
        return f.get("span", full)

    def flat_size(self):
        f = self.flat()
        xs = [p[0] for p in f["outline"]]
        ys = [p[1] for p in f["outline"]]
        return (min(xs), min(ys), max(xs), max(ys))


def hat_section(name, qty, length, origin, note=""):
    """Formed hat stiffener running along +x from origin (flanges down on the floor)."""
    from params import HAT_H, HAT_CROWN, HAT_FLANGE
    return dict(name=name, qty=qty, length=length, origin=origin, note=note,
                profile=[HAT_FLANGE, HAT_H, HAT_CROWN, HAT_H, HAT_FLANGE])


def hat_solid(length, x0, yc, z0, crown=()):
    """Hat running along +x from x0, centred on y = yc, flanges down on z0.  `crown` holds
    crown cut-outs in hat coordinates: ('circle', x, dy, d) / ('rect', x0, x1, dy0, dy1)."""
    from params import HAT_H, HAT_CROWN, HAT_FLANGE
    wtot = 2 * HAT_FLANGE + HAT_CROWN
    y0 = yc - wtot / 2
    parts = [box(x0, x0 + length, y0, y0 + HAT_FLANGE, z0, z0 + T),
             box(x0, x0 + length, y0 + HAT_FLANGE - T, y0 + HAT_FLANGE, z0, z0 + HAT_H),
             box(x0, x0 + length, y0 + HAT_FLANGE - T, y0 + HAT_FLANGE + HAT_CROWN, z0 + HAT_H - T, z0 + HAT_H),
             box(x0, x0 + length, y0 + HAT_FLANGE + HAT_CROWN - T, y0 + HAT_FLANGE + HAT_CROWN, z0, z0 + HAT_H),
             box(x0, x0 + length, y0 + HAT_FLANGE + HAT_CROWN - T, y0 + wtot, z0, z0 + T)]
    s = parts[0]
    for p in parts[1:]:
        s = s + p
    tools = []
    zc0, zc1 = z0 + HAT_H - T - 0.5, z0 + HAT_H + 0.5
    for f in crown:
        if f[0] == "circle":
            tools.append(cyl((x0 + f[1], yc + f[2], zc0), (x0 + f[1], yc + f[2], zc1), f[3]))
        else:
            tools.append(box(x0 + f[1], x0 + f[2], yc + f[3], yc + f[4], zc0, zc1))
    return cut(s, tools)


HAT_NOTCH = 2.5          # orientation notch: flat corner (x=0, front flange) = LEFT end, FRONT side


def hat_flat(length, crown=()):
    """Flat strip for a hat: 4 bends (DOWN, UP, UP, DOWN as seen from the crown side).
    Flange holes are slotted across the bends (bend tolerance); the floor holes are round."""
    from params import HAT_H, HAT_CROWN, HAT_FLANGE
    segs = [HAT_FLANGE, HAT_H, HAT_CROWN, HAT_H, HAT_FLANGE]
    wflat = sum(segs) - 4 * BEND_DEDUCT_90
    bends = []
    acc = 0.0
    dirs = ["UP", "DOWN", "DOWN", "UP"]
    for i, s in enumerate(segs[:-1]):
        acc += s - (BEND_DEDUCT_90 if i > 0 else BEND_DEDUCT_90 / 2)
        bends.append(((0, round(acc, 4)), (length, round(acc, 4)), dirs[i]))
    n_ = HAT_NOTCH
    outline = [(n_, 0), (length, 0), (length, round(wflat, 4)), (0, round(wflat, 4)), (0, n_), (n_, n_)]
    holes = []
    m = 25.0                 # keep heads under the floor clear of the rack-rail contact strips
    n = int(math.ceil((length - 2 * m) / RIVET_PITCH)) + 1
    yh = (HAT_FLANGE - OUTSIDE_SETBACK) / 2
    for i in range(n):
        x = round(m + i * (length - 2 * m) / (n - 1), 4)
        for y in (yh, wflat - yh):
            if SLOT_FLOAT > 0:
                holes.append(("poly", stadium(x, round(y, 4), RIVET_D, RIVET_D + SLOT_FLOAT, False), "slot"))
            else:
                holes.append(("circle", (x, round(y, 4)), RIVET_D))
    yc = wflat / 2
    for f in crown:
        if f[0] == "circle":
            holes.append(("circle", (round(f[1], 4), round(yc + f[2], 4)), f[3]))
        else:
            x0, x1, d0, d1 = f[1:]
            holes.append(("poly", [(round(x0, 4), round(yc + d0, 4)), (round(x1, 4), round(yc + d0, 4)),
                                   (round(x1, 4), round(yc + d1, 4)), (round(x0, 4), round(yc + d1, 4))]))
    return dict(outline=outline, holes=holes, opens=[], bends=bends)
