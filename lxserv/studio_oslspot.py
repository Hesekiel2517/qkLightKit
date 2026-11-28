#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_oslspot.py
#
# 0.49.0 Spot distribution as OSL (osl/qkSpot.osl, qkCore.oslspot; after
# Leonard's OctaneSpotlight_final.osl). Instead of the Octane spotlight
# distribution, an OSL node with spherical projection hangs on the spot's oc_distribution:
#   Cone      <- driver:cone (slBeam)       } linked via value nodes,
#   EdgeSharp <- driver:hard (slHardness)   } keys work in the render
#   Shape, Softness, Hotspot, HotspotSize   from the character preset
#   Intensity 1, Tint 1 (the colour is still done by the light)
#
#   studio.oslSpot mode:info|node|attach|preset|detach [item] [preset]
#     node    create and select an empty OSL node 'QK_OSL_Spot' (then Browse...
#             to osl/qkSpot.osl, spherical projection on "Projection", save as
#             osl/qkSpot_template.lxo -- once, as for the studio)
#     attach  the selected spots (or item) get the OSL distribution,
#             preset fresnel|profile|par|flood (default: the remembered one, else fresnel)
#     preset  only change the character
#     detach  back to the Octane spotlight distribution, delete the OSL parts
# The spotlight distribution stays in place on attach (only unplugged),
# so detach can go back without a rebuild.

import os
import traceback

import lx
import modo
from lxu.command import BasicCommand

import studio_config as SC
import studio_osl as SO
from qkCore import oslspot as OSP

TEMPLATE = "qkSpot_template.lxo"
NODE_NAME = "QK_OSL_Spot"
ROLE = "oslspot"                 # TAG_ROLE on node, value nodes, projection
TAG_PARTS = "QKON"               # on the rig: "node,proj,val,val,..." (node first)
TAG_PRESET = "QKOP"              # on the rig: character; set = OSL spot wanted
DIST_CHAN = "oc_distribution"
PROJ_TYPE = "cmOctaneSphericalProj"
PROJ_IN = "Projection"           # input of the OSL node (label in the shader)
FEED = (("Cone", "cone"), ("EdgeSharp", "hard"))   # input <- driver output


def names():
    return OSP.input_names()


def shader_path():
    return SO.spot_shader_path()


def template_path():
    return os.path.join(SC._KIT, "osl", TEMPLATE)


def preset_of(rig):
    p = (SC.read_tag(rig, TAG_PRESET) or "").strip().lower()
    return p if p in OSP.PRESETS else OSP.DEFAULT_PRESET


def wanted(rig):
    return bool((SC.read_tag(rig, TAG_PRESET) or "").strip())


# --- Parts -------------------------------------------------------------------
def part_ids(rig):
    return [x for x in (SC.read_tag(rig, TAG_PARTS) or "").split(",") if x]


def node_for(scene, rig):
    ids = part_ids(rig)
    if not ids:
        return None
    try:
        it = scene.item(ids[0])
    except Exception:
        return None
    return it if it is not None and it.type == SO.OSL_TYPE else None


def parts_of(scene, rig):
    """All remaining OSL parts of the spot (for deleting/cleaning up)."""
    out = []
    for i in part_ids(rig):
        try:
            it = scene.item(i)
        except Exception:
            it = None
        if it is not None:
            out.append(it)
    return out


def projection_of(node):
    for it, _c in SC.link_sources(node, PROJ_IN):
        return it
    return None


def ensure_projection(scene, node):
    """Spherical projection on "Projection" (Leonard's setup, step 2)."""
    have = projection_of(node)
    if have is not None:
        return have
    if not SC.has_chan(node, PROJ_IN):
        SC.log("OSL spot: %s has no '%s' input -- the projection must be plugged in by hand"
               % (node.name, PROJ_IN))
        return None
    proj = scene.addItem(PROJ_TYPE)
    proj.name = "%s_Projection" % node.name
    if not SC.link(proj, "output", node, PROJ_IN):
        SC._delete([proj.id])
        return None
    return proj


def _import_node(scene):
    path = template_path()
    if not os.path.isfile(path):
        SC.log("OSL spot: no template %s -- create it once: studio.oslSpot mode:node, "
               "Browse... %s, save as %s" % (path, shader_path(), TEMPLATE))
        return None
    try:
        sel = [it.id for it in scene.selected]
    except Exception:
        sel = []
    try:
        return SO._import_template(scene, path, names=names(), want=shader_path(),
                                   node_name=NODE_NAME, role=ROLE, extra_keep=(PROJ_TYPE,))
    finally:
        SO._reselect(sel)


# --- Values ------------------------------------------------------------------
def values(rig):
    beam = float(SC.get_chan_soft(rig, "slBeam", 30.0) or 30.0)
    hard = float(SC.get_chan_soft(rig, "slHardness", 0.6) or 0.0)
    return OSP.spot_values(beam, hard, preset_of(rig))


def link_feeds(scene, rig, node):
    """Cone/EdgeSharp from the driver; returns the linked inputs."""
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


def push(scene, rig, node, linked=()):
    """Write fixed values (preset); linked inputs stay."""
    ins = SO.inputs(node, names())
    k = 0
    for name, v in values(rig).items():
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


def _linked_names(node):
    out = set()
    ins = SO.inputs(node, names())
    for name, _o in FEED:
        v = ins.get(name)
        if v is not None and SC.link_sources(v, "float.X"):
            out.add(name)
    return out


# --- Attach / detach ---------------------------------------------------------
def _plug(light, src):
    """src alone on oc_distribution."""
    for it, c in SC.link_sources(light, DIST_CHAN):
        if it.id != src.id:
            SC.unlink(it, c, light, DIST_CHAN)
    if not any(it.id == src.id for it, _c in SC.link_sources(light, DIST_CHAN)):
        return SC.link(src, "output", light, DIST_CHAN)
    return True


def attach(scene, rig, preset=None):
    if SC.rig_type(rig) != "spot":
        SC.log("OSL spot: %s is not a spot" % rig.name)
        return None
    light = SC.area_light_for(scene, rig)
    if light is None:
        SC.log("OSL spot: %s has no light" % rig.name)
        return None
    if preset:
        SC.set_tag(rig, TAG_PRESET, preset if preset in OSP.PRESETS else OSP.DEFAULT_PRESET)
    elif not wanted(rig):
        SC.set_tag(rig, TAG_PRESET, OSP.DEFAULT_PRESET)
    node = node_for(scene, rig)
    if node is None or SO.missing(node, names()):
        if node is not None:
            SC._delete([it.id for it in parts_of(scene, rig)])
        node = _import_node(scene)
        scene = modo.Scene()
        if node is None:
            return None
        node.name = "%s_OSL" % rig.name
    proj = ensure_projection(scene, node)
    vals = list(SO.inputs(node, names()).values())
    for it in [node] + vals + ([proj] if proj is not None else []):
        SC.set_tag(it, SC.TAG_ROLE, ROLE)
    SC.set_tag(rig, TAG_PARTS, ",".join([node.id] + ([proj.id] if proj is not None else [])
                                        + [v.id for v in vals]))
    linked = link_feeds(scene, rig, node)
    n = push(scene, rig, node, linked)
    if not _plug(light, node):
        SC.log("OSL spot: could not plug %s into %s:%s" % (node.name, light.name, DIST_CHAN))
        return None
    SC.set_chan_soft(light, "oc_octaneLight", 1)
    SC.log("OSL spot %s: %s (%s), %d value(s), %s linked"
           % (rig.name, node.name, OSP.PRESETS[preset_of(rig)]["label"], n,
              "+".join(sorted(linked)) or "nothing"))
    return node


def set_preset(scene, rig, preset):
    SC.set_tag(rig, TAG_PRESET, preset)
    node = node_for(scene, rig)
    if node is None:
        return attach(scene, rig, preset)
    push(scene, rig, node, _linked_names(node))
    SC.log("OSL spot %s: %s" % (rig.name, OSP.PRESETS[preset_of(rig)]["label"]))
    return node


def drop(scene, rig, keep_wish=False):
    """Delete the OSL parts, plug the spotlight distribution back in (if any)."""
    light = SC.area_light_for(scene, rig)
    parts = parts_of(scene, rig)
    ids = set(it.id for it in parts)
    if light is not None:
        for it, c in SC.link_sources(light, DIST_CHAN):
            if it.id in ids:
                SC.unlink(it, c, light, DIST_CHAN)
        dist = SC.spot_dist_for(scene, rig)
        if dist is not None:
            _plug(light, dist)
    if parts:
        SC._delete(sorted(ids))
    SC.set_tag(rig, TAG_PARTS, "")
    if not keep_wish:
        SC.set_tag(rig, TAG_PRESET, "")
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
        try:
            r = scene.item(ident)
        except Exception:
            r = None
        return [r] if r is not None else []
    return SC.rigs_from_selection(scene)


def info(scene):
    SC.log("OSL spot: shader %s, template %s (%s)"
           % (shader_path(), template_path(), "found" if os.path.isfile(template_path()) else "missing"))
    for r in SC.all_rigs(scene):
        if SC.rig_type(r) != "spot":
            continue
        node = node_for(scene, r)
        if node is None:
            SC.log("  %s: Octane spotlight distribution" % r.name)
            continue
        miss = SO.missing(node, names())
        SC.log("  %s: %s, %s, %s, linked %s" % (
            r.name, node.name, OSP.PRESETS[preset_of(r)]["label"],
            "all inputs" if not miss else "%d input(s) missing" % len(miss),
            "+".join(sorted(_linked_names(node))) or "nothing"))


class CmdOslSpot(BasicCommand):
    def __init__(self):
        super().__init__()
        self.dyna_Add("mode", lx.symbol.sTYPE_STRING)
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        self.dyna_Add("preset", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(1, lx.symbol.fCMDARG_OPTIONAL)
        self.basic_SetFlags(2, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        try:
            scene = modo.Scene()
            mode = (self.dyna_String(0, "") or "info").strip().lower()
            ident = self.dyna_String(1, "").strip() if self.dyna_IsSet(1) else ""
            preset = self.dyna_String(2, "").strip().lower() if self.dyna_IsSet(2) else ""
            if preset and preset not in OSP.PRESETS:
                SC.log("OSL spot: unknown preset %r (%s)" % (preset, ", ".join(OSP.PRESETS)))
                return
            if mode == "info":
                info(scene)
                return
            if mode == "node":
                shader_path()
                n = scene.addItem(SO.OSL_TYPE)
                n.name = NODE_NAME
                SC.run_soft("select.item {%s} set" % n.id)
                # 0.54.1 (live 24.11.: "the commands do nothing"): only on the schematic
                # and with the Octane window open does the form on the left show Browse...
                SC.run_soft("schematic.addItem item:{%s}" % n.id)
                SC.run_soft("octane.openViewport")
                SC.log("OSL spot: node %s created -- load %s with Browse..., then save the "
                       "scene as %s" % (n.name, shader_path(), template_path()))
                return
            rigs = [r for r in rigs_for(scene, ident) if SC.rig_type(r) == "spot"]
            if not rigs:
                SC.log("OSL spot: select a spot")
                return
            for r in rigs:
                if mode == "attach":
                    attach(scene, r, preset or None)
                elif mode == "preset":
                    set_preset(scene, r, preset or OSP.DEFAULT_PRESET)
                elif mode == "detach":
                    n = drop(scene, r)
                    SC.log("OSL spot %s: back to the Octane spotlight distribution (%d part(s) removed)"
                           % (r.name, n))
                else:
                    SC.log("OSL spot: unknown mode %r (info, node, attach, preset, detach)" % mode)
                    return
                scene = modo.Scene()
        except Exception as e:
            for l in traceback.format_exc().splitlines():
                SC.log("ERROR: " + l)
            SC.fail(msg, "studio.oslSpot failed", e)


lx.bless(CmdOslSpot, "studio.oslSpot")
