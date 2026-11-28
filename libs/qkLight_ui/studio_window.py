# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Light Studio window (0.27): tidied up, areas can be hidden individually.

    Header       Paint in render · Center on camera · Studio · Refresh
                 | View: light map · Inspector · Mixer
    Middle       light map | Inspector (scrollable, collapsible sections:
                 light or studio, environment)
    Bottom       Mixer, below it the look track (0.48.2)

The window remembers visibility, expanded sections and splitter sizes
(QSettings). No Modo import -- io as for light map/mixer.
"""

from PySide6 import QtCore, QtWidgets

ORG, APP = "qkLight", "LichtStudio"

STYLE = """
#qkHead { background: #2a2a2e; border-bottom: 1px solid #3a3a40; }
#qkHead QToolButton { color: #ddd; background: transparent; border: 1px solid transparent;
    border-radius: 5px; padding: 3px 8px; }
#qkHead QToolButton:hover { background: rgba(255,255,255,25); }
#qkHead QToolButton:checked { background: #3d3d44; border-color: #55555e; }
#qkHead QToolButton#qkPaint:checked { background: #c98a2b; color: #111; border-color: #c98a2b; }
#qkHead QToolButton#qkStudio:checked { background: #4a4030; border-color: #c98a2b; color: #ffd27a; }
#qkHead QLabel { color: #888; }
#qkHead QComboBox { color: #ddd; background: #333338; border: 1px solid #45454c; border-radius: 4px;
    padding: 2px 6px; }
#qkInsp { background: #303034; }
#qkSecHead { color: #eee; background: #38383e; border: none; border-radius: 0;
    text-align: left; padding: 5px 8px; font-weight: bold; }
#qkSecHead:hover { background: #404047; }
#qkEmpty { color: #999; padding: 18px; }
"""


class Section(QtWidgets.QWidget):
    """Section with a clickable header (expand/collapse)."""

    def __init__(self, key, title, body, settings, parent=None):
        QtWidgets.QWidget.__init__(self, parent)
        self.key, self.settings = key, settings
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 1)
        lay.setSpacing(0)
        self.head = QtWidgets.QToolButton(self)
        self.head.setObjectName("qkSecHead")
        self.head.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self.head.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        self.head.setCheckable(True)
        self.title = title
        self.body = body
        lay.addWidget(self.head)
        lay.addWidget(body)
        open_ = _bool(settings.value("sec_" + key, True))
        self.head.setChecked(open_)
        self.head.toggled.connect(self._toggle)
        self._toggle(open_, save=False)

    def _toggle(self, on, save=True):
        self.head.setArrowType(QtCore.Qt.DownArrow if on else QtCore.Qt.RightArrow)
        self.head.setText(self.title)
        self.body.setVisible(on)
        if save:
            self.settings.setValue("sec_" + self.key, bool(on))

    def set_title(self, t):
        self.title = t
        self.head.setText(t)


def _bool(v):
    if isinstance(v, str):
        return v.lower() in ("1", "true", "yes")
    return bool(v)


_WINDOWS = []      # 0.35.4: open light editors (for "Edit in light editor")


def focus_scrim():
    """Bring the visible light editor to the front (the light map edits
    the lamps). False if none is open."""
    alive = []
    for w in _WINDOWS:
        try:
            w.isVisible()
            alive.append(w)
        except Exception:
            continue
    _WINDOWS[:] = alive
    vis = [w for w in alive if w.isVisible()]
    if not vis:
        return False
    w = vis[-1]
    try:
        w.map.setFocus()                          # 0.41.2: gradient in the light map
        top = w.window()
        top.raise_()
        top.activateWindow()
    except Exception:
        pass
    return True


class StudioWindow(QtWidgets.QWidget):

    def __init__(self, io, parent=None):
        QtWidgets.QWidget.__init__(self, parent)
        _WINDOWS.append(self)
        from qkLight_ui import lightmap as LM
        from qkLight_ui import light_panel as LP
        from qkLight_ui import studio_panel as SP
        self.io = io
        self.settings = QtCore.QSettings(ORG, APP)
        self.setStyleSheet(STYLE)

        # ---------------------------------------------------- areas
        self.map = LM.LightMap(io, self)
        self.map.chips = False
        self.plan = None                              # 0.44.4: top view
        if getattr(io, "plan_state", None) is not None:
            try:
                from qkLight_ui import planview as PV
                self.plan = PV.PlanView(io, self)
            except Exception:
                self.plan = None
        self.light_panel = LP.LightPanel(io)
        self.studio = SP.StudioPanel(io)

        insp_inner = QtWidgets.QWidget()
        insp_inner.setObjectName("qkInsp")
        il = QtWidgets.QVBoxLayout(insp_inner)
        il.setContentsMargins(0, 0, 0, 0)
        il.setSpacing(0)
        self.empty = QtWidgets.QLabel("No light selected.\n\nClick a light in the Dome View, the Mixer "
                                      "or the Octane render.")
        self.empty.setObjectName("qkEmpty")
        self.empty.setWordWrap(True)
        self.empty.setAlignment(QtCore.Qt.AlignTop | QtCore.Qt.AlignLeft)
        self.sec_light = Section("licht", "Light", self.light_panel, self.settings)
        self.sec_studio = Section("studio", "Studio", self.studio, self.settings)
        from qkLight_ui.env_panel import EnvPanel
        self.env = EnvPanel(io)                      # 0.35.11: environment (HDR)
        self.sec_env = Section("umgebung", "Environment (HDR)", self.env, self.settings)
        for w in (self.empty, self.sec_light, self.sec_studio, self.sec_env):
            il.addWidget(w)
        il.addStretch(1)
        self.insp = QtWidgets.QScrollArea(self)
        self.insp.setWidgetResizable(True)
        self.insp.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.insp.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.insp.setWidget(insp_inner)
        self.insp.setMinimumWidth(280)

        self.mixer = None
        try:
            from qkLight_ui import mixer as MX
            self.mixer = MX.MixerWidget(io, self)
            if getattr(self.mixer, "sync_btn", None) is not None:
                self.mixer.sync_btn.setVisible(False)      # lives in the header
        except Exception:
            self.mixer = None

        self.hsplit = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        self.hsplit.addWidget(self.map)
        if self.plan is not None:
            self.hsplit.addWidget(self.plan)
        self.hsplit.addWidget(self.insp)
        n = self.hsplit.count()
        for i in range(n):
            self.hsplit.setStretchFactor(i, 1 if i == n - 1 else 3)
        self.hsplit.setChildrenCollapsible(False)
        self.vsplit = QtWidgets.QSplitter(QtCore.Qt.Vertical)
        self.vsplit.addWidget(self.hsplit)
        if self.mixer is not None:
            self.vsplit.addWidget(self.mixer)
        self.vsplit.setStretchFactor(0, 3)
        self.vsplit.setStretchFactor(1, 1)
        self.vsplit.setChildrenCollapsible(False)
        # 0.48.2: look track at the bottom (Leonard: "at the bottom of Light Studio")
        self.track = None
        if getattr(io, "lookseq_state", None) is not None:
            try:
                from qkLight_ui import looktrack as LT
                self.track = LT.LookTrack(io, self)
            except Exception:
                self.track = None

        # ---------------------------------------------------- header
        head = QtWidgets.QFrame(self)
        head.setObjectName("qkHead")
        hl = QtWidgets.QHBoxLayout(head)
        hl.setContentsMargins(6, 4, 6, 4)
        hl.setSpacing(4)

        def tb(text, tip, checkable=True, name=None):
            b = QtWidgets.QToolButton(head)
            b.setText(text)
            b.setToolTip(tip)
            b.setCheckable(checkable)
            if name:
                b.setObjectName(name)
            hl.addWidget(b)
            return b

        self.paint_btn = tb("✎ Paint",
                            "Toolbar in the Octane render view: Select, Scrim (with lamps, gradients and "
                            "flags), Illuminate, Spot, Flag, Shadow, Backdrop. Right-click "
                            "a light for color, type and Octane settings.",
                            name="qkPaint")
        self.paint_btn.toggled.connect(self._paint_toggled)
        self.cam_btn = tb("⌖ Camera", "Center the Dome View on the view direction of the render camera")
        self.cam_btn.setChecked(self.map.center_cam)
        self.cam_btn.toggled.connect(self.map.set_center_cam)
        self.studio_btn = tb("☀  Studio", "Edit the studio gradient and the backdrop in the Inspector",
                             name="qkStudio")
        self.studio_btn.toggled.connect(self._studio_toggled)
        sync = tb("⟳", "Refresh Studio: repair lights, apply Solo/Mute, re-bake",
                  checkable=False)
        sync.clicked.connect(self._sync)
        # 0.35.2: options for new lights (as in the popover)
        self.new_box = None
        if getattr(self.io, "new_light_options", None) is not None:
            sep = QtWidgets.QFrame(head)
            sep.setFrameShape(QtWidgets.QFrame.VLine)
            sep.setStyleSheet("color: #444;")
            hl.addWidget(sep)
            self.new_type = QtWidgets.QComboBox(head)
            self.new_type.setToolTip("Type of new lights (render tools, Add Light)")
            self.new_type.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToContents)
            hl.addWidget(self.new_type)
            self.new_type.activated.connect(lambda i: self._new_set(typ=self.new_type.itemData(i)))
            self.new_box = True
            # 0.41.5: tools -- a click in the light map places the light
            self.add_btn = tb("＋ Add", "Add a light of this type: then click in the Dome View "
                              "(direction). Esc cancels.")
            self.add_btn.clicked.connect(lambda on: self._arm("light" if on else None))
            self.map.add_listeners = [self._armed]
        hl.addStretch(1)
        self.view_btns = {}
        for key, text, tip in (("map", "Dome", "Show/hide the Dome View"),
                               ("plan", "Plan", "Show/hide the Plan View -- top view: products, cameras, lights "
                                "and their pivots; drag a light or its pivot, Alt+wheel = height"),
                               ("insp", "Inspector", "Show/hide the Inspector: settings of the selected light"),
                               ("mixer", "Mixer", "Show/hide the Mixer: all lights as a list with levels"),
                               ("track", "Looks", "Show/hide the look track: looks over time with cuts "
                                "and crossfades (look sequence)")):
            b = tb(text, tip)
            b.setChecked(_bool(self.settings.value("show_" + key, key != "plan")))
            b.toggled.connect(lambda on, k=key: self._show(k, on))
            self.view_btns[key] = b
        if self.mixer is None:
            self.view_btns["mixer"].setVisible(False)
        if self.plan is None:
            self.view_btns["plan"].setVisible(False)
        if self.track is None:
            self.view_btns["track"].setVisible(False)

        # 0.46.1 (Leonard: "the Light Studio window can be narrower now"):
        # short texts; if the window is narrower than the header, symbols only
        self.head = head
        self._labels = {self.paint_btn: ("✎ Paint", "✎"), self.cam_btn: ("⌖ Camera", "⌖"),
                        self.view_btns["map"]: ("Dome", "◒"), self.view_btns["plan"]: ("Plan", "▦"),
                        self.view_btns["insp"]: ("Inspector", "☰"), self.view_btns["mixer"]: ("Mixer", "▤"),
                        self.view_btns["track"]: ("Looks", "⏱")}
        if self.new_box:
            self._labels[self.add_btn] = ("＋ Add", "＋")
        self._compact = False
        self._full_w = None
        # the header should not keep the window wide: minimum width =
        # narrow form, above that resizeEvent decides (set_compact)
        head.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        self.set_compact(True)
        head.setMinimumWidth(head.sizeHint().width())
        head.setMinimumHeight(head.sizeHint().height())
        self.set_compact(False)

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(head)
        lay.addWidget(self.vsplit, 1)
        if self.track is not None:
            lay.addWidget(self.track)

        # ---------------------------------------------------- state
        hs = self.settings.value(self._hsplit_key())
        vs = self.settings.value("vsplit")
        if hs is not None:
            self.hsplit.restoreState(hs)
        else:
            self.hsplit.setSizes([720, 520, 320] if self.plan is not None else [720, 320])
        if vs is not None:
            self.vsplit.restoreState(vs)
        else:
            self.vsplit.setSizes([400, 180])
        self.hsplit.splitterMoved.connect(lambda *_a: self.settings.setValue(self._hsplit_key(),
                                                                             self.hsplit.saveState()))
        self.vsplit.splitterMoved.connect(lambda *_a: self.settings.setValue("vsplit", self.vsplit.saveState()))
        for k, b in self.view_btns.items():
            self._show(k, b.isChecked(), save=False)

        self.map.listeners.append(self._lights)
        self.map.studio_listeners.append(self._studio)
        self._studio(self.map.studio, self.map.studio_selected)
        self._lights(self.map.lights)

        self._paint_sync = QtCore.QTimer(self)
        self._paint_sync.setInterval(800)
        self._paint_sync.timeout.connect(self._paint_refresh)
        self._paint_sync.start()
        self._paint_refresh()

    # ------------------------------------------------------------ narrow
    COMPACT_TEXT = {"studio": "☀"}

    def _studio_label(self):
        try:
            return self.map.studio_text()
        except Exception:
            return "☀ Studio"

    def set_compact(self, on):
        """0.46.1: header with symbols only (text in the tooltip)."""
        on = bool(on)
        self._compact = on
        for b, (full, short) in self._labels.items():
            b.setText(short if on else full)
        full = self._studio_label()
        self.studio_btn.setText("☀" if on else full)
        self.studio_btn.setToolTip("Edit the studio gradient and the backdrop in the Inspector" +
                                   ((" -- " + full) if on else ""))

    def _full_width(self):
        if self._full_w is None:
            was = self._compact
            self.set_compact(False)
            self._full_w = self.head.sizeHint().width()
            self.set_compact(was)
        return self._full_w

    def resizeEvent(self, ev):
        QtWidgets.QWidget.resizeEvent(self, ev)
        want = self.width() < self._full_width()
        if want != self._compact:
            self.set_compact(want)

    # ------------------------------------------------------------ view
    def _hsplit_key(self):
        """0.44.4: with Plan View three areas -- own key so that an
        old state with two areas does not come back wrongly."""
        return "hsplit3" if self.plan is not None else "hsplit"

    def _show(self, key, on, save=True):
        if key == "map":
            self.map.setVisible(on)
        elif key == "plan" and self.plan is not None:
            self.plan.setVisible(on)
            if on:
                self.plan.refresh(force=True)
        elif key == "insp":
            self.insp.setVisible(on)
        elif key == "mixer" and self.mixer is not None:
            self.mixer.setVisible(on)
        elif key == "track":
            if self.track is not None:
                self.track.setVisible(on)
                if on:
                    self.track.refresh()
            if save:
                self.settings.setValue("show_" + key, bool(on))
            return
        self.hsplit.setVisible(self.map.isVisibleTo(self) or self.insp.isVisibleTo(self)
                               or (self.plan is not None and self.plan.isVisibleTo(self))
                               or not (self.mixer is not None and self.mixer.isVisibleTo(self)))
        if save:
            self.settings.setValue("show_" + key, bool(on))

    # ------------------------------------------------------------ Inspector
    def _lights(self, lights):
        sel = next((L for L in lights if L.get("selected")), None)
        if sel is None and self.light_panel.light is not None:
            sel = next((L for L in lights if L.get("id") == self.light_panel.light.get("id")), None)
        self.light_panel.set_light(sel)
        self._update_insp(sel)

    def _update_insp(self, sel=None):
        studio = self.map.studio_selected
        if sel is None and not studio:
            sel = self.light_panel.light
        self.sec_studio.setVisible(studio)
        self.sec_light.setVisible(not studio and sel is not None)
        self.empty.setVisible(not studio and sel is None)
        if sel is not None and not studio:
            self.sec_light.set_title(sel.get("name", "Light"))

    def _studio(self, state, selected):
        self.studio.set_state(state)
        st = state or {}
        self.studio_btn.setVisible(bool(st.get("exists", True)))
        self._full_w = None                         # studio text changes the width
        if self._compact:
            self.set_compact(True)
        else:
            try:
                self.studio_btn.setText(self.map.studio_text())
            except Exception:
                pass
        if self.studio_btn.isChecked() != bool(selected):
            self.studio_btn.blockSignals(True)
            self.studio_btn.setChecked(bool(selected))
            self.studio_btn.blockSignals(False)
        self._update_insp()

    def _studio_toggled(self, on):
        self.map.select_studio(on)
        if on and not self.view_btns["insp"].isChecked():
            self.view_btns["insp"].setChecked(True)

    # ------------------------------------------------------------ header
    def _sync(self):
        fn = getattr(self.io, "sync", None)
        if fn is not None:
            try:
                fn()
            except Exception:
                pass
        self.map.refresh(force=True)

    def _paint_toggled(self, on):
        fn = getattr(self.io, "octane_paint", None)
        if fn is not None:
            try:
                fn(bool(on))
            except Exception:
                pass

    def _arm(self, kind):
        if kind and not self.view_btns["map"].isChecked():
            self.view_btns["map"].setChecked(True)
        self.map.arm_add(kind, self.new_type.currentData() if kind == "light" else None)

    def _armed(self, kind):
        self.add_btn.blockSignals(True)
        self.add_btn.setChecked(kind == "light")
        self.add_btn.blockSignals(False)

    def _new_set(self, **kw):
        try:
            self._new_show(self.io.new_light_options(**kw))
        except Exception:
            pass

    def _new_show(self, o):
        combo, items, cur = self.new_type, o["types"], o["type"]
        combo.blockSignals(True)
        if combo.count() != len(items):
            combo.clear()
            for name, label in items:
                combo.addItem(label, name)
        i = combo.findData(cur)
        if i >= 0 and i != combo.currentIndex():
            combo.setCurrentIndex(i)
        combo.blockSignals(False)

    def _paint_refresh(self):
        if not self.isVisible():
            return                       # 0.35.14: hidden/closed -> do not query
        self._pn = getattr(self, "_pn", 0) + 1
        try:
            if self.sec_env.head.isChecked() and self._pn % 3 == 0:
                self.env.refresh()
        except Exception:
            pass
        if self.new_box and not self.new_type.view().isVisible():
            try:
                self._new_show(self.io.new_light_options())
            except Exception:
                pass
        fn = getattr(self.io, "octane_paint", None)
        if fn is None:
            self.paint_btn.setVisible(False)
            return
        try:
            on = bool(fn())
        except Exception:
            return
        if on != self.paint_btn.isChecked():
            self.paint_btn.blockSignals(True)
            self.paint_btn.setChecked(on)
            self.paint_btn.blockSignals(False)

    def shutdown(self):
        try:
            self.settings.setValue(self._hsplit_key(), self.hsplit.saveState())
            self.settings.setValue("vsplit", self.vsplit.saveState())
        except Exception:
            pass
        self.map.shutdown()
        if self.plan is not None:
            try:
                self.plan.shutdown()
            except Exception:
                pass
        if self.mixer is not None:
            try:
                self.mixer.shutdown()
            except Exception:
                pass
        if self.track is not None:
            self.track.shutdown()

    def sizeHint(self):
        return QtCore.QSize(1080, 620)
