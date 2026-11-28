# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Gesture table (0.44.3) -- one place for the render view, Light Studio and
the legend ("?").

Plan 4.4/4.5, review 0.41.5 section 2.2, decision 2 (Leonard,
2026-11-03: gestures the same everywhere). No Qt and no Modo, so that views,
legend, README and tests read the same table. Texts in English
(user interface); a text table for translations comes with the
community version.

Wheel (on the selected light or the part under the mouse):
    0.54.1 light (Leonard 24.11.: "old mapping back"): wheel = intensity,
    Shift = size, Cmd/Ctrl = softness, Alt = distance, Shift+Alt =
    stretch, Cmd+Alt = rotation; + / - stays intensity. Lamps: wheel = intensity,
    Shift = size, Cmd = softness, Alt = distance of the light. Flags: wheel = density.
"""

# ------------------------------------------------------------------ targets
LIGHT = "light"          # light (fixture, HDR light, spot) or its effect in the image
LAMP = "lamp"            # lamp on a fixture
FLAG = "flag"            # flag on a fixture (mask)
BGLAMP = "bglamp"        # background lamp
BACKDROP = "backdrop"    # background as a whole (Backdrop tool, no lamp hit)
CARD = "card"            # flag card in front of the product
STUDIO = "studio"        # studio sphere (chip in Light Studio)
TARGETS = (LIGHT, LAMP, FLAG, BGLAMP, BACKDROP, CARD, STUDIO)

# ------------------------------------------------------------------ actions
INTENSITY = "intensity"
# 0.44.4.20 (Leonard: "Can you invert the brightness scrolling? Scroll down, less
# brightness"): notches for intensity use this sign
INTENSITY_SIGN = -1.0


def wheel_steps(act, steps):
    """Notches for a wheel action (intensity inverted, see INTENSITY_SIGN)."""
    return steps * INTENSITY_SIGN if act == INTENSITY else steps
SIZE = "size"
STRETCH = "stretch"        # 0.52.0
ROTATION = "rotation"      # 0.52.0
SOFTNESS = "softness"
DISTANCE = "distance"
DENSITY = "density"

MODS = ("", "shift", "cmd", "alt", "shift+alt", "cmd+alt")     # 0.54.1: two combinations

WHEEL = {
    # 0.53.0 (Leonard 16.11.: "wheel in Light Studio as in the render view" -- one rule).
    # 0.54.1 (Leonard 24.11.: "Is the scroll to intensity function still there? ... by
    # scrolling the distance" -- chosen: old mapping back): wheel = intensity,
    # Alt = distance; stretch and rotation on Shift+Alt / Cmd+Alt
    LIGHT:    {"": INTENSITY, "shift": SIZE, "cmd": SOFTNESS, "alt": DISTANCE,
               "shift+alt": STRETCH, "cmd+alt": ROTATION},
    LAMP:     {"": INTENSITY, "shift": SIZE, "cmd": SOFTNESS, "alt": DISTANCE},   # Alt: distance of the light
    FLAG:     {"": DENSITY, "shift": SIZE, "cmd": SOFTNESS},
    BGLAMP:   {"": INTENSITY, "shift": SIZE, "cmd": SOFTNESS},
    BACKDROP: {"cmd": INTENSITY},                       # wheel without a key stays with Octane
    CARD:     {"": SOFTNESS},                           # 0.44.3.9: softness of this flag
    STUDIO:   {"": INTENSITY},
}

# 0.52.0 (Leonard: "Right now it still feels like a fight" -- chosen: "where" in the
# image, "how" with the wheel): in the render view the wheel shapes the selected light; the
# reflection shows it at once, Octane renders when the wheel rests. Intensity also on + / -.
WHEEL_VIEW = WHEEL[LIGHT]   # 0.53.0: the same table (render view and Light Studio)
ROT_PER_NOTCH = 5.0       # degrees of rotation per notch
STRETCH_FACTOR = 1.1      # stretch times 1.1 per notch
EV_KEYS = ("+", "-")      # intensity in the render view: 1/3 stop per press


def view_wheel_action(shift=False, cmd=False, alt=False):
    """0.52.0: wheel on the selected light in the render view."""
    return wheel_action(LIGHT, shift, cmd, alt)


TARGET_TEXT = {LIGHT: "light", LAMP: "lamp", FLAG: "flag", BGLAMP: "backdrop lamp",
               BACKDROP: "whole backdrop", CARD: "flag card", STUDIO: "studio"}
ACTION_TEXT = {INTENSITY: "intensity (1/3 EV per notch, wheel down = darker)", SIZE: "size", SOFTNESS: "softness",
               STRETCH: "stretch (wider ↔ taller)", ROTATION: "rotation (5° per notch)",
               DISTANCE: "distance (wheel up = closer)", DENSITY: "density"}
MOD_TEXT = {"": "Wheel", "shift": "Shift+wheel", "cmd": "Cmd/Ctrl+wheel", "alt": "Alt+wheel",
            "shift+alt": "Shift+Alt+wheel", "cmd+alt": "Cmd+Alt+wheel"}
MOD_SHORT = {"": "Wheel", "shift": "Shift", "cmd": "Cmd", "alt": "Alt", "shift+alt": "Shift+Alt",
             "cmd+alt": "Cmd+Alt"}

# Steps per notch -- the same for all views (studio.octaneTune computes
# with the same values)
EV_PER_NOTCH = 1.0 / 3.0
SIZE_FACTOR = 1.1        # size times 1.1 per notch
DIST_FACTOR = 1.12       # distance divided by 1.12 per notch (wheel up = closer)
HARDNESS_STEP = 0.05     # softness: edge hardness -0.05 per notch
LAMP_SOFT_FACTOR = 1.1   # lamps/flags: softness times 1.1 per notch
FLAG_DENSITY = 0.8       # flag: transmission times 0.8 per notch



# 0.44.3.9: hint lines for light symbols (Select) and the softness per flag
MARK_HINT = "%s · Click: select it – then ring, handles and info line · Shift+click: add to the selection"
CARD_SOFT_HINT = ("Softness of this flag – its soft edge in % of the shadow · drag left/right or wheel "
                  "(the flag moves toward the light or the product)")

# 0.44.3.6: hint line while a flag polygon is open
FLAG_POLY_HINT = ("Flag polygon · click: next point · double-click, Enter or the first point: done · "
                  "Backspace: last point off · Esc: cancel")

# 0.44.3.2: hint line while a gradient is open (Place / Reflect)
GRADIENT_EDIT_HINT = ("Gradient · drag across it: width · drag its points: move · "
                      "drag elsewhere: new gradient · Esc: done")

def mod_key(shift=False, cmd=False, alt=False):
    """One modifier: '', 'shift', 'cmd', 'alt', 0.54.1 also 'cmd+alt' and
    'shift+alt'. Otherwise several at once: Cmd before Shift."""
    if alt:
        if cmd:
            return "cmd+alt"
        if shift:
            return "shift+alt"
        return "alt"
    if cmd:
        return "cmd"
    if shift:
        return "shift"
    return ""


def wheel_action(target, shift=False, cmd=False, alt=False):
    """Action of the wheel on this target with these modifiers, or None.
    0.54.1: a combination the target does not know counts as Alt alone."""
    row = WHEEL.get(target, {})
    k = mod_key(shift, cmd, alt)
    if k in row:
        return row[k]
    return row.get("alt") if "+" in k else None


def wheel_hint(target):
    """Short form for the hint line: 'Wheel intensity · Shift size · ...'."""
    row = WHEEL.get(target, {})
    lab = lambda m: MOD_SHORT[m] if (m == "" or "" in row) else MOD_TEXT[m]   # without a wheel row: "Alt+wheel"
    return " · ".join("%s %s" % (lab(m), row[m]) for m in MODS if m in row)


def wheel_rows():
    """[(target, input, meaning)] for legend and README."""
    out = []
    for t in TARGETS:
        for m in MODS:
            a = WHEEL[t].get(m)
            if a:
                out.append((TARGET_TEXT[t], MOD_TEXT[m], ACTION_TEXT[a]))
    return out


def wheel_summary(targets=TARGETS):
    """Short form for the legend: targets with the same mapping together, one
    line each 'Wheel intensity · Shift size · ...'."""
    out = []
    for t in targets:
        h = wheel_hint(t)
        for i, (names, hh) in enumerate(out):
            if hh == h:
                out[i] = (names + [TARGET_TEXT[t]], hh)
                break
        else:
            out.append(([TARGET_TEXT[t]], h))
    return [(", ".join(n).capitalize(), h) for n, h in out]


# ------------------------------------------------------------------ general
GENERAL = (
    ("Click a light", "select it – the wheel and the handles act on the selected light only"),

    ("Drag inside the light", "move the light"),
    ("Drag the outline (size handles before 0.51.9)", "move that edge, the opposite edge stays (the light turns around its pivot, which stays on the product; Free lights slide)"),
    ("Alt+drag the outline", "both sides at once"),
    ("N", "labels: selected light · all lights · off"),
    ("E / Lamps", "lamp mode: place lamps on the selected light – the reflection becomes the scrim; E again = done"),
    ("Drag a lamp (lamp mode)", "circle = round lamp: inside = move, edge = size; line + arrow = gradient: "
                                "line = move, arrow tip = direction and reach"),
    ("Active round lamp (lamp mode)", "dashed ring = softness, diamond = tilt and direction, cross = move; "
                                      "Alt+drag in the circle tilts it too"),
    ("Click in the reflection (lamp mode)", "the active lamp jumps there; no lamp active or Shift+click: a new lamp "
     "there (click a lamp first to make it the active one)"),
    ("L (lamp mode)", "round ↔ gradient (Delete removes the lamp under the mouse)"),
    ("Ramp (lamp mode)", "softness and end brightness of the active lamp; ● ▶ ◀ ◆ = round, gradient left/right, both sides"),
    ("Right-click", "menu of what is under the mouse"),
    ("S / M", "solo (S again = back) / mute the selected lights"),
    ("Delete", "remove what is under the mouse, otherwise the selected light"),
    ("Esc", "cancel the drag; otherwise close the legend / put the tool down"),
    ("?", "show or hide this legend"),
)

# 0.44.3.11: render view toolbar -- sketch (Leonard: draw lights without
# Octane reloading)
VIEW_GESTURES = (
    ("Wheel on the selected light", "intensity · Shift: size · Cmd: softness · Alt: distance (wheel up = closer) · "
                                    "Shift+Alt: stretch · Cmd+Alt: rotation – shape shows in the reflection at "
                                    "once, Octane renders when the wheel rests (0.54.1)"),
    ("+ / −", "intensity of the selected lights, ⅓ stop per press (0.52.0)"),
    ("Dragging in the render view", "the kit shows the new reflection as light; Octane renders it when you let go"),   # 0.44.4.7
    ("Pause Octane", "sketch: what you change on the lights is estimated over the still image (light and "
                     "reflections from the materials, no shadows); resume Octane = render"),   # 0.44.4.19
)

# 0.44.3.4: info field under the name of the selected light (render view,
# qkCore.infofield) -- in every tool
INFO_GESTURES = (
    ("Drag a value in the info line", "change it: EV, size, softness, distance (left/right, same steps as the wheel)"),
    ("Wheel over a value", "change that value"),
    ("Click Orbit / Target / Free", "next placement mode"),
    ("Click S / M", "solo (again = back) / mute"),
    ("Click a value or the light's kind", "goes to the tool, as if the line were not there (not in Select)"),
)

# ------------------------------------------------------------------ render view
# Tool: (key, symbol, name, short, gestures). "short" appears on switching.
LEGACY_TOOLS = {
    "zeiger": ("1", "↖", "Select", "select lights and shape them – adds no new lights", (
        ("Click a light's symbol", "select it (Shift: add) – then ring, handles and info line"),
        ("Click", "select a light"),
        ("Drag inside the light", "move it (Octane renders it when you let go)"),
        ("Drag a handle", "shape it"),
        ("E (Lamps)", "edit the lamps of the selected light"),
    )),
    "place": ("2", "✦", "Place", "the selected light goes where you click", (
        ("Click", "the selected light goes there (none selected: a new light)"),
        ("R / I / E / W", "method: Reflect · Illuminate · Edge · Shadow"),
        ("Drag (Reflect)", "gradient in the reflection, bright where you start"),
        ("Then drag across it", "width of the gradient (too wide for a softbox: HDR light)"),
        ("Alt+drag (Reflect)", "even reflection from start to end, no gradient (e.g. bottle to cap)"),
        ("Drag its points", "move start, end or width on the product · Esc: done"),
        ("Shift+click", "always a new light"),
        ("Cmd+drag", "gradient as a new light"),
        ("Alt+click", "aim the selected light here"),
        ("Shift+drag", "slide the selected light across the view (it swings around its pivot on the product; Free lights move straight)"),
    )),
    "scrim": ("3", "▢", "Scrim", "softboxes whose reflection fills a rectangle", (
        ("Drag on a flat surface", "new Scrim filling the rectangle (also over another, unselected Scrim)"),
        ("Click inside a Scrim", "select it (Alt+click: the next one underneath)"),
        ("Click inside the selected Scrim", "add a lamp (Cmd+click: a flag)"),
        ("Drag inside the selected Scrim", "linear gradient lamp"),
        ("Corners / edges", "Scrim size"),
        ("T", "reflection over details on/off"),
    )),
    "licht": ("4", "☀", "Illuminate", "light a point from above", (
        ("Click", "brightest at this point"),
        ("Drag", "bright → darker"),
        ("Alt", "as an HDR light"),
    )),
    "spot": ("5", "◎", "Spot", "a spotlight's pool on the product", (
        ("Drag", "the light pool, centre → edge"),
        ("Handles", "◆ side/tilt, ■ size, ○ edge"),
        ("Drag the pool's centre", "it stays on its surface, also behind objects · Cmd: onto what is in front"),
    )),
    "flag": ("6", "▮", "Flag", "a black card that shadows the selected light", (
        ("Drag (light selected)", "a rectangle where its shadow should fall"),
        ("Click, click, click …", "a polygon: each point lies on the shadow's edge"),
        ("Double-click / Enter / first point", "polygon done · Backspace: last point off · Esc: cancel"),
        ("Drag a corner / inside", "move that point / the whole shadow"),
        ("Drag “soft %” / wheel on a flag", "softness of this flag (its soft edge in % of the shadow)"),
        ("Dashed line (spot)", "edge of the spot's light pool – a flag outside it casts no shadow"),
    )),
    "wurf": ("7", "◢", "Shadow", "move the selected light so its shadow lands there", (
        ("Drag (light selected)", "from an edge to where the shadow should land"),
    )),
    "hg": ("8", "◫", "Backdrop", "light the backdrop inside the camera frame", (
        ("Click / drag", "new backdrop lamp (drag = with size)"),
        ("Wheel on a lamp", "its intensity (Shift size, Cmd softness)"),
        ("Cmd+wheel elsewhere", "the whole backdrop"),
        ("Delete", "remove the lamp under the mouse"),
    )),
    # 0.51.0 paint light (build plan Painting 6.3; Leonard 9.11.: soft brushes, eraser)
    "paint": ("9", "✎", "Paint", "paint light onto the product – the kit turns each stroke into a light", (
        ("Paint", "a light where you paint (dab: a highlight, stroke: a band, flat surface: a scrim)"),
        ("Wheel / Shift / Cmd", "strength (⅓ stop) / brush size / softness"),
        ("E", "eraser: takes painted light away (all of it: the light goes)"),
        ("X", "darker: holds light back with a flag"),
        ("A / R / I", "Auto · Reflect · Illuminate"),
        ("F / O", "mask: only the surface / only the object under the start (off: the whole product)"),
        ("Paint inside the selected light", "it grows (Alt: always the selected light)"),
        ("Shift+paint", "always a new light"),
        ("Esc", "cancel the stroke · Esc again: back to Light"),
    )),
    # 0.51.9 (Leonard: "a polygon tool like for the flags, where you circle the surface")
    "area": ("0", "⬠", "Area", "circle the area where the reflection should be – the kit fits a light to it", (
        ("Click, click, click …", "an area (each point on the edge of the reflection you want)"),
        ("Drag", "draw the edge freehand (back to the start: done)"),
        ("Double-click / Enter / first point", "done – a new light fills the area · Backspace: last point off"),
        ("Drag a point of the selected light's area", "move it – the light is fitted again on release"),
        ("Click on the area's line", "a new point there (drag it)"),
        ("Wheel / Cmd+wheel", "strength (⅓ stop) / soft edge"),
        ("A / R / I", "Auto · Reflect · Illuminate"),
        ("Alt+done", "the selected light takes the area too"),
        ("Esc", "cancel the area · Esc again: drop the tool"),
    )),
}

# 0.53.0 (gesture table "one tool", Leonard 16.11.: approved): 5 instead of 10
# tools. Light combines Select, Place, Illuminate, Spot and Shadow; Scrim merges into
# Area (Shift+rectangle). The old tools (LEGACY_TOOLS) keep running internally.
LIGHT_METHODS = (("reflect", "R", "Reflect", "the reflection lands where you click"),
                 ("illuminate", "I", "Illuminate", "brightest where you click, light from above"),
                 ("pool", "P", "Pool", "a spotlight's pool where you click (drag: centre → edge)"),
                 ("edge", "K", "Edge", "edge light from behind, grazing the point"),
                 ("shadow", "W", "Shadow", "the selected light's shadow lands where you click "
                                           "(drag: from the edge that casts it)"))

RENDER_TOOLS = {
    "light": ("1", "✦", "Light", "select lights, shape them, put them where you click", (
        ("Click a light", "select it (Shift: add) – drag, outline and wheel then act on it"),
        ("Click on the product", "the selected light goes there; none selected: a new light (method)"),
        ("Shift+click", "always a new light"),
        ("Drag on the product (Reflect)", "a gradient, bright where you start (Alt: even) – then drag a "
                                          "line across it for the width; Shift: a new light (0.55)"),
        ("Click beside the product / Esc", "deselect"),
        ("R / I / P / K / W", "method: Reflect · Illuminate · Pool (spot) · Edge · Shadow"),
        ("Drag inside the light", "move it (Octane renders it when you let go)"),
        ("Cmd+drag inside the light", "move it, but stay on the surface you grabbed"),
        ("Drag the outline", "that edge goes to the mouse, the opposite edge stays (Alt: both sides)"),
        ("Wheel / Shift / Cmd / Alt", "intensity / size / softness / distance · Shift+Alt stretch · "
                                      "Cmd+Alt rotation · + / − intensity"),
        ("Alt+click", "aim the selected light here"),
        ("Drag (Pool)", "the light pool, centre → edge"),
        ("Click / drag (Shadow)", "the product's shadow lands there / from the edge that casts it to there"),
        ("E (Lamps)", "edit the lamps of the selected light – Esc, a tool or a method: done"),
    )),
    "area": ("2", "⬠", "Area", "circle the area where the reflection should be – the kit fits a light to it", (
        ("Click, click, click …", "an area (each point on the edge of the reflection you want)"),
        ("Drag", "draw the edge freehand (back to the start: done)"),
        ("Double-click / Enter / first point", "done – a new light fills the area · Backspace: last point off"),
        ("Shift+drag on a flat surface", "a rectangle: a Scrim whose reflection fills it"),
        ("Drag a point of the selected light's area", "move it – the light is fitted again on release"),
        ("Click on the area's line", "a new point there (drag it)"),
        ("Wheel / Cmd+wheel", "strength (⅓ stop) / soft edge"),
        ("A / R / I", "Auto · Reflect · Illuminate"),
        ("Alt+done", "the selected light takes the area too"),
        ("Esc", "cancel the area · Esc again: back to Light"),
    )),
}
for _k, _key in (("paint", "3"), ("flag", "4"), ("hg", "5")):   # unchanged, new key
    RENDER_TOOLS[_k] = (_key,) + LEGACY_TOOLS.pop(_k)[1:]
LEGACY_TOOLS.pop("area")
RENDER_TOOLS = dict(sorted(RENDER_TOOLS.items(), key=lambda kv: kv[1][0]))
LIGHT_FAMILY = ("zeiger", "place", "spot", "wurf", "licht")   # internal: tool Light


def visible_tool(brush, back=None):
    """0.53.0: toolbar button for the internal tool (Light for Select,
    Place, Spot, Shadow, Illuminate; Area for a scrim from Area)."""
    if brush in LIGHT_FAMILY:
        return "light"
    if brush == "scrim":
        return "area" if back == "area" else "light"
    return brush


def _tool(tool):
    return RENDER_TOOLS.get(tool) or LEGACY_TOOLS.get(tool) or RENDER_TOOLS.get(visible_tool(tool))


# ------------------------------------------------------------------ Light Studio
MAP_GESTURES = (
    ("Click a light", "select it; click on empty map = deselect all"),
    ("Drag a light", "direction (area lights follow live); a Free light circles the point it faces"),
    ("Alt+drag a light", "distance"),
    ("Shift+Alt+drag a light", "rotation"),
    ("Shift+drag a light", "copy it and drag the copy"),
    ("Drag a size handle", "that edge (Alt: both sides)"),
    ("E / Edit Lamps", "edit the lamps on the selected light – same symbols and ramp as in the render view"),
    ("Double-click inside a light (Edit Lamps)", "new lamp (L = round ↔ gradient)"),
    ("Wheel on empty map", "zoom (Cmd+Shift+wheel: zoom anywhere)"),
    ("Wheel on the studio chip", "studio level"),
    ("+ / −", "intensity of the selected lights, ⅓ stop per press (0.53.0)"),
)


# 0.44.4: Plan View (top view in Light Studio, qkLight_ui.planview)
PLAN_GESTURES = (
    ("Drag a light", "move it over the floor, the height stays (Orbit/Target keep aiming at their pivot, "
                     "Free keeps its direction, HDR lights turn around the studio)"),
    ("Drag a + (pivot or target)", "move the point the light aims at; the light stays"),
    ("Closer or farther", "the reflection and brightness on the product stay, the light grows or shrinks (like Alt+wheel)"),
    ("Alt+wheel on a light, wheel on a +", "height (Shift: fine)"),
    ("Wheel / Shift / Cmd on a light", "size / stretch / softness, as everywhere (0.53.0)"),
    ("Wheel on empty space", "zoom; drag on empty space = pan; double-click or F = fit"),
    ("Esc while dragging", "back to where the drag began"),
)


def tool_name(tool):
    t = _tool(tool)
    return t[2] if t else tool


def tool_tip(tool):
    """Tooltip of a tool: short text + all gestures in one line."""
    t = _tool(tool)
    if not t:
        return ""
    return "%s – %s" % (t[3][:1].upper() + t[3][1:], " · ".join("%s: %s" % g for g in t[4]))


def tool_hint(tool, n=3):
    """Hint line with no target under the mouse: tool and its first gestures."""
    t = _tool(tool)
    if not t:
        return ""
    return "%s · %s · ? all gestures" % (t[2], " · ".join("%s: %s" % g for g in t[4][:n]))


def target_hint(target, name=None, selected=True):
    """Hint line over a target (light, lamp, ...)."""
    head = name or TARGET_TEXT.get(target, target).capitalize()
    if target == LIGHT and not selected:
        return "%s · Click: select it (then wheel and handles)" % head
    w = wheel_hint(target)
    tail = {LIGHT: "Right-click: menu", LAMP: "Drag: move", FLAG: "Drag: move",
            BGLAMP: "Delete: remove", CARD: "Right-click: menu"}.get(target)
    return " · ".join(x for x in (head, w, tail) if x)


def handle_hint(kind):
    """Hint line over a handle."""
    if kind == "size":
        return "Size handle · Drag: this edge, the opposite edge stays · Alt+drag: both sides"
    if kind == "lamp":
        return "Lamp · Drag: move · " + wheel_hint(LAMP)
    if kind == "ring":
        return "Light · Drag: move · " + wheel_hint(LIGHT)
    return ""


def legend(view="render", tool=None):
    """[(heading, [(gesture, meaning)])] for the "?" legend."""
    out = []
    if view == "render":
        t = RENDER_TOOLS.get(visible_tool(tool)) if tool else None
        if t:
            out.append(("%s (key %s)" % (t[2], t[0]), list(t[4])))
        out.append(("Tools", [("%s  %s" % (v[0], v[1]), "%s – %s" % (v[2], v[3]))
                              for _k, v in sorted(RENDER_TOOLS.items(), key=lambda kv: kv[1][0])]))
        out.append(("Info line (selected light)", list(INFO_GESTURES)))
        out.append(("Render view", list(VIEW_GESTURES)))
    elif view == "plan":
        out.append(("Plan View", list(PLAN_GESTURES)))
    else:
        out.append(("Light Studio", list(MAP_GESTURES)))
    tg = [t for t in TARGETS if t not in (STUDIO, LIGHT)] if view == "render" else [LIGHT, LAMP, BGLAMP, STUDIO]
    first = []
    if view == "render":                                  # 0.52.0: the wheel shapes the selected light
        first = [("Selected light", " · ".join("%s %s" % (MOD_SHORT[m], WHEEL_VIEW[m]) for m in MODS
                                               if m in WHEEL_VIEW) + " · + / − also intensity")]
    out.append(("Wheel (on the selected light, or the part under the mouse; Cmd = Ctrl)",
                first + wheel_summary(tg) + [("Steps", "1/3 EV per notch · wheel up = closer")]))
    out.append(("Everywhere", list(GENERAL)))
    return out


def markdown():
    """Gestures section for the README (from the same table)."""
    lines = ["| Gesture | On | Does |", "|---|---|---|"]
    for t, m, a in wheel_rows():
        lines.append("| %s | %s | %s |" % (m, t, a))
    for g, a in GENERAL:
        if g == "?":
            continue
        lines.append("| %s | everywhere | %s |" % (g, a))
    for g, a in INFO_GESTURES:
        lines.append("| %s | info line (render view) | %s |" % (g, a))
    for g, a in VIEW_GESTURES:
        lines.append("| %s | render view | %s |" % (g, a))
    for g, a in PLAN_GESTURES:
        lines.append("| %s | Plan View | %s |" % (g, a))
    return "\n".join(lines)
