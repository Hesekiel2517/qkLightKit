#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_lightmenu.py  (library, no lx.bless)
#
# 0.44.2 (Leonard: "right-click in the Light Studio should show the same options
# as in the render view"): the light menu in one place. Render image
# (studio_octpaint) and Light Studio (qkLight_lx.mixer_io.light_menu) build
# it here; only the ways to run commands and refresh afterwards
# come from the caller.

import lx
import modo

import studio_config as SC


def _default_run(cmd):
    try:
        lx.eval(cmd)
    except Exception as e:
        SC.log("Light menu: %s -> %s" % (cmd, e))


def build_light_menu(rid, parent=None, run=None, after=None, open_editor=None, where="render", mesh=None):
    """Right-click menu of a light: effect, colour, type and Octane
    settings. run(cmd) runs a command (default lx.eval),
    after() refreshes the view, open_editor(rid) opens the
    light editor; where = "render" | "studio" (in the Light Studio the entries
    that lead to the Light Studio are left out)."""
    import numpy as np
    from PySide6 import QtCore, QtGui, QtWidgets
    import studio_markerlib as ML
    run = run or _default_run
    scene = modo.Scene()
    rig = scene.item(rid)
    info = ML.effect_info(scene, rig)
    rid = info["id"]
    sel = "select.item {%s} set" % rid

    def later(*cmds):
        def go():
            for c in cmds:
                run(c)
            if after is not None:
                after()
        QtCore.QTimer.singleShot(0, go)

    menu = QtWidgets.QMenu(parent)
    menu.setStyleSheet(
        "QMenu { background: #26262b; color: #ddd; border: 1px solid #444; padding: 4px; }"
        "QMenu::item { padding: 4px 18px 4px 22px; }"
        "QMenu::item:selected { background: #c98a2b; color: #111; }"
        "QMenu::item:disabled { color: #888; }"
        "QMenu::separator { height: 1px; background: #444; margin: 4px 6px; }"
        "QLabel { color: #ccc; } QSlider { min-width: 150px; }")
    kind = ML.BRUSH_LABELS.get(info["kind"] or "", info["kind"] or "Light")
    head = menu.addAction("%s  ·  %s  ·  %s" % (info["name"], kind, "HDR Light" if info["studio"] else "Area Light"))
    head.setEnabled(False)
    if where != "studio" and open_editor is not None:
        menu.addAction("Edit in Light Studio …").triggered.connect(lambda: open_editor(rid))
    menu.addSeparator()

    # Card (as in the scrim editor): what glows on the light surface
    if info.get("card"):
        w, h, img = info["card"]
        m = max(float(img.max()), 1e-6)
        arr = (np.clip(img / m, 0, 1) ** (1 / 2.2) * 255).astype(np.uint8)
        arr = np.ascontiguousarray(arr)
        q = QtGui.QImage(arr.data, w, h, 3 * w, QtGui.QImage.Format_RGB888).copy()
        lab = QtWidgets.QLabel()
        lab.setPixmap(QtGui.QPixmap.fromImage(q))
        lab.setAlignment(QtCore.Qt.AlignCenter)
        lab.setToolTip("Light surface seen from outside: this is how it glows to produce the stroke")
        wa = QtWidgets.QWidgetAction(menu)
        wa.setDefaultWidget(lab)
        menu.addAction(wa)

    # Sliders (take effect on release)
    box = QtWidgets.QWidget()
    grid = QtWidgets.QGridLayout(box)
    grid.setContentsMargins(10, 4, 10, 4)
    grid.setHorizontalSpacing(8)
    rows = []

    def slider(label, lo, hi, val, fmt, cmd_of, steps=200):
        r = len(rows)
        t = QtWidgets.QLabel(label)
        s_ = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        s_.setRange(0, steps)
        to_i = lambda v: int(round((min(max(v, lo), hi) - lo) / (hi - lo) * steps))
        to_v = lambda i: lo + (hi - lo) * i / float(steps)
        s_.setValue(to_i(val))
        out = QtWidgets.QLabel(fmt(val))
        out.setMinimumWidth(48)
        s_.valueChanged.connect(lambda i: out.setText(fmt(to_v(i))))
        s_.sliderReleased.connect(lambda: later(cmd_of(to_v(s_.value()))))
        grid.addWidget(t, r, 0)
        grid.addWidget(s_, r, 1)
        grid.addWidget(out, r, 2)
        rows.append(s_)

    ev0 = info["ev"]
    slider("Intensity", ev0 - 4.0, ev0 + 4.0, ev0, lambda v: "%+.1f EV" % (v - ev0),
           lambda v: "studio.octaneSet item:{%s} what:ev value:%.4f" % (rid, v))
    if info.get("beam") is not None:
        slider("Beam Angle", 2.0, 120.0, info["beam"], lambda v: "%.0f°" % v,
               lambda v: "studio.octaneSet item:{%s} what:beam value:%.3f" % (rid, v))
    else:
        slider("Size", 1.0, 170.0, info["size"], lambda v: "%.0f°" % v,
               lambda v: "studio.octaneSet item:{%s} what:size value:%.3f" % (rid, v))
        if info["studio"]:
            slider("Hardness", 0.0, 1.0, info["hardness"], lambda v: "%.2f" % v,
                   lambda v: "studio.octaneSet item:{%s} what:hardness value:%.3f" % (rid, v))
    wa = QtWidgets.QWidgetAction(menu)
    wa.setDefaultWidget(box)
    menu.addAction(wa)
    menu.addSeparator()

    # Type
    if info["studio"]:
        shm = menu.addMenu("Shape")                       # 0.46.2: shapes for HDR lights
        cur = SC.hdr_shape_of(scene.item(rid))
        for key, label in SC.HDR_SHAPES:
            a = shm.addAction(label)
            a.setCheckable(True)
            a.setChecked(key == cur)
            a.triggered.connect(lambda _c=False, k=key: later(sel, "studio.hdrShape shape:%s" % k))
        menu.addAction("Convert to Area Light").triggered.connect(
            lambda: later(sel, "studio.convert to:area"))
    else:
        if info.get("beam") is not None:                  # 0.49.0: spot character (OSL)
            try:
                import studio_oslspot as OSS
                from qkCore import oslspot as OSP
                rig = scene.item(rid)
                cur = OSS.preset_of(rig) if OSS.wanted(rig) else ""
                bm = menu.addMenu("Beam Character")
                a = bm.addAction("Octane Spotlight")
                a.setCheckable(True)
                a.setChecked(not cur)
                a.triggered.connect(lambda _c=False: later(
                    "studio.oslSpot mode:detach item:{%s}" % rid))
                bm.addSeparator()
                for key, pr in OSP.PRESETS.items():
                    a = bm.addAction(pr["label"])
                    a.setCheckable(True)
                    a.setChecked(key == cur)
                    a.setToolTip("OSL spot distribution (animatable beam and edge)")
                    a.triggered.connect(lambda _c=False, k=key: later(
                        "studio.oslSpot mode:attach item:{%s} preset:%s" % (rid, k)))
            except Exception as e:
                SC.log("Beam Character menu: %s" % e)
        try:                                              # 0.54.0: fixtures as OSL (default)
            import studio_oslpanel as OPS
            from qkCore import oslpanel as OPN
            rig = scene.item(rid)
            if OPS.applies(rig):
                on = OPS.wanted(rig)
                cur = OPS.preset_of(rig) if on else ""
                mm = menu.addMenu("Modifier")
                for key, pr in OPN.PRESETS.items():
                    a = mm.addAction(pr["label"])
                    a.setCheckable(True)
                    a.setChecked(key == cur)
                    a.setToolTip("OSL light surface (shape, diffusor, lamps, grid) -- animatable, no bake")
                    a.triggered.connect(lambda _c=False, k=key: later(
                        "studio.oslPanel mode:attach item:{%s} preset:%s" % (rid, k)))
                mm.addSeparator()
                g_on = bool(SC.get_chan_soft(rig, "slGrid", 0))
                g_cur = float(SC.get_chan_soft(rig, "slGridAngle", 60.0) or 60.0) if g_on else 0.0
                for ang, label in OPN.GRID_CHOICES:
                    a = mm.addAction(label)
                    a.setCheckable(True)
                    a.setChecked(abs(ang - g_cur) < 0.5 if ang else not g_on)
                    a.triggered.connect(lambda _c=False, g=ang: later(
                        "studio.oslPanel mode:grid item:{%s} grid:%g" % (rid, g)))
                mm.addSeparator()
                a = mm.addAction("Lamp Image (no OSL)")
                a.setCheckable(True)
                a.setChecked(not on)
                a.setToolTip("Previous way: the lamps as a baked image on the light (no animation)")
                a.triggered.connect(lambda _c=False: later(
                    "studio.oslPanel mode:detach item:{%s}" % rid))
        except Exception as e:
            SC.log("Modifier menu: %s" % e)
        menu.addAction("Convert to HDR Light").triggered.connect(
            lambda: later(sel, "studio.convert to:kugel"))

    # 0.47.0 animation: key at the current frame
    km = menu.addMenu("Key at Current Frame")
    for what, label in (("all", "Everything"), ("place", "Position"), ("shape", "Size and Shape"),
                        ("level", "Intensity"), ("colour", "Colour")):
        km.addAction(label).triggered.connect(
            lambda _c=False, w=what: later("studio.keyLight item:{%s} what:%s" % (rid, w)))
    km.addSeparator()
    km.addAction("Active Look (cut)").triggered.connect(lambda: later("studio.keyLook"))

    # Colour
    fm = menu.addMenu("Gel")
    for key, label, *_rgb in SC.GELS:
        a = fm.addAction(label)
        a.setCheckable(True)
        a.setChecked(key == info["gel"])
        a.triggered.connect(lambda _c=False, k=key: later(sel, "studio.gel preset:%s" % k))

    # Octane
    props = info.get("props")
    if props is None:
        a = menu.addAction("Octane Settings: Area Lights Only")
        a.setEnabled(False)
        a.setToolTip("HDR lights are all baked into the studio HDR.")
    else:
        idm = menu.addMenu("Light ID  (%d)" % props.get("lightId", 1))
        try:
            import studio_linking as LKS
            if LKS.link_spec(scene.item(rid)):           # 0.45.3: Light Linking manages the ID
                idm.setEnabled(False)
                idm.menuAction().setToolTip("Set by Light Linking")
        except Exception:
            pass
        for i in range(1, 9):
            a = idm.addAction("ID %d" % i)
            a.setCheckable(True)
            a.setChecked(props.get("lightId") == i)
            a.triggered.connect(lambda _c=False, n=i: later(
                "studio.lightProp item:{%s} key:lightId value:%d" % (rid, n)))
        for key, _ch, typ, label in ML.LIGHT_PROPS:
            if key == "lightId" or key not in props:
                continue
            a = menu.addAction(label)
            a.setCheckable(True)
            a.setChecked(bool(props[key]))
            a.triggered.connect(lambda on, k=key: later(
                "studio.lightProp item:{%s} key:%s value:%d" % (rid, k, 1 if on else 0)))
        _link_menu(menu, scene, scene.item(rid), rid, mesh, later)
    menu.addSeparator()
    menu.addAction("Lock in View (thin lines)").triggered.connect(
        lambda: later("studio.paintVis item:{%s} state:lock" % rid))
    menu.addAction("Hide in View").triggered.connect(
        lambda: later("studio.paintVis item:{%s} state:hide" % rid))
    if where != "studio":
        menu.addAction("Open in Light Studio").triggered.connect(lambda: later(sel, "studio.lightMap"))
    menu.addAction("Mirror Copy (left ↔ right)").triggered.connect(lambda: later(sel, "studio.mirror"))  # 0.44.1
    menu.addAction("Delete Light").triggered.connect(lambda: later(sel, "studio.deleteLight"))
    return menu


def show_light_menu(rid, gpos, parent=None, run=None, after=None, open_editor=None, where="render", mesh=None):
    """Build the menu and show it at gpos (global)."""
    menu = build_light_menu(rid, parent, run, after, open_editor, where, mesh)
    menu.exec(gpos)
    return menu


def _link_menu(menu, scene, rig, rid, mesh, later):
    """0.45.3: Light Linking submenu (area lights only)."""
    import studio_linking as LKS
    spec = LKS.link_spec(rig)
    names = {}
    try:
        names = {m.id: m.name for m in LKS.product_meshes(scene)}
    except Exception as e:
        SC.log("Light linking (menu): %s" % e)
    cur = [names.get(i, i) for i in (spec or {}).get("meshes") or []]
    if spec is None:
        title = "Light Linking  (everything)"
    else:
        title = "Light Linking  (%s %s)" % ("only" if spec["mode"] == "only" else "not on",
                                            ", ".join(cur[:2]) + (" …" if len(cur) > 2 else ""))
    lm = menu.addMenu(title)
    cmd = lambda mode, ids=None: "studio.lightLink item:{%s} mode:%s%s" % (
        rid, mode, (" meshes:{%s}" % ",".join(ids)) if ids is not None else "")
    a = lm.addAction("On Everything")
    a.setCheckable(True)
    a.setChecked(spec is None)
    a.triggered.connect(lambda: later(cmd("all")))
    if mesh and mesh in names:
        nm = names[mesh]
        lm.addSeparator()
        lm.addAction("Only on %s" % nm).triggered.connect(lambda: later(cmd("only", [mesh])))
        lm.addAction("Not on %s" % nm).triggered.connect(lambda: later(cmd("exclude", [mesh])))
        if spec is not None:
            inl = mesh in (spec.get("meshes") or [])
            if spec["mode"] == "only":
                txt = ("Not on %s Either" if inl else "Also on %s") % nm
            else:
                txt = ("On %s Again" if inl else "Not on %s Either") % nm
            lm.addAction(txt).triggered.connect(lambda: later(cmd("remove" if inl else "add", [mesh])))
    lm.addSeparator()
    a = lm.addAction("Only on Selected Objects")
    a.setToolTip("Select the objects in the item list first")
    a.triggered.connect(lambda: later(cmd("only")))
    lm.addAction("Not on Selected Objects").triggered.connect(lambda: later(cmd("exclude")))
    lm.addAction("Refresh Links (after adding objects)").triggered.connect(lambda: later(cmd("refresh")))
    if spec is not None:
        try:
            info = LKS.describe(scene).get(rig.name) or {}
            r = info.get("reaches") or []
            a = lm.addAction("Reaches: %s" % (", ".join(r[:4]) + (" …" if len(r) > 4 else "") if r else "nothing"))
            a.setEnabled(False)
        except Exception as e:
            SC.log("Light linking (menu): %s" % e)


def menu_entries(menu):
    """Texts of the entries (recursive, for the self-test)."""
    out = []
    for a in menu.actions():
        if a.isSeparator():
            continue
        sub = a.menu()
        if sub is not None:
            out.append((a.text(), menu_entries(sub)))
        elif a.text():
            out.append(a.text())
    return out
