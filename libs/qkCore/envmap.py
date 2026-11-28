# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Environment HDR (Octane TextureEnvironment) in kit directions (0.44.2).

Pure numpy, no lx. The lat-long image of the environment is resampled to the kit
grid (qkCore.lobe.direction_grid: az 0 = +Z, az 90 = +X, el up = +Y)
so the light map can show it beneath the lights.

Mapping image -> direction (assumption, still to be checked live):
  u = 0.5 + ENV_U_SIGN * (az - ENV_ROT_SIGN * rot - ENV_AZ0) / 360
  v = 0.5 - el / 180          (row 0 = top)
Seen from inside the image is not mirrored; the image centre points to
ENV_AZ0. rot = oc_rotation.Y in degrees rotates the environment about +Y.
"""

import numpy as np

ENV_U_SIGN = -1.0
ENV_AZ0 = 180.0
ENV_ROT_SIGN = 1.0


def env_uv(az, el, rot=0.0):
    """Image coordinates (u, v) 0..1 for kit directions az/el in degrees."""
    az = np.asarray(az, dtype=np.float64)
    el = np.asarray(el, dtype=np.float64)
    u = np.mod(0.5 + ENV_U_SIGN * (az - ENV_ROT_SIGN * float(rot) - ENV_AZ0) / 360.0, 1.0)
    v = np.clip(0.5 - el / 180.0, 0.0, 1.0)
    return u, v


def az_el_of(u, v, rot=0.0):
    """Inverse of env_uv: kit direction (az, el) in degrees of a pixel."""
    az = ENV_AZ0 + ENV_ROT_SIGN * float(rot) + (np.asarray(u, dtype=np.float64) - 0.5) * 360.0 / ENV_U_SIGN
    az = (az + 180.0) % 360.0 - 180.0
    el = (0.5 - np.asarray(v, dtype=np.float64)) * 180.0
    return az, el


def sample(img, u, v):
    """Bilinear, wrapping in u, clamped at the edge in v. img (H, W, C)."""
    img = np.asarray(img, dtype=np.float32)
    h, w = img.shape[:2]
    x = np.asarray(u) * w - 0.5
    y = np.clip(np.asarray(v) * h - 0.5, 0.0, h - 1.0)
    x0 = np.floor(x).astype(np.int64)
    y0 = np.floor(y).astype(np.int64)
    fx = (x - x0)[..., None]
    fy = (y - y0)[..., None]
    x0 %= w
    x1 = (x0 + 1) % w
    y1 = np.minimum(y0 + 1, h - 1)
    top = img[y0, x0] * (1.0 - fx) + img[y0, x1] * fx
    bot = img[y1, x0] * (1.0 - fx) + img[y1, x1] * fx
    return (top * (1.0 - fy) + bot * fy).astype(np.float32)


def kit_from_env(img, rot=0.0, width=360, height=180, grid=None):
    """(height, width, 3) linear: the environment in the kit grid (light map)."""
    if grid is None:
        from . import lobe
        grid = lobe.direction_grid(width, height)
    d = np.asarray(grid, dtype=np.float64)
    az = np.degrees(np.arctan2(d[..., 0], d[..., 2]))
    el = np.degrees(np.arcsin(np.clip(d[..., 1], -1.0, 1.0)))
    u, v = env_uv(az, el, rot)
    out = sample(img, u, v)
    if out.ndim == 2:
        out = np.repeat(out[..., None], 3, axis=-1)
    return out[..., :3]


def brightest(img, rot=0.0):
    """Kit direction (az, el) of the brightest pixel (for tests/checks)."""
    a = np.asarray(img, dtype=np.float32)
    lum = a[..., :3].mean(-1) if a.ndim == 3 else a
    y, x = np.unravel_index(int(np.argmax(lum)), lum.shape)
    h, w = lum.shape
    return tuple(float(t) for t in az_el_of((x + 0.5) / w, (y + 0.5) / h, rot))
