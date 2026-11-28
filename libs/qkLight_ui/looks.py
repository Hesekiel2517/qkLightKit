# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""0.44.4: Looks and motifs in the Light Mixer (Plan 4.7).

LookBar:      active look (choice), new, duplicate, rename, delete;
              button "Motives" expands the motif table.
MotiveTable:  passes of the current pass group with camera and look; a click on
              a pass turns it on, the look choice per row stores
              the look in that pass; "Base" = no pass; "Render All…".

Both only read what MixerWidget gives them via update(state), and write
via io.* (commands). Dialogs live in overridable methods (_ask_text,
_confirm) so the tests run without Modo and without a user.

io:  look_set(id) look_new(name) look_duplicate(id, name) look_rename(id, name)
     [look_version(id)] [lightsets() lightset_save(id, name) lightset_load(path)
     lightset_folder() lightset_set_folder(path)]   (0.46.0 light sets)
     look_remove(id) look_assign(id) [look_assign_pass(pass, id)] pass_activate(id|None)
     render_motives_plan() render_motives(folder) render_motives_status()
     render_motives_cancel() reveal(path)
"""

import os

from PySide6 import QtCore, QtWidgets


def state_signature(st):
    """Cheap change detection for the polling."""
    if not st:
        return None
    m = st.get("motives") or {}
    ps = tuple((p.get("id"), p.get("name"), p.get("active"), p.get("camera"), p.get("look"))
               for p in (m.get("passes") or ()))
    return (st.get("active"), tuple(tuple(x) for x in st.get("looks") or ()), st.get("pass"),
            m.get("group"), ps)


class _Base(QtWidgets.QWidget):
    """Shared: errors in the mixer's status line, dialogs."""

    def __init__(self, io, report, parent=None):
        QtWidgets.QWidget.__init__(self, parent)
        self.io = io
        self._report = report          # report(fn, *a): call + redraw + error message
        self.state = {}

    def _ask_text(self, title, label, text=""):
        val, ok = QtWidgets.QInputDialog.getText(self, title, label, QtWidgets.QLineEdit.Normal, text)
        val = (val or "").strip()
        return val if ok and val else None

    def _confirm(self, title, text):
        r = QtWidgets.QMessageBox.question(self, title, text,
                                           QtWidgets.QMessageBox.Ok | QtWidgets.QMessageBox.Cancel,
                                           QtWidgets.QMessageBox.Ok)
        return r == QtWidgets.QMessageBox.Ok

    def _look_name(self, lid):
        for i, n in self.state.get("looks") or ():
            if i == lid:
                return n
        return "?"


class LookBar(_Base):

    def __init__(self, io, report, parent=None):
        _Base.__init__(self, io, report, parent)
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 0)
        lay.setSpacing(4)
        lab = QtWidgets.QLabel("Look", self)
        lay.addWidget(lab)
        self.combo = QtWidgets.QComboBox(self)
        self.combo.setToolTip("Active look: which lights are on. New lights join the active look.")
        self.combo.setMinimumWidth(120)
        self.combo.activated.connect(lambda *_a: self._pick())
        lay.addWidget(self.combo, 1)
        self.btn = {}
        for key, text, tip, fn in (
                ("new", "+", "New empty look", self._new),
                ("dup", "⧉", "Duplicate the active look (same lights)", self._dup),
                ("ver", "V+", "New version of the active look: a copy with its own lights, "
                              "so changing one version leaves the other alone", self._ver),
                ("ren", "✎", "Rename the active look", self._ren),
                ("del", "✕", "Delete the active look (its lights stay; lights in no other look are off)",
                 self._del)):
            b = QtWidgets.QToolButton(self)
            b.setText(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda *_a, f=fn: f())
            lay.addWidget(b)
            self.btn[key] = b
        # 0.46.0: light sets (presets) -- save, load, folder
        self.sets_btn = QtWidgets.QToolButton(self)
        self.sets_btn.setText("Sets")
        self.sets_btn.setToolTip("Light sets: save the active look as a preset, load a preset as a new look")
        self.sets_btn.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.sets_menu = QtWidgets.QMenu(self.sets_btn)
        self.sets_menu.aboutToShow.connect(self._fill_sets)
        self.sets_btn.setMenu(self.sets_menu)
        lay.addWidget(self.sets_btn)
        lay.addSpacing(6)
        self.motives_btn = QtWidgets.QToolButton(self)
        self.motives_btn.setText("Motives")
        self.motives_btn.setCheckable(True)
        self.motives_btn.setToolTip("Show the render passes (motifs) with their camera and look")
        lay.addWidget(self.motives_btn)
        self.pass_label = QtWidgets.QLabel("", self)
        self.pass_label.setStyleSheet("color:#999;")
        lay.addWidget(self.pass_label)

    def update_state(self, st):
        self.state = st or {}
        looks = self.state.get("looks") or [(0, "Main")]
        active = self.state.get("active", 0)
        self.combo.blockSignals(True)
        self.combo.clear()
        for lid, name in looks:
            self.combo.addItem(name, lid)
        i = self.combo.findData(active)
        self.combo.setCurrentIndex(max(0, i))
        self.combo.blockSignals(False)
        self.btn["del"].setEnabled(len(looks) > 1)
        p = self.state.get("pass")
        self.pass_label.setText(("Pass: %s" % p) if p else "")
        self.pass_label.setToolTip("Active render pass. With 'Assign' in Motives the look is stored in it."
                                   if p else "")

    def _active(self):
        return self.state.get("active", 0)

    def _pick(self):
        lid = self.combo.currentData()
        if lid is not None and lid != self._active():
            self._report(self.io.look_set, lid)

    def _new(self):
        name = self._ask_text("New Look", "Name of the new (empty) look:", "Look")
        if name:
            self._report(self.io.look_new, name)

    def _dup(self):
        src = self._active()
        name = self._ask_text("Duplicate Look", "Name of the copy:", self._look_name(src) + " copy")
        if name:
            self._report(self.io.look_duplicate, src, name)

    def _ver(self):
        if not hasattr(self.io, "look_version"):
            return
        self._report(self.io.look_version, self._active())

    # 0.46.0: light sets
    def _fill_sets(self):
        m = self.sets_menu
        m.clear()
        a = m.addAction("Save '%s' as Light Set…" % self._look_name(self._active()))
        a.triggered.connect(lambda *_a: self._save_set())
        m.addSeparator()
        err = None
        try:
            sets = self.io.lightsets() if hasattr(self.io, "lightsets") else []
        except Exception as e:
            sets, err = [], str(e)
        if err:
            a = m.addAction("Light sets: %s" % err)
            a.setEnabled(False)
        elif sets:
            for e in sets:
                a = m.addAction("Load %s  (%d light%s)" % (e["name"], e["lights"], "" if e["lights"] == 1 else "s"))
                a.setToolTip("Adds the light set as a new look with its own lights, turned to this "
                             "camera and scaled to this product. Saved %s." % (e.get("saved") or "?"))
                a.triggered.connect(lambda *_a, p=e["path"]: self._report(self.io.lightset_load, p))
        else:
            a = m.addAction("No light sets saved yet")
            a.setEnabled(False)
        m.addSeparator()
        if hasattr(self.io, "lightset_folder"):
            a = m.addAction("Open Light Set Folder")
            a.triggered.connect(lambda *_a: self._report(self.io.reveal, self.io.lightset_folder()))
            a = m.addAction("Change Folder…")
            a.triggered.connect(lambda *_a: self._set_folder())

    def _save_set(self):
        lid = self._active()
        name = self._ask_text("Save Light Set", "Name of the light set:", self._look_name(lid))
        if name:
            self._report(self.io.lightset_save, lid, name)

    def _set_folder(self):
        cur = self.io.lightset_folder()
        d = self._ask_folder(cur)
        if d:
            self._report(self.io.lightset_set_folder, d)

    def _ask_folder(self, cur):
        return QtWidgets.QFileDialog.getExistingDirectory(self, "Light Set Folder", cur) or None

    def _ren(self):
        lid = self._active()
        name = self._ask_text("Rename Look", "New name:", self._look_name(lid))
        if name and name != self._look_name(lid):
            self._report(self.io.look_rename, lid, name)

    def _del(self):
        lid = self._active()
        if self._confirm("Delete Look", "Delete the look '%s'?\nIts lights stay in the scene."
                         % self._look_name(lid)):
            self._report(self.io.look_remove, lid)


MCOLS = ("", "Motive", "Camera", "Look")


class MotiveTable(_Base):

    def __init__(self, io, report, parent=None):
        _Base.__init__(self, io, report, parent)
        self.render_state = None
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(6, 2, 6, 2)
        lay.setSpacing(2)
        top = QtWidgets.QHBoxLayout()
        top.setSpacing(4)
        self.group_label = QtWidgets.QLabel("", self)
        top.addWidget(self.group_label, 1)
        self.base_btn = QtWidgets.QPushButton("Base", self)
        self.base_btn.setToolTip("No pass active (base scene)")
        self.base_btn.clicked.connect(lambda *_a: self._report(self.io.pass_activate, None))
        top.addWidget(self.base_btn)
        self.render_btn = QtWidgets.QPushButton("Render All…", self)
        self.render_btn.setToolTip("Render every pass of this group with Octane into one folder "
                                   "(file name = pass). Uses the scene's render settings.")
        self.render_btn.clicked.connect(lambda *_a: self._render_all())
        top.addWidget(self.render_btn)
        self.cancel_btn = QtWidgets.QPushButton("Stop", self)
        self.cancel_btn.setToolTip("Stop after the motif that is rendering now")
        self.cancel_btn.clicked.connect(lambda *_a: self._report(self.io.render_motives_cancel))
        self.cancel_btn.hide()
        top.addWidget(self.cancel_btn)
        self.show_btn = QtWidgets.QPushButton("Show", self)
        self.show_btn.setToolTip("Show the render folder")
        self.show_btn.clicked.connect(lambda *_a: self._reveal())
        self.show_btn.hide()
        top.addWidget(self.show_btn)
        lay.addLayout(top)

        self.table = QtWidgets.QTableWidget(0, len(MCOLS), self)
        self.table.setHorizontalHeaderLabels(MCOLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.table.setFocusPolicy(QtCore.Qt.NoFocus)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        hh.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeToContents)
        lay.addWidget(self.table)
        self.note = QtWidgets.QLabel("", self)
        self.note.setStyleSheet("color:#999;")
        self.note.setWordWrap(True)
        lay.addWidget(self.note)

    # ------------------------------------------------------------------
    def update_state(self, st):
        self.state = st or {}
        m = self.state.get("motives") or {}
        passes = m.get("passes") or []
        g = m.get("group")
        self.group_label.setText(("Pass group: %s" % g) if g else "No render passes")
        self.base_btn.setEnabled(any(p.get("active") for p in passes))
        running = bool(self.render_state and self.render_state.get("running"))
        self.render_btn.setEnabled(bool(passes) and not running)
        t = self.table
        t.setRowCount(len(passes))
        looks = self.state.get("looks") or [(0, "Main")]
        for i, p in enumerate(passes):
            on = QtWidgets.QToolButton(t)
            on.setText("●" if p.get("active") else "○")
            on.setAutoRaise(True)
            on.setToolTip("Pass active" if p.get("active") else "Activate this pass")
            on.clicked.connect(lambda *_a, pid=p["id"]: self._report(self.io.pass_activate, pid))
            t.setCellWidget(i, 0, on)
            name = QtWidgets.QPushButton(p.get("name", ""), t)
            name.setFlat(True)
            name.setStyleSheet("text-align:left; padding-left:6px;%s"
                               % (" font-weight:bold;" if p.get("active") else ""))
            name.setToolTip("Activate this pass")
            name.clicked.connect(lambda *_a, pid=p["id"]: self._report(self.io.pass_activate, pid))
            t.setCellWidget(i, 1, name)
            cam = QtWidgets.QTableWidgetItem(p.get("camera") or "–")
            cam.setFlags(QtCore.Qt.ItemIsEnabled)
            t.setItem(i, 2, cam)
            lk = QtWidgets.QComboBox(t)
            for lid, ln in looks:
                lk.addItem(ln, lid)
            k = lk.findData(p.get("look"))
            lk.setCurrentIndex(k if k >= 0 else 0)
            lk.setToolTip("Look of this motif (stored in the pass)"
                          if p.get("own_look") else
                          "All passes use the active look until one gets its own -- "
                          "pick a look here to store it in this pass (the others keep theirs)")
            lk.activated.connect(lambda *_a, pid=p["id"], w=lk: self._pass_look(pid, w.currentData()))
            t.setCellWidget(i, 3, lk)
        self._fit_height(len(passes))
        if not passes:
            self.note.setText("Motifs are render passes: create a pass group, one pass per motif "
                              "(camera and look are stored per pass).")
        elif not self.render_state:
            self.note.setText("")

    MAX_ROWS = 6

    def _fit_height(self, n):
        """Table as tall as its rows (at most MAX_ROWS, then scroll)."""
        t = self.table
        rows = max(1, min(n, self.MAX_ROWS))
        rh = t.verticalHeader().defaultSectionSize()
        if n:
            rh = max(rh, max(t.rowHeight(i) for i in range(min(n, self.MAX_ROWS))))
        h = t.horizontalHeader().height() + rows * rh + 2 * t.frameWidth() + 2
        t.setMinimumHeight(h)
        t.setMaximumHeight(h)

    def update_render(self, rs):
        """Progress of Render All (or None)."""
        self.render_state = rs
        running = bool(rs and rs.get("running"))
        self.cancel_btn.setVisible(running)
        self.render_btn.setEnabled(not running and bool((self.state.get("motives") or {}).get("passes")))
        if not rs or not (rs.get("total") or rs.get("note")):
            self.show_btn.hide()
            return
        if running:
            self.note.setText("Rendering %d of %d: %s …" % (rs.get("done", 0) + 1, rs.get("total", 0),
                                                           rs.get("current") or ""))
        else:
            txt = rs.get("note") or ""
            if rs.get("errors"):
                txt += "  Errors: " + "; ".join(rs["errors"])
            self.note.setText("%s  → %s" % (txt, rs.get("folder") or ""))
        self.show_btn.setVisible(bool(rs.get("files")) and not running)

    # ------------------------------------------------------------------
    def _active_pass(self):
        for p in (self.state.get("motives") or {}).get("passes") or ():
            if p.get("active"):
                return p["id"]
        return None

    def _pass_look(self, pid, lid):
        """Store a look in a pass (io.look_assign_pass: without turning it
        on; older io: turn the pass on, then assign)."""
        if hasattr(self.io, "look_assign_pass"):
            self._report(self.io.look_assign_pass, pid, lid)
            return

        def run():
            if self._active_pass() != pid:
                self.io.pass_activate(pid)
            self.io.look_assign(lid)
        self._report(run)

    def _render_all(self):
        try:
            pl = self.io.render_motives_plan()
        except Exception as e:
            self.note.setText("Error: %s" % e)
            return
        jobs = pl.get("jobs") or []
        if not jobs:
            self.note.setText("No passes to render.")
            return
        names = ", ".join(j[1] for j in jobs[:6]) + (" …" if len(jobs) > 6 else "")
        if not self._confirm("Render All Motives",
                             "Render %d motif%s of '%s' with Octane?\n%s\n\nInto: %s\n\n"
                             "Modo is busy while each motif renders (scene render settings)."
                             % (len(jobs), "" if len(jobs) == 1 else "s", pl.get("group"), names,
                                pl.get("folder"))):
            return
        self._report(self.io.render_motives, pl.get("folder"))

    def _reveal(self):
        rs = self.render_state or {}
        folder = rs.get("folder")
        if folder and os.path.isdir(folder):
            self._report(self.io.reveal, folder)
