# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# libs/qkCore/lobe.py  (was lxserv/studio_bakecore.py in StudioLightKit 0.3)
#
# Pure compute core (numpy only, NO lx) -- the lobe maths of the studio
# lights as a lat-long image. With it the studio look needs no
# running Octane renderer:
# Modo shows the image in the viewport, Octane reads it as a normal image texture
# or as an environment (with importance sampling).
#
# No Modo imports. Testable outside Modo (tests/test_lobe.py).

import math

import numpy as np

from . import photometry

# Calibration image <-> direction (gate B1, check once: a light at
# azimuth 0 / elevation 0 must appear exactly in front (+Z) in the viewport).
#   u = 0.5 + (az + AZ_OFFSET_DEG)/360 * U_SIGN    (az in degrees, 0 = +Z)
#   v = 0.5 - el/180                               (up = +Y)
AZ_OFFSET_DEG = 0.0
U_SIGN = 1.0


def _kelvin_linear(K):
    return np.array(photometry.kelvin_rgb_wb(K))


def direction_grid(width, height):
    """(H, W, 3) unit vectors per pixel centre, kit convention."""
    u = (np.arange(width) + 0.5) / width
    v = (np.arange(height) + 0.5) / height
    az = np.radians((u - 0.5) * 360.0 * U_SIGN - AZ_OFFSET_DEG)
    el = np.radians((0.5 - v) * 180.0)
    az, el = np.meshgrid(az, el)
    ce = np.cos(el)
    return np.stack([ce * np.sin(az), np.sin(el), ce * np.cos(az)], axis=-1)


HDR_SHAPES = ("round", "rect", "octa")    # 0.46.2 (Leonard: shapes for HDR lights)
RECT_P = 12.0                              # rectangle: p-norm -> slightly rounded corners
OCTA_EDGE = math.cos(math.radians(22.5))   # octagon with corners at 22.5° + k·45° on the rim


def hdr_shape(light):
    s = str(light.get("hdr_shape", "") or "round")
    return s if s in HDR_SHAPES else "round"


def shape_norm(x, y, shape):
    """0.46.2: 'distance' from the light's edge in card coordinates (1 = edge):
    round = ellipse (as before), rect = rectangle (softbox, with stretch
    strip), octa = octagon (octa; corners as drawn in Light Studio)."""
    ax, ay = np.abs(x), np.abs(y)
    if shape == "rect":
        m = np.maximum(np.maximum(ax, ay), 1e-12)
        return m * ((ax / m) ** RECT_P + (ay / m) ** RECT_P) ** (1.0 / RECT_P)
    if shape == "octa":
        return np.maximum(np.maximum(ax, ay), (ax + ay) / math.sqrt(2.0)) / OCTA_EDGE
    return np.sqrt(x * x + y * y)


def lobe_mask(d, light, rgb=False):
    """Feather mask f (H, W) of a light -- 1:1 the OSL formula.
    rgb=True: (H, W, 3) incl. coloured spots (see card_factor)."""
    az = math.radians(light.get("azimuth", 0.0))
    el = math.radians(light.get("elevation", 30.0))
    ce = math.cos(el)
    D = np.array([ce * math.sin(az), math.sin(el), ce * math.cos(az)])
    up = np.array([0.0, 1.0, 0.0]) if abs(D[1]) < 0.999 else np.array([1.0, 0.0, 0.0])
    T = np.cross(up, D)
    T /= np.linalg.norm(T)
    B = np.cross(D, T)

    cosg = np.clip(d @ D, -1.0, 1.0)
    gamma = np.arccos(cosg)
    o = d - cosg[..., None] * D
    phi = np.arctan2(o @ B, o @ T) - math.radians(light.get("rotation", 0.0))

    size = math.radians(light.get("size", 20.0))
    au = size * max(light.get("stretch", 1.0), 0.01)
    av = size
    cp, sp = np.cos(phi), np.sin(phi)
    re = (au * av) / np.maximum(np.sqrt(av * av * cp * cp + au * au * sp * sp), 1e-6)

    inner = re * min(max(light.get("hardness", 0.35), 0.0), 1.0)
    if light.get("path"):
        # 0.25: painted path defines the shape -- the light shape only as a
        # hard boundary, otherwise its radial falloff tints the stroke
        inner = re * 0.92
    shape = hdr_shape(light)
    if shape == "round" or light.get("path"):
        t = np.clip((re - gamma) / np.maximum(re - inner, 1e-6), 0.0, 1.0)
        f = t * t * (3.0 - 2.0 * t)
        f = np.where(gamma <= inner, 1.0, f)
        f = np.where(gamma >= re, 0.0, f)
    else:
        # 0.46.2: rectangle / octagon -- same falloff, measured in the shape
        hk = min(max(light.get("hardness", 0.35), 0.0), 1.0)
        r = shape_norm(gamma * cp / max(au, 1e-6), gamma * sp / max(av, 1e-6), shape)
        t = np.clip((1.0 - r) / max(1.0 - hk, 1e-6), 0.0, 1.0)
        f = t * t * (3.0 - 2.0 * t)
        f = np.where(r <= hk, 1.0, f)
        f = np.where(r >= 1.0, 0.0, f)
    f = f ** light.get("feather", 1.0)
    if not rgb:
        mix = min(max(float(light.get("spot_mix", 0.0)), 0.0), 1.0)
        if mix > 0.0:
            x = gamma * cp / max(au, 1e-6)
            y = gamma * sp / max(av, 1e-6)
            f = f * ((1.0 - mix) + mix * spot_field(x, y, light)[..., 1])
        return f
    # Card coordinates as in the light card and in the reflection
    # of a front light (seen from outside onto the card): (1, 0) = right,
    # (0, 1) = up. T points to the right as seen from outside.
    x = gamma * cp / max(au, 1e-6)
    y = gamma * sp / max(av, 1e-6)
    return f[..., None] * card_factor(x, y, light)


def lobe_rgb(d, light):
    """(H, W, 3): light shape * gradient (several coloured spots, 0.14)."""
    return lobe_mask(d, light, rgb=True)


# --- Spot on scrim (0.10) -------------------------------------------------
# A spotlight aimed from behind at a diffuser (scrim) makes a light patch
# with a gradient on the surface: bright in the core, falling off towards the
# edge. Curve like OctaneSpotlight_v2 / photometry.profile: 50 % at
# spot_size, 10 % at spot_size * spot_soft (card coordinates, edge = 1).
# spot_x / spot_y move the core -- a spot on the top edge gives
# a gradient from bright (top) to dark (bottom).
_LN2 = math.log(2.0)
_P_NUM = math.log(math.log(10.0) / _LN2)


SPOT_THROW = 1.0      # distance spotlight -> scrim (card units, edge = 1)


SHAPE_LINEAR = 0.5     # 0.44.2: spot_shape >= 0.5 = linear lamp
SHAPE_SYM = 1.5        # 0.44.4.7: spot_shape >= 1.5 = symmetric (shape 2)


def is_linear(light):
    try:
        return float(light.get("spot_shape", 0.0) or 0.0) >= SHAPE_LINEAR
    except (TypeError, ValueError):
        return False


def linear_gradient(x, y, light):
    """0.44.2 (Leonard: linear gradient like a softbox held against the
    scrim): full up to the line through (spot_x, spot_y) across
    spot_tilt_dir, beyond it falling off towards spot_tilt_dir -- 50 % at
    distance spot_size, 10 % at spot_size * spot_soft (curve like the spot).
    0.44.4.7 (Leonard: "presets ... symmetric"): spot_shape >= 1.5 falls off
    to BOTH sides of the line (bright in the middle)."""
    size = max(float(light.get("spot_size", 0.7)), 1e-3)
    ratio = max(float(light.get("spot_soft", 2.0)), 1.05)
    p = _P_NUM / math.log(ratio)
    a = math.radians(float(light.get("spot_tilt_dir", 0.0)))
    s = (np.asarray(x, dtype=np.float64) - float(light.get("spot_x", 0.0))) * math.cos(a) \
        + (np.asarray(y, dtype=np.float64) - float(light.get("spot_y", 0.0))) * math.sin(a)
    try:
        sym = float(light.get("spot_shape", 0.0) or 0.0) >= SHAPE_SYM
    except (TypeError, ValueError):
        sym = False
    d = np.abs(s) if sym else np.maximum(s, 0.0)
    return np.exp(-_LN2 * (d / size) ** p)


def linear_offset(light, level):
    """Distance (card units) from the start line at which the linear lamp has
    dropped to `level` (0..1)."""
    size = max(float(light.get("spot_size", 0.7)), 1e-3)
    ratio = max(float(light.get("spot_soft", 2.0)), 1.05)
    p = _P_NUM / math.log(ratio)
    level = min(max(float(level), 1e-6), 1.0 - 1e-9)
    return size * (math.log(1.0 / level) / _LN2) ** (1.0 / p)


def spot_gradient(x, y, light):
    """Relative brightness 0..1 in card coordinates (numpy arrays).

    Model (0.13): a spotlight at distance SPOT_THROW behind the scrim
    aims at the core (spot_x, spot_y). The brightness follows its
    beam angle theta (curve like OctaneSpotlight_v2): 50 % at
    atan(spot_size / throw), 10 % at atan(spot_size * spot_soft / throw).
    Untilted, 50 %/10 % thus lie exactly at spot_size and size*soft.
    spot_tilt (degrees) tilts the spotlight towards spot_tilt_dir
    (degrees, 0 = right, 90 = up): the patch becomes elongated and
    asymmetric -- trailing off softly on the side it tilts to.
    0.44.2: spot_shape >= 0.5 -> linear lamp (linear_gradient)."""
    if is_linear(light):
        return linear_gradient(x, y, light)
    size = max(float(light.get("spot_size", 0.7)), 1e-3)
    ratio = max(float(light.get("spot_soft", 2.0)), 1.05)
    H = SPOT_THROW
    tb = math.atan(size / H)
    tf = min(math.atan(size * ratio / H), math.radians(89.0))
    tf = max(tf, tb * 1.02)
    p = _P_NUM / math.log(tf / tb)
    t = math.radians(min(max(float(light.get("spot_tilt", 0.0)), 0.0), 80.0))
    ph = math.radians(float(light.get("spot_tilt_dir", 0.0)))
    ax, ay, az = math.sin(t) * math.cos(ph), math.sin(t) * math.sin(ph), math.cos(t)
    vx = x - float(light.get("spot_x", 0.0)) + H * ax
    vy = y - float(light.get("spot_y", 0.0)) + H * ay
    vz = H * az
    cos_th = (vx * ax + vy * ay + vz * az) / np.maximum(np.sqrt(vx * vx + vy * vy + vz * vz), 1e-9)
    th = np.arccos(np.clip(cos_th, -1.0, 1.0))
    return np.exp(-_LN2 * (th / tb) ** p)


# --- Tilt handle (0.44.4.17) ----------------------------------------------
# Leonard: "If you drag the direction of a spot very far, the movement suddenly
# becomes very fast, so you can no longer control it." Until now the tilt
# depended linearly on the handle distance; the far edge of the patch however grows
# with tan(tilt + beam angle) -- shortly before 80 degrees many times over per
# pixel. Now the diamond sits on the far 50 % edge (plus TILT_HANDLE_GAP):
# dragging it drags the edge -- the same distance moves the patch the same amount.
TILT_HANDLE_GAP = 0.12     # diamond this far behind the far 50 % edge (card units)
TILT_EDGE_MAX = 84.0       # tilt + beam angle at most this (else towards infinity)


def tilt_max_for(size):
    """Largest tilt (degrees) at which the far edge stays finite."""
    tb = math.degrees(math.atan(max(float(size), 1e-3) / SPOT_THROW))
    return max(0.0, min(80.0, TILT_EDGE_MAX - tb))


def tilt_reach(size, tilt_deg):
    """Distance of the far 50 % edge from the core (card units), tilt tilt_deg:
    H * (cos t * tan(t + tb) - sin t); untilted = size."""
    H = SPOT_THROW
    tb = math.atan(max(float(size), 1e-3) / H)
    t = math.radians(max(0.0, min(float(tilt_deg), tilt_max_for(size))))
    return H * (math.cos(t) * math.tan(t + tb) - math.sin(t))


def tilt_for_reach(size, reach):
    """Tilt (degrees) at which the far 50 % edge lies at reach (inverse
    of tilt_reach, bisection; below size = 0, above the maximum = maximum)."""
    size = max(float(size), 1e-3)
    tm = tilt_max_for(size)
    if reach <= tilt_reach(size, 0.0):
        return 0.0
    if reach >= tilt_reach(size, tm):
        return tm
    lo, hi = 0.0, tm
    for _ in range(40):
        mid = 0.5 * (lo + hi)
        if tilt_reach(size, mid) < reach:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def tilt_handle_dist(size, tilt_deg):
    """Distance of the tilt diamond from the core."""
    return tilt_reach(size, tilt_deg) + TILT_HANDLE_GAP


def tilt_from_handle_dist(size, dist):
    """Tilt (degrees) for a diamond at distance dist from the core."""
    return tilt_for_reach(size, float(dist) - TILT_HANDLE_GAP)


# --- Several coloured spots (0.14) ----------------------------------------
# Spot 1 comes from the flat keys (spot_x, spot_size, ... and
# spot_col), further ones from light["spots"] = [{x, y, size, soft, tilt, dir,
# gain, col}]. They add up like several spotlights on the same
# diffuser; the colour is a colour filter (gel) per spotlight.

def spots_of(light):
    first = {"spot_x": light.get("spot_x", 0.0), "spot_y": light.get("spot_y", 0.0),
             "spot_size": light.get("spot_size", 0.7), "spot_soft": light.get("spot_soft", 2.0),
             "spot_tilt": light.get("spot_tilt", 0.0),
             "spot_tilt_dir": light.get("spot_tilt_dir", 90.0),
             "spot_shape": light.get("spot_shape", 0.0),
             "gain": 1.0, "col": tuple(light.get("spot_col", (1.0, 1.0, 1.0)))}
    out = [first]
    for sp in light.get("spots", []) or []:
        out.append({"spot_x": sp.get("x", 0.0), "spot_y": sp.get("y", 0.0),
                    "spot_size": sp.get("size", 0.7), "spot_soft": sp.get("soft", 2.0),
                    "spot_tilt": sp.get("tilt", 0.0), "spot_tilt_dir": sp.get("dir", 90.0),
                    "spot_shape": sp.get("shape", 0.0),
                    "gain": float(sp.get("gain", 1.0)),
                    "col": tuple(sp.get("col", (1.0, 1.0, 1.0)))})
    return out


def path_gradient(x, y, light):
    """Gradient along a path (0.21): light["path"] = [(x, y, t)] in
    card coordinates, t = 0 bright .. 1 dark. Every card point takes t from the
    nearest point of the curve; across it the light falls off softly
    (half width path_w * curve length). Lengthwise: exp(-ln10 * t^p) --
    100 % at the start, 10 % at the end; beyond the ends radially soft."""
    pts = np.asarray([(float(a), float(b), float(c)) for a, b, c in light.get("path", [])],
                     dtype=np.float64)
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    if len(pts) == 0:
        return np.zeros(np.shape(x), dtype=np.float32)
    st = max(float(light.get("path_st", light.get("stretch", 1.0))), 0.05)
    X, Y = x * st, y                     # roughly isotropic (card is st:1)
    px, py, pt = pts[:, 0] * st, pts[:, 1], pts[:, 2]
    if len(pts) == 1:
        px, py, pt = np.r_[px, px], np.r_[py, py], np.r_[pt, pt]
    seg = np.hypot(np.diff(px), np.diff(py))
    length = max(float(seg.sum()), 1e-3)
    w = max(float(light.get("path_w", 0.35)) * length, 0.03)
    best = np.full(X.shape, np.inf)
    tb = np.zeros(X.shape)
    for i in range(len(px) - 1):
        ax, ay, bx, by = px[i], py[i], px[i + 1], py[i + 1]
        dx, dy = bx - ax, by - ay
        l2 = dx * dx + dy * dy
        u = np.zeros(X.shape) if l2 < 1e-12 else np.clip(((X - ax) * dx + (Y - ay) * dy) / l2, 0.0, 1.0)
        d2 = (X - ax - u * dx) ** 2 + (Y - ay - u * dy) ** 2
        m = d2 < best
        best = np.where(m, d2, best)
        tb = np.where(m, pt[i] + u * (pt[i + 1] - pt[i]), tb)
    p = max(float(light.get("path_p", 1.5)), 0.3)
    if light.get("path_mode") == "streifen":
        # 0.25: highlight stripe -- equally bright along, edge across: flat dome,
        # path_p = hardness of the edge (2 soft .. 8 hard)
        k = max(1.0, p)
        across = np.exp(-_LN2 * (best / (w * w)) ** k)
        return across.astype(np.float32)
    along = np.exp(-math.log(10.0) * np.clip(tb, 0.0, 1.0) ** p)
    across = np.exp(-_LN2 * best / (w * w))
    return (along * across).astype(np.float32)


def spot_field(x, y, light):
    """(..., 3): sum of all spots (gradient * gain * colour). If the light has
    a gradient path (0.21), it replaces spot 1."""
    acc = None
    for k, sp in enumerate(spots_of(light)):
        prof = path_gradient(x, y, light) if (k == 0 and light.get("path")) \
            else spot_gradient(x, y, sp)
        g = prof[..., None] * (float(sp["gain"]) * np.asarray(sp["col"], dtype=np.float32))
        acc = g if acc is None else acc + g
    return acc


def flag_factor(x, y, light):
    """0.40.1: (...) factor 0..1 of the flags on the card (1 = nothing
    covered). Flag: circle around (x, y) in card coordinates; inside up to size
    it covers with dens, up to size * soft it fades out softly (smoothstep)."""
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    f = np.ones(np.shape(x), dtype=np.float64)
    for d in light.get("flags", []) or []:
        size = max(float(d.get("size", 0.3)), 1e-3)
        soft = max(float(d.get("soft", 1.5)), 1.01)
        dens = min(max(float(d.get("dens", 1.0)), 0.0), 1.0)
        r = np.hypot(x - float(d.get("x", 0.0)), y - float(d.get("y", 0.0)))
        t = np.clip((r - size) / (size * (soft - 1.0)), 0.0, 1.0)
        m = 1.0 - t * t * (3.0 - 2.0 * t)
        f *= 1.0 - dens * m
    return f


def card_factor(x, y, light):
    """(..., 3): (1 - mix) + mix * spots -- the factor on the light surface.
    0.40.1: times the flags (dark spots on exactly this fixture)."""
    mix = min(max(float(light.get("spot_mix", 0.0)), 0.0), 1.0)
    if mix <= 0.0:
        out = np.ones(np.shape(x) + (3,), dtype=np.float32)
    else:
        out = ((1.0 - mix) + mix * spot_field(x, y, light)).astype(np.float32)
    if light.get("flags"):
        out = (out * flag_factor(x, y, light)[..., None]).astype(np.float32)
    return out


def card_rgb(light, width=128, height=None):
    """Like card_image, but (H, W, 3) with coloured spots."""
    height = height or width
    x = (np.arange(width) + 0.5) / width * 2.0 - 1.0
    y = 1.0 - (np.arange(height) + 0.5) / height * 2.0
    x, y = np.meshgrid(x, y)
    return card_factor(x, y, light)


def card_image(light, width=128, height=None):
    """Gradient of a card as an image (H, W) 0..1 in card coordinates
    (column 0 = left, row 0 = top, seen from outside). For the area
    texture studio_config.push_scrim mirrors the columns (Octane puts the
    image onto the surface as seen from the product)."""
    height = height or width
    x = (np.arange(width) + 0.5) / width * 2.0 - 1.0
    y = 1.0 - (np.arange(height) + 0.5) / height * 2.0
    x, y = np.meshgrid(x, y)
    return card_factor(x, y, light)[..., 1].astype(np.float32)


def _row_band(light, height):
    """Row range the lobe can reach at all (speed-up:
    small lights compute only their band instead of the whole image)."""
    reach = light.get("size", 20.0) * max(light.get("stretch", 1.0), 1.0) + 1.0
    el = light.get("elevation", 30.0)
    top_el, bot_el = min(90.0, el + reach), max(-90.0, el - reach)
    r0 = int(max(0, math.floor((0.5 - top_el / 180.0) * height) - 1))
    r1 = int(min(height, math.ceil((0.5 - bot_el / 180.0) * height) + 1))
    return r0, r1


# --- Background gradient ("Backdrop", 0.7) ---------------------------------
# Idea from "Reallight Gradient" (C4D): one click, a clean studio gradient.
# Here the gradient is part of the baked studio -- it is visible as the background
# (background plane) AND lights/reflects like a real
# cyclorama. Colours linear.
BACKDROPS = {
    "aus":       None,
    "grau":      {"top": (0.18, 0.18, 0.18), "horizon": (0.32, 0.32, 0.32), "bottom": (0.10, 0.10, 0.10), "softness": 25.0},
    "weiss":     {"top": (0.75, 0.75, 0.75), "horizon": (0.95, 0.95, 0.95), "bottom": (0.55, 0.55, 0.55), "softness": 35.0},
    "dunkel":    {"top": (0.01, 0.01, 0.01), "horizon": (0.10, 0.10, 0.10), "bottom": (0.005, 0.005, 0.005), "softness": 15.0},
    "warm":      {"top": (0.20, 0.15, 0.10), "horizon": (0.45, 0.33, 0.22), "bottom": (0.10, 0.07, 0.05), "softness": 30.0},
    "kalt":      {"top": (0.08, 0.12, 0.20), "horizon": (0.20, 0.27, 0.38), "bottom": (0.04, 0.05, 0.08), "softness": 30.0},
}
BACKDROP_LABELS = (("aus", "Off (black)"), ("grau", "Studio Gray"), ("weiss", "White Sweep"),
                   ("dunkel", "Dark Gradient"), ("warm", "Warm"), ("kalt", "Cool"))


def backdrop_image(d, backdrop, gain=1.0):
    """(H, W, 3) gradient by elevation: horizon colour in a band of
    width `softness` (degrees), above it towards the top, below towards the bottom colour."""
    el = np.degrees(np.arcsin(np.clip(d[..., 1], -1.0, 1.0)))
    soft = max(float(backdrop.get("softness", 25.0)), 1.0)
    top = np.asarray(backdrop["top"], dtype=np.float32)
    hor = np.asarray(backdrop["horizon"], dtype=np.float32)
    bot = np.asarray(backdrop["bottom"], dtype=np.float32)
    tu = np.clip(el / soft, 0.0, 1.0)
    td = np.clip(-el / soft, 0.0, 1.0)
    tu = tu * tu * (3.0 - 2.0 * tu)
    td = td * td * (3.0 - 2.0 * td)
    img = hor + (top - hor) * tu[..., None] + (bot - hor) * td[..., None]
    return (img * float(gain)).astype(np.float32)


def bake(lights, width=1024, height=512, base=(0.0, 0.0, 0.0), _grid=None,
         backdrop=None, backdrop_gain=1.0, band=True):
    """lights: list of dicts (order = chain: bottom -> top).
    Keys: azimuth, elevation, size, stretch, rotation, hardness,
    feather, intensity, kelvin, use_kelvin, tint(3), flag, flag_color(3),
    gate.
    Returns: float32 (H, W, 3), linear."""
    d = _grid if _grid is not None else direction_grid(width, height)
    img = np.empty((height, width, 3), dtype=np.float32)
    img[...] = np.asarray(base, dtype=np.float32)
    if backdrop:
        img += backdrop_image(d, backdrop, backdrop_gain)
    for L in lights:
        gate = float(L.get("gate", 1.0))
        if gate <= 0.0:
            continue
        r0, r1 = _row_band(L, height) if band else (0, height)   # band: lat-long only
        if r1 <= r0:
            continue
        bnd = img[r0:r1]
        if not L.get("flag", False):
            f3 = lobe_rgb(d[r0:r1], L).astype(np.float32)
            col = np.asarray(L.get("tint", (1.0, 1.0, 1.0)), dtype=np.float32)
            if L.get("use_kelvin", True):
                col = col * _kelvin_linear(L.get("kelvin", 5600.0)).astype(np.float32)
            bnd += (L.get("intensity", 1.0) * gate) * f3 * col
            continue
        f = lobe_mask(d[r0:r1], dict(L, spot_mix=0.0)).astype(np.float32)
        if L.get("flag", False):
            # Like OSL: darken towards flag_color (default black).
            fc = np.asarray(L.get("flag_color", (0.0, 0.0, 0.0)), dtype=np.float32)
            k = (f * min(max(L.get("intensity", 0.9), 0.0), 1.0) * gate)[..., None]
            bnd *= (1.0 - k) + k * fc
    return img


_GRID_CACHE = {}

def bake_cached(lights, width=1024, height=512, base=(0.0, 0.0, 0.0),
                backdrop=None, backdrop_gain=1.0):
    """Like bake(), but the direction grid is cached per resolution."""
    key = (width, height, AZ_OFFSET_DEG, U_SIGN)
    if key not in _GRID_CACHE:
        _GRID_CACHE.clear()
        _GRID_CACHE[key] = direction_grid(width, height).astype(np.float32)
    return bake(lights, width, height, base, _grid=_GRID_CACHE[key],
                backdrop=backdrop, backdrop_gain=backdrop_gain)


def write_hdr(path, img):
    """Radiance RGBE (.hdr), without a third-party library. Modo and Octane read it."""
    h, w, _ = img.shape
    rgb = np.maximum(img.astype(np.float64), 0.0)
    m = rgb.max(axis=-1)
    mant, expo = np.frexp(m)
    scale = np.where(m > 1e-32, mant * 256.0 / np.maximum(m, 1e-32), 0.0)
    rgbe = np.zeros((h, w, 4), dtype=np.uint8)
    rgbe[..., :3] = np.clip(rgb * scale[..., None], 0, 255).astype(np.uint8)
    rgbe[..., 3] = np.where(m > 1e-32, expo + 128, 0).astype(np.uint8)
    with open(path, "wb") as fh:
        fh.write(b"#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n")
        fh.write(("-Y %d +X %d\n" % (h, w)).encode("ascii"))
        fh.write(rgbe.tobytes())   # uncompressed scanlines (valid)


def read_hdr(path):
    """Counterpart of write_hdr (tests only)."""
    with open(path, "rb") as fh:
        data = fh.read()
    head, _, rest = data.partition(b"\n\n")
    res, _, px = rest.partition(b"\n")
    _, h, _, w = res.split()
    h, w = int(h), int(w)
    a = np.frombuffer(px, dtype=np.uint8).reshape(h, w, 4).astype(np.float64)
    f = np.where(a[..., 3] > 0, np.ldexp(1.0, a[..., 3].astype(int) - 136), 0.0)
    return (a[..., :3] * f[..., None]).astype(np.float32)


# --- Background plane (0.14) -----------------------------------------------
# The plane fills the camera image. Each of its pixels shows what the camera
# would see in that direction on the studio sphere: ray from the eye through the
# pixel, exit from the sphere (eye inside) -> direction from the sphere centre.
# If the eye is outside, the view direction itself applies (sphere "infinite").

def view_dirs(eye, cam_rows, half_w, half_h, shift=(0.0, 0.0), width=512, height=288,
              c=None, r=None):
    """(H, W, 3) directions for the background image. cam_rows: world matrix
    rows of the camera (0 = X, 1 = Y, 2 = Z; Modo camera looks along -Z).
    half_w/half_h: half image width/height at distance 1, shift: film offset
    at distance 1. Row 0 = top, column 0 = left (camera view)."""
    X = np.asarray(cam_rows[0][:3], dtype=np.float64)
    Y = np.asarray(cam_rows[1][:3], dtype=np.float64)
    Z = np.asarray(cam_rows[2][:3], dtype=np.float64)
    u = (np.arange(width) + 0.5) / width * 2.0 - 1.0
    v = 1.0 - (np.arange(height) + 0.5) / height * 2.0
    u, v = np.meshgrid(u, v)
    lx_ = u * half_w + shift[0]
    ly_ = v * half_h + shift[1]
    d = lx_[..., None] * X + ly_[..., None] * Y - Z          # looking along -Z
    d /= np.linalg.norm(d, axis=-1, keepdims=True)
    if c is None or r is None:
        return d.astype(np.float32)
    e = np.asarray(eye, dtype=np.float64)
    m = e - np.asarray(c, dtype=np.float64)
    if float(m @ m) >= r * r:
        return d.astype(np.float32)                         # eye outside
    b = d @ m
    disc = b * b - (float(m @ m) - r * r)
    t = -b + np.sqrt(np.maximum(disc, 0.0))
    q = m + d * t[..., None]                               # relative to the centre
    q /= np.linalg.norm(q, axis=-1, keepdims=True)
    return q.astype(np.float32)


def view_dirs_at(eye, cam_rows, half_w, half_h, shift, u, v, c=None, r=None):
    """0.40.9: like view_dirs, but for individual frame points (u, v in
    -1..1, v upwards) -- directions (N, 3) on the studio sphere."""
    X = np.asarray(cam_rows[0][:3], dtype=np.float64)
    Y = np.asarray(cam_rows[1][:3], dtype=np.float64)
    Z = np.asarray(cam_rows[2][:3], dtype=np.float64)
    u = np.asarray(u, dtype=np.float64)
    v = np.asarray(v, dtype=np.float64)
    d = (u * half_w + shift[0])[:, None] * X + (v * half_h + shift[1])[:, None] * Y - Z
    d /= np.linalg.norm(d, axis=-1, keepdims=True)
    if c is None or r is None:
        return d
    e = np.asarray(eye, dtype=np.float64)
    m = e - np.asarray(c, dtype=np.float64)
    if float(m @ m) >= r * r:
        return d
    b = d @ m
    t = -b + np.sqrt(np.maximum(b * b - (float(m @ m) - r * r), 0.0))
    q = m + d * t[:, None]
    return q / np.linalg.norm(q, axis=-1, keepdims=True)


def bake_view(lights, dirs, base=(0.0, 0.0, 0.0), backdrop=None, backdrop_gain=1.0):
    h, w, _ = dirs.shape
    return bake(lights, w, h, base, _grid=dirs, backdrop=backdrop,
                backdrop_gain=backdrop_gain, band=False)
