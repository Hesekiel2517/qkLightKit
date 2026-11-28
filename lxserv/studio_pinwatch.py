#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_pinwatch.py  --  P3 (0.9) for sphere lights
#
# Area lights follow the camera live in the driver. Sphere lights live in the
# baked HDR -- it has to be recomputed when the render camera
# moves. This watcher checks the camera position every TICK_MS and then
# calls studio.pinFollow:
#   * only when no mouse button is pressed (commands in the middle of a
#     transform drag would disturb the tool)
#   * coarse right away (LIVE width), after SETTLE_S of quiet once at full resolution
# No server (no bless); studio_config.sync_intensities starts it.
# Single instance via qkCore (Modo can load lxserv modules twice).

import time

import lx
import modo

import studio_config as SC

TICK_MS = 300
SETTLE_S = 1.2
RESCAN_S = 2.0
EPS = 1.0e-4


def _key(eye):
    return None if eye is None else tuple(round(v / EPS) for v in eye)


class _Watch(object):
    def __init__(self):
        self.timer = None
        self.baked_key = None      # camera that was last baked for
        self.dirty_since = None    # coarse bake done, full bake pending
        self.last_key = None
        self.pinned = False
        self.scanned = 0.0
        self.scene_id = None

    # ------------------------------------------------------------------
    def start(self):
        if self.timer is not None:
            return True
        try:
            from PySide6 import QtCore, QtWidgets
        except Exception:
            return False
        if QtWidgets.QApplication.instance() is None:
            return False
        self.timer = QtCore.QTimer()
        self.timer.setInterval(TICK_MS)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        try:                                             # 0.50.0: stop when Modo quits
            from qkLight_lx import shutdown as SD
            SD.register("pinwatch", self.stop)
            SD.hook()
        except Exception:
            pass
        SC.log("Pin watcher running (HDR lights follow the camera).")
        return True

    def stop(self):
        t, self.timer = self.timer, None
        if t is not None:
            try:
                t.stop()
            except Exception:
                pass

    def _rescan(self, scene):
        now = time.time()
        sid = getattr(scene, "id", None) or scene.name
        if sid != self.scene_id or now - self.scanned > RESCAN_S:
            self.scene_id = sid
            self.scanned = now
            kug = [r for r in SC.kugel_rigs(scene) if SC.is_pinned(r)]
            try:
                import studio_bglib
                self.bg = studio_bglib.active(scene)
            except Exception:
                self.bg = False
            self.pinned = bool(kug or self.bg)
        return self.pinned

    def _due(self):
        """0.45.4: read camera and lights only when Modo reported a change
        (qkLight_lx.events), at the latest every RESCAN_S."""
        g = self.__dict__.get("_gate")
        if g is None:
            try:
                from qkLight_lx import events as EV
                EV.install()
                g = self._gate = EV.gate(RESCAN_S)
            except Exception:
                return True
        return g.due()

    def _scene_key(self, scene):
        k = [_key(SC.camera_eye(scene))]
        if getattr(self, "bg", False):          # 0.14: background depends on the whole camera
            try:
                import studio_bglib
                k.append(studio_bglib.camera_key(scene))
            except Exception:
                pass
        return tuple(k)

    def _buttons_down(self):
        try:
            from qkLight_lx import refire        # 0.45.8: a stuck Qt state does not count
            return refire.mouse_down()
        except Exception:
            return False

    def tick(self):
        try:
            import sys
            mot = sys.modules.get("studio_motives")
            if mot is not None and mot.busy():
                return                                   # 0.45.7: Render All Motives bakes itself
            scene = modo.Scene()
            if not self._buttons_down():
                try:                                     # 0.45.0: render settings safely restored
                    import studio_rendersafe as RS
                    RS.check(scene)
                except Exception as e:
                    SC.log("Render settings: %s" % e)
            if self.dirty_since is None and not self._due():
                return                                   # 0.45.4: nothing changed
            if not self._rescan(scene):
                self.dirty_since = None
                return
            key = self._scene_key(scene)
            moving = key != self.last_key
            self.last_key = key
            if self._buttons_down():
                return
            if key != self.baked_key:
                lx.eval("studio.pinFollow live:true")
                self.baked_key = key
                self.dirty_since = time.time()
            elif self.dirty_since is not None and not moving \
                    and time.time() - self.dirty_since > SETTLE_S:
                self.dirty_since = None
                lx.eval("studio.pinFollow")
        except Exception as e:
            SC.log("Pin watcher: %s" % e)
            self.dirty_since = None

    def note_baked(self, eye):
        try:
            self.baked_key = self._scene_key(modo.Scene())
        except Exception:
            self.baked_key = None


def _instance():
    import qkCore
    w = getattr(qkCore, "_qkl_pinwatch", None)
    if w is None:
        w = qkCore._qkl_pinwatch = _Watch()
    return w


def rescan_now():
    _instance().scanned = 0.0


def ensure_running():
    return _instance().start()


def note_baked(scene, eye):
    _instance().note_baked(eye)


# Start right when the plugin loads, if Qt is ready
try:
    ensure_running()
except Exception:
    pass
