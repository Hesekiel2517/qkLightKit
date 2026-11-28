"""Safe writing to channels that may be animated (0.47.0).

Found LIVE (5.11.2026, test scene): the TD's ``channel.set(v)`` without a key
on a keyed channel deletes its whole envelope (the same value everywhere,
keys gone). Modo's own ``item.channel``, by contrast, sets a key at the
current frame with auto-key "anim" and keeps the animation.

Rule here, the same for every place in the kit that writes:
- channel has keys          -> key at the current frame (the animation stays).
- channel without keys, auto-key "all" and a kit channel on the rig (``sl...``)
                            -> key at the current frame (like Modo with "all").
- otherwise                 -> as before, without a key.

Internal channels (Octane nodes, layers, driver targets) get no keys even
with auto-key "all", only if they are already animated.
"""

KEY_ALL_PREFIXES = ("sl",)


def autokey_mode():
    """Modo's auto-key: "anim" (default), "all" or "off"."""
    try:
        import lx
        return str(lx.eval("anim.autoKey ?"))
    except Exception:
        return "anim"


def now():
    try:
        import lx
        return lx.service.Selection().GetTime()
    except Exception:
        return 0.0


def is_animated(ch):
    try:
        return bool(ch.isAnimated)
    except Exception:
        return False


def should_key(ch, name=None, mode_fn=autokey_mode):
    if is_animated(ch):
        return True
    name = name if name is not None else getattr(ch, "name", "")
    if str(name).startswith(KEY_ALL_PREFIXES):
        return mode_fn() == "all"
    return False


def write(ch, value, name=None, time_fn=now, mode_fn=autokey_mode, action=None):
    """Writes value; returns "key" or "set"."""
    if should_key(ch, name, mode_fn):
        if action:
            ch.set(value, time_fn(), True, action)
        else:
            ch.set(value, time=time_fn(), key=True)
        return "key"
    if action:
        ch.set(value, time_fn(), False, action)
    else:
        ch.set(value)
    return "set"


# Channel groups for studio.keyLight (what:...). Deliberately only values one
# animates; solo/mute, group, type, looks, pin points are left out.
KEY_GROUPS = (
    ("place",  ("slAzimuth", "slElevation", "slDistance", "slRotation",
                "slAimYaw", "slAimPitch", "slLPX", "slLPY", "slLPZ")),
    ("shape",  ("slSize", "slStretch", "slHardness", "slFeather", "slBeam",
                "slSpotMix", "slGridAngle", "slGridSoft")),
    ("level",  ("slIntensity",)),
    ("colour", ("slKelvin", "slTintR", "slTintG", "slTintB")),
)
KEY_WHAT = tuple(n for n, _c in KEY_GROUPS) + ("all",)


def key_channels(what="all"):
    """Channel names of a group (or several, separated by commas/spaces)."""
    want = [w.strip().lower() for w in str(what or "all").replace(",", " ").split() if w.strip()]
    if not want or "all" in want:
        want = [n for n, _c in KEY_GROUPS]
    bad = [w for w in want if w not in dict(KEY_GROUPS)]
    if bad:
        raise ValueError("unknown key group %s (use %s)" % (", ".join(bad), ", ".join(KEY_WHAT)))
    out = []
    for n, chans in KEY_GROUPS:
        if n in want:
            out.extend(c for c in chans if c not in out)
    return out


def key_now(ch, time_fn=now):
    """Key with the current value at the current frame."""
    t = time_fn()
    ch.set(ch.get(), time=t, key=True)
    return t


def write_vec(vec, values, time_fn=now, mode_fn=autokey_mode):
    """Vector channel of the TD (e.g. ``item.position``): key each component
    as soon as one of them is animated, otherwise set in one go as before."""
    comps = [getattr(vec, a, None) for a in ("x", "y", "z")]
    if any(c is not None and is_animated(c) for c in comps):
        t = time_fn()
        for c, v in zip(comps, values):
            if c is not None:
                c.set(float(v), time=t, key=True)
        return "key"
    vec.set(tuple(values))
    return "set"
