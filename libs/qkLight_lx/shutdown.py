# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Cleanup when Modo quits (0.50.0, review 0.49 A5).

7 of 12 crash reports in one week were crashes on quit. The
MoonRay kit (Raphael Tobar, MIT) found the cause of the same kind of crash: timers,
filters and listeners that outlive Python. Here the parts of the kit register
what has to stop on quit; ``hook()`` attaches this once per session to
``QApplication.aboutToQuit``.

The state lives in qkCore (survives reloading the modules). ``run()``
finally writes ``<temp>/qkLight/last_quit.txt`` -- in the next session this
shows whether the teardown ran.
"""
import os
import tempfile
import time

MARK = "last_quit.txt"


def _state():
    import qkCore
    st = getattr(qkCore, "_qkl_shutdown", None)
    if st is None:
        st = qkCore._qkl_shutdown = {"fns": {}, "hooked": False, "ran": False, "go": None}
    return st


def register(name, fn):
    """fn() runs on quit. The same name replaces (reload)."""
    _state()["fns"][str(name)] = fn


def mark_path():
    return os.path.join(tempfile.gettempdir(), "qkLight", MARK)


def last_quit():
    """Time of the last clean teardown (seconds) or None."""
    try:
        with open(mark_path()) as fh:
            return float(fh.read().strip())
    except Exception:
        return None


def run():
    """Stop everything registered, remove listeners. Swallow errors one by one:
    nothing may raise on quit. Returns the names that ran."""
    st = _state()
    done = []
    for name, fn in list(st["fns"].items()):
        try:
            fn()
            done.append(name)
        except Exception:
            pass
    try:
        from qkLight_lx import events as EV
        EV.uninstall()
        done.append("events")
    except Exception:
        pass
    st["ran"] = True
    try:
        os.makedirs(os.path.dirname(mark_path()), exist_ok=True)
        with open(mark_path(), "w") as fh:
            fh.write("%.0f\n" % time.time())
    except Exception:
        pass
    return done


def hook():
    """Connect aboutToQuit once per session. True if connected."""
    st = _state()
    if st["hooked"]:
        return True
    try:
        from PySide6 import QtWidgets
        app = QtWidgets.QApplication.instance()
        if app is None:
            return False

        def go():
            try:
                from qkLight_lx import shutdown as _S
                _S.run()
            except Exception:
                pass
        st["go"] = go                                    # keep a reference
        app.aboutToQuit.connect(go)
        st["hooked"] = True
        return True
    except Exception:
        return False
