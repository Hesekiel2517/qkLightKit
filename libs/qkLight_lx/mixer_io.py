# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Modo side of the light mixer.

READS go straight through the modo API (safe from Qt callbacks).
WRITES go exclusively through studio.* commands via lx.eval -- direct
channel writes from a Qt callback silently do nothing in Modo, and commands
give one undo step per edit (pattern from qkCamera Kit, shot_io.py).
"""

import lx
import modo


def _q(s):
    return "{%s}" % str(s).replace("{", "").replace("}", "")


def _log(msg):
    try:
        lx.out("[Studio] " + str(msg))
    except Exception:
        pass


def _drag_pause(on):
    """0.44.3.11: render view option "Pause Octane While Dragging" -- Octane
    pauses during a drag in Light Studio, the sketch shows the light."""
    import sys
    m = sys.modules.get("studio_octpaint")
    if m is None or not hasattr(m, "drag_pause"):
        return False
    try:
        return m.drag_pause(on)
    except Exception as e:
        _log("Sketch while dragging: %s" % e)
        return False


class ModoIO(object):

    def change_token(self):
        """0.45.4: counter of scene/selection events (None = no
        listeners, then the ticks query every time as before)."""
        from . import events as EV
        EV.install()
        return EV.token()

    def snapshot(self):
        """Rows of all studio lights, read through the light model
        (0.43.1, qkLight_lx.scene_model)."""
        from . import scene_model as SM
        return SM.snapshot()

    def set(self, ident, chan, value, live=False):
        lx.eval("studio.set item:%s chan:%s value:%s%s"
                % (_q(ident), chan, repr(float(value)), " live:true" if live else ""))

    def set_shape(self, ident, size, stretch, live=False):
        """0.44.3.10: size and stretch together, with two DIFFERENT commands
        (studio.octaneSet size, studio.set slStretch): in a refire block a
        studio.set replaces the immediately preceding studio.set, even for another
        channel (measured live) -- two studio.set in a row lost the size."""
        lx.eval("studio.octaneSet item:%s what:size value:%s" % (_q(ident), repr(float(size))))
        lx.eval("studio.set item:%s chan:slStretch value:%s%s"
                % (_q(ident), repr(float(stretch)), " live:true" if live else ""))

    def tune(self, ident, what, steps):
        """0.44.3: wheel on a light (gesture table) -- the same calculation as in
        the render view: what ev (1/4 EV per step), width, soft, dist."""
        lx.eval("studio.octaneTune item:%s what:%s steps:%s" % (_q(ident), what, repr(float(steps))))

    def delete_selected(self):
        """0.44.3: Del in Light Studio = the selected lights (with all their parts)."""
        lx.eval("studio.deleteLight")

    def backdrop(self):
        """(preset dict or None, gain) -- background of the light map."""
        try:
            import studio_config as SC
            return SC.backdrop(modo.Scene())
        except Exception:
            return None, 1.0

    # 0.15: studio as its own "light"
    def studio(self):
        try:
            import studio_config as SC
            from qkCore import lobe
            st = SC.studio_state(modo.Scene())
            st["presets"] = list(lobe.BACKDROP_LABELS)
            return st
        except Exception:
            return {"exists": False}

    def studio_preset(self, name):
        lx.eval("studio.backdrop preset:%s" % name)

    def studio_level(self, gain, live=False):
        lx.eval("studio.studioLevel gain:%s live:%s" % (repr(float(gain)), "true" if live else "false"))

    def bg_level(self, gain, live=False):
        lx.eval("studio.bgLevel gain:%s live:%s" % (repr(float(gain)), "true" if live else "false"))

    # 0.16: background editor
    def bg_view(self):
        """dict: aspect, spots, image (float HxWx3 or None) of the background."""
        try:
            import studio_config as SC
            import studio_bglib as BG
            from qkCore import lobe
            scene = modo.Scene()
            cam = SC.render_camera(scene)
            aspect = BG.lens(scene, cam)[3] if cam is not None else 16 / 9.0
            img = None
            node = SC.find_by_role(scene, "bgimg")
            f = SC.get_chan_soft(node, "filename", "") if node is not None else ""
            cache = self.__dict__.setdefault("_bgcache", {})
            if f and f in cache:
                img = cache[f]
            elif f:
                try:
                    img = lobe.read_hdr(f)
                    extra = BG.spots_image(BG.bg_spots(scene), img.shape[1], img.shape[0])
                    if extra is not None:          # file already contains the spots
                        img = img - extra
                    cache.clear()
                    cache[f] = img
                except Exception:
                    img = None
            return {"aspect": aspect, "spots": BG.bg_spots(scene), "image": img,
                    "file": f, "active": BG.active(scene)}
        except Exception:
            return {"aspect": 16 / 9.0, "spots": [], "image": None, "active": False}

    def bg_spot_edit(self, index, values, live=False):
        args = " ".join("%s:%s" % (k, repr(float(v))) for k, v in values.items())
        lx.eval("studio.bgSpotEdit index:%d %s live:%s" % (int(index), args,
                                                         "true" if live else "false"))

    def bg_spot_add(self, x, y):
        lx.eval("studio.bgSpotAdd x:%s y:%s" % (repr(float(x)), repr(float(y))))

    def bg_spot_remove(self, index):
        lx.eval("studio.bgSpotRemove index:%d" % int(index))

    def tint(self, ident, rgb, kelvin=None):
        lx.eval("studio.tint item:%s r:%s g:%s b:%s%s" % (
            _q(ident), repr(float(rgb[0])), repr(float(rgb[1])), repr(float(rgb[2])),
            "" if kelvin is None else " kelvin:%s" % ("true" if kelvin else "false")))

    def camera_frame(self):
        """0.17: image frame of the render camera on the sphere [(az, el)]."""
        try:
            import studio_bglib as BG
            return BG.frame_outline(modo.Scene())
        except Exception:
            return []

    def bg_spots_map(self):
        """0.40.9: background patches for the light map [(az, el) ...]."""
        try:
            import studio_bglib as BG
            if not BG.active(modo.Scene()):
                return []
            return BG.bg_spots_map(modo.Scene())
        except Exception:
            return []

    def vis_mode(self, ident, mode):
        lx.eval("studio.set item:%s chan:slVisMode value:%d" % (_q(ident), int(mode)))

    def hdr_shape(self, ident, shape):
        """0.46.2: shape of an HDR light (round | rect | octa)."""
        lx.eval("studio.hdrShape item:%s shape:%s" % (_q(ident), shape))

    def convert(self, ident, to):
        lx.eval("studio.convert item:%s to:%s" % (_q(ident), to))

    def gels(self):
        try:
            import studio_config as SC
            return list(SC.GELS)
        except Exception:
            return []

    def gel(self, name):
        lx.eval("studio.gel preset:%s" % name)

    def target(self, state):
        lx.eval("studio.target state:%s" % ("true" if state else "false"))

    def place_mode(self, ident, mode):
        lx.eval("studio.placeMode item:%s mode:%s" % (_q(ident), mode))     # 0.43.5

    def bg_preset(self, name):
        lx.eval("studio.bgBackdrop preset:%s" % name)          # 0.35.17

    def bg_mode(self, mode):
        lx.eval("studio.background mode:%s" % mode)

    def aim(self, ident, azimuth, elevation, live=False):
        lx.eval("studio.aim item:%s azimuth:%s elevation:%s live:%s"
                % (_q(ident), repr(float(azimuth)), repr(float(elevation)),
                   "true" if live else "false"))

    # Live gestures (light map): Modo's refire block -- every command in the block
    # replaces the previous one, only the result stays in undo (like a slider).
    # 0.44.3.4: the block only lasted until the end of the mouse event that
    # started it (measured live) -- now kept open via qkLight_lx.refire.Session
    # until release.
    def live_begin(self):
        from . import refire as RF
        old = getattr(self, "_session", None)
        if old is not None:
            old.end(None)
        _drag_pause(True)                         # 0.44.3.11: option in the render view
        S = self._session = RF.Session(alive=lambda: RF.mouse_down() or getattr(self, "test_drag", False),
                                       on_close=lambda: _drag_pause(False), log=_log)
        S.start()

    def live_pending(self):
        """0.44.4.3: True while the drag's refire block is not open yet
        (it starts one timer tick after live_begin). A live step
        before that would be its own undo step (measured live: RefireState 0
        on the first step)."""
        S = getattr(self, "_session", None)
        return S is not None and S.state in ("new", "starting")

    def live_end(self):
        S = getattr(self, "_session", None)
        self._session = None
        if S is not None:
            S.end(None)

    def spot(self, ident, x, y, mix=None, live=False, tilt=None, tilt_dir=None):
        extra = ""
        if tilt is not None:
            extra += " tilt:%s" % repr(float(tilt))
        if tilt_dir is not None:
            extra += " tiltDir:%s" % repr(float(tilt_dir))
        lx.eval("studio.spot item:%s x:%s y:%s%s live:%s%s"
                % (_q(ident), repr(float(x)), repr(float(y)),
                   "" if mix is None else " mix:%s" % repr(float(mix)),
                   "true" if live else "false", extra))

    def spot_edit(self, ident, index, values, live=False):
        """0.14: values of a spot (index 0 = spot 1)."""
        args = " ".join("%s:%s" % (k, repr(float(v))) for k, v in values.items())
        lx.eval("studio.spotEdit item:%s index:%d %s live:%s"
                % (_q(ident), int(index), args, "true" if live else "false"))

    def spot_add(self, ident, x, y):
        lx.eval("studio.spotAdd item:%s x:%s y:%s" % (_q(ident), repr(float(x)), repr(float(y))))

    def spot_remove(self, ident, index):
        lx.eval("studio.spotRemove item:%s index:%d" % (_q(ident), int(index)))

    def pin(self, ident, state=None):
        st = "" if state is None else (" state:%s" % ("true" if state else "false"))
        lx.eval("studio.pin item:%s%s" % (_q(ident), st))

    def add_light(self, azimuth, elevation, typ=None):
        """0.41.5: place a light from the light map (direction in degrees)."""
        cmd = "studio.addLight azimuth:%s elevation:%s" % (repr(float(azimuth)), repr(float(elevation)))
        if typ:
            cmd += " type:%s" % typ
        lx.eval(cmd)

    def select(self, ident):
        lx.eval("select.item %s set" % _q(ident))

    def light_menu(self, ident, gpos, parent=None, after=None):
        """0.44.2: the same light menu as in the render view (studio_lightmenu)."""
        import studio_lightmenu as LM
        lx.eval("select.item %s set" % _q(ident))
        return LM.show_light_menu(ident, gpos, parent=parent, after=after, where="studio")

    def deselect_lights(self):
        """0.44.2: deselect all selected kit lights (other selection stays)."""
        import studio_config as SC
        rids = [it.id for it in modo.Scene().selected if SC.read_tag(it, SC.TAG_ROLE) == "rig"]
        for r in rids:
            lx.eval("select.item %s remove" % _q(r))
        return len(rids)

    # 0.35.10: Octane settings of an area light (panel)
    def light_props(self, ident):
        import studio_markerlib as ML
        scene = modo.Scene()
        try:
            return ML.light_props(scene, scene.item(ident))
        except Exception:
            return None

    def set_light_prop(self, ident, key, value):
        lx.eval("studio.lightProp item:%s key:%s value:%s" % (_q(ident), key, repr(float(value))))

    # 0.35.11: environment (HDR) like a light
    def env_state(self):
        import studio_envlib as EL
        return EL.state(modo.Scene())

    def env_preview(self):
        """0.44.2: environment HDR for the light map (see studio_envlib.preview)."""
        import studio_envlib as EL
        try:
            return EL.preview(modo.Scene())
        except Exception:
            return None

    def env(self, op, value=None, clip=None, path=None):
        cmd = "studio.env op:%s" % op
        if value is not None:
            cmd += " value:%s" % repr(float(value))
        if clip is not None:
            cmd += " clip:{%s}" % clip
        if path is not None:
            cmd += ' path:"%s"' % path
        lx.eval(cmd)

    def duplicate(self, ident):
        """0.35.5: copy a light, returns the ident of the copy (selected)."""
        lx.eval("studio.duplicateLight item:%s" % _q(ident))
        import studio_config as SC
        sel = [it for it in modo.Scene().selected if SC.read_tag(it, SC.TAG_ROLE) == "rig"]
        return sel[0].id if sel else None

    # 0.20: paint a light in the Octane render
    def octane_paint(self, on=None):
        if on is None:
            try:
                return bool(int(lx.eval("studio.octanePaint ?")))
            except Exception:
                return False
        lx.eval("studio.octanePaint on:%s" % ("true" if on else "false"))
        return bool(on)

    # 0.35.2: options for new lights (as in the popover) in the light editor
    def new_light_options(self, typ=None, studio=None):
        """Set (whatever is not None) and return the current state:
        {type, types [(name, label)], studio}."""
        import studio_config as SC
        from qkCore import arealight as AL
        if typ is not None:
            lx.eval("studio.lightType type:%s" % typ)
        try:
            import studio_octpaint as OP
            ctl = OP._instance()
            if studio is not None:
                ctl.studio = bool(studio)
                if ctl.toolbar is not None:
                    ctl.toolbar.sync()
            st = bool(ctl.studio)
        except Exception:
            st = False
        return {"type": SC.current_type(), "types": list(zip(AL.TYPES, AL.LABELS)), "studio": st}

    def nudge(self, group, stops):
        lx.eval("studio.groupNudge group:%d stops:%s" % (int(group), repr(float(stops))))

    def sync(self):
        lx.eval("studio.sync")

    def all_on(self):
        lx.eval("studio.allOn")

    def solo_key(self):
        """0.42.1: key S (solo the selected lights, again = previous state)."""
        lx.eval("studio.soloKey")

    # ------------------------------------------------------------------
    # 0.44.4: looks and motifs in the Light Mixer (Plan 4.7)
    def looks_state(self, motives=False):
        """{"active": id, "looks": [(id, name)], "pass": name of the active pass
        or None, "motives": LK.motives(...) (only with motives=True)}."""
        import studio_looks as LK
        scene = modo.Scene()
        st = LK.read_studio(scene)
        _rpg, p = LK.active_pass(scene)
        out = {"active": int(st.active_look), "looks": [(int(lk.id), lk.name) for lk in st.looks],
               "pass": p.name if p is not None else None, "motives": None}
        if motives:
            out["motives"] = LK.motives(scene)
        return out

    def look_set(self, look):
        lx.eval("studio.look look:%s" % _q(look))

    def look_new(self, name):
        lx.eval("studio.lookNew name:%s" % _q(name))

    def look_duplicate(self, look, name=None):
        cmd = "studio.lookDuplicate from:%s" % _q(look)
        if name:
            cmd += " name:%s" % _q(name)
        lx.eval(cmd)

    def look_version(self, look, name=None):
        """0.46.0: new version (own copies of the lights)."""
        cmd = "studio.lookVersion from:%s" % _q(look)
        if name:
            cmd += " name:%s" % _q(name)
        lx.eval(cmd)

    def lightsets(self):
        import studio_lightsets as LSX
        return LSX.presets()

    def lightset_save(self, look, name):
        lx.eval("studio.lightsetSave look:%s name:%s" % (_q(look), _q(name)))

    def lightset_load(self, path):
        lx.eval("studio.lightsetLoad name:%s" % _q(path))

    def lightset_folder(self):
        import os
        import studio_lightsets as LSX
        d = LSX.folder()
        os.makedirs(d, exist_ok=True)
        return d

    def lightset_set_folder(self, path):
        lx.eval("studio.lightsetFolder path:%s" % _q(path))

    def look_rename(self, look, name):
        lx.eval("studio.lookRename look:%s name:%s" % (_q(look), _q(name)))

    def look_remove(self, look):
        lx.eval("studio.lookRemove look:%s" % _q(look))

    def look_member(self, ident, look, state):
        lx.eval("studio.lookMember item:%s look:%s state:%s"
                % (_q(ident), _q(look), "true" if state else "false"))

    def look_assign(self, look=None):
        lx.eval("studio.lookAssign" + ((" look:%s" % _q(look)) if look is not None else ""))

    def look_assign_pass(self, pass_id, look):
        """Save a look in a pass. With studio.lookAssign pass: (from 0.44.4,
        after a restart) without switching the pass on, otherwise switch the pass on
        and assign. True = pass was switched on."""
        import sys
        lc = sys.modules.get("studio_lookcmds")
        if lc is not None and getattr(lc, "ASSIGN_PASS_ARG", False):
            lx.eval("studio.lookAssign look:%s pass:%s" % (_q(look), _q(pass_id)))
            return False
        import studio_looks as LK
        rpg, p = LK.find_pass(modo.Scene(), pass_id)
        if p is not None and not p.active:
            LK.activate_pass(modo.Scene(), pass_id, True)
        self.look_assign(look)
        return True

    def pass_activate(self, pass_id):
        """Switch a pass on (None = all passes off, base)."""
        import studio_looks as LK
        if pass_id is None:
            return LK.activate_pass(modo.Scene(), None, False)
        return LK.activate_pass(modo.Scene(), pass_id, True)

    def render_motives_plan(self):
        import studio_motives as MO
        return MO.plan(modo.Scene())

    def render_motives(self, folder=None):
        import studio_motives as MO
        return MO.start(modo.Scene(), folder=folder)

    def render_motives_status(self):
        import sys
        mo = sys.modules.get("studio_motives")
        return mo.status() if mo is not None else None

    def render_motives_cancel(self):
        import studio_motives as MO
        MO.cancel()

    def reveal(self, path):
        """Show the folder in the Finder."""
        import subprocess
        subprocess.Popen(["open", path])

    # ------------------------------------------------------------------
    # 0.48.2: look track (look sequence) at the bottom of Light Studio
    def lookseq_state(self):
        import studio_config as SC
        import studio_looks as LK
        import studio_lookseq as LQ
        scene = modo.Scene()
        try:
            fps = float(scene.fps) or 25.0
        except Exception:
            fps = 25.0
        try:
            first, last = scene.currentRange
        except Exception:
            first, last = 0, 120
        st = LK.read_studio(scene)
        return {"on": LQ.is_on(scene), "segs": [s.as_dict() for s in LQ.read(scene)],
                "looks": [(int(lk.id), lk.name) for lk in st.looks], "active": int(st.active_look),
                "frame": round(lx.service.Selection().GetTime() * fps, 3),
                "first": float(first), "last": float(max(last, first + 1)), "fps": fps}

    def lookseq_set(self, segs):
        """Set the whole sequence: one command, one undo step."""
        import studio_lookseq as LQ
        LQ.PENDING[:] = [dict(s) for s in segs]
        lx.eval("studio.lookSeq mode:set")

    def lookseq_on(self, on):
        lx.eval("studio.lookSeq mode:%s" % ("on" if on else "off"))

    def set_frame(self, frame):
        try:
            fps = float(modo.Scene().fps) or 25.0
        except Exception:
            fps = 25.0
        lx.eval("select.time %s" % repr(float(frame) / fps))

    # ------------------------------------------------------------------
    # 0.44.4: Plan View (top view in Light Studio)
    def plan_state(self):
        import studio_plan as SP
        return SP.state(modo.Scene())

    def plan_move(self, ident, what, P, live=False):
        """Light/pivot to the world point P (studio.planMove; one undo step,
        in the refire block each step replaces the previous one)."""
        import sys
        pc = sys.modules.get("studio_plancmds")
        if pc is None:
            raise RuntimeError("Restart Modo once to move lights in the Plan View.")
        pc.LAST.pop("planMove", None)
        lx.eval("studio.planMove item:%s what:%s x:%s y:%s z:%s live:%s"
                % (_q(ident), what, repr(float(P[0])), repr(float(P[1])), repr(float(P[2])),
                   "true" if live else "false"))
        res = pc.LAST.get("planMove")
        if res is not None and not res.get("ok"):
            raise RuntimeError(res.get("reason"))
        return res

    # ------------------------------------------------------------------
    # 0.44.4.7: profile ramp in the render view (Leonard: "how strongly the gradient
    # falls off ... for the spot the spot brightness and the falloff"). Reading via
    # the API, writing only via existing commands: studio.spotEdit (lamp),
    # studio.set slSpotMix (end), studio.octaneSet (spot).
    RAMP_CHANS = ("slType", "slSpotMix", "slBeam", "slHardness", "slIntensity")

    def _ramp_rig(self):
        import studio_config as SC
        rigs = SC.rigs_from_selection(modo.Scene())
        return (SC, rigs[0]) if rigs else (SC, None)

    def ramp_sig(self):
        """Cheap fingerprint (selection, channels, model tag): the ramp only
        rereads ramp_state when it changes."""
        try:
            import studio_markerlib as ML
            SC, rig = self._ramp_rig()
            if rig is None:
                return None
            foc = getattr(self, "ramp_focus", None)
            return (rig.id,) + tuple(SC.get_chan_soft(rig, c, None) for c in self.RAMP_CHANS) + (
                SC.read_tag(rig, SC.TAG_MODEL), SC.read_tag(rig, ML.TAG_GRADENDS),
                tuple(sorted(foc.items())) if isinstance(foc, dict) else None,
                bool(getattr(self, "ramp_area", True)))
        except Exception as e:
            _log("Ramp (sig): %s" % e)
            return None

    def ramp_state(self):
        """{"kind": "gradient" | "spot" | None, ...} of the selected kit light:
        gradient = a lamp of the area light (0.44.4.8: the active one, round or
        linear; only with ramp_area), spot = type spot."""
        try:
            SC, rig = self._ramp_rig()
            if rig is None:
                return {"kind": None}
            from qkCore import ramp as RP
            t = SC.rig_type(rig)
            if t == "spot":
                return {"kind": "spot", "id": rig.id, "name": rig.name,
                        "beam": SC._f(rig, "slBeam", 30.0), "hardness": SC._f(rig, "slHardness", 0.6),
                        "ev": RP.ev_of(SC._f(rig, "slIntensity", 0.0))}
            if not SC.is_area_rig(rig):
                return {"kind": None}
            # 0.44.4.8: area light only in lamp mode (ramp_area), then the
            # active lamp (ramp_focus = {"id", "index"}), otherwise the first --
            # round or gradient
            if not getattr(self, "ramp_area", True):
                return {"kind": None}
            lamps = SC.lamp_dicts(rig)
            foc = getattr(self, "ramp_focus", None)
            pick = None
            if isinstance(foc, dict) and foc.get("id") == rig.id:
                try:
                    k = int(foc.get("index", 0))
                    pick = k if 0 <= k < len(lamps) else None
                except (TypeError, ValueError):
                    pick = None
            if not lamps:
                return {"kind": None}
            i = pick if pick is not None else 0
            import studio_markerlib as ML
            return {"kind": "gradient", "id": rig.id, "name": rig.name, "index": i, "lamp": dict(lamps[i]),
                    "floor": RP.mix_to_floor(SC._f(rig, "slSpotMix", 0.0)),
                    "ends": ML.gradient_ends(rig) if RP.is_linear(lamps[i]) else None,
                    "xsign": self._card_xsign(ML, rig)}                  # 0.44.4.7
            return {"kind": None}
        except Exception as e:
            _log("Ramp (state): %s" % e)
            return {"kind": None}

    @staticmethod
    def _card_xsign(ML, rig):
        """Direction of card +x in the render view (+1 right), for left/right of the ramp."""
        try:
            return float(ML.card_xsign(modo.Scene(), rig))
        except Exception as e:
            _log("Ramp (direction): %s" % e)
            return 1.0

    def ramp_lamp(self, ident, index, lamp, live=False):
        """The whole lamp in ONE studio.spotEdit (refire: always the same command)."""
        col = list(lamp.get("col", (1.0, 1.0, 1.0)))
        vals = dict(x=lamp["x"], y=lamp["y"], size=lamp["size"], soft=lamp["soft"], tilt=lamp.get("tilt", 0.0),
                    dir=lamp["dir"], gain=lamp.get("gain", 1.0), r=col[0], g=col[1], b=col[2],
                    shape=lamp.get("shape", 1.0))
        self.spot_edit(ident, index, vals, live=live)

    def ramp_floor(self, ident, floor, live=False):
        """End of the gradient (0..0.9) = 1 - slSpotMix."""
        from qkCore import ramp as RP
        self.set(ident, "slSpotMix", RP.floor_to_mix(floor), live=live)

    def ramp_spot(self, ident, what, value, live=False):
        """Spot: what = hardness | beam | ev (studio.octaneSet, absolute; not live)."""
        if what not in ("hardness", "beam", "ev"):
            raise ValueError("what is hardness, beam or ev, got %r." % (what,))
        lx.eval("studio.octaneSet item:%s what:%s value:%s" % (_q(ident), what, repr(float(value))))
