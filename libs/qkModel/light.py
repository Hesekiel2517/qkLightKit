# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""The light record: everything one studio light is, independent of how
the scene builds it.

    Light
      name, type, group, solo, mute, order
      size, stretch, rot, hardness, feather       shape and edge
      intensity, kelvin, use_kelvin, gel, beam    output
      affects                                     HDR lights: light / backdrop
      place     Placement   where it stands and where it aims (pose.py)
      grid      Grid        honeycomb: directional falloff for any area light
      lamps     [Lamp]      brightness pattern on the light (all alike)
      lamp_mix  0..1        how strongly the lamps shape the card
      flags     [Flag]      dark spots on the light
      cards     [FlagCard]  black cards between light and product
      scrim     ScrimPlane  surface + rectangle the reflection was set on
      pin       Pin         highlight sticks to a product point
      intent    Intent      what Illuminate / Spot clicked on the product
      looks     "all" | [look id]

Rules that used to be special cases are gone here:
  * every lamp is a Lamp in `lamps`; there is no "lamp 1 in channels"
  * no lamps = uniform card; lamp_mix never hides lamps
Units: angles in degrees, lengths in metres, intensity linear (ev() and
set_ev() convert), colours linear RGB.
"""

import math

from .fields import Field, Issues, Record, coerce, plain

TYPES = ("hdr", "softbox", "strip", "octa", "spot")     # index = slType
AREA_TYPES = ("softbox", "strip", "octa", "spot")
AFFECTS = ("both", "light", "backdrop")                  # index = slVisMode
MODES = ("orbit", "target", "free")
INTENT_METHODS = ("illuminate", "spot")

MAX_LAMPS = 6
MAX_FLAGS = 6
MAX_CARDS = 8


class Lamp(Record):
    """A soft spot on the light card (also used for backdrop lamps).
    x, y in card units (-1..1 = edge), size = radius, soft > 1 = outer
    edge / inner edge, tilt/dir: the lamp behind the diffusor is tilted.
    shape 1 (0.44.2): linear gradient -- full up to the line through x, y,
    falling off towards dir (50 % at size, 10 % at size * soft).
    shape 2 (0.44.4.7): symmetric -- bright on the line, falling off to
    both sides."""
    WHERE = "lamp"
    SPEC = (
        Field("x", "float", 0.0, -1.5, 1.5),
        Field("y", "float", 0.0, -1.5, 1.5),
        Field("size", "float", 0.7, 0.05, 3.0),
        Field("soft", "float", 2.0, 1.1, 4.0),
        Field("tilt", "float", 0.0, 0.0, 80.0),
        Field("dir", "float", 90.0, -180.0, 180.0, wrap=True),
        Field("gain", "float", 1.0, 0.0, 4.0),
        Field("rgb", "rgb", (1.0, 1.0, 1.0)),
        Field("shape", "float", 0.0, 0.0, 2.0),      # 0.44.2: 0 = Spot, 1 = linear; 0.44.4.7: 2 = symmetrisch
    )


class Flag(Record):
    """A dark spot on the light card. dens 1 = opaque."""
    WHERE = "flag"
    SPEC = (
        Field("x", "float", 0.0, -1.5, 1.5),
        Field("y", "float", 0.0, -1.5, 1.5),
        Field("size", "float", 0.3, 0.03, 3.0),
        Field("soft", "float", 1.5, 1.01, 4.0),
        Field("dens", "float", 1.0, 0.0, 1.0),
    )


class FlagCard(Record):
    """Black card between light and product that shadows the rectangle
    rect = [u0, u1, v0, v1] on the plane (o, n, e1, e2) of the product.
    t = where between product (0) and light (1) the card hangs.
    item = the card mesh (runtime, set by the builder)."""
    WHERE = "card"
    SPEC = (
        Field("o", "vec3", (0.0, 0.0, 0.0)),
        Field("n", "vec3", (0.0, 0.0, 1.0)),
        Field("e1", "vec3", (1.0, 0.0, 0.0)),
        Field("e2", "vec3", (0.0, 1.0, 0.0)),
        Field("rect", "list", [-0.05, 0.05, -0.05, 0.05]),
        Field("poly", "list", []),             # 0.44.3.6: Schatten-Umriss als Weltpunkte (statt rect)
        Field("t", "float", 0.5, 0.02, 0.98),
        Field("item", "opt_str", None),
    )


class ScrimPlane(Record):
    """Plane (c, n, e1) the reflection rectangle was set on. o/rect: the
    wanted rectangle (u0, u1, v0, v1 along e1 / n x e1 from o). card: size
    signature of the light the rectangle belongs to (empty = unknown)."""
    WHERE = "scrim"
    SPEC = (
        Field("c", "vec3", (0.0, 0.0, 0.0)),
        Field("n", "vec3", (0.0, 1.0, 0.0)),
        Field("e1", "opt_vec3", None),
        Field("o", "opt_vec3", None),
        Field("rect", "list", []),
        Field("card", "list", []),
    )


class Pin(Record):
    """Highlight sticks to product point p (normal n) when the camera
    moves (relative pin, qkCore.placement.pinned_dir). strength 0 = off.
    eye = camera position the pin was set from; None = not set yet, the
    pin has no effect (as in 0.42: slPinSet 0)."""
    WHERE = "pin"
    SPEC = (
        Field("strength", "float", 0.0, 0.0, 1.0),
        Field("p", "vec3", (0.0, 0.0, 0.0)),
        Field("n", "vec3", (0.0, 0.0, 1.0)),
        Field("eye", "opt_vec3", None),
    )

    @property
    def active(self):
        return self.strength > 0.0 and self.eye is not None


class Intent(Record):
    """What a placing tool clicked: points [[px, py, pz, nx, ny, nz], ...]
    and the direction the user chose (None = from the click)."""
    WHERE = "intent"
    SPEC = (
        Field("method", "choice", "illuminate", choices=INTENT_METHODS),
        Field("points", "list", []),
        Field("dir", "opt_vec3", None),
    )


class Grid(Record):
    """Honeycomb grid: the light only shines into a cone of `angle`
    degrees (full angle) with a soft edge. Off = Octane's near-uniform
    area emission."""
    WHERE = "grid"
    SPEC = (
        Field("on", "bool", False),
        Field("angle", "float", 60.0, 5.0, 179.0),
        Field("softness", "float", 0.5, 0.0, 1.0),
    )


class Placement(Record):
    """Where the light stands and where it aims (maths in pose.py).

    orbit   on a sphere around its own pivot: az, el, dist; aims at pivot
    target  stands at pos, aims at target (a point, or target_item's
            position, kept in `target` as last known value)
    free    pos + orientation from Modo's gizmo; az/el = direction of the
            light's back (kit convention, see qkCore.placement)

    aim_yaw / aim_pitch turn the light off its aim line (feathering), in
    the light's own frame: yaw toward its right (+X), pitch upward (+Y).
    In target and free mode az/el/dist are kept up to date by
    pose.normalize() so that switching modes never jumps; in free mode
    `dist` is only the reference for the card size."""
    WHERE = "place"
    SPEC = (
        Field("mode", "choice", "orbit", choices=MODES),
        Field("pivot", "vec3", (0.0, 0.0, 0.0)),
        Field("az", "float", 0.0, -180.0, 180.0, wrap=True),
        Field("el", "float", 30.0, -90.0, 90.0),
        Field("dist", "float", 1.0, 0.01, 1000.0),
        Field("pos", "vec3", (0.0, 0.0, 0.0)),
        Field("target", "vec3", (0.0, 0.0, 0.0)),
        Field("target_item", "opt_str", None),
        Field("aim_yaw", "float", 0.0, -180.0, 180.0, wrap=True),
        Field("aim_pitch", "float", 0.0, -90.0, 90.0),
    )


# ---------------------------------------------------------------------------
# Light
# ---------------------------------------------------------------------------

LIGHT_SPEC = (
    Field("name", "str", "Light"),
    Field("type", "choice", "softbox", choices=TYPES),
    Field("group", "int", 0, 0, 4),
    Field("solo", "bool", False),
    Field("mute", "bool", False),
    Field("order", "int", 0, 0, 100000),
    Field("size", "float", 20.0, 0.5, 170.0),
    Field("stretch", "float", 1.0, 0.1, 10.0),
    Field("rot", "float", 0.0, -180.0, 180.0, wrap=True),
    Field("hardness", "float", 0.35, 0.0, 1.0),
    Field("feather", "float", 1.0, 0.25, 4.0),
    Field("intensity", "float", 4.0, 0.0, 1.0e7),
    Field("kelvin", "float", 5600.0, 1000.0, 12000.0),
    Field("use_kelvin", "bool", True),
    Field("gel", "rgb", (1.0, 1.0, 1.0)),
    Field("beam", "float", 30.0, 1.0, 179.0),
    Field("affects", "choice", "both", choices=AFFECTS),
    Field("lamp_mix", "float", 1.0, 0.0, 1.0),
)

# Start values per type (from the test renders 2026-10-28, see
# qkCore.arealight.DEFAULTS; Octane camera exposure 1)
TYPE_DEFAULTS = {
    "hdr":     {},
    "softbox": {"size": 25.0, "stretch": 1.33, "intensity": 8.0},
    "strip":   {"size": 40.0, "stretch": 0.2, "intensity": 8.0},
    "octa":    {"size": 30.0, "stretch": 1.0, "intensity": 8.0},
    "spot":    {"size": 6.0, "stretch": 1.0, "intensity": 32.0, "beam": 30.0, "hardness": 0.6},
}

_PARTS = {          # name -> record class (single, always present)
    "place": Placement,
    "grid": Grid,
    "pin": Pin,
}
_OPTIONAL = {       # name -> record class (None when absent)
    "scrim": ScrimPlane,
    "intent": Intent,
}
_LISTS = {          # name -> (record class, max)
    "lamps": (Lamp, MAX_LAMPS),
    "flags": (Flag, MAX_FLAGS),
    "cards": (FlagCard, MAX_CARDS),
}


MAX_LOOK_ID = 30          # look ids are bits of the rig channel slLooks (int)


def looks_mask(looks):
    """"all" -> -1, [ids] -> bit mask (bit k = in look k)."""
    if looks == "all":
        return -1
    m = 0
    for i in looks:
        if 0 <= int(i) <= MAX_LOOK_ID:
            m |= 1 << int(i)
    return m


def looks_from_mask(mask):
    m = int(mask)
    if m < 0:
        return "all"
    return [i for i in range(MAX_LOOK_ID + 1) if (m >> i) & 1]


def look_on(look, look_id, mask=0):
    """Is a look driver on for the active `look`? mask 0: only look_id;
    mask < 0: every look; otherwise the bits of mask (0.43.9, adopt gate)."""
    look, m = int(look), int(mask)
    if m == 0:
        return look == int(look_id)
    if m < 0:
        return True
    return 0 <= look <= MAX_LOOK_ID and bool((m >> look) & 1)


def all_but(look_id):
    """Mask of every look id except look_id (positive, bits 0..MAX_LOOK_ID)."""
    return ((1 << (MAX_LOOK_ID + 1)) - 1) & ~(1 << int(look_id))


def _read_looks(v, issues, where):
    if v in (None, "all"):
        return "all"
    try:
        out = sorted(set(int(x) for x in v if 0 <= int(x) <= MAX_LOOK_ID))
        return out
    except (TypeError, ValueError):
        issues.add(where, "looks %r invalid, using 'all'" % (v,))
        return "all"


class Light(object):
    """One studio light. `item` is the Modo ident of its rig (runtime
    only, never written to JSON)."""

    SPEC = LIGHT_SPEC

    def __init__(self, type="softbox", **kw):
        issues = Issues()
        for fld in LIGHT_SPEC:
            setattr(self, fld.name, fld.default if not isinstance(fld.default, list) else [])
        self.type = coerce(Light._field("type"), type, issues, "light")
        for k, v in TYPE_DEFAULTS.get(self.type, {}).items():
            setattr(self, k, v)
        for name, cls in _PARTS.items():
            setattr(self, name, cls())
        for name in _OPTIONAL:
            setattr(self, name, None)
        for name in _LISTS:
            setattr(self, name, [])
        self.looks = "all"
        self.item = None
        for k, v in kw.items():
            self.set(k, v, issues)
        if issues:
            raise ValueError("; ".join(issues))

    # -- fields ---------------------------------------------------------------
    @staticmethod
    def _field(name):
        for f in LIGHT_SPEC:
            if f.name == name:
                return f
        return None

    def set(self, name, value, issues=None):
        """Set a top-level field or part with the same checks as reading."""
        issues = Issues() if issues is None else issues
        fld = Light._field(name)
        if fld is not None:
            setattr(self, name, coerce(fld, value, issues, "light"))
        elif name in _PARTS:
            cls = _PARTS[name]
            setattr(self, name, value if isinstance(value, cls) else cls.from_dict(value, issues))
        elif name in _OPTIONAL:
            cls = _OPTIONAL[name]
            if value is None or isinstance(value, cls):
                setattr(self, name, value)
            else:
                setattr(self, name, cls.from_dict(value, issues))
        elif name in _LISTS:
            cls, mx = _LISTS[name]
            items = [v if isinstance(v, cls) else cls.from_dict(v, issues) for v in (value or [])]
            if len(items) > mx:
                issues.add("light", "%s: %d entries, keeping %d" % (name, len(items), mx))
                items = items[:mx]
            setattr(self, name, items)
        elif name == "looks":
            self.looks = _read_looks(value, issues, "light")
        elif name == "item":
            self.item = None if value in (None, "") else str(value)
        else:
            raise TypeError("Light has no field %r" % (name,))
        return issues

    # -- derived ----------------------------------------------------------------
    @property
    def is_area(self):
        return self.type in AREA_TYPES

    @property
    def is_hdr(self):
        return self.type == "hdr"

    @property
    def type_index(self):
        return TYPES.index(self.type)

    def ev(self):
        """Intensity as exposure value (log2); -inf for 0."""
        return math.log(self.intensity, 2.0) if self.intensity > 0.0 else float("-inf")

    def set_ev(self, ev):
        return self.set("intensity", 2.0 ** float(ev))

    def in_look(self, look_id):
        return self.looks == "all" or int(look_id) in self.looks

    def has_lamps(self):
        return bool(self.lamps)

    def needs_card_image(self):
        """True when the light card is not uniform (lamps or flags)."""
        return bool(self.lamps) or bool(self.flags)

    # -- lamps / flags (one rule for all of them) -------------------------------
    def add_lamp(self, **kw):
        if len(self.lamps) >= MAX_LAMPS:
            raise ValueError("At most %d lamps per light." % MAX_LAMPS)
        self.lamps.append(Lamp(**kw))
        return len(self.lamps) - 1

    def remove_lamp(self, index):
        del self.lamps[int(index)]

    def add_flag(self, **kw):
        if len(self.flags) >= MAX_FLAGS:
            raise ValueError("At most %d flags per light." % MAX_FLAGS)
        self.flags.append(Flag(**kw))
        return len(self.flags) - 1

    def remove_flag(self, index):
        del self.flags[int(index)]

    # -- JSON -------------------------------------------------------------------
    @classmethod
    def from_dict(cls, data, issues=None, where="light"):
        issues = Issues() if issues is None else issues
        if not isinstance(data, dict):
            issues.add(where, "expected an object")
            data = {}
        obj = cls(data.get("type", "softbox") if data.get("type") in TYPES else "softbox")
        if "type" in data and data["type"] not in TYPES:
            issues.add(where, "type %r unknown, using 'softbox'" % (data["type"],))
        known = set(f.name for f in LIGHT_SPEC) | set(_PARTS) | set(_OPTIONAL) | set(_LISTS) | {"looks"}
        for k, v in data.items():
            if k == "type":
                continue
            if k not in known:
                issues.add(where, "unknown key %r ignored" % (k,))
                continue
            obj.set(k, v, issues)
        return obj

    def to_dict(self, skip=()):
        """JSON-ready dict. skip: names to leave out (e.g. the fields that
        live in channels when the dict goes into the rig's tag)."""
        out = {}
        for fld in LIGHT_SPEC:
            if fld.name not in skip:
                out[fld.name] = plain(getattr(self, fld.name))
        for name in _PARTS:
            if name not in skip:
                out[name] = getattr(self, name).to_dict()
        for name in _OPTIONAL:
            v = getattr(self, name)
            if name not in skip and v is not None:
                out[name] = v.to_dict()
        for name in _LISTS:
            if name not in skip:
                out[name] = [v.to_dict() for v in getattr(self, name)]
        if "looks" not in skip:
            out["looks"] = self.looks if self.looks == "all" else list(self.looks)
        return out

    def copy(self):
        """Exact copy (no rounding, unlike to_dict); item included."""
        from .fields import _deep
        c = Light.__new__(Light)
        for k, v in self.__dict__.items():
            setattr(c, k, _deep(v))
        return c

    def __eq__(self, other):
        return isinstance(other, Light) and self.to_dict() == other.to_dict()

    def __ne__(self, other):
        return not self.__eq__(other)

    def __repr__(self):
        return "Light(%r, %s, %s)" % (self.name, self.type, self.place.mode)
