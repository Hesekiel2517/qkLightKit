# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Photographic units and colour, without any Modo import.

Intensities are handled in stops (EV, log2) wherever a person or an
interpolation touches them: one stop is the same visual step at any level,
and a fade in stops does not jump at the dark end. Colour temperature is
interpolated in mired (1e6 / K), which is perceptually close to even.
"""

import math

EV_FLOOR = -20.0          # intensity 0 maps to this many stops (~1e-6)


def to_ev(intensity):
    """Linear intensity -> stops relative to 1.0."""
    if intensity <= 0.0:
        return EV_FLOOR
    return max(EV_FLOOR, math.log2(intensity))


def from_ev(ev):
    if ev <= EV_FLOOR:
        return 0.0
    return 2.0 ** ev


def nudge_ev(intensity, stops):
    """Brighten/darken by `stops`; 0 stays 0 (a muted level is not raised)."""
    if intensity <= 0.0:
        return 0.0
    return intensity * (2.0 ** stops)


def lerp_ev(a, b, t):
    """Interpolate two intensities in stops. A fade to/from 0 runs in stops
    down to EV_FLOOR, so it reaches black smoothly instead of snapping."""
    return from_ev(to_ev(a) + (to_ev(b) - to_ev(a)) * t)


def to_mired(kelvin):
    return 1.0e6 / max(kelvin, 1.0)


def from_mired(mired):
    return 1.0e6 / max(mired, 1.0e-6)


def lerp_kelvin(k0, k1, t):
    return from_mired(to_mired(k0) + (to_mired(k1) - to_mired(k0)) * t)


def kelvin_rgb(kelvin):
    """Helland fit, linearised (gamma 2.2), normalised to Rec.709 luminance 1.
    Identical to sl_kelvin() in osl/OctaneSpotlight_v2.osl."""
    t = min(max(kelvin, 1000.0), 12000.0) / 100.0
    if t <= 66.0:
        r = 1.0
        g = min(max(0.39008157876 * math.log(t) - 0.63184144378, 0.0), 1.0)
    else:
        r = min(max(1.29293618606 * (t - 60.0) ** -0.1332047592, 0.0), 1.0)
        g = min(max(1.12989086089 * (t - 60.0) ** -0.0755148492, 0.0), 1.0)
    if t >= 66.0:
        b = 1.0
    elif t <= 19.0:
        b = 0.0
    else:
        b = min(max(0.54320678911 * math.log(t - 10.0) - 1.19625408914, 0.0), 1.0)
    r, g, b = r ** 2.2, g ** 2.2, b ** 2.2
    lum = max(0.2126 * r + 0.7152 * g + 0.0722 * b, 1.0e-4)
    return (r / lum, g / lum, b / lum)


WHITE_K = 5600.0      # kit white balance: this temperature comes out neutral


def kelvin_rgb_wb(kelvin, white=WHITE_K):
    """kelvin_rgb relative to a white balance (like a camera set to `white`):
    `white` itself comes out neutral grey. Luminance 1. white 0/None = off."""
    c = kelvin_rgb(kelvin)
    if not white:
        return c
    w = kelvin_rgb(white)
    c = tuple(ci / max(wi, 1.0e-4) for ci, wi in zip(c, w))
    lum = max(0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2], 1.0e-4)
    return tuple(ci / lum for ci in c)


# ---------------------------------------------------------------------------
# Beam / field profile (same curve as osl/OctaneSpotlight_v2.osl)
# ---------------------------------------------------------------------------

_LN2 = math.log(2.0)
_P_NUM = math.log(math.log(10.0) / math.log(2.0))   # 1.200645


def profile(theta_deg, beam_deg, field_deg):
    """Relative intensity at `theta_deg` off axis. 0.5 at beam/2, 0.1 at
    field/2 exactly. beam/field are FULL angles in degrees."""
    hb = max(beam_deg * 0.5, 1.0e-3)
    hf = max(field_deg * 0.5, hb * 1.02)
    p = _P_NUM / math.log(hf / hb)
    return math.exp(-_LN2 * (max(theta_deg, 0.0) / hb) ** p)


def flux_scale(beam_deg, ref_beam_deg=30.0):
    """'Zoom keeps flux': centre gain when narrowing from ref_beam."""
    return (ref_beam_deg / max(beam_deg, 1.0)) ** 2


# ---------------------------------------------------------------------------
# Smart dolly: move a card light without changing what the product receives
# ---------------------------------------------------------------------------

def dolly_intensity(intensity, dist_old, dist_new, keep_size_angle=True):
    """Intensity a card needs after moving from dist_old to dist_new.

    keep_size_angle=True: the card grows with distance (same angular size,
    same look in reflections) -> radiance stays, intensity unchanged.
    keep_size_angle=False: the card keeps its physical size -> irradiance
    falls with 1/d^2, so intensity is raised by (d_new/d_old)^2.
    """
    if keep_size_angle:
        return intensity
    d0 = max(dist_old, 1.0e-6)
    return intensity * (dist_new / d0) ** 2
