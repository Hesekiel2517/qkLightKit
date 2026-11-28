# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Geometry from the running Octane render (0.36).

For large CAD models (above MESH_POLY_LIMIT) the kit does not read the product
itself. Instead (LIVE 2026-10-29, verified in the product scene):

  1. remember all render passes (also as a tag on the render item, in case Modo
     crashes), turn on only Position + Normal (shading),
     info sampling unfiltered, 1 sample;
  2. Octane restarts the viewport render (~1 s), the info passes are done after
     ~3 s (600 x 600) to ~6 s (2400 x 2400);
  3. ``octane.save`` writes the current viewport as a 32-bit EXR (no
     re-render; 0.4 s at 600 x 600) -- repeat until the file
     contains the info passes;
  4. restore the passes, read the EXR (qkCore.exrpass).

No lx.bless here: the module is imported by studio_markerlib.
"""

import json
import os
import tempfile
import time

import lx
import modo

import studio_config as SC

TAG_SAVED = "QKLP"          # (0.36.0-0.36.2: tag on the render item -- set from the Qt timer it never arrived)
SAVED_FILE = "octgeo_saved.json"   # 0.36.3: remembered pass switches per scene while switched
NEED = ("oc_renderPassPosition", "oc_renderPassShadingNormal")
EXTRA = ("oc_RP_samplingMode", "oc_renderPassInfoMaxSamples", "oc_RP_bump",
         "oc_saveFormat", "oc_saveLayers", "oc_saveCompression")
SET_EXTRA = (("oc_RP_samplingMode", "NondistributedNoPixelFiltering"),
             ("oc_renderPassInfoMaxSamples", 1),
             # 0.37.1: without the material bump/normal map -- otherwise the normals
             # are noisy (LIVE Quira: neighbouring pixels a median 14 degrees apart,
             # without bump 0.0 degrees, 84 % < 0.1 degrees), and with them outlines/reflections
             ("oc_RP_bump", 0),
             ("oc_saveFormat", "EXR32bit"),
             ("oc_saveLayers", "MultiLayer"),
             ("oc_saveCompression", "EXR_COMPRESSION_ZIP"))
FIRST_TRY_S = 1.0           # only then save for the first time (Octane restarts after ~1 s)
RETRY_S = 0.5               # gap between two tries (after the last save ended)
TIMEOUT_S = 40.0
RETRY_FAIL_S = 3.0          # after a failure retry no earlier than this
MAX_SIDE = 1200             # 0.36.1: do not save larger EXRs (8k viewport froze Modo:
                            # octane.save blocks the main thread, 2400^2 already 4-6 s)
GEO_SIDE = 800              # 0.36.2: then briefly set this EXR size (long side)
GEO_MIN_SIDE = 500          # 0.37: smaller -> too coarse (LIVE 240 px: 1 EXR pixel = 33 kit pixels)
RES_CHANNELS = ("oc_modoresolution", "oc_X", "oc_Y")
STOPPED_S = 3.0             # 0.36.2: status 0 for this long = render really stopped
RETRY_FACTOR = 2.0          # 0.36.1: after a failed try wait at least 2x as long as saving took

_ST = {"phase": None}       # None | "wait" | "done" | "fail"


# ---------------------------------------------------------------- Octane
def _query_int(cmdstr):
    svc = lx.service.Command()
    res = svc.SpawnFromString(cmdstr)
    cmd = lx.object.Command(res[-1] if isinstance(res, tuple) else res)
    va = lx.object.ValueArray(svc.CreateQueryObject("integer"))
    cmd.Query(0, va)
    return [va.GetInt(i) for i in range(va.Count())]


def render_running():
    """True while the Octane viewport has an image. LIVE: 2 ("pausing" per the
    help) while rendering, 4 ("finished") at 600 x 600 after a few
    seconds -- 0.36.1 wrongly took 4 as stopped. Only 0 = stopped."""
    try:
        return _query_int("octane.getRenderStatus")[0] in (1, 2, 3, 4)
    except Exception:
        return False


def preview_pct():
    try:
        pct = float(lx.eval("user.value oc_previewPercent ?"))
        return pct if 0.0 < pct < 1.0 else 1.0
    except Exception:
        return 1.0


def octane_res(r):
    """(W, H) of the Octane resolution before the preview percent."""
    if int(r.channel("oc_modoresolution").get()):
        return float(r.channel("resX").get()), float(r.channel("resY").get())
    return float(r.channel("oc_X").get()), float(r.channel("oc_Y").get())


def exr_size(r):
    """Expected size (W, H) of the viewport EXR = Octane resolution x
    preview percent. LIVE: 8000 x 30 % -> 2400 (Modo resolution) and
    800 x 30 % -> 240 (own Octane resolution, 2026-11-02)."""
    try:
        w, h = octane_res(r)
        pct = preview_pct()
        return int(round(w * pct)), int(round(h * pct))
    except Exception:
        return None


def too_big(r):
    sz = exr_size(r)
    return sz is not None and max(sz) > MAX_SIDE, sz


def buffer_addr():
    """Address of the Octane viewport image (octane.getRenderBuffer, two ints
    low/high). Changes on every render restart (LIVE). Only the
    number -- no memory access."""
    try:
        v = _query_int("octane.getRenderBuffer")
        return (v[0] & 0xffffffff) | ((v[1] & 0xffffffff) << 32) if len(v) >= 2 else None
    except Exception:
        return None


def _pass_channels(r):
    """All on/off switches for render passes on the render item."""
    out = {}
    for c in r.channels():
        n = c.name
        if not n.startswith("oc_renderPass") or n == "oc_renderPassesRaw":
            continue
        if any(k in n for k in ("Max", "Count", "Seed")):
            continue
        try:
            v = c.get()
        except Exception:
            continue
        if isinstance(v, int) and v in (0, 1):
            out[n] = v
    return out


def _set(r, name, value):
    """0.36.3: always via the item.channel command. LIVE 2026-10-29: set from the
    kit's Qt timer (Channel.set) the value never arrived -- only from
    a command context (bridge) did it work. item.channel works in both;
    the Octane viewport picks it up once Modo is in its loop."""
    try:
        if isinstance(value, bool):
            value = int(value)
        if isinstance(value, int):
            arg = "%d" % value
        elif isinstance(value, float):
            arg = repr(value)
        else:
            arg = '"%s"' % str(value).replace('"', "")
        # 0.36.4: "!!" -- no dialogs (an error dialog from the kit timer let
        # the timer keep running, new dialogs piled up, Modo hung)
        lx.eval("!!item.channel %s %s item:%s" % (name, arg, r.id))
        return True
    except Exception as e:
        SC.log("Octane geometry: %s not set (%s)" % (name, e))
        return False


# ---------------------------------------------------------------- Memo (crash-safe)
def _saved_path():
    d = os.path.join(tempfile.gettempdir(), "qkLight")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        d = tempfile.gettempdir()
    return os.path.join(d, SAVED_FILE)


def _scene_id(scene):
    for a in ("filename", "name"):
        try:
            v = getattr(scene, a)
            if v:
                return str(v)
        except Exception:
            pass
    return "scene"


def _saved_all():
    try:
        with open(_saved_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _saved_write(d):
    p = _saved_path()
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f)
    os.replace(tmp, p)


SESSION = str(os.getpid())      # 0.45.0: detect entries from an earlier Modo session


def _remember(scene, saved):
    d = _saved_all()
    saved = dict(saved, _session=SESSION)
    d[_scene_id(scene)] = saved
    _saved_write(d)
    _LEFT.update(sid=_scene_id(scene), has=True)


def _forget(scene):
    d = _saved_all()
    if d.pop(_scene_id(scene), None) is not None:
        _saved_write(d)
    _LEFT.update(sid=_scene_id(scene), has=False)


# 0.42.0: restore leftovers of a switch outside geometry fetching too
# (paint mode on/off, tick). The file is read only on
# scene change, otherwise the flag applies.
_LEFT = {"sid": None, "has": False, "t": 0.0}
LEFT_RETRY_S = 10.0


def leftover(scene):
    """True if remembered pass switches exist for this scene and no switch
    is running (then they belong to an aborted run)."""
    sid = _scene_id(scene)
    if sid != _LEFT["sid"]:
        _LEFT.update(sid=sid, has=sid in _saved_all(), t=0.0)
    if not _LEFT["has"] or busy():
        return False
    if time.time() - _LEFT["t"] < LEFT_RETRY_S:       # after a failure do not retry every tick
        return False
    _LEFT["t"] = time.time()
    return True


def restore_leftover(scene=None):
    """Restore leftovers if any. Returns True if something was restored."""
    scene = scene or modo.Scene()
    if not leftover(scene):
        return False
    try:
        done = restore(scene)
    except Exception as e:
        SC.log("Restoring Octane passes: %s" % e)
        return False
    if done:
        SC.log("Octane passes restored after an interrupted switch.")
    return done


# ---------------------------------------------------------------- Switch / restore
def geo_resolution(r):
    """(W, H) for the geometry step if the current one is too large, otherwise
    None. Aspect ratio as the Modo resolution (the kit computes with it)."""
    big, sz = too_big(r)
    try:
        W, H = float(r.channel("resX").get()), float(r.channel("resY").get())
    except Exception:
        return None
    # 0.36.3: also on an aspect ratio other than the Modo resolution (the kit computes with it)
    off = sz is not None and abs((sz[0] / float(sz[1])) / (W / H) - 1.0) > 0.01
    small = sz is not None and max(sz) < GEO_MIN_SIDE              # 0.37: too coarse
    if not big and not off and not small:
        return None
    # Octane resolution such that the EXR (after preview percent) is GEO_SIDE long
    k = GEO_SIDE / max(W, H) / preview_pct()
    return max(16, int(round(W * k))), max(16, int(round(H * k)))


def _switch(scene):
    r = scene.renderItem
    saved = _pass_channels(r)
    res = geo_resolution(r)
    for n in EXTRA + (RES_CHANNELS if res else ()):
        try:
            saved[n] = r.channel(n).get()
        except Exception:
            pass
    _remember(scene, saved)                           # remember first (file), then change
    if res:
        # 0.36.4: turn off the Modo switch first -- while it is on,
        # Width/Height are locked ("Command disabled", LIVE)
        _set(r, "oc_modoresolution", 0)
        _set(r, "oc_X", res[0])
        _set(r, "oc_Y", res[1])
        _ST["res"] = res
        SC.log("Octane geometry: resolution temporarily %d x %d." % res)
    for n in NEED:
        if saved.get(n) != 1:
            _set(r, n, 1)
    for n, v in SET_EXTRA:
        if saved.get(n) != v:
            _set(r, n, v)
    for n, v in saved.items():
        if n.startswith("oc_renderPass") and n not in NEED and v == 1:
            _set(r, n, 0)
    return saved


def restore(scene=None):
    """Restore remembered pass switches (also after a crash, from
    the tag on the render item). Returns True if something was restored."""
    scene = scene or modo.Scene()
    r = scene.renderItem
    saved = _saved_all().get(_scene_id(scene))
    if not saved:
        return False
    # Resolution last (Width/Height only changeable while the Modo switch
    # is off), Modo switch very last
    order = [n for n in saved if n not in RES_CHANNELS and not n.startswith("_")] + \
        [n for n in ("oc_X", "oc_Y", "oc_modoresolution") if n in saved]
    for n in order:
        try:
            if r.channel(n).get() == saved[n]:
                continue                  # unchanged: no command (undo list)
        except Exception:
            pass
        _set(r, n, saved[n])
    _forget(scene)
    return True


# ---------------------------------------------------------------- Sequence
def busy():
    return _ST.get("phase") == "wait"


def progress():
    """0..1 roughly by time (for display), 1 when nothing runs."""
    if not busy():
        return 1.0
    return min(0.95, (time.time() - _ST["t0"]) / 4.0)


def status_text():
    return _ST.get("msg", "")


def start(scene, key):
    """Start a new run (pass switch). False if Octane is not rendering."""
    restore(scene)                                    # leftover of an old run
    if not render_running():
        _ST.clear()
        _ST.update(phase="fail", key=key, retry=True, tf=time.time(),
                   msg="Start the Octane render – the kit then reads the large model from the render.")
        return False
    _ST.clear()
    _ST.update(phase="wait", key=key, t0=time.time(), last=0.0, tries=0, files=[], wait=RETRY_S,
               msg="Reading geometry from the Octane render …")
    _ST["addr0"] = buffer_addr()
    try:
        _switch(scene)
    except Exception as e:
        restore(scene)
        _ST.update(phase="fail", msg="Switching passes failed: %s" % e)
        return False
    r = scene.renderItem
    try:
        arrived = all(int(r.channel(n).get()) == 1 for n in NEED)
    except Exception:
        arrived = False
    if not arrived:                                   # 0.36.3: do not save into the void for 40 s
        restore(scene)
        _ST.update(phase="fail", retry=False, msg="The Octane passes could not be turned on.")
        SC.log("Octane geometry: channels unchanged after item.channel.")
        return False
    SC.log("Octane geometry: passes switched, waiting for position/normal.")
    return True


def _tmp_path():
    d = os.path.join(tempfile.gettempdir(), "qkLight")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        d = tempfile.gettempdir()
    _ST["n"] = _ST.get("n", 0) + 1
    return os.path.join(d, "octgeo_%d_%d.exr" % (os.getpid(), _ST["n"]))


def _cleanup():
    for f in _ST.get("files", []):
        try:
            os.remove(f)
        except Exception:
            pass
    _ST["files"] = []


_IN_STEP = [False]


def step(scene, key):
    """One step further. Returns ("wait"|"done"|"fail", result).
    Result on done: (P, N, ok, hdr) as numpy arrays (EXR resolution).
    0.36.4: not re-entrant -- a dialog or similar during a
    step lets the kit timer keep running; then just "wait"."""
    if _IN_STEP[0]:
        return "wait", None
    _IN_STEP[0] = True
    try:
        return _step(scene, key)
    finally:
        _IN_STEP[0] = False


def _step(scene, key):
    from qkCore import exrpass as EP
    ph = _ST.get("phase")
    if ph is None or _ST.get("key") != key:
        if ph == "wait":
            restore(scene)
            _cleanup()
        start(scene, key)
        ph = _ST.get("phase")
    if ph == "done":
        return "done", _ST.get("result")
    now = time.time()
    if ph == "fail":
        # only if the render was not running: retry once it runs (no endless restart)
        if _ST.get("retry") and now - _ST.get("tf", now) > RETRY_FAIL_S and render_running():
            start(scene, key)
            if _ST.get("phase") == "fail":
                _ST["tf"] = now
        if _ST.get("phase") == "fail":
            return "fail", _ST.get("msg")
    if now - _ST["t0"] > TIMEOUT_S:
        restore(scene)
        _cleanup()
        _ST.update(phase="fail", msg="Octane did not deliver the geometry passes (timeout).")
        return "fail", _ST["msg"]
    if now - _ST["t0"] < FIRST_TRY_S or now - _ST["last"] < _ST.get("wait", RETRY_S):
        return "wait", None
    if _ST.get("res") and not _ST.get("restarted"):
        # 0.36.2: resolution changed -> save only once Octane has restarted
        # (otherwise an EXR at the old, large resolution = Modo hangs)
        a = buffer_addr()
        if a is not None and a != _ST.get("addr0"):
            _ST["restarted"] = True
        elif now - _ST["t0"] > 15.0:
            restore(scene)
            _cleanup()
            _ST.update(phase="fail", retry=False, tf=now,
                       msg="Octane did not apply the smaller resolution.")
            return "fail", _ST["msg"]
        else:
            return "wait", None
    big, sz = too_big(scene.renderItem)            # never save a huge EXR (0.36.1)
    if big:
        if now - _ST["t0"] > 6.0:
            restore(scene)
            _cleanup()
            _ST.update(phase="fail", retry=False, tf=now,
                       msg="Could not reduce the Octane resolution (%d × %d)." % (sz[0], sz[1]))
            return "fail", _ST["msg"]
        return "wait", None
    if not render_running():
        if now - _ST.setdefault("t_stop", now) < STOPPED_S:   # briefly 0 on restart: wait
            return "wait", None
        restore(scene)
        _cleanup()
        _ST.update(phase="fail", retry=True, tf=now,
                   msg="The Octane render is not running – start it and the kit reads the geometry.")
        return "fail", _ST["msg"]
    _ST.pop("t_stop", None)
    path = _tmp_path()
    _ST["files"].append(path)
    _ST["tries"] += 1
    t = time.time()
    try:
        lx.eval('!!octane.save filename:"%s"' % path)
    except Exception as e:
        _ST["last"] = time.time()
        SC.log("Octane geometry: saving failed (%s)" % e)
        return "wait", None
    _ST["last"] = time.time()
    save_ms = (time.time() - t) * 1000.0
    _ST["wait"] = max(RETRY_S, RETRY_FACTOR * save_ms / 1000.0)
    try:
        hdr = EP.read_header_file(path)
    except Exception as e:
        SC.log("Octane geometry: EXR header (%s)" % e)
        return "wait", None
    if not EP.geo_ready(hdr):
        return "wait", None
    restore(scene)                                    # immediately: the user's render keeps running
    try:
        t = time.time()
        ch, hdr = EP.read_exr_file(path, want=EP.want_channels())
        P, N, ok = EP.geometry(ch, hdr)
        SC.log("Octane geometry: %d x %d after %.1f s (%d tries, saving %.0f ms, reading %.0f ms)"
               % (ok.shape[1], ok.shape[0], time.time() - _ST["t0"], _ST["tries"], save_ms,
                  (time.time() - t) * 1000.0))
    except Exception as e:
        _cleanup()
        _ST.update(phase="fail", msg="Cannot read the Octane EXR: %s" % e)
        return "fail", _ST["msg"]
    _cleanup()
    _ST.update(phase="done", result=(P, N, ok, hdr), msg="")
    return "done", _ST["result"]


def reset():
    """Next call of step() starts over (e.g. camera moved)."""
    if _ST.get("phase") == "wait":
        restore()
        _cleanup()
    _ST.clear()
    _ST["phase"] = None
