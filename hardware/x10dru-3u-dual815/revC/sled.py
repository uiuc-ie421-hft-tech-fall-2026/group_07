"""Rev C drive trays: Supermicro OEM 3.5in hot-swap trays (bought, not printed).

User decision 2026-12-08: the bay takes the real Supermicro tray (black, red push-button release,
MCP-220-00075-0B family). The printed sled P01-P04 and its fibre light pipes are gone; the OEM tray
carries its own light pipes to the 815TQ LEDs. This module models only what the chassis must fit:
an envelope of the tray (front block + two side rails), its latch hook when closed, and the drive.
Every value is params.TRAY_* / HOOK_WIN, HOLD until the user's tray is measured (M14, M19, M20).

Tray-local coordinates: x 0..TRAY_W left -> right seen from the front, y 0 = tray front face
(= chassis front when latched), z 0 = underside of the side rails (rests on the floor / ledge tabs).
"""
from __future__ import annotations
from params import *            # noqa: F401,F403
from geom import box, union

TRAY_INNER = TRAY_W - sum(TRAY_RAIL_W)          # 101.6: drive between the rails


def hook():
    """Latch hook with the handle closed: reaches through the window in the hook-side divider."""
    h = TRAY_HOOK
    tip = SLIDE_CLR + T_DIV + h["reach"]
    x0, x1 = (-tip, 0.01) if h["side"] < 0 else (TRAY_W - 0.01, TRAY_W + tip)
    return box(x0, x1, h["y0"], h["y1"], h["dz0"], h["dz1"])


def tray(closed: bool = True):
    """Tray envelope; closed=False is the handle open (hook retracted) for sliding in or out."""
    front = box(0, TRAY_W, 0, TRAY_FRONT_D, 0, TRAY_FRONT_H)
    rails = [box(0, TRAY_RAIL_W[0], TRAY_FRONT_D - 0.01, TRAY_L, 0, TRAY_RAIL_H),
             box(TRAY_W - TRAY_RAIL_W[1], TRAY_W, TRAY_FRONT_D - 0.01, TRAY_L, 0, TRAY_RAIL_H)]
    return union([front] + rails + ([hook()] if closed else []))


def drive_envelope():
    """3.5in drive in the tray (nominal 101.6 wide between the rails; SFF-8301 max is 101.85)."""
    w = min(DRIVE_W, TRAY_INNER)
    x0 = TRAY_RAIL_W[0] + (TRAY_INNER - w) / 2
    return box(x0, x0 + w, TRAY_DRIVE_Y, TRAY_DRIVE_Y + DRIVE_L, TRAY_DRIVE_Z, TRAY_DRIVE_Z + DRIVE_H)


def hook_report():
    """Hook against its divider window (tray-local = chassis y; z from the row base)."""
    h, w = TRAY_HOOK, HOOK_WIN
    return dict(side="left" if h["side"] < 0 else "right",
                window_y=(round(w["y0"], 3), round(w["y1"], 3)), window_dz=(w["dz0"], w["dz1"]),
                hook_y=(round(h["y0"], 3), round(h["y1"], 3)), hook_dz=(h["dz0"], h["dz1"]),
                catch_margin_front=round(h["y0"] - w["y0"], 3),     # hook to the catch (front) edge
                travel_margin_rear=round(w["y1"] - h["y1"], 3),
                margin_z=round(min(h["dz0"] - w["dz0"], w["dz1"] - h["dz1"]), 3),
                ligament_to_divider_front=round(w["y0"] - DIV_Y0, 3))
