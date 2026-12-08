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


FAULTS = {
    "VGA pitch too tight for the plug hoods":
        lambda d: d["panels"]["1U_rear"][0]["array"].update(pitch=21.5),
    "fan grille runs into the 1U lid flange":
        lambda d: d["panel_types"]["FAN40"].update(cut=[39, 39]),
    "USB selector board collides with the keystone patch":
        lambda d: find(d["floor"]["common"], "USB16").update(x=6.7, y=20),
    "Pi moved on top of the BMC board":
        lambda d: find(d["floor"]["common"], "PI4").update(x=310),
    "switch board too tall for the 2U lid":
        lambda d: find(d["floor"]["2U"], "SWITCH24").update(h=45),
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
    "1U too tall":
        lambda d: d["chassis"]["variants"]["1U"].update(height_ext=44.5),
}


def main():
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
    print(f"all {len(FAULTS)} injected faults caught")
    return 0


if __name__ == "__main__":
    sys.exit(main())
