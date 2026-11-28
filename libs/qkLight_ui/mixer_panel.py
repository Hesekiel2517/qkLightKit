# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Mixer as a custom view (0.35.11): the list on top, below it collapsible
sections for the selected light's settings and the environment (HDR).
"""

from PySide6 import QtCore, QtWidgets

from . import mixer as MX
from .env_panel import EnvPanel
from .light_panel import LightPanel
from .studio_window import ORG, APP, STYLE, Section

POLL_MS = 500


class MixerPanel(QtWidgets.QWidget):

    def __init__(self, io, parent=None):
        QtWidgets.QWidget.__init__(self, parent)
        self.io = io
        self.settings = QtCore.QSettings(ORG, APP)
        self.setStyleSheet(STYLE)
        self.mixer = MX.MixerWidget(io, self)
        self.mixer.timer.stop()          # 0.35.14: one shared tick for list + panels
        self.light_panel = LightPanel(io)
        self.env = EnvPanel(io)
        self.sec_light = Section("mix_licht", "Light Settings", self.light_panel, self.settings)
        self.sec_env = Section("mix_env", "Environment (HDR)", self.env, self.settings)
        self.empty = QtWidgets.QLabel("  No light selected.", self)
        self.empty.setObjectName("qkEmpty")
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.mixer, 1)
        lay.addWidget(self.sec_light)
        lay.addWidget(self.empty)
        lay.addWidget(self.sec_env)
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self._poll)              # 0.45.4: only on change
        self.timer.start(POLL_MS)
        self.refresh()

    def shutdown(self):
        try:
            self.timer.stop()
        except Exception:
            pass
        self.mixer.shutdown()

    def _poll(self):
        """0.45.4: tick -- read the scene only when Modo has reported a change
        (qkLight_lx.events; without a listener every time, as before),
        but at least every 2 s anyway."""
        if not self.isVisible():
            return
        g = self.__dict__.get("_gate")
        if g is None:
            from qkCore.gate import Gate
            g = self._gate = Gate(getattr(self.io, "change_token", None))
        if g.due():
            self.refresh()

    def refresh(self):
        if not self.isVisible():
            return
        self.mixer.refresh()
        try:
            snap = self.io.snapshot()
        except Exception:
            return
        sel = next((d for d in snap if d.get("selected")), None)
        if sel is None and self.light_panel.light is not None:
            sel = next((d for d in snap if d.get("id") == self.light_panel.light.get("id")), None)
        self.light_panel.set_light(sel)
        self.sec_light.setVisible(sel is not None)
        self.empty.setVisible(sel is None)
        if sel is not None:
            self.sec_light.set_title("Light Settings · %s" % sel.get("name", ""))
        self._n = getattr(self, "_n", 0) + 1
        if self.env.isVisible() and self._n % 4 == 0:      # environment rarely changes: ~2 s
            self.env.refresh()
