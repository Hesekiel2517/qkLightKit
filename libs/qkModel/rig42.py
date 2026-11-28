# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Read a 0.42 rig (channels + tags) into a Light. Pure; the Modo side
(qkLight_lx.scene_model) collects the raw values.

Inputs
    chans    {channel name: value} of the rig locator (slAzimuth, ...)
    tags     {tag id: text} of the rig locator: SLKZ lamps 2-6, QKFL flags,
             QKSP scrim plane, SLKI intent, SLKO order, SLKQ target ident
    pivot    world position of the rig locator
    target   world position of the target item (None when missing)
    cards    [dict] QKFC tags of the flag cards of this light, each with
             "item" = the card mesh

Model tag: since 0.43.2 the lamps, the flags on the light and the scrim
plane live in the model tag QKL1 (`light.lamps/flags/scrim`, TAG_PARTS);
rigs without those parts are read from their 0.42 tags (SLKZ + lamp 1
channels, QKFL, QKSP). Lamps (lamps_from; lamp_mix = channel slSpotMix):
    slSpotMix > 0     lamps = [lamp 1 from channels] + SLKZ, lamp_mix = mix
    slSpotMix <= 0    no lamps (0.42 rendered none; lamps 2-6 that were
                      left in SLKZ are dropped and reported, review 1.7 #7)

Other mapping rules (0.42 -> model)
    slTgOn + target   mode "target", pos = slLP*, target = target position
    slTgOn, no target mode "orbit" (as 0.42 did), reported
    slPinSet 0        pin.eye None (pin has no effect, as in 0.42)
    SLKI brush        "licht" -> illuminate, "spot" -> spot
"""

import json

from qkCore import placement as PL

from . import channels as CH
from . import pose as P
from .fields import Issues
from .light import (TYPES, FlagCard, Intent, Lamp, Light, ScrimPlane)

TAG_LAMPS = "SLKZ"
TAG_FLAGS = "QKFL"
TAG_SCRIM = "QKSP"
TAG_INTENT = "SLKI"
TAG_ORDER = "SLKO"
TAG_TARGET = "SLKQ"
TAG_CARD = "QKFC"
TAG_MODEL = "QKL1"          # qkModel.codec.TAG_LIGHT
TAGS = (TAG_MODEL, TAG_LAMPS, TAG_FLAGS, TAG_SCRIM, TAG_INTENT, TAG_ORDER, TAG_TARGET)
# parts of the model that already live in the QKL1 tag (more follow with
# the builder); everything else is still read from the 0.42 tags/channels
TAG_PARTS = ("lamps", "flags", "scrim")

# every channel the reader looks at (model channels + 0.42 legacy + target)
READ_CHANNELS = CH.channel_names() + CH.LEGACY + ("slTgOn", "slLPX", "slLPY", "slLPZ")

LAMP1 = (("x", "slSpotX", 0.0), ("y", "slSpotY", 0.0), ("size", "slSpotSize", 0.7),
         ("soft", "slSpotSoft", 2.0), ("tilt", "slSpotTilt", 0.0),
         ("dir", "slSpotTiltDir", 90.0), ("gain", "slSpotGain", 1.0))
BRUSH = {"licht": "illuminate", "spot": "spot"}
NO_ORDER = 10 ** 6


def _f(chans, name, default):
    try:
        v = chans.get(name, default)
        return float(default if v is None else v)
    except (TypeError, ValueError):
        return float(default)


def _json(text, issues, what):
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        issues.add("rig", "%s tag is not JSON, ignored" % what)
        return None


def lamp1(chans, issues=None):
    """Lamp 1 of a 0.42 rig from its channels."""
    issues = Issues() if issues is None else issues
    d = dict((k, _f(chans, ch, dv)) for k, ch, dv in LAMP1)
    d["rgb"] = (_f(chans, "slSpotColR", 1.0), _f(chans, "slSpotColG", 1.0), _f(chans, "slSpotColB", 1.0))
    return Lamp.from_dict(d, issues, "lamp 1")


def lamp_from_0_42(d, issues=None):
    """SLKZ entry {x, y, size, soft, tilt, dir, gain, col: [r, g, b]}."""
    issues = Issues() if issues is None else issues
    d = dict(d) if isinstance(d, dict) else {}
    if "col" in d:
        d["rgb"] = d.pop("col")
    return Lamp.from_dict(d, issues, "lamp")


def lamp_to_0_42(lamp):
    """Inverse of lamp_from_0_42 (what the 0.42 UI and bake expect)."""
    return {"x": lamp.x, "y": lamp.y, "size": lamp.size, "soft": lamp.soft, "tilt": lamp.tilt,
            "dir": lamp.dir, "gain": lamp.gain, "col": list(lamp.rgb), "shape": lamp.shape}


def model_part(tags, issues=None):
    """The `light` object of the QKL1 tag (dict) or None."""
    issues = Issues() if issues is None else issues
    raw = tags.get(TAG_MODEL)
    if not raw:
        return None
    try:
        d = json.loads(raw)
    except ValueError:
        issues.add("rig", "model tag is not JSON, ignored")
        return None
    part = d.get("light") if isinstance(d, dict) else None
    return part if isinstance(part, dict) else None


def model_tag_text(part):
    """QKL1 tag text for the `light` object `part` (TAG_PARTS only)."""
    from .codec import SCHEMA
    keep = dict((k, part[k]) for k in TAG_PARTS if k in part)
    return json.dumps({"qkl": SCHEMA, "light": keep}, separators=(",", ":"), sort_keys=True)


def lamps_from(chans, tags, issues=None):
    """(lamps, lamp_mix) of a rig -- the one rule for every reader."""
    issues = Issues() if issues is None else issues
    mix = _f(chans, "slSpotMix", 0.0)
    part = model_part(tags, issues)
    if part is not None and "lamps" in part:
        lamps = [Lamp.from_dict(d, issues, "lamp") for d in (part.get("lamps") or [])
                 if isinstance(d, dict)]
        return lamps, min(max(mix, 0.0), 1.0)
    extra = _json(tags.get(TAG_LAMPS), issues, "lamp") or []
    extra = [d for d in extra if isinstance(d, dict)]
    if mix > 0.0:
        return [lamp1(chans, issues)] + [lamp_from_0_42(d, issues) for d in extra], min(mix, 1.0)
    if extra:
        issues.add("rig", "%d lamp(s) hidden by gradient 0 dropped" % len(extra))
    return [], 1.0


def order_of(tags):
    try:
        return int(tags.get(TAG_ORDER) or NO_ORDER)
    except (TypeError, ValueError):
        return NO_ORDER


def light_from_rig42(chans, tags, pivot=(0.0, 0.0, 0.0), target=None, cards=(), name="",
                     item=None, issues=None, frame=None):
    """frame: world axes (x, y, z) of the rig locator -- used in free mode,
    where the rig carries the light's position and orientation (0.43.5)."""
    issues = Issues() if issues is None else issues
    try:
        typ = TYPES[int(chans.get("slType", 0) or 0)]
    except (TypeError, ValueError, IndexError):
        issues.add("rig", "slType %r invalid, using hdr" % (chans.get("slType"),))
        typ = "hdr"
    L = Light(typ)
    L.set("name", name or "Light", issues)
    L.item = item
    CH.apply_channels(L, dict(chans, slType=TYPES.index(typ)), issues)
    L.set("order", min(order_of(tags), 100000), issues)

    # placement: orbit around the rig locator, target, or free (0.43.5)
    L.place.set("pivot", pivot)
    tg_on = bool(chans.get("slTgOn", 0)) or L.place.mode == "target"
    if L.place.mode == "free":
        L.place.set("pos", pivot)
        if frame is not None:
            az, el = PL.az_el_from_dir(frame[2])
            L.place.set("az", az)
            L.place.set("el", el)
            # a roll given to the rig with the gizmo adds to the card's own turn
            _y, _p, r = P.offset_from_frame(P.base_frame(az, el), *frame)
            if abs(r) > 1.0e-9:
                L.set("rot", ((L.rot + r + 180.0) % 360.0) - 180.0, issues)
        P.normalize(L.place)
        tg_on = False
    elif tg_on and target is not None:
        L.place.set("mode", "target")
        L.place.set("pos", tuple(_f(chans, "slLP" + a, 0.0) for a in "XYZ"))
        L.place.set("target", target)
        L.place.set("target_item", tags.get(TAG_TARGET) or None)
        P.normalize(L.place)
    elif tg_on:
        issues.add("rig", "target switched on but the target item is missing; orbit")
        L.place.set("mode", "orbit")
    if L.place.mode == "orbit":
        P.normalize(L.place)

    # lamps (see module doc)
    lamps, mix = lamps_from(chans, tags, issues)
    L.set("lamps", lamps, issues)
    L.set("lamp_mix", mix, issues)

    part = model_part(tags, issues) or {}
    flags = part["flags"] if "flags" in part else (_json(tags.get(TAG_FLAGS), issues, "flag") or [])
    L.set("flags", [d for d in (flags or []) if isinstance(d, dict)], issues)

    sp = part["scrim"] if "scrim" in part else _json(tags.get(TAG_SCRIM), issues, "scrim")
    if isinstance(sp, dict):
        L.set("scrim", ScrimPlane.from_dict(sp, issues), issues)

    it = _json(tags.get(TAG_INTENT), issues, "intent")
    if isinstance(it, dict):
        b = BRUSH.get(it.get("b"))
        if b is None:
            issues.add("rig", "intent brush %r unknown, ignored" % (it.get("b"),))
        else:
            L.set("intent", Intent.from_dict({"method": b, "points": it.get("p") or [],
                                              "dir": it.get("dw")}, issues), issues)

    # pin: strength/P/N are model channels; the eye was a 0.42 channel
    if chans.get("slPinSet", 0):
        L.pin.set("eye", tuple(_f(chans, "slPinE" + a, 0.0) for a in "XYZ"))
    else:
        L.pin.set("eye", None)

    out = []
    for c in cards or ():
        c = dict(c)
        c.pop("light", None)
        out.append(FlagCard.from_dict(c, issues))
    L.set("cards", out, issues)
    return L, issues
