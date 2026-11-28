# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""What the render camera can see: evaluated visibility and mesh instances
(0.43.9.1, found in the Quira production scene).

* `visible` follows the active render pass (motif passes switch whole
  product groups to allOff), so it is read through ChannelRead, not
  channel.get() (that returns the base value).
* allOff on a parent hides every child; off hides the item only.
* Products are often mesh instances (meshInst): no geometry of their own,
  the source mesh's geometry with the instance's world matrix.

Read only (no commands).
"""

import lx
import modo

VIS_OFF, VIS_ALLOFF = 2, 3          # visible: 0 default, 1 on, 2 off, 3 allOff (live 2026-11-03)
MESH_TYPES = ("mesh", "meshInst")


def reader(scene):
    """ChannelRead of the evaluated scene at the current time."""
    return lx.object.ChannelRead(scene.scene.Channels(None, lx.service.Selection().GetTime()))


def eval_int(rd, item, chan):
    try:
        it = item.internalItem
        idx = it.ChannelLookup(chan)
        return rd.Integer(it, idx) if idx >= 0 else None
    except Exception:
        return None


def hidden(scene, item, rd=None):
    """True if the item does not render in the current pass: its own
    visible is off/allOff, a parent is allOff, or its render switch is off."""
    rd = rd or reader(scene)
    if eval_int(rd, item, "visible") in (VIS_OFF, VIS_ALLOFF):
        return True
    try:
        if str(item.channel("render").get()).lower() == "off":
            return True
    except Exception:
        pass
    p = item.parent
    n = 0
    while p is not None and n < 64:
        if eval_int(rd, p, "visible") == VIS_ALLOFF:
            return True
        p = p.parent
        n += 1
    return False


def source_mesh(item, depth=4):
    """The mesh whose geometry an item shows (itself for a mesh, the source
    for an instance, also through instances of instances) or None."""
    it = item
    for _i in range(depth):
        if it is None:
            return None
        if it.type == "mesh":
            return it
        try:
            src = it.itemGraph("meshInst").reverse()
            it = src[0] if src else None
        except Exception:
            return None
    return None


def world_box_points(item):
    """The 8 world corners of an item's geometry (mesh or instance) or []."""
    src = source_mesh(item)
    if src is None:
        return []
    b = modo.Mesh(src).geometry.boundingBox
    M = lx.object.Matrix(item.channel("worldMatrix").get()).Get4()
    pts = []
    for x in (b[0][0], b[1][0]):
        for y in (b[0][1], b[1][1]):
            for z in (b[0][2], b[1][2]):
                pts.append(tuple(x * M[0][k] + y * M[1][k] + z * M[2][k] + M[3][k] for k in range(3)))
    return pts


def mesh_items(scene):
    """Meshes and mesh instances of the scene."""
    out = []
    for t in MESH_TYPES:
        try:
            out += list(scene.iterItems(t))
        except Exception:
            pass
    return out
