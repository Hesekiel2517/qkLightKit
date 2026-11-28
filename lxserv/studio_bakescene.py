# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_bakescene.py
#
# Bake path: scene -> HDR -> clip -> Octane. NOT a server (no bless),
# so that studio_config (auto-bake) and studio_bake (command) can import it
# without loading a module with lx.bless twice.

import os
import re
import tempfile
import time


import studio_config as SC
from qkCore import arealight as AL
from qkCore import lobe as BC

DEFAULT_WIDTH = 1024
TAG_WIDTH = "SLKW"     # on the bake clip: last chosen width

# Octane image texture (type LIVE verified; channel names = candidates,
# gate B2 in the docs).
IMAGE_TYPE = "cmOctaneImage"
IMAGE_FILE_CHANS = ("filename", "file", "oc_filename", "imageFilename")


def light_params(rig, gate, scene=None, eye=None):
    g = lambda c, d: SC.get_chan_soft(rig, c, d)
    if scene is not None:
        eff = SC.effective_values(scene, rig, eye)     # 0.9 Pin
    else:
        eff = SC.user_values(rig)
    return dict(
        azimuth=float(eff["az"]),
        elevation=float(eff["el"]),
        size=float(eff["size"]),
        stretch=float(eff["stretch"]),
        rotation=float(eff["rotation"]),
        hardness=float(g("slHardness", 0.35)),
        feather=float(g("slFeather", 1.0)),
        intensity=float(g("slIntensity", 4.0)),
        kelvin=float(g("slKelvin", 5600.0)),
        use_kelvin=bool(g("slUseKelvin", 1)),
        tint=SC.tint_of(rig),                       # 0.14 color filter
        hdr_shape=SC.hdr_shape_of(rig),             # 0.46.2 round / rectangle / octagon
        **(SC.spot_params_of(scene, rig, eff) if scene is not None else {}),
        gate=gate,
    )


def ordered_rigs(scene, purpose=None):
    """purpose "licht" (light: studio sphere) / "hintergrund" (background: plane) filters by
    slVisMode (0.17); None = all."""
    rigs = _ordered(scene)
    if purpose == "licht":
        return [r for r in rigs if SC.vis_mode(r) != 2]
    if purpose == "hintergrund":
        return [r for r in rigs if SC.vis_mode(r) != 1]
    return rigs


def _ordered(scene):
    """Chain order via the order tag (stable on rename)."""
    def key(r):
        try:
            return int(SC.read_tag(r, SC.TAG_ORDER) or 10 ** 6)
        except ValueError:
            return 10 ** 6
    return sorted((r for r in SC.all_rigs(scene) if not SC.is_area_rig(r)), key=key)


def _scene_key(scene):
    try:
        fn = scene.filename
    except Exception:
        fn = None
    if fn:
        return os.path.join(os.path.dirname(fn), "SLK_bake"), \
            os.path.splitext(os.path.basename(fn))[0]
    name = re.sub(r"[^A-Za-z0-9_-]+", "_", scene.name or "untitled")
    return os.path.join(tempfile.gettempdir(), "SLK_bake"), name


def _keep_selection(fn):
    """Bake must NOT change the selection -- otherwise the
    light panel disappears after every solo/mute click."""
    def wrap(scene, *a, **k):
        try:
            sel = [it.id for it in scene.selected]
        except Exception:
            sel = []
        try:
            return fn(scene, *a, **k)
        finally:
            try:                                # 0.48.5: unchanged -> do nothing
                same = [it.id for it in scene.selected] == sel
            except Exception:
                same = False
            if same:
                pass
            elif sel:
                SC.run_soft("select.item {%s} set" % sel[0])
                for i in sel[1:]:
                    SC.run_soft("select.item {%s} add" % i)
            else:
                SC.run_soft("select.drop item")
    return wrap


def _look_ids(scene):
    """Ids of the looks in list order and the active one (0.43.6)."""
    try:
        import studio_looks as LK
        st = LK.read_studio(scene)
        return [lk.id for lk in st.looks], st.active_look
    except Exception as e:
        SC.log("Looks n/a: %s" % e)
        return [0], 0


def _slot(prev):
    """Octane caches by file name: write _A/_B alternately."""
    return "B" if str(prev or "").endswith("_A.hdr") else "A"


@_keep_selection
def studio_lights(scene, look_id=None):
    """0.47.0: the lobe lights of a look (default: active look) as in the
    bake -- for the OSL shader (studio_osl). Returns (lights, backdrop, gain)."""
    rigs = ordered_rigs(scene, "licht")
    any_solo = any(SC.get_chan_soft(r, "slSolo", 0) for r in SC.all_rigs(scene))
    eye = SC.camera_eye(scene)
    if look_id is None:
        look_id = _look_ids(scene)[1]
    lights = [light_params(r, AL.gate(bool(SC.get_chan_soft(r, "slSolo", 0)),
                                      bool(SC.get_chan_soft(r, "slMute", 0)), any_solo),
                           scene, eye)
              for r in rigs if SC.in_look(r, look_id)]
    bd, gain = SC.backdrop(scene)
    return lights, bd, gain


def osl_attached(scene):
    """0.47.0: is the OSL shader attached to the studio emission? Then the bake
    wires no image nodes (it still writes the images for the Light Studio)."""
    emis = SC.find_by_role(scene, "emis")
    return emis is not None and bool(SC.read_tag(emis, TAG_OSL))


TAG_OSL = "QKOS"           # 0.47.0: on the emission: ident of the OSL node


def bake_scene(scene, width=None):
    """Computes + writes the HDR, updates clip + Octane image node.
    0.43.6: with several looks one image per look (weighted via the look
    driver, wire_octane_looks); at small width (live gesture) only the
    active look."""
    clip = SC.find_by_role(scene, "bake")
    if width is None:
        try:
            width = int(SC.read_tag(clip, TAG_WIDTH) or DEFAULT_WIDTH)
        except ValueError:
            width = DEFAULT_WIDTH
        if width < DEFAULT_WIDTH // 2:
            width = DEFAULT_WIDTH                 # 0.45.8: old live value in the tag (scenes before 0.45.8)
    width = max(64, int(width))
    live = width < DEFAULT_WIDTH // 2

    rigs = ordered_rigs(scene, "licht")       # 0.17: "background only" does not emit
    # Solo counts across ALL rigs: a solo on an area light also mutes
    # the sphere lights.
    any_solo = any(SC.get_chan_soft(r, "slSolo", 0) for r in SC.all_rigs(scene))
    eye = SC.camera_eye(scene)
    params = [(r, light_params(r, AL.gate(bool(SC.get_chan_soft(r, "slSolo", 0)),
                                          bool(SC.get_chan_soft(r, "slMute", 0)), any_solo),
                               scene, eye))
              for r in rigs]
    try:
        import studio_pinwatch
        studio_pinwatch.note_baked(scene, eye)
    except Exception:
        pass

    ids, active = _look_ids(scene)
    multi = len(ids) > 1 and SC.driver_available(SC.LOOK_DRIVER_TYPE)
    if len(ids) > 1 and not multi:
        SC.log("Look driver not registered (Modo restarted?) -> studio HDR shows the active look only.")
    t0 = time.time()
    bd, gain = SC.backdrop(scene)
    folder, stem = _scene_key(scene)
    os.makedirs(folder, exist_ok=True)

    def bake_look(lid):
        lights = [p for r, p in params if SC.in_look(r, lid)]
        return lights, BC.bake_cached(lights, width, width // 2, backdrop=bd, backdrop_gain=gain)

    lit = False                              # 0.44.3.3: flag on the clip (SC.studio_image_lit)
    if not multi:
        lights, img = bake_look(active)
        lit = bool(lights)
        prev = SC.get_chan_soft(clip, "filename", "") if clip is not None else ""
        path = os.path.join(folder, "%s_studio_%s.hdr" % (stem, _slot(prev)))
        BC.write_hdr(path, img)
        SC.log("bake: %d lights, %dx%d, %.0f ms -> %s"
               % (len(lights), width, width // 2, (time.time() - t0) * 1000, path))
        drop_look_graph(scene)
        wire_octane_image(scene, path)
        active_path = path
    else:
        nodes = look_images(scene)
        paths, n = {}, 0
        for lid in ids:
            node = nodes.get(lid)
            prev = SC.get_chan_soft(node, "filename", "") if node is not None else ""
            if live and lid != active and prev:
                paths[lid] = str(prev)              # live gesture: only the active look
                continue
            lights, img = bake_look(lid)
            lit = lit or bool(lights)
            path = os.path.join(folder, "%s_studio_L%d_%s.hdr" % (stem, lid, _slot(prev)))
            BC.write_hdr(path, img)
            paths[lid] = path
            n += 1
        SC.log("bake: %d look(s) of %d, %dx%d, %.0f ms"
               % (n, len(ids), width, width // 2, (time.time() - t0) * 1000))
        wire_octane_looks(scene, ids, paths)
        active_path = paths.get(active) or paths[ids[0]]

    # Modo clip (remember width, preview): shows the active look
    if clip is None:
        clip = SC.create_via(scene, "clip.addStill {%s}" % active_path, "videoStill",
                             name="SLK_StudioHDR")
        SC.set_tag(clip, SC.TAG_ROLE, "bake")
    elif SC.set_chan_soft(clip, "filename", active_path):
        # 0.44.4.16: restore selection afterwards (the bake clip used to stay selected)
        SC.reload_clip(scene, clip, keep=tuple(r.id for r in SC.all_rigs(scene)))
    if not live:
        # 0.45.8: remember only a full width. Before, every live gesture left
        # 256 in the tag, and every later "full" bake (width None) stayed coarse --
        # with several looks also only for the active look (LIVE test scene).
        SC.set_tag(clip, TAG_WIDTH, width)
    SC.set_tag(clip, SC.TAG_BAKELIT, "1" if (lit or (multi and live)) else "0")

    try:                                   # 0.14: update the background plane too
        import studio_bglib
        if studio_bglib.active(scene):
            studio_bglib.bake_view(scene, studio_bglib.LIVE_WIDTH
                                   if width < DEFAULT_WIDTH // 2 else None)
    except Exception as e:
        SC.log("Backdrop bake failed: %s" % e)
    return active_path


# ---------------------------------------------------------------------------
# 0.43.6: Octane graph for several looks on the studio emission
#   per look: cmOctaneImage (power <- cmOctaneFloattexture.value <- lookDriver.weight)
#   sum:      cmOctaneAddtexture chain -> emission efficiencyortexture
# Built only when the look list changes (tag QKLW on the emission);
# after that only file names change. No render right after (facts).
# ---------------------------------------------------------------------------
TAG_LOOKID = "QKLI"        # on image node/weight/driver: look id
TAG_WIRED = "QKLW"         # on the emission: wired look ids "0,1,2"


def look_images(scene):
    out = {}
    for it in SC.find_by_role(scene, "bakeimg", first=False) or []:
        v = SC.read_tag(it, TAG_LOOKID)
        if v not in (None, ""):
            try:
                out[int(v)] = it
            except ValueError:
                pass
    return out


def _look_graph_items(scene):
    items = []
    for role in ("lookadd", "lookw", "lookdrv"):
        items += SC.find_by_role(scene, role, first=False) or []
    items += [it for it in (SC.find_by_role(scene, "bakeimg", first=False) or [])
              if SC.read_tag(it, TAG_LOOKID) not in (None, "")]
    return items


def drop_look_graph(scene):
    """Tear down the multi-look graph (back to one image)."""
    emis = SC.find_by_role(scene, "emis")
    items = _look_graph_items(scene)
    if not items and not (emis is not None and SC.read_tag(emis, TAG_WIRED)):
        return False
    if emis is not None:
        for it, c in SC.link_sources(emis, SC.EMIS_TEX_CHAN):
            if any(x.id == it.id for x in items):
                SC.unlink(it, c, emis, SC.EMIS_TEX_CHAN)
        SC.set_tag(emis, TAG_WIRED, "")
    if items:
        SC._delete([it.id for it in items])
    return True


def _osl_refresh(scene):
    try:
        import studio_osl
        studio_osl.refresh(scene)
    except Exception as e:
        SC.log("OSL studio refresh: %s" % e)
    return True


def wire_octane_looks(scene, ids, paths):
    """One image node per look, weighted and summed at the studio emission."""
    if osl_attached(scene):
        return _osl_refresh(scene)
    emis = SC.find_by_role(scene, "emis")
    st = SC.studio_item(scene, create=True)
    if emis is None or st is None:
        return False
    want = ",".join(str(i) for i in ids)
    if SC.read_tag(emis, TAG_WIRED) != want or set(look_images(scene)) != set(ids):
        _build_look_graph(scene, emis, st, ids)
        SC.set_tag(emis, TAG_WIRED, want)
    nodes = look_images(scene)
    for lid in ids:
        node = nodes.get(lid)
        if node is not None and lid in paths:
            SC.set_chan_soft(node, "filename", paths[lid])
    return True


def _build_look_graph(scene, emis, st, ids):
    # remove the old graph and the single image (without look id)
    for it, c in SC.link_sources(emis, SC.EMIS_TEX_CHAN):
        SC.unlink(it, c, emis, SC.EMIS_TEX_CHAN)
    old = _look_graph_items(scene)
    old += [it for it in (SC.find_by_role(scene, "bakeimg", first=False) or [])
            if SC.read_tag(it, TAG_LOOKID) in (None, "")]
    if old:
        SC._delete([it.id for it in old])
    imgs = []
    for lid in ids:
        img = scene.addItem(IMAGE_TYPE)
        img.name = "SLK_StudioImage_L%d" % lid
        SC.set_tag(img, SC.TAG_ROLE, "bakeimg")
        SC.set_tag(img, TAG_LOOKID, lid)
        SC.set_chan_soft(img, "gamma", 1.0)
        w = scene.addItem("cmOctaneFloattexture")
        w.name = "SLK_LookWeight_L%d" % lid
        SC.set_tag(w, SC.TAG_ROLE, "lookw")
        SC.set_tag(w, TAG_LOOKID, lid)
        d = scene.addItem(SC.LOOK_DRIVER_TYPE)
        d.name = "SLK_LookDriver_L%d" % lid
        SC.set_tag(d, SC.TAG_ROLE, "lookdrv")
        SC.set_tag(d, TAG_LOOKID, lid)
        SC.set_chan_soft(d, "lookId", int(lid))
        SC.link(st, SC.LOOK_CHAN, d, SC.DRIVER_LOOK)
        SC._link_seq_if_used(st, d)               # 0.48.0 look sequence
        SC.link(d, "weight", w, "value")
        SC.link(w, "output", img, "power")
        imgs.append(img)
    acc = imgs[0]
    for k, img in enumerate(imgs[1:], 1):
        a = scene.addItem("cmOctaneAddtexture")
        a.name = "SLK_LookSum_%d" % k
        SC.set_tag(a, SC.TAG_ROLE, "lookadd")
        SC.link(acc, "output", a, "texture1")
        SC.link(img, "output", a, "texture2")
        acc = a
    SC.link(acc, "output", emis, SC.EMIS_TEX_CHAN)
    SC.log("Studio HDR: graph for %d looks built" % len(ids))


def wire_octane_image(scene, path):
    """Hook the bake HDR into the canvas emission (create once, then
    only swap the file name). The canvas sphere has globe UVs = lat-long,
    so the default UV projection suffices (gate B1: check orientation)."""
    emis = SC.find_by_role(scene, "emis")
    if emis is None:
        return False
    if osl_attached(scene):
        return _osl_refresh(scene)      # 0.47.0: OSL shader emits, no image node

    img = SC.find_by_role(scene, "bakeimg")
    if img is None:
        # 0.43.6.1: via scene.addItem (like the looks graph). The macro
        # 'octane.materialMacro cmOctaneImage' later in the session silently
        # created nothing anymore (LIVE 2026-11-03: after deleting a
        # look the studio image was missing).
        try:
            img = scene.addItem(IMAGE_TYPE)
            img.name = "SLK_StudioImage"
        except Exception as e:
            SC.log("Octane image node via addItem n/a: %s -- trying the macro" % e)
            diffuse = SC.find_by_role(scene, "diffuse")
            try:
                if diffuse is not None:
                    SC.run("select.item {%s} set" % diffuse.id)
                img = SC.create_via(scene, "octane.materialMacro %s" % IMAGE_TYPE,
                                    IMAGE_TYPE, name="SLK_StudioImage")
            except Exception as e2:
                SC.log("Octane image node n/a: %s" % e2)
                return False
        SC.set_tag(img, SC.TAG_ROLE, "bakeimg")
        # The macro might dock it somewhere -> unlink everything.
        for (dst, chan) in SC.link_targets(img, "output"):
            SC.unlink(img, "output", dst, chan)
        if not SC.link(img, "output", emis, SC.EMIS_TEX_CHAN):
            SC.alert("Studio HDR Not Connected",
                     "The baked HDR could not be connected to the studio emission. "
                     "Connect it manually: '%s' -> '%s'.%s"
                     % (img.name, emis.name, SC.EMIS_TEX_CHAN))
    elif not any(it.id == img.id for it, _ in SC.link_sources(emis, SC.EMIS_TEX_CHAN)):
        # e.g. after a repair by studio.setup (new emission)
        SC.link(img, "output", emis, SC.EMIS_TEX_CHAN)
    # The HDR is linear: Octane image node at gamma 1 (default 2.2 "legacy
    # gamma" raises contrast and saturation and makes the intensity
    # non-linear -- LIVE in the render 2026-10-28)
    SC.set_chan_soft(img, "gamma", 1.0)
    for chan in IMAGE_FILE_CHANS:
        if SC.has_chan(img, chan):
            SC.set_chan_soft(img, chan, path)
            return True
    SC.log("WARNING: file name channel on %s unknown (Gate B2)." % IMAGE_TYPE)
    return False
