# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_config.py
#
# CENTRAL CONFIGURATION + shared helpers of the qkLight Kit (v0.4).
# No server (no bless) -- imported by the studio_* commands.
#
# ############################################################################
# Values marked (LIVE) were checked on 2026-10-07 in Modo 17.1v1 + Octane.
# ############################################################################

import os
import sys

# libs/ onto the path (index.cfg imports libs too; doing it twice does no harm)
_KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_LIBS = os.path.join(_KIT, "libs")
if _LIBS not in sys.path:
    sys.path.insert(0, _LIBS)

import collections
import math
import lx
import modo

from qkCore import arealight as AL
from qkCore import placement as PL
from qkCore import vec
from qkLight_lx import animwrite as _AW

# --- Octane types and channel names ------------------------------------------
EMIS_TYPE       = "cmOctaneTextureemission"   # (LIVE)
EMIS_TEX_CHAN   = "efficiencyortexture"       # (LIVE) NOT "texture"!
DIFFUSE_EMIS_CHAN = "emission"                # (LIVE) input on the diffuse
EMIS_POWER      = 1.0                         # (LIVE: default was 100)
EMIS_SURFACE_BRIGHTNESS = True                # brightness independent of the radius

# --- Names / tags ------------------------------------------------------------
PACKAGE       = "qkLight"          # channel package on the light locator (studio_package.py)
STUDIO_PACKAGE = "qkLightStudio"   # 0.43.6: package on the folder "qkLight Studio" (active look)
CANVAS_NAME   = "SLK_Canvas"

TAG_ROLE = "SLKR"   # canvas | diffuse | rig | emis | mat | ...
TAG_ORDER = "SLKO"  # on the rig root: position in the chain (stable when renaming)
TAG_LIGHT = "SLKL"  # on the rig root (area): ident of the Modo area light
TAG_DRV   = "SLKD"  # on the rig root (area): ident of the driver
TAG_BACKDROP = "SLKB"   # on the canvas: gradient preset (qkCore.lobe.BACKDROPS)
TAG_BACKGAIN = "SLKG"   # on the canvas: brightness of the gradient

DRIVER_TYPE = "qkLight.areaDriver"   # channel modifier (studio_driver.py)
LOOK_DRIVER_TYPE = "qkLight.lookDriver"   # 0.43.6: weight of a look (studio_driver.py)
LOOK_CHAN = "qkLook"                      # 0.43.6: active look (id) on the studio folder
SEQ_CHAN = "qkLookSeq"                     # 0.48.0: look sequence on (1) / off (0)
SEQ_W_CHANS = tuple("qkLW%d" % k for k in range(16))   # 0.48.0: weight per look id (keyed)
STUDIO_CHANNELS = ([(LOOK_CHAN, "integer", 0, 0, 30, "Active Look"),
                    (SEQ_CHAN, "integer", 0, 0, 1, "Look Sequence")]
                   + [(n, "float", 0.0, 0.0, 1.0, "Look Weight %d" % k)
                      for k, n in enumerate(SEQ_W_CHANS)])

# --- Rig root channels (name, type, default, min, max, username) --------------
# Degrees as FLOAT (not "angle"): angle channels store radians.
# Boolean defaults MUST be passed as a number: channel.create
# silently ignores "default:true" (LIVE checked).
RIG_CHANNELS = [
    ("slAzimuth",   "float",   0.0,  -360.0, 360.0,   "Azimuth (°)"),
    ("slElevation", "float",   30.0, -90.0,  90.0,    "Elevation (°)"),
    ("slSize",      "float",   20.0,  0.5,   90.0,    "Size (°)"),
    ("slStretch",   "float",   1.0,   0.1,   10.0,    "Stretch"),
    ("slRotation",  "float",   0.0,  -180.0, 180.0,   "Rotation (°)"),
    ("slHardness",  "float",   0.35,  0.0,   1.0,     "Hardness"),
    ("slFeather",   "float",   1.0,   0.25,  4.0,     "Feather Curve"),
    ("slIntensity", "float",   4.0,   0.0,   1.0e7,   "Intensity"),   # 0.35.10: open-ended (spots with a small lamp)
    ("slKelvin",    "float",   5600.0, 1000.0, 12000.0, "Kelvin"),
    ("slUseKelvin", "boolean", 1,     None,  None,    "Use Kelvin"),
    ("slSolo",      "boolean", 0,     None,  None,    "Solo"),
    ("slMute",      "boolean", 0,     None,  None,    "Mute"),
    # v0.4
    ("slGroup",     "integer", 0,     0,     4,       "Group"),
    ("slPinStrength", "float", 0.0,   0.0,   1.0,     "Pin Strength"),
    ("slPinPX",     "float",   0.0,   None,  None,    "Pin P.X"),
    ("slPinPY",     "float",   0.0,   None,  None,    "Pin P.Y"),
    ("slPinPZ",     "float",   0.0,   None,  None,    "Pin P.Z"),
    ("slPinNX",     "float",   0.0,   None,  None,    "Pin N.X"),
    ("slPinNY",     "float",   0.0,   None,  None,    "Pin N.Y"),
    ("slPinNZ",     "float",   1.0,   None,  None,    "Pin N.Z"),
    # v0.5: light type + area lights
    ("slType",      "integer", 0,     0,     4,       "Type"),
    ("slDistance",  "float",   1.0,   0.01,  1000.0,  "Distance (m)"),
    ("slBeam",      "float",   30.0,  1.0,   179.0,   "Beam Angle (°)"),
    ("slGate",      "float",   1.0,   0.0,   1.0,     "Gate (Solo/Mute)"),
    # 0.9: P3 -- eye from which the pin was set (relative pin)
    ("slPinSet",    "boolean", 0,     None,  None,    "Pin Set"),
    ("slPinEX",     "float",   0.0,   None,  None,    "Pin Eye X"),
    ("slPinEY",     "float",   0.0,   None,  None,    "Pin Eye Y"),
    ("slPinEZ",     "float",   0.0,   None,  None,    "Pin Eye Z"),
    # 0.10: lamps on the fixture -- how strongly they shape the surface.
    # 0.43.2: the lamps themselves (all alike) live in the model tag QKL1.
    ("slSpotMix",   "float",   0.0,   0.0,   1.0,     "Lamp Gradient"),
    # 0.14: colour filter for the whole light
    ("slTintR",     "float",   1.0,   0.0,   1.0,     "Gel R"),
    ("slTintG",     "float",   1.0,   0.0,   1.0,     "Gel G"),
    ("slTintB",     "float",   1.0,   0.0,   1.0,     "Gel B"),
    # 0.16: target object -- the light stands still and aims at the target
    ("slTgOn",      "boolean", 0,     None,  None,    "Target Active"),
    ("slLPX",       "float",   0.0,   None,  None,    "Light Position X"),
    ("slLPY",       "float",   0.0,   None,  None,    "Light Position Y"),
    ("slLPZ",       "float",   0.0,   None,  None,    "Light Position Z"),
    # 0.17: effect of a sphere light: 0 light + background, 1 light only
    # (lighting/reflection), 2 background only (background plane)
    ("slVisMode",   "integer", 0,     0,     2,       "Affects"),
    # 0.43.5: placing and aiming separated (Plan 4.9) + honeycomb
    ("slAimYaw",    "float",   0.0,  -180.0, 180.0,   "Aim Offset Yaw (°)"),
    ("slAimPitch",  "float",   0.0,  -90.0,  90.0,    "Aim Offset Pitch (°)"),
    ("slPlaceMode", "integer", 0,     0,     2,       "Placement"),
    ("slGrid",      "boolean", 0,     None,  None,    "Grid"),
    ("slGridAngle", "float",   60.0,  5.0,   179.0,   "Grid Angle (°)"),
    ("slGridSoft",  "float",   0.5,   0.0,   1.0,     "Grid Softness"),
    # 0.43.6: in which looks the light is on (bit k = look id k, -1 = all)
    ("slLooks",     "integer", -1,    None,  None,    "Looks"),
    ("slSeqHold",   "integer", 0,     0,     2,       "Sequence Hold"),   # 0.48.4 glide (kit keys)
]
PLACE_MODES = ("orbit", "target", "free")      # slPlaceMode
VIS_MODES = ("beides", "licht", "hintergrund")
VIS_LABELS = ("Light + Backdrop", "Light only", "Backdrop only")


def vis_mode(rig):
    try:
        return max(0, min(2, int(get_chan_soft(rig, "slVisMode", 0) or 0)))
    except Exception:
        return 0

# Spot gradient: (label, mix, size, soft, x, y) -- quick pick in the popover
SPOT_PRESETS = [
    ("aus",     "Uniform (no gradient)",      0.0, 0.7, 2.0, 0.0, 0.0),
    ("mitte",   "Lamp in Center",             1.0, 0.6, 2.0, 0.0, 0.0),
    ("eng",     "Tight Lamp (hotspot)",       1.0, 0.3, 1.6, 0.0, 0.0),
    ("oben",    "Lamp at Top (fades down)",   1.0, 0.9, 2.2, 0.0, 0.9),
    ("unten",   "Lamp at Bottom (fades up)",  1.0, 0.9, 2.2, 0.0, -0.9),
    ("links",   "Lamp Left",                  1.0, 0.9, 2.2, -0.9, 0.0),
    ("rechts",  "Lamp Right",                 1.0, 0.9, 2.2, 0.9, 0.0),
]
SPOT_CHANS = ("slSpotMix",)                     # 0.43.2: lamps in the tag QKL1
SPOT_TILT_CHANS = ("slTintR", "slTintG", "slTintB")

# Groups (slGroup) -- index = channel value
GROUPS = ("-", "Key", "Fill", "Rim", "Accent")

# ---------------------------------------------------------------------------
# Logging / commands
# ---------------------------------------------------------------------------
_LOG = collections.deque(maxlen=300)   # 0.43.9: last lines for the AI (reasons)
_LOG_N = [0]


def log(msg):
    _LOG_N[0] += 1
    _LOG.append((_LOG_N[0], str(msg)))
    lx.out("[Studio] " + str(msg))


def log_mark():
    return _LOG_N[0]


def log_since(mark):
    """[Studio] lines since log_mark() (at most the last 300)."""
    return [m for n, m in _LOG if n > mark]


def run(cmd):
    log("CMD > " + cmd)
    lx.eval(cmd)

def run_soft(cmd):
    log("CMD > " + cmd)
    try:
        lx.eval(cmd)
        return True
    except Exception as e:
        log("  (non-critical: %s)" % e)
        return False

def fail(msg, title, err):
    """Make errors VISIBLE and report them to the command system as a failure
    (instead of silently landing on the undo stack as 'successful')."""
    alert(title, "%s\n\nDetails in the Event Log ([Studio] lines)." % err)
    # 0.40.6: in paint mode the hint in the image is enough -- a FAILED code
    # opens Modo's own modal "Failed" dialog
    try:
        import studio_octpaint as _OP
        if _OP.is_active():
            return
    except Exception:
        pass
    try:
        lx.object.Message(msg).SetCode(lx.result.FAILED)
    except Exception:
        pass

QUIET = False   # True: no dialogs (test scenes via remote control)


def alert(title, text):
    """Visible message instead of digging in the Event Log."""
    log("%s -- %s" % (title, text))
    if QUIET:
        return
    # 0.37: no modal dialogs in paint mode (they interrupt painting; from the
    # kit timer they can block Modo) -- hint in the render view
    try:
        import studio_octpaint as _OP
        if _OP.is_active():
            _OP.flash(str(text).split("\n\nDetails in the Event Log")[0], 6.0)
            return
    except Exception:
        pass
    try:
        modo.dialogs.alert(title, text)
    except Exception:
        pass

def ask(title, text):
    """0.44.2: yes/no question (Modo dialog). False without a dialog: QUIET or
    in paint mode (there only a hint in the render view, as with alert)."""
    log("%s -- %s" % (title, text))
    if QUIET:
        return False
    try:
        import studio_octpaint as _OP
        if _OP.is_active():
            _OP.flash(str(text).split("\n")[0], 6.0)
            return False
    except Exception:
        pass
    try:
        return modo.dialogs.yesNo(title, text) == "yes"
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Channels
# ---------------------------------------------------------------------------
def has_chan(item, chan):
    try:
        return item.channel(chan) is not None
    except Exception:
        return False

def set_chan_soft(item, chan, value):
    try:
        ch = item.channel(chan)
        if ch is None:
            log("  (channel '%s' missing on %s)" % (chan, item.name))
            return False
        # 0.47.0: keyed channels get a key instead of losing their animation
        # (TD set without a key deletes the envelope, LIVE 5.11.).
        _AW.write(ch, value, chan)
        return True
    except Exception as e:
        log("  (channel '%s' n/a: %s)" % (chan, e))
        return False


def set_pos_soft(item, values):
    """Set position (TD vector) without deleting an animation (0.47.0)."""
    try:
        _AW.write_vec(item.position, tuple(float(v) for v in values))
        return True
    except Exception as e:
        log("  (position of %s n/a: %s)" % (getattr(item, "name", "?"), e))
        return False

# 0.50.0 (review 0.49, A1): freeze values for the duration of a drag. The
# preview in the render view (studio_octpaint._fx_live) reads at every step
# the same channels and tags of the light; while the drag runs, only the
# mouse changes them. Between freeze_begin(token) and freeze_end()
# get_chan_soft, read_tag and find_by_role return the value read first.
# The same token (= the same drag) keeps the cache, a new one clears it.
# Outside (release, commands, ticks) values are always read fresh.
_FREEZE = {"on": False, "token": None, "memo": {}}
_MISSING = object()


def freeze_begin(token):
    if _FREEZE["token"] != token:
        _FREEZE["token"] = token
        _FREEZE["memo"] = {}
    _FREEZE["on"] = True


def freeze_end():
    _FREEZE["on"] = False


def freeze_clear():
    _FREEZE.update(on=False, token=None, memo={})


def frozen(key, read):
    """read() once per drag (key) -- only between freeze_begin and freeze_end."""
    if not _FREEZE["on"]:
        return read()
    memo = _FREEZE["memo"]
    v = memo.get(key, _MISSING)
    if v is _MISSING:
        v = memo[key] = read()
    return v


def _raw_chan(item, chan):
    ch = item.channel(chan)
    return _MISSING if ch is None else ch.get()


def get_chan_soft(item, chan, default=None):
    try:
        if _FREEZE["on"]:
            key = ("c", item.id, chan)
            memo = _FREEZE["memo"]
            if key in memo:
                v = memo[key]
            else:
                try:
                    v = _raw_chan(item, chan)
                except Exception:
                    v = _MISSING
                memo[key] = v
            return default if v is _MISSING else v
        ch = item.channel(chan)
        return default if ch is None else ch.get()
    except Exception:
        return default


# ---------------------------------------------------------------------------
# Links (checked instead of blind)
# ---------------------------------------------------------------------------
def link_sources(item, chan):
    """List (item, channel name) of all sources that feed INTO item:chan."""
    try:
        ch = item.channel(chan)
        if ch is None:
            return []
        return [(c.item, c.name) for c in ch.revLinked]
    except Exception:
        return []

def link_targets(item, chan):
    """List (item, channel name) of all targets that item:chan feeds."""
    try:
        ch = item.channel(chan)
        if ch is None:
            return []
        return [(c.item, c.name) for c in ch.fwdLinked]
    except Exception:
        return []

def link(src, src_chan, dst, dst_chan):
    """channel.link + check. Returns True only if the link
    really exists afterwards. Missing channels are detected BEFOREHAND
    (Modo otherwise misleadingly reports 'Cannot link to the same channel')."""
    if not has_chan(src, src_chan):
        log("  Link skipped: %s has no channel '%s'" % (src.name, src_chan))
        return False
    if not has_chan(dst, dst_chan):
        log("  Link skipped: %s has no channel '%s'" % (dst.name, dst_chan))
        return False
    run_soft('channel.link add {%s:%s} {%s:%s}' % (src.id, src_chan, dst.id, dst_chan))
    ok = any(it.id == src.id and c == src_chan for it, c in link_sources(dst, dst_chan))
    if not ok:
        log("  WARNING: link %s:%s -> %s:%s does not exist after the command."
            % (src.name, src_chan, dst.name, dst_chan))
    return ok

def unlink(src, src_chan, dst, dst_chan):
    for mode in ("remove", "1"):
        if run_soft('channel.link %s {%s:%s} {%s:%s}'
                    % (mode, src.id, src_chan, dst.id, dst_chan)):
            break
    return not any(it.id == src.id for it, _ in link_sources(dst, dst_chan))

# ---------------------------------------------------------------------------
# Items
# ---------------------------------------------------------------------------
def create_via(scene, cmd, itype, name=None):
    try:
        before = set(it.id for it in scene.iterItems(itype))
    except Exception:
        before = set()
    run(cmd)
    try:
        new = [it for it in scene.iterItems(itype) if it.id not in before]
    except Exception:
        new = []
    if not new:
        raise RuntimeError("No new '%s' after: %s" % (itype, cmd))
    if len(new) > 1:
        log("  Note: %d new '%s' after %s -- using the first." % (len(new), itype, cmd))
    it = new[0]
    if name:
        it.name = name
    return it

def read_tag(item, tag):
    if item is None:
        return None
    try:
        if _FREEZE["on"]:                                # 0.50.0: see freeze_begin
            key = ("t", item.id, tag)
            memo = _FREEZE["memo"]
            if key not in memo:
                try:
                    memo[key] = item.readTag(tag)
                except Exception:
                    memo[key] = None
            return memo[key]
        return item.readTag(tag)
    except Exception:
        return None

def set_tag(item, tag, value):
    try:
        item.setTag(tag, str(value))
        return True
    except Exception as e:
        log("  (tag %s n/a: %s)" % (tag, e))
        return False

def clear_tag(item, tag):
    """Remove a tag entirely (0.43.9.2): item.setTag(tag, None) deletes it (LIVE
    2026-11-03). Previously an empty tag stayed on Leonard's items
    (original after unadopt, render item, environment). Readers treat
    '' and missing the same."""
    if item is None:
        return False
    try:
        if not item.hasTag(tag):
            return True
        item.setTag(tag, None)
        return not item.hasTag(tag)
    except Exception:
        return set_tag(item, tag, "")

# Role -> item type: limits the search (basic_Enable/FilterCommand run
# on every UI refresh -- iterating over ALL items would be noticeable
# in large scenes).
ROLE_TYPES = {
    "canvas": "mesh", "rig": "locator",
    "emis": EMIS_TYPE, "diffuse": "cmOctaneDiffusemat",
    "mat": "material.octaneRenderer", "bake": "videoStill",
    "bakeimg": "cmOctaneImage", "envimg": "cmOctaneImage",   # 0.35.14: do not search all items
    "envproj": "cmOctaneSphericalProj", "envxf": "cmOctaneTransformValue",   # 0.44.2.1: environment
    "area": "areaLight", "drv": DRIVER_TYPE, "spotdist": "cmOctaneSpotlightTexture",
    "fold_root": "groupLocator", "fold_lights": "groupLocator", "texgroup": "groupLocator",
    "fold_targets": "groupLocator",
    "lookdrv": LOOK_DRIVER_TYPE, "lookw": "cmOctaneFloattexture", "lookadd": "cmOctaneAddtexture",
    "adoptgate": LOOK_DRIVER_TYPE,                        # 0.43.9: gate on the adopted original
    "oslstudio": "cmOctaneOSLTexture", "osldrv": DRIVER_TYPE,   # 0.47: OSL studio
    "bglookimg": "cmOctaneImage", "bglookw": "cmOctaneFloattexture",   # 0.48: backdrop per look
    "bglookdrv": LOOK_DRIVER_TYPE, "bglookadd": "cmOctaneAddtexture",
    # 0.51.7: translator nodes (studio_octnodes.TRANSLATOR) -- live, every
    # sync searched for them in all 1657 items (72 ms per new light and per change)
    "octxlat": ("cmOctaneFloat", "cmOctaneFloattexture"),
}

# 0.42.1: memo of the S key (studio.soloKey) on the render item
TAG_SOLOKEY = "QKSK"   # JSON {"ids": [...], "prev": {rig-id: [solo, mute]}}


def solo_key_state(scene):
    """Remembered state of the S key or None."""
    try:
        import json
        txt = read_tag(scene.renderItem, TAG_SOLOKEY)
        d = json.loads(txt) if txt else None
        return d if isinstance(d, dict) and d.get("prev") is not None else None
    except Exception:
        return None


def octane_value_ids(scene):
    """0.42.1: ids of the Octane colour nodes (remember before a build)."""
    return set(it.id for it in scene.iterItems("cmOctaneRgbSpectrum"))


def tag_orphans(scene, before):
    """0.42.1: colour nodes created since `before` and unconnected
    (Octane macros create them along), mark them as "orphan" -- they are only
    deleted by studio.removeStudio (not immediately: Octane processes
    new nodes when idle)."""
    n = 0
    for it in scene.iterItems("cmOctaneRgbSpectrum"):
        if it.id in before or read_tag(it, TAG_ROLE):
            continue
        if not link_targets(it, "output"):
            set_tag(it, TAG_ROLE, "orphan")
            n += 1
    return n


def find_by_role(scene, role, first=True):
    """Find items via the role tags -- never via names."""
    if _FREEZE["on"]:                                    # 0.50.0: search once per drag
        key = ("r", role, bool(first))
        memo = _FREEZE["memo"]
        if key not in memo:
            _FREEZE["on"] = False
            try:
                memo[key] = find_by_role(scene, role, first)
            finally:
                _FREEZE["on"] = True
        v = memo[key]
        return list(v) if isinstance(v, list) else v
    hits = []
    try:
        itype = ROLE_TYPES.get(role)
        try:
            if isinstance(itype, tuple):                 # 0.51.7: several types
                pool = [it for t in itype for it in scene.iterItems(t)]
            else:
                pool = scene.iterItems(itype) if itype else scene.items()
        except Exception:
            pool = scene.items()
        for it in pool:
            if read_tag(it, TAG_ROLE) == role:
                if first:
                    return it
                hits.append(it)
    except Exception:
        pass
    return None if first else hits

def all_rigs(scene):
    return find_by_role(scene, "rig", first=False) or []

def next_light_number(scene):
    """Highest existing order number + 1 (not count + 1 -- otherwise
    numbers collide as soon as a light from the middle was deleted).
    Read from the order tag, not from the name."""
    n = 0
    for r in all_rigs(scene):
        try:
            n = max(n, int(read_tag(r, TAG_ORDER) or 0))
        except ValueError:
            pass
    return n + 1

def kugel_rigs(scene):
    def order(r):
        try:
            return int(read_tag(r, TAG_ORDER) or 0)
        except ValueError:
            return 0
    return sorted((r for r in all_rigs(scene) if not is_area_rig(r)), key=order)


def _delete(ids):
    """Delete items selectively (select + item.delete, never removeItems).
    0.43.3 (LIVE): when an Octane material gets selected, Octane deselects
    already selected Octane nodes (cmOctane*) -- those would then
    stay. So the nodes come into the selection last, and whatever
    is still alive afterwards gets deleted individually."""
    ids = list(dict.fromkeys(ids))
    if not ids:
        return
    scene = modo.Scene()

    def alive(i):
        try:
            return scene.item(i)
        except Exception:
            return None
    items = [it for it in (alive(i) for i in ids) if it is not None]
    items.sort(key=lambda it: it.type.startswith("cmOctane"))
    if not items:
        return
    run("select.item {%s} set" % items[0].id)
    for it in items[1:]:
        run_soft("select.item {%s} add" % it.id)
    # 0.44.1.3: '!' -- without Modo's prompt "multiple items selected, delete
    # all?" (self test: from the UI it blocked Modo)
    run("!item.delete")
    for i in ids:
        it = alive(i)
        if it is not None:
            log("delete: %s survived the batch, deleting it alone" % it.name)
            run_soft("select.item {%s} set" % it.id)
            run_soft("!item.delete")


def drop_empty_texgroups(scene):
    """Delete empty "Texture Group" locators that the kit created along with
    a lamp image (role texgroup)."""
    dead = [g.id for g in (find_by_role(scene, "texgroup", first=False) or []) if not list(g.children())]
    if dead:
        _delete(dead)
    return len(dead)


def delete_clips(clips):
    """Delete media clips: select + clip.delete (item.delete does not catch them,
    LIVE 0.10.0; no scene.removeItems, kit rule)."""
    ids = list(dict.fromkeys(c.id for c in clips if c is not None))
    if not ids:
        return
    run("select.item {%s} set" % ids[0])
    for i in ids[1:]:
        run_soft("select.item {%s} add" % i)
    run_soft("clip.delete")


def sync_intensities(scene):
    """'Refresh Studio':
    1. Gate (solo/mute) -> slGate on EVERY rig (area drivers read it live
       via links, the bake reads it directly)
    2. Area without driver (kit not restarted): write values directly
    3. Recompute HDR (sphere lights only)"""
    try:
        organize(scene)                     # 0.18: folders + colours in the Outliner
    except Exception as e:
        log("Organizing failed: %s" % e)
    rigs = all_rigs(scene)
    any_solo = any(get_chan_soft(r, "slSolo", 0) for r in rigs)
    for r in rigs:
        g = AL.gate(bool(get_chan_soft(r, "slSolo", 0)),
                    bool(get_chan_soft(r, "slMute", 0)), any_solo)
        cur = get_chan_soft(r, "slGate", None)      # missing on rigs from v0.4
        if cur is not None and abs(float(cur) - g) > 1e-9:
            set_chan_soft(r, "slGate", g)
    kugel = kugel_rigs(scene)
    try:
        remove_orphans(scene, rigs)
    except Exception as e:
        log("Cleanup: %s" % e)
    n_area = 0
    for r in rigs:
        if is_area_rig(r):
            n_area += 1
            ensure_driver_links(scene, r)       # 0.9: pin inputs + camera
            ensure_target_links(scene, r)       # 0.16: target
            if driver_for(scene, r) is None:
                apply_area(scene, r)
            if rig_type(r) == "spot":
                push_spot(scene, r)
    log("sync: %d HDR light(s), %d area light(s) (solo active: %s)"
        % (len(kugel), n_area, "yes" if any_solo else "no"))
    try:
        import studio_pinwatch
        studio_pinwatch.ensure_running()
    except Exception as e:
        log("Pin watcher n/a: %s" % e)
    # 0.44.3.3: also bake if the studio image last contained HDR lights
    # (live: after deleting the last HDR light it kept glowing on
    # the studio sphere until the next bake)
    if kugel or backdrop(scene)[0] or studio_image_lit(scene):
        try:
            import studio_bakescene
            studio_bakescene.bake_scene(scene)
        except Exception as e:
            log("Auto bake failed: %s" % e)


TAG_BAKELIT = "QKBL"       # 0.44.3.3: on the bake clip: "1" = the studio image contains HDR lights


def studio_image_lit(scene):
    """0.44.3.3: does the last baked studio image still contain HDR lights?
    Without the marker (scene from before 0.44.3.3) yes once, so that a bake sets it."""
    clip = find_by_role(scene, "bake")
    if clip is None:
        return False
    return read_tag(clip, TAG_BAKELIT) != "0"


def remove_orphans(scene, rigs=None):
    """0.35.4: remove drivers and spot distributions that no longer belong
    to any light (leftovers of deleted lights)."""
    rigs = all_rigs(scene) if rigs is None else rigs
    used = set()
    for r in rigs:
        for tag in (TAG_DRV, TAG_DIST):
            v = read_tag(r, tag)
            if v:
                used.add(v)
        used.update(x for x in (read_tag(r, TAG_XLAT) or "").split(",") if x)     # 0.45.1
    dead = []
    for role in ("drv", "spotdist", "octxlat"):
        for it in find_by_role(scene, role, first=False) or []:
            if it.id not in used:
                dead.append(it)
    if dead:
        names = [it.name for it in dead]
        _delete([it.id for it in dead])           # 0.43.2: no removeItems (kit rule)
        log("Removed leftovers of deleted lights: %s" % ", ".join(names))
    try:                                          # 0.49.0: OSL spot parts without a light
        import studio_oslspot as OSS
        n = OSS.remove_orphans(scene, rigs)
        if n:
            log("Removed %d OSL spot part(s) of deleted lights" % n)
    except Exception as e:
        log("OSL spot leftovers: %s" % e)
    P = _panel()
    if P is not None:                             # 0.54.0: OSL fixtures without a light
        try:
            n = P.remove_orphans(scene, rigs)
            if n:
                log("Removed %d OSL panel part(s) of deleted lights" % n)
        except Exception as e:
            log("OSL panel leftovers: %s" % e)
    return len(dead)


# ---------------------------------------------------------------------------
# Create a light rig (v0.4): locator + package "qkLight", fallback user channels
# ---------------------------------------------------------------------------
def has_package(item, name=PACKAGE):
    try:
        return bool(item.internalItem.PackageTest(name))
    except Exception:
        return False


def make_rig(scene, name):
    """New light rig. Prefers the package (types, ranges, defaults in
    one place, clean duplicates); if it is not registered (kit not
    installed / Modo not restarted yet), we create the same
    channels as user channels. Returns (rig, via_package)."""
    look = active_look_id(scene)                 # 0.43.6: new lights go into the active look
    rig = create_via(scene, 'item.create locator', 'locator', name=name)
    set_tag(rig, TAG_ROLE, "rig")
    run('select.item {%s} set' % rig.id)
    if run_soft('item.addPackage %s' % PACKAGE) and has_chan(rig, "slAzimuth"):
        set_chan_soft(rig, "slLooks", 1 << look)
        return rig, True
    log("Package '%s' not registered -> user channels (kit installed? "
        "Modo restarted?)" % PACKAGE)
    for (name_, typ, default, mn, mx, username) in RIG_CHANNELS:
        cmd = 'channel.create %s %s' % (name_, typ)
        if mn is not None:
            cmd += ' useMin:true min:%f' % mn
        if mx is not None:
            cmd += ' useMax:true max:%f' % mx
        cmd += ' default:%f' % float(default)    # a number, never true/false
        cmd += ' username:{%s}' % username
        run_soft(cmd)
    set_chan_soft(rig, "slLooks", 1 << look)
    return rig, False


# ---------------------------------------------------------------------------
# 0.43.6 studio folder with the active look (channel qkLook, package
# qkLightStudio). The look list is in the tag QKS1 (studio_looks).
# ---------------------------------------------------------------------------
def studio_item(scene, create=False):
    """The folder "qkLight Studio" with channel qkLook (created if create)."""
    root = find_by_role(scene, "fold_root")
    if root is None:
        if not create:
            return None
        root = _folder(scene, "root")
    if not has_chan(root, LOOK_CHAN):
        if not create:
            return root
        run_soft("select.item {%s} set" % root.id)
        if not (run_soft("item.addPackage %s" % STUDIO_PACKAGE) and has_chan(root, LOOK_CHAN)):
            log("Package '%s' not registered -> user channel (Modo restarted?)" % STUDIO_PACKAGE)
            for (name_, typ, default, mn, mx, username) in STUDIO_CHANNELS:
                run_soft("channel.create %s %s useMin:true min:%f useMax:true max:%f "
                         "default:%f username:{%s}" % (name_, typ, mn, mx, float(default), username))
    return root


def eval_int(item, chan, default=0):
    """Evaluated integer channel (follows the active pass)."""
    try:
        it = item.internalItem
        idx = it.ChannelLookup(chan)
        scn = lx.object.Scene(it.Context())
        rd = lx.object.ChannelRead(scn.Channels(None, lx.service.Selection().GetTime()))
        return int(rd.Integer(it, idx))
    except Exception:
        try:
            return int(get_chan_soft(item, chan, default) or 0)
        except (TypeError, ValueError):
            return default


def active_look_id(scene):
    st = studio_item(scene)
    if st is None or not has_chan(st, LOOK_CHAN):
        return 0
    return max(0, min(30, eval_int(st, LOOK_CHAN, 0)))


def in_look(rig, look_id):
    try:
        m = int(get_chan_soft(rig, "slLooks", -1))
    except (TypeError, ValueError):
        m = -1
    return m < 0 or bool((m >> int(look_id)) & 1)


def link_driver_look(scene, drv):
    """Driver input look <- studio folder qkLook (0.48.0: with look sequence
    also seqOn and the weights lw0..15)."""
    st = studio_item(scene)
    if st is None or not has_chan(st, LOOK_CHAN) or not has_chan(drv, DRIVER_LOOK):
        return False
    _link_seq_if_used(st, drv)
    src = link_sources(drv, DRIVER_LOOK)
    if any(it.id == st.id and c == LOOK_CHAN for it, c in src):
        return True
    for it, c in src:
        unlink(it, c, drv, DRIVER_LOOK)
    return link(st, LOOK_CHAN, drv, DRIVER_LOOK)


# 0.48.0 look sequence: studio folder qkLookSeq/qkLW<k> -> driver seqOn/lw<k>
SEQ_TAG = "QKSQ"
SEQ_LINKS = (("qkLookSeq", "seqOn"),) + tuple(("qkLW%d" % k, "lw%d" % k) for k in range(16))


def link_seq(st, drv):
    """Missing sequence links on a driver (fixture, HDR, look image).
    Returns the number of new links."""
    n = 0
    for sc, dc in SEQ_LINKS:
        if not (has_chan(st, sc) and has_chan(drv, dc)):
            continue
        if any(it.id == st.id and c == sc for it, c in link_sources(drv, dc)):
            continue
        if link(st, sc, drv, dc):
            n += 1
    return n


def _link_seq_if_used(st, drv):
    try:
        if read_tag(st, SEQ_TAG):
            link_seq(st, drv)
    except Exception as e:
        log("Look sequence link: %s" % e)



# ---------------------------------------------------------------------------
# Area lights (v0.5)
# ---------------------------------------------------------------------------
def rig_type(rig):
    return AL.type_name(get_chan_soft(rig, "slType", 0) or 0)


def is_area_rig(rig):
    return AL.is_area(rig_type(rig))


def _by_tag(scene, rig, tag):
    ident = read_tag(rig, tag)
    if not ident:
        return None
    try:
        return scene.item(ident)
    except Exception:
        return None


def area_light_for(scene, rig):
    return _by_tag(scene, rig, TAG_LIGHT)


def driver_for(scene, rig):
    return _by_tag(scene, rig, TAG_DRV)


def light_material(light):
    try:
        for c in light.children():
            if c.type == "lightMaterial":
                return c
    except Exception:
        pass
    return None


def driver_available(typename=None):
    try:
        lx.service.Scene().ItemTypeLookup(typename or DRIVER_TYPE)
        return True
    except Exception:
        return False


def _xform(item, kind):
    """Get the transform item (translation/rotation), create it if needed."""
    return item.position if kind == "translation" else item.rotation


SPOT_DIST_TYPE = "cmOctaneSpotlightTexture"   # Octane "Spotlight distribution" (NT 158)
TAG_DIST = "SLKS"                             # on the rig root (spot): ident of the distribution
TAG_XLAT = "SLKX"                             # 0.45.1: translators cone/edge ("id,id")
# 0.45.1 (Plan 0.45: spot angles via translator nodes instead of directly): cone and
# edge follow the driver (outputs cone/hard) via cmOctaneFloat -- also per pass
# and without a command on every change. 0.45.2 LIVE (test scene, Octane render 240 px):
# slBeam via item.channel 70 -> 15 (without push_spot, the stored coneAngle stayed 30,
# setting there "Command disabled") -> light patch wide -> narrow. So on.
SPOT_XLAT = True
SPOT_XLAT_PINS = (("cone", "coneAngle"), ("hard", "hardness"))


def spot_dist_for(scene, rig):
    return _by_tag(scene, rig, TAG_DIST)


def _ensure_spot_dist(scene, rig, light):
    """Spot = area light + Octane spotlight distribution on oc_distribution.
    LIVE 2026-10-28: oc_coneWidth/oc_hardness on the area light do NOT work;
    the distribution with orientation 'Surfacenormal' (cone along the
    emission direction -Z) does. Without 'Octane Light' (oc_octaneLight=1)
    Octane ignores all Octane settings of the light."""
    dist = spot_dist_for(scene, rig)
    if dist is None:
        dist = scene.addItem(SPOT_DIST_TYPE)
        dist.name = "%s_Cone" % rig.name
        set_tag(dist, TAG_ROLE, "spotdist")
        set_tag(rig, TAG_DIST, dist.id)
        run("select.item {%s} set" % dist.id)
        run_soft("item.channel orientation Surfacenormal")
    set_chan_soft(light, "oc_octaneLight", 1)
    osl_on = bool(read_tag(rig, "QKON"))               # 0.49.0: OSL spot is plugged in (studio_oslspot)
    if not osl_on and not any(it.id == dist.id for it, _c in link_sources(light, "oc_distribution")):
        link(dist, "output", light, "oc_distribution")
    try:                                               # 0.45.1: cone/edge via translators
        _ensure_spot_xlat(scene, rig, dist)
    except Exception as e:
        log("Spot translators: %s" % e)
    return dist


def spot_xlats(scene, rig):
    """0.45.1: translators (cone, edge) of the spot -- [item or None] per pin."""
    ids = (read_tag(rig, TAG_XLAT) or "").split(",")
    out = []
    for k in range(len(SPOT_XLAT_PINS)):
        ident = ids[k] if k < len(ids) else ""
        it = None
        if ident:
            try:
                it = scene.item(ident)
            except Exception:
                it = None
        out.append(it)
    return out


def spot_driven(scene, rig, dist=None):
    """0.45.1: cone and edge come from the driver via translators."""
    import studio_octnodes as ON
    dist = dist or spot_dist_for(scene, rig)
    if dist is None:
        return False
    xs = spot_xlats(scene, rig)
    return all(ON.driven_by(dist, pin, x) for (_o, pin), x in zip(SPOT_XLAT_PINS, xs))


def _ensure_spot_xlat(scene, rig, dist):
    """0.45.1: driver:cone/hard -> cmOctaneFloat -> distribution:coneAngle/hardness.
    Spots only (the honeycomb takes its cone from slGridAngle, directly)."""
    import studio_octnodes as ON
    drv = driver_for(scene, rig)
    if not SPOT_XLAT or drv is None or rig_type(rig) != "spot":
        return False
    xs = spot_xlats(scene, rig)
    ids = []
    ok = True
    for (out, pin), x in zip(SPOT_XLAT_PINS, xs):
        n = ON.drive(scene, drv, out, dist, pin, "%s_%s" % (rig.name, pin), existing=x.id if x else None)
        ids.append(n.id if n is not None else "")
        ok = ok and n is not None
    set_tag(rig, TAG_XLAT, ",".join(ids))
    return ok


def _drop_spot_xlat(scene, rig, dist):
    import studio_octnodes as ON
    for (_o, pin), x in zip(SPOT_XLAT_PINS, spot_xlats(scene, rig)):
        if x is not None:
            ON.undrive(scene, dist, pin, x)
    set_tag(rig, TAG_XLAT, "")


def _drop_spot_dist(scene, rig, light):
    if read_tag(rig, "QKON"):                          # 0.49.0: dismantle the OSL spot first
        try:
            import studio_oslspot as OSS
            OSS.drop(scene, rig)
        except Exception as e:
            log("OSL spot: %s" % e)
    dist = spot_dist_for(scene, rig)
    if dist is None:
        return
    _drop_spot_xlat(scene, rig, dist)                  # 0.45.1
    unlink(dist, "output", light, "oc_distribution")
    _delete([dist.id])
    set_tag(rig, TAG_DIST, "")


def set_area_shape(scene, rig, typename=None):
    """Shape + spot distribution on the light according to the rig's type."""
    t = typename or rig_type(rig)
    light = area_light_for(scene, rig)
    if light is None or t not in AL.SHAPE:
        return
    set_chan_soft(light, "shape", AL.SHAPE[t])
    P = _panel()
    if P is not None and t != "spot" and P.wanted(rig):
        # 0.54.0: shape, lamps and honeycomb are done by the OSL fixture (it takes
        # oc_distribution); without a template push_scrim falls back to the image
        try:
            if P.sync(scene, rig):
                return
        except Exception as e:
            log("OSL panel %s: %s" % (rig.name, e))
    if P is not None and P.node_for(scene, rig) is not None:
        try:                                            # type change to spot: OSL fixture gone
            P.drop(scene, rig, keep_wish=True)
        except Exception as e:
            log("OSL panel %s: %s" % (rig.name, e))
    if t == "spot" or grid_on(rig):
        _ensure_spot_dist(scene, rig, light)
        push_spot(scene, rig)
    else:
        _drop_spot_dist(scene, rig, light)


def grid_on(rig):
    """0.43.5: honeycomb -- Octane spotlight distribution with a wide cone for
    every fixture (spots have their cone anyway)."""
    return bool(get_chan_soft(rig, "slGrid", 0)) and rig_type(rig) != "spot"


def place_mode(rig):
    try:
        m = int(get_chan_soft(rig, "slPlaceMode", 0) or 0)
    except (TypeError, ValueError):
        m = 0
    if m == 0 and get_chan_soft(rig, "slTgOn", 0):
        m = 1
    return PLACE_MODES[max(0, min(2, m))]


TAG_SPOTFIT = "SLKU"          # on the spot: (cone|hardness) for which the lamp size fits
SPOT_EMIT_MIN = 0.01          # half lamp width at least (m)
SPOT_EMIT_K = 0.25            # half lamp width = this share of the edge width


def spot_lamp_fit(scene, rig):
    """0.35.4: the spot's hardness also determines the lamp size. Every
    point of the emitting surface throws its own (sharp) cone -- if the
    surface is large compared to the edge width, the edge smears (LIVE: 28 cm
    lamp with an 85 cm patch, hardness 0.98 -> edge across the whole patch).
    Brightness stays: Octane computes per area (oc_surfaceBrightness)."""
    light = area_light_for(scene, rig)
    if light is None:
        return False
    beam = float(get_chan_soft(rig, "slBeam", 30.0) or 30.0)
    k = min(max(float(get_chan_soft(rig, "slHardness", 0.6) or 0.0), 0.0), 1.0)
    key = "%.3f|%.4f" % (beam, k)
    if read_tag(rig, TAG_SPOTFIT) == key:
        return False
    size = float(get_chan_soft(rig, "slSize", 6.0) or 6.0)
    h = float(get_chan_soft(light, "height", 0.0) or 0.0)
    t_old = math.tan(math.radians(size) * 0.5)
    if h <= 0.0 or t_old <= 0.0:
        return False
    L = 0.5 * h / t_old                                   # distance lamp -> target
    a = math.radians(beam) * 0.5
    band = L * (math.tan(a) - math.tan(a * k))
    e = min(max(SPOT_EMIT_MIN, SPOT_EMIT_K * band), L * math.tan(math.radians(3.0)))
    new = math.degrees(2.0 * math.atan(e / L))
    if abs(new - size) > 0.02 * size:
        t_new = math.tan(math.radians(new) * 0.5)
        I = float(get_chan_soft(rig, "slIntensity", 32.0) or 0.0)
        set_chan_soft(rig, "slSize", new)
        set_chan_soft(rig, "slIntensity", I * (t_old / t_new) ** 2)
        log("%s: emitter %.1f -> %.2f degrees (sharp edge), intensity compensated" % (rig.name, size, new))
    set_tag(rig, TAG_SPOTFIT, key)
    return True


def push_spot(scene, rig):
    """Write cone + edge directly to the spotlight distribution.
    0.54.0: fixtures with an OSL fixture: the honeycomb is in the shader (push_scrim).
    LIVE 2026-10-28: a channel link from the driver into an Octane item
    (coneAngle) does not arrive in the evaluation -- hence directly, on
    every change of slBeam/slHardness and on 'Refresh Studio'."""
    if rig_type(rig) != "spot":
        P = _panel()
        if P is not None and P.node_for(scene, rig) is not None:
            push_scrim(scene, rig)
            return
    dist = spot_dist_for(scene, rig)
    if dist is None:
        return False
    if rig_type(rig) != "spot":                 # 0.43.5: honeycomb
        set_chan_soft(dist, "coneAngle", min(max(_f(rig, "slGridAngle", 60.0), 5.0), 179.0))
        set_chan_soft(dist, "hardness", 1.0 - min(max(_f(rig, "slGridSoft", 0.5), 0.0), 1.0))
        return True
    if not spot_driven(scene, rig, dist):              # 0.45.1: otherwise it follows the driver
        set_chan_soft(dist, "coneAngle", min(max(float(get_chan_soft(rig, "slBeam", 30.0) or 30.0), 1.0), 179.0))
        set_chan_soft(dist, "hardness", min(max(float(get_chan_soft(rig, "slHardness", 0.6) or 0.0), 0.0), 1.0))
    if read_tag(rig, "QKON"):                          # 0.49.0: OSL spot (fixed values, preset)
        try:
            import studio_oslspot as OSS
            node = OSS.node_for(scene, rig)
            if node is not None:
                OSS.push(scene, rig, node, OSS._linked_names(node))
        except Exception as e:
            log("OSL spot: %s" % e)
    try:
        spot_lamp_fit(scene, rig)
    except Exception as e:
        log("Spot emitter: %s" % e)
    return True


def apply_area(scene, rig):
    """Fallback without a driver: write the values directly once."""
    light = area_light_for(scene, rig)
    if light is None:
        return False
    g = lambda c, d: float(get_chan_soft(rig, c, d) or 0.0)
    eff = effective_values(scene, rig)       # 0.9 pin / 0.16 target included
    look_gate = 1.0 if in_look(rig, active_look_id(scene)) else 0.0      # 0.43.6
    v = AL.area_values(eff["az"], eff["el"], g("slDistance", 1.0),
                       eff["size"], eff["stretch"], eff["rotation"],
                       g("slIntensity", 4.0), g("slKelvin", 5600.0),
                       bool(get_chan_soft(rig, "slUseKelvin", 1)), g("slGate", 1.0) * look_gate,
                       g("slBeam", 30.0), g("slHardness", 0.6))
    import math
    rr = _xform(rig, "rotation")
    lr = _xform(light, "rotation")
    if place_mode(rig) != "free":                 # 0.43.5: Free -- the rig belongs to the gizmo
        set_chan_soft(rr, "rot.X", math.radians(v["rotX"]))
        set_chan_soft(rr, "rot.Y", math.radians(v["rotY"]))
        set_chan_soft(_xform(light, "translation"), "pos.Z", v["posZ"])
    set_chan_soft(lr, "rot.Z", math.radians(v["rotZ"]))
    set_chan_soft(lr, "rot.X", math.radians(_f(rig, "slAimPitch", 0.0)))
    set_chan_soft(lr, "rot.Y", math.radians(-_f(rig, "slAimYaw", 0.0)))
    if eff.get("pivot") is not None:
        for c, val in zip(("pos.X", "pos.Y", "pos.Z"), eff["pivot"]):
            set_chan_soft(_xform(rig, "translation"), c, float(val))
    for c in ("width", "height", "radiance"):
        set_chan_soft(light, c, v[c])
    mat = light_material(light)
    if mat is not None:
        for c, k in (("lightCol.R", "colR"), ("lightCol.G", "colG"), ("lightCol.B", "colB")):
            set_chan_soft(mat, c, v[k])
    dist = spot_dist_for(scene, rig) if rig_type(rig) == "spot" else None
    if dist is not None and not spot_driven(scene, rig, dist):
        set_chan_soft(dist, "coneAngle", v["cone"])
        set_chan_soft(dist, "hardness", v["hard"])
    return True


# Rig channel -> driver input
DRIVER_IN = [
    ("slAzimuth", "az"), ("slElevation", "el"), ("slRotation", "roll"),
    ("slDistance", "dist"), ("slSize", "size"), ("slStretch", "stretch"),
    ("slIntensity", "intensity"), ("slKelvin", "kelvin"),
    ("slUseKelvin", "useKelvin"), ("slGate", "gate"),
    ("slBeam", "beam"), ("slHardness", "hardness"),
    # 0.9: P3
    ("slPinStrength", "pin"), ("slPinSet", "pinSet"),
    ("slPinPX", "pinPX"), ("slPinPY", "pinPY"), ("slPinPZ", "pinPZ"),
    ("slPinNX", "pinNX"), ("slPinNY", "pinNY"), ("slPinNZ", "pinNZ"),
    ("slPinEX", "pinEX"), ("slPinEY", "pinEY"), ("slPinEZ", "pinEZ"),
    ("slTintR", "tintR"), ("slTintG", "tintG"), ("slTintB", "tintB"),
    ("slTgOn", "tgOn"), ("slLPX", "lpX"), ("slLPY", "lpY"), ("slLPZ", "lpZ"),
    # 0.43.5: aim offset
    ("slAimYaw", "aimYaw"), ("slAimPitch", "aimPitch"),
    # 0.43.6: looks (mask on the rig; the active look comes from the studio folder)
    ("slLooks", "looks"),
    # 0.48.4: gliding between looks (keys written by studio_lookseq)
    ("slSeqHold", "seqHold"),
]
DRIVER_LOOK = "look"                                       # <- studio folder qkLook
DRIVER_CAMS = tuple("camMat%d" % i for i in range(8))   # 0.43.5: cameras on the render item
DRIVER_CAMIDX = "camIndex"                                 # <- polyRender.cameraIndex
DRIVER_CAMMASK = "camMask"                                 # bit k: camMat k is linked
DRIVER_TG = "tgMat"          # 0.16: worldMatrix of the target object
DRIVER_PIV = ("pivX", "pivY", "pivZ")   # outputs -> rig position (only rigs with a target)
DRIVER_CAM = "camMat"     # matrix input: worldMatrix of the render camera


def _driver_out(rig, light):
    rr, lr, lp = _xform(rig, "rotation"), _xform(light, "rotation"), _xform(light, "translation")
    out = [("rotX", rr, "rot.X"), ("rotY", rr, "rot.Y"), ("rotZ", lr, "rot.Z"),
           ("lrotX", lr, "rot.X"), ("lrotY", lr, "rot.Y"),         # 0.43.5: aim offset
           ("posZ", lp, "pos.Z"), ("width", light, "width"),
           ("height", light, "height"), ("radiance", light, "radiance"),
           ("render", light, "render")]                        # 0.43.9.1: render only emitting fixtures
    mat = light_material(light)
    if mat is not None:
        out += [("colR", mat, "lightCol.R"), ("colG", mat, "lightCol.G"),
                ("colB", mat, "lightCol.B")]
    return out


def make_area(scene, rig, typename, pivot=(0.0, 0.0, 0.0)):
    """Hang the area light under the rig and (if registered) wire the
    driver. Rig = pivot at the target point, light = child at local +Z."""
    rr = _xform(rig, "rotation")
    set_chan_soft(rr, "order", "zxy")
    rp = _xform(rig, "translation")
    for c, val in zip(("pos.X", "pos.Y", "pos.Z"), pivot):
        set_chan_soft(rp, c, float(val))
    light = create_via(scene, "item.create areaLight", "areaLight",
                       name="%s_Light" % rig.name)
    set_tag(light, TAG_ROLE, "area")
    light.setParent(rig)
    set_chan_soft(_xform(light, "rotation"), "order", "zxy")   # 0.43.5: Ry(-yaw) Rx(pitch) Rz(roll)
    # 0.35.4: general visibility 0 -- the emitting surfaces do not hide each
    # other (otherwise lights cast shadows on each other); lighting and
    # reflection stay (LIVE confirmed by the user). oc_octaneLight=1, otherwise
    # Octane ignores the light's Octane settings.
    for c, val in (("oc_surfaceBrightness", 1), ("oc_castShadows", 1),
                   ("oc_octaneLight", 1), ("oc_general_visibility", 0.0)):
        set_chan_soft(light, c, val)
    if typename == "spot":
        set_chan_soft(light, "oc_analyticLight", 1)     # 0.35.10: spots analytic (user request)
    set_tag(rig, TAG_LIGHT, light.id)
    set_chan_soft(rig, "slType", AL.type_index(typename))
    drv = make_driver(scene, rig, light)
    set_area_shape(scene, rig, typename)
    if drv is None:
        apply_area(scene, rig)
    return light, drv


def make_driver(scene, rig, light):
    """Create and wire the driver (rig -> driver -> area light, camera).
    None if the driver is not registered."""
    if not driver_available():
        log("Driver '%s' not registered (kit installed? Modo "
            "restarted?) -> values are written by command." % DRIVER_TYPE)
        return None
    drv = create_via(scene, "item.create %s" % DRIVER_TYPE, DRIVER_TYPE,
                     name="%s_Driver" % rig.name)
    set_tag(drv, TAG_ROLE, "drv")
    set_tag(rig, TAG_DRV, drv.id)
    bad = [rc for rc, dc in DRIVER_IN if not link(rig, rc, drv, dc)]
    bad += [dc for oc, it, dc in _driver_out(rig, light) if not link(drv, oc, it, dc)]
    cam = render_camera(scene)
    if cam is not None and not link(cam, "worldMatrix", drv, DRIVER_CAM):
        bad.append(DRIVER_CAM)
    try:
        link_driver_cameras(scene, drv)
    except Exception as e:
        bad.append("cameras (%s)" % e)
    try:
        studio_item(scene, create=True)
        if has_chan(drv, DRIVER_LOOK) and not link_driver_look(scene, drv):
            bad.append(DRIVER_LOOK)
    except Exception as e:
        bad.append("look (%s)" % e)
    if bad:
        log("WARNING: driver links missing: %s" % ", ".join(bad))
    return drv


TYPE_UV = "qkLight.lightType"     # light type for "Add Light" and the tools


def current_type():
    try:
        t = str(lx.eval("user.value %s ?" % TYPE_UV)).strip().lower()
        if t in AL.TYPES:
            return t
    except Exception:
        pass
    return "softbox"


def _mesh_hidden(m):
    try:
        v = m.channel("visible").get()
    except Exception:
        return False
    return str(v).lower() in ("off", "alloff", "2", "3")


_PWB = {"key": None, "t": 0.0, "boxes": None}
PWB_CACHE_S = 5.0          # 0.51.7: a new light asked twice at ~90 ms each (pivot, distance to the model)


def product_world_boxes(scene):
    """0.43.5: world boxes of the product meshes -- without kit items (role or
    flag card) and without hidden meshes. 0.43.9.1 (LIVE Quira): also
    mesh instances; visibility evaluated (active pass, allOff of the parents).
    0.51.7: cached for a few seconds (live 272 meshes: 90 ms)."""
    import time as _t
    key = getattr(scene, "name", None)
    if _PWB["key"] == key and _t.time() - _PWB["t"] < PWB_CACHE_S and _PWB["boxes"] is not None:
        return list(_PWB["boxes"])
    out = _product_world_boxes(scene)
    _PWB.update(key=key, t=_t.time(), boxes=list(out))
    return out


def _product_world_boxes(scene):
    from qkLight_lx import visibility as VI
    rd = VI.reader(scene)
    out = []
    for m in VI.mesh_items(scene):
        try:
            if read_tag(m, TAG_ROLE) or read_tag(m, "QKFC") or VI.hidden(scene, m, rd):
                continue
            pts = VI.world_box_points(m)
        except Exception:
            continue
        if not pts:
            continue
        out.append((tuple(min(p[k] for p in pts) for k in range(3)),
                    tuple(max(p[k] for p in pts) for k in range(3))))
    return out


def product_centre(scene, fallback=None):
    """Default pivot of new lights: centre of the product (qkModel.bounds),
    otherwise the canvas centre."""
    from qkModel import bounds as BB
    if fallback is None:
        fallback = canvas_frame(scene)[0]
    try:
        return BB.product_centre(product_world_boxes(scene), fallback=fallback)
    except Exception as e:
        log("Product centre failed: %s" % e)
        return tuple(fallback)


def canvas_frame(scene):
    """(C, R) of the canvas sphere; without a studio the origin and 2 m."""
    canvas = find_by_role(scene, "canvas")
    if canvas is None:
        return (0.0, 0.0, 0.0), 2.0
    try:
        s = canvas.scale.get()
        r = float(s[0]) if hasattr(s, "__len__") else float(s)
    except Exception:
        r = 1.0
    try:
        p = canvas.position.get()
        c = (float(p[0]), float(p[1]), float(p[2]))
    except Exception:
        c = (0.0, 0.0, 0.0)
    return c, r


TAG_BGBACKDROP = "SLKK"   # 0.35.17: on the canvas: own gradient of the backdrop ("" = like canvas)


def backdrop_bg(scene):
    """(preset, gain) for the backdrop (background plane): its own gradient
    or -- empty/'wie' -- the same as the canvas."""
    from qkCore import lobe as _L
    canvas = find_by_role(scene, "canvas")
    name = read_tag(canvas, TAG_BGBACKDROP) or ""
    if not name or name == "wie":
        return backdrop(scene)
    return _L.BACKDROPS.get(name), 1.0


def backdrop(scene):
    """(preset dict or None, gain) of the studio gradient."""
    from qkCore import lobe as _L
    canvas = find_by_role(scene, "canvas")
    name = read_tag(canvas, TAG_BACKDROP) or "aus"
    try:
        gain = float(read_tag(canvas, TAG_BACKGAIN) or 1.0)
    except ValueError:
        gain = 1.0
    return _L.BACKDROPS.get(name), gain


# ---------------------------------------------------------------------------
# P3 (0.9): highlight sticks to the product
# ---------------------------------------------------------------------------
# The rig stores direction D0 (slAzimuth/slElevation), pin point P, normal N
# and the eye E0 from which it was pinned (slPinE*, slPinSet). Effective
# direction for the current render camera: qkCore.placement.pinned_dir.
#   Area:   live in the driver (camera worldMatrix as matrix input) -- also works
#          during playback and in the Octane render of every frame
#   Sphere: in the HDR bake; studio_pinwatch rebakes when the camera
#          moves (current frame only, no animation bake)

def render_camera(scene):
    try:
        cam = scene.renderCamera
        if cam is not None:
            return cam
    except Exception:
        pass
    cams = list(scene.iterItems("camera"))
    return cams[0] if cams else None


def camera_eye(scene, cam=None):
    """World position of the render camera (current time) or None."""
    cam = cam or render_camera(scene)
    if cam is None:
        return None
    try:
        m = lx.object.Matrix(cam.channel("worldMatrix").get()).Get4()
        return (float(m[3][0]), float(m[3][1]), float(m[3][2]))
    except Exception:
        return None


def _f(rig, chan, default):
    try:
        return float(get_chan_soft(rig, chan, default) or 0.0)
    except Exception:
        return default


def pin_data(rig):
    """(strength, P, N, E0 or None)."""
    s = _f(rig, "slPinStrength", 0.0)
    p = tuple(_f(rig, "slPinP" + a, 0.0) for a in "XYZ")
    n = (_f(rig, "slPinNX", 0.0), _f(rig, "slPinNY", 0.0), _f(rig, "slPinNZ", 1.0))
    e0 = tuple(_f(rig, "slPinE" + a, 0.0) for a in "XYZ") \
        if get_chan_soft(rig, "slPinSet", 0) else None
    return s, p, n, e0


def is_pinned(rig):
    s, _p, _n, e0 = pin_data(rig)
    return s > 0.0 and e0 is not None


def effective_az_el(scene, rig, eye=None):
    """Direction as it acts for the current camera (pin included)."""
    az, el = _f(rig, "slAzimuth", 0.0), _f(rig, "slElevation", 30.0)
    if not is_pinned(rig):
        return az, el
    eye = eye or camera_eye(scene)
    if eye is None:
        return az, el
    s, p, n, e0 = pin_data(rig)
    c, r = (None, None) if is_area_rig(rig) else canvas_frame(scene)
    return PL.pinned_az_el_rel(az, el, p, n, e0, eye, s, c, r)


def _write_pin_eye(rig, eye):
    for a, v in zip("XYZ", eye):
        set_chan_soft(rig, "slPinE" + a, float(v))
    set_chan_soft(rig, "slPinSet", 1)


def rebase_pin(scene, rig, eye=None):
    """Commit the effective direction and set the pin eye to the current
    camera -- afterwards the pin effect = identity, editing (light map)
    does not jump. Returns True if something was changed."""
    if not is_pinned(rig):
        return False
    eye = eye or camera_eye(scene)
    if eye is None:
        return False
    az, el = effective_az_el(scene, rig, eye)
    set_chan_soft(rig, "slAzimuth", az)
    set_chan_soft(rig, "slElevation", el)
    _write_pin_eye(rig, eye)
    return True


def rig_pivot(scene, rig):
    """Pin point for lights that were never set by a click:
    area = pivot of the rig (world position), sphere = sphere centre."""
    if not is_area_rig(rig):
        return canvas_frame(scene)[0]
    try:
        m = lx.object.Matrix(rig.channel("worldMatrix").get()).Get4()
        return (float(m[3][0]), float(m[3][1]), float(m[3][2]))
    except Exception:
        return tuple(float(v) for v in rig.position.get())


def set_pin(scene, rig, strength):
    """Pin on/off. On: if pin data are missing, the pivot is pinned (normal such
    that the CURRENT direction is a highlight there). Off: the effective direction
    becomes the fixed direction (no jump)."""
    eye = camera_eye(scene)
    strength = max(0.0, min(1.0, float(strength)))
    if strength <= 0.0:
        rebase_pin(scene, rig, eye)
        set_chan_soft(rig, "slPinStrength", 0.0)
        return
    if eye is None:
        raise RuntimeError("No render camera -- Pin needs a camera.")
    if is_pinned(rig):
        rebase_pin(scene, rig, eye)
    elif not get_chan_soft(rig, "slPinSet", 0):
        az, el = _f(rig, "slAzimuth", 0.0), _f(rig, "slElevation", 30.0)
        p = rig_pivot(scene, rig)
        d = PL.dir_from_az_el(az, el)
        if not is_area_rig(rig):
            c, r = canvas_frame(scene)
            s_pt = PL.sphere_exit(c, d, c, r) or c
            d = vec.norm(vec.sub(s_pt, p), d)
        n = PL.pin_normal_for(p, d, eye)
        for a, v in zip("XYZ", p):
            set_chan_soft(rig, "slPinP" + a, float(v))
        for a, v in zip("XYZ", n):
            set_chan_soft(rig, "slPinN" + a, float(v))
        _write_pin_eye(rig, eye)
    else:
        _write_pin_eye(rig, eye)    # data present, strength was 0: relative from now on
    set_chan_soft(rig, "slPinStrength", strength)


def pin_at(scene, rig, P, N, strength=1.0):
    """0.35.8: pin to a specific product point (P, normal N) with the
    current camera as reference -- the light turns along with camera moves so
    that its highlight stays there (gradient tool)."""
    eye = camera_eye(scene)
    if eye is None:
        return False
    for a, v in zip("XYZ", P):
        set_chan_soft(rig, "slPinP" + a, float(v))
    for a, v in zip("XYZ", vec.norm(N)):
        set_chan_soft(rig, "slPinN" + a, float(v))
    _write_pin_eye(rig, eye)
    set_chan_soft(rig, "slPinStrength", max(0.0, min(1.0, float(strength))))
    return True


def flag_cards_of(scene, rig):
    """Flag cards (meshes with QKFC) of the light rig."""
    import json
    out = []
    for m in scene.iterItems("mesh"):
        raw = read_tag(m, "QKFC")
        if not raw:
            continue
        try:
            if json.loads(raw).get("light") == rig.id:
                out.append(m)
        except Exception:
            continue
    return out


def link_card_look(scene, rig, card):
    """0.43.10: a flag card renders only in the looks of its light (otherwise
    the card of an AI look would also shade the main look; GVE test).
    render of the card <- driver output lookRender (mute/solo do not count)."""
    drv = driver_for(scene, rig)
    if drv is None or not has_chan(drv, "lookRender"):
        return False
    if any(s.id == drv.id and c == "lookRender" for s, c in link_sources(card, "render")):
        return True
    return link(drv, "lookRender", card, "render")


def ensure_driver_links(scene, rig):
    """Add missing driver links (rigs from 0.8 do not know the pin inputs
    yet) and hang the camera input on the current render camera."""
    drv = driver_for(scene, rig)
    if drv is None:
        return False
    for rc, dc in DRIVER_IN:
        if not has_chan(rig, rc) or not has_chan(drv, dc):
            continue
        if not any(it.id == rig.id and c == rc for it, c in link_sources(drv, dc)):
            link(rig, rc, drv, dc)
    light = area_light_for(scene, rig)
    if light is not None:
        # 0.43.9.1: dismantle transitional gates (look driver "lookvis" from the GVE test) on
        # render/visible of the fixture -- the driver does that now
        for ch in ("render", "visible"):
            for it, c in link_sources(light, ch):
                if read_tag(it, TAG_ROLE) == "adoptgate" and read_tag(it, "QKAG") == "lookvis":
                    unlink(it, c, light, ch)
                    _delete([it.id])
                    run_soft("!item.channel %s default item:%s" % (ch, light.id))
        # 0.43.5: add missing outputs (aim offset on lights from 0.43.4),
        # in Free mode without rig rotation and distance
        skip = FREE_OUTS if place_mode(rig) == "free" else ()
        set_driver_outputs(scene, rig, [oc for oc, _i, _d in _driver_out(rig, light)
                                        if oc not in skip], True)
        lr = _xform(light, "rotation")
        if str(get_chan_soft(lr, "order", "zxy")).lower() not in ("zxy", "4"):
            set_chan_soft(lr, "order", "zxy")
        for card in flag_cards_of(scene, rig):           # 0.43.10
            link_card_look(scene, rig, card)
    link_driver_cameras(scene, drv)
    link_driver_look(scene, drv)                 # 0.43.6
    cam = render_camera(scene)
    if cam is None or not has_chan(drv, DRIVER_CAM):
        return False
    src = link_sources(drv, DRIVER_CAM)
    if any(it.id == cam.id and c == "worldMatrix" for it, c in src):
        return True
    for it, c in src:
        unlink(it, c, drv, DRIVER_CAM)
    return link(cam, "worldMatrix", drv, DRIVER_CAM)


def render_cameras(scene):
    """The items hung on the render item (graph shadeLoc) in the order
    of cameraIndex (LIVE 2026-11-03, test scene with passes)."""
    try:
        r = scene.renderItem
        it = lx.object.Item(r)
        g = lx.object.ItemGraph(lx.object.Scene(it.Context()).GraphLookup("shadeLoc"))
        out = []
        for k in range(g.FwdCount(it)):
            try:
                out.append(modo.Item(g.FwdByIndex(it, k)))
            except Exception:
                out.append(None)
        return out
    except Exception:
        return []


def link_driver_cameras(scene, drv):
    """0.43.5: the driver sees all render cameras (camMat0..7) and the
    cameraIndex of the render item -- so a pinned light follows the
    camera switch, also per pass, without a kit command having to run."""
    if not has_chan(drv, DRIVER_CAMIDX):
        return False
    try:
        r = scene.renderItem
    except Exception:
        return False
    if not any(it.id == r.id and c == "cameraIndex" for it, c in link_sources(drv, DRIVER_CAMIDX)):
        link(r, "cameraIndex", drv, DRIVER_CAMIDX)
    cams = render_cameras(scene)
    mask = 0
    for k, ch in enumerate(DRIVER_CAMS):
        want = cams[k] if k < len(cams) else None
        if want is not None and want.type != "camera":
            want = None
        src = link_sources(drv, ch)
        if want is not None and any(it.id == want.id and c == "worldMatrix" for it, c in src):
            mask |= 1 << k
            continue
        for it, c in src:
            unlink(it, c, drv, ch)
        if want is not None and link(want, "worldMatrix", drv, ch):
            mask |= 1 << k
    if int(get_chan_soft(drv, DRIVER_CAMMASK, -1) or 0) != mask:
        set_chan_soft(drv, DRIVER_CAMMASK, mask)
    return True


def rigs_from_selection(scene):
    """Selected studio lights -- also if the area light (child) or
    its driver is selected instead of the rig (0.9.1)."""
    out, seen = [], set()
    for it in scene.selected:
        role = read_tag(it, TAG_ROLE)
        rig = None
        if role == "rig":
            rig = it
        elif role == "area":
            try:
                p = it.parent
                rig = p if p is not None and read_tag(p, TAG_ROLE) == "rig" else None
            except Exception:
                rig = None
        if rig is not None and rig.id not in seen:
            seen.add(rig.id)
            out.append(rig)
    return out


# ---------------------------------------------------------------------------
# Spot on scrim for area lights (0.10)
# ---------------------------------------------------------------------------
# LIVE 2026-10-28: Octane takes the colour texture of a Modo light from the
# Shader Tree: image layer (imageMap, effect "lightColor") under the light
# material, image = clip (videoStill). Octane puts it over the light surface
# (seen from the product: column 0 left, row 0 top -- so mirrored in the reflection) and multiplies by
# radiance. Neither oc_distribution (acts by direction) nor
# oc_emitterMaterial (takes no material node directly) work for this.
# The texture replaces lightCol -> Kelvin is computed into the image.
# Facts about the Shader Tree route from YT Bridge 2 (facts only, no code).
TAG_SCRIM = "SLKT"        # on the rig root: ident of the image layer
TAG_SCRIMCLIP = "SLKC"    # on the rig root: ident of the clip
SCRIM_RES = 256
_SUBITEM_TYPES = ("textureLayer;render;environment;light;camera;scene;"
                  "replicator;bake;mediaClip;txtrLocator")


def scrim_layer(scene, rig):
    return _by_tag(scene, rig, TAG_SCRIM)


def scrim_clip(scene, rig):
    return _by_tag(scene, rig, TAG_SCRIMCLIP)


_LAST_SEL = []


def reload_clip(scene, clip, keep=()):
    """clip.reload needs the clip selected -> restore the selection afterwards (0.13:
    otherwise the scrim editor lost the selection on release).
    0.44.4.16 (Leonard: "after scrolling over a lamp it immediately loses
    the selection"; LIVE: in the refire block of the Light Studio gestures the
    selection was already empty at the second step -- restoring it in the first step
    was undone as well -- and stayed empty afterwards): the last real
    selection is remembered; if the selection is empty and the remembered one contained a light
    from keep, the remembered one comes back."""
    global _LAST_SEL
    sel = [it.id for it in scene.selected if it.id != clip.id]
    if sel:
        _LAST_SEL = list(sel)
    elif keep and any(k in _LAST_SEL for k in keep):
        sel = [i for i in _LAST_SEL if _exists(scene, i)]
    run_soft("select.item {%s} set" % clip.id)
    run_soft("clip.reload")
    run_soft("!select.drop item")
    for i in sel:
        run_soft("!select.item {%s} add" % i)


def _exists(scene, ident):
    try:
        scene.item(ident)
        return True
    except Exception:
        return False


def _scrim_path(scene, rig, prev):
    import re as _re
    import studio_bakescene
    folder, stem = studio_bakescene._scene_key(scene)
    os.makedirs(folder, exist_ok=True)
    slot = "B" if str(prev or "").endswith("_A.hdr") else "A"   # Octane caches by name
    name = _re.sub(r"[^A-Za-z0-9_-]+", "_", rig.name)
    return os.path.join(folder, "%s_%s_scrim_%s.hdr" % (stem, name, slot))


def _scrim_projection(layer):
    """0.35.10: put the gradient exactly once onto the light surface -- UV
    projection, clamp instead of repeat. (LIVE: Modo created 'cubic' +
    'repeat'; with Octane Light on, Octane tiled the gradient per metre
    across the surface.) Also repairs existing lights."""
    try:
        locs = layer.itemGraph("shadeLoc").forward()
    except Exception:
        return False
    if not locs:
        return False
    loc = locs[0]
    changed = False
    for ch, val in (("projType", "uv"), ("tileU", "edge"), ("tileV", "edge")):
        if str(get_chan_soft(loc, ch, "")) != val:
            changed = set_chan_soft(loc, ch, val) or changed
    return changed


def _panel():
    """0.54.0: studio_oslpanel (fixtures as OSL), if loaded."""
    import sys as _sys
    return _sys.modules.get("studio_oslpanel")


def push_scrim(scene, rig):
    """Write the spot gradient of an area light as a light colour texture or
    switch it off. Returns True if a texture is active.
    0.54.0: the default is the OSL fixture (studio_oslpanel) -- then no image."""
    from qkCore import lobe as _L
    import numpy as _np
    light = area_light_for(scene, rig)
    if light is None:
        return False
    P = _panel()
    if P is not None:
        try:
            if P.sync(scene, rig):
                return True
        except Exception as e:
            log("OSL panel %s: %s -- lamp image instead" % (rig.name, e))
    layer = scrim_layer(scene, rig)
    if not card_active(rig):                         # 0.40.1: flags bake even without lamps
        if layer is not None:
            set_chan_soft(layer, "enable", 0)
        return False
    params = spot_params_of(scene, rig)     # 0.14 several coloured spots
    # Octane puts the texture onto the surface as seen from the product (LIVE:
    # column 0 appeared on the right in the reflection) -> mirror columns so that
    # "right" applies as in the light map / in the reflection of a front light
    g = _L.card_rgb(params, SCRIM_RES)[:, ::-1, :]
    rgb = AL.PH.kelvin_rgb_wb(_f(rig, "slKelvin", 5600.0)) \
        if get_chan_soft(rig, "slUseKelvin", 1) else (1.0, 1.0, 1.0)
    rgb = _np.asarray(rgb, dtype=_np.float32) * _np.asarray(tint_of(rig), dtype=_np.float32)
    img = (g * rgb[None, None, :]).astype(_np.float32)
    clip = scrim_clip(scene, rig)
    path = _scrim_path(scene, rig, get_chan_soft(clip, "filename", "") if clip else "")
    _L.write_hdr(path, img)
    if layer is not None and clip is not None:
        set_chan_soft(layer, "enable", 1)
        _scrim_projection(layer)
        if set_chan_soft(clip, "filename", path):
            reload_clip(scene, clip, keep=(rig.id,))
        return True
    mat = light_material(light)
    if mat is None:
        log("Scrim: %s has no light material" % light.name)
        return False
    sel = [it.id for it in scene.selected]
    try:
        clips0 = set(it.id for it in scene.iterItems("videoStill"))
        maps0 = set(it.id for it in scene.iterItems("imageMap"))
        grps0 = set(it.id for it in scene.iterItems("groupLocator"))
        run("select.subItem %s set %s" % (mat.id, _SUBITEM_TYPES))
        # '!': clip.addStill makes the clip current, shader.create imageMap
        # then takes it without the clip selection dialog
        run('!clip.addStill "%s"' % path)
        run("!shader.create imageMap")
        clip = next((it for it in scene.iterItems("videoStill") if it.id not in clips0), None)
        layer = next((it for it in scene.iterItems("imageMap") if it.id not in maps0), None)
        if layer is None:
            raise RuntimeError("Image layer was not created")
        # 0.43.5 (LIVE): for the texture locator of the image layer Modo creates a
        # "Texture Group" that stays behind empty when the layer is deleted
        # -> mark it; drop_empty_texgroups cleans it up.
        for it in scene.iterItems("groupLocator"):
            if it.id not in grps0 and not read_tag(it, TAG_ROLE):
                set_tag(it, TAG_ROLE, "texgroup")
        set_chan_soft(layer, "effect", "lightColor")
        _scrim_projection(layer)
        layer.name = "%s_Gradient" % rig.name
        set_tag(rig, TAG_SCRIM, layer.id)
        set_tag(layer, TAG_ROLE, "scrim")
        if clip is not None:
            clip.name = "%s_GradientClip" % rig.name
            set_tag(rig, TAG_SCRIMCLIP, clip.id)
            set_tag(clip, TAG_ROLE, "scrimclip")
    finally:
        run_soft("!select.drop item")
        for i in sel:
            run_soft("!select.item {%s} add" % i)
    # 0.34.1: Octane only picks up a freshly created layer on the next
    # file change (LIVE: the gradient only appeared after a click in the scrim
    # editor) -> write once more right away (A/B name alternates)
    try:
        push_scrim(scene, rig)
    except Exception as e:
        log("Scrim (2nd pass): %s" % e)
    return True


# ---------------------------------------------------------------------------
# Effective values (pin, target)
# ---------------------------------------------------------------------------
def user_values(rig):
    lamps = lamp_dicts(rig)
    first = lamps[0] if lamps else LAMP_DEFAULT
    return {"az": _f(rig, "slAzimuth", 0.0), "el": _f(rig, "slElevation", 30.0),
            "size": _f(rig, "slSize", 20.0), "stretch": _f(rig, "slStretch", 1.0),
            "rotation": _f(rig, "slRotation", 0.0),
            "spot_x": float(first.get("x", 0.0)), "spot_y": float(first.get("y", 0.0)),
            "spot_size": float(first.get("size", 0.7))}


def effective_values(scene, rig, eye=None):
    """Effective light values (pin or target included)."""
    user = user_values(rig)
    aim = target_aim(scene, rig)              # 0.16: target
    if aim is not None:
        user["az"], user["el"], user["dist"], user["pivot"] = aim
        return user
    if is_area_rig(rig) and place_mode(rig) == "free":
        # 0.44.3.4: Free -- placement from the fixture itself (the rig stands there, not
        # at the reference point); reference point slDistance in front of it. Before, the
        # render view computed the card from the rig 1 m further -> no effect, no ring.
        light = area_light_for(scene, rig)
        if light is not None:
            pos, _x, _y, z = world_frame(light)
            n = math.sqrt(sum(c * c for c in z)) or 1.0
            z = tuple(c / n for c in z)
            dist = max(0.01, _f(rig, "slDistance", 1.0))
            user["az"], user["el"] = PL.az_el_from_dir(z)
            user["dist"] = dist
            user["pivot"] = tuple(p_ - dist * c for p_, c in zip(pos, z))
            return user
    user["az"], user["el"] = effective_az_el(scene, rig, eye)
    return user


# ---------------------------------------------------------------------------
# Lamps on the fixture (0.14, 0.43.2: all alike, in the model tag QKL1)
# ---------------------------------------------------------------------------
# Every lamp is an entry {"x","y","size","soft","tilt","dir","gain",
# "col":[r,g,b]} (0.42 form, as qkCore.lobe computes); stored as
# qkModel.Lamp in the tag QKL1 (light.lamps). Lamp 1 no longer has a special
# role. slSpotMix (channel) says how strongly the lamps shape the surface;
# no lamps = uniform surface.
TAG_MODEL = "QKL1"
TAG_SPOTS = "SLKZ"         # read only: lamps 2-6 of rigs from 0.42
# Colour filters (gels) for the whole light: (name, label, R, G, B), linear
GELS = [
    ("aus", "No Gel", 1.0, 1.0, 1.0),
    ("cto_halb", "1/2 CTO (warmer)", 1.0, 0.86, 0.70),
    ("cto", "Full CTO", 1.0, 0.72, 0.45),
    ("ctb_halb", "1/2 CTB (cooler)", 0.80, 0.88, 1.0),
    ("ctb", "Full CTB", 0.62, 0.77, 1.0),
    ("amber", "Amber", 1.0, 0.60, 0.15),
    ("rot", "Red", 1.0, 0.12, 0.08),
    ("magenta", "Magenta", 1.0, 0.25, 0.85),
    ("blau", "Blue", 0.15, 0.30, 1.0),
    ("cyan", "Cyan", 0.20, 0.90, 1.0),
    ("gruen", "Green", 0.30, 1.0, 0.35),
]
MAX_SPOTS = 6
LAMP_LEGACY_CHANS = ("slSpotMix", "slSpotX", "slSpotY", "slSpotSize", "slSpotSoft", "slSpotTilt",
                     "slSpotTiltDir", "slSpotGain", "slSpotColR", "slSpotColG", "slSpotColB")


def _lamp_inputs(rig):
    chans = {}
    for c in LAMP_LEGACY_CHANS:
        v = get_chan_soft(rig, c, None)
        if v is not None:
            chans[c] = v
    tags = {t: read_tag(rig, t) for t in (TAG_MODEL, TAG_SPOTS)}
    return chans, dict((k, v) for k, v in tags.items() if v)


def lamp_dicts(rig):
    """All lamps of a light in the 0.42 form (index 0 = first lamp)."""
    from qkModel import rig42 as R42
    chans, tags = _lamp_inputs(rig)
    lamps, _mix = R42.lamps_from(chans, tags)
    return [R42.lamp_to_0_42(l) for l in lamps][:MAX_SPOTS]


def model_part(rig):
    """The `light` object of the model tag QKL1 (dict, empty without a tag)."""
    from qkModel import rig42 as R42
    return R42.model_part({TAG_MODEL: read_tag(rig, TAG_MODEL) or ""}) or {}


def model_put(rig, key, value):
    """Write one part of the model tag; the others stay."""
    from qkModel import rig42 as R42
    part = model_part(rig)
    part[key] = value
    set_tag(rig, TAG_MODEL, R42.model_tag_text(part))


def set_lamp_dicts(rig, lamps):
    """Write lamps (model tag QKL1; other parts of the tag stay)."""
    from qkModel import rig42 as R42
    model_put(rig, "lamps", [R42.lamp_from_0_42(d).to_dict() for d in list(lamps)[:MAX_SPOTS]])


def has_lamps(rig):
    return bool(lamp_dicts(rig))


def card_active(rig):
    """True if the fixture needs a lamp image (lamps with
    gradient > 0 or flags)."""
    return (has_lamps(rig) and _f(rig, "slSpotMix", 0.0) > 0.0) or bool(extra_flags(rig))


TAG_FLAGS = "QKFL"     # 0.40.1: flags on the fixture; since 0.43.2 read only (old rigs)
TAG_SCRIMPLANE = "QKSP"   # scrim plane; since 0.43.2 read only (old rigs)
MAX_FLAGS = 6
FLAG_EPS_MIX = 1e-6    # flags without lamps: bake the card anyway (gradient practically uniform)


def extra_flags(rig):
    """Flags on the fixture (0.43.2: in the model tag; rigs from 0.42: QKFL)."""
    import json
    part = model_part(rig)
    if "flags" in part:
        return [dict(d) for d in (part.get("flags") or []) if isinstance(d, dict)][:MAX_FLAGS]
    raw = read_tag(rig, TAG_FLAGS)
    if not raw:
        return []
    try:
        return [dict(d) for d in json.loads(raw) if isinstance(d, dict)][:MAX_FLAGS]
    except Exception:
        return []


def set_extra_flags(rig, flags):
    from qkModel.light import Flag
    model_put(rig, "flags", [Flag.from_dict(dict(d)).to_dict() for d in list(flags)[:MAX_FLAGS]])


def scrim_plane_data(rig):
    """Remembered scrim plane (dict c, n, e1 [, o, rect, card]) or None
    (0.43.2: in the model tag; rigs from 0.42: QKSP)."""
    import json
    part = model_part(rig)
    if "scrim" in part:
        d = part.get("scrim")
        return dict(d) if isinstance(d, dict) else None
    raw = read_tag(rig, TAG_SCRIMPLANE)
    if not raw:
        return None
    try:
        d = json.loads(raw)
        return d if isinstance(d, dict) else None
    except Exception:
        return None


def set_scrim_plane_data(rig, d):
    from qkModel.light import ScrimPlane
    model_put(rig, "scrim", None if d is None else ScrimPlane.from_dict(dict(d)).to_dict())


def has_scrim_plane(rig):
    return scrim_plane_data(rig) is not None


TAG_HDR_SHAPE = "QKHS"                      # 0.46.2: round | rect | octa
HDR_SHAPES = (("round", "Round"), ("rect", "Rectangle"), ("octa", "Octagon"))


def hdr_shape_of(rig):
    v = read_tag(rig, TAG_HDR_SHAPE) or "round"
    return v if v in dict(HDR_SHAPES) else "round"


def tint_of(rig):
    return (_f(rig, "slTintR", 1.0), _f(rig, "slTintG", 1.0), _f(rig, "slTintB", 1.0))


def spot_params_of(scene, rig, eff=None):
    """Everything qkCore.lobe needs for the gradient (spot 1 effective)."""
    return _spot_params(scene, rig, eff or effective_values(scene, rig))


def _spot_params(scene, rig, eff):
    flags = extra_flags(rig)
    lamps = lamp_dicts(rig)
    mix = _f(rig, "slSpotMix", 0.0) if lamps else 0.0
    if flags and mix <= 0.0:
        mix = FLAG_EPS_MIX                  # 0.40.1: flags need the baked card
    first = lamps[0] if lamps else {}
    g = float(first.get("gain", 1.0))
    col = list(first.get("col", [1.0, 1.0, 1.0]))
    return dict(spot_mix=mix, flags=flags,
                spot_x=eff["spot_x"], spot_y=eff["spot_y"], spot_size=eff["spot_size"],
                spot_soft=float(first.get("soft", 2.0)),
                spot_tilt=float(first.get("tilt", 0.0)),
                spot_tilt_dir=float(first.get("dir", 90.0)),
                spot_shape=float(first.get("shape", 0.0) or 0.0),       # 0.44.2
                spot_col=(col[0] * g, col[1] * g, col[2] * g),
                spots=lamps[1:])


SPOT_KEYS = ("x", "y", "size", "soft", "tilt", "dir", "gain", "r", "g", "b", "shape")
SPOT_LIMITS = {"x": (-1.5, 1.5), "y": (-1.5, 1.5), "size": (0.05, 3.0), "soft": (1.1, 4.0),
               "tilt": (0.0, 80.0), "gain": (0.0, 4.0), "r": (0.0, 1.0), "g": (0.0, 1.0),
               "b": (0.0, 1.0), "shape": (0.0, 2.0)}     # 0.44.4.7: 2 = symmetric linear
LAMP_DEFAULT = {"x": 0.0, "y": 0.0, "size": 0.7, "soft": 2.0, "tilt": 0.0, "dir": 90.0,
                "gain": 1.0, "col": [1.0, 1.0, 1.0], "shape": 0.0}


def _clampk(k, v):
    if k == "dir":
        return ((float(v) + 180.0) % 360.0) - 180.0
    lo, hi = SPOT_LIMITS[k]
    return max(lo, min(hi, float(v)))


def _apply_lamp_values(sp, values):
    col = list(sp.get("col", [1.0, 1.0, 1.0]))
    for k, v in values.items():
        if k in ("r", "g", "b"):
            col["rgb".index(k)] = _clampk(k, v)
        else:
            sp[k] = _clampk(k, v)
    sp["col"] = col
    return sp


def spot_edit(scene, rig, index, values):
    """Set the values of a lamp (all lamps alike, index from 0). Index 0
    without lamps creates the first one (spot_first)."""
    lamps = lamp_dicts(rig)
    if index == 0 and not lamps:
        return spot_first(scene, rig, values) == 0
    if not 0 <= index < len(lamps):
        raise IndexError("Lamp %d does not exist" % (index + 1))
    _apply_lamp_values(lamps[index], values)
    set_lamp_dicts(rig, lamps)
    return True


def spot_first(scene, rig, values):
    """Set the first lamp; if there is none yet, it is created and the
    gradient switched on (dragging the lamp core of a fixture without lamps)."""
    lamps = lamp_dicts(rig)
    if not lamps:
        lamps = [dict(LAMP_DEFAULT, col=[1.0, 1.0, 1.0])]
        if _f(rig, "slSpotMix", 0.0) <= 0.0:
            set_chan_soft(rig, "slSpotMix", 1.0)
    _apply_lamp_values(lamps[0], values)
    set_lamp_dicts(rig, lamps)
    return 0


def spot_add(rig, x=0.0, y=0.0):
    """Append a lamp; returns its index. Size/softness like the
    first lamp."""
    lamps = lamp_dicts(rig)
    if len(lamps) >= MAX_SPOTS:
        raise RuntimeError("At most %d lamps per light." % MAX_SPOTS)
    ref = lamps[0] if lamps else LAMP_DEFAULT
    lamps.append({"x": _clampk("x", x), "y": _clampk("y", y),
                  "size": float(ref.get("size", 0.7)), "soft": float(ref.get("soft", 2.0)),
                  "tilt": 0.0, "dir": 90.0, "gain": 1.0, "col": [1.0, 1.0, 1.0], "shape": 0.0})
    set_lamp_dicts(rig, lamps)
    if _f(rig, "slSpotMix", 0.0) <= 0.0:
        set_chan_soft(rig, "slSpotMix", 1.0)
    return len(lamps) - 1


def lamp_preset_of(rig):
    """Name of the SPOT_PRESETS entry the lamps correspond to ("" = none)."""
    lamps = lamp_dicts(rig)
    mix = _f(rig, "slSpotMix", 0.0)
    if not lamps or mix <= 0.0:
        return "aus"
    if len(lamps) != 1:
        return ""
    sp = lamps[0]
    cur = (mix, sp.get("size", 0.7), sp.get("soft", 2.0), sp.get("x", 0.0), sp.get("y", 0.0))
    for p in SPOT_PRESETS[1:]:
        if all(abs(float(a) - float(b)) < 1e-4 for a, b in zip(cur, p[2:])):
            return p[0]
    return ""


def apply_lamp_preset(rig, preset):
    """Quick pick: "aus" = no lamps, otherwise exactly one lamp."""
    _n, _label, mix, size, soft, x, y = preset
    if mix <= 0.0:
        set_lamp_dicts(rig, [])
        set_chan_soft(rig, "slSpotMix", 0.0)
        return
    set_lamp_dicts(rig, [dict(LAMP_DEFAULT, x=x, y=y, size=size, soft=soft, col=[1.0, 1.0, 1.0])])
    set_chan_soft(rig, "slSpotMix", mix)


def spot_remove(rig, index):
    """Remove a lamp (any, including the first). Without lamps the surface
    is uniform."""
    lamps = lamp_dicts(rig)
    if 0 <= index < len(lamps):
        del lamps[index]
        set_lamp_dicts(rig, lamps)


# ---------------------------------------------------------------------------
# Studio as its own "light" (0.15): gradient + level, background level
# ---------------------------------------------------------------------------
TAG_BGGAIN = "SLKI"      # on the canvas: brightness of the visible background


def bg_gain(scene):
    canvas = find_by_role(scene, "canvas")
    try:
        return float(read_tag(canvas, TAG_BGGAIN) or 1.0)
    except ValueError:
        return 1.0


def set_bg_gain(scene, gain):
    """Only what the camera sees as background (plane): level of the
    image node -- no rebake, takes effect at once."""
    gain = max(0.0, float(gain))
    canvas = find_by_role(scene, "canvas")
    if canvas is not None:
        set_tag(canvas, TAG_BGGAIN, gain)
    img = find_by_role(scene, "bgimg")
    if img is not None:
        set_chan_soft(img, "power", gain)
    try:                                       # 0.48.0: backdrop per look
        import studio_bglib
        studio_bglib.set_look_gain(scene, gain)
    except Exception as e:
        log("Backdrop look gain: %s" % e)
    return gain


def studio_state(scene):
    canvas = find_by_role(scene, "canvas")
    name = read_tag(canvas, TAG_BACKDROP) or "aus"
    try:
        gain = float(read_tag(canvas, TAG_BACKGAIN) or 1.0)
    except ValueError:
        gain = 1.0
    try:
        import studio_bglib
        mode = studio_bglib.mode(scene)
    except Exception:
        mode = "aus"
    return {"exists": canvas is not None, "preset": name, "gain": gain,
            "bg_gain": bg_gain(scene), "bg_mode": mode,
            "bg_preset": read_tag(canvas, TAG_BGBACKDROP) or "wie"}


# ---------------------------------------------------------------------------
# Target object (target), 0.16
# ---------------------------------------------------------------------------
# Locator "<light>_Target". If the target is active, the light stands at slLP* (world)
# and aims at the target: the driver computes direction + distance live, the
# rig's pivot follows the target. Moving the target turns the
# light along; light map / distance move the light around the target.
TAG_TARGET = "SLKQ"


def target_of(scene, rig):
    return _by_tag(scene, rig, TAG_TARGET)


def target_on(rig):
    return bool(get_chan_soft(rig, "slTgOn", 0))


def _world_pos(item):
    m = lx.object.Matrix(item.channel("worldMatrix").get()).Get4()
    return tuple(float(v) for v in m[3][:3])


def target_aim(scene, rig):
    """(az, el, dist, T) from light position and target -- or None."""
    if not target_on(rig):
        return None
    t = target_of(scene, rig)
    if t is None:
        return None
    T = _world_pos(t)
    L = (_f(rig, "slLPX", 0.0), _f(rig, "slLPY", 0.0), _f(rig, "slLPZ", 0.0))
    az, el, dist = PL.aim_from_target(L, T)
    return az, el, dist, T


def _link_pivot(scene, rig):
    drv = driver_for(scene, rig)
    if drv is None:
        return
    rp = _xform(rig, "translation")
    for out, ch in zip(DRIVER_PIV, ("pos.X", "pos.Y", "pos.Z")):
        if has_chan(drv, out) and not any(it.id == drv.id for it, _c in link_sources(rp, ch)):
            link(drv, out, rp, ch)


def _unlink_pivot(scene, rig):
    drv = driver_for(scene, rig)
    if drv is None:
        return
    rp = _xform(rig, "translation")
    for out, ch in zip(DRIVER_PIV, ("pos.X", "pos.Y", "pos.Z")):
        if any(it.id == drv.id for it, _c in link_sources(rp, ch)):
            unlink(drv, out, rp, ch)


def ensure_target_links(scene, rig):
    if not target_on(rig) or not is_area_rig(rig):
        return False
    drv, t = driver_for(scene, rig), target_of(scene, rig)
    if drv is None or t is None or not has_chan(drv, DRIVER_TG):
        return False
    src = link_sources(drv, DRIVER_TG)
    if not any(it.id == t.id for it, _c in src):
        for it, c in src:
            unlink(it, c, drv, DRIVER_TG)
        link(t, "worldMatrix", drv, DRIVER_TG)
    _link_pivot(scene, rig)
    return True


# ---------------------------------------------------------------------------
# 0.43.5 Free: the rig carries position and orientation (Modo gizmo), the
# driver only does shape, intensity, colour, card rotation and the
# aim offset. The light sits on the rig (pos.Z 0).
# ---------------------------------------------------------------------------
FREE_OUTS = ("rotX", "rotY", "posZ")


def world_frame(item):
    """(pos, x, y, z) from the world matrix (rows; p_world = p_local * M)."""
    m = lx.object.Matrix(item.channel("worldMatrix").get()).Get4()
    return tuple(tuple(float(v) for v in m[i][:3]) for i in (3, 0, 1, 2))


def set_driver_outputs(scene, rig, names, on):
    """Link (on) or release the driver outputs `names`."""
    drv, light = driver_for(scene, rig), area_light_for(scene, rig)
    if drv is None or light is None:
        return False
    for oc, it, dc in _driver_out(rig, light):
        if oc not in names:
            continue
        linked = any(s.id == drv.id and c == oc for s, c in link_sources(it, dc))
        if on and not linked:
            link(drv, oc, it, dc)
        elif not on and linked:
            unlink(drv, oc, it, dc)
    return True


def set_rig_frame(rig, pos, rot):
    """Rig position (world = local, the folders lie at the origin) and
    rotation rot = (rx, ry, rz) in degrees, order ZXY."""
    import math
    rp, rr = _xform(rig, "translation"), _xform(rig, "rotation")
    for c, v in zip(("pos.X", "pos.Y", "pos.Z"), pos):
        set_chan_soft(rp, c, float(v))
    set_chan_soft(rr, "order", "zxy")
    for c, v in zip(("rot.X", "rot.Y", "rot.Z"), rot):
        set_chan_soft(rr, c, math.radians(float(v)))


def ensure_free_links(scene, rig):
    """Free: no driver on rig rot.X/rot.Y, light pos.Z and rig position."""
    if place_mode(rig) != "free" or not is_area_rig(rig):
        return False
    set_driver_outputs(scene, rig, FREE_OUTS, False)
    _unlink_pivot(scene, rig)
    light = area_light_for(scene, rig)
    if light is not None:
        set_chan_soft(_xform(light, "translation"), "pos.Z", 0.0)
    return True


def set_light_pos(rig, L):
    for a, v in zip("XYZ", L):
        set_chan_soft(rig, "slLP" + a, float(v))


def enable_target(scene, rig, at=None):
    """Create a target object at the current pivot; the light stays where it is.
    at = (target point, light position) sets both directly (0.43.5, from Free:
    the world matrix would still be the old one in the same call)."""
    if not is_area_rig(rig):
        raise RuntimeError("Only area lights can have a target.")
    if target_on(rig) and target_of(scene, rig) is not None:
        return target_of(scene, rig)
    if at is None:
        eff = effective_values(scene, rig)
        pivot = _world_pos(rig)
        L = PL.light_from_aim(pivot, eff["az"], eff["el"], _f(rig, "slDistance", 1.0))
    else:
        pivot, L = tuple(at[0]), tuple(at[1])
    t = target_of(scene, rig)
    if t is None:
        t = create_via(scene, "item.create locator", "locator", name="%s_Target" % rig.name)
        set_tag(t, TAG_ROLE, "target")
        set_tag(rig, TAG_TARGET, t.id)
        for ch, v in (("size", 0.08), ("drawShape", "custom"), ("isStyle", "replace"),
                      ("isShape", "circle"), ("isRadius", 0.06)):
            set_chan_soft(t, ch, v)
    set_pos_soft(t, pivot)
    set_light_pos(rig, L)
    set_chan_soft(rig, "slTgOn", 1)
    set_chan_soft(rig, "slPlaceMode", 1)
    set_chan_soft(rig, "slPinStrength", 0.0)
    ensure_target_links(scene, rig)
    return t


def disable_target(scene, rig, delete=True):
    """Release the target: take over direction/distance/pivot as currently effective."""
    aim = target_aim(scene, rig)
    if aim is not None:
        az, el, dist, T = aim
        set_chan_soft(rig, "slAzimuth", az)
        set_chan_soft(rig, "slElevation", el)
        set_chan_soft(rig, "slDistance", dist)
        _unlink_pivot(scene, rig)
        for c, v in zip(("pos.X", "pos.Y", "pos.Z"), T):
            set_chan_soft(_xform(rig, "translation"), c, float(v))
    set_chan_soft(rig, "slTgOn", 0)
    if place_mode(rig) == "target":
        set_chan_soft(rig, "slPlaceMode", 0)
    t = target_of(scene, rig)
    if delete and t is not None:
        run("select.item {%s} set" % t.id)
        run("!item.delete")
        set_tag(rig, TAG_TARGET, "")


def target_edit(scene, rig, az=None, el=None, dist=None):
    """Light map/distance with an active target: move the light around the target."""
    aim = target_aim(scene, rig)
    if aim is None:
        return False
    a0, e0, d0, T = aim
    set_light_pos(rig, PL.light_from_aim(T, a0 if az is None else az,
                                         e0 if el is None else el,
                                         d0 if dist is None else dist))
    return True


# ---------------------------------------------------------------------------
# Order in the Outliner (0.18): folders (group locators) + colours
# ---------------------------------------------------------------------------
# qkLight Studio (yellow)
#   studio sphere, background plane
#   lights (orange)   -- rigs (with the area light as a child)
#   targets (green)
# All folders stay at the origin (identity): positions of the children still
# count as world coordinates (drivers and targets compute with them).
FOLDERS = {"root": ("qkLight Studio", "yellow"), "lights": ("Studio Lights", "orange"),
           "targets": ("Light Targets", "green")}
ROLE_COLORS = {"rig": "orange", "target": "green",
               "canvas": "yellow", "bgmesh": "purple"}
TAG_COLORED = "SLKE"


def _folder(scene, key, parent=None):
    role = "fold_" + key
    f = find_by_role(scene, role)
    if f is None:
        name, color = FOLDERS[key]
        f = create_via(scene, "item.create groupLocator", "groupLocator", name=name)
        set_tag(f, TAG_ROLE, role)
        _color(f, color)
    if parent is not None and (f.parent is None or f.parent.id != parent.id):
        f.setParent(parent)
    return f


def _color(item, color):
    if read_tag(item, TAG_COLORED) == color:
        return
    if run_soft("select.item {%s} set" % item.id) and run_soft("item.editorColor color:%s" % color):
        set_tag(item, TAG_COLORED, color)


def _put(item, folder):
    try:
        if item.parent is None or item.parent.id != folder.id:
            item.setParent(folder)
    except Exception as e:
        log("Organize: %s -> %s: %s" % (item.name, folder.name, e))


_ORG = {"key": None, "t": 0.0}
ORG_SKIP_S = 20.0          # 0.51.7: live 80 ms per sync, although nearly everything is always tidy


def organize(scene):
    """Move kit items into folders and mark them with colours (idempotent).
    0.51.7: the same lights as in the last, tidy pass
    (shortly before) -> nothing to do."""
    import time as _t
    rigs = all_rigs(scene)
    key = (getattr(scene, "name", None), tuple(sorted(r.id for r in rigs)))
    if _ORG["key"] == key and _t.time() - _ORG["t"] < ORG_SKIP_S:
        return
    _organize(scene, rigs)
    _ORG.update(key=key, t=_t.time())


def _organize(scene, rigs):
    canvas = find_by_role(scene, "canvas")
    bgmesh = find_by_role(scene, "bgmesh")
    targets = [it for it in scene.iterItems("locator") if read_tag(it, TAG_ROLE) == "target"]
    if not (rigs or canvas or targets):
        return

    def placed(it, role_key, color):
        p = it.parent
        return p is not None and read_tag(p, TAG_ROLE) == "fold_" + role_key \
            and read_tag(it, TAG_COLORED) == color
    todo = [it for it in (canvas, bgmesh) if it is not None and not placed(
        it, "root", ROLE_COLORS["canvas" if it is canvas else "bgmesh"])]
    todo += [it for it in rigs if not placed(it, "lights", "orange")]
    todo += [it for it in targets if not placed(it, "targets", "green")]
    if not todo:
        return                               # already tidy: do not touch the selection
    sel = [it.id for it in scene.selected]
    try:
        root = _folder(scene, "root")
        for it in (canvas, bgmesh):
            if it is not None:
                _put(it, root)
                _color(it, ROLE_COLORS["canvas" if it is canvas else "bgmesh"])
        for key, items, role in (("lights", rigs, "rig"), ("targets", targets, "target")):
            if not items:
                continue
            f = _folder(scene, key, root)
            for it in items:
                _put(it, f)
                _color(it, ROLE_COLORS[role])
    finally:
        run_soft("!select.drop item")
        for i in sel:
            try:
                scene.item(i)
                run_soft("!select.item {%s} add" % i)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Switch physical light <-> studio sphere (0.19; 0.43.2: studio_build)
# ---------------------------------------------------------------------------
TAG_LASTAREA = "SLKY"      # last area shape, for the way back


def area_stretch_for(old_type, new_type, stretch):
    """0.41.5: aspect ratio when changing the fixture kind. Strip becomes
    narrow, Octa/Spot round; a strip becomes a normal box again.
    Own ratios within the same shape group stay."""
    import math as _m
    st = max(float(stretch), 1e-3)
    stripish = abs(_m.log(st)) > _m.log(2.5)
    if new_type == "strip":
        return st if stripish else AL.DEFAULTS["strip"]["slStretch"]
    if new_type in ("octa", "spot"):
        return 1.0
    if new_type == "softbox" and (stripish or old_type in ("octa", "spot")):
        return AL.DEFAULTS["softbox"]["slStretch"]
    return st


