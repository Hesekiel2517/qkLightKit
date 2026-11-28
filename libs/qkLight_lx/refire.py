# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""One drag = one undo step (0.44.3.4).

Modo's refire block (`lx.service.Command().RefireBegin/RefireEnd`) replaces
a command inside the block with its next execution (same command, same
target arguments, different value): only the result stays in the undo
history -- like a slider. Measured live (2026-11-04, Modo 17.1):

- The block only holds while the call that began it is running. When a
  Qt event (mouse, timer) returns to Modo, it is closed (`RefireState()`
  0, `RefireEnd` -> CMD_ILLEGAL_REFIRE_END). A drag made of many mouse
  events thus became many undo steps, and relative commands
  (`studio.octaneTune steps:`) added up instead of replacing each other.
- With an inner event loop (`QEventLoop.exec()`) the block stays open,
  mouse and timers keep running, and the replacement works.
- The immediately preceding command is replaced if it has THE SAME NAME --
  even with different target arguments (measured live in 0.44.3.10, the
  earlier note "only same target arguments" was wrong): `studio.set chan:slSize`,
  then `studio.set chan:slStretch` -> the size is back to the old value, even
  in the same call. A different command in between (`studio.aim`,
  `studio.octaneSet`) breaks this. So send several channels per step with
  different commands (ModoIO.set_shape).

Session: begins the block in its own timer call and holds it open with an
inner event loop until `end()` arrives, the drag is no longer alive
(`alive()`) or `MAX_S` has passed. `end(final)` still runs `final` inside
the block. If the drag ends before the block was open (e.g. a drag from a
single script call), `final` runs without a block.
"""
import time

WATCH_MS = 100
MAX_S = 120.0


def _qt():
    from PySide6 import QtCore, QtWidgets
    return QtCore, QtWidgets


_OS = {"fn": None, "tried": False}


def os_buttons():
    """0.45.8: mouse buttons according to the OS (macOS: CGEventSourceButtonState,
    left/right/middle) -- True/False, None if it cannot be queried.

    Found LIVE: Qt reported the left button pressed for minutes, macOS did
    not (a release had bypassed Qt). The pin watcher therefore waited
    forever, backdrop and HDR pins followed no pass or camera change."""
    if not _OS["tried"]:
        _OS["tried"] = True
        try:
            import sys
            if sys.platform == "darwin":
                import ctypes
                import ctypes.util
                lib = ctypes.cdll.LoadLibrary(ctypes.util.find_library("ApplicationServices"))
                f = lib.CGEventSourceButtonState
                f.restype = ctypes.c_bool
                f.argtypes = [ctypes.c_int, ctypes.c_uint32]
                _OS["fn"] = f
        except Exception:
            _OS["fn"] = None
    f = _OS["fn"]
    if f is None:
        return None
    try:
        return any(bool(f(0, b)) for b in (0, 1, 2))   # 0 = combined session state
    except Exception:
        return None


def mouse_down():
    """Button pressed? Qt AND (if it can be queried) the OS must both say so
    -- a stuck Qt state does not count."""
    QtCore, QtWidgets = _qt()
    try:
        qt = QtWidgets.QApplication.mouseButtons() != QtCore.Qt.NoButton
    except Exception:
        return True
    if not qt:
        return False
    osb = os_buttons()
    return True if osb is None else osb


class Session(object):
    """Holds Modo's refire block open over an entire drag."""

    def __init__(self, alive=None, on_close=None, log=None, service=None):
        self.alive = alive
        self.on_close = on_close
        self.log = log or (lambda m: None)
        self._service = service
        self.state = "new"          # new -> starting -> open -> ending -> closed
        self.final = None
        self.loop = None

    def service(self):
        if self._service is not None:
            return self._service
        import lx
        return lx.service.Command()

    def start(self):
        if self.state != "new":
            return
        self.state = "starting"
        QtCore, _W = _qt()
        QtCore.QTimer.singleShot(0, self._run)

    def is_open(self):
        return self.state in ("open", "ending")

    def _run(self):
        if self.state != "starting":
            return                                      # already ended
        QtCore, _W = _qt()
        cs = self.service()
        try:
            cs.RefireBegin()
        except Exception as e:
            self.log("Refire (begin): %s" % e)
            self.state = "closed"
            self._closed()
            return
        self.state = "open"
        self.t0 = time.time()
        self.loop = QtCore.QEventLoop()
        watch = QtCore.QTimer()
        watch.setInterval(WATCH_MS)
        watch.timeout.connect(self._watch)
        watch.start()
        try:
            self.loop.exec()
        finally:
            watch.stop()
            try:
                if self.final is not None:
                    self.final()
            except Exception as e:
                self.log("Refire (last step): %s" % e)
            finally:
                try:
                    cs.RefireEnd()
                except Exception as e:
                    self.log("Refire (end): %s" % e)
                self.state = "closed"
                self.loop = None
                self._closed()

    def _closed(self):
        if self.on_close is not None:
            try:
                self.on_close()
            except Exception as e:
                self.log("Refire (close): %s" % e)

    def _watch(self):
        if self.state != "open":
            return
        dead = False
        try:
            dead = self.alive is not None and not self.alive()
        except Exception:
            dead = True
        if dead or time.time() - self.t0 > MAX_S:
            self.end()

    def end(self, final=None):
        """Drag done: `final` (or None) still inside the block, then close it. If
        the block was never open, `final` runs at once without a block."""
        if self.state == "open":
            self.final = final
            self.state = "ending"
            self.loop.quit()
            # 0.44.4.3 (measured live): if something running in the inner loop
            # pumps events itself (the MCP bridge), exec() did not return
            # after quit() -- the block stayed open
            # (RefireState 2, loopLevel 2) until the dispatcher was interrupted.
            try:
                QtCore, _W = _qt()
                d = QtCore.QAbstractEventDispatcher.instance()
                if d is not None:
                    d.interrupt()
            except Exception:
                pass
            return
        if self.state in ("ending", "closed"):
            return
        self.state = "closed"                           # new/starting: _run does nothing more
        try:
            if final is not None:
                final()
        finally:
            self._closed()
