# Copied from hardware/x10dru-3u-dual815/revC/nest.py (Rev C.1 sheet nesting), unchanged.
"""Sheet nesting (MaxRects, rotation allowed) and cheapest-purchase search.

Items are flat-pattern bounding boxes; a `gap` is added between parts (snips/kerf) and
around the sheet edge.  pack() tries several sort orders and placement heuristics and
keeps the first that fits; purchase() walks sheet combinations from cheapest upward,
respecting what the supplier has in stock.
"""
from __future__ import annotations
import itertools


class MaxRects:
    def __init__(self, W, H):
        self.W, self.H = W, H
        self.free = [(0.0, 0.0, W, H)]
        self.used = []

    def _score(self, fr, w, h, rule):
        fx, fy, fw, fh = fr
        if w > fw + 1e-9 or h > fh + 1e-9:
            return None
        if rule == "bssf":
            return (min(fw - w, fh - h), max(fw - w, fh - h))
        if rule == "blsf":
            return (max(fw - w, fh - h), min(fw - w, fh - h))
        if rule == "baf":
            return (fw * fh - w * h, min(fw - w, fh - h))
        return (fy + h, fx)          # bottom-left

    def insert(self, name, w, h, rule="bssf"):
        best = None
        for fr in self.free:
            for (ww, hh, rot) in ((w, h, False), (h, w, True)):
                s = self._score(fr, ww, hh, rule)
                if s is not None and (best is None or s < best[0]):
                    best = (s, fr[0], fr[1], ww, hh, rot)
        if best is None:
            return False
        _, x, y, ww, hh, rot = best
        self.used.append((name, x, y, ww, hh, rot))
        self._split(x, y, ww, hh)
        return True

    def _split(self, x, y, w, h):
        new = []
        for (fx, fy, fw, fh) in self.free:
            if x >= fx + fw or x + w <= fx or y >= fy + fh or y + h <= fy:
                new.append((fx, fy, fw, fh))
                continue
            if x > fx:
                new.append((fx, fy, x - fx, fh))
            if x + w < fx + fw:
                new.append((x + w, fy, fx + fw - x - w, fh))
            if y > fy:
                new.append((fx, fy, fw, y - fy))
            if y + h < fy + fh:
                new.append((fx, y + h, fw, fy + fh - y - h))
        # prune contained rectangles
        pruned = []
        for i, a in enumerate(new):
            contained = False
            for j, b in enumerate(new):
                if i != j and a[0] >= b[0] - 1e-9 and a[1] >= b[1] - 1e-9 and \
                        a[0] + a[2] <= b[0] + b[2] + 1e-9 and a[1] + a[3] <= b[1] + b[3] + 1e-9:
                    if a != b or i > j:
                        contained = True
                        break
            if not contained:
                pruned.append(a)
        self.free = pruned


def pack(items, sheets, gap=4.0, edge=0.0, reserve=None):
    """items: [(name, w, h)], sheets: [(label, W, H)] in order.  Returns placements or None.
    Parts keep `gap` between each other and `edge` to every sheet edge.  `reserve` = (w, h) keeps a
    block free in the lower-left corner (inside the edge margin) of the LAST sheet, plus `gap`."""
    orders = {
        "area": lambda it: -(it[1] * it[2]),
        "long": lambda it: -max(it[1], it[2]),
        "short": lambda it: -min(it[1], it[2]),
        "perim": lambda it: -(it[1] + it[2]),
    }
    for oname, key in orders.items():
        for rule in ("bssf", "baf", "blsf", "bl"):
            bins = [MaxRects(W - 2 * edge + gap, H - 2 * edge + gap) for (_, W, H) in sheets]
            if reserve is not None:
                bins[-1]._split(0.0, 0.0, reserve[0] + gap, reserve[1] + gap)
            ok = True
            for (n, w, h) in sorted(items, key=key):
                placed = False
                for b in bins:
                    if b.insert(n, w + gap, h + gap, rule):
                        placed = True
                        break
                if not placed:
                    ok = False
                    break
            if ok:
                out = []
                for k, b in enumerate(bins):
                    for (n, x, y, w, h, rot) in b.used:
                        out.append(dict(sheet=k + 1, sheet_type=sheets[k][0], part=n, x=round(x + edge, 2),
                                        y=round(y + edge, 2), w=round(w - gap, 2), h=round(h - gap, 2), rotated=rot))
                return dict(order=oname, rule=rule, placements=out)
    return None


def purchase(items, catalog, gap=4.0, edge=0.0, reserve=None):
    """catalog: [(label, W, H, price, in_stock)].  Cheapest feasible combination first.
    Returns (combo, cost, packing) and the list of all combos tried with their result."""
    usable = lambda c: (c[1] - 2 * edge + gap) * (c[2] - 2 * edge + gap)
    counts = [range(0, c[4] + 1) for c in catalog]
    combos = []
    for n in itertools.product(*counts):
        if sum(n) == 0:
            continue
        cost = sum(k * c[3] for k, c in zip(n, catalog))
        area = sum(k * usable(c) for k, c in zip(n, catalog))
        combos.append((cost, -area, n))
    need = sum((w + gap) * (h + gap) for _, w, h in items)
    if reserve is not None:
        need += (reserve[0] + gap) * (reserve[1] + gap)
    tried = []
    for cost, neg_area, n in sorted(combos):
        if -neg_area < need:
            tried.append(dict(combo=n, cost=round(cost, 2), result="too little area"))
            continue
        # larger sheets first so big panels get placed before small offcuts are used
        sheets = []
        for k, c in sorted(zip(n, catalog), key=lambda kc: -(kc[1][1] * kc[1][2])):
            sheets += [(c[0], c[1], c[2])] * k
        res = pack(items, sheets, gap, edge, reserve)
        tried.append(dict(combo=n, cost=round(cost, 2), result="fits" if res else "does not fit"))
        if res:
            return dict(combo={c[0]: k for k, c in zip(n, catalog)}, cost=round(cost, 2), sheets=sheets,
                        packing=res, need_m2=round(need / 1e6, 3)), tried
    return None, tried


def spread(items, sheets, gap_min, gap_max, edge, tol=0.5, reserve=None):
    """Largest part-to-part gap in [gap_min, gap_max] that still fits on `sheets`."""
    best = pack(items, sheets, gap_min, edge, reserve)
    if best is None:
        return None, None
    lo, hi = gap_min, gap_max
    g_best = gap_min
    while hi - lo > tol:
        mid = (lo + hi) / 2
        r = pack(items, sheets, mid, edge, reserve)
        if r is not None:
            best, g_best, lo = r, mid, mid
        else:
            hi = mid
    r = pack(items, sheets, gap_max, edge, reserve)
    if r is not None:
        best, g_best = r, gap_max
    return best, g_best


def block(items, gap, widths=range(150, 601, 10)):
    """Smallest-area rectangle (w, h) that holds `items` with `gap` between them (no edge margin)."""
    best = None
    for bw in widths:
        lo, hi = 10.0, 1200.0
        if pack(items, [("B", bw, hi)], gap, 0.0) is None:
            continue
        while hi - lo > 1.0:
            mid = (lo + hi) / 2
            if pack(items, [("B", bw, mid)], gap, 0.0) is None:
                lo = mid
            else:
                hi = mid
        bh = float(int(hi) + 1)
        if best is None or bw * bh < best[0] * best[1] - 1e-6:
            best = (float(bw), bh)
    packing = pack(items, [("B", best[0], best[1])], gap, 0.0)
    return best, packing
