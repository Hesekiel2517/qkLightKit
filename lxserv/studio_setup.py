#!/usr/bin/env python
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# lxserv/studio_setup.py
#
# "studio.setup [radius:1.0]" -- ONE click sets up the complete studio:
#   1. canvas sphere   (globe, normals inward, Octane diffuse)
#   2. move the material INTO the canvas mask (v0.3 fix: shader.create
#      put it at the root level of the shader tree -> applied to ALL objects)
#   3. emission chain: Textureemission -> Diffuse.emission (explicitly
#      linked; the materialMacro does NOT attach automatically -- LIVE checked)
#   4. image node + (empty) studio HDR (bake)
#
# If the studio already exists, the radius is adjusted and every missing
# part is rebuilt.

import traceback

import lx
import modo
from lxu.command import BasicCommand

import studio_config as SC

SERVER_NAME = "studio.setup"
ARG_RADIUS = 0
SPHERE_SIZE = 1.0
SPHERE_SIDES = 48
SPHERE_SEGMENTS = 24


class CmdSetup(BasicCommand):
    def __init__(self):
        super().__init__()
        self.dyna_Add("radius", lx.symbol.sTYPE_DISTANCE)
        self.basic_SetFlags(ARG_RADIUS, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        try:
            scene = modo.Scene()
            before = SC.octane_value_ids(scene)
            try:
                self._run()
            finally:
                SC.tag_orphans(scene, before)               # 0.42.1
        except Exception as e:
            for l in traceback.format_exc().splitlines():
                SC.log("ERROR: " + l)
            SC.fail(msg, "Set Up Studio failed", e)

    # ------------------------------------------------------------------
    def _build_sphere(self, scene):
        mesh = SC.create_via(scene, 'item.create mesh', 'mesh', name=SC.CANVAS_NAME)
        SC.run('select.item {%s} set' % mesh.id)
        SC.run('tool.set prim.sphere on')
        for a in ('sizeX', 'sizeY', 'sizeZ'):
            SC.run('tool.attr prim.sphere %s %f' % (a, SPHERE_SIZE))
        SC.run('tool.attr prim.sphere method globe')
        SC.run_soft('tool.attr prim.sphere sides %d' % SPHERE_SIDES)
        SC.run_soft('tool.attr prim.sphere segments %d' % SPHERE_SEGMENTS)
        SC.run('tool.attr prim.sphere polType face')
        SC.run('tool.apply')
        SC.run('tool.set prim.sphere off 0')
        SC.run('item.componentMode polygon true')
        SC.run('poly.setMaterial %s {0.6 0.6 0.6} 0.8 0.04 true false' % SC.CANVAS_NAME)
        SC.run('select.all')
        SC.run('poly.flip')
        SC.run('item.componentMode item true')

        SC.set_chan_soft(mesh, 'render', 1)
        SC.set_chan_soft(mesh, 'oc_camera_visibility', False)
        SC.set_chan_soft(mesh, 'oc_shadow_visibility', True)
        return mesh

    def _canvas_mask(self, scene):
        """The mask that poly.setMaterial created for the canvas tag."""
        for it in scene.iterItems('mask'):
            try:
                if it.channel('ptag').get() == SC.CANVAS_NAME:
                    return it
            except Exception:
                continue
        return None

    def _build_material(self, scene):
        uni_before = set(it.id for it in scene.iterItems('cmOctaneUniversalmat'))
        octmat = SC.create_via(scene, 'shader.create material.octaneRenderer',
                               'material.octaneRenderer',
                               name="%s_OctaneMat" % SC.CANVAS_NAME)
        SC.set_tag(octmat, SC.TAG_ROLE, "mat")

        # FIX v0.3: move the material into the canvas mask.
        mask = self._canvas_mask(scene)
        if mask is not None:
            SC.run('select.item {%s} set' % octmat.id)
            if not SC.run_soft('texture.parent {%s} -1' % mask.id):
                SC.run_soft('texture.parent parent:{%s} position:-1 item:{%s}'
                            % (mask.id, octmat.id))
        p = octmat.parent
        if mask is None or p is None or p.id != mask.id:
            SC.alert("Warning: Studio Material",
                     "The Octane material of the studio is not inside the mask "
                     "'%s'. Please drag it into the mask in the Shader Tree, "
                     "otherwise it applies to all objects." % SC.CANVAS_NAME)

        grp_before = set(g.id for g in scene.items('group'))
        SC.run_soft('schematic.createWorkspace Studio true')
        for g in scene.items('group'):                     # 0.42.1: for studio.removeStudio
            if g.id not in grp_before:
                SC.set_tag(g, SC.TAG_ROLE, "workspace")
        uni_auto = [it for it in scene.iterItems('cmOctaneUniversalmat')
                    if it.id not in uni_before]
        if uni_auto:
            universal = uni_auto[0]
        else:
            universal = SC.create_via(scene, 'octane.materialMacro cmOctaneUniversalmat',
                                      'cmOctaneUniversalmat',
                                      name="%s_Universal" % SC.CANVAS_NAME)
            SC.link(universal, 'output', octmat, 'oc_materialnode')
        SC.run('select.item {%s} set' % universal.id)
        diff_before = set(it.id for it in scene.iterItems('cmOctaneDiffusemat'))
        rgb_before = set(it.id for it in scene.iterItems('cmOctaneRgbSpectrum'))
        SC.run('octane.materialMacro convertToDiffuse')
        diff_new = [it for it in scene.iterItems('cmOctaneDiffusemat')
                    if it.id not in diff_before]
        if not diff_new:
            raise RuntimeError("convertToDiffuse created no cmOctaneDiffusemat")
        diffuse = diff_new[0]
        diffuse.name = "%s_Diffuse" % SC.CANVAS_NAME
        SC.set_tag(diffuse, SC.TAG_ROLE, "diffuse")

        # remove auto RGB nodes on the diffuse (instead of magic chanLinks indices)
        for rgb in [it for it in scene.iterItems('cmOctaneRgbSpectrum')
                    if it.id not in rgb_before]:
            for (dst, chan) in SC.link_targets(rgb, 'output'):
                if dst.id == diffuse.id:
                    SC.unlink(rgb, 'output', diffuse, chan)
            # 0.42.1: do not delete right away (Octane processes new nodes when
            # idle), mark them instead -- studio.removeStudio removes them
            if not SC.link_targets(rgb, 'output'):
                SC.set_tag(rgb, SC.TAG_ROLE, "orphan")

        # Black, opaque body -- the light comes ONLY from the
        # emission. (v0.2 set transmission=1: the sphere let ambient light
        # through and distorted every lighting setup.)
        SC.set_chan_soft(diffuse, 'diffuse', 0.0)
        SC.set_chan_soft(diffuse, 'transmission', 0.0)
        return diffuse

    def _build_emission(self, scene, diffuse):
        SC.run('select.item {%s} set' % diffuse.id)
        emis = SC.create_via(scene, 'octane.materialMacro %s' % SC.EMIS_TYPE,
                             SC.EMIS_TYPE, name="SLK_Emission")
        SC.set_tag(emis, SC.TAG_ROLE, "emis")
        SC.set_chan_soft(emis, 'power', float(SC.EMIS_POWER))
        SC.set_chan_soft(emis, 'surfaceBrightness', 1 if SC.EMIS_SURFACE_BRIGHTNESS else 0)
        if not SC.link(emis, 'output', diffuse, SC.DIFFUSE_EMIS_CHAN):
            SC.alert("Emission Not Connected",
                     "The emission could not be connected to the studio "
                     "material. Details in the Event Log.")
        return emis

    # ------------------------------------------------------------------
    def _run(self):
        radius = self.dyna_Float(ARG_RADIUS) if self.dyna_IsSet(ARG_RADIUS) else 1.0
        scene = modo.Scene()

        canvas = SC.find_by_role(scene, "canvas")
        if canvas is None:
            SC.log("=== SET UP STUDIO ===")
            canvas = self._build_sphere(scene)
            # set the tag FIRST so that an abort further down is repaired by running
            # studio.setup again (instead of being created twice).
            SC.set_tag(canvas, SC.TAG_ROLE, "canvas")
            SC.set_chan_soft(canvas, 'visible', 2)   # viewport off -> raycast hits the product
        else:
            SC.log("Studio exists -- checking its parts, radius %.3f." % radius)
        canvas.scale.set((radius, radius, radius))

        # repairable: every missing part is (re)built.
        diffuse = SC.find_by_role(scene, "diffuse")
        if diffuse is None:
            diffuse = self._build_material(scene)
        emis = SC.find_by_role(scene, "emis")
        if emis is None:
            self._build_emission(scene, diffuse)
        elif not SC.link_targets(emis, 'output'):
            SC.link(emis, 'output', diffuse, SC.DIFFUSE_EMIS_CHAN)
        if SC.find_by_role(scene, "bakeimg") is None:
            # 0.10.1: create image node + (empty) studio HDR RIGHT AWAY. If
            # the node only appears after the first Octane render (first sphere
            # light), Octane does not pick it up -- sphere lights were missing
            # from the render then (LIVE 2026-10-28). Later only the file name
            # changes, and that gets through.
            try:
                import studio_bakescene
                studio_bakescene.bake_scene(scene)
            except Exception as e:
                SC.log("Initial bake failed: %s" % e)

        SC.run('select.item {%s} set' % canvas.id)
        SC.log("=== STUDIO READY (radius %.3f) ===" % radius)


lx.bless(CmdSetup, SERVER_NAME)


# ---------------------------------------------------------------- 0.40.5 / 0.42.0
# Remove the studio. 0.42.0: helpers local here (the OSL path that needed
# them in studio_config is gone); clips via clip.delete instead of
# scene.removeItems (kit rule: no removeItems calls).
def _is_octane_node(it):
    t = it.type
    return t.startswith("cmOctane") or t == "material.octaneRenderer"


def _graph_items(root):
    """All Octane items that feed into `root` (via channel links).
    Octane nodes only -- rig locators are left untouched."""
    seen, stack, out = set([root.id]), [root], []
    while stack:
        it = stack.pop()
        try:
            chans = it.channels()
        except Exception:
            continue
        for ch in chans:
            try:
                srcs = ch.revLinked
            except Exception:
                continue
            for c in srcs:
                src = c.item
                if src.id not in seen and _is_octane_node(src):
                    seen.add(src.id)
                    out.append(src)
                    stack.append(src)
    return out


def studio_parts(scene):
    """Everything the kit created for studio, background and flags (without
    lights): (ids for item.delete, clips for clip.delete).
    Found only via role tags or our own polygon tags -- never
    by name, never "everything new"."""
    ids, clips = [], []

    def add(it, graph=False):
        if it is None:
            return
        ids.append(it.id)
        if graph:
            ids.extend(i.id for i in _graph_items(it))

    for it in SC.find_by_role(scene, "flagcard", first=False) or []:
        add(it)
    for it in SC.find_by_role(scene, "orphan", first=False) or []:     # 0.42.1
        add(it)
    for it in SC.find_by_role(scene, "texgroup", first=False) or []:   # 0.43.5: empty texture groups
        if not list(it.children()):
            add(it)
    for m in scene.iterItems("mask"):
        try:
            tag = m.channel("ptag").get()
        except Exception:
            continue
        if tag in ("QK_Flag", SC.CANVAS_NAME, "QK_Hintergrund", getattr(SC, "SCRATCH_TAG", None)):
            for c in m.children():
                add(c, graph=c.type == "material.octaneRenderer")
            add(m)
    for role in ("bgmesh", "bgop", "bgmask"):
        add(SC.find_by_role(scene, role))
    add(SC.find_by_role(scene, "bgmat"), graph=True)
    add(SC.find_by_role(scene, "canvas"))
    for role in ("mat", "emis", "diffuse", "bakeimg", "lookw", "lookdrv", "lookadd", "adoptgate",
                 "bgdiffuse", "bgemis", "bgimg", "flagmat", "flagmask", "oslstudio", "osldrv",
                 "bglookimg", "bglookw", "bglookdrv", "bglookadd"):
        for it in SC.find_by_role(scene, role, first=False) or []:
            add(it, graph=role in ("mat",))
    clips.extend(SC.find_by_role(scene, "bake", first=False) or [])
    return list(dict.fromkeys(ids)), clips


class CmdRemoveStudio(BasicCommand):
    """studio.removeStudio -- removes everything the kit created: lights
    (like studio.deleteLight), flags, background plane, studio sphere with
    material and empty kit folders. The environment stays."""

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Execute(self, msg, flags):
        try:
            scene = modo.Scene()
            rigs = SC.all_rigs(scene)
            if rigs:
                SC.run("select.item {%s} set" % rigs[0].id)
                for r in rigs[1:]:
                    SC.run_soft("select.item {%s} add" % r.id)
                SC.run("studio.deleteLight")
            ids, clips = studio_parts(scene)
            alive = set(i.id for i in scene.items())
            ids = [i for i in ids if i in alive]
            if ids:
                SC._delete(ids)
            alive = set(i.id for i in scene.items())
            clips = [c for c in clips if c.id in alive]
            if clips:
                SC.run("select.item {%s} set" % clips[0].id)
                for c in clips[1:]:
                    SC.run_soft("select.item {%s} add" % c.id)
                SC.run_soft("clip.delete")
            for role in ("fold_targets", "fold_lights", "fold_root"):
                f = SC.find_by_role(scene, role)
                if f is not None and not list(f.children()):
                    SC._delete([f.id])
            # 0.42.1: groups created during setup (schematic workspace,
            # Octane node groups of the kit materials). scene.items() returns
            # no groups -> ask for "group" explicitly.
            own = ("%s_OctaneMat Nodes" % SC.CANVAS_NAME, "QK_Hintergrund_OctaneMat Nodes")
            grps = [g.id for g in scene.items("group")
                    if SC.read_tag(g, SC.TAG_ROLE) == "workspace" or g.name in own]
            if grps:
                SC._delete(grps)
            SC.run_soft("!select.drop item")
            SC.run_soft("octane.refresh")
            SC.log("Studio removed: %d lights, %d parts, %d clips, %d groups" % (len(rigs), len(ids), len(clips), len(grps)))
        except Exception as e:
            for l in traceback.format_exc().splitlines():
                SC.log("ERROR: " + l)
            SC.fail(msg, "Remove Studio failed", e)


lx.bless(CmdRemoveStudio, "studio.removeStudio")
