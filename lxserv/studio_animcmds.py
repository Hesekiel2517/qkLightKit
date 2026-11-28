#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_animcmds.py
#
# 0.47.0 Animation, stage 1 (claude/qkLight_Animation_OSL_Konzept.md):
#   studio.keyLight [item] [what]   Key the channels of the selected lights
#                                   at the current frame; what = all (default),
#                                   place, shape, level, colour (also several,
#                                   comma-separated). Free lights: also
#                                   position and rotation of the rig.
#   studio.keyLook                  Key the active look (qkLook) at the
#                                   current frame -> hard cut between looks.
# Both one undo step. Afterwards every kit write keeps the animation
# (qkLight_lx.animwrite): keyed channels get a key instead of being cleared.

import traceback

import lx
import modo
from lxu.command import BasicCommand

import studio_config as SC
from qkLight_lx import animwrite as AW


def _guard(name, fn, msg):
    try:
        fn()
    except Exception as e:
        for l in traceback.format_exc().splitlines():
            SC.log("ERROR: " + l)
        SC.fail(msg, "%s failed" % name, e)


def _frame(t):
    try:
        fps = float(modo.Scene().fps)
    except Exception:
        fps = 25.0
    return int(round(t * fps))


def key_rig(scene, rig, what="all"):
    """Keys the channels of a light; returns the number of keys."""
    n = 0
    for name in AW.key_channels(what):
        ch = rig.channel(name)
        if ch is None:
            continue
        AW.key_now(ch)
        n += 1
    groups = AW.key_channels(what)
    if SC.place_mode(rig) == "free" and "slAzimuth" in groups:
        for kind in ("translation", "rotation"):
            xf = SC._xform(rig, kind)
            for a in ("x", "y", "z"):
                c = getattr(xf, a, None)
                if c is not None:
                    AW.key_now(c)
                    n += 1
    return n


class CmdKeyLight(BasicCommand):
    """studio.keyLight [item] [what] -- key at the current frame."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(0, lx.symbol.fCMDARG_OPTIONAL)
        self.dyna_Add("what", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(1, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            scene = modo.Scene()
            what = (self.dyna_String(1, "") if self.dyna_IsSet(1) else "") or "all"
            AW.key_channels(what)                       # error on unknown group
            if self.dyna_IsSet(0) and self.dyna_String(0).strip():
                rigs = [scene.item(self.dyna_String(0).strip())]
            else:
                import studio_cmds
                rigs = studio_cmds.selected_rigs(scene)
            if not rigs:
                SC.log("Key light: select a light")
                return
            total = sum(key_rig(scene, r, what) for r in rigs)
            SC.log("Key light (%s) at frame %d: %s -- %d key(s)"
                   % (what, _frame(AW.now()), ", ".join(r.name for r in rigs), total))
        _guard("studio.keyLight", run, msg)


class CmdKeyLook(BasicCommand):
    """studio.keyLook -- key qkLook at the current frame (cut)."""
    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            scene = modo.Scene()
            st = SC.studio_item(scene)
            ch = st.channel(SC.LOOK_CHAN) if st is not None else None
            if ch is None:
                SC.log("Key look: set up a studio first")
                return
            AW.key_now(ch)
            SC.log("Key look %s at frame %d" % (ch.get(), _frame(AW.now())))
        _guard("studio.keyLook", run, msg)


for _cls, _name in ((CmdKeyLight, "studio.keyLight"), (CmdKeyLook, "studio.keyLook")):
    lx.bless(_cls, _name)
