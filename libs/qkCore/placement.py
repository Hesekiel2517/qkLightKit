# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Where does a light go when someone clicks on the product?

All functions take the click as
    P  surface point (world)          N  surface normal (world, outward)
    V  unit view direction, eye -> P  C, r  canvas sphere centre / radius
and return the point S on the canvas sphere where the light sits, or None.
Azimuth/elevation follow the kit convention:
    D = (cos el * sin az, sin el, cos el * cos az), az 0 = +Z, el + = up.

Modes (keys/order shown in the UI):
    reflect  the highlight appears exactly at P            (photographers' default)
    illum    the light shines straight onto P along N      (fill / key on matte parts)
    rim      the light sits behind P, grazing the edge seen from the camera
    orbit    the light sits behind P as seen from the canvas centre
"""

import math

from . import vec

MODES = ("reflect", "illum", "rim", "orbit")
RIM_TILT = 1.0          # rim: weight of the screen-tangent normal vs. backlight


def reflect(v, n):
    n = vec.norm(n)
    return vec.norm(vec.sub(v, vec.scale(n, 2.0 * vec.dot(v, n))))


def sphere_exit(p, d, c, r):
    """Ray p + t d (t > 0) against the sphere (c, r). p is normally inside,
    so this is the exit point. None when the ray misses."""
    d = vec.norm(d)
    m = vec.sub(p, c)
    b = vec.dot(m, d)
    disc = b * b - (vec.dot(m, m) - r * r)
    if disc < 0.0:
        return None
    t = -b + math.sqrt(disc)
    if t <= 0.0:
        return None
    return vec.add(p, vec.scale(d, t))


def direction_for(mode, p, n, v, c):
    """Unit direction from P (or from C for 'orbit') toward the light."""
    n = vec.norm(n)
    v = vec.norm(v)
    if mode == "reflect":
        return reflect(v, n)
    if mode == "illum":
        return n
    if mode == "rim":
        nt = vec.sub(n, vec.scale(v, vec.dot(n, v)))     # normal, screen-tangent part
        if vec.length(nt) < 1.0e-6:
            return v                                     # facing camera: straight backlight
        return vec.norm(vec.add(v, vec.scale(vec.norm(nt), RIM_TILT)))
    if mode == "orbit":
        return vec.norm(vec.sub(p, c), v)
    raise ValueError("unknown placement mode: %r" % (mode,))


def place(mode, p, n, v, c, r):
    """Point S on the canvas for a click, or None."""
    d = direction_for(mode, p, n, v, c)
    origin = c if mode == "orbit" else p
    return sphere_exit(origin, d, c, r)


def az_el_from_dir(d):
    """Unit direction -> (azimuth, elevation) in degrees."""
    d = vec.norm(d)
    y = max(-1.0, min(1.0, d[1]))
    return math.degrees(math.atan2(d[0], d[2])), math.degrees(math.asin(y))


def dir_from_az_el(az_deg, el_deg):
    az, el = math.radians(az_deg), math.radians(el_deg)
    ce = math.cos(el)
    return (ce * math.sin(az), math.sin(el), ce * math.cos(az))


def place_az_el(mode, p, n, v, c, r):
    s = place(mode, p, n, v, c, r)
    if s is None:
        return None
    return az_el_from_dir(vec.sub(s, c))


# ---------------------------------------------------------------------------
# Camera pin (P3): keep a highlight on the product while the camera moves
# ---------------------------------------------------------------------------

def pin_direction(p, n, eye, c, r):
    """Canvas direction (from C) that puts the highlight back on P when the
    camera is at `eye`. Pure maths: no raycast, so it evaluates identically
    while scrubbing and on a render farm. None when P faces away."""
    v = vec.norm(vec.sub(p, eye))
    if vec.dot(v, vec.norm(n)) >= 0.0:
        return None                       # P is not visible from eye
    s = sphere_exit(p, reflect(v, n), c, r)
    if s is None:
        return None
    return vec.norm(vec.sub(s, c))


def pinned_az_el(az_el_world, p, n, eye, c, r, strength):
    """Blend the world-fixed direction with the pinned one (0..1)."""
    d0 = dir_from_az_el(*az_el_world)
    if strength <= 0.0:
        return az_el_world
    d1 = pin_direction(p, n, eye, c, r)
    if d1 is None:
        return az_el_world
    return az_el_from_dir(vec.slerp_dir(d0, d1, min(strength, 1.0)))


# ---------------------------------------------------------------------------
# P3 (0.9): relative pin
# ---------------------------------------------------------------------------
# A light stores its world direction D0 (slAzimuth/slElevation) together with
# the eye E0 it was set up from and the product point P / normal N. When the
# camera moves to E, D0 is turned by the rotation that carries the highlight
# reflection direction seen from E0 onto the one seen from E. Consequences:
#   * a light placed by clicking (D0 = reflection from E0) lands exactly on P
#     again -- the highlight sticks to the product
#   * a light that was nudged afterwards keeps its offset to P
#   * E0 == E is the identity, so editing never jumps
# c / r given (Kugel/sphere lights): directions are canvas directions from the
# sphere centre C, the highlight is where the reflection ray exits the sphere.

def rotate_between(a, b):
    """Function v -> R v with R the shortest-arc rotation a -> b."""
    a, b = vec.norm(a), vec.norm(b)
    axis = vec.cross(a, b)
    s = vec.length(axis)
    c = max(-1.0, min(1.0, vec.dot(a, b)))
    if s < 1.0e-9:
        if c > 0.0:
            return lambda v: tuple(v)
        axis = vec.any_perpendicular(a)          # 180 deg about any normal axis
        return lambda v: vec.sub(vec.scale(axis, 2.0 * vec.dot(axis, v)), v)
    k = vec.scale(axis, 1.0 / s)

    def rot(v):
        # Rodrigues
        return vec.add(vec.add(vec.scale(v, c), vec.scale(vec.cross(k, v), s)),
                       vec.scale(k, vec.dot(k, v) * (1.0 - c)))
    return rot


def pin_reference(p, n, eye, c=None, r=None):
    """Direction (from P, or from C when c/r are given) under which the
    highlight sits on P for a camera at `eye`. None when P faces away."""
    if c is not None and r is not None:
        return pin_direction(p, n, eye, c, r)
    v = vec.norm(vec.sub(p, eye))
    if vec.dot(v, vec.norm(n)) >= 0.0:
        return None
    return reflect(v, n)


def pinned_dir(d0, p, n, eye0, eye, strength, c=None, r=None):
    """Effective light direction for a camera at `eye` (see above).
    eye0 None: absolute pin (highlight exactly on P, offsets ignored)."""
    d0 = vec.norm(d0)
    s = max(0.0, min(1.0, float(strength)))
    if s <= 0.0 or eye is None:
        return d0
    now = pin_reference(p, n, eye, c, r)
    if now is None:
        return d0
    if eye0 is None:
        target = now
    else:
        then = pin_reference(p, n, eye0, c, r)
        if then is None:
            return d0
        target = vec.norm(rotate_between(then, now)(d0))
    return vec.slerp_dir(d0, target, s)


def pinned_az_el_rel(az, el, p, n, eye0, eye, strength, c=None, r=None):
    return az_el_from_dir(pinned_dir(dir_from_az_el(az, el), p, n, eye0, eye,
                                     strength, c, r))


def pin_normal_for(p, d, eye):
    """Normal that makes the CURRENT direction d a highlight on p seen from
    eye (bisector) -- pins lights that were never placed by clicking."""
    to_eye = vec.norm(vec.sub(eye, p))
    return vec.norm(vec.add(vec.norm(d), to_eye), to_eye)


# ---------------------------------------------------------------------------
# Target, 0.16: light stands at L, aims at T
# ---------------------------------------------------------------------------

def aim_from_target(light_pos, target_pos, min_dist=0.02):
    """(az, el, dist) of a light at light_pos that aims at target_pos
    (kit convention: direction from target to light)."""
    d = vec.sub(light_pos, target_pos)
    dist = vec.length(d)
    if dist < 1e-9:
        return 0.0, 0.0, min_dist
    az, el = az_el_from_dir(d)
    return az, el, max(dist, min_dist)


def light_from_aim(target_pos, az, el, dist):
    """Light position from target + direction + distance (inverse)."""
    return vec.add(target_pos, vec.scale(dir_from_az_el(az, el), dist))
