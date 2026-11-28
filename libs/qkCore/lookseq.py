# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Look sequence: looks over time with cuts and crossfades (0.48.0).

Pure Python, no Modo. A sequence is a list of segments; segment i starts at
frame `start` with a transition from the previous segment's look:

    cut   the new look is on from `start` on
    fade  over `length` frames the two looks crossfade (weights 1-t / t,
          t = ease((f - start) / length)); light adds linearly, so this is
          a photographic dissolve
    glide (0.48.4) the same weights; pairs of lights move from A to B
          (qkCore.lookglide, keys written by studio_lookseq)

The first segment has no transition (its look is on before and from its
start). Each look gets a weight 0..1 per frame; drivers multiply the light of
a look by its weight. Weights are written as keys (one key per frame inside
a fade, linear in between), so Modo plays them like any animation: scrubbing,
playing backwards and the render farm all see the same values.
"""

import json

from qkCore import easing as E

MAX_SEQ_LOOK = 15            # weight channels qkLW0..qkLW15 (look ids 0..15)
TRANSITIONS = ("cut", "fade", "glide")    # glide (0.48.4): pairs move, the rest crossfades
EASES = {
    "linear": E.linear,
    "smooth": E.smootherstep,
    "sine": E.ease_in_out_sine,
}
DEFAULT_EASE = "smooth"
CUT_EPS = 0.01               # frames: the key just before a cut


class Segment(object):
    __slots__ = ("look", "start", "trans", "length", "ease")

    def __init__(self, look, start, trans="cut", length=0.0, ease=DEFAULT_EASE):
        self.look = int(look)
        self.start = float(start)
        self.trans = trans if trans in TRANSITIONS else "cut"
        self.length = max(0.0, float(length)) if self.trans != "cut" else 0.0
        self.ease = ease if ease in EASES else DEFAULT_EASE

    def as_dict(self):
        return {"look": self.look, "start": self.start, "trans": self.trans,
                "length": self.length, "ease": self.ease}

    def __repr__(self):
        return "Segment(%d @%g %s %g %s)" % (self.look, self.start, self.trans,
                                             self.length, self.ease)


def normalize(segs):
    """Sorted by start; one segment per start frame (the later one wins);
    the first has no transition; a fade never runs past the next start."""
    by_start = {}
    for s in segs:
        by_start[round(float(s.start), 4)] = s
    out = [by_start[k] for k in sorted(by_start)]
    if out:
        f = out[0]
        out[0] = Segment(f.look, f.start, "cut", 0.0, f.ease)
    for i in range(1, len(out)):
        s = out[i]
        if s.trans in ("fade", "glide") and i + 1 < len(out):
            room = out[i + 1].start - s.start
            if s.length > room:
                out[i] = Segment(s.look, s.start, s.trans, room, s.ease)
        if out[i].trans in ("fade", "glide") and out[i].length <= 0.0:
            out[i] = Segment(s.look, s.start, "cut", 0.0, s.ease)
    return out


def looks_in(segs):
    return sorted(set(s.look for s in segs))


def weights(segs, frame):
    """{look: weight} at `frame` (every look of the sequence, sum 1)."""
    segs = normalize(segs)
    w = dict((k, 0.0) for k in looks_in(segs))
    if not segs:
        return w
    f = float(frame)
    cur = 0
    for i, s in enumerate(segs):
        if f >= s.start:
            cur = i
    s = segs[cur]
    if cur == 0 or s.trans == "cut" or f >= s.start + s.length:
        w[s.look] = 1.0
        return w
    t = EASES[s.ease]((f - s.start) / s.length)
    prev = segs[cur - 1].look
    w[prev] += 1.0 - t
    w[s.look] += t
    return w


def keys(segs):
    """{look: [(frame, weight), ...]} -- keys that reproduce `weights` with
    linear interpolation: at every segment start, one per whole frame inside
    a fade, at its end; a cut gets a key CUT_EPS frames before it."""
    segs = normalize(segs)
    out = dict((k, []) for k in looks_in(segs))
    if not segs:
        return out
    frames = [segs[0].start]
    for s in segs[1:]:
        if s.trans == "cut":
            frames += [s.start - CUT_EPS, s.start]
        else:
            n = int(s.length)
            frames += [s.start + j for j in range(n + 1)]
            if s.length > n:
                frames.append(s.start + s.length)
            frames.append(s.start + s.length)
    seen = []
    for f in frames:
        if not seen or abs(f - seen[-1]) > 1e-6:
            seen.append(f)
    for f in seen:
        w = weights(segs, f)
        for k in out:
            out[k].append((f, w[k]))
    for k in out:                     # drop equal neighbours inside (hold)
        ks = out[k]
        slim = [ks[0]]
        for i in range(1, len(ks) - 1):
            if not (abs(ks[i][1] - ks[i - 1][1]) < 1e-9 and abs(ks[i][1] - ks[i + 1][1]) < 1e-9):
                slim.append(ks[i])
        if len(ks) > 1:
            slim.append(ks[-1])
        out[k] = slim
    return out


def unsupported(segs):
    """Look ids the drivers cannot weight (ids above MAX_SEQ_LOOK)."""
    return [k for k in looks_in(segs) if not 0 <= k <= MAX_SEQ_LOOK]


def to_json(segs):
    return json.dumps([s.as_dict() for s in normalize(segs)], separators=(",", ":"))


def from_json(text):
    try:
        data = json.loads(text or "[]")
    except ValueError:
        return []
    out = []
    for d in data if isinstance(data, list) else []:
        try:
            out.append(Segment(d["look"], d["start"], d.get("trans", "cut"),
                               d.get("length", 0.0), d.get("ease", DEFAULT_EASE)))
        except (KeyError, TypeError, ValueError):
            continue
    return normalize(out)


def add(segs, seg):
    """Insert a segment (same start replaces)."""
    return normalize(list(segs) + [seg])


def remove_at(segs, frame):
    f = round(float(frame), 4)
    return normalize([s for s in segs if round(s.start, 4) != f])


def _bits_sum(mask, lws):
    tot = 0.0
    for k, v in enumerate(lws):
        if (int(mask) >> k) & 1:
            tot += float(v)
    return max(0.0, min(1.0, tot))


def light_weight(seq_on, look, mask, lws, hold=0):
    """Weight of a light (rig channel slLooks = mask: < 0 in all looks,
    otherwise bits of the look ids; 0 = in no look).
    seq_on 0: 1 in the active look `look`, otherwise 0 (as up to 0.47).
    seq_on 1: sum of the look weights lws[k] over its looks, at most 1."""
    m = int(mask)
    if seq_on and int(hold) == 1:          # 0.48.4 glide: holds (moves to its partner)
        return 1.0
    if seq_on and int(hold) == 2:          # 0.48.4 glide: partner waits dark
        return 0.0
    if m < 0:
        return 1.0
    if not seq_on:
        lk = int(look)
        return 1.0 if 0 <= lk <= 30 and (m >> lk) & 1 else 0.0
    return _bits_sum(m, lws)


def look_driver_weight(seq_on, look, look_id, mask, lws):
    """Weight of a look driver (studio/backdrop image of a look):
    mask 0 = only look_id, < 0 = always, otherwise bits (0.43.9 adopt).
    seq_on 1: weight(s) from lws instead of on/off."""
    m = int(mask)
    if m < 0:
        return 1.0
    if not seq_on:
        if m == 0:
            return 1.0 if int(look) == int(look_id) else 0.0
        lk = int(look)
        return 1.0 if 0 <= lk <= 30 and (m >> lk) & 1 else 0.0
    if m == 0:
        k = int(look_id)
        return max(0.0, min(1.0, float(lws[k]))) if 0 <= k < len(lws) else 0.0
    return _bits_sum(m, lws)
