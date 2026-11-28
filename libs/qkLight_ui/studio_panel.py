# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Studio as its own "light" (0.15): settings to the right of the
light map when the studio chip is selected there.

    Gradient         preset of the studio gradient (cyclorama)
    Studio level     EV: light, reflections AND background of the gradient
    Backdrop         Off (studio sphere) / plane in the image
    Backdrop level   EV: only what the camera sees as background (plane)

Sliders live (refire block, one undo step per drag). No Modo import.
"""

import math

from PySide6 import QtCore, QtWidgets

EV_MIN, EV_MAX = -6.0, 4.0
STEPS = 10                           # slider in 1/10 EV


def gain_to_ev(g):
    return math.log2(g) if g > 1e-6 else EV_MIN


def ev_to_gain(ev):
    return 0.0 if ev <= EV_MIN + 1e-9 else 2.0 ** ev


class _EVSlider(QtWidgets.QWidget):
    def __init__(self, label, send, io, parent=None):
        QtWidgets.QWidget.__init__(self, parent)
        self.send, self.io = send, io
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.label = QtWidgets.QLabel(label, self)
        self.label.setMinimumWidth(110)
        self.slider = QtWidgets.QSlider(QtCore.Qt.Horizontal, self)
        self.slider.setRange(int(EV_MIN * STEPS), int(EV_MAX * STEPS))
        self.value = QtWidgets.QLabel("", self)
        self.value.setMinimumWidth(58)
        lay.addWidget(self.label)
        lay.addWidget(self.slider, 1)
        lay.addWidget(self.value)
        self.slider.sliderPressed.connect(self._pressed)
        self.slider.sliderReleased.connect(self._released)
        self.slider.valueChanged.connect(self._changed)
        self._live = False

    def set_gain(self, g):
        if self.slider.isSliderDown():
            return
        self.slider.blockSignals(True)
        self.slider.setValue(int(round(gain_to_ev(g) * STEPS)))
        self.slider.blockSignals(False)
        self._show()

    def gain(self):
        return ev_to_gain(self.slider.value() / float(STEPS))

    def _show(self):
        ev = self.slider.value() / float(STEPS)
        self.value.setText("off" if ev <= EV_MIN + 1e-9 else "%+.1f EV" % ev)

    def _pressed(self):
        fn = getattr(self.io, "live_begin", None)
        if fn:
            try:
                fn()
                self._live = True
            except Exception:
                pass

    def _released(self):
        self._safe(self.gain(), False)
        if self._live:
            try:
                self.io.live_end()
            except Exception:
                pass
            self._live = False

    def _changed(self, *_a):
        self._show()
        if self.slider.isSliderDown():
            self._safe(self.gain(), True)
        else:
            self._safe(self.gain(), False)        # click in the groove / keyboard

    def _safe(self, g, live):
        try:
            self.send(g, live)
        except Exception as e:
            self.value.setText("Error")
            self.value.setToolTip(str(e))


class StudioPanel(QtWidgets.QWidget):

    def __init__(self, io, parent=None):
        QtWidgets.QWidget.__init__(self, parent)
        self.io = io
        self._presets = []
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        title = QtWidgets.QLabel("<b>Studio</b> · studio gradient (light, reflection) and backdrop (what the camera sees)", self)
        title.setWordWrap(True)
        lay.addWidget(title)
        form = QtWidgets.QFormLayout()
        self.preset = QtWidgets.QComboBox(self)
        self.preset.activated.connect(self._preset)
        self.preset.setToolTip("Studio gradient: lights the product and reflects in it.")
        form.addRow("Studio Gradient", self.preset)
        lay.addLayout(form)
        self.level = _EVSlider("Studio Level", lambda g, live: io.studio_level(g, live), io, self)
        self.level.setToolTip("Brightness of the studio gradient: light, reflections and backdrop.")
        lay.addWidget(self.level)
        form2 = QtWidgets.QFormLayout()
        self.mode = QtWidgets.QComboBox(self)
        self.mode.addItem("Off (Studio)", "aus")
        self.mode.addItem("Backdrop Plane", "plane")
        self.mode.activated.connect(self._mode)
        form2.addRow("Backdrop", self.mode)
        # 0.35.17: backdrop = its own world (what the camera sees as background)
        self.bg_preset = QtWidgets.QComboBox(self)
        self.bg_preset.setToolTip("Gradient only for the backdrop the camera sees "
                                  "(backdrop plane). Light and reflection come from the studio gradient.")
        self.bg_preset.activated.connect(self._bg_preset)
        form2.addRow("Backdrop Gradient", self.bg_preset)
        lay.addLayout(form2)
        self.bg = _EVSlider("Backdrop Level", lambda g, live: io.bg_level(g, live), io, self)
        self.bg.setToolTip("Only what the camera sees as backdrop (backdrop plane). "
                           "Light and reflections stay as they are.")
        lay.addWidget(self.bg)
        hint = QtWidgets.QLabel(
            "You build the backdrop in the Dome View: the dashed outline is what "
            "the camera sees. HDR lights set to "
            "“Backdrop only” appear only there and light nothing.", self)
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #9ab;")
        lay.addWidget(hint)
        self.note = QtWidgets.QLabel("", self)
        self.note.setWordWrap(True)
        self.note.setStyleSheet("color: #aaa;")
        lay.addWidget(self.note)
        lay.addStretch(1)

    def set_state(self, st):
        st = st or {}
        presets = st.get("presets") or []
        if presets != self._presets:
            self._presets = list(presets)
            self.preset.clear()
            self.bg_preset.clear()
            self.bg_preset.addItem("Same as Studio", "wie")
            for key, label in presets:
                self.preset.addItem(label, key)
                self.bg_preset.addItem(label, key)
        k = self.bg_preset.findData(st.get("bg_preset", "wie"))
        if k >= 0 and not self.bg_preset.view().isVisible():
            self.bg_preset.setCurrentIndex(k)
        i = self.preset.findData(st.get("preset", "aus"))
        if i >= 0 and not self.preset.view().isVisible():
            self.preset.setCurrentIndex(i)
        self.level.set_gain(float(st.get("gain", 1.0)))
        self.bg.set_gain(float(st.get("bg_gain", 1.0)))
        j = self.mode.findData(st.get("bg_mode", "aus"))
        if j >= 0 and not self.mode.view().isVisible():
            self.mode.setCurrentIndex(j)
        plane = st.get("bg_mode") == "plane"
        self.bg.setEnabled(plane)
        self.bg_preset.setEnabled(plane)
        self.note.setText("" if st.get("exists", True) else
                          "No studio yet -- use Set Up Studio in the popover.")
        self.setEnabled(bool(st.get("exists", True)))

    def _preset(self, *_a):
        try:
            self.io.studio_preset(self.preset.currentData())
        except Exception as e:
            self.note.setText("Error: %s" % e)

    def _bg_preset(self, *_a):
        fn = getattr(self.io, "bg_preset", None)
        if fn is None:
            return
        try:
            fn(self.bg_preset.currentData())
        except Exception as e:
            self.note.setText("Error: %s" % e)

    def _mode(self, *_a):
        try:
            self.io.bg_mode(self.mode.currentData())
        except Exception as e:
            self.note.setText("Error: %s" % e)
