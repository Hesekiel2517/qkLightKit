# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Which part of a Light lives in rig channels and which in the tag.

Rule: a value that is a channel is stored ONLY in the channel (so Modo's
animation, passes and undo own it); everything else is JSON in the rig's
tag (codec.TAG_LIGHT). Reading = tag, then channels on top; writing =
split. No value is stored twice.

CHANNELS: (model path, channel(s), kind)
    path   "size", "place.az", "pin.p", ... (dot = part.field)
    kind   float | int | bool | type | affects | mode | looks (bit mask) |
           vec3 (three channels)
"""

from .fields import Issues
from .light import AFFECTS, MODES, TYPES, looks_from_mask, looks_mask

CHANNELS = (
    ("place.az",        "slAzimuth",   "float"),
    ("place.el",        "slElevation", "float"),
    ("place.dist",      "slDistance",  "float"),
    ("place.aim_yaw",   "slAimYaw",    "float"),     # 0.43.5
    ("place.aim_pitch", "slAimPitch",  "float"),     # 0.43.5
    ("place.mode",      "slPlaceMode", "mode"),      # 0.43.5: 0 orbit, 1 target, 2 free
    ("size",            "slSize",      "float"),
    ("stretch",         "slStretch",   "float"),
    ("rot",             "slRotation",  "float"),
    ("hardness",        "slHardness",  "float"),
    ("feather",         "slFeather",   "float"),
    ("intensity",       "slIntensity", "float"),
    ("kelvin",          "slKelvin",    "float"),
    ("use_kelvin",      "slUseKelvin", "bool"),
    ("solo",            "slSolo",      "bool"),
    ("mute",            "slMute",      "bool"),
    ("group",           "slGroup",     "int"),
    ("type",            "slType",      "type"),
    ("beam",            "slBeam",      "float"),
    ("affects",         "slVisMode",   "affects"),
    ("lamp_mix",        "slSpotMix",   "float"),
    ("gel",             ("slTintR", "slTintG", "slTintB"), "vec3"),
    ("pin.strength",    "slPinStrength", "float"),
    ("pin.p",           ("slPinPX", "slPinPY", "slPinPZ"), "vec3"),
    ("pin.n",           ("slPinNX", "slPinNY", "slPinNZ"), "vec3"),
    ("grid.on",         "slGrid",      "bool"),      # 0.43.5: honeycomb
    ("grid.angle",      "slGridAngle", "float"),
    ("grid.softness",   "slGridSoft",  "float"),
    ("looks",           "slLooks",     "looks"),     # 0.43.6: bit k = in look k, -1 = all looks
)

# Channels written by the builder from the model, never read back as
# model values (derived): gate (solo/mute/looks), target switch (follows
# place.mode), light position for the target driver.
DERIVED = ("slGate", "slTgOn", "slLPX", "slLPY", "slLPZ")

# Channels of 0.42 that the model replaces: lamp 1 (removed from the rig
# package in 0.43.2, read only from old rigs) and the pin eye (still a
# channel until the builder moves it into the tag).
LEGACY = ("slSpotSize", "slSpotSoft", "slSpotX", "slSpotY", "slSpotTilt",
          "slSpotTiltDir", "slSpotGain", "slSpotColR", "slSpotColG", "slSpotColB",
          "slPinSet", "slPinEX", "slPinEY", "slPinEZ")


def channel_names():
    out = []
    for _p, ch, _k in CHANNELS:
        out.extend(ch if isinstance(ch, tuple) else (ch,))
    return tuple(out)


def strip(d):
    """Remove the channel-backed fields from a light dict (in place) --
    the tag keeps only what no channel holds."""
    for path, _c, _k in CHANNELS:
        parts = path.split(".")
        if len(parts) == 1:
            d.pop(parts[0], None)
        elif isinstance(d.get(parts[0]), dict):
            d[parts[0]].pop(parts[1], None)
    return d


def _get(light, path):
    obj = light
    parts = path.split(".")
    for p in parts[:-1]:
        obj = getattr(obj, p)
    return getattr(obj, parts[-1])


def _set(light, path, value, issues):
    parts = path.split(".")
    if len(parts) == 1:
        light.set(parts[0], value, issues)
        return
    rec = getattr(light, parts[0])
    for i in rec.set(parts[1], value):
        issues.append(i)


def to_channels(light):
    """{channel: value} for everything channel-backed."""
    out = {}
    for path, ch, kind in CHANNELS:
        v = _get(light, path)
        if kind == "vec3":
            for name, x in zip(ch, v):
                out[name] = float(x)
        elif kind == "type":
            out[ch] = TYPES.index(v)
        elif kind == "affects":
            out[ch] = AFFECTS.index(v)
        elif kind == "mode":
            out[ch] = MODES.index(v)
        elif kind == "looks":
            out[ch] = looks_mask(v)
        elif kind == "bool":
            out[ch] = 1 if v else 0
        elif kind == "int":
            out[ch] = int(v)
        else:
            out[ch] = float(v)
    return out


def apply_channels(light, values, issues=None):
    """Overlay channel values (dict channel -> value, as read from the
    scene) onto a light. Missing channels keep the light's value."""
    issues = Issues() if issues is None else issues
    for path, ch, kind in CHANNELS:
        if kind == "vec3":
            if all(n in values for n in ch):
                _set(light, path, tuple(values[n] for n in ch), issues)
            continue
        if ch not in values:
            continue
        v = values[ch]
        if kind == "type":
            try:
                v = TYPES[int(v)]
            except (TypeError, ValueError, IndexError):
                issues.add("channels", "%s %r invalid" % (ch, v))
                continue
        elif kind == "affects":
            try:
                v = AFFECTS[max(0, min(len(AFFECTS) - 1, int(v)))]
            except (TypeError, ValueError):
                continue
        elif kind == "mode":
            try:
                v = MODES[max(0, min(len(MODES) - 1, int(v)))]
            except (TypeError, ValueError):
                continue
        elif kind == "looks":
            try:
                v = looks_from_mask(v)
            except (TypeError, ValueError):
                issues.add("channels", "%s %r invalid" % (ch, v))
                continue
        _set(light, path, v, issues)
    return issues
