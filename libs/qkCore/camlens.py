# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Modo camera as a pinhole camera (0.37) -- pure maths, no lx.

An image point (kit pixel, pixel centre at i + 0.5) <-> tangent coordinates
(x, y) in the camera: ray = x * X + y * Y - Z (Modo camera looks down -Z).

Film fit (horizontal / vertical / fill / overscan) and film offset
(offsetX/offsetY) as in Modo/Octane -- LIVE 2026-11-02 checked against Octane's
position pass (120 mm, fit horizontal, offset Y -2.52 mm):
deviation 0 px; the old calculation (only fill/overscan, no offset) was off
by up to 1769 of 8000 px.
"""

import numpy as np


def norm_fit(v):
    if isinstance(v, (int, np.integer)):
        return {0: "fill", 1: "horizontal", 2: "vertical", 3: "overscan"}.get(int(v), "fill")
    v = str(v).strip().lower()
    v = {"width": "horizontal", "height": "vertical"}.get(v, v)
    return v if v in ("fill", "horizontal", "vertical", "overscan") else "fill"


def lens(focal, ax, ay, ox, oy, rx, ry, fit):
    """(hw, hh, sx, sy): half image width/height and image centre (offset) in
    tangent units at distance 1."""
    focal = max(float(focal), 1e-9)
    ax, ay = float(ax), float(ay)
    ra, sa = float(rx) / max(float(ry), 1.0), ax / max(ay, 1e-12)
    fit = norm_fit(fit)
    if fit == "horizontal":
        ex, ey = ax, ax / ra
    elif fit == "vertical":
        ex, ey = ay * ra, ay
    elif fit == "overscan":
        ex, ey = (ay * ra, ay) if ra >= sa else (ax, ax / ra)
    else:                                                   # fill
        ex, ey = (ax, ax / ra) if ra >= sa else (ay * ra, ay)
    return ex / 2.0 / focal, ey / 2.0 / focal, float(ox) / focal, float(oy) / focal


class Rays(tuple):
    """Like the old 8-tuple (eye, X, Y, Z, hw, hh, W, H) -- additionally
    .sx/.sy = image centre (film offset) in tangent units."""
    sx = 0.0
    sy = 0.0

    def __new__(cls, items, sx=0.0, sy=0.0):
        t = tuple.__new__(cls, items)
        t.sx, t.sy = float(sx), float(sy)
        return t


def shift(cr):
    return float(getattr(cr, "sx", 0.0)), float(getattr(cr, "sy", 0.0))


def pix_to_tan(cr, px, py):
    """Kit pixel (index coordinates) -> (x, y) tangents. Works with numpy."""
    hw, hh, W, H = cr[4], cr[5], cr[6], cr[7]
    sx, sy = shift(cr)
    x = ((np.asarray(px, dtype=np.float64) + 0.5) / W * 2.0 - 1.0) * hw + sx
    y = (1.0 - (np.asarray(py, dtype=np.float64) + 0.5) / H * 2.0) * hh + sy
    return x, y


def cont_to_tan(cr, qx, qy):
    """Like pix_to_tan, but continuous image coordinates (pixel edge at 0)."""
    hw, hh, W, H = cr[4], cr[5], cr[6], cr[7]
    sx, sy = shift(cr)
    return ((np.asarray(qx, dtype=np.float64) / W) * 2.0 - 1.0) * hw + sx, \
        (1.0 - (np.asarray(qy, dtype=np.float64) / H) * 2.0) * hh + sy


def tan_to_pix(cr, x, y):
    """(x, y) tangents -> kit pixel (index coordinates)."""
    hw, hh, W, H = cr[4], cr[5], cr[6], cr[7]
    sx, sy = shift(cr)
    u = (np.asarray(x, dtype=np.float64) - sx) / hw
    v = (np.asarray(y, dtype=np.float64) - sy) / hh
    return (u + 1.0) * 0.5 * W - 0.5, (1.0 - v) * 0.5 * H - 0.5


def dirs(cr, x, y):
    """Unit ray directions (n, 3) for tangents (x, y)."""
    X, Y, Z = (np.asarray(cr[k], dtype=np.float64) for k in (1, 2, 3))
    x = np.atleast_1d(np.asarray(x, dtype=np.float64))
    y = np.atleast_1d(np.asarray(y, dtype=np.float64))
    D = x[:, None] * X[None] + y[:, None] * Y[None] - Z[None]
    return D / np.linalg.norm(D, axis=1)[:, None]
