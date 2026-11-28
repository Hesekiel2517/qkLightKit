# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Info field on the selected light (0.44.3.4, control concept 5, Plan 4.10 part 2b).

The info line under the name in the render image is made of segments. Values
(EV, size, softness, distance) are dragged left/right, toggles
(mode, solo, mute) are clicked. No Qt and no Modo: segments from the
values of a light, steps while dragging, command per segment and the
preview while dragging. The steps are the same as for the wheel
(qkCore.gestures), the command is the same (studio.octaneTune).

Values (dict) as the render view reads them:
    kind     softbox | strip | octa | spot | kugel | scrim | ...
    ev       stops (log2 of the intensity) or None (off)
    size     degrees (with beam = cone angle of the spot)
    beam     True: "size" is the cone (light aims, studio.octaneTune -> slBeam)
    soft     0..1 (1 - edge hardness)
    dist     metres or None (HDR light)
    mode     orbit | target | free | None
    solo, mute
    scrim    True: size via the corners, no mode
"""
from . import gestures as G

STEP_PX = 8.0                    # pixels per step while dragging (like a notch)
VALUE_KEYS = ("ev", "size", "soft", "dist")
TOGGLE_KEYS = ("mode", "solo", "mute")
MODES = ("orbit", "target", "free")
SEP = " · "

KIND_TEXT = {"softbox": "Softbox", "strip": "Strip", "octa": "Octa", "spot": "Spot",
             "kugel": "HDR light", "scrim": "Scrim"}

SIZE_LIMITS = (0.5, 179.0)
BEAM_LIMITS = (1.0, 179.0)
DIST_LIMITS = (0.02, 50.0)

HINTS = {
    "kind": "Info line · drag a value left/right to change it · click Orbit/S/M",
    "ev": "Intensity · drag left/right: 1/3 EV per step · wheel works here too",
    "size": "Size · drag left/right (the amount of light stays) · wheel works here too",
    "soft": "Softness of the edge · drag left/right · wheel works here too",
    "dist": "Distance · drag right or wheel up = farther (a number here, not a push into the scene)",
    "mode": "Placement · click: Orbit → Target → Free",
    "solo": "Solo · click (again = previous state), like the key S",
    "mute": "Mute · click, like the key M",
}


def kind_text(kind):
    return KIND_TEXT.get(kind, str(kind or "Light").capitalize())


def text(vals, key):
    """Display text of a segment."""
    if key == "kind":
        return kind_text(vals.get("kind"))
    if key == "ev":
        ev = vals.get("ev")
        return "off" if ev is None else "%+.1f EV" % ev
    if key == "size":
        return ("%.0f° beam" if vals.get("beam") else "%.0f°") % float(vals.get("size") or 0.0)
    if key == "soft":
        return "soft %.2f" % float(vals.get("soft") or 0.0)
    if key == "dist":
        return "%.2f m" % float(vals.get("dist") or 0.0)
    if key == "mode":
        return str(vals.get("mode") or "").capitalize()
    if key == "solo":
        return "S"
    if key == "mute":
        return "M"
    return ""


def keys(vals):
    """Segments in order for a light."""
    out = ["kind", "ev"]
    if not vals.get("scrim"):
        out.append("size")
    out.append("soft")
    if vals.get("dist") is not None:
        out.append("dist")
    if vals.get("mode") and not vals.get("scrim") and vals.get("kind") != "spot":
        out.append("mode")                      # spots always aim (light spot)
    out += ["solo", "mute"]
    return out


def segments(vals):
    """[(key, text, on)] -- on: toggle on (Solo/Mute), or True for values."""
    out = []
    for k in keys(vals):
        on = bool(vals.get(k)) if k in ("solo", "mute") else True
        out.append((k, text(vals, k), on))
    return out


def line(vals):
    """Whole line as text (as up to 0.44.3.3, plus S/M)."""
    return SEP.join(t for _k, t, _on in segments(vals))


def steps(dx):
    """Steps for a drag of dx pixels (positive to the right); whole
    steps towards zero so that jitter changes nothing."""
    k = float(dx) / STEP_PX
    return int(k) if k >= 0 else -int(-k)


def tune_args(key, k):
    """(what, steps) for studio.octaneTune at k steps in segment key,
    or None. Same steps as the wheel: ev 1/3 EV (octaneTune counts in
    1/4 stops), size x1.1, soft edge hardness -0.05, dist right = farther
    (wheel up = closer = positive steps)."""
    if key == "ev":
        return "ev", k * 4.0 / 3.0
    if key == "size":
        return "width", float(k)
    if key == "soft":
        return "soft", float(k)
    if key == "dist":
        return "dist", -float(k)
    return None


def tune_cmd(rid, key, k):
    a = tune_args(key, k)
    if a is None:
        return None
    return "studio.octaneTune item:{%s} what:%s steps:%.4f" % (rid, a[0], a[1])


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def preview(vals, key, k):
    """Values as they look after k steps in segment key (for the display
    while dragging; for HDR lights the drag only takes effect on release)."""
    v = dict(vals)
    if key == "ev" and v.get("ev") is not None:
        v["ev"] = v["ev"] + k * G.EV_PER_NOTCH
    elif key == "size":
        lo, hi = BEAM_LIMITS if v.get("beam") else SIZE_LIMITS
        v["size"] = _clamp(float(v.get("size") or 0.0) * G.SIZE_FACTOR ** k, lo, hi)
    elif key == "soft":
        v["soft"] = _clamp(float(v.get("soft") or 0.0) + G.HARDNESS_STEP * k, 0.0, 1.0)
    elif key == "dist" and v.get("dist") is not None:
        v["dist"] = _clamp(float(v["dist"]) * G.DIST_FACTOR ** k, *DIST_LIMITS)
    return v


def next_mode(mode):
    m = str(mode or "orbit").lower()
    i = MODES.index(m) if m in MODES else -1
    return MODES[(i + 1) % len(MODES)]


def click_cmd(rid, key, vals):
    """Command for a click on a toggle segment, or None."""
    if key == "mode" and vals.get("mode"):
        return "studio.placeMode item:{%s} mode:%s" % (rid, next_mode(vals["mode"]))
    if key == "solo":
        return "studio.soloKey"
    if key == "mute":
        return "studio.mute"
    return None


def hint(key):
    return HINTS.get(key, HINTS["kind"])
