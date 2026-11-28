# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_adopt.py
#
# 0.43.9 AI-0 part 3 (Plan, decision 13): take over foreign area lights as
# kit lights ("adopt"), route 1:
#   * copy as a kit light in Free mode: position, orientation, size, intensity,
#     colour, Octane channels (light pass ID ...) as on the original; the copy
#     belongs only to the target look.
#   * The original gets a look driver (qkLight.lookDriver with mask):
#     0.43.9.1 on its render switch (render: off in the target look, else
#     default; it stays visible in the viewport). LIVE Quira: a gate only on
#     radiance leaves the original's black emitter surface in reflections
#     -- it hides the copy at the same spot (reflector 31 instead of
#     37 %). If render is set by a pass/link: visible, then radiance.
#     Otherwise the original stays unchanged.
#   * unadopt (or deleting the copy) removes the driver again.
#   * 0.43.10 exclude/include: only switch a foreign light off in looks,
#     without a copy (the same gate; adopt then keeps using it).
# Tags: QKAD on the original (JSON copy, gate, radiance, look, off = looks in
# which the original is off), QKAO on the copy.
# NOT a server (no lx.bless).

import json

import lx
import modo

import studio_config as SC
import studio_looks as LK
from qkCore import arealight as AL
from qkCore import placement as PL
from qkCore import vec
from qkModel import light as LM

# Octane channels of the area light that are texture inputs (value 0.0) -- do not copy (LIVE 0.43.9)
OC_TEXTURE_INPUTS = ("oc_distribution", "oc_medium", "oc_emitterMaterial", "oc_barnDoorsMaterial")
TAG_ADOPT = "QKAD"
TAG_ORIGIN = "QKAO"
TAG_GATE_CHAN = "QKAG"       # on the gate: render | visible | radiance (0.43.9.1)
ROLE_GATE = "adoptgate"


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------
def _alive(scene, ident):
    if not ident:
        return None
    try:
        return scene.item(ident)
    except Exception:
        return None


def _light_material(item):
    try:
        for ch in item.children():
            if ch.type == "lightMaterial":
                return ch
    except Exception:
        pass
    return None


def frame(item):
    """(pos, x, y, z, sx, sy): world placement with normalised axes (right-handed,
    the light shines along -z) and the scale of the axes x, y."""
    pos, x, y, z = SC.world_frame(item)
    sx, sy = vec.length(x), vec.length(y)
    z = vec.norm(z)
    x = vec.norm(vec.sub(x, vec.scale(z, vec.dot(x, z))))
    y = vec.cross(z, x)
    return pos, x, y, z, sx, sy


def state(scene, item):
    """dict of the adoption state on the original or None. A marker without
    a living driver counts as done (driver deleted)."""
    raw = SC.read_tag(item, TAG_ADOPT)
    if not raw:
        return None
    try:
        d = json.loads(raw)
    except Exception:
        return None
    if _alive(scene, d.get("gate")) is None:
        return None
    return d


def _pass_groups_with(scene, item, chan):
    out = []
    for g in scene.items("group"):
        try:
            if not (g.hasTag("GTYP") and g.readTag("GTYP") == "render"):
                continue
            for c in modo.item.RenderPassGroup(g).groupChannels:
                if c.item.id == item.id and c.name == chan:
                    out.append(g.name)
                    break
        except Exception:
            continue
    return out


def _chan_free(scene, item, chan):
    """None if the channel is free for a gate, otherwise the reason."""
    if SC.link_sources(item, chan):
        return "the %s of %s is driven by a link" % (chan, item.name)
    try:
        if item.channel(chan).isAnimated:
            return "the %s of %s is animated" % (chan, item.name)
    except Exception:
        pass
    grp = _pass_groups_with(scene, item, chan)
    if grp:
        return "the %s of %s is a channel of the render pass group %s" % (chan, item.name, ", ".join(grp))
    return None


GATE_CHANS = ("render", "visible")      # 0.43.9.1: switches that Octane respects (LIVE Quira)


def gate_channel(scene, item):
    """(channel, note) for the gate: render (preferred), visible or
    radiance; (None, reason) if none is free."""
    whys = []
    for ch in GATE_CHANS:
        why = _chan_free(scene, item, ch)
        if why is None:
            v = str(SC.get_chan_soft(item, ch, "default")).lower()
            if v in ("off", "alloff"):
                return None, "%s is not rendered (%s %s)" % (item.name, ch, v)
            return ch, (None if ch == "render" else "gate on %s (%s)" % (ch, "; ".join(whys)))
        whys.append(why)
    why_r = _chan_free(scene, item, "radiance")
    if why_r is None:
        return "radiance", ("gate on radiance (%s) -- the dark card of the original can still show "
                            "in reflections" % "; ".join(whys))
    return None, "%s; %s -- the kit cannot gate it" % ("; ".join(whys), why_r)


def check(scene, item):
    """None = adoptable, otherwise the reason (in English, for the AI)."""
    if item is None:
        return "No such light."
    if item.type != "areaLight":
        return "Only area lights can be adopted (%s is a %s)." % (item.name, item.type)
    if SC.read_tag(item, SC.TAG_ROLE):
        return "%s belongs to the kit already." % item.name
    st = state(scene, item)
    if st is not None:
        cp = _alive(scene, st.get("copy"))
        if cp is not None:
            return "%s is adopted already (copy %s)." % (item.name, cp.name)
        return None                    # 0.43.10: only off in looks -- adopt uses the same gate
    chan, why = gate_channel(scene, item)
    if chan is None:
        return why[0].upper() + why[1:] + "."
    return None


def off_looks(st):
    """Looks in which the original is off (0.43.10 'off'; older markers: 'look')."""
    if not st:
        return []
    off = st.get("off")
    if off is None:
        off = [st["look"]] if st.get("look") is not None else []
    return sorted(set(int(x) for x in off))


def read_light(scene, item):
    """Values of the original: pos, x, y, z, width, height (world), radiance,
    color, shape, octane {channel: value}."""
    import studio_build as B
    pos, x, y, z, sx, sy = frame(item)
    w = float(SC.get_chan_soft(item, "width", 1.0) or 0.0) * sx
    h = float(SC.get_chan_soft(item, "height", 1.0) or 0.0) * sy
    col = (1.0, 1.0, 1.0)
    m = _light_material(item)
    if m is not None:
        col = tuple(max(0.0, float(SC.get_chan_soft(m, "lightCol." + a, 1.0) or 0.0)) for a in "RGB")
    oc, notes = {}, []
    try:
        names = [item.internalItem.ChannelName(i) for i in range(item.internalItem.ChannelCount())]
    except Exception:
        names = list(B.OCTANE_LIGHT_CHANS)
    for c in names:
        if not c.startswith("oc_"):
            continue
        if c in OC_TEXTURE_INPUTS:
            if SC.link_sources(item, c):
                notes.append("%s has an Octane texture on %s -- not copied" % (item.name, c))
            continue
        v = SC.get_chan_soft(item, c, None)
        if isinstance(v, (int, float, str)):
            oc[c] = v
    if m is not None and any(SC.link_sources(m, "lightCol." + a) for a in "RGB"):
        notes.append("%s has a texture on its light colour -- only the base colour is copied" % item.name)
    return {"pos": pos, "x": x, "y": y, "z": z, "width": w, "height": h,
            "radiance": float(SC.get_chan_soft(item, "radiance", 0.0) or 0.0), "color": col,
            "shape": str(SC.get_chan_soft(item, "shape", "rectangle") or "rectangle"), "octane": oc,
            "notes": notes}


def kit_values(v, ref_point):
    """Kit values (qkCore.arealight.adopt_values) for the values v of an original."""
    return AL.adopt_values(v["pos"], v["z"], v["width"], v["height"], v["radiance"], v["color"],
                           v["shape"], ref_point)


def _resolve_look(scene, look):
    studio = LK.read_studio(scene)
    if look is None:
        return SC.active_look_id(scene)
    lk = LK.find_look(studio, look)
    if lk is None:
        raise LookupError("No look %r." % (look,))
    return int(lk.id)


# ---------------------------------------------------------------------------
# Adopting / releasing
# ---------------------------------------------------------------------------
VIS_OFF = 2.0           # render/visible: 2 = off (float link -> integer channel, LIVE)


def _make_gate(scene, item, look_id, radiance, chan="render"):
    """Look driver on the original. chan render/visible: weight = 2 (off) only
    in look look_id, else 0 (default). chan radiance: weight = radiance except
    in look look_id."""
    st = SC.studio_item(scene, create=True)
    d = scene.addItem(SC.LOOK_DRIVER_TYPE)
    d.name = "SLK_AdoptGate_%s" % item.name
    SC.set_tag(d, SC.TAG_ROLE, ROLE_GATE)
    SC.set_tag(d, TAG_GATE_CHAN, chan)
    if not SC.has_chan(d, "mask"):
        SC._delete([d.id])
        raise RuntimeError("The look driver has no 'mask' input yet -- restart Modo once after "
                           "installing kit 0.43.9.")
    if chan in GATE_CHANS:
        SC.set_chan_soft(d, "mask", int(1 << int(look_id)))
        SC.set_chan_soft(d, "gain", VIS_OFF)
    else:
        SC.set_chan_soft(d, "mask", int(LM.all_but(look_id)))
        SC.set_chan_soft(d, "gain", float(radiance))
    if st is None or not SC.link_driver_look(scene, d):
        SC._delete([d.id])
        raise RuntimeError("Could not connect the gate to the active look (studio folder).")
    if not SC.link(d, "weight", item, chan):
        SC._delete([d.id])
        raise RuntimeError("Could not connect the gate to the %s of %s." % (chan, item.name))
    return d


def _set_gate_looks(gate, chan, looks, radiance):
    """Set the gate so the original is off in exactly the looks looks."""
    bits = LM.looks_mask(list(looks)) if looks else 0
    if chan in GATE_CHANS:
        SC.set_chan_soft(gate, "mask", int(bits))
        SC.set_chan_soft(gate, "gain", VIS_OFF if bits else 0.0)    # mask 0 would mean "only lookId"
    else:
        allm = (1 << (LM.MAX_LOOK_ID + 1)) - 1
        SC.set_chan_soft(gate, "mask", int(allm & ~bits))
        SC.set_chan_soft(gate, "gain", float(radiance))


def _write_state(item, d):
    SC.set_tag(item, TAG_ADOPT, json.dumps(d))


def adopt(scene, item, look=None, name=None):
    """Adopt the foreign area light item as a kit light (Free) into the look
    look (id, name; None = active look). Returns (rig, notes)."""
    import studio_build as B
    from qkModel import pose as MP
    why = check(scene, item)
    if why:
        raise RuntimeError(why)
    look_id = _resolve_look(scene, look)
    v = read_light(scene, item)
    st = state(scene, item)
    prev_off = None
    if st is not None:                 # 0.43.10: already off in looks (exclude) -> keep using the gate
        v["radiance"] = float(st.get("radiance", v["radiance"]))
        chan, gnote, vis0 = st.get("chan", "render"), None, st.get("value")
        gate = _alive(scene, st.get("gate"))
        prev_off = off_looks(st)
        _set_gate_looks(gate, chan, sorted(set(prev_off) | {look_id}), v["radiance"])
    k = kit_values(v, tuple(SC.product_centre(scene)))
    if st is None:
        chan, gnote = gate_channel(scene, item)
        vis0 = str(SC.get_chan_soft(item, chan, "default")) if chan in GATE_CHANS else None
        gate = _make_gate(scene, item, look_id, v["radiance"], chan)
    if gnote:
        k["notes"].append(gnote)
    rig = None
    try:
        fwd = vec.scale(v["z"], -1.0)
        D = vec.scale(fwd, -1.0)                      # kit direction: from the pivot to the lamp
        az, el = PL.az_el_from_dir(D)
        piv = vec.add(v["pos"], vec.scale(fwd, k["dist"]))
        before = set(r.id for r in SC.all_rigs(scene))
        lx.eval("studio.addLight type:%s azimuth:%r elevation:%r pivotX:%r pivotY:%r pivotZ:%r "
                "distance:%r" % (k["type"], az, el, piv[0], piv[1], piv[2], k["dist"]))
        scene = modo.Scene()
        new = [r for r in SC.all_rigs(scene) if r.id not in before]
        if not new:
            raise RuntimeError("No kit light was created (see the event log).")
        rig = new[0]
        rig.name = str(name) if name else "%s_kit" % item.name
        LK.set_looks_of(rig, [look_id])
        for ch, val in (("slSize", k["size"]), ("slStretch", k["stretch"]),
                        ("slIntensity", k["intensity"]), ("slUseKelvin", 0),
                        ("slTintR", k["tint"][0]), ("slTintG", k["tint"][1]), ("slTintB", k["tint"][2])):
            SC.set_chan_soft(rig, ch, val)           # driver inputs (no command: no error dialog)
        B.place_free(scene, rig, MP.Pose(v["pos"], v["x"], v["y"], v["z"]), k["dist"])
        L1 = SC.area_light_for(scene, rig)
        if L1 is not None:
            for c, val in v["octane"].items():
                SC.set_chan_soft(L1, c, val)
        SC.set_tag(rig, TAG_ORIGIN, item.id)
        _write_state(item, {"copy": rig.id, "gate": gate.id, "look": look_id,
                            "off": sorted(set(prev_off or []) | {look_id}),
                            "chan": chan, "radiance": v["radiance"], "value": vis0})
        SC.sync_intensities(scene)
    except Exception:
        if prev_off is not None:       # gate already belonged to it: only reset it
            try:
                _set_gate_looks(gate, chan, prev_off, v["radiance"])
                if rig is not None:
                    B.delete(scene, [rig])
            except Exception as e:
                SC.log("adopt: cleanup after an error: %s" % e)
            raise
        ids = [gate.id] + ([rig.id] if rig is not None else [])
        try:
            SC.unlink(gate, "weight", item, chan)
            if chan in GATE_CHANS:
                lx.eval("!item.channel %s %s item:%s" % (chan, vis0, item.id))
            if rig is not None:
                B.delete(scene, [rig])
                ids = [gate.id]
            SC._delete(ids)
        except Exception as e:
            SC.log("adopt: cleanup after an error: %s" % e)
        raise
    SC.log("Adopted %s as %s (look %d, %s)" % (item.name, rig.name, look_id, k["type"]))
    return rig, k["notes"] + v["notes"]


def unadopt(scene, item, delete_copy=True):
    """Remove the driver from the original (radiance as before); delete the
    copy (delete_copy). Returns True if there was something to do."""
    import studio_build as B
    raw = SC.read_tag(item, TAG_ADOPT)
    if not raw:
        return False
    try:
        d = json.loads(raw)
    except Exception:
        d = {}
    SC.clear_tag(item, TAG_ADOPT)                    # first: deleting the copy calls release()
    chan = d.get("chan", "radiance")
    gate = _alive(scene, d.get("gate"))
    if gate is not None:
        SC.unlink(gate, "weight", item, chan)
        SC._delete([gate.id])
    if chan in GATE_CHANS:
        # removing a link can leave the last evaluated value in place (facts)
        try:
            lx.eval("!item.channel %s %s item:%s" % (chan, d.get("value", d.get("visible", "default")), item.id))
        except Exception as e:
            SC.log("unadopt %s: %s %s" % (item.name, chan, e))
    elif "radiance" in d:
        try:
            if abs(float(SC.get_chan_soft(item, "radiance", 0.0) or 0.0) - float(d["radiance"])) > 1e-9:
                SC.set_chan_soft(item, "radiance", float(d["radiance"]))
        except Exception as e:
            SC.log("unadopt %s: radiance %s" % (item.name, e))
    cp = _alive(scene, d.get("copy"))
    if delete_copy and cp is not None:
        B.delete(modo.Scene(), [cp])
    elif cp is not None:
        SC.clear_tag(cp, TAG_ORIGIN)
    SC.log("Unadopted %s" % item.name)
    return True


def release(scene, rig_ids):
    """Before deleting kit lights: release the originals whose copy is
    among them (driver removed). Returns the count."""
    ids = set(rig_ids)
    n = 0
    for it in scene.iterItems("areaLight"):
        raw = SC.read_tag(it, TAG_ADOPT)
        if not raw:
            continue
        try:
            d = json.loads(raw)
            if d.get("copy") in ids:
                rest = [l for l in off_looks(d) if l != d.get("look")]
                gate = _alive(scene, d.get("gate"))
                if rest and gate is not None:      # 0.43.10: it stays off in other looks
                    _set_gate_looks(gate, d.get("chan", "render"), rest, d.get("radiance", 0.0))
                    d.update({"copy": None, "look": None, "off": rest})
                    _write_state(it, d)
                    n += 1
                else:
                    n += bool(unadopt(scene, it, delete_copy=False))
        except Exception as e:
            SC.log("release %s: %s" % (it.name, e))
    return n


def look_removed(scene, look_id):
    """Look deleted: the gates turn their originals back on for this look id
    (a new look may get the id)."""
    n = 0
    for d in SC.find_by_role(scene, ROLE_GATE, first=False) or []:
        try:
            m = int(SC.get_chan_soft(d, "mask", 0) or 0)
            if SC.read_tag(d, TAG_GATE_CHAN) in GATE_CHANS:
                # switch gate (mask = looks in which the original is off)
                if not (m >> int(look_id)) & 1:
                    continue
                m &= ~(1 << int(look_id))
                SC.set_chan_soft(d, "mask", m)
                if m == 0:
                    SC.set_chan_soft(d, "gain", 0.0)       # mask 0 would mean "only lookId" -> never off again
                n += 1
            elif m > 0 and not (m >> int(look_id)) & 1:
                SC.set_chan_soft(d, "mask", m | (1 << int(look_id)))
                n += 1
        except Exception as e:
            SC.log("look_removed %s: %s" % (d.name, e))
    for it in _gated_lights(scene):                  # 0.43.10: update the markers
        st = state(scene, it)
        off = off_looks(st)
        if int(look_id) in off:
            st["off"] = [l for l in off if l != int(look_id)]
            if st.get("look") == int(look_id):
                st["look"] = None
            _write_state(it, st)
    return n


def _gated_lights(scene):
    """Foreign lights with a kit gate (adopt or exclude)."""
    out = []
    for it in scene.items():
        try:
            if it.hasTag(TAG_ADOPT) and SC.read_tag(it, TAG_ADOPT):
                out.append(it)
        except Exception:
            continue
    return out


def check_exclude(scene, item):
    """None = can be switched off in looks, otherwise the reason."""
    if item is None:
        return "No such light."
    if SC.read_tag(item, SC.TAG_ROLE):
        return "%s belongs to the kit -- set the looks of the kit light instead." % item.name
    if not SC.has_chan(item, "radiance"):
        return "%s is not a light (%s)." % (item.name, item.type)
    if state(scene, item) is not None:
        return None
    chan, why = gate_channel(scene, item)
    return None if chan else why[0].upper() + why[1:] + "."


def exclude(scene, item, looks):
    """0.43.10: switch a foreign light off in the looks looks (ids/names)
    without adopting it -- the same gate as adopt (render switch). Returns the
    look ids in which it is now off."""
    why = check_exclude(scene, item)
    if why:
        raise RuntimeError(why)
    ids = sorted(set(_resolve_look(scene, l) for l in looks))
    if not ids:
        raise ValueError("No look given.")
    st = state(scene, item)
    if st is not None:
        gate = _alive(scene, st.get("gate"))
        off = sorted(set(off_looks(st)) | set(ids))
        _set_gate_looks(gate, st.get("chan", "render"), off, st.get("radiance", 0.0))
        st["off"] = off
        _write_state(item, st)
        return off
    chan, _why = gate_channel(scene, item)
    rad = float(SC.get_chan_soft(item, "radiance", 0.0) or 0.0)
    vis0 = str(SC.get_chan_soft(item, chan, "default")) if chan in GATE_CHANS else None
    gate = _make_gate(scene, item, ids[0], rad, chan)
    _set_gate_looks(gate, chan, ids, rad)
    _write_state(item, {"copy": None, "gate": gate.id, "look": None, "off": ids, "chan": chan,
                        "radiance": rad, "value": vis0})
    SC.log("%s is off in look(s) %s (%s gate)" % (item.name, ids, chan))
    return ids


def include(scene, item, looks):
    """Counterpart of exclude: back on in the looks looks. Returns the looks
    in which it is still off afterwards; with none left the gate goes away."""
    st = state(scene, item)
    if st is None:
        return []
    ids = set(_resolve_look(scene, l) for l in looks)
    cp = _alive(scene, st.get("copy"))
    if cp is not None and st.get("look") in ids:
        raise RuntimeError("%s has its kit copy %s in look %s -- unadopt it instead."
                           % (item.name, cp.name, st.get("look")))
    off = [l for l in off_looks(st) if l not in ids]
    if not off:
        unadopt(scene, item, delete_copy=False)
        return []
    _set_gate_looks(_alive(scene, st.get("gate")), st.get("chan", "render"), off, st.get("radiance", 0.0))
    st["off"] = off
    _write_state(item, st)
    return off


def adopted(scene):
    """List of dicts original, copy, look of the adopted lights."""
    out = []
    for it in _gated_lights(scene):
        st = state(scene, it)
        if st is None:
            continue
        cp = _alive(scene, st.get("copy"))
        out.append({"original": it.name, "original_id": it.id, "look": st.get("look"),
                    "copy": cp.name if cp is not None else None, "copy_id": st.get("copy"),
                    "off_in_looks": off_looks(st)})
    return out
