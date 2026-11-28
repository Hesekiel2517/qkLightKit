#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_placecmds.py
#
# 0.44.0 Place & co. as commands (Plan 4.6: "Place/Reflect/Edge first as a
# command", gestures build on top). Image points u, v in 0..1 (top left).
#   studio.place method:reflect|illuminate|edge|shadow u: v: [new:] [type:] [hdr:]
#       acts on the selected light; without selection (or new:1) a new one
#   studio.mirror                  duplicate the selected light mirrored
#   studio.aimHere u: v:           selected light aims at the image point
#   studio.slide du: dv:           selected light across the view direction
#   studio.placeGradient ax: ay: bx: by: [new:] [type:]   (0.44.1.2) gradient in
#       the reflection from A to B, bright at A
# Each command is one undo step. Errors go to the Event Log ([Studio]),
# there is no dialog (gestures and AI show the reason themselves).
# 0.44.1.1: The commands only use the hits of the render view (like the
# brush) and never start a test render -- test render + new light in
# one step made Modo crash while idle (liboctane, vis_Evaluate).

import lx
import lxu.command
import modo

import studio_config as SC


def _selected_rig(scene):
    for it in scene.selected:
        if SC.read_tag(it, SC.TAG_ROLE) == "rig":
            return it
    return None


LAST = {}       # 0.44.3.2: last result per command (the render view shows res["note"])
# 0.44.3.10: studio.placeGradient knows even:. The render view checks this
# flag on the LOADED module -- before a restart it is missing, then it sends
# no even: (an unknown argument opens a modal dialog).
GRADIENT_EVEN = True


def _report(what, res):
    LAST[what] = res
    if res.get("ok"):
        SC.log("%s: %s" % (what, (res.get("light") or {}).get("name", "")))
        if res.get("note"):
            SC.log("  " + str(res["note"]))
    else:
        SC.log("%s failed: %s" % (what, res.get("reason")))
        for ln in res.get("log") or []:
            SC.log("  " + str(ln))
    return res


class CmdPlace(lxu.command.BasicCommand):
    def __init__(self):
        lxu.command.BasicCommand.__init__(self)
        self.dyna_Add("method", lx.symbol.sTYPE_STRING)
        self.dyna_Add("u", lx.symbol.sTYPE_FLOAT)
        self.dyna_Add("v", lx.symbol.sTYPE_FLOAT)
        self.dyna_Add("new", lx.symbol.sTYPE_BOOLEAN)
        self.basic_SetFlags(3, lx.symbol.fCMDARG_OPTIONAL)
        self.dyna_Add("type", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(4, lx.symbol.fCMDARG_OPTIONAL)
        self.dyna_Add("hdr", lx.symbol.sTYPE_BOOLEAN)
        self.basic_SetFlags(5, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        import studio_ai as AI
        scene = modo.Scene()
        new = self.dyna_Bool(3, False) if self.dyna_IsSet(3) else False
        rig = None if new else _selected_rig(scene)
        kind = self.dyna_String(4, "softbox") if self.dyna_IsSet(4) else "softbox"
        hdr = self.dyna_Bool(5, False) if self.dyna_IsSet(5) else False
        res = AI.place(scene, self.dyna_String(0, "reflect"), at=(self.dyna_Float(1, 0.5), self.dyna_Float(2, 0.5)),
                       light=rig.id if rig is not None else None, kind=kind, hdr=hdr, view=True)
        _report("Place %s" % self.dyna_String(0, "reflect"), res)
        if res.get("ok"):
            SC.run_soft("select.item {%s} set" % res["light"]["id"])


class CmdMirror(lxu.command.BasicCommand):
    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Enable(self, msg):
        return _selected_rig(modo.Scene()) is not None

    def basic_Execute(self, msg, flags):
        import studio_ai as AI
        scene = modo.Scene()
        rig = _selected_rig(scene)
        if rig is None:
            SC.log("Mirror: select a light first.")
            return
        res = _report("Mirror", AI.mirror(scene, rig.id))
        if res.get("ok"):
            SC.run_soft("select.item {%s} set" % res["light"]["id"])


class CmdAimHere(lxu.command.BasicCommand):
    def __init__(self):
        lxu.command.BasicCommand.__init__(self)
        self.dyna_Add("u", lx.symbol.sTYPE_FLOAT)
        self.dyna_Add("v", lx.symbol.sTYPE_FLOAT)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        import studio_ai as AI
        scene = modo.Scene()
        rig = _selected_rig(scene)
        if rig is None:
            SC.log("Aim here: select a light first.")
            return
        _report("Aim here", AI.aim_here(scene, rig.id, at=(self.dyna_Float(0, 0.5), self.dyna_Float(1, 0.5)),
                                        view=True))


class CmdSlide(lxu.command.BasicCommand):
    def __init__(self):
        lxu.command.BasicCommand.__init__(self)
        self.dyna_Add("du", lx.symbol.sTYPE_FLOAT)
        self.dyna_Add("dv", lx.symbol.sTYPE_FLOAT)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        import studio_ai as AI
        scene = modo.Scene()
        rig = _selected_rig(scene)
        if rig is None:
            SC.log("Slide: select a light first.")
            return
        _report("Slide", AI.slide(scene, rig.id, du=self.dyna_Float(0, 0.0), dv=self.dyna_Float(1, 0.0)))


class CmdPlaceGradient(lxu.command.BasicCommand):
    """0.44.1.2 studio.placeGradient ax: ay: bx: by: [new:] [type:] -- gradient
    in the reflection: the selected light (otherwise/new: a new one) reflects
    from (ax, ay) to (bx, by), bright at the start.
    0.44.3.2: [cx: cy: dx: dy:] = second line drawn across -- the
    reflection reaches across exactly to its ends (on curved surfaces a
    gradient that is too wide becomes an HDR light on the studio sphere).
    0.44.3.10: [even:true] = uniform from A to B, no gradient."""
    def __init__(self):
        lxu.command.BasicCommand.__init__(self)
        for n in ("ax", "ay", "bx", "by"):
            self.dyna_Add(n, lx.symbol.sTYPE_FLOAT)
        self.dyna_Add("new", lx.symbol.sTYPE_BOOLEAN)
        self.basic_SetFlags(4, lx.symbol.fCMDARG_OPTIONAL)
        self.dyna_Add("type", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(5, lx.symbol.fCMDARG_OPTIONAL)
        for k, n in enumerate(("cx", "cy", "dx", "dy")):
            self.dyna_Add(n, lx.symbol.sTYPE_FLOAT)
            self.basic_SetFlags(6 + k, lx.symbol.fCMDARG_OPTIONAL)
        self.dyna_Add("even", lx.symbol.sTYPE_BOOLEAN)           # 0.44.3.10
        self.basic_SetFlags(10, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        import studio_ai as AI
        scene = modo.Scene()
        new = self.dyna_Bool(4, False) if self.dyna_IsSet(4) else False
        rig = None if new else _selected_rig(scene)
        kind = self.dyna_String(5, "softbox") if self.dyna_IsSet(5) else "softbox"
        across = None
        if all(self.dyna_IsSet(6 + k) for k in range(4)):
            across = ((self.dyna_Float(6, 0.5), self.dyna_Float(7, 0.5)),
                      (self.dyna_Float(8, 0.5), self.dyna_Float(9, 0.5)))
        res = AI.place_gradient(scene, frm=(self.dyna_Float(0, 0.5), self.dyna_Float(1, 0.5)),
                                to=(self.dyna_Float(2, 0.5), self.dyna_Float(3, 0.5)),
                                light=rig.id if rig is not None else None, kind=kind, view=True,
                                across=across,
                                even=bool(self.dyna_Bool(10, False)) if self.dyna_IsSet(10) else False)
        _report("Gradient", res)
        if res.get("ok"):
            SC.run_soft("select.item {%s} set" % res["light"]["id"])


for _cls, _name in ((CmdPlace, "studio.place"), (CmdMirror, "studio.mirror"),
                    (CmdAimHere, "studio.aimHere"), (CmdSlide, "studio.slide"),
                    (CmdPlaceGradient, "studio.placeGradient")):
    lx.bless(_cls, _name)
