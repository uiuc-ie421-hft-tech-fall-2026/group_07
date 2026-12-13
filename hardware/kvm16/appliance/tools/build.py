"""Expand design.json, check the 1U/2U allocations, power budgets and GPIO map, and draw review SVGs.

    python tools/build.py            # writes reports/checks.json, reports/panel-features.csv, preview/*.svg
    python tools/build.py --no-render

Exits non-zero if any check fails.  These are planning checks on allocated envelopes,
not a fit qualification: every size in design.json still has to be measured on the real part.
"""
from __future__ import annotations

import copy
import csv
import json
import sys
from html import escape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import flats  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
VARIANTS = ("1U", "2U")

# Raspberry Pi 40-pin header: physical pin -> BCM (None = power/ground)
PI_HEADER = {3: 2, 5: 3, 7: 4, 8: 14, 10: 15, 11: 17, 12: 18, 13: 27, 15: 22, 16: 23, 18: 24, 19: 10,
             21: 9, 22: 25, 23: 11, 24: 8, 26: 7, 27: 0, 28: 1, 29: 5, 31: 6, 32: 12, 33: 13, 35: 19,
             36: 16, 37: 26, 38: 20, 40: 21}


def load(path=ROOT / "design.json"):
    return json.loads(Path(path).read_text(encoding="utf-8"))


# ------------------------------------------------------------------ geometry
def dims(d, variant):
    t = d["stock"]["sheet_t"]
    c = d["chassis"]
    h = c["variants"][variant]["height_ext"]
    return dict(t=t, W=c["width_ext"], Wi=c["width_ext"] - 2 * t, D=c["depth_ext"],
                Di=c["depth_ext"] - 2 * t, H=h, Hi=h - 2 * t)


def expand_panel(d, key):
    out = []
    for item in d["panels"][key]:
        if "array" in item:
            a = item["array"]
            for i in range(a["count"]):
                n = a.get("n0", 1) + i
                out.append({"id": a["id"].format(n=n), "type": a["type"], "x": a["x0"] + a["pitch"] * i,
                            "y": a["y"], "label": a.get("label", "").format(n=n)})
        else:
            out.append(dict(item))
    for it in out:
        ty = d["panel_types"][it["type"]]
        cut = ty["cut"] or ([it["w"], it["h"]] if it["type"] == "VENT" else None)
        it["cut"], it["env"], it["body"] = cut, ty["env"], ty["body"]
    return out


def rect(cx, cy, wh):
    return (cx - wh[0] / 2, cy - wh[1] / 2, cx + wh[0] / 2, cy + wh[1] / 2)


def gap2(a, b):
    """Separation of two rectangles (negative = overlap depth along the least-overlapping axis)."""
    dx = max(b[0] - a[2], a[0] - b[2])
    dy = max(b[1] - a[3], a[1] - b[3])
    return max(dx, dy)


def overlap3(a, b):
    return all(min(a[i + 3], b[i + 3]) - max(a[i], b[i]) > 1e-6 for i in range(3))


def boxes(d, variant):
    """Every solid as an axis-aligned box (x0,y0,z0,x1,y1,z1) in floor coordinates."""
    g = dims(d, variant)
    out = []
    for it in d["floor"]["common"] + d["floor"][variant]:
        z0 = it.get("z0", 0.0)
        out.append((it["id"], it["kind"], (it["x"], it["y"], z0, it["x"] + it["w"], it["y"] + it["d"], z0 + it["h"])))
    sh = d["chassis"]["variants"][variant].get("shelf")
    if sh:
        out.append(("SHELF", "sheet", (sh["x"][0], sh["y"][0], sh["z"], sh["x"][1], sh["y"][1], sh["z"] + g["t"])))
    for side in ("front", "rear"):
        for it in expand_panel(d, f"{variant}_{side}"):
            if not it["body"]:
                continue
            bw, bh, bd = it["body"]
            zc = it["y"] - g["t"]
            sb = d["chassis"].get("panel_setback", 0.0)   # panels sit this far in from the floor edge
            if side == "front":
                x0, y0 = it["x"] - bw / 2, sb
            else:
                x0, y0 = g["Wi"] - it["x"] - bw / 2, g["Di"] - sb - bd
            out.append((f"{side}:{it['id']}", "panel", (x0, y0, zc - bh / 2, x0 + bw, y0 + bd, zc + bh / 2)))
    return out


# ------------------------------------------------------------------ checks
class Checks:
    def __init__(self):
        self.items = []

    def add(self, group, name, ok, detail=""):
        self.items.append({"group": group, "check": name, "ok": bool(ok), "detail": detail})

    @property
    def failed(self):
        return [c for c in self.items if not c["ok"]]


def check_panels(d, variant, ck):
    g = dims(d, variant)
    mx, my = d["chassis"]["min_panel_margin_x"], d["chassis"]["min_panel_margin_y"]
    for side in ("front", "rear"):
        key = f"{variant}_{side}"
        items = expand_panel(d, key)
        ids = [i["id"] for i in items]
        ck.add("panel", f"{key}: unique ids", len(ids) == len(set(ids)))
        y_lo, y_hi = g["t"] + my, g["H"] - g["t"] - my
        for it in items:
            if it["cut"]:
                r = rect(it["x"], it["y"], it["cut"])
                ok = r[0] >= mx and r[2] <= g["Wi"] - mx and r[1] >= y_lo and r[3] <= y_hi
                ck.add("panel", f"{key}: {it['id']} cut inside panel field", ok,
                       f"x {r[0]:.1f}..{r[2]:.1f} of {mx}..{g['Wi'] - mx:.1f}, y {r[1]:.1f}..{r[3]:.1f} of {y_lo:.1f}..{y_hi:.1f}")
            if it["env"]:
                r = rect(it["x"], it["y"], it["env"])
                ok = r[0] >= 0 and r[2] <= g["Wi"] and r[1] >= 0 and r[3] <= g["H"]
                ck.add("panel", f"{key}: {it['id']} mating plug inside chassis outline", ok,
                       f"y {r[1]:.2f}..{r[3]:.2f} of 0..{g['H']}")
        for i, a in enumerate(items):
            for b in items[i + 1:]:
                if a["cut"] and b["cut"]:
                    s = gap2(rect(a["x"], a["y"], a["cut"]), rect(b["x"], b["y"], b["cut"]))
                    if s < 3.0:
                        ck.add("panel", f"{key}: web {a['id']}/{b['id']} >= 2 mm", s >= 2.0, f"{s:.2f} mm")
                if a["env"] and b["env"]:
                    s = gap2(rect(a["x"], a["y"], a["env"]), rect(b["x"], b["y"], b["env"]))
                    if s < 3.0:
                        ck.add("panel", f"{key}: plugs {a['id']}/{b['id']} clear", s >= 1.0 - 1e-9, f"{s:.2f} mm")


def check_floor(d, variant, ck):
    g = dims(d, variant)
    lid = g["Hi"] - d["chassis"]["lid_clearance"]
    bx = boxes(d, variant)
    for name, kind, b in bx:
        inside = b[0] >= -1e-6 and b[1] >= -1e-6 and b[3] <= g["Wi"] + 1e-6 and b[4] <= g["Di"] + 1e-6
        ck.add("floor", f"{variant}: {name} inside floor", inside, f"x {b[0]:.1f}..{b[3]:.1f}, y {b[1]:.1f}..{b[4]:.1f}")
        ck.add("floor", f"{variant}: {name} under lid", b[2] >= -1e-6 and b[5] <= lid, f"z {b[2]:.1f}..{b[5]:.1f} <= {lid:.1f}")
    for i, (na, _, a) in enumerate(bx):
        for nb, _, b in bx[i + 1:]:
            if overlap3(a, b):
                ck.add("floor", f"{variant}: {na} clear of {nb}", False, "envelopes intersect")
    ck.add("floor", f"{variant}: {len(bx)} envelopes checked pairwise", True)


def check_rack(d, ck):
    r, c, a = d["rack"], d["chassis"], d["stock"]["angle"]
    w = c["width_ext"]
    ck.add("rack", "body width <= max", w <= r["max_body_width"], f"{w} mm")
    ck.add("rack", "body + ear heel legs clear rail opening", w + 2 * a["t"] <= r["rail_opening_min"] - 2.0,
           f"{w + 2 * a['t']:.1f} vs {r['rail_opening_min']}")
    off = (r["hole_pitch_x"] - w) / 2
    ck.add("rack", "rack slot lies on the 3/4 angle ear leg",
           off - r["hole_slot"][0] / 2 >= a["t"] and off + r["hole_slot"][0] / 2 <= a["leg"] - r["ear_edge_min"] + 1e-9,
           f"{r['hole_slot'][0]} wide slot {off - r['hole_slot'][0] / 2:.2f}..{off + r['hole_slot'][0] / 2:.2f} mm from side, "
           f"leg {a['leg']}, edge web {a['leg'] - off - r['hole_slot'][0] / 2:.2f}")
    for v in VARIANTS:
        h = c["variants"][v]["height_ext"]
        u = c["variants"][v]["units"] * r["u"]
        ck.add("rack", f"{v}: height fits {c['variants'][v]['units']}U", h <= u - 0.4, f"{h} of {u:.2f}")
    for name, width in rack_widths(d).items():
        limit = r["panel_width"] if name == "over the ear faces" else r["rail_opening_min"] - 2 * r["rail_side_clearance"]
        ck.add("rack", f"width {name} <= {limit:.1f}", width <= limit, f"{width:.2f} mm")
    lid = d["lid"]
    ck.add("rack", "lid returns notched clear of the ear legs", lid["ear_notch_y"] >= a["leg"] + 1.0,
           f"notch {lid['ear_notch_y']} mm vs leg {a['leg']} mm")


def rack_widths(d):
    """Overall width at each section of the chassis, for the rack-width check."""
    r, c, a, t = d["rack"], d["chassis"], d["stock"]["angle"], d["stock"]["sheet_t"]
    w = c["width_ext"]
    return {"of the side walls": w,
            "over panel-flange screw heads": w + 2 * r["button_head_h"],
            "over lid returns and their screw heads": w + 2 * (t + r["button_head_h"]),
            "over the ear heel legs (flush M4)": w + 2 * a["t"],
            "over the ear faces": w + 2 * a["leg"]}


def lid_slots(field, lid):
    """Slot rectangles (x0, y0, x1, y1) for one vent field."""
    out, n = [], int((field["w"] - lid["slot_w"]) // lid["slot_pitch"]) + 1
    x0 = field["x"] + (field["w"] - (n - 1) * lid["slot_pitch"] - lid["slot_w"]) / 2
    rows, y = [], field["y"]
    while y + 10 <= field["y"] + field["d"]:
        y1 = min(y + lid["slot_l"], field["y"] + field["d"])
        rows.append((y, y1))
        y = y1 + lid["bridge"]
    for i in range(n):
        x = x0 + i * lid["slot_pitch"]
        out += [(x, ya, x + lid["slot_w"], yb) for ya, yb in rows]
    return out


def check_lid(d, variant, ck):
    g, lid = dims(d, variant), d["lid"]
    fields = lid["vents"][variant]
    ck.add("lid", f"{variant}: slot width <= {lid['slot_w_max']} mm", lid["slot_w"] <= lid["slot_w_max"], f"{lid['slot_w']} mm")
    floor = d["floor"]["common"] + d["floor"][variant]
    sh = d["chassis"]["variants"][variant].get("shelf")
    for f in fields:
        r = (f["x"], f["y"], f["x"] + f["w"], f["y"] + f["d"])
        shielded = bool(sh) and sh["x"][0] <= r[0] and r[2] <= sh["x"][1] and sh["y"][0] <= r[1] and r[3] <= sh["y"][1]
        ok = (r[0] >= lid["edge_margin_x"] and r[2] <= g["Wi"] - lid["edge_margin_x"]
              and r[1] >= lid["edge_margin_y"] and r[3] <= g["Di"] - lid["edge_margin_y"])
        ck.add("lid", f"{variant}: vent {f['id']} clear of lid edges", ok, f"x {r[0]}..{r[2]}, y {r[1]}..{r[3]}")
        for it in floor:
            if it["kind"] in lid["keep_off_kinds"] and not (shielded and it.get("z0", 0.0) < sh["z"]):
                b = (it["x"], it["y"], it["x"] + it["w"], it["y"] + it["d"])
                if gap2(r, b) < 0:
                    ck.add("lid", f"{variant}: vent {f['id']} not over exposed board {it['id']}", False)
        ck.add("lid", f"{variant}: vent {f['id']} has slots", len(lid_slots(f, lid)) > 0)
    for i, a in enumerate(fields):
        for b in fields[i + 1:]:
            ra = (a["x"], a["y"], a["x"] + a["w"], a["y"] + a["d"])
            rb = (b["x"], b["y"], b["x"] + b["w"], b["y"] + b["d"])
            ck.add("lid", f"{variant}: vents {a['id']}/{b['id']} separate", gap2(ra, rb) >= lid["bridge"])


def power_budget(d, variant):
    p = d["power"]
    loads = [l for l in p["loads"] if variant in l.get("variants", VARIANTS)]
    w5 = sum(l["W"] for l in loads if l["rail"] == "5V")
    w12_direct = sum(l["W"] for l in loads if l["rail"] == "12V")
    bus = w5 / p["rail_5v_eff"] + w12_direct
    pd_in = bus / p["poe_pd_eff"]
    pi_a = sum(l["W"] for l in loads if l.get("via_pi_header")) / 5.0
    v = p["variants"][variant]
    classes = p["poe_classes"]
    min_class = next((k for k, w in sorted(classes.items(), key=lambda kv: kv[1]) if w >= pd_in), None)
    aux_w = v["aux_adapter_a"] * p["bus_v"] * p["aux_derate"]
    return dict(variant=variant, rail_5v_W=round(w5, 2), rail_5v_A=round(w5 / 5.0, 2), bus_12v_W=round(bus, 2),
                bus_12v_A=round(bus / p["bus_v"], 2), poe_pd_input_W=round(pd_in, 2), poe_min_class=min_class,
                poe_selected=v["poe_class"], poe_selected_W=classes[v["poe_class"]],
                aux_adapter=f"{p['bus_v']:.0f} V {v['aux_adapter_a']} A", aux_usable_W=round(aux_w, 2),
                pi_header_A=round(pi_a, 2), loads=[(l["id"], l["rail"], l["W"]) for l in loads])


def check_power(d, ck):
    p = d["power"]
    ck.add("power", "5 V buck accepts the aux range", p["buck_5v_vin"][0] + 1.0 <= p["aux_v_range"][0]
           and p["aux_v_range"][1] <= p["buck_5v_vin"][1], f"aux {p['aux_v_range']} vs buck {p['buck_5v_vin']}")
    out = []
    for v in VARIANTS:
        b = power_budget(d, v)
        out.append(b)
        ck.add("power", f"{v}: PoE {b['poe_selected']} covers {b['poe_pd_input_W']} W at the PD",
               b["poe_selected_W"] >= b["poe_pd_input_W"] * 1.1, f"{b['poe_selected_W']} W class, 10% margin")
        ck.add("power", f"{v}: aux adapter covers bus", b["aux_usable_W"] >= b["bus_12v_W"],
               f"{b['aux_usable_W']} W usable vs {b['bus_12v_W']} W")
        ck.add("power", f"{v}: 5 V buck current", b["rail_5v_A"] <= p["buck_5v_max_a"] * 0.8,
               f"{b['rail_5v_A']} A of {p['buck_5v_max_a']} A")
        ck.add("power", f"{v}: Pi fed through header pins 2/4 within limit", b["pi_header_A"] <= p["pi_header_feed_max_a"],
               f"{b['pi_header_A']} A of {p['pi_header_feed_max_a']} A")
    return out


def check_usb_harness(carrier, selector, ck):
    carrier_parts = {part["ref"]: part["pins"] for part in carrier["parts"]}
    selector_parts = {part["ref"]: part["pins"] for part in selector["parts"]}
    cables = [
        ("J8", "J18", [
            ("GND", "GND"), ("S0", "GPIO_S0"), ("S1", "GPIO_S1"),
            ("S2", "GPIO_S2"), ("S3", "GPIO_S3"), ("USB_REQ", "GPIO_REQUEST"),
            ("HOST_ABSENT", "PI_HOST_ABSENT"), ("PI_3V3", "PI_3V3"), ("GND", "GND"),
        ]),
        ("J9", "J19", [("5V", "5V_IN"), ("GND", "GND")]),
    ]
    for source, target, expected in cables:
        left = carrier_parts[source]
        right = selector_parts[target]
        ck.add("gpio", f"{source} to {target}: matching contact counts", len(left) == len(right) == len(expected))
        for i, nets in enumerate(expected, 1):
            pin = str(i)
            actual = left.get(pin, {}).get("net"), right.get(pin, {}).get("net")
            ck.add("gpio", f"{source}.{pin} to {target}.{pin}: {nets[0]} to {nets[1]}", actual == nets)


def check_gpio(d, ck):
    g = d["gpio"]
    bcms = [m["bcm"] for m in g["map"]]
    nets = [m["net"] for m in g["map"]]
    ck.add("gpio", "each BCM used once", len(bcms) == len(set(bcms)))
    ck.add("gpio", "each net assigned once", len(nets) == len(set(nets)))
    pcb = load(ROOT / "pcb" / "design.json")
    check_usb_harness(pcb, load(ROOT.parent / "usb-16in" / "design.json"), ck)
    header = next(part["pins"] for part in pcb["parts"] if part["ref"] == "J1")
    net_names = {
        "I2C1_SDA": "SDA", "I2C1_SCL": "SCL", "UART_TX": "P_TXD", "UART_RX": "P_RXD",
        "USB_REQUEST": "P_USB_REQ", "USB_HOST_ABSENT": "P_HOST_ABSENT",
        "POE_PRESENT": "POE_PRESENT", "AUX_PRESENT": "AUX_PRESENT",
    }
    assigned = {str(m["pin"]) for m in g["map"]}
    wired = {str(pin) for pin in PI_HEADER if header.get(str(pin), {}).get("net")}
    ck.add("gpio", "allocation covers exactly the wired GPIOs on PCB J1", assigned == wired)
    for m in g["map"]:
        net = m["net"]
        pcb_net = net_names.get(net, "P_" + net)
        ck.add("gpio", f"{net}: PCB J1 pin {m['pin']} carries {pcb_net}",
               header.get(str(m["pin"]), {}).get("net") == pcb_net)
        ck.add("gpio", f"{m['net']}: BCM{m['bcm']} is physical pin {m['pin']}", PI_HEADER.get(m["pin"]) == m["bcm"])
        ck.add("gpio", f"{m['net']}: not a reserved pin", str(m["bcm"]) not in g["reserved"])
        if m["dir"] == "pwm":
            ck.add("gpio", f"{m['net']}: hardware PWM on BCM{m['bcm']}", g["pwm_capable"].get(str(m["bcm"])) == m.get("func"))
    pwm_ch = [m["func"] for m in g["map"] if m["dir"] == "pwm"]
    ck.add("gpio", "PWM channels distinct", len(pwm_ch) == len(set(pwm_ch)))
    by_net = {m["net"]: m for m in g["map"]}
    for net in g["must_default_low"]:
        ok = net in by_net and by_net[net]["bcm"] in g["default_pull_down"]
        ck.add("gpio", f"{net}: boot-default pull-down keeps it disabled", ok)
    for pins, bus in (((2, 3), "i2c"), ((14, 15), "uart")):
        ck.add("gpio", f"BCM{pins} kept for {bus}", all(by_net.get(n, {}).get("dir") == bus
                                                       for n in [m["net"] for m in g["map"] if m["bcm"] in pins])
               and all(b in bcms for b in pins))


def run(d):
    ck = Checks()
    for v in VARIANTS:
        check_panels(d, v, ck)
        check_floor(d, v, ck)
        check_lid(d, v, ck)
    check_rack(d, ck)
    flats.check(d, ck)
    budgets = check_power(d, ck)
    check_gpio(d, ck)
    return ck, budgets


# ------------------------------------------------------------------ rendering
COL = {"vga": "#2d6fbc", "usb": "#17836c", "compute": "#9462b4", "bmc": "#bf7425", "power": "#c0392b",
       "switch": "#3b6e8f", "spare": "#9aa5b1", "sheet": "#b7c0c8", "panel": "#566c82"}
CSS = "<style>text{font-family:Arial,sans-serif;fill:#172d42}.s{font-size:11px}.m{font-size:14px}.t{font-size:20px;font-weight:bold}</style>"


def svg_begin(w, h, title, sub):
    return [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">',
            f'<rect width="{w}" height="{h}" fill="#f6f8fb"/>', CSS,
            f'<text x="24" y="32" class="t">{escape(title)}</text>', f'<text x="24" y="54" class="m">{escape(sub)}</text>']


def draw_panel(d, variant, side):
    g = dims(d, variant)
    s, ox, oy = 2.2, 30, 90
    w, h = int(g["Wi"] * s + 2 * ox), int(g["H"] * s + oy + 60)
    out = svg_begin(w, h, f"{variant} {side} panel (viewed from outside)",
                    "solid = waterjet cut allocation · dashed = assumed mating plug · not a cutting template")
    Y = lambda y: oy + (g["H"] - y) * s  # noqa: E731
    out.append(f'<rect x="{ox}" y="{Y(g["H"])}" width="{g["Wi"] * s}" height="{g["H"] * s}" fill="#dfe5ea" stroke="#172d42"/>')
    for it in expand_panel(d, f"{variant}_{side}"):
        if it["env"]:
            r = rect(it["x"], it["y"], it["env"])
            out.append(f'<rect x="{ox + r[0] * s:.1f}" y="{Y(r[3]):.1f}" width="{(r[2] - r[0]) * s:.1f}" height="{(r[3] - r[1]) * s:.1f}" '
                       'fill="none" stroke="#bf7425" stroke-dasharray="4 3"/>')
        if it["cut"]:
            r = rect(it["x"], it["y"], it["cut"])
            vent = it["type"] == "VENT"
            fill = "url(#vent)" if vent else "#172d42"
            out.append(f'<rect x="{ox + r[0] * s:.1f}" y="{Y(r[3]):.1f}" width="{(r[2] - r[0]) * s:.1f}" height="{(r[3] - r[1]) * s:.1f}" '
                       f'fill="{fill}" stroke="#172d42" rx="{8 if "FAN" in it["type"] else 1}"/>')
        lab = it.get("label")
        if lab:
            r = rect(it["x"], it["y"], it["env"] or it["cut"])
            above = it.get("label_above", False)
            ty = Y(r[3]) - 4 if above else Y(r[1]) + 13
            out.append(f'<text x="{ox + it["x"] * s:.1f}" y="{ty:.1f}" class="s" text-anchor="middle">{escape(lab)}</text>')
    out.insert(3, '<defs><pattern id="vent" width="6" height="6" patternUnits="userSpaceOnUse">'
                  '<rect width="6" height="6" fill="#dfe5ea"/><rect x="1" width="2.4" height="6" fill="#172d42"/></pattern></defs>')
    out.append(f'<text x="{ox}" y="{h - 16}" class="s">inner width {g["Wi"]:.1f} mm · outer height {g["H"]} mm · scale {s} px/mm</text>')
    out.append("</svg>")
    return "\n".join(out) + "\n"


def draw_floor(d, variant, deck):
    g = dims(d, variant)
    s, ox, oy = 1.25, 40, 90
    w, h = int(g["Wi"] * s + 2 * ox + 230), int(g["Di"] * s + oy + 60)
    sub = "lower deck" if deck == "lower" else "upper deck (rear shelf)"
    out = svg_begin(w, h, f"{variant} floor plan, {sub}", "top view, FRONT at the bottom · envelopes are allocations")
    Y = lambda y: oy + (g["Di"] - y) * s  # noqa: E731
    out.append(f'<rect x="{ox}" y="{oy}" width="{g["Wi"] * s:.1f}" height="{g["Di"] * s:.1f}" fill="#eef2f5" stroke="#172d42"/>')
    for name, kind, b in boxes(d, variant):
        upper = b[2] >= 40.0
        if (deck == "upper") != upper and name != "SHELF":
            continue
        if name == "SHELF" and deck == "lower":
            continue
        x, y, bw, bd = ox + b[0] * s, Y(b[4]), (b[3] - b[0]) * s, (b[4] - b[1]) * s
        op = "0.35" if kind == "sheet" else "0.18"
        out.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bw:.1f}" height="{bd:.1f}" fill="{COL[kind]}" fill-opacity="{op}" stroke="{COL[kind]}"/>')
        if kind != "panel" and kind != "sheet":
            lab = next((i.get("label", name) for i in d["floor"]["common"] + d["floor"][variant] if i["id"] == name), name)
            out.append(f'<text x="{x + 4:.1f}" y="{y + 14:.1f}" class="s">{escape(lab)}</text>')
            out.append(f'<text x="{x + 4:.1f}" y="{y + 27:.1f}" class="s">h {b[5] - b[2]:.0f}{" @z" + format(b[2], ".0f") if b[2] else ""}</text>')
    out.append(f'<text x="{ox + g["Wi"] * s / 2:.0f}" y="{oy + g["Di"] * s + 18:.0f}" class="m" text-anchor="middle">FRONT</text>')
    out.append(f'<text x="{ox + g["Wi"] * s / 2:.0f}" y="{oy - 8:.0f}" class="m" text-anchor="middle">REAR</text>')
    lx = ox + g["Wi"] * s + 24
    for i, (k, c) in enumerate(COL.items()):
        out.append(f'<rect x="{lx}" y="{oy + 22 * i}" width="14" height="14" fill="{c}" fill-opacity="0.35" stroke="{c}"/>')
        out.append(f'<text x="{lx + 20}" y="{oy + 22 * i + 12}" class="s">{k}</text>')
    out.append(f'<text x="{ox}" y="{h - 14}" class="s">inner {g["Wi"]:.1f} x {g["Di"]:.1f} mm, clear height {g["Hi"]:.1f} mm</text>')
    out.append("</svg>")
    return "\n".join(out) + "\n"


def draw_lid(d, variant):
    g, lid = dims(d, variant), d["lid"]
    s, ox, oy = 1.25, 40, 90
    w, h = int(g["Wi"] * s + 2 * ox + 230), int(g["Di"] * s + oy + 60)
    out = svg_begin(w, h, f"{variant} top plate vent slots",
                    f"top view, FRONT at the bottom · {lid['slot_w']} x {lid['slot_l']} mm slots at {lid['slot_pitch']} mm pitch · boards ghosted below")
    Y = lambda y: oy + (g["Di"] - y) * s  # noqa: E731
    out.append(f'<rect x="{ox}" y="{oy}" width="{g["Wi"] * s:.1f}" height="{g["Di"] * s:.1f}" fill="#dfe5ea" stroke="#172d42"/>')
    for name, kind, b in boxes(d, variant):
        if kind in ("panel",):
            continue
        out.append(f'<rect x="{ox + b[0] * s:.1f}" y="{Y(b[4]):.1f}" width="{(b[3] - b[0]) * s:.1f}" height="{(b[4] - b[1]) * s:.1f}" '
                   f'fill="none" stroke="{COL[kind]}" stroke-dasharray="3 3"/>')
    for f in lid["vents"][variant]:
        for x0, y0, x1, y1 in lid_slots(f, lid):
            out.append(f'<rect x="{ox + x0 * s:.1f}" y="{Y(y1):.1f}" width="{(x1 - x0) * s:.1f}" height="{(y1 - y0) * s:.1f}" fill="#172d42"/>')
        out.append(f'<text x="{ox + f["x"] * s:.1f}" y="{Y(f["y"] + f["d"]) - 4:.1f}" class="s">{f["id"]}: {escape(f["over"])}</text>')
    n = int(lid["ear_notch_y"] * s)
    for x in (ox - 6, ox + g["Wi"] * s):
        out.append(f'<rect x="{x:.1f}" y="{oy + g["Di"] * s - n:.1f}" width="6" height="{n}" fill="#c0392b" fill-opacity="0.5"/>')
    out.append(f'<text x="{ox + g["Wi"] * s / 2:.0f}" y="{oy + g["Di"] * s + 18:.0f}" class="m" text-anchor="middle">FRONT (red: lid-return notches at the ears)</text>')
    out.append(f'<text x="{ox + g["Wi"] * s / 2:.0f}" y="{oy - 8:.0f}" class="m" text-anchor="middle">REAR</text>')
    out.append("</svg>")
    return "\n".join(out) + "\n"


def draw_system(budgets):
    out = svg_begin(1200, 700, "KVM16 BMC: power and network",
                    "one controller (Pi 4B + BMC board) drives the 16:1 VGA tree and the 1-of-16 USB selector")
    out.append('<defs><marker id="a" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto"><path d="M0,0 L8,4 L0,8" fill="#566c82"/></marker></defs>')

    def box(x, y, w, h, title, lines=(), color="#172d42", fill="white"):
        out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="{fill}" stroke="{color}" stroke-width="2"/>')
        out.append(f'<text x="{x + 10}" y="{y + 22}" class="m" font-weight="bold">{escape(title)}</text>')
        for i, l in enumerate(lines):
            out.append(f'<text x="{x + 10}" y="{y + 42 + 17 * i}" class="s">{escape(l)}</text>')

    def arrow(pts, color="#566c82", dash=""):
        p = " ".join(f"{x},{y}" for x, y in pts)
        da = f' stroke-dasharray="{dash}"' if dash else ""
        out.append(f'<polyline points="{p}" fill="none" stroke="{color}" stroke-width="2.5"{da} marker-end="url(#a)"/>')

    box(30, 90, 200, 70, "AUX 12 V DC IN", ["10.8-14 V, panel jack"], "#c0392b")
    box(30, 190, 200, 90, "KVM / PoE IN (RJ45)", ["1U: 802.3at · 2U: 802.3bt", "data passes through"], "#c0392b")
    box(290, 190, 190, 90, "PoE splitter", ["12 V out + data out", "(off-the-shelf in rev 0)"], "#c0392b")
    box(540, 90, 250, 190, "BMC board", ["ideal-diode OR: AUX | PoE -> 12 V bus", "fuse, TVS, INA219 bus monitor",
                                          "5 V / 5.5 A buck module", "LVC244 control buffers", "2 fan headers, LM75B",
                                          "AUX/PoE present, LEDs, UART"], "#bf7425")
    box(850, 90, 150, 70, "Pi 4B", ["5 V via header"], "#9462b4")
    box(850, 190, 150, 70, "Capture", ["VGA->HDMI->CSI"], "#9462b4")
    box(1030, 90, 150, 70, "USB 1-of-16", ["Pi USB-C gadget"], "#17836c")
    box(1030, 190, 150, 70, "VGA 16:1", ["B1-B4 + M1"], "#2d6fbc")
    arrow([(230, 125), (540, 125)], "#c0392b")
    arrow([(230, 235), (290, 235)], "#c0392b")
    arrow([(480, 225), (540, 225)], "#c0392b")
    arrow([(790, 120), (850, 120)], "#bf7425")
    arrow([(790, 220), (850, 220)], "#bf7425")
    arrow([(1000, 125), (1030, 125)], "#17836c")
    arrow([(1030, 225), (1000, 225)], "#2d6fbc")
    arrow([(925, 190), (925, 160)], "#9462b4")
    arrow([(665, 280), (665, 300), (1105, 300), (1105, 260)], "#bf7425", "2 3")
    out.append('<text x="790" y="296" class="s">S0-S3, EN_B1-4, EN_OUT, USB_REQUEST (buffered)</text>')
    arrow([(385, 280), (385, 340), (1015, 340), (1015, 140), (1000, 140)], "#3b6e8f", "6 4")
    out.append('<text x="420" y="334" class="s">Pi Ethernet (data through the splitter)</text>')

    box(30, 380, 540, 200, "1U: external BMC switch", ["KVM/PoE port cables to a switch that also holds",
                                                          "every server's IPMI/BMC port and the hub's BMC-side port.",
                                                          "Hub two-port mode: hub port B = this switch.",
                                                          "PoE source can be that switch (802.3at).",
                                                          "", "rear: KVM/PoE + AUX DC column, 16 VGA in, USB leads",
                                                          "front: LEDs, VGA OUT, 2x 40 mm fans"], "#3b6e8f", "#eef3f7")
    box(620, 380, 560, 200, "2U: switch built into the rear", ["24-port GbE board on a rear shelf: ports 1-16 = server BMCs,",
                                                                  "17-22 spare (hub, PDU), 23 = KVM jumper, 24 = uplink.",
                                                                  "Mode A (aux power): short rear jumper KVM -> port 23,",
                                                                  "  one uplink cable from port 24.",
                                                                  "Mode B (PoE power): KVM/PoE port to an 802.3bt PSE,",
                                                                  "  port 24 to the hub's BMC-side port.",
                                                                  "rear: 16 VGA (2x8), switch jacks, USB entry, AUX, KVM"], "#3b6e8f", "#eef3f7")
    y = 610
    for b in budgets:
        out.append(f'<text x="30" y="{y}" class="m">{b["variant"]}: 12 V bus {b["bus_12v_W"]} W · PoE needs {b["poe_pd_input_W"]} W at the PD '
                   f'(min {b["poe_min_class"]}, planned {b["poe_selected"]}) · aux {b["aux_adapter"]}</text>')
        y += 24
    out.append("</svg>")
    return "\n".join(out) + "\n"


def write_outputs(d, ck, budgets, render=True):
    (ROOT / "reports").mkdir(exist_ok=True)
    report = {"status": "PASS" if not ck.failed else "FAIL", "failed": len(ck.failed), "total": len(ck.items),
              "power": budgets, "checks": ck.items}
    (ROOT / "reports" / "checks.json").write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    with open(ROOT / "reports" / "panel-features.csv", "w", newline="", encoding="utf-8") as f:
        wr = csv.writer(f)
        wr.writerow(["panel", "id", "type", "x_mm", "y_mm", "cut_w", "cut_h", "label"])
        for v in VARIANTS:
            for side in ("front", "rear"):
                for it in expand_panel(d, f"{v}_{side}"):
                    c = it["cut"] or ["", ""]
                    wr.writerow([f"{v}_{side}", it["id"], it["type"], it["x"], it["y"], c[0], c[1], it.get("label", "")])
    if not render:
        return
    (ROOT / "preview").mkdir(exist_ok=True)
    for v in VARIANTS:
        for side in ("front", "rear"):
            (ROOT / "preview" / f"{v.lower()}-{side}-panel.svg").write_text(draw_panel(d, v, side), encoding="utf-8")
        (ROOT / "preview" / f"{v.lower()}-floor.svg").write_text(draw_floor(d, v, "lower"), encoding="utf-8")
        (ROOT / "preview" / f"{v.lower()}-lid.svg").write_text(draw_lid(d, v), encoding="utf-8")
    (ROOT / "preview" / "2u-upper-deck.svg").write_text(draw_floor(d, "2U", "upper"), encoding="utf-8")
    (ROOT / "preview" / "system.svg").write_text(draw_system(budgets), encoding="utf-8")
    flats.write_outputs(d)


def main(argv):
    d = load()
    ck, budgets = run(d)
    write_outputs(d, ck, budgets, render="--no-render" not in argv)
    for b in budgets:
        print(f"{b['variant']}: 5 V {b['rail_5v_W']} W ({b['rail_5v_A']} A), 12 V bus {b['bus_12v_W']} W ({b['bus_12v_A']} A), "
              f"PoE at PD {b['poe_pd_input_W']} W -> min {b['poe_min_class']}, planned {b['poe_selected']}; aux {b['aux_adapter']}")
    for name, width in rack_widths(d).items():
        print(f"width {name}: {width:.2f} mm")
    for c in ck.failed:
        print(f"FAIL [{c['group']}] {c['check']}: {c['detail']}")
    print(f"{len(ck.items) - len(ck.failed)}/{len(ck.items)} checks passed")
    return 1 if ck.failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
