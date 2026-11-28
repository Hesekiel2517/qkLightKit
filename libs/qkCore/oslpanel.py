# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# libs/qkCore/oslpanel.py
#
# 0.54.0 fixtures as OSL (Leonard 24.11.: "make it standard. Could one also
# rebuild other lights like octabox, softbox, beauty dish with OSL?").
# Live facts (claude/qkLight_Fakten_OSL_Distribution.md, 24.11.): an OSL node
# on oc_distribution of an area light colors the light, transform("object", P)
# is the point on the light surface (metres, origin at the centre, x across,
# y up), transform("object", I) the ray direction. Caution: a local
# variable named v (or u) shadows the OSL global -- the shader then does not
# compile, Octane glows grey and reports nothing.
#
# One shader for all fixtures (softbox, strip, octabox, beauty dish):
#   surface   shape (rectangle, ellipse, octagon) and profile (diffusor falloff
#             to the edge, hotspot, deflector, bright ring, struts), normalised
#             to mean 1 over the light surface (Norm) -- the watts stay
#   lamps     + flags as qkScrim (lobe.card_factor, the same inputs)
#   direction honeycomb (Grid = full angle like slGridAngle) and focus (cos^n)
#             from I in the light's space (live 24.11.: in the distribution I carries
#             the direction; no projection input needed)
# The color is still done by the light (lightCol, Kelvin x gel via the driver):
# ColR/G/B stay 1. Size W/H (metres) comes from the driver (width/height).
# eval_panel recomputes everything in numpy (tests, Norm, preview).
# Profiles by experience, not measured from references -- compare with real
# photos later (Leonard 24.11.).

import math

import numpy as np

from . import oslscrim as OSC

SHADER = "qkPanel.osl"
LN2 = math.log(2.0)
OCTA_APOTHEM = math.cos(math.pi / 8.0)        # octagon with corners on the unit circle
FORMS = {"rect": 0.0, "ellipse": 1.0, "octagon": 2.0}

# name, default, short text (float only: the plugin attaches one cmOctaneFloat per input)
PANEL_INPUTS = (
    ("W", 1.0, "width of the light surface (m), from the driver"),
    ("H", 1.0, "height of the light surface (m), from the driver"),
    ("Form", 0.0, "0 rectangle, 1 ellipse, 2 octagon"),
    ("EdgeSoft", 0.02, "soft edge of the outline (part of the radius)"),
    ("EdgeFall", 0.0, "how much darker the diffusor gets at the edge (0..1)"),
    ("EdgeStart", 0.6, "where the falloff starts (part of the radius)"),
    ("Hot", 0.0, "extra brightness in the centre"),
    ("HotSize", 0.5, "radius of the hot centre (part of the radius)"),
    ("Defl", 0.0, "darkness of the centre deflector (beauty dish, 0..1)"),
    ("DeflR", 0.3, "radius of the deflector"),
    ("DeflSoft", 0.06, "soft edge of the deflector"),
    ("Ring", 0.0, "extra brightness of the bright ring"),
    ("RingR", 0.55, "radius of the bright ring"),
    ("RingW", 0.2, "width of the bright ring"),
    ("Ribs", 0.0, "number of struts (0 = none)"),
    ("RibW", 0.015, "half width of a strut (part of the radius)"),
    ("RibDark", 0.0, "darkness of the struts (0..1)"),
    ("RibOff", 22.5, "angle of the first strut (degrees)"),
    ("Norm", 1.0, "1 / mean brightness of the surface (keeps the watts)"),
    ("Grid", 0.0, "honeycomb grid: full beam angle in degrees (0 = no grid)"),
    ("GridSoft", 0.5, "softness of the grid edge (0..1)"),
    ("Focus", 0.0, "extra directivity: cos(angle)^Focus"),
)

# character per preset (Form follows the preset; W/H/Norm/Grid come from the light)
PRESETS = {
    "softbox": {"label": "Softbox", "Form": 0.0, "EdgeSoft": 0.015, "EdgeFall": 0.25, "EdgeStart": 0.55,
                "Hot": 0.12, "HotSize": 0.55},
    "strip": {"label": "Strip Box", "Form": 0.0, "EdgeSoft": 0.015, "EdgeFall": 0.2, "EdgeStart": 0.6,
              "Hot": 0.08, "HotSize": 0.6},
    "octabox": {"label": "Octabox", "Form": 2.0, "EdgeSoft": 0.015, "EdgeFall": 0.3, "EdgeStart": 0.5,
                "Hot": 0.15, "HotSize": 0.5, "Ribs": 8.0, "RibW": 0.008, "RibDark": 0.12, "RibOff": 22.5},
    "beautydish": {"label": "Beauty Dish", "Form": 1.0, "EdgeSoft": 0.02, "EdgeFall": 0.45, "EdgeStart": 0.78,
                   "Defl": 0.85, "DeflR": 0.32, "DeflSoft": 0.05, "Ring": 0.55, "RingR": 0.5, "RingW": 0.16,
                   "Focus": 1.5},
    "flat": {"label": "Flat Panel (even)", "Form": 0.0, "EdgeSoft": 0.005},
}
DEFAULT_BY_TYPE = {"softbox": "softbox", "strip": "strip", "octa": "octabox"}
GRID_CHOICES = ((0.0, "No Grid"), (80.0, "Grid 80°"), (60.0, "Grid 60°"), (40.0, "Grid 40°"),
                (20.0, "Grid 20°"))
OFF = "off"                                   # preset tag: fixture without OSL (lamp image as up to 0.53)


def panel_names():
    return [n for n, _d, _t in PANEL_INPUTS]


def input_names():
    return panel_names() + OSC.input_names()


def defaults():
    d = {n: v for n, v, _t in PANEL_INPUTS}
    d.update(OSC.defaults())
    d["ColR"] = d["ColG"] = d["ColB"] = 1.0
    return d


def preset_for(rig_type, wish=""):
    w = (wish or "").strip().lower()
    if w in PRESETS:
        return w
    return DEFAULT_BY_TYPE.get(rig_type, "softbox")


# ---------------------------------------------------------------- Shader
_PANEL_FUNCS = """
float qk_smooth(float a, float b, float x)
{
    if (b <= a)
        return (x >= b) ? 1.0 : 0.0;
    float t = clamp((x - a) / (b - a), 0.0, 1.0);
    return t * t * (3.0 - 2.0 * t);
}

float qk_rho(float x, float y, float form)
{
    float ax = abs(x);
    float ay = abs(y);
    if (form > 1.5)
        return max(max(ax, ay), (ax + ay) * %(isq2).15f) / %(apo).15f;
    if (form > 0.5)
        return hypot(x, y);
    return max(ax, ay);
}

float qk_profile(float x, float y, float kx, float ky, float Form, float EdgeSoft, float EdgeFall,
                 float EdgeStart, float Hot, float HotSize, float Defl, float DeflR, float DeflSoft,
                 float Ring, float RingR, float RingW, float Ribs, float RibW, float RibDark, float RibOff)
{
    float LN2 = 0.693147180559945;
    float rho = qk_rho(x, y, Form);
    float es = max(EdgeSoft, 0.0);
    float m = 0.0;
    float f = 1.0;
    if (Form < 0.5) {
        // rectangle: edge per axis, width relative to the short side (kx, ky <= 1)
        m = (1.0 - qk_smooth(1.0 - es * kx, 1.0, abs(x))) * (1.0 - qk_smooth(1.0 - es * ky, 1.0, abs(y)));
        f = (1.0 - EdgeFall * qk_smooth(1.0 - (1.0 - EdgeStart) * kx, 1.0, abs(x)))
          * (1.0 - EdgeFall * qk_smooth(1.0 - (1.0 - EdgeStart) * ky, 1.0, abs(y)));
        rho = hypot(x, y);
    } else {
        m = 1.0 - qk_smooth(1.0 - es, 1.0, rho);
        f = 1.0 - EdgeFall * qk_smooth(EdgeStart, 1.0, rho);
    }
    if (m <= 0.0)
        return 0.0;
    if (Hot != 0.0)
        f += Hot * exp(-LN2 * pow(rho / max(HotSize, 0.001), 2.0));
    if (Ring != 0.0)
        f += Ring * exp(-LN2 * pow((rho - RingR) / max(RingW, 0.001), 2.0));
    if (Defl > 0.0)
        f *= 1.0 - Defl * (1.0 - qk_smooth(DeflR - DeflSoft, DeflR + DeflSoft, rho));
    if (Ribs >= 1.0 && RibDark > 0.0) {
        float n = floor(Ribs + 0.5);
        float seg = 2.0 * M_PI / n;
        float a = atan2(y, x) - radians(RibOff);
        float d = abs(a - seg * floor(a / seg + 0.5));
        float w = qk_smooth(RibW, 2.0 * RibW, rho * d);
        f *= 1.0 - RibDark * (1.0 - w) * qk_smooth(0.08, 0.2, rho);
    }
    return max(f, 0.0) * m;
}
"""


def panel_shader():
    lines = [
        "// qkLight Panel -- generated by qkCore/oslpanel.py (do not edit by hand)",
        "// One OSL texture for the kit's area lights in oc_distribution: surface shape and",
        "// profile (softbox, strip, octabox, beauty dish), lamps and flags (as qkScrim),",
        "// honeycomb grid and focus over the spherical projection.",
        OSC._FUNCS % {"pnum": OSC.lobe._P_NUM, "throw": OSC.lobe.SPOT_THROW},
        _PANEL_FUNCS % {"isq2": 1.0 / math.sqrt(2.0), "apo": OCTA_APOTHEM},
        "shader qkPanel(",
    ]
    d = defaults()
    params = ["    float %s = %r" % (n, float(d[n])) for n in input_names()]
    params.append("    output color Out = 0")
    lines.append(",\n".join(params))
    lines.append(")\n{")
    lines += [
        '    point q = transform("object", P);',
        "    float hw = max(W * 0.5, 1e-6);",
        "    float hh = max(H * 0.5, 1e-6);",
        "    float x = q[0] / hw;",
        "    float y = q[1] / hh;",
        "    if (FlipU > 0.5) x = -x;",
        "    if (FlipV > 0.5) y = -y;",
        "    float mn = min(hw, hh);",
        "    float f = qk_profile(x, y, mn / hw, mn / hh, Form, EdgeSoft, EdgeFall, EdgeStart, Hot, HotSize,",
        "                         Defl, DeflR, DeflSoft, Ring, RingR, RingW, Ribs, RibW, RibDark, RibOff) * Norm;",
        "    if (f > 0.0 && (Grid > 0.0 || Focus > 0.0)) {",
        "        // ray direction in the light's space (live 24.11.: I carries it in the",
        "        // distribution); emission axis = local Z axis",
        '        vector dd = normalize(transform("object", I));',
        "        float theta = degrees(acos(clamp(abs(dd[2]), 0.0, 1.0)));   // angle to the axis (degrees)",
        "        if (Focus > 0.0)",
        "            f *= pow(max(cos(radians(theta)), 0.0), Focus);",
        "        if (Grid > 0.0) {",
        "            float h = 0.5 * Grid;",
        "            float w = max(GridSoft, 0.02) * h;",
        "            f *= 1.0 - qk_smooth(h - w, h + w, theta);",
        "        }",
        "    }",
        "    color c = color(f, f, f);",
        "    float mx = clamp(Mix, 0.0, 1.0);",
        "    if (mx > 0.0) {",
        "        color acc = color(0.0, 0.0, 0.0);",
    ]
    for k in range(1, OSC.N_SPOTS + 1):
        n = lambda key: OSC.spot_name(k, key)  # noqa: E731
        lines.append("        if (%s != 0.0)" % n("Gain"))
        lines.append("            acc += qk_spot(x, y, %s, %s, %s, %s, %s, %s, %s) * %s * color(%s, %s, %s);"
                     % (n("X"), n("Y"), n("Size"), n("Soft"), n("Tilt"), n("Dir"), n("Shape"),
                        n("Gain"), n("R"), n("G"), n("B")))
    lines.append("        c *= (1.0 - mx) + mx * acc;")
    lines.append("    }")
    for k in range(1, OSC.N_FLAGS + 1):
        n = lambda key: OSC.flag_name(k, key)  # noqa: E731
        lines.append("    if (%s > 0.0)" % n("Dens"))
        lines.append("        c *= qk_flag(x, y, %s, %s, %s, %s, %s);"
                     % (n("X"), n("Y"), n("Size"), n("Soft"), n("Dens")))
    lines.append("    Out = c * color(ColR, ColG, ColB);")
    lines.append("}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- numpy twin
def _smooth(a, b, x):
    x = np.asarray(x, dtype=np.float64)
    if b <= a:
        return (x >= b).astype(np.float64)
    t = np.clip((x - a) / (b - a), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def rho(x, y, form):
    ax, ay = np.abs(np.asarray(x, dtype=np.float64)), np.abs(np.asarray(y, dtype=np.float64))
    if form > 1.5:
        return np.maximum(np.maximum(ax, ay), (ax + ay) / math.sqrt(2.0)) / OCTA_APOTHEM
    if form > 0.5:
        return np.hypot(ax, ay)
    return np.maximum(ax, ay)


def aspect(v):
    """(kx, ky): short side / side (rectangle edge at equal width)."""
    hw, hh = max(0.5 * float(v["W"]), 1e-6), max(0.5 * float(v["H"]), 1e-6)
    mn = min(hw, hh)
    return mn / hw, mn / hh


def profile(v, x, y):
    """Surface profile without Norm (like qk_profile)."""
    g = lambda k: float(v[k])  # noqa: E731
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    es = max(g("EdgeSoft"), 0.0)
    if g("Form") < 0.5:
        kx, ky = aspect(v)
        ax, ay = np.abs(x), np.abs(y)
        m = (1.0 - _smooth(1.0 - es * kx, 1.0, ax)) * (1.0 - _smooth(1.0 - es * ky, 1.0, ay))
        st = 1.0 - g("EdgeStart")
        f = (1.0 - g("EdgeFall") * _smooth(1.0 - st * kx, 1.0, ax)) \
            * (1.0 - g("EdgeFall") * _smooth(1.0 - st * ky, 1.0, ay))
        r = np.hypot(x, y)
    else:
        r = rho(x, y, g("Form"))
        m = 1.0 - _smooth(1.0 - es, 1.0, r)
        f = 1.0 - g("EdgeFall") * _smooth(g("EdgeStart"), 1.0, r)
    if g("Hot") != 0.0:
        f = f + g("Hot") * np.exp(-LN2 * (r / max(g("HotSize"), 1e-3)) ** 2)
    if g("Ring") != 0.0:
        f = f + g("Ring") * np.exp(-LN2 * ((r - g("RingR")) / max(g("RingW"), 1e-3)) ** 2)
    if g("Defl") > 0.0:
        f = f * (1.0 - g("Defl") * (1.0 - _smooth(g("DeflR") - g("DeflSoft"), g("DeflR") + g("DeflSoft"), r)))
    if g("Ribs") >= 1.0 and g("RibDark") > 0.0:
        n = math.floor(g("Ribs") + 0.5)
        seg = 2.0 * math.pi / n
        a = np.arctan2(y, x) - math.radians(g("RibOff"))
        d = np.abs(a - seg * np.floor(a / seg + 0.5))
        w = _smooth(g("RibW"), 2.0 * g("RibW"), r * d)
        f = f * (1.0 - g("RibDark") * (1.0 - w) * _smooth(0.08, 0.2, r))
    return np.maximum(f, 0.0) * np.where(m > 0.0, m, 0.0)


def angular(v, theta_deg):
    th = np.clip(np.asarray(theta_deg, dtype=np.float64), 0.0, 180.0)
    a = np.ones_like(th)
    if float(v["Focus"]) > 0.0:
        a = a * np.maximum(np.cos(np.radians(th)), 0.0) ** float(v["Focus"])
    if float(v["Grid"]) > 0.0:
        h = 0.5 * float(v["Grid"])
        w = max(float(v["GridSoft"]), 0.02) * h
        a = a * (1.0 - _smooth(h - w, h + w, th))
    return a


def emitter_mask(x, y, light_shape):
    """Where the Modo light itself emits: rectangle fully, ellipse inside the circle."""
    if str(light_shape).lower().startswith("ellip"):
        return (np.hypot(x, y) <= 1.0).astype(np.float64)
    return np.ones(np.broadcast(np.asarray(x), np.asarray(y)).shape, dtype=np.float64)


def norm_for(v, light_shape="rectangle", n=161):
    """1 / mean brightness of the profile over the light surface (the watts
    of the fixture stay, as before with the even surface)."""
    s = (np.arange(n) + 0.5) / n * 2.0 - 1.0
    x, y = np.meshgrid(s, s)
    em = emitter_mask(x, y, light_shape)
    f = profile(v, x, y) * em
    area = float(em.sum())
    mean = float(f.sum()) / max(area, 1.0)
    return 1.0 / mean if mean > 1e-6 else 1.0


def eval_panel(vals, x, y, theta_deg=None):
    """(..., 3) like the shader at card coordinates x, y (after flip) and the
    angle to the emission axis (degrees, optional)."""
    v = defaults()
    v.update(vals)
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    f = profile(v, x, y) * float(v["Norm"])
    if theta_deg is not None and (float(v["Grid"]) > 0.0 or float(v["Focus"]) > 0.0):
        f = f * angular(v, theta_deg)
    lamps = OSC.eval_scrim(dict(vals, ColR=1.0, ColG=1.0, ColB=1.0), x, y)
    col = np.array([float(v["ColR"]), float(v["ColG"]), float(v["ColB"])])
    return f[..., None] * lamps * col


def object_to_card(qx, qy, w, h, flip_u=True, flip_v=False):
    """Object space of the light (metres) -> card coordinates (as in the shader)."""
    x = np.asarray(qx, dtype=np.float64) / max(0.5 * w, 1e-6)
    y = np.asarray(qy, dtype=np.float64) / max(0.5 * h, 1e-6)
    return (-x if flip_u else x), (-y if flip_v else y)


# ---------------------------------------------------------------- Values
def panel_values(light, preset, light_shape="rectangle", grid=0.0, grid_soft=0.5, size=(1.0, 1.0),
                 flip_u=True):
    """All input values of a fixture. light: lobe parameters (spot_params_of),
    None = without lamps/flags. grid: full angle (0 = off)."""
    v = defaults()
    if light is not None:
        v.update(OSC.scrim_values(light, col=(1.0, 1.0, 1.0), flip_u=flip_u))
    else:
        v["FlipU"] = 1.0 if flip_u else 0.0
    pr = PRESETS.get(preset) or PRESETS["softbox"]
    for k, val in pr.items():
        if k != "label":
            v[k] = float(val)
    v["W"], v["H"] = float(size[0]), float(size[1])
    v["Grid"] = float(min(max(grid, 0.0), 179.0)) if grid else 0.0
    v["GridSoft"] = float(min(max(grid_soft, 0.0), 1.0))
    v["Norm"] = norm_for(v, light_shape)
    return v


def supported(light):
    return light is None or OSC.supported(light)
