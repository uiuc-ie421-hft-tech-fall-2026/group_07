"""The checker must pass the design and catch each injected mistake.  Run: python tools/test_build.py"""
import copy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build  # noqa: E402

BASE = build.load()


def failures(mutate):
    d = copy.deepcopy(BASE)
    mutate(d)
    ck, _ = build.run(d)
    return [c["check"] for c in ck.failed]


def find(lst, id_):
    return next(i for i in lst if i.get("id") == id_)


def swap_selector_bits(d):
    by_net = {m["net"]: m for m in d["gpio"]["map"]}
    for key in ("pin", "bcm"):
        by_net["S2"][key], by_net["S3"][key] = by_net["S3"][key], by_net["S2"][key]


FAULTS = {
    "unique, valid selector pins swapped relative to PCB J1": swap_selector_bits,
    "VGA pitch too tight for the plug hoods":
        lambda d: d["panels"]["1U_rear"][2]["array"].update(pitch=21.5),
    "fan grille runs into the 1U lid flange":
        lambda d: d["panel_types"]["FAN40"].update(cut=[39, 39]),
    "rear module pushed into the keystone/DC column":
        lambda d: find(d["floor"]["common"], "B3").update(y=440),
    "Pi moved on top of the BMC board":
        lambda d: find(d["floor"]["common"], "PI4").update(x=310),
    "switch board too tall for the 2U lid":
        lambda d: find(d["floor"]["2U"], "BMC_SWITCH").update(h=45),
    "2U kept on 802.3at":
        lambda d: d["power"]["variants"]["2U"].update(poe_class="at-4"),
    "1U aux adapter undersized":
        lambda d: d["power"]["variants"]["1U"].update(aux_adapter_a=1.0),
    "Pi powered peripherals exceed the header feed":
        lambda d: find(d["power"]["loads"], "PI4").update(W=12.0),
    "two nets on one GPIO":
        lambda d: next(m for m in d["gpio"]["map"] if m["net"] == "S3").update(bcm=23, pin=16),
    "fan PWM on a non-PWM pin":
        lambda d: next(m for m in d["gpio"]["map"] if m["net"] == "FAN1_PWM").update(bcm=25, pin=22),
    "enable on a boot-pull-up pin (BCM5-8 are pulled high)":
        lambda d: [m.update(bcm=8, pin=24) for m in d["gpio"]["map"] if m["net"] == "EN_OUT"] and
        [m.update(bcm=20, pin=38) for m in d["gpio"]["map"] if m["net"] == "FAN2_TACH"],
    "wrong physical pin for a BCM line":
        lambda d: next(m for m in d["gpio"]["map"] if m["net"] == "S0").update(pin=30),
    "chassis too wide for the rack":
        lambda d: d["chassis"].update(width_ext=452),
    "lid vent field over a VGA module":
        lambda d: d["lid"]["vents"]["1U"][0].update(y=200),
    "lid slots wide enough to drop an M3 screw":
        lambda d: d["lid"].update(slot_w=3.5),
    "lid vent into the side-return speed nuts":
        lambda d: d["lid"]["vents"]["2U"][1].update(w=125),
    "lid returns not notched past the ear legs":
        lambda d: d["lid"].update(ear_notch_y=15),
    "ear angle leg too long for a 19 in panel":
        lambda d: d["stock"]["angle"].update(leg=25.4),
    "1U too tall":
        lambda d: d["chassis"]["variants"]["1U"].update(height_ext=44.5),
    # waterjet and fold rules (revC Rev C.1 rules, tools/flats.py)
    "lid return too short for its screw slot":
        lambda d: d["lid"].update(return_h=9.0),
    "panels flush with the floor edge: no web outside the tab slots":
        lambda d: d["chassis"].update(panel_setback=0.8),
    "fan screw holes cut into the grille":
        lambda d: d["panel_types"]["FAN40"]["shape"].update(hole_pitch=24),
    "DE-15 jackscrew holes run into the D cut":
        lambda d: d["panel_types"]["VGA_V"]["shape"].update(hole_pitch=22.0),
    "tab slot narrower than the jet pierces":
        lambda d: d["fab"].update(tab_slot_w=1.2),
    "only one 24x36 sheet in stock":
        lambda d: d["fab"].update(sheet_catalog=[["24x36", 609.6, 914.4, 36.98, 1]]),
    "ear bolt slot too close to the panel fold":
        lambda d: d["chassis"].update(panel_flange=10.0),
    "rack slot past the ear-leg edge":
        lambda d: d["rack"].update(hole_slot=[11.0, 6.6]),
}


def main():
    carrier = build.load(build.ROOT / "pcb" / "design.json")
    selector = build.load(build.ROOT.parent / "usb-16in" / "design.json")
    power = next(part["pins"] for part in selector["parts"] if part["ref"] == "J19")
    power["1"], power["2"] = power["2"], power["1"]
    ck = build.Checks()
    build.check_usb_harness(carrier, selector, ck)
    assert len(ck.failed) == 2, "both reversed power contacts must fail"
    print("caught: reversed selector power cable at J19")
    base = failures(lambda d: None)
    assert not base, f"design should pass: {base}"
    bad = []
    for name, mutate in FAULTS.items():
        f = failures(mutate)
        print(f"{'caught' if f else 'MISSED'}: {name} -> {f[:2]}")
        if not f:
            bad.append(name)
    if bad:
        print(f"{len(bad)} injected faults were not caught")
        return 1
    print(f"all {len(FAULTS) + 1} injected faults caught")
    return 0


if __name__ == "__main__":
    sys.exit(main())
