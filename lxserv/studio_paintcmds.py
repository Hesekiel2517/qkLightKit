#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_paintcmds.py
#
# 0.51.0 Paint light (Bauplan Malen 6.2):
#   studio.paint pts:"u,v;u,v;..." [width:] [soft:] [ev:] [dark:] [erase:] [mode:]
#                [surface:] [obj:] [new:] [keep:]
#   0.51.9: poly:true = the points are an area (encircled), replace:true
#   = the area replaces everything painted for the light light: (else the selected
#   one) (points of an area moved)
# Image points u, v in 0..1 (top left). One stroke is one undo step.
# Without a selection (or new:true) a new light; with a selection the
# selected light grows if the stroke lies within its effect (keep:true = always
# the selected one). erase:true = eraser. Errors go to the event log
# ([Studio]), there is no dialog.

import lx
import lxu.command
import modo

import studio_config as SC

# The render view reads this marker from the LOADED module and only sends
# arguments it knows (an unknown argument opens a dialog).
PAINT_V = 2                 # 0.51.9: poly, replace
LAST = {}

ARGS = (("pts", "s"), ("width", "f"), ("soft", "f"), ("ev", "f"), ("dark", "b"), ("erase", "b"),
        ("mode", "s"), ("surface", "b"), ("obj", "b"), ("new", "b"), ("keep", "b"),
        ("poly", "b"), ("replace", "b"), ("light", "s"))


def parse_pts(text):
    """"u,v;u,v" -> [[u, v], ...] (broken pairs are skipped)."""
    out = []
    for part in str(text or "").replace(" ", "").split(";"):
        if not part:
            continue
        try:
            u, v = (float(t) for t in part.split(",")[:2])
        except ValueError:
            continue
        out.append([u, v])
    return out


def format_pts(pts):
    return ";".join("%.5f,%.5f" % (float(u), float(v)) for u, v in pts)


def _selected_rig(scene):
    for it in scene.selected:
        if SC.read_tag(it, SC.TAG_ROLE) == "rig":
            return it
    return None


def stroke_from(values):
    """dict of arguments -> stroke (qkCore.strokes) + switches new/keep."""
    from qkCore import strokes as ST
    kw = {}
    for k in ("width", "soft", "ev"):
        if values.get(k) is not None:
            kw[k] = float(values[k])
    if values.get("dark"):
        kw["sign"] = -1
    if values.get("erase"):
        kw["erase"] = True
    if values.get("mode"):
        kw["mode"] = str(values["mode"]).lower()
    mask = {}
    if values.get("surface") is not None:
        mask["surface"] = bool(values["surface"])
    if values.get("obj") is not None:
        mask["obj"] = bool(values["obj"])
    if mask:
        kw["mask"] = mask
    if values.get("poly"):
        kw["poly"] = True
    pts = ST.simplify(parse_pts(values.get("pts")))
    return ST.make(pts, **kw), bool(values.get("new")), bool(values.get("keep"))


def _flash(txt, s=3.0):
    """0.51.1: show the result in the render image (else it was only in the log --
    Leonard: "sometimes ... no light gets created")."""
    import sys
    op = sys.modules.get("studio_octpaint")
    if op is not None:
        try:
            op.flash(txt, s)
        except Exception:
            pass


def _report(res):
    LAST["paint"] = res
    if res.get("ok"):
        if res.get("note"):
            _flash(str(res["note"]), 3.0)
    else:
        _flash("No light: %s" % res.get("reason"), 4.0)
    if res.get("ok"):
        L = res.get("light") or {}
        SC.log("Paint (%s, %s): %s  [%s ms + %s ms]" % (
            (res.get("plan") or {}).get("kind"), res.get("how"), L.get("name", "–"),
            res.get("ms_solve"), res.get("ms_apply")))
        if res.get("note"):
            SC.log("  " + str(res["note"]))
    else:
        SC.log("Paint failed: %s" % res.get("reason"))
        for ln in res.get("log") or []:
            SC.log("  " + str(ln))
    return res


class CmdPaint(lxu.command.BasicCommand):
    def __init__(self):
        lxu.command.BasicCommand.__init__(self)
        T = {"s": lx.symbol.sTYPE_STRING, "f": lx.symbol.sTYPE_FLOAT, "b": lx.symbol.sTYPE_BOOLEAN}
        for i, (n, t) in enumerate(ARGS):
            self.dyna_Add(n, T[t])
            if i > 0:
                self.basic_SetFlags(i, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def _values(self):
        v = {}
        for i, (n, t) in enumerate(ARGS):
            if i > 0 and not self.dyna_IsSet(i):
                continue
            v[n] = self.dyna_String(i, "") if t == "s" else (
                self.dyna_Float(i, 0.0) if t == "f" else bool(self.dyna_Bool(i, False)))
        return v

    def basic_Execute(self, msg, flags):
        import studio_strokes as STK
        scene = modo.Scene()
        values = self._values()
        stroke, new, keep = stroke_from(values)
        if not stroke["pts"]:
            SC.log("Paint: no points.")
            return
        if values.get("light"):
            rig_id = values["light"]
        else:
            rig = None if new else _selected_rig(scene)
            rig_id = rig.id if rig is not None else None
        res = _report(STK.paint(scene, stroke, light=rig_id, new=new, keep=keep, view=True,
                                replace=bool(values.get("replace"))))
        if res.get("ok") and res.get("light"):
            SC.run_soft("select.item {%s} set" % res["light"]["id"])


lx.bless(CmdPaint, "studio.paint")
