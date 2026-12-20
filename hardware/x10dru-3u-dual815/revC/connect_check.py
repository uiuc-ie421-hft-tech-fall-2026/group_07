"""Is every part you make one piece, and is it attached to the rest of the chassis?

one_piece   every sheet, angle and printed solid is a single solid (a slot or cut that splits a
            part shows up here), and every waterjet flat has exactly one outside contour.
contacts    made parts (sheet, angle, print) and the motherboard standoffs, as a graph: two parts
            are joined when they touch (gap <= TOUCH). Every part must touch another, and the
            graph must be one group: a part that floats, or a sub-assembly that nothing holds to
            the frame, is a missing joint.

Touching is the necessary condition for a joint, not proof of one: fastening_schedule.csv and
assembly_check.py say how each contact is held.
"""
from __future__ import annotations
import glob
import os

import ezdxf

TOUCH = 0.45        # mm: the loosest designed contact is a tab in its slot (0.40 end clearance)
MADE = ("sheet", "angle", "print")
ALSO = ("MB_standoffs_M3x8",)     # bought, but they are what holds the board tray to the floor
MULTI_OK = {"PT01c_pcb_shims"}    # a print plate of three loose shims, on purpose


def _bb_gap_ok(a, b, tol):
    return (a.min.X <= b.max.X + tol and b.min.X <= a.max.X + tol and a.min.Y <= b.max.Y + tol and
            b.min.Y <= a.max.Y + tol and a.min.Z <= b.max.Z + tol and b.min.Z <= a.max.Z + tol)


def one_piece(parts, waterjet_dir):
    split = []
    for p in parts:
        if p.kind not in MADE:
            continue
        for i, s in enumerate(p.solids):
            n = len(s.solids())
            if n != 1:
                split.append(f"{p.name}[{i}] is {n} pieces")
        ps = p.extra.get("print_solid") if p.extra else None
        if ps is not None and len(ps.solids()) != 1 and p.name not in MULTI_OK:
            split.append(f"{p.name} print file is {len(ps.solids())} pieces")
    outlines = {}
    for fn in sorted(glob.glob(os.path.join(waterjet_dir, "S[0-9][0-9]_*.dxf"))):
        n = sum(1 for e in ezdxf.readfile(fn).modelspace() if e.dxf.layer.upper().startswith("CUT_OUTSIDE"))
        outlines[os.path.splitext(os.path.basename(fn))[0]] = n
    split += [f"{k} flat has {n} outside contours" for k, n in outlines.items() if n != 1]
    return dict(split=split, flats=len(outlines))


def contacts(parts):
    nodes = []
    for p in parts:
        if p.kind in MADE or p.name in ALSO:
            for i, s in enumerate(p.solids):
                nodes.append((f"{p.name}[{i}]" if len(p.solids) > 1 else p.name, s, s.bounding_box()))
    adj = {n[0]: set() for n in nodes}
    for i in range(len(nodes)):
        for j in range(i + 1, len(nodes)):
            a, b = nodes[i], nodes[j]
            if not _bb_gap_ok(a[2], b[2], TOUCH):
                continue
            if a[1].distance_to(b[1]) <= TOUCH:
                adj[a[0]].add(b[0])
                adj[b[0]].add(a[0])
    seen, groups = set(), []
    for start in adj:
        if start in seen:
            continue
        stack, comp = [start], []
        seen.add(start)
        while stack:
            k = stack.pop()
            comp.append(k)
            for m in adj[k] - seen:
                seen.add(m)
                stack.append(m)
        groups.append(sorted(comp))
    groups.sort(key=len, reverse=True)
    return dict(parts=len(nodes), contacts=sum(len(v) for v in adj.values()) // 2,
                isolated=sorted(k for k, v in adj.items() if not v),
                groups=len(groups), detached=[g for g in groups[1:]],
                neighbours={k: sorted(v) for k, v in adj.items()})


if __name__ == "__main__":
    import chassis as CH
    parts, _ = CH.build()
    here = os.path.dirname(os.path.abspath(__file__))
    op = one_piece(parts, os.path.join(here, "cut", "waterjet"))
    ct = contacts(parts)
    print("one piece:", op)
    print({k: ct[k] for k in ("parts", "contacts", "isolated", "groups", "detached")})
    for k, v in sorted(ct["neighbours"].items(), key=lambda kv: len(kv[1])):
        print(f"  {len(v):2d}  {k}: {', '.join(v)}")
