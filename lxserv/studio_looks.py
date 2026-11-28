# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_looks.py
#
# 0.43.6 Looks (Plan 4.7): a look is a selection of lights.
#   look list        tag QKS1 on the folder "qkLight Studio" ({"qkl":1,"studio":{"looks":[...]}})
#   active look      channel qkLook (id) on the same folder -- can be stored per motif
#                    via Modo's pass system (only this channel and cameraIndex)
#   membership       channel slLooks on the rig: bit k = look id k, -1 = all looks
# Fixtures are switched by the area driver (radiance 0 outside the look), HDR
# lights are baked by studio_bakescene per look into their own image, weighted by
# qkLight.lookDriver.
#
# NO server (no lx.bless): commands in studio_lookcmds.py.

import json

import modo

import studio_config as SC
from qkModel import codec
from qkModel import studio as MS
from qkModel.fields import Issues
from qkModel.light import MAX_LOOK_ID, looks_from_mask, looks_mask

TAG_STUDIO = codec.TAG_STUDIO        # "QKS1"


# ---------------------------------------------------------------------------
# Read / write
# ---------------------------------------------------------------------------
def read_studio(scene, issues=None):
    """Studio model with look list and active look (evaluated, follows the pass)."""
    issues = Issues() if issues is None else issues
    st = SC.studio_item(scene)
    text = SC.read_tag(st, TAG_STUDIO) if st is not None else ""
    if text:
        studio, _bd, _i = codec.studio_from_tag(text, issues)
    else:
        studio = MS.Studio()
    active = SC.active_look_id(scene)
    if studio.look(active) is None:
        if text:
            issues.add("studio", "active look %d does not exist" % active)
        active = studio.looks[0].id
    studio.active_look = active
    return studio


def write_studio(scene, studio):
    st = SC.studio_item(scene, create=True)
    d = {"qkl": codec.SCHEMA, "studio": {"looks": [lk.to_dict() for lk in studio.looks]}}
    SC.set_tag(st, TAG_STUDIO, json.dumps(d, separators=(",", ":"), sort_keys=True))
    return st


def looks_of(rig):
    try:
        return looks_from_mask(int(SC.get_chan_soft(rig, "slLooks", -1)))
    except (TypeError, ValueError):
        return "all"


def set_looks_of(rig, looks):
    return SC.set_chan_soft(rig, "slLooks", looks_mask(looks))


def set_active(scene, look_id):
    """Set the active look. With an active pass whose group contains qkLook,
    the value lands in the pass (Modo rule) -- that is 'assign look to motif'."""
    st = SC.studio_item(scene, create=True)
    return SC.set_chan_soft(st, SC.LOOK_CHAN, int(look_id))


def materialize_all(scene, studio):
    """Pin lights with 'all looks' (-1, lights from before 0.43.6) to the
    existing looks -- so that a new look starts empty."""
    m = looks_mask([lk.id for lk in studio.looks])
    n = 0
    for r in SC.all_rigs(scene):
        if looks_of(r) == "all":
            SC.set_chan_soft(r, "slLooks", m)
            n += 1
    return n


def unique_name(studio, name, default="Look"):
    base = (name or "").strip() or default
    names = set(lk.name for lk in studio.looks)
    if base not in names:
        return base
    k = 2
    while "%s %d" % (base, k) in names:
        k += 1
    return "%s %d" % (base, k)


def find_look(studio, ident):
    """Look by id (number) or name."""
    if ident is None or ident == "":
        return studio.look(studio.active_look)
    try:
        lk = studio.look(int(ident))
        if lk is not None:
            return lk
    except (TypeError, ValueError):
        pass
    for lk in studio.looks:
        if lk.name == str(ident):
            return lk
    return None


# ---------------------------------------------------------------------------
# Edit
# ---------------------------------------------------------------------------
def new_look(scene, name, copy_from=None, activate=True):
    """Create a new look: empty or as a copy of copy_from (id). Returns the id."""
    studio = read_studio(scene)
    src = None
    if copy_from is not None:
        src = find_look(studio, copy_from)
        if src is None:
            raise LookupError("No look %r." % (copy_from,))
    materialize_all(scene, studio)
    new_id = studio.add_look(unique_name(studio, name, (src.name + " copy") if src else "Look"))
    if src is not None:
        for r in SC.all_rigs(scene):
            if SC.in_look(r, src.id):
                lk = looks_of(r)
                set_looks_of(r, sorted(set(lk) | {new_id}))
    write_studio(scene, studio)
    if activate:
        set_active(scene, new_id)
    return new_id


def version_name(studio, src_name):
    """Next free version name: 'Main' -> 'Main v2', 'Main v2' -> 'Main v3'."""
    import re
    m = re.match(r"^(.*?) v(\d+)$", src_name or "")
    base, k = (m.group(1), int(m.group(2)) + 1) if m else ((src_name or "Look"), 2)
    names = set(lk.name for lk in studio.looks)
    while "%s v%d" % (base, k) in names:
        k += 1
    return "%s v%d" % (base, k)


def new_version(scene, ident=None, name=None, activate=True, duplicate=None):
    """0.46.0 light sets (Leonard: "versions" = own lights): new look
    with a COPY of every light from look ident. The copies belong only
    to the new version, the originals stay where they were -- so one version
    does not change the other. Returns (new id, [(original, copy), ...])."""
    studio = read_studio(scene)
    src = find_look(studio, ident)
    if src is None:
        raise LookupError("No look %r." % (ident,))
    members = [r for r in SC.all_rigs(scene) if SC.in_look(r, src.id)]
    if not members:
        raise ValueError("Look '%s' has no lights to copy." % src.name)
    materialize_all(scene, studio)
    nm = (name or "").strip()
    new_id = studio.add_look(unique_name(studio, nm) if nm else version_name(studio, src.name))
    write_studio(scene, studio)
    if duplicate is None:
        import studio_build as B
        duplicate = B.duplicate
    pairs = []
    for r in members:
        n = duplicate(scene, r)
        set_looks_of(n, [new_id])
        # 0.48.4: remember the original (gliding pairs versions), chain back to the first
        SC.set_tag(n, "QKVO", SC.read_tag(r, "QKVO") or r.id)
        SC.set_tag(n, "QKGL", "")                 # glide keys of the original do not belong to the copy
        pairs.append((r, n))
    if activate:
        set_active(scene, new_id)
    return new_id, pairs


def rename_look(scene, ident, name):
    studio = read_studio(scene)
    lk = find_look(studio, ident)
    if lk is None:
        raise LookupError("No look %r." % (ident,))
    others = [x.name for x in studio.looks if x.id != lk.id]
    name = (name or "").strip()
    if not name:
        raise ValueError("A look needs a name.")
    if name in others:
        raise ValueError("A look named '%s' exists already." % name)
    lk.set("name", name)
    write_studio(scene, studio)
    return lk.id


def remove_look(scene, ident):
    """Delete a look (not the last one). Returns the names of the lights
    that are then in no look any more (they stay, but are off)."""
    studio = read_studio(scene)
    lk = find_look(studio, ident)
    if lk is None:
        raise LookupError("No look %r." % (ident,))
    was_active = studio.active_look == lk.id
    nxt = studio.remove_look(lk.id)
    orphans = []
    for r in SC.all_rigs(scene):
        cur = looks_of(r)
        if cur == "all":
            continue
        if lk.id in cur:
            cur = [i for i in cur if i != lk.id]
            set_looks_of(r, cur)
        if not cur:
            orphans.append(r.name)
    write_studio(scene, studio)
    try:                                             # 0.43.9: gates of adopted originals
        import studio_adopt as AD
        AD.look_removed(scene, lk.id)
    except Exception as e:
        SC.log("Look removed: adopt gates %s" % e)
    if was_active:
        set_active(scene, nxt)
    return orphans


def set_member(scene, rig, ident, state):
    """Add a light to a look (state True) or remove it."""
    studio = read_studio(scene)
    lk = find_look(studio, ident)
    if lk is None:
        raise LookupError("No look %r." % (ident,))
    cur = looks_of(rig)
    if cur == "all":
        cur = [x.id for x in studio.looks]
    cur = set(cur)
    if state:
        cur.add(lk.id)
    else:
        cur.discard(lk.id)
    set_looks_of(rig, sorted(cur))
    return lk.id


# ---------------------------------------------------------------------------
# Passes: assign a look to the active motif
# ---------------------------------------------------------------------------
def active_pass(scene):
    """(pass group, pass) of the active pass or (None, None)."""
    try:
        groups = list(scene.items("group"))
    except Exception:
        groups = []
    for g in groups:
        try:
            if str(g.readTag("GTYP") if g.hasTag("GTYP") else "") != "render":
                continue
            rpg = modo.item.RenderPassGroup(g)
            for p in rpg.passes:
                if p.active:
                    return rpg, p
        except Exception:
            continue
    return None, None


def _group_has(rpg, item, chan):
    try:
        for c in rpg.groupChannels:
            if c.item.id == item.id and c.name == chan:
                return True
    except Exception:
        pass
    return False


def find_pass(scene, ident):
    """(pass group, pass) by id or name, otherwise (None, None)."""
    for rpg in pass_groups(scene):
        for p in rpg.passes:
            if p.id == ident or p.name == ident:
                return rpg, p
    return None, None


def _now():
    import lx
    try:
        return lx.service.Selection().GetTime()
    except Exception:
        return 0.0


def _write_pass(st, pass_name, look_id):
    """Write qkLook directly into a (possibly inactive) pass (TD with
    action name; live 0.44.4: the active pass stays as it is)."""
    st.channel(SC.LOOK_CHAN).set(int(look_id), _now(), False, pass_name)


def apply_edits():
    """Commit pending channel changes into the active pass -- otherwise
    the pass only reads correctly after the next pass switch (live 0.44.4)."""
    import lx
    try:
        lx.eval("!edit.apply")
    except Exception:
        pass


def assign_to_pass(scene, look_id=None, pass_ident=None):
    """Store a look in a pass -- in the active one (pass_ident None) or in
    any one, without switching it on (0.44.4). If qkLook is newly added
    to the pass group, all other passes of the group get the look they
    showed until then entered explicitly (a pass without its own value
    would otherwise show the base look but could not be told apart from it).
    Returns the name of the pass."""
    if pass_ident is None:
        rpg, p = active_pass(scene)
        if p is None:
            raise RuntimeError("No pass is active. Activate the motif's pass first.")
    else:
        rpg, p = find_pass(scene, pass_ident)
        if p is None:
            raise LookupError("No pass %r." % (pass_ident,))
    studio = read_studio(scene)
    lk = find_look(studio, look_id)
    if lk is None:
        raise LookupError("No look %r." % (look_id,))
    st = SC.studio_item(scene, create=True)
    if not _group_has(rpg, st, SC.LOOK_CHAN):
        keep = SC.active_look_id(scene)            # not in the group yet: the base value everywhere
        rpg.addChannel(SC.LOOK_CHAN, st)
        for q in rpg.passes:
            if q.id != p.id:
                _write_pass(st, q.name, keep)
    if p.active:
        set_active(scene, lk.id)
        apply_edits()
    else:
        _write_pass(st, p.name, lk.id)
    return p.name


# ---------------------------------------------------------------------------
# Motifs (0.44.4: table in the Light Mixer)
# ---------------------------------------------------------------------------
def pass_groups(scene):
    """All render pass groups (modo.item.RenderPassGroup)."""
    out = []
    try:
        groups = list(scene.items("group"))
    except Exception:
        groups = []
    for g in groups:
        try:
            if g.hasTag("GTYP") and g.readTag("GTYP") == "render":
                out.append(modo.item.RenderPassGroup(g))
        except Exception:
            continue
    return out


def current_group(scene):
    """Group of the active pass, otherwise Modo's current pass group, otherwise the first."""
    groups = pass_groups(scene)
    if not groups:
        return None
    for g in groups:
        try:
            if any(p.active for p in g.passes):
                return g
        except Exception:
            continue
    try:
        cur = lx_eval_soft("group.current ? pass")
        for g in groups:
            if g.id == cur:
                return g
    except Exception:
        pass
    return groups[0]


def lx_eval_soft(cmd):
    import lx
    try:
        return lx.eval(cmd)
    except Exception:
        return None


def _pass_value(scene, pass_name, item, chan):
    """Stored value of a channel in a pass, without switching it on
    (live 0.44.4: Scene.Channels(<pass name>, t) returns the pass's values)."""
    import lx
    try:
        it = lx.object.Item(item)
        idx = it.ChannelLookup(chan)
        try:
            t = lx.service.Selection().GetTime()
        except Exception:
            t = 0.0
        rd = lx.object.ChannelRead(lx.object.Scene(it.Context()).Channels(pass_name, t))
        return int(rd.Integer(it, idx))
    except Exception:
        return None


def motives(scene, group=None):
    """Passes of a group with camera and look: {"group", "group_id", "active",
    "passes": [{id, name, active, camera, look, look_name, own_look}]}.
    own_look = qkLook is in the group (otherwise the current look applies in the pass)."""
    rpg = group or current_group(scene)
    if rpg is None:
        return {"group": None, "group_id": None, "active": None, "passes": []}
    studio = read_studio(scene)
    names = dict((lk.id, lk.name) for lk in studio.looks)
    cams = SC.render_cameras(scene)
    st = SC.studio_item(scene)
    own = st is not None and _group_has(rpg, st, SC.LOOK_CHAN)
    try:
        r = scene.renderItem
    except Exception:
        r = None
    try:
        ci_now = int(r.channel("cameraIndex").get()) if r is not None else None
    except Exception:
        ci_now = None
    own_cam = r is not None and _group_has(rpg, r, "cameraIndex")
    out, active = [], None
    for p in rpg.passes:
        on = bool(p.active)
        if on:                                   # active pass: evaluated (also with pending changes)
            ci = ci_now
            lk = studio.active_look
        else:
            # channel not in the group: the pass renders with the base value
            ci = _pass_value(scene, p.name, r, "cameraIndex") if own_cam else ci_now
            lk = _pass_value(scene, p.name, st, SC.LOOK_CHAN) if (st is not None and own) else None
            if lk is None:
                lk = studio.active_look
        cam = cams[ci].name if ci is not None and 0 <= ci < len(cams) and cams[ci] is not None else None
        if on:
            active = p.id
        out.append({"id": p.id, "name": p.name, "active": on, "camera": cam, "look": lk,
                    "look_name": names.get(lk, "?"), "own_look": bool(own)})
    return {"group": rpg.name, "group_id": rpg.id, "active": active, "passes": out}


def activate_pass(scene, pass_id, on=True):
    """Pass on (on) or off; with the pass's group as the current group
    (layer.active needs it, live 0.43.9). pass_id None + on False: all off."""
    import lx
    for rpg in pass_groups(scene):
        for p in rpg.passes:
            if pass_id is None:
                if p.active and not on:
                    lx.eval("!group.current {%s} pass" % rpg.id)
                    lx.eval("!layer.active {%s} active:0 type:pass" % p.id)
                continue
            if p.id == pass_id or p.name == pass_id:
                lx.eval("!group.current {%s} pass" % rpg.id)
                lx.eval("!layer.active {%s} active:%d type:pass" % (p.id, 1 if on else 0))
                return p.name
    if pass_id is not None:
        raise LookupError("No pass %r." % (pass_id,))
    return None


def describe(scene):
    """Short description for commands and AI: looks, active look, lights per look."""
    studio = read_studio(scene)
    rigs = SC.all_rigs(scene)
    out = {"active": studio.active_look, "looks": []}
    for lk in studio.looks:
        out["looks"].append({"id": lk.id, "name": lk.name,
                             "lights": [r.name for r in rigs if SC.in_look(r, lk.id)]})
    _rpg, p = active_pass(scene)
    out["pass"] = p.name if p is not None else None
    return out


__all__ = ["read_studio", "write_studio", "looks_of", "set_looks_of", "set_active",
           "materialize_all", "new_look", "rename_look", "remove_look", "set_member",
           "assign_to_pass", "active_pass", "describe", "MAX_LOOK_ID",
           "pass_groups", "current_group", "motives", "activate_pass", "find_pass", "apply_edits"]
