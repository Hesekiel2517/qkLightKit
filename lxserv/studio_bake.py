#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_bake.py
#
# "studio.bake [width:1024]"  --  bake path (v0.3, platform independent)
#
# Reads the rig channels of all studio lights, computes them with numpy into a
# lat-long HDR (studio_bakecore) and attaches it to the canvas emission
# (studio_bakescene). No running Octane renderer needed.
# The chosen width is stored on the clip; auto-bakes (solo/mute/
# new light) reuse it.

import traceback

import lx
import modo
from lxu.command import BasicCommand

import studio_config as SC
import studio_bakescene as BS

SERVER_NAME = "studio.bake"


class CmdBake(BasicCommand):
    def __init__(self):
        super().__init__()
        self.dyna_Add("width", lx.symbol.sTYPE_INTEGER)
        self.basic_SetFlags(0, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Enable(self, msg):
        return bool(SC.all_rigs(modo.Scene()))

    def basic_Execute(self, msg, flags):
        width = self.dyna_Int(0) if self.dyna_IsSet(0) else None
        try:
            BS.bake_scene(modo.Scene(), width)
        except Exception as e:
            for l in traceback.format_exc().splitlines():
                SC.log("ERROR: " + l)
            SC.fail(msg, "Bake failed", e)


lx.bless(CmdBake, SERVER_NAME)
