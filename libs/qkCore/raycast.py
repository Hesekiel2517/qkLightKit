# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Ray against triangles (numpy, Moeller-Trumbore) -- hits on the product
for the render image (large models, image buffer, light spot). Testable
without Modo."""

import numpy as np


def _fan_index(polys):
    """(M, 3) point indices of the fans, (M,) polygon per triangle.
    0.35.20: grouped by corner count and vectorized (CAD: millions of triangles)."""
    groups = {}
    for f, poly in enumerate(polys):
        n = len(poly)
        if n >= 3:
            g = groups.get(n)
            if g is None:
                g = groups[n] = ([], [])
            g[0].append(poly)
            g[1].append(f)
    if not groups:
        return np.zeros((0, 3), dtype=np.int64), np.zeros(0, dtype=np.int64)
    tri, pid = [], []
    for n in sorted(groups):
        A = np.asarray(groups[n][0], dtype=np.int64)
        F = np.asarray(groups[n][1], dtype=np.int64)
        for i in range(1, n - 1):
            tri.append(np.stack([A[:, 0], A[:, i], A[:, i + 1]], axis=1))
            pid.append(F)
    tri = np.concatenate(tri)
    pid = np.concatenate(pid)
    order = np.argsort(pid, kind="stable")             # order as before (per polygon)
    return tri[order], pid[order]


def triangulate(points, polys):
    """points (N, 3), polys: list of point index lists -> (M, 3, 3) triangles
    (fans from the first point; lines/points are skipped)."""
    idx, _pid = _fan_index(polys)
    if len(idx) == 0:
        return np.zeros((0, 3, 3), dtype=np.float64)
    return np.asarray(points, dtype=np.float64)[idx]


def intersect(origin, direction, tris, eps=1e-9):
    """Nearest hit (t, point, normal) or None. Normal = face
    normal, turned toward the ray origin."""
    if tris is None or len(tris) == 0:
        return None
    o = np.asarray(origin, dtype=np.float64)
    d = np.asarray(direction, dtype=np.float64)
    d = d / max(np.linalg.norm(d), 1e-12)
    v0, v1, v2 = tris[:, 0], tris[:, 1], tris[:, 2]
    e1, e2 = v1 - v0, v2 - v0
    p = np.cross(d, e2)
    det = np.einsum("ij,ij->i", e1, p)
    ok = np.abs(det) > eps
    inv = np.where(ok, 1.0 / np.where(ok, det, 1.0), 0.0)
    s = o - v0
    u = np.einsum("ij,ij->i", s, p) * inv
    q = np.cross(s, e1)
    v = (q @ d) * inv
    t = np.einsum("ij,ij->i", e2, q) * inv
    hit = ok & (u >= -1e-7) & (v >= -1e-7) & (u + v <= 1.0 + 1e-7) & (t > 1e-6)
    if not hit.any():
        return None
    i = int(np.argmin(np.where(hit, t, np.inf)))
    n = np.cross(e1[i], e2[i])
    n = n / max(np.linalg.norm(n), 1e-12)
    if n @ d > 0:
        n = -n
    P = o + d * t[i]
    return float(t[i]), tuple(float(x) for x in P), tuple(float(x) for x in n)


def intersect_many(origins, dirs, tris, eps=1e-9, full=False):
    """Many rays at once (0.31): origins/dirs (n, 3). Returns
    t (n,) with inf for misses; full=True: (t, triangle, u, v).
    memory ~ n * len(tris) per block (1e6 elements)."""
    O = np.asarray(origins, dtype=np.float64).reshape(-1, 3)
    D = np.asarray(dirs, dtype=np.float64).reshape(-1, 3)
    n = len(D)
    out = np.full(n, np.inf)
    oi = np.full(n, -1, dtype=np.int64)
    ou = np.zeros(n)
    ov = np.zeros(n)
    if tris is None or len(tris) == 0:
        return (out, oi, ou, ov) if full else out
    v0, e1, e2 = tris[:, 0], tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]
    step = max(1, int(1_000_000 // max(len(tris), 1)))
    for s in range(0, n, step):
        o, d = O[s:s + step, None, :], D[s:s + step, None, :]
        h = np.cross(d, e2[None])
        a = np.sum(e1[None] * h, axis=-1)
        ok = np.abs(a) > eps
        f = np.where(ok, 1.0 / np.where(ok, a, 1.0), 0.0)
        sv = o - v0[None]
        u = f * np.sum(sv * h, axis=-1)
        q = np.cross(sv, e1[None])
        v = f * np.sum(d * q, axis=-1)
        t = f * np.sum(e2[None] * q, axis=-1)
        hit = ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 1e-6)
        t = np.where(hit, t, np.inf)
        k = np.argmin(t, axis=1)
        r = np.arange(len(k))
        out[s:s + step] = t[r, k]
        if full:
            oi[s:s + step] = np.where(np.isfinite(t[r, k]), k, -1)
            ou[s:s + step] = u[r, k]
            ov[s:s + step] = v[r, k]
    return (out, oi, ou, ov) if full else out


def smooth_normals(points, polys, angle_deg=60.0):
    """Corner normals per triangle (M, 3, 3), matching triangulate():
    per corner averaged over the adjacent faces whose normal deviates less
    than angle_deg from its own (hard edges stay hard).
    0.35.18 vectorized (CAD models: the Python loops took minutes)."""
    P = np.asarray(points, dtype=np.float64)
    idx, pid = _fan_index(polys)
    if len(idx) == 0:
        return np.zeros((0, 3, 3))
    a, b, c = P[idx[:, 0]], P[idx[:, 1]], P[idx[:, 2]]
    fn = np.zeros((len(polys), 3))
    np.add.at(fn, pid, np.cross(b - a, c - a))       # Newell = sum of the fans
    fl = np.linalg.norm(fn, axis=1)
    fnu = fn / np.where(fl > 0, fl, 1.0)[:, None]
    # (face, point) pairs, sorted by point
    pf = np.fromiter((f for f, poly in enumerate(polys) if len(poly) >= 3 for _v in poly), dtype=np.int64)
    pvv = np.fromiter((v for poly in polys if len(poly) >= 3 for v in poly), dtype=np.int64)
    key = pf * (len(P) + 1) + pvv
    key, first = np.unique(key, return_index=True)    # duplicate points in the polygon once
    pf, pvv = pf[first], pvv[first]
    order = np.argsort(pvv, kind="stable")
    pf, pvv, key = pf[order], pvv[order], key[order]
    _u, gstart, gcount = np.unique(pvv, return_index=True, return_counts=True)
    cnt = np.repeat(gcount, gcount)                   # partner per entry
    st = np.repeat(gstart, gcount)
    elem = np.repeat(np.arange(len(pf)), cnt)
    off = np.arange(int(cnt.sum())) - np.repeat(np.cumsum(cnt) - cnt, cnt)
    part = st[elem] + off
    ok = np.sum(fnu[pf[elem]] * fnu[pf[part]], axis=1) >= np.cos(np.radians(angle_deg))
    cn = np.zeros((len(pf), 3))
    np.add.at(cn, elem[ok], fnu[pf[part[ok]]])       # as before: unit normals
    cl = np.linalg.norm(cn, axis=1)
    cnu = np.where(cl[:, None] > 0, cn / np.where(cl > 0, cl, 1.0)[:, None], fnu[pf])
    # look up the triangle corners
    ks = np.argsort(key)
    out = np.empty((len(idx), 3, 3))
    for k in range(3):
        q = pid * (len(P) + 1) + idx[:, k]
        pos = ks[np.searchsorted(key[ks], q)]
        out[:, k] = cnu[pos]
    return out


def intersect_binned(eye, dirs, cells, tris, tri_cells, tri_all, grid, tile=8):
    """Fast camera rays (0.32.3): triangles sorted by image tiles,
    each ray tests only the triangles of its tile.
    dirs (n, 3), cells (n, 2) grid cell (column, row) per ray;
    tri_cells (m, 3, 2) projected corners in grid coordinates; tri_all (m,)
    True = triangle lies (partly) behind the camera -> into every tile.
    Returns like intersect_many(full=True)."""
    gw, gh = grid
    n = len(dirs)
    out_t = np.full(n, np.inf)
    out_i = np.full(n, -1, dtype=np.int64)
    out_u = np.zeros(n)
    out_v = np.zeros(n)
    if tris is None or len(tris) == 0 or n == 0:
        return out_t, out_i, out_u, out_v
    tx_n = (gw + tile - 1) // tile
    ty_n = (gh + tile - 1) // tile
    lo = np.floor(tri_cells.min(axis=1) / tile).astype(np.int64)
    hi = np.floor(tri_cells.max(axis=1) / tile).astype(np.int64)
    lo = np.clip(lo, 0, [tx_n - 1, ty_n - 1])
    hi = np.clip(hi, 0, [tx_n - 1, ty_n - 1])
    vis = (tri_cells.max(axis=1) >= -1).all(axis=1) & (tri_cells[:, :, 0].min(axis=1) <= gw + 1) \
        & (tri_cells[:, :, 1].min(axis=1) <= gh + 1)
    always = np.nonzero(tri_all)[0]
    bins = [[] for _ in range(tx_n * ty_n)]
    for k in np.nonzero(vis & ~tri_all)[0]:
        for ty in range(lo[k, 1], hi[k, 1] + 1):
            row = ty * tx_n
            for tx in range(lo[k, 0], hi[k, 0] + 1):
                bins[row + tx].append(k)
    ray_tile = (cells[:, 1].astype(np.int64) // tile) * tx_n + (cells[:, 0].astype(np.int64) // tile)
    O = np.asarray(eye, dtype=np.float64)
    for b in np.unique(ray_tile):
        rs = np.nonzero(ray_tile == b)[0]
        idx = np.asarray(bins[b] if b < len(bins) else [], dtype=np.int64)
        if len(always):
            idx = np.concatenate([idx, always])
        if len(idx) == 0:
            continue
        t, i, u, v = intersect_many(np.repeat(O[None], len(rs), axis=0), dirs[rs], tris[idx], full=True)
        ok = i >= 0
        out_t[rs] = t
        out_i[rs] = np.where(ok, idx[np.maximum(i, 0)], -1)
        out_u[rs] = u
        out_v[rs] = v
    return out_t, out_i, out_u, out_v


# ---------------------------------------------------------------- group raycast (0.35.1)
# For arbitrary rays (reflection rays): split triangles spatially into small
# groups (median cut along the longest axis), one bounding box per
# group. A ray tests only the triangles of the groups whose box
# it hits (before its nearest hit so far).
def build_leaves(tris, leaf=96):
    """[(lo, hi, tris_part)] -- flat list of the leaves."""
    tris = np.asarray(tris, dtype=np.float64)
    if len(tris) == 0:
        return []
    cen = tris.mean(axis=1)
    out = []
    stack = [np.arange(len(tris))]
    while stack:
        idx = stack.pop()
        T = tris[idx]
        lo, hi = T.reshape(-1, 3).min(axis=0), T.reshape(-1, 3).max(axis=0)
        if len(idx) <= leaf:
            out.append((lo, hi, T))
            continue
        ax = int(np.argmax(hi - lo))
        order = idx[np.argsort(cen[idx, ax], kind="stable")]
        mid = len(order) // 2
        stack.append(order[:mid])
        stack.append(order[mid:])
    return out


def intersect_leaves(origins, dirs, leaves, tmax=None):
    """Nearest hit t per ray (inf = none) via build_leaves.
    tmax: test rays only up to there (e.g. distance to the fixture)."""
    O = np.asarray(origins, dtype=np.float64).reshape(-1, 3)
    D = np.asarray(dirs, dtype=np.float64).reshape(-1, 3)
    n = len(D)
    best = np.full(n, np.inf) if tmax is None else np.asarray(tmax, dtype=np.float64).copy()
    if n == 0 or not leaves:
        return np.full(n, np.inf)
    with np.errstate(divide="ignore", invalid="ignore"):
        inv = 1.0 / np.where(np.abs(D) < 1e-12, np.copysign(1e-12, D), D)
    for lo, hi, T in leaves:
        t1 = (lo[None] - O) * inv
        t2 = (hi[None] - O) * inv
        tn = np.minimum(t1, t2).max(axis=1)
        tf = np.maximum(t1, t2).min(axis=1)
        sel = np.nonzero((tf >= np.maximum(tn, 0.0)) & (tn < best))[0]
        if len(sel) == 0:
            continue
        t = intersect_many(O[sel], D[sel], T)
        best[sel] = np.minimum(best[sel], t)
    if tmax is not None:
        best = np.where(best < np.asarray(tmax, dtype=np.float64), best, np.inf)
    return best


# ---------------------------------------------------------------- grid projection (0.35.20)
# Large CAD models (LIVE: 740,000 polygons, 1.5 million triangles): most
# triangles are smaller than a grid cell. Instead of shooting rays they
# are projected straight into the grid (every touched cell, at most
# 2 x 2), per cell the frontmost wins. The position in the cell comes from the
# intersection of the cell center ray with the triangle plane. Large triangles
# (more than SPLAT_MAX cells wide) are left for the real raycast.
SPLAT_MAX = 1.5
SPLAT_EDGE = 1e9      # penalty distance for uncovered cell centers


def splat_cells(eye, dirs, col, row, tris, nrm, grid, max_ext=SPLAT_MAX):
    """col/row (m, 3): projected corners in grid coordinates (cell center =
    integer), tris (m, 3, 3), nrm (m, 3, 3) corner normals or None,
    dirs (gh * gw, 3): ray direction per cell center (row * gw + column).
    Returns: (cells_i, cells_j, P, N, tri_idx, big_mask, dist) -- big_mask
    (m,) marks the triangles for the raycast, dist = distance to the eye
    (+ SPLAT_EDGE if no triangle covers the cell center)."""
    gw, gh = grid
    E = np.asarray(eye, dtype=np.float64)
    cmin, cmax = col.min(axis=1), col.max(axis=1)
    rmin, rmax = row.min(axis=1), row.max(axis=1)
    if max_ext is None:          # 0.35.20: rasterize all triangles (long CAD triangles too)
        big = np.zeros(len(col), dtype=bool)
    else:
        big = (cmax - cmin > max_ext) | (rmax - rmin > max_ext)
    inside = (cmax >= -0.5) & (cmin <= gw - 0.5) & (rmax >= -0.5) & (rmin <= gh - 0.5)
    small = np.nonzero(~big & inside)[0]
    if len(small) == 0:
        return (np.zeros(0, np.int64),) * 2 + (np.zeros((0, 3)),) * 2 + (np.zeros(0, np.int64), big,
                                                                         np.zeros(0))
    T = tris[small]
    fn = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
    fl = np.sqrt(np.einsum("ij,ij->i", fn, fn))
    fnu = fn / np.where(fl > 0, fl, 1.0)[:, None]
    cen = T.mean(axis=1)
    dn = np.einsum("ij,ij->i", fnu, T[:, 0] - E[None])          # plane: n.(X-E) = dn
    tc = np.sqrt(np.einsum("ij,ij->i", cen - E[None], cen - E[None]))
    ed = np.stack([T[:, 1] - T[:, 0], T[:, 2] - T[:, 1], T[:, 0] - T[:, 2]], axis=1)
    lim = 1.01 * np.sqrt(np.einsum("ijk,ijk->ij", ed, ed).max(axis=1)) + 1e-6   # long triangles
    c0 = np.clip(np.floor(cmin[small] + 0.5).astype(np.int64), 0, gw - 1)
    c1 = np.clip(np.floor(cmax[small] + 0.5).astype(np.int64), 0, gw - 1)
    r0 = np.clip(np.floor(rmin[small] + 0.5).astype(np.int64), 0, gh - 1)
    r1 = np.clip(np.floor(rmax[small] + 0.5).astype(np.int64), 0, gh - 1)
    # candidates: all cells in the rectangle (clipped to the grid)
    nx, ny = c1 - c0 + 1, r1 - r0 + 1
    cnt = nx * ny
    kk = np.repeat(np.arange(len(small)), cnt)
    off = np.arange(len(kk)) - np.repeat(np.cumsum(cnt) - cnt, cnt)
    ci = c0[kk] + off % nx[kk]
    cj = r0[kk] + off // nx[kk]
    ok = (ci >= 0) & (ci < gw) & (cj >= 0) & (cj < gh)
    ci, cj, kk = ci[ok], cj[ok], kk[ok]
    cell = cj * gw + ci
    D = dirs[cell]
    den = np.einsum("ij,ij->i", fnu[kk], D)
    t = dn[kk] / np.where(np.abs(den) > 1e-9, den, 1e-9)
    use = (np.abs(den) > 0.05) & (t > 0) & (np.abs(t - tc[kk]) < lim[kk])
    tt = np.where(use, t, tc[kk])
    # 0.35.20: triangles that really cover the cell center take precedence
    # (otherwise on curved surfaces the extended plane of a neighbouring
    # triangle wins because it is closer to the eye)
    sk = small[kk]
    ax, ay = col[sk, 0], row[sk, 0]
    bx, by = col[sk, 1] - ax, row[sk, 1] - ay
    qx, qy = col[sk, 2] - ax, row[sk, 2] - ay
    px, py = ci - ax, cj - ay
    det = bx * qy - by * qx
    dd = np.where(np.abs(det) > 1e-12, det, 1e-12)
    bu = (px * qy - py * qx) / dd
    bv = (bx * py - by * px) / dd
    tol = 1e-6
    cover = (np.abs(det) > 1e-12) & (bu >= -tol) & (bv >= -tol) & (bu + bv <= 1 + tol) & use
    order = np.lexsort((tt, ~cover, cell))
    cs = cell[order]
    first = np.ones(len(order), dtype=bool)
    first[1:] = cs[1:] != cs[:-1]
    sel = order[first]
    ks = kk[sel]
    P = np.where(use[sel, None], E[None] + D[sel] * tt[sel, None], cen[ks])
    ti = small[ks]
    if nrm is not None and len(nrm) == len(tris):
        N = nrm[ti].sum(axis=1)
        nl = np.sqrt(np.einsum("ij,ij->i", N, N))
        N = np.where(nl[:, None] > 1e-9, N / np.where(nl > 0, nl, 1.0)[:, None], fnu[ks])
    else:
        N = fnu[ks]
    flip = np.einsum("ij,ij->i", N, D[sel]) > 0           # toward the camera
    N = np.where(flip[:, None], -N, N)
    # cells without real coverage (edge) lose against any real hit
    return ci[sel], cj[sel], P, N, ti, big, tt[sel] + np.where(cover[sel], 0.0, SPLAT_EDGE)
