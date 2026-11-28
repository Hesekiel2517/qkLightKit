# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Light effect on the product (0.28) -- pure numpy maths, no Modo.

Input is a G-buffer from the camera (per pixel position P and normal
N on the product, valid mask). From it, per light:

    reflect_area   where and how bright an area light is reflected
                   (reflection ray hits the card; value = card texture)
    reflect_kugel  the same for studio lights (exit point on the
                   studio sphere -> lobe mask as in the bake)
    illum_area     how strongly it lights the product (Lambert, emission
                   direction, 1/r^2; spot: cone with soft edge)
    illum_kugel    studio light: Lambert towards the light direction (distant)

Shadows are not computed. All values >= 0, unnormalised.
"""

import math

import numpy as np

from . import lobe


def _norm(a):
    n = np.linalg.norm(a, axis=-1, keepdims=True)
    return a / np.maximum(n, 1e-12)


def reflect_dirs(P, N, eye):
    V = _norm(P - np.asarray(eye, dtype=np.float64))
    N = _norm(N)
    flip = np.sum(N * V, axis=-1, keepdims=True) > 0.0
    N = np.where(flip, -N, N)
    return V - 2.0 * np.sum(V * N, axis=-1, keepdims=True) * N


def reflect_area(P, N, eye, card, params=None):
    """card: dict centre, D (pivot->light), X, Y (card frame, seen from
    outside: x right, y up), hw, hh."""
    R = reflect_dirs(P, N, eye)
    D = np.asarray(card["D"], dtype=np.float64)
    c = np.asarray(card["centre"], dtype=np.float64)
    den = R @ D
    t = ((c - P) @ D) / np.where(np.abs(den) < 1e-9, 1e-9, den)
    H = P + R * t[..., None]
    x = ((H - c) @ np.asarray(card["X"], dtype=np.float64)) / max(card["hw"], 1e-9)
    y = ((H - c) @ np.asarray(card["Y"], dtype=np.float64)) / max(card["hh"], 1e-9)
    inside = (t > 0) & (np.abs(x) <= 1.0) & (np.abs(y) <= 1.0)
    if card.get("round"):
        inside &= (x * x + y * y) <= 1.0
    if params and float(params.get("spot_mix", 0.0)) > 0.0:
        v = lobe.card_factor(np.clip(x, -1, 1), np.clip(y, -1, 1), params)[..., 1]
    else:
        v = np.ones(x.shape)
    return np.where(inside, v, 0.0)


def reflect_kugel(P, N, eye, C, R, light):
    Rd = reflect_dirs(P, N, eye)
    C = np.asarray(C, dtype=np.float64)
    m = P - C
    b = np.sum(m * Rd, axis=-1)
    disc = b * b - (np.sum(m * m, axis=-1) - R * R)
    t = -b + np.sqrt(np.maximum(disc, 0.0))
    E = P + Rd * t[..., None]
    d = _norm(E - C)
    return lobe.lobe_mask(d, light) * (disc >= 0)


def illum_area(P, N, Lc, D, area=1.0, beam=None, hardness=0.6):
    """Lc: centre of the light; D: direction pivot -> light (light emits
    towards -D). beam: spot cone (full angle, degrees) or None."""
    l = np.asarray(Lc, dtype=np.float64) - P
    r2 = np.maximum(np.sum(l * l, axis=-1), 1e-6)
    l = l / np.sqrt(r2)[..., None]
    Nn = _norm(N)
    lam = np.maximum(np.sum(Nn * l, axis=-1), 0.0)
    cos_e = l @ np.asarray(D, dtype=np.float64)
    val = lam * np.maximum(cos_e, 0.0) * area / r2
    if beam is not None:
        th = np.degrees(np.arccos(np.clip(cos_e, -1.0, 1.0)))
        half = max(float(beam) * 0.5, 0.5)
        inner = half * min(max(float(hardness), 0.0), 0.99)
        k = np.clip((half - th) / max(half - inner, 1e-6), 0.0, 1.0)
        val = val * (k * k * (3.0 - 2.0 * k)) / np.maximum(cos_e, 1e-3)
    return val


def illum_kugel(N, D, size_deg=20.0):
    """Studio light as a distant area source: Lambert to the centre, softened
    by size (penumbra width ~ light size)."""
    Nn = _norm(N)
    c = Nn @ np.asarray(D, dtype=np.float64)
    s = math.sin(math.radians(min(max(size_deg, 1.0), 89.0)))
    return np.clip((c + s) / (1.0 + s), 0.0, 1.0) ** 1.5



# ---------------------------------------------------------------- Card coordinates (0.32)
def card_map_area(P, N, eye, card, params=None):
    """Per pixel: where on the area light the reflection ray points.
    Returns x, y (card coordinates, edge = 1), inside, value (emission
    strength there: gradient/spots or 1)."""
    R = reflect_dirs(P, N, eye)
    D = np.asarray(card["D"], dtype=np.float64)
    c = np.asarray(card["centre"], dtype=np.float64)
    den = R @ D
    t = ((c - P) @ D) / np.where(np.abs(den) < 1e-9, 1e-9, den)
    H = P + R * t[..., None]
    x = ((H - c) @ np.asarray(card["X"], dtype=np.float64)) / max(card["hw"], 1e-9)
    y = ((H - c) @ np.asarray(card["Y"], dtype=np.float64)) / max(card["hh"], 1e-9)
    front = t > 0
    inside = front & (np.abs(x) <= 1.0) & (np.abs(y) <= 1.0)
    if card.get("round"):
        inside &= (x * x + y * y) <= 1.0
    if params and float(params.get("spot_mix", 0.0)) > 0.0:
        v = lobe.card_factor(np.clip(x, -1.5, 1.5), np.clip(y, -1.5, 1.5), params)[..., 1]
    else:
        v = np.ones(x.shape)
    x = np.where(front, x, 9.0)
    y = np.where(front, y, 9.0)
    return x, y, inside, np.where(inside, v, 0.0)


def card_map_kugel(P, N, eye, C, R, light):
    """The same for studio lights: x, y in the lobe (edge = 1), inside,
    value = lobe mask (softness, gradient)."""
    Rd = reflect_dirs(P, N, eye)
    C = np.asarray(C, dtype=np.float64)
    m = P - C
    b = np.sum(m * Rd, axis=-1)
    disc = b * b - (np.sum(m * m, axis=-1) - R * R)
    t = -b + np.sqrt(np.maximum(disc, 0.0))
    d = _norm(P + Rd * t[..., None] - C)
    az = math.radians(light.get("azimuth", 0.0))
    el = math.radians(light.get("elevation", 30.0))
    ce = math.cos(el)
    Dv = np.array([ce * math.sin(az), math.sin(el), ce * math.cos(az)])
    up = np.array([0.0, 1.0, 0.0]) if abs(Dv[1]) < 0.999 else np.array([1.0, 0.0, 0.0])
    T = np.cross(up, Dv)
    T /= np.linalg.norm(T)
    B = np.cross(Dv, T)
    cosg = np.clip(d @ Dv, -1.0, 1.0)
    g = np.arccos(cosg)
    o = d - cosg[..., None] * Dv
    phi = np.arctan2(o @ B, o @ T) - math.radians(light.get("rotation", 0.0))
    size = math.radians(light.get("size", 20.0))
    au = size * max(light.get("stretch", 1.0), 0.01)
    x = g * np.cos(phi) / max(au, 1e-6)
    y = g * np.sin(phi) / max(size, 1e-6)
    inside = (x * x + y * y <= 1.0) & (disc >= 0)
    v = lobe.lobe_mask(d, light) * (disc >= 0)
    return x, y, inside, v
