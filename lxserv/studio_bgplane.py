# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
# (taken from qkCamera Kit 1.3.0, cam_plane_meshop.py, own names,
#  so both kits run side by side; 0.14: + UV map "Texture" 0..1)
"""
qkLight.bgPlane MeshOp -- background plane that always fills the frame
=====================================================================

A Mesh Operator that generates a single quad sized to exactly fill
the frustum of a linked camera at a given distance, taking the camera's
film offset (lens shift / parallel sensor displacement) into account.

Architecture follows Foundry's manual-MeshOp pattern, extended with a
custom Schematic graph so a camera can be wired into the operator
from the Schematic viewport or via helper commands.

    CameraPlaneInstance     -- per-attachment marker (lxifc.PackageInstance)
    CameraPlanePackage      -- declares channels and graphs
                               (lxifc.Package + ChannelUI)
    CameraPlaneSchematic    -- declares the cameraPlane.camera graph
                               so the Modo dep-graph knows about it
                               (lxifc.SchematicConnection + SchemaDest)
    CameraPlaneMeshOp       -- builds the geometry (lxifc.MeshOperation)
    CameraPlaneModifier     -- reads channels + graph link, allocates
                               a MeshOp (lxifc.Modifier)
    CameraPlaneServer       -- iterates items of our type
                               (lxifc.EvalModifier)

Four lx.bless calls register the schematic graph, the package, the eval
modifier, and the two helper commands.

The custom graph 'cameraPlane.camera' connects a *camera item* (source,
i.e. the 'from' end of the connection) to the *MeshOp item* (destination).
This direction is the schematic convention: connections point from a
provider into a consumer. To read the camera item from inside the
modifier we therefore use the REVERSE direction of the graph.

Maths recap:
    scale  = distance / focalLength
    halfW  = (apertureX / 2) * scale
    halfH  = (apertureY / 2) * scale
    shiftX = filmOffsetX * scale
    shiftY = filmOffsetY * scale

Plane corners in camera-local space (Modo camera looks down -Z):

    (-halfW + shiftX, -halfH + shiftY, -distance)
    ( halfW + shiftX, -halfH + shiftY, -distance)
    ( halfW + shiftX,  halfH + shiftY, -distance)
    (-halfW + shiftX,  halfH + shiftY, -distance)
"""

import os
import sys
import traceback

# Be explicit about the lxserv dir on sys.path, matches what we did in
# the obj/ies kits.
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

import lx
import lxu
import lxu.object
import lxu.command
import lxu.select
import lxifc


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
SERVER_NAME = "qkLight.bgPlane"
LOG_NAME = "qkLight.bgPlane"

# Channels on our MeshOp item.
CHAN_DISTANCE = "distance"
CHAN_FOLLOW = "followCamera"
CHAN_MATERIAL = "materialTag"

# Default material-tag value if the user doesn't set anything.
DEFAULT_MATERIAL = "QK_Hintergrund"

# Item-graph that links MeshOp item -> camera item (forward direction).
GRAPH_CAMERA = "qkLight.bgPlane.camera"

# Direction flags for AddChannelName.
READ = lx.symbol.fECHAN_READ
WRITE = lx.symbol.fECHAN_WRITE

# Camera channels we read. We resolve these via lx.symbol.* with a
# string fallback because the symbol names have been stable across
# many Modo versions but the underlying string names occasionally
# differ between builds (e.g. apertureCenterX on very old versions).
def _sym(name, fallback):
    """Return lx.symbol.<name> if it exists, else the fallback string."""
    return getattr(lx.symbol, name, fallback)


CAM_CHAN_FOCAL = _sym("sICHAN_CAMERA_FOCALLEN", "focalLen")
CAM_CHAN_APERTURE_X = _sym("sICHAN_CAMERA_APERTUREX", "apertureX")
CAM_CHAN_APERTURE_Y = _sym("sICHAN_CAMERA_APERTUREY", "apertureY")
# Film offset (lens shift). On every current build lx.symbol resolves
# these to 'offsetX' / 'offsetY', which is what actually gets used; the
# literal strings below are only reached if the symbol is missing
# entirely. Do not read the fallbacks as "the channel names" -- an earlier
# revision of this kit's README did, which made it look as though the
# offset was being ignored when in fact it was resolving correctly.
CAM_OFFSET_X_CANDIDATES = (
    _sym("sICHAN_CAMERA_OFFSETX", "offsetX"),
    "filmOffsetX",
    "apertureCenterX",
)
CAM_OFFSET_Y_CANDIDATES = (
    _sym("sICHAN_CAMERA_OFFSETY", "offsetY"),
    "filmOffsetY",
    "apertureCenterY",
)

# Film-fit + per-camera resolution override. Together these define how
# the rendered image relates to the sensor aperture, which is what the
# Camera Plane has to mirror to actually match the rendered frame.
CAM_CHAN_FILMFIT = _sym("sICHAN_CAMERA_FILMFIT", "filmFit")
CAM_CHAN_RESOVERRIDE = _sym("sICHAN_CAMERA_RESOVERRIDE", "resOverride")
CAM_CHAN_RESX = _sym("sICHAN_CAMERA_RESX", "resX")
CAM_CHAN_RESY = _sym("sICHAN_CAMERA_RESY", "resY")

# Film-fit value strings. Modo stores filmFit as a string channel with
# one of these values; older builds may use the integer index instead,
# so we look at both forms in the modifier.
FILMFIT_FILL = _sym("sICVAL_CAMERA_FILMFIT_FILL", "fill")
FILMFIT_HORIZONTAL = _sym("sICVAL_CAMERA_FILMFIT_HORIZONTAL",
                          "horizontal")
FILMFIT_VERTICAL = _sym("sICVAL_CAMERA_FILMFIT_VERTICAL", "vertical")
FILMFIT_OVERSCAN = _sym("sICVAL_CAMERA_FILMFIT_OVERSCAN", "overscan")

# Render-item (polyRender) resolution channels -- used when the camera's
# resOverride is off and the scene-wide render settings apply.
RENDER_ITEM_TYPE = "polyRender"
RENDER_CHAN_RESX = _sym("sICHAN_POLYRENDER_RESX", "resX")
RENDER_CHAN_RESY = _sym("sICHAN_POLYRENDER_RESY", "resY")

# Helper command names.
LINK_CMD = "qkLight.bgPlane.linkCamera"
UNLINK_CMD = "qkLight.bgPlane.unlinkCamera"
PICK_CMD = "qkLight.bgPlane.pickCamera"

# Internal value used in the camera-picker popup to represent
# "no camera linked". An empty string would collide with how Modo
# treats unset argument values, so we use a sentinel.
PICK_NONE_VALUE = "(none)"


# ---------------------------------------------------------------------------
# Tiny 4x4 matrix helpers (no numpy)
# ---------------------------------------------------------------------------
def _mat_to_list(modo_xfrm):
    """Convert a Modo Matrix-compatible object to a row-major 4x4 list."""
    m = lx.object.Matrix(modo_xfrm).Get4()
    return [list(row) for row in m]


def _mat_invert(m):
    """Invert a 4x4 row-major matrix via Gauss-Jordan with partial pivoting."""
    n = 4
    aug = [row[:] + [1.0 if i == j else 0.0 for j in range(n)]
           for i, row in enumerate(m)]
    for col in range(n):
        pivot = col
        for r in range(col + 1, n):
            if abs(aug[r][col]) > abs(aug[pivot][col]):
                pivot = r
        if abs(aug[pivot][col]) < 1e-12:
            raise ValueError("singular matrix")
        if pivot != col:
            aug[col], aug[pivot] = aug[pivot], aug[col]
        pv = aug[col][col]
        aug[col] = [v / pv for v in aug[col]]
        for r in range(n):
            if r == col:
                continue
            f = aug[r][col]
            if f != 0.0:
                aug[r] = [aug[r][k] - f * aug[col][k] for k in range(2 * n)]
    return [row[n:] for row in aug]


def _mat_mul(a, b):
    out = [[0.0] * 4 for _ in range(4)]
    for i in range(4):
        for j in range(4):
            s = 0.0
            for k in range(4):
                s += a[i][k] * b[k][j]
            out[i][j] = s
    return out


def _mat_apply_point(m, pt):
    x, y, z = pt
    return (
        m[0][0] * x + m[0][1] * y + m[0][2] * z + m[0][3],
        m[1][0] * x + m[1][1] * y + m[1][2] * z + m[1][3],
        m[2][0] * x + m[2][1] * y + m[2][2] * z + m[2][3],
    )


def _normalize_filmfit(value):
    """Convert any of Modo's filmFit channel value representations into
    one of the four canonical strings: 'fill', 'horizontal', 'vertical',
    'overscan'. Falls back to 'fill' if the value is unknown.

    Modo may return filmFit as either a case-sensitive string (the
    canonical form on most builds) or as a small integer index. We
    handle both. The integer mapping observed in practice is:
        0 = fill, 1 = horizontal, 2 = vertical, 3 = overscan.
    """
    # Integer form.
    if isinstance(value, int):
        return {0: "fill", 1: "horizontal", 2: "vertical",
                3: "overscan"}.get(value, "fill")
    # String form; normalize case + whitespace.
    if isinstance(value, str):
        v = value.strip().lower()
        if v in ("fill", "horizontal", "vertical", "overscan"):
            return v
    # Match the symbol constants too, in case the caller passes them
    # straight through without lowercasing.
    if value == FILMFIT_FILL:
        return "fill"
    if value == FILMFIT_HORIZONTAL:
        return "horizontal"
    if value == FILMFIT_VERTICAL:
        return "vertical"
    if value == FILMFIT_OVERSCAN:
        return "overscan"
    return "fill"


def _xfrm_to_4x4(world_xfrm):
    """Convert the (3x3 matrix, position vec) tuple returned by
    Locator.WorldTransform into a 4x4 row-major matrix.

    The 3x3 part holds rotation + scale + shear; the position vector is
    the translation in world space. Combining them gives the standard
    column-major-style 4x4 world matrix written out row-major:

        | m00 m01 m02 px |
        | m10 m11 m12 py |
        | m20 m21 m22 pz |
        |   0   0   0  1 |
    """
    rot = world_xfrm[0]    # 3x3 tuple-of-tuples
    pos = world_xfrm[1]    # length-3 vector
    return [
        [rot[0][0], rot[0][1], rot[0][2], pos[0]],
        [rot[1][0], rot[1][1], rot[1][2], pos[1]],
        [rot[2][0], rot[2][1], rot[2][2], pos[2]],
        [0.0,       0.0,       0.0,       1.0],
    ]


# ---------------------------------------------------------------------------
# 1) PackageInstance -- per-attachment marker.
# ---------------------------------------------------------------------------
class CameraPlaneInstance(lxifc.PackageInstance):
    """Empty marker class. Required so the package can be attached to
    items at all. No per-item Python state needed."""
    pass


# ---------------------------------------------------------------------------
# 2) Package -- declares user channels.
# ---------------------------------------------------------------------------
class CameraPlanePackage(lxifc.Package, lxifc.ChannelUI):
    """Declares 'distance' and 'followCamera' channels. These show up
    in the operator's properties panel via the .cfg sheet."""

    def pkg_SetupChannels(self, add_chan):
        ac = lxu.object.AddChannel(add_chan)

        # Distance from the camera in scene units (Modo meters).
        ac.NewChannel(CHAN_DISTANCE, lx.symbol.sTYPE_DISTANCE)
        ac.SetDefault(1.0, 0)

        # Follow toggle. Default on => plane sits in world space view.
        ac.NewChannel(CHAN_FOLLOW, lx.symbol.sTYPE_BOOLEAN)
        ac.SetDefault(1.0, 1)

        # Material tag written onto the generated polygon. Picked up by
        # the Shader Tree's Material Group node with the same name. The
        # default of "Imageplane" only kicks in when the field is empty
        # at evaluation time -- see the Modifier below.
        ac.NewChannel(CHAN_MATERIAL, lx.symbol.sTYPE_STRING)

    def cui_UIHints(self, name, chan_hint):
        # No per-channel hints needed for now.
        pass

    def pkg_TestInterface(self, guid):
        # We only need to advertise PackageInstance here. The
        # MeshOperation is delivered via the modifier's output channel,
        # not via the package itself.
        return lx.service.GUID().Compare(guid, lx.symbol.u_PACKAGEINSTANCE) == 0

    def pkg_Attach(self):
        return CameraPlaneInstance()


# ---------------------------------------------------------------------------
# 2b) Schematic -- declares the custom 'cameraPlane.camera' graph so that
#     Modo knows it exists, allows connections from the schematic
#     viewport, and most importantly: triggers re-evaluation when the
#     graph changes.
#
# Without this server the graph effectively doesn't exist for Modo: a
# call to graph.AddLink() does nothing useful, GraphLookup may return a
# stale handle, and dependency tracking is broken. This was the
# root cause of "I link the camera but nothing happens" in the previous
# revisions of this kit.
# ---------------------------------------------------------------------------
class CameraPlaneSchematic(lxifc.SchematicConnection, lxifc.SchemaDest):
    """Schematic-graph server.

    Modo asks this server two questions when the user drags a connection
    in the Schematic viewport:

      schm_ItemFlags(item):
          Given the destination item, return whether and how this
          schematic connection accepts inputs. fSCON_SINGLE means
          "at most one source can be connected at a time" -- which is
          what we want: one camera per cameraPlane MeshOp.

      schm_AllowConnect(from_obj, to_obj):
          Given a candidate source and a destination, return whether
          the connection is legal. We accept only camera items.

      schm_GraphName():
          The name of the graph this server is responsible for.
    """

    def __init__(self):
        self.scn_svc = lx.service.Scene()

    def schm_ItemFlags(self, item):
        """Allow exactly one source per cameraPlane MeshOp item."""
        item = lx.object.Item(item)
        try:
            mop_type = self.scn_svc.ItemTypeLookup(SERVER_NAME)
        except Exception:
            return 0
        if item.Type() == mop_type:
            return lx.symbol.fSCON_SINGLE
        return 0

    def schm_AllowConnect(self, from_obj, to_obj):
        """Only accept camera items as sources."""
        try:
            from_item = lx.object.Item(from_obj)
            cam_type = self.scn_svc.ItemTypeLookup("camera")
            return from_item.TestType(cam_type)
        except Exception:
            return False

    def schm_GraphName(self):
        return GRAPH_CAMERA


# ---------------------------------------------------------------------------
# 3) MeshOperation -- writes the four corners + one quad into the mesh.
# ---------------------------------------------------------------------------
class CameraPlaneMeshOp(lxifc.MeshOperation):
    """Allocated fresh by the Modifier every time something changes.

    Fields are filled in by the modifier *before* mop_Evaluate runs.
    Keeping them as plain Python attributes makes mop_Compare cheap and
    keeps mop_Evaluate free of lx.* calls until the very end.
    """

    def __init__(self):
        # Defaults; overwritten by the modifier.
        self.have_camera = False
        self.distance = 1.0
        self.follow = True
        self.focal = 0.05
        self.aperture_x = 0.036
        self.aperture_y = 0.024
        self.offset_x = 0.0
        self.offset_y = 0.0
        # Render-aspect handling: filmFit (string or int) plus the
        # currently effective render resolution. When render_x/y are
        # both > 0 we compute an effective aperture that matches what
        # the rendered image actually shows. Otherwise we fall back to
        # the raw sensor aperture (= as if render aspect == sensor
        # aspect, i.e. no fit adjustment).
        self.film_fit = FILMFIT_FILL
        self.render_x = 0.0
        self.render_y = 0.0
        # Material tag to assign to the generated polygon. The host
        # mesh item already has one Material tag pre-applied via the
        # standard 'Material' tag type (LXi_POLYTAG_MATERIAL), but a
        # procedural polygon starts untagged. We always set this.
        self.material = DEFAULT_MATERIAL
        # Optional world transforms (None if follow is off or unavailable).
        self.cam_world = None
        self.mesh_world = None

    # -- film-fit aperture --------------------------------------------------
    def _effective_aperture(self):
        """Return (eff_x, eff_y): the aperture as actually seen in the
        rendered image, accounting for Film Fit + render aspect.

        Modo's Film Fit setting determines how the sensor aperture
        relates to a render output whose aspect differs from the
        sensor's aspect. With horizontal/vertical fit one axis stays
        locked and the other becomes (aperture_locked / render_aspect)
        or (aperture_locked * render_aspect) respectively. With Fill
        the entire sensor stays inside the frame; with Overscan the
        sensor covers the frame.

        If we don't have valid render dimensions we fall back to the
        raw sensor aperture, which matches the previous behaviour.
        """
        ax, ay = self.aperture_x, self.aperture_y
        rx, ry = self.render_x, self.render_y
        if rx <= 0.0 or ry <= 0.0 or ax <= 0.0 or ay <= 0.0:
            return ax, ay

        render_aspect = rx / ry
        sensor_aspect = ax / ay
        # Normalize the film-fit value: it can come back as either a
        # case-sensitive string ("Horizontal", "vertical" etc.) or an
        # integer index 0..3. We convert to a small set of constants.
        mode = _normalize_filmfit(self.film_fit)

        if mode == "horizontal":
            return ax, ax / render_aspect
        if mode == "vertical":
            return ay * render_aspect, ay
        if mode == "overscan":
            # Sensor covers the entire frame. Whichever sensor axis is
            # the *limiting* one (sensor narrower than render in that
            # axis) gets enlarged to fill.
            if render_aspect >= sensor_aspect:
                # Render is wider than sensor -> enlarge horizontally.
                return ay * render_aspect, ay
            return ax, ax / render_aspect
        # Default = fill: entire sensor fits inside the frame.
        if render_aspect >= sensor_aspect:
            # Render is wider than sensor -> horizontal fit, vertical
            # is cropped (effective height shrinks).
            return ax, ax / render_aspect
        # Render is taller than sensor -> vertical fit, horizontal
        # cropped (effective width shrinks).
        return ay * render_aspect, ay

    # -- core ---------------------------------------------------------------
    def mop_Evaluate(self, mesh, sel_type, sel_mode):
        try:
            self._do_evaluate(mesh)
        except Exception:
            lx.out("qkLight.bgPlane: mop_Evaluate error\n"
                   + traceback.format_exc())

    def _do_evaluate(self, mesh):
        # Non-destructive bail-out cases.
        if not self.have_camera:
            return
        if self.focal <= 0.0:
            return

        # Resolve the effective aperture based on Film Fit + render
        # aspect. This is what makes the plane match the actual
        # rendered frame instead of just the raw sensor.
        eff_x, eff_y = self._effective_aperture()

        scale = self.distance / self.focal
        half_w = (eff_x * 0.5) * scale
        half_h = (eff_y * 0.5) * scale
        sx = self.offset_x * scale
        sy = self.offset_y * scale
        z = -self.distance

        # CCW winding when viewed from +Z (so the normal faces the camera).
        corners = [
            (-half_w + sx, -half_h + sy, z),   # BL
            ( half_w + sx, -half_h + sy, z),   # BR
            ( half_w + sx,  half_h + sy, z),   # TR
            (-half_w + sx,  half_h + sy, z),   # TL
        ]

        if self.follow and self.cam_world is not None:
            # Apply only the camera's world transform. The result is in
            # WORLD space; downstream Modo will then apply the host
            # mesh item's own transform on top of this. For best
            # results the host mesh item should sit at identity.
            try:
                corners = [_mat_apply_point(self.cam_world, c)
                           for c in corners]
            except Exception:
                lx.out("qkLight.bgPlane: transform failed, placing in "
                       "camera-local space.\n" + traceback.format_exc())

        # Write geometry.
        mesh_obj = lxu.object.Mesh(mesh)
        point_acc = lxu.object.Point(mesh_obj.PointAccessor())
        poly_acc = lxu.object.Polygon(mesh_obj.PolygonAccessor())

        point_ids = [point_acc.New(c) for c in corners]

        # Polygon.New(type, storage_of_point_ids, count, reverse_flag).
        # Build the storage buffer following the PlaneTool example from
        # the Modo SDK: allocate empty, set type to 'p' (point ID),
        # set the size to the number of points, then write the values.
        pt_storage = lx.object.storage()
        pt_storage.setType('p')
        pt_storage.setSize(len(point_ids))
        pt_storage.set(point_ids)
        # IMPORTANT: capture the returned polygon ID -- we need it to
        # select the polygon before stamping the material tag.
        poly_id = poly_acc.New(lx.symbol.iPTYP_FACE, pt_storage,
                               len(point_ids), 0)

        # Stamp the material tag using the StringTag pattern proven in
        # the IES MeshOp kit. The key insight is that:
        #   1) the polygon must be SELECTED on the accessor before the
        #      tag write -- New() doesn't leave it selected reliably
        #   2) the StringTag cast is from the same accessor object
        #   3) SetMeshEdits MUST include f_MESHEDIT_POL_TAGS, otherwise
        #      Modo silently drops the tag change on the floor and the
        #      Shader Tree never sees the new material name.
        tag_value = (self.material or DEFAULT_MATERIAL).strip() \
            or DEFAULT_MATERIAL
        tag_ok = False
        try:
            poly_acc.Select(poly_id)
            string_tag = lx.object.StringTag(poly_acc)
            string_tag.Set(lx.symbol.i_POLYTAG_MATERIAL, tag_value)
            tag_ok = True
        except Exception:
            lx.out("qkLight.bgPlane: failed to set material tag\n"
                   + traceback.format_exc())

        # qkLight 0.14: UV map "Texture" 0..1 (BL, BR, TR, TL), so the
        # baked background image fits the plane exactly.
        uv_ok = False
        try:
            mmap = lx.object.MeshMap(mesh_obj.MeshMapAccessor())
            try:
                mmap.SelectByName(lx.symbol.i_VMAP_TEXTUREUV, "Texture")
                map_id = mmap.ID()
            except Exception:
                map_id = mmap.New(lx.symbol.i_VMAP_TEXTUREUV, "Texture")
            poly_acc.Select(poly_id)
            uv_st = lx.object.storage('f', 2)
            for pid, uv in zip(point_ids, ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))):
                uv_st.set(uv)
                poly_acc.SetMapValue(pid, map_id, uv_st)
            uv_ok = True
        except Exception:
            lx.out("qkLight.bgPlane: UV failed\n" + traceback.format_exc())

        # Geometry flag is mandatory; POL_TAGS is required for tag
        # changes to actually persist into the procedural mesh cache.
        flags = lx.symbol.f_MESHEDIT_GEOMETRY
        if tag_ok:
            flags |= lx.symbol.f_MESHEDIT_POL_TAGS
        if uv_ok:
            flags |= getattr(lx.symbol, "f_MESHEDIT_MAP_UV", 0) | \
                getattr(lx.symbol, "f_MESHEDIT_MAP_OTHER", 0)
        mesh_obj.SetMeshEdits(flags)

    # -- caching ------------------------------------------------------------
    def mop_Compare(self, other):
        """Tell Modo whether two evaluations are equivalent.

        Return 0 if equivalent, non-zero otherwise. Comparing the small
        set of input fields is much cheaper than rebuilding the mesh.
        """
        try:
            keys = ("have_camera", "distance", "follow", "focal",
                    "aperture_x", "aperture_y", "offset_x", "offset_y",
                    "film_fit", "render_x", "render_y",
                    "material", "cam_world", "mesh_world")
            for k in keys:
                if getattr(self, k) != getattr(other, k):
                    return 1
            return 0
        except AttributeError:
            return 1


# ---------------------------------------------------------------------------
# 4) Modifier -- reads channel values and produces a MeshOperation.
# ---------------------------------------------------------------------------
class CameraPlaneModifier(lxifc.Modifier):
    """One modifier per attached item. Channel indices are cached in
    __init__ so mod_Evaluate stays fast on every viewport tick."""

    def __init__(self, item, item_eval):
        self._attr = lx.object.Attributes(item_eval)
        self._eval = lx.object.Evaluation(item_eval)
        self._item_raw = item                       # COM object
        self._item = lx.object.Item(item)           # convenience handle

        add = self._eval.AddChannelName

        # Output: mesh-op channel that holds the MeshOperation object.
        self._output_index = add(item, lx.symbol.sICHAN_MESHOP_OBJ, WRITE)

        # Our own channels.
        self._idx_distance = add(item, CHAN_DISTANCE, READ)
        self._idx_follow = add(item, CHAN_FOLLOW, READ)
        self._idx_material = add(item, CHAN_MATERIAL, READ)

        # Camera link resolution + camera channel deps.
        self._cam = None
        self._cam_ident = ""
        self._idx_cam_focal = -1
        self._idx_cam_ap_x = -1
        self._idx_cam_ap_y = -1
        self._idx_cam_off_x = -1
        self._idx_cam_off_y = -1
        self._idx_cam_filmfit = -1
        self._idx_cam_resoverride = -1
        self._idx_cam_resx = -1
        self._idx_cam_resy = -1
        # Render-item resolution: we resolve the polyRender item (if
        # there is one in the scene) and register READ deps on its
        # resolution channels so the plane updates when the global
        # render settings change.
        self._render_item = None
        self._idx_render_resx = -1
        self._idx_render_resy = -1
        self._idx_time = -1

        try:
            scene = self._item.Context()
            # Lookup the graph. After CameraPlaneSchematic is blessed
            # this returns a valid handle. Camera (from) -> MeshOp (to),
            # so we read the REVERSE direction to find the camera.
            graph = lx.object.ItemGraph(scene.GraphLookup(GRAPH_CAMERA))
            if graph.RevCount(self._item) > 0:
                cam = lx.object.Item(graph.RevByIndex(self._item, 0))
                cam_type = lx.service.Scene().ItemTypeLookup("camera")
                if cam.TestType(cam_type):
                    self._cam = cam
                    self._cam_ident = cam.Ident()
                    self._register_camera_channels(add, cam)
        except Exception:
            lx.out("qkLight.bgPlane: link resolve failed\n"
                   + traceback.format_exc())

        # Ask Modo to track the evaluation time as an input. That way
        # any time change invalidates this modifier and re-evaluates it,
        # so animated camera transforms drive an animated plane.
        try:
            self._idx_time = self._eval.ReadTime()
        except Exception:
            self._idx_time = -1

        # mod_Test uses this to detect channel-count changes.
        self._chan_cnt = self._item.ChannelCount()

    def _register_camera_channels(self, add, cam):
        """Add READ dependencies on the camera channels we need.

        Reading these via AddChannelName means Modo re-evaluates the
        modifier whenever any of them change -- including the camera's
        TRANSFORM channels (translation / rotation / scale), because
        those drive the WorldTransform we compute via the Locator
        interface below.
        """
        try:
            self._idx_cam_focal = add(cam, CAM_CHAN_FOCAL, READ)
        except Exception:
            pass
        try:
            self._idx_cam_ap_x = add(cam, CAM_CHAN_APERTURE_X, READ)
        except Exception:
            pass
        try:
            self._idx_cam_ap_y = add(cam, CAM_CHAN_APERTURE_Y, READ)
        except Exception:
            pass
        for nm in CAM_OFFSET_X_CANDIDATES:
            try:
                self._idx_cam_off_x = add(cam, nm, READ)
                break
            except Exception:
                continue
        for nm in CAM_OFFSET_Y_CANDIDATES:
            try:
                self._idx_cam_off_y = add(cam, nm, READ)
                break
            except Exception:
                continue

        # Film-fit + camera-level resolution override. These determine
        # how the rendered image relates to the sensor aperture, so the
        # plane has to react to any of them changing.
        try:
            self._idx_cam_filmfit = add(cam, CAM_CHAN_FILMFIT, READ)
        except Exception:
            pass
        try:
            self._idx_cam_resoverride = add(cam, CAM_CHAN_RESOVERRIDE,
                                            READ)
        except Exception:
            pass
        try:
            self._idx_cam_resx = add(cam, CAM_CHAN_RESX, READ)
        except Exception:
            pass
        try:
            self._idx_cam_resy = add(cam, CAM_CHAN_RESY, READ)
        except Exception:
            pass

        # Resolve the scene's render item (typically the single
        # polyRender) and register its resolution channels as deps too,
        # so that changing render-output resolution in Frame settings
        # also updates the plane.
        try:
            scene = self._item.Context()
            render_type = lx.service.Scene().ItemTypeLookup(
                RENDER_ITEM_TYPE)
            n = scene.ItemCount(render_type)
            if n > 0:
                ritem = scene.ItemByIndex(render_type, 0)
                self._render_item = ritem
                try:
                    self._idx_render_resx = add(ritem, RENDER_CHAN_RESX,
                                                READ)
                except Exception:
                    pass
                try:
                    self._idx_render_resy = add(ritem, RENDER_CHAN_RESY,
                                                READ)
                except Exception:
                    pass
        except Exception:
            lx.out("qkLight.bgPlane: failed to register render-item "
                   "dependencies\n" + traceback.format_exc())

        # Register a dependency on the camera's WORLD-TRANSFORM so that
        # moving the camera triggers re-evaluation.
        #
        # Locator items (camera, mesh, light...) do NOT have their own
        # position/rotation/scale channels. Instead each locator is
        # connected to a number of *transform items* via the
        # sGRAPH_XFRMCORE graph, and those transform items hold the
        # actual scalar channels.
        #
        # We walk that graph and register EVERY channel on each
        # connected transform item as a READ dependency, enumerating
        # by index rather than guessing names. This way we catch
        # pos.X/Y/Z, rot.X/Y/Z, scl.X/Y/Z, matrix outputs, and any
        # extra channels Modo's transform items happen to expose --
        # without throwing exceptions on names that don't exist.
        try:
            scene = self._item.Context()
            xfrm_graph = lx.object.ItemGraph(
                scene.GraphLookup(lx.symbol.sGRAPH_XFRMCORE))
            xfrm_count = xfrm_graph.RevCount(cam)
            for i in range(xfrm_count):
                xfrm_item = lx.object.Item(xfrm_graph.RevByIndex(cam, i))
                try:
                    chan_n = xfrm_item.ChannelCount()
                except Exception:
                    continue
                for c in range(chan_n):
                    try:
                        nm = xfrm_item.ChannelName(c)
                        add(xfrm_item, nm, READ)
                    except Exception:
                        # Some channels can't be added as deps; skip
                        # them quietly. Missing one channel is fine,
                        # as long as we catch the ones that actually
                        # drive the camera's transform.
                        pass
        except Exception:
            lx.out("qkLight.bgPlane: failed to register camera transform "
                   "dependencies\n" + traceback.format_exc())

        # NOTE: we don't register transform deps on our own MeshOp
        # item -- a MeshOp item is not a locator and has no transform
        # channels. The plane is written in world space and any
        # transform applied to the *host* mesh item is layered on
        # top automatically by Modo's procedural stack.

    # ---- Modifier interface -----------------------------------------------
    def mod_Test(self, item, index):
        """Return True if our cached channel layout is still valid.

        We invalidate the modifier (i.e. return False) when:
          - the channel count on the MeshOp item changed (user added
            their own channel etc.)
          - the camera link target changed.

        The actual graph-link change event is delivered to us via the
        sMOD_GRAPHLIST tag below; without that tag, link changes
        wouldn't even trigger this call.
        """
        try:
            item_obj = lx.object.Item(item)
            if item_obj.ChannelCount() != self._chan_cnt:
                return False
            current_cam_ident = ""
            try:
                scene = item_obj.Context()
                graph = lx.object.ItemGraph(scene.GraphLookup(GRAPH_CAMERA))
                if graph.RevCount(item_obj) > 0:
                    cam = lx.object.Item(graph.RevByIndex(item_obj, 0))
                    current_cam_ident = cam.Ident()
            except Exception:
                pass
            return current_cam_ident == self._cam_ident
        except Exception:
            return False

    def mod_Evaluate(self):
        try:
            self._do_eval()
        except Exception:
            lx.out("qkLight.bgPlane: mod_Evaluate error\n"
                   + traceback.format_exc())

    def _do_eval(self):
        mop = CameraPlaneMeshOp()
        mop.distance = self._attr.GetFlt(self._idx_distance)
        mop.follow = bool(self._attr.GetInt(self._idx_follow))

        # Read the material tag. An empty string means the user didn't
        # set one; fall back to the kit-wide default.
        try:
            mat_value = self._attr.GetString(self._idx_material) or ""
        except Exception:
            mat_value = ""
        mop.material = mat_value.strip() or DEFAULT_MATERIAL

        if self._cam is not None and self._idx_cam_focal >= 0 \
                and self._idx_cam_ap_x >= 0 and self._idx_cam_ap_y >= 0:
            mop.have_camera = True
            mop.focal = self._attr.GetFlt(self._idx_cam_focal)
            mop.aperture_x = self._attr.GetFlt(self._idx_cam_ap_x)
            mop.aperture_y = self._attr.GetFlt(self._idx_cam_ap_y)
            if self._idx_cam_off_x >= 0:
                mop.offset_x = self._attr.GetFlt(self._idx_cam_off_x)
            if self._idx_cam_off_y >= 0:
                mop.offset_y = self._attr.GetFlt(self._idx_cam_off_y)

            # Film fit: stored as string in modern Modo, int in older
            # builds. Try both forms.
            if self._idx_cam_filmfit >= 0:
                try:
                    mop.film_fit = self._attr.GetString(
                        self._idx_cam_filmfit)
                except Exception:
                    try:
                        mop.film_fit = self._attr.GetInt(
                            self._idx_cam_filmfit)
                    except Exception:
                        pass

            # Resolve the effective render resolution:
            #   - if camera-level resOverride is on, use the camera's
            #     own resX/resY
            #   - otherwise use the polyRender item's resX/resY (these
            #     are the scene's Frame settings)
            res_override = False
            if self._idx_cam_resoverride >= 0:
                try:
                    res_override = bool(self._attr.GetInt(
                        self._idx_cam_resoverride))
                except Exception:
                    res_override = False

            rx = ry = 0.0
            if res_override and self._idx_cam_resx >= 0 \
                    and self._idx_cam_resy >= 0:
                try:
                    rx = float(self._attr.GetInt(self._idx_cam_resx))
                    ry = float(self._attr.GetInt(self._idx_cam_resy))
                except Exception:
                    try:
                        rx = self._attr.GetFlt(self._idx_cam_resx)
                        ry = self._attr.GetFlt(self._idx_cam_resy)
                    except Exception:
                        pass
            if (rx <= 0.0 or ry <= 0.0) \
                    and self._idx_render_resx >= 0 \
                    and self._idx_render_resy >= 0:
                try:
                    rx = float(self._attr.GetInt(self._idx_render_resx))
                    ry = float(self._attr.GetInt(self._idx_render_resy))
                except Exception:
                    try:
                        rx = self._attr.GetFlt(self._idx_render_resx)
                        ry = self._attr.GetFlt(self._idx_render_resy)
                    except Exception:
                        pass
            mop.render_x = rx
            mop.render_y = ry

            # World transform via Locator.WorldTransform. We're back to
            # this path because the worldMatrix channel approach broke
            # in practice. The dependency tracking is done above via
            # registering every channel on the camera's transform items;
            # what's read here is the resulting evaluated matrix at the
            # current time.
            #
            # A MeshOp item itself is NOT a locator, so we only read
            # the camera's transform. The plane lands in world space;
            # the host mesh item's own transform (if any) is layered
            # on top automatically by Modo's procedural stack.
            if mop.follow:
                try:
                    # Resolve the current eval time. Inside a modifier
                    # the right way to get the time is via the time
                    # channel we registered with ReadTime(); the
                    # selection-service time can lag behind during
                    # background evaluation.
                    t = 0.0
                    if self._idx_time >= 0:
                        try:
                            t = self._attr.GetFlt(self._idx_time)
                        except Exception:
                            t = lx.service.Selection().GetTime()
                    else:
                        t = lx.service.Selection().GetTime()

                    scene = self._item.Context()
                    chan_read = lx.object.ChannelRead(
                        scene.Channels(None, t))

                    cam_loc = lx.object.Locator(self._cam)
                    cam_x = cam_loc.WorldTransform(chan_read)
                    mop.cam_world = _xfrm_to_4x4(cam_x)
                    # No mesh transform: the meshop item itself isn't
                    # a locator. The plane is written in world space.
                    mop.mesh_world = None
                except Exception:
                    lx.out("qkLight.bgPlane: world-xfrm read failed\n"
                           + traceback.format_exc())

        out_val = lx.object.ValueReference(
            self._attr.Value(self._output_index, 1))
        out_val.SetObject(mop)


# ---------------------------------------------------------------------------
# 5) EvalModifier (the actual server) -- iterates items of our type.
# ---------------------------------------------------------------------------
class CameraPlaneServer(lxifc.EvalModifier):

    def __init__(self):
        scn_svc = lx.service.Scene()
        self.item_type = scn_svc.ItemTypeLookup(SERVER_NAME)
        self.scene = None
        self.index = 0
        self.count = 0

    def eval_Reset(self, scene):
        self.scene = lx.object.Scene(scene)
        self.index = 0
        self.count = self.scene.ItemCount(self.item_type)

    def eval_Next(self):
        if self.index >= self.count:
            return 0, 0
        item = self.scene.ItemByIndex(self.item_type, self.index)
        self.index += 1
        return item, 0

    def eval_Alloc(self, item, index, item_eval):
        return CameraPlaneModifier(item, item_eval)


# ---------------------------------------------------------------------------
# Helper commands: link / unlink the selected camera.
# ---------------------------------------------------------------------------
class CameraPlaneLinkCmd(lxu.command.BasicCommand):
    """Wire the selected camera -> selected cameraPlane MeshOp.

    Replaces any existing forward link.
    """

    def __init__(self):
        lxu.command.BasicCommand.__init__(self)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Enable(self, msg):
        return True

    def basic_Execute(self, msg, flags):
        try:
            scn_svc = lx.service.Scene()
            cam_type = scn_svc.ItemTypeLookup("camera")
            mop_type = scn_svc.ItemTypeLookup(SERVER_NAME)

            items = lxu.select.ItemSelection().current()
            cam = next((it for it in items if it.TestType(cam_type)), None)
            mop = next((it for it in items if it.TestType(mop_type)), None)
            if cam is None or mop is None:
                lx.out("qkLight.bgPlane.linkCamera: select one camera AND one "
                       "cameraPlane MeshOp item before running.")
                return

            scene = mop.Context()
            graph = lx.object.ItemGraph(scene.GraphLookup(GRAPH_CAMERA))
            # Schematic convention: source ('from') is the provider --
            # i.e. the camera -- and the destination ('to') is the
            # consumer, our MeshOp. To remove any existing link we walk
            # the REVERSE direction from the MeshOp, which gives us the
            # current source(s).
            while graph.RevCount(mop) > 0:
                graph.DeleteLink(lx.object.Item(
                    graph.RevByIndex(mop, 0)), mop)
            graph.AddLink(cam, mop)
            lx.out("qkLight.bgPlane: linked '{}' -> '{}'".format(
                cam.UniqueName(), mop.UniqueName()))
        except Exception:
            lx.out("qkLight.bgPlane.linkCamera failed\n"
                   + traceback.format_exc())


class CameraPlaneUnlinkCmd(lxu.command.BasicCommand):
    """Remove the camera link from the selected cameraPlane MeshOp."""

    def __init__(self):
        lxu.command.BasicCommand.__init__(self)

    def cmd_Flags(self):
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def basic_Enable(self, msg):
        return True

    def basic_Execute(self, msg, flags):
        try:
            scn_svc = lx.service.Scene()
            mop_type = scn_svc.ItemTypeLookup(SERVER_NAME)
            items = lxu.select.ItemSelection().current()
            mop = next((it for it in items if it.TestType(mop_type)), None)
            if mop is None:
                lx.out("qkLight.bgPlane.unlinkCamera: select a cameraPlane "
                       "MeshOp first.")
                return
            scene = mop.Context()
            graph = lx.object.ItemGraph(scene.GraphLookup(GRAPH_CAMERA))
            # Camera (source) -> MeshOp (destination); walk Rev to find
            # the camera and delete the link in the correct direction.
            while graph.RevCount(mop) > 0:
                graph.DeleteLink(lx.object.Item(
                    graph.RevByIndex(mop, 0)), mop)
            lx.out("qkLight.bgPlane: unlinked '{}'".format(mop.UniqueName()))
        except Exception:
            lx.out("qkLight.bgPlane.unlinkCamera failed\n"
                   + traceback.format_exc())


# ---------------------------------------------------------------------------
# Camera-picker popup helpers.
#
# We want a single Form control that:
#   - lists every camera in the scene as a dropdown
#   - shows the currently linked camera as the selected entry
#   - sets / replaces / removes the graph link when the user picks one
#
# Implementation pieces:
#   * CameraListHints      -- the UIValueHints object that supplies the
#                             popup contents. Called whenever the form
#                             needs to (re-)build the popup.
#   * CameraPlanePickCmd   -- a BasicCommand with one string argument.
#                             Its arg_UIValueHints returns the list
#                             above; its basic_Execute applies the
#                             chosen item; its basic_Query feeds the
#                             control with the current selection so
#                             the popup reflects state.
# ---------------------------------------------------------------------------
class CameraListHints(lxifc.UIValueHints):
    """Provides the (internalName, userName) pairs for the camera popup.

    Internal names are the camera item *idents* (e.g. 'camera001'),
    which are persistent enough for this use case. Display names are
    the camera item's UniqueName as shown in the item list.

    The first entry is always '(none)' so the user can unlink without
    needing a separate button.
    """

    def __init__(self):
        self._entries = self._build()

    def _build(self):
        """Scan the current scene and assemble the dropdown items."""
        entries = [(PICK_NONE_VALUE, "(none)")]
        try:
            scn_svc = lx.service.Scene()
            cam_type = scn_svc.ItemTypeLookup("camera")
            scene = lxu.select.SceneSelection().current()
            count = scene.ItemCount(cam_type)
            for i in range(count):
                cam = scene.ItemByIndex(cam_type, i)
                entries.append((cam.Ident(), cam.UniqueName()))
        except Exception:
            # If we can't read the scene (e.g. at startup) just leave
            # the (none) entry in place rather than crashing the UI.
            pass
        return entries

    def uiv_Flags(self):
        return lx.symbol.fVALHINT_POPUPS

    def uiv_PopCount(self):
        return len(self._entries)

    def uiv_PopInternalName(self, index):
        return self._entries[index][0]

    def uiv_PopUserName(self, index):
        return self._entries[index][1]


class CameraPlanePickCmd(lxu.command.BasicCommand):
    """Set / replace / clear the camera link via a popup.

    Argument layout:
        camera  (string)  -- ident of the camera to link, or
                             PICK_NONE_VALUE / empty to unlink.

    The command is queryable: basic_Query returns the ident of the
    currently linked camera so the Form control shows the right entry.
    """

    def __init__(self):
        lxu.command.BasicCommand.__init__(self)
        # One string argument plus a UIValueHints attached to it.
        self.dyna_Add("camera", lx.symbol.sTYPE_STRING)
        # fCMDARG_QUERY -- this argument can be queried (= the popup
        # asks us "what's the current value?" via basic_Query).
        self.basic_SetFlags(0, lx.symbol.fCMDARG_QUERY)

    def cmd_Flags(self):
        # Model-altering + undoable. Linking a camera modifies the scene
        # state and must therefore live in the undo stack.
        return lx.symbol.fCMD_MODEL | lx.symbol.fCMD_UNDO

    def arg_UIValueHints(self, index):
        """Tell Modo: argument 0 is a popup, here's the list."""
        if index == 0:
            return CameraListHints()
        return None

    def basic_Enable(self, msg):
        return True

    def _find_selected_mop(self):
        """Return the cameraPlane MeshOp item to operate on.

        Resolution strategy, in priority order:
          1. A cameraPlane MeshOp in the current item selection.
          2. If the selection has no MeshOp but contains exactly one
             camera, look for the cameraPlane MeshOp that is already
             linked to that camera.
          3. If the scene contains exactly ONE cameraPlane MeshOp,
             use it. This is what makes the dropdown's query work
             reliably even when the MeshOp itself isn't in the active
             item selection -- which happens because MeshOp items
             live in the procedural stack, not in the main item list.

        Returns None if none of these resolve.
        """
        scn_svc = lx.service.Scene()
        mop_type = scn_svc.ItemTypeLookup(SERVER_NAME)

        # 1) selected MeshOp
        sel_items = list(lxu.select.ItemSelection().current())
        for it in sel_items:
            if it.TestType(mop_type):
                return it

        # Walk the scene once and remember the MeshOps so we can use
        # them for the fallback strategies.
        try:
            scene = lxu.select.SceneSelection().current()
        except Exception:
            return None
        try:
            n = scene.ItemCount(mop_type)
            mops = [scene.ItemByIndex(mop_type, i) for i in range(n)]
        except Exception:
            return None

        if not mops:
            return None

        # 2) the MeshOp linked to a selected camera
        try:
            cam_type = scn_svc.ItemTypeLookup("camera")
            sel_cams = [it for it in sel_items if it.TestType(cam_type)]
            if len(sel_cams) == 1:
                cam = sel_cams[0]
                graph = lx.object.ItemGraph(
                    scene.GraphLookup(GRAPH_CAMERA))
                for mop in mops:
                    if graph.RevCount(mop) > 0:
                        linked = lx.object.Item(
                            graph.RevByIndex(mop, 0))
                        if linked.Ident() == cam.Ident():
                            return mop
        except Exception:
            pass

        # 3) single-MeshOp-in-scene fallback
        if len(mops) == 1:
            return mops[0]
        return None

    def basic_Execute(self, msg, flags):
        try:
            mop = self._find_selected_mop()
            if mop is None:
                lx.out("qkLight.bgPlane.pickCamera: select a cameraPlane "
                       "MeshOp item first.")
                return

            # Pull the chosen value out of the argument.
            try:
                chosen = self.dyna_String(0)
            except Exception:
                chosen = ""

            scene = mop.Context()
            graph = lx.object.ItemGraph(scene.GraphLookup(GRAPH_CAMERA))

            # Always drop existing links first -- picking a new entry
            # replaces, picking (none) clears.
            while graph.RevCount(mop) > 0:
                graph.DeleteLink(lx.object.Item(
                    graph.RevByIndex(mop, 0)), mop)

            # Empty / (none) -> just unlink.
            if not chosen or chosen == PICK_NONE_VALUE:
                lx.out("qkLight.bgPlane: unlinked '{}'".format(mop.UniqueName()))
                return

            # Otherwise look up the camera by ident and link it.
            try:
                cam = scene.ItemLookupIdent(chosen)
            except Exception:
                lx.out("qkLight.bgPlane.pickCamera: camera ident '{}' "
                       "not found in the current scene.".format(chosen))
                return

            scn_svc = lx.service.Scene()
            cam_type = scn_svc.ItemTypeLookup("camera")
            if not cam.TestType(cam_type):
                lx.out("qkLight.bgPlane.pickCamera: item '{}' is not a "
                       "camera.".format(chosen))
                return

            graph.AddLink(cam, mop)
            lx.out("qkLight.bgPlane: linked '{}' -> '{}'".format(
                cam.UniqueName(), mop.UniqueName()))
        except Exception:
            lx.out("qkLight.bgPlane.pickCamera failed\n"
                   + traceback.format_exc())

    def basic_Query(self, index, vaQuery):
        """Return the ident of the currently linked camera for arg 0.

        This is what makes the popup show the *current* selection
        instead of always defaulting to the first entry.
        """
        if index != 0:
            return lx.result.NOTFOUND

        try:
            mop = self._find_selected_mop()
            if mop is None:
                return lx.result.OK

            scene = mop.Context()
            graph = lx.object.ItemGraph(scene.GraphLookup(GRAPH_CAMERA))
            if graph.RevCount(mop) == 0:
                # Nothing linked -- report (none).
                va = lx.object.ValueArray(vaQuery)
                va.AddString(PICK_NONE_VALUE)
                return lx.result.OK

            cam = lx.object.Item(graph.RevByIndex(mop, 0))
            va = lx.object.ValueArray(vaQuery)
            va.AddString(cam.Ident())
        except Exception:
            lx.out("qkLight.bgPlane.pickCamera query failed\n"
                   + traceback.format_exc())
        return lx.result.OK


# ---------------------------------------------------------------------------
# Server registration -- FOUR lx.bless calls.
#
# Order matters here. The schematic-graph server should be blessed
# first so that the package's sPKG_GRAPHS tag refers to a graph that
# Modo already knows about.
#
# NOT wrapped in try/except: if Modo can't bless a server we want the
# original exception with line number in the Event Log, not a vague
# fallback message.
# ---------------------------------------------------------------------------

# 1) Schematic server -- declares the cameraPlane.camera graph.
#    Without this, custom item graphs effectively don't exist for Modo's
#    dependency system: GraphLookup may return a stale handle,
#    AddLink/AddChannelName never triggers re-evaluation, and the
#    MeshOp seems to "do nothing" when a camera is linked.
lx.bless(CameraPlaneSchematic, GRAPH_CAMERA, {
    lx.symbol.sSRV_USERNAME: "Camera Plane Source",
})

# 2) Package -- declares the item type. sPKG_GRAPHS tells Modo that
#    items of this type participate in the named graph(s); this lets
#    AddChannelName on a graph-linked item create proper dependencies.
lx.bless(CameraPlanePackage, SERVER_NAME, {
    lx.symbol.sPKG_SUPERTYPE: lx.symbol.sITYPE_MESHOP,
    lx.symbol.sPKG_GRAPHS: GRAPH_CAMERA,
})

# 3) EvalModifier -- ties the package's channels to runtime evaluation.
#    sMOD_GRAPHLIST is the critical tag here: it makes the modifier
#    re-validate (and therefore re-evaluate) whenever links in the
#    named graphs change. Without it, linking a camera via the
#    helper button silently goes nowhere.
lx.bless(CameraPlaneServer, SERVER_NAME, {
    lx.symbol.sMOD_TYPELIST: SERVER_NAME,
    lx.symbol.sMOD_GRAPHLIST: GRAPH_CAMERA,
    lx.symbol.sSRV_LOGSUBSYSTEM: LOG_NAME,
})

# 4) Helper commands.
lx.bless(CameraPlaneLinkCmd, LINK_CMD)
lx.bless(CameraPlaneUnlinkCmd, UNLINK_CMD)
lx.bless(CameraPlanePickCmd, PICK_CMD)
