# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Sketch stage 3: exact light effect from Octane's light passes (0.44.3.15).

Leonard: "but could one just add the new light onto the rendered
image? Almost everything is bright here" -- and on the proposal with the
passes: "do it that way". Pure numpy maths, no Modo.

Measured live (facts 0.44b, 2026-11-04): ``octane.save`` with Octane paused
writes beauty and light ID passes linear ("Linear sRGB"), Octane
stays paused, and beauty = sum of the light passes (+ ambient). Hence:

  new = Beauty - L_old + L_new         (linear, per pixel)
  displayed = still + f(new) - f(Beauty)

f maps linear onto the displayed 8-bit image (curve from both images
at pause, per channel, monotonic) -- so every unchanged pixel matches
the still image exactly, and only the change of the light
is added.

L_new:
  * only strength, colour, mute changed: L_old * factor -- exact;
  * position/shape changed: L_old * (estimate new / estimate old) where
    the light already had an effect (pixel detail stays), otherwise the estimate.
    Estimate per object o: c * (A_o * E + S_o * P) with E = diffuse
    irradiance and P = reflection from the image buffer (studio_markerlib),
    c = light colour; the kit measures A_o, S_o at pause from the passes
    (least squares over all lights with their own pass).
"""

import math

import numpy as np

MAX_ID = 8                 # Octane for Modo: light passes 1..8 (live: oc_renderPassLight1..8)
MIN_CELLS = 12             # fewer grid points per object -> values of all objects
LIT_FRAC = 0.04            # "has an effect there": estimate above 4 % of its maximum
RATIO_MAX = 30.0
LUT_BINS = 96


# ------------------------------------------------------------------ Light-IDs
def assign_ids(lights, max_id=MAX_ID):
    """lights: [{"id", "kit": bool, "pid": int}] (all lights in the scene).
    Kit lights get their own ID where they share one with another
    light; foreign lights keep theirs. Returns (changes {id: pid},
    final {id: pid}, unique {id: bool})."""
    final = {L["id"]: int(L.get("pid") or 1) for L in lights}
    others = {int(L.get("pid") or 1) for L in lights if not L.get("kit")}
    taken = set()
    changes = {}
    for L in sorted((L for L in lights if L.get("kit")), key=lambda L: str(L["id"])):
        p = final[L["id"]]
        if 1 <= p <= max_id and p not in others and p not in taken:
            taken.add(p)
            continue
        free = [k for k in range(1, max_id + 1) if k not in others and k not in taken]
        if free:
            final[L["id"]] = changes[L["id"]] = free[0]
            taken.add(free[0])
    count = {}
    for p in final.values():
        count[p] = count.get(p, 0) + 1
    unique = {i: (count[p] == 1 and 1 <= p <= max_id) for i, p in final.items()}
    return changes, final, unique


# ------------------------------------------------------------------ grid
def box_resample(img, x0, y0, x1, y1, w, h):
    """Area mean of img (H, W[, C]) over the rectangle (x0..x1, y0..y1)
    in source pixels (edge coordinates: pixel k spans k to k+1), in
    w x h cells. Parts outside the image do not count. Returns (mean
    (h, w[, C]), coverage (h, w) 0..1)."""
    a = np.asarray(img, dtype=np.float64)
    flat = a.ndim == 2
    if flat:
        a = a[..., None]
    H, W, C = a.shape
    xs = np.linspace(float(x0), float(x1), int(w) + 1)
    ys = np.linspace(float(y0), float(y1), int(h) + 1)
    cx, cy = np.clip(xs, 0.0, W), np.clip(ys, 0.0, H)
    area = np.outer(np.diff(cy), np.diff(cx))
    full = np.outer(np.diff(ys), np.diff(xs))
    out = np.empty((int(h), int(w), C))
    ix = np.minimum(np.floor(cx).astype(int), W - 1)
    fx = cx - ix
    iy = np.minimum(np.floor(cy).astype(int), H - 1)
    fy = cy - iy
    for c in range(C):
        S = np.zeros((H + 1, W + 1))
        S[1:, 1:] = np.cumsum(np.cumsum(a[..., c], axis=0), axis=1)
        # integral image bilinear at the break points (exact for piecewise constant pixels)
        s00 = S[iy][:, ix]
        s01 = S[iy][:, ix + 1]
        s10 = S[iy + 1][:, ix]
        s11 = S[iy + 1][:, ix + 1]
        Si = (s00 * (1 - fy)[:, None] * (1 - fx)[None, :] + s01 * (1 - fy)[:, None] * fx[None, :]
              + s10 * fy[:, None] * (1 - fx)[None, :] + s11 * fy[:, None] * fx[None, :])
        tot = Si[1:, 1:] - Si[:-1, 1:] - Si[1:, :-1] + Si[:-1, :-1]
        out[..., c] = tot / np.maximum(area, 1e-12)
    cov = np.where(full > 0, area / np.maximum(full, 1e-12), 0.0)
    out[area <= 1e-12] = 0.0
    return (out[..., 0] if flat else out), cov


def grid_sample(F, gi, gj):
    """Bilinear from F (gh, gw[, C]) at grid coordinates gi (column), gj
    (row) with cell centers at integers; clamped at the edge."""
    F = np.asarray(F, dtype=np.float64)
    gh, gw = F.shape[:2]
    gi = np.clip(np.asarray(gi, dtype=np.float64), 0.0, gw - 1.0)
    gj = np.clip(np.asarray(gj, dtype=np.float64), 0.0, gh - 1.0)
    i0 = np.minimum(np.floor(gi).astype(int), max(gw - 2, 0))
    j0 = np.minimum(np.floor(gj).astype(int), max(gh - 2, 0))
    i1, j1 = np.minimum(i0 + 1, gw - 1), np.minimum(j0 + 1, gh - 1)
    ti, tj = gi - i0, gj - j0
    if F.ndim == 3:
        ti, tj = ti[..., None], tj[..., None]
    return ((F[j0, i0] * (1 - ti) + F[j0, i1] * ti) * (1 - tj)
            + (F[j1, i0] * (1 - ti) + F[j1, i1] * ti) * tj)


def grid_to_display(F, grid_rect, gw, gh, W, H, pw, ph):
    """Map grid field F (gh, gw[, C]) onto the display (ph, pw). grid_rect =
    (x0, y0, x1, y1) of the grid in kit pixels (edge coordinates), the image
    spans 0..W x 0..H."""
    x0, y0, x1, y1 = grid_rect
    sx, sy = (x1 - x0) / float(gw), (y1 - y0) / float(gh)
    ex = (np.arange(pw) + 0.5) * W / float(pw)
    ey = (np.arange(ph) + 0.5) * H / float(ph)
    gi = (ex - x0) / sx - 0.5
    gj = (ey - y0) / sy - 0.5
    GI, GJ = np.meshgrid(gi, gj)
    return grid_sample(F, GI, GJ)


def upsampler(grid_rect, gw, gh, W, H, pw, ph):
    """Like grid_to_display, but prepared once (indices and weights) --
    the sketch maps several fields onto the same display per tick."""
    x0, y0, x1, y1 = grid_rect
    sx, sy = (x1 - x0) / float(gw), (y1 - y0) / float(gh)
    gi = np.clip((((np.arange(pw) + 0.5) * W / float(pw)) - x0) / sx - 0.5, 0.0, gw - 1.0)
    gj = np.clip((((np.arange(ph) + 0.5) * H / float(ph)) - y0) / sy - 0.5, 0.0, gh - 1.0)
    i0 = np.minimum(np.floor(gi).astype(np.int64), max(gw - 2, 0))
    j0 = np.minimum(np.floor(gj).astype(np.int64), max(gh - 2, 0))
    i1, j1 = np.minimum(i0 + 1, gw - 1), np.minimum(j0 + 1, gh - 1)
    ti, tj = (gi - i0).astype(np.float32), (gj - j0).astype(np.float32)
    J0, I0 = np.meshgrid(j0, i0, indexing="ij")
    J1, I1 = np.meshgrid(j1, i1, indexing="ij")
    TJ, TI = np.meshgrid(tj, ti, indexing="ij")
    idx = np.stack([J0 * gw + I0, J0 * gw + I1, J1 * gw + I0, J1 * gw + I1]).reshape(4, -1)
    w = np.stack([(1 - TJ) * (1 - TI), (1 - TJ) * TI, TJ * (1 - TI), TJ * TI]).reshape(4, -1).astype(np.float32)
    return {"idx": idx, "w": w, "shape": (ph, pw), "grid": (gh, gw)}


def upsample(up, F):
    F = np.asarray(F, dtype=np.float32)
    C = F.shape[2] if F.ndim == 3 else 1
    flat = F.reshape(-1, C)
    out = flat[up["idx"][0]] * up["w"][0][:, None]
    for k in (1, 2, 3):
        out += flat[up["idx"][k]] * up["w"][k][:, None]
    return out.reshape(up["shape"] + ((C,) if F.ndim == 3 else ()))


def _box3(a):
    """3 x 3 sum (edge extended)."""
    pad = [(1, 1), (1, 1)] + [(0, 0)] * (a.ndim - 2)
    p = np.pad(a, pad, mode="edge")
    h, w = a.shape[:2]
    out = np.zeros_like(a)
    for dj in range(3):
        for di in range(3):
            out += p[dj:dj + h, di:di + w]
    return out


def guided_upsample(up, d, objs, ok, guide, grow=3):
    """0.44.4.20 (Leonard: "the preview resolution is still a bit coarse"):
    field d (gh, gw, C) onto the display, per object separately -- guide (ph, pw)
    is the object number per display pixel from a finer raycast. So
    the edge follows the silhouette instead of the coarse grid; without an object
    it stays 0. Values of an object run grow cells past its border so that
    the fine edge finds a value."""
    d = np.asarray(d, dtype=np.float32)
    if d.ndim == 2:
        d = d[..., None]
    objs = np.asarray(objs)
    ok = np.asarray(ok, dtype=bool)
    guide = np.asarray(guide)
    base = upsample(up, d)
    out = np.zeros_like(base)
    for o in np.unique(guide):
        if o < 0:
            continue
        sel = guide == o
        m = ((objs == o) & ok).astype(np.float32)
        if not m.any():
            out[sel] = base[sel]
            continue
        v = d * m[..., None]
        mm = m.copy()
        for _k in range(grow):
            bv, bm = _box3(v), _box3(mm)
            fill = (mm < 0.5) & (bm > 1e-6)
            if not fill.any():
                break
            v = np.where(fill[..., None], bv / np.maximum(bm, 1e-6)[..., None], v)
            mm = np.where(fill, 1.0, mm).astype(np.float32)
        num = upsample(up, np.concatenate([v * mm[..., None], mm[..., None]], -1))
        w = num[..., -1]
        val = num[..., :-1] / np.maximum(w, 1e-6)[..., None]
        good = sel & (w > 1e-3)
        out[good] = val[good]
        rest = sel & ~good
        out[rest] = base[rest]
    return out


# ------------------------------------------------------------------ linear -> displayed
EXTRA_N = 24        # support points of the extension above the brightest / below the darkest pixel (64 x)
LOW_GAMMA_MIN, LOW_GAMMA_MAX = 0.2, 1.5     # slope (log-log) below the darkest pixel
# 0.44.4.18 (Leonard: sketch "jumps into some state", green flat
# background): in the dark still image the brightest support points are single
# fireflies -- still image and pass are different samples, the curve
# was flat there (red stayed at 0.31, green kept rising -> green). Support points
# with fewer than MIN_BIN pixels do not count; the slope above is the same for
# all channels (median), at least TOP_GAMMA_MIN -- so too much
# light turns white instead of coloured.
MIN_BIN_FRAC, MIN_BIN_N = 1e-4, 24
TOP_GAMMA_MIN = 0.3


def fit_display(lin, disp, bins=LUT_BINS):
    """Curve per channel: linear values (beauty) -> displayed (0..1), from two
    images of equal size (h, w, 3). Monotonic, through (0, black level)."""
    lin = np.asarray(lin, dtype=np.float64).reshape(-1, 3)
    disp = np.asarray(disp, dtype=np.float64).reshape(-1, 3)
    fits = []
    for c in range(3):
        x, y = lin[:, c], disp[:, c]
        m = np.isfinite(x) & (x > 0)
        if m.sum() < 16:
            fits.append(None)
            continue
        x, y = x[m], y[m]
        lo = max(float(np.percentile(x, 0.5)), 1e-6)
        hi = max(float(np.percentile(x, 99.95)), lo * 1.01)
        edges = np.geomspace(lo, hi, bins + 1)
        n_all = len(x)
        inr = x <= hi                                    # 0.44.4.18: do not put everything brighter into the top support point
        x, y = x[inr], y[inr]
        k = np.clip(np.searchsorted(edges, x) - 1, 0, bins - 1)
        cnt = np.bincount(k, minlength=bins)
        sy = np.bincount(k, weights=y, minlength=bins)
        sx = np.bincount(k, weights=x, minlength=bins)
        ok = cnt >= max(MIN_BIN_N, MIN_BIN_FRAC * n_all)
        if ok.sum() < 4:                                 # too few pixels: all support points
            ok = cnt > 0
        xs = sx[ok] / cnt[ok]
        ys = np.maximum.accumulate(sy[ok] / cnt[ok])
        y0 = max(0.0, min(float(ys[0]), float(np.percentile(y, 0.5))))
        # slope (log-log) of the top support points, as a fitted line
        k = min(8, len(xs) - 1)
        g_top = None
        if k > 0 and ys[-1] > 1e-6 and ys[-1 - k] > 1e-6:
            lx = np.log(xs[-1 - k:])
            ly = np.log(np.maximum(ys[-1 - k:], 1e-6))
            vx = float(((lx - lx.mean()) ** 2).sum())
            if vx > 1e-12:
                g_top = float(((lx - lx.mean()) * (ly - ly.mean())).sum() / vx)
        fits.append((xs, ys, y0, g_top))
    # 0.44.4.18: one slope above the brightest pixel for all channels
    gs = [f[3] for f in fits if f is not None and f[3] is not None]
    g_top = float(np.clip(np.median(gs), TOP_GAMMA_MIN, LOW_GAMMA_MAX)) if gs else 1.0 / 2.2
    luts = []
    for f in fits:
        if f is None:
            luts.append((np.array([0.0, 1.0]), np.array([0.0, 1.0])))
            continue
        xs, ys, y0, _g = f
        # 0.44.4.2 (acceptance test offline): above the brightest pixel continue as a power
        # law, as dense support points (previously a single support point at 64 x)
        xe = xs[-1] * np.exp(np.log(64.0) * np.arange(1, EXTRA_N + 1) / EXTRA_N)
        ye = np.minimum(1.0, float(ys[-1]) * (xe / xs[-1]) ** g_top)
        # 0.44.4.2: below the darkest pixel continue as a power (gamma) down to 0 --
        # previously flat: a muted light that lit everything did not let the
        # surfaces get darker than the darkest point at pause
        xl, yl = np.array([]), np.array([])
        if ys[0] > 1e-4 and len(xs) > 1:
            k = min(8, len(xs) - 1)
            g = (np.log(max(ys[k], 1e-6)) - np.log(ys[0])) / max(np.log(xs[k]) - np.log(xs[0]), 1e-9)
            g = float(np.clip(g, LOW_GAMMA_MIN, LOW_GAMMA_MAX))
            xl = xs[0] * np.exp(-np.log(64.0) * np.arange(EXTRA_N, 0, -1) / EXTRA_N)
            yl = np.maximum(ys[0] * (xl / xs[0]) ** g, min(y0, ys[0]) if y0 < ys[0] * 0.999 else 0.0)
            y_zero = 0.0 if y0 >= ys[0] * 0.999 else y0
        else:
            y_zero = min(y0, ys[0])
        xs = np.concatenate([[0.0], xl, xs, xe])
        ys = np.concatenate([[y_zero], yl, ys, np.maximum(ye, float(ys[-1]))])
        luts.append((xs, np.clip(ys, 0.0, 1.0)))
    return luts


def apply_display(luts, lin):
    lin = np.asarray(lin, dtype=np.float64)
    out = np.empty(lin.shape)
    for c in range(3):
        xs, ys = luts[c]
        out[..., c] = np.interp(np.maximum(lin[..., c], 0.0), xs, ys)
    return out


TABLE_N = 16384


def make_table(luts, x_top):
    """Curve as a table over u = sqrt(x / x_top) (fast per tick)."""
    x_top = max(float(x_top), 1e-9)
    xs = (np.linspace(0.0, 1.0, TABLE_N) ** 2) * x_top
    T = apply_display(luts, np.repeat(xs[:, None], 3, axis=1))
    return {"T": T.astype(np.float32), "x_top": x_top}


def apply_table(tab, lin):
    lin = np.asarray(lin, dtype=np.float32)
    u = np.sqrt(np.clip(lin * np.float32(1.0 / tab["x_top"]), 0.0, 1.0)) * np.float32(TABLE_N - 1)
    i = (u + np.float32(0.5)).astype(np.int32)
    out = np.empty(lin.shape, dtype=np.float32)
    T = tab["T"]
    for c in range(3):
        out[..., c] = T[i[..., c], c]
    return out


def compose_fast(still, fB, B, delta, tab):
    """Like compose, with prepared f(B) and table (float32)."""
    new = np.maximum(np.asarray(B, dtype=np.float32) + np.asarray(delta, dtype=np.float32), 0.0)
    return np.clip(np.asarray(still, dtype=np.float32) + apply_table(tab, new) - fB, 0.0, 1.0)


# ------------------------------------------------------------------ material per object
def calibrate(objs, ok, lights):
    """objs (gh, gw) object number per grid point (-1 = none), ok (gh, gw)
    valid. lights: [{"L": (gh, gw, 3) pass in the grid, "E": (gh, gw), "P":
    (gh, gw), "c": (3,)}] -- lights with their own pass, state at pause.
    Returns {"obj": {o: (A, S)}, "all": (A, S)} or None (no light has an effect).
    A, S each (3,): L ~ c * (A * E + S * P)."""
    objs = np.asarray(objs)
    ok = np.asarray(ok, dtype=bool)
    rows = []
    for Lt in lights:
        L = np.asarray(Lt["L"], dtype=np.float64)
        E = np.asarray(Lt["E"], dtype=np.float64)
        P = np.asarray(Lt["P"], dtype=np.float64)
        c = np.asarray(Lt["c"], dtype=np.float64).reshape(3)
        e_t = LIT_FRAC * max(float(np.nanmax(E)) if E.size else 0.0, 1e-30)
        p_t = LIT_FRAC * max(float(np.nanmax(P)) if P.size else 0.0, 1e-30)
        m = ok & np.isfinite(L).all(-1) & ((E > e_t) | (P > p_t))
        if m.any():
            rows.append((objs[m], L[m], E[m], P[m], c))
    if not rows:
        return None
    O = np.concatenate([r[0] for r in rows])
    L = np.concatenate([r[1] for r in rows])
    E = np.concatenate([r[2] for r in rows])
    P = np.concatenate([r[3] for r in rows])
    Cc = np.concatenate([np.broadcast_to(r[4], (len(r[0]), 3)) for r in rows])

    def solve(sel):
        A, S = np.zeros(3), np.full(3, np.nan)
        for ch in range(3):
            e, p, l = E[sel] * Cc[sel, ch], P[sel] * Cc[sel, ch], L[sel, ch]
            ee, pp, ep = float(e @ e), float(p @ p), float(e @ p)
            le, lp = float(l @ e), float(l @ p)
            det = ee * pp - ep * ep
            if pp > 1e-30 and det > 1e-12 * max(ee * pp, 1e-30):
                a, s = (le * pp - lp * ep) / det, (lp * ee - le * ep) / det
                if a < 0:
                    a, s = 0.0, max(lp / pp, 0.0)
                elif s < 0:
                    a, s = max(le / ee, 0.0) if ee > 0 else 0.0, 0.0
            else:
                a, s = (max(le / ee, 0.0) if ee > 1e-30 else 0.0), np.nan
            A[ch], S[ch] = a, s
        return A, S

    allA, allS = solve(np.ones(len(O), dtype=bool))
    if not np.isfinite(allS).all():
        allS = np.where(np.isfinite(allS), allS, 0.0)
    out = {}
    for o in np.unique(O):
        sel = O == o
        if o < 0 or sel.sum() < MIN_CELLS:
            continue
        A, S = solve(sel)
        out[int(o)] = (A, np.where(np.isfinite(S), S, allS))
    return {"obj": out, "all": (allA, allS)}


def estimate(model, objs, E, P, c, cd=None):
    """Estimated effect (gh, gw, 3) of a light: c * (A_o E + S_o P).
    cd (0.44.4.19): own colour for the diffuse part (mean of the light
    surface -- the reflection already has its pattern in P)."""
    objs = np.asarray(objs)
    A = np.broadcast_to(model["all"][0], objs.shape + (3,)).copy()
    S = np.broadcast_to(model["all"][1], objs.shape + (3,)).copy()
    for o, (a, s) in model["obj"].items():
        m = objs == o
        A[m], S[m] = a, s
    c = np.asarray(c, dtype=np.float64).reshape(3)
    cd = c if cd is None else np.asarray(cd, dtype=np.float64).reshape(3)
    return cd * A * np.asarray(E, dtype=np.float64)[..., None] + c * S * np.asarray(P, dtype=np.float64)[..., None]


# ------------------------------------------------------------------ without passes (0.44.4.19)
# Leonard: "why does the light need the light passes? I only want an
# estimate of the new lights" -- "all right". The brightness is computed
# instead of measured: Octane takes radiance x lightCol (facts), matte surfaces
# return albedo / pi of it, reflections reflectance x luminance.
# The display comes from the camera imager (exposure, curve, gamma).
# Live against Octane (Untitled_2, spot on the pedestal, albedo 0.62): measured
# 0.137 per unit, computed 0.197 -- factor 1.4.
REFL = {"matte": 0.0, "glossy": 0.05, "metal": None, "glass": 0.05, "unknown": 0.03, "emissive": 0.0}
DIFFUSE = {"matte": True, "glossy": True, "metal": False, "glass": False, "unknown": True, "emissive": False}
ALBEDO_DEFAULT = 0.5
PHYS_K = 0.7               # measured live / computed (spot on the pedestal, see above)


def physical_model(cls, cols, diff_w, spec_w, refls=None):
    """Values per object like calibrate ({"obj": {o: (A, S)}, "all": (A, S)}),
    from material class and colour. cls/cols per object number (list);
    diff_w/spec_w: weights that sketch_raw has already multiplied E and P
    by (divided out here)."""
    out = {}
    for o, c in enumerate(cls):
        col = cols[o] if o < len(cols) and cols[o] is not None else None
        if col is None and c == "metal" and refls is not None and o < len(refls) and refls[o] is not None:
            col = refls[o]
        rgb = np.asarray(col if col is not None else (ALBEDO_DEFAULT,) * 3, dtype=np.float64).reshape(3)
        rgb = np.clip(rgb, 0.0, 1.0)
        dw = float(diff_w.get(c, 1.0))
        sw = float(spec_w.get(c, 1.0))
        A = PHYS_K * rgb / math.pi / dw if (DIFFUSE.get(c, True) and dw > 1e-6) else np.zeros(3)
        r = REFL.get(c, 0.03)
        own = refls[o] if refls is not None and o < len(refls) else None
        if own is not None:                              # 0.44.4.20: Modo's material
            refl = np.clip(np.asarray(own, dtype=np.float64).reshape(3), 0.0, 1.0)
        else:
            refl = rgb if r is None else np.full(3, float(r))
        S = refl / sw if sw > 1e-6 else np.zeros(3)
        out[o] = (A, S)
    allv = (np.full(3, PHYS_K * ALBEDO_DEFAULT / math.pi), np.full(3, 0.03))
    return {"obj": out, "all": allv}


CHROME_REFL = 0.9          # 0.44.4.21: sketch "as on chrome" -- reflection everywhere, no diffuse


KEEP_TOP = 0.92           # 0.44.4.21: brightest part of the new at most this bright (displayed)
KEEP_PCT = 99.5


def keep_scale(luts, delta, B=None, top=KEEP_TOP, pct=KEEP_PCT):
    """Factor (<= 1) for delta so gradients stay visible: the brightest
    part of B + delta (percentile pct where delta has an effect) lands on top (displayed)
    instead of white. 1 if nothing clips anyway."""
    delta = np.asarray(delta, dtype=np.float64)
    dm = delta.max(-1)
    if dm.size == 0 or float(dm.max()) <= 1e-9:
        return 1.0
    m = dm > 0.02 * float(dm.max())
    lin_top = min(float(np.interp(top, np.maximum.accumulate(ys), xs)) for xs, ys in luts)
    base = np.asarray(B, dtype=np.float64).max(-1)[m] if B is not None else np.zeros(int(m.sum()))
    room = np.maximum(lin_top - base, lin_top * 0.25)     # headroom above what is already there
    need = float(np.percentile(dm[m] / room, pct))
    return 1.0 if need <= 1.0 else 1.0 / need


# 0.51.5 (Leonard: "the lights are still far too bright when created" --
# "automatically just below white"): a new light gets the strength at
# which the brightest part of its effect (percentile pct where it acts) reaches
# top with the camera exposure -- above what is already there (base).
AUTO_TOP = 0.90
AUTO_PCT = 99.5
AUTO_MIN_CELLS = 4
AUTO_RANGE = (1e-4, 1e7)


def lin_top(luts, top=AUTO_TOP):
    """Linear value that appears as top (displayed) with these curves
    (smallest over the channels)."""
    return min(float(np.interp(top, np.maximum.accumulate(ys), xs)) for xs, ys in luts)


def auto_intensity(lin1, luts, base=None, top=AUTO_TOP, pct=AUTO_PCT, rng=AUTO_RANGE):
    """Strength I at which base + I * lin1, where lin1 has an effect, reaches top
    displayed at percentile pct. lin1: effect per unit (..., 3) linear;
    base: what is already there (same shape) or None. None if lin1 has no
    effect anywhere."""
    lin1 = np.asarray(lin1, dtype=np.float64)
    dm = lin1.max(-1).reshape(-1)
    if dm.size == 0 or not np.isfinite(dm).all() or float(dm.max()) <= 1e-12:
        return None
    m = dm > LIT_FRAC * 0.5 * float(dm.max())
    if int(m.sum()) < AUTO_MIN_CELLS:
        m = dm >= np.sort(dm)[-min(AUTO_MIN_CELLS, dm.size)]
    lt = lin_top(luts, top)
    b = np.zeros(int(m.sum())) if base is None else \
        np.asarray(base, dtype=np.float64).reshape(-1, 3).max(-1)[m]
    room = np.maximum(lt - b, lt * 0.25)
    need = float(np.percentile(dm[m] / room, pct))
    if need <= 1e-30:
        return None
    return float(min(max(1.0 / need, rng[0]), rng[1]))


def chrome_model():
    """Values per object (like physical_model) for a chrome surface everywhere."""
    return {"obj": {}, "all": (np.zeros(3), np.full(3, CHROME_REFL))}


def _srgb(x):
    x = np.maximum(x, 0.0)
    return np.where(x <= 0.0031308, 12.92 * x, 1.055 * np.power(np.maximum(x, 1e-12), 1.0 / 2.4) - 0.055)


# Octane camera response (oc_response): 400 linear, 401 sRGB, 402 gamma 1.8,
# 403 gamma 2.2; others (film curves) approximately sRGB
RESPONSES = {"r400": "linear", "r401": "srgb", "r402": 1.8, "r403": 2.2}


def imager_curve(x, exposure=1.0, gamma=1.0, response="r401", wb=(1.0, 1.0, 1.0), hc=0.0):
    """Displayed (0..1) from linear (..., 3) like Octane's imager (approximation)."""
    x = np.maximum(np.asarray(x, dtype=np.float64), 0.0) * float(exposure)
    x = x * np.asarray(wb, dtype=np.float64).reshape(3)
    if hc > 0.0:                                         # softer highlights (approximation)
        x = x / (1.0 + float(hc) * x)
    r = RESPONSES.get(str(response), "srgb")
    if r == "linear":
        y = x
    elif r == "srgb":
        y = _srgb(x)
    else:
        y = np.power(x, 1.0 / float(r))
    if gamma and abs(float(gamma) - 1.0) > 1e-6:
        y = np.power(np.maximum(y, 0.0), 1.0 / float(gamma))
    return np.clip(y, 0.0, 1.0)


def imager_luts(n=480, **kw):
    """Curves per channel in the format of fit_display."""
    xs = np.concatenate([[0.0], np.geomspace(1e-6, 1e4, n)])
    Y = imager_curve(np.repeat(xs[:, None], 3, axis=1), **kw)
    return [(xs, Y[:, c]) for c in range(3)]


def linearize(luts, disp):
    """Inverse: displayed image (h, w, 3) -> linear. Where the curve is flat
    at the top (white), the first value there."""
    disp = np.asarray(disp, dtype=np.float64)
    out = np.empty(disp.shape)
    for c in range(3):
        xs, ys = luts[c]
        ys_u, i = np.unique(ys, return_index=True)       # strictly increasing for interp
        out[..., c] = np.interp(disp[..., c], ys_u, xs[i])
    return out


def relight_fields(est_old, est_new, ok, gloss=None):
    """(R, Z) in the grid: new = L_old * R + Z. Where the light already had an effect (and
    geometry exists) the ratio, otherwise the estimate; without geometry
    the pass stays as it was (R 1). gloss (mask of glossy surfaces,
    0.44.3.15 live): there the old effect is removed entirely and the estimate added --
    their reflection in the pass is not exactly where the kit computes it
    (glass: refraction, back side), the ratio left it standing."""
    est_old = np.asarray(est_old, dtype=np.float64)
    est_new = np.asarray(est_new, dtype=np.float64)
    ok = np.asarray(ok, dtype=bool)
    lum_o = est_old.mean(-1)
    t = LIT_FRAC * max(float(lum_o.max()) if lum_o.size else 0.0, 1e-30)
    lit = (lum_o > t)[..., None]
    R = np.where(lit, np.clip(est_new / np.maximum(est_old, 1e-30), 0.0, RATIO_MAX), 0.0)
    Z = np.where(lit, 0.0, est_new)
    if gloss is not None:
        g = np.asarray(gloss, dtype=bool)[..., None]
        R = np.where(g, 0.0, R)
        Z = np.where(g, est_new, Z)
    R = np.where(ok[..., None], R, 1.0)
    Z = np.where(ok[..., None], Z, 0.0)
    return R, Z


GLASS_T = 0.85             # 0.44.4.18: glass lets this much of the light behind it through (estimate)


def fill_through(d, mask, ok=None, t=GLASS_T):
    """0.44.4.18 (Leonard: dark block over the bottle): new lights without
    their own pass are estimated; in the render glass mostly shows the light
    behind it, the estimate only its surface (almost black). Here per
    grid row the light left and right of the glass (linear in between),
    times t, is added. d (gh, gw, 3), mask (gh, gw) glass. Returns a new field."""
    d = np.asarray(d, dtype=np.float64)
    mask = np.asarray(mask, dtype=bool)
    if mask.shape != d.shape[:2] or not mask.any():
        return d
    src = ~mask if ok is None else (~mask & np.asarray(ok, dtype=bool))
    out = d.copy()
    cols = np.arange(d.shape[1])
    for j in np.nonzero(mask.any(1))[0]:
        s_ = src[j]
        if s_.sum() < 1:
            continue
        m = mask[j]
        xs = cols[s_]
        for c in range(d.shape[2]):
            out[j, m, c] += t * np.interp(cols[m], xs, d[j, s_, c])
    return out


def compose(still, base, delta, luts):
    """Displayed image (h, w, 3) 0..1: still + f(base + delta) - f(base)."""
    still = np.asarray(still, dtype=np.float64)
    base = np.asarray(base, dtype=np.float64)
    delta = np.asarray(delta, dtype=np.float64)
    out = np.clip(still, 0.0, 1.0).copy()
    m = (delta != 0.0).any(-1)                       # only where something changes
    if m.any():
        b, n = base[m], np.maximum(base[m] + delta[m], 0.0)
        out[m] = np.clip(still[m] + apply_display(luts, n) - apply_display(luts, b), 0.0, 1.0)
    return out
