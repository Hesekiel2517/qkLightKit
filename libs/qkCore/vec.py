# Copied unchanged from qkCamera Kit 1.3.0 (libs/cameraKit/vec.py), MIT.
# Shared basis for qkCore; the Camera Kit migrates to qkCore in a later step.
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkCamera Kit
"""Vector and 4x4 matrix helpers.

Pure Python, no Modo imports -- testable with pytest outside of Modo.

Matrix convention (verified against modo/mathutils.py and lx.object.Matrix.Get4()):

    m[row][col], row vectors:

        m[0][0:3]  local X axis (right)
        m[1][0:3]  local Y axis (up)
        m[2][0:3]  local Z axis
        m[3][0:3]  translation

    p_world = p_local * M

A Modo camera looks down its local -Z, so forward = -normalize(m[2][0:3]).
"""

import math

EPS = 1.0e-12


# ---------------------------------------------------------------------------
# Vectors (plain 3-tuples)
# ---------------------------------------------------------------------------

def add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def scale(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


def length(a):
    return math.sqrt(dot(a, a))


def dist(a, b):
    return length(sub(a, b))


def norm(a, fallback=(0.0, 0.0, 1.0)):
    """Normalize; return `fallback` for degenerate input instead of raising."""
    n = length(a)
    if n < EPS:
        return fallback
    return (a[0] / n, a[1] / n, a[2] / n)


def lerp(a, b, t):
    return (a[0] + (b[0] - a[0]) * t,
            a[1] + (b[1] - a[1]) * t,
            a[2] + (b[2] - a[2]) * t)


def orthogonalize(v, axis):
    """Component of v perpendicular to unit vector `axis`."""
    d = dot(v, axis)
    return (v[0] - d * axis[0], v[1] - d * axis[1], v[2] - d * axis[2])


def any_perpendicular(axis):
    """Some unit vector perpendicular to `axis`. Never degenerate."""
    ref = (1.0, 0.0, 0.0) if abs(axis[0]) < 0.9 else (0.0, 1.0, 0.0)
    return norm(cross(ref, axis))


# ---------------------------------------------------------------------------
# 4x4 matrices (list of 4 rows of 4 floats)
# ---------------------------------------------------------------------------

def identity():
    return [[1.0, 0.0, 0.0, 0.0],
            [0.0, 1.0, 0.0, 0.0],
            [0.0, 0.0, 1.0, 0.0],
            [0.0, 0.0, 0.0, 1.0]]


def to_rows(m):
    """Coerce whatever Get4() returned (tuple of tuples) into a list of lists."""
    return [list(row) for row in m]


def position(m):
    return (m[3][0], m[3][1], m[3][2])


def axis_x(m):
    return (m[0][0], m[0][1], m[0][2])


def axis_y(m):
    return (m[1][0], m[1][1], m[1][2])


def axis_z(m):
    return (m[2][0], m[2][1], m[2][2])


def camera_frame(m):
    """(right, up, forward) of a Modo camera/locator matrix, normalized.

    forward is the viewing direction, i.e. -Z.
    """
    return (norm(axis_x(m), (1.0, 0.0, 0.0)),
            norm(axis_y(m), (0.0, 1.0, 0.0)),
            norm(scale(axis_z(m), -1.0), (0.0, 0.0, -1.0)))


def from_frame(right, up, forward, pos=(0.0, 0.0, 0.0)):
    """Build a world matrix from an orthonormal frame.

    Inverse of camera_frame(): the Z row is -forward.
    """
    return [[right[0], right[1], right[2], 0.0],
            [up[0], up[1], up[2], 0.0],
            [-forward[0], -forward[1], -forward[2], 0.0],
            [pos[0], pos[1], pos[2], 1.0]]


def from_position(pos):
    m = identity()
    m[3][0] = pos[0]
    m[3][1] = pos[1]
    m[3][2] = pos[2]
    return m


def mul(a, b):
    """a * b in row-vector convention: applying the result applies a first."""
    out = [[0.0] * 4 for _ in range(4)]
    for i in range(4):
        ai = a[i]
        for j in range(4):
            out[i][j] = (ai[0] * b[0][j] + ai[1] * b[1][j] +
                         ai[2] * b[2][j] + ai[3] * b[3][j])
    return out


def xform_point(m, p):
    """p * M, with the translation row applied."""
    x, y, z = p
    return (x * m[0][0] + y * m[1][0] + z * m[2][0] + m[3][0],
            x * m[0][1] + y * m[1][1] + z * m[2][1] + m[3][1],
            x * m[0][2] + y * m[1][2] + z * m[2][2] + m[3][2])


def xform_dir(m, v):
    """Direction through the 3x3 part only (no translation). Not normalized."""
    x, y, z = v
    return (x * m[0][0] + y * m[1][0] + z * m[2][0],
            x * m[0][1] + y * m[1][1] + z * m[2][1],
            x * m[0][2] + y * m[1][2] + z * m[2][2])


def det3(m):
    """Determinant of the 3x3 part.

    +1 for a rotation, -1 for a reflection. Worth asserting anywhere a frame
    is built by hand: a reflected frame looks fine until it meets a
    quaternion, and then silently becomes a different rotation.
    """
    return (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
            - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
            + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))


def slerp_dir(a, b, t, fallback=None):
    """Spherical interpolation between two unit directions."""
    a = norm(a)
    b = norm(b)
    d = max(-1.0, min(1.0, dot(a, b)))
    if d > 0.9995:
        return norm(lerp(a, b, t), a)
    if d < -0.9995:
        # Antipodal: the path is undefined, so rotate through any
        # perpendicular rather than returning a zero vector.
        axis = any_perpendicular(a) if fallback is None else norm(fallback)
        mid = norm(cross(axis, a), axis)
        return slerp_dir(a, mid, 2.0 * t) if t < 0.5 else slerp_dir(mid, b, 2.0 * t - 1.0)
    th = math.acos(d)
    s = math.sin(th)
    wa = math.sin((1.0 - t) * th) / s
    wb = math.sin(t * th) / s
    return norm(add(scale(a, wa), scale(b, wb)), a)


def invert(m):
    """Gauss-Jordan inverse with partial pivoting. Raises on singular input."""
    n = 4
    aug = [list(m[i]) + [1.0 if i == j else 0.0 for j in range(n)]
           for i in range(n)]
    for col in range(n):
        piv = col
        for r in range(col + 1, n):
            if abs(aug[r][col]) > abs(aug[piv][col]):
                piv = r
        if abs(aug[piv][col]) < 1.0e-12:
            raise ValueError("singular matrix")
        if piv != col:
            aug[col], aug[piv] = aug[piv], aug[col]
        pv = aug[col][col]
        aug[col] = [v / pv for v in aug[col]]
        for r in range(n):
            if r == col:
                continue
            f = aug[r][col]
            if f != 0.0:
                aug[r] = [aug[r][k] - f * aug[col][k] for k in range(2 * n)]
    return [row[n:] for row in aug]
