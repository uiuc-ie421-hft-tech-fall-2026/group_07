"""Electrical source and provisional placement for the four-input shop draft.

Only the source manifest is authoritative for electrical pin assignments. Board
dimensions, harness construction, stackup, and signal integrity remain unqualified.
No component has a plated through-hole pad; mounting holes are non-plated.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIBRARY = "VGA_Switch4"
parts = []


def pad(n, x, y, w, h, kind="smd", drill=0, shape="rect"):
    return dict(num=str(n), x=x, y=y, w=w, h=h, kind=kind,
                drill=drill, shape=shape)


def part(ref, value, mpn, fp, group, x, y, pins, pads, body, rotation=0):
    p = dict(ref=ref, value=value, mpn=mpn, footprint=LIBRARY + ":" + fp,
             group=group, x=x, y=y, rotation=rotation,
             pins={str(k): dict(name=v[0], net=v[1],
                               type=v[2] if len(v) > 2 else "passive")
                   for k, v in pins.items()}, pads=pads, body=body)
    parts.append(p)
    return p


def two(ref, value, mpn, fp, group, x, y, nets, spacing=1.9,
        w=1.2, h=1.4, rotation=0):
    return part(ref, value, mpn, fp, group, x, y,
                {1: ("1", nets[0]), 2: ("2", nets[1])},
                [pad(1, -spacing / 2, 0, w, h),
                 pad(2, spacing / 2, 0, w, h)],
                [-spacing / 2 - .8, -1, spacing / 2 + .8, 1], rotation)


def wire_pads(count, w=2, h=3, pitch=3.2, order=None):
    """Top SMT solder lands; sequence can be rearranged without changing pin IDs."""
    order = order or list(range(1, count + 1))
    assert sorted(order) == list(range(1, count + 1))
    return [pad(number, (index - (count - 1) / 2) * pitch, 0, w, h)
            for index, number in enumerate(order)]


SIGNAL_PINS = {1: "R", 2: "G", 3: "B", 12: "SDA", 13: "HS",
               14: "VS", 15: "SCL"}
SIGNALS = ["R", "G", "B", "HS", "VS", "SCL", "SDA"]
RETURN_PINS = {5, 6, 7, 8, 10, 16}
port_centers = [(27, 15), (27, 55), (27, 105), (27, 145), (133, 80)]
for index, (x, y) in enumerate(port_centers, 1):
    prefix = f"I{index}" if index < 5 else "OUT"
    names = {4: "RESERVED", 5: "GND", 6: "R_RTN", 7: "G_RTN",
             8: "B_RTN", 9: "+5V", 10: "SYNC_RTN", 11: "RESERVED", 16: "SHELL"}
    pins = {i: (SIGNAL_PINS.get(i, names.get(i, "")),
                f"{prefix}_{SIGNAL_PINS[i]}" if i in SIGNAL_PINS else
                "GND" if i in RETURN_PINS else
                "5V_FUSED" if index == 5 and i == 9 else None)
            for i in range(1, 17)}
    p = part(f"J{index}", f"VGA {'IN ' + str(index) if index < 5 else 'OUT'} HARNESS",
             "CUSTOM-PANEL-HD15-HARNESS-TBD", "WirePads_1x16_P3.2_1.6x2.8",
             "inputs" if index < 5 else "output", x, y, pins,
             wire_pads(16, 1.6, 2.8), [-24.8, -1.4, 24.8, 1.4])
    p["assembly_note"] = ("Remote panel HD15 socket via short shielded harness. "
                          "Land numbering is electrical pin identity, not socket mating view. "
                          "16 is shell/drain ground; insulate unused 4, 9 (inputs only), 11.")
    for channel, signal in enumerate(SIGNALS):
        diode = two(f"D{(index - 1) * 7 + channel + 1}", "PESD5V0F1BL-Q",
                    "PESD5V0F1BL-QYL", "SOD882", "esd",
                    x - 9 + channel * 3, y + 6,
                    (f"{prefix}_{signal}", "GND"), .8, .5, .65, 90)
        diode["body"] = [-.5, -.3, .5, .3]

SW_NAMES = {1: "SEL", 2: "S1A", 3: "S2A", 4: "DA", 5: "S1B", 6: "S2B",
            7: "DB", 8: "GND", 9: "DC", 10: "S2C", 11: "S1C", 12: "DD",
            13: "S2D", 14: "S1D", 15: "~{EN}", 16: "VCC"}
MUX_CHANNEL_PINS = [(2, 3, 4), (5, 6, 7), (11, 10, 9), (14, 13, 12)]
stages = [
    (67, 30, "I1", "I2", "PAIR_A", "SEL_A", SIGNALS[:4]),
    (67, 55, "I1", "I2", "PAIR_A", "SEL_A", SIGNALS[4:] + [None]),
    (67, 110, "I3", "I4", "PAIR_B", "SEL_A", SIGNALS[:4]),
    (67, 135, "I3", "I4", "PAIR_B", "SEL_A", SIGNALS[4:] + [None]),
    (107, 60, "PAIR_A", "PAIR_B", "OUT", "SEL_B", SIGNALS[:4]),
    (107, 100, "PAIR_A", "PAIR_B", "OUT", "SEL_B", SIGNALS[4:] + [None]),
]
for number, (x, y, a, b, output, select, signals) in enumerate(stages, 1):
    nets = {1: select, 8: "GND", 15: "OE_N", 16: "3V3"}
    for signal, (pa, pb, po) in zip(signals, MUX_CHANNEL_PINS):
        for pin, prefix in [(pa, a), (pb, b), (po, output)]:
            nets[pin] = f"{prefix}_{signal}" if signal else None
    pins = {pin: (SW_NAMES[pin], nets[pin],
                  "input" if pin in [1, 15] else
                  "power_in" if pin in [8, 16] else "passive")
            for pin in range(1, 17)}
    pads = [pad(pin, -2.7, -4.445 + 1.27 * (pin - 1), 1.55, .6)
            if pin <= 8 else
            pad(pin, 2.7, -4.445 + 1.27 * (16 - pin), 1.55, .6)
            for pin in range(1, 17)]
    p = part(f"U{number}", "TS3V340D", "TS3V340DR", "SOIC16_3.9x9.9_P1.27",
             "mux", x, y, pins, pads, [-1.95, -4.95, 1.95, 4.95])
    p["datasheet"] = "https://www.ti.com/lit/ds/symlink/ts3v340.pdf"
    p["stage"] = 1 if number <= 4 else 2
    two(f"C{number}", "100nF 16V X7R", "GRM21BR71C104KA01L", "C0805",
        "power", x + 7, y - 4.5, ("3V3", "GND"), rotation=90)

part("U7", "AP2112K-3.3", "AP2112K-3.3TRG1", "SOT23_5", "power", 119, 151,
     {1: ("VIN", "5V_FUSED", "power_in"), 2: ("GND", "GND", "power_in"),
      3: ("EN", "5V_FUSED", "input"), 4: ("NC", None),
      5: ("VOUT", "3V3", "power_out")},
     [pad(1, -1.1, -.95, 1, .6), pad(2, -1.1, 0, 1, .6),
      pad(3, -1.1, .95, 1, .6), pad(4, 1.1, .95, 1, .6),
      pad(5, 1.1, -.95, 1, .6)], [-.8, -1.45, .8, 1.45])
two("C7", "1uF 16V X7R", "GRM21BR71C105KA01L", "C0805", "power", 113, 151,
    ("5V_FUSED", "GND"), rotation=90)
two("C8", "1uF 16V X7R", "GRM21BR71C105KA01L", "C0805", "power", 125, 151,
    ("3V3", "GND"), rotation=90)
two("C9", "10uF 16V X5R", "GRM21BR61C106KE15L", "C0805", "power", 108, 151,
    ("5V_FUSED", "GND"), rotation=90)
two("F1", "PTC 0.5A", "MF-MSMF050-2", "Fuse1812", "power", 98, 155,
    ("5V_IN", "5V_FUSED"), 4.4, 1.8, 3.6)
part("J6", "5V INPUT WIRE", "WIRE-SOLDER-PADS", "WirePads_1x02_P3.2_2x3",
     "power", 86, 155, {1: ("5V_IN", "5V_IN"), 2: ("GND", "GND")},
     wire_pads(2), [-2.6, -1.5, 2.6, 1.5])
part("J7", "PI CONTROL WIRE", "WIRE-SOLDER-PADS", "WirePads_1x06_P3.2_2x3",
     "control", 141, 158,
     {1: ("GND", "GND"), 2: ("SEL_A", "GPIO_A"), 3: ("SEL_B", "GPIO_B"),
      4: ("ENABLE", "GPIO_EN"), 5: ("GND", "GND"), 6: ("NC", None)},
     wire_pads(6), [-9, -1.5, 9, 1.5])
for number, (source, target, x) in enumerate([
        ("GPIO_A", "SEL_A", 132), ("GPIO_B", "SEL_B", 139),
        ("GPIO_EN", "EN_GATE", 146)], 1):
    two(f"R{number}", "100R 1%" if number == 3 else "1k 1%",
        "RC0805FR-07100RL" if number == 3 else "RC0805FR-071KL", "R0805",
        "control", x, 148, (source, target), rotation=90)
    two(f"R{number + 3}", "4.7k 1%" if number == 3 else "100k 1%",
        "RC0805FR-074K7L" if number == 3 else "RC0805FR-07100KL", "R0805",
        "control", x + 3, 148, (target, "GND"), rotation=90)
two("R7", "10k 1%", "RC0805FR-0710KL", "R0805", "control", 143, 140,
    ("3V3", "OE_N"), rotation=90)
part("Q1", "AO3400A", "AO3400A", "SOT23", "control", 136, 140,
     {1: ("G", "EN_GATE", "input"), 2: ("S", "GND"), 3: ("D", "OE_N")},
     [pad(1, -1.1, -.95, 1, .6), pad(2, -1.1, .95, 1, .6),
      pad(3, 1.1, 0, 1, .6)], [-.8, -1.45, .8, 1.45])
for number, (x, y) in enumerate([(5, 5), (155, 5), (5, 165), (155, 165)], 1):
    part(f"H{number}", "M3 mounting NPTH", "MECHANICAL", "MountingHole_3.2",
         "mechanical", x, y, {},
         [pad("", 0, 0, 3.2, 3.2, "np_thru_hole", 3.2, "circle")], [-3, -3, 3, 3])

from placement_compact import apply_compact_placement
apply_compact_placement(parts)
from compact_no_esd import apply, WIDTH, HEIGHT
apply(parts)

design = dict(title="VGA 4:1 compact - NO ESD - DRAFT", revision="NE1 DRAFT",
              status="DRAFT - NOT FABRICATION QUALIFIED",
              board=dict(width=WIDTH, height=HEIGHT, layers=2, thickness=1.6,
                         thickness_confirmed=False, min_clearance=.3,
                         min_track_width=.3, solder_mask=False, silkscreen=False,
                         plated_component_holes=False),
              controls=dict(enable="GPIO_EN", active_high_enable=True,
                            select_a="SEL_A", select_b="SEL_B",
                            selection="1 + SEL_A + 2 * SEL_B",
                            default="disabled; both selects low"),
              qualification_notes=[
                  "Board thickness 1.6 mm is provisional and UNCONFIRMED.",
                  "Two copper layers; no solder mask or silkscreen in shop exports.",
                  "No through-hole component pads. Panel sockets attach through short shielded harnesses.",
                  "Harness pad order and final panel socket part require assembly review.",
                  "No external ESD protection devices or footprints are fitted in this variant.",
                  "Static connectivity is checked; bandwidth, impedance, ESD, hot-plug, EDID and dynamic behavior are unqualified.",
              ], parts=parts)
(ROOT / "design.json").write_text(json.dumps(design, indent=2) + "\n", encoding="utf-8")
print(f"{len(parts)} parts ({len(parts) - 4} electrical); wrote design.json")
