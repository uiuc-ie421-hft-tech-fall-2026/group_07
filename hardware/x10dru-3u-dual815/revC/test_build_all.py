"""Fault injection: the checker must catch each injected design mistake (ported from the KVM16 chassis'
tools/test_build.py).

    python test_build_all.py

Each fault rewrites one assignment in a temporary copy of params.py, runs `build_all.py --checks-only`
there (arithmetic + waterjet DFM checks, about 15 s; nothing in this folder is written), and asserts
that the named check fails. A fault whose check already fails on the unmodified design is reported as
"baseline" instead of as a pass, so a failing baseline can't hide a blind check.
"""
from __future__ import annotations
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))

# name: (params.py assignments to override, the check that must fail; "DFM <rule>" for a waterjet rule)
FAULTS = {
    "chassis too wide for the rack (over the outside screw heads)": ({"W": "448.0"}, "rack_width_over_outside_heads"),
    "ear angle wall too thick for the rail opening": ({"AT": "4.8"}, "rack_width_behind_ears"),
    "rack slot runs off the ear face edge": ({"EAR_SLOT": "(14.0, 6.6)"}, "eia_slot_web_to_ear_edge"),
    "rack slot cut into the ear heel leg": ({"EAR_SLOT": "(16.0, 6.6)"}, "eia_slot_clear_of_ear_heel"),
    "body taller than 3U with its heads": ({"H": "133.0"}, "height_incl_heads"),
    "lid too low for the coolers": ({"IHS_ABOVE_PCB": "10.0"}, "cooler_to_lid_clearance"),
    "trays too wide for the lanes": ({"TRAY_W": "107.6"}, "tray_side_clearance"),
    "fastener holes below the smallest pierce": ({"HOLE_D": "1.2"}, "DFM min_hole"),
    "tab slots narrower than the jet can pierce": ({"TAB_SLOT_W": "1.2"}, "DFM min_hole"),
    # fabrication effort (Rev C.2)
    "third tap size (M5 ear screws)": ({"EAR_BOLT_M": "5"}, "fab_tap_sizes"),
    "printed skid taller than the PSU underside": ({"PSU_SKID_GAP": "-0.2"}, "psu_on_skid_gap"),
    "skid peg pokes out under the floor": ({"PSU_SKID_PEG": "(3.0, 0.9)"}, "psu_skid_peg_inside_floor"),
    "skid peg too fat for the floor hole": ({"PSU_SKID_PEG": "(3.3, 0.6)"}, "psu_skid_peg_in_hole"),
    "printed part larger than the bed": ({"FAB_PRINT_BED": "150.0"}, "fab_printed_parts_fit_bed"),
    "more tapped holes than allowed": ({"FAB_MAX_TAPPED_HOLES": "50"}, "fab_tapped_holes"),
    "a hardware item more than allowed": ({"FAB_MAX_HW_TYPES": "14"}, "fab_hardware_types"),
    "card clamp too hot for PETG": ({"PRINT_SERVICE_C": '{"P05": 55.0, "P06": 62.0, "P09": 70.0}'}, "print_heat_margin_P06"),
    "card clamp nut proud of its pocket": ({"CARD_CLAMP": "dict(w=11.0, depth=5.0, web=2.0, end=4.0, floor_clr=0.2)"},
                                           "card_clamp_nut_captive"),
    # Rev C.5 NVMe card in the low-profile slot, P09 clamp-duct
    "NVMe hood roof down onto the card": ({"NVME_DUCT": "dict(wall=1.6, roof=2.0, clr=0.3, chimney_z=65.0, chimney_d=6.0, "
        "mouth=0.0)"}, "nvme_duct_to_card"),
    "NVMe hood chimney below the vent rows": ({"NVME_DUCT": "dict(wall=1.6, roof=2.0, clr=1.0, chimney_z=47.0, "
        "chimney_d=6.0, mouth=0.0)"}, "nvme_duct_exit_to_inlet"),
    "NVMe hood in PETG-GF (card exhaust too hot)": ({"PRINT_MATERIAL": '{"P05": "PETG", "P06": "PETG-GF", '
        '"P07": "PA612-CF", "P08": "PA612-CF", "P09": "PETG-GF"}'}, "print_heat_margin_P09"),
    # Rev C.4 printed build option (VARIANT is overridden like any other assignment)
    "printed cage web too thick for the M3x5": ({"VARIANT": '"printed"', "PSU_CAGE": "dict(top=2.0, side=1.2, div=2.2, "
        "guide=1.6, clr=0.4, web=2.0, skin_gap=0.1, block_z0=20.0, screw_dy=(45.0, 150.0))"}, "psu_cage_thread_past_nut"),
    "printed cage wall onto the board edge": ({"VARIANT": '"printed"', "PSU_CAGE": "dict(top=2.0, side=1.8, div=2.2, "
        "guide=1.6, clr=0.4, web=1.2, skin_gap=0.1, block_z0=20.0, screw_dy=(45.0, 150.0))"}, "psu_cage_left_wall_to_board"),
}


def _copy_tree(dst):
    """The sources build_all needs, laid out as in the repo (chassis.py reads ../rear-module)."""
    rc = os.path.join(dst, "revC")
    os.makedirs(rc)
    for f in os.listdir(HERE):
        if f.endswith(".py"):
            shutil.copy2(os.path.join(HERE, f), rc)
    rm = os.path.join(os.path.dirname(HERE), "rear-module")
    os.makedirs(os.path.join(dst, "rear-module"))
    shutil.copy2(os.path.join(rm, "rear_dimensions.json"), os.path.join(dst, "rear-module"))
    return rc


def _override(path, assigns):
    with open(path, encoding="utf-8", newline="") as f:
        s = f.read()
    for name, value in assigns.items():
        s, n = re.subn(rf"(?m)^{re.escape(name)}\s*=[^\n#]*", f"{name} = {value}  ", s, count=1)
        assert n == 1, f"no top-level assignment for {name} in params.py"
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(s)


def run(assigns):
    """Failing check names (plus 'DFM <rule>' entries) for the design with these overrides; None if it crashed."""
    with tempfile.TemporaryDirectory(prefix="revc_fault_") as tmp:
        rc = _copy_tree(tmp)
        _override(os.path.join(rc, "params.py"), assigns)
        env = dict(os.environ, OPENBLAS_NUM_THREADS="1", REVC_WORKERS="1")
        r = subprocess.run([sys.executable, os.path.join(rc, "build_all.py"), "--checks-only"], cwd=rc, env=env,
                           capture_output=True, text=True)
    line = next((l for l in r.stdout.splitlines() if l.startswith("CHECKS_JSON ")), None)
    if line is None:
        tail = (r.stderr or r.stdout).strip().splitlines()[-1:] or ["no output"]
        return None, tail[0]
    d = json.loads(line[len("CHECKS_JSON "):])
    failed = set(d["failed"]) | {"DFM " + x.split(" ", 1)[1] for x in d["dfm"]}
    return failed, d


def main():
    base, _ = run({})
    if base is None:
        print("FAIL: the unmodified design does not build")
        return 1
    print(f"baseline failing: {sorted(base) or 'none'}")
    bad = 0
    for name, (assigns, target) in FAULTS.items():
        if target in base:
            print(f"  BASELINE  {name}: '{target}' already fails without the fault")
            continue
        got, info = run(assigns)
        if got is None:
            print(f"  CRASH     {name}: {info}")
            bad += 1
        elif target in got:
            print(f"  caught    {name}: {target}")
        else:
            print(f"  MISSED    {name}: '{target}' passed (failing: {sorted(got - base) or 'nothing new'})")
            bad += 1
    print(f"{len(FAULTS) - bad} of {len(FAULTS)} faults caught or baseline" if not bad else f"FAIL: {bad} fault(s) not caught")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
