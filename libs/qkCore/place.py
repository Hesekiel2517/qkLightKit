# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Place with methods (0.44, Plan 4.5 / Comparison 3.1) -- pure maths.

A click point in the image gives P (world), N (normal, facing the camera) and V
(view direction eye -> P, unit vector). Each method returns the direction D
from the pivot to the light, and the pivot:

* reflect    -- the light appears exactly at P in the reflection:
                D = V - 2 (V.N) N, pivot P
* illuminate -- the light stands perpendicular above P: D = N, pivot P
* edge       -- edge/back light: behind the model, grazing onto P:
                N laid into the image plane and tilted back by `back`
                degrees, pivot P
* shadow     -- the product's shadow lands at P: D = norm(O - P),
                pivot O (product centre)

Plus Mirror (mirror the direction at the vertical image plane) and Slide
(move across the view direction). No Modo.
"""

import math

from . import vec

METHODS = ("reflect", "illuminate", "edge", "shadow")
EDGE_BACK = 35.0          # degrees behind the silhouette plane


def reflect_dir(V, N):
    """Reflection direction (from P outward) for view direction V (eye -> P)."""
    V, N = vec.norm(V), vec.norm(N)
    return vec.norm(vec.sub(V, vec.scale(N, 2.0 * vec.dot(V, N))))


def _perp(a, up=(0.0, 1.0, 0.0)):
    """A unit vector perpendicular to a."""
    p = vec.cross(up, a)
    if vec.length(p) < 1e-6:
        p = vec.cross((1.0, 0.0, 0.0), a)
    return vec.norm(p)


def edge_dir(V, N, back=EDGE_BACK):
    """Edge: direction grazing onto P, `back` degrees behind the plane through P
    perpendicular to the view direction. If N faces the camera (centre of the face),
    the edge takes the image-up direction."""
    V, N = vec.norm(V), vec.norm(N)
    tc = vec.scale(V, -1.0)                                 # towards the camera
    side = vec.sub(N, vec.scale(tc, vec.dot(N, tc)))
    if vec.length(side) < 1e-3:
        side = vec.sub((0.0, 1.0, 0.0), vec.scale(tc, tc[1]))
        if vec.length(side) < 1e-6:
            side = _perp(tc)
    side = vec.norm(side)
    a = math.radians(float(back))
    return vec.norm(vec.add(vec.scale(side, math.cos(a)), vec.scale(V, math.sin(a))))


def shadow_dir(P, O):
    """Shadow of point O (product centre) falls on P: light on the
    extension P -> O."""
    d = vec.sub(O, P)
    if vec.length(d) < 1e-9:
        raise ValueError("The point is the product centre -- no shadow direction.")
    return vec.norm(d)


def method_dir(method, P, N, V, centre=None, back=EDGE_BACK):
    """(D, pivot) for a method."""
    m = str(method).lower()
    if m == "reflect":
        return reflect_dir(V, N), tuple(P)
    if m == "illuminate":
        return vec.norm(N), tuple(P)
    if m == "edge":
        return edge_dir(V, N, back), tuple(P)
    if m == "shadow":
        if centre is None:
            raise ValueError("Shadow needs the product centre.")
        return shadow_dir(P, centre), tuple(centre)
    raise ValueError("Method is one of %s, got %r." % (", ".join(METHODS), method))


def mirror_dir(D, axis):
    """Mirror D at the plane with normal axis (axis = camera right:
    swaps left/right in the image)."""
    a = vec.norm(axis)
    return vec.norm(vec.sub(D, vec.scale(a, 2.0 * vec.dot(D, a))))


def mirror_point(p, origin, axis):
    """Mirror point p at the plane through origin with normal axis."""
    a = vec.norm(axis)
    d = vec.dot(vec.sub(p, origin), a)
    return vec.sub(p, vec.scale(a, 2.0 * d))


def frame_from_dir(D, up=(0.0, 1.0, 0.0)):
    """Axes (x, y, z) of a light that stands at P in direction D and
    shines back onto P (Modo: light along -z, so z = D)."""
    z = vec.norm(D)
    x = vec.cross(up, z)
    if vec.length(x) < 1e-6:
        x = vec.cross((0.0, 0.0, -1.0), z)
    x = vec.norm(x)
    y = vec.cross(z, x)
    return x, y, z


def slide_delta(right, up, depth, tan_half_h, aspect, du, dv):
    """World offset for a shift (du, dv) in image units
    (0..1 across image width/height, v downward) at depth `depth`.
    tan_half_h = tan(half horizontal field of view), aspect = width/height."""
    w = 2.0 * float(depth) * float(tan_half_h)
    h = w / max(float(aspect), 1e-9)
    return vec.add(vec.scale(vec.norm(right), float(du) * w), vec.scale(vec.norm(up), -float(dv) * h))


def slide_around(piv, pos, delta):
    """0.44.3.14 (Leonard: "yes" -- Slide keeps the pivot on the object):
    move the light at pos across by delta, but stay on the sphere around the
    pivot piv (same distance, keeps aiming at piv).
    Returns (D, dist): direction from pivot to light, and distance."""
    dist = vec.length(vec.sub(pos, piv))
    q = vec.sub(vec.add(pos, delta), piv)
    if dist < 1e-9 or vec.length(q) < 1e-9:
        raise ValueError("The light would land on its pivot.")
    return vec.norm(q), dist


def energy_factor(old_wh, new_wh):
    """Factor for the intensity so the power (radiance x area) stays
    the same when the card grows from old_wh to new_wh."""
    a0 = max(float(old_wh[0]) * float(old_wh[1]), 1e-12)
    a1 = max(float(new_wh[0]) * float(new_wh[1]), 1e-12)
    return a0 / a1


# ---------------------------------------------------------------------------
# 0.44.1.2 Gradient in the reflection (drag from A to B on the product)
# ---------------------------------------------------------------------------
# The card reaches from just before A to a bit past B (asymmetric: the
# pivot moves sideways in the card plane for this, axis and distance
# stay). The lamp sits before A and fades to ~10 % by B -- values
# fitted to 1 -> 0.06 + 0.94 (1 - t)^1.3 (live 2026-11-03: the
# scrim formula of 0.40.7 gave only 1 -> 0.67 on a card filling A..B).
GRAD_EVEN_M = 0.04         # 0.44.3.10 "Even": even reflection, card just slightly beyond A..B
GRAD_EVEN_HDR_AB = 0.9     # Even as HDR light: A/B almost at the edge (else 0.6 -- reflection much longer)
GRAD_M_START = 0.05        # card starts 5 % of the stretch before A
GRAD_M_END = 0.20          # and ends 20 % past B
GRAD_ASPECT = 3.0          # without side points: across one third of the length
GRAD_MIN_DEG = 3.0         # smallest card height (degrees, from the pivot)
GRAD_MAX_DEG = 90.0        # like slSize
GRAD_MAX_STRETCH = 10.0    # like slStretch
GRAD_LAMP = {"off": 0.3125, "size": 0.477, "soft": 1.5, "tilt": 20.0}   # up to 0.44.1: tilted spot
GRAD_LINEAR = {"size": 0.40, "soft": 1.875}   # 0.44.2: linear lamp, 50 % at 0.4 L, 10 % at 0.75 L, ~2 % at b


def ray_on_plane(P, R, K, D):
    """Hit of the ray P + t R (t > 0) on the plane through K with normal
    D, or None (misses or runs away from it)."""
    den = vec.dot(R, D)
    if den < 0.05:
        return None
    t = vec.dot(vec.sub(K, P), D) / den
    if t <= 1e-9:
        return None
    return vec.add(P, vec.scale(R, t))


def edge_reaim(piv, D, X, Y, dist, hw, hh, axis, fixed, t):
    """0.44.3.13 (Leonard: "the centre ... should be on the object where
    the light was created"): one-sided size handle, without moving the pivot.
    The edge `fixed` (card coordinate -1/+1) stays, the
    other moves to `t` -- both seen from the pivot in exactly
    the same direction as before; the light rotates around the
    pivot for this (like the Dome View), the distance stays.
    axis "W" = card X, "V" = card Y. Returns D, X (new card axis), hw, hh."""
    piv = tuple(float(v) for v in piv)
    C = vec.add(piv, vec.scale(D, dist))
    ax, half = (X, hw) if axis == "W" else (Y, hh)
    E = vec.add(C, vec.scale(ax, float(fixed) * half))
    T = vec.add(C, vec.scale(ax, float(t) * half))
    re, rt = vec.norm(vec.sub(E, piv)), vec.norm(vec.sub(T, piv))
    D2 = vec.norm(vec.add(re, rt))
    K = vec.add(piv, vec.scale(D2, dist))
    E2, T2 = ray_on_plane(piv, re, K, D2), ray_on_plane(piv, rt, K, D2)
    if E2 is None or T2 is None:
        raise ValueError("That edge would turn the light away from its pivot.")
    span = 0.5 * vec.length(vec.sub(T2, E2))
    X2 = vec.sub(X, vec.scale(D2, vec.dot(X, D2)))
    X2 = vec.norm(X2) if vec.length(X2) > 1e-9 else X
    return {"D": D2, "X": X2, "hw": span if axis == "W" else hw, "hh": span if axis == "V" else hh,
            "E": E2, "T": T2}


def corner_reaim(piv, D, X, Y, dist, hw, hh, fixed, t, min_half=0.02):
    """0.44.4.7 (Leonard: "dragging larger moves both sides,
    but I only want one"): corner handle like edge_reaim, but for both
    axes at once. The corner `fixed` (card coordinates, e.g. (-1, -1))
    stays exactly in its direction as seen from the pivot, the opposite one
    then lies in the direction of card point `t`. The new card stands
    perpendicular to the bisector of the two directions (then both
    corners lie equally far forward, the diagonal is perpendicular to D); the
    card's rotation stays as close as possible to the old one. Returns D, X, Y, hw,
    hh, E, T. min_half: smallest half edge (fraction of the old), in case the corner
    is dragged past the fixed one."""
    piv = tuple(float(v) for v in piv)
    C = vec.add(piv, vec.scale(D, dist))

    def pt(uv):
        return vec.add(C, vec.add(vec.scale(X, float(uv[0]) * hw), vec.scale(Y, float(uv[1]) * hh)))

    re, rt = vec.norm(vec.sub(pt(fixed), piv)), vec.norm(vec.sub(pt(t), piv))
    s = vec.add(re, rt)
    if vec.length(s) < 1e-9:
        raise ValueError("That corner would turn the light away from its pivot.")
    D2 = vec.norm(s)
    K = vec.add(piv, vec.scale(D2, dist))
    E2, T2 = ray_on_plane(piv, re, K, D2), ray_on_plane(piv, rt, K, D2)
    if E2 is None or T2 is None:
        raise ValueError("That corner would turn the light away from its pivot.")
    X2 = vec.sub(X, vec.scale(D2, vec.dot(X, D2)))
    X2 = vec.norm(X2) if vec.length(X2) > 1e-9 else X
    Y2 = vec.sub(vec.sub(Y, vec.scale(D2, vec.dot(Y, D2))), vec.scale(X2, vec.dot(Y, X2)))
    Y2 = vec.norm(Y2) if vec.length(Y2) > 1e-9 else vec.norm(vec.cross(D2, X2))
    g = vec.scale(vec.sub(T2, E2), 0.5)
    fu = -1.0 if float(fixed[0]) < 0 else 1.0
    fv = -1.0 if float(fixed[1]) < 0 else 1.0
    hw2 = max(-fu * vec.dot(g, X2), min_half * hw)
    hh2 = max(-fv * vec.dot(g, Y2), min_half * hh)
    return {"D": D2, "X": X2, "Y": Y2, "hw": hw2, "hh": hh2, "E": E2, "T": T2}


def card_rotation(az, el, X):
    """Rotation (degrees) of the card so its X axis points in direction X
    (convention qkCore.markers.frame)."""
    from . import markers as MK
    _D, X0, Y0 = MK.frame(az, el, 0.0)
    return math.degrees(math.atan2(vec.dot(X, Y0), vec.dot(X, X0)))


def gradient_setup(PA, RA, PB, RB, dist, side=(), m_start=GRAD_M_START, m_end=GRAD_M_END,
                   aspect=GRAD_ASPECT, min_deg=GRAD_MIN_DEG, across=()):
    """Light whose reflection reaches from A to B. PA/PB points on the
    product, RA/RB their reflection directions, dist distance of the light from the
    pivot. side: further (P, R) beside A/B -- define the width
    of the strip (equal on both sides). across (0.44.3.2, second line):
    (P, R) of the ends of a line drawn across -- the card reaches across exactly
    from one side to the other (also one-sided), plus GRAD_ACROSS_MARGIN.
    Returns dict pivot, D (pivot -> light), dist, az, el, rot (deg), size
    (deg), stretch, a/b (card points, edge = 1), clamped, need (deg: the
    size needed across without limit).

    0.44.3.11 (Leonard's hand test: "a drawn gradient was far away from the
    product"): the pivot lies at the middle of the stretch A..B.
    Up to 0.44.3.10 the kit shifted the card sideways (margins, second line)
    and the pivot with it -- up to ~20 cm beside the product; a distance
    then scaled around a point in the air. Now the card aims from the
    middle at its own centre (a few passes, the card tilts
    a few degrees against the bisector); `dist` in the result is the
    distance pivot -> card centre."""
    dist = float(dist)
    if dist <= 0.0:
        raise ValueError("The light needs a distance > 0.")
    RA, RB = vec.norm(RA), vec.norm(RB)
    s = vec.add(RA, RB)
    if vec.length(s) < 0.2:
        raise ValueError("The two points reflect in opposite directions -- drag a shorter stretch.")
    D = vec.norm(s)
    piv0 = vec.scale(vec.add(PA, PB), 0.5)
    best, best_off = None, None
    for it in range(GRAD_PIVOT_ITER):
        try:
            G = _gradient_card(PA, RA, PB, RB, piv0, D, dist, side, m_start, m_end, aspect, min_deg, across)
        except ValueError:
            if best is None:
                raise
            break                                     # keep the best pass
        off = vec.length(G["shift"])
        if best is None or off < best_off:
            best, best_off = G, off
        if off <= GRAD_PIVOT_TOL * dist:
            break
        # 0.44.4.5: damped and with fixed distance -- before, dist = |card centre -
        # pivot| and full steps; with wide gradients on curved surfaces this
        # ran away (distance 1.35 -> 4.75 m, the rest landed in the pivot)
        K = vec.add(vec.add(piv0, vec.scale(D, dist)), vec.scale(G["shift"], GRAD_PIVOT_DAMP))
        D = vec.norm(vec.sub(K, piv0))
    G = best
    rest = G.pop("shift")
    if vec.length(rest) <= GRAD_PIVOT_MAX * G["dist"]:
        G["pivot"] = vec.add(piv0, rest)              # rest (mostly < GRAD_PIVOT_TOL * dist)
        return G
    # 0.44.4.5 (Leonard: "The target is still not on the object on which
    # I drew the gradient"): if it does not converge, the
    # pivot stays at the middle of A..B and the card grows by the rest,
    # so it still carries the reflection of A and B.
    from . import markers as MK
    _D, X, Y = MK.frame(G["az"], G["el"], G["rot"])
    cx, cy = vec.dot(rest, X), vec.dot(rest, Y)
    d = G["dist"]
    hh = d * math.tan(math.radians(G["size"]) * 0.5)
    hw = hh * G["stretch"]
    hmax = d * math.tan(math.radians(GRAD_MAX_DEG) * 0.5)
    hh1 = min(hh + abs(cy), hmax)
    hw1 = min(hw + abs(cx), hh1 * GRAD_MAX_STRETCH)
    ax, ay = G["a"]
    bx, by = G["b"]
    G.update({"pivot": piv0, "size": 2.0 * math.degrees(math.atan(hh1 / d)), "stretch": hw1 / hh1,
              "a": ((ax * hw + cx) / hw1, (ay * hh + cy) / hh1), "b": ((bx * hw + cx) / hw1, (by * hh + cy) / hh1),
              "clamped": bool(G["clamped"] or hh1 < hh + abs(cy) - 1e-12)})
    return G


GRAD_PIVOT_ITER = 12       # 0.44.3.11: passes until the card centre lies on the axis (0.44.4.5: damped, 12)
GRAD_PIVOT_TOL = 0.002     # remaining offset (fraction of the distance)
GRAD_PIVOT_MAX = 0.05      # 0.44.4.5: larger rest -> pivot stays at the middle of A..B
GRAD_PIVOT_DAMP = 0.5      # 0.44.4.5: half step per pass


def _gradient_card(PA, RA, PB, RB, piv0, D, dist, side, m_start, m_end, aspect, min_deg, across):
    """Card perpendicular to D at distance dist in front of piv0 that carries the
    reflections of A and B. shift = offset of its centre from the axis."""
    from . import markers as MK
    from . import placement as PL
    K0 = vec.add(piv0, vec.scale(D, dist))
    QA, QB = ray_on_plane(PA, RA, K0, D), ray_on_plane(PB, RB, K0, D)
    if QA is None or QB is None:
        raise ValueError("The reflections of the two points do not meet one light -- drag a shorter stretch.")
    az, el = PL.az_el_from_dir(D)
    d = vec.sub(QB, QA)
    d = vec.sub(d, vec.scale(D, vec.dot(d, D)))
    rot = card_rotation(az, el, vec.norm(d)) if vec.length(d) > 1e-9 else 0.0
    _D, X, Y = MK.frame(az, el, rot)
    xa, ya = vec.dot(vec.sub(QA, K0), X), vec.dot(vec.sub(QA, K0), Y)
    xb, yb = vec.dot(vec.sub(QB, K0), X), vec.dot(vec.sub(QB, K0), Y)
    L = max(xb - xa, 0.0)
    x0, x1 = xa - m_start * L, xb + m_end * L
    cx, cy = 0.5 * (x0 + x1), 0.5 * (ya + yb)
    hmin = dist * math.tan(math.radians(min_deg) * 0.5)
    hmax = dist * math.tan(math.radians(GRAD_MAX_DEG) * 0.5)
    hw = max(0.5 * (x1 - x0), hmin)
    ac, endless = [], False
    for P, R in across or ():                         # 0.44.3.2: second line, signed
        Q = ray_on_plane(P, vec.norm(R), K0, D)
        if Q is None:
            # 0.44.4.5: if an end does not reflect to the card (grazing at the edge of a
            # curved surface), the width needs more than a card can do -> limit
            endless = True
            continue
        ac.append(vec.dot(vec.sub(Q, K0), Y))
    if across and not ac and not endless:
        raise ValueError("The width line does not reflect towards the light -- draw it closer to the gradient.")
    if ac or endless:
        lo, hi = min(ac + [ya, yb]), max(ac + [ya, yb])
        cy = 0.5 * (lo + hi)
        need = 1.0e9 if endless else 0.5 * (hi - lo) * GRAD_ACROSS_MARGIN
    else:
        ys = []
        for P, R in side or ():
            Q = ray_on_plane(P, vec.norm(R), K0, D)
            if Q is not None:
                ys.append(abs(vec.dot(vec.sub(Q, K0), Y) - cy))
        need = max(max(ys) * 1.05 if ys else 0.0, abs(ya - cy) * 1.2, hw / float(aspect) if not ys else 0.0)
    hh = max(need, hmin, hw / GRAD_MAX_STRETCH)
    clamped = False
    if hh > hmax:
        hh, clamped = hmax, True
        if hw / hh > GRAD_MAX_STRETCH:
            raise ValueError("That stretch needs a light longer than the kit allows -- drag a shorter stretch.")
        # 0.44.4.5 (Leonard: "The target is still not on the object"):
        # when clamped the card stays centred on A..B. Before, it stayed shifted
        # towards the middle of the (unreachable) width, the passes in
        # gradient_setup ran away, the rest landed in the pivot (live:
        # pivot 4 m beside the bottle, behind the camera).
        cy = 0.5 * (ya + yb)
    shift = vec.add(vec.scale(X, cx), vec.scale(Y, cy))
    size = 2.0 * math.degrees(math.atan(hh / dist))
    return {"shift": shift, "D": D, "dist": dist, "az": az, "el": el, "rot": rot, "size": size,
            "stretch": hw / hh, "a": ((xa - cx) / hw, (ya - cy) / hh), "b": ((xb - cx) / hw, (yb - cy) / hh),
            "QA": QA, "QB": QB, "clamped": clamped,
            "need": 2.0 * math.degrees(math.atan(max(need, hmin) / dist))}


# ---------------------------------------------------------------------------
# 0.44.3.2 Gradient as HDR light (Leonard 2026-11-04: "gradient with two lines")
# ---------------------------------------------------------------------------
# On curved surfaces, even half a bottle width across already needs over 90 degrees
# of reflection directions (double normal rotation) -- more than a flat card
# covers. Then the gradient becomes an HDR light on the studio sphere: there
# only the direction counts. Maths like qkCore.lobe.lobe_mask (angle from the
# light centre, phi against T = up x D, ellipse au x av in radians, size =
# radius). A/B lie at -/+ GRAD_HDR_AB on the long axis; the width holds
# into the hard zone (GRAD_HDR_HARD) also at the ends of A..B.
GRAD_ACROSS_MARGIN = 1.05  # second line: card across 5 % beyond the line ends
GRAD_HDR_SWITCH = 88.0     # degrees (full, across): above this the gradient becomes an HDR light
GRAD_HDR_AB = 0.6          # A/B on the long axis (card units)
GRAD_HDR_HARD = 0.92       # edge hardness of the HDR gradient (else a soft spot)
GRAD_HDR_MAX = 90.0        # like slSize (radius for the HDR light)
GRAD_HDR_MIN = 1.0         # smallest width (radius, degrees)


def _tangent_frame(D):
    """T, B like qkCore.lobe.lobe_mask: T = up x D, B = D x T."""
    up = (0.0, 1.0, 0.0) if abs(D[1]) < 0.999 else (1.0, 0.0, 0.0)
    T = vec.norm(vec.cross(up, D))
    return T, vec.cross(D, T)


def _ang_xy(r, D, T, B):
    """Direction r -> (gamma cos phi, gamma sin phi), radians (azimuthal equidistant)."""
    c = max(-1.0, min(1.0, vec.dot(r, D)))
    g = math.acos(c)
    o = vec.sub(r, vec.scale(D, c))
    if vec.length(o) < 1e-12:
        return 0.0, 0.0
    phi = math.atan2(vec.dot(o, B), vec.dot(o, T))
    return g * math.cos(phi), g * math.sin(phi)


def _from_ang(D, T, B, x, y):
    """Inverse of _ang_xy."""
    g = math.hypot(x, y)
    if g < 1e-12:
        return D
    t = vec.add(vec.scale(T, x / g), vec.scale(B, y / g))
    return vec.norm(vec.add(vec.scale(D, math.cos(g)), vec.scale(t, math.sin(g))))


def _rot2(p, rot):
    c, s = math.cos(rot), math.sin(rot)
    return p[0] * c + p[1] * s, -p[0] * s + p[1] * c


def gradient_setup_hdr(dA, dB, across=(), ab=GRAD_HDR_AB, hard=GRAD_HDR_HARD):
    """HDR light (studio sphere) reaching from direction dA to dB (directions
    from the sphere centre to the sphere points of the reflection rays). across:
    further directions (ends of the second line) -- across, the light reaches
    up to there. Returns dict D, az, el, rot, size (radius, deg), stretch, hardness,
    a/b (card points like lobe_mask), clamped."""
    from . import placement as PL
    dA, dB = vec.norm(dA), vec.norm(dB)
    acr = [vec.norm(d) for d in across or ()]
    s = vec.add(dA, dB)
    if vec.length(s) < 0.2:
        raise ValueError("The two points reflect in opposite directions -- drag a shorter stretch.")
    D = vec.norm(s)

    def coords(D):
        T, B = _tangent_frame(D)
        pts = [_ang_xy(d, D, T, B) for d in [dA, dB] + acr]
        rot = math.atan2(pts[1][1] - pts[0][1], pts[1][0] - pts[0][0])
        return T, B, rot, [_rot2(p, rot) for p in pts]

    for _it in range(4):                              # centre into the middle of the points
        T, B, rot, q = coords(D)
        ys = [p[1] for p in q]
        cx, cy = 0.5 * (q[0][0] + q[1][0]), 0.5 * (min(ys) + max(ys))
        if math.hypot(cx, cy) < 1e-7:
            break
        c, s_ = math.cos(rot), math.sin(rot)
        D = _from_ang(D, T, B, cx * c - cy * s_, cx * s_ + cy * c)
    T, B, rot, q = coords(D)
    half = 0.5 * abs(q[1][0] - q[0][0])
    au = max(half / ab, math.radians(GRAD_HDR_MIN))
    # across: the ends of the second line still lie in the hard zone -- at
    # the place where it was drawn (the HDR light is an ellipse: towards the
    # ends of A..B it gets narrower, at x = ab to ~76 %)
    need = [abs(p[1]) / math.sqrt(max(hard * hard - (p[0] / au) ** 2, 0.05)) for p in q[2:]]
    av = max(max(need) if need else au / GRAD_ASPECT, math.radians(GRAD_HDR_MIN))
    clamped = False
    if av > math.radians(GRAD_HDR_MAX):
        av, clamped = math.radians(GRAD_HDR_MAX), True
    au = min(max(au, 0.1 * av), 10.0 * av)            # slStretch 0.1 .. 10
    if au > math.radians(GRAD_HDR_MAX) * 10.0:
        raise ValueError("That stretch needs a light longer than the kit allows -- drag a shorter stretch.")
    az, el = PL.az_el_from_dir(D)
    return {"D": D, "az": az, "el": el, "rot": math.degrees(rot), "size": math.degrees(av),
            "stretch": au / av, "hardness": hard, "clamped": clamped,
            "a": (q[0][0] / au, q[0][1] / av), "b": (q[1][0] / au, q[1][1] / av),
            "across": [(p[0] / au, p[1] / av) for p in q[2:]]}


def hdr_card_point(d, az, el, rot, size, stretch):
    """Card point (like lobe_mask) of direction d on an HDR light."""
    from . import placement as PL
    D = PL.dir_from_az_el(az, el)
    T, B = _tangent_frame(D)
    x, y = _rot2(_ang_xy(vec.norm(d), D, T, B), math.radians(rot))
    av = math.radians(size)
    return x / (av * stretch), y / av


def card_point(P, R, centre, D, X, Y, hw, hh):
    """Card coordinates (edge = 1) of the reflection ray P + t R on a
    card, or None."""
    Q = ray_on_plane(P, R, centre, D)
    if Q is None:
        return None
    q = vec.sub(Q, centre)
    return vec.dot(q, X) / max(hw, 1e-12), vec.dot(q, Y) / max(hh, 1e-12)


def linear_lamp(a, b):
    """0.44.2: linear lamp (card points): full up to a, towards b down to ~2 %."""
    L = max(math.hypot(b[0] - a[0], b[1] - a[1]), 0.05)
    return {"x": float(a[0]), "y": float(a[1]), "size": max(0.05, GRAD_LINEAR["size"] * L),
            "soft": GRAD_LINEAR["soft"], "tilt": 0.0,
            "dir": math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])), "gain": 1.0, "shape": 1.0}


def gradient_lamp(a, b):
    """Lamp for a gradient bright at a, dark towards b (card points).
    0.44.2: the linear lamp (linear_lamp); spot_gradient_lamp is the
    tilted spot up to 0.44.1."""
    return linear_lamp(a, b)


def spot_gradient_lamp(a, b):
    """Up to 0.44.1: lamp for a gradient bright at a, towards b down to ~10 %:
    sits a bit before a, tilted towards b."""
    L = max(math.hypot(b[0] - a[0], b[1] - a[1]), 0.05)
    ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
    off = GRAD_LAMP["off"] * L
    return {"x": float(a[0] - ux * off), "y": float(a[1] - uy * off), "size": GRAD_LAMP["size"] * L,
            "soft": GRAD_LAMP["soft"], "tilt": GRAD_LAMP["tilt"],
            "dir": math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])), "gain": 1.0}
