"""Dependency-light shaded renderer for the Rev C solids (numpy z-buffer + edge lines).

These are renders of the actual B-rep solids (tessellated), not hand-drawn illustrations.
"""
from __future__ import annotations
import math
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter
import os as _os
import time as _time

# Windows: an image viewer holding the old PNG makes a direct overwrite fail with EINVAL.
# Save every image to a temp file and atomically replace, retrying briefly.
_orig_save = Image.Image.save


def _safe_save(self, fp, format=None, **params):
    if not isinstance(fp, str):
        return _orig_save(self, fp, format=format, **params)
    fmt = format or {".png": "PNG", ".pdf": "PDF", ".jpg": "JPEG"}.get(_os.path.splitext(fp)[1].lower())
    tmp = fp + ".tmp"
    _orig_save(self, tmp, format=fmt, **params)
    for _ in range(20):
        try:
            _os.replace(tmp, fp)
            return None
        except OSError:
            _time.sleep(0.5)
    raise OSError(f"could not replace {fp} (file locked by another program?)")


Image.Image.save = _safe_save


def hex_rgb(h):
    h = h.lstrip("#")
    return np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)], dtype=np.float32) / 255.0


def tessellate(solid, tol=0.15, ang=0.35):
    verts, tris = solid.tessellate(tol, ang)
    v = np.array([[p.X, p.Y, p.Z] for p in verts], dtype=np.float64)
    t = np.array(tris, dtype=np.int64).reshape(-1, 3)
    return v, t


def view_matrix(az_deg, el_deg):
    """Rotation taking world (x right, y rear, z up) to camera (u right, v up, d toward viewer)."""
    az, el = math.radians(az_deg), math.radians(el_deg)
    # camera direction: azimuth measured from -y (front) toward +x, elevation upward
    fwd = np.array([math.sin(az) * math.cos(el), -math.cos(az) * math.cos(el), math.sin(el)])  # toward viewer
    up0 = np.array([0, 0, 1.0])
    right = np.cross(up0, fwd)
    if np.linalg.norm(right) < 1e-6:
        right = np.array([1.0, 0, 0])
    right /= np.linalg.norm(right)
    up = np.cross(fwd, right)
    return np.stack([right, up, fwd])


class Scene:
    def __init__(self):
        self.meshes = []      # (verts, tris, rgb, id)

    def add(self, solid, color, tol=0.15):
        v, t = tessellate(solid, tol)
        if len(t):
            self.meshes.append((v, t, hex_rgb(color), len(self.meshes) + 1))

    def render(self, az, el, width=1800, height=1100, margin=40, bg=(244, 246, 248),
               light=(-0.35, 0.55, 0.75), ortho_bbox=None, edge=True, scale=None, center=None):
        R = view_matrix(az, el)
        allv = np.concatenate([m[0] for m in self.meshes]) @ R.T
        lo, hi = allv.min(0), allv.max(0)
        if ortho_bbox is not None:
            lo[:2], hi[:2] = ortho_bbox
        span = hi[:2] - lo[:2]
        if scale is None:
            scale = min((width - 2 * margin) / span[0], (height - 2 * margin) / span[1])
        c = (lo[:2] + hi[:2]) / 2 if center is None else np.array(center)
        zbuf = np.full((height, width), -np.inf, dtype=np.float64)
        ibuf = np.zeros((height, width), dtype=np.int32)
        cbuf = np.zeros((height, width, 3), dtype=np.float32)
        nbuf = np.zeros((height, width, 3), dtype=np.float32)
        L = np.array(light, dtype=np.float64)
        L /= np.linalg.norm(L)
        Lc = R @ L
        for (v, t, rgb, mid) in self.meshes:
            pv = v @ R.T
            sx = (pv[:, 0] - c[0]) * scale + width / 2
            sy = height / 2 - (pv[:, 1] - c[1]) * scale
            sz = pv[:, 2]
            P0, P1, P2 = t[:, 0], t[:, 1], t[:, 2]
            n = np.cross(pv[P1] - pv[P0], pv[P2] - pv[P0])
            nn = np.linalg.norm(n, axis=1)
            ok = nn > 1e-12
            n[ok] /= nn[ok, None]
            n[n[:, 2] < 0] *= -1                 # two-sided lighting
            shade = 0.38 + 0.62 * np.clip(n @ Lc, 0, 1)
            self._raster(sx, sy, sz, t[ok], shade[ok], n[ok], rgb, mid, zbuf, ibuf, cbuf, nbuf, width, height)
        img = np.ones((height, width, 3), dtype=np.float32) * (np.array(bg) / 255.0)
        mask = ibuf > 0
        img[mask] = cbuf[mask]
        if edge:
            e = np.zeros((height, width), dtype=bool)
            idd = ibuf
            e[:, 1:] |= idd[:, 1:] != idd[:, :-1]
            e[1:, :] |= idd[1:, :] != idd[:-1, :]
            dn = np.zeros((height, width), dtype=np.float32)
            dn[:, 1:] = np.maximum(dn[:, 1:], 1 - np.sum(nbuf[:, 1:] * nbuf[:, :-1], axis=2))
            dn[1:, :] = np.maximum(dn[1:, :], 1 - np.sum(nbuf[1:, :] * nbuf[:-1, :], axis=2))
            e |= (dn > 0.25) & mask
            zz = np.where(mask, zbuf, -1e9)
            dz = np.zeros_like(zz)
            dz[:, 1:] = np.abs(zz[:, 1:] - zz[:, :-1])
            dz[1:, :] = np.maximum(dz[1:, :], np.abs(zz[1:, :] - zz[:-1, :]))
            e |= (dz > 3.0 / scale * 6) & mask
            img[e] = img[e] * 0.35
        out = Image.fromarray((np.clip(img, 0, 1) * 255).astype(np.uint8))
        return out, dict(scale=scale, center=c, R=R, w=width, h=height)

    @staticmethod
    def _raster(sx, sy, sz, tris, shade, normals, rgb, mid, zbuf, ibuf, cbuf, nbuf, W, H):
        x = sx[tris]
        y = sy[tris]
        z = sz[tris]
        xmin = np.floor(x.min(1)).astype(int)
        xmax = np.ceil(x.max(1)).astype(int)
        ymin = np.floor(y.min(1)).astype(int)
        ymax = np.ceil(y.max(1)).astype(int)
        vis = (xmax >= 0) & (xmin < W) & (ymax >= 0) & (ymin < H)
        bw = np.clip(xmax - xmin + 1, 1, None)
        bh = np.clip(ymax - ymin + 1, 1, None)
        big = (bw * bh) > 1024
        idx_small = np.nonzero(vis & ~big)[0]
        # bucket small triangles by bbox size for vectorized rasterization
        if len(idx_small):
            keys = bw[idx_small] * 64 + bh[idx_small]
            for key in np.unique(keys):
                sel = idx_small[keys == key]
                kw, kh = int(key // 64), int(key % 64)
                gx, gy = np.meshgrid(np.arange(kw), np.arange(kh))
                gx, gy = gx.ravel(), gy.ravel()
                Scene._fill(sel, xmin[sel, None] + gx[None], ymin[sel, None] + gy[None],
                            x, y, z, shade, normals, rgb, mid, zbuf, ibuf, cbuf, nbuf, W, H)
        for i in np.nonzero(vis & big)[0]:
            gx, gy = np.meshgrid(np.arange(max(xmin[i], 0), min(xmax[i], W - 1) + 1),
                                 np.arange(max(ymin[i], 0), min(ymax[i], H - 1) + 1))
            Scene._fill(np.array([i]), gx.ravel()[None], gy.ravel()[None],
                        x, y, z, shade, normals, rgb, mid, zbuf, ibuf, cbuf, nbuf, W, H)

    @staticmethod
    def _fill(sel, PX, PY, x, y, z, shade, normals, rgb, mid, zbuf, ibuf, cbuf, nbuf, W, H):
        px = PX + 0.5
        py = PY + 0.5
        x0, x1, x2 = x[sel, 0, None], x[sel, 1, None], x[sel, 2, None]
        y0, y1, y2 = y[sel, 0, None], y[sel, 1, None], y[sel, 2, None]
        den = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        good = np.abs(den) > 1e-12
        den = np.where(good, den, 1.0)
        a = ((y1 - y2) * (px - x2) + (x2 - x1) * (py - y2)) / den
        b = ((y2 - y0) * (px - x2) + (x0 - x2) * (py - y2)) / den
        cc = 1 - a - b
        eps = -1e-4
        inside = (a >= eps) & (b >= eps) & (cc >= eps) & good & (PX >= 0) & (PX < W) & (PY >= 0) & (PY < H)
        if not inside.any():
            return
        depth = a * z[sel, 0, None] + b * z[sel, 1, None] + cc * z[sel, 2, None]
        ti, pi = np.nonzero(inside)
        PXb = np.broadcast_to(PX, inside.shape)
        PYb = np.broadcast_to(PY, inside.shape)
        flat = PYb[ti, pi] * W + PXb[ti, pi]
        d = depth[ti, pi]
        zf = zbuf.ravel()
        order = np.argsort(d)          # write farthest first so nearest wins
        flat, d, tsel = flat[order], d[order], sel[ti[order]]
        upd = d > zf[flat]
        flat, d, tsel = flat[upd], d[upd], tsel[upd]
        zf[flat] = d
        ibuf.ravel()[flat] = mid
        cb = cbuf.reshape(-1, 3)
        cb[flat] = rgb[None] * shade[tsel, None]
        nbuf.reshape(-1, 3)[flat] = normals[tsel]


def project(pt, info):
    p = info["R"] @ np.asarray(pt, dtype=float)
    return ((p[0] - info["center"][0]) * info["scale"] + info["w"] / 2,
            info["h"] / 2 - (p[1] - info["center"][1]) * info["scale"])


def font(size):
    for name in ("arial.ttf", "segoeui.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default()


def annotate_numbered(img, title, subtitle, callouts, info, notes=(), cols=2):
    """callouts: list of (text, world_point, (dx, dy)).  Draws numbered balloons at the
    points and a legend under the image, so labels never overlap the geometry."""
    rows = (len(callouts) + cols - 1) // cols
    pad_top, pad_bot = 120, 30 + 34 * (rows + len(notes))
    W, H = img.size
    canvas = Image.new("RGB", (W, H + pad_top + pad_bot), (244, 246, 248))
    canvas.paste(img, (0, pad_top))
    dr = ImageDraw.Draw(canvas)
    dr.text((40, 26), title, fill=(25, 45, 60), font=font(40))
    dr.text((42, 78), subtitle, fill=(110, 80, 40), font=font(22))
    f, fb = font(21), font(20)
    for i, (text, wp, (dx, dy)) in enumerate(callouts):
        sx, sy = project(wp, info)
        sy += pad_top
        bx, by = sx + dx, sy + dy
        dr.line([(sx, sy), (bx, by)], fill=(180, 60, 30), width=3)
        dr.ellipse([sx - 5, sy - 5, sx + 5, sy + 5], fill=(180, 60, 30))
        dr.ellipse([bx - 17, by - 17, bx + 17, by + 17], fill=(180, 60, 30), outline=(255, 255, 255), width=2)
        s = str(i + 1)
        dr.text((bx - dr.textlength(s, font=fb) / 2, by - 12), s, fill=(255, 255, 255), font=fb)
        col, row = i // rows, i % rows
        lx, ly = 40 + col * (W - 80) / cols, H + pad_top + 16 + row * 34
        dr.ellipse([lx, ly + 2, lx + 26, ly + 28], fill=(180, 60, 30))
        dr.text((lx + 13 - dr.textlength(s, font=fb) / 2, ly + 3), s, fill=(255, 255, 255), font=fb)
        dr.text((lx + 36, ly + 3), text, fill=(20, 35, 50), font=f)
    y = H + pad_top + 16 + rows * 34
    for n in notes:
        dr.text((40, y), n, fill=(70, 80, 90), font=font(21))
        y += 34
    return canvas


def annotate(img, title, subtitle, labels, info, notes=()):
    """labels: list of (text, world_point, (dx, dy) text offset in px)."""
    pad_top = 120
    pad_bot = 40 + 34 * len(notes)
    W, H = img.size
    canvas = Image.new("RGB", (W, H + pad_top + pad_bot), (244, 246, 248))
    canvas.paste(img, (0, pad_top))
    dr = ImageDraw.Draw(canvas)
    dr.text((40, 26), title, fill=(25, 45, 60), font=font(40))
    dr.text((42, 78), subtitle, fill=(110, 80, 40), font=font(22))
    f = font(21)
    for text, wp, (dx, dy) in labels:
        sx, sy = project(wp, info)
        sy += pad_top
        tx, ty = sx + dx, sy + dy
        dr.line([(sx, sy), (tx, ty)], fill=(40, 60, 75), width=2)
        dr.ellipse([sx - 4, sy - 4, sx + 4, sy + 4], fill=(40, 60, 75))
        tw = dr.textlength(text, font=f)
        bx = tx if dx >= 0 else tx - tw
        dr.rectangle([bx - 4, ty - 14, bx + tw + 4, ty + 14], fill=(244, 246, 248))
        dr.text((bx, ty - 12), text, fill=(20, 35, 50), font=f)
    y = H + pad_top + 16
    for n in notes:
        dr.text((40, y), n, fill=(70, 80, 90), font=font(21))
        y += 34
    return canvas
