# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Scrim editor: fine adjustment of the spot gradient of ONE light.

Shows the light surface of the selected light large -- 0.13: rotated as
in the light map, so that top/bottom and the direction of the gradient
match --, with the gradient as an image and four handles:

    Core (crosshair)         drag = position           Shift = fine (1/4)
    50 % line (solid)         drag = spot size
    10 % line (dashed)        drag = softness
    Tilt (diamond)           drag = tilt the spotlight: direction and
                             strength of the tilt -> pool gets elongated and
                             fades out softly to one side

    Mouse wheel        size             Shift+wheel softness
    Alt+wheel          strength         Double-click: core to centre,
    Ctrl/Cmd+drag      core snaps                    tilt to 0
                       (centre/quarters/edges)

The 50 %/10 % lines are measured from the model (qkCore.lobe.spot_gradient),
so they are exact even when tilted. All changes live (refire block,
one undo step per gesture). No Modo import: testable offscreen.
"""

import math

from PySide6 import QtCore, QtGui, QtWidgets

LIVE_MS = 60
WHEEL_IDLE_MS = 450
WHEEL_STEP = 2.0 ** (1.0 / 8.0)
PICK_PX = 9.0
SNAP = (-1.0, -0.5, 0.0, 0.5, 1.0)
SNAP_PX = 10.0
IMG_RES = 96
SIZE_RANGE = (0.05, 3.0)
SOFT_RANGE = (1.1, 4.0)
TILT_MAX = 80.0
TILT_BASE = 0.25          # distance of the tilt diamond at tilt 0 (card units)
TILT_SPAN = 0.75          # + this much at full tilt
CONTOUR_N = 72


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def snap(v, px_per_unit):
    for s in SNAP:
        if abs(v - s) * abs(px_per_unit) <= SNAP_PX:
            return s
    return v


def spot_count(L):
    return 1 + len(L.get("spots", []) or [])


def spot_params(L, index=0):
    """Parameters of a spot in qkCore.lobe format (spot 1 = flat
    keys, others from L["spots"])."""
    mix = float(L.get("spot_mix", 0.0) or 0.0)
    if index <= 0:
        rgb = tuple(L.get("spot_rgb", (1.0, 1.0, 1.0)) or (1.0, 1.0, 1.0))
        return dict(spot_mix=mix,
                    spot_size=float(L.get("spot_size", 0.7) or 0.7),
                    spot_soft=float(L.get("spot_soft", 2.0) or 2.0),
                    spot_x=float(L.get("spot_x", 0.0) or 0.0),
                    spot_y=float(L.get("spot_y", 0.0) or 0.0),
                    spot_tilt=float(L.get("spot_tilt", 0.0) or 0.0),
                    spot_tilt_dir=float(L.get("spot_tilt_dir", 90.0) or 0.0),
                    spot_shape=float(L.get("spot_shape", 0.0) or 0.0),       # 0.44.2
                    gain=float(L.get("spot_gain", 1.0) or 0.0), rgb=rgb)
    sp = (L.get("spots", []) or [])[index - 1]
    return dict(spot_mix=mix, spot_size=float(sp.get("size", 0.7)),
                spot_soft=float(sp.get("soft", 2.0)), spot_x=float(sp.get("x", 0.0)),
                spot_y=float(sp.get("y", 0.0)), spot_tilt=float(sp.get("tilt", 0.0)),
                spot_tilt_dir=float(sp.get("dir", 90.0)), gain=float(sp.get("gain", 1.0)),
                spot_shape=float(sp.get("shape", 0.0) or 0.0),
                rgb=tuple(sp.get("col", (1.0, 1.0, 1.0))))


def is_linear(prm):
    """0.44.2: linear lamp (gradient instead of pool)."""
    return float(prm.get("spot_shape", 0.0) or 0.0) >= 0.5


def with_spot(L, index, prm):
    """Light dict with changed values for spot `index` (preview)."""
    L = dict(L)
    if index <= 0:
        L.update(spot_x=prm["spot_x"], spot_y=prm["spot_y"], spot_size=prm["spot_size"],
                 spot_soft=prm["spot_soft"], spot_tilt=prm["spot_tilt"],
                 spot_tilt_dir=prm["spot_tilt_dir"], spot_mix=prm["spot_mix"],
                 spot_shape=prm.get("spot_shape", L.get("spot_shape", 0.0)))
        g = prm.get("gain", L.get("spot_gain", 1.0))
        rgb = prm.get("rgb", L.get("spot_rgb", (1.0, 1.0, 1.0)))
        L["spot_gain"], L["spot_rgb"] = g, rgb
        L["spot_col"] = tuple(float(c) * float(g) for c in rgb)
        return L
    spots = [dict(sp) for sp in (L.get("spots", []) or [])]
    spots[index - 1].update(x=prm["spot_x"], y=prm["spot_y"], size=prm["spot_size"],
                            soft=prm["spot_soft"], tilt=prm["spot_tilt"],
                            dir=prm["spot_tilt_dir"], gain=prm.get("gain", 1.0),
                            col=list(prm.get("rgb", (1.0, 1.0, 1.0))),
                            shape=prm.get("spot_shape", spots[index - 1].get("shape", 0.0)))
    L["spots"] = spots
    L["spot_mix"] = prm["spot_mix"]
    return L


# ---------------------------------------------------------------- Mapping
class CardView(object):
    """Card coordinates (x right, y up, edge = 1) <-> widget pixels.
    As in the light map: offset (x*hw, -y*hh), then rotated by -rotation."""

    def __init__(self, cx, cy, hw, hh, rotation):
        self.cx, self.cy, self.hw, self.hh = cx, cy, hw, hh
        self.rot = float(rotation)
        a = math.radians(-self.rot)
        self._c, self._s = math.cos(a), math.sin(a)

    @classmethod
    def fit(cls, w, h, stretch, rotation, margin=16.0, top=22.0, bottom=34.0):
        aw, ah = max(w - 2 * margin, 10.0), max(h - top - bottom, 10.0)
        st = max(float(stretch), 0.05)
        a = math.radians(rotation)
        ca, sa = abs(math.cos(a)), abs(math.sin(a))
        # half height k: bounding box of the rotated card fits inside
        k = min(aw / (2.0 * (st * ca + sa)), ah / (2.0 * (st * sa + ca)))
        return cls(w / 2.0, top + ah / 2.0, k * st, k, rotation)

    def to_px(self, x, y):
        u, v = x * self.hw, -y * self.hh
        # Qt: rotate(a) turns clockwise (y downward)
        return (self.cx + u * self._c - v * self._s, self.cy + u * self._s + v * self._c)

    def from_px(self, px, py):
        du, dv = px - self.cx, py - self.cy
        u = du * self._c + dv * self._s
        v = -du * self._s + dv * self._c
        nz = lambda q: q if abs(q) > 1e-9 else 1e-9          # 0.41.5: hw < 0 = mirrored
        return u / nz(self.hw), -v / nz(self.hh)


# Backward-compatible helpers (unrotated)
def card_rect(w, h, stretch, margin=18.0, top=22.0, bottom=34.0):
    v = CardView.fit(w, h, stretch, 0.0, margin, top, bottom)
    return QtCore.QRectF(v.cx - v.hw, v.cy - v.hh, 2 * v.hw, 2 * v.hh)


def to_px(rect, x, y):
    return (rect.center().x() + x * rect.width() / 2.0,
            rect.center().y() - y * rect.height() / 2.0)


def from_px(rect, px, py):
    return ((px - rect.center().x()) / (rect.width() / 2.0),
            (rect.center().y() - py) / (rect.height() / 2.0))


# ---------------------------------------------------------------- Model
def gradient_at(params, x, y):
    import numpy as np
    from qkCore import lobe
    return float(lobe.spot_gradient(np.array([x]), np.array([y]), params)[0])


def contour(params, level, n=CONTOUR_N, rmax=4.0):
    """Line of equal brightness `level` around the core (card coordinates),
    measured by bisection along n rays. 0.44.2: for the linear
    lamp a straight line across the direction (open, not closed)."""
    import numpy as np
    from qkCore import lobe
    if is_linear(params):
        return linear_line(params, lobe.linear_offset(params, level))
    cx, cy = params["spot_x"], params["spot_y"]
    ang = np.linspace(0.0, 2.0 * math.pi, n, endpoint=False)
    dx, dy = np.cos(ang), np.sin(ang)
    lo, hi = np.zeros(n), np.full(n, rmax)
    for _ in range(32):
        mid = 0.5 * (lo + hi)
        g = lobe.spot_gradient(cx + dx * mid, cy + dy * mid, params)
        inside = g > level
        lo = np.where(inside, mid, lo)
        hi = np.where(inside, hi, mid)
    r = 0.5 * (lo + hi)
    return [(cx + dx[i] * r[i], cy + dy[i] * r[i]) for i in range(n)]


def linear_line(params, offset, lim=1.0, n=161):
    """0.44.2: straight line across the direction of the linear lamp at distance offset
    from the core, clipped to the card (|x|, |y| <= lim). Empty if it
    misses the card."""
    a = math.radians(params["spot_tilt_dir"])
    ux, uy = math.cos(a), math.sin(a)
    ox, oy = params["spot_x"] + ux * offset, params["spot_y"] + uy * offset
    pts = [(ox - uy * t, oy + ux * t) for t in (-4.0 + 8.0 * k / (n - 1) for k in range(n))]
    return [q for q in pts if abs(q[0]) <= lim and abs(q[1]) <= lim]


def radius_along(params, level, dx, dy, rmax=4.0):
    """Distance from the core to `level` in direction (dx, dy) (unit vector)."""
    lo, hi = 0.0, rmax
    cx, cy = params["spot_x"], params["spot_y"]
    for _ in range(40):
        mid = 0.5 * (lo + hi)
        if gradient_at(params, cx + dx * mid, cy + dy * mid) > level:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _tilt_tip(prm):
    """Tip of the tilt arrow of a round lamp (card point) or None."""
    if is_linear(prm):
        return None
    from qkCore import ramp as RP
    return RP.tilt_tip({"x": prm["spot_x"], "y": prm["spot_y"], "size": prm["spot_size"],
                        "tilt": prm["spot_tilt"], "dir": prm["spot_tilt_dir"]})


def lamp_base(prm):
    """0.44.4.8: base point of the arrow of a linear lamp -- point of its
    start line nearest the card centre (like studio_markerlib.lamp_base)."""
    a = math.radians(float(prm.get("spot_tilt_dir", 0.0)))
    nx, ny = -math.sin(a), math.cos(a)
    t = -(float(prm["spot_x"]) * nx + float(prm["spot_y"]) * ny)
    return float(prm["spot_x"]) + t * nx, float(prm["spot_y"]) + t * ny


def _seg_dist(p, a, b):
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 < 1e-12 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L2))
    return math.hypot(p[0] - (ax + t * dx), p[1] - (ay + t * dy))


def _arrow(p, a, b, col, w, solid=True):
    """Arrow from a to b (pixels), tip filled (solid) or faint."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = math.hypot(dx, dy)
    if L < 2.0:
        return
    ux, uy = dx / L, dy / L
    h = min(11.0, 0.5 * L)
    for c_, w_ in ((QtGui.QColor(0, 0, 0, 160), w + 1.6), (col, w)):
        p.setPen(QtGui.QPen(c_, w_))
        p.drawLine(QtCore.QPointF(*a), QtCore.QPointF(b[0] - ux * h * 0.6, b[1] - uy * h * 0.6))
    tip = QtGui.QPolygonF([QtCore.QPointF(*b),
                           QtCore.QPointF(b[0] - ux * h - uy * h * 0.55, b[1] - uy * h + ux * h * 0.55),
                           QtCore.QPointF(b[0] - ux * h + uy * h * 0.55, b[1] - uy * h - ux * h * 0.55)])
    p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 160), 1.0))
    p.setBrush(col if solid else QtGui.QColor(col.red(), col.green(), col.blue(), 120))
    p.drawPolygon(tip)
    p.setBrush(QtCore.Qt.NoBrush)


LINEAR_HANDLE = 0.18     # 0.44.2: direction diamond of the linear lamp behind the 10 % line


def tilt_handle(params):
    a = math.radians(params["spot_tilt_dir"])
    if is_linear(params):
        d = params["spot_size"] * params["spot_soft"] + LINEAR_HANDLE
        return params["spot_x"] + d * math.cos(a), params["spot_y"] + d * math.sin(a)
    from qkCore import lobe as LB                      # 0.44.4.17: diamond on the far edge
    d = LB.tilt_handle_dist(params["spot_size"], clamp(params["spot_tilt"], 0.0, TILT_MAX))
    return params["spot_x"] + d * math.cos(a), params["spot_y"] + d * math.sin(a)


def tilt_from_handle(cx, cy, hx, hy):
    dx, dy = hx - cx, hy - cy
    d = math.hypot(dx, dy)
    tilt = clamp((d - TILT_BASE) / TILT_SPAN * TILT_MAX, 0.0, TILT_MAX)
    return tilt, math.degrees(math.atan2(dy, dx))


def _lobe_light(L):
    """Light dict for qkCore.lobe (all spots, colours)."""
    d = spot_params(L, 0)
    # 0.44.4.14: the strength of the first lamp belongs in its colour (like
    # studio_config._spot_params for Octane) -- so far the Light Studio always
    # showed it at 1.0, the mouse wheel on lamp 1 did not change the image
    g = float(L.get("spot_gain", 1.0) if L.get("spot_gain") is not None else 1.0)
    col = tuple(L.get("spot_col", (1.0, 1.0, 1.0)) or (1.0, 1.0, 1.0))
    d.update(spot_col=tuple(float(c) * g for c in col), spots=list(L.get("spots", []) or []))
    return d


def card_values(L, res=IMG_RES, stretch=None):
    """Gradient * light shape as (H, W, 3) in card coordinates (row 0 =
    top), with all spots and colours. Sphere: ellipse with hardness/feather."""
    import numpy as np
    from qkCore import lobe
    s = float(stretch if stretch is not None else L.get("stretch", 1.0) or 1.0)
    rw = max(8, int(res * min(s, 3.0))) if s >= 1.0 else res
    rh = res if s >= 1.0 else max(8, int(res * max(s, 0.34)))
    x = (np.arange(rw) + 0.5) / rw * 2.0 - 1.0
    y = 1.0 - (np.arange(rh) + 0.5) / rh * 2.0
    x, y = np.meshgrid(x, y)
    g = lobe.card_factor(x, y, _lobe_light(L))
    if int(L.get("type", 0) or 0) == 0:
        r = np.hypot(x, y)
        hard = clamp(float(L.get("hardness", 0.35) or 0.0), 0.0, 1.0)
        t = np.clip((1.0 - r) / max(1.0 - hard, 1e-6), 0.0, 1.0)
        f = t * t * (3.0 - 2.0 * t)
        f = np.where(r <= hard, 1.0, f)
        f = np.where(r >= 1.0, 0.0, f) ** float(L.get("feather", 1.0) or 1.0)
        g = g * f[..., None]
    return g.astype("float32")


def card_qimage(L, alpha=None, res=None):
    import numpy as np
    from qkLight_ui import lightmap as LM
    v = card_values(L, res or IMG_RES)          # 0.35.16: finer when zooming
    col = LM.light_color(L)
    rgb = np.array([col.redF(), col.greenF(), col.blueF()], dtype="float32")
    img = v * rgb[None, None, :]
    # 0.44.4.14 (Leonard: "Scrolling over the white lamp changes the green one"): no
    # longer normalise to the brightest spot -- then turning up one lamp showed
    # all others darker. As in Octane (the card is unregulated there):
    # 1:1, above 1 white (blown out)
    arr = (np.clip(img, 0.0, 1.0) ** (1.0 / 2.2) * 255.0 + 0.5).astype("uint8")
    if alpha is not None:
        lum = img.max(axis=-1)
        a = (np.clip(lum, 0.0, 1.0) ** (1.0 / 2.2) * 255.0 * alpha + 0.5).astype("uint8")
        arr = np.concatenate([arr, a[..., None]], axis=-1)
    arr = np.ascontiguousarray(arr)
    h, w, c = arr.shape
    fmt = QtGui.QImage.Format_RGBA8888 if c == 4 else QtGui.QImage.Format_RGB888
    q = QtGui.QImage(arr.data, w, h, c * w, fmt)
    return q.copy()


# ---------------------------------------------------------------- Widget
class ScrimEditor(QtWidgets.QWidget):
    """Several spots per light (0.14): click on a crosshair selects the
    spot, double-click on a free spot of the surface adds a new one,
    Del deletes the selected one (not spot 1), right-click on a
    crosshair = colour, Ctrl/Cmd+wheel = level of the selected spot."""

    def __init__(self, io, parent=None):
        QtWidgets.QWidget.__init__(self, parent)
        self.io = io
        self.light = None
        self.active = 0
        self._img = None
        self._img_key = None
        self._drag = None
        self._hover = None
        self._live = False
        self._last_send = 0.0
        self._wheel_pending = None
        self.status = ""
        self.setMouseTracking(True)
        self.setFocusPolicy(QtCore.Qt.ClickFocus)
        self.setMinimumSize(220, 200)
        self._wheel_timer = QtCore.QTimer(self)
        self._wheel_timer.setSingleShot(True)
        self._wheel_timer.timeout.connect(self._wheel_done)

    def sizeHint(self):
        return QtCore.QSize(300, 360)

    # ------------------------------------------------------------ data
    def set_lights(self, lights):
        if self._drag is not None or self._wheel_pending is not None:
            return
        sel = next((L for L in lights if L.get("selected")), None)
        if sel is None and self.light is not None:
            sel = next((L for L in lights if L.get("id") == self.light.get("id")), None)
        # 0.44.4.16 (Leonard: "after scrolling over a lamp it immediately
        # loses the selection"): every change briefly selects the clip of the
        # gradient image in Modo (clip.reload) -- if a list without a selected light came,
        # the active lamp jumped to lamp 1 the next time. The active lamp
        # is now remembered per light.
        mem = self.__dict__.setdefault("_active_by_id", {})
        if self.light is not None:
            mem[self.light.get("id")] = self.active
        if sel is None or self.light is None or sel.get("id") != self.light.get("id"):
            self.active = int(mem.get(sel.get("id"), 0)) if sel is not None else self.active
        self.light = dict(sel) if sel else None
        if self.light is not None:
            self.active = min(self.active, spot_count(self.light) - 1)
        self.update()

    def _L(self):
        if self.light is None:
            return None
        d = self._drag
        if d is None:
            return dict(self.light)
        return with_spot(self.light, d["index"], d["prm"])

    def _make_image(self, L):
        return card_qimage(L)

    def view(self, L):
        return CardView.fit(self.width(), self.height(),
                            float(L.get("stretch", 1.0) or 1.0),
                            float(L.get("rotation", 0.0) or 0.0))

    # ------------------------------------------------------------ paint
    def paintEvent(self, _e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.fillRect(self.rect(), QtGui.QColor(28, 28, 28))
        L = self._L()
        if L is None:
            p.setPen(QtGui.QColor(170, 170, 170))
            p.drawText(self.rect(), QtCore.Qt.AlignCenter | QtCore.Qt.TextWordWrap,
                       "Scrim\n\nClick a light in the\nDome View to adjust\nits gradient")
            p.end()
            return
        v = self.view(L)
        key = (str(_lobe_light(L)),) + tuple(round(float(L.get(k, 0.0) or 0.0), 4) for k in
                                             ("hardness", "feather", "stretch", "kelvin", "type")) \
            + (str(L.get("tint")),)
        if key != self._img_key:
            try:
                self._img = self._make_image(L)
            except Exception:
                self._img = None
            self._img_key = key
        p.save()
        p.translate(v.cx, v.cy)
        p.rotate(-v.rot)
        card = QtCore.QRectF(-v.hw, -v.hh, 2 * v.hw, 2 * v.hh)
        if self._img is not None:
            p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
            p.drawImage(card, self._img)
        p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 90), 1.0))
        p.setBrush(QtCore.Qt.NoBrush)
        if int(L.get("type", 0) or 0) == 0:
            p.drawEllipse(card)
        else:
            p.drawRect(card)
        p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 30), 1.0, QtCore.Qt.DotLine))
        for q in (-0.5, 0.0, 0.5):
            p.drawLine(QtCore.QPointF(q * v.hw, -v.hh), QtCore.QPointF(q * v.hw, v.hh))
            p.drawLine(QtCore.QPointF(-v.hw, q * v.hh), QtCore.QPointF(v.hw, q * v.hh))
        p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 120), 1.5))
        p.drawLine(QtCore.QPointF(-6, -v.hh - 6), QtCore.QPointF(0, -v.hh - 11))
        p.drawLine(QtCore.QPointF(6, -v.hh - 6), QtCore.QPointF(0, -v.hh - 11))
        p.restore()
        self.paint_handles(p, L, v)
        p.setPen(QtGui.QColor(230, 230, 230))
        n = spot_count(L)
        act = min(self.active, n - 1)
        p.drawText(QtCore.QPointF(8, 15), "%s  ·  %s%s" % (
            L.get("name", ""), "Backdrop lamps" if L.get("is_bg") else "Scrim",
            ("  ·  Lamp %d/%d" % (act + 1, n)) if n > 1 else ""))
        p.setPen(QtGui.QColor(200, 200, 200))
        p.drawText(QtCore.QRectF(6, self.height() - 30, self.width() - 12, 26),
                   QtCore.Qt.AlignCenter | QtCore.Qt.TextWordWrap, self.status or self.info_line(L))
        p.end()

    def info_line(self, L):
        prm = spot_params(L, min(self.active, spot_count(L) - 1))
        mix = prm["spot_mix"]
        return ("Intensity %d %%  Size %.2f  Softness %.2f  Tilt %.0f°  Level %.2f"
                % (round(mix * 100), prm["spot_size"], prm["spot_soft"], prm["spot_tilt"],
                   prm["gain"])) if mix > 0 else \
            ("Double-click or drag to add a lamp" if L.get("is_bg") else
             "No gradient -- drag the core or use Alt+wheel to turn it on")

    def lamp_symbols(self, L, v):
        """0.44.4.8 (Leonard: "I find the handles and symbols very
        confusing"): one symbol per lamp in pixels -- round: circle (50 % line)
        and centre; gradient: start line and arrow from the base point to the 50 % point
        (symmetric: to both sides). As in the render view (studio_markerlib.
        lamp_symbols)."""
        out = []
        for i in range(spot_count(L)):
            prm = spot_params(L, i)
            d = {"i": i, "linear": is_linear(prm), "ring": [], "line": [], "c": None, "tip": None, "tip2": None,
                 "rgb": prm["rgb"]}
            if d["linear"]:
                d["line"] = [v.to_px(x, y) for x, y in linear_line(prm, 0.0)]
                bx, by = lamp_base(prm)
                a = math.radians(prm["spot_tilt_dir"])
                ux, uy = math.cos(a), math.sin(a)
                d["c"] = v.to_px(bx, by)
                d["tip"] = v.to_px(bx + ux * prm["spot_size"], by + uy * prm["spot_size"])
                try:                                    # 0.44.4.11: falloff (10 %) dashed
                    d["ring10"] = [v.to_px(x, y) for x, y in contour(prm, 0.1)]
                except Exception:
                    d["ring10"] = []
                if float(prm.get("spot_shape", 1.0) or 0.0) >= 1.5:
                    d["tip2"] = v.to_px(bx - ux * prm["spot_size"], by - uy * prm["spot_size"])
            else:
                try:
                    d["ring"] = [v.to_px(x, y) for x, y in contour(prm, 0.5)]
                except Exception:
                    d["ring"] = []
                d["c"] = v.to_px(prm["spot_x"], prm["spot_y"])
                # 0.44.4.11 (Leonard: "The lamp mode should stay, but now the
                # spot lamp looks like this. Before you had much more control"): again
                # dashed 10 % contour (softness) and the tilt diamond
                try:
                    d["ring10"] = [v.to_px(x, y) for x, y in contour(prm, 0.1)]
                except Exception:
                    d["ring10"] = []
                d["diamond"] = v.to_px(*tilt_handle(prm))
            out.append(d)
        return out

    def paint_handles(self, p, L, v):
        """Lamps as one symbol per lamp (0.44.4.8; also for the light map).
        The active lamp is orange, the one under the mouse blue."""
        n = spot_count(L)
        act = min(self.active, n - 1)
        mix = spot_params(L, 0)["spot_mix"]
        hot = (self._drag or {}).get("what") or self._hover
        for d in self.lamp_symbols(L, v):
            i = d["i"]
            on = i == act
            col = QtGui.QColor(255, 190, 80) if on else QtGui.QColor(245, 245, 245, 220 if mix > 0 else 120)
            if on and hot in ("size", "core", "arrow"):
                col = QtGui.QColor(120, 200, 255) if hot != "arrow" else col
            w = 2.4 if on else 1.6
            if on and d.get("ring10"):                   # 0.44.4.11: falloff dashed (softness)
                pen = QtGui.QPen(QtGui.QColor(120, 200, 255) if hot == "soft" else col, 1.4)
                pen.setStyle(QtCore.Qt.DashLine)
                p.setPen(pen)
                p.setBrush(QtCore.Qt.NoBrush)
                poly10 = QtGui.QPolygonF([QtCore.QPointF(*q) for q in d["ring10"]])
                if d["linear"]:
                    p.drawPolyline(poly10)
                else:
                    p.drawPolygon(poly10)
            pts = d["line"] if d["linear"] else d["ring"]
            if len(pts) > 1:
                poly = QtGui.QPolygonF([QtCore.QPointF(*q) for q in pts])
                for c_, w_ in ((QtGui.QColor(0, 0, 0, 160), w + 1.6), (col, w)):
                    p.setPen(QtGui.QPen(c_, w_))
                    p.setBrush(QtCore.Qt.NoBrush)
                    if d["linear"]:
                        p.drawPolyline(poly)
                    else:
                        p.drawPolygon(poly)
            if d["linear"]:
                for k in ("tip", "tip2"):
                    if d["c"] is not None and d[k] is not None:
                        acol = QtGui.QColor(120, 200, 255) if (on and hot == "arrow" and k == "tip") else col
                        _arrow(p, d["c"], d[k], acol, w, k == "tip")
            elif d["c"] is not None:
                if on and d.get("diamond") is not None:  # 0.44.4.11: tilt diamond on the stem
                    hx, hy = d["diamond"]
                    tcol = QtGui.QColor(120, 200, 255) if hot == "tilt" else QtGui.QColor(160, 230, 160, 230)
                    p.setPen(QtGui.QPen(tcol, 1.5))
                    p.drawLine(QtCore.QPointF(*d["c"]), QtCore.QPointF(hx, hy))
                    p.setBrush(tcol)
                    p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(hx, hy - 6), QtCore.QPointF(hx + 6, hy),
                                                   QtCore.QPointF(hx, hy + 6), QtCore.QPointF(hx - 6, hy)]))
                    p.setBrush(QtCore.Qt.NoBrush)
                r, g, b = (clamp(float(c), 0.0, 1.0) for c in d["rgb"])
                p.setPen(QtGui.QPen(col, 2.0 if on else 1.0))
                p.setBrush(QtGui.QColor(int(r * 255), int(g * 255), int(b * 255)))
                p.drawEllipse(QtCore.QPointF(*d["c"]), 5.0 if on else 3.0, 5.0 if on else 3.0)
                if on:                                   # cross of the active lamp (as before)
                    cx, cy = d["c"]
                    for a_, b_ in (((-10, 0), (-6, 0)), ((6, 0), (10, 0)), ((0, -10), (0, -6)), ((0, 6), (0, 10))):
                        p.drawLine(QtCore.QPointF(cx + a_[0], cy + a_[1]), QtCore.QPointF(cx + b_[0], cy + b_[1]))
            if n > 1 and d["c"] is not None:
                p.setPen(QtGui.QColor(240, 240, 240, 200))
                p.drawText(QtCore.QPointF(d["c"][0] + 7, d["c"][1] - 7), str(i + 1))
        p.setBrush(QtCore.Qt.NoBrush)

    # ------------------------------------------------------------ picking
    def _pos(self, e):
        return e.position() if hasattr(e, "position") else e.pos()

    def _core_hit(self, L, v, pos):
        best = None
        for i in range(spot_count(L)):
            sp = spot_params(L, i)
            cx, cy = v.to_px(sp["spot_x"], sp["spot_y"])
            d = math.hypot(pos.x() - cx, pos.y() - cy)
            if d <= PICK_PX + 3 and (best is None or d < best[1]):
                best = (i, d)
        return best[0] if best else None

    def pick(self, pos, strict=False):
        """0.44.4.8: (what, lamp) or what (active lamp) or None. what:
        "arrow" arrow tip (direction + reach), "size" circle edge, "core"
        into the circle / onto the line (move). Beside them nothing --
        double-click adds a lamp there. strict stays for the light map."""
        L = self._L()
        if L is None:
            return None
        v = self.view(L)
        act = min(self.active, spot_count(L) - 1)
        syms = sorted(self.lamp_symbols(L, v), key=lambda d: 0 if d["i"] == act else 1)
        x, y = pos.x(), pos.y()

        def res(what, i):
            return what if i == act else (what, i)
        for d in syms[:1]:                               # 0.44.4.11: active lamp -- diamond, falloff
            q = d.get("diamond")
            if q is not None and d["i"] == act and math.hypot(x - q[0], y - q[1]) <= PICK_PX + 4:
                return "tilt"
        for d in syms:
            for k in ("tip", "tip2"):
                q = d.get(k)
                if q is not None and math.hypot(x - q[0], y - q[1]) <= PICK_PX + 2:
                    return res("arrow" if d["linear"] else "tilt", d["i"])
        for d in syms:                                   # per lamp (active first): edge, then inside
            if not d["linear"] and len(d["ring"]) > 2:
                ring = d["ring"] + d["ring"][:1]
                if min(_seg_dist((x, y), a, b) for a, b in zip(ring[:-1], ring[1:])) <= PICK_PX * 0.6:
                    return res("size", d["i"])
            if d["linear"]:
                ln = d["line"]
                if len(ln) > 1 and min(_seg_dist((x, y), a, b) for a, b in zip(ln[:-1], ln[1:])) <= PICK_PX:
                    return res("core", d["i"])
            else:
                if len(d["ring"]) > 2 and QtGui.QPolygonF([QtCore.QPointF(*q) for q in d["ring"]]).containsPoint(
                        QtCore.QPointF(x, y), QtCore.Qt.OddEvenFill):
                    return res("core", d["i"])
                c = d.get("c")
                if c is not None and math.hypot(x - c[0], y - c[1]) <= PICK_PX + 3:
                    return res("core", d["i"])
        # 0.44.4.13: dashed falloff of the active lamp last (it runs
        # far over other lamps -- those under the mouse take precedence)
        for d in syms[:1]:
            r10 = d.get("ring10") or []
            if d["i"] == act and len(r10) > 1:
                ln = r10 if d["linear"] else r10 + r10[:1]
                if min(_seg_dist((x, y), a, b) for a, b in zip(ln[:-1], ln[1:])) <= PICK_PX * 0.9:
                    return "soft"
        return None

    def toggle_shape(self):
        """0.44.4.8: key L -- active lamp round <-> gradient (like the presets
        of the ramp: a gradient becomes a round lamp at its centre, a round
        lamp a horizontal gradient)."""
        if self.light is None:
            return False
        from qkCore import ramp as RP
        i = min(self.active, spot_count(self.light) - 1)
        prm = spot_params(self.light, i)
        lamp = {"x": prm["spot_x"], "y": prm["spot_y"], "size": prm["spot_size"], "soft": prm["spot_soft"],
                "tilt": prm["spot_tilt"], "dir": prm["spot_tilt_dir"],
                "shape": float(prm.get("spot_shape", 0.0) or 0.0)}
        lin = is_linear(prm)
        new = RP.preset_lamp(lamp, "round" if lin else "ltr", None, -1.0 if getattr(self, "MIRRORED", False) else 1.0)
        vals = {k: new[k] for k in ("x", "y", "size", "dir", "tilt", "shape")}
        try:
            fn = getattr(self.io, "spot_edit", None)
            if fn is not None:
                fn(self.light["id"], i, vals, False)
            self.light = with_spot(self.light, i, dict(prm, spot_x=new["x"], spot_y=new["y"], spot_size=new["size"],
                                                       spot_tilt_dir=new["dir"], spot_tilt=new["tilt"],
                                                       spot_shape=new["shape"]))
            self.status = "Lamp %d: %s" % (i + 1, "round" if lin else "gradient")
        except Exception as ex:
            self.status = "Error: %s" % ex
        self.update()
        return True

    # ------------------------------------------------------------ live
    def _live_begin(self):
        if self._live:
            return
        fn = getattr(self.io, "live_begin", None)
        if fn:
            try:
                fn()
            except Exception:
                pass
        self._live = True

    def _live_end(self):
        if not self._live:
            return
        fn = getattr(self.io, "live_end", None)
        if fn:
            try:
                fn()
            except Exception:
                pass
        self._live = False

    def _due(self):
        import time
        now = time.time() * 1000.0
        if now - self._last_send >= LIVE_MS:
            self._last_send = now
            return True
        return False

    def _edit(self, index, values, live):
        """Values to Modo: position/tilt of the first lamp via studio.spot
        (with gradient), everything else via studio.spotEdit (0.43.2: all
        lamps equal)."""
        rid = self.light["id"]
        if index == 0 and not ({"size", "dir"} & set(values) and "tilt" not in values):
            if "x" in values or "tilt" in values:
                prm = self._drag["prm"] if self._drag else spot_params(self.light, 0)
                mix = prm["spot_mix"] if prm["spot_mix"] > 0 else 1.0
                if "tilt" in values:
                    self.io.spot(rid, round(prm["spot_x"], 3), round(prm["spot_y"], 3), mix, live,
                                 round(values["tilt"], 2), round(values["dir"], 2))
                else:
                    self.io.spot(rid, round(values["x"], 3), round(values["y"], 3), mix, live)
                return
        fn = getattr(self.io, "spot_edit", None)
        if fn is not None:
            fn(rid, index, values, live)

    def _send(self, d, final):
        prm = d["prm"]
        try:
            if d["what"] == "core":
                vals = {"x": prm["spot_x"], "y": prm["spot_y"]}
            elif d["what"] == "tilt":
                vals = {"tilt": prm["spot_tilt"], "dir": prm["spot_tilt_dir"]}
            elif d["what"] == "arrow":
                vals = {"x": prm["spot_x"], "y": prm["spot_y"], "size": prm["spot_size"],
                        "dir": prm["spot_tilt_dir"]}
            elif d["what"] == "size":
                vals = {"size": prm["spot_size"]}
            else:
                vals = {"soft": prm["spot_soft"]}
            self._edit(d["index"], vals, not final)
        except Exception as e:
            self.status = "Error: %s" % e

    # ------------------------------------------------------------ mouse
    def mousePressEvent(self, e):
        if self.light is None:
            return
        pos = self._pos(e)
        what = self.pick(pos)
        if e.button() == QtCore.Qt.RightButton:
            L = self._L()
            i = self._core_hit(L, self.view(L), pos)
            if i is not None:
                self.active = i
                self._pick_color(i)
            return
        if e.button() != QtCore.Qt.LeftButton or what is None:
            return
        if isinstance(what, tuple):                  # grab another lamp (0.44.4.8: any handle)
            self.active = what[1]
            what = what[0]
        if what == "core" and (e.modifiers() & QtCore.Qt.AltModifier) and \
                not is_linear(spot_params(self._L(), self.active)):
            what = "tilt"                            # 0.44.4.8: Alt+drag in the circle = tilt
        L = self._L()
        prm = dict(spot_params(L, self.active))
        if prm["spot_mix"] <= 0 and what in ("core", "tilt"):
            prm["spot_mix"] = 1.0
        v = self.view(L)
        mx, my = v.from_px(pos.x(), pos.y())
        dx, dy = mx - prm["spot_x"], my - prm["spot_y"]
        d = math.hypot(dx, dy) or 1.0
        tp = tilt_handle(prm)
        self._drag = {"what": what, "index": self.active, "x0": pos.x(), "y0": pos.y(),
                      "prm": prm, "start": dict(prm), "moved": False, "base": lamp_base(prm),
                      "toff": (tp[0] - mx, tp[1] - my),       # tilt: further from the arrow tip
                      "dir": (dx / d, dy / d),
                      "r50": radius_along(prm, 0.5, dx / d, dy / d) if what in ("size", "soft") else 1.0,
                      "r10": radius_along(prm, 0.1, dx / d, dy / d) if what in ("size", "soft") else 1.0}
        self.status = ""
        self.update()

    def mouseMoveEvent(self, e):
        pos = self._pos(e)
        d = self._drag
        if d is None:
            hov = self.pick(pos)
            hov = "core" if isinstance(hov, tuple) else hov
            if hov != self._hover:
                self._hover = hov
                self.setCursor(QtCore.Qt.SizeAllCursor if hov in ("core", "tilt", "arrow") else
                               QtCore.Qt.SizeFDiagCursor if hov else QtCore.Qt.ArrowCursor)
                self.update()
            return
        L = self._L()
        v = self.view(L)
        mods = e.modifiers()
        mx, my = v.from_px(pos.x(), pos.y())
        prm, st = d["prm"], d["start"]
        if d["what"] == "core":
            k = 0.25 if mods & QtCore.Qt.ShiftModifier else 1.0
            x0, y0 = v.from_px(d["x0"], d["y0"])
            x = st["spot_x"] + (mx - x0) * k
            y = st["spot_y"] + (my - y0) * k
            if mods & (QtCore.Qt.ControlModifier | QtCore.Qt.MetaModifier):
                x = snap(x, v.hw)
                y = snap(y, v.hh)
            prm["spot_x"], prm["spot_y"] = clamp(x, -1.5, 1.5), clamp(y, -1.5, 1.5)
        elif d["what"] == "arrow":                       # 0.44.4.8: direction + reach
            bx, by = d["base"]
            dist = math.hypot(mx - bx, my - by)
            if dist > 1e-4:
                prm["spot_x"], prm["spot_y"] = bx, by
                prm["spot_size"] = clamp(dist, *SIZE_RANGE)
                prm["spot_tilt_dir"] = math.degrees(math.atan2(my - by, mx - bx))
        elif d["what"] == "tilt":
            # 0.44.4.11: diamond (as before); Alt+drag in the circle drags it along
            tx, ty = mx + d["toff"][0], my + d["toff"][1]
            from qkCore import lobe as LB                # 0.44.4.17: even (far edge)
            t_ = LB.tilt_from_handle_dist(prm["spot_size"], math.hypot(tx - prm["spot_x"], ty - prm["spot_y"]))
            dir_ = math.degrees(math.atan2(ty - prm["spot_y"], tx - prm["spot_x"]))
            prm["spot_tilt_dir"] = dir_
            if not is_linear(prm):                       # 0.44.2: linear = direction only
                prm["spot_tilt"] = t_
        else:
            ux, uy = d["dir"]
            r = max((mx - prm["spot_x"]) * ux + (my - prm["spot_y"]) * uy, 0.01)
            if d["what"] == "size":
                prm["spot_size"] = clamp(st["spot_size"] * r / max(d["r50"], 1e-6), *SIZE_RANGE)
            else:
                prm["spot_soft"] = clamp(st["spot_soft"] * r / max(d["r10"], 1e-6), *SOFT_RANGE)
        if not d["moved"]:
            d["moved"] = True
            self._live_begin()
        if self._due():
            self._send(d, final=False)
        self.update()

    def mouseReleaseEvent(self, e):
        d, self._drag = self._drag, None
        if d is None:
            self.update()
            return
        if d["moved"]:
            self._send(d, final=True)
            self._live_end()
            self.light = with_spot(self.light, d["index"], d["prm"])
        self.update()

    def mouseDoubleClickEvent(self, e):
        if self.light is None:
            return
        pos = self._pos(e)
        L = self._L()
        v = self.view(L)
        i = self._core_hit(L, v, pos)
        # 0.44.3 (gesture table): double-click on the diamond = straight (as on the
        # core). On the contours double-click stays = new lamp: the rings are
        # large, a reset there hit too often instead of the new lamp.
        if i is None and self.pick(pos, strict=True) == "tilt":
            act = min(self.active, spot_count(L) - 1)
            prm = spot_params(L, act)
            try:
                self._edit(act, {"tilt": 0.0, "dir": prm["spot_tilt_dir"]}, False)
                self.light = with_spot(self.light, act, dict(prm, spot_tilt=0.0))
                self.status = "Lamp %d: straight (tilt 0)" % (act + 1)
            except Exception as ex:
                self.status = "Error: %s" % ex
            self.update()
            return
        try:
            if i is not None:                         # core: reset tilt
                self.active = i
                prm = spot_params(L, i)
                self._edit(i, {"tilt": 0.0, "dir": prm["spot_tilt_dir"]}, False)
                self.light = with_spot(self.light, i, dict(prm, spot_tilt=0.0))
            else:                                     # free spot: new spot
                mx, my = v.from_px(pos.x(), pos.y())
                if abs(mx) <= 1.2 and abs(my) <= 1.2:
                    fn = getattr(self.io, "spot_add", None)
                    if fn is not None:
                        fn(self.light["id"], round(mx, 3), round(my, 3))
                        spots = list(self.light.get("spots", []) or [])
                        spots.append({"x": mx, "y": my, "size": self.light.get("spot_size", 0.7),
                                      "soft": self.light.get("spot_soft", 2.0), "tilt": 0.0,
                                      "dir": 90.0, "gain": 1.0, "col": [1.0, 1.0, 1.0]})
                        self.light["spots"] = spots
                        self.light["spot_mix"] = self.light.get("spot_mix", 0.0) or 1.0
                        self.active = len(spots)
        except Exception as ex:
            self.status = "Error: %s" % ex
        self.update()

    def keyPressEvent(self, e):
        if self.light is None:
            return
        if e.key() == QtCore.Qt.Key_L and e.modifiers() == QtCore.Qt.NoModifier:
            self.toggle_shape()                          # 0.44.4.8
            return
        if e.key() in (QtCore.Qt.Key_Delete, QtCore.Qt.Key_Backspace) and self.active > 0:
            fn = getattr(self.io, "spot_remove", None)
            try:
                if fn is not None:
                    fn(self.light["id"], self.active)
                    spots = list(self.light.get("spots", []) or [])
                    del spots[self.active - 1]
                    self.light["spots"] = spots
                    self.active -= 1
            except Exception as ex:
                self.status = "Error: %s" % ex
            self.update()
            return
        QtWidgets.QWidget.keyPressEvent(self, e)

    def _pick_color(self, index):
        prm = spot_params(self.light, index)
        r, g, b = (clamp(float(c), 0.0, 1.0) for c in prm["rgb"])
        col = QtWidgets.QColorDialog.getColor(
            QtGui.QColor(int(r * 255), int(g * 255), int(b * 255)), self,
            "Color of lamp %d" % (index + 1))
        if not col.isValid():
            return
        vals = {"r": col.redF(), "g": col.greenF(), "b": col.blueF()}
        try:
            fn = getattr(self.io, "spot_edit", None)
            if fn is not None:
                fn(self.light["id"], index, vals, False)
            self.light = with_spot(self.light, index,
                                   dict(prm, rgb=(vals["r"], vals["g"], vals["b"])))
        except Exception as ex:
            self.status = "Error: %s" % ex
        self.update()

    def wheelEvent(self, e):
        if self.light is None:
            return
        steps = (e.angleDelta().y() or e.angleDelta().x()) / 120.0   # Alt: macOS scrolls sideways
        if not steps:
            return
        L = self.light
        mods = e.modifiers()
        idx = min(self.active, spot_count(L) - 1)
        prm = spot_params(L, idx)
        # 0.44.3: gesture table (qkCore.gestures), as in the render view: wheel = strength
        # (1/3 EV), Shift = size, Cmd = softness, Alt = distance of the light.
        # The gradient share (slSpotMix) is in the lamp menu of the render view.
        from qkCore import gestures as G
        act = G.wheel_action(G.LAMP, bool(mods & QtCore.Qt.ShiftModifier),
                             bool(mods & (QtCore.Qt.ControlModifier | QtCore.Qt.MetaModifier)),
                             bool(mods & QtCore.Qt.AltModifier))
        if act == G.DISTANCE:
            if int(L.get("type", 0) or 0) <= 0 or not hasattr(self.io, "set") or "distance" not in L:
                self.status = "Alt+wheel: distance – HDR lights and backdrop lamps have none"
                self.update()
                e.accept()
                return
            val = clamp(float(L.get("distance", 1.0) or 1.0) / G.DIST_FACTOR ** steps, 0.02, 50.0)
            L["distance"] = val
            send = lambda live: self.io.set(L["id"], "slDistance", val, live)
        elif act == G.SOFTNESS:
            val = clamp(prm["spot_soft"] * G.LAMP_SOFT_FACTOR ** steps, *SOFT_RANGE)
            self.light = L = with_spot(L, idx, dict(prm, spot_soft=val))
            send = lambda live: self._edit(idx, {"soft": val}, live)
        elif act == G.SIZE:
            val = clamp(prm["spot_size"] * G.SIZE_FACTOR ** steps, *SIZE_RANGE)
            self.light = L = with_spot(L, idx, dict(prm, spot_size=val))
            send = lambda live: self._edit(idx, {"size": val}, live)
        else:
            st_ = G.wheel_steps(G.INTENSITY, steps)               # 0.44.4.20: down = darker
            val = clamp(max(prm["gain"], 1.0 / 16.0) * 2.0 ** (st_ * G.EV_PER_NOTCH), 0.0, 4.0)
            self.light = L = with_spot(L, idx, dict(prm, gain=val))
            send = lambda live: self._edit(idx, {"gain": val}, live)
        self._live_begin()
        try:
            send(True)
        except TypeError:
            pass
        except Exception as ex:
            self.status = "Error: %s" % ex
        self._wheel_pending = send
        self._wheel_timer.start(WHEEL_IDLE_MS)
        self.update()
        e.accept()

    def _wheel_done(self):
        send, self._wheel_pending = self._wheel_pending, None
        if send:
            try:
                send(False)
            except Exception as ex:
                self.status = "Error: %s" % ex
        self._live_end()


class _BgIO(object):
    """Translates the scrim editor's spot calls to the background
    spots (studio.bgSpot*)."""
    KEYMAP = {"slSpotSize": "size", "slSpotSoft": "soft", "slSpotGain": "gain"}

    def __init__(self, io):
        self.io = io

    def live_begin(self):
        fn = getattr(self.io, "live_begin", None)
        if fn:
            fn()

    def live_end(self):
        fn = getattr(self.io, "live_end", None)
        if fn:
            fn()

    def spot(self, rid, x, y, mix=None, live=False, tilt=None, tilt_dir=None):
        vals = {"x": x, "y": y}
        if tilt is not None:
            vals["tilt"] = tilt
        if tilt_dir is not None:
            vals["dir"] = tilt_dir
        self.io.bg_spot_edit(0, vals, live)

    def set(self, rid, chan, v, live=False):
        if chan in self.KEYMAP:
            self.io.bg_spot_edit(0, {self.KEYMAP[chan]: v}, live)

    def spot_edit(self, rid, index, values, live=False):
        self.io.bg_spot_edit(index, values, live)

    def spot_add(self, rid, x, y):
        self.io.bg_spot_add(x, y)

    def spot_remove(self, rid, index):
        self.io.bg_spot_remove(index)


def bg_light(view):
    """Pseudo light for the editor from io.bg_view()."""
    spots = list(view.get("spots") or [])
    first = spots[0] if spots else {}
    rgb = tuple(first.get("col", (1.0, 1.0, 1.0)))
    gain = float(first.get("gain", 1.0))
    return {"id": "__bg__", "name": "Backdrop", "type": 1, "is_bg": True,
            "selected": True, "stretch": float(view.get("aspect", 16 / 9.0)),
            "rotation": 0.0, "spot_mix": 1.0 if spots else 0.0,
            "spot_x": first.get("x", 0.0), "spot_y": first.get("y", 0.0),
            "spot_size": first.get("size", 0.5), "spot_soft": first.get("soft", 2.0),
            "spot_tilt": first.get("tilt", 0.0), "spot_tilt_dir": first.get("dir", 90.0),
            "spot_rgb": rgb, "spot_gain": gain, "spot_col": tuple(c * gain for c in rgb),
            "spots": spots[1:], "kelvin": 5600, "use_kelvin": 0}


class BackgroundEditor(ScrimEditor):
    """Background mode of the light editor (0.16): the image of the background
    plane (as the camera sees it) with light pools that you set like spots on
    a scrim: double-click = new pool, drag crosshair, rings,
    tilt, right-click = colour, Ctrl+wheel = level, Del = delete."""

    def __init__(self, io, parent=None):
        self.real_io = io
        ScrimEditor.__init__(self, _BgIO(io), parent)
        self._base = None            # (file, float image downscaled)

    def set_view(self, view):
        if self._drag is not None or self._wheel_pending is not None:
            return
        self.view_data = view or {}
        f = self.view_data.get("file")
        img = self.view_data.get("image")
        if img is not None and (self._base is None or self._base[0] != f):
            step = max(1, img.shape[1] // 192)
            self._base = (f, img[::step, ::step].copy())
        elif img is None:
            self._base = None
        self.light = bg_light(self.view_data)
        self.active = min(self.active, spot_count(self.light) - 1)
        self._img_key = None
        self.update()

    def set_lights(self, lights):
        pass                          # no light -- the background comes via set_view

    def _make_image(self, L):
        import numpy as np
        from qkCore import lobe
        if self._base is not None:
            base = self._base[1]
            h, w = base.shape[:2]
        else:
            w, h = 192, max(8, int(192 / max(float(L.get("stretch", 1.6)), 0.1)))
            base = np.full((h, w, 3), 0.05, dtype="float32")
        x = (np.arange(w) + 0.5) / w * 2.0 - 1.0
        y = 1.0 - (np.arange(h) + 0.5) / h * 2.0
        x, y = np.meshgrid(x, y)
        img = base
        if float(L.get("spot_mix", 0.0)) > 0:
            img = base + lobe.spot_field(x, y, _lobe_light(L))
        img = np.maximum(img, 0.0)
        img = img / (1.0 + img)
        arr = (np.clip(img, 0.0, 1.0) ** (1.0 / 2.2) * 255.0 + 0.5).astype("uint8")
        arr = np.ascontiguousarray(arr)
        q = QtGui.QImage(arr.data, w, h, 3 * w, QtGui.QImage.Format_RGB888)
        return q.copy()

    def mousePressEvent(self, e):
        # No pool yet: the first drag creates it at the click point
        if self.light is not None and float(self.light.get("spot_mix", 0.0)) <= 0 \
                and e.button() == QtCore.Qt.LeftButton:
            v = self.view(self.light)
            pos = self._pos(e)
            mx, my = v.from_px(pos.x(), pos.y())
            if abs(mx) <= 1.0 and abs(my) <= 1.0:
                try:
                    self.real_io.bg_spot_add(round(mx, 3), round(my, 3))
                    self.light = bg_light({"aspect": self.light["stretch"],
                                           "spots": [{"x": mx, "y": my}]})
                except Exception as ex:
                    self.status = "Error: %s" % ex
        ScrimEditor.mousePressEvent(self, e)


def LightMapPanel(io, parent=None):
    """0.27: the Light Studio window has been rebuilt (studio_window)."""
    from qkLight_ui.studio_window import StudioWindow
    return StudioWindow(io, parent)
