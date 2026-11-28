# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_paintview.py
#
# 0.51.0 painting light (painting blueprint 6.3): the brush in the render image
# (tool 9 "Paint"). No lx.bless -- studio_octpaint hooks it in as
# ctl.pv and passes on mouse, wheel, keys and drawing while the
# tool is active.
#
# Painting does not touch the scene: the stroke is built as a layer in the
# overlay (weight like qkCore.strokes.raster, intersected with the mask of the
# surface under the start). Only on release does ONE studio.paint command go
# to Modo (one undo step). Leonard 9.11.: soft brushes and eraser.
#
# Keys: X brighter/darker · E eraser · A/R/I Auto/Reflect/Illuminate ·
# F mask surface · O mask object · Esc cancel stroke.
# Wheel: strength (1/3 stop) · Shift size · Cmd softness.
# Shift while painting: always a new light · Alt: onto the selected light.

import math
import time

import numpy as np

import studio_config as SC

TIMING_UV = "qkLight.paintTiming"
WIDTH_RANGE = (0.004, 0.40)        # diameter, share of the image width
EV_RANGE = (-4.0, 4.0)
OPACITY = {"light": 0.60, "dark": 0.50, "erase": 0.50}
COLOR = {"light": (255, 236, 190), "dark": (0, 0, 0), "erase": (235, 70, 95)}
GHOST_S = 3.0
TINT_A = 46                        # tint of the surface under the mouse (0..255)
MODES = (("auto", "A", "Auto"), ("reflect", "R", "Reflect"), ("illuminate", "I", "Illuminate"))


_STILL = {"fn": None, "t": 0.0}
STILL_MAX_S = 120.0


STILL_W = 800                      # 0.51.7: width of the image for the brightness of new lights


def grab_small(ctl, w=STILL_W):
    """0.51.7: displayed render view image, downscaled (h, w, 3) uint8.
    The whole image as floats was about 150 MB per new light on a Retina
    screen (3840 x 1600)."""
    QtCore, QtGui, QtWidgets = _qt()
    pm = ctl.label.pixmap() if getattr(ctl, "label", None) is not None else None
    if pm is None or pm.isNull():
        return None
    img = pm.toImage()
    if img.width() > w:
        img = img.scaledToWidth(w, QtCore.Qt.SmoothTransformation)
    img = img.convertToFormat(QtGui.QImage.Format_RGB888)
    W, H, bpl = img.width(), img.height(), img.bytesPerLine()
    a = np.frombuffer(img.constBits(), dtype=np.uint8, count=bpl * H).reshape(H, bpl)[:, :3 * W]
    return np.array(a.reshape(H, W, 3), copy=True)


def still_now():
    """0.51.5: displayed render view image (h, w, 3) 0..1 that a
    stroke came from (for the brightness of new lights), or None."""
    fn = _STILL.get("fn")
    if fn is None or time.time() - _STILL.get("t", 0.0) > STILL_MAX_S:
        return None
    try:
        return fn()
    except Exception:
        return None


def _qt():
    from PySide6 import QtCore, QtGui, QtWidgets
    return QtCore, QtGui, QtWidgets


def _flash(txt, s=2.0):
    try:
        import studio_octpaint as OP
        OP.flash(txt, s)
    except Exception:
        pass


def _run(cmd):
    import studio_octpaint as OP
    OP._run(cmd)


def timing_option():
    try:
        import lx
        if int(lx.eval("query scriptsysservice userValue.isDefined ? {%s}" % TIMING_UV)):
            return bool(int(lx.eval("user.value %s ?" % TIMING_UV)))
    except Exception:
        pass
    return True


def paint_cmd_ok():
    """Does the LOADED module know studio.paint (marker PAINT_V)? Before the first
    restart after installation the command is missing (pattern GRADIENT_EVEN:
    only look, do not import -- a second lx.bless would fail)."""
    import sys
    return int(getattr(sys.modules.get("studio_paintcmds"), "PAINT_V", 0) or 0) >= 1


def poly_cmd_ok():
    """0.51.9: does the loaded studio.paint know areas (poly/replace/light)?"""
    import sys
    return int(getattr(sys.modules.get("studio_paintcmds"), "PAINT_V", 0) or 0) >= 2


POLY_CLOSE_PX = 10.0               # 0.51.9: a click this close to the first point closes the area
POLY_VERTEX_PX = 8.0               # ... this close grabs a point of an area
POLY_EDGE_PX = 6.0                 # ... this close to the line creates a new point
POLY_LASSO_PX = 6.0                # dragged: one point every this many pixels (lasso)
POLY_DBL_S = 0.35                  # double-click closes


def format_pts(pts):
    return ";".join("%.5f,%.5f" % (float(u), float(v)) for u, v in pts)


def _near_seg(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    l2 = dx * dx + dy * dy
    u = 0.0 if l2 < 1e-9 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / l2))
    q = (a[0] + u * dx, a[1] + u * dy)
    return q, math.hypot(p[0] - q[0], p[1] - q[1])


def seg_weight(xx, yy, a, b, r, soft):
    """Weight like qkCore.strokes.raster for a segment a-b (label pixels)."""
    soft = max(float(soft), 0.05)
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    if L2 < 1e-9:
        d = np.hypot(xx - ax, yy - ay)
    else:
        t = np.clip(((xx - ax) * dx + (yy - ay) * dy) / L2, 0.0, 1.0)
        d = np.hypot(xx - (ax + t * dx), yy - (ay + t * dy))
    return np.clip((1.0 - d / max(r, 0.5)) / soft, 0.0, 1.0)


class PaintView(object):
    def __init__(self, ctl):
        self.ctl = ctl
        self.width = 0.04
        self.soft = 0.5
        self.ev = 0.0
        self.sign = 1
        self.erase = False
        self.mode = "auto"
        self.surface = False       # 0.51.1: Leonard -- the surface mask was far too small on the car; F toggles it
        self.obj = False
        self.pts = None            # current stroke (label pixels)
        self.mods = 0
        self.w = None              # weight in the image rectangle (float32)
        self.buf = None            # RGBA (premultiplied) over w
        self.img = None            # QImage on buf
        self.origin = (0, 0)       # label position of w[0, 0]
        self.mask = None           # mask in the geometry image (bool) or None (whole product)
        self.ghost = None          # {"img", "buf", "origin", "until"}
        self.hover_pos = None
        self.hover_lid = -1
        self.tint = None           # {"lid", "img", "buf"}
        self.t = {"press_ms": 0.0, "move": []}
        # 0.51.9 circle an area (tool Area)
        self.poly_on = False
        self.poly = None           # current area (label pixels)
        self.poly_down = False     # mouse pressed while circling (lasso)
        self.poly_last = (0.0, None)   # (time, point) of the last click
        self.edit = None           # {"id", "pts" (Label), "drag": i, "moved": bool, "stroke"}
        self._shape = {"key": None, "val": None}

    # ------------------------------------------------------------ state
    def kind(self):
        return "erase" if self.erase else ("dark" if self.sign < 0 else "light")

    def status(self):
        m = next((n for k, _s, n in MODES if k == self.mode), self.mode)
        if self.poly_on:
            return "Area · %s · EV %+.1f · edge %d %%" % (m, self.ev, int(round(100 * self.soft)))
        what = {"erase": "Eraser", "dark": "Darker", "light": "Paint"}[self.kind()]
        masks = [n for n, on in (("surface", self.surface), ("object", self.obj)) if on] or ["product"]
        return "%s · %s · EV %+.1f · size %.1f %% · soft %d %% · mask %s" % (
            what, m, self.ev, 100.0 * self.width, int(round(100 * self.soft)), "+".join(masks))

    def painting(self):
        return self.pts is not None or self.poly is not None or bool(self.edit and self.edit.get("drag") is not None)

    # ------------------------------------------------------------ position
    def img_rect(self):
        """(x, y, w, h) of the image in label pixels or None."""
        ctl = self.ctl
        m = ctl._mapper()
        d = ctl.data or {}
        if m is None or not d.get("res"):
            return None
        W, H = d["res"]
        a, b = m(-0.5, -0.5), m(W - 0.5, H - 0.5)
        if b[0] - a[0] < 2 or b[1] - a[1] < 2:
            return None
        return (a[0], a[1], b[0] - a[0], b[1] - a[1])

    def radius(self, rect=None):
        rect = rect or self.img_rect()
        return 0.5 * self.width * rect[2] if rect else 10.0

    def _geo(self):
        """(lab, ok, mid) of the geometry image or None (not there yet)."""
        try:
            import modo
            import studio_markerlib as ML
            scene = modo.Scene()
            if not ML.geometry_ready(scene):
                return None
            lab, _s = ML.surfaces(scene)
            ex = getattr(ML._GB, "exr", None)
            if lab is None or ex is None:
                return None
            return lab, ex["ok"], ex.get("mid")
        except Exception as e:
            SC.log("Paint (geometry): %s" % e)
            return None

    def _to_geo(self, x, y, rect, shape):
        He, We = shape
        ex = int((x - rect[0]) / rect[2] * We)
        ey = int((y - rect[1]) / rect[3] * He)
        return ex, ey

    def make_mask(self, x, y, rect, geo=None):
        """Mask under the start point in the geometry image: surface (F), object
        (O), otherwise the whole product. None = no geometry (everything allowed);
        empty array = nothing under the brush."""
        geo = geo if geo is not None else self._geo()
        if geo is None:
            return None
        lab, ok, mid = geo
        ex, ey = self._to_geo(x, y, rect, lab.shape)
        He, We = lab.shape
        r = max(1, int(self.radius(rect) / rect[2] * We))
        # start on the product: nearest product pixel in the brush
        x0, x1, y0, y1 = max(ex - r, 0), min(ex + r + 1, We), max(ey - r, 0), min(ey + r + 1, He)
        if x0 >= x1 or y0 >= y1:
            return np.zeros(lab.shape, dtype=bool)
        sub = np.asarray(ok[y0:y1, x0:x1], dtype=bool)
        if not sub.any():
            return np.zeros(lab.shape, dtype=bool)
        if not (0 <= ex < We and 0 <= ey < He and ok[ey, ex]):
            ys, xs = np.nonzero(sub)
            k = int(np.argmin((xs + x0 - ex) ** 2 + (ys + y0 - ey) ** 2))
            ex, ey = int(xs[k] + x0), int(ys[k] + y0)
        m = np.asarray(ok, dtype=bool)
        if self.surface and lab[ey, ex] >= 0:
            m = m & (lab == lab[ey, ex])
        if self.obj and mid is not None and mid[ey, ex] >= 0:
            m = m & (mid == mid[ey, ex])
        return m

    # ------------------------------------------------------------ mouse
    def press(self, x, y, mods):
        if self.poly_on:
            return self.poly_press(x, y, mods)
        QtCore, QtGui, QtWidgets = _qt()
        ctl = self.ctl
        t0 = time.perf_counter()
        rect = self.img_rect()
        if rect is None:
            _flash("Paint: no render view yet", 2.0)
            return True
        if not paint_cmd_ok():
            _flash("Paint: restart Modo once to enable the new command", 4.0)
            return True
        m = self.make_mask(x, y, rect)
        if m is not None and not m.any():
            _flash("Nothing of the product under the brush", 1.5)
            return True
        self.mask = m
        self.mods = mods
        x0, y0 = int(math.floor(rect[0])), int(math.floor(rect[1]))
        w_, h_ = int(math.ceil(rect[2])) + 2, int(math.ceil(rect[3])) + 2
        self.origin = (x0, y0)
        self.w = np.zeros((h_, w_), dtype=np.float32)
        self.buf = np.zeros((h_, w_, 4), dtype=np.uint8)
        self.img = QtGui.QImage(self.buf.data, w_, h_, 4 * w_, QtGui.QImage.Format_RGBA8888_Premultiplied)
        self.pts = [(x, y)]
        self.ghost = None
        self.t = {"press_ms": 0.0, "move": []}
        ctl.g = {"mode": "paint", "L": None, "idx": -1, "a": (x, y), "b": (x, y), "trail": [], "mods": mods}
        self._stamp((x, y), (x, y), rect)
        self.t["press_ms"] = 1000.0 * (time.perf_counter() - t0)
        ctl._update()
        return True

    def move(self, x, y):
        if self.poly_on:
            return self.poly_move(x, y)
        if self.pts is None:
            return False
        t0 = time.perf_counter()
        rect = self.img_rect()
        if rect is None:
            return True
        a = self.pts[-1]
        if math.hypot(x - a[0], y - a[1]) < 0.75:
            return True
        self.pts.append((x, y))
        if self.ctl.g is not None:
            self.ctl.g["b"] = (x, y)
        self._stamp(a, (x, y), rect)
        self.t["move"].append(1000.0 * (time.perf_counter() - t0))
        self.ctl._update()
        return True

    def _stamp(self, a, b, rect):
        """Segment a-b into the weight (maximum), intersected with the mask, and
        the colour in the same rectangle anew."""
        r = self.radius(rect)
        ox, oy = self.origin
        h_, w_ = self.w.shape
        x0 = max(int(math.floor(min(a[0], b[0]) - r)) - ox - 1, 0)
        x1 = min(int(math.ceil(max(a[0], b[0]) + r)) - ox + 2, w_)
        y0 = max(int(math.floor(min(a[1], b[1]) - r)) - oy - 1, 0)
        y1 = min(int(math.ceil(max(a[1], b[1]) + r)) - oy + 2, h_)
        if x0 >= x1 or y0 >= y1:
            return
        yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
        xx += ox + 0.5
        yy += oy + 0.5
        wv = seg_weight(xx, yy, a, b, r, self.soft).astype(np.float32)
        if self.mask is not None:
            He, We = self.mask.shape
            ex = np.clip(((xx[0] - rect[0]) / rect[2] * We).astype(np.int64), 0, We - 1)
            ey = np.clip(((yy[:, 0] - rect[1]) / rect[3] * He).astype(np.int64), 0, He - 1)
            inside = ((xx[0] >= rect[0]) & (xx[0] < rect[0] + rect[2]))[None, :] & \
                ((yy[:, 0] >= rect[1]) & (yy[:, 0] < rect[1] + rect[3]))[:, None]
            wv = np.where(self.mask[np.ix_(ey, ex)] & inside, wv, 0.0)
        reg = self.w[y0:y1, x0:x1]
        np.maximum(reg, wv, out=reg)
        k = self.kind()
        al = reg * OPACITY[k]
        col = COLOR[k]
        out = self.buf[y0:y1, x0:x1]
        out[..., 3] = (255.0 * al).astype(np.uint8)
        for i in range(3):
            out[..., i] = (col[i] * al).astype(np.uint8)

    def release(self, x, y):
        if self.poly_on:
            return self.poly_release(x, y)
        QtCore, QtGui, QtWidgets = _qt()
        ctl = self.ctl
        if self.pts is None:
            return False
        self.move(x, y)
        pts, mods = self.pts, self.mods
        self.pts = None
        ctl.g = None
        self.ghost = {"img": self.img, "buf": self.buf, "origin": self.origin, "until": time.time() + GHOST_S}
        uv = self.to_uv(pts)
        if not uv:
            self.ghost = None
            ctl._update()
            return True
        shift = bool(mods & QtCore.Qt.ShiftModifier)
        alt = bool(mods & QtCore.Qt.AltModifier)
        cmd = self.command(uv, new=shift, keep=alt)
        _STILL["fn"], _STILL["t"] = (lambda c=ctl: grab_small(c)), time.time()   # 0.51.5
        if timing_option():
            mv = self.t["move"]
            SC.log("Paint timing: mask %.1f ms at press, draw %.2f ms per move (max %.2f, %d moves), %d points" % (
                self.t["press_ms"], (sum(mv) / len(mv)) if mv else 0.0, max(mv) if mv else 0.0, len(mv),
                len(uv)))
        _flash({"erase": "Erasing …", "dark": "Darker …", "light": "Light …"}[self.kind()], 1.0)
        QtCore.QTimer.singleShot(0, lambda: (_run(cmd), ctl.refresh()))
        ctl._update()
        return True

    def cancel(self):
        if self.poly is not None or (self.edit and self.edit.get("drag") is not None):
            self.poly, self.poly_down = None, False
            if self.edit:
                self.edit = None
                self._shape["key"] = None
            self.ctl.g = None
            _flash("Area cancelled", 1.0)
            self.ctl._update()
            return True
        if self.pts is None:
            return False
        self.pts = None
        self.ctl.g = None
        self.ghost = None
        _flash("Stroke cancelled", 1.0)
        self.ctl._update()
        return True

    def to_uv(self, pts):
        """Label points -> (u, v) 0..1 of the render resolution, thinned out."""
        from qkCore import strokes as ST
        rect = self.img_rect()
        if rect is None:
            return []
        d = self.ctl.data or {}
        out = []
        for x, y in pts:
            if d.get("ores") and d.get("map") and not d.get("cal_ok", True):
                px = self.ctl.to_pixel(x, y, clamp=True)      # 0.26: Octane's grid
                if px is None:
                    continue
                W, H = d["res"]
                out.append(((px[0] + 0.5) / W, (px[1] + 0.5) / H))
            else:
                out.append(((x - rect[0]) / rect[2], (y - rect[1]) / rect[3]))
        return ST.simplify(out, tol=0.0015)

    def command(self, uv, new=False, keep=False):
        c = "studio.paint pts:{%s} width:%.4f soft:%.3f" % (format_pts(uv), self.width, self.soft)
        if abs(self.ev) > 1e-6:
            c += " ev:%.3f" % self.ev
        if self.erase:
            c += " erase:true"
        elif self.sign < 0:
            c += " dark:true"
        if self.mode != "auto":
            c += " mode:%s" % self.mode
        if not self.surface:
            c += " surface:false"
        if self.obj:
            c += " obj:true"
        if new:
            c += " new:true"
        elif keep:
            c += " keep:true"
        return c

    # ------------------------------------------------------------ wheel and keys
    def wheel(self, x, y, steps, mods):
        QtCore, QtGui, QtWidgets = _qt()
        shift = bool(mods & QtCore.Qt.ShiftModifier)
        cmd = bool(mods & (QtCore.Qt.ControlModifier | QtCore.Qt.MetaModifier))
        if shift:
            self.width = min(max(self.width * 1.15 ** steps, WIDTH_RANGE[0]), WIDTH_RANGE[1])
        elif cmd:
            self.soft = min(max(round(self.soft + 0.1 * steps, 2), 0.0), 1.0)
        else:
            self.ev = min(max(round((self.ev + steps / 3.0) * 3.0) / 3.0, EV_RANGE[0]), EV_RANGE[1])
        _flash(self.status(), 1.5)
        self.ctl._update()
        return True

    def key(self, ev):
        """True if the key belonged to the brush."""
        QtCore, QtGui, QtWidgets = _qt()
        k = ev.key()
        if k == QtCore.Qt.Key_Escape:
            return self.cancel()
        if self.poly_on and self.poly is not None:
            if k in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
                return self.poly_close()
            if k in (QtCore.Qt.Key_Backspace, QtCore.Qt.Key_Delete):
                self.poly = self.poly[:-1] or None
                self.ctl._update()
                return True
            return False
        if self.pts is not None:
            return False
        if k == QtCore.Qt.Key_X:
            self.erase = False
            self.sign = -self.sign
        elif k == QtCore.Qt.Key_E:
            self.erase = not self.erase
        elif k in (QtCore.Qt.Key_A, QtCore.Qt.Key_R, QtCore.Qt.Key_I):
            self.mode = {QtCore.Qt.Key_A: "auto", QtCore.Qt.Key_R: "reflect", QtCore.Qt.Key_I: "illuminate"}[k]
        elif k == QtCore.Qt.Key_F:
            self.surface = not self.surface
            self.tint, self.hover_lid = None, None
        elif k == QtCore.Qt.Key_O:
            self.obj = not self.obj
            self.tint, self.hover_lid = None, None
        else:
            return False
        _flash(self.status(), 2.0)
        self.ctl._update()
        return True

    # ------------------------------------------------------------ Hover
    def hover(self, x, y, mods=0):
        # only redraw when something changes (the hover tick keeps running
        # once something was drawn -- otherwise it would draw in a loop)
        changed = self.hover_pos != (x, y)
        self.hover_pos = (x, y)
        if self.surface or self.obj:
            rect = self.img_rect()
            geo = self._geo() if rect is not None else None
            lid = -1
            if geo is not None:
                lab, ok, mid = geo
                ex, ey = self._to_geo(x, y, rect, lab.shape)
                if 0 <= ey < lab.shape[0] and 0 <= ex < lab.shape[1] and ok[ey, ex]:
                    lid = (int(lab[ey, ex]) if self.surface else -2,
                           int(mid[ey, ex]) if self.obj and mid is not None else -2)
            if lid != self.hover_lid:
                self.hover_lid = lid
                self.tint = None
                if lid != -1 and geo is not None:
                    self.tint = self._tint(self.make_mask(x, y, rect, geo), lid)
                changed = True
        if changed:
            self.ctl._update()

    def _tint(self, m, lid):
        QtCore, QtGui, QtWidgets = _qt()
        if m is None or not m.any():
            return None
        He, We = m.shape
        buf = np.zeros((He, We, 4), dtype=np.uint8)
        a = int(TINT_A)
        buf[m] = (a, a, a, a)
        img = QtGui.QImage(buf.data, We, He, 4 * We, QtGui.QImage.Format_RGBA8888_Premultiplied)
        return {"lid": lid, "img": img, "buf": buf}

    # ------------------------------------------------------------ circle an area (0.51.9)
    def uv_to_label(self, uv, rect=None):
        rect = rect or self.img_rect()
        if rect is None:
            return []
        d = self.ctl.data or {}
        out = []
        for u, v in uv:
            if d.get("ores") and d.get("map") and not d.get("cal_ok", True):
                W, H = d["res"]
                m = self.ctl._mapper()
                if m is None:
                    continue
                out.append(tuple(m(u * W - 0.5, v * H - 0.5)))
            else:
                out.append((rect[0] + u * rect[2], rect[1] + v * rect[3]))
        return out

    def shape_of_selected(self):
        """Area (circled) of the selected light, as long as it has not been
        changed by hand since: {"id", "stroke", "pts" (label)} or None."""
        try:
            import modo
            import studio_strokes as STK
            scene = modo.Scene()
            rig = next((it for it in scene.selected if SC.read_tag(it, SC.TAG_ROLE) == "rig"), None)
            if rig is None:
                return None
            key = (rig.id, id(self.ctl.data))
            if self._shape["key"] == key:
                return self._shape["val"]
            st = STK.strokes_of(rig)
            val = None
            if len(st) == 1 and st[0].get("poly") and len(st[0].get("pts") or ()) >= 3:
                # 0.51.11: even if the light was changed since (then faded) --
                # a dragged point fits the light to the area again
                val = {"id": rig.id, "stroke": st[0], "uv": [tuple(q) for q in st[0]["pts"]],
                       "stale": not STK.painted(scene, rig)}
            self._shape = {"key": key, "val": val}
            return val
        except Exception as e:
            SC.log("Area (shape): %s" % e)
            return None

    def _edit_pts(self, rect):
        sh = self.shape_of_selected()
        if sh is None:
            return None, None
        return sh, self.uv_to_label(sh["uv"], rect)

    def poly_press(self, x, y, mods):
        QtCore, QtGui, QtWidgets = _qt()
        ctl = self.ctl
        rect = self.img_rect()
        if rect is None:
            _flash("Area: no render view yet", 2.0)
            return True
        if not poly_cmd_ok():
            _flash("Area: restart Modo once to enable the new command", 4.0)
            return True
        self.mods = mods
        now = time.time()
        if self.poly is None:
            sh, pts = self._edit_pts(rect)
            if sh is not None and pts:
                # grab a point of the selected light's area -- or a new one on the line
                k = min(range(len(pts)), key=lambda i: math.hypot(pts[i][0] - x, pts[i][1] - y))
                if math.hypot(pts[k][0] - x, pts[k][1] - y) <= POLY_VERTEX_PX:
                    self.edit = {"id": sh["id"], "stroke": sh["stroke"], "pts": list(pts), "drag": k,
                                 "moved": False, "a": (x, y), "p0": pts[k], "stale": bool(sh.get("stale"))}
                    ctl.g = {"mode": "paint", "L": None, "idx": -1, "a": (x, y), "b": (x, y), "trail": [],
                             "mods": mods}
                    ctl._update()
                    return True
                best, bd = None, POLY_EDGE_PX
                for i in range(len(pts)):
                    a, b = pts[i], pts[(i + 1) % len(pts)]
                    q, d_ = _near_seg((x, y), a, b)
                    if d_ <= bd:
                        best, bd = (i + 1, q), d_
                if best is not None:
                    pts2 = list(pts)
                    pts2.insert(best[0], best[1])
                    self.edit = {"id": sh["id"], "stroke": sh["stroke"], "pts": pts2, "drag": best[0],
                                 "moved": True, "a": (x, y), "p0": best[1], "stale": bool(sh.get("stale"))}
                    ctl.g = {"mode": "paint", "L": None, "idx": -1, "a": (x, y), "b": (x, y), "trail": [],
                             "mods": mods}
                    ctl._update()
                    return True
            self.poly = [(x, y)]
            self.poly_down = True
            self.poly_last = (now, (x, y))
            ctl.g = {"mode": "paint", "L": None, "idx": -1, "a": (x, y), "b": (x, y), "trail": [], "mods": mods}
            ctl._update()
            return True
        t_, q_ = self.poly_last
        if len(self.poly) >= 3 and math.hypot(self.poly[0][0] - x, self.poly[0][1] - y) <= POLY_CLOSE_PX:
            return self.poly_close()
        if q_ is not None and now - t_ <= POLY_DBL_S and math.hypot(q_[0] - x, q_[1] - y) <= POLY_CLOSE_PX \
                and len(self.poly) >= 3:
            return self.poly_close()
        self.poly.append((x, y))
        self.poly_down = True
        self.poly_last = (now, (x, y))
        ctl._update()
        return True

    def poly_move(self, x, y):
        ctl = self.ctl
        if self.edit and self.edit.get("drag") is not None:
            e = self.edit
            p0, a = e["p0"], e["a"]
            e["pts"][e["drag"]] = (p0[0] + x - a[0], p0[1] + y - a[1])
            e["moved"] = e["moved"] or math.hypot(x - a[0], y - a[1]) >= 2.0
            if ctl.g is not None:
                ctl.g["b"] = (x, y)
            ctl._update()
            return True
        if self.poly is None:
            return False
        if self.poly_down:                                 # dragged: lasso
            q = self.poly[-1]
            if math.hypot(x - q[0], y - q[1]) >= POLY_LASSO_PX:
                self.poly.append((x, y))
        if ctl.g is not None:
            ctl.g["b"] = (x, y)
        self.hover_pos = (x, y)
        ctl._update()
        return True

    def poly_release(self, x, y):
        ctl = self.ctl
        if self.edit and self.edit.get("drag") is not None:
            e = self.edit
            self.poly_move(x, y)
            self.edit = None
            ctl.g = None
            if e["moved"]:
                if e.get("stale"):
                    _flash("The light was changed since – fitted to the area again", 2.0)
                self._send(e["pts"], replace=e["id"])
            ctl._update()
            return True
        if self.poly is None:
            return False
        self.poly_down = False
        if len(self.poly) >= 12 and math.hypot(self.poly[0][0] - x, self.poly[0][1] - y) <= 4 * POLY_CLOSE_PX:
            return self.poly_close()                       # lasso: dragged back to the start
        ctl._update()
        return True

    def poly_close(self):
        QtCore, QtGui, QtWidgets = _qt()
        pts = self.poly or []
        self.poly, self.poly_down = None, False
        self.ctl.g = None
        if len(pts) < 3:
            _flash("Area: at least three points", 1.5)
            self.ctl._update()
            return True
        alt = bool(self.mods & QtCore.Qt.AltModifier)
        self._send(pts, keep=alt)
        self.ctl._update()
        return True

    def _send(self, pts, keep=False, replace=None):
        QtCore, QtGui, QtWidgets = _qt()
        ctl = self.ctl
        uv = self.to_uv(pts)
        if len(uv) < 3:
            return
        cmd = self.command(uv, new=not keep and not replace, keep=keep) + " poly:true"
        if replace:
            cmd += " replace:true light:{%s}" % replace
        self._shape["key"] = None
        self.ghost_poly = {"pts": list(pts), "until": time.time() + GHOST_S}
        _STILL["fn"], _STILL["t"] = (lambda c=ctl: grab_small(c)), time.time()
        _flash("Area …" if not replace else "Area changed …", 1.0)
        QtCore.QTimer.singleShot(0, lambda: (_run(cmd), ctl.refresh()))

    def poly_draw(self, p, rect):
        QtCore, QtGui, QtWidgets = _qt()
        QP = QtCore.QPointF
        p.save()
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setBrush(QtCore.Qt.NoBrush)
        warm = QtGui.QColor(255, 236, 190, 235)

        def line(pts, closed, dash=False, col=warm):
            if len(pts) < 2:
                return
            poly = QtGui.QPolygonF([QP(*q) for q in pts])
            p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 120), 3.0))
            (p.drawPolygon if closed else p.drawPolyline)(poly)
            pen = QtGui.QPen(col, 1.4, QtCore.Qt.DashLine if dash else QtCore.Qt.SolidLine)
            p.setPen(pen)
            (p.drawPolygon if closed else p.drawPolyline)(poly)

        def dots(pts, big=None):
            p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 180), 1.2))
            for i, q in enumerate(pts):
                p.setBrush(QtGui.QColor(255, 250, 235) if i != big else QtGui.QColor(255, 200, 90))
                p.drawRect(QtCore.QRectF(q[0] - 3.5, q[1] - 3.5, 7, 7))
            p.setBrush(QtCore.Qt.NoBrush)
        if self.edit and self.edit.get("drag") is not None:
            line(self.edit["pts"], True)
            dots(self.edit["pts"], self.edit["drag"])
        elif self.poly is not None:
            pos = self.hover_pos or self.poly[-1]
            line(self.poly, False)
            if not self.poly_down:
                line([self.poly[-1], pos], False, dash=True)
            near = len(self.poly) >= 3 and math.hypot(self.poly[0][0] - pos[0], self.poly[0][1] - pos[1]) \
                <= POLY_CLOSE_PX
            if len(self.poly) >= 3:
                line([pos, self.poly[0]], False, dash=True, col=QtGui.QColor(255, 236, 190, 120))
            dots(self.poly, 0 if near else None)
        else:
            gp = getattr(self, "ghost_poly", None)
            if gp is not None and time.time() <= gp["until"]:
                line(gp["pts"], True, dash=True)
            sh, pts = self._edit_pts(rect)
            if sh is not None and pts:
                if sh.get("stale"):                        # 0.51.11: light changed since
                    p.setOpacity(0.5)
                line(pts, True, dash=True)
                dots(pts)
                p.setOpacity(1.0)
            pos = self.hover_pos
            if pos is not None:
                p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 140), 3.0))
                p.drawLine(QP(pos[0] - 6, pos[1]), QP(pos[0] + 6, pos[1]))
                p.drawLine(QP(pos[0], pos[1] - 6), QP(pos[0], pos[1] + 6))
                p.setPen(QtGui.QPen(warm, 1.2))
                p.drawLine(QP(pos[0] - 6, pos[1]), QP(pos[0] + 6, pos[1]))
                p.drawLine(QP(pos[0], pos[1] - 6), QP(pos[0], pos[1] + 6))
                short = {"auto": "A", "reflect": "R", "illuminate": "I"}.get(self.mode, "?")
                tag = "Area %s %+.1f" % (short, self.ev)
                p.setPen(QtGui.QColor(0, 0, 0, 160))
                p.drawText(QP(pos[0] + 9, pos[1] + 15), tag)
                p.setPen(warm)
                p.drawText(QP(pos[0] + 8, pos[1] + 14), tag)
        p.restore()

    # ------------------------------------------------------------ drawing
    def draw(self, p, mapper=None):
        QtCore, QtGui, QtWidgets = _qt()
        rect = self.img_rect()
        if rect is None:
            return
        if self.poly_on:
            return self.poly_draw(p, rect)
        QR = QtCore.QRectF
        if self.tint is not None and self.pts is None:
            p.save()
            p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, False)
            p.drawImage(QR(*rect), self.tint["img"])
            p.restore()
        lay = None
        if self.pts is not None and self.img is not None:
            lay = (self.img, self.origin)
        elif self.ghost is not None:
            if time.time() > self.ghost["until"]:
                self.ghost = None
            else:
                lay = (self.ghost["img"], self.ghost["origin"])
        if lay is not None:
            p.drawImage(QtCore.QPointF(lay[1][0], lay[1][1]), lay[0])
        pos = self.pts[-1] if self.pts else self.hover_pos
        if pos is None:
            return
        r = self.radius(rect)
        k = self.kind()
        col = {"light": QtGui.QColor(255, 236, 190, 230), "dark": QtGui.QColor(30, 30, 30, 230),
               "erase": QtGui.QColor(235, 90, 110, 230)}[k]
        p.save()
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setBrush(QtCore.Qt.NoBrush)
        p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 120), 3.0))
        p.drawEllipse(QtCore.QPointF(*pos), r, r)
        p.setPen(QtGui.QPen(col, 1.4))
        p.drawEllipse(QtCore.QPointF(*pos), r, r)
        ri = r * (1.0 - max(self.soft, 0.05))
        if ri > 1.5:
            pen = QtGui.QPen(col, 1.0, QtCore.Qt.DashLine)
            p.setPen(pen)
            p.drawEllipse(QtCore.QPointF(*pos), ri, ri)
        if self.erase:                                      # eraser: cross in the center
            p.setPen(QtGui.QPen(col, 1.4))
            d = min(5.0, 0.4 * r)
            p.drawLine(QtCore.QPointF(pos[0] - d, pos[1] - d), QtCore.QPointF(pos[0] + d, pos[1] + d))
            p.drawLine(QtCore.QPointF(pos[0] - d, pos[1] + d), QtCore.QPointF(pos[0] + d, pos[1] - d))
        if self.pts is None:
            short = {"auto": "A", "reflect": "R", "illuminate": "I"}.get(self.mode, "?")
            tag = "%s%s %+.1f" % ({"erase": "⌫ ", "dark": "− ", "light": ""}[k], short, self.ev)
            p.setPen(QtGui.QColor(0, 0, 0, 160))
            p.drawText(QtCore.QPointF(pos[0] + r + 5, pos[1] + 5), tag)
            p.setPen(col)
            p.drawText(QtCore.QPointF(pos[0] + r + 4, pos[1] + 4), tag)
        p.restore()
