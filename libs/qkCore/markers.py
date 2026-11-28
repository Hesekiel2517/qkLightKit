# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Card frame of a light -- pure maths, no Modo (unit tested).

Light axis D = (cos el sin az, sin el, cos el cos az); local X = (cos az,
0, -sin az), local Y = D x X ... more precisely Ry(az) Rx(-el) applied to
(1,0,0) / (0,1,0); rotation (degrees) turns X towards Y. Card coordinates for
the spot: x along X, y along Y, edge = 1 (matches the light map and the
reflection of a front light).

(The marker system this module came from no longer exists.)
"""

import math

from . import placement as PL
from . import vec


def frame(az, el, rot=0.0):
    """(D, X, Y) of the light -- X/Y including rotation (degrees)."""
    a, e = math.radians(az), math.radians(el)
    D = PL.dir_from_az_el(az, el)
    X = (math.cos(a), 0.0, -math.sin(a))
    Y = (-math.sin(e) * math.sin(a), math.cos(e), -math.sin(e) * math.cos(a))
    if rot:
        r = math.radians(rot)
        cr, sr = math.cos(r), math.sin(r)
        X, Y = (vec.add(vec.scale(X, cr), vec.scale(Y, sr)),
                vec.add(vec.scale(Y, cr), vec.scale(X, -sr)))
    return D, X, Y
