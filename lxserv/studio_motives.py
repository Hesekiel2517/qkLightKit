#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_motives.py
#
# 0.44.4 "Render All Motives" (Plan 4.7): render all passes of a pass group
# one after another with Octane, file name = pass. Octane cannot do this itself
# (no batch over Modo passes). Runs in ticks of a Qt timer:
#   enable pass  ->  (0.45.7) re-bake backdrop/HDR pins for the pass  ->  wait SETTLE_S (own tick: rule "do not
#   render in the same step in which lights change")  ->
#   octane.renderAndSave (synchronous)  ->  next pass.
# Afterwards the pass that was active before is active again (or none).
# Library, not a command: reload without restarting Modo.

import os
import re
import time

import lx
import modo

import studio_config as SC
import studio_looks as LK

TICK_MS = 250
SETTLE_S = 1.5

EXT = (("png", ".png"), ("exr", ".exr"), ("tif", ".tif"), ("jp", ".jpg"), ("psd", ".psd"))

_BATCH = None


def busy():
    return _BATCH is not None and _BATCH.running


def status():
    """{"running", "done", "total", "current", "folder", "files", "errors", "note"}"""
    b = _BATCH
    if b is None:
        return {"running": False, "done": 0, "total": 0, "current": None, "folder": None,
                "files": [], "errors": [], "note": ""}
    return b.state()


def cancel():
    if _BATCH is not None:
        _BATCH.cancel = True


def extension(fmt):
    f = str(fmt or "").lower()
    for k, e in EXT:
        if f.startswith(k):
            return e
    return ".png"


def safe_name(name):
    s = re.sub(r"[^\w\-. ]+", "_", str(name or "").strip()).strip(" .")
    return s or "pass"


def default_folder(scene, group_name):
    """<Szenenordner>/qkLight_Renders/<Gruppe>_<yymmdd_HHMMSS>/; ungespeichert:
    ~/Downloads/qkLight/renders/..."""
    stamp = time.strftime("%y%m%d_%H%M%S")
    sub = "%s_%s" % (safe_name(group_name or "Motives"), stamp)
    fn = None
    try:
        fn = scene.filename
    except Exception:
        pass
    if fn:
        return os.path.join(os.path.dirname(fn), "qkLight_Renders", sub)
    return os.path.join(os.path.expanduser("~/Downloads/qkLight/renders"), sub)


def plan(scene, group=None, folder=None, only=None):
    """What would be rendered: {"group", "folder", "jobs": [(pass_id, name, path)]}."""
    m = LK.motives(scene, group)
    if not m["passes"]:
        raise RuntimeError("No render passes. Create a pass group with one pass per motif first.")
    folder = folder or default_folder(scene, m["group"])
    try:
        ext = extension(scene.renderItem.channel("oc_saveFormat").get())
    except Exception:
        ext = ".png"
    jobs, used = [], set()
    for p in m["passes"]:
        if only is not None and p["id"] not in only and p["name"] not in only:
            continue
        stem = safe_name(p["name"])
        k, base = 2, stem
        while stem.lower() in used:
            stem = "%s_%d" % (base, k)
            k += 1
        used.add(stem.lower())
        jobs.append((p["id"], p["name"], os.path.join(folder, stem + ext)))
    return {"group": m["group"], "group_id": m["group_id"], "active": m["active"],
            "folder": folder, "jobs": jobs}


class _Batch(object):

    def __init__(self, scene, pl, render=None, activate=None, clock=time.time, follow=None):
        self.scene = scene
        self.jobs = list(pl["jobs"])
        self.folder = pl["folder"]
        self.group = pl["group"]
        self.prev = pl["active"]
        self.i = 0
        self.phase = "activate"
        self.t_on = 0.0
        self.files, self.errors = [], []
        self.cancel = False
        self.running = True
        self.note = ""
        self._render = render or _render_and_save
        self._activate = activate or (lambda pid, on: LK.activate_pass(self.scene, pid, on))
        self._clock = clock
        self._follow = follow or _follow_pass
        self.timer = None

    def state(self):
        cur = self.jobs[self.i][1] if self.running and self.i < len(self.jobs) else None
        return {"running": self.running, "done": len(self.files), "total": len(self.jobs),
                "current": cur, "folder": self.folder, "files": list(self.files),
                "errors": list(self.errors), "note": self.note, "group": self.group}

    def tick(self):
        """One step. True = keep ticking."""
        if not self.running:
            return False
        if self.cancel:
            self.note = "Cancelled after %d of %d." % (len(self.files), len(self.jobs))
            return self._finish()
        if self.i >= len(self.jobs):
            self.note = "%d of %d rendered." % (len(self.files), len(self.jobs))
            return self._finish()
        pid, name, path = self.jobs[self.i]
        if self.phase == "activate":
            try:
                self._activate(pid, True)
            except Exception as e:
                self.errors.append("%s: %s" % (name, e))
                self.i += 1
                return True
            self.t_on = self._clock()
            self.phase = "wait"
            return True
        if self.phase == "wait":
            if not getattr(self, "followed", False):
                # 0.45.7: own tick after switching -- re-bake backdrop plane and
                # HDR lights for this pass's camera and look
                self.followed = True
                try:
                    self._follow()
                except Exception as e:
                    SC.log("Render all motives: %s: backdrop not updated (%s)" % (name, e))
                return True
            if self._clock() - self.t_on >= SETTLE_S:
                self.phase = "render"
                self.followed = False
            return True
        # render
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            self._render(path)
            if os.path.exists(path):
                self.files.append(path)
            else:
                self.errors.append("%s: Octane wrote no file" % name)
        except Exception as e:
            self.errors.append("%s: %s" % (name, e))
        self.i += 1
        self.phase = "activate"
        return True

    def _finish(self):
        self.running = False
        try:
            if self.prev is not None:
                self._activate(self.prev, True)
            else:
                self._activate(None, False)
        except Exception as e:
            self.errors.append("restore pass: %s" % e)
        if self.timer is not None:
            try:
                self.timer.stop()
            except Exception:
                pass
        SC.log("Render all motives: %s %s%s" % (self.note, self.folder,
                                                 (" -- " + "; ".join(self.errors)) if self.errors else ""))
        return False


def _follow_pass():
    """0.45.7 (Plan 0.45 part 5): after the pass switch re-bake the backdrop plane
    (camera, look) and pinned HDR lights at full resolution --
    the pin watcher waits during the batch."""
    scene = modo.Scene()
    try:
        import studio_bglib as BG
        need = BG.active(scene)
    except Exception:
        need = False
    if need or any(SC.is_pinned(r) for r in SC.kugel_rigs(scene)):
        lx.eval("studio.pinFollow")


def _render_and_save(path):
    lx.eval('octane.renderAndSave filename:"%s"' % path.replace('"', ""))


def _prepare(scene):
    """Reset the light passes of the exact sketch beforehand (otherwise they end up in
    every image and cost render time)."""
    try:
        import studio_lightpass as LPS
        if LPS.saved(scene):
            LPS.restore(scene)
    except Exception as e:
        SC.log("Render all motives: light passes not restored (%s)" % e)


def start(scene=None, group=None, folder=None, only=None):
    """Start the batch in the Qt timer. Returns the plan."""
    global _BATCH
    if busy():
        raise RuntimeError("Render All Motives is already running.")
    scene = scene or modo.Scene()
    pl = plan(scene, group, folder, only)
    if not pl["jobs"]:
        raise RuntimeError("No passes to render.")
    _prepare(scene)
    from PySide6 import QtCore
    b = _Batch(scene, pl)
    t = QtCore.QTimer()
    t.setInterval(TICK_MS)
    t.timeout.connect(lambda: b.tick())
    b.timer = t
    _BATCH = b
    t.start()
    SC.log("Render all motives: %d passes of '%s' -> %s" % (len(pl["jobs"]), pl["group"], pl["folder"]))
    return pl


__all__ = ["busy", "status", "cancel", "plan", "start", "default_folder", "extension", "safe_name"]
