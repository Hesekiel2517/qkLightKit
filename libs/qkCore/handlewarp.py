# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""0.51.5/0.51.6: preview and result while dragging a size handle (Leonard: "while you
drag the corners the preview still jumps wildly back and forth. I would
like it to stick to the mouse").

Instead of recomputing the outline on every mouse step (on round surfaces
the real reflection jumps after just a few pixels), the outline from the
start of the drag is stretched along the card axes in the image: the opposite
side/corner stays put (with Alt: the middle), the dragged handle
lies exactly under the mouse. 0.51.6: on release the light gets
the same stretch on the card (card_target) -- computing via the
reflection at the mouse was unusable live on the curved sheet metal (up to
1.5 card units per pixel, back and forth). No Modo, no Qt."""

import math

ROLES = ("W", "W-", "V", "V-", "Z")
USES = {"W": (True, False), "W-": (True, False), "V": (False, True), "V-": (False, True), "Z": (True, True)}
S_MIN = 0.05            # never smaller than 5 % (no flipping over)
S_MAX = 40.0
LINE_KEYS = ("border", "core", "tail", "faint", "area")


def is_size_role(role):
    return str(role or "").rstrip("*") in ROLES


def _centre(fx):
    c = fx.get("centre")
    if c:
        return (float(c[0]), float(c[1]))
    pts = [q for ln in fx.get("border") or [] for q in ln]
    if not pts:
        return None
    return (sum(q[0] for q in pts) / len(pts), sum(q[1] for q in pts) / len(pts))


def frame(fx):
    """(center, ex, ey) of the card in the image from the handles at the start of the drag:
    ex = center -> W (or W- -> center), ey likewise with V. If an axis is missing
    it is perpendicular to the other (same length). None without a center or
    without any side handle."""
    c = _centre(fx)
    if c is None:
        return None
    hs = {str(h[2]): (float(h[0]), float(h[1])) for h in fx.get("handles") or () if len(h) > 2}

    def axis(pos, neg):
        if pos in hs:
            v = (hs[pos][0] - c[0], hs[pos][1] - c[1])
        elif neg in hs:
            v = (c[0] - hs[neg][0], c[1] - hs[neg][1])
        else:
            return None
        return v if math.hypot(*v) > 1e-6 else None
    ex, ey = axis("W", "W-"), axis("V", "V-")
    if ex is None and ey is None:
        z = hs.get("Z")
        if z is None:
            return None
        d = (z[0] - c[0], z[1] - c[1])                   # corner: half diagonal, axis-parallel
        if abs(d[0]) < 1e-6 or abs(d[1]) < 1e-6:
            return None
        ex, ey = (d[0], 0.0), (0.0, d[1])
    elif ex is None:
        ex = (ey[1], -ey[0])
    elif ey is None:
        ey = (-ex[1], ex[0])
    det = ex[0] * ey[1] - ex[1] * ey[0]
    if abs(det) < 0.05 * math.hypot(*ex) * math.hypot(*ey):  # almost parallel: no frame
        return None
    return c, ex, ey


def _to_card(fr, p):
    c, ex, ey = fr
    m = (p[0] - c[0], p[1] - c[1])
    det = ex[0] * ey[1] - ex[1] * ey[0]
    return ((m[0] * ey[1] - m[1] * ey[0]) / det, (ex[0] * m[1] - ex[1] * m[0]) / det)


def _to_px(fr, u, v):
    c, ex, ey = fr
    return (c[0] + u * ex[0] + v * ey[0], c[1] + u * ex[1] + v * ey[1])


def handle_of(fx0, role):
    base = str(role or "").rstrip("*")
    return next(((float(q[0]), float(q[1])) for q in fx0.get("handles") or () if len(q) > 2 and q[2] == base), None)


OPP = {"W": "W-", "W-": "W", "V": "V-", "V-": "V"}
FRAME_MIN_DEG = 35.0    # 0.51.7: card axes in the image at least this oblique to each other
FRAME_MAX_RATIO = 12.0  # ... and at most this unequal in length, otherwise no frame
MIN_ARM_PX = 3.0


def good_frame(fr):
    """0.51.7 (Leonard: "on the side of the car ... the shape flies off the
    car"): on the side (grazing view) the axes in the image are almost
    parallel -- then the frame is no good for two directions."""
    if fr is None:
        return False
    _c, ex, ey = fr
    a, b = math.hypot(*ex), math.hypot(*ey)
    if a < 1e-6 or b < 1e-6 or max(a, b) / min(a, b) > FRAME_MAX_RATIO:
        return False
    sin = abs(ex[0] * ey[1] - ex[1] * ey[0]) / (a * b)
    return sin >= math.sin(math.radians(FRAME_MIN_DEG))


def edge_role(fx0, pt):
    """0.51.9 (Leonard: "could the handles go away so that you can
    drag the line at any point"): which edge of the fixture
    the point pt on the outline drags (W, W-, V, V-) or None. With a good
    frame by card coordinates, otherwise by the direction from the center
    to the nearest side handle."""
    c = _centre(fx0)
    if c is None:
        return None
    fr = frame(fx0)
    if good_frame(fr):
        u, v = _to_card(fr, pt)
        if abs(u) < 1e-9 and abs(v) < 1e-9:
            return None
        if abs(u) >= abs(v):
            return "W" if u > 0 else "W-"
        return "V" if v > 0 else "V-"
    d = (pt[0] - c[0], pt[1] - c[1])
    nd = math.hypot(*d)
    if nd < 1e-9:
        return None
    best, bc = None, -2.0
    for r in ("W", "W-", "V", "V-"):
        h = handle_of(fx0, r)
        if h is None:
            continue
        e = (h[0] - c[0], h[1] - c[1])
        ne = math.hypot(*e)
        if ne < 1e-9:
            continue
        cs = (d[0] * e[0] + d[1] * e[1]) / (nd * ne)
        if cs > bc:
            best, bc = r, cs
    return best


def border_centre(fx0):
    """Centroid of the outline area (image points), otherwise "centre"."""
    best = None
    for ln in fx0.get("border") or []:
        if len(ln) < 3:
            continue
        a = cx = cy = 0.0
        for (x0, y0), (x1, y1) in zip(ln, ln[1:] + ln[:1]):
            cr = x0 * y1 - x1 * y0
            a += cr
            cx += (x0 + x1) * cr
            cy += (y0 + y1) * cr
        if abs(a) > 1e-6 and (best is None or abs(a) > best[0]):
            best = (abs(a), (cx / (3.0 * a), cy / (3.0 * a)))
    if best is not None:
        return best[1]
    return _centre(fx0)


def line_fx(fx0, role, grab):
    """0.51.10 (Leonard: "dragging at arbitrary points ... the size
    changes completely unpredictably"): for a drag on the line only
    the grab point and its opposite point through the center of the area -- no
    side handles (they are not reliable on curved sheet metal)."""
    base = str(role or "").rstrip("*")
    c = border_centre(fx0)
    if c is None or base not in OPP:
        return None
    g = (float(grab[0]), float(grab[1]))
    o = (2.0 * c[0] - g[0], 2.0 * c[1] - g[1])
    return {"centre": c, "border": fx0.get("border") or [], "core": fx0.get("core") or [],
            "tail": fx0.get("tail") or [], "faint": fx0.get("faint") or [], "area": fx0.get("area") or [],
            "handles": [g + (base,), o + (OPP[base],)], "lamps": fx0.get("lamps") or [],
            "kind": fx0.get("kind")}


def role_from_card(x, y):
    """Edge to card coordinates of the grab point (the reflection exactly there)."""
    if x is None or y is None:
        return None
    if abs(x) >= abs(y):
        return "W" if x >= 0 else "W-"
    return "V" if y >= 0 else "V-"


def plan(fx0, role, mouse, grab=None):
    """How handle role, dragged to mouse, stretches the card in the image, or None:
    {"kind": "axis" (only along opposite side -> handle), "iso" (uniform) or
    "frame" (two card axes), "o": fixed point, "s": factor(s), ...}.
    Sides: always along the line opposite side -> handle (the opposite side is its
    handle, otherwise opposite the center). Corner: two axes only with a good frame."""
    role = str(role or "")
    sym = role.endswith("*")
    base = role.rstrip("*")
    if base not in ROLES:
        return None
    c = _centre(fx0)
    hh = handle_of(fx0, base)
    h = (float(grab[0]), float(grab[1])) if grab is not None else hh   # 0.51.9: line at any point
    if c is None or h is None:
        return None
    m = (float(mouse[0]), float(mouse[1]))
    if base == "Z":
        fr = frame(fx0)
        if good_frame(fr):
            hu, mu = _to_card(fr, h), _to_card(fr, m)
            ru = _to_card(fr, hh) if hh is not None else hu     # opposite corner from the handle
            fix, s = [0.0, 0.0], [1.0, 1.0]
            for i in range(2):
                if abs(ru[i]) < 0.2 or abs(hu[i]) < 0.2:
                    continue
                fix[i] = 0.0 if sym else -ru[i]
                den = hu[i] - fix[i]
                if abs(den) < 1e-6:
                    continue
                s[i] = min(max((mu[i] - fix[i]) / den, S_MIN), S_MAX)
            return {"kind": "frame", "fr": fr, "fix": fix, "s": s}
        o = c if sym else (2.0 * c[0] - h[0], 2.0 * c[1] - h[1])
        kind = "iso"
        ref = h
    else:
        oh = handle_of(fx0, OPP[base])
        ref = hh if hh is not None else h                # axis: opposite side -> edge center
        o = c if sym else (oh if oh is not None else (2.0 * c[0] - ref[0], 2.0 * c[1] - ref[1]))
        kind = "axis"
    v = (ref[0] - o[0], ref[1] - o[1])
    L = math.hypot(*v)
    if L < MIN_ARM_PX:
        return None
    u = (v[0] / L, v[1] / L)
    den = (h[0] - o[0]) * u[0] + (h[1] - o[1]) * u[1]     # how far the grab point lies in front of the opposite side
    if den < MIN_ARM_PX:
        return None
    s_ = ((m[0] - o[0]) * u[0] + (m[1] - o[1]) * u[1]) / den
    return {"kind": kind, "o": o, "u": u, "s": min(max(s_, S_MIN), S_MAX)}


def card_target(fx0, role, mouse, start, grab=None):
    """0.51.6: card point (x, y) for the size handle -- the same stretch
    as the preview: the fixture grows on the card by the factor by which
    the handle was dragged away from the opposite side (with Alt: the center) in the image.
    start: card point of the edge (SIZE_START). None without handles."""
    pl = plan(fx0, role, mouse, grab)
    if pl is None:
        return None
    sym = str(role).endswith("*")
    use = USES[str(role).rstrip("*")]
    sv = pl["s"] if pl["kind"] == "frame" else (pl["s"], pl["s"])
    out = []
    for i in range(2):
        st = float(start[i])
        if not use[i]:
            out.append(st)
        elif sym:
            out.append(sv[i] * st)
        else:
            out.append(-st + sv[i] * 2.0 * st)
    return out[0], out[1]


def warp_fn(fx0, role, mouse, grab=None):
    """Mapping image point -> image point (or None): the card from the start of the
    drag stretched so that handle role lies under mouse (sides: along
    opposite side -> handle). role with * (Alt): around the center, otherwise around the
    opposite side."""
    pl = plan(fx0, role, mouse, grab)
    if pl is None:
        return None
    if pl["kind"] == "frame":
        fr, fix, s = pl["fr"], pl["fix"], pl["s"]

        def f(p):
            u, v = _to_card(fr, p)
            return _to_px(fr, fix[0] + (u - fix[0]) * s[0], fix[1] + (v - fix[1]) * s[1])
        return f
    o, u, k = pl["o"], pl["u"], pl["s"]
    if pl["kind"] == "iso":
        return lambda p: (o[0] + (p[0] - o[0]) * k, o[1] + (p[1] - o[1]) * k)

    def f(p):
        dx, dy = p[0] - o[0], p[1] - o[1]
        t = (dx * u[0] + dy * u[1]) * (k - 1.0)
        return (o[0] + dx + t * u[0], o[1] + dy + t * u[1])
    return f


def warp_preview(fx0, role, mouse, grab=None):
    """Preview (like fx0, label coordinates) with stretched outline and
    handles. None without handles (then the old preview)."""
    f = warp_fn(fx0, role, mouse, grab)
    if f is None:
        return None
    out = dict(fx0)
    for k in LINE_KEYS:
        if fx0.get(k):
            out[k] = [[f(q) for q in ln] for ln in fx0[k]]
    # 0.51.7 (Leonard: "the handles are decoupled from the light"): every handle --
    # the dragged one too -- stays on the stretched light (in the drag direction
    # exactly under the mouse, across it it slides along)
    out["handles"] = [f(h[:2]) + tuple(h[2:]) for h in fx0.get("handles") or ()]
    if fx0.get("centre"):
        out["centre"] = f(fx0["centre"])
    if fx0.get("lamps"):
        out["lamps"] = [_warp_lamp(d, f) for d in fx0["lamps"]]
    out["warped"] = True
    return out


def _warp_lamp(d, f):
    """Lamp symbol (dict with points in label coordinates): carry all points and
    point lists along, everything else stays."""
    if not isinstance(d, dict):
        return d
    out = {}
    for k, v in d.items():
        if _is_pt(v):
            out[k] = f(v)
        elif isinstance(v, (list, tuple)) and v and all(_is_pt(q) for q in v):
            out[k] = [f(q) for q in v]
        elif isinstance(v, (list, tuple)) and v and all(
                isinstance(ln, (list, tuple)) and ln and all(_is_pt(q) for q in ln) for ln in v):
            out[k] = [[f(q) for q in ln] for ln in v]           # rings, lines
        else:
            out[k] = v
    return out


def _is_pt(v):
    return isinstance(v, (list, tuple)) and len(v) == 2 and all(isinstance(a, (int, float)) for a in v)


# ------------------------------------------------------------------ 0.51.12 edge to the mouse
EDGE_GAP = 0.05            # the edge at most up to just before the opposite edge (card coordinate)
EDGE_MIN_COS = 0.1         # direction more than ~84 degrees beside the fixture: not usable


def edge_xy(P, N, eye, piv, dist, card, base, sym=False):
    """0.51.12 (Leonard: "moving the reflection works great, but
    enlarging to one side is completely unpredictable"): card point (x, y)
    for the edge base (W, W-, V, V-) on the principle of Move -- the
    reflection ray at point P (normal N) hits the sphere (radius dist) around the
    pivot piv; the direction to there is projected from the pivot onto the card
    (centre, D, X, Y, hw, hh). The edge then lies exactly in the
    direction of the reflection under the mouse; it goes at most up to just before the
    opposite edge (with sym: distance to the center). None where the ray does not hit
    the sphere or lies far beside the fixture."""
    from . import vec
    from .placement import reflect
    Rr = reflect(vec.norm(vec.sub(P, eye)), vec.norm(N))
    m = vec.sub(P, piv)
    b = vec.dot(m, Rr)
    disc = b * b - (vec.dot(m, m) - dist * dist)
    if disc < 0:
        return None
    Xs = vec.add(P, vec.scale(Rr, -b + math.sqrt(disc)))
    Dm = vec.norm(vec.sub(Xs, piv))
    c = vec.dot(Dm, card["D"])
    if c < EDGE_MIN_COS:
        return None
    H = vec.add(piv, vec.scale(Dm, dist / c))
    rel = vec.sub(H, card["centre"])
    x = vec.dot(rel, card["X"]) / max(card["hw"], 1e-9)
    y = vec.dot(rel, card["Y"]) / max(card["hh"], 1e-9)
    sym = bool(sym) or str(base).endswith("*")
    base = str(base).rstrip("*")
    t = x if base[0] == "W" else y
    if sym:
        t = max(abs(t), EDGE_GAP)
    elif base.endswith("-"):
        t = min(t, 1.0 - EDGE_GAP)
    else:
        t = max(t, -1.0 + EDGE_GAP)
    return (t, 0.0) if base[0] == "W" else (0.0, t)
