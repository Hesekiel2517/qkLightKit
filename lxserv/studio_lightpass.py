# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Light passes for the exact sketch (0.44.3.15, stage 3).

Leonard: "could you just add the new light onto the rendered image?"
and on the proposal "do it that way": while the kit's render view is on
(and ⊘ -> Exact Sketch With Light Passes), the kit switches on Octane's light
passes and gives every kit light its own light ID -- only where it shares
an ID with another light; Leonard's own lights keep
their IDs. The old values are written to a file first (crash-safe, like
studio_octgeo) and come back when the render view goes off or
the option is off. On pause ``octane.save`` writes the state with
the passes as linear EXR (live: 1-2 s at 1280 x 720, Octane stays
paused), the rest is qkCore.lightpass.

No lx.bless: imported by studio_octpaint/studio_markerlib.
"""

import json
import os
import tempfile
import time

import lx
import modo

import studio_config as SC

SAVED_FILE = "lightpass_saved.json"
EXR_NAME = "sketch_passes.exr"
SAVE_SET = (("oc_saveFormat", "EXR16bit"), ("oc_saveLayers", "MultiLayer"),
            ("oc_saveColorSpace", "Linear sRGB"), ("oc_saveCompression", "EXR_COMPRESSION_ZIP"),
            ("oc_saveForceToneMapping", 0))
ENSURE_EVERY_S = 3.0
OPTION_UV = "qkLight.exactSketch"
_OPT = {"on": False}                 # 0.44.4.19: optional, off (Leonard)
_ST = {"t": 0.0, "last": None, "changed_t": 0.0}


# ---------------------------------------------------------------- option
def option():
    try:
        if int(lx.eval("query scriptsysservice userValue.isDefined ? {%s}" % OPTION_UV)):
            return bool(int(lx.eval("user.value %s ?" % OPTION_UV)))
    except Exception:
        pass
    return bool(_OPT["on"])


CHROME_UV = "qkLight.sketchChrome"
_CHROME = {"on": True}


def chrome_option():
    """0.44.4.21 (Leonard: "actually I would prefer the preview always to start
    from a chrome surface"): the sketch shows the reflection as on chrome."""
    try:
        if int(lx.eval("query scriptsysservice userValue.isDefined ? {%s}" % CHROME_UV)):
            return bool(int(lx.eval("user.value %s ?" % CHROME_UV)))
    except Exception:
        pass
    return bool(_CHROME["on"])


def set_chrome_option(on):
    _CHROME["on"] = bool(on)
    try:
        if int(lx.eval("query scriptsysservice userValue.isDefined ? {%s}" % CHROME_UV)):
            lx.eval("user.value %s %d" % (CHROME_UV, 1 if on else 0))
    except Exception as e:
        SC.log("Sketch chrome option: %s" % e)
    return bool(on)


KEEP_UV = "qkLight.sketchKeepGradients"
_KEEP = {"on": True}


def keep_option():
    """0.44.4.21 (Leonard: "the lights sometimes have to be so strong that you no longer
    see anything in the preview ... I would like to always see the gradients clearly"):
    the sketch darkens the new part until its brightest part is just below white."""
    try:
        if int(lx.eval("query scriptsysservice userValue.isDefined ? {%s}" % KEEP_UV)):
            return bool(int(lx.eval("user.value %s ?" % KEEP_UV)))
    except Exception:
        pass
    return bool(_KEEP["on"])


def set_keep_option(on):
    _KEEP["on"] = bool(on)
    try:
        if int(lx.eval("query scriptsysservice userValue.isDefined ? {%s}" % KEEP_UV)):
            lx.eval("user.value %s %d" % (KEEP_UV, 1 if on else 0))
    except Exception as e:
        SC.log("Sketch keep-gradients option: %s" % e)
    return bool(on)


def set_option(on):
    _OPT["on"] = bool(on)
    try:
        if int(lx.eval("query scriptsysservice userValue.isDefined ? {%s}" % OPTION_UV)):
            lx.eval("user.value %s %d" % (OPTION_UV, 1 if on else 0))
    except Exception as e:
        SC.log("Exact sketch option: %s" % e)
    if not on:
        restore(modo.Scene())
    return bool(on)


# ---------------------------------------------------------------- saved values
def _saved_path():
    d = os.path.join(tempfile.gettempdir(), "qkLight")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        d = tempfile.gettempdir()
    return os.path.join(d, SAVED_FILE)


def exr_path():
    return os.path.join(os.path.dirname(_saved_path()), EXR_NAME)


def _scene_id(scene):
    import studio_octgeo as OG
    return OG._scene_id(scene)


def _saved_all():
    try:
        with open(_saved_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _saved_write(d):
    p = _saved_path()
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(d, f)
    os.replace(p + ".tmp", p)


def saved(scene):
    return _saved_all().get(_scene_id(scene))


def _set(item, name, value):
    import studio_octgeo as OG
    return OG._set(item, name, value)          # !!item.channel (also works from the Qt tick)


# ---------------------------------------------------------------- lights
LINK_TAG = "SLKM"     # studio_linking.TAG_LINK (avoids an import cycle)

def light_items(scene):
    """All lights with a light pass ID: [{"item", "id", "kit", "pid", "rig"}]."""
    kit = {}
    for rig in SC.all_rigs(scene):
        try:
            if SC.is_area_rig(rig):
                L = SC.area_light_for(scene, rig)
                if L is not None:
                    kit[L.id] = rig
        except Exception:
            continue
    out = []
    try:
        items = list(scene.items("light"))           # all light kinds (supertype)
    except Exception:
        items = list(scene.iterItems())
    for it in items:
        try:
            pid = int(it.channel("oc_lightPassId").get())
        except Exception:
            continue
        rig = kit.get(it.id)
        linked = rig is not None and bool(SC.read_tag(rig, LINK_TAG))
        # 0.45.3: linked kit lights keep their ID (otherwise the link breaks)
        out.append({"item": it, "id": it.id, "kit": rig is not None and not linked, "pid": pid,
                    "rig": rig, "linked": linked})
    return out


def _linked_ids(scene):
    return {L["id"] for L in light_items(scene) if L.get("linked")}


def plan(scene):
    """What to set for the exact sketch: {"lights": {item: pid},
    "render": {channel: value}, "rig_pid": {rig id: pid}, "unique": {rig id: bool}}."""
    from qkCore import lightpass as LPM
    lights = light_items(scene)
    ch, final, uniq = LPM.assign_ids([{"id": L["id"], "kit": L["kit"], "pid": L["pid"]} for L in lights])
    r = scene.renderItem
    want = {"oc_renderPasses": 1}
    for L in lights:
        if L["kit"] and uniq.get(L["id"]):
            want["oc_renderPassLight%d" % final[L["id"]]] = 1
    for n, v in SAVE_SET:
        want[n] = v
    rch = {}
    for n, v in want.items():
        try:
            cur = r.channel(n).get()
        except Exception:
            continue
        same = (abs(float(cur) - float(v)) < 1e-9) if isinstance(v, (int, float)) and not isinstance(cur, str) \
            else str(cur) == str(v)
        if not same:
            rch[n] = v
    rig_pid = {L["rig"].id: final[L["id"]] for L in lights if L["kit"]}
    unique = {L["rig"].id: bool(uniq.get(L["id"])) for L in lights if L["kit"]}
    return {"lights": ch, "render": rch, "rig_pid": rig_pid, "unique": unique, "items": lights}


def ready(scene):
    p = plan(scene)
    return not p["lights"] and not p["render"], p


# ---------------------------------------------------------------- switch on / restore
def ensure(scene, force=False):
    """Set passes and IDs if needed (Octane then re-renders). Only call
    while Octane is running -- when paused it would restart otherwise (live).
    Returns True if something was changed."""
    if not force and time.time() - _ST["t"] < ENSURE_EVERY_S:
        return False
    _ST["t"] = time.time()
    p = plan(scene)
    if not p["lights"] and not p["render"]:
        return False
    sid = _scene_id(scene)
    allsv = _saved_all()
    sv = allsv.get(sid) or {"render": {}, "lights": {}}
    r = scene.renderItem
    for n in p["render"]:
        if n not in sv["render"]:                      # remember only real originals
            try:
                sv["render"][n] = r.channel(n).get()
            except Exception:
                pass
    by_id = {L["id"]: L for L in p["items"]}
    for iid in p["lights"]:
        if iid not in sv["lights"] and iid in by_id:
            sv["lights"][iid] = by_id[iid]["pid"]
    import studio_octgeo as OG
    sv["_session"] = OG.SESSION                        # 0.45.0
    allsv[sid] = sv
    _saved_write(allsv)                                # save first, then change
    for iid, pid in p["lights"].items():
        if iid in by_id:
            _set(by_id[iid]["item"], "oc_lightPassId", int(pid))
    for n, v in p["render"].items():
        _set(r, n, v)
    _ST["changed_t"] = time.time()
    SC.log("Exact sketch: light passes on (%s)." % ", ".join(
        "%s → ID %d" % (by_id[i]["item"].name, pid) for i, pid in p["lights"].items()) if p["lights"]
        else "Exact sketch: light passes on.")
    return True


def restore(scene=None):
    """Restore the saved values (render item and light IDs). True if there was something."""
    scene = scene or modo.Scene()
    sid = _scene_id(scene)
    allsv = _saved_all()
    sv = allsv.get(sid)
    if not sv:
        return False
    r = scene.renderItem
    for n, v in (sv.get("render") or {}).items():
        try:
            if str(r.channel(n).get()) == str(v):
                continue
        except Exception:
            pass
        _set(r, n, v)
    linked = _linked_ids(scene)
    for iid, pid in (sv.get("lights") or {}).items():
        if iid in linked:
            continue                                  # Light Linking has taken over the ID
        try:
            it = scene.item(iid) if iid else None
        except Exception:
            it = None
        if it is not None:
            _set(it, "oc_lightPassId", int(pid))
    allsv.pop(sid, None)
    _saved_write(allsv)
    SC.log("Exact sketch: light passes and light IDs restored.")
    return True


def since_change():
    """Seconds since the last switch (Octane needs ~1-2 s until the
    passes are in the image)."""
    return time.time() - _ST.get("changed_t", 0.0)


# ---------------------------------------------------------------- save / read
def save_exr():
    """octane.save (state without re-rendering, live). Returns (path, seconds)."""
    p = exr_path()
    try:
        if os.path.exists(p):
            os.remove(p)
    except Exception:
        pass
    t = time.time()
    lx.eval('!!octane.save filename:"%s"' % p)
    return p, time.time() - t


def decode(path, pids):
    """(beauty (H, W, 3), {pid: (H, W, 3)}, header) -- only the needed channels.
    Also runs in its own thread (file + numpy only)."""
    import numpy as np
    from qkCore import exrpass as EP
    want = {"R", "G", "B"}
    for k in pids:
        want |= {"Light ID %d.%s" % (k, c) for c in "RGB"}
    ch, hdr = EP.read_exr_file(path, want)
    if not all(c in ch for c in "RGB"):
        raise ValueError("no beauty in the pass file")
    beauty = np.stack([ch["R"], ch["G"], ch["B"]], -1)
    L = {}
    for k in pids:
        n = "Light ID %d" % k
        if all(n + "." + c in ch for c in "RGB"):
            L[k] = np.stack([ch[n + ".R"], ch[n + ".G"], ch[n + ".B"]], -1)
    return beauty, L, hdr
