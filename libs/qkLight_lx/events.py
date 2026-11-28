# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# qkLight_lx/events.py  --  0.45.4 events instead of ticks (Plan 0.45, part 4).
#
# A scene listener and a selection listener count changes; the ticks of
# Light Studio, mixer, Plan View, render image and pin watcher only query the
# scene when the counter value has changed (Gate.due).
# The listeners do nothing but count -- Modo calls them in the middle of
# commands, where neither reading nor writing is allowed.
#
# Safety net: a gate still lets through after FALLBACK_S at the latest
# (things without an event: undo, baked images on disk, Octane).
# Without listeners (Modo version, error on registration) token() returns None and
# every gate always lets through -- the old behaviour.

import time

KEYS = ("chan", "items", "sel", "time")
FALLBACK_S = 2.0


def _state():
    """Counters and listeners survive a reload of the module (qkCore)."""
    import qkCore
    st = getattr(qkCore, "_qkl_events", None)
    if st is None:
        st = qkCore._qkl_events = {"n": {k: 0 for k in KEYS}, "on": False, "objs": [], "err": None,
                                   "t": 0.0}
    return st


def bump(key):
    st = _state()
    n = st["n"]
    n[key] = n.get(key, 0) + 1
    st["t"] = time.time()


def token():
    """Counter value (tuple) or None when no listeners are running."""
    st = _state()
    if not st["on"]:
        return None
    n = st["n"]
    return tuple(n.get(k, 0) for k in KEYS)


def available():
    return _state()["on"]


def status():
    st = _state()
    return {"on": st["on"], "counts": dict(st["n"]), "error": st["err"],
            "last_change": st["t"]}


from qkCore.gate import Gate

__all__ = ["KEYS", "FALLBACK_S", "bump", "token", "available", "status", "gate", "install", "uninstall", "Gate"]


def gate(fallback=FALLBACK_S):
    """Gate on the counter value of these listeners."""
    return Gate(token, fallback)


# ------------------------------------------------------------------ Listener
def install():
    """Register listeners once per Modo session. True if they are running."""
    st = _state()
    if st["on"]:
        return True
    try:
        import lx
        import lxifc

        class _Items(lxifc.SceneItemListener):
            def sil_ChannelValue(self, action, item, index):
                bump("chan")

            def sil_ItemAdd(self, item):
                bump("items")

            def sil_ItemRemove(self, item):
                bump("items")

            def sil_ItemParent(self, item):
                bump("items")

            def sil_ItemName(self, item):
                bump("items")

            def sil_ItemTag(self, item):
                bump("items")

            def sil_ItemPackage(self, item):
                bump("items")

            def sil_LinkAdd(self, graph, itemFrom, itemTo):
                bump("items")

            def sil_LinkRemAfter(self, graph, itemFrom, itemTo):
                bump("items")

            def sil_ChanLinkAdd(self, graph, itemFrom, chanFrom, itemTo, chanTo):
                bump("items")

            def sil_ChanLinkRemAfter(self, graph, itemFrom, chanFrom, itemTo, chanTo):
                bump("items")

            def sil_LinkSet(self, graph, itemFrom, itemTo):
                bump("items")

            def sil_ChanLinkSet(self, graph, itemFrom, chanFrom, itemTo, chanTo):
                bump("items")

            def sil_SceneCreate(self, scene):
                bump("items")

            def sil_SceneDestroy(self, scene):
                bump("items")

            def sil_SceneClear(self, scene):
                bump("items")

            def sil_ItemPostDelete(self, scene):
                bump("items")

            def sil_ItemAddChannel(self, item):
                bump("items")

        class _Sel(lxifc.SelectionListener):
            def selevent_Add(self, type, subtType):
                bump("sel")

            def selevent_Remove(self, type, subtType):
                bump("sel")

            def selevent_Current(self, type):
                bump("sel")                       # scene switches too (scene selection)

            def selevent_Time(self, time):
                bump("time")

        svc = lx.service.Listener()
        objs = []
        for cls in (_Items, _Sel):
            o = lx.object.Unknown(cls())
            svc.AddListener(o)
            objs.append(o)
        st["objs"] = objs                         # keep references (else Python collects them)
        st["on"] = True
        st["err"] = None
        return True
    except Exception as e:
        st["err"] = str(e)
        st["on"] = False
        return False


def uninstall():
    st = _state()
    try:
        import lx
        svc = lx.service.Listener()
        for o in st["objs"]:
            try:
                svc.RemoveListener(o)
            except Exception:
                pass
    except Exception:
        pass
    st["objs"] = []
    st["on"] = False
