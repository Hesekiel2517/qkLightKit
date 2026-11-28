#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_plancmds.py
#
# 0.44.4 Plan View: one command for every drag in the top view.
#   studio.planMove item: what:light|pivot|height x: y: z: [live:]
#       light  = the lamp to the world point (Orbit/Target keep aiming at
#                their pivot, Free keeps its orientation, HDR lights
#                turn around the sphere centre and keep their height)
#       pivot  = pivot or target to the world point, the lamp stays put
#       height = like light; for HDR lights also the height from the point
# One undo step; during a drag in the refire block each call replaces
# the previous one (same command name). No dialog: the reason is in the event
# log and in LAST (the top view shows it).

import traceback

import lx
import lxu.command
import modo

import studio_config as SC

LAST = {}


class CmdPlanMove(lxu.command.BasicCommand):
    def __init__(self):
        lxu.command.BasicCommand.__init__(self)
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        self.dyna_Add("what", lx.symbol.sTYPE_STRING)
        self.dyna_Add("x", lx.symbol.sTYPE_FLOAT)
        self.dyna_Add("y", lx.symbol.sTYPE_FLOAT)
        self.dyna_Add("z", lx.symbol.sTYPE_FLOAT)
        self.dyna_Add("live", lx.symbol.sTYPE_BOOLEAN)
        self.basic_SetFlags(5, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        import studio_plan as SP
        try:
            scene = modo.Scene()
            ident = self.dyna_String(0)
            if not ident:
                raise LookupError("item: give the light's id.")
            try:
                rig = scene.item(ident)
            except Exception:
                rig = None
            if rig is None or SC.read_tag(rig, SC.TAG_ROLE) != "rig":
                raise LookupError("No qkLight light with ID '%s'" % ident)
            P = (self.dyna_Float(2), self.dyna_Float(3), self.dyna_Float(4))
            pos, aim = SP.move(scene, rig, self.dyna_String(1) or "light", P)
            LAST["planMove"] = {"ok": True, "pos": tuple(pos), "aim": tuple(aim)}
        except Exception as e:
            LAST["planMove"] = {"ok": False, "reason": str(e)}
            SC.log("studio.planMove failed: %s" % e)
            if not isinstance(e, (LookupError, ValueError)) and type(e).__name__ != "Refused":
                for ln in traceback.format_exc().splitlines():
                    SC.log("  " + ln)


lx.bless(CmdPlanMove, "studio.planMove")
