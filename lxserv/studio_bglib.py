#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_bglib.py -- background mode (0.14). NO server (no bless).
#
# A plane that always fills the camera image (MeshOp qkLight.bgPlane, taken over
# from qkCamera Kit) shows the studio background: sphere lights,
# spots and gradient -- exactly what the camera would see on the studio sphere.
# The image is baked per camera (qkCore.lobe.view_dirs/bake_view) and put on
# the plane as texture emission. The plane stands behind the sphere and
# is visible to the camera only: reflections and light still come from
# the sphere. Camera moved -> studio_pinwatch rebakes (like sphere pins).
# 0.45.7: also when a pass switches camera or look; the plane then hangs
# on the new render camera (follow_camera).

import math
import os

import lx
import modo

import studio_config as SC
from qkCore import lobe as BC

PTAG = "QK_Hintergrund"
MESHOP = "qkLight.bgPlane"
GRAPH = "qkLight.bgPlane.camera"
TAG_BG = "SLKH"          # on the canvas: background mode ("plane" / "aus")
BG_WIDTH = 640
LIVE_WIDTH = 256


def mode(scene):
    canvas = SC.find_by_role(scene, "canvas")
    return (SC.read_tag(canvas, TAG_BG) or "aus") if canvas is not None else "aus"


def active(scene):
    return mode(scene) == "plane" and SC.find_by_role(scene, "bgmesh") is not None


# ---------------------------------------------------------------- camera
def _norm_fit(v):
    if isinstance(v, int):
        return {0: "fill", 1: "horizontal", 2: "vertical", 3: "overscan"}.get(v, "fill")
    v = str(v).strip().lower()
    return v if v in ("fill", "horizontal", "vertical", "overscan") else "fill"


def lens(scene, cam):
    """(half_w, half_h, shift, aspect) at distance 1 -- like the plane
    (film fit + render aspect ratio, film offset)."""
    g = lambda c, d: float(SC.get_chan_soft(cam, c, d) or d)
    focal = max(g("focalLen", 0.05), 1e-6)
    ax, ay = g("apertureX", 0.036), g("apertureY", 0.024)
    ox, oy = g("offsetX", 0.0), g("offsetY", 0.0)
    r = scene.renderItem
    rx, ry = float(SC.get_chan_soft(r, "resX", 1920) or 1920), float(SC.get_chan_soft(r, "resY", 1080) or 1080)
    if SC.get_chan_soft(cam, "resOverride", 0):
        rx, ry = g("resX", rx), g("resY", ry)
    ra, sa = rx / max(ry, 1.0), ax / max(ay, 1e-9)
    fit = _norm_fit(SC.get_chan_soft(cam, "filmFit", "fill"))
    if fit == "horizontal":
        ex, ey = ax, ax / ra
    elif fit == "vertical":
        ex, ey = ay * ra, ay
    elif fit == "overscan":
        ex, ey = (ay * ra, ay) if ra >= sa else (ax, ax / ra)
    else:
        ex, ey = (ax, ax / ra) if ra >= sa else (ay * ra, ay)
    return ex / 2.0 / focal, ey / 2.0 / focal, (ox / focal, oy / focal), ex / max(ey, 1e-9)


def camera_key(scene):
    """Everything the background image depends on (for the watcher).
    0.45.7 (Plan 0.45 part 5, "backdrop plane per pass"): also WHICH camera
    renders and which look is active -- a pass can switch both."""
    cam = SC.render_camera(scene)
    if cam is None:
        return None
    try:
        m = lx.object.Matrix(cam.channel("worldMatrix").get()).Get4()
        rows = tuple(round(float(v), 4) for row in m for v in row[:3])
    except Exception:
        rows = ()
    try:
        look = SC.active_look_id(scene)
    except Exception:
        look = 0
    return (cam.id, look) + rows + tuple(round(v, 4) for v in lens(scene, cam)[:2])


def _graph(scene):
    return lx.object.ItemGraph(lx.object.Scene(scene.scene).GraphLookup(GRAPH))


def plane_cameras(scene, mop=None):
    """Idents of the items the plane (MeshOp) hangs on."""
    mop = mop or SC.find_by_role(scene, "bgop")
    if mop is None:
        return []
    g, it = _graph(scene), mop.internalItem
    out = []
    for cnt, get in ((g.RevCount, g.RevByIndex), (g.FwdCount, g.FwdByIndex)):
        for i in range(cnt(it)):
            try:
                out.append(lx.object.Item(get(it, i)).Ident())
            except Exception:
                pass
    return out


def follow_camera(scene):
    """0.45.7: the plane hangs on the camera it was created with.
    If a pass switches the render camera (cameraIndex), it stood in front of the
    wrong camera -- now it is re-attached. True if re-attached."""
    mop = SC.find_by_role(scene, "bgop")
    cam = SC.render_camera(scene)
    if mop is None or cam is None:
        return False
    now = plane_cameras(scene, mop)
    if now == [cam.id]:
        return False
    g, it = _graph(scene), mop.internalItem
    for ident in now:
        try:
            other = scene.item(ident).internalItem
        except Exception:
            continue
        for a, b in ((other, it), (it, other)):
            try:
                g.DeleteLink(a, b)
            except Exception:
                pass
    g.AddLink(cam.internalItem, it)
    SC.log("Backdrop plane follows the render camera %s." % cam.name)
    return True


# ---------------------------------------------------------------- Bake
def _view_lights(scene, look, eye):
    any_solo = any(SC.get_chan_soft(r, "slSolo", 0) for r in SC.all_rigs(scene))
    from qkCore import arealight as AL
    import studio_bakescene as BS
    return [BS.light_params(r, AL.gate(bool(SC.get_chan_soft(r, "slSolo", 0)),
                                       bool(SC.get_chan_soft(r, "slMute", 0)), any_solo),
                            scene, eye)
            for r in BS.ordered_rigs(scene, "hintergrund")   # 0.17
            if SC.in_look(r, look)]


def bake_view(scene, width=None):
    """Write the background image for the current camera and hook it up.
    0.48.0: with several looks one image per look, weighted like the studio
    images (look driver) -- a cut or a crossfade between
    looks then needs no bake per frame (probe 4, 5.11.)."""
    import studio_bakescene as BS
    img_node = SC.find_by_role(scene, "bgimg")
    cam = SC.render_camera(scene)
    if img_node is None or cam is None:
        return None
    try:
        follow_camera(scene)                       # 0.45.7: pass with its own camera
    except Exception as e:
        SC.log("Backdrop camera: %s" % e)
    hw, hh, shift, aspect = lens(scene, cam)
    w = int(width or BG_WIDTH)
    live = width is not None and w <= LIVE_WIDTH
    h = max(8, int(round(w / max(aspect, 0.05))))
    m = lx.object.Matrix(cam.channel("worldMatrix").get()).Get4()
    eye = tuple(float(v) for v in m[3][:3])
    C, R = SC.canvas_frame(scene)
    dirs = BC.view_dirs(eye, m, hw, hh, shift, w, h, C, R)
    try:                                           # 0.40.3: distance follows the camera
        spec, light = visibility(scene)
        if spec or light:
            mop = SC.find_by_role(scene, "bgop")
            d = inside_distance(scene)
            if mop is not None and d is not None:
                SC.set_chan_soft(mop, "distance", float(d))
    except Exception as e:
        SC.log("Backdrop distance: %s" % e)
    bd, gain = SC.backdrop_bg(scene)               # 0.35.17: own backdrop gradient
    extra = spots_image(bg_spots(scene), w, h)          # 0.16: spots on the background
    folder, stem = BS._scene_key(scene)
    os.makedirs(folder, exist_ok=True)

    def bake_look(look, prev, name):
        img = BC.bake_view(_view_lights(scene, look, eye), dirs, backdrop=bd, backdrop_gain=gain)
        if extra is not None:
            img = img + extra.astype(img.dtype)
        slot = "B" if str(prev or "").endswith("_A.hdr") else "A"          # Octane caches by name
        path = os.path.join(folder, "%s_%s_%s.hdr" % (stem, name, slot))
        BC.write_hdr(path, img)
        return path

    ids, active = BS._look_ids(scene)
    multi = len(ids) > 1 and SC.driver_available(SC.LOOK_DRIVER_TYPE)
    if not multi:
        drop_look_graph(scene)
        look = SC.active_look_id(scene)            # 0.43.6: the backdrop shows the active look
        prev = str(SC.get_chan_soft(img_node, "filename", "") or "")
        path = bake_look(look, prev, "hintergrund")
        SC.set_chan_soft(img_node, "filename", path)
        return path
    nodes = look_images(scene)
    paths = {}
    for lid in ids:
        node = nodes.get(lid)
        prev = str(SC.get_chan_soft(node, "filename", "") or "") if node is not None else ""
        if live and lid != active and prev:
            paths[lid] = prev                      # live gesture: only the active look
            continue
        paths[lid] = bake_look(lid, prev, "hintergrund_L%d" % lid)
    wire_looks(scene, ids, paths)
    return paths.get(active) or paths[ids[0]]


# ---------------------------------------------------------------- image per look (0.48.0)
# per look: cmOctaneImage (power <- cmOctaneFloattexture.value <- lookDriver.weight,
# look driver gain = background level), sum via cmOctaneAddtexture -> bgemis.
# The single image (bgimg) stays, but is then not attached to the emission.
TAG_LOOKID = "QKLI"
TAG_BGWIRED = "QKBW"       # on bgemis: wired look ids "0,1,2"
LOOK_ROLES = ("bglookadd", "bglookw", "bglookdrv", "bglookimg")


def look_images(scene):
    out = {}
    for it in SC.find_by_role(scene, "bglookimg", first=False) or []:
        try:
            out[int(SC.read_tag(it, TAG_LOOKID))] = it
        except (TypeError, ValueError):
            pass
    return out


def _look_items(scene):
    items = []
    for role in LOOK_ROLES:
        items += SC.find_by_role(scene, role, first=False) or []
    return items


def drop_look_graph(scene):
    """Back to one image (bgimg on the emission)."""
    emis = SC.find_by_role(scene, "bgemis")
    items = _look_items(scene)
    if not items and not (emis is not None and SC.read_tag(emis, TAG_BGWIRED)):
        return False
    if emis is not None:
        for it, c in SC.link_sources(emis, SC.EMIS_TEX_CHAN):
            if any(x.id == it.id for x in items):
                SC.unlink(it, c, emis, SC.EMIS_TEX_CHAN)
        SC.set_tag(emis, TAG_BGWIRED, "")
        img = SC.find_by_role(scene, "bgimg")
        if img is not None and not any(it.id == img.id for it, _c in SC.link_sources(emis, SC.EMIS_TEX_CHAN)):
            SC.link(img, "output", emis, SC.EMIS_TEX_CHAN)
    if items:
        SC._delete([it.id for it in items])
    return True


def wire_looks(scene, ids, paths):
    emis = SC.find_by_role(scene, "bgemis")
    st = SC.studio_item(scene, create=True)
    if emis is None or st is None:
        return False
    want = ",".join(str(i) for i in ids)
    if SC.read_tag(emis, TAG_BGWIRED) != want or set(look_images(scene)) != set(ids):
        _build_look_graph(scene, emis, st, ids)
        SC.set_tag(emis, TAG_BGWIRED, want)
    nodes = look_images(scene)
    for lid in ids:
        node = nodes.get(lid)
        if node is not None and lid in paths:
            SC.set_chan_soft(node, "filename", paths[lid])
    return True


def set_look_gain(scene, gain):
    """Background level onto the look drivers (instead of the power of the one image)."""
    n = 0
    for d in SC.find_by_role(scene, "bglookdrv", first=False) or []:
        SC.set_chan_soft(d, "gain", float(gain))
        n += 1
    return n


def _build_look_graph(scene, emis, st, ids):
    import studio_bakescene as BS
    for it, c in SC.link_sources(emis, SC.EMIS_TEX_CHAN):
        SC.unlink(it, c, emis, SC.EMIS_TEX_CHAN)
    old = _look_items(scene)
    if old:
        SC._delete([it.id for it in old])
    gain = SC.bg_gain(scene)
    imgs = []
    for lid in ids:
        img = scene.addItem("cmOctaneImage")
        img.name = "%s_Image_L%d" % (PTAG, lid)
        SC.set_tag(img, SC.TAG_ROLE, "bglookimg")
        SC.set_tag(img, TAG_LOOKID, lid)
        SC.set_chan_soft(img, "gamma", 1.0)
        w = scene.addItem("cmOctaneFloattexture")
        w.name = "%s_LookWeight_L%d" % (PTAG, lid)
        SC.set_tag(w, SC.TAG_ROLE, "bglookw")
        SC.set_tag(w, TAG_LOOKID, lid)
        d = scene.addItem(SC.LOOK_DRIVER_TYPE)
        d.name = "%s_LookDriver_L%d" % (PTAG, lid)
        SC.set_tag(d, SC.TAG_ROLE, "bglookdrv")
        SC.set_tag(d, TAG_LOOKID, lid)
        SC.set_chan_soft(d, "lookId", int(lid))
        SC.set_chan_soft(d, "gain", float(gain))
        SC.link(st, SC.LOOK_CHAN, d, SC.DRIVER_LOOK)
        SC._link_seq_if_used(st, d)
        SC.link(d, "weight", w, "value")
        SC.link(w, "output", img, "power")
        imgs.append(img)
    acc = imgs[0]
    for k, img in enumerate(imgs[1:], 1):
        a = scene.addItem("cmOctaneAddtexture")
        a.name = "%s_LookSum_%d" % (PTAG, k)
        SC.set_tag(a, SC.TAG_ROLE, "bglookadd")
        SC.link(acc, "output", a, "texture1")
        SC.link(img, "output", a, "texture2")
        acc = a
    SC.link(acc, "output", emis, SC.EMIS_TEX_CHAN)
    SC.log("Backdrop: graph for %d looks built" % len(ids))


# ---------------------------------------------------------------- setup
def _mask(scene):
    for it in scene.iterItems("mask"):
        try:
            if it.channel("ptag").get() == PTAG:
                return it
        except Exception:
            continue
    return None


def _build_material(scene):
    """Mask QK_Hintergrund -> Octane material -> diffuse (black) with
    texture emission -> image node. Like the canvas (studio_setup), but
    visible to the camera only."""
    mask = _mask(scene)
    if mask is None:
        SC.run("select.item {%s} set" % scene.renderItem.id)
        mask = SC.create_via(scene, "shader.create mask", "mask", name="%s (Mask)" % PTAG)
        SC.set_chan_soft(mask, "ptag", PTAG)
    SC.set_tag(mask, SC.TAG_ROLE, "bgmask")
    uni_before = set(it.id for it in scene.iterItems("cmOctaneUniversalmat"))
    SC.run("select.item {%s} set" % mask.id)
    octmat = SC.create_via(scene, "shader.create material.octaneRenderer",
                           "material.octaneRenderer", name="%s_OctaneMat" % PTAG)
    SC.set_tag(octmat, SC.TAG_ROLE, "bgmat")
    SC.run("select.item {%s} set" % octmat.id)
    if not SC.run_soft("texture.parent {%s} -1" % mask.id):
        SC.run_soft("texture.parent parent:{%s} position:-1 item:{%s}" % (mask.id, octmat.id))
    uni = [it for it in scene.iterItems("cmOctaneUniversalmat") if it.id not in uni_before]
    if uni:
        universal = uni[0]
    else:
        universal = SC.create_via(scene, "octane.materialMacro cmOctaneUniversalmat",
                                  "cmOctaneUniversalmat", name="%s_Universal" % PTAG)
        SC.link(universal, "output", octmat, "oc_materialnode")
    SC.run("select.item {%s} set" % universal.id)
    diff_before = set(it.id for it in scene.iterItems("cmOctaneDiffusemat"))
    rgb_before = set(it.id for it in scene.iterItems("cmOctaneRgbSpectrum"))
    SC.run("octane.materialMacro convertToDiffuse")
    diffuse = next(it for it in scene.iterItems("cmOctaneDiffusemat") if it.id not in diff_before)
    diffuse.name = "%s_Diffuse" % PTAG
    SC.set_tag(diffuse, SC.TAG_ROLE, "bgdiffuse")
    for rgb in [it for it in scene.iterItems("cmOctaneRgbSpectrum") if it.id not in rgb_before]:
        for (dst, chan) in SC.link_targets(rgb, "output"):
            if dst.id == diffuse.id:
                SC.unlink(rgb, "output", diffuse, chan)
        if not SC.link_targets(rgb, "output"):
            SC.set_tag(rgb, SC.TAG_ROLE, "orphan")          # 0.42.1: for studio.removeStudio
    SC.set_chan_soft(diffuse, "diffuse", 0.0)
    SC.set_chan_soft(diffuse, "transmission", 0.0)
    SC.run("select.item {%s} set" % diffuse.id)
    emis = SC.create_via(scene, "octane.materialMacro %s" % SC.EMIS_TYPE, SC.EMIS_TYPE,
                         name="%s_Emission" % PTAG)
    SC.set_tag(emis, SC.TAG_ROLE, "bgemis")
    for c, v in (("power", float(SC.EMIS_POWER)), ("surfaceBrightness", 1),
                 ("illumination", 0), ("visibleOnSpecular", 0), ("castShadows", 0)):
        SC.set_chan_soft(emis, c, v)
    SC.link(emis, "output", diffuse, SC.DIFFUSE_EMIS_CHAN)
    SC.run("select.item {%s} set" % diffuse.id)
    img = SC.create_via(scene, "octane.materialMacro cmOctaneImage", "cmOctaneImage",
                        name="%s_Image" % PTAG)
    SC.set_tag(img, SC.TAG_ROLE, "bgimg")
    for (dst, chan) in SC.link_targets(img, "output"):
        SC.unlink(img, "output", dst, chan)
    SC.link(img, "output", emis, SC.EMIS_TEX_CHAN)
    SC.set_chan_soft(img, "gamma", 1.0)
    SC.set_chan_soft(img, "power", SC.bg_gain(scene))     # 0.15: background level
    return img


def build(scene, distance=None):
    """Create the plane + material (or reactivate). Returns the mesh."""
    before = SC.octane_value_ids(scene)
    try:
        return _build(scene, distance)
    finally:
        SC.tag_orphans(scene, before)                       # 0.42.1


def _build(scene, distance=None):
    cam = SC.render_camera(scene)
    if cam is None:
        raise RuntimeError("No render camera -- the backdrop needs a camera.")
    C, R = SC.canvas_frame(scene)
    eye = SC.camera_eye(scene) or (0.0, 0.0, 0.0)
    if distance is None:
        # behind the studio sphere: reflections and light still come from it
        distance = math.sqrt(sum((a - b) ** 2 for a, b in zip(eye, C))) + 2.0 * R
    mesh = SC.find_by_role(scene, "bgmesh")
    if mesh is None:
        sel = [it.id for it in scene.selected]
        mesh = SC.create_via(scene, "item.create mesh", "mesh", name=PTAG)
        SC.set_tag(mesh, SC.TAG_ROLE, "bgmesh")
        SC.run("select.item {%s} set" % mesh.id)
        before = set(it.id for it in scene.iterItems(MESHOP))
        SC.run("meshop.create %s" % MESHOP)
        mop = next((it for it in scene.iterItems(MESHOP) if it.id not in before), None)
        if mop is None:
            raise RuntimeError("MeshOp %s not available (restart Modo?)" % MESHOP)
        SC.set_tag(mop, SC.TAG_ROLE, "bgop")
        SC.set_tag(mesh, "SLKO", mop.id)
        g = lx.object.ItemGraph(lx.object.Scene(scene.scene).GraphLookup(GRAPH))
        g.AddLink(cam.internalItem, mop.internalItem)
        SC.set_chan_soft(mop, "materialTag", PTAG)
        SC.set_chan_soft(mop, "followCamera", 1)
        SC.set_chan_soft(mop, "distance", float(distance))
        # camera only: no shadows, not in reflections
        for c, v in (("oc_camera_visibility", 1), ("oc_shadow_visibility", 0),
                     ("oc_general_visibility", 1.0)):
            SC.set_chan_soft(mesh, c, v)
        # Leave visible in the viewport: Octane also hides meshes hidden in the
        # viewport in the render (LIVE 0.16.0).
        SC.run_soft("!select.drop item")
        for i in sel:
            SC.run_soft("!select.item {%s} add" % i)
    else:
        SC.set_chan_soft(mesh, "render", "default")
        SC.set_chan_soft(mesh, "visible", "default")
    if SC.find_by_role(scene, "bgimg") is None:
        _build_material(scene)
    canvas = SC.find_by_role(scene, "canvas")
    if canvas is not None:
        SC.set_tag(canvas, TAG_BG, "plane")
    try:                                                 # 0.40.3
        spec, light = visibility(scene)
        if spec or light:
            set_visibility(scene, spec, light)
    except Exception as e:
        SC.log("Backdrop visibility: %s" % e)
    bake_view(scene)
    return mesh


# ---------------------------------------------------------------- visibility (0.40.3)
# Selectable as with an Octane emitter: background also visible in reflections
# (visibleOnSpecular) and/or as light for the product
# (illumination). So that reflection/light rays reach the plane at all,
# it then stands INSIDE the studio sphere (in front of its rim);
# otherwise behind it as before (camera only).
TAG_BGVIS = "QKBV"      # on the canvas: "s" (reflection), "l" (light), both "sl"


def visibility(scene):
    canvas = SC.find_by_role(scene, "canvas")
    v = (SC.read_tag(canvas, TAG_BGVIS) or "") if canvas is not None else ""
    return ("s" in v), ("l" in v)


def _default_distance(scene):
    C, R = SC.canvas_frame(scene)
    eye = SC.camera_eye(scene) or (0.0, 0.0, 0.0)
    return math.sqrt(sum((a - b) ** 2 for a, b in zip(eye, C))) + 2.0 * R


def inside_distance(scene, margin=0.95):
    """Distance of the plane at which its corners still lie inside the studio sphere
    (or None if the camera is not inside the sphere)."""
    cam = SC.render_camera(scene)
    if cam is None:
        return None
    C, R = SC.canvas_frame(scene)
    m = lx.object.Matrix(cam.channel("worldMatrix").get()).Get4()
    eye = [float(v) for v in m[3][:3]]
    X, Y, Z = ([float(v) for v in m[i][:3]] for i in range(3))
    hw, hh, shift, _a = lens(scene, cam)
    rel = [e - c for e, c in zip(eye, C)]
    if sum(v * v for v in rel) >= R * R:
        return None
    best = None
    for su in (-1.0, 1.0):
        for sv in (-1.0, 1.0):
            lx_, ly_ = su * hw + shift[0], sv * hh + shift[1]
            d = [lx_ * X[i] + ly_ * Y[i] - Z[i] for i in range(3)]
            n = math.sqrt(sum(v * v for v in d))
            d = [v / n for v in d]
            b = sum(d[i] * rel[i] for i in range(3))
            disc = b * b - (sum(v * v for v in rel) - R * R)
            t = -b + math.sqrt(max(disc, 0.0))          # exit from the sphere
            cosv = 1.0 / n                               # axial distance = t * cos
            D = t * cosv
            best = D if best is None else min(best, D)
    if best is None:
        return None
    # the plane must not move in front of the product (sphere centre)
    front = sum((c - e) * -z for c, e, z in zip(C, eye, Z))
    if best * margin < front * 1.15:
        return None
    return best * margin


def set_visibility(scene, specular, light):
    """Switch the background in reflections / as light on or off."""
    canvas = SC.find_by_role(scene, "canvas")
    if canvas is not None:
        SC.set_tag(canvas, TAG_BGVIS, ("s" if specular else "") + ("l" if light else ""))
    emis = SC.find_by_role(scene, "bgemis")
    if emis is not None:
        SC.set_chan_soft(emis, "visibleOnSpecular", 1 if specular else 0)
        SC.set_chan_soft(emis, "illumination", 1 if light else 0)
    mop = SC.find_by_role(scene, "bgop")
    dist = None
    if mop is not None:
        if specular or light:
            dist = inside_distance(scene)
            if dist is None:
                SC.log("Backdrop: plane does not fit between the product and the studio "
                       "(camera outside or studio too small) -- stays behind it")
        if dist is None:
            dist = _default_distance(scene)
        SC.set_chan_soft(mop, "distance", float(dist))
    return dist


def hide(scene):
    mesh = SC.find_by_role(scene, "bgmesh")
    if mesh is not None:
        # only render off (0.16.1): toggling viewport visibility coincided
        # in time with an Octane crash (IdleVisitor)
        SC.set_chan_soft(mesh, "render", "off")
    canvas = SC.find_by_role(scene, "canvas")
    if canvas is not None:
        SC.set_tag(canvas, TAG_BG, "aus")


# ---------------------------------------------------------------- spots (0.16)
# Light patches directly on the background (like spots on a cyclorama):
# in the image frame (x -1 left .. 1 right, y -1 bottom .. 1 top), they add
# to the studio image. For the camera only, they light nothing.
TAG_BGSPOTS = "SLKV"


def bg_spots(scene):
    import json
    canvas = SC.find_by_role(scene, "canvas")
    raw = SC.read_tag(canvas, TAG_BGSPOTS) if canvas is not None else None
    try:
        return [dict(d) for d in json.loads(raw)] if raw else []
    except Exception:
        return []


def set_bg_spots(scene, spots):
    import json
    canvas = SC.find_by_role(scene, "canvas")
    if canvas is not None:
        SC.set_tag(canvas, TAG_BGSPOTS, json.dumps(spots[:8], separators=(",", ":")))


def bg_spot_edit(scene, index, values):
    spots = bg_spots(scene)
    if not 0 <= index < len(spots):
        raise IndexError("Backdrop lamp %d does not exist" % (index + 1))
    sp = spots[index]
    col = list(sp.get("col", [1.0, 1.0, 1.0]))
    for k, v in values.items():
        if k in ("r", "g", "b"):
            col["rgb".index(k)] = SC._clampk(k, v)
        else:
            sp[k] = SC._clampk(k, v)
    sp["col"] = col
    set_bg_spots(scene, spots)


def bg_spot_add(scene, x=0.0, y=0.0):
    spots = bg_spots(scene)
    if len(spots) >= 8:
        raise RuntimeError("At most 8 backdrop lamps.")
    spots.append({"x": SC._clampk("x", x), "y": SC._clampk("y", y), "size": 0.5, "soft": 2.0,
                  "tilt": 0.0, "dir": 90.0, "gain": 1.0, "col": [1.0, 1.0, 1.0]})
    set_bg_spots(scene, spots)
    return len(spots) - 1


def bg_spot_remove(scene, index):
    spots = bg_spots(scene)
    if 0 <= index < len(spots):
        del spots[index]
        set_bg_spots(scene, spots)


def spots_image(spots, w, h):
    """(H, W, 3) sum of the background spots in the image frame."""
    import numpy as np
    if not spots:
        return None
    x = (np.arange(w) + 0.5) / w * 2.0 - 1.0
    y = 1.0 - (np.arange(h) + 0.5) / h * 2.0
    x, y = np.meshgrid(x, y)
    first, rest = spots[0], spots[1:]
    L = {"spot_x": first.get("x", 0.0), "spot_y": first.get("y", 0.0),
         "spot_size": first.get("size", 0.5), "spot_soft": first.get("soft", 2.0),
         "spot_tilt": first.get("tilt", 0.0), "spot_tilt_dir": first.get("dir", 90.0),
         "spot_col": tuple(float(c) * float(first.get("gain", 1.0))
                           for c in first.get("col", (1.0, 1.0, 1.0))),
         "spots": rest}
    return BC.spot_field(x, y, L)


# ---------------------------------------------------------------- patches on the map (0.40.9)
def frame_azel(scene, pts):
    """Image frame points [(x, y)] -> [(az, el)] on the studio sphere."""
    from qkCore import placement as PL
    cam = SC.render_camera(scene)
    if cam is None or not pts:
        return []
    hw, hh, shift, _a = lens(scene, cam)
    m = lx.object.Matrix(cam.channel("worldMatrix").get()).Get4()
    eye = tuple(float(v) for v in m[3][:3])
    C, R = SC.canvas_frame(scene)
    d = BC.view_dirs_at(eye, m, hw, hh, shift, [p[0] for p in pts], [p[1] for p in pts], C, R)
    return [PL.az_el_from_dir(tuple(float(c) for c in v)) for v in d]


def bg_spots_map(scene, n=24):
    """Background patches for the light map: per patch centre, circle (50 %),
    outside (10 %), direction handle and two neighbour points (for converting
    map -> image frame while dragging), all as (az, el)."""
    out = []
    for i, sp in enumerate(bg_spots(scene)):
        x, y = float(sp.get("x", 0.0)), float(sp.get("y", 0.0))
        r1 = float(sp.get("size", 0.5))
        r2 = r1 * float(sp.get("soft", 2.0))
        tl = max(0.0, min(80.0, float(sp.get("tilt", 0.0))))
        dd = 0.25 + 0.75 * tl / 80.0
        da = math.radians(float(sp.get("dir", 90.0)))
        ring = [(x + r1 * math.cos(2 * math.pi * k / n), y + r1 * math.sin(2 * math.pi * k / n)) for k in range(n + 1)]
        outer = [(x + r2 * math.cos(2 * math.pi * k / n), y + r2 * math.sin(2 * math.pi * k / n)) for k in range(n + 1)]
        pts = [(x, y), (x + 0.02, y), (x, y + 0.02), (x + dd * math.cos(da), y + dd * math.sin(da))] + ring + outer
        ae = frame_azel(scene, pts)
        if len(ae) != len(pts):
            continue
        out.append({"idx": i, "x": x, "y": y, "size": r1, "soft": float(sp.get("soft", 2.0)),
                    "tilt": tl, "dir": float(sp.get("dir", 90.0)), "gain": float(sp.get("gain", 1.0)),
                    "c": ae[0], "jx": ae[1], "jy": ae[2], "t": ae[3],
                    "ring": ae[4:5 + n], "outer": ae[5 + n:]})
    return out


# ---------------------------------------------------------------- frame (0.17)
def frame_outline(scene, n=16):
    """Edge of the camera image as an (az, el) list on the studio sphere -- for the
    light map (which part of the sphere is the background in the image?)."""
    import numpy as np
    from qkCore import placement as PL
    cam = SC.render_camera(scene)
    if cam is None:
        return []
    hw, hh, shift, aspect = lens(scene, cam)
    m = lx.object.Matrix(cam.channel("worldMatrix").get()).Get4()
    eye = tuple(float(v) for v in m[3][:3])
    C, R = SC.canvas_frame(scene)
    w, h = n + 1, max(3, int(round((n + 1) / max(aspect, 0.2))))
    d = BC.view_dirs(eye, m, hw, hh, shift, w, h, C, R)
    ring = [d[0, i] for i in range(w)] + [d[j, w - 1] for j in range(1, h)] + \
        [d[h - 1, i] for i in range(w - 2, -1, -1)] + [d[j, 0] for j in range(h - 2, 0, -1)]
    return [PL.az_el_from_dir(tuple(float(c) for c in v)) for v in ring]
