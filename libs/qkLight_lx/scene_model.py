# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Modo side of the light model: read the studio lights of a scene into
qkModel.Light (0.43.1) and turn them into the rows the Light Studio
views poll (ModoIO.snapshot).

Read only, safe from Qt callbacks (modo API reads, no commands).

Since 0.43.2 every row value comes from the model, the lamps too (all in
the QKL1 tag). The lamp keys keep the form the Dome View and qkCore.lobe
use (first lamp as spot_*, the others in "spots").
"""

import json

import lx
import modo

from qkCore import placement as PL
from qkModel import pose as P
from qkModel import rig42 as R42
from qkModel.light import AFFECTS

TAG_ROLE = "SLKR"


def _tag(item, tag):
    try:
        return item.readTag(tag)
    except Exception:
        return None


def _world_pos(item):
    try:
        m = lx.object.Matrix(item.channel("worldMatrix").get()).Get4()
        return (float(m[3][0]), float(m[3][1]), float(m[3][2]))
    except Exception:
        return None


def _world_axes(item):
    try:
        m = lx.object.Matrix(item.channel("worldMatrix").get()).Get4()
        return tuple(tuple(float(v) for v in m[i][:3]) for i in range(3))
    except Exception:
        return None


def rigs(scene):
    return [it for it in scene.iterItems("locator") if _tag(it, TAG_ROLE) == "rig"]


def raw_channels(item, names=R42.READ_CHANNELS):
    out = {}
    for n in names:
        try:
            ch = item.channel(n)
            if ch is None:
                continue
            v = ch.get()
            if v is not None:
                out[n] = v
        except Exception:
            continue
    return out


TAG_HDR_SHAPE = "QKHS"      # 0.46.2: shape of an HDR light (round | rect | octa)


def raw_tags(item):
    return dict((t, _tag(item, t)) for t in R42.TAGS + (TAG_HDR_SHAPE,) if _tag(item, t))


def cards_by_light(scene):
    """{rig ident: [QKFC dict + item]} -- scans all meshes, so only on
    demand (not in the polled snapshot)."""
    out = {}
    for m in scene.iterItems("mesh"):
        t = _tag(m, R42.TAG_CARD)
        if not t:
            continue
        try:
            d = json.loads(t)
        except ValueError:
            continue
        d["item"] = m.id
        out.setdefault(d.get("light"), []).append(d)
    return out


def read_rig(scene, rig, cards=None):
    """(Light, issues, raw) for one rig; raw = (channels, tags)."""
    chans = raw_channels(rig)
    tags = raw_tags(rig)
    target = None
    tid = tags.get(R42.TAG_TARGET)
    if tid:
        try:
            target = _world_pos(scene.item(tid))
        except Exception:
            target = None
    L, issues = R42.light_from_rig42(chans, tags, pivot=_world_pos(rig) or (0.0, 0.0, 0.0),
                                     target=target, cards=(cards or {}).get(rig.id, ()),
                                     name=rig.name, item=rig.id,
                                     frame=_world_axes(rig) if chans.get("slPlaceMode", 0) == 2 else None)
    return L, issues, (chans, tags)


def read_all(scene, with_cards=False):
    """[(Light, issues, raw)] in the kit's order (SLKO)."""
    cards = cards_by_light(scene) if with_cards else None
    out = []
    for rig in rigs(scene):
        try:
            out.append(read_rig(scene, rig, cards))
        except Exception as e:                       # one broken rig must not hide the others
            lx.out("qkLight: reading %s failed: %s" % (rig.name, e))
    out.sort(key=lambda t: t[0].order)
    return out


# ---------------------------------------------------------------------------
# Rows for the Light Studio (same keys as 0.42.2)
# ---------------------------------------------------------------------------

def _lamp_keys(light):
    """Lamp keys in the form the Dome View and qkCore.lobe use: the first
    lamp as spot_*, the others in "spots". No lamps: spot_mix 0 (uniform)."""
    from qkModel.light import Lamp
    lamps = light.lamps
    first = lamps[0] if lamps else Lamp()
    return {
        "spot_mix": light.lamp_mix if lamps else 0.0,
        "spot_size": first.size,
        "spot_soft": first.soft,
        "spot_tilt": first.tilt,
        "spot_tilt_dir": first.dir,
        "spot_shape": first.shape,                      # 0.44.2
        "spot_col": tuple(float(c) * first.gain for c in first.rgb),
        "spot_gain": first.gain,
        "spot_rgb": tuple(first.rgb),
        "spots": [R42.lamp_to_0_42(l) for l in lamps[1:]],
        "spot_x": first.x,
        "spot_y": first.y,
        "lamps": len(lamps),
    }


def row(light, raw, selected=(), eye=None, canvas=None, look=None):
    """Snapshot row for one light. eye: render camera position (pins);
    canvas: (C, R) of the studio sphere (pins of HDR lights); look: id of
    the active look (0.43.6, None = no look filter)."""
    L = light
    d = {
        "id": L.item, "name": L.name, "group": L.group,
        "solo": L.solo, "mute": L.mute,
        "intensity": L.intensity, "kelvin": L.kelvin, "use_kelvin": L.use_kelvin,
        "pin": L.pin.strength, "type": L.type_index,
        "azimuth": L.place.az, "elevation": L.place.el,
        "size": L.size, "stretch": L.stretch, "rotation": L.rot,
        "hardness": L.hardness, "feather": L.feather, "distance": L.place.dist,
        "beam": L.beam, "vis": AFFECTS.index(L.affects), "use_kelvin_": L.use_kelvin,
        "tint": tuple(L.gel),
        "selected": L.item in selected,
        "pinned": False,
        "mode": L.place.mode,                       # 0.43.5
        "aim_yaw": L.place.aim_yaw, "aim_pitch": L.place.aim_pitch,
        "grid": L.grid.on, "grid_angle": L.grid.angle, "grid_soft": L.grid.softness,
        "looks": L.looks if L.looks == "all" else list(L.looks),      # 0.43.6
        "in_look": True if look is None else L.in_look(look),
        "hdr_shape": ((raw[1] if raw else {}) or {}).get(TAG_HDR_SHAPE) or "round",   # 0.46.2
    }
    d.update(_lamp_keys(L))
    if L.place.mode == "target":
        d["azimuth"], d["elevation"], d["distance"] = P.aim_az_el_dist(L.place)
        d["target"] = True
    elif L.pin.active and eye is not None:
        c, r = (None, None) if L.is_area else (canvas or (None, None))
        d["azimuth"], d["elevation"] = PL.pinned_az_el_rel(
            L.place.az, L.place.el, L.pin.p, L.pin.n, L.pin.eye, eye, L.pin.strength, c, r)
        d["pinned"] = True
    return d


def snapshot(scene=None):
    """Rows of all studio lights for the Light Studio views."""
    try:
        scene = scene or modo.Scene()
        selected = set(i.id for i in scene.selected)
    except Exception:
        return []
    lights = read_all(scene)
    if not lights:
        return []
    eye = canvas = None
    if any(L.pin.active for L, _i, _r in lights):
        try:
            import studio_config as SC
            eye = SC.camera_eye(scene)
            canvas = SC.canvas_frame(scene)
        except Exception:
            pass
    try:
        import studio_config as SC
        look = SC.active_look_id(scene)
    except Exception:
        look = None
    lws = None                       # 0.48.6: with a look sequence the studio shows what is lit right now
    try:
        import studio_lookseq as LQ
        lws = LQ.weights_now(scene)
    except Exception:
        lws = None
    out = []
    for L, _issues, raw in lights:
        try:
            d = row(L, raw, selected, eye, canvas, look)
            if lws is not None:
                try:
                    w = LQ.rig_weight_now(scene.item(L.item), lws)
                    d["in_look"] = w > 0.0
                    d["seq_weight"] = w
                except Exception:
                    pass
            out.append(d)
        except Exception as e:
            lx.out("qkLight: row for %s failed: %s" % (L.name, e))
    return out
