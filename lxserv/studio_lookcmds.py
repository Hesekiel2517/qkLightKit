#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_lookcmds.py
#
# 0.43.6 Looks as commands (for hand and AI, Plan 4.7, AI concept 3.4):
#   studio.look [look]                  query / set the active look (popup)
#   studio.lookNew name:                new, empty look (becomes active)
#   studio.lookDuplicate [from] [name]  copy of a look (becomes active)
#   studio.lookRename [look] name:
#   studio.lookRemove [look]
#   studio.lookMember [item] [look] [state]   light in the look on/off (query)
#   studio.lookAssign [look] [pass]     store the look in the active pass or in pass: (motif)
#   studio.lookInfo                     looks and lights as JSON into the Event Log
# look = id or name; if omitted, the active look.

import json
import traceback

import lx
import lxu.command
import modo
from lxu.command import BasicCommand

import studio_config as SC
import studio_looks as LK
from studio_ui import _Notifying, NOTIFIERS_VALUES


def _guard(name, fn, msg):
    try:
        fn()
    except Exception as e:
        for l in traceback.format_exc().splitlines():
            SC.log("ERROR: " + l)
        SC.fail(msg, "%s failed" % name, e)


def _refresh(scene):
    """Update the gate, driver links (look input) and bake."""
    SC.sync_intensities(scene)


def _keep_sel(scene, fn):
    sel = [it.id for it in scene.selected]
    try:
        return fn()
    finally:
        SC.run_soft("!select.drop item")
        for i in sel:
            try:
                scene.item(i)
                SC.run_soft("!select.item {%s} add" % i)
            except Exception:
                pass


class LookHints(lxu.command.BasicHints):
    """Popup with the scene's looks (internal: id, shown: name)."""

    def __init__(self):
        lxu.command.BasicHints.__init__(self)
        try:
            self._looks = [(str(lk.id), lk.name) for lk in LK.read_studio(modo.Scene()).looks]
        except Exception:
            self._looks = [("0", "Main")]

    def uiv_Flags(self):
        return lx.symbol.fVALHINT_POPUPS

    def uiv_PopCount(self):
        return len(self._looks)

    def uiv_PopUserName(self, index):
        return self._looks[index][1]

    def uiv_PopInternalName(self, index):
        return self._looks[index][0]


def _arg(cmd, i):
    return cmd.dyna_String(i) if cmd.dyna_IsSet(i) else None


# ---------------------------------------------------------------------------
class CmdLook(_Notifying):
    NOTIFIERS = NOTIFIERS_VALUES

    def __init__(self):
        super().__init__()
        self.dyna_Add("look", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(0, lx.symbol.fCMDARG_QUERY)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def arg_UIValueHints(self, index):
        return LookHints()

    def cmd_Query(self, index, vaQuery):
        try:
            v = str(LK.read_studio(modo.Scene()).active_look)
        except Exception:
            v = "0"
        lx.object.ValueArray(vaQuery).AddString(v)

    def basic_Execute(self, msg, flags):
        def run():
            scene = modo.Scene()
            studio = LK.read_studio(scene)
            lk = LK.find_look(studio, _arg(self, 0))
            if lk is None:
                raise LookupError("No look %r." % _arg(self, 0))
            LK.set_active(scene, lk.id)
            _rpg, p = LK.active_pass(scene)
            SC.log("Look '%s' active%s" % (lk.name, (" (pass %s)" % p.name) if p is not None else ""))
            _refresh(scene)
        _guard("studio.look", run, msg)


class CmdLookNew(BasicCommand):
    def __init__(self):
        super().__init__()
        self.dyna_Add("name", lx.symbol.sTYPE_STRING)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            scene = modo.Scene()
            new = _keep_sel(scene, lambda: LK.new_look(scene, _arg(self, 0) or "Look"))
            SC.log("New look %d '%s' (empty, active)"
                   % (new, LK.read_studio(scene).look(new).name))
            _refresh(scene)
        _guard("studio.lookNew", run, msg)


class CmdLookDuplicate(BasicCommand):
    def __init__(self):
        super().__init__()
        self.dyna_Add("from", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(0, lx.symbol.fCMDARG_OPTIONAL)
        self.dyna_Add("name", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(1, lx.symbol.fCMDARG_OPTIONAL)

    def arg_UIValueHints(self, index):
        if index == 0:
            return LookHints()
        lx.notimpl()

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            scene = modo.Scene()
            studio = LK.read_studio(scene)
            src = LK.find_look(studio, _arg(self, 0))
            if src is None:
                raise LookupError("No look %r." % _arg(self, 0))
            new = _keep_sel(scene, lambda: LK.new_look(scene, _arg(self, 1), copy_from=src.id))
            SC.log("Look '%s' duplicated -> %d '%s' (active)"
                   % (src.name, new, LK.read_studio(scene).look(new).name))
            _refresh(scene)
        _guard("studio.lookDuplicate", run, msg)


class CmdLookVersion(BasicCommand):
    """studio.lookVersion [from] [name] -- 0.46.0: new version of a look with
    its own copies of its lights (one undo step); the new version becomes active."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("from", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(0, lx.symbol.fCMDARG_OPTIONAL)
        self.dyna_Add("name", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(1, lx.symbol.fCMDARG_OPTIONAL)

    def arg_UIValueHints(self, index):
        if index == 0:
            return LookHints()
        lx.notimpl()

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            scene = modo.Scene()
            new, pairs = _keep_sel(scene, lambda: LK.new_version(scene, _arg(self, 0), _arg(self, 1)))
            try:
                if any(SC.read_tag(r, "SLKM") for r, _n in pairs):
                    import studio_linking as LKS          # copies with Light Linking: re-plan IDs
                    LKS.apply(scene)
            except Exception as e:
                SC.log("Look version: light linking %s" % e)
            SC.sync_intensities(scene)
            SC.log("Look version %d '%s': %d light(s) copied (active)"
                   % (new, LK.read_studio(scene).look(new).name, len(pairs)))
            _refresh(scene)
        _guard("studio.lookVersion", run, msg)


class CmdLookRename(BasicCommand):
    def __init__(self):
        super().__init__()
        self.dyna_Add("look", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(0, lx.symbol.fCMDARG_OPTIONAL)
        self.dyna_Add("name", lx.symbol.sTYPE_STRING)

    def arg_UIValueHints(self, index):
        if index == 0:
            return LookHints()
        lx.notimpl()

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            scene = modo.Scene()
            LK.rename_look(scene, _arg(self, 0), _arg(self, 1))
        _guard("studio.lookRename", run, msg)


class CmdLookRemove(BasicCommand):
    def __init__(self):
        super().__init__()
        self.dyna_Add("look", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(0, lx.symbol.fCMDARG_OPTIONAL)

    def arg_UIValueHints(self, index):
        return LookHints()

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            scene = modo.Scene()
            orphans = LK.remove_look(scene, _arg(self, 0))
            if orphans:
                SC.log("In no look now (they stay, but are off): %s" % ", ".join(orphans))
            _refresh(scene)
        _guard("studio.lookRemove", run, msg)


class CmdLookMember(_Notifying):
    """Selected lights (or item) in the look on/off; query = first light."""
    NOTIFIERS = NOTIFIERS_VALUES

    def __init__(self):
        super().__init__()
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(0, lx.symbol.fCMDARG_OPTIONAL)
        self.dyna_Add("look", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(1, lx.symbol.fCMDARG_OPTIONAL)
        self.dyna_Add("state", lx.symbol.sTYPE_BOOLEAN)
        self.basic_SetFlags(2, lx.symbol.fCMDARG_QUERY | lx.symbol.fCMDARG_OPTIONAL)

    def arg_UIValueHints(self, index):
        if index == 1:
            return LookHints()
        lx.notimpl()

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def _rigs(self, scene):
        ident = _arg(self, 0)
        if ident:
            try:
                it = scene.item(ident)
            except Exception:
                return []
            return [it] if SC.read_tag(it, SC.TAG_ROLE) == "rig" else []
        return SC.rigs_from_selection(scene)

    def basic_Enable(self, msg):
        return bool(self._rigs(modo.Scene()))

    def cmd_Query(self, index, vaQuery):
        scene = modo.Scene()
        rigs = self._rigs(scene)
        on = False
        if rigs:
            lk = LK.find_look(LK.read_studio(scene), _arg(self, 1))
            on = lk is not None and SC.in_look(rigs[0], lk.id)
        lx.object.ValueArray(vaQuery).AddInt(1 if on else 0)

    def basic_Execute(self, msg, flags):
        def run():
            scene = modo.Scene()
            rigs = self._rigs(scene)
            if not rigs:
                raise LookupError("No qkLight light selected.")
            studio = LK.read_studio(scene)
            lk = LK.find_look(studio, _arg(self, 1))
            if lk is None:
                raise LookupError("No look %r." % _arg(self, 1))
            state = bool(self.dyna_Bool(2)) if self.dyna_IsSet(2) else not SC.in_look(rigs[0], lk.id)
            for r in rigs:
                LK.set_member(scene, r, lk.id, state)
            _refresh(scene)
        _guard("studio.lookMember", run, msg)


ASSIGN_PASS_ARG = True        # 0.44.4: studio.lookAssign knows pass: (Light Mixer queries this)


class CmdLookAssign(BasicCommand):
    """Store the look in a pass: in the active one or (0.44.4) in pass:, without
    switching it on."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("look", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(0, lx.symbol.fCMDARG_OPTIONAL)
        self.dyna_Add("pass", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(1, lx.symbol.fCMDARG_OPTIONAL)

    def arg_UIValueHints(self, index):
        if index == 0:
            return LookHints()
        lx.notimpl()

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Enable(self, msg):
        scene = modo.Scene()
        return LK.active_pass(scene)[1] is not None or any(
            len(list(g.passes)) for g in LK.pass_groups(scene))

    def basic_Execute(self, msg, flags):
        def run():
            scene = modo.Scene()
            name = LK.assign_to_pass(scene, _arg(self, 0), _arg(self, 1))
            lk = LK.find_look(LK.read_studio(scene), _arg(self, 0))
            SC.log("Look '%s' stored in pass '%s'" % (lk.name if lk else "?", name))
            _refresh(scene)
        _guard("studio.lookAssign", run, msg)


class CmdLookInfo(BasicCommand):
    def cmd_Flags(self):
        return lx.symbol.fCMD_UI

    def basic_Execute(self, msg, flags):
        def run():
            SC.log("Looks: " + json.dumps(LK.describe(modo.Scene()), ensure_ascii=False))
        _guard("studio.lookInfo", run, msg)


for _cls, _name in ((CmdLook, "studio.look"), (CmdLookNew, "studio.lookNew"),
                    (CmdLookDuplicate, "studio.lookDuplicate"), (CmdLookVersion, "studio.lookVersion"),
                    (CmdLookRename, "studio.lookRename"),
                    (CmdLookRemove, "studio.lookRemove"), (CmdLookMember, "studio.lookMember"),
                    (CmdLookAssign, "studio.lookAssign"), (CmdLookInfo, "studio.lookInfo")):
    lx.bless(_cls, _name)
