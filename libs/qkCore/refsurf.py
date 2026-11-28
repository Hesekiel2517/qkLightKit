# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Reference surface of a light (0.38) -- pure numpy maths, no lx.

For the reflection it is not every chamfer of a CAD product that counts but the
surface the light aims at. It is extracted from the frame buffer (position and
normal per pixel, from Octane's info passes) and replaced by an ideal
plane. The reflection on the plane is one continuous shape (for
an area light the mirror image of the card) -- without noise and without the
interruptions caused by details.

LIVE Quira (2026-11-02): front face of the frame 28 540 pixels (35 % of the
product), deviation from the plane < 0.001 mm; the current reflection of the
softbox matches the ideal one there to 99.9 %.
"""

from collections import deque

import numpy as np

TOL_DEG = 5.0          # deviation from the normal at the start point
STEP_DEG = 3.0         # deviation between neighbouring pixels (else an edge)
MIN_PIXELS = 400       # smaller regions are details, not a reference surface
PLANE_REL = 0.004      # plane if RMS distance < 0.4 % of the extent


def nearest_ok(ok, x, y):
    """Nearest valid pixel to (x, y) (index coordinates) or None."""
    He, We = ok.shape
    xi, yi = int(round(x)), int(round(y))
    if 0 <= xi < We and 0 <= yi < He and ok[yi, xi]:
        return xi, yi
    ys, xs = np.nonzero(ok)
    if not len(xs):
        return None
    k = int(np.argmin((xs - x) ** 2 + (ys - y) ** 2))
    return int(xs[k]), int(ys[k])


GAP_K = 4.0     # 0.40.6: step along the normal > GAP_K x pixel spacing = edge


def _continuous(P, N, ok):
    """(right, down): neighbouring pixels are spatially connected -- their distance
    along the normal is at most GAP_K times the typical pixel spacing.
    Separates parallel surfaces at different depths (e.g. a frame and the
    surface behind it) that would be one by their normals alone."""
    P = np.asarray(P, dtype=np.float64)
    dxr = P[:, 1:] - P[:, :-1]
    dxd = P[1:, :] - P[:-1, :]
    okr = ok[:, :-1] & ok[:, 1:]
    okd = ok[:-1, :] & ok[1:, :]
    lens = np.concatenate([np.linalg.norm(dxr[okr], axis=-1), np.linalg.norm(dxd[okd], axis=-1)])
    if not len(lens):
        return okr, okd
    gap = GAP_K * max(float(np.median(lens)), 1e-9)
    right = okr & (np.abs(np.sum(dxr * N[:, :-1], axis=-1)) < gap)
    down = okd & (np.abs(np.sum(dxd * N[:-1, :], axis=-1)) < gap)
    return right, down


def grow(N, ok, seed, tol_deg=TOL_DEG, step_deg=STEP_DEG, P=None):
    """Contiguous region of equal orientation around seed=(x, y)."""
    He, We = ok.shape
    sx, sy = seed
    n0 = N[sy, sx]
    near = ok & ((N @ n0) > np.cos(np.radians(tol_deg)))
    cs = np.cos(np.radians(step_deg))
    # neighbourhoods vectorised once: right / below similar?
    right = near[:, :-1] & near[:, 1:] & (np.sum(N[:, :-1] * N[:, 1:], axis=-1) > cs)
    down = near[:-1, :] & near[1:, :] & (np.sum(N[:-1, :] * N[1:, :], axis=-1) > cs)
    if P is not None:                                  # 0.40.6
        cr_, cd_ = _continuous(P, N, ok)
        right &= cr_
        down &= cd_
    seen = np.zeros(ok.shape, dtype=bool)
    if not near[sy, sx]:
        return seen
    seen[sy, sx] = True
    dq = deque([(sy, sx)])
    while dq:
        y, x = dq.popleft()
        if x + 1 < We and right[y, x] and not seen[y, x + 1]:
            seen[y, x + 1] = True
            dq.append((y, x + 1))
        if x > 0 and right[y, x - 1] and not seen[y, x - 1]:
            seen[y, x - 1] = True
            dq.append((y, x - 1))
        if y + 1 < He and down[y, x] and not seen[y + 1, x]:
            seen[y + 1, x] = True
            dq.append((y + 1, x))
        if y > 0 and down[y - 1, x] and not seen[y - 1, x]:
            seen[y - 1, x] = True
            dq.append((y - 1, x))
    return seen


def fit_plane(P, eye=None):
    """(centre, normal, rms, extent) of a best-fit plane. The normal points
    towards the camera if eye is given. extent = largest extent."""
    P = np.asarray(P, dtype=np.float64)
    c = P.mean(axis=0)
    _u, _s, vt = np.linalg.svd(P - c, full_matrices=False)
    n = vt[2]
    if eye is not None and n @ (np.asarray(eye, dtype=np.float64) - c) < 0:
        n = -n
    d = (P - c) @ n
    ext = (P - c) @ vt[:2].T
    extent = float(max(ext[:, 0].max() - ext[:, 0].min(), ext[:, 1].max() - ext[:, 1].min()))
    return c, n, float(np.sqrt(np.mean(d * d))), extent


def surface(P, N, ok, seed_xy, eye):
    """Reference surface around seed_xy (EXR pixels): dict kind="plane", c, n, mask,
    rms, extent, pixels -- or None (too small / not planar)."""
    s = nearest_ok(ok, *seed_xy)
    if s is None:
        return None
    m = grow(N, ok, s, P=P)
    k = int(m.sum())
    if k < MIN_PIXELS:
        return None
    c, n, rms, ext = fit_plane(P[m], eye)
    if ext <= 0 or rms > PLANE_REL * ext:
        return None                     # curved: no ideal surface (yet)
    return {"kind": "plane", "c": c, "n": n, "mask": m, "rms": rms, "extent": ext,
            "pixels": k, "seed": s}


def quad_grid(W, n):
    """0.44.3.9: n x n points in the quad W (4 x 3, corners in order), bilinear,
    cell centres -- to check how much of it lies on a surface."""
    W = np.asarray(W, dtype=np.float64)
    s = (np.arange(int(n)) + 0.5) / float(n)
    a, b = np.meshgrid(s, s)
    a, b = a.ravel()[:, None], b.ravel()[:, None]
    return (1 - a) * (1 - b) * W[0] + a * (1 - b) * W[1] + a * b * W[2] + (1 - a) * b * W[3]


def plane_hits(eye, D, c, n):
    """Rays eye + t*D against the plane: (P, valid). D (k, 3)."""
    eye = np.asarray(eye, dtype=np.float64)
    D = np.asarray(D, dtype=np.float64)
    den = D @ n
    t = ((np.asarray(c) - eye) @ n) / np.where(np.abs(den) < 1e-12, 1e-12, den)
    valid = (t > 0) & (np.abs(den) > 1e-6)
    return eye[None] + D * np.where(valid, t, 0.0)[:, None], valid


def in_mask(mask, ex, ey):
    """Do the EXR pixels (ex, ey) (continuous, index) lie in the mask?"""
    He, We = mask.shape
    xi = np.floor(np.asarray(ex) + 0.5).astype(np.int64)
    yi = np.floor(np.asarray(ey) + 0.5).astype(np.int64)
    inside = (xi >= 0) & (xi < We) & (yi >= 0) & (yi < He)
    out = np.zeros(xi.shape, dtype=bool)
    out[inside] = mask[yi[inside], xi[inside]]
    return out


def split_by(lines, test):
    """Split polylines into pieces: (inside, outside) by test(x, y) -> bool."""
    inner, outer = [], []
    for ln in lines:
        if len(ln) < 2:
            continue
        flags = [bool(test(q[0], q[1])) for q in ln]
        cur, cf = [ln[0]], flags[0]
        for q, f in zip(ln[1:], flags[1:]):
            if f == cf:
                cur.append(q)
            else:
                cur.append(q)                    # transition belongs to both
                (inner if cf else outer).append(cur)
                cur, cf = [q], f
        (inner if cf else outer).append(cur)
    return [l for l in inner if len(l) > 1], [l for l in outer if len(l) > 1]


# ---------------------------------------------------------------- segment surfaces (0.39)
def segment(N, ok, step_deg=STEP_DEG, min_pixels=MIN_PIXELS, seed_deg=None, P=None):
    """Split the whole product into contiguous surfaces (for
    highlighting on hover). Returns (labels, sizes): labels (H, W)
    int32, -1 = no product or detail (surface < min_pixels). LIVE Quira
    800 x 800: 16 surfaces >= 400 px cover 92.5 %, 0.26 s."""
    He, We = ok.shape
    cs = np.cos(np.radians(step_deg))
    # 0.40.6: seed_deg -- additionally at most this far from the start normal
    # (otherwise at high resolution the surface creeps in small steps
    # over roundings onto neighbouring surfaces)
    cseed = np.cos(np.radians(seed_deg)) if seed_deg else None
    right = ok[:, :-1] & ok[:, 1:] & (np.sum(N[:, :-1] * N[:, 1:], axis=-1) > cs)
    down = ok[:-1, :] & ok[1:, :] & (np.sum(N[:-1, :] * N[1:, :], axis=-1) > cs)
    if P is not None:                                  # 0.40.6: also spatially connected
        cr_, cd_ = _continuous(P, N, ok)
        right &= cr_
        down &= cd_
    lab = np.full(ok.shape, -1, dtype=np.int32)
    sizes = []
    n = 0
    for sy, sx in zip(*np.nonzero(ok)):
        if lab[sy, sx] >= 0:
            continue
        lab[sy, sx] = n
        dq = deque([(sy, sx)])
        k = 1
        s0 = N[sy, sx]
        near = (lambda yy, xx: True) if cseed is None else \
            (lambda yy, xx: float(N[yy, xx] @ s0) > cseed)
        while dq:
            y, x = dq.popleft()
            if x + 1 < We and right[y, x] and lab[y, x + 1] < 0 and near(y, x + 1):
                lab[y, x + 1] = n; dq.append((y, x + 1)); k += 1
            if x > 0 and right[y, x - 1] and lab[y, x - 1] < 0 and near(y, x - 1):
                lab[y, x - 1] = n; dq.append((y, x - 1)); k += 1
            if y + 1 < He and down[y, x] and lab[y + 1, x] < 0 and near(y + 1, x):
                lab[y + 1, x] = n; dq.append((y + 1, x)); k += 1
            if y > 0 and down[y - 1, x] and lab[y - 1, x] < 0 and near(y - 1, x):
                lab[y - 1, x] = n; dq.append((y - 1, x)); k += 1
        sizes.append(k)
        n += 1
    sizes = np.asarray(sizes, dtype=np.int64)
    if not len(sizes):
        return lab, sizes
    # drop details (small surfaces), compact the numbers (large -> small)
    keep = np.nonzero(sizes >= min_pixels)[0]
    keep = keep[np.argsort(-sizes[keep])]
    remap = np.full(len(sizes), -1, dtype=np.int32)
    remap[keep] = np.arange(len(keep), dtype=np.int32)
    out = np.where(lab >= 0, remap[np.maximum(lab, 0)], -1).astype(np.int32)
    return out, sizes[keep]


def plane_basis(P, n):
    """Two directions in the plane along the principal axes of the points (the
    edges of a rectangular surface) -- e1 lengthwise, e2 across, e1 x e2 = n."""
    P = np.asarray(P, dtype=np.float64)
    n = np.asarray(n, dtype=np.float64)
    c = P.mean(axis=0)
    Q = (P - c) - np.outer((P - c) @ n, n)
    _u, _s, vt = np.linalg.svd(Q, full_matrices=False)
    e1 = vt[0] - (vt[0] @ n) * n
    e1 /= np.linalg.norm(e1)
    e2 = np.cross(n, e1)
    return e1, e2


def surface_from_mask(P, mask, eye):
    """Reference surface (like surface) for a finished mask, or None."""
    k = int(mask.sum())
    if k < MIN_PIXELS:
        return None
    c, n, rms, ext = fit_plane(P[mask], eye)
    if ext <= 0 or rms > PLANE_REL * ext:
        return None
    ys, xs = np.nonzero(mask)
    return {"kind": "plane", "c": c, "n": n, "mask": mask, "rms": rms, "extent": ext,
            "pixels": k, "seed": (int(xs[len(xs) // 2]), int(ys[len(ys) // 2]))}


# ---------------------------------------------------------------- Scrim (0.39)
def mirror_point(X, c, n):
    X = np.asarray(X, dtype=np.float64)
    return X - 2.0 * ((X - c) @ n)[..., None] * n if X.ndim > 1 else X - 2.0 * ((X - c) @ n) * n


def rect_on_plane(A, B, c, n, e1, e2):
    """Rectangle on the plane with diagonal A -> B, edges along e1/e2.
    Corners in winding order (A corner first)."""
    A, B = np.asarray(A, dtype=np.float64), np.asarray(B, dtype=np.float64)
    d = B - A
    a, b = d @ e1, d @ e2
    return np.array([A, A + a * e1, A + a * e1 + b * e2, A + b * e2])


def solve_scrim(eye, c, n, quad, dist, frame, az_el, iters=4):
    """Area light whose reflection in the plane (c, n) covers the quad
    (4 world points on the plane) -- exactly via the mirror image of the
    camera: points of the reflection lie on lines from the mirrored
    camera E' through the surface points; these intersect the light.

    frame(az, el, rot) -> (D, X, Y); az_el(D) -> (az, el) (as in the kit).
    Returns dict pivot, D, dist, az, el, rotation, size (degrees, full height),
    stretch, card (centre, D, X, Y, hw, hh) -- or None."""
    E = np.asarray(eye, dtype=np.float64)
    c = np.asarray(c, dtype=np.float64)
    n = np.asarray(n, dtype=np.float64)
    if n @ (E - c) < 0:
        n = -n
    Q = np.asarray(quad, dtype=np.float64)
    Ev = mirror_point(E, c, n)

    def evaluate(pivot):
        V = pivot - E
        V = V / np.linalg.norm(V)
        R = V - 2.0 * (V @ n) * n                      # mirror direction at the pivot
        if R @ n <= 1e-4:
            return None                                # grazing view
        Cc = pivot + R * dist
        az, el = az_el(tuple(R))
        _D, X0, Y0 = (np.asarray(v, dtype=np.float64) for v in frame(az, el, 0.0))
        den = (Q - Ev) @ R
        if (den <= 1e-9).any():
            return None
        s = ((Cc - Ev) @ R) / den
        K = Ev + (Q - Ev) * s[:, None]                 # corners on the light's plane
        g = K[1] - K[0]                                # first edge = lengthwise direction
        rot = float(np.degrees(np.arctan2(g @ Y0, g @ X0)))
        D, X, Y = (np.asarray(v, dtype=np.float64) for v in frame(az, el, rot))
        u, v = (K - Cc) @ X, (K - Cc) @ Y
        return az, el, rot, D, X, Y, Cc, u, v

    pivot = Q.mean(axis=0)
    ev = None
    for _ in range(iters):
        ev = evaluate(pivot)
        if ev is None:
            return None
        az, el, rot, D, X, Y, Cc, u, v = ev
        uc, vc = 0.5 * (u.max() + u.min()), 0.5 * (v.max() + v.min())
        if abs(uc) < 1e-7 * dist and abs(vc) < 1e-7 * dist:
            break
        # centre of the light onto the centre of the corners: new pivot = surface point
        # whose mirror ray points there (line E' -> new centre intersects the plane)
        Cn = Cc + uc * X + vc * Y
        dd = Cn - Ev
        pivot = Ev + dd * (((c - Ev) @ n) / (dd @ n))
    ev = evaluate(pivot)
    if ev is None:
        return None
    az, el, rot, D, X, Y, Cc, u, v = ev
    hw = 0.5 * float(u.max() - u.min())
    hh = 0.5 * float(v.max() - v.min())
    if hh <= 1e-9 or hw <= 1e-9:
        return None
    size = float(np.degrees(2.0 * np.arctan(hh / dist)))
    return {"pivot": tuple(pivot), "D": tuple(D), "dist": float(dist), "az": float(az), "el": float(el),
            "rotation": rot, "size": size, "stretch": hw / hh,
            "card": {"centre": tuple(pivot + np.asarray(D) * dist), "D": tuple(D), "X": tuple(X),
                     "Y": tuple(Y), "hw": hw, "hh": hh}}



def card_reflection_quad(eye, c, n, card):
    """0.39.3: corners of the reflection of a rectangular light (card: centre, X, Y,
    hw, hh) in the plane (c, n) -- 4 world points (corners -X-Y, +X-Y, +X+Y, -X+Y)
    or None. Inverse of solve_scrim."""
    E = np.asarray(eye, dtype=np.float64)
    c = np.asarray(c, dtype=np.float64)
    n = np.asarray(n, dtype=np.float64)
    if n @ (E - c) < 0:
        n = -n
    C = np.asarray(card["centre"], dtype=np.float64)
    X = np.asarray(card["X"], dtype=np.float64)
    Y = np.asarray(card["Y"], dtype=np.float64)
    hw, hh = float(card["hw"]), float(card["hh"])
    K = np.array([C - hw * X - hh * Y, C + hw * X - hh * Y, C + hw * X + hh * Y, C - hw * X + hh * Y])
    Ev = mirror_point(E, c, n)
    den = (K - Ev) @ n
    if (np.abs(den) < 1e-12).any():
        return None
    s = ((c - Ev) @ n) / den
    if (s <= 0).any() or (s >= 1).any():
        return None                                  # light not in front of the plane
    return Ev + (K - Ev) * s[:, None]
