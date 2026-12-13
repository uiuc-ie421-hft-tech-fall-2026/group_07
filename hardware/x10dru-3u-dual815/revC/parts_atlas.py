"""Picture sheets of every part you make, for checking by eye before cutting or printing.

drawings/revC_cut_parts.png      every waterjet flat (cut/waterjet/S*.dxf), all at one scale, with the
                                 outside cut in black, inside cuts (holes, slots, fold perforations) in blue
drawings/revC_printed_parts.png  every printed part as it sits on the bed: chassis parts (print/P*.step)
                                 and the test-fit kit (fit-test/print/PT*.step)

Run on its own (python parts_atlas.py) or from build_all.py, which calls main() after the exports.
"""
from __future__ import annotations
import csv
import glob
import math
import os

import ezdxf
from ezdxf import path as ezpath
from PIL import Image, ImageDraw

from render import Scene, font

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "drawings")
BG, INK, INSIDE, GRID = (255, 255, 255), (20, 24, 28), (32, 96, 200), (225, 229, 234)


def _dxf_paths(fn):
    """[(layer, [(x, y), ...], closed)] for every cut contour; circles as polygons."""
    out = []
    for e in ezdxf.readfile(fn).modelspace():
        layer = e.dxf.layer
        if e.dxftype() == "CIRCLE":
            c, r = e.dxf.center, e.dxf.radius
            n = max(16, int(2 * math.pi * r / 0.5))
            out.append((layer, [(c.x + r * math.cos(2 * math.pi * k / n), c.y + r * math.sin(2 * math.pi * k / n))
                                for k in range(n)], True))
        elif e.dxftype() in ("LWPOLYLINE", "LINE", "ARC", "POLYLINE"):
            pts = [(v.x, v.y) for v in ezpath.make_path(e).flattening(0.1)]
            closed = bool(getattr(e, "closed", False)) or e.dxftype() == "LWPOLYLINE" and e.closed
            out.append((layer, pts, closed))
    return out


def cut_sheet(path_out, root=HERE):
    meta = {}
    with open(os.path.join(root, "cut", "sheet_parts.csv"), newline="") as f:
        for r in csv.DictReader(f):
            meta[r["part"]] = r
    files = sorted(glob.glob(os.path.join(root, "cut", "waterjet", "S[0-9][0-9]_*.dxf")))
    parts = []
    for fn in files:
        name = os.path.splitext(os.path.basename(fn))[0]
        paths = _dxf_paths(fn)
        xs = [x for _, p, _ in paths for x, _ in p]
        ys = [y for _, p, _ in paths for _, y in p]
        parts.append((name, paths, min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)))
    # one scale for every tile: the widest part fills a 1100 px tile
    scale = 1100.0 / max(max(w, h) for *_, w, h in parts)
    pad, head = 24, 54
    # shelf packing, largest first, rows 2400 px wide
    order = sorted(parts, key=lambda p: -p[5])
    W, x, y, row_h, place = 2400, pad, 110, 0, []
    for pr in order:
        tw, th = pr[4] * scale + 2 * pad, pr[5] * scale + head + pad
        if x + tw > W - pad:
            x, y, row_h = pad, y + row_h + pad, 0
        place.append((pr, x, y))
        x += tw + pad
        row_h = max(row_h, th)
    H = int(y + row_h + 80)
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.text((pad, 24), "Rev C waterjet parts (cut/waterjet/Snn_*.dxf), all at one scale; the sheet nests are in revC_sheet_nesting.png", fill=INK, font=font(38))
    d.text((pad, 72), "black: outside cut   blue: inside cuts (holes, slots, fold perforations)   "
                      "qty, gauge and flat size from cut/sheet_parts.csv", fill=(90, 96, 104), font=font(22))
    for (name, paths, x0, y0, w, h), tx, ty in place:
        m = meta.get(name, {})
        d.rectangle([tx, ty, tx + w * scale + 2 * pad, ty + h * scale + head + pad], outline=GRID, width=2)
        d.text((tx + 10, ty + 8), f"{name}  x{m.get('qty', '?')}", fill=INK, font=font(24))
        d.text((tx + 10, ty + 34), f"{m.get('gauge', '')}  {float(w):.0f} x {float(h):.0f} mm  "
                                   f"{m.get('bends', '?')} folds", fill=(90, 96, 104), font=font(17))
        for layer, p, closed in paths:
            pts = [(tx + pad + (px - x0) * scale, ty + head + (y0 + h - py) * scale) for px, py in p]
            if len(pts) < 2:
                continue
            outside = layer.upper().startswith("CUT_OUTSIDE")
            d.line(pts + ([pts[0]] if closed else []), fill=INK if outside else INSIDE, width=3 if outside else 1)
    # scale bar
    sb = 100 * scale
    d.line([(pad, H - 40), (pad + sb, H - 40)], fill=INK, width=4)
    d.text((pad + sb + 12, H - 54), "100 mm", fill=INK, font=font(22))
    img.save(path_out)
    return [p[0] for p in parts]


def printed_sheet(path_out, root=HERE):
    from build123d import import_step
    groups = [("Chassis parts (print/)", sorted(glob.glob(os.path.join(root, "print", "P*.step")))),
              ("Test-fit kit, PLA+ (fit-test/print/)",
               sorted(glob.glob(os.path.join(HERE, "fit-test", "print", "PT*.step"))))]
    tile, cols, pad = 560, 4, 20
    rows = sum(math.ceil(len(f) / cols) for _, f in groups)
    W, H = cols * (tile + pad) + pad, 110 + len(groups) * 60 + rows * (tile + pad)
    img = Image.new("RGB", (W, H), (244, 246, 248))
    d = ImageDraw.Draw(img)
    d.text((pad, 24), "Rev C printed parts, as they sit on the bed", fill=INK, font=font(38))
    y = 100
    names = []
    for title, files in groups:
        d.text((pad, y), title, fill=INK, font=font(28))
        y += 50
        for k, fn in enumerate(files):
            name = os.path.splitext(os.path.basename(fn))[0]
            s = import_step(fn)
            bb = s.bounding_box()
            sc = Scene()
            sc.add(s, "#3a7bd5" if name.startswith("P0") else "#8a939c", tol=0.1)
            pic, _ = sc.render(-35, 30, tile, tile - 70, margin=30)
            pic = pic if isinstance(pic, Image.Image) else Image.fromarray(pic)
            cx, cy = pad + (k % cols) * (tile + pad), y + (k // cols) * (tile + pad)
            img.paste(pic, (cx, cy + 70))
            d.text((cx + 8, cy + 6), name, fill=INK, font=font(22))
            d.text((cx + 8, cy + 36), f"{bb.size.X:.1f} x {bb.size.Y:.1f} x {bb.size.Z:.1f} mm, "
                                      f"{len(s.solids())} piece(s)", fill=(90, 96, 104), font=font(17))
            names.append(name)
        y += math.ceil(len(files) / cols) * (tile + pad) + 10
    img.save(path_out)
    return names


def main(root=HERE):
    """root: revC/ for the metal build, revC/variants/<name>/ for another build option (Rev C.4)."""
    out = os.path.join(root, "drawings")
    os.makedirs(out, exist_ok=True)
    cut_sheet(os.path.join(out, "revC_cut_parts.png"), root)
    printed_sheet(os.path.join(out, "revC_printed_parts.png"), root)


if __name__ == "__main__":
    main()
