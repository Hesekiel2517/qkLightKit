# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Light settings in the light editor (0.16): above the scrim editor for
the light selected in the light map.

    Intensity     EV (stops), live
    Kelvin        colour temperature, live; checkbox = use Kelvin
    Colour filter gel preset (as in the popover)
    Spot:         beam angle, edge hardness, target object on/off

Sliders live via io.set(..., live) in the refire block (one undo step per
drag). No Modo import.
"""

import math

from PySide6 import QtCore, QtGui, QtWidgets


class ValueSlider(QtWidgets.QWidget):
    """Slider with a label; to_ui/from_ui map channel value <-> slider.
    0.35.10: on the right an input field for the ABSOLUTE value -- even beyond
    the slider range (parse: text -> channel value or None)."""

    def __init__(self, label, lo, hi, fmt, to_ui, from_ui, send, io, parent=None, parse=None):
        QtWidgets.QWidget.__init__(self, parent)
        self.to_ui, self.from_ui, self.send, self.io, self.fmt = to_ui, from_ui, send, io, fmt
        self.parse = parse or _parse_number
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.label = QtWidgets.QLabel(label, self)
        self.label.setMinimumWidth(92)
        self.slider = QtWidgets.QSlider(QtCore.Qt.Horizontal, self)
        self.slider.setRange(int(lo), int(hi))
        self.value = QtWidgets.QLineEdit("", self)
        self.value.setMinimumWidth(70)
        self.value.setMaximumWidth(130)
        self.value.setToolTip("Type a value (Enter) -- also beyond the slider range")
        lay.addWidget(self.label)
        lay.addWidget(self.slider, 1)
        lay.addWidget(self.value)
        self.slider.sliderPressed.connect(self._pressed)
        self.slider.sliderReleased.connect(self._released)
        self.slider.valueChanged.connect(self._changed)
        self.value.editingFinished.connect(self._typed)
        self._live = False
        self._actual = None

    def set_value(self, v):
        if self.slider.isSliderDown():
            return
        self._actual = float(v)
        self.slider.blockSignals(True)
        self.slider.setValue(int(round(self.to_ui(float(v)))))
        self.slider.blockSignals(False)
        self._show()

    def current(self):
        return self.from_ui(self.slider.value())

    def _show(self):
        if self.value.hasFocus() and self.value.isModified():
            return
        v = self._actual if self._actual is not None else self.current()
        self.value.setText(self.fmt(v))

    def _typed(self):
        if not self.value.isModified():
            return
        self.value.setModified(False)
        v = self.parse(self.value.text())
        self.value.clearFocus()
        if v is None:
            self._show()
            return
        self._actual = v
        self.slider.blockSignals(True)
        self.slider.setValue(int(round(self.to_ui(v))))
        self.slider.blockSignals(False)
        try:
            self.send(v, False)
        except Exception as e:
            self.value.setToolTip(str(e))
        self._show()

    def _pressed(self):
        fn = getattr(self.io, "live_begin", None)
        if fn:
            try:
                fn()
                self._live = True
            except Exception:
                pass

    def _released(self):
        self._safe(False)
        if self._live:
            try:
                self.io.live_end()
            except Exception:
                pass
            self._live = False

    def _changed(self, *_a):
        self._actual = self.current()
        self._show()
        self._safe(self.slider.isSliderDown())

    def _safe(self, live):
        try:
            self.send(self.current(), live)
        except Exception as e:
            self.value.setText("Error")
            self.value.setToolTip(str(e))


def _parse_number(text):
    """First number in the text ('5600 K', '45°', '1e5', '1.234,5' -> 1234.5)."""
    import re
    t = text.strip().replace(" ", "")
    if "," in t and "." in t:
        t = t.replace(".", "").replace(",", ".")
    else:
        t = t.replace(",", ".")
    m = re.search(r"[-+]?\d*\.?\d+(e[-+]?\d+)?", t, re.I)
    return float(m.group(0)) if m else None


def _parse_intensity(text):
    """Absolute intensity ('200000', '2e5'); with 'EV' as stops ('+12 EV')."""
    t = text.strip().lower()
    if "(" in t:
        t = t.split("(")[0]                 # displayed "1024.00 (+10.0 EV)"
    if t in ("aus", "off"):
        return 0.0
    v = _parse_number(t)
    if v is None:
        return None
    if "ev" in t:
        return 2.0 ** v
    return max(0.0, v)


EV_LO, EV_HI = -4.0, 18.0     # slider 1/16 .. 262144 (0.35.10); field beyond that


class LightPanel(QtWidgets.QWidget):

    def __init__(self, io, parent=None):
        QtWidgets.QWidget.__init__(self, parent)
        self.io = io
        self.light = None
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(5)
        self.title = QtWidgets.QLabel("", self)
        self.title.setVisible(False)            # 0.27: name is in the section header
        top = QtWidgets.QHBoxLayout()
        art = QtWidgets.QLabel("Type", self)
        art.setMinimumWidth(92)
        top.addWidget(art)
        # 0.19: switch kind -- physical light <-> studio sphere
        self.kind = QtWidgets.QComboBox(self)
        for key, label in (("kugel", "HDR Light"), ("softbox", "Softbox"), ("strip", "Strip"),
                           ("octa", "Octa"), ("spot", "Spot")):
            self.kind.addItem(label, key)
        self.kind.setToolTip("HDR Light: a patch baked into the studio HDR (fast; light and "
                             "reflection only). Softbox/Strip/Octa/Spot: a real area light in the scene with "
                             "distance, shadows and target. Direction, size, color and lamps are kept.")
        self.kind.activated.connect(self._kind)
        top.addWidget(self.kind, 1)
        lay.addLayout(top)
        s = lambda chan: (lambda v, live: self._set(chan, v, live))
        self.intensity = ValueSlider(
            "Intensity", EV_LO * 10, EV_HI * 10,
            lambda v: ("%.6g (%+.1f EV)" % (v, math.log2(v))) if v > 0 else "off",
            lambda v: (math.log2(v) if v > 1e-6 else EV_LO) * 10.0,
            lambda u: 2.0 ** (u / 10.0), s("slIntensity"), io, self, parse=_parse_intensity)
        lay.addWidget(self.intensity)
        row = QtWidgets.QHBoxLayout()
        self.use_kelvin = QtWidgets.QCheckBox("", self)
        self.use_kelvin.setToolTip("Use Kelvin")
        self.use_kelvin.clicked.connect(
            lambda *_a: self._set("slUseKelvin", 1.0 if self.use_kelvin.isChecked() else 0.0, False))
        self.kelvin = ValueSlider("Kelvin", 20, 120, lambda v: "%d K" % round(v),
                                  lambda v: v / 100.0, lambda u: u * 100.0,
                                  s("slKelvin"), io, self)
        row.addWidget(self.kelvin, 1)
        row.addWidget(self.use_kelvin)
        lay.addLayout(row)
        form = QtWidgets.QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setLabelAlignment(QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter)
        form.setHorizontalSpacing(8)
        form.setVerticalSpacing(5)
        # 0.17: effect of a sphere light
        self.vis = QtWidgets.QComboBox(self)
        for i, label in enumerate(("Light + Backdrop", "Light only",
                                   "Backdrop only")):
            self.vis.addItem(label, i)
        self.vis.setToolTip("Backdrop only: appears only on the backdrop plane and does not "
                            "light or reflect. Light only: lights and reflects but is not "
                            "visible on the backdrop.")
        self.vis.activated.connect(self._vis)
        self.vis_label = QtWidgets.QLabel("Affects", self)
        form.addRow(self.vis_label, self.vis)
        # 0.46.2 (Leonard: shapes for HDR lights): round / rectangle / octagon
        self.shape = QtWidgets.QComboBox(self)
        for key, label in (("round", "Round"), ("rect", "Rectangle"), ("octa", "Octagon")):
            self.shape.addItem(label, key)
        self.shape.setToolTip("Shape of the HDR light: round, rectangle (softbox; with stretch a strip) "
                              "or octagon (octa). Hardness sets how soft the edge is.")
        self.shape.activated.connect(self._shape)
        self.shape_label = QtWidgets.QLabel("Shape", self)
        form.addRow(self.shape_label, self.shape)
        self.gel = QtWidgets.QComboBox(self)
        self.gel.activated.connect(self._gel)
        # 0.16: custom colour from the colour picker
        crow = QtWidgets.QHBoxLayout()
        crow.addWidget(self.gel, 1)
        self.color_btn = QtWidgets.QPushButton("Color …", self)
        self.color_btn.setToolTip("Pick a custom light color. Turns Kelvin off so the light "
                                  "shows exactly this color (turn Kelvin back on to use the color "
                                  "as a filter over the color temperature).")
        self.color_btn.clicked.connect(self._pick_color)
        self.swatch = QtWidgets.QLabel(self)
        self.swatch.setFixedSize(18, 18)
        crow.addWidget(self.swatch)
        crow.addWidget(self.color_btn)
        form.addRow("Gel", crow)
        lay.addLayout(form)
        # Spot
        self.spot_box = QtWidgets.QWidget(self)
        sl = QtWidgets.QVBoxLayout(self.spot_box)
        sl.setContentsMargins(0, 4, 0, 0)
        sl.setSpacing(5)
        self.beam = ValueSlider("Beam Angle", 5, 120, lambda v: "%.0f°" % v,
                                lambda v: v, lambda u: float(u), s("slBeam"), io, self.spot_box)
        self.hard = ValueSlider("Edge Hardness", 0, 100, lambda v: "%d %%" % round(v * 100),
                                lambda v: v * 100.0, lambda u: u / 100.0, s("slHardness"),
                                io, self.spot_box,
                                parse=lambda t: (None if _parse_number(t) is None
                                                 else max(0.0, min(1.0, _parse_number(t) / 100.0))))
        sl.addWidget(self.beam)
        sl.addWidget(self.hard)
        lay.addWidget(self.spot_box)
        # 0.43.5: standing and aiming (all lamps), aim offset, grid
        self.place_box = QtWidgets.QWidget(self)
        pl = QtWidgets.QVBoxLayout(self.place_box)
        pl.setContentsMargins(0, 4, 0, 0)
        pl.setSpacing(5)
        prow = QtWidgets.QHBoxLayout()
        lab = QtWidgets.QLabel("Placement", self.place_box)
        lab.setMinimumWidth(92)
        prow.addWidget(lab)
        self.place = QtWidgets.QComboBox(self.place_box)
        for key, label in (("orbit", "Orbit"), ("target", "Target"), ("free", "Free")):
            self.place.addItem(label, key)
        self.place.setToolTip("Orbit: the light circles its own pivot. Target: it stands still "
                              "and aims at a target locator. Free: move and turn the light "
                              "locator with the Modo gizmo. The light stays put when you switch.")
        self.place.activated.connect(self._place)
        prow.addWidget(self.place, 1)
        pl.addLayout(prow)
        self.aim_yaw = ValueSlider("Aim Pan", -45, 45, lambda v: "%+.1f°" % v,
                                   lambda v: v, lambda u: float(u), s("slAimYaw"), io, self.place_box)
        self.aim_pitch = ValueSlider("Aim Tilt", -45, 45, lambda v: "%+.1f°" % v,
                                     lambda v: v, lambda u: float(u), s("slAimPitch"), io, self.place_box)
        for w in (self.aim_yaw, self.aim_pitch):
            w.setToolTip("Aim offset (feathering): turn the light away from its aim line. "
                         "Works best with Grid on.")
            pl.addWidget(w)
        self.grid = QtWidgets.QCheckBox("Grid (honeycomb)", self.place_box)
        self.grid.setToolTip("Gives the light a direction: it shines mostly straight ahead and "
                             "falls off to the sides, like a softbox with a grid.")
        self.grid.clicked.connect(
            lambda *_a: self._set("slGrid", 1.0 if self.grid.isChecked() else 0.0, False))
        pl.addWidget(self.grid)
        self.grid_angle = ValueSlider("Grid Angle", 10, 170, lambda v: "%.0f°" % v,
                                      lambda v: v, lambda u: float(u), s("slGridAngle"), io,
                                      self.place_box)
        self.grid_soft = ValueSlider("Grid Softness", 0, 100, lambda v: "%d %%" % round(v * 100),
                                     lambda v: v * 100.0, lambda u: u / 100.0, s("slGridSoft"),
                                     io, self.place_box,
                                     parse=lambda t: (None if _parse_number(t) is None
                                                      else max(0.0, min(1.0, _parse_number(t) / 100.0))))
        pl.addWidget(self.grid_angle)
        pl.addWidget(self.grid_soft)
        lay.addWidget(self.place_box)
        # 0.35.10: Octane settings of the lamp (area lights only)
        self.oct_box = QtWidgets.QWidget(self)
        ol = QtWidgets.QHBoxLayout(self.oct_box)
        ol.setContentsMargins(0, 4, 0, 0)
        ol.setSpacing(6)
        lab = QtWidgets.QLabel("Sampling", self.oct_box)
        lab.setMinimumWidth(92)
        ol.addWidget(lab)
        self.sampling = QtWidgets.QDoubleSpinBox(self.oct_box)
        self.sampling.setRange(0.0, 10000.0)
        self.sampling.setDecimals(2)
        self.sampling.setSingleStep(0.5)
        self.sampling.setToolTip("Octane sampling rate of this light: how often it is sampled "
                                 "when rendering (higher = less noise from this light).")
        self.sampling.editingFinished.connect(self._sampling)
        ol.addWidget(self.sampling, 1)
        self.analytic = QtWidgets.QCheckBox("Analytic", self.oct_box)
        self.analytic.setToolTip("Octane 'Analytic Light': faster, less noisy direct light.")
        self.analytic.clicked.connect(self._analytic)
        ol.addWidget(self.analytic)
        lay.addWidget(self.oct_box)
        self._oct_for = None
        self._gels = None

    # ------------------------------------------------------------------
    def set_light(self, L):
        self.light = L
        self.setEnabled(L is not None)
        if L is None:
            self.title.setText("<b>Light</b> · select one in the Dome View")
            self.spot_box.setVisible(False)
            self.place_box.setVisible(False)
            self.oct_box.setVisible(False)
            return
        typ = int(L.get("type", 0) or 0)
        if not self.kind.view().isVisible():
            self.kind.setCurrentIndex(max(0, min(4, typ)))
        self.title.setText("<b>%s</b>" % L.get("name", ""))
        self.intensity.set_value(float(L.get("intensity", 1.0) or 0.0))
        self.kelvin.set_value(float(L.get("kelvin", 5600.0) or 5600.0))
        self.use_kelvin.setChecked(bool(L.get("use_kelvin", 1)))
        self.kelvin.setEnabled(bool(L.get("use_kelvin", 1)))
        gels = getattr(self.io, "gels", None)
        if self._gels is None and gels is not None:
            try:
                self._gels = gels()
            except Exception:
                self._gels = []
            for g in self._gels or []:
                self.gel.addItem(g[1], g[0])
        tint = tuple(float(c) for c in (L.get("tint") or (1.0, 1.0, 1.0)))
        idx = -1
        for i, g in enumerate(self._gels or []):
            if all(abs(a - b) < 1e-3 for a, b in zip(tint, g[2:])):
                idx = i
        if not self.gel.view().isVisible():
            self.gel.setCurrentIndex(idx)
        self._tint = tint
        r, g, b = (int(255 * max(0.0, min(1.0, c)) ** (1 / 2.2)) for c in tint)
        self.swatch.setStyleSheet("background: rgb(%d,%d,%d); border: 1px solid #888;" % (r, g, b))
        kug = typ == 0
        self.vis.setVisible(kug)
        self.vis_label.setVisible(kug)
        if kug and not self.vis.view().isVisible():
            self.vis.setCurrentIndex(int(L.get("vis", 0) or 0))
        has_shape = kug and getattr(self.io, "hdr_shape", None) is not None
        self.shape.setVisible(has_shape)
        self.shape_label.setVisible(has_shape)
        if has_shape and not self.shape.view().isVisible():
            self.shape.setCurrentIndex(max(0, self.shape.findData(L.get("hdr_shape") or "round")))
        self._oct_show(L, typ)
        spot = typ == 4
        self.spot_box.setVisible(spot)
        if spot:
            self.beam.set_value(float(L.get("beam", 30.0) or 30.0))
            self.hard.set_value(float(L.get("hardness", 0.6) or 0.0))
        self._place_show(L, typ)

    def _place_show(self, L, typ):
        area = typ > 0
        self.place_box.setVisible(area)
        if not area:
            return
        mode = L.get("mode") or ("target" if L.get("target") else "orbit")
        if not self.place.view().isVisible():
            self.place.setCurrentIndex(max(0, self.place.findData(mode)))
        free = mode == "free"
        for w, k in ((self.aim_yaw, "aim_yaw"), (self.aim_pitch, "aim_pitch")):
            w.set_value(float(L.get(k, 0.0) or 0.0))
            w.setEnabled(not free)          # Free: the gizmo aims
        grid_ok = typ != 4                  # spots have their cone
        on = bool(L.get("grid")) and grid_ok
        self.grid.setVisible(grid_ok)
        self.grid.setChecked(on)
        for w, k, d in ((self.grid_angle, "grid_angle", 60.0), (self.grid_soft, "grid_soft", 0.5)):
            w.setVisible(on)
            w.set_value(float(L.get(k, d) if L.get(k) is not None else d))

    def _oct_show(self, L, typ):
        fn = getattr(self.io, "light_props", None)
        props = None
        if fn is not None and typ > 0:
            try:
                props = fn(L["id"])
            except Exception:
                props = None
        self.oct_box.setVisible(bool(props))
        if not props:
            return
        if not self.sampling.hasFocus() and "sampling" in props:
            self.sampling.blockSignals(True)
            self.sampling.setValue(float(props["sampling"]))
            self.sampling.blockSignals(False)
        if "analytic" in props:
            self.analytic.setChecked(bool(props["analytic"]))

    def _sampling(self, *_a):
        fn = getattr(self.io, "set_light_prop", None)
        if fn is not None and self.light is not None:
            fn(self.light["id"], "sampling", self.sampling.value())
        self.sampling.clearFocus()

    def _analytic(self, *_a):
        fn = getattr(self.io, "set_light_prop", None)
        if fn is not None and self.light is not None:
            fn(self.light["id"], "analytic", 1.0 if self.analytic.isChecked() else 0.0)

    def _set(self, chan, v, live):
        if self.light is None:
            return
        self.io.set(self.light["id"], chan, v, live)

    def _kind(self, *_a):
        if self.light is None:
            return
        to = self.kind.currentData()
        typ = int(self.light.get("type", 0) or 0)
        cur = ("kugel", "softbox", "strip", "octa", "spot")[max(0, min(4, typ))]
        if to == cur:
            return
        fn = getattr(self.io, "convert", None)
        if fn is not None:
            fn(self.light["id"], to)

    def _shape(self, *_a):
        fn = getattr(self.io, "hdr_shape", None)
        if fn is not None and self.light is not None and \
                self.shape.currentData() != (self.light.get("hdr_shape") or "round"):
            fn(self.light["id"], self.shape.currentData())

    def _vis(self, *_a):
        fn = getattr(self.io, "vis_mode", None)
        if fn is not None and self.light is not None:
            fn(self.light["id"], self.vis.currentData())

    def _gel(self, *_a):
        fn = getattr(self.io, "gel", None)
        if fn is not None and self.light is not None:
            fn(self.gel.currentData())

    def _pick_color(self, *_a):
        if self.light is None:
            return
        t = getattr(self, "_tint", (1.0, 1.0, 1.0))
        cur = QtGui.QColor(*(int(255 * max(0.0, min(1.0, c)) ** (1 / 2.2)) for c in t))
        col = QtWidgets.QColorDialog.getColor(cur, self, "Light Color")
        if not col.isValid():
            return
        # colour picker shows sRGB -> linear for the light
        rgb = tuple(c ** 2.2 for c in (col.redF(), col.greenF(), col.blueF()))
        fn = getattr(self.io, "tint", None)
        if fn is not None:
            fn(self.light["id"], rgb, False)

    def _place(self, *_a):
        fn = getattr(self.io, "place_mode", None)
        if fn is not None and self.light is not None:
            mode = self.place.currentData()
            if mode != (self.light.get("mode") or "orbit"):
                fn(self.light["id"], mode)
