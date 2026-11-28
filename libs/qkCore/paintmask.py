# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Paint light (M0, build plan Painting 5.2): masks for the brush -- no Modo.

All fields live on the geometry image (P, N, ok per pixel; small models
640 px, large ones 500-1200 px from Octane's info passes), not on the cells of
the frame buffer.

    field          direction per pixel: mirror direction (glossy) or normal
    surface_mask   surface of equal direction under the start (segmentation lab)
    dir_mask       direction within tolerance, everywhere or contiguous
    object_mask    object under the start (mid)
    curvature      bend of the normal against its neighbours, degrees per pixel
    edge_mask      rounded edges (curvature between lo and hi)
    combine        stroke weight times masks
"""

import numpy as np

EDGE_LO = 2.0           # degrees per pixel: below this it is flat
EDGE_HI = 30.0          # above this a hard edge without rounding


def field(P, N, eye, glossy=True):
    """(H, W, 3) direction per pixel: mirror direction on glossy surfaces,
    otherwise the normal (facing the camera)."""
    from . import effect as FX
    if glossy:
        return FX.reflect_dirs(P, N, eye)
    V = P - np.asarray(eye, dtype=np.float64)
    Nn = N / np.maximum(np.linalg.norm(N, axis=-1, keepdims=True), 1e-12)
    flip = np.sum(Nn * V, axis=-1, keepdims=True) > 0.0
    return np.where(flip, -Nn, Nn)


def _seed(ok, seed):
    from . import refsurf as RS
    s = RS.nearest_ok(ok, seed[0], seed[1])
    return s


def surface_mask(lab, seed):
    """Surface (segmentation lab, -1 = none) under seed=(x, y); empty if there
    is no surface there."""
    x, y = int(seed[0]), int(seed[1])
    H, W = lab.shape
    if not (0 <= x < W and 0 <= y < H) or lab[y, x] < 0:
        return np.zeros(lab.shape, dtype=bool)
    return lab == lab[y, x]


def dir_mask(F, ok, seed, tol_deg, contig=True, P=None, N=None):
    """Pixels whose direction (field F) deviates at most tol_deg from the one at
    the start. contig=True: only the contiguous region (magic wand,
    RS.grow with F instead of N; with P and N also spatially connected); otherwise
    everywhere in the image (one comparison per pixel)."""
    from . import refsurf as RS
    s = _seed(ok, seed)
    if s is None:
        return np.zeros(ok.shape, dtype=bool)
    sx, sy = s
    if contig:
        m = RS.grow(F, ok, (sx, sy), tol_deg=float(tol_deg), step_deg=float(tol_deg))   # magic wand: only against the start
        if P is not None and N is not None:
            # spatially connected (like RS.segment): split steps along the real
            # normals -- with F instead of N the distance would be measured wrong
            m = RS.grow(N, m, (sx, sy), tol_deg=180.0, step_deg=180.0, P=P)
        return m
    return ok & ((F @ F[sy, sx]) > np.cos(np.radians(float(tol_deg))))


def object_mask(mid, seed):
    """Object (mid: object index per pixel) under seed; empty without object."""
    if mid is None:
        return None
    x, y = int(seed[0]), int(seed[1])
    H, W = mid.shape
    if not (0 <= x < W and 0 <= y < H):
        return np.zeros(mid.shape, dtype=bool)
    m = mid[y, x]
    if m < 0:
        return np.zeros(mid.shape, dtype=bool)
    return mid == m


def curvature(N, ok):
    """Degrees per pixel: largest angle of the normal to a valid neighbour
    (right, left, below, above). 0 next to the product."""
    Nn = N / np.maximum(np.linalg.norm(N, axis=-1, keepdims=True), 1e-12)
    H, W = ok.shape
    cv = np.zeros((H, W))
    dx = np.degrees(np.arccos(np.clip(np.sum(Nn[:, 1:] * Nn[:, :-1], -1), -1, 1)))
    dy = np.degrees(np.arccos(np.clip(np.sum(Nn[1:] * Nn[:-1], -1), -1, 1)))
    okx = ok[:, 1:] & ok[:, :-1]
    oky = ok[1:] & ok[:-1]
    dx = np.where(okx, dx, 0.0)
    dy = np.where(oky, dy, 0.0)
    cv[:, 1:] = np.maximum(cv[:, 1:], dx)
    cv[:, :-1] = np.maximum(cv[:, :-1], dx)
    cv[1:] = np.maximum(cv[1:], dy)
    cv[:-1] = np.maximum(cv[:-1], dy)
    return np.where(ok, cv, 0.0)


def edge_mask(curv, lo=EDGE_LO, hi=EDGE_HI):
    """Rounded edges: curvature above lo and at most hi degrees per pixel."""
    return (curv > lo) & (curv <= hi)


def combine(stroke_w, masks):
    """Stroke weight times all masks (None is skipped)."""
    w = np.asarray(stroke_w, dtype=np.float64).copy()
    for m in masks:
        if m is not None:
            w = np.where(m, w, 0.0)
    return w
