"""Small build123d helpers shared by the Rev C models."""
from __future__ import annotations
from build123d import Box, Solid, Plane, Align, Location, Compound, Vector

MIN = (Align.MIN, Align.MIN, Align.MIN)


def box(x0, x1, y0, y1, z0, z1):
    """Axis-aligned box from min/max coordinates (order-independent)."""
    xa, xb = sorted((x0, x1))
    ya, yb = sorted((y0, y1))
    za, zb = sorted((z0, z1))
    return Box(xb - xa, yb - ya, zb - za, align=MIN).moved(Location((xa, ya, za)))


def cyl(p0, p1, d):
    """Cylinder of diameter d from point p0 to p1."""
    v0, v1 = Vector(*p0), Vector(*p1)
    axis = v1 - v0
    return Solid.make_cylinder(d / 2, axis.length, Plane(origin=v0, z_dir=axis.normalized()))


def cone(p0, p1, d0, d1):
    v0, v1 = Vector(*p0), Vector(*p1)
    axis = v1 - v0
    return Solid.make_cone(d0 / 2, d1 / 2, axis.length, Plane(origin=v0, z_dir=axis.normalized()))


def union(parts):
    parts = [p for p in parts if p is not None]
    out = parts[0]
    for p in parts[1:]:
        out = out + p
    return out


def cut(base, tools):
    """Subtract all tools in ONE boolean (hundreds of holes in the floor pan)."""
    tools = [t for t in tools if t is not None]
    if not tools:
        return base
    try:
        r = base.cut(*tools)
        if r is not None and r.is_valid and abs(r.volume) > 1e-9:
            if hasattr(r, "solids") and len(r.solids()) == 1:
                return r.solids()[0]
            return r
    except Exception:            # noqa: BLE001
        pass
    for t in tools:
        base = base - t
    return base


def angle_x(x0, x1, y, z, legs):
    """Angle running along x.  legs: dict with 'v' (+1/-1 vertical leg direction from the
    heel in z) and 'h' (+1/-1 horizontal leg direction in y).  (y, z) is the heel's outer
    corner."""
    from params import A, AT
    sv, sh = legs["v"], legs["h"]
    vert = box(x0, x1, y, y + sh * AT, z, z + sv * A)
    hori = box(x0, x1, y, y + sh * A, z, z + sv * AT)
    return vert + hori


def angle_y(y0, y1, x, z, legs):
    """Angle running along y; legs 'v' (z dir) and 'h' (x dir); heel outer corner at (x, z)."""
    from params import A, AT
    sv, sh = legs["v"], legs["h"]
    vert = box(x, x + sh * AT, y0, y1, z, z + sv * A)
    hori = box(x, x + sh * A, y0, y1, z, z + sv * AT)
    return vert + hori


def angle_z(z0, z1, x, y, legs):
    """Vertical angle; legs 'x' (x dir of the leg lying in the y-z plane thickness) ...
    legs: {'ax': +-1 direction of the leg that extends along x, 'ay': +-1 along y}.
    Heel outer corner at (x, y)."""
    from params import A, AT
    ax, ay = legs["ax"], legs["ay"]
    leg_x = box(x, x + ax * A, y, y + ay * AT, z0, z1)   # leg lying in x-z plane
    leg_y = box(x, x + ax * AT, y, y + ay * A, z0, z1)   # leg lying in y-z plane
    return leg_x + leg_y
