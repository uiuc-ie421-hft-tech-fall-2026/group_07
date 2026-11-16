"""Can Rev C actually be assembled?  Three checks on the real solids:

1. Static interference (in build_all.py): no two installed parts overlap.
2. Fastener clearance: every screw head / nut / thread tip envelope is free of all parts.
3. Insertion paths: the WHOLE BUILD.md sequence from the bare floor up.  Every part is moved
   along its insertion direction from outside to its final position and must not hit
   anything already installed at any step (steps finer than the thinnest obstacle).
"""
from __future__ import annotations
from build123d import Location, Vector
from params import *            # noqa: F401,F403
import sled as SL

TOL = 0.05                      # mm^3 below which an intersection is a touch


def _bb(s):
    return s.bounding_box()


def _overlap(a, b, tol=0.01):
    return (a.min.X < b.max.X - tol and b.min.X < a.max.X - tol and a.min.Y < b.max.Y - tol and
            b.min.Y < a.max.Y - tol and a.min.Z < b.max.Z - tol and b.min.Z < a.max.Z - tol)


def _vol(a, b):
    try:
        r = a & b
        return 0.0 if r is None else r.volume     # build123d returns None for an empty result
    except Exception:           # noqa: BLE001
        return float("nan")


def fastener_check(parts):
    env = next(p for p in parts if p.kind == "env").solids
    obst = [(p.name, s, _bb(s)) for p in parts if p.collide for s in p.solids]
    hits = []
    for k, e in enumerate(env):
        be = _bb(e)
        for (n, s, bs) in obst:
            if _overlap(be, bs):
                v = _vol(e, s)
                if not v <= TOL:
                    c = be.center()
                    hits.append(dict(envelope=k, at=[round(c.X, 1), round(c.Y, 1), round(c.Z, 1)], hits=n,
                                     volume_mm3=round(v, 3)))
    return dict(envelopes=len(env), conflicts=hits)


def sweep(moving, direction, distance, step, obstacles):
    """moving: [(name, solid)] translated by -direction*distance .. 0.  First hit or None."""
    d = Vector(*direction).normalized()
    n = max(1, int(round(distance / step)))
    mv = [(nm, s, _bb(s)) for nm, s in moving]
    for k in range(n + 1):
        off = d * (-(distance - k * distance / n))
        for (nm, s, bs) in mv:
            bmin, bmax = bs.min + off, bs.max + off
            for (on, os_, ob) in obstacles:
                if (bmin.X < ob.max.X - 0.01 and ob.min.X < bmax.X - 0.01 and bmin.Y < ob.max.Y - 0.01 and
                        ob.min.Y < bmax.Y - 0.01 and bmin.Z < ob.max.Z - 0.01 and ob.min.Z < bmax.Z - 0.01):
                    v = _vol(s.moved(Location(off)), os_)
                    if not v <= TOL:
                        return dict(part=nm, hit=on, offset_mm=round(distance - k * distance / n, 1),
                                    volume_mm3=round(v, 2))
    return None


def insertion_check(parts, uniq):
    """The WHOLE BUILD.md sequence (Rev C.1), from the bare floor and skins up.  Every part is
    moved in along its real direction and must not hit anything already installed.  Returns
    the step list; a final step reports any part that no step installed."""
    import chassis as CH
    by = {}
    for p in parts:
        by.setdefault(p.name, p)
    names_all = [p.name for p in parts if p.collide]
    installed, done = [], set()
    steps = []

    def solids_of(names):
        return [(nm, s) for nm in names for s in by[nm].solids]

    def install_solids(pairs):
        installed.extend((nm, s, _bb(s)) for nm, s in pairs)

    def install(names):
        install_solids(solids_of(names))
        done.update(names)

    def run(label, pairs, direction, distance, step, extra_offset=None):
        mv = [(nm, s.moved(Location(extra_offset)) if extra_offset else s) for nm, s in pairs]
        res = sweep(mv, direction, distance, step, installed)
        steps.append(dict(step=label, ok=res is None, first_hit=res))
        return res

    def do(label, names, direction, distance, step, extra_offset=None):
        names = [n for n in names if n in by]
        run(label, solids_of(names), direction, distance, step, extra_offset)
        install(names)

    pick = lambda *pre: [n for n in by if n.startswith(pre) and by[n].collide]
    install(["S01_floor_pan", "S04_side_skin_L", "S04_side_skin_R"])
    do("1 skin posts A06/A07 lowered", pick("A06_", "A07_"), (0, 0, -1), 60, 1.0)
    do("2 BP posts A05 + bridge A04 lowered", pick("A05_", "A04_"), (0, 0, -1), 60, 1.0)
    do("3 A11 clips (A04 ends, post feet)", pick("A11_clip_A04", "A11_clip_post"), (0, 0, -1), 40, 0.7)
    # 4: backplanes row by row: clips below the row slide in from the front, then the board drops
    clips = by["S15_BP_clip"].solids
    nz = len(CH._bp_clip_z())
    bps = by["BPN-SAS-815TQ_envelope"].solids
    for r in range(NR + 1):
        row = [("S15_BP_clip", s) for k, s in enumerate(clips) if k % nz == r]
        run(f"4.{r}a clips at gap {r} slid in from the front (screwed before the next board)", row, (0, 1, 0), 30, 0.5)
        install_solids(row)
        if r < NR:
            run(f"4.{r}b backplane row {r} lowered", [("BPN-SAS-815TQ_envelope", bps[r])], (0, 0, -1), 140, 1.0)
            install_solids([("BPN-SAS-815TQ_envelope", bps[r])])
    done.update(["S15_BP_clip", "BPN-SAS-815TQ_envelope"])
    do("5 dividers lowered, bottom tabs into floor slots", pick("S09_", "S10_", "S11_"), (0, 0, -1), 120, 1.0)
    do("6 roof lowered over the divider top tabs", ["S08_cage_roof"], (0, 0, -1), 60, 0.7)
    do("7 front band lowered onto the roof", ["S07_front_band"], (0, 0, -1), 40, 0.7)
    do("8 front top rails A01 lowered", pick("A01_"), (0, 0, -1), 40, 0.7)
    do("9 rack ears from the sides", ["A09_rack_ear_L"], (1, 0, 0), 30, 1.0)
    do("9b right rack ear from the side", ["A09_rack_ear_R"], (-1, 0, 0), 30, 1.0)
    do("10 control bracket from behind the band", ["A10_control_bracket"], (0, -1, 0), 30, 0.7)
    do("11 fan wall lowered, tabs into floor slots", ["S12_fan_wall"], (0, 0, -1), 60, 0.7)
    do("12 fans lowered behind the fan wall", ["NF-A12x25_PWM"], (0, 0, -1), 140, 2.0)
    do("13 PSU skids", pick("S17"), (0, 0, -1), 30, 0.5)
    do("14 PSU divider lowered, tabs into floor slots", ["S13_PSU_divider"], (0, 0, -1), 60, 0.7)
    do("15 PSU cage top lowered over the divider tongues", ["S14_PSU_cage_top"], (0, 0, -1), 60, 0.7)
    do("16 rear panel lowered", ["S06_rear_panel"], (0, 0, -1), 60, 1.0)
    do("17 motherboard lowered 6 mm forward of its seat", ["MB_X10DRU-XLL_envelope"], (0, 0, -1), 140, 1.0,
       extra_offset=(0, -6.0, 0))
    steps[-1]["step"] = "17 motherboard lowered 6 mm forward of its seat"
    installed[:] = [o for o in installed if o[0] != "MB_X10DRU-XLL_envelope"]
    do("17b motherboard slid back 6 mm into the I/O cut-outs", ["MB_X10DRU-XLL_envelope"], (0, 1, 0), 6, 0.5)
    do("18 risers + PCIe cards lowered", ["PCIe_card_envelopes"], (0, 0, -1), 140, 1.0)
    do("19 DIMMs", ["DDR4_RDIMM_envelopes"], (0, 0, -1), 140, 2.0)
    do("20 rear top rail A03 + its clips", pick("A03_", "A11_clip_A03"), (0, 0, -1), 60, 0.7)
    do("21 coolers lowered onto the CPUs", ["NH-D9DX_i4_3U_envelope"], (0, 0, -1), 140, 2.0)
    do("22 PSUs slid in from the rear over the skids", ["PWS-751P-1R_envelope"], (0, -1, 0), 215, 2.0)
    do("23 lid assembly (with A02 stiffeners) lowered", ["S05_lid"] + pick("A02_"), (0, 0, -1), 120, 0.7)
    # 24: every sled slides in from the front with its handle open, the others in place
    sled_obst_names = ("P0", "HDD")
    base = [o for o in installed if not o[0].startswith(sled_obst_names)]
    body, hopen = uniq["body"], SL.handle(SL.HANDLE_MAX_DEG)
    lat, spn, drv = uniq["latch"], uniq["spine"], SL.drive_envelope()
    hclosed = uniq["handle"]
    sled_fail = []
    for r in range(NR):
        for k in range(NL):
            loc = Location((lane_x(k), 0.0, ROW_BASE[r]))
            others = []
            for rr in range(NR):
                for kk in range(NL):
                    if (rr, kk) != (r, k) and abs(rr - r) <= 1 and abs(kk - k) <= 1:
                        lo = Location((lane_x(kk), 0.0, ROW_BASE[rr]))
                        for nm, s in (("P01", body), ("P02", hclosed), ("P03", lat), ("P04", spn), ("HDD", drv)):
                            sm = s.moved(lo)
                            others.append((f"{nm}[{rr},{kk}]", sm, _bb(sm)))
            mv = [(f"sled[{r},{k}]", s.moved(loc)) for s in (body, hopen, lat, spn, drv)]
            res = sweep(mv, (0, 1, 0), 180, 5.0, base + others)
            if res:
                sled_fail.append(res)
    steps.append(dict(step="24 all 12 sleds slid in from the front (handle open)", ok=not sled_fail,
                      first_hit=sled_fail[0] if sled_fail else None, failures=len(sled_fail)))
    done.update(n for n in by if n.startswith(("P0", "HDD")))
    missing = [n for n in names_all if n not in done]
    steps.append(dict(step="25 every part installed by some step", ok=not missing, first_hit=missing or None))
    return steps
