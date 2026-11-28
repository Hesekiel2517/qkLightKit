# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Data model of the light mixer. No Qt, no Modo -- unit tested.

A snapshot is a list of plain dicts as delivered by the io layer:
    {"id", "name", "group", "solo", "mute",
     "intensity", "kelvin", "use_kelvin", "pin", "type",
     "in_look"}   (type: 0..4, v0.5; in_look: in the active look, 0.44.4)
"""

from qkCore import arealight as AL
from qkCore import photometry as PH

INT_MAX = 1.0e7      # 0.35.10: intensity open-ended upwards (was 1000)

GROUPS = ("-", "Key", "Fill", "Rim", "Accent")


class Row(object):
    __slots__ = ("id", "name", "group", "solo", "mute",
                 "intensity", "kelvin", "use_kelvin", "pin", "type", "in_look")

    def __init__(self, d):
        self.id = str(d.get("id", ""))
        self.name = str(d.get("name", ""))
        self.group = max(0, min(len(GROUPS) - 1, int(d.get("group", 0) or 0)))
        self.solo = bool(d.get("solo", False))
        self.mute = bool(d.get("mute", False))
        self.intensity = float(d.get("intensity", 0.0) or 0.0)
        self.kelvin = float(d.get("kelvin", 5600.0) or 5600.0)
        self.use_kelvin = bool(d.get("use_kelvin", True))
        self.pin = float(d.get("pin", 0.0) or 0.0)
        self.type = AL.type_name(d.get("type", 0) or 0)
        self.in_look = bool(d.get("in_look", True))

    @property
    def type_label(self):
        return AL.LABELS[AL.type_index(self.type)]

    def key(self):
        return tuple(getattr(self, s) for s in self.__slots__)

    @property
    def ev(self):
        return PH.to_ev(self.intensity)

    def level_text(self):
        """0.35.10: absolute intensity (was EV)."""
        if self.intensity <= 0.0:
            return "off"
        return "%.4g  (%+.1f EV)" % (self.intensity, self.ev)     # 0.40.8: absolute + stops


def rows(snapshot):
    return [Row(d) for d in snapshot]


def signature(rs):
    """Cheap change detection for polling."""
    return tuple(r.key() for r in rs)


def effective_on(rs):
    """id -> bool: does the light contribute right now (Solo/Mute logic,
    identical to studio_config.sync_intensities)."""
    any_solo = any(r.solo for r in rs)
    return {r.id: (not r.mute) and (r.solo or not any_solo) for r in rs}


def filter_group(rs, group):
    """group -1 = all."""
    return [r for r in rs if group < 0 or r.group == group]


def nudge_plan(rs, group, stops):
    """[(id, new_intensity)] for a group nudge; lights at 0 are skipped.
    Mirrors the studio.groupNudge command so the panel can preview it."""
    out = []
    for r in filter_group(rs, group):
        if r.intensity <= 0.0:
            continue
        out.append((r.id, min(INT_MAX, PH.nudge_ev(r.intensity, stops))))
    return out


def intensity_from_ev_text(text, current):
    """What is typed into the level field (0.35.10): a number is the ABSOLUTE
    intensity ('200000', '2e5', '1.234,5'); with 'EV' f-stops
    ('12 EV' = 4096); 'x2' / 'x0.5' multiply; 'aus'/'off' = 0. Returns the new
    linear intensity or None."""
    t = text.strip().lower().replace(" ", "")
    if not t:
        return None
    ev = "ev" in t
    t = t.replace("ev", "")
    if "," in t and "." in t:
        t = t.replace(".", "").replace(",", ".")
    else:
        t = t.replace(",", ".")
    try:
        if t.startswith("x") or t.startswith("*"):
            return min(INT_MAX, max(0.0, current * float(t[1:])))
        if t == "aus" or t == "off":
            return 0.0
        v = float(t)
        return min(INT_MAX, PH.from_ev(v)) if ev else min(INT_MAX, max(0.0, v))
    except ValueError:
        return None
