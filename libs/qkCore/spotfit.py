# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Spot <-> light patch on a surface (0.30) -- pure maths.

A round light cone (half opening angle alpha) hits a plane as an
ellipse. Local plane: cone axis tilted by theta against the surface normal,
foot point of the spotlight at the origin, tilt towards +x
(away from the light). With h = height of the spotlight above the plane:

    x1, x2 = h tan(theta - alpha), h tan(theta + alpha)   (near/far edge)
    a      = (x2 - x1) / 2                                 (semi-major axis)
    xc     = (x2 + x1) / 2                                 (centre of the ellipse)
    e      = sin(theta) / cos(alpha)                       (eccentricity)
    b      = a sqrt(1 - e^2)                               (semi-minor axis)

Condition: theta + alpha < 90 degrees (otherwise no closed ellipse).
The spotlight stands at distance L from the ellipse centre:
    L = h sqrt(1 + (xc/h)^2)

Kit parameters: direction (theta, side), distance L, size (b), soft
edge (b_in of the inner ellipse). From these: alpha, alpha_in (hardness), a, h.
"""

import math

MAX_SUM = math.radians(88.0)


def footprint(theta, alpha, L):
    """(a, b, xc, h) for tilt theta, cone alpha, distance L to the centre."""
    t1, t2 = math.tan(theta - alpha), math.tan(theta + alpha)
    k = 0.5 * (t1 + t2)                 # xc / h
    h = L / math.sqrt(1.0 + k * k)
    a = 0.5 * h * (t2 - t1)
    e = math.sin(theta) / max(math.cos(alpha), 1e-9)
    b = a * math.sqrt(max(0.0, 1.0 - e * e))
    return a, b, k * h, h


def _bisect(f, lo, hi, n=60):
    flo = f(lo)
    for _ in range(n):
        mid = 0.5 * (lo + hi)
        fm = f(mid)
        if (fm > 0) == (flo > 0):
            lo, flo = mid, fm
        else:
            hi = mid
    return 0.5 * (lo + hi)


def alpha_for_b(theta, L, b):
    """Cone alpha so that the semi-minor axis is b (theta, L fixed)."""
    hi = max(1e-4, MAX_SUM - theta)
    if footprint(theta, hi, L)[1] < b:
        return hi
    return _bisect(lambda al: footprint(theta, al, L)[1] - b, 1e-5, hi)


def theta_for_a(L, b, a):
    """Tilt theta (with matching alpha) so that the semi-major axis is a."""
    if a <= b * 1.0005:
        return 0.0, alpha_for_b(0.0, L, b)

    def f(th):
        al = alpha_for_b(th, L, b)
        return footprint(th, al, L)[0] - a
    hi = math.radians(75.0)          # 0.32.6: above this it becomes grazing and jumpy
    # a grows with theta; if it is too small even at hi -> hi
    if f(hi) < 0:
        th = hi
    else:
        th = _bisect(f, 0.0, hi)
    return th, alpha_for_b(th, L, b)


def solve_keep_oval(a, b, L):
    """Change distance L, patch (a, b) stays: (theta, alpha)."""
    return theta_for_a(L, b, a)


def hardness_for(theta, alpha, L, b_in):
    """Inner half-cone such that the inner ellipse has the semi-minor axis b_in
    (same spotlight). Returns alpha_in / alpha."""
    if b_in <= 0.0:
        return 0.0
    if footprint(theta, alpha, L)[1] <= b_in:
        return 1.0
    # same spotlight: height h fixed -> L_in from h
    _a, _b, xc, h = footprint(theta, alpha, L)

    def b_of(al):
        t1, t2 = math.tan(theta - al), math.tan(theta + al)
        a2 = 0.5 * h * (t2 - t1)
        e = math.sin(theta) / max(math.cos(al), 1e-9)
        return a2 * math.sqrt(max(0.0, 1.0 - e * e))
    al_in = _bisect(lambda al: b_of(al) - b_in, 1e-6, alpha)
    return max(0.0, min(1.0, al_in / alpha))
