# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Light mixer (Qt). One row per studio light.

Reads via io.snapshot() (polling, like the shot timeline of the Camera Kit),
writes only via io.* -> studio.* commands (one undo per change).
Runs without Modo with a mock io (tests/test_mixer.py).

io must provide:
    snapshot() -> [dict]            set(id, chan, value)
    select(id)                      nudge(group, stops)
    sync()                          all_on()
optional (0.44.4, looks and motifs, see looks.py):
    looks_state(motives) look_member(id, look, state) ...
"""

from PySide6 import QtCore, QtWidgets

from qkCore import photometry as PH

from . import looks as LKU
from . import model as M

INT_MAX = 1.0e7      # 0.35.10: intensity open-ended upwards (was 1000)

POLL_MS = 400
COLS = ("Light", "Group", "S", "M", "L", "Level", "", "", "Kelvin", "Pin")
C_LOOK, C_LEVEL, C_DOWN, C_UP, C_KELVIN, C_PIN = 4, 5, 6, 7, 8, 9


class MixerWidget(QtWidgets.QWidget):

    def __init__(self, io, parent=None):
        QtWidgets.QWidget.__init__(self, parent)
        self.io = io
        self._sig = None
        self._rows = []
        self._look_sig = None
        self._looks = None
        self._render_sig = None
        self.has_looks = hasattr(io, "looks_state")

        if self.has_looks:                                    # 0.44.4
            self.lookbar = LKU.LookBar(io, self._call, self)
            self.motives = LKU.MotiveTable(io, self._call, self)
            self.motives.hide()
            self.lookbar.motives_btn.toggled.connect(self._show_motives)
        else:
            self.lookbar = self.motives = None

        bar = QtWidgets.QHBoxLayout()
        bar.setContentsMargins(6, 4, 6, 2)
        bar.setSpacing(6)
        b = QtWidgets.QPushButton("⟳", self)                 # 0.35.11: narrow (custom view)
        b.setToolTip("Refresh Studio: repair lights, apply Solo/Mute, re-bake the studio HDR")
        b.clicked.connect(lambda: self._call(self.io.sync))
        bar.addWidget(b)
        self.sync_btn = b
        b = QtWidgets.QPushButton("All On", self)
        b.setToolTip("Clear Solo and Mute on all lights")
        b.clicked.connect(lambda: self._call(self.io.all_on))
        bar.addWidget(b)
        bar.addSpacing(6)
        self.group_combo = QtWidgets.QComboBox(self)
        self.group_combo.addItem("All Groups", -1)
        self.group_combo.setToolTip("Filter by group; −½ / +½ changes the whole group by half a stop")
        for i, g in enumerate(M.GROUPS):
            if i:
                self.group_combo.addItem(g, i)
        self.group_combo.currentIndexChanged.connect(lambda *_a: self.refresh(force=True))
        bar.addWidget(self.group_combo)
        self.group_combo_tip = "Group"
        for text, stops in (("−½", -0.5), ("+½", 0.5)):
            b = QtWidgets.QPushButton(text, self)
            b.setToolTip("All lights of the selected group brighter/darker (flags stay)")
            b.clicked.connect(lambda *_a, s=stops: self._nudge(s))
            bar.addWidget(b)
        bar.addStretch(1)

        self.table = QtWidgets.QTableWidget(0, len(COLS), self)
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.table.setFocusPolicy(QtCore.Qt.NoFocus)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        for c in range(1, len(COLS)):
            hh.setSectionResizeMode(c, QtWidgets.QHeaderView.ResizeToContents)

        self.status = QtWidgets.QLabel("", self)
        self.status.setContentsMargins(6, 0, 6, 4)

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        if self.lookbar is not None:
            lay.addWidget(self.lookbar)
            lay.addWidget(self.motives)
        lay.addLayout(bar)
        lay.addWidget(self.table, 1)
        lay.addWidget(self.status)

        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self._poll)              # 0.45.4: only on change
        self.timer.start(POLL_MS)
        self.refresh(force=True)

    # ------------------------------------------------------------------
    def shutdown(self):
        try:
            self.timer.stop()
        except Exception:
            pass

    def _call(self, fn, *a):
        err = None
        try:
            fn(*a)
        except Exception as e:
            err = e
        self.refresh(force=True)
        if err is not None:          # after redrawing, otherwise overwritten
            self.status.setText("Error: %s" % err)

    def _group(self):
        return self.group_combo.currentData()

    def _nudge(self, stops):
        g = self._group()
        self._call(self.io.nudge, -1 if g is None else g, stops)

    def _editing(self):
        """Only a field with uncommitted input blocks polling --
        plain focus does not (else the mixer freezes after Enter)."""
        w = QtWidgets.QApplication.focusWidget()
        if w is None or not self.isAncestorOf(w):
            return False
        if isinstance(w, QtWidgets.QLineEdit):
            return w.isModified()
        if isinstance(w, QtWidgets.QAbstractSpinBox):
            return True
        return False

    def _show_motives(self, on):
        self.motives.setVisible(bool(on))
        self._look_sig = None
        self.refresh(force=True)

    def _refresh_looks(self, force):
        """0.44.4: update the look bar and motif table (only on change)."""
        if self.lookbar is None:
            return
        try:
            st = self.io.looks_state(motives=self.motives.isVisible())
        except Exception as e:
            self.status.setText("Cannot read looks: %s" % e)
            return
        self._looks = st
        sig = LKU.state_signature(st)
        if force or sig != self._look_sig:
            self._look_sig = sig
            self.lookbar.update_state(st)
            if self.motives.isVisible():
                self.motives.update_state(st)
        rs = None
        try:
            rs = self.io.render_motives_status()
        except Exception:
            pass
        rsig = None if rs is None else (rs.get("running"), rs.get("done"), rs.get("current"), rs.get("note"))
        if force or rsig != self._render_sig:
            self._render_sig = rsig
            self.motives.update_render(rs)

    def active_look(self):
        return (self._looks or {}).get("active", 0)

    # ------------------------------------------------------------------
    def _poll(self):
        """0.45.4: tick -- read the scene only when Modo has reported a
        change (qkLight_lx.events; without a listener every time, as before),
        but at least every 2 s anyway."""
        if not self.isVisible():
            return
        g = self.__dict__.get("_gate")
        if g is None:
            from qkCore.gate import Gate
            g = self._gate = Gate(getattr(self.io, "change_token", None))
        if g.due():
            self.refresh()

    def refresh(self, force=False):
        if not force and not self.isVisible():
            return                       # 0.35.14: hidden/closed -> do not query
        if not self._editing():
            self._refresh_looks(force)
        try:
            snap = self.io.snapshot()
        except Exception as e:
            self.status.setText("Cannot read scene: %s" % e)
            return
        rs = M.filter_group(M.rows(snap), -1 if self._group() is None else self._group())
        sig = (self._group(), M.signature(rs))
        if not force and (sig == self._sig or self._editing()):
            return
        self._sig = sig
        self._rows = rs
        self._rebuild(rs, M.effective_on(M.rows(snap)))
        n = len(snap)
        self.status.setText(("%d light%s" if n == 1 else "%d lights%s") % (n, "" if n else
                            " -- add lights with Add Light or in the render view"))

    def _rebuild(self, rs, on):
        t = self.table
        t.setRowCount(len(rs))
        for i, r in enumerate(rs):
            dim = not on.get(r.id, True) or not r.in_look

            name = QtWidgets.QPushButton(r.name, t)
            name.setFlat(True)
            name.setStyleSheet("text-align:left; padding-left:6px;%s" % (" color:#777;" if dim else ""))
            name.setToolTip("%s -- select light" % r.type_label)
            name.clicked.connect(lambda *_a, rid=r.id: self._call(self.io.select, rid))
            t.setCellWidget(i, 0, name)

            grp = QtWidgets.QComboBox(t)
            grp.addItems([g if g != "-" else "none" for g in M.GROUPS])
            grp.setCurrentIndex(r.group)
            # PySide6 6.3 (Modo 17.1) calls slots with default arguments WITHOUT
            # the signal parameters -> always read the value from the widget.
            grp.activated.connect(lambda *_a, rid=r.id, w=grp:
                                  self._call(self.io.set, rid, "slGroup", float(w.currentIndex())))
            t.setCellWidget(i, 1, grp)

            for col, chan, val, tip in ((2, "slSolo", r.solo, "Solo"), (3, "slMute", r.mute, "Mute")):
                b = QtWidgets.QToolButton(t)
                b.setText(tip[0])
                b.setToolTip(tip)
                b.setCheckable(True)
                b.setChecked(val)
                b.clicked.connect(lambda *_a, rid=r.id, ch=chan, w=b:
                                  self._call(self.io.set, rid, ch, 1.0 if w.isChecked() else 0.0))
                t.setCellWidget(i, col, b)

            lk = QtWidgets.QToolButton(t)                    # 0.44.4: in the active look
            lk.setText("L")
            lk.setCheckable(True)
            lk.setChecked(r.in_look)
            lk.setEnabled(self.lookbar is not None)
            lk.setToolTip("In the active look (off = this light is dark in this look)")
            lk.clicked.connect(lambda *_a, rid=r.id, w=lk:
                               self._call(self.io.look_member, rid, self.active_look(), w.isChecked()))
            t.setCellWidget(i, C_LOOK, lk)

            lvl = QtWidgets.QLineEdit(r.level_text(), t)
            lvl.setMaximumWidth(130)
            lvl.setToolTip("Absolute intensity (e.g. 200000 or 2e5) -- no upper limit.\n"
                           "With 'EV' in stops (12 EV = 4096). 'x2' doubles, 'off' = 0.\n"
                           "Relative: buttons - / + (1/2 EV each).")
            lvl.editingFinished.connect(lambda *_a, rid=r.id, w=lvl: self._level_edit(rid, w))
            if r.intensity > 0.0:                        # 0.40.8: stops shown alongside
                lvl.setPlaceholderText("")
                lvl.setToolTip(lvl.toolTip() + "\n\nNow: %.6g = %+.1f EV" % (r.intensity, r.ev))
            t.setCellWidget(i, C_LEVEL, lvl)
            for col, stops in ((C_DOWN, -0.5), (C_UP, 0.5)):
                b = QtWidgets.QToolButton(t)
                b.setText("-" if stops < 0 else "+")
                b.setToolTip("%+.1f EV" % stops)
                b.clicked.connect(lambda *_a, rid=r.id, s=stops: self._step(rid, s))
                t.setCellWidget(i, col, b)

            kel = QtWidgets.QSpinBox(t)
            kel.setRange(1000, 12000)
            kel.setSingleStep(100)
            kel.setSuffix(" K")
            kel.setValue(int(round(r.kelvin)))
            kel.setEnabled(r.use_kelvin)
            kel.editingFinished.connect(lambda *_a, rid=r.id, w=kel: self._kelvin_edit(rid, w))
            t.setCellWidget(i, C_KELVIN, kel)

            pin = QtWidgets.QToolButton(t)
            pin.setText("●" if r.pin > 0.0 else "○")
            pin.setAutoRaise(True)
            pin.setToolTip("Highlight sticks to the product when the camera moves (Pin %s, strength %.0f %%) -- "
                           "click to toggle" % ("on" if r.pin > 0.0 else "off", r.pin * 100))
            pin.clicked.connect(lambda *_a, rid=r.id: self._call(self.io.pin, rid))
            t.setCellWidget(i, C_PIN, pin)

    def _row(self, rid):
        for r in self._rows:
            if r.id == rid:
                return r
        return None

    def _kelvin_edit(self, rid, w):
        r = self._row(rid)
        w.clearFocus()
        if r is not None and abs(float(w.value()) - r.kelvin) >= 0.5:
            self._call(self.io.set, rid, "slKelvin", float(w.value()))

    def _level_edit(self, rid, w):
        r = self._row(rid)
        if r is None:
            return
        if not w.isModified():           # Enter without change: write nothing
            w.clearFocus()
            return
        w.setModified(False)
        w.clearFocus()
        txt = w.text()
        if "(" in txt:                       # 0.40.8: ignore the displayed stops
            txt = txt.split("(")[0].strip()
        v = M.intensity_from_ev_text(txt, r.intensity)
        if v is None:
            self.status.setText("'%s' not understood: e.g. +1, -0.5, x2, off" % txt)
            w.setText(r.level_text())
            return
        if abs(v - r.intensity) > 1e-9:
            self._call(self.io.set, rid, "slIntensity", v)

    def _step(self, rid, stops):
        r = self._row(rid)
        if r is None:
            return
        if r.intensity > 0.0:
            v = min(INT_MAX, PH.nudge_ev(r.intensity, stops))
        else:
            v = PH.from_ev(-2.0) if stops > 0 else 0.0               # off -> on, dim
        self._call(self.io.set, rid, "slIntensity", v)
