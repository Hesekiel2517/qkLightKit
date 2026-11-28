# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Contour lines (marching squares) on a grid -- for the effect
lines in the render image (0.32). Testable without Modo."""

import numpy as np

# cases: edges per cell, 0 top (A-B), 1 right (B-C), 2 bottom (D-C), 3 left (A-D)
_TABLE = {1: [(0, 3)], 2: [(0, 1)], 3: [(1, 3)], 4: [(1, 2)], 5: [(0, 1), (2, 3)],
          6: [(0, 2)], 7: [(2, 3)], 8: [(2, 3)], 9: [(0, 2)], 10: [(0, 3), (1, 2)],
          11: [(1, 2)], 12: [(1, 3)], 13: [(0, 1)], 14: [(0, 3)]}


def iso_lines(field, level, valid=None):
    """Polylines at height `level` in grid coordinates (x = column,
    y = row, cell centres integral). valid: mask; cells with an
    invalid corner stay empty.

    0.32.4: vectorised (numpy), only the stitching in Python.
    0.50.1: stitching via integer edge numbers instead of rounded
    floats -- live (grid 211 x 230) tracing the lines cost
    two thirds of every preview while dragging (_key/round: 147 000 calls)."""
    f = np.asarray(field, dtype=np.float64)
    level = float(level) + 1e-9                  # never exactly on a corner
    H, W = f.shape
    if H < 2 or W < 2:
        return []
    ok = np.ones_like(f, dtype=bool) if valid is None else np.asarray(valid, dtype=bool)
    a, b, c, d = f[:-1, :-1], f[:-1, 1:], f[1:, 1:], f[1:, :-1]
    good = ok[:-1, :-1] & ok[:-1, 1:] & ok[1:, 1:] & ok[1:, :-1]
    up = f >= level
    idx = (up[:-1, :-1].astype(np.int8) | (up[:-1, 1:].astype(np.int8) << 1)
           | (up[1:, 1:].astype(np.int8) << 2) | (up[1:, :-1].astype(np.int8) << 3))
    idx = np.where(good, idx, 0)
    if not idx.any() or (idx == 15).all():
        return []

    def t(v0, v1):
        den = v1 - v0
        small = np.abs(den) < 1e-12
        return np.where(small, 0.5, (level - v0) / np.where(small, 1.0, den))
    # edge points of the whole grid: horizontal edge (j, i)-(j, i+1) has
    # number j*(W-1)+i, vertical (j, i)-(j+1, i) number NH + j*W + i
    NH = H * (W - 1)
    hx = (np.arange(W - 1)[None, :] + t(f[:, :-1], f[:, 1:])).ravel()
    hy = np.repeat(np.arange(H, dtype=np.float64), W - 1)
    vx = np.tile(np.arange(W, dtype=np.float64), H - 1)
    vy = (np.arange(H - 1)[:, None] + t(f[:-1, :], f[1:, :])).ravel()
    px = np.concatenate([hx, vx])
    py = np.concatenate([hy, vy])
    jj, ii = np.nonzero(idx)
    cases = idx[jj, ii]
    eid = (jj * (W - 1) + ii,                    # 0 top
           NH + jj * W + ii + 1,                 # 1 right
           (jj + 1) * (W - 1) + ii,              # 2 bottom
           NH + jj * W + ii)                     # 3 left
    sa, sb = [], []
    for case, pairs in _TABLE.items():
        m = cases == case
        if not m.any():
            continue
        for p, q in pairs:
            sa.append(eid[p][m])
            sb.append(eid[q][m])
    if not sa:
        return []
    A = np.concatenate(sa)
    B = np.concatenate(sb)
    same = (np.abs(px[A] - px[B]) < 1e-5) & (np.abs(py[A] - py[B]) < 1e-5)
    if same.any():                               # drop degenerate pieces (point on point)
        A, B = A[~same], B[~same]
    return _stitch_ids(A.tolist(), B.tolist(), px, py)


def _stitch_ids(A, B, px, py):
    """Join pieces (edge A -> edge B) into lines. Each edge belongs to
    at most two cells, hence to at most two pieces."""
    ends = {}
    for k in range(len(A)):
        ends.setdefault(A[k], []).append(k)
        ends.setdefault(B[k], []).append(k)
    used = [False] * len(A)
    lines = []
    for k in range(len(A)):
        if used[k]:
            continue
        used[k] = True
        chain = [A[k], B[k]]
        for forward in (True, False):
            tip = chain[-1] if forward else chain[0]
            ext = []
            while True:
                nxt = -1
                for m in ends.get(tip, ()):
                    if not used[m]:
                        nxt = m
                        break
                if nxt < 0:
                    break
                used[nxt] = True
                tip = B[nxt] if A[nxt] == tip else A[nxt]
                ext.append(tip)
            if forward:
                chain.extend(ext)
            else:
                ext.reverse()
                chain = ext + chain
        X = px[chain].tolist()
        Y = py[chain].tolist()
        lines.append(list(zip(X, Y)))
    return lines


def _key(p):
    return (round(p[0], 5), round(p[1], 5))


def _stitch(segs):
    """Old stitching via point keys (up to 0.50.0) -- kept for
    callers that have finished pieces as point pairs."""
    ends = {}
    for k, (p, q) in enumerate(segs):
        ends.setdefault(_key(p), []).append(k)
        ends.setdefault(_key(q), []).append(k)
    used = [False] * len(segs)
    lines = []
    for k in range(len(segs)):
        if used[k]:
            continue
        used[k] = True
        p, q = segs[k]
        line = [p, q]
        for forward in (True, False):
            while True:
                tip = line[-1] if forward else line[0]
                nxt = None
                for m in ends.get(_key(tip), []):
                    if not used[m]:
                        nxt = m
                        break
                if nxt is None:
                    break
                used[nxt] = True
                a, b = segs[nxt]
                new = b if _key(a) == _key(tip) else a
                if forward:
                    line.append(new)
                else:
                    line.insert(0, new)
        lines.append(line)
    return lines


# ------------------------------------------------------------------ 0.51.2: calm outlines
# Leonard (car, 10.11.): "Could the edges be much more subtle and
# smoothed really strongly? So it is not so jagged and small areas
# are ignored? We really only need one large
# connected area."

def blur_valid(field, valid, sigma):
    """Gaussian blur over valid cells only (normalised: invalid
    cells do not drag the edge along). sigma in cells; 0 = unchanged."""
    f = np.asarray(field, dtype=np.float64)
    if sigma <= 0:
        return f
    ok = np.ones_like(f, dtype=bool) if valid is None else np.asarray(valid, dtype=bool)
    r = max(1, int(round(3.0 * sigma)))
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / float(sigma)) ** 2)
    k /= k.sum()
    num = np.where(ok, f, 0.0)
    den = ok.astype(np.float64)
    for axis in (0, 1):
        n2 = np.zeros_like(num)
        d2 = np.zeros_like(den)
        L = num.shape[axis]
        for i, w in enumerate(k):
            s = i - r
            if abs(s) >= L:
                continue
            src = [slice(None), slice(None)]
            dst = [slice(None), slice(None)]
            if s >= 0:
                src[axis], dst[axis] = slice(s, None), slice(0, L - s)
            else:
                src[axis], dst[axis] = slice(0, L + s), slice(-s, None)
            n2[tuple(dst)] += w * num[tuple(src)]
            d2[tuple(dst)] += w * den[tuple(src)]
        num, den = n2, d2
    out = np.where(den > 1e-6, num / np.maximum(den, 1e-12), f)
    return np.where(ok, out, f)


def is_closed(ln):
    return len(ln) > 3 and abs(ln[0][0] - ln[-1][0]) < 1e-6 and abs(ln[0][1] - ln[-1][1]) < 1e-6


def line_size(ln):
    """Size of a line as an area: closed = enclosed area,
    open (clipped at the border) = circle with its length as circumference."""
    p = np.asarray(ln, dtype=np.float64)
    if len(p) < 2:
        return 0.0
    if is_closed(ln):
        x, y = p[:, 0], p[:, 1]
        return 0.5 * abs(float(np.dot(x[:-1], y[1:]) - np.dot(x[1:], y[:-1])))
    L = float(np.hypot(*np.diff(p, axis=0).T).sum())
    return L * L / (4.0 * np.pi)


def keep_main(lines, frac=0.35, min_size=0.0):
    """Only the large pieces: lines with at least frac x the largest
    area (and min_size). frac 1.0 = only the largest."""
    if not lines:
        return []
    sizes = [line_size(ln) for ln in lines]
    top = max(sizes)
    lim = max(frac * top, min_size)
    return [ln for ln, s in zip(lines, sizes) if s >= lim and s > 0.0]


def smooth_line(ln, passes=12, lam=0.5, mu=-0.53):
    """Taubin smoothing (does not shrink): each pass pulls the points
    toward the mean of the neighbours (lam) and pushes them back out (mu). Open
    lines keep their ends."""
    p = np.asarray(ln, dtype=np.float64)
    n = len(p)
    if n < 4 or passes <= 0:
        return [tuple(q) for q in p]
    closed = is_closed(ln)
    if closed:
        p = p[:-1]
    for _ in range(int(passes)):
        for f in (lam, mu):
            if closed:
                nb = 0.5 * (np.roll(p, 1, axis=0) + np.roll(p, -1, axis=0))
                p = p + f * (nb - p)
            else:
                nb = 0.5 * (p[:-2] + p[2:])
                p[1:-1] = p[1:-1] + f * (nb - p[1:-1])
    if closed:
        p = np.vstack([p, p[:1]])
    return [tuple(q) for q in p]


def nearest_on(lines, pt):
    """Nearest point on the polylines (perpendicular onto the segments) and its
    distance; (None, inf) without lines."""
    best, bd = None, float("inf")
    px, py = float(pt[0]), float(pt[1])
    for ln in lines:
        p = np.asarray(ln, dtype=np.float64)
        if len(p) < 2:
            continue
        a, b = p[:-1], p[1:]
        d = b - a
        L2 = np.maximum((d * d).sum(1), 1e-12)
        t = np.clip(((px - a[:, 0]) * d[:, 0] + (py - a[:, 1]) * d[:, 1]) / L2, 0.0, 1.0)
        q = a + t[:, None] * d
        dist = np.hypot(q[:, 0] - px, q[:, 1] - py)
        i = int(np.argmin(dist))
        if dist[i] < bd:
            best, bd = (float(q[i, 0]), float(q[i, 1])), float(dist[i])
    return best, bd


def ray_on(lines, c, q):
    """0.51.4: point of the lines on the ray from c through q that is closest
    to q (handle of an edge: in its direction from the centre
    onto the outline, not just somewhere nearby). None without a hit."""
    cx, cy = float(c[0]), float(c[1])
    dx, dy = float(q[0]) - cx, float(q[1]) - cy
    L2 = dx * dx + dy * dy
    if L2 < 1e-12:
        return None
    best, bt = None, None
    for ln in lines:
        p = np.asarray(ln, dtype=np.float64)
        if len(p) < 2:
            continue
        a, b = p[:-1], p[1:]
        ex, ey = b[:, 0] - a[:, 0], b[:, 1] - a[:, 1]
        den = dx * ey - dy * ex
        ok = np.abs(den) > 1e-12
        ax, ay = a[:, 0] - cx, a[:, 1] - cy
        with np.errstate(divide="ignore", invalid="ignore"):
            t = (ax * ey - ay * ex) / den           # ray parameter (1 = q)
            s = (ax * dy - ay * dx) / den           # segment parameter
        hit = ok & (t > 0.05) & (s >= 0.0) & (s <= 1.0)
        if not hit.any():
            continue
        th = t[hit]
        k = int(np.argmin(np.abs(np.log(th))))      # closest to q (multiplicative)
        if bt is None or abs(np.log(th[k])) < abs(np.log(bt)):
            bt = float(th[k])
    if bt is None:
        return None
    return (cx + bt * dx, cy + bt * dy)


def keep_main_at(lines, frac, min_size, point):
    """keep_main, but the piece that encloses point (or lies closest
    to it) always stays -- otherwise while dragging the outline jumps
    back and forth between two similarly large pieces."""
    out = keep_main(lines, frac, min_size)
    if point is None or not lines:
        return out
    px, py = float(point[0]), float(point[1])

    def inside(ln):
        if not is_closed(ln):
            return False
        c = False
        for k in range(len(ln) - 1):
            (x1, y1), (x2, y2) = ln[k][:2], ln[k + 1][:2]
            if (y1 > py) != (y2 > py) and px < x1 + (py - y1) * (x2 - x1) / ((y2 - y1) or 1e-12):
                c = not c
        return c
    home = [ln for ln in lines if inside(ln)]
    if not home:
        _q, _d = nearest_on(lines, point)
        if _q is None:
            return out
        home = [min(lines, key=lambda ln: nearest_on([ln], point)[1])]
    for ln in home:
        if ln not in out:
            out.append(ln)
    return out


def inside(lines, pts):
    """0.51.6: are the points pts (n, 2) inside the lines (even-odd,
    open lines count as closed)? (n,) bool."""
    pts = np.asarray(pts, dtype=np.float64).reshape(-1, 2)
    res = np.zeros(len(pts), dtype=bool)
    if not len(pts):
        return res
    X, Y = pts[:, 0][:, None], pts[:, 1][:, None]
    for ln in lines or ():
        p = np.asarray(ln, dtype=np.float64)
        if len(p) < 3:
            continue
        a, b = p, np.roll(p, -1, axis=0)
        ax, ay, bx, by = a[:, 0][None], a[:, 1][None], b[:, 0][None], b[:, 1][None]
        cross = (ay > Y) != (by > Y)
        with np.errstate(divide="ignore", invalid="ignore"):
            xi = ax + (Y - ay) * (bx - ax) / (by - ay)
        res ^= (np.sum(cross & (X < xi), axis=1) % 2).astype(bool)
    return res


def dist_to(lines, pts):
    """0.51.6: distance of the points pts (n, 2) to the lines (n,)."""
    pts = np.asarray(pts, dtype=np.float64).reshape(-1, 2)
    best = np.full(len(pts), np.inf)
    for ln in lines or ():
        p = np.asarray(ln, dtype=np.float64)
        if len(p) < 2:
            continue
        a, b = p[:-1][None], p[1:][None]
        ab = b - a
        L2 = np.maximum(np.sum(ab * ab, axis=-1), 1e-18)
        t = np.clip(np.sum((pts[:, None] - a) * ab, axis=-1) / L2, 0.0, 1.0)
        q = a + t[..., None] * ab
        best = np.minimum(best, np.sqrt(np.sum((pts[:, None] - q) ** 2, axis=-1)).min(axis=1))
    return best


def largest_blob(mask):
    """0.51.6: largest connected piece (4-neighbourhood) of a mask."""
    from collections import deque
    m = np.asarray(mask, dtype=bool)
    lab = np.zeros(m.shape, dtype=np.int32)
    H, W = m.shape
    best, best_n, k = 0, 0, 0
    for j0, i0 in zip(*np.nonzero(m)):
        if lab[j0, i0]:
            continue
        k += 1
        lab[j0, i0] = k
        n = 0
        q = deque([(j0, i0)])
        while q:
            j, i = q.popleft()
            n += 1
            for jj, ii in ((j - 1, i), (j + 1, i), (j, i - 1), (j, i + 1)):
                if 0 <= jj < H and 0 <= ii < W and m[jj, ii] and not lab[jj, ii]:
                    lab[jj, ii] = k
                    q.append((jj, ii))
        if n > best_n:
            best, best_n = k, n
    return lab == best if best else np.zeros(m.shape, dtype=bool)
