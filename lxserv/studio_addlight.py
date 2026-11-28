#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_addlight.py
#
# "studio.addLight [azimuth:20] [elevation:40] [group:0]
#                  [type:kugel|softbox|strip|octa|spot]
#                  [pivotX:0 pivotY:0 pivotZ:0] [distance:m]"
#
# v0.5: without type, the light type chosen in the popover applies (user.value
# qkLight.lightType).
#
# AREA types: rig locator at the pivot (target point) + Modo area light as child,
# driven by qkLight.areaDriver (see studio_config.make_area).
#
# KUGEL: rig locator with package qkLight (fallback: user channels); the
# lat-long HDR of the studio sphere is baked directly from the rig channels.

import traceback

import lx
import modo
from lxu.command import BasicCommand

import studio_config as SC
from qkCore import arealight as AL
from qkCore import placement as PL

SERVER_NAME = "studio.addLight"
ARG_AZ, ARG_EL, ARG_GROUP, ARG_TYPE, ARG_PX, ARG_PY, ARG_PZ, ARG_DIST = range(8)
class CmdAddLight(BasicCommand):
    def __init__(self):
        super().__init__()
        self.dyna_Add("azimuth", lx.symbol.sTYPE_FLOAT)
        self.basic_SetFlags(ARG_AZ, lx.symbol.fCMDARG_OPTIONAL)
        self.dyna_Add("elevation", lx.symbol.sTYPE_FLOAT)
        self.basic_SetFlags(ARG_EL, lx.symbol.fCMDARG_OPTIONAL)
        self.dyna_Add("group", lx.symbol.sTYPE_INTEGER)
        self.basic_SetFlags(ARG_GROUP, lx.symbol.fCMDARG_OPTIONAL)
        self.dyna_Add("type", lx.symbol.sTYPE_STRING)
        self.basic_SetFlags(ARG_TYPE, lx.symbol.fCMDARG_OPTIONAL)
        for i, n in ((ARG_PX, "pivotX"), (ARG_PY, "pivotY"), (ARG_PZ, "pivotZ"),
                     (ARG_DIST, "distance")):
            self.dyna_Add(n, lx.symbol.sTYPE_FLOAT)
            self.basic_SetFlags(i, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        try:
            self._run()
        except Exception as e:
            for l in traceback.format_exc().splitlines():
                SC.log("ERROR: " + l)
            SC.fail(msg, "Could not add light", e)

    # ------------------------------------------------------------------
    def _make_rig_root(self, scene, n, az, el, group):
        rig, via_pkg = SC.make_rig(scene, "Light_%02d" % n)
        SC.set_tag(rig, SC.TAG_ORDER, n)
        SC.set_chan_soft(rig, 'slAzimuth', float(az))
        SC.set_chan_soft(rig, 'slElevation', float(el))
        SC.set_chan_soft(rig, 'slGroup', int(group))
        SC.log("Rig %s (%s)" % (rig.name, "package" if via_pkg else "user channels"))
        return rig

    # ------------------------------------------------------------------
    def _run(self):
        az = self.dyna_Float(ARG_AZ) if self.dyna_IsSet(ARG_AZ) else 20.0
        el = self.dyna_Float(ARG_EL) if self.dyna_IsSet(ARG_EL) else 40.0
        group = self.dyna_Int(ARG_GROUP) if self.dyna_IsSet(ARG_GROUP) else 0
        group = max(0, min(len(SC.GROUPS) - 1, group))
        ltype = (self.dyna_String(ARG_TYPE) if self.dyna_IsSet(ARG_TYPE) else "").strip().lower() \
            or SC.current_type()
        if ltype not in AL.TYPES:
            SC.alert("Add Light", "Unknown type '%s'. Allowed: %s"
                     % (ltype, ", ".join(AL.TYPES)))
            return
        scene = modo.Scene()

        if AL.is_area(ltype):
            self._run_area(scene, ltype, az, el, group)
            return

        if SC.find_by_role(scene, "canvas") is None:
            # 0.44.2 (Leonard): ask instead of just reporting
            if not SC.ask("No Studio",
                          "HDR lights live on the studio sphere, and this scene has no studio yet.\n\n"
                          "Create a studio now?"):
                SC.log("No studio: HDR light not added")
                return
            SC.run("studio.setup")
            if SC.find_by_role(scene, "canvas") is None:
                SC.alert("No Studio", "Set Up Studio did not finish. Details in the Event Log.")
                return

        n = SC.next_light_number(scene)
        SC.log("=== LIGHT %d (az %.1f / el %.1f) ===" % (n, az, el))

        rig = self._make_rig_root(scene, n, az, el, group)

        SC.sync_intensities(scene)              # recompute HDR
        SC.run('select.item {%s} set' % rig.id)
        SC.log("=== LIGHT %d DONE ===" % n)

    # ------------------------------------------------------------------
    def _run_area(self, scene, ltype, az, el, group):
        C, R = SC.canvas_frame(scene)
        # 0.43.5: without arguments the light rotates around the product centre
        P0 = C if any(self.dyna_IsSet(i) for i in (ARG_PX, ARG_PY, ARG_PZ)) \
            else SC.product_centre(scene, C)
        pivot = tuple(self.dyna_Float(i) if self.dyna_IsSet(i) else P0[k]
                      for k, i in enumerate((ARG_PX, ARG_PY, ARG_PZ)))
        D = PL.dir_from_az_el(az, el)
        if self.dyna_IsSet(ARG_DIST):
            dist = self.dyna_Float(ARG_DIST)
        else:
            # 0.44.3.14 Near/Far: with a pivot given, by the object there,
            # otherwise by the whole product
            import studio_markerlib as ML
            at = pivot if any(self.dyna_IsSet(i) for i in (ARG_PX, ARG_PY, ARG_PZ)) else None
            dist = ML.new_light_distance(scene, pivot, D, at=at)
        n = SC.next_light_number(scene)
        SC.log("=== %s %d (az %.1f / el %.1f, distance %.2f m) ==="
               % (ltype.upper(), n, az, el, dist))
        rig = self._make_rig_root(scene, n, az, el, group)
        rig.name = "%s_%02d" % (ltype.capitalize(), n)
        SC.set_chan_soft(rig, "slType", AL.type_index(ltype))
        SC.set_chan_soft(rig, "slDistance", float(dist))
        for c, v in AL.DEFAULTS[ltype].items():
            SC.set_chan_soft(rig, c, v)
        light, drv = SC.make_area(scene, rig, ltype, pivot)
        if ltype == "spot" and drv is not None:
            try:                                  # 0.16: spot gets a target
                SC.enable_target(scene, rig)
            except Exception as e:
                SC.log("Target for %s not created: %s" % (rig.name, e))
        SC.sync_intensities(scene)
        SC.run('select.item {%s} set' % rig.id)
        SC.log("=== %s DONE (%s) ===" % (rig.name, "driver" if drv else "no driver"))


lx.bless(CmdAddLight, SERVER_NAME)
