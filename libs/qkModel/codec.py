# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""JSON envelope "QKL1" for lights and the studio.

    light tag (rig locator, TAG_LIGHT):
        {"qkl": 1, "light": {...}}          channel-backed fields left out
    studio tag (canvas, TAG_STUDIO):
        {"qkl": 1, "studio": {...}, "backdrop": {...}}
    file (light sets, later):
        {"qkl": 1, "lights": [{...}, ...], "studio": {...}, "backdrop": {...}}

`qkl` is the schema version. Older versions run through MIGRATIONS
(version -> function(dict) -> dict of the next version); a newer version
is read as far as it is understood and reported.
"""

import json

from . import channels as CH
from .fields import Issues
from .light import Light
from .studio import Backdrop, Studio

SCHEMA = 1
TAG_LIGHT = "QKL1"
TAG_STUDIO = "QKS1"

MIGRATIONS = {}      # e.g. {1: _v1_to_v2}


def _dumps(d):
    return json.dumps(d, separators=(",", ":"), sort_keys=True)


def _load(text, issues, where):
    if isinstance(text, dict):
        return dict(text)
    if not text:
        issues.add(where, "empty")
        return {}
    try:
        d = json.loads(text)
    except ValueError as e:
        issues.add(where, "not JSON (%s)" % e)
        return {}
    if not isinstance(d, dict):
        issues.add(where, "not an object")
        return {}
    return d


def _upgrade(d, issues, where):
    try:
        v = int(d.get("qkl", 0))
    except (TypeError, ValueError):
        v = 0
    if v <= 0:
        issues.add(where, "no schema version, read as %d" % SCHEMA)
        return d
    while v < SCHEMA:
        fn = MIGRATIONS.get(v)
        if fn is None:
            issues.add(where, "no migration from schema %d" % v)
            break
        d = fn(d)
        v += 1
    if v > SCHEMA:
        issues.add(where, "schema %d is newer than %d; unknown parts ignored" % (v, SCHEMA))
    return d


# ---------------------------------------------------------------------------
# Light
# ---------------------------------------------------------------------------

def light_tag(light):
    """Text for the rig's tag: everything that is not a channel."""
    return _dumps({"qkl": SCHEMA, "light": CH.strip(light.to_dict())})


def light_from_scene(tag_text, channel_values, item=None, issues=None):
    """Light from its tag text and its channel values ({name: value})."""
    issues = Issues() if issues is None else issues
    d = _upgrade(_load(tag_text, issues, "light tag"), issues, "light tag")
    data = dict(d.get("light") or {})
    if "type" not in data and "slType" in channel_values:
        try:
            from .light import TYPES
            data["type"] = TYPES[int(channel_values["slType"])]
        except (TypeError, ValueError, IndexError):
            pass
    light = Light.from_dict(data, issues)
    CH.apply_channels(light, channel_values, issues)
    light.item = item
    return light, issues


def light_to_scene(light):
    """(tag text, {channel: value}) -- what the builder writes."""
    return light_tag(light), CH.to_channels(light)


def light_json(light):
    """Complete light (files, clipboard, tests)."""
    return _dumps({"qkl": SCHEMA, "light": light.to_dict()})


def light_from_json(text, issues=None):
    issues = Issues() if issues is None else issues
    d = _upgrade(_load(text, issues, "light"), issues, "light")
    return Light.from_dict(d.get("light") or {}, issues), issues


# ---------------------------------------------------------------------------
# Studio
# ---------------------------------------------------------------------------

def studio_tag(studio, backdrop):
    return _dumps({"qkl": SCHEMA, "studio": studio.to_dict(), "backdrop": backdrop.to_dict()})


def studio_from_tag(text, issues=None):
    issues = Issues() if issues is None else issues
    d = _upgrade(_load(text, issues, "studio tag"), issues, "studio tag")
    return (Studio.from_dict(d.get("studio") or {}, issues),
            Backdrop.from_dict(d.get("backdrop") or {}, issues), issues)


# ---------------------------------------------------------------------------
# Light set file (prepared; saving/loading sets is postponed, plan 4.6)
# ---------------------------------------------------------------------------

def set_json(lights, studio=None, backdrop=None):
    d = {"qkl": SCHEMA, "lights": [l.to_dict() for l in lights]}
    if studio is not None:
        d["studio"] = studio.to_dict()
    if backdrop is not None:
        d["backdrop"] = backdrop.to_dict()
    return _dumps(d)


def set_from_json(text, issues=None):
    issues = Issues() if issues is None else issues
    d = _upgrade(_load(text, issues, "light set"), issues, "light set")
    lights = [Light.from_dict(x, issues, "light %d" % i) for i, x in enumerate(d.get("lights") or [])]
    studio = Studio.from_dict(d["studio"], issues) if "studio" in d else None
    backdrop = Backdrop.from_dict(d["backdrop"], issues) if "backdrop" in d else None
    return lights, studio, backdrop, issues
