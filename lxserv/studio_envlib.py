#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_envlib.py
#
# 0.35.11: control the environment (HDR lighting) like a light of its own.
#
# Octane takes the environment from the Modo environment item:
#   oc_environment "TextureEnvironment", strength oc_power, rotation
#   oc_rotation.Y (degrees), color/image at the RGB input oc_texture.
# 0.35.12 (as in the user's Octane schematic): clip (clip browser)
#   filename -> Octane image filename, image output -> environment oc_texture.R
#   (LIVE: color inputs are linked via the .R component;
#   "oc_texture" alone: "Cannot link to the same channel").
# Off/on remembers the strength in tag SLKJ on the environment.
# 0.44.2.1 (Leonard: "The environment also has an RGB input and a
#   switch to activate it"; LIVE 2026-11-04 in a fresh scene):
#   The image at input oc_texture.R did not arrive (Octane showed Modo's
#   default background). At RGB input oc_rgbColor.R with oc_useRgbColor 1
#   it arrives, strength oc_power works. oc_rotation.Y has no effect this way
#   -> rotation via a spherical projection on the image node with a
#   transform value (rotation.Y in radians). Measured: image centre toward -Z,
#   not mirrored from inside, +rotation.Y rotates about +Y (like qkCore.envmap).

import math
import os

import lx
import modo

import studio_config as SC

TAG_ENVOFF = "SLKJ"      # on the environment: strength before switching off
ROLE_ENVIMG = "envimg"    # Octane image node of the environment (created by the kit)
ROLE_ENVPROJ = "envproj"  # 0.44.2.1: spherical projection of the image node
ROLE_ENVXF = "envxf"      # 0.44.2.1: transform value (rotation) of the projection
ENV_IN = "oc_rgbColor.R"  # 0.44.2.1: RGB input of the environment (with oc_useRgbColor)
ENV_IN_OLD = "oc_texture.R"   # up to 0.44.2: did not arrive in fresh scenes
ENV_INPUTS = (ENV_IN, ENV_IN_OLD)


def env_item(scene):
    return next(iter(scene.iterItems("environment")), None)


def env_material(env):
    try:
        return next((c for c in env.children() if c.type == "envMaterial"), None)
    except Exception:
        return None


def env_img(scene):
    return SC.find_by_role(scene, ROLE_ENVIMG)


def _linked(env, img, inputs=ENV_INPUTS):
    return img is not None and any(it.id == img.id for ch in inputs for it, _c in SC.link_sources(env, ch))


def _node(scene, role, typ, name):
    """(item, newly created?)"""
    it = SC.find_by_role(scene, role)
    if it is not None:
        return it, False
    it = scene.addItem(typ)
    it.name = name
    SC.set_tag(it, SC.TAG_ROLE, role)
    return it, True


def _link_once(src, src_ch, dst, dst_ch):
    """src:src_ch -> dst:dst_ch; other sources on dst_ch are unlinked.
    True if something changed."""
    changed = False
    for it, c in list(SC.link_sources(dst, dst_ch)):
        if it.id != src.id:
            SC.unlink(it, c, dst, dst_ch)
            changed = True
    if not any(it.id == src.id for it, _c in SC.link_sources(dst, dst_ch)):
        SC.run('channel.link add {%s:%s} {%s:%s}' % (src.id, src_ch, dst.id, dst_ch))
        changed = True
    return changed


REFRESH_MS = 3000


def refresh_octane_later(ms=REFRESH_MS):
    """0.44.2.1 (LIVE 2026-11-04): an image node newly attached to the environment
    while the Octane viewport is already running is only picked up by Octane
    after a reload (octane.refresh) -- as with the studio image (0.10).
    It waits until Modo has been idle (new Octane nodes)."""
    try:
        from PySide6 import QtCore
        QtCore.QTimer.singleShot(int(ms), lambda: SC.run_soft("octane.refresh"))
    except Exception as e:
        SC.log("Octane refresh: %s" % e)


def _rot_rad(env):
    return math.radians(float(SC.get_chan_soft(env, "oc_rotation.Y", 0.0) or 0.0))


def _ensure_graph(scene, env, img):
    """0.44.2.1: image -> RGB input, projection + rotation on the image, switch on.
    True if nodes or links are new (then Octane needs a reload)."""
    proj, new_p = _node(scene, ROLE_ENVPROJ, "cmOctaneSphericalProj", "qkLight_EnvProjection")
    xf, new_x = _node(scene, ROLE_ENVXF, "cmOctaneTransformValue", "qkLight_EnvRotation")
    SC.set_chan_soft(xf, "rotation.Y", _rot_rad(env))
    changed = new_p or new_x
    changed = _link_once(xf, "output", proj, "transform") or changed
    changed = _link_once(proj, "output", img, "projection") or changed
    for it, c in list(SC.link_sources(env, ENV_IN_OLD)):   # scenes up to 0.44.2
        if it.id == img.id:
            SC.unlink(img, "output", env, ENV_IN_OLD)
            changed = True
    changed = _link_once(img, "output", env, ENV_IN) or changed
    if not int(SC.get_chan_soft(env, "oc_useRgbColor", 0) or 0):
        SC.set_chan_soft(env, "oc_useRgbColor", 1)
        changed = True
    return changed


def _clip_of_img(img):
    try:
        for it, _c in SC.link_sources(img, "filename"):
            if it.type == "videoStill":
                return it
    except Exception:
        pass
    return None


def clips(scene):
    """[(id, name, file)] of all image clips (clip browser), excluding the kit's own
    studio/gradient images."""
    out = []
    for c in scene.iterItems("videoStill"):
        if SC.read_tag(c, SC.TAG_ROLE) in ("bake", "scrimclip", "bgclip"):
            continue
        out.append((c.id, c.name, str(SC.get_chan_soft(c, "filename", "") or "")))
    return out


def state(scene):
    env = env_item(scene)
    if env is None:
        return {"exists": False}
    off = SC.read_tag(env, TAG_ENVOFF)
    power = float(SC.get_chan_soft(env, "oc_power", 1.0) or 0.0)
    if off:
        try:
            power = float(off)
        except ValueError:
            pass
    img = env_img(scene)
    clip = _clip_of_img(img) if img is not None else None
    on_map = _linked(env, img)
    return {"exists": True, "on": not off, "power": power,
            "rot": float(SC.get_chan_soft(env, "oc_rotation.Y", 0.0) or 0.0),
            "hdr": clip.id if (clip is not None and on_map) else None,
            "hdr_name": clip.name if clip is not None else "",
            "clips": clips(scene)}


def _take_over(env):
    """0.35.15: otherwise Octane takes Modo's environment intensity/rotation
    (oc_useModoEnvironmentPower/-Rotation = 1, LIVE) and ignores oc_power
    and oc_rotation -- 'jumps back to the Modo setting'."""
    for c in ("oc_useModoEnvironmentPower", "oc_useModoEnvironmentRotation"):
        if int(SC.get_chan_soft(env, c, 0) or 0):
            SC.set_chan_soft(env, c, 0)


def set_power(scene, power):
    env = env_item(scene)
    if env is None:
        raise RuntimeError("No environment in the scene.")
    _take_over(env)
    p = max(0.0, float(power))
    if SC.read_tag(env, TAG_ENVOFF):
        SC.set_tag(env, TAG_ENVOFF, repr(p))       # off: only remember
    else:
        SC.set_chan_soft(env, "oc_power", p)
    SC.set_chan_soft(env, "oc_textureEnvironmentPower", 1.0)


def set_on(scene, on):
    env = env_item(scene)
    if env is None:
        raise RuntimeError("No environment in the scene.")
    _take_over(env)
    off = SC.read_tag(env, TAG_ENVOFF)
    if on and off:
        try:
            p = float(off)
        except ValueError:
            p = 1.0
        SC.set_chan_soft(env, "oc_power", p)
        SC.clear_tag(env, TAG_ENVOFF)
    elif not on and not off:
        p = float(SC.get_chan_soft(env, "oc_power", 1.0) or 0.0)
        SC.set_tag(env, TAG_ENVOFF, repr(p if p > 0 else 1.0))
        SC.set_chan_soft(env, "oc_power", 0.0)


def set_rotation(scene, deg):
    env = env_item(scene)
    if env is None:
        raise RuntimeError("No environment in the scene.")
    _take_over(env)
    SC.set_chan_soft(env, "oc_rotation.Y", ((float(deg) + 180.0) % 360.0) - 180.0)
    img = env_img(scene)
    if img is not None and _linked(env, img):         # 0.44.2.1: rotation only works on the RGB route
        if _ensure_graph(scene, env, img):            # (rewires scenes up to 0.44.2 along the way)
            refresh_octane_later()


def set_hdr(scene, clip_id):
    """Use a clip as HDR environment (None/'' = solid color)."""
    env = env_item(scene)
    if env is None:
        raise RuntimeError("No environment in the scene.")
    img = env_img(scene)
    if not clip_id:
        if img is not None:
            for ch in ENV_INPUTS:
                for it, c in list(SC.link_sources(env, ch)):
                    if it.id == img.id:
                        SC.unlink(img, "output", env, ch)
        SC.set_chan_soft(env, "oc_useRgbColor", 0)         # 0.44.2.1: back to Modo's color/gradient
        return None
    clip = scene.item(clip_id)
    if img is None:
        img = scene.addItem("cmOctaneImage")
        img.name = "qkLight_Environment"
        SC.set_tag(img, SC.TAG_ROLE, ROLE_ENVIMG)
    SC.set_chan_soft(img, "gamma", 1.0)          # HDR is linear
    for it, c in list(SC.link_sources(img, "filename")):
        if it.id != clip.id:
            SC.unlink(it, c, img, "filename")
    if not any(it.id == clip.id for it, _c in SC.link_sources(img, "filename")):
        SC.run_soft('channel.link add {%s:filename} {%s:filename}' % (clip.id, img.id))
    if not any(it.id == clip.id for it, _c in SC.link_sources(img, "filename")):
        # fallback: file name directly
        SC.set_chan_soft(img, "filename", str(SC.get_chan_soft(clip, "filename", "") or ""))
    _take_over(env)
    _ensure_graph(scene, env, img)
    refresh_octane_later()                            # new image: reload Octane
    SC.set_chan_soft(env, "oc_environment", "TextureEnvironment")
    SC.set_chan_soft(env, "oc_useEnvironmentTexture", 0)
    if not _linked(env, img, (ENV_IN,)):
        raise RuntimeError("Could not connect the image to the environment.")
    return img


def load_hdr(scene, path=""):
    """Load an image (path or Modo's file dialog) and set it as environment."""
    before = set(c.id for c in scene.iterItems("videoStill"))
    if path:
        SC.run('clip.addStill "%s"' % path)
    else:
        SC.run("clip.addStill")
    new = [c for c in scene.iterItems("videoStill") if c.id not in before]
    if not new:
        return None
    set_hdr(scene, new[-1].id)
    return new[-1]


# --- 0.44.2: preview for the light map ----------------------------------
PREVIEW_W, PREVIEW_H = 512, 256
_PREVIEW = {}            # (path, mtime, size) -> np.ndarray (H, W, 3)


def _cache_file(key):
    import hashlib
    import tempfile
    h = hashlib.sha1(repr(key).encode("utf-8")).hexdigest()[:16]
    d = os.path.join(tempfile.gettempdir(), "qkLight_env")
    return d, os.path.join(d, "env_%s_%dx%d.npy" % (h, PREVIEW_W, PREVIEW_H))


def load_preview(path):
    """Small lat-long image (float32, row 0 = top) of an HDR file.
    Modo loads and downsizes (LIVE: 8000x4000 EXR in ~2 s); after that from
    memory or the temp folder. None if Modo cannot read the file."""
    import numpy as np
    try:
        stt = os.stat(path)
    except OSError:
        return None
    key = (path, int(stt.st_mtime), int(stt.st_size))
    if key in _PREVIEW:
        return _PREVIEW[key]
    d, f = _cache_file(key)
    try:
        a = np.load(f)
        _PREVIEW.clear()
        _PREVIEW[key] = a
        return a
    except Exception:
        pass
    try:
        isrv = lx.service.Image()
        src = lx.object.Image(isrv.Load(path))
        fmt = lx.symbol.iIMP_RGBFP
        dst = lx.object.Image(isrv.Create(PREVIEW_W, PREVIEW_H, fmt, 0))
        isrv.Resample(dst, src, lx.symbol.iPROCESS_ACCURATE)
        # LIVE 2026-11-03: GetLine returns unusable buffers in Python,
        # GetPixel is fast enough (512x256 in < 0.1 s)
        st = lx.object.storage("f", 3)
        a = np.zeros((PREVIEW_H, PREVIEW_W, 3), np.float32)
        gp = dst.GetPixel
        for y in range(PREVIEW_H):
            row = a[y]
            for x in range(PREVIEW_W):
                gp(x, y, fmt, st)
                row[x] = st.get()
    except Exception as e:
        SC.log("Environment preview: %s" % e)
        return None
    a = np.nan_to_num(np.maximum(a, 0.0), posinf=0.0)
    _PREVIEW.clear()
    _PREVIEW[key] = a
    try:
        os.makedirs(d, exist_ok=True)
        np.save(f, a)
    except Exception:
        pass
    return a


def preview(scene):
    """{img, rot, power, on, name, key} of the environment for the light map
    or None (no HDR chosen / not readable)."""
    st = state(scene)
    if not st.get("exists") or not st.get("hdr"):
        return None
    try:
        clip = scene.item(st["hdr"])
        path = str(SC.get_chan_soft(clip, "filename", "") or "")
    except Exception:
        return None
    img = load_preview(path) if path else None
    if img is None:
        return None
    return {"img": img, "rot": float(st.get("rot", 0.0)), "power": float(st.get("power", 1.0)),
            "on": bool(st.get("on", True)), "name": st.get("hdr_name", ""), "key": path}


def ev_of(power):
    return math.log2(power) if power > 0 else float("-inf")
