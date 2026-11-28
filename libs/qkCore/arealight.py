# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Light types and the maths that turns rig channels into a Modo area light.

Two kinds of studio light live side by side (v0.5):
    kugel   an emission lobe on the canvas sphere: wrap-around reflections,
            no shadows of its own (baked lat-long HDR)
    area    a real Modo area light (Octane picks it up): softbox, strip,
            octa, spot. Illuminates, casts shadows, shows as a card in
            reflections.

Area rig layout (all lengths in metres, angles in degrees in the channels):
    Rig locator  (package qkLight)   sits at the pivot -- the point on the
                                     product the light is aimed at.
                                     rot.Y = azimuth, rot.X = -elevation,
                                     order ZXY  ->  local +Z = kit direction
                                     D = (cos el sin az, sin el, cos el cos az)
                                     (LIVE verified 2026-10-07).
      Area light (child)             local position (0, 0, distance), so it
                                     looks back along its -Z onto the pivot;
                                     rot.Z = slRotation (roll of the card).

No Modo, no Qt here -- unit tested.
"""

import math

from . import photometry as PH

# index = slType channel value
TYPES = ("kugel", "softbox", "strip", "octa", "spot")
LABELS = ("HDR Light", "Softbox", "Strip", "Octa", "Spot")
AREA_TYPES = TYPES[1:]

# Modo area light "shape" channel per type
SHAPE = {"softbox": "rectangle", "strip": "rectangle", "octa": "ellipse", "spot": "ellipse"}

# Defaults a new light of each type starts with (rig channels)
DEFAULTS = {
    "kugel":   {},
    # Levels from the test renders 2026-10-28 (Octane, camera exposure 1):
    # 8 (= 3 EV) exposes a white cube cleanly, 32 clips.
    "softbox": {"slSize": 25.0, "slStretch": 1.33, "slIntensity": 8.0},
    "strip":   {"slSize": 40.0, "slStretch": 0.2,  "slIntensity": 8.0},
    "octa":    {"slSize": 30.0, "slStretch": 1.0,  "slIntensity": 8.0},
    "spot":    {"slSize": 6.0,  "slStretch": 1.0,  "slIntensity": 32.0,
                "slBeam": 30.0, "slHardness": 0.6},
}

MAX_SIZE = 170.0        # degrees; tan() explodes at 180
MIN_DIST = 0.01         # metres


def type_name(index):
    try:
        return TYPES[int(index)]
    except (ValueError, IndexError, TypeError):
        return "kugel"


def type_index(name):
    name = str(name).strip().lower()
    return TYPES.index(name) if name in TYPES else 0


def is_area(index_or_name):
    n = index_or_name if isinstance(index_or_name, str) else type_name(index_or_name)
    return n in AREA_TYPES


def card_size(size_deg, stretch, dist):
    """(width, height) in metres of a card that covers `size_deg` (its
    height, seen from the pivot) at `dist`. width = height * stretch."""
    size = min(max(float(size_deg), 0.0), MAX_SIZE)
    h = 2.0 * max(float(dist), MIN_DIST) * math.tan(math.radians(size) * 0.5)
    return max(h * max(float(stretch), 0.01), 1.0e-4), max(h, 1.0e-4)


def card_angle(width, height, dist):
    """Inverse of card_size: (size_deg, stretch) of a card width x height
    seen from dist (0.43.9, adopt)."""
    h = max(float(height), 1.0e-4)
    d = max(float(dist), MIN_DIST)
    return math.degrees(2.0 * math.atan(h / (2.0 * d))), max(float(width), 1.0e-4) / h


SIZE_RANGE = (0.5, 90.0)       # degrees, like the slSize channel


def size_seen_from(size_deg, d_old, d_new, size_range=SIZE_RANGE):
    """0.44.4.4 (Leonard: "change the distance while scrolling, as in the studio
    editor -- the light adapts its size so brightness and
    reflection stay identical"): a light that moves away from a point
    from d_old to d_new should look the same size from there. slSize
    applies from the reference point (slDistance); if that distance stays (Free:
    the reference point moves along), the card grows by d_new / d_old. Returns the
    new angle (clamped to size_range)."""
    t = math.tan(math.radians(min(max(float(size_deg), 0.0), MAX_SIZE)) * 0.5)
    f = max(float(d_new), MIN_DIST) / max(float(d_old), MIN_DIST)
    s = math.degrees(2.0 * math.atan(t * f))
    return min(max(s, float(size_range[0])), float(size_range[1]))


ADOPT_SIZE = (0.6, 80.0)       # degrees, inside the rig range 0.5..90
ADOPT_STRETCH = (0.1, 10.0)


def adopt_values(pos, z, width, height, radiance, color, shape, ref_point):
    """Kit values for a foreign area light (0.43.9, adopt): its world
    position pos, unit z axis (it shines along -z), card width/height in
    metres, radiance, light colour, shape name, and ref_point (product
    centre) for the size reference distance.
    Returns dict type, dist, size, stretch, intensity, tint, notes."""
    from . import vec
    h = max(float(height), 1.0e-4)
    fwd = vec.scale(vec.norm(z), -1.0)
    d = vec.dot(vec.sub(ref_point, pos), fwd)
    if not d > 0.05:
        d = max(vec.dist(ref_point, pos), 0.05)
    lo, hi = ADOPT_SIZE
    d = min(max(d, h / (2.0 * math.tan(math.radians(hi) * 0.5))),
            h / (2.0 * math.tan(math.radians(lo) * 0.5)))
    d = max(d, MIN_DIST)
    size, stretch = card_angle(width, height, d)
    notes = []
    s0, s1 = ADOPT_STRETCH
    if not s0 <= stretch <= s1:
        notes.append("aspect %.2f outside the kit range %.1f..%.0f -- clamped" % (stretch, s0, s1))
        stretch = min(max(stretch, s0), s1)
    col = tuple(max(0.0, float(c)) for c in color)
    cmax = max(col)
    tint = tuple(c / cmax for c in col) if cmax > 0 else (1.0, 1.0, 1.0)
    sh = str(shape).strip().lower()
    ltype = "softbox" if sh.startswith("rect") or sh in ("0", "") else "octa"
    return {"type": ltype, "dist": d, "size": size, "stretch": stretch,
            "intensity": max(0.0, float(radiance)) * (cmax if cmax > 0 else 1.0), "tint": tint,
            "notes": notes}


def gate(solo, mute, any_solo):
    """1 when the light contributes (same rule as the canvas lobes)."""
    return 0.0 if mute or (any_solo and not solo) else 1.0


def area_values(az, el, dist, size, stretch, rotation, intensity,
                kelvin, use_kelvin, gate_value, beam=30.0, hardness=0.6,
                tint=(1.0, 1.0, 1.0)):
    """Everything the driver writes, from the rig channels.
    Angles out in DEGREES (rot*) -- the caller converts where a channel
    wants radians."""
    w, h = card_size(size, stretch, dist)
    rgb = PH.kelvin_rgb_wb(kelvin) if use_kelvin else (1.0, 1.0, 1.0)
    rgb = tuple(max(0.0, float(c)) * float(t) for c, t in zip(rgb, tint))   # 0.14: colour filter
    return {
        "rotX": -float(el),
        "rotY": float(az),
        "rotZ": float(rotation),
        "posZ": max(float(dist), MIN_DIST),
        "width": w,
        "height": h,
        "radiance": max(0.0, float(intensity)) * max(0.0, min(1.0, float(gate_value))),
        "colR": rgb[0], "colG": rgb[1], "colB": rgb[2],
        # Spot: Octane spotlight distribution 'coneAngle' in DEGREES
        # (LIVE 2026-10-28; oc_coneWidth on the light has no effect)
        "cone": min(max(float(beam), 1.0), 179.0),
        "hard": min(max(float(hardness), 0.0), 1.0),
    }


NEAR_FACTOR = 2.0       # 0.44.3.14 Near: distance = 2 x size of the clicked object
NEAR_MIN = 0.15         # ... but at least 15 cm
NEAR_KEEP = 0.85        # in front of an obstacle: this fraction of the way to it


def near_distance(size, far, factor=NEAR_FACTOR, min_dist=NEAR_MIN, obstacle=None, skip=0.0):
    """0.44.3.14 (Leonard: "in a product shot the lights are usually close
    to the product, now they are always created far away"): distance of new
    lights in Near mode. size = diagonal of the clicked object (None/0:
    unknown -> far), far = distance as before (limit: studio sphere).
    obstacle = distance of the first hit on the ray from the pivot to the
    light (None = free); hits closer than skip (the object itself) do not
    count."""
    far = max(float(far), MIN_DIST)
    if not size or size <= 0.0:
        return far
    d = min(far, max(float(min_dist), float(factor) * float(size)))
    if obstacle is not None and float(skip) < float(obstacle) < d:
        d = max(float(skip), NEAR_KEEP * float(obstacle), MIN_DIST)
    return max(d, MIN_DIST)


def default_distance(p, d, c, r, frac=0.6, fallback=0.5):
    """Distance from pivot p along unit d that keeps the card well inside
    the canvas sphere (c, r): frac of the way to the sphere."""
    from . import placement as PL
    from . import vec
    s = PL.sphere_exit(p, d, c, r)
    if s is None:
        return max(fallback * r, MIN_DIST)
    return max(frac * vec.length(vec.sub(s, p)), MIN_DIST)
