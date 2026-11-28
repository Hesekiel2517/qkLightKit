# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Studio-wide records: the studio sphere, the backdrop and the looks.

    Studio    gradient, gain, bake_width, looks [Look], active_look
    Backdrop  gradient ("" = like the studio), gain, lamps [Lamp],
              see_specular, see_light
    Look      id, name   -- a selection of lights; which look is active is
              the channel qkLook, so Modo's pass system can store it per
              motif (plan 4.7)
"""

from .fields import Field, Issues, Record
from .light import MAX_LOOK_ID, Lamp

MAX_LOOKS = 16
MAX_BG_LAMPS = 8


class Look(Record):
    WHERE = "look"
    SPEC = (
        Field("id", "int", 0, 0, MAX_LOOK_ID),
        Field("name", "str", "Look"),
    )


class Backdrop(Record):
    """What the camera sees behind the product."""
    WHERE = "backdrop"
    SPEC = (
        Field("gradient", "str", ""),
        Field("gain", "float", 1.0, 0.0, 1000.0),
        Field("see_specular", "bool", False),
        Field("see_light", "bool", False),
    )

    def __init__(self, **kw):
        lamps = kw.pop("lamps", [])
        Record.__init__(self, **kw)
        self.lamps = [l if isinstance(l, Lamp) else Lamp(**l) for l in lamps][:MAX_BG_LAMPS]

    @classmethod
    def from_dict(cls, data, issues=None, where=None):
        issues = Issues() if issues is None else issues
        data = dict(data) if isinstance(data, dict) else {}
        lamps = data.pop("lamps", [])
        obj = super(Backdrop, cls).from_dict(data, issues, where)
        obj.lamps = [Lamp.from_dict(l, issues, "backdrop lamp") for l in (lamps or [])]
        if len(obj.lamps) > MAX_BG_LAMPS:
            issues.add("backdrop", "%d lamps, keeping %d" % (len(obj.lamps), MAX_BG_LAMPS))
            obj.lamps = obj.lamps[:MAX_BG_LAMPS]
        return obj

    def to_dict(self, skip_defaults=False):
        d = Record.to_dict(self, skip_defaults)
        d["lamps"] = [l.to_dict() for l in self.lamps]
        return d


class Studio(Record):
    """The studio sphere (baked HDR) and the look list."""
    WHERE = "studio"
    SPEC = (
        Field("gradient", "str", ""),
        Field("gain", "float", 1.0, 0.0, 1000.0),
        Field("bake_width", "int", 1024, 64, 16384),
        Field("active_look", "int", 0, 0, MAX_LOOK_ID),
    )

    def __init__(self, **kw):
        looks = kw.pop("looks", None)
        Record.__init__(self, **kw)
        self.looks = [l if isinstance(l, Look) else Look(**l) for l in (looks or [Look(id=0, name="Main")])]

    @classmethod
    def from_dict(cls, data, issues=None, where=None):
        issues = Issues() if issues is None else issues
        data = dict(data) if isinstance(data, dict) else {}
        looks = data.pop("looks", None)
        obj = super(Studio, cls).from_dict(data, issues, where)
        obj.looks = []
        seen = set()
        for d in (looks or []):
            lk = Look.from_dict(d, issues)
            if lk.id in seen:
                issues.add("studio", "look id %d twice, second one dropped" % lk.id)
                continue
            seen.add(lk.id)
            obj.looks.append(lk)
        if len(obj.looks) > MAX_LOOKS:
            issues.add("studio", "%d looks, keeping %d" % (len(obj.looks), MAX_LOOKS))
            obj.looks = obj.looks[:MAX_LOOKS]
        if not obj.looks:
            obj.looks = [Look(id=0, name="Main")]
        if obj.active_look not in seen and seen:
            issues.add("studio", "active look %d does not exist, using %d"
                       % (obj.active_look, obj.looks[0].id))
            obj.active_look = obj.looks[0].id
        return obj

    def to_dict(self, skip_defaults=False):
        d = Record.to_dict(self, skip_defaults)
        d["looks"] = [l.to_dict() for l in self.looks]
        return d

    # -- looks ------------------------------------------------------------------
    def look(self, look_id):
        for lk in self.looks:
            if lk.id == int(look_id):
                return lk
        return None

    def look_index(self, look_id):
        """Position of a look in the list (the look driver compares ids,
        qkLook holds an id, so deleting a look keeps the others' passes)."""
        for i, lk in enumerate(self.looks):
            if lk.id == int(look_id):
                return i
        return -1

    def add_look(self, name):
        if len(self.looks) >= MAX_LOOKS:
            raise ValueError("At most %d looks." % MAX_LOOKS)
        used = set(lk.id for lk in self.looks)
        new_id = min(i for i in range(MAX_LOOK_ID + 1) if i not in used)   # ids are bits
        self.looks.append(Look(id=new_id, name=name))
        return new_id

    def remove_look(self, look_id):
        """Remove a look (not the last one). Returns the id that becomes
        active if the removed one was active."""
        if len(self.looks) <= 1:
            raise ValueError("The last look cannot be removed.")
        i = self.look_index(look_id)
        if i < 0:
            raise ValueError("No look %r." % (look_id,))
        del self.looks[i]
        if self.active_look == int(look_id):
            self.active_look = self.looks[0].id
        return self.active_look
