# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Light painting (M0, build plan Painting 5.1): a stroke as data -- no Modo.

A stroke is a dict (build plan 4.3):

    {"v": 1, "pts": [[u, v], ...],   # normalised 0..1, origin top left
     "width": 0.03,                  # diameter, fraction of image width
     "soft": 0.5,                    # 0 hard ... 1 fully soft
     "ev": 0.0, "sign": 1, "mode": "auto",
     "erase": False,                 # eraser: removes painted light again
     "mask": {"surface": True, "obj": False, "tol": None, "edge": False, "contig": True}}

Stored as a JSON list in the QKPT tag on the rig (encode/decode).
"""

import json
import math

import numpy as np

MAX_PTS = 64
SOFT_MIN = 0.05
DEFAULT = {"v": 1, "pts": [], "width": 0.03, "soft": 0.5, "ev": 0.0, "sign": 1, "mode": "auto", "erase": False,
           "poly": False,
           "mask": {"surface": True, "obj": False, "tol": None, "edge": False, "contig": True}}
MODES = ("auto", "reflect", "illuminate", "edge", "shadow")


def make(pts, **kw):
    """Stroke with defaults (values 0 stay 0 -- never `x or default`)."""
    s = json.loads(json.dumps(DEFAULT))
    s["pts"] = [[float(p[0]), float(p[1])] for p in pts]
    for k, v in kw.items():
        if k == "mask":
            s["mask"].update(v or {})
        else:
            s[k] = v
    if s["mode"] not in MODES:
        raise ValueError("Unknown paint mode %r (%s)." % (s["mode"], ", ".join(MODES)))
    s["sign"] = 1 if float(s["sign"]) >= 0 else -1
    s["erase"] = bool(s.get("erase"))
    s["poly"] = bool(s.get("poly"))
    return s


# ------------------------------------------------------------------ Thinning
def _dp(pts, tol):
    """Douglas-Peucker (iterative)."""
    n = len(pts)
    if n < 3:
        return list(pts)
    keep = [False] * n
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    while stack:
        a, b = stack.pop()
        ax, ay = pts[a]
        bx, by = pts[b]
        dx, dy = bx - ax, by - ay
        L = math.hypot(dx, dy)
        best, bi = -1.0, -1
        for i in range(a + 1, b):
            px, py = pts[i]
            if L < 1e-12:
                d = math.hypot(px - ax, py - ay)
            else:
                d = abs(dy * (px - ax) - dx * (py - ay)) / L
            if d > best:
                best, bi = d, i
        if bi > 0 and best > tol:
            keep[bi] = True
            stack.append((a, bi))
            stack.append((bi, b))
    return [p for p, k in zip(pts, keep) if k]


def simplify(pts, tol=0.002, max_pts=MAX_PTS):
    """Thin out the stroke points (Douglas-Peucker, tol in normalised
    units), then at most max_pts points (tol is doubled until it
    fits). First and last point are kept."""
    pts = [(float(p[0]), float(p[1])) for p in pts]
    if len(pts) <= 2:
        return [list(p) for p in pts]
    out = _dp(pts, tol)
    t = tol
    while len(out) > max_pts:
        t *= 2.0
        out = _dp(pts, t)
    return [list(p) for p in out]


# ------------------------------------------------------------------ Rasterising
def _seg_dist(xx, yy, a, b):
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    if L2 < 1e-12:
        return np.hypot(xx - ax, yy - ay)
    t = np.clip(((xx - ax) * dx + (yy - ay) * dy) / L2, 0.0, 1.0)
    return np.hypot(xx - (ax + t * dx), yy - (ay + t * dy))


def radius_px(stroke, W):
    return max(0.5, 0.5 * float(stroke["width"]) * float(W))


def poly_edge_px(stroke, W):
    """0.51.9: width of the soft edge of an area (pixels): softness x
    brush radius, at least 1."""
    return max(float(stroke.get("soft", 0.5)) * radius_px(stroke, W), 1.0)


def _raster_poly(stroke, W, H):
    """0.51.9 (Leonard: "a polygon tool like for the flags, where you
    circle the area"): filled area; 50 % exactly on the line, the
    soft edge (poly_edge_px) half inside, half outside."""
    w = np.zeros((H, W), dtype=np.float64)
    pts = [(float(p[0]) * W, float(p[1]) * H) for p in stroke["pts"]]
    if len(pts) < 3:
        return w
    e = poly_edge_px(stroke, W)
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    x0, x1 = max(int(math.floor(min(xs) - e)) - 1, 0), min(int(math.ceil(max(xs) + e)) + 1, W)
    y0, y1 = max(int(math.floor(min(ys) - e)) - 1, 0), min(int(math.ceil(max(ys) + e)) + 1, H)
    if x0 >= x1 or y0 >= y1:
        return w
    yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float64)
    xx += 0.5
    yy += 0.5
    d = np.full(xx.shape, np.inf)
    ins = np.zeros(xx.shape, dtype=bool)
    for a, b in zip(pts, pts[1:] + pts[:1]):
        d = np.minimum(d, _seg_dist(xx, yy, a, b))
        cross = (a[1] > yy) != (b[1] > yy)
        with np.errstate(divide="ignore", invalid="ignore"):
            xi = a[0] + (yy - a[1]) * (b[0] - a[0]) / (b[1] - a[1])
        ins ^= cross & (xx < xi)
    sd = np.where(ins, d, -d)
    w[y0:y1, x0:x1] = np.clip(0.5 + sd / e, 0.0, 1.0)
    return w


def raster(stroke, W, H):
    """Weight 0..1 (H, W) of the stroke: distance of each pixel to the polyline,
    clip((1 - d/r) / max(soft, 0.05), 0, 1). Pixel centres (x + 0.5, y + 0.5).
    Computed only in the rectangle around the stroke. 0.51.9: poly = filled area."""
    W, H = int(W), int(H)
    if stroke.get("poly"):
        return _raster_poly(stroke, W, H)
    w = np.zeros((H, W), dtype=np.float64)
    pts = [(float(p[0]) * W, float(p[1]) * H) for p in stroke["pts"]]
    if not pts:
        return w
    r = radius_px(stroke, W)
    soft = max(float(stroke.get("soft", 0.5)), SOFT_MIN)
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    x0, x1 = max(int(math.floor(min(xs) - r)) - 1, 0), min(int(math.ceil(max(xs) + r)) + 1, W)
    y0, y1 = max(int(math.floor(min(ys) - r)) - 1, 0), min(int(math.ceil(max(ys) + r)) + 1, H)
    if x0 >= x1 or y0 >= y1:
        return w
    yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float64)
    xx += 0.5
    yy += 0.5
    if len(pts) == 1:
        d = np.hypot(xx - pts[0][0], yy - pts[0][1])
    else:
        d = np.full(xx.shape, np.inf)
        for a, b in zip(pts[:-1], pts[1:]):
            d = np.minimum(d, _seg_dist(xx, yy, a, b))
    w[y0:y1, x0:x1] = np.clip((1.0 - d / r) / soft, 0.0, 1.0)
    return w


# ------------------------------------------------------------------ multiple strokes, eraser
def is_erase(stroke):
    return bool(stroke.get("erase"))


def weights(strokes, W, H, mask_fn=None):
    """Weight of all strokes of a light in their order (like layers
    in Photoshop): paint = maximum, erase = times (1 - erase weight) --
    an eraser only removes what was painted before it. mask_fn(stroke) ->
    bool mask or None (the mask the stroke was painted with)."""
    acc = np.zeros((int(H), int(W)), dtype=np.float64)
    for s in strokes:
        w = raster(s, W, H)
        if mask_fn is not None:
            m = mask_fn(s)
            if m is not None:
                w = np.where(m, w, 0.0)
        if is_erase(s):
            acc *= (1.0 - w)
        else:
            np.maximum(acc, w, out=acc)
    return acc


def settings(strokes):
    """Settings for the decision with multiple strokes: mode,
    sign and masks from the first painted stroke, softness averaged;
    points only with a single painted stroke (for the bend). None
    if only erasing was done."""
    paint = [s for s in strokes if not is_erase(s)]
    if not paint:
        return None
    out = json.loads(json.dumps(paint[0]))
    out["soft"] = float(sum(float(s.get("soft", 0.5)) for s in paint) / len(paint))
    if len(paint) > 1:
        out["pts"] = []
    return out


def outline(stroke, W, H, level=0.3):
    """Outline of the stroke at weight `level` as pixel polylines (for the
    flag card with outline)."""
    from . import contour as CT
    return CT.iso_lines(raster(stroke, W, H), level)


# ------------------------------------------------------------------ JSON
def _r4(v):
    if isinstance(v, float):
        return round(v, 4)
    if isinstance(v, (list, tuple)):
        return [_r4(x) for x in v]
    if isinstance(v, dict):
        return {k: _r4(x) for k, x in v.items()}
    return v


def encode(strokes):
    """List of strokes -> compact JSON (4 decimal places)."""
    return json.dumps(_r4(list(strokes)), separators=(",", ":"), sort_keys=True)


def decode(text):
    """JSON -> list of strokes ([] for empty or broken text)."""
    if not text:
        return []
    try:
        v = json.loads(text)
    except (ValueError, TypeError):
        return []
    if isinstance(v, dict):
        v = [v]
    return [s for s in v if isinstance(s, dict) and s.get("pts")]
