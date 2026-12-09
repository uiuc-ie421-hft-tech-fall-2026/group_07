#!/usr/bin/env python3
"""Write pcb/design.json: the BMC board's parts, pins, nets, footprints and placement.

The manifest is the electrical source of truth for the schematic, the board and
the purchasing list. Standard library only.

Board convention (shop process: two copper layers, no plated holes):
  * Through-hole bodies sit on top; their leads pass through UNPLATED holes and
    are soldered to lands on the bottom copper only.
  * Every SMD part is on the bottom, so every land is on B.Cu.
  * F.Cu is a ground plane and the crossover layer; each crossover uses rivets.
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WIDTH, HEIGHT = 120.0, 100.0
P = 2.54

# --------------------------------------------------------------------------- footprints
FOOTPRINTS: dict[str, dict] = {}


def smd(num, x, y, w, h, shape="roundrect"):
    return dict(num=str(num), kind="smd", shape=shape, x=round(x, 4), y=round(y, 4), w=w, h=h, drill=0)


def tht(num, x, y, land=1.6, drill=1.0):
    # Unplated hole, land on B.Cu only (see check_shop.py). 1.6 mm lands on a 2.54 mm
    # pitch leave 0.94 mm between pins: one 0.30 mm track with 0.30 mm clearance.
    return dict(num=str(num), kind="tht_unplated", shape="circle", x=round(x, 4), y=round(y, 4),
                w=land, h=land, drill=drill)


def fp(name, pads, body, *, height, note=""):
    FOOTPRINTS[name] = dict(pads=pads, body=body, height=height, note=note)


def soic(n, span, pad_w=1.55, pad_h=0.6):
    half = n // 2
    y0 = -(half - 1) * 1.27 / 2
    pads = [smd(i + 1, -span / 2, y0 + i * 1.27, pad_w, pad_h) for i in range(half)]
    pads += [smd(n - i, span / 2, y0 + i * 1.27, pad_w, pad_h) for i in range(half)]
    return pads


fp("SOIC-8_3.9x4.9_P1.27", soic(8, 5.4), [-1.95, -2.45, 1.95, 2.45], height=1.75)
fp("SOIC-20W_7.5x12.8_P1.27", soic(20, 9.3, 1.95), [-3.75, -6.4, 3.75, 6.4], height=2.65)
fp("SOT-23-6", [smd(1, -1.1, -.95, 1.0, .6), smd(2, -1.1, 0, 1.0, .6), smd(3, -1.1, .95, 1.0, .6),
                smd(4, 1.1, .95, 1.0, .6), smd(5, 1.1, 0, 1.0, .6), smd(6, 1.1, -.95, 1.0, .6)],
   [-.8, -1.45, .8, 1.45], height=1.45)
fp("SOT-23-5", [smd(1, -1.1, -.95, 1.0, .6), smd(2, -1.1, 0, 1.0, .6), smd(3, -1.1, .95, 1.0, .6),
                smd(4, 1.1, .95, 1.0, .6), smd(5, 1.1, -.95, 1.0, .6)],
   [-.8, -1.45, .8, 1.45], height=1.45)
fp("SOT-23", [smd(1, -1.1, -.95, 1.0, .6), smd(2, -1.1, .95, 1.0, .6), smd(3, 1.1, 0, 1.0, .6)],
   [-.8, -1.45, .8, 1.45], height=1.2)
fp("R0805", [smd(1, -.95, 0, 1.0, 1.3), smd(2, .95, 0, 1.0, 1.3)], [-1.0, -.65, 1.0, .65], height=.6)
fp("C0805", [smd(1, -.95, 0, 1.0, 1.3), smd(2, .95, 0, 1.0, 1.3)], [-1.0, -.65, 1.0, .65], height=1.35)
fp("R2512", [smd(1, -3.05, 0, 1.6, 3.4), smd(2, 3.05, 0, 1.6, 3.4)], [-3.15, -1.6, 3.15, 1.6], height=.7)
fp("D_SMB", [smd(1, -2.2, 0, 2.3, 2.3), smd(2, 2.2, 0, 2.3, 2.3)], [-2.3, -1.85, 2.3, 1.85], height=2.4,
   note="Pin 1 = cathode (band)")
# Through-hole parts: bodies on top, lands bottom.
fp("TB_5.08_1x02", [tht(1, -2.54, 0, 2.6, 1.3), tht(2, 2.54, 0, 2.6, 1.3)], [-5.08, -5.2, 5.08, 4.6],
   height=10.0, note="Phoenix MKDS 1,5/2-5,08; wire entry toward -y")
for n in (2, 3, 4, 5, 8, 9):
    fp(f"KK254_1x{n:02d}", [tht(i + 1, (i - (n - 1) / 2) * P, 0) for i in range(n)],
       [-n * P / 2, -3.2, n * P / 2, 2.6], height=8.0, note="Molex KK 254 friction-lock header; ramp toward +y")
fp("FAN_4P_47053", [tht(i + 1, (i - 1.5) * P, 0) for i in range(4)], [-5.1, -2.9, 5.1, 3.2], height=11.0,
   note="Molex 47053-1000 PC fan header; polarizing wall toward +y")
fp("IDC_BOX_2x20_P2.54",
   [tht(n, -24.13 + ((n - 1) // 2) * P, -1.27 + ((n - 1) % 2) * P) for n in range(1, 41)],
   [-29.2, -4.45, 29.2, 4.45], height=9.0, note="Shrouded; key slot toward +y (even-pin row side)")
fp("FUSE_AXIAL_P12.70", [tht(1, -6.35, 0, 2.0), tht(2, 6.35, 0, 2.0)], [-3.6, -1.4, 3.6, 1.4], height=2.8,
   note="Littelfuse 251 Pico II, leads bent to 12.7 mm")
fp("CP_RADIAL_D6.3_P2.50", [tht(1, -1.25, 0, 1.6, .9), tht(2, 1.25, 0, 1.6, .9)],
   [-3.15, -3.15, 3.15, 3.15], height=11.5, note="Pin 1 = +")
# Pololu D36V50Fx, top view with components up: two pin columns along the left edge.
# Rows 0.25..0.75 in from the top edge; outer column 0.05 in, inner 0.15 in from the left edge.
_pololu = []
for row, names in enumerate([(1, 2), (3, 4), (5, 6), (7, 8), (9, 10), (11, 12)]):
    y = (0.25 + 0.1 * row - 0.5) * 25.4
    _pololu.append(tht(names[0], (0.05 - 0.5) * 25.4, y))
    _pololu.append(tht(names[1], (0.15 - 0.5) * 25.4, y))
fp("POLOLU_D36V50Fx", _pololu, [-12.7, -12.7, 12.7, 12.7], height=12.0,
   note="Pololu #4091 pinout from its labelled top view and reg24d drill DXF; 0.1 in grid")
fp("MountingHole_3.2", [dict(num="", kind="npth", shape="circle", x=0, y=0, w=3.2, h=3.2, drill=3.2)],
   [-3, -3, 3, 3], height=0)

# --------------------------------------------------------------------------- parts
parts: list[dict] = []


def part(ref, value, footprint, group, x, y, pins, *, rot=0, mpn="", mfr="", **extra):
    side = "top" if any(p["kind"] != "smd" for p in FOOTPRINTS[footprint]["pads"]) else "bottom"
    norm = {}
    for num, spec in pins.items():
        name, net, *kind = spec
        norm[str(num)] = dict(name=name, net=net, type=kind[0] if kind else "passive")
    pad_nums = {p["num"] for p in FOOTPRINTS[footprint]["pads"] if p["num"]}
    assert set(norm) == pad_nums, f"{ref}: pins {sorted(norm)} != pads {sorted(pad_nums)}"
    item = dict(ref=ref, value=value, mpn=mpn, manufacturer=mfr, footprint=footprint, group=group,
                x=x, y=y, rotation=rot, side=side, pins=norm, **extra)
    parts.append(item)
    return item


def two(ref, value, footprint, group, x, y, a, b, *, rot=0, mpn="", mfr=""):
    return part(ref, value, footprint, group, x, y, {1: ("1", a), 2: ("2", b)}, rot=rot, mpn=mpn, mfr=mfr)


def res(ref, value, x, y, a, b, rot=0):
    code = value.replace("R", "R").replace(" 1%", "")
    return two(ref, value, "R0805", "passive", x, y, a, b, rot=rot,
               mpn=f"RC0805FR-07{code}L", mfr="YAGEO")


def cap(ref, value, x, y, a, b, rot=0):
    mpn = {"100nF": "CC0805KRX7R9BB104", "1uF": "CC0805KKX7R8BB105"}[value]
    return two(ref, value + " 0805 X7R", "C0805", "passive", x, y, a, b, rot=rot, mpn=mpn, mfr="YAGEO")


# ---- Raspberry Pi header (J1). Odd pins in the y=-1.27 row.
PI = {1: ("3V3", "PI_3V3"), 2: ("5V", "5V"), 3: ("GPIO2_SDA", "SDA"), 4: ("5V", "5V"),
      5: ("GPIO3_SCL", "SCL"), 6: ("GND", "GND"), 7: ("GPIO4", "POE_PRESENT"), 8: ("GPIO14_TXD", "P_TXD"),
      9: ("GND", "GND"), 10: ("GPIO15_RXD", "P_RXD"), 11: ("GPIO17", None), 12: ("GPIO18", "P_EN_B2"),
      13: ("GPIO27", "AUX_PRESENT"), 14: ("GND", "GND"), 15: ("GPIO22", "P_HOST_ABSENT"), 16: ("GPIO23", "P_S2"),
      17: ("3V3", "PI_3V3"), 18: ("GPIO24", "P_S3"), 19: ("GPIO10", None), 20: ("GND", "GND"),
      21: ("GPIO9", None), 22: ("GPIO25", "P_FAN1_TACH"), 23: ("GPIO11", None), 24: ("GPIO8", "P_FAN2_TACH"),
      25: ("GND", "GND"), 26: ("GPIO7", "P_LED_ACT"), 27: ("ID_SD", None), 28: ("ID_SC", None),
      29: ("GPIO5", "P_S0"), 30: ("GND", "GND"), 31: ("GPIO6", "P_S1"), 32: ("GPIO12", "P_FAN1_PWM"),
      33: ("GPIO13", "P_FAN2_PWM"), 34: ("GND", "GND"), 35: ("GPIO19", "P_EN_B3"), 36: ("GPIO16", "P_EN_B1"),
      37: ("GPIO26", "P_EN_B4"), 38: ("GPIO20", "P_EN_OUT"), 39: ("GND", "GND"), 40: ("GPIO21", "P_USB_REQ")}
part("J1", "Pi 40-pin (ribbon)", "IDC_BOX_2x20_P2.54", "connector", 43.0, 93.5, PI,
     mpn="61204021621", mfr="Wurth Elektronik")

# ---- Power inputs
part("J2", "AUX 12V IN", "TB_5.08_1x02", "connector", 16.0, 8.0, {1: ("+", "AUX_IN"), 2: ("-", "GND")},
     mpn="1715721", mfr="Phoenix Contact")
part("J3", "PoE 12V IN", "TB_5.08_1x02", "connector", 29.0, 8.0, {1: ("+", "POE_IN"), 2: ("-", "GND")},
     mpn="1715721", mfr="Phoenix Contact")
part("J4", "SWITCH 12V OUT (2U)", "TB_5.08_1x02", "connector", 42.0, 8.0, {1: ("+", "SW12"), 2: ("-", "GND")},
     mpn="1715721", mfr="Phoenix Contact", variant="2U")

for ref, src, x in (("D1", "AUX_IN", 12.0), ("D2", "POE_IN", 25.0)):
    part(ref, "SMBJ15A", "D_SMB", "power", x, 18.0, {1: ("K", src), 2: ("A", "GND")}, rot=90,
         mpn="SMBJ15A", mfr="Littelfuse")

for ref, qref, cref, src, tag, x in (("U2", "Q1", "C2", "AUX_IN", "AUX", 12.0),
                                      ("U5", "Q2", "C3", "POE_IN", "POE", 25.0)):
    part(ref, "LM74700-Q1", "SOT-23-6", "power", x - 3.5, 26.0,
         {1: ("VCAP", f"VCAP_{tag}", "passive"), 2: ("GND", "GND", "power_in"),
          3: ("EN", src, "input"), 4: ("CATHODE", "BUS12_RAW", "passive"),
          5: ("GATE", f"GATE_{tag}", "output"), 6: ("ANODE", src, "power_in")},
         mpn="LM74700QDBVRQ1", mfr="Texas Instruments",
         datasheet="https://www.ti.com/lit/ds/symlink/lm74700-q1.pdf")
    part(qref, "DMN3030LSS", "SOIC-8_3.9x4.9_P1.27", "power", x + 2.5, 26.0,
         {1: ("S", src), 2: ("S", src), 3: ("S", src), 4: ("G", f"GATE_{tag}"),
          5: ("D", "BUS12_RAW"), 6: ("D", "BUS12_RAW"), 7: ("D", "BUS12_RAW"), 8: ("D", "BUS12_RAW")},
         mpn="DMN3030LSS-13", mfr="Diodes Incorporated")
    cap(cref, "100nF", x - 3.5, 30.5, f"VCAP_{tag}", src)

part("F1", "5A", "FUSE_AXIAL_P12.70", "power", 18.5, 36.0, {1: ("1", "BUS12_RAW"), 2: ("2", "BUS12_F")},
     mpn="0251005.MXL", mfr="Littelfuse")
two("R1", "10mR 1% 2512", "R2512", "power", 18.5, 42.0, "BUS12_F", "BUS12",
    mpn="CRA2512-FZ-R010ELF", mfr="Bourns")
part("F2", "3A", "FUSE_AXIAL_P12.70", "power", 47.0, 20.0, {1: ("1", "BUS12"), 2: ("2", "SW12")},
     mpn="0251003.MXL", mfr="Littelfuse", variant="2U")
part("C1", "100uF 25V", "CP_RADIAL_D6.3_P2.50", "power", 14.0, 49.0, {1: ("+", "BUS12"), 2: ("-", "GND")},
     mpn="EEU-FR1E101", mfr="Panasonic")

part("U1", "D36V50F5", "POLOLU_D36V50Fx", "power", 42.0, 40.0,
     {1: ("VOUT", "5V", "power_out"), 2: ("VOUT", "5V"), 3: ("GND", "GND", "power_in"),
      4: ("GND", "GND", "power_in"), 5: ("GND", "GND", "power_in"), 6: ("GND", "GND", "power_in"),
      7: ("VIN", "BUS12", "power_in"), 8: ("VIN", "BUS12", "power_in"), 9: ("VRP", None),
      10: ("VRP", None), 11: ("EN", None), 12: ("PG", None)},
     mpn="4091", mfr="Pololu", url="https://www.pololu.com/product/4091")

part("U6", "INA219AID", "SOIC-8_3.9x4.9_P1.27", "monitor", 18.5, 55.0,
     {1: ("A1", "GND"), 2: ("A0", "GND"), 3: ("SDA", "SDA"), 4: ("SCL", "SCL"),
      5: ("VS", "3V3", "power_in"), 6: ("GND", "GND", "power_in"), 7: ("IN-", "BUS12", "input"),
      8: ("IN+", "BUS12_F", "input")},
     mpn="INA219AIDR", mfr="Texas Instruments", datasheet="https://www.ti.com/lit/ds/symlink/ina219.pdf")
cap("C10", "100nF", 18.5, 60.0, "3V3", "GND")
part("U7", "LM75BD", "SOIC-8_3.9x4.9_P1.27", "monitor", 64.0, 55.0,
     {1: ("SDA", "SDA"), 2: ("SCL", "SCL"), 3: ("OS", None), 4: ("GND", "GND", "power_in"),
      5: ("A2", "GND"), 6: ("A1", "GND"), 7: ("A0", "GND"), 8: ("VCC", "3V3", "power_in")},
     mpn="LM75BD,118", mfr="NXP")
cap("C11", "100nF", 64.0, 60.0, "3V3", "GND")

part("U8", "AP2112K-3.3", "SOT-23-5", "power", 56.0, 40.0,
     {1: ("VIN", "5V", "power_in"), 2: ("GND", "GND", "power_in"), 3: ("EN", "5V", "input"),
      4: ("NC", None), 5: ("VOUT", "3V3", "power_out")},
     mpn="AP2112K-3.3TRG1", mfr="Diodes Incorporated")
cap("C6", "1uF", 56.0, 44.5, "5V", "GND")
cap("C7", "1uF", 56.0, 35.5, "3V3", "GND")

# ---- Source detection (taken before the ideal diodes) and LEDs
for i, (src, tag, y) in enumerate((("AUX_IN", "AUX", 62.0), ("POE_IN", "POE", 66.0))):
    base = 2 + 3 * i
    res(f"R{base}", "47K", 8.0, y, src, f"{tag}_DIV")
    res(f"R{base + 1}", "10K", 12.0, y, f"{tag}_DIV", "GND")
    res(f"R{base + 2}", "1K", 16.0, y, f"{tag}_DIV", f"{tag}_PRESENT")
res("R8", "1K5", 10.0, 72.0, "5V", "LED_PWR_A")
res("R9", "4K7", 10.0, 75.0, "AUX_IN", "LED_AUX_A")
res("R10", "4K7", 10.0, 78.0, "POE_IN", "LED_POE_A")
res("R11", "330R", 10.0, 81.0, "LED_ACT", "LED_ACT_A")

# ---- Control buffers
LVC = {1: "1OE", 2: "1A1", 3: "2Y4", 4: "1A2", 5: "2Y3", 6: "1A3", 7: "2Y2", 8: "1A4", 9: "2Y1", 10: "GND",
       11: "2A1", 12: "1Y4", 13: "2A2", 14: "1Y3", 15: "2A3", 16: "1Y2", 17: "2A4", 18: "1Y1", 19: "2OE",
       20: "VCC"}


def lvc244(ref, x, y, a, yout, rot=0):
    """a/yout: eight (input, output) nets for 1A1..1A4, 2A1..2A4."""
    nets = {1: "GND", 19: "GND", 10: "GND", 20: "3V3"}
    for i, (inp, out) in enumerate(zip(a, yout)):
        bank, ch = (1, i + 1) if i < 4 else (2, i - 3)
        pin_a = [k for k, v in LVC.items() if v == f"{bank}A{ch}"][0]
        pin_y = [k for k, v in LVC.items() if v == f"{bank}Y{ch}"][0]
        nets[pin_a], nets[pin_y] = inp, out
    pins = {}
    for k, name in LVC.items():
        kind = ("power_in" if k in (10, 20) else "input" if "A" in name or "OE" in name else "output")
        if nets[k] is None:
            kind = "output"  # unused outputs stay unconnected
        pins[k] = (name, nets[k], kind)
    part(ref, "SN74LVC244A", "SOIC-20W_7.5x12.8_P1.27", "buffer", x, y, pins, rot=rot,
         mpn="SN74LVC244ADWR", mfr="Texas Instruments")


lvc244("U3", 72.0, 76.0, ["P_S0", "P_S1", "P_S2", "P_S3", "P_EN_B1", "P_EN_B2", "P_EN_B3", "P_EN_B4"],
       ["S0", "S1", "S2", "S3", "EN_B1", "EN_B2", "EN_B3", "EN_B4"])
lvc244("U4", 92.0, 76.0, ["P_EN_OUT", "P_USB_REQ", "P_LED_ACT", "GND", "GND", "GND", "GND", "GND"],
       ["EN_OUT", "USB_REQ", "LED_ACT", None, None, None, None, None])
cap("C8", "100nF", 72.0, 67.0, "3V3", "GND")
cap("C9", "100nF", 92.0, 67.0, "3V3", "GND")
for i, net in enumerate(["P_S0", "P_S1", "P_S2", "P_S3", "P_EN_B1", "P_EN_B2", "P_EN_B3", "P_EN_B4",
                         "P_EN_OUT", "P_USB_REQ", "P_LED_ACT"]):
    res(f"R{12 + i}", "100K", 30.0 + 3.0 * i, 84.0, net, "GND", rot=90)

# ---- USB selector status and fans
res("R23", "10K", 100.0, 88.0, "HOST_ABSENT", "PI_3V3", rot=90)
res("R24", "1K", 96.0, 88.0, "HOST_ABSENT", "P_HOST_ABSENT", rot=90)
for i, (x, fan) in enumerate(((58.0, "FAN1"), (71.0, "FAN2"))):
    q = f"Q{3 + i}"
    part(q, "2N7002", "SOT-23", "fan", x, 14.0,
         {1: ("G", f"P_{fan}_PWM", "input"), 2: ("S", "GND"), 3: ("D", f"{fan}_PWM")},
         mpn="2N7002-7-F", mfr="Diodes Incorporated")
    res(f"R{25 + i}", "100K", x - 4.0, 14.0, f"P_{fan}_PWM", "GND", rot=90)
    res(f"R{27 + 2 * i}", "10K", x + 4.0, 14.0, f"{fan}_TACH", "PI_3V3", rot=90)
    res(f"R{28 + 2 * i}", "1K", x + 4.0, 19.0, f"{fan}_TACH", f"P_{fan}_TACH", rot=90)
    part(f"J{10 + i}", f"{fan} 4-pin", "FAN_4P_47053", "connector", x, 5.5,
         {1: ("GND", "GND"), 2: ("+12V", "BUS12"), 3: ("SENSE", f"{fan}_TACH"), 4: ("CONTROL", f"{fan}_PWM")},
         mpn="47053-1000", mfr="Molex")

# ---- Harness headers (Molex KK 254)
KK = {2: "22-27-2021", 3: "22-27-2031", 4: "22-27-2041", 5: "22-27-2051", 8: "22-27-2081", 9: "22-27-2091"}


def kk(ref, value, x, y, pins, rot=0, **extra):
    return part(ref, value, f"KK254_1x{len(pins):02d}", "connector", x, y,
                {i + 1: p for i, p in enumerate(pins)}, rot=rot, mpn=KK[len(pins)], mfr="Molex", **extra)


kk("J12", "I2C EXP", 84.0, 5.5, [("3V3", "PI_3V3"), ("SDA", "SDA"), ("SCL", "SCL"), ("GND", "GND")])
kk("J14", "UART", 96.0, 5.5, [("GND", "GND"), ("TX", "P_TXD"), ("RX", "P_RXD")])
kk("J13", "FRONT LEDS", 6.0, 80.0, [("PWR_A", "LED_PWR_A"), ("PWR_K", "GND"), ("AUX_A", "LED_AUX_A"),
                                    ("AUX_K", "GND"), ("POE_A", "LED_POE_A"), ("POE_K", "GND"),
                                    ("ACT_A", "LED_ACT_A"), ("ACT_K", "GND")], rot=90)
vga = [("B1", "S0", "S1", "EN_B1"), ("B2", "S0", "S1", "EN_B2"), ("B3", "S0", "S1", "EN_B3"),
       ("B4", "S0", "S1", "EN_B4"), ("M1", "S2", "S3", "EN_OUT")]
for i, (mod, sa, sb, en) in enumerate(vga):
    kk(f"J{61 + i}", f"VGA {mod} 5V", 106.0, 16.0 + 15.0 * i, [("5V", "5V"), ("GND", "GND")], rot=90, module=mod)
    kk(f"J{71 + i}", f"VGA {mod} CTRL", 114.0, 16.0 + 15.0 * i,
       [("GND", "GND"), ("SEL_A", sa), ("SEL_B", sb), ("ENABLE", en), ("GND", "GND")], rot=90, module=mod)
kk("J8", "USB SELECTOR CTRL", 86.0, 95.5,
   [("GND", "GND"), ("S0", "S0"), ("S1", "S1"), ("S2", "S2"), ("S3", "S3"), ("REQUEST", "USB_REQ"),
    ("HOST_ABSENT", "HOST_ABSENT"), ("PI_3V3", "PI_3V3"), ("GND", "GND")])
kk("J9", "USB SELECTOR 5V", 102.0, 95.5, [("5V", "5V"), ("GND", "GND")])
kk("J5", "CONVERTER 5V", 108.5, 95.5, [("5V", "5V"), ("GND", "GND")])

for i, (x, y) in enumerate(((4, 4), (WIDTH - 4, 4), (4, HEIGHT - 4), (WIDTH - 4, HEIGHT - 4)), 1):
    part(f"H{i}", "M3 mounting NPTH", "MountingHole_3.2", "mechanical", x, y, {})

# --------------------------------------------------------------------------- checks + output
refs = [p["ref"] for p in parts]
assert len(refs) == len(set(refs)), "duplicate references"
nets: dict[str, list[str]] = {}
for p in parts:
    for num, pin in p["pins"].items():
        if pin["net"]:
            nets.setdefault(pin["net"], []).append(f"{p['ref']}.{num}")
single = {n: v for n, v in nets.items() if len({x.split('.')[0] for x in v}) < 2}
assert not single, f"nets reaching only one part: {single}"

design = dict(
    title="KVM16 BMC board", revision="A DRAFT", status="DRAFT - NOT FABRICATION QUALIFIED",
    board=dict(width=WIDTH, height=HEIGHT, layers=2, thickness=1.6, thickness_confirmed=False,
               min_clearance=.3, min_track_width=.3, solder_mask=False, silkscreen=False,
               plated_holes=False, assembly="THT bodies top, SMD bottom, all lands on B.Cu"),
    variants={"1U": dict(dnp=[p["ref"] for p in parts if p.get("variant") == "2U"]), "2U": dict(dnp=[])},
    net_classes={"POWER": dict(width=1.5, nets=["AUX_IN", "POE_IN", "BUS12_RAW", "BUS12_F", "BUS12", "SW12",
                                                 "5V", "GND"])},
    footprints=FOOTPRINTS, parts=parts)
(ROOT / "design.json").write_text(json.dumps(design, indent=1) + "\n", encoding="utf-8")
print(f"{len(parts)} parts, {len(nets)} nets, {len(FOOTPRINTS)} footprints -> design.json")
