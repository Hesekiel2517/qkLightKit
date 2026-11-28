# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Builder (0.43.2): the one place that creates, rebuilds, copies and
deletes the parts of a studio light.

A light consists of
    rig        locator with package qkLight (all values, model tag QKL1)
  fixtures only (Softbox, Strip, Octa, Spot):
    area       area light as a child of the rig (+ light material)
    driver     driver qkLight.areaDriver (rig -> light, render camera)
    spotdist   Octane spotlight distribution (spot only)
    layer/clip lamp image on the light material (lamps or flags)
    target     target locator (target on)
    cards      flag cards in front of the product (meshes with QKFC)

reconcile() brings the parts in line with the rig's kind and values and
is idempotent; delete/duplicate/convert all go through here. No module
except this one (and studio_config, which supplies the building blocks) creates
or deletes parts. Nothing is registered here (lx.bless), so that the
command modules may import it.
"""

import studio_config as SC
from qkCore import arealight as AL
from qkCore import placement as PL
from qkCore import vec
from qkModel import pose as MP

TAG_CARD = "QKFC"
COPY_TAGS = (SC.TAG_MODEL, SC.TAG_FLAGS, SC.TAG_SCRIMPLANE, "SLKI", SC.TAG_LASTAREA,
             "SLKM",                                      # 0.46.0: Light Linking (studio_linking.TAG_LINK)
             "QKHS",                                      # 0.46.2: shape of the HDR light
             "QKOP",                                      # 0.49.0: OSL spot character (studio_oslspot)
             "QKPP",                                      # 0.54.0: OSL fixture, preset (studio_oslpanel)
             "QKPT")                                      # 0.51.0: painted strokes (studio_strokes)
OCTANE_LIGHT_CHANS = ("oc_lightPassId", "oc_castShadows", "oc_visibleOnSpecular",
                      "oc_general_visibility", "oc_doubleSided", "oc_analyticLight", "oc_octaneLight")


class Parts(object):
    __slots__ = ("rig", "area", "material", "driver", "spotdist", "layer", "clip", "target", "cards", "xlats",
                 "osl")

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))
        if self.cards is None:
            self.cards = []
        if self.xlats is None:
            self.xlats = []
        if self.osl is None:
            self.osl = []

    def items(self, with_rig=True):
        """All items except the clip (that needs clip.delete)."""
        out = [self.material, self.area, self.driver, self.spotdist, self.layer, self.target]
        out += list(self.cards) + [x for x in self.xlats if x is not None]      # 0.45.1
        out += list(self.osl)                                                    # 0.49.0
        if with_rig:
            out.append(self.rig)
        return [it for it in out if it is not None]


def cards_by_light(scene):
    """{rig ident: [Mesh]} of the flag cards (one pass over the meshes)."""
    import json
    out = {}
    for m in scene.iterItems("mesh"):
        raw = SC.read_tag(m, TAG_CARD)
        if not raw:
            continue
        try:
            light = json.loads(raw).get("light")
        except Exception:
            continue
        out.setdefault(light, []).append(m)
    return out


def parts(scene, rig, cards=None):
    cards = cards_by_light(scene) if cards is None else cards
    area = SC.area_light_for(scene, rig)
    return Parts(rig=rig, area=area, material=SC.light_material(area) if area is not None else None,
                 driver=SC.driver_for(scene, rig), spotdist=SC.spot_dist_for(scene, rig),
                 layer=SC.scrim_layer(scene, rig), clip=SC.scrim_clip(scene, rig),
                 target=SC.target_of(scene, rig), cards=cards.get(rig.id, []),
                 xlats=SC.spot_xlats(scene, rig), osl=_osl_parts(scene, rig))


def _osl_parts(scene, rig):
    """0.49.0: parts of the OSL spot (node, projection, value nodes);
    0.54.0: plus those of the OSL fixture."""
    out = []
    if SC.read_tag(rig, "QKON"):
        try:
            import studio_oslspot as OSS
            out += OSS.parts_of(scene, rig)
        except Exception as e:
            SC.log("OSL spot parts: %s" % e)
    if SC.read_tag(rig, "QKPN"):
        try:
            import studio_oslpanel as OPS
            out += OPS.parts_of(scene, rig)
        except Exception as e:
            SC.log("OSL panel parts: %s" % e)
    return out


def _forget(rig, *tags):
    for t in tags:
        SC.set_tag(rig, t, "")


# ---------------------------------------------------------------------------
# Delete
# ---------------------------------------------------------------------------

def delete(scene, rigs):
    """Delete lights with all their parts: one item.delete for the items,
    clip.delete for the lamp image clips (never scene.removeItems)."""
    try:                                             # 0.43.9: release adopted originals
        import studio_adopt as AD
        AD.release(scene, [r.id for r in rigs])
    except Exception as e:
        SC.log("delete: releasing adopted lights: %s" % e)
    cards = cards_by_light(scene)
    ids, clips = [], []
    for rig in rigs:
        p = parts(scene, rig, cards)
        ids += [it.id for it in p.items()]
        if p.clip is not None:
            clips.append(p.clip)
    SC._delete(ids)
    SC.delete_clips(clips)
    SC.drop_empty_texgroups(scene)
    return len(ids) + len(clips)


def _drop_area_parts(scene, rig, keep_cards=True):
    """Delete the fixture parts of a rig (conversion into an HDR light)."""
    p = parts(scene, rig)
    ids = [it.id for it in (p.material, p.area, p.driver, p.spotdist, p.layer, p.target) if it is not None]
    ids += [x.id for x in p.xlats if x is not None]                              # 0.45.1
    ids += [x.id for x in p.osl]                                                 # 0.49.0
    SC.set_tag(rig, "QKON", "")
    SC.set_tag(rig, "QKPN", "")                                                  # 0.54.0
    if not keep_cards:
        ids += [m.id for m in p.cards]
    SC._delete(ids)
    if p.clip is not None:
        SC.delete_clips([p.clip])
    SC.drop_empty_texgroups(scene)
    _forget(rig, SC.TAG_LIGHT, SC.TAG_DRV, SC.TAG_DIST, SC.TAG_SCRIM, SC.TAG_SCRIMCLIP, SC.TAG_TARGET, SC.TAG_XLAT)
    SC.set_chan_soft(rig, "slTgOn", 0)
    for kind, chans in (("translation", ("pos.X", "pos.Y", "pos.Z")), ("rotation", ("rot.X", "rot.Y", "rot.Z"))):
        x = SC._xform(rig, kind)
        for c in chans:
            SC.set_chan_soft(x, c, 0.0)


# ---------------------------------------------------------------------------
# Reconcile
# ---------------------------------------------------------------------------

def reconcile(scene, rig):
    """Adapt the parts to the rig's kind and values. Returns the list of
    changes (empty = everything was already right)."""
    done = []
    t = SC.rig_type(rig)
    p = parts(scene, rig)
    if not AL.is_area(t):
        if p.area is not None or p.driver is not None or p.target is not None:
            _drop_area_parts(scene, rig)
            done.append("area parts removed")
        return done
    if p.area is None:
        SC.make_area(scene, rig, t, SC._world_pos(rig))
        done.append("area light")
        p = parts(scene, rig)
    elif p.driver is None:
        if SC.make_driver(scene, rig, p.area) is not None:
            done.append("driver")
    SC.set_area_shape(scene, rig, t)                # shape, spot distribution on/off
    if SC.ensure_driver_links(scene, rig) is False and p.driver is not None:
        done.append("driver links?")
    if SC.target_on(rig):
        if p.target is None:
            SC.set_chan_soft(rig, "slTgOn", 0)      # target lost: the light stays where the channels say
            if SC.place_mode(rig) == "target":
                SC.set_chan_soft(rig, "slPlaceMode", 0)
            done.append("target lost")
        else:
            SC.ensure_target_links(scene, rig)
    if SC.place_mode(rig) == "free":
        SC.ensure_free_links(scene, rig)            # 0.43.5: the rig belongs to the gizmo
    if SC.card_active(rig) or p.layer is not None:
        SC.push_scrim(scene, rig)
    return done


# ---------------------------------------------------------------------------
# Placing and aiming (0.43.5): Orbit / Target / Free, without a jump
# ---------------------------------------------------------------------------

def light_pose(scene, rig):
    """Placement of the fixture in the world (pose), as currently rendered."""
    light = SC.area_light_for(scene, rig)
    if light is None:
        return None
    pos, x, y, z = SC.world_frame(light)
    return MP.Pose(pos, x, y, z)


def _card_dist(scene, rig):
    """Distance the size (angle) refers to."""
    aim = SC.target_aim(scene, rig)
    if aim is not None:
        return max(0.01, aim[2])
    return max(0.01, SC._f(rig, "slDistance", 1.0))


def place_free(scene, rig, pose, dist, cur=None):
    """Put the rig into Free mode: fixture exactly at pose (world), dist = reference
    of the size (angle). 0.43.9: also for adopt (pose of a foreign light)."""
    pl, roll = MP.from_pose(pose, "free", dist=dist)
    if (cur if cur is not None else SC.place_mode(rig)) == "target":
        SC.disable_target(scene, rig)               # target object gone, pivot links released
    SC.set_chan_soft(rig, "slPlaceMode", 2)
    SC.set_chan_soft(rig, "slTgOn", 0)
    SC.set_chan_soft(rig, "slPinStrength", 0.0)
    for ch, v in (("slAzimuth", pl.az), ("slElevation", pl.el), ("slDistance", dist),
                  ("slRotation", roll), ("slAimYaw", 0.0), ("slAimPitch", 0.0)):
        SC.set_chan_soft(rig, ch, float(v))
    SC.ensure_free_links(scene, rig)
    SC.set_rig_frame(rig, pose.pos, (-pl.el, pl.az, 0.0))


def free_aim(scene, rig, az, el):
    """0.44.3: move a fixture in Free mode from the Dome View. It orbits around
    its reference point (distance slDistance in front of it) to the direction az/el --
    as the map shows it -- and keeps looking at that point; the
    rotation about its own axis stays. Returns False if the fixture is missing."""
    pose = light_pose(scene, rig)
    if pose is None:
        return False
    dist = _card_dist(scene, rig)
    aim = vec.add(pose.pos, vec.scale(pose.forward, dist))
    az0, el0 = PL.az_el_from_dir(pose.z)
    _yaw, _pitch, roll = MP.offset_from_frame(MP.base_frame(az0, el0), pose.x, pose.y, pose.z)
    x, y, z = MP.frame_with_offset(az, el, 0.0, 0.0, roll)
    place_free(scene, rig, MP.Pose(vec.add(aim, vec.scale(z, dist)), x, y, z), dist, "free")
    return True


def free_dist(scene, rig, factor):
    """0.44.3: move a fixture in Free mode closer to its reference point or further away
    (wheel Alt, Alt+drag in the Dome View): position on the line to the point times
    factor, orientation unchanged, the reference distance of the size grows with it (as
    with Orbit the angle stays)."""
    pose = light_pose(scene, rig)
    if pose is None:
        return False
    dist = _card_dist(scene, rig)
    f = max(0.02 / dist, min(50.0 / dist, float(factor)))
    aim = vec.add(pose.pos, vec.scale(pose.forward, dist))
    pos = vec.add(aim, vec.scale(vec.sub(pose.pos, aim), f))
    place_free(scene, rig, MP.Pose(pos, pose.x, pose.y, pose.z), dist * f, "free")
    return True


def set_mode(scene, rig, mode):
    """Switch mode; the fixture stays where it is and keeps pointing in
    the same direction. Returns True if something changed.

    orbit -> target  target at the pivot (aim offset stays)
    target -> orbit  pivot at the target, the target object is deleted
    -> free          rig to the fixture, orientation into the rig; aim offset 0
    free -> orbit    pivot at distance slDistance in front of the fixture
    free -> target   target at the same place"""
    if mode not in SC.PLACE_MODES:
        raise ValueError("unknown placement mode %r" % (mode,))
    if not SC.is_area_rig(rig):
        if mode != "orbit":
            raise RuntimeError("Only area lights can stand free or aim at a target.")
        return False
    cur = SC.place_mode(rig)
    if cur == mode:
        return False
    if cur == "orbit" and mode == "target":
        SC.enable_target(scene, rig)
        return True
    if cur == "target" and mode == "orbit":
        SC.disable_target(scene, rig)
        return True

    pose = light_pose(scene, rig)
    if pose is None:
        raise RuntimeError("%s has no area light." % rig.name)
    dist = _card_dist(scene, rig)
    if mode == "free":
        place_free(scene, rig, pose, dist, cur)
        return True

    # from Free: pivot or target at distance dist in front of the fixture
    pl, roll = MP.from_pose(pose, "orbit", dist=dist)
    SC.set_chan_soft(rig, "slPlaceMode", 0)
    for ch, v in (("slAzimuth", pl.az), ("slElevation", pl.el), ("slDistance", pl.dist),
                  ("slRotation", roll), ("slAimYaw", pl.aim_yaw), ("slAimPitch", pl.aim_pitch)):
        SC.set_chan_soft(rig, ch, float(v))
    SC.set_rig_frame(rig, pl.pivot, (-pl.el, pl.az, 0.0))
    SC.set_driver_outputs(scene, rig, SC.FREE_OUTS, True)
    if mode == "target":
        SC.enable_target(scene, rig, at=(pl.pivot, pose.pos))
    return True


# ---------------------------------------------------------------------------
# Copy
# ---------------------------------------------------------------------------

def capture(scene, rig):
    """0.46.0: everything a copy needs, as a dict (JSON-compatible) --
    basis for duplicate and the light sets (qkModel.lightset)."""
    t = SC.rig_type(rig)
    cap = {"type": t, "name": rig.name, "chans": {}, "tags": {}, "octane": {},
           "pivot": [float(v) for v in SC._world_pos(rig)], "target": None, "free_rot": None}
    for name in [c[0] for c in SC.RIG_CHANNELS]:
        v = SC.get_chan_soft(rig, name, None)
        if v is not None:
            cap["chans"][name] = v
    for tag in COPY_TAGS:
        v = SC.read_tag(rig, tag)
        if v:
            cap["tags"][tag] = v
    if AL.is_area(t):
        L0 = SC.area_light_for(scene, rig)
        if L0 is not None:
            for c in OCTANE_LIGHT_CHANS:
                v = SC.get_chan_soft(L0, c, None)
                if v is not None:
                    cap["octane"][c] = v
        if SC.target_on(rig):
            tg = SC.target_of(scene, rig)
            if tg is not None:
                cap["target"] = [float(v) for v in SC._world_pos(tg)]
        if SC.place_mode(rig) == "free":
            r0 = SC._xform(rig, "rotation")
            cap["free_rot"] = [float(SC.get_chan_soft(r0, c, 0.0) or 0.0) for c in ("rot.X", "rot.Y", "rot.Z")]
    return cap


def restore(scene, cap, name=None):
    """0.46.0: build a light from a capture. Returns the new rig."""
    n = SC.next_light_number(scene)
    t = cap.get("type") or "softbox"
    base = "Light" if t == "kugel" else t.capitalize()
    nm = name or "%s_%02d" % (base, n)
    new, _pkg = SC.make_rig(scene, nm)
    SC.set_tag(new, SC.TAG_ORDER, n)
    for k, v in (cap.get("chans") or {}).items():
        if v is not None:
            SC.set_chan_soft(new, k, v)
    for tag, v in (cap.get("tags") or {}).items():
        if v:
            SC.set_tag(new, tag, v)
    if AL.is_area(t):
        SC.set_chan_soft(new, "slTgOn", 0)
        SC.make_area(scene, new, t, tuple(cap.get("pivot") or (0.0, 0.0, 0.0)))
        L1 = SC.area_light_for(scene, new)
        if L1 is not None:
            for c, v in (cap.get("octane") or {}).items():
                SC.set_chan_soft(L1, c, v)
        if cap.get("target") is not None:
            ch = cap.get("chans") or {}
            lp = [float(ch.get("slLP" + a, 0.0) or 0.0) for a in "XYZ"]
            tgt = SC.enable_target(scene, new)
            SC.set_pos_soft(tgt, cap["target"])
            SC.set_light_pos(new, lp)
            SC.ensure_target_links(scene, new)
        reconcile(scene, new)
        if cap.get("free_rot") is not None:            # 0.43.5: take the rig's placement along
            r1 = SC._xform(new, "rotation")
            SC.set_chan_soft(r1, "order", "zxy")
            for c, v in zip(("rot.X", "rot.Y", "rot.Z"), cap["free_rot"]):
                SC.set_chan_soft(r1, c, float(v))
        if t == "spot":
            SC.push_spot(scene, new)
            if (cap.get("tags") or {}).get("QKOP"):      # 0.49.0: take the OSL spot along
                try:
                    import studio_oslspot as OSS
                    OSS.attach(scene, new)
                except Exception as e:
                    SC.log("OSL spot copy: %s" % e)
    return new


def duplicate(scene, rig):
    """Exact copy at the same place: all channels (incl. pin, target placement),
    model tag (lamps, flags, scrim plane), intent. A target gets its
    own target at the same place. Returns the new rig.
    0.46.0: via capture/restore (like the light sets)."""
    return restore(scene, capture(scene, rig))


# ---------------------------------------------------------------------------
# Convert (in place: the rig stays, with name, order, tags)
# ---------------------------------------------------------------------------

def convert(scene, rig, to_type):
    """HDR light <-> fixture or one fixture kind into another. The rig
    stays the same item; direction, size, colour, lamps, flags, group,
    solo/mute stay. Returns the rig."""
    area_now = SC.is_area_rig(rig)
    to_area = AL.is_area(to_type)
    if area_now and to_area:
        before = SC.rig_type(rig)
        SC.set_chan_soft(rig, "slType", AL.type_index(to_type))
        st = SC._f(rig, "slStretch", 1.0)
        new_st = SC.area_stretch_for(before, to_type, st)
        if abs(new_st - st) > 1e-6:
            SC.set_chan_soft(rig, "slStretch", new_st)
        reconcile(scene, rig)
        if to_type == "spot":
            if not SC.target_on(rig):
                _spot_target(scene, rig)
            SC.push_spot(scene, rig)
        return rig
    if not area_now and not to_area:
        return rig
    eff = SC.effective_values(scene, rig)
    C, R = SC.canvas_frame(scene)
    if area_now:
        light = SC.area_light_for(scene, rig)
        try:
            az, el = PL.az_el_from_dir(vec.sub(SC._world_pos(light), C))
        except Exception:
            az, el = eff["az"], eff["el"]
        SC.set_tag(rig, SC.TAG_LASTAREA, SC.rig_type(rig))
        _drop_area_parts(scene, rig)
        SC.set_chan_soft(rig, "slPlaceMode", 0)    # HDR lights always orbit
        SC.set_chan_soft(rig, "slType", AL.type_index("kugel"))
        SC.set_chan_soft(rig, "slSize", max(0.5, eff["size"] * 0.5))
        SC.set_chan_soft(rig, "slAzimuth", az)
        SC.set_chan_soft(rig, "slElevation", el)
        return rig
    az, el = eff["az"], eff["el"]
    dist = AL.default_distance(C, PL.dir_from_az_el(az, el), C, R)
    last = SC.read_tag(rig, SC.TAG_LASTAREA) or "softbox"
    st = SC._f(rig, "slStretch", 1.0)
    new_st = SC.area_stretch_for(last, to_type, st)         # Strip -> HDR -> Softbox: back to softbox format
    if abs(new_st - st) > 1e-6:
        SC.set_chan_soft(rig, "slStretch", new_st)
    SC.set_chan_soft(rig, "slAzimuth", az)
    SC.set_chan_soft(rig, "slElevation", el)
    SC.set_chan_soft(rig, "slDistance", dist)
    SC.set_chan_soft(rig, "slSize", min(170.0, eff["size"] * 2.0))
    SC.set_chan_soft(rig, "slTgOn", 0)
    SC.set_chan_soft(rig, "slPlaceMode", 0)
    SC.make_area(scene, rig, to_type, C)
    reconcile(scene, rig)
    if to_type == "spot":
        _spot_target(scene, rig)
        SC.push_spot(scene, rig)
    return rig


def _spot_target(scene, rig):
    try:
        set_mode(scene, rig, "target")              # from Free without a jump (0.43.5)
    except Exception as e:
        SC.log("Target for %s not created: %s" % (rig.name, e))
