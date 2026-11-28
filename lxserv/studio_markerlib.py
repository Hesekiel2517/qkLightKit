#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_markerlib.py -- library of the render-image tools: hits in the
# Octane image, image buffer, brush lights, effect, scrim, lamps, flags.
# NOT a server (no bless): studio_markers and studio_octpaint import it.

import math
import traceback

import lx
import modo

import studio_config as SC
from qkCore import arealight as AL
from qkCore import markers as MK
from qkCore import placement as PL
from qkCore import vec
from qkCore import camlens as CL

def _guard(name, fn, msg):
    try:
        fn()
    except Exception as e:
        for l in traceback.format_exc().splitlines():
            SC.log("ERROR: " + l)
        SC.fail(msg, "%s failed" % name, e)


def note(text):
    """Short message in Octane paint mode (if active), otherwise log only."""
    try:
        import studio_octpaint
        studio_octpaint.flash(text)
    except Exception:
        pass


STUDIO_ROLES = ("canvas", "bgmesh", "flagcard")   # kit meshes, not product (0.44.3.12: flag cards too --
                                                  # the camera does not see them, clicks and image buffer hit them)


# ---------------------------------------------------------------- Octane-Render (0.20)
# octane.rayCast x y (internal, undocumented; LIVE 0.19): pixel in the render image
# (render resolution, origin top left) -> one query returns 7 floats:
# smoothed normal (3), world position (3), depth along the view axis.
# Only active while the Octane viewport renders (else CMD_DISABLED).

def octane_raycast(px, py):
    svc = lx.service.Command()
    res = svc.SpawnFromString("octane.rayCast %d %d" % (int(px), int(py)))
    cmd = lx.object.Command(res[-1] if isinstance(res, tuple) else res)
    va = lx.object.ValueArray(svc.CreateQueryObject("float"))
    cmd.Query(2, va)
    v = [va.GetFloat(k) for k in range(va.Count())]
    if len(v) < 7:
        raise LookupError("octane.rayCast returned %d values" % len(v))
    return tuple(v[0:3]), tuple(v[3:6]), float(v[6])


# 0.26: matching kit pixels <-> Octane pixels. The kit computes in the
# render resolution (resX/resY); Octane computes in the image it is
# currently rendering. After a resolution change both can briefly
# diverge -- clicks then landed off target. Two probe rays give per
# axis a linear mapping kit = s * octane + t.
_CAL = {"key": None, "map": (1.0, 0.0, 1.0, 0.0), "ok": True, "t": 0.0}


def _cal_key(cr):
    return (int(cr[6]), int(cr[7]), round(cr[4], 6), round(cr[5], 6))


def calibrate(scene, force=False):
    """Recompute the mapping when resolution/image region has changed
    (or the last check found a deviation). Returns the mapping."""
    import time as _t
    cr = camera_rays(scene)
    key = _cal_key(cr)
    now = _t.time()
    if not force and key == _CAL["key"] and (_CAL["ok"] or now - _CAL["t"] < 1.0):
        return _CAL["map"]
    W, H = cr[6], cr[7]
    o1 = (int(W * 0.25), int(H * 0.25))
    o2 = (int(W * 0.6), int(H * 0.6))
    try:
        q = []
        for o in (o1, o2):
            _N, P, d = octane_raycast(*o)
            pr = project(scene, P, cr)
            if pr is None:
                raise LookupError("behind the camera")
            q.append(pr)
        sx = (q[1][0] - q[0][0]) / float(o2[0] - o1[0])
        sy = (q[1][1] - q[0][1]) / float(o2[1] - o1[1])
        tx = q[0][0] - sx * o1[0]
        ty = q[0][1] - sy * o1[1]
        if abs(sx) < 1e-3 or abs(sy) < 1e-3:
            raise LookupError("degenerate")
        ok = abs(sx - 1.0) < 2e-3 and abs(sy - 1.0) < 2e-3 and abs(tx) < 0.75 and abs(ty) < 0.75
        _CAL.update(key=key, map=(1.0, 0.0, 1.0, 0.0) if ok else (sx, tx, sy, ty), ok=ok, t=now)
        if ok:
            _CAL["ores"] = (W, H)                  # grid Octane is currently computing in
        if not ok:
            SC.log("Octane image differs (s=%.3f/%.3f, t=%.1f/%.1f) -- pixels are remapped."
                   % (sx, sy, tx, ty))
    except Exception as e:
        _CAL.update(key=key, map=(1.0, 0.0, 1.0, 0.0), ok=True, t=now)
    return _CAL["map"]


def calibration_ok():
    return bool(_CAL["ok"])


def to_octane(px, py):
    sx, tx, sy, ty = _CAL["map"]
    return (int(round((px - tx) / sx)), int(round((py - ty) / sy)))


def _big_hit(scene, px, py):
    """0.35.20: exact hit on large models without Octane (whose
    raycast costs 130-250 ms per ray there): ray against the triangles of the
    image-buffer cells around the pixel. None = no answer (then Octane)."""
    import numpy as np
    from qkCore import raycast as RC
    ex = getattr(_GB, "exr", None)
    if ex is not None and ex.get("ext") and external_geometry(scene) is not None:
        return _exr_hit(scene, px, py)                                     # 0.43.9: AI test render
    if _MESH.get("big") and ex is not None and not ex.get("ext"):
        return _exr_hit(scene, px, py)                                     # 0.36
    tris = _MESH.get("tris")
    if not _MESH.get("big") or tris is None or not gbuffer_ready() or getattr(_GB, "tri", None) is None:
        return None
    cr = camera_rays(scene)
    eye, X, Y, Z, hw, hh, W, H = cr
    u = (px + 0.5 - _GB.x0) / (_GB.x1 - _GB.x0)
    v = (py + 0.5 - _GB.y0) / (_GB.y1 - _GB.y0)
    if not (0.0 <= u < 1.0 and 0.0 <= v < 1.0):
        return None
    i = int(min(max(u * _GB.gw, 0), _GB.gw - 1))
    j = int(min(max(v * _GB.gh, 0), _GB.gh - 1))
    tcr = getattr(_GB, "tcr", None)
    if tcr is None or len(tcr) != len(tris):
        return None
    gx = (px + 0.5 - _GB.x0) / (_GB.x1 - _GB.x0) * _GB.gw - 0.5
    gy = (py + 0.5 - _GB.y0) / (_GB.y1 - _GB.y0) * _GB.gh - 0.5
    cand = np.nonzero(np.maximum(np.abs(tcr[:, 0] - gx), np.abs(tcr[:, 1] - gy)) <= tcr[:, 2] + 0.01)[0]
    E = np.asarray(eye, dtype=np.float64)
    uu, vv = (float(t) for t in CL.pix_to_tan(cr, px, py))
    D = uu * np.asarray(X) + vv * np.asarray(Y) - np.asarray(Z)
    D = D / np.linalg.norm(D)
    if len(cand):
        t, k, _bu, _bv = RC.intersect_many(E[None], D[None], tris[cand], full=True)
        if np.isfinite(t[0]):
            T = tris[cand[k[0]]]
            n = np.cross(T[1] - T[0], T[2] - T[0])
            n = n / max(np.linalg.norm(n), 1e-12)
            P = E + D * t[0]
            return (tuple(P), tuple(n))
    if not _GB.ok[j, i]:
        return False                       # definitely nothing
    return tuple(_GB.P[j, i]), tuple(_GB.N[j, i])


def _mesh_hit(scene, px, py):
    """0.44.1.2: hit on the own product mesh (small models): (P, N),
    False = definitely nothing, None = no answer (no mesh loaded).
    octane.rayCast also hits kit lights between camera and product
    (self-test: after Reflect onto the surface centre the softbox is in front of
    the bottle -- every further click hit its light surface)."""
    import numpy as np
    from qkCore import raycast as RC
    tris, nrm = _MESH.get("tris"), _MESH.get("nrm")
    if _MESH.get("big") or tris is None or len(tris) == 0 or not _MESH.get("valid", True):
        return None
    eye, d = _ray(scene, px, py)
    E, Dv = np.asarray(eye, dtype=np.float64), np.asarray(d, dtype=np.float64)
    t, ti, bu, bv = RC.intersect_many(E[None], Dv[None], tris, full=True)
    if not np.isfinite(t[0]) or ti[0] < 0:
        return False
    k, u, v = int(ti[0]), float(bu[0]), float(bv[0])
    P = E + Dv * float(t[0])
    if nrm is not None and len(nrm) == len(tris):
        n = (1.0 - u - v) * nrm[k][0] + u * nrm[k][1] + v * nrm[k][2]
    else:
        tri = tris[k]
        n = np.cross(tri[1] - tri[0], tri[2] - tri[0])
    ln = float(np.linalg.norm(n))
    if ln < 1e-12:
        return None
    return tuple(float(c) for c in P), tuple(float(c) for c in n / ln)


def _on_kit_light(scene, P, eye):
    """0.44.1.2: Does P lie on the light surface of a kit light?"""
    try:
        for rig in SC.all_rigs(scene):
            if not SC.is_area_rig(rig):
                continue
            _eff, card = _card_for(scene, rig, eye)
            q = vec.sub(P, card["centre"])
            tol = max(1e-3, 0.01 * max(card["hw"], card["hh"]))
            if abs(vec.dot(q, card["D"])) <= tol and abs(vec.dot(q, card["X"])) <= card["hw"] * 1.05 + tol \
                    and abs(vec.dot(q, card["Y"])) <= card["hh"] * 1.05 + tol:
                return True
    except Exception as e:
        SC.log("Hit (kit light check): %s" % e)
    return False


def octane_hit(scene, px, py):
    """(P, N, V, eye) at the pixel of the Octane render image, or (None, reason).
    px, py in kit pixels (render resolution); matching with Octane see calibrate.
    0.44.1.2: small models first via the own mesh (kit lights in the
    way do not count); Octane's raycast only as fallback, and hits
    on kit lights do not count there."""
    bh = None
    try:
        bh = _big_hit(scene, px, py)
    except Exception as e:
        SC.log("Hit (large model): %s" % e)
    if bh is None and not _MESH.get("big"):
        try:
            mh = _mesh_hit(scene, px, py)
            if mh:                       # nothing on the mesh: continue with Octane (instances, proxies)
                bh = mh
        except Exception as e:
            SC.log("Hit (product mesh): %s" % e)
    if bh is False:
        return None, "Nothing there in the render."
    if bh is None and _MESH.get("big"):
        # 0.37: no fallback to octane.rayCast (130-250 ms on large models
        # and "not found") -- the geometry comes from the render shortly
        return None, "Still reading geometry from the Octane render – one moment."
    if bh is not None:
        P, N = bh
        eye = SC.camera_eye(scene)
        if eye is None:
            return None, "No render camera."
        V = vec.norm(vec.sub(P, eye))
        if vec.dot(N, V) > 0.0:
            N = vec.scale(N, -1.0)
        return (P, N, V, eye), None
    try:
        calibrate(scene)
        ox, oy = to_octane(px, py)
        N, P, depth = octane_raycast(ox, oy)
    except Exception as e:
        return None, ("Octane does not respond (is the Octane viewport rendering?) -- %s" % e)
    if not (depth > 1.0e-6) or any(v != v for v in P + N):
        return None, "Nothing there in the render."
    C, R = SC.canvas_frame(scene)
    if SC.find_by_role(scene, "canvas") is not None and vec.length(vec.sub(P, C)) > 0.98 * R:
        return None, "No product there (only studio/backdrop)."
    eye = SC.camera_eye(scene)
    if eye is None:
        return None, "No render camera."
    if _on_kit_light(scene, P, eye):
        return None, "Only a kit light there (no product behind it in the kit's geometry)."
    V = vec.norm(vec.sub(P, eye))
    N = vec.norm(N) if vec.length(N) > 1.0e-6 else vec.scale(V, -1.0)
    if vec.dot(N, V) > 0.0:
        N = vec.scale(N, -1.0)
    return (P, N, V, eye), None


# ---------------------------------------------------------------- camera and pixels
def camera_rays(scene):
    """(eye, X, Y, Z, half_w, half_h, W, H) of the render camera, as CL.Rays with
    .sx/.sy (image centre/film offset). 0.37: Film Fit horizontal/vertical and
    film offset like Octane (LIVE against the position pass: 0 px; before up to
    1769 of 8000 px off with Fit "horizontal" + offset Y).
    0.50.0: read once during a drag in the render image (SC.frozen)."""
    fz = getattr(SC, "frozen", None)
    if fz is None:
        return _camera_rays(scene)
    return fz(("camera_rays",), lambda: _camera_rays(scene))


def _camera_rays(scene):
    cam = SC.render_camera(scene)
    m = lx.object.Matrix(cam.channel("worldMatrix").get()).Get4()
    eye = tuple(m[3][:3])
    X, Y, Z = tuple(m[0][:3]), tuple(m[1][:3]), tuple(m[2][:3])
    r = scene.renderItem
    W, H = float(r.channel("resX").get()), float(r.channel("resY").get())
    g = lambda c, d: float(SC.get_chan_soft(cam, c, d) or d)
    if SC.get_chan_soft(cam, "resOverride", 0):
        W, H = g("resX", W), g("resY", H)
    try:
        pa = float(r.channel("pAspect").get() or 1.0)
    except Exception:
        pa = 1.0
    hw, hh, sx, sy = CL.lens(g("focalLen", 0.05), g("apertureX", 0.036), g("apertureY", 0.024),
                             g("offsetX", 0.0), g("offsetY", 0.0), W * pa, H,
                             SC.get_chan_soft(cam, "filmFit", "fill"))
    return CL.Rays((eye, X, Y, Z, hw, hh, W, H), sx, sy)


def project(scene, P, cr=None):
    """World point -> pixel (x, y) in the render image, or None (behind the camera)."""
    cr = cr or camera_rays(scene)
    eye, X, Y, Z, hw, hh, W, H = cr
    d = vec.sub(P, eye)
    z = -vec.dot(d, Z)
    if z <= 1.0e-6:
        return None
    qx, qy = CL.tan_to_pix(cr or camera_rays(scene), vec.dot(d, X) / z, vec.dot(d, Y) / z)
    return (float(qx), float(qy))


def parse_pixels(text):
    out = []
    for part in (text or "").split(";"):
        part = part.strip()
        if not part:
            continue
        try:
            x, y = part.split(",")
            out.append((int(float(x)), int(float(y))))
        except Exception:
            continue
    return out


# ---------------------------------------------------------------- brushes (0.23)
# Brushes in the Octane render. They create normal lights; the intent
# (brush, points on the product) is stored as a tag on the rig, so the trace
# stays visible in the render image and can be dragged.
#   licht      matte lighting: light sits along the normal (click) or
#              bright at A, darker towards B (stroke)
#   spot       spot with target; circle: centre = target, edge = cone
TAG_INTENT = "SLKI"
TAG_PAINTVIS = "SLKH"      # 0.31: in the render image "lock" (fine, not selectable) / "hide"
AIMABLE = ("licht", "spot")      # direction freely selectable (0.24)
BRUSH_LABELS = {"licht": "Illuminate", "spot": "Spot"}


def intent_of(rig):
    import json
    raw = SC.read_tag(rig, TAG_INTENT)
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None


def set_intent(rig, brush, pts, dw=None, keep_dir=True):
    """Store the intent. dw: light direction chosen by the user (world,
    direction ball, 0.24) -- kept when the points are moved."""
    import json
    old = intent_of(rig) or {}
    d = {"b": brush, "p": [[round(float(v), 4) for v in (tuple(P) + tuple(N))] for P, N in pts]}
    if dw is not None:
        d["dw"] = [round(float(v), 5) for v in dw]
    elif keep_dir and old.get("dw") and old.get("b") == brush:
        d["dw"] = old["dw"]
    SC.set_tag(rig, TAG_INTENT, json.dumps(d, separators=(",", ":")))


def _up_hint(V):
    up = (0.0, 1.0, 0.0)
    return vec.norm(vec.sub(up, vec.scale(V, vec.dot(up, V))), (0.0, 1.0, 0.0))


# ---------------------------------------------------------------- distance of new lights (0.44.3.14)
NEW_DIST_UV = "qkLight.newDistance"      # "near" (default) | "far"
_NEW_DIST = {"mode": "near"}            # until restart (user value not yet defined)


def _uv_defined(name):
    try:
        return bool(int(lx.eval("query scriptsysservice userValue.isDefined ? {%s}" % name)))
    except Exception:
        return False


def new_distance_mode():
    """'near' or 'far' (⊘ -> New Lights Near)."""
    v = _NEW_DIST.get("mode") or "near"
    if _uv_defined(NEW_DIST_UV):
        try:
            v = str(lx.eval("user.value %s ?" % NEW_DIST_UV)).strip().lower() or v
        except Exception:
            pass
    return "far" if v == "far" else "near"


def set_new_distance_mode(mode):
    mode = "far" if str(mode).strip().lower() == "far" else "near"
    _NEW_DIST["mode"] = mode
    if _uv_defined(NEW_DIST_UV):
        try:
            lx.eval("user.value %s %s" % (NEW_DIST_UV, mode))
        except Exception as e:
            SC.log("New light distance: %s" % e)
    return mode


def _first_hit(scene, origin, D, tmax):
    """Distance of the first product hit from origin in direction D (up to
    tmax) or None -- only with a read product mesh (not for large
    models)."""
    try:
        from qkCore import raycast as RC
        leaves = _leaves(scene)
        if not leaves:
            return None
        t = float(RC.intersect_leaves([origin], [D], leaves, tmax=[float(tmax)])[0])
        return t if math.isfinite(t) else None
    except Exception as e:
        SC.log("New light distance (ray): %s" % e)
        return None


def new_light_distance(scene, pivot, D, at=None):
    """0.44.3.14 (Leonard: "in a product shot the lights are usually close
    to the product"): distance of a NEW light from the pivot in
    direction D. Near (default): 2 x size of the object at point at (the
    click; None = the product as a whole), at least 15 cm, never farther than
    before; another object on the way keeps it in front of it. Far: as
    before (60 % of the way to the studio sphere)."""
    from qkModel import bounds as BB
    C, R = SC.canvas_frame(scene)
    D = vec.norm(D)
    far = AL.default_distance(pivot, D, C, R)
    if new_distance_mode() == "far":
        return far
    try:
        boxes = SC.product_world_boxes(scene)
    except Exception as e:
        SC.log("New light distance (boxes): %s" % e)
        return far
    size = BB.object_size_at(boxes, at) if at is not None else None
    if not size:
        size = BB.product_size(boxes) or None
    if not size:
        return far
    near = AL.near_distance(size, far)
    obstacle, skip = None, 0.0
    if at is not None:
        skip = min(0.5 * size, 0.5 * near)              # the object itself does not count
        t = _first_hit(scene, vec.add(pivot, vec.scale(D, skip)), D, max(near - skip, 1e-6))
        obstacle = None if t is None else skip + t
    return AL.near_distance(size, far, obstacle=obstacle, skip=skip)


def solve_brush(scene, brush, hits, studio=False, dw=None):
    """hits: [(P, N, V, eye)] (1 or 2). Returns dict: type, az, el,
    pivot, dist (Area), size/stretch/rotation/beam optional.
    dw: fixed light direction (direction ball) instead of the brush rule."""
    C, R = SC.canvas_frame(scene)
    P, N, V, eye = hits[0]
    Q = hits[1] if len(hits) > 1 else None
    out = {}
    if dw is not None and brush in AIMABLE:
        D = vec.norm(tuple(dw))
        ltype = "spot" if brush == "spot" else ("kugel" if studio else _area_type("softbox"))
        pivot = P
        out.update(type=ltype, D=D, pivot=pivot)
        if brush == "spot":
            dist = new_light_distance(scene, P, D, at=P)
            out["dist"] = dist
            if Q is not None:
                rad = vec.length(vec.sub(Q[0], P))
                out["beam"] = max(3.0, min(150.0, math.degrees(2.0 * math.atan(rad / max(dist, 1e-3)))))
        az, el = PL.az_el_from_dir(D)
        out["az"], out["el"] = az, el
        if AL.is_area(ltype):
            out["dist"] = out.get("dist") or new_light_distance(scene, pivot, D, at=P)
        return out
    if brush == "licht":
        D = N
        if Q is not None:
            away = vec.sub(P, Q[0])
            if vec.length(away) > 1e-6:
                D = vec.norm(vec.add(N, vec.scale(vec.norm(away), 0.7)))
        out.update(type="kugel" if studio else _area_type("softbox"), D=D, pivot=P)
    elif brush == "spot":
        D = vec.norm(vec.add(vec.add(vec.scale(V, -0.8), vec.scale(_up_hint(V), 0.6)),
                             vec.scale(N, 0.4)))
        out.update(type="spot", D=D, pivot=P)
        dist = new_light_distance(scene, P, D, at=P)
        out["dist"] = dist
        if Q is not None:
            rad = vec.length(vec.sub(Q[0], P))
            out["beam"] = max(3.0, min(150.0, math.degrees(2.0 * math.atan(rad / max(dist, 1e-3)))))
    else:
        raise ValueError("Brush: %s" % brush)
    az, el = PL.az_el_from_dir(out["D"])
    out["az"], out["el"] = az, el
    if AL.is_area(out["type"]) and "dist" not in out:
        out["dist"] = new_light_distance(scene, out["pivot"], out["D"], at=P)
    return out


SPOT_HALF_MAX = 25.0       # 0.51.13: degrees -- a light pool needs at most this half cone (distance for it)


def _spot_far_enough(ov):
    """0.51.13 (Leonard, rim circled: narrow, vertical oval): live the
    spot stood 31 cm before a pool of 74 cm half width -- the cone hit its
    limit, the pool became narrow. Distance at least so that the pool fits
    in SPOT_HALF_MAX."""
    need = float(ov["b"]) / math.tan(math.radians(SPOT_HALF_MAX))
    if float(ov.get("L", 0.0)) < need:
        ov = dict(ov, L=need)
    return ov


def brush_apply(scene, brush, hits, rig=None, studio=False, tilt=None):
    """Apply brush licht | spot with 1-2 hits [(P, N, V, eye)]; rig =
    existing light of the same brush or None (new). Selects the rig and
    returns it. 0.43.9 extracted from studio.octaneBrush (AI)."""
    if brush == "spot":
        # 0.30: spot via its light pool (oval on the surface)
        P, N, V, eye = hits[0]
        r = vec.length(vec.sub(hits[1][0], P)) if len(hits) > 1 else None   # 0.44.4.6: core
        old = oval_of(rig) if rig is not None else None
        if old is not None:
            ov = dict(old, C=tuple(P), N=tuple(N))
            if r:
                bi0 = max(float(ov.get("bi", SPOT_CORE_FRAC * ov["b"])), 1e-6)
                ov["b"] = ov["b"] * r / bi0                 # edge in the same ratio
                ov["bi"] = r
            if tilt is not None:
                ov["th"] = math.radians(float(tilt))
            ov = _spot_far_enough(ov)
        else:
            ov = oval_from_core(scene, P, N, eye, r, th=tilt) if r else oval_default(scene, P, N, eye, th=tilt)
            ov = _spot_far_enough(ov)
            sol0 = oval_solve(ov)
            sol = {"type": "spot", "az": 0.0, "el": 45.0, "pivot": tuple(sol0["T"]),
                   "dist": vec.length(vec.sub(sol0["S"], sol0["T"]))}
            sol["az"], sol["el"] = PL.az_el_from_dir(vec.norm(vec.sub(sol0["S"], sol0["T"])))
            rig = apply_brush_light(scene, brush, sol, None)
        apply_oval(scene, rig, ov)
        SC.sync_intensities(scene)
        SC.run("select.item {%s} set" % rig.id)
        SC.log("Spot from light pool: %s" % rig.name)
        return rig
    if brush != "licht":
        raise ValueError("Brush: %s" % brush)
    dw = None
    if rig is not None:
        dw = (intent_of(rig) or {}).get("dw")
    sol = solve_brush(scene, brush, hits, studio=studio, dw=dw)
    rig = apply_brush_light(scene, brush, sol, rig)
    set_intent(rig, brush, [(h[0], h[1]) for h in hits])
    SC.sync_intensities(scene)
    SC.run("select.item {%s} set" % rig.id)
    SC.log("Brush %s: %s" % (BRUSH_LABELS.get(brush, brush), rig.name))
    return rig


def light_dir(scene, rig):
    """Direction from the lit point to the light (world)."""
    try:
        if SC.is_area_rig(rig) and SC.target_on(rig):
            aim = SC.target_aim(scene, rig)
            if aim is not None:
                return PL.dir_from_az_el(aim[0], aim[1])
        eff = SC.effective_values(scene, rig)
        return PL.dir_from_az_el(eff["az"], eff["el"])
    except Exception:
        return None


def _area_type(default):
    cur = SC.current_type()
    return cur if AL.is_area(cur) and cur not in ("spot", "strip") else default


def apply_brush_light(scene, brush, sol, rig=None):
    """Create a light (rig None) or change an existing one. Returns the rig."""
    ltype = sol["type"]
    area = AL.is_area(ltype)
    if rig is not None and (SC.is_area_rig(rig) != area):
        import studio_build as B
        rig = B.convert(scene, rig, ltype)
    if rig is None:
        cmd = "studio.addLight azimuth:%.4f elevation:%.4f type:%s" % (sol["az"], sol["el"], ltype)
        if area:
            P = sol["pivot"]
            cmd += " pivotX:%.6f pivotY:%.6f pivotZ:%.6f distance:%.4f" % (
                P[0], P[1], P[2], sol["dist"])
        SC.run(cmd)
        rig = next((it for it in scene.selected if SC.read_tag(it, SC.TAG_ROLE) == "rig"), None)
        if rig is None:
            raise RuntimeError("Light was not created.")
    else:
        if area and SC.target_on(rig) and SC.target_of(scene, rig) is not None:
            SC.set_pos_soft(SC.target_of(scene, rig), sol["pivot"])
            SC.set_light_pos(rig, PL.light_from_aim(sol["pivot"], sol["az"], sol["el"],
                                                    sol.get("dist", SC._f(rig, "slDistance", 1.0))))
        else:
            SC.set_chan_soft(rig, "slAzimuth", sol["az"])
            SC.set_chan_soft(rig, "slElevation", sol["el"])
            if area:
                SC.set_chan_soft(rig, "slDistance", sol["dist"])
                try:
                    SC.set_pos_soft(rig, sol["pivot"])
                except Exception as e:
                    SC.log("Brush: pivot %s" % e)
    for k, ch in (("size", "slSize"), ("stretch", "slStretch"), ("rotation", "slRotation"),
                  ("beam", "slBeam")):
        if k in sol:
            SC.set_chan_soft(rig, ch, float(sol[k]))
    if "beam" in sol:
        try:
            SC.push_spot(scene, rig)
        except Exception:
            pass
    if area:
        try:
            keep_clear(scene, rig)                       # 0.51.4: not into the model
        except Exception as e:
            SC.log("Keep clear: %s" % e)
    return rig


# ---------------------------------------------------------------- 0.51.4: distance to the model
# Leonard (Auto): "The Auto scene also creates lights that clip into the
# model. Could that be prevented automatically?" and "We can move area lights
# farther away by scrolling. Would it be possible for the reflections
# (lamps) to stay in the same places?"
_CLEAR = {"key": None, "t": 0.0, "boxes": []}
CLEAR_CACHE_S = 10.0


def _clear_boxes(scene, eye):
    """World boxes of the product meshes usable for the check (cached)."""
    import time as _t
    from qkCore import clearance as CLR
    key = (getattr(scene, "name", ""), tuple(round(float(v), 3) for v in eye))
    if _CLEAR["key"] != key or _t.time() - _CLEAR["t"] > CLEAR_CACHE_S:
        _CLEAR.update(key=key, t=_t.time(), boxes=CLR.usable_boxes(SC.product_world_boxes(scene), eye=eye))
    return _CLEAR["boxes"]


def _card_pose(scene, rig, eye):
    """(pivot, D, X, Y, size, stretch, dist) of a light's card (orbit)."""
    eff = SC.effective_values(scene, rig, eye)
    D, X, Y = MK.frame(eff["az"], eff["el"], eff.get("rotation", 0.0))
    piv = eff.get("pivot") or SC._world_pos(rig)
    return (piv, D, X, Y, float(eff["size"]), float(eff.get("stretch", 1.0)),
            SC._f(rig, "slDistance", 1.0))


def _solid_test(scene):
    """0.54.1: solid(pts) for qkCore.clearance -- a point is inside the model
    when rays in all six axis directions hit product
    geometry. None without read triangles (large models: then boxes as
    before)."""
    import numpy as np
    from qkCore import clearance as CLR
    from qkCore import raycast as RC
    leaves = _leaves(scene)
    if not leaves:
        return None

    def solid(pts):
        P = np.asarray(pts, dtype=np.float64).reshape(-1, 3)
        O = np.repeat(P, 6, axis=0)
        Dd = np.tile(CLR.AXES, (len(P), 1))
        return CLR.enclosed(RC.intersect_leaves(O, Dd, leaves))
    return solid


def _sphere_room(scene, piv, D):
    """0.54.1: distance up to which a light, from the pivot, is still inside the
    studio sphere (live 24.11.: outside, the sphere hides it and the
    light stays dark in the render), or None without studio."""
    if SC.find_by_role(scene, "canvas") is None:
        return None
    from qkCore import placement as PL
    C, R = SC.canvas_frame(scene)
    s = PL.sphere_exit(piv, D, C, R)
    return None if s is None else SPHERE_ROOM * vec.length(vec.sub(s, piv))


SPHERE_ROOM = 0.95         # 0.54.1: keep_clear may push this far towards the studio sphere


def keep_clear(scene, rig, dist=None):
    """Smallest distance >= dist (default: the current one) at which the light's
    card lies outside the product boxes, and sets it. Orbit only
    (target/free: there the user decides the position). Returns the distance.
    0.54.1: inside a box only what is really inside the model counts
    (_solid_test), and it is pushed out at most to just before the
    studio sphere."""
    from qkCore import clearance as CLR
    if not SC.is_area_rig(rig) or SC.place_mode(rig) != "orbit":
        return dist
    eye = camera_rays(scene)[0]
    piv, D, X, Y, size, stretch, cur = _card_pose(scene, rig, eye)
    want = cur if dist is None else float(dist)
    room = _sphere_room(scene, piv, D)
    d_max = CLR.D_MAX if room is None else max(room, want)
    d = CLR.min_distance(piv, D, X, Y, size, stretch, _clear_boxes(scene, eye), want, d_max=d_max,
                         solid=_solid_test(scene))
    if d is None:
        if room is not None:
            SC.log("%s: no free place before the studio sphere -- stays at %.2f m" % (rig.name, want))
        return want
    if abs(d - cur) > 1e-6:
        SC.set_chan_soft(rig, "slDistance", d)
    if d > want * 1.001:
        SC.log("%s: %.2f m instead of %.2f m, so it does not cut into the model" % (rig.name, d, want))
    return d


def _lamps_keep_begin(scene, rig):
    """Card coordinates of all image-buffer points before a change (for
    _lamps_keep_end) or None (no lamps)."""
    import numpy as np
    if not SC.is_area_rig(rig) or not SC.has_lamps(rig) or _GB.key is None:
        return None
    P, N, ok = _gb_filled()
    idx = np.flatnonzero(ok)
    if not len(idx):
        return None
    Pf = np.asarray(P, dtype=np.float64).reshape(-1, 3)[idx]
    Nf = np.asarray(N, dtype=np.float64).reshape(-1, 3)[idx]
    eye = camera_rays(scene)[0]
    cm = card_map(scene, rig, Pf, Nf, eye)
    if cm is None:
        return None
    return {"P": Pf, "N": Nf, "eye": eye, "x": np.asarray(cm[0]), "y": np.asarray(cm[1])}


def _lamps_keep_end(scene, rig, st):
    """Move (and scale) lamps so that their reflection stays at the same
    image positions."""
    from qkCore import clearance as CLR
    if st is None:
        return
    cm = card_map(scene, rig, st["P"], st["N"], st["eye"])
    if cm is None:
        return
    lamps = SC.lamp_dicts(rig)
    moved = 0
    for i, new in enumerate(CLR.lamp_shift(st["x"], st["y"], cm[0], cm[1], lamps)):
        if new is None:
            continue
        lo, hi = SC.SPOT_LIMITS["size"]
        SC.spot_edit(scene, rig, i, {"x": new[0], "y": new[1], "size": max(lo, min(hi, new[2]))})
        moved += 1
    if moved:
        SC.push_scrim(scene, rig)


# ---------------------------------------------------------------- overlay data (0.23)
def _rig_rgb(rig):
    try:
        if SC.get_chan_soft(rig, "slUseKelvin", 1):
            rgb = AL.PH.kelvin_rgb_wb(SC._f(rig, "slKelvin", 5600.0))
        else:
            rgb = (1.0, 1.0, 1.0)
        t = SC.tint_of(rig)
        c = [rgb[i] * t[i] for i in range(3)]
        m = max(max(c), 1e-6)
        return tuple(min(1.0, v / m) for v in c)
    except Exception:
        return (1.0, 0.9, 0.7)


def overlay_data(scene, lights=False):
    """Everything the render-image overlay draws (pixels of the render resolution).
    lights=True: plus the lights themselves (0.26, light_geometry)."""
    cr = camera_rays(scene)
    sel = set(it.id for it in scene.selected)
    rigs = SC.all_rigs(scene)                            # 0.50.0: search once instead of four times
    out = []
    for rig in rigs:
        try:
            d = {"id": rig.id, "name": rig.name, "rgb": _rig_rgb(rig), "sel": rig.id in sel,
                 "pts": [], "handles": [], "vis": paint_vis(rig)}
            it = intent_of(rig)
            if not it:
                continue
            d["kind"] = it.get("b", "licht")
            for i, v in enumerate(it.get("p", [])):
                q = project(scene, tuple(v[0:3]), cr)
                if q is not None:
                    d["handles"].append((q[0], q[1], "AB"[min(i, 1)]))
                    d["pts"].append((q[0], q[1], float(i), True))
            if d["kind"] == "spot":
                d["beam"] = SC._f(rig, "slBeam", 30.0)
                ov = oval_of(rig)
                if ov is not None:
                    try:
                        op = oval_pixels(scene, ov, cr)
                        try:
                            op["foot"] = spot_footprint(scene, rig, cr)
                        except Exception as e:
                            SC.log("Light pool (geometry) %s: %s" % (rig.name, e))
                        d["oval"] = op
                        d["handles"] = op["handles"]
                        d["pts"] = [(q[0], q[1], 0.0, True) for q in op["outer"]]
                    except Exception as e:
                        SC.log("Light pool %s: %s" % (rig.name, e))
            if d["kind"] in AIMABLE:
                D = light_dir(scene, rig)
                if D is not None:
                    X, Y, Z = cr[1], cr[2], cr[3]
                    d["dir"] = (vec.dot(D, X), vec.dot(D, Y), vec.dot(D, Z))
            if d["handles"]:
                out.append(d)
        except Exception as e:
            SC.log("Overlay %s: %s" % (rig.name, e))
    try:
        calibrate(scene)
    except Exception:
        pass
    fxl = []
    if _GB.key is not None and _GB.ok.any():
        for rig in rigs:
            try:
                if paint_vis(rig) == "hide":
                    continue
                sel_this = rig.id in sel
                # 0.32.4: only the selected light; pure background lights never
                if not sel_this or SC.vis_mode(rig) == 2:
                    continue
                fd = fx_data(scene, rig, cr, full=sel_this)
                # 0.44.3: also without outline if the centre is in the image -- a
                # large light whose reflection covers the whole surface has
                # no edge in the image and otherwise lost ring, name and handles (LIVE)
                if fd is not None and (fd["border"] or fd["core"] or fd.get("centre")):
                    fxl.append({"id": rig.id, "name": rig.name, "rgb": _rig_rgb(rig), "sel": sel_this,
                                "vis": paint_vis(rig), "fx": fd})
            except Exception as e:
                SC.log("Effect %s: %s" % (rig.name, e))
    # 0.44.3.9 (Leonard: "when the selection tool is active, show lights as small
    # symbols and the full graphic only after selection"): per light the
    # image point where it sits (pin, else reference point) -- cheap, also for
    # unselected lights
    marks = []
    for rig in rigs:
        try:
            pv = paint_vis(rig)
            if pv == "hide":
                continue
            q = _rig_seed(scene, rig, cr)
            if q is None or not (0.0 <= q[0] < cr[6] and 0.0 <= q[1] < cr[7]):
                continue
            marks.append({"id": rig.id, "name": rig.name, "rgb": _rig_rgb(rig), "sel": rig.id in sel,
                          "vis": pv, "type": SC.rig_type(rig), "at": (float(q[0]), float(q[1]))})
        except Exception as e:
            SC.log("Light symbol %s: %s" % (rig.name, e))
    res = {"res": (cr[6], cr[7]), "lights": out, "cal_ok": calibration_ok(), "fx": fxl, "marks": marks,
           "all": [(r.id, r.name, paint_vis(r)) for r in rigs],
           "map": _CAL["map"], "ores": _CAL.get("ores") if not calibration_ok() else (cr[6], cr[7])}
    if lights:
        try:
            res["geo"] = light_geometry(scene, cr)
        except Exception as e:
            SC.log("Lights in view: %s" % e)
    return res


# ---------------------------------------------------------------- Octane light settings (0.25)
# Channels on the area light (read LIVE 0.24): oc_lightPassId (int),
# oc_analyticLight (+ SpreadAngle/-Hardness/FalloffRadius/Normalize),
# oc_castShadows, oc_visibleOnSpecular, oc_general_visibility (float),
# oc_doubleSided, oc_octaneLight (bool, meaning still unclear).
# Studio lights (sphere) are in the baked HDR and do not have these
# settings individually.
LIGHT_PROPS = (  # key, channel, type, label
    ("lightId", "oc_lightPassId", "int", "Light ID"),
    ("analytic", "oc_analyticLight", "bool", "Analytic Light"),
    ("shadows", "oc_castShadows", "bool", "Casts Shadows"),
    ("specular", "oc_visibleOnSpecular", "bool", "Visible in Reflections"),
    ("camera", "oc_general_visibility", "vis", "Visible to Camera"),
    ("doubleSided", "oc_doubleSided", "bool", "Double-Sided"),
    ("sampling", "oc_samplingRate", "float", "Sampling Rate"),       # 0.35.10
)


def light_props(scene, rig):
    """{key: value} of the Octane settings (None for studio lights)."""
    L = SC.area_light_for(scene, rig) if SC.is_area_rig(rig) else None
    if L is None:
        return None
    out = {}
    for key, ch, typ, _lab in LIGHT_PROPS:
        v = SC.get_chan_soft(L, ch, None)
        if v is None:
            continue
        if typ == "int":
            out[key] = int(v)
        elif typ == "float":
            out[key] = float(v)
        elif typ == "vis":
            out[key] = float(v) > 0.5
        else:
            out[key] = bool(int(v))
    return out


def set_light_prop(scene, rig, key, value):
    L = SC.area_light_for(scene, rig) if SC.is_area_rig(rig) else None
    if L is None:
        raise RuntimeError("HDR lights have no Octane settings of their own "
                           "(they are part of the studio HDR).")
    for k, ch, typ, _lab in LIGHT_PROPS:
        if k == key:
            if typ == "int":
                v = max(1, min(20, int(round(float(value)))))
            elif typ == "float":
                v = max(0.0, min(10000.0, float(value)))
            elif typ == "vis":
                v = 1.0 if float(value) > 0.5 else 0.0
            else:
                v = 1 if float(value) > 0.5 else 0
            if not SC.set_chan_soft(L, ch, v):
                raise RuntimeError("Channel %s not set" % ch)
            # Octane honours a light's Octane settings (including the
            # light ID) only with "Octane Light" on (fact from YT Bridge, 0.30)
            SC.set_chan_soft(L, "oc_octaneLight", 1)
            return v
    raise ValueError("Unknown: %s" % key)


def effect_info(scene, rig):
    """Data for the effect menu in the render image."""
    info = {"id": rig.id, "name": rig.name, "studio": not SC.is_area_rig(rig),
            "ev": math.log(max(SC._f(rig, "slIntensity", 4.0), 1e-6), 2.0),
            "size": SC._f(rig, "slSize", 20.0), "hardness": SC._f(rig, "slHardness", 0.35),
            "beam": SC._f(rig, "slBeam", 30.0) if (SC.is_area_rig(rig) and SC.target_on(rig)
                                                    and SC.rig_type(rig) == "spot") else None,
            "props": light_props(scene, rig), "kind": None, "gel": ""}
    it = intent_of(rig)
    info["kind"] = it.get("b") if it else None
    cur = SC.tint_of(rig)
    info["gel"] = next((g[0] for g in SC.GELS if all(abs(a - b) < 1e-3 for a, b in zip(cur, g[2:]))), "")
    try:
        import numpy as np
        from qkCore import lobe
        params = SC.spot_params_of(scene, rig)
        if params.get("spot_mix", 0.0) > 0.0:
            st = float(SC.effective_values(scene, rig).get("stretch", 1.0))
            w = 160
            h = max(24, min(160, int(w / max(st, 0.2))))
            img = lobe.card_rgb(params, w, h)
            info["card"] = (w, h, np.clip(img, 0.0, None))
    except Exception as e:
        SC.log("Effect menu, card: %s" % e)
    return info


# ---------------------------------------------------------------- lights in the image (0.26)
# Draw the lights themselves in correct perspective into the render image: areas
# as quads (with their gradient texture), spots with cone, studio lights as
# outline on the studio sphere. Occlusion via octane.rayCast (depth of the
# product at the pixel vs. depth of the light point). Lights outside the image
# get an arrow at the edge.
NEAR = 0.01
_CARD_CACHE = {}


def _cam(cr, P):
    eye, X, Y, Z = cr[0], cr[1], cr[2], cr[3]
    d = vec.sub(P, eye)
    return (vec.dot(d, X), vec.dot(d, Y), -vec.dot(d, Z))


def _cam_to_pix(cr, c):
    qx, qy = CL.tan_to_pix(cr, c[0] / c[2], c[1] / c[2])
    return (float(qx), float(qy))


def _clip_poly(cr, pts, closed=True):
    """Clip polygon (world) at the near plane and project it."""
    cs = [_cam(cr, P) for P in pts]
    out = []
    n = len(cs)
    rng = range(n) if closed else range(n - 1)
    for i in rng:
        a, b = cs[i], cs[(i + 1) % n]
        ina, inb = a[2] >= NEAR, b[2] >= NEAR
        if ina:
            out.append(a)
        if ina != inb:
            t = (NEAR - a[2]) / (b[2] - a[2])
            out.append(tuple(a[k] + (b[k] - a[k]) * t for k in range(3)))
    if not closed and cs and cs[-1][2] >= NEAR:
        out.append(cs[-1])
    return [_cam_to_pix(cr, c) for c in out]


def _offscreen(cr, P):
    c = _cam(cr, P)
    W, H = cr[6], cr[7]
    if c[2] >= NEAR:
        q = _cam_to_pix(cr, c)
        if 0 <= q[0] < W and 0 <= q[1] < H:
            return None
    dx, dy = c[0], -c[1]
    L = math.hypot(dx, dy) or 1.0
    return (dx / L, dy / L, c[2] < NEAR)


def _hidden(scene, cr, P):
    """True if the product at the pixel of P lies in front of P."""
    c = _cam(cr, P)
    if c[2] < NEAR:
        return False
    q = _cam_to_pix(cr, c)
    W, H = cr[6], cr[7]
    if not (0 <= q[0] < W and 0 <= q[1] < H):
        return False
    if _MESH.get("big"):
        # 0.35.20: large model -- image buffer instead of Octane (130-250 ms per ray)
        g = _gb_at(cr, q[0], q[1]) if gbuffer_ready() else None
        if g is None:
            return False
        Ph = g[0]
        depth = _cam(cr, Ph)[2]
    else:
        try:
            _N, Ph, depth = octane_raycast(*to_octane(q[0], q[1]))
        except Exception:
            return False
    if not depth > 0.0:
        return False
    C, R = SC.canvas_frame(scene)
    if vec.length(vec.sub(Ph, C)) > 0.98 * R:      # studio sphere/background: does not occlude
        return False
    return c[2] > depth + 1.0e-3


def _card_img(scene, rig, eff):
    try:
        params = SC.spot_params_of(scene, rig, eff)
        if params.get("spot_mix", 0.0) <= 0.0:
            return None
        from qkCore import lobe
        st = max(float(eff.get("stretch", 1.0)), 0.1)
        w = 96
        h = max(16, min(160, int(w / st)))
        key = (rig.id, w, h, repr(sorted((k, repr(v)) for k, v in params.items())))
        if key not in _CARD_CACHE:
            if len(_CARD_CACHE) > 32:
                _CARD_CACHE.clear()
            import numpy as np
            img = lobe.card_rgb(params, w, h)
            m = max(float(img.max()), 1e-6)
            _CARD_CACHE[key] = (w, h, (np.clip(img / m, 0, 1) ** (1 / 2.2) * 255).astype("uint8"))
        return _CARD_CACHE[key]
    except Exception as e:
        SC.log("Lights in view (card): %s" % e)
        return None


def light_geometry(scene, cr=None, occlusion=True):
    cr = cr or camera_rays(scene)
    eye = cr[0]
    C, R = SC.canvas_frame(scene)
    sel = set(it.id for it in scene.selected)
    for r in SC.rigs_from_selection(scene):
        sel.add(r.id)
    out = []
    for rig in SC.all_rigs(scene):
        try:
            g = {"id": rig.id, "name": rig.name, "rgb": _rig_rgb(rig), "sel": rig.id in sel,
                 "vis": paint_vis(rig)}
            if g["vis"] == "hide":
                continue
            eff = SC.effective_values(scene, rig, eye)
            if SC.is_area_rig(rig):
                L = SC.area_light_for(scene, rig)
                if L is None:
                    continue
                aim = SC.target_aim(scene, rig) if SC.target_on(rig) else None
                if aim is not None:
                    az, el, dist, piv = aim
                else:
                    az, el = eff["az"], eff["el"]
                    dist = SC._f(rig, "slDistance", 1.0)
                    piv = eff.get("pivot") or SC._world_pos(rig)
                D, X, Y = MK.frame(az, el, eff.get("rotation", 0.0))
                m = lx.object.Matrix(L.channel("worldMatrix").get()).Get4()
                cen = tuple(m[3][:3])
                w = float(L.channel("width").get())
                h = float(L.channel("height").get())
                LX, LY = tuple(m[0][:3]), tuple(m[1][:3])
                shape = str(SC.get_chan_soft(L, "shape", "rectangle"))
                if shape in ("ellipse", "disc", "1", "2"):
                    ring = [vec.add(cen, vec.add(vec.scale(LX, 0.5 * w * math.cos(a)),
                                                 vec.scale(LY, 0.5 * h * math.sin(a))))
                            for a in [k * 2 * math.pi / 32 for k in range(32)]]
                else:
                    ring = [vec.add(vec.add(cen, vec.scale(LX, sx * 0.5 * w)), vec.scale(LY, sy * 0.5 * h))
                            for sx, sy in ((-1, 1), (1, 1), (1, -1), (-1, -1))]
                g["kind"] = "area"
                g["poly"] = _clip_poly(cr, ring)
                g["front"] = vec.dot(vec.sub(eye, cen), vec.scale(D, -1.0)) > 0.0
                # texture: card corners in the kit frame (x right, y up, viewed from outside)
                hh = dist * math.tan(math.radians(min(eff["size"], 179.0)) * 0.5)
                hw = hh * float(eff.get("stretch", 1.0))
                cc = vec.add(piv, vec.scale(D, dist))
                if vec.length(vec.sub(cc, cen)) < 0.02 * max(hw, hh, 1e-3) + 1e-3:
                    corners = [vec.add(vec.add(cc, vec.scale(X, sx * hw)), vec.scale(Y, sy * hh))
                               for sx, sy in ((-1, 1), (1, 1), (1, -1), (-1, -1))]
                    if all(_cam(cr, P)[2] >= NEAR for P in corners):
                        img = _card_img(scene, rig, eff)
                        if img is not None:
                            g["tex"] = img
                            g["tex_quad"] = [_cam_to_pix(cr, _cam(cr, P)) for P in corners]
                if SC.target_on(rig):
                    T = piv
                    beam = SC._f(rig, "slBeam", 30.0)
                    rad = dist * math.tan(math.radians(min(beam, 170.0)) * 0.5)
                    circ = [vec.add(T, vec.add(vec.scale(X, rad * math.cos(a)), vec.scale(Y, rad * math.sin(a))))
                            for a in [k * 2 * math.pi / 32 for k in range(32)]]
                    g["cone"] = {"circle": _clip_poly(cr, circ),
                                 "lines": [_clip_poly(cr, [cen, circ[k]], closed=False) for k in (0, 8, 16, 24)],
                                 "target": _clip_poly(cr, [T, T], closed=False)[:1]}
                anchor = cen
                samples = [cen] + [vec.add(cen, vec.scale(vec.sub(P, cen), 0.7)) for P in ring[::max(1, len(ring) // 4)]][:4]
            else:
                if not SC.find_by_role(scene, "canvas"):
                    continue
                D, X, Y = MK.frame(eff["az"], eff["el"], eff.get("rotation", 0.0))
                av = math.radians(max(float(eff["size"]), 0.5))
                au = av * float(eff.get("stretch", 1.0))
                ring = []
                for k in range(48):
                    a = k * 2 * math.pi / 48
                    x, y = au * math.cos(a), av * math.sin(a)
                    gm = math.hypot(x, y)
                    t = vec.norm(vec.add(vec.scale(X, x), vec.scale(Y, y)), X)
                    d = vec.add(vec.scale(D, math.cos(gm)), vec.scale(t, math.sin(gm)))
                    ring.append(vec.add(C, vec.scale(d, R)))
                g["kind"] = "kugel"
                g["poly"] = _clip_poly(cr, ring)
                anchor = vec.add(C, vec.scale(D, R))
                samples = [anchor]
            g["off"] = _offscreen(cr, anchor)
            a2 = _cam(cr, anchor)
            g["anchor"] = _cam_to_pix(cr, a2) if a2[2] >= NEAR else None
            g["hidden"] = bool(occlusion and any(_hidden(scene, cr, P) for P in samples[:1]))
            out.append(g)
        except Exception as e:
            SC.log("Lights in view %s: %s" % (rig.name, e))
    return out


# ---------------------------------------------------------------- light effect in the image (0.28)
# G-buffer: per grid point position/normal on the product, via
# octane.rayCast (LIVE 0.27: ~0.8 ms per ray). Filled step by step
# (coarse -> fine) and kept until camera or resolution change.
GB_MARGIN = (0.0, 0.0, 0.0, 0.0)   # 0.35.1: margin left, top, right, bottom (fraction of the image)
GB_MAX = 2.5                       # at most as many cells as GB_TARGET * GB_MAX
GB_TARGET = 22000         # ~ grid points (16:9 -> 198 x 111); 0.32.4: tiles make it fast


class _GBuf(object):
    def __init__(self):
        self.key = None
        self.order = []
        self.pos = 0


_GB = _GBuf()


def _gb_key(scene, cr):
    cam = SC.render_camera(scene)
    m = lx.object.Matrix(cam.channel("worldMatrix").get()).Get4()
    # 0.35: product changed -> new image buffer
    tris = product_mesh(scene)[0]
    mk = hash(_MESH.get("fp")) if _MESH.get("big") else id(tris)      # 0.36
    return _cal_key(cr) + tuple(round(v, 4) for row in m for v in row[:3]) + (mk,) \
        + tuple(round(float(v), 2) for v in GB_MARGIN)


def set_margin(left, top, right, bottom):
    """Compute the image buffer beyond the image edge (0.35.1) -- there the
    kit window still shows handles/lines. Fractions of the image, 0 .. 0.6."""
    global GB_MARGIN
    q = lambda v: round(min(max(float(v), 0.0), 0.6) * 20.0) / 20.0
    GB_MARGIN = (q(left), q(top), q(right), q(bottom))


def gb_rect():
    """(x0, y0, x1, y1) of the image buffer in kit pixels (margin included)."""
    return (getattr(_GB, "x0", 0.0), getattr(_GB, "y0", 0.0), getattr(_GB, "x1", 1.0), getattr(_GB, "y1", 1.0))


def _gb_reset(scene, cr, key):
    import numpy as np
    W, H = cr[6], cr[7]
    ml, mt, mr, mb = GB_MARGIN
    x0, y0, x1, y1 = -ml * W, -mt * H, W * (1.0 + mr), H * (1.0 + mb)
    fw, fh = (x1 - x0) / W, (y1 - y0) / H
    dens = min(1.0, math.sqrt(GB_MAX / max(fw * fh, 1e-6)))     # thin out cells per image pixel if needed
    gw0 = math.sqrt(GB_TARGET * W / H) * dens
    gw = max(16, int(round(gw0 * fw)))
    gh = max(9, int(round(gw0 * H / W * fh)))
    _GB.key, _GB.gw, _GB.gh = key, gw, gh
    _GB.x0, _GB.y0, _GB.x1, _GB.y1 = x0, y0, x1, y1
    _GB.P = np.zeros((gh, gw, 3))
    _GB.N = np.zeros((gh, gw, 3))
    _GB.ok = np.zeros((gh, gw), dtype=bool)
    _GB.done = np.zeros((gh, gw), dtype=bool)
    _GB.mid = np.full((gh, gw), -1, dtype=np.int32)      # 0.35.10: object per grid point
    _GB.dist, _GB.splat_pos, _GB.splat_big = None, 0, []  # 0.35.20: grid projection
    _GB.tri = np.full((gh, gw), -1, dtype=np.int64)       # 0.35.20: triangle per cell (large models)
    _GB.exr = None                                        # 0.36: geometry from the Octane render
    import time as _t
    _GB.key_t = _t.time()                                 # 0.37: since when this view has been still
    order, seen = [], set()
    for step in (8, 4, 2, 1):               # coarse -> fine
        for j in range(0, gh, step):
            for i in range(0, gw, step):
                if (i, j) not in seen:
                    seen.add((i, j))
                    order.append((i, j))
    _GB.order, _GB.pos = order, 0
    # 0.35.1: occlusion of the reflection rays (distance to the first product
    # hit, inf = free) -- computed in small chunks after the image buffer
    _GB.occ = np.full((gh, gw), np.inf)
    _GB.occ_idx, _GB.occ_pos, _GB.occ_done = None, 0, False


_MESH = {"key": None, "t": 0.0, "tris": None, "nrm": None}


def _mesh_fp(scene):
    """Cheap fingerprint of the product meshes (0.35): point/polygon count,
    placement, render toggle -- instead of rereading everything every few seconds."""
    fp = []
    for it in scene.iterItems("mesh"):
        if SC.read_tag(it, SC.TAG_ROLE) in STUDIO_ROLES:
            continue
        try:
            geo = modo.Mesh(it).geometry
            m = lx.object.Matrix(it.channel("worldMatrix").get()).Get4()
            fp.append((it.id, str(SC.get_chan_soft(it, "render", "default")),
                       len(geo.vertices), len(geo.polygons),
                       tuple(round(v, 5) for row in m for v in row)))
        except Exception:
            continue
    return tuple(fp)


MESH_CHECK_S = 1.0          # check the fingerprint at most this often
MESH_POLY_LIMIT = 150000    # 0.35.18: above this the kit does NOT read the model itself (CAD:
                            # reading in Python took minutes -> Modo hung); then
                            # Octane's raycast for the image buffer, no occlusion/spot pool
MESH_MAX_AGE = 120.0        # reread at the latest then (points moved)
MESH_QUIET_S = 5.0          # 0.50.0: without a reported change check the fingerprint only this often


def _event_token():
    """Counter value of the scene listeners (qkLight_lx.events) or None."""
    try:
        from qkLight_lx import events as EV
        return EV.token()
    except Exception:
        return None


def product_mesh(scene):
    """(triangles, corner normals) of the product, cached (0.32; 0.35: by
    fingerprint instead of every 10 s)."""
    import time as _t
    import numpy as np
    from qkCore import raycast as RC
    key = getattr(scene, "name", "")
    now = _t.time()
    max_age = 1e12 if _MESH.get("big") else MESH_MAX_AGE     # 0.35.20: large models only on change
    if _MESH.get("loading") and _MESH.get("key") == key and now - _MESH.get("checked", 0.0) < MESH_CHECK_S:
        return None, None
    if _MESH.get("valid") and _MESH["key"] == key and now - _MESH["t"] < max_age:
        if now - _MESH.get("checked", 0.0) < MESH_CHECK_S:
            return _MESH["tris"], _MESH["nrm"]
        # 0.50.0 (Review 0.49, A4): the fingerprint costs in large scenes
        # ~10 ms per second (live: 155 meshes). If Modo reported nothing since the
        # last check, every MESH_QUIET_S is enough.
        tok = _event_token()
        if tok is not None and tok == _MESH.get("tok") and now - _MESH.get("fp_t", 0.0) < MESH_QUIET_S:
            _MESH["checked"] = now
            return _MESH["tris"], _MESH["nrm"]
        _MESH["tok"], _MESH["fp_t"] = tok, now
        fp = _mesh_fp(scene)
        _MESH["checked"] = now
        if fp == _MESH.get("fp"):
            return _MESH["tris"], _MESH["nrm"]
    else:
        fp = _mesh_fp(scene)
    total = sum(int(f[3]) for f in fp if f[1] != "off")
    if total > MESH_POLY_LIMIT:
        # 0.36: large model -- geometry comes from the running Octane render
        # (info passes position/normal as EXR, studio_octgeo); the kit no longer
        # reads triangles (0.35.20 needed ~15 s for that).
        if _MESH.get("fp") != fp or not _MESH.get("big"):
            SC.log("Product has %d polygons: geometry comes from the Octane render." % total)
        _MESH.update(key=key, t=now, checked=now, fp=fp, tris=None, nrm=None, tm=None, cen=None,
                     valid=True, big=True, loading=False, total=total)
        _TRIS.update(tris=None, key=key, t=now)
        return None, None
    tl, nl, ml, il = [], [], [], []
    for it in scene.iterItems("mesh"):
        if SC.read_tag(it, SC.TAG_ROLE) in STUDIO_ROLES:
            continue
        try:
            if str(SC.get_chan_soft(it, "render", "default")) == "off":
                continue
            geo = modo.Mesh(it).geometry
            pts = [tuple(v.position) for v in geo.vertices]
            if not pts:
                continue
            polys = [[v.index for v in p.vertices] for p in geo.polygons]
            m = lx.object.Matrix(it.channel("worldMatrix").get()).Get4()
            M = np.asarray([row[:3] for row in m[:3]], dtype=np.float64)
            T = np.asarray(m[3][:3], dtype=np.float64)
            wp = np.asarray(pts, dtype=np.float64) @ M + T
            tri = RC.triangulate(wp, polys)
            nrm = RC.smooth_normals(wp, polys)
            if len(tri) and len(nrm) == len(tri):
                tl.append(tri)
                nl.append(nrm)
                ml.append(np.full(len(tri), len(ml), dtype=np.int32))   # 0.35.10: object per triangle
                il.append(it.id)                         # 0.44.3.11: item per object index (sketch)
        except Exception as e:
            SC.log("Product mesh %s: %s" % (it.name, e))
    tris = np.concatenate(tl) if tl else None
    nrm = np.concatenate(nl) if nl else None
    tm = np.concatenate(ml) if ml else None
    old = _MESH.get("tris")
    if old is not None and tris is not None and old.shape == tris.shape and np.array_equal(old, tris):
        tris, nrm = old, _MESH["nrm"]          # unchanged: keep image buffer/pool
    _MESH.update(key=key, t=now, checked=now, fp=fp, tris=tris, nrm=nrm, tm=tm, cen=None,
                 valid=True, big=False, loading=False, ids=il)
    _TRIS.update(tris=tris, key=key, t=now)
    return tris, nrm


_BIG = {}
BIG_POLYS_PER_SLICE = 3000
SPLAT_PAIRS = 400000      # cell pairs per chunk (~0.1 s)


def big_load_step(scene, budget_s=0.06):
    """Read a large model a bit further. Returns the fraction 0..1."""
    import time as _t
    import itertools
    import numpy as np
    from qkCore import raycast as RC
    st = _BIG
    if not st or not st.get("items"):
        return 1.0
    t0 = _t.time()
    while _t.time() - t0 < budget_s:
        if st["cur"] is None:
            if st["i"] >= len(st["items"]):
                break
            try:
                it = scene.item(st["items"][st["i"]])
                geo = modo.Mesh(it).geometry
                pts = np.asarray([tuple(v.position) for v in geo.vertices], dtype=np.float64)
                m = lx.object.Matrix(it.channel("worldMatrix").get()).Get4()
                M = np.asarray([row[:3] for row in m[:3]], dtype=np.float64)
                T = np.asarray(m[3][:3], dtype=np.float64)
                st["cur"] = {"wp": pts @ M + T if len(pts) else pts, "gen": iter(geo.polygons), "polys": []}
            except Exception as e:
                SC.log("Product mesh: %s" % e)
                st["i"] += 1
            continue
        cur = st["cur"]
        chunk = [[v.index for v in p.vertices] for p in itertools.islice(cur["gen"], BIG_POLYS_PER_SLICE)]
        cur["polys"].extend(chunk)
        st["done_polys"] += len(chunk)
        if len(chunk) < BIG_POLYS_PER_SLICE:                     # mesh done
            if len(cur["wp"]) and cur["polys"]:
                tri = RC.triangulate(cur["wp"], cur["polys"])
                if len(tri):
                    st["tl"].append(tri)
                    st["ml"].append(np.full(len(tri), st["i"], dtype=np.int32))
            st["cur"] = None
            st["i"] += 1
    frac = min(1.0, st["done_polys"] / float(max(st["total"], 1)))
    if st["i"] >= len(st["items"]) and st["cur"] is None:
        tris = np.concatenate(st["tl"]) if st["tl"] else None
        tm = np.concatenate(st["ml"]) if st["ml"] else None
        now = _t.time()
        _MESH.update(key=st["key"], t=now, checked=now, fp=st["fp"], tris=tris, nrm=None, tm=tm,
                     cen=None, valid=True, big=True, loading=False)
        _TRIS.update(tris=tris, key=st["key"], t=now)
        SC.log("Product read: %d triangles in %.1f s" % (0 if tris is None else len(tris),
                                                              now - st.get("t0", now)))
        st["items"] = []
        return 1.0
    note("Reading large model … %d %%" % int(100 * frac))
    return frac


def _gb_step_splat(scene, cr, tris, budget_s):
    """0.35.20: image buffer of large models by projection into the grid
    (qkCore.raycast.splat_cells), large triangles afterwards via raycast."""
    import time as _t
    import numpy as np
    from qkCore import raycast as RC
    eye, X, Y, Z, hw, hh, W, H = cr
    E = np.asarray(eye, dtype=np.float64)
    Xa, Ya, Za = np.asarray(X), np.asarray(Y), np.asarray(Z)
    sx, sy = (_GB.x1 - _GB.x0) / _GB.gw, (_GB.y1 - _GB.y0) / _GB.gh
    if getattr(_GB, "dist", None) is None:
        ci, cj = np.meshgrid(np.arange(_GB.gw), np.arange(_GB.gh))
        u, v = CL.cont_to_tan(cr, _GB.x0 + (ci.ravel() + 0.5) * sx, _GB.y0 + (cj.ravel() + 0.5) * sy)
        D = u[:, None] * Xa[None] + v[:, None] * Ya[None] - Za[None]
        _GB.dirs = D / np.linalg.norm(D, axis=1)[:, None]
        _GB.dist = np.full((_GB.gh, _GB.gw), np.inf)
        _GB.splat_pos, _GB.splat_big = 0, []
        _GB.tcr = np.full((len(tris), 3), -1e9, dtype=np.float32)   # centre/radius in the grid
    tm = _MESH.get("tm")
    t0 = _t.time()
    n = len(tris)
    chunk = 50000
    while _GB.splat_pos < n and _t.time() - t0 < budget_s:
        a = _GB.splat_pos
        b = min(n, a + chunk)
        T = tris[a:b]
        rel = T - E[None, None, :]
        cx, cy, cz = rel @ Xa, rel @ Ya, -(rel @ Za)
        behind = (cz < 1e-4).any(axis=1)
        czs = np.where(cz < 1e-4, 1e-4, cz)
        _S = CL.shift(cr)
        col = ((((cx / czs - _S[0]) / hw) + 1.0) * 0.5 * W - _GB.x0) / sx - 0.5
        row = ((1.0 - ((cy / czs - _S[1]) / hh)) * 0.5 * H - _GB.y0) / sy - 0.5
        col = np.where(behind[:, None], -1e6, col)          # behind the camera: raycast
        # limit chunks by number of cell pairs (long CAD triangles)
        nx = np.clip(np.floor(col.max(axis=1) + 0.5), 0, _GB.gw - 1) \
            - np.clip(np.floor(col.min(axis=1) + 0.5), 0, _GB.gw - 1) + 1
        ny = np.clip(np.floor(row.max(axis=1) + 0.5), 0, _GB.gh - 1) \
            - np.clip(np.floor(row.min(axis=1) + 0.5), 0, _GB.gh - 1) + 1
        cum = np.cumsum(nx * ny)
        m = int(np.searchsorted(cum, SPLAT_PAIRS, side="right"))
        if m < len(T):
            m = max(m, 1)
            b = a + m
            T, col, row, behind = T[:m], col[:m], row[:m], behind[:m]
        cm, rm = col.mean(axis=1), row.mean(axis=1)
        _GB.tcr[a:b, 0], _GB.tcr[a:b, 1] = cm, rm
        _GB.tcr[a:b, 2] = np.maximum(np.abs(col - cm[:, None]).max(axis=1),
                                     np.abs(row - rm[:, None]).max(axis=1))
        _GB.tcr[a:b][behind, 2] = 1e9                       # always check
        ci, cj, P, N, ti, _big, dist = RC.splat_cells(E, _GB.dirs, col, row, T, None,
                                                       (_GB.gw, _GB.gh), max_ext=None)
        better = dist < _GB.dist[cj, ci]
        ci, cj = ci[better], cj[better]
        _GB.dist[cj, ci] = dist[better]
        _GB.P[cj, ci] = P[better]
        _GB.N[cj, ci] = N[better]
        _GB.ok[cj, ci] = True
        _GB.tri[cj, ci] = a + ti[better]
        if tm is not None and len(tm) == n:
            _GB.mid[cj, ci] = tm[a + ti[better]]
        bi = np.nonzero(behind)[0]
        if len(bi):
            _GB.splat_big.append(a + bi)
        _GB.splat_pos = b
    if _GB.splat_pos < n:
        _GB.ver = getattr(_GB, "ver", 0) + 1
        return 0.95 * _GB.splat_pos / float(n), True
    # triangles that intersect the camera (few): fill in via raycast
    big = np.concatenate(_GB.splat_big) if _GB.splat_big else np.zeros(0, dtype=np.int64)
    if len(big):
        bt = tris[big]
        rel = bt - E[None, None, :]
        cx, cy, cz = rel @ Xa, rel @ Ya, -(rel @ Za)
        behind = (cz < 1e-4).any(axis=1)
        czs = np.where(cz < 1e-4, 1e-4, cz)
        _S = CL.shift(cr)
        col = ((((cx / czs - _S[0]) / hw) + 1.0) * 0.5 * W - _GB.x0) / sx - 0.5
        row = ((1.0 - ((cy / czs - _S[1]) / hh)) * 0.5 * H - _GB.y0) / sy - 0.5
        ci, cj = np.meshgrid(np.arange(_GB.gw), np.arange(_GB.gh))
        ij = np.stack([ci.ravel(), cj.ravel()], axis=1).astype(np.float64)
        t, idx, bu, bv = RC.intersect_binned(E, _GB.dirs, ij, bt, np.stack([col, row], axis=-1),
                                             behind, (_GB.gw, _GB.gh))
        cj_, ci_ = ij[:, 1].astype(np.int64), ij[:, 0].astype(np.int64)
        hit = np.isfinite(t) & (t < _GB.dist[cj_, ci_])
        if hit.any():
            k = idx[hit]
            Tk = bt[k]
            fn = np.cross(Tk[:, 1] - Tk[:, 0], Tk[:, 2] - Tk[:, 0])
            fn /= np.maximum(np.linalg.norm(fn, axis=1), 1e-12)[:, None]
            D = _GB.dirs[hit]
            fn = np.where((np.sum(fn * D, axis=1) > 0)[:, None], -fn, fn)
            hc, hr = ci_[hit], cj_[hit]
            _GB.dist[hr, hc] = t[hit]
            _GB.P[hr, hc] = E[None] + D * t[hit][:, None]
            _GB.N[hr, hc] = fn
            _GB.ok[hr, hc] = True
            _GB.tri[hr, hc] = big[k]
            if tm is not None and len(tm) == n:
                _GB.mid[hr, hc] = tm[big[k]]
    edge = _GB.ok & (_GB.dist >= RC.SPLAT_EDGE)           # outline: cell centre just beside it
    _GB.ok[edge] = False
    _GB.mid[edge] = -1
    _GB.tri[edge] = -1
    _GB.done[:, :] = True
    _GB.pos = len(_GB.order)
    _GB.ver = getattr(_GB, "ver", 0) + 1
    return 1.0, True


_OG_RESTORED = [False]
SETTLE_S = 1.5              # 0.37: camera still this long, then fetch geometry


def geometry_ready(scene):
    """0.37: Can a click/stroke be evaluated now? Small models:
    always (own mesh). Large: image buffer from the Octane EXR finished and
    matching the current camera."""
    if not _MESH.get("big"):
        return True
    if _GB.key is None or getattr(_GB, "exr", None) is None or not gbuffer_ready():
        return False
    try:
        return _gb_key(scene, camera_rays(scene)) == _GB.key
    except Exception:
        return False


def _exr_hit(scene, px, py):
    """0.36: (P, N) at the kit pixel from the Octane EXR, False = definitely nothing,
    None = no answer."""
    import numpy as np
    from qkCore import exrpass as EP
    ex = _GB.exr
    if ex is None:
        return None
    W, H = ex["kW"], ex["kH"]
    P, N, o = EP.sample(ex["P"], ex["N"], ex["ok"], [px], [py], W, H)
    if not (0.0 <= px < W and 0.0 <= py < H):
        return None
    if not o[0]:
        return False
    return tuple(float(v) for v in P[0]), tuple(float(v) for v in N[0])


def _gb_step_octane(scene, cr, key):
    """0.36: image buffer of large models from Octane's info passes (EXR from the
    running viewport, studio_octgeo). Returns (fraction, changed)."""
    import numpy as np
    import studio_octgeo as OG
    from qkCore import exrpass as EP
    # 0.36.5: key WITHOUT image margin (GB_MARGIN). The margin depends on the display
    # size of the render image, which changes due to the brief resolution switch
    # itself -> else new pass, new switch ... (loop, LIVE).
    # Only margin changed: reuse the same EXR.
    og_key = tuple(key[:-len(GB_MARGIN)]) if len(key) > len(GB_MARGIN) else key
    # 0.37: after a camera move fetch only once the camera is briefly still or
    # a click is waiting -- otherwise Octane already switches while navigating
    if OG._ST.get("key") != og_key and not OG.busy():
        import time as _t
        waiting = False
        try:
            import studio_octpaint as _OP
            waiting = bool(_OP._PENDING.get("cmd"))
        except Exception:
            pass
        if not waiting and _t.time() - getattr(_GB, "key_t", 0.0) < SETTLE_S:
            return 0.0, False
    st, res = OG.step(scene, og_key)
    if st == "wait":
        return 0.9 * OG.progress(), False
    if st == "fail":
        if _GB.__dict__.get("og_msg") != res:
            _GB.og_msg = res
            note(res)
            SC.log("Octane geometry: %s" % res)
        if OG._ST.get("retry"):
            return 0.0, False                 # waits until the render runs
        _GB.done[:, :] = True
        _GB.pos = len(_GB.order)
        _GB.occ_done = True
        return 1.0, True
    P, N, ok, hdr = res
    W, H = cr[6], cr[7]
    He, We = ok.shape
    if not EP.same_aspect(W, H, We, He):
        msg = ("Octane renders %d x %d, the kit computes %d x %d – the aspect ratio does not match."
               % (We, He, int(W), int(H)))
        note(msg)
        SC.log("Octane geometry: " + msg)
        _GB.done[:, :] = True
        _GB.pos = len(_GB.order)
        _GB.occ_done = True
        return 1.0, True
    _GB.exr = {"P": P, "N": N, "ok": ok, "kW": W, "kH": H, "hdr": hdr}
    _fill_grid(P, N, ok, W, H)
    _GB.og_msg = None
    # matching: Octane camera (EXR) against kit camera at a few hits
    try:
        ys, xs = np.nonzero(ok)
        if len(xs):
            pick = np.linspace(0, len(xs) - 1, min(9, len(xs))).astype(int)
            err = 0.0
            for k in pick:
                q = project(scene, tuple(P[ys[k], xs[k]]), cr)
                if q is None:
                    continue
                ex_ = (xs[k] + 0.5) * W / We - 0.5
                ey_ = (ys[k] + 0.5) * H / He - 0.5
                err = max(err, math.hypot(q[0] - ex_, q[1] - ey_))
            _GB.og_err = err
            lim = 1.5 * W / We
            if err > lim:
                SC.log("Octane geometry: camera differs (%.1f kit pixels, allowed %.1f)" % (err, lim))
    except Exception as e:
        SC.log("Octane geometry (matching): %s" % e)
    return 1.0, True


def _fill_grid(P, N, ok, W, H):
    """Grid points of the image buffer from a geometry EXR (nearest pixel).
    Afterwards the image buffer counts as finished, no occlusion (as 0.35.20)."""
    import numpy as np
    from qkCore import exrpass as EP
    sx, sy = (_GB.x1 - _GB.x0) / _GB.gw, (_GB.y1 - _GB.y0) / _GB.gh
    ci, cj = np.meshgrid(np.arange(_GB.gw), np.arange(_GB.gh))
    kx = _GB.x0 + (ci + 0.5) * sx - 0.5
    ky = _GB.y0 + (cj + 0.5) * sy - 0.5
    Ps, Ns, o = EP.sample(P, N, ok, kx.ravel(), ky.ravel(), W, H)
    o = o.reshape(_GB.gh, _GB.gw)
    _GB.P[:, :] = Ps.reshape(_GB.gh, _GB.gw, 3)
    _GB.N[:, :] = Ns.reshape(_GB.gh, _GB.gw, 3)
    _GB.ok[:, :] = o
    _GB.mid[:, :] = np.where(o, 0, -1)
    _GB.done[:, :] = True
    _GB.pos = len(_GB.order)
    _GB.occ_done = True                       # no occlusion for large models (as 0.35.20)
    _GB.ver = getattr(_GB, "ver", 0) + 1


# ---------------------------------------------------------------- 0.43.9
# external geometry (AI test render, studio_ai.render_preview): clicks,
# strokes, areas and scrims without a running Octane viewport. Valid while
# camera, resolution and product stay the same (key without image margin).

def view_key(scene, cr=None):
    """Key of what the camera sees: resolution, camera, visible
    meshes (point/polygon count, placement, render toggle). Without image margin and
    without flag cards (invisible to the camera) -- a new flag card
    does not invalidate the test render geometry (LIVE 0.43.9)."""
    from qkLight_lx import visibility as VI
    cr = cr or camera_rays(scene)
    cam = SC.render_camera(scene)
    m = lx.object.Matrix(cam.channel("worldMatrix").get()).Get4()
    rd = VI.reader(scene)
    fp = []
    # 0.43.9.1 (LIVE Quira): evaluated visibility (pass switch!) and instances
    for it in VI.mesh_items(scene):
        role = SC.read_tag(it, SC.TAG_ROLE)
        if role in STUDIO_ROLES or role == "flagcard":
            continue
        try:
            if VI.hidden(scene, it, rd):
                fp.append((it.id, "hidden"))
                continue
            w = lx.object.Matrix(it.channel("worldMatrix").get()).Get4()
            src = VI.source_mesh(it)
            geo = modo.Mesh(src).geometry if src is not None else None
            fp.append((it.id, src.id if src is not None else None,
                       len(geo.vertices) if geo is not None else 0,
                       len(geo.polygons) if geo is not None else 0,
                       tuple(round(v, 5) for row in w for v in row)))
        except Exception:
            continue
    return _cal_key(cr) + tuple(round(v, 4) for row in m for v in row[:3]) + (hash(tuple(fp)),)


def external_geometry(scene):
    """The externally set geometry (dict P, N, ok, kW, kH, hdr, ext,
    view) if it matches the current view, else None."""
    ex = getattr(_GB, "exr", None)
    if ex is None or not ex.get("ext") or _GB.key is None:
        return None
    try:
        if view_key(scene) != ex.get("view"):
            return None
    except Exception:
        return None
    return ex


def use_geometry(scene, P, N, ok, hdr=None, source="preview"):
    """Geometrie (P, N (H, W, 3), ok (H, W)) of a render from the render camera
    as image buffer. Points on the studio sphere do not count (as with the
    Octane raycast). Returns dict res, share (fraction of hits)."""
    import numpy as np
    from qkCore import exrpass as EP
    cr = camera_rays(scene)
    W, H = cr[6], cr[7]
    He, We = ok.shape
    if not EP.same_aspect(W, H, We, He):
        raise RuntimeError("The render is %d x %d, the kit computes %d x %d -- the aspect ratio "
                           "does not match." % (We, He, int(W), int(H)))
    key = _gb_key(scene, cr)
    if key != _GB.key:
        _gb_reset(scene, cr, key)
    ok = np.asarray(ok, dtype=bool)
    if SC.find_by_role(scene, "canvas") is not None:
        C, R = SC.canvas_frame(scene)
        d = np.linalg.norm(np.asarray(P, dtype=np.float64) - np.asarray(C, dtype=np.float64), axis=-1)
        ok = ok & (d <= 0.98 * R)
    P = np.asarray(P, dtype=np.float32)
    N = np.asarray(N, dtype=np.float32)
    _GB.exr = {"P": P, "N": N, "ok": ok, "kW": W, "kH": H, "hdr": hdr, "ext": str(source),
               "view": view_key(scene, cr)}
    if _MESH.get("big"):
        try:                                  # undo running viewport switch (overlay)
            import studio_octgeo as OG
            if OG.busy():
                OG.reset()
        except Exception as e:
            SC.log("Geometry from %s: %s" % (source, e))
        _fill_grid(P, N, ok, W, H)            # small models: grid as always from the own mesh
    else:
        _GB.ver = getattr(_GB, "ver", 0) + 1
    _SEG.clear()
    _SEG["key"] = None
    SC.log("Geometry from %s: %d x %d, %.0f %% hits" % (source, We, He, 100.0 * float(ok.mean())))
    return {"res": [int(We), int(He)], "share": round(float(ok.mean()), 4)}


_GB_IN_STEP = [False]


def gbuffer_step(scene, budget_s=0.12):
    """0.36.4: guard against re-entry (dialog in timer -> nested
    event loop -> repeated call)."""
    if _GB_IN_STEP[0]:
        return 0.0, False
    _GB_IN_STEP[0] = True
    try:
        return _gbuffer_step(scene, budget_s)
    finally:
        _GB_IN_STEP[0] = False


def _gbuffer_step(scene, budget_s=0.12):
    """Compute one piece of the G-buffer. Returns (done fraction, changed).
    0.32: with our own raycast (numpy, smoothed normals) -- fast;
    Octane's raycast only if no product mesh is readable."""
    import time as _t
    if not _OG_RESTORED[0]:
        _OG_RESTORED[0] = True
        try:
            import studio_octgeo as OG
            if OG.restore(scene):
                SC.log("Octane passes restored after an interrupted switch.")
        except Exception as e:
            SC.log("Restoring Octane passes: %s" % e)
    cr = camera_rays(scene)
    key = _gb_key(scene, cr)
    if key != _GB.key:
        _gb_reset(scene, cr, key)
    if _GB.pos >= len(_GB.order):
        return _occ_step(scene, cr, budget_s)
    tris, nrm = product_mesh(scene)
    if _MESH.get("big"):
        return _gb_step_octane(scene, cr, key)                             # 0.36
    if tris is not None and len(tris):
        return _gb_step_np(scene, cr, tris, nrm, budget_s)
    calibrate(scene)
    C, R = SC.canvas_frame(scene)
    has_canvas = SC.find_by_role(scene, "canvas") is not None
    W, H = cr[6], cr[7]
    t0 = _t.time()
    n0 = _GB.pos
    while _GB.pos < len(_GB.order) and _t.time() - t0 < budget_s:
        i, j = _GB.order[_GB.pos]
        _GB.pos += 1
        px = _GB.x0 + (i + 0.5) * (_GB.x1 - _GB.x0) / _GB.gw
        py = _GB.y0 + (j + 0.5) * (_GB.y1 - _GB.y0) / _GB.gh
        if not (0.0 <= px < W and 0.0 <= py < H):     # Octane only knows the image
            _GB.done[j, i] = True
            continue
        try:
            Nn, P, depth = octane_raycast(*to_octane(px, py))
        except Exception:
            _GB.done[j, i] = True
            continue
        _GB.done[j, i] = True
        if not depth > 0.0:
            continue
        if has_canvas and vec.length(vec.sub(P, C)) > 0.98 * R:
            continue
        _GB.P[j, i] = P
        _GB.N[j, i] = Nn
        _GB.ok[j, i] = True
    return _GB.pos / float(len(_GB.order)), _GB.pos != n0


def _gb_step_np(scene, cr, tris, nrm, budget_s):
    """0.32.3: all rays at once, triangles sorted by image tiles
    (LIVE 0.32.2: brute force 2000 rays 0.86 s -- too slow)."""
    import numpy as np
    from qkCore import raycast as RC
    eye, X, Y, Z, hw, hh, W, H = cr
    n0 = _GB.pos
    Xa, Ya, Za = np.asarray(X), np.asarray(Y), np.asarray(Z)
    chunk = _GB.order[_GB.pos:]
    _GB.pos = len(_GB.order)
    if True:
        ij = np.asarray(chunk, dtype=np.float64)
        sx, sy = (_GB.x1 - _GB.x0) / _GB.gw, (_GB.y1 - _GB.y0) / _GB.gh
        u, v = CL.cont_to_tan(cr, _GB.x0 + (ij[:, 0] + 0.5) * sx, _GB.y0 + (ij[:, 1] + 0.5) * sy)
        D = u[:, None] * Xa[None] + v[:, None] * Ya[None] - Za[None]
        D /= np.linalg.norm(D, axis=1)[:, None]
        # Project triangles into the grid
        E = np.asarray(eye, dtype=np.float64)
        rel = tris - E[None, None, :]
        cx, cy, cz = rel @ Xa, rel @ Ya, -(rel @ Za)
        behind = (cz < 1e-4).any(axis=1)
        czs = np.where(cz < 1e-4, 1e-4, cz)
        _S = CL.shift(cr)
        col = ((((cx / czs - _S[0]) / hw) + 1.0) * 0.5 * W - _GB.x0) / sx - 0.5
        row = ((1.0 - ((cy / czs - _S[1]) / hh)) * 0.5 * H - _GB.y0) / sy - 0.5
        tri_cells = np.stack([col, row], axis=-1)
        t, idx, bu, bv = RC.intersect_binned(E, D, ij, tris, tri_cells, behind, (_GB.gw, _GB.gh))
        hit = np.isfinite(t)
        P = E[None] + D * np.where(hit, t, 0.0)[:, None]
        k = np.where(hit, idx, 0)
        n = (1.0 - bu - bv)[:, None] * nrm[k, 0] + bu[:, None] * nrm[k, 1] + bv[:, None] * nrm[k, 2]
        n /= np.maximum(np.linalg.norm(n, axis=1), 1e-12)[:, None]
        ci, cj = ij[:, 0].astype(np.int64), ij[:, 1].astype(np.int64)
        _GB.done[cj, ci] = True
        _GB.P[cj[hit], ci[hit]] = P[hit]
        _GB.N[cj[hit], ci[hit]] = n[hit]
        _GB.ok[cj[hit], ci[hit]] = True
        tm = _MESH.get("tm")
        if tm is not None and len(tm) == len(tris):
            _GB.mid[cj[hit], ci[hit]] = tm[idx[hit]]
    _GB.ver = getattr(_GB, "ver", 0) + 1
    return _GB.pos / float(len(_GB.order)), _GB.pos != n0


def gbuffer_ready():
    return _GB.key is not None and _GB.pos >= len(_GB.order) and getattr(_GB, "occ_done", True)


_LEAVES = {"id": None, "leaves": None}


def _leaves(scene):
    from qkCore import raycast as RC
    tris = product_mesh(scene)[0]
    if tris is None or len(tris) == 0 or _MESH.get("big"):
        return []
    if _LEAVES["id"] != id(tris):
        _LEAVES.update(id=id(tris), leaves=RC.build_leaves(tris, 48))
    return _LEAVES["leaves"]


def _refl_rays(P, N, eye):
    """Mirror rays (origin slightly off the surface, direction)."""
    import numpy as np
    from qkCore import effect as FX
    P = np.asarray(P, dtype=np.float64).reshape(-1, 3)
    N = np.asarray(N, dtype=np.float64).reshape(-1, 3)
    R = FX.reflect_dirs(P, N, eye)
    Nn = N / np.maximum(np.linalg.norm(N, axis=1), 1e-12)[:, None]
    Nn = np.where(np.sum((P - np.asarray(eye)) * Nn, axis=1)[:, None] > 0, -Nn, Nn)
    return P + Nn * 2e-3 + R * 1e-3, R


OCC_CHUNK = 700


def _occ_step(scene, cr, budget_s):
    import time as _t
    import numpy as np
    from qkCore import raycast as RC
    if getattr(_GB, "occ_done", True):
        return 1.0, False
    if _MESH.get("big"):                       # 0.35.20: no occlusion for large models
        _GB.occ_done = True
        return 1.0, True
    leaves = _leaves(scene)
    if _GB.occ_idx is None:
        _GB.occ_idx = np.nonzero(_GB.ok.ravel())[0]
        _GB.occ_O, _GB.occ_R = _refl_rays(_GB.P.reshape(-1, 3)[_GB.occ_idx],
                                          _GB.N.reshape(-1, 3)[_GB.occ_idx], cr[0])
        _GB.occ_pos = 0
    t0 = _t.time()
    n = len(_GB.occ_idx)
    flat = _GB.occ.reshape(-1)
    while _GB.occ_pos < n and _t.time() - t0 < budget_s:
        a, b = _GB.occ_pos, min(n, _GB.occ_pos + OCC_CHUNK)
        flat[_GB.occ_idx[a:b]] = RC.intersect_leaves(_GB.occ_O[a:b], _GB.occ_R[a:b], leaves)
        _GB.occ_pos = b
    if _GB.occ_pos >= n:
        _GB.occ_done = True
        _GB.occ_O = _GB.occ_R = None
        _GB.ver = getattr(_GB, "ver", 0) + 1
        return 1.0, True
    return 0.99, False


def _gb_occ():
    return getattr(_GB, "occ", None)


def _occlude(occ, P, N, eye, x, y, ins, v, t_light):
    """Remove occluded pixels (mirror ray hits product first) from the
    effect: no gloss, card coordinate invalid (9)."""
    import numpy as np
    if occ is None or np.shape(occ) != np.shape(x):
        return x, y, ins, v
    blk = np.isfinite(occ) & (occ < t_light)
    return (np.where(blk, 9.0, x), np.where(blk, 9.0, y), ins & ~blk, np.where(blk, 0.0, v))


def _t_area(P, N, eye, card):
    import numpy as np
    from qkCore import effect as FX
    R = FX.reflect_dirs(P, N, eye)
    D = np.asarray(card["D"], dtype=np.float64)
    den = R @ D
    t = ((np.asarray(card["centre"]) - P) @ D) / np.where(np.abs(den) < 1e-9, 1e-9, den)
    return np.where(t > 0, t, np.inf)


def _t_sphere(P, N, eye, C, Rc):
    import numpy as np
    from qkCore import effect as FX
    Rd = FX.reflect_dirs(P, N, eye)
    m = P - np.asarray(C, dtype=np.float64)
    b = np.sum(m * Rd, axis=-1)
    disc = b * b - (np.sum(m * m, axis=-1) - Rc * Rc)
    return -b + np.sqrt(np.maximum(disc, 0.0))


def _gb_filled():
    """Fill gaps (not computed yet) with the nearest coarse value."""
    import numpy as np
    P, N, ok = _GB.P.copy(), _GB.N.copy(), _GB.ok.copy()
    if _GB.done.all():
        return P, N, ok
    have = _GB.done.copy()
    for step in (2, 4, 8):
        miss = ~have
        if not miss.any():
            break
        jj, ii = np.nonzero(miss)
        sj, si = (jj // step) * step, (ii // step) * step
        src = _GB.done[sj, si]
        P[jj[src], ii[src]] = _GB.P[sj[src], si[src]]
        N[jj[src], ii[src]] = _GB.N[sj[src], si[src]]
        ok[jj[src], ii[src]] = _GB.ok[sj[src], si[src]]
        have[jj[src], ii[src]] = True
    return P, N, ok & have


def _effect_raw(scene, rig, mode, occlude=False):
    """Effect of a light on the G-buffer, unnormalized: (v, ok) or None.
    mode "glanz" (reflection, 0..1 card texture) or "licht" (illumination).
    occlude (0.44.3.11, sketch): mirror rays that hit the product
    first show nothing."""
    import numpy as np
    from qkCore import effect as FX
    if _GB.key is None:
        return None
    P, N, ok = _gb_filled()
    if not ok.any():
        return None
    eye = camera_rays(scene)[0]
    eff = SC.effective_values(scene, rig, eye)
    t_light = None
    if SC.is_area_rig(rig):
        aim = SC.target_aim(scene, rig) if SC.target_on(rig) else None
        if aim is not None:
            az, el, dist, piv = aim
        else:
            az, el = eff["az"], eff["el"]
            dist = SC._f(rig, "slDistance", 1.0)
            piv = eff.get("pivot") or SC._world_pos(rig)
        D, X, Y = MK.frame(az, el, eff.get("rotation", 0.0))
        hh = dist * math.tan(math.radians(min(eff["size"], 179.0)) * 0.5)
        hw = hh * float(eff.get("stretch", 1.0))
        cc = vec.add(piv, vec.scale(D, dist))
        if mode == "glanz":
            card = {"centre": cc, "D": D, "X": X, "Y": Y, "hw": hw, "hh": hh,
                    "round": SC.rig_type(rig) in ("octa", "spot")}
            v = FX.reflect_area(P, N, eye, card, SC.spot_params_of(scene, rig, eff))
            if occlude:
                t_light = _t_area(P, N, eye, card)
        else:
            beam = SC._f(rig, "slBeam", 30.0) if SC.rig_type(rig) == "spot" else None
            v = FX.illum_area(P, N, cc, D, area=4.0 * hw * hh, beam=beam,
                              hardness=SC._f(rig, "slHardness", 0.6))
    else:
        import studio_bakescene as BS
        light = BS.light_params(rig, 1.0, scene, eye)
        C, R = SC.canvas_frame(scene)
        if mode == "glanz":
            v = FX.reflect_kugel(P, N, eye, C, R, light)
            if occlude:
                t_light = _t_sphere(P, N, eye, C, R)
        else:
            from qkCore import placement as PL
            v = FX.illum_kugel(N, PL.dir_from_az_el(eff["az"], eff["el"]), eff["size"])
    v = np.where(ok, v, 0.0)
    occ = _gb_occ()
    if t_light is not None and occ is not None and np.shape(occ) == np.shape(v):
        v = np.where(np.isfinite(occ) & (occ < t_light), 0.0, v)
    return v, ok


def effect_map(scene, rig, mode):
    """Effect of a light on the G-buffer: mode "glanz" (reflection) or
    "licht" (illumination). (gh, gw) float 0..1 or None."""
    import numpy as np
    r = _effect_raw(scene, rig, mode)
    if r is None:
        return None
    v = r[0]
    m = float(v.max())
    if m <= 1e-9:
        return np.zeros(v.shape)
    return np.clip(v / m, 0.0, 1.0)


# ---------------------------------------------------------------- Sketch (0.44.3.11)
# Leonard: "draw lights into the viewport without Octane having to
# reload ... when Octane is paused". Like the effect display, but for the
# selected lights at once, reflection + brightening, relative to the state at
# start (the still image) and live during a drag.
_SKW = {"key": None}


def _sketch_weights(scene):
    """0.44.3.11 stage 2: (reflection, light share) per grid point from the
    material class of its object (qkAI.material.classify via the masks of the
    Shader Tree) -- matte surfaces do not reflect. None = 1 everywhere
    (large models: no object per grid point)."""
    import numpy as np
    from qkCore import sketch as SK
    ids, mid = _MESH.get("ids"), getattr(_GB, "mid", None)
    if not ids or mid is None or _MESH.get("big"):
        return None
    key = (_MESH.get("key"), getattr(_GB, "ver", 0), id(mid), _GB.pos)
    if _SKW.get("key") == key:
        return _SKW["w"]
    if _SKW.get("mkey") != (_MESH.get("key"), tuple(ids)):
        import studio_ai as AI
        try:
            mats = AI.materials(scene)
        except Exception as e:
            SC.log("Sketch (materials): %s" % e)
            mats = {}
        cls, cols, refls = [], [], []
        mm = None
        for iid in ids:
            try:
                tags = AI._mesh_tags(scene.item(iid))
            except Exception:
                tags = []
            cs = [(mats.get(t) or {}).get("class", "unknown") for t in tags] or ["unknown"]
            shiny = [c for c in ("glass", "metal", "glossy") if c in cs]
            c_ = shiny[0] if shiny else ("matte" if all(c == "matte" for c in cs) else "unknown")
            col_ = _mat_colour([(mats.get(t) or {}).get("color") for t in tags])   # 0.44.4.19
            refl_ = None
            if c_ == "unknown":
                # 0.44.4.20 (Leonard: "preview does not match the drawn shape"): no
                # Octane material of the kit -- read Modo's material (live: "Base Material",
                # diffuse 0, gloss 0.5 -- the sphere only reflects, the sketch brightened it)
                if mm is None:
                    mm = _modo_materials(scene)
                got = [mm.get(t) for t in tags if mm.get(t)] or ([mm["__root__"]] if mm.get("__root__") else [])
                if got:
                    c_, col_, refl_ = got[0]
            cls.append(c_)
            cols.append(col_)
            refls.append(refl_)
        _SKW.update(mkey=(_MESH.get("key"), tuple(ids)), cls=cls, cols=cols, refls=refls)
    cls = _SKW["cls"]
    sw = np.asarray([SK.SPEC_W.get(c, 1.0) for c in cls] + [1.0])
    dw = np.asarray([SK.DIFF_W.get(c, 1.0) for c in cls] + [1.0])
    m = np.where((mid >= 0) & (mid < len(cls)), mid, len(cls))
    w = (sw[m], dw[m])
    _SKW.update(key=key, w=w)
    return w


def _modo_materials(scene):
    """0.44.4.20: {material tag: (class, diffuse colour, reflectance)} from Modo's
    own materials (advancedMaterial under a mask; "__root__" = the
    material without a mask, e.g. "Base Material")."""
    out = {}
    try:
        items = list(scene.iterItems("advancedMaterial"))
    except Exception:
        return out
    for it in items:
        try:
            def g(n, d=0.0, it=it):
                v = it.channel(n).get()                  # 0 is a value (diffuse 0 = gloss only)
                return float(d if v is None else v)
            diff = tuple(g("diffCol." + c, 0.6) * g("diffAmt", 0.8) for c in "RGB")
            spec = max(g("specAmt", 0.04), g("reflAmt", 0.0))
            scol = tuple(g("specCol." + c, 1.0) for c in "RGB")
            rough = g("rough", 0.4)
            if g("metallic", 0.0) >= 0.5:
                rec = ("metal", None, tuple(g("diffCol." + c, 0.6) for c in "RGB"))
            elif g("tranAmt", 0.0) >= 0.5:
                rec = ("glass", (0.0, 0.0, 0.0), tuple(0.05 * c for c in scol))
            elif spec >= 0.1 and rough <= 0.35:
                rec = ("glossy", diff, tuple(spec * c for c in scol))
            else:
                rec = ("matte", diff, None)
            par = it.parent
            tag = None
            if par is not None and par.type == "mask":
                try:
                    tag = str(par.channel("ptag").get() or "")
                except Exception:
                    tag = ""
            if tag:
                out.setdefault(tag, rec)
            elif par is None or par.type != "mask" or not tag:
                out.setdefault("__root__", rec)
        except Exception as e:
            SC.log("Sketch (Modo material %s): %s" % (getattr(it, "name", "?"), e))
    return out


def _mat_colour(vals):
    """0.44.4.19: mean of a mesh's material colours (3,) or None."""
    out = []
    for v in vals:
        try:
            if isinstance(v, str):
                v = [float(x) for x in v.strip("[]() ").split(",")]
            v = [float(x) for x in v][:3]
            if len(v) == 3:
                out.append(v)
        except Exception:
            continue
    if not out:
        return None
    return tuple(sum(c[i] for c in out) / len(out) for i in range(3))


def _phys_model(scene):
    """0.44.4.19: per-object values from material class and colour (no measuring)."""
    from qkCore import lightpass as LPM
    from qkCore import sketch as SK
    if _sketch_weights(scene) is None or not _SKW.get("cls"):
        return LPM.physical_model([], [], SK.DIFF_W, SK.SPEC_W)
    return LPM.physical_model(_SKW["cls"], _SKW.get("cols") or [], SK.DIFF_W, SK.SPEC_W, _SKW.get("refls"))


def _tex_mean(scene, rig):
    """0.44.4.19: mean colour of the emitting surface (gradient, lamps, flags),
    1 = uniform. Octane uses radiance x lightCol x this texture."""
    import numpy as np
    from qkCore import lobe as LB
    try:
        if not SC.is_area_rig(rig):
            return np.ones(3)
        par = SC.spot_params_of(scene, rig)
        if float(par.get("spot_mix", 0.0)) <= 0.0 and not par.get("flags"):
            return np.ones(3)
        img = np.asarray(LB.card_rgb(par, 32), dtype=np.float64)
        if SC.rig_type(rig) in ("octa", "spot"):
            x = (np.arange(32) + 0.5) / 32 * 2.0 - 1.0
            m = (x[None, :] ** 2 + x[:, None] ** 2) <= 1.0
            return img[m].mean(0)
        return img.reshape(-1, 3).mean(0)
    except Exception as e:
        SC.log("Sketch (card): %s" % e)
        return np.ones(3)


def imager_of(scene):
    """0.44.4.19: imager of the render camera (Octane) for qkCore.lightpass.imager_curve."""
    kw = {"exposure": 1.0, "gamma": 1.0, "response": "r401", "wb": (1.0, 1.0, 1.0), "hc": 0.0}
    try:
        cam = SC.render_camera(scene)
        g = lambda n, d: SC.get_chan_soft(cam, n, d)
        kw["exposure"] = float(g("oc_exposure", 1.0) or 1.0)
        kw["gamma"] = float(g("oc_gamma", 1.0) or 1.0)
        kw["response"] = str(g("oc_response", "r401") or "r401")
        kw["wb"] = tuple(float(g("oc_white_balance." + c, 1.0) or 1.0) for c in "RGB")
        kw["hc"] = float(g("oc_highlightCompression", 0.0) or 0.0)
        kw["aces"] = bool(int(g("oc_acesToneMapping", 0) or 0))
    except Exception as e:
        SC.log("Sketch (imager): %s" % e)
    return kw


def _chrome_on():
    try:
        import studio_lightpass as LPS
        return bool(LPS.chrome_option())
    except Exception:
        return True


def _keep_on():
    try:
        import studio_lightpass as LPS
        return bool(LPS.keep_option())
    except Exception:
        return True


def light_capture(scene, still):
    """0.44.4.19: state at pause without light passes -- the displayed image,
    the state of all kit lights in the image buffer, per-object values from the
    materials and the curve from the imager. Returns cap (like pass_capture,
    ready at once) or (None, reason)."""
    import time
    import numpy as np
    from qkCore import lightpass as LPM
    if _GB.key is None or not gbuffer_ready():
        return None, "image buffer not ready"
    rigs = [r for r in SC.all_rigs(scene) if SC.is_area_rig(r)]
    raw0 = {}
    for r in rigs:
        raw = sketch_raw(scene, r)
        if raw is None:
            continue
        raw0[r.id] = {"spec": np.array(raw["spec"], dtype=np.float64), "diff": np.array(raw["diff"], dtype=np.float64),
                      "I": float(raw.get("I") or 0.0), "off": bool(raw.get("off")), "rgb": tuple(_rig_rgb(r)),
                      "key": sketch_key(scene, r), "pid": None, "tex": _tex_mean(scene, r),
                      "spec0": np.array(raw.get("spec0", raw["spec"]), dtype=np.float64)}
    cr = camera_rays(scene)
    _P, _N, ok = _gb_filled()
    glass = None
    if _sketch_weights(scene) is not None and _SKW.get("cls"):
        cls = _SKW["cls"]
        mid = np.asarray(_GB.mid)
        clear = np.asarray([c == "glass" for c in cls] + [False])
        glass = clear[np.where((mid >= 0) & (mid < len(cls)), mid, len(cls))]
        if np.shape(glass) != np.shape(ok) or not glass.any():
            glass = None
    still = np.asarray(still, dtype=np.float64)
    sh, sw = still.shape[:2]
    k_ = min(1.0, PASS_MAX_W / float(sw))
    pw, ph = max(16, int(round(sw * k_))), max(9, int(round(sh * k_)))
    if (pw, ph) != (sw, sh):
        still = LPM.box_resample(still, 0, 0, sw, sh, pw, ph)[0]
    im = imager_of(scene)
    kw = {k: v for k, v in im.items() if k != "aces"}
    luts = LPM.imager_luts(**kw)
    B = LPM.linearize(luts, still)
    tab = LPM.make_table(luts, max(float(B.max()), 1.0) * 64.0)
    cap = {"ids0": [r.id for r in rigs], "gloss": None, "glass": glass, "raw0": raw0, "pids": [],
           "still": still.astype(np.float32), "W": float(cr[6]), "H": float(cr[7]), "rect": gb_rect(),
           "gw": int(_GB.gw), "gh": int(_GB.gh), "objs": np.array(_GB.mid, copy=True), "ok": np.array(ok, copy=True),
           "Ld": {}, "Lg": {}, "luts": luts, "tab": tab, "B": B.astype(np.float32),
           "fB": LPM.apply_table(tab, B.astype(np.float32)), "model": None, "phys": _phys_model(scene),
           "up": LPM.upsampler(gb_rect(), int(_GB.gw), int(_GB.gh), float(cr[6]), float(cr[7]), pw, ph),
           "imager": im, "ready": True, "error": None, "t": time.time(), "no_passes": True,
           "logged_ok": True, "missing": [], "guide": _sketch_guide(scene, pw, ph, float(cr[6]), float(cr[7])),
           "chrome": _chrome_on(), "keep": _keep_on()}
    return cap, None


def _sketch_guide(scene, pw, ph, W, H):
    """0.44.4.20: object number per sketch pixel (ph, pw) from the fine
    raycast of small models (_GB.exr, 640 px) or None."""
    import numpy as np
    try:
        if getattr(_GB, "exr", None) is None:
            _small_exr(scene)
    except Exception as e:
        SC.log("Sketch (fine objects): %s" % e)
    ex = getattr(_GB, "exr", None)
    M = ex.get("mid") if ex else None
    if M is None:
        return None
    gh, gw = M.shape
    cols = np.clip(((np.arange(pw) + 0.5) * W / float(pw) / W * gw).astype(int), 0, gw - 1)
    rows = np.clip(((np.arange(ph) + 0.5) * H / float(ph) / H * gh).astype(int), 0, gh - 1)
    return M[rows][:, cols]


_CARD_IDS = {}
CARD_IDS_S = 1.0            # keep the list of flags per light this long (sketch polls every 70 ms)


def _card_polys(scene, rig):
    """Flag cards of a light as polygons (world points, polygon order).
    Which meshes are flags is queried by flag_cards_of (all meshes, tags) only once
    per CARD_IDS_S; the corners are read every time."""
    import time as _t
    hit = _CARD_IDS.get(rig.id)
    if hit is None or _t.time() - hit[0] > CARD_IDS_S:
        hit = _CARD_IDS[rig.id] = (_t.time(), [m.id for m in SC.flag_cards_of(scene, rig)])
    out = []
    for mid in hit[1]:
        try:
            m = scene.item(mid)
        except Exception:
            continue
        try:
            geo = modo.Mesh(m).geometry
            pol = list(geo.polygons)
            vs = pol[0].vertices if pol else geo.vertices
            out.append([tuple(float(c) for c in v.position) for v in vs])
        except Exception as e:
            SC.log("Sketch (flag %s): %s" % (m.name, e))
    return [q for q in out if len(q) >= 3]


def sketch_raw(scene, rig):
    """{"spec", "diff", "ok", "I", "off", "pool"} of a light or None.
    Stage 2 (0.44.3.11): the light's flags block light and reflection
    (soft: several points on the emitter), matte surfaces do not reflect."""
    import numpy as np
    from qkCore import sketch as SK
    from qkCore import effect as FX
    s = _effect_raw(scene, rig, "glanz", occlude=True)
    if s is None:
        return None
    d = _effect_raw(scene, rig, "licht")
    if d is None:
        return None
    spec, diff = s[0], d[0]
    polys = _card_polys(scene, rig)
    if polys:
        P, N, ok = _gb_filled()
        eye = camera_rays(scene)[0]
        g = _sketch_card(scene, rig, eye)
        if g is not None:
            cc, D, X, Y, hw, hh = g
            pts = SK.emitter_points(cc, vec.scale(X, hw), vec.scale(Y, hh))
        else:
            Lc = _light_centre(scene, rig)
            pts = None if Lc is None else np.asarray([Lc], dtype=np.float64)
        if pts is not None:
            on = ok & (diff > 0)
            vis = np.ones(diff.shape)
            if on.any():
                vis[on] = SK.visibility(P[on], pts, polys)
            diff = diff * vis
            if g is not None:                            # mirror ray to the emitter through the flag?
                R = FX.reflect_dirs(P, N, eye)
                Dn = np.asarray(D, dtype=np.float64)
                den = R @ Dn
                t = ((np.asarray(cc) - P) @ Dn) / np.where(np.abs(den) < 1e-9, 1e-9, den)
                H = P + R * np.where(t > 0, t, 0.0)[..., None]
                on = ok & (spec > 0)
                if on.any():
                    free = np.ones(int(on.sum()), dtype=bool)
                    for q in polys:
                        free &= ~SK.blocked(P[on], H[on], q)
                    spec = spec.copy()
                    spec[on] = spec[on] * free
    spec0 = spec                                         # 0.44.4.21: without material (chrome)
    w = _sketch_weights(scene)
    if w is not None and np.shape(w[0]) == np.shape(spec):
        spec, diff = spec * w[0], diff * w[1]
    off = bool(SC.get_chan_soft(rig, "slMute", 0) or 0)
    pool = None
    if SC.is_area_rig(rig) and SC.rig_type(rig) == "spot":
        # edge of the light pool only from the cone (50 % of the soft edge) -- from
        # brightness it also outlined the bottle live (glass brightens less)
        g = _sketch_card(scene, rig, camera_rays(scene)[0])
        if g is not None:
            P, _N, okp = _gb_filled()
            half = math.radians(max(SC._f(rig, "slBeam", 30.0), 1.0) * 0.5)
            inner = half * min(max(SC._f(rig, "slHardness", 0.6), 0.0), 0.99)
            v = P - np.asarray(g[0], dtype=np.float64)
            cosr = (v @ -np.asarray(g[1], dtype=np.float64)) / np.maximum(np.linalg.norm(v, axis=-1), 1e-12)
            pool = okp & (cosr >= math.cos(0.5 * (half + inner)))
    return {"spec": spec, "diff": diff, "ok": s[1], "I": SC._f(rig, "slIntensity", 1.0), "off": off,
            "pool": pool, "spec0": spec0}


# 0.51.5 (Leonard: "lights are still far too bright when created" --
# "automatically just below white"): intensity of a new light at which its
# reflection or light pool stays just below white with the camera exposure
# (qkCore.lightpass.auto_intensity), over the displayed image (still).
def auto_level(scene, rig, still=None):
    """(intensity, info) or (None, reason)."""
    import numpy as np
    from qkCore import lightpass as LPM
    if _GB.key is None or not gbuffer_ready():
        return None, "image buffer not ready"
    raw = sketch_raw(scene, rig)
    if raw is None:
        return None, "no effect in the image buffer"
    rgb = np.asarray(_rig_rgb(rig), dtype=np.float64)
    lin1 = LPM.estimate(_phys_model(scene), np.asarray(_GB.mid), raw["diff"], raw["spec"], rgb,
                        cd=rgb * _tex_mean(scene, rig))
    cr = camera_rays(scene)
    W, H = float(cr[6]), float(cr[7])
    gh, gw = lin1.shape[:2]
    px = _GB.x0 + (np.arange(gw) + 0.5) * (_GB.x1 - _GB.x0) / gw
    py = _GB.y0 + (np.arange(gh) + 0.5) * (_GB.y1 - _GB.y0) / gh
    inside = ((py >= 0) & (py < H))[:, None] & ((px >= 0) & (px < W))[None, :]
    inside &= np.asarray(raw["ok"], dtype=bool)
    if not inside.any():
        return None, "light is outside the image"
    im = imager_of(scene)
    luts = LPM.imager_luts(**{k: v for k, v in im.items() if k != "aces"})
    base = None
    if still is not None:
        try:
            st0 = np.asarray(still)
            sh, sw = st0.shape[:2]
            ix = np.clip((px * sw / W).astype(int), 0, sw - 1)
            iy = np.clip((py * sh / H).astype(int), 0, sh - 1)
            # 0.51.7: sample at the cells first, then convert (not the whole image)
            st = st0[iy[:, None], ix[None, :]].astype(np.float64) / (255.0 if st0.dtype == np.uint8 else 1.0)
            base = LPM.linearize(luts, st)[inside]
        except Exception as e:
            SC.log("Auto level (image): %s" % e)
            base = None
    I = LPM.auto_intensity(lin1[inside], luts, base)
    if I is None:
        return None, "light has no visible effect"
    return I, {"base": base is not None, "exposure": im.get("exposure"), "cells": int(inside.sum())}


def _sketch_card(scene, rig, eye):
    """(centre, D, X, Y, half width, half height) of the emitter as in _effect_raw,
    or None (HDR light)."""
    if not SC.is_area_rig(rig):
        return None
    eff = SC.effective_values(scene, rig, eye)
    aim = SC.target_aim(scene, rig) if SC.target_on(rig) else None
    if aim is not None:
        az, el, dist, piv = aim
    else:
        az, el = eff["az"], eff["el"]
        dist = SC._f(rig, "slDistance", 1.0)
        piv = eff.get("pivot") or SC._world_pos(rig)
    D, X, Y = MK.frame(az, el, eff.get("rotation", 0.0))
    hh = dist * math.tan(math.radians(min(eff["size"], 179.0)) * 0.5)
    return vec.add(piv, vec.scale(D, dist)), D, X, Y, hh * float(eff.get("stretch", 1.0)), hh


def sketch_key(scene, rig):
    """Fingerprint of what determines a light's sketch (channels,
    lamps, world pose of rig, emitter and target) -- recompute only on change."""
    vals = []
    for c in SC.RIG_CHANNELS:
        v = SC.get_chan_soft(rig, c[0], None)
        vals.append(round(float(v), 6) if isinstance(v, (int, float)) else v)
    pos = [SC._world_pos(rig)]
    try:
        al = SC.area_light_for(scene, rig)
        if al is not None:
            pos.append(SC._world_pos(al))
    except Exception:
        pass
    try:
        if SC.target_on(rig):
            t = SC.target_of(scene, rig)
            if t is not None:
                pos.append(SC._world_pos(t))
    except Exception:
        pass
    try:
        lamps = repr(SC.lamp_dicts(rig))
    except Exception:
        lamps = ""
    try:                                                 # stage 2: flags moved/new
        cards = tuple(tuple(tuple(round(c, 5) for c in v) for v in q) for q in _card_polys(scene, rig))
    except Exception:
        cards = ()
    return (rig.id, tuple(vals), tuple(tuple(round(float(x), 6) for x in p) for p in pos), lamps, cards)


def _sketch_regrid(ref, rect, shape):
    """Map the sketch reference (grid ref["rect"]/["shape"]) into grid rect/shape
    (nearest point, 0 outside the old grid)."""
    import numpy as np
    out = dict(ref)
    gh, gw = shape
    ox0, oy0, ox1, oy1 = ref.get("rect") or rect
    oh, ow = np.shape(ref["spec"])
    x0, y0, x1, y1 = rect
    px = x0 + (np.arange(gw) + 0.5) * (x1 - x0) / gw
    py = y0 + (np.arange(gh) + 0.5) * (y1 - y0) / gh
    ii = np.floor((px - ox0) / max(ox1 - ox0, 1e-9) * ow).astype(int)
    jj = np.floor((py - oy0) / max(oy1 - oy0, 1e-9) * oh).astype(int)
    ok = ((jj >= 0) & (jj < oh))[:, None] & ((ii >= 0) & (ii < ow))[None, :]
    J, I = np.meshgrid(np.clip(jj, 0, oh - 1), np.clip(ii, 0, ow - 1), indexing="ij")
    for k in ("spec", "diff"):
        out[k] = np.where(ok, np.asarray(ref[k])[J, I], 0.0)
    out["rect"], out["shape"] = rect, tuple(shape)
    return out


def sketch_rgba(scene, refs, rigs):
    """Sketch of the lights rigs (RGBA in the image buffer grid) or None.
    refs: {rig id: reference} -- if one is missing, the current state is the start."""
    import numpy as np
    from qkCore import sketch as SK
    layers, names, shape = [], [], None
    for rig in rigs:
        raw = sketch_raw(scene, rig)
        if raw is None:
            continue
        ref = refs.get(rig.id)
        if ref is None:
            ref = refs[rig.id] = SK.make_ref(raw)
            ref["rect"], ref["shape"] = gb_rect(), raw["spec"].shape
        elif ref.get("shape") != raw["spec"].shape or ref.get("rect") != gb_rect():
            # 0.44.3.11 live: the image buffer got its margin after the start
            # (111 -> 178 rows) -- move the reference into the new grid
            ref = refs[rig.id] = _sketch_regrid(ref, gb_rect(), raw["spec"].shape)
        s, d = SK.layer(raw, ref)
        layers.append({"s": s, "d": d, "rgb": _rig_rgb(rig), "old": ref["spec"], "old_d": ref["diff"],
                       "pool": raw.get("pool")})
        names.append(rig.name)
        shape = s.shape
    if not layers:
        return None
    # only inside the image (the image buffer extends past the edge for handles, 0.35.1)
    W, H = camera_rays(scene)[6], camera_rays(scene)[7]
    gh, gw = shape
    px = _GB.x0 + (np.arange(gw) + 0.5) * (_GB.x1 - _GB.x0) / gw
    py = _GB.y0 + (np.arange(gh) + 0.5) * (_GB.y1 - _GB.y0) / gh
    inside = ((py >= 0) & (py < H))[:, None] & ((px >= 0) & (px < W))[None, :]
    # 0.44.3.14 (Leonard: "very jagged"): edges as smoothed lines instead of
    # grid cells, in kit pixels (cell centre like px/py above)
    sx, sy = (_GB.x1 - _GB.x0) / gw, (_GB.y1 - _GB.y0) / gh
    lines = []
    for ln in SK.outline(layers, shape, inside, calm=True):
        ln["pts"] = [(_GB.x0 + (x + 0.5) * sx, _GB.y0 + (y + 0.5) * sy) for x, y in ln["pts"]]
        lines.append(ln)
    return {"rig": rigs[0].id, "name": ", ".join(names), "w": gw, "h": gh, "rect": gb_rect(),
            "rgba": np.ascontiguousarray(SK.compose(layers, shape, inside, edges=False)), "sketch": True,
            "lines": lines, "progress": _GB.pos / float(max(len(_GB.order), 1))}


# ---------------------------------------------------------------- Sketch stage 3 (0.44.3.15)
PASS_MAX_W = 800           # width of the sketch image (cycle: ~70 ms per moved light at 800 px)
_PASS_MODEL = {}           # last measured per-object values: {(scene, camera): model}
# Leonard: "could we just add the new light onto the rendered image?
# almost everything is bright here" -- "do it that way" (light passes). On
# pause: octane.save (beauty + light ID passes, linear), the state of all
# kit lights in the image buffer and the displayed image; then (own thread)
# read, map to display and grid, fit curve linear -> displayed and measure
# per-object values (qkCore.lightpass). The sketch then shows still +
# f(Beauty - L_old + L_new) - f(Beauty).
def pass_capture(scene, still):
    """In the main thread on pause. still = displayed image (h, w, 3) 0..1.
    Returns cap (dict) or (None, reason)."""
    import time
    import numpy as np
    import studio_lightpass as LPS
    p = LPS.plan(scene)
    base = ("oc_renderPasses",) + tuple(n for n, _v in LPS.SAVE_SET)
    if any(n in p["render"] for n in base):
        return None, "light passes not set up yet – render a moment, then pause again"
    if LPS.since_change() < 2.0:
        return None, "light passes were just switched on – render a moment, then pause again"
    if _GB.key is None or not gbuffer_ready():
        return None, "image buffer not ready"
    rigs = [r for r in SC.all_rigs(scene) if SC.is_area_rig(r)]
    pend = set(p["lights"])                              # lights not switched over yet: estimated
    lid = {L["rig"].id: L["id"] for L in p["items"] if L["kit"]}
    own = {}
    for r in rigs:
        k = p["rig_pid"].get(r.id)
        if k and p["unique"].get(r.id) and lid.get(r.id) not in pend and \
                ("oc_renderPassLight%d" % k) not in p["render"]:
            own[r.id] = k
    pids = sorted(set(own.values()))
    try:
        mkey = (getattr(scene, "name", ""), SC.render_camera(scene).id)
    except Exception:
        mkey = (getattr(scene, "name", ""), None)
    if not pids and mkey not in _PASS_MODEL:
        return None, "no light with its own light pass yet"
    path, dt = LPS.save_exr()
    raw0 = {}
    for r in rigs:
        raw = sketch_raw(scene, r)
        if raw is None:
            continue
        raw0[r.id] = {"spec": np.array(raw["spec"], dtype=np.float64), "diff": np.array(raw["diff"], dtype=np.float64),
                      "I": float(raw.get("I") or 0.0), "off": bool(raw.get("off")), "rgb": tuple(_rig_rgb(r)),
                      "key": sketch_key(scene, r), "pid": own.get(r.id), "tex": _tex_mean(scene, r),
                      "spec0": np.array(raw.get("spec0", raw["spec"]), dtype=np.float64)}
    cr = camera_rays(scene)
    P_, N_, ok = _gb_filled()
    gloss, glass = None, None
    try:
        # metal and glossy: reflection as computed (live: the lid). Not glass --
        # there the pass also shows the reflection of the back side (live: second
        # stripe on the bottle), which the kit does not compute; the ratio
        # leaves it in place
        if _sketch_weights(scene) is not None and _SKW.get("cls"):
            cls = _SKW["cls"]
            shiny = np.asarray([c in ("metal", "glossy") for c in cls] + [False])
            mid = np.asarray(_GB.mid)
            gloss = shiny[np.where((mid >= 0) & (mid < len(cls)), mid, len(cls))]
            if np.shape(gloss) != np.shape(ok):
                gloss = None
            # 0.44.4.18: glass -- new lights (without own pass) act through it
            clear = np.asarray([c == "glass" for c in cls] + [False])
            glass = clear[np.where((mid >= 0) & (mid < len(cls)), mid, len(cls))]
            if np.shape(glass) != np.shape(ok) or not glass.any():
                glass = None
    except Exception as e:
        SC.log("Exact sketch (materials): %s" % e)
    cap = {"ids0": [r.id for r in rigs], "phys": _phys_model(scene), "chrome": _chrome_on(), "keep": _keep_on(),
           "gloss": gloss, "glass": glass, "path": path, "save_s": dt, "pids": pids, "raw0": raw0, "still": np.asarray(still, dtype=np.float64),
           "W": float(cr[6]), "H": float(cr[7]), "rect": gb_rect(), "gw": int(_GB.gw), "gh": int(_GB.gh),
           "objs": np.array(_GB.mid, copy=True), "ok": np.array(ok, copy=True), "ready": False, "error": None,
           "t": time.time(), "mkey": mkey}
    try:                                                 # 0.44.4.20: fine edges of the estimate
        sh_, sw_ = np.shape(still)[:2]
        k_ = min(1.0, PASS_MAX_W / float(sw_))
        cap["guide"] = _sketch_guide(scene, max(16, int(round(sw_ * k_))), max(9, int(round(sh_ * k_))),
                                     cap["W"], cap["H"])
    except Exception as e:
        SC.log("Sketch (fine objects): %s" % e)
    return cap, None


def pass_decode(cap):
    """Read and prepare the file -- numpy only (may run in its own thread)."""
    import numpy as np
    import studio_lightpass as LPS
    from qkCore import lightpass as LPM
    try:
        beauty, L, hdr = LPS.decode(cap["path"], cap["pids"])
        try:
            import json as _j
            oc = hdr.get("octane")
            lin = bool((_j.loads(oc) if isinstance(oc, str) else (oc or {})).get("isLinear"))
        except Exception:
            lin = False
        if not lin:
            raise ValueError("pass file is not linear")
        He, We = beauty.shape[:2]
        still = cap["still"]
        sh, sw = still.shape[:2]
        # sketch image at most PASS_MAX_W wide (the view scales it smoothly)
        k_ = min(1.0, PASS_MAX_W / float(sw))
        pw, ph = max(16, int(round(sw * k_))), max(9, int(round(sh * k_)))
        if (pw, ph) != (sw, sh):
            still = LPM.box_resample(still, 0, 0, sw, sh, pw, ph)[0]
        cap["still"] = still.astype(np.float32)
        B = LPM.box_resample(beauty, 0, 0, We, He, pw, ph)[0]
        gx0, gy0, gx1, gy1 = cap["rect"]
        kx, ky = We / cap["W"], He / cap["H"]
        cap["Ld"], cap["Lg"] = {}, {}
        for k, img in L.items():
            cap["Ld"][k] = LPM.box_resample(img, 0, 0, We, He, pw, ph)[0].astype(np.float32)
            cap["Lg"][k] = LPM.box_resample(img, gx0 * kx, gy0 * ky, gx1 * kx, gy1 * ky, cap["gw"], cap["gh"])[0]
        cap["luts"] = LPM.fit_display(B, still)
        cap["tab"] = LPM.make_table(cap["luts"], max(float(B.max()), 1e-6) * 64.0)
        cap["B"] = B.astype(np.float32)
        cap["fB"] = LPM.apply_table(cap["tab"], cap["B"])
        cap["up"] = LPM.upsampler(cap["rect"], cap["gw"], cap["gh"], cap["W"], cap["H"], pw, ph)
        lights = []
        for rid, r0 in cap["raw0"].items():
            k = r0.get("pid")
            if k in cap["Lg"] and not r0["off"] and r0["spec"].shape == cap["ok"].shape:
                lights.append({"L": cap["Lg"][k], "E": r0["diff"] * r0["I"], "P": r0["spec"] * r0["I"],
                               "c": r0["rgb"]})
        model = LPM.calibrate(cap["objs"], cap["ok"], lights) if lights else None
        if model is not None:
            _PASS_MODEL[cap["mkey"]] = model
        else:
            model = _PASS_MODEL.get(cap["mkey"])              # e.g. all muted: last measured values
            cap["model_cached"] = model is not None
        cap["model"] = model
        cap["missing"] = [k for k in cap["pids"] if k not in L]
        cap["ready"] = True
    except Exception as e:
        cap["error"] = str(e)
        cap["ready"] = True
    return cap


def _exact_delta(scene, cap, rig, raw):
    """Change (ph, pw, 3, linear) caused by rig since the pause, or None (nothing)."""
    import numpy as np
    from qkCore import lightpass as LPM
    r0 = cap["raw0"].get(rig.id)
    ph, pw = cap["still"].shape[:2]
    model = cap.get("model")
    rgb = np.asarray(_rig_rgb(rig), dtype=np.float64)
    I = float(raw.get("I") or 0.0) if raw is not None else 0.0
    off = bool(raw.get("off")) if raw is not None else True
    k = r0.get("pid") if r0 is not None else None
    Ld = cap["Ld"].get(k) if k is not None else None
    up = lambda F: LPM.upsample(cap["up"], F)
    if Ld is not None:
        same_geo = raw is not None and raw["spec"].shape == r0["spec"].shape and \
            np.allclose(raw["spec"], r0["spec"], atol=1e-9) and np.allclose(raw["diff"], r0["diff"], rtol=1e-6, atol=1e-30)
        if off:
            return -Ld
        if same_geo:                                    # intensity/colour: exact
            g = I / r0["I"] if r0["I"] > 1e-12 else 1.0
            crat = rgb / np.maximum(np.asarray(r0["rgb"], dtype=np.float64), 1e-6)
            f = g * crat
            if np.allclose(f, 1.0, atol=1e-6):
                return None
            return Ld * (f - 1.0)
        if model is None or raw is None:
            return None
        e_old = LPM.estimate(model, cap["objs"], r0["diff"] * r0["I"], r0["spec"] * r0["I"], r0["rgb"])
        e_new = LPM.estimate(model, cap["objs"], raw["diff"] * I, raw["spec"] * I, rgb)
        R, Z = LPM.relight_fields(e_old, e_new, cap["ok"], cap.get("gloss"))
        RZ = up(np.concatenate([R, Z], -1))              # one pass for both fields
        return Ld * (RZ[..., :3] - 1.0) + RZ[..., 3:]
    # without own pass: computed (0.44.4.19: from the materials, not from the
    # measured lights -- live they only hit the podium), minus the old effect
    chrome = bool(cap.get("chrome"))
    pm = LPM.chrome_model() if chrome else (cap.get("phys") or model)
    if pm is None or (raw is None and r0 is None):
        return None
    sk = "spec0" if chrome else "spec"                   # 0.44.4.21: chrome -- reflection without material
    tex = _tex_mean(scene, rig)
    new = np.zeros((cap["gh"], cap["gw"], 3)) if (raw is None or off) else \
        LPM.estimate(pm, cap["objs"], raw["diff"] * I, raw.get(sk, raw["spec"]) * I, rgb, cd=rgb * tex)
    if r0 is None or r0["off"]:
        old = np.zeros_like(new)
    else:
        c0 = np.asarray(r0["rgb"], dtype=np.float64)
        old = LPM.estimate(pm, cap["objs"], r0["diff"] * r0["I"], r0.get(sk, r0["spec"]) * r0["I"], c0,
                           cd=c0 * np.asarray(r0.get("tex", np.ones(3)), dtype=np.float64))
    d = new - old
    if not np.any(np.abs(d) > 1e-12):
        return None
    if cap.get("glass") is not None and not chrome:     # 0.44.4.18: light behind the glass
        d = LPM.fill_through(d, cap["glass"], cap["ok"])
    G_ = cap.get("guide")
    if G_ is not None and np.shape(G_) == (ph, pw):     # 0.44.4.20: fine edges
        return LPM.guided_upsample(cap["up"], d, cap["objs"], cap["ok"], G_)
    return up(d)


def sketch_exact(scene, cap, rigs):
    """Sketch from the light passes (fx dict like sketch_rgba) or None."""
    import numpy as np
    from qkCore import lightpass as LPM
    from qkCore import sketch as SK
    if not cap or not cap.get("ready") or cap.get("error") or "B" not in cap:
        return None
    if np.shape(cap["ok"]) != (int(_GB.gh), int(_GB.gw)) or tuple(cap["rect"]) != tuple(gb_rect()):
        return None                                      # grid changed: estimate instead
    sel = {r.id for r in rigs}
    todo = list(rigs)
    ids0 = set(cap.get("ids0") or cap["raw0"].keys())
    for r in SC.all_rigs(scene):                         # also changed, unselected ones (mute, solo)
        r0 = cap["raw0"].get(r.id)
        if r.id in sel:
            continue
        if (r0 is not None and sketch_key(scene, r) != r0["key"]) or \
                (r0 is None and r.id not in ids0 and SC.is_area_rig(r)):
            todo.append(r)                               # 0.44.4.18: also new lights, selected or not
    delta = None
    names, layers, exact, est = [], [], True, []
    for r in todo:
        if not SC.is_area_rig(r):
            continue
        raw = sketch_raw(scene, r)
        d = _exact_delta(scene, cap, r, raw)
        r0 = cap["raw0"].get(r.id)
        if r0 is None or r0.get("pid") not in cap["Ld"]:
            exact = False
            if d is not None:
                est.append(r.name)
        if d is not None:
            delta = d if delta is None else delta + d
        if r.id in sel:
            names.append(r.name)
            if raw is not None:
                layers.append({"s": raw["spec"], "d": raw["diff"], "rgb": _rig_rgb(r), "pool": raw.get("pool")})
    still = cap["still"]
    ph, pw = still.shape[:2]
    keep_ev = 0.0
    if delta is not None and cap.get("keep"):
        # 0.44.4.21 (Leonard: "I would like to always see the gradients clearly"):
        # darken overly bright areas until just below white
        k_ = LPM.keep_scale(cap["luts"], np.maximum(delta, 0.0), cap["B"])
        if k_ < 0.999:
            delta = np.where(delta > 0.0, delta * k_, delta)
            keep_ev = math.log2(k_)
    if delta is None:
        out = np.zeros((ph, pw, 4), dtype=np.uint8)      # nothing changed: the still image shows it
    else:
        img = LPM.compose_fast(still, cap["fB"], cap["B"], delta, cap["tab"])
        out = np.empty((ph, pw, 4), dtype=np.uint8)
        out[..., :3] = np.clip(img * 255.0 + 0.5, 0, 255).astype(np.uint8)
        out[..., 3] = 255
    lines = []
    if layers:
        gw, gh = cap["gw"], cap["gh"]
        x0, y0, x1, y1 = cap["rect"]
        sx, sy = (x1 - x0) / gw, (y1 - y0) / gh
        W, H = cap["W"], cap["H"]
        px = x0 + (np.arange(gw) + 0.5) * sx
        py = y0 + (np.arange(gh) + 0.5) * sy
        inside = ((py >= 0) & (py < H))[:, None] & ((px >= 0) & (px < W))[None, :]
        for ln in SK.outline(layers, (gh, gw), inside, calm=True):
            ln["pts"] = [(x0 + (x + 0.5) * sx, y0 + (y + 0.5) * sy) for x, y in ln["pts"]]
            lines.append(ln)
    return {"rig": rigs[0].id if rigs else None, "name": ", ".join(names), "w": pw, "h": ph,
            "rect": (0.0, 0.0, cap["W"], cap["H"]), "rgba": np.ascontiguousarray(out), "sketch": True,
            "exact": exact, "estimated": est, "lines": lines, "progress": 1.0, "keep_ev": keep_ev}


def effect_rgba(scene, mode):
    """Image of the selected light's effect (RGBA, grid size) or None."""
    import numpy as np
    rs = SC.rigs_from_selection(scene)
    rig = rs[0] if rs else None
    if rig is None:
        return None
    v = effect_map(scene, rig, mode)
    if v is None:
        return None
    rgb = _rig_rgb(rig)
    a = (np.clip(v, 0, 1) ** 0.6) * (200 if mode == "glanz" else 150)
    # line at 50 % (edge of the effect)
    m = v >= 0.5
    edge = m & ~(np.roll(m, 1, 0) & np.roll(m, -1, 0) & np.roll(m, 1, 1) & np.roll(m, -1, 1))
    out = np.zeros(v.shape + (4,), dtype=np.uint8)
    for k in range(3):
        out[..., k] = int(255 * rgb[k])
    out[..., 3] = np.clip(a, 0, 255).astype(np.uint8)
    out[edge, :3] = (255, 255, 255)
    out[edge, 3] = 230
    return {"rig": rig.id, "name": rig.name, "w": v.shape[1], "h": v.shape[0], "rect": gb_rect(),
            "rgba": np.ascontiguousarray(out), "progress": _GB.pos / float(max(len(_GB.order), 1))}


# ---------------------------------------------------------------- light pool oval (0.30)
# The spot is controlled via its light pool: an oval on the surface,
# in perspective in the image. State (tag SLKI, key "ov"):
#   C   centre of the pool (world)    N  surface normal
#   u   direction in the surface towards the light (side)
#   th  tilt against the normal (rad)   L  distance spotlight -> centre
#   b   half minor axis (size)      bi half minor axis inner (soft edge)
# From this (qkCore.spotfit): cone alpha, major axis a, position, target, hardness.
OV_MAX_TH = math.radians(75.0)


def _plane_basis(N, u):
    N = vec.norm(N)
    u = vec.norm(vec.sub(u, vec.scale(N, vec.dot(u, N))), PL_any_perp(N))
    w = vec.cross(N, u)
    return N, u, w


def PL_any_perp(N):
    a = (1.0, 0.0, 0.0) if abs(N[0]) < 0.9 else (0.0, 1.0, 0.0)
    return vec.norm(vec.cross(N, a))


def oval_of(rig):
    """State of the light pool (spot brush) or None."""
    it = intent_of(rig)
    if not it or it.get("b") != "spot" or not it.get("ov"):
        return None
    o = dict(it["ov"])
    for k in ("C", "N", "u"):
        o[k] = tuple(o[k])
    return o


def _oval_migrate(scene, rig, it):
    """Compute the light pool from the spot's position, target, cone and hardness
    (exact, LIVE 0.30 checked on Spot_04) -- shadow casting thus sets
    the oval to the new pose."""
    from qkCore import spotfit as F
    try:
        if not (SC.is_area_rig(rig) and SC.target_on(rig)) or SC.target_of(scene, rig) is None:
            return None
        P = tuple(it["p"][0][0:3])
        N = vec.norm(tuple(it["p"][0][3:6]))
        S = (SC._f(rig, "slLPX", 0.0), SC._f(rig, "slLPY", 0.0), SC._f(rig, "slLPZ", 0.0))
        T = SC._world_pos(SC.target_of(scene, rig))
        al = math.radians(max(SC._f(rig, "slBeam", 30.0), 1.0) * 0.5)
        k = SC._f(rig, "slHardness", 0.6)
        h = vec.dot(vec.sub(S, P), N)
        if h <= 1e-4:
            return None
        A = vec.norm(vec.sub(T, S))
        th = math.acos(max(-1.0, min(1.0, -vec.dot(A, N))))
        if th + al >= F.MAX_SUM:
            return None
        Fp = vec.sub(S, vec.scale(N, h))
        d = vec.sub(T, Fp)
        d = vec.sub(d, vec.scale(N, vec.dot(d, N)))
        u = vec.scale(vec.norm(d), -1.0) if vec.length(d) > 1e-6 else PL_any_perp(N)
        t1, t2 = math.tan(th - al), math.tan(th + al)
        C = vec.sub(Fp, vec.scale(u, 0.5 * h * (t1 + t2)))
        L = vec.length(vec.sub(S, C))
        _a, b, _x, _h = F.footprint(th, al, L)
        ali = al * max(0.0, min(1.0, k))
        t1i, t2i = math.tan(th - ali), math.tan(th + ali)
        ai = 0.5 * h * (t2i - t1i)
        ei = math.sin(th) / max(math.cos(ali), 1e-9)
        bi = ai * math.sqrt(max(0.0, 1.0 - ei * ei))
        return {"C": tuple(C), "N": tuple(N), "u": tuple(u), "th": th, "L": L, "b": b, "bi": bi}
    except Exception as e:
        SC.log("Light pool from old spot %s: %s" % (rig.name, e))
        return None


def oval_solve(ov):
    """Derived quantities: alpha, a, xc, h, S (spotlight), T (target),
    k (hardness), inner/outer ellipses (centre, a, b)."""
    from qkCore import spotfit as F
    N, u, w = _plane_basis(ov["N"], ov["u"])
    th = max(0.0, min(OV_MAX_TH, float(ov["th"])))
    L = max(float(ov["L"]), 0.05)
    b = max(float(ov["b"]), 1e-3)
    al = F.alpha_for_b(th, L, b)
    a, b2, xc, h = F.footprint(th, al, L)
    C = tuple(ov["C"])
    Fp = vec.add(C, vec.scale(u, xc))             # foot point
    S = vec.add(Fp, vec.scale(N, h))
    T = vec.sub(Fp, vec.scale(u, h * math.tan(th)))
    bi = min(max(float(ov.get("bi", 0.6 * b)), 0.0), b2 * 0.999)
    k = F.hardness_for(th, al, L, bi)
    al_in = al * k
    t1, t2 = math.tan(th - al_in), math.tan(th + al_in)
    a_in = 0.5 * h * (t2 - t1)
    xc_in = 0.5 * h * (t1 + t2)
    e_in = math.sin(th) / max(math.cos(al_in), 1e-9)
    b_in = a_in * math.sqrt(max(0.0, 1 - e_in * e_in))
    C_in = vec.sub(Fp, vec.scale(u, xc_in))
    return {"alpha": al, "a": a, "b": b2, "h": h, "S": S, "T": T, "k": k, "N": N, "u": u, "w": w,
            "C": C, "C_in": C_in, "a_in": a_in, "b_in": b_in, "L": L, "th": th}


def oval_curves(sol, n=48):
    def ell(Cc, a, b):
        return [vec.add(Cc, vec.add(vec.scale(sol["u"], -a * math.cos(t)), vec.scale(sol["w"], b * math.sin(t))))
                for t in [2 * math.pi * k / n for k in range(n)]]
    out = ell(sol["C"], sol["a"], sol["b"])
    inn = ell(sol["C_in"], sol["a_in"], sol["b_in"]) if sol["a_in"] > 1e-4 else []
    handles = [("C", sol["C"]),
               ("M", vec.sub(sol["C"], vec.scale(sol["u"], sol["a"]))),
               ("W", vec.add(sol["C"], vec.scale(sol["w"], sol["b"]))),
               ("S", vec.add(sol["C_in"], vec.scale(sol["w"], -sol["b_in"])))]
    return out, inn, handles


SPOT_CORE_FRAC = 0.6       # core (bi) / edge (b) of a new light pool (oval_default)


def oval_from_core(scene, P, N, eye, r, side=None, th=None):
    """0.44.4.6 (Leonard: "when I drag out a spot, a much smaller one
    is created" -- "bright core up to the circle"): the dragged circle is the bright
    core (bi = r); the soft edge fades out beyond it (b = r / 0.6). Up to
    0.44.4.5 the circle was the outer edge, the core only 60 % of it."""
    return oval_default(scene, P, N, eye, b=float(r) / SPOT_CORE_FRAC, side=side, th=th)


def oval_default(scene, P, N, eye, b=None, side=None, th=None):
    """Initial state: light obliquely from the camera side, tilted 35 degrees."""
    C, R = SC.canvas_frame(scene)
    N = vec.norm(N)
    V = vec.norm(vec.sub(P, eye))
    toward_cam = vec.scale(V, -1.0)
    u = vec.sub(toward_cam, vec.scale(N, vec.dot(toward_cam, N)))
    up = (0.0, 1.0, 0.0)
    u = vec.add(u, vec.scale(vec.sub(up, vec.scale(N, vec.dot(up, N))), 0.6))
    u = vec.norm(u, PL_any_perp(N)) if side is None else vec.norm(side)
    L = new_light_distance(scene, P, N, at=P)            # 0.44.3.14: Near/Far
    b = b if b is not None else L * math.tan(math.radians(12.0))
    return {"C": tuple(P), "N": tuple(N), "u": tuple(u), "th": math.radians(35.0 if th is None else float(th)), "L": L,
            "b": b, "bi": SPOT_CORE_FRAC * b}


def _ray(scene, px, py):
    cr = camera_rays(scene)
    eye, X, Y, Z, hw, hh, W, H = cr
    u, v = (float(t) for t in CL.pix_to_tan(cr, px, py))
    return eye, vec.norm(vec.add(vec.add(vec.scale(X, u), vec.scale(Y, v)), vec.scale(Z, -1.0)))


def _on_plane(scene, px, py, C, N):
    eye, d = _ray(scene, px, py)
    den = vec.dot(d, N)
    if abs(den) < 1e-9:
        return None
    t = vec.dot(vec.sub(C, eye), N) / den
    if t <= 0:
        return None
    return vec.add(eye, vec.scale(d, t))


POOL_OCCLUDER_FRAC = 0.05     # 0.44.3.5: large models -- this much closer than the plane = in front


def _surface_obj(P, N):
    """0.44.3.5: object (index in _MESH["tm"]) of the surface P lies on
    (N = its normal), or None (no own mesh, nothing found)."""
    import numpy as np
    from qkCore import raycast as RC
    tris, tm = _MESH.get("tris"), _MESH.get("tm")
    if _MESH.get("big") or tris is None or tm is None or len(tris) == 0 or len(tm) != len(tris):
        return None
    P, N = np.asarray(P, dtype=np.float64), np.asarray(vec.norm(N), dtype=np.float64)
    for sgn in (1.0, -1.0):                       # normal may face the camera
        E = P + sgn * N * 0.002
        t, ti, _u, _v = RC.intersect_many(E[None], (-sgn * N)[None], tris, full=True)
        if np.isfinite(t[0]) and ti[0] >= 0 and t[0] < 0.01:
            return int(tm[int(ti[0])])
    return None


def _obj_hit(scene, px, py, obj):
    """0.44.3.5: hit of the view ray on object obj only -- also behind
    other objects. (P, N) or None."""
    import numpy as np
    from qkCore import raycast as RC
    tris, nrm, tm = _MESH.get("tris"), _MESH.get("nrm"), _MESH.get("tm")
    sel = np.nonzero(tm == obj)[0]
    if len(sel) == 0:
        return None
    eye, d = _ray(scene, px, py)
    E, Dv = np.asarray(eye, dtype=np.float64), np.asarray(d, dtype=np.float64)
    t, ti, bu, bv = RC.intersect_many(E[None], Dv[None], tris[sel], full=True)
    if not np.isfinite(t[0]) or ti[0] < 0:
        return None
    k, u, v = int(sel[int(ti[0])]), float(bu[0]), float(bv[0])
    Pw = E + Dv * float(t[0])
    if nrm is not None and len(nrm) == len(tris):
        n = (1.0 - u - v) * nrm[k][0] + u * nrm[k][1] + v * nrm[k][2]
    else:
        tri = tris[k]
        n = np.cross(tri[1] - tri[0], tri[2] - tri[0])
    ln = float(np.linalg.norm(n))
    if ln < 1e-12:
        return None
    n = n / ln
    if float(np.dot(n, Dv)) > 0.0:                # towards the camera
        n = -n
    return tuple(float(c) for c in Pw), tuple(float(c) for c in n)


def pool_hit(scene, px, py, P0, N0, front=False):
    """0.44.3.5 (Leonard: „when I want to place the spot right behind the bottle
    ... the spot jumps onto the bottle“): point for the centre of a
    light pool under (px, py). front=True (Cmd): the frontmost surface, as
    before. Otherwise the pool stays on its surface (P0, N0): the same object,
    even behind others; if the ray misses it (beyond its edge),
    the frontmost surface. Without own mesh (large models): the frontmost
    surface, unless it lies well in front of the pool's plane -- then the plane.
    (P, N) or None."""
    h, _w = octane_hit(scene, px, py)
    fh = (tuple(h[0]), tuple(h[1])) if h is not None else None
    if front or P0 is None or N0 is None:
        return fh
    obj = None
    try:
        obj = _surface_obj(P0, N0)
    except Exception as e:
        SC.log("Light pool surface: %s" % e)
    if obj is not None:
        try:
            oh = _obj_hit(scene, px, py, obj)
        except Exception as e:
            SC.log("Light pool surface: %s" % e)
            oh = None
        return oh if oh is not None else fh
    X = _on_plane(scene, px, py, P0, N0)
    if X is None:
        return fh
    if fh is None:
        return tuple(X), tuple(N0)
    eye, _d = _ray(scene, px, py)
    tX, tH = vec.length(vec.sub(X, eye)), vec.length(vec.sub(fh[0], eye))
    if tH < tX * (1.0 - POOL_OCCLUDER_FRAC):
        return tuple(X), tuple(N0)                # something is in front: continue behind it
    return fh



LOCK_STEP_PX = 3.0         # 0.53.1: step size when sampling the drag (large models)
LOCK_MAX_STEPS = 64
LOCK_NORMAL_COS = 0.6428     # cos 50 degrees: sharper bends = other surface


def surface_lock_hit(scene, ax, ay, px, py):
    """0.53.1 (Leonard: „when moving I would like a key so that
    it stays on the clicked surface and does not jump elsewhere“):
    hit for the mouse (px, py), but only on the surface under the press point
    (ax, ay). (P, N, V, eye) or None (no product at the press point).
    - With own mesh: the same object, even behind other objects; outside
      the object the last point on it along the drag.
    - Large models (no mesh per object): sample the drag from the press point
      and stop at the first depth jump or bend (> 50 degrees)."""
    h0 = _hit_any(scene, ax, ay)
    if h0 is None:
        return None
    P0, N0, _V0, eye = h0

    def full(P, N):
        return tuple(P), tuple(N), vec.norm(vec.sub(P, eye)), eye
    obj = _surface_obj(P0, N0)
    if obj is not None:
        r = _obj_hit(scene, px, py, obj)
        if r is not None:
            return full(*r)
        lo, hi, best = 0.0, 1.0, (P0, N0)                # edge of the object along the drag
        for _i in range(10):
            t = 0.5 * (lo + hi)
            r = _obj_hit(scene, ax + (px - ax) * t, ay + (py - ay) * t, obj)
            if r is not None:
                lo, best = t, r
            else:
                hi = t
        return full(*best)
    cr = camera_rays(scene)
    n = int(min(LOCK_MAX_STEPS, max(1, math.ceil(math.hypot(px - ax, py - ay) / LOCK_STEP_PX))))
    step = math.hypot(px - ax, py - ay) / n
    prev = (P0, N0)
    for k in range(1, n + 1):
        t = k / float(n)
        h = _hit_any(scene, ax + (px - ax) * t, ay + (py - ay) * t)
        if h is None:
            break
        P, N = h[0], h[1]
        z = max(vec.length(vec.sub(prev[0], eye)), 1e-6)
        V = vec.norm(vec.sub(prev[0], eye))
        cos_v = max(abs(vec.dot(vec.norm(prev[1]), V)), 0.15)   # seen at a grazing angle = larger steps
        reach = 4.0 * max(step, 1.0) * 2.0 * z * cr[4] / max(cr[6], 1.0) / cos_v
        if vec.length(vec.sub(P, prev[0])) > reach or vec.dot(vec.norm(N), vec.norm(prev[1])) < LOCK_NORMAL_COS:
            break
        prev = (P, N)
    return full(*prev)


def oval_update(scene, ov, what, px=None, py=None, steps=None, D=None, front=False):
    """New state after a gesture (pure, writes nothing).
    what: C (centre), M (major axis: side + tilt), W (size),
    S (soft edge), dist (distance, pool stays), dir (direction D).
    0.44.3.5: C stays on the pool's surface (pool_hit), front = frontmost."""
    from qkCore import spotfit as F
    ov = dict(ov)
    sol = oval_solve(ov)
    if what == "C":
        h = pool_hit(scene, px, py, ov.get("C"), ov.get("N"), front=front)
        if h is not None:
            ov["C"], ov["N"] = tuple(h[0]), tuple(h[1])
            _N, u, _w2 = _plane_basis(h[1], ov["u"])
            ov["u"] = tuple(u)
        else:
            X = _on_plane(scene, px, py, sol["C"], sol["N"])
            if X is not None:
                ov["C"] = tuple(X)
        return ov
    if what in ("M", "W", "S"):
        X = _on_plane(scene, px, py, sol["C"], sol["N"])
        if X is None:
            return ov
        m = vec.sub(X, sol["C"])
        m = vec.sub(m, vec.scale(sol["N"], vec.dot(m, sol["N"])))
        if what == "M":
            a = vec.length(m)
            if a > 1e-6:
                ov["u"] = tuple(vec.scale(vec.norm(m), -1.0))
            th, _al = F.theta_for_a(sol["L"], sol["b"], max(a, sol["b"]))
            ov["th"] = min(th, OV_MAX_TH)
        elif what == "W":
            b = abs(vec.dot(m, sol["w"])) or vec.length(m)
            ratio = (sol["b_in"] / sol["b"]) if sol["b"] > 1e-9 else 0.6
            ov["b"] = max(b, 1e-3)
            ov["bi"] = ratio * ov["b"]
        else:
            mi = vec.sub(X, sol["C_in"])
            bi = abs(vec.dot(mi, sol["w"]))
            ov["bi"] = max(0.0, min(bi, sol["b"] * 0.98))
        return ov
    if what == "dist":
        L = max(0.05, sol["L"] * (1.15 ** float(steps or 0.0)))
        th, _al = F.solve_keep_oval(sol["a"], sol["b"], L)
        ov["L"], ov["th"] = L, min(th, OV_MAX_TH)
        return ov
    if what == "dir" and D is not None:
        D = vec.norm(D)
        N = sol["N"]
        th = math.acos(max(-1.0, min(1.0, vec.dot(D, N))))
        ov["th"] = min(th, OV_MAX_TH)
        uu = vec.sub(D, vec.scale(N, vec.dot(D, N)))
        if vec.length(uu) > 1e-4:
            ov["u"] = tuple(vec.norm(uu))
        return ov
    return ov


def apply_oval(scene, rig, ov, pts=None):
    """Set the spot from the oval (target, position, cone, hardness)."""
    import json
    sol = oval_solve(ov)
    if not (SC.is_area_rig(rig) and SC.rig_type(rig) == "spot"):
        raise RuntimeError("Only spots have a light pool.")
    if not SC.target_on(rig) or SC.target_of(scene, rig) is None:
        SC.enable_target(scene, rig)
    SC.set_pos_soft(SC.target_of(scene, rig), sol["T"])
    SC.set_light_pos(rig, tuple(sol["S"]))
    SC.set_chan_soft(rig, "slBeam", max(1.0, min(170.0, math.degrees(2.0 * sol["alpha"]))))
    SC.set_chan_soft(rig, "slHardness", max(0.0, min(1.0, sol["k"])))
    SC.push_spot(scene, rig)
    it = intent_of(rig) or {"b": "spot"}
    it["b"] = "spot"
    it["p"] = [[round(float(v), 4) for v in tuple(sol["C"]) + tuple(sol["N"])]]
    it["ov"] = {"C": [round(v, 5) for v in ov["C"]], "N": [round(v, 5) for v in ov["N"]],
                "u": [round(v, 5) for v in ov["u"]], "th": float(ov["th"]), "L": float(ov["L"]),
                "b": float(ov["b"]), "bi": float(ov.get("bi", 0.6 * ov["b"]))}
    it.pop("dw", None)
    SC.set_tag(rig, TAG_INTENT, json.dumps(it, separators=(",", ":")))
    return sol


def oval_pixels(scene, ov, cr=None):
    """Curves and handles in kit pixels (for overlay and preview)."""
    cr = cr or camera_rays(scene)
    sol = oval_solve(ov)
    out, inn, hs = oval_curves(sol)
    res = {"outer": _clip_poly(cr, out), "inner": _clip_poly(cr, inn) if inn else [], "handles": []}
    for role, P in hs:
        c = _cam(cr, P)
        if c[2] >= NEAR:
            q = _cam_to_pix(cr, c)
            res["handles"].append((q[0], q[1], role))
    S = _cam(cr, sol["S"])
    res["S"] = _cam_to_pix(cr, S) if S[2] >= NEAR else None
    return res



def paint_vis(rig):
    v = SC.read_tag(rig, TAG_PAINTVIS) or ""
    return v if v in ("lock", "hide") else ""


def set_paint_vis(rig, state):
    SC.set_tag(rig, TAG_PAINTVIS, state if state in ("lock", "hide") else "")


# ---------------------------------------------------------------- real light pool (0.31.2)
# The oval lives in the plane of the target point. If the cone extends past an
# edge, the light lands elsewhere (LIVE: Spot_04 on the cube's top
# face, the rest behind it on the floor). Hence: intersect the cone's edge rays
# with the real geometry, drop occluded points.
_TRIS = {"t": 0.0, "tris": None, "key": None}
_FOOT = {}


def _tris(scene):
    # 0.35: same cache as the image buffer (previously re-read every 5 s ->
    # stutter, and the light pool was recomputed each time)
    return product_mesh(scene)[0]


def _receiver_plane(S, A, tris, RC, T=None):
    """(point, normal) of the lit surface at target T (0.41.5: where
    the spot aims -- not the first object on the axis), or None."""
    import numpy as np
    O = S
    if T is not None:
        L = float(np.linalg.norm(np.asarray(T) - S))
        O = np.asarray(T, dtype=np.float64) - A * max(0.02 * L, 1e-3)   # just in front of the target
    t, ti, _u, _v = RC.intersect_many(O[None, :], A[None, :], tris, full=True)
    if not np.isfinite(t[0]) or ti[0] < 0:
        return None
    tri = tris[int(ti[0])]
    N = np.cross(tri[1] - tri[0], tri[2] - tri[0])
    ln = np.linalg.norm(N)
    if ln < 1e-12:
        return None
    N = N / ln
    if N @ A > 0:
        N = -N
    return O + A * float(t[0]), N


def spot_footprint(scene, rig, cr, n=72):
    """{'outer': [[(x, y), ...], ...], 'inner': [...]} -- visible parts of the
    real light pool (kit pixels), or None."""
    if not (SC.is_area_rig(rig) and SC.target_on(rig) and SC.target_of(scene, rig) is not None):
        return None
    S = (SC._f(rig, "slLPX", 0.0), SC._f(rig, "slLPY", 0.0), SC._f(rig, "slLPZ", 0.0))
    T = SC._world_pos(SC.target_of(scene, rig))
    al = math.radians(max(SC._f(rig, "slBeam", 30.0), 0.5) * 0.5)
    k = max(0.0, min(1.0, SC._f(rig, "slHardness", 0.6)))
    return footprint_for(scene, cr, S, T, al, k, n, rig.id)


def foot_shadow():
    """0.41.5: True = shadows of other objects cut off the pool (as the
    light really falls); False (default) = pool continues on the
    hit surface so size and softness stay readable."""
    try:
        return bool(int(lx.eval("user.value qkLight.footShadow ?")))
    except Exception:
        return False


def footprint_for(scene, cr, S, T, al, k, n=72, rid=""):
    """Real light pool for a cone (apex S, target T, half angle al,
    hardness k) -- also for the preview while dragging (0.34.1)."""
    import numpy as np
    from qkCore import raycast as RC
    eye = cr[0]
    shadow = foot_shadow()
    key = (rid, tuple(round(v, 4) for v in tuple(S) + tuple(T)), round(al, 5), round(k, 4),
           tuple(round(v, 4) for v in eye), _cal_key(cr), id(_TRIS["tris"]), n, shadow)
    if key in _FOOT:
        return _FOOT[key]
    tris = _tris(scene)
    if tris is None or len(tris) == 0 or _MESH.get("big"):
        return None
    A = vec.norm(vec.sub(T, S))
    p1 = PL_any_perp(A)
    p2 = vec.cross(A, p1)
    rec = None                                   # receiving plane at the target (without shadows)
    if not shadow:
        rec = _receiver_plane(np.asarray(S, dtype=np.float64), np.asarray(A, dtype=np.float64), tris, RC,
                              np.asarray(T, dtype=np.float64))
    out = {}
    for name, a in (("outer", al), ("inner", al * k)):
        if a < 1e-4:
            out[name] = []
            continue
        phis = np.linspace(0.0, 2.0 * math.pi, n, endpoint=False)
        Av, P1, P2 = np.asarray(A), np.asarray(p1), np.asarray(p2)
        D = (np.cos(a) * Av)[None, :] + np.sin(a) * (np.cos(phis)[:, None] * P1[None, :]
                                                      + np.sin(phis)[:, None] * P2[None, :])
        O = np.repeat(np.asarray(S, dtype=np.float64)[None, :], n, axis=0)
        t = RC.intersect_many(O, D, tris)
        if rec is not None:
            # hit in front of the receiving plane = shadow caster: continue drawing
            # on the plane there (0.41.5)
            P0, N = rec
            dn = D @ N
            tp = np.where(np.abs(dn) > 1e-9, ((P0 - O) @ N) / np.where(np.abs(dn) > 1e-9, dn, 1.0), np.inf)
            tp = np.where(tp > 0, tp, np.inf)
            occl = np.isfinite(tp) & (~np.isfinite(t) | (t < tp * 0.97))
            t = np.where(occl, tp, t)
        H = O + D * np.where(np.isfinite(t), t, 0.0)[:, None]
        E = np.repeat(np.asarray(eye, dtype=np.float64)[None, :], n, axis=0)
        V = H - E
        dist = np.linalg.norm(V, axis=1)
        tv = RC.intersect_many(E, V / np.maximum(dist, 1e-9)[:, None], tris)
        vis = np.isfinite(t) & (tv >= dist * (1.0 - 2e-3) - 1e-4)
        step = np.linalg.norm(np.roll(H, -1, axis=0) - H, axis=1)
        med = float(np.median(step[np.isfinite(t)])) if np.isfinite(t).any() else 0.0
        segs, cur = [], []
        for i in range(n + 1):
            j = i % n
            if vis[j]:
                if cur and i > 0 and step[(j - 1) % n] > 4.0 * max(med, 1e-6):
                    segs.append(cur)
                    cur = []
                c = _cam(cr, tuple(H[j]))
                if c[2] >= NEAR:
                    cur.append(_cam_to_pix(cr, c))
            else:
                if len(cur) > 1:
                    segs.append(cur)
                cur = []
        if len(cur) > 1:
            segs.append(cur)
        out[name] = segs
    if len(_FOOT) > 64:
        _FOOT.clear()
    _FOOT[key] = out
    return out


# ---------------------------------------------------------------- effect handles (0.32)
# Every light is controlled via its effect on the product:
#   gloss lights (area, studio): outline of the emitter in the reflection,
#   gradient as 50 % and 10 % lines; handles H (brightest spot = spot in the
#   scrim), K (core), F (falloff), Z (size without gradient).
#   light (matte): brightening lines (50 %, 10 %).
# Everything from the image buffer (_GB), cached per light.
_FX = {}
FX_PURPOSE = ("licht",)


# ---------------------------------------------------------------- spots in the image (0.34)
# As in the scrim editor, but directly in the gloss: per spot H (position), K (core),
# F (softness), T (tilt; dimensions as scrim.tilt_handle). Roles carry the
# spot index: "H0", "K1", ...
TILT_MAX, TILT_BASE, TILT_SPAN = 80.0, 0.25, 0.75


def spots_list(params):
    out = [{"x": float(params.get("spot_x", 0.0)), "y": float(params.get("spot_y", 0.0)),
            "size": float(params.get("spot_size", 0.7)), "soft": float(params.get("spot_soft", 2.0)),
            "tilt": float(params.get("spot_tilt", 0.0)), "dir": float(params.get("spot_tilt_dir", 90.0)),
            "shape": float(params.get("spot_shape", 0.0) or 0.0),
            "col": tuple(params.get("spot_col", (1.0, 1.0, 1.0)))}]
    for sp in params.get("spots", []) or []:
        g = float(sp.get("gain", 1.0))
        col = sp.get("col", (1.0, 1.0, 1.0))
        out.append({"x": float(sp.get("x", 0.0)), "y": float(sp.get("y", 0.0)),
                    "size": float(sp.get("size", 0.7)), "soft": float(sp.get("soft", 2.0)),
                    "tilt": float(sp.get("tilt", 0.0)), "dir": float(sp.get("dir", 90.0)),
                    "shape": float(sp.get("shape", 0.0) or 0.0),
                    "col": tuple(c * g for c in col)})
    return out


def lamp_base(sp):
    """0.44.4.8: foot point of a linear lamp's arrow -- the point of its
    start line closest to the card centre (that is where the arrow sits,
    wherever the lamp's x/y lies on the line)."""
    a = math.radians(float(sp.get("dir", 0.0)))
    nx, ny = -math.sin(a), math.cos(a)                    # along the line
    t = -(float(sp["x"]) * nx + float(sp["y"]) * ny)
    return float(sp["x"]) + t * nx, float(sp["y"]) + t * ny


AFF_SIGMA = 0.6            # 0.44.4.20: width (card units) of the local image-to-card approximation
AFF_MAX = 600


def affine_points(x, y, ok, f):
    """0.44.4.20: support points (card point -> kit pixel) of the reflection for
    handles lying beside the product. (4, n) or None."""
    import numpy as np
    m = ok & np.isfinite(x) & np.isfinite(y) & (np.abs(x) <= 1.8) & (np.abs(y) <= 1.8)
    jj, ii = np.nonzero(m)
    if len(jj) < 6:
        return None
    if len(jj) > AFF_MAX:
        k = np.linspace(0, len(jj) - 1, AFF_MAX).astype(int)
        jj, ii = jj[k], ii[k]
    px = np.empty(len(jj))
    py = np.empty(len(jj))
    for n_, (j_, i_) in enumerate(zip(jj, ii)):
        q = f(i_, j_)
        px[n_], py[n_] = q[0], q[1]
    return np.vstack([x[jj, ii], y[jj, ii], px, py])


def _aff_fit(pts, tx, ty):
    """Weighted approximation card point -> pixel around (tx, ty): matrix (3, 2)."""
    import numpy as np
    X = np.column_stack([pts[0], pts[1], np.ones(pts.shape[1])])
    w = np.exp(-((pts[0] - tx) ** 2 + (pts[1] - ty) ** 2) / (AFF_SIGMA ** 2)) + 1e-3
    sw = np.sqrt(w)[:, None]
    M, *_r = np.linalg.lstsq(X * sw, np.column_stack([pts[2], pts[3]]) * sw, rcond=None)
    return M


def affine_px(pts, tx, ty):
    """Card point -> kit pixel from the support points (also beside the product)."""
    import numpy as np
    if pts is None:
        return None
    pts = np.asarray(pts, dtype=np.float64)
    M = _aff_fit(pts, tx, ty)
    q = np.array([tx, ty, 1.0]) @ M
    return (float(q[0]), float(q[1]))


def affine_card(pts, px, py, start=None):
    """Kit pixel -> card point: inverse of affine_px (local, 3 steps)."""
    import numpy as np
    if pts is None:
        return None
    pts = np.asarray(pts, dtype=np.float64)
    tx, ty = start if start is not None else (0.0, 0.0)
    for _k in range(4):
        M = _aff_fit(pts, tx, ty)
        A = M[:2].T                                     # (2, 2): [px, py] = A [x, y] + b
        b = M[2]
        try:
            xy = np.linalg.solve(A, np.array([px, py]) - b)
        except np.linalg.LinAlgError:
            return None
        if not np.all(np.isfinite(xy)):
            return None
        tx, ty = float(xy[0]), float(xy[1])
    return (tx, ty)


def _aff_lines(cr, pts, field_fn, level, span=2.4, n=96, card_only=False):
    """Line field = level, computed on a grid in card coordinates and
    drawn via affine_px (lamps beside the product)."""
    import numpy as np
    xs = np.linspace(-span, span, n)
    X, Y = np.meshgrid(xs, xs[::-1])
    F = field_fn(X, Y)
    st = xs[1] - xs[0]
    valid = ((np.abs(X) <= 1.0) & (np.abs(Y) <= 1.0)) if card_only else None
    fm = lambda c, r: affine_px(pts, -span + c * st, span - r * st)
    return _lines(cr, F, level, valid, fm)


LAMP_ARM_MAX_PX = 160.0     # 0.51.10: tip/diamond at most this far from the lamp

MAIN_GROW = 3              # 0.51.14: grid cells around the main reflection in which lamps may still lie


def main_region(ins, grow=MAIN_GROW):
    """Largest connected piece of the reflection (grid), grown by grow cells
    -- lamp symbols and handles lie there."""
    import numpy as np
    from qkCore import contour as CT
    m = CT.largest_blob(ins)
    for _ in range(int(grow)):
        g = m.copy()
        g[1:, :] |= m[:-1, :]
        g[:-1, :] |= m[1:, :]
        g[:, 1:] |= m[:, :-1]
        g[:, :-1] |= m[:, 1:]
        m = g
    return np.asarray(m, dtype=bool)


def lamp_symbols(cr, params, x, y, ok, fmap, at, pts=None):
    """0.44.4.8 (Leonard: "I find the handles and symbols very confusing.
    Can we make this simpler? Maybe also with the edit mode, where
    you place the lamps on the scrim"): one symbol per lamp for the
    lamp mode. Round: circle = 50 % line of the lamp ("ring"), centre "c".
    Gradient: start line ("line", clipped to the card) and arrow from "c"
    (lamp_base) to the 50 % point "tip" (symmetric: "tip2" to the other side).
    Pixels in kit coordinates (fmap), points None if not visible."""
    import numpy as np
    from qkCore import lobe as LB
    from qkCore import contour as CT
    incard = ok & (np.abs(x) <= 1.0) & (np.abs(y) <= 1.0)
    out = []
    at0 = at

    def calm(field, level, valid):
        # 0.51.2 (Leonard: "in lamp mode it looks wild again and you cannot find the
        # lamp"): like the outline -- soft, only the large pieces, smooth
        return _lines(cr, CT.blur_valid(field, valid, OUTLINE_BLUR), level, valid, fmap, calm=True)

    def at(tx, ty, tol=0.04):                           # 0.44.4.20: approximated next to the product
        if pts is None:
            return at0(tx, ty, tol)
        q = at0(tx, ty, min(tol, 0.04))                 # otherwise the centre moved to the edge
        if q is None:
            q = affine_px(pts, tx, ty)
            if q is not None:
                ext.add((round(tx, 4), round(ty, 4)))
        return q if q is not None else at0(tx, ty, tol)
    def rel(c_img, cx, cy, tx, ty):
        """0.51.10 (Leonard: "especially the green direction pointer jumps around wildly
        and away"): tip/diamond as offset from the centre in the image -- locally
        linear (image-card approximation at the centre) instead of the cell that
        reflects the card point (on the sheet metal it was here one time, there the next)."""
        if c_img is None or pts is None:
            return None
        try:
            M = _aff_fit(np.asarray(pts, dtype=np.float64), cx, cy)
            dx, dy = M[0][0] * (tx - cx) + M[1][0] * (ty - cy), M[0][1] * (tx - cx) + M[1][1] * (ty - cy)
        except Exception:
            return None
        L = math.hypot(dx, dy)
        if not math.isfinite(L):
            return None
        if L > LAMP_ARM_MAX_PX:
            dx, dy = dx * LAMP_ARM_MAX_PX / L, dy * LAMP_ARM_MAX_PX / L
        return (c_img[0] + dx, c_img[1] + dy)
    for i, sp in enumerate(spots_list(params)):
        ext = set()
        sh = float(sp.get("shape", 0.0) or 0.0)
        col = tuple(min(1.0, c) for c in sp["col"])
        d = {"i": i, "shape": sh, "col": col, "ring": [], "line": [], "c": None, "tip": None, "tip2": None}
        if sh >= 0.5:
            a = math.radians(sp["dir"])
            ux, uy = math.cos(a), math.sin(a)
            sfield = (x - sp["x"]) * ux + (y - sp["y"]) * uy
            d["line"] = calm(np.where(incard, sfield, 0.0), 0.0, incard)
            bx, by = lamp_base(sp)
            d["c"] = at(bx, by, 0.04)
            Lg = {"spot_x": sp["x"], "spot_y": sp["y"], "spot_size": sp["size"], "spot_soft": sp["soft"],
                  "spot_tilt": 0.0, "spot_tilt_dir": sp["dir"], "spot_shape": sh}
            g10 = LB.spot_gradient(x, y, Lg)                 # 0.44.4.11: falloff (10 %)
            d["ring10"] = calm(np.where(incard, g10, 0.0), 0.1, incard)
            d["tip"] = rel(d["c"], bx, by, bx + ux * sp["size"], by + uy * sp["size"]) or \
                at(bx + ux * sp["size"], by + uy * sp["size"], 0.04)
            if sh >= 1.5:
                d["tip2"] = rel(d["c"], bx, by, bx - ux * sp["size"], by - uy * sp["size"]) or \
                    at(bx - ux * sp["size"], by - uy * sp["size"], 0.04)
        else:
            L = {"spot_x": sp["x"], "spot_y": sp["y"], "spot_size": sp["size"], "spot_soft": sp["soft"],
                 "spot_tilt": sp["tilt"], "spot_tilt_dir": sp["dir"], "spot_shape": 0.0}
            v = LB.spot_gradient(x, y, L)
            d["ring"] = calm(np.where(ok, v, 0.0), 0.5, ok)
            d["c"] = _lamp_centre(at(sp["x"], sp["y"], 0.25), d["ring"])     # 0.51.2
            # 0.44.4.11 (Leonard: "Before, you had much more control"): dashed
            # 10 % contour (softness) and tilt diamond as before
            d["ring10"] = calm(np.where(ok, v, 0.0), 0.1, ok)
            d["diamond"] = rel(d["c"], sp["x"], sp["y"], *_tilt_point(sp)) or at(*_tilt_point(sp), tol=0.04)
            if pts is not None and (round(sp["x"], 4), round(sp["y"], 4)) in ext:
                # 0.44.4.20 (Leonard: "the lamps have no handles in the render view"): the
                # lamp lies next to the reflection -- circles via the approximation
                fn = lambda X, Y, L=L: LB.spot_gradient(X, Y, L)
                d["ring"] = _aff_lines(cr, pts, fn, 0.5)
                d["ring10"] = _aff_lines(cr, pts, fn, 0.1)
        if sh >= 0.5 and pts is not None and not d["line"] and d["c"] is not None:
            a = math.radians(sp["dir"])
            ux, uy = math.cos(a), math.sin(a)
            fn = lambda X, Y, sp=sp, ux=ux, uy=uy: (X - sp["x"]) * ux + (Y - sp["y"]) * uy
            d["line"] = _aff_lines(cr, pts, fn, 0.0, span=1.05, n=48, card_only=True)
        d["ext"] = bool(ext)
        out.append(d)
    return out


def _inside(poly, q):
    """Point inside a closed line (even/odd)."""
    x, y = q
    n = len(poly)
    c = False
    for k in range(n - 1):
        (x1, y1), (x2, y2) = poly[k][:2], poly[k + 1][:2]
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / ((y2 - y1) or 1e-12):
            c = not c
    return c


def _lamp_centre(c, ring):
    """0.51.2: centre of a round lamp -- if the found grid point is not inside
    the (calm) 50 % circle, use its centroid (on curved sheet metal the
    centre jumped onto an island and the lamp could not be found)."""
    from qkCore import contour as CT
    loops = [ln for ln in ring or [] if CT.is_closed(ln)]
    if not loops:
        return c
    main = max(loops, key=CT.line_size)
    if c is not None and _inside(main, c):
        return c
    xs = [q[0] for q in main[:-1]]
    ys = [q[1] for q in main[:-1]]
    return (sum(xs) / len(xs), sum(ys) / len(ys))


def _snap_lamp_handles(handles, lamps):
    """0.51.2: put the lamp handles (H centre, K 50 %, F 10 %) on the calm
    symbols -- otherwise they lay on islands next to the lamp."""
    from qkCore import contour as CT
    by = {int(d.get("i", -1)): d for d in lamps or []}
    for k, h in enumerate(handles):
        role = h[2] if len(h) > 2 else ""
        if not isinstance(role, str) or len(role) < 2 or role[0] not in "HKF" or not role[1:].isdigit():
            continue
        d = by.get(int(role[1:]))
        if d is None or d.get("shape", 0.0) >= 0.5:
            continue
        q = None
        if role[0] == "H":
            q = d.get("c")
        else:
            lines = d.get("ring") if role[0] == "K" else d.get("ring10")
            if lines:
                q, _dist = CT.nearest_on(lines, h[:2])
        if q is not None:
            handles[k] = (float(q[0]), float(q[1])) + tuple(h[2:])


def _lamp_line(sp, off, n):
    """0.44.2: straight line across the direction of the linear lamp at distance off,
    clipped to the card."""
    import math as _m
    a = _m.radians(sp["dir"])
    ux, uy = _m.cos(a), _m.sin(a)
    ox, oy = sp["x"] + ux * off, sp["y"] + uy * off
    m = 4 * n
    pts = [(ox - uy * t, oy + ux * t) for t in (-3.0 + 6.0 * k / m for k in range(m + 1))]
    return [q for q in pts if abs(q[0]) <= 1.0 and abs(q[1]) <= 1.0]      # on the card


def lamp_outline_parts(sp, level_r, n=None):
    """0.44.4.7: like lamp_outline, but one list per line -- the symmetric
    linear lamp (shape 2) has two straight lines (+-level_r), the spot one circle."""
    import math as _m
    n = int(n or LAMP_RING)
    sh = float(sp.get("shape", 0.0) or 0.0)
    if sh >= 1.5:
        return [_lamp_line(sp, level_r, n), _lamp_line(sp, -level_r, n)]
    if sh >= 0.5:
        return [_lamp_line(sp, level_r, n)]
    t = [2.0 * _m.pi * k / n for k in range(n + 1)]
    return [[(sp["x"] + level_r * _m.cos(q), sp["y"] + level_r * _m.sin(q)) for q in t]]


def lamp_outline(sp, level_r, n=None):
    """0.44.2: card points of the 50 % or 10 % line of a lamp (radius
    level_r): circle for the spot, line across the direction for the linear lamp.
    0.44.4.7: symmetric (shape 2) both lines (+-level_r), the second one
    reversed -- as a polyline a U without a diagonal across the card."""
    import math as _m
    n = int(n or LAMP_RING)
    if float(sp.get("shape", 0.0) or 0.0) >= 1.5:
        a, b = lamp_outline_parts(sp, level_r, n)
        return a + b[::-1]
    if float(sp.get("shape", 0.0) or 0.0) >= 0.5:
        return _lamp_line(sp, level_r, n)
    t = [2.0 * _m.pi * k / n for k in range(n + 1)]
    return [(sp["x"] + level_r * _m.cos(q), sp["y"] + level_r * _m.sin(q)) for q in t]


# 0.44.4.7 profile ramp (Leonard: "presets left->right, right->left,
# symmetric"): ends of a dragged gradient -- card points ca (bright, as
# dragged) and cb with their u in the image. This tells the preset which end
# lies on the left in the image (the card may be mirrored/rotated).
TAG_GRADENDS = "QKGR"      # on the rig: JSON {"ua", "ub", "ca": [x, y], "cb": [x, y]}


def gradient_ends_text(frm, to, a, b):
    import json
    d = {"ua": round(float(frm[0]), 5), "ub": round(float(to[0]), 5),
         "ca": [round(float(a[0]), 5), round(float(a[1]), 5)],
         "cb": [round(float(b[0]), 5), round(float(b[1]), 5)]}
    return json.dumps(d, separators=(",", ":"))


def gradient_ends(rig):
    """Stored ends of the gradient (dict ca, cb, ua, ub) or None."""
    import json
    raw = SC.read_tag(rig, TAG_GRADENDS)
    if not raw:
        return None
    try:
        d = json.loads(raw)
        out = {"ca": (float(d["ca"][0]), float(d["ca"][1])), "cb": (float(d["cb"][0]), float(d["cb"][1])),
               "ua": float(d["ua"]), "ub": float(d["ub"])}
    except Exception:
        return None
    return out


def lamp_reach(sp, x, y):
    """0.44.2: distance core -> (x, y), for the linear lamp along its direction."""
    import math as _m
    if float(sp.get("shape", 0.0) or 0.0) >= 0.5:
        a = _m.radians(sp["dir"])
        return abs((x - sp["x"]) * _m.cos(a) + (y - sp["y"]) * _m.sin(a))
    return _m.hypot(x - sp["x"], y - sp["y"])


def lamp_list(scene, rig):
    """0.43.2: all lamps of the light (spots_list form), empty without lamps.
    Whether the gradient is on (slSpotMix) no longer matters here."""
    return spots_list(SC.spot_params_of(scene, rig)) if SC.has_lamps(rig) else []


def _lamp_gain(rig, idx):
    lamps = SC.lamp_dicts(rig)
    return float(lamps[idx].get("gain", 1.0)) if 0 <= idx < len(lamps) else 1.0


def card_xsign(scene, rig):
    """+1 if card +x points to the right in the reflection in the render image,
    otherwise -1 (from the centre and the W/W- handle; without handles +1)."""
    try:
        fd = fx_data(scene, rig, camera_rays(scene))
    except Exception as e:
        SC.log("Card direction: %s" % e)
        return 1.0
    c = fd.get("centre") if fd else None
    if c is None:
        return 1.0
    hs = {str(h[2]): h for h in fd.get("handles", ()) if len(h) > 2}
    if "W" in hs and abs(hs["W"][0] - c[0]) > 1.0:
        return 1.0 if hs["W"][0] > c[0] else -1.0
    if "W-" in hs and abs(hs["W-"][0] - c[0]) > 1.0:
        return 1.0 if hs["W-"][0] < c[0] else -1.0
    return 1.0


def _ring_point(sp, k):
    """Core (k = 1) or falloff handle (k = soft) of a spot. 0.44.4.7
    (Leonard: "that does not fit together"): for a linear lamp in the
    direction of its falloff -- previously always towards +x, even when the gradient
    fell off towards the other side."""
    d = float(sp["size"]) * float(k)
    if float(sp.get("shape", 0.0) or 0.0) >= 0.5:
        a = math.radians(float(sp.get("dir", 0.0)))
        return sp["x"] + d * math.cos(a), sp["y"] + d * math.sin(a)
    return sp["x"] + d, sp["y"]


def _tilt_point(sp):
    a = math.radians(sp["dir"])
    if float(sp.get("shape", 0.0) or 0.0) >= 0.5:      # 0.44.2: behind the 10 % line
        d = sp["size"] * sp["soft"] + 0.18
        return sp["x"] + d * math.cos(a), sp["y"] + d * math.sin(a)
    from qkCore import lobe as LB                      # 0.44.4.17: diamond on the far edge
    d = LB.tilt_handle_dist(sp["size"], max(0.0, min(TILT_MAX, sp["tilt"])))
    return sp["x"] + d * math.cos(a), sp["y"] + d * math.sin(a)


def _role(role):
    role = str(role)
    letter = role[:1].upper()
    try:
        idx = int(role[1:]) if len(role) > 1 else 0
    except ValueError:
        idx = 0
    return letter, idx


def spot_values_for(sp, letter, x, y):
    """New values of a spot when handle `letter` is on card point (x, y)."""
    if letter == "H":
        return {"x": max(-1.5, min(1.5, x)), "y": max(-1.5, min(1.5, y))}
    r = math.hypot(x - sp["x"], y - sp["y"])
    if letter in ("K", "F") and float(sp.get("shape", 0.0) or 0.0) >= 0.5:
        # 0.44.4.7: linear lamp -- distance across the start line (in falloff direction)
        a = math.radians(float(sp.get("dir", 0.0)))
        r = max(0.0, (x - sp["x"]) * math.cos(a) + (y - sp["y"]) * math.sin(a))
    if letter == "K":
        return {"size": max(0.05, min(3.0, r))}
    if letter == "F":
        return {"soft": max(1.1, min(4.0, r / max(sp["size"], 1e-3)))}
    if letter == "D":
        # 0.44.4.8 (Leonard: "How do I make a directional spot now?"): tilt the round
        # lamp -- arrow from the centre to (x, y), the longer, the steeper
        from qkCore import ramp as RP
        return RP.tilt_from_point(sp, x, y)
    if letter == "A":
        # 0.44.4.8: arrow tip of a linear lamp -- direction and 50 % distance
        # from the foot of the arrow (lamp_base); the lamp then sits there
        bx, by = lamp_base(sp)
        d = math.hypot(x - bx, y - by)
        if d < 1e-4:
            return {}
        return {"x": bx, "y": by, "size": max(0.05, min(3.0, d)),
                "dir": math.degrees(math.atan2(y - by, x - bx))}
    if letter == "T":
        from qkCore import lobe as LB                  # 0.44.4.17: uniform (far edge)
        tilt = LB.tilt_from_handle_dist(sp["size"], r)
        return {"tilt": tilt, "dir": math.degrees(math.atan2(y - sp["y"], x - sp["x"]))}
    return {}


_KEYMAP = {"x": "spot_x", "y": "spot_y", "size": "spot_size", "soft": "spot_soft",
           "tilt": "spot_tilt", "dir": "spot_tilt_dir"}


def params_with(params, idx, vals):
    """params with changed spot values (for the preview)."""
    p = dict(params)
    if idx == 0:
        for k, v in vals.items():
            if k in _KEYMAP:
                p[_KEYMAP[k]] = v
    else:
        spots = [dict(sp) for sp in (p.get("spots") or [])]
        if 0 <= idx - 1 < len(spots):
            spots[idx - 1].update(vals)
        p["spots"] = spots
    return p


def _gb_px(cr):
    W, H = cr[6], cr[7]
    sx, sy = (_GB.x1 - _GB.x0) / _GB.gw, (_GB.y1 - _GB.y0) / _GB.gh
    return (lambda c, r: (_GB.x0 + (c + 0.5) * sx - 0.5, _GB.y0 + (r + 0.5) * sy - 0.5))


def _light_dict(scene, rig, eye):
    import studio_bakescene as BS
    return BS.light_params(rig, 1.0, scene, eye)


def _card_for(scene, rig, eye, over=None):
    eff = SC.effective_values(scene, rig, eye)
    if over:
        eff = dict(eff, **over)
    D, X, Y = MK.frame(eff["az"], eff["el"], eff.get("rotation", 0.0))
    dist = SC._f(rig, "slDistance", 1.0)
    piv = eff.get("pivot") or SC._world_pos(rig)
    hh = dist * math.tan(math.radians(min(eff["size"], 179.0)) * 0.5)
    hw = hh * float(eff.get("stretch", 1.0))
    return eff, {"centre": vec.add(piv, vec.scale(D, dist)), "D": D, "X": X, "Y": Y,
                 "hw": hw, "hh": hh, "round": SC.rig_type(rig) == "octa"}


def card_map(scene, rig, P, N, eye, eff_over=None, par_over=None, occ=None):
    """(x, y, inside, value, params) for gloss lights, otherwise None.
    eff_over/par_over: override values for a preview (0.32.3)."""
    from qkCore import effect as FX
    if SC.is_area_rig(rig):
        if SC.target_on(rig) and SC.rig_type(rig) == "spot":
            return None                             # spot: its own light patch
        # 0.44.3.4: other lights in Target mode reflect as in Orbit (before
        # they had no effect, no ring, no handles in the render image)
        eff, card = _card_for(scene, rig, eye, eff_over)
        params = SC.spot_params_of(scene, rig, eff)
        if par_over:
            params = dict(params, **par_over)
        x, y, ins, v = FX.card_map_area(P, N, eye, card, params)
        if occ is not None:
            x, y, ins, v = _occlude(occ, P, N, eye, x, y, ins, v, _t_area(P, N, eye, card))
        return x, y, ins, v, params
    if SC.find_by_role(scene, "canvas") is None:
        return None
    light = _light_dict(scene, rig, eye)
    if eff_over:
        for k, lk in (("az", "azimuth"), ("el", "elevation"), ("size", "size")):
            if k in eff_over:
                light[lk] = eff_over[k]
    if par_over:
        light.update(par_over)
    C, R = SC.canvas_frame(scene)
    x, y, ins, v = FX.card_map_kugel(P, N, eye, C, R, light)
    if occ is not None:
        x, y, ins, v = _occlude(occ, P, N, eye, x, y, ins, v, _t_sphere(P, N, eye, C, R))
    return x, y, ins, v, light


def _chaikin(ln, it=3):
    """Smoothing (Chaikin), closed lines stay closed."""
    closed = len(ln) > 3 and abs(ln[0][0] - ln[-1][0]) < 1e-6 and abs(ln[0][1] - ln[-1][1]) < 1e-6
    pts = list(ln[:-1]) if closed else list(ln)
    for _ in range(it):
        if len(pts) < 3:
            break
        new = [] if closed else [pts[0]]
        n = len(pts)
        rng = range(n) if closed else range(n - 1)
        for i in rng:
            a, b = pts[i], pts[(i + 1) % n]
            new.append((0.75 * a[0] + 0.25 * b[0], 0.75 * a[1] + 0.25 * b[1]))
            new.append((0.25 * a[0] + 0.75 * b[0], 0.25 * a[1] + 0.75 * b[1]))
        if not closed:
            new.append(pts[-1])
        pts = new
    if closed and pts:
        pts.append(pts[0])
    return pts


def smooth_steps(cells_across):
    """0.50.0 (Review 0.49, A3): smoothing steps by the fineness of the grid.
    Each step doubles the point count; three steps on the image buffer (~200
    cells across) gave 0.75 px point spacing in the view and cost 2.5x
    when drawing (measured 44 vs 17 ms). Target: 1-2 px."""
    if cells_across < 130:
        return 3
    if cells_across < 320:
        return 2
    if cells_across < 800:
        return 1
    return 0


# 0.51.2 (Leonard, car: "edges much more subtle ... super heavily smoothed
# ... small areas ignored ... only one large connected area"):
# outline of a light from a blurred field, only the large pieces,
# then Taubin smoothing. Core/falloff and handles stay as they are.
OUTLINE_BLUR = 1.6          # cells (grid ~200 across: ~1.5 % of the image width)
OUTLINE_KEEP = 0.35         # pieces below 35 % of the area of the largest are dropped
OUTLINE_MIN_CELLS = 6.0     # ... and everything below ~6 cells of area
OUTLINE_PASSES = 14         # Taubin passes on the grid


HANDLE_GAP_PX = 14.0        # 0.51.2: handles closer than this overlap -> the later one is dropped


HANDLE_NEAR = 0.04          # card distance^2: cells this close to the card point are candidates
HANDLE_EDGE_PX = 12.0       # 0.51.6: a cell this far outside the outline still counts
HANDLE_SNAP_PX = 16.0       # ... and this close to the outline the handle snaps onto it
HANDLE_BLOB_PAD = 0.3       # without outline: cells up to this far beyond the card count to the piece
HANDLE_BLOB_MIN = 6         # ... and the piece needs this many cells
_BLOB = {}


def _side_handle(x, y, ok, f, tx, ty, border):
    """0.51.6 (Leonard: "maybe it is also the handles themselves. They
    sometimes jump around wildly too and are then no longer clearly
    usable"): handle for the card point (tx, ty). Live (car scene, ratio
    9 : 1) V lay at card y = -0.5: the ray from the centre through the
    card point first crossed the curved outline on the other side.
    Now: the cell that comes closest to the card point, among those in the
    calm main outline (or just next to it); only then a short step
    onto the line. No handle where the edge is not visible in the main outline
    (better none than one that drags something else)."""
    import numpy as np
    from qkCore import contour as CT
    d2 = np.where(ok & (np.abs(x) < 5), (x - tx) ** 2 + (y - ty) ** 2, np.inf)
    jj, ii = np.nonzero(d2 < HANDLE_NEAR)
    if not len(jj):
        return None
    order = np.argsort(d2[jj, ii])[:400]
    jj, ii = jj[order], ii[order]
    if border:
        P = np.asarray([f(int(i_), int(j_)) for j_, i_ in zip(jj, ii)], dtype=np.float64)
        keep = CT.inside(border, P)
        if not keep.all():
            keep |= CT.dist_to(border, P) <= HANDLE_EDGE_PX
    else:
        # no calm outline (live: reflection in 25 slivers across gap and
        # edges): only the largest connected piece near the card
        c_ = _BLOB
        if c_.get("x") is not x or c_.get("y") is not y or c_.get("ok") is not ok:   # once per outline
            near = ok & (np.abs(x) <= 1.0 + HANDLE_BLOB_PAD) & (np.abs(y) <= 1.0 + HANDLE_BLOB_PAD)
            c_.update(x=x, y=y, ok=ok, blob=CT.largest_blob(near))
        blob = c_["blob"]
        if int(blob.sum()) < HANDLE_BLOB_MIN:
            return None
        keep = blob[jj, ii]
    if not keep.any():
        return None
    jj, ii = jj[keep], ii[keep]
    q = tuple(f(*refine_cell(x, y, ok, int(jj[0]), int(ii[0]), tx, ty)))   # 0.50.0: inside the cell
    if border:
        s_, d_ = CT.nearest_on(border, q)
        if s_ is not None and d_ is not None and d_ <= HANDLE_SNAP_PX:
            q = tuple(s_)
    return q


def _spread_handles(handles):
    """0.51.2: side and corner handles that overlap on the outline after
    snapping cannot be grabbed -- drop the later one
    (order: centre/lamps, W, W-, V, V-, Z)."""
    keep = []
    for h in list(handles):
        role = h[2] if len(h) > 2 else None
        if role in ("W", "W-", "V", "V-", "Z") and any(
                math.hypot(h[0] - k[0], h[1] - k[1]) < HANDLE_GAP_PX for k in keep):
            handles.remove(h)
            continue
        keep.append(h)


def _lines(cr, field, level, valid=None, fmap=None, calm=False, anchor=None):
    from qkCore import contour as CT
    f = fmap or _gb_px(cr)
    try:
        cell = abs(f(1, 0)[0] - f(0, 0)[0])
        it = smooth_steps(float(cr[6]) / cell) if cell > 1e-9 else 3
    except Exception:
        it = 3
    lines = [ln for ln in CT.iso_lines(field, level, valid) if len(ln) > 2]
    if calm and lines:
        lines = CT.keep_main_at(lines, OUTLINE_KEEP, OUTLINE_MIN_CELLS, anchor)   # 0.51.4: centre stays
        lines = [CT.smooth_line(ln, OUTLINE_PASSES) for ln in lines]
    return [_chaikin([f(c, r) for c, r in ln], it) for ln in lines]


REFINE_MAX = 1.0           # at most this many cells away from the nearest grid point
REFINE_RES = 2.5           # plane residual at most this many cell steps (measured on the Quira
                           # geometry: 0.35 left 51 % of the steps standing, 2.5 still 18 %)


def refine_cell(x, y, ok, j, i, tx, ty):
    """0.50.0 (Review 0.49, A2): position of the card point (tx, ty) WITHIN the
    grid around the nearest cell (j, i) -- (column, row) as decimals.

    Previously every handle sat on the centre of the nearest cell: while dragging
    it stood still in 83 % of the steps and then jumped by one cell (measured,
    bench_handles.py). Here: plane through the 3 x 3 neighbours (least squares),
    solved for (tx, ty). Falls back to the cell centre if too few
    neighbours are valid or the surface kinks there (plane residual over
    REFINE_RES cell steps); the solution is limited to REFINE_MAX cells."""
    import numpy as np
    H, W = x.shape
    j0, j1, i0, i1 = max(j - 1, 0), min(j + 2, H), max(i - 1, 0), min(i + 2, W)
    xs, ys = x[j0:j1, i0:i1], y[j0:j1, i0:i1]
    m = ok[j0:j1, i0:i1] & np.isfinite(xs) & np.isfinite(ys) & (np.abs(xs) < 5) & (np.abs(ys) < 5)
    n = int(m.sum())
    if n < 4:
        return float(i), float(j)
    jj, ii = np.mgrid[j0:j1, i0:i1]
    A = np.column_stack([(ii[m] - i).astype(np.float64), (jj[m] - j).astype(np.float64), np.ones(n)])
    try:
        cx = np.linalg.lstsq(A, xs[m], rcond=None)[0]
        cy = np.linalg.lstsq(A, ys[m], rcond=None)[0]
        M = np.array([[cx[0], cx[1]], [cy[0], cy[1]]])
        step = max(float(np.hypot(cx[0], cy[0])), float(np.hypot(cx[1], cy[1])))
        if step < 1e-12 or abs(float(np.linalg.det(M))) < 1e-6 * step * step:
            return float(i), float(j)
        res = max(float(np.abs(A @ cx - xs[m]).max()), float(np.abs(A @ cy - ys[m]).max()))
        if res > REFINE_RES * step:                       # kink/edge: no plane
            return float(i), float(j)
        d = np.linalg.solve(M, np.array([tx - cx[2], ty - cy[2]]))
    except Exception:
        return float(i), float(j)
    if not np.all(np.isfinite(d)):
        return float(i), float(j)
    d = np.clip(d, -REFINE_MAX, REFINE_MAX)               # never further than one cell
    return float(i + d[0]), float(j + d[1])


# ---------------------------------------------------------------- reference surface (0.38)
# For the reflection what counts is the surface a light aims at (at the pin),
# not every bevel. The surface is extracted from the Octane geometry
# and replaced by an ideal plane (qkCore.refsurf): display, handles and
# dragging then compute on the plane -- continuous, smooth, exact.
REF_FINE = 3            # finer grid than the image buffer (lines on the plane)
_REF = {}


def _rig_seed(scene, rig, cr):
    """Kit pixel where the light 'sits' (pin, otherwise pivot), or None."""
    try:
        s_, p, _n, e0 = SC.pin_data(rig)
        P = tuple(p) if s_ > 0.0 else None
        if P is None:
            eff = SC.effective_values(scene, rig, cr[0])
            P = eff.get("pivot") or SC._world_pos(rig)
        return project(scene, P, cr)
    except Exception:
        return None


def ref_surface(scene, rig, cr=None):
    """Reference surface of the light (dict like qkCore.refsurf.surface) or None.
    Only with geometry from Octane (large models); cached per buffer/pin."""
    from qkCore import refsurf as RS
    if getattr(_GB, "exr", None) is None:
        try:
            _small_exr(scene)                                # 0.40.9: small models too
        except Exception as e:
            SC.log("Reference surface (small model): %s" % e)
    ex = getattr(_GB, "exr", None)
    if ex is None or not SC.is_area_rig(rig) and SC.find_by_role(scene, "canvas") is None:
        return None
    cr = cr or camera_rays(scene)
    q = _rig_seed(scene, rig, cr)
    if q is None:
        return None
    He, We = ex["ok"].shape
    W, H = cr[6], cr[7]
    seed = ((q[0] + 0.5) * We / W - 0.5, (q[1] + 0.5) * He / H - 0.5)
    key = (rig.id, _GB.key, getattr(_GB, "ver", 0), int(round(seed[0])), int(round(seed[1])))
    if key in _REF:
        return _REF[key]
    if len(_REF) > 32:
        _REF.clear()
    try:
        import numpy as np
        srf = RS.surface(ex["P"].astype(np.float64), ex["N"].astype(np.float64), ex["ok"], seed, cr[0])
    except Exception as e:
        SC.log("Reference surface: %s" % e)
        srf = None
    _REF[key] = srf
    return srf


def _ideal_grid(cr, srf):
    """Fine grid over the image buffer area on the ideal plane:
    (P, N, valid, face, fmap). face = grid point lies on the real surface."""
    import numpy as np
    from qkCore import refsurf as RS
    k = (_GB.key, getattr(_GB, "ver", 0), srf["seed"], srf["pixels"])
    hit = srf.get("_grid")
    if hit is not None and hit[0] == k:
        return hit[1]
    gw, gh = _GB.gw * REF_FINE, _GB.gh * REF_FINE
    sx, sy = (_GB.x1 - _GB.x0) / gw, (_GB.y1 - _GB.y0) / gh
    ci, cj = np.meshgrid(np.arange(gw), np.arange(gh))
    qx = _GB.x0 + (ci.ravel() + 0.5) * sx
    qy = _GB.y0 + (cj.ravel() + 0.5) * sy
    D = CL.dirs(cr, *CL.cont_to_tan(cr, qx, qy))
    P, valid = RS.plane_hits(cr[0], D, srf["c"], srf["n"])
    He, We = srf["mask"].shape
    W, H = cr[6], cr[7]
    face = RS.in_mask(srf["mask"], qx * We / W - 0.5, qy * He / H - 0.5) & valid
    N = np.repeat(np.asarray(srf["n"], dtype=np.float64)[None], len(P), 0)
    fmap = (lambda c, r: (_GB.x0 + (c + 0.5) * sx - 0.5, _GB.y0 + (r + 0.5) * sy - 0.5))
    out = (P.reshape(gh, gw, 3), N.reshape(gh, gw, 3), valid.reshape(gh, gw), face.reshape(gh, gw), fmap)
    srf["_grid"] = (k, out)
    return out


def _ref_point(scene, srf, px, py, cr=None):
    """(P, N, V, eye) of the kit pixel on the reference plane, or None."""
    import numpy as np
    from qkCore import refsurf as RS
    cr = cr or camera_rays(scene)
    D = CL.dirs(cr, *CL.pix_to_tan(cr, px, py))
    P, valid = RS.plane_hits(cr[0], D, srf["c"], srf["n"])
    if not valid[0]:
        return None
    eye = cr[0]
    Pp = tuple(float(v) for v in P[0])
    return (Pp, tuple(float(v) for v in srf["n"]), tuple(float(v) for v in D[0]), eye)


def _split_face(out, face, fmap_inv):
    """Split lines: strong on the surface, faint next to it ('faint')."""
    from qkCore import refsurf as RS
    He, We = face.shape

    def on(x, y):
        c, r = fmap_inv(x, y)
        ci, ri = int(round(c)), int(round(r))
        return 0 <= ci < We and 0 <= ri < He and bool(face[ri, ci])
    faint = []
    for key in ("border", "core", "tail"):
        inner, outer = RS.split_by(out.get(key, []), on)
        out[key] = inner
        faint += outer
    out["faint"] = faint


def _rightmost(lines):
    best = None
    for ln in lines:
        for q in ln:
            if best is None or q[0] > best[0]:
                best = q
    return best


def fx_data(scene, rig, cr, full=True):
    """Effect lines and handles of a light in kit pixels (or None)."""
    import numpy as np
    if _GB.key is None or not _GB.ok.any():
        return None
    eye = cr[0]
    it = intent_of(rig) or {}
    key = (rig.id, _GB.key, getattr(_GB, "ver", 0), full,
           repr(SC.effective_values(scene, rig, eye)), repr(SC.spot_params_of(scene, rig)),
           SC._f(rig, "slSize", 0.0), SC._f(rig, "slHardness", 0.0), SC._f(rig, "slFeather", 0.0))
    if key in _FX:
        return _FX[key]
    P, N, ok = _gb_filled()
    out = {"border": [], "core": [], "tail": [], "handles": [], "kind": "glanz"}
    if it.get("b") in FX_PURPOSE and SC.is_area_rig(rig):
        from qkCore import effect as FX
        eff, card = _card_for(scene, rig, eye)
        v = FX.illum_area(P, N, card["centre"], card["D"], area=4.0 * card["hw"] * card["hh"])
        v = np.where(ok, v, 0.0)
        m = float(v.max())
        if m > 0:
            v = v / m
            out["kind"] = "licht"
            out["core"] = _lines(cr, v, 0.5, ok)
            out["tail"] = _lines(cr, v, 0.1, ok) if full else []
    else:
        srf = fx_surface(scene, rig, cr)                  # 0.44.4.6: otherwise on the reflection on the object
        if srf is not None:                               # 0.38: on the ideal plane
            Pi, Ni, vi, face, fmap = _ideal_grid(cr, srf)
            cm = card_map(scene, rig, Pi.reshape(-1, 3), Ni.reshape(-1, 3), eye)
            if cm is None:
                return None
            cm = tuple(a.reshape(vi.shape) for a in cm[:4]) + (cm[4],)
            _fx_glanz(cr, rig, cm, vi, full, out, fmap, face)
        else:
            cm = card_map(scene, rig, P, N, eye, occ=_gb_occ())
            if cm is None:
                return None
            _fx_glanz(cr, rig, cm, _focus_ok(ok, focus_mesh(scene, rig, eye)), full, out)
    if len(_FX) > 96:
        _FX.clear()
    _FX[key] = out
    return out


def fx_surface(scene, rig, cr=None):
    """0.44.4.6: plane on which the effect, preview and handles of a light
    lie -- the reference surface if _ideal_plane_ok, otherwise None (then on
    the reflection on the object). Drawing (fx_data), preview (fx_preview) and
    dragging (fx_point) must use the same one: live, no handle could be
    dragged any more when only fx_data switched to the object (Leonard: "they cannot
    be dragged")."""
    cr = cr or camera_rays(scene)
    srf = ref_surface(scene, rig, cr)
    if srf is None or not _ideal_plane_ok(scene, rig, cr):
        return None
    return srf


def _ideal_plane_ok(scene, rig, cr):
    """0.44.4.6 (Leonard: "At first we had the controls in the reflection,
    on the object. Is that gone now?"): effect and handles on the imagined
    plane of the reference surface only if the reflection of the light there
    lies at least half on the flat surface (as in the scrim tool,
    SCRIM_VIRTUAL_MIN, 0.44.3.9). Live: the faceted test bottle gave an
    exactly flat facet (rms 1e-9); a long gradient softbox reflected
    on its plane far next to the bottle -- ring and handles lay in empty space.
    Lights with their own scrim plane stay on it."""
    if SC.has_scrim_plane(rig):
        return True
    try:
        cov = scrim_coverage(scene, rig, cr)
    except Exception as e:
        SC.log("Effect (coverage): %s" % e)
        return True
    # None: the light does not reflect on the plane as a rectangle (too large,
    # grazing) -- then all the more show it on the object
    return cov is not None and cov >= SCRIM_VIRTUAL_MIN


def mesh_at(P):
    """Object index (as in the image buffer) of the product triangle nearest P, or -1."""
    import numpy as np
    tris, tm = _MESH.get("tris"), _MESH.get("tm")
    if tris is None or tm is None or len(tm) != len(tris):
        return -1
    c = _MESH.get("cen")
    if c is None or len(c) != len(tris):
        c = _MESH["cen"] = tris.mean(axis=1)
    d = np.sum((c - np.asarray(P, dtype=np.float64)[None]) ** 2, axis=1)
    return int(tm[int(np.argmin(d))])


def focus_mesh(scene, rig, eye=None):
    """0.35.10: object on which the light 'sits' (pin point, otherwise pivot of the
    area) -- its reflection is of interest, floor/neighbours are not."""
    try:
        s, p, _n, e0 = SC.pin_data(rig)
        if s > 0.0 and e0 is not None:
            return mesh_at(p)
        if SC.is_area_rig(rig):
            eff = SC.effective_values(scene, rig, eye)
            return mesh_at(eff.get("pivot") or SC._world_pos(rig))
    except Exception:
        pass
    return -1


def _focus_ok(ok, f):
    """Limit ok to one object (f < 0: everything)."""
    mid = getattr(_GB, "mid", None)
    if f is None or f < 0 or mid is None or mid.shape != ok.shape or not (ok & (mid == f)).any():
        return ok
    return ok & (mid == f)


# 0.50.1: what a preview computes while dragging (fx_preview(..., lean=, lamps=)).
# Selected gloss lights show neither core nor falloff line since 0.44.4.8
# (studio_octpaint _Overlay._fx: "simple"), the lamp symbols only in lamp
# mode. Live (grid 211 x 230) both together cost a good half of every
# preview.
_LEAN = {"on": False, "lamps": True, "glow": False}

GLOW = True                # 0.52.0: preview as filled reflection (Leonard: "Go ahead" -- light instead of lines)
GLOW_BLUR = 1              # grid cells of blur


def glow_of(x, y, ins, v, f):
    """0.52.0: the reflection of a light as an image for the preview -- alpha
    0..255 per grid cell (value of the light at that spot, relative to the brightest),
    plus the position in the image (kit pixels): corner o, step ux per column, uy per row.
    None if nothing reflects."""
    import numpy as np
    m = np.asarray(ins, dtype=bool)
    if not m.any():
        return None
    vv = np.where(m, np.asarray(v, dtype=np.float64), 0.0)
    vm = float(vv.max())
    a = vv / vm if vm > 1e-12 else m.astype(np.float64)
    for _ in range(int(GLOW_BLUR)):
        b = a.copy()
        b[1:, :] += a[:-1, :]
        b[:-1, :] += a[1:, :]
        b[:, 1:] += a[:, :-1]
        b[:, :-1] += a[:, 1:]
        a = b / 5.0
    img = np.clip(a * 255.0 + 0.5, 0, 255).astype(np.uint8)
    o = f(-0.5, -0.5)
    p1, p2 = f(0.5, -0.5), f(-0.5, 0.5)
    H, W = img.shape
    return {"w": int(W), "h": int(H), "a": img.tobytes(), "o": (float(o[0]), float(o[1])),
            "ux": (float(p1[0] - o[0]), float(p1[1] - o[1])), "uy": (float(p2[0] - o[0]), float(p2[1] - o[1]))}


def _fx_glanz(cr, rig, cm, ok, full, out, fmap=None, face=None):
    """fmap: grid -> kit pixels (reference surface: fine grid), face: mask
    of the real surface (lines next to it faint, 0.38)."""
    import numpy as np
    if face is not None:
        # closed outlines (edge of the grid is "outside") for grabbing
        fmap0 = fmap
        fmap = (lambda c, r: fmap0(c - 1, r - 1))
        x, y, ins, v, params = cm
        cm = tuple(np.pad(a, 1, constant_values=(9.0 if a is x or a is y else 0)) for a in (x, y, ins, v)) + (params,)
        ok = np.pad(ok, 1, constant_values=True)
        face = np.pad(face, 1, constant_values=False)
    if True:
        x, y, ins, v, params = cm
        ins = ins & ok
        if not ins.any():
            out["off"] = True
        if GLOW and _LEAN.get("glow"):
            try:
                out["glow"] = glow_of(x, y, ins, v, fmap or _gb_px(cr))       # 0.52.0
            except Exception as e:
                SC.log("Glow: %s" % e)
        # 0.32.2: edge from a continuous field (distance to the edge) instead of
        # the yes/no mask -> smooth line between the grid points
        if SC.is_area_rig(rig) and SC.rig_type(rig) != "octa":
            edge = 1.0 - np.maximum(np.abs(x), np.abs(y))
        else:
            edge = 1.0 - np.hypot(x, y)
        edge = np.where(ok & (np.abs(x) < 5) & (np.abs(y) < 5), edge, -1.0)
        from qkCore import contour as CT
        edge = CT.blur_valid(edge, ok, OUTLINE_BLUR)               # 0.51.2: calm outline
        anchor = None
        if ins.any():                                             # 0.51.4: grid point of the card centre
            d2c = np.where(ins, x * x + y * y, np.inf)
            jc, ic = np.unravel_index(int(np.argmin(d2c)), d2c.shape)
            anchor = (float(ic), float(jc))
        out["border"] = _lines(cr, edge, 0.0, ok, fmap, calm=True, anchor=anchor)
        if face is not None:
            out["area"] = [ln for ln in out["border"] if len(ln) > 2]
        has_grad = float(params.get("spot_mix", 0.0)) > 0.0 or not SC.is_area_rig(rig)
        if full and has_grad and ins.any() and not _LEAN["on"]:
            vm = float(v[ins].max())
            vr = np.where(ok, v / max(vm, 1e-9), 0.0)
            out["core"] = _lines(cr, vr, 0.5, ok, fmap)
            out["tail"] = _lines(cr, vr, 0.1, ok, fmap)
        if face is not None:
            # handles preferably on the real surface
            ok = ok & face if (ok & face & ins).any() else ok
        if full and ins.any():
            # 0.51.14 (Leonard: "sometimes these weird graphics appear" -- line and arrows
            # of a gradient lamp across the door to the mirror): lamps and their handles only
            # on the main reflection; secondary reflections (mirror, trims) reflect the same
            # card points and pulled the symbols there
            ok = ok & main_region(ins & ok)
        if full and ok.any():
            f = fmap or _gb_px(cr)

            def at(tx, ty, tol=0.04):
                d2 = np.where(ok & (np.abs(x) < 5), (x - tx) ** 2 + (y - ty) ** 2, np.inf)
                jj_, ii_ = np.unravel_index(int(np.argmin(d2)), d2.shape)
                if np.isfinite(d2[jj_, ii_]) and d2[jj_, ii_] < tol:
                    return f(*refine_cell(x, y, ok, int(jj_), int(ii_), tx, ty))    # 0.50.0
                return None
            spot_mode = float(params.get("spot_mix", 0.0)) > 0.0 or SC.is_area_rig(rig)
            if spot_mode:
                # 0.34: each spot with its own handles (as in the scrim editor)
                for i_, sp in enumerate(spots_list(params)):
                    col = tuple(min(1.0, c) for c in sp["col"])
                    for letter, (tx, ty) in (("H", (sp["x"], sp["y"])),
                                             ("K", _ring_point(sp, 1.0)),
                                             ("F", _ring_point(sp, sp["soft"])),
                                             ("T", _tilt_point(sp))):
                        q = at(tx, ty, 0.25 if letter == "H" else 0.03)
                        if q is not None:
                            out["handles"].append(tuple(q) + ("%s%d" % (letter, i_), col))
            else:
                q = at(0.0, 0.0, 0.25)
                if q is not None:
                    out["handles"].append(tuple(q) + ("H",))
            if spot_mode and SC.is_area_rig(rig):
                try:
                    a_ = affine_points(x, y, ok, f)                   # 0.44.4.20
                    out["aff"] = a_.tolist() if a_ is not None else None
                except Exception as e:
                    SC.log("Lamp handles (fit): %s" % e)
                    out["aff"] = None
                out["lamps"] = (lamp_symbols(cr, params, x, y, ok, fmap, at, out["aff"])   # 0.44.4.8
                                if (_LEAN["lamps"] or not _LEAN["on"]) else [])
                _snap_lamp_handles(out["handles"], out["lamps"])                    # 0.51.2
            if has_grad and not spot_mode:
                k = _rightmost(out["core"])
                if k:
                    out["handles"].append(tuple(k) + ("K",))
                t = _rightmost(out["tail"])
                if t:
                    out["handles"].append(tuple(t) + ("F",))
            # 0.32.4: width (side edge) and height (top edge) of the reflection;
            # 0.33: corner = size of the whole box
            # 0.44.2 (Leonard): one handle per side (W/W- left-right, V/V- top-bottom)
            c0 = at(0.0, 0.0, 0.5)
            if c0 is not None:
                out["centre"] = tuple(c0)
            corner = 1.0 if SC.is_area_rig(rig) and SC.rig_type(rig) != "octa" else 0.7071
            sides = (("W", 1.0, 0.0), ("V", 0.0, 1.0), ("Z", corner, corner))
            if SC.is_area_rig(rig):
                sides = (("W", 1.0, 0.0), ("W-", -1.0, 0.0), ("V", 0.0, 1.0), ("V-", 0.0, -1.0),
                         ("Z", corner, corner))
            for role, tx, ty in sides:
                q = _side_handle(x, y, ok, f, tx, ty, out["border"])
                if q is not None:
                    out["handles"].append(tuple(q) + (role,))
            _spread_handles(out["handles"])
    if face is not None:
        from qkCore import refsurf as RS
        sx_, sy_ = f(1, 1)[0] - f(0, 0)[0], f(1, 1)[1] - f(0, 0)[1]
        x0_, y0_ = f(0, 0)
        inv = (lambda px_, py_: ((px_ - x0_) / sx_, (py_ - y0_) / sy_))
        Hf, Wf = face.shape

        def off_pad(px_, py_):
            c_, r_ = inv(px_, py_)
            return 1.05 < c_ < Wf - 2.05 and 1.05 < r_ < Hf - 2.05
        # the closure at the grid edge is only for grabbing, not for drawing
        for key_ in ("border", "core", "tail"):
            out[key_] = RS.split_by(out.get(key_, []), off_pad)[0]
        _split_face(out, face, inv)
        out["ref"] = True
    return out


def _gb_at(cr, px, py):
    """(P, N) of the image buffer at the kit pixel (nearest cell) or None."""
    if _GB.key is None:
        return None
    W, H = cr[6], cr[7]
    u = (px + 0.5 - _GB.x0) / (_GB.x1 - _GB.x0)
    v = (py + 0.5 - _GB.y0) / (_GB.y1 - _GB.y0)
    if not (0.0 <= u < 1.0 and 0.0 <= v < 1.0):
        return None
    i = int(min(max(u * _GB.gw, 0), _GB.gw - 1))
    j = int(min(max(v * _GB.gh, 0), _GB.gh - 1))
    if not _GB.ok[j, i]:
        return None
    return tuple(_GB.P[j, i]), tuple(_GB.N[j, i])


def card_at_px(scene, rig, px, py):
    """0.51.10: card coordinates (x, y) of the reflection at the kit pixel, or None."""
    import numpy as np
    try:
        cr = camera_rays(scene)
        g = _gb_at(cr, px, py)
        if g is None:
            return None
        cm = card_map(scene, rig, np.asarray([g[0]]), np.asarray([g[1]]), cr[0])
        if cm is None:
            return None
        x, y = float(cm[0][0]), float(cm[1][0])
        return (x, y) if math.isfinite(x) and math.isfinite(y) else None
    except Exception as e:
        SC.log("Card at pixel: %s" % e)
        return None


EDGE_MOUSE = True          # 0.51.12: line grabbed -> the edge goes exactly to the reflection under the mouse


def edge_mouse(scene, rig, what, px, py):
    """0.51.12 (Leonard: "Moving the reflection works great, but
    enlarging to one side is completely unpredictable" -- chosen: "on the
    principle of moving"): card point (x, y) for the dragged edge W/V (with *
    around the centre). As when moving: the reflected ray under the mouse hits
    the sphere (radius slDistance) around the pivot; the direction to it is
    projected from the pivot onto the light as at the start of the drag (one_sided_edge
    keeps the edges in their direction from the pivot). The edge then lies
    exactly under the mouse, the opposite edge stays. None where nothing reflects."""
    base, sym = str(what).rstrip("*"), str(what).endswith("*")
    if base not in ("W", "W-", "V", "V-") or not SC.is_area_rig(rig):
        return None
    cr = camera_rays(scene)
    eye = cr[0]
    try:
        srf = fx_surface(scene, rig, cr)
    except Exception:
        srf = None
    h = _ref_point(scene, srf, px, py, cr) if srf is not None else _hit_any(scene, px, py)
    if h is None:
        return None
    P, N = h[0], h[1]
    eff, card = _card_for(scene, rig, eye)
    dist = SC._f(rig, "slDistance", 1.0)
    piv = eff.get("pivot") or SC._world_pos(rig)
    from qkCore import handlewarp as HW
    return HW.edge_xy(P, N, eye, piv, dist, card, base, sym)


def size_stretch(scene, rig, what, px, py, start=None, line=False):
    """0.51.6 (Leonard: the resizing is "very wobbly and then suddenly jumps
    far away or cannot be dragged in an obvious direction"):
    card point of the dragged edge like the preview -- the light grows by
    the factor by which the handle was dragged away from the opposite side in the image
    (start = grab pixel; the handle moves by the mouse path). None without handles
    (then the old calculation)."""
    from qkCore import handlewarp as HW
    base = str(what).rstrip("*")
    if base not in SIZE_START:
        return None
    try:
        fd = fx_data(scene, rig, camera_rays(scene))
    except Exception as e:
        SC.log("Size handle: %s" % e)
        return None
    if not fd:
        return None
    m = (float(px), float(py))
    # 0.51.9: from the grab point (handle or any spot on the line) -- like the preview
    grab = (float(start[0]), float(start[1])) if start is not None else None
    if line and grab is not None:                        # 0.51.10: on the line without side handles
        fl = HW.line_fx(fd, base, grab)
        if fl is not None:
            fd = fl
    if grab is None and HW.handle_of(fd, base) is None:
        return None
    return HW.card_target(fd, what, m, SIZE_START[base], grab)


def mesh_under(px, py):
    """0.45.3: ident of the product object at the kit pixel (image buffer) or None
    -- for 'Only on <object>' in the light menu."""
    mid, ids = getattr(_GB, "mid", None), _MESH.get("ids")
    if _GB.key is None or mid is None or not ids:
        return None
    try:
        u = (px + 0.5 - _GB.x0) / (_GB.x1 - _GB.x0)
        v = (py + 0.5 - _GB.y0) / (_GB.y1 - _GB.y0)
    except Exception:
        return None
    if not (0.0 <= u < 1.0 and 0.0 <= v < 1.0):
        return None
    gh, gw = mid.shape[:2]
    i = int(min(max(u * gw, 0), gw - 1))
    j = int(min(max(v * gh, 0), gh - 1))
    k = int(mid[j, i])
    return ids[k] if 0 <= k < len(ids) else None


def fx_preview(scene, rig, what, px, py, lean=False, lamps=True, start=None, line=False, lock=None):
    """Gloss lines for a handle at position (px, py) -- without changing
    the scene (preview while dragging, 0.32.3).
    0.50.1: lean=True omits core and falloff line, lamps=False also the
    lamp symbols (the render image does not show either while dragging)."""
    old = dict(_LEAN)
    _LEAN.update(on=bool(lean), lamps=bool(lamps), glow=True)
    try:
        return _fx_preview(scene, rig, what, px, py, start, line, lock)
    finally:
        _LEAN.update(old)


SHAPE_KEYS = ("size", "stretch", "rotation")


def shape_preview(scene, rig, over):
    """0.52.0 shape via wheel: reflection (outline and gloss) of an area light with
    changed size/stretch/rotation (over: size, stretch, rotation), without
    changing the scene. None for other lights."""
    if not SC.is_area_rig(rig) or (SC.target_on(rig) and SC.rig_type(rig) == "spot"):
        return None
    old = dict(_LEAN)
    _LEAN.update(on=True, lamps=False, glow=True)
    try:
        cr = camera_rays(scene)
        eye = cr[0]
        srf = fx_surface(scene, rig, cr)
        eo = {k: float(over[k]) for k in SHAPE_KEYS if over.get(k) is not None}
        if srf is not None:
            Pi, Ni, vi, face, fmap = _ideal_grid(cr, srf)
            c_ = card_map(scene, rig, Pi.reshape(-1, 3), Ni.reshape(-1, 3), eye, eo or None)
            if c_ is None:
                return None
            c_ = tuple(a.reshape(vi.shape) for a in c_[:4]) + (c_[4],)
            out = {"border": [], "core": [], "tail": [], "handles": [], "kind": "glanz"}
            return _fx_glanz(cr, rig, c_, vi, True, out, fmap, face)
        P_, N_, ok_ = _gb_filled()
        c_ = card_map(scene, rig, P_, N_, eye, eo or None, None, occ=_gb_occ())
        if c_ is None:
            return None
        out = {"border": [], "core": [], "tail": [], "handles": [], "kind": "glanz"}
        return _fx_glanz(cr, rig, c_, _focus_ok(ok_, focus_mesh(scene, rig, eye)), True, out)
    finally:
        _LEAN.update(old)


def _fx_preview(scene, rig, what, px, py, start=None, line=False, lock=None):
    import numpy as np
    cr = camera_rays(scene)
    eye = cr[0]
    srf = fx_surface(scene, rig, cr)                      # 0.38; 0.44.4.6 like fx_data
    if srf is not None:
        h = _ref_point(scene, srf, px, py, cr)
        g = (h[0], h[1]) if h is not None else None
    else:
        g = _gb_at(cr, px, py)
        if lock is not None and what == "move":          # 0.53.1: Cmd = stay on the surface
            hl = surface_lock_hit(scene, lock[0], lock[1], px, py)
            if hl is not None:
                g = (hl[0], hl[1])
    base = str(what).rstrip("*")
    sized = SC.is_area_rig(rig) and base in SIZE_START             # 0.44.4.7
    lampish = _is_lamp_role(what)                                  # 0.44.4.20
    if g is None and not sized and not lampish:
        return None
    P0, N0 = g if g is not None else (None, None)

    def _grid():
        if srf is not None:
            Pi, Ni, vi, face, fmap = _ideal_grid(cr, srf)
            return Pi.reshape(-1, 3), Ni.reshape(-1, 3), vi, face, fmap
        P_, N_, ok_ = _gb_filled()
        return P_, N_, ok_, None, None

    def _cm(eo, po, occ_ok=True):
        P_, N_, ok_, face_, fmap_ = _grid()
        c_ = card_map(scene, rig, P_, N_, eye, eo, po, occ=(_gb_occ() if srf is None and occ_ok else None))
        if c_ is None:
            return None, ok_, face_, fmap_
        if srf is not None:
            c_ = tuple(a.reshape(ok_.shape) for a in c_[:4]) + (c_[4],)
        return c_, ok_, face_, fmap_
    one = card_map(scene, rig, np.asarray([P0]), np.asarray([N0]), eye) if g is not None else None
    if one is None and not sized and not lampish:
        return None
    x, y = (float(one[0][0]), float(one[1][0])) if one is not None else (None, None)
    if lampish:
        xy_ = lamp_drag(scene, rig, what, px, py, start) if start is not None else None   # 0.51.7
        if xy_ is None:
            xy_ = lamp_point(scene, rig, what, px, py, (x, y) if x is not None else None)
        if xy_ is None:
            return None
        x, y = xy_
    eff_o, par_o = {}, {}
    area = SC.is_area_rig(rig)
    if sized:
        # 0.44.4.7: the same calculation as on release (also one-sided, next to
        # the product, lamps stay in the world)
        xy = edge_mouse(scene, rig, what, px, py) if (line and EDGE_MOUSE) else None   # 0.51.12
        if xy is None and line and EDGE_MOUSE:
            return None                                    # nothing reflects: the last preview stays
        if xy is None:
            xy = size_point(scene, rig, base, px, py, (x, y) if x is not None else None)
        if xy is None:
            return None
        eo, lamps = size_override(scene, rig, what, xy[0], xy[1])
        if eo is None:
            return None
        params = SC.spot_params_of(scene, rig)
        for i_, lp in enumerate(lamps or []):
            params = params_with(params, i_, {k_: lp[k_] for k_ in ("x", "y", "size", "dir") if k_ in lp})
        cm, ok, face, fmap = _cm(eo, params)
        if cm is None:
            return None
        out = {"border": [], "core": [], "tail": [], "handles": [], "kind": "glanz"}
        if srf is not None:
            return _fx_glanz(cr, rig, cm, ok, True, out, fmap, face)
        return _fx_glanz(cr, rig, cm, _focus_ok(ok, focus_mesh(scene, rig, eye)), True, out)
    letter, idx = _role(what)
    if letter in ("H", "K", "F", "T", "A", "D") and len(str(what)) > 1:
        params = SC.spot_params_of(scene, rig)
        sp = spots_list(params)
        if not (0 <= idx < len(sp)):
            return None
        newp = params_with(params, idx, spot_values_for(sp[idx], letter, x, y))
        if float(newp.get("spot_mix", 0.0)) <= 10 * SC.FLAG_EPS_MIX:    # 0.40.1: flags placeholder
            newp["spot_mix"] = 1.0
        po = newp if area else {k: v for k, v in newp.items() if k.startswith("spot") or k == "spots"}
        cm, ok, face, fmap = _cm(None, po)
        if cm is None:
            return None
        out = {"border": [], "core": [], "tail": [], "handles": [], "kind": "glanz"}
        if srf is not None:
            return _fx_glanz(cr, rig, cm, ok, True, out, fmap, face)
        return _fx_glanz(cr, rig, cm, _focus_ok(ok, focus_mesh(scene, rig, eye)), True, out)
    if what in ("move",) or (what == "H" and not area):
        Rr = PL.reflect(vec.norm(vec.sub(P0, eye)), vec.norm(N0))
        if area:
            eff = SC.effective_values(scene, rig, eye)
            piv = eff.get("pivot") or SC._world_pos(rig)
            dist = SC._f(rig, "slDistance", 1.0)
            m = vec.sub(P0, piv)
            b = vec.dot(m, Rr)
            disc = b * b - (vec.dot(m, m) - dist * dist)
            D = vec.norm(vec.sub(vec.add(P0, vec.scale(Rr, -b + math.sqrt(disc))), piv)) if disc >= 0 else Rr
        else:
            C, R = SC.canvas_frame(scene)
            D = PL.pin_reference(P0, N0, eye, C, R)
            if D is None:
                return None
        eff_o["az"], eff_o["el"] = PL.az_el_from_dir(D)
    elif what in ("W", "V"):
        eff = SC.effective_values(scene, rig, eye)
        f_size, f_st = _wv_factors(scene, rig, eye, what, x, y)
        eff_o["size"] = eff["size"] * f_size
        eff_o["stretch"] = eff.get("stretch", 1.0) * f_st
        if not area:
            par_o["stretch"] = eff_o["stretch"]
    elif area:
        sp = SC.spot_params_of(scene, rig)
        if what == "H":
            par_o.update(spot_x=x, spot_y=y)
            if sp.get("spot_mix", 0.0) <= 10 * SC.FLAG_EPS_MIX:
                par_o.update(spot_mix=1.0, spot_size=0.6, spot_soft=2.0)
        elif what == "K":
            par_o["spot_size"] = max(0.05, math.hypot(x - sp["spot_x"], y - sp["spot_y"]))
        elif what == "F":
            r = math.hypot(x - sp["spot_x"], y - sp["spot_y"])
            par_o["spot_soft"] = max(1.1, min(4.0, r / max(sp["spot_size"], 1e-3)))
        elif what == "Z":
            eff_o["size"] = max(0.5, min(170.0, SC.effective_values(scene, rig, eye)["size"]
                                      * _z_factor(scene, rig, eye, max(abs(x), abs(y)))))
    else:
        rho = math.hypot(x, y)
        h = max(0.0, min(0.98, SC._f(rig, "slHardness", 0.35)))
        size = SC.effective_values(scene, rig, eye)["size"]
        if what in ("K", "Z"):
            ref = (1.0 - 0.5 * (1.0 - h)) if what == "K" else 1.0
            eff_o["size"] = max(0.5, min(90.0, size * rho / ref))
        elif what == "F":
            par_o["hardness"] = max(0.0, min(0.98, 1.0 - (1.0 - min(rho, 1.0)) / 0.2))
    cm, ok, face, fmap = _cm(eff_o or None, par_o or None)
    if cm is None:
        return None
    out = {"border": [], "core": [], "tail": [], "handles": [], "kind": "glanz"}
    if srf is not None:
        return _fx_glanz(cr, rig, cm, ok, True, out, fmap, face)
    # moving: target is the object under the mouse
    f = mesh_at(P0) if what == "move" else focus_mesh(scene, rig, eye)
    return _fx_glanz(cr, rig, cm, _focus_ok(ok, f), True, out)


def _z_factor(scene, rig, eye, k):
    """Size factor (angle) so that the area light grows by k."""
    size = float(SC.effective_values(scene, rig, eye)["size"])
    dist = SC._f(rig, "slDistance", 1.0)
    hh = dist * math.tan(math.radians(min(size, 179.0)) * 0.5)
    size2 = min(170.0, math.degrees(2.0 * math.atan(hh * max(k, 0.02) / dist)))
    return size2 / max(size, 1e-6)


def _wv_factors(scene, rig, eye, what, x, y):
    """Factors for size and stretch: W changes only the width, V only the
    height of the light (the other edge stays)."""
    eff = SC.effective_values(scene, rig, eye)
    size = float(eff["size"])
    if what == "W":
        return 1.0, max(abs(x), 0.02)
    k = max(abs(y), 0.02)
    if SC.is_area_rig(rig):
        dist = SC._f(rig, "slDistance", 1.0)
        hh = dist * math.tan(math.radians(min(size, 179.0)) * 0.5)
        size2 = min(170.0, math.degrees(2.0 * math.atan(hh * k / dist)))
        f_size = size2 / max(size, 1e-6)
        hh2 = dist * math.tan(math.radians(size2) * 0.5)
        return f_size, hh / max(hh2, 1e-9)
    return k, 1.0 / k


def fx_point(scene, rig, px, py, lock=None):
    """Card coordinates (x, y) of the reflection at the pixel (precise via Octane
    raycast) or None. lock (0.53.1): press point -- only hits on its surface."""
    import numpy as np
    srf = fx_surface(scene, rig)                           # 0.38: exactly on the plane (0.44.4.6: like fx_data)
    h = _ref_point(scene, srf, px, py) if srf is not None else _hit_any(scene, px, py)
    if srf is None and lock is not None:
        h = surface_lock_hit(scene, lock[0], lock[1], px, py) or h
    if h is None:
        return None, None
    P, N, V, eye = h
    cm = card_map(scene, rig, np.asarray([P], dtype=np.float64), np.asarray([N], dtype=np.float64), eye)
    if cm is None:
        return None, h
    return (float(cm[0][0]), float(cm[1][0])), h


def _hit_any(scene, px, py):
    """Like octane_hit; outside the render image (0.35.1: handles may go
    beyond the edge) from the image buffer."""
    cr = camera_rays(scene)
    if 0 <= px < cr[6] and 0 <= py < cr[7]:
        h, _w = octane_hit(scene, px, py)
        if h is not None:
            return h
    g = _gb_at(cr, px, py)
    if g is None:
        return None
    eye = cr[0]
    P, N = g
    V = vec.norm(vec.sub(P, eye))
    if vec.dot(N, V) > 0.0:
        N = vec.scale(N, -1.0)
    return (P, N, V, eye)


def one_sided_edge(scene, rig, axis, side, t):
    """0.44.2: drag edge side (+1/-1) of the light along axis ("W" = card X,
    "V" = card Y) to card coordinate t; the opposite
    edge stays put. Orbit/Target (0.44.3.13): the light rotates around
    its pivot or its target, both edges keep the same direction from
    there (qkCore.place.edge_reaim). Free: size/stretch as
    with the handle, plus the light moves sideways (orientation stays). The lamps
    stay where they were in the world."""
    import studio_ai as AI
    from qkCore import place as PC
    eye = camera_rays(scene)[0]
    _eff, card = _card_for(scene, rig, eye)
    fixed = -float(side)
    lo, hi = sorted((fixed, float(t)))
    if hi - lo < 0.04:
        lo, hi = (fixed, fixed + 0.04) if fixed < 0 else (fixed - 0.04, fixed)
    k = (hi - lo) / 2.0                                   # new half edge (old card units)
    c = (hi + lo) / 2.0                                   # new centre (old card units)
    f_size, f_st = _wv_factors(scene, rig, eye, axis, k, k)
    size = max(0.5, min(170.0, SC._f(rig, "slSize", 20.0) * f_size))
    st = max(0.05, min(20.0, SC._f(rig, "slStretch", 1.0) * f_st))
    ax = card["X"] if axis == "W" else card["Y"]
    half = card["hw"] if axis == "W" else card["hh"]
    delta = vec.scale(ax, c * half)
    pos, aim = AI._light_frame(scene, rig)
    d = vec.sub(pos, aim)
    if SC.place_mode(rig) != "free":
        # 0.44.3.13 (Leonard's hand test: pivot 2.3 m next to the bottle, behind
        # the camera): the light rotates around its pivot / its target instead of
        # moving sideways with it -- like the one-sided handle in Light Studio
        dist = vec.length(d)
        if dist < 1e-6:
            raise RuntimeError("The light stands on its pivot.")
        sc = dist / max(vec.length(vec.sub(card["centre"], aim)), 1e-9)   # card at light depth
        try:
            G = PC.edge_reaim(aim, vec.norm(d), card["X"], card["Y"], dist,
                              card["hw"] * sc, card["hh"] * sc, axis, fixed, t)
        except ValueError as e:
            raise RuntimeError(str(e))
        rig = AI._apply_place(scene, rig, G["D"], aim, dist=dist) or rig
        az, el = PL.az_el_from_dir(G["D"])
        SC.set_chan_soft(rig, "slRotation", PC.card_rotation(az, el, G["X"]))
        hh = max(G["hh"], 1e-6)
        SC.set_chan_soft(rig, "slSize", max(0.5, min(170.0, 2.0 * math.degrees(math.atan(hh / dist)))))
        SC.set_chan_soft(rig, "slStretch", max(0.05, min(20.0, G["hw"] / hh)))
    else:
        _p, X_, Y_, Z_ = SC.world_frame(SC.area_light_for(scene, rig))
        keep = (vec.norm(X_), vec.norm(Y_), vec.norm(Z_))
        AI._apply_place(scene, rig, vec.norm(d), vec.add(aim, delta), dist=vec.length(d), keep_frame=keep)
        SC.set_chan_soft(rig, "slSize", size)
        SC.set_chan_soft(rig, "slStretch", st)
    carry_rig_lamps(scene, rig, card)                     # lamps stay put in the world
    return {"k": k, "c": c}


def one_sided_corner(scene, rig, x, y, px, py):
    """0.44.4.7: corner handle (corner +1/+1) one-sided -- corner -1/-1 stays.
    Orbit/Target: in one step around the pivot (qkCore.place.corner_reaim,
    the fixed corner stays exactly put as seen from the pivot); Free: first the
    width, then the height (the plane stays the same, W only changes the
    stretch)."""
    import studio_ai as AI
    from qkCore import place as PC
    if SC.place_mode(rig) == "free":
        one_sided_edge(scene, rig, "W", 1.0, x)            # height and Y axis stay unchanged
        one_sided_edge(scene, rig, "V", 1.0, y)
        return
    eye = camera_rays(scene)[0]
    _eff, card = _card_for(scene, rig, eye)
    pos, aim = AI._light_frame(scene, rig)
    d = vec.sub(pos, aim)
    dist = vec.length(d)
    if dist < 1e-6:
        raise RuntimeError("The light stands on its pivot.")
    sc = dist / max(vec.length(vec.sub(card["centre"], aim)), 1e-9)
    t = (max(float(x), -1.0 + 0.04), max(float(y), -1.0 + 0.04))
    try:
        G = PC.corner_reaim(aim, vec.norm(d), card["X"], card["Y"], dist,
                            card["hw"] * sc, card["hh"] * sc, (-1.0, -1.0), t)
    except ValueError as e:
        raise RuntimeError(str(e))
    rig = AI._apply_place(scene, rig, G["D"], aim, dist=dist) or rig
    az, el = PL.az_el_from_dir(G["D"])
    SC.set_chan_soft(rig, "slRotation", PC.card_rotation(az, el, G["X"]))
    hh = max(G["hh"], 1e-6)
    SC.set_chan_soft(rig, "slSize", max(0.5, min(170.0, 2.0 * math.degrees(math.atan(hh / dist)))))
    SC.set_chan_soft(rig, "slStretch", max(0.05, min(20.0, G["hw"] / hh)))
    carry_rig_lamps(scene, rig, card)


def size_override(scene, rig, what, x, y):
    """0.44.4.7 (Leonard: "maybe it would be good if Octane only updated
    when the mouse is released"): what a size handle
    (W, W-, V, V-, Z, with * around the centre) does to the area light, without
    changing the scene -- for the preview while dragging, the same calculation
    as fx_apply/one_sided_edge/one_sided_corner. Returns (eff overrides,
    new lamps)."""
    import studio_ai as AI
    from qkCore import place as PC
    eye = camera_rays(scene)[0]
    eff, card = _card_for(scene, rig, eye)
    dist_c = SC._f(rig, "slDistance", 1.0)
    base, sym = str(what).rstrip("*"), str(what).endswith("*")
    size0 = float(eff["size"])
    st0 = float(eff.get("stretch", 1.0))
    eo = {}
    if sym:
        if base == "Z":
            rho = max(abs(x), abs(y))
            eo["size"] = max(0.5, min(170.0, size0 * _z_factor(scene, rig, eye, max(rho, 1e-3))))
        else:
            f_size, f_st = _wv_factors(scene, rig, eye, base[0], x, y)
            eo["size"] = max(0.5, min(170.0, size0 * f_size))
            eo["stretch"] = max(0.05, min(20.0, st0 * f_st))
    else:
        pos, aim = AI._light_frame(scene, rig)
        d = vec.sub(pos, aim)
        dist = vec.length(d)
        free = SC.place_mode(rig) == "free"
        if dist < 1e-6:
            return None, None
        sc = dist / max(vec.length(vec.sub(card["centre"], aim)), 1e-9)

        def kc(side, t):
            fixed = -float(side)
            lo, hi = sorted((fixed, float(t)))
            if hi - lo < 0.04:
                lo, hi = (fixed, fixed + 0.04) if fixed < 0 else (fixed - 0.04, fixed)
            return (hi - lo) / 2.0, (hi + lo) / 2.0

        def from_G(G):
            az, el = PL.az_el_from_dir(G["D"])
            hh = max(G["hh"], 1e-6)
            return {"az": az, "el": el, "rotation": PC.card_rotation(az, el, G["X"]),
                    "size": max(0.5, min(170.0, 2.0 * math.degrees(math.atan(hh / dist)))),
                    "stretch": max(0.05, min(20.0, G["hw"] / hh))}
        piv0 = eff.get("pivot") or SC._world_pos(rig)
        if base == "Z":
            if free:
                kw, cw = kc(1.0, x)
                kv, cv = kc(1.0, y)
                f_sz, f_st = _wv_factors(scene, rig, eye, "V", kv, kv)
                eo["size"] = max(0.5, min(170.0, size0 * f_sz))
                eo["stretch"] = max(0.05, min(20.0, st0 * kw * f_st))
                eo["pivot"] = vec.add(piv0, vec.add(vec.scale(card["X"], cw * card["hw"]),
                                                    vec.scale(card["Y"], cv * card["hh"])))
            else:
                t = (max(float(x), -1.0 + 0.04), max(float(y), -1.0 + 0.04))
                try:
                    G = PC.corner_reaim(aim, vec.norm(d), card["X"], card["Y"], dist,
                                        card["hw"] * sc, card["hh"] * sc, (-1.0, -1.0), t)
                except ValueError:
                    return None, None
                eo = from_G(G)
        else:
            axis = base[0]
            side = -1.0 if base.endswith("-") else 1.0
            t = x if axis == "W" else y
            k, c = kc(side, t)
            if free:
                f_size, f_st = _wv_factors(scene, rig, eye, axis, k, k)
                eo["size"] = max(0.5, min(170.0, size0 * f_size))
                eo["stretch"] = max(0.05, min(20.0, st0 * f_st))
                ax = card["X"] if axis == "W" else card["Y"]
                half = card["hw"] if axis == "W" else card["hh"]
                eo["pivot"] = vec.add(piv0, vec.scale(ax, c * half))
            else:
                try:
                    G = PC.edge_reaim(aim, vec.norm(d), card["X"], card["Y"], dist,
                                      card["hw"] * sc, card["hh"] * sc, axis, -side, t)
                except ValueError:
                    return None, None
                eo = from_G(G)
    lamps = SC.lamp_dicts(rig)
    if lamps:
        _e1, c1 = _card_for(scene, rig, eye, over=eo)
        lamps = carry_lamps(lamps, with_pivot(card, dist_c), with_pivot(c1, dist_c))
    return eo, lamps


def lamp_card(scene, rig):
    """Card of the light (like _card_for) including pivot "piv"."""
    _eff, card = _card_for(scene, rig, camera_rays(scene)[0])
    return with_pivot(card, SC._f(rig, "slDistance", 1.0))


def with_pivot(card, dist):
    card = dict(card)
    card["piv"] = vec.sub(card["centre"], vec.scale(card["D"], float(dist)))
    return card


def card_world(card, u, v):
    return vec.add(card["centre"], vec.add(vec.scale(card["X"], u * card["hw"]),
                                           vec.scale(card["Y"], v * card["hh"])))


def card_project(card, P, piv):
    """Card coordinates of world point P, projected onto the card from pivot piv
    (None if the ray does not hit the card)."""
    R = vec.sub(P, piv)
    den = vec.dot(R, card["D"])
    if den <= 1e-9:
        return None
    t = vec.dot(vec.sub(card["centre"], piv), card["D"]) / den
    Q = vec.sub(vec.add(piv, vec.scale(R, t)), card["centre"])
    return (vec.dot(Q, card["X"]) / max(card["hw"], 1e-9), vec.dot(Q, card["Y"]) / max(card["hh"], 1e-9))


def carry_lamps(lamps, c0, c1):
    """0.44.4.7 (Leonard: "the gradient somehow gets lost and it becomes
    very bright"): convert lamps from card c0 to card c1 so that, seen from the
    pivot, they stay where they were -- Orbit/Target rotate the
    light around the pivot (at 15 cm distance and 120 degrees width that is far
    from a linear conversion), Free moves it within its plane (then
    it is the same plane). A linear lamp also keeps direction and length
    of its falloff: the gradient is carried along via the derivative of the mapping
    (covector, so that the start line stays the same in the world)."""
    piv = c0["piv"]

    def to_new(u, v):
        return card_project(c1, card_world(c0, u, v), piv)

    def to_old(u, v):
        return card_project(c0, card_world(c1, u, v), piv)

    out = []
    for lp in lamps:
        q = to_new(float(lp.get("x", 0.0)), float(lp.get("y", 0.0)))
        if q is None:
            out.append(dict(lp))
            continue
        n = dict(lp)
        n["x"] = max(-1.5, min(1.5, q[0]))
        n["y"] = max(-1.5, min(1.5, q[1]))
        if float(lp.get("shape", 0.0) or 0.0) >= 0.5:
            a = math.radians(float(lp.get("dir", 0.0)))
            sz = max(float(lp.get("size", 0.7)), 1e-6)
            gx, gy = math.cos(a) / sz, math.sin(a) / sz
            e = 1e-4
            p0, pu, pv = to_old(q[0], q[1]), to_old(q[0] + e, q[1]), to_old(q[0], q[1] + e)
            if None not in (p0, pu, pv):
                hx = gx * (pu[0] - p0[0]) / e + gy * (pu[1] - p0[1]) / e
                hy = gx * (pv[0] - p0[0]) / e + gy * (pv[1] - p0[1]) / e
                g = math.hypot(hx, hy)
                if g > 1e-9:
                    n["size"] = max(0.05, min(3.0, 1.0 / g))
                    n["dir"] = math.degrees(math.atan2(hy, hx))
        out.append(n)
    return out


def carry_rig_lamps(scene, rig, card0):
    """Carry lamps after a size/position change from card card0 (before, from
    _card_for) to the current card."""
    lamps = SC.lamp_dicts(rig)
    if not lamps:
        return
    c0 = card0 if "piv" in card0 else with_pivot(card0, SC._f(rig, "slDistance", 1.0))
    SC.set_lamp_dicts(rig, carry_lamps(lamps, c0, lamp_card(scene, rig)))


def edge_lamp(lp, axis, c, k):
    """Lamp after a one-sided size drag in a fixed plane (new
    card: centre c, half edge k in old card units along axis; in
    Modo carry_lamps computes via the world). The position stays in the
    world (as before). 0.44.4.7 (Leonard: "the gradient somehow gets
    lost and it becomes very bright"): length and direction of the falloff of a
    linear lamp also stay in the world -- before, the gradient grew with the
    card, and the full part before its start grew wider too."""
    out = dict(lp)
    key = "x" if axis == "W" else "y"
    kk = max(float(k), 1e-6)
    out[key] = max(-1.5, min(1.5, (float(lp.get(key, 0.0)) - c) / kk))
    if float(lp.get("shape", 0.0) or 0.0) >= 0.5:
        a = math.radians(float(lp.get("dir", 0.0)))
        sz = max(float(lp["size"]), 1e-6)
        gx, gy = math.cos(a) / sz, math.sin(a) / sz          # gradient (covector)
        if axis == "W":
            gx *= kk
        else:
            gy *= kk
        out["size"] = max(0.05, min(3.0, 1.0 / math.hypot(gx, gy)))
        out["dir"] = math.degrees(math.atan2(gy, gx))
    return out


# card point where a size handle sits (before the drag)
SIZE_START = {"W": (1.0, 0.0), "W-": (-1.0, 0.0), "V": (0.0, 1.0), "V-": (0.0, -1.0), "Z": (1.0, 1.0)}


def screen_card(fd, px, py):
    """Card coordinates of the pixel, computed linearly from the handles in the image
    (centre -> edge handle = 1 card unit). (x, y), each None if
    the axis has no visible handle; None without a visible centre."""
    c = fd.get("centre") if fd else None
    if c is None:
        return None
    hs = {str(h[2]): (float(h[0]), float(h[1])) for h in fd.get("handles", ()) if len(h) > 2}

    def axis(pos, neg):
        if pos in hs:
            return (hs[pos][0] - c[0], hs[pos][1] - c[1])
        if neg in hs:
            return (c[0] - hs[neg][0], c[1] - hs[neg][1])
        return None
    ex, ey = axis("W", "W-"), axis("V", "V-")
    m = (float(px) - c[0], float(py) - c[1])
    if ex is not None and ey is not None:
        det = ex[0] * ey[1] - ex[1] * ey[0]
        if abs(det) > 1e-6 * max(1.0, (ex[0] ** 2 + ex[1] ** 2) * (ey[0] ** 2 + ey[1] ** 2)) ** 0.5:
            return ((m[0] * ey[1] - m[1] * ey[0]) / det, (ex[0] * m[1] - ex[1] * m[0]) / det)

    def proj(e):
        n2 = e[0] ** 2 + e[1] ** 2
        return (m[0] * e[0] + m[1] * e[1]) / n2 if n2 > 1e-9 else None
    return (proj(ex) if ex else None, proj(ey) if ey else None)


SIZE_JUMP = 0.35            # 0.51.4: if the reflection deviates this far from the approximation, it has jumped


def pick_size_point(base, ref, lin, prefer_lin=False):
    """Per axis the gentler of the two card points (closer to the start point
    of the handle): the reflection at the pixel (ref, precise, but near the
    silhouette of a round product it jumps by whole cards after only a few
    pixels) or the linear image calculation (lin)."""
    st = SIZE_START[base]
    out = []
    for i in range(2):
        r = None if ref is None else ref[i]
        l_ = None if lin is None else lin[i]
        if prefer_lin:
            # 0.51.4: the approximation over the whole reflection is smooth and reaches
            # everywhere; the exact reflection applies as long as it does not jump away from it
            if l_ is None:
                out.append(r)
            elif r is None or abs(r - l_) > SIZE_JUMP:
                out.append(l_)
            else:
                out.append(r)
            continue
        if r is not None and l_ is not None and (r - st[i]) * (l_ - st[i]) < 0.0 \
                and abs(l_ - st[i]) > 0.05:
            r = None              # reflection in another object (cyclorama): direction wrong
        if r is None and l_ is None:
            out.append(None)
        elif r is None or (l_ is not None and abs(l_ - st[i]) < abs(r - st[i])):
            out.append(l_)
        else:
            out.append(r)
    if out[0] is None and out[1] is None:
        return None
    return (st[0] if out[0] is None else out[0], st[1] if out[1] is None else out[1])


def size_point(scene, rig, base, px, py, xy):
    """0.44.4.7 (Leonard: "it is a bit fiddly"): card point for a
    size handle. Next to the product (no reflection -- previously the
    drag aborted there with "No product there") and where the reflection becomes too
    steep, the linear calculation from the handles applies."""
    try:
        fd = fx_data(scene, rig, camera_rays(scene))
    except Exception as e:
        SC.log("Size handle: %s" % e)
        fd = None
    lin, smooth = None, False
    if fd is not None and fd.get("aff") is not None:
        # 0.51.4 (Leonard: "sometimes you cannot drag the resize handle to a position,
        # but the whole light you can"): the local approximation image <-> card
        # over the whole reflection instead of the handles -- since 0.51.2 the handles sit on
        # the smoothed outline, no longer exactly at card +-1
        try:
            lin = affine_card(fd["aff"], px, py, start=SIZE_START[base])
            smooth = lin is not None
        except Exception as e:
            SC.log("Size handle (fit): %s" % e)
    if lin is None:
        lin = screen_card(fd, px, py)
    return pick_size_point(base, xy, lin, prefer_lin=smooth)


LAMP_LETTERS = ("H", "K", "F", "T", "A", "D")


def _is_lamp_role(what):
    w = str(what)
    return len(w) > 1 and w[:1] in LAMP_LETTERS and w[1:].isdigit()


def lamp_start(sp, letter):
    """Card point where handle `letter` of lamp sp sits."""
    from qkCore import ramp as RP
    if letter == "H":
        return (sp["x"], sp["y"])
    if letter == "K":
        return _ring_point(sp, 1.0)
    if letter == "F":
        return _ring_point(sp, sp["soft"])
    if letter == "T":
        return _tilt_point(sp)
    if letter == "A":
        bx, by = lamp_base(sp)
        a = math.radians(sp["dir"])
        return (bx + math.cos(a) * sp["size"], by + math.sin(a) * sp["size"])
    if letter == "D":
        return RP.tilt_tip(sp) or (sp["x"], sp["y"])
    return (sp["x"], sp["y"])


LAMP_LINEAR = "KFTAD"       # 0.51.7: these lamp handles drag linearly in the image (H follows the reflection)
_LDRAG = {"key": None, "t": 0.0}
LAMP_DRAG_S = 30.0


def lamp_drag(scene, rig, what, px, py, start):
    """0.51.7 (Leonard: "Only the direction handle of the lamp is still
    a bit twitchy"): card point of a lamp handle (direction, tilt, size,
    falloff) as when dragging out -- linear from the mouse path since grabbing,
    with the image-card frame from the start of the drag (the lamp follows live, the
    reflection at the mouse jumped on the sheet metal). None for H or without frame."""
    import time
    import numpy as np
    from qkCore import handlewarp as HW
    letter, idx = _role(what)
    if letter not in LAMP_LINEAR or start is None:
        return None
    key = (rig.id, str(what), (int(start[0]), int(start[1])))
    if _LDRAG.get("key") != key or time.time() - _LDRAG.get("t", 0.0) > LAMP_DRAG_S:
        _LDRAG.update(key=None)
        sp_ = spots_list(SC.spot_params_of(scene, rig))
        if not (0 <= idx < len(sp_)):
            return None
        st = lamp_start(sp_[idx], letter)
        A = None
        try:
            fd = fx_data(scene, rig, camera_rays(scene))
        except Exception as e:
            SC.log("Lamp handle: %s" % e)
            fd = None
        fr = HW.frame(fd) if fd else None
        if fd and fd.get("aff") is not None:
            # 0.51.10: local at the lamp -- same approximation as tip/diamond in the image
            M = _aff_fit(np.asarray(fd["aff"], dtype=np.float64), sp_[idx]["x"], sp_[idx]["y"])
            A = M[:2].T
        elif HW.good_frame(fr):
            A = np.column_stack([fr[1], fr[2]])          # image pixels per card unit
        if A is None or abs(float(np.linalg.det(A))) < 1e-9:
            return None
        _LDRAG.update(key=key, st=np.asarray(st, dtype=np.float64), Ainv=np.linalg.inv(A))
    _LDRAG["t"] = time.time()
    d = np.array([float(px) - float(start[0]), float(py) - float(start[1])])
    c = _LDRAG["st"] + _LDRAG["Ainv"] @ d
    return float(c[0]), float(c[1])


def lamp_point(scene, rig, what, px, py, xy):
    """0.44.4.20 (Leonard: "the lamps have no handles in the render view"):
    Card point for a lamp handle. Beside the product (no reflection)
    from the local image-card approximation; if the reflection jumps (other
    object, silhouette), the point closer to the handle start wins."""
    letter, idx = _role(what)
    try:
        fd = fx_data(scene, rig, camera_rays(scene))
    except Exception as e:
        SC.log("Lamp handle: %s" % e)
        fd = None
    pts = fd.get("aff") if fd else None
    sp_ = spots_list(SC.spot_params_of(scene, rig))
    if not (0 <= idx < len(sp_)):
        return xy
    st = lamp_start(sp_[idx], letter)
    lin = affine_card(pts, px, py, st) if pts is not None else None
    if xy is None or xy[0] is None:
        return lin
    if lin is None:
        return xy
    dr = math.hypot(xy[0] - st[0], xy[1] - st[1])
    dl = math.hypot(lin[0] - st[0], lin[1] - st[1])
    return xy if dr <= dl + 0.05 else lin


def fx_apply(scene, rig, what, px, py, start=None, line=False, lock=None):
    """Handle released in the highlight: change the light accordingly. start (0.51.6):
    grab pixel of a size handle (otherwise the running preview drag).
    lock (0.53.1): press point when moving with Cmd -- stay on its surface."""
    xy, h = fx_point(scene, rig, px, py, lock=lock if what == "move" else None)
    base = str(what).rstrip("*")
    if base in SIZE_START:
        # 0.44.4.7: size handles also beside the product and without jumps
        # 0.51.6: like the preview -- stretched in the image (qkCore.handlewarp)
        xy_d = edge_mouse(scene, rig, what, px, py) if (line and EDGE_MOUSE) else None   # 0.51.12
        if xy_d is None:
            xy_d = size_stretch(scene, rig, what, px, py, start, line)
        xy = xy_d if xy_d is not None else size_point(scene, rig, base, px, py, xy)
        if xy is None:
            raise RuntimeError("The light does not reflect there.")
        h = h or ()
    if _is_lamp_role(what):                              # 0.44.4.20: also beside the product
        xy_l = lamp_drag(scene, rig, what, px, py, start) if start is not None else None   # 0.51.7
        xy = xy_l if xy_l is not None else lamp_point(scene, rig, what, px, py, xy)
        if xy is None:
            raise RuntimeError("The light does not reflect there.")
        h = h or ()
    if h is None:
        raise RuntimeError("No product there.")
    if what == "move":
        P, N, V, eye = h
        if SC.is_area_rig(rig):
            eff = SC.effective_values(scene, rig, eye)
            piv = eff.get("pivot") or SC._world_pos(rig)
            dist = SC._f(rig, "slDistance", 1.0)
            Rr = PL.reflect(vec.norm(vec.sub(P, eye)), N)
            m = vec.sub(P, piv)
            b = vec.dot(m, Rr)
            disc = b * b - (vec.dot(m, m) - dist * dist)
            if disc >= 0:
                X = vec.add(P, vec.scale(Rr, -b + math.sqrt(disc)))
                D = vec.norm(vec.sub(X, piv))
            else:
                D = Rr
        else:
            C, R = SC.canvas_frame(scene)
            D = PL.pin_reference(P, N, eye, C, R)
            if D is None:
                raise RuntimeError("That spot faces away from the camera.")
        az, el = PL.az_el_from_dir(D)
        lx.eval("studio.aim item:{%s} azimuth:%.4f elevation:%.4f" % (rig.id, az, el))
        return
    if xy is None:
        raise RuntimeError("The light does not reflect there.")
    x, y = xy
    letter, idx = _role(what)
    if letter in ("H", "K", "F", "T", "A", "D") and len(str(what)) > 1:
        sp = spots_list(SC.spot_params_of(scene, rig))
        if 0 <= idx < len(sp):
            if SC._f(rig, "slSpotMix", 0.0) <= 0.0:          # first drag enables the gradient
                SC.set_chan_soft(rig, "slSpotMix", 1.0)
            SC.spot_edit(scene, rig, idx, spot_values_for(sp[idx], letter, x, y))
            if SC.is_area_rig(rig):
                SC.push_scrim(scene, rig)
        return
    if what.rstrip("*") in ("W", "V", "W-", "V-"):
        # 0.44.2: without * the handle moves only its edge (the opposite one stays
        # put), with * (Alt) the light grows on both sides
        base, sym = what.rstrip("*"), what.endswith("*")
        axis = base[0]
        eye = camera_rays(scene)[0]
        if sym or not SC.is_area_rig(rig):
            card0 = lamp_card(scene, rig) if SC.is_area_rig(rig) else None
            f_size, f_st = _wv_factors(scene, rig, eye, axis, x, y)
            SC.set_chan_soft(rig, "slSize", max(0.5, min(170.0, SC._f(rig, "slSize", 20.0) * f_size)))
            SC.set_chan_soft(rig, "slStretch", max(0.05, min(20.0, SC._f(rig, "slStretch", 1.0) * f_st)))
            if card0 is not None:
                carry_rig_lamps(scene, rig, card0)                   # 0.44.4.7
        else:
            one_sided_edge(scene, rig, axis, -1.0 if base.endswith("-") else 1.0, x if axis == "W" else y)
        if SC.is_area_rig(rig) and SC.card_active(rig):
            SC.push_scrim(scene, rig)
        return
    if SC.is_area_rig(rig):
        mix = SC._f(rig, "slSpotMix", 0.0)
        if what == "H":
            vals = {"x": max(-1.5, min(1.5, x)), "y": max(-1.5, min(1.5, y))}
            if not SC.has_lamps(rig):
                vals.update(size=0.6, soft=2.0)
            if mix <= 0.0:
                SC.set_chan_soft(rig, "slSpotMix", 1.0)
            SC.spot_edit(scene, rig, 0, vals)
        elif what in ("K", "F"):
            sp = SC.spot_params_of(scene, rig)
            r = math.hypot(x - sp["spot_x"], y - sp["spot_y"])
            if what == "K":
                SC.spot_edit(scene, rig, 0, {"size": max(0.05, min(3.0, r))})
            else:
                SC.spot_edit(scene, rig, 0, {"soft": max(1.1, min(4.0, r / max(sp["spot_size"], 1e-3)))})
        elif what == "Z":
            # 0.44.4.7 (Leonard: "when dragging larger both sides get
            # moved, but I only want one"): the corner drags one-sided --
            # the opposite corner stays put (first the width, then the
            # height at the same image point); with Alt (Z*) around the centre as before
            one_sided_corner(scene, rig, x, y, px, py)
        elif what == "Z*":
            rho = max(abs(x), abs(y))
            if rho > 1e-3:
                card0 = lamp_card(scene, rig)
                f = _z_factor(scene, rig, camera_rays(scene)[0], rho)
                SC.set_chan_soft(rig, "slSize", max(0.5, min(170.0, SC._f(rig, "slSize", 20.0) * f)))
                carry_rig_lamps(scene, rig, card0)                   # 0.44.4.7
        if SC.card_active(rig):
            SC.push_scrim(scene, rig)
        return
    # Studio light: lobe
    rho = math.hypot(x, y)
    if what == "H":
        # centre of the lobe there: like move
        fx_apply(scene, rig, "move", px, py)
        return
    h = max(0.0, min(0.98, SC._f(rig, "slHardness", 0.35)))
    if what in ("K", "Z") and rho > 1e-3:
        # Lobe: 50 % lies at 1 - 0.5 (1 - h) (smoothstep edge), rim at 1
        ref = (1.0 - 0.5 * (1.0 - h)) if what == "K" else 1.0
        SC.set_chan_soft(rig, "slSize", max(0.5, min(90.0, SC._f(rig, "slSize", 20.0) * rho / ref)))
    elif what == "F":
        # 10 % at 1 - 0.2 (1 - h)  ->  h = 1 - (1 - rho) / 0.2
        SC.set_chan_soft(rig, "slHardness", max(0.0, min(0.98, 1.0 - (1.0 - min(rho, 1.0)) / 0.2)))


# ---------------------------------------------------------------- Shadow casting (0.32)
# Stroke from an edge (shadow caster) to the spot where its shadow
# should land: the light lies on the extension beyond the edge.
# The distance stays (spot: to pool centre, area: to pivot); studio
# lights only get the direction.
def shadow_apply(scene, rig, ha, hb):
    caster, tip = ha[0], hb[0]
    D = vec.norm(vec.sub(caster, tip))
    if vec.length(vec.sub(caster, tip)) < 1e-5:
        raise RuntimeError("Stroke too short.")

    def on_line(centre, dist):
        """Point S = caster + s D with |S - centre| = dist (far: s > 0)."""
        m = vec.sub(caster, centre)
        b = vec.dot(m, D)
        disc = b * b - (vec.dot(m, m) - dist * dist)
        if disc < 0:
            return None
        s = -b + math.sqrt(disc)
        return vec.add(caster, vec.scale(D, s)) if s > 0 else None
    if SC.is_area_rig(rig) and SC.target_on(rig) and SC.target_of(scene, rig) is not None \
            and oval_of(rig) is not None:
        # 0.32.1: spot rotates about its target onto the shadow line (distance,
        # cone, hardness stay); the oval follows from the new position.
        # (0.32.0 took the direction as axis tilt -> 13 cm off, LIVE)
        T = SC._world_pos(SC.target_of(scene, rig))
        S0 = (SC._f(rig, "slLPX", 0.0), SC._f(rig, "slLPY", 0.0), SC._f(rig, "slLPZ", 0.0))
        dist = vec.length(vec.sub(S0, T))
        S = on_line(T, dist) or vec.add(caster, vec.scale(D, dist))
        SC.set_light_pos(rig, tuple(S))
        it = intent_of(rig) or {}
        it = dict(it, ov=None)
        ov = _oval_migrate(scene, rig, it)
        if ov is not None:
            apply_oval(scene, rig, ov)
        return
    if SC.is_area_rig(rig):
        if SC.target_on(rig):
            aim = SC.target_aim(scene, rig)
            T = aim[3]
            S = on_line(T, aim[2]) or vec.add(caster, vec.scale(D, aim[2]))
            SC.set_light_pos(rig, tuple(S))
            return
        eye = camera_rays(scene)[0]
        eff = SC.effective_values(scene, rig, eye)
        piv = eff.get("pivot") or SC._world_pos(rig)
        dist = SC._f(rig, "slDistance", 1.0)
        S = on_line(piv, dist)
        Dd = vec.norm(vec.sub(S, piv)) if S is not None else D
    else:
        Dd = D
    az, el = PL.az_el_from_dir(Dd)
    lx.eval("studio.aim item:{%s} azimuth:%.4f elevation:%.4f" % (rig.id, az, el))



# ---------------------------------------------------------------- Live: light (matte) (0.32.6)
def fx_preview_illum(scene, rig, D=None, hit=None):
    """Fill lines of a light-brush light for a new
    direction D (direction ball) or a new point hit=(P, N) (handle),
    without changing the scene."""
    import numpy as np
    from qkCore import effect as FX
    it = intent_of(rig) or {}
    if it.get("b") not in FX_PURPOSE or not SC.is_area_rig(rig) or _GB.key is None:
        return None
    cr = camera_rays(scene)
    eye = cr[0]
    eff, card = _card_for(scene, rig, eye)
    piv = eff.get("pivot") or SC._world_pos(rig)
    dist = SC._f(rig, "slDistance", 1.0)
    Dd = card["D"]
    if hit is not None:
        P, N = hit
        V = vec.norm(vec.sub(P, eye))
        sol = solve_brush(scene, it["b"], [(P, N, V, eye)], studio=False, dw=it.get("dw"))
        Dd = PL.dir_from_az_el(sol["az"], sol["el"])
        piv = sol.get("pivot", piv)
        dist = sol.get("dist", dist)
    if D is not None:
        Dd = vec.norm(D)
    centre = vec.add(piv, vec.scale(Dd, dist))
    P, N, ok = _gb_filled()
    v = FX.illum_area(P, N, centre, Dd, area=4.0 * card["hw"] * card["hh"])
    v = np.where(ok, v, 0.0)
    m = float(v.max())
    out = {"border": [], "core": [], "tail": [], "handles": [], "kind": "licht"}
    if m > 0:
        v = v / m
        out["core"] = _lines(cr, v, 0.5, ok)
        out["tail"] = _lines(cr, v, 0.1, ok)
    return out


def cam_to_world(scene, dc):
    cr = camera_rays(scene)
    X, Y, Z = cr[1], cr[2], cr[3]
    return vec.norm(vec.add(vec.add(vec.scale(X, dc[0]), vec.scale(Y, dc[1])), vec.scale(Z, dc[2])))



# ---------------------------------------------------------------- Scrim (0.39)
# Highlight surface on hover, select, create Scrim: click = Scrim
# centred on the surface (60 % of its extent), drag = rectangle on the
# surface (aligned to its edges). The light is computed exactly so
# that its reflection in the (flat) surface is this rectangle
# (qkCore.refsurf.solve_scrim). Then edit with handles like any light.
SCRIM_DEFAULT = 0.6
GRAD_DIST = 0.25           # 0.35.3: distance at most this fraction of the studio radius
                           # (before 3-4 m at 6 m radius -- "too far away")
_SEG = {"key": None}


SMALL_SIDE = 640        # 0.40.9: geometry of small models (own raycast) for surfaces/Scrims


def _small_exr(scene):
    """0.40.9: small models have no Octane EXR (own raycast only in the
    product crop) -- but surfaces, Scrims and reference surfaces need
    an image over the whole frame. Once per image buffer: raycast onto the
    own mesh, whole image, max. SMALL_SIDE pixels. Creates _GB.exr."""
    import numpy as np
    from qkCore import raycast as RC
    if _MESH.get("big") or getattr(_GB, "exr", None) is not None or _GB.key is None:
        return
    tris, nrm = product_mesh(scene)
    if tris is None or not len(tris):
        return
    cr = camera_rays(scene)
    eye, X, Y, Z, hw, hh, W, H = cr
    s = min(1.0, SMALL_SIDE / float(max(W, H)))
    gw, gh = max(8, int(round(W * s))), max(8, int(round(H * s)))
    jj, ii = np.mgrid[0:gh, 0:gw]
    ij = np.stack([ii.ravel(), jj.ravel()], axis=1).astype(np.float64)
    sx, sy = W / float(gw), H / float(gh)
    Xa, Ya, Za = np.asarray(X), np.asarray(Y), np.asarray(Z)
    u, v = CL.cont_to_tan(cr, (ij[:, 0] + 0.5) * sx, (ij[:, 1] + 0.5) * sy)
    D = u[:, None] * Xa[None] + v[:, None] * Ya[None] - Za[None]
    D /= np.linalg.norm(D, axis=1)[:, None]
    E = np.asarray(eye, dtype=np.float64)
    rel = tris - E[None, None, :]
    cx, cy, cz = rel @ Xa, rel @ Ya, -(rel @ Za)
    behind = (cz < 1e-4).any(axis=1)
    czs = np.where(cz < 1e-4, 1e-4, cz)
    _S = CL.shift(cr)
    col = ((((cx / czs - _S[0]) / hw) + 1.0) * 0.5 * W) / sx - 0.5
    row = ((1.0 - ((cy / czs - _S[1]) / hh)) * 0.5 * H) / sy - 0.5
    t, idx, bu, bv = RC.intersect_binned(E, D, ij, tris, np.stack([col, row], axis=-1), behind, (gw, gh))
    hit = np.isfinite(t)
    P = E[None] + D * np.where(hit, t, 0.0)[:, None]
    k = np.where(hit, idx, 0)
    # geometric normals (surface detection needs no smoothed ones)
    a_, b_, c_ = tris[k, 0], tris[k, 1], tris[k, 2]
    n = np.cross(b_ - a_, c_ - a_)
    n /= np.maximum(np.linalg.norm(n, axis=1), 1e-12)[:, None]
    flip = np.sum(n * D, axis=1) > 0
    n[flip] *= -1.0
    tm = _MESH.get("tm")
    mid = None
    if tm is not None and len(tm) == len(tris):                 # 0.44.4.20: object per pixel (sketch)
        mid = np.where(hit, np.asarray(tm)[k], -1).reshape(gh, gw).astype(np.int32)
    _GB.exr = {"P": P.reshape(gh, gw, 3).astype(np.float32), "N": n.reshape(gh, gw, 3).astype(np.float32),
               "ok": hit.reshape(gh, gw), "small": True, "mid": mid}
    SC.log("Surfaces (small model): own raycast %d x %d" % (gw, gh))


SEG_SIDE = 900          # 0.40.6: segmentation at most ~900 px (like 0.39 at 800)
SEG_SEED_DEG = 6.0      # and at most 6 degrees from the seed normal


def _label_means(N, lab, n):
    """Mean normal per surface (n, 3), normalised -- one pass instead of
    one mask per surface (0.51.1)."""
    import numpy as np
    m = lab >= 0
    L = lab[m]
    V = np.asarray(N, dtype=np.float64)[m]
    out = np.zeros((n, 3))
    for k in range(3):
        out[:, k] = np.bincount(L, weights=V[:, k], minlength=n)[:n]
    nrm = np.linalg.norm(out, axis=1)
    return out / np.maximum(nrm, 1e-9)[:, None]


def _refine_planes(lab, P, mean):
    """0.40.6/0.51.1: discard pixels that are not on the plane of their surface
    (depth jump within a coarse pixel). Same result as
    the old loop with one image mask per surface, but via one pass of
    sorted pixel indices (car, 1920 x 800, 251 surfaces: 3.3 s -> under
    0.3 s)."""
    import numpy as np
    shape = lab.shape
    labf = np.array(lab, dtype=np.int32).ravel()
    sel = np.flatnonzero(labf >= 0)
    if not len(sel):
        return labf.reshape(shape)
    order = sel[np.argsort(labf[sel], kind="stable")]
    counts = np.bincount(labf[sel], minlength=len(mean))
    starts = np.concatenate([[0], np.cumsum(counts)])
    Pf = np.asarray(P).reshape(-1, 3)
    for i in range(min(len(mean), len(counts))):
        if counts[i] < 10:
            continue
        ids = order[starts[i]:starts[i + 1]]
        Q = Pf[ids].astype(np.float64)
        cq = np.median(Q, axis=0)
        off = np.abs((Q - cq) @ mean[i])
        lim = max(5.0 * float(np.median(off)), 1e-5)
        labf[ids[off > lim * 4.0]] = -1
    return labf.reshape(shape)


def surfaces(scene=None):
    """(labels, sizes) of the surfaces from the Octane geometry (cached per
    image buffer) or (None, None)."""
    import numpy as np
    from qkCore import refsurf as RS
    if getattr(_GB, "exr", None) is None and scene is not None:
        try:
            _small_exr(scene)                                # 0.40.9: small models
        except Exception as e:
            SC.log("Surfaces (small model): %s" % e)
    ex = getattr(_GB, "exr", None)
    if ex is None:
        return None, None
    key = (_GB.key, id(ex["N"]))
    if _SEG.get("key") != key:
        import time as _t
        t0 = _t.time()
        N = ex["N"].astype(np.float64)
        ok = ex["ok"]
        He, We = ok.shape
        k = max(1, int(round(max(He, We) / float(SEG_SIDE))))
        if k > 1:
            # 0.40.6: resolution-independent -- segment at ~SEG_SIDE pixels,
            # then back to full resolution (keep only pixels near the surface
            # normal)
            Nc, okc = N[::k, ::k], ok[::k, ::k]
            Pc = ex["P"][::k, ::k].astype(np.float64)
            labc, sizes = RS.segment(Nc, okc, min_pixels=max(40, RS.MIN_PIXELS // (k * k) * 1),
                                     seed_deg=SEG_SEED_DEG, P=Pc)
            lab = np.repeat(np.repeat(labc, k, axis=0), k, axis=1)[:He, :We]
            if lab.shape != ok.shape:
                lab = np.pad(lab, ((0, He - lab.shape[0]), (0, We - lab.shape[1])), constant_values=-1)
            mean = _label_means(Nc, labc, len(sizes))
            valid = (lab >= 0) & ok
            dots = np.full(lab.shape, -1.0)
            dots[valid] = np.sum(N[valid] * mean[lab[valid]], axis=-1)
            lab = np.where(valid & (dots > np.cos(np.radians(SEG_SEED_DEG + 2.0))), lab, -1).astype(np.int32)
            # full resolution: discard pixels that are not on the plane of their
            # surface (depth jump within a coarse pixel)
            lab = _refine_planes(lab, ex["P"], mean)
            sizes = np.bincount(lab[lab >= 0], minlength=len(sizes)).astype(np.int64)
            sizes = np.bincount(lab[lab >= 0], minlength=len(sizes)).astype(np.int64)
        else:
            lab, sizes = RS.segment(N, ok, seed_deg=SEG_SEED_DEG, P=ex["P"].astype(np.float64))
        _SEG.clear()
        _SEG.update(key=key, lab=lab, sizes=sizes, lines={}, srf={})
        SC.log("Surfaces: %d (%.0f %% of the product) in %.2f s" % (
            len(sizes), 100.0 * (lab >= 0).sum() / max(1, ex["ok"].sum()), _t.time() - t0))
    return _SEG["lab"], _SEG["sizes"]


def surface_at(scene, px, py, cr=None):
    """Number of the surface at the kit pixel, or -1."""
    lab, _s = surfaces(scene)
    if lab is None:
        return -1
    cr = cr or camera_rays(scene)
    He, We = lab.shape
    ex_, ey_ = int((px + 0.5) * We / cr[6]), int((py + 0.5) * He / cr[7])
    if 0 <= ex_ < We and 0 <= ey_ < He:
        return int(lab[ey_, ex_])
    return -1


def surface_outline(scene, lid, cr=None):
    """Outline of surface lid as polylines in kit pixels (cached)."""
    import numpy as np
    from qkCore import contour as CT
    lab, _s = surfaces(scene)
    if lab is None or lid < 0:
        return []
    if lid in _SEG["lines"]:
        return _SEG["lines"][lid]
    cr = cr or camera_rays(scene)
    He, We = lab.shape
    m = np.pad((lab == lid).astype(np.float64), 1)
    kx, ky = cr[6] / We, cr[7] / He
    lines = [_chaikin([((c - 1 + 0.5) * kx - 0.5, (r - 1 + 0.5) * ky - 0.5) for c, r in ln], 2)
             for ln in CT.iso_lines(m, 0.5) if len(ln) > 3]
    _SEG["lines"][lid] = lines
    return lines


def surface_plane(scene, lid, cr=None):
    """Reference surface (plane) of surface lid, or None (curved/too small)."""
    import numpy as np
    from qkCore import refsurf as RS
    lab, _s = surfaces(scene)
    if lab is None or lid < 0:
        return None
    if lid not in _SEG["srf"]:
        cr = cr or camera_rays(scene)
        ex = _GB.exr
        m = lab == lid
        srf = RS.surface_from_mask(ex["P"].astype(np.float64), m, cr[0])
        if srf is not None:
            srf["e1"], srf["e2"] = RS.plane_basis(ex["P"][m].astype(np.float64), srf["n"])
            P = ex["P"][m].astype(np.float64) - srf["c"]
            t1, t2 = P @ srf["e1"], P @ srf["e2"]
            srf["t"] = (float(t1.min()), float(t1.max()), float(t2.min()), float(t2.max()))
        _SEG["srf"][lid] = srf
    return _SEG["srf"][lid]


def scrim_quad(scene, pa, pb=None, cr=None):
    """(lid, srf, quad): rectangle on the surface under pa (kit pixels).
    pb: second corner (drag); otherwise default size around pa."""
    import numpy as np
    from qkCore import refsurf as RS
    cr = cr or camera_rays(scene)
    lid = surface_at(scene, pa[0], pa[1], cr)
    if lid < 0:
        raise RuntimeError("No surface there (only details or backdrop).")
    srf = surface_plane(scene, lid, cr)
    if srf is None:
        raise RuntimeError("This surface is curved – Scrims currently need flat surfaces.")
    ha = _ref_point(scene, srf, pa[0], pa[1], cr)
    if ha is None:
        raise RuntimeError("The surface is not visible from here.")
    A = np.asarray(ha[0])
    c, e1, e2 = np.asarray(srf["c"]), srf["e1"], srf["e2"]
    if pb is not None:
        hb = _ref_point(scene, srf, pb[0], pb[1], cr)
        if hb is None:
            raise RuntimeError("The end point is not on the plane of the surface.")
        B = np.asarray(hb[0])
    else:
        lo1, hi1, lo2, hi2 = srf["t"]
        a, b = (A - c) @ e1, (A - c) @ e2
        w1, w2 = SCRIM_DEFAULT * (hi1 - lo1), SCRIM_DEFAULT * (hi2 - lo2)
        a = min(max(a, lo1 + 0.5 * w1), hi1 - 0.5 * w1)       # keep on the surface
        b = min(max(b, lo2 + 0.5 * w2), hi2 - 0.5 * w2)
        A = c + (a - 0.5 * w1) * e1 + (b - 0.5 * w2) * e2
        B = c + (a + 0.5 * w1) * e1 + (b + 0.5 * w2) * e2
    quad = RS.rect_on_plane(A, B, c, srf["n"], e1, e2)
    return lid, srf, quad


def scrim_preview(scene, pa, pb=None):
    """Quad (kit pixels) of the Scrim that pa(/pb) would create, or None."""
    try:
        cr = camera_rays(scene)
        _lid, _srf, quad = scrim_quad(scene, pa, pb, cr)
        pts = [project(scene, tuple(q), cr) for q in quad]
        if any(q is None for q in pts):
            return None
        return pts + [pts[0]]
    except Exception:
        return None


def _scrim_clear(eye, srf, n, quad, sol):
    """0.51.4: if the Scrim card sticks into the model, move it out until it
    is free -- re-solve there so the reflection stays the rectangle."""
    from qkCore import clearance as CLR
    from qkCore import refsurf as RS
    scene = modo.Scene()
    boxes = _clear_boxes(scene, eye)
    if not boxes:
        return sol
    solid = _solid_test(scene)                          # 0.54.1
    for _i in range(4):
        D, X, Y = MK.frame(sol["az"], sol["el"], sol.get("rotation", 0.0))
        room = _sphere_room(scene, sol["pivot"], D)
        d = CLR.min_distance(sol["pivot"], D, X, Y, sol["size"], sol.get("stretch", 1.0), boxes, sol["dist"],
                             d_max=CLR.D_MAX if room is None else max(room, sol["dist"]), solid=solid)
        if d is None or d <= sol["dist"] * 1.001:
            return sol
        new = RS.solve_scrim(eye, srf["c"], n, quad, d, MK.frame, PL.az_el_from_dir)
        if new is None or new["size"] > 170.0:
            return sol
        SC.log("Scrim: %.2f m instead of %.2f m, so it does not cut into the model" % (d, sol["dist"]))
        sol = new
    return sol


def scrim_apply(scene, pa, pb=None):
    """Create a new Scrim (softbox) whose reflection is the rectangle on the
    surface. Returns the rig."""
    import numpy as np
    from qkCore import refsurf as RS
    cr = camera_rays(scene)
    eye = cr[0]
    lid, srf, quad = scrim_quad(scene, pa, pb, cr)
    C, Rc = SC.canvas_frame(scene)
    mid = quad.mean(axis=0)
    V = mid - np.asarray(eye)
    V /= np.linalg.norm(V)
    n = np.asarray(srf["n"])
    R0 = V - 2.0 * (V @ n) * n
    dist = min(AL.default_distance(tuple(mid), tuple(R0), C, Rc), GRAD_DIST * Rc)
    sol = RS.solve_scrim(eye, srf["c"], n, quad, dist, MK.frame, PL.az_el_from_dir)
    if sol is None:
        raise RuntimeError("No Scrim can be computed for this spot (viewing angle too flat).")
    if sol["size"] > 170.0:
        raise RuntimeError("The Scrim would be too large – please drag a smaller rectangle.")
    sol = _scrim_clear(eye, srf, n, quad, sol)                 # 0.51.4: not into the model
    sol["type"] = "softbox"
    rig = apply_brush_light(scene, "glanz", sol, None)
    SC.set_chan_soft(rig, "slSpotMix", 0.0)                # step 2: lamps come afterwards
    try:
        SC.pin_at(scene, rig, sol["pivot"], tuple(float(v) for v in n))   # plane normal
    except Exception as e:
        SC.log("Pin Scrim: %s" % e)
    if SC.is_area_rig(rig) and SC.target_on(rig):
        SC.disable_target(scene, rig)
    try:
        _e, card_now = _card_for(scene, rig, tuple(eye))
        _set_scrim_plane(rig, srf["c"], n, srf["e1"], eye, quad, card_now)
    except Exception as e:
        SC.log("Store Scrim: %s" % e)
    SC.run("select.item {%s} set" % rig.id)
    SC.log("Scrim on surface %d: size %.1f deg, stretch %.2f, distance %.2f m"
           % (lid, sol["size"], sol["stretch"], sol["dist"]))
    return rig



# ---------------------------------------------------------------- 0.39.3
# Scrim as a rectangle on its plane: display and edit, independent
# of geometry details and also beyond the surface.

TAG_SCRIMPLANE = "QKSP"     # 0.43.2: read only now; the plane is in the model tag (SC.scrim_plane_data)
SCRIM_MIN_REL = 0.01        # smallest edge relative to the light distance


def _set_scrim_plane(rig, c, n, e1, eye=None, quad=None, card=None):
    """Remember the plane; with quad/card also the intended rectangle (the light
    covers it, its reflection is slightly larger in perspective). The
    rectangle holds as long as the light is unchanged (card)."""
    import json
    import numpy as np
    c, n, e1 = (np.asarray(v, float) for v in (c, n, e1))
    d = {"c": [float(v) for v in c], "n": [float(v) for v in n], "e1": [float(v) for v in e1]}
    if quad is not None and card is not None and eye is not None:
        if n @ (np.asarray(eye, float) - c) < 0:
            n = -n
        e1 = e1 - (e1 @ n) * n
        e1 /= np.linalg.norm(e1)
        e2 = np.cross(n, e1)
        Q = np.asarray(quad, float)
        o = Q.mean(axis=0)
        u, v = (Q - o) @ e1, (Q - o) @ e2
        d.update({"o": [float(x) for x in o], "rect": [float(u.min()), float(u.max()), float(v.min()), float(v.max())],
                  "card": _card_sig(card)})
    SC.set_scrim_plane_data(rig, d)


def _card_sig(card):
    return [float(x) for x in tuple(card["centre"]) + tuple(card["X"]) + (card["hw"], card["hh"])]


def scrim_plane(scene, rig, cr=None):
    """Stored Scrim data (dict c, n, e1 [, o, rect, card]) or from the
    reference surface (c, n); None without plane."""
    import json
    import numpy as np
    d = SC.scrim_plane_data(rig)
    if d is not None and d.get("e1") is not None:
        try:
            d["c"], d["n"], d["e1"] = (np.asarray(d[k], float) for k in ("c", "n", "e1"))
            return d
        except Exception:
            pass
    srf = ref_surface(scene, rig, cr)
    if srf is None or srf.get("kind") != "plane":
        return None
    return {"c": np.asarray(srf["c"], float), "n": np.asarray(srf["n"], float), "e1": None}


def scrim_geom(scene, rig, cr=None):
    """Reflection of the light on its plane as a rectangle: dict c, n, e1, e2,
    o, rect (u0, u1, v0, v1), dist -- or None (no area light/no plane)."""
    import numpy as np
    from qkCore import refsurf as RS
    if not SC.is_area_rig(rig):
        return None
    cr = cr or camera_rays(scene)
    pl = scrim_plane(scene, rig, cr)
    if pl is None:
        return None
    c, n, e1s = pl["c"], pl["n"], pl["e1"]
    eye = np.asarray(cr[0], float)
    if n @ (eye - c) < 0:
        n = -n
    _eff, card = _card_for(scene, rig, tuple(cr[0]))
    dist = SC._f(rig, "slDistance", 1.0)
    if pl.get("rect") and e1s is not None and \
            np.allclose(pl.get("card"), _card_sig(card), rtol=1e-4, atol=1e-6 * max(dist, 1e-3)):
        e1 = e1s - (e1s @ n) * n                  # light unchanged: intended rectangle
        e1 /= np.linalg.norm(e1)
        return {"c": c, "n": n, "e1": e1, "e2": np.cross(n, e1), "o": np.asarray(pl["o"], float),
                "rect": list(pl["rect"]), "dist": dist}
    Q = RS.card_reflection_quad(eye, c, n, card)   # otherwise: the real reflection
    if Q is None:
        return None
    e1 = Q[1] - Q[0] if e1s is None else e1s
    e1 = e1 - (e1 @ n) * n
    e1 /= np.linalg.norm(e1)
    if e1s is not None and abs((Q[1] - Q[0]) @ e1) < abs((Q[3] - Q[0]) @ e1):
        e1 = np.cross(n, e1)                      # long axis like the light
    e2 = np.cross(n, e1)
    o = Q.mean(axis=0)
    u, v = (Q - o) @ e1, (Q - o) @ e2
    return {"c": c, "n": n, "e1": e1, "e2": e2, "o": o,
            "rect": [float(u.min()), float(u.max()), float(v.min()), float(v.max())],
            "dist": dist}


def _rect_world(g, rect):
    import numpy as np
    u0, u1, v0, v1 = rect
    o, e1, e2 = g["o"], g["e1"], g["e2"]
    return np.array([o + u0 * e1 + v0 * e2, o + u1 * e1 + v0 * e2,
                     o + u1 * e1 + v1 * e2, o + u0 * e1 + v1 * e2])


def scrim_pixels(scene, rig, cr=None):
    """Scrim rectangle in kit pixels: dict corners (4), edges (4 edge
    midpoints: u0, u1, v0, v1), centre -- or None."""
    cr = cr or camera_rays(scene)
    g = scrim_geom(scene, rig, cr)
    if g is None:
        return None
    W = _rect_world(g, g["rect"])
    cs = [project(scene, tuple(float(x) for x in P), cr) for P in W]
    if any(q is None for q in cs):
        return None
    mid = lambda a, b: ((a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5)
    # edges: u0 = corners 3-0, u1 = 1-2, v0 = 0-1, v1 = 2-3
    edges = {"u0": mid(cs[3], cs[0]), "u1": mid(cs[1], cs[2]),
             "v0": mid(cs[0], cs[1]), "v1": mid(cs[2], cs[3])}
    cen = project(scene, tuple(float(x) for x in W.mean(axis=0)), cr)
    return {"corners": [tuple(q) for q in cs], "edges": edges, "centre": cen}


def scrim_rect_edit(rect, what, du, dv, mn):
    """New rectangle after dragging by (du, dv) in plane coordinates.
    what: move | u0 | u1 | v0 | v1 | c0..c3 (corners 0=(u0,v0) 1=(u1,v0)
    2=(u1,v1) 3=(u0,v1)). opposite edges stay put; edge >= mn."""
    u0, u1, v0, v1 = rect
    if what == "move":
        return [u0 + du, u1 + du, v0 + dv, v1 + dv]
    parts = {"c0": ("u0", "v0"), "c1": ("u1", "v0"), "c2": ("u1", "v1"), "c3": ("u0", "v1")}.get(what, (what,))
    for k in parts:
        if k == "u0":
            u0 = min(u0 + du, u1 - mn)
        elif k == "u1":
            u1 = max(u1 + du, u0 + mn)
        elif k == "v0":
            v0 = min(v0 + dv, v1 - mn)
        elif k == "v1":
            v1 = max(v1 + dv, v0 + mn)
    return [u0, u1, v0, v1]


def _lamp_anchors(scene, rig, cr):
    """0.41.5: world points of the lamps on the Scrim plane (for 'lamps stay')."""
    import numpy as np
    sc = _scrim_card(scene, rig, cr)
    if sc is None or not SC.has_lamps(rig):
        return None
    g, card, Ev = sc
    C = np.asarray(card["centre"], float)
    X, Y = np.asarray(card["X"], float), np.asarray(card["Y"], float)
    out = []
    for i, sp in enumerate(spots_list(SC.spot_params_of(scene, rig))):
        K = C + sp["x"] * card["hw"] * X + sp["y"] * card["hh"] * Y
        den = (K - Ev) @ g["n"]
        if abs(den) < 1e-12:
            return None
        out.append((i, Ev + (K - Ev) * (((g["c"] - Ev) @ g["n"]) / den), sp["size"]))
    return out, (card["hw"], card["hh"])


def _lamps_back(scene, rig, cr, anchors):
    """Put lamps back on their world points after moving the light."""
    import numpy as np
    pts, (hw0, hh0) = anchors
    sc = _scrim_card(scene, rig, cr)
    if sc is None:
        return
    g, card, Ev = sc
    C = np.asarray(card["centre"], float)
    D = np.asarray(card["D"], float)
    X, Y = np.asarray(card["X"], float), np.asarray(card["Y"], float)
    k = math.sqrt(max(hw0 * hh0, 1e-12) / max(card["hw"] * card["hh"], 1e-12))
    for i, Q, size in pts:
        d = np.asarray(Q) - Ev
        den = d @ D
        if abs(den) < 1e-12:
            continue
        H = Ev + d * (((C - Ev) @ D) / den)
        x = float((H - C) @ X / max(card["hw"], 1e-9))
        y = float((H - C) @ Y / max(card["hh"], 1e-9))
        SC.spot_edit(scene, rig, i, {"x": max(-1.5, min(1.5, x)), "y": max(-1.5, min(1.5, y)),
                                     "size": max(0.03, min(3.0, size * k))})


def scrim_edit(scene, rig, what, pa, pb, apply=True, keep_lamps=False):
    """Edit Scrim: drag handle what from pixel pa to pb. The light
    is recomputed so that its reflection is exactly the new rectangle
    (distance stays). apply=False: only the new corners (pixels) for the
    preview. Returns the corners (pixels)."""
    import numpy as np
    from qkCore import refsurf as RS
    cr = camera_rays(scene)
    g = scrim_geom(scene, rig, cr)
    if g is None:
        raise RuntimeError("This light has no Scrim plane.")
    srf = {"c": g["c"], "n": g["n"]}
    ha = _ref_point(scene, srf, pa[0], pa[1], cr)
    hb = _ref_point(scene, srf, pb[0], pb[1], cr)
    if ha is None or hb is None:
        raise RuntimeError("The Scrim plane is not visible there.")
    d = np.asarray(hb[0]) - np.asarray(ha[0])
    rect = scrim_rect_edit(g["rect"], what, float(d @ g["e1"]), float(d @ g["e2"]),
                           SCRIM_MIN_REL * g["dist"])
    quad = _rect_world(g, rect)
    pix = [project(scene, tuple(float(x) for x in P), cr) for P in quad]
    if not apply:
        return pix
    anchors = _lamp_anchors(scene, rig, cr) if keep_lamps else None
    sol = RS.solve_scrim(cr[0], g["c"], g["n"], quad, g["dist"], MK.frame, PL.az_el_from_dir)
    if sol is None:
        raise RuntimeError("The Scrim cannot be computed like this (viewing angle too flat).")
    if sol["size"] > 170.0:
        raise RuntimeError("The Scrim would be too large for this distance.")
    sol["type"] = "softbox"
    apply_brush_light(scene, "glanz", sol, rig)
    try:
        SC.pin_at(scene, rig, sol["pivot"], tuple(float(v) for v in g["n"]))
    except Exception as e:
        SC.log("Pin Scrim: %s" % e)
    try:
        _e, card_now = _card_for(scene, rig, tuple(cr[0]))
        _set_scrim_plane(rig, g["c"], g["n"], g["e1"], cr[0], quad, card_now)
    except Exception as e:
        SC.log("Store Scrim: %s" % e)
    if anchors:
        try:
            _lamps_back(scene, rig, cr, anchors)                 # 0.41.5: lamps stay
            SC.push_scrim(scene, rig)
        except Exception as e:
            SC.log("Keep lamps: %s" % e)
    return pix


def scrim_distance(scene, rig, factor):
    """0.40: light distance times factor -- the reflection (the intended
    rectangle) stays the same, the light gets larger/smaller."""
    from qkCore import refsurf as RS
    cr = camera_rays(scene)
    g = scrim_geom(scene, rig, cr)
    if g is None:
        raise RuntimeError("This light has no Scrim plane.")
    dist = max(0.02, min(50.0, g["dist"] * float(factor)))
    quad = _rect_world(g, g["rect"])
    sol = RS.solve_scrim(cr[0], g["c"], g["n"], quad, dist, MK.frame, PL.az_el_from_dir)
    if sol is None:
        raise RuntimeError("The Scrim cannot be computed like this.")
    if sol["size"] > 170.0:
        raise RuntimeError("Cannot go closer: the Scrim would be too large.")
    sol["type"] = "softbox"
    apply_brush_light(scene, "glanz", sol, rig)
    try:
        SC.pin_at(scene, rig, sol["pivot"], tuple(float(v) for v in g["n"]))
    except Exception as e:
        SC.log("Pin Scrim: %s" % e)
    try:
        _e, card_now = _card_for(scene, rig, tuple(cr[0]))
        _set_scrim_plane(rig, g["c"], g["n"], g["e1"], cr[0], quad, card_now)
    except Exception as e:
        SC.log("Store Scrim: %s" % e)
    return dist


DIST_STEP = 1.12            # distance per notch (like qkCore.gestures.DIST_FACTOR)


def tune_distance(scene, rig, k):
    """studio.octaneTune what:dist (wheel, info line, Light Studio): distance
    times DIST_STEP ** -k (k > 0 = closer). Returns the kind.
    0.44.3.11 (Leonard's hand test): in Target mode the distance from
    light to target counts -- until then the wheel only set slDistance, which in Target
    has no effect (the light stayed put, slDistance ran down to 0.24 m)."""
    f = DIST_STEP ** (-float(k))
    keep = None
    if not SC.has_scrim_plane(rig) and oval_of(rig) is None:
        try:
            keep = _lamps_keep_begin(scene, rig)            # 0.51.4: lamps stay in the reflection
        except Exception as e:
            SC.log("Lamps (keep): %s" % e)
    try:
        return _tune_distance(scene, rig, f, k)
    finally:
        if keep is not None:
            try:
                _lamps_keep_end(scene, rig, keep)
            except Exception as e:
                SC.log("Lamps (keep): %s" % e)


def _tune_distance(scene, rig, f, k):
    if SC.place_mode(rig) == "free":        # 0.44.3: free light towards the reference point
        import studio_build as B
        B.free_dist(scene, rig, f)
        return "free"
    ovl = oval_of(rig)
    if ovl is not None:
        apply_oval(scene, rig, oval_update(scene, ovl, "dist", steps=-float(k)))
        return "oval"
    if SC.has_scrim_plane(rig):
        scrim_distance(scene, rig, f)
        return "scrim"
    if SC.target_on(rig):
        aim = SC.target_aim(scene, rig)
        if aim is not None:
            SC.target_edit(scene, rig, dist=max(0.02, min(50.0, float(aim[2]) * f)))
            return "target"
    want = max(0.02, min(50.0, SC._f(rig, "slDistance", 1.0) * f))
    SC.set_chan_soft(rig, "slDistance", want)
    try:
        keep_clear(scene, rig)                       # 0.51.4: closer only up to the model
    except Exception as e:
        SC.log("Keep clear: %s" % e)
    return "orbit"


# 0.44.3.9 (Leonard chose variant A): a light without its own Scrim plane
# counts as a Scrim in the Scrim tool only if its rectangle (reflection on the
# plane of the reference surface) lies mostly on this flat surface. On
# curves the "plane" is a narrow strip (normal +-5 degrees), the
# rectangle however nearly the whole image (self-test: softbox on the bottle).
SCRIM_VIRTUAL_MIN = 0.5
SCRIM_COVER_N = 7            # n x n grid in the rectangle


def scrim_coverage(scene, rig, cr=None, g=None):
    """Fraction (0..1) of the light's Scrim rectangle that lies on its flat
    reference surface (image buffer mask), or None without surface."""
    import numpy as np
    from qkCore import refsurf as RS
    cr = cr or camera_rays(scene)
    srf = ref_surface(scene, rig, cr)
    if srf is None or srf.get("mask") is None:
        return None
    g = g or scrim_geom(scene, rig, cr)
    if g is None:
        return None
    pts = RS.quad_grid(_rect_world(g, g["rect"]), SCRIM_COVER_N)
    He, We = srf["mask"].shape
    W, H = cr[6], cr[7]
    ex, ey, n = [], [], len(pts)
    for P in pts:
        q = project(scene, tuple(float(x) for x in P), cr)
        if q is None:
            continue
        ex.append((q[0] + 0.5) * We / W - 0.5)
        ey.append((q[1] + 0.5) * He / H - 0.5)
    if not ex:
        return 0.0
    return float(np.count_nonzero(RS.in_mask(srf["mask"], np.array(ex), np.array(ey)))) / float(n)


def scrims_overlay(scene, cr=None):
    """All Scrims (area lights with plane) as rectangles in kit pixels."""
    cr = cr or camera_rays(scene)
    sel = set(it.id for it in scene.selected)
    out = []
    for rig in SC.all_rigs(scene):
        try:
            if paint_vis(rig) == "hide" or not SC.is_area_rig(rig):
                continue
            own = SC.has_scrim_plane(rig)
            if not own and _GB.key is None:
                continue
            if not own:                                            # 0.44.3.9
                cov = scrim_coverage(scene, rig, cr)
                if cov is None or cov < SCRIM_VIRTUAL_MIN:
                    continue
            px = scrim_pixels(scene, rig, cr)
            if px is None:
                continue
            px.update({"id": rig.id, "name": rig.name, "rgb": _rig_rgb(rig), "vis": paint_vis(rig),
                       "sel": rig.id in sel})
            try:                                                   # 0.39.4: lamps
                px["lamps"] = scrim_lamps(scene, rig, cr) if px["sel"] else []
            except Exception as e:
                px["lamps"] = []
                SC.log("Lamps %s: %s" % (rig.name, e))
            try:                                                   # 0.40.1: Flags
                px["flags"] = scrim_flags(scene, rig, cr) if px["sel"] else []
            except Exception as e:
                px["flags"] = []
                SC.log("Flags %s: %s" % (rig.name, e))
            out.append(px)
        except Exception as e:
            SC.log("Scrim rectangle %s: %s" % (rig.name, e))
    out.sort(key=lambda q: q["sel"])
    return out



# ---------------------------------------------------------------- 0.39.4
# Lamps on the Scrim: the spots of the area light, shown and operated in the
# Scrim rectangle (via the Scrim plane, not via the geometry -- so it also
# works beside the object).

LAMP_RING = 32


def _scrim_card(scene, rig, cr):
    """(g, card, Ev) or None."""
    import numpy as np
    from qkCore import refsurf as RS
    g = scrim_geom(scene, rig, cr)
    if g is None:
        return None
    _eff, card = _card_for(scene, rig, tuple(cr[0]))
    Ev = RS.mirror_point(np.asarray(cr[0], float), g["c"], g["n"])
    return g, card, Ev


def scrim_card_xy(scene, rig, px, py, cr=None, sc=None):
    """Card coordinates (x, y; edge = 1) of the Scrim point at the pixel, or None."""
    import numpy as np
    cr = cr or camera_rays(scene)
    sc = sc or _scrim_card(scene, rig, cr)
    if sc is None:
        return None
    g, card, Ev = sc
    h = _ref_point(scene, {"c": g["c"], "n": g["n"]}, px, py, cr)
    if h is None:
        return None
    d = np.asarray(h[0]) - Ev
    D = np.asarray(card["D"], float)
    C = np.asarray(card["centre"], float)
    den = d @ D
    if abs(den) < 1e-12:
        return None
    H = Ev + d * (((C - Ev) @ D) / den)
    return (float((H - C) @ np.asarray(card["X"], float) / max(card["hw"], 1e-9)),
            float((H - C) @ np.asarray(card["Y"], float) / max(card["hh"], 1e-9)))


def _card_pix(scene, sc, xy, cr):
    """Card points -> pixels (via the reflection on the Scrim plane)."""
    import numpy as np
    g, card, Ev = sc
    C = np.asarray(card["centre"], float)
    X, Y = np.asarray(card["X"], float), np.asarray(card["Y"], float)
    out = []
    for x, y in xy:
        K = C + x * card["hw"] * X + y * card["hh"] * Y
        den = (K - Ev) @ g["n"]
        if abs(den) < 1e-12:
            out.append(None)
            continue
        Q = Ev + (K - Ev) * (((g["c"] - Ev) @ g["n"]) / den)
        out.append(project(scene, tuple(float(v) for v in Q), cr))
    return out


def scrim_lamps(scene, rig, cr=None):
    """Lamps (spots) of the Scrim in kit pixels: list of dict idx, centre,
    ring (50 %), outer (10 %), x, y, size, soft, gain. Empty without lamps."""
    import math as _m
    cr = cr or camera_rays(scene)
    lamps = lamp_list(scene, rig)
    if not lamps:
        return []
    sc = _scrim_card(scene, rig, cr)
    if sc is None:
        return []
    out = []
    for i, sp in enumerate(lamps):
        gain = _lamp_gain(rig, i)
        r1, r2 = sp["size"], sp["size"] * sp["soft"]
        # 0.44.4.7: count ring and rim separately -- the lines of the linear
        # lamp have a varying number of points depending on position (until 0.44.4.6
        # fixed LAMP_RING + 1)
        ring0, outer0 = lamp_outline(sp, r1), lamp_outline(sp, r2)
        pts = _card_pix(scene, sc, [(sp["x"], sp["y"])] + ring0 + outer0, cr)
        if pts[0] is None:
            continue
        n = len(ring0)
        # 0.40.7: direction handle (as for the spot): tilt/side of the spotlight
        tp = _card_pix(scene, sc, [_tilt_point(sp)], cr)[0]
        parts = {}
        if float(sp.get("shape", 0.0) or 0.0) >= 1.5:     # 0.44.4.7: two lines per line
            for key, r in (("ring_parts", r1), ("outer_parts", r2)):
                parts[key] = [[tuple(q) for q in _card_pix(scene, sc, ln, cr) if q is not None]
                              for ln in lamp_outline_parts(sp, r)]
        d = {"idx": i, "centre": tuple(pts[0]),
             "ring": [tuple(q) for q in pts[1:1 + n] if q is not None],
             "outer": [tuple(q) for q in pts[1 + n:] if q is not None],
             "tiltp": tuple(tp) if tp is not None else None,
             "tilt": sp["tilt"], "dir": sp["dir"],
             "x": sp["x"], "y": sp["y"], "size": sp["size"], "soft": sp["soft"], "gain": gain,
             "shape": sp.get("shape", 0.0)}
        d.update(parts)
        out.append(d)
    return out


def scrim_lamp_op(scene, rig, op, idx=0, pa=None, pb=None, v=1.0):
    """Lamp on the Scrim: add (at pa), move (pa -> pb), size (rim to pb),
    soft (times v), gain (times v), setgain (= v), remove. Returns the lamp index."""
    import math as _m
    cr = camera_rays(scene)
    sc = _scrim_card(scene, rig, cr)
    if sc is None:
        raise RuntimeError("This light has no Scrim plane.")
    sps = lamp_list(scene, rig)
    if op == "grad":
        # 0.40.7: drag out gradient -- bright at pa, darker towards pb.
        # 0.44.2: as a linear lamp (full up to pa, ~2 % at pb)
        a = scrim_card_xy(scene, rig, pa[0], pa[1], cr, sc)
        b = scrim_card_xy(scene, rig, pb[0], pb[1], cr, sc)
        if a is None or b is None:
            raise RuntimeError("The Scrim plane is not visible there.")
        from qkCore import place as _PC
        vals = _PC.linear_lamp(a, b)
        if not sps:
            idx = SC.spot_first(scene, rig, vals)
        else:
            idx = SC.spot_add(rig, a[0], a[1])
            SC.spot_edit(scene, rig, idx, vals)
    elif op == "add":
        xy = scrim_card_xy(scene, rig, pa[0], pa[1], cr, sc)
        if xy is None:
            raise RuntimeError("The Scrim plane is not visible there.")
        if not sps:
            idx = SC.spot_first(scene, rig, {"x": xy[0], "y": xy[1], "size": 0.5, "soft": 2.0, "gain": 1.0})
        else:
            idx = SC.spot_add(rig, xy[0], xy[1])
            SC.spot_edit(scene, rig, idx, {"size": 0.5, "soft": 2.0})
    elif not 0 <= idx < len(sps):
        raise RuntimeError("This lamp does not exist.")
    elif op == "move":
        a = scrim_card_xy(scene, rig, pa[0], pa[1], cr, sc)
        b = scrim_card_xy(scene, rig, pb[0], pb[1], cr, sc)
        if a is None or b is None:
            raise RuntimeError("The Scrim plane is not visible there.")
        sp = sps[idx]
        SC.spot_edit(scene, rig, idx, {"x": sp["x"] + b[0] - a[0], "y": sp["y"] + b[1] - a[1]})
    elif op == "size":
        b = scrim_card_xy(scene, rig, pb[0], pb[1], cr, sc)
        if b is None:
            raise RuntimeError("The Scrim plane is not visible there.")
        sp = sps[idx]
        SC.spot_edit(scene, rig, idx, {"size": max(0.05, lamp_reach(sp, b[0], b[1]))})
    elif op == "soft":
        SC.spot_edit(scene, rig, idx, {"soft": sps[idx]["soft"] * v})
    elif op == "gain":
        g0 = _lamp_gain(rig, idx)
        if g0 <= 0.0 and v > 1.0:
            g0 = 1.0 / 16.0                             # off -> turn up from -4 EV
        SC.spot_edit(scene, rig, idx, {"gain": g0 * v})
    elif op == "softto":                                # 0.40: outer circle to pb
        bq = scrim_card_xy(scene, rig, pb[0], pb[1], cr, sc)
        if bq is None:
            raise RuntimeError("The Scrim plane is not visible there.")
        sp = sps[idx]
        SC.spot_edit(scene, rig, idx, {"soft": lamp_reach(sp, bq[0], bq[1]) / max(sp["size"], 1e-3)})
    elif op == "tiltto":                                # 0.40.7: direction handle to pb
        bq = scrim_card_xy(scene, rig, pb[0], pb[1], cr, sc)
        if bq is None:
            raise RuntimeError("The Scrim plane is not visible there.")
        sp = sps[idx]
        dx, dy = bq[0] - sp["x"], bq[1] - sp["y"]
        d = _m.hypot(dx, dy)
        t = 0.0 if d < TILT_BASE * 0.6 else min(TILT_MAX, max(0.0, (d - TILT_BASE) / TILT_SPAN * TILT_MAX))
        if float(sp.get("shape", 0.0) or 0.0) >= 0.5:  # 0.44.2: linear = direction only
            SC.spot_edit(scene, rig, idx, {"dir": _m.degrees(_m.atan2(dy, dx))})
        else:
            SC.spot_edit(scene, rig, idx, {"tilt": t, "dir": _m.degrees(_m.atan2(dy, dx))})
    elif op == "setgain":                               # 0.39.5: absolute
        SC.spot_edit(scene, rig, idx, {"gain": max(0.0, float(v))})
    elif op == "remove":
        SC.spot_remove(rig, idx)                        # 0.43.2: every lamp alike; without lamps uniform
        idx = -1
    else:
        raise RuntimeError("Unknown lamp action %s" % op)
    if SC.is_area_rig(rig):
        SC.push_scrim(scene, rig)
    return idx



# ---------------------------------------------------------------- 0.40.1
# Flags per light: dark spots on the card of exactly this Scrim
# (black card in front of the light). Shown and operated like the lamps.


def scrim_flags(scene, rig, cr=None):
    """Flags of the Scrim in kit pixels: dict idx, centre, ring (size),
    outer (size*soft), x, y, size, soft, dens."""
    import math as _m
    fl = SC.extra_flags(rig)
    if not fl:
        return []
    cr = cr or camera_rays(scene)
    sc = _scrim_card(scene, rig, cr)
    if sc is None:
        return []
    out = []
    a = [2.0 * _m.pi * k / LAMP_RING for k in range(LAMP_RING + 1)]
    for i, d in enumerate(fl):
        x, y = float(d.get("x", 0.0)), float(d.get("y", 0.0))
        r1 = float(d.get("size", 0.3))
        r2 = r1 * float(d.get("soft", 1.5))
        pts = _card_pix(scene, sc, [(x, y)] + [(x + r1 * _m.cos(t), y + r1 * _m.sin(t)) for t in a]
                        + [(x + r2 * _m.cos(t), y + r2 * _m.sin(t)) for t in a], cr)
        if pts[0] is None:
            continue
        n = LAMP_RING + 1
        out.append({"idx": i, "centre": tuple(pts[0]),
                    "ring": [tuple(q) for q in pts[1:1 + n] if q is not None],
                    "outer": [tuple(q) for q in pts[1 + n:] if q is not None],
                    "x": x, "y": y, "size": r1, "soft": float(d.get("soft", 1.5)),
                    "dens": float(d.get("dens", 1.0))})
    return out


def scrim_flag_op(scene, rig, op, idx=0, pa=None, pb=None, v=1.0):
    """Flag on the Scrim: add (at pa), move (pa -> pb), size (rim to pb),
    softto (outer rim to pb), dens (transmission times v), setdens (= v),
    sizemul / softmul (times v, 0.44.3), remove."""
    import math as _m
    cr = camera_rays(scene)
    sc = _scrim_card(scene, rig, cr)
    if sc is None:
        raise RuntimeError("This light has no Scrim plane.")
    fl = SC.extra_flags(rig)

    def at(p):
        q = scrim_card_xy(scene, rig, p[0], p[1], cr, sc)
        if q is None:
            raise RuntimeError("The Scrim plane is not visible there.")
        return q
    if op == "add":
        if len(fl) >= SC.MAX_FLAGS:
            raise RuntimeError("At most %d flags per light." % SC.MAX_FLAGS)
        x, y = at(pa)
        fl.append({"x": x, "y": y, "size": 0.3, "soft": 1.5, "dens": 1.0})
        idx = len(fl) - 1
    elif not 0 <= idx < len(fl):
        raise RuntimeError("This flag does not exist.")
    elif op == "move":
        a, b = at(pa), at(pb)
        fl[idx]["x"] = max(-1.5, min(1.5, fl[idx]["x"] + b[0] - a[0]))
        fl[idx]["y"] = max(-1.5, min(1.5, fl[idx]["y"] + b[1] - a[1]))
    elif op == "size":
        b = at(pb)
        fl[idx]["size"] = max(0.03, min(3.0, _m.hypot(b[0] - fl[idx]["x"], b[1] - fl[idx]["y"])))
    elif op == "softto":
        b = at(pb)
        r = _m.hypot(b[0] - fl[idx]["x"], b[1] - fl[idx]["y"])
        fl[idx]["soft"] = max(1.02, min(6.0, r / max(fl[idx]["size"], 1e-3)))
    elif op == "dens":
        d = float(fl[idx].get("dens", 1.0))
        fl[idx]["dens"] = max(0.0, min(1.0, 1.0 - (1.0 - d) * float(v)))
    elif op == "setdens":
        fl[idx]["dens"] = max(0.0, min(1.0, float(v)))
    elif op == "sizemul":                               # 0.44.3: Shift+wheel
        fl[idx]["size"] = max(0.03, min(3.0, float(fl[idx].get("size", 0.3)) * float(v)))
    elif op == "softmul":                               # 0.44.3: Cmd+wheel
        fl[idx]["soft"] = max(1.02, min(6.0, float(fl[idx].get("soft", 1.5)) * float(v)))
    elif op == "remove":
        del fl[idx]
        idx = -1
    else:
        raise RuntimeError("Unknown flag action %s" % op)
    SC.set_extra_flags(rig, fl)
    if SC.is_area_rig(rig):
        SC.push_scrim(scene, rig)
    return idx



# ---------------------------------------------------------------- 0.40.4
# Flags between light and product: black cards (mesh) that cast exactly
# the shadow of the selected light onto a rectangle on the product.
# Invisible to the camera, cast shadows. Geometry: qkCore.flagcard.

TAG_CARD = "QKFC"          # on the flag mesh: JSON light, o, n, e1, e2, rect, t
FLAG_PTAG = "QK_Flag"
CARD_DEFAULT_PX = 0.05     # click without drag: half edge = 5 % of image width


def _light_centre(scene, rig):
    """Centre of the light (world): area light = position of the area light,
    otherwise (sphere light) the point on the studio sphere in light direction."""
    import numpy as np
    if SC.is_area_rig(rig):
        lt = SC.area_light_for(scene, rig)
        if lt is not None:
            return np.asarray(SC._world_pos(lt), dtype=np.float64)
    D = light_dir(scene, rig)
    if D is None:
        return None
    C, R = SC.canvas_frame(scene)
    return np.asarray(C, dtype=np.float64) + np.asarray(D, dtype=np.float64) * R


def _flag_material(scene):
    """Mask QK_Flag with black Modo material (once). 0.40.4: deliberately
    NO Octane material via macro -- in fresh scenes that could open a
    modal Octane dialog ("Error creating channel modifier") and
    took long; Octane for Modo adopts Modo materials by itself.
    Created via the API (scene.addItem / addMaterial), without commands."""
    for it in scene.iterItems("mask"):
        try:
            if it.channel("ptag").get() == FLAG_PTAG:
                return it
        except Exception:
            continue
    mask = scene.addItem("mask", name="%s (Mask)" % FLAG_PTAG)
    mask.channel("ptag").set(FLAG_PTAG)
    try:
        mask.channel("ptyp").set("Material")
    except Exception:
        pass
    try:
        mask.setParent(scene.renderItem)
    except Exception as e:
        SC.log("Attach flag mask: %s" % e)
    SC.set_tag(mask, SC.TAG_ROLE, "flagmask")
    mat = scene.addMaterial(name="%s_Black" % FLAG_PTAG)
    mat.setParent(mask, index=0)
    for ch, v in (("diffAmt", 0.0), ("specAmt", 0.0), ("reflAmt", 0.0), ("subsAmt", 0.0),
                  ("tranAmt", 0.0), ("lumiAmt", 0.0), ("rough", 1.0)):
        SC.set_chan_soft(mat, ch, v)
    for c in ("diffCol.R", "diffCol.G", "diffCol.B", "specCol.R", "specCol.G", "specCol.B"):
        SC.set_chan_soft(mat, c, 0.0)
    SC.set_tag(mat, SC.TAG_ROLE, "flagmat")
    return mask


def _card_get(mesh):
    import json
    import numpy as np
    raw = SC.read_tag(mesh, TAG_CARD)
    if not raw:
        return None
    try:
        d = json.loads(raw)
    except Exception:
        return None
    for k in ("o", "n", "e1", "e2"):
        d[k] = np.asarray(d[k], dtype=np.float64)
    return d


def _card_put(mesh, d):
    import json

    def plain(v):                                 # 0.44.3.6: also lists of points (poly)
        if isinstance(v, str):
            return v
        if hasattr(v, "__len__"):
            return [plain(x) for x in v]
        return float(v) if isinstance(v, (int, float)) or hasattr(v, "item") else v
    q = {k: plain(v) for k, v in d.items()}
    SC.set_tag(mesh, TAG_CARD, json.dumps(q, separators=(",", ":")))


def _card_q(d):
    """Shadow outline of a flag (world points): polygon (0.44.3.6) or the
    four corners of the rectangle."""
    import numpy as np
    from qkCore import flagcard as FC
    if d.get("poly"):
        return np.asarray(d["poly"], dtype=np.float64)
    return FC.rect_corners(d["o"], d["e1"], d["e2"], d["rect"])


def _card_apply(scene, mesh, d):
    """Reset card corners from light + shadow outline."""
    from qkCore import flagcard as FC
    rig = scene.item(d["light"])
    L = _light_centre(scene, rig)
    if L is None:
        raise RuntimeError("No position available for this light.")
    Q = _card_q(d)
    K = FC.card(L, Q, d.get("t", 0.5))
    if K is None:
        raise RuntimeError("The flag card is not between light and product.")
    geo = mesh.geometry
    if len(geo.vertices) == 0:
        vs = [geo.vertices.new(tuple(float(c) for c in p)) for p in K]
        poly = geo.polygons.new(vs)
        try:
            poly.materialTag = FLAG_PTAG
        except Exception as e:
            SC.log("Flag material tag: %s" % e)
    elif len(geo.vertices) != len(K):
        raise RuntimeError("The flag card has %d corners, its shadow %d." % (len(geo.vertices), len(K)))
    else:
        for v, p in zip(geo.vertices, K):
            v.position = tuple(float(c) for c in p)
    geo.setMeshEdits()
    d["L"] = [float(c) for c in L]
    _card_put(mesh, d)
    return K


def flag_cards(scene):
    return [m for m in scene.iterItems("mesh") if SC.read_tag(m, TAG_CARD)]


def _poly_hits(scene, pix):
    """0.44.3.6: points (kit pixels) -> (world points, normals) on the product."""
    import numpy as np
    P, N = [], []
    for i, (x, y) in enumerate(pix):
        h = _hit_any(scene, int(x), int(y))
        if h is None:
            raise RuntimeError("Point %d of the flag is not on a surface." % (i + 1))
        P.append(np.asarray(h[0], dtype=np.float64))
        n = np.asarray(h[1], dtype=np.float64)
        if n @ (np.asarray(h[3]) - P[-1]) < 0:
            n = -n
        N.append(n)
    return np.array(P), np.array(N)


def card_create(scene, rig, pa, pb=None, poly=None):
    """Create flag for rig: shadow rectangle pa..pb on the product (or
    default size around pa). 0.44.3.6: poly = list of kit pixels -- the
    shadow outline goes exactly through these points on the product (Leonard:
    "a polygon tool ... so you can define exactly what in the image should lie
    in shadow"). Returns the mesh."""
    import numpy as np
    from qkCore import flagcard as FC
    from qkCore import refsurf as RS
    if rig is None or SC.read_tag(rig, SC.TAG_ROLE) != "rig":
        raise RuntimeError("Select a light first – the flag card works on that light.")
    cr = camera_rays(scene)
    if poly:
        if not FC.poly_ok([(float(x), float(y)) for x, y in poly]):
            raise RuntimeError("The flag needs at least 3 points around an area.")
        P, N = _poly_hits(scene, poly)
        o = P.mean(axis=0)
        n = N.mean(axis=0)
        n = n / (np.linalg.norm(n) or 1.0)
        e1, e2 = FC.tangent_basis(n, cr[1])
        d = {"light": rig.id, "o": o, "n": n, "e1": e1, "e2": e2, "rect": [0.0, 0.0, 0.0, 0.0],
             "poly": [[float(c) for c in q] for q in P], "t": 0.5}
        return _card_make(scene, rig, d)
    c = pa if pb is None else ((pa[0] + pb[0]) // 2, (pa[1] + pb[1]) // 2)
    h = _hit_any(scene, c[0], c[1])
    if h is None:
        raise RuntimeError("No product there.")
    P, N, _V, eye = h
    o = np.asarray(P, dtype=np.float64)
    n = np.asarray(N, dtype=np.float64)
    if n @ (np.asarray(eye) - o) < 0:
        n = -n
    e1, e2 = FC.tangent_basis(n, cr[1])
    if pb is None:
        s = CARD_DEFAULT_PX * cr[6]
        pix = [(c[0] - s, c[1] - s), (c[0] + s, c[1] + s)]
    else:
        pix = [pa, pb]
    xs, ys = (pix[0][0], pix[1][0]), (pix[0][1], pix[1][1])
    corners = [(xs[0], ys[0]), (xs[1], ys[0]), (xs[1], ys[1]), (xs[0], ys[1])]
    D = np.array([CL.dirs(cr, *CL.pix_to_tan(cr, x, y))[0] for x, y in corners])
    Q, ok = RS.plane_hits(cr[0], D, o, n)
    if not ok.all():
        raise RuntimeError("The rectangle is not on the surface.")
    u, v = (Q - o) @ e1, (Q - o) @ e2
    d = {"light": rig.id, "o": o, "n": n, "e1": e1, "e2": e2,
         "rect": [float(u.min()), float(u.max()), float(v.min()), float(v.max())], "t": 0.5}
    return _card_make(scene, rig, d)


def _card_size_emitter(scene, rig, d):
    """0.44.3.9: (shadow size, light size) of a flag in metres; the
    light size is None for HDR lights (no area light) or on errors."""
    import numpy as np
    Q = _card_q(d)
    size = float(max(np.linalg.norm(a - b) for a in Q for b in Q))
    if rig is None or not SC.is_area_rig(rig):
        return size, None
    try:
        _eff, card = _card_for(scene, rig, SC.camera_eye(scene))
        return size, 2.0 * max(card["hw"], card["hh"])
    except Exception as e:
        SC.log("Flag light size: %s" % e)
        return size, None


def _card_auto_t(scene, rig, d):
    """0.44.3.6: position t of a new flag from shadow size and light size
    (qkCore.flagcard.auto_t); HDR lights (huge) -> close to the product."""
    from qkCore import flagcard as FC
    if not SC.is_area_rig(rig):
        return FC.T_MAX
    size, emitter = _card_size_emitter(scene, rig, d)
    if emitter is None:
        return 0.5
    return FC.auto_t(size, emitter)


def _card_make(scene, rig, d):
    """Create flag mesh for rig from card data d (rectangle or polygon)."""
    import numpy as np
    d["t"] = _card_auto_t(scene, rig, d)         # 0.44.3.6: umbra covers the shape
    _flag_material(scene)
    k = sum(1 for _m in flag_cards(scene)) + 1
    mesh = scene.addMesh("%s_Flag_%02d" % (rig.name, k))
    SC.set_tag(mesh, SC.TAG_ROLE, "flagcard")
    for ch, val in (("oc_camera_visibility", 0), ("oc_shadow_visibility", 1), ("oc_general_visibility", 1.0)):
        SC.set_chan_soft(mesh, ch, val)
    try:
        _card_apply(scene, mesh, d)
    except Exception:
        SC._delete([mesh.id])
        raise
    if not SC.link_card_look(scene, rig, mesh) and SC.is_area_rig(rig):     # 0.43.10
        SC.log("  (flag card %s renders in every look: restart Modo once for kit 0.43.10)" % mesh.name)
    if d.get("poly"):
        Q = np.asarray(d["poly"])
        ext = Q.max(axis=0) - Q.min(axis=0)
        SC.log("Flag card %s for %s: polygon, %d points, %.1f x %.1f x %.1f mm, t %.2f" % (
            mesh.name, rig.name, len(Q), 1000 * ext[0], 1000 * ext[1], 1000 * ext[2], d["t"]))
    else:
        SC.log("Flag card %s for %s: %.1f x %.1f mm shadow, t %.2f" % (
            mesh.name, rig.name, 1000 * (d["rect"][1] - d["rect"][0]),
            1000 * (d["rect"][3] - d["rect"][2]), d["t"]))
    return mesh


def card_edit(scene, mesh, what, pa, pb, apply=True):
    """Edit the flag shadow rectangle (what as for Scrims) and re-place the
    card. apply=False: only the new corners (pixels)."""
    import numpy as np
    from qkCore import flagcard as FC
    d = _card_get(mesh)
    if d is None:
        raise RuntimeError("This is not a flag card of the kit.")
    cr = camera_rays(scene)
    if d.get("poly"):                                 # 0.44.3.6: polygon -- move one point or all
        return _card_edit_poly(scene, mesh, d, what, pa, pb, cr, apply)
    srf = {"c": d["o"], "n": d["n"]}
    ha, hb = _ref_point(scene, srf, pa[0], pa[1], cr), _ref_point(scene, srf, pb[0], pb[1], cr)
    if ha is None or hb is None:
        raise RuntimeError("The flag card plane is not visible there.")
    dv = np.asarray(hb[0]) - np.asarray(ha[0])
    span = max(d["rect"][1] - d["rect"][0], d["rect"][3] - d["rect"][2])
    d["rect"] = scrim_rect_edit(d["rect"], what, float(dv @ d["e1"]), float(dv @ d["e2"]), 0.02 * span + 1e-4)
    if not apply:
        Q = FC.rect_corners(d["o"], d["e1"], d["e2"], d["rect"])
        return [project(scene, tuple(float(c) for c in q), cr) for q in Q]
    _card_apply(scene, mesh, d)
    return None


def _card_edit_poly(scene, mesh, d, what, pa, pb, cr, apply):
    """0.44.3.6: move point c<i> or the whole polygon (move) by pb - pa (pixels);
    every moved point lands on the product again."""
    import numpy as np
    pts = [project(scene, tuple(float(c) for c in q), cr) for q in d["poly"]]
    if any(q is None for q in pts):
        raise RuntimeError("The flag is not in view.")
    dx, dy = float(pb[0] - pa[0]), float(pb[1] - pa[1])
    if what == "move":
        idx = list(range(len(pts)))
    elif isinstance(what, str) and what[:1] == "c" and what[1:].isdigit() and int(what[1:]) < len(pts):
        idx = [int(what[1:])]
    else:
        return None if apply else pts
    new = [list(q) for q in pts]
    for i in idx:
        new[i] = [pts[i][0] + dx, pts[i][1] + dy]
    if not apply:
        return [tuple(q) for q in new]
    P, _N = _poly_hits(scene, [new[i] for i in idx])
    poly = [list(q) for q in d["poly"]]
    for k, i in enumerate(idx):
        poly[i] = [float(c) for c in P[k]]
    d["poly"] = poly
    d["o"] = np.asarray(poly, dtype=np.float64).mean(axis=0)
    _card_apply(scene, mesh, d)
    return None


def card_reaim(scene, mesh):
    """0.40.5: re-place the card after a light move -- the shadow
    stays on its rectangle."""
    d = _card_get(mesh)
    if d is None:
        raise RuntimeError("This is not a flag card of the kit.")
    _card_apply(scene, mesh, d)


def card_shift(scene, mesh, dt):
    """Slide the card along the connecting line: dt > 0 = closer to the product
    (harder shadow edge). Shadow rectangle stays."""
    from qkCore import flagcard as FC
    d = _card_get(mesh)
    if d is None:
        raise RuntimeError("This is not a flag card of the kit.")
    d["t"] = min(max(float(d.get("t", 0.5)) + float(dt), FC.T_MIN), FC.T_MAX)
    _card_apply(scene, mesh, d)
    return d["t"]


def spot_pools(scene, cr=None):
    """0.44.3.10: edge of the real light pool of the selected spots (kit pixels)
    for the flag tool -- also for spots without a dragged pool."""
    cr = cr or camera_rays(scene)
    sel = set(it.id for it in scene.selected)
    out = []
    for rig in SC.all_rigs(scene):
        if rig.id not in sel or SC.rig_type(rig) != "spot":
            continue
        try:
            f = spot_footprint(scene, rig, cr)
            if f and f.get("outer"):
                out.append({"id": rig.id, "rgb": _rig_rgb(rig), "outer": f["outer"]})
        except Exception as e:
            SC.log("Light pool edge %s: %s" % (rig.name, e))
    return out


def spot_cover(scene, rig, Q):
    """0.44.3.10: fraction (0..1) of the shadow points of a flag (outline and centre)
    inside the spot cone, or None (no spot). Leonard: "if you
    move flags afterwards, the effect disappears" -- his flags
    lay 5.9-7.4 degrees off the axis of an 8.9-degree spot (half 4.5)."""
    from qkCore import flagcard as FC
    if rig is None or SC.rig_type(rig) != "spot":
        return None
    L = _light_centre(scene, rig)
    D = light_dir(scene, rig)                       # from the point to the light
    if L is None or D is None:
        return None
    half = math.radians(max(SC._f(rig, "slBeam", 30.0), 0.5) * 0.5)
    return FC.cone_cover(L, [-float(c) for c in D], half, Q)


def cards_overlay(scene, cr=None):
    """Flags in kit pixels: shadow rectangle (corners, edges), card (card),
    light, distance t, since 0.44.3.9 softness soft (with size, emitter)."""
    import numpy as np
    from qkCore import flagcard as FC
    cr = cr or camera_rays(scene)
    sel = set(it.id for it in scene.selected)
    out = []
    emit = {}                                               # 0.44.3.9: light size per light
    for m in flag_cards(scene):
        try:
            d = _card_get(m)
            if d is None:
                continue
            Q = _card_q(d)                                  # 0.44.3.6: also polygon
            cs = [project(scene, tuple(float(c) for c in q), cr) for q in Q]
            if any(q is None for q in cs):
                continue
            poly = bool(d.get("poly"))
            K = [project(scene, tuple(float(c) for c in v.position), cr) for v in m.geometry.vertices]
            mid = lambda a, b: ((a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5)
            stale = None                                   # 0.40.5: light moved?
            try:
                Lnow = _light_centre(scene, scene.item(d["light"]))
                if Lnow is not None and d.get("L") is not None:
                    import numpy as np
                    if float(np.abs(np.asarray(d["L"], dtype=np.float64) - Lnow).max()) > 1e-5:
                        stale = tuple(round(float(v), 5) for v in Lnow)
            except Exception:
                pass
            # 0.44.3.9: softness of this flag (penumbra / shadow size)
            soft = size = emitter = lit = None
            try:
                lit = spot_cover(scene, scene.item(d["light"]), Q)       # 0.44.3.10
            except Exception as e:
                SC.log("Flag in the light %s: %s" % (m.name, e))
            try:
                if d["light"] not in emit:
                    emit[d["light"]] = _card_size_emitter(scene, scene.item(d["light"]), d)[1]
                emitter = emit[d["light"]]
                size = float(max(float(np.linalg.norm(np.asarray(a) - np.asarray(b))) for a in Q for b in Q))
                if emitter is not None:
                    soft = FC.soft_of(float(d.get("t", 0.5)), size, emitter)
            except Exception as e:
                SC.log("Flag softness %s: %s" % (m.name, e))
            out.append({"id": m.id, "name": m.name, "light": d["light"], "t": float(d.get("t", 0.5)),
                        "soft": soft, "size": size, "emitter": emitter, "lit": lit,
                        "stale": stale,
                        "sel": m.id in sel or d["light"] in sel,
                        "corners": [tuple(q) for q in cs], "poly": poly,
                        "edges": {} if poly else {"u0": mid(cs[3], cs[0]), "u1": mid(cs[1], cs[2]),
                                                  "v0": mid(cs[0], cs[1]), "v1": mid(cs[2], cs[3])},
                        "card": [tuple(q) for q in K if q is not None]})
        except Exception as e:
            SC.log("Flag card %s: %s" % (m.name, e))
    return out
