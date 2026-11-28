# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""0.46.0 Light sets (Leonard 2026-11-05: presets, per pass, versions).

Pure part: the "capture" of one kit light (what studio_build.duplicate
copies: rig channels, tags, pivot, target, Octane light channels, free
rotation) and the mapping of a capture from the scene it was saved in to
the scene it is loaded into -- "camera + product" (Leonard):

    p' = C1 + k * R(dyaw) * (p - C0)

    C0, C1   product centre when saving / loading
    k        product size ratio (size1 / size0; 1 when unknown)
    dyaw     heading of the render camera around the vertical axis,
             seen from the product (az of eye - C), loading minus saving

Directions turn with R(dyaw), so the azimuth of every light grows by
dyaw; elevations, angular sizes, lamps, colours stay. Distances scale
with k. A capture is a plain dict (JSON-able).
"""

import json
import math

KIND = "qkLight.lightset"
SCHEMA = 1
EXT = ".qkls"

POS_CHANS = (("slLPX", "slLPY", "slLPZ"), ("slPinPX", "slPinPY", "slPinPZ"),
             ("slPinEX", "slPinEY", "slPinEZ"))
DIR_CHANS = (("slPinNX", "slPinNY", "slPinNZ"),)
# tags a preset leaves out: SLKI = intent of the click that placed the light
# (image coordinates of the old scene), SLKM = light linking (mesh idents
# of the old scene)
PRESET_DROP_TAGS = ("SLKI", "SLKM")


def wrap180(a):
    a = (float(a) + 180.0) % 360.0 - 180.0
    return 180.0 if a == -180.0 else a


def rot_y(v, deg):
    """Turn v about +Y so that its azimuth (atan2(x, z)) grows by deg."""
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    x, y, z = (float(t) for t in v)
    return (x * c + z * s, y, -x * s + z * c)


def heading(eye, centre, back=None):
    """Azimuth (deg) of the camera seen from the product. Looking straight
    down, eye - centre has no horizontal part: then the camera's back axis
    (camera +Z, towards the viewer) projected on the floor is used."""
    d = [float(eye[i]) - float(centre[i]) for i in range(3)]
    if math.hypot(d[0], d[2]) < 0.05 * max(1e-9, math.sqrt(sum(t * t for t in d))) and back is not None:
        d = [float(t) for t in back]
    if abs(d[0]) < 1e-12 and abs(d[2]) < 1e-12:
        return 0.0
    return math.degrees(math.atan2(d[0], d[2]))


def frame(centre, size, eye, back=None):
    return {"C": [float(v) for v in centre], "size": float(size or 0.0),
            "heading": round(heading(eye, centre, back) if eye is not None else 0.0, 6)}


def mapping(f0, f1):
    """Map from frame f0 (saved) to f1 (loading)."""
    s0, s1 = float(f0.get("size") or 0.0), float(f1.get("size") or 0.0)
    k = s1 / s0 if s0 > 1e-9 and s1 > 1e-9 else 1.0
    return {"C0": list(f0["C"]), "C1": list(f1["C"]), "k": k,
            "dyaw": wrap180(float(f1.get("heading", 0.0)) - float(f0.get("heading", 0.0)))}


def map_point(p, M):
    q = rot_y([float(p[i]) - M["C0"][i] for i in range(3)], M["dyaw"])
    return [M["C1"][i] + M["k"] * q[i] for i in range(3)]


def map_dir(n, M):
    return list(rot_y(n, M["dyaw"]))


def _map_scrim(d, M):
    d = dict(d)
    for key in ("c", "o"):
        if d.get(key) is not None:
            d[key] = map_point(d[key], M)
    for key in ("n", "e1"):
        if d.get(key) is not None:
            d[key] = map_dir(d[key], M)
    if d.get("rect"):
        d["rect"] = [float(v) * M["k"] for v in d["rect"]]
    return d


def _map_tag(tag, text, M):
    """Model tag QKL1 / scrim tag QKSP: the scrim plane lies in the world."""
    if tag not in ("QKL1", "QKSP") or not text:
        return text
    try:
        d = json.loads(text)
    except ValueError:
        return text
    if tag == "QKSP" and isinstance(d, dict):
        return json.dumps(_map_scrim(d, M), separators=(",", ":"), sort_keys=True)
    light = d.get("light") if isinstance(d, dict) else None
    if isinstance(light, dict) and isinstance(light.get("scrim"), dict):
        light = dict(light, scrim=_map_scrim(light["scrim"], M))
        d = dict(d, light=light)
        return json.dumps(d, separators=(",", ":"), sort_keys=True)
    return text


def map_capture(cap, M, preset=True):
    """New capture with every world-bound value mapped."""
    out = json.loads(json.dumps(cap))
    ch = out.setdefault("chans", {})
    if out.get("pivot") is not None:
        out["pivot"] = map_point(out["pivot"], M)
    if out.get("target") is not None:
        out["target"] = map_point(out["target"], M)
    for names in POS_CHANS:
        if all(n in ch for n in names):
            for n, v in zip(names, map_point([ch[n] for n in names], M)):
                ch[n] = v
    for names in DIR_CHANS:
        if all(n in ch for n in names):
            for n, v in zip(names, map_dir([ch[n] for n in names], M)):
                ch[n] = v
    if "slAzimuth" in ch:
        ch["slAzimuth"] = wrap180(float(ch["slAzimuth"]) + M["dyaw"])
    if "slDistance" in ch and out.get("type") != "kugel":
        # 0.46.3: HDR lights sit on the studio sphere (direction only) --
        # their slDistance stays, otherwise a value without effect would scale.
        ch["slDistance"] = float(ch["slDistance"]) * M["k"]
    if out.get("free_rot"):
        r = list(out["free_rot"])
        r[1] = float(r[1]) + math.radians(M["dyaw"])
        out["free_rot"] = r
    tags = dict(out.get("tags") or {})
    for t in list(tags):
        if preset and t in PRESET_DROP_TAGS:
            tags.pop(t)
        else:
            tags[t] = _map_tag(t, tags[t], M)
    out["tags"] = tags
    return out


def preset_doc(name, look_name, frame_, caps, saved="", kit=""):
    return {"qkl": SCHEMA, "kind": KIND, "name": name, "look": look_name, "saved": saved, "kit": kit,
            "frame": frame_, "lights": list(caps)}


def read_preset(text):
    d = json.loads(text)
    if not isinstance(d, dict) or d.get("kind") != KIND:
        raise ValueError("Not a qkLight light set.")
    if int(d.get("qkl", 0)) > SCHEMA:
        raise ValueError("Light set from a newer kit (schema %s)." % d.get("qkl"))
    if not d.get("lights"):
        raise ValueError("The light set has no lights.")
    return d


def safe_name(name):
    keep = "".join(c if (c.isalnum() or c in " _-.") else "_" for c in (name or "").strip())
    return keep.strip(" .") or "Light Set"
