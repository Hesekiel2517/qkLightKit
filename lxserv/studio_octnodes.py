#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_octnodes.py  --  0.45.1 Octane graphs (Plan 0.45, 4.8: "Octane
# graphs following the YT Bridge 2 pattern", "values that follow Modo channels
# (spot angle, look weights) via translator nodes instead of written directly")
#
# Facts (StudioLightKit_Modo-Octane-Fakten, live 2026-10-28/11-03):
#   * A Modo channel cannot be linked directly to an Octane pin (the
#     value does not arrive), but it can via an Octane value node in between:
#     Modo channel -> input of the value node, its "output" -> Octane pin.
#   * The translator must match the pin type: PT_FLOAT <- cmOctaneFloat
#     ("float.X"), PT_TEXTURE <- cmOctaneFloattexture ("value"). A wrong
#     type opens a modal Octane dialog ("Invalid pin connection ...")
#     and blocks Modo -- hence only pins from the table below.
#   * Nodes via scene.addItem(type); links via channel.link add.
#   * Modo's evaluation still shows the stored value on the Octane pin --
#     only a render shows whether the link works.
# Pattern after YT Bridge 2 (ytmodo/nodegraph.py, Octane part by Leonard, MIT);
# rewritten here, without removeItems (kit rule: delete one by one, targeted).

import studio_config as SC

TAG_XROLE = "octxlat"                    # TAG_ROLE of the translator nodes

# (node type, pin) -> "float" | "texture"  (pin types from YT Bridge octane_pins.json)
PIN_TYPES = {
    ("cmOctaneSpotlightTexture", "coneAngle"): "float",
    ("cmOctaneSpotlightTexture", "hardness"): "float",
    ("cmOctaneImage", "power"): "texture",
}
TRANSLATOR = {
    "float": ("cmOctaneFloat", "float.X"),
    "texture": ("cmOctaneFloattexture", "value"),
}


def pin_kind(node, pin):
    """"float" / "texture" for a known pin, otherwise None."""
    try:
        return PIN_TYPES.get((node.type, pin))
    except Exception:
        return None


def translator_for(kind):
    return TRANSLATOR.get(kind)


def _alive(scene, ident):
    if not ident:
        return None
    try:
        return scene.item(ident)
    except Exception:
        return None


def driven_by(node, pin, xlat):
    """True if xlat:output feeds node:pin."""
    if node is None or xlat is None:
        return False
    return any(it.id == xlat.id and c == "output" for it, c in SC.link_sources(node, pin))


def drive(scene, src, src_chan, node, pin, name, existing=None):
    """src:src_chan via a translator to node:pin. existing = ident of an
    existing translator (is reused). Returns the translator or
    None (unknown pin, missing channel, link not created)."""
    kind = pin_kind(node, pin)
    if kind is None:
        SC.log("Octane graph: pin %s.%s is not in the kit's table -- not linked" % (node.type, pin))
        return None
    typ, inp = TRANSLATOR[kind]
    if not SC.has_chan(src, src_chan):
        SC.log("Octane graph: %s has no channel %s" % (src.name, src_chan))
        return None
    x = _alive(scene, existing)
    if x is not None and x.type != typ:
        x = None
    if x is None:
        x = scene.addItem(typ)
        x.name = name
        SC.set_tag(x, SC.TAG_ROLE, TAG_XROLE)
    if not any(it.id == src.id and c == src_chan for it, c in SC.link_sources(x, inp)):
        if not SC.link(src, src_chan, x, inp):
            return None
    if not driven_by(node, pin, x):
        if not SC.link(x, "output", node, pin):
            return None
    return x


def undrive(scene, node, pin, xlat):
    """Remove the link translator -> pin and delete the translator."""
    if xlat is None:
        return
    try:
        if node is not None and driven_by(node, pin, xlat):
            SC.unlink(xlat, "output", node, pin)
    except Exception as e:
        SC.log("Octane graph: %s" % e)
    SC._delete([xlat.id])


def graph(node, pins):
    """{pin: [(source, channel)]} -- for inspection (self-test, debugging)."""
    return {p: [(it.name, c) for it, c in SC.link_sources(node, p)] for p in pins}
