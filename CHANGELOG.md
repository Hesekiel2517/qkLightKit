# Changelog

All notable changes to qkLightKit, newest first. Patch releases of a series
are grouped under one heading, with each version listed. Most releases add or
change commands or channels, so restart Modo after installing.
There are no entries for versions 0.9 to 0.35.

## 0.55.1

- Fixed: clicking a lamp while Paint or Area was active painted a new light
  instead of moving the lamp. Lamps (button or E) now switches to the Light
  tool first.
- Lamp mode on a spot or HDR light now says that only softbox, strip and octa
  lights have lamps.

## 0.55.0

- Light tool, Reflect method: dragging on the product where there is no light
  draws a gradient (Alt: even). Drag a second line across it to set the width.
  Shift+drag always makes a new light.
- Spots no longer show the helper ellipse and its handles. The real pool edge,
  the core and the centre cross remain.
- Only the selected light shows its construction lines. Paint, Area, Flag and
  Backdrop no longer show spot pools, info lines or the direction ball.

## 0.54.1

- Fixed: new lights could be pushed behind the backdrop or outside the studio
  sphere and stay dark. The "inside the model" test now uses rays in six
  directions instead of bounding boxes.
- The wheel works as it did before 0.52 again: intensity, Shift = size,
  Cmd = softness, Alt = distance, Shift+Alt = stretch, Cmd+Alt = rotation.
- The OSL templates now ship with the kit, so no one-time setup is needed.

## 0.54.0

- Area lights now use an OSL panel shader by default. It covers the outline
  (rectangle, ellipse, octagon), diffuser falloff, hot centre, deflector, ring,
  struts, lamps, flags, honeycomb grid and focus.
- New presets: Softbox, Strip Box, Octabox, Beauty Dish and Flat Panel.
- New command `studio.oslPanel`. Light menu → Modifier holds the presets, the
  grid angles and the baked lamp image.
- A light keeps the baked lamp image if it has a painted path or more than
  6 lamps or 4 flags.
- Known limitation: the Light Studio and the sketch preview do not draw the
  modifier profile yet.

## 0.53.1

- Shadow method: a click makes the product's shadow fall there, and a drag goes
  from the edge that casts the shadow to where it should fall. When a
  placement is refused, the render view shows why.
- Cmd+drag inside a light keeps it on the surface you grabbed.
- Lamp mode ends when you pick a tool or method, press Esc or deselect.

## 0.53.0

- The toolbar has 5 tools instead of 10: Light, Area, Paint, Flag, Backdrop
  (keys 1–5).
- Light combines Select, Place, Illuminate, Spot and Shadow, with the methods
  Reflect (R), Illuminate (I), Pool (P), Edge (K) and Shadow (W). A click on
  the product moves the selected light there, or makes a new one.
- Area: Shift+drag on a flat surface creates a scrim.
- One wheel rule for the render view, the Light Studio and the Plan View.
  Intensity moved to + / − (⅓ stop per press).

## 0.52.0

- While you drag or scroll, the reflection of a light is shown as soft, filled
  light until Octane has rendered.
- The wheel shapes the selected light (size, stretch, rotation, softness) with
  an instant preview. Octane gets the values when the wheel rests, as one undo
  step.
- Intensity moved to + / − in ⅓ stops.
- Fixed: grabbing a light's outline had used an estimate since 0.51.10.

## 0.51.1 – 0.51.14

- **0.51.14**: lamp symbols and handles stay on the light's main reflection,
  not on small secondary reflections.
- **0.51.13**: Area fits the main smooth surface inside the circled region and
  ignores frames and edges. Spots made for an area come almost from the front,
  which gives round pools.
- **0.51.12**
  - Dragging a light's edge moves that edge exactly to the mouse.
  - Area finds the smallest softbox whose reflection covers the whole region.
  - New lights start at sensible wattages (area 3–8 W, spot 6–100 W).
- **0.51.11**: painted areas stay with their light after changes to intensity,
  colour, solo or mute.
- **0.51.10**
  - Area treats the whole circled region as one area.
  - Labels show for the selected light only. Press N to cycle Selected, All
    and Off.
  - Steadier lamp handles. Outline drags start from the grab point.
  - Large areas are analysed faster.
- **0.51.9**: new Area tool (circle where the reflection should be). The area
  stays editable. Size handles are gone: grab a light's outline anywhere.
- **0.51.8**: calm, smoothed outlines in the paused sketch.
- **0.51.7**
  - In lamp mode a click moves the lamp, and Delete removes the lamp, not the
    whole light.
  - Steadier lamp and size handles.
  - Strokes over complex shapes illuminate the area instead of failing.
  - Creating a light is faster in large scenes.
- **0.51.6**: predictable stretching with size handles, handles placed on the
  correct edge, and no drag line. Fixed: clicks in lamp mode did nothing.
- **0.51.5**: painted lights start just under white for the render camera.
  Size handles follow the mouse.
- **0.51.4**
  - Changing an area light's distance keeps its lamp reflections in place.
  - New lights are pushed out of the model's geometry.
  - Steadier handles and outlines.
- **0.51.3**: calm lamp symbols. Place lamps by clicking in lamp mode
  (Shift adds a new one).
- **0.51.2**: smoothed, subtler light outlines with handles you can grab. No
  connector line while dragging.
- **0.51.1**
  - The Paint brush paints freely over the whole product by default (F limits
    it to one surface).
  - Strokes made while geometry loads are queued, not lost.
  - Fixed a stall on the second stroke in large scenes.

## 0.51.0

- New Paint tool: paint light onto the render view. When you let go, the
  stroke becomes a light (a reflection, band, scrim, light pool or top light)
  in one undo step.
- A soft brush gives a soft-edged light. The eraser removes painted light or
  adds a flag. Painting inside a selected light makes it grow.
- Brush controls: wheel = strength, Shift = size, Cmd = softness. X darkens,
  E erases, A/R/I choose Auto, Reflect or Illuminate.
- Scripting: `AI.paint(...)`, with a dry-run mode.

## 0.50.0 – 0.50.3

- **0.50.3 / 0.50.2 / 0.50.1**: fixed the missing render-view toolbar, caused
  by how Modo's PySide6 handles Octane's view widget. Drag previews are about
  4× cheaper.
- **0.50.0**
  - Smoother dragging: previews keep up with the mouse (about 10 → 40 per
    second), and the dragged handle sticks to the cursor.
  - Lower redraw and background cost.
  - Cleaner start-up and shutdown, aimed at crashes when quitting Modo. The
    approach follows the MoonRay for Modo kit (MIT).
  - Optional drag timing log.

## 0.49.0

- Spots can use an OSL beam (`studio.oslSpot`) with the presets Fresnel,
  Profile, PAR and Flood. Beam angle and hardness can be animated.
- Light menu → Beam Character.

## 0.48.0 – 0.48.9

- **0.48.9 / 0.48.8 / 0.48.7**: HDR lights get size, stretch and rotate
  handles in the Light Studio. Their outlines follow the sphere, dragging is
  smooth, and the rotate handle stays on the map.
- **0.48.6**: with a look sequence, the Light Studio shows the lights that are
  lit at the current frame.
- **0.48.5**: OSL shaders for scrim lamps and spot beams (prepared).
- **0.48.4**: new Glide transition. Lights move from one look to the next
  instead of crossfading.
- **0.48.2 / 0.48.3**: a look track at the bottom of the Light Studio for
  scrubbing and editing the sequence. Fixed keying on channels that had no
  animation.
- **0.48.0 / 0.48.1**: look sequences (`studio.lookSeq`): cuts and crossfades
  between looks over time, without baking every frame. The backdrop has one
  image per look.

## 0.47.0 – 0.47.3

- **0.47.0**
  - Fixed: editing an animated light deleted its animation. Kit edits now set
    keys on animated channels.
  - New `studio.keyLight` and `studio.keyLook`.
  - First OSL studio shader (`studio.oslStudio`).
- **0.47.1**: HDR lights drive the OSL studio live, so their keys play in the
  render without baking.
- **0.47.2 / 0.47.3**: the OSL studio imports a bundled template (no manual
  Browse), with a more careful cleanup.

## 0.46.0 – 0.46.3

- **0.46.0**: light sets.
  - Versions (V+) give a look its own copy of every light.
  - Presets save a look as a `.qkls` file. Loading one adjusts it to the
    camera and the product size.
- **0.46.1**: the Light Studio window can be much narrower.
- **0.46.2**: HDR lights can be Round, Rectangle or Octagon
  (`studio.hdrShape`).
- **0.46.3**: fixed HDR light distance when loading a light set.

## 0.45.0 – 0.45.9

- **0.45.0**
  - Render settings that the kit changes for a moment are always restored
    (`studio.restoreRender`).
  - New Octane compatibility check (`studio.octaneCheck`).
- **0.45.1 / 0.45.2**: spot cone and edge follow the driver through Octane
  translator nodes.
- **0.45.3**: Light Linking. A light can light only some objects, or all
  except some (`studio.lightLink`).
- **0.45.4**: the kit reads the scene only when something changed (listeners
  instead of polling).
- **0.45.5**: the part of a gradient's width that a softbox cannot reach is
  marked, and the kit offers to set up a studio.
- **0.45.6**: no controls on the render view while Octane is stopped.
- **0.45.7**: the backdrop plane follows the camera and look of each render
  pass. Render All Motives bakes each pass first.
- **0.45.8 / 0.45.9**: fixed bakes that stayed low resolution after a live
  gesture, and pin updates stalled by a mouse button state that was not
  released.

## 0.44.4.0 – 0.44.4.23

- **0.44.4.23**: dragging a lamp in the render view updates the light live.
- **0.44.4.22**: the Light Studio map is always 2:1. The sketch keeps
  gradients visible on very bright lights.
- **0.44.4.21**: the sketch shows changed lights as their reflection on chrome
  (optional).
- **0.44.4.20**
  - Lamp handles work beside the product.
  - Wheel down means darker everywhere.
  - Sharper sketch edges. Modo base materials are read for the sketch.
  - The Light Studio can zoom out to 0.4×.
- **0.44.4.19**: the sketch no longer needs light passes. Exact light passes
  are optional, and the extra pause button is gone.
- **0.44.4.18**: fixed a green or flat sketch after adding a light while
  paused.
- **0.44.4.17**: tilting a spot lamp is smooth and limited.
- **0.44.4.15 / 0.44.4.16**: a lamp properties panel in the Light Studio, and
  the light stays selected while you edit lamps.
- **0.44.4.12 – 0.44.4.14**: the Light Studio shows lights and lamp
  brightness 1:1. The wheel acts on the lamp under the mouse.
- **0.44.4.8 – 0.44.4.11**
  - Fewer, simpler handles, with a lamp mode (E) that shows one symbol per
    lamp.
  - Directed (tilted) lamps.
  - Hardness presets Soft, Fresnel and Hard for round lamps.
- **0.44.4.7**
  - Profile ramp for gradients and spots.
  - Resizing from one side keeps the gradient and the opposite corner.
  - Octane renders when you let go of a drag.
- **0.44.4.6**
  - Mirror copies the gradient too.
  - A drawn spot matches the drawn size.
  - Rotation handle in the Light Studio (Ctrl snaps to 45°).
  - Gradients can reach onto connected parts.
- **0.44.4.5**: a gradient's pivot stays on the object you drew on. The width
  line is limited to that object.
- **0.44.4.3 / 0.44.4.4**: moving a light in the Plan View keeps its look,
  like Alt+wheel. One undo step per drag.
- **0.44.4.2**: offline acceptance test for the render view. The exact sketch
  works beyond the range of the still image.
- **0.44.4.1**: Plan View. A top view of lights, pivots, targets and cameras.
  Drag to move, Alt+wheel for height (`studio.planMove`).
- **0.44.4.0**
  - Look bar and look column in the Light Mixer.
  - Motives view of the render passes.
  - Render All… renders every pass into one folder.

## 0.44.3 – 0.44.3.16

- **0.44.3.15 / 0.44.3.16**: exact sketch. While Octane is paused, only the
  change in light is added, using Octane's light passes. Checked against
  Octane renders.
- **0.44.3.14**
  - New lights are created near the product (optional).
  - Slide orbits around the pivot.
  - Smooth sketch edges.
- **0.44.3.13**: one-sided size handles no longer move the light's pivot.
- **0.44.3.11 / 0.44.3.12**: sketch preview while Octane is paused, with flags,
  material classes and spot pools. Fixed distance for Target lights. Clicks no
  longer hit flag cards.
- **0.44.3.10**
  - Fixed size handles in the Light Studio.
  - Even reflections (Alt+drag).
  - Warning for flags outside a spot's light.
- **0.44.3.9**
  - Calmer render view: lights appear as small symbols until selected.
  - A quieter Flag tool.
  - Softness per flag.
- **0.44.3.7 / 0.44.3.8**
  - Polygon flags: click around the area that should be in shadow.
  - New flags are placed so that their shadow is visible.
  - Fixed a Modo crash when removing a flag card that does not exist.
- **0.44.3.4 – 0.44.3.6**
  - The info line under a light can be dragged.
  - One undo step per drag.
  - Target and Free lights show in the render view.
  - A spot's pool stays on its surface, also behind objects.
- **0.44.3.2 / 0.44.3.3**: two-line gradient, where the second line sets the
  width. Gradients that are too wide become HDR lights.
- **0.44.3.1**
  - Lights follow the mouse live, and Esc restores them.
  - Double-click a handle to reset it.
  - Free lights work in the Dome View.
- **0.44.3**
  - One gesture table for the render view and the Light Studio (same wheel
    everywhere).
  - Hint line, and a "?" legend.
  - Delete removes the selected light with all its parts.

## 0.44.0 – 0.44.2.2

- **0.44.2.2**: the render-view toolbar stays at the top left of the visible
  area.
- **0.44.2.1**: fixed the environment HDR not reaching Octane. Rotation works.
- **0.44.2**
  - Compact selection and one-sided size handles.
  - New lamp shape Linear, used for gradients.
  - The environment HDR is shown in the Light Studio.
  - Area lights follow live while you drag them.
- **0.44.1 – 0.44.1.3**: new Place tool in the render view.
  - Methods Reflect, Illuminate, Edge and Shadow.
  - Alt+click aims the light at a point. Shift+drag slides it.
  - Gradient drag, a method button and Mirror Copy.
  - Fixed a crash caused by test renders started from the render view.
- **0.44.0**: Place, Mirror, Aim here, Slide and energy-preserving resize as
  commands and AI functions.

## 0.43.0 – 0.43.10.1

- **0.43.9 – 0.43.10.1**: AI and scripting layer, part 3.
  - Image commands without an open viewport.
  - Adopting existing Modo lights.
  - `mix_solve` for target brightness per region.
  - Flag cards follow their light's looks.
  - Lights that are off, muted or outside the look leave the render.
- **0.43.7 / 0.43.8**: AI and scripting layer (`studio_ai`): describe the
  scene, create and edit lights, switch motives, make test renders and measure
  brightness per part.
- **0.43.6 / 0.43.6.1**: Looks. A look is a selection of lights that can be
  stored per render pass. HDR lights are baked once per look.
- **0.43.5**
  - Placement modes Orbit, Target and Free.
  - Aim offset and honeycomb grid.
  - New lights orbit the product's centre.
  - Pinned lights follow camera switches.
- **0.43.3 / 0.43.4**: one builder for creating, duplicating, converting and
  deleting lights. Remove Studio leaves nothing behind.
- **0.43.0 – 0.43.2**: new light model (`qkModel`). All lamps are equal, and
  the Light Studio reads through the model.

## 0.42.0 – 0.42.2

- **0.42.1 / 0.42.2**: English user interface. S toggles Solo and M toggles
  Mute. Remove Studio cleans up Octane nodes.
- **0.42.0**: cleanup. Unused tools, the marker system, the old OSL path and
  3D-viewport placement were removed (about 5,600 lines less).
  "Remove Studio" was added to the menu.

## 0.41.0 – 0.41.5

- **0.41.5**
  - The light map shows the sphere from inside, as the camera sees it.
  - Light shapes match their type.
  - Eight size handles.
- **0.41.1 – 0.41.4**
  - Layer toggles in the light map (Background, HDR sphere, Lights).
  - Lamp and gradient editing in the light map.
  - "Black" and "Opaque" display toggles.
- **0.41.0**: fixed scrims failing on small models. Background spots and all
  lamps of the selected light can be edited in the light map.

## 0.40.0 – 0.40.8

- **0.40.8**: intensity is shown as a value and in EV everywhere.
- **0.40.7**: drag inside a scrim to draw a gradient. Lamps get a direction
  handle.
- **0.40.6**: fixed flat surfaces being rejected as curved, and the toolbar
  placement.
- **0.40.4 / 0.40.5**
  - Flag cards between light and product, which follow their light.
  - New `studio.removeStudio`.
- **0.40.2 / 0.40.3**: Backdrop mode with light spots on the visible
  background. Backdrop visibility can be set like an Octane emitter.
- **0.40.0 / 0.40.1**: new toolbar layout, the same wheel everywhere
  (intensity, Alt = distance), flags per scrim, geometry status.

## 0.39.0 – 0.39.6

- **0.39.1 – 0.39.6**
  - Tools are one-shot (Shift keeps the tool).
  - Hover previews.
  - Scrim mode with editable rectangles and up to 6 lamps per scrim, each
    with its own gain.
  - Previews no longer snap back after release.
- **0.39.0** (2026-11-02): Scrim tool. Pick a flat surface and click or drag
  to create a scrim whose reflection fills the rectangle.

## 0.36.0 – 0.38.1

- **0.38.1** (2026-11-02): the overlay follows the Octane image at once while
  panning or zooming.
- **0.38.0** (2026-11-02): a reference surface per light gives continuous
  reflection outlines on flat surfaces. Gradients on flat surfaces always
  work.
- **0.37.1** (2026-11-02): smooth outlines, because bump mapping is ignored
  while geometry is read.
- **0.37.0** (2026-11-02)
  - The camera handles film fit and film offset like Octane.
  - Clicks are queued while geometry loads.
  - No modal dialogs while painting.
- **0.36.1 – 0.36.5** (2026-10-29): fixed freezes, dialog hangs and refresh
  loops when reading geometry at high Octane resolutions. The kit sets a
  suitable resolution itself.
- **0.36.0** (2026-10-29): large models (over 150,000 polygons) take their
  geometry from Octane's info passes instead of being read by the kit.
  Includes a pure-numpy EXR reader.

## 0.8.0 (2026-10-28)

- The light map updates live during gestures, with one undo step per gesture.
- Distance and rotation in the light map. An info line for the light under the
  cursor.
- Removed the handles from the "Place Light" viewport tool, because they were
  unreliable in Modo.

## 0.7.0 – 0.7.1 (2026-10-28)

- Octane renders on macOS. New light map: the whole studio as a lat-long map.
- Studio backdrop gradient with presets. White balance relative to 5600 K.
- Real spot lights using Octane's spotlight distribution.
- Fixed the baked HDR gamma, the spot cone and handle dragging.

## 0.6.0 (2026-10-08)

- Handles on the selected area light in the "Place Light" tool, for distance,
  width, height and size (test version).

## 0.5.0 – 0.5.2 (2026-10-07 – 2026-10-08)

- Area lights next to the sphere lights. Light types: Sphere, Softbox, Strip,
  Octa and Spot.
- The channel modifier `qkLight.areaDriver` drives position, size, intensity,
  Kelvin and solo/mute, also with keyframes.
- A "Place Light" tool replaces the hotkey. Fixed lights not being created.

## 0.4.0 – 0.4.1 (2026-10-07)

- Foundation release, the successor of StudioLightKit 0.3.
  - Core math library `qkCore`.
  - `qkLight` channel package.
  - Placement modes and pins.
  - Light groups (Key, Fill, Rim, Accent).
- Light Mixer with solo, mute, level in EV, Kelvin and groups.
- Acceptance test in Modo 17.1 (macOS). Fixed mixer controls having no effect
  under Modo's PySide6.
