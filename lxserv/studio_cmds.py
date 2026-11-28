#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_cmds.py
#
# Light management:
#   studio.solo [state:?]     -- toggle solo (queryable -> checkmark)
#   studio.mute [state:?]     -- toggle mute (queryable)
#   studio.allOn              -- clear all solo/mute
#   studio.soloKey            -- key S: selected lights solo, S again = previous state (0.42.1)
#   studio.deleteLight        -- delete selected lights
#                                (v0.5: including area light, light material, driver)
#   studio.duplicateLight     -- copy light
#   studio.env                -- environment (HDR)
#   studio.sync               -- transfer gate (solo/mute), rebake
#
# v0.3: all queryable commands register notifiers, otherwise Modo does NOT
# update panel/checkmarks when the selection or values change.

import json
import traceback

import lx
import modo
from lxu.command import BasicCommand

import studio_config as SC
import studio_build as B

from studio_ui import _Notifying, NOTIFIERS_SELECT, NOTIFIERS_VALUES  # noqa: F401


def selected_rigs(scene):
    rigs = []
    try:
        for it in scene.selected:
            if SC.read_tag(it, SC.TAG_ROLE) == "rig":
                rigs.append(it)
    except Exception:
        pass
    return rigs


def guarded(fn):
    def wrap(self, msg, flags):
        try:
            fn(self, msg, flags)
        except Exception as e:
            for l in traceback.format_exc().splitlines():
                SC.log("ERROR: " + l)
            SC.fail(msg, "Studio command failed", e)
    return wrap


# ---------------------------------------------------------------------------
class _CmdFlagToggle(_Notifying):
    """Base for solo/mute: queryable bool toggle on the rig channel."""
    CHANNEL = ""
    NOTIFIERS = NOTIFIERS_VALUES

    def __init__(self):
        super().__init__()
        self.dyna_Add("state", lx.symbol.sTYPE_BOOLEAN)
        self.basic_SetFlags(0, lx.symbol.fCMDARG_QUERY | lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Enable(self, msg):
        return bool(selected_rigs(modo.Scene()))

    def cmd_Query(self, index, vaQuery):
        va = lx.object.ValueArray(vaQuery)
        rigs = selected_rigs(modo.Scene())
        val = bool(SC.get_chan_soft(rigs[0], self.CHANNEL, 0)) if rigs else False
        va.AddInt(1 if val else 0)

    @guarded
    def basic_Execute(self, msg, flags):
        scene = modo.Scene()
        rigs = selected_rigs(scene)
        if not rigs:
            return  # basic_Enable prevents this in the UI
        explicit = self.dyna_IsSet(0)
        # With multiple selection: set ALL to the opposite of the first
        # (instead of flipping each one -> mixed states otherwise).
        first = bool(SC.get_chan_soft(rigs[0], self.CHANNEL, 0))
        new = bool(self.dyna_Bool(0)) if explicit else (not first)
        for rig in rigs:
            SC.set_chan_soft(rig, self.CHANNEL, 1 if new else 0)
            SC.log("%s: %s = %s" % (rig.name, self.CHANNEL, new))
        SC.sync_intensities(scene)


class CmdSolo(_CmdFlagToggle):
    CHANNEL = "slSolo"


class CmdMute(_CmdFlagToggle):
    CHANNEL = "slMute"


# ---------------------------------------------------------------------------
class CmdAllOn(BasicCommand):
    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Enable(self, msg):
        return bool(SC.all_rigs(modo.Scene()))

    @guarded
    def basic_Execute(self, msg, flags):
        scene = modo.Scene()
        for rig in SC.all_rigs(scene):
            SC.set_chan_soft(rig, 'slSolo', 0)
            SC.set_chan_soft(rig, 'slMute', 0)
        if SC.solo_key_state(scene) is not None:
            SC.clear_tag(scene.renderItem, SC.TAG_SOLOKEY)      # 0.42.1: discard the memo of key S
        SC.sync_intensities(scene)
        SC.log("Solo/Mute cleared on all lights.")


# ---------------------------------------------------------------------------
class CmdSoloKey(BasicCommand):
    """studio.soloKey -- key S (0.42.1). Selected lights solo; the
    solo/mute state of all lights before is remembered. S again on the same
    lights (or with no selection) restores it; S on other lights
    moves the solo there. One undo step per key press."""

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Enable(self, msg):
        return bool(SC.all_rigs(modo.Scene()))

    @guarded
    def basic_Execute(self, msg, flags):
        scene = modo.Scene()
        rigs = SC.all_rigs(scene)
        sel = sorted(r.id for r in selected_rigs(scene))
        mem = SC.solo_key_state(scene)
        r = scene.renderItem
        if mem is not None and (not sel or sorted(mem.get("ids") or []) == sel):
            prev = mem.get("prev") or {}
            for rig in rigs:
                s, m = (prev.get(rig.id) or [0, 0])[:2]
                SC.set_chan_soft(rig, "slSolo", 1 if s else 0)
                SC.set_chan_soft(rig, "slMute", 1 if m else 0)
            SC.clear_tag(r, SC.TAG_SOLOKEY)
            SC.log("Solo (S): previous state restored.")
        elif sel:
            if mem is None:
                mem = {"prev": {rig.id: [int(bool(SC.get_chan_soft(rig, "slSolo", 0))),
                                         int(bool(SC.get_chan_soft(rig, "slMute", 0)))] for rig in rigs}}
            mem["ids"] = sel
            for rig in rigs:
                SC.set_chan_soft(rig, "slSolo", 1 if rig.id in sel else 0)
            SC.set_tag(r, SC.TAG_SOLOKEY, json.dumps(mem))
            SC.log("Solo (S): %d light(s)." % len(sel))
        else:
            return
        SC.sync_intensities(scene)


# ---------------------------------------------------------------------------
class CmdDeleteLight(_Notifying):
    NOTIFIERS = NOTIFIERS_SELECT

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Enable(self, msg):
        return bool(selected_rigs(modo.Scene()))

    @guarded
    def basic_Execute(self, msg, flags):
        scene = modo.Scene()
        rigs = selected_rigs(scene)
        if not rigs:
            return
        B.delete(scene, rigs)                   # 0.43.2: builder -- all parts, flag cards, clips
        SC.sync_intensities(scene)
        # 0.35.4: Octane does not always notice deleted lights (LIVE:
        # they stayed in the render) -> have the scene re-read
        SC.run_soft("octane.refresh")
        SC.log("%d light(s) deleted." % len(rigs))


# ---------------------------------------------------------------------------
class CmdSync(BasicCommand):
    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    @guarded
    def basic_Execute(self, msg, flags):
        SC.sync_intensities(modo.Scene())


lx.bless(CmdSolo,        "studio.solo")
lx.bless(CmdMute,        "studio.mute")
lx.bless(CmdAllOn,       "studio.allOn")
lx.bless(CmdSoloKey,     "studio.soloKey")
lx.bless(CmdDeleteLight, "studio.deleteLight")


class CmdDuplicateLight(BasicCommand):
    """studio.duplicateLight [item] -- copy light (0.35.5); the copy
    is selected."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(0, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    @guarded
    def basic_Execute(self, msg, flags):
        scene = modo.Scene()
        if self.dyna_IsSet(0) and self.dyna_String(0).strip():
            rigs = [scene.item(self.dyna_String(0).strip())]
        else:
            rigs = selected_rigs(scene)
        if not rigs:
            return
        new = [B.duplicate(scene, r) for r in rigs]
        SC.sync_intensities(scene)
        SC.run("select.item {%s} set" % new[0].id)
        for n in new[1:]:
            SC.run_soft("select.item {%s} add" % n.id)
        SC.log("%d light(s) duplicated." % len(new))


lx.bless(CmdDuplicateLight, "studio.duplicateLight")


class CmdEnv(BasicCommand):
    """studio.env op [value] [clip] [path] -- environment (HDR) like a light
    (0.35.11): power (strength), on, off, rot (degrees), hdr (clip, empty =
    solid colour), load (file/dialog -> clip -> environment)."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("op", lx.symbol.sTYPE_STRING)
        self.dyna_Add("value", lx.symbol.sTYPE_FLOAT)
        self.basic_SetFlags(1, lx.symbol.fCMDARG_OPTIONAL)
        self.dyna_Add("clip", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(2, lx.symbol.fCMDARG_OPTIONAL)
        self.dyna_Add("path", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(3, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    @guarded
    def basic_Execute(self, msg, flags):
        import studio_envlib as EL
        scene = modo.Scene()
        op = self.dyna_String(0).strip().lower()
        v = self.dyna_Float(1) if self.dyna_IsSet(1) else 1.0
        if op == "power":
            EL.set_power(scene, v)
        elif op == "on":
            EL.set_on(scene, True)
        elif op == "off":
            EL.set_on(scene, False)
        elif op == "rot":
            EL.set_rotation(scene, v)
        elif op == "hdr":
            EL.set_hdr(scene, self.dyna_String(2).strip() if self.dyna_IsSet(2) else "")
        elif op == "load":
            EL.load_hdr(scene, self.dyna_String(3).strip() if self.dyna_IsSet(3) else "")
        else:
            raise ValueError("op: power, on, off, rot, hdr, load")


lx.bless(CmdEnv, "studio.env")
lx.bless(CmdSync,        "studio.sync")


class CmdHdrShape(BasicCommand):
    """studio.hdrShape shape:round|rect|octa [item] -- 0.46.2 (Leonard: shapes
    for HDR lights): shape of the selected HDR lights; then rebake."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("shape", lx.symbol.sTYPE_STRING)
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(1, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    @guarded
    def basic_Execute(self, msg, flags):
        scene = modo.Scene()
        shape = (self.dyna_String(0, "") or "round").strip().lower()
        if shape not in dict(SC.HDR_SHAPES):
            SC.log("HDR shape: unknown %r (round, rect, octa)" % shape)
            return
        if self.dyna_IsSet(1) and self.dyna_String(1).strip():
            rigs = [scene.item(self.dyna_String(1).strip())]
        else:
            rigs = selected_rigs(scene)
        rigs = [r for r in rigs if SC.rig_type(r) == "kugel"]
        if not rigs:
            SC.log("HDR shape: select an HDR light")
            return
        for r in rigs:
            SC.set_tag(r, SC.TAG_HDR_SHAPE, shape)
        SC.sync_intensities(scene)
        SC.log("HDR shape %s: %s" % (shape, ", ".join(r.name for r in rigs)))


lx.bless(CmdHdrShape, "studio.hdrShape")
