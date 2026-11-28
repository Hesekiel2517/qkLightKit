# Copied unchanged from qkCamera Kit 1.3.0 (libs/cameraKit/quat.py), MIT.
# Shared basis for qkCore; the Camera Kit migrates to qkCore in a later step.
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkCamera Kit
"""Quaternions.

A quaternion is a 4-tuple (w, x, y, z). Everything here assumes unit
quaternions unless noted. Matrix conversions use the same row-vector
convention as vec.py.
"""

import math

from . import vec

EPS = 1.0e-12
IDENTITY = (1.0, 0.0, 0.0, 0.0)


def qdot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3]


def qnorm(q):
    n = math.sqrt(qdot(q, q))
    if n < EPS:
        return IDENTITY
    return (q[0] / n, q[1] / n, q[2] / n, q[3] / n)


def conj(q):
    return (q[0], -q[1], -q[2], -q[3])


def neg(q):
    return (-q[0], -q[1], -q[2], -q[3])


def mul(q1, q2):
    """q1 * q2 -- rotate by q2 first, then by q1."""
    w1, x1, y1, z1 = q1
    w2, x2, y2, z2 = q2
    return (w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2,
            w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
            w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
            w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2)


def from_axis_angle(axis, angle):
    a = vec.norm(axis, (0.0, 1.0, 0.0))
    h = angle * 0.5
    s = math.sin(h)
    return (math.cos(h), a[0] * s, a[1] * s, a[2] * s)


def to_axis_angle(q):
    q = qnorm(q)
    w = max(-1.0, min(1.0, q[0]))
    angle = 2.0 * math.acos(w)
    s = math.sqrt(max(0.0, 1.0 - w * w))
    if s < 1.0e-8:
        return ((0.0, 1.0, 0.0), 0.0)
    return ((q[1] / s, q[2] / s, q[3] / s), angle)


def rotate(q, v):
    """Rotate a vector by q."""
    w, x, y, z = q
    # t = 2 * (qv x v); v' = v + w*t + qv x t
    tx = 2.0 * (y * v[2] - z * v[1])
    ty = 2.0 * (z * v[0] - x * v[2])
    tz = 2.0 * (x * v[1] - y * v[0])
    return (v[0] + w * tx + (y * tz - z * ty),
            v[1] + w * ty + (z * tx - x * tz),
            v[2] + w * tz + (x * ty - y * tx))


# ---------------------------------------------------------------------------
# Matrix conversion (row-vector convention, see vec.py)
# ---------------------------------------------------------------------------

def to_matrix(q, pos=(0.0, 0.0, 0.0)):
    w, x, y, z = qnorm(q)
    xx, yy, zz = x * x, y * y, z * z
    xy, xz, yz = x * y, x * z, y * z
    wx, wy, wz = w * x, w * y, w * z
    return [[1.0 - 2.0 * (yy + zz), 2.0 * (xy + wz), 2.0 * (xz - wy), 0.0],
            [2.0 * (xy - wz), 1.0 - 2.0 * (xx + zz), 2.0 * (yz + wx), 0.0],
            [2.0 * (xz + wy), 2.0 * (yz - wx), 1.0 - 2.0 * (xx + yy), 0.0],
            [pos[0], pos[1], pos[2], 1.0]]


def from_matrix(m):
    """Shepperd's method; input may carry scale, the axes are normalized first."""
    r0 = vec.norm(vec.axis_x(m), (1.0, 0.0, 0.0))
    r1 = vec.norm(vec.axis_y(m), (0.0, 1.0, 0.0))
    r2 = vec.norm(vec.axis_z(m), (0.0, 0.0, 1.0))
    m00, m01, m02 = r0
    m10, m11, m12 = r1
    m20, m21, m22 = r2

    tr = m00 + m11 + m22
    if tr > 0.0:
        s = 2.0 * math.sqrt(tr + 1.0)
        w = 0.25 * s
        x = (m12 - m21) / s
        y = (m20 - m02) / s
        z = (m01 - m10) / s
    elif m00 > m11 and m00 > m22:
        s = 2.0 * math.sqrt(1.0 + m00 - m11 - m22)
        w = (m12 - m21) / s
        x = 0.25 * s
        y = (m01 + m10) / s
        z = (m02 + m20) / s
    elif m11 > m22:
        s = 2.0 * math.sqrt(1.0 + m11 - m00 - m22)
        w = (m20 - m02) / s
        x = (m01 + m10) / s
        y = 0.25 * s
        z = (m12 + m21) / s
    else:
        s = 2.0 * math.sqrt(1.0 + m22 - m00 - m11)
        w = (m01 - m10) / s
        x = (m02 + m20) / s
        y = (m12 + m21) / s
        z = 0.25 * s
    return qnorm((w, x, y, z))


# ---------------------------------------------------------------------------
# Interpolation
# ---------------------------------------------------------------------------

def align(q, ref):
    """Flip q's sign if that is the shorter way round from ref."""
    return neg(q) if qdot(q, ref) < 0.0 else q


def align_chain(qs):
    """Make a list of quaternions sign-consistent, each with its predecessor."""
    if not qs:
        return []
    out = [qnorm(qs[0])]
    for q in qs[1:]:
        out.append(align(qnorm(q), out[-1]))
    return out


def slerp(q0, q1, t):
    q0 = qnorm(q0)
    q1 = align(qnorm(q1), q0)
    d = max(-1.0, min(1.0, qdot(q0, q1)))
    if d > 0.9995:
        return qnorm((q0[0] + t * (q1[0] - q0[0]),
                      q0[1] + t * (q1[1] - q0[1]),
                      q0[2] + t * (q1[2] - q0[2]),
                      q0[3] + t * (q1[3] - q0[3])))
    th = math.acos(d)
    s = math.sin(th)
    a = math.sin((1.0 - t) * th) / s
    b = math.sin(t * th) / s
    return (a * q0[0] + b * q1[0], a * q0[1] + b * q1[1],
            a * q0[2] + b * q1[2], a * q0[3] + b * q1[3])


def log(q):
    """Logarithm of a unit quaternion -> pure quaternion (0, v)."""
    q = qnorm(q)
    w = max(-1.0, min(1.0, q[0]))
    v = (q[1], q[2], q[3])
    n = vec.length(v)
    if n < 1.0e-9:
        return (0.0, 0.0, 0.0, 0.0)
    th = math.atan2(n, w)
    f = th / n
    return (0.0, v[0] * f, v[1] * f, v[2] * f)


def exp(q):
    """Exponential of a pure quaternion (0, v) -> unit quaternion."""
    v = (q[1], q[2], q[3])
    th = vec.length(v)
    if th < 1.0e-9:
        return IDENTITY
    s = math.sin(th) / th
    return (math.cos(th), v[0] * s, v[1] * s, v[2] * s)


def _qadd(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2], a[3] + b[3])


def _qscale(a, s):
    return (a[0] * s, a[1] * s, a[2] * s, a[3] * s)


def squad_tangent(q_prev, q, q_next):
    """Inner control quaternion s_i for squad."""
    qi = conj(q)
    a = log(mul(qi, q_next))
    b = log(mul(qi, q_prev))
    e = _qscale(_qadd(a, b), -0.25)
    return mul(q, exp(e))


def squad(q0, q1, s0, s1, t):
    """Spherical cubic interpolation between q0 and q1."""
    a = slerp(q0, q1, t)
    b = slerp(s0, s1, t)
    return slerp(a, b, 2.0 * t * (1.0 - t))


def squad_sequence(qs, i, t):
    """Squad on a sign-aligned list, segment i -> i+1, local parameter t.

    End segments fall back to their own endpoint as tangent, which makes the
    curve pass through the ends without overshoot.
    """
    n = len(qs)
    if n == 0:
        return IDENTITY
    if n == 1:
        return qs[0]
    i = max(0, min(n - 2, i))
    q_prev = qs[i - 1] if i > 0 else qs[i]
    q_next2 = qs[i + 2] if i + 2 < n else qs[i + 1]
    s0 = squad_tangent(q_prev, qs[i], qs[i + 1])
    s1 = squad_tangent(qs[i], qs[i + 1], q_next2)
    return squad(qs[i], qs[i + 1], s0, s1, t)


def weighted_mean(qs, weights, ref=None):
    """Linear mean of near-by rotations, renormalized.

    Valid for small angular spread, which is what time-window smoothing
    produces. Signs are aligned against `ref` (default: middle sample).
    """
    if not qs:
        return IDENTITY
    if ref is None:
        ref = qs[len(qs) // 2]
    acc = (0.0, 0.0, 0.0, 0.0)
    wsum = 0.0
    for q, w in zip(qs, weights):
        acc = _qadd(acc, _qscale(align(qnorm(q), ref), w))
        wsum += w
    if wsum < EPS:
        return qnorm(ref)
    return qnorm(acc)
