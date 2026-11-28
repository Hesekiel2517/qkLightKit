# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_ai.py
#
# 0.43.7 AI-0, part 1 (claude/qkLight_KI_Konzept.md sections 3.1-3.4):
# the layer through which an AI uses the kit. All functions return
# plain dicts (JSON), image values normalized (0..1, top left).
#
#   describe(scene)                    camera, pass, looks, kit lights,
#                                      foreign lights, product parts + material
#   snapshot_save / snapshot_restore   render settings, camera, pass,
#                                      active look, channels set by
#                                      motive_activate (tag QKAS on the render item)
#   motive_activate(scene, pass)       pull a pass's values into the base
#                                      without changing the pass data
#   light_create(...)                  light in camera view, target = product part
#   edit(scene, light, **patch)        values via kit command (studio.set ...)
#   render_preview(scene, ...)         0.43.8: small Octane test render (EXR with
#                                      Position + Object ID), settings restored,
#                                      PNG preview, measurements per product part
#   0.43.9 (part 3): image commands with (u, v) 0..1 and geometry from the
#   test render (without Octane viewport): hit, surfaces, scrim, scrim_edit,
#   lamp, lamp_edit, gradient, flag, flag_edit, flag_card, shadow, brush;
#   adopt / unadopt foreign area lights (studio_adopt)
#
# Call via the bridge: import studio_ai as AI; AI.describe(modo.Scene())
# NO server (no lx.bless).

import json
import math
import os
import time

import lx
import modo

import numpy as np

import studio_config as SC
import studio_looks as LK
from qkAI import camdir as CD
from qkAI import material as MT
from qkAI import measure as ME
from qkCore import vec

TAG_SNAP = "QKAS"                 # on the render item: {name: snapshot}
RENDER_CHANS = ("resX", "resY", "oc_maxsamples", "cameraIndex")
LIGHT_TYPES = ("areaLight", "spotLight", "pointLight", "sunLight", "domeLight",
               "cylinderLight", "photometryLight", "meshLight", "portal")


def _r(v, n=4):
    if isinstance(v, (tuple, list)):
        return [_r(x, n) for x in v]
    if isinstance(v, float):
        return round(v, n)
    return v


def _scene(scene):
    return scene or modo.Scene()


# ---------------------------------------------------------------------------
# camera
# ---------------------------------------------------------------------------
def camera_rays(scene):
    import studio_markerlib as ML
    return ML.camera_rays(scene)


def project_norm(scene, P, cr=None):
    """World point -> (u, v) normalized or None (behind the camera)."""
    import studio_markerlib as ML
    cr = cr or camera_rays(scene)
    p = ML.project(scene, P, cr)
    if p is None:
        return None
    return _r(CD.to_norm(p[0], p[1], cr[6], cr[7]))


def camera_info(scene, cr=None):
    cam = SC.render_camera(scene)
    cr = cr or camera_rays(scene)
    eye, X, Y, Z, hw, hh, W, H = cr
    return {"name": cam.name if cam else None, "id": cam.id if cam else None,
            "pos": _r(eye), "forward": _r(vec.scale(Z, -1.0)), "up": _r(Y), "right": _r(X),
            "res": [int(W), int(H)],
            "fov_deg": [_r(math.degrees(2.0 * math.atan(hw)), 2), _r(math.degrees(2.0 * math.atan(hh)), 2)],
            "focal_mm": _r(1000.0 * float(SC.get_chan_soft(cam, "focalLen", 0.05) or 0.05), 2) if cam else None}


# ---------------------------------------------------------------------------
# materials and product parts
# ---------------------------------------------------------------------------
MAT_KEYS = ("albedo", "diffuse", "metallic", "specular", "roughness", "transmission",
            "opacity", "ior", "coating", "sheen")


def _node_values(node):
    v = {"node_type": node.type, "node": node.name}
    for k in MAT_KEYS:
        if not SC.has_chan(node, k):
            continue
        val = SC.get_chan_soft(node, k, None)
        if isinstance(val, (int, float)):
            v[k] = float(val)
        for src, _c in SC.link_sources(node, k):
            if src.type == "cmOctaneRgbSpectrum":
                v[k + "_rgb"] = [float(SC.get_chan_soft(src, "color." + a, 0.0) or 0.0) for a in "RGB"]
            elif src.type == "cmOctaneImage":
                v[k + "_texture"] = str(SC.get_chan_soft(src, "filename", "") or "")
    if "albedo" not in v and "diffuse" in v:              # Diffuse/Glossy: the colour is called diffuse
        v["albedo"] = v["diffuse"]
    if "albedo_rgb" not in v and "diffuse_rgb" in v:
        v["albedo_rgb"] = v["diffuse_rgb"]
    return v


def materials(scene):
    """{material tag: summary} from the masks of the shader tree."""
    out = {}
    for m in scene.iterItems("mask"):
        try:
            pt = m.channel("ptag").get()
        except Exception:
            continue
        if not pt or pt in out:
            continue
        info = {"mask": m.name}
        for c in m.children():
            if c.type != "material.octaneRenderer":
                continue
            src = SC.link_sources(c, "oc_materialnode")
            if src:
                vals = _node_values(src[0][0])
                info.update(MT.classify(vals))
                info["node"] = vals["node"]
                info["node_type"] = vals["node_type"]
                if any(k.endswith("_texture") for k in vals):
                    info["textured"] = True
            break
        out[str(pt)] = info
    return out


def _mesh_tags(mesh, cap=60000):
    tags = set()
    try:
        for i, p in enumerate(modo.Mesh(mesh).geometry.polygons):
            tags.add(p.materialTag)
            if i >= cap:
                break
    except Exception:
        pass
    return sorted(t for t in tags if t)


def _world_box(mesh):
    """World corners of a mesh or an instance (0.43.9.1: meshInst too)."""
    from qkLight_lx import visibility as VI
    pts = VI.world_box_points(mesh)
    if not pts:
        raise ValueError("%s has no geometry" % mesh.name)
    return pts


def parts(scene, cr=None, with_materials=True):
    """Visible meshes and mesh instances without kit parts: name, world box,
    center, image box, materials. 0.43.9.1 (LIVE Quira): visibility
    evaluated (follows the active pass, allOff of the parents), instances with
    the geometry of their source mesh."""
    import studio_markerlib as ML
    from qkLight_lx import visibility as VI
    cr = cr or camera_rays(scene)
    mats = materials(scene) if with_materials else {}
    rd = VI.reader(scene)
    tags_of = {}
    out = []
    for m in VI.mesh_items(scene):
        try:
            if SC.read_tag(m, SC.TAG_ROLE) or SC.read_tag(m, "QKFC") or VI.hidden(scene, m, rd):
                continue
            pts = _world_box(m)
        except Exception:
            continue
        mn = tuple(min(p[k] for p in pts) for k in range(3))
        mx = tuple(max(p[k] for p in pts) for k in range(3))
        if all(abs(a - b) < 1e-9 for a, b in zip(mn, mx)):
            continue                                       # empty mesh
        img = [ML.project(scene, p, cr) for p in pts]
        d = {"name": m.name, "id": m.id, "box": [_r(mn), _r(mx)],
             "centre": _r(tuple((a + b) * 0.5 for a, b in zip(mn, mx))),
             "image_box": CD.norm_box(img, cr[6], cr[7])}
        if m.type != "mesh":
            src = VI.source_mesh(m)
            d["instance_of"] = src.name if src is not None else None
        if with_materials:
            src = VI.source_mesh(m)
            if src is not None and src.id not in tags_of:
                tags_of[src.id] = _mesh_tags(src)
            tags = tags_of.get(src.id, []) if src is not None else []
            d["materials"] = [dict(mats.get(t, {}), tag=t) for t in tags]
        out.append(d)
    return out


def find_part(scene, ident):
    """Mesh or mesh instance by id or name (also part of the name if
    unique; visible parts take precedence)."""
    from qkLight_lx import visibility as VI
    meshes = VI.mesh_items(scene)
    for m in meshes:
        if m.id == ident or m.name == ident:
            return m
    hits = [m for m in meshes if str(ident).lower() in m.name.lower()]
    if len(hits) > 1:
        rd = VI.reader(scene)
        vis = [m for m in hits if not VI.hidden(scene, m, rd)]
        if len(vis) == 1:
            return vis[0]
    if len(hits) == 1:
        return hits[0]
    if hits:
        raise LookupError("'%s' fits several parts: %s" % (ident, ", ".join(h.name for h in hits[:12])))
    raise LookupError("No part '%s'." % ident)


def part_centre(scene, ident):
    pts = _world_box(find_part(scene, ident))
    return tuple((min(p[k] for p in pts) + max(p[k] for p in pts)) * 0.5 for k in range(3))


# ---------------------------------------------------------------------------
# lights
# ---------------------------------------------------------------------------
def find_light(scene, ident):
    for r in SC.all_rigs(scene):
        if r.id == ident or r.name == ident:
            return r
    raise LookupError("No qkLight light '%s'." % ident)


def _light_info(scene, L, cr, eye):
    import studio_build as B
    from qkModel import pose as P
    d = L.to_dict()
    d["id"] = L.item
    d["mode"] = L.place.mode
    rig = scene.item(L.item)
    if L.is_area:
        pose = B.light_pose(scene, rig)
        if pose is not None:
            d["pos"] = _r(pose.pos)
            d["forward"] = _r(pose.forward)
            aim = P.aim_point(L.place)
            d["aim_point"] = _r(aim)
            d["aim_image"] = project_norm(scene, aim, cr)
            d["light_image"] = project_norm(scene, pose.pos, cr)
            side, up = CD.camera_relative(eye, aim, L.place.az, L.place.el)
            d["seen_from_camera"] = {"side": _r(side, 1), "up": _r(up, 1)}
            # live 0.43.8: a fixture outside the studio sphere is occluded by it
            if SC.find_by_role(scene, "canvas") is not None:
                C, R = SC.canvas_frame(scene)
                if vec.dist(pose.pos, C) > 0.98 * R:
                    d["warning"] = ("outside the studio sphere (radius %.2f m) -- the sphere blocks "
                                    "it; move it closer (dist) or enlarge the studio" % R)
    else:
        C, _R = SC.canvas_frame(scene)
        side, up = CD.camera_relative(eye, C, L.place.az, L.place.el)
        d["seen_from_camera"] = {"side": _r(side, 1), "up": _r(up, 1)}
    d["light_pass_id"] = None
    if L.is_area:
        light = SC.area_light_for(scene, rig)
        if light is not None:
            d["light_pass_id"] = SC.get_chan_soft(light, "oc_lightPassId", None)
    org = SC.read_tag(rig, "QKAO")                          # 0.43.9: copy of a foreign light
    if org:
        try:
            d["adopted_from"] = scene.item(org).name
        except Exception:
            d["adopted_from"] = org
    return d


def kit_lights(scene, cr=None):
    from qkLight_lx import scene_model as SM
    cr = cr or camera_rays(scene)
    eye = cr[0]
    out = []
    for L, issues, _raw in SM.read_all(scene):
        try:
            d = _light_info(scene, L, cr, eye)
        except Exception as e:
            d = {"id": L.item, "name": L.name, "error": str(e)}
        if issues:
            d["issues"] = [str(i) for i in issues]
        out.append(d)
    return out


def foreign_lights(scene, cr=None, visible_only=False):
    """Modo/Octane lights that do not belong to the kit. 0.43.9.1: renders =
    visible in the active pass; visible_only leaves the others out."""
    from qkLight_lx import visibility as VI
    cr = cr or camera_rays(scene)
    rd = VI.reader(scene)
    out = []
    for it in scene.items():
        if it.type not in LIGHT_TYPES or SC.read_tag(it, SC.TAG_ROLE):
            continue
        vis = not VI.hidden(scene, it, rd)
        if visible_only and not vis:
            continue
        try:
            M = lx.object.Matrix(it.channel("worldMatrix").get()).Get4()
            pos, fwd = tuple(M[3][:3]), tuple(-v for v in M[2][:3])
        except Exception:
            pos = fwd = None
        d = {"name": it.name, "id": it.id, "type": it.type, "pos": _r(pos), "forward": _r(fwd),
             "image": project_norm(scene, pos, cr) if pos else None, "renders": vis}
        for c in ("radiance", "width", "height", "radius", "shape", "oc_lightPassId", "oc_octaneLight",
                  "visible", "render"):
            v = SC.get_chan_soft(it, c, None)
            if v is not None:
                d[c] = _r(v) if isinstance(v, float) else (v if isinstance(v, (int, str)) else str(v))
        try:
            for ch in it.children():
                if ch.type == "lightMaterial":
                    d["color"] = _r([float(SC.get_chan_soft(ch, "lightCol." + a, 1.0) or 0.0) for a in "RGB"])
        except Exception:
            pass
        try:                                                # 0.43.9: adoption
            import studio_adopt as AD
            st = AD.state(scene, it)
            if st is not None:
                cp = AD._alive(scene, st.get("copy"))
                if cp is not None:
                    d["adopted"] = {"copy": cp.name, "copy_id": st.get("copy"), "look": st.get("look")}
                d["off_in_looks"] = AD.off_looks(st)               # 0.43.10
                if cp is None:
                    d["adoptable"] = True
            else:
                why = AD.check(scene, it)
                d["adoptable"] = True if why is None else why
        except Exception as e:
            d["adoptable"] = "unknown (%s)" % e
        out.append(d)
    return out


# ---------------------------------------------------------------------------
# describe
# ---------------------------------------------------------------------------
def describe(scene=None, with_materials=True):
    """Everything the AI needs for planning (AI concept 3.1)."""
    import qkCore
    scene = _scene(scene)
    cr = camera_rays(scene)
    _rpg, p = LK.active_pass(scene)
    passes = []
    for g in scene.items("group"):
        try:
            if g.hasTag("GTYP") and g.readTag("GTYP") == "render":
                passes.append({"group": g.name, "passes": [x.name for x in modo.item.RenderPassGroup(g).passes]})
        except Exception:
            pass
    C, R = SC.canvas_frame(scene)
    return {
        "kit": qkCore.__version__,
        "scene": {"name": scene.name, "file": scene.filename},
        "camera": camera_info(scene, cr),
        "pass": p.name if p is not None else None,
        "pass_groups": passes,
        "looks": LK.describe(scene),
        "studio": {"exists": SC.find_by_role(scene, "canvas") is not None, "centre": _r(C), "radius": _r(R)},
        "product_centre": _r(SC.product_centre(scene)),
        "lights": kit_lights(scene, cr),
        "foreign_lights": foreign_lights(scene, cr, visible_only=True),
        "parts": parts(scene, cr, with_materials),
        "geometry": _geo_state(scene),
        "coords": "image coordinates normalised 0..1, origin top left; directions: side 0 = from "
                  "the camera, +90 = camera right, 180 = behind; up = degrees above the horizon",
    }


def _geo_state(scene):
    """0.43.9: Is geometry available for the image commands (without rendering)?"""
    try:
        import studio_markerlib as ML
        ex = ML.external_geometry(scene)
        if ex is not None:
            return {"ready": True, "source": ex.get("ext")}
        if _GEO.get("view") is not None and _GEO.get("view") == ML.view_key(scene):
            return {"ready": True, "source": os.path.basename(_GEO["exr"])}
    except Exception as e:
        return {"ready": False, "reason": str(e)}
    return {"ready": False, "note": "the next image command renders a small test render first"}


# ---------------------------------------------------------------------------
# snapshot and motif
# ---------------------------------------------------------------------------
def _snaps(scene):
    try:
        d = json.loads(SC.read_tag(scene.renderItem, TAG_SNAP) or "{}")
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _write_snaps(scene, d):
    if d:
        SC.set_tag(scene.renderItem, TAG_SNAP, json.dumps(d, separators=(",", ":")))
    else:                                   # 0.43.9.3: no empty tag on the render item
        SC.clear_tag(scene.renderItem, TAG_SNAP)


def _pass_group_of(scene, p):
    """Pass group of a pass (ActionClip.passGroup returns None in 17.1)."""
    for g in scene.items("group"):
        try:
            if g.hasTag("GTYP") and g.readTag("GTYP") == "render" and \
                    any(x.id == p.id for x in modo.item.RenderPassGroup(g).passes):
                return g
        except Exception:
            continue
    return None


def _set_pass(scene, p, on):
    """Pass on/off. 0.43.9 (LIVE): layer.active needs a current pass group.
    0.43.9.1 (LIVE Quira): also when switching OFF make the pass's group the
    current one -- otherwise layer.active ... active:0 switches off the active
    pass of the current (other) group (there: colour pass 01_Weiss). The
    previously current group is restored afterwards."""
    prev = None
    try:
        g = _pass_group_of(scene, p)
        prev = lx.eval("group.current ? pass")
        if g is not None and prev != g.id:
            lx.eval("!group.current {%s} pass" % g.id)
    except Exception as e:
        SC.log("Pass %s: current group %s" % (p.name, e))
    lx.eval("!layer.active {%s} active:%d type:pass" % (p.id, 1 if on else 0))
    try:
        if prev and lx.eval("group.current ? pass") != prev:
            lx.eval("!group.current {%s} pass" % prev)
    except Exception as e:
        SC.log("Pass %s: restore current group %s" % (p.name, e))


def snapshot_save(scene=None, name="ai"):
    """Save base values (render settings, camera index, active look,
    active pass). An active pass is switched off briefly for this."""
    scene = _scene(scene)
    _rpg, p = LK.active_pass(scene)
    if p is not None:
        _set_pass(scene, p, False)
    r = scene.renderItem
    snap = {"pass": p.id if p is not None else None,
            "render": {c: SC.get_chan_soft(r, c, None) for c in RENDER_CHANS},
            "look": None, "touched": []}
    st = SC.studio_item(scene)
    if st is not None and SC.has_chan(st, SC.LOOK_CHAN):
        snap["look"] = SC.get_chan_soft(st, SC.LOOK_CHAN, 0)
    if p is not None:
        _set_pass(scene, p, True)
    d = _snaps(scene)
    d[name] = snap
    _write_snaps(scene, d)
    return {"saved": name, "pass": p.name if p is not None else None, "render": snap["render"],
            "look": snap["look"]}


def snapshot_restore(scene=None, name="ai", keep=False):
    """Restore base values, then switch the previously active pass back on."""
    scene = _scene(scene)
    d = _snaps(scene)
    snap = d.get(name)
    if snap is None:
        raise LookupError("No snapshot '%s'." % name)
    _rpg, p = LK.active_pass(scene)
    if p is not None:
        _set_pass(scene, p, False)
    r = scene.renderItem
    for item_id, chan, val in reversed(snap.get("touched", [])):
        try:
            SC.set_chan_soft(scene.item(item_id), chan, val)
        except Exception:
            pass
    for c, v in snap.get("render", {}).items():
        if v is not None:
            SC.set_chan_soft(r, c, v)
    st = SC.studio_item(scene)
    if snap.get("look") is not None and st is not None:
        SC.set_chan_soft(st, SC.LOOK_CHAN, int(snap["look"]))
    if snap.get("pass"):
        try:
            _set_pass(scene, scene.item(snap["pass"]), True)
        except Exception:
            pass
    if not keep:
        d.pop(name, None)
        _write_snaps(scene, d)
    return {"restored": name, "touched": len(snap.get("touched", []))}


def _find_pass(scene, name):
    for g in scene.items("group"):
        try:
            if not (g.hasTag("GTYP") and g.readTag("GTYP") == "render"):
                continue
            rpg = modo.item.RenderPassGroup(g)
            for p in rpg.passes:
                if p.name == name or p.id == name:
                    return rpg, p
        except Exception:
            continue
    raise LookupError("No pass '%s'." % name)


def _chan_value(item, chan):
    """Evaluated value (follows the active pass): int or float, otherwise None."""
    try:
        it = item.internalItem
        idx = it.ChannelLookup(chan)
        typ = it.ChannelType(idx)
        rd = lx.object.ChannelRead(lx.object.Scene(it.Context()).Channels(None, lx.service.Selection().GetTime()))
        if typ == lx.symbol.iCHANTYPE_INTEGER:
            return int(rd.Integer(it, idx))
        if typ == lx.symbol.iCHANTYPE_FLOAT:
            return float(rd.Double(it, idx))
    except Exception:
        pass
    return None


def motive_activate(scene=None, name=None, snapshot="ai"):
    """Pull camera, look and all other values of a pass into the base
    without changing pass data: pass on, read values, pass off, set base.
    The snapshot remembers the old base values (restore with snapshot_restore)."""
    scene = _scene(scene)
    rpg, p = _find_pass(scene, name)
    d = _snaps(scene)
    if snapshot not in d:
        snapshot_save(scene, snapshot)
        d = _snaps(scene)
    _act_rpg, act = LK.active_pass(scene)
    if act is not None:
        _set_pass(scene, act, False)
    _set_pass(scene, p, True)
    vals = []
    for c in rpg.groupChannels:
        vals.append((c.item, c.name, _chan_value(c.item, c.name)))
    _set_pass(scene, p, False)
    snap = d[snapshot]
    seen = set((t[0], t[1]) for t in snap["touched"])
    applied, skipped = [], []
    for item, chan, v in vals:
        if v is None:
            skipped.append("%s.%s" % (item.name, chan))
            continue
        key = (item.id, chan)
        if key not in seen:
            snap["touched"].append([item.id, chan, SC.get_chan_soft(item, chan, None)])
            seen.add(key)
        SC.set_chan_soft(item, chan, v)
        applied.append({"item": item.name, "chan": chan, "value": v})
    d[snapshot] = snap
    _write_snaps(scene, d)
    return {"motive": p.name, "group": rpg.name, "applied": applied, "skipped": skipped,
            "camera": SC.render_camera(scene).name}


# ---------------------------------------------------------------------------
# create and edit
# ---------------------------------------------------------------------------
EDIT_CHANS = {
    "intensity": "slIntensity", "size": "slSize", "stretch": "slStretch", "rot": "slRotation",
    "kelvin": "slKelvin", "dist": "slDistance", "az": "slAzimuth", "el": "slElevation",
    "aim_yaw": "slAimYaw", "aim_pitch": "slAimPitch", "grid_angle": "slGridAngle",
    "grid_soft": "slGridSoft", "beam": "slBeam", "hardness": "slHardness", "feather": "slFeather",
    "lamp_mix": "slSpotMix",
}
EDIT_BOOLS = {"grid": "slGrid", "mute": "slMute", "solo": "slSolo", "use_kelvin": "slUseKelvin"}


def _target_point(scene, target):
    if target is None:
        return tuple(SC.product_centre(scene))
    if isinstance(target, (tuple, list)) and len(target) == 3:
        return tuple(float(v) for v in target)
    return part_centre(scene, target)


def light_create(scene=None, kind="softbox", direction="front-left", target=None, dist=None,
                 size=None, ev=None, kelvin=None, mode="orbit", name=None, look=None, **patch):
    """Create a light in camera view: direction like qkAI.camdir ('front-left high',
    (side, up)), target = product part (name/id), point or None (product center).
    HDR lights (kind 'kugel'/'hdr') sit on the studio sphere, seen from
    its center. Returns the description of the new light."""
    scene = _scene(scene)
    kind = {"hdr": "kugel"}.get(str(kind).lower(), str(kind).lower())
    cr = camera_rays(scene)
    eye = cr[0]
    before = set(r.id for r in SC.all_rigs(scene))
    if kind == "kugel":
        if SC.find_by_role(scene, "canvas") is None:
            raise RuntimeError("HDR lights need the studio: run studio.setup first.")
        C, _R = SC.canvas_frame(scene)
        az, el = CD.world_az_el(eye, C, direction)
        lx.eval("studio.addLight type:kugel azimuth:%r elevation:%r" % (az, el))
    else:
        T = _target_point(scene, target)
        az, el = CD.world_az_el(eye, T, direction)
        cmd = ("studio.addLight type:%s azimuth:%r elevation:%r pivotX:%r pivotY:%r pivotZ:%r"
               % (kind, az, el, T[0], T[1], T[2]))
        if dist is not None:
            cmd += " distance:%r" % float(dist)
        lx.eval(cmd)
    scene = modo.Scene()
    new = [r for r in SC.all_rigs(scene) if r.id not in before]
    if not new:
        raise RuntimeError("No light was created (see the event log).")
    rig = new[0]
    if name:
        rig.name = str(name)
    if look is not None:
        studio = LK.read_studio(scene)
        lk = LK.find_look(studio, look)
        if lk is None:
            raise LookupError("No look %r." % (look,))
        LK.set_looks_of(rig, [lk.id])
        SC.sync_intensities(scene)
    if size is not None:
        patch["size"] = size
    if ev is not None:
        patch["ev"] = ev
    if kelvin is not None:
        patch["kelvin"] = kelvin
    if patch:
        edit(scene, rig.id, **patch)
    if mode and mode != "orbit" and kind != "kugel":
        lx.eval("studio.placeMode item:%s mode:%s" % (rig.id, mode))
    return light(scene, rig.id)


def edit(scene=None, ident=None, **patch):
    """Change values of a kit light via kit command. Keys: ev, intensity,
    size, stretch, rot, kelvin, dist, az, el, direction (in camera view),
    aim_yaw, aim_pitch, grid, grid_angle, grid_soft, beam, hardness, feather,
    lamp_mix, mute, solo, use_kelvin, mode, looks ([ids] or 'all'),
    light_pass_id (Octane light pass ID of the fixture, 0.43.9.1)."""
    scene = _scene(scene)
    rig = find_light(scene, ident)
    done = []
    if "ev" in patch:
        patch["intensity"] = 2.0 ** float(patch.pop("ev"))
    if patch.pop("keep_energy", False) and ("size" in patch or "stretch" in patch) \
            and "intensity" not in patch:                     # 0.44: scale preserving energy
        patch["intensity"] = _energy_intensity(scene, rig, patch.get("size"), patch.get("stretch"))
        done.append("keep_energy")
    if "kelvin" in patch and "use_kelvin" not in patch:
        patch["use_kelvin"] = True
    if "direction" in patch:
        spec = patch.pop("direction")
        cr = camera_rays(scene)
        if SC.is_area_rig(rig):
            from qkLight_lx import scene_model as SM
            from qkModel import pose as P
            L = SM.read_rig(scene, rig)[0]
            aim = P.aim_point(L.place)
        else:
            aim = SC.canvas_frame(scene)[0]
        az, el = CD.world_az_el(cr[0], aim, spec)
        lx.eval("studio.aim item:%s azimuth:%r elevation:%r" % (rig.id, az, el))
        done.append("direction")
    mode = patch.pop("mode", None)
    looks = patch.pop("looks", None)
    lpid = patch.pop("light_pass_id", None)                 # 0.43.9.1: Octane light pass ID (linking)
    if lpid is not None:
        light = SC.area_light_for(scene, rig) if SC.is_area_rig(rig) else None
        if light is None:
            raise KeyError("light_pass_id needs an area light (HDR lights have none)")
        SC.set_chan_soft(light, "oc_lightPassId", int(lpid))
        done.append("light_pass_id")
    for k, v in patch.items():
        if k in EDIT_CHANS:
            lx.eval("studio.set item:%s chan:%s value:%r" % (rig.id, EDIT_CHANS[k], float(v)))
        elif k in EDIT_BOOLS:
            lx.eval("studio.set item:%s chan:%s value:%d" % (rig.id, EDIT_BOOLS[k], 1 if v else 0))
        else:
            raise KeyError("Unknown key %r (allowed: ev, direction, mode, looks, %s)"
                           % (k, ", ".join(sorted(list(EDIT_CHANS) + list(EDIT_BOOLS)))))
        done.append(k)
    if mode:
        lx.eval("studio.placeMode item:%s mode:%s" % (rig.id, mode))
        done.append("mode")
    if looks is not None:
        LK.set_looks_of(rig, looks)
        SC.sync_intensities(scene)
        done.append("looks")
    return {"id": rig.id, "changed": done}


def light(scene=None, ident=None):
    """Description of a kit light (as in describe)."""
    from qkLight_lx import scene_model as SM
    scene = _scene(scene)
    rig = find_light(scene, ident)
    cr = camera_rays(scene)
    L, issues, _raw = SM.read_rig(scene, rig)
    d = _light_info(scene, L, cr, cr[0])
    if issues:
        d["issues"] = [str(i) for i in issues]
    return d


# ---------------------------------------------------------------------------
# test render and measuring (0.43.8, AI concept 3.5)
# ---------------------------------------------------------------------------
PREVIEW_SET = (
    ("oc_saveFormat", "EXR32bit"), ("oc_saveLayers", "MultiLayer"),
    ("oc_saveCompression", "EXR_COMPRESSION_ZIP"), ("oc_renderPasses", 1.0),
    ("oc_renderPassPosition", 1), ("oc_renderPassObjectId", 1),
    # 0.43.9: normal (without bump, like studio_octgeo) -> geometry for the image commands
    ("oc_renderPassShadingNormal", 1), ("oc_RP_bump", 0),
    ("oc_RP_samplingMode", "NondistributedNoPixelFiltering"), ("oc_renderPassInfoMaxSamples", 1),
)
LIGHT_ID_PASSES = tuple("oc_renderPassLight%d" % k for k in range(1, 9))
KEEP_FILE = "render_settings_saved.json"


def ai_folder(scene, motive=None):
    """Storage (AI concept 3.6): <scene folder>/qkLight_KI/<motif>/<date>/;
    unsaved scene: ~/Downloads/qkLight/qkl_ki/<date>/."""
    day = time.strftime("%y%m%d")
    fn = scene.filename
    if fn:
        base = os.path.join(os.path.dirname(fn), "qkLight_KI", motive or "motif", day)
    else:
        base = os.path.join(os.path.expanduser("~/Downloads/qkLight/qkl_ki"), day)
    os.makedirs(base, exist_ok=True)
    return base


def _set_render(r, k, v):
    if isinstance(v, bool):
        v = int(v)
    if isinstance(v, str):
        lx.eval('!!item.channel %s "%s" item:%s' % (k, v.replace('"', ""), r.id))
    elif isinstance(v, float):
        lx.eval("!!item.channel %s %r item:%s" % (k, v, r.id))
    else:
        lx.eval("!!item.channel %s %d item:%s" % (k, int(v), r.id))


def restore_render_settings(scene=None, folder=None):
    """After an abort: restore remembered render settings (file)."""
    scene = _scene(scene)
    path = os.path.join(folder or ai_folder(scene), KEEP_FILE)
    if not os.path.exists(path):
        return False
    keep = json.load(open(path, encoding="utf-8"))
    r = scene.renderItem
    for k, v in reversed(keep):
        try:
            if r.channel(k).get() != v:
                _set_render(r, k, v)
        except Exception as e:
            SC.log("AI preview: %s not restored (%s)" % (k, e))
    os.remove(path)
    return True


def render_preview(scene=None, res=600, samples=128, name=None, folder=None, light_ids=False,
                   motive=None, measure=True, view_ev=0.0, regions=None):
    """Small Octane test render of the render camera. Sets resolution (long
    side res), samples, EXR with Position + Object ID (+ Light ID 1-8), renders
    with octane.renderAndSave and restores EVERYTHING. Writes EXR + PNG to
    storage and returns the measurements per product part.
    0.43.9.1: scenes that save linear (header isLinear) are shown for PNG
    and percentages through a simple view: exposure view_ev
    (EV) + sRGB curve; per part additionally linear_mean (without view).
    regions: {name: {"parts": [...], "facing": "left"|..., "min_dot": 0.4,
    "box": [u0, v0, u1, v1] (image), "part_box": [u0, v0, u1, v1] (relative to the image box of the parts)}}.
    Rule: not in the same bridge call in which new Octane nodes
    were created (new lights with grid/spot, new looks) -- first a
    separate call as a pause."""
    scene = _scene(scene)
    r = scene.renderItem
    folder = folder or ai_folder(scene, motive)
    os.makedirs(folder, exist_ok=True)
    try:                                   # 0.43.9: do not carry over a half-done pass switch of the overlay
        import studio_octgeo as OG
        if OG.busy():
            OG.reset()
    except Exception as e:
        SC.log("AI preview: %s" % e)
    W0, H0 = float(r.channel("resX").get()), float(r.channel("resY").get())
    k = float(res) / max(W0, H0)
    W, H = max(16, int(round(W0 * k))), max(16, int(round(H0 * k)))
    want = [("resX", W), ("resY", H), ("oc_maxsamples", int(samples))] + list(PREVIEW_SET)
    if light_ids:
        want += [(n, 1) for n in LIGHT_ID_PASSES]
    if not SC.get_chan_soft(r, "oc_modoresolution", 1):
        want = [("oc_X", W), ("oc_Y", H)] + want
    keep = []
    for kname, _v in want:
        try:
            keep.append([kname, r.channel(kname).get()])
        except Exception:
            pass
    keep_path = os.path.join(folder, KEEP_FILE)
    json.dump(keep, open(keep_path, "w", encoding="utf-8"))          # remember first, then change
    try:                                   # 0.45.0: find leftovers even after a crash
        import studio_rendersafe as RS
        RS.note_ai(scene, folder)
    except Exception as e:
        SC.log("AI preview: %s" % e)
    stem = name or time.strftime("%H%M%S")
    exr = os.path.join(folder, stem + ".exr")
    t0 = time.time()
    err = None
    try:
        for kname, v in want:
            _set_render(r, kname, v)
        lx.eval('octane.renderAndSave filename:"%s"' % exr)
    except Exception as e:
        err = str(e)
    finally:
        restore_render_settings(scene, folder)
        try:
            import studio_rendersafe as RS
            RS.clear_ai(scene, folder)
        except Exception as e:
            SC.log("AI preview: %s" % e)
    secs = round(time.time() - t0, 2)
    if err or not os.path.exists(exr):
        raise RuntimeError("Preview render failed: %s" % (err or "no file"))
    out = {"exr": exr, "res": [W, H], "samples": int(samples), "seconds": secs,
           "camera": SC.render_camera(scene).name, "look": LK.read_studio(scene).active_look}
    data = _read_preview(exr, light_ids, view_ev)
    out["view"] = {"linear": bool(data.get("linear")), "ev": float(view_ev)}
    out["png"] = _write_png(data["rgb"], os.path.join(folder, stem + ".png"))
    lab = _labels(scene, data)
    if "geo" in data:                                     # 0.43.9: geometry for the image commands
        try:
            out["geometry"] = _install_geometry(scene, data, lab, exr)
        except Exception as e:
            out["geometry"] = {"ok": False, "reason": str(e)}
    if measure:
        out.update(measure_preview(scene, data, lab, regions))
        json.dump(out, open(os.path.join(folder, stem + ".json"), "w", encoding="utf-8"),
                  indent=1, ensure_ascii=False)
    return out


def _read_preview(path, light_ids=False, view_ev=0.0):
    from qkCore import exrpass as EX
    want = {"R", "G", "B", "Position.R", "Position.G", "Position.B",
            "Object ID.R", "Object ID.G", "Object ID.B"}
    want |= set("%s.%s" % (EX.NORMAL_SHADING, c) for c in "RGB")
    if light_ids:
        want |= set("Light ID %d.%s" % (k, c) for k in range(1, 9) for c in "RGB")
    ch, hdr = EX.read_exr_file(path, want)
    oc = hdr.get("octane") or {}
    rgb = np.stack([ch["R"], ch["G"], ch["B"]], -1)
    d = {"rgb": rgb, "bbox": oc.get("boundingBox"), "linear": oc.get("isLinear")}
    if oc.get("isLinear"):                                 # 0.43.9.1: linear EXR -> view
        d["rgb_lin"] = rgb.astype(np.float64)
        d["rgb"] = ME.display(d["rgb_lin"], view_ev)
    if "Position.R" in ch:
        Pe = np.stack([ch["Position." + c] for c in "RGB"], -1)
        if EX.is_normalized(hdr):
            d["P"] = ME.decode_positions(Pe, d["bbox"])
        else:                                              # 0.43.9.1 (LIVE Quira): raw values (linear EXR)
            d["P"] = Pe.astype(np.float64)
            d["P"][np.all(np.abs(Pe) < 1e-12, axis=-1)] = np.nan
    if "Object ID.R" in ch:
        d["ids"] = np.stack([ch["Object ID." + c] for c in "RGB"], -1)
    lids = {}
    for kk in range(1, 9):
        n = "Light ID %d.R" % kk
        if n in ch:
            lids[kk] = np.stack([ch["Light ID %d.%s" % (kk, c)] for c in "RGB"], -1)
    d["light_ids"] = lids
    if "Position.R" in ch and ("%s.R" % EX.NORMAL_SHADING) in ch:
        try:
            d["geo"] = EX.geometry(ch, hdr) + (hdr,)
            # background = no normal (applies to normalized and raw passes)
            P = d["geo"][0].astype(np.float64)
            P[~d["geo"][2]] = np.nan
            d["P"] = P
        except Exception as e:
            d["geo_error"] = str(e)
    return d


def _write_png(rgb, path):
    from PySide6 import QtGui
    a = np.ascontiguousarray(ME.to_png_bytes_rgb8(rgb))
    h, w = a.shape[:2]
    buf = a.tobytes()
    img = QtGui.QImage(buf, w, h, 3 * w, QtGui.QImage.Format_RGB888)
    img.save(path)
    return path


def _labels(scene, data):
    """(labels, names) of the product parts in the test render or (None, None)."""
    if "ids" not in data or "P" not in data:
        return None, None
    boxes = {}
    for p in parts(scene, with_materials=False):
        boxes[p["name"]] = (tuple(p["box"][0]), tuple(p["box"][1]))
    return ME.label_objects(data["ids"], data["P"], boxes)


def _light_shares(data, m):
    if not data.get("light_ids"):
        return None, None
    lum = {kk: float(ME.luminance(v[m]).mean()) for kk, v in data["light_ids"].items()}
    tot = sum(lum.values()) or 1.0
    return ({str(kk): round(v / tot, 3) for kk, v in lum.items() if v > 0},
            {str(kk): round(v, 4) for kk, v in lum.items() if v > 0})


def _region_stats(data, m):
    st = ME.stats(data["rgb"], m)
    if st.get("pixels"):
        st["image_box"] = ME.bbox_norm(m)
        if "rgb_lin" in data:
            st["linear_mean"] = round(float(ME.luminance(data["rgb_lin"][m]).mean()), 4)
            st["linear_median"] = round(float(np.median(ME.luminance(data["rgb_lin"][m]))), 4)
        sh, ab = _light_shares(data, m)
        if sh is not None:
            st["light_id_share"] = sh
            st["light_id_linear"] = ab
    return st


def measure_preview(scene, data, lab=None, regions=None):
    """Measurements per product part (and per region, regions) from a read
    test render."""
    scene = _scene(scene)
    out = {"image": ME.stats(data["rgb"], np.ones(data["rgb"].shape[:2], dtype=bool)), "parts": {}}
    if "ids" not in data or "P" not in data:
        out["note"] = "no Object ID / Position pass -- whole image only"
        return out
    labels, names = lab if lab and lab[0] is not None else _labels(scene, data)
    for i, n in enumerate(names):
        m = labels == i
        if not m.any():
            continue
        out["parts"][n] = _region_stats(data, m)
    bg = np.isnan(data["P"][..., 0])
    out["background"] = ME.stats(data["rgb"], bg)
    out["unmatched_px"] = int(np.count_nonzero((labels < 0) & ~bg))
    if regions:
        out["regions"] = _regions(scene, data, labels, names, regions)
    return out


def _region_mask(scene, data, labels, names, spec, cr=None):
    """(mask, part names) of a region: product parts (name or part of the
    name) and optionally the facing direction of the surface in the camera image."""
    want = spec.get("parts") or []
    if isinstance(want, str):
        want = [want]
    idx = [i for i, n in enumerate(names) if any(w == n or w.lower() in n.lower() for w in want)]
    m = np.isin(labels, idx) if idx else np.zeros(labels.shape, dtype=bool)
    if spec.get("facing"):
        if "geo" not in data:
            raise RuntimeError("no normal pass in this render")
        cr = cr or camera_rays(scene)
        m = m & ME.facing_mask(data["geo"][1], (cr[1], cr[2], cr[3]), spec["facing"],
                               spec.get("min_dot", 0.4))
    if spec.get("box"):                                    # image crop (u0, v0, u1, v1), 0..1
        m = m & ME.box_mask(m.shape, spec["box"])
    if spec.get("part_box"):                               # crop relative to the image box of the parts
        b = ME.bbox_norm(m if not spec.get("facing") else np.isin(labels, idx))
        if b is not None:
            u0, v0, u1, v1 = (float(t) for t in spec["part_box"])
            bw, bh = b[2] - b[0], b[3] - b[1]
            m = m & ME.box_mask(m.shape, (b[0] + u0 * bw, b[1] + v0 * bh, b[0] + u1 * bw, b[1] + v1 * bh))
    return m, [names[i] for i in idx]


def _regions(scene, data, labels, names, regions):
    cr = camera_rays(scene)
    res = {}
    for rname, spec in regions.items():
        try:
            m, pn = _region_mask(scene, data, labels, names, spec, cr)
        except RuntimeError as e:
            res[rname] = {"error": str(e)}
            continue
        st = _region_stats(data, m)
        st["parts"] = pn
        res[rname] = st
    return res


def _id_lights(scene):
    """{light pass ID: {"kit": [rigs in the active look], "other": [names]}} --
    which lights carry an ID (kit fixtures and foreign lights that
    render in the active pass)."""
    from qkLight_lx import visibility as VI
    out = {}
    look = SC.active_look_id(scene)
    for rig in SC.all_rigs(scene):
        L = SC.area_light_for(scene, rig) if SC.is_area_rig(rig) else None
        if L is None or not SC.in_look(rig, look):
            continue
        k = int(SC.get_chan_soft(L, "oc_lightPassId", 1) or 1)
        out.setdefault(k, {"kit": [], "other": []})["kit"].append(rig)
    rd = VI.reader(scene)
    for it in scene.items():
        if it.type not in LIGHT_TYPES or SC.read_tag(it, SC.TAG_ROLE):
            continue
        if VI.hidden(scene, it, rd) or VI.eval_int(rd, it, "render") == 2:
            continue                                   # off (pass, gate of a look)
        if float(SC.get_chan_soft(it, "radiance", 1.0) or 0.0) <= 0.0:
            continue
        k = int(SC.get_chan_soft(it, "oc_lightPassId", 1) or 1)
        out.setdefault(k, {"kit": [], "other": []})["other"].append(it.name)
    for role, label in (("emis", "studio sphere"), ("bgemis", "backdrop")):   # emissive kit surfaces
        em = SC.find_by_role(scene, role)
        if em is not None and SC.has_chan(em, "lightPassId"):
            k = int(SC.get_chan_soft(em, "lightPassId", 1) or 1)
            out.setdefault(k, {"kit": [], "other": []})["other"].append(label)
    return out


def mix_solve(scene=None, targets=None, regions=None, exr=None, view_ev=0.0, bounds=(0.05, 20.0),
              weights=None, apply=True, shared=False, ridge=1e-3, res=600, samples=128, name=None,
              folder=None):
    """0.43.10 (GVE acceptance): compute strengths of the kit lights per light pass ID
    so that regions reach their target values.

    targets: {region: target in % (median, in view view_ev)}; regions
    as in render_preview (regions) -- a target without a region applies to the
    product part of the same name. The basis is a test render with light ID
    passes (exr; without exr mix_solve renders itself -- then not in the same
    call as new lights). Per ID one factor for all kit fixtures of the
    active look with that ID; IDs with foreign lights stay fixed, as do
    IDs with kit lights that are also in other looks (the strength applies in
    all looks; shared=True changes them anyway). apply=False only computes. One step is linearly exact; because of median and
    view, render and solve a second time if needed."""
    from qkAI import solve as SV
    regions = dict(regions or {})
    targets = dict(targets or {})

    def run(scene):
        nonlocal exr
        for rn in targets:
            regions.setdefault(rn, {"parts": [rn]})
        rendered = None
        if exr is None:
            rendered = render_preview(scene, res=res, samples=samples, name=name or "mix_solve",
                                      folder=folder, light_ids=True, measure=False, view_ev=view_ev)
            exr = rendered["exr"]
            scene = modo.Scene()
        data = _read_preview(exr, True, view_ev)
        if not data.get("light_ids"):
            raise Refused("The render has no Light ID passes.")
        linear = bool(data.get("linear"))

        def lin(a):
            return ME.luminance(a) if linear else ME.luminance(ME.srgb_decode(a))
        beauty = ME.luminance(data["rgb_lin"]) if linear else lin(data["rgb"])
        ids = sorted(data["light_ids"])
        idl = {k: lin(v) for k, v in data["light_ids"].items()}
        labels, names = _labels(scene, data)
        cr = camera_rays(scene)
        gain = 2.0 ** float(view_ev) if linear else 1.0
        who = _id_lights(scene)
        look = SC.active_look_id(scene)
        free, fixed = [], {}
        for k in ids:
            w_ = who.get(k)
            if not w_:
                continue                                   # ID without a light
            if w_["other"]:
                fixed[str(k)] = "also lit by " + ", ".join(w_["other"])
                continue
            if not w_["kit"]:
                fixed[str(k)] = "no kit light in the active look"
                continue
            if not shared:
                many = [r.name for r in w_["kit"] if LK.looks_of(r) == "all" or set(LK.looks_of(r)) - {look}]
                if many:
                    fixed[str(k)] = ("%s %s also in other looks (shared=True changes them there too)"
                                     % (", ".join(many), "is" if len(many) == 1 else "are"))
                    continue
            free.append(k)
        rows, info = [], {}
        for rn, tgt in targets.items():
            m, pn = _region_mask(scene, data, labels, names, regions[rn], cr)
            if not m.any():
                raise Refused("Region %s is not in the image." % rn)
            bl = float(beauty[m].mean())
            med = float(np.median(beauty[m]))
            t_med = float(ME.srgb_decode(float(tgt) / 100.0)) / gain
            c = [float(idl[k][m].mean()) for k in free]
            rest = bl - sum(c)
            rows.append((rn, c, rest, bl * t_med / max(med, 1e-9)))
            info[rn] = {"parts": pn, "pixels": int(m.sum()), "mean": bl, "median": med,
                        "before_pct": round(100.0 * float(ME.srgb_encode(med * gain)), 1),
                        "target_pct": float(tgt)}
        if not free:
            raise Refused("No light pass ID can be changed: %s" % fixed)
        C = np.array([r[1] for r in rows])
        rest = np.array([r[2] for r in rows])
        t = np.array([r[3] for r in rows])
        w = None if weights is None else np.array([float(weights.get(r[0], 1.0)) for r in rows])
        f, pred = SV.solve_mix(C, rest, t, lo=bounds[0], hi=bounds[1], weights=w, ridge=ridge)
        for (rn, _c, _r, _t), pm in zip(rows, pred):
            d = info[rn]
            d["predicted_pct"] = round(100.0 * float(ME.srgb_encode(d["median"] * pm / max(d["mean"], 1e-9) * gain)), 1)
            del d["mean"], d["median"]
        changes = []
        for k, fk in zip(free, f):
            for rig in who[k]["kit"]:
                old = float(SC.get_chan_soft(rig, "slIntensity", 1.0) or 0.0)
                changes.append({"light": rig.name, "id": rig.id, "light_pass_id": k,
                                "intensity": [round(old, 4), round(old * float(fk), 4)]})
        if apply:
            for ch in changes:
                edit(scene, ch["id"], intensity=ch["intensity"][1])
        out = {"exr": exr, "factors": {str(k): round(float(fk), 4) for k, fk in zip(free, f)},
               "fixed": fixed, "regions": info, "changes": changes, "applied": bool(apply),
               "view": {"linear": linear, "ev": float(view_ev)}}
        if rendered:
            out["render_seconds"] = rendered.get("seconds")
        return out
    return _act(scene, "mix_solve", run, need_geo=False)


def measure_exr(scene=None, exr=None, view_ev=0.0, regions=None, light_ids=True):
    """Re-measure an existing test render (different view/regions)
    without rendering. The scene must still be as it was at render time."""
    scene = _scene(scene)
    data = _read_preview(exr, light_ids, view_ev)
    out = {"exr": exr, "view": {"linear": bool(data.get("linear")), "ev": float(view_ev)}}
    out.update(measure_preview(scene, data, _labels(scene, data), regions))
    return out


def view_for_target(scene=None, exr=None, region=None, target_pct=None, q=50.0):
    """EV of the view at which a region ({name: spec} as in regions) reaches the
    target value target_pct (median) in test render exr -- e.g. from
    Leonard's own render and the values of his final image."""
    scene = _scene(scene)
    data = _read_preview(exr, False, 0.0)
    if "rgb_lin" not in data:
        raise RuntimeError("This render is not linear -- no view to fit.")
    labels, names = _labels(scene, data)
    (rname, spec), = region.items()
    m, pn = _region_mask(scene, data, labels, names, spec)
    if not m.any():
        raise RuntimeError("Region %s is empty." % rname)
    ev = ME.ev_for_target(ME.luminance(data["rgb_lin"][m]), target_pct, q)
    return {"ev": round(ev, 3), "region": rname, "parts": pn, "pixels": int(m.sum())}


def to_json(d):
    return json.dumps(d, ensure_ascii=False, sort_keys=True)


# ---------------------------------------------------------------------------
# 0.43.9 (AI concept 3.2, 3.5, 3.7): image commands with normalized coordinates
# and geometry from the test render, adopting foreign lights.
#
# All commands return dict ok, reason (if ok False), log (last [Studio]
# lines if ok False) and their values; no dialogs (SC.QUIET).
# Image points: (u, v) 0..1, origin top left, in the render camera's image.
# The geometry comes from the last render_preview (position + normal);
# if it no longer matches the view (camera, resolution, product changed),
# ensure_geometry renders a small test render (GEO_RES, GEO_SAMPLES).
# Rule: not in the same bridge call as new Octane nodes.
# ---------------------------------------------------------------------------
GEO_RES = 800
GEO_SAMPLES = 4
_GEO = {}              # last geometry: view, exr, P, N, ok, hdr, labels, names
BRUSHES = {"illuminate": "licht", "licht": "licht", "light": "licht", "spot": "spot"}


class Refused(Exception):
    """Expected refusal with a reason (not a program error)."""


def _install_geometry(scene, data, lab, exr):
    import studio_markerlib as ML
    P, N, ok, hdr = data["geo"]
    info = ML.use_geometry(scene, P, N, ok, hdr, source=os.path.basename(exr))
    labels, names = lab if lab else (None, None)
    _GEO.clear()
    _GEO.update(view=ML._GB.exr.get("view"), exr=exr, P=P, N=N, ok=ok, hdr=hdr, labels=labels,
                names=names)
    info.update(ok=True, exr=exr)
    return info


def ensure_geometry(scene=None, res=GEO_RES, render=True):
    """Geometry for the image commands: matching existing one -> that of the
    last test render -> new small test render (only with render)."""
    import studio_markerlib as ML
    scene = _scene(scene)
    ex = ML.external_geometry(scene)
    if ex is not None:
        return {"ok": True, "source": ex.get("ext"), "rendered": False}
    if _GEO.get("view") is not None and _GEO.get("view") == ML.view_key(scene):
        ML.use_geometry(scene, _GEO["P"], _GEO["N"], _GEO["ok"], _GEO["hdr"],
                        source=os.path.basename(_GEO["exr"]))
        return {"ok": True, "source": os.path.basename(_GEO["exr"]), "rendered": False}
    if not render:
        return {"ok": False, "reason": "No geometry for this view -- run render_preview first."}
    out = render_preview(scene, res=res, samples=GEO_SAMPLES, name="geo_" + time.strftime("%H%M%S"),
                         measure=False)
    g = out.get("geometry") or {}
    if not g.get("ok"):
        return {"ok": False, "reason": g.get("reason") or "The test render has no geometry passes."}
    return {"ok": True, "source": os.path.basename(out["exr"]), "rendered": True,
            "seconds": out["seconds"]}


def _act(scene, what, fn, need_geo=True, changes=False):
    """Frame of the image commands. need_geo: ensure geometry (renders
    a small test render if needed). changes: the command creates or changes
    lights/Octane nodes -- then never in the same step as a
    test render (0.44.1.1, crash in liboctane IdleVisitor::vis_Evaluate):
    after a fresh test render the call ends with retry: True."""
    import traceback
    scene = _scene(scene)
    mark = SC.log_mark()
    quiet = SC.QUIET
    SC.QUIET = True
    out = {"ok": False, "action": what}
    try:
        if need_geo:
            g = ensure_geometry(scene)
            if g.get("rendered"):
                out["geometry"] = g
            if not g.get("ok"):
                raise Refused(g.get("reason"))
            if g.get("rendered") and changes:
                out["retry"] = True
                raise Refused("Rendered the geometry for this view just now (%.1f s). Run %s again in a "
                              "new call -- Octane has to go idle between a test render and new or "
                              "changed lights." % (float(g.get("seconds") or 0.0), what))
        out.update(fn(modo.Scene()) or {})
        out["ok"] = True
    except Exception as e:
        out["reason"] = str(e) or e.__class__.__name__
        if not isinstance(e, (Refused, RuntimeError, LookupError, ValueError)):
            for ln in traceback.format_exc().splitlines():
                SC.log("ERROR: " + ln)
    finally:
        SC.QUIET = quiet
    if not out["ok"]:
        out["log"] = SC.log_since(mark)[-12:]
    return out


def _kpx(uv, cr):
    """(u, v) 0..1 -> kit pixels (render resolution)."""
    if uv is None:
        return None
    try:
        u, v = (float(t) for t in uv)
    except Exception:
        raise ValueError("A point is (u, v) with values 0..1, got %r." % (uv,))
    if not (-0.5 <= u <= 1.5 and -0.5 <= v <= 1.5):
        raise ValueError("Image coordinates are 0..1 (origin top left), got %r." % (uv,))
    return CD.from_norm(u, v, cr[6], cr[7])


def _nrm(p, cr):
    if p is None:
        return None
    return [round(float(t), 4) for t in CD.to_norm(p[0], p[1], cr[6], cr[7])]


def _hit(scene, px):
    import studio_markerlib as ML
    h, why = ML.octane_hit(scene, px[0], px[1])
    if h is None:
        raise Refused(why)
    return h


def _part_at(px, cr):
    lab, names = _GEO.get("labels"), _GEO.get("names")
    if lab is None:
        return None
    He, We = lab.shape
    ex, ey = int((px[0] + 0.5) * We / cr[6]), int((px[1] + 0.5) * He / cr[7])
    if 0 <= ex < We and 0 <= ey < He and lab[ey, ex] >= 0:
        return names[int(lab[ey, ex])]
    return None


def _surface_info(scene, lid, cr, lab=None):
    import studio_markerlib as ML
    if lid is None or lid < 0:
        return None
    if lab is None:
        lab = ML.surfaces(scene)[0]
    m = lab == lid
    ys, xs = np.nonzero(m)
    if not len(xs):
        return None
    He, We = lab.shape
    # point ON the surface that lies closest to its center
    k = int(np.argmin((xs - xs.mean()) ** 2 + (ys - ys.mean()) ** 2))
    d = {"id": int(lid), "share": round(float(len(xs)) / float(lab.size), 4),
         "image_box": ME.bbox_norm(m),
         "centre": [round((float(xs[k]) + 0.5) / We, 4), round((float(ys[k]) + 0.5) / He, 4)]}
    pl, names = _GEO.get("labels"), _GEO.get("names")
    if pl is not None and pl.shape == lab.shape:
        v = pl[m]
        v = v[v >= 0]
        if len(v):
            d["part"] = names[int(np.bincount(v).argmax())]
    srf = ML.surface_plane(scene, lid, cr)
    d["flat"] = srf is not None
    if srf is not None:
        n = np.asarray(srf["n"], dtype=np.float64)
        V = np.asarray(srf["c"], dtype=np.float64) - np.asarray(cr[0], dtype=np.float64)
        V /= max(np.linalg.norm(V), 1e-12)
        d["normal"] = _r([float(t) for t in n])
        d["view_angle_deg"] = round(math.degrees(math.acos(min(1.0, abs(float(n @ V))))), 1)
    return d


def hit(scene=None, at=(0.5, 0.5)):
    """What lies at image point at: world point, normal, product part, surface."""
    def run(scene):
        import studio_markerlib as ML
        cr = camera_rays(scene)
        px = _kpx(at, cr)
        P, N, _V, _eye = _hit(scene, px)
        return {"point": _r([float(t) for t in P]), "normal": _r([float(t) for t in N]),
                "part": _part_at(px, cr),
                "surface": _surface_info(scene, ML.surface_at(scene, px[0], px[1], cr), cr)}
    return _act(scene, "hit", run)


def surfaces(scene=None, top=12, min_share=0.002):
    """Largest surfaces in the image (same orientation, from the geometry):
    id, share, image_box, centre (point on the surface), part, flat,
    normal, view_angle_deg (0 = looking straight at it; scrims need
    flat surfaces, below ~75 degrees)."""
    def run(scene):
        import studio_markerlib as ML
        cr = camera_rays(scene)
        lab, sizes = ML.surfaces(scene)
        if lab is None:
            raise Refused("No geometry for surfaces.")
        out = []
        for lid in np.argsort(-np.asarray(sizes))[:int(top)]:
            if float(sizes[lid]) / float(lab.size) < float(min_share):
                break
            d = _surface_info(scene, int(lid), cr, lab)
            if d is not None:
                out.append(d)
        return {"surfaces": out, "count": int(len(sizes))}
    return _act(scene, "surfaces", run)


def _lamp_info(lp, cr):
    return {"idx": lp["idx"], "at": _nrm(lp["centre"], cr), "x": _r(float(lp["x"])), "y": _r(float(lp["y"])),
            "size": _r(float(lp["size"])), "soft": _r(float(lp["soft"])),
            "ev": round(math.log2(lp["gain"]), 2) if lp.get("gain", 0) > 0 else None}


def scrim_info(scene, rig, cr=None):
    """Rectangle (corners, center), lamps and flags of a scrim, normalized."""
    import studio_markerlib as ML
    cr = cr or camera_rays(scene)
    d = {"light": rig.name, "id": rig.id}
    sp = ML.scrim_pixels(scene, rig, cr)
    if sp is not None:
        d["corners"] = [_nrm(c, cr) for c in sp["corners"]]
        d["centre"] = _nrm(sp["centre"], cr)
    d["lamps"] = [_lamp_info(lp, cr) for lp in ML.scrim_lamps(scene, rig, cr)]
    d["flags"] = [{"idx": f["idx"], "at": _nrm(f["centre"], cr), "x": _r(float(f["x"])),
                   "y": _r(float(f["y"])), "size": _r(float(f["size"])), "soft": _r(float(f["soft"])),
                   "dens": _r(float(f["dens"]))} for f in ML.scrim_flags(scene, rig, cr)]
    d["lamp_mix"] = _r(float(SC.get_chan_soft(rig, "slSpotMix", 0.0) or 0.0))
    return d


def scrim(scene=None, at=None, to=None, name=None):
    """Scrim (softbox) whose reflection is a rectangle on the flat surface
    under at: without to default size, with to rectangle at..to (aligned to the
    edges of the surface). Goes into the active look."""
    def run(scene):
        import studio_markerlib as ML
        cr = camera_rays(scene)
        rig = ML.scrim_apply(scene, _kpx(at, cr), _kpx(to, cr))
        if name:
            rig.name = str(name)
        SC.sync_intensities(scene)
        return {"scrim": scrim_info(scene, rig, cr)}
    return _act(scene, "scrim", run, changes=True)


def scrim_edit(scene=None, light=None, what="move", frm=None, to=None, factor=None, keep_lamps=False):
    """Change the scrim rectangle: what move | u0 | u1 | v0 | v1 | c0..c3 (edge/corner
    dragged from frm to to) or dist (distance times factor, shape stays)."""
    def run(scene):
        import studio_markerlib as ML
        cr = camera_rays(scene)
        rig = find_light(scene, light)
        if what == "dist":
            ML.scrim_distance(scene, rig, float(factor or 1.0))
        else:
            ML.scrim_edit(scene, rig, str(what), _kpx(frm, cr), _kpx(to, cr), keep_lamps=bool(keep_lamps))
        SC.sync_intensities(scene)
        return {"scrim": scrim_info(scene, rig, cr)}
    return _act(scene, "scrim_edit", run, need_geo=False)


def _scrim_rig(scene, light):
    rig = find_light(scene, light)
    if not SC.is_area_rig(rig):
        raise Refused("%s is an HDR light -- lamps and flags need a Scrim (area light)." % rig.name)
    return rig


CARD_LIMIT = 1.5        # lamps/flags: card coordinates (edge = 1) clamped as in the kit


def _on_card(scene, rig, uv, cr, what="point"):
    """Card coordinates (x, y) of image point uv on the scrim; refusal
    if the plane is not visible there or the point lies far beside the
    card (the kit would otherwise silently clamp it to the edge)."""
    import studio_markerlib as ML
    px = _kpx(uv, cr)
    xy = ML.scrim_card_xy(scene, rig, px[0], px[1], cr)
    if xy is None:
        raise Refused("The Scrim plane is not visible at the %s %r." % (what, tuple(uv)))
    if max(abs(xy[0]), abs(xy[1])) > CARD_LIMIT:
        raise Refused("The %s %r lies outside the Scrim of %s (card x %.2f, y %.2f; the edge is 1)."
                      % (what, tuple(uv), rig.name, xy[0], xy[1]))
    return px, xy


def lamp(scene=None, light=None, at=None, size=0.5, soft=2.0, ev=0.0):
    """Lamp on the scrim at at (image point on the scrim). size: radius in
    half card edges (1 = edge), soft: factor for the outer edge,
    ev: strength of the lamp (0 = 100 %)."""
    def run(scene):
        import studio_markerlib as ML
        cr = camera_rays(scene)
        rig = _scrim_rig(scene, light)
        px, _xy = _on_card(scene, rig, at, cr)
        idx = ML.scrim_lamp_op(scene, rig, "add", 0, px)
        SC.spot_edit(scene, rig, idx, {"size": max(0.03, float(size)), "soft": max(1.0, float(soft)),
                                       "gain": 2.0 ** float(ev)})
        SC.push_scrim(scene, rig)
        SC.sync_intensities(scene)
        return {"lamp": idx, "scrim": scrim_info(scene, rig, cr)}
    return _act(scene, "lamp", run, need_geo=False)


def lamp_edit(scene=None, light=None, idx=0, at=None, size=None, soft=None, ev=None, tilt=None,
              direction=None, remove=False):
    """Change lamp idx (at = new center) or remove it."""
    def run(scene):
        import studio_markerlib as ML
        cr = camera_rays(scene)
        rig = _scrim_rig(scene, light)
        n = len(ML.lamp_list(scene, rig))
        if not 0 <= int(idx) < n:
            raise Refused("%s has no lamp %s (lamps: %d)." % (rig.name, idx, n))
        if remove:
            ML.scrim_lamp_op(scene, rig, "remove", int(idx))
        else:
            vals = {}
            if at is not None:
                vals["x"], vals["y"] = _on_card(scene, rig, at, cr)[1]
            for k, v in (("size", size), ("soft", soft), ("tilt", tilt), ("dir", direction)):
                if v is not None:
                    vals[k] = float(v)
            if ev is not None:
                vals["gain"] = 2.0 ** float(ev)
            if vals:
                SC.spot_edit(scene, rig, int(idx), vals)
                SC.push_scrim(scene, rig)
        SC.sync_intensities(scene)
        return {"scrim": scrim_info(scene, rig, cr)}
    return _act(scene, "lamp_edit", run, need_geo=False)


def gradient(scene=None, light=None, frm=None, to=None):
    """Gradient on the scrim: bright at frm, darker toward to (a tilted
    lamp, size from the drag length)."""
    def run(scene):
        import studio_markerlib as ML
        cr = camera_rays(scene)
        rig = _scrim_rig(scene, light)
        pa = _on_card(scene, rig, frm, cr, "start")[0]
        idx = ML.scrim_lamp_op(scene, rig, "grad", 0, pa, _kpx(to, cr))
        SC.sync_intensities(scene)
        return {"lamp": idx, "scrim": scrim_info(scene, rig, cr)}
    return _act(scene, "gradient", run, need_geo=False)


def flag(scene=None, light=None, at=None, size=0.3, soft=1.5, dens=1.0):
    """Flag on the fixture (dark spot on the scrim) at at. dens 1 =
    fully dark, 0 = no effect."""
    def run(scene):
        import studio_markerlib as ML
        cr = camera_rays(scene)
        rig = _scrim_rig(scene, light)
        idx = ML.scrim_flag_op(scene, rig, "add", 0, _on_card(scene, rig, at, cr)[0])
        fl = SC.extra_flags(rig)
        fl[idx].update(size=max(0.03, min(3.0, float(size))), soft=max(1.02, min(6.0, float(soft))),
                       dens=max(0.0, min(1.0, float(dens))))
        SC.set_extra_flags(rig, fl)
        SC.push_scrim(scene, rig)
        SC.sync_intensities(scene)
        return {"flag": idx, "scrim": scrim_info(scene, rig, cr)}
    return _act(scene, "flag", run, need_geo=False)


def flag_edit(scene=None, light=None, idx=0, at=None, size=None, soft=None, dens=None, remove=False):
    """Change flag idx on the fixture (at = new center) or remove it."""
    def run(scene):
        cr = camera_rays(scene)
        rig = _scrim_rig(scene, light)
        fl = SC.extra_flags(rig)
        if not 0 <= int(idx) < len(fl):
            raise Refused("%s has no flag %s (flags: %d)." % (rig.name, idx, len(fl)))
        if remove:
            del fl[int(idx)]
        else:
            f = fl[int(idx)]
            if at is not None:
                f["x"], f["y"] = (float(t) for t in _on_card(scene, rig, at, cr)[1])
            if size is not None:
                f["size"] = max(0.03, min(3.0, float(size)))
            if soft is not None:
                f["soft"] = max(1.02, min(6.0, float(soft)))
            if dens is not None:
                f["dens"] = max(0.0, min(1.0, float(dens)))
        SC.set_extra_flags(rig, fl)
        SC.push_scrim(scene, rig)
        SC.sync_intensities(scene)
        return {"scrim": scrim_info(scene, rig, cr)}
    return _act(scene, "flag_edit", run, need_geo=False)


def flag_card(scene=None, light=None, at=None, to=None):
    """Flag card between fixture and product: casts the shadow of light
    onto the rectangle at..to on the product (without to: default size around at).
    Invisible to the camera."""
    def run(scene):
        import studio_markerlib as ML
        cr = camera_rays(scene)
        rig = find_light(scene, light)
        pa, pb = _kpx(at, cr), _kpx(to, cr)
        _hit(scene, pa if pb is None else ((pa[0] + pb[0]) // 2, (pa[1] + pb[1]) // 2))   # reason instead of "No product"
        mesh = ML.card_create(scene, rig, pa, pb)
        return {"card": {"id": mesh.id, "name": mesh.name, "light": rig.name}}
    return _act(scene, "flag_card", run, changes=True)


def flag_card_remove(scene=None, card=None):
    def run(scene):
        import studio_markerlib as ML
        if not card:                                    # 0.44.3.8: scene.item(None) crashes Modo
            raise Refused("card: give the flag card's id or name.")
        mesh = scene.item(card)
        if not SC.read_tag(mesh, ML.TAG_CARD):
            raise Refused("%s is not a flag card of the kit." % mesh.name)
        name = mesh.name
        SC._delete([mesh.id])
        return {"removed": name}
    return _act(scene, "flag_card_remove", run, need_geo=False)


def shadow(scene=None, light=None, edge=None, to=None):
    """Shadow casting: turn light so that the edge at edge casts its shadow
    toward to (light on the extension to -> edge)."""
    def run(scene):
        import studio_markerlib as ML
        cr = camera_rays(scene)
        rig = find_light(scene, light)
        ha, hb = _hit(scene, _kpx(edge, cr)), _hit(scene, _kpx(to, cr))
        ML.shadow_apply(scene, rig, ha, hb)
        SC.sync_intensities(scene)
        return {"light": light_brief(scene, rig.id)}
    return _act(scene, "shadow", run, changes=True)


def brush(scene=None, kind="illuminate", at=None, to=None, light=None, hdr=False):
    """Brush as in the render image: illuminate (fixture perpendicular to the spot,
    with to tilted away from to) or spot (light pool around at, radius up to to).
    light: reposition this light instead of creating a new one; hdr: HDR light
    instead of a fixture (illuminate)."""
    def run(scene):
        import studio_markerlib as ML
        b = BRUSHES.get(str(kind).lower())
        if b is None:
            raise Refused("Unknown brush %r (illuminate, spot)." % (kind,))
        cr = camera_rays(scene)
        hits = [_hit(scene, _kpx(at, cr))]
        if to is not None:
            hits.append(_hit(scene, _kpx(to, cr)))
        rig = find_light(scene, light) if light else None
        rig = ML.brush_apply(scene, b, hits, rig, bool(hdr))
        return {"light": light_brief(scene, rig.id)}
    return _act(scene, "brush", run, changes=True)


def paint(scene=None, stroke=None, light=None, new=False, keep=False, dry=False, view=False):
    """0.51.0 painting light: one stroke -> light (see studio_strokes.paint).
    stroke: dict like qkCore.strokes.make -- pts [[u, v], ...] 0..1, width
    (diameter, share of the image width), soft 0..1, ev, sign (-1 = darker),
    erase (eraser), mode auto|reflect|illuminate|edge|shadow, mask
    {"surface", "obj"}. dry=True only returns the plan."""
    import studio_strokes as STK
    return STK.paint(scene, stroke, light=light, new=new, keep=keep, dry=dry, view=view)


def light_brief(scene, ident):
    """Short description (id, name, kind, mode, looks) -- the full one with light()
    in a separate call (only then is the world position reliably updated)."""
    rig = find_light(scene, ident)
    from qkModel import light as LM
    return {"id": rig.id, "name": rig.name, "type": SC.rig_type(rig), "mode": SC.place_mode(rig),
            "looks": LM.looks_from_mask(SC.get_chan_soft(rig, "slLooks", -1))}


# ---------------------------------------------------------------------------
# adopt foreign lights (AI concept 3.7, plan decision 13)
# ---------------------------------------------------------------------------
def _foreign(scene, ident):
    for it in scene.items():
        if it.type in LIGHT_TYPES and not SC.read_tag(it, SC.TAG_ROLE) and ident in (it.id, it.name):
            return it
    raise LookupError("No foreign light '%s'." % ident)


def adopt(scene=None, lights=None, look=None, name=None):
    """Adopt foreign area lights as kit lights (mode Free) into the look look
    (None = active look). The originals stay, but are off in
    look look (gate on their visibility, otherwise on radiance; studio_adopt).
    lights: name/id or list."""
    import studio_adopt as AD
    if isinstance(lights, str):
        lights = [lights]

    def run(scene):
        done, refused = [], []
        for ident in lights or []:
            try:
                it = _foreign(scene, ident)
                why = AD.check(scene, it)
                if why:
                    raise Refused(why)
                rig, notes = AD.adopt(scene, it, look, name if len(lights) == 1 else None)
                scene = modo.Scene()
                d = {"original": it.name, "light": light_brief(scene, rig.id)}
                if notes:
                    d["notes"] = notes
                done.append(d)
            except Exception as e:
                refused.append({"original": ident, "reason": str(e)})
        if not done and refused:
            raise Refused("; ".join("%s: %s" % (r["original"], r["reason"]) for r in refused))
        return {"adopted": done, "refused": refused}
    return _act(scene, "adopt", run, need_geo=False)


# ---------------------------------------------------------------------------
# 0.44 Place with methods, Mirror, Aim here, Slide (Plan 4.5, comparison 3.1/3.7)
# ---------------------------------------------------------------------------
def _energy_intensity(scene, rig, size=None, stretch=None):
    """Strength at which the power stays the same when size/stretch
    change (fixture: card area; HDR light: solid angle ~ size^2 x stretch)."""
    from qkCore import arealight as AL
    from qkCore import place as PC
    s0, t0 = float(SC._f(rig, "slSize", 25.0)), float(SC._f(rig, "slStretch", 1.0))
    s1 = float(size) if size is not None else s0
    t1 = float(stretch) if stretch is not None else t0
    i0 = float(SC._f(rig, "slIntensity", 1.0))
    if SC.is_area_rig(rig):
        d = float(SC._f(rig, "slDistance", 1.0))
        return i0 * PC.energy_factor(AL.card_size(s0, t0, d), AL.card_size(s1, t1, d))
    return i0 * PC.energy_factor((s0, s0 * t0), (s1, s1 * t1))


def _light_frame(scene, rig):
    """(fixture position, target point) of a kit area light (world)."""
    from qkLight_lx import scene_model as SM
    from qkModel import pose as MPo
    L = SC.area_light_for(scene, rig)
    if L is None:
        raise Refused("%s is an HDR light (on the studio sphere) -- use place instead." % rig.name)
    pos = SC.world_frame(L)[0]
    aim = MPo.aim_point(SM.read_rig(scene, rig)[0].place)
    return tuple(pos), tuple(aim)


def _apply_place(scene, rig, D, pivot, kind="softbox", dist=None, hdr=False, keep_frame=None, at=None):
    """Place light rig (None = new, kind kind; hdr = HDR light) so that it
    stands in direction D from the pivot pivot. Fixtures in mode Free get
    their position directly (keep_frame = (x, y, z) keeps the axes). at = the
    clicked point (0.44.3.14: distance of new lights by its object,
    if missing: pivot)."""
    import studio_markerlib as ML
    import studio_build as B
    from qkCore import placement as PL
    from qkCore import place as PC
    from qkModel import pose as MPo
    C, R = SC.canvas_frame(scene)
    ltype = ("kugel" if hdr else str(kind)) if rig is None else SC.rig_type(rig)
    if ltype == "kugel":
        if SC.find_by_role(scene, "canvas") is None:
            raise Refused("HDR lights need the studio: run studio.setup first.")
        S = PL.sphere_exit(pivot, D, C, R)
        Dk = vec.norm(vec.sub(S, C)) if S is not None else D
        az, el = PL.az_el_from_dir(Dk)
        return ML.apply_brush_light(scene, "licht", {"type": "kugel", "az": az, "el": el}, rig)
    if dist is None:
        dist = SC._f(rig, "slDistance", 1.0) if rig is not None else \
            ML.new_light_distance(scene, pivot, D, at=pivot if at is None else at)
    dist = float(dist)
    if rig is not None and SC.place_mode(rig) == "free":
        x, y, z = keep_frame or PC.frame_from_dir(D)
        B.place_free(scene, rig, MPo.Pose(vec.add(pivot, vec.scale(D, dist)), x, y, z), dist)
        return rig
    az, el = PL.az_el_from_dir(D)
    return ML.apply_brush_light(scene, "licht", {"type": ltype, "az": az, "el": el,
                                                 "pivot": tuple(pivot), "dist": dist}, rig)


def place(scene=None, method="reflect", at=None, light=None, kind="softbox", hdr=False, dist=None,
          name=None, look=None, back=None, view=False):
    """0.44 Place: position a light so that it has an effect at image point at (u, v).
    method: reflect (appears there in the reflection), illuminate (stands
    perpendicular above it), edge (rim/back light from behind, back degrees behind
    the silhouette), shadow (the product's shadow falls there). light =
    existing kit light or None (new: kind, hdr = HDR light on the
    studio sphere). view = from the render view (tool Place): only its
    hits, never a test render. Returns the light, point, normal, direction and
    pivot."""
    from qkCore import place as PC

    def run(scene):
        cr = camera_rays(scene)
        P, N, V, _eye = _hit(scene, _kpx(at, cr))
        rig = find_light(scene, light) if light else None
        centre = tuple(SC.product_centre(scene)) if str(method).lower() == "shadow" else None
        D, piv = PC.method_dir(method, P, N, V, centre, PC.EDGE_BACK if back is None else back)
        if centre is not None and D[1] < SHADOW_MIN_UP:
            # 0.53.1 (live 20.11.: a click on the cove next to the bottle put
            # the light 3.5 cm below the floor): the point lies no lower than the
            # product center, its shadow can only fall there from below
            raise Refused("Shadow: the light would have to come from below. Click lower, on the floor "
                          "next to the product, or drag from the edge that casts the shadow to where it "
                          "should fall.")
        rig = _apply_place(scene, rig, D, piv, kind=kind, dist=dist, hdr=hdr, at=P)
        scene = modo.Scene()
        if light is None:
            if name:
                rig.name = str(name)
            if look is not None:
                lk = LK.find_look(LK.read_studio(scene), look)
                if lk is None:
                    raise LookupError("No look %r." % (look,))
                LK.set_looks_of(rig, [lk.id])
        SC.sync_intensities(scene)
        return {"light": light_brief(scene, rig.id), "method": str(method).lower(), "point": _r(P),
                "normal": _r(N), "direction": _r(D), "pivot": _r(piv)}
    return _act(scene, "place", run, need_geo=not view, changes=True)


SHADOW_MIN_UP = 0.05       # 0.53.1: shadow by click -- light at least ~3 degrees above the product center
GRAD_WIDTH = 0.10          # 0.44.1.2: half stripe width in the image, share of the drag length
GRAD_WIDTH_MIN = 0.008     # ... at least this share of the image width


def _side_hits(scene, P0, q, n, w, cr):
    """(P, R) of the image points q +/- w n (kit pixels) if they lie on the same
    surface as P0 (no depth jump, normal toward the camera)."""
    import studio_markerlib as ML
    from qkCore import place as PC
    eye, Z, hw, W = cr[0], cr[3], cr[4], cr[6]
    z0 = max(-vec.dot(vec.sub(P0, eye), vec.norm(Z)), 1e-6)
    reach = 3.0 * w * 2.0 * z0 * hw / max(W, 1.0)          # farther away = different surface
    out = []
    for sg in (-1.0, 1.0):
        h, _why = ML.octane_hit(scene, q[0] + sg * w * n[0], q[1] + sg * w * n[1])
        if h is None:
            continue
        P, N, V, _e = h
        if vec.length(vec.sub(P, P0)) > reach or vec.dot(N, V) > 0.0:
            continue
        out.append((P, PC.reflect_dir(V, N)))
    return out


def place_gradient(scene=None, frm=None, to=None, light=None, kind="softbox", name=None, look=None,
                   view=False, width=GRAD_WIDTH, across=None, hdr=None, even=False):
    """0.44.1.2 gradient in the reflection: position a fixture so that it
    reflects from image point frm to to, bright at frm and darker toward to
    (a linear lamp on the card). light = selected kit light (is
    reshaped, its lamps replaced) or None (new, kind kind). view as in
    place.
    0.44.3.2 (Leonard: "gradient with two lines"): across = ((u, v), (u, v)),
    a second line dragged across -- the reflection reaches across exactly to
    its ends. If that needs more than qkCore.place.GRAD_HDR_SWITCH
    degrees across (curvature!), the gradient becomes an HDR light on the studio sphere
    (a selected area light is converted). hdr: None = automatically like this,
    True = always HDR light, False = always fixture (limited across).
    0.44.3.10 even=True (Leonard: "a continuous reflection from the
    bottle up to the lid"): without gradient -- the fixture reflects
    uniformly exactly from frm to to (no lamp, card only just
    beyond it), width as for the gradient."""
    from qkCore import place as PC

    def run(scene):
        import studio_markerlib as ML
        cr = camera_rays(scene)
        PA, NA, VA, eye = _hit(scene, _kpx(frm, cr))
        PB, NB, VB, _e = _hit(scene, _kpx(to, cr))
        acr = []
        acr_uv = None
        if across:
            try:
                c_uv, d_uv = across
            except (TypeError, ValueError):
                raise ValueError("across is ((u, v), (u, v)), got %r." % (across,))
            c_uv, d_uv = _clip_across(scene, cr, c_uv, d_uv, PA, PB)
            acr_uv = (c_uv, d_uv)
            for uv in (c_uv, d_uv):
                try:
                    P, N, V, _e2 = _hit(scene, _kpx(uv, cr))
                except Refused:
                    raise Refused("The width line must start and end on the product.")
                acr.append((P, PC.reflect_dir(V, N)))
        rig = find_light(scene, light) if light else None
        if rig is not None and SC.is_area_rig(rig):
            if SC.target_on(rig):
                raise Refused("%s is a spot -- a gradient needs a softbox, strip or octa." % rig.name)
            if SC.place_mode(rig) == "free":
                raise Refused("%s is in mode Free -- switch it to Orbit or Target for a gradient." % rig.name)
        RA, RB = PC.reflect_dir(VA, NA), PC.reflect_dir(VB, NB)
        pa, pb = _kpx(frm, cr), _kpx(to, cr)
        lp = math.hypot(pb[0] - pa[0], pb[1] - pa[1])
        side = []
        if lp > 1.0 and not acr:                              # width of the stripe in the image
            n = (-(pb[1] - pa[1]) / lp, (pb[0] - pa[0]) / lp)
            w = max(float(width) * lp, GRAD_WIDTH_MIN * cr[6])
            side = _side_hits(scene, PA, pa, n, w, cr) + _side_hits(scene, PB, pb, n, w, cr)
        has_studio = SC.find_by_role(scene, "canvas") is not None
        G, note = None, None
        if rig is None or SC.is_area_rig(rig):
            if rig is not None and SC.is_area_rig(rig):
                dist = float(SC._f(rig, "slDistance", 1.0))
            else:
                # 0.44.3.14: near/far by the object at the start point
                dist = float(ML.new_light_distance(scene, vec.scale(vec.add(PA, PB), 0.5),
                                                   vec.norm(vec.add(RA, RB)), at=PA))
            mm = {"m_start": PC.GRAD_EVEN_M, "m_end": PC.GRAD_EVEN_M} if even else {}
            try:
                G = PC.gradient_setup(PA, RA, PB, RB, dist, side=side, across=acr, **mm)
            except ValueError as e:
                if acr and not has_studio and hdr is not False:
                    # 0.44.3.10 (Leonard's manual test: refused twice without a studio)
                    raise Refused("%s A wider gradient becomes an HDR light: %s." % (str(e), NEED_STUDIO))
                if hdr is False or not has_studio or not acr:
                    raise Refused(str(e))
                G = None                                      # card does not work -> try HDR
        want_hdr = (rig is not None and not SC.is_area_rig(rig)) or hdr is True or \
            (hdr is None and (G is None or G["need"] > PC.GRAD_HDR_SWITCH))
        if want_hdr and not has_studio:
            if hdr is True or (rig is not None and not SC.is_area_rig(rig)) or G is None:
                raise Refused("A gradient this wide needs an HDR light: run studio.setup first.")
            want_hdr = False
            note = "Width limited to %.0f° -- %s for a wider gradient (HDR light)." \
                % (PC.GRAD_MAX_DEG, NEED_STUDIO)
        if want_hdr:
            return _gradient_hdr(scene, rig, PA, RA, PB, RB, acr or side, name, look, G, even=even)
        # 0.44.3.11: pivot on the segment, distance to the card center
        rig = _apply_place(scene, rig, G["D"], G["pivot"], kind=kind, dist=G.get("dist", dist))
        scene = modo.Scene()
        SC.set_chan_soft(rig, "slRotation", G["rot"])
        SC.set_chan_soft(rig, "slSize", G["size"])
        SC.set_chan_soft(rig, "slStretch", G["stretch"])
        # lamp from the card as it stands now (pin/target included)
        _eff, card = ML._card_for(scene, rig, tuple(eye))
        a = PC.card_point(PA, RA, card["centre"], card["D"], card["X"], card["Y"], card["hw"], card["hh"])
        b = PC.card_point(PB, RB, card["centre"], card["D"], card["X"], card["Y"], card["hw"], card["hh"])
        if a is None or b is None:
            raise Refused("The reflection does not reach the light -- drag a shorter stretch.")
        if even:                                              # 0.44.3.10: without lamp = uniform
            SC.set_lamp_dicts(rig, [])
            SC.set_chan_soft(rig, "slSpotMix", 0.0)
            SC.clear_tag(rig, ML.TAG_GRADENDS)
        else:
            lamp = SC._apply_lamp_values(dict(SC.LAMP_DEFAULT, col=[1.0, 1.0, 1.0]), PC.gradient_lamp(a, b))
            SC.set_lamp_dicts(rig, [lamp])
            SC.set_chan_soft(rig, "slSpotMix", 1.0)
            # 0.44.4.7: remember the ends in the image (presets of the profile ramp)
            SC.set_tag(rig, ML.TAG_GRADENDS, ML.gradient_ends_text(frm, to, a, b))
        SC.push_scrim(scene, rig)
        if light is None:
            if name:
                rig.name = str(name)
            if look is not None:
                lk = LK.find_look(LK.read_studio(scene), look)
                if lk is None:
                    raise LookupError("No look %r." % (look,))
                LK.set_looks_of(rig, [lk.id])
        SC.sync_intensities(scene)
        out = {"light": light_brief(scene, rig.id), "from": _r(PA), "to": _r(PB), "hdr": False, "even": bool(even),
               "card": {"a": _r(a), "b": _r(b), "size": round(G["size"], 2),
                        "stretch": round(G["stretch"], 2), "rotation": round(G["rot"], 2),
                        "side_points": len(side), "across": bool(acr), "need": round(G["need"], 1),
                        "width_clamped": G["clamped"], "max": PC.GRAD_MAX_DEG}}
        if acr_uv is not None:                                # 0.45.5: how far does the fixture reach across?
            out["card"]["across_uv"] = [list(acr_uv[0]), list(acr_uv[1])]
            out["card"]["reach"] = _across_reach(scene, cr, acr_uv[0], acr_uv[1], card)
        if note:
            out["need_studio"] = True                         # 0.45.5: the render image asks for it
        if note or G["clamped"]:
            out["note"] = note or ("Width limited to %.0f° (needs %.0f°)." % (PC.GRAD_MAX_DEG, G["need"]))
        return out
    return _act(scene, "place_gradient", run, need_geo=not view, changes=True)


def gradient_ends(rig):
    """0.44.4.7: remembered ends of a dragged gradient (dict ca, cb, ua, ub)
    or None -- see studio_markerlib.gradient_ends."""
    import studio_markerlib as ML
    return ML.gradient_ends(rig)


GRAD_CLIP_N = 41          # 0.44.4.5: samples on the width line
GRAD_CLIP_REFINE = 8      # bisections at the edge
GRAD_CLIP_INSET = 0.05    # distance from the edge (share of the piece that counts)
GRAD_CLIP_JUMP_REL = 0.1  # 0.44.4.6: jump between neighbouring points > 10 % of the camera distance = edge
GRAD_CLIP_JUMP = 0.08     # m, without camera (tests)
GRAD_CLIP_JUMP_K = 4.0    # ... and at least 4 times the usual step


NEED_STUDIO = "set up a studio first"      # 0.45.5: the render image recognizes the request by this
REACH_N = 25                               # samples on the width line
REACH_TOL = 1.02                           # card edge (1) with some slack


def _across_reach(scene, cr, c_uv, d_uv, card, n=REACH_N):
    """0.45.5 (Leonard: "shouldn't the box be stretched far enough that
    it reaches both width handles?"): section [t0, t1]
    of the width line c -> d (0..1) whose reflection lies on the card --
    if the width is limited, the render image shows the rest in red. None if
    no point hits the card."""
    from qkCore import place as PC
    ins = []
    for i in range(n):
        t = i / float(n - 1)
        uv = (c_uv[0] + (d_uv[0] - c_uv[0]) * t, c_uv[1] + (d_uv[1] - c_uv[1]) * t)
        try:
            P, N, V, _e = _hit(scene, _kpx(uv, cr))
        except (Refused, ValueError):
            ins.append(False)
            continue
        q = PC.card_point(P, PC.reflect_dir(V, N), card["centre"], card["D"], card["X"], card["Y"],
                          card["hw"], card["hh"])
        ins.append(q is not None and abs(q[0]) <= REACH_TOL and abs(q[1]) <= REACH_TOL)
    return reach_span(ins)


def reach_span(ins):
    """Longest run of True in ins (samples at t = i/(n-1)) as
    [t0, t1]; the boundary lies midway between two samples."""
    n = len(ins)
    if n < 2:
        return None
    best, i = None, 0
    while i < n:
        if ins[i]:
            j = i
            while j + 1 < n and ins[j + 1]:
                j += 1
            if best is None or j - i > best[1] - best[0]:
                best = (i, j)
            i = j + 1
        else:
            i += 1
    if best is None:
        return None
    step = 1.0 / (n - 1)
    t0 = 0.0 if best[0] == 0 else (best[0] - 0.5) * step
    t1 = 1.0 if best[1] == n - 1 else (best[1] + 0.5) * step
    return [round(t0, 4), round(t1, 4)]


def _clip_across(scene, cr, c_uv, d_uv, PA, PB):
    """0.44.4.5 (Leonard: "the target is still not on the object that
    I drew the gradient on"): live the width line ended 54 cm
    behind the bottle on the cove; its reflection direction pulled card and
    pivot away.
    0.44.4.6 (Leonard: "drag the gradient on up to the cap"): the line
    counts as long as the surface under it is connected -- bottle, neck and
    cap merge into each other (steps of 2 cm at the neck), the cove 50 cm
    behind is a jump in depth (> 10 % of the camera distance). From the point of the line closest to the gradient it goes
    to both sides up to the first jump (or miss); there the line
    ends just before it. Up to 0.44.4.5 only the box of the object under A/B counted
    (the cap was dropped)."""
    c_uv, d_uv = (float(c_uv[0]), float(c_uv[1])), (float(d_uv[0]), float(d_uv[1]))

    def at(t):
        return (c_uv[0] + (d_uv[0] - c_uv[0]) * t, c_uv[1] + (d_uv[1] - c_uv[1]) * t)

    def hit(t):
        try:
            return tuple(_hit(scene, _kpx(at(t), cr))[0])
        except (Refused, ValueError):
            return None

    n = GRAD_CLIP_N
    ts = [i / float(n - 1) for i in range(n)]
    Ps = [hit(t) for t in ts]
    mid = vec.scale(vec.add(PA, PB), 0.5)
    cand = [i for i, P in enumerate(Ps) if P is not None]
    if not cand:
        raise Refused("The width line must cross the object you drew the gradient on.")
    k0 = min(cand, key=lambda i: vec.length(vec.sub(Ps[i], mid)))
    steps = sorted(vec.length(vec.sub(Ps[i + 1], Ps[i])) for i in range(n - 1)
                   if Ps[i] is not None and Ps[i + 1] is not None)
    typ = steps[len(steps) // 2] if steps else 0.0
    try:
        base = GRAD_CLIP_JUMP_REL * vec.length(vec.sub(Ps[k0], tuple(cr[0])))
    except Exception:
        base = GRAD_CLIP_JUMP
    jump = max(base, GRAD_CLIP_JUMP_K * typ)

    def walk(direction):
        i = k0
        while 0 <= i + direction < n:
            P1 = Ps[i + direction]
            if P1 is None or vec.length(vec.sub(P1, Ps[i])) > jump:
                return i, i + direction                  # last good, first bad
            i += direction
        return i, None

    def edge(t_good, P_good, t_bad):
        for _ in range(GRAD_CLIP_REFINE):
            m = 0.5 * (t_good + t_bad)
            Pm = hit(m)
            if Pm is not None and vec.length(vec.sub(Pm, P_good)) <= jump:
                t_good, P_good = m, Pm
            else:
                t_bad = m
        return t_good

    lo, lo_bad = walk(-1)
    hi, hi_bad = walk(+1)
    t0 = ts[lo] if lo_bad is None else edge(ts[lo], Ps[lo], ts[lo_bad])
    t1 = ts[hi] if hi_bad is None else edge(ts[hi], Ps[hi], ts[hi_bad])
    if lo_bad is None and hi_bad is None:
        return c_uv, d_uv
    span = t1 - t0
    if lo_bad is not None:
        t0 += GRAD_CLIP_INSET * span
    if hi_bad is not None:
        t1 -= GRAD_CLIP_INSET * span
    if t1 - t0 < 1e-3:
        raise Refused("The width line must cross the object you drew the gradient on.")
    SC.log("Gradient: width line limited to the surface under the gradient (%.0f-%.0f %% of the line)"
           % (100.0 * t0, 100.0 * t1))
    return at(t0), at(t1)


def _gradient_hdr(scene, rig, PA, RA, PB, RB, extra, name, look, G=None, even=False):
    """0.44.3.2: gradient as an HDR light on the studio sphere (too wide for a
    card). extra: (P, R) of the second line or of the side points. rig: kit
    light (area is converted) or None (new)."""
    import studio_markerlib as ML
    from qkCore import arealight as AL
    from qkCore import place as PC
    from qkCore import placement as PL
    C, Rs = SC.canvas_frame(scene)

    def sdir(P, R):                                  # direction sphere center -> sphere point of the ray
        S = PL.sphere_exit(P, R, C, Rs)
        return vec.norm(vec.sub(S, C)) if S is not None else vec.norm(R)
    try:
        H = PC.gradient_setup_hdr(sdir(PA, RA), sdir(PB, RB), across=[sdir(P, R) for P, R in extra],
                                  **({"ab": PC.GRAD_EVEN_HDR_AB} if even else {}))
    except ValueError as e:
        raise Refused(str(e))
    was = SC.rig_type(rig) if rig is not None else None
    rig = ML.apply_brush_light(scene, "licht", {"type": "kugel", "az": H["az"], "el": H["el"]}, rig)
    scene = modo.Scene()
    SC.set_chan_soft(rig, "slRotation", H["rot"])
    SC.set_chan_soft(rig, "slSize", H["size"])
    SC.set_chan_soft(rig, "slStretch", H["stretch"])
    SC.set_chan_soft(rig, "slHardness", H["hardness"])
    if even:                                          # 0.44.3.10: uniform
        SC.set_lamp_dicts(rig, [])
        SC.set_chan_soft(rig, "slSpotMix", 0.0)
    else:
        lamp = SC._apply_lamp_values(dict(SC.LAMP_DEFAULT, col=[1.0, 1.0, 1.0]), PC.gradient_lamp(H["a"], H["b"]))
        SC.set_lamp_dicts(rig, [lamp])
        SC.set_chan_soft(rig, "slSpotMix", 1.0)
    if name and was is None:
        rig.name = str(name)
    if look is not None and was is None:
        lk = LK.find_look(LK.read_studio(scene), look)
        if lk is None:
            raise LookupError("No look %r." % (look,))
        LK.set_looks_of(rig, [lk.id])
    SC.sync_intensities(scene)
    out = {"light": light_brief(scene, rig.id), "from": _r(PA), "to": _r(PB), "hdr": True,
           "card": {"a": _r(H["a"]), "b": _r(H["b"]), "size": round(H["size"], 2),
                    "stretch": round(H["stretch"], 3), "rotation": round(H["rot"], 2),
                    "across": len(extra), "width_clamped": H["clamped"],
                    "need": round(G["need"], 1) if G else None}}
    if was is not None and AL.is_area(was):
        out["note"] = "Too wide for a %s -- %s is now an HDR light on the studio sphere." % (was, rig.name)
    elif H["clamped"]:
        out["note"] = "Width limited to 180° (HDR light)."
    return out



def mirror(scene=None, light=None, name=None):
    """0.44 Mirror: copy of the light, mirrored left/right in the image (at the
    vertical plane through the product center, across the camera)."""
    import studio_build as B
    from qkCore import place as PC
    from qkCore import placement as PL

    def run(scene):
        rig = find_light(scene, light)
        cr = camera_rays(scene)
        right = vec.norm(cr[1])
        O = tuple(SC.product_centre(scene))
        if SC.is_area_rig(rig):
            pos, aim = _light_frame(scene, rig)
            dist = vec.length(vec.sub(pos, aim))
            D = PC.mirror_dir(vec.norm(vec.sub(pos, aim)), right)
            piv = PC.mirror_point(aim, O, right)
            free = SC.place_mode(rig) == "free"
            keep = None
            if free:
                _p, x, y, z = SC.world_frame(SC.area_light_for(scene, rig))
                y2, z2 = PC.mirror_dir(y, right), PC.mirror_dir(z, right)
                keep = (vec.cross(y2, z2), y2, z2)
        else:
            D = PC.mirror_dir(PL.dir_from_az_el(SC._f(rig, "slAzimuth", 0.0), SC._f(rig, "slElevation", 0.0)),
                              right)
            piv, dist, keep = SC.canvas_frame(scene)[0], None, None     # HDR: from the sphere center
        new = B.duplicate(scene, rig)
        scene = modo.Scene()
        for ch in ("slAimYaw", "slRotation"):                # side angles are reversed
            SC.set_chan_soft(new, ch, -float(SC._f(rig, ch, 0.0)))
        new = _apply_place(scene, new, D, piv, dist=dist, keep_frame=keep)
        new.name = str(name) if name else "%s_mirror" % rig.name
        scene = modo.Scene()
        _mirror_lamps(scene, rig, new)
        _mirror_pool(scene, rig, new, O, right)
        SC.sync_intensities(modo.Scene())
        return {"light": light_brief(modo.Scene(), new.id), "from": rig.name}
    return _act(scene, "mirror", run, need_geo=False)


def mirror_lamp(lamp):
    """0.44.4.6 (Leonard: "mirroring the lighting does not mirror the
    gradient"): lamp on the card of the mirrored light. Its card has
    the x axis reversed relative to the mirror image of the old one (verified: X' = -mX,
    Y' = mY), so x -> -x and the direction dir -> 180 - dir."""
    out = dict(lamp)
    out["x"] = -float(lamp.get("x", 0.0))
    d = 180.0 - float(lamp.get("dir", 90.0))
    out["dir"] = ((d + 180.0) % 360.0) - 180.0
    return out


def _mirror_lamps(scene, rig, new):
    """Mirror the lamps (gradient, spots on the card) of the copy and rebake
    -- up to 0.44.4.5 they stayed as in the original (gradient pointed to the wrong
    side) and the copy got no lamp image of its own."""
    if not SC.is_area_rig(new):
        return
    lamps = SC.lamp_dicts(rig)
    if not lamps:
        return
    SC.set_lamp_dicts(new, [mirror_lamp(sp) for sp in lamps])
    try:
        SC.push_scrim(scene, new)
    except Exception as e:
        SC.log("Mirror (lamps): %s" % e)


def _mirror_pool(scene, rig, new, O, right):
    """Mirror a spot's light pool too (otherwise the copy shows the pool of the
    original, and the next drag on the pool pulls it back there)."""
    import studio_markerlib as ML
    from qkCore import place as PC
    ov = ML.oval_of(rig)
    if ov is None:
        return
    ov = dict(ov, C=tuple(PC.mirror_point(ov["C"], O, right)), N=tuple(PC.mirror_dir(ov["N"], right)),
              u=tuple(PC.mirror_dir(ov["u"], right)))
    try:
        ML.apply_oval(scene, new, ov)
    except Exception as e:
        SC.log("Mirror (light pool): %s" % e)


def aim_here(scene=None, light=None, at=None, view=False):
    """0.44 Aim here: the fixture stays put and aims at image point at;
    the point becomes its pivot (Orbit) or its target (Target). view as
    in place."""
    def run(scene):
        rig = find_light(scene, light)
        cr = camera_rays(scene)
        P = _hit(scene, _kpx(at, cr))[0]
        pos, _aim = _light_frame(scene, rig)
        d = vec.sub(pos, P)
        if vec.length(d) < 1e-6:
            raise Refused("The light stands on that point.")
        _apply_place(scene, rig, vec.norm(d), P, dist=vec.length(d))
        SC.sync_intensities(modo.Scene())
        return {"light": light_brief(modo.Scene(), rig.id), "aim": _r(P)}
    return _act(scene, "aim_here", run, need_geo=not view, changes=True)


def slide(scene=None, light=None, du=0.0, dv=0.0):
    """0.44 Slide: move the fixture across the view direction by (du, dv) in
    image units (0..1 of width/height, v downward), at its own
    depth. 0.44.3.14 (Leonard: "yes"): Orbit/Target swing around their
    pivot or target (distance stays, the light keeps aiming at the
    object); Free moves with the same orientation."""
    from qkCore import place as PC

    def run(scene):
        rig = find_light(scene, light)
        cr = camera_rays(scene)
        eye, X, Y, Z, hw, hh = cr[0], cr[1], cr[2], cr[3], cr[4], cr[5]
        pos, aim = _light_frame(scene, rig)
        depth = -vec.dot(vec.sub(pos, eye), vec.norm(Z))
        if depth <= 1e-6:
            raise Refused("The light is behind the camera -- slide works in the camera's view.")
        delta = PC.slide_delta(X, Y, depth, hw, hw / max(hh, 1e-9), du, dv)
        d = vec.sub(pos, aim)
        if SC.place_mode(rig) == "free":
            _p, x, y, z = SC.world_frame(SC.area_light_for(scene, rig))
            keep = (vec.norm(x), vec.norm(y), vec.norm(z))
            _apply_place(scene, rig, vec.norm(d), vec.add(aim, delta), dist=vec.length(d), keep_frame=keep)
        else:
            try:
                D, dist = PC.slide_around(aim, pos, delta)
            except ValueError as e:
                raise Refused(str(e))
            _apply_place(scene, rig, D, aim, dist=dist)
        SC.sync_intensities(modo.Scene())
        return {"light": light_brief(modo.Scene(), rig.id), "moved": _r(delta)}
    return _act(scene, "slide", run, need_geo=False)


def light_off(scene=None, lights=None, looks=None):
    """0.43.10: switch off foreign lights (name/id or list) in the looks looks (id,
    name or list; None = active look) without adopting them.
    A small gate on the render switch, as with adopt; light_on, unadopt or
    Remove Studio take it away again."""
    import studio_adopt as AD
    if isinstance(lights, str):
        lights = [lights]
    looks = [None] if looks is None else (looks if isinstance(looks, (list, tuple)) else [looks])

    def run(scene):
        done, refused = [], []
        for ident in lights or []:
            try:
                it = _foreign(scene, ident)
                off = AD.exclude(scene, it, [SC.active_look_id(scene) if l is None else l for l in looks])
                done.append({"light": it.name, "off_in_looks": off})
            except Exception as e:
                refused.append({"light": ident, "reason": str(e)})
        if not done and refused:
            raise Refused("; ".join("%s: %s" % (r["light"], r["reason"]) for r in refused))
        return {"off": done, "refused": refused}
    return _act(scene, "light_off", run, need_geo=False)


def light_on(scene=None, lights=None, looks=None):
    """Counterpart to light_off: back on in the looks looks (None = active
    look; "all" = in all, the gate disappears)."""
    import studio_adopt as AD
    if isinstance(lights, str):
        lights = [lights]

    def run(scene):
        out = []
        for ident in lights or []:
            it = _foreign(scene, ident)
            st = AD.state(scene, it)
            if looks == "all":
                want = AD.off_looks(st)
            elif looks is None:
                want = [SC.active_look_id(scene)]
            else:
                want = looks if isinstance(looks, (list, tuple)) else [looks]
            out.append({"light": it.name, "off_in_looks": AD.include(scene, it, want)})
            scene = modo.Scene()
        return {"on": out}
    return _act(scene, "light_on", run, need_geo=False)


def unadopt(scene=None, lights=None, keep_copy=False):
    """Undo the adoption: gate off the original, delete the copy (keep_copy:
    copy stays as a normal kit light)."""
    import studio_adopt as AD
    if isinstance(lights, str):
        lights = [lights]

    def run(scene):
        out = []
        for ident in lights or []:
            it = _foreign(scene, ident)
            if not AD.unadopt(scene, it, delete_copy=not keep_copy):
                raise Refused("%s is not adopted." % it.name)
            out.append(it.name)
            scene = modo.Scene()
        return {"released": out}
    return _act(scene, "unadopt", run, need_geo=False)
