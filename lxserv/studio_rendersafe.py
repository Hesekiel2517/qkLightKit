#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_rendersafe.py  --  0.45.0 (Plan 0.45: "render settings safely
# restored", "Octane self-test")
#
# Render settings: in three places the kit changes render settings
# temporarily and remembers the old values in a file before it
# changes them:
#   * geometry from Octane (studio_octgeo, info passes, resolution)
#   * light passes of the exact sketch (studio_lightpass, passes + light IDs)
#   * AI test render (studio_ai.render_preview, resolution, samples, save format)
# Until now leftovers (after a crash, a scene switch mid-run
# or with the render view closed) were only restored when the render view ran
# again in exactly this scene. Now the pin watcher checks on every
# scene switch (and the render view when switched on), and
# studio.restoreRender restores everything by hand.
#
# Octane self-test: once per session (render view on) or via
# studio.octaneCheck -- are the Octane commands, node types, channels of the
# render item, the camera and the fixtures there that the kit uses? If
# something is missing (Octane update), the kit says which feature is affected
# instead of stopping later with an unclear error (or a dialog).
# Only checks, creates nothing.
#   studio.restoreRender           restore all leftovers of the current scene
#   studio.octaneCheck             self-test, result in the Event Log

import json
import os
import tempfile
import time

import lx
import lxu.command
import modo

import studio_config as SC

INDEX_FILE = "rendersafe_ai.json"       # open AI test renders: {scene: [folder]}
CHECK_EVERY_S = 30.0                     # same scene: check at most this often


# ---------------------------------------------------------------- AI test render (index)
def _index_path():
    d = os.path.join(tempfile.gettempdir(), "qkLight")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        d = tempfile.gettempdir()
    return os.path.join(d, INDEX_FILE)


def _index():
    try:
        with open(_index_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _index_write(d):
    p = _index_path()
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f)
    os.replace(tmp, p)


def _sid(scene):
    import studio_octgeo as OG
    return OG._scene_id(scene)


def note_ai(scene, folder):
    """studio_ai.render_preview: values are remembered (file in the folder), about to be changed."""
    try:
        d = _index()
        _AI_SESSION.add(_sid(scene))
        lst = d.setdefault(_sid(scene), [])
        if folder not in lst:
            lst.append(folder)
        _index_write(d)
    except Exception as e:
        SC.log("Render settings (index): %s" % e)


def clear_ai(scene, folder):
    try:
        d = _index()
        lst = [f for f in d.get(_sid(scene), []) if f != folder]
        if lst:
            d[_sid(scene)] = lst
        else:
            d.pop(_sid(scene), None)
        _index_write(d)
    except Exception as e:
        SC.log("Render settings (index): %s" % e)


# ---------------------------------------------------------------- leftovers
def _render_view_uses_passes():
    """The render view is running and wants the light passes (then they stay)."""
    try:
        import qkCore
        import studio_lightpass as LPS
        c = getattr(qkCore, "_qkl_octpaint", None)
        return bool(c is not None and c.active and LPS.option())
    except Exception:
        return False


def pending(scene=None):
    """[(owner, description)] of the leftovers of this scene."""
    scene = scene or modo.Scene()
    out = []
    try:
        import studio_octgeo as OG
        if OG._saved_all().get(_sid(scene)):
            out.append(("geometry", "info passes / resolution of the geometry step"
                        + (" (running)" if OG.busy() else "")))
    except Exception:
        pass
    try:
        import studio_lightpass as LPS
        if LPS.saved(scene):
            out.append(("lightpass", "light passes and light IDs of the exact sketch"
                        + (" (in use)" if _render_view_uses_passes() else "")))
    except Exception:
        pass
    for folder in _index().get(_sid(scene), []):
        out.append(("ai", "test render settings (%s)" % os.path.basename(folder.rstrip("/")) or folder))
    return out


def restore(scene=None, force=False, why=""):
    """Restore leftovers. Running ones (geometry step, light passes of the
    running render view) only with force. Returns [description] of what was done."""
    scene = scene or modo.Scene()
    done = []
    try:
        import studio_octgeo as OG
        if OG._saved_all().get(_sid(scene)):
            if OG.busy() and force:
                OG.reset()
            if not OG.busy() and OG.restore(scene):
                done.append("geometry passes")
    except Exception as e:
        SC.log("Render settings (geometry): %s" % e)
    try:
        import studio_lightpass as LPS
        if LPS.saved(scene) and (force or not _render_view_uses_passes()):
            if LPS.restore(scene):
                done.append("light passes")
    except Exception as e:
        SC.log("Render settings (light passes): %s" % e)
    for folder in list(_index().get(_sid(scene), [])):
        try:
            import studio_ai as AI
            if AI.restore_render_settings(scene, folder):
                done.append("test render")
        except Exception as e:
            SC.log("Render settings (test render): %s" % e)
        clear_ai(scene, folder)
    if done:
        SC.log("Render settings restored%s: %s." % ((" (%s)" % why) if why else "", ", ".join(done)))
    return done


def _keep_entry(sid, entry, session):
    """Entry from an earlier session: an unsaved scene ("Untitled_2")
    no longer exists after a restart -- a new one with the same name would
    otherwise get foreign values. Saved scenes (path) keep their entry."""
    if isinstance(entry, dict) and entry.get("_session") == session:
        return True
    return os.sep in str(sid) or "/" in str(sid)


def purge_stale():
    """Once per session: drop entries of unsaved scenes from earlier sessions."""
    dropped = []
    try:
        import studio_octgeo as OG
        import studio_lightpass as LPS
        for mod in (OG, LPS):
            d = mod._saved_all()
            keep = {k: v for k, v in d.items() if _keep_entry(k, v, OG.SESSION)}
            if len(keep) != len(d):
                dropped += sorted(set(d) - set(keep))
                mod._saved_write(keep)
        d = _index()
        keep = {k: v for k, v in d.items() if os.sep in k or "/" in k or k in _AI_SESSION}
        if len(keep) != len(d):
            dropped += sorted(set(d) - set(keep))
            _index_write(keep)
    except Exception as e:
        SC.log("Render settings (old entries): %s" % e)
    if dropped:
        SC.log("Render settings: dropped notes of unsaved scenes from an earlier session (%s)."
               % ", ".join(sorted(set(dropped))))
    return dropped


_AI_SESSION = set()          # scenes for which a test render was remembered in this session
_SEEN = {"sid": None, "t": 0.0, "purged": False}


def check(scene=None, why="scene switch"):
    """On the tick (pin watcher) and when the render view is switched on: new scene
    or not seen for long -> restore leftovers. Cheap when there is nothing."""
    try:
        scene = scene or modo.Scene()
        if not _SEEN["purged"]:
            _SEEN["purged"] = True
            purge_stale()
        sid = _sid(scene)
        now = time.time()
        if sid == _SEEN["sid"] and now - _SEEN["t"] < CHECK_EVERY_S:
            return []
        _SEEN.update(sid=sid, t=now)
        if not pending(scene):
            return []
        return restore(scene, why=why)
    except Exception as e:
        SC.log("Render settings: %s" % e)
        return []


# ---------------------------------------------------------------- Octane self-test
# (what, what for) -- name in the kit code, feature that fails without it
COMMANDS = (
    ("octane.getRenderStatus", "render view: sketch, pause/resume"),
    ("octane.pause", "sketch while dragging"),
    ("octane.resume", "sketch while dragging"),
    ("octane.refresh", "render view after changes while paused"),
    ("octane.save", "geometry of large models, light passes"),
    ("octane.renderAndSave", "AI test render, Render All Motives"),
    ("octane.rayCast", "clicks in the render view"),
    ("octane.getRenderBuffer", "render view image buffer"),
    ("octane.materialMacro", "Octane materials of flags and backdrop"),
)
ITEM_TYPES = (
    ("material.octaneRenderer", "Octane materials (flags, backdrop, studio)"),
    ("cmOctaneImage", "light textures (gradients, lamps, HDR studio)"),
    ("cmOctaneFloattexture", "looks (light weights per look)"),
    ("cmOctaneAddtexture", "looks (sum of HDR studios)"),
    ("cmOctaneRgbSpectrum", "light colours"),
    ("cmOctaneUniversalmat", "flags and scrims"),
    ("cmOctaneDiffusemat", "flags and backdrop"),
    ("cmOctaneTransformValue", "environment rotation"),
    ("cmOctaneSphericalProj", "environment projection"),
    ("cmOctaneSpotlightTexture", "spot lights (cone)"),
    ("cmOctaneTextureemission", "studio emission"),
)
RENDER_CHANNELS = (
    ("oc_renderPasses", "geometry, light passes, test render"),
    ("oc_renderPassPosition", "geometry of large models"),
    ("oc_renderPassShadingNormal", "geometry of large models"),
    ("oc_renderPassObjectId", "AI test render (parts)"),
    ("oc_renderPassInfoMaxSamples", "geometry of large models"),
    ("oc_renderPassLight1", "exact sketch (light passes)"),
    ("oc_renderPassLight8", "exact sketch (light passes)"),
    ("oc_saveFormat", "geometry, light passes, test render"),
    ("oc_saveLayers", "geometry, light passes, test render"),
    ("oc_saveColorSpace", "light passes (linear)"),
    ("oc_saveCompression", "light passes"),
    ("oc_saveForceToneMapping", "light passes"),
    ("oc_X", "resolution of the geometry step / test render"),
    ("oc_Y", "resolution of the geometry step / test render"),
    ("oc_modoresolution", "resolution of the geometry step / test render"),
    ("oc_maxsamples", "AI test render"),
    ("oc_RP_bump", "geometry without bump maps"),
)
CAMERA_CHANNELS = (
    ("oc_exposure", "sketch brightness"),
    ("oc_gamma", "sketch brightness"),
    ("oc_response", "sketch brightness"),
    ("oc_white_balance.R", "sketch colour"),
    ("oc_highlightCompression", "sketch brightness"),
)
LIGHT_CHANNELS = (
    ("oc_lightPassId", "exact sketch, light linking"),
    ("oc_octaneLight", "Octane settings of kit lights"),
    ("oc_distribution", "light textures, spot cone, grid"),
)
PINS = (                                  # only checkable on existing nodes
    ("cmOctaneImage", "power", "looks"),
    ("cmOctaneFloattexture", "value", "looks"),
    ("cmOctaneAddtexture", "texture1", "looks"),
    ("cmOctaneAddtexture", "texture2", "looks"),
    ("cmOctaneSpotlightTexture", "coneAngle", "spot cone"),
    ("cmOctaneSpotlightTexture", "hardness", "spot cone"),
)

_CHECK = {"done": False, "result": None}


def _has_command(name):
    """Look up via the command service (lookup only -- 'query commandservice
    command.<attr> ?' with an unknown name crashes Modo, facts)."""
    try:
        lx.service.Command().Lookup(name)
        return True
    except Exception:
        return False


def _has_type(name):
    try:
        lx.service.Scene().ItemTypeLookup(name)
        return True
    except Exception:
        return False


def _channels(item):
    try:
        return set(item.channelNames)
    except Exception:
        return set()


def octane_check(scene=None):
    """{"ok", "missing": [(what, what_for)], "checked": n, "skipped": [..]}."""
    scene = scene or modo.Scene()
    missing, skipped, n = [], [], 0
    for name, why in COMMANDS:
        n += 1
        if not _has_command(name):
            missing.append(("command " + name, why))
    for name, why in ITEM_TYPES:
        n += 1
        if not _has_type(name):
            missing.append(("node " + name, why))
    try:
        rch = _channels(scene.renderItem)
        for name, why in RENDER_CHANNELS:
            n += 1
            if name not in rch:
                missing.append(("render channel " + name, why))
    except Exception as e:
        skipped.append("render item (%s)" % e)
    try:
        cam = SC.render_camera(scene)
        cch = _channels(cam)
        for name, why in CAMERA_CHANNELS:
            n += 1
            if name not in cch:
                missing.append(("camera channel " + name, why))
    except Exception as e:
        skipped.append("camera (%s)" % e)
    lights = []
    try:
        lights = list(scene.items("areaLight"))[:1]
    except Exception:
        lights = []
    if lights:
        lch = _channels(lights[0])
        for name, why in LIGHT_CHANNELS:
            n += 1
            if name not in lch:
                missing.append(("light channel " + name, why))
    else:
        skipped.append("light channels (no area light in the scene)")
    seen = {}
    for typ, pin, why in PINS:
        if typ not in seen:
            try:
                its = list(scene.items(typ))[:1]
            except Exception:
                its = []
            seen[typ] = _channels(its[0]) if its else None
        if seen[typ] is None:
            continue
        n += 1
        if pin not in seen[typ]:
            missing.append(("pin %s.%s" % (typ, pin), why))
    if not any(v is not None for v in seen.values()):
        skipped.append("node pins (no such nodes in the scene yet)")
    res = {"ok": not missing, "missing": missing, "checked": n, "skipped": skipped, "t": time.time()}
    _CHECK.update(done=True, result=res)
    return res


def check_text(res):
    if res["ok"]:
        return "Octane check: all %d items present." % res["checked"]
    feats = sorted(set(w for _m, w in res["missing"]))
    return "Octane check: %d of %d missing – affected: %s" % (len(res["missing"]), res["checked"], "; ".join(feats))


def octane_check_once(scene=None):
    """Once per session (render view on): log the result, text on errors."""
    if _CHECK["done"]:
        return None
    try:
        res = octane_check(scene)
    except Exception as e:
        _CHECK["done"] = True
        SC.log("Octane check: %s" % e)
        return None
    SC.log(check_text(res))
    for m, w in res["missing"]:
        SC.log("  missing %s (%s)" % (m, w))
    return None if res["ok"] else check_text(res)


# ---------------------------------------------------------------- commands
class CmdRestoreRender(lxu.command.BasicCommand):
    """studio.restoreRender -- restore everything the kit temporarily changed in the
    render settings of this scene (running ones too)."""

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        scene = modo.Scene()
        left = pending(scene)
        done = restore(scene, force=True, why="by hand")
        if not left:
            SC.log("Render settings: nothing to restore in this scene.")
        elif not done:
            SC.log("Render settings: %s could not be restored." % ", ".join(d for _o, d in left))


class CmdOctaneCheck(lxu.command.BasicCommand):
    """studio.octaneCheck -- Octane self-test, result in the Event Log."""

    def cmd_Flags(self):
        return 0

    def basic_Execute(self, msg, flags):
        res = octane_check(modo.Scene())
        SC.log(check_text(res))
        for m, w in res["missing"]:
            SC.log("  missing %s (%s)" % (m, w))
        for s in res["skipped"]:
            SC.log("  not checked: %s" % s)


for _cls, _name in ((CmdRestoreRender, "studio.restoreRender"), (CmdOctaneCheck, "studio.octaneCheck")):
    lx.bless(_cls, _name)
