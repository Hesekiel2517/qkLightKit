#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_package.py
#
# Channel package "qkLight". A studio light is a plain locator with
# this package (item.addPackage qkLight) -- no item type of its own:
#   + types, ranges and defaults in ONE place (studio_config.RIG_CHANNELS)
#   + item.duplicate copies the channels cleanly
#   + a locator stays a locator: transform, item list, selection as usual
#   + native panel filter possible: item.withPackageIsSelected qkLight
# Known limit: desc.set_hint() for popups fails for Python packages
# (Modo bug tp#498071, see SDK example MeasureArray.py). The group is
# therefore an integer channel; the popup comes from studio.group.
#
# Registration only happens when Modo starts. Without a restart after
# installation, studio_config.make_rig() creates the same channels as
# user channels (fallback).

import traceback

import lx
import lxu.meta

import studio_config as SC

_TYPES = {
    "float": lx.symbol.sTYPE_FLOAT,
    "boolean": lx.symbol.sTYPE_BOOLEAN,
    "integer": lx.symbol.sTYPE_INTEGER,
}


def _init(desc, table):
    for (name, typ, default, mn, mx, _user) in table:
        desc.add(name, _TYPES[typ])
        if default:
            desc.default_val(float(default) if typ == "float" else int(default))
        if mn is not None:
            desc.set_min(float(mn) if typ == "float" else int(mn))
        if mx is not None:
            desc.set_max(float(mx) if typ == "float" else int(mx))


class Channels(lxu.meta.Channels):
    def init_chan(self, desc):
        _init(desc, SC.RIG_CHANNELS)


class StudioChannels(lxu.meta.Channels):
    """0.43.6: on the folder "qkLight Studio" -- the active look (qkLook)."""
    def init_chan(self, desc):
        _init(desc, SC.STUDIO_CHANNELS)


for _cls, _name, _table in ((Channels, SC.PACKAGE, SC.RIG_CHANNELS),
                            (StudioChannels, SC.STUDIO_PACKAGE, SC.STUDIO_CHANNELS)):
    try:
        lxu.meta.MetaRoot(lxu.meta.Meta_Channels(_cls), lxu.meta.Meta_Package(_name))
        SC.log("Package '%s' registered (%d channels)" % (_name, len(_table)))
    except Exception as e:
        SC.log("Package '%s' NOT registered:\n%s"
               % (_name, "".join(traceback.format_exception(type(e), e, e.__traceback__))))
