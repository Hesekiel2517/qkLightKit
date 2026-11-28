#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_oslpanel.py
#
# 0.54.0 fixtures as OSL -- default (Leonard 24.11.: "make it the default").
# Every fixture (softbox, strip, octa; not spot, not HDR) gets on
# oc_distribution an OSL node with osl/qkPanel.osl (qkCore.oslpanel):
#   shape and profile (Softbox, Strip Box, Octabox, Beauty Dish, Flat), lamps and
#   flags (like the lamp image), grid (slGrid/slGridAngle/slGridSoft).
#   W/H <- driver width/height (linked, animatable), everything else as a value.
#   The colour stays in lightCol (Kelvin x gel via the driver).
# For Octane this replaces the lamp image (image layer "lightColor") and the
# spotlight distribution of the grid. Without a template, with painted paths or too
# many lamps/flags it stays with the image (as up to 0.53).
#
#   studio.oslPanel mode:info|node|attach|preset|grid|detach [item] [preset] [grid]
#     node    create and select an empty OSL node 'QK_OSL_Panel' (then Browse...
#             to osl/qkPanel.osl, save as osl/qkPanel_template.lxo -- once)
#     attach  the selected fixtures (or item) get the OSL fixture
#     preset  softbox|strip|octabox|beautydish|flat
#     grid    grid: full angle in degrees (0 = off) -- sets slGrid/slGridAngle
#     detach  back to the lamp image (preset tag "off", stays off)
# Further fixtures get a copy (item.duplicate keeps the inputs,
# facts 5.11.), only the first one comes from the template.

import os
import traceback

import lx
import modo
from lxu.command import BasicCommand

import studio_config as SC
import studio_osl as SO
from qkCore import arealight as AL
from qkCore import oslpanel as OPN

TEMPLATE = "qkPanel_template.lxo"
NODE_NAME = "QK_OSL_Panel"
ROLE = "oslpanel"                # TAG_ROLE on node and value nodes
TAG_PARTS = "QKPN"               # on the rig: "node,val,val,..." (node first)
TAG_PRESET = "QKPP"              # on the rig: preset; empty = by type, "off" = lamp image
DIST_CHAN = "oc_distribution"
FEED = (("W", "width"), ("H", "height"))          # input <- driver output
TYPES = ("softbox", "strip", "octa")
_NOTE = {}                                        # one-time log notes


def names():
    return OPN.input_names()


def shader_path():
    return SO._write_generated(OPN.SHADER, OPN.panel_shader())


def template_path():
    return os.path.join(SC._KIT, "osl", TEMPLATE)


def _note(key, text):
    if not _NOTE.get(key):
        _NOTE[key] = True
        SC.log(text)


# --- wish, preset ------------------------------------------------------------
def applies(rig):
    """Fixture that can have the OSL fixture (type)."""
    try:
        return SC.rig_type(rig) in TYPES
    except Exception:
        return False


def wish(rig):
    return (SC.read_tag(rig, TAG_PRESET) or "").strip().lower()


def wanted(rig):
    """On by default; only "off" switches it off."""
    return applies(rig) and wish(rig) != OPN.OFF


def preset_of(rig):
    return OPN.preset_for(SC.rig_type(rig), wish(rig))


def grid_of(rig):
    """Grid as full angle (0 = off), softness 0..1."""
    if not SC.get_chan_soft(rig, "slGrid", 0):
        return 0.0, 0.5
    return (min(max(SC._f(rig, "slGridAngle", 60.0), 5.0), 179.0),
            min(max(SC._f(rig, "slGridSoft", 0.5), 0.0), 1.0))


def template_ok():
    return os.path.isfile(template_path())


# --- parts -------------------------------------------------------------------
def part_ids(rig):
    return [x for x in (SC.read_tag(rig, TAG_PARTS) or "").split(",") if x]


def _item(scene, ident):
    if not ident:
        return None                                 # never item(None) (crashes Modo)
    try:
        return scene.item(ident)
    except Exception:
        return None


def node_for(scene, rig):
    ids = part_ids(rig)
    it = _item(scene, ids[0]) if ids else None
    return it if it is not None and it.type == SO.OSL_TYPE else None


def parts_of(scene, rig):
    return [it for it in (_item(scene, i) for i in part_ids(rig)) if it is not None]


def _template_node(scene):
    """Any complete panel node of the scene (source for copies)."""
    for it in SC.find_by_role(scene, ROLE, first=False) or []:
        try:
            if it.type == SO.OSL_TYPE and not SO.missing(it, names()):
                return it
        except Exception:
            continue
    return None


def _duplicate(scene, src):
    """Copy of src with its own value nodes (item.duplicate keeps the
    inputs, LIVE 5.11.). Returns the new node or None."""
    before = SO._all_ids(scene)
    try:
        sel = [it.id for it in scene.selected]
    except Exception:
        sel = []
    try:
        SC.run_soft("select.item {%s} set" % src.id)
        if not SC.run_soft("item.duplicate instance:false all:true mods:true"):
            return None
        scene = modo.Scene()
        new = [it for it in scene.iterItems() if it.id not in before]
        nodes = [it for it in new if it.type == SO.OSL_TYPE]
        node = nodes[0] if nodes else None
        if node is not None and SO.missing(node, names()):
            SO.repair_inputs(scene, node, names())
        if node is None or SO.missing(node, names()):
            if new:
                SC._delete([it.id for it in new])
            return None
        try:                                        # the copy is not attached to the original's fixture
            for c in list(node.channel("output").fwdLinked):
                SC.unlink(node, "output", c.item, c.name)
        except Exception as e:
            SC.log("OSL panel: copy links: %s" % e)
        return node
    finally:
        SO._reselect(sel)


def _import_node(scene):
    path = template_path()
    if not os.path.isfile(path):
        _note("template", "OSL panel: no template %s -- lights keep the lamp image. Create it once: "
                          "studio.oslPanel mode:node, Browse... %s, save as %s"
              % (path, shader_path(), TEMPLATE))
        return None
    try:
        sel = [it.id for it in scene.selected]
    except Exception:
        sel = []
    try:
        return SO._import_template(scene, path, names=names(), want=shader_path(),
                                   node_name=NODE_NAME, role=ROLE)
    finally:
        SO._reselect(sel)


def _new_node(scene):
    src = _template_node(scene)
    if src is not None:
        node = _duplicate(scene, src)
        if node is not None:
            return node
    return _import_node(scene)


# --- values ------------------------------------------------------------------
def values(scene, rig):
    """Input values or None (the shader cannot handle the fixture: path, too many
    lamps/flags)."""
    light = SC.area_light_for(scene, rig)
    params = SC.spot_params_of(scene, rig) if SC.card_active(rig) else None
    if params is not None and not OPN.supported(params):
        return None
    w = SC._f(light, "width", 1.0) if light is not None else 1.0
    h = SC._f(light, "height", 1.0) if light is not None else 1.0
    shape = AL.SHAPE.get(SC.rig_type(rig), "rectangle")
    grid, soft = grid_of(rig)
    return OPN.panel_values(params, preset_of(rig), shape, grid=grid, grid_soft=soft, size=(w, h))


def link_feeds(scene, rig, node):
    drv = SC.driver_for(scene, rig)
    if drv is None or not SC.driver_available():
        return set()
    ins = SO.inputs(node, names())
    done = set()
    for name, out in FEED:
        v = ins.get(name)
        if v is not None and SC.has_chan(drv, out) and SO._feed(drv, out, v):
            done.add(name)
    return done


def _linked_names(node):
    out = set()
    ins = SO.inputs(node, names())
    for name, _o in FEED:
        v = ins.get(name)
        if v is not None and SC.link_sources(v, "float.X"):
            out.add(name)
    return out


def push(scene, rig, node, linked=None, vals=None):
    """Write values (changed ones only); linked inputs stay."""
    vals = values(scene, rig) if vals is None else vals
    if vals is None:
        return -1
    linked = _linked_names(node) if linked is None else linked
    ins = SO.inputs(node, names())
    k = 0
    for name, v in vals.items():
        it = ins.get(name)
        if it is None or name in linked:
            continue
        try:
            if abs(float(it.channel("float.X").get()) - float(v)) < 1e-9:
                continue
        except Exception:
            pass
        if SC.set_chan_soft(it, "float.X", float(v)):
            k += 1
    return k


# --- attach / detach ---------------------------------------------------------
def _plug(light, src):
    """src alone on oc_distribution."""
    for it, c in SC.link_sources(light, DIST_CHAN):
        if it.id != src.id:
            SC.unlink(it, c, light, DIST_CHAN)
    if not any(it.id == src.id for it, _c in SC.link_sources(light, DIST_CHAN)):
        return SC.link(src, "output", light, DIST_CHAN)
    return True


def _image_off(scene, rig):
    layer = SC.scrim_layer(scene, rig)
    if layer is not None:
        SC.set_chan_soft(layer, "enable", 0)


def attach(scene, rig, preset=None):
    """Attach the OSL fixture (or update its values). Returns the node or
    None (then it stays with the lamp image)."""
    if not applies(rig):
        return None
    light = SC.area_light_for(scene, rig)
    if light is None:
        return None
    if preset:
        SC.set_tag(rig, TAG_PRESET, preset)
    elif wish(rig) == OPN.OFF:
        SC.set_tag(rig, TAG_PRESET, "")
    vals = values(scene, rig)
    if vals is None:
        _note("unsupported:" + rig.id, "OSL panel %s: painted path or too many lamps/flags -- "
                                       "keeps the lamp image" % rig.name)
        return None
    node = node_for(scene, rig)
    if node is None or SO.missing(node, names()):
        if node is not None:
            SC._delete([it.id for it in parts_of(scene, rig)])
        node = _new_node(scene)
        scene = modo.Scene()
        if node is None:
            return None
        node.name = "%s_OSL" % rig.name
        ins = list(SO.inputs(node, names()).values())
        for it in [node] + ins:
            SC.set_tag(it, SC.TAG_ROLE, ROLE)
        SC.set_tag(rig, TAG_PARTS, ",".join([node.id] + [v.id for v in ins]))
        linked = link_feeds(scene, rig, node)
        n = push(scene, rig, node, linked, vals)
        SC.log("OSL panel %s: %s (%s), %d value(s), %s linked"
               % (rig.name, node.name, OPN.PRESETS[preset_of(rig)]["label"], n,
                  "+".join(sorted(linked)) or "nothing"))
    else:
        push(scene, rig, node, None, vals)
    _drop_spotdist(scene, rig, light)
    if not _plug(light, node):
        SC.log("OSL panel: could not plug %s into %s:%s" % (node.name, light.name, DIST_CHAN))
        return None
    SC.set_chan_soft(light, "oc_octaneLight", 1)
    _image_off(scene, rig)
    return node


def _drop_spotdist(scene, rig, light):
    """The shader now does the grid: remove the spotlight distribution."""
    if SC.spot_dist_for(scene, rig) is not None and SC.rig_type(rig) != "spot":
        try:
            SC._drop_spot_dist(scene, rig, light)
        except Exception as e:
            SC.log("OSL panel: grid distribution: %s" % e)


def sync(scene, rig):
    """From push_scrim: True if the OSL fixture takes over the light."""
    if not wanted(rig):
        return False
    if node_for(scene, rig) is None and not template_ok() and _template_node(scene) is None:
        _note("template", "OSL panel: no template %s -- lights keep the lamp image. Create it once: "
                          "studio.oslPanel mode:node, Browse... osl/%s, save as %s"
              % (template_path(), OPN.SHADER, TEMPLATE))
        return False
    return attach(scene, rig) is not None


def drop(scene, rig, keep_wish=False):
    """Delete the OSL parts; afterwards push_scrim makes the lamp image again."""
    light = SC.area_light_for(scene, rig)
    parts = parts_of(scene, rig)
    ids = set(it.id for it in parts)
    if light is not None:
        for it, c in SC.link_sources(light, DIST_CHAN):
            if it.id in ids:
                SC.unlink(it, c, light, DIST_CHAN)
    if parts:
        SC._delete(sorted(ids))
    SC.set_tag(rig, TAG_PARTS, "")
    if not keep_wish:
        SC.set_tag(rig, TAG_PRESET, OPN.OFF)
    return len(parts)


def remove_orphans(scene, rigs):
    used = set()
    for r in rigs:
        used.update(part_ids(r))
    dead = [it.id for it in (SC.find_by_role(scene, ROLE, first=False) or []) if it.id not in used]
    if dead:
        SC._delete(dead)
    return len(dead)


def rigs_for(scene, ident=""):
    if ident:
        r = _item(scene, ident)
        return [r] if r is not None else []
    return SC.rigs_from_selection(scene)


def info(scene):
    SC.log("OSL panel: shader %s, template %s (%s)"
           % (shader_path(), template_path(), "found" if template_ok() else "missing"))
    for r in SC.all_rigs(scene):
        if not applies(r):
            continue
        node = node_for(scene, r)
        if node is None:
            SC.log("  %s: lamp image%s" % (r.name, " (OSL off)" if wish(r) == OPN.OFF else ""))
            continue
        miss = SO.missing(node, names())
        g, _s = grid_of(r)
        SC.log("  %s: %s, %s%s, %s, linked %s" % (
            r.name, node.name, OPN.PRESETS[preset_of(r)]["label"], ", grid %g°" % g if g else "",
            "all inputs" if not miss else "%d input(s) missing" % len(miss),
            "+".join(sorted(_linked_names(node))) or "nothing"))


class CmdOslPanel(BasicCommand):
    def __init__(self):
        super().__init__()
        self.dyna_Add("mode", lx.symbol.sTYPE_STRING)
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        self.dyna_Add("preset", lx.symbol.sTYPE_STRING)
        self.dyna_Add("grid", lx.symbol.sTYPE_FLOAT)
        for i in (1, 2, 3):
            self.basic_SetFlags(i, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        try:
            scene = modo.Scene()
            mode = (self.dyna_String(0, "") or "info").strip().lower()
            ident = self.dyna_String(1, "").strip() if self.dyna_IsSet(1) else ""
            preset = self.dyna_String(2, "").strip().lower() if self.dyna_IsSet(2) else ""
            if preset and preset not in OPN.PRESETS:
                SC.log("OSL panel: unknown preset %r (%s)" % (preset, ", ".join(OPN.PRESETS)))
                return
            if mode == "info":
                info(scene)
                return
            if mode == "node":
                path = shader_path()
                n = scene.addItem(SO.OSL_TYPE)
                n.name = NODE_NAME
                SC.run_soft("select.item {%s} set" % n.id)
                # 0.54.1 (live 24.11.: "the commands do nothing"): only on the schematic
                # and with the Octane window open does the form on the left show Browse...
                SC.run_soft("schematic.addItem item:{%s}" % n.id)
                SC.run_soft("octane.openViewport")
                SC.log("OSL panel: node %s created -- load %s with Browse..., then save the "
                       "scene as %s" % (n.name, path, template_path()))
                return
            rigs = [r for r in rigs_for(scene, ident) if applies(r)]
            if not rigs:
                SC.log("OSL panel: select a softbox, strip or octa light")
                return
            for r in rigs:
                if mode == "attach":
                    if attach(scene, r, preset or None) is None:
                        SC.log("OSL panel %s: not attached (see above)" % r.name)
                elif mode == "preset":
                    SC.set_tag(r, TAG_PRESET, preset or preset_of(r))
                    if attach(scene, r) is None:
                        SC.push_scrim(scene, r)
                elif mode == "grid":
                    g = float(self.dyna_Float(3, 0.0)) if self.dyna_IsSet(3) else 0.0
                    SC.set_chan_soft(r, "slGrid", 1 if g > 0.0 else 0)
                    if g > 0.0:
                        SC.set_chan_soft(r, "slGridAngle", min(max(g, 5.0), 179.0))
                    if node_for(scene, r) is not None:
                        attach(scene, r)
                    else:
                        SC.set_area_shape(scene, r)
                elif mode == "detach":
                    n = drop(scene, r)
                    SC.set_area_shape(scene, r)          # grid back as spotlight distribution
                    SC.push_scrim(scene, r)              # lamp image back on
                    SC.log("OSL panel %s: back to the lamp image (%d part(s) removed)" % (r.name, n))
                else:
                    SC.log("OSL panel: unknown mode %r (info, node, attach, preset, grid, detach)" % mode)
                    return
                scene = modo.Scene()
        except Exception as e:
            for l in traceback.format_exc().splitlines():
                SC.log("ERROR: " + l)
            SC.fail(msg, "studio.oslPanel failed", e)


lx.bless(CmdOslPanel, "studio.oslPanel")
