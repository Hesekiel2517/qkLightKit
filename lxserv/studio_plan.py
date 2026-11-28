#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_plan.py
#
# 0.44.4 Plan View (Plan 4.9 item 5): top view in the Light Studio.
#   state(scene)                    what the top view shows (world coordinates)
#   move(scene, rig, what, P)       light (what "light") or pivot/target
#                                   ("pivot") to the world point P
# Library (no bless): reload without restart. The command for it,
# studio.planMove, lives in studio_plancmds.py.

import math

import modo

import studio_config as SC
from qkCore import arealight as AL
from qkCore import placement as PL
from qkCore import vec

MIN_DIST = 0.03          # light never closer than 3 cm to its pivot


class Refused(Exception):
    pass


def _pos3(v):
    return tuple(round(float(x), 6) for x in v)


def _cameras(scene):
    """Render cameras: name, position, view direction, horizontal angle of view;
    active = the camera currently rendering (cameraIndex)."""
    out = []
    cams = SC.render_cameras(scene)
    try:
        cur = SC.render_camera(scene)
        cur_id = cur.id if cur is not None else None
    except Exception:
        cur_id = None
    try:
        r = scene.renderItem
        aspect = float(r.channel("resX").get()) / max(1.0, float(r.channel("resY").get()))
    except Exception:
        aspect = 16.0 / 9.0
    for cam in cams:
        if cam is None:
            continue
        try:
            p, _x, _y, z = SC.world_frame(cam)
            fwd = vec.norm(vec.scale(z, -1.0))
            try:
                f = float(cam.channel("focalLen").get())
                ax = float(cam.channel("apertureX").get())
                ay = float(cam.channel("apertureY").get())
                # Modo fits the film to the image format (width leads if wider)
                film_w = ax if ax / max(ay, 1e-9) >= aspect else ay * aspect
                hfov = math.degrees(2.0 * math.atan(film_w / (2.0 * max(f, 1e-6))))
            except Exception:
                hfov = 40.0
            out.append({"id": cam.id, "name": cam.name, "pos": _pos3(p), "dir": _pos3(fwd),
                        "hfov": round(hfov, 3), "active": cam.id == cur_id})
        except Exception:
            continue
    if not out:                          # scene without linked render cameras
        cam = SC.render_camera(scene)
        if cam is not None:
            p, _x, _y, z = SC.world_frame(cam)
            out.append({"id": cam.id, "name": cam.name, "pos": _pos3(p),
                        "dir": _pos3(vec.norm(vec.scale(z, -1.0))), "hfov": 40.0, "active": True})
    return out


def _boxes(scene):
    from qkModel import bounds as BB
    allb = SC.product_world_boxes(scene)
    prod = BB.product_boxes(allb)
    ids = set(id(b) for b in prod)
    return ([[_pos3(b[0]), _pos3(b[1])] for b in prod],
            [[_pos3(b[0]), _pos3(b[1])] for b in allb if id(b) not in ids])


def state(scene=None):
    """{"lights": [...], "products": [[min, max]], "others": [[min, max]],
    "cameras": [...], "sphere": [C, R] or None, "move": command present?}
    Light: id, name, type (index as in the mixer), mode, pos (luminaire, world),
    aim (pivot/target/reference point), xdir (width direction), width,
    dist, selected, on, kelvin."""
    import sys
    from qkLight_lx import scene_model as SM
    from qkModel import pose as MPo
    scene = scene or modo.Scene()
    prods, others = _boxes(scene)
    canvas = SC.find_by_role(scene, "canvas")
    C, R = SC.canvas_frame(scene)
    rows = {}
    for d in SM.snapshot(scene):
        rows[d["id"]] = d
    any_solo = any(d.get("solo") for d in rows.values())
    lights = []
    for L, _iss, _raw in SM.read_all(scene):
        d = rows.get(L.item, {})
        rig = scene.item(L.item) if L.item else None
        if rig is None:
            continue
        on = (not d.get("mute")) and (d.get("solo") or not any_solo) and d.get("in_look", True)
        e = {"id": L.item, "name": L.name, "type": L.type_index, "mode": L.place.mode,
             "selected": bool(d.get("selected")), "on": bool(on),
             "kelvin": float(d.get("kelvin", 5600.0) or 5600.0)}
        if not L.is_area:                           # HDR light: on the studio sphere
            az = float(d.get("azimuth", L.place.az))
            el = float(d.get("elevation", L.place.el))
            Dk = PL.dir_from_az_el(az, el)
            e.update({"pos": _pos3(vec.add(C, vec.scale(Dk, R))), "aim": _pos3(C), "hdr": True,
                      "az": az, "el": el, "width": 2.0 * R * math.sin(math.radians(min(170.0, L.size)) * 0.5),
                      "xdir": _pos3((math.cos(math.radians(az)), 0.0, -math.sin(math.radians(az)))),
                      "dist": R})
        else:
            area = SC.area_light_for(scene, rig)
            if area is None:
                continue
            pos, x, _y, _z = SC.world_frame(area)
            try:
                w = float(area.channel("width").get()) * vec.length(x)
            except Exception:
                w = 0.2
            aim = MPo.aim_point(L.place)
            e.update({"pos": _pos3(pos), "aim": _pos3(aim), "hdr": False, "width": round(w, 5),
                      "xdir": _pos3(vec.norm(x)), "dist": round(vec.dist(pos, aim), 5)})
        lights.append(e)
    return {"lights": lights, "products": prods, "others": others, "cameras": _cameras(scene),
            "sphere": [_pos3(C), float(R)] if canvas is not None else None,
            "move": "studio_plancmds" in sys.modules}


def move(scene, rig, what, P):
    """Light or pivot to the world point P. Orbit/Target: the light then
    keeps aiming at the (possibly new) pivot; Free: the light is
    moved, the orientation stays (the reference point moves with it); HDR lights
    get the direction from the sphere centre to P (height stays unless y
    is set). Returns (pos, aim) afterwards."""
    import studio_ai as AI
    import studio_markerlib as ML
    P = tuple(float(v) for v in P)
    if SC.rig_type(rig) == "kugel":
        C, _R = SC.canvas_frame(scene)
        d = vec.sub(P, C)
        if math.hypot(d[0], d[2]) < 1e-6:
            raise Refused("Drag the HDR light away from the centre of the studio.")
        az, el = PL.az_el_from_dir(d)
        if what == "height":
            el = max(-89.0, min(89.0, el))
        else:
            el = SC._f(rig, "slElevation", 0.0)
        ML.apply_brush_light(scene, "licht", {"type": "kugel", "az": az, "el": el}, rig)
        SC.sync_intensities(modo.Scene())
        return P, C
    pos, aim = AI._light_frame(scene, rig)
    mode = SC.place_mode(rig)
    if what in ("light", "height"):
        if mode == "free":
            delta = vec.sub(P, pos)
            _p, x, y, z = SC.world_frame(SC.area_light_for(scene, rig))
            keep = (vec.norm(x), vec.norm(y), vec.norm(z))
            d = vec.sub(pos, aim)
            AI._apply_place(scene, rig, vec.norm(d), vec.add(aim, delta), dist=vec.length(d), keep_frame=keep)
        else:
            d = vec.sub(P, aim)
            if vec.length(d) < MIN_DIST:
                raise Refused("The light would stand on its pivot.")
            AI._apply_place(scene, rig, vec.norm(d), aim, dist=vec.length(d))
    elif what == "pivot":
        if mode == "free":
            raise Refused("Free lights have no pivot -- switch to Orbit or Target to aim at a point.")
        d = vec.sub(pos, P)
        if vec.length(d) < MIN_DIST:
            raise Refused("The pivot would lie on the light.")
        AI._apply_place(scene, rig, vec.norm(d), P, dist=vec.length(d))
    else:
        raise ValueError("what: light, pivot or height, not %r" % (what,))
    scene = modo.Scene()
    if mode == "free" and what in ("light", "height"):
        pos1, _aim1 = AI._light_frame(scene, rig)
        keep_look_free(rig, vec.dist(pos, aim), vec.dist(pos1, aim))
    SC.sync_intensities(scene)
    return AI._light_frame(scene, rig)


def keep_look_free(rig, d_old, d_new):
    """0.44.4.4 (Leonard: in the studio editor the wheel changes the distance, "the
    light adjusted its size automatically so brightness and
    reflection stayed identical" -- "the same in the plan view, so
    you can move things faster"): Orbit and Target do this by themselves
    (slSize is an angle seen from the pivot, intensity is a luminance).
    Free lights take their reference point along; their distance to the previous
    reference point (the product) changes, the card stayed the same size (live:
    25 -> 27.3 degrees seen from the product). Now the card grows or shrinks so
    that it looks the same size from there. Returns the new angle or None."""
    if d_old <= 0.0 or d_new <= 0.0 or abs(d_new - d_old) < 1e-7:
        return None
    s0 = SC._f(rig, "slSize", 20.0)
    s1 = AL.size_seen_from(s0, d_old, d_new)
    if abs(s1 - s0) > 1e-9:
        SC.set_chan_soft(rig, "slSize", s1)
    return s1


__all__ = ["state", "move", "keep_look_free", "Refused", "MIN_DIST"]
