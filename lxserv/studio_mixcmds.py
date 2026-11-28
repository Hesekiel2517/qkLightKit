#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_mixcmds.py
#
# Commands for mixer, light map and inspector (v0.4):
#   studio.set item:<id> chan:<name> value:<number> one light channel, with undo
#   studio.groupNudge group:<0..4|-1> stops:<EV>     group brighter/darker
#   studio.group [group:?]                           group of the selection (popup)
#   studio.lightType [type:?]                        light type for new lights (v0.5)
#   studio.mixer                                     open/close the mixer
#   studio.aim item:<id> azimuth:<deg> elevation:<deg> direction, one undo (0.7)
#   studio.lightMap                                  open/close the light map (0.7)
#   studio.backdrop preset:<aus|grau|weiss|...> [gain] studio sweep in the HDR (0.7)
#
# The mixer (Qt) writes EXCLUSIVELY through these commands: direct
# channel writes from Qt callbacks have no effect in Modo, and each command is
# one undo step (pattern from the qkCamera Kit, shot_io.py).

import traceback

import lx
import lxu.command
import modo
from lxu.command import BasicCommand

import studio_config as SC
import studio_build as B
from studio_ui import _Notifying, NOTIFIERS_VALUES
from qkCore import arealight as AL
from qkCore import photometry as PH

INT_MAX = 1.0e7      # 0.35.10: intensity open-ended upward (before 1000)

RIG_CHANS = set(c[0] for c in SC.RIG_CHANNELS)
SYNC_CHANS = {"slSolo", "slMute", "slVisMode"}  # need gate/bake immediately


def _guard(name, fn, msg):
    try:
        fn()
    except Exception as e:
        for l in traceback.format_exc().splitlines():
            SC.log("ERROR: " + l)
        SC.fail(msg, "%s failed" % name, e)


def _rig(scene, ident):
    try:
        it = scene.item(ident)
    except Exception:
        return None
    return it if SC.read_tag(it, SC.TAG_ROLE) == "rig" else None


def _selected_rigs(scene):
    return [it for it in scene.selected if SC.read_tag(it, SC.TAG_ROLE) == "rig"]


def _check_type_change(rig, v):
    """Switch freely between area shapes; sphere <-> area needs a new
    light (different build: lobe vs. Modo light)."""
    old_area = SC.is_area_rig(rig)
    new_area = AL.is_area(int(round(v)))
    if old_area != new_area:
        raise ValueError("HDR lights and area lights cannot be converted into each "
                         "other with this command -- please add a new light.")


# ---------------------------------------------------------------------------
LIVE_BAKE_WIDTH = 256     # coarse HDR during a live gesture (light map)


def _bake_live(scene):
    """Re-bake sphere lights coarsely during a gesture (instead of fully)."""
    if not SC.kugel_rigs(scene):
        return
    try:
        import studio_bakescene
        studio_bakescene.bake_scene(scene, LIVE_BAKE_WIDTH)
    except Exception as e:
        SC.log("Live bake failed: %s" % e)


def _after_change(scene, rig, chan, live):
    """Shared follow-up of studio.set / studio.aim."""
    if SC.is_area_rig(rig):
        if chan in ("slType", "slGrid"):
            SC.set_area_shape(scene, rig)   # 0.43.5: honeycomb = spotlight distribution on/off
        if chan in ("slGridAngle", "slGridSoft"):
            SC.push_spot(scene, rig)
        if chan in SC.SPOT_CHANS + SC.SPOT_TILT_CHANS or (chan in ("slKelvin", "slUseKelvin")
                                     and SC.scrim_layer(scene, rig) is not None):
            SC.push_scrim(scene, rig)       # 0.10: spot gradient as light colour texture
        if chan in ("slBeam", "slHardness"):
            SC.push_spot(scene, rig)
        if chan in SYNC_CHANS:
            SC.sync_intensities(scene)      # gate for all (solo!)
        elif SC.driver_for(scene, rig) is None:
            SC.apply_area(scene, rig)       # fallback without driver
    elif live:
        _bake_live(scene)
    else:
        SC.sync_intensities(scene)


def _pin_edit(scene, rig, rebase=True):
    """P3: The light map shows and sets the EFFECTIVE direction. Before
    writing, set the pin eye to the current camera, otherwise the
    pin would twist the new value right back. rebase=True also takes
    the effective direction into both angles (studio.set changes only one)."""
    if not SC.is_pinned(rig):
        return
    if rebase:
        SC.rebase_pin(scene, rig)
    else:
        eye = SC.camera_eye(scene)
        if eye is not None:
            SC._write_pin_eye(rig, eye)


class CmdSet(BasicCommand):
    """One light channel with undo. live:true (light map, in the refire block):
    sphere lights are only baked coarsely; the final call without
    live bakes fully."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        self.dyna_Add("chan", lx.symbol.sTYPE_STRING)
        self.dyna_Add("value", lx.symbol.sTYPE_FLOAT)
        self.dyna_Add("live", lx.symbol.sTYPE_BOOLEAN)
        self.basic_SetFlags(3, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            scene = modo.Scene()
            ident, chan = self.dyna_String(0), self.dyna_String(1)
            if chan not in RIG_CHANS:
                raise ValueError("'%s' is not a light channel" % chan)
            rig = _rig(scene, ident)
            if rig is None:
                raise LookupError("No qkLight light with ID '%s'" % ident)
            v = self.dyna_Float(2)
            old = SC.get_chan_soft(rig, chan, None)
            if old is not None and abs(float(old) - v) < 1e-9:
                return                          # nothing changed: no bake, no sync
            if chan == "slType":
                _check_type_change(rig, v)
            if chan == "slPlaceMode":           # 0.43.5: switching recomputes the placement
                B.set_mode(scene, rig, SC.PLACE_MODES[max(0, min(2, int(round(v))))])
                SC.sync_intensities(scene)
                return
            if chan == "slDistance" and SC.place_mode(rig) == "free" and old:
                # 0.44.3: move a free light along the line to its reference point
                B.free_dist(scene, rig, v / max(float(old), 1e-6))
                _after_change(scene, rig, chan, bool(self.dyna_Bool(3)) if self.dyna_IsSet(3) else False)
                return
            if SC.target_on(rig) and chan in ("slAzimuth", "slElevation", "slDistance"):
                key = {"slAzimuth": "az", "slElevation": "el", "slDistance": "dist"}[chan]
                SC.target_edit(scene, rig, **{key: v})
            if chan in ("slAzimuth", "slElevation"):
                _pin_edit(scene, rig)
            if not SC.set_chan_soft(rig, chan, v):
                raise RuntimeError("%s.%s cannot be set" % (rig.name, chan))
            live = bool(self.dyna_Bool(3)) if self.dyna_IsSet(3) else False
            _after_change(scene, rig, chan, live)
        _guard("studio.set", run, msg)


# ---------------------------------------------------------------------------
class CmdAim(BasicCommand):
    """Direction of a light in ONE undo step (light map)."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        self.dyna_Add("azimuth", lx.symbol.sTYPE_FLOAT)
        self.dyna_Add("elevation", lx.symbol.sTYPE_FLOAT)
        self.dyna_Add("live", lx.symbol.sTYPE_BOOLEAN)
        self.basic_SetFlags(3, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            scene = modo.Scene()
            rig = _rig(scene, self.dyna_String(0))
            if rig is None:
                raise LookupError("No qkLight light with ID '%s'" % self.dyna_String(0))
            az = ((self.dyna_Float(1) + 180.0) % 360.0) - 180.0
            el = max(-90.0, min(90.0, self.dyna_Float(2)))
            live = bool(self.dyna_Bool(3)) if self.dyna_IsSet(3) else False
            if SC.place_mode(rig) == "free":            # 0.44.3: free light circles its reference point
                B.free_aim(scene, rig, az, el)
                _after_change(scene, rig, "slAzimuth", live)
                return
            if SC.target_on(rig):
                SC.target_edit(scene, rig, az=az, el=el)    # 0.16: around the target
            _pin_edit(scene, rig, rebase=False)
            SC.set_chan_soft(rig, "slAzimuth", az)
            SC.set_chan_soft(rig, "slElevation", el)
            live = bool(self.dyna_Bool(3)) if self.dyna_IsSet(3) else False
            _after_change(scene, rig, "slAzimuth", live)
        _guard("studio.aim", run, msg)


# ---------------------------------------------------------------------------
class CmdGroupNudge(BasicCommand):
    """All lights of a group `stops` stops brighter/darker.
    Lights at 0 stay untouched."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("group", lx.symbol.sTYPE_INTEGER)
        self.dyna_Add("stops", lx.symbol.sTYPE_FLOAT)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Enable(self, msg):
        return bool(SC.all_rigs(modo.Scene()))

    def basic_Execute(self, msg, flags):
        def run():
            scene = modo.Scene()
            g, stops = self.dyna_Int(0), self.dyna_Float(1)
            n = 0
            for r in SC.all_rigs(scene):
                if g >= 0 and int(SC.get_chan_soft(r, "slGroup", 0) or 0) != g:
                    continue
                i0 = float(SC.get_chan_soft(r, "slIntensity", 0.0) or 0.0)
                SC.set_chan_soft(r, "slIntensity", min(INT_MAX, PH.nudge_ev(i0, stops)))
                if SC.is_area_rig(r) and SC.driver_for(scene, r) is None:
                    SC.apply_area(scene, r)
                n += 1
            SC.log("Group %s: %+.2f EV on %d light(s)"
                   % (SC.GROUPS[g] if 0 <= g < len(SC.GROUPS) else "all", stops, n))
            SC.sync_intensities(scene)
        _guard("studio.groupNudge", run, msg)


# ---------------------------------------------------------------------------
class GroupHints(lxu.command.BasicHints):
    def uiv_Flags(self):
        return lx.symbol.fVALHINT_POPUPS

    def uiv_PopCount(self):
        return len(SC.GROUPS)

    def uiv_PopUserName(self, index):
        return SC.GROUPS[index] if SC.GROUPS[index] != "-" else "None"

    def uiv_PopInternalName(self, index):
        return str(index)


class CmdGroup(_Notifying):
    """Group of the selected lights; as a popup in the light panel."""
    NOTIFIERS = NOTIFIERS_VALUES
    def __init__(self):
        super().__init__()
        self.dyna_Add("group", lx.symbol.sTYPE_INTEGER)
        self.basic_SetFlags(0, lx.symbol.fCMDARG_QUERY)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def arg_UIValueHints(self, index):
        return GroupHints()

    def basic_Enable(self, msg):
        return bool(_selected_rigs(modo.Scene()))

    def cmd_Query(self, index, vaQuery):
        va = lx.object.ValueArray(vaQuery)
        rigs = _selected_rigs(modo.Scene())
        va.AddInt(int(SC.get_chan_soft(rigs[0], "slGroup", 0) or 0) if rigs else 0)

    def basic_Execute(self, msg, flags):
        def run():
            g = max(0, min(len(SC.GROUPS) - 1, self.dyna_Int(0)))
            for r in _selected_rigs(modo.Scene()):
                SC.set_chan_soft(r, "slGroup", g)
        _guard("studio.group", run, msg)


# ---------------------------------------------------------------------------
class TypeHints(lxu.command.BasicHints):
    def uiv_Flags(self):
        return lx.symbol.fVALHINT_POPUPS

    def uiv_PopCount(self):
        return len(AL.TYPES)

    def uiv_PopUserName(self, index):
        return AL.LABELS[index]

    def uiv_PopInternalName(self, index):
        return AL.TYPES[index]


class CmdLightType(_Notifying):
    """Light type for 'Add Light' and the tools (popup in the popover).
    Stored in the user value qkLight.lightType."""
    NOTIFIERS = NOTIFIERS_VALUES

    def __init__(self):
        super().__init__()
        self.dyna_Add("type", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(0, lx.symbol.fCMDARG_QUERY)

    def cmd_Flags(self):
        return lx.symbol.fCMD_UI

    def arg_UIValueHints(self, index):
        return TypeHints()

    def cmd_Query(self, index, vaQuery):
        lx.object.ValueArray(vaQuery).AddString(SC.current_type())

    def basic_Execute(self, msg, flags):
        def run():
            t = (self.dyna_String(0) if self.dyna_IsSet(0) else "").strip().lower()
            if t not in AL.TYPES:
                raise ValueError("Allowed: %s" % ", ".join(AL.TYPES))
            lx.eval("user.value %s %s" % (SC.TYPE_UV, t))
        _guard("studio.lightType", run, msg)


# ---------------------------------------------------------------------------
class BackdropHints(lxu.command.BasicHints):
    def uiv_Flags(self):
        return lx.symbol.fVALHINT_POPUPS

    def uiv_PopCount(self):
        from qkCore import lobe as L
        return len(L.BACKDROP_LABELS)

    def uiv_PopUserName(self, index):
        from qkCore import lobe as L
        return L.BACKDROP_LABELS[index][1]

    def uiv_PopInternalName(self, index):
        from qkCore import lobe as L
        return L.BACKDROP_LABELS[index][0]


class CmdBackdrop(_Notifying):
    """Studio sweep (cove) in the baked studio HDR: lights and
    is reflected too. Popup in the popover."""
    NOTIFIERS = NOTIFIERS_VALUES

    def __init__(self):
        super().__init__()
        self.dyna_Add("preset", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(0, lx.symbol.fCMDARG_QUERY)
        self.dyna_Add("gain", lx.symbol.sTYPE_FLOAT)
        self.basic_SetFlags(1, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def arg_UIValueHints(self, index):
        if index == 0:
            return BackdropHints()
        lx.notimpl()

    def basic_Enable(self, msg):
        return SC.find_by_role(modo.Scene(), "canvas") is not None

    def cmd_Query(self, index, vaQuery):
        canvas = SC.find_by_role(modo.Scene(), "canvas")
        lx.object.ValueArray(vaQuery).AddString(SC.read_tag(canvas, SC.TAG_BACKDROP) or "aus")

    def basic_Execute(self, msg, flags):
        def run():
            from qkCore import lobe as L
            name = (self.dyna_String(0) if self.dyna_IsSet(0) else "").strip().lower()
            if name not in L.BACKDROPS:
                raise ValueError("Allowed: %s" % ", ".join(L.BACKDROPS))
            scene = modo.Scene()
            canvas = SC.find_by_role(scene, "canvas")
            SC.set_tag(canvas, SC.TAG_BACKDROP, name)
            if self.dyna_IsSet(1):
                SC.set_tag(canvas, SC.TAG_BACKGAIN, max(0.0, self.dyna_Float(1)))
            SC.sync_intensities(scene)
        _guard("studio.backdrop", run, msg)


class BgBackdropHints(lxu.command.BasicHints):
    def uiv_Flags(self):
        return lx.symbol.fVALHINT_POPUPS

    def _items(self):
        from qkCore import lobe as L
        return (("wie", "Same as Studio"),) + tuple(L.BACKDROP_LABELS)

    def uiv_PopCount(self):
        return len(self._items())

    def uiv_PopUserName(self, index):
        return self._items()[index][1]

    def uiv_PopInternalName(self, index):
        return self._items()[index][0]


class CmdBgBackdrop(_Notifying):
    """0.35.17: separate gradient of the backdrop (what the camera sees as back-
    ground, plane in the image) -- independent of the canvas (light/reflection).
    'wie' = the same as the canvas."""
    NOTIFIERS = NOTIFIERS_VALUES

    def __init__(self):
        super().__init__()
        self.dyna_Add("preset", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(0, lx.symbol.fCMDARG_QUERY)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def arg_UIValueHints(self, index):
        return BgBackdropHints()

    def basic_Enable(self, msg):
        return SC.find_by_role(modo.Scene(), "canvas") is not None

    def cmd_Query(self, index, vaQuery):
        canvas = SC.find_by_role(modo.Scene(), "canvas")
        lx.object.ValueArray(vaQuery).AddString(SC.read_tag(canvas, SC.TAG_BGBACKDROP) or "wie")

    def basic_Execute(self, msg, flags):
        def run():
            from qkCore import lobe as L
            name = (self.dyna_String(0) if self.dyna_IsSet(0) else "").strip().lower()
            if name not in L.BACKDROPS and name != "wie":
                raise ValueError("Allowed: wie, %s" % ", ".join(L.BACKDROPS))
            scene = modo.Scene()
            canvas = SC.find_by_role(scene, "canvas")
            SC.set_tag(canvas, SC.TAG_BGBACKDROP, "" if name == "wie" else name)
            try:
                import studio_bglib
                if studio_bglib.active(scene):
                    studio_bglib.bake_view(scene)
                else:
                    SC.log("The backdrop gradient applies when Backdrop is set to 'Backdrop Plane'.")
            except Exception as e:
                SC.log("Backdrop: %s" % e)
        _guard("studio.bgBackdrop", run, msg)


# ---------------------------------------------------------------------------
class CmdMixer(BasicCommand):
    def cmd_Flags(self):
        return lx.symbol.fCMD_UI

    def basic_Execute(self, msg, flags):
        lx.eval("layout.createOrClose qkLightMixerPanel qkLightMixerLayout "
                "open:true title:{Light Mixer} width:760 height:320 "
                "persistent:1 style:palette minSizeX:480 minSizeY:160")


class CmdLightMap(BasicCommand):
    def cmd_Flags(self):
        return lx.symbol.fCMD_UI

    def basic_Execute(self, msg, flags):
        lx.eval("layout.createOrClose qkLightMapPanel qkLightMapLayout "
                "open:true title:{Light Studio} width:1080 height:620 "
                "persistent:1 style:palette minSizeX:600 minSizeY:220")


# ---------------------------------------------------------------------------
class CmdPin(_Notifying):
    """studio.pin [state] [item]  -- P3: highlight sticks to the product.
    Without state: toggle (multi-selection follows the first light)."""
    NOTIFIERS = NOTIFIERS_VALUES

    def __init__(self):
        super().__init__()
        self.dyna_Add("state", lx.symbol.sTYPE_BOOLEAN)
        self.basic_SetFlags(0, lx.symbol.fCMDARG_QUERY | lx.symbol.fCMDARG_OPTIONAL)
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(1, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def _rigs(self, scene):
        if self.dyna_IsSet(1) and self.dyna_String(1):
            r = _rig(scene, self.dyna_String(1))
            return [r] if r is not None else []
        return _selected_rigs(scene)

    def basic_Enable(self, msg):
        return bool(_selected_rigs(modo.Scene())) or self.dyna_IsSet(1)

    def cmd_Query(self, index, vaQuery):
        va = lx.object.ValueArray(vaQuery)
        rigs = _selected_rigs(modo.Scene())
        va.AddInt(1 if rigs and float(SC.get_chan_soft(rigs[0], "slPinStrength", 0.0) or 0.0) > 0.0 else 0)

    def basic_Execute(self, msg, flags):
        def run():
            scene = modo.Scene()
            rigs = self._rigs(scene)
            if not rigs:
                return
            first = float(SC.get_chan_soft(rigs[0], "slPinStrength", 0.0) or 0.0) > 0.0
            new = bool(self.dyna_Bool(0)) if self.dyna_IsSet(0) else (not first)
            for r in rigs:
                SC.set_pin(scene, r, 1.0 if new else 0.0)
                SC.log("%s: Pin %s" % (r.name, "on" if new else "off"))
            SC.sync_intensities(scene)
        _guard("studio.pin", run, msg)


class CmdPinFollow(BasicCommand):
    """studio.pinFollow [live]  -- re-bake sphere lights for the current camera
    (called by the pin watcher after camera moves). No undo
    step: changes only the HDR file, not the lights."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("live", lx.symbol.sTYPE_BOOLEAN)
        self.basic_SetFlags(0, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL

    def basic_Execute(self, msg, flags):
        def run():
            scene = modo.Scene()
            live = bool(self.dyna_Bool(0)) if self.dyna_IsSet(0) else False
            try:                                     # 0.14: background plane
                import studio_bglib
                if studio_bglib.active(scene) and not SC.kugel_rigs(scene):
                    studio_bglib.bake_view(scene, studio_bglib.LIVE_WIDTH if live else None)
            except Exception as e:
                SC.log("Backdrop: %s" % e)
            if not SC.kugel_rigs(scene):
                try:
                    import studio_pinwatch
                    studio_pinwatch.note_baked(scene, None)
                except Exception:
                    pass
                return
            import studio_bakescene
            studio_bakescene.bake_scene(scene, LIVE_BAKE_WIDTH if live else None)
        _guard("studio.pinFollow", run, msg)


# ---------------------------------------------------------------------------
class SpotPresetHints(lxu.command.BasicHints):
    def uiv_Flags(self):
        return lx.symbol.fVALHINT_POPUPS

    def uiv_PopCount(self):
        return len(SC.SPOT_PRESETS)

    def uiv_PopUserName(self, index):
        return SC.SPOT_PRESETS[index][1]

    def uiv_PopInternalName(self, index):
        return SC.SPOT_PRESETS[index][0]


def _spot_after(scene, rig, live):
    if SC.is_area_rig(rig):
        SC.push_scrim(scene, rig)
    else:
        _after_change(scene, rig, "slSpotMix", live)


class CmdSpot(BasicCommand):
    """studio.spot item x y [mix] [live] [tilt] [tiltDir] -- core (and 0.13
    tilt) of the spot gradient (light map,
    Ctrl/Cmd+drag) in ONE command, so the refire block fits."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        self.dyna_Add("x", lx.symbol.sTYPE_FLOAT)
        self.dyna_Add("y", lx.symbol.sTYPE_FLOAT)
        self.dyna_Add("mix", lx.symbol.sTYPE_FLOAT)
        self.basic_SetFlags(3, lx.symbol.fCMDARG_OPTIONAL)
        self.dyna_Add("live", lx.symbol.sTYPE_BOOLEAN)
        self.basic_SetFlags(4, lx.symbol.fCMDARG_OPTIONAL)
        self.dyna_Add("tilt", lx.symbol.sTYPE_FLOAT)          # 0.13
        self.basic_SetFlags(5, lx.symbol.fCMDARG_OPTIONAL)
        self.dyna_Add("tiltDir", lx.symbol.sTYPE_FLOAT)
        self.basic_SetFlags(6, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            scene = modo.Scene()
            rig = _rig(scene, self.dyna_String(0))
            if rig is None:
                raise LookupError("No qkLight light with ID '%s'" % self.dyna_String(0))
            vals = {"x": self.dyna_Float(1), "y": self.dyna_Float(2)}     # 0.43.2: first lamp
            if self.dyna_IsSet(5):
                vals["tilt"] = self.dyna_Float(5)
            if self.dyna_IsSet(6):
                vals["dir"] = self.dyna_Float(6)
            SC.spot_edit(scene, rig, 0, vals)
            if self.dyna_IsSet(3):
                SC.set_chan_soft(rig, "slSpotMix", max(0.0, min(1.0, self.dyna_Float(3))))
            live = bool(self.dyna_Bool(4)) if self.dyna_IsSet(4) else False
            _spot_after(scene, rig, live)
        _guard("studio.spot", run, msg)


class CmdSpotPreset(_Notifying):
    """studio.spotPreset preset:<aus|mitte|eng|oben|unten|links|rechts>
    -- spot gradient for the selected lights (popup in the popover)."""
    NOTIFIERS = NOTIFIERS_VALUES

    def __init__(self):
        super().__init__()
        self.dyna_Add("preset", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(0, lx.symbol.fCMDARG_QUERY)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def arg_UIValueHints(self, index):
        if index == 0:
            return SpotPresetHints()
        lx.notimpl()

    def basic_Enable(self, msg):
        return bool(SC.rigs_from_selection(modo.Scene()))

    def cmd_Query(self, index, vaQuery):
        rigs = SC.rigs_from_selection(modo.Scene())
        name = "aus"
        if rigs:
            name = SC.lamp_preset_of(rigs[0])
        lx.object.ValueArray(vaQuery).AddString(name)

    def basic_Execute(self, msg, flags):
        def run():
            name = (self.dyna_String(0) if self.dyna_IsSet(0) else "").strip().lower()
            preset = next((p for p in SC.SPOT_PRESETS if p[0] == name), None)
            if preset is None:
                raise ValueError("Allowed: %s" % ", ".join(p[0] for p in SC.SPOT_PRESETS))
            scene = modo.Scene()
            for rig in SC.rigs_from_selection(scene):
                SC.apply_lamp_preset(rig, preset)
                _spot_after(scene, rig, False)
        _guard("studio.spotPreset", run, msg)


class CmdSpotEdit(BasicCommand):
    """studio.spotEdit item index [x y size soft tilt dir gain r g b] [live]
    -- set one lamp (index from 0, all equal; 0.43.2) in ONE command."""
    KEYS = SC.SPOT_KEYS

    def __init__(self):
        super().__init__()
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        self.dyna_Add("index", lx.symbol.sTYPE_INTEGER)
        for i, k in enumerate(self.KEYS):
            self.dyna_Add(k, lx.symbol.sTYPE_FLOAT)
            self.basic_SetFlags(2 + i, lx.symbol.fCMDARG_OPTIONAL)
        self.dyna_Add("live", lx.symbol.sTYPE_BOOLEAN)
        self.basic_SetFlags(2 + len(self.KEYS), lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            scene = modo.Scene()
            rig = _rig(scene, self.dyna_String(0))
            if rig is None:
                raise LookupError("No qkLight light with ID '%s'" % self.dyna_String(0))
            vals = {k: self.dyna_Float(2 + i) for i, k in enumerate(self.KEYS)
                    if self.dyna_IsSet(2 + i)}
            SC.spot_edit(scene, rig, self.dyna_Int(1), vals)
            n = 2 + len(self.KEYS)
            live = bool(self.dyna_Bool(n)) if self.dyna_IsSet(n) else False
            _spot_after(scene, rig, live)
        _guard("studio.spotEdit", run, msg)


class CmdSpotAdd(BasicCommand):
    """studio.spotAdd item [x] [y] -- another spot on the surface (0.14)."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        self.dyna_Add("x", lx.symbol.sTYPE_FLOAT)
        self.basic_SetFlags(1, lx.symbol.fCMDARG_OPTIONAL)
        self.dyna_Add("y", lx.symbol.sTYPE_FLOAT)
        self.basic_SetFlags(2, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            scene = modo.Scene()
            ident = self.dyna_String(0) if self.dyna_IsSet(0) else ""
            rig = _rig(scene, ident) if ident else (SC.rigs_from_selection(scene) or [None])[0]
            if rig is None:
                raise LookupError("No qkLight light")
            SC.spot_add(rig, self.dyna_Float(1) if self.dyna_IsSet(1) else 0.0,
                        self.dyna_Float(2) if self.dyna_IsSet(2) else 0.0)
            _spot_after(scene, rig, False)
        _guard("studio.spotAdd", run, msg)


class CmdSpotRemove(BasicCommand):
    """studio.spotRemove item index -- remove a lamp (any, 0.43.2)."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        self.dyna_Add("index", lx.symbol.sTYPE_INTEGER)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            scene = modo.Scene()
            rig = _rig(scene, self.dyna_String(0))
            if rig is None:
                raise LookupError("No qkLight light with ID '%s'" % self.dyna_String(0))
            SC.spot_remove(rig, self.dyna_Int(1))
            _spot_after(scene, rig, False)
        _guard("studio.spotRemove", run, msg)


class GelHints(lxu.command.BasicHints):
    def uiv_Flags(self):
        return lx.symbol.fVALHINT_POPUPS

    def uiv_PopCount(self):
        return len(SC.GELS)

    def uiv_PopUserName(self, index):
        return SC.GELS[index][1]

    def uiv_PopInternalName(self, index):
        return SC.GELS[index][0]


class CmdGel(_Notifying):
    """studio.gel preset:<aus|cto|ctb|...> -- colour filter for the selected
    lights (0.14). Finer via the channels slTintR/G/B."""
    NOTIFIERS = NOTIFIERS_VALUES

    def __init__(self):
        super().__init__()
        self.dyna_Add("preset", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(0, lx.symbol.fCMDARG_QUERY)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def arg_UIValueHints(self, index):
        if index == 0:
            return GelHints()
        lx.notimpl()

    def basic_Enable(self, msg):
        return bool(SC.rigs_from_selection(modo.Scene()))

    def cmd_Query(self, index, vaQuery):
        rigs = SC.rigs_from_selection(modo.Scene())
        name = "aus"
        if rigs:
            cur = SC.tint_of(rigs[0])
            name = next((g[0] for g in SC.GELS
                         if all(abs(a - b) < 1e-3 for a, b in zip(cur, g[2:]))), "")
        lx.object.ValueArray(vaQuery).AddString(name)

    def basic_Execute(self, msg, flags):
        def run():
            name = (self.dyna_String(0) if self.dyna_IsSet(0) else "").strip().lower()
            gel = next((g for g in SC.GELS if g[0] == name), None)
            if gel is None:
                raise ValueError("Allowed: %s" % ", ".join(g[0] for g in SC.GELS))
            scene = modo.Scene()
            for rig in SC.rigs_from_selection(scene):
                for c, v in zip(("slTintR", "slTintG", "slTintB"), gel[2:]):
                    SC.set_chan_soft(rig, c, v)
                _after_change(scene, rig, "slTintR", False)
        _guard("studio.gel", run, msg)


class CmdStudioLevel(BasicCommand):
    """studio.studioLevel gain [live] -- level of the studio sweep (0.15).
    Affects light, reflections and background (baked like sphere lights)."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("gain", lx.symbol.sTYPE_FLOAT)
        self.dyna_Add("live", lx.symbol.sTYPE_BOOLEAN)
        self.basic_SetFlags(1, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            scene = modo.Scene()
            canvas = SC.find_by_role(scene, "canvas")
            if canvas is None:
                raise RuntimeError("No studio -- use Set Up Studio first.")
            SC.set_tag(canvas, SC.TAG_BACKGAIN, max(0.0, self.dyna_Float(0)))
            live = bool(self.dyna_Bool(1)) if self.dyna_IsSet(1) else False
            if live:
                import studio_bakescene
                studio_bakescene.bake_scene(scene, LIVE_BAKE_WIDTH)
            else:
                SC.sync_intensities(scene)
        _guard("studio.studioLevel", run, msg)


class CmdBgLevel(BasicCommand):
    """studio.bgLevel gain [live] -- brightness of the visible background
    (plane), independent of the studio's light (0.15)."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("gain", lx.symbol.sTYPE_FLOAT)
        self.dyna_Add("live", lx.symbol.sTYPE_BOOLEAN)
        self.basic_SetFlags(1, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            SC.set_bg_gain(modo.Scene(), self.dyna_Float(0))
        _guard("studio.bgLevel", run, msg)


class CmdTarget(_Notifying):
    """studio.target [state] -- target object for the selected area lights
    (0.16). On: light stays fixed and aims at the locator "<light>_Target".
    Off: direction/distance stay as they are; the target is deleted."""
    NOTIFIERS = NOTIFIERS_VALUES

    def __init__(self):
        super().__init__()
        self.dyna_Add("state", lx.symbol.sTYPE_BOOLEAN)
        self.basic_SetFlags(0, lx.symbol.fCMDARG_QUERY | lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Enable(self, msg):
        return any(SC.is_area_rig(r) for r in SC.rigs_from_selection(modo.Scene()))

    def cmd_Query(self, index, vaQuery):
        rigs = SC.rigs_from_selection(modo.Scene())
        lx.object.ValueArray(vaQuery).AddInt(1 if rigs and SC.target_on(rigs[0]) else 0)

    def basic_Execute(self, msg, flags):
        def run():
            scene = modo.Scene()
            rigs = [r for r in SC.rigs_from_selection(scene) if SC.is_area_rig(r)]
            if not rigs:
                return
            new = bool(self.dyna_Bool(0)) if self.dyna_IsSet(0) else not SC.target_on(rigs[0])
            sel = [it.id for it in scene.selected]
            for r in rigs:
                if new:
                    B.set_mode(scene, r, "target")      # 0.43.5: also from Free without a jump
                elif SC.place_mode(r) == "target":
                    B.set_mode(scene, r, "orbit")
            SC.run_soft("!select.drop item")
            for i in sel:
                try:
                    scene.item(i)
                    SC.run_soft("!select.item {%s} add" % i)
                except Exception:
                    pass
            SC.sync_intensities(scene)
        _guard("studio.target", run, msg)


class PlaceModeHints(lxu.command.BasicHints):
    LABELS = ("Orbit", "Target", "Free")

    def uiv_Flags(self):
        return lx.symbol.fVALHINT_POPUPS

    def uiv_PopCount(self):
        return len(SC.PLACE_MODES)

    def uiv_PopUserName(self, index):
        return self.LABELS[index]

    def uiv_PopInternalName(self, index):
        return SC.PLACE_MODES[index]


class CmdPlaceMode(_Notifying):
    """studio.placeMode [item] mode:<orbit|target|free> (0.43.5) -- how the
    light stands and aims. Orbit: around its own pivot. Target: stands
    and looks at the target object. Free: position and orientation from the
    Modo gizmo on the light locator. The light stays put when switching."""
    NOTIFIERS = NOTIFIERS_VALUES

    def __init__(self):
        super().__init__()
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(0, lx.symbol.fCMDARG_OPTIONAL)
        self.dyna_Add("mode", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(1, lx.symbol.fCMDARG_QUERY)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def arg_UIValueHints(self, index):
        if index == 1:
            return PlaceModeHints()
        lx.notimpl()

    def _rigs(self, scene):
        ident = self.dyna_String(0) if self.dyna_IsSet(0) else ""
        rigs = [_rig(scene, ident)] if ident else SC.rigs_from_selection(scene)
        return [r for r in rigs if r is not None and SC.is_area_rig(r)]

    def basic_Enable(self, msg):
        return bool(self._rigs(modo.Scene()))

    def cmd_Query(self, index, vaQuery):
        rigs = self._rigs(modo.Scene())
        lx.object.ValueArray(vaQuery).AddString(SC.place_mode(rigs[0]) if rigs else "orbit")

    def basic_Execute(self, msg, flags):
        def run():
            scene = modo.Scene()
            mode = (self.dyna_String(1) if self.dyna_IsSet(1) else "").strip().lower()
            if mode not in SC.PLACE_MODES:
                raise ValueError("Allowed: %s" % ", ".join(SC.PLACE_MODES))
            rigs = self._rigs(scene)
            if not rigs:
                raise LookupError("No area light selected (HDR lights always orbit).")
            sel = [it.id for it in scene.selected]
            for r in rigs:
                B.set_mode(scene, r, mode)
            SC.run_soft("!select.drop item")
            for i in sel:
                try:
                    scene.item(i)
                    SC.run_soft("!select.item {%s} add" % i)
                except Exception:
                    pass
            SC.sync_intensities(scene)
        _guard("studio.placeMode", run, msg)


class CmdTint(BasicCommand):
    """studio.tint item r g b [kelvin] -- custom light colour from the colour picker
    (0.16), linear 0..1. kelvin:false turns Kelvin off so the colour
    shines exactly as chosen."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        for n in ("r", "g", "b"):
            self.dyna_Add(n, lx.symbol.sTYPE_FLOAT)
        self.dyna_Add("kelvin", lx.symbol.sTYPE_BOOLEAN)
        self.basic_SetFlags(4, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            scene = modo.Scene()
            rig = _rig(scene, self.dyna_String(0))
            if rig is None:
                raise LookupError("No qkLight light with ID '%s'" % self.dyna_String(0))
            for i, c in enumerate(("slTintR", "slTintG", "slTintB")):
                SC.set_chan_soft(rig, c, max(0.0, min(1.0, self.dyna_Float(1 + i))))
            if self.dyna_IsSet(4):
                SC.set_chan_soft(rig, "slUseKelvin", 1 if self.dyna_Bool(4) else 0)
            _after_change(scene, rig, "slTintR", False)
        _guard("studio.tint", run, msg)


class CmdConvert(BasicCommand):
    """studio.convert [item] to:<kugel|softbox|strip|octa|spot|area> -- switch between
    physical light and studio sphere (0.19). area = last shape."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(0, lx.symbol.fCMDARG_OPTIONAL)
        self.dyna_Add("to", lx.symbol.sTYPE_STRING)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            scene = modo.Scene()
            ident = self.dyna_String(0) if self.dyna_IsSet(0) else ""
            rigs = [_rig(scene, ident)] if ident else SC.rigs_from_selection(scene)
            to = (self.dyna_String(1) or "").strip().lower()
            news = []
            for r in [x for x in rigs if x is not None]:
                t = to
                if t == "area":
                    t = SC.read_tag(r, SC.TAG_LASTAREA) or "softbox"
                if t not in AL.TYPES:
                    raise ValueError("Allowed: kugel, area, %s" % ", ".join(AL.TYPES))
                news.append(B.convert(scene, r, t))
            SC.sync_intensities(scene)
            if news:
                SC.run("select.item {%s} set" % news[0].id)
        _guard("studio.convert", run, msg)


for _cls, _name in ((CmdConvert, "studio.convert"),):
    lx.bless(_cls, _name)

for _cls, _name in ((CmdStudioLevel, "studio.studioLevel"), (CmdBgLevel, "studio.bgLevel"),
                    (CmdTint, "studio.tint"),
                    (CmdTarget, "studio.target"), (CmdPlaceMode, "studio.placeMode")):
    lx.bless(_cls, _name)

for _cls, _name in ((CmdGel, "studio.gel"), (CmdSpotEdit, "studio.spotEdit"), (CmdSpotAdd, "studio.spotAdd"),
                    (CmdSpotRemove, "studio.spotRemove")):
    lx.bless(_cls, _name)

for _cls, _name in ((CmdSpot, "studio.spot"), (CmdSpotPreset, "studio.spotPreset")):
    lx.bless(_cls, _name)

for _cls, _name in ((CmdPin, "studio.pin"), (CmdPinFollow, "studio.pinFollow")):
    lx.bless(_cls, _name)

for _cls, _name in ((CmdSet, "studio.set"), (CmdAim, "studio.aim"),
                    (CmdLightMap, "studio.lightMap"), (CmdBackdrop, "studio.backdrop"), (CmdBgBackdrop, "studio.bgBackdrop"),
                    (CmdGroupNudge, "studio.groupNudge"),
                    (CmdGroup, "studio.group"), (CmdLightType, "studio.lightType"),
                    (CmdMixer, "studio.mixer")):
    lx.bless(_cls, _name)
