# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""0.44.4.7 Profile ramp (Qt): small field above the Octane render image.

Leonard: "how steeply the gradient falls off, plus presets left->right,
right->left, symmetric; for the spot the spot brightness and the falloff" --
chosen: a small ramp with handles and preset buttons.

Gradient (linear lamp)           Spot
    ● 50 % point  -> size           ● core  -> slHardness
    ○ 10 % point  -> soft           ○ edge  -> slBeam
    ■ end         -> slSpotMix      ▲ level (up/down) -> EV
    ▶ ◀ ◆  ltr / rtl / sym          Flat / Fresnel / Hard
Wheel over the curve: steeper/softer (gradient: size, spot: hardness).

Drag = one undo step (io.live_begin/live_end, refire): exactly ONE command
name per handle (lamp: io.ramp_lamp = studio.spotEdit, end: io.ramp_floor
= studio.set, spot: io.ramp_spot = studio.octaneSet). Sending happens only in the
open block (io.live_pending() False), at most every LIVE_MS; on
release the final value. Esc restores the start values.

io must provide:  ramp_state() -> dict (see qkLight_lx.mixer_io.ModoIO)
                 ramp_lamp(id, index, lamp, live)  ramp_floor(id, floor, live)
                 ramp_spot(id, what, value, live)
                 optional: ramp_sig(), live_begin(), live_pending(), live_end()
Maths in qkCore.ramp (tested without Qt); fake-io tests: tests/test_ramp_panel.py.
"""

import copy
import time

from PySide6 import QtCore, QtGui, QtWidgets

from qkCore import ramp as RP

W, H = 224, 70
LIVE_MS = 60                      # at most ~16 live steps/s
WHEEL_IDLE_MS = 250               # wheel gesture ends after this pause (one undo step)
HIT_PX = 7.0
CURVE = (18.0, 22.0, W - 26.0, 26.0)      # x, y, w, h of the curve
LEVEL_X = 9.0                     # column of the level handle (spot)
BTN_H = 14.0

GRAD_BUTTONS = (("round", "●", "Round lamp: bright in the middle, falling off to all sides"),
                ("ltr", "▶", "Bright at the left end of the image, falling off to the right"),
                ("rtl", "◀", "Bright at the right end of the image, falling off to the left"),
                ("sym", "◆", "Bright in the middle, falling off to both ends"))
SPOT_TIPS = {"flat": "Flat: even pool with a short soft edge (hardness 0.85)",
             "fresnel": "Fresnel: soft pool with a long falloff (hardness 0.25)",
             "hard": "Hard: crisp edge (hardness 0.97)"}
LAMP_TIPS = {"soft": "Soft: long soft edge (edge 3.0×)",                 # 0.44.4.9: round lamp
             "fresnel": "Fresnel: medium edge (1.8×)",
             "hard": "Hard: crisp edge (1.15×)",
             "ltr": "Make this lamp a gradient (L)"}
HANDLE_TIPS = {"half": "50 % point – drag: how far the gradient reaches · wheel: steeper/softer",
               "tail": "10 % point – drag: how soft the falloff runs out",
               "floor": "End brightness – drag up/down (how dark the gradient gets)",
               "core": "Core – drag: hardness (full brightness up to here) · wheel: harder/softer",
               "edge": "Edge – drag: beam angle",
               "level": "Level – drag up/down: spot brightness (EV)"}
SPOT_WHAT = {"core": "hardness", "edge": "beam", "level": "ev"}

COL_BG = QtGui.QColor(20, 20, 22, 205)
COL_TXT = QtGui.QColor(235, 235, 235, 220)
COL_DIM = QtGui.QColor(200, 200, 200, 140)
COL_CURVE = QtGui.QColor(255, 220, 140, 240)
COL_FILL = QtGui.QColor(255, 220, 140, 45)
COL_HOT = QtGui.QColor(120, 200, 255)
COL_ON = QtGui.QColor(201, 138, 43)


class RampPanel(QtWidgets.QWidget):

    def __init__(self, io, parent=None, flags=None):
        if flags is None:
            QtWidgets.QWidget.__init__(self, parent)
        else:
            QtWidgets.QWidget.__init__(self, parent, flags)
        self.io = io
        self.st = {"kind": None}
        self._sig = None
        self._has_sig = False
        self.drag = None
        self.hover = None
        self.status = ""
        self.after = None             # optional: after every change (redraw render image)
        self._live = False
        self._wheel = False
        self.setFixedSize(W, H)
        self.setMouseTracking(True)
        self.wheel_timer = QtCore.QTimer(self)
        self.wheel_timer.setSingleShot(True)
        self.wheel_timer.timeout.connect(self._wheel_flush)

    # ------------------------------------------------------------ Data
    def kind(self):
        return (self.st or {}).get("kind")

    def busy(self):
        return self.drag is not None or self._wheel

    def refresh(self, force=False):
        """Re-read state (not during drag/wheel). True = changed."""
        if self.busy():
            return False
        sig_fn = getattr(self.io, "ramp_sig", None)
        sig = None
        if sig_fn is not None:
            try:
                sig = sig_fn()
            except Exception:
                sig = None
            if not force and self._has_sig and sig == self._sig:
                return False
        err = None
        try:
            st = self.io.ramp_state() or {"kind": None}
        except Exception as e:
            st, err = {"kind": None}, "Error: %s" % e
        self._sig, self._has_sig = sig, sig_fn is not None
        changed = st != self.st
        if changed and st.get("id") != (self.st or {}).get("id"):
            self.status = ""                         # different light: drop old message
        if err:
            self.status = err
        self.st = st
        if changed:
            self.update()
        return changed

    def _call(self, fn, *a):
        try:
            fn(*a)
            return True
        except Exception as e:
            self.status = "Error: %s" % e
            self.update()
            return False

    def _changed(self):
        if self.after is not None:
            try:
                self.after()
            except Exception:
                pass

    # ------------------------------------------------------------ Mapping
    def axis(self):
        """((t0, t1), flip) of the x axis -- frozen during a drag."""
        if self.drag is not None:
            return self.drag["axis"], self.drag["flip"]
        st = self.st
        if self.kind() == "gradient":
            return RP.gradient_axis(st["lamp"]), RP.ramp_flip(st["lamp"], st.get("ends"), st.get("xsign", 1.0))
        if self.kind() == "spot":
            return RP.spot_axis(st["beam"]), False
        return (0.0, 1.0), False

    def to_px(self, t, v):
        (t0, t1), flip = self.axis()
        x, y, w, h = CURVE
        k = (float(t) - t0) / max(t1 - t0, 1e-9)
        if flip:
            k = 1.0 - k
        k = min(max(k, -0.02), 1.02)
        return x + k * w, y + h - min(max(float(v), 0.0), 1.0) * h

    def from_px(self, px):
        (t0, t1), flip = self.axis()
        x, _y, w, _h = CURVE
        k = (float(px) - x) / w
        if flip:
            k = 1.0 - k
        return t0 + k * (t1 - t0)

    def value_at_py(self, py):
        _x, y, _w, h = CURVE
        return (y + h - float(py)) / h

    def profile(self):
        st, ax = self.st, self.axis()[0]
        if self.kind() == "gradient":
            return RP.gradient_profile(st["lamp"], st["floor"], axis=ax)
        if self.kind() == "spot":
            return RP.spot_profile(st["beam"], st["hardness"], axis=ax)
        return []

    def handle_points(self):
        """{name: (px, py)} of the handles."""
        st, ax = self.st, self.axis()[0]
        if self.kind() == "gradient":
            h = RP.gradient_handles(st["lamp"], st["floor"], axis=ax)
            return {k: self.to_px(*h[k]) for k in ("half", "tail", "floor")}
        if self.kind() == "spot":
            h = RP.spot_handles(st["beam"], st["hardness"])
            out = {k: self.to_px(*h[k]) for k in ("core", "edge")}
            out["level"] = (LEVEL_X, CURVE[1] + CURVE[3] * 0.5)
            return out
        return {}

    def handle_at(self, px, py):
        best = None
        for k, (hx, hy) in self.handle_points().items():
            d = ((hx - px) ** 2 + (hy - py) ** 2) ** 0.5
            if d <= HIT_PX and (best is None or d < best[0]):
                best = (d, k)
        return best[1] if best else None

    def preset_rects(self):
        """[(key, label, QRectF)] of the preset buttons, top right."""
        if self.kind() == "gradient" and RP.is_round((self.st or {}).get("lamp") or {}):
            # 0.44.4.9: round lamp -- hardness of the edge, ▶ turns it into a gradient
            items = [(k, label) for k, label, _v in RP.LAMP_HARD_PRESETS] + [("ltr", "▶")]
            widths = [34.0, 46.0, 34.0, 20.0]
        elif self.kind() == "gradient":
            items = [(k, sym) for k, sym, _t in GRAD_BUTTONS]
            widths = [20.0] * len(items)
        elif self.kind() == "spot":
            items = [(k, label) for k, label, _h in RP.SPOT_PRESETS]
            widths = [34.0, 46.0, 34.0]
        else:
            return []
        out, x = [], W - 6.0
        for (k, label), w in reversed(list(zip(items, widths))):
            x -= w
            out.append((k, label, QtCore.QRectF(x, 4.0, w, BTN_H)))
            x -= 3.0
        return out[::-1]

    def active_preset(self):
        st = self.st
        if self.kind() == "gradient":
            return RP.preset_of(st["lamp"], st.get("ends"), st.get("xsign", 1.0))
        if self.kind() == "spot":
            return RP.spot_preset_of(st["hardness"])
        return None

    def readout(self):
        st = self.st
        if self.status:
            return self.status
        if self.kind() == "gradient":
            return RP.gradient_readout(st["lamp"], st["floor"])
        if self.kind() == "spot":
            return RP.spot_readout(st["beam"], st["hardness"], st["ev"])
        return "Select a gradient or a spot"

    # ------------------------------------------------------------ Send
    def _send(self, handle, live):
        st = self.st
        if self.kind() == "gradient":
            if handle == "floor":
                return self._call(self.io.ramp_floor, st["id"], st["floor"], live)
            return self._call(self.io.ramp_lamp, st["id"], st["index"], st["lamp"], live)
        if self.kind() == "spot":
            what = SPOT_WHAT[handle]
            return self._call(self.io.ramp_spot, st["id"], what, st[what], live)
        return False

    def apply_preset(self, key):
        st = self.st
        if self.kind() == "gradient":
            lamp = RP.preset_lamp(st["lamp"], key, st.get("ends"), st.get("xsign", 1.0))
            ok = self._call(self.io.ramp_lamp, st["id"], st["index"], lamp, False)
        elif self.kind() == "spot":
            ok = self._call(self.io.ramp_spot, st["id"], "hardness", RP.spot_preset(key), False)
        else:
            return False
        self.refresh(force=True)
        self._changed()
        return ok

    def _live_begin(self):
        if self._live:
            return
        fn = getattr(self.io, "live_begin", None)
        if fn:
            self._call(fn)
        self._live = True

    def _live_pending(self):
        fn = getattr(self.io, "live_pending", None)
        if fn is None:
            return False
        try:
            return bool(fn())
        except Exception:
            return False

    def _live_end(self):
        if not self._live:
            return
        self._live = False
        fn = getattr(self.io, "live_end", None)
        if fn:
            self._call(fn)

    # ------------------------------------------------------------ Drag
    def _apply_drag(self, px, py):
        d, st = self.drag, self.st
        h = d["h"]
        if self.kind() == "gradient":
            lamp = st["lamp"]
            if h == "half":
                lamp.update(RP.drag_half(lamp, self.from_px(px)))
            elif h == "tail":
                lamp.update(RP.drag_tail(lamp, self.from_px(px)))
            else:
                st["floor"] = RP.drag_floor(self.value_at_py(py))
        elif self.kind() == "spot":
            if h == "core":
                st["hardness"] = RP.drag_core(st["beam"], self.from_px(px))
            elif h == "edge":
                st["beam"] = RP.drag_edge(self.from_px(px))
            else:
                st["ev"] = RP.drag_level(d["st0"]["ev"], py - d["y0"])

    def mousePressEvent(self, e):
        if e.button() != QtCore.Qt.LeftButton or self.kind() is None:
            return
        px, py = e.position().x(), e.position().y()
        for key, _label, r in self.preset_rects():
            if r.contains(QtCore.QPointF(px, py)):
                self.apply_preset(key)
                return
        h = self.handle_at(px, py)
        if h is None:
            return
        ax, flip = self.axis()
        self.drag = {"h": h, "axis": ax, "flip": flip, "st0": copy.deepcopy(self.st), "t": 0.0,
                     "moved": False, "sent": False, "y0": py}
        self.status = ""
        self.update()

    def mouseMoveEvent(self, e):
        px, py = e.position().x(), e.position().y()
        d = self.drag
        if d is None:
            self._hover(px, py)
            return
        self._apply_drag(px, py)
        d["moved"] = True
        now = time.monotonic()
        if now - d["t"] >= LIVE_MS / 1000.0:
            self._live_begin()
            if not self._live_pending():             # send only inside the open refire block
                d["t"] = now
                d["sent"] = self._send(d["h"], True) or d["sent"]
        self.update()

    def mouseReleaseEvent(self, e):
        d, self.drag = self.drag, None
        if d is None:
            return
        if d["moved"]:
            self._send(d["h"], False)                # final value still inside the block
        self._live_end()
        self.refresh(force=True)
        if d["moved"]:
            self._changed()

    def cancel(self):
        """Esc during a drag: restore start values (in the same undo step)."""
        d = self.drag
        if d is None:
            return False
        self.drag = None
        self.st = d["st0"]
        if d["sent"]:
            self._send(d["h"], False)
        self._live_end()
        self.status = "Cancelled"
        self.update()
        self._changed()
        return True

    def keyPressEvent(self, e):
        if e.key() == QtCore.Qt.Key_Escape and self.cancel():
            return
        QtWidgets.QWidget.keyPressEvent(self, e)

    def _hover(self, px, py):
        h = self.handle_at(px, py)
        tip = HANDLE_TIPS.get(h, "")
        cur = QtCore.Qt.ArrowCursor
        if h in ("floor", "level"):
            cur = QtCore.Qt.SizeVerCursor
        elif h is not None:
            cur = QtCore.Qt.SizeHorCursor
        else:
            for key, _label, r in self.preset_rects():
                if r.contains(QtCore.QPointF(px, py)):
                    if self.kind() == "gradient" and RP.is_round((self.st or {}).get("lamp") or {}):
                        tip = LAMP_TIPS.get(key, "")
                    else:
                        tip = dict((k, t) for k, _s, t in GRAD_BUTTONS).get(key) or SPOT_TIPS.get(key, "")
                    cur = QtCore.Qt.PointingHandCursor
        if h != self.hover:
            self.hover = h
            self.update()
        self.setCursor(cur)
        self.setToolTip(tip)

    def leaveEvent(self, _e):
        if self.hover is not None:
            self.hover = None
            self.update()

    # ------------------------------------------------------------ Wheel
    def wheelEvent(self, e):
        steps = (e.angleDelta().y() or e.angleDelta().x()) / 120.0
        x, y, w, h = CURVE
        p = e.position()
        if not steps or self.kind() is None or self.drag is not None or \
                not QtCore.QRectF(x - 4, y - 4, w + 8, h + 8).contains(p):
            e.ignore()
            return
        st = self.st
        if self.kind() == "gradient":
            st["lamp"].update(RP.wheel_size(st["lamp"], steps))
        else:
            st["hardness"] = RP.wheel_hardness(st["hardness"], steps)
        self._wheel = True
        self.wheel_timer.start(WHEEL_IDLE_MS)
        self.update()
        e.accept()

    def _wheel_flush(self):
        if not self._wheel:
            return
        self._wheel = False
        self._send("half" if self.kind() == "gradient" else "core", False)
        self.refresh(force=True)
        self._changed()

    # ------------------------------------------------------------ Paint
    def paintEvent(self, _e):
        p = QtGui.QPainter(self)
        try:
            p.setRenderHint(QtGui.QPainter.Antialiasing, True)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(COL_BG)
            p.drawRoundedRect(QtCore.QRectF(0.5, 0.5, W - 1.0, H - 1.0), 6, 6)
            f = p.font()
            f.setPixelSize(11)
            f.setBold(True)
            p.setFont(f)
            p.setPen(COL_TXT)
            title = {"gradient": "Gradient", "spot": "Spot"}.get(self.kind(), "Ramp")
            if self.kind() == "gradient":                    # 0.44.4.8: lamp n (round/gradient)
                lp = (self.st or {}).get("lamp") or {}
                n = int((self.st or {}).get("index", 0)) + 1
                title = ("Lamp %d" % n) if RP.is_round(lp) else ("Gradient %d" % n if n > 1 else "Gradient")
            p.drawText(QtCore.QRectF(8, 3, 90, BTN_H + 2), QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, title)
            f.setBold(False)
            f.setPixelSize(10)
            p.setFont(f)
            if self.kind() is not None:
                self._paint_buttons(p)
                self._paint_curve(p)
                self._paint_handles(p)
            p.setPen(QtGui.QColor(255, 200, 90) if self.status else COL_DIM)
            fm = QtGui.QFontMetrics(f)
            txt = fm.elidedText(self.readout(), QtCore.Qt.ElideRight, int(W - 16))
            p.drawText(QtCore.QRectF(8, H - 17, W - 16, 14), QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, txt)
        finally:
            p.end()

    def _paint_buttons(self, p):
        on = self.active_preset()
        for key, label, r in self.preset_rects():
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(COL_ON if key == on else QtGui.QColor(255, 255, 255, 28))
            p.drawRoundedRect(r, 3, 3)
            p.setPen(QtGui.QColor(17, 17, 17) if key == on else COL_TXT)
            p.drawText(r, QtCore.Qt.AlignCenter, label)

    def _paint_curve(self, p):
        x, y, w, h = CURVE
        p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 35), 1.0, QtCore.Qt.DotLine))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawLine(QtCore.QPointF(x, y), QtCore.QPointF(x + w, y))
        p.drawLine(QtCore.QPointF(x, y + h), QtCore.QPointF(x + w, y + h))
        pts = [QtCore.QPointF(*self.to_px(t, v)) for t, v in self.profile()]
        if len(pts) < 2:
            return
        poly = QtGui.QPolygonF(pts + [QtCore.QPointF(pts[-1].x(), y + h), QtCore.QPointF(pts[0].x(), y + h)])
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(COL_FILL)
        p.drawPolygon(poly)
        p.setPen(QtGui.QPen(COL_CURVE, 1.6))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawPolyline(QtGui.QPolygonF(pts))
        if self.kind() == "gradient":                    # end as dashed line
            fy = self.to_px(0.0, self.st["floor"])[1]
            p.setPen(QtGui.QPen(QtGui.QColor(255, 220, 140, 110), 1.0, QtCore.Qt.DashLine))
            p.drawLine(QtCore.QPointF(x, fy), QtCore.QPointF(x + w, fy))

    def _paint_handles(self, p):
        hot = self.drag["h"] if self.drag is not None else self.hover
        for k, (hx, hy) in self.handle_points().items():
            col = COL_HOT if k == hot else COL_CURVE
            p.setPen(QtGui.QPen(QtGui.QColor(20, 20, 20, 230), 1.0))
            c = QtCore.QPointF(hx, hy)
            if k in ("half", "core"):
                p.setBrush(col)
                p.drawEllipse(c, 4.5, 4.5)
            elif k in ("tail", "edge"):
                p.setBrush(QtGui.QColor(20, 20, 22, 230))
                p.setPen(QtGui.QPen(col, 1.6))
                p.drawEllipse(c, 4.0, 4.0)
            elif k == "floor":
                p.setBrush(col)
                p.drawRect(QtCore.QRectF(hx - 4.0, hy - 4.0, 8.0, 8.0))
            else:                                        # level: arrow up/down
                p.setBrush(col)
                p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(hx, hy - 9.0), QtCore.QPointF(hx + 4.5, hy - 2.5),
                                               QtCore.QPointF(hx - 4.5, hy - 2.5)]))
                p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(hx, hy + 9.0), QtCore.QPointF(hx + 4.5, hy + 2.5),
                                               QtCore.QPointF(hx - 4.5, hy + 2.5)]))
