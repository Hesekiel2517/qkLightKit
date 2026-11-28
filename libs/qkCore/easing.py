# Copied unchanged from qkCamera Kit 1.3.0 (libs/cameraKit/easing.py), MIT.
# Shared basis for qkCore; the Camera Kit migrates to qkCore in a later step.
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkCamera Kit
"""Easing curves.

All functions map x in [0,1] to a travelled fraction in [0,1] with f(0)=0
and f(1)=1.
"""

import math


def clamp01(x):
    return 0.0 if x < 0.0 else (1.0 if x > 1.0 else x)


def linear(x):
    return clamp01(x)


def smoothstep(x):
    x = clamp01(x)
    return x * x * (3.0 - 2.0 * x)


def smootherstep(x):
    """C2 continuous -- no acceleration jump at the ends. The default."""
    x = clamp01(x)
    return x * x * x * (x * (x * 6.0 - 15.0) + 10.0)


def ease_in_out_sine(x):
    x = clamp01(x)
    return 0.5 - 0.5 * math.cos(math.pi * x)


def trapezoid(x, a_in=0.25, a_out=0.25):
    """Trapezoidal velocity profile: accelerate, cruise, decelerate.

    a_in and a_out are the fractions of the total duration spent
    accelerating and decelerating. The cruise phase runs at constant speed,
    which is what makes a dolly move read as deliberate rather than floaty.

    a_in + a_out is clamped to 1, in which case the profile degenerates to a
    pure accelerate/decelerate ramp with no cruise.
    """
    x = clamp01(x)
    a_in = max(0.0, a_in)
    a_out = max(0.0, a_out)
    tot = a_in + a_out
    if tot > 1.0:
        a_in /= tot
        a_out /= tot
    denom = 1.0 - (a_in + a_out) * 0.5
    if denom < 1.0e-9:
        return x
    v = 1.0 / denom
    if a_in > 0.0 and x <= a_in:
        return v * x * x / (2.0 * a_in)
    if x <= 1.0 - a_out:
        return v * (x - a_in * 0.5)
    if a_out > 0.0:
        d = 1.0 - x
        return 1.0 - v * d * d / (2.0 * a_out)
    return 1.0


def trapezoid_velocity(x, a_in=0.25, a_out=0.25):
    """Derivative of trapezoid(), normalized so the integral over [0,1] is 1."""
    x = clamp01(x)
    a_in = max(0.0, a_in)
    a_out = max(0.0, a_out)
    tot = a_in + a_out
    if tot > 1.0:
        a_in /= tot
        a_out /= tot
    denom = 1.0 - (a_in + a_out) * 0.5
    if denom < 1.0e-9:
        return 1.0
    v = 1.0 / denom
    if a_in > 0.0 and x <= a_in:
        return v * x / a_in
    if x <= 1.0 - a_out:
        return v
    if a_out > 0.0:
        return v * (1.0 - x) / a_out
    return v


CURVES = {
    "linear": linear,
    "smoothstep": smoothstep,
    "smootherstep": smootherstep,
    "sine": ease_in_out_sine,
}


def by_name(name):
    return CURVES.get(name, smootherstep)
