# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Painting light (M0, painting blueprint 5.3): analysis of a stroke and plan --
no Modo.

    analyse(w, P, N, ok, eye, lab, mid=None, classes=None) -> an (dict)
    decide(an, stroke, has_classes, lights=None)            -> plan (dict)

`w` is the weight of the stroke on the geometry image (strokes.raster times
masks). The plan names the kind (scrim, reflect, band, pool, illum, edge,
shadow, flag, flagcard, refuse) and the image points in normalized
coordinates (u, v) = ((x + 0.5) / W, (y + 0.5) / H), plus what M1 calls
(blueprint 5.3, column "runs").

Key points from the samples (blueprint 3):
- A dab on a flat surface lands 4-45 % on neighbouring surfaces and
  edges. If the main surface is flat and carries enough, the analysis computes
  only on it; otherwise the direction cluster (outliers rejected) decides
  which pixels count.
- On flat surfaces the reflection direction says nothing about the shape (spread
  < 1 degree): there the shape comes from the extent on the plane (scrim).
- The centroid is always a pixel of the stroke (for L and ring shapes the
  mean lies in the hole).
"""

import math

import numpy as np

# ------------------------------------------------------------------ start values (blueprint 5.3, from the samples)
W_MIN = 0.05            # pixels with less weight do not count
CORE_W = 0.3            # "stroke area" above 30 % weight (blueprint 5.4): shape, axis ends, IoU
SCRIM_SHARE = 0.50      # main surface flat and at least this much weight -> scrim
SCRIM_AREA = 2.5        # 0.51.1: ... and the surface at least this much larger than the stroke
                        # (on the car curved panels are split into many small "flat" facets;
                        # a stroke over them is a reflection, not a tiny scrim)
ELONG = 1.6             # length/width from here on a band instead of a dab
POOL_ROUND = 0.60       # width >= 60 % of the length -> round light pool (spot)
MIN_SHARE = 0.30        # main surface carries less AND ...
AREA_MAX_PX = 30000         # 0.51.10: larger areas are thinned out for the evaluation
AREA_SURFACE_SHARE = 0.85   # 0.51.9: circled area counts only that surface if this much lies on one surface
MIN_KEEP = 0.40         # ... the direction cluster keeps less -> refusal
SPREAD_MAX = 75.0       # curved and directions wider than this (p95, degrees) -> refusal
BEND = 0.15             # stroke deviates more than 15 % of the length from A->B: hint
HINT_BENT = "Curved stroke – the light follows the straight line A→B"
FLAG_MIN = 0.10         # dark stroke: a light must contribute this much
EVEN_SOFT = 0.30        # softer than this: gradient, otherwise uniform
LAMP_SOFT = 0.30        # scrim softer than this: lamp in the middle
CLUSTER_ITER = 4        # reject outliers: this many times
CLUSTER_K = 3.0         # above CLUSTER_K x median ...
CLUSTER_MIN_DEG = 2.0   # ... but at least CLUSTER_MIN_DEG
FIT_MAX = 20000         # plane fit on at most this many pixels (thinned out uniformly)
GLOSSY = ("glass", "metal", "glossy")
MATTE = ("matte",)
HINT_UNKNOWN = "Material unknown here – I = Illuminate"
HINT_MANY = "Too many directions for one reflection (e.g. a rim) – the area is lit instead"
HARD_MAX = 0.95         # hardest edge of a light from a hard brush
HINT_ERASE_FREE = "This light was not painted – the eraser holds light back with a flag instead"


def _uv(px, W, H):
    return (float(px[0]) / float(W), float(px[1]) / float(H))


def _cls(classes, m):
    if classes is None or m is None or m < 0:
        return None
    try:
        if isinstance(classes, dict):
            return classes.get(int(m))
        return classes[int(m)] if int(m) < len(classes) else None
    except (IndexError, TypeError, ValueError):
        return None


def _wbincount(lab, w):
    v = lab >= 0
    if not v.any():
        return None, 0.0
    c = np.bincount(lab[v], weights=w[v])
    return int(np.argmax(c)), float(c.max())


def direction_cluster(D, w, core=None):
    """Weighted mean of the directions D (n, 3) with outlier rejection
    (CLUSTER_ITER times: reject what lies farther than max(K x median, MIN)).
    Shape from the kept core pixels (core, unweighted; uniformly
    filled ellipse: semi-axis = 2 sigma). Returns mu, keep (bool n),
    angles (degrees, n), ext = (semi-axis along, across) in degrees, rot (degrees, like
    lobe_mask: atan2 in T/B), tangents T, B."""
    D = np.asarray(D, dtype=np.float64)
    w = np.asarray(w, dtype=np.float64)
    keep = np.ones(len(D), dtype=bool)
    mu = None
    for _ in range(CLUSTER_ITER):
        if not keep.any():
            break
        mu = (D[keep] * w[keep, None]).sum(0)
        mu /= max(np.linalg.norm(mu), 1e-12)
        ang = np.degrees(np.arccos(np.clip(D @ mu, -1.0, 1.0)))
        lim = max(CLUSTER_K * float(np.median(ang[keep])), CLUSTER_MIN_DEG)
        keep = ang <= lim
    if mu is None or not keep.any():
        return None
    mu = (D[keep] * w[keep, None]).sum(0)
    mu /= max(np.linalg.norm(mu), 1e-12)
    ang = np.degrees(np.arccos(np.clip(D @ mu, -1.0, 1.0)))
    up = np.array([0.0, 1.0, 0.0]) if abs(mu[1]) < 0.999 else np.array([1.0, 0.0, 0.0])
    T = np.cross(up, mu)
    T /= np.linalg.norm(T)
    B = np.cross(mu, T)
    sel = keep & (core if core is not None else True)
    if sel.sum() < 3:
        sel = keep
    Dk = D[sel]
    x = np.degrees(np.arctan2(Dk @ T, Dk @ mu))
    y = np.degrees(np.arctan2(Dk @ B, Dk @ mu))
    if len(x) >= 3:
        C = np.cov(np.stack([x, y]))
        ev, evec = np.linalg.eigh(C)
        ext = (2.0 * math.sqrt(max(ev[1], 0.0)), 2.0 * math.sqrt(max(ev[0], 0.0)))
        rot = math.degrees(math.atan2(evec[1, 1], evec[0, 1]))
        if rot > 90.0:
            rot -= 180.0
        elif rot <= -90.0:
            rot += 180.0
    else:
        ext, rot = (float(np.max(np.abs(x))), float(np.max(np.abs(y)))), 0.0
    return {"mu": mu, "keep": keep, "ang": ang, "ext": ext, "rot": rot, "T": T, "B": B}


def image_axes(xs, ys, w):
    """Main axis of the weighted pixels: ends A, B (core pixels with
    smallest/largest position along), cross ends C, D (in the middle), length,
    width (pixels). xs, ys: pixel centers."""
    w = np.asarray(w, dtype=np.float64)
    m = np.array([np.average(xs, weights=w), np.average(ys, weights=w)])
    Q = np.stack([xs - m[0], ys - m[1]], 1)
    if len(xs) >= 3:
        C = np.cov(Q.T, aweights=np.maximum(w, 1e-9))
        ev, evec = np.linalg.eigh(C)
        a1 = evec[:, 1]
    else:
        a1 = np.array([1.0, 0.0])
    a2 = np.array([-a1[1], a1[0]])
    s, t = Q @ a1, Q @ a2
    core = w >= CORE_W
    if core.sum() < 2:
        core = w >= 0.5 * float(w.max())
    ci = np.nonzero(core)[0]
    s0, s1 = float(s[ci].min()), float(s[ci].max())
    end = max(0.05 * (s1 - s0), 2.0)

    def tip(sel, ref):
        # end: pixel of the end piece that lies closest to the middle of the end
        # piece (a single extreme pixel tilts the axis if the end is cut obliquely
        # or hollowed by the eraser)
        idx = ci[sel]
        tm = float(np.mean(t[idx]))
        return idx[np.argmin(np.abs(t[idx] - tm) + 0.5 * np.abs(s[idx] - ref))]
    ia = tip(s[ci] <= s0 + end, s0)
    ib = tip(s[ci] >= s1 - end, s1)
    length = float(s[ib] - s[ia])
    mid = 0.5 * (s[ia] + s[ib])
    band = core & (np.abs(s - mid) <= max(0.1 * length, 1.0))
    bi = np.nonzero(band)[0] if band.any() else ci
    ic, idd = bi[np.argmin(t[bi])], bi[np.argmax(t[bi])]
    lo, hi = np.percentile(t[ci], [2, 98]) if len(ci) > 4 else (t[ci].min(), t[ci].max())
    width = float(max(hi - lo, t[idd] - t[ic], 1.0))
    return {"A": (float(xs[ia]), float(ys[ia])), "B": (float(xs[ib]), float(ys[ib])),
            "C": (float(xs[ic]), float(ys[ic])), "D": (float(xs[idd]), float(ys[idd])),
            "length": max(length, 1.0), "width": width, "axis": (float(a1[0]), float(a1[1])),
            "mean": (float(m[0]), float(m[1])), "idx": {"A": int(ia), "B": int(ib), "C": int(ic), "D": int(idd)}}


def analyse(w, P, N, ok, eye, lab, mid=None, classes=None, area=False):
    """What lies under the stroke (blueprint 5.3). w: weight (H, W)."""
    from . import effect as FX
    from . import refsurf as RS
    H, W = ok.shape
    w = np.asarray(w, dtype=np.float64)
    # compute only in the rectangle around the stroke (the segmentation lab is cached)
    rows = np.nonzero((w > W_MIN).any(axis=1))[0]
    an = {"W": W, "H": H, "empty": not len(rows)}
    if an["empty"]:
        return an
    cols = np.nonzero((w[rows[0]:rows[-1] + 1] > W_MIN).any(axis=0))[0]
    y0, x0 = int(rows[0]), int(cols[0])
    win = (slice(y0, int(rows[-1]) + 1), slice(x0, int(cols[-1]) + 1))
    wc = np.where(ok[win], w[win], 0.0)
    sel = wc > W_MIN
    if not sel.any():
        an["empty"] = True
        return an
    ys, xs = np.nonzero(sel)
    ww = wc[ys, xs]
    ys += y0
    xs += x0
    full = None
    if area and len(xs) > AREA_MAX_PX:
        # 0.51.10: large area (live: rim, 2.1 s) -- thin out uniformly; mask
        # and count from all pixels
        full = (xs, ys)
        k = int(math.ceil(len(xs) / float(AREA_MAX_PX)))
        xs, ys, ww = xs[::k], ys[::k], ww[::k]
    total = float(ww.sum())
    lab_s = lab[ys, xs]
    main, mw = _wbincount(lab_s, ww)
    an["surface"] = main
    an["share"] = (mw / total) if main is not None else 0.0
    an["flat"] = False
    an["plane"] = None
    Psm = None
    an["surface_px"] = 0
    if main is not None:
        fit = _plane_fit(P, lab, main, eye)
        an["surface_px"] = int(fit[5])
        if fit[0] is not None:
            c, n, rms, ext, Psm, _k = fit
            if ext > 0 and rms <= RS.PLANE_REL * ext:
                an["flat"] = True
                an["plane"] = {"c": c, "n": n, "rms": rms, "extent": ext}
    an["object"], an["cls"] = None, None
    if mid is not None:
        o, _ow = _wbincount(mid[ys, xs], ww)
        an["object"] = o
        an["cls"] = _cls(classes, o)
    # which pixels count: flat main surface with enough weight -> only it;
    # otherwise the direction cluster
    Rs = FX.reflect_dirs(P[ys, xs], N[ys, xs], eye)     # only under the stroke
    cl = direction_cluster(Rs, ww, core=ww >= CORE_W)
    an["keep"] = float(ww[cl["keep"]].sum() / total) if cl else 0.0
    an["spread"] = float(np.percentile(cl["ang"][cl["keep"]], 95)) if cl else 180.0
    an["dir"] = tuple(float(v) for v in cl["mu"]) if cl else None
    an["dir_ext"] = cl["ext"] if cl else (0.0, 0.0)
    an["dir_rot"] = cl["rot"] if cl else 0.0
    # 0.51.9 (Leonard, area around the windscreen: "I think this does not work
    # properly yet"): a circled area counts in full -- live the main surface
    # carried only 32 %, and only it was counted (band 38 px instead of the area)
    if an["flat"] and an["share"] >= (AREA_SURFACE_SHARE if area else MIN_SHARE):
        use = lab_s == main
        an["basis"] = "surface"
    elif area:
        use = np.ones(len(xs), dtype=bool)
        an["basis"] = "area"
    elif cl is not None:
        use = cl["keep"]
        an["basis"] = "cluster"
    else:
        use = np.ones(len(xs), dtype=bool)
        an["basis"] = "all"
    if use.sum() < 1:
        use = np.ones(len(xs), dtype=bool)
    xs_, ys_, ww_ = xs[use] + 0.5, ys[use] + 0.5, ww[use]
    an["n"] = int(use.sum())
    if full is not None:                                 # 0.51.10: from all pixels
        fx_, fy_ = full
        fuse = (lab[fy_, fx_] == main) if an["basis"] == "surface" else np.ones(len(fx_), dtype=bool)
        an["n"] = int(fuse.sum())
    ax = image_axes(xs_, ys_, ww_)
    an.update({k: ax[k] for k in ("A", "B", "C", "D", "length", "width", "axis", "mean")})
    # centroid: pixel with (almost) the largest weight that lies closest to the mean
    top = ww_ >= 0.9 * float(ww_.max())
    ti = np.nonzero(top)[0]
    k = ti[np.argmin((xs_[ti] - ax["mean"][0]) ** 2 + (ys_[ti] - ax["mean"][1]) ** 2)]
    an["centre"] = (float(xs_[k]), float(ys_[k]))
    an["mask"] = np.zeros(ok.shape, dtype=bool)
    if full is not None:
        an["mask"][full[1][fuse], full[0][fuse]] = True
    else:
        an["mask"][ys[use], xs[use]] = True
    # world points (for the scrim and the check)
    def wp(p):
        x, y = int(p[0]), int(p[1])
        r = FX.reflect_dirs(P[y, x][None], N[y, x][None], eye)[0]
        return {"P": tuple(float(v) for v in P[y, x]), "N": tuple(float(v) for v in N[y, x]),
                "R": tuple(float(v) for v in r)}
    an["world"] = {k_: wp(an[k_]) for k_ in ("A", "B", "C", "D", "centre")}
    # 0.51.10 (Leonard, rim circled: the light pool became a narrow, slanted
    # oval instead of filling the rim): mean normal of the area -- the normal at
    # a single center point (hub, spoke) tilts the pool
    Nm = (N[ys[use], xs[use]] * ww_[:, None]).sum(axis=0)
    nn = float(np.linalg.norm(Nm))
    an["normal_mean"] = tuple(float(v) for v in Nm / nn) if nn > 1e-9 else None
    # light pool: radius in the world (uniform disc: R = sqrt(2 x
    # mean squared distance)) and the core pixel that lies this far from the
    # centroid -- on a floor seen at an angle a round dab
    # in the image is a long pool in the world
    cw = ww_ >= CORE_W
    if cw.sum() >= 3:
        Pc = P[ys[use][cw], xs[use][cw]]
        P0 = np.asarray(an["world"]["centre"]["P"])
        dist = np.linalg.norm(Pc - P0, axis=1)
        Rw = math.sqrt(2.0 * float(np.mean(dist ** 2)))
        j = int(np.argmin(np.abs(dist - Rw)))
        an["pool"] = {"r": Rw, "to": (float(xs_[cw][j]), float(ys_[cw][j]))}
    if an["flat"] and an["basis"] == "surface":
        e1, e2 = RS.plane_basis(Psm, an["plane"]["n"])
        c0 = np.asarray(an["plane"]["c"])
        Q = P[ys[use], xs[use]] - c0
        u, v = Q @ e1, Q @ e2
        wq = ww[use]
        core = wq >= CORE_W
        u0, u1 = np.percentile(u[core], [1, 99]) if core.sum() > 4 else (u.min(), u.max())
        v0, v1 = np.percentile(v[core], [1, 99]) if core.sum() > 4 else (v.min(), v.max())
        K0, K1 = c0 + u0 * e1 + v0 * e2, c0 + u1 * e1 + v1 * e2
        # image points of the corners: the stroke pixel of the surface that lies closest
        sy, sx = ys[use], xs[use]
        Ps = P[sy, sx]
        def near(K):
            j = int(np.argmin(np.sum((Ps - K) ** 2, axis=1)))
            return (float(sx[j]) + 0.5, float(sy[j]) + 0.5)
        an["rect"] = {"K0": tuple(K0), "K1": tuple(K1), "e1": tuple(e1), "e2": tuple(e2),
                      "px0": near(K0), "px1": near(K1), "size": (float(u1 - u0), float(v1 - v0))}
    return an


# cache the plane fit per surface: the segmentation lab stays the same per view
# (ML.surfaces). Key via id() only with a held reference.
_FIT = {"lab": None, "P": None, "fits": {}}


def _plane_fit(P, lab, main, eye):
    """(c, n, rms, extent, points) of surface main or None (too small)."""
    from . import refsurf as RS
    if _FIT["lab"] is not lab or _FIT["P"] is not P:
        _FIT.update(lab=lab, P=P, fits={})
    key = (int(main), tuple(round(float(v), 6) for v in eye))
    if key not in _FIT["fits"]:
        sm = lab == main
        k = int(np.count_nonzero(sm))
        if k < RS.MIN_PIXELS:
            _FIT["fits"][key] = (None, None, None, None, None, k)
        else:
            Psm = P[sm]
            if k > FIT_MAX:
                Psm = Psm[::int(math.ceil(k / float(FIT_MAX)))]
            c, n, rms, ext = RS.fit_plane(Psm, eye)
            _FIT["fits"][key] = (c, n, rms, ext, Psm, k)
    return _FIT["fits"][key]


def clear_cache():
    _FIT.update(lab=None, P=None, fits={})


# ------------------------------------------------------------------ decision
def _mode(stroke, an, has_classes):
    """Effective mode and a hint (or None)."""
    m = str(stroke.get("mode", "auto")).lower()
    if m != "auto":
        return m, None
    if not has_classes or an.get("cls") in (None, "unknown"):
        return "reflect", HINT_UNKNOWN
    if an["cls"] in GLOSSY:
        return "reflect", None
    if an["cls"] in MATTE:
        return "illuminate", None
    return "reflect", HINT_UNKNOWN


def _plan(kind, an, **kw):
    W, H = an["W"], an["H"]
    p = {"kind": kind, "an": summary(an)}
    for k, v in kw.items():
        if isinstance(v, tuple) and len(v) == 2 and k in ("at", "to", "frm"):
            p[k] = _uv(v, W, H)
        elif k == "across":
            p[k] = [_uv(q, W, H) for q in v]
        else:
            p[k] = v
    return p


def summary(an):
    """Numbers of the analysis for log, plan and image series (JSON-ready)."""
    keys = ("W", "H", "empty", "surface", "surface_px", "share", "flat", "object", "cls", "keep", "spread",
            "basis", "n", "length", "width")
    out = {k: an.get(k) for k in keys if k in an}
    for k in ("share", "keep", "spread", "length", "width"):
        if out.get(k) is not None:
            out[k] = round(float(out[k]), 3)
    if an.get("dir") is not None:
        out["dir"] = [round(v, 4) for v in an["dir"]]
    if an.get("dir_ext"):
        out["dir_ext"] = [round(v, 2) for v in an["dir_ext"]]
    return out


# ------------------------------------------------------------------ soft brush
def softness(stroke):
    from .strokes import SOFT_MIN
    return min(max(float(stroke.get("soft", 0.5)), SOFT_MIN), 1.0)


_T3 = 0.36398           # smoothstep(t) = 0.3
_T9 = 0.80421           # smoothstep(t) = 0.9


def light_edge(stroke):
    """(hardness, grow) of the light for the brush: the stroke fades linearly
    from (1 - soft) r to r, the light (lobe_mask, spot cone) with a
    smoothstep from hardness x edge to the edge. Both should be at the same place at 30 % and
    90 % -> hardness and edge = grow x r. Hard:
    (0.95, ~1.0); fully soft: (0, 1.10)."""
    sf = softness(stroke)
    a, b = 1.0 - CORE_W * sf, 1.0 - 0.9 * sf          # position of 30 % and 90 % (share of r)
    rho = a / max(b, 1e-6)
    q = (rho - 1.0) / max(rho * _T9 - _T3, 1e-6)
    q = min(max(q, 1.0 - HARD_MAX), 1.0)
    grow = a / (1.0 - _T3 * q)
    return round(1.0 - q, 3), grow


def hardness(stroke):
    return light_edge(stroke)[0]


def core_ratio(stroke):
    """Position of the core boundary (weight CORE_W) relative to the outer edge of the
    stroke: (1 - d/r)/soft = CORE_W -> d = r (1 - CORE_W soft)."""
    return 1.0 - CORE_W * softness(stroke)


def edge_scale(stroke):
    """Edge of the light relative to the measured core boundary (the analysis measures
    the pixels above 30 % weight)."""
    return light_edge(stroke)[1] / core_ratio(stroke)


def decide(an, stroke, has_classes=False, lights=None):
    """Plan per the table in painting blueprint 5.3. lights: contribution of the kit
    lights under the stroke, [{"id", "share", "scrim": bool}] (only for dark
    strokes). Pure table -- every row has a test."""
    if an.get("empty"):
        return {"kind": "refuse", "reason": "Nothing of the product under the stroke.", "an": summary(an)}
    sign = 1 if float(stroke.get("sign", 1)) >= 0 else -1
    soft = float(stroke.get("soft", 0.5))
    hard, _grow = light_edge(stroke)
    g = edge_scale(stroke)                              # core boundary -> edge of the light
    # too many directions: 0.51.7 (Leonard, stroke over the rim: "No light: stroke
    # covers too many directions" -- "light painting still has its quirks"):
    # no reflection can hit that -- the spot is illuminated instead
    many = (an["share"] < MIN_SHARE and an["keep"] < MIN_KEEP) or \
        (not an["flat"] and an["spread"] > SPREAD_MAX)
    if sign < 0:
        ls = sorted([l for l in (lights or []) if float(l.get("share", 0.0)) >= FLAG_MIN],
                    key=lambda l: -float(l["share"]))
        if not ls:
            return _plan("refuse", an, reason="no kit light lights this spot – nothing to darken")
        top = ls[0]
        glossy = (not has_classes) or an.get("cls") in GLOSSY
        if glossy and top.get("scrim"):
            size = max(0.05, min(1.5, 0.5 * an["width"] / max(an["length"], 1.0)))
            return _plan("flag", an, light=top["id"], at=an["centre"], size=round(size, 3),
                         soft=round(1.0 + 2.0 * soft, 3))
        return _plan("flagcard", an, light=top["id"], at=an["centre"])
    mode, hint = _mode(stroke, an, has_classes)
    if many and mode == "reflect":
        mode, hint = "illuminate", HINT_MANY
    if mode == "edge":
        return _plan("edge", an, at=an["centre"], hint=hint)
    if mode == "shadow":
        return _plan("shadow", an, at=an["centre"], hint=hint)
    elong = an["length"] / max(an["width"], 1.0)
    A, B = _oriented(an, stroke)
    if mode == "reflect":
        if an["flat"] and an["share"] >= SCRIM_SHARE and an.get("rect") and \
                an.get("surface_px", 1 << 30) >= SCRIM_AREA * an.get("n", 0):
            r = an["rect"]
            return _plan("scrim", an, at=r["px0"], to=r["px1"], lamp=bool(soft > LAMP_SOFT),
                         lamp_at=_uv(an["centre"], an["W"], an["H"]), hardness=hard, grow=round(g, 4),
                         hint=hint)
        if elong < ELONG:
            ext = an.get("dir_ext") or (0.0, 0.0)
            rad = max(ext[1], 0.25) * g                    # core -> edge of the light
            return _plan("reflect", an, at=an["centre"], size_deg=round(2.0 * rad, 3), hardness=hard,
                         stretch=round(max(ext[0], 0.25) * g / rad, 3), rotation=round(an.get("dir_rot", 0.0), 2),
                         dir=an.get("dir"), shape="round", hint=hint)
        poly = bool(stroke.get("poly"))                  # 0.51.9: area: uniform, no arc
        b = 0.0 if poly else bend(stroke, an)
        # across: C/D lie on the core boundary; gradient_setup_hdr puts them
        # at fit_hard x edge -> fit_hard = 1/g; then set hardness
        return _plan("band", an, frm=A, to=B, across=[an["C"], an["D"]], hardness=hard,
                     fit_hard=round(1.0 / g, 4), even=bool(poly or soft < EVEN_SOFT), bend=round(b, 3),
                     hint=hint or (HINT_BENT if b > BEND else None))
    if mode == "illuminate":
        if an["width"] >= POOL_ROUND * an["length"]:
            r_px = 0.5 * 0.5 * (an["width"] + an["length"])
            to = an["pool"]["to"] if an.get("pool") else _edge_pixel(an, r_px)
            nrm = an.get("normal_mean") if stroke.get("poly") else None   # 0.51.10: area: mean normal
            return _plan("pool", an, at=an["centre"], radius_px=round(r_px, 2), hardness=hard,
                         radius_m=round(an["pool"]["r"] * g, 5) if an.get("pool") else None, to=to, hint=hint,
                         normal=nrm)
        return _plan("illum", an, at=A, to=B, hardness=hard, hint=hint)
    return _plan("refuse", an, reason="unknown mode %r" % mode)


# ------------------------------------------------------------------ all strokes of a light, eraser
def solve(strokes, geo, has_classes=False, lights=None, mask_fn=None):
    """Plan for all strokes of a light (painting and erasing in their
    order). geo: P, N, ok, eye, lab, mid, classes, W, H.
    Returns (plan, an, w):
      - everything erased -> kind "delete" (delete the light)
      - only erased (the light was not painted) -> like a dark stroke
        (flag / flagcard / refusal), with a hint
      - otherwise decide on the total weight."""
    from . import strokes as ST
    W, H = geo["W"], geo["H"]
    w = ST.weights(strokes, W, H, mask_fn)
    st = ST.settings(strokes)
    if st is None:
        er = [s for s in strokes if ST.is_erase(s)]
        we = np.zeros((H, W))
        for s in er:
            r = ST.raster(s, W, H)
            if mask_fn is not None and mask_fn(s) is not None:
                r = np.where(mask_fn(s), r, 0.0)
            np.maximum(we, r, out=we)
        an = analyse(we, geo["P"], geo["N"], geo["ok"], geo["eye"], geo["lab"], geo.get("mid"), geo.get("classes"))
        dark = dict(er[-1], sign=-1, erase=False)
        plan = decide(an, dark, has_classes, lights)
        if plan["kind"] in ("flag", "flagcard"):
            plan["hint"] = HINT_ERASE_FREE
        return plan, an, we
    if float(w.max()) <= W_MIN:
        return {"kind": "delete", "reason": "everything painted for this light is erased"}, {"empty": True}, w
    area = any(s_.get("poly") and not ST.is_erase(s_) for s_ in strokes)
    an = analyse(w, geo["P"], geo["N"], geo["ok"], geo["eye"], geo["lab"], geo.get("mid"), geo.get("classes"),
                 area=area)
    plan = decide(an, st, has_classes, lights)
    plan["strokes"] = len(strokes)
    return plan, an, w


def _oriented(an, stroke):
    """(A, B) such that A lies at the start of the stroke (the gradient is
    bright there, as when dragging with Place)."""
    A, B = an["A"], an["B"]
    pts = stroke.get("pts") or []
    if pts:
        x0, y0 = pts[0][0] * an["W"], pts[0][1] * an["H"]
        if math.hypot(B[0] - x0, B[1] - y0) < math.hypot(A[0] - x0, A[1] - y0):
            A, B = B, A
    return A, B


def bend(stroke, an):
    """Largest distance of the stroke points to the line A->B, share of the
    length (0 = straight)."""
    W, H = an["W"], an["H"]
    ax, ay = an["A"]
    bx, by = an["B"]
    dx, dy = bx - ax, by - ay
    L = math.hypot(dx, dy)
    if L < 1e-9 or len(stroke.get("pts", ())) < 3:
        return 0.0
    d = 0.0
    for u, v in stroke["pts"]:
        px, py = u * W, v * H
        d = max(d, abs(dy * (px - ax) - dx * (py - ay)) / L)
    return d / L


def _edge_pixel(an, r_px):
    """A pixel of the stroke about r_px from the centroid (edge of the light pool)."""
    m = an.get("mask")
    cx, cy = an["centre"]
    if m is None or not m.any():
        return (cx + r_px, cy)
    ys, xs = np.nonzero(m)
    d = np.abs(np.hypot(xs + 0.5 - cx, ys + 0.5 - cy) - r_px)
    k = int(np.argmin(d))
    return (float(xs[k]) + 0.5, float(ys[k]) + 0.5)


# ------------------------------------------------------------------ execution (M1)
CALLS = {
    "scrim": "AI.scrim(at, to); with lamp: AI.lamp(light, at=lamp_at); AI.edit(hardness)",
    "reflect": "AI.place('reflect', at, kind='octa'); AI.edit(size=size_deg, stretch, rotation, hardness)",
    "band": "AI.place_gradient(frm, to, across=across, even=even, hdr=False); AI.edit(hardness)",
    "pool": "AI.brush('spot', at, to); AI.edit(hardness)",
    "illum": "AI.brush('illuminate', at, to); AI.edit(hardness)",
    "edge": "AI.place('edge', at)",
    "shadow": "AI.place('shadow', at)",
    "flag": "AI.flag(light, at, size, soft)",
    "delete": "select light; studio.deleteLight",
    "flagcard": "ML.card_create(scene, rig, None, None, poly=outline)",
    "refuse": "-",
}
