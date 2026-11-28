# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""0.48.2 Look track: the look sequence as a strip at the bottom of the Light Studio.

Leonard 5.11.: "At the bottom of the Light Studio", before gliding. The model is
the shot timeline of the camera kit: each section of the sequence is a tile
in the colour of its look, over the scene's time; a fade is a wedge
at the left edge of the tile, a cut a line. The red line
is the current frame.

Gestures
    click / drag in a tile          set the frame (scrub)
    drag the left edge              move the start (whole frames)
    drag the edge of the wedge      length of the fade
    double-click                    insert the active look here (fade)
    right-click                     look, cut/fade/glide, curve, remove,
                                    insert look here
    checkbox "On"                   sequence on/off (keys stay)
Each drag is one command (one undo step), only on release.

io:  lookseq_state() -> {"on", "segs": [{look, start, trans, length, ease}],
                         "looks": [(id, name)], "active", "frame", "first", "last", "fps"}
     lookseq_set(segs)      set the whole sequence (studio.lookSeq mode:set)
     lookseq_on(on)
     set_frame(frame)
Testable without Modo (tests/test_looktrack.py).
"""

from PySide6 import QtCore, QtGui, QtWidgets

POLL_MS = 300
HEIGHT = 46
LABEL_W = 64
EDGE_PX = 5
EASES = (("smooth", "Smooth"), ("linear", "Linear"), ("sine", "Sine"))
BLEND = ("fade", "glide")    # transitions with a length (0.48.4: glide)
PALETTE = ("#5b8def", "#e0a03a", "#58b368", "#c9607a", "#8a6fd1", "#3fb3b3",
           "#b38a52", "#7e8a99")


def look_color(look_id):
    return QtGui.QColor(PALETTE[int(look_id) % len(PALETTE)])


# ---------------------------------------------------------------- Geometry (pure)
def x_at(frame, first, last, x0, w):
    span = max(1e-6, float(last) - float(first))
    return x0 + (float(frame) - float(first)) / span * w


def frame_at(x, first, last, x0, w):
    span = float(last) - float(first)
    return float(first) + (float(x) - x0) / max(1e-6, w) * span


def tiles(segs, first, last, x0, w):
    """[(x_start, x_end, x_fade_end)] per section; the first tile starts at
    the beginning of the range, the last one ends at its end."""
    out = []
    n = len(segs)
    for i, s in enumerate(segs):
        a = x_at(first if i == 0 else s["start"], first, last, x0, w)
        b = x_at(segs[i + 1]["start"], first, last, x0, w) if i + 1 < n else x0 + w
        fe = a
        if i > 0 and s.get("trans") in BLEND:
            fe = x_at(s["start"] + float(s.get("length", 0.0)), first, last, x0, w)
        out.append((a, max(a, b), min(max(fe, a), max(a, b))))
    return out


def hit(segs, first, last, x0, w, x, tol=EDGE_PX):
    """("len", i) edge of the wedge, ("start", i) left edge (not the first),
    ("tile", i) inside the tile, ("empty", None) no sequence/outside."""
    t = tiles(segs, first, last, x0, w)
    for i, (a, b, fe) in enumerate(t):
        if i > 0 and segs[i].get("trans") in BLEND and abs(x - fe) <= tol and fe > a + 1:
            return ("len", i)
    for i, (a, b, fe) in enumerate(t):
        if i > 0 and abs(x - a) <= tol:
            return ("start", i)
    for i, (a, b, fe) in enumerate(t):
        if a <= x < b or (i == len(t) - 1 and abs(x - b) < 1e-6):
            return ("tile", i)
    return ("empty", None)


def moved(segs, kind, i, frame):
    """Copy of the sequence after a drag (whole frames, order stays)."""
    out = [dict(s) for s in segs]
    f = float(round(frame))
    if kind == "start" and 0 < i < len(out):
        lo = out[i - 1]["start"] + 1
        hi = out[i + 1]["start"] - 1 if i + 1 < len(out) else f
        out[i]["start"] = max(lo, min(hi, f))
    elif kind == "len" and 0 < i < len(out):
        room = (out[i + 1]["start"] - out[i]["start"]) if i + 1 < len(out) else 1e9
        out[i]["length"] = max(1.0, min(room, f - out[i]["start"]))
        if out[i].get("trans") not in BLEND:
            out[i]["trans"] = "fade"
    return out


def inserted(segs, look, frame, fps=25.0):
    """Insert a look from `frame` on (fade over 1 s; first section: cut)."""
    f = float(round(frame))
    out = [dict(s) for s in segs if round(s["start"]) != f]
    seg = {"look": int(look), "start": f, "trans": "fade" if out else "cut",
           "length": float(round(fps)) if out else 0.0, "ease": "smooth"}
    out.append(seg)
    out.sort(key=lambda s: s["start"])
    return out


# ---------------------------------------------------------------- Widget
class LookTrack(QtWidgets.QWidget):

    def __init__(self, io, parent=None):
        QtWidgets.QWidget.__init__(self, parent)
        self.io = io
        self.st = {"on": False, "segs": [], "looks": [], "active": 0, "frame": 0.0,
                   "first": 0.0, "last": 120.0, "fps": 25.0}
        self._drag = None              # (kind, i, segs preview)
        self.setMinimumHeight(HEIGHT)
        self.setMaximumHeight(HEIGHT + 8)
        self.setMinimumWidth(200)
        self.setMouseTracking(True)
        self.on_box = QtWidgets.QCheckBox("On", self)
        self.on_box.setToolTip("Look sequence on: the looks follow the track over time "
                               "(off: the active look as before; the keys stay)")
        self.on_box.setStyleSheet("QCheckBox { color: #ccc; }")
        self.on_box.move(6, HEIGHT - 20)
        self.on_box.toggled.connect(self._on_toggled)
        self.setToolTip("Look sequence: click = frame, drag a left edge = start, drag the wedge = "
                        "fade length, double-click = active look here, right-click = options")
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()
        self.refresh()

    # ------------------------------------------------------------ State
    def refresh(self):
        if not self.isVisible() or self._drag is not None:
            return
        fn = getattr(self.io, "lookseq_state", None)
        if fn is None:
            return
        try:
            st = fn()
        except Exception:
            return
        if st and st != self.st:
            self.st = st
            self.on_box.blockSignals(True)
            self.on_box.setChecked(bool(st.get("on")))
            self.on_box.setEnabled(bool(st.get("segs")))
            self.on_box.blockSignals(False)
            self.update()

    def _area(self):
        x0 = LABEL_W
        return x0, max(10, self.width() - x0 - 6)

    def _segs(self):
        return self._drag[2] if self._drag is not None else self.st.get("segs", [])

    def _names(self):
        return dict((int(i), n) for i, n in self.st.get("looks", []))

    def _commit(self, segs):
        fn = getattr(self.io, "lookseq_set", None)
        if fn is None:
            return
        try:
            fn(segs)
        except Exception:
            pass
        self.st = dict(self.st, segs=[dict(s) for s in segs])
        self.update()
        QtCore.QTimer.singleShot(60, self.refresh)

    def _set_frame(self, f):
        fn = getattr(self.io, "set_frame", None)
        if fn is None:
            return
        f = float(round(max(self.st["first"], min(self.st["last"], f))))
        try:
            fn(f)
        except Exception:
            return
        self.st = dict(self.st, frame=f)
        self.update()

    def _on_toggled(self, on):
        fn = getattr(self.io, "lookseq_on", None)
        if fn is not None:
            try:
                fn(bool(on))
            except Exception:
                pass
        QtCore.QTimer.singleShot(60, self.refresh)

    # ------------------------------------------------------------ Drawing
    def paintEvent(self, ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.fillRect(self.rect(), QtGui.QColor("#26262a"))
        p.setPen(QtGui.QColor("#9a9aa2"))
        p.drawText(QtCore.QRect(6, 4, LABEL_W - 8, 16), QtCore.Qt.AlignLeft, "Looks")
        x0, w = self._area()
        first, last = self.st["first"], self.st["last"]
        top, h = 4, HEIGHT - 16
        p.fillRect(QtCore.QRectF(x0, top, w, h), QtGui.QColor("#1e1e22"))
        segs = self._segs()
        names = self._names()
        on = bool(self.st.get("on"))
        if not segs:
            p.setPen(QtGui.QColor("#777"))
            p.drawText(QtCore.QRectF(x0 + 8, top, w - 16, h), QtCore.Qt.AlignVCenter,
                       "Double-click: the active look from this frame on")
        tl = tiles(segs, first, last, x0, w)
        for i, (s, (a, b, fe)) in enumerate(zip(segs, tl)):
            c = look_color(s["look"])
            if not on:
                c.setAlpha(110)
            p.fillRect(QtCore.QRectF(a, top, b - a, h), c)
            if i > 0 and fe > a:                      # wedge: from the previous look into this one
                prev = look_color(segs[i - 1]["look"])
                g = QtGui.QLinearGradient(a, 0, fe, 0)
                g.setColorAt(0.0, prev)
                g.setColorAt(1.0, c)
                p.fillRect(QtCore.QRectF(a, top, fe - a, h), QtGui.QBrush(g))
                if s.get("trans") == "glide":        # 0.48.4: lights move -> hatching + arrow
                    p.fillRect(QtCore.QRectF(a, top, fe - a, h),
                               QtGui.QBrush(QtGui.QColor(255, 255, 255, 70), QtCore.Qt.BDiagPattern))
                    p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 200), 1.5))
                    ym = top + h * 0.5
                    p.drawLine(QtCore.QPointF(a + 3, ym), QtCore.QPointF(fe - 3, ym))
                    p.drawLine(QtCore.QPointF(fe - 3, ym), QtCore.QPointF(fe - 8, ym - 4))
                    p.drawLine(QtCore.QPointF(fe - 3, ym), QtCore.QPointF(fe - 8, ym + 4))
                else:
                    p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 160), 1, QtCore.Qt.DashLine))
                    p.drawLine(QtCore.QPointF(a, top + h), QtCore.QPointF(fe, top))
            if i > 0:
                p.setPen(QtGui.QPen(QtGui.QColor("#111"), 1.5))
                p.drawLine(QtCore.QPointF(a, top), QtCore.QPointF(a, top + h))
            p.setPen(QtGui.QColor("#111"))
            label = names.get(int(s["look"]), "Look %d" % s["look"])
            p.drawText(QtCore.QRectF(max(a, fe) + 4, top, max(0.0, b - max(a, fe) - 6), h),
                       QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft, label)
        # ruler and current frame
        p.setPen(QtGui.QColor("#666"))
        span = max(1.0, last - first)
        step = 1
        for cand in (1, 5, 10, 25, 50, 100, 250, 500, 1000):
            if w / (span / cand) >= 40:
                step = cand
                break
        f = int(first // step * step)
        while f <= last:
            x = x_at(f, first, last, x0, w)
            if x >= x0:
                p.drawLine(QtCore.QPointF(x, top + h), QtCore.QPointF(x, top + h + 3))
                p.drawText(QtCore.QRectF(x + 2, top + h, 40, 12), QtCore.Qt.AlignLeft, str(f))
            f += step
        fx = x_at(self.st.get("frame", 0.0), first, last, x0, w)
        if x0 <= fx <= x0 + w:
            p.setPen(QtGui.QPen(QtGui.QColor("#ff5050"), 1.5))
            p.drawLine(QtCore.QPointF(fx, top - 2), QtCore.QPointF(fx, top + h + 2))
        p.end()

    # ------------------------------------------------------------ Gestures
    def _hit(self, x):
        x0, w = self._area()
        return hit(self.st.get("segs", []), self.st["first"], self.st["last"], x0, w, x)

    def _frame(self, x):
        x0, w = self._area()
        return frame_at(x, self.st["first"], self.st["last"], x0, w)

    def mousePressEvent(self, ev):
        x = ev.position().x()
        if x < LABEL_W:
            return
        if ev.button() == QtCore.Qt.RightButton:
            self._menu(ev.globalPosition().toPoint(), x)
            return
        if ev.button() != QtCore.Qt.LeftButton:
            return
        kind, i = self._hit(x)
        if kind in ("start", "len"):
            self._drag = (kind, i, [dict(s) for s in self.st["segs"]])
        else:
            self._drag = ("scrub", None, self.st.get("segs", []))
            self._set_frame(self._frame(x))

    def mouseMoveEvent(self, ev):
        x = ev.position().x()
        if self._drag is None:
            kind, _i = self._hit(x) if x >= LABEL_W else ("empty", None)
            self.setCursor(QtCore.Qt.SizeHorCursor if kind in ("start", "len") else QtCore.Qt.ArrowCursor)
            return
        kind, i, _s = self._drag
        if kind == "scrub":
            self._set_frame(self._frame(x))
            return
        self._drag = (kind, i, moved(self.st["segs"], kind, i, self._frame(x)))
        self.update()

    def mouseReleaseEvent(self, ev):
        if self._drag is None:
            return
        kind, _i, segs = self._drag
        self._drag = None
        if kind in ("start", "len") and segs != self.st.get("segs"):
            self._commit(segs)
        else:
            self.update()

    def mouseDoubleClickEvent(self, ev):
        x = ev.position().x()
        if x < LABEL_W or ev.button() != QtCore.Qt.LeftButton:
            return
        self._drag = None
        self._commit(inserted(self.st.get("segs", []), self.st.get("active", 0), self._frame(x),
                              self.st.get("fps", 25.0)))

    def _menu(self, gpos, x):
        kind, i = self._hit(x)
        f = self._frame(x)
        segs = [dict(s) for s in self.st.get("segs", [])]
        names = self._names()
        m = QtWidgets.QMenu(self)
        add = m.addMenu("Look from frame %d" % round(f))
        for lid, name in self.st.get("looks", []):
            a = add.addAction(name)
            a.triggered.connect(lambda _c=False, lid=lid: self._commit(
                inserted(segs, lid, f, self.st.get("fps", 25.0))))
        if kind in ("tile", "start", "len") and i is not None:
            s = segs[i]
            m.addSeparator()
            ch = m.addMenu("Look of this part (%s)" % names.get(int(s["look"]), s["look"]))
            for lid, name in self.st.get("looks", []):
                a = ch.addAction(name)
                a.setCheckable(True)
                a.setChecked(int(lid) == int(s["look"]))
                a.triggered.connect(lambda _c=False, lid=lid, i=i: self._edit(i, look=int(lid)))
            if i > 0:
                a = m.addAction("Cut")
                a.setCheckable(True)
                a.setChecked(s.get("trans") == "cut")
                a.triggered.connect(lambda _c=False, i=i: self._edit(i, trans="cut", length=0.0))
                a = m.addAction("Fade")
                a.setCheckable(True)
                a.setChecked(s.get("trans") == "fade")
                a.triggered.connect(lambda _c=False, i=i: self._edit(
                    i, trans="fade", length=float(s.get("length") or round(self.st.get("fps", 25.0)))))
                a = m.addAction("Glide")
                a.setToolTip("Lights move from the previous look to this one (versions, else similar "
                             "lights of the same kind); the rest crossfades")
                a.setCheckable(True)
                a.setChecked(s.get("trans") == "glide")
                a.triggered.connect(lambda _c=False, i=i: self._edit(
                    i, trans="glide", length=float(s.get("length") or round(self.st.get("fps", 25.0)))))
                em = m.addMenu("Curve")
                for key, label in EASES:
                    a = em.addAction(label)
                    a.setCheckable(True)
                    a.setChecked(s.get("ease") == key)
                    a.triggered.connect(lambda _c=False, key=key, i=i: self._edit(i, ease=key))
            m.addSeparator()
            a = m.addAction("Remove this part")
            a.triggered.connect(lambda _c=False, i=i: self._commit([x for k, x in enumerate(segs) if k != i]))
        if segs:
            m.addSeparator()
            a = m.addAction("Clear the sequence")
            a.triggered.connect(lambda: self._commit([]))
        m.exec(gpos)

    def _edit(self, i, **kw):
        segs = [dict(s) for s in self.st.get("segs", [])]
        if 0 <= i < len(segs):
            segs[i].update(kw)
            self._commit(segs)

    def shutdown(self):
        try:
            self._timer.stop()
        except Exception:
            pass
