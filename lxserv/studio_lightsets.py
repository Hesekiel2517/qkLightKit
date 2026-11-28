#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_lightsets.py  --  0.46.0 light sets (Leonard 2026-11-05):
#   Presets: save a look as a file and load it as a new look (also in
#   another scene) -- reference "camera + product" (qkModel.lightset).
#   Versions: studio.lookVersion (studio_lookcmds / studio_looks.new_version).
#   Attach to passes: like any look via studio.lookAssign (channel qkLook).
#
#   studio.lightsetSave [look] [name]     -> <library>/<name>.qkls
#   studio.lightsetLoad name|path         -> new look with its own lights (active)
#   studio.lightsetFolder [path]          -> set library folder / print to log
#
# Library: user value qkLight.lightsetDir, otherwise ~/Documents/qkLight/Light Sets.
# Not in the preset: flag cards (meshes), light linking, the click intent.

import datetime
import json
import os

import lx
import lxu.command
import modo

import studio_config as SC
from qkModel import lightset as LS

DIR_UV = "qkLight.lightsetDir"
DEFAULT_DIR = os.path.join(os.path.expanduser("~"), "Documents", "qkLight", "Light Sets")


# ---------------------------------------------------------------- folder
def folder():
    try:
        if int(lx.eval("query scriptsysservice userValue.isDefined ? {%s}" % DIR_UV)):
            v = str(lx.eval("user.value %s ?" % DIR_UV) or "").strip()
            if v:
                return os.path.expanduser(v)
    except Exception:
        pass
    return DEFAULT_DIR


def set_folder(path):
    lx.eval("user.value %s {%s}" % (DIR_UV, path))


def presets(path=None):
    """[{"name", "path", "lights", "look", "saved"}] in the library folder, by name."""
    d = path or folder()
    out = []
    if not os.path.isdir(d):
        return out
    for fn in sorted(os.listdir(d), key=lambda s: s.lower()):
        if not fn.lower().endswith(LS.EXT):
            continue
        p = os.path.join(d, fn)
        try:
            doc = LS.read_preset(open(p, encoding="utf-8").read())
        except Exception as e:
            SC.log("Light set %s: %s" % (fn, e))
            continue
        out.append({"name": doc.get("name") or fn[:-len(LS.EXT)], "path": p,
                    "lights": len(doc["lights"]), "look": doc.get("look", ""), "saved": doc.get("saved", "")})
    return out


def find_preset(ident):
    if not ident:
        return None
    p = os.path.expanduser(ident)
    if os.path.isfile(p):
        return p
    for e in presets():
        if e["name"] == ident or os.path.basename(e["path"]) in (ident, ident + LS.EXT):
            return e["path"]
    return None


# ---------------------------------------------------------------- reference
def scene_frame(scene):
    """Product center, product size, view direction of the render camera."""
    from qkModel import bounds as BB
    try:
        boxes = SC.product_world_boxes(scene)
    except Exception:
        boxes = []
    C = BB.product_centre(boxes)
    size = BB.product_size(boxes)
    cam = SC.render_camera(scene)
    eye, back = None, None
    if cam is not None:
        try:
            p, _x, _y, z = SC.world_frame(cam)
            eye, back = p, z
        except Exception:
            eye = SC.camera_eye(scene, cam)
    return LS.frame(C, size, eye, back)


# ---------------------------------------------------------------- save / load
def save(scene, look_ident=None, name=None, path=None):
    import studio_build as B
    import studio_looks as LK
    studio = LK.read_studio(scene)
    lk = LK.find_look(studio, look_ident)
    if lk is None:
        raise LookupError("No look %r." % (look_ident,))
    rigs = [r for r in SC.all_rigs(scene) if SC.in_look(r, lk.id)]
    if not rigs:
        raise ValueError("Look '%s' has no lights." % lk.name)
    caps = [B.capture(scene, r) for r in rigs]
    nm = (name or "").strip() or lk.name
    try:
        import qkCore
        kit = qkCore.__version__
    except Exception:
        kit = ""
    doc = LS.preset_doc(nm, lk.name, scene_frame(scene), caps,
                        saved=datetime.datetime.now().isoformat(timespec="seconds"), kit=kit)
    if path is None:
        d = folder()
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, LS.safe_name(nm) + LS.EXT)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=1, sort_keys=True)
    return path, len(caps)


def load(scene, ident, name=None):
    """Load a preset as a new look (active). Returns (look id, [new rigs], mapping)."""
    import studio_build as B
    import studio_looks as LK
    path = find_preset(ident)
    if path is None:
        raise LookupError("No light set %r in %s." % (ident, folder()))
    doc = LS.read_preset(open(path, encoding="utf-8").read())
    M = LS.mapping(doc.get("frame") or {"C": [0, 0, 0]}, scene_frame(scene))
    studio = LK.read_studio(scene)
    LK.materialize_all(scene, studio)
    new_id = studio.add_look(LK.unique_name(studio, (name or "").strip() or doc.get("name") or "Light Set"))
    LK.write_studio(scene, studio)
    LK.set_active(scene, new_id)
    has_studio = SC.find_by_role(scene, "canvas") is not None
    made, skipped = [], 0
    for cap in doc["lights"]:
        if cap.get("type") == "kugel" and not has_studio:
            skipped += 1                       # HDR light needs the studio sphere
            continue
        m = LS.map_capture(cap, M, preset=True)
        nm = m.get("name") or None
        if nm:
            try:
                scene.item(nm)
                nm = None                       # assign name -> kit number
            except Exception:
                pass
        r = B.restore(scene, m, name=nm)
        LK.set_looks_of(r, [new_id])
        made.append(r)
    if skipped:
        SC.log("Light set: %d HDR light(s) left out -- the scene has no studio (Setup Studio first)." % skipped)
    return new_id, made, M


# ---------------------------------------------------------------- commands
def _refresh(scene):
    try:
        SC.sync_intensities(scene)                 # Gates, driver links, bake (like studio_lookcmds)
    except Exception as e:
        SC.log("Light set: sync %s" % e)


class CmdLightsetSave(lxu.command.BasicCommand):
    def __init__(self):
        lxu.command.BasicCommand.__init__(self)
        self.dyna_Add("look", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(0, lx.symbol.fCMDARG_OPTIONAL)
        self.dyna_Add("name", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(1, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_UI           # only writes a file

    def basic_Execute(self, msg, flags):
        try:
            path, n = save(modo.Scene(), self.dyna_String(0, "") if self.dyna_IsSet(0) else None,
                           self.dyna_String(1, "") if self.dyna_IsSet(1) else None)
            SC.log("Light set saved: %s (%d light(s))" % (path, n))
        except Exception as e:
            SC.log("Light set not saved: %s" % e)
            SC.fail(msg, "Light set not saved", e)


class CmdLightsetLoad(lxu.command.BasicCommand):
    def __init__(self):
        lxu.command.BasicCommand.__init__(self)
        self.dyna_Add("name", lx.symbol.sTYPE_STRING)
        self.dyna_Add("look", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(1, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        scene = modo.Scene()
        try:
            sel = [it.id for it in scene.selected]
            new, made, M = load(scene, self.dyna_String(0, ""),
                                self.dyna_String(1, "") if self.dyna_IsSet(1) else None)
            _refresh(scene)
            SC.run_soft("!select.drop item")
            for i in sel:
                SC.run_soft("!select.item {%s} add" % i)
            SC.log("Light set loaded as look %d: %d light(s), turned %.0f°, scaled %.2f"
                   % (new, len(made), M["dyaw"], M["k"]))
        except Exception as e:
            SC.log("Light set not loaded: %s" % e)
            SC.fail(msg, "Light set not loaded", e)


class CmdLightsetFolder(lxu.command.BasicCommand):
    def __init__(self):
        lxu.command.BasicCommand.__init__(self)
        self.dyna_Add("path", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(0, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_UI

    def basic_Execute(self, msg, flags):
        if self.dyna_IsSet(0) and self.dyna_String(0, "").strip():
            set_folder(self.dyna_String(0, "").strip())
        SC.log("Light sets: %s -- %s" % (folder(), ", ".join(e["name"] for e in presets()) or "none yet"))


lx.bless(CmdLightsetSave, "studio.lightsetSave")
lx.bless(CmdLightsetLoad, "studio.lightsetLoad")
lx.bless(CmdLightsetFolder, "studio.lightsetFolder")
