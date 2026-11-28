#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_lookseq.py
#
# 0.48.0 look sequence (concept stage 2, claude/qkLight_Animation_OSL_Konzept.md):
# looks over time with cut or crossfade, own timeline
# (Leonard 28.10.). The sequence lives in tag QKSQ on the studio folder; from it
# the kit writes keys on the weights qkLW0..15 (one per look id) and
# turns qkLookSeq on. All drivers (fixtures, HDR lights in the OSL studio,
# studio and backdrop images per look) read the weights -- no bake per
# frame, Octane plays the keys.
#
#   studio.lookSeq mode:add look:<name|id> frame:<frame> [trans:cut|fade|glide] [length:<frames>] [ease:smooth|linear|sine]
# 0.48.4 glide: pairs (versions, else similar lights of the same kind) move
# from look A to B (keys on their rig channels, slSeqHold), the rest crossfades.
#   studio.lookSeq mode:remove frame:<frame>
#   studio.lookSeq mode:apply | on | off | clear | show
#   studio.lookSeq mode:set     (0.48.2) sequence from studio_lookseq.PENDING (look track)
# add/remove apply the sequence right away. off leaves the keys in place, the
# drivers then follow the active look again (qkLook, passes).

import traceback

import lx
import modo
from lxu.command import BasicCommand

import studio_config as SC
from qkCore import lookglide as GL
from qkCore import lookseq as LS

TAG_SEQ = SC.SEQ_TAG          # "QKSQ" on the studio folder: sequence as JSON
PENDING = []                  # 0.48.2: mode:set takes the sequence from here (look track)


def read(scene):
    st = SC.studio_item(scene)
    return LS.from_json(SC.read_tag(st, TAG_SEQ) if st is not None else "")


def write(scene, segs):
    st = SC.studio_item(scene, create=True)
    SC.set_tag(st, TAG_SEQ, LS.to_json(segs) if segs else "")
    return st


def used(scene):
    """True if the scene has a sequence (then link new drivers as well)."""
    st = SC.studio_item(scene)
    return bool(st is not None and SC.read_tag(st, TAG_SEQ))


def is_on(scene):
    st = SC.studio_item(scene)
    return bool(st is not None and SC.has_chan(st, SC.SEQ_CHAN)
                and int(SC.get_chan_soft(st, SC.SEQ_CHAN, 0) or 0))


def ensure_channels(st):
    """Channels on the studio folder (come with the package; else user channels)."""
    missing = [row for row in SC.STUDIO_CHANNELS if not SC.has_chan(st, row[0])]
    if not missing:
        return True
    SC.run_soft("select.item {%s} set" % st.id)
    for (name_, typ, default, mn, mx, username) in missing:
        SC.run_soft("channel.create %s %s useMin:true min:%f useMax:true max:%f "
                    "default:%f username:{%s}" % (name_, typ, mn, mx, float(default), username))
    return all(SC.has_chan(st, row[0]) for row in SC.STUDIO_CHANNELS)


def _fps(scene):
    try:
        return float(scene.fps) or 25.0
    except Exception:
        return 25.0


def _key(item, name, pts, fps, stepped=False):
    """Keys on a channel (new envelope): via ChannelWrite.Envelope and
    Keyframe.AddF/AddI -- 0.48.3 LIVE: inside a command Modo's Python channel
    (ch.envelope) yields no envelope even after set(key=True)."""
    it = item.internalItem
    scn = lx.object.Scene(it.Context())
    cw = lx.object.ChannelWrite(scn.Channels(lx.symbol.s_ACTIONLAYER_EDIT, 0.0))
    env = lx.object.Envelope(cw.Envelope(it, it.ChannelLookup(name)))
    env.Clear()
    key = lx.object.Keyframe(env.Enumerator())
    for f, v in pts:
        if stepped:
            key.AddI(float(f) / fps, int(v))
        else:
            key.AddF(float(f) / fps, float(v))
    env.SetInterpolation(lx.symbol.iENVv_INTERP_STEPPED if stepped else lx.symbol.iENVv_INTERP_LINEAR)
    return len(pts)


def _value_at(item, name, frame, fps):
    it = item.internalItem
    scn = lx.object.Scene(it.Context())
    rd = lx.object.ChannelRead(scn.Channels(None, float(frame) / fps))
    return rd.Double(it, it.ChannelLookup(name))


def write_keys(scene, st, segs):
    """Write the weight keys (linear; one per frame in a crossfade).
    Weights of looks without a slot in the sequence: keys removed, value 0."""
    fps = _fps(scene)
    ks = LS.keys(segs)
    n = 0
    for k, name in enumerate(SC.SEQ_W_CHANS):
        ch = st.channel(name)
        if ch is None:
            continue
        pts = ks.get(k)
        if not pts:
            ch.set(0.0)                    # TD set without key removes an envelope (test 2)
            continue
        n += _key(st, name, pts, fps)
    return n


# ---------------------------------------------------------------- Glide (0.48.4)
# The kit keys of a gliding light: tag QKGL on the rig {"anchor": frame,
# "chans": [...]} -- on the next apply (or off/clear) the kit reads
# the own values at the anchor (one frame before the first glide), removes its
# keys and writes anew. Keys the user set personally
# stay: a light with its own animation on these channels does not glide,
# it crossfades.
TAG_GLIDE = "QKGL"
HOLD_CHAN = "slSeqHold"
TAG_ORIGIN = "QKVO"           # on a version: ident of the original light (studio_looks.new_version)


def _rig_drivers(scene, rig):
    out = []
    d = SC.driver_for(scene, rig)
    if d is not None:
        out.append(d)
    try:
        import studio_osl as SO
        d = SC._by_tag(scene, rig, SO.TAG_HDRDRV)
        if d is not None:
            out.append(d)
    except Exception:
        pass
    return out


def restore_glides(scene):
    """Remove the kit glide keys, restore own values. Number of lights."""
    import json
    fps = _fps(scene)
    n = 0
    for r in SC.all_rigs(scene):
        text = SC.read_tag(r, TAG_GLIDE)
        if not text:
            continue
        try:
            d = json.loads(text)
        except ValueError:
            d = {}
        anchor = float(d.get("anchor", 0.0))
        for c in d.get("chans", []):
            ch = r.channel(c)
            if ch is None:
                continue
            try:
                v = _value_at(r, c, anchor, fps)
            except Exception:
                v = ch.get()
            ch.set(float(v))               # TD set without key: envelope gone, value stays
        ch = r.channel(HOLD_CHAN)
        if ch is not None:
            ch.set(0)
        SC.set_tag(r, TAG_GLIDE, "")
        n += 1
    return n


def _ensure_hold(rig):
    if SC.has_chan(rig, HOLD_CHAN):
        return True
    SC.run_soft("select.item {%s} set" % rig.id)
    SC.run_soft("channel.create %s integer useMin:true min:0 useMax:true max:2 default:0 "
                "username:{Sequence Hold}" % HOLD_CHAN)
    return SC.has_chan(rig, HOLD_CHAN)


def glide_lights(scene):
    """Lights for GL.plan: kind (type, for HDR with shape), original, looks,
    values and whether it may glide (orbiting, no own animation, HDR only
    with the OSL studio)."""
    import studio_bakescene as BS
    try:
        osl = bool(BS.osl_attached(scene))
    except Exception:
        osl = False
    out, notes = [], []
    for r in SC.all_rigs(scene):
        typ = SC.rig_type(r)
        kind = typ + ("/" + (SC.read_tag(r, SC.TAG_HDR_SHAPE) or "round") if typ == "kugel" else "")
        vals = {}
        animated = False
        for c in GL.GLIDE_CHANS + ("slUseKelvin",):
            ch = r.channel(c)
            if ch is None:
                continue
            if c != "slUseKelvin" and ch.isAnimated:
                animated = True
            try:
                vals[c] = float(ch.get())
            except Exception:
                pass
        ok = SC.place_mode(r) == "orbit" and not animated and (typ != "kugel" or osl)
        if not ok and typ == "kugel" and not osl:
            notes.append(r.name)
        try:
            mask = int(SC.get_chan_soft(r, "slLooks", -1))
        except (TypeError, ValueError):
            mask = -1
        out.append({"id": r.id, "kind": kind, "origin": SC.read_tag(r, TAG_ORIGIN) or None,
                    "mask": mask, "ok": ok, "values": vals})
    return out, notes


def write_glides(scene, segs):
    """Write the glide keys (after restore_glides). Returns the pairs."""
    import json
    if not any(s.trans == "glide" for s in segs):
        return []
    fps = _fps(scene)
    lights, notes = glide_lights(scene)
    ev, pairs = GL.plan(segs, lights, LS.EASES)
    if notes and any(s.trans == "glide" for s in segs):
        SC.log("Look sequence: HDR light(s) %s glide only with the OSL studio "
               "(studio.oslStudio mode:attach) -- they crossfade" % ", ".join(notes[:6]))
    for rid, plan in ev.items():
        r = modo.Scene().item(rid)
        if not _ensure_hold(r):
            SC.log("Look sequence: %s has no %s -- it crossfades" % (r.name, HOLD_CHAN))
            continue
        _key(r, HOLD_CHAN, plan["hold"], fps, stepped=True)
        for c, pts in plan["chans"].items():
            _key(r, c, pts, fps)
        SC.set_tag(r, TAG_GLIDE, json.dumps({"anchor": plan["anchor"], "chans": sorted(plan["chans"])},
                                            separators=(",", ":")))
        for d in _rig_drivers(scene, r):
            if SC.has_chan(d, "seqHold") and not SC.link_sources(d, "seqHold"):
                SC.link(r, HOLD_CHAN, d, "seqHold")
    names = dict((L["id"], modo.Scene().item(L["id"]).name) for L in lights)
    for k, a, b in pairs:
        SC.log("  glide at frame %g: %s -> %s" % (segs[k].start, names.get(a, a), names.get(b, b)))
    return pairs


def weights_now(scene):
    """0.48.6: look weights qkLW0..15 at the current frame (None without sequence)."""
    if not is_on(scene):
        return None
    st = SC.studio_item(scene)
    it = st.internalItem
    scn = lx.object.Scene(it.Context())
    rd = lx.object.ChannelRead(scn.Channels(None, lx.service.Selection().GetTime()))
    out = []
    for name in SC.SEQ_W_CHANS:
        try:
            out.append(rd.Double(it, it.ChannelLookup(name)))
        except Exception:
            out.append(0.0)
    return out


def rig_weight_now(rig, lws):
    """Weight of a light at the current frame (looks, glide hold)."""
    it = rig.internalItem
    scn = lx.object.Scene(it.Context())
    rd = lx.object.ChannelRead(scn.Channels(None, lx.service.Selection().GetTime()))

    def geti(name, d):
        try:
            return int(rd.Integer(it, it.ChannelLookup(name)))
        except Exception:
            return d
    return LS.light_weight(1, 0, geti("slLooks", -1), lws, geti(HOLD_CHAN, 0))


def drivers(scene):
    out = []
    for t in (SC.DRIVER_TYPE, SC.LOOK_DRIVER_TYPE):
        try:
            out += list(scene.iterItems(t))
        except Exception:
            pass
    return out


def link_all(scene, st=None):
    """Hook all drivers to qkLookSeq and the weights (missing links)."""
    st = st or SC.studio_item(scene)
    if st is None:
        return 0
    n = 0
    for d in drivers(scene):
        n += SC.link_seq(st, d)
    return n


def apply(scene, segs=None, quiet=False):
    """Apply the sequence: write keys, link drivers, switch on.
    Empty: off and keys removed."""
    import studio_bakescene as BS
    segs = read(scene) if segs is None else LS.normalize(segs)
    st = SC.studio_item(scene, create=True)
    if st is None:
        raise RuntimeError("no studio")
    if not ensure_channels(st):
        raise RuntimeError("look sequence channels missing on %s (restart Modo)" % st.name)
    write(scene, segs)
    bad = LS.unsupported(segs)
    if bad:
        SC.log("Look sequence: look id(s) %s above %d are not weighted (stay dark)"
               % (", ".join(map(str, bad)), LS.MAX_SEQ_LOOK))
    restore_glides(scene)                  # 0.48.4: restore own values, then replan
    nkeys = write_keys(scene, st, segs)
    if not segs:
        SC.set_chan_soft(st, SC.SEQ_CHAN, 0)
        SC.log("Look sequence cleared")
        return 0
    was_on = is_on(scene)
    nl = link_all(scene, st)
    SC.set_chan_soft(st, SC.SEQ_CHAN, 1)
    try:
        write_glides(scene, segs)
    except Exception as e:
        for l in traceback.format_exc().splitlines():
            SC.log("ERROR: " + l)
        SC.log("Look sequence: glide failed (%s) -- those lights crossfade" % e)
    if not was_on or nl:
        try:
            BS.bake_scene(scene)   # all looks as images (studio, backdrop), graph per look
        except Exception as e:
            SC.log("Look sequence: bake failed: %s" % e)
    if not quiet:
        show(scene, segs)
        SC.log("Look sequence on: %d segment(s), %d key(s), %d new link(s)" % (len(segs), nkeys, nl))
    return len(segs)


def show(scene, segs=None):
    import studio_looks as LK
    segs = read(scene) if segs is None else segs
    try:
        names = dict((lk.id, lk.name) for lk in LK.read_studio(scene).looks)
    except Exception:
        names = {}
    SC.log("Look sequence (%s): %d segment(s)" % ("on" if is_on(scene) else "off", len(segs)))
    for s in segs:
        SC.log("  frame %g: %s%s" % (s.start, names.get(s.look, "Look %d" % s.look),
                                    "" if s.trans == "cut" else
                                    " (fade %g frames, %s)" % (s.length, s.ease)))


class CmdLookSeq(BasicCommand):
    def __init__(self):
        super().__init__()
        self.dyna_Add("mode", lx.symbol.sTYPE_STRING)
        for name, typ in (("look", lx.symbol.sTYPE_STRING), ("frame", lx.symbol.sTYPE_FLOAT),
                          ("trans", lx.symbol.sTYPE_STRING), ("length", lx.symbol.sTYPE_FLOAT),
                          ("ease", lx.symbol.sTYPE_STRING)):
            self.dyna_Add(name, typ)
        for i in range(1, 6):
            self.basic_SetFlags(i, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def _str(self, i, default=""):
        return self.dyna_String(i, default).strip() if self.dyna_IsSet(i) else default

    def basic_Execute(self, msg, flags):
        try:
            import studio_looks as LK
            scene = modo.Scene()
            mode = (self.dyna_String(0, "") or "show").strip().lower()
            if mode == "show":
                show(scene)
                return
            if mode == "apply":
                apply(scene)
                return
            if mode in ("on", "off"):
                st = SC.studio_item(scene)
                if st is None or not SC.has_chan(st, SC.SEQ_CHAN):
                    SC.log("Look sequence: none in this scene")
                    return
                if mode == "on" and not read(scene):
                    SC.log("Look sequence: empty -- add looks first (mode:add)")
                    return
                if mode == "on":
                    apply(scene)               # 0.48.4: rewrite the glide keys
                    return
                restore_glides(scene)          # off: lights stand still again
                SC.set_chan_soft(st, SC.SEQ_CHAN, 0)
                SC.log("Look sequence off")
                return
            if mode == "clear":
                apply(scene, [])
                return
            if mode == "set":
                segs = []
                for d in PENDING:
                    try:
                        segs.append(LS.Segment(d["look"], d["start"], d.get("trans", "cut"),
                                               d.get("length", 0.0), d.get("ease", LS.DEFAULT_EASE)))
                    except (KeyError, TypeError, ValueError):
                        continue
                del PENDING[:]
                apply(scene, segs, quiet=True)
                return
            if not self.dyna_IsSet(2):
                SC.log("Look sequence: frame missing")
                return
            frame = float(self.dyna_Float(2, 0.0))
            segs = read(scene)
            if mode == "remove":
                apply(scene, LS.remove_at(segs, frame))
                return
            if mode != "add":
                SC.log("Look sequence: unknown mode %r (add, remove, apply, on, off, clear, show)" % mode)
                return
            studio = LK.read_studio(scene)
            lk = LK.find_look(studio, self._str(1))
            if lk is None:
                SC.log("Look sequence: no look %r" % self._str(1))
                return
            trans = (self._str(3, "cut") or "cut").lower()
            length = float(self.dyna_Float(4, 0.0)) if self.dyna_IsSet(4) else (
                round(_fps(scene)) if trans in ("fade", "glide") else 0.0)
            seg = LS.Segment(lk.id, frame, trans, length, (self._str(5, LS.DEFAULT_EASE) or "").lower())
            apply(scene, LS.add(segs, seg))
        except Exception as e:
            for l in traceback.format_exc().splitlines():
                SC.log("ERROR: " + l)
            SC.fail(msg, "studio.lookSeq failed", e)


lx.bless(CmdLookSeq, "studio.lookSeq")
