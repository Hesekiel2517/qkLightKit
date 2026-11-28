# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Directions in the camera's view and normalised image coordinates.

Camera-relative direction (where the light stands, seen from the target):
    side   degrees around the target, measured from the camera:
           0 = from the camera, +90 = camera right, -90 = camera left,
           180 = from behind (back light)
    up     degrees above the target's horizontal plane (world +Y), like
           the kit's elevation
The kit's world direction D(az, el) = (cos el sin az, sin el, cos el cos az)
points from the aim point to the light; the camera's azimuth is that of
(eye - target). So az = az_cam + side, el = up.

Named directions (sugar for the AI): front, front-right, right, back-right,
back, back-left, left, front-left, top, bottom; "high"/"low" change up.

Normalised image coordinates: u, v in 0..1, origin top left, from kit
pixel index coordinates (pixel centre at i): u = (x + 0.5) / W.
"""

import math

from qkCore import placement as PL
from qkCore import vec

SIDES = {
    "front": 0.0, "front-right": 45.0, "right": 90.0, "back-right": 135.0,
    "back": 180.0, "back-left": -135.0, "left": -90.0, "front-left": -45.0,
}
DEFAULT_UP = 30.0


def _wrap180(a):
    return ((float(a) + 180.0) % 360.0) - 180.0


def camera_azimuth(eye, target):
    """World azimuth of the direction target -> camera (kit convention)."""
    d = vec.sub(eye, target)
    if abs(d[0]) < 1e-12 and abs(d[2]) < 1e-12:
        return 0.0                       # camera straight above/below
    return math.degrees(math.atan2(d[0], d[2]))


def parse_direction(spec):
    """'front-left', 'left high', 'top', (side, up), {'side':..,'up':..}
    -> (side, up) in degrees."""
    if isinstance(spec, dict):
        return float(spec.get("side", 0.0)), float(spec.get("up", DEFAULT_UP))
    if isinstance(spec, (tuple, list)):
        side = float(spec[0])
        up = float(spec[1]) if len(spec) > 1 else DEFAULT_UP
        return side, up
    words = str(spec or "front").strip().lower().replace("_", "-").split()
    side, up = 0.0, DEFAULT_UP
    for w in words:
        if w in SIDES:
            side = SIDES[w]
        elif w == "top":
            up = 80.0
        elif w == "bottom":
            up = -60.0
        elif w == "high":
            up = 55.0
        elif w == "low":
            up = 10.0
        elif w == "level":
            up = 0.0
        else:
            raise ValueError("Unknown direction word %r (use %s, top, bottom, high, low, level)"
                             % (w, ", ".join(sorted(SIDES))))
    return side, up


def world_az_el(eye, target, spec):
    """Camera-relative direction -> kit (azimuth, elevation) at target."""
    side, up = parse_direction(spec)
    az = _wrap180(camera_azimuth(eye, target) + side)
    return az, max(-90.0, min(90.0, up))


def camera_relative(eye, target, az, el):
    """Inverse: kit (az, el) at target -> (side, up) seen from the camera."""
    return _wrap180(az - camera_azimuth(eye, target)), float(el)


def light_position(target, az, el, dist):
    return vec.add(tuple(target), vec.scale(PL.dir_from_az_el(az, el), float(dist)))


def to_norm(px, py, W, H):
    """Kit pixel index coordinates -> (u, v) 0..1, origin top left."""
    return (float(px) + 0.5) / float(W), (float(py) + 0.5) / float(H)


def from_norm(u, v, W, H):
    """(u, v) 0..1 -> kit pixel index coordinates (rounded to int)."""
    return int(round(float(u) * float(W) - 0.5)), int(round(float(v) * float(H) - 0.5))


def norm_box(points, W, H):
    """Normalised bounding box (u0, v0, u1, v1) of pixel points (clamped to
    the image) or None."""
    pts = [p for p in points if p is not None]
    if not pts:
        return None
    us = [to_norm(x, y, W, H)[0] for x, y in pts]
    vs = [to_norm(x, y, W, H)[1] for x, y in pts]
    c = lambda t: max(0.0, min(1.0, t))
    return (round(c(min(us)), 4), round(c(min(vs)), 4), round(c(max(us)), 4), round(c(max(vs)), 4))
