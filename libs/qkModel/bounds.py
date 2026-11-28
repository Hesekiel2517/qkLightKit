# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Product centre from bounding boxes: the default pivot of new lights.

A box is (min, max) with min/max 3-tuples in world space. The Modo side
passes the boxes of the visible product meshes (no kit items, no hidden
meshes; the selection, if the user selected meshes). Here we only decide
which of them count:

    A sweep, cyclorama or room usually encloses everything else, is much
    larger than the rest, and the products stand in its lower part. Such
    a box is dropped when
      * it contains all other boxes (within 1 % of its diagonal: products
        often sink a little into the floor),
      * its diagonal is more than `ratio` times the diagonal of the union
        of the others, and
      * the others stay below its middle height (Modo: +Y up).
    A product body that contains its small parts keeps them: either the
    parts span the body (ratio small) or some reach above its middle
    (a cap, a lid). Not caught: one small part alone at the very bottom
    of a large body -- the pivot can be moved (plan 4.9).
    A table top is never dropped (the products stand on it, it does not
    contain them).
"""

import math

from qkCore import vec

DROP_RATIO = 3.0
CONTAIN_TOL = 0.01      # of the enclosing box's diagonal


def valid(box):
    """A usable box: 3D, finite, min <= max, not a single point (an empty
    mesh reports a box of zero size at its origin -- live 2026-11-03)."""
    try:
        mn, mx = box
        return (len(mn) == 3 and len(mx) == 3 and all(a <= b for a, b in zip(mn, mx))
                and all(math.isfinite(float(v)) for v in tuple(mn) + tuple(mx))
                and any(b > a for a, b in zip(mn, mx)))
    except (TypeError, ValueError):
        return False


def union(boxes):
    boxes = [b for b in boxes if valid(b)]
    if not boxes:
        return None
    mn = tuple(min(float(b[0][i]) for b in boxes) for i in range(3))
    mx = tuple(max(float(b[1][i]) for b in boxes) for i in range(3))
    return mn, mx


def centre(box):
    mn, mx = box
    return tuple((float(a) + float(b)) * 0.5 for a, b in zip(mn, mx))


def diagonal(box):
    mn, mx = box
    return vec.dist(tuple(float(v) for v in mn), tuple(float(v) for v in mx))


def contains(outer, inner, tol=1.0e-6):
    return all(outer[0][i] - tol <= inner[0][i] and inner[1][i] <= outer[1][i] + tol
               for i in range(3))


def product_boxes(boxes, ratio=DROP_RATIO):
    """The boxes that count for the product (see module doc)."""
    boxes = [b for b in boxes if valid(b)]
    if len(boxes) < 2:
        return boxes
    keep = list(boxes)
    changed = True
    while changed and len(keep) >= 2:
        changed = False
        big = max(keep, key=diagonal)
        rest = [b for b in keep if b is not big]
        u = union(rest)
        if u is None:
            break
        middle = 0.5 * (big[0][1] + big[1][1])
        # products often sink a little into the floor (live 2026-11-03: a
        # ring 0.6 mm below the sweep) -- allow 1 % of the big box
        tol = CONTAIN_TOL * diagonal(big)
        if (all(contains(big, b, tol) for b in rest)
                and diagonal(big) > ratio * max(diagonal(u), 1.0e-9)
                and u[1][1] < middle):
            keep = rest
            changed = True
    return keep


def product_centre(boxes, fallback=(0.0, 0.0, 0.0), ratio=DROP_RATIO):
    """Centre of the union of the product boxes, or `fallback`."""
    u = union(product_boxes(boxes, ratio))
    return centre(u) if u is not None else tuple(fallback)


def product_size(boxes, ratio=DROP_RATIO):
    """Diagonal of the product (0 when there are no boxes) -- the scale
    for default light distances."""
    u = union(product_boxes(boxes, ratio))
    return diagonal(u) if u is not None else 0.0


def object_box_at(boxes, P, tol=0.002):
    """0.44.4.5: the tightest product box that contains P (like object_size_at),
    or None."""
    P = tuple(float(v) for v in P)
    best = None
    for b in product_boxes(boxes):
        if not valid(b):
            continue
        if contains_point(b, P, tol):
            d = diagonal(b)
            if best is None or d < best[0]:
                best = (d, b)
    return best[1] if best else None


def contains_point(box, P, tol=0.002):
    return all(box[0][k] - tol <= float(P[k]) <= box[1][k] + tol for k in range(3))


def object_size_at(boxes, P, tol=0.002):
    """0.44.3.14: diagonal of the object at point P -- the tightest box that
    contains P (tolerance tol in world units; hits lie on the
    surface). Large enclosing boxes (cyclorama, room, see
    product_boxes) do not count. None if none fits."""
    P = tuple(float(v) for v in P)
    keep = product_boxes(boxes)
    best = None
    for b in keep:
        if not valid(b):
            continue
        if all(b[0][k] - tol <= P[k] <= b[1][k] + tol for k in range(3)):
            d = diagonal(b)
            if best is None or d < best:
                best = d
    return best

