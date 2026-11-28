#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Custom view "Light map" (opened by studio.lightMap).

Embedding pattern from qkCamera Kit (cam_shot_view.py, proven in production):
  * lxifc.CustomView; customview_Init(pane): CustomPane.GetParent ->
    lx.getQWidget, our widget goes into that parent's layout.
  * Strong references in _LIVE (otherwise the GC collects the widget).
  * An error while building shows the traceback instead of an empty panel.
  * Only blessed when Modo runs with a UI.
"""

import os
import sys
import traceback

_KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_LIBS = os.path.join(_KIT, "libs")
if _LIBS not in sys.path:
    sys.path.insert(0, _LIBS)

import lx
import lxifc

VIEW_NAME = "qkLightMap"
_LIVE = []


def _build(parent):
    from PySide6 import QtWidgets
    lay = parent.layout()
    if lay is None:
        lay = QtWidgets.QVBoxLayout(parent)
        lay.setContentsMargins(0, 0, 0, 0)
    try:
        from qkLight_ui import scrim
        from qkLight_lx import mixer_io
        w = scrim.LightMapPanel(mixer_io.ModoIO(), parent)   # 0.11: + scrim editor
    except Exception:
        txt = traceback.format_exc()
        lx.out("[Studio] Dome View could not start\n" + txt)
        w = QtWidgets.QPlainTextEdit(parent)
        w.setReadOnly(True)
        w.setPlainText("Light Studio could not start:\n\n" + txt)
    lay.addWidget(w)
    _LIVE.append(w)
    return w


class LightMapView(lxifc.CustomView):
    def customview_Init(self, pane):
        if pane is None:
            return False
        cp = lx.object.CustomPane(pane)
        if not cp.test():
            return False
        parent = lx.getQWidget(cp.GetParent())
        if parent is None:
            return False
        self._w = _build(parent)
        return True

    def customview_Cleanup(self, pane):
        w = getattr(self, "_w", None)
        if w is not None:
            try:
                w.shutdown()
            except Exception:
                pass
            if w in _LIVE:
                _LIVE.remove(w)


try:
    if not lx.service.Platform().IsHeadless():
        # 0.35.7: display name -- this lists the light editor as a "Custom View"
        # in custom layouts too
        lx.bless(LightMapView, VIEW_NAME, {lx.symbol.sSRV_USERNAME: "qkLight Studio"})
except Exception as _e:
    lx.out("[Studio] Light Studio view not registered: %s" % _e)
