# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Glide between two looks (0.48.4): lights move instead of crossfading.

Pure Python, no Modo. Decided 28.10. ("gliding and crossfading should both
work"); interpolation as agreed then:

    direction        arc on the sphere (slerp of the az/el directions)
    size, stretch    logarithmic
    intensity        in stops (logarithmic)
    colour temp.     in mired (1e6 / K)
    rotation         shortest way round
    everything else  linear

Pairs: a light of look B that is a version (copy) of a light of look A is
its partner; the rest is paired by similarity (same kind, close direction
and size). Unpaired lights crossfade as before.
"""

import math

GLIDE_CHANS = ("slAzimuth", "slElevation", "slSize", "slStretch", "slRotation",
               "slIntensity", "slKelvin", "slHardness", "slFeather", "slDistance",
               "slBeam", "slTintR", "slTintG", "slTintB")
LOG_CHANS = ("slSize", "slStretch", "slIntensity")
MAX_PAIR_ANGLE = 100.0        # degrees: further apart -> no pair (crossfade)


def _dir(az, el):
    a, e = math.radians(az), math.radians(el)
    return (math.cos(e) * math.sin(a), math.sin(e), math.cos(e) * math.cos(a))


def _azel(v, az_ref):
    x, y, z = v
    el = math.degrees(math.asin(max(-1.0, min(1.0, y))))
    if abs(x) < 1e-12 and abs(z) < 1e-12:
        return az_ref, el                         # pole: keep azimuth
    az = math.degrees(math.atan2(x, z))
    while az - az_ref > 180.0:                   # continuous with the previous value
        az -= 360.0
    while az - az_ref < -180.0:
        az += 360.0
    return az, el


def angle(a_az, a_el, b_az, b_el):
    u, v = _dir(a_az, a_el), _dir(b_az, b_el)
    d = max(-1.0, min(1.0, sum(p * q for p, q in zip(u, v))))
    return math.degrees(math.acos(d))


def slerp_dir(a_az, a_el, b_az, b_el, t):
    """Direction on the arc between a and b (degrees), azimuth continuous from a."""
    u, v = _dir(a_az, a_el), _dir(b_az, b_el)
    d = max(-1.0, min(1.0, sum(p * q for p, q in zip(u, v))))
    om = math.acos(d)
    if om < 1e-9:
        w = [p + (q - p) * t for p, q in zip(u, v)]
    elif om > math.pi - 1e-6:                    # opposite direction: over the top
        if t <= 0.5:
            return slerp_dir(a_az, a_el, a_az, 90.0, t * 2.0)
        mid_az, _e = _azel(_dir(a_az, 90.0), a_az)
        return slerp_dir(mid_az, 90.0, b_az, b_el, t * 2.0 - 1.0)
    else:
        s = math.sin(om)
        ka, kb = math.sin((1.0 - t) * om) / s, math.sin(t * om) / s
        w = [ka * p + kb * q for p, q in zip(u, v)]
    n = math.sqrt(sum(c * c for c in w)) or 1.0
    return _azel([c / n for c in w], a_az)


def _lerp(a, b, t):
    return a + (b - a) * t


def _loglerp(a, b, t):
    if a > 0.0 and b > 0.0:
        return math.exp(_lerp(math.log(a), math.log(b), t))
    return _lerp(a, b, t)


def _angle_lerp(a, b, t):
    d = (b - a + 180.0) % 360.0 - 180.0
    return a + d * t


def values(va, vb, t):
    """Channel values at t (0 = va, 1 = vb; t already eased). Only channels
    that both have; Kelvin only if both use Kelvin."""
    out = {}
    if "slAzimuth" in va and "slAzimuth" in vb:
        az, el = slerp_dir(va["slAzimuth"], va.get("slElevation", 0.0),
                           vb["slAzimuth"], vb.get("slElevation", 0.0), t)
        out["slAzimuth"], out["slElevation"] = az, el
    for c in GLIDE_CHANS:
        if c in ("slAzimuth", "slElevation") or c not in va or c not in vb:
            continue
        a, b = float(va[c]), float(vb[c])
        if c == "slKelvin":
            if not (va.get("slUseKelvin", 1) and vb.get("slUseKelvin", 1)) or a <= 0 or b <= 0:
                continue
            out[c] = 1.0e6 / _lerp(1.0e6 / a, 1.0e6 / b, t)
        elif c in LOG_CHANS:
            out[c] = _loglerp(a, b, t)
        elif c == "slRotation":
            out[c] = _angle_lerp(a, b, t)
        else:
            out[c] = _lerp(a, b, t)
    return out


def changed(va, vb, eps=1e-6):
    """Channels that change while gliding."""
    v0, v1 = values(va, vb, 0.0), values(va, vb, 1.0)
    return [c for c in GLIDE_CHANS if c in v0 and abs(v0[c] - v1[c]) > eps]


def pair(la, lb, max_angle=MAX_PAIR_ANGLE):
    """Pairs (a, b) from two lists of lights (dicts: id, kind, origin,
    slAzimuth, slElevation, slSize). Versions (origin) first, then by
    similarity within the same kind. Returns (pairs, rest_a, rest_b)."""
    rest_a, rest_b = list(la), list(lb)
    pairs = []

    def take(a, b):
        pairs.append((a, b))
        rest_a.remove(a)
        rest_b.remove(b)

    for b in list(rest_b):                         # versions
        for a in rest_a:
            if a.get("kind") != b.get("kind"):
                continue
            ka, kb = a.get("origin") or a["id"], b.get("origin") or b["id"]
            if b.get("origin") == a["id"] or a.get("origin") == b["id"] or (ka == kb):
                take(a, b)
                break
    cand = []
    for a in rest_a:
        for b in rest_b:
            if a.get("kind") != b.get("kind"):
                continue
            ang = angle(a.get("slAzimuth", 0.0), a.get("slElevation", 0.0),
                        b.get("slAzimuth", 0.0), b.get("slElevation", 0.0))
            if ang > max_angle:
                continue
            sa, sb = max(1e-3, a.get("slSize", 20.0)), max(1e-3, b.get("slSize", 20.0))
            cand.append((ang + 30.0 * abs(math.log(sb / sa)), a["id"], b["id"], a, b))
    cand.sort(key=lambda c: c[:3])
    for _cost, _ia, _ib, a, b in cand:
        if a in rest_a and b in rest_b:
            take(a, b)
    return pairs, rest_a, rest_b


# ---------------------------------------------------------------- Plan (0.48.4)
HOLD_NORMAL, HOLD_ON, HOLD_OFF = 0, 1, 2      # rig channel slSeqHold (driver seqHold)
EPS = 0.01                                    # frames: key just before/after a switch


def _in(mask, look):
    m = int(mask)
    return m < 0 or bool((m >> int(look)) & 1)


def plan(segs, lights, ease_fns):
    """Keys for gliding. segs: normalised lookseq.Segment list; lights:
    dicts with id, kind, origin, mask, ok (may glide), values {channel: value};
    ease_fns: {name: f(x)}. Returns {rig_id: {"hold": [(frame, int)],
    "chans": {channel: [(frame, value)]}, "anchor": frame}} and the pairs
    [(section, a_id, b_id)].

    During a glide light a from look A holds (hold 1) and moves to
    the values of its partner b from look B; b stays dark (hold 2). At the end
    b takes over at the same place (hold 0, weight of B = 1), a jumps back
    invisibly (dark) to its own values."""
    by_id = dict((L["id"], L) for L in lights)
    ev = {}
    pairs_out = []

    def rig(i):
        return ev.setdefault(i, {"hold": [], "chans": {}, "anchor": None})

    for k in range(1, len(segs)):
        s = segs[k]
        if s.trans != "glide" or s.length <= 0:
            continue
        A, B = segs[k - 1].look, s.look
        la = [dict(L["values"], id=L["id"], kind=L.get("kind"), origin=L.get("origin"))
              for L in lights if L.get("ok") and _in(L["mask"], A) and not _in(L["mask"], B)]
        lb = [dict(L["values"], id=L["id"], kind=L.get("kind"), origin=L.get("origin"))
              for L in lights if L.get("ok") and _in(L["mask"], B) and not _in(L["mask"], A)]
        pairs, _ra, _rb = pair(la, lb)
        ease = ease_fns.get(s.ease) or (lambda x: x)
        t0, t1 = s.start, s.start + s.length
        for a, b in pairs:
            va, vb = by_id[a["id"]]["values"], by_id[b["id"]]["values"]
            chans = changed(va, vb)
            pairs_out.append((k, a["id"], b["id"]))
            ra, rb = rig(a["id"]), rig(b["id"])
            for r in (ra, rb):
                if r["anchor"] is None:
                    r["anchor"] = t0 - 1.0
            ra["hold"] += [(t0 - EPS, HOLD_NORMAL), (t0, HOLD_ON), (t1, HOLD_NORMAL)]
            rb["hold"] += [(t0 - EPS, HOLD_NORMAL), (t0, HOLD_OFF), (t1, HOLD_NORMAL)]
            frames = [t0 + j for j in range(int(s.length) + 1)]
            if frames[-1] < t1:
                frames.append(t1)
            for c in chans:
                pts = ra["chans"].setdefault(c, [])
                pts.append((t0 - EPS, float(va[c])))
                for f in frames:
                    x = (f - t0) / s.length
                    pts.append((f, float(values(va, vb, ease(min(1.0, max(0.0, x))))[c])))
                pts.append((t1 + EPS, float(va[c])))
    for r in ev.values():
        r["hold"] = _dedupe(r["hold"])
        for c in list(r["chans"]):
            r["chans"][c] = _dedupe(r["chans"][c])
    return ev, pairs_out


def _dedupe(pts):
    """Sorted by time; same time: the value entered later wins."""
    d = {}
    for f, v in pts:
        d[round(float(f), 6)] = v
    return sorted(d.items())
