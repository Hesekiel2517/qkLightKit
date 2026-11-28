# SPDX-License-Identifier: MIT
"""Properties of the active lamp in the Light Studio (0.44.4.15).

Leonard: "Could the lamp's properties open on the right?" -- a panel at the
right edge of the light map while Edit Lamps is on: shape, brightness (EV),
colour, size, edge, tilt, direction, position. Each change goes to Modo after a short
pause (or on releasing the arrows) as one studio.spotEdit -- one
undo step per change. Values come from the light map row
(spot_* / spots, like qkLight_ui.scrim.spot_params).
"""
import math

from PySide6 import QtCore, QtGui, QtWidgets

W = 236
SEND_MS = 280
EV_RANGE = (-6.0, 2.0)                    # gain 1/64 .. 4 (studio_config.SPOT_LIMITS)

# (key, label, min, max, step, decimals, unit)
FIELDS = (
    ("ev", "Brightness", EV_RANGE[0], EV_RANGE[1], 1.0 / 3.0, 2, " EV"),
    ("size", "Size", 2.5, 150.0, 1.0, 0, " %"),       # 0.44.4.20: like the ramp (% of the width)
    ("soft", "Edge", 1.1, 4.0, 0.1, 2, " ×"),
    ("tilt", "Tilt", 0.0, 80.0, 1.0, 1, " °"),
    ("dir", "Direction", -180.0, 180.0, 5.0, 1, " °"),
    ("x", "Position X", -1.5, 1.5, 0.02, 2, ""),
    ("y", "Position Y", -1.5, 1.5, 0.02, 2, ""),
)
SHAPES = (("round", "Round", 0.0), ("grad", "Gradient", 1.0), ("both", "Both", 2.0))
TIPS = {"ev": "Brightness of this lamp (1/3 EV steps; the whole light keeps its own intensity)",
        "size": "Where the lamp falls to 50 %, in % of the light's width (as in the ramp)",
        "soft": "Edge: where it falls to 10 %, as a multiple of the size – small = hard, large = soft",
        "tilt": "Round lamp: tilt – the pool runs out long on one side",
        "dir": "Direction of the tilt or of the gradient",
        "x": "Position across the light (−1 left edge … +1 right edge)",
        "y": "Position up the light (−1 bottom … +1 top)"}

STYLE = """
QFrame#qklLampProps { background: rgb(28, 28, 30); border: 1px solid #3a3a3e; border-radius: 6px; }
QLabel { color: #d8d8d8; font-size: 11px; background: transparent; border: none; }
QLabel#title { font-weight: bold; font-size: 12px; color: #f0f0f0; }
QDoubleSpinBox { background: #1c1c1e; color: #eeeeee; border: 1px solid #444; border-radius: 3px;
                 padding: 1px 3px; font-size: 11px; min-height: 18px; min-width: 86px; }
QToolButton { background: #2c2c2e; color: #dddddd; border: 1px solid #444; border-radius: 3px;
              padding: 2px 4px; font-size: 11px; }
QToolButton:checked { background: #d89a3a; color: #111; border-color: #d89a3a; }
"""


def lamp_of(L, index):
    """Lamp index of the light map row as dict (x, y, size, soft, tilt, dir,
    gain, col, shape) -- like studio_config.lamp_dicts."""
    if L is None:
        return None
    if int(index) <= 0:
        col = list(L.get("spot_rgb") or L.get("spot_col") or (1.0, 1.0, 1.0))
        return {"x": float(L.get("spot_x", 0.0)), "y": float(L.get("spot_y", 0.0)),
                "size": float(L.get("spot_size", 0.7)), "soft": float(L.get("spot_soft", 2.0)),
                "tilt": float(L.get("spot_tilt", 0.0)), "dir": float(L.get("spot_tilt_dir", 90.0)),
                "gain": float(L.get("spot_gain", 1.0) if L.get("spot_gain") is not None else 1.0),
                "col": [float(c) for c in col[:3]], "shape": float(L.get("spot_shape", 0.0) or 0.0)}
    spots = L.get("spots") or []
    i = int(index) - 1
    if i >= len(spots):
        return None
    sp = spots[i]
    return {"x": float(sp.get("x", 0.0)), "y": float(sp.get("y", 0.0)), "size": float(sp.get("size", 0.7)),
            "soft": float(sp.get("soft", 2.0)), "tilt": float(sp.get("tilt", 0.0)),
            "dir": float(sp.get("dir", 90.0)), "gain": float(sp.get("gain", 1.0)),
            "col": [float(c) for c in (sp.get("col") or (1.0, 1.0, 1.0))[:3]],
            "shape": float(sp.get("shape", 0.0) or 0.0)}


def ev_of(gain):
    return max(EV_RANGE[0], min(EV_RANGE[1], math.log2(max(float(gain), 2.0 ** EV_RANGE[0]))))


def gain_of(ev):
    return max(0.0, min(4.0, 2.0 ** float(ev)))


SIZE_PCT = 50.0          # 0.44.4.20 (Leonard: "the settings are not always in sync"): the
                         # ramp showed "Size 26 %", the panel 0.53 (card units) -- now both in %


def value_of(lamp, key):
    if key == "ev":
        return ev_of(lamp["gain"])
    if key == "size":
        return float(lamp[key]) * SIZE_PCT
    return float(lamp[key])


def edit_values(key, value):
    """What studio.spotEdit gets for a field."""
    if key == "ev":
        return {"gain": gain_of(value)}
    if key == "size":
        return {"size": float(value) / SIZE_PCT}
    return {key: float(value)}


class LampProps(QtWidgets.QFrame):
    """Panel at the right edge: io.spot_edit(id, index, values, live)."""

    def __init__(self, io, parent=None):
        QtWidgets.QFrame.__init__(self, parent)
        self.io = io
        self.setObjectName("qklLampProps")
        self.setStyleSheet(STYLE)
        self.setFixedWidth(W)
        self.rid = None
        self.index = 0
        self.lamp = None
        self.after = None                 # after every change (light map refresh)
        self._busy = False                # no sending while filling
        self._pending = {}
        self.status = ""
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 8)
        lay.setSpacing(4)
        self.title = QtWidgets.QLabel("Lamp")
        self.title.setObjectName("title")
        lay.addWidget(self.title)
        self.sub = QtWidgets.QLabel("")
        self.sub.setStyleSheet("color: #9a9a9a;")
        lay.addWidget(self.sub)
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(3)
        self.shape_btns = {}
        for key, label, _v in SHAPES:
            b = QtWidgets.QToolButton(self)
            b.setText(label)
            b.setCheckable(True)
            b.clicked.connect(lambda _c=False, k=key: self._set_shape(k))
            b.setToolTip({"round": "Round lamp (L)", "grad": "Gradient falling off to one side",
                          "both": "Gradient falling off to both sides"}[key])
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            row.addWidget(b)
            self.shape_btns[key] = b
        lay.addLayout(row)
        grid = QtWidgets.QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(3)
        self.spins = {}
        r = 0
        for key, label, lo, hi, step, dec, unit in FIELDS:
            lab = QtWidgets.QLabel(label)
            lab.setToolTip(TIPS.get(key, ""))
            sp = QtWidgets.QDoubleSpinBox(self)
            sp.setRange(lo, hi)
            sp.setSingleStep(step)
            sp.setDecimals(dec)
            sp.setSuffix(unit)
            sp.setKeyboardTracking(False)
            sp.setToolTip(TIPS.get(key, ""))
            sp.valueChanged.connect(lambda v, k=key: self._changed(k, v))
            grid.addWidget(lab, r, 0)
            grid.addWidget(sp, r, 1)
            self.spins[key] = sp
            r += 1
        lab = QtWidgets.QLabel("Colour")
        self.col_btn = QtWidgets.QToolButton(self)
        self.col_btn.setText("      ")
        self.col_btn.setToolTip("Colour filter of this lamp (gel)")
        self.col_btn.clicked.connect(self._pick_colour)
        grid.addWidget(lab, r, 0)
        grid.addWidget(self.col_btn, r, 1)
        lay.addLayout(grid)
        self.msg = QtWidgets.QLabel("")
        self.msg.setWordWrap(True)
        self.msg.setStyleSheet("color: #e8a050;")
        lay.addWidget(self.msg)
        self._timer = QtCore.QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.flush)
        self.adjustSize()

    # ------------------------------------------------------------ Display
    def editing(self):
        """Currently typing or a change is still pending -- do not overwrite."""
        if self._pending:
            return True
        fw = QtWidgets.QApplication.focusWidget()
        return fw is not None and (fw is self or self.isAncestorOf(fw))

    def show_lamp(self, L, index, n=None):
        """Show the values of lamp index of light L (None: empty)."""
        lamp = lamp_of(L, index)
        same = L is not None and L.get("id") == self.rid and int(index) == self.index
        if same and self.editing():
            return
        self.rid = L.get("id") if L is not None else None
        self.index = int(index)
        self.lamp = lamp
        if lamp is None:
            self.title.setText("No lamp")
            return
        n = n if n is not None else 1 + len(L.get("spots") or [])
        self.title.setText("Lamp %d of %d" % (self.index + 1, n))
        self.sub.setText(str(L.get("name", "")))
        self._busy = True
        try:
            for key, sp in self.spins.items():
                v = value_of(lamp, key)
                if abs(sp.value() - v) > 10 ** -sp.decimals() / 2.0:
                    sp.setValue(v)
            sh = lamp["shape"]
            cur = "both" if sh >= 1.5 else ("grad" if sh >= 0.5 else "round")
            for key, b in self.shape_btns.items():
                b.setChecked(key == cur)
            self.spins["tilt"].setEnabled(cur == "round")
            r, g, b_ = (max(0.0, min(1.0, c)) for c in lamp["col"])
            self.col_btn.setStyleSheet("QToolButton { background: rgb(%d,%d,%d); }"
                                       % (int(r * 255), int(g * 255), int(b_ * 255)))
        finally:
            self._busy = False

    # ------------------------------------------------------------ Send
    def _changed(self, key, value):
        if self._busy or self.rid is None:
            return
        self._pending.update(edit_values(key, value))
        self._timer.start(SEND_MS)

    def flush(self):
        vals, self._pending = self._pending, {}
        if not vals or self.rid is None:
            return False
        try:
            self.io.spot_edit(self.rid, self.index, vals, False)
            self.msg.setText("")
        except Exception as ex:
            self.msg.setText("Error: %s" % ex)
            return False
        if self.lamp is not None:
            for k, v in vals.items():
                self.lamp[k] = v
        if callable(self.after):
            try:
                self.after()
            except Exception:
                pass
        return True

    def _set_shape(self, key):
        if self.rid is None or self.lamp is None:
            return
        val = dict((k, v) for k, _l, v in SHAPES)[key]
        vals = {"shape": val}
        if val >= 0.5 > self.lamp["shape"]:
            vals["tilt"] = 0.0                    # a gradient has no tilt
        self._pending.update(vals)
        self.flush()

    def _pick_colour(self):
        if self.rid is None or self.lamp is None:
            return
        r, g, b = (max(0.0, min(1.0, c)) for c in self.lamp["col"])
        col = QtWidgets.QColorDialog.getColor(QtGui.QColor.fromRgbF(r, g, b), self, "Lamp colour")
        if not col.isValid():
            return
        self._pending.update({"r": col.redF(), "g": col.greenF(), "b": col.blueF()})
        self.flush()
