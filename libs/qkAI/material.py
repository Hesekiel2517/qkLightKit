# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Short material classes for the AI (KI-Konzept 3.1, 'Material vor Licht').

Input: the values read from an Octane material node (Universal, Glossy,
Diffuse, Metal, Specular ...): a dict with keys like albedo (float or rgb),
metallic, specular, roughness, transmission, opacity, node_type.
Output: a dict with the class and the few numbers that matter for light:
    class      glass | metal | glossy | matte | emissive | unknown
    tone       white | light | mid | dark | black (from the albedo luminance)
    color      rgb (0..1) when known
"""


def _lum(c):
    if isinstance(c, (int, float)):
        return float(c)
    try:
        r, g, b = (float(x) for x in c[:3])
    except (TypeError, ValueError):
        return None
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def tone(lum):
    if lum is None:
        return None
    if lum >= 0.8:
        return "white"
    if lum >= 0.5:
        return "light"
    if lum >= 0.2:
        return "mid"
    if lum >= 0.05:
        return "dark"
    return "black"


def classify(v):
    t = str(v.get("node_type") or "").lower()
    v = dict(v)
    for k in ("transmission", "metallic", "specular", "roughness", "opacity"):
        if k + "_rgb" in v:                    # a colour node on the pin wins over the value
            v[k] = _lum(v[k + "_rgb"])
    f = lambda k, d=0.0: float(v.get(k, d) if isinstance(v.get(k, d), (int, float)) else d)
    color = v.get("albedo_rgb") or v.get("albedo")
    lum = _lum(color) if color is not None else None
    if "emission" in t or v.get("emissive"):
        cls = "emissive"
    elif "specular" in t or f("transmission") > 0.5 or f("opacity", 1.0) < 0.5:
        cls = "glass"
    elif "metal" in t or f("metallic") > 0.5:
        cls = "metal"
    elif "glossy" in t or (f("specular") > 0.5 and f("roughness", 1.0) < 0.3):
        cls = "glossy"
    elif t:
        cls = "matte" if f("roughness", 1.0) >= 0.3 else "glossy"
    else:
        cls = "unknown"
    out = {"class": cls, "tone": tone(lum)}
    if isinstance(color, (tuple, list)):
        out["color"] = [round(float(x), 3) for x in color[:3]]
    for k in ("roughness", "metallic", "specular", "transmission"):
        if isinstance(v.get(k), (int, float)):
            out[k] = round(float(v[k]), 3)
    return out
