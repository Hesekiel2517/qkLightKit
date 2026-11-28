# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Flag cards between lamp and product (0.40.4) -- pure geometry.

A flag is a black card that casts a light's shadow onto a chosen
rectangle on the product. The rectangle lies in the tangent plane at the
product point; the card sits on the line lamp centre -> rectangle
centre, at fraction t (0 = at the lamp, 1 = at the product),
perpendicular to that line. Its corners lie on the lines from the lamp
centre through the rectangle corners (central projection): with a point
lamp the umbra covers exactly the rectangle; an area lamp adds a
penumbra that narrows with t (card closer to the product = harder
edge).
"""
import numpy as np

T_MIN, T_MAX = 0.08, 0.92


def rect_corners(o, e1, e2, rect):
    u0, u1, v0, v1 = rect
    o, e1, e2 = (np.asarray(v, dtype=np.float64) for v in (o, e1, e2))
    return np.array([o + u0 * e1 + v0 * e2, o + u1 * e1 + v0 * e2,
                     o + u1 * e1 + v1 * e2, o + u0 * e1 + v1 * e2])


def card(light, Q, t):
    """Corners of the card (n x 3) for the lamp centre light and the shadow
    outline Q (n world points: rectangle corners or, since 0.44.3.6, a polygon)
    at fraction t; None if invalid. Each corner lies on the line
    lamp -> Q[i]: the umbra passes exactly through the points Q."""
    L = np.asarray(light, dtype=np.float64)
    Q = np.asarray(Q, dtype=np.float64)
    t = min(max(float(t), T_MIN), T_MAX)
    axis = Q.mean(axis=0) - L
    dist = float(np.linalg.norm(axis))
    if dist < 1e-9:
        return None
    n = axis / dist
    F = L + axis * t
    d = Q - L
    den = d @ n
    if (den <= 1e-9).any():
        return None
    s = ((F - L) @ n) / den
    return L + d * s[:, None]


def poly_area(pts):
    """Area of a 2D polygon (image pixels), sign = winding direction."""
    a = 0.0
    n = len(pts)
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        a += x0 * y1 - x1 * y0
    return 0.5 * a


EDGE_FRAC = 0.15            # 0.44.3.6: soft edge of new flags ~15 % of the shadow size
T_AUTO_MIN = 0.5


def auto_t(size, emitter, frac=EDGE_FRAC):
    """0.44.3.6: position t of a new flag so the umbra covers the drawn
    shape: penumbra p = emitter * (1 - t) / t (lamp of size emitter, card
    at t between lamp and shadow) should be frac * size.
    Live (spot 2 degrees = 4.7 cm, triangle 4 cm): at t 0.5 no shadow was
    visible in the image, at t 0.88 clearly."""
    if float(emitter) <= 1e-9 and float(size) > 1e-9:
        return T_AUTO_MIN
    return t_for_soft(frac, size, emitter, lo=T_AUTO_MIN, hi=T_MAX)


# 0.44.3.9: softness per flag (Leonard: "set the softness per flag").
# Softness = penumbra width / shadow size -- the same quantity
# as frac in auto_t (new flags: 15 %). Penumbra p = emitter * (1 - t) / t.
SOFT_STEP = 1.25            # per notch / per 8 px drag: softer x1.25 or harder /1.25


def soft_of(t, size, emitter):
    """Softness of a flag at t (lamp of size emitter, shadow of size
    size), or None without sizes."""
    size, emitter = float(size), float(emitter)
    if size <= 1e-9 or emitter <= 1e-9:
        return None
    t = min(max(float(t), T_MIN), T_MAX)
    return emitter * (1.0 - t) / (t * size)


def t_for_soft(soft, size, emitter, lo=T_MIN, hi=T_MAX):
    """Position t for the softness soft (clamped to lo..hi)."""
    size, emitter = float(size), float(emitter)
    if size <= 1e-9:
        return 0.5
    if emitter <= 1e-9:
        return lo
    t = 1.0 / (1.0 + max(float(soft), 0.0) * size / emitter)
    return min(max(t, lo), hi)


def soft_range(size, emitter):
    """(hardest, softest) softness the card reaches between T_MAX and T_MIN
    -- harder is only possible with a smaller or more distant lamp."""
    return soft_of(T_MAX, size, emitter), soft_of(T_MIN, size, emitter)


def cone_cover(light, axis, half, Q):
    """0.44.3.10: fraction (0..1) of the points Q and their centre inside the
    cone around axis (away from the light) with half opening angle half (radians)."""
    L = np.asarray(light, dtype=np.float64)
    a = np.asarray(axis, dtype=np.float64)
    a = a / max(np.linalg.norm(a), 1e-12)
    Q = np.asarray(Q, dtype=np.float64)
    pts = np.vstack([Q, Q.mean(axis=0)[None]])
    v = pts - L[None]
    c = (v @ a) / np.maximum(np.linalg.norm(v, axis=1), 1e-12)
    return float(np.count_nonzero(c >= np.cos(float(half)))) / float(len(pts))


POLY_MIN_AREA_PX = 16.0      # 0.44.3.6: smaller = accidental (4 x 4 image pixels)
POLY_MAX_POINTS = 32


def poly_ok(pts):
    """0.44.3.6: is the polygon (image pixels) enough for a flag?"""
    return 3 <= len(pts) <= POLY_MAX_POINTS and abs(poly_area(pts)) >= POLY_MIN_AREA_PX


def tangent_basis(n, cam_x):
    """e1 (as close to the image horizontal as possible), e2 = n x e1."""
    n = np.asarray(n, dtype=np.float64)
    n = n / np.linalg.norm(n)
    x = np.asarray(cam_x, dtype=np.float64)
    e1 = x - (x @ n) * n
    if np.linalg.norm(e1) < 1e-6:
        e1 = np.cross(n, [0.0, 1.0, 0.0])
        if np.linalg.norm(e1) < 1e-6:
            e1 = np.cross(n, [1.0, 0.0, 0.0])
    e1 /= np.linalg.norm(e1)
    return e1, np.cross(n, e1)


def shadow_of(light, K, o, n):
    """Shadow of card K from the point lamp light on the plane (o, n)."""
    L = np.asarray(light, dtype=np.float64)
    K = np.asarray(K, dtype=np.float64)
    o, n = np.asarray(o, dtype=np.float64), np.asarray(n, dtype=np.float64)
    d = K - L
    den = d @ n
    s = ((o - L) @ n) / np.where(np.abs(den) < 1e-12, 1e-12, den)
    return L + d * s[:, None]
