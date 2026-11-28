# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""0.44.4.7 profile ramp over the render image -- pure maths (no Qt,
no Modo; tests/test_ramp.py).

Leonard: "how steeply the gradient falls off, plus presets left->right,
right->left, symmetric; for the spot the spot brightness and the falloff".

Gradient (linear lamp on the card, see qkCore.lobe.linear_gradient)
    axis s    distance from the start line along the direction (card units)
    value     end + (1 - end) * lamp   (end = 1 - slSpotMix)
    handles   half (50 % -> size), tail (10 % -> soft), floor (end 0..0.9)
    presets   ltr / rtl (bright at the left / right image end), sym (bright in the
              middle, falling off toward both ends: shape 2)
Spot (cone of the Octane spot, like qkCore.effect.illum_area)
    axis      angle from the cone center (degrees)
    handles   core (-> slHardness), edge (-> slBeam, full angle),
              level (vertical -> EV = log2(slIntensity))
    presets   flat / fresnel / hard (hardness only)
"""

import math

import numpy as np

from . import lobe

SHAPE_LINEAR = lobe.SHAPE_LINEAR      # >= 0.5: linear lamp
SHAPE_SYM = 1.5                       # >= 1.5: symmetric (shape 2)

SIZE_LIM = (0.05, 3.0)                # like studio_config.SPOT_LIMITS
SOFT_LIM = (1.1, 4.0)
FLOOR_LIM = (0.0, 0.9)                # end of the gradient (brightness)
HARD_LIM = (0.0, 1.0)
BEAM_LIM = (1.0, 160.0)               # like studio.octaneSet beam (spot path)
EV_LIM = (-10.0, 23.0)                # slIntensity 0 .. 1e7
EV_PX = 24.0                          # pixels per EV on the level handle
WHEEL_SIZE = 1.12                     # wheel: size times/divided by 1.12 per notch
WHEEL_HARD = 0.05                     # wheel: hardness +/- 0.05 per notch
SAMPLES = 64

GRAD_PRESETS = ("round", "ltr", "rtl", "sym")   # 0.44.4.8: "round" = round lamp
SPOT_PRESETS = (("flat", "Flat", 0.85), ("fresnel", "Fresnel", 0.25), ("hard", "Hard", 0.97))
# 0.44.4.9 (Leonard, ramp of a round lamp: "but the hardness settings are still
# missing"): edge of a round lamp -- 10 % to 50 % radius (soft)
LAMP_HARD_PRESETS = (("soft", "Soft", 3.0), ("fresnel", "Fresnel", 1.8), ("hard", "Hard", 1.15))
LAMP_HARD_TOL = 0.12

END_TOL = 0.03                        # card units: lamp still sits on the remembered ends
DIR_TOL = 3.0                         # degrees


def _clamp(v, lim):
    return max(lim[0], min(lim[1], float(v)))


# ------------------------------------------------------------------ gradient
def is_sym(lamp):
    try:
        return float(lamp.get("shape", 0.0) or 0.0) >= SHAPE_SYM
    except (TypeError, ValueError):
        return False


# ------------------------------------------------------------------ tilt (0.44.4.8)
# Leonard: "how do I make a directed spot now?" -- Alt+drag in the circle
# tilts the round lamp in the drag direction; the farther, the steeper. The arrow
# of a tilted lamp ends exactly where you would drag to.
TILT_MAX = 80.0


def tilt_reach(size):
    """Card distance of the arrow at full tilt (80 degrees)."""
    return max(2.0 * float(size), 0.3)


def tilt_tip(lamp):
    """Tip of the tilt arrow of a round lamp (card point) or None
    if it stands straight."""
    t = float(lamp.get("tilt", 0.0) or 0.0)
    if t < 0.5:
        return None
    a = math.radians(float(lamp.get("dir", 0.0)))
    r = min(t, TILT_MAX) / TILT_MAX * tilt_reach(lamp.get("size", 0.7))
    return float(lamp.get("x", 0.0)) + r * math.cos(a), float(lamp.get("y", 0.0)) + r * math.sin(a)


def tilt_from_point(lamp, px, py):
    """{"tilt", "dir"}: arrow of the round lamp up to the card point (px, py)."""
    dx, dy = float(px) - float(lamp.get("x", 0.0)), float(py) - float(lamp.get("y", 0.0))
    r = math.hypot(dx, dy)
    tilt = max(0.0, min(TILT_MAX, r / tilt_reach(lamp.get("size", 0.7)) * TILT_MAX))
    d = math.degrees(math.atan2(dy, dx)) if r > 1e-6 else float(lamp.get("dir", 0.0))
    return {"tilt": tilt, "dir": d}


def is_round(lamp):
    """0.44.4.8: round lamp (shape 0) -- the ramp shows it like a
    symmetric one: bright in the middle, falling off to both sides."""
    return not is_linear(lamp)


def _two_sided(lamp):
    return is_sym(lamp) or is_round(lamp)


def is_linear(lamp):
    try:
        return float(lamp.get("shape", 0.0) or 0.0) >= SHAPE_LINEAR
    except (TypeError, ValueError):
        return False


def lamp_light(lamp):
    """Lamp dict (x, y, size, ...) -> spot_* keys for qkCore.lobe."""
    return {"spot_x": float(lamp.get("x", 0.0)), "spot_y": float(lamp.get("y", 0.0)),
            "spot_size": float(lamp.get("size", 0.7)), "spot_soft": float(lamp.get("soft", 2.0)),
            "spot_tilt": float(lamp.get("tilt", 0.0)), "spot_tilt_dir": float(lamp.get("dir", 90.0)),
            "spot_shape": float(lamp.get("shape", 1.0) or 0.0)}


def _dir(lamp):
    a = math.radians(float(lamp.get("dir", 0.0)))
    return math.cos(a), math.sin(a)


def card_span(lamp):
    """(s_lo, s_hi): the card (corners +-1) along the direction, from the start line."""
    ux, uy = _dir(lamp) if is_linear(lamp) else (1.0, 0.0)
    x0, y0 = float(lamp.get("x", 0.0)), float(lamp.get("y", 0.0))
    s = [(cx - x0) * ux + (cy - y0) * uy for cx in (-1.0, 1.0) for cy in (-1.0, 1.0)]
    return min(s), max(s)


def level_s(lamp, level):
    """Distance from the start line at which the lamp has fallen to `level`."""
    return lobe.linear_offset(lamp_light(lamp), level)


def gradient_axis(lamp):
    """Axis (s0, s1) of the ramp: the whole card along the direction, plus the
    10 % point (even if it lies beyond the card edge). Symmetric: both
    sides."""
    lo, hi = card_span(lamp)
    tail = level_s(lamp, 0.1) * 1.08
    hi = max(hi, tail)
    if _two_sided(lamp):
        lo = min(lo, -tail)
    if hi - lo < 1e-3:
        hi = lo + 1e-3
    return lo, hi


def gradient_value(lamp, floor, s):
    """Brightness (0..1) at distance s (scalar or array) -- via qkCore.lobe,
    so exactly the curve of the lamp image."""
    s = np.asarray(s, dtype=np.float64)
    if is_round(lamp):
        # 0.44.4.8: round lamp -- section through the middle (without tilt)
        L = dict(lamp_light(lamp), spot_tilt=0.0, spot_shape=0.0)
        g = lobe.spot_gradient(float(lamp.get("x", 0.0)) + s, np.full_like(s, float(lamp.get("y", 0.0))), L)
        f = _clamp(floor, (0.0, 1.0))
        return f + (1.0 - f) * g
    ux, uy = _dir(lamp)
    x = float(lamp.get("x", 0.0)) + s * ux
    y = float(lamp.get("y", 0.0)) + s * uy
    g = lobe.linear_gradient(x, y, lamp_light(lamp))
    f = _clamp(floor, (0.0, 1.0))
    return f + (1.0 - f) * g


def gradient_profile(lamp, floor, axis=None, n=SAMPLES):
    """[(s, value)] for drawing (n points over the axis)."""
    s0, s1 = axis or gradient_axis(lamp)
    s = np.linspace(s0, s1, int(n))
    v = gradient_value(lamp, floor, s)
    return [(float(a), float(b)) for a, b in zip(s, v)]


def gradient_handles(lamp, floor, axis=None):
    """{"half": (s, value), "tail": (s, value), "floor": (s, value)} -- floor at the
    dark end of the axis."""
    s0, s1 = axis or gradient_axis(lamp)
    f = _clamp(floor, (0.0, 1.0))
    sh, st = level_s(lamp, 0.5), level_s(lamp, 0.1)
    return {"half": (sh, f + (1.0 - f) * 0.5), "tail": (st, f + (1.0 - f) * 0.1),
            "floor": (s1, f)}


def drag_half(lamp, s):
    """50 % handle at s -> new size (distance to the start line; symmetric |s|)."""
    return {"size": _clamp(abs(float(s)) if _two_sided(lamp) else max(float(s), 0.0), SIZE_LIM)}


def drag_tail(lamp, s):
    """10 % handle at s -> new soft (= distance / size, 1.1 .. 4.0)."""
    size = max(float(lamp.get("size", 0.7)), 1e-3)
    d = abs(float(s)) if _two_sided(lamp) else max(float(s), 0.0)
    return {"soft": _clamp(d / size, SOFT_LIM)}


def drag_floor(value):
    """End handle at height `value` (0..1) -> end 0..0.9."""
    return _clamp(value, FLOOR_LIM)


def floor_to_mix(floor):
    return 1.0 - drag_floor(floor)


def mix_to_floor(mix):
    return _clamp(1.0 - float(mix), (0.0, 1.0))


def wheel_size(lamp, steps):
    """Wheel over the curve: up = steeper (size / 1.12 per notch)."""
    return {"size": _clamp(float(lamp.get("size", 0.7)) / WHEEL_SIZE ** float(steps), SIZE_LIM)}


def with_values(lamp, values):
    out = dict(lamp)
    out.update(values)
    return out


# ------------------------------------------------------------------ ends / presets
def _norm_ends(ends):
    try:
        ca = (float(ends["ca"][0]), float(ends["ca"][1]))
        cb = (float(ends["cb"][0]), float(ends["cb"][1]))
        return {"ca": ca, "cb": cb, "ua": float(ends["ua"]), "ub": float(ends["ub"])}
    except (TypeError, KeyError, ValueError, IndexError):
        return None


def fallback_ends(lamp, xsign=1.0):
    """Without remembered image ends: ca = start line, cb = 10 % point (symmetric:
    both 10 % points). 0.44.4.7 (Leonard: "that does not match up" --
    the ramp showed bright on the left, image and Light Studio bright on the right): ua/ub from
    the card x axis, xsign = direction of card +x in the image (+1 right)."""
    ux, uy = _dir(lamp)
    x0, y0 = float(lamp.get("x", 0.0)), float(lamp.get("y", 0.0))
    off = level_s(lamp, 0.1)
    if is_sym(lamp):
        ca = (x0 - ux * off, y0 - uy * off)
    else:
        ca = (x0, y0)
    cb = (x0 + ux * off, y0 + uy * off)
    xs = -1.0 if float(xsign) < 0 else 1.0
    ua, ub = xs * ca[0], xs * cb[0]
    if abs(ub - ua) < 1e-6:                            # vertical gradient: as before
        ua, ub = 0.0, 1.0
    return {"ca": ca, "cb": cb, "ua": ua, "ub": ub}


def ends_match(lamp, ends):
    """Does the lamp still sit on the remembered ends (start at ca, cb or the
    middle, direction parallel to ca-cb)? Otherwise it was moved differently."""
    e = _norm_ends(ends)
    if e is None:
        return False
    (ax, ay), (bx, by) = e["ca"], e["cb"]
    L = math.hypot(bx - ax, by - ay)
    if L < 1e-3:
        return False
    x0, y0 = float(lamp.get("x", 0.0)), float(lamp.get("y", 0.0))
    pts = ((ax, ay), (bx, by), (0.5 * (ax + bx), 0.5 * (ay + by)))
    if min(math.hypot(x0 - px, y0 - py) for px, py in pts) > END_TOL:
        return False
    da = math.degrees(math.atan2(by - ay, bx - ax))
    dd = (float(lamp.get("dir", 0.0)) - da) % 180.0
    return min(dd, 180.0 - dd) <= DIR_TOL


def ends_for(lamp, ends, xsign=1.0):
    """Remembered ends if they match the lamp, otherwise fallback_ends."""
    return _norm_ends(ends) if ends is not None and ends_match(lamp, ends) else fallback_ends(lamp, xsign)


def _linear_size(lamp):
    """size as if the lamp were one-sided (shape 1): symmetric = double."""
    size = float(lamp.get("size", 0.7))
    return size * 2.0 if is_sym(lamp) else size


def preset_lamp(lamp, kind, ends=None, xsign=1.0):
    """New lamp dict for a preset. ends = {"ca", "cb", "ua", "ub"} (ca/cb
    card points, ua/ub their u in the image) or None. Falloff (size/soft), gain,
    colour stay; sym halves size (two sides on the same distance)."""
    hard = {k: v for k, _l, v in LAMP_HARD_PRESETS}
    if kind in hard:
        # 0.44.4.9: hardness of a round lamp (stays round, only the edge changes)
        out = dict(lamp)
        if is_linear(lamp):
            out = preset_lamp(lamp, "round", ends, xsign)
        out["soft"] = _clamp(hard[kind], SOFT_LIM)
        return out
    if kind not in GRAD_PRESETS:
        raise ValueError("Preset is one of %s, got %r." % (", ".join(GRAD_PRESETS + tuple(hard)), kind))
    if kind == "round":
        # 0.44.4.8: round lamp in the middle of the gradient, same reach
        out = dict(lamp)
        if is_linear(lamp):
            e = ends_for(lamp, ends, xsign)
            ca, cb = e["ca"], e["cb"]
            out.update(x=0.5 * (ca[0] + cb[0]), y=0.5 * (ca[1] + cb[1]))
            out["size"] = _clamp(float(lamp.get("size", 0.7)), SIZE_LIM)
        out.update(shape=0.0, tilt=0.0)
        return out
    if is_round(lamp):
        lamp = dict(lamp, dir=0.0)                       # from round: horizontal in the image
        ends = None
    e = ends_for(lamp, ends, xsign)
    ca, cb = e["ca"], e["cb"]
    if e["ub"] < e["ua"]:
        ca, cb = cb, ca                                  # ca = left image end
    if kind == "rtl":
        ca, cb = cb, ca
    size = _linear_size(lamp)
    out = dict(lamp)
    if kind == "sym":
        out.update(x=0.5 * (ca[0] + cb[0]), y=0.5 * (ca[1] + cb[1]), shape=2.0,
                   size=_clamp(size * 0.5, SIZE_LIM))
    else:
        out.update(x=ca[0], y=ca[1], shape=1.0, size=_clamp(size, SIZE_LIM))
    out["dir"] = math.degrees(math.atan2(cb[1] - ca[1], cb[0] - ca[0]))
    return out


def ramp_flip(lamp, ends=None, xsign=1.0):
    """True: in the ramp s grows to the left (the bright end lies on the right
    in the image) -- the ramp shows left/right like the image."""
    if is_round(lamp):
        return False
    e = ends_for(lamp, ends, xsign)
    ux, uy = _dir(lamp)
    sa = (e["ca"][0] - float(lamp.get("x", 0.0))) * ux + (e["ca"][1] - float(lamp.get("y", 0.0))) * uy
    sb = (e["cb"][0] - float(lamp.get("x", 0.0))) * ux + (e["cb"][1] - float(lamp.get("y", 0.0))) * uy
    return (sb - sa) * (e["ub"] - e["ua"]) < 0.0


def preset_of(lamp, ends=None, xsign=1.0):
    """Which preset the lamp currently is ("ltr", "rtl", "sym") or None."""
    if not is_linear(lamp):
        sf = float(lamp.get("soft", 2.0))
        for k, _l, v in LAMP_HARD_PRESETS:                 # 0.44.4.9: hardness
            if abs(sf - v) <= LAMP_HARD_TOL * v:
                return k
        return None
    if is_sym(lamp):
        return "sym"
    return "rtl" if ramp_flip(lamp, ends, xsign) else "ltr"


def gradient_readout(lamp, floor):
    """Reach = 50 % point in % of the card (edge to edge = 2), soft =
    10 % to 50 % point, end in %."""
    sh, st = level_s(lamp, 0.5), level_s(lamp, 0.1)
    if is_round(lamp):                                     # 0.44.4.9: round lamp
        return "Size %d%% · edge %.1f× · end %d%%" % (int(round(50.0 * sh)), st / max(sh, 1e-6),
                                                     int(round(100.0 * _clamp(floor, (0.0, 1.0)))))
    return "Reach %d%% · soft %.1f× · end %d%%" % (int(round(50.0 * sh)), st / max(sh, 1e-6),
                                                 int(round(100.0 * _clamp(floor, (0.0, 1.0)))))


# ------------------------------------------------------------------ Spot
def _half(beam):
    return max(float(beam) * 0.5, 0.5)


def spot_value(beam, hardness, th):
    """Cone like qkCore.effect.illum_area: full up to half * hardness, then
    smoothstep up to the edge (half cone). th in degrees (scalar/array)."""
    half = _half(beam)
    inner = half * _clamp(hardness, HARD_LIM)
    th = np.abs(np.asarray(th, dtype=np.float64))
    k = np.clip((half - th) / max(half - inner, 1e-6), 0.0, 1.0)
    return k * k * (3.0 - 2.0 * k)


def spot_axis(beam):
    """Axis (0, degrees) of the ramp: cone center up to 30 % beyond the edge."""
    return 0.0, max(_half(beam) * 1.3, 5.0)


def spot_profile(beam, hardness, axis=None, n=SAMPLES):
    t0, t1 = axis or spot_axis(beam)
    th = np.linspace(t0, t1, int(n))
    v = spot_value(beam, hardness, th)
    return [(float(a), float(b)) for a, b in zip(th, v)]


def spot_handles(beam, hardness):
    """{"core": (degrees, 1), "edge": (degrees, 0), "level": (0, 1)}."""
    half = _half(beam)
    return {"core": (half * _clamp(hardness, HARD_LIM), 1.0), "edge": (half, 0.0), "level": (0.0, 1.0)}


def drag_core(beam, th):
    """Core handle at th (degrees) -> hardness = th / half cone."""
    return _clamp(max(float(th), 0.0) / _half(beam), HARD_LIM)


def drag_edge(th):
    """Edge handle at th (degrees) -> full cone (slBeam)."""
    return _clamp(2.0 * max(float(th), 0.0), BEAM_LIM)


def ev_of(intensity):
    """EV = log2(slIntensity); 0 or less -> lower limit."""
    try:
        i = float(intensity)
    except (TypeError, ValueError):
        return EV_LIM[0]
    if i <= 0.0:
        return EV_LIM[0]
    return _clamp(math.log2(i), EV_LIM)


def drag_level(ev0, dy_px, px_per_ev=EV_PX):
    """Level handle: up (dy < 0) = brighter, px_per_ev pixels per EV."""
    return _clamp(float(ev0) - float(dy_px) / max(float(px_per_ev), 1e-6), EV_LIM)


def wheel_hardness(hardness, steps):
    """Wheel over the curve: up = harder (+0.05 per notch)."""
    return _clamp(float(hardness) + WHEEL_HARD * float(steps), HARD_LIM)


def spot_preset(name):
    for key, _label, h in SPOT_PRESETS:
        if key == name:
            return h
    raise ValueError("Spot preset is one of %s, got %r." % (", ".join(p[0] for p in SPOT_PRESETS), name))


def spot_preset_of(hardness, tol=0.02):
    for key, _label, h in SPOT_PRESETS:
        if abs(float(hardness) - h) <= tol:
            return key
    return None


def spot_readout(beam, hardness, ev):
    return "Beam %.0f° · core %d%% · %+.1f EV" % (float(beam), int(round(100.0 * _clamp(hardness, HARD_LIM))),
                                                 float(ev))
