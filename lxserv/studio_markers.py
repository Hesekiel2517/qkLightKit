#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_markers.py  --  commands of the tools in the Octane render view
#
#   studio.octanePaint            Paint in Render on/off
#   studio.octaneBrush/Edit/Aim/Tune/Set/Oval/Fx/Shadow/SpotOp
#                                 brush lights (key light, spot), handles,
#                                 direction ball, wheel, effect, shadow cast
#   studio.octaneScrim/ScrimEdit/ScrimLamp/ScrimFlag   scrim with lamps, flags
#   studio.flagCard               flag between light and product
#   studio.lightProp, studio.paintVis   Octane settings, display in the image
# The maths lives in studio_markerlib.

import math
import traceback

import lx
import modo
from lxu.command import BasicCommand

import studio_config as SC
from studio_ui import _Notifying, NOTIFIERS_VALUES
from qkCore import arealight as AL
from qkCore import placement as PL
from qkCore import vec

from studio_markerlib import _guard


class CmdOctanePaint(_Notifying):
    """studio.octanePaint [on:?] -- "Paint in Render" on/off."""
    NOTIFIERS = NOTIFIERS_VALUES

    def __init__(self):
        super().__init__()
        self.dyna_Add("on", lx.symbol.sTYPE_BOOLEAN)
        self.basic_SetFlags(0, lx.symbol.fCMDARG_QUERY | lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_UI

    def cmd_Query(self, index, vaQuery):
        import studio_octpaint
        lx.object.ValueArray(vaQuery).AddInt(1 if studio_octpaint.is_active() else 0)

    def basic_Execute(self, msg, flags):
        def run():
            import studio_octpaint
            on = bool(self.dyna_Bool(0)) if self.dyna_IsSet(0) else not studio_octpaint.is_active()
            studio_octpaint.set_active(on)
            if on and not studio_octpaint.attached():
                SC.alert("Paint in Render", "Octane viewport not found. Please open the Octane viewport "
                         "and render -- the kit attaches automatically.")
            SC.log("Paint in Render: %s" % ("on" if on else "off"))
        _guard("studio.octanePaint", run, msg)



# ---------------------------------------------------------------- Brush + edit (0.23)
def _hits_or_alert(scene, pix):
    import studio_markerlib as ML
    out = []
    for x, y in pix:
        h, why = ML.octane_hit(scene, x, y)
        if h is None:
            SC.alert("Paint in Render", why)
            return None
        out.append(h)
    return out


class CmdOctaneBrush(BasicCommand):
    """studio.octaneBrush brush ax ay [bx by] [new] [studio] -- brush
    light | spot in the Octane render view."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("brush", lx.symbol.sTYPE_STRING)
        for n in ("ax", "ay", "bx", "by"):
            self.dyna_Add(n, lx.symbol.sTYPE_INTEGER)
        self.basic_SetFlags(3, lx.symbol.fCMDARG_OPTIONAL)
        self.basic_SetFlags(4, lx.symbol.fCMDARG_OPTIONAL)
        self.dyna_Add("new", lx.symbol.sTYPE_BOOLEAN)
        self.basic_SetFlags(5, lx.symbol.fCMDARG_OPTIONAL)
        self.dyna_Add("studio", lx.symbol.sTYPE_BOOLEAN)
        self.basic_SetFlags(6, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            import studio_markerlib as ML
            scene = modo.Scene()
            brush = self.dyna_String(0).strip().lower()
            pix = [(self.dyna_Int(1), self.dyna_Int(2))]
            if self.dyna_IsSet(3) and self.dyna_IsSet(4):
                pix.append((self.dyna_Int(3), self.dyna_Int(4)))
            hits = _hits_or_alert(scene, pix)
            if hits is None:
                return
            new = bool(self.dyna_Bool(5)) if self.dyna_IsSet(5) else False
            studio = bool(self.dyna_Bool(6)) if self.dyna_IsSet(6) else False
            rig = None
            if not new:
                for r in SC.rigs_from_selection(scene):
                    it = ML.intent_of(r)
                    if it and it.get("b") == brush:
                        rig = r
                        break
            ML.brush_apply(scene, brush, hits, rig, studio)     # 0.43.9: same as the AI
        _guard("studio.octaneBrush", run, msg)


class CmdOctaneEdit(BasicCommand):
    """studio.octaneEdit item pts -- reset a light's stroke in the render view
    (handle dragged or stroke moved). pts: "x,y;x,y;..."."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        self.dyna_Add("pts", lx.symbol.sTYPE_STRING)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            import studio_markerlib as ML
            scene = modo.Scene()
            rig = scene.item(self.dyna_String(0))
            pix = ML.parse_pixels(self.dyna_String(1))
            if not pix:
                return
            it = ML.intent_of(rig)
            if not it:
                return
            brush = it.get("b")
            ends = pix[:1] if len(it.get("p", [])) < 2 else [pix[0], pix[-1]]
            hits = _hits_or_alert(scene, ends)
            if hits is None:
                return
            sol = ML.solve_brush(scene, brush, hits, studio=not SC.is_area_rig(rig),
                                 dw=it.get("dw"))
            rig = ML.apply_brush_light(scene, brush, sol, rig)
            ML.set_intent(rig, brush, [(h[0], h[1]) for h in hits])
            SC.sync_intensities(scene)
        _guard("studio.octaneEdit", run, msg)


class CmdOctaneAim(BasicCommand):
    """studio.octaneAim item x y z -- direction ball (0.24): light comes from
    direction (x, y, z) in camera coordinates (z > 0 = from the front / from the
    camera, z < 0 = from behind). The lit point stays."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        for n in ("x", "y", "z"):
            self.dyna_Add(n, lx.symbol.sTYPE_FLOAT)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            import studio_markerlib as ML
            scene = modo.Scene()
            rig = scene.item(self.dyna_String(0))
            it = ML.intent_of(rig)
            if not it or it.get("b") not in ML.AIMABLE:
                raise RuntimeError("Direction is only available for Illuminate and Spot lights.")
            cr = ML.camera_rays(scene)
            X, Y, Z = cr[1], cr[2], cr[3]
            dc = (self.dyna_Float(1), self.dyna_Float(2), self.dyna_Float(3))
            dw = vec.norm(vec.add(vec.add(vec.scale(X, dc[0]), vec.scale(Y, dc[1])), vec.scale(Z, dc[2])))
            ov = ML.oval_of(rig)
            if ov is not None:                     # 0.30: pool rotates/stretches along
                ML.apply_oval(scene, rig, ML.oval_update(scene, ov, "dir", D=dw))
                SC.sync_intensities(scene)
                return
            pts = [(tuple(v[0:3]), tuple(v[3:6])) for v in it.get("p", [])]
            if not pts:
                return
            eye = cr[0]
            hits = [(P, N, vec.norm(vec.sub(P, eye)), eye) for P, N in pts]
            sol = ML.solve_brush(scene, it["b"], hits, studio=not SC.is_area_rig(rig), dw=dw)
            if "beam" not in sol and SC.is_area_rig(rig):
                sol.pop("beam", None)
            rig = ML.apply_brush_light(scene, it["b"], sol, rig)
            ML.set_intent(rig, it["b"], pts, dw=dw)
            SC.sync_intensities(scene)
            if not SC.is_area_rig(rig):
                try:
                    lx.eval("studio.pinFollow live:true")
                except Exception:
                    pass
        _guard("studio.octaneAim", run, msg)


class CmdOctaneTune(BasicCommand):
    """studio.octaneTune item what steps -- mouse wheel over a stroke:
    width (size/cone), soft (hardness), ev (brightness, 1/4 stop per
    step), dist (0.40.1: distance, wheel up = closer)."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        self.dyna_Add("what", lx.symbol.sTYPE_STRING)
        self.dyna_Add("steps", lx.symbol.sTYPE_FLOAT)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            import studio_markerlib as ML
            scene = modo.Scene()
            rig = scene.item(self.dyna_String(0))
            what = self.dyna_String(1).strip().lower()
            k = float(self.dyna_Float(2))
            if what == "ev":
                SC.set_chan_soft(rig, "slIntensity", max(0.0, SC._f(rig, "slIntensity", 4.0) * (2.0 ** (0.25 * k))))
                SC.sync_intensities(scene)
                return
            if what == "dist":                      # 0.40.1: Alt+wheel = distance
                # 0.44.3.11: maths in the library (reloadable), plus target
                ML.tune_distance(scene, rig, k)
                SC.sync_intensities(scene)
                return
            ovl = ML.oval_of(rig)
            if ovl is not None:                     # 0.30: wheel = distance, Shift = edge
                if what == "width":
                    ML.apply_oval(scene, rig, ML.oval_update(scene, ovl, "dist", steps=k))
                elif what == "soft":
                    sol = ML.oval_solve(ovl)
                    ovl["bi"] = max(0.0, min(sol["b"] * 0.98, ovl.get("bi", 0.6 * ovl["b"]) * (0.9 ** k)))
                    ML.apply_oval(scene, rig, ovl)
                SC.sync_intensities(scene)
                return
            # 0.44.3.4: cone only for the spot -- since 0.43.5 other lights aim
            # too (target); for them Shift+wheel changed the ineffective cone
            if SC.is_area_rig(rig) and SC.target_on(rig) and SC.rig_type(rig) == "spot" and what == "width":
                SC.set_chan_soft(rig, "slBeam", max(1.0, min(179.0, SC._f(rig, "slBeam", 30.0) * (1.1 ** k))))
                SC.push_spot(scene, rig)
            elif what == "width":
                # 0.44.1: Shift+wheel = size, energy-preserving (the light amount stays,
                # the area gets softer/darker) -- Plan 4.6, Comparison 3.7
                from qkCore import place as PC
                s0 = SC._f(rig, "slSize", 20.0)
                s1 = max(0.5, min(179.0, s0 * (1.1 ** k)))
                st = SC._f(rig, "slStretch", 1.0)
                if SC.is_area_rig(rig):
                    d = SC._f(rig, "slDistance", 1.0)
                    f = PC.energy_factor(AL.card_size(s0, st, d), AL.card_size(s1, st, d))
                else:
                    f = PC.energy_factor((s0, s0 * st), (s1, s1 * st))
                SC.set_chan_soft(rig, "slSize", s1)
                SC.set_chan_soft(rig, "slIntensity", max(0.0, SC._f(rig, "slIntensity", 4.0) * f))
            elif what == "soft":
                SC.set_chan_soft(rig, "slHardness", max(0.0, min(1.0, SC._f(rig, "slHardness", 0.35) - 0.05 * k)))
            elif what == "stretch":                 # 0.53.0: wheel in Light Studio as in the render view
                from qkCore import place as PC
                s0 = SC._f(rig, "slSize", 20.0)
                st0 = SC._f(rig, "slStretch", 1.0)
                st1 = max(0.05, min(20.0, st0 * (1.1 ** k)))
                if SC.is_area_rig(rig):
                    d = SC._f(rig, "slDistance", 1.0)
                    f = PC.energy_factor(AL.card_size(s0, st0, d), AL.card_size(s0, st1, d))
                else:
                    f = PC.energy_factor((s0, s0 * st0), (s0, s0 * st1))
                SC.set_chan_soft(rig, "slStretch", st1)
                SC.set_chan_soft(rig, "slIntensity", max(0.0, SC._f(rig, "slIntensity", 4.0) * f))
            elif what == "rot":                     # 0.53.0: rotation, 5 degrees per notch
                r = SC._f(rig, "slRotation", 0.0) + 5.0 * k
                SC.set_chan_soft(rig, "slRotation", ((r + 180.0) % 360.0) - 180.0)
            SC.sync_intensities(scene)
            if not SC.is_area_rig(rig):
                try:
                    lx.eval("studio.pinFollow live:true")
                except Exception:
                    pass
        _guard("studio.octaneTune", run, msg)



class CmdOctaneShape(BasicCommand):
    """studio.octaneShape item size stretch rot hard -- 0.52.0 shape via wheel in the
    render view: size (deg), stretch, rotation (deg), edge hardness in one
    undo step. Larger = same light amount (like Shift+wheel before)."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        for n in ("size", "stretch", "rot", "hard"):
            self.dyna_Add(n, lx.symbol.sTYPE_FLOAT)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            from qkCore import place as PC
            scene = modo.Scene()
            rig = scene.item(self.dyna_String(0))
            s0 = SC._f(rig, "slSize", 20.0)
            st0 = SC._f(rig, "slStretch", 1.0)
            s1 = max(0.5, min(170.0, float(self.dyna_Float(1))))
            st1 = max(0.05, min(20.0, float(self.dyna_Float(2))))
            rot = ((float(self.dyna_Float(3)) + 180.0) % 360.0) - 180.0
            hard = max(0.0, min(1.0, float(self.dyna_Float(4))))
            if SC.is_area_rig(rig):
                d = SC._f(rig, "slDistance", 1.0)
                f = PC.energy_factor(AL.card_size(s0, st0, d), AL.card_size(s1, st1, d))
            else:
                f = PC.energy_factor((s0, s0 * st0), (s1, s1 * st1))
            SC.set_chan_soft(rig, "slSize", s1)
            SC.set_chan_soft(rig, "slStretch", st1)
            SC.set_chan_soft(rig, "slRotation", rot)
            SC.set_chan_soft(rig, "slHardness", hard)
            if abs(f - 1.0) > 1e-9:
                SC.set_chan_soft(rig, "slIntensity", max(0.0, SC._f(rig, "slIntensity", 4.0) * f))
            SC.sync_intensities(scene)
        _guard("studio.octaneShape", run, msg)


class CmdLightProp(BasicCommand):
    """studio.lightProp item key value -- Octane setting of a light
    (lightId, analytic, shadows, specular, camera, doubleSided)."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        self.dyna_Add("key", lx.symbol.sTYPE_STRING)
        self.dyna_Add("value", lx.symbol.sTYPE_FLOAT)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            import studio_markerlib as ML
            scene = modo.Scene()
            rig = scene.item(self.dyna_String(0))
            v = ML.set_light_prop(scene, rig, self.dyna_String(1).strip(), self.dyna_Float(2))
            SC.log("%s: %s = %s" % (rig.name, self.dyna_String(1), v))
        _guard("studio.lightProp", run, msg)


class CmdOctaneSet(BasicCommand):
    """studio.octaneSet item what value -- set size (size), cone (beam),
    hardness (hardness) or brightness (ev) absolutely (effect menu)."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        self.dyna_Add("what", lx.symbol.sTYPE_STRING)
        self.dyna_Add("value", lx.symbol.sTYPE_FLOAT)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            scene = modo.Scene()
            rig = scene.item(self.dyna_String(0))
            what = self.dyna_String(1).strip().lower()
            v = float(self.dyna_Float(2))
            if what == "size":
                SC.set_chan_soft(rig, "slSize", max(0.5, min(179.0, v)))
                SC.sync_intensities(scene)
            elif what == "beam":
                import studio_markerlib as ML
                ovl = ML.oval_of(rig)
                if ovl is not None:                 # 0.30: cone -> size of the pool
                    from qkCore import spotfit as SF
                    sol = ML.oval_solve(ovl)
                    al = math.radians(max(1.0, min(160.0, v)) * 0.5)
                    al = min(al, SF.MAX_SUM - sol["th"])
                    nb = SF.footprint(sol["th"], al, sol["L"])[1]
                    ovl["bi"] = ovl.get("bi", 0.6 * ovl["b"]) * nb / max(ovl["b"], 1e-6)
                    ovl["b"] = nb
                    ML.apply_oval(scene, rig, ovl)
                else:
                    SC.set_chan_soft(rig, "slBeam", max(1.0, min(179.0, v)))
                    SC.push_spot(scene, rig)
            elif what == "hardness":
                SC.set_chan_soft(rig, "slHardness", max(0.0, min(1.0, v)))
                SC.sync_intensities(scene)
            elif what == "ev":
                SC.set_chan_soft(rig, "slIntensity", max(0.0, 2.0 ** v))
                SC.sync_intensities(scene)
            if not SC.is_area_rig(rig):
                try:
                    lx.eval("studio.pinFollow live:true")
                except Exception:
                    pass
        _guard("studio.octaneSet", run, msg)



class CmdOctaneOval(BasicCommand):
    """studio.octaneOval item what x y [front] -- handle on a spot's light pool
    (C centre, M long axis = side and tilt, W size, S soft edge).
    0.44.3.5: the centre stays on the pool's surface, front:true = onto the
    frontmost surface under the point."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        self.dyna_Add("what", lx.symbol.sTYPE_STRING)
        self.dyna_Add("x", lx.symbol.sTYPE_INTEGER)
        self.dyna_Add("y", lx.symbol.sTYPE_INTEGER)
        self.dyna_Add("front", lx.symbol.sTYPE_BOOLEAN)      # 0.44.3.5: centre onto the frontmost surface
        self.basic_SetFlags(4, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            import studio_markerlib as ML
            scene = modo.Scene()
            rig = scene.item(self.dyna_String(0))
            ov = ML.oval_of(rig)
            if ov is None:
                raise RuntimeError("This light has no light pool.")
            front = bool(self.dyna_Bool(4)) if self.dyna_IsSet(4) else False
            new = ML.oval_update(scene, ov, self.dyna_String(1).strip().upper(),
                                 self.dyna_Int(2), self.dyna_Int(3), front=front)
            ML.apply_oval(scene, rig, new)
            SC.sync_intensities(scene)
        _guard("studio.octaneOval", run, msg)



class CmdPaintVis(BasicCommand):  # noqa
    """studio.paintVis item state -- lock a light in the render view (lock: faintly
    visible, not selectable), hide it (hide) or normal (none).
    item "*" = all lights. Affects only the paint view, not the render."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        self.dyna_Add("state", lx.symbol.sTYPE_STRING)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            import studio_markerlib as ML
            scene = modo.Scene()
            ident = self.dyna_String(0).strip()
            state = self.dyna_String(1).strip().lower()
            rigs = SC.all_rigs(scene) if ident == "*" else [scene.item(ident)]
            for r in rigs:
                ML.set_paint_vis(r, state)
        _guard("studio.paintVis", run, msg)



class CmdOctaneFx(BasicCommand):
    """studio.octaneFx item what x y -- handle in the effect (highlight) of a
    light: H brightest spot, K core, F falloff, Z size, move = move."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        self.dyna_Add("what", lx.symbol.sTYPE_STRING)
        self.dyna_Add("x", lx.symbol.sTYPE_INTEGER)
        self.dyna_Add("y", lx.symbol.sTYPE_INTEGER)
        self.dyna_Add("sx", lx.symbol.sTYPE_INTEGER)     # 0.51.6: grab point (size handles)
        self.dyna_Add("sy", lx.symbol.sTYPE_INTEGER)
        self.dyna_Add("line", lx.symbol.sTYPE_INTEGER)   # 0.51.10: pull on the line (without side handles)
        self.dyna_Add("ax", lx.symbol.sTYPE_INTEGER)     # 0.53.1: press point -- moving stays
        self.dyna_Add("ay", lx.symbol.sTYPE_INTEGER)     # on its surface (Cmd)
        for i in range(4, 9):
            self.basic_SetFlags(i, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            import studio_markerlib as ML
            scene = modo.Scene()
            rig = scene.item(self.dyna_String(0))
            what = self.dyna_String(1).strip()
            start = (self.dyna_Int(4), self.dyna_Int(5)) if (self.dyna_IsSet(4) and self.dyna_IsSet(5)) else None
            line = bool(self.dyna_IsSet(6) and self.dyna_Int(6))
            lock = (self.dyna_Int(7), self.dyna_Int(8)) if (self.dyna_IsSet(7) and self.dyna_IsSet(8)) else None
            ML.fx_apply(scene, rig, what if what == "move" else what.upper(),
                        self.dyna_Int(2), self.dyna_Int(3), start=start, line=line, lock=lock)
            SC.sync_intensities(scene)
            if not SC.is_area_rig(rig):
                try:
                    lx.eval("studio.pinFollow live:true")
                except Exception:
                    pass
        _guard("studio.octaneFx", run, msg)



class CmdOctaneShadow(BasicCommand):
    """studio.octaneShadow item ax ay bx by -- shadow cast: from the edge
    (a) to the shadow spot (b); the light jumps onto the extension."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        for n in ("ax", "ay", "bx", "by"):
            self.dyna_Add(n, lx.symbol.sTYPE_INTEGER)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            import studio_markerlib as ML
            scene = modo.Scene()
            rig = scene.item(self.dyna_String(0))
            hits = _hits_or_alert(scene, [(self.dyna_Int(1), self.dyna_Int(2)),
                                          (self.dyna_Int(3), self.dyna_Int(4))])
            if hits is None:
                return
            ML.shadow_apply(scene, rig, hits[0], hits[1])
            SC.sync_intensities(scene)
            if not SC.is_area_rig(rig):
                try:
                    lx.eval("studio.pinFollow live:true")
                except Exception:
                    pass
        _guard("studio.octaneShadow", run, msg)



class CmdOctaneSpotOp(BasicCommand):
    """studio.octaneSpotOp item op [idx] [x] [y] [v] [r] [g] [b] -- spots in the
    image (0.34): add (at pixel x y), remove, gain (absolute v), gainmul (times v),
    color (r g b linear), mix (gradient strength v), untilt, shape (v: 0 spot,
    1 linear; 0.44.2)."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        self.dyna_Add("op", lx.symbol.sTYPE_STRING)
        for i, (n, t) in enumerate((("idx", lx.symbol.sTYPE_INTEGER), ("x", lx.symbol.sTYPE_INTEGER),
                                    ("y", lx.symbol.sTYPE_INTEGER), ("v", lx.symbol.sTYPE_FLOAT),
                                    ("r", lx.symbol.sTYPE_FLOAT), ("g", lx.symbol.sTYPE_FLOAT),
                                    ("b", lx.symbol.sTYPE_FLOAT))):
            self.dyna_Add(n, t)
            self.basic_SetFlags(2 + i, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            import studio_markerlib as ML
            scene = modo.Scene()
            rig = scene.item(self.dyna_String(0))
            op = self.dyna_String(1).strip().lower()
            idx = self.dyna_Int(2) if self.dyna_IsSet(2) else 0
            v = self.dyna_Float(5) if self.dyna_IsSet(5) else 1.0
            if op == "add":
                xy, _h = ML.fx_point(scene, rig, self.dyna_Int(3), self.dyna_Int(4))
                if xy is None:
                    raise RuntimeError("The light does not reflect there.")
                if not SC.has_lamps(rig):
                    SC.spot_first(scene, rig, {"x": xy[0], "y": xy[1], "size": 0.5, "soft": 2.0})
                else:
                    SC.spot_add(rig, xy[0], xy[1])
            elif op == "move":                           # 0.51.2: move lamp by click (Leonard)
                xy, _h = ML.fx_point(scene, rig, self.dyna_Int(3), self.dyna_Int(4))
                if xy is None:
                    raise RuntimeError("The light does not reflect there.")
                if not 0 <= idx < len(SC.lamp_dicts(rig)):
                    raise RuntimeError("No lamp %d on this light." % (idx + 1))
                SC.spot_edit(scene, rig, idx, {"x": xy[0], "y": xy[1]})
            elif op == "remove":
                SC.spot_remove(rig, idx)
            elif op in ("gain", "gainmul"):
                lamps = SC.lamp_dicts(rig)
                g0 = float(lamps[idx].get("gain", 1.0)) if 0 <= idx < len(lamps) else 1.0
                g = g0 * v if op == "gainmul" else v
                SC.spot_edit(scene, rig, idx, {"gain": max(0.0, min(4.0, g))})
            elif op == "color":
                SC.spot_edit(scene, rig, idx, {"r": self.dyna_Float(6), "g": self.dyna_Float(7),
                                               "b": self.dyna_Float(8)})
            elif op == "mix":
                SC.set_chan_soft(rig, "slSpotMix", max(0.0, min(1.0, v)))
            elif op == "untilt":
                SC.spot_edit(scene, rig, idx, {"tilt": 0.0})
            elif op == "shape":                          # 0.44.2: Spot <-> linear
                SC.spot_edit(scene, rig, idx, {"shape": 1.0 if v >= 0.5 else 0.0})
            if SC.is_area_rig(rig):
                SC.push_scrim(scene, rig)
            SC.sync_intensities(scene)
            if not SC.is_area_rig(rig):
                try:
                    lx.eval("studio.pinFollow live:true")
                except Exception:
                    pass
        _guard("studio.octaneSpotOp", run, msg)


class CmdOctaneScrim(BasicCommand):
    """studio.octaneScrim ax ay [bx by] -- scrim on the surface under a (0.39):
    click = default size, with b = rectangle a..b on the surface."""
    def __init__(self):
        super().__init__()
        for n in ("ax", "ay", "bx", "by"):
            self.dyna_Add(n, lx.symbol.sTYPE_INTEGER)
        self.basic_SetFlags(2, lx.symbol.fCMDARG_OPTIONAL)
        self.basic_SetFlags(3, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            import studio_markerlib as ML
            scene = modo.Scene()
            pb = (self.dyna_Int(2), self.dyna_Int(3)) if self.dyna_IsSet(2) and self.dyna_IsSet(3) else None
            ML.scrim_apply(scene, (self.dyna_Int(0), self.dyna_Int(1)), pb)
            SC.sync_intensities(scene)
        _guard("studio.octaneScrim", run, msg)


class CmdOctaneScrimEdit(BasicCommand):
    """studio.octaneScrimEdit item what ax ay bx by -- edit the scrim rectangle on its
    plane (0.39.3): what = move | u0 | u1 | v0 | v1 | c0..c3, dragged from
    pixel a to b. The opposite edge stays put, distance stays."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        self.dyna_Add("what", lx.symbol.sTYPE_STRING)
        for n in ("ax", "ay", "bx", "by"):
            self.dyna_Add(n, lx.symbol.sTYPE_INTEGER)
        self.dyna_Add("v", lx.symbol.sTYPE_FLOAT)                 # 0.40: what:dist -> factor
        self.dyna_Add("keep", lx.symbol.sTYPE_BOOLEAN)            # 0.41.5: lamps stay put
        for i in range(2, 8):
            self.basic_SetFlags(i, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            import studio_markerlib as ML
            scene = modo.Scene()
            rig = scene.item(self.dyna_String(0))
            what = self.dyna_String(1).strip()
            if what == "dist":
                ML.scrim_distance(scene, rig, self.dyna_Float(6) if self.dyna_IsSet(6) else 1.0)
            else:
                ML.scrim_edit(scene, rig, what,
                              (self.dyna_Int(2), self.dyna_Int(3)), (self.dyna_Int(4), self.dyna_Int(5)),
                              keep_lamps=bool(self.dyna_Bool(7)) if self.dyna_IsSet(7) else False)
            SC.sync_intensities(scene)
        _guard("studio.octaneScrimEdit", run, msg)


class CmdOctaneScrimLamp(BasicCommand):
    """studio.octaneScrimLamp item op [idx] [ax ay] [bx by] [v] -- lamp on the
    scrim (0.39.4): add (at a), move (a -> b), size (edge to b), soft/gain
    (times v), remove."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        self.dyna_Add("op", lx.symbol.sTYPE_STRING)
        self.dyna_Add("idx", lx.symbol.sTYPE_INTEGER)
        for n in ("ax", "ay", "bx", "by"):
            self.dyna_Add(n, lx.symbol.sTYPE_INTEGER)
        self.dyna_Add("v", lx.symbol.sTYPE_FLOAT)
        for i in range(2, 8):
            self.basic_SetFlags(i, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            import studio_markerlib as ML
            scene = modo.Scene()
            rig = scene.item(self.dyna_String(0))
            I = lambda k, d=0: self.dyna_Int(k) if self.dyna_IsSet(k) else d
            pa = (I(3), I(4)) if self.dyna_IsSet(3) else None
            pb = (I(5), I(6)) if self.dyna_IsSet(5) else None
            ML.scrim_lamp_op(scene, rig, self.dyna_String(1).strip().lower(), I(2), pa, pb,
                             self.dyna_Float(7) if self.dyna_IsSet(7) else 1.0)
            SC.sync_intensities(scene)
        _guard("studio.octaneScrimLamp", run, msg)


class CmdOctaneScrimFlag(CmdOctaneScrimLamp):
    """studio.octaneScrimFlag item op [idx] [ax ay] [bx by] [v] -- flag on the
    scrim (0.40.1): add, move, size, softto, dens (transmission times v), setdens,
    sizemul, softmul (times v, 0.44.3), remove."""
    def basic_Execute(self, msg, flags):
        def run():
            import studio_markerlib as ML
            scene = modo.Scene()
            rig = scene.item(self.dyna_String(0))
            I = lambda k, d=0: self.dyna_Int(k) if self.dyna_IsSet(k) else d
            pa = (I(3), I(4)) if self.dyna_IsSet(3) else None
            pb = (I(5), I(6)) if self.dyna_IsSet(5) else None
            ML.scrim_flag_op(scene, rig, self.dyna_String(1).strip().lower(), I(2), pa, pb,
                             self.dyna_Float(7) if self.dyna_IsSet(7) else 1.0)
            SC.sync_intensities(scene)
        _guard("studio.octaneScrimFlag", run, msg)


class CmdFlagCard(BasicCommand):
    """studio.flagCard op [item] [what] [ax ay] [bx by] [v] [pts] -- flag between
    light and product (0.40.4). op: add (for the selected light, rectangle
    a..b or default around a), addpoly (0.44.3.6: pts = "x,y;x,y;..." in
    kit pixels, the shadow outline passes through these points), edit (item,
    what, a -> b; for the polygon what = c<i> or move), shift (item, v =
    steps closer to the product), remove (item)."""
    def __init__(self):
        super().__init__()
        self.dyna_Add("op", lx.symbol.sTYPE_STRING)
        self.dyna_Add("item", lx.symbol.sTYPE_STRING)
        self.dyna_Add("what", lx.symbol.sTYPE_STRING)
        for n in ("ax", "ay", "bx", "by"):
            self.dyna_Add(n, lx.symbol.sTYPE_INTEGER)
        self.dyna_Add("v", lx.symbol.sTYPE_FLOAT)
        self.dyna_Add("pts", lx.symbol.sTYPE_STRING)          # 0.44.3.6
        for i in range(1, 9):
            self.basic_SetFlags(i, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        def run():
            import studio_markerlib as ML
            scene = modo.Scene()
            op = self.dyna_String(0).strip().lower()
            I = lambda k: self.dyna_Int(k)
            pa = (I(3), I(4)) if self.dyna_IsSet(3) else None
            pb = (I(5), I(6)) if self.dyna_IsSet(5) else None
            if op in ("add", "addpoly"):
                rig = next((it for it in scene.selected if SC.read_tag(it, SC.TAG_ROLE) == "rig"), None)
                poly = None
                if op == "addpoly":
                    raw = self.dyna_String(8) if self.dyna_IsSet(8) else ""
                    poly = [tuple(int(round(float(c))) for c in q.split(",")) for q in raw.split(";") if q.strip()]
                mesh = ML.card_create(scene, rig, pa, pb, poly=poly)
                SC.run_soft("select.item {%s} set" % rig.id)
                return
            mesh = scene.item(self.dyna_String(1))
            if op == "edit":
                ML.card_edit(scene, mesh, self.dyna_String(2), pa, pb)
            elif op == "reaim":                         # 0.40.5: light moved
                ML.card_reaim(scene, mesh)
            elif op == "shift":
                ML.card_shift(scene, mesh, self.dyna_Float(7) if self.dyna_IsSet(7) else 0.05)
            elif op == "remove":
                SC._delete([mesh.id])
            else:
                raise RuntimeError("Unknown flag action %s" % op)
        _guard("studio.flagCard", run, msg)


for _cls, _name in ((CmdOctanePaint, "studio.octanePaint"),
                    (CmdOctaneBrush, "studio.octaneBrush"), (CmdOctaneEdit, "studio.octaneEdit"),
                    (CmdOctaneTune, "studio.octaneTune"), (CmdOctaneShape, "studio.octaneShape"), (CmdOctaneAim, "studio.octaneAim"),
                    (CmdLightProp, "studio.lightProp"), (CmdOctaneSet, "studio.octaneSet"),
                    (CmdOctaneOval, "studio.octaneOval"), (CmdPaintVis, "studio.paintVis"),
                    (CmdOctaneFx, "studio.octaneFx"), (CmdOctaneShadow, "studio.octaneShadow"),
                    (CmdOctaneSpotOp, "studio.octaneSpotOp"),
                    (CmdOctaneScrim, "studio.octaneScrim"),
                    (CmdOctaneScrimEdit, "studio.octaneScrimEdit"),
                    (CmdOctaneScrimLamp, "studio.octaneScrimLamp"),
                    (CmdOctaneScrimFlag, "studio.octaneScrimFlag"),
                    (CmdFlagCard, "studio.flagCard")):
    lx.bless(_cls, _name)
