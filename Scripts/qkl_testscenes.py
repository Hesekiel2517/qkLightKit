#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# Scripts/qkl_testscenes.py  --  test scenes for qkLight Kit + Octane
#
# Builds reproducible test scenes and renders them with Octane:
#   product(scene)        gloss sphere (black, polished), matte cube,
#                         floor disc, camera -- Octane Universal materials
#   render(path)          octane.renderAndSave (synchronous) with few samples
#
# In Modo:  import qkl_testscenes as T; T.scene_area("/path/area.png")
# Every scene_* function expects a NEW, empty scene (run scene.new
# yourself beforehand -- scene.new from within scripts can hang).

import math
import os

import lx
import modo

try:
    from PySide6 import QtWidgets
except Exception:          # without Qt no paste via the clipboard
    QtWidgets = None

SAMPLES = 96
RES = (960, 540)
CANVAS_RADIUS = 6.0      # camera stands inside the studio sphere

# Octane Universal material (NT 130), minimal: only the pins we set
_UNIVERSAL = """<?xml version='1.0' encoding='utf-8'?>
<OCS2 version='15050000'><graph id='1' type='1' name='Root'>
<node id='2' type='130' name='{name}' position='0 0'>
<attr name='compatibilityVersion' type='2'>15050000</attr>
<pin name='albedo'><node id='3' type='33'><attr name='value' type='8'>{r} {g} {b}</attr></node></pin>
<pin name='metallic'><node id='4' type='31'><attr name='value' type='6'>{metal}</attr></node></pin>
<pin name='specular'><node id='5' type='31'><attr name='value' type='6'>{spec}</attr></node></pin>
<pin name='roughness'><node id='6' type='31'><attr name='value' type='6'>{rough}</attr></node></pin>
</node></graph></OCS2>
"""


# ---------------------------------------------------------------- helpers
def _new_items(scene, before, itype=None):
    return [i for i in scene.items() if i.id not in before and (itype is None or i.type == itype)]


def paste_material(scene, ptag, xml):
    """Create a mask for `ptag` and put the Octane XML on it via
    pasteMaterial. Returns the mask."""
    before = set(i.id for i in scene.items())
    lx.eval("select.item {%s} set" % scene.renderItem.id)
    lx.eval("shader.create mask")
    mask = _new_items(scene, before, "mask")[0]
    mask.name = "%s_Mask" % ptag
    mask.channel("ptag").set(ptag)
    cb = QtWidgets.QApplication.clipboard()
    saved = cb.text()
    try:
        cb.setText(xml)
        QtWidgets.QApplication.processEvents()
        lx.eval("select.subItem {%s} set mask" % mask.id)
        lx.eval("octane.materialMacro pasteMaterial")
    finally:
        cb.setText(saved)
    return mask


def universal(scene, ptag, rgb, rough, metal=0.0, spec=1.0):
    xml = _UNIVERSAL.format(name=ptag, r=rgb[0], g=rgb[1], b=rgb[2],
                            rough=rough, metal=metal, spec=spec)
    return paste_material(scene, ptag, xml)


def _prim(scene, name, tool, attrs, pos, ptag):
    mesh = scene.addMesh(name)
    lx.eval("select.item {%s} set" % mesh.id)
    lx.eval("tool.set %s on" % tool)
    lx.eval("tool.reset %s" % tool)
    for k, v in attrs:
        lx.eval("tool.attr %s %s %s" % (tool, k, v))
    lx.eval("tool.apply")
    lx.eval("tool.set %s off 0" % tool)
    lx.eval("poly.setMaterial {%s}" % ptag)
    mesh.position.set(pos)
    return mesh


def product(scene):
    """Test product: polished black sphere (shows reflections), matte
    white cube (shows lighting and shadows), grey floor disc."""
    for m in [i for i in scene.iterItems("mesh") if i.name == "Mesh"]:
        lx.eval("select.item {%s} set" % m.id)
        lx.eval("item.delete")
    _prim(scene, "QK_Glanzkugel", "prim.sphere",
          [("method", "globe"), ("sizeX", 0.4), ("sizeY", 0.4), ("sizeZ", 0.4), ("sides", 64),
           ("segments", 32)], (-0.5, 0.4, 0.0), "QK_Glanz")
    _prim(scene, "QK_Wuerfel", "prim.cube",
          [("sizeX", 0.6), ("sizeY", 0.6), ("sizeZ", 0.6), ("radius", 0.05),
           ("segmentsR", 3)], (0.5, 0.3, 0.0), "QK_Matt")
    _prim(scene, "QK_Boden", "prim.cylinder",
          [("sizeX", 2.4), ("sizeY", 0.01), ("sizeZ", 2.4), ("sides", 48)],
          (0.0, -0.005, 0.0), "QK_Boden")
    universal(scene, "QK_Glanz", (0.02, 0.02, 0.02), 0.03)
    universal(scene, "QK_Matt", (0.8, 0.8, 0.8), 0.6, spec=0.3)
    universal(scene, "QK_Boden", (0.35, 0.35, 0.35), 0.5, spec=0.2)
    cam = list(scene.iterItems("camera"))[0]
    cam.position.set((0.0, 1.0, 3.8))
    cam.rotation.set((math.radians(-12.0), 0.0, 0.0))
    for sun in list(scene.iterItems("sunLight")):
        lx.eval("select.item {%s} set" % sun.id)
        lx.eval("item.delete")


def render_settings(samples=SAMPLES, res=RES):
    r = modo.Scene().renderItem
    r.channel("oc_maxsamples").set(int(samples))
    r.channel("resX").set(int(res[0]))
    r.channel("resY").set(int(res[1]))


def render(path):
    folder = os.path.dirname(path)
    if folder and not os.path.isdir(folder):
        os.makedirs(folder)
    lx.eval('octane.renderAndSave filename:"%s"' % path)
    return os.path.isfile(path)


# ---------------------------------------------------------------- scenes
# Every function expects the product scene (product() already run) and
# renders into `folder`. Returns: list of image files.

def _setup(radius=CANVAS_RADIUS):
    import studio_config as SC
    SC.QUIET = True
    lx.eval("studio.setup radius:%s" % radius)
    return SC


def _rigs(SC):
    return SC.all_rigs(modo.Scene())


def _solo_only(SC, name):
    for r in _rigs(SC):
        r.channel("slMute").set(0)
        r.channel("slSolo").set(1 if r.name == name else 0)
    lx.eval("studio.sync")


def scene_kugel(folder):
    """A: sphere lights (bake) -- key, strip lobe, gradient in the background."""
    SC = _setup()
    lx.eval("studio.addLight azimuth:-35 elevation:30 group:1 type:kugel")
    lx.eval("studio.addLight azimuth:120 elevation:10 group:3 type:kugel")
    rigs = _rigs(SC)
    lx.eval("studio.set item:{%s} chan:slSize value:25" % rigs[0].id)
    lx.eval("studio.set item:{%s} chan:slStretch value:4" % rigs[1].id)
    lx.eval("studio.set item:{%s} chan:slRotation value:90" % rigs[1].id)
    out = []
    lx.eval("studio.sync")
    p = os.path.join(folder, "A1_kugel_licht.png"); render(p); out.append(p)
    lx.eval("studio.backdrop preset:grau gain:1.0")
    lx.eval("studio.background mode:plane")
    p = os.path.join(folder, "A2_kugel_hintergrund_verlauf.png"); render(p); out.append(p)
    lx.eval("studio.background mode:aus")
    lx.eval("studio.backdrop preset:aus")
    return out


def scene_area(folder):
    """B: the four area types, individually (solo) and together."""
    SC = _setup()
    lx.eval("studio.addLight azimuth:35 elevation:35 group:1 type:softbox")
    lx.eval("studio.addLight azimuth:-70 elevation:15 group:2 type:strip")
    lx.eval("studio.addLight azimuth:160 elevation:25 group:3 type:octa")
    lx.eval("studio.addLight azimuth:0 elevation:70 group:4 type:spot")
    out = []
    p = os.path.join(folder, "B0_area_alle.png"); render(p); out.append(p)
    for r in list(_rigs(SC)):
        _solo_only(SC, r.name)
        p = os.path.join(folder, "B_solo_%s.png" % r.name); render(p); out.append(p)
    lx.eval("studio.allOn")
    return out
