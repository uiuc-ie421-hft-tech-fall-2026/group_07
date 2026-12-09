"""Flat-pattern writers shared by build_all.py and fit_test.py: DXF (layered) and 1:1 SVG."""
from __future__ import annotations
import os
import ezdxf
from repro import pin_dxf

LAYER_COL = {"CUT": 7, "LANCE": 1, "BEND_UP": 3, "BEND_DOWN": 5, "HEM": 6, "TAB_+N": 2, "TAB_-N": 4, "NOTE": 8}
SVG_COL = {"CUT": "#000000", "LANCE": "#d00000", "UP": "#008800", "DOWN": "#0044cc", "HEM": "#aa00aa",
           "TAB_+N": "#cc8800", "TAB_-N": "#0088aa"}


def write_flat(name, fl, qty, out_dir, gauge="1/32 in"):
    """Write <name>.dxf and <name>.svg; return the flat (w, h)."""
    doc = ezdxf.new("R2010", setup=True)
    doc.units = ezdxf.units.MM
    for ln, col in LAYER_COL.items():
        if ln not in doc.layers:
            doc.layers.add(ln, color=col)
    msp = doc.modelspace()
    msp.add_lwpolyline(fl["outline"], close=True, dxfattribs={"layer": "CUT"})
    for h in fl["holes"]:
        if h[0] == "circle":
            msp.add_circle(h[1], h[2] / 2, dxfattribs={"layer": "CUT"})
        else:
            msp.add_lwpolyline(h[1], close=True, dxfattribs={"layer": "CUT"})
    for o in fl["opens"]:
        msp.add_lwpolyline(o, close=False, dxfattribs={"layer": "LANCE"})
    for (p0, p1, d) in fl["bends"]:
        layer = {"UP": "BEND_UP", "DOWN": "BEND_DOWN"}.get(d, d if d in LAYER_COL else "HEM")
        msp.add_line(p0, p1, dxfattribs={"layer": layer})
    xs = [p[0] for p in fl["outline"]]
    ys = [p[1] for p in fl["outline"]]
    msp.add_text(f"{name} QTY {qty}  t={gauge}", dxfattribs={"layer": "NOTE", "height": 4}).set_placement(
        (min(xs), min(ys) - 8))
    pin_dxf(doc).saveas(os.path.join(out_dir, f"{name}.dxf"))
    x0, y0, x1, y1 = min(xs) - 10, min(ys) - 20, max(xs) + 10, max(ys) + 10
    w, h = x1 - x0, y1 - y0

    def tr(p):
        return f"{p[0] - x0:.3f},{y1 - p[1]:.3f}"
    el = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w:.2f}mm" height="{h:.2f}mm" viewBox="0 0 {w:.3f} {h:.3f}">',
          '<g fill="none" stroke-width="0.2">']
    el.append(f'<polygon stroke="{SVG_COL["CUT"]}" points="{" ".join(tr(p) for p in fl["outline"])}"/>')
    for hh in fl["holes"]:
        if hh[0] == "circle":
            c = tr(hh[1]).split(",")
            el.append(f'<circle stroke="#000" cx="{c[0]}" cy="{c[1]}" r="{hh[2] / 2:.3f}"/>')
        else:
            el.append(f'<polygon stroke="#000" points="{" ".join(tr(p) for p in hh[1])}"/>')
    for o in fl["opens"]:
        el.append(f'<polyline stroke="{SVG_COL["LANCE"]}" points="{" ".join(tr(p) for p in o)}"/>')
    for (p0, p1, d) in fl["bends"]:
        col = SVG_COL.get(d, "#aa00aa")
        a, b = tr(p0).split(","), tr(p1).split(",")
        el.append(f'<line stroke="{col}" stroke-dasharray="3,2" x1="{a[0]}" y1="{a[1]}" x2="{b[0]}" y2="{b[1]}"/>')
    el.append('</g>')
    el.append(f'<text x="2" y="{h - 4:.1f}" font-size="4" font-family="Arial">{name}  QTY {qty}  {gauge} steel  '
              f'1:1 mm - print at 100%. Black=cut, red=lance, green=bend up, blue=bend down, orange/teal=tab</text>')
    el.append('</svg>')
    open(os.path.join(out_dir, f"{name}.svg"), "w").write("\n".join(el))
    return (max(xs) - min(xs), max(ys) - min(ys))
