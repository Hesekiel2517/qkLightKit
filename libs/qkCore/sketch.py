# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Sketch preview (0.44.3.11, Leonard's idea: "draw lights into the viewport
without Octane having to reload ... computed live from the normal map and
the depth map and laid over the image ... when Octane is
paused"). Pure numpy maths, no Modo.

Input per light (from studio_markerlib.sketch_raw, grid of the image buffer):
    spec   reflection of the fixture (0..1, card texture, occluded = 0)
    diff   brightening of matte surfaces (unnormalized: Lambert, 1/r^2, area)
    I      strength (slIntensity)
The reference is the same value at the start of the sketch: the still image shows
the light like this. After that twice as bright means twice as strong -- moving
closer (1/r^2) or strength +1 EV.

Display: only the CHANGE since the start -- the still image already shows the
light (live 0.44.3.11: laying the full brightening over it once more put
a grey veil over the whole background). Brighter than at the start:
light colour with alpha (over the image like "Screen"), darker: black
with alpha. At the start you only see the white edge of the reflection (50 %).
Where the old reflection was and is no longer, it stays in the still image
(cannot be subtracted without Octane): dark veil with a dotted edge.
"""
import numpy as np

SPEC_A = 0.85        # opacity of a full reflection
DIFF_A = 0.55        # opacity of full brightening (as bright as at the start)
GAMMA = 0.6          # like the effect display (0.28)
DIFF_MAX = 1.6       # show brightening up to 1.6 x the start strength
DIFF_PCT = 99.0      # reference of the brightening: 99th percentile (single peaks at the edge disturb otherwise)
VEIL_A = 0.45        # veil over the old reflection
EDGE = 0.5           # edge at 50 %
# 0.44.3.11 stage 2: share per material class (qkAI.material.classify) --
# matte surfaces do not reflect the fixture (live: the matte pedestal top
# got a bright reflection in stage 1), metal barely brightens diffusely
SPEC_W = {"matte": 0.0, "emissive": 0.0, "glossy": 1.0, "metal": 1.0, "glass": 1.0, "unknown": 1.0}
DIFF_W = {"matte": 1.0, "emissive": 0.0, "glossy": 0.7, "metal": 0.1, "glass": 0.3, "unknown": 1.0}
SHADOW_SAMPLES = (0.0, 0.0), (0.6, 0.6), (-0.6, 0.6), (0.6, -0.6), (-0.6, -0.6)   # points on the fixture


def level(diff, ok=None):
    """Reference value of the brightening (robust maximum), > 0."""
    d = np.asarray(diff, dtype=np.float64)
    m = np.isfinite(d) & (d > 0)
    if ok is not None:
        m &= np.asarray(ok, dtype=bool)
    if not m.any():
        return 1.0
    return max(float(np.percentile(d[m], DIFF_PCT)), 1e-12)


def make_ref(raw):
    """Reference at the start of the sketch (what the still image shows)."""
    lev = level(raw["diff"], raw.get("ok"))
    return {"spec": np.asarray(raw["spec"], dtype=np.float64).copy(),
            "diff": np.clip(np.asarray(raw["diff"], dtype=np.float64) / lev, 0.0, DIFF_MAX),
            "level": lev, "I": float(raw.get("I", 1.0) or 0.0)}


def layer(raw, ref):
    """(s, d): reflection 0..1 and brightening relative to the start (0..DIFF_MAX)."""
    I0 = float(ref.get("I", 1.0) or 0.0)
    g = float(raw.get("I", 1.0) or 0.0) / I0 if I0 > 1e-12 else 1.0
    if raw.get("off"):
        g = 0.0
    s = np.clip(np.asarray(raw["spec"], dtype=np.float64) * g, 0.0, 1.0)
    d = np.clip(np.asarray(raw["diff"], dtype=np.float64) * g / ref["level"], 0.0, DIFF_MAX)
    return s, d


def _edge(m):
    return m & ~(np.roll(m, 1, 0) & np.roll(m, -1, 0) & np.roll(m, 1, 1) & np.roll(m, -1, 1))


def _gain(ds, dd, a_spec):
    """Opacity from the increase (>= 0) of reflection and brightening."""
    return 1.0 - (1.0 - a_spec * np.maximum(ds, 0.0) ** GAMMA) * \
        (1.0 - DIFF_A * np.minimum(np.maximum(dd, 0.0), 1.0) ** GAMMA)


def compose(layers, shape, inside=None, edges=True):
    """layers: [{"s", "d", "rgb", "old", "old_d"}] (old/old_d = state at the
    start; if missing: nothing) -> RGBA uint8 (h, w, 4). inside: mask of the
    grid points in the image (nothing outside). edges=False (0.44.3.14): edges
    not into the grid (then as lines from outline())."""
    h, w = shape
    keep_up = np.ones((h, w))
    keep_dn = np.ones((h, w))
    col = np.zeros((h, w, 3))
    wsum = np.zeros((h, w))
    new_edge = np.zeros((h, w), dtype=bool)
    old_edge = np.zeros((h, w), dtype=bool)
    zero = np.zeros((h, w))
    pool = np.zeros((h, w), dtype=bool)
    pool_rgb = np.ones(3)
    for L in layers:
        s, d = np.asarray(L["s"], dtype=np.float64), np.asarray(L["d"], dtype=np.float64)
        s0 = zero if L.get("old") is None else np.asarray(L["old"], dtype=np.float64)
        d0 = zero if L.get("old_d") is None else np.asarray(L["old_d"], dtype=np.float64)
        ds, dd = s - s0, np.minimum(d, DIFF_MAX) - np.minimum(d0, DIFF_MAX)
        up = _gain(ds, dd, SPEC_A)
        dn = _gain(-ds, -dd, VEIL_A)
        rgb = np.asarray(L.get("rgb", (1.0, 1.0, 1.0)), dtype=np.float64)
        col += up[..., None] * rgb[None, None, :]
        wsum += up
        keep_up *= (1.0 - up)
        keep_dn *= (1.0 - dn)
        on = s >= EDGE
        new_edge |= _edge(on)
        old_edge |= _edge(s0 >= EDGE) & ~on
        pm = L.get("pool")
        if pm is not None:                               # stage 2: edge of the light spot (spot cone)
            pool |= _edge(np.asarray(pm, dtype=bool))
            pool_rgb = rgb
    net = (1.0 - keep_up) - (1.0 - keep_dn)
    out = np.zeros((h, w, 4), dtype=np.uint8)
    rgb = np.where(wsum[..., None] > 1e-9, col / np.maximum(wsum, 1e-9)[..., None], 0.0)
    rgb = np.where(net[..., None] > 0.0, rgb, 0.0)                   # darker: black
    out[..., :3] = np.clip(rgb * 255.0, 0, 255).astype(np.uint8)
    out[..., 3] = np.clip(np.abs(net) * 255.0, 0, 255).astype(np.uint8)
    if not edges:
        if inside is not None:
            out[~np.asarray(inside, dtype=bool), 3] = 0
        return out
    jj, ii = np.indices((h, w))
    dots = old_edge & (((ii + jj) % 3) == 0)
    out[dots, :3] = (200, 200, 200)
    out[dots, 3] = 170
    pdots = pool & (((ii + jj) % 2) == 0) & ~new_edge
    out[pdots, :3] = np.clip(pool_rgb * 255.0, 0, 255).astype(np.uint8)
    out[pdots, 3] = 200
    out[new_edge, :3] = (255, 255, 255)
    out[new_edge, 3] = 230
    if inside is not None:
        out[~np.asarray(inside, dtype=bool), 3] = 0
    return out


# ------------------------------------------------------------------ edges as lines (0.44.3.14)
# Leonard: "the realtime preview is cool, but very jagged. Can it be
# smoother?" -- up to 0.44.3.13 the edges were single grid cells (at
# ~200 cells image width 5 px steps, the dots a checkerboard).
# Now isolines (marching squares) between the cell centers, linearly
# interpolated, as polylines -- the view draws them smoothed.
# case -> edge pairs; edges: 0 top (a-b), 1 right (b-c), 2 bottom (d-c), 3 left (a-d)
_MS = {1: ((3, 0),), 2: ((0, 1),), 3: ((3, 1),), 4: ((1, 2),), 6: ((0, 2),), 7: ((3, 2),),
       8: ((2, 3),), 9: ((2, 0),), 11: ((2, 1),), 12: ((1, 3),), 13: ((1, 0),), 14: ((0, 3),)}
_MS_SADDLE = {5: (((3, 0), (1, 2)), ((3, 2), (1, 0))), 10: (((0, 1), (2, 3)), ((0, 3), (2, 1)))}


def contours(F, level=EDGE, mask=None, min_pts=2):
    """Isolines of F (h, w) at level. Grid = cell centers; mask (h, w):
    only squares whose four corners lie in mask. Returns [[(x, y), ...]] in
    cell coordinates (x = column, y = row, center of cell 0 at 0.0)."""
    F = np.asarray(F, dtype=np.float64)
    h, w = F.shape
    if h < 2 or w < 2:
        return []
    G = F >= level
    a, b, c, d = G[:-1, :-1], G[:-1, 1:], G[1:, 1:], G[1:, :-1]
    case = a * 1 + b * 2 + c * 4 + d * 8
    ok = (case > 0) & (case < 15)
    if mask is not None:
        M = np.asarray(mask, dtype=bool)
        ok &= M[:-1, :-1] & M[:-1, 1:] & M[1:, 1:] & M[1:, :-1]
    jj, ii = np.nonzero(ok)
    if len(jj) == 0:
        return []
    cs = case[jj, ii]
    ctr = 0.25 * (F[jj, ii] + F[jj, ii + 1] + F[jj + 1, ii + 1] + F[jj + 1, ii])

    def eid(j, i, e):
        # edge as key: horizontal (j, i)-(j, i+1) = 2 k, vertical (j, i)-(j+1, i) = 2 k + 1
        if e == 0:
            return 2 * (j * w + i)
        if e == 2:
            return 2 * ((j + 1) * w + i)
        if e == 3:
            return 2 * (j * w + i) + 1
        return 2 * (j * w + i + 1) + 1

    def ept(k):
        o, q = k & 1, k >> 1
        j, i = divmod(q, w)
        if o == 0:
            f0, f1 = F[j, i], F[j, i + 1]
            t = (level - f0) / (f1 - f0) if f1 != f0 else 0.5
            return (i + min(max(t, 0.0), 1.0), float(j))
        f0, f1 = F[j, i], F[j + 1, i]
        t = (level - f0) / (f1 - f0) if f1 != f0 else 0.5
        return (float(i), j + min(max(t, 0.0), 1.0))

    nb = {}
    for j, i, k, m in zip(jj.tolist(), ii.tolist(), cs.tolist(), ctr.tolist()):
        pairs = _MS.get(k)
        if pairs is None:
            pairs = _MS_SADDLE[k][0 if m >= level else 1]
        for e0, e1 in pairs:
            u, v = eid(j, i, e0), eid(j, i, e1)
            nb.setdefault(u, []).append(v)
            nb.setdefault(v, []).append(u)
    lines, seen = [], set()
    # open ends first (degree 1), then closed rings
    starts = [k for k, v in nb.items() if len(v) == 1] + list(nb.keys())
    for st in starts:
        if st in seen:
            continue
        path, prev, cur = [st], None, st
        seen.add(st)
        while True:
            nxt = [q for q in nb[cur] if q != prev and q not in seen]
            if not nxt:
                if len(path) > 2 and st in nb[cur] and prev is not None:
                    path.append(st)                          # close the ring
                break
            prev, cur = cur, nxt[0]
            path.append(cur)
            seen.add(cur)
        if len(path) >= min_pts:
            lines.append([ept(k) for k in path])
    return lines


CALM_BLUR = 1.6        # 0.51.7: like the outline in the render image (ML.OUTLINE_*)
CALM_KEEP = 0.35
CALM_MIN_CELLS = 6.0
CALM_PASSES = 14


def _calm_lines(F, level, mask):
    """0.51.7 (Leonard: "in offline mode the preview is still so
    fragmented"): blurred, only the large pieces, smooth -- like the
    outline of the highlight since 0.51.2."""
    from . import contour as CT
    m = np.asarray(mask, dtype=bool)
    G = CT.blur_valid(np.where(m, np.asarray(F, dtype=np.float64), 0.0), m, CALM_BLUR)
    lines = [ln for ln in CT.iso_lines(G, level, m) if len(ln) > 2]
    lines = CT.keep_main(lines, CALM_KEEP, CALM_MIN_CELLS)
    return [[(float(x), float(y)) for x, y in CT.smooth_line(ln, CALM_PASSES)] for ln in lines]


def outline(layers, shape, inside=None, calm=False):
    """Edges of the sketch as lines: [{"kind": "new" | "old" | "pool",
    "rgb": (r, g, b), "pts": [(x, y), ...]}] in cell coordinates. new = edge
    of the reflection now (50 %), old = edge at the start where there is none
    now (dotted), pool = edge of a spot's light pool. calm (0.51.7):
    calm like the outline in the render image."""
    h, w = shape
    ins = np.ones((h, w), dtype=bool) if inside is None else np.asarray(inside, dtype=bool)
    lines_of = (lambda F, lev, m: _calm_lines(F, lev, m)) if calm else (lambda F, lev, m: contours(F, lev, m))
    out = []
    for L in layers:
        s = np.asarray(L["s"], dtype=np.float64)
        rgb = tuple(float(v) for v in L.get("rgb", (1.0, 1.0, 1.0)))
        for pts in lines_of(s, EDGE, ins):
            out.append({"kind": "new", "rgb": rgb, "pts": pts})
        if L.get("old") is not None:
            s0 = np.asarray(L["old"], dtype=np.float64)
            if calm:
                s0 = np.where(s >= EDGE, 0.0, s0)        # only where there is no reflection any more
                for pts in lines_of(s0, EDGE, ins):
                    out.append({"kind": "old", "rgb": rgb, "pts": pts})
            else:
                gone = ins & ~(s >= EDGE)
                for pts in contours(s0, EDGE, gone):
                    out.append({"kind": "old", "rgb": rgb, "pts": pts})
        if L.get("pool") is not None:
            pm = np.asarray(L["pool"], dtype=np.float64)
            for pts in lines_of(pm, 0.5, ins):
                out.append({"kind": "pool", "rgb": rgb, "pts": pts})
    return out


# ------------------------------------------------------------------ flags (stage 2)
def emitter_points(centre, U, V, samples=SHADOW_SAMPLES):
    """Points on the fixture: centre + u*U + v*V (U, V = half edges)."""
    c, U, V = (np.asarray(a, dtype=np.float64) for a in (centre, U, V))
    return np.asarray([c + u * U + v * V for u, v in samples])


def _plane(poly):
    Q = np.asarray(poly, dtype=np.float64)
    c = Q.mean(axis=0)
    n = np.zeros(3)
    for i in range(len(Q)):                              # Newell: for polygons too
        a, b = Q[i] - c, Q[(i + 1) % len(Q)] - c
        n += np.cross(a, b)
    ln = np.linalg.norm(n)
    if ln < 1e-12:
        return None
    n /= ln
    e1 = Q[0] - c
    e1 -= n * (e1 @ n)
    e1 /= max(np.linalg.norm(e1), 1e-12)
    e2 = np.cross(n, e1)
    return c, n, e1, e2, np.stack([(Q - c) @ e1, (Q - c) @ e2], axis=1)


def blocked(P, S, poly):
    """Does the segment P -> S (per point, S also (3,)) hit the planar polygon poly
    (world points)? bool (N,)."""
    P = np.asarray(P, dtype=np.float64)
    S = np.broadcast_to(np.asarray(S, dtype=np.float64), P.shape)
    pl = _plane(poly)
    if pl is None:
        return np.zeros(P.shape[:-1], dtype=bool)
    c, n, e1, e2, Q2 = pl
    d = S - P
    den = d @ n
    t = ((c - P) @ n) / np.where(np.abs(den) < 1e-12, 1e-12, den)
    X = P + d * t[..., None]
    x, y = (X - c) @ e1, (X - c) @ e2
    inside = np.zeros(x.shape, dtype=bool)
    for i in range(len(Q2)):                              # ray toward +x, count edges
        (x1, y1), (x2, y2) = Q2[i], Q2[(i + 1) % len(Q2)]
        cross = (y1 > y) != (y2 > y)
        xi = x1 + (y - y1) * (x2 - x1) / ((y2 - y1) if abs(y2 - y1) > 1e-15 else 1e-15)
        inside ^= cross & (x < xi)
    return inside & (t > 1e-6) & (t < 1.0 - 1e-6) & (np.abs(den) > 1e-12)


def visibility(P, samples, polys):
    """Share of the fixture points samples (k, 3) that P sees without a flag
    in between (0..1, (N,)). Without flags 1."""
    P = np.asarray(P, dtype=np.float64)
    if not polys:
        return np.ones(P.shape[:-1])
    vis = np.zeros(P.shape[:-1])
    for S in samples:
        free = np.ones(P.shape[:-1], dtype=bool)
        for poly in polys:
            free &= ~blocked(P, S, poly)
        vis += free
    return vis / float(len(samples))
