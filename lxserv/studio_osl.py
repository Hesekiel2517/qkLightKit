#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_osl.py
#
# 0.47.0 OSL instead of bake for the studio (concept route C, test 5.11. LIVE):
#   studio.oslStudio mode:info|node|template|attach|link|push|detach [item]
#     template (0.47.2) import template osl/qkStudio_template.lxo and attach;
#             attach without a ready node does this by itself
#     link    (0.47.1) wire slots to the HDR lights (keys play in the render)
#     node    create and select an empty OSL node 'QK_OSL_Studio' (then Browse...)
#     info    Event Log: found qkStudio node, missing inputs, lights
#     attach  node onto the studio emission (instead of the image), override to
#             "Reload Material Each Frame", write the light values
#     push    only rewrite the values (active look)
#     detach  back to the baked image
# The node must have inputs. Only the plugin creates them: load
# osl/qkStudio.osl once via "Browse..." (later: import template, LIVE 5.11.:
# scene.open mode:import keeps the inputs).
# Values go into float.X of the value nodes (SC.set_chan_soft -> keyed values
# get a key). Animation via links from the light channels follows.

import os
import traceback

import lx
import modo
from lxu.command import BasicCommand

import studio_config as SC
import studio_bakescene as BS
from qkCore import oslgen as OG

OSL_TYPE = "cmOctaneOSLTexture"
SHADER = "qkStudio.osl"
ROLE = "oslstudio"
RELOAD_CHAN = "oc_animationReloadMatrial"     # that is its name in the plugin (LIVE 5.11.)


def shader_path():
    """osl/qkStudio.osl in the kit; rewritten if the generated code differs."""
    path = os.path.join(SC._KIT, "osl", SHADER)
    src = OG.studio_shader()
    try:
        cur = open(path, encoding="utf-8").read() if os.path.isfile(path) else None
    except Exception:
        cur = None
    if cur != src:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(src)
    return path


# --- 0.47.2: template instead of Browse -------------------------------------------
# Only the plugin creates the inputs (Browse...). So the kit ships
# osl/qkStudio_template.lxo: an empty scene with one qkStudio node,
# loaded once by hand via Browse. scene.open mode:import brings the node
# with all inputs and value nodes (LIVE 5.11.); whatever else the template
# scene brings (camera, light, shader tree), the kit deletes selectively.
TEMPLATE = "qkStudio_template.lxo"
# Delete only these types from the template scene. 0.47.2 LIVE: deleting all but
# the node (including assemblies, schematic nodes, workspace) took
# two value nodes along (DirMode, FlipV); assemblies could not be deleted.
_JUNK_TYPES = ("mesh", "camera", "sunLight", "pointLight", "spotLight", "areaLight",
               "domeLight", "cylinderLight", "photometryLight", "portal",
               "environment", "envMaterial", "advancedMaterial", "defaultShader",
               "lightMaterial", "mask", "shaderFolder", "renderOutput")
VALUE_TYPE = "cmOctaneFloat"


def template_path():
    return os.path.join(SC._KIT, "osl", TEMPLATE)


def _all_ids(scene):
    try:
        return set(it.id for it in scene.iterItems())
    except Exception:
        return set()


def import_template(scene):
    """Import the template, point the path to the kit shader, delete extras.
    Returns the node or None (no template / import without inputs)."""
    path = template_path()
    if not os.path.isfile(path):
        SC.log("OSL studio: no template %s" % path)
        return None
    try:
        sel = [it.id for it in scene.selected]       # 0.48.5: restore selection afterwards
    except Exception:
        sel = []
    try:
        return _import_template(scene, path)
    finally:
        _reselect(sel)


def _reselect(ids):
    alive = []
    for i in ids:
        if not i:
            continue                                  # never item(None) (crashes Modo)
        try:
            if modo.Scene().item(i) is not None:
                alive.append(i)
        except Exception:
            pass
    if alive:
        SC.run_soft("select.item {%s} set" % alive[0])
        for i in alive[1:]:
            SC.run_soft("select.item {%s} add" % i)
    else:
        SC.run_soft("select.drop item")


def _import_template(scene, path, names=None, want=None, node_name="QK_OSL_Studio", role=ROLE,
                     extra_keep=()):
    """0.49.0: also for other templates (spot): names = shader inputs,
    want = path of the kit shader, extra_keep = types that stay with the node
    (e.g. the projection). Returns the node or None."""
    before = _all_ids(scene)
    if not SC.run_soft("scene.open filename:{%s} mode:import" % path):
        return None
    scene = modo.Scene()
    new = []
    for it in scene.iterItems():
        if it.id not in before:
            new.append(it)
    nodes = [it for it in new if it.type == OSL_TYPE]
    node = max(nodes, key=lambda n: len(inputs(n, names))) if nodes else None
    keep = set()
    if node is not None:
        keep.add(node.id)
        keep.update(v.id for v in inputs(node, names).values())
        keep.update(it.id for it in new if it.type in extra_keep)
    junk = [it.id for it in new if it.id not in keep and it.type in _JUNK_TYPES]
    SC.log("OSL studio: template imported, %d item(s), %d extra removed (%s)"
           % (len(new), len(junk), ", ".join(sorted(set(it.type for it in new
                                                           if it.id in set(junk))))[:200]))
    if junk:
        SC._delete(junk)
    if node is not None and missing(node, names):
        repair_inputs(scene, node, names)          # channels present, value nodes missing
    want = want or shader_path()
    if node is None or missing(node, names):
        if node is not None:                       # channels missing: template older than the shader
            SC._delete([node.id] + [v.id for v in inputs(node, names).values()])
        SC.log("OSL: the template %s has no complete node -- it is older than the shader; "
               "load %s with Browse... and save the template again" % (os.path.basename(path), want))
        return None
    try:
        cur = str(node.channel("oslFilename").get() or "")
    except Exception:
        cur = ""
    if os.path.normpath(cur) != os.path.normpath(want):
        SC.run_soft("select.item {%s} set" % node.id)   # as LIVE 5.11.: inputs stay
        SC.run_soft("item.channel oslFilename {%s}" % want)
    node.name = node_name
    SC.set_tag(node, SC.TAG_ROLE, role)
    return node


def repair_inputs(scene, node, names=None):
    """Add missing value nodes: cmOctaneFloat, output -> input (this is how
    Browse connects them, LIVE 5.11.). The value follows with push."""
    made = 0
    for name in missing(node, names):
        try:
            v = scene.addItem(VALUE_TYPE)             # like the spot translators (0.45.1)
            v.name = name
            if SC.link(v, "output", node, name):
                made += 1
            else:
                SC._delete([v.id])                    # input missing on the node
        except Exception as e:
            SC.log("OSL studio: value node for %s failed: %s" % (name, e))
    SC.log("OSL studio: %d missing value node(s) added to %s" % (made, node.name))
    return made


# --- 0.48.5: fixture lamps as OSL (qkCore.oslscrim) -------------------
# The shader is done and tested (twin against lobe.card_factor); how it
# gets onto the light surface of an Octane fixture (today: Modo image layer
# "lightColor" under the Light Material) is for the live test to settle.
def spot_shader_path():
    """0.48.5: osl/qkSpot.osl (spot distribution after Leonard's OctaneSpotlight)."""
    from qkCore import oslspot as OSP
    return _write_generated(OSP.SHADER, OSP.spot_shader())


def scrim_shader_path():
    from qkCore import oslscrim as OSC
    return _write_generated(OSC.SHADER, OSC.scrim_shader())


def _write_generated(name, src):
    path = os.path.join(SC._KIT, "osl", name)
    try:
        cur = open(path, encoding="utf-8").read() if os.path.isfile(path) else None
    except Exception:
        cur = None
    if cur != src:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(src)
    return path


def scrim_values(scene, rig):
    """Input values of the scrim shader for a fixture (like push_scrim:
    lamps, flags, color = Kelvin x gel; columns mirrored). None if the
    shader cannot do it (painted path, too many lamps/flags)."""
    from qkCore import oslscrim as OSC
    from qkCore import arealight as AL
    params = SC.spot_params_of(scene, rig)
    if not OSC.supported(params):
        return None
    rgb = AL.PH.kelvin_rgb_wb(float(SC.get_chan_soft(rig, "slKelvin", 5600.0) or 5600.0)) \
        if SC.get_chan_soft(rig, "slUseKelvin", 1) else (1.0, 1.0, 1.0)
    tint = SC.tint_of(rig)
    col = tuple(float(a) * float(b) for a, b in zip(rgb, tint))
    return OSC.scrim_values(params, col=col, flip_u=True)


def _is_studio_node(it):
    try:
        return it.type == OSL_TYPE and os.path.basename(
            str(it.channel("oslFilename").get() or "")) == SHADER
    except Exception:
        return False


def studio_nodes(scene):
    return [it for it in scene.iterItems(OSL_TYPE) if _is_studio_node(it)]


def inputs(node, names=None):
    """{input: value node} of the node (only inputs of the studio shader or names)."""
    want = set(OG.input_names() if names is None else names)
    out = {}
    for c in node.channels():
        if c.name not in want:
            continue
        try:
            src = [x.item for x in c.revLinked]
        except Exception:
            src = []
        if src:
            out[c.name] = src[0]
    return out


def missing(node, names=None):
    names = OG.input_names() if names is None else names
    have = inputs(node, names)
    return [n for n in names if n not in have]


def pick_node(scene, ident=None):
    if ident:
        try:
            it = scene.item(ident)
        except Exception:
            return None
        return it if it is not None and it.type == OSL_TYPE else None
    emis = SC.find_by_role(scene, "emis")
    tagged = SC.read_tag(emis, BS.TAG_OSL) if emis is not None else ""
    if tagged:
        try:
            return scene.item(tagged)
        except Exception:
            pass
    nodes = [n for n in studio_nodes(scene) if not missing(n)]
    return nodes[0] if nodes else None


# --- 0.47.1: values live from the light channels (keys work in the render) ------
TAG_HDRDRV = "QKHD"          # on the HDR rig: ident of its OSL driver (qkLight.areaDriver)
TAG_SLOTS = "QKSL"           # on the node: "rigId,rigId,..." in slot order
DRV_ROLE = "osldrv"
# slot input <- driver output (pin direction, color x strength x gate x look)
FROM_DRV = (("Az", "oAz"), ("El", "oEl"), ("R", "oR"), ("G", "oG"), ("B", "oB"))
# slot input <- rig channel (direct)
DIRECT = (("Rot", "slRotation"), ("Size", "slSize"), ("Stretch", "slStretch"),
          ("Hard", "slHardness"), ("Feather", "slFeather"))


def slot_rigs(scene):
    """HDR lights for the slots: all looks (the driver does the gate),
    only lights the shader supports, at most N."""
    out = []
    for r in BS.ordered_rigs(scene, "licht"):
        try:
            if OG.supported(BS.light_params(r, 1.0, scene)):
                out.append(r)
        except Exception as e:
            SC.log("OSL studio: %s skipped (%s)" % (r.name, e))
    return out[:OG.N_LIGHTS]


def hdr_driver(scene, rig):
    """Driver of an HDR light (create and wire if needed)."""
    drv = SC._by_tag(scene, rig, TAG_HDRDRV)
    if drv is None:
        drv = SC.create_via(scene, "item.create %s" % SC.DRIVER_TYPE, SC.DRIVER_TYPE,
                            name="%s_OslDriver" % rig.name)
        SC.set_tag(drv, SC.TAG_ROLE, DRV_ROLE)
        SC.set_tag(rig, TAG_HDRDRV, drv.id)
    for rc, dc in SC.DRIVER_IN:
        if not SC.has_chan(rig, rc) or not SC.has_chan(drv, dc):
            continue
        if not any(it.id == rig.id and c == rc for it, c in SC.link_sources(drv, dc)):
            SC.link(rig, rc, drv, dc)
    try:
        SC.link_driver_cameras(scene, drv)
        cam = SC.render_camera(scene)
        if cam is not None and not any(it.id == cam.id for it, _c in SC.link_sources(drv, SC.DRIVER_CAM)):
            for it, c in SC.link_sources(drv, SC.DRIVER_CAM):
                SC.unlink(it, c, drv, SC.DRIVER_CAM)
            SC.link(cam, "worldMatrix", drv, SC.DRIVER_CAM)
        SC.link_driver_look(scene, drv)
    except Exception as e:
        SC.log("OSL studio: driver links for %s: %s" % (rig.name, e))
    return drv


def _feed(src, schan, val_item):
    """val_item.float.X gets exactly this one source."""
    have = SC.link_sources(val_item, "float.X")
    if any(it.id == src.id and c == schan for it, c in have):
        return True
    for it, c in have:
        SC.unlink(it, c, val_item, "float.X")
    return SC.link(src, schan, val_item, "float.X")


def _unfeed(val_item):
    for it, c in SC.link_sources(val_item, "float.X"):
        SC.unlink(it, c, val_item, "float.X")


def link_slots(scene, node):
    """Wire slots to the HDR lights; returns the rigs."""
    if not SC.driver_available():
        SC.log("OSL studio: driver not registered -> values are written once (no animation)")
        return []
    ins = inputs(node)
    rigs = slot_rigs(scene)
    for k in range(1, OG.N_LIGHTS + 1):
        if k <= len(rigs):
            rig = rigs[k - 1]
            drv = hdr_driver(scene, rig)
            for key, oc in FROM_DRV:
                _feed(drv, oc, ins[OG.slot_name(k, key)])
            for key, rc in DIRECT:
                _feed(rig, rc, ins[OG.slot_name(k, key)])
        else:
            for key, _d, _m in OG.SLOT_INPUTS:
                _unfeed(ins[OG.slot_name(k, key)])
    SC.set_tag(node, TAG_SLOTS, ",".join(r.id for r in rigs))
    keep = {SC.read_tag(r, TAG_HDRDRV) for r in rigs}
    stale = [it.id for it in (SC.find_by_role(scene, DRV_ROLE, first=False) or []) if it.id not in keep]
    if stale:
        SC._delete(stale)                       # drivers of deleted / no longer matching lights
    SC.log("OSL studio: %d light(s) linked (keys on them play in the render)" % len(rigs))
    return rigs


def refresh(scene):
    """After changes (new/deleted light, shape, background): rewire slots
    if the lights changed, fill in fixed values."""
    node = pick_node(scene)
    if node is None or missing(node):
        return False
    want = ",".join(r.id for r in slot_rigs(scene))
    if SC.read_tag(node, TAG_SLOTS) != want:
        link_slots(scene, node)
    push(scene, node, quiet=True)
    return True


def scene_values(scene):
    """Input values for the active look; plus the names of unsupported
    lights (they stay in the bake)."""
    lights, bd, gain = BS.studio_lights(scene)
    skipped = [i for i, L in enumerate(lights) if not OG.supported(L)]
    usable = [L for L in lights if OG.supported(L)]
    if len(usable) > OG.N_LIGHTS:
        skipped += list(range(OG.N_LIGHTS, len(usable)))
        usable = usable[:OG.N_LIGHTS]
    vals = OG.studio_values(usable, backdrop=bd, backdrop_gain=gain)
    vals["DirMode"] = 0.0                       # object space of the canvas sphere
    return vals, len(usable), skipped


def push(scene, node, quiet=False):
    """Write fixed values; linked inputs (light channels) stay."""
    have = inputs(node)
    vals, n, skipped = scene_values(scene)
    linked = set()
    tag = SC.read_tag(node, TAG_SLOTS)
    if tag:
        nlinked = len([x for x in tag.split(",") if x])
        for k in range(1, nlinked + 1):
            for key, _oc in FROM_DRV + DIRECT:
                linked.add(OG.slot_name(k, key))
    k = 0
    for name, v in vals.items():
        it = have.get(name)
        if it is None or name in linked:
            continue
        try:
            if abs(float(it.channel("float.X").get()) - float(v)) < 1e-9:
                continue                      # unchanged: no write, no Octane restart
        except Exception:
            pass
        if SC.set_chan_soft(it, "float.X", float(v)):
            k += 1
    if not quiet:
        SC.log("OSL studio: %d fixed value(s), %d linked, %d light(s)%s"
               % (k, len(linked), n, (", %d light(s) not supported (lamps/paths stay baked)"
                                       % len(skipped)) if skipped else ""))
    return k


def attach(scene, node):
    emis = SC.find_by_role(scene, "emis")
    mat = SC.find_by_role(scene, "mat")
    if emis is None:
        raise RuntimeError("set up a studio first")
    for it, c in SC.link_sources(emis, SC.EMIS_TEX_CHAN):
        if it.id != node.id:
            SC.unlink(it, c, emis, SC.EMIS_TEX_CHAN)
    if not any(it.id == node.id for it, _c in SC.link_sources(emis, SC.EMIS_TEX_CHAN)):
        SC.link(node, "output", emis, SC.EMIS_TEX_CHAN)
    SC.set_tag(emis, BS.TAG_OSL, node.id)
    SC.set_tag(node, SC.TAG_ROLE, ROLE)
    if mat is not None and SC.has_chan(mat, RELOAD_CHAN):
        SC.set_chan_soft(mat, RELOAD_CHAN, 1)
    link_slots(scene, node)
    push(scene, node)
    SC.log("OSL studio attached: %s -> %s" % (node.name, emis.name))


def detach(scene):
    emis = SC.find_by_role(scene, "emis")
    if emis is None:
        return
    tagged = SC.read_tag(emis, BS.TAG_OSL)
    for it, c in SC.link_sources(emis, SC.EMIS_TEX_CHAN):
        if it.type == OSL_TYPE:
            SC.unlink(it, c, emis, SC.EMIS_TEX_CHAN)
    SC.set_tag(emis, BS.TAG_OSL, "")
    BS.bake_scene(scene)                        # reattaches the image
    SC.log("OSL studio detached%s -> baked image" % ((" (%s)" % tagged) if tagged else ""))


def info(scene):
    path = shader_path()
    nodes = studio_nodes(scene)
    SC.log("OSL studio: shader %s, %d input(s), %d node(s)" % (path, len(OG.input_names()), len(nodes)))
    for n in nodes:
        miss = missing(n)
        SC.log("  %s: %s" % (n.name, "all inputs" if not miss else
                             "%d input(s) missing (load the file with Browse...)" % len(miss)))
    emis = SC.find_by_role(scene, "emis")
    SC.log("  attached: %s" % ((SC.read_tag(emis, BS.TAG_OSL) or "no") if emis is not None else "no studio"))
    _v, n, skipped = scene_values(scene)
    SC.log("  lights: %d for the shader, %d stay baked" % (n, len(skipped)))


class CmdOslStudio(BasicCommand):
    def __init__(self):
        super().__init__()
        self.dyna_Add("mode", lx.symbol.sTYPE_STRING)
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(1, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        try:
            scene = modo.Scene()
            mode = (self.dyna_String(0, "") or "info").strip().lower()
            ident = self.dyna_String(1, "").strip() if self.dyna_IsSet(1) else ""
            if mode == "info":
                info(scene)
                return
            if mode == "detach":
                detach(scene)
                return
            if mode == "node":
                n = scene.addItem(OSL_TYPE)
                n.name = "QK_OSL_Studio"
                SC.set_tag(n, SC.TAG_ROLE, ROLE)
                SC.run_soft("select.item {%s} set" % n.id)
                SC.log("OSL studio: node %s created -- load %s with Browse..., then "
                       "studio.oslStudio mode:attach" % (n.name, shader_path()))
                return
            node = pick_node(scene, ident)
            if mode == "template" or (mode == "attach" and not ident
                                      and (node is None or missing(node))):
                node = import_template(scene) or node
                scene = modo.Scene()
                if mode == "template":
                    mode = "attach" if node is not None and not missing(node) else ""
            if node is None:
                SC.log("OSL studio: no qkStudio node with inputs -- create an Octane OSL Texture "
                       "and load %s with Browse..." % shader_path())
                return
            miss = missing(node)
            if miss:
                SC.log("OSL studio: %s lacks %d input(s), e.g. %s -- load %s again with Browse..."
                       % (node.name, len(miss), miss[0], SHADER))
                return
            if mode == "attach":
                attach(scene, node)
            elif mode == "push":
                push(scene, node)
            elif mode == "link":
                link_slots(scene, node)
                push(scene, node)
            elif mode:
                SC.log("OSL studio: unknown mode %r (info, node, template, attach, link, push, detach)" % mode)
        except Exception as e:
            for l in traceback.format_exc().splitlines():
                SC.log("ERROR: " + l)
            SC.fail(msg, "studio.oslStudio failed", e)


lx.bless(CmdOslStudio, "studio.oslStudio")
