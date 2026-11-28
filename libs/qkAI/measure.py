# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Measure a test render per product part (0.43.8, KI-Konzept 3.5).

The render comes from octane.renderAndSave as a multilayer EXR with the
passes Position and Object ID (live 2026-11-03, Tabletop scene):
  * beauty R, G, B -- display values (colour space sRGB, isLinear false),
    i.e. what one sees; brightness in % is measured on these
  * Position -- normalised 0..1 inside the scene's bounding box (header
    'octane' -> boundingBox origin/size), background 0.5
  * Object ID -- one flat colour per mesh, but no names (the Cryptomatte
    manifests of Octane for Modo only list 'Volume occlusion').
So each Object ID colour is matched to a part by its positions: the part
whose world box holds most of the colour's pixels.

Pure numpy, no Modo.
"""

import numpy as np

BG_POS = 0.5
LUM = np.array([0.2126, 0.7152, 0.0722], dtype=np.float64)


def decode_positions(P, bbox):
    """Normalised Position pass (H, W, 3) -> world positions; background
    pixels (all three 0.5) -> NaN."""
    P = np.asarray(P, dtype=np.float64)
    bg = np.all(np.abs(P - BG_POS) < 1e-7, axis=-1)
    if not bbox:
        out = P.copy()
    else:
        o = np.array([bbox["origin"][k] for k in "xyz"], dtype=np.float64)
        s = np.array([bbox["size"][k] for k in "xyz"], dtype=np.float64)
        out = o + P * s
    out[bg] = np.nan
    return out


def label_objects(ids, world, boxes, tol=0.002, min_share=0.5):
    """ids (H, W, 3) Object ID colours, world (H, W, 3) positions (NaN =
    background), boxes {part: (min, max)} world boxes.
    Returns (labels (H, W) int, names list): labels -1 = background or
    unknown, otherwise the index into names."""
    names = list(boxes)
    H, W = ids.shape[:2]
    key = np.round(np.asarray(ids, dtype=np.float64).reshape(-1, ids.shape[-1]), 4)
    u, inv = np.unique(key, axis=0, return_inverse=True)
    inv = inv.ravel()
    wf = np.asarray(world, dtype=np.float64).reshape(-1, 3)
    valid = ~np.isnan(wf[:, 0])
    labels = np.full(H * W, -1, dtype=np.int64)
    if not names:
        return labels.reshape(H, W), names
    mins = np.array([boxes[n][0] for n in names], dtype=np.float64) - tol
    maxs = np.array([boxes[n][1] for n in names], dtype=np.float64) + tol
    vol = np.prod(np.maximum(maxs - mins, 1e-9), axis=1)
    for i in range(len(u)):
        m = (inv == i) & valid
        if not m.any():
            continue
        pts = wf[m]
        if len(pts) > 4000:
            pts = pts[np.linspace(0, len(pts) - 1, 4000).astype(int)]
        inside = np.all((pts[:, None, :] >= mins[None]) & (pts[:, None, :] <= maxs[None]), axis=2)
        share = inside.mean(axis=0)
        best = np.max(share)
        if best < min_share:
            continue
        cand = np.where(share >= best - 1e-9)[0]
        j = cand[np.argmin(vol[cand])]          # tie: the tightest box
        labels[m] = j
    return labels.reshape(H, W), names


def luminance(rgb):
    return np.asarray(rgb, dtype=np.float64)[..., :3] @ LUM


def stats(rgb, mask):
    """Brightness of the pixels in mask: percent of white (display values)."""
    n = int(np.count_nonzero(mask))
    if n == 0:
        return {"pixels": 0}
    px = np.asarray(rgb, dtype=np.float64)[mask][:, :3]
    L = px @ LUM
    q = np.percentile(L, [5, 50, 95])
    return {"pixels": n,
            "mean_pct": round(float(L.mean()) * 100.0, 1),
            "p5_pct": round(float(q[0]) * 100.0, 1),
            "median_pct": round(float(q[1]) * 100.0, 1),
            "p95_pct": round(float(q[2]) * 100.0, 1),
            "clipped_pct": round(float(np.mean(px.max(axis=1) >= 0.995)) * 100.0, 2),
            "rgb": [round(float(c), 3) for c in px.mean(axis=0)]}


def bbox_norm(mask):
    """(u0, v0, u1, v1) of a mask in 0..1 (origin top left) or None."""
    ys, xs = np.nonzero(mask)
    if not len(xs):
        return None
    H, W = mask.shape
    return [round(float(xs.min()) / W, 4), round(float(ys.min()) / H, 4),
            round(float(xs.max() + 1) / W, 4), round(float(ys.max() + 1) / H, 4)]


def to_png_bytes_rgb8(rgb):
    """Display values (H, W, 3) -> uint8 array (clipped)."""
    return (np.clip(np.asarray(rgb, dtype=np.float64)[..., :3], 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)


# ---------------------------------------------------------------------------
# 0.43.9.1 (LIVE Quira): linear EXRs. A production scene may save the beauty
# as scene-linear ("Linear sRGB", header isLinear true) with high values;
# what the client sees comes after the grading (AE). The kit shows and
# measures such renders through a simple view: exposure (EV) + sRGB curve.
# ---------------------------------------------------------------------------
def srgb_encode(x):
    """Linear 0..1 -> sRGB display value (clipped)."""
    x = np.clip(np.asarray(x, dtype=np.float64), 0.0, 1.0)
    return np.where(x <= 0.0031308, 12.92 * x, 1.055 * np.power(x, 1.0 / 2.4) - 0.055)


def srgb_decode(v):
    """sRGB display value -> linear."""
    v = np.clip(np.asarray(v, dtype=np.float64), 0.0, 1.0)
    return np.where(v <= 0.04045, v / 12.92, np.power((v + 0.055) / 1.055, 2.4))


def display(rgb_linear, ev=0.0):
    """Scene-linear RGB -> display values with an exposure offset in EV."""
    return srgb_encode(np.asarray(rgb_linear, dtype=np.float64) * (2.0 ** float(ev)))


def ev_for_target(lin_values, target_pct, q=50.0):
    """EV that puts the q-th percentile of linear values at target_pct %
    on the display (sRGB is monotonic, so the percentile maps through)."""
    v = float(np.percentile(np.asarray(lin_values, dtype=np.float64), q))
    if not v > 0.0:
        raise ValueError("no light in the region")
    want = float(srgb_decode(float(target_pct) / 100.0))
    return float(np.log2(want / v))


FACING = {"front": (2, 1.0), "back": (2, -1.0), "right": (0, 1.0), "left": (0, -1.0),
          "up": (1, 1.0), "down": (1, -1.0)}


def facing_mask(N, axes, facing, min_dot=0.4):
    """Pixels whose normal points `facing` in camera terms. N (H, W, 3)
    world normals, axes = (X right, Y up, Z towards the camera)."""
    if facing is None:
        return np.ones(np.asarray(N).shape[:2], dtype=bool)
    if facing not in FACING:
        raise ValueError("facing is one of %s" % ", ".join(sorted(FACING)))
    k, sgn = FACING[facing]
    a = np.asarray(axes[k], dtype=np.float64)
    a = a / max(np.linalg.norm(a), 1e-12)
    return (np.asarray(N, dtype=np.float64) @ a) * sgn >= float(min_dot)


def box_mask(shape, box):
    """Pixels inside the image box (u0, v0, u1, v1), 0..1, origin top left."""
    H, W = shape[:2]
    u0, v0, u1, v1 = (float(t) for t in box)
    m = np.zeros((H, W), dtype=bool)
    x0, x1 = int(np.floor(max(0.0, u0) * W)), int(np.ceil(min(1.0, u1) * W))
    y0, y1 = int(np.floor(max(0.0, v0) * H)), int(np.ceil(min(1.0, v1) * H))
    if x1 > x0 and y1 > y0:
        m[y0:y1, x0:x1] = True
    return m
