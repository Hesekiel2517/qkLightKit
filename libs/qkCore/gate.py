# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# qkCore/gate.py  --  0.45.4: tick only on change (no Modo; the
# counter value comes from qkLight_lx.events.token via ModoIO.change_token).

import time

FALLBACK_S = 2.0


class Gate(object):
    """Lets a tick through when something has changed.

    tok: function -> counter value or None (None = always through).
    due(extra) -- extra: further things that count (e.g. window size)."""

    def __init__(self, tok=None, fallback=FALLBACK_S, clock=time.time):
        self.tok = tok or (lambda: None)
        self.fallback = float(fallback)
        self.clock = clock
        self.last = object()
        self.t = -1e18
        self.skipped = 0

    def due(self, extra=None):
        try:
            t = self.tok()
        except Exception:
            t = None
        now = self.clock()
        if t is None:
            self.t = now
            return True
        key = (t, extra)
        if key != self.last or now - self.t >= self.fallback:
            self.last = key
            self.t = now
            return True
        self.skipped += 1
        return False

    def reset(self):
        """Next due() is guaranteed to pass."""
        self.last = object()
