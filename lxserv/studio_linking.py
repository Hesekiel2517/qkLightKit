#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_linking.py  --  0.45.3 light linking in the light model (Plan 0.45,
# AI concept 3.3). Maths in qkCore.linking; here reading and writing in Modo.
#
#   studio.lightLink item:<rig> mode:all|only|exclude|add|remove [meshes:"id,id"]
#       all      = hits everything (link removed)
#       only     = only these meshes       exclude = all except these
#       add      = add to the list (only: there too, exclude: not there either)
#       remove   = take out of the list
#       refresh  = only re-apply (after new objects: their masks are at 1)
#   One undo step; the kit sets the light pass IDs of the kit lamps and the
#   masks of the meshes (oc_meshLightPassMaskID_k) itself. Foreign lights and
#   their IDs stay as they are. HDR lights share the studio HDR and
#   cannot be linked one by one.

import json

import lx
import lxu.command
import modo

import studio_config as SC
from qkCore import linking as LK

TAG_LINK = "SLKM"         # on the rig: {"mode": "only"|"exclude", "meshes": [ids]}
TAG_LINKIDS = "SLKN"      # on the render item: IDs last used for links ("3,20")
KIT_MESH_ROLES = ("canvas", "bgmesh", "flagcard")


# ---------------------------------------------------------------- Reading
def link_spec(rig):
    try:
        d = json.loads(SC.read_tag(rig, TAG_LINK) or "null")
        return d if isinstance(d, dict) and d.get("mode") in ("only", "exclude") else None
    except Exception:
        return None


def set_link_spec(rig, spec):
    SC.set_tag(rig, TAG_LINK, json.dumps(spec, separators=(",", ":")) if spec else "")


def product_meshes(scene):
    """Meshes (and instances) with a light pass mask, without kit parts."""
    out = []
    for typ in ("mesh", "meshInst"):
        try:
            items = list(scene.iterItems(typ))
        except Exception:
            items = []
        for it in items:
            if SC.read_tag(it, SC.TAG_ROLE) in KIT_MESH_ROLES:
                continue
            if LK.mask_chan(1) not in it.channelNames:
                continue
            out.append(it)
    return out


def _masks(meshes):
    out = {}
    for m in meshes:
        d = {}
        for k in range(1, LK.MAX_ID + 1):
            try:
                d[k] = int(m.channel(LK.mask_chan(k)).get())
            except Exception:
                d[k] = 1
        out[m.id] = d
    return out


def _lights(scene):
    """[{"id", "kit", "pid", "link", "item", "rig"}] -- all lights with a light pass ID."""
    kit = {}
    for rig in SC.all_rigs(scene):
        try:
            if SC.is_area_rig(rig):
                L = SC.area_light_for(scene, rig)
                if L is not None:
                    kit[L.id] = rig
        except Exception:
            continue
    out = []
    try:
        items = list(scene.items("light"))
    except Exception:
        items = []
    for it in items:
        try:
            pid = int(it.channel("oc_lightPassId").get())
        except Exception:
            continue
        rig = kit.get(it.id)
        out.append({"id": it.id, "kit": rig is not None, "pid": pid, "link": link_spec(rig) if rig else None,
                    "item": it, "rig": rig})
    return out


def linked_light_ids(scene):
    """Idents of the kit lamps with a link (for studio_lightpass: their IDs stay fixed)."""
    return {L["id"] for L in _lights(scene) if L["kit"] and L["link"]}


def describe(scene):
    """{light name: {"reaches": [mesh names], "link": spec, "pid": k}}."""
    meshes = product_meshes(scene)
    masks = _masks(meshes)
    names = {m.id: m.name for m in meshes}
    lights = _lights(scene)
    reach = LK.reaches(lights, [m.id for m in meshes], masks)
    out = {}
    for L in lights:
        nm = (L["rig"] or L["item"]).name
        out[nm] = {"reaches": [names[i] for i in reach[L["id"]]], "pid": L["pid"],
                   "link": L["link"], "kit": L["kit"]}
    return out


# ---------------------------------------------------------------- Writing
def _set(item, chan, value):
    lx.eval("!!item.channel %s %d item:%s" % (chan, int(value), item.id))


def apply(scene):
    """Compute and apply the plan. Returns the result of qkCore.linking.plan."""
    meshes = product_meshes(scene)
    masks = _masks(meshes)
    lights = _lights(scene)
    try:
        prev = [int(x) for x in (SC.read_tag(scene.renderItem, TAG_LINKIDS) or "").split(",") if x]
    except Exception:
        prev = []
    res = LK.plan(lights, [m.id for m in meshes], masks, prev)
    by_id = {L["id"]: L for L in lights}
    for lid, k in res["pids"].items():
        L = by_id[lid]
        _set(L["item"], "oc_lightPassId", k)
    mitems = {m.id: m for m in meshes}
    for mid, ch in res["masks"].items():
        for k, v in ch.items():
            _set(mitems[mid], LK.mask_chan(k), v)
    SC.set_tag(scene.renderItem, TAG_LINKIDS, ",".join(str(k) for k in res["link_ids"]))
    for e in res["errors"]:
        SC.log("Light linking: %s" % e)
    return res


def edit(scene, rig, mode, mesh_ids=()):
    """Change and apply the link of a kit light. Returns (ok, text)."""
    if not SC.is_area_rig(rig):
        return False, "%s is an HDR light – HDR lights share the studio HDR and cannot be linked one by one" % rig.name
    spec = link_spec(rig)
    ids = [i for i in mesh_ids if i]
    if mode == "refresh":
        new = spec
    elif mode == "all":
        new = None
    elif mode in ("only", "exclude"):
        if not ids:
            return False, "no objects given – select the objects first"
        new = {"mode": mode, "meshes": ids}
    elif mode in ("add", "remove"):
        if spec is None:
            new = {"mode": "exclude", "meshes": ids} if (mode == "add" and ids) else None
        else:
            cur = list(spec.get("meshes") or [])
            cur = (cur + [i for i in ids if i not in cur]) if mode == "add" else [i for i in cur if i not in ids]
            new = dict(spec, meshes=cur) if cur else None
    else:
        return False, "unknown mode %s" % mode
    if new and new["mode"] == "only" and not new["meshes"]:
        new = None
    set_link_spec(rig, new)
    res = apply(scene)
    if res["errors"]:
        return False, "; ".join(res["errors"])
    info = describe(scene).get(rig.name, {})
    return True, "%s reaches %s" % (rig.name, ", ".join(info.get("reaches") or ["nothing"]))


def mesh_ids_from(scene, text):
    """Idents from "id,id" or names."""
    out = []
    for t in (text or "").split(","):
        t = t.strip()
        if not t:
            continue
        try:
            out.append(scene.item(t).id)
        except Exception:
            SC.log("Light linking: no item %s" % t)
    return out


def selected_meshes(scene):
    keep = {m.id for m in product_meshes(scene)}
    try:
        return [it.id for it in scene.selected if it.id in keep]
    except Exception:
        return []


# ---------------------------------------------------------------- Command
class CmdLightLink(lxu.command.BasicCommand):
    def __init__(self):
        lxu.command.BasicCommand.__init__(self)
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        self.dyna_Add("mode", lx.symbol.sTYPE_STRING)
        self.dyna_Add("meshes", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(2, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        scene = modo.Scene()
        try:
            rig = scene.item(self.dyna_String(0, ""))
        except Exception:
            SC.log("Light linking: no light %s" % self.dyna_String(0, ""))
            return
        meshes = self.dyna_String(2, "") if self.dyna_IsSet(2) else ""
        ids = mesh_ids_from(scene, meshes) if meshes else selected_meshes(scene)
        ok, txt = edit(scene, rig, self.dyna_String(1, "all"), ids)
        SC.log("Light linking: %s" % txt)


lx.bless(CmdLightLink, "studio.lightLink")
