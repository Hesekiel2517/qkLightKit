# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""0.51.4: Keep lights from sticking into the model (Leonard, auto scene: "The
auto scene creates lights that clip into the model. Could this be prevented
automatically?").

An area light is a card at distance d in front of its pivot on the
product (direction D, axes X/Y, fixed angular size). A grid of points on
the card is tested against the world boxes of the product meshes; if one
is inside, the card moves further out (same angular size, so the same
reflection seen from afar) until all are outside. No Modo."""

import math

import numpy as np

MARGIN = 0.03          # m clearance around each box
STEP = 1.08            # distance multiplied by this per attempt
D_MAX = 60.0           # m
GRID = 5               # points per card side


def usable_boxes(boxes, eye=None, pivot=None, max_ratio=40.0):
    """Boxes usable for the test: none that contain the camera
    (cyclorama, room), no giants (> max_ratio x median diagonal, e.g.
    floor), no degenerate ones."""
    out = []
    diags = []
    for lo, hi in boxes or []:
        lo, hi = np.asarray(lo, dtype=np.float64), np.asarray(hi, dtype=np.float64)
        if not np.all(np.isfinite(lo)) or not np.all(np.isfinite(hi)) or np.any(hi < lo):
            continue
        if eye is not None and np.all(np.asarray(eye) >= lo) and np.all(np.asarray(eye) <= hi):
            continue
        out.append((lo, hi))
        diags.append(float(np.linalg.norm(hi - lo)))
    if not out:
        return []
    med = float(np.median(diags))
    return [b for b, dg in zip(out, diags) if dg <= max_ratio * max(med, 1e-6)]


def card_points(pivot, D, X, Y, d, size_deg, stretch=1.0, n=GRID):
    """Points (n*n, 3) on the card at distance d (angular size size_deg =
    full height, width = height x stretch)."""
    hh = d * math.tan(math.radians(min(float(size_deg), 179.0)) * 0.5)
    hw = hh * float(stretch)
    c = np.asarray(pivot, dtype=np.float64) + np.asarray(D, dtype=np.float64) * d
    t = np.linspace(-1.0, 1.0, n)
    u, v = np.meshgrid(t, t)
    return c + u.reshape(-1, 1) * hw * np.asarray(X, dtype=np.float64) + \
        v.reshape(-1, 1) * hh * np.asarray(Y, dtype=np.float64)


def inside_any(pts, boxes, margin=MARGIN, solid=None):
    """Is any point inside a box? 0.54.1 solid(pts) -> bool per point: only
    points really inside the model count (for open shapes a box is mostly
    air -- cyclorama, table with wall; live 24.11.: the cyclorama box
    pushed new lights behind the wall or out of the
    studio sphere, where they stayed dark)."""
    pts = np.asarray(pts, dtype=np.float64)
    hit = np.zeros(len(pts), dtype=bool)
    for lo, hi in boxes:
        lo, hi = np.asarray(lo, dtype=np.float64), np.asarray(hi, dtype=np.float64)
        hit |= np.all((pts >= lo - margin) & (pts <= hi + margin), axis=1)
        if solid is None and hit.any():
            return True
    if not hit.any():
        return False
    if solid is None:
        return True
    return bool(np.any(np.asarray(solid(pts[hit]), dtype=bool)))


def enclosed(origins_hits):
    """Helper for solid: hit distances (n, 6) of the six axis rays per
    point -> True where all six directions hit geometry (point is
    enclosed on all sides)."""
    t = np.asarray(origins_hits, dtype=np.float64).reshape(-1, 6)
    return np.all(np.isfinite(t), axis=1)


AXES = np.array([(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)], dtype=np.float64)


def min_distance(pivot, D, X, Y, size_deg, stretch, boxes, d0, margin=MARGIN, d_max=D_MAX, step=STEP,
                 solid=None):
    """Smallest distance >= d0 at which the card lies outside all boxes
    (d0 itself if it is already clear). None if nothing becomes clear up
    to d_max (then the requested value stays). solid: see inside_any."""
    d = max(float(d0), 1e-3)
    if not boxes:
        return d
    while d <= d_max:
        if not inside_any(card_points(pivot, D, X, Y, d, size_deg, stretch), boxes, margin, solid):
            return d
        d *= step
    return None


def lamp_shift(x0, y0, x1, y1, lamps, r_min=0.04):
    """Lamps should stay in the reflection when the card moves:
    x0/y0 card coordinates of the image points before, x1/y1 after (same
    points). Per lamp the mean shift of the points near its centre
    (weighted by distance) and the size ratio. Returns
    [(x, y, size) or None]."""
    x0, y0, x1, y1 = (np.asarray(a, dtype=np.float64) for a in (x0, y0, x1, y1))
    out = []
    for L in lamps:
        lx, ly = float(L["x"]), float(L["y"])
        sz = float(L.get("size", 0.5))
        r = max(r_min, 0.5 * sz)
        d = np.hypot(x0 - lx, y0 - ly)
        sel = d < r
        if sel.sum() < 6:
            k = np.argsort(d)[:12]
            if len(k) == 0 or d[k[-1]] > 3.0 * r + 0.5:
                out.append(None)
                continue
            sel = np.zeros(len(d), dtype=bool)
            sel[k] = True
        w = np.exp(-(d[sel] / r) ** 2)
        w /= max(w.sum(), 1e-12)
        nx = lx + float((w * (x1[sel] - x0[sel])).sum())
        ny = ly + float((w * (y1[sel] - y0[sel])).sum())
        s0 = math.sqrt(float(np.var(x0[sel]) + np.var(y0[sel])))
        s1 = math.sqrt(float(np.var(x1[sel]) + np.var(y1[sel])))
        f = min(max(s1 / s0, 0.5), 2.0) if s0 > 1e-9 else 1.0
        out.append((nx, ny, sz * f))
    return out
