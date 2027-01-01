"""Thermal camera frames: a temperature grid in degrees C, its statistics, named regions, and a
false-colour PNG made with the standard library only (zlib; no imaging library on the hub)."""

import math
import re
import struct
import zlib

# Output bounds. kvm-web relays at most 240 000 bytes per answer, and a 256x192 RGB PNG is under
# 150 000 bytes even for noise; bigger sensors are averaged down to fit.
MAX_IMAGE_PIXELS = 256 * 192
MAX_GRID_PIXELS = 80 * 60          # the temperature grid in a JSON reading, on request
REGION_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
MAX_REGIONS = 16


class Frame:
    """One temperature reading per pixel, row-major, in degrees C."""

    __slots__ = ("width", "height", "values")

    def __init__(self, width, height, values):
        if width < 1 or height < 1 or len(values) != width * height:
            raise ValueError("frame size does not match its values")
        self.width = width
        self.height = height
        self.values = values

    def at(self, x, y):
        return self.values[y * self.width + x]


def downsample(frame, max_pixels):
    """The frame averaged over blocks until it has at most max_pixels pixels.

    Edge blocks are smaller when the frame size is not divisible by the factor; they still
    average only their own pixels, never pixels wrapped in from the next row.
    """
    def blocks(size):
        return (size + factor - 1) // factor

    max_pixels = max(1, max_pixels)
    factor = 1
    while blocks(frame.width) * blocks(frame.height) > max_pixels:
        factor += 1
    if factor == 1:
        return frame
    width, height = blocks(frame.width), blocks(frame.height)
    values = []
    for row in range(height):
        y0 = row * factor
        y1 = min(frame.height, y0 + factor)
        for column in range(width):
            x0 = column * factor
            x1 = min(frame.width, x0 + factor)
            total = 0.0
            for y in range(y0, y1):
                base = y * frame.width
                total += sum(frame.values[base + x0:base + x1])
            values.append(total / ((y1 - y0) * (x1 - x0)))
    return Frame(width, height, values)


# ---------------------------------------------------------------- regions

class Region:
    """A named rectangle in fractions of the frame (0..1), so it survives a change of camera
    resolution, with optional warning and critical thresholds on its hottest pixel."""

    __slots__ = ("name", "x", "y", "w", "h", "warn_c", "crit_c")

    def __init__(self, name, x, y, w, h, warn_c=None, crit_c=None):
        self.name, self.x, self.y, self.w, self.h = name, x, y, w, h
        self.warn_c, self.crit_c = warn_c, crit_c

    def public(self):
        return {"name": self.name, "x": self.x, "y": self.y, "w": self.w, "h": self.h,
                "warn_c": self.warn_c, "crit_c": self.crit_c}

    def pixels(self, width, height):
        """The pixel box (x0, y0, x1, y1), end exclusive and never empty."""
        x0 = min(width - 1, max(0, int(math.floor(self.x * width))))
        y0 = min(height - 1, max(0, int(math.floor(self.y * height))))
        x1 = min(width, max(x0 + 1, int(math.ceil((self.x + self.w) * width))))
        y1 = min(height, max(y0 + 1, int(math.ceil((self.y + self.h) * height))))
        return x0, y0, x1, y1


def parse_region(name, text):
    """REGION_<NAME>=x,y,w,h[,warn_c[,crit_c]] -> Region. Raises ValueError."""
    name = name.lower()
    if not REGION_NAME.match(name):
        raise ValueError(f"region name {name!r}: use a-z, 0-9, _ and -, at most 32 characters")
    parts = [part.strip() for part in text.split(",")]
    if not 4 <= len(parts) <= 6:
        raise ValueError(f"region {name}: expected x,y,w,h[,warn_c[,crit_c]]")
    try:
        x, y, w, h = (float(part) for part in parts[:4])
        limits = [float(part) if part else None for part in parts[4:]]
    except ValueError:
        raise ValueError(f"region {name}: every value must be a number") from None
    if not all(math.isfinite(v) for v in (x, y, w, h)) or not (0 <= x < 1 and 0 <= y < 1 and 0 < w <= 1 and 0 < h <= 1) \
            or x + w > 1.0001 or y + h > 1.0001:
        raise ValueError(f"region {name}: x,y,w,h are fractions of the frame and must stay inside it")
    warn_c = limits[0] if len(limits) > 0 else None
    crit_c = limits[1] if len(limits) > 1 else None
    for limit in (warn_c, crit_c):
        if limit is not None and not (math.isfinite(limit) and -40 <= limit <= 600):
            raise ValueError(f"region {name}: thresholds must be -40 to 600 degrees C")
    if warn_c is not None and crit_c is not None and crit_c < warn_c:
        raise ValueError(f"region {name}: the critical threshold is below the warning one")
    return Region(name, x, y, w, h, warn_c, crit_c)


# ---------------------------------------------------------------- statistics

def _round(value):
    return round(value, 1)


def _stats(frame, x0, y0, x1, y1):
    low = math.inf
    high = -math.inf
    total = 0.0
    hottest = (x0, y0)
    for y in range(y0, y1):
        row = frame.values[y * frame.width + x0:y * frame.width + x1]
        for offset, value in enumerate(row):
            total += value
            if value < low:
                low = value
            if value > high:
                high = value
                hottest = (x0 + offset, y)
    count = (x1 - x0) * (y1 - y0)
    x, y = hottest
    return {"min_c": _round(low), "max_c": _round(high), "mean_c": _round(total / count),
            "hottest": {"x": x, "y": y, "fx": round((x + 0.5) / frame.width, 4),
                        "fy": round((y + 0.5) / frame.height, 4), "c": _round(high)}}


def region_state(region, max_c):
    if region.crit_c is not None and max_c >= region.crit_c:
        return "critical"
    if region.warn_c is not None and max_c >= region.warn_c:
        return "warning"
    return "ok"


def reading(frame, regions=()):
    """Whole-frame and per-region statistics, and an alert for each region over a threshold."""
    result = _stats(frame, 0, 0, frame.width, frame.height)
    result.update(width=frame.width, height=frame.height)
    stats = []
    alerts = []
    for region in regions:
        box = region.pixels(frame.width, frame.height)
        item = {**region.public(), **_stats(frame, *box), "pixels": list(box)}
        item["state"] = region_state(region, item["max_c"])
        stats.append(item)
        if item["state"] != "ok":
            critical = item["state"] == "critical"
            alerts.append({"region": region.name, "severity": item["state"], "max_c": item["max_c"],
                           "threshold_c": region.crit_c if critical else region.warn_c})
    result["regions"] = stats
    result["alerts"] = alerts
    return result


def grid(frame):
    """The temperature grid for JSON, averaged down to at most MAX_GRID_PIXELS."""
    small = downsample(frame, MAX_GRID_PIXELS)
    return {"width": small.width, "height": small.height, "values": [_round(v) for v in small.values]}


# ---------------------------------------------------------------- false colour

# "Iron": black, through violet, red and orange, to yellow-white; hot reads as bright.
IRON_STOPS = ((0.0, (0, 0, 0)), (0.18, (40, 0, 110)), (0.38, (140, 0, 150)), (0.58, (220, 50, 40)),
              (0.78, (250, 150, 0)), (0.92, (255, 220, 60)), (1.0, (255, 255, 235)))


def _palette(stops):
    table = []
    for index in range(256):
        position = index / 255
        for (start, low), (end, high) in zip(stops, stops[1:]):
            if position <= end:
                share = (position - start) / (end - start) if end > start else 0
                table.append(bytes(round(a + (b - a) * share) for a, b in zip(low, high)))
                break
    return table


PALETTE = _palette(IRON_STOPS)


def scale_for(frame, fixed_min=None, fixed_max=None):
    """The colour scale: the frame's own range unless fixed, at least 1 degree wide."""
    low = fixed_min if fixed_min is not None else min(frame.values)
    high = fixed_max if fixed_max is not None else max(frame.values)
    if high - low < 1:
        high = low + 1
    return {"min_c": _round(low), "max_c": _round(high)}


def false_colour(frame, low, high):
    """RGB bytes, row-major, for frame on the scale low..high."""
    span = 255 / (high - low)
    indexes = bytes(0 if v <= low else 255 if v >= high else int((v - low) * span) for v in frame.values)
    return b"".join(PALETTE[i] for i in indexes)


def _chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def encode_png(width, height, rgb):
    """An 8-bit RGB PNG of width x height from row-major RGB bytes."""
    if width < 1 or height < 1 or len(rgb) != width * height * 3:
        raise ValueError("RGB data does not match the size")
    stride = width * 3
    # Filter type 0 (none) on every scanline.
    raw = b"".join(b"\x00" + rgb[row * stride:(row + 1) * stride] for row in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", header) + _chunk(b"IDAT", zlib.compress(raw, 6))
            + _chunk(b"IEND", b""))


def frame_png(frame, scale):
    """The false-colour PNG of a frame, averaged down to at most MAX_IMAGE_PIXELS."""
    small = downsample(frame, MAX_IMAGE_PIXELS)
    return encode_png(small.width, small.height, false_colour(small, scale["min_c"], scale["max_c"]))
