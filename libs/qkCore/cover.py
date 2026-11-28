# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""0.51.12: fixture whose reflection fully covers a circled surface
(Leonard: "on the windscreen not the whole glass is taken into account" --
chosen: "on the principle of Move").

As with Move, the kit only asks per point: which direction is reflected
here? For points on the border and inside the surface the reflection ray hits
the fixture plane (distance L from the pivot, across direction D); the
fixture becomes the smallest rectangle in this plane that contains all hits
(direction and rotation such that the area is smallest). No estimate
from distributions -- what lies in the surface lies in the reflection.
No Modo."""

import math

import numpy as np

from . import markers as MK
from . import placement as PL

ANGLE_STEP = 1.0           # degrees: rotations for the smallest rectangle
ITERS = 3                  # re-aim the direction at the rectangle center
TRIM = 0.25                # percent: this many outliers per side (pixels at edges/gaps)
SIZE_MAX = 90.0            # degrees (slSize)
SIZE_MIN = 0.5
STRETCH_RANGE = (0.1, 10.0)
MIN_DOT = 0.05             # ray almost parallel to the plane: does not count


def reflect(V, N):
    V = np.asarray(V, dtype=np.float64)
    N = np.asarray(N, dtype=np.float64)
    N = N / np.maximum(np.linalg.norm(N, axis=-1, keepdims=True), 1e-12)
    flip = np.sum(V * N, axis=-1, keepdims=True) > 0.0      # back side: normal toward the camera
    N = np.where(flip, -N, N)
    return V - 2.0 * np.sum(V * N, axis=-1, keepdims=True) * N


def rays(P, N, eye):
    """Reflection directions (n, 3) for points P (n, 3) with normals N, eye eye."""
    P = np.asarray(P, dtype=np.float64)
    V = P - np.asarray(eye, dtype=np.float64)[None, :]
    V /= np.maximum(np.linalg.norm(V, axis=1, keepdims=True), 1e-12)
    return reflect(V, N)


def _sphere_dirs(P, R, piv, L):
    m = P - piv
    b = np.sum(m * R, axis=1)
    disc = b * b - (np.sum(m * m, axis=1) - L * L)
    ok = disc >= 0.0
    s = -b + np.sqrt(np.maximum(disc, 0.0))
    ok &= s > 0
    Q = P + R * s[:, None]
    d = Q - piv
    d /= np.maximum(np.linalg.norm(d, axis=1, keepdims=True), 1e-12)
    return d, ok


def _plane_hits(P, R, centre, D):
    den = R @ D
    t = ((centre - P) @ D) / np.where(np.abs(den) < 1e-9, 1e-9, den)
    ok = (den > MIN_DOT) & (t > 0)
    return P + R * t[:, None], ok


def _extent(a, lo, hi):
    if TRIM > 0 and len(a) > 20:
        return float(np.percentile(a, lo)), float(np.percentile(a, hi))
    return float(a.min()), float(a.max())


def min_rect(u, v, step=ANGLE_STEP):
    """Smallest rectangle around the points (u, v): (theta degrees, center (u, v),
    half sides (ha along theta, hb across))."""
    best = None
    lo, hi = TRIM, 100.0 - TRIM
    for th in np.arange(0.0, 180.0, step):
        c, s = math.cos(math.radians(th)), math.sin(math.radians(th))
        pa = u * c + v * s
        pb = -u * s + v * c
        a0, a1 = _extent(pa, lo, hi)
        b0, b1 = _extent(pb, lo, hi)
        area = (a1 - a0) * (b1 - b0)
        if best is None or area < best[0] - 1e-12:
            best = (area, th, (a0, a1, b0, b1))
    _area, th, (a0, a1, b0, b1) = best
    c, s = math.cos(math.radians(th)), math.sin(math.radians(th))
    ma, mb = 0.5 * (a0 + a1), 0.5 * (b0 + b1)
    return th, (ma * c - mb * s, ma * s + mb * c), (0.5 * (a1 - a0), 0.5 * (b1 - b0))


def fit(P, N, eye, piv, L):
    """Fixture (distance L around the pivot piv) whose reflection covers all points
    P (n, 3) with normals N. Returns dict az, el, rot (degrees, like
    markers.frame), size (degrees), stretch, hw, hh (metres), dir, n (points
    used), clipped (size limited) -- or None."""
    P = np.asarray(P, dtype=np.float64).reshape(-1, 3)
    N = np.asarray(N, dtype=np.float64).reshape(-1, 3)
    piv = np.asarray(piv, dtype=np.float64)
    L = float(L)
    if len(P) < 3 or L <= 0:
        return None
    R = rays(P, N, eye)
    d, ok = _sphere_dirs(P, R, piv, L)
    if ok.sum() < 3:
        return None
    D = d[ok].mean(axis=0)
    D /= max(np.linalg.norm(D), 1e-12)
    th = 0.0
    for _ in range(ITERS):
        az, el = PL.az_el_from_dir(tuple(D))
        D_, X0, Y0 = (np.asarray(v, dtype=np.float64) for v in MK.frame(az, el, 0.0))
        centre = piv + D_ * L
        H, okp = _plane_hits(P, R, centre, D_)
        if okp.sum() < 3:
            return None
        loc = H[okp] - centre
        u, v = loc @ X0, loc @ Y0
        th, (cu, cv), _half = min_rect(u, v)
        C2 = centre + X0 * cu + Y0 * cv
        D = C2 - piv
        D /= max(np.linalg.norm(D), 1e-12)
    # last pass: plane of the final direction, rectangle around its center (the fixture
    # sits on D) -- half sides up to the farthest point per direction
    az, el = PL.az_el_from_dir(tuple(D))
    D_, X0, Y0 = (np.asarray(v, dtype=np.float64) for v in MK.frame(az, el, 0.0))
    centre = piv + D_ * L
    H, okp = _plane_hits(P, R, centre, D_)
    if okp.sum() < 3:
        return None
    loc = H[okp] - centre
    u, v = loc @ X0, loc @ Y0
    c, s = math.cos(math.radians(th)), math.sin(math.radians(th))
    pa, pb = u * c + v * s, -u * s + v * c
    a0, a1 = _extent(pa, TRIM, 100.0 - TRIM)
    b0, b1 = _extent(pb, TRIM, 100.0 - TRIM)
    ha, hb = max(abs(a0), abs(a1)), max(abs(b0), abs(b1))
    used = int(okp.sum())
    hw, hh = max(ha, 1e-6), max(hb, 1e-6)              # X of the fixture = direction theta
    size = 2.0 * math.degrees(math.atan(hh / L))
    clipped = size > SIZE_MAX
    size = min(max(size, SIZE_MIN), SIZE_MAX)
    stretch = min(max(hw / hh, STRETCH_RANGE[0]), STRETCH_RANGE[1])
    rot = th if th <= 90.0 else th - 180.0
    return {"az": az, "el": el, "rot": rot, "size": size, "stretch": stretch, "hw": hw, "hh": hh,
            "dir": tuple(float(x) for x in D), "n": used, "clipped": bool(clipped or stretch != hw / hh)}


def covered(P, N, eye, piv, L, f):
    """Share of points whose reflection lies in fixture f (check)."""
    P = np.asarray(P, dtype=np.float64).reshape(-1, 3)
    R = rays(P, N, eye)
    D, X, Y = (np.asarray(v, dtype=np.float64) for v in MK.frame(f["az"], f["el"], f["rot"]))
    centre = np.asarray(piv, dtype=np.float64) + D * float(L)
    H, ok = _plane_hits(P, R, centre, D)
    hh = float(L) * math.tan(math.radians(f["size"]) * 0.5)
    hw = hh * f["stretch"]
    x = ((H - centre) @ X) / hw
    y = ((H - centre) @ Y) / hh
    ins = ok & (np.abs(x) <= 1.0 + 1e-6) & (np.abs(y) <= 1.0 + 1e-6)
    return float(ins.mean()) if len(ins) else 0.0


# ------------------------------------------------------------------ 0.51.13 main surface
# Leonard (windscreen, 0.51.12): "the polygon tool does not seem to work yet". Live
# the geometry image showed the interior behind the glass on a good two thirds of
# the windscreen (normals spread over 130 degrees); the fixture trying to cover all that
# hit 90 degrees and covered 7 %. What is meant is the glass: the largest smooth
# surface in the selection is continued over the whole selection (quadric), what
# lies behind it counts as glass, what lies in front (frame, wipers) is dropped.
MAIN_SHARE = 0.85          # if this much lies on one smooth surface, the selection is used as is
FIT_MAX = 4000             # points for the quadric
EXT_TOL = 0.02             # distance to the surface (share of its size) that still belongs to it
EXT_ANG = 20.0             # degrees: normal this close to the surface means the point belongs to it
EXT_MAX_TURN = 70.0        # degrees: continued surface rotated at most this far
REFIT = 2


def _frame(P, N, eye):
    c = P.mean(axis=0)
    n = N.mean(axis=0)
    if np.dot(n, c - np.asarray(eye, dtype=np.float64)) > 0:
        n = -n
    n /= max(np.linalg.norm(n), 1e-12)
    a = np.array([1.0, 0.0, 0.0]) if abs(n[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    e1 = np.cross(n, a)
    e1 /= np.linalg.norm(e1)
    e2 = np.cross(n, e1)
    return c, n, e1, e2


def _design(u, v):
    return np.stack([u * u, u * v, v * v, u, v, np.ones_like(u)], axis=-1)


def quadric(P, fr):
    """Height field w = a u^2 + b uv + c v^2 + d u + e v + f over the plane fr."""
    c, n, e1, e2 = fr
    Q = P - c
    u, v, w = Q @ e1, Q @ e2, Q @ n
    if len(P) > FIT_MAX:
        k = int(math.ceil(len(P) / float(FIT_MAX)))
        u, v, w = u[::k], v[::k], w[::k]
    coef, *_ = np.linalg.lstsq(_design(u, v), w, rcond=None)
    return coef


def _height(coef, u, v):
    a, b, c, d, e, f = coef
    h = a * u * u + b * u * v + c * v * v + d * u + e * v + f
    hu = 2 * a * u + b * v + d
    hv = b * u + 2 * c * v + e
    return h, hu, hv


def surface_hits(eye, V, fr, coef, iters=8):
    """Rays eye + t V against the quadric: points, normals (toward the camera), t, valid."""
    c, n, e1, e2 = fr
    eye = np.asarray(eye, dtype=np.float64)
    o = eye - c
    ou, ov, ow = o @ e1, o @ e2, o @ n
    vu, vv, vw = V @ e1, V @ e2, V @ n
    den = np.where(np.abs(vw) < 1e-9, -1e-9, vw)
    t = (coef[5] - ow) / den
    for _ in range(iters):
        u, v = ou + t * vu, ov + t * vv
        h, hu, hv = _height(coef, u, v)
        F = ow + t * vw - h
        dF = vw - hu * vu - hv * vv
        t = t - F / np.where(np.abs(dF) < 1e-9, -1e-9, dF)
    u, v = ou + t * vu, ov + t * vv
    h, hu, hv = _height(coef, u, v)
    F = ow + t * vw - h
    Nq = n[None, :] - hu[:, None] * e1[None, :] - hv[:, None] * e2[None, :]
    Nq /= np.maximum(np.linalg.norm(Nq, axis=1, keepdims=True), 1e-12)
    Pq = eye[None, :] + V * t[:, None]
    flip = np.sum(Nq * V, axis=1) > 0
    Nq[flip] *= -1.0
    return Pq, Nq, t, np.isfinite(t) & (t > 0) & (np.abs(F) < 1e-4 + 1e-3 * np.abs(t))


def main_surface(P, N, lab, eye):
    """Points P, normals N (n, 3) of a circled surface, lab (n,) the
    surface number per point (-1 = none). Returns (P, N, info): the largest
    smooth surface continued over the whole selection -- points on it stay,
    points behind it (seen through glass) are replaced by the surface, points
    in front (frame, wipers, edges) are dropped. If MAIN_SHARE already lies on one
    surface or there is none: unchanged."""
    P = np.asarray(P, dtype=np.float64).reshape(-1, 3)
    N = np.asarray(N, dtype=np.float64).reshape(-1, 3)
    info = {"mode": "as is", "n": len(P)}
    if lab is None or len(P) < 20:
        return P, N, info
    lab = np.asarray(lab).reshape(-1)
    ids, cnt = np.unique(lab[lab >= 0], return_counts=True)
    if not len(ids):
        return P, N, info
    k = int(ids[np.argmax(cnt)])
    seed = lab == k
    share = float(seed.mean())
    info.update(share=round(share, 3), label=k)
    if share >= MAIN_SHARE or seed.sum() < 20:
        return P, N, info
    eye_ = np.asarray(eye, dtype=np.float64)
    V = P - eye_[None, :]
    V /= np.maximum(np.linalg.norm(V, axis=1, keepdims=True), 1e-12)
    inl = seed
    for _ in range(REFIT + 1):
        fr = _frame(P[inl], N[inl], eye_)
        coef = quadric(P[inl], fr)
        c, n, e1, e2 = fr
        Q = P[inl] - c
        size = max(float(np.ptp(Q @ e1)), float(np.ptp(Q @ e2)), 1e-6)
        tol = EXT_TOL * size
        Pq, Nq, tq, ok = surface_hits(eye_, V, fr, coef)
        ta = np.sum((P - eye_[None, :]) * V, axis=1)
        Nf = N / np.maximum(np.linalg.norm(N, axis=1, keepdims=True), 1e-12)
        Nf = np.where((np.sum(Nf * V, axis=1) > 0)[:, None], -Nf, Nf)
        on = ok & (np.abs(ta - tq) < tol) & (np.sum(Nf * Nq, axis=1) > math.cos(math.radians(EXT_ANG)))
        if on.sum() < 20:
            break
        inl = on
    turn = np.sum(Nq * n[None, :], axis=1) > math.cos(math.radians(EXT_MAX_TURN))
    on = inl & ok
    behind = ok & ~on & (ta > tq + tol) & turn
    Pout = np.concatenate([P[on], Pq[behind]])
    Nout = np.concatenate([Nf[on], Nq[behind]])
    info.update(mode="main surface", on=int(on.sum()), behind=int(behind.sum()),
                dropped=int(len(P) - on.sum() - behind.sum()), size=round(size, 3))
    if len(Pout) < 20:
        return P, N, dict(info, mode="as is (too few)")
    return Pout, Nout, info
