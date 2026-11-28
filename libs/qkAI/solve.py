# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Solve light intensities numerically (0.43.10, `mix.solve` from the GVE acceptance).

A test render with Light ID passes gives, per region r, the linear contribution
c[r, k] of every light pass ID k and the rest (everything without a solvable ID).
We look for factors f[k] in [lo, hi] such that

    rest[r] + sum_k f[k] * c[r, k]  ~  t[r]

with relative error per region (every region counts the same, however bright)
and a small pull towards f = 1 ("change as little as possible"; also keeps
the problem unique with fewer regions than IDs).

numpy only (Modo has no scipy). No Modo.
"""

import numpy as np


def bounded_lsq(A, b, lo, hi, iters=60):
    """min ||A x - b||^2 with lo <= x <= hi (element-wise). Active set for
    small problems (few variables): free variables via lstsq, the others
    at their bound; release bounds when the gradient points inwards."""
    A = np.asarray(A, dtype=float)
    b = np.asarray(b, dtype=float)
    n = A.shape[1]
    lo = np.broadcast_to(np.asarray(lo, dtype=float), (n,)).copy()
    hi = np.broadcast_to(np.asarray(hi, dtype=float), (n,)).copy()
    x = np.clip(np.linalg.lstsq(A, b, rcond=None)[0], lo, hi)
    at = np.where(x <= lo, -1, np.where(x >= hi, 1, 0))      # -1 lower, +1 upper, 0 free
    for _i in range(iters):
        free = at == 0
        xf = x.copy()
        xf[at < 0], xf[at > 0] = lo[at < 0], hi[at > 0]
        if free.any():
            r = b - A[:, ~free] @ xf[~free]
            xf[free] = np.linalg.lstsq(A[:, free], r, rcond=None)[0]
        out = free & ((xf < lo) | (xf > hi))
        if out.any():
            # step to the first violated bound, pin that variable
            d = xf - x
            with np.errstate(divide="ignore", invalid="ignore"):
                tl = np.where(out & (xf < lo), (lo - x) / d, np.inf)
                th = np.where(out & (xf > hi), (hi - x) / d, np.inf)
            t = np.clip(np.nanmin(np.minimum(tl, th)), 0.0, 1.0)
            x = np.clip(x + t * d, lo, hi)
            at = np.where(np.isclose(x, lo) & out, -1, np.where(np.isclose(x, hi) & out, 1, at))
            continue
        x = xf
        g = A.T @ (A @ x - b)                                 # Gradient
        rel = (at < 0) & (g < -1e-12) | (at > 0) & (g > 1e-12)
        if not rel.any():
            break
        k = int(np.argmax(np.abs(g) * rel))                   # release the strongest bound
        at[k] = 0
    return x


def solve_mix(contrib, rest, target, lo=0.05, hi=20.0, weights=None, ridge=1e-3):
    """Factors f (per column of contrib) and the predicted region values.

    contrib: (R, K) linear contributions per region and ID (at today's factor 1)
    rest:    (R,) contribution that does not change
    target:  (R,) linear target values
    weights: (R,) weights (default 1)
    ridge:   pull towards f = 1, relative to the size of the problem
    """
    C = np.atleast_2d(np.asarray(contrib, dtype=float))
    rest = np.asarray(rest, dtype=float).reshape(-1)
    t = np.asarray(target, dtype=float).reshape(-1)
    R, K = C.shape
    if K == 0:
        return np.zeros(0), rest.copy()
    w = np.ones(R) if weights is None else np.asarray(weights, dtype=float).reshape(-1)
    s = np.sqrt(np.maximum(w, 0.0)) / np.maximum(np.abs(t), 1e-9)   # relative error
    A = C * s[:, None]
    b = (t - rest) * s
    lam = ridge * max(float(np.mean(np.sum(A * A, axis=0))), 1e-12)
    A2 = np.vstack([A, np.sqrt(lam) * np.eye(K)])
    b2 = np.concatenate([b, np.sqrt(lam) * np.ones(K)])
    f = bounded_lsq(A2, b2, lo, hi)
    return f, rest + C @ f
