#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_octpaint.py  --  paint light directly in the Octane render
#
# 0.20  Octane's render image is a Qt label (class "ImageLabel"). Unlike the
#       3D viewport, press, drag and release all arrive there in full
#       (LIVE 0.19: 148 move events in one stroke). Hit points come from
#       octane.rayCast (pixels in render resolution).
# 0.23  Toolbar, persistent stroke layer, handles:
#         Tools 1-8       Pointer, Place (0.44.1), Scrim, Key light, Spot, Flag, Cast shadow,
#                         Background (toolbar or number keys over the image)
#         Click/drag      places with the tool (Shift: always a new light,
#                         Alt: on the studio sphere)
#         Drag handle     move one end of a stroke
#         Drag stroke     move the whole stroke
#         Click stroke    select the light
#         Mouse wheel     intensity; Shift: size; Ctrl: softness; Alt: distance
# Left mouse button and wheel over strokes are swallowed, everything else goes to
# Octane. No server (no bless); single instance via qkCore.

import math
import sys
import time

import lx
import modo

import studio_config as SC

CLICK_PX = 5          # less travel = click
MARK_R = 5.0          # 0.44.3.9: light symbol (Select, Flag)
MARK_HIT_PX = 9
MARK_STACK_PX = 14    # symbols at the same spot stacked vertically
GRAD_AREA_MAX = 90          # 0.45.5: qkCore.place.GRAD_MAX_DEG (for the text)
STUDIO_ASK_TEXT = ("This gradient needs more width across%s than a softbox can cover "
                   "(at most %d°).")
STUDIO_ASK_INFO = ("Set up a studio and turn the gradient into an HDR light? HDR lights reach up "
                   "to 180°. The studio adds a large sphere around the scene (Remove Studio takes "
                   "it away again); undo goes back in two steps.")


def _needs_studio(text):
    """0.45.5: rejection/hint that a studio would fix (studio_ai.NEED_STUDIO)."""
    return "set up a studio" in str(text or "")


GRAD_HANDLE_PX = 7   # 0.44.3.2: grab the points of the open gradient (A, B, width)
GRAD_CROSS_DEG = 30.0  # 0.44.3.2: the second line must be at least this oblique
GRAD_TOUCH_PX = 10   # ... and cross the gradient line or touch it within this many px
GRAD_POINT_MIN_PX = 1.0  # 0.44.3.3: from this much travel a gradient point moves (else click)



def _crosses(a, b, p, q, min_deg=GRAD_CROSS_DEG, touch=GRAD_TOUCH_PX):
    """0.44.3.2: Does segment p..q cross (or touch within touch px) segment
    a..b, at least min_deg oblique to it?"""
    u = (b[0] - a[0], b[1] - a[1])
    w = (q[0] - p[0], q[1] - p[1])
    lu, lw = math.hypot(*u), math.hypot(*w)
    if lu < 1e-6 or lw < 1e-6:
        return False
    ang = math.degrees(math.acos(min(1.0, abs(u[0] * w[0] + u[1] * w[1]) / (lu * lw))))
    if ang < min_deg:
        return False

    def side(o, r, s):
        return (r[0] - o[0]) * (s[1] - o[1]) - (r[1] - o[1]) * (s[0] - o[0])
    d1, d2 = side(a, b, p), side(a, b, q)
    d3, d4 = side(p, q, a), side(p, q, b)
    if d1 * d2 < 0.0 and d3 * d4 < 0.0:
        return True
    return min(_seg_dist(p, a, b), _seg_dist(q, a, b)) <= touch
# 0.44.3: lights followed live while dragging (throttled, one undo step).
# 0.44.4.7 (Leonard: "it is somewhat jerky ... maybe it would be good if
# Octane only updated once the mouse is released"): off --
# while dragging the kit shows the preview (lines and handles, without changing
# the scene), Octane re-renders only after release (one undo step).
LIVE_FOLLOW = False
# 0.44.4.23 (Leonard: "the gradients in the viewport only update when you release
# the mouse -- when you change something in the light editor it is realtime. Can it
# be like that there too?"): lamps (gradients) follow live as in Light Studio (throttled,
# one undo step); moving and resizing the light still apply on release.
LAMP_LIVE = True
SIZE_WARP = True            # 0.51.5: side/corner handles -- outline stretched, sticks to the mouse
LINE_DRAG = True            # 0.51.9: drag size at the line itself, without handles
VIEW_SHAPE = True           # 0.52.0: wheel on the selected light shapes it (size/stretch/rotation/softness)
SHAPE_ACTS = ("size", "stretch", "rotation", "softness")
SPOT_ROLES = ("C",)        # 0.55.0: of the spot only the cross (centre) remains as handle in the image   # 0.54.1: these wheel actions run via shape_wheel
SHAPE_REST_MS = 500         # ... Octane renders once the wheel rests this long
GLOW_OPACITY = 0.55         # 0.52.0: filled reflection in the preview
GLOW_RGB = (255, 248, 232)
EDGE_MOUSE = True           # 0.51.12: the edge then goes exactly to the reflection under the mouse (true preview)
LINE_PX = 7.0               # ... this close to the line it grabs
LABELS = ("selected", "all", "off")
LABELS_DEFAULT = "selected"
LABEL_NAMES = {"selected": "Selected Light", "all": "All Lights", "off": "Off"}
TICK_MS = 400
# 0.50.0 (Review 0.49, A1): the drag preview waited a fixed 60 ms after every
# mouse move and then computed (~10 frames per second). Now it computes again
# right after the previous state was drawn; FX_LIVE_MS only leaves the
# event loop some air (mouse, painting).
FX_LIVE_MS = 4
FX_PAINT_WAIT = 3           # wait this often for the previous state to be painted, then compute anyway
# 0.50.0 (A2): the dragged handle stays at the mouse as long as the computation
# sees it at most this far off (grid, delay); further away it shows the
# computation (size limit, beside the product).
HANDLE_SNAP_PX = 14.0
# 0.50.0 (A4): only search for the label if there is none -- and then at most this often
LABEL_SEARCH_S = 2.0
LABEL_RECHECK_S = 60.0      # check anyway this often (second, larger Octane view; 0.50.2: 60 instead of 15 s)
# 0.50.0 (A6): one log line per stroke (mouse, preview frames, compute and paint time)
PERF_UV = "qkLight.dragTiming"
PERF_MIN_S = 0.25
# 0.44.3.11 Sketch (Leonard: "draw lights into the viewport without Octane
# having to reload ... when Octane is paused"): the selected lights live from
# the image buffer (normals, position) over the still image
SKETCH_MS = 70              # check this often whether a selected light has changed
OCT_PAUSED = (3,)           # octane.getRenderStatus: 3 = paused (per help; live 2 = running, 4 = done)
SKETCH_GRACE_S = 1.5        # after octane.pause wait this long for "paused"
HANDLE_PX = 12        # 0.39.1: slightly larger grab area (was 9)
RING_PX = 11          # 0.44.2: ring of the compact display (radius)
STROKE_PX = 7

# 0.35.4: Pointer first (and default) -- only select and drag handles, a
# click into empty space creates no light; Esc drops any tool
# 0.44.1: Place (Reflect / Illuminate / Edge / Shadow) in second position
# 0.51.0 Paint light (plan Paint 6): Paint in ninth position (key 9)
# 0.53.0 (gesture table "one tool", Leonard 16.11.): 5 tools. Light combines
# Select, Place, Illuminate, Spot and Shadow (internally the old ones still run, see
# LIGHT_FAMILY); Scrim merges into Area (Shift+rectangle).
TOOLBAR = ("light", "area", "paint", "flag", "hg")
LEGACY_BRUSHES = ("zeiger", "place", "scrim", "licht", "spot", "wurf")
ALL_BRUSHES = TOOLBAR + LEGACY_BRUSHES
LIGHT_FAMILY = ("zeiger", "place", "spot", "wurf", "licht")
LIGHT_TOOL = True           # 0.53.0: click on the product in the Light tool places/creates
LIGHT_METHODS = {"reflect": ("R", "Reflect"), "illuminate": ("I", "Illuminate"), "pool": ("P", "Pool"),
                 "edge": ("K", "Edge"), "shadow": ("W", "Shadow")}
PV_TOOLS = ("paint", "area")   # 0.51.9: painting and circling an area share the paint view
PLACE_METHODS = {"reflect": ("R", "Reflect"), "illuminate": ("I", "Illuminate"),
                 "edge": ("E", "Edge"), "shadow": ("W", "Shadow")}
PLACE_TIPS = {"reflect": "The light shows in the reflection at the point",
              "illuminate": "The light stands straight above the point",
              "edge": "Edge light from behind, grazing the point",
              "shadow": "The product's shadow falls on the point"}
def _brush_ui():
    """0.44.3: symbol, name, hint per tool from the gesture table
    (qkCore.gestures) -- tooltip, message and "?" read the same texts."""
    from qkCore import gestures as G
    return {k: (v[1], v[2], G.tool_tip(k)) for k, v in G.RENDER_TOOLS.items()}


BRUSH_UI = _brush_ui()


_FTOK = [0]


def _freeze(what, token=None):
    """SC.freeze_begin/_end/_clear -- silent if studio_config lacks them
    (tests with a mock of studio_config)."""
    fn = getattr(SC, "freeze_" + what, None)
    if fn is None:
        return
    try:
        fn(token) if what == "begin" else fn()
    except Exception:
        pass


def _mods_int(mods):
    """Qt modifiers as a number (PySide6 before and after 6.4)."""
    v = getattr(mods, "value", None)
    try:
        return int(v if v is not None else mods)
    except Exception:
        return hash(str(mods))


LINE_THIN_PX = 1.5          # 0.50.0: line points closer than this (view) are dropped when drawing
LINE_CACHE_MIN = 200        # fewer points: draw directly (not worth an image)
LINE_CACHE_PAD = 6.0        # margin around the lines (stroke width, antialiasing)
LINE_CACHE_MAX_PX = 12000000   # larger rectangle (device pixels): draw directly
LINE_CACHE_LIGHTS = 4       # this many lights keep their line image


def thin_line(ln, d=None):
    """0.50.0: drop points closer than d pixels to the last kept one
    (first and last stay). The outline from the image buffer has points
    ~0.5 px apart after smoothing; an antialiased stroke costs per
    point. Measured (2800 points, 2 strokes):
    25 ms -> 9 ms (1x) or 25 -> 13 ms (2x), visually identical."""
    d = LINE_THIN_PX if d is None else d
    if len(ln) < 4 or d <= 0.0:
        return ln
    d2 = d * d
    out = [ln[0]]
    lx_, ly_ = ln[0][0], ln[0][1]
    for q in ln[1:-1]:
        dx, dy = q[0] - lx_, q[1] - ly_
        if dx * dx + dy * dy >= d2:
            out.append(q)
            lx_, ly_ = q[0], q[1]
    out.append(ln[-1])
    return out


def thin_lines(lines, d=None):
    return [thin_line(ln, d) for ln in lines]


def line_box(parts, pad=0.0):
    """(x, y, w, h) around all points of the lines, or None without points."""
    xs = [q[0] for part in parts for ln in part for q in ln]
    if not xs:
        return None
    ys = [q[1] for part in parts for ln in part for q in ln]
    x0, y0 = min(xs) - pad, min(ys) - pad
    return x0, y0, max(xs) + pad - x0, max(ys) + pad - y0


def snap_handle(shown, target, snap=None):
    """0.50.0 (A2): where the dragged handle is drawn -- at the mouse
    (target), as long as the computation (shown) sees it at most `snap` pixels
    off; otherwise where the computation has it (limit reached, beside the
    product)."""
    if target is None:
        return shown
    snap = HANDLE_SNAP_PX if snap is None else snap
    if math.hypot(shown[0] - target[0], shown[1] - target[1]) <= snap:
        return (float(target[0]), float(target[1]))
    return shown


def _alive(w):
    """Is the Qt object behind the Python wrapper still alive?"""
    try:
        import shiboken6
        return bool(shiboken6.isValid(w))
    except Exception:
        return True


def _usable(w):
    """0.50.1: is the widget alive AND can it be addressed? (isValid alone
    is not enough: live the kit held an Octane label whose calls failed
    with "already deleted")."""
    if w is None or not _alive(w):
        return False
    try:
        return bool(w.isVisible())
    except Exception:
        return False


def _visible(w):
    try:
        return bool(w.isVisible())
    except Exception:
        return False


_PERF = {"on": True}


def perf_option():
    """0.50.0 (A6): Log Drag Timing on? User value qkLight.dragTiming (0.50:
    on by default, so the first real numbers come from the Mac)."""
    try:
        if int(lx.eval("query scriptsysservice userValue.isDefined ? {%s}" % PERF_UV)):
            return bool(int(lx.eval("user.value %s ?" % PERF_UV)))
    except Exception:
        pass
    return bool(_PERF["on"])


def set_perf_option(on):
    _PERF["on"] = bool(on)
    try:
        if int(lx.eval("query scriptsysservice userValue.isDefined ? {%s}" % PERF_UV)):
            lx.eval("user.value %s %d" % (PERF_UV, 1 if on else 0))
    except Exception as e:
        SC.log("Drag timing option: %s" % e)
    return bool(on)


def perf_row(mode, idx, dur, mouse, calc, paint, how="release"):
    """Metrics of a stroke (A6) -- without Qt, for log and tests."""
    ms = lambda v: 1000.0 * v
    return {"mode": str(mode), "idx": str(idx), "how": how, "s": float(dur), "mouse": int(mouse),
            "previews": len(calc), "paints": len(paint),
            "calc_avg": ms(sum(calc) / len(calc)) if calc else 0.0,
            "calc_max": ms(max(calc)) if calc else 0.0,
            "paint_avg": ms(sum(paint) / len(paint)) if paint else 0.0,
            "paint_max": ms(max(paint)) if paint else 0.0,
            "fps": (len(calc) / dur) if (calc and dur > 0) else 0.0}


def perf_text(r):
    return ("Drag timing %s %s: %.1f s · %d mouse · %d previews (%.0f/s, %.0f ms avg, %.0f max) · "
            "%d paints (%.1f ms avg, %.0f max)%s"
            % (r["mode"], r["idx"], r["s"], r["mouse"], r["previews"], r["fps"], r["calc_avg"], r["calc_max"],
               r["paints"], r["paint_avg"], r["paint_max"], "" if r["how"] == "release" else " · " + r["how"]))


def perf_log():
    """The last strokes (list of perf_row) -- for reading back via the bridge."""
    import qkCore
    c = getattr(qkCore, "_qkl_octpaint", None)
    return list(getattr(c, "perf_log", []) or []) if c is not None else []


def _on_quit():
    """0.50.0 (A5): Modo is quitting -- tear down timers, filters and windows of
    the render image tool (registered in qkLight_lx.shutdown)."""
    try:
        import qkCore
        c = getattr(qkCore, "_qkl_octpaint", None)
        if c is not None:
            c.shutdown()
    except Exception:
        pass


def _hook_quit():
    try:
        from qkLight_lx import shutdown as SD
        SD.register("octpaint", _on_quit)
        SD.hook()
    except Exception:
        pass


def _render_res(scene):
    r = scene.renderItem
    return int(r.channel("resX").get()), int(r.channel("resY").get())


# 0.37: these commands need the product geometry under the pixel. While it
# is still loading (large models: from the Octane render), the last of them
# is remembered and run as soon as it is there -- instead of an error message.
NEEDS_GEO = ("studio.octaneScrim", "studio.place", "studio.aimHere",
             "studio.octaneBrush", "studio.octaneShadow", "studio.octaneFx",
             "studio.octaneOval", "studio.octaneEdit", "studio.paint")
_PENDING = {"cmd": None, "t": 0.0, "paint": []}   # 0.51.1: strokes wait in order
PENDING_MAX_S = 20.0


def _needs_geo(cmd):
    c = cmd.lstrip("!")
    return c.startswith(NEEDS_GEO) or (c.startswith("studio.octaneSpotOp") and " op:add " in c + " ")


def _geo_ready():
    try:
        import studio_markerlib as ML
        return ML.geometry_ready(modo.Scene())
    except Exception:
        return True


def _run(cmd):
    if _needs_geo(cmd) and not _geo_ready():
        if cmd.startswith("studio.paint "):
            # 0.51.1: every stroke counts -- don't overwrite with the next
            _PENDING["paint"].append((cmd, time.time()))
        else:
            _PENDING.update(cmd=cmd, t=time.time())
        flash("Reading geometry – runs in a moment …", 4.0)
        return
    try:
        lx.eval(cmd)
    except Exception as e:
        SC.log("Paint in Render: %s -> %s" % (cmd, e))


def run_pending():
    """From the timer: run the remembered command once the geometry is there."""
    if _PENDING.get("paint"):
        q = _PENDING["paint"]
        if time.time() - q[0][1] > PENDING_MAX_S:
            del q[:]
            flash("Geometry did not arrive in time – please paint again.", 4.0)
            return False
        if not _geo_ready():
            return False
        todo = list(q)
        del q[:]
        for cmd, _t in todo:
            try:
                lx.eval(cmd)
            except Exception as e:
                SC.log("Paint in Render: %s -> %s" % (cmd, e))
        return True
    cmd = _PENDING.get("cmd")
    if not cmd:
        return False
    if time.time() - _PENDING["t"] > PENDING_MAX_S:
        _PENDING["cmd"] = None
        flash("Geometry did not arrive in time – please try again.", 4.0)
        return False
    if not _geo_ready():
        return False
    _PENDING["cmd"] = None
    try:
        lx.eval(cmd)
    except Exception as e:
        SC.log("Paint in Render: %s -> %s" % (cmd, e))
    return True


GAIN_EV = (-4.0, 2.0)      # 0.39.5: lamp intensity slider in stops (-4 .. +2 EV)
GAIN_H = 64.0              # height of the slider in pixels


def gain_to_t(g):
    """Lamp intensity (factor) -> 0..1 on the slider (0 = off)."""
    if g <= 2.0 ** (GAIN_EV[0] - 0.25):
        return 0.0
    ev = max(GAIN_EV[0], min(GAIN_EV[1], math.log(g, 2.0)))
    return 0.04 + 0.96 * (ev - GAIN_EV[0]) / (GAIN_EV[1] - GAIN_EV[0])


def t_to_gain(t):
    if t < 0.02:
        return 0.0
    t = max(0.04, min(1.0, t))
    return 2.0 ** (GAIN_EV[0] + (t - 0.04) / 0.96 * (GAIN_EV[1] - GAIN_EV[0]))


def gain_label(g):
    if g <= 0.0:
        return "off"
    return "%d %%  (%+.1f EV)" % (int(round(100 * g)), math.log(g, 2.0))


def lamp_bar(Lp):
    """(x, y_bottom, y_top) of the intensity slider beside the lamp (label pixels)."""
    c = Lp["lc"]
    r = max([q[0] - c[0] for q in Lp.get("lring") or [c]] + [8.0])
    x = c[0] + min(r, 90.0) + 14.0
    return x, c[1] + 0.5 * GAIN_H, c[1] - 0.5 * GAIN_H


def _seg_dist(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    l2 = dx * dx + dy * dy
    u = 0.0 if l2 < 1e-9 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / l2))
    return math.hypot(p[0] - a[0] - u * dx, p[1] - a[1] - u * dy)


def _seg_near(p, a, b):
    """0.51.9: nearest point on segment a-b and its distance to p."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    l2 = dx * dx + dy * dy
    u = 0.0 if l2 < 1e-9 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / l2))
    q = (a[0] + u * dx, a[1] + u * dy)
    return q, math.hypot(p[0] - q[0], p[1] - q[1])


# ---------------------------------------------------------------- direction ball (0.24)
AIMABLE = ("licht", "spot")
BALL_R = 24.0
RING = 1.6            # outer ring (from behind) up to RING * BALL_R


def disc_to_dir(dx, dy, R=BALL_R):
    """Ball coordinates (pixels from centre, y down) -> direction in
    camera coordinates. Disc = front (orthographic hemisphere), ring =
    back (edge 90 degrees -> outside 180 degrees, i.e. exactly backlight)."""
    x, y = dx / R, -dy / R
    r = math.hypot(x, y)
    if r <= 1.0:
        return (x, y, math.sqrt(max(0.0, 1.0 - r * r)))
    th = math.radians(90.0 + min(1.0, (r - 1.0) / (RING - 1.0)) * 89.0)
    return (math.sin(th) * x / r, math.sin(th) * y / r, math.cos(th))


def dir_to_disc(d, R=BALL_R):
    x, y, z = d
    L = math.sqrt(x * x + y * y + z * z) or 1.0
    x, y, z = x / L, y / L, z / L
    if z >= 0.0:
        return (x * R, -y * R)
    th = math.degrees(math.acos(max(-1.0, min(1.0, z))))
    r = 1.0 + (th - 90.0) / 89.0 * (RING - 1.0)
    q = math.hypot(x, y) or 1.0
    return (x / q * r * R, -y / q * r * R)


class _Paint(object):
    def __init__(self):
        self.active = False
        self.label = None
        self.host = None          # 0.35.1: surface around the image (overlay sits on it)
        self.overlay = None
        self.toolbar = None
        self.ramp = None          # 0.44.4.7: profile ramp (own tool window)
        self.timer = None
        self.filt = None
        self.keyfilt = None
        self.brush = "zeiger"
        self.place_method = "reflect"     # 0.44.1
        self.light_method = "reflect"     # 0.53.0: method of the Light tool (R/I/P/K/W)
        self.tool_back = None             # 0.53.0: tool after this stroke (Light/Area)
        self.studio = False
        self.show = True
        self.show_lights = False         # 0.35.13: via ⊘ menu
        self.full_outline = False        # 0.44.2: always show the selected light's outline (⊘ menu)
        # 0.51.9 (Leonard: "would it also be possible to hide the text or
        # show it only for the selected light?"): names and info line -- "all",
        # "selected" (default) or "off"; key N cycles, ⊘ menu
        self.labels = LABELS_DEFAULT
        # 0.44.4.8 (Leonard: "I find the handles and symbols very confusing ...
        # maybe also with the edit mode where you place the lights on the
        # scrim"): normally only outline + edges, the lamps in lamp mode (E)
        self.lamp_mode = False
        self.lamp_focus = None           # {"id", "index"}: active lamp (ramp, L)
        self.show_ball = True             # 0.32.6: direction ball on/off
        self.scrim_depth = False          # 0.39.3: reflection over details in scrim mode
        self.flag_next = False            # 0.40.1: next click into the scrim = flag
        self.show_legend = False          # 0.44.3: "?" -- legend of all gestures
        self.effect_mode = "aus"          # 0.28: aus (off) | glanz (gloss) | licht (light)
        self.effect = None
        self.sketch = False               # 0.44.3.11: sketch on
        self.sketch_by = None             # "button" | "octane" | "drag"
        self.sketch_auto = True           # sketch as soon as Octane pauses
        self.sketch_drag = False          # pause Octane during a stroke (sketch)
        self.sketch_refs = {}             # reference per light (state at start)
        self.sketch_key = None
        self.sketch_t0 = 0.0
        self.sketch_seen = False          # Octane has reported "paused" since start
        self.sketch_timer = None
        self.pass_cap = None              # 0.44.3.15: light passes on pause (exact sketch)
        self.pass_note = None             # ... or why not
        self.data = None          # overlay_data (pixels)
        self.g = None             # current gesture
        self.info_boxes = {}      # 0.44.3.4: boxes of the info field (overlay)
        self.mark_boxes = {}      # 0.44.3.9: names of the light symbols (overlay)
        self.card_boxes = {}      # 0.44.3.9: softness per flag (overlay)
        self.flag_poly = None     # 0.44.3.6: open flag polygon {"rid", "pts": [kit pixels]}
        self.flag_hover = None
        self.hover_info = None
        self.hover_card_soft = None  # 0.44.3.9
        self.ghost = None         # 0.35.1: last preview until the new display
        self.flash_text = ""
        self.flash_until = 0.0
        self.wheel_acc = {}
        self.wheel_pending = False
        self.shape = None         # 0.52.0: shape via wheel (values, preview) until Octane renders
        self.pv = None            # 0.51.0: brush "Paint" (studio_paintview.PaintView)
        try:
            import studio_paintview as PV
            self.pv = PV.PaintView(self)
        except Exception as e:
            SC.log("Paint brush: %s" % e)

    # ------------------------------------------------------------ Qt
    def _qt(self):
        from PySide6 import QtCore, QtGui, QtWidgets
        return QtCore, QtGui, QtWidgets

    def _find_label(self):
        """Octane's render image (Qt class "ImageLabel"), the largest visible one.

        0.50.0 (Review 0.49, A5): up to 0.49 this ran every 400 ms over
        QApplication.allWidgets() -- every Modo widget got a Python wrapper
        (the MoonRay kit found exactly that as the cause of crashes on
        quit). Now: keep the known label as long as it is alive and visible;
        otherwise search at most every LABEL_SEARCH_S, and only among the
        QLabels of the top-level windows."""
        now = time.time()
        cur = self.label
        if cur is not None:
            # 0.50.1: keep it only while it is usable AND the kit is really
            # attached to it. Live: Octane rebuilds its image on start; the
            # kit clung to the old widget (attach half done, no
            # toolbar), "already deleted" for over a hundred ticks.
            if _usable(cur) and self.attached_ok():
                if now - self.__dict__.get("_lbl_t", 0.0) < LABEL_RECHECK_S:
                    return cur
            else:
                self.__dict__["_lbl_t"] = 0.0             # gone: search again right away
        elif now - self.__dict__.get("_lbl_t", 0.0) < LABEL_SEARCH_S:
            return None
        self.__dict__["_lbl_t"] = now
        return self._search_label()

    def _search_label(self):
        QtCore, QtGui, QtWidgets = self._qt()
        app = QtWidgets.QApplication.instance()
        if app is None:
            return None
        best = best_top = None
        try:
            tops = app.topLevelWidgets()
        except Exception:
            return None
        for top in tops:
            try:
                if not top.isVisible():
                    continue
                # 0.50.2: search for QWidget, not QLabel. LIVE (PySide6 6.3.1):
                # findChildren(QLabel) gave a Python object for Octane's ImageLabel
                # that reported "already deleted" on the very first call -- the image
                # was alive, the kit never attached (no toolbar). Via QWidget (and
                # allWidgets) a valid one arrives.
                widgets = top.findChildren(QtWidgets.QWidget)
            except Exception:
                continue
            for w in widgets:
                try:
                    if w.metaObject().className() != "ImageLabel" or not _usable(w):
                        continue
                    w.parentWidget()                     # this must work too (_attach)
                    if w.isVisible():
                        if best is None or w.width() * w.height() > best.width() * best.height():
                            best, best_top = w, top
                except Exception:
                    continue
        if best is not None:
            # 0.50.3: hold on to the window object in which the image was found.
            # LIVE (PySide6 6.3.1): findChildren() binds the found objects to the
            # window's Python object; if that is released at the end of the search, the
            # image counts as deleted at once ("already deleted", isValid False) although
            # it is alive -- 0.50.0 to 0.50.2 therefore never attached (no toolbar). With
            # the window held it stays valid (checked live over two calls).
            # Only the next successful search replaces it; _detach leaves it,
            # because _tick attaches the just-found image after detaching.
            self._lbl_top = best_top
        return best

    def ev_key(self, sign):
        """0.52.0: + / - = intensity of the selected lights, 1/3 stop per press
        (the wheel shapes since 0.52.0). Several presses together are one command."""
        QtCore, QtGui, QtWidgets = self._qt()
        scene = modo.Scene()
        rigs = [it for it in scene.selected if SC.read_tag(it, SC.TAG_ROLE) == "rig"]
        if not rigs:
            flash("Select a light first (+ / − = intensity).", 2.5)
            return True
        for r in rigs:
            key = (r.id, "ev")
            self.wheel_acc[key] = self.wheel_acc.get(key, 0.0) + float(sign)
        if not self.wheel_pending:
            self.wheel_pending = True
            QtCore.QTimer.singleShot(150, self._flush_wheel)
        k = self.wheel_acc[(rigs[0].id, "ev")]
        flash("%s: intensity %+.1f EV" % (", ".join(r.name for r in rigs), k / 3.0), 1.2)
        return True

    def solo_mute_key(self, solo):
        """0.42.1: key S = Solo (S again = previous state), M = Mute
        for the selected lights. True if the key was consumed."""
        scene = modo.Scene()
        rigs = [it for it in scene.selected if SC.read_tag(it, SC.TAG_ROLE) == "rig"]
        mem = SC.solo_key_state(scene)
        if not rigs and not (solo and mem is not None):
            flash("Select a light first (S = Solo, M = Mute).", 2.5)
            return True
        try:
            if solo:
                lx.eval("studio.soloKey")
                back = SC.solo_key_state(scene) is None
                flash("Solo off – previous state restored" if back else
                      "Solo: %s  (S again = restore)" % ", ".join(r.name for r in rigs), 2.5)
            else:
                lx.eval("studio.mute")
                on = bool(SC.get_chan_soft(rigs[0], "slMute", 0))
                flash("Mute %s: %s" % ("on" if on else "off", ", ".join(r.name for r in rigs)), 2.5)
        except Exception as e:
            SC.log("Solo/Mute key: %s" % e)
        self.refresh()
        return True

    def set_active(self, on):
        self.active = bool(on)
        try:
            import studio_octgeo as OG
            if self.active:
                OG.restore_leftover()                    # 0.42.0: remains of an aborted run
            elif OG.busy():
                OG.reset()                               # 0.42.0: reset a running switch
        except Exception as e:
            SC.log("Restoring Octane passes: %s" % e)
        if self.active:
            try:                                         # 0.45.0: restore leftovers, Octane self-test
                import studio_rendersafe as RS
                RS.check(modo.Scene(), why="render view")
                txt = RS.octane_check_once(modo.Scene())
                if txt:
                    flash(txt, 8.0)
            except Exception as e:
                SC.log("Octane check: %s" % e)
            self._ensure_timer()
            self._keys_on(True)
            self.__dict__["_lbl_t"] = 0.0                # search right away
            self._attach()
            self.refresh()
            if self.label is None:
                SC.log("Paint in Render: Octane viewport not found -- "
                       "please open it and render, the kit then attaches.")
        else:
            if self.sketch:                              # 0.44.3.11: tear down the sketch too
                self.stop_sketch()
            try:                                         # 0.44.3.15: restore light passes and IDs
                import studio_lightpass as LPS
                LPS.restore(modo.Scene())
            except Exception as e:
                SC.log("Exact sketch (restore): %s" % e)
            self._detach()
            self._keys_on(False)                         # 0.50.0
        return self.active

    def _ensure_timer(self):
        if self.timer is not None:
            return
        QtCore, QtGui, QtWidgets = self._qt()
        self.timer = QtCore.QTimer()
        self.timer.setInterval(TICK_MS)
        self.timer.timeout.connect(self._tick)
        self.timer.start()
        self._keys_on(True)
        _hook_quit()

    def _keys_on(self, on):
        """0.50.0 (A5): the key filter hangs on the whole application (every
        Qt event of Modo passes through it) -- now only while paint mode
        is on. Up to 0.49 it stayed forever after the first switch-on."""
        QtCore, QtGui, QtWidgets = self._qt()
        app = QtWidgets.QApplication.instance()
        if app is None:
            return
        if on and not self.__dict__.get("_keys_installed"):
            if self.keyfilt is None:
                self.keyfilt = _make_keyfilter(self)
            app.installEventFilter(self.keyfilt)
            self._keys_installed = True
        elif not on and self.__dict__.get("_keys_installed"):
            try:
                app.removeEventFilter(self.keyfilt)
            except Exception:
                pass
            self._keys_installed = False

    def shutdown(self):
        """0.50.0 (A5): on Modo quit tear down everything that could outlive
        Python -- timers, filters, windows."""
        self.active = False
        for name in ("timer", "fx_timer", "sketch_timer", "_htimer", "_mtimer"):
            t = self.__dict__.get(name)
            if t is not None:
                try:
                    t.stop()
                except Exception:
                    pass
                self.__dict__[name] = None
        try:
            self._keys_on(False)
        except Exception:
            pass
        try:
            self._detach()
        except Exception:
            pass

    def _tick(self):
        if not self.active:
            return
        if getattr(self, "_htimer", None) is None:
            self._hover_on(True)                         # 0.39.1: hover in all tools
        try:
            lbl = self._find_label()
            if lbl is not self.label or (lbl is not None and not self.attached_ok()):
                self._detach()                           # 0.50.1: re-attach even when half attached
                if lbl is not None:
                    self._attach(lbl)
            if self.label is not None:
                self._layout()
                self._sketch_follow()                    # 0.44.3.11
                if self.g is None:
                    if self._tick_due():                 # 0.45.4: only on change
                        self.refresh()
                    self._effect_tick()
                    self._ramp_tick()                    # 0.44.4.7
                self._geo_status()
            if self.g is None:
                import studio_octgeo as OG
                OG.restore_leftover()                    # 0.42.0: leftovers in the tick (file only on scene change)
                self._pass_tick(OG)
            self.__dict__["_tick_err"] = None
        except Exception as e:
            # 0.50.1: a dead Octane widget -> detach and search again right away;
            # log the same message only once per sequence (live: over a hundred lines)
            msg = str(e)
            if "already deleted" in msg:
                try:
                    self._detach()
                except Exception:
                    pass
                self.__dict__["_lbl_t"] = 0.0
            if msg != self.__dict__.get("_tick_err"):
                self._tick_err = msg
                SC.log("Paint in Render: %s" % msg)

    def attached_ok(self):
        """0.50.1: is the kit fully attached to the render image (surface and
        overlay present and alive)?"""
        return (self.label is not None and self.host is not None and self.overlay is not None
                and _alive(self.host) and _alive(self.overlay))

    TICK_FALLBACK_S = 1.0

    def _tick_due(self):
        """0.45.4: Re-read the overlay only when Modo reported a change
        or the image position, image buffer or geometry step have
        changed -- at the latest every TICK_FALLBACK_S. Without a listener
        (qkLight_lx.events) every time, as before."""
        g = self.__dict__.get("_gate")
        if g is None:
            from qkLight_lx import events as EV
            EV.install()
            g = self._gate = EV.gate(self.TICK_FALLBACK_S)
        if self.ghost is not None:
            return True
        try:
            import studio_markerlib as ML
            import studio_octgeo as OG
            GB = ML._GB
            extra = (self._pix_rect(), getattr(GB, "key", None), getattr(GB, "ver", 0),
                     getattr(GB, "exr", None) is not None, OG.busy(), bool(self.sketch))
        except Exception:
            return True
        return g.due(extra)

    def _pass_tick(self, OG):
        """0.44.3.15: turn on light passes for the exact sketch while
        Octane renders (paused it would restart); option off -> restore."""
        import studio_lightpass as LPS
        scene = modo.Scene()
        mot = sys.modules.get("studio_motives")              # 0.44.4: Render All Motives running
        if not LPS.option() or (mot is not None and mot.busy()):
            if LPS.saved(scene):
                LPS.restore(scene)
            return
        if self.sketch or self.label is None or OG.busy():
            return
        if self.octane_status() not in (1, 2, 4):
            return
        try:
            LPS.ensure(scene)
        except Exception as e:
            SC.log("Exact sketch: %s" % e)

    def _geo_status(self):
        """0.40.1: geometry status in the toolbar (ready / being read / missing)."""
        tb = self.toolbar
        if tb is None or not hasattr(tb, "geo"):
            return
        try:
            import studio_markerlib as ML
            import studio_octgeo as OG
            if OG.busy():
                st = ("◌", "#e0b050", "Reading geometry from Octane …")
            elif ML.geometry_ready(modo.Scene()):
                st = ("●", "#7fc77f", "Geometry ready – clicks are evaluated immediately")
            else:
                st = ("○", "#c87a6a", "Geometry missing or outdated (camera/resolution changed) – "
                                      "it is read on the next click")
        except Exception:
            return
        if getattr(tb, "_geo_st", None) != st:
            tb._geo_st = st
            tb.geo.setText(st[0])
            tb.geo.setStyleSheet("color: %s; font-size: 13px; padding: 0 3px;" % st[1])
            tb.geo.setToolTip(st[2])

    def _fast(self, on):
        """While the G-buffer grows, compute more often (and shorter)."""
        QtCore, QtGui, QtWidgets = self._qt()
        if on and getattr(self, "fx_timer", None) is None:
            self.fx_timer = QtCore.QTimer()
            self.fx_timer.setInterval(130)
            self.fx_timer.timeout.connect(self._effect_tick)
            self.fx_timer.start()
        elif not on and getattr(self, "fx_timer", None) is not None:
            self.fx_timer.stop()
            self.fx_timer = None

    def _effect_tick(self):
        if self.active and self.label is not None:
            # 0.32: always fill the image buffer (operating the effect needs it)
            try:
                import studio_markerlib as ML
                scene = modo.Scene()
                if self.sketch and ML._MESH.get("big") and not ML.geometry_ready(scene):
                    # 0.44.3.11: geometry of large models comes from the Octane render --
                    # don't switch while Octane is paused (the sketch reports it)
                    return
                _p, changed = ML.gbuffer_step(scene, 0.05)
                busy = not ML.gbuffer_ready()
                waiting = bool(_PENDING.get("cmd") or _PENDING.get("paint"))
                self._fast(busy or waiting)
                if waiting and run_pending():
                    self.refresh()
                try:
                    import studio_octgeo as OG          # 0.36: keep the animation spinning
                    if OG.busy() or getattr(self, "_og_was", False):
                        self._og_was = OG.busy()
                        self._update()
                except Exception:
                    pass
                if changed and not busy:
                    self.refresh()
            except Exception as e:
                SC.log("Image buffer: %s" % e)
        else:
            self._fast(False)
        if self.sketch:                                  # 0.44.3.11: _sketch_tick draws
            return
        if self.effect_mode not in ("glanz", "licht"):
            if self.effect is not None:
                self.effect = None
                self._update()
            return
        try:
            import studio_markerlib as ML
            scene = modo.Scene()
            self.effect = ML.effect_rgba(scene, self.effect_mode)
        except Exception as e:
            self.effect = None
            SC.log("Light effect: %s" % e)
        self._update()

    # ------------------------------------------------------------ sketch (0.44.3.11)
    @staticmethod
    def octane_status():
        """octane.getRenderStatus (0 stopped, 1/2 running, 3 paused, 4 done) or None."""
        try:
            import studio_octgeo as OG
            return OG._query_int("octane.getRenderStatus")[0]
        except Exception:
            return None

    STATUS_TTL = 0.3

    def _octane_stopped(self):
        """0.45.6 (Leonard: "the controls are sometimes shown although
        Octane is off"): Octane stopped (status 0) -> the image shows Octane's
        start symbol (live: 120 x 120 px), not the rendering; the kit put
        its handles on it and caught the clicks. Query the status at most every
        STATUS_TTL s (_pix_rect runs on every mouse move).
        Unknown status (None) does not count as stopped."""
        now = time.time()
        c = self.__dict__.get("_st_cache")
        if c is None or now - c[0] > self.STATUS_TTL:
            st = self.octane_status()
            was = c[2] if c else False
            stopped = st == 0
            c = self._st_cache = (now, st, stopped)
            if stopped and not was and self.active:
                flash("Octane is stopped – the kit's controls come back when it renders.", 3.0)
        return c[2]

    def octane_paused(self):
        return self.octane_status() in OCT_PAUSED

    def start_sketch(self, by="button"):
        QtCore, QtGui, QtWidgets = self._qt()
        self.sketch, self.sketch_by = True, by
        self.sketch_refs, self.sketch_key = {}, None
        self.sketch_t0, self.sketch_seen = time.time(), self.octane_paused()
        if self.sketch_timer is None:
            self.sketch_timer = QtCore.QTimer()
            self.sketch_timer.setInterval(SKETCH_MS)
            self.sketch_timer.timeout.connect(self._sketch_tick)
        self.sketch_timer.start()
        if by != "drag":
            flash("Sketch: Octane is paused – what you change on the lights is estimated over the still image "
                  "(light and reflections from the materials, no shadows) · resume Octane: render", 5.0)
        if self.toolbar is not None:
            self.toolbar.sync()
        self.pass_cap, self.pass_note = None, None
        self.sketch_k0 = self._all_keys()
        use_passes = False
        if by != "drag":
            try:
                import studio_lightpass as LPS
                use_passes = bool(LPS.option())
            except Exception as e:
                SC.log("Exact sketch: %s" % e)
        if use_passes:
            self.pass_note = "reading light passes …"
            QtCore.QTimer.singleShot(40, self._pass_capture)
        else:                                            # 0.44.4.19: computed without passes
            QtCore.QTimer.singleShot(0, self._light_capture)
        self._sketch_tick()

    @staticmethod
    def _all_keys():
        try:
            import studio_markerlib as ML
            scene = modo.Scene()
            return tuple(ML.sketch_key(scene, r) for r in SC.all_rigs(scene))
        except Exception:
            return None

    LIGHT_WAIT_MS = 250
    LIGHT_WAIT_N = 60

    def _light_capture(self, tries=0):
        """0.44.4.19: state on pause without passes (image, lights, materials)."""
        if not self.sketch or self.label is None or self.pass_cap is not None:
            return
        try:
            import studio_markerlib as ML
            cap, why = ML.light_capture(modo.Scene(), self._still_np())
            if cap is None:
                if why == "image buffer not ready" and tries < self.LIGHT_WAIT_N:
                    QtCore, QtGui, QtWidgets = self._qt()
                    QtCore.QTimer.singleShot(self.LIGHT_WAIT_MS, lambda: self._light_capture(tries + 1))
                self.pass_note = why
                return
            self.pass_cap, self.pass_note = cap, None
            self.sketch_key = None
            self._sketch_tick()
        except Exception as e:
            self.pass_cap, self.pass_note = None, "sketch: %s" % e
            SC.log("Sketch: %s" % e)

    def _still_np(self):
        """Displayed image of the view (h, w, 3) 0..1."""
        import numpy as np
        QtCore, QtGui, QtWidgets = self._qt()
        img = self.label.pixmap().toImage().convertToFormat(QtGui.QImage.Format_RGB888)
        w, h, bpl = img.width(), img.height(), img.bytesPerLine()
        a = np.frombuffer(img.constBits(), dtype=np.uint8, count=bpl * h).reshape(h, bpl)[:, :3 * w]
        return a.reshape(h, w, 3).astype(np.float64) / 255.0

    PASS_WAIT_MS = 100          # Octane does not report the pause at once (live: 2nd case of the self-test)
    PASS_WAIT_N = 40

    def _pass_capture(self, tries=0):
        """0.44.3.15: on pause save passes, read them in a separate thread."""
        if not self.sketch or self.label is None:
            return
        try:
            import threading
            import studio_markerlib as ML
            scene = modo.Scene()
            if not self.octane_paused():
                if tries < self.PASS_WAIT_N:
                    QtCore, QtGui, QtWidgets = self._qt()
                    QtCore.QTimer.singleShot(self.PASS_WAIT_MS, lambda: self._pass_capture(tries + 1))
                    return
                self.pass_note = "Octane is not paused"
                return
            cap, why = ML.pass_capture(scene, self._still_np())
            if cap is None:
                self.pass_note = why
                self.sketch_key = None
                return
            self.pass_cap = cap
            SC.log("Exact sketch: light passes saved in %.2f s." % cap["save_s"])
            th = threading.Thread(target=ML.pass_decode, args=(cap,), daemon=True)
            cap["thread_t"] = time.time()
            th.start()
        except Exception as e:
            self.pass_cap, self.pass_note = None, "light passes failed: %s" % e
            SC.log("Exact sketch: %s" % e)

    def stop_sketch(self):
        self.sketch, self.sketch_by = False, None
        self.pass_cap, self.pass_note = None, None
        if self.sketch_timer is not None:
            self.sketch_timer.stop()
        self.sketch_refs, self.sketch_key = {}, None
        self.effect = None
        if self.toolbar is not None:
            self.toolbar.sync()
        self._update()

    def toggle_sketch(self):
        """Button ⏸: pause Octane + sketch, again = sketch off + resume rendering."""
        if not self.sketch:
            try:
                lx.eval("octane.pause")
            except Exception as e:
                SC.log("Sketch: octane.pause -> %s" % e)
            self.start_sketch("button")
        else:
            self.stop_sketch()
            self.resume_octane()

    RESUME_CHECK_MS = 900

    def resume_octane(self):
        """octane.resume and shortly after check whether Octane really renders.
        0.44.3.12 live: if the render was already done on pause (status 4),
        it stayed done after octane.resume -- a flag created meanwhile
        only came into the image with octane.refresh. Then reload (own
        tick, not in the same step as new lights)."""
        QtCore, QtGui, QtWidgets = self._qt()
        try:
            lx.eval("octane.resume")
        except Exception as e:
            SC.log("Sketch: octane.resume -> %s" % e)
        QtCore.QTimer.singleShot(self.RESUME_CHECK_MS, self._resume_check)

    def _resume_check(self):
        if self.sketch:
            return
        st = self.octane_status()
        if st in (3, 4):
            try:
                lx.eval("octane.refresh")
                SC.log("Sketch: Octane did not restart (status %s) -- reloaded the scene." % st)
            except Exception as e:
                SC.log("Sketch: octane.refresh -> %s" % e)

    def _sketch_follow(self):
        """In the tick: Octane paused -> sketch on (if wanted); Octane running
        again after it was paused -> sketch off."""
        st = self.octane_status()
        if st is None:
            return
        paused = st in OCT_PAUSED
        if self.sketch:
            if paused:
                self.sketch_seen = True
            elif self.sketch_by != "drag" and (self.sketch_seen or (
                    self.sketch_by == "octane" and time.time() - self.sketch_t0 > SKETCH_GRACE_S)):
                changed = self._all_keys() != getattr(self, "sketch_k0", None)
                self.stop_sketch()
                if changed and st == 4:
                    # 0.44.4.19 (without button ⏸): resumed in Octane; if the render was
                    # done on pause it stays done -- the changes would not
                    # reach the image (0.44.3.12 live)
                    QtCore, QtGui, QtWidgets = self._qt()
                    QtCore.QTimer.singleShot(self.RESUME_CHECK_MS, self._resume_check)
        elif paused and self.sketch_auto:
            self.start_sketch("octane")

    def _sketch_tick(self):
        if not self.sketch or self.label is None:
            return
        try:
            import studio_markerlib as ML
            scene = modo.Scene()
            if not ML._MESH.get("big") and not ML.gbuffer_ready():
                ML.gbuffer_step(scene, 0.03)             # small models: own mesh
            rigs = SC.rigs_from_selection(scene)
            cap = self.pass_cap
            capk = None
            if cap is not None:
                if cap.get("ready") and cap.get("error") and not cap.get("logged"):
                    cap["logged"] = True
                    self.pass_note = "light passes: %s" % cap["error"]
                    SC.log("Exact sketch: %s" % cap["error"])
                if cap.get("ready") and not cap.get("logged_ok") and not cap.get("error"):
                    cap["logged_ok"] = True
                    if self.pass_note == "reading light passes …":
                        self.pass_note = None                # 0.44.4.18: hint stayed visible
                    SC.log("Exact sketch: passes read in %.2f s (%s)." % (
                        time.time() - cap.get("thread_t", time.time()),
                        "materials measured" if cap.get("model") else "no light lit the product"))
                capk = (id(cap), bool(cap.get("ready")), bool(cap.get("error")))
                allk = tuple(ML.sketch_key(scene, r) for r in SC.all_rigs(scene)) if cap.get("ready") else ()
            else:
                allk = ()
            key = (getattr(ML._GB, "ver", 0), ML._GB.pos, tuple(ML.sketch_key(scene, r) for r in rigs), capk, allk)
            if key == self.sketch_key:
                return
            self.sketch_key = key
            fx = None
            if cap is not None and cap.get("ready") and not cap.get("error"):
                fx = ML.sketch_exact(scene, cap, rigs)
            if fx is None:
                fx = ML.sketch_rgba(scene, self.sketch_refs, rigs) if rigs else None
            self.effect = fx
        except Exception as e:
            self.effect = None
            SC.log("Sketch: %s" % e)
        self._update()

    def sketch_text(self):
        """Lines for the sign in the sketch."""
        if not self.sketch:
            return None
        head = "Sketch · Octane paused" if self.sketch_by != "drag" else "Sketch · while dragging"
        try:
            import studio_markerlib as ML
            if ML._MESH.get("big") and not ML.geometry_ready(modo.Scene()):
                return head, "Geometry is read from the render – render once, then pause Octane again"
        except Exception:
            pass
        fx = self.effect
        cap = self.pass_cap
        if cap is not None and not cap.get("ready"):
            return head, "Reading light passes …"
        if fx and fx.get("sketch") and "exact" in fx:
            est = fx.get("estimated") or []
            if cap is not None and cap.get("no_passes"):
                # 0.44.4.19: without passes -- computed from materials and lights
                kev = float(fx.get("keep_ev") or 0.0)
                dim = (" · shown %.1f EV darker so the gradient stays visible" % kev) if kev < -0.05 else ""
                if cap.get("chrome"):                    # 0.44.4.21
                    return head + " · as on chrome", "%s · its reflection as on a chrome surface, no materials " \
                        "or shadows%s · resume Octane: render" % (
                            ", ".join(est) or fx.get("name") or "changed lights", dim)
                return head + " · estimated", "%s · light and reflections estimated from the materials, " \
                    "no shadows · resume Octane: render" % (", ".join(est) or fx.get("name") or "changed lights")
            if est:
                return head + " · light passes, %s estimated" % ", ".join(est), \
                    "%s: no light pass yet (new since the pause), estimated from the materials · " \
                    "render once and pause again: exact" % ", ".join(est)
            how = "exact from light passes" if fx["exact"] else "light passes, new lights estimated"
            return head + " · " + how, "%s · only the change of the light is added to the image · " \
                "resume Octane: render" % (fx.get("name") or "changed lights")
        if not fx or not fx.get("sketch"):
            return head, "Select a light – the sketch shows the selected lights"
        note = (" · " + self.pass_note) if self.pass_note else ""
        return head, "%s · reflections and light, no materials or shadows%s · resume Octane: render" % (
            fx.get("name", ""), note)

    def set_effect(self, mode):
        self.effect_mode = mode
        if self.toolbar is not None:
            self.toolbar.sync()
        if mode in ("glanz", "licht"):
            flash("Effect: %s of the selected light – builds up in a few seconds"
                  % ("reflection" if mode == "glanz" else "illumination"), 3.0)
        self._effect_tick()

    def hide_id(self):
        """Light whose fixed lines are currently not drawn (it is being
        dragged or just changed) -- otherwise a duplicate shows."""
        g = self.g
        if g is not None and g.get("L") and \
                math.hypot(g["b"][0] - g["a"][0], g["b"][1] - g["a"][1]) >= CLICK_PX:
            return g["L"]["id"]
        if self.ghost is not None and time.time() < self.ghost["until"]:
            return self.ghost["id"]
        sg = self.edit_g()                               # 0.40.1
        if sg is not None and sg.get("L"):
            return sg["L"]["id"]
        return None

    def refresh(self):
        self._refresh()
        if self.ghost is not None and time.time() > self.ghost["t"] + 0.05:
            self.ghost = None

    def _refresh(self):
        if self.label is None or not (self.show or self.show_lights) or self._octane_stopped():
            self.data = None                             # 0.45.6: also when Octane is stopped
        else:
            try:
                import studio_markerlib as ML
                self.data = ML.overlay_data(modo.Scene(), lights=self.show_lights)
                if self.data is not None and not self.quiet_mode():
                    try:                                  # 0.40.4: flags between light and product
                        self.data["cards"] = ML.cards_overlay(modo.Scene())
                        self._reaim_cards(self.data["cards"])
                        self._warn_cards(self.data["cards"])          # 0.44.3.10
                        if self.brush == "flag":
                            self.data["pools"] = ML.spot_pools(modo.Scene())
                    except Exception as e:
                        SC.log("Flags: %s" % e)
                if self.data is not None and self.bg_mode():
                    try:                                  # 0.40.2: backdrop spots
                        import studio_bglib as BG
                        self.data["bgspots"] = BG.bg_spots(modo.Scene())
                        self.data["bggain"] = SC.bg_gain(modo.Scene())
                        self.data["bgvis"] = BG.visibility(modo.Scene())
                    except Exception as e:
                        SC.log("Backdrop lamps: %s" % e)
                if self.data is not None and self.scrim_mode():
                    try:                                  # 0.39.3: scrims as rectangles
                        self.data["scrims"] = ML.scrims_overlay(modo.Scene())
                    except Exception as e:
                        SC.log("Scrim rectangles: %s" % e)
                if self.data is not None and not self.data.get("cal_ok", True):
                    if time.time() > self.flash_until:
                        flash("Octane still renders at the old resolution – the kit remaps the pixels.", 3.0)
            except Exception as e:
                self.data = None
                SC.log("Overlays: %s" % e)
        self._update()

    def _attach(self, lbl=None):
        lbl = lbl or self._find_label()
        if lbl is None or (lbl is self.label and self.attached_ok()):
            return
        QtCore, QtGui, QtWidgets = self._qt()
        try:                                             # 0.50.1: check first, then remember
            host = lbl.parentWidget() or lbl
            lbl.isVisible()
        except Exception as e:
            self.label = None
            self.__dict__["_lbl_t"] = 0.0
            SC.log("Paint in Render: Octane's view went away while attaching (%s) – trying again." % e)
            return
        self.label = lbl
        # 0.35.1: events from the image and its surroundings (handles beside the image).
        # 0.35.19: NO own child widgets in Octane's scroll area any more --
        # Octane walks its children and took our overlay for its
        # image (LIVE crashes: QLabel::setPixmap or unsetCursor in
        # ViewportLayout). Overlay = own transparent window over the
        # view, clicks pass through; toolbar back in the image (as up to 0.35.0).
        self.host = host
        if self.filt is None:
            self.filt = _make_filter(self)
        lbl.installEventFilter(self.filt)
        lbl.setCursor(QtCore.Qt.CrossCursor)
        if self.host is not lbl:
            self.host.installEventFilter(self.filt)
        try:
            self.win = lbl.window()
            if getattr(self, "winfilt", None) is None:
                self.winfilt = _make_winfilter(self)
            if self.win is not None:
                self.win.installEventFilter(self.winfilt)     # only move/resize
        except Exception:
            self.win = None
        self.overlay = _make_overlay(self, self.win)
        # 0.44.2.2: toolbar as its own tool window (like the overlay) -- always
        # sits top left in the visible area, independent of image size,
        # zoom and scrolling. Up to 0.44.2.1 a child of the ImageLabel: moved with the
        # image and was cut off on a small image.
        self.toolbar = _make_toolbar(self, self.win)
        try:                                             # 0.44.4.7: profile ramp
            self.ramp = _make_ramp(self, self.win)
        except Exception as e:
            self.ramp = None
            SC.log("Ramp: %s" % e)
        self._layout()
        self.overlay.show()
        self._layout()
        SC.log("Paint in Render: attached to the Octane render view.")

    def _layout(self):
        QtCore, QtGui, QtWidgets = self._qt()
        vis = False
        host = self.host or self.label
        if self.overlay is not None and self.label is not None:
            vis = host.isVisible() and not host.window().isMinimized()
            if vis:
                r = QtCore.QRect(host.mapToGlobal(QtCore.QPoint(0, 0)), host.size())
                if self.overlay.geometry() != r:
                    self.overlay.setGeometry(r)
                if not self.overlay.isVisible():
                    self.overlay.show()
                    if self.toolbar is not None and self.toolbar.isVisible():
                        self.toolbar.raise_()            # toolbar above the overlay
            elif self.overlay.isVisible():
                self.overlay.hide()
            self._margins_later()
        if self.toolbar is not None:
            tb = self.toolbar
            tb.adjustSize()
            # 0.40.6: toolbar only if wanted, Octane renders and it fits fully
            # into the visible area; the tools also exist as a toolbar
            # in the Modo UI.
            # 0.44.2.2: position = top left in the visible area (global),
            # no longer in the image.
            want = vis and render_bar()
            if want:
                try:
                    import studio_octgeo as OG
                    want = OG.render_running()
                except Exception:
                    pass
            want = want and bar_fits(host.width(), host.height(), tb.width(), tb.height())
            if want:
                gp = host.mapToGlobal(QtCore.QPoint(BAR_MARGIN, BAR_MARGIN))
                if tb.pos() != gp:
                    tb.move(gp)
            if want != tb.isVisible():
                tb.setVisible(want)
                if want:
                    tb.raise_()                          # only when showing (window)
        self._ramp_layout(host, vis)

    # ------------------------------------------------------------ profile ramp
    # 0.44.4.7 (Leonard: "how steeply the gradient falls off, plus presets left->
    # right, right->left, symmetric; for the spot the spot brightness and the
    # falloff"): third tool-window layer like the toolbar, top left below the
    # hint line. Visible while the toolbar stands and the selected light is
    # a gradient (linear lamp) or a spot. Writes only via
    # ModoIO.ramp_* (studio.spotEdit / studio.set / studio.octaneSet).
    def _ramp_layout(self, host=None, vis=False):
        rp = self.ramp
        if rp is None:
            return
        try:
            QtCore = self._qt()[0]
            host = host or self.host or self.label
            tb = self.toolbar
            want = bool(vis) and host is not None and tb is not None and tb.isVisible() \
                and rp.kind() is not None and not self.show_legend
            top = BAR_MARGIN + (tb.height() if tb is not None else 0) + RAMP_GAP
            want = want and ramp_fits(host.width(), host.height(), rp.width(), rp.height(), top)
            if rp.busy():
                want = rp.isVisible()                    # don't remove during drag/wheel
            if want:
                gp = host.mapToGlobal(QtCore.QPoint(BAR_MARGIN, top))
                if rp.pos() != gp:
                    rp.move(gp)
            if want != rp.isVisible():
                rp.setVisible(want)
                if want:
                    rp.raise_()
        except Exception as e:
            SC.log("Ramp (layout): %s" % e)

    def _ramp_tick(self):
        """In the tick: re-read the state when selection/channels have changed
        (ModoIO.ramp_sig), then show/hide."""
        rp = self.ramp
        if rp is None or rp.busy():
            return
        try:
            if rp.refresh():
                self._ramp_layout(self.host or self.label, bool(self.overlay is not None and
                                                                self.overlay.isVisible()))
        except Exception as e:
            SC.log("Ramp: %s" % e)

    def ramp_cancel(self):
        """Esc during a drag in the ramp (the ramp takes no focus)."""
        rp = self.ramp
        try:
            return bool(rp is not None and rp.drag is not None and rp.cancel())
        except Exception as e:
            SC.log("Ramp (cancel): %s" % e)
            return False

    def mouse_over_view(self):
        """Mouse over the render view or the toolbar (keys then go to the
        kit). 0.44.2.2: the toolbar is its own window."""
        try:
            if (self.host or self.label).underMouse():
                return True
            tb = self.toolbar
            if tb is not None and tb.isVisible() and tb.underMouse():
                return True
            rp = self.ramp                               # 0.44.4.7
            return rp is not None and rp.isVisible() and rp.underMouse()
        except Exception:
            return False

    def over_bar(self, gpos):
        """0.44.2.2: Is the point (global) on the toolbar? There the
        overlay shows no hits/crosses -- the toolbar is its own window."""
        tb = self.toolbar
        try:
            if tb is not None and tb.isVisible() and tb.frameGeometry().contains(gpos):
                return True
            rp = self.ramp                               # 0.44.4.7: ramp likewise
            return rp is not None and rp.isVisible() and rp.frameGeometry().contains(gpos)
        except Exception:
            return False

    def _detach(self):
        lbl, self.label = self.label, None
        host, self.host = self.host, None
        win, self.win = getattr(self, "win", None), None
        for w in (lbl, host):
            if w is not None:
                try:
                    w.removeEventFilter(self.filt)
                except Exception:
                    pass
        if win is not None and getattr(self, "winfilt", None) is not None:
            try:
                win.removeEventFilter(self.winfilt)
            except Exception:
                pass
        if lbl is not None:
            try:
                lbl.unsetCursor()
            except Exception:
                pass
        self.ramp_cancel()                               # 0.44.4.7: revert running drag
        for w in (self.overlay, self.toolbar, self.ramp):
            if w is not None:
                try:
                    w.hide()
                    w.deleteLater()
                except Exception:
                    pass
        self.overlay = self.toolbar = self.ramp = None
        self.g = None

    def _update(self):
        if self.overlay is not None:
            self.overlay.update()

    def _sync_view(self):
        """0.38.1: Octane's image was moved/zoomed -> redraw the overlay at once
        (the lines are in kit pixels and move along). Before, only on the
        next tick (up to 400 ms) -> visible lagging."""
        try:
            r = self._pix_rect()
        except Exception:
            return
        if r != getattr(self, "_last_rect", None):
            self._last_rect = r
            self._update()

    # ------------------------------------------------------------ Mapping
    def _pix_rect(self):
        """(x0, y0, pw, ph) of the image in the label."""
        QtCore, QtGui, QtWidgets = self._qt()
        lbl = self.label
        if lbl is None:
            return None
        pm = lbl.pixmap()
        if pm is None or pm.isNull():
            return None
        if self._octane_stopped():
            return None                                  # 0.45.6: Octane off -> no controls
        off = lbl.mapTo(self.host, QtCore.QPoint(0, 0)) if (self.host is not None and self.host is not lbl) \
            else QtCore.QPoint(0, 0)
        dpr = pm.devicePixelRatio() or 1.0
        pw, ph = pm.width() / dpr, pm.height() / dpr
        lw, lh = lbl.width(), lbl.height()
        al = lbl.alignment()
        if al & QtCore.Qt.AlignHCenter:
            x0 = (lw - pw) * 0.5
        elif al & QtCore.Qt.AlignRight:
            x0 = lw - pw
        else:
            x0 = 0.0
        if al & QtCore.Qt.AlignVCenter:
            y0 = (lh - ph) * 0.5
        elif al & QtCore.Qt.AlignBottom:
            y0 = lh - ph
        else:
            y0 = 0.0
        return x0 + off.x(), y0 + off.y(), pw, ph

    def _margins_later(self):
        """0.38.1: set the margin only once moving/zooming rests (300 ms).
        A new margin discards the image buffer state and all lines -- while
        panning the display therefore flickered and stalled."""
        QtCore, QtGui, QtWidgets = self._qt()
        t = getattr(self, "_mtimer", None)
        if t is None:
            t = self._mtimer = QtCore.QTimer()
            t.setSingleShot(True)
            t.setInterval(300)
            t.timeout.connect(self._margins)
        t.start()

    def _margins(self):
        """How far the view extends beyond the image -> image buffer margin."""
        r = self._pix_rect()
        if r is None or self.overlay is None:
            return
        x0, y0, pw, ph = r
        W, H = self.overlay.width(), self.overlay.height()
        try:
            import studio_markerlib as ML
            ML.set_margin(max(0.0, x0) / pw, max(0.0, y0) / ph,
                          max(0.0, W - x0 - pw) / pw, max(0.0, H - y0 - ph) / ph)
        except Exception as e:
            SC.log("Image border: %s" % e)

    def to_pixel(self, x, y, clamp=False):
        """Label coordinates -> pixels of the render resolution (or None)."""
        r = self._pix_rect()
        if r is None:
            return None
        x0, y0, pw, ph = r
        u, v = (x - x0) / pw, (y - y0) / ph
        try:
            import studio_markerlib as ML
            ml, mt, mr, mb = ML.GB_MARGIN       # 0.35.1: also beside the image
        except Exception:
            ml = mt = mr = mb = 0.0
        if clamp:
            u, v = min(max(u, -ml), 1.0 + mr - 1e-4), min(max(v, -mt), 1.0 + mb - 1e-4)
        elif not (-ml <= u < 1.0 + mr and -mt <= v < 1.0 + mb):
            return None
        d = self.data or {}
        if d.get("ores") and d.get("map") and not d.get("cal_ok", True):
            # 0.26: the image shows Octane's grid -> first Octane, then kit pixels
            Wo, Ho = d["ores"]
            sx, tx, sy, ty = d["map"]
            ox, oy = u * Wo - 0.5, v * Ho - 0.5
            return int(round(sx * ox + tx)), int(round(sy * oy + ty))
        W, H = _render_res(modo.Scene())
        return int(u * W), int(v * H)

    def _mapper(self, r=None):
        """Kit pixels -> label as a fast function (0.35: read the image position once
        instead of per point -- that cost ~30 ms when drawing)."""
        r = r or self._pix_rect()
        if r is None or self.data is None:
            return None
        x0, y0, pw, ph = r
        d = self.data
        if d.get("ores") and d.get("map") and not d.get("cal_ok", True):
            Wo, Ho = d["ores"]
            sx, tx, sy, ty = d["map"]
            kx, ky = pw / Wo, ph / Ho
            return lambda px, py: (x0 + ((px - tx) / sx + 0.5) * kx, y0 + ((py - ty) / sy + 0.5) * ky)
        W, H = d["res"]
        kx, ky = pw / W, ph / H
        return lambda px, py: (x0 + (px + 0.5) * kx, y0 + (py + 0.5) * ky)

    def to_label(self, px, py):
        m = self._mapper()
        return None if m is None else m(px, py)

    def _label_cache(self, name, build):
        """Remember the result per (data, image position) -- drawing and hit
        testing on every mouse move need the same label points."""
        r = self._pix_rect()
        c = self.__dict__.setdefault("_labc", {})
        key = (id(self.data), r, self.show)
        hit = c.get(name)
        if hit is not None and hit[0] == key and hit[1] is self.data:
            return hit[2]
        val = build(self._mapper(r))
        c[name] = (key, self.data, val)
        return val

    def lights_label(self):
        """Strokes in label coordinates (selected light last)."""
        if self.data is None:
            return []
        return self._label_cache("lights", self._lights_label)

    def _lights_label(self, m):
        if m is None:
            return []
        out = []
        for L in self.data["lights"]:
            if L.get("vis") == "hide":
                continue
            q = dict(L)
            q["lpts"] = [m(p[0], p[1]) + (p[2], p[3]) for p in L["pts"]]
            q["lhandles"] = [m(h[0], h[1]) + (h[2],) for h in L["handles"]]
            if L.get("oval"):
                q["loval"] = self._oval_label(L["oval"], m)
            out.append(q)
        out.sort(key=lambda q: q["sel"])
        return out

    def ball(self):
        """(L, cx, cy) of the direction ball for the selected light."""
        if self.overlay is None:
            return None
        if not getattr(self, "show_ball", True):
            return None
        if self.brush not in LIGHT_FAMILY:               # 0.55.0: Paint/Area/Flag/Backdrop don't need it
            return None
        for L in reversed(self.lights_label()):
            if L["sel"] and L.get("kind") in AIMABLE and L["lhandles"] and L.get("dir") \
                    and L.get("vis") != "lock":
                # 0.32.6: fixed in one place; 0.35.2: top right in the
                # whole view (may extend beyond the image edge)
                m = RING * BALL_R + 8
                W = self.overlay.width()
                return (L, W - m, m + 4)
            if L["sel"]:
                return None
        return None

    def _oval_label(self, op, m=None):
        m = m or self._mapper()
        if m is None:
            return {"outer": [], "inner": [], "handles": []}
        f = lambda pts: [m(q[0], q[1]) for q in pts]
        out = {"outer": f(op.get("outer", [])), "inner": f(op.get("inner", [])),
               "handles": [m(h[0], h[1]) + (h[2],) for h in op.get("handles", [])]}
        foot = op.get("foot")
        if foot:
            out["foot"] = {k: [f(seg) for seg in foot.get(k, [])] for k in ("outer", "inner")}
        return out

    def _spot_start(self, x, y):
        try:
            import studio_markerlib as ML
            px = self.to_pixel(x, y)
            if px is None:
                return None
            scene = modo.Scene()
            hit, _why = ML.octane_hit(scene, px[0], px[1])
            return hit
        except Exception:
            return None

    def spot_preview(self, g):
        """First drag-out: spot in perspective on the surface (0.30)."""
        try:
            import studio_markerlib as ML
            hit = g.get("spot0")
            if hit is None:
                return None
            scene = modo.Scene()
            P, N, V, eye = hit
            px = self.to_pixel(*g["b"], clamp=True)
            X = ML._on_plane(scene, px[0], px[1], P, N)
            if X is None:
                return None
            from qkCore import vec as _v
            b = _v.length(_v.sub(X, P))
            if b < 1e-4:
                return None
            ov = ML.oval_from_core(scene, P, N, eye, b)     # 0.44.4.6: circle = bright core
            return self._oval_label(ML.oval_pixels(scene, ov))
        except Exception as e:
            SC.log("Spot preview: %s" % e)
            return None

    def _pool_front(self, g):
        """0.44.3.5: Cmd (on press or now) = light pool on the frontmost surface."""
        QtCore, QtGui, QtWidgets = self._qt()
        m = QtCore.Qt.ControlModifier | QtCore.Qt.MetaModifier
        try:
            now = QtWidgets.QApplication.keyboardModifiers()
        except Exception:
            now = QtCore.Qt.NoModifier
        return bool((g.get("mods") or QtCore.Qt.NoModifier) & m) or bool(now & m)

    def oval_preview(self, g):
        """Live preview while dragging a handle on the light pool (0.30)."""
        try:
            import studio_markerlib as ML
            scene = modo.Scene()
            rig = scene.item(g["L"]["id"])
            ov = ML.oval_of(rig)
            if ov is None:
                return None
            role = g["role"]
            dx, dy = g["b"][0] - g["a"][0], g["b"][1] - g["a"][1]
            if g["mode"] == "stroke":                # drag outline = move centre
                role = "C"
            # 0.32.6: handle + mouse travel instead of the raw mouse position (no jump
            # by the grab offset)
            hp = next((h for h in (g["L"].get("loval") or {}).get("handles", []) if h[2] == role), None)
            if hp is None:
                hp = g["a"]
            x, y = hp[0] + dx, hp[1] + dy
            px = self.to_pixel(x, y, clamp=True)
            if px is None:
                return None
            if role == "C":                          # 0.31.3: continuously onto the surface under the mouse
                # 0.44.3.5: stays on its surface (also behind the bottle), Cmd = frontmost
                g["cmd_front"] = self._pool_front(g)
                new = ML.oval_update(scene, ov, "C", px[0], px[1], front=g["cmd_front"])
            else:
                new = ML.oval_update(scene, ov, role, px[0], px[1])
            g["cmd_px"] = px
            g["cmd_role"] = role
            g["ov_new"] = new
            res = self._oval_label(ML.oval_pixels(scene, new))
            if g.get("foot_l"):
                res["foot"] = g["foot_l"]           # last real pool (lags behind)
            return res
        except Exception as e:
            SC.log("Light pool preview: %s" % e)
            return None

    def fx_label(self):
        """Effect lines/handles in label coordinates (0.32)."""
        if self.data is None or not self.show:
            return []
        return self._label_cache("fx", self._fx_label)

    def _fx_label(self, m):
        if m is None:
            return []
        out = []
        f = lambda pts: [m(q[0], q[1]) for q in pts]
        for e in self.data.get("fx", []):
            if e.get("vis") == "hide":
                continue
            fx = e["fx"]
            q = dict(e)
            q["lfx"] = {"border": [f(l) for l in fx.get("border", [])],
                        "core": [f(l) for l in fx.get("core", [])],
                        "tail": [f(l) for l in fx.get("tail", [])],
                        "faint": [f(l) for l in fx.get("faint", [])],      # 0.38
                        "area": [f(l) for l in fx.get("area", [])],
                        "handles": [m(h[0], h[1]) + tuple(h[2:]) for h in fx.get("handles", [])],
                        "centre": m(*fx["centre"]) if fx.get("centre") else None,      # 0.44.2
                        "lamps": self._map_lamps(fx.get("lamps"), m),                 # 0.44.4.8
                        "kind": fx.get("kind")}
            out.append(q)
        out.sort(key=lambda q: q["sel"])
        return out

    @staticmethod
    def _map_lamps(lamps, m):
        """0.44.4.8: lamp symbols (ML.lamp_symbols) in label coordinates."""
        out = []
        for d in lamps or ():
            q = dict(d)
            q["ring"] = [[m(*a) for a in ln] for ln in d.get("ring", [])]
            q["line"] = [[m(*a) for a in ln] for ln in d.get("line", [])]
            for k in ("c", "tip", "tip2"):
                q[k] = m(*d[k]) if d.get(k) else None
            q["ring10"] = [[m(*a) for a in ln] for ln in d.get("ring10", [])]
            q["diamond"] = m(*d["diamond"]) if d.get("diamond") else None
            out.append(q)
        return out

    # ------------------------------------------------------------ lamp mode (0.44.4.8)
    def set_lamp_mode(self, on=None):
        """Lamp mode on/off (key E, button "Lamps"): the reflection of the
        selected light becomes the scrim, its lamps appear as a circle
        (round) or a line with arrow (gradient); the ramp shows the active lamp."""
        want = (not self.lamp_mode) if on is None else bool(on)
        if want and not self._lamp_target_ok():
            # 0.55.1: only luminaires have lamps (softbox, strip, octa)
            flash("Lamps: only softbox, strip and octa lights have lamps", 2.5)
            want = False
        if want and self.brush not in LIGHT_FAMILY:
            # 0.55.1 (Leonard 25.11.: "I can no longer edit the lamps in the
            # render view"): in the Paint tool a click on a lamp went to the brush
            # and painted a new light -- Lamps therefore switches to Light
            self.set_brush("light")
        self.lamp_mode = want
        if not self.lamp_mode:
            self.lamp_focus = None
        else:
            self.grad_edit = None                        # 0.44.4.20: close open gradient (it hid the handles)
        self._sync_ramp_focus()
        flash("Lamps: %s" % ("double-click = new lamp · L = round/gradient · Delete = remove · E = done"
                             if self.lamp_mode else "off"), 2.5 if self.lamp_mode else 1.0)
        tb = self.toolbar
        if tb is not None:
            try:
                tb.sync()
            except Exception:
                pass
        self._update()

    def _lamp_target_ok(self):
        """0.55.1: False if a spot or HDR light is selected (they have
        no lamps). Nothing selected or unclear: True."""
        try:
            rid = self._selected_rig()[0]
            if rid is None:
                return True
            return SC.rig_type(modo.Scene().item(rid)) in ("softbox", "strip", "octa")
        except Exception:
            return True

    def set_lamp_focus(self, rid, index):
        self.lamp_focus = {"id": rid, "index": int(index)} if rid else None
        self._sync_ramp_focus()

    def _sync_ramp_focus(self):
        rp = getattr(self, "ramp", None)
        io = getattr(rp, "io", None) if rp is not None else None
        if io is None:
            return
        try:
            io.ramp_area = bool(self.lamp_mode)
            io.ramp_focus = dict(self.lamp_focus) if self.lamp_focus else None
            rp.refresh(force=True)
            self._ramp_layout(self.host or self.label, bool(self.overlay is not None and self.overlay.isVisible()))
        except Exception as e:
            SC.log("Ramp (lamp): %s" % e)

    def _lamp_syms(self, e):
        """Symbols of the lamps that exist (a luminaire without lamps shows none)."""
        n = self._lamp_count(e.get("id"))
        return [d for d in e["lfx"].get("lamps") or () if int(d.get("i", 0)) < n]

    def _lamp_hit(self, x, y, e):
        """Lamp mode: arrow tip (A, direction + reach), circle edge (K,
        size), into the circle / onto the line (H, move). The active
        lamp takes precedence."""
        syms = self._lamp_syms(e)
        foc = self.lamp_focus or {}
        if foc.get("id") == e.get("id"):
            syms = sorted(syms, key=lambda d: 0 if d["i"] == foc.get("index") else 1)
            # 0.44.4.11 (Leonard: "before you had much more control"): the active
            # lamp has the diamond (tilt) and dashed falloff (softness) again
            for d in syms[:1]:
                if d["i"] != foc.get("index"):
                    break
                q = d.get("diamond")
                if q is not None and math.hypot(q[0] - x, q[1] - y) <= HANDLE_PX:
                    return ("fx", e, "T%d" % d["i"])
        for d in syms:
            for k in ("tip", "tip2"):
                q = d.get(k)
                if q is not None and math.hypot(q[0] - x, q[1] - y) <= HANDLE_PX:
                    # gradient: direction + reach; round lamp: tilt (0.44.4.8)
                    return ("fx", e, ("A%d" if d.get("shape", 0.0) >= 0.5 else "D%d") % d["i"])
        QtCore, QtGui, QtWidgets = self._qt()
        for d in syms:                                   # per lamp (active first): edge, then inside
            for ln in d.get("ring", []):
                if any(_seg_dist((x, y), a, b) <= 5.0 for a, b in zip(ln[:-1], ln[1:])):
                    return ("fx", e, "K%d" % d["i"])
            if d.get("shape", 0.0) >= 0.5:
                for ln in d.get("line", []):
                    if any(_seg_dist((x, y), a, b) <= 6.0 for a, b in zip(ln[:-1], ln[1:])):
                        return ("fx", e, "H%d" % d["i"])
            else:
                for ln in d.get("ring", []):
                    if len(ln) > 2 and QtGui.QPolygonF([QtCore.QPointF(*a) for a in ln]).containsPoint(
                            QtCore.QPointF(x, y), QtCore.Qt.OddEvenFill):
                        return ("fx", e, "H%d" % d["i"])
                c = d.get("c")
                if c is not None and math.hypot(c[0] - x, c[1] - y) <= HANDLE_PX:
                    return ("fx", e, "H%d" % d["i"])
        # 0.44.4.13 (Leonard: "scrolling over the lamp changes the brightness of the
        # wrong lamp"): the dashed falloff of the active lamp last --
        # it runs far over other lamps, those under the mouse take precedence
        for d in syms[:1]:
            if foc.get("id") == e.get("id") and d["i"] == foc.get("index"):
                for ln in d.get("ring10", []):
                    if any(_seg_dist((x, y), a, b) <= 6.0 for a, b in zip(ln[:-1], ln[1:])):
                        return ("fx", e, "F%d" % d["i"])
        return None

    def toggle_lamp_shape(self):
        """Key L: active lamp (else the one under the mouse) round <-> gradient."""
        QtCore, QtGui, QtWidgets = self._qt()
        foc = self.lamp_focus
        if not foc:
            try:
                pos = (self.host or self.label).mapFromGlobal(QtGui.QCursor.pos())
                h = self.hit(pos.x(), pos.y())
            except Exception:
                h = None
            if h and h[0] == "fx" and str(h[2])[1:].isdigit():
                foc = {"id": h[1]["id"], "index": int(str(h[2])[1:])}
        if not foc:
            flash("L: click a lamp first", 1.5)
            return True
        try:
            rig = modo.Scene().item(foc["id"])
            lamps = SC.lamp_dicts(rig)
            lp = lamps[foc["index"]]
        except Exception:
            flash("L: that lamp is gone", 1.5)
            return True
        lin = float(lp.get("shape", 0.0) or 0.0) >= 0.5
        try:
            import studio_markerlib as ML
            from qkCore import ramp as RP
            new = RP.preset_lamp(lp, "round" if lin else "ltr", None, ML.card_xsign(modo.Scene(), rig))
        except Exception as e:
            SC.log("Lamp shape: %s" % e)
            new = dict(lp, shape=0.0 if lin else 1.0)
        cmd = "studio.spotEdit item:{%s} index:%d x:%.5f y:%.5f size:%.5f dir:%.4f tilt:%.4f shape:%s" % (
            foc["id"], foc["index"], new["x"], new["y"], new["size"], new["dir"], new.get("tilt", 0.0),
            "0" if lin else "1")
        flash("Lamp %d: %s" % (foc["index"] + 1, "round" if lin else "gradient"), 1.5)
        QtCore.QTimer.singleShot(0, lambda: (_run(cmd), self.refresh(), self._sync_ramp_focus()))
        return True

    def fx_ring(self, e):
        """0.44.2: centre of the ring (compact display) of a light in label
        coordinates: card centre, else first handle, else centre of the outline."""
        lf = e["lfx"]
        if lf.get("centre"):
            return lf["centre"]
        hs = [h for h in lf["handles"] if h[2] in ("H", "H0")] or lf["handles"]
        if hs:
            return hs[0][:2]
        pts = [q for ln in lf["border"] for q in ln]
        if pts:
            return (sum(q[0] for q in pts) / len(pts), sum(q[1] for q in pts) / len(pts))
        return None

    def _real_handle(self, e, role):
        """0.44.3: handle of a lamp that exists? A luminaire without lamps shows
        in the centre the core of an imagined first lamp ("H0") -- exactly where
        the ring lies in the compact display. Dragging the ring should move the
        light, not create a lamp (found LIVE)."""
        if isinstance(role, str) and len(role) > 1 and role[1:].isdigit():
            return int(role[1:]) < self._lamp_count(e.get("id"))
        return True

    SIZE_ROLES = ("W", "W-", "V", "V-", "Z")

    def show_name(self, sel):
        """0.51.9: show a light's name? (labels)"""
        lab = getattr(self, "labels", LABELS_DEFAULT)
        return lab == "all" or (lab == "selected" and bool(sel))

    def cycle_labels(self):
        lab = getattr(self, "labels", LABELS_DEFAULT)
        self.labels = LABELS[(LABELS.index(lab) + 1) % len(LABELS)] if lab in LABELS else LABELS_DEFAULT
        flash("Labels: %s  (N)" % LABEL_NAMES[self.labels], 1.5)
        self._update()
        return True

    def _normal_role(self, e, role):
        """0.44.4.8: outside lamp mode only the edges/corner and the handles
        of lights without lamps grab (studio lobe, without digit)."""
        role = str(role)
        if role in self.SIZE_ROLES:
            # 0.51.9: size at the line itself (LINE_DRAG) -- no handles
            return not (LINE_DRAG and (e.get("lfx") or {}).get("kind") != "licht")
        return not (len(role) > 1 and role[1:].isdigit())

    def _line_hit(self, e, x, y):
        """0.51.9 (Leonard: "would it be conceivable to drop the handles so you
        can drag the line at any point? It would behave completely calmly
        and move exactly in the direction of the drag across the
        surface"): outline of the selected reflection near the mouse -> drag at
        the edge lying there; the grab point on the line is remembered."""
        if not e.get("sel") or e["lfx"].get("kind") == "licht" or self.grad_hides_handles(e.get("id")):
            return None
        best, bd = None, LINE_PX
        for ln in e["lfx"].get("border") or []:
            for a, b in zip(ln[:-1], ln[1:]):
                q, d = _seg_near((x, y), a, b)
                if d <= bd:
                    best, bd = q, d
        if best is None:
            return None
        from qkCore import handlewarp as HW
        role = HW.edge_role(e["lfx"], best)
        if role is None:
            return None
        self._line_grab = {"at": (x, y), "grab": best, "id": e.get("id")}
        return ("fx", e, role)

    def _line_role(self, e, grab):
        """0.51.10: edge at the grab point from the reflection exactly there (card x/y),
        else None (then the estimate from _line_hit)."""
        try:
            import studio_markerlib as ML                # 0.52.0: missing since 0.51.10 (always the estimate)
            from qkCore import handlewarp as HW
            px = self.to_pixel(*grab, clamp=True)
            rig = modo.Scene().item(e["id"]) if e.get("id") else None
            if px is None or rig is None:
                return None
            c = ML.card_at_px(modo.Scene(), rig, px[0], px[1])
            return HW.role_from_card(*c) if c else None
        except Exception as ex:
            SC.log("Outline drag: %s" % ex)
            return None

    def fx_handle_hit(self, x, y):
        """0.44.2: only the handles of the selected light (for Place).
        0.44.3.3: not while its gradient is open -- then its points apply
        (live: the cross line starts at the edge of the narrow reflection,
        exactly where the size handle sat, and the drag became a handle drag).
        0.44.4.8: lamps only in lamp mode."""
        for e in reversed([e for e in self.fx_label() if e.get("vis") != "lock"]):
            if e["sel"] and not self.grad_hides_handles(e.get("id")):
                if self.lamp_mode:
                    h = self._lamp_hit(x, y, e)
                    if h is not None:
                        return h
                    continue
                for h in e["lfx"]["handles"]:
                    if math.hypot(h[0] - x, h[1] - y) <= HANDLE_PX and self._normal_role(e, h[2]):
                        return ("fx", e, h[2])
                if LINE_DRAG:
                    h = self._line_hit(e, x, y)              # 0.51.9: also with Place
                    if h is not None:
                        return h
        return None

    def _fx_hit(self, x, y):
        QtCore, QtGui, QtWidgets = self._qt()
        fl = [e for e in self.fx_label() if e.get("vis") != "lock"]

        def inside(e):
            path = QtGui.QPainterPath()
            for ln in (e["lfx"].get("area") or e["lfx"]["border"]):   # 0.38: closed shape
                if len(ln) > 2:
                    path.addPolygon(QtGui.QPolygonF([QtCore.QPointF(*q) for q in ln]))
                    path.closeSubpath()
            return path.contains(QtCore.QPointF(x, y))
        if self.lamp_mode:
            # 0.44.4.8: lamp mode -- only the lamps of the selected light; in
            # its reflection nothing else (double-click = new lamp)
            for e in reversed(fl):
                if e["sel"] and e["lfx"].get("kind") != "licht":
                    h = self._lamp_hit(x, y, e)
                    if h is not None:
                        return h
            for e in reversed(fl):
                if e["sel"] and e["lfx"].get("kind") != "licht" and inside(e):
                    return ("fxlamps", e, None)
        else:
            for e in reversed(fl):
                if e["sel"]:
                    for h in e["lfx"]["handles"]:
                        if math.hypot(h[0] - x, h[1] - y) <= HANDLE_PX and self._normal_role(e, h[2]):
                            return ("fx", e, h[2])
            if LINE_DRAG:
                for e in reversed(fl):
                    h = self._line_hit(e, x, y)
                    if h is not None:
                        return h
            # light pool (illuminate): move at the ring as before
            for e in reversed(fl):
                if e["sel"] and e["lfx"].get("kind") == "licht":
                    c = self.fx_ring(e)
                    if c is not None and math.hypot(c[0] - x, c[1] - y) <= RING_PX + 4:
                        return ("fxmove", e, "move")
            for e in reversed(fl):
                for ln in e["lfx"]["border"] + (e["lfx"]["core"] if e["lfx"].get("kind") == "licht" else []):
                    for a, b in zip(ln[:-1], ln[1:]):
                        if _seg_dist((x, y), a, b) <= 4.0:
                            return ("fxmove", e, "move") if e["sel"] else ("fxsel", e, None)
            for e in reversed(fl):
                if e["sel"] and e["lfx"].get("kind") != "licht" and inside(e):
                    return ("fxmove", e, "move")
        # 0.39.1: a click into another light's reflection selects it (instead of
        # creating a new one)
        for e in reversed(fl):
            if not e["sel"] and e["lfx"].get("kind") != "licht" and e["lfx"].get("area") and inside(e):
                return ("fxsel", e, None)
        return None

    def scrims_label(self):
        """0.39.3: scrim rectangles in label coordinates."""
        if self.data is None or not self.scrim_mode():
            return []
        def build(m):
            if m is None:
                return []
            out = []
            for S in self.data.get("scrims", []):
                q = dict(S)
                q["lc"] = [m(a[0], a[1]) for a in S["corners"]]
                q["le"] = {k: m(a[0], a[1]) for k, a in S["edges"].items()}
                q["llamps"] = [dict(Lp, lc=m(*Lp["centre"]), lring=[m(*a) for a in Lp["ring"]],
                                    louter=[m(*a) for a in Lp["outer"]],
                                    lt=m(*Lp["tiltp"]) if Lp.get("tiltp") else None,
                                    # 0.44.4.7: symmetric lamp -- two straight lines per line
                                    lparts=[[m(*a) for a in ln] for ln in (Lp.get("ring_parts") or [])],
                                    lparts_o=[[m(*a) for a in ln] for ln in (Lp.get("outer_parts") or [])])
                               for Lp in S.get("lamps", [])]
                c = S["corners"]
                q["lmove"] = m(sum(a[0] for a in c) / 4.0, sum(a[1] for a in c) / 4.0)
                q["lflags"] = [dict(F, lc=m(*F["centre"]), lring=[m(*a) for a in F["ring"]],
                                    louter=[m(*a) for a in F["outer"]]) for F in S.get("flags", [])]
                out.append(q)
            return out
        return self._label_cache("scrims", build)

    def _scrim_hit(self, x, y):
        """0.39.3: corner/edge/inside of a scrim rectangle."""
        QtCore, QtGui, QtWidgets = self._qt()
        ss = [S for S in self.scrims_label() if S.get("vis") != "lock"]

        def inside(S):
            return QtGui.QPolygonF([QtCore.QPointF(*q) for q in S["lc"]]).containsPoint(
                QtCore.QPointF(x, y), QtCore.Qt.OddEvenFill)
        for S in reversed(ss):                           # 0.39.4: lamps in the selected scrim
            if not S["sel"]:
                continue
            for Lp in reversed(S.get("llamps", [])):         # 0.40.7: direction handle
                if Lp.get("lt") and math.hypot(Lp["lt"][0] - x, Lp["lt"][1] - y) <= HANDLE_PX:
                    return ("lamptilt", S, Lp["idx"])
            for Lp in reversed(S.get("llamps", [])):
                if math.hypot(Lp["lc"][0] - x, Lp["lc"][1] - y) <= HANDLE_PX:
                    return ("lamp", S, Lp["idx"])
            for Lp in reversed(S.get("llamps", [])):
                r = Lp["lring"]
                if any(_seg_dist((x, y), a, b) <= 5.0 for a, b in zip(r[:-1], r[1:])):
                    return ("lampsize", S, Lp["idx"])
            for Lp in reversed(S.get("llamps", [])):          # 0.40: outer circle
                r = Lp["louter"]
                if any(_seg_dist((x, y), a, b) <= 5.0 for a, b in zip(r[:-1], r[1:])):
                    return ("lampsoft", S, Lp["idx"])
            for F in reversed(S.get("lflags", [])):           # 0.40.1: Flags
                if math.hypot(F["lc"][0] - x, F["lc"][1] - y) <= HANDLE_PX:
                    return ("flag", S, F["idx"])
            for key, kind in (("lring", "flagsize"), ("louter", "flagsoft")):
                for F in reversed(S.get("lflags", [])):
                    r = F[key]
                    if any(_seg_dist((x, y), a, b) <= 5.0 for a, b in zip(r[:-1], r[1:])):
                        return (kind, S, F["idx"])
        for S in reversed(ss):
            if not S["sel"]:
                continue
            mv = S.get("lmove")                               # 0.40.7: move handle
            if mv and math.hypot(mv[0] - x, mv[1] - y) <= HANDLE_PX:
                return ("scrim", S, "movec")
            for i, q in enumerate(S["lc"]):
                if math.hypot(q[0] - x, q[1] - y) <= HANDLE_PX:
                    return ("scrim", S, "c%d" % i)
            for k, q in S["le"].items():
                if math.hypot(q[0] - x, q[1] - y) <= HANDLE_PX:
                    return ("scrim", S, k)
            c = S["lc"]
            for k, (a, b) in (("v0", (c[0], c[1])), ("u1", (c[1], c[2])),
                              ("v1", (c[2], c[3])), ("u0", (c[3], c[0]))):
                if _seg_dist((x, y), a, b) <= 5.0:
                    return ("scrim", S, k)
        # 0.40: the edge of an unselected scrim selects it -- even if it
        # lies inside the selected one (scrims behind scrims)
        for S in reversed(ss):
            if S["sel"]:
                continue
            c = S["lc"]
            if any(_seg_dist((x, y), c[i], c[(i + 1) % 4]) <= 5.0 for i in range(4)):
                return ("scrimsel", S, None)
        for S in reversed(ss):
            if S["sel"] and inside(S):
                return ("scrim", S, "move")
        for S in reversed(ss):
            if not S["sel"] and inside(S):
                return ("scrimsel", S, None)
        return None

    def _scrim_cycle(self, x, y):
        """0.40: Alt+click -- cycle to the next scrim under the mouse."""
        QtCore, QtGui, QtWidgets = self._qt()
        ss = [S for S in self.scrims_label() if S.get("vis") != "lock"]
        cand = []
        for S in reversed(ss):
            c = S["lc"]
            if QtGui.QPolygonF([QtCore.QPointF(*q) for q in c]).containsPoint(
                    QtCore.QPointF(x, y), QtCore.Qt.OddEvenFill) or \
                    any(_seg_dist((x, y), c[i], c[(i + 1) % 4]) <= 5.0 for i in range(4)):
                cand.append(S)
        if not cand:
            return None
        i = next((k for k, S in enumerate(cand) if S["sel"]), -1)
        S = cand[(i + 1) % len(cand)]
        flash("Scrim %d of %d here: %s" % ((i + 1) % len(cand) + 1, len(cand), S.get("name", "")), 1.5)
        return ("scrimsel", S, None)

    def _selected_scrim(self):
        """0.40.1: Is the selected light a scrim (with a remembered plane)?"""
        try:
            import studio_markerlib as ML
            for it in modo.Scene().selected:
                if SC.has_scrim_plane(it):
                    return True
        except Exception:
            pass
        return False

    def _reaim_cards(self, cards):
        """0.40.5: flags follow their light -- after a light move (not
        during a drag) re-aim the card, only once per light state."""
        if self.g is not None:
            return
        sent = self.__dict__.setdefault("_reaim_sent", {})
        for C in cards:
            st = C.get("stale")
            if not st or sent.get(C["id"]) == st:
                continue
            sent[C["id"]] = st
            cmd = "studio.flagCard op:reaim item:{%s}" % C["id"]
            QtCore, QtGui, QtWidgets = self._qt()
            QtCore.QTimer.singleShot(0, lambda c=cmd: (_run(c), self.refresh()))

    def _warn_cards(self, cards):
        """0.44.3.10: message when a flag (new or moved) lies outside the
        light of its spot -- there it casts no shadow."""
        prev = getattr(self, "_card_lit", None)
        now = {C["id"]: C.get("lit") for C in cards}
        if prev is not None:
            for C in cards:
                lit = C.get("lit")
                was = prev.get(C["id"])
                if lit is not None and lit < 0.5 and (was is None or was >= 0.5):
                    flash("%s lies outside the light of its spot – it casts no shadow there" % C.get("name", "Flag"),
                          3.5)
                    break
        self._card_lit = now

    def cards_label(self):
        """0.40.4: flags (shadow rectangle + card) in label coordinates."""
        if self.data is None or self.quiet_mode():
            return []

        def build(m):
            if m is None:
                return []
            out = []
            for C in self.data.get("cards", []):
                q = dict(C)
                q["lc"] = [m(*a) for a in C["corners"]]
                q["le"] = {k: m(*a) for k, a in C["edges"].items()}
                q["lk"] = [m(*a) for a in C["card"]]
                out.append(q)
            return out
        return self._label_cache("cards", build)

    # ------------------------------------------------------------ light symbols (0.44.3.9)
    def marks_label(self):
        """Light symbols in label coordinates; symbols at the same spot
        (several lights placed on one point) staggered vertically."""
        if self.data is None or not self.show:
            return []

        def build(m):
            if m is None:
                return []
            out = []
            for M in self.data.get("marks", []):
                x, y = m(*M["at"])
                k = 0
                while k < 12 and any(math.hypot(x - o["lc"][0], y - o["lc"][1]) < MARK_STACK_PX for o in out):
                    y += MARK_STACK_PX
                    k += 1
                out.append(dict(M, lc=(x, y)))
            return out
        return self._label_cache("marks", build)

    def _full_graphics_ids(self):
        d = self.data or {}
        ids = set(e["id"] for e in d.get("fx", []))
        ids.update(L["id"] for L in d.get("lights", []) if L.get("sel"))
        return ids

    def marks_shown(self):
        """Which symbols are shown: Select -- the unselected lights
        (click selects; a selected one shows ring, handles and info line, else
        also its symbol); Flag -- only the selected ones, instead of their graphics."""
        if self.brush not in ("zeiger", "flag"):
            return []
        ms = self.marks_label()
        if self.brush == "flag":
            return [M for M in ms if M["sel"]]
        full = self._full_graphics_ids()
        return [M for M in ms if not M["sel"] or M["id"] not in full]

    def mark_hit(self, x, y):
        """("mark", symbol, -1) under (x, y) -- only in the Select tool."""
        if self.brush != "zeiger":
            return None
        boxes = getattr(self, "mark_boxes", None) or {}
        for M in reversed(self.marks_shown()):
            if M.get("vis") == "lock":
                continue
            c = M["lc"]
            if math.hypot(c[0] - x, c[1] - y) <= MARK_HIT_PX:
                return ("mark", M, -1)
            r = boxes.get(M["id"])
            if r is not None and r[0] <= x <= r[0] + r[2] and r[1] - 2 <= y <= r[1] + r[3] + 2:
                return ("mark", M, -1)
        return None

    # ------------------------------------------------------------ softness per flag (0.44.3.9)
    def card_soft_hit(self, x, y):
        """Flag (label data) whose line "soft xx %" lies under (x, y)."""
        if self.brush != "flag":
            return None
        boxes = getattr(self, "card_boxes", None) or {}
        for C in reversed(self.cards_label()):
            r = boxes.get(C["id"])
            if r is not None and r[0] - 2 <= x <= r[0] + r[2] + 2 and r[1] - 2 <= y <= r[1] + r[3] + 2:
                return C
        return None

    def card_soft_cmd(self, C, k):
        """(command, new softness) for k steps softer (k < 0 harder) -- via
        studio.flagCard op:shift (distance t), or (None, hint)."""
        from qkCore import flagcard as FC
        t0 = float(C.get("t", 0.5))
        soft = C.get("soft")
        if soft is None or not C.get("size") or not C.get("emitter"):
            dt = -0.04 * k                                   # without sizes: in t as before
            t1 = min(max(t0 + dt, FC.T_MIN), FC.T_MAX)
        else:
            t1 = FC.t_for_soft(soft * FC.SOFT_STEP ** k, C["size"], C["emitter"])
        if abs(t1 - t0) < 1e-4:
            return None, ("As hard as this light allows – the flag is at the product (a smaller or "
                          "farther light gives harder edges)" if k < 0 else "As soft as it gets – the flag is at the light")
        new = FC.soft_of(t1, C["size"], C["emitter"]) if soft is not None else None
        return "studio.flagCard op:shift item:{%s} v:%.5f" % (C["id"], t1 - t0), new

    def card_soft_display(self, C):
        """Softness for display (the preview while dragging)."""
        from qkCore import flagcard as FC
        from qkCore import infofield as IF
        g = self.g
        soft = C.get("soft")
        if soft is not None and g is not None and g.get("mode") == "cardsoft" and g["L"]["id"] == C["id"]:
            k = IF.steps(g["b"][0] - g["a"][0])
            t1 = FC.t_for_soft(soft * FC.SOFT_STEP ** k, C["size"], C["emitter"])
            soft = FC.soft_of(t1, C["size"], C["emitter"])
        return soft

    def _card_hit(self, x, y):
        QtCore, QtGui, QtWidgets = self._qt()
        cs = self.cards_label()

        def inside(C):
            return QtGui.QPolygonF([QtCore.QPointF(*q) for q in C["lc"]]).containsPoint(
                QtCore.QPointF(x, y), QtCore.Qt.OddEvenFill)
        for C in reversed(cs):
            if not C["sel"]:
                continue
            for i, q in enumerate(C["lc"]):
                if math.hypot(q[0] - x, q[1] - y) <= HANDLE_PX:
                    return ("card", C, "c%d" % i)
            for k, q in C["le"].items():
                if math.hypot(q[0] - x, q[1] - y) <= HANDLE_PX:
                    return ("card", C, k)
            c = C["lc"]
            if not C.get("poly") and len(c) == 4:        # 0.44.3.6: polygon has no edge handles
                for k, (a, b) in (("v0", (c[0], c[1])), ("u1", (c[1], c[2])),
                                  ("v1", (c[2], c[3])), ("u0", (c[3], c[0]))):
                    if _seg_dist((x, y), a, b) <= 5.0:
                        return ("card", C, k)
            if inside(C):
                return ("card", C, "move")
        for C in reversed(cs):
            if not C["sel"] and inside(C):
                return ("cardsel", C, None)
        return None

    # ------------------------------------------------------------ flag polygon (0.44.3.6)
    def _flag_poly_click(self, rid, px, ov):
        """Add a point to the open flag polygon (or start a new one); a click on
        the first point closes it (from 3 points)."""
        from qkCore import flagcard as FC
        fp = self.flag_poly
        if fp is None or fp.get("rid") != rid:
            self.flag_poly = {"rid": rid, "pts": [tuple(px)]}
            flash("Flag polygon: click the next points · double-click, Enter or the first point: done", 3.0)
            self._update()
            return
        pts = fp["pts"]
        m = self._mapper()
        if len(pts) >= 3 and m is not None:
            q = m(*pts[0])
            if math.hypot(q[0] - ov[0], q[1] - ov[1]) <= HANDLE_PX + 2:
                self.close_flag_poly()
                return
        if pts and math.hypot(pts[-1][0] - px[0], pts[-1][1] - px[1]) < 2:
            return                                           # the same point (double-click)
        if len(pts) >= FC.POLY_MAX_POINTS:
            flash("At most %d points" % FC.POLY_MAX_POINTS, 2.0)
            return
        pts.append(tuple(px))
        self._update()

    def close_flag_poly(self):
        """Turn the open flag polygon into a card (one undo step)."""
        QtCore, QtGui, QtWidgets = self._qt()
        from qkCore import flagcard as FC
        fp, self.flag_poly = self.flag_poly, None
        self._update()
        if fp is None:
            return False
        pts = fp["pts"]
        if not FC.poly_ok([(float(x), float(y)) for x, y in pts]):
            flash("A flag polygon needs at least 3 points around an area", 2.5)
            return True
        cmd = 'studio.flagCard op:addpoly pts:"%s"' % ";".join("%d,%d" % (x, y) for x, y in pts)
        QtCore.QTimer.singleShot(0, lambda: (_run(cmd), self.refresh()))
        return True

    def flag_poly_back(self):
        """Backspace: remove the last point (no point left = polygon closed)."""
        fp = self.flag_poly
        if fp is None:
            return False
        if fp["pts"]:
            fp["pts"].pop()
        if not fp["pts"]:
            self.flag_poly = None
            flash("Flag polygon cancelled", 1.0)
        self._update()
        return True

    def flag_poly_label(self):
        """Points of the open polygon in overlay coordinates (or None)."""
        fp = self.flag_poly
        m = self._mapper()
        if fp is None or m is None:
            return None
        return [m(*q) for q in fp["pts"]]

    def _selected_rig(self):
        """(id, is_scrim) of the selected light or (None, False)."""
        try:
            import studio_markerlib as ML
            for it in modo.Scene().selected:
                if SC.read_tag(it, SC.TAG_ROLE) == "rig":
                    return it.id, SC.has_scrim_plane(it)
        except Exception:
            pass
        return None, False

    def bg_menu(self, gpos):
        """0.40.3: right-click in backdrop mode -- as with an Octane
        emitter, choose whether the backdrop also reflects or illuminates."""
        QtCore, QtGui, QtWidgets = self._qt()
        try:
            import studio_bglib as BG
            spec, light = BG.visibility(modo.Scene())
        except Exception:
            spec, light = False, False
        m = QtWidgets.QMenu()
        a1 = m.addAction("Visible in Reflections (Specular)")
        a1.setCheckable(True)
        a1.setChecked(spec)
        a2 = m.addAction("Lights the Product (Illumination)")
        a2.setCheckable(True)
        a2.setChecked(light)
        m.addSeparator()
        a3 = m.addAction("Camera Only")
        r = m.exec(gpos)
        if r is a1:
            _run("studio.bgVisibility specular:%s" % ("false" if spec else "true"))
        elif r is a2:
            _run("studio.bgVisibility light:%s" % ("false" if light else "true"))
        elif r is a3:
            _run("studio.bgVisibility specular:false light:false")
        self.refresh()

    def _level_txt(self, rid):
        """' (8 · +3.0 EV)' for the hover -- cached per data state."""
        c = self.__dict__.setdefault("_lvl_cache", {})
        k = (rid, id(self.data))
        if k not in c:
            try:
                I = SC._f(modo.Scene().item(rid), "slIntensity", 0.0)
                c.clear()
                c[k] = " (%s)" % ("off" if I <= 0 else "%.4g · %+.1f EV" % (I, math.log2(I)))
            except Exception:
                c[k] = ""
        return c[k]

    def bg_mode(self):
        """0.40.2: backdrop mode -- light spots on the visible backdrop
        (plane in the camera image), camera only."""
        return self.brush == "hg"

    def quiet_mode(self):
        """Modes in which lamp handles, direction ball and gloss lines rest."""
        return self.brush in ("scrim", "hg")

    def _frame(self, px, py):
        """Kit pixels -> image frame (x -1 left .. 1 right, y -1 bottom .. 1 top)."""
        W, H = (self.data or {}).get("res", (1.0, 1.0))
        return (px + 0.5) / W * 2.0 - 1.0, 1.0 - (py + 0.5) / H * 2.0

    def _frame_pix(self, x, y):
        W, H = (self.data or {}).get("res", (1.0, 1.0))
        return (x + 1.0) * 0.5 * W - 0.5, (1.0 - y) * 0.5 * H - 0.5

    def bg_label(self):
        """0.40.2: backdrop spots in label coordinates (circle 50 %, outer 10 %)."""
        if self.data is None or not self.bg_mode():
            return None

        def build(m):
            if m is None:
                return None
            out = []
            for i, sp in enumerate(self.data.get("bgspots", [])):
                x, y = float(sp.get("x", 0.0)), float(sp.get("y", 0.0))
                r1 = float(sp.get("size", 0.5))
                r2 = r1 * float(sp.get("soft", 2.0))
                ring = lambda r: [m(*self._frame_pix(x + r * math.cos(2 * math.pi * k / 48),
                                                     y + r * math.sin(2 * math.pi * k / 48))) for k in range(49)]
                tl = max(0.0, min(80.0, float(sp.get("tilt", 0.0))))      # 0.40.9: direction handle
                dd = 0.25 + 0.75 * tl / 80.0
                da = math.radians(float(sp.get("dir", 90.0)))
                out.append({"idx": i, "x": x, "y": y, "size": r1, "soft": float(sp.get("soft", 2.0)),
                            "tilt": tl, "dir": float(sp.get("dir", 90.0)),
                            "gain": float(sp.get("gain", 1.0)), "lc": m(*self._frame_pix(x, y)),
                            "lt": m(*self._frame_pix(x + dd * math.cos(da), y + dd * math.sin(da))),
                            "lring": ring(r1), "louter": ring(r2)})
            W, H = self.data.get("res", (1.0, 1.0))
            frame = [m(-0.5, -0.5), m(W - 0.5, -0.5), m(W - 0.5, H - 0.5), m(-0.5, H - 0.5)]
            return {"id": "bg", "name": "Backdrop", "spots": out, "frame": frame}
        return self._label_cache("bg", build)

    def _bg_hit(self, x, y):
        B = self.bg_label()
        if B is None:
            return None
        for F in reversed(B["spots"]):
            if math.hypot(F["lt"][0] - x, F["lt"][1] - y) <= HANDLE_PX:
                return ("bgtilt", B, F["idx"])                # 0.40.9
        for F in reversed(B["spots"]):
            if math.hypot(F["lc"][0] - x, F["lc"][1] - y) <= HANDLE_PX:
                return ("bg", B, F["idx"])
        for key, kind in (("lring", "bgsize"), ("louter", "bgsoft")):
            for F in reversed(B["spots"]):
                r = F[key]
                if any(_seg_dist((x, y), a, b) <= 5.0 for a, b in zip(r[:-1], r[1:])):
                    return (kind, B, F["idx"])
        return None

    def scrim_mode(self):
        """0.39.2: scrim mode -- edit scrims (reflections) only; lamp
        handles, strokes and direction ball are hidden and not grabbable."""
        return self.brush == "scrim"

    def hit(self, x, y):
        if self.bg_mode():
            return self._bg_hit(x, y)
        if self.scrim_mode():
            h = self._scrim_hit(x, y)
            if h is None and self.scrim_depth:
                h = self._fx_hit(x, y)
            return h
        if self.brush == "flag":                          # 0.44.3.9: Flag shows only flags
            return self._card_hit(x, y)
        b = self.ball()
        if b is not None and math.hypot(x - b[1], y - b[2]) <= RING * BALL_R:
            return ("aim", b[0], -1)
        lights = [L for L in reversed(self.lights_label()) if L.get("vis") != "lock"]
        # 0.44.3.9 / 0.55.0: unselected lights only as a symbol (in every tool,
        # they are also drawn only that way)
        lights = [L for L in lights if L.get("sel")]
        for L in lights:
            for i, h in enumerate(L["lhandles"]):
                if L.get("loval") and h[2] not in SPOT_ROLES:
                    continue                              # 0.55.0: the spot's ◆ ■ ○ are gone
                if math.hypot(h[0] - x, h[1] - y) <= HANDLE_PX:
                    return ("handle", L, i)
        for L in lights:
            pts = [p[:2] for p in L["lpts"]] or [h[:2] for h in L["lhandles"]]
            foot = (L.get("loval") or {}).get("foot")
            if foot and foot.get("outer"):
                # 0.55.0: on a spot the real edge of the pool grabs (moves it)
                for seg in foot["outer"]:
                    for a, b in zip(seg[:-1], seg[1:]):
                        if _seg_dist((x, y), a[:2], b[:2]) <= STROKE_PX:
                            return ("stroke", L, -1)
                continue
            if len(pts) >= 2:
                for a, b in zip(pts[:-1], pts[1:]):
                    if _seg_dist((x, y), a, b) <= STROKE_PX:
                        return ("stroke", L, -1)
            if L.get("kind") == "spot" and len(L["lhandles"]) == 2:
                c, e = L["lhandles"][0], L["lhandles"][1]
                if abs(math.hypot(x - c[0], y - c[1]) - math.hypot(e[0] - c[0], e[1] - c[1])) <= STROKE_PX:
                    return ("handle", L, 1)
        h = self._card_hit(x, y)                          # 0.40.4: flags
        if h is not None:
            return h
        h = self._fx_hit(x, y)
        if h is None:
            h = self.mark_hit(x, y)                       # 0.44.3.9: symbol of a light
        return h

    # ------------------------------------------------------------ Gestures
    def press(self, x, y, mods, info=True):
        if self.shape is not None:                       # 0.52.0: wheel shape goes to Octane first
            self.shape_commit()
        return self._press(x, y, mods, info)

    def _press(self, x, y, mods, info=True):
        QtCore, QtGui, QtWidgets = self._qt()
        if self.brush == "area" and mods & QtCore.Qt.ShiftModifier and self.pv is not None \
                and not self.pv.poly and self.on_product(x, y):
            # 0.53.0: Shift+drag in Area = rectangle (scrim, formerly its own tool)
            self.pv.poly_on = False
            self.brush, self.tool_back = "scrim", "area"
            mods = mods & ~QtCore.Qt.ShiftModifier
        if self.brush in PV_TOOLS and self.pv is not None:  # 0.51.0: paint light
            self.pv.press(x, y, mods)
            return
        ih = self.info_hit(x, y) if info else None      # 0.44.3.4: info field of the selected light
        if ih is not None:
            v = self.light_values(ih[0])
            if v is not None:
                self.g = {"mode": "info", "L": {"id": ih[0]}, "idx": ih[1], "a": (x, y), "b": (x, y),
                          "trail": [(x, y)], "mods": mods, "info0": dict(v)}
                self._update()
                return
        if self.brush in ("place", "zeiger") and not (mods & (QtCore.Qt.ShiftModifier | QtCore.Qt.AltModifier)):
            k = self.grad_handle_hit(x, y)               # 0.44.3.2: move A, B, width
            if k is not None:
                if self.brush == "zeiger":               # 0.55.0: also in the Light tool
                    self.brush, self.tool_back = "place", "zeiger"
                self.g = {"mode": "gradpt", "key": k, "L": None, "idx": -1, "a": (x, y), "b": (x, y),
                          "trail": [(x, y)], "mods": mods}
                self._update()
                return
        # 0.39.1: in EVERY tool, hit existing lights first -- a click into
        # a light's reflection selects/moves it and creates nothing new.
        # Shift forces a new light (as before).
        # 0.44.1.2: Place always places -- also into the effect of the selected
        # light (self-test: a click there became "move light" and did nothing)
        h = None if (mods & QtCore.Qt.ShiftModifier) or self.brush in ("wurf", "place", "flag") else self.hit(x, y)
        if h is None and self.brush == "zeiger":
            h = self.mark_hit(x, y)                      # 0.44.3.9: Shift+click = add
        if self.brush == "flag" and not self.flag_poly:
            cs = self.card_soft_hit(x, y)                # 0.44.3.9: softness of this flag
            if cs is not None:
                self.g = {"mode": "cardsoft", "L": cs, "idx": -1, "a": (x, y), "b": (x, y),
                          "trail": [(x, y)], "mods": mods}
                self._update()
                return
        if self.brush == "place" and not (mods & QtCore.Qt.ShiftModifier):
            h = self.fx_handle_hit(x, y)                 # 0.44.2: size/lamp handles also work here
        if self.brush == "flag" and not (mods & QtCore.Qt.ShiftModifier):
            # 0.44.3.6: Flag draws -- grabs only flags (not the light in its
            # effect), nothing while a polygon is open
            h = None if self.flag_poly else self._card_hit(x, y)
        if self.scrim_mode() and mods & QtCore.Qt.ShiftModifier:
            hs = self.hit(x, y)                          # 0.40.7: Shift+drag in scrim = move
            if hs is not None and hs[0] == "scrim" and hs[2] in ("move", "movec"):
                h = hs
        if self.scrim_mode() and mods & QtCore.Qt.AltModifier:
            h = self._scrim_cycle(x, y)                  # 0.40: next scrim underneath
        light_new = False
        if LIGHT_TOOL and self.brush == "zeiger" and self.light_grad_open() \
                and not (mods & (QtCore.Qt.ShiftModifier | QtCore.Qt.AltModifier)) \
                and (h is None or (h[1] or {}).get("id") == self.grad_edit.get("id")) and self.on_product(x, y):
            # 0.55.0 (Leonard: "drag out two strokes, height and width"): while the
            # gradient is open, a drag on the product belongs to it -- across it =
            # width, otherwise a new gradient for the same light (also in its reflection)
            h = None
        if LIGHT_TOOL and self.brush == "zeiger" and not self.lamp_mode and self.light_method == "shadow" \
                and not (mods & (QtCore.Qt.ShiftModifier | QtCore.Qt.AltModifier)) \
                and (h is None or h[0] == "fxmove") and self._place_target() and self.on_product(x, y):
            # 0.53.1 (Leonard: "the shadow tool doesn't seem to work"): with a
            # selected light Shadow is the old tool -- click: the product's shadow
            # falls there; drag: from the edge that casts it to where
            # it should land. Also in its own highlight (the click often landed there).
            self.brush, self.tool_back = "wurf", "zeiger"
            h = None
        if LIGHT_TOOL and self.brush == "zeiger" and not self.lamp_mode and \
                (h is None or (mods & QtCore.Qt.ShiftModifier and h[0] != "mark")) and self.on_product(x, y):
            # 0.53.0 Light tool: click on the product = selected light goes there
            # (none selected or Shift: new), method R/I/P/K/W; beside it: deselect
            self.brush = "spot" if self.light_method == "pool" else "place"
            self.tool_back = "zeiger"
            light_new, h = True, None
        self.g = {"mode": h[0] if h else "brush", "L": h[1] if h else None,
                  "idx": h[2] if h else -1, "a": (x, y), "b": (x, y),
                  "trail": [(x, y)], "mods": mods}
        if light_new and self.brush == "place" and self.light_method != "reflect":
            self.g["click_only"] = True                  # 0.55.0: only Reflect drags (two lines)
        if h is None and self.brush == "spot":
            self.g["spot0"] = self._spot_start(x, y)
        if h and h[1].get("loval") and h[0] in ("handle", "stroke"):
            self.g["oval"] = True
            self.g["role"] = h[1]["lhandles"][h[2]][2] if h[0] == "handle" else "C"
        if h and h[0] in ("fx", "fxmove"):                  # 0.44.3: exact start point (Esc)
            try:
                if h[0] == "fxmove":
                    self.g["p0"] = tuple(self.fx_ring(h[1]))
                elif self.lamp_mode and str(h[2])[1:].isdigit():
                    # 0.44.4.8: lamp symbol -- center/foot point (H), tip (A/D), edge (K)
                    i_ = int(str(h[2])[1:])
                    d_ = next((d for d in self._lamp_syms(h[1]) if d["i"] == i_), {})
                    if str(h[2])[0] == "H" and (mods & QtCore.Qt.AltModifier) and d_.get("shape", 0.0) < 0.5:
                        # Alt+drag in the circle = tilt (directional lamp): drags the diamond along
                        self.g["idx"] = "T%d" % i_
                        flash("Tilt: drag in the direction the lamp should point", 1.2)
                    q_ = {"H": d_.get("c"), "A": d_.get("tip"),
                          "T": d_.get("diamond") or d_.get("c")}.get(str(self.g["idx"])[0])
                    self.g["p0"] = tuple(q_) if q_ else (x, y)
                    self.set_lamp_focus(h[1]["id"], i_)
                else:
                    lg = getattr(self, "_line_grab", None) or {}
                    if lg.get("at") == (x, y) and lg.get("id") == h[1].get("id") and h[2] in self.SIZE_ROLES:
                        self.g["grab"] = self.g["p0"] = tuple(lg["grab"])     # 0.51.9: on the line
                        self.g["line"] = True                    # 0.51.10: without side handles
                        role = self._line_role(h[1], lg["grab"])
                        if role:
                            self.g["idx"] = role
                    else:
                        hp = next(q for q in h[1]["lfx"]["handles"] if q[2] == h[2])
                        self.g["p0"] = (hp[0], hp[1])
            except Exception:
                pass
        self._update()

    def move(self, x, y):
        g = self.g
        if g is None:
            return
        if g.get("mode") == "paint" and self.pv is not None:   # 0.51.0
            self.pv.move(x, y)
            return
        g["b"] = (x, y)
        self._perf_add(g, "mouse")
        if g.get("click_only"):                                      # 0.53.0: Light places by click
            self._update()
            return
        if g["mode"] in ("mark", "cardsoft"):                        # 0.44.3.9
            self._update()
            return
        if g["mode"] == "info":                                      # 0.44.3.4
            from qkCore import infofield as IF
            if g["idx"] in IF.VALUE_KEYS and self._live_ok(g):
                self._live_schedule()
            self._update()
            return
        if g["mode"] in ("lamp", "lampsize", "lampgain", "lampsoft", "lamptilt", "flag", "flagsize", "flagsoft",
                         "bg", "bgsize", "bgsoft", "bgtilt") or (g["mode"] == "brush" and self.bg_mode()):
            self._update()
            return
        if g["mode"] == "card":                                      # 0.40.4: flag shadow live
            try:
                import studio_markerlib as ML
                pa, pb = self.to_pixel(*g["a"], clamp=True), self.to_pixel(x, y, clamp=True)
                scene = modo.Scene()
                pix = ML.card_edit(scene, scene.item(g["L"]["id"]), g["idx"], pa, pb, apply=False) \
                    if pa and pb else None
                g["scrimq"] = (list(pix) + [pix[0]]) if pix and all(q is not None for q in pix) else None
            except Exception:
                g["scrimq"] = None
            self._update()
            return
        if g["mode"] == "scrimsel" and self.brush == "scrim" and \
                not ((g["mods"] or self._qt()[0].Qt.NoModifier) &
                     (self._qt()[0].Qt.ShiftModifier | self._qt()[0].Qt.AltModifier)) and \
                math.hypot(x - g["a"][0], y - g["a"][1]) >= CLICK_PX:
            # 0.44.3.8: dragging draws a new scrim, even if the press started in
            # another, unselected one (click = select). Lights whose
            # reference surface is flat count as a scrim with render geometry -- their
            # rectangle is the reflection on that plane and can cover almost the whole
            # image (self-test: softbox on the bottle, drag on the pedestal front
            # selected it instead of creating a scrim).
            g.update(mode="brush", L=None, idx=-1)
        if g["mode"] == "scrim" and g["idx"] == "move" and not (g["mods"] & self._qt()[0].Qt.ShiftModifier):
            g["gradline"] = True                                     # 0.40.7: drag out gradient
            self._update()
            return
        if g["mode"] == "scrim":                                     # 0.39.3: edit rectangle
            try:
                import studio_markerlib as ML
                pa, pb = self.to_pixel(*g["a"], clamp=True), self.to_pixel(x, y, clamp=True)
                pix = ML.scrim_edit(modo.Scene(), modo.Scene().item(g["L"]["id"]),
                                    "move" if g["idx"] == "movec" else g["idx"],
                                    pa, pb, apply=False) if pa and pb else None
                g["scrimq"] = (list(pix) + [pix[0]]) if pix and all(q is not None for q in pix) else None
            except Exception:
                g["scrimq"] = None
            self._update()
            return
        if g["mode"] == "brush" and self.brush == "scrim":           # 0.39: rectangle live
            try:
                import studio_markerlib as ML
                pa, pb = self.to_pixel(*g["a"]), self.to_pixel(x, y)
                g["scrimq"] = ML.scrim_preview(modo.Scene(), pa, pb) if pa and pb else None
            except Exception:
                g["scrimq"] = None
            self._update()
            return
        if g.get("oval"):
            g["preview"] = self.oval_preview(g)
        elif g.get("spot0") is not None:
            g["preview"] = self.spot_preview(g)
        # 0.32.2: no live apply any more (too sluggish) -- only preview in the image,
        # the light changes on release. 0.32.3: highlight lines are
        # really recomputed (on the image buffer, without the scene).
        if g["mode"] in ("fx", "fxmove", "aim") or g.get("oval") or \
                (g["mode"] == "handle" and g["L"].get("kind") == "licht"):
            self._fx_live_schedule()
        if g["mode"] in ("fx", "fxmove", "aim") and self._live_ok(g):
            self._live_schedule()                        # 0.44.3: light follows the mouse live
        t = g["trail"]
        if math.hypot(x - t[-1][0], y - t[-1][1]) >= 2.0:
            t.append((x, y))
        self._update()

    def edited_points(self, g):
        """New track (label coordinates) for handle/track gestures."""
        L = g["L"]
        dx, dy = g["b"][0] - g["a"][0], g["b"][1] - g["a"][1]
        pts = [h[:2] for h in L["lhandles"]]
        if g["mode"] == "stroke":
            return [(p[0] + dx, p[1] + dy) for p in pts]
        hs = [h[:2] for h in L["lhandles"]]
        i = g["idx"]
        old = hs[i]
        new = (old[0] + dx, old[1] + dy)
        if L.get("kind") == "spot" and i == 0 and len(hs) == 2:
            return [new, (hs[1][0] + dx, hs[1][1] + dy)]     # center drags the edge along
        hs[i] = new
        return hs

    def _fx_live_schedule(self):
        QtCore, QtGui, QtWidgets = self._qt()
        g = self.g
        if g is None or g.get("fx_timer"):
            return
        g["fx_timer"] = True
        QtCore.QTimer.singleShot(FX_LIVE_MS, self._fx_live)

    def _fx_live(self):
        """0.50.0 (A1): compute one preview -- for the mouse position of NOW
        (not the one at scheduling), only after the previous state is drawn
        (otherwise the kit computes images nobody sees), with the light's values
        from the start of the drag (SC.freeze_begin)."""
        g = self.g
        if g is None:
            return
        QtCore, QtGui, QtWidgets = self._qt()
        if g.get("fx_unpainted") and g.get("fx_waited", 0) < FX_PAINT_WAIT:
            g["fx_waited"] = g.get("fx_waited", 0) + 1
            QtCore.QTimer.singleShot(FX_LIVE_MS, self._fx_live)
            return
        g["fx_waited"] = 0
        b0 = g["b"]
        t0 = time.perf_counter()
        if "ftok" not in g:
            _FTOK[0] += 1
            g["ftok"] = _FTOK[0]                         # a new token per drag (not id(g))
        _freeze("begin", g["ftok"])
        try:
            self._fx_live_step()
        finally:
            _freeze("end")
        self._perf_add(g, "calc", time.perf_counter() - t0)
        g["fx_unpainted"] = True
        if self.g is g and g["b"] != b0:                 # the mouse has moved on meanwhile
            self._fx_live_schedule()

    def _foot_live(self, ML, scene, g, ov):
        """Real light pool (cone against the geometry) for the preview."""
        try:
            sol = ML.oval_solve(ov)
            cr = ML.camera_rays(scene)
            ft = ML.footprint_for(scene, cr, sol["S"], sol["T"], sol["alpha"], sol["k"], 48, "preview")
            if ft is None:
                return
            m = self._mapper()
            if m is None:
                return
            f = lambda pts: [m(q[0], q[1]) for q in pts]
            g["foot_l"] = {k: [f(seg) for seg in ft.get(k, [])] for k in ("outer", "inner")}
            if g.get("preview") is not None:
                g["preview"]["foot"] = g["foot_l"]
            self._update()
        except Exception as e:
            SC.log("Light pool preview: %s" % e)

    def _fx_live_step(self):
        g = self.g
        if g is None:
            return
        g["fx_timer"] = False
        try:
            import studio_markerlib as ML
            px = self.to_pixel(*self.fx_target(g), clamp=True)
            if px is None:
                return
            scene = modo.Scene()
            rig = scene.item(g["L"]["id"])
            fx = None
            if g.get("oval") and g.get("ov_new") is not None:
                self._foot_live(ML, scene, g, g["ov_new"])
                return
            if g["mode"] == "aim":
                b = self.ball()
                if b is None:
                    return
                dc = disc_to_dir(g["b"][0] - b[1], g["b"][1] - b[2])
                D = ML.cam_to_world(scene, dc)
                ov = ML.oval_of(rig)
                if ov is not None:                   # Spot: pool rotates/stretches along
                    new = ML.oval_update(scene, ov, "dir", D=D)
                    g["preview"] = self._oval_label(ML.oval_pixels(scene, new))
                    self._foot_live(ML, scene, g, new)
                    return
                fx = ML.fx_preview_illum(scene, rig, D=D)
            elif g["mode"] == "handle":
                hp = g["L"]["lhandles"][g["idx"]]
                q = self.to_pixel(hp[0] + g["b"][0] - g["a"][0], hp[1] + g["b"][1] - g["a"][1], clamp=True)
                h = ML._gb_at(ML.camera_rays(scene), q[0], q[1]) if q else None
                if h is None:
                    return
                fx = ML.fx_preview_illum(scene, rig, hit=h)
            elif self.size_warp(g):
                return                                   # 0.51.5/0.51.6: stretched preview (_fx_preview)
            else:
                what = "move" if g["mode"] == "fxmove" else self._fx_role(g)   # 0.44.4.7: with Alt (*)
                kind = ((g.get("L") or {}).get("lfx") or {}).get("kind")
                st = self.drag_start_px(g)
                try:                                     # 0.50.1: only what gets drawn
                    kw = {"start": st} if st else {}
                    if self.edge_mouse(g):
                        kw["line"] = True                # 0.51.12
                    if what == "move" and self.fx_lock(g):
                        kw["lock"] = self.fx_lock(g)     # 0.53.1
                    fx = ML.fx_preview(scene, rig, what, px[0], px[1], lean=(kind != "licht"),
                                       lamps=bool(self.lamp_mode), **kw)
                except TypeError:
                    fx = ML.fx_preview(scene, rig, what, px[0], px[1])
            if fx is not None:
                m = self._mapper()
                if m is None:
                    return
                f = lambda pts: [m(q[0], q[1]) for q in pts]
                g["fxlive"] = {"border": [f(l) for l in fx["border"]], "core": [f(l) for l in fx["core"]],
                               "tail": [f(l) for l in fx["tail"]],
                               "faint": [f(l) for l in fx.get("faint", [])],
                               "area": [f(l) for l in fx.get("area", [])],
                               "handles": [m(h[0], h[1]) + tuple(h[2:]) for h in fx["handles"]],
                               "lamps": self._map_lamps(fx.get("lamps"), m),          # 0.44.4.8
                               "kind": fx.get("kind"),
                               "glow": self.map_glow(fx.get("glow"), m)}               # 0.52.0
                self._update()
        except Exception as e:
            SC.log("Highlight preview: %s" % e)

    # ------------------------------------------------------------ 0.52.0 highlight and shape via wheel
    @staticmethod
    def map_glow(gl, m):
        """Highlight image (kit pixels) into the render image: corner and steps through the mapping."""
        if not gl or m is None:
            return None
        ox, oy = gl["o"]
        o = m(ox, oy)
        a = m(ox + gl["ux"][0], oy + gl["ux"][1])
        b = m(ox + gl["uy"][0], oy + gl["uy"][1])
        return dict(gl, o=tuple(o), ux=(a[0] - o[0], a[1] - o[1]), uy=(b[0] - o[0], b[1] - o[1]))

    def map_fx(self, fx, m):
        f = lambda pts: [m(q[0], q[1]) for q in pts]
        return {"border": [f(l) for l in fx.get("border", [])], "core": [], "tail": [],
                "faint": [f(l) for l in fx.get("faint", [])], "area": [f(l) for l in fx.get("area", [])],
                "handles": [], "lamps": [], "kind": fx.get("kind"), "glow": self.map_glow(fx.get("glow"), m)}

    def shape_ok(self, rid):
        """Area light the wheel can shape (not an aiming spot)."""
        try:
            if not rid:
                return False
            rig = modo.Scene().item(rid)
            return bool(SC.is_area_rig(rig) and not (SC.target_on(rig) and SC.rig_type(rig) == "spot"))
        except Exception:
            return False

    def _is_area(self, rid):
        """0.54.1: luminaire (not an HDR light on the sphere)?"""
        try:
            return bool(SC.is_area_rig(modo.Scene().item(rid)))
        except Exception:
            return True

    def shape_wheel(self, rid, act, steps):
        """0.52.0: one shape notch on the selected light -- immediately as preview,
        Octane gets the values once the wheel rests SHAPE_REST_MS (one undo step)."""
        QtCore, QtGui, QtWidgets = self._qt()
        from qkCore import gestures as G
        st = self.shape
        if st is not None and st["id"] != rid:
            self.shape_commit()
            st = None
        if st is None:
            rig = modo.Scene().item(rid)
            base = {"size": SC._f(rig, "slSize", 20.0), "stretch": SC._f(rig, "slStretch", 1.0),
                    "rotation": SC._f(rig, "slRotation", 0.0), "hardness": SC._f(rig, "slHardness", 0.35)}
            try:
                eff = SC.effective_values(modo.Scene(), rig)
            except Exception:
                eff = {}
            st = self.shape = {"id": rid, "name": getattr(rig, "name", "Light"), "base": base, "val": dict(base),
                               "eff": eff, "n": 0, "busy": False, "fx": None}
        v = st["val"]
        k = float(steps)
        if act == G.SIZE:
            v["size"] = max(0.5, min(170.0, v["size"] * G.SIZE_FACTOR ** k))
            txt = "size %.1f°" % v["size"]
        elif act == G.STRETCH:
            v["stretch"] = max(0.05, min(20.0, v["stretch"] * G.STRETCH_FACTOR ** k))
            txt = "stretch %.2f" % v["stretch"]
        elif act == G.ROTATION:
            v["rotation"] = ((v["rotation"] + G.ROT_PER_NOTCH * k + 180.0) % 360.0) - 180.0
            txt = "rotation %.0f°" % v["rotation"]
        elif act == G.SOFTNESS:
            v["hardness"] = max(0.0, min(1.0, v["hardness"] - G.HARDNESS_STEP * k))
            txt = "softness %d %%" % round(100.0 * (1.0 - v["hardness"]))
        else:
            return False
        flash("%s: %s" % (st["name"], txt), 1.2)
        st["n"] += 1
        n = st["n"]
        QtCore.QTimer.singleShot(SHAPE_REST_MS, lambda n=n: self.shape_commit(n))
        if not st["busy"]:
            st["busy"] = True
            QtCore.QTimer.singleShot(0, self.shape_preview_step)
        return True

    def shape_over(self, st):
        """Values for the preview (effective values, changed proportionally)."""
        b, v, e = st["base"], st["val"], st.get("eff") or {}
        es = float(e.get("size", b["size"]))
        est = float(e.get("stretch", b["stretch"]))
        er = float(e.get("rotation", b["rotation"]))
        return {"size": es * v["size"] / max(b["size"], 1e-6), "stretch": est * v["stretch"] / max(b["stretch"], 1e-6),
                "rotation": er + (v["rotation"] - b["rotation"])}

    def shape_preview_step(self):
        st = self.shape
        if st is None:
            return
        st["busy"] = False
        try:
            import studio_markerlib as ML
            scene = modo.Scene()
            rig = scene.item(st["id"])
            fx = ML.shape_preview(scene, rig, self.shape_over(st))
            m = self._mapper()
            if fx is not None and m is not None and self.shape is st:
                st["fx"] = self.map_fx(fx, m)
                self._update()
        except Exception as e:
            SC.log("Shape preview: %s" % e)

    def shape_commit(self, n=None):
        """Values to the light (one command, one undo step); n: only if no
        further notch came since."""
        st = self.shape
        if st is None or (n is not None and n != st["n"]):
            return False
        self.shape = None
        b, v = st["base"], st["val"]
        if all(abs(v[k] - b[k]) < 1e-6 for k in b):
            self._update()
            return False
        if st.get("fx"):                                 # until Octane catches up (as after a drag)
            self.ghost = {"id": st["id"], "fxlive": st["fx"], "preview": None,
                          "t": time.time(), "until": time.time() + 3.0}
        _run("studio.octaneShape item:{%s} size:%.5f stretch:%.5f rot:%.4f hard:%.4f"
             % (st["id"], v["size"], v["stretch"], v["rotation"], v["hardness"]))
        self.refresh()
        return True

    # ------------------------------------------------------------ live (0.32.1)
    # While dragging, the change is applied continuously (refire block as with
    # the sliders in the mixer: one undo step, Octane renders live along).
    LIVE_MS = 120

    # ------------------------------------------------------------ Measurement (0.50.0, A6)
    @staticmethod
    def perf_on():
        return perf_option()

    def _perf_add(self, g, key, dt=None):
        """Count what a drag costs: "mouse" (mouse events), "calc"
        (preview computed, seconds), "paint" (overlay drawn, seconds)."""
        if g is None:
            return
        pf = g.get("perf")
        if pf is None:
            pf = g["perf"] = {"t0": time.perf_counter(), "mouse": 0, "calc": [], "paint": []}
        if dt is None:
            pf[key] = pf.get(key, 0) + 1
        else:
            pf[key].append(dt)

    def _perf_end(self, g, how="release"):
        pf = (g or {}).get("perf")
        if not pf:
            return None
        dur = time.perf_counter() - pf["t0"]
        row = perf_row(g.get("mode"), g.get("idx"), dur, pf["mouse"], pf["calc"], pf["paint"], how)
        hist = self.__dict__.setdefault("perf_log", [])
        hist.append(row)
        del hist[:-50]
        if dur >= PERF_MIN_S and (pf["calc"] or pf["mouse"] > 5):
            try:
                if self.perf_on():
                    SC.log(perf_text(row))
            except Exception:
                pass
        return row

    def _live_ok(self, g):
        """0.44.3 (Plan 4.5: the light follows the mouse live): luminaires follow live
        when dragging the ring, a handle or the direction ball (throttled, one
        undo step). HDR lights would have to be re-baked at every step
        and follow on release (as in Light Studio)."""
        if "live_ok" not in g:
            ok = False
            try:
                rid = (g.get("L") or {}).get("id")
                role = str(g.get("idx"))
                lamp = g.get("mode") == "fx" and len(role) > 1 and role[:1] in "HKFTAD" and role[1:].isdigit()
                ok = bool((LIVE_FOLLOW or (LAMP_LIVE and lamp)) and rid and SC.is_area_rig(modo.Scene().item(rid)))
            except Exception:
                ok = False
            g["live_ok"] = ok
        return g["live_ok"]

    def _sel_id(self):
        sel = [L for L in (self.data or {}).get("lights", []) if L.get("sel")]
        if sel:
            return sel[0]["id"]
        return next((e["id"] for e in (self.data or {}).get("fx", []) if e.get("sel")), None)

    def _fx_role(self, g):
        """0.44.2: side handle with Alt = both sides (role with *)."""
        QtCore, QtGui, QtWidgets = self._qt()
        role = str(g["idx"])
        if role in ("W", "V", "W-", "V-", "Z"):                     # 0.44.4.7: corner too
            altbit = _mods_int(QtCore.Qt.AltModifier)        # 0.50.0: also with PySide6 enums from 6.4
            alt = bool(_mods_int(g.get("mods") or 0) & altbit) or \
                bool(_mods_int(QtWidgets.QApplication.keyboardModifiers()) & altbit)
            if alt:
                return role + "*"
        return role

    def size_role(self, g):
        """0.51.6: drag on a size handle (side/corner) of the highlight?"""
        if g is None or g.get("mode") != "fx":
            return False
        from qkCore import handlewarp as HW
        return HW.is_size_role(g.get("idx"))

    def size_warp(self, g):
        """0.51.5: size handle with stretched preview instead of a recomputed
        outline; 0.51.6: on release the light gets the same stretch
        (ML.size_stretch)."""
        if g is not None and g.get("line") and EDGE_MOUSE:
            return False                                 # 0.51.12: really computed (ML.edge_mouse)
        return bool(SIZE_WARP and g is not None and g.get("fx0") is not None and self.size_role(g))

    def edge_mouse(self, g):
        """0.51.12: drag on the line with 'edge to mouse'?"""
        return bool(EDGE_MOUSE and g is not None and g.get("line") and self.size_role(g))

    def drag_start_px(self, g):
        """0.51.6/0.51.7: grab point (pixels) for handles that pull linearly from the mouse path
        (size, lamp direction/tilt/size/falloff), otherwise None.
        The same point where fx_target was at grab time."""
        if g is None or g.get("mode") != "fx":
            return None
        role = str(g.get("idx"))
        lamp = len(role) > 1 and role[:1] in "KFTAD" and role[1:].isdigit()
        if not (lamp or self.size_role(g)):
            return None
        p = self.to_pixel(*self.fx_target(dict(g, b=g["a"])), clamp=True)
        return None if p is None else (int(p[0]), int(p[1]))

    def size_mouse(self, g, fx0):
        """0.51.6: where the dragged handle is now -- its place at grab time
        plus the mouse path (grabbing it at the edge drags it without a jump)."""
        from qkCore import handlewarp as HW
        h0 = HW.handle_of(fx0, g.get("idx"))
        if h0 is None:
            return g["b"]
        return (h0[0] + g["b"][0] - g["a"][0], h0[1] + g["b"][1] - g["a"][1])

    def fx_target(self, g):
        """0.44.4.8: label point a fx drag means. Moving a lamp (H with
        digit): start point of the symbol + mouse path -- grabbing the circle at the edge or
        the line anywhere drags it along instead of letting the center jump to the
        mouse. Otherwise the mouse."""
        role = str(g.get("idx"))
        p0 = g.get("p0")
        if g.get("mode") == "fx" and role[:1] in ("H", "D", "T") and role[1:].isdigit() and p0:
            return (p0[0] + g["b"][0] - g["a"][0], p0[1] + g["b"][1] - g["a"][1])
        if g.get("mode") == "fx" and g.get("grab"):          # 0.51.9: point on the line + mouse path
            q = g["grab"]
            return (q[0] + g["b"][0] - g["a"][0], q[1] + g["b"][1] - g["a"][1])
        return g["b"]

    def live_cmd(self, g):
        """Command for the current state of a gesture (or None)."""
        if g["mode"] == "info":                                      # 0.44.3.4: own path (_info_apply)
            return None
        moved = math.hypot(g["b"][0] - g["a"][0], g["b"][1] - g["a"][1]) >= CLICK_PX
        if g["mode"] == "aim":
            b = self.ball()
            if b is None:
                return None
            d = disc_to_dir(g["b"][0] - b[1], g["b"][1] - b[2])
            return "studio.octaneAim item:{%s} x:%.5f y:%.5f z:%.5f" % (g["L"]["id"], d[0], d[1], d[2])
        if not moved:
            return None
        if g["mode"] in ("fx", "fxmove"):
            pb = self.to_pixel(*self.fx_target(g), clamp=True)
            if pb is None:
                return None
            cmd = "studio.octaneFx item:{%s} what:%s x:%d y:%d" % (
                g["L"]["id"], "move" if g["mode"] == "fxmove" else self._fx_role(g), pb[0], pb[1])
            st = self.drag_start_px(g)                   # 0.51.7: lamp handles linear
            return cmd + (" sx:%d sy:%d" % st if st else "") + self._lock_args(g)
        if g.get("oval"):
            if not g.get("cmd_px"):
                self.oval_preview(g)
            if not g.get("cmd_px"):
                return None
            return "studio.octaneOval item:{%s} what:%s x:%d y:%d front:%s" % (
                g["L"]["id"], g["cmd_role"], g["cmd_px"][0], g["cmd_px"][1],
                "true" if g.get("cmd_front") else "false")
        if g["mode"] == "brush" and self.brush == "wurf":
            sid = self._sel_id()
            pa, pb = self.to_pixel(*g["a"]), self.to_pixel(*g["b"])
            if sid is None or pa is None or pb is None:
                return None
            return "studio.octaneShadow item:{%s} ax:%d ay:%d bx:%d by:%d" % (sid, pa[0], pa[1], pb[0], pb[1])
        return None

    def _live_schedule(self):
        QtCore, QtGui, QtWidgets = self._qt()
        g = self.g
        if g is None or g.get("live_timer"):
            return
        if g.get("session") is None:
            # 0.44.3.4: one drag = one undo step -- Modo's refire block stays open
            # across many mouse events only with an inner event loop
            # (qkLight_lx.refire, measured live)
            from qkLight_lx import refire as RF
            drag_pause(True)                                         # 0.44.3.11 (Option)
            g["session"] = RF.Session(
                alive=lambda g=g: self.g is g and (RF.mouse_down() or getattr(self, "test_drag", False)),
                on_close=lambda g=g: self._live_closed(g), log=SC.log)
            g["session"].start()
        g["live_timer"] = True
        QtCore.QTimer.singleShot(self.LIVE_MS, self._live_fire)

    def _live_closed(self, g):
        """Close the block: what ran last in it is now final (info drag: steps)."""
        if g.get("k_in") is not None:
            g["k_out"] = g.get("k_out", 0) + g["k_in"]
            g["k_in"] = None
        drag_pause(False)                                            # 0.44.3.11

    def _live_fire(self):
        g = self.g
        if g is None:
            return
        g["live_timer"] = False
        try:
            if g["mode"] == "info":                                  # 0.44.3.4
                if "snap" not in g:
                    g["snap"] = self._snap_light((g.get("L") or {}).get("id"))
                if self._info_apply(g, self._info_steps(g)):
                    g["live"] = True
                    self.refresh()
                return
            cmd = self.live_cmd(g)
            if not cmd or cmd == g.get("live_last"):
                return
            if "snap" not in g:
                g["snap"] = self._snap_light((g.get("L") or {}).get("id"))   # 0.44.3: for Esc
            _run(cmd)
            g["live"] = True
            g["live_last"] = cmd
            self.refresh()
        except Exception as e:
            SC.log("Live: %s" % e)

    def _live_finish(self, g, final):
        """0.44.3.4: drag done -- `final` still inside the refire block (if open)."""
        S = g.get("session")
        if S is not None:
            S.end(final)
        elif final is not None:
            final()

    def _snap_light(self, rid):
        """0.44.3: state of a light before a live gesture (channels + lamps), so that
        Esc returns exactly there."""
        if not rid:
            return None
        try:
            rig = modo.Scene().item(rid)
            return {"id": rid, "chans": {c[0]: SC.get_chan_soft(rig, c[0], None) for c in SC.RIG_CHANNELS},
                    "lamps": SC.lamp_dicts(rig)}
        except Exception as e:
            SC.log("Live (snapshot): %s" % e)
            return None

    def _restore_cmds(self, snap):
        """0.44.3: commands that reset a light to `snap` (only what changed)."""
        if not snap:
            return []
        rid = snap["id"]
        rig = modo.Scene().item(rid)
        cmds = []
        for ch, v0 in snap["chans"].items():
            v1 = SC.get_chan_soft(rig, ch, None)
            if v0 is None or v1 is None or isinstance(v0, str):
                continue
            if abs(float(v1) - float(v0)) > 1e-7:
                cmds.append("studio.set item:{%s} chan:%s value:%s" % (rid, ch, repr(float(v0))))
        now = SC.lamp_dicts(rig)
        for i in range(len(now) - 1, len(snap["lamps"]) - 1, -1):
            cmds.append("studio.octaneSpotOp item:{%s} op:remove idx:%d" % (rid, i))   # remove newly created ones
        for i, sp in enumerate(snap["lamps"]):
            if i < len(now) and now[i] == sp:
                continue
            col = list(sp.get("col", [1.0, 1.0, 1.0]))
            vals = dict(x=sp["x"], y=sp["y"], size=sp["size"], soft=sp["soft"], tilt=sp["tilt"], dir=sp["dir"],
                        gain=sp["gain"], r=col[0], g=col[1], b=col[2], shape=sp.get("shape", 0.0))
            cmds.append("studio.spotEdit item:{%s} index:%d %s" % (
                rid, i, " ".join("%s:%s" % (k, repr(float(v))) for k, v in vals.items())))
        return cmds

    def release(self, x, y):
        try:
            return self._release(x, y)
        finally:
            self.tool_restore()                          # 0.53.0

    def _release(self, x, y):
        g = self.g
        if g is None:
            return
        if g.get("mode") == "paint" and self.pv is not None:   # 0.51.0
            self.pv.release(x, y)
            return
        g["b"] = g["a"] if g.get("click_only") else (x, y)     # 0.53.0: Light = click
        self.g = None
        _freeze("clear")                                # 0.50.0: read fresh again from here
        self._perf_end(g)
        if g.get("L") and g["mode"] not in ("scrim", "scrimsel", "lamp", "lampsize", "lampgain", "lampsoft", "lamptilt",
                                            "flag", "flagsize", "flagsoft", "bg", "bgsize", "bgsoft", "bgtilt",
                                            "card", "cardsel", "info", "mark", "cardsoft", "fxlamps") and \
                math.hypot(g["b"][0] - g["a"][0], g["b"][1] - g["a"][1]) >= CLICK_PX:
            self.ghost = {"id": g["L"]["id"], "fxlive": g.get("fxlive"), "preview": g.get("preview"),
                          "t": time.time(), "until": time.time() + 3.0}
        self._update()
        QtCore, QtGui, QtWidgets = self._qt()
        if g["mode"] == "fxlamps":                                   # 0.44.4.8: click beside it
            if g.get("session") is not None:
                g["session"].end(None)
            if math.hypot(g["b"][0] - g["a"][0], g["b"][1] - g["a"][1]) < CLICK_PX:
                # 0.51.6: the modifiers from the press (before: a NameError: click without effect)
                self._lamp_click(g, g.get("mods") if g.get("mods") is not None
                                 else QtWidgets.QApplication.keyboardModifiers())
            return
        if g["mode"] == "info":                                      # 0.44.3.4
            if g.get("live") or g.get("session") is not None:
                k = self._info_steps(g)
                self._live_finish(g, lambda: self._info_apply(g, k))
                self.refresh()
            else:
                self._info_release(g)
            return
        if g.get("live"):
            # Live gesture: apply last state (still inside the refire block, 0.44.3.4)
            cmd = self.live_cmd(g)

            def final(cmd=cmd, last=g.get("live_last")):
                if cmd and cmd != last:
                    _run(cmd)
            self._live_finish(g, final)
            self.refresh()
            return
        if g.get("session") is not None:
            g["session"].end(None)                                  # nothing applied live yet
        mods = g["mods"]
        moved = math.hypot(g["b"][0] - g["a"][0], g["b"][1] - g["a"][1]) >= CLICK_PX
        if g["mode"] == "mark":                                      # 0.44.3.9: symbol = select
            cmd = "select.item {%s} %s" % (g["L"]["id"], "add" if mods & QtCore.Qt.ShiftModifier else "set")
            QtCore.QTimer.singleShot(0, lambda: (_run(cmd), self.refresh()))
            return
        if g["mode"] == "cardsoft":                                  # 0.44.3.9: softness per flag
            from qkCore import infofield as IF
            k = IF.steps(g["b"][0] - g["a"][0])
            if k == 0:
                if not moved:
                    flash(self._card_soft_hint(), 2.5)
                return
            cmd, new = self.card_soft_cmd(g["L"], k)
            if cmd is None:
                flash(new, 2.5)
                return
            if new is not None:
                flash("Flag softness: %d %%" % round(100.0 * new), 1.2)
            QtCore.QTimer.singleShot(0, lambda: (_run(cmd), self.refresh()))
            return
        if g["mode"] == "gradpt":                                    # 0.44.3.2
            # 0.44.3.3: finer points -- live, 3 px of drag (small view) were a "click"
            self._grad_point_release(g, math.hypot(g["b"][0] - g["a"][0], g["b"][1] - g["a"][1])
                                     >= GRAD_POINT_MIN_PX)
            return
        if g["mode"] == "lampgain":                                  # 0.39.5: intensity
            v = self._gain_at(g)
            if v is None:
                return
            cmd = "studio.octaneScrimLamp item:{%s} op:setgain idx:%d v:%.5f" % (g["L"]["id"], g["idx"], v)
            flash("Lamp %d: %s" % (g["idx"] + 1, gain_label(v)), 1.5)
            self._run_ghosted(cmd, g)
            return
        if g["mode"] in ("card", "cardsel"):                        # 0.40.4: Flag
            C = g["L"]
            if g["mode"] == "cardsel" or not moved:
                cmd = "select.item {%s} set" % C["light"]
            else:
                pa, pb = self.to_pixel(*g["a"], clamp=True), self.to_pixel(*g["b"], clamp=True)
                if pa is None or pb is None:
                    return
                cmd = "studio.flagCard op:edit item:{%s} what:%s ax:%d ay:%d bx:%d by:%d" % (
                    C["id"], g["idx"], pa[0], pa[1], pb[0], pb[1])
            self._run_ghosted(cmd, g)
            return
        if g["mode"] == "brush" and self.brush == "flag":           # 0.40.4: flag for the selected light
            rid, is_scrim = self._selected_rig()
            if rid is None:                                          # 0.42: no flag light any more
                flash("Flag: select a light first, then drag out the shadow", 2.5)
                return
            if is_scrim:                                             # flag into the scrim
                self.set_brush("flag")
                return
            pa = self.to_pixel(*g["a"], clamp=True)
            if pa is None:
                return
            if not moved or self.flag_poly:                          # 0.44.3.6: polygon point by point
                pb = self.to_pixel(*g["b"], clamp=True)
                if pb is not None:
                    self._flag_poly_click(rid, pb, g["b"])
                return
            cmd = "studio.flagCard op:add ax:%d ay:%d" % pa
            if moved:
                pb = self.to_pixel(*g["b"], clamp=True)
                if pb is not None:
                    cmd += " bx:%d by:%d" % pb
            QtCore.QTimer.singleShot(0, lambda: (_run(cmd), self._after_create(mods), self.refresh()))
            return
        if g["mode"] == "bgtilt":                                    # 0.40.9: direction
            if not moved:
                return
            F = next((q for q in g["L"]["spots"] if q["idx"] == g["idx"]), None)
            pb = self.to_pixel(*g["b"], clamp=True)
            if F is None or pb is None:
                return
            bx, by = self._frame(*pb)
            dx, dy = bx - F["x"], by - F["y"]
            d = math.hypot(dx, dy)
            t = 0.0 if d < 0.15 else max(0.0, min(80.0, (d - 0.25) / 0.75 * 80.0))
            self._run_ghosted("studio.bgSpotEdit index:%d tilt:%.3f dir:%.3f" % (
                g["idx"], t, math.degrees(math.atan2(dy, dx))), g)
            return
        if g["mode"] in ("bg", "bgsize", "bgsoft"):                 # 0.40.2: backdrop spot
            if not moved:
                return
            F = next((q for q in g["L"]["spots"] if q["idx"] == g["idx"]), None)
            pb = self.to_pixel(*g["b"], clamp=True)
            pa = self.to_pixel(*g["a"], clamp=True)
            if F is None or pa is None or pb is None:
                return
            bx, by = self._frame(*pb)
            if g["mode"] == "bg":
                ax, ay = self._frame(*pa)
                vals = "x:%.4f y:%.4f" % (F["x"] + bx - ax, F["y"] + by - ay)
            elif g["mode"] == "bgsize":
                vals = "size:%.4f" % max(0.05, math.hypot(bx - F["x"], by - F["y"]))
            else:
                vals = "soft:%.4f" % (math.hypot(bx - F["x"], by - F["y"]) / max(F["size"], 1e-3))
            self._run_ghosted("studio.bgSpotEdit index:%d %s" % (g["idx"], vals), g)
            return
        if g["mode"] == "brush" and self.bg_mode():                 # 0.40.2: new spot
            pa = self.to_pixel(*g["a"], clamp=True)
            if pa is None:
                return
            ax, ay = self._frame(*pa)
            n = len((self.data or {}).get("bgspots", []))
            if n >= 8:
                flash("At most 8 lamps on the backdrop", 2.0)
                return
            cmd = "studio.bgSpotAdd x:%.4f y:%.4f" % (ax, ay)
            if moved:
                pb = self.to_pixel(*g["b"], clamp=True)
                if pb is not None:
                    bx, by = self._frame(*pb)
                    r = max(0.05, math.hypot(bx - ax, by - ay))
                    c2 = "studio.bgSpotEdit index:%d size:%.4f" % (n, r)
                    QtCore.QTimer.singleShot(0, lambda: (_run(cmd), _run(c2), self.refresh()))
                    return
            QtCore.QTimer.singleShot(0, lambda: (_run(cmd), self.refresh()))
            return
        if g["mode"] in ("flag", "flagsize", "flagsoft"):           # 0.40.1
            if not moved:
                return
            pa, pb = self.to_pixel(*g["a"], clamp=True), self.to_pixel(*g["b"], clamp=True)
            if pa is None or pb is None:
                return
            op = {"flag": "move", "flagsize": "size", "flagsoft": "softto"}[g["mode"]]
            cmd = "studio.octaneScrimFlag item:{%s} op:%s idx:%d ax:%d ay:%d bx:%d by:%d" % (
                g["L"]["id"], op, g["idx"], pa[0], pa[1], pb[0], pb[1])
            self._run_ghosted(cmd, g)
            return
        if g["mode"] in ("lamp", "lampsize", "lampsoft", "lamptilt"):  # 0.39.4
            L = g["L"]
            if not moved:
                return
            pa, pb = self.to_pixel(*g["a"], clamp=True), self.to_pixel(*g["b"], clamp=True)
            if pa is None or pb is None:
                return
            op = {"lamp": "move", "lampsize": "size", "lampsoft": "softto", "lamptilt": "tiltto"}[g["mode"]]
            cmd = "studio.octaneScrimLamp item:{%s} op:%s idx:%d ax:%d ay:%d bx:%d by:%d" % (
                L["id"], op, g["idx"], pa[0], pa[1], pb[0], pb[1])
            self._run_ghosted(cmd, g)
            return
        if g["mode"] == "scrim" and g["idx"] == "move" and not moved:
            # 0.39.4: click into the selected scrim = lamp at this spot;
            # 0.40.1: Cmd/Ctrl+click or after the Flag tool = flag
            pa = self.to_pixel(*g["a"], clamp=True)
            if pa is None:
                return
            flag = bool(mods & (QtCore.Qt.ControlModifier | QtCore.Qt.MetaModifier)) or self.flag_next
            self.flag_next = False
            cmd = "studio.octaneScrim%s item:{%s} op:add ax:%d ay:%d" % (
                "Flag" if flag else "Lamp", g["L"]["id"], pa[0], pa[1])
            self._run_ghosted(cmd, g)
            return
        if g["mode"] == "scrim" and g["idx"] == "move" and moved and not mods & QtCore.Qt.ShiftModifier:
            # 0.40.7: drag in the selected scrim = gradient (bright -> dark)
            pa, pb = self.to_pixel(*g["a"], clamp=True), self.to_pixel(*g["b"], clamp=True)
            if pa is None or pb is None:
                return
            cmd = "studio.octaneScrimLamp item:{%s} op:grad ax:%d ay:%d bx:%d by:%d" % (
                g["L"]["id"], pa[0], pa[1], pb[0], pb[1])
            QtCore.QTimer.singleShot(0, lambda: (_run(cmd), self.refresh()))
            return
        if g["mode"] in ("scrim", "scrimsel"):                      # 0.39.3
            L = g["L"]
            if g["mode"] == "scrimsel" or not moved:
                cmd = "select.item {%s} set" % L["id"]
            else:
                pa, pb = self.to_pixel(*g["a"], clamp=True), self.to_pixel(*g["b"], clamp=True)
                if pa is None or pb is None:
                    return
                cmd = "studio.octaneScrimEdit item:{%s} what:%s ax:%d ay:%d bx:%d by:%d" % (
                    L["id"], "move" if g["idx"] == "movec" else g["idx"], pa[0], pa[1], pb[0], pb[1])
                if mods & (QtCore.Qt.ControlModifier | QtCore.Qt.MetaModifier):
                    cmd += " keep:true"                          # 0.41.5: lamps stay in place
            self._run_ghosted(cmd, g)
            return
        if g["mode"] == "aim":
            b = self.ball()
            if b is None:
                return
            d = disc_to_dir(g["b"][0] - b[1], g["b"][1] - b[2])
            cmd = "studio.octaneAim item:{%s} x:%.5f y:%.5f z:%.5f" % (g["L"]["id"], d[0], d[1], d[2])
            QtCore.QTimer.singleShot(0, lambda: (_run(cmd), self.refresh()))
            return
        if g["mode"] in ("fx", "fxmove", "fxsel"):
            L = g["L"]
            if g["mode"] == "fxsel" or not moved:
                if g["mode"] == "fxmove" and not moved:
                    return                               # click into its own highlight: nothing
                cmd = "select.item {%s} set" % L["id"]
            else:
                pb = self.to_pixel(*self.fx_target(g), clamp=True)
                if pb is None:
                    return
                cmd = "studio.octaneFx item:{%s} what:%s x:%d y:%d" % (
                    L["id"], "move" if g["mode"] == "fxmove" else self._fx_role(g), pb[0], pb[1])
                st = self.drag_start_px(g)               # 0.51.6/0.51.7: drag from the grab point
                if st:
                    cmd += " sx:%d sy:%d" % st
                    if g.get("line"):
                        cmd += " line:1"
                cmd += self._lock_args(g)                # 0.53.1
            self._run_ghosted(cmd, g)     # 0.40.1
            return
        if g.get("oval"):
            L = g["L"]
            if not moved:
                cmd = "select.item {%s} set" % L["id"]
            else:
                self.oval_preview(g)
                if not g.get("cmd_px"):
                    return
                cmd = "studio.octaneOval item:{%s} what:%s x:%d y:%d front:%s" % (
                    L["id"], g["cmd_role"], g["cmd_px"][0], g["cmd_px"][1],
                    "true" if g.get("cmd_front") else "false")
            self._run_ghosted(cmd, g)     # 0.40.1
            return
        if g["mode"] in ("handle", "stroke"):
            L = g["L"]
            if not moved:
                cmd = "select.item {%s} set" % L["id"]
            else:
                pix = [self.to_pixel(p[0], p[1], clamp=True) for p in self.edited_points(g)]
                cmd = "studio.octaneEdit item:{%s} pts:{%s}" % (
                    L["id"], ";".join("%d,%d" % q for q in pix if q is not None))
            self._run_ghosted(cmd, g)     # 0.40.1
            return
        shift = bool(mods & QtCore.Qt.ShiftModifier)
        studio = self.studio != bool(mods & QtCore.Qt.AltModifier)
        pa = self.to_pixel(*g["a"])
        if pa is None or self.brush == "zeiger":
            # 0.44.2 (Leonard): click into empty space deselects the kit lights
            if not moved and (self.brush == "zeiger" or pa is None):
                if self.lamp_mode:
                    # 0.44.4.15 (Leonard: "the box always loses the selection when you
                    # change something"): in lamp mode a narrowly missed handle
                    # (falloff/diamond often lie beside the luminaire) deselects nothing
                    flash("Lamps: click in the reflection = active lamp there · Shift = new lamp · E = done", 1.5)
                else:
                    self.deselect_lights()
            return
        new = " new:true" if shift else ""
        st = " studio:true" if studio else ""
        brush = self.brush
        if brush == "place":                             # 0.44.1: Place / Aim here / Slide
            self._place_release(g, pa, moved, mods)
            return
        if brush == "scrim":                             # 0.39
            pb = self.to_pixel(*g["b"]) if moved else None
            if moved and pb is None:
                flash("Scrim: drag the rectangle on the surface", 2.5)
                return
            cmd = "studio.octaneScrim %d %d" % (pa[0], pa[1]) + (" %d %d" % (pb[0], pb[1]) if pb else "")

            def done():
                # 0.39.2: stay in scrim mode -- the handles now belong to the scrim
                flash("Scrim placed: drag the handles = move/resize · Esc = lamps", 3.0)
            QtCore.QTimer.singleShot(0, lambda: (_run(cmd), done(), self.refresh()))
            return
        if brush == "wurf":
            sel = [L for L in (self.data or {}).get("lights", []) if L.get("sel")]
            sel_id = sel[0]["id"] if sel else None
            if sel_id is None:
                sel_id = next((e["id"] for e in (self.data or {}).get("fx", []) if e.get("sel")), None)
            if sel_id is None:
                sel_id = self._place_target()            # 0.53.1: Modo's selection (tracks often empty)
            if sel_id is None:
                flash("Shadow: select a light first", 2.5)
                return
            if not moved:
                # 0.53.1: click = the product's shadow falls on the point
                import studio_markerlib as ML
                from qkAI import camdir as CD
                cr = ML.camera_rays(modo.Scene())
                u, v = CD.to_norm(pa[0], pa[1], cr[6], cr[7])
                cmds = ["select.item {%s} set" % sel_id, "studio.place method:shadow u:%.5f v:%.5f" % (u, v)]
                flash("Shadow …", 1.0)
                QtCore.QTimer.singleShot(0, lambda: (self._run_place(cmds, "Place shadow"), self.refresh()))
                return
            pb = self.to_pixel(*g["b"])
            if pb is None:
                flash("Shadow: drag from the edge to where the shadow should fall", 2.5)
                return
            cmd = "studio.octaneShadow item:{%s} ax:%d ay:%d bx:%d by:%d" % (sel_id, pa[0], pa[1], pb[0], pb[1])
            QtCore.QTimer.singleShot(0, lambda: (_run(cmd), self.refresh()))
            return
        cmd = "studio.octaneBrush %s %d %d" % (brush, pa[0], pa[1])
        if moved:
            pb = self.to_pixel(*g["b"])
            if pb is not None:
                cmd += " bx:%d by:%d" % pb
        cmd += new + st
        QtCore.QTimer.singleShot(0, lambda: (_run(cmd), self._after_create(mods), self.refresh()))

    def deselect_lights(self):
        """0.44.2: deselect all selected kit lights (other selection stays)."""
        QtCore, QtGui, QtWidgets = self._qt()
        try:
            rids = [it.id for it in modo.Scene().selected if SC.read_tag(it, SC.TAG_ROLE) == "rig"]
        except Exception:
            rids = []
        if not rids:
            return False
        self.leave_lamp_mode()                           # 0.53.1
        self.grad_edit = None                            # 0.55.0: close open gradient
        cmds = ["select.item {%s} remove" % r for r in rids]
        QtCore.QTimer.singleShot(0, lambda: ([_run(c) for c in cmds], self.refresh()))
        return True

    def _place_target(self):
        """0.44.1.2: id of the selected light Place acts on (or None).
        Modo's selection first -- the track list (data["lights"]) is empty
        while no tracks are shown (self-test: every click then created
        a new light although one was selected)."""
        rid, _scrim = self._selected_rig()
        if rid:
            return rid
        sel = [L for L in (self.data or {}).get("lights", []) if L.get("sel")]
        if sel:
            return sel[0]["id"]
        return next((e["id"] for e in (self.data or {}).get("fx", []) if e.get("sel")), None)

    def _any_selected(self):
        return self._place_target() is not None

    def _place_release(self, g, pa, moved, mods):
        """0.44.1: Place tool on release -- click/drag = method at the
        point (selected light, otherwise/Shift new), Alt+click = Aim here,
        Shift+drag = Slide. All via the commands from 0.44.0.
        0.44.1.2: drag with Reflect = gradient in the reflection (Cmd: new light)."""
        QtCore, QtGui, QtWidgets = self._qt()
        import studio_markerlib as ML
        from qkAI import camdir as CD
        sel_id = self._place_target()
        shift = bool(mods & QtCore.Qt.ShiftModifier)
        alt = bool(mods & QtCore.Qt.AltModifier)
        light_tool = LIGHT_TOOL and self.tool_back == "zeiger"   # 0.55.0
        cr = ML.camera_rays(modo.Scene())
        W, H = cr[6], cr[7]
        pb = self.to_pixel(*g["b"]) if moved else pa
        if shift and moved and not light_tool:
            if sel_id is None:
                flash("Slide: select a light first", 2.5)
                return
            pa2, pb2 = self.to_pixel(*g["a"], clamp=True), self.to_pixel(*g["b"], clamp=True)
            if pa2 is None or pb2 is None:
                return
            cmds = ["select.item {%s} set" % sel_id,
                    "studio.slide du:%.5f dv:%.5f" % ((pb2[0] - pa2[0]) / W, (pb2[1] - pa2[1]) / H)]
        elif moved and self.place_method == "reflect":
            # 0.44.1.2: drag with Reflect = gradient in the reflection from A to B;
            # 0.44.3.10: Alt+drag = evenly from A to B ("Even")
            if pa is None or pb is None:
                flash("Gradient: drag on the product", 2.0)
                return
            if alt and not self.even_ok():
                flash("Even reflection: restart Modo once to enable it (new command argument)", 4.0)
                return
            ua, va = CD.to_norm(pa[0], pa[1], W, H)
            ub, vb = CD.to_norm(pb[0], pb[1], W, H)
            force_new = bool(mods & (QtCore.Qt.ControlModifier | QtCore.Qt.MetaModifier)) or (light_tool and shift)
            ge = self.grad_edit_state()
            if ge is not None and not force_new and ge.get("id") and ge["id"] == sel_id \
                    and self.grad_is_width(g["a"], g["b"]):
                # 0.44.3.2 (Leonard): second line across the gradient = its width
                prev = dict(ge)
                ge["c"], ge["d"] = (ua, va), (ub, vb)
                self._grad_run(ge, prev)
                return
            new = sel_id is None or force_new
            self.grad_edit = {"id": None, "a": (ua, va), "b": (ub, vb), "c": None, "d": None,
                              "t": time.time(), "sig": None, "even": bool(alt)}
            cmd = "studio.placeGradient ax:%.5f ay:%.5f bx:%.5f by:%.5f" % (ua, va, ub, vb)
            if alt:
                cmd += " even:true"
            if new:
                cmd += " new:true"
            cmds = ([] if new else ["select.item {%s} set" % sel_id]) + [cmd]
            flash("Even reflection …" if alt else "Gradient …", 1.0)
            QtCore.QTimer.singleShot(0, lambda: ([_run(c) for c in cmds], self._grad_after(None),
                                                 self.refresh()))
            return
        else:
            if pb is None:
                flash("Place: point at the product", 2.0)
                return
            u, v = CD.to_norm(pb[0], pb[1], W, H)
            if alt:
                if sel_id is None:
                    flash("Aim here: select a light first", 2.5)
                    return
                cmds = ["select.item {%s} set" % sel_id, "studio.aimHere u:%.5f v:%.5f" % (u, v)]
            else:
                new = shift or sel_id is None
                cmd = "studio.place method:%s u:%.5f v:%.5f" % (self.place_method, u, v)
                if new:
                    cmd += " new:true" + (" hdr:true" if self.studio else "")
                cmds = ([] if new else ["select.item {%s} set" % sel_id]) + [cmd]
        flash("%s …" % (PLACE_METHODS[self.place_method][1] if not (shift and moved) and not alt
                        else ("Slide" if shift else "Aim here")), 1.0)
        key = "Place %s" % self.place_method
        QtCore.QTimer.singleShot(0, lambda: (self._run_place(cmds, key), self.refresh()))

    @staticmethod
    def _run_place(cmds, key):
        """0.53.1: commands like _run; if studio.place refuses, the reason shows in the image
        (before only in the log -- Shadow looked as if it did nothing)."""
        pc = sys.modules.get("studio_placecmds")
        last = getattr(pc, "LAST", None)
        if isinstance(last, dict):
            last.pop(key, None)
        for c in cmds:
            _run(c)
        res = last.get(key) if isinstance(last, dict) else None
        if isinstance(res, dict) and not res.get("ok") and res.get("reason"):
            flash(str(res["reason"]), 5.0)

    # ------------------------------------------------------------------
    # 0.44.3.2 gradient with two lines (Leonard 2026-11-04): after dragging
    # a gradient it stays "open" -- a second line across it sets
    # its width; A, B and the ends of the width can be moved on the
    # product. Open while Place/Reflect is active, the same
    # light is selected and the light has not otherwise changed.
    # Points in u/v (0..1) of the render resolution.
    # ------------------------------------------------------------------
    def _grad_sig(self, rid):
        try:
            r = modo.Scene().item(rid)
            return tuple(round(SC._f(r, k, 0.0), 4) for k in
                         ("slAzimuth", "slElevation", "slSize", "slStretch", "slRotation", "slType",
                          "slDistance")) + tuple(
                tuple(round(float(L.get(k, 0.0) or 0.0), 3) for k in ("x", "y", "size", "dir", "shape"))
                for L in SC.lamp_dicts(r))   # 0.44.4.20: lamps changed elsewhere (Light Studio) -> close
        except Exception:
            return None

    def light_grad_open(self):
        """0.55.0: open gradient (two lines) in the Light tool?"""
        ge = self.grad_edit_state()
        return bool(ge is not None and ge.get("id"))

    def grad_edit_state(self):
        ge = getattr(self, "grad_edit", None)
        tool_ok = self.brush == "place" or (LIGHT_TOOL and self.brush == "zeiger" and self.light_method == "reflect")
        if not ge or not tool_ok or self.place_method != "reflect" or self.lamp_mode:
            return None                                  # 0.44.4.20: lamp mode shows the lamps
        rid = ge.get("id")
        if rid is None:                                  # command still running
            return ge if time.time() - ge.get("t", 0.0) < 5.0 else None
        if self._place_target() != rid:
            return None
        now = time.time()
        if now - ge.get("chk", 0.0) > 0.4:               # read channels at most every 0.4 s
            ge["chk"] = now
            if ge.get("sig") is not None and self._grad_sig(rid) != ge["sig"]:
                self.grad_edit = None                    # light changed otherwise -> close
                return None
        return ge

    def grad_hides_handles(self, rid):
        """0.44.3.3: hide the handles of light rid (open gradient)?"""
        if not rid or not getattr(self, "grad_edit", None):
            return False
        ge = self.grad_edit_state()
        return bool(ge is not None and ge.get("id") == rid)

    def close_grad_edit(self):
        if getattr(self, "grad_edit", None):
            self.grad_edit = None
            self._update()
            return True
        return False

    def _uv_label(self, uv):
        m, d = self._mapper(), self.data or {}
        if m is None or not d.get("res"):
            return None
        W, H = d["res"]
        return m(uv[0] * W - 0.5, uv[1] * H - 0.5)

    def grad_points_label(self, ge=None):
        ge = ge or self.grad_edit_state()
        if ge is None:
            return {}
        out = {}
        for k in ("a", "b", "c", "d"):
            if ge.get(k) is not None:
                q = self._uv_label(ge[k])
                if q is not None:
                    out[k] = q
        return out

    def grad_handle_hit(self, x, y):
        ge = self.grad_edit_state()
        if ge is None or not ge.get("id"):
            return None
        best = None
        for k, q in self.grad_points_label(ge).items():
            d = math.hypot(q[0] - x, q[1] - y)
            if d <= GRAD_HANDLE_PX and (best is None or d < best[0]):
                best = (d, k)
        return best[1] if best else None

    def grad_is_width(self, p, q):
        """Does the dragged line p-q (label) lie across the open gradient?"""
        pts = self.grad_points_label()
        if "a" not in pts or "b" not in pts:
            return False
        return _crosses(pts["a"], pts["b"], p, q, GRAD_CROSS_DEG, GRAD_TOUCH_PX)

    def _width_drag(self, g):
        """Will the running Reflect drag become the width of the open gradient?"""
        QtCore = self._qt()[0]
        if g.get("mods", 0) & (QtCore.Qt.ControlModifier | QtCore.Qt.MetaModifier | QtCore.Qt.ShiftModifier):
            return False
        ge = self.grad_edit_state()
        return bool(ge is not None and ge.get("id") and ge["id"] == self._place_target()
                    and self.grad_is_width(g["a"], g["b"]))

    def _grad_cmd(self, ge):
        cmd = "studio.placeGradient ax:%.5f ay:%.5f bx:%.5f by:%.5f" % (ge["a"] + ge["b"])
        if ge.get("c") is not None and ge.get("d") is not None:
            cmd += " cx:%.5f cy:%.5f dx:%.5f dy:%.5f" % (ge["c"] + ge["d"])
        if ge.get("even"):
            cmd += " even:true"                          # 0.44.3.10
        return cmd

    @staticmethod
    def even_ok():
        """0.44.3.10: does the LOADED studio.placeGradient already know even:? (not
        before the restart -- an unknown argument opens a dialog)."""
        import sys
        return bool(getattr(sys.modules.get("studio_placecmds"), "GRADIENT_EVEN", False))

    def _grad_run(self, ge, prev=None):
        """Re-set the open gradient with its points (selected light)."""
        QtCore, QtGui, QtWidgets = self._qt()
        cmds = ["select.item {%s} set" % ge["id"], self._grad_cmd(ge)]
        flash("Gradient width …" if ge.get("c") is not None else "Gradient …", 1.0)
        QtCore.QTimer.singleShot(0, lambda: ([_run(c) for c in cmds], self._grad_after(prev),
                                             self.refresh()))

    def _grad_after(self, prev):
        """After the command: remember light and state, show a hint. prev = state
        before a change (back to it on refusal)."""
        import sys
        ge = getattr(self, "grad_edit", None)
        res = (getattr(sys.modules.get("studio_placecmds"), "LAST", {}) or {}).get("Gradient") or {}
        if ge is None:
            return
        if not res.get("ok"):
            tried = dict(ge)
            if prev is not None:
                self.grad_edit = prev
            else:
                self.grad_edit = None
            why = str(res.get("reason") or "failed")
            flash("Gradient: %s" % why, 4.0)
            if _needs_studio(why) and tried.get("id"):  # 0.45.5: ask instead of just reporting
                self._ask_studio(tried, None)
            return
        ge["id"] = (res.get("light") or {}).get("id") or ge.get("id")
        ge["sig"] = self._grad_sig(ge["id"]) if ge.get("id") else None
        ge["chk"] = time.time()
        ge["hdr"] = bool(res.get("hdr"))
        card = res.get("card") or {}
        # 0.45.5: how far the luminaire reaches across (rest of the width line red)
        ge["reach"] = card.get("reach") if card.get("width_clamped") else None
        ge["need"], ge["max"] = card.get("need"), card.get("max")
        if res.get("note"):
            flash(str(res["note"]), 5.0)
        elif ge.get("c") is None:
            flash("Gradient · drag across it to set its width", 3.0)
        if res.get("need_studio") and not ge.get("asked_studio"):
            ge["asked_studio"] = True                    # once per open gradient
            self._ask_studio(ge, card.get("need"))

    def _ask_studio(self, ge, need):
        """0.45.5 (Leonard: "1 and 3, but with a hint and a prompt"): the
        gradient needs more across than a luminaire can do, and the scene has
        no studio -- ask whether the kit should create one and turn the gradient into an
        HDR light (own window, not in the Octane image)."""
        QtCore, QtGui, QtWidgets = self._qt()
        ge = dict(ge)

        def ask():
            box = QtWidgets.QMessageBox()
            box.setWindowFlag(QtCore.Qt.WindowStaysOnTopHint, True)
            box.setIcon(QtWidgets.QMessageBox.Question)
            box.setWindowTitle("Wider gradient")
            box.setText(STUDIO_ASK_TEXT % ((" (%.0f°)" % need) if need else "", int(ge.get("max") or GRAD_AREA_MAX)))
            box.setInformativeText(STUDIO_ASK_INFO)
            yes = box.addButton("Set Up Studio", QtWidgets.QMessageBox.AcceptRole)
            box.addButton("Keep Softbox", QtWidgets.QMessageBox.RejectRole)
            box.setDefaultButton(yes)
            box.exec()
            if box.clickedButton() is not yes:
                return
            self.grad_edit = dict(ge, asked_studio=True)
            cmds = ["studio.setup", "select.item {%s} set" % ge["id"], self._grad_cmd(ge)]
            flash("Setting up the studio …", 2.0)
            QtCore.QTimer.singleShot(0, lambda: ([_run(c) for c in cmds], self._grad_after(None),
                                                 self.refresh()))
        QtCore.QTimer.singleShot(0, ask)

    def _grad_point_release(self, g, moved):
        ge = self.grad_edit_state()
        if ge is None or not ge.get("id") or not moved:
            return
        import studio_markerlib as ML
        from qkAI import camdir as CD
        pb = self.to_pixel(*g["b"], clamp=True)
        if pb is None:
            return
        cr = ML.camera_rays(modo.Scene())
        prev = dict(ge)
        ge[g["key"]] = CD.to_norm(pb[0], pb[1], cr[6], cr[7])
        self._grad_run(ge, prev)

    def _rig_selected(self, rid):
        """0.41.5: is the light selected? (wheel acts only on selected lights)."""
        for L in (self.data or {}).get("lights", []):
            if L.get("id") == rid:
                return bool(L.get("sel"))
        return False

    def wheel(self, x, y, steps, mods):
        """True if the wheel hit something (then swallowed).
        0.44.3: meaning from the gesture table (qkCore.gestures), the same in all
        views: wheel = intensity, Shift = size, Cmd = softness,
        Alt = distance; flags: wheel = density."""
        QtCore, QtGui, QtWidgets = self._qt()
        from qkCore import gestures as G
        if self.brush in PV_TOOLS and self.pv is not None:  # 0.51.0: intensity/size/softness of the brush
            return self.pv.wheel(x, y, steps, mods)
        ih = self.info_hit(x, y)                         # 0.44.3.4: wheel over a value in the info field
        if ih is not None:
            from qkCore import infofield as IF
            a = IF.tune_args(ih[1], 1)
            if a is None:
                return True
            key = (ih[0], a[0])
            st_ = -steps if ih[1] == "dist" else (G.wheel_steps(G.INTENSITY, steps) if ih[1] == "ev" else steps)
            self.wheel_acc[key] = self.wheel_acc.get(key, 0.0) + st_     # 0.44.4.20: EV inverted
            if not self.wheel_pending:
                self.wheel_pending = True
                QtCore.QTimer.singleShot(150, self._flush_wheel)
            return True
        h = self.hit(x, y)
        if h is not None and not self.bg_mode() and isinstance(h[1], dict) and h[1].get("id") \
                and not (h[1]["sel"] if "sel" in h[1] else self._rig_selected(h[1]["id"])):
            # 0.41.5: wheel only after selecting; 0.44.4.20 (Leonard: "Sometimes you want
            # to navigate in the image and end up adjusting the luminaire"): then it goes to Octane
            return False
        if h is not None and not self.bg_mode() and not self._wheel_on_light(h, x, y):
            return False                                 # 0.44.4.20: beside the light -> Octane
        tgt = self._wheel_target(h)
        if tgt is None:
            return False
        shift = bool(mods & QtCore.Qt.ShiftModifier)
        ctrl = bool(mods & (QtCore.Qt.ControlModifier | QtCore.Qt.MetaModifier))
        alt = bool(mods & QtCore.Qt.AltModifier)
        if VIEW_SHAPE and tgt == G.LIGHT and not self.bg_mode() and h is not None \
                and isinstance(h[1], dict) and h[1].get("id"):
            # 0.52.0 (Leonard: "those are good suggestions. Go ahead"): the wheel shapes the light
            # 0.54.1 (Leonard: old mapping back): intensity and distance go as
            # before as studio.octaneTune, the shape notches still via shape_wheel
            act = G.view_wheel_action(shift, ctrl, alt)
            if act in SHAPE_ACTS and self.shape_ok(h[1]["id"]):
                return self.shape_wheel(h[1]["id"], act, steps)
            if act in (G.STRETCH, G.ROTATION):
                flash("%s: stretch and rotation only for area lights – size: Shift+wheel, softness: Cmd+wheel"
                      % h[1].get("name", "Light"), 2.0)
                return True
            if act == G.DISTANCE and not self._is_area(h[1]["id"]):
                flash("%s: an HDR light sits on the studio sphere – no distance" % h[1].get("name", "Light"), 2.0)
                return True
            if self.shape is not None:
                self.shape_commit()                      # open shape notches to Octane first
        else:
            act = G.wheel_action(tgt, shift, ctrl, alt)
        if act is None:
            if tgt == G.BACKDROP:
                return False                             # wheel without modifier: Octane (zoom)
            flash("%s: %s" % (G.TARGET_TEXT[tgt].capitalize(), G.wheel_hint(tgt)), 1.5)
            return True
        key, label = self._wheel_key(tgt, act, h)
        if key is None:
            flash(label, 2.0)
            return True
        self.wheel_acc[key] = self.wheel_acc.get(key, 0.0) + G.wheel_steps(act, steps)    # 0.44.4.20
        if not self.wheel_pending:
            self.wheel_pending = True
            QtCore.QTimer.singleShot(150, self._flush_wheel)
        k = self.wheel_acc[key]
        amount = ("%+.1f EV" % (k / 3.0)) if act == G.INTENSITY else ("%+.0f" % k)
        flash("%s: %s %s" % (label, act, amount), 1.2)
        return True

    def _wheel_on_light(self, h, x, y):
        """0.44.4.20 (Leonard: "scrolling beside the light is imprecise"): the wheel
        adjusts a light only on it -- in its reflection, on a handle
        or a lamp; the edge margin (for grabbing) and the empty area
        of the scrim in lamp mode go to Octane."""
        k = h[0]
        if k in ("fxsel", "fxlamps"):
            return False
        if k == "fxmove" and isinstance(h[1], dict) and h[1].get("lfx", {}).get("kind") != "licht":
            return self._fx_inside(h[1], x, y)
        return True

    def _fx_inside(self, e, x, y):
        QtCore, QtGui, QtWidgets = self._qt()
        path = QtGui.QPainterPath()
        for ln in (e["lfx"].get("area") or e["lfx"]["border"]):
            if len(ln) > 2:
                path.addPolygon(QtGui.QPolygonF([QtCore.QPointF(*q) for q in ln]))
                path.closeSubpath()
        return path.contains(QtCore.QPointF(x, y))

    def _wheel_target(self, h):
        """0.44.3: wheel target (qkCore.gestures) for a hit, or None
        (then the wheel goes to Octane)."""
        from qkCore import gestures as G
        if self.bg_mode():
            if h is not None and h[0] in ("bg", "bgsize", "bgsoft", "bgtilt"):
                return G.BGLAMP
            return G.BACKDROP
        if h is None:
            return None
        k = h[0]
        if k in ("card", "cardsel"):
            return G.CARD
        if k in ("lamp", "lampsize", "lampgain", "lampsoft", "lamptilt"):
            return G.LAMP if self.scrim_mode() else None
        if k in ("flag", "flagsize", "flagsoft"):
            return G.FLAG if self.scrim_mode() else None
        if k in ("scrim", "scrimsel"):
            return G.LIGHT if self.scrim_mode() else None
        if k in ("aim", "fxsel"):
            return None
        if k == "fx":
            role = h[2]
            if isinstance(role, str) and len(role) > 1 and role[1:].isdigit() \
                    and int(role[1:]) < self._lamp_count(h[1].get("id")):
                return G.LAMP
        return G.LIGHT

    def _lamp_default_cmd(self, h):
        """0.44.3: (command, message) for double-click on a lamp handle, otherwise None."""
        if h is None or h[0] != "fx" or not isinstance(h[1], dict):
            return None
        role = h[2]
        if not (isinstance(role, str) and len(role) > 1 and role[1:].isdigit() and role[0] in "HKFT"):
            return None
        idx = int(role[1:])
        rid = h[1].get("id")
        if idx >= self._lamp_count(rid):
            return None
        if role[0] in ("H", "T"):
            return ("studio.octaneSpotOp item:{%s} op:untilt idx:%d" % (rid, idx),
                    "Lamp %d: straight (tilt 0)" % (idx + 1))
        key = "size" if role[0] == "K" else "soft"
        v = SC.LAMP_DEFAULT[key]
        return ("studio.spotEdit item:{%s} index:%d %s:%.4f" % (rid, idx, key, v),
                "Lamp %d: %s back to %g" % (idx + 1, "size" if key == "size" else "softness", v))

    def light_values(self, rid):
        """0.44.3.4: values for the info field at the selected light (qkCore.infofield)
        -- kind, intensity, size, softness, distance, standing and aiming,
        solo/mute (cached per data state)."""
        if not rid:
            return None
        memo = getattr(self, "_infom", None)
        if memo is None or memo[0] is not self.data:
            memo = self._infom = (self.data, {})
        if rid in memo[1]:
            return memo[1][rid]
        vals = None
        try:
            scene = modo.Scene()
            rig = scene.item(rid)
            kind = SC.rig_type(rig)
            area = SC.is_area_rig(rig)
            scrim = bool(area and SC.has_scrim_plane(rig))
            I = SC._f(rig, "slIntensity", 0.0)
            beam = bool(area and SC.target_on(rig) and kind == "spot")   # like studio.octaneTune
            vals = {"kind": "scrim" if scrim else kind, "ev": None if I <= 0 else math.log2(I),
                    "size": SC._f(rig, "slBeam", 30.0) if beam else SC._f(rig, "slSize", 0.0), "beam": beam,
                    "soft": 1.0 - SC._f(rig, "slHardness", 0.35), "dist": None, "mode": None,
                    "solo": bool(SC.get_chan_soft(rig, "slSolo", 0)),
                    "mute": bool(SC.get_chan_soft(rig, "slMute", 0)), "scrim": scrim}
            if area:
                aim = SC.target_aim(scene, rig) if SC.target_on(rig) else None
                vals["dist"] = aim[2] if aim is not None else SC._f(rig, "slDistance", 0.0)
                vals["mode"] = SC.place_mode(rig)
        except Exception as e:
            SC.log("Info field: %s" % e)
        memo[1][rid] = vals
        return vals

    def light_info(self, rid):
        """0.44.3: info line as text (since 0.44.3.4 from qkCore.infofield)."""
        from qkCore import infofield as IF
        v = self.light_values(rid)
        return IF.line(v) if v else ""

    # ------------------------------------------------------------ Info field (0.44.3.4)
    def info_hit(self, x, y):
        """(rid, key) of the info segment under (x, y) -- only for selected lights,
        as the overlay last drew them (ctl.info_boxes)."""
        boxes = getattr(self, "info_boxes", None) or {}
        for rid, segs in boxes.items():
            for key, r in segs:
                if r[0] - 2 <= x <= r[0] + r[2] + 2 and r[1] - 2 <= y <= r[1] + r[3] + 2:
                    # 0.44.3.8: the boxes come from the last frame -- only if the
                    # light is still selected now (deselected but not yet redrawn:
                    # the press goes to the tool)
                    if not self._is_selected(rid):
                        break
                    return (rid, key)
        return None

    def _is_selected(self, rid):
        try:
            return any(it.id == rid for it in modo.Scene().selected)
        except Exception:
            return False

    def info_display(self, rid):
        """Values for the display: while dragging a segment, the preview."""
        from qkCore import infofield as IF
        g = self.g
        if g is not None and g.get("mode") == "info" and g["L"]["id"] == rid and g.get("info0"):
            return IF.preview(g["info0"], g["idx"], self._info_steps(g))
        return self.light_values(rid)

    def _info_steps(self, g):
        from qkCore import infofield as IF
        return IF.steps(g["b"][0] - g["a"][0])

    def _info_apply(self, g, k):
        """Bring an info drag's value to k steps from the start. In the open
        refire block each studio.octaneTune replaces the previous one (steps from the
        state before the block); without a block they add up (only the difference).
        True if a command ran."""
        from qkCore import infofield as IF
        if g["idx"] not in IF.VALUE_KEYS:
            return False
        S = g.get("session")
        k_out = g.get("k_out", 0)
        if S is not None and S.is_open():
            send = k - k_out
            if send == g.get("k_in") or (g.get("k_in") is None and send == 0):
                return False
            g["k_in"] = send
        else:
            send = k - k_out
            if send == 0:
                return False
            g["k_out"] = k_out + send
        _run(IF.tune_cmd(g["L"]["id"], g["idx"], send))
        return True

    def _info_release(self, g):
        """Release after an info drag without live block (HDR light) or click."""
        QtCore, QtGui, QtWidgets = self._qt()
        from qkCore import infofield as IF
        rid, key = g["L"]["id"], g["idx"]
        click = abs(g["b"][0] - g["a"][0]) < CLICK_PX and abs(g["b"][1] - g["a"][1]) < CLICK_PX
        if key in IF.VALUE_KEYS:
            k = self._info_steps(g)
            if k == 0:
                if click and self._info_passthrough(g):
                    return
                flash(IF.hint(key), 2.0)
                return
            QtCore.QTimer.singleShot(0, lambda: (self._info_apply(g, k), self.refresh()))
            return
        else:
            if not click:
                return
            cmd = IF.click_cmd(rid, key, g.get("info0") or {})
            if cmd is None:
                if self._info_passthrough(g):
                    return
                flash(IF.hint(key), 2.0)
                return
            if key in ("solo", "mute"):
                sel = [it.id for it in modo.Scene().selected if SC.read_tag(it, SC.TAG_ROLE) == "rig"]
                if sel != [rid]:
                    cmd = ["select.item {%s} set" % rid, cmd]
        cmds = cmd if isinstance(cmd, list) else [cmd]
        QtCore.QTimer.singleShot(0, lambda: ([_run(c) for c in cmds], self.refresh()))

    def _info_passthrough(self, g):
        """0.44.3.8: a click on a segment without its own click action (values,
        light kind) goes to the tool, as if the info line weren't there.
        Self-test: the Edge click in the Place tool hit the light's line and
        did nothing. Not in the Select tool -- a click into empty space deselects
        there, and the line would vanish under the click."""
        if self.brush == "zeiger":
            return False
        (x, y), mods = g["a"], g.get("mods")
        self.press(x, y, mods, info=False)
        self.release(x, y)
        return True

    def _lamp_count(self, rid):
        """0.44.3: lamps of the light. A luminaire without lamps still shows the
        handle "H0" (virtual lamp) in the center -- the wheel there means the light,
        not a lamp that doesn't exist. Cached per data state."""
        if not rid:
            return 0
        memo = getattr(self, "_lampn", None)
        if memo is None or memo[0] is not self.data:
            memo = self._lampn = (self.data, {})
        if rid not in memo[1]:
            try:
                memo[1][rid] = len(SC.lamp_dicts(modo.Scene().item(rid)))
            except Exception:
                memo[1][rid] = 0
        return memo[1][rid]

    def _wheel_key(self, tgt, act, h):
        """0.44.3: (accumulation key, label) for _flush_wheel; key
        None = not possible here (label = hint)."""
        from qkCore import gestures as G
        if tgt == G.BACKDROP:
            return ("bglevel",), "Whole backdrop"
        if tgt == G.BGLAMP:
            idx = h[2]
            key = {G.INTENSITY: ("bgspot", idx), G.SIZE: ("bgabs", idx, "size"),
                   G.SOFTNESS: ("bgabs", idx, "soft")}.get(act)
            return key, "Backdrop lamp %d" % (idx + 1)
        rid = h[1]["id"]
        name = h[1].get("name", "Light")
        if tgt == G.CARD:
            return ("card", rid), "Flag card"
        scrim = h[0] in ("scrim", "scrimsel", "lamp", "lampsize", "lampgain", "lampsoft", "lamptilt",
                         "flag", "flagsize", "flagsoft")
        if tgt == G.FLAG:
            idx = h[2]
            key = {G.DENSITY: ("flag", rid, idx), G.SIZE: ("flagmul", rid, idx, "sizemul"),
                   G.SOFTNESS: ("flagmul", rid, idx, "softmul")}.get(act)
            return key, "Flag %d" % (idx + 1)
        if tgt == G.LAMP:
            idx = int(h[2][1:]) if h[0] == "fx" else int(h[2])
            if act == G.DISTANCE:
                return (("scrimdist", rid) if scrim else (rid, "dist")), name
            if act == G.INTENSITY:
                return (("lamp", rid, idx, "gain") if scrim else ("lampgain", rid, idx)), "Lamp %d" % (idx + 1)
            if act == G.SIZE:
                return ("lampabs", rid, idx, "size"), "Lamp %d" % (idx + 1)
            return (("lamp", rid, idx, "soft") if scrim else ("lampabs", rid, idx, "soft")), "Lamp %d" % (idx + 1)
        # light
        if scrim:
            if act == G.INTENSITY:
                return ("scrimev", rid), name
            if act == G.DISTANCE:
                return ("scrimdist", rid), name
            if act == G.SIZE:
                return None, "%s: Scrim size – drag its corners or edges" % name
            return (rid, "soft"), name
        return (rid, {G.INTENSITY: "ev", G.SIZE: "width", G.SOFTNESS: "soft",
                      G.DISTANCE: "dist"}[act]), name

    def _flush_wheel(self):
        self.wheel_pending = False
        acc, self.wheel_acc = self.wheel_acc, {}
        for key, k in acc.items():
            if abs(k) < 1e-6:
                continue
            if key[0] == "card":                                     # 0.40.4, 0.44.3.9: softness
                C = next((c for c in (self.data or {}).get("cards", []) if c["id"] == key[1]), None)
                if C is None:
                    continue
                cmd, new = self.card_soft_cmd(C, k)
                if cmd is None:
                    flash(new, 2.5)
                    continue
                _run(cmd)
                if new is not None:
                    flash("Flag softness: %d %%" % round(100.0 * new), 1.2)
                continue
            if key[0] == "bglevel":                                  # 0.40.2
                g0 = float((self.data or {}).get("bggain", 1.0))
                _run("studio.bgLevel gain:%.5f" % max(0.0, max(g0, 1.0 / 64.0) * 2.0 ** (k / 3.0)))
                continue
            if key[0] == "bgspot":
                sp = ((self.data or {}).get("bgspots") or [])
                if 0 <= key[1] < len(sp):
                    g0 = max(float(sp[key[1]].get("gain", 1.0)), 1.0 / 16.0)
                    _run("studio.bgSpotEdit index:%d gain:%.5f" % (key[1], min(4.0, g0 * 2.0 ** (k / 3.0))))
                continue
            if key[0] == "flag":                                     # 0.40.1: density
                _run("studio.octaneScrimFlag item:{%s} op:dens idx:%d v:%.4f" % (key[1], key[2], 0.8 ** k))
                continue
            if key[0] == "scrimev":                                  # 0.40: 1/3 stop per notch
                _run("studio.octaneTune item:{%s} what:ev steps:%.4f" % (key[1], k * 4.0 / 3.0))
                _flash_level(key[1])                                 # 0.40.8: absolute value
                continue
            if key[0] == "scrimdist":                                # 0.40: distance, shape stays
                _run("studio.octaneScrimEdit item:{%s} what:dist v:%.4f" % (key[1], 1.12 ** (-k)))
                continue
            if key[0] == "lamp":                                     # 0.39.4
                _l, rid, idx, what = key
                f = (1.15 if what == "soft" else 2.0 ** (1.0 / 3.0)) ** k   # intensity: 1/3 stop per notch
                _run("studio.octaneScrimLamp item:{%s} op:%s idx:%d v:%.4f" % (rid, what, idx, f))
                continue
            if key[0] == "lampgain":                                 # 0.44.3: lamp, 1/3 EV per notch
                _run("studio.octaneSpotOp item:{%s} op:gainmul idx:%d v:%.4f" % (key[1], key[2], 2.0 ** (k / 3.0)))
                continue
            if key[0] == "lampabs":                                  # 0.44.3: size/softness of the lamp
                _l, rid, idx, what = key
                try:
                    lamps = SC.lamp_dicts(modo.Scene().item(rid))
                    v0 = float(lamps[idx][what])
                except Exception as e:
                    SC.log("Lamp wheel: %s" % e)
                    continue
                from qkCore import gestures as G
                lo, hi = SC.SPOT_LIMITS[what]
                f = G.SIZE_FACTOR if what == "size" else G.LAMP_SOFT_FACTOR
                v = max(lo, min(hi, v0 * f ** k))
                _run("studio.spotEdit item:{%s} index:%d %s:%.4f" % (rid, idx, what, v))
                continue
            if key[0] == "flagmul":                                  # 0.44.3: size/softness of the flag
                from qkCore import gestures as G
                _f, rid, idx, op = key
                f = G.SIZE_FACTOR if op == "sizemul" else G.LAMP_SOFT_FACTOR
                _run("studio.octaneScrimFlag item:{%s} op:%s idx:%d v:%.4f" % (rid, op, idx, f ** k))
                continue
            if key[0] == "bgabs":                                    # 0.44.3: backdrop lamp
                from qkCore import gestures as G
                _b, idx, what = key
                sp = ((self.data or {}).get("bgspots") or [])
                if 0 <= idx < len(sp):
                    v0 = float(sp[idx].get(what, 0.5 if what == "size" else 2.0))
                    f = G.SIZE_FACTOR if what == "size" else G.LAMP_SOFT_FACTOR
                    lo, hi = SC.SPOT_LIMITS[what]
                    _run("studio.bgSpotEdit index:%d %s:%.5f" % (idx, what, max(lo, min(hi, v0 * f ** k))))
                continue
            rid, what = key
            if what == "ev":
                k = k * 4.0 / 3.0                                    # 0.40.1: 1/3 stop per notch
            _run("studio.octaneTune item:{%s} what:%s steps:%.3f" % (rid, what, k))
            if what == "ev":
                _flash_level(rid)                                    # 0.40.8: absolute value
        self.refresh()

    def _run_ghosted(self, cmd, g):
        """0.39.5: run the command; until the new data is there, the drag's
        preview stays put (no jumping back to the old position)."""
        QtCore, QtGui, QtWidgets = self._qt()
        moved = math.hypot(g["b"][0] - g["a"][0], g["b"][1] - g["a"][1]) >= CLICK_PX
        if moved or g["mode"] == "lampgain":
            self.sghost = dict(g, t=time.time())
            self._update()

        def done():
            try:
                _run(cmd)
                self.refresh()
            finally:
                self.sghost = None
                self._update()
        QtCore.QTimer.singleShot(0, done)

    def edit_g(self):
        """Running drag or the remaining preview (at most 5 s)."""
        if self.g is not None:
            return self.g
        sg = getattr(self, "sghost", None)
        if sg is not None and time.time() - sg["t"] < 5.0:
            return sg
        return None

    def _gain_at(self, g):
        """Intensity at the mouse point of the running slider drag (or None)."""
        Lp = next((q for q in g["L"].get("llamps", []) if q["idx"] == g["idx"]), None)
        if Lp is None:
            return None
        _bx, y0, y1 = lamp_bar(Lp)
        return t_to_gain((y0 - g["b"][1]) / max(y0 - y1, 1.0))

    def double_click(self, x, y):
        """Double-click into the reflection: add spot (lamp) (0.34).
        0.44.3 (gesture table): double-click on a lamp handle resets it to
        the default -- core/diamond: straight (tilt 0), solid: size,
        dashed: softness."""
        QtCore, QtGui, QtWidgets = self._qt()
        if self.brush in PV_TOOLS and self.pv is not None:
            # 0.51.9: close the area outline -- double-click closes (Qt sends a double-click
            # instead of the second press); painting: nothing
            if self.pv.poly_on and self.pv.poly is not None:
                if not self.pv.poly or math.hypot(self.pv.poly[-1][0] - x, self.pv.poly[-1][1] - y) > 4.0:
                    self.pv.poly.append((x, y))
                self.pv.poly_close()
            return
        self.g = None
        if self.brush == "flag":                         # 0.44.3.6: close polygon
            fp = self.flag_poly
            if fp is not None and len(fp["pts"]) >= 3:
                self.close_flag_poly()
                return
            if fp is not None and len(fp["pts"]) <= 1:   # double-click without polygon = default flag there
                self.flag_poly = None
                px = self.to_pixel(x, y, clamp=True)
                if px is not None and self._selected_rig()[0] is not None:
                    cmd = "studio.flagCard op:add ax:%d ay:%d" % px
                    QtCore.QTimer.singleShot(0, lambda: (_run(cmd), self.refresh()))
                self._update()
                return
            return
        h = self.hit(x, y)
        dflt = self._lamp_default_cmd(h)
        if dflt is not None:
            cmd, txt = dflt
            flash(txt, 1.5)
            QtCore.QTimer.singleShot(0, lambda: (_run(cmd), self.refresh()))
            return
        if h is not None and h[0] == "lampgain":         # 0.39.5: back to 100 %
            cmd = "studio.octaneScrimLamp item:{%s} op:setgain idx:%d v:1.0" % (h[1]["id"], h[2])
            flash("Lamp %d: 100 %%" % (h[2] + 1), 1.5)
            QtCore.QTimer.singleShot(0, lambda: (_run(cmd), self.refresh()))
            return
        if h is not None and h[0] == "fxlamps" and self.lamp_mode:
            return                                       # 0.51.2: the single click already places the lamp
        if h is not None and h[0] in ("fxmove", "fxlamps"):     # 0.34: add spot
            px = self.to_pixel(x, y)
            if px is not None:
                rid = h[1]["id"]
                cmd = "studio.octaneSpotOp item:{%s} op:add x:%d y:%d" % (rid, px[0], px[1])
                n0 = self._lamp_count(rid)

                def add(cmd=cmd, rid=rid, n0=n0):
                    _run(cmd)
                    self.refresh()
                    if self.lamp_mode:                   # 0.44.4.8: new lamp is the active one
                        self.set_lamp_focus(rid, n0 if n0 > 0 else 0)
                QtCore.QTimer.singleShot(0, add)
            return

    def _lamp_click(self, g, mods):
        """0.51.2 (Leonard: "a tool where you can position new and existing lamps by
        click instead of drag"): click into the reflection in
        lamp mode -- the active lamp jumps there; if none is active (or
        with Shift), a new one is created there and becomes active. Before, a
        click beside it only cleared the lamp selection."""
        QtCore, QtGui, QtWidgets = self._qt()
        L = g.get("L") or {}
        rid = L.get("id")
        px = self.to_pixel(*g["a"])
        if not rid or px is None:
            return
        foc = self.lamp_focus or {}
        n0 = self._lamp_count(rid)
        shift = bool(_mods_int(mods) & _mods_int(QtCore.Qt.ShiftModifier))
        idx = foc.get("index") if foc.get("id") == rid else None
        if (idx is None or not 0 <= int(idx) < n0) and n0 > 0 and not shift:
            # 0.51.7 (Leonard: "Also, a click creates a new lamp, I'd rather
            # move the existing one first"): without an active lamp, the nearest
            idx = self._nearest_lamp(rid, g["a"])
            if idx is not None:
                self.set_lamp_focus(rid, idx)
        if idx is not None and not shift and 0 <= int(idx) < n0:
            cmd = "studio.octaneSpotOp item:{%s} op:move idx:%d x:%d y:%d" % (rid, int(idx), px[0], px[1])
            flash("Lamp %d here" % (int(idx) + 1), 1.0)

            def go(cmd=cmd):
                _run(cmd)
                self.refresh()
        else:
            cmd = "studio.octaneSpotOp item:{%s} op:add x:%d y:%d" % (rid, px[0], px[1])
            flash("New lamp", 1.0)

            def go(cmd=cmd, rid=rid, n0=n0):
                _run(cmd)
                self.refresh()
                if self._lamp_count(rid) > n0:
                    self.set_lamp_focus(rid, n0)          # the new one is the active one
        QtCore.QTimer.singleShot(0, go)

    def _nearest_lamp(self, rid, pt):
        """0.51.7: number of the light's lamp whose symbol lies nearest to pt
        (label coordinates), otherwise the first."""
        best, bd = None, float("inf")
        for e in self.fx_label():
            if e.get("id") != rid:
                continue
            for d in (e.get("lfx") or {}).get("lamps") or []:
                c = d.get("c")
                if c is None or d.get("i") is None:
                    continue
                dd = math.hypot(c[0] - pt[0], c[1] - pt[1])
                if dd < bd:
                    best, bd = int(d["i"]), dd
        if best is None and self._lamp_count(rid) > 0:
            best = 0
        return best

    def spot_menu(self, L, idx, gpos):
        """Right-click on a spot (0.34): color, intensity, tilt, remove."""
        QtCore, QtGui, QtWidgets = self._qt()
        rid = L["id"]

        def later(cmd):
            QtCore.QTimer.singleShot(0, lambda: (_run(cmd), self.refresh()))
        m = QtWidgets.QMenu(self.label)
        m.setStyleSheet("QMenu { background: #26262b; color: #ddd; border: 1px solid #444; padding: 4px; }"
                        "QMenu::item { padding: 4px 18px 4px 22px; }"
                        "QMenu::item:selected { background: #c98a2b; color: #111; }"
                        "QMenu::item:disabled { color: #888; }")
        a = m.addAction("%s · Lamp %d" % (L.get("name", ""), idx + 1))
        a.setEnabled(False)
        m.addAction("Edit in Light Studio …").triggered.connect(lambda: open_editor(rid))
        m.addSeparator()
        cm = m.addMenu("Color")
        for key, label, r, g, b in SC.GELS:
            cm.addAction(label).triggered.connect(
                lambda _c=False, rr=r, gg=g, bb=b: later(
                    "studio.octaneSpotOp item:{%s} op:color idx:%d r:%.4f g:%.4f b:%.4f" % (rid, idx, rr, gg, bb)))
        cm.addSeparator()

        def pick():
            col = QtWidgets.QColorDialog.getColor(QtGui.QColor(255, 255, 255), self.label, "Lamp Color")
            if col.isValid():
                rgb = tuple(c ** 2.2 for c in (col.redF(), col.greenF(), col.blueF()))
                later("studio.octaneSpotOp item:{%s} op:color idx:%d r:%.4f g:%.4f b:%.4f" % ((rid, idx) + rgb))
        cm.addAction("Custom Color …").triggered.connect(pick)
        gm = m.addMenu("Intensity")
        for g in (0.25, 0.5, 1.0, 1.5, 2.0, 3.0):
            gm.addAction("%d %%" % round(g * 100)).triggered.connect(
                lambda _c=False, gg=g: later("studio.octaneSpotOp item:{%s} op:gain idx:%d v:%.3f" % (rid, idx, gg)))
        m.addAction("Reset Tilt").triggered.connect(
            lambda: later("studio.octaneSpotOp item:{%s} op:untilt idx:%d" % (rid, idx)))
        try:                                             # 0.44.2: Spot <-> linear
            lin = float((SC.lamp_dicts(modo.Scene().item(rid))[idx]).get("shape", 0.0) or 0.0) >= 0.5
        except Exception:
            lin = False
        sh = m.addMenu("Shape")
        for label, val in (("Spot", 0.0), ("Linear (gradient)", 1.0)):
            a = sh.addAction(label)
            a.setCheckable(True)
            a.setChecked(lin == (val > 0.5))
            a.triggered.connect(lambda _c=False, vv=val: later(
                "studio.octaneSpotOp item:{%s} op:shape idx:%d v:%.1f" % (rid, idx, vv)))
        mm = m.addMenu("Gradient Intensity (all lamps)")
        for v in (0.0, 0.25, 0.5, 0.75, 1.0):
            mm.addAction("%d %%" % round(v * 100)).triggered.connect(
                lambda _c=False, vv=v: later("studio.octaneSpotOp item:{%s} op:mix v:%.3f" % (rid, vv)))
        m.addSeparator()
        a = m.addAction("Remove Lamp")
        a.setEnabled(idx > 0)
        a.triggered.connect(lambda: later("studio.octaneSpotOp item:{%s} op:remove idx:%d" % (rid, idx)))
        m.addAction("Add Lamp: double-click in the highlight").setEnabled(False)
        m.exec(gpos)

    def remove_spot_under_mouse(self):
        QtCore, QtGui, QtWidgets = self._qt()
        if self.label is None or self.over_bar(QtGui.QCursor.pos()):
            return False
        pos = (self.host or self.label).mapFromGlobal(QtGui.QCursor.pos())
        h = self.hit(pos.x(), pos.y())
        if h and h[0] in ("card", "cardsel"):                     # 0.40.4
            cmd = "studio.flagCard op:remove item:{%s}" % h[1]["id"]
            QtCore.QTimer.singleShot(0, lambda: (_run(cmd), self.refresh()))
            return True
        if h and h[0] in ("bg", "bgsize", "bgsoft", "bgtilt"):    # 0.40.2
            cmd = "studio.bgSpotRemove index:%d" % h[2]
            QtCore.QTimer.singleShot(0, lambda: (_run(cmd), self.refresh()))
            return True
        if h and h[0] in ("flag", "flagsize", "flagsoft"):        # 0.40.1
            cmd = "studio.octaneScrimFlag item:{%s} op:remove idx:%d" % (h[1]["id"], h[2])
            QtCore.QTimer.singleShot(0, lambda: (_run(cmd), self.refresh()))
            return True
        if h and h[0] in ("lamp", "lampsize", "lampgain", "lampsoft", "lamptilt"):  # 0.39.4
            cmd = "studio.octaneScrimLamp item:{%s} op:remove idx:%d" % (h[1]["id"], h[2])
            QtCore.QTimer.singleShot(0, lambda: (_run(cmd), self.refresh()))
            return True
        role = h[2] if h and h[0] == "fx" else None
        first = 0 if self.lamp_mode else 1                       # 0.51.7: in lamp mode lamp 1 too
        if isinstance(role, str) and len(role) > 1 and role[1:].isdigit() and int(role[1:]) >= first \
                and int(role[1:]) < max(self._lamp_count(h[1]["id"]), 1):
            return self._remove_lamp(h[1]["id"], int(role[1:]))
        foc = self.lamp_focus or {}
        if self.lamp_mode and foc.get("id") and 0 <= int(foc.get("index", -1)) < self._lamp_count(foc["id"]):
            # 0.51.7 (Leonard: "Deleting a lamp was not possible. It always
            # deleted the whole light"): in lamp mode Del deletes the active lamp
            return self._remove_lamp(foc["id"], int(foc["index"]))
        if self.lamp_mode:
            flash("Delete: click a lamp first (lamp mode keeps the light)", 2.0)
            return True
        if h is not None:
            # 0.44.3: something under the mouse that can't be deleted this way --
            # don't pass on to Modo (Modo would otherwise delete the selection without the parts)
            flash("Delete: nothing to remove here – right-click for the menu", 1.5)
            return True
        # 0.44.3 (gesture table): nothing under the mouse -> the selected light
        rigs = [it.id for it in modo.Scene().selected if SC.read_tag(it, SC.TAG_ROLE) == "rig"]
        if not rigs:
            return False
        flash("Deleted: %d light%s" % (len(rigs), "" if len(rigs) == 1 else "s"), 1.5)
        QtCore.QTimer.singleShot(0, lambda: (_run("studio.deleteLight"), self.refresh()))
        return True

    def _remove_lamp(self, rid, idx):
        QtCore, QtGui, QtWidgets = self._qt()
        cmd = "studio.octaneSpotOp item:{%s} op:remove idx:%d" % (rid, idx)
        self.lamp_focus = None
        self._sync_ramp_focus()
        flash("Lamp %d removed" % (idx + 1), 1.5)
        QtCore.QTimer.singleShot(0, lambda: (_run(cmd), self.refresh()))
        return True

    def cancel_gesture(self):
        try:
            return self._cancel_gesture()
        finally:
            self.tool_restore()                          # 0.53.0

    def _cancel_gesture(self):
        """0.44.3: Esc during a drag cancels it. If it was already applied
        live, the light returns to the start in the same undo step
        (ring/handle to its start position, ball to the start)."""
        g = self.g
        if self.brush in PV_TOOLS and self.pv is not None and self.pv.cancel():   # 0.51.0
            return True
        _freeze("clear")                                # 0.50.0
        self._perf_end(g, "cancel")
        if g is None:
            if self.flag_poly is not None:               # 0.44.3.6: cancel flag polygon
                self.flag_poly = None
                flash("Flag polygon cancelled", 1.0)
                self._update()
                return True
            if self.close_grad_edit():                   # 0.44.3.2: close open gradient
                flash("Gradient closed", 1.0)
                return True
            return False
        self.g = None
        self.ghost = None
        if g.get("live"):
            def final(g=g):
                try:
                    cmds = self._restore_cmds(g.get("snap")) if g.get("snap") else []
                    if not cmds and not g.get("snap"):
                        cmd = self._revert_cmd(g)        # fallback: handle/ring to the start
                        cmds = [cmd] if cmd else []
                    for cmd in cmds:
                        _run(cmd)
                except Exception as e:
                    SC.log("Cancel: %s" % e)
            self._live_finish(g, final)                  # 0.44.3.4: still inside the refire block
            self.refresh()
        elif g.get("session") is not None:
            g["session"].end(None)
        flash("Cancelled", 1.0)
        self._update()
        return True

    def _revert_cmd(self, g):
        """Command that resets a live-applied gesture to the start."""
        if g["mode"] in ("fx", "fxmove"):
            p0 = g.get("p0") or g["a"]
            pa = self.to_pixel(p0[0], p0[1], clamp=True)
            if pa is None:
                return None
            return "studio.octaneFx item:{%s} what:%s x:%d y:%d" % (
                g["L"]["id"], "move" if g["mode"] == "fxmove" else self._fx_role(g), pa[0], pa[1])
        if g["mode"] == "aim":
            return self.live_cmd(dict(g, b=g["a"]))
        return None

    def _card_soft_hint(self):
        from qkCore import gestures as G
        return G.CARD_SOFT_HINT

    def toggle_legend(self, on=None):
        """0.44.3: "?" -- legend with all gestures (from qkCore.gestures)."""
        self.show_legend = (not getattr(self, "show_legend", False)) if on is None else bool(on)
        if self.toolbar is not None and hasattr(self.toolbar, "help"):
            self.toolbar.help.setChecked(self.show_legend)
        self._update()
        return self.show_legend

    def hint_text(self):
        """0.44.3: hint line under the bar -- tool or what lies under the
        mouse, with the gestures there (qkCore.gestures)."""
        from qkCore import gestures as G
        h = getattr(self, "hover_hit", None)
        hi = getattr(self, "hover_info", None)
        g = self.g
        if g is not None and g.get("mode") == "info":
            hi = (g["L"]["id"], g["idx"])
        if hi is not None:                               # 0.44.3.4
            from qkCore import infofield as IF
            return IF.hint(hi[1])
        if getattr(self, "flag_poly", None) is not None:  # 0.44.3.6
            return G.FLAG_POLY_HINT
        if getattr(self, "hover_card_soft", None) is not None or (g is not None and g.get("mode") == "cardsoft"):
            return self._card_soft_hint()                # 0.44.3.9
        try:
            if self.bg_mode():
                if h is not None and h[0] in ("bg", "bgsize", "bgsoft", "bgtilt"):
                    return G.target_hint(G.BGLAMP, "Backdrop lamp %d" % (h[2] + 1))
                return G.tool_hint("hg")
            if h is not None:
                k = h[0]
                ent = h[1] if isinstance(h[1], dict) else {}
                name = ent.get("name")
                sel = ent.get("sel", True) if "sel" in ent else self._rig_selected(ent.get("id")) \
                    if ent.get("id") else True
                if k == "fx":
                    role = h[2]
                    if isinstance(role, str) and role[:1] in ("W", "V"):
                        return G.handle_hint("size")
                    if isinstance(role, str) and len(role) > 1 and role[1:].isdigit() \
                            and int(role[1:]) < self._lamp_count(ent.get("id")):
                        return G.target_hint(G.LAMP, "Lamp %d" % (int(role[1:]) + 1))
                    return G.target_hint(G.LIGHT, name, sel)
                if k == "fxmove":
                    return G.handle_hint("ring")
                if k in ("lamp", "lampsize", "lampgain", "lampsoft", "lamptilt"):
                    return G.target_hint(G.LAMP, "Lamp %d" % (int(h[2]) + 1))
                if k in ("flag", "flagsize", "flagsoft"):
                    return G.target_hint(G.FLAG, "Flag %d" % (int(h[2]) + 1))
                if k in ("card", "cardsel"):
                    return G.target_hint(G.CARD)
                if k == "mark":                          # 0.44.3.9
                    return G.MARK_HINT % (name or "Light")
                if k in ("scrim", "scrimsel", "fxsel"):
                    return G.target_hint(G.LIGHT, name, sel)
        except Exception as e:
            SC.log("Hint line: %s" % e)
        txt = G.tool_hint(self.visible_tool())   # 0.53.0
        if self.brush in PV_TOOLS and self.pv is not None:   # 0.51.0: brush state first
            return "%s · %s" % (self.pv.status(), txt)
        if self.light_grad_open() and self.brush == "zeiger":     # 0.55.0
            return G.GRADIENT_EDIT_HINT
        if self.brush == "place":
            m = PLACE_METHODS.get(self.place_method, ("R", "Reflect"))
            txt = txt.replace("Place ·", "Place (%s %s) ·" % m, 1)
            ge = self.grad_edit_state()
            if ge is not None and ge.get("id"):          # 0.44.3.2
                from qkCore import gestures as G
                return G.GRADIENT_EDIT_HINT
        return txt

    # ------------------------------------------------------------ Effect menu (0.25)
    def context_menu(self, L, gpos, kp=None):
        try:
            _context_menu(self, L, gpos, kp)
        except Exception as e:
            SC.log("Effect menu: %s" % e)

    def _after_create(self, mods):
        """0.39.1: tools are one-shot -- after creating, back to the pointer
        (then a click edits instead of creating another light). Shift keeps
        the tool for another light."""
        QtCore, QtGui, QtWidgets = self._qt()
        if mods & QtCore.Qt.ShiftModifier or self.brush in ("zeiger", "wurf", "scrim", "hg"):
            return                                       # 0.39.2: scrim mode stays
        self.brush = "zeiger"
        self.hover = None
        if self.toolbar is not None:
            self.toolbar.sync()

    def _hover_tick(self):
        """0.39: highlight the surface under the mouse (Scrim tool).
        0.39.1: in all tools show what a click would hit
        (handle, reflection of a light) -- edit instead of create."""
        if not self.active:
            self.hover_hit = None
            self._hover_on(False)                        # paint mode off: timer gone
            return
        if self.overlay is None or self.g is not None:
            return
        QtCore, QtGui, QtWidgets = self._qt()
        try:
            gpos = QtGui.QCursor.pos()
            pos = self.overlay.mapFromGlobal(gpos)
            if not self.overlay.rect().contains(pos) or self.over_bar(gpos):
                if self.pv is not None and self.pv.hover_pos is not None:   # 0.51.0: brush circle gone
                    self.pv.hover_pos = None
                    self._update()
                if getattr(self, "hover", None) or getattr(self, "hover_hit", None) \
                        or getattr(self, "place_hover", None):
                    self.hover = self.hover_hit = self.place_hover = None
                    self._update()
                return
            mods = QtWidgets.QApplication.keyboardModifiers()
            # 0.50.0 (Review 0.49, A4): if the mouse stands still and nothing has been
            # redrawn since last time, no hit changes either --
            # the hit test (measured ~3 ms) otherwise ran every 60 ms with
            sig = (pos.x(), pos.y(), _mods_int(mods), self.brush, self.__dict__.get("_paint_n", 0))
            if sig == self.__dict__.get("_hover_sig"):
                return
            self._hover_sig = sig
            if self.brush in PV_TOOLS and self.pv is not None:   # 0.51.0: brush circle, tint area
                self.pv.hover(pos.x(), pos.y(), mods)
                return
            h_pre, pre = None, False
            if self.light_idle() and not (mods & QtCore.Qt.ShiftModifier):
                h_pre, pre = self.hit(pos.x(), pos.y()), True     # 0.53.0: once per mouse position
            if self.brush == "place" or (self.light_idle() and (mods & QtCore.Qt.ShiftModifier or (
                    h_pre is None and self.mark_hit(pos.x(), pos.y()) is None
                    and self.info_hit(pos.x(), pos.y()) is None))):
                # 0.44.1.2: cross follows the mouse (0.53.0: also Light, where there is no light)
                ph = (pos.x(), pos.y(), bool(mods & QtCore.Qt.AltModifier),
                      bool(mods & QtCore.Qt.ShiftModifier))
                if ph != getattr(self, "place_hover", None):
                    self.place_hover = ph
                    self._update()
            elif getattr(self, "place_hover", None):
                self.place_hover = None
            if self.flag_poly is not None:               # 0.44.3.6: rubber band to the mouse pointer
                fh = (pos.x(), pos.y())
                if fh != self.flag_hover:
                    self.flag_hover = fh
                    self._update()
            ih = self.info_hit(pos.x(), pos.y())         # 0.44.3.4: info field
            if ih != getattr(self, "hover_info", None):
                self.hover_info = ih
                self._update()
            cs = self.card_soft_hit(pos.x(), pos.y()) if self.flag_poly is None else None
            cs = cs["id"] if cs is not None else None    # 0.44.3.9: softness per flag
            if cs != getattr(self, "hover_card_soft", None):
                self.hover_card_soft = cs
                self._update()
            h = None
            if ih is not None:
                pass
            elif not (mods & QtCore.Qt.ShiftModifier) and self.brush not in ("wurf", "place"):
                h = h_pre if pre else self.hit(pos.x(), pos.y())
            elif self.brush == "place" and not (mods & QtCore.Qt.ShiftModifier):
                h = self.fx_handle_hit(pos.x(), pos.y())     # 0.44.2
            key = None if h is None else (h[0], (h[1] or {}).get("id") if isinstance(h[1], dict) else None, h[2])
            if key != getattr(self, "_hover_key", None):
                self._hover_key = key
                self.hover_hit = h
                self._update()
            if h is not None or self.brush != "scrim":
                if getattr(self, "hover", None):
                    self.hover = None
                    self._update()
                return
            import studio_markerlib as ML
            px = self.to_pixel(pos.x(), pos.y())
            lid = -1
            if px is not None and ML.geometry_ready(modo.Scene()):
                lid = ML.surface_at(modo.Scene(), px[0], px[1])
            cur = getattr(self, "hover", None)
            if lid < 0:
                if cur:
                    self.hover = None
                    self._update()
                return
            if cur is None or cur["lid"] != lid:
                scene = modo.Scene()
                self.hover = {"lid": lid, "lines": ML.surface_outline(scene, lid),
                              "plane": ML.surface_plane(scene, lid) is not None}
                self._update()
        except Exception as e:
            SC.log("Highlight surface: %s" % e)

    def _hover_on(self, on):
        QtCore, QtGui, QtWidgets = self._qt()
        t = getattr(self, "_htimer", None)
        if on and t is None:
            t = self._htimer = QtCore.QTimer()
            t.setInterval(60)
            t.timeout.connect(self._hover_tick)
            t.start()
        elif not on and t is not None:
            t.stop()
            self._htimer = None
            self.hover = None
            self._update()

    def set_place_method(self, m):
        """0.44.1.2: method of the Place tool (key R/I/E/W or button)."""
        if m not in PLACE_METHODS:
            return
        self.place_method = m
        if self.brush != "place":
            self.set_brush("place")
        flash("Place: %s  (%s)" % (PLACE_METHODS[m][1], PLACE_METHODS[m][0]), 3.0)
        if self.toolbar is not None:
            self.toolbar.sync()
        self._update()

    def fx_lock(self, g):
        """0.53.1 (Leonard: "When moving I'd like a key so that it
        stays on the clicked surface"): Cmd while dragging in Light (at the
        press or during the drag) = press point (kit pixels), otherwise None. Once
        pressed, it stays for this drag (releasing Cmd does not jump back)."""
        if not g or g.get("mode") != "fxmove":
            return None
        if g.get("lock") is None:
            QtCore, QtGui, QtWidgets = self._qt()
            cmd = QtCore.Qt.ControlModifier | QtCore.Qt.MetaModifier
            try:
                live = QtWidgets.QApplication.queryKeyboardModifiers()
            except Exception:
                live = QtCore.Qt.NoModifier
            if not ((g.get("mods") or QtCore.Qt.NoModifier) & cmd or live & cmd):
                return None
            pa = self.to_pixel(*g["a"], clamp=True)
            if pa is None:
                return None
            g["lock"] = (int(pa[0]), int(pa[1]))
            flash("Stays on this surface (Cmd)", 1.5)
        return g["lock"]

    def _lock_args(self, g):
        lk = self.fx_lock(g)
        return " ax:%d ay:%d" % lk if lk else ""

    def visible_tool(self):
        """0.53.0: bar button for the internal tool."""
        from qkCore import gestures as G
        return G.visible_tool(self.brush, self.tool_back)

    def light_idle(self):
        """0.53.0: Light tool without a running drag (internally Select)."""
        return LIGHT_TOOL and self.brush == "zeiger" and self.g is None and not self.lamp_mode

    def set_light_method(self, m):
        """0.53.0: method of the Light tool (key R/I/P/K/W or button)."""
        if m not in LIGHT_METHODS:
            return
        self.leave_lamp_mode()                           # 0.53.1
        self.grad_edit = None                            # 0.55.0
        self.light_method = m
        if m != "pool":
            self.place_method = m
        if self.brush not in LIGHT_FAMILY:
            self.set_brush("light")
        flash("Light: %s  (%s) – click on the product" % (LIGHT_METHODS[m][1], LIGHT_METHODS[m][0]), 2.5)
        if self.toolbar is not None:
            self.toolbar.sync()
        self._update()

    def on_product(self, x, y):
        """0.53.0: is the product under the click? (Unclear: yes -- then the
        command decides.)"""
        try:
            import studio_markerlib as ML
            px = self.to_pixel(x, y)
            if px is None:
                return False
            scene = modo.Scene()
            if not ML.geometry_ready(scene):
                return True
            return ML._hit_any(scene, px[0], px[1]) is not None
        except Exception:
            return True

    def tool_restore(self):
        """0.53.0: after a gesture that internally needed another tool
        (Place, Spot, Scrim), back to Light or Area."""
        if self.tool_back is not None and self.g is None:
            b, self.tool_back = self.tool_back, None
            self.brush = b
            if self.pv is not None:
                self.pv.poly_on = (b == "area")
            if self.toolbar is not None:
                self.toolbar.sync()

    def leave_lamp_mode(self):
        """0.53.1 (Leonard: "lamps mode is only for moving the lamps within
        a light"): tool, method, Esc or deselecting end it."""
        if self.lamp_mode:
            self.set_lamp_mode(False)
            return True
        return False

    def set_brush(self, b):
        self.leave_lamp_mode()                           # 0.53.1
        if b == "light":                                 # 0.53.0: Light = Select internally
            b = "zeiger"
        self.tool_back = None
        if b != "flag":
            self.flag_poly = None                        # 0.44.3.6
        if self.pv is not None and (b not in PV_TOOLS or (b == "area") != bool(self.pv.poly_on)):
            self.pv.cancel()                             # 0.51.0: clear stroke and tint
            self.pv.tint, self.pv.hover_pos, self.pv.hover_lid = None, None, -1
        if self.pv is not None:
            self.pv.poly_on = (b == "area")              # 0.51.9: circle an area
        if b == "flag" and self._selected_scrim():
            # 0.40.1: flag per fixture -- with a selected Scrim, into its card
            self.flag_next = True
            self.brush = "scrim"
            self.hover = None
            self._hover_on(True)
            self.refresh()
            if self.toolbar is not None:
                self.toolbar.sync()
            flash("Flag for the selected Scrim: click inside the Scrim (Cmd+click always works)", 3.0)
            return
        self.flag_next = False
        if b == "hg":
            try:                                          # 0.40.2: plane must be visible
                import studio_bglib as BG
                scene = modo.Scene()
                if SC.find_by_role(scene, "canvas") is None:
                    flash("Backdrop: set up the studio first", 3.0)
                    return
                if not BG.active(scene):
                    _run("studio.background mode:plane")
                    flash("Backdrop plane turned on", 2.0)
            except Exception as e:
                SC.log("Backdrop tool: %s" % e)
        if b in ALL_BRUSHES:
            self.brush = b
            self.hover = None
            self._hover_on(True)
            self.refresh()                               # 0.39.3: Scrim rectangles
            if self.toolbar is not None:
                self.toolbar.sync()
            from qkCore import gestures as G
            t = G.RENDER_TOOLS.get(self.visible_tool()) or G.LEGACY_TOOLS.get(b)
            flash("%s – %s" % (t[2], t[3]), 2.0)


def _make_filter(ctl):
    from PySide6 import QtCore

    class _Pos(object):
        def __init__(self, x, y):
            self._x, self._y = x, y

        def x(self):
            return self._x

        def y(self):
            return self._y

    class _Ev(object):
        """Event with position in overlay coordinates (0.35.1)."""
        def __init__(self, obj, ev):
            self.ev = ev
            p = ev.position()
            host = ctl.host
            if host is not None and obj is not host:
                q = obj.mapTo(host, QtCore.QPointF(p.x(), p.y()))
                self.p = _Pos(q.x(), q.y())
            else:
                self.p = _Pos(p.x(), p.y())

        def position(self):
            return self.p

        def __getattr__(self, n):
            return getattr(self.ev, n)

    class _Filter(QtCore.QObject):
        def eventFilter(self, obj, ev):
            try:
                t = ev.type()
                E = QtCore.QEvent
                if t in (E.MouseButtonPress, E.MouseMove, E.MouseButtonRelease, E.MouseButtonDblClick, E.Wheel):
                    ev = _Ev(obj, ev)
                if t == E.MouseButtonPress and ev.button() == QtCore.Qt.LeftButton:
                    p = ev.position()
                    ctl.press(p.x(), p.y(), ev.modifiers())
                    return True
                if t == E.MouseMove and (ev.buttons() & QtCore.Qt.LeftButton) and ctl.g is not None:
                    p = ev.position()
                    ctl.move(p.x(), p.y())
                    return True
                if t == E.MouseButtonRelease and ev.button() == QtCore.Qt.LeftButton:
                    p = ev.position()
                    ctl.release(p.x(), p.y())
                    return True
                if t == E.MouseButtonDblClick and ev.button() == QtCore.Qt.LeftButton:
                    p = ev.position()
                    ctl.double_click(p.x(), p.y())
                    return True
                if t in (E.MouseButtonPress, E.MouseButtonRelease) and ev.button() == QtCore.Qt.RightButton \
                        and ctl.bg_mode():
                    if t == E.MouseButtonPress:                  # 0.40.3: backdrop menu
                        gp = ev.globalPosition().toPoint()
                        QtCore.QTimer.singleShot(0, lambda: ctl.bg_menu(gp))
                    return True
                if t in (E.MouseButtonPress, E.MouseButtonRelease) and ev.button() == QtCore.Qt.RightButton:
                    p = ev.position()
                    h = ctl.hit(p.x(), p.y())
                    if h is None:
                        return False                 # Octane's own menu
                    if t == E.MouseButtonPress:
                        gp = ev.globalPosition().toPoint()
                        role = h[2] if h[0] == "fx" else None
                        if h[0] in ("lamp", "lampsize", "lampgain", "lampsoft", "lamptilt"):  # 0.39.4
                            QtCore.QTimer.singleShot(0, lambda: ctl.spot_menu(h[1], h[2], gp))
                        elif isinstance(role, str) and len(role) > 1 and role[1:].isdigit():
                            QtCore.QTimer.singleShot(0, lambda: ctl.spot_menu(h[1], int(role[1:]), gp))
                        else:
                            kp = ctl.to_pixel(p.x(), p.y())           # 0.45.3: object for light linking
                            QtCore.QTimer.singleShot(0, lambda: ctl.context_menu(h[1], gp, kp))
                    return True
                if t == E.Wheel:
                    d = ev.angleDelta()
                    raw = d.y() if d.y() != 0 else d.x()
                    if raw:
                        p = ev.position()
                        return ctl.wheel(p.x(), p.y(), raw / 120.0, ev.modifiers())
                if t in (E.Resize, E.Move, E.Show, E.Hide):
                    ctl._layout()
                    ctl._sync_view()
                elif t == E.Paint and obj is ctl.label:
                    ctl._sync_view()                 # 0.38.1: zoom without resize
            except Exception as e:
                SC.log("Paint in Render (event): %s" % e)
            return False
    return _Filter()


def _make_winfilter(ctl):
    """0.35.19: main window -- ONLY move/size/state, so that the
    overlay window follows (no mouse events!)."""
    from PySide6 import QtCore

    class _Win(QtCore.QObject):
        def eventFilter(self, obj, ev):
            try:
                if ev.type() in (QtCore.QEvent.Move, QtCore.QEvent.Resize,
                                 QtCore.QEvent.WindowStateChange, QtCore.QEvent.Show,
                                 QtCore.QEvent.Hide):
                    ctl._layout()
            except Exception:
                pass
            return False
    return _Win()


def _make_keyfilter(ctl):
    """Number keys 1-9 choose the tool while the mouse is over the
    render image (otherwise they go to Modo)."""
    from PySide6 import QtCore

    class _Keys(QtCore.QObject):
        def eventFilter(self, obj, ev):
            try:
                if ev.type() == QtCore.QEvent.KeyPress and ev.key() == QtCore.Qt.Key_Escape \
                        and ctl.ramp_cancel():
                    return True                                  # 0.44.4.7: drag in the ramp
                if ev.type() == QtCore.QEvent.KeyPress and ctl.active and ctl.label is not None \
                        and ev.text() == "?" and ctl.mouse_over_view():
                    ctl.toggle_legend()                          # 0.44.3: "?" (with Shift)
                    return True
                if ev.type() == QtCore.QEvent.KeyPress and ctl.active and ctl.label is not None \
                        and ctl.mouse_over_view() and ev.modifiers() in (QtCore.Qt.NoModifier, QtCore.Qt.KeypadModifier):
                    if ev.key() == QtCore.Qt.Key_Escape:         # 0.44.3: cancel drag, close legend
                        if ctl.cancel_gesture():
                            return True
                        if getattr(ctl, "show_legend", False):
                            ctl.toggle_legend(False)
                            return True
                    if ctl.brush in PV_TOOLS and ctl.pv is not None and ctl.pv.key(ev):
                        return True                              # 0.51.0: brush keys
                    if ev.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter) and ctl.flag_poly:
                        return ctl.close_flag_poly()             # 0.44.3.6
                    if ev.key() in (QtCore.Qt.Key_Delete, QtCore.Qt.Key_Backspace):
                        if ctl.flag_poly:
                            return ctl.flag_poly_back()
                        return ctl.remove_spot_under_mouse()
                    if ev.key() == QtCore.Qt.Key_T and ctl.scrim_mode():
                        ctl.scrim_depth = not ctl.scrim_depth   # 0.39.3
                        flash("Reflection over details: %s" % ("on" if ctl.scrim_depth else "off"), 2.0)
                        ctl._update()
                        return True
                    if ev.key() == QtCore.Qt.Key_Escape and ctl.leave_lamp_mode():
                        return True                              # 0.53.1: Esc ends Lamps
                    if ev.key() == QtCore.Qt.Key_Escape and ctl.brush != "zeiger":
                        ctl.set_brush("light")              # drop the tool (0.53.0: Light)
                        return True
                    if ev.key() == QtCore.Qt.Key_Escape and ctl.brush == "zeiger" and not ctl.lamp_mode \
                            and ctl._any_selected():
                        ctl.deselect_lights()               # 0.53.0: Esc in Light = deselect
                        return True
                    if ctl.brush in LIGHT_FAMILY and not ctl.lamp_mode:   # 0.53.0: Light method
                        km = {QtCore.Qt.Key_R: "reflect", QtCore.Qt.Key_I: "illuminate", QtCore.Qt.Key_P: "pool",
                              QtCore.Qt.Key_K: "edge", QtCore.Qt.Key_W: "shadow"}
                        if ev.key() in km:
                            ctl.set_light_method(km[ev.key()])
                            return True
                    if ev.key() == QtCore.Qt.Key_E and ctl.brush != "place":   # 0.44.4.8: lamp mode
                        ctl.set_lamp_mode()
                        return True
                    if ev.key() == QtCore.Qt.Key_L and ctl.lamp_mode:
                        return ctl.toggle_lamp_shape()
                    if ev.key() == QtCore.Qt.Key_N:      # 0.51.9: next label mode
                        return ctl.cycle_labels()
                    if ev.key() in (QtCore.Qt.Key_Plus, QtCore.Qt.Key_Equal, QtCore.Qt.Key_Minus):
                        return ctl.ev_key(+1 if ev.key() != QtCore.Qt.Key_Minus else -1)   # 0.52.0
                    if ev.key() in (QtCore.Qt.Key_S, QtCore.Qt.Key_M):   # 0.42.1: Solo / Mute
                        return ctl.solo_mute_key(ev.key() == QtCore.Qt.Key_S)
                    k = ev.key() - QtCore.Qt.Key_1
                    if 0 <= k < len(TOOLBAR):
                        ctl.set_brush(TOOLBAR[k])
                        return True
            except Exception:
                pass
            return False
    return _Keys()


def _make_toolbar(ctl, parent):
    from PySide6 import QtCore, QtGui, QtWidgets

    class _Bar(QtWidgets.QFrame):
        def __init__(self):
            # 0.44.2.2: own window over the render view (parent = Modo
            # window, never an Octane widget). Accepts clicks but no
            # focus: Modo's shortcuts stay with the main window. Tooltips
            # then need WA_AlwaysShowToolTips (window never becomes active).
            super().__init__(parent, QtCore.Qt.Tool | QtCore.Qt.FramelessWindowHint
                             | QtCore.Qt.WindowDoesNotAcceptFocus | QtCore.Qt.NoDropShadowWindowHint)
            self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)
            self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
            self.setAttribute(QtCore.Qt.WA_AlwaysShowToolTips, True)
            self.setFocusPolicy(QtCore.Qt.NoFocus)
            self.setObjectName("qkPaintBar")
            # paintEvent draws the background (stylesheet background is missing
            # on translucent windows)
            self.setStyleSheet(
                "#qkPaintBar { background: transparent; border: none; }"
                "QFrame, QLabel { background: transparent; }"
                "QToolButton { color: #ddd; background: transparent; border: none;"
                "  border-radius: 5px; font-size: 15px; min-width: 26px; min-height: 26px; }"
                "QToolButton:hover { background: rgba(255,255,255,30); }"
                "QToolButton:checked { background: #c98a2b; color: #111; }")
            lay = QtWidgets.QHBoxLayout(self)
            lay.setContentsMargins(4, 3, 4, 3)
            lay.setSpacing(2)
            self.group = QtWidgets.QButtonGroup(self)
            self.group.setExclusive(True)
            self.btns = {}
            for i, b in enumerate(TOOLBAR):
                sym, name, tip = BRUSH_UI[b]
                t = QtWidgets.QToolButton(self)
                t.setText(sym)
                t.setCheckable(True)
                t.setToolTip("%s  (key %d)\n%s" % (name, (i + 1) % 10, tip))
                t.clicked.connect(lambda _c=False, bb=b: ctl.set_brush(bb))
                self.group.addButton(t)
                lay.addWidget(t)
                self.btns[b] = t
                if b == "light":                         # 0.44.1.2: method as a button (0.53.0: Light)
                    self.methb = QtWidgets.QToolButton(self)
                    self.methb.setPopupMode(QtWidgets.QToolButton.InstantPopup)
                    self.methb.setStyleSheet(
                        "QToolButton { color: #f0c070; font-size: 13px; font-weight: bold; min-width: 22px; }"
                        "QToolButton::menu-indicator { image: none; width: 0px; }")
                    menu = QtWidgets.QMenu(self.methb)
                    self.meth_acts = {}
                    from qkCore import gestures as G
                    for key, kk, nm, tip in G.LIGHT_METHODS:
                        a = menu.addAction("%s   (%s)" % (nm, kk))
                        a.setCheckable(True)
                        a.setToolTip(tip)
                        a.triggered.connect(lambda _c=False, k=key: ctl.set_light_method(k))
                        self.meth_acts[key] = a
                    self.methb.setMenu(menu)
                    lay.addWidget(self.methb)
            self.geo = QtWidgets.QLabel("○", self)        # 0.40.1: geometry status
            self.geo.setToolTip("Geometry status")
            lay.addWidget(self.geo)
            sep = QtWidgets.QFrame(self)
            sep.setFrameShape(QtWidgets.QFrame.VLine)
            sep.setStyleSheet("color: rgba(255,255,255,40);")
            lay.addWidget(sep)
            # 0.35.13: studio toggle, effect tinting (◍) and lights
            # display (◇) removed or moved into the ⊘ menu -- the light type in
            # the light editor decides (sphere = studio), Alt inverts
            self.lampb = QtWidgets.QToolButton(self)    # 0.44.4.8: lamp mode
            self.lampb.setText("Lamps")
            self.lampb.setCheckable(True)
            self.lampb.setStyleSheet("QToolButton { font-size: 12px; min-width: 40px; }")
            self.lampb.setToolTip("Lamps (key E): place lamps on the selected light – the reflection becomes the "
                                  "scrim.\nCircle = round lamp (drag inside = move, edge = size); line + arrow = "
                                  "gradient (drag the line = move, the arrow tip = direction and reach).\n"
                                  "Double-click = new lamp · L = round/gradient · Delete = remove · softness and "
                                  "end brightness in the ramp")
            self.lampb.clicked.connect(lambda _c=False: ctl.set_lamp_mode(self.lampb.isChecked()))
            lay.addWidget(self.lampb)
            # 0.44.4.19 (Leonard: "do we need the extra pause button?"): no
            # own ⏸ button any more -- the sketch comes with Octane's pause
            self.ballb = QtWidgets.QToolButton(self)
            self.ballb.setText("◔")
            self.ballb.setCheckable(True)
            self.ballb.setChecked(ctl.show_ball)
            self.ballb.setToolTip("Show/hide the direction ball (top right)")
            self.ballb.toggled.connect(self._ballt)
            lay.addWidget(self.ballb)
            self.vis = QtWidgets.QToolButton(self)
            self.vis.setText("⊘")
            self.vis.setToolTip("Display: show lights in perspective; lock or hide individual\n"
                                "lights in the view (does not affect the render)")
            self.vis.setPopupMode(QtWidgets.QToolButton.InstantPopup)
            self.vis_menu = QtWidgets.QMenu(self.vis)
            self.vis_menu.aboutToShow.connect(self._fill_vis)
            self.vis.setMenu(self.vis_menu)
            lay.addWidget(self.vis)
            self.eye = QtWidgets.QToolButton(self)
            self.eye.setText("◉")
            self.eye.setCheckable(True)
            self.eye.setChecked(True)
            self.eye.setToolTip("Show overlays")
            self.eye.toggled.connect(self._eye)
            lay.addWidget(self.eye)
            self.help = QtWidgets.QToolButton(self)      # 0.44.3: legend of all gestures
            self.help.setText("?")
            self.help.setCheckable(True)
            self.help.setToolTip("All gestures of this tool and everywhere (key ?)")
            self.help.toggled.connect(
                lambda on: None if bool(getattr(ctl, "show_legend", False)) == bool(on) else ctl.toggle_legend(on))
            lay.addWidget(self.help)
            self.sync()

        def paintEvent(self, ev):
            p = QtGui.QPainter(self)
            p.setRenderHint(QtGui.QPainter.Antialiasing, True)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(22, 22, 26, 215))
            p.drawRoundedRect(QtCore.QRectF(self.rect()), 7, 7)
            p.end()

        def _ballt(self, on):
            ctl.show_ball = bool(on)
            ctl._update()

        def _fill_vis(self):
            m = self.vis_menu
            m.clear()
            a = m.addAction("Show Lights in Perspective")
            a.setCheckable(True)
            a.setChecked(bool(ctl.show_lights))
            a.setToolTip("Box, spot cone, arrow when outside the view")
            a.triggered.connect(lambda _c=False: self._lamps(not ctl.show_lights))
            a = m.addAction("Show Light Outlines")              # 0.44.2
            a.setCheckable(True)
            a.setChecked(bool(ctl.full_outline))
            a.setToolTip("Off: the selected light shows a ring with its handles; its outline appears while you "
                         "point at it or drag")
            a.triggered.connect(lambda _c=False: (setattr(ctl, "full_outline", not ctl.full_outline), ctl._update()))
            lm = m.addMenu("Labels (N)")                         # 0.51.9
            for key in LABELS:
                a = lm.addAction(LABEL_NAMES[key])
                a.setCheckable(True)
                a.setChecked(getattr(ctl, "labels", LABELS_DEFAULT) == key)
                a.triggered.connect(lambda _c=False, k=key: (setattr(ctl, "labels", k), ctl._update()))
            a = m.addAction("Scrim Mode: Reflection Over Details (T)")
            a.setCheckable(True)
            a.setChecked(bool(ctl.scrim_depth))
            a.setToolTip("Off: only the Scrim rectangle on its plane")
            a.triggered.connect(lambda _c=False: (setattr(ctl, "scrim_depth", not ctl.scrim_depth), ctl._update()))
            m.addSeparator()
            a = m.addAction("Sketch When Octane Is Paused")      # 0.44.3.11
            a.setCheckable(True)
            a.setChecked(bool(ctl.sketch_auto))
            a.setToolTip("Pausing Octane draws what you change on the lights live over the still image "
                         "(estimated from the materials); resuming Octane renders")
            a.triggered.connect(lambda _c=False: setattr(ctl, "sketch_auto", not ctl.sketch_auto))
            import studio_lightpass as LPS
            a = m.addAction("Sketch As On Chrome")                 # 0.44.4.21
            a.setCheckable(True)
            a.setChecked(bool(LPS.chrome_option()))
            a.setToolTip("On (default): the sketch shows each changed light as its reflection on a chrome "
                         "surface – exactly the shape you see drawn, at the light's brightness; matte areas "
                         "show it too. Off: estimated from the materials (light on matte surfaces, "
                         "reflections on glossy ones). Takes effect at the next pause")
            a.triggered.connect(lambda _c=False, _o=bool(LPS.chrome_option()): LPS.set_chrome_option(not _o))
            a = m.addAction("Sketch: Keep Gradients Visible")      # 0.44.4.21
            a.setCheckable(True)
            a.setChecked(bool(LPS.keep_option()))
            a.setToolTip("On (default): a light so bright that its reflection would be white is shown darker "
                         "in the sketch, just below white, so you can see its gradient – the badge says by how "
                         "much. Octane's render shows the real brightness. Takes effect at the next pause")
            a.triggered.connect(lambda _c=False, _o=bool(LPS.keep_option()): LPS.set_keep_option(not _o))
            a = m.addAction("Exact Sketch With Light Passes")      # 0.44.3.15
            a.setCheckable(True)
            a.setChecked(bool(LPS.option()))
            a.setToolTip("Optional (off by default). While the render view is on, Octane renders a light "
                         "pass per kit light (kit lights get their own light ID where they share one; your "
                         "own lights keep theirs). Pausing then reads the passes once – intensity, colour and "
                         "mute of lights that were rendered are exact. New lights are estimated either way. "
                         "Off: passes and IDs back as they were")
            a.triggered.connect(lambda _c=False, _o=bool(LPS.option()): LPS.set_option(not _o))
            a = m.addAction("Pause Octane While Dragging")
            a.setCheckable(True)
            a.setChecked(bool(ctl.sketch_drag))
            a.setToolTip("While you drag a light (render view or Light Studio) Octane holds its image and the "
                         "sketch shows the light; Octane renders again when you release")
            a.triggered.connect(lambda _c=False: setattr(ctl, "sketch_drag", not ctl.sketch_drag))
            a = m.addAction("Log Drag Timing")                   # 0.50.0 (A6)
            a.setCheckable(True)
            a.setChecked(perf_option())
            a.setToolTip("One line per drag in the event log: mouse events, previews per second, time to compute "
                         "and to draw – to compare how smooth dragging is")
            a.triggered.connect(lambda _c=False, _o=perf_option(): set_perf_option(not _o))
            m.addSeparator()
            import studio_markerlib as ML
            try:                                                 # 0.44.3.14: Near/Far
                near = ML.new_distance_mode() == "near"
            except Exception:
                near = True
            a = m.addAction("New Lights Near the Product")
            a.setCheckable(True)
            a.setChecked(near)
            a.setToolTip("On: a new light stands about twice the size of the object you click away from "
                         "it (at least 15 cm) – typical for product shots. Off: far away, as for a room or a "
                         "large set. Alt+wheel changes the distance afterwards; reflection and brightness "
                         "at the pivot stay the same, only the falloff changes")
            a.triggered.connect(lambda _c=False, _n=near: ML.set_new_distance_mode("far" if _n else "near"))
            m.addSeparator()
            rows = (ctl.data or {}).get("all", [])
            if not rows:
                a = m.addAction("No Lights")
                a.setEnabled(False)
                return
            names = {"": "visible", "lock": "locked", "hide": "hidden"}
            for rid, name, vis in rows:
                sub = m.addMenu("%s  ·  %s" % (name, names.get(vis, "visible")))
                for st, lab in (("none", "Visible"), ("lock", "Locked (thin lines)"),
                                ("hide", "Hidden")):
                    a = sub.addAction(lab)
                    a.setCheckable(True)
                    a.setChecked((vis or "none") == st)
                    a.triggered.connect(lambda _c=False, r=rid, s_=st: (
                        _run("studio.paintVis item:{%s} state:%s" % (r, s_)), ctl.refresh()))
            m.addSeparator()
            m.addAction("Show and Unlock All").triggered.connect(
                lambda: (_run("studio.paintVis item:* state:none"), ctl.refresh()))
            m.addAction("Lock All but Selected").triggered.connect(self._lock_others)

        def _lock_others(self):
            sel = {L["id"] for L in (ctl.data or {}).get("lights", []) if L.get("sel")}
            for rid, _n, _v in (ctl.data or {}).get("all", []):
                _run("studio.paintVis item:{%s} state:%s" % (rid, "none" if rid in sel else "lock"))
            ctl.refresh()

        def _lamps(self, on):
            ctl.show_lights = bool(on)
            ctl.refresh()

        def _eye(self, on):
            ctl.show = bool(on)
            ctl.refresh()

        def sync(self):
            b = self.btns.get(ctl.visible_tool())        # 0.53.0
            if b is not None and not b.isChecked():
                b.setChecked(True)
            sb = getattr(self, "sketchb", None)
            if sb is not None and sb.isChecked() != bool(ctl.sketch):
                sb.setChecked(bool(ctl.sketch))
            lb = getattr(self, "lampb", None)
            if lb is not None and lb.isChecked() != bool(getattr(ctl, "lamp_mode", False)):
                lb.setChecked(bool(ctl.lamp_mode))
            mb = getattr(self, "methb", None)
            if mb is not None:
                m = ctl.light_method if ctl.light_method in LIGHT_METHODS else "reflect"
                mb.setText(LIGHT_METHODS[m][0] + "▾")
                mb.setToolTip("Light method: %s (%s) – what a click on the product does; click to choose\n"
                              "Keys: R Reflect · I Illuminate · P Pool · K Edge · W Shadow"
                              % (LIGHT_METHODS[m][1], LIGHT_METHODS[m][0]))
                for k, a in self.meth_acts.items():
                    a.setChecked(k == m)
                show = ctl.visible_tool() == "light"
                if mb.isVisibleTo(self) != show:
                    mb.setVisible(show)
                    if ctl.toolbar is self:
                        ctl._layout()                    # resize the bar
    return _Bar()


def _context_menu(ctl, L, gpos, kp=None):
    """Right-click on a trace: the shared light menu (0.44.2,
    studio_lightmenu; the Light Studio shows the same). kp: kit pixel of the
    click -> object below it for light linking (0.45.3)."""
    import studio_lightmenu as LM
    mesh = None
    if kp is not None:
        try:
            import studio_markerlib as ML
            mesh = ML.mesh_under(kp[0], kp[1])
        except Exception as e:
            SC.log("Light linking (object under cursor): %s" % e)
    LM.show_light_menu(L["id"], gpos, parent=ctl.label, run=_run, after=ctl.refresh,
                       open_editor=open_editor, where="render", mesh=mesh)


def _qc(rgb, a=255, k=1.0):
    from PySide6 import QtGui
    return QtGui.QColor(int(max(0, min(255, rgb[0] * 255 * k))), int(max(0, min(255, rgb[1] * 255 * k))),
                        int(max(0, min(255, rgb[2] * 255 * k))), a)


def _make_overlay(ctl, parent):
    from PySide6 import QtCore, QtGui, QtWidgets
    QP = QtCore.QPointF

    class _Overlay(QtWidgets.QWidget):
        def __init__(self):
            # 0.35.19: own window (Tool), transparent and click-through
            super().__init__(parent, QtCore.Qt.Tool | QtCore.Qt.FramelessWindowHint
                             | QtCore.Qt.WindowTransparentForInput | QtCore.Qt.WindowDoesNotAcceptFocus
                             | QtCore.Qt.NoDropShadowWindowHint)
            self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
            self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
            self.setAttribute(QtCore.Qt.WA_NoSystemBackground, True)
            self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)
            self.setFocusPolicy(QtCore.Qt.NoFocus)

        # --------------------------------------------------------- Traces
        def _pen(self, col, w, style=QtCore.Qt.SolidLine):
            pen = QtGui.QPen(col, w, style)
            pen.setCapStyle(QtCore.Qt.RoundCap)
            pen.setJoinStyle(QtCore.Qt.RoundJoin)
            return pen

        def _sketch_lines(self, p, lines):
            """0.44.3.14: sketch edges as smooth lines (kit pixel ->
            view like the image below): new white, old dotted grey,
            light pool dashed in the light's colour."""
            if self._m is None:
                return
            QP = QtCore.QPointF
            p.save()
            p.setRenderHint(QtGui.QPainter.Antialiasing, True)
            p.setBrush(QtCore.Qt.NoBrush)
            for kind in ("pool", "old", "new"):
                for ln in lines:
                    if ln.get("kind") != kind or len(ln.get("pts") or ()) < 2:
                        continue
                    poly = QtGui.QPolygonF([QP(*self._m(x - 0.5, y - 0.5)) for x, y in ln["pts"]])
                    if kind == "new":
                        p.setPen(self._pen(QtGui.QColor(0, 0, 0, 110), 3.0))
                        p.drawPolyline(poly)
                        p.setPen(self._pen(QtGui.QColor(255, 255, 255, 235), 1.4))
                    elif kind == "old":
                        pen = self._pen(QtGui.QColor(215, 215, 215, 200), 1.4, QtCore.Qt.CustomDashLine)
                        pen.setDashPattern([0.1, 3.0])
                        p.setPen(pen)
                    else:
                        r_, g_, b_ = (int(max(0, min(255, 255 * v))) for v in ln.get("rgb", (1, 1, 1)))
                        pen = self._pen(QtGui.QColor(r_, g_, b_, 220), 1.4, QtCore.Qt.CustomDashLine)
                        pen.setDashPattern([4.0, 3.0])
                        p.setPen(pen)
                    p.drawPolyline(poly)
            p.restore()

        def _shadowed_line(self, p, pts, col, w):
            if len(pts) < 2:
                return
            path = QtGui.QPainterPath(QP(*pts[0]))
            for q in pts[1:]:
                path.lineTo(QP(*q))
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(self._pen(QtGui.QColor(0, 0, 0, 110), w + 2.5))
            p.drawPath(path)
            p.setPen(self._pen(col, w))
            p.drawPath(path)

        def _light(self, p, L):
            if L["id"] == ctl.hide_id():
                gh = ctl.ghost
                if ctl.g is None and gh is not None and gh.get("preview"):
                    self._oval(p, gh["preview"], L["rgb"], 255, True, preview=True)
                return                                   # preview replaces the fixed drawing
            if L.get("vis") == "lock":                  # 0.31: locked = very faint
                p.save()
                p.setOpacity(0.28)
                L = dict(L, sel=False, lhandles=[] if not L.get("loval") else L["lhandles"])
                try:
                    self._light_draw(p, L, locked=True)
                finally:
                    p.restore()
                return
            self._light_draw(p, L)

        def _light_draw(self, p, L, locked=False):
            sel = L["sel"]
            a = 255 if sel else 120
            rgb = L["rgb"]
            kind = L.get("kind")
            hs = L["lhandles"]
            if kind == "spot" and L.get("loval"):
                self._oval(p, L["loval"], rgb, a, sel)
            elif kind == "spot" and hs:
                c = hs[0]
                r = math.hypot(hs[1][0] - c[0], hs[1][1] - c[1]) if len(hs) == 2 else 12.0
                p.setBrush(_qc(rgb, 35 if sel else 18))
                p.setPen(self._pen(_qc(rgb, a), 2.0 if sel else 1.2, QtCore.Qt.DashLine))
                p.drawEllipse(QP(c[0], c[1]), r, r)
                p.setPen(self._pen(_qc(rgb, a), 1.2))
                p.drawLine(QP(c[0] - 6, c[1]), QP(c[0] + 6, c[1]))
                p.drawLine(QP(c[0], c[1] - 6), QP(c[0], c[1] + 6))
            elif kind == "licht" and hs:
                c = hs[0]
                p.setPen(self._pen(_qc(rgb, a), 1.6))
                p.setBrush(_qc(rgb, a))
                p.drawEllipse(QP(c[0], c[1]), 6, 6)
                for k in range(8):
                    ang = k * math.pi / 4.0
                    p.drawLine(QP(c[0] + 9 * math.cos(ang), c[1] + 9 * math.sin(ang)),
                               QP(c[0] + 13 * math.cos(ang), c[1] + 13 * math.sin(ang)))
                if len(hs) == 2:
                    self._shadowed_line(p, [hs[0][:2], hs[1][:2]], _qc(rgb, a, 0.6), 1.5)
            if L.get("loval"):
                hs = []                              # _oval draws the handles
            # Handles
            for x, y, role in hs:
                p.setPen(self._pen(QtGui.QColor(0, 0, 0, 170), 1.5))
                p.setBrush(QtGui.QColor(255, 250, 235, a) if role == "A"
                           else QtGui.QColor(35, 35, 42, a))
                p.drawEllipse(QP(x, y), 4.5 if sel else 3.5, 4.5 if sel else 3.5)
            nh = hs or L.get("lhandles") or []
            if sel and nh and ctl.show_name(True):
                p.setPen(QtGui.QColor(255, 255, 255, 230))
                p.drawText(QP(nh[0][0] + 9, nh[0][1] - 8), L["name"])
                if kind == "spot" and not locked:       # 0.44.3.5: info field on spots too
                    self._info_line(p, (nh[0][0] - 5, nh[0][1] + 2), L["id"])

        def _oval(self, p, ov, rgb, a, sel, preview=False):
            outer = QtGui.QPolygonF([QP(*q) for q in ov.get("outer", []) if q is not None])
            inner = QtGui.QPolygonF([QP(*q) for q in ov.get("inner", []) if q is not None])
            foot = ov.get("foot")
            if foot:
                # real pool on the geometry: strong; the oval only as a
                # construction line (selected) for the handles
                col = _qc(rgb, a)
                p.setBrush(QtCore.Qt.NoBrush)
                for seg in foot.get("outer", []):
                    if len(seg) > 1:
                        pl = QtGui.QPolygonF([QP(*q) for q in seg])
                        p.setPen(self._pen(QtGui.QColor(0, 0, 0, 110), 3.4))
                        p.drawPolyline(pl)
                        p.setPen(self._pen(col, 2.0 if sel else 1.3))
                        p.drawPolyline(pl)
                for seg in foot.get("inner", []):
                    if len(seg) > 1:
                        p.setPen(self._pen(col, 1.0, QtCore.Qt.DashLine))
                        p.drawPolyline(QtGui.QPolygonF([QP(*q) for q in seg]))
                # 0.55.0 (Leonard 25.11.: "still quite messy"): no helper ellipse
                # in the floor plane any more -- it did not lie on the real pool
                outer = QtGui.QPolygonF()            # don't draw the oval's fill/edge again
                inner = QtGui.QPolygonF()
            if len(outer) >= 3:
                path = QtGui.QPainterPath()
                path.addPolygon(outer)
                path.closeSubpath()
                if len(inner) >= 3:
                    pi = QtGui.QPainterPath()
                    pi.addPolygon(inner)
                    pi.closeSubpath()
                    p.setPen(QtCore.Qt.NoPen)
                    p.setBrush(_qc(rgb, 22 if not preview else 35))
                    p.drawPath(path.subtracted(pi))     # soft edge
                    p.setBrush(_qc(rgb, 45 if not preview else 60))
                    p.drawPath(pi)                       # full core
                col = QtGui.QColor(255, 220, 140, 235) if preview else _qc(rgb, a)
                p.setBrush(QtCore.Qt.NoBrush)
                p.setPen(self._pen(QtGui.QColor(0, 0, 0, 100), 3.0))
                p.drawPath(path)
                p.setPen(self._pen(col, 1.8 if sel else 1.2))
                p.drawPath(path)
                if len(inner) >= 3:
                    p.setPen(self._pen(col, 1.0, QtCore.Qt.DashLine))
                    p.drawPolygon(inner)
            if not sel and not preview:
                return
            for x, y, role in ov.get("handles", []):
                if role not in SPOT_ROLES:
                    continue                             # 0.55.0: only the cross (center)
                p.setPen(self._pen(QtGui.QColor(0, 0, 0, 180), 1.2))
                if role == "C":
                    p.setBrush(QtGui.QColor(255, 250, 235))
                    p.drawEllipse(QP(x, y), 4.0, 4.0)
                    p.setPen(self._pen(QtGui.QColor(255, 250, 235, 200), 1.0))
                    p.drawLine(QP(x - 8, y), QP(x + 8, y))
                    p.drawLine(QP(x, y - 8), QP(x, y + 8))
                elif role == "M":
                    p.setBrush(QtGui.QColor(255, 200, 90))
                    p.drawPolygon(QtGui.QPolygonF([QP(x, y - 6), QP(x + 6, y), QP(x, y + 6), QP(x - 6, y)]))
                elif role == "W":
                    p.setBrush(QtGui.QColor(255, 250, 235))
                    p.drawRect(QtCore.QRectF(x - 4, y - 4, 8, 8))
                else:
                    p.setBrush(QtCore.Qt.NoBrush)
                    p.setPen(self._pen(QtGui.QColor(255, 250, 235, 230), 1.5))
                    p.drawEllipse(QP(x, y), 4.5, 4.5)

        def _fx_preview(self, e, fx):
            """Approximate preview while dragging a highlight handle (0.32.2):
            move/scale lines instead of recomputing."""
            g = ctl.g
            gh = ctl.ghost
            sh = ctl.shape
            if sh is not None and sh["id"] == e["id"] and sh.get("fx"):
                return sh["fx"]                    # 0.52.0: shape via wheel
            if g is None and gh is not None and gh["id"] == e["id"] and ctl.hide_id() == e["id"]:
                return gh["fxlive"] or {"border": [], "core": [], "tail": [], "handles": [],
                                        "kind": fx.get("kind")}
            if g is None or (g.get("L") or {}).get("id") != e["id"]:
                return fx
            if g.get("fxlive") and g["mode"] in ("aim", "handle"):
                live = dict(g["fxlive"])
                live["handles"] = fx["handles"]
                return live
            if g["mode"] not in ("fx", "fxmove"):
                return fx
            dx, dy = g["b"][0] - g["a"][0], g["b"][1] - g["a"][1]
            if math.hypot(dx, dy) < CLICK_PX:
                g["fx0"] = fx                      # 0.51.5: outline from the start of the drag
                return fx
            g.setdefault("fx0", fx)
            if g["mode"] == "fx" and ctl.size_warp(g):
                # 0.51.5 (Leonard: "while dragging the corners the preview jumps
                # wildly back and forth ... stick to the mouse"): outline from the start
                # stretched, the handle sits under the mouse
                from qkCore import handlewarp as HW
                f0 = g["fx0"]
                if g.get("line"):                        # 0.51.10: only grab point and opposite point
                    f0 = g.get("fx0l") or HW.line_fx(g["fx0"], str(g.get("idx")), g["grab"]) or g["fx0"]
                    g["fx0l"] = f0
                w = HW.warp_preview(f0, ctl._fx_role(g), ctl.fx_target(g),
                                    grab=ctl.fx_target(dict(g, b=g["a"])))     # 0.51.9: from the grab point
                if w is not None:
                    g["fxlive"] = w
                    return w
            if g.get("fxlive"):
                return g["fxlive"]                 # really recomputed (0.32.3)
            if ctl.edge_mouse(g):
                return g["fx0"]                    # 0.51.12: the outline from the start until the real preview arrives
            hs = {h[2]: h[:2] for h in fx["handles"]}
            H = hs.get("H")
            if H is None:
                pts = [q for ln in fx["border"] for q in ln]
                H = (sum(q[0] for q in pts) / len(pts), sum(q[1] for q in pts) / len(pts)) if pts else (0, 0)
            tr = lambda ln: [(q[0] + dx, q[1] + dy) for q in ln]

            def sc(ln, k):
                return [(H[0] + (q[0] - H[0]) * k, H[1] + (q[1] - H[1]) * k) for q in ln]
            out = dict(fx)
            role = g.get("idx")
            if g["mode"] == "fxmove":
                for key in ("border", "core", "tail"):
                    out[key] = [tr(ln) for ln in fx[key]]
                out["handles"] = [(h[0] + dx, h[1] + dy, h[2]) for h in fx["handles"]]
                return out
            if role == "H":
                out["core"] = [tr(ln) for ln in fx["core"]]
                out["tail"] = [tr(ln) for ln in fx["tail"]]
                out["handles"] = [(h[0] + dx, h[1] + dy, h[2]) if h[2] in ("H", "K", "F") else h
                                  for h in fx["handles"]]
                return out
            h0 = hs.get(role)
            if h0 is None:
                return fx
            r0 = math.hypot(h0[0] - H[0], h0[1] - H[1])
            r1 = math.hypot(h0[0] + dx - H[0], h0[1] + dy - H[1])
            k = r1 / r0 if r0 > 1e-6 else 1.0
            if role == "K":
                out["core"] = [sc(ln, k) for ln in fx["core"]]
                out["tail"] = [sc(ln, k) for ln in fx["tail"]]
                keys = ("K", "F")
            elif role == "F":
                out["tail"] = [sc(ln, k) for ln in fx["tail"]]
                keys = ("F",)
            else:
                out["border"] = [sc(ln, k) for ln in fx["border"]]
                keys = ("Z",)
            out["handles"] = [(H[0] + (h[0] - H[0]) * k, H[1] + (h[1] - H[1]) * k, h[2]) if h[2] in keys else h
                              for h in fx["handles"]]
            return out

        def _spot_handle(self, p, x, y, letter, idx, col):
            """Handles of a spot (0.34) -- as in the Scrim editor; colour = spot colour."""
            c = QtGui.QColor(255, 250, 235) if col is None else _qc(col, 255)
            small = idx > 0
            p.setPen(self._pen(QtGui.QColor(0, 0, 0, 190), 1.2))
            if letter == "H":
                p.setBrush(c)
                r = 3.5 if small else 4.5
                p.drawEllipse(QP(x, y), r, r)
                p.setPen(self._pen(QtGui.QColor(255, 250, 235, 210), 1.0))
                L = 7 if small else 10
                p.drawLine(QP(x - L, y), QP(x - r - 1, y))
                p.drawLine(QP(x + r + 1, y), QP(x + L, y))
                p.drawLine(QP(x, y - L), QP(x, y - r - 1))
                p.drawLine(QP(x, y + r + 1), QP(x, y + L))
                if idx > 0:
                    f = p.font()
                    p.setPen(QtGui.QColor(255, 255, 255, 200))
                    p.drawText(QP(x + 6, y - 6), str(idx + 1))
            elif letter == "K":
                p.setBrush(QtGui.QColor(255, 250, 235))
                p.drawRect(QtCore.QRectF(x - 3.5, y - 3.5, 7, 7))
            elif letter == "F":
                p.setBrush(QtCore.Qt.NoBrush)
                p.setPen(self._pen(QtGui.QColor(255, 250, 235, 230), 1.5))
                p.drawEllipse(QP(x, y), 4.5, 4.5)
            elif letter == "T":
                p.setBrush(QtGui.QColor(160, 230, 160))
                p.drawPolygon(QtGui.QPolygonF([QP(x, y - 5), QP(x + 5, y), QP(x, y + 5), QP(x - 5, y)]))

        def _fx(self, p, e):
            fx = self._fx_preview(e, e["lfx"])
            sel = e["sel"]
            locked = e.get("vis") == "lock"
            g_ = ctl.g
            hh_ = getattr(ctl, "hover_hit", None)
            busy = (g_ is not None and (g_.get("L") or {}).get("id") == e["id"]) or \
                (hh_ is not None and isinstance(hh_[1], dict) and hh_[1].get("id") == e["id"])
            licht = fx.get("kind") == "licht"
            # 0.44.4.8 (Leonard: "I find the handles and symbols very confusing"):
            # selected = outline + edges (lamp mode: outline as Scrim + lamps);
            # the light pool (Illuminate) keeps the compact ring
            simple = sel and not locked and not licht
            compact = sel and not ctl.full_outline and not locked and licht
            lamps = simple and ctl.lamp_mode
            p.save()
            if compact:
                ring = ctl.fx_ring(e)
                if ring is not None:
                    p.setBrush(QtCore.Qt.NoBrush)
                    for col_, w_ in ((QtGui.QColor(0, 0, 0, 150), 3.2), (_qc(e["rgb"], 240), 1.8)):
                        p.setPen(self._pen(col_, w_))
                        p.drawEllipse(QP(*ring), RING_PX, RING_PX)
                    if ctl.show_name(True):
                        self._tag(p, (ring[0] + 2, ring[1] - 2), e["name"])
                    if not ctl.grad_hides_handles(e["id"]):
                        self._info_line(p, (ring[0] + 2, ring[1] - 2), e["id"])
                if not busy:
                    fx = dict(fx, border=[], core=[], tail=[], faint=[])
                else:
                    p.setOpacity(0.45)
            if simple:
                fx = dict(fx, core=[], tail=[])          # gradient lines only as lamp symbol
                c_ = ctl.fx_ring(e)
                if lamps:                                # name above the Scrim, not on the lamps
                    bp = [q for ln in fx["border"] for q in ln]
                    if bp:
                        c_ = (min(q[0] for q in bp) - 2, min(q[1] for q in bp) - 6)
                if c_ is not None:
                    if ctl.show_name(e.get("sel")):
                        self._tag(p, (c_[0] + 2, c_[1] - 2), e["name"])
                    if not ctl.grad_hides_handles(e["id"]) and not lamps:
                        self._info_line(p, (c_[0] + 2, c_[1] - 2), e["id"])
            if locked:
                p.setOpacity(0.28)
                sel = False
            rgb = e["rgb"]
            if fx.get("glow"):
                self._glow(p, fx["glow"])                 # 0.52.0: light instead of lines
            self._fx_lines(p, e, fx, sel, lamps, licht)   # 0.50.0: from the line layer
            # 0.50.0 (A2): the dragged handle sits at the mouse
            drag_role, drag_at = None, None
            if g_ is not None and g_.get("mode") == "fx" and (g_.get("L") or {}).get("id") == e["id"] \
                    and math.hypot(g_["b"][0] - g_["a"][0], g_["b"][1] - g_["a"][1]) >= CLICK_PX:
                drag_role, drag_at = str(g_.get("idx")), ctl.fx_target(g_)
            if lamps:
                p.setOpacity(1.0)
                self._lamp_syms(p, e, fx)
            elif sel and not ctl.grad_hides_handles(e["id"]):   # 0.44.3.3: open gradient shows its points
                p.setOpacity(1.0)                            # handles always clear
                for hh_ in fx["handles"]:
                    x, y, role = hh_[0], hh_[1], hh_[2]
                    if simple and not ctl._normal_role(e, role):
                        continue                             # 0.44.4.8: lamps only in lamp mode
                    if role == drag_role:
                        x, y = snap_handle((x, y), drag_at)
                    spot_col = hh_[3] if len(hh_) > 3 else None
                    if len(role) > 1 and role[1:].isdigit():
                        self._spot_handle(p, x, y, role[0], int(role[1:]), spot_col)
                        continue
                    p.setPen(self._pen(QtGui.QColor(0, 0, 0, 180), 1.2))
                    if role == "H":
                        p.setBrush(QtGui.QColor(255, 250, 235))
                        p.drawEllipse(QP(x, y), 4.0, 4.0)
                        p.setPen(self._pen(QtGui.QColor(255, 250, 235, 210), 1.0))
                        p.drawLine(QP(x - 9, y), QP(x + 9, y))
                        p.drawLine(QP(x, y - 9), QP(x, y + 9))
                    elif role == "K":
                        p.setBrush(QtGui.QColor(255, 250, 235))
                        p.drawRect(QtCore.QRectF(x - 3.5, y - 3.5, 7, 7))
                    elif role == "F":
                        p.setBrush(QtCore.Qt.NoBrush)
                        p.setPen(self._pen(QtGui.QColor(255, 250, 235, 230), 1.5))
                        p.drawEllipse(QP(x, y), 4.5, 4.5)
                    elif role in ("W", "V", "W-", "V-"):
                        # 0.44.4.8: edges = a square like the corner (one handle shape)
                        p.setBrush(QtGui.QColor(255, 250, 235))
                        p.drawRect(QtCore.QRectF(x - 4, y - 4, 8, 8))
                    else:                            # Z: corner
                        p.setBrush(QtGui.QColor(255, 250, 235))
                        p.drawRect(QtCore.QRectF(x - 4, y - 4, 8, 8))
                hs = fx["handles"]
                if hs and not compact and not simple:
                    p.setPen(QtGui.QColor(255, 255, 255, 220))
                    p.drawText(QP(hs[0][0] + 10, hs[0][1] - 9), e["name"])
            p.restore()

        def _fx_strokes(self, p, parts, sel, lamps, licht, rgb):
            """Effect lines of a light: faint (beside the area), outline
            (dark underlay), core (dashed), falloff (dotted)."""
            faint, border, core, tail = (thin_lines(part) for part in parts)   # 0.50.0
            col = _qc(rgb, 230 if sel else 110)
            bcol = _qc(rgb, 150 if sel else 70)              # 0.51.2: subtler outline (Leonard)
            outl = QtGui.QColor(0, 0, 0, 55 if sel else 30)
            p.setBrush(QtCore.Qt.NoBrush)
            for ln in faint:
                if len(ln) > 1:
                    p.setPen(self._pen(_qc(rgb, 90 if sel else 45), 1.0, QtCore.Qt.DashLine))
                    p.drawPolyline(QtGui.QPolygonF([QP(*q) for q in ln]))
            for ln in border:
                if len(ln) > 1:
                    pl = QtGui.QPolygonF([QP(*q) for q in ln])
                    p.setPen(self._pen(outl, 2.2 if sel else 1.6))
                    p.drawPolyline(pl)
                    if lamps:                            # Scrim: dashed, lamps in front
                        p.setPen(self._pen(_qc(rgb, 130), 1.0, QtCore.Qt.DashLine))
                    else:
                        p.setPen(self._pen(bcol, 1.1 if sel else 0.8))
                    p.drawPolyline(pl)
            dash = QtCore.Qt.DashLine
            for ln in core:
                if len(ln) > 1:
                    p.setPen(self._pen(col if not licht else _qc(rgb, 200 if sel else 100),
                                       1.4 if sel else 1.0, dash))
                    p.drawPolyline(QtGui.QPolygonF([QP(*q) for q in ln]))
            for ln in tail:
                if len(ln) > 1:
                    p.setPen(self._pen(col, 1.0, QtCore.Qt.DotLine))
                    p.drawPolyline(QtGui.QPolygonF([QP(*q) for q in ln]))

        def _fx_lines(self, p, e, fx, sel, lamps, licht):
            """0.50.0 (Review 0.49, A3): draw a light's lines once into an
            image and afterwards only copy it as long as they are the same
            lines. Measured: 44 ms per redraw versus 5 ms copying --
            and it was redrawn on every mouse move. The image covers only
            the rectangle around the lines. Same lines = same lists
            (the image holds them, so a mix-up via id() is
            ruled out) and the same drawing style."""
            parts = (fx.get("faint") or [], fx["border"], fx["core"], fx["tail"])
            rgb = tuple(e["rgb"])
            npts = sum(len(ln) for part in parts for ln in part)
            if npts < LINE_CACHE_MIN:
                self._fx_strokes(p, parts, sel, lamps, licht, rgb)
                return
            try:
                scale = float(p.deviceTransform().m11()) or 1.0
            except Exception:
                scale = 1.0
            key = (bool(sel), bool(lamps), bool(licht), rgb, round(scale, 4))
            cache = self.__dict__.setdefault("_linec", {})
            c = cache.get(e["id"])
            if c is None or c["key"] != key or len(c["refs"]) != 4 or \
                    any(a is not b and (a or b) for a, b in zip(c["refs"], parts)):
                box = line_box(parts, LINE_CACHE_PAD)
                wpx = int(math.ceil(box[2] * scale)) if box else 0
                hpx = int(math.ceil(box[3] * scale)) if box else 0
                if not box or wpx < 1 or hpx < 1 or wpx * hpx > LINE_CACHE_MAX_PX:
                    cache.pop(e["id"], None)             # too large for an image: direct
                    self._fx_strokes(p, parts, sel, lamps, licht, rgb)
                    return
                x0 = math.floor(box[0] * scale) / scale  # snap to whole device pixels
                y0 = math.floor(box[1] * scale) / scale
                img = QtGui.QImage(wpx + 1, hpx + 1, QtGui.QImage.Format_ARGB32_Premultiplied)
                img.fill(QtCore.Qt.transparent)
                ip = QtGui.QPainter(img)
                try:
                    ip.setRenderHint(QtGui.QPainter.Antialiasing, True)
                    ip.scale(scale, scale)
                    ip.translate(-x0, -y0)
                    self._fx_strokes(ip, parts, sel, lamps, licht, rgb)
                finally:
                    ip.end()
                img.setDevicePixelRatio(scale)
                if len(cache) >= LINE_CACHE_LIGHTS:
                    cache.pop(next(iter(cache)))
                c = cache[e["id"]] = {"key": key, "refs": parts, "img": img, "at": (x0, y0)}
                ctl._line_builds = ctl.__dict__.get("_line_builds", 0) + 1
            p.drawImage(QP(*c["at"]), c["img"])

        def _lamp_syms(self, p, e, fx):
            """0.44.4.8: lamps as one symbol -- circle (round) or start line with
            arrow to the 50 % point (gradient; symmetric: arrows to both sides).
            The active lamp is orange."""
            g = ctl.g
            dragging = g is not None and g.get("fxlive") and (g.get("L") or {}).get("id") == e["id"]
            src = (fx.get("lamps") if dragging else None) or e["lfx"].get("lamps") or []
            n = ctl._lamp_count(e.get("id"))
            foc = ctl.lamp_focus or {}
            for d in src:
                i = int(d.get("i", 0))
                if i >= n:
                    continue
                act = foc.get("id") == e["id"] and foc.get("index") == i
                c_on = QtGui.QColor(255, 190, 80) if act else _qc(d.get("col") or (1, 1, 1), 245)
                w = 2.4 if act else 1.7
                p.setBrush(QtCore.Qt.NoBrush)
                if act:                                  # 0.44.4.11: falloff dashed
                    for ln in d.get("ring10") or []:
                        if len(ln) > 1:
                            p.setPen(self._pen(c_on, 1.3, QtCore.Qt.DashLine))
                            p.drawPolyline(QtGui.QPolygonF([QP(*q) for q in ln]))
                lines = d.get("line") if d.get("shape", 0.0) >= 0.5 else d.get("ring")
                for ln in lines or []:
                    if len(ln) > 1:
                        pl = QtGui.QPolygonF([QP(*q) for q in ln])
                        p.setPen(self._pen(QtGui.QColor(0, 0, 0, 170), w + 1.6))
                        p.drawPolyline(pl)
                        p.setPen(self._pen(c_on, w))
                        p.drawPolyline(pl)
                c = d.get("c")
                if d.get("shape", 0.0) >= 0.5:
                    for k in ("tip", "tip2"):
                        t = d.get(k)
                        if c is None or t is None:
                            continue
                        self._lamp_arrow(p, c, t, c_on, w, k == "tip")
                elif c is not None:
                    dm = d.get("diamond")
                    if act and dm is not None:               # 0.44.4.11: tilt diamond on the stem
                        tcol = QtGui.QColor(160, 230, 160, 235)
                        p.setPen(self._pen(tcol, 1.5))
                        p.drawLine(QP(*c), QP(*dm))
                        p.setBrush(tcol)
                        p.drawPolygon(QtGui.QPolygonF([QP(dm[0], dm[1] - 6), QP(dm[0] + 6, dm[1]),
                                                       QP(dm[0], dm[1] + 6), QP(dm[0] - 6, dm[1])]))
                    p.setPen(self._pen(QtGui.QColor(0, 0, 0, 170), 1.0))
                    p.setBrush(c_on)
                    p.drawEllipse(QP(*c), 4.0 if act else 2.5, 4.0 if act else 2.5)
                    if act:                                  # cross as before
                        p.setPen(self._pen(c_on, 1.6))
                        for a_, b_ in (((-10, 0), (-6, 0)), ((6, 0), (10, 0)), ((0, -10), (0, -6)), ((0, 6), (0, 10))):
                            p.drawLine(QP(c[0] + a_[0], c[1] + a_[1]), QP(c[0] + b_[0], c[1] + b_[1]))
                if c is not None and n > 1:
                    p.setPen(QtGui.QColor(255, 255, 255, 210))
                    p.drawText(QP(c[0] + 6, c[1] - 6), str(i + 1))

        def _glow(self, p, gl):
            """0.52.0: the reflection as bright, soft light over the image."""
            img = gl.get("_q")
            if img is None:
                import numpy as np
                a = np.frombuffer(gl["a"], dtype=np.uint8).astype(np.uint32)
                r_, g_, b_ = GLOW_RGB
                px_ = (a << 24) | ((a * r_ // 255) << 16) | ((a * g_ // 255) << 8) | (a * b_ // 255)
                buf = px_.astype(np.uint32).tobytes()
                img = QtGui.QImage(buf, gl["w"], gl["h"], gl["w"] * 4,
                                   QtGui.QImage.Format_ARGB32_Premultiplied).copy()
                gl["_q"] = img
            p.save()
            tr = QtGui.QTransform(gl["ux"][0], gl["ux"][1], gl["uy"][0], gl["uy"][1], gl["o"][0], gl["o"][1])
            p.setTransform(tr, True)
            p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
            p.setOpacity(p.opacity() * GLOW_OPACITY)
            p.drawImage(QP(0, 0), img)
            p.restore()

        def _lamp_arrow(self, p, a, b, col, w, handle):
            dx, dy = b[0] - a[0], b[1] - a[1]
            L = math.hypot(dx, dy)
            if L < 2.0:
                return
            ux, uy = dx / L, dy / L
            h = min(11.0, 0.5 * L)
            tip = QtGui.QPolygonF([QP(*b), QP(b[0] - ux * h - uy * h * 0.55, b[1] - uy * h + ux * h * 0.55),
                                   QP(b[0] - ux * h + uy * h * 0.55, b[1] - uy * h - ux * h * 0.55)])
            for c_, w_ in ((QtGui.QColor(0, 0, 0, 170), w + 1.6), (col, w)):
                p.setPen(self._pen(c_, w_))
                p.drawLine(QP(*a), QP(b[0] - ux * h * 0.6, b[1] - uy * h * 0.6))
            p.setPen(self._pen(QtGui.QColor(0, 0, 0, 170), 1.0))
            p.setBrush(col if handle else QtGui.QColor(col.red(), col.green(), col.blue(), 120))
            p.drawPolygon(tip)

        # --------------------------------------------------------- Gesture
        def _scrim(self, p, S):
            """0.39.3: Scrim as a rectangle on its plane, handles at corners/edges."""
            g = ctl.edit_g()
            if g is not None and g.get("mode") == "scrim" and g["L"]["id"] == S["id"] and g.get("scrimq"):
                return                                   # while dragging the preview shows it
            col = _qc(S.get("rgb", (1, 1, 1)), 255)
            p.save()
            poly = QtGui.QPolygonF([QP(*q) for q in S["lc"]])
            if S["sel"]:
                p.setBrush(QtGui.QColor(255, 250, 235, 45))
                p.setPen(self._pen(QtGui.QColor(255, 250, 235, 240), 1.8))
            else:
                p.setBrush(QtCore.Qt.NoBrush)
                p.setPen(self._pen(_qc(S.get("rgb", (1, 1, 1)), 170), 1.2, QtCore.Qt.DashLine))
            p.drawPolygon(poly)
            if S["sel"]:
                p.setPen(self._pen(QtGui.QColor(30, 30, 30, 220), 1.0))
                p.setBrush(QtGui.QColor(255, 250, 235, 245))
                r = 4.5
                for q in S["lc"]:
                    p.drawRect(QtCore.QRectF(q[0] - r, q[1] - r, 2 * r, 2 * r))
                p.setBrush(col)
                for q in S["le"].values():
                    p.drawEllipse(QP(*q), 3.5, 3.5)
                mv = S.get("lmove")                          # 0.40.7: move handle
                if mv:
                    p.setPen(self._pen(QtGui.QColor(30, 30, 30, 220), 1.0))
                    p.setBrush(QtGui.QColor(255, 250, 235, 230))
                    p.drawEllipse(QP(*mv), 6.0, 6.0)
                    p.setPen(self._pen(QtGui.QColor(40, 40, 40, 230), 1.2))
                    p.drawLine(QP(mv[0] - 3.5, mv[1]), QP(mv[0] + 3.5, mv[1]))
                    p.drawLine(QP(mv[0], mv[1] - 3.5), QP(mv[0], mv[1] + 3.5))
                self._lamps(p, S)
                self._flags(p, S)
                g_ = ctl.g
                if g_ is not None and g_.get("gradline") and g_["L"]["id"] == S["id"]:
                    A, B = g_["a"], g_["b"]                  # gradient: bright -> dark
                    grad = QtGui.QLinearGradient(QP(*A), QP(*B))
                    grad.setColorAt(0.0, QtGui.QColor(255, 235, 180, 255))
                    grad.setColorAt(1.0, QtGui.QColor(60, 50, 40, 255))
                    p.setPen(QtGui.QPen(QtGui.QBrush(grad), 4.0))
                    p.drawLine(QP(*A), QP(*B))
            p.restore()

        def _card(self, p, C):
            """0.40.4: Flag -- shadow rectangle on the product, card, connection."""
            g = ctl.edit_g()
            if g is not None and g.get("mode") == "card" and g["L"]["id"] == C["id"] and g.get("scrimq"):
                return                                   # while dragging the preview shows it
            p.save()
            sel = C["sel"]
            # 0.44.3.9 (Leonard: "so you see what you are doing"): no fill --
            # the real shadow in the image stays visible; dark underline for
            # contrast on a light background
            poly = QtGui.QPolygonF([QP(*q) for q in C["lc"]])
            p.setBrush(QtCore.Qt.NoBrush)
            if sel:
                p.setPen(self._pen(QtGui.QColor(0, 0, 0, 120), 2.6))
                p.drawPolygon(poly)
            p.setPen(self._pen(QtGui.QColor(215, 222, 235, 235 if sel else 130), 1.2 if sel else 1.0,
                               QtCore.Qt.SolidLine if sel else QtCore.Qt.DashLine))
            p.drawPolygon(poly)
            if len(C["lk"]) >= 3 and sel:               # the card itself: dotted only
                p.setPen(self._pen(QtGui.QColor(170, 180, 200, 140), 1.0, QtCore.Qt.DotLine))
                p.drawPolygon(QtGui.QPolygonF([QP(*q) for q in C["lk"]]))
            if sel:
                p.setPen(self._pen(QtGui.QColor(30, 30, 30, 220), 1.0))
                p.setBrush(QtGui.QColor(200, 210, 230, 245))
                for q in C["lc"]:
                    p.drawRect(QtCore.QRectF(q[0] - 3.5, q[1] - 3.5, 7, 7))
                for q in C["le"].values():
                    p.drawEllipse(QP(*q), 3.0, 3.0)
            p.restore()
            if ctl.brush == "flag":
                self._card_soft(p, C)

        def _pool_edge(self, p, P):
            """0.44.3.10: edge of a spot's light pool, thin dashed -- a
            flag outside casts no shadow. P: {"outer": [[(x, y), ...]], "rgb"}
            in kit pixels (ML.spot_pools)."""
            m = self._m or ctl._mapper()
            if m is None:
                return
            segs = [[m(*q) for q in seg if q is not None] for seg in P.get("outer", [])]
            L = P
            p.save()
            p.setBrush(QtCore.Qt.NoBrush)
            for seg in segs:
                pts = [QP(*q) for q in seg if q is not None]
                if len(pts) < 2:
                    continue
                pl = QtGui.QPolygonF(pts)
                p.setPen(self._pen(QtGui.QColor(0, 0, 0, 90), 2.4))
                p.drawPolyline(pl)
                p.setPen(self._pen(_qc(L.get("rgb", (1, 1, 1)), 170), 1.0, QtCore.Qt.DashLine))
                p.drawPolyline(pl)
            p.restore()

        def _card_soft(self, p, C):
            """0.44.3.9: line "soft 15 %" below the flag (drag / wheel) -- remembers
            its box for ctl.card_soft_hit."""
            soft = ctl.card_soft_display(C)
            txt = "soft %d %%" % round(100.0 * soft) if soft is not None else "soft –"
            lit = C.get("lit")                           # 0.44.3.10: in the spot's light?
            out = lit is not None and lit < 0.5
            if lit is not None and lit < 0.999:
                txt += " · outside the light" if out else " · partly outside the light"
            p.save()
            f = QtGui.QFont(p.font())
            f.setPointSizeF(max(7.5, f.pointSizeF() - 1.5))
            p.setFont(f)
            fm = QtGui.QFontMetrics(f)
            tw, th = fm.horizontalAdvance(txt), fm.height()
            xs = [q[0] for q in C["lc"]]
            ys = [q[1] for q in C["lc"]]
            x = 0.5 * (min(xs) + max(xs)) - 0.5 * tw
            y = max(ys) + 6 + fm.ascent()
            if y + 4 > self.height():
                y = min(ys) - 6
            x = min(max(4.0, x), self.width() - tw - 4)
            for _k in range(6):                          # not onto another line
                if not any(abs(b[1] - (y - fm.ascent())) < th and b[0] < x + tw and x < b[0] + b[2]
                           for b in ctl.card_boxes.values()):
                    break
                y += th + 1
            g = ctl.g
            act = g is not None and g.get("mode") == "cardsoft" and g["L"]["id"] == C["id"]
            hv = getattr(ctl, "hover_card_soft", None) == C["id"]
            a = 245 if (act or hv) else (215 if C["sel"] else 140)
            p.setPen(QtGui.QColor(0, 0, 0, 170))
            p.drawText(QP(x + 1, y + 1), txt)
            p.setPen(QtGui.QColor(255, 190, 90, a) if out else QtGui.QColor(225, 232, 245, a))
            p.drawText(QP(x, y), txt)
            if act or hv:
                p.drawLine(QP(x, y + 2), QP(x + tw, y + 2))
            ctl.card_boxes[C["id"]] = (x, y - fm.ascent(), tw, th)
            p.restore()

        def _mark(self, p, M):
            """0.44.3.9: small symbol of a light with name (Select: click
            selects; Flag: the selected light instead of ring and handles)."""
            hh_ = getattr(ctl, "hover_hit", None)
            hot = hh_ is not None and hh_[0] == "mark" and isinstance(hh_[1], dict) and \
                hh_[1].get("id") == M["id"]
            sel = bool(M.get("sel"))
            x, y = M["lc"]
            p.save()
            if M.get("vis") == "lock":
                p.setOpacity(0.35)
            r = MARK_R + (1.5 if hot else 0.0)
            col = _qc(M.get("rgb", (1, 1, 1)), 240 if (hot or sel) else 200)
            p.setPen(self._pen(QtGui.QColor(0, 0, 0, 180), 1.2))
            p.setBrush(col)
            kind = M.get("type")
            if kind == "spot":
                p.drawEllipse(QP(x, y), r, r)
                p.setBrush(QtCore.Qt.NoBrush)
                p.drawEllipse(QP(x, y), r * 0.45, r * 0.45)
            elif kind == "kugel":
                p.drawPolygon(QtGui.QPolygonF([QP(x, y - r * 1.2), QP(x + r * 1.2, y),
                                               QP(x, y + r * 1.2), QP(x - r * 1.2, y)]))
            else:
                p.drawRoundedRect(QtCore.QRectF(x - r, y - r * 0.8, 2 * r, 1.6 * r), 1.5, 1.5)
            if sel:
                p.setBrush(QtCore.Qt.NoBrush)
                p.setPen(self._pen(QtGui.QColor(255, 255, 255, 230), 1.3))
                p.drawEllipse(QP(x, y), r + 3.5, r + 3.5)
            if not ctl.show_name(sel or hot):            # 0.51.9: text only on the selected light / off
                ctl.mark_boxes[M["id"]] = (x - r, y - r, 2 * r, 2 * r)   # the symbol stays grabbable
                p.restore()
                return
            f = QtGui.QFont(p.font())
            f.setPointSizeF(max(7.5, f.pointSizeF() - 1.5))
            p.setFont(f)
            fm = QtGui.QFontMetrics(f)
            name = M.get("name", "")
            tw, th = fm.horizontalAdvance(name), fm.height()
            tx = x + r + 6
            if tx + tw > self.width() - 4:
                tx = x - r - 6 - tw
            ty = y + 0.5 * fm.ascent() - 1
            p.setPen(QtGui.QColor(0, 0, 0, 170))
            p.drawText(QP(tx + 1, ty + 1), name)
            p.setPen(QtGui.QColor(255, 240, 210, 245 if (hot or sel) else 180))
            p.drawText(QP(tx, ty), name)
            ctl.mark_boxes[M["id"]] = (tx, ty - fm.ascent(), tw, th)
            p.restore()

        def _bg(self, p):
            """0.40.2: image frame and light pools on the backdrop."""
            B = ctl.bg_label()
            if B is None:
                return
            p.save()
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(self._pen(QtGui.QColor(160, 200, 255, 160), 1.2, QtCore.Qt.DashLine))
            p.drawPolygon(QtGui.QPolygonF([QP(*q) for q in B["frame"]]))
            spec, light = (ctl.data or {}).get("bgvis", (False, False))      # 0.40.3
            lab = "Backdrop: " + (" + ".join(([ "reflection"] if spec else []) + (["light"] if light else []))
                                     or "camera only") + "  (right-click)"
            p.setPen(QtGui.QColor(190, 220, 255, 220))
            p.drawText(QP(B["frame"][0][0] + 8, B["frame"][0][1] + 18), lab)
            g = ctl.edit_g()
            for F in B["spots"]:
                ring, outer, c = F["lring"], F["louter"], F["lc"]
                if g is not None and g.get("mode") in ("bg", "bgsize", "bgsoft") and g["idx"] == F["idx"]:
                    A, Bp = g["a"], g["b"]
                    if g["mode"] == "bg":
                        dx, dy = Bp[0] - A[0], Bp[1] - A[1]
                        T = lambda q: (q[0] + dx, q[1] + dy)
                        ring, outer, c = [T(q) for q in ring], [T(q) for q in outer], T(c)
                    else:
                        r0 = math.hypot(A[0] - c[0], A[1] - c[1]) or 1.0
                        k = math.hypot(Bp[0] - c[0], Bp[1] - c[1]) / r0
                        T = lambda q: (c[0] + (q[0] - c[0]) * k, c[1] + (q[1] - c[1]) * k)
                        if g["mode"] == "bgsize":
                            ring, outer = [T(q) for q in ring], [T(q) for q in outer]
                        else:
                            outer = [T(q) for q in outer]
                a = int(max(25, min(150, 60 * F.get("gain", 1.0))))
                p.setBrush(QtGui.QColor(200, 225, 255, a))
                p.setPen(self._pen(QtGui.QColor(190, 220, 255, 240), 1.6))
                p.drawPolygon(QtGui.QPolygonF([QP(*q) for q in ring]))
                p.setBrush(QtCore.Qt.NoBrush)
                p.setPen(self._pen(QtGui.QColor(190, 220, 255, 150), 1.0, QtCore.Qt.DashLine))
                p.drawPolyline(QtGui.QPolygonF([QP(*q) for q in outer]))
                lt = F["lt"]                             # 0.40.9: direction handle
                if g is not None and g.get("mode") == "bgtilt" and g["idx"] == F["idx"]:
                    lt = g["b"]
                elif g is not None and g.get("mode") == "bg" and g["idx"] == F["idx"]:
                    lt = (lt[0] + g["b"][0] - g["a"][0], lt[1] + g["b"][1] - g["a"][1])
                p.setPen(self._pen(QtGui.QColor(190, 220, 255, 160), 1.0, QtCore.Qt.DashLine))
                p.drawLine(QP(*c), QP(*lt))
                p.setPen(self._pen(QtGui.QColor(20, 30, 40, 220), 1.0))
                p.setBrush(QtGui.QColor(150, 200, 255, 250) if F.get("tilt", 0.0) > 0.5
                           else QtGui.QColor(210, 230, 255, 200))
                p.drawPolygon(QtGui.QPolygonF([QP(lt[0], lt[1] - 5.5), QP(lt[0] + 5.5, lt[1]),
                                               QP(lt[0], lt[1] + 5.5), QP(lt[0] - 5.5, lt[1])]))
                p.setBrush(QtGui.QColor(210, 230, 255, 255))
                p.drawEllipse(QP(*c), 5.0, 5.0)
                p.setPen(QtGui.QColor(220, 235, 255, 230))
                p.drawText(QP(c[0] + 9, c[1] - 7), "%d %%" % int(round(100 * F.get("gain", 1.0))))
            # Drag on an empty spot: new pool (center -> edge)
            if ctl.g is not None and ctl.g.get("mode") == "brush":
                A, Bp = ctl.g["a"], ctl.g["b"]
                r = math.hypot(Bp[0] - A[0], Bp[1] - A[1])
                if r >= CLICK_PX:
                    p.setBrush(QtGui.QColor(200, 225, 255, 40))
                    p.setPen(self._pen(QtGui.QColor(200, 225, 255, 220), 1.5, QtCore.Qt.DashLine))
                    p.drawEllipse(QP(*A), r, r)
            p.restore()

        def _flags(self, p, S):
            """0.40.1: flags in the Scrim -- dark circles (opaque inside, soft outside)."""
            g = ctl.edit_g()
            for F in S.get("lflags", []):
                ring, outer, c = F["lring"], F["louter"], F["lc"]
                if g is not None and g.get("mode") in ("flag", "flagsize", "flagsoft") and \
                        g["L"]["id"] == S["id"] and g["idx"] == F["idx"]:
                    A, B = g["a"], g["b"]
                    if g["mode"] == "flag":
                        dx, dy = B[0] - A[0], B[1] - A[1]
                        T = lambda q: (q[0] + dx, q[1] + dy)
                        ring, outer, c = [T(q) for q in ring], [T(q) for q in outer], T(c)
                    else:
                        r0 = math.hypot(A[0] - c[0], A[1] - c[1]) or 1.0
                        k = math.hypot(B[0] - c[0], B[1] - c[1]) / r0
                        T = lambda q: (c[0] + (q[0] - c[0]) * k, c[1] + (q[1] - c[1]) * k)
                        if g["mode"] == "flagsize":
                            ring, outer = [T(q) for q in ring], [T(q) for q in outer]
                        else:
                            outer = [T(q) for q in outer]
                a = int(60 + 140 * max(0.0, min(1.0, F.get("dens", 1.0))))
                if len(ring) > 2:
                    p.setBrush(QtGui.QColor(10, 10, 14, a))
                    p.setPen(self._pen(QtGui.QColor(140, 150, 170, 230), 1.6))
                    p.drawPolygon(QtGui.QPolygonF([QP(*q) for q in ring]))
                if len(outer) > 2:
                    p.setBrush(QtCore.Qt.NoBrush)
                    p.setPen(self._pen(QtGui.QColor(140, 150, 170, 150), 1.0, QtCore.Qt.DashLine))
                    p.drawPolyline(QtGui.QPolygonF([QP(*q) for q in outer]))
                p.setPen(self._pen(QtGui.QColor(200, 210, 230, 230), 1.0))
                p.setBrush(QtGui.QColor(20, 20, 26, 255))
                p.drawRect(QtCore.QRectF(c[0] - 4.5, c[1] - 4.5, 9, 9))

        def _lamps(self, p, S):
            """0.39.4: lamps in the Scrim -- circle 50 %, dashed 10 %, center."""
            g = ctl.edit_g()
            for Lp in S.get("llamps", []):
                ring, outer, c = Lp["lring"], Lp["louter"], Lp["lc"]
                parts, parts_o = Lp.get("lparts") or [], Lp.get("lparts_o") or []
                if g is not None and g.get("mode") in ("lamp", "lampsize", "lampsoft") and g["L"]["id"] == S["id"] \
                        and g["idx"] == Lp["idx"]:
                    parts = parts_o = []                  # 0.44.4.7: during the drag the U (moved)
                    A, B = g["a"], g["b"]
                    if g["mode"] == "lamp":
                        dx, dy = B[0] - A[0], B[1] - A[1]
                        T = lambda q: (q[0] + dx, q[1] + dy)
                        ring, outer, c = [T(q) for q in ring], [T(q) for q in outer], T(c)
                    elif g["mode"] in ("lampsize", "lampsoft"):
                        r0 = math.hypot(A[0] - c[0], A[1] - c[1]) or 1.0
                        k = math.hypot(B[0] - c[0], B[1] - c[1]) / r0
                        T = lambda q: (c[0] + (q[0] - c[0]) * k, c[1] + (q[1] - c[1]) * k)
                        if g["mode"] == "lampsize":
                            ring, outer = [T(q) for q in ring], [T(q) for q in outer]
                        else:
                            outer = [T(q) for q in outer]     # 0.40: only the softness
                a = int(max(25, min(150, 70 * Lp.get("gain", 1.0))))
                if parts:                                  # 0.44.4.7: symmetric = two straight lines
                    p.setBrush(QtCore.Qt.NoBrush)
                    p.setPen(self._pen(QtGui.QColor(255, 220, 140, 240), 1.6))
                    for ln in parts:
                        if len(ln) > 1:
                            p.drawPolyline(QtGui.QPolygonF([QP(*q) for q in ln]))
                    pen_o = self._pen(QtGui.QColor(255, 220, 140, 150), 1.0, QtCore.Qt.DashLine)
                    p.setPen(pen_o)
                    for ln in parts_o:
                        if len(ln) > 1:
                            p.drawPolyline(QtGui.QPolygonF([QP(*q) for q in ln]))
                    outer = []
                elif len(ring) > 1 and float(Lp.get("shape", 0.0) or 0.0) >= 0.5:   # 0.44.2: straight line
                    p.setBrush(QtCore.Qt.NoBrush)
                    p.setPen(self._pen(QtGui.QColor(255, 220, 140, 240), 1.6))
                    p.drawPolyline(QtGui.QPolygonF([QP(*q) for q in ring]))
                elif len(ring) > 2:
                    p.setBrush(QtGui.QColor(255, 230, 160, a))
                    p.setPen(self._pen(QtGui.QColor(255, 220, 140, 240), 1.6))
                    p.drawPolygon(QtGui.QPolygonF([QP(*q) for q in ring]))
                if len(outer) > 2:
                    p.setBrush(QtCore.Qt.NoBrush)
                    p.setPen(self._pen(QtGui.QColor(255, 220, 140, 150), 1.0, QtCore.Qt.DashLine))
                    p.drawPolyline(QtGui.QPolygonF([QP(*q) for q in outer]))
                p.setPen(self._pen(QtGui.QColor(30, 30, 30, 220), 1.0))
                p.setBrush(QtGui.QColor(255, 220, 140, 255))
                p.drawEllipse(QP(*c), 5.0, 5.0)
                # 0.40.7: direction handle (diamond) as on the spot
                lt = Lp.get("lt")
                if lt is not None:
                    if g is not None and g.get("mode") == "lamptilt" and g["L"]["id"] == S["id"] \
                            and g["idx"] == Lp["idx"]:
                        lt = g["b"]
                    p.setPen(self._pen(QtGui.QColor(255, 220, 140, 170), 1.0, QtCore.Qt.DashLine))
                    p.drawLine(QP(*c), QP(*lt))
                    p.setPen(self._pen(QtGui.QColor(30, 30, 30, 220), 1.0))
                    p.setBrush(QtGui.QColor(255, 200, 90, 250) if Lp.get("tilt", 0.0) > 0.5
                               else QtGui.QColor(255, 235, 190, 200))
                    p.drawPolygon(QtGui.QPolygonF([QP(lt[0], lt[1] - 5.5), QP(lt[0] + 5.5, lt[1]),
                                                   QP(lt[0], lt[1] + 5.5), QP(lt[0] - 5.5, lt[1])]))

        def _hover_hit(self, p):
            """0.39.1: highlight what a click would hit."""
            h = getattr(ctl, "hover_hit", None)
            if not h:
                return
            kind, e, role = h[0], h[1], h[2]
            p.save()
            p.setBrush(QtCore.Qt.NoBrush)
            if kind == "fx" and isinstance(e, dict):
                for hh_ in e["lfx"]["handles"]:
                    if hh_[2] == role:
                        p.setPen(self._pen(QtGui.QColor(255, 255, 255, 235), 2.0))
                        p.drawEllipse(QP(hh_[0], hh_[1]), HANDLE_PX, HANDLE_PX)
                        break
            elif kind == "handle" and isinstance(e, dict) and 0 <= role < len(e.get("lhandles", [])):
                q = e["lhandles"][role]
                p.setPen(self._pen(QtGui.QColor(255, 255, 255, 235), 2.0))
                p.drawEllipse(QP(q[0], q[1]), HANDLE_PX, HANDLE_PX)
            elif kind in ("lamp", "lampsize", "lampgain", "lampsoft", "lamptilt") and isinstance(e, dict):
                Lp = next((q for q in e.get("llamps", []) if q["idx"] == role), None)
                if Lp is not None:
                    if kind == "lamptilt":
                        if Lp.get("lt"):
                            p.drawEllipse(QP(*Lp["lt"]), HANDLE_PX, HANDLE_PX)
                        txt = "Drag direction/tilt – the light fades softly toward this side · to the center = straight"
                    elif kind == "lamp":
                        p.drawEllipse(QP(*Lp["lc"]), HANDLE_PX, HANDLE_PX)
                        txt = "Move lamp · wheel = intensity · Delete = remove"
                    elif kind == "lampsoft":
                        p.setPen(self._pen(QtGui.QColor(255, 255, 255, 250), 3.0))
                        p.drawPolyline(QtGui.QPolygonF([QP(*q) for q in Lp["louter"]]))
                        txt = "Drag softness"
                    else:
                        p.setPen(self._pen(QtGui.QColor(255, 255, 255, 250), 3.0))
                        p.drawPolyline(QtGui.QPolygonF([QP(*q) for q in Lp["lring"]]))
                        txt = "Lamp larger/smaller"
                    pos = self.mapFromGlobal(QtGui.QCursor.pos())
                    p.setPen(QtGui.QColor(255, 255, 255, 230))
                    p.drawText(QP(pos.x() + 14, pos.y() - 10), txt)
            elif kind in ("card", "cardsel") and isinstance(e, dict):
                p.setPen(self._pen(QtGui.QColor(255, 255, 255, 240), 2.2))
                if kind == "card" and role and role[0] == "c":
                    q = e["lc"][int(role[1])]
                    p.drawEllipse(QP(q[0], q[1]), HANDLE_PX, HANDLE_PX)
                    txt = "Drag shadow corner"
                elif kind == "card" and role in ("u0", "u1", "v0", "v1"):
                    c = e["lc"]
                    a, b = {"v0": (c[0], c[1]), "u1": (c[1], c[2]), "v1": (c[2], c[3]), "u0": (c[3], c[0])}[role]
                    p.drawLine(QP(*a), QP(*b))
                    txt = "Drag shadow edge"
                else:
                    p.setBrush(QtGui.QColor(255, 255, 255, 30))
                    p.drawPolygon(QtGui.QPolygonF([QP(*q) for q in e["lc"]]))
                    txt = ("Flag card: move shadow · Alt+wheel = distance to light · Delete = remove"
                           if kind == "card" else "Flag card – click selects its light")
                pos = self.mapFromGlobal(QtGui.QCursor.pos())
                p.setPen(QtGui.QColor(255, 255, 255, 230))
                p.drawText(QP(pos.x() + 14, pos.y() - 10), txt)
            elif kind in ("bg", "bgsize", "bgsoft", "bgtilt") and isinstance(e, dict):
                F = next((q for q in e.get("spots", []) if q["idx"] == role), None)
                if F is not None:
                    if kind == "bgtilt":
                        p.drawEllipse(QP(*F["lt"]), HANDLE_PX, HANDLE_PX)
                        txt = "Drag direction/tilt – to the center = straight"
                    elif kind == "bg":
                        p.drawEllipse(QP(*F["lc"]), HANDLE_PX, HANDLE_PX)
                        txt = "Move lamp · wheel = intensity · Delete = remove"
                    else:
                        p.setPen(self._pen(QtGui.QColor(255, 255, 255, 250), 3.0))
                        p.drawPolyline(QtGui.QPolygonF([QP(*q) for q in F["lring" if kind == "bgsize" else "louter"]]))
                        txt = "Drag size" if kind == "bgsize" else "Drag softness"
                    pos = self.mapFromGlobal(QtGui.QCursor.pos())
                    p.setPen(QtGui.QColor(255, 255, 255, 230))
                    p.drawText(QP(pos.x() + 14, pos.y() - 10), txt)
            elif kind in ("flag", "flagsize", "flagsoft") and isinstance(e, dict):
                F = next((q for q in e.get("lflags", []) if q["idx"] == role), None)
                if F is not None:
                    if kind == "flag":
                        p.drawRect(QtCore.QRectF(F["lc"][0] - HANDLE_PX, F["lc"][1] - HANDLE_PX,
                                                 2 * HANDLE_PX, 2 * HANDLE_PX))
                        txt = "Move flag · wheel = density (%d %%) · Delete = remove" % int(100 * F.get("dens", 1.0))
                    else:
                        p.setPen(self._pen(QtGui.QColor(255, 255, 255, 250), 3.0))
                        p.drawPolyline(QtGui.QPolygonF([QP(*q) for q in F["lring" if kind == "flagsize" else "louter"]]))
                        txt = "Drag flag size" if kind == "flagsize" else "Drag flag softness"
                    pos = self.mapFromGlobal(QtGui.QCursor.pos())
                    p.setPen(QtGui.QColor(255, 255, 255, 230))
                    p.drawText(QP(pos.x() + 14, pos.y() - 10), txt)
            elif kind in ("scrim", "scrimsel") and isinstance(e, dict):
                p.setPen(self._pen(QtGui.QColor(255, 255, 255, 240), 2.2))
                if kind == "scrim" and role and role[0] == "c":
                    q = e["lc"][int(role[1])]
                    p.drawEllipse(QP(q[0], q[1]), HANDLE_PX, HANDLE_PX)
                    txt = "Drag corner"
                elif kind == "scrim" and role in ("u0", "u1", "v0", "v1"):
                    c = e["lc"]
                    a, b = {"v0": (c[0], c[1]), "u1": (c[1], c[2]), "v1": (c[2], c[3]), "u0": (c[3], c[0])}[role]
                    p.setPen(self._pen(QtGui.QColor(255, 255, 255, 250), 3.2))
                    p.drawLine(QP(*a), QP(*b))
                    txt = "Drag edge"
                else:
                    p.setBrush(QtGui.QColor(255, 255, 255, 40))
                    p.drawPolygon(QtGui.QPolygonF([QP(*q) for q in e["lc"]]))
                    txt = (("Click = flag" if ctl.flag_next else "Click = lamp · Cmd+click = flag") +
                           " · drag = gradient (Shift: move) · wheel = intensity%s · Alt+wheel = distance"
                           % ctl._level_txt(e["id"])
                           if role == "move" else "Move Scrim") \
                        if kind == "scrim" else "select: " + str(e.get("name", "")) + " (Alt+click: next)"
                pos = self.mapFromGlobal(QtGui.QCursor.pos())
                p.setPen(QtGui.QColor(255, 255, 255, 230))
                p.drawText(QP(pos.x() + 14, pos.y() - 10), txt)
            elif kind in ("fxmove", "fxsel") and isinstance(e, dict):
                col = _qc(e.get("rgb", (1, 1, 1)), 70)
                path = QtGui.QPainterPath()
                path.setFillRule(QtCore.Qt.OddEvenFill)
                for ln in (e["lfx"].get("area") or e["lfx"]["border"]):
                    if len(ln) > 2:
                        path.addPolygon(QtGui.QPolygonF([QP(*q) for q in ln]))
                        path.closeSubpath()
                p.setBrush(col)
                p.setPen(self._pen(QtGui.QColor(255, 255, 255, 200), 2.2))
                p.drawPath(path)
                txt = "move" if kind == "fxmove" else "select: " + str(e.get("name", ""))
                pos = self.mapFromGlobal(QtGui.QCursor.pos())
                p.setPen(QtGui.QColor(255, 255, 255, 230))
                p.drawText(QP(pos.x() + 14, pos.y() - 10), txt)
            p.restore()

        def _hover(self, p):
            """0.39: highlighted area (Scrim tool)."""
            hv = getattr(ctl, "hover", None)
            if not hv or self._m is None:
                return
            m = self._m
            path = QtGui.QPainterPath()
            path.setFillRule(QtCore.Qt.OddEvenFill)          # fill rings (frames) correctly
            for ln in hv["lines"]:
                if len(ln) > 2:
                    path.addPolygon(QtGui.QPolygonF([QP(*m(q[0], q[1])) for q in ln]))
                    path.closeSubpath()
            col = QtGui.QColor(255, 200, 90) if hv["plane"] else QtGui.QColor(170, 170, 170)
            fill = QtGui.QColor(col); fill.setAlpha(45)
            p.save()
            p.setBrush(fill)
            p.setPen(self._pen(col, 1.6))
            p.drawPath(path)
            p.restore()

        def _tag(self, p, T, txt, a=235, line=0):
            """0.44.1.2: label top right of point T -- at the right or
            top edge, flip to the other side (self-test: in the narrow panel
            "Reflect → …" was clipped at the edge). 0.44.3: line = another
            line below (info field, smaller font)."""
            if line:
                p.save()
                f = QtGui.QFont(p.font())
                f.setPointSizeF(max(7.5, f.pointSizeF() - 1.5))
                p.setFont(f)
            fm = QtGui.QFontMetrics(p.font())
            tw, th = fm.horizontalAdvance(txt), fm.height()
            x = T[0] + 14
            if x + tw > self.width() - 4:
                x = T[0] - 14 - tw
            y = T[1] - 10
            if y - th < 2:
                y = T[1] + 10 + th
            y += line * (th + 1)
            p.setPen(self._pen(QtGui.QColor(0, 0, 0, 170), 1.0))
            p.drawText(QP(x + 1, y + 1), txt)
            p.setPen(self._pen(QtGui.QColor(255, 240, 210, a), 1.0))
            p.drawText(QP(x, y), txt)
            if line:
                p.restore()

        def _info_line(self, p, T, rid):
            """0.44.3.4: info field below the name as segments (qkCore.infofield);
            placed like _tag(line=1). Remembers the boxes for ctl.info_hit."""
            if getattr(ctl, "labels", LABELS_DEFAULT) == "off":   # 0.51.9: text off
                return
            from qkCore import infofield as IF
            vals = ctl.info_display(rid)
            if not vals:
                return
            segs = IF.segments(vals)
            p.save()
            f = QtGui.QFont(p.font())
            f.setPointSizeF(max(7.5, f.pointSizeF() - 1.5))
            p.setFont(f)
            fm = QtGui.QFontMetrics(p.font())
            sep_w = fm.horizontalAdvance(IF.SEP)
            widths = [fm.horizontalAdvance(t) for _k, t, _on in segs]
            tw, th = sum(widths) + sep_w * (len(segs) - 1), fm.height()
            x = T[0] + 14
            if x + tw > self.width() - 4:
                x = T[0] - 14 - tw
            y = T[1] - 10
            if y - th < 2:
                y = T[1] + 10 + th
            y += th + 1
            g = ctl.g
            act = g["idx"] if g is not None and g.get("mode") == "info" and g["L"]["id"] == rid else None
            hov = getattr(ctl, "hover_info", None)
            hov = hov[1] if hov is not None and hov[0] == rid else None
            boxes = ctl.info_boxes.setdefault(rid, [])
            for i, ((key, txt, on), w) in enumerate(zip(segs, widths)):
                if i:
                    p.setPen(self._pen(QtGui.QColor(0, 0, 0, 170), 1.0))
                    p.drawText(QP(x + 1, y + 1), IF.SEP)
                    p.setPen(self._pen(QtGui.QColor(255, 240, 210, 150), 1.0))
                    p.drawText(QP(x, y), IF.SEP)
                    x += sep_w
                if key == act:
                    col = QtGui.QColor(255, 214, 120, 255)
                elif key in ("solo", "mute"):
                    col = (QtGui.QColor(255, 214, 90, 245) if key == "solo" else QtGui.QColor(255, 120, 110, 245)) \
                        if on else QtGui.QColor(255, 240, 210, 110)
                else:
                    col = QtGui.QColor(255, 240, 210, 235 if key == hov else 200)
                p.setPen(self._pen(QtGui.QColor(0, 0, 0, 170), 1.0))
                p.drawText(QP(x + 1, y + 1), txt)
                p.setPen(self._pen(col, 1.0))
                p.drawText(QP(x, y), txt)
                if key != "kind" and (key == act or key == hov):
                    p.drawLine(QP(x, y + 2), QP(x + w, y + 2))
                boxes.append((key, (x, y - fm.ascent(), w, th)))
                x += w
            p.restore()

        def _flag_poly(self, p):
            """0.44.3.6: open flag polygon -- points, edges, rubber band to the mouse;
            the first point is larger once a click on it would close it."""
            pts = ctl.flag_poly_label()
            if not pts:
                return
            p.save()
            hv = ctl.flag_hover
            chain = list(pts) + ([hv] if hv is not None else [])
            if len(chain) >= 3:
                p.setBrush(QtGui.QColor(10, 12, 18, 55))
                p.setPen(QtCore.Qt.NoPen)
                p.drawPolygon(QtGui.QPolygonF([QP(*q) for q in chain]))
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(self._pen(QtGui.QColor(170, 180, 200, 235), 1.6))
            for a, b in zip(pts[:-1], pts[1:]):
                p.drawLine(QP(*a), QP(*b))
            if hv is not None:
                p.setPen(self._pen(QtGui.QColor(170, 180, 200, 200), 1.2, QtCore.Qt.DashLine))
                p.drawLine(QP(*pts[-1]), QP(*hv))
                if len(pts) >= 2:
                    p.drawLine(QP(*hv), QP(*pts[0]))
            p.setPen(self._pen(QtGui.QColor(30, 30, 30, 220), 1.0))
            p.setBrush(QtGui.QColor(200, 210, 230, 245))
            for i, q in enumerate(pts):
                r = 6.0 if (i == 0 and len(pts) >= 3) else 4.0
                p.drawRect(QtCore.QRectF(q[0] - r, q[1] - r, 2 * r, 2 * r))
            p.restore()

        def _diamond(self, p, q, col, r=5.0):
            p.save()
            p.setPen(self._pen(QtGui.QColor(0, 0, 0, 170), 1.0))
            p.setBrush(col)
            p.drawPolygon(QtGui.QPolygonF([QP(q[0], q[1] - r), QP(q[0] + r, q[1]),
                                           QP(q[0], q[1] + r), QP(q[0] - r, q[1])]))
            p.restore()

        def _grad_edit(self, p):
            """0.44.3.2: open gradient -- line A -> B (bright -> dark), width
            C - D, points to move on the product."""
            ge = ctl.grad_edit_state()
            if ge is None or not ge.get("id") or not ctl.show:
                return
            pts = ctl.grad_points_label(ge)
            g = ctl.g
            if g is not None and g.get("mode") == "gradpt":
                pts[g["key"]] = g["b"]                   # dragged point follows the mouse
            if "a" not in pts or "b" not in pts:
                return
            A, B = pts["a"], pts["b"]
            p.save()
            grad = QtGui.QLinearGradient(QP(*A), QP(*B))
            grad.setColorAt(0.0, QtGui.QColor(255, 250, 235, 235))
            grad.setColorAt(1.0, QtGui.QColor(255, 250, 235, 60))
            p.setPen(self._pen(QtGui.QColor(0, 0, 0, 120), 4.0))
            p.drawLine(QP(*A), QP(*B))
            pen = QtGui.QPen(QtGui.QBrush(grad), 2.0)
            pen.setStyle(QtCore.Qt.DashLine)
            p.setPen(pen)
            p.drawLine(QP(*A), QP(*B))
            if "c" in pts and "d" in pts:
                C, Dp = pts["c"], pts["d"]
                rch = ge.get("reach")
                blue, red = QtGui.QColor(170, 225, 255, 220), QtGui.QColor(255, 110, 90, 235)
                if rch:                                  # 0.45.5: limited -> rest dashed red
                    at = lambda t: (C[0] + (Dp[0] - C[0]) * t, C[1] + (Dp[1] - C[1]) * t)
                    t0, t1 = float(rch[0]), float(rch[1])
                    self._shadowed_line(p, [at(t0), at(t1)], blue, 1.4)
                    p.setPen(self._pen(red, 1.4, QtCore.Qt.DashLine))
                    if t0 > 0.005:
                        p.drawLine(QP(*C), QP(*at(t0)))
                    if t1 < 0.995:
                        p.drawLine(QP(*at(t1)), QP(*Dp))
                    for k, out in (("c", t0 > 0.005), ("d", t1 < 0.995)):
                        self._diamond(p, pts[k], red if out else QtGui.QColor(170, 225, 255, 240))
                    far = Dp if (1.0 - t1) >= t0 else C
                    if ge.get("need") and ge.get("max"):
                        self._tag(p, far, "needs %.0f° · softbox max %.0f°" % (ge["need"], ge["max"]), 220)
                else:
                    self._shadowed_line(p, [C, Dp], blue, 1.4)
                    for k in ("c", "d"):
                        self._diamond(p, pts[k], QtGui.QColor(170, 225, 255, 240))
            p.setPen(self._pen(QtGui.QColor(0, 0, 0, 170), 1.0))
            p.setBrush(QtGui.QColor(255, 250, 235, 245))
            p.drawEllipse(QP(*A), 4.5, 4.5)
            p.setBrush(QtGui.QColor(90, 90, 90, 230))
            p.drawEllipse(QP(*B), 4.0, 4.0)
            txt = "Gradient" + (" · HDR light" if ge.get("hdr") else "")
            if "c" not in pts:
                txt += " · drag across: width"
            self._tag(p, B, txt, 200)
            p.restore()

        def _place_cross(self, p, T, alt=False, shift=False, dim=False):
            """0.44.1.2: cross of the Place tool with what a click does."""
            rid = ctl._place_target()
            name = ""
            if rid:
                try:
                    name = modo.Scene().item(rid).name
                except Exception:
                    name = ""
            lt = ctl.brush in LIGHT_FAMILY and ctl.brush != "place" or ctl.tool_back == "zeiger"
            mname = LIGHT_METHODS[ctl.light_method][1] if lt else PLACE_METHODS[ctl.place_method][1]
            if alt:
                txt = "Aim here" + (" → %s" % name if name else "")
            elif shift and rid and not lt:
                txt = "Slide → %s  (click: new light)" % name
            elif shift or not rid or (lt and ctl.light_method == "pool"):
                txt = "New light · %s" % mname
            else:
                txt = "%s → %s" % (mname, name)
            if dim and not alt and not shift and ctl.place_method == "reflect" and not lt:
                txt += " · drag: gradient"
            a = 170 if dim else 230
            p.save()
            p.setBrush(QtCore.Qt.NoBrush)
            for col, w in ((QtGui.QColor(0, 0, 0, 120), 3.0), (QtGui.QColor(255, 220, 140, a), 1.6)):
                p.setPen(self._pen(col, w))
                p.drawEllipse(QP(*T), 9, 9)
                p.drawLine(QP(T[0] - 14, T[1]), QP(T[0] - 5, T[1]))
                p.drawLine(QP(T[0] + 5, T[1]), QP(T[0] + 14, T[1]))
                p.drawLine(QP(T[0], T[1] - 14), QP(T[0], T[1] - 5))
                p.drawLine(QP(T[0], T[1] + 5), QP(T[0], T[1] + 14))
            self._tag(p, T, txt, a + 5)
            p.restore()

        def _gesture(self, p):
            if ctl.bg_mode():
                return                                   # 0.40.2: _bg draws it
            g = ctl.g if ctl.g is not None else ctl.edit_g()   # 0.40.1: preview stays
            if g is not None and g.get("scrimq") and self._m is not None:
                pts = [self._m(q[0], q[1]) for q in g["scrimq"]]
                p.save()
                fill = QtGui.QColor(255, 250, 235, 70)
                p.setBrush(fill)
                p.setPen(self._pen(QtGui.QColor(255, 250, 235, 235), 1.8))
                p.drawPolygon(QtGui.QPolygonF([QP(*q) for q in pts]))
                p.restore()
                return
            if g is None or g.get("mode") == "gradpt":     # 0.44.3.2: _grad_edit draws it
                return
            if g.get("oval") or (g["mode"] == "aim" and g.get("preview")):
                if g.get("preview"):
                    self._oval(p, g["preview"], g["L"]["rgb"], 255, True, preview=True)
                return
            A, B = g["a"], g["b"]
            if g["mode"] == "aim":
                return
            if g["mode"] in ("handle", "stroke"):
                if math.hypot(B[0] - A[0], B[1] - A[1]) < CLICK_PX:
                    return
                pts = ctl.edited_points(g)
                p.setBrush(QtCore.Qt.NoBrush)
                if g["L"].get("kind") == "spot" and len(pts) == 2:
                    r = math.hypot(pts[1][0] - pts[0][0], pts[1][1] - pts[0][1])
                    p.setPen(self._pen(QtGui.QColor(255, 220, 140, 230), 1.5, QtCore.Qt.DashLine))
                    p.drawEllipse(QP(*pts[0]), r, r)
                    return
                if len(pts) >= 2 and not g.get("fxlive"):
                    # 0.51.2 (Leonard: "why do you always get this line first when
                    # dragging"): the connecting line only while there is no live preview
                    # of the light -- otherwise the outline follows the mouse directly
                    path = QtGui.QPainterPath(QP(*pts[0]))
                    for q in pts[1:]:
                        path.lineTo(QP(*q))
                    p.setPen(self._pen(QtGui.QColor(255, 220, 140, 230), 2.0, QtCore.Qt.DashLine))
                    p.drawPath(path)
                for q in pts:
                    p.setPen(self._pen(QtGui.QColor(0, 0, 0, 160), 1.0))
                    p.setBrush(QtGui.QColor(255, 220, 140, 230))
                    p.drawEllipse(QP(*q), 3.0, 3.0)
                return
            if g["mode"] in ("fx", "fxmove"):
                # 0.51.6 (Leonard: "I wouldn't need this line when dragging either.
                # Does it come from the gradient tool?"): no, it was the general drag
                # line from the grab point to the mouse (live: pointer tool); with Place the
                # drawing of a new gradient ran along too. The outline follows by itself.
                return
            moved = math.hypot(B[0] - A[0], B[1] - A[1]) >= CLICK_PX
            brush = ctl.brush
            if brush == "place":                                      # 0.44.1
                shift = bool(g["mods"] & QtCore.Qt.ShiftModifier)
                if shift and moved:
                    self._shadowed_line(p, [A, B], QtGui.QColor(255, 240, 200, 220), 1.5)
                    p.setPen(self._pen(QtGui.QColor(0, 0, 0, 160), 1.0))
                    p.setBrush(QtGui.QColor(255, 220, 140))
                    p.drawEllipse(QP(*B), 4, 4)
                    return
                T = B if moved else A
                alt = bool(g["mods"] & QtCore.Qt.AltModifier)
                if moved and not alt and ctl.place_method == "reflect" and ctl._width_drag(g):
                    # 0.44.3.2: second line across the open gradient = width
                    self._shadowed_line(p, [A, B], QtGui.QColor(170, 225, 255, 235), 1.6)
                    for q in (A, B):
                        self._diamond(p, q, QtGui.QColor(170, 225, 255, 240))
                    self._tag(p, B, "Width")
                    return
                if moved and not alt and ctl.place_method == "reflect":   # 0.44.1.2: gradient
                    grad = QtGui.QLinearGradient(QP(*A), QP(*B))
                    grad.setColorAt(0.0, QtGui.QColor(255, 250, 235, 240))
                    grad.setColorAt(1.0, QtGui.QColor(255, 250, 235, 20))
                    p.save()
                    pen = QtGui.QPen(QtGui.QBrush(grad), 7.0)
                    pen.setCapStyle(QtCore.Qt.RoundCap)
                    p.setPen(self._pen(QtGui.QColor(0, 0, 0, 110), 9.0))
                    p.drawLine(QP(*A), QP(*B))
                    p.setPen(pen)
                    p.drawLine(QP(*A), QP(*B))
                    new = not ctl._any_selected() or bool(g["mods"] & (QtCore.Qt.ControlModifier
                                                                         | QtCore.Qt.MetaModifier))
                    txt = "Gradient" + (" · new light" if new else "")
                    self._tag(p, B, txt)
                    p.restore()
                    return
                self._place_cross(p, T, alt, shift)
                return
            if brush == "spot" and moved and g.get("preview"):
                self._oval(p, g["preview"], (1.0, 0.95, 0.85), 255, True, preview=True)
                return
            if brush == "spot" and moved:
                r = math.hypot(B[0] - A[0], B[1] - A[1])
                p.setBrush(QtGui.QColor(255, 240, 200, 40))
                p.setPen(self._pen(QtGui.QColor(255, 240, 200, 220), 1.5, QtCore.Qt.DashLine))
                p.drawEllipse(QP(*A), r, r)
                return
            if brush == "flag" and moved and ctl._selected_rig()[0] is not None \
                    and not ctl._selected_rig()[1]:      # 0.40.4: flag shadow rectangle
                p.setBrush(QtGui.QColor(10, 12, 18, 60))
                p.setPen(self._pen(QtGui.QColor(170, 180, 200, 220), 1.4, QtCore.Qt.DashLine))
                p.drawRect(QtCore.QRectF(QP(*A), QP(*B)).normalized())
                return
            if brush == "wurf" and moved:
                dx, dy = A[0] - B[0], A[1] - B[1]
                Ln = math.hypot(dx, dy) or 1.0
                E = (A[0] + dx / Ln * 60.0, A[1] + dy / Ln * 60.0)
                self._shadowed_line(p, [B, A], QtGui.QColor(30, 30, 36, 230), 3.0)
                p.setPen(self._pen(QtGui.QColor(255, 220, 140, 220), 1.4, QtCore.Qt.DashLine))
                p.drawLine(QP(*A), QP(*E))
                p.setBrush(QtGui.QColor(255, 220, 140))
                p.setPen(self._pen(QtGui.QColor(0, 0, 0, 160), 1.0))
                p.drawEllipse(QP(*E), 4, 4)
                p.setBrush(QtGui.QColor(30, 30, 36))
                p.drawEllipse(QP(*B), 4, 4)
                return
            tr = g["trail"]
            if moved and len(tr) >= 2:
                self._shadowed_line(p, [A, B], QtGui.QColor(255, 240, 200, 200), 1.5)
            p.setPen(self._pen(QtGui.QColor(0, 0, 0, 160), 1.5))
            p.setBrush(QtGui.QColor(255, 248, 225))
            p.drawEllipse(QP(*A), 5, 5)

        def _ball_image(self, d):
            import numpy as np
            key = tuple(round(v, 2) for v in d)
            cache = self.__dict__.setdefault("_balls", {})
            if key in cache:
                return cache[key]
            n = int(2 * BALL_R)
            ys, xs = np.mgrid[0:n, 0:n]
            x = (xs + 0.5 - BALL_R) / BALL_R
            y = -(ys + 0.5 - BALL_R) / BALL_R
            r2 = x * x + y * y
            z = np.sqrt(np.clip(1.0 - r2, 0.0, 1.0))
            L = np.asarray(d, dtype=np.float64)
            L = L / (np.linalg.norm(L) or 1.0)
            lam = np.clip(x * L[0] + y * L[1] + z * L[2], 0.0, 1.0)
            v = 0.10 + 0.9 * lam ** 0.8
            a = np.where(r2 <= 1.0, 255, 0).astype(np.uint8)
            g = (np.clip(v, 0, 1) ** (1 / 2.2) * 255).astype(np.uint8)
            arr = np.ascontiguousarray(np.dstack([g, g, g, a]))
            img = QtGui.QImage(arr.data, n, n, 4 * n, QtGui.QImage.Format_RGBA8888).copy()
            if len(cache) > 64:
                cache.clear()
            cache[key] = img
            return img

        def _ball(self, p):
            b = ctl.ball()
            if b is None:
                return
            L, cx, cy = b
            g = ctl.g
            if g is not None and g["mode"] == "aim":
                d = disc_to_dir(g["b"][0] - cx, g["b"][1] - cy)
            else:
                d = L["dir"]
            Ro = RING * BALL_R
            p.setPen(self._pen(QtGui.QColor(0, 0, 0, 150), 1.0))
            p.setBrush(QtGui.QColor(28, 28, 34, 200))
            p.drawEllipse(QP(cx, cy), Ro, Ro)
            p.drawImage(QtCore.QRectF(cx - BALL_R, cy - BALL_R, 2 * BALL_R, 2 * BALL_R),
                        self._ball_image(d))
            p.setPen(self._pen(QtGui.QColor(255, 255, 255, 60), 1.0, QtCore.Qt.DashLine))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawEllipse(QP(cx, cy), BALL_R, BALL_R)
            f = p.font()
            f.setPointSizeF(max(7.0, f.pointSizeF() - 3.0))
            p.setFont(f)
            p.setPen(QtGui.QColor(200, 200, 200, 200))
            p.drawText(QtCore.QRectF(cx - Ro, cy - Ro + 1, 2 * Ro, 12), QtCore.Qt.AlignCenter, "back")
            p.drawText(QtCore.QRectF(cx - BALL_R, cy + BALL_R - 13, 2 * BALL_R, 12),
                       QtCore.Qt.AlignCenter, "front")
            dx, dy = dir_to_disc(d)
            p.setPen(self._pen(_qc(L["rgb"], 230), 1.2))
            p.drawLine(QP(cx, cy), QP(cx + dx, cy + dy))
            p.setPen(self._pen(QtGui.QColor(0, 0, 0, 200), 1.5))
            p.setBrush(QtGui.QColor(255, 210, 90))
            p.drawEllipse(QP(cx + dx, cy + dy), 4.5, 4.5)

        def _geo_poly(self, pts):
            out = QtGui.QPolygonF()
            m = getattr(self, "_m", None) or ctl._mapper()
            if m is None:
                return out
            for q in pts:
                out.append(QP(*m(q[0], q[1])))
            return out

        def _tex(self, g):
            w, h, arr = g["tex"]
            key = (g["id"], w, h, arr.tobytes()[:64], int(arr.sum()))
            cache = self.__dict__.setdefault("_texc", {})
            if key not in cache:
                import numpy as np
                a = np.ascontiguousarray(arr)
                cache.clear() if len(cache) > 32 else None
                cache[key] = QtGui.QImage(a.data, w, h, 3 * w, QtGui.QImage.Format_RGB888).copy()
            return cache[key]

        def _geo(self, p, g):
            if g.get("vis") == "lock":
                p.save()
                p.setOpacity(0.3)
                try:
                    self._geo_draw(p, dict(g, sel=False))
                finally:
                    p.restore()
                return
            self._geo_draw(p, g)

        def _geo_draw(self, p, g):
            rgb = g["rgb"]
            sel = g["sel"]
            hidden = g.get("hidden") or (g.get("kind") == "area" and not g.get("front", True))
            style = QtCore.Qt.DashLine if hidden else QtCore.Qt.SolidLine
            a_line = 230 if sel else 150
            poly = self._geo_poly(g.get("poly", []))
            if g.get("tex") and g.get("tex_quad") and not hidden:
                quad = self._geo_poly(g["tex_quad"])
                img = self._tex(g)
                src = QtGui.QPolygonF([QP(0, 0), QP(img.width(), 0),
                                       QP(img.width(), img.height()), QP(0, img.height())])
                tr = QtGui.QTransform()
                if len(quad) == 4 and QtGui.QTransform.quadToQuad(src, quad, tr):
                    p.save()
                    p.setTransform(tr)
                    p.setOpacity(0.8 if sel else 0.55)
                    p.drawImage(0, 0, img)
                    p.restore()
            if len(poly) >= 2:
                p.setBrush(_qc(rgb, 0 if g.get("tex") and not hidden else (45 if not hidden else 18)))
                p.setPen(self._pen(_qc(rgb, a_line), 2.0 if sel else 1.2, style))
                p.drawPolygon(poly)
            cone = g.get("cone")
            if cone:
                p.setBrush(QtCore.Qt.NoBrush)
                p.setPen(self._pen(_qc(rgb, a_line), 1.0, QtCore.Qt.DashLine))
                c = self._geo_poly(cone.get("circle", []))
                if len(c) >= 2:
                    p.drawPolygon(c)
                for ln in cone.get("lines", []):
                    l2 = self._geo_poly(ln)
                    if len(l2) == 2:
                        p.drawLine(l2[0], l2[1])
            if g.get("anchor") is not None and len(poly) >= 2:
                lp = ctl.to_label(*g["anchor"])
                if lp is not None and (sel or g.get("kind") == "kugel"):
                    p.setPen(QtGui.QColor(255, 255, 255, 200 if sel else 130))
                    p.drawText(QP(lp[0] + 6, lp[1] - 6),
                               g["name"] + ("  (HDR Light)" if g.get("kind") == "kugel" else ""))
            off = g.get("off")
            if off is not None:
                self._arrow(p, g, off)

        def _arrow(self, p, g, off):
            r = ctl._pix_rect()
            if r is None:
                return
            x0, y0, pw, ph = r
            top = (ctl.toolbar.height() + 14) if ctl.toolbar is not None else 0.0
            if y0 < top:                                  # not under the bar
                ph -= top - y0
                y0 = top
            cx, cy = x0 + pw / 2.0, y0 + ph / 2.0
            dx, dy, behind = off
            m = 14.0
            tx = (pw / 2.0 - m) / abs(dx) if abs(dx) > 1e-6 else 1e9
            ty = (ph / 2.0 - m) / abs(dy) if abs(dy) > 1e-6 else 1e9
            t = min(tx, ty)
            px, py = cx + dx * t, cy + dy * t
            ang = math.atan2(dy, dx)
            tri = QtGui.QPolygonF([QP(px + 9 * math.cos(ang), py + 9 * math.sin(ang)),
                                   QP(px + 6 * math.cos(ang + 2.4), py + 6 * math.sin(ang + 2.4)),
                                   QP(px + 6 * math.cos(ang - 2.4), py + 6 * math.sin(ang - 2.4))])
            p.setPen(self._pen(QtGui.QColor(0, 0, 0, 160), 1.0))
            p.setBrush(_qc(g["rgb"], 230 if g["sel"] else 150))
            p.drawPolygon(tri)
            if g["sel"]:
                p.setPen(QtGui.QColor(255, 255, 255, 210))
                txt = g["name"] + (" (behind the camera)" if behind else "")
                fm = QtGui.QFontMetrics(p.font())
                tw = fm.horizontalAdvance(txt)
                lx_ = min(max(px - tw / 2.0, x0 + 4), x0 + pw - tw - 4)
                ly_ = py - 12 if dy > 0 else py + 20
                p.drawText(QP(lx_, ly_), txt)

        def _busy(self, p, OG):
            """0.36: veil + circling dots while Octane briefly renders only the
            geometry passes for the kit (the render flickers meanwhile)."""
            import math as _m
            w, h = float(self.width()), float(self.height())
            t = time.time()
            p.save()
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(16, 16, 20, 150))
            p.drawRect(QtCore.QRectF(0, 0, w, h))
            cx, cy = w / 2.0, h / 2.0
            R = max(14.0, min(w, h) * 0.045)
            n = 12
            head = (t * 1.1 * n) % n                       # circling bright dot
            for k in range(n):
                a = 2.0 * _m.pi * k / n - _m.pi / 2.0
                age = (head - k) % n / float(n)            # 0 = right at the front
                al = int(35 + 210 * (1.0 - age) ** 2)
                rr = R * (0.10 + 0.06 * (1.0 - age))
                p.setBrush(QtGui.QColor(255, 200, 90, al))
                p.drawEllipse(QP(cx + R * _m.cos(a), cy + R * _m.sin(a)), rr, rr)
            f = p.font()
            p.setFont(f)
            fm = QtGui.QFontMetrics(f)
            txt = OG.status_text() or "Reading geometry from the Octane render …"
            sub = "Octane briefly renders only position and normal – then your render continues."
            p.setPen(QtGui.QColor(255, 255, 255, 230))
            p.drawText(QtCore.QRectF(0, cy + R + 10, w, fm.height() + 4), QtCore.Qt.AlignCenter, txt)
            p.setPen(QtGui.QColor(255, 255, 255, 150))
            p.drawText(QtCore.QRectF(0, cy + R + 14 + fm.height(), w, fm.height() + 4),
                       QtCore.Qt.AlignCenter, sub)
            p.restore()

        def paintEvent(self, ev):
            # 0.50.0: measure paint time (A6), tell the preview clock that the
            # latest state is visible (A1), counter for the hover (A4)
            t0 = time.perf_counter()
            try:
                self._paint(ev)
            finally:
                dt = time.perf_counter() - t0
                ctl._paint_n = ctl.__dict__.get("_paint_n", 0) + 1
                ms = ctl.__dict__.setdefault("paint_ms", [])
                ms.append(dt * 1000.0)
                del ms[:-120]
                g = ctl.g
                if g is not None:
                    g["fx_unpainted"] = False
                    ctl._perf_add(g, "paint", dt)

        def _paint(self, ev):
            self._m = ctl._mapper()               # 0.35: once per frame
            ctl.info_boxes = {}                   # 0.44.3.4: reset info field boxes
            ctl.mark_boxes = {}                   # 0.44.3.9: symbol names, softness per flag
            ctl.card_boxes = {}
            p = QtGui.QPainter(self)
            p.setRenderHint(QtGui.QPainter.Antialiasing, True)
            fx = ctl.effect
            if fx is not None:
                r = None
                if self._m is not None and fx.get("rect"):
                    # 0.35.1: buffer extends past the image edge
                    gx0, gy0, gx1, gy1 = fx["rect"]
                    a_, b_ = self._m(gx0 - 0.5, gy0 - 0.5), self._m(gx1 - 0.5, gy1 - 0.5)
                    r = (a_[0], a_[1], b_[0] - a_[0], b_[1] - a_[1])
                if r is not None:
                    if getattr(self, "_fxobj", None) is not fx:
                        self._fxobj = fx
                        self._fximg = QtGui.QImage(fx["rgba"].data, fx["w"], fx["h"], 4 * fx["w"],
                                                   QtGui.QImage.Format_RGBA8888).copy()
                    p.save()
                    p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
                    p.drawImage(QtCore.QRectF(*r), self._fximg)
                    p.restore()
                    if fx.get("lines"):
                        try:
                            self._sketch_lines(p, fx["lines"])
                        except Exception as e:
                            SC.log("Sketch (lines): %s" % e)
                    if fx.get("progress", 1.0) < 0.999:
                        p.setPen(QtGui.QColor(255, 200, 90, 220))
                        p.drawText(QP(r[0] + 8, r[1] + r[3] - 8),
                                   "Computing effect … %d %%" % int(100 * fx["progress"]))
            if ctl.brush in PV_TOOLS and ctl.pv is not None:   # 0.51.0: stroke, brush, tint
                try:
                    ctl.pv.draw(p, self._m)
                except Exception as ex:
                    SC.log("Paint (drawing): %s" % ex)
            if ctl.show_lights and ctl.data is not None:
                hid = ctl.hide_id()
                for g in sorted(ctl.data.get("geo", []), key=lambda q: q["sel"]):
                    if g.get("id") == hid:
                        continue
                    try:
                        self._geo(p, g)
                    except Exception as e:
                        SC.log("Lights in view (drawing): %s" % e)
            if ctl.show and ctl.scrim_mode():
                for S in ctl.scrims_label():             # 0.39.3
                    try:
                        self._scrim(p, S)
                    except Exception as ex:
                        SC.log("Scrim (drawing): %s" % ex)
            if ctl.show and not ctl.quiet_mode():
                for C in ctl.cards_label():              # 0.40.4: Flags
                    try:
                        self._card(p, C)
                    except Exception as ex:
                        SC.log("Flag (drawing): %s" % ex)
            if ctl.show and ctl.bg_mode():
                try:
                    self._bg(p)                          # 0.40.2
                except Exception as ex:
                    SC.log("Backdrop (drawing): %s" % ex)
            # 0.44.3.9: in the Flag tool no light graphics (only the symbol of the
            # selected light) -- you should see the shadow; in the Select tool
            # the unselected lights only as symbols
            if ctl.show and not ctl.bg_mode() and (ctl.scrim_depth or not ctl.scrim_mode()) \
                    and ctl.brush != "flag":
                for e in ctl.fx_label():
                    try:
                        self._fx(p, e)
                    except Exception as ex:
                        SC.log("Effect (drawing): %s" % ex)
                for L in ([] if ctl.quiet_mode() or ctl.brush not in LIGHT_FAMILY
                          else ctl.lights_label()):     # 0.39.2; 0.55.0: only Light shows them
                    if not L.get("sel"):                 # 0.55.0: unselected only as symbol
                        continue
                    try:
                        self._light(p, L)
                    except Exception:
                        pass
            if ctl.show and ctl.brush == "flag":       # 0.44.3.10: where the spot shines
                for P in (ctl.data or {}).get("pools", []):
                    try:
                        self._pool_edge(p, P)
                    except Exception as ex:
                        SC.log("Light pool edge (drawing): %s" % ex)
            if ctl.show:
                for M in ctl.marks_shown():
                    try:
                        self._mark(p, M)
                    except Exception as ex:
                        SC.log("Light symbol (drawing): %s" % ex)
            if ctl.g is None:
                if ctl.brush == "scrim":
                    self._hover(p)
                self._hover_hit(p)
                ph = getattr(ctl, "place_hover", None)
                if (ctl.brush == "place" or ctl.light_idle()) and ph:   # 0.44.1.2 (0.53.0: Light)
                    try:
                        self._place_cross(p, (ph[0], ph[1]), ph[2], ph[3], dim=True)
                    except Exception as ex:
                        SC.log("Place cross (drawing): %s" % ex)
            try:
                self._grad_edit(p)                       # 0.44.3.2: open gradient
            except Exception as ex:
                SC.log("Gradient (drawing): %s" % ex)
            try:
                self._flag_poly(p)                       # 0.44.3.6: open flag polygon
            except Exception as ex:
                SC.log("Flag polygon (drawing): %s" % ex)
            self._gesture(p)
            if ctl.show and not ctl.quiet_mode() and ctl.brush != "flag":
                try:
                    self._ball(p)
                except Exception as e:
                    SC.log("Direction ball: %s" % e)
            # 0.36: wait animation while Octane renders the geometry passes
            try:
                import studio_octgeo as OG
                if OG.busy():
                    self._busy(p, OG)
            except Exception as e:
                SC.log("Busy indicator: %s" % e)
            # Hint below the bar: message (orange) or, otherwise, the
            # hint line with the gestures under the mouse (0.44.3, bright)
            txt, warm = "", True
            if ctl.flash_text and time.time() < ctl.flash_until:
                txt = ctl.flash_text
            elif ctl.show and ctl.toolbar is not None and ctl.toolbar.isVisible():
                try:
                    txt, warm = ctl.hint_text(), False
                except Exception as ex:
                    SC.log("Hint line: %s" % ex)
            f = p.font()
            f.setPointSizeF(max(8.0, f.pointSizeF() - 1.0))
            p.setFont(f)
            fm = QtGui.QFontMetrics(f)
            y0 = (ctl.toolbar.height() + 12) if ctl.toolbar is not None else 6
            if txt:
                txt = fm.elidedText(txt, QtCore.Qt.ElideRight, int(self.width() - 26))
                r = QtCore.QRectF(6, y0, min(fm.horizontalAdvance(txt) + 14, self.width() - 12),
                                  fm.height() + 8)
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(QtGui.QColor(20, 20, 22, 190 if warm else 150))
                p.drawRoundedRect(r, 5, 5)
                p.setPen(QtGui.QColor(255, 200, 90) if warm else QtGui.QColor(235, 235, 235, 215))
                p.drawText(r, QtCore.Qt.AlignCenter, txt)
            if getattr(ctl, "show_legend", False):
                try:
                    self._legend(p, y0 + fm.height() + 14)
                except Exception as ex:
                    SC.log("Legend: %s" % ex)
            try:
                st = ctl.sketch_text()                   # 0.44.3.11
                if st:
                    self._sketch_badge(p, fm, st)
            except Exception as ex:
                SC.log("Sketch (badge): %s" % ex)

        def _sketch_badge(self, p, fm, lines):
            """0.44.3.11: badge bottom left while the sketch is on."""
            head, sub = lines
            sub = fm.elidedText(sub, QtCore.Qt.ElideRight, int(self.width() - 40))
            w = max(fm.horizontalAdvance(head), fm.horizontalAdvance(sub)) + 18
            h = 2 * fm.height() + 12
            r = QtCore.QRectF(8, self.height() - h - 8, min(w, self.width() - 16), h)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(20, 20, 22, 200))
            p.drawRoundedRect(r, 6, 6)
            p.setPen(QtGui.QColor(255, 200, 90))
            p.drawText(QtCore.QRectF(r.x() + 9, r.y() + 4, r.width() - 12, fm.height() + 2),
                       QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, head)
            p.setPen(QtGui.QColor(235, 235, 235, 220))
            p.drawText(QtCore.QRectF(r.x() + 9, r.y() + 6 + fm.height(), r.width() - 12, fm.height() + 2),
                       QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, sub)

        def _legend(self, p, top):
            """0.44.3: "?" -- all gestures from qkCore.gestures (tool, wheel, everywhere)."""
            from qkCore import gestures as G
            secs = G.legend("render", ctl.visible_tool())
            f = p.font()
            fm = QtGui.QFontMetrics(f)
            lh = fm.height() + 3
            W = min(self.width() - 12, 620)
            avail = self.height() - top - 8
            need = lambda ss: sum(lh * (len(r) + 1) + 4 for _t, r in ss)
            if need(secs) > avail:                       # too tall: drop the tool list
                secs = [sc for sc in secs if sc[0] != "Tools"]
            c1 = min(230, int(W * 0.38))
            H = min(avail, need(secs) + 12)
            if H < 3 * lh:
                return
            r = QtCore.QRectF(6, top, W, H)
            p.save()
            p.setClipRect(r)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(18, 18, 20, 225))
            p.drawRoundedRect(r, 6, 6)
            y = top + 6
            for title, rows in secs:
                if y + lh > top + H:
                    break
                fb = QtGui.QFont(f)
                fb.setBold(True)
                p.setFont(fb)
                p.setPen(QtGui.QColor(240, 190, 90))
                p.drawText(QtCore.QRectF(14, y, W - 16, lh), QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, title)
                p.setFont(f)
                y += lh
                for g, a in rows:
                    if y + lh > top + H:
                        break
                    p.setPen(QtGui.QColor(230, 230, 230))
                    p.drawText(QtCore.QRectF(20, y, c1 - 8, lh), QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                               fm.elidedText(g, QtCore.Qt.ElideRight, c1 - 10))
                    p.setPen(QtGui.QColor(200, 200, 200))
                    p.drawText(QtCore.QRectF(20 + c1, y, W - c1 - 28, lh),
                               QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                               fm.elidedText(a, QtCore.Qt.ElideRight, int(W - c1 - 30)))
                    y += lh
                y += 4
            p.restore()
    return _Overlay()


def open_editor(rid):
    """Fine-tuning (0.35.4): select the light and open the light editor (Light Studio)
    or bring it to the front."""
    from PySide6 import QtCore

    def go():
        try:
            _run("select.item {%s} set" % rid)
            try:
                from qkLight_ui import studio_window as SW
                if not SW.focus_scrim():
                    lx.eval("studio.lightMap")
                    QtCore.QTimer.singleShot(300, SW.focus_scrim)
            except Exception as e:
                SC.log("Light Studio: %s" % e)
                lx.eval("studio.lightMap")
        except Exception as e:
            SC.log("Light Studio: %s" % e)
    QtCore.QTimer.singleShot(0, go)


def _flash_level(rid):
    """0.40.8: after the wheel, show the actual intensity: absolute and in stops."""
    try:
        rig = modo.Scene().item(rid)
        I = SC._f(rig, "slIntensity", 0.0)
        flash("%s: intensity %s" % (rig.name, "off" if I <= 0 else "%.4g  (%+.1f EV)" % (I, math.log2(I))), 2.0)
    except Exception:
        pass


BAR_MARGIN = 6          # 0.44.2.2: bar distance from the top-left corner (px)


def bar_fits(host_w, host_h, bar_w, bar_h):
    """0.44.2.2: Does the bar fit into the visible area of the render view?
    Below the image there is room for the hint line."""
    return host_w >= bar_w + 2 * BAR_MARGIN and host_h >= bar_h + 40


RAMP_GAP = 34           # 0.44.4.7: ramp below the bar -- room for the hint line


def ramp_fits(host_w, host_h, ramp_w, ramp_h, top):
    """0.44.4.7: Does the ramp fit into the view below bar and hint line?"""
    return host_w >= ramp_w + 2 * BAR_MARGIN and host_h >= top + ramp_h + 40


def _make_ramp(ctl, parent, io=None):
    """0.44.4.7: profile ramp as its own tool window (parent = Modo window,
    never an Octane widget; like _Bar: clicks yes, focus no)."""
    from PySide6 import QtCore
    from qkLight_ui import ramp as RPUI
    if io is None:
        from qkLight_lx.mixer_io import ModoIO
        io = ModoIO()
    try:
        io.ramp_area = bool(getattr(ctl, "lamp_mode", False))   # 0.44.4.8: area light only in lamp mode
    except Exception:
        pass
    rp = RPUI.RampPanel(io, parent, QtCore.Qt.Tool | QtCore.Qt.FramelessWindowHint
                        | QtCore.Qt.WindowDoesNotAcceptFocus | QtCore.Qt.NoDropShadowWindowHint)
    rp.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)
    rp.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
    rp.setAttribute(QtCore.Qt.WA_AlwaysShowToolTips, True)
    rp.setFocusPolicy(QtCore.Qt.NoFocus)
    rp.setObjectName("qkPaintRamp")

    def after():
        try:
            ctl.refresh()
        except Exception as e:
            SC.log("Ramp (refresh): %s" % e)
    rp.after = after
    rp.hide()
    return rp


def render_bar():
    """0.40.6: show the toolbar in the render image? (user value)"""
    try:
        return bool(int(lx.eval("user.value qkLight.renderBar ?")))
    except Exception:
        return True


def drag_pause(on):
    """0.44.3.11 Option "Pause Octane While Dragging": Octane pauses during a
    live drag (render image, Light Studio), the sketch shows the light; on
    release Octane renders again. Call outside the refire block."""
    import qkCore
    c = getattr(qkCore, "_qkl_octpaint", None)
    if c is None or not c.active or not c.sketch_drag:
        return False
    try:
        if on:
            if c.sketch or c.octane_status() in (None, 0) or c.octane_paused():
                return False                             # already sketching / no render
            lx.eval("octane.pause")
            c.start_sketch("drag")
            return True
        if c.sketch and c.sketch_by == "drag":
            c.stop_sketch()
            c.resume_octane()
            return True
    except Exception as e:
        SC.log("Sketch while dragging: %s" % e)
    return False


def _instance():
    import qkCore
    c = getattr(qkCore, "_qkl_octpaint", None)
    # 0.44.4.7: an instance without the profile ramp (before reloading) is also
    # replaced -- if paint mode was on, it is on again afterwards
    if c is None or not hasattr(c, "brush") or not hasattr(c, "ramp_cancel"):
        old = c
        c = qkCore._qkl_octpaint = _Paint()
        if old is not None:
            was = bool(getattr(old, "active", False))
            try:
                old.set_active(False)
            except Exception:
                pass
            if was:
                try:
                    c.set_active(True)
                except Exception as e:
                    SC.log("Paint in Render (reload): %s" % e)
    return c


def is_active():
    return _instance().active


def set_active(on):
    return _instance().set_active(on)


def attached():
    return _instance().label is not None


def flash(text, seconds=5.0):
    """Message for a few seconds below the bar in the render image."""
    c = _instance()
    c.flash_text = text
    c.flash_until = time.time() + seconds
    if c.overlay is not None:
        c.overlay.update()
        try:
            from PySide6 import QtCore
            QtCore.QTimer.singleShot(int(seconds * 1000) + 50, c._update)
        except Exception:
            pass
