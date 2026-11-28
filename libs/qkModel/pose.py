# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Where a light stands and where it aims: Placement <-> world pose.

A pose is the light card's centre and its axes in world space:
    pos           centre of the card
    x, y          card right / up
    z             card back; the light shines along -z ("forward")

Kit convention (qkCore.placement / qkCore.arealight):
    D(az, el) = (cos el sin az, sin el, cos el cos az)
is the direction from the aim point to the light. The orbit rig is
    rig locator at the pivot, rot.Y = az, rot.X = -el, order ZXY
      area light child at (0, 0, dist), rot.X = pitch, rot.Y = -yaw,
      rot.Z = roll, order ZXY
Order ZXY means R = Ry * Rx * Rz (Z applied first) -- this is what the
live check of the rig (2026-10-07: local +Z = D) implies; the child's
order has to be set by the builder (0.43.3, to be checked live).

Base frame of a light at D (no aim offset, no roll):
    Z = D,  X = (cos az, 0, -sin az),  Y = Z x X
Aim offset (feathering) turns the light in its own frame:
    forward = cos p cos y * (-Z) + cos p sin y * X + sin p * Y
i.e. positive yaw toward the light's right, positive pitch upward.
roll (the light's `rot`) turns the card about its own axis.

Switching modes keeps the pose: from_pose() computes the parameters of
the new mode that reproduce it exactly (position, direction and roll).
"""

import math

from qkCore import placement as PL
from qkCore import vec

from .light import MODES, Placement

EPS = 1.0e-9


class Pose(object):
    __slots__ = ("pos", "x", "y", "z")

    def __init__(self, pos, x, y, z):
        self.pos = tuple(float(v) for v in pos)
        self.x = tuple(float(v) for v in x)
        self.y = tuple(float(v) for v in y)
        self.z = tuple(float(v) for v in z)

    @property
    def forward(self):
        return vec.scale(self.z, -1.0)

    def matrix(self):
        """4x4 rows in qkCore.vec convention (p_world = p_local * M)."""
        return [list(self.x) + [0.0], list(self.y) + [0.0], list(self.z) + [0.0],
                list(self.pos) + [1.0]]

    def close_to(self, other, tol=1.0e-6):
        return all(vec.dist(a, b) <= tol for a, b in
                   ((self.pos, other.pos), (self.x, other.x), (self.y, other.y), (self.z, other.z)))

    def __repr__(self):
        return "Pose(pos=%s, fwd=%s)" % (_fmt(self.pos), _fmt(self.forward))


def _fmt(v):
    return "(%.4f, %.4f, %.4f)" % tuple(v)


# ---------------------------------------------------------------------------
# Rotations (column vectors, degrees)
# ---------------------------------------------------------------------------

def _rx(a, v):
    c, s = math.cos(math.radians(a)), math.sin(math.radians(a))
    return (v[0], v[1] * c - v[2] * s, v[1] * s + v[2] * c)


def _ry(a, v):
    c, s = math.cos(math.radians(a)), math.sin(math.radians(a))
    return (v[0] * c + v[2] * s, v[1], -v[0] * s + v[2] * c)


def _rz(a, v):
    c, s = math.cos(math.radians(a)), math.sin(math.radians(a))
    return (v[0] * c - v[1] * s, v[0] * s + v[1] * c, v[2])


def euler_zxy(rx, ry, rz, v):
    """Modo rotation order ZXY applied to a local vector: Ry * Rx * Rz."""
    return _ry(ry, _rx(rx, _rz(rz, v)))


def euler_zxy_from_axes(x, y, z):
    """Inverse of euler_zxy: (rx, ry, rz) in degrees of the rotation that
    maps the local axes onto the world axes x, y, z (Modo order ZXY,
    R = Ry * Rx * Rz). Used to set a locator to a pose (free mode)."""
    rx = math.degrees(math.asin(_clamp1(-z[1])))
    if math.cos(math.radians(rx)) > 1.0e-7:
        ry = math.degrees(math.atan2(z[0], z[2]))
    else:
        ry = 0.0
    xp = euler_zxy(rx, ry, 0.0, (1.0, 0.0, 0.0))
    yp = euler_zxy(rx, ry, 0.0, (0.0, 1.0, 0.0))
    rz = math.degrees(math.atan2(-vec.dot(y, xp), vec.dot(y, yp)))
    return rx, ry, rz


def _to_world(frame, v):
    X, Y, Z = frame
    return (v[0] * X[0] + v[1] * Y[0] + v[2] * Z[0],
            v[0] * X[1] + v[1] * Y[1] + v[2] * Z[1],
            v[0] * X[2] + v[1] * Y[2] + v[2] * Z[2])


def _to_local(frame, v):
    X, Y, Z = frame
    return (vec.dot(v, X), vec.dot(v, Y), vec.dot(v, Z))


def _clamp1(v):
    return max(-1.0, min(1.0, v))


def _wrap180(a):
    return ((a + 180.0) % 360.0) - 180.0


# ---------------------------------------------------------------------------
# Frames
# ---------------------------------------------------------------------------

def base_frame(az, el):
    """(X, Y, Z) of a light at direction D(az, el) from its aim point,
    aimed straight at it, without roll. Same as the rig locator's axes."""
    a = math.radians(az)
    Z = PL.dir_from_az_el(az, el)
    X = (math.cos(a), 0.0, -math.sin(a))
    Y = vec.cross(Z, X)
    return X, Y, Z


def local_rotation(yaw, pitch, roll):
    """Axes of the light card in its base frame (columns of
    Ry(-yaw) Rx(pitch) Rz(roll))."""
    return tuple(euler_zxy(pitch, -yaw, roll, e) for e in
                 ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)))


def child_rotation(yaw, pitch, roll):
    """Channels of the area light under the orbit rig (degrees):
    rot.X, rot.Y, rot.Z with rotation order ZXY."""
    return float(pitch), -float(yaw), float(roll)


def frame_with_offset(az, el, yaw, pitch, roll):
    base = base_frame(az, el)
    lx, ly, lz = local_rotation(yaw, pitch, roll)
    return _to_world(base, lx), _to_world(base, ly), _to_world(base, lz)


def forward_with_offset(az, el, yaw, pitch):
    """Unit direction the light shines in (from the light)."""
    X, Y, Z = base_frame(az, el)
    cy, sy = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    cp, sp = math.cos(math.radians(pitch)), math.sin(math.radians(pitch))
    return vec.norm(vec.add(vec.add(vec.scale(Z, -cp * cy), vec.scale(X, cp * sy)),
                            vec.scale(Y, sp)))


def offset_from_frame(base, x, y, z):
    """Inverse of frame_with_offset: (yaw, pitch, roll) that turn `base`
    into the axes x, y, z. Near pitch +-90 yaw is folded into roll."""
    lz = _to_local(base, z)              # = (-cp sy, -sp, cp cy)
    pitch = math.degrees(math.asin(_clamp1(-lz[1])))
    cp = math.cos(math.radians(pitch))
    if cp > 1.0e-7:
        yaw = math.degrees(math.atan2(-lz[0], lz[2]))
    else:
        yaw = 0.0
    lx2, ly2, _lz2 = local_rotation(yaw, pitch, 0.0)
    ly = _to_local(base, y)
    roll = math.degrees(math.atan2(-vec.dot(ly, lx2), vec.dot(ly, ly2)))
    return _wrap180(yaw), pitch, _wrap180(roll)


# ---------------------------------------------------------------------------
# Placement -> pose
# ---------------------------------------------------------------------------

def aim_point(pl):
    """Point the light is aimed at before the offset (orbit: pivot,
    target: target, free: `dist` along its back axis, reversed)."""
    if pl.mode == "orbit":
        return pl.pivot
    if pl.mode == "target":
        return pl.target
    return vec.sub(pl.pos, vec.scale(PL.dir_from_az_el(pl.az, pl.el), pl.dist))


def light_position(pl):
    if pl.mode == "orbit":
        return vec.add(pl.pivot, vec.scale(PL.dir_from_az_el(pl.az, pl.el), pl.dist))
    return pl.pos


def aim_az_el_dist(pl):
    """(az, el, dist) of the light seen from its aim point (target mode:
    live from pos and target; other modes: the stored values)."""
    if pl.mode != "target":
        return pl.az, pl.el, pl.dist
    d = vec.sub(pl.pos, pl.target)
    n = vec.length(d)
    if n < EPS:
        return pl.az, pl.el, pl.dist          # degenerate: keep the last direction
    az, el = PL.az_el_from_dir(d)
    return az, el, n


def resolve(pl, roll=0.0):
    """World pose of the light card for a placement and the light's roll."""
    az, el, _d = aim_az_el_dist(pl)
    if pl.mode == "free":
        x, y, z = frame_with_offset(az, el, 0.0, 0.0, roll)
    else:
        x, y, z = frame_with_offset(az, el, pl.aim_yaw, pl.aim_pitch, roll)
    return Pose(light_position(pl), x, y, z)


def card_distance(pl):
    """Distance the card size (degrees) is measured at: orbit and target
    the distance to the aim point, free the frozen reference."""
    return aim_az_el_dist(pl)[2]


# ---------------------------------------------------------------------------
# pose -> Placement (switching modes without a jump)
# ---------------------------------------------------------------------------

def from_pose(pose, mode, pivot=None, target=None, target_item=None, dist=None):
    """Placement in `mode` that reproduces `pose`; returns (placement, roll).

    orbit   pivot given -> az/el/dist from pivot to the light, the offset
            takes up the difference to the light's actual direction.
            pivot None -> the point `dist` in front of the light (offset 0).
    target  target given -> offset as for orbit; None -> the point `dist`
            in front of the light.
    free    pos and orientation as they are; dist = size reference."""
    if mode not in MODES:
        raise ValueError("unknown mode %r" % (mode,))
    ref = float(dist) if dist is not None else 1.0
    ref = max(ref, 0.01)
    fwd = pose.forward
    pl = Placement(mode=mode)
    if mode == "free":
        az, el = PL.az_el_from_dir(pose.z)
        base = base_frame(az, el)
        _y, _p, roll = offset_from_frame(base, pose.x, pose.y, pose.z)
        pl.set("pos", pose.pos)
        pl.set("az", az)
        pl.set("el", el)
        pl.set("dist", ref)
        pl.set("target", vec.add(pose.pos, vec.scale(fwd, ref)))
        return pl, roll
    aim = pivot if mode == "orbit" else target
    if aim is None:
        aim = vec.add(pose.pos, vec.scale(fwd, ref))
    d = vec.sub(pose.pos, aim)
    n = vec.length(d)
    if n < 1.0e-6:
        # light sits on its aim point: aim along its own forward axis
        az, el = PL.az_el_from_dir(pose.z)
        n = 0.01
    else:
        az, el = PL.az_el_from_dir(d)
    yaw, pitch, roll = offset_from_frame(base_frame(az, el), pose.x, pose.y, pose.z)
    pl.set("az", az)
    pl.set("el", el)
    pl.set("dist", n)
    pl.set("aim_yaw", yaw)
    pl.set("aim_pitch", pitch)
    if mode == "orbit":
        pl.set("pivot", aim)
        pl.set("pos", pose.pos)
        pl.set("target", aim)
    else:
        pl.set("pos", pose.pos)
        pl.set("target", aim)
        pl.set("target_item", target_item)
        pl.set("pivot", aim)
    return pl, roll


def convert(pl, roll, mode, pivot=None, target=None, target_item=None):
    """Switch a placement to another mode keeping the light where it is.
    Without pivot/target the light keeps aiming where it aims now."""
    pose = resolve(pl, roll)
    if pivot is None and target is None and pl.mode != "free":
        pivot = target = aim_point(pl)          # same aim point: the offset carries over
        if target_item is None:
            target_item = pl.target_item
    return from_pose(pose, mode, pivot=pivot, target=target, target_item=target_item,
                     dist=card_distance(pl))


def normalize(pl):
    """Make the stored derived values consistent with the mode's own
    values (orbit: pos/target from pivot+az/el/dist; target: az/el/dist
    from pos/target; free: target = aim point). Returns pl."""
    if pl.mode == "orbit":
        pl.pos = light_position(pl)
        pl.target = pl.pivot
    elif pl.mode == "target":
        az, el, d = aim_az_el_dist(pl)
        pl.set("az", az)
        pl.set("el", el)
        pl.set("dist", d)
        pl.pivot = pl.target
    else:
        pl.set("aim_yaw", 0.0)
        pl.set("aim_pitch", 0.0)
        pl.target = aim_point(pl)
    return pl


# ---------------------------------------------------------------------------
# Edits used by the tools (0.44): aim here, move the aim point, slide
# ---------------------------------------------------------------------------

def aim_at(pl, roll, point):
    """'Aim here': the light stays where it is and now aims straight at
    point (offset 0). orbit: point becomes the pivot; target: the target;
    free: only the orientation changes. Returns (placement, roll); roll is
    kept as the card's turn about its axis."""
    pos = light_position(pl)
    d = vec.sub(pos, point)
    if vec.length(d) < 1.0e-6:
        return pl.copy(), roll
    az, el = PL.az_el_from_dir(d)
    out = pl.copy()
    out.set("az", az)
    out.set("el", el)
    out.set("dist", vec.length(d))
    out.set("aim_yaw", 0.0)
    out.set("aim_pitch", 0.0)
    if pl.mode == "orbit":
        out.set("pivot", point)
    elif pl.mode == "target":
        out.set("target", point)
        out.set("target_item", None)
    out.set("pos", pos)
    return normalize(out), roll


def move_aim(pl, point):
    """Move the pivot / target; orbit lights move along (same az/el/dist),
    target lights stay and turn, free lights are unchanged."""
    out = pl.copy()
    if pl.mode == "orbit":
        out.set("pivot", point)
    elif pl.mode == "target":
        out.set("target", point)
        out.set("target_item", None)
    return normalize(out)


def slide(pl, roll, delta):
    """Move the light by `delta` (world) keeping its orientation: the
    pivot / target moves with it, so the offset stays as it is."""
    out = pl.copy()
    if pl.mode == "orbit":
        out.set("pivot", vec.add(pl.pivot, delta))
    elif pl.mode == "target":
        out.set("pos", vec.add(pl.pos, delta))
        out.set("target", vec.add(pl.target, delta))
        out.set("target_item", None)
    else:
        out.set("pos", vec.add(pl.pos, delta))
    return normalize(out), roll


def slide_screen(pl, roll, view_dir, dx, dy, up=(0.0, 1.0, 0.0)):
    """Slide across the view: dx/dy in metres along the screen's right
    and up (view_dir = camera forward)."""
    f = vec.norm(view_dir)
    right = vec.norm(vec.cross(f, up), (1.0, 0.0, 0.0))
    up2 = vec.cross(right, f)
    return slide(pl, roll, vec.add(vec.scale(right, dx), vec.scale(up2, dy)))
