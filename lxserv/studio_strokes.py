#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_strokes.py
#
# 0.51.0 Paint light (build plan Painting 6.1, M1): a stroke in the render view becomes
# a light. Everything Modo needs lives here: fetch geometry, which
# light the stroke means, run the plan (qkCore.strokefit), remember strokes in the tag
# QKPT on the rig. No lx.bless -- the command is in studio_paintcmds.
#
#   paint(scene, stroke, light=None, new=False, keep=False, dry=False, view=False)
#
# Rules (build plan 6.1, Leonard 9.11.: soft brushes, eraser):
# - No light selected / new: new light (area light).
# - Light selected and at least PAINT_SHARE of the stroke lies in its
#   effect (or keep / Alt): this light. If it is painted and unchanged
#   (sig), all its strokes are solved again together; otherwise it only gets
#   brighter (ev, at least EV_KEEP stops).
# - Eraser: takes away from the painted light (it becomes smaller, shorter or
#   is deleted entirely). On a non-painted light it holds light back with a
#   flag (like a dark stroke).
# - Never render from the render view (view=True): if geometry is missing, refuse
#   (the render view remembers the command via NEEDS_GEO).

import hashlib
import json
import math
import time

import lx
import modo

import studio_config as SC

TAG_STROKES = "QKPT"
PAINT_SHARE = 0.30          # share of the stroke inside the effect of the selected light
EFFECT_THR = 0.10           # effect below 10 % of the maximum does not count
EV_KEEP = 1.0 / 3.0         # stroke on a non-painted light (Alt): at least this much brighter
POLY_MAX = 24               # points of the outline of a flag card
_GEO = {"key": None}
_LAST = {"level": None, "area": None}
AUTO_LEVEL = True           # 0.51.5 (Leonard: "automatically just under white")
# 0.51.12 (Leonard: "The generated lights are currently far too bright in Octane. Normal
# brightness for a key light should be 6-8 W, 3 for a fill ... spots
# sometimes need considerably more"): Octane takes slIntensity as power (radiance).
# New lights stay in this range (W), without an estimate the default applies.
LEVEL_RANGE = {"area": (3.0, 8.0), "spot": (6.0, 100.0)}
LEVEL_DEFAULT = {"area": 7.0, "spot": 20.0}


def _ai():
    import studio_ai as AI
    return AI


def _ml():
    import studio_markerlib as ML
    return ML


# ------------------------------------------------------------------ geometry
def geo(scene):
    """Geometry image of the view as dict P, N, ok, lab, mid, classes, W, H,
    eye, cr (P/N float64, cached per frame buffer)."""
    import numpy as np
    AI, ML = _ai(), _ml()
    lab, _sizes = ML.surfaces(scene)
    ex = getattr(ML._GB, "exr", None)
    if lab is None or ex is None:
        raise AI.Refused("The geometry of this view is not ready yet – paint again in a moment.")
    cr = ML.camera_rays(scene)
    key = (id(ex["P"]), id(lab), ML._GB.key)
    if _GEO.get("key") != key:
        He, We = lab.shape
        mid = ex.get("mid")
        if mid is None:
            pl = AI._GEO.get("labels")
            mid = pl if pl is not None and pl.shape == lab.shape else None
        _GEO.clear()
        _GEO.update(key=key, ex=ex, lab=lab, P=np.asarray(ex["P"], dtype=np.float64),
                    N=np.asarray(ex["N"], dtype=np.float64), ok=np.asarray(ex["ok"], dtype=bool),
                    mid=mid, W=We, H=He, small=bool(ex.get("small")))
    g = dict(_GEO)
    g.update(eye=tuple(cr[0]), cr=cr, classes=classes(scene) if g.get("small") else None)
    return g


def classes(scene):
    """Material class per object (list, index = mid) or None."""
    ML = _ml()
    try:
        ML._sketch_weights(scene)
    except Exception as e:
        SC.log("Paint (materials): %s" % e)
        return None
    cls = ML._SKW.get("cls")
    return list(cls) if cls else None


def uv_to_geo(uv, g):
    return (float(uv[0]) * g["W"], float(uv[1]) * g["H"])


def mask_fn(g):
    """Mask a stroke was painted with: surface or object under
    its first point (for strokes.weights)."""
    from qkCore import paintmask as PM

    def fn(st):
        m = st.get("mask") or {}
        if not st.get("pts"):
            return None
        seed = uv_to_geo(st["pts"][0], g)
        out = None
        if m.get("surface"):
            sm = PM.surface_mask(g["lab"], seed)
            out = sm if sm.any() else None
        if m.get("obj") and g.get("mid") is not None:
            om = PM.object_mask(g["mid"], seed)
            if om is not None and om.any():
                out = om if out is None else (out & om)
        return out
    return fn


# ------------------------------------------------------------------ strokes on the light
def strokes_of(rig):
    from qkCore import strokes as ST
    return ST.decode(SC.read_tag(rig, TAG_STROKES))


def stable_hash(v):
    """Fingerprint that survives a restart (hash() of text changes
    per Python process)."""
    return hashlib.md5(repr(v).encode("utf-8")).hexdigest()[:16]


# 0.51.11 (Leonard: Softbox_01 could no longer be retraced in Area -- "I only
# worked in the render view. There seems to be a bug"): the fingerprint took
# all channels, including brightness (wheel), colour, solo/mute -- every such change
# detached the painted surface from the light. Now only what makes position and shape of the reflection.
SHAPE_CHANNELS = ("slAzimuth", "slElevation", "slSize", "slStretch", "slRotation", "slHardness", "slFeather",
                  "slType", "slDistance", "slBeam", "slTgOn")


def shape_key(scene, rig):
    vals = []
    for c in SHAPE_CHANNELS:
        v = SC.get_chan_soft(rig, c, None)
        vals.append(round(float(v), 5) if isinstance(v, (int, float)) else v)
    pos = [SC._world_pos(rig)]
    try:
        al = SC.area_light_for(scene, rig)
        if al is not None:
            pos.append(SC._world_pos(al))
    except Exception:
        pass
    try:
        if SC.target_on(rig):
            t = SC.target_of(scene, rig)
            if t is not None:
                pos.append(SC._world_pos(t))
    except Exception:
        pass
    return ("shape1", rig.id, tuple(vals), tuple(tuple(round(float(x), 5) for x in p) for p in pos))


def sig_of(scene, rig):
    try:
        return stable_hash(shape_key(scene, rig))
    except Exception:
        return None


def painted(scene, rig):
    """Strokes of the light if it is painted and has not been changed by hand
    since (sig matches), otherwise []."""
    st = strokes_of(rig)
    if not st:
        return []
    return st if st[-1].get("sig") and st[-1].get("sig") == sig_of(scene, rig) else []


def write_strokes(scene, rig, strokes, g):
    """Strokes with world points, view and fingerprint into the tag QKPT."""
    from qkCore import strokes as ST
    ML = _ml()
    try:
        view = stable_hash(ML._GB.key)        # 0.51.1: frame buffer of the view (view_key cost 90 ms)
    except Exception:
        view = ""
    sig = sig_of(scene, rig)
    out = []
    for st in strokes:
        st = dict(st)
        if not st.get("world"):
            wp = []
            for u, v in st.get("pts") or []:
                x, y = int(min(max(u * g["W"], 0), g["W"] - 1)), int(min(max(v * g["H"], 0), g["H"] - 1))
                wp.append([round(float(t), 5) for t in tuple(g["P"][y, x]) + tuple(g["N"][y, x])]
                          if g["ok"][y, x] else None)
            st["world"] = wp
        st["view"], st["sig"] = view, sig
        out.append(st)
    SC.set_tag(rig, TAG_STROKES, ST.encode(out))
    return out


# ------------------------------------------------------------------ effect under the stroke
def _cell_weights(scene, w, g):
    """Weight w (geometry image) at the cells of the G-buffer (for
    ML._effect_raw) -- nearest pixel."""
    import numpy as np
    ML = _ml()
    GB = ML._GB
    cr = g["cr"]
    W, H = cr[6], cr[7]
    sx, sy = (GB.x1 - GB.x0) / GB.gw, (GB.y1 - GB.y0) / GB.gh
    u = (GB.x0 + (np.arange(GB.gw) + 0.5) * sx) / W
    v = (GB.y0 + (np.arange(GB.gh) + 0.5) * sy) / H
    xi = np.clip((u * g["W"]).astype(int), 0, g["W"] - 1)
    yi = np.clip((v * g["H"]).astype(int), 0, g["H"] - 1)
    inside = ((u >= 0) & (u < 1))[None, :] & ((v >= 0) & (v < 1))[:, None]
    return np.where(inside, w[np.ix_(yi, xi)], 0.0)


def share_of(scene, rig, w, g, glossy=True):
    """Share of the stroke weight w within the effect of rig (0..1)."""
    import numpy as np
    ML = _ml()
    try:
        r = ML._effect_raw(scene, rig, "glanz" if glossy else "licht")
    except Exception as e:
        SC.log("Paint (effect of %s): %s" % (getattr(rig, "name", "?"), e))
        return 0.0
    if r is None:
        return 0.0
    v = np.asarray(r[0], dtype=np.float64)
    m = float(v.max())
    if m <= 1e-12:
        return 0.0
    v = v / m
    wc = _cell_weights(scene, w, g)
    if wc.shape != v.shape:
        return 0.0
    tot = float(wc.sum())
    if tot <= 1e-12:
        return 0.0
    return float((wc * np.where(v >= EFFECT_THR, v, 0.0)).sum() / tot)


def lights_under(scene, w, g, glossy=True):
    """[{"id", "share", "scrim"}] of the kit lights under the stroke (for
    dark strokes and the eraser on non-painted lights)."""
    out = []
    for r in SC.all_rigs(scene):
        s = share_of(scene, r, w, g, glossy)
        if s > 0.0:
            out.append({"id": r.id, "share": s, "scrim": bool(SC.is_area_rig(r))})
    return sorted(out, key=lambda d: -d["share"])


# ------------------------------------------------------------------ plan
def _glossy(an, has_classes):
    from qkCore import strokefit as SF
    return (not has_classes) or an.get("cls") in SF.GLOSSY or an.get("cls") in (None, "unknown")


def solve(scene, stroke, light=None, new=False, keep=False, replace=False):
    """Plan for the stroke (without changing anything). Returns dict plan,
    rig (id or None), strokes (all strokes of the light afterwards), how."""
    from qkCore import strokefit as SF
    from qkCore import strokes as ST
    import numpy as np
    AI = _ai()
    g = geo(scene)
    has_cls = g.get("classes") is not None
    fn = mask_fn(g)
    w_new = ST.weights([dict(stroke, erase=False)], g["W"], g["H"], fn)   # area of the stroke (also eraser)
    if float(w_new.max()) <= SF.W_MIN:
        raise AI.Refused("Nothing of the product under the brush.")
    rig = None
    if light and not new:
        rig = AI.find_light(scene, light)
    erase = ST.is_erase(stroke)
    if erase:
        target = rig
        if target is None:                               # look for a painted light under the eraser
            best = 0.0
            for r in SC.all_rigs(scene):
                st = painted(scene, r)
                if not st:
                    continue
                wr = ST.weights(st, g["W"], g["H"], fn)
                ov = float((wr * w_new).sum())
                if ov > best:
                    target, best = r, ov
        if target is not None and painted(scene, target):
            strokes = painted(scene, target) + [stroke]
            plan, an, w = SF.solve(strokes, g, has_cls, mask_fn=fn)
            return {"plan": plan, "rig": target.id, "strokes": strokes, "how": "erase"}
        lights = ([{"id": target.id, "share": max(share_of(scene, target, w_new, g), SF.FLAG_MIN),
                    "scrim": bool(SC.is_area_rig(target))}] if target is not None
                  else lights_under(scene, w_new, g))
        plan, an, w = SF.solve([stroke], g, has_cls, lights=lights, mask_fn=fn)
        return {"plan": plan, "rig": plan.get("light"), "strokes": None, "how": "hold back"}
    if replace and rig is not None and not erase and int(stroke.get("sign", 1)) > 0:
        # 0.51.9: surface retraced -- it replaces everything painted for the light
        plan, an, w = SF.solve([stroke], g, has_cls, mask_fn=fn)
        return {"plan": _cover_plan(plan, stroke), "rig": rig.id, "strokes": [stroke], "how": "replace"}
    if int(stroke.get("sign", 1)) < 0:                     # dark stroke (M2, table 5.3)
        an = SF.analyse(w_new, g["P"], g["N"], g["ok"], g["eye"], g["lab"], g.get("mid"), g.get("classes"))
        lights = lights_under(scene, w_new, g, _glossy(an, has_cls))
        if rig is not None:
            lights = [l for l in lights if l["id"] == rig.id] or lights
        plan = SF.decide(an, stroke, has_cls, lights)
        return {"plan": plan, "rig": plan.get("light"), "strokes": None, "how": "darken"}
    if rig is not None:
        mine = painted(scene, rig)
        sh = 1.0 if keep else share_of(scene, rig, w_new, g)
        if sh >= PAINT_SHARE:
            if mine:
                strokes = mine + [stroke]
                plan, an, w = SF.solve(strokes, g, has_cls, mask_fn=fn)
                return {"plan": plan, "rig": rig.id, "strokes": strokes, "how": "grow"}
            ev = max(float(stroke.get("ev", 0.0)), EV_KEEP)
            return {"plan": {"kind": "brighten", "ev": ev, "share": round(sh, 3)}, "rig": rig.id,
                    "strokes": None, "how": "brighten"}
    plan, an, w = SF.solve([stroke], g, has_cls, mask_fn=fn)
    return {"plan": _cover_plan(plan, stroke), "rig": None, "strokes": [stroke], "how": "new"}


COVER_KINDS = ("reflect", "band", "scrim")


def _cover_plan(plan, stroke):
    """0.51.12 (Leonard: "on the windscreen not the whole screen is
    considered" -- chosen: "on the principle of moving"): a circled
    surface that should be reflected gets the fixture that covers it
    entirely (qkCore.cover) instead of an estimate from the distribution."""
    if not stroke.get("poly") or plan.get("kind") not in COVER_KINDS:
        return plan
    return dict(plan, kind="cover", fallback=plan["kind"])


AREA_POOL_TILT = 10.0      # 0.51.13: degrees -- spot for a circled surface almost from the front
AREA_SAMPLES = 6000        # 0.51.12: points of the surface for the cover (all of the edge, inside thinned out)


def area_samples(stroke, g):
    """World points P and normals N of the circled surface: all edge pixels and
    an even grid inside (only where the product is), plus the point
    of the surface nearest to its centroid (u, v)."""
    import numpy as np
    from qkCore import strokes as ST
    m = (ST.raster(stroke, g["W"], g["H"]) >= 0.5) & np.asarray(g["ok"], dtype=bool)
    if not m.any():
        return None, None, None
    ay, ax = np.nonzero(m)
    k = int(np.argmin((ax - ax.mean()) ** 2 + (ay - ay.mean()) ** 2))
    at = (float(ax[k]) / g["W"], float(ay[k]) / g["H"])          # like strokefit._uv
    inner = m.copy()
    inner[1:, :] &= m[:-1, :]
    inner[:-1, :] &= m[1:, :]
    inner[:, 1:] &= m[:, :-1]
    inner[:, :-1] &= m[:, 1:]
    edge = m & ~inner
    ey, ex = np.nonzero(edge)
    iy, ix = np.nonzero(inner)
    if len(ex) > AREA_SAMPLES // 2:
        k = int(math.ceil(len(ex) / (AREA_SAMPLES / 2.0)))
        ex, ey = ex[::k], ey[::k]
    if len(ix) > AREA_SAMPLES // 2:
        k = int(math.ceil(len(ix) / (AREA_SAMPLES / 2.0)))
        ix, iy = ix[::k], iy[::k]
    ys = np.concatenate([ey, iy])
    xs = np.concatenate([ex, ix])
    P, N = np.asarray(g["P"])[ys, xs], np.asarray(g["N"])[ys, xs]
    # 0.51.13: only the main surface (frame/edges removed, things seen through glass onto the pane)
    from qkCore import cover as CV
    lab = g.get("lab")
    lab = np.asarray(lab)[ys, xs] if lab is not None and np.asarray(lab).shape[:2] == m.shape else None
    P, N, info = CV.main_surface(P, N, lab, g["eye"])
    _LAST["area"] = info
    return P, N, at


# ------------------------------------------------------------------ execute
def _px(uv, cr):
    return _ai()._kpx(uv, cr)


def _new_or(scene, rig_id):
    return _ai().find_light(scene, rig_id) if rig_id else None


def _ok(res, what):
    if not res.get("ok"):
        raise _ai().Refused("%s: %s" % (what, res.get("reason")))
    return res


def _flag_poly(stroke, g, cr):
    """Outline of the stroke (weight 0.3) in kit pixels, at most POLY_MAX points."""
    from qkCore import strokes as ST
    lines = ST.outline(stroke, g["W"], g["H"], level=0.3)
    if not lines:
        return None
    ln = max(lines, key=len)
    kx, ky = cr[6] / float(g["W"]), cr[7] / float(g["H"])
    pts = [((x + 0.5) * kx - 0.5, (y + 0.5) * ky - 0.5) for x, y in ln]
    step = max(1, int(math.ceil(len(pts) / float(POLY_MAX))))
    pts = pts[::step]
    return [(int(round(x)), int(round(y))) for x, y in pts] if len(pts) >= 3 else None


def apply(scene, sol, stroke):
    """Run the plan. Returns the rig (or None if deleted)."""
    from qkCore import place as PC
    import studio_build as B
    AI, ML = _ai(), _ml()
    plan, rid = sol["plan"], sol.get("rig")
    kind = plan["kind"]
    cr = ML.camera_rays(scene)
    old = _new_or(scene, rid) if sol.get("strokes") is not None or kind in ("delete", "brighten") else None
    keep_old = old
    if kind == "refuse":
        raise AI.Refused(plan.get("reason") or "Nothing to do here.")
    if kind == "delete":
        if old is not None:
            B.delete(scene, [old])
            SC.sync_intensities(scene)
            SC.run_soft("octane.refresh")
        return None
    if kind == "brighten":
        cur = SC._f(old, "slIntensity", 1.0)
        AI.edit(scene, old.id, intensity=cur * 2.0 ** float(plan["ev"]))
        return old
    if kind == "flag":
        _ok(AI.flag(scene, plan["light"], at=plan["at"], size=plan.get("size", 0.3), soft=plan.get("soft", 1.5)),
            "Flag")
        return AI.find_light(scene, plan["light"])
    if kind == "flagcard":
        g = geo(scene)
        poly = _flag_poly(stroke, g, cr)
        rig = AI.find_light(scene, plan["light"])
        if poly:
            ML.card_create(scene, rig, None, None, poly=poly)
        else:
            ML.card_create(scene, rig, _px(plan["at"], cr))
        return rig
    reuse = old is not None
    if kind == "scrim":
        rig = ML.scrim_apply(scene, _px(plan["at"], cr), _px(plan["to"], cr))
        if old is not None:                              # re-solve: new scrim, old light gone
            try:
                name = old.name
                B.delete(scene, [old])
                rig = AI.find_light(scene, rig.id)
                rig.name = name
            except Exception as e:
                SC.log("Paint (replace %s): %s" % (rid, e))
            keep_old = None
        if plan.get("lamp"):
            try:
                idx = ML.scrim_lamp_op(scene, rig, "add", 0, _px(plan["lamp_at"], cr))
                h = float(plan.get("hardness", 0.5))
                SC.spot_edit(scene, rig, idx, {"size": max(0.2, 0.9 * h + 0.3), "soft": 1.0 + 3.0 * (1.0 - h)})
                SC.push_scrim(scene, rig)
            except Exception as e:
                SC.log("Paint (lamp on the scrim): %s" % e)
        reuse = False                                    # scrim_apply has reconciled (0.51.1: not a second time)
    elif kind == "reflect":
        P, N, V, _eye = AI._hit(scene, _px(plan["at"], cr))
        D, piv = PC.method_dir("reflect", P, N, V, None, PC.EDGE_BACK)
        if old is not None and SC.rig_type(old) != "octa" and not SC.is_area_rig(old):
            old = None                                   # HDR light does not stay for a dab
        rig = AI._apply_place(scene, old, D, piv, kind="octa", at=P)
        SC.sync_intensities(scene)
    elif kind == "cover":
        rig, note = _apply_cover(scene, plan, stroke, old)
        if note:
            plan["hint"] = note
        if rig is None:                                   # no cover possible: the old calculation
            return apply(scene, dict(sol, plan=dict(plan, kind=plan.get("fallback", "band"))), stroke)
        if old is not None and rig.id == old.id:
            keep_old = None
    elif kind == "band":
        res = _ok(AI.place_gradient(scene, frm=plan["frm"], to=plan["to"], light=old.id if old is not None else None,
                                    kind="softbox", view=True, across=plan.get("across"),
                                    even=bool(plan.get("even")),
                                    hdr=False), "Gradient")             # Leonard: new lights area, HDR only with Alt (M2)
        rig = AI.find_light(scene, res["light"]["id"])
    elif kind in ("pool", "illum"):
        hits = [AI._hit(scene, _px(plan["at"], cr)), AI._hit(scene, _px(plan["to"], cr))]
        if kind == "pool" and plan.get("normal") and hits[0] is not None:
            # 0.51.10: surface circled -- the patch lies across the mean normal
            n_ = tuple(float(v) for v in plan["normal"])
            P_, N_, V_, eye_ = hits[0]
            if sum(a * b for a, b in zip(n_, V_)) > 0:     # towards the camera
                n_ = tuple(-v for v in n_)
            hits[0] = (P_, n_, V_, eye_)
        if old is not None and SC.rig_type(old) != ("spot" if kind == "pool" else SC.rig_type(old)):
            old = None
        kw = {}
        if kind == "pool" and plan.get("normal"):
            kw["tilt"] = AREA_POOL_TILT                  # 0.51.13: surface circled -> from the front, round
        rig = ML.brush_apply(scene, "spot" if kind == "pool" else "licht", hits, old, False, **kw)   # reconciles itself
    elif kind in ("edge", "shadow"):
        res = _ok(AI.place(scene, kind, at=plan["at"], light=old.id if old is not None else None, view=True), kind)
        rig = AI.find_light(scene, res["light"]["id"])
    else:
        raise AI.Refused("Unknown plan %r." % kind)
    old = keep_old
    if old is not None and rig is not None and rig.id != old.id:
        # the kind has changed (e.g. band -> light patch): new light, the old one gone
        try:
            name = old.name
            B.delete(scene, [old])
            rig = AI.find_light(scene, rig.id)
            rig.name = name
        except Exception as e:
            SC.log("Paint (replace %s): %s" % (rid, e))
        reuse = False
    # shape and edge like the brush
    patch = {}
    if plan.get("hardness") is not None:
        patch["hardness"] = float(plan["hardness"])
    if kind == "reflect":
        patch.update(size=float(plan["size_deg"]), stretch=float(plan.get("stretch", 1.0)),
                     rot=float(plan.get("rotation", 0.0)))
    if patch:
        try:
            AI.edit(scene, rig.id, **patch)
        except Exception as e:
            SC.log("Paint (shape of %s): %s" % (rig.name, e))
    ev = float(stroke.get("ev", 0.0))
    if not reuse:
        # 0.51.5: new light just under white, the wheel on the brush shifts that (EV)
        cur = SC._f(rig, "slIntensity", 1.0)
        raw = auto_level(scene, rig) if AUTO_LEVEL else None
        lvl = level_watts(rig, raw)
        I = (lvl if lvl is not None else cur) * 2.0 ** ev
        if abs(I - cur) > 1e-9 * max(1.0, cur):
            try:
                AI.edit(scene, rig.id, intensity=I)
            except Exception as e:
                SC.log("Paint (intensity): %s" % e)
        _LAST["level"] = {"auto": raw is not None, "intensity": round(I, 5), "ev": ev}
    return rig


COVER_REFIT = 0.03         # distance after creation (clearance to the model) this much different: cover again


def _apply_cover(scene, plan, stroke, old):
    """Fixture whose reflection fully covers the surface. (rig, hint) or
    (None, reason) -- then apply computes as before 0.51.12."""
    from qkCore import cover as CV
    from qkCore import place as PC
    AI, ML = _ai(), _ml()
    g = geo(scene)
    Ps, Ns, at = area_samples(stroke, g)
    if Ps is None or len(Ps) < 3:
        return None, None
    cr = ML.camera_rays(scene)
    try:
        P, N, V, _eye = AI._hit(scene, _px(at, cr))
    except AI.Refused:
        return None, None
    D0, piv = PC.method_dir("reflect", P, N, V, None, PC.EDGE_BACK)
    if old is not None and (not SC.is_area_rig(old) or SC.rig_type(old) != "softbox" or SC.lamp_dicts(old)):
        old = None                                        # gradient/lamps/other kind: new (apply deletes the old one)
    L = SC._f(old, "slDistance", 1.0) if old is not None else ML.new_light_distance(scene, piv, D0, at=P)
    f = CV.fit(Ps, Ns, g["eye"], piv, L)
    if f is None:
        SC.log("Area: no cover found (%d points) – fitted as before." % len(Ps))
        return None, None
    rig = AI._apply_place(scene, old, f["dir"], piv, kind="softbox", dist=L, at=P)
    rig = AI.find_light(scene, rig.id)
    L2 = SC._f(rig, "slDistance", L)
    if abs(L2 - L) > COVER_REFIT * L:                     # moved further away (not in the model): cover again
        f2 = CV.fit(Ps, Ns, g["eye"], piv, L2)
        if f2 is not None:
            f = f2
            AI.edit(scene, rig.id, az=f["az"], el=f["el"])
    patch = {"size": f["size"], "stretch": f["stretch"], "rot": f["rot"]}
    if plan.get("hardness") is not None:
        patch["hardness"] = float(plan["hardness"])
    AI.edit(scene, rig.id, **patch)
    inf = _LAST.get("area") or {}
    SC.log("Area: %s covers %d points – size %.1f°, stretch %.2f, rotation %.0f°%s (%s: on %s, behind %s, dropped %s)" % (
        rig.name, f["n"], f["size"], f["stretch"], f["rot"], " (limited)" if f["clipped"] else "",
        inf.get("mode"), inf.get("on"), inf.get("behind"), inf.get("dropped")))
    note = ("The area needs a larger light than a softbox can be – it is covered as far as possible"
            if f["clipped"] else None)
    return rig, note


def level_role(rig):
    """"spot", "area" (area fixtures) or None (HDR lights: different unit)."""
    try:
        if not SC.is_area_rig(rig):
            return None
        return "spot" if SC.rig_type(rig) == "spot" else "area"
    except Exception:
        return None


def level_watts(rig, lvl):
    """0.51.12: intensity of a new light within watt limits (LEVEL_RANGE); without
    an estimate the default (LEVEL_DEFAULT). HDR lights unchanged."""
    role = level_role(rig)
    if role is None:
        return lvl
    lo, hi = LEVEL_RANGE[role]
    if lvl is None:
        return LEVEL_DEFAULT[role]
    out = min(max(float(lvl), lo), hi)
    if abs(out - float(lvl)) > 1e-9:
        SC.log("Paint: %s at %.3g W (estimate %.4g W outside %g–%g W)." % (
            getattr(rig, "name", "light"), out, float(lvl), lo, hi))
    return out


def auto_level(scene, rig):
    """Intensity just under white (ML.auto_level) over the displayed image
    of the render view, or None (then the default intensity stays)."""
    ML = _ml()
    still = None
    try:
        import studio_paintview as PV
        still = PV.still_now()
    except Exception as e:
        SC.log("Paint (image): %s" % e)
    try:
        I, info = ML.auto_level(scene, rig, still)
    except Exception as e:
        SC.log("Paint (auto level): %s" % e)
        return None
    if I is None:
        SC.log("Paint: %s keeps its intensity (%s)." % (rig.name, info))
        return None
    SC.log("Paint: %s at intensity %.4g – just under white%s." % (
        rig.name, I, " over the image" if info.get("base") else ""))
    return I


def paint(scene=None, stroke=None, light=None, new=False, keep=False, dry=False, view=False, replace=False):
    """One stroke (qkCore.strokes) -> light. light: selected kit light (id/
    name) or None; new: always a new one; keep (Alt): onto the selected
    light, even outside its effect; dry: only the plan; view: from the
    render view (never a test render). Result like the AI commands: ok, reason,
    light, plan, how."""
    from qkCore import strokes as ST
    AI = _ai()
    if not stroke or not stroke.get("pts"):
        return {"ok": False, "reason": "A stroke needs at least one point."}
    stroke = ST.make(stroke["pts"], **{k: v for k, v in stroke.items() if k not in ("pts", "v")})
    t0 = time.time()

    def run(scene):
        sol = solve(scene, stroke, light, new, keep, replace)
        t1 = time.time()
        out = {"plan": {k: v for k, v in sol["plan"].items() if k != "an"}, "how": sol["how"],
               "analysis": sol["plan"].get("an"), "ms_solve": round(1000.0 * (t1 - t0), 1)}
        if sol["plan"].get("hint"):
            out["note"] = sol["plan"]["hint"]
        if dry:
            return out
        _LAST["level"] = None
        rig = apply(scene, sol, stroke)
        if sol["plan"].get("hint") and not out.get("note"):
            out["note"] = sol["plan"]["hint"]           # 0.51.12: hint from the creation (cover limited)
        scene = modo.Scene()
        if rig is not None:
            rig = AI.find_light(scene, rig.id)
            if sol.get("strokes"):
                write_strokes(scene, rig, sol["strokes"], geo(scene))
            out["light"] = AI.light_brief(scene, rig.id)
            if _LAST["level"]:
                out["level"] = _LAST["level"]
        else:
            out["light"] = None
            out["note"] = "Light removed – everything painted for it is erased."
        out["ms_apply"] = round(1000.0 * (time.time() - t1), 1)
        return out
    return AI._act(scene, "paint", run, need_geo=not view, changes=True)
