# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""0.44.4 Plan View: top view in the Light Studio (Plan 4.9 item 5).

Shows from above (world X to the right, Z down -- like Modo's Top view):
footprint of the products (bounding boxes), the other meshes faded, the
studio sphere, the render cameras with field of view, the lights as bars at
their width with the line to their pivot or target (cross) and, on the
selected light, distance and height.

Gestures (qkCore.gestures.PLAN_GESTURES): drag a light = slide it over the
floor (height stays), drag a cross = move pivot/target (the light
stays put), Alt+wheel = height, otherwise wheel as everywhere (intensity, Shift
size, Cmd softness); in empty space wheel = zoom, drag = pan,
double-click / F = fit, Esc cancels a drag.

io:  plan_state() -> dict (studio_plan.state)
     plan_move(id, what, (x, y, z), live)   what: light | pivot | height
     select(id)  deselect_lights()  tune(id, what, steps)
     live_begin() live_end()        (optional, one undo step per drag)
     live_pending()                 (optional, 0.44.4.3: block not open yet -> preview only)
Testable without Modo (tests/test_planview.py).
"""

import math

from PySide6 import QtCore, QtGui, QtWidgets

from qkCore import gestures as G

POLL_MS = 400
LIVE_MS = 60                 # at most ~16 steps/s during a drag
WHEEL_IDLE_MS = 350          # collect notches, then ONE command (one undo step)
HIT_LIGHT_PX = 9
HIT_PIVOT_PX = 8
MIN_BAR_PX = 10
MARGIN_PX = 36
HEIGHT_FRAC = 0.04           # Alt+wheel: 4 % of the distance per notch ...
HEIGHT_MIN = 0.005           # ... at least 5 mm
HDR_EL_STEP = 3.0            # HDR light: degrees per notch
ZOOM_STEP = 1.15
STEEP_CAM = 0.35             # view steeper than ~70 degrees: no field of view in the top view
INACTIVE_REACH = 0.35        # field of view of non-rendering cameras shorter

HINT = "Drag light: move · drag +: pivot · Alt+wheel: height · empty: pan, zoom, double-click = fit"
NO_MOVE = "Restart Modo once to move lights in the Plan View (new command studio.planMove)."


# ---------------------------------------------------------------------------
# Maths (no Qt window)
# ---------------------------------------------------------------------------
def xz(P):
    return float(P[0]), float(P[2])


def fit_view(points, w, h, margin=MARGIN_PX):
    """(scale px/m, ox, oz): the points (x, z) fit with a margin into w x h."""
    pts = [p for p in points if p is not None]
    if not pts:
        return 100.0, 0.0, 0.0
    x0 = min(p[0] for p in pts)
    x1 = max(p[0] for p in pts)
    z0 = min(p[1] for p in pts)
    z1 = max(p[1] for p in pts)
    sw = max(x1 - x0, 0.05)
    sh = max(z1 - z0, 0.05)
    s = min((w - 2 * margin) / sw, (h - 2 * margin) / sh)
    return max(s, 1.0), 0.5 * (x0 + x1), 0.5 * (z0 + z1)


def to_px(view, w, h, x, z):
    s, ox, oz = view
    return w * 0.5 + (x - ox) * s, h * 0.5 + (z - oz) * s


def to_world(view, w, h, px, py):
    s, ox, oz = view
    return ox + (px - w * 0.5) / s, oz + (py - h * 0.5) / s


def zoom_at(view, w, h, px, py, factor):
    """Zoom around the point under the mouse (it stays put)."""
    s, ox, oz = view
    x, z = to_world(view, w, h, px, py)
    s2 = max(1.0, min(1.0e5, s * factor))
    return s2, x - (px - w * 0.5) / s2, z - (py - h * 0.5) / s2


def nice_step(scale, target_px=60.0):
    """Grid spacing in m, about target_px pixels."""
    want = target_px / max(scale, 1e-9)
    k = 10.0 ** math.floor(math.log10(want))
    for m in (1.0, 2.0, 5.0, 10.0):
        if k * m >= want:
            return k * m
    return k * 10.0


def length_text(m):
    m = abs(float(m))
    if m < 1.0:
        return "%.0f cm" % (m * 100.0) if m >= 0.1 else "%.1f cm" % (m * 100.0)
    return "%.2f m" % m


def seg_dist(p, a, b):
    ax, ay = a
    bx, by = b
    px, py = p
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 < 1e-12 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def bar_px(L, view, w, h):
    """End points of a lamp's bar in pixels (width in the top view, at least
    MIN_BAR_PX; if it is nearly vertical, across the aim line)."""
    cx, cy = to_px(view, w, h, *xz(L["pos"]))
    xd = L.get("xdir") or (1.0, 0.0, 0.0)
    half = 0.5 * float(L.get("width", 0.1) or 0.1) * view[0]
    dx, dy = float(xd[0]) * half, float(xd[2]) * half
    if math.hypot(dx, dy) < MIN_BAR_PX * 0.5:
        ax, ay = to_px(view, w, h, *xz(L["aim"]))
        vx, vy = ax - cx, ay - cy
        n = math.hypot(vx, vy)
        if n > 1e-6:
            dx, dy = -vy / n, vx / n
        else:
            dx, dy = 1.0, 0.0
        dx, dy = dx * MIN_BAR_PX * 0.5, dy * MIN_BAR_PX * 0.5
    return (cx - dx, cy - dy), (cx + dx, cy + dy)


def frustum(cam, length):
    """(apex, left end, right end) of the field of view in the top view (x, z)."""
    p = xz(cam["pos"])
    d = cam.get("dir") or (0.0, 0.0, -1.0)
    fx, fz = float(d[0]), float(d[2])
    n = math.hypot(fx, fz)
    if n < STEEP_CAM:                  # camera looks (almost) straight down/up
        return p, p, p
    fx, fz = fx / n, fz / n
    a = math.radians(float(cam.get("hfov", 40.0)) * 0.5)
    ends = []
    for s in (-1.0, 1.0):
        c, sn = math.cos(s * a), math.sin(s * a)
        ends.append((p[0] + (fx * c - fz * sn) * length, p[1] + (fx * sn + fz * c) * length))
    return p, ends[0], ends[1]


def floor_y(state):
    ys = [b[0][1] for b in (state.get("products") or [])]
    return min(ys) if ys else 0.0


def scene_points(state):
    pts = []
    for b in state.get("products") or ():
        pts += [(b[0][0], b[0][2]), (b[1][0], b[1][2])]
    for L in state.get("lights") or ():
        pts += [xz(L["pos"]), xz(L["aim"])]
    for c in state.get("cameras") or ():
        pts.append(xz(c["pos"]))
    return pts


def height_step(L, fine=False):
    st = max(HEIGHT_MIN, HEIGHT_FRAC * float(L.get("dist", 1.0) or 1.0))
    return st * (0.25 if fine else 1.0)


def hdr_point(state, L, el):
    """Point on the studio sphere for an HDR light with new elevation el."""
    C, R = state["sphere"] if state.get("sphere") else ((0.0, 0.0, 0.0), float(L.get("dist", 1.0)))
    az = math.radians(float(L.get("az", 0.0)))
    e = math.radians(max(-89.0, min(89.0, el)))
    d = (math.cos(e) * math.sin(az), math.sin(e), math.cos(e) * math.cos(az))
    return tuple(C[k] + R * d[k] for k in range(3))


def signature(state):
    if not state:
        return None
    ls = tuple((L["id"], tuple(L["pos"]), tuple(L["aim"]), L.get("selected"), L.get("on"),
                round(float(L.get("width", 0)), 4)) for L in state.get("lights") or ())
    cs = tuple((c["id"], tuple(c["pos"]), tuple(c["dir"]), c.get("active")) for c in state.get("cameras") or ())
    return (ls, cs, tuple(tuple(map(tuple, b)) for b in state.get("products") or ()), bool(state.get("move")))


def kelvin_qcolor(k, alpha=255):
    try:
        from qkCore import photometry as PH
        r, g, b = PH.kelvin_rgb(float(k))
        m = max(r, g, b, 1e-6)
        return QtGui.QColor(int(255 * r / m), int(255 * g / m), int(255 * b / m), alpha)
    except Exception:
        return QtGui.QColor(255, 240, 220, alpha)


# ---------------------------------------------------------------------------
class PlanView(QtWidgets.QWidget):

    def __init__(self, io, parent=None):
        QtWidgets.QWidget.__init__(self, parent)
        self.io = io
        self.state = None
        self.view = None
        self._sig = None
        self.drag = None
        self.pan = None
        self.status = ""
        self._wheel = {}
        self._live = False
        self.setMouseTracking(True)
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.setMinimumSize(240, 200)
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self._poll)              # 0.45.4: only on change
        self.timer.start(POLL_MS)
        self.wheel_timer = QtCore.QTimer(self)
        self.wheel_timer.setSingleShot(True)
        self.wheel_timer.timeout.connect(self._wheel_flush)

    def shutdown(self):
        for t in (self.timer, self.wheel_timer):
            try:
                t.stop()
            except Exception:
                pass

    # ------------------------------------------------------------ Data
    def _poll(self):
        """0.45.4: tick -- only read the scene when Modo has reported a change
        (qkLight_lx.events; without a listener every time, as before),
        but at the latest every 2 s anyway."""
        if self.drag is not None or self._wheel or not self.isVisible():
            return
        g = self.__dict__.get("_gate")
        if g is None:
            from qkCore.gate import Gate
            g = self._gate = Gate(getattr(self.io, "change_token", None))
        if g.due():
            self.refresh()

    def refresh(self, force=False):
        if self.drag is not None or self._wheel:
            return                               # during drag/wheel the view shows the preview
        if not force and not self.isVisible():
            return
        try:
            st = self.io.plan_state()
        except Exception as e:
            self.status = "Cannot read scene: %s" % e
            self.update()
            return
        sig = signature(st)
        if not force and sig == self._sig:
            return
        self._sig = sig
        self.state = st
        if self.view is None:
            self.fit()
        self.update()

    def fit(self):
        self.view = fit_view(scene_points(self.state or {}), max(self.width(), 50), max(self.height(), 50))
        self.update()

    def light(self, ident):
        for L in (self.state or {}).get("lights") or ():
            if L["id"] == ident:
                return L
        return None

    def can_move(self):
        return bool((self.state or {}).get("move"))

    # ------------------------------------------------------------ Hits
    def hit(self, px, py):
        """("pivot"|"light", light) under the mouse or (None, None). Crosses of
        the selected light first, then lights, then the other crosses."""
        st = self.state or {}
        if self.view is None or not st:
            return None, None
        w, h = self.width(), self.height()
        lights = sorted(st.get("lights") or (), key=lambda L: not L.get("selected"))
        best = None
        for L in lights:
            if L.get("hdr") or L.get("mode") == "free" or not L.get("selected"):
                continue
            ax, ay = to_px(self.view, w, h, *xz(L["aim"]))
            d = math.hypot(px - ax, py - ay)
            if d <= HIT_PIVOT_PX and (best is None or d < best[0]):
                best = (d, "pivot", L)
        if best:
            return best[1], best[2]
        for L in lights:
            a, b = bar_px(L, self.view, w, h)
            d = seg_dist((px, py), a, b)
            if d <= HIT_LIGHT_PX and (best is None or d < best[0]):
                best = (d, "light", L)
        if best:
            return best[1], best[2]
        for L in lights:
            if L.get("hdr") or L.get("mode") == "free":
                continue
            ax, ay = to_px(self.view, w, h, *xz(L["aim"]))
            d = math.hypot(px - ax, py - ay)
            if d <= HIT_PIVOT_PX and (best is None or d < best[0]):
                best = (d, "pivot", L)
        return (best[1], best[2]) if best else (None, None)

    # ------------------------------------------------------------ Mouse
    def _call(self, fn, *a):
        try:
            return fn(*a)
        except Exception as e:
            self.status = "Error: %s" % e
            self.update()
            return None

    def mousePressEvent(self, e):
        self.setFocus()
        px, py = e.position().x(), e.position().y()
        if e.button() == QtCore.Qt.MiddleButton or e.button() != QtCore.Qt.LeftButton:
            self.pan = (px, py, self.view)
            return
        kind, L = self.hit(px, py)
        if L is None:
            self.pan = (px, py, self.view)
            self._press_empty = (px, py)
            return
        self._press_empty = None
        if not L.get("selected"):
            self._call(self.io.select, L["id"])
            for q in self.state.get("lights") or ():
                q["selected"] = q["id"] == L["id"]
        P0 = tuple(L["aim"] if kind == "pivot" else L["pos"])
        wx, wz = to_world(self.view, self.width(), self.height(), px, py)
        self.drag = {"kind": kind, "id": L["id"], "orig_pos": tuple(L["pos"]), "orig_aim": tuple(L["aim"]),
                     "P0": P0, "grab": (P0[0] - wx, P0[2] - wz), "moved": False, "t": 0.0,
                     "hdr": bool(L.get("hdr"))}
        self.update()

    def mouseMoveEvent(self, e):
        px, py = e.position().x(), e.position().y()
        if self.pan is not None:
            x0, y0, v0 = self.pan
            s, ox, oz = v0
            self.view = (s, ox - (px - x0) / s, oz - (py - y0) / s)
            self.update()
            return
        d = self.drag
        if d is None:
            kind, L = self.hit(px, py)
            self.setCursor(QtCore.Qt.PointingHandCursor if L is not None else QtCore.Qt.ArrowCursor)
            self.setToolTip(self._hover_text(kind, L))
            return
        if not self.can_move():
            self.status = NO_MOVE
            self.update()
            return
        wx, wz = to_world(self.view, self.width(), self.height(), px, py)
        P = (wx + d["grab"][0], d["P0"][1], wz + d["grab"][1])
        d["P"] = P
        d["moved"] = True
        self._preview(d)
        import time as _t
        now = _t.time()
        if not d["hdr"] and now - d["t"] >= LIVE_MS / 1000.0:   # HDR lights only on release (bake)
            self._live_begin()
            if not self._live_pending():         # 0.44.4.3: only send in the open refire block
                d["t"] = now
                self._send(d, live=True)
                self._live_shape(d)
        self.update()

    def mouseReleaseEvent(self, e):
        if self.pan is not None:
            pe = getattr(self, "_press_empty", None)
            self.pan = None
            if pe is not None:
                px, py = e.position().x(), e.position().y()
                if math.hypot(px - pe[0], py - pe[1]) < 4:          # click into empty space = deselect
                    fn = getattr(self.io, "deselect_lights", None)
                    if fn:
                        self._call(fn)
                    for q in (self.state or {}).get("lights") or ():
                        q["selected"] = False
                self._press_empty = None
            self.update()
            return
        d, self.drag = self.drag, None
        if d is None:
            return
        if d["moved"] and self.can_move():
            self._send(d, live=False)
        self._live_end()
        self.refresh(force=True)

    def mouseDoubleClickEvent(self, e):
        kind, L = self.hit(e.position().x(), e.position().y())
        if L is None:
            self.fit()

    def keyPressEvent(self, e):
        if e.key() == QtCore.Qt.Key_Escape and self.drag is not None:
            d, self.drag = self.drag, None
            if d["moved"] and self.can_move():
                d["P"] = d["P0"]
                self._send(d, live=False)                      # exactly back
            self._live_end()
            self.status = "Cancelled."
            self.refresh(force=True)
            return
        if e.key() == QtCore.Qt.Key_F:
            self.fit()
            return
        QtWidgets.QWidget.keyPressEvent(self, e)

    def _preview(self, d):
        L = self.light(d["id"])
        if L is None:
            return
        P = d["P"]
        if d["kind"] == "pivot":
            L["aim"] = P
            L["dist"] = math.dist(L["pos"], P)
        elif d["hdr"] and (self.state or {}).get("sphere"):
            C, R = self.state["sphere"]
            az = math.atan2(P[0] - C[0], P[2] - C[2])
            L["az"] = math.degrees(az)
            L["pos"] = hdr_point(self.state, L, float(L.get("el", 0.0)))
        else:
            if L.get("mode") == "free":
                off = tuple(P[k] - d["orig_pos"][k] for k in range(3))
                L["aim"] = tuple(d["orig_aim"][k] + off[k] for k in range(3))
            L["pos"] = P
            L["dist"] = math.dist(P, L["aim"])

    def _live_shape(self, d):
        """0.44.4.6 (Leonard: "while dragging the graphics only update on
        release" -- Light Studio / Plan View): the preview only set the
        position; the direction of the bar (the light keeps aiming at its
        pivot) and its width (the lamp grows with the distance) only came
        after release. After every live step both now come from the scene."""
        try:
            st = self.io.plan_state()
        except Exception:
            return
        L = self.light(d["id"])
        if L is None:
            return
        for q in st.get("lights") or ():
            if q.get("id") == d["id"]:
                for k in ("xdir", "width"):
                    if k in q:
                        L[k] = q[k]
                return

    def _send(self, d, live):
        what = "pivot" if d["kind"] == "pivot" else "light"
        self._call(self.io.plan_move, d["id"], what, tuple(d["P"]), live)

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

    def _hover_text(self, kind, L):
        if L is None:
            return ""
        if kind == "pivot":
            return "%s – %s · drag: move it (the light stays) · Alt+wheel: height" % (
                L["name"], "target" if L.get("mode") == "target" else "pivot")
        return "%s · drag: move over the floor · Alt+wheel: height · %s" % (L["name"], G.wheel_hint(G.LIGHT))

    # ------------------------------------------------------------ Wheel
    def wheelEvent(self, e):
        steps = (e.angleDelta().y() or e.angleDelta().x()) / 120.0
        if not steps:
            return
        px, py = e.position().x(), e.position().y()
        mods = e.modifiers()
        shift = bool(mods & QtCore.Qt.ShiftModifier)
        cmd = bool(mods & QtCore.Qt.ControlModifier) or bool(mods & QtCore.Qt.MetaModifier)
        alt = bool(mods & QtCore.Qt.AltModifier)
        kind, L = self.hit(px, py)
        if L is None:
            if self.view is not None:
                self.view = zoom_at(self.view, self.width(), self.height(), px, py, ZOOM_STEP ** steps)
                self.update()
            e.accept()
            return
        if kind == "pivot" or alt:
            self._wheel_height(kind, L, steps, fine=shift)
        else:
            self._wheel_tune(L, G.wheel_action(G.LIGHT, shift=shift, cmd=cmd, alt=False), steps)
        e.accept()

    def _wheel_height(self, kind, L, steps, fine=False):
        if not self.can_move():
            self.status = NO_MOVE
            self.update()
            return
        key = (L["id"], "pivot" if kind == "pivot" else "height")
        if L.get("hdr"):
            el = float(L.get("el", 0.0)) + HDR_EL_STEP * steps * (0.25 if fine else 1.0)
            L["el"] = max(-89.0, min(89.0, el))
            L["pos"] = hdr_point(self.state, L, L["el"])
            self._wheel[key] = tuple(L["pos"])
            self.status = "%s: elevation %.0f°" % (L["name"], L["el"])
        else:
            base = L.setdefault("_hstep", height_step(L))        # step from the start of the wheel gesture
            dy = base * (0.25 if fine else 1.0) * steps
            if kind == "pivot":
                L["aim"] = (L["aim"][0], L["aim"][1] + dy, L["aim"][2])
                P = L["aim"]
            else:
                if L.get("mode") == "free":
                    L["aim"] = (L["aim"][0], L["aim"][1] + dy, L["aim"][2])
                L["pos"] = (L["pos"][0], L["pos"][1] + dy, L["pos"][2])
                P = L["pos"]
            L["dist"] = math.dist(L["pos"], L["aim"])
            self._wheel[key] = tuple(P)
            self.status = "%s: height %s" % (L["name"], length_text(P[1] - floor_y(self.state)))
        self.wheel_timer.start(WHEEL_IDLE_MS)
        self.update()

    def _wheel_tune(self, L, act, steps):
        what = {G.INTENSITY: "ev", G.SIZE: "width", G.SOFTNESS: "soft", G.STRETCH: "stretch"}.get(act)
        if what is None:
            return
        key = (L["id"], "tune:" + what)
        self._wheel[key] = self._wheel.get(key, 0.0) + G.wheel_steps(act, steps)     # 0.44.4.20
        self.status = "%s: %s %+g" % (L["name"], act, self._wheel[key])
        self.wheel_timer.start(WHEEL_IDLE_MS)
        self.update()

    def _wheel_flush(self):
        acc, self._wheel = self._wheel, {}
        for (ident, what), v in acc.items():
            if what.startswith("tune:"):
                w = what[5:]
                fn = getattr(self.io, "tune", None)
                if fn and abs(v) > 1e-6:
                    self._call(fn, ident, w, v * 4.0 / 3.0 if w == "ev" else v)   # octaneTune: ev in 1/4 EV
            else:
                self._call(self.io.plan_move, ident, what, v, False)
        self.refresh(force=True)

    # ------------------------------------------------------------ Drawing
    def resizeEvent(self, e):
        if self.view is None and self.state:
            self.fit()
        QtWidgets.QWidget.resizeEvent(self, e)

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QtGui.QColor(30, 30, 33))
        st = self.state or {}
        if self.view is None or not st:
            p.setPen(QtGui.QColor(150, 150, 150))
            p.drawText(self.rect(), QtCore.Qt.AlignCenter, self.status or "Plan View: no scene data yet.")
            p.end()
            return
        v = self.view
        self._draw_grid(p, w, h, v)
        sph = st.get("sphere")
        if sph:
            C, R = sph
            cx, cy = to_px(v, w, h, C[0], C[2])
            pen = QtGui.QPen(QtGui.QColor(110, 110, 120), 1, QtCore.Qt.DashLine)
            p.setPen(pen)
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawEllipse(QtCore.QPointF(cx, cy), R * v[0], R * v[0])
        for b in st.get("others") or ():
            self._draw_box(p, w, h, v, b, QtGui.QColor(90, 90, 98), None)
        for b in st.get("products") or ():
            self._draw_box(p, w, h, v, b, QtGui.QColor(150, 150, 160), QtGui.QColor(120, 120, 130, 90))
        self._labels = []
        for c in sorted(st.get("cameras") or (), key=lambda c: bool(c.get("active"))):
            self._draw_camera(p, w, h, v, c)
        fy = floor_y(st)
        lights = sorted(st.get("lights") or (), key=lambda L: bool(L.get("selected")))
        for L in lights:
            self._draw_light(p, w, h, v, L, fy)
        p.setPen(QtGui.QColor(170, 170, 170))
        msg = self.status or (HINT if self.can_move() else NO_MOVE)
        p.drawText(QtCore.QRectF(8, h - 22, w - 16, 18), QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, msg)
        p.end()

    def _draw_grid(self, p, w, h, v):
        step = nice_step(v[0])
        x0, z0 = to_world(v, w, h, 0, 0)
        x1, z1 = to_world(v, w, h, w, h)
        p.setPen(QtGui.QPen(QtGui.QColor(42, 42, 46), 1))
        k = math.floor(x0 / step)
        while k * step <= x1:
            sx, _ = to_px(v, w, h, k * step, 0.0)
            p.drawLine(QtCore.QPointF(sx, 0), QtCore.QPointF(sx, h))
            k += 1
        k = math.floor(z0 / step)
        while k * step <= z1:
            _, sy = to_px(v, w, h, 0.0, k * step)
            p.drawLine(QtCore.QPointF(0, sy), QtCore.QPointF(w, sy))
            k += 1
        # scale bar bottom right
        L = step * v[0]
        p.setPen(QtGui.QPen(QtGui.QColor(160, 160, 160), 1))
        y = h - 30
        p.drawLine(QtCore.QPointF(w - 12 - L, y), QtCore.QPointF(w - 12, y))
        p.drawText(QtCore.QRectF(w - 12 - L - 30, y - 16, L + 30, 14), QtCore.Qt.AlignRight, length_text(step))

    def _draw_box(self, p, w, h, v, b, pen_col, fill):
        (x0, _y0, z0), (x1, _y1, z1) = b
        a = to_px(v, w, h, x0, z0)
        c = to_px(v, w, h, x1, z1)
        r = QtCore.QRectF(QtCore.QPointF(*a), QtCore.QPointF(*c)).normalized()
        p.setPen(QtGui.QPen(pen_col, 1))
        p.setBrush(fill if fill is not None else QtCore.Qt.NoBrush)
        p.drawRect(r)

    def _label_at(self, p, pt, txt, w=None):
        """Baseline for a label: right of pt, at the right edge left of it;
        if it overlaps an earlier one, it moves one line down."""
        used = self.__dict__.setdefault("_labels", [])
        fm = p.fontMetrics()
        tw, th = fm.horizontalAdvance(txt), fm.height()
        q = QtCore.QPointF(pt)
        if w is not None and q.x() + tw > w - 4:
            q = QtCore.QPointF(pt.x() - 16 - tw, pt.y())
        for _k in range(8):
            r = QtCore.QRectF(q.x(), q.y() - fm.ascent(), tw, th)
            if not any(r.intersects(u) for u in used):
                break
            q += QtCore.QPointF(0, th)
        used.append(QtCore.QRectF(q.x(), q.y() - fm.ascent(), tw, th))
        return q

    def _draw_camera(self, p, w, h, v, c):
        reach = max(0.5, max(w, h) / max(v[0], 1e-6)) * (1.0 if c.get("active") else INACTIVE_REACH)
        apex, l, r = frustum(c, reach)
        col = QtGui.QColor(120, 180, 255) if c.get("active") else QtGui.QColor(95, 110, 135)
        A = QtCore.QPointF(*to_px(v, w, h, *apex))
        pen = QtGui.QPen(col, 1.4 if c.get("active") else 1.0)
        if not c.get("active"):
            pen.setStyle(QtCore.Qt.DotLine)
        p.setPen(pen)
        for e in (l, r):
            p.drawLine(A, QtCore.QPointF(*to_px(v, w, h, *e)))
        p.setBrush(col)
        if l == apex:                                            # vertical: square instead of field of view
            p.drawRect(QtCore.QRectF(A.x() - 4, A.y() - 4, 8, 8))
        else:
            p.drawEllipse(A, 4, 4)
        p.drawText(self._label_at(p, A + QtCore.QPointF(7, -6), c.get("name", ""), w), c.get("name", ""))

    def _draw_light(self, p, w, h, v, L, fy):
        sel = bool(L.get("selected"))
        col = kelvin_qcolor(L.get("kelvin", 5600.0), 255 if L.get("on", True) else 90)
        a, b = bar_px(L, v, w, h)
        P = QtCore.QPointF(*to_px(v, w, h, *xz(L["pos"])))
        A = QtCore.QPointF(*to_px(v, w, h, *xz(L["aim"])))
        if not L.get("hdr"):
            pen = QtGui.QPen(QtGui.QColor(col.red(), col.green(), col.blue(), 150 if sel else 70), 1,
                             QtCore.Qt.DashLine)
            p.setPen(pen)
            p.drawLine(P, A)
            if L.get("mode") != "free":                         # cross = pivot / target
                k = 7 if sel else 4
                p.setPen(QtGui.QPen(QtGui.QColor(255, 210, 90) if sel else QtGui.QColor(170, 150, 90), 1.6))
                p.drawLine(A + QtCore.QPointF(-k, 0), A + QtCore.QPointF(k, 0))
                p.drawLine(A + QtCore.QPointF(0, -k), A + QtCore.QPointF(0, k))
        if L.get("hdr"):
            p.setPen(QtGui.QPen(QtGui.QColor(90, 160, 255) if sel else col, 2.0 if sel else 1.2))
            p.setBrush(col)
            poly = QtGui.QPolygonF([P + QtCore.QPointF(0, -6), P + QtCore.QPointF(6, 0),
                                    P + QtCore.QPointF(0, 6), P + QtCore.QPointF(-6, 0)])
            p.drawPolygon(poly)
        else:
            if sel:
                p.setPen(QtGui.QPen(QtGui.QColor(90, 160, 255), 9, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
                p.drawLine(QtCore.QPointF(*a), QtCore.QPointF(*b))
            p.setPen(QtGui.QPen(col, 4, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
            p.drawLine(QtCore.QPointF(*a), QtCore.QPointF(*b))
        p.setPen(QtGui.QColor(230, 230, 230) if sel else QtGui.QColor(160, 160, 160))
        txt = L.get("name", "")
        if sel:
            txt += "  ·  %s to %s · h %s" % (length_text(L.get("dist", 0.0)),
                                             "target" if L.get("mode") == "target" else
                                             ("centre" if L.get("hdr") else
                                              ("point" if L.get("mode") == "free" else "pivot")),
                                             length_text(float(L["pos"][1]) - fy))
        p.drawText(self._label_at(p, P + QtCore.QPointF(8, 14), txt, w), txt)
