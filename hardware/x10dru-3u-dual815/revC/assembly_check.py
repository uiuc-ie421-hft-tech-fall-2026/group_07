"""Can Rev C actually be assembled?  Three checks on the real solids:

1. Static interference (in build_all.py): no two installed parts overlap.
2. Fastener clearance: every screw head / nut / thread tip envelope is free of all parts.
3. Insertion paths: the WHOLE BUILD.md sequence from the bare floor up.  Every part is moved
   along its insertion direction from outside to its final position and must not hit
   anything already installed at any step (steps finer than the thinnest obstacle).
"""
from __future__ import annotations
import sys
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


def sweep(moving, direction, distance, step, obstacles, k0=0, k1=None):
    """moving: [(name, solid)] translated by -direction*distance .. 0.  First hit or None.
    k0..k1 limits the positions tried (a chunk of the sweep, for the parallel run)."""
    d = Vector(*direction).normalized()
    n = max(1, int(round(distance / step)))
    mv = [(nm, s, _bb(s)) for nm, s in moving]
    for k in range(k0, n + 1 if k1 is None else min(k1, n) + 1):
        off = d * (-(distance - k * distance / n))
        for (nm, s, bs) in mv:
            bmin, bmax = bs.min + off, bs.max + off
            for (on, os_, ob) in obstacles:
                if (bmin.X < ob.max.X - 0.01 and ob.min.X < bmax.X - 0.01 and bmin.Y < ob.max.Y - 0.01 and
                        ob.min.Y < bmax.Y - 0.01 and bmin.Z < ob.max.Z - 0.01 and ob.min.Z < bmax.Z - 0.01):
                    v = _vol(s.moved(Location(off)), os_)
                    if not v <= TOL:
                        return dict(part=nm, hit=on, offset_mm=round(distance - k * distance / n, 1),
                                    volume_mm3=round(v, 2), k=k)
    return None


def _n_positions(task):
    return max(1, int(round(task["distance"] / task["step_"]))) + 1


def plan_insertion(parts, uniq):
    """The WHOLE BUILD.md sequence (Rev C.1), from the bare floor and skins up, as a list of sweep
    tasks: every part is moved in along its real direction against everything installed BEFORE
    it.  No booleans run here, so the plan is cheap and identical in every worker process."""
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

    def run(label, pairs, direction, distance, step, extra_offset=None, group=None):
        mv = [(nm, s.moved(Location(extra_offset)) if extra_offset else s) for nm, s in pairs]
        steps.append(dict(step=label, group=group or label, mv=mv, direction=direction, distance=distance,
                          step_=step, obst=list(installed)))

    def do(label, names, direction, distance, step, extra_offset=None):
        names = [n for n in names if n in by]
        if not names:                     # a part of the other build option (params.VARIANT)
            return
        run(label, solids_of(names), direction, distance, step, extra_offset)
        install(names)

    pick = lambda *pre: [n for n in by if n.startswith(pre) and by[n].collide]
    install(["S01_floor_pan", "S04_side_skin_L", "S04_side_skin_R"])
    # Rev C.3: the standoffs go on the BARE floor (screws from below, holes drilled flat if M02 is still
    # open), so the loaded chassis is never turned over for them
    do("0 motherboard standoffs screwed to the bare floor from below", ["MB_standoffs_M3x8"], (0, 0, -1), 20, 0.5)
    do("1 skin posts A06/A07 lowered", pick("A06_", "A07_"), (0, 0, -1), 60, 1.0)
    do("1b left rack ear on the skin (lower M4 bolts: nuts inside, reachable only now)", ["A09_rack_ear_L"], (1, 0, 0), 30, 1.0)
    do("1c right rack ear on the skin", ["A09_rack_ear_R"], (-1, 0, 0), 30, 1.0)
    do("2 BP posts A05 + bridge A04 lowered", pick("A05_", "A04_"), (0, 0, -1), 60, 1.0)
    do("3 A11 clips (A04 ends, post feet)", pick("A11_clip_A04", "A11_clip_post"), (0, 0, -1), 40, 0.7)
    # 4: backplanes row by row: clips below the row slide in from the front, then the board drops
    clips = by["S15_BP_clip"].solids
    gaps = [g for g, _ in CH._bp_clip_z()]
    nz = len(gaps)
    bps = by["BPN-SAS-815TQ_envelope"].solids
    for r in range(NR + 1):
        if r in gaps:
            row = [("S15_BP_clip", s) for k, s in enumerate(clips) if gaps[k % nz] == r]
            run(f"4.{r}a clips at gap {r} slid in from the front (screwed before the next board)", row, (0, 1, 0), 30, 0.5)
            install_solids(row)
        if r < NR:
            run(f"4.{r}b backplane row {r} lowered", [("BPN-SAS-815TQ_envelope", bps[r])], (0, 0, -1), 140, 1.0)
            install_solids([("BPN-SAS-815TQ_envelope", bps[r])])
    done.update(["S15_BP_clip", "BPN-SAS-815TQ_envelope"])
    # Rev C.3: fan wall before the dividers, so its bottom tabs and the dividers' are folded under the
    # floor in ONE tip of the chassis (step 5)
    do("4c fan wall lowered over the backplane cables, tabs into floor slots", ["S12_fan_wall"], (0, 0, -1), 60, 0.7)
    do("4d fans lowered behind the fan wall", ["NF-A12x25_PWM"], (0, 0, -1), 140, 2.0)
    do("5 dividers lowered, bottom tabs into floor slots", pick("S09_", "S10_", "S11_"), (0, 0, -1), 120, 1.0)
    do("6 roof lowered over the divider top tabs", ["S08_cage_roof"], (0, 0, -1), 60, 0.7)
    do("7 front band lowered onto the roof", ["S07_front_band"], (0, 0, -1), 40, 0.7)
    do("8 front top rails A01 lowered", pick("A01_"), (0, 0, -1), 40, 0.7)
    do("10 control bracket from behind the band", ["A10_control_bracket"], (0, -1, 0), 30, 0.7)
    do("10 printed control bracket from behind the band (LEDs already pressed in)", ["P08_control_bracket"],
       (0, -1, 0), 30, 0.7)
    do("13 printed PSU skids, pegs into the floor holes", pick("P05"), (0, 0, -1), 30, 0.5)
    do("14 PSU divider + right guide lowered, tabs into floor slots", ["S13_PSU_divider", "S18_PSU_guide_R"], (0, 0, -1), 60, 0.7)
    do("15 PSU cage top lowered over the divider tongues", ["S14_PSU_cage_top"], (0, 0, -1), 60, 0.7)
    do("13 printed PSU cage lowered, pegs into the floor holes (nuts dropped into its slots first)",
       ["P07_PSU_cage"], (0, 0, -1), 60, 0.5)
    do("16 rear panel lowered", ["S06_rear_panel"], (0, 0, -1), 60, 1.0)
    do("17 motherboard lowered 6 mm forward of its seat", ["MB_X10DRU-XLL_envelope"], (0, 0, -1), 140, 1.0,
       extra_offset=(0, -6.0, 0))
    installed[:] = [o for o in installed if o[0] != "MB_X10DRU-XLL_envelope"]
    do("17b motherboard slid back 6 mm into the I/O cut-outs", ["MB_X10DRU-XLL_envelope"], (0, 1, 0), 6, 0.5)
    do("18 risers + PCIe cards lowered (the NVMe card on the low-profile riser)",
       ["RSC-R1UW-E8R_envelope", "PCIe_card_envelopes", "NVMe_Intel_AIC_envelope"], (0, 0, -1), 140, 1.0)
    do("18b printed card clamps lowered behind the board edge onto the card brackets", pick("P06"), (0, 0, -1), 60, 0.5)
    do("18c P09 clamp-duct lowered over the NVMe card, its bar onto the LP bracket", pick("P09"), (0, 0, -1), 60, 0.5)
    do("19 DIMMs", ["DDR4_RDIMM_envelopes"], (0, 0, -1), 140, 2.0)
    do("20 rear top rail A03 + its clips", pick("A03_", "A11_clip_A03"), (0, 0, -1), 60, 0.7)
    do("21 coolers lowered onto the CPUs", ["NH-D9DX_i4_3U_envelope"], (0, 0, -1), 140, 2.0)
    do("22 PSUs slid in from the rear over the skids", ["PWS-751P-1R_envelope"], (0, -1, 0), 215, 2.0)
    do("23 lid assembly (with A02 stiffeners) lowered", ["S05_lid"] + pick("A02_"), (0, 0, -1), 120, 0.7)
    # 24: every Supermicro tray (with its drive) slides in from the front with its handle open
    # (hook retracted), the neighbouring trays in place and latched
    tray_obst_names = ("TRAY", "HDD")
    base = [o for o in installed if not o[0].startswith(tray_obst_names)]
    topen, tclosed, drv = uniq["tray_open"], uniq["tray"], uniq["drive"]
    for r in range(NR):
        for k in range(NL):
            loc = Location((lane_x(k), 0.0, ROW_BASE[r]))
            others = []
            for rr in range(NR):
                for kk in range(NL):
                    if (rr, kk) != (r, k) and abs(rr - r) <= 1 and abs(kk - k) <= 1:
                        lo = Location((lane_x(kk), 0.0, ROW_BASE[rr]))
                        for nm, s in (("TRAY", tclosed), ("HDD", drv)):
                            sm = s.moved(lo)
                            others.append((f"{nm}[{rr},{kk}]", sm, _bb(sm)))
            mv = [(f"tray[{r},{k}]", s.moved(loc)) for s in (topen, drv)]
            steps.append(dict(step=f"tray[{r},{k}]", group="24 all 12 trays slid in from the front (handle open)",
                              mv=mv, direction=(0, 1, 0), distance=TRAY_L + 2.0, step_=2.0,
                              obst=base + others))
    done.update(n for n in by if n.startswith(tray_obst_names))
    missing = [n for n in names_all if n not in done]
    return steps, missing


CHUNK = 4           # sweep positions per parallel work item


def _box6(b):
    return [b.min.X, b.min.Y, b.min.Z, b.max.X, b.max.Y, b.max.Z]


def _cost(t):
    """Booleans each sweep position will need (bounding-box overlaps), computed with numpy."""
    import numpy as np
    n = max(1, int(round(t["distance"] / t["step_"])))
    v_ = Vector(*t["direction"]).normalized()
    d = np.array([v_.X, v_.Y, v_.Z])
    offs = np.array([-(t["distance"] - k * t["distance"] / n) for k in range(n + 1)])[:, None] * d[None, :]
    mv = np.array([_box6(_bb(s)) for _, s in t["mv"]])
    ob = np.array([_box6(o[2]) for o in t["obst"]]) if t["obst"] else np.zeros((0, 6))
    lo = mv[None, :, None, :3] + offs[:, None, None, :]
    hi = mv[None, :, None, 3:] + offs[:, None, None, :]
    hit = ((lo < ob[None, None, :, 3:] - 0.01) & (ob[None, None, :, :3] < hi - 0.01)).all(-1)
    return hit.sum(axis=(1, 2))                # per position


def _chunks(tasks):
    out = []
    for i, t in enumerate(tasks):
        c = _cost(t)
        out += [(i, k0, min(k0 + CHUNK - 1, len(c) - 1), int(c[k0:k0 + CHUNK].sum()) + 1)
                for k0 in range(0, len(c), CHUNK)]
    return out


def _balance(chunks, workers):
    """Longest-processing-time-first: each chunk goes to the least-loaded worker."""
    import heapq
    heap = [(0, w) for w in range(workers)]
    jobs = [[] for _ in range(workers)]
    for ch in sorted(chunks, key=lambda c: -c[3]):
        load, w = heapq.heappop(heap)
        jobs[w].append(ch[:3])
        heapq.heappush(heap, (load + ch[3], w))
    return jobs


def _run_chunks(tasks, chunks):
    res = []
    for (i, k0, k1, *_) in chunks:
        t = tasks[i]
        res.append((i, k0, sweep(t["mv"], t["direction"], t["distance"], t["step_"], t["obst"], k0, k1)))
    return res


def _fingerprint(tasks):
    """Hash of the insertion plan: step labels, positions, obstacle counts and moving-body boxes.
    A worker rebuilds the model from disk; if a source file changed since the parent built its
    plan, the fingerprints differ and the build stops instead of mapping results onto the wrong
    tasks (code review 2026-12-08, H1)."""
    import hashlib, json
    rows = [[t["step"], _n_positions(t), len(t["obst"]), [round(v, 2) for v in _box6(_bb(t["mv"][0][1]))]]
            for t in tasks]
    return hashlib.sha1(json.dumps(rows).encode()).hexdigest()


def _run_parallel(chunks, open_lane, workers, fingerprint):
    """Hand the chunks to `workers` subprocesses (each rebuilds the model and the same plan).
    Every worker is killed and every job file removed if any of them fails (review H2)."""
    import json, subprocess, sys, os, tempfile
    jobs = _balance(chunks, workers)
    procs = []
    here = os.path.dirname(os.path.abspath(__file__))
    with tempfile.TemporaryDirectory(prefix="revc_ins_") as tmp:
        try:
            for w, job in enumerate(jobs):
                if not job:
                    continue
                path = os.path.join(tmp, f"job{w}.json")
                json.dump(dict(open_lane=list(open_lane), chunks=job, fingerprint=fingerprint), open(path, "w"))
                env = dict(os.environ, OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1")
                procs.append((subprocess.Popen([sys.executable, os.path.join(here, "assembly_check.py"), "--worker", path],
                                               cwd=here, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE), path))
            out = []
            for p, path in procs:
                _, err = p.communicate()
                if p.returncode == 3:
                    raise RuntimeError("a source file changed while the build was running (insertion-plan fingerprint "
                                       "mismatch in a worker): rerun build_all.py")
                if p.returncode != 0:
                    raise RuntimeError(f"assembly worker failed: {err.decode(errors='replace')[-800:]}")
                out += [tuple(r) for r in json.load(open(path))["results"]]
            return out
        finally:
            for p, _ in procs:
                if p.poll() is None:
                    p.kill()
                    p.wait()


def insertion_check(parts, uniq, open_lane=(1, 2), workers=None):
    """Run the planned sweeps (in parallel worker processes unless REVC_SERIAL=1 or workers=1) and
    return the step list.  Each sweep reports the hit at its earliest position, exactly as the
    serial run does; a final step reports any part that no step installed."""
    import os
    tasks, missing = plan_insertion(parts, uniq)
    chunks = _chunks(tasks)
    if workers is None:
        workers = 1 if os.environ.get("REVC_SERIAL") else int(os.environ.get("REVC_WORKERS", 0)) or             max(1, min(8, (os.cpu_count() or 2) - 2))   # ~0.5 GB each; REVC_WORKERS=n when memory is short
    results = _run_chunks(tasks, chunks) if workers == 1 else         _run_parallel(chunks, open_lane, workers, _fingerprint(tasks))
    first = {}
    for (i, k0, r) in results:
        if r is not None and (i not in first or r["k"] < first[i]["k"]):
            first[i] = r
    steps, groups = [], {}
    for i, t in enumerate(tasks):
        g = t["group"]
        if g not in groups:
            groups[g] = dict(step=g, ok=True, first_hit=None, failures=0)
            steps.append(groups[g])
        if i in first:
            groups[g]["failures"] += 1
            if groups[g]["ok"]:
                groups[g]["ok"], groups[g]["first_hit"] = False, {k: v for k, v in first[i].items() if k != "k"}
    for st in steps:
        if not st["step"].startswith("24 "):
            st.pop("failures")
    steps.append(dict(step="25 every part installed by some step", ok=not missing, first_hit=missing or None))
    return steps


if __name__ == "__main__" and len(sys.argv) > 2 and sys.argv[1] == "--worker":
    import json
    import chassis as CH
    job = json.load(open(sys.argv[2]))
    parts_, uniq_ = CH.build(open_lane=tuple(job["open_lane"]))
    tasks_, _ = plan_insertion(parts_, uniq_)
    if job.get("fingerprint") and job["fingerprint"] != _fingerprint(tasks_):
        sys.exit(3)                 # the sources changed since the parent planned: results would not line up
    res_ = _run_chunks(tasks_, [tuple(c) for c in job["chunks"]])
    job["results"] = res_
    json.dump(job, open(sys.argv[2], "w"), default=str)
