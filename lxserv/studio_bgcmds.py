#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_bgcmds.py -- "studio.background mode:aus|plane [distance]" (0.14)

import traceback

import lx
import lxu.command
import modo
from lxu.command import BasicCommand

import studio_config as SC
import studio_bglib as BG
from studio_ui import _Notifying, NOTIFIERS_VALUES

MODES = ("aus", "plane")
LABELS = ("Off (Studio)", "Backdrop Plane (follows the camera)")


class ModeHints(lxu.command.BasicHints):
    def uiv_Flags(self):
        return lx.symbol.fVALHINT_POPUPS

    def uiv_PopCount(self):
        return len(MODES)

    def uiv_PopUserName(self, index):
        return LABELS[index]

    def uiv_PopInternalName(self, index):
        return MODES[index]


class CmdBackground(_Notifying):
    NOTIFIERS = NOTIFIERS_VALUES

    def __init__(self):
        super().__init__()
        self.dyna_Add("mode", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(0, lx.symbol.fCMDARG_QUERY)
        self.dyna_Add("distance", lx.symbol.sTYPE_FLOAT)
        self.basic_SetFlags(1, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def arg_UIValueHints(self, index):
        if index == 0:
            return ModeHints()
        lx.notimpl()

    def basic_Enable(self, msg):
        return SC.find_by_role(modo.Scene(), "canvas") is not None

    def cmd_Query(self, index, vaQuery):
        lx.object.ValueArray(vaQuery).AddString(BG.mode(modo.Scene()))

    def basic_Execute(self, msg, flags):
        try:
            scene = modo.Scene()
            m = (self.dyna_String(0) if self.dyna_IsSet(0) else "").strip().lower()
            if m not in MODES:
                raise ValueError("Allowed: %s" % ", ".join(MODES))
            sel = [it.id for it in scene.selected]
            if m == "plane":
                BG.build(scene, self.dyna_Float(1) if self.dyna_IsSet(1) else None)
                try:
                    import studio_pinwatch
                    studio_pinwatch.ensure_running()
                    studio_pinwatch.rescan_now()
                except Exception:
                    pass
            else:
                BG.hide(scene)
            SC.run_soft("!select.drop item")
            for i in sel:
                SC.run_soft("!select.item {%s} add" % i)
            SC.log("Backdrop: %s" % m)
        except Exception as e:
            for l in traceback.format_exc().splitlines():
                SC.log("ERROR: " + l)
            SC.fail(msg, "studio.background failed", e)


def _rebake(scene, live):
    if BG.active(scene):
        BG.bake_view(scene, BG.LIVE_WIDTH if live else None)


class CmdBgSpotEdit(BasicCommand):
    """studio.bgSpotEdit index [x y size soft tilt dir gain r g b] [live] (0.16)"""
    KEYS = SC.SPOT_KEYS

    def __init__(self):
        super().__init__()
        self.dyna_Add("index", lx.symbol.sTYPE_INTEGER)
        for i, k in enumerate(self.KEYS):
            self.dyna_Add(k, lx.symbol.sTYPE_FLOAT)
            self.basic_SetFlags(1 + i, lx.symbol.fCMDARG_OPTIONAL)
        self.dyna_Add("live", lx.symbol.sTYPE_BOOLEAN)
        self.basic_SetFlags(1 + len(self.KEYS), lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        try:
            scene = modo.Scene()
            vals = {k: self.dyna_Float(1 + i) for i, k in enumerate(self.KEYS)
                    if self.dyna_IsSet(1 + i)}
            BG.bg_spot_edit(scene, self.dyna_Int(0), vals)
            n = 1 + len(self.KEYS)
            _rebake(scene, bool(self.dyna_Bool(n)) if self.dyna_IsSet(n) else False)
        except Exception as e:
            SC.fail(msg, "studio.bgSpotEdit failed", e)


class CmdBgSpotAdd(BasicCommand):
    """studio.bgSpotAdd [x] [y] -- light spot on the background (0.16)"""
    def __init__(self):
        super().__init__()
        self.dyna_Add("x", lx.symbol.sTYPE_FLOAT)
        self.basic_SetFlags(0, lx.symbol.fCMDARG_OPTIONAL)
        self.dyna_Add("y", lx.symbol.sTYPE_FLOAT)
        self.basic_SetFlags(1, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        try:
            scene = modo.Scene()
            BG.bg_spot_add(scene, self.dyna_Float(0) if self.dyna_IsSet(0) else 0.0,
                           self.dyna_Float(1) if self.dyna_IsSet(1) else 0.0)
            _rebake(scene, False)
        except Exception as e:
            SC.fail(msg, "studio.bgSpotAdd failed", e)


class CmdBgSpotRemove(BasicCommand):
    def __init__(self):
        super().__init__()
        self.dyna_Add("index", lx.symbol.sTYPE_INTEGER)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        try:
            scene = modo.Scene()
            BG.bg_spot_remove(scene, self.dyna_Int(0))
            _rebake(scene, False)
        except Exception as e:
            SC.fail(msg, "studio.bgSpotRemove failed", e)


class CmdBgVisibility(BasicCommand):
    """studio.bgVisibility [specular] [light] -- background also visible in
    reflections / as light for the product (like an Octane
    emitter, 0.40.3). Without arguments: change nothing."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("specular", lx.symbol.sTYPE_BOOLEAN)
        self.basic_SetFlags(0, lx.symbol.fCMDARG_OPTIONAL)
        self.dyna_Add("light", lx.symbol.sTYPE_BOOLEAN)
        self.basic_SetFlags(1, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        try:
            scene = modo.Scene()
            s0, l0 = BG.visibility(scene)
            s = bool(self.dyna_Bool(0)) if self.dyna_IsSet(0) else s0
            l = bool(self.dyna_Bool(1)) if self.dyna_IsSet(1) else l0
            d = BG.set_visibility(scene, s, l)
            SC.log("Backdrop: reflection %s, light %s, distance %s"
                   % ("on" if s else "off", "on" if l else "off", "%.2f" % d if d else "-"))
        except Exception as e:
            SC.fail(msg, "studio.bgVisibility failed", e)


lx.bless(CmdBackground, "studio.background")
lx.bless(CmdBgVisibility, "studio.bgVisibility")
for _cls, _name in ((CmdBgSpotEdit, "studio.bgSpotEdit"), (CmdBgSpotAdd, "studio.bgSpotAdd"),
                    (CmdBgSpotRemove, "studio.bgSpotRemove")):
    lx.bless(_cls, _name)
