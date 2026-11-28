# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_ui.py
#
# Shared UI building blocks for commands. NOT a server (no bless), so that
# several studio_* modules can import it without registering commands
# twice.

import lx
from lxu.command import BasicCommand

import studio_config as SC

NOT_SVC = lx.service.NotifySys()

# (notifier name, argument). select.event: item selection; channel/tag:
# value and tag changes (solo/mute checkmarks, mode radio).
NOTIFIERS_SELECT = [("select.event", "item +ldt")]
# notifier.itemTagChanged "+t" is documented in the Modo SDK sample
# cmd_SelSetHelper. Solo/mute checkmarks update anyway, because the toggle
# itself fires a command event.
NOTIFIERS_VALUES = NOTIFIERS_SELECT + [
    ("notifier.itemTagChanged", "+t"),
]
_NOTIFIER_WARNED = set()



class _Notifying(BasicCommand):
    """Mixin: registers the notifiers listed in NOTIFIERS."""
    NOTIFIERS = NOTIFIERS_SELECT

    # Separate notifier list per client (several forms can show the same
    # command; a shared list would orphan clients).
    def cmd_NotifyAddClient(self, argument, obj):
        if not hasattr(self, "_clients"):
            self._clients = {}
        spawned = []
        for name, arg in self.NOTIFIERS:
            try:
                n = NOT_SVC.Spawn(name, arg)
                n.AddClient(obj)
                spawned.append(n)
            except Exception as e:
                if name not in _NOTIFIER_WARNED:
                    _NOTIFIER_WARNED.add(name)
                    SC.log("Notifier %s n/a: %s" % (name, e))
        self._clients[obj.__peekobj__()] = spawned

    def cmd_NotifyRemoveClient(self, obj):
        clients = getattr(self, "_clients", {})
        for n in clients.pop(obj.__peekobj__(), []):
            try:
                n.RemoveClient(obj)
            except Exception:
                pass


