# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Field specs: one table per record type drives defaults, coercion,
clamping and the list of problems found while reading.

A spec is a tuple of Field. Records (see light.py, studio.py) are plain
classes whose attributes are exactly the spec names; `read(spec, data,
issues, where)` turns a dict from JSON into a value dict, `write(spec,
obj)` the other way. Nothing here knows about Modo.
"""

import math


class Field(object):
    """kind: float | int | bool | str | choice | vec3 | rgb | list | opt_str | opt_vec3"""
    __slots__ = ("name", "kind", "default", "lo", "hi", "choices", "wrap")

    def __init__(self, name, kind, default, lo=None, hi=None, choices=None, wrap=False):
        self.name = name
        self.kind = kind
        self.default = default
        self.lo = lo
        self.hi = hi
        self.choices = choices
        self.wrap = wrap            # angles: wrap into [lo, hi) instead of clamping


class Issues(list):
    """Problems found while reading; each entry 'where: text'."""

    def add(self, where, text):
        self.append("%s: %s" % (where, text))


def _num(v):
    if isinstance(v, bool):
        return float(v)
    f = float(v)
    if math.isnan(f) or math.isinf(f):
        raise ValueError("not finite")
    return f


def _limit(f, fld, issues, where):
    lo, hi = fld.lo, fld.hi
    if fld.wrap and lo is not None and hi is not None:
        span = hi - lo
        g = ((f - lo) % span) + lo
        return g
    if lo is not None and f < lo:
        issues.add(where, "%s %.6g below %.6g, clamped" % (fld.name, f, lo))
        return lo
    if hi is not None and f > hi:
        issues.add(where, "%s %.6g above %.6g, clamped" % (fld.name, f, hi))
        return hi
    return f


def coerce(fld, v, issues, where):
    """One value -> its typed, limited form (default on failure)."""
    k = fld.kind
    try:
        if k == "float":
            return _limit(_num(v), fld, issues, where)
        if k == "int":
            return int(round(_limit(_num(v), fld, issues, where)))
        if k == "bool":
            if isinstance(v, str):
                return v.strip().lower() in ("1", "true", "yes", "on")
            return bool(v)
        if k == "str":
            return "" if v is None else str(v)
        if k == "opt_str":
            return None if v in (None, "") else str(v)
        if k == "choice":
            s = str(v).strip().lower()
            if s in fld.choices:
                return s
            issues.add(where, "%s %r unknown, using %r" % (fld.name, v, fld.default))
            return fld.default
        if k in ("vec3", "rgb", "opt_vec3"):
            if v is None and k == "opt_vec3":
                return None
            t = tuple(_num(x) for x in v)
            if len(t) != 3:
                raise ValueError("needs 3 numbers")
            if k == "rgb":
                t = tuple(max(0.0, x) for x in t)
            return t
        if k == "list":
            return list(v)
    except (TypeError, ValueError) as e:
        issues.add(where, "%s %r invalid (%s), using default" % (fld.name, v, e))
        return copy_default(fld)
    raise ValueError("unknown field kind %r" % k)


def copy_default(fld):
    d = fld.default
    if isinstance(d, list):
        return list(d)
    return d


def read(spec, data, issues, where):
    """dict (from JSON) -> {name: value}; missing names get defaults,
    unknown names are reported (and dropped)."""
    out = {}
    if not isinstance(data, dict):
        issues.add(where, "expected an object, got %s" % type(data).__name__)
        data = {}
    names = set()
    for fld in spec:
        names.add(fld.name)
        if fld.name in data:
            out[fld.name] = coerce(fld, data[fld.name], issues, where)
        else:
            out[fld.name] = copy_default(fld)
    for k in data:
        if k not in names:
            issues.add(where, "unknown key %r ignored" % (k,))
    return out


def plain(v):
    """Value -> JSON-ready (tuples become lists, floats rounded a little
    so tags stay short and diffs stay quiet)."""
    if isinstance(v, float):
        r = round(v, 6)
        return 0.0 if r == 0.0 else r
    if isinstance(v, (tuple, list)):
        return [plain(x) for x in v]
    if isinstance(v, dict):
        return dict((k, plain(x)) for k, x in v.items())
    if hasattr(v, "to_dict"):
        return v.to_dict()
    return v


def _deep(v):
    if isinstance(v, list):
        return [_deep(x) for x in v]
    if isinstance(v, dict):
        return dict((k, _deep(x)) for k, x in v.items())
    if isinstance(v, Record):
        return v.copy()
    return v


def write(spec, obj, skip_defaults=False):
    out = {}
    for fld in spec:
        v = getattr(obj, fld.name)
        if skip_defaults and v == fld.default:
            continue
        out[fld.name] = plain(v)
    return out


class Record(object):
    """Base for records with a SPEC. Keyword arguments override defaults;
    values are coerced like values read from JSON (issues are raised as
    ValueError so mistakes in code show up in tests)."""
    SPEC = ()
    WHERE = "record"

    def __init__(self, **kw):
        issues = Issues()
        vals = read(self.SPEC, {}, issues, self.WHERE)
        for k, v in kw.items():
            fld = self._field(k)
            vals[k] = coerce(fld, v, issues, self.WHERE)
        if issues:
            raise ValueError("; ".join(issues))
        for k, v in vals.items():
            setattr(self, k, v)

    @classmethod
    def _field(cls, name):
        for f in cls.SPEC:
            if f.name == name:
                return f
        raise TypeError("%s has no field %r" % (cls.__name__, name))

    @classmethod
    def from_dict(cls, data, issues=None, where=None):
        issues = Issues() if issues is None else issues
        obj = cls.__new__(cls)
        for k, v in read(cls.SPEC, data, issues, where or cls.WHERE).items():
            setattr(obj, k, v)
        return obj

    def to_dict(self, skip_defaults=False):
        return write(self.SPEC, self, skip_defaults)

    def copy(self):
        """Exact copy (no rounding, unlike to_dict)."""
        obj = type(self).__new__(type(self))
        for k, v in self.__dict__.items():
            setattr(obj, k, _deep(v))
        return obj

    def set(self, name, value):
        """Set one field with coercion; returns the issues (clamping etc.)."""
        issues = Issues()
        setattr(self, name, coerce(self._field(name), value, issues, self.WHERE))
        return issues

    def __eq__(self, other):
        return type(self) is type(other) and self.to_dict() == other.to_dict()

    def __ne__(self, other):
        return not self.__eq__(other)

    def __repr__(self):
        return "%s(%s)" % (type(self).__name__, ", ".join(
            "%s=%r" % (f.name, getattr(self, f.name)) for f in self.SPEC))
