# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Light map (Qt): the studio as a world map -- all lights at a glance.

Equirectangular view of the directions around the product:
    horizontal  azimuth -180 .. +180  (center = front = camera side, +Z)
    vertical    elevation +90 (top) .. -90 (bottom), horizon in the middle
Background: the sphere lights as a real lat-long image (qkCore.lobe,
same formula as the bake), tone-mapped. Area lights appear as an
outline at their size (angle seen from the pivot).

Controls (0.8: everything LIVE, one gesture = one undo step)
    Click                 select light
    Drag                  direction (azimuth/elevation)
    Alt + drag            distance (up = farther away; area lights only)
    Shift + drag          drag a copy (0.35.5)
    Shift+Alt + drag      rotation (left/right)
    Mouse wheel           size            Shift + wheel  stretch
    Alt + wheel           distance        Cmd/Ctrl + wheel  rotation (5 deg)
    Double-click          solo on/off
    Zoom (0.35.16)        wheel on empty space or Ctrl/Cmd+Shift+wheel: zoom to mouse;
                          middle mouse button drag: pan;
                          double-click empty space: whole map. From 2x the
                          selected area light shows the spot handles (core ■,
                          softness ○) as in the scrim editor.
Live: during the gesture the commands run in Modo's refire mode
(io.live_begin / live_end) -- each step replaces the previous one, undo sees
only the result. Sphere lights are baked coarse meanwhile, fine on release.
Writes exclusively via io.* (-> studio.* commands), reads by
polling like the mixer. Testable without Modo (tests/test_lightmap.py).

io must provide:  snapshot() -> [dict]   select(id)
                 aim(id, az, el, live=False)   set(id, chan, value, live=False)
                 optional: live_begin() / live_end(), backdrop()
Snapshot keys (in addition to the mixer): azimuth, elevation, size,
stretch, rotation, hardness, feather, type, selected.
"""

import math

from PySide6 import QtCore, QtGui, QtWidgets

POLL_MS = 400
LIVE_MS = 60                     # at most ~16 updates/s during a gesture
LIVE_APPLY_MS = 120              # 0.44.2: luminaires follow live, at most ~8 updates/s
LIVE_APPLY = False               # 0.35.17: preview only while dragging, apply on
                                 # release (as in the render view; LIVE: dragging was laggy)
DRAG_DEADZONE = 3.0              # px: a small wobble on click moves nothing
WHEEL_IDLE_MS = 450              # wheel gesture ends after this pause
TUNE_IDLE_MS = 220               # 0.44.3: wheel on a light -> one studio.octaneTune after this pause
DRAG_PX_PER_STOP = 150.0         # Alt+drag: 150 px = distance x2
LOW_ALPHA = 60                     # 0.35.6: opacity of lights without focus
DRAG_DEG_PER_PX = 0.5            # Shift+drag: rotation
BG_W, BG_H = 360, 180            # resolution of the background bake
WHEEL_STEP = 2.0 ** (1.0 / 8.0)  # 8 notches = factor 2
ZOOM_MAX = 24.0
ZOOM_MIN = 0.4               # 0.44.4.20 (Leonard): further out when handles go past the edge
ZOOM_HANDLES = 2.0               # from this zoom on: spot handles in the box
LAMP_MIN_PX = 22.0               # 0.41.3: lamp handles once the light appears this large
LAMP_LIVE_MS = 60                # 0.41.3: lamps live while dragging, at most every 60 ms
TILT_MAX, TILT_BASE, TILT_SPAN = 80.0, 0.25, 0.75     # as in studio_markerlib (spot tilt)


# ---------------------------------------------------------------- mapping
def to_xy(az, el, w, h, az0=0.0):
    """Azimuth/elevation (degrees) -> pixel in a w x h widget.
    az0: azimuth at the image center (0.18: center the map on the camera)."""
    az = ((float(az) - float(az0) + 180.0) % 360.0) - 180.0
    return (0.5 + az / 360.0) * w, (0.5 - float(el) / 180.0) * h


def from_xy(x, y, w, h, az0=0.0):
    az = (float(x) / max(w, 1) - 0.5) * 360.0 + float(az0)
    az = ((az + 180.0) % 360.0) - 180.0
    el = (0.5 - float(y) / max(h, 1)) * 180.0
    return az, max(-90.0, min(90.0, el))


def edge_extent(t, side):
    """0.44.2: edge side (+1/-1) to card coordinate t, the other one stays
    put -> (factor of the half edge, new center) in old card units."""
    fixed = -float(side)
    lo, hi = sorted((fixed, float(t)))
    if hi - lo < 0.1:
        lo, hi = (fixed, fixed + 0.1) if fixed < 0 else (fixed - 0.1, fixed)
    return (hi - lo) / 2.0, (hi + lo) / 2.0


def shape_path(L, rx, ry):
    """0.41.5: outline by light type (around 0, 0): sphere/spot ellipse, octa
    octagon, softbox/strip rectangle."""
    path = QtGui.QPainterPath()
    t = int(L.get("type", 0) or 0)
    name = ("kugel", "softbox", "strip", "octa", "spot")[t] if 0 <= t < 5 else "softbox"
    if name == "kugel":                     # 0.46.2: HDR light with its own shape
        name = {"rect": "softbox", "octa": "octa"}.get(L.get("hdr_shape"), "kugel")
    if name in ("kugel", "spot"):
        path.addEllipse(QtCore.QRectF(-rx, -ry, 2 * rx, 2 * ry))
    elif name == "octa":
        pts = [QtCore.QPointF(rx * math.cos(math.radians(22.5 + 45 * k)),
                              ry * math.sin(math.radians(22.5 + 45 * k))) for k in range(8)]
        path.addPolygon(QtGui.QPolygonF(pts))
        path.closeSubpath()
    else:
        path.addRect(QtCore.QRectF(-rx, -ry, 2 * rx, 2 * ry))
    return path


def _seg_dist(p, a, b):
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 < 1e-12 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L2))
    return math.hypot(p[0] - (ax + t * dx), p[1] - (ay + t * dy))


def SCR_count(L):
    from qkLight_ui import scrim as SCR
    return SCR.spot_count(L)


def _make_ctl(mapw):
    """Invisible scrim editor as the control logic of the light map (0.41.3).
    It is never shown; view, repaint, cursor and dialogs go
    through the light map."""
    from qkLight_ui import scrim as SCR

    class _MapScrim(SCR.ScrimEditor):
        MIRRORED = getattr(mapw, "MIRROR", 1.0) < 0     # 0.44.4.8: map mirrored (presets left/right)

        def view(self, L):
            return mapw._screen_view(L)

        def update(self, *a):
            mapw.update()

        def setCursor(self, cur):
            mapw.setCursor(cur)

        def _pick_color(self, index):
            prm = SCR.spot_params(self.light, index)
            r, g, b = (SCR.clamp(float(x), 0.0, 1.0) for x in prm["rgb"])
            col = QtWidgets.QColorDialog.getColor(QtGui.QColor(int(r * 255), int(g * 255), int(b * 255)),
                                                  mapw, "Color of lamp %d" % (index + 1))
            if not col.isValid():
                return
            vals = {"r": col.redF(), "g": col.greenF(), "b": col.blueF()}
            try:
                self.io.spot_edit(self.light["id"], index, vals, False)
                self.light = SCR.with_spot(self.light, index, dict(prm, rgb=(vals["r"], vals["g"], vals["b"])))
            except Exception as ex:
                self.status = "Error: %s" % ex
            mapw.refresh(force=True)

        def _wheel_done(self):
            SCR.ScrimEditor._wheel_done(self)
            mapw.refresh(force=True)

    c = _MapScrim(mapw.io)
    c.hide()
    return c


def footprint(light, w, h):
    """Semi-axes (px) of a light's ellipse. Sphere: size is the
    angular radius; area: size is the card height (angle), so half.
    Towards the sides the width is stretched by 1/cos(el) (map!)."""
    size = float(light.get("size", 20.0))
    stretch = float(light.get("stretch", 1.0))
    if int(light.get("type", 0) or 0) > 0:
        size *= 0.5
    ce = max(math.cos(math.radians(float(light.get("elevation", 0.0)))), 0.08)
    rx = size * stretch / 360.0 * w / ce
    ry = size / 180.0 * h
    return rx, ry


# ---------------------------------------------------------------- 0.48.8 HDR shape on the sphere
# Leonard (Light_04 with el 63°, rotation 43°): "should the shapes adapt to the
# light?" -- an HDR light lies on the sphere; on the unrolled
# map its edge is curved. Card coordinates as in qkCore.lobe.lobe_mask:
# x along T (right, seen from outside), y along B, gamma = angle to center,
# x*au = gamma*cos(phi), y*av = gamma*sin(phi), phi in world + rotation.
def _hdr_frame(light):
    az = math.radians(float(light.get("azimuth", 0.0)))
    el = math.radians(float(light.get("elevation", 0.0)))
    ce = math.cos(el)
    D = (ce * math.sin(az), math.sin(el), ce * math.cos(az))
    up = (0.0, 1.0, 0.0) if abs(D[1]) < 0.999 else (1.0, 0.0, 0.0)
    T = (up[1] * D[2] - up[2] * D[1], up[2] * D[0] - up[0] * D[2], up[0] * D[1] - up[1] * D[0])
    n = math.sqrt(sum(c * c for c in T)) or 1.0
    T = tuple(c / n for c in T)
    B = (D[1] * T[2] - D[2] * T[1], D[2] * T[0] - D[0] * T[2], D[0] * T[1] - D[1] * T[0])
    size = math.radians(float(light.get("size", 20.0)))
    au = size * max(float(light.get("stretch", 1.0) or 1.0), 0.01)
    return D, T, B, au, size, math.radians(float(light.get("rotation", 0.0) or 0.0))


def hdr_card_to_dir(light, x, y):
    """Card point (x, y) of an HDR light -> (azimuth, elevation) in degrees."""
    D, T, B, au, av, rot = _hdr_frame(light)
    gx, gy = float(x) * au, float(y) * av
    g = math.hypot(gx, gy)
    ph = math.atan2(gy, gx) + rot
    cg, sg = math.cos(g), math.sin(g)
    d = [cg * D[i] + sg * (math.cos(ph) * T[i] + math.sin(ph) * B[i]) for i in range(3)]
    el = math.degrees(math.asin(max(-1.0, min(1.0, d[1]))))
    az = math.degrees(math.atan2(d[0], d[2]))
    return az, el


def hdr_dir_to_card(light, az, el):
    """(Azimuth, elevation) in degrees -> card point of the HDR light."""
    D, T, B, au, av, rot = _hdr_frame(light)
    a, e = math.radians(float(az)), math.radians(float(el))
    ce = math.cos(e)
    d = (ce * math.sin(a), math.sin(e), ce * math.cos(a))
    cg = max(-1.0, min(1.0, sum(p * q for p, q in zip(d, D))))
    g = math.acos(cg)
    o = [d[i] - cg * D[i] for i in range(3)]
    ph = math.atan2(sum(p * q for p, q in zip(o, B)), sum(p * q for p, q in zip(o, T))) - rot
    return g * math.cos(ph) / max(au, 1e-9), g * math.sin(ph) / max(av, 1e-9)


def hdr_outline(light, n=24):
    """Edge of the shape in card coordinates (like lobe.shape_norm = 1)."""
    shape = str(light.get("hdr_shape", "") or "round")
    if shape == "rect":
        pts = []
        for (x0, y0), (x1, y1) in (((1, -1), (1, 1)), ((1, 1), (-1, 1)), ((-1, 1), (-1, -1)), ((-1, -1), (1, -1))):
            pts += [(x0 + (x1 - x0) * k / n, y0 + (y1 - y0) * k / n) for k in range(n)]
        return pts
    if shape == "octa":
        vs = [(math.cos(math.radians(22.5 + 45 * k)), math.sin(math.radians(22.5 + 45 * k))) for k in range(8)]
        m = max(2, n // 4)
        pts = []
        for k in range(8):
            (x0, y0), (x1, y1) = vs[k], vs[(k + 1) % 8]
            pts += [(x0 + (x1 - x0) * j / m, y0 + (y1 - y0) * j / m) for j in range(m)]
        return pts
    return [(math.cos(2 * math.pi * k / (4 * n)), math.sin(2 * math.pi * k / (4 * n))) for k in range(4 * n)]


def hdr_map_points(light, pts, w, h, az0=0.0, off=0.0):
    """0.48.9: many card points at once (compute the frame only once --
    0.48.8 computed it per point; Leonard: "scaling and rotating is very laggy")."""
    D, T, B, au, av, rot = _hdr_frame(light)
    az_c = float(light.get("azimuth", 0.0))
    cx, _cy = to_xy(az_c, float(light.get("elevation", 0.0)), w, h, az0)
    out = []
    for x, y in pts:
        gx, gy = float(x) * au, float(y) * av
        g = math.hypot(gx, gy)
        ph = math.atan2(gy, gx) + rot
        cg, sg, cp, sp = math.cos(g), math.sin(g), math.cos(ph), math.sin(ph)
        d0 = cg * D[0] + sg * (cp * T[0] + sp * B[0])
        d1 = cg * D[1] + sg * (cp * T[1] + sp * B[1])
        d2 = cg * D[2] + sg * (cp * T[2] + sp * B[2])
        el = math.degrees(math.asin(max(-1.0, min(1.0, d1))))
        az = math.degrees(math.atan2(d0, d2))
        da = ((az - az_c + 180.0) % 360.0) - 180.0
        out.append((cx + da / 360.0 * w + float(off), (0.5 - el / 180.0) * h))
    return out


def hdr_map_point(light, x, y, w, h, az0=0.0, off=0.0):
    """Card point -> point on the light map (no jump at the seam: azimuth
    continuous towards the light's center)."""
    az_c = float(light.get("azimuth", 0.0))
    cx, _cy = to_xy(az_c, float(light.get("elevation", 0.0)), w, h, az0)
    az, el = hdr_card_to_dir(light, x, y)
    da = ((az - az_c + 180.0) % 360.0) - 180.0
    return cx + da / 360.0 * w + float(off), (0.5 - el / 180.0) * h


def hdr_map_to_card(light, mx, my, w, h, az0=0.0, off=0.0):
    az_c = float(light.get("azimuth", 0.0))
    cx, _cy = to_xy(az_c, float(light.get("elevation", 0.0)), w, h, az0)
    az = az_c + (float(mx) - float(off) - cx) / max(w, 1) * 360.0
    el = max(-90.0, min(90.0, (0.5 - float(my) / max(h, 1)) * 180.0))
    return hdr_dir_to_card(light, az, el)


class SphereView(object):
    """0.48.8: like scrim.CardView (to_px/from_px, cx/cy/hw/hh/rot for the
    size), but for an HDR light on the sphere: card point -> direction ->
    light map -> screen (vt = zoom/mirroring of the widget)."""

    def __init__(self, light, w, h, az0, off, vt, flat):
        self.L, self.w, self.h, self.az0, self.off = light, w, h, az0, off
        self.vt = vt
        self._inv, _ok = vt.inverted()
        self.cx, self.cy, self.hw, self.hh, self.rot = flat.cx, flat.cy, flat.hw, flat.hh, flat.rot

    def to_px(self, x, y):
        mx, my = hdr_map_point(self.L, x, y, self.w, self.h, self.az0, self.off)
        q = self.vt.map(QtCore.QPointF(mx, my))
        return q.x(), q.y()

    def from_px(self, px, py):
        m = self._inv.map(QtCore.QPointF(px, py))
        return hdr_map_to_card(self.L, m.x(), m.y(), self.w, self.h, self.az0, self.off)


def spot_offset(light, rx, ry):
    """Core of the spot gradient in pixels relative to the light center (before
    rotation). Card coordinates = view from outside like the light map;
    screen y points down."""
    return (float(light.get("spot_x", 0.0) or 0.0) * rx,
            -float(light.get("spot_y", 0.0) or 0.0) * ry)


def spot_from_drag(x0, y0, dx, dy, rx, ry, rotation):
    """New spot position (card coordinates) after a drag by dx, dy pixels.
    Inverse of spot_offset incl. the drawing rotation (-rotation)."""
    a = math.radians(float(rotation))
    # rotate the screen delta back into the rotated light frame
    lx_ = dx * math.cos(a) - dy * math.sin(a)
    ly_ = dx * math.sin(a) + dy * math.cos(a)
    x = x0 + lx_ / max(rx, 1.0)
    y = y0 - ly_ / max(ry, 1.0)
    return max(-1.5, min(1.5, x)), max(-1.5, min(1.5, y))


class _ZoomPainter(QtGui.QPainter):
    """0.35.16: when drawing zoomed, lines stay thin (cosmetic)
    and labels stay at normal size."""

    def setPen(self, pen):
        if isinstance(pen, QtGui.QPen):
            pen = QtGui.QPen(pen)
            pen.setCosmetic(True)
        elif isinstance(pen, QtGui.QColor):
            pen = QtGui.QPen(pen)
            pen.setCosmetic(True)
        QtGui.QPainter.setPen(self, pen)

    def drawText(self, *a):
        t = self.transform()
        if len(a) == 2 and isinstance(a[0], QtCore.QPointF) and not t.isIdentity():
            q = t.map(a[0])
            self.save()
            self.resetTransform()
            QtGui.QPainter.drawText(self, q, a[1])
            self.restore()
            return
        QtGui.QPainter.drawText(self, *a)


def tonemap(img):
    """float (H, W, 3) linear -> uint8 RGB, Reinhard + sRGB-Gamma."""
    import numpy as np
    x = np.maximum(img, 0.0)
    x = x / (1.0 + x)
    x = np.power(x, 1.0 / 2.2)
    return (np.clip(x, 0.0, 1.0) * 255.0 + 0.5).astype("uint8")


def bake_background(lights, backdrop=None, gain=1.0, base=(0.02, 0.02, 0.02), env=None):
    """Lat-long image of the sphere lights + studio gradient (or None without numpy).
    0.44.2: env = {img, rot, power} -- environment HDR underneath."""
    try:
        import numpy as np
        from qkCore import lobe
    except Exception:
        return None
    params = []
    for L in lights:
        if int(L.get("type", 0) or 0) > 0:
            continue
        params.append(dict(
            azimuth=float(L.get("azimuth", 0.0)), elevation=float(L.get("elevation", 30.0)),
            size=float(L.get("size", 20.0)), stretch=float(L.get("stretch", 1.0)),
            rotation=float(L.get("rotation", 0.0)), hardness=float(L.get("hardness", 0.35)),
            feather=float(L.get("feather", 1.0)), intensity=float(L.get("intensity", 1.0)),
            kelvin=float(L.get("kelvin", 5600.0)), use_kelvin=bool(L.get("use_kelvin", 1)),
            gate=0.0 if not L.get("on", True) else 1.0,
            spot_mix=float(L.get("spot_mix", 0.0) or 0.0),
            spot_size=float(L.get("spot_size", 0.7) or 0.7),
            spot_soft=float(L.get("spot_soft", 2.0) or 2.0),
            spot_tilt=float(L.get("spot_tilt", 0.0) or 0.0),
            spot_tilt_dir=float(L.get("spot_tilt_dir", 90.0) or 0.0),
            spot_col=tuple(L.get("spot_col", (1.0, 1.0, 1.0))),
            spots=list(L.get("spots", []) or []),
            tint=tuple(L.get("tint", (1.0, 1.0, 1.0))),
            spot_x=float(L.get("spot_x", 0.0) or 0.0),
            spot_y=float(L.get("spot_y", 0.0) or 0.0),
            hdr_shape=L.get("hdr_shape", "round")))
    img = lobe.bake_cached(params, BG_W, BG_H, base=tuple(base),
                           backdrop=backdrop, backdrop_gain=gain)
    if env is not None and env.get("img") is not None:
        try:
            from qkCore import envmap
            grid = lobe._GRID_CACHE.get((BG_W, BG_H, lobe.AZ_OFFSET_DEG, lobe.U_SIGN))
            img = img + float(env.get("power", 1.0)) * envmap.kit_from_env(
                env["img"], float(env.get("rot", 0.0)), BG_W, BG_H, grid=grid)
        except Exception:
            pass
    return np.ascontiguousarray(tonemap(img))


def light_color(L):
    """Display color of a light (Kelvin, tone-mapped)."""
    try:
        from qkCore import photometry as PH
        r, g, b = PH.kelvin_rgb_wb(float(L.get("kelvin", 5600.0))) if L.get("use_kelvin", 1) \
            else (1.0, 1.0, 1.0)
    except Exception:
        r = g = b = 1.0
    t = L.get("tint", (1.0, 1.0, 1.0)) or (1.0, 1.0, 1.0)      # 0.14 color filter
    r, g, b = r * float(t[0]), g * float(t[1]), b * float(t[2])
    m = max(r, g, b, 1e-6)
    return QtGui.QColor(int(255 * r / m), int(255 * g / m), int(255 * b / m))


# ---------------------------------------------------------------- widget
try:
    from qkLight_ui.scrim import WHEEL_IDLE_MS as SCR_WHEEL_IDLE_MS
except Exception:
    SCR_WHEEL_IDLE_MS = 350


class LightMap(QtWidgets.QWidget):

    def __init__(self, io, parent=None):
        QtWidgets.QWidget.__init__(self, parent)
        self.io = io
        self.lights = []
        self._sig = None
        self._bg = None             # QImage
        self._bg_sig = None
        self._drag = None           # dict(id, dx, dy, az, el)
        self._hover = None
        self.setMouseTracking(True)
        self.setFocusPolicy(QtCore.Qt.ClickFocus)            # 0.41.2: Del for lamps
        self.setMinimumSize(240, 120)                  # 0.46.1: narrower Light Studio (was 360 x 180)
        self.status = ""
        self.listeners = []         # f(lights) after each refresh (scrim editor, 0.11)
        self.studio = {}            # 0.15: studio as its own "light"
        self.frame = []             # 0.17: camera frame [(az, el)]
        self.center_cam = True      # 0.18: center the map on the camera
        self.chips = True           # 0.27: chips in the map (False: window header bar)
        self.az0 = 0.0
        self.zoom = 1.0             # 0.35.16: map zoom
        self.zc = None              # map point at the view center (None = center)
        self._pan = None
        self.studio_selected = False
        self.studio_listeners = []  # f(state, selected)
        self._make_cats()                                    # 0.41.1: categories
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self._poll)              # 0.45.4: only on change
        self.timer.start(POLL_MS)
        self.refresh(force=True)

    # ------------------------------------------------------------ Categories (0.41.1)
    CATS = (("env", "Environment", "The HDR image of the environment, turned and scaled like in Octane"
             " (with a studio it lies behind the studio sphere: the camera sees it, the product does not)"),
            ("bg", "Backdrop", "Camera frame and backdrop lamps"),
            ("hdr", "HDR Lights", "HDR lights (baked into the studio HDR) and their image in the map"),
            ("phys", "Area Lights", "Area lights: Softbox, Strip, Octa, Spot, Flags"))

    def _make_cats(self):
        st = QtCore.QSettings("qkLight", "Lichtkarte")
        self.show_cat = {}
        self.cat_btns = {}
        css = ("QToolButton { color: #ddd; background: rgba(0,0,0,150); border: 1px solid #555;"
               " border-radius: 4px; padding: 2px 7px; }"
               "QToolButton:checked { background: rgba(201,138,43,220); color: #111; border-color: #c98a2b; }")
        for key, text, tip in self.CATS:
            on = str(st.value("cat_" + key, "1")) not in ("0", "false", "False")
            self.show_cat[key] = on
            b = QtWidgets.QToolButton(self)
            b.setText(text)
            b.setToolTip(tip + " – show/hide")
            b.setCheckable(True)
            b.setChecked(on)
            b.setStyleSheet(css)
            b.toggled.connect(lambda v, k=key: self._set_cat(k, v))
            self.cat_btns[key] = b
        # 0.41.2: display -- black background, lights opaque
        self.black_bg = str(st.value("black_bg", "0")) in ("1", "true", "True")
        self.opaque = str(st.value("opaque", "0")) in ("1", "true", "True")
        self.disp_btns = {}
        # 0.44.2 (Leonard): show and grab luminaire lamps only in edit mode
        self.edit_lamps = False
        b = QtWidgets.QToolButton(self)
        b.setText("Edit Lamps")
        b.setToolTip("Show and edit the lamps on the selected light (key E). Off: the map shows the lights only")
        b.setCheckable(True)
        b.setChecked(False)
        b.setStyleSheet(css)
        b.toggled.connect(self.set_edit_lamps)
        self.disp_btns["edit_lamps"] = b
        b = QtWidgets.QToolButton(self)                      # 0.44.2: lamp shape
        b.setText("Linear")
        b.setToolTip("Lamp shape of the active lamp: linear gradient (full up to the lamp line, then"
                     " falling off like a softbox held against the scrim) instead of a spot")
        b.setCheckable(True)
        b.setStyleSheet(css)
        b.clicked.connect(lambda *_a: self.set_lamp_linear(self.disp_btns["lamp_linear"].isChecked()))
        b.hide()
        self.disp_btns["lamp_linear"] = b
        self.show_legend = False                             # 0.44.3: "?" -- all gestures
        b = QtWidgets.QToolButton(self)
        b.setText("?")
        b.setToolTip("All gestures (key ?)")
        b.setCheckable(True)
        b.setStyleSheet(css)
        b.toggled.connect(lambda v: self.set_legend(v))
        self.disp_btns["help"] = b
        for key, text, tip in (("black_bg", "Black", "Map on black (without the HDR image)"),
                               ("opaque", "Opaque", "Show area lights opaque instead of translucent")):
            b = QtWidgets.QToolButton(self)
            b.setText(text)
            b.setToolTip(tip)
            b.setCheckable(True)
            b.setChecked(getattr(self, key))
            b.setStyleSheet(css)
            b.toggled.connect(lambda v, k=key: self._set_disp(k, v))
            self.disp_btns[key] = b
        self._place_cats()

    def _lamp_target(self):
        """(light dict, lamp index) of the active lamp of the selected light
        or (None, 0)."""
        L = next((x for x in self.lights if x.get("selected")), None)
        if L is None:
            return None, 0
        idx = 0
        if int(L.get("type", 0) or 0) > 0:
            try:
                c = self._ctl_sync()
                idx = int(c.active) if c.light is not None and c.light.get("id") == L.get("id") else 0
            except Exception:
                idx = 0
        return L, idx

    def lamp_is_linear(self):
        L, idx = self._lamp_target()
        if L is None:
            return False
        sh = L.get("spot_shape", 0.0) if idx == 0 else ((L.get("spots") or [{}] * idx)[idx - 1] or {}).get("shape", 0.0)
        return float(sh or 0.0) >= 0.5

    def set_lamp_linear(self, on):
        """0.44.2: active lamp linear (True) or spot (False)."""
        L, idx = self._lamp_target()
        if L is None:
            self.status = "Select a light first"
        else:
            self._call(self.io.spot_edit, L["id"], idx, {"shape": 1.0 if on else 0.0})
            self.refresh(force=True)
        self._sync_lamp_btn()
        self.update()

    def _sync_lamp_btn(self):
        b = getattr(self, "disp_btns", {}).get("lamp_linear")
        if b is None:
            return
        L, _idx = self._lamp_target()
        vis = bool(self.edit_lamps and L is not None)
        if b.isVisible() != vis:
            b.setVisible(vis)
            self._place_cats()
        if vis and b.isChecked() != self.lamp_is_linear():
            b.blockSignals(True)
            b.setChecked(self.lamp_is_linear())
            b.blockSignals(False)

    def set_edit_lamps(self, on):
        """0.44.2: lamp edit mode (button "Edit Lamps", key E)."""
        self.edit_lamps = bool(on)
        b = getattr(self, "disp_btns", {}).get("edit_lamps")
        if b is not None and b.isChecked() != self.edit_lamps:
            b.blockSignals(True)
            b.setChecked(self.edit_lamps)
            b.blockSignals(False)
        self.status = ("Edit lamps: drag a lamp · arrow tip = direction · double-click = new · "
                       "L = round/gradient · E = done" if on else "")
        self._sync_lamp_btn()
        self._ramp_tick()
        self.update()

    # ------------------------------------------------------------ 0.44.4.8: ramp
    RAMP_POS = (8, 58)

    def _ramp(self):
        """Profile ramp of the active lamp (as in the render view), only in edit
        mode. Separate io object (focus/range live on the io), so the
        ramp in the render view stays independent."""
        if "_rampw" in self.__dict__:
            return self._rampw
        rp = None
        import sys as _sys
        cls = type(self.io)
        cls = getattr(_sys.modules.get(cls.__module__), cls.__name__, cls)   # after reload: current class
        if hasattr(cls, "ramp_state"):
            try:
                from qkLight_ui import ramp as RPUI
                rio = cls()
                rp = RPUI.RampPanel(rio, self)
                rp.after = lambda: self.refresh(force=True)
                rp.hide()
                t = QtCore.QTimer(self)
                t.timeout.connect(self._ramp_tick)
                t.start(300)
                self._ramp_timer = t
            except Exception as ex:
                self.status = "Ramp: %s" % ex
                rp = None
        self._rampw = rp
        return rp

    def _props(self):
        """0.44.4.15 (Leonard: "could lamp properties open on the
        right?"): panel with the active lamp's values at the right edge."""
        if "_propsw" in self.__dict__:
            return self._propsw
        pw = None
        if hasattr(self.io, "spot_edit"):
            try:
                from qkLight_ui import lampprops as LP
                pw = LP.LampProps(self.io, self)
                pw.after = lambda: self.refresh(force=True)
                pw.hide()
            except Exception as ex:
                self.status = "Lamp properties: %s" % ex
                pw = None
        self._propsw = pw
        return pw

    def _props_tick(self):
        pw = self._props()
        if pw is None:
            return
        try:
            from qkLight_ui import scrim as SCR_
            c = self._ctl_sync()
            L = c.light if self.edit_lamps else None
            n = SCR_.spot_count(L) if L is not None else 0
            want = L is not None and n > 0 and float(L.get("spot_mix", 0.0) or 0.0) > 0.0 \
                and not self.show_legend
            if want:
                pw.show_lamp(L, min(int(c.active), n - 1), n)
                pw.adjustSize()
                pw.move(max(8, self.width() - pw.width() - 8), self.RAMP_POS[1])
            if want == pw.isHidden():                   # isHidden: correct even if the window is covered
                pw.setVisible(want)
                if want:
                    pw.raise_()
        except Exception as ex:
            self.status = "Lamp properties: %s" % ex

    def _ramp_tick(self):
        self._props_tick()                                   # 0.44.4.15
        rp = self._ramp()
        if rp is None or rp.busy():
            return
        try:
            c = self._ctl_sync()
            L = c.light if self.edit_lamps else None
            rp.io.ramp_area = True
            rp.io.ramp_focus = {"id": L["id"], "index": int(c.active)} if L is not None else None
            rp.refresh()
            want = L is not None and rp.kind() is not None and not self.show_legend
            if want:
                rp.move(*self.RAMP_POS)
            if want != rp.isVisible():
                rp.setVisible(want)
                if want:
                    rp.raise_()
        except Exception as ex:
            self.status = "Ramp: %s" % ex

    def _set_disp(self, key, on):
        setattr(self, key, bool(on))
        QtCore.QSettings("qkLight", "Lichtkarte").setValue(key, "1" if on else "0")
        self.__dict__.pop("_cards", None)
        b = getattr(self, "disp_btns", {}).get(key)
        if b is not None and b.isChecked() != bool(on):
            b.blockSignals(True)
            b.setChecked(bool(on))
            b.blockSignals(False)
        if key == "black_bg":
            self._bake()
        self.update()

    def _set_cat(self, key, on):
        self.show_cat[key] = bool(on)
        QtCore.QSettings("qkLight", "Lichtkarte").setValue("cat_" + key, "1" if on else "0")
        self._bake()
        self.update()

    def _bake(self):
        """0.41.3: HDR image only from the sphere lights of the visible layers;
        the studio gradient belongs to the HDR sphere layer."""
        bd, gain = getattr(self, "_backdrop", (None, 1.0))
        hdr = self.show_cat.get("hdr", True)
        vis = [d for d in self.visible_lights() if not int(d.get("type", 0) or 0)]
        bd = bd if (hdr and not self.black_bg) else None     # 0.41.5: black = without gradient
        base = (0.0, 0.0, 0.0) if self.black_bg else (0.02, 0.02, 0.02)
        env = self._env_layer()
        bg_sig = (str(bd), gain, base, self._env_sig(env)) + tuple(
            tuple(sorted((k, str(v)) for k, v in d.items() if k != "selected")) for d in vis)
        if bg_sig == self._bg_sig:
            return
        self._bg_sig = bg_sig
        arr = bake_background(vis, bd, gain, base, env=env) if (vis or bd or env) else None
        if arr is not None:
            h, w, _ = arr.shape
            self._bg_arr = arr          # keep the buffer alive
            self._bg = QtGui.QImage(arr.data, w, h, 3 * w, QtGui.QImage.Format_RGB888)
        else:
            self._bg = None

    def _env_layer(self):
        """0.44.2 (Leonard: selected environment was missing from the map):
        environment HDR when the layer is on, environment on and not black."""
        env = getattr(self, "env", None)
        if not env or self.black_bg or not self.show_cat.get("env", True) or not env.get("on", True):
            return None
        return env

    @staticmethod
    def _env_sig(env):
        if not env:
            return None
        return (env.get("key"), round(float(env.get("rot", 0.0)), 2), round(float(env.get("power", 1.0)), 4),
                id(env.get("img")))

    CATS_SHORT = {"env": "Env", "bg": "BG", "hdr": "HDR", "phys": "Area"}

    def _place_cats(self):
        """Buttons top left (layers) and right (display). 0.46.1: in a
        narrow Light Studio first short texts, then the right group onto a
        second row -- nothing overlaps any more."""
        right = []
        for key in ("help", "opaque", "black_bg", "edit_lamps", "lamp_linear"):
            b = getattr(self, "disp_btns", {}).get(key)
            if b is None or (key == "lamp_linear" and b.isHidden()):
                continue
            b.adjustSize()
            right.append(b)
        w_right = sum(b.width() + 4 for b in right)

        def lay_left(short):
            for key, text, _tip in self.CATS:
                b = self.cat_btns[key]
                b.setText(self.CATS_SHORT.get(key, text) if short else text)
                b.adjustSize()
            return sum(self.cat_btns[k].width() + 4 for k, _t, _x in self.CATS)
        W = self.width()
        w_left = lay_left(False)
        if w_left + w_right + 12 > W:
            w_left = lay_left(True)
        if w_right + 12 > W:                                  # right side short too
            for key, short in (("edit_lamps", "Edit"), ("opaque", "Opq"), ("black_bg", "Blk")):
                b = self.disp_btns.get(key)
                if b is not None:
                    b.setText(short)
                    b.adjustSize()
            w_right = sum(b.width() + 4 for b in right)
        else:
            for key, full in (("edit_lamps", "Edit Lamps"), ("opaque", "Opaque"), ("black_bg", "Black")):
                b = self.disp_btns.get(key)
                if b is not None and b.text() != full:
                    b.setText(full)
                    b.adjustSize()
            w_right = sum(b.width() + 4 for b in right)
        y_right = 6
        if w_left + w_right + 12 > W:
            y_right = 6 + max([b.height() for b in right] or [0]) + 4      # second row
        x = 6
        for key, _t, _tip in self.CATS:
            b = self.cat_btns[key]
            b.move(x, 6)
            x += b.width() + 4
        x = W - 6
        for b in right:
            x -= b.width()
            b.move(x, y_right)
            x -= 4

    def resizeEvent(self, e):
        QtWidgets.QWidget.resizeEvent(self, e)
        self._place_cats()

    def cat_of(self, L):
        """Layers of the light: luminaires "phys"; sphere lights by effect
        (slVisMode 0 light+background, 1 light/reflection only, 2 background only)."""
        if int(L.get("type", 0) or 0) > 0:
            return ("phys",)
        vis = int(L.get("vis", 0) or 0)
        return {1: ("hdr",), 2: ("bg",)}.get(vis, ("hdr", "bg"))

    def visible_lights(self):
        return [L for L in self.lights if any(self.show_cat.get(c, True) for c in self.cat_of(L))]

    def shutdown(self):
        try:
            self.timer.stop()
        except Exception:
            pass

    def sizeHint(self):
        return QtCore.QSize(720, 360)

    # ------------------------------------------------------------ data
    def _poll(self):
        """0.45.4: tick -- read the scene only when Modo has reported a
        change (qkLight_lx.events; without a listener every time as before),
        but at least every 2 s anyway."""
        if self._drag is not None or not self.isVisible():
            return
        g = self.__dict__.get("_gate")
        if g is None:
            from qkCore.gate import Gate
            g = self._gate = Gate(getattr(self.io, "change_token", None))
        if g.due():
            self.refresh()

    def refresh(self, force=False):
        if self._drag is not None and not force:
            return
        if not force and not self.isVisible():
            return                       # 0.35.14: hidden/closed -> do not query
        try:
            snap = self.io.snapshot()
        except Exception as e:
            self.status = "Cannot read scene: %s" % e
            self.update()
            return
        any_solo = any(d.get("solo") for d in snap)
        for d in snap:
            d["on"] = (d.get("in_look", True) and not d.get("mute")    # 0.43.6: look
                       and (d.get("solo") or not any_solo))
        bdf = getattr(self.io, "backdrop", None)
        stf = getattr(self.io, "studio", None)
        try:
            self.studio = stf() if stf else {}
        except Exception:
            self.studio = {}
        self._notify_studio()
        cf = getattr(self.io, "camera_frame", None)
        try:
            self.frame = cf() if cf else []
        except Exception:
            self.frame = []
        bf = getattr(self.io, "bg_spots_map", None)          # 0.40.9: background spots
        try:
            self.bgspots = bf() if bf else []
        except Exception:
            self.bgspots = []
        ef = getattr(self.io, "env_preview", None)             # 0.44.2: environment HDR
        try:
            self.env = ef() if ef else None
        except Exception:
            self.env = None
        if not isinstance(self.env, dict):
            self.env = None
        self.az0 = self._camera_az() if self.center_cam else 0.0
        sig = (str(bdf()) if bdf else "", str(self.studio), round(self.az0, 1), self._env_sig(self.env),
               str([(round(a, 1), round(e, 1)) for a, e in self.frame]),
               str([(b["idx"], round(b["c"][0], 2), round(b["c"][1], 2), round(b["size"], 3), round(b["soft"], 3),
                     round(b["tilt"], 1), round(b["dir"], 1), round(b["gain"], 3))
                    for b in getattr(self, "bgspots", [])])) + tuple(
            tuple(sorted((k, str(v)) for k, v in d.items())) for d in snap)
        if not force and sig == self._sig:
            return
        self._sig = sig
        self.lights = snap
        bd = getattr(self.io, "backdrop", None)
        self._backdrop = bd() if bd else (None, 1.0)
        self._bake()
        self.status = ("%d light" if len(snap) == 1 else "%d lights") % len(snap) if snap else \
            "No lights yet -- use Add Light"
        self._notify(self.lights)
        self._sync_lamp_btn()                                # 0.44.2
        if self.__dict__.get("_propsw") is not None or self.edit_lamps:
            self._props_tick()                               # 0.44.4.15: lamp values
        self.update()

    def _notify_studio(self):
        for fn in list(getattr(self, "studio_listeners", [])):
            try:
                fn(self.studio, self.studio_selected)
            except Exception:
                pass

    def set_center_cam(self, on):
        self.center_cam = bool(on)
        self.refresh(force=True)

    def select_studio(self, on):
        on = bool(on)
        if on != self.studio_selected:
            self.studio_selected = on
            self._notify_studio()
            self.update()

    def studio_text(self):
        return self._studio_text()

    def studio_chip(self):
        """Rectangle of the studio chip (bottom left)."""
        if not self.chips or not self.studio or not self.studio.get("exists"):
            return None
        return QtCore.QRectF(8, self.height() - 30, 210, 22)

    def _studio_text(self):
        st = self.studio or {}
        label = dict(st.get("presets") or []).get(st.get("preset", "aus"), st.get("preset", ""))
        g = float(st.get("gain", 1.0) or 0.0)
        ev = ("%+.1f EV" % math.log2(g)) if g > 1e-6 else "off"
        return "\u2600 Studio \u00b7 %s \u00b7 %s" % (label, ev)

    def _notify(self, lights):
        for fn in list(getattr(self, "listeners", [])):
            try:
                fn(lights)
            except Exception:
                pass

    def _solo_mute_key(self, solo):
        """0.42.1: S = solo the selected lights (S again = previous
        state), M = toggle mute."""
        sel = [L for L in self.lights if L.get("selected")]
        if solo:
            self._call(self.io.solo_key)
            return
        if not sel:
            self.status = "Select a light first (S = Solo, M = Mute)."
            self.update()
            return
        new = 0.0 if sel[0].get("mute") else 1.0
        for L in sel:
            self._call(self.io.set, L["id"], "slMute", new)

    def _light_menu(self, fn, rid, gp):
        try:
            fn(rid, gp, self, lambda: self.refresh(force=True))
        except Exception as e:
            self.status = "Menu: %s" % e
        self.refresh(force=True)

    def _call(self, fn, *a):
        try:
            fn(*a)
        except Exception as e:
            self.status = "Error: %s" % e
        self.refresh(force=True)

    # ------------------------------------------------------------ geometry
    # ------------------------------------------------------------ zoom (0.35.16)
    MAP_ASPECT = 2.0            # 0.44.4.21 (Leonard: "could the map have a fixed aspect ratio?")

    def _msize(self):
        """0.44.4.21: map size (width = 2 x height, 360 x 180 deg), as large
        as fits in the window -- before, it filled the window at any
        aspect ratio (degrees differed in length horizontally and vertically)."""
        W, H = float(self.width()), float(self.height())
        if W <= 0 or H <= 0:
            return 2.0, 1.0
        if W / H > self.MAP_ASPECT:
            return H * self.MAP_ASPECT, H
        return W, W / self.MAP_ASPECT

    def _map_rect(self):
        mw, mh = self._msize()
        return QtCore.QRectF(0.0, 0.0, mw, mh)

    def _center(self):
        if self.zc is None:
            mw, mh = self._msize()
            return QtCore.QPointF(mw / 2.0, mh / 2.0)
        return self.zc

    # 0.41.5: the map shows the sphere from inside, like the camera (background
    # not mirrored vs. the render). Map coordinates stay as before (to_xy),
    # the screen mirrors them: MIRROR = -1.
    MIRROR = -1.0

    def _vt(self):
        """Map -> screen."""
        c = self._center()
        t = QtGui.QTransform()
        t.translate(self.width() / 2.0, self.height() / 2.0)
        t.scale(self.MIRROR * self.zoom, self.zoom)
        t.translate(-c.x(), -c.y())
        return t

    def _to_map(self, q):
        inv, _ok = self._vt().inverted()
        return inv.map(QtCore.QPointF(q))

    def _mx(self, px):
        """Screen offset px (to the right) as map offset in x."""
        return px * self.MIRROR / max(self.zoom, 1e-6)

    def set_zoom(self, z, anchor=None):
        """Change zoom; anchor (screen) stays on the same map point."""
        z = max(ZOOM_MIN, min(ZOOM_MAX, float(z)))
        if anchor is None:
            anchor = QtCore.QPointF(self.width() / 2.0, self.height() / 2.0)
        b = self._to_map(anchor)
        self.zoom = z
        if abs(z - 1.0) < 1e-3:
            self.zoom, self.zc = 1.0, None
        elif z < 1.0:                                    # 0.44.4.20: zoomed out -- map centered
            self.zc = None
        else:
            self.zc = QtCore.QPointF(b.x() - (anchor.x() - self.width() / 2.0) / (self.MIRROR * z),
                                     b.y() - (anchor.y() - self.height() / 2.0) / z)
        self.update()

    def _card_to_map(self, L, x, y):
        """Card coordinate of the luminaire (x, y) -> point on the light map."""
        w, h = self._msize()
        if int(L.get("type", 0) or 0) <= 0:                   # 0.48.8: HDR on the sphere
            return hdr_map_point(L, x, y, w, h, self.az0)
        cx, cy = to_xy(L.get("azimuth", 0.0), L.get("elevation", 0.0), w, h, self.az0)
        rx, ry = footprint(L, w, h)
        hx, hy = x * rx, -y * ry
        a = math.radians(-float(L.get("rotation", 0.0)))
        return (cx + hx * math.cos(a) - hy * math.sin(a), cy + hx * math.sin(a) + hy * math.cos(a))

    def _map_to_card(self, L, px, py):
        w, h = self._msize()
        if int(L.get("type", 0) or 0) <= 0:                   # 0.48.8: HDR on the sphere
            return hdr_map_to_card(L, px, py, w, h, self.az0)
        cx, cy = to_xy(L.get("azimuth", 0.0), L.get("elevation", 0.0), w, h, self.az0)
        rx, ry = footprint(L, w, h)
        a = math.radians(float(L.get("rotation", 0.0)))
        dx, dy = px - cx, py - cy
        hx = dx * math.cos(a) - dy * math.sin(a)
        hy = dx * math.sin(a) + dy * math.cos(a)
        return hx / max(rx, 1e-6), -hy / max(ry, 1e-6)

    # ------------------------------------------------------------ 0.40.9: lamps + background
    def _sel_area(self):
        """Selected light whose lamps are being edited (0.41.3: also
        sphere lights, as in the former scrim editor)."""
        L = next((q for q in self.lights if q.get("selected")), None)
        if L is None or not L.get("on", True):
            return None
        if L not in self.visible_lights():
            return None
        rx, ry = footprint(L, *self._msize())
        if max(rx, ry) * self.zoom < LAMP_MIN_PX:
            return None
        return L

    def _lamps(self, L):
        """Lamps (spots) of the luminaire in card coordinates, with preview."""
        g = lambda k, d: float(L.get(k, d) if L.get(k) is not None else d)
        off = g("spot_mix", 0.0) <= 0.0                      # 0.41.3: core even without gradient
        if off and L.get("spots"):
            off = False
        out = [{"i": 0, "off": off, "x": g("spot_x", 0.0), "y": g("spot_y", 0.0), "size": g("spot_size", 0.7),
                "soft": g("spot_soft", 2.0), "tilt": g("spot_tilt", 0.0), "dir": g("spot_tilt_dir", 90.0)}]
        for k, sp in enumerate(L.get("spots") or []):
            out.append({"i": k + 1, "x": float(sp.get("x", 0.0)), "y": float(sp.get("y", 0.0)),
                        "size": float(sp.get("size", 0.7)), "soft": float(sp.get("soft", 2.0)),
                        "tilt": float(sp.get("tilt", 0.0)), "dir": float(sp.get("dir", 90.0))})
        ed = getattr(self, "_edit", None)
        if ed and ed["kind"] == "lamp" and ed["id"] == L.get("id") and ed.get("vals"):
            for q in out:
                if q["i"] == ed["i"]:
                    q.update(ed["vals"])
        return out

    @staticmethod
    def _tilt_xy(q):
        t = max(0.0, min(TILT_MAX, q.get("tilt", 0.0)))
        d = TILT_BASE + TILT_SPAN * t / TILT_MAX
        a = math.radians(q.get("dir", 90.0))
        return q["x"] + d * math.cos(a), q["y"] + d * math.sin(a)

    def _lamp_handles(self):
        """0.41.3: lamps are handled by the embedded scrim editor (_ctl)."""
        return None, []
        L = self._sel_area()
        if L is None:
            return None, []
        hs = []
        for q in self._lamps(L):
            if not q.get("off"):                     # without gradient: center grabs the light
                hs.append(("C", q["i"], self._card_to_map(L, q["x"], q["y"])))
            hs += [("K", q["i"], self._card_to_map(L, q["x"] + q["size"], q["y"])),
                   ("F", q["i"], self._card_to_map(L, q["x"] + q["size"] * q["soft"], q["y"])),
                   ("T", q["i"], self._card_to_map(L, *self._tilt_xy(q)))]
        return L, hs

    def _bg_handles(self):
        if not getattr(self, "bgspots", None) or not self.frame or not self.show_cat.get("bg", True):
            return []
        w, h = self._msize()
        fx = [to_xy(a, e, w, h, self.az0)[0] for a, e in self.frame]
        if (max(fx) - min(fx)) * self.zoom < 80:
            return []
        hs = []
        for b in self.bgspots:
            c = to_xy(b["c"][0], b["c"][1], w, h, self.az0)
            ring = [to_xy(a, e, w, h, self.az0) for a, e in b["ring"]]
            outer = [to_xy(a, e, w, h, self.az0) for a, e in b["outer"]]
            hs += [("C", b["idx"], c), ("K", b["idx"], ring[0]), ("F", b["idx"], outer[0]),
                   ("T", b["idx"], to_xy(b["t"][0], b["t"][1], w, h, self.az0))]
        return hs

    def _edit_hit(self, pos):
        tol = 8.0 / max(self.zoom, ZOOM_MIN)
        L, hs = self._lamp_handles()
        for role, i, (x, y) in hs:
            if math.hypot(pos.x() - x, pos.y() - y) <= tol:
                return {"kind": "lamp", "id": L["id"], "L": L, "i": i, "role": role}
        bh = self._bg_handles()
        for role, i, (x, y) in bh:
            if role in ("C", "T") and math.hypot(pos.x() - x, pos.y() - y) <= tol:
                return {"kind": "bg", "i": i, "role": role}
        if bh:                                               # 0.41.5: contours as for the lamps
            w, h = self._msize()
            for b in self.bgspots:
                for key, role in (("ring", "K"), ("outer", "F")):
                    pts = [to_xy(a, e, w, h, self.az0) for a, e in b[key]]
                    if any(_seg_dist((pos.x(), pos.y()), a, c) <= tol * 0.7 for a, c in zip(pts[:-1], pts[1:])
                           if abs(a[0] - c[0]) < w * 0.5):
                        return {"kind": "bg", "i": b["idx"], "role": role}
        return None

    def _bg_frame_at(self, b, pos):
        """Map point -> image frame (linear approximation around the spot center)."""
        w, h = self._msize()
        c = to_xy(b["c"][0], b["c"][1], w, h, self.az0)
        jx = to_xy(b["jx"][0], b["jx"][1], w, h, self.az0)
        jy = to_xy(b["jy"][0], b["jy"][1], w, h, self.az0)
        a11, a21 = (jx[0] - c[0]) / 0.02, (jx[1] - c[1]) / 0.02
        a12, a22 = (jy[0] - c[0]) / 0.02, (jy[1] - c[1]) / 0.02
        det = a11 * a22 - a12 * a21
        if abs(det) < 1e-9:
            return None
        dx, dy = pos.x() - c[0], pos.y() - c[1]
        return (b["x"] + (a22 * dx - a12 * dy) / det, b["y"] + (-a21 * dx + a11 * dy) / det)

    def _edit_values(self, ed, pos):
        """New values of the dragged handle (card or frame coordinates)."""
        if ed["kind"] == "lamp":
            L = ed["L"]
            q = next((x for x in self._lamps(L) if x["i"] == ed["i"]), None)
            if q is None:
                return None
            px, py = self._map_to_card(L, pos.x(), pos.y())
        else:
            q = next((b for b in self.bgspots if b["idx"] == ed["i"]), None)
            if q is None:
                return None
            xy = self._bg_frame_at(q, pos)
            if xy is None:
                return None
            px, py = xy
        dx, dy = px - q["x"], py - q["y"]
        r = math.hypot(dx, dy)
        if ed["role"] == "C":
            return {"x": px, "y": py}
        if ed["role"] == "K":
            return {"size": max(0.05, r)}
        if ed["role"] == "F":
            return {"soft": max(1.1, min(4.0, r / max(q["size"], 1e-3)))}
        t = 0.0 if r < TILT_BASE * 0.6 else max(0.0, min(TILT_MAX, (r - TILT_BASE) / TILT_SPAN * TILT_MAX))
        return {"tilt": t, "dir": math.degrees(math.atan2(dy, dx))}

    def _paint_edit(self, p):
        """Lamps of the selected luminaire and background spots with handles."""
        k = 4.5 / self.zoom
        lw = 1.2 / max(self.zoom, ZOOM_MIN)
        L, hs = self._lamp_handles()
        ed = getattr(self, "_edit", None)
        if L is not None:
            for q in self._lamps(L):
                a = 90 if q.get("off") else 220
                for r, style in ((q["size"], QtCore.Qt.DashLine), (q["size"] * q["soft"], QtCore.Qt.DotLine)):
                    pts = [QtCore.QPointF(*self._card_to_map(L, q["x"] + r * math.cos(t), q["y"] + r * math.sin(t)))
                           for t in (i * 2.0 * math.pi / 48 for i in range(49))]
                    p.setPen(QtGui.QPen(QtGui.QColor(255, 225, 150, a), lw * 1.2, style))
                    p.drawPolyline(QtGui.QPolygonF(pts))
                c = self._card_to_map(L, q["x"], q["y"])
                t = self._card_to_map(L, *self._tilt_xy(q))
                p.setPen(QtGui.QPen(QtGui.QColor(255, 225, 150, 170), lw, QtCore.Qt.DashLine))
                p.drawLine(QtCore.QPointF(*c), QtCore.QPointF(*t))
        bh = self._bg_handles()
        if bh:
            # 0.41.5: background spots like the lamps: glow, solid
            # contour = size, dashed = softness, core, diamond = direction
            w, h = self._msize()
            for b in self.bgspots:
                rgb = b.get("col") or (1.0, 1.0, 1.0)
                base = QtGui.QColor(int(255 * min(1.0, rgb[0])), int(255 * min(1.0, rgb[1])), int(255 * min(1.0, rgb[2])))
                polys = {}
                for key in ("outer", "ring"):
                    pts = [to_xy(a, e, w, h, self.az0) for a, e in b[key]]
                    polys[key] = QtGui.QPolygonF([QtCore.QPointF(*q) for q in pts])
                for key, al in (("outer", 45), ("ring", 70)):
                    fc = QtGui.QColor(base)
                    fc.setAlpha(int(al * min(1.0, max(0.25, float(b.get("gain", 1.0))))))
                    p.setPen(QtCore.Qt.NoPen)
                    p.setBrush(fc)
                    p.drawPolygon(polys[key])
                p.setBrush(QtCore.Qt.NoBrush)
                hot = ed and ed.get("kind") == "bg" and ed["i"] == b["idx"]
                for key, style, role in (("ring", QtCore.Qt.SolidLine, "K"), ("outer", QtCore.Qt.DashLine, "F")):
                    on = hot and ed["role"] == role
                    p.setPen(QtGui.QPen(QtGui.QColor(120, 200, 255) if on else QtGui.QColor(255, 220, 120, 230),
                                        lw * (2.0 if on else 1.3), style))
                    p.drawPolygon(polys[key])
                c = to_xy(b["c"][0], b["c"][1], w, h, self.az0)
                t = to_xy(b["t"][0], b["t"][1], w, h, self.az0)
                p.setPen(QtGui.QPen(QtGui.QColor(160, 230, 160, 230), lw * 1.3))
                p.drawLine(QtCore.QPointF(*c), QtCore.QPointF(*t))
        allh = [("lamp", r, i, xy) for r, i, xy in hs] + \
               [("bg", r, i, xy) for r, i, xy in bh if r in ("C", "T") or
                (ed and ed.get("kind") == "bg" and ed["i"] == i and ed["role"] == r)]
        for kind, role, i, (x, y) in allh:
            if ed and ed.get("kind") == kind and ed["i"] == i and ed["role"] == role and ed.get("pos"):
                x, y = ed["pos"].x(), ed["pos"].y()
            warm = True                                      # 0.41.5: same colors as the lamps
            p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 200), lw))
            col = QtGui.QColor(255, 235, 190)
            if role == "C":
                p.setBrush(col)
                p.drawEllipse(QtCore.QPointF(x, y), k, k)
            elif role == "K":
                p.setBrush(col)
                p.drawRect(QtCore.QRectF(x - k * 0.8, y - k * 0.8, 1.6 * k, 1.6 * k))
            elif role == "F":
                p.setBrush(QtCore.Qt.NoBrush)
                p.setPen(QtGui.QPen(col, lw * 1.4))
                p.drawEllipse(QtCore.QPointF(x, y), k * 0.9, k * 0.9)
            else:
                p.setBrush(QtGui.QColor(160, 230, 160))
                p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(x, y - k), QtCore.QPointF(x + k, y),
                                               QtCore.QPointF(x, y + k), QtCore.QPointF(x - k, y)]))
        p.setBrush(QtCore.Qt.NoBrush)

    def _spot_handles(self):
        """[(role, L, (x, y) card)] for the selected area light with gradient.
        0.40.9: replaced by the lamp handles (all spots, direction too)."""
        return []
        L = next((q for q in self.lights if q.get("selected")), None)
        if L is None or int(L.get("type", 0) or 0) <= 0 or float(L.get("spot_mix", 0.0) or 0.0) <= 0.0:
            return []
        L = self._preview(L)
        sx, sy = float(L.get("spot_x", 0.0) or 0.0), float(L.get("spot_y", 0.0) or 0.0)
        size = float(L.get("spot_size", 0.7) or 0.7)
        soft = float(L.get("spot_soft", 2.0) or 2.0)
        return [("K", L, self._card_to_map(L, sx + size, sy)),
                ("F", L, self._card_to_map(L, sx + size * soft, sy))]

    def _handle_hit(self, pos):
        tol = 9.0 / max(self.zoom, ZOOM_MIN)
        for role, L, (x, y) in self._spot_handles():
            if math.hypot(pos.x() - x, pos.y() - y) <= tol:
                return role, L
        return None

    def _hit(self, pos):
        """Light under the cursor (smallest first) or None."""
        w, h = self._msize()
        best = None
        tol = 8.0 / max(self.zoom, ZOOM_MIN)
        for L in self.visible_lights():
            cx, cy = to_xy(L.get("azimuth", 0.0), L.get("elevation", 0.0), w, h, self.az0)
            rx, ry = footprint(L, w, h)
            t = int(L.get("type", 0) or 0)
            for off in (-w, 0.0, w):          # seam at +-180 deg
                if off and not (0.0 <= pos.x() <= w):
                    continue                  # 0.44.4.21: copies only on the map
                if math.hypot(pos.x() - (cx + off), pos.y() - cy) <= tol:
                    inside = True             # small lights: center grabbable
                else:
                    x, y = self._map_to_card(L, pos.x() - off, pos.y())   # 0.41.5: shape, rotation
                    if t == 0 and L.get("hdr_shape") in ("rect", "octa"):        # 0.46.2
                        inside = (abs(x) <= 1.0 and abs(y) <= 1.0) if L["hdr_shape"] == "rect" else \
                            max(abs(x), abs(y), (abs(x) + abs(y)) / math.sqrt(2.0)) <= math.cos(math.radians(22.5))
                    elif t in (0, 4):
                        inside = x * x + y * y <= 1.0
                    elif t == 3:
                        inside = max(abs(x), abs(y)) <= 1.0 and abs(x) + abs(y) <= 1.42
                    else:
                        inside = abs(x) <= 1.0 and abs(y) <= 1.0
                if inside:
                    area = max(rx, tol) * max(ry, tol)
                    if best is None or area < best[1]:
                        best = (L, area)
        return best[0] if best else None

    # ------------------------------------------------------------ paint
    def paintEvent(self, _e):
        p = _ZoomPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
        p.fillRect(0, 0, self.width(), self.height(), QtGui.QColor(12, 12, 12))
        w, h = self._msize()                                  # 0.44.4.21: map 2:1
        p.save()
        p.setTransform(self._vt())
        p.setClipRect(QtCore.QRectF(0.0, 0.0, w, h))          # 0.44.4.21: nothing repeated beside the map
        if self._bg is not None:                              # 0.41.5: black keeps the lights
            # 0.18: shift background image with the centering (wrapping)
            dx = ((-self.az0 / 360.0) * w) % w
            for k_ in (-1, 0):
                p.drawImage(QtCore.QRectF(dx + k_ * w, 0, w, h), self._bg)
        else:
            p.fillRect(QtCore.QRectF(0, 0, w, h), QtGui.QColor(0, 0, 0) if self.black_bg else QtGui.QColor(20, 20, 20))
        # grid
        grid = QtGui.QPen(QtGui.QColor(255, 255, 255, 40))
        p.setPen(grid)
        for az in range(-180, 181, 45):
            x, _ = to_xy(az, 0, w, h, self.az0)
            p.drawLine(QtCore.QPointF(x, 0), QtCore.QPointF(x, h))
        for el in (-60, -30, 30, 60):
            _, y = to_xy(0, el, w, h, self.az0)
            p.drawLine(QtCore.QPointF(0, y), QtCore.QPointF(w, y))
        p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 90), 1.5))
        _, yh = to_xy(0, 0, w, h, self.az0)
        p.drawLine(QtCore.QPointF(0, yh), QtCore.QPointF(w, yh))
        p.setPen(QtGui.QColor(255, 255, 255, 120))
        for az, txt in ((0, "front"), (-90, "left"), (90, "right"), (-180, "back"), (180, "back")):
            x, _ = to_xy(az, 0, w, h, self.az0)
            p.drawText(QtCore.QPointF(x + self._mx(4), yh - 4), txt)
        # 0.17: camera frame = what the backdrop plane shows
        if self.frame and self.show_cat.get("bg", True):
            self._paint_frame(p, w, h)
        # lights
        for L in self.visible_lights():
            self._paint_light(p, L, w, h)
        p.setClipping(False)                                  # handles may go past the edge
        p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 70), 1.0))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawRect(QtCore.QRectF(0.0, 0.0, w, h))             # map border
        if self.edit_lamps:
            self._paint_spot_handles(p)
        try:
            self._paint_edit(p)                              # 0.40.9
        except Exception as ex:
            self.status = "Handles: %s" % ex
        p.restore()
        p.setPen(QtGui.QColor(255, 255, 255, 120))
        r_ = self._vt().mapRect(self._map_rect())
        p.drawText(QtCore.QPointF(max(4.0, r_.left() + 4), max(44.0, r_.top() + 14)), "top")
        p.drawText(QtCore.QPointF(max(4.0, r_.left() + 4), min(self.height() - 6.0, r_.bottom() - 6)), "bottom")
        try:                                                 # 0.41.5: size handles
            EL = self._edge_light()
            if EL is not None:
                # 0.44.4.20 (Leonard: "when moving a light, the corner handles only follow
                # after releasing the mouse"): handles at the gesture's current state
                EL = self._preview(EL)
                ed = self.__dict__.get("_edge")
                if ed is not None and ed.get("vals") and ed["id"] == EL["id"]:
                    EL = dict(EL, **ed["vals"])
                p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 200), 1.0))
                for role, (x, y), off in self._edge_handles_all(EL):
                    p.setBrush(QtGui.QColor(120, 200, 255) if ed and ed["role"] == role else QtGui.QColor(245, 245, 245))
                    if role == "R":                          # 0.44.4.6: rotate handle with stem
                        t = self._rot_handle_pos(self._screen_view(EL, off))[0]
                        p.setPen(QtGui.QPen(QtGui.QColor(245, 245, 245, 170), 1.0))
                        p.drawLine(QtCore.QPointF(*t), QtCore.QPointF(x, y))
                        p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 200), 1.0))
                        p.drawEllipse(QtCore.QPointF(x, y), 4.5, 4.5)
                        continue
                    k = 3.5 if len(role) == 1 else 4.0
                    p.drawRect(QtCore.QRectF(x - k, y - k, 2 * k, 2 * k))
                p.setBrush(QtCore.Qt.NoBrush)
        except Exception as ex:
            self.status = "Handles: %s" % ex
        try:                                                 # 0.41.3: lamps (scrim editor)
            c = self._ctl_sync()
            if c.light is not None and self.edit_lamps:      # 0.44.2: only in edit mode
                CL = c._L()
                c.paint_handles(p, CL, self._screen_view(CL))
        except Exception as ex:
            self.status = "Lamps: %s" % ex
        if abs(self.zoom - 1.0) > 1e-3:
            p.setPen(QtGui.QColor(230, 230, 230, 200))
            p.drawText(QtCore.QPointF(8, h - 8), "Zoom %.1fx  ·  Double-click empty space: whole map" % self.zoom)
        chip = self.studio_chip()
        if chip is not None:
            p.setPen(QtGui.QPen(QtGui.QColor(255, 220, 120) if self.studio_selected
                                else QtGui.QColor(200, 200, 200, 160), 2.0 if self.studio_selected else 1.0))
            p.setBrush(QtGui.QColor(0, 0, 0, 150))
            p.drawRoundedRect(chip, 6, 6)
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QColor(240, 240, 240))
            p.drawText(chip.adjusted(8, 0, -4, 0), QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft,
                       self._studio_text())
        cc = self.cam_chip()
        if cc is not None:
            p.setPen(QtGui.QPen(QtGui.QColor(120, 220, 255) if self.center_cam
                                else QtGui.QColor(200, 200, 200, 160), 1.5))
            p.setBrush(QtGui.QColor(0, 0, 0, 150))
            p.drawRoundedRect(cc, 6, 6)
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QColor(240, 240, 240))
            p.drawText(cc.adjusted(8, 0, -4, 0), QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft,
                       ("\u2611" if self.center_cam else "\u2610") + " Center on camera")
        if self.status:
            p.setPen(QtGui.QColor(230, 230, 230))
            p.drawText(QtCore.QPointF(w - 8 - p.fontMetrics().horizontalAdvance(self.status),
                                      h - 6), self.status)
        hud = self.hud()
        if hud:
            fm = p.fontMetrics()
            tw = fm.horizontalAdvance(hud)
            r = QtCore.QRectF((w - tw) / 2.0 - 8, 34, tw + 16, fm.height() + 6)   # 0.41.1: below the categories
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(0, 0, 0, 150))
            p.drawRoundedRect(r, 4, 4)
            p.setPen(QtGui.QColor(240, 240, 240))
            p.drawText(r, QtCore.Qt.AlignCenter, hud)
            p.setBrush(QtCore.Qt.NoBrush)
        if self.show_legend:
            try:
                self._paint_legend(p, w, h)
            except Exception as ex:
                self.status = "Legend: %s" % ex
        p.end()

    def set_legend(self, on=None):
        """0.44.3: legend ("?") on/off -- texts from qkCore.gestures."""
        on = (not self.show_legend) if on is None else bool(on)
        self.show_legend = on
        b = self.disp_btns.get("help")
        if b is not None and b.isChecked() != on:
            b.setChecked(on)
        self.update()
        return on

    def _paint_legend(self, p, w, h):
        from qkCore import gestures as G
        secs = G.legend("map")
        fm = p.fontMetrics()
        lh = fm.height() + 3
        W = min(w - 16, 640)
        top = 36
        avail = h - top - 10
        need = sum(lh * (len(r) + 1) + 4 for _t, r in secs) + 12
        H = min(avail, need)
        if H < 3 * lh:
            return
        c1 = min(250, int(W * 0.4))
        x0 = (w - W) / 2.0
        r = QtCore.QRectF(x0, top, W, H)
        p.save()
        p.setClipRect(r)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(12, 12, 14, 230))
        p.drawRoundedRect(r, 6, 6)
        y = top + 6
        f = p.font()
        for title, rows in secs:
            if y + lh > top + H:
                break
            fb = QtGui.QFont(f)
            fb.setBold(True)
            p.setFont(fb)
            p.setPen(QtGui.QColor(240, 190, 90))
            p.drawText(QtCore.QRectF(x0 + 10, y, W - 16, lh), QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, title)
            p.setFont(f)
            y += lh
            for g, a in rows:
                if y + lh > top + H:
                    break
                p.setPen(QtGui.QColor(232, 232, 232))
                p.drawText(QtCore.QRectF(x0 + 16, y, c1 - 8, lh), QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                           fm.elidedText(g, QtCore.Qt.ElideRight, c1 - 10))
                p.setPen(QtGui.QColor(200, 200, 200))
                p.drawText(QtCore.QRectF(x0 + 16 + c1, y, W - c1 - 24, lh),
                           QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                           fm.elidedText(a, QtCore.Qt.ElideRight, int(W - c1 - 26)))
                y += lh
            y += 4
        p.restore()

    def _paint_spot_handles(self, p):
        hs = self._spot_handles()
        if not hs:
            return
        L = hs[0][1]
        sx, sy = float(L.get("spot_x", 0.0) or 0.0), float(L.get("spot_y", 0.0) or 0.0)
        size = float(L.get("spot_size", 0.7) or 0.7)
        soft = float(L.get("spot_soft", 2.0) or 2.0)
        lin = float(L.get("spot_shape", 0.0) or 0.0) >= 0.5          # 0.44.2: linear lamp
        a_ = math.radians(float(L.get("spot_tilt_dir", 90.0) or 0.0))
        ux, uy = math.cos(a_), math.sin(a_)
        for r, style in ((size, QtCore.Qt.DashLine), (size * soft, QtCore.Qt.DotLine)):
            if lin:
                pts = [QtCore.QPointF(*self._card_to_map(L, qx, qy))
                       for qx, qy in ((sx + ux * r - uy * t, sy + uy * r + ux * t)
                                      for t in (-2.0 + 4.0 * i / 80 for i in range(81)))
                       if math.hypot(qx, qy) <= 1.0]
            else:
                pts = [QtCore.QPointF(*self._card_to_map(L, sx + r * math.cos(t), sy + r * math.sin(t)))
                       for t in (i * 2.0 * math.pi / 64 for i in range(65))]
            p.setPen(QtGui.QPen(QtGui.QColor(255, 240, 200, 220), 1.4, style))
            p.drawPolyline(QtGui.QPolygonF(pts))
        k = 4.5 / self.zoom
        for role, _L, (x, y) in hs:
            p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 200), 1.2))
            if role == "K":
                p.setBrush(QtGui.QColor(255, 250, 235))
                p.drawRect(QtCore.QRectF(x - k, y - k, 2 * k, 2 * k))
            else:
                p.setBrush(QtCore.Qt.NoBrush)
                p.setPen(QtGui.QPen(QtGui.QColor(255, 250, 235), 1.6))
                p.drawEllipse(QtCore.QPointF(x, y), k, k)
        p.setBrush(QtCore.Qt.NoBrush)

    def _paint_light(self, p, L, w, h):
        L = self._preview(L)
        ed = self.__dict__.get("_edge")
        if ed is not None and ed.get("vals") and ed["id"] == L.get("id"):
            L = dict(L, **ed["vals"])
        c = self.__dict__.get("_scr")
        if c is not None and c._drag is not None and c.light is not None and c.light.get("id") == L.get("id"):
            L = dict(L, **{k: v for k, v in c._L().items() if k.startswith("spot") or k == "spots"})
        az, el = L.get("azimuth", 0.0), L.get("elevation", 0.0)
        cx, cy = to_xy(az, el, w, h, self.az0)
        rx, ry = footprint(dict(L, elevation=el), w, h)
        col = light_color(L)
        on = L.get("on", True)
        sel = bool(L.get("selected"))
        area = int(L.get("type", 0) or 0) > 0
        # 0.35.6: draw only the selected light and the one under the mouse fully,
        # the others subdued (otherwise the map gets crowded quickly)
        focus = sel or L.get("id") in (self._hover, (self._drag or {}).get("id"))
        pen = QtGui.QPen(col if on else QtGui.QColor(120, 120, 120), 2.5 if sel else (1.2 if focus else 1.0))
        if not focus:
            pc = QtGui.QColor(pen.color())
            pc.setAlpha(LOW_ALPHA)
            pen.setColor(pc)
        if not on:
            pen.setStyle(QtCore.Qt.DashLine)
        sw = L.get("seq_weight")                      # 0.48.6: half cross-faded -> paler
        if on and sw is not None and sw < 0.999:
            pc = QtGui.QColor(pen.color())
            pc.setAlpha(int(pc.alpha() * max(0.3, float(sw))))
            pen.setColor(pc)
        vis = int(L.get("vis", 0) or 0)
        if vis == 2:                                  # 0.17: background only
            pen.setStyle(QtCore.Qt.DotLine)
        p.setPen(pen)
        brush = QtGui.QColor(col)
        brush.setAlpha((70 if focus else 18) if area and on else 0)
        p.setBrush(brush)
        for off in (-w, 0.0, w):
            x = cx + off
            if x + rx < 0 or x - rx > w:
                continue
            p.save()
            if not area:                                # 0.48.8: HDR shape on the sphere
                shape = QtGui.QPainterPath()
                shape.addPolygon(QtGui.QPolygonF([QtCore.QPointF(*q) for q in
                                                  hdr_map_points(L, hdr_outline(L), w, h, self.az0, off)]))
                shape.closeSubpath()
                card = shape.boundingRect()
            else:
                p.translate(x, cy)
                p.rotate(-float(L.get("rotation", 0.0)))
                shape = shape_path(L, rx, ry)           # 0.41.5: shape by light type
                card = QtCore.QRectF(-rx, -ry, 2 * rx, 2 * ry)
            mix = float(L.get("spot_mix", 0.0) or 0.0)
            drawn = False
            if on and (self.opaque or (area and focus)):
                # 0.41.5: opaque (spheres too). 0.44.4.12 (Leonard: "the boxes all have
                # a light grey background. Can you make it so that you see
                # 1:1 what the color really is?"): the selected light and the one
                # under the mouse always opaque on black, without a veil over it --
                # also a softbox without lamps (previously only the translucent fill)
                p.save()
                p.setClipPath(shape, QtCore.Qt.IntersectClip)
                p.fillRect(card, QtGui.QColor(0, 0, 0))
                img = self._card_image(L, solid=True)
                if img is not None:
                    p.drawImage(card, img)
                else:
                    p.fillRect(card, light_color(L))
                p.restore()
                drawn = True
            elif area and on:
                # 0.13: show the area card gradient directly in the box (others subdued)
                img = self._card_image(L)
                if img is not None:
                    p.save()
                    p.setClipPath(shape, QtCore.Qt.IntersectClip)
                    p.setOpacity(0.3)
                    p.drawImage(card, img)
                    p.restore()
                    drawn = True
            if drawn:
                p.setBrush(QtCore.Qt.NoBrush)            # no color veil over the image
            p.drawPath(shape)
            p.setBrush(brush)
            if focus and not sel and mix > 0.0 and self.edit_lamps:
                # core of the spot gradient (0.10); 0.44.2 only in edit mode
                if area:
                    hx, hy = spot_offset(L, rx, ry)
                else:                                   # 0.48.8: on the sphere
                    hx, hy = hdr_map_point(L, float(L.get("spot_x", 0.0) or 0.0),
                                           float(L.get("spot_y", 0.0) or 0.0), w, h, self.az0, off)
                p.setPen(QtGui.QPen(QtGui.QColor(255, 220, 120), 1.5))
                p.drawEllipse(QtCore.QPointF(hx, hy), 4.0, 4.0)
                p.drawLine(QtCore.QPointF(hx - 7, hy), QtCore.QPointF(hx + 7, hy))
                p.drawLine(QtCore.QPointF(hx, hy - 7), QtCore.QPointF(hx, hy + 7))
                p.setPen(pen)
            p.restore()
            p.setPen(QtGui.QColor(255, 255, 255, 230 if sel else (160 if focus else LOW_ALPHA)))
            p.drawText(QtCore.QPointF(x + self._mx(6), cy - max(ry, 8) - 3), str(L.get("name", "")) + ("  \u25cf Pin" if L.get("pinned") else "")
                       + {1: "  \u00b7 light only", 2: "  \u00b7 backdrop only"}.get(
                           int(L.get("vis", 0) or 0), ""))
            p.setPen(pen)
        p.setBrush(QtCore.Qt.NoBrush)

    def _camera_az(self):
        """Mean azimuth of the camera frame (0 without camera)."""
        if not self.frame:
            return 0.0
        sx = sum(math.sin(math.radians(a)) for a, _e in self.frame)
        cx = sum(math.cos(math.radians(a)) for a, _e in self.frame)
        if abs(sx) + abs(cx) < 1e-9:
            return 0.0
        return math.degrees(math.atan2(sx, cx))

    def cam_chip(self):
        if not self.chips or not self.frame:
            return None
        return QtCore.QRectF(226, self.height() - 30, 150, 22)

    def _paint_frame(self, p, w, h):
        pts = [to_xy(a, e, w, h, self.az0) for a, e in self.frame]
        pen = QtGui.QPen(QtGui.QColor(120, 220, 255, 220), 1.6, QtCore.Qt.DashLine)
        p.setPen(pen)
        n = len(pts)
        for i in range(n):
            (x0, y0), (x1, y1) = pts[i], pts[(i + 1) % n]
            if abs(x1 - x0) > w * 0.5:            # seam at +-180 deg
                continue
            p.drawLine(QtCore.QPointF(x0, y0), QtCore.QPointF(x1, y1))
        top = min(pts, key=lambda q: q[1])
        p.setPen(QtGui.QColor(120, 220, 255, 230))
        p.drawText(QtCore.QPointF(top[0] + self._mx(4), max(top[1] - 4, 12)), "Camera frame")

    def _card_image(self, L, solid=False):
        key = (L.get("id"),) + tuple(round(float(L.get(k, 0.0) or 0.0), 3) for k in
                                     ("spot_mix", "spot_size", "spot_soft", "spot_x", "spot_y",
                                      "spot_tilt", "spot_tilt_dir", "spot_shape", "stretch", "kelvin")) + (
            str(L.get("spots")), str(L.get("spot_col")), str(L.get("tint")),
            1 if self.zoom < 2.0 else (2 if self.zoom < 6.0 else 4), bool(self.opaque or solid))
        cache = self.__dict__.setdefault("_cards", {})
        if key not in cache:
            try:
                from qkLight_ui import scrim
                if len(cache) > 64:
                    cache.clear()
                res = scrim.IMG_RES * key[-2]
                cache[key] = scrim.card_qimage(L, alpha=None if (self.opaque or solid) else 0.85, res=min(512, res))
            except Exception:
                cache[key] = None
        return cache[key]

    def _spot_px(self, L, off=0.0):
        """Screen position of the spot core (as when drawing: rotated)."""
        w, h = self._msize()
        cx, cy = to_xy(L.get("azimuth", 0.0), L.get("elevation", 0.0), w, h, self.az0)
        rx, ry = footprint(L, w, h)
        hx, hy = spot_offset(L, rx, ry)
        a = math.radians(-float(L.get("rotation", 0.0)))
        return (cx + off + hx * math.cos(a) - hy * math.sin(a),
                cy + hx * math.sin(a) + hy * math.cos(a))

    def _spot_hit(self, pos):
        if not self.edit_lamps:                              # 0.44.2
            return None
        best = None
        for L in self.visible_lights():
            if float(L.get("spot_mix", 0.0) or 0.0) <= 0.0:
                continue
            for off in (-self._msize()[0], 0.0, self._msize()[0]):
                x, y = self._spot_px(L, off)
                d = math.hypot(pos.x() - x, pos.y() - y)
                if d <= 9.0 and (best is None or d < best[1]):
                    best = (L, d)
        return best[0] if best else None

    # ------------------------------------------------------------ live
    def _live_begin(self):
        if getattr(self, "_live", False):
            return
        fn = getattr(self.io, "live_begin", None)
        if fn:
            try:
                fn()
            except Exception as e:
                self.status = "Error: %s" % e
        self._live = True
        self._live_t = QtCore.QElapsedTimer()
        self._live_t.start()

    def _live_end(self):
        if not getattr(self, "_live", False):
            return
        self._live = False
        fn = getattr(self.io, "live_end", None)
        if fn:
            try:
                fn()
            except Exception as e:
                self.status = "Error: %s" % e
        self.refresh(force=True)

    def _live_ok(self, d):
        """0.44.2 (Leonard: the light should follow while dragging): luminaires
        follow live (throttled); HDR lights would have to be re-baked at every
        step and follow on release (like all of them before, 0.35.17)."""
        if LIVE_APPLY:
            return True
        L = next((q for q in self.lights if q.get("id") == d.get("id")), None)
        return bool(L) and int(L.get("type", 0) or 0) > 0 and d.get("mode") in ("aim", "dist", "rot", "spot")

    def _apply_due(self):
        import time as _t
        now = _t.time()
        if now - getattr(self, "_apply_t", 0.0) >= LIVE_APPLY_MS / 1000.0:
            self._apply_t = now
            return True
        return False

    def _live_due(self):
        t = getattr(self, "_live_t", None)
        if t is None or t.elapsed() >= LIVE_MS:
            if t is not None:
                t.restart()
            return True
        return False

    def _send(self, d, final):
        """Pass the current gesture value to Modo (live or final)."""
        live = not final
        try:
            if d["mode"] == "aim":
                self.io.aim(d["id"], round(d["az"], 2), round(d["el"], 2), live)
            elif d["mode"] == "dist":
                self.io.set(d["id"], "slDistance", d["dist"], live)
            elif d["mode"] == "rot":
                self.io.set(d["id"], "slRotation", d["rot"], live)
            elif d["mode"] == "spot":
                self.io.spot(d["id"], round(d["sx"], 3), round(d["sy"], 3), d["mix"], live)
            elif d["mode"] == "spotK":
                self.io.spot_edit(d["id"], 0, {"size": round(d["size"], 4)}, live)    # 0.43.2: all lamps equal
            elif d["mode"] == "spotF":
                self.io.spot_edit(d["id"], 0, {"soft": round(d["soft"], 4)}, live)
        except TypeError:          # io without live argument (older mocks)
            if final:
                if d["mode"] == "aim":
                    self.io.aim(d["id"], round(d["az"], 2), round(d["el"], 2))
                else:
                    ch = "slDistance" if d["mode"] == "dist" else "slRotation"
                    self.io.set(d["id"], ch, d[d["mode"]])
        except Exception as e:
            self.status = "Error: %s" % e

    def _preview(self, L):
        """Light dict with the values of the running gesture."""
        ed = self.__dict__.get("_edge")
        if ed is not None and ed.get("vals") and ed.get("id") == L.get("id") and self._drag is None:
            v = dict(ed["vals"])                          # 0.48.9: handle gesture (local preview)
            return dict(L, **v)
        d = self._drag
        if d is None or d["id"] != L.get("id"):
            return L
        L = dict(L)
        if d["mode"] == "aim":
            L["azimuth"], L["elevation"] = d["az"], d["el"]
        elif d["mode"] == "rot":
            L["rotation"] = d["rot"]
        elif d["mode"] == "dist":
            L["distance"] = d["dist"]
        elif d["mode"] == "spot":
            L["spot_x"], L["spot_y"], L["spot_mix"] = d["sx"], d["sy"], d["mix"]
        elif d["mode"] in ("spotK", "spotF"):
            L["spot_size"], L["spot_soft"] = d["size"], d["soft"]
        return L

    def hud(self):
        """Info line for the light under the cursor or in the gesture."""
        rid = self._drag["id"] if self._drag else self._hover
        L = next((x for x in self.lights if x.get("id") == rid), None)
        if L is None:
            L = next((x for x in self.lights if x.get("selected")), None)
        if L is None:
            return ""
        L = self._preview(L)
        parts = ["%s" % L.get("name", ""),
                 "Az %+.1f°" % float(L.get("azimuth", 0.0)),
                 "El %+.1f°" % float(L.get("elevation", 0.0)),
                 "Size %.1f°" % float(L.get("size", 0.0)),
                 "Str %.2f" % float(L.get("stretch", 1.0)),
                 "Rot %+.0f°" % float(L.get("rotation", 0.0))]
        if L.get("intensity") is not None:               # 0.40.8: intensity absolute + stops
            I = float(L.get("intensity") or 0.0)
            parts.insert(1, "Int %s" % ("off" if I <= 0 else "%.4g (%+.1f EV)" % (I, math.log2(I))))
        if int(L.get("type", 0) or 0) > 0:
            parts.append("Dist %.2f m" % float(L.get("distance", 0.0)))
        if float(L.get("spot_mix", 0.0) or 0.0) > 0.0:
            parts.append("Lamp %+.2f / %+.2f" % (float(L.get("spot_x", 0.0)), float(L.get("spot_y", 0.0))))
        if L.get("pinned"):
            parts.append("Pin (follows camera)")
        return "   ".join(parts)

    # ------------------------------------------------------------ input
    def _raw(self, e):
        return e.position() if hasattr(e, "position") else e.pos()

    def _pos(self, e):
        """Mouse position in map coordinates (0.35.16: zoom included)."""
        return self._to_map(self._raw(e))

    def mousePressEvent(self, e):
        if e.button() == QtCore.Qt.MiddleButton and self.zoom > 1.0:
            self._pan = (self._raw(e), QtCore.QPointF(self._center()))     # pan
            return
        if self.__dict__.get("_adding"):                     # 0.41.5: place light
            if e.button() == QtCore.Qt.LeftButton:
                self._add_at(self._pos(e))
            else:
                self.arm_add(None)
            return
        eh = self._edge_hit(e) if e.button() == QtCore.Qt.LeftButton else None
        if eh is not None:                                   # 0.41.5: size x/y
            self._edge = {"role": eh[0], "L": eh[1], "id": eh[1]["id"], "vals": None, "t": 0.0,
                          "off": eh[2] if len(eh) > 2 else 0.0}
            if eh[0] == "R":                                 # 0.44.4.6: rotate handle
                self._rot_start(self._edge, self._raw(e))
            self.setFocus()
            return
        hit = self._ctl_hit(e) if e.button() in (QtCore.Qt.LeftButton, QtCore.Qt.RightButton) else None
        if hit is not None:                                  # 0.41.3: lamps -> scrim editor
            c = self._ctl()
            c.mousePressEvent(e)
            self.setFocus()
            self.update()
            return
        if e.button() == QtCore.Qt.RightButton:
            # 0.44.2 (Leonard): right-click on a light = same menu as in the render view
            L = self._hit(self._pos(e))
            fn = getattr(self.io, "light_menu", None)
            if L is not None and fn is not None:
                gp = e.globalPosition().toPoint() if hasattr(e, "globalPosition") else e.globalPos()
                QtCore.QTimer.singleShot(0, lambda: self._light_menu(fn, L["id"], gp))
            return
        if e.button() != QtCore.Qt.LeftButton:
            return
        pos = self._pos(e)
        raw = self._raw(e)
        try:
            ed = self._edit_hit(pos)                         # 0.40.9: lamp/spot handles
        except Exception as ex:
            ed = None
            self.status = "Handles: %s" % ex
        if ed is not None:
            ed["pos"] = pos
            self._edit = ed
            self.setFocus()
            self.update()
            return
        cc = self.cam_chip()
        if cc is not None and cc.contains(raw):              # 0.18: toggle centering
            self.center_cam = not self.center_cam
            self.refresh(force=True)
            return
        chip = self.studio_chip()
        if chip is not None and chip.contains(raw):          # 0.15: select studio
            self.studio_selected = True
            self._notify_studio()
            self.update()
            return
        if self.studio_selected:
            self.studio_selected = False
            self._notify_studio()
        hh = self._handle_hit(pos)            # 0.35.16: spot handles (zoomed)
        if hh is not None:
            role, HL = hh
            self._drag = {"id": HL["id"], "mode": "spot" + role, "x0": pos.x(), "y0": pos.y(),
                          "rx0": raw.x(), "ry0": raw.y(), "L": HL,
                          "size": float(HL.get("spot_size", 0.7) or 0.7),
                          "soft": float(HL.get("spot_soft", 2.0) or 2.0), "moved": False}
            return
        spot_L = self._spot_hit(pos)          # 0.13: grab crosshair directly
        L = spot_L or self._hit(pos)
        if L is None and self.edit_lamps and any(q.get("selected") for q in self.lights):
            # 0.44.4.15 (Leonard: "the box always loses its selection when you change
            # something"): in edit mode a click beside it deselects nothing -- falloff
            # and diamond often lie outside the luminaire; a near miss lost the light
            self.status = "Edit lamps: click a lamp or another light · E = done"
            self.update()
            return
        if L is None:
            # 0.44.2 (Leonard): click on empty space deselects the lights
            fn = getattr(self.io, "deselect_lights", None)
            if fn is not None:
                self._call(fn)
                self.refresh(force=True)
            return
        mods = e.modifiers()
        shift = bool(mods & QtCore.Qt.ShiftModifier)
        alt = bool(mods & QtCore.Qt.AltModifier)
        if shift and not alt and spot_L is None and not self.edit_lamps and getattr(self.io, "duplicate", None) is not None:
            # 0.35.5: Shift+drag = drag a copy (original stays put)
            try:
                nid = self.io.duplicate(L["id"])
            except Exception as ex:
                nid = None
                self.status = "Copy: %s" % ex
            self.refresh(force=True)
            copy = next((q for q in self.lights if q["id"] == nid), None) if nid else None
            if copy is None:
                self.update()
                return
            L = copy
            self.status = "Light copied – drag to set its direction"
        else:
            self._call(self.io.select, L["id"])
        if spot_L is not None or mods & (QtCore.Qt.ControlModifier | QtCore.Qt.MetaModifier):
            mode = "spot"
        elif alt and shift:
            mode = "rot"                    # 0.35.5: rotate is now Shift+Alt (was Shift)
        elif alt:
            mode = "dist"
        else:
            mode = "aim"
        if self.edit_lamps and mode in ("aim", "dist", "rot"):
            # 0.44.4.20 (Leonard: "in lamp edit mode you should not be able to move
            # the luminaire"): a click only selects, the luminaire stays put
            self.status = "Edit Lamps: the light stays where it is – drag its lamps · E = done"
            self.refresh(force=True)
            return
        if mode == "dist" and not int(L.get("type", 0) or 0):
            self.status = "HDR lights have no distance – Shift+wheel changes the size"
            self.update()
            return
        self._drag = {"id": L["id"], "mode": mode, "x0": pos.x(), "y0": pos.y(),
                      "rx0": raw.x(), "ry0": raw.y(),
                      "az": float(L.get("azimuth", 0.0)), "el": float(L.get("elevation", 0.0)),
                      "az0": float(L.get("azimuth", 0.0)), "el0": float(L.get("elevation", 0.0)),
                      "dist": float(L.get("distance", 1.0)), "dist0": float(L.get("distance", 1.0)),
                      "rot": float(L.get("rotation", 0.0)), "rot0": float(L.get("rotation", 0.0)),
                      "sx": float(L.get("spot_x", 0.0) or 0.0), "sy": float(L.get("spot_y", 0.0) or 0.0),
                      "sx0": float(L.get("spot_x", 0.0) or 0.0), "sy0": float(L.get("spot_y", 0.0) or 0.0),
                      "mix": float(L.get("spot_mix", 0.0) or 0.0),
                      "fp": footprint(L, *self._msize()),
                      "moved": False}
        if mode == "spot" and self._drag["mix"] <= 0.0:
            self._drag["mix"] = 1.0          # Ctrl+drag turns the gradient on

    def mouseMoveEvent(self, e):
        if self._pan is not None:
            r0, c0 = self._pan
            r = self._raw(e)
            self.zc = QtCore.QPointF(c0.x() - (r.x() - r0.x()) / (self.MIRROR * self.zoom),
                                     c0.y() - (r.y() - r0.y()) / self.zoom)
            self.update()
            return
        ed = self.__dict__.get("_edge")
        if ed is not None:                                   # 0.41.5: drag size x/y
            ed["alt"] = bool(e.modifiers() & QtCore.Qt.AltModifier)    # 0.44.2: both sides
            if ed["role"] == "R":
                mods = e.modifiers() | QtWidgets.QApplication.keyboardModifiers()
                ed["vals"] = self._rot_values(ed, self._raw(e), mods)
            else:
                ed["vals"] = self._edge_values(ed, self._raw(e))
            import time as _t
            hdr = int((ed.get("L") or {}).get("type", 0) or 0) <= 0
            if hdr:
                # 0.48.9: HDR lights as when dragging the center (0.44.2) -- every
                # step would be a bake in Modo; preview only here (local
                # background), applied on release
                if self._live_due():
                    self._update_bg_live()
            elif _t.time() - ed["t"] > 0.06:
                if not getattr(self, "_live", False):
                    self._live_begin()
                pend = getattr(self.io, "live_pending", None)          # 0.44.4.6: only inside the open block
                if not (pend and self._call(pend)):
                    ed["t"] = _t.time()
                    try:
                        self._send_edge(ed, True)
                    except TypeError:
                        pass
                    except Exception as ex:
                        self.status = "Error: %s" % ex
            if ed["role"] == "R":
                self.status = "Rotation %+.0f°  ·  Ctrl: 45° steps" % ed["vals"]["rotation"]
            else:
                self.status = "Size %.1f°  ·  Stretch %.2f" % (ed["vals"]["size"], ed["vals"]["stretch"])
            self.update()
            return
        c0 = self.__dict__.get("_scr")
        if self._drag is None and (c0 is None or c0._drag is None):
            eh = self._edge_hit(e)
            if eh is not None:
                r = eh[0]
                if r == "R":                                 # 0.44.4.6
                    self.setCursor(QtCore.Qt.OpenHandCursor)
                    self.status = "Drag to rotate the light  ·  Ctrl: 45° steps"
                    return
                self.setCursor(QtCore.Qt.SizeHorCursor if r in ("E", "W") else
                               QtCore.Qt.SizeVerCursor if r in ("N", "S") else
                               QtCore.Qt.SizeFDiagCursor if r in ("NE", "SW") else QtCore.Qt.SizeBDiagCursor)
                return
        c = self.__dict__.get("_scr")
        if c is not None and c._drag is not None:            # 0.41.3: drag lamp
            c.mouseMoveEvent(e)
            return
        if c is not None and self._drag is None:             # hover over lamp handles
            hov = self._ctl_hit(e)
            hov = "core" if isinstance(hov, tuple) else hov
            if hov != c._hover:
                c._hover = hov
                self.update()
            if hov is not None:
                self.setCursor(QtCore.Qt.SizeAllCursor if hov in ("core", "tilt") else QtCore.Qt.SizeFDiagCursor)
                return
        pos = self._pos(e)
        raw = self._raw(e)
        ed = getattr(self, "_edit", None)
        if ed is not None:                                   # 0.40.9
            ed["pos"] = pos
            ed["vals"] = self._edit_values(ed, pos)
            self.update()
            return
        d = self._drag
        if d is None:
            L = self._hit(pos)
            hov = L["id"] if L else None
            if hov != self._hover:
                self._hover = hov
                self.setCursor(QtCore.Qt.OpenHandCursor if L else QtCore.Qt.ArrowCursor)
                self.update()
            return
        if not d["moved"] and math.hypot(raw.x() - d.get("rx0", raw.x()),
                                         raw.y() - d.get("ry0", raw.y())) < DRAG_DEADZONE:
            return                        # 0.35.17: click wobble -> no jump
        if d["mode"] == "aim":
            # 0.35.17: relative to the click point (before, the light center jumped
            # to the mouse = offset between click and center)
            w_, h_ = self._msize()
            az_p, el_p = from_xy(d["x0"], d["y0"], w_, h_, self.az0)
            az_n, el_n = from_xy(pos.x(), pos.y(), w_, h_, self.az0)
            daz = ((az_n - az_p + 180.0) % 360.0) - 180.0
            d.update(az=((d["az0"] + daz + 180.0) % 360.0) - 180.0,
                     el=max(-90.0, min(90.0, d["el0"] + el_n - el_p)))
        elif d["mode"] in ("spotK", "spotF"):
            L0 = d["L"]
            x, y = self._map_to_card(L0, pos.x(), pos.y())
            r = math.hypot(x - float(L0.get("spot_x", 0.0) or 0.0), y - float(L0.get("spot_y", 0.0) or 0.0))
            if d["mode"] == "spotK":
                d["size"] = max(0.05, min(3.0, r))
            else:
                d["soft"] = max(1.1, min(4.0, r / max(d["size"], 1e-3)))
        elif d["mode"] == "dist":
            up = (d["ry0"] - raw.y()) / DRAG_PX_PER_STOP
            d["dist"] = max(0.02, d["dist0"] * 2.0 ** up)
        elif d["mode"] == "spot":
            rx, ry = d["fp"]
            d["sx"], d["sy"] = spot_from_drag(d["sx0"], d["sy0"], pos.x() - d["x0"],
                                              pos.y() - d["y0"], rx, ry, d["rot0"])
        else:
            rot = d["rot0"] + self.MIRROR * (raw.x() - d["rx0"]) * DRAG_DEG_PER_PX
            d["rot"] = ((rot + 180.0) % 360.0) - 180.0
        if not d["moved"]:
            d["moved"] = True
            d["live"] = self._live_ok(d)                     # 0.44.2
            if d["live"]:
                self._live_begin()
        if self._live_due():
            if d.get("live") and self._apply_due():
                self._send(d, final=False)
            self._update_bg_live()
        self._notify([self._preview(L) for L in self.lights])
        self.update()

    def leaveEvent(self, e):
        if self._hover is not None and self._drag is None:
            self._hover = None              # 0.35.6: focus gone, outline subdued again
            self.update()

    def mouseReleaseEvent(self, e):
        try:
            self._mouse_release(e)
        finally:
            try:
                self._sync_lamp_btn()                        # 0.44.2: active lamp
            except Exception:
                pass

    def _mouse_release(self, e):
        if self._pan is not None:
            self._pan = None
            return
        ed = self.__dict__.pop("_edge", None)
        if ed is not None:                                   # 0.41.5
            if ed["vals"]:
                self._call(self._send_edge, ed, False)
            if getattr(self, "_live", False):
                self._live_end()
            self.refresh(force=True)
            return
        c = self.__dict__.get("_scr")
        if c is not None and c._drag is not None:            # 0.41.3
            c.mouseReleaseEvent(e)
            self.status = c.status or self.status
            self.refresh(force=True)
            return
        ed, self._edit = getattr(self, "_edit", None), None
        if ed is not None:                                   # 0.40.9: handle released
            vals = ed.get("vals")
            if vals:
                self._call(self.io.bg_spot_edit, ed["i"], vals)
                self.refresh(force=True)
            self.update()
            return
        d, self._drag = self._drag, None
        if d is None:
            return
        if d["moved"]:
            self._send(d, final=True)
            if getattr(self, "_live", False):
                self._live_end()
            else:
                self.refresh(force=True)
        self.update()

    # ------------------------------------------------------------ Lamps (0.41.3)
    # The lamps of the selected light are handled by the same code as the former
    # scrim editor (scrim.ScrimEditor): contours for size/softness,
    # tilt diamond, cores, live while dragging, Shift fine, Ctrl/Cmd snaps,
    # wheel size, Shift+wheel softness, Ctrl/Cmd+wheel level, Alt+wheel intensity,
    # double-click new lamp / tilt 0, right-click color, Del deletes.
    # ------------------------------------------------------------ 0.41.5: place lights
    def arm_add(self, kind=None, typ=None):
        """kind 'light' = the next click in the map places a new light
        there; None = cancel."""
        self._adding = {"kind": kind, "type": typ} if kind else None
        self.setCursor(QtCore.Qt.CrossCursor if kind else QtCore.Qt.ArrowCursor)
        self.status = "Click in the map to place the new light  ·  Esc cancels" if kind else ""
        for f in getattr(self, "add_listeners", []):
            try:
                f(kind)
            except Exception:
                pass
        self.setFocus()
        self.update()

    def _add_at(self, pos):
        ad = self.__dict__.get("_adding")
        az, el = from_xy(pos.x(), pos.y(), *self._msize(), self.az0)
        fn = getattr(self.io, "add_light", None)
        self.arm_add(None)
        if fn is None:
            self.status = "Adding lights is not available here"
            return
        self._call(fn, round(az, 2), round(el, 2), ad.get("type"))

    def _ctl(self):
        c = self.__dict__.get("_scr")
        if c is None:
            c = self._scr = _make_ctl(self)
        return c

    def _screen_view(self, L, off=0.0):
        """Card view of the luminaire in widget pixels (like scrim.CardView).
        0.44.4.6: off = copy at the seam (+-width, as when drawing)."""
        from qkLight_ui import scrim as SCR
        w, h = self._msize()
        cx, cy = to_xy(L.get("azimuth", 0.0), L.get("elevation", 0.0), w, h, self.az0)
        cx += float(off)
        rx, ry = footprint(L, w, h)
        c = self._vt().map(QtCore.QPointF(cx, cy))
        flat = SCR.CardView(c.x(), c.y(), self.MIRROR * rx * self.zoom, ry * self.zoom,
                            self.MIRROR * float(L.get("rotation", 0.0) or 0.0))
        if int(L.get("type", 0) or 0) <= 0:                   # 0.48.8: HDR on the sphere
            return SphereView(L, w, h, self.az0, float(off), self._vt(), flat)
        return flat

    def _ctl_sync(self):
        """Pass the selected light to the scrim editor (not while it is working)."""
        c = self._ctl()
        L = self._sel_area()
        if c._drag is not None or c._wheel_pending is not None:
            return c
        if L is not None and self._drag is not None:
            L = self._preview(L)                             # 0.44.2: lamps follow
        sig = repr(sorted(L.items())) if L is not None else None
        if sig != self.__dict__.get("_ctl_sig"):             # only on change (no repaint loop)
            self._ctl_sig = sig
            c.set_lights([dict(L, selected=True)] if L is not None else [])
        return c

    # ------------------------------------------------------------ 0.41.5: size x/y
    EDGE_H = (("E", 1, 0), ("W", -1, 0), ("N", 0, 1), ("S", 0, -1),
              ("NE", 1, 1), ("NW", -1, 1), ("SE", 1, -1), ("SW", -1, -1))

    def _edge_light(self):
        """Selected light with size and rotate handles, or None.
        0.48.7 (Leonard: "could it be that the handles (rotate, scale, etc)
        are gone?" on a rectangular HDR light): HDR lights too -- since
        0.46.2 they have shapes, stretch and rotation like luminaires. The
        math (footprint, CardView, share of size) applies to both."""
        return self._sel_area()

    EDGE_ROT_PX = 18.0          # 0.44.4.6: rotate handle this far above the top edge

    def _edge_handles(self, L):
        """[(role, (sx, sy) screen)] of the copy in the middle (off 0)."""
        return [(r, q) for r, q, off in self._edge_handles_all(L, only=0.0)]

    def _edge_handles_all(self, L, only=None):
        """[(role, (sx, sy) screen, off)] -- edges, corners and (0.44.4.6)
        the rotate handle "R" above the top edge. 0.44.4.6 (Leonard: "the scale
        handles on the right side are missing when the luminaire leaves the view
        and comes back in on the other side"): for every copy at
        the seam (as the luminaire itself is drawn), as far as visible."""
        W, H = self.width(), self.height()
        out = []
        for off in ((only,) if only is not None else (-float(self._msize()[0]), 0.0, float(self._msize()[0]))):
            v = self._screen_view(L, off)
            pts = [(r, v.to_px(x, y)) for r, x, y in self.EDGE_H]
            pts.append(("R", self._rot_handle_pos(v)[1]))
            if only is None and not any(-8.0 <= x <= W + 8.0 and -8.0 <= y <= H + 8.0 for _r, (x, y) in pts):
                continue
            if off:
                # 0.44.4.21 (Leonard: "when zooming out, these handles that repeat"):
                # the copy at the seam only with the handles that lie on the map
                r_ = self._vt().mapRect(self._map_rect()).adjusted(-4, -4, 4, 4)
                pts = [(r, q) for r, q in pts if r_.contains(QtCore.QPointF(*q))]
            out.extend((r, q, off) for r, q in pts)
        return out

    def _rot_handle_pos(self, v):
        """0.48.9 (Leonard: "the rotate handle ... disappears when the luminaire is near
        the top edge of the view"): handle above the top edge; if it lies outside
        the widget or the top edge jumps (HDR across the pole), below the
        bottom edge. Direction from a short step, not from the edge.
        Returns (edge point, handle point)."""
        W, H = self.width(), self.height()
        c = v.to_px(0.0, 0.0)

        def side(sgn):
            e = v.to_px(0.0, sgn)
            s = v.to_px(0.0, 0.3 * sgn)
            dx, dy = s[0] - c[0], s[1] - c[1]
            n = math.hypot(dx, dy) or 1.0
            jump = math.hypot(e[0] - c[0], e[1] - c[1]) > 4.0 * n / 0.3 + 4.0
            q = (e[0] + dx / n * self.EDGE_ROT_PX, e[1] + dy / n * self.EDGE_ROT_PX)
            ok = (not jump) and 4.0 <= q[0] <= W - 4.0 and 4.0 <= q[1] <= H - 4.0
            return ok, e, q
        ok, e, q = side(1.0)
        if not ok:
            ok2, e2, q2 = side(-1.0)
            if ok2:
                return e2, q2
        return e, q

    def _edge_hit(self, e):
        L = self._edge_light()
        if L is None:
            return None
        q = self._raw(e)
        best = None
        for role, (x, y), off in self._edge_handles_all(L):
            d = math.hypot(q.x() - x, q.y() - y)
            if d <= 7.0 and (best is None or d < best[0]):
                best = (d, role, off)
        return (best[1], L, best[2]) if best else None

    @staticmethod
    def _snap_mods():
        """0.44.4.6: Ctrl snaps (macOS: Control = Qt Meta; Cmd = Qt Control counts too)."""
        return QtCore.Qt.MetaModifier | QtCore.Qt.ControlModifier

    def _rot_start(self, ed, q):
        """Rotate handle pressed: remember center, start angle and direction (the
        screen is mirrored -- the direction comes from a probe degree)."""
        L = ed["L"]
        off = ed.get("off", 0.0)
        r0 = float(L.get("rotation", 0.0) or 0.0)

        def top_ang(rot):
            v = self._screen_view(dict(L, rotation=rot), off)
            c, t = v.to_px(0.0, 0.0), v.to_px(0.0, 0.3)       # 0.48.9: short step (pole)
            return math.degrees(math.atan2(t[1] - c[1], t[0] - c[0]))
        ds = ((top_ang(r0 + 1.0) - top_ang(r0) + 180.0) % 360.0) - 180.0
        v0 = self._screen_view(L, off)
        c = v0.to_px(0.0, 0.0)
        ang0 = math.degrees(math.atan2(q.y() - c[1], q.x() - c[0]))
        e0 = self._rot_handle_pos(v0)[0]                     # 0.48.9: handle direction vs. mouse
        grip0 = ((ang0 - math.degrees(math.atan2(e0[1] - c[1], e0[0] - c[0])) + 180.0) % 360.0) - 180.0
        ed.update(rot0=r0, sign=(1.0 / ds) if abs(ds) > 1e-6 else 1.0, c=c, ang0=ang0, grip0=grip0)

    def _rot_values(self, ed, q, mods):
        """0.44.4.6 (Leonard: "a handle for rotating the luminaires, with
        45-degree snapping when holding Ctrl"): rotation about the luminaire center."""
        c = ed["c"]
        ang = math.degrees(math.atan2(q.y() - c[1], q.x() - c[0]))
        d = ((ang - ed["ang0"] + 180.0) % 360.0) - 180.0
        rot = ed["rot0"] + ed["sign"] * d
        L = ed["L"]
        if int(L.get("type", 0) or 0) <= 0:
            # 0.48.9: HDR on the sphere -- the map distorts the rotation (near the top
            # 1 degree is more than 1 degree on screen). The handle should stay under
            # the mouse: solve the rotation so it points towards the mouse (secant).
            off = ed.get("off", 0.0)

            def hang(r):
                e = self._rot_handle_pos(self._screen_view(dict(L, rotation=r), off))[0]
                return math.degrees(math.atan2(e[1] - c[1], e[0] - c[0]))
            want = ang - ed.get("grip0", 0.0)
            r0, r1 = ed["rot0"], rot
            f0 = ((hang(r0) - want + 180.0) % 360.0) - 180.0
            for _i in range(6):
                f1 = ((hang(r1) - want + 180.0) % 360.0) - 180.0
                if abs(f1) < 0.05 or abs(f1 - f0) < 1e-9:
                    break
                r0, r1, f0 = r1, r1 - f1 * (r1 - r0) / (f1 - f0), f1
            rot = r1
        if mods & self._snap_mods():
            rot = 45.0 * round(rot / 45.0)
        return {"rotation": ((rot + 180.0) % 360.0) - 180.0}

    def _send_edge(self, ed, live):
        if ed["role"] == "R":
            self.io.set(ed["id"], "slRotation", ed["vals"]["rotation"], live)
        else:
            self._send_shape(ed["id"], ed["vals"], live)

    def _send_shape(self, ident, vals, live):
        """0.44.3.10: size, stretch (and for a one-sided drag the direction) of a
        handle drag. In the refire block a command replaces the immediately previous
        one with the same name -- even for another channel (measured live:
        studio.set slSize, then studio.set slStretch -> the size was lost;
        Leonard: "it always jumped back to an even smaller variant"). Hence
        different commands in sequence (ModoIO.set_shape, studio.aim)."""
        fn = getattr(self.io, "set_shape", None)
        if fn is not None:
            fn(ident, vals["size"], vals["stretch"], live)
        else:
            for ch, k in (("slSize", "size"), ("slStretch", "stretch")):
                self.io.set(ident, ch, vals[k], live)
        if "azimuth" in vals:                                # 0.44.2: one-sided
            self.io.aim(ident, vals["azimuth"], vals["elevation"], live)

    def _edge_values(self, ed, q):
        """New size/aspect ratio for the dragged handle.
        0.44.2 (Leonard): without Alt the opposite edge stays put
        (the luminaire moves in the map instead), with Alt the center stays."""
        L = ed["L"]
        v = self._screen_view(L, ed.get("off", 0.0))
        x, y = v.from_px(q.x(), q.y())
        size0, st0 = float(L.get("size", 20.0)), float(L.get("stretch", 1.0) or 1.0)
        role = ed["role"]
        sym = bool(ed.get("alt")) or bool(QtWidgets.QApplication.keyboardModifiers() & QtCore.Qt.AltModifier)
        cx = cy = 0.0
        if sym:
            fx = max(abs(x), 0.05) if ("E" in role or "W" in role) else 1.0
            fy = max(abs(y), 0.05) if ("N" in role or "S" in role) else 1.0
        else:
            fx, cx = edge_extent(x, 1.0 if "E" in role else -1.0) if ("E" in role or "W" in role) else (1.0, 0.0)
            fy, cy = edge_extent(y, 1.0 if "N" in role else -1.0) if ("N" in role or "S" in role) else (1.0, 0.0)
        size = min(170.0, max(0.5, size0 * fy))
        st = min(10.0, max(0.05, st0 * fx / fy))
        out = {"size": size, "stretch": st}
        if not sym and (cx or cy):
            sx, sy = v.to_px(cx, cy)
            inv, _ok = self._vt().inverted()
            m = inv.map(QtCore.QPointF(sx, sy))
            az, el = from_xy(m.x(), m.y(), *self._msize(), self.az0)
            out.update(azimuth=round(az, 3), elevation=round(el, 3))
        return out

    def _ctl_hit(self, e):
        """Scrim editor handle under the mouse (strict) or None."""
        if not self.edit_lamps:                              # 0.44.2
            return None
        c = self._ctl_sync()
        if c.light is None:
            return None
        try:
            return c.pick(self._raw(e), strict=True)
        except Exception as ex:
            self.status = "Lamps: %s" % ex
            return None

    def _ctl_inside(self, e):
        if not self.edit_lamps:                              # 0.44.2
            return False
        c = self._ctl_sync()
        if c.light is None:
            return False
        x, y = self._screen_view(c.light).from_px(self._raw(e).x(), self._raw(e).y())
        return abs(x) <= 1.2 and abs(y) <= 1.2

    def _lamp_remove(self, L, i):
        """Delete lamp (0.43.2: every lamp equal, one command, one
        undo step). Without lamps the luminaire is uniform."""
        self._call(self.io.spot_remove, L["id"], i)

    def keyPressEvent(self, e):
        if e.key() == QtCore.Qt.Key_Escape and self.__dict__.get("_adding"):
            self.arm_add(None)
            return
        if e.text() == "?":                                  # 0.44.3: legend
            self.set_legend()
            return
        if e.key() == QtCore.Qt.Key_Escape and self.show_legend:
            self.set_legend(False)
            return
        if e.key() in (QtCore.Qt.Key_S, QtCore.Qt.Key_M) and e.modifiers() == QtCore.Qt.NoModifier:
            self._solo_mute_key(e.key() == QtCore.Qt.Key_S)    # 0.42.1
            return
        if e.key() in (QtCore.Qt.Key_Plus, QtCore.Qt.Key_Equal, QtCore.Qt.Key_Minus) \
                and not self.edit_lamps:
            # 0.53.0: intensity of the selected lights, 1/3 stop per press (the wheel shapes)
            from qkCore import gestures as G
            sel = [L for L in self.lights if L.get("selected")]
            for L in sel:
                self._tune(L, G.INTENSITY, 1.0 if e.key() != QtCore.Qt.Key_Minus else -1.0)
            if not sel:
                self.status = "Select a light first (+ / − = intensity)."
                self.update()
            return
        if e.key() == QtCore.Qt.Key_E and e.modifiers() == QtCore.Qt.NoModifier:
            self.set_edit_lamps(not self.edit_lamps)         # 0.44.2
            return
        c = self._ctl()
        if self.edit_lamps and c.light is not None and e.key() == QtCore.Qt.Key_L \
                and e.modifiers() == QtCore.Qt.NoModifier:
            c.toggle_shape()                                 # 0.44.4.8: round <-> gradient
            self.status = c.status or self.status
            self.refresh(force=True)
            return
        if self.edit_lamps and c.light is not None and e.key() in (QtCore.Qt.Key_Delete, QtCore.Qt.Key_Backspace):
            self._lamp_remove(c.light, min(c.active, SCR_count(c.light) - 1))
            c.active = 0
            return
        if e.key() in (QtCore.Qt.Key_Delete, QtCore.Qt.Key_Backspace) and e.modifiers() == QtCore.Qt.NoModifier:
            # 0.44.3 (gesture table): Del = the selected light, with all its parts
            sel = [L for L in self.lights if L.get("selected")]
            fn = getattr(self.io, "delete_selected", None)
            if sel and fn is not None:
                self._call(fn)
                self.status = "Deleted: %s" % ", ".join(str(L.get("name", "?")) for L in sel)
                self.refresh(force=True)
                return
        QtWidgets.QWidget.keyPressEvent(self, e)

    def mouseDoubleClickEvent(self, e):
        if self._ctl_inside(e):                              # 0.41.3: as in the scrim editor
            c = self._ctl()
            c.mouseDoubleClickEvent(e)
            self.status = c.status or self.status
            self.refresh(force=True)
            return
        L = self._hit(self._pos(e))
        if L is None and abs(self.zoom - 1.0) > 1e-3:
            self.set_zoom(1.0)                 # 0.35.16: whole map
            return
        # 0.42.1: no more solo by double-click (easily stayed on unnoticed) -- solo/mute via S / M

    def wheelEvent(self, e):
        hit = self._ctl_hit(e)                               # 0.41.3: wheel over a lamp
        if hit is not None:
            c = self._ctl()
            if isinstance(hit, tuple):
                c.active = hit[1]
            c.wheelEvent(e)
            e.accept()
            # 0.44.4.16: after the last notch read the final state (the
            # scene briefly changes selection while reloading the gradient image)
            QtCore.QTimer.singleShot(SCR_WHEEL_IDLE_MS + 200, lambda: self.refresh(force=True))
            return
        chip = self.studio_chip()
        if chip is not None and chip.contains(self._raw(e)):
            self._studio_wheel(e)
            return
        L = self._hit(self._pos(e))
        if L is not None and not L.get("selected"):          # 0.41.5: select first, then scroll
            L = None
        mods = e.modifiers()
        zoom_mods = (mods & (QtCore.Qt.ControlModifier | QtCore.Qt.MetaModifier)) and (mods & QtCore.Qt.ShiftModifier)
        if L is None or zoom_mods:
            steps = (e.angleDelta().y() or e.angleDelta().x()) / 120.0
            if steps:
                self.set_zoom(self.zoom * (2.0 ** (steps / 4.0)), self._raw(e))   # 4 notches = x2
            e.accept()
            return
        if L is None:
            return
        steps = (e.angleDelta().y() or e.angleDelta().x()) / 120.0   # Alt: macOS turns it sideways
        if not steps:
            return
        # 0.53.0 (Leonard 16.11.: one rule): as in the render view. 0.54.1: wheel = intensity,
        # Shift = size, Cmd = softness, Alt = distance, Shift+Alt = stretch,
        # Cmd+Alt = rotation (G.WHEEL[LIGHT])
        from qkCore import gestures as G
        act = G.wheel_action(G.LIGHT, bool(mods & QtCore.Qt.ShiftModifier),
                             bool(mods & (QtCore.Qt.ControlModifier | QtCore.Qt.MetaModifier)),
                             bool(mods & QtCore.Qt.AltModifier))
        if act is None:
            return
        if act == G.DISTANCE and int(L.get("type", 0) or 0) <= 0:
            act = G.ROTATION                              # 0.54.1: HDR light on the sphere has no distance
        self._tune(L, act, G.wheel_steps(act, steps))     # 0.44.4.20: intensity inverted
        e.accept()

    def _tune(self, L, act, steps):
        """0.44.3: wheel on the selected light -- collect notches and after a
        short pause send them as ONE studio.octaneTune (one undo step, same
        math as in the render view). Until then the map previews the value."""
        from qkCore import gestures as G
        what = {G.INTENSITY: "ev", G.SIZE: "width", G.SOFTNESS: "soft", G.DISTANCE: "dist",
                G.STRETCH: "stretch", G.ROTATION: "rot"}[act]
        acc = self.__dict__.setdefault("_tune_acc", {})
        key = (L["id"], what)
        acc[key] = acc.get(key, 0.0) + steps
        k = acc[key]
        if act == G.INTENSITY:
            L["intensity"] = float(L.get("intensity", 1.0) or 0.0) * 2.0 ** (steps * G.EV_PER_NOTCH)
            amount = "%+.1f EV" % (k * G.EV_PER_NOTCH)
        elif act == G.SIZE:
            L["size"] = min(179.0, max(0.5, float(L.get("size", 20.0) or 20.0) * G.SIZE_FACTOR ** steps))
            amount = "%.1f°" % L["size"]
        elif act == G.SOFTNESS:
            L["hardness"] = min(1.0, max(0.0, float(L.get("hardness", 0.35) or 0.0) - G.HARDNESS_STEP * steps))
            amount = "edge %.2f" % L["hardness"]
        elif act == G.STRETCH:                                # 0.53.0
            L["stretch"] = min(20.0, max(0.05, float(L.get("stretch", 1.0) or 1.0) * G.STRETCH_FACTOR ** steps))
            amount = "%.2f" % L["stretch"]
        elif act == G.ROTATION:                               # 0.53.0
            r = float(L.get("rotation", 0.0) or 0.0) + G.ROT_PER_NOTCH * steps
            L["rotation"] = ((r + 180.0) % 360.0) - 180.0
            amount = "%.0f°" % L["rotation"]
        else:
            L["distance"] = min(50.0, max(0.02, float(L.get("distance", 1.0) or 1.0) / G.DIST_FACTOR ** steps))
            amount = "%.2f m" % L["distance"]
        self.status = "%s: %s %s" % (L.get("name", "Light"), act, amount)
        t = getattr(self, "_tune_timer", None)
        if t is None:
            t = self._tune_timer = QtCore.QTimer(self)
            t.setSingleShot(True)
            t.timeout.connect(self._tune_flush)
        t.start(TUNE_IDLE_MS)
        self._update_bg_live()
        self.update()

    def _tune_flush(self):
        acc, self._tune_acc = self.__dict__.get("_tune_acc", {}), {}
        fn = getattr(self.io, "tune", None)
        for (ident, what), k in acc.items():
            if abs(k) < 1e-6 or fn is None:
                continue
            try:
                fn(ident, what, k * 4.0 / 3.0 if what == "ev" else k)   # octaneTune: ev in 1/4 EV
            except Exception as ex:
                self.status = "Error: %s" % ex
        self.refresh(force=True)

    def _studio_wheel(self, e):
        steps = (e.angleDelta().y() or e.angleDelta().x()) / 120.0
        fn = getattr(self.io, "studio_level", None)
        if not steps or fn is None:
            return
        g = float(self.studio.get("gain", 1.0) or 0.0)
        g = max(2.0 ** -6, g if g > 0 else 2.0 ** -6) * WHEEL_STEP ** steps
        self.studio["gain"] = g
        self._live_begin()
        try:
            fn(g, True)
        except Exception as ex:
            self.status = "Error: %s" % ex
        self._wheel_pending = ("__studio__", "gain", g)
        if not hasattr(self, "_wheel_timer"):
            self._wheel_timer = QtCore.QTimer(self)
            self._wheel_timer.setSingleShot(True)
            self._wheel_timer.timeout.connect(self._wheel_done)
        self._wheel_timer.start(WHEEL_IDLE_MS)
        self._notify_studio()
        self.update()
        e.accept()

    def _wheel_done(self):
        pend = getattr(self, "_wheel_pending", None)
        self._wheel_pending = None
        if pend and pend[0] == "__studio__":
            try:
                self.io.studio_level(pend[2], False)
            except Exception as ex:
                self.status = "Error: %s" % ex
        elif pend:
            try:
                self.io.set(pend[0], pend[1], pend[2], False)
            except TypeError:
                pass
            except Exception as ex:
                self.status = "Error: %s" % ex
        self._live_end()

    def _update_bg_live(self):
        """Re-bake the background (sphere lights) locally during a gesture."""
        lights = [self._preview(L) for L in self.lights]
        if not any(not int(L.get("type", 0) or 0) for L in lights):
            return
        bd = getattr(self.io, "backdrop", None)
        bd, gain = bd() if bd else (None, 1.0)
        arr = bake_background(lights, bd, gain, env=self._env_layer())
        if arr is not None:
            h, w, _ = arr.shape
            self._bg_arr = arr
            self._bg = QtGui.QImage(arr.data, w, h, 3 * w, QtGui.QImage.Format_RGB888)
            self._bg_sig = None
