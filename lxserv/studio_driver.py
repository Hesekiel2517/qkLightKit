#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_driver.py
#
# Channel modifier "qkLight.areaDriver" (v0.5): computes from the rig channels
# of an area light live direction, distance, card size, brightness and
# colour. This makes changes in the Properties panel and keyframes take effect at once
# (also when playing back animations), without a command having to run.
#
#   Rig.slAzimuth   -> az      rotY  -> rig rotation rot.Y
#   Rig.slElevation -> el      rotX  -> rig rotation rot.X
#   Rig.slRotation  -> roll    rotZ  -> light rotation rot.Z
#   Rig.slDistance  -> dist    posZ  -> light position pos.Z
#   Rig.slSize      -> size    width / height -> light width / height
#   Rig.slStretch   -> stretch radiance       -> light radiance
#   Rig.slIntensity -> intensity  colR/G/B    -> Light Material lightCol
#   Rig.slKelvin, slUseKelvin, slGate, slBeam, slHardness
#                              cone / hard    -> spotlight distribution coneAngle (degrees) / hardness (spot only)
#   Rig.slAimYaw/Pitch -> aimYaw/aimPitch  lrotY / lrotX -> light rotation rot.Y / rot.X
#                              (0.43.5 aim offset; light rotation in order ZXY:
#                              rot.X = tilt, rot.Y = -pan, rot.Z = roll,
#                              qkModel.pose.child_rotation)
#   Render item.cameraIndex -> camIndex, cameras -> camMat0..7, camMask (0.43.5):
#                              the pin computes with the camera of the active pass
#   Studio folder.qkLook -> look, Rig.slLooks -> looks (0.43.6): radiance 0
#                              if the light is not in the active look
#
# Second driver "qkLight.lookDriver" (0.43.6): weight of a look for the
# studio images per look (HDR lights).
#
# Angle outputs are FLOAT in degrees: Modo converts a float link into an
# angle channel as degrees (LIVE checked: 0.7 -> rot.Y 0.012217 rad).
# Registered only at Modo startup; without the driver
# studio_config.apply_area() writes the same values by command (fallback).

import traceback

import lx
import lxu.meta

import studio_config as SC
from qkCore import arealight as AL
from qkModel import light as LM
from qkCore import placement as PL
from qkCore import lookseq as LS

# 0.48.0 look sequence: weights of the looks (studio folder qkLW0..15 -> lw0..15)
SEQ_W = tuple("lw%d" % k for k in range(LS.MAX_SEQ_LOOK + 1))
SEQ_ON = "seqOn"                          # <- studio folder qkLookSeq

IN_FLOAT = ("az", "el", "roll", "dist", "size", "stretch", "intensity",
            "kelvin", "gate", "beam", "hardness",
            # 0.9 P3: pin (point, normal, eye when set)
            "pin", "pinPX", "pinPY", "pinPZ", "pinNX", "pinNY", "pinNZ",
            "pinEX", "pinEY", "pinEZ",
            # 0.14 colour filter (gel)
            "tintR", "tintG", "tintB",
            # 0.16 target: light position (world) when a target object is active
            "lpX", "lpY", "lpZ",
            # 0.43.5 aim offset (degrees)
            "aimYaw", "aimPitch") + SEQ_W   # 0.48.0 look weights
IN_INT = ("useKelvin", "pinSet", "tgOn", SC.DRIVER_CAMIDX, SC.DRIVER_CAMMASK,
          SC.DRIVER_LOOK, "looks",        # 0.43.6: active look, look mask of the light
          SEQ_ON,                         # 0.48.0: look sequence on
          "seqHold")                      # 0.48.4: glide (rig slSeqHold)
OUTPUTS = ("rotX", "rotY", "rotZ", "posZ", "width", "height", "radiance",
           "colR", "colG", "colB", "cone", "hard",
           "pivX", "pivY", "pivZ",       # 0.16: only linked on rigs with a target
           "lrotX", "lrotY",             # 0.43.5: aim offset on the light
           "render",                     # 0.43.9.1: render switch of the fixture (0 default, 2 off)
           "lookRender",                 # 0.43.10: render switch of the flag cards (only the look counts)
           "oAz", "oEl", "oR", "oG", "oB")  # 0.47.1: for the OSL studio shader (HDR light):
                                         # direction with pin, colour x intensity x gate x look
DEFAULTS = {"dist": 1.0, "size": 25.0, "stretch": 1.0, "intensity": 4.0,
            "kelvin": 5600.0, "gate": 1.0, "beam": 30.0, "hardness": 0.6,
            "useKelvin": 1, "pinNZ": 1.0, "pinSet": 0,
            "tintR": 1.0, "tintG": 1.0, "tintB": 1.0, "tgOn": 0,
            SC.DRIVER_CAMIDX: 0, SC.DRIVER_CAMMASK: 0,
            SC.DRIVER_LOOK: 0, "looks": -1, SEQ_ON: 0, "seqHold": 0}


class AreaDriver(lxu.meta.ChannelModifier):
    def init_chan(self, desc):
        for n in IN_FLOAT:
            desc.add(n, lx.symbol.sTYPE_FLOAT)
            desc.chmod_value(lx.symbol.fCHMOD_INPUT)
            if n in DEFAULTS:
                desc.default_val(float(DEFAULTS[n]))
        for n in IN_INT:
            desc.add(n, lx.symbol.sTYPE_INTEGER)
            desc.chmod_value(lx.symbol.fCHMOD_INPUT)
            desc.default_val(int(DEFAULTS[n]))
        # 0.9 P3: worldMatrix of the render camera (link set by studio.sync)
        desc.add(SC.DRIVER_CAM, lx.symbol.sTYPE_MATRIX4)
        desc.chmod_matrix(lx.symbol.fCHMOD_INPUT)
        desc.add(SC.DRIVER_TG, lx.symbol.sTYPE_MATRIX4)    # 0.16 target
        desc.chmod_matrix(lx.symbol.fCHMOD_INPUT)
        for n in SC.DRIVER_CAMS:                            # 0.43.5 cameras on the render item
            desc.add(n, lx.symbol.sTYPE_MATRIX4)
            desc.chmod_matrix(lx.symbol.fCHMOD_INPUT)
        for n in OUTPUTS:
            desc.add(n, lx.symbol.sTYPE_FLOAT)
            desc.chmod_value(lx.symbol.fCHMOD_OUTPUT)

    def _pinned(self, chan, az, el):
        """P3: rotate the direction so that the highlight stays on the product."""
        s = chan.pin.GetFlt()
        if s <= 0.0:
            return az, el
        try:
            m = getattr(chan, self._cam_input(chan)).Get4()
            eye = (m[3][0], m[3][1], m[3][2])
        except Exception:
            return az, el
        p = (chan.pinPX.GetFlt(), chan.pinPY.GetFlt(), chan.pinPZ.GetFlt())
        n = (chan.pinNX.GetFlt(), chan.pinNY.GetFlt(), chan.pinNZ.GetFlt())
        e0 = (chan.pinEX.GetFlt(), chan.pinEY.GetFlt(), chan.pinEZ.GetFlt())
        if not chan.pinSet.GetInt():
            return az, el                      # never pinned: no data
        return PL.pinned_az_el_rel(az, el, p, n, e0, eye, s)

    @staticmethod
    def _cam_input(chan):
        """Camera of the active pass (cameraIndex), otherwise the render camera
        linked at the last sync."""
        try:
            k = int(getattr(chan, SC.DRIVER_CAMIDX).GetInt())
            mask = int(getattr(chan, SC.DRIVER_CAMMASK).GetInt())
            if 0 <= k < len(SC.DRIVER_CAMS) and mask & (1 << k):
                return SC.DRIVER_CAMS[k]
        except Exception:
            pass
        return SC.DRIVER_CAM

    def eval(self, chan):
        az, el = chan.az.GetFlt(), chan.el.GetFlt()
        size, stretch, roll = chan.size.GetFlt(), chan.stretch.GetFlt(), chan.roll.GetFlt()
        pivot = None
        dist = chan.dist.GetFlt()
        if chan.tgOn.GetInt():
            # 0.16: light stands at (lpX, lpY, lpZ) and aims at the target object
            try:
                m = getattr(chan, SC.DRIVER_TG).Get4()
                T = (m[3][0], m[3][1], m[3][2])
                az, el, dist = PL.aim_from_target(
                    (chan.lpX.GetFlt(), chan.lpY.GetFlt(), chan.lpZ.GetFlt()), T)
                pivot = T
            except Exception:
                pass
        else:
            try:
                az, el = self._pinned(chan, az, el)
            except Exception:
                pass
        v = AL.area_values(
            az, el, dist,
            size, stretch, roll,
            chan.intensity.GetFlt(), chan.kelvin.GetFlt(),
            bool(chan.useKelvin.GetInt()), chan.gate.GetFlt(),
            chan.beam.GetFlt(), chan.hardness.GetFlt(),
            (chan.tintR.GetFlt(), chan.tintG.GetFlt(), chan.tintB.GetFlt()))
        p = pivot or (0.0, 0.0, 0.0)
        v["pivX"], v["pivY"], v["pivZ"] = p
        # 0.43.6: on only in the active look (mask -1 = in all looks)
        # 0.48.0: with look sequence proportionally (crossfade): radiance x weight
        v["lookRender"] = 0.0
        try:
            w = LS.light_weight(int(getattr(chan, SEQ_ON).GetInt()),
                                int(getattr(chan, SC.DRIVER_LOOK).GetInt()),
                                int(chan.looks.GetInt()),
                                [getattr(chan, n).GetFlt() for n in SEQ_W],
                                int(chan.seqHold.GetInt()))
            if w <= 0.0:
                v["radiance"] = 0.0
                v["lookRender"] = 2.0    # 0.43.10: the light's flag cards belong to its looks
            elif w < 1.0:
                v["radiance"] = v["radiance"] * w
        except Exception:
            pass
        # 0.43.5: aim offset -- qkModel.pose.child_rotation(yaw, pitch, roll)
        v["lrotX"] = chan.aimPitch.GetFlt()
        v["lrotY"] = -chan.aimYaw.GetFlt()
        # 0.43.9.1 (LIVE Quira): a fixture with radiance 0 remains a black surface
        # in Octane (shadows, reflections) -- take it out of the render
        # when it does not emit (other look, muted, intensity 0)
        v["render"] = 0.0 if v["radiance"] > 0.0 else 2.0
        # 0.47.1: OSL studio -- same values as lobe.bake (studio_bakescene.light_params)
        v["oAz"], v["oEl"] = float(az), float(el)
        v["oR"], v["oG"], v["oB"] = (v["colR"] * v["radiance"], v["colG"] * v["radiance"],
                                     v["colB"] * v["radiance"])
        for n in OUTPUTS:
            getattr(chan, n).SetFlt(float(v[n]))


class LookDriver(lxu.meta.ChannelModifier):
    """0.43.6: weight of a look -- weight = gain if the active look
    (look <- studio folder qkLook) is this look (lookId), otherwise 0.
    Drives the power of this look's studio image via a cmOctaneFloattexture
    (Plan 4.7; Modo channel -> Octane only via a translator).
    0.43.9: mask (bits = look ids, < 0 = all) instead of lookId if not 0 --
    gate on the brightness of adopted originals (studio_adopt)."""

    def init_chan(self, desc):
        for n, d in ((SC.DRIVER_LOOK, 0), ("lookId", 0), ("mask", 0), (SEQ_ON, 0)):
            desc.add(n, lx.symbol.sTYPE_INTEGER)
            desc.chmod_value(lx.symbol.fCHMOD_INPUT)
            desc.default_val(int(d))
        desc.add("gain", lx.symbol.sTYPE_FLOAT)
        desc.chmod_value(lx.symbol.fCHMOD_INPUT)
        desc.default_val(1.0)
        for n in SEQ_W:                                     # 0.48.0 look weights
            desc.add(n, lx.symbol.sTYPE_FLOAT)
            desc.chmod_value(lx.symbol.fCHMOD_INPUT)
        desc.add("weight", lx.symbol.sTYPE_FLOAT)
        desc.chmod_value(lx.symbol.fCHMOD_OUTPUT)

    def eval(self, chan):
        look = getattr(chan, SC.DRIVER_LOOK).GetInt()
        seq = int(getattr(chan, SEQ_ON).GetInt())
        if not seq:
            on = LM.look_on(look, chan.lookId.GetInt(), chan.mask.GetInt())
            chan.weight.SetFlt(float(chan.gain.GetFlt()) if on else 0.0)
            return
        w = LS.look_driver_weight(1, look, chan.lookId.GetInt(), chan.mask.GetInt(),
                                  [getattr(chan, n).GetFlt() for n in SEQ_W])
        chan.weight.SetFlt(float(chan.gain.GetFlt()) * w)   # 0.48.0: crossfade


for _cls, _name in ((AreaDriver, SC.DRIVER_TYPE), (LookDriver, SC.LOOK_DRIVER_TYPE)):
    try:
        lxu.meta.MetaRoot(lxu.meta.Meta_ChannelModifier(_name, _cls))
        SC.log("Driver '%s' registered" % _name)
    except Exception as e:
        SC.log("Driver '%s' NOT registered:\n%s"
               % (_name, "".join(traceback.format_exception(type(e), e, e.__traceback__))))
