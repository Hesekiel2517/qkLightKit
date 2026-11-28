# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Environment (HDR lighting) like a light (0.35.11): on/off, intensity
(absolute, open-ended upwards), rotation, HDR image from the Clip Browser or
loaded. No Modo import -- everything via io.env_state() / io.env(...).
"""

import math

from PySide6 import QtCore, QtWidgets

from .light_panel import ValueSlider, _parse_intensity, _parse_number


class EnvPanel(QtWidgets.QWidget):

    def __init__(self, io, parent=None):
        QtWidgets.QWidget.__init__(self, parent)
        self.io = io
        self.state = None
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(5)
        self.missing = QtWidgets.QLabel("No environment in the scene.", self)
        self.missing.setVisible(False)
        lay.addWidget(self.missing)
        self.box = QtWidgets.QWidget(self)
        bl = QtWidgets.QVBoxLayout(self.box)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(5)
        self.on = QtWidgets.QCheckBox("Environment Emits Light", self.box)
        self.on.setToolTip("Off: the environment adds no light (its intensity is remembered).")
        self.on.clicked.connect(lambda *_a: self._call("on" if self.on.isChecked() else "off"))
        bl.addWidget(self.on)
        self.power = ValueSlider(
            "Intensity", -60, 80,
            lambda v: ("%.6g (%+.1f EV)" % (v, math.log2(v))) if v > 0 else "off",
            lambda v: (math.log2(v) if v > 1e-6 else -6.0) * 10.0,
            lambda u: 2.0 ** (u / 10.0),
            lambda v, live: self._call("power", v), io, self.box, parse=_parse_intensity)
        bl.addWidget(self.power)
        self.rot = ValueSlider(
            "Rotation", -180, 180, lambda v: "%.0f°" % v, lambda v: v, lambda u: float(u),
            lambda v, live: self._call("rot", v), io, self.box, parse=_parse_number)
        bl.addWidget(self.rot)
        row = QtWidgets.QHBoxLayout()
        lab = QtWidgets.QLabel("HDR Image", self.box)
        lab.setMinimumWidth(92)
        row.addWidget(lab)
        self.hdr = QtWidgets.QComboBox(self.box)
        self.hdr.setToolTip("Image from the Clip Browser as environment (spherical). "
                            "'Solid Color' = no image.")
        self.hdr.activated.connect(self._pick)
        row.addWidget(self.hdr, 1)
        self.load = QtWidgets.QPushButton("Load …", self.box)
        self.load.setToolTip("Load an HDR/image file (it goes into the Clip Browser) and use it as environment")
        self.load.clicked.connect(self._browse)
        row.addWidget(self.load)
        bl.addLayout(row)
        lay.addWidget(self.box)
        self.status = QtWidgets.QLabel("", self)
        self.status.setStyleSheet("color: #d88;")
        self.status.setVisible(False)
        lay.addWidget(self.status)

    def refresh(self):
        fn = getattr(self.io, "env_state", None)
        if fn is None:
            self.setVisible(False)
            return
        try:
            st = fn()
        except Exception as e:
            self.status.setText("Environment: %s" % e)
            self.status.setVisible(True)
            return
        self.set_state(st)

    def set_state(self, st):
        self.state = st or {}
        ok = bool(self.state.get("exists"))
        self.missing.setVisible(not ok)
        self.box.setVisible(ok)
        if not ok:
            return
        self.on.setChecked(bool(self.state.get("on", True)))
        self.power.set_value(float(self.state.get("power", 1.0)))
        self.power.setEnabled(bool(self.state.get("on", True)))
        self.rot.set_value(float(self.state.get("rot", 0.0)))
        if not self.hdr.view().isVisible():
            items = [("", "Solid Color (no image)")] + [(c[0], c[1]) for c in self.state.get("clips", [])]
            cur = [(self.hdr.itemData(i), self.hdr.itemText(i)) for i in range(self.hdr.count())]
            if cur != items:
                self.hdr.blockSignals(True)
                self.hdr.clear()
                for cid, name in items:
                    self.hdr.addItem(name, cid)
                self.hdr.blockSignals(False)
            i = self.hdr.findData(self.state.get("hdr") or "")
            self.hdr.setCurrentIndex(max(0, i))

    def _browse(self, *_a):
        """0.41.5: own file dialog (Modo's dialog does not open from the window)."""
        st = QtCore.QSettings("qkLight", "Umgebung")
        start = str(st.value("last_dir", "") or "")
        path, _f = QtWidgets.QFileDialog.getOpenFileName(
            self, "Load HDR Image", start,
            "Images (*.hdr *.exr *.tif *.tiff *.png *.jpg *.jpeg);;All Files (*)")
        if not path:
            return
        import os
        st.setValue("last_dir", os.path.dirname(path))
        try:
            self.io.env("load", path=path)
            self.status.setVisible(False)
        except Exception as e:
            self.status.setText("Error: %s" % e)
            self.status.setVisible(True)
        self.refresh()

    def _pick(self, *_a):
        self._call("hdr", clip=self.hdr.currentData() or "")

    def _call(self, op, value=None, clip=None):
        try:
            if op in ("power", "rot"):
                self.io.env(op, value)
            elif op == "hdr":
                self.io.env(op, clip=clip)
            else:
                self.io.env(op)
            self.status.setVisible(False)
        except Exception as e:
            self.status.setText("Error: %s" % e)
            self.status.setVisible(True)
        if op not in ("power", "rot"):
            self.refresh()
