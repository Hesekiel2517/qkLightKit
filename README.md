# qkLightKit

Photographic studio lighting for Modo and Octane: place lights by their
effect on the product. Paint a highlight, drag out a scrim on a flat surface,
aim a spot, cast a flag shadow; the kit builds the matching lights and keeps
them editable in the render view, the Light Studio window and the Mixer.

## Requirements

- Modo 17.1 with Octane for Modo
- macOS arm64 (tested); Windows untested

## Installation

1. Download `qkLightKit_0.55.1.lpk` from the [latest release](https://github.com/Hesekiel2517/qkLightKit/releases/latest).
2. Drag the `.lpk` into the Modo viewport and confirm.
3. Restart Modo.

Remove an old *StudioLightKit* first; it uses the same `studio.*` commands.
After the restart the Event Log shows `[Studio] Package 'qkLight' registered`
and `[Studio] Driver 'qkLight.areaDriver' registered`.

## Quick start

1. Open your product scene with a render camera, open the Octane viewport and
   start rendering.
2. In the **Studio Light** popover (end of the modes toolbar) click
   **Set Up Studio** (adding an HDR light without a studio asks to create one). Choose the **Light Type** for new lights there
   (HDR Light, Softbox, Strip, Octa, Spot).
3. Click **✎ Paint in Render** (popover or Octane viewport toolbar). A toolbar
   appears at the top left of the render view – always in the same place, whatever
   the image size, zoom or scroll position; keys 1–5 pick the tools:

   | Key | Tool | What it does |
   |---|---|---|
   | 1 | ✦ Light | one tool to select, shape and place lights (0.53.0). Click a light to select it (Shift: add). **Click on the product**: the selected light goes there; with none selected (or Shift+click) a new light is made there. The method decides how – R Reflect (shows there in the reflection), I Illuminate (straight above), P Pool (a spotlight's pool; drag = centre → edge), K Edge (from behind), W Shadow (with a light selected: the product's shadow falls where you click; drag from the edge that casts it to where it should fall); pick it with the keys or the button next to ✦. **Drag on the product where no light is (Reflect): a gradient, bright where you start (Alt: even); then drag a line across it for the width** (0.55.0; Shift+drag: a new light, Esc: done). Click beside the product or Esc = deselect. Drag inside a light = move it (**Cmd+drag: it stays on the surface you grabbed**, no jumps onto other parts); drag its outline anywhere = that edge goes to the mouse, the opposite edge stays (Alt: both sides). **Wheel = intensity, Shift = size, Cmd = softness, Alt = distance, Shift+Alt = stretch, Cmd+Alt = rotation** (0.54.1; + / − also intensity); while you drag or turn the wheel the reflection shows as light, Octane renders when you let go. Alt+click = aim the selected light here. E = lamps on the selected light (Esc, another tool or a method ends it) |
   | 2 | ⬠ Area | circle the area where the reflection should be – click point by point (or draw the edge freehand back to the start); double-click, Enter or a click on the first point finishes it, and the kit fits the smallest light whose reflection covers that area (Alt: the selected light takes it). **Shift+drag on a flat surface** = a rectangle: a Scrim whose reflection fills it (the old Scrim tool). The area stays with the light: drag one of its points (or click on its line for a new point) and the light is fitted again on release. Wheel = strength (⅓ stop), Cmd+wheel = soft edge, A/R/I = Auto, Reflect, Illuminate, Backspace = last point off, Esc = cancel |
   | 3 | ✎ Paint | paint light onto the product: when you let go, the kit turns the stroke into a light – a dab into a highlight, a stroke into a band in the reflection, a stroke on a flat surface into a scrim, on matte surfaces a light pool or light from above (Auto picks by material; A/R/I = Auto, Reflect, Illuminate). A soft brush gives a light with a soft edge. Wheel = strength (⅓ stop), Shift+wheel = brush size, Cmd+wheel = softness. Painting inside the selected light makes it grow (Alt: always the selected light, Shift: always a new one). **E = eraser**: takes painted light away – the light shrinks, or goes when nothing is left; on a light that was not painted it holds light back with a flag. X = darker (a flag). The brush paints over the whole product; F = only the surface under the start, O = only the object. One stroke = one undo step |
   | 4 | ▮ Flag | with a light selected: drag a rectangle where its shadow should fall, or click point by point around it (double-click, Enter or the first point: done) – a black card between light and product. Drag “soft 15 %” under a flag (or scroll over the flag) for its softness. With a spot, a dashed line shows the edge of its light pool |
   | 5 | ◫ Backdrop | add lamps on the backdrop inside the camera frame |

   **Esc** cancels a drag, otherwise returns to Light (in Light: deselects). **S** solos the
   selected lights; press S again (same lights or nothing selected) to restore
   the previous Solo/Mute state. **M** toggles Mute. **Delete** removes the
   lamp, flag or flag card under the mouse, otherwise the selected light. The
   line under the toolbar shows what the mouse is over and the gestures there;
   **?** (button or key) shows all gestures. The **info line** under the
   selected light's name (type · EV · size · softness · distance · placement ·
   S · M) is a set of controls: drag a value left or right, or scroll over
   it; click the placement to switch Orbit → Target → Free, S for solo, M for
   mute. A plain click on a value goes to the tool, as if the line were not
   there (in Select it only shows the hint). Right-click a light for
   intensity, size, gel, type, Octane settings, lock/hide and delete.
   **Sketch:** pause Octane (its own pause button) and the image stands
   still; what you change on the lights is estimated over it – only the
   change since you paused. A new light, a moved, dimmed, recoloured or muted
   one is shown as its reflection on a chrome surface – the shape you see
   drawn, at the light's brightness (⊘ → Sketch As On Chrome, on by default).
   A light so bright that its reflection would be white is shown just below
   white, so its gradient stays visible; the badge says how many EV darker
   (⊘ → Sketch: Keep Gradients Visible, on by default).
   Turned off, it is estimated from the materials: light on matte surfaces
   from the material colour (albedo / π × the light's radiance × the mean of
   its card), reflections on glossy, metal and glass surfaces, glass also lets
   the light behind it through. Shown with the camera's imager (exposure,
   response curve, gamma). Flags of the light block it, a spot shows the edge
   of its pool dotted. No shadows of other objects, no light bouncing between
   surfaces. Resume Octane to render. ⊘ → Sketch When Octane Is Paused turns
   this off; ⊘ → Pause Octane While Dragging does the same for the time of a
   drag (render view and Light Studio). **Exact Sketch With Light Passes**
   (⊘, optional, off by default): while the render view is on, Octane renders
   a light pass per kit light (kit lights get their own light ID where they
   share one; your own lights keep theirs; everything goes back when the option
   is turned off). Pausing then reads the passes once (1–2 s): intensity,
   colour and mute of lights that were rendered are exact with shadows and
   bounce light; new lights are estimated as above.
4. **Open Light Studio** (popover, or *Light Studio* in the Octane toolbar):
   - **Dome View**: all lights on a map of the studio. Drag = direction,
     Alt+drag = distance, Shift+drag = copy, Shift+Alt+drag = rotation; the
     wheel works as in the render view (see Gestures). Area lights follow live
     while you drag. Click on empty space
     deselects; right-click a light for the same menu as in the render view.
     Size handles move one edge (Alt: both sides). **Edit Lamps** (key E)
     shows the lamps of the selected light, one symbol each: a circle for a
     round lamp (drag inside = move, the edge = size), a line with an arrow
     for a gradient (drag the line = move, the arrow tip = direction and
     reach); double-click adds a lamp, **L** or **Linear** switches round ↔
     gradient, the ramp sets softness and end brightness. Layer buttons: Environment (the environment HDR), Backdrop,
     HDR Lights, Area Lights.
   - **Plan View** (button *Plan View* in the header, 0.44.4): the set from
     above – product footprints, the render cameras with their angle of
     view, every light as a bar of its width with a dashed line to its
     pivot or target (+). Drag a light to move it over the floor (its
     height stays; Orbit and Target lights keep aiming at their pivot,
     Free lights keep their direction, HDR lights turn around the studio);
     drag a + to move the point a light aims at (the light stays);
     Alt+wheel = height. Like Alt+wheel on the distance, a move keeps the
     reflection and the brightness on the product: the light grows or
     shrinks with its distance (Free lights too, seen from their old
     reference point, 0.44.4.4). The selected light shows its distance
     and height.
     Wheel on empty space zooms, drag pans, double-click or F fits.
   - **Inspector**: settings of the selected light (type, intensity, Kelvin,
     affects, gel, beam, target, Octane sampling), the studio (studio gradient,
     level, backdrop plane) and the environment HDR.
   - **Mixer**: one row per light with Solo, Mute, **L** (in the active
     look), level (absolute, `+1 EV`, `x2`, `off`), Kelvin, group
     (Key/Fill/Rim/Accent) and Pin. Above it the **look bar**: pick the
     active look, **+** new (empty), **⧉** duplicate (same lights), **V+**
     new version (a copy with its own lights – change one version without
     touching the other), **✎** rename, **✕** delete. **Sets** saves the
     active look as a light set (a preset file) or loads one as a new look
     with its own lights; loaded sets turn with the render camera and scale
     with the product. Library: `~/Documents/qkLight/Light Sets` (change it
     in the Sets menu, e.g. to a team drive). Not in a set: flag cards, light
     linking. Commands: `studio.lookVersion`, `studio.lightsetSave`,
     `studio.lightsetLoad`, `studio.lightsetFolder`. **Motives** shows the render passes of the pass group with
     their camera and look: click a pass to activate it, pick a look in its
     row to store it in that pass (the other passes keep theirs), **Base** =
     no pass, **Render All…** renders every pass with Octane into one folder
     (`qkLight_Renders/<group>_<date>/<pass>.png` next to the scene, or in
     `~/Downloads/qkLight/renders/` for an unsaved scene).

## Gestures

The same in the render view and in the Light Studio (from one table in the
kit, `qkCore.gestures`). The wheel acts on the selected light, or on the part
of it under the mouse; select a light first. On a light (0.54.1, as before
0.52): wheel = intensity, Shift = size, Cmd = softness, Alt = distance (wheel
up = closer), Shift+Alt = stretch, Cmd+Alt = rotation – in the render view and
in the Light Studio alike; + / − still change the intensity.

| Gesture | On | Does |
|---|---|---|
| Wheel | light | intensity (1/3 EV per notch, wheel down = darker) |
| Shift+wheel | light | size |
| Cmd/Ctrl+wheel | light | softness |
| Alt+wheel | light | distance (wheel up = closer) |
| Shift+Alt+wheel | light | stretch (wider ↔ taller) |
| Cmd+Alt+wheel | light | rotation (5° per notch) |
| Wheel | lamp | intensity (1/3 EV per notch, wheel down = darker) |
| Shift+wheel | lamp | size |
| Cmd/Ctrl+wheel | lamp | softness |
| Alt+wheel | lamp | distance (wheel up = closer) |
| Wheel | flag | density |
| Shift+wheel | flag | size |
| Cmd/Ctrl+wheel | flag | softness |
| Wheel | backdrop lamp | intensity (1/3 EV per notch, wheel down = darker) |
| Shift+wheel | backdrop lamp | size |
| Cmd/Ctrl+wheel | backdrop lamp | softness |
| Cmd/Ctrl+wheel | whole backdrop | intensity (1/3 EV per notch, wheel down = darker) |
| Wheel | flag card | softness |
| Wheel | studio | intensity (1/3 EV per notch, wheel down = darker) |
| Click a light | everywhere | select it – the wheel and the handles act on the selected light only |
| Drag inside the light | everywhere | move the light |
| Drag the outline (size handles before 0.51.9) | everywhere | move that edge, the opposite edge stays (the light turns around its pivot, which stays on the product; Free lights slide) |
| Alt+drag the outline | everywhere | both sides at once |
| N | everywhere | labels: selected light · all lights · off |
| E / Lamps | everywhere | lamp mode: place lamps on the selected light – the reflection becomes the scrim; E again = done |
| Drag a lamp (lamp mode) | everywhere | circle = round lamp: inside = move, edge = size; line + arrow = gradient: line = move, arrow tip = direction and reach |
| Active round lamp (lamp mode) | everywhere | dashed ring = softness, diamond = tilt and direction, cross = move; Alt+drag in the circle tilts it too |
| Click in the reflection (lamp mode) | everywhere | the active lamp jumps there; no lamp active or Shift+click: a new lamp there (click a lamp first to make it the active one) |
| L (lamp mode) | everywhere | round ↔ gradient (Delete removes the lamp under the mouse) |
| Ramp (lamp mode) | everywhere | softness and end brightness of the active lamp; ● ▶ ◀ ◆ = round, gradient left/right, both sides |
| Right-click | everywhere | menu of what is under the mouse |
| S / M | everywhere | solo (S again = back) / mute the selected lights |
| Delete | everywhere | remove what is under the mouse, otherwise the selected light |
| Esc | everywhere | cancel the drag; otherwise close the legend / put the tool down |
| Drag a value in the info line | info line (render view) | change it: EV, size, softness, distance (left/right, same steps as the wheel) |
| Wheel over a value | info line (render view) | change that value |
| Click Orbit / Target / Free | info line (render view) | next placement mode |
| Click S / M | info line (render view) | solo (again = back) / mute |
| Click a value or the light's kind | info line (render view) | goes to the tool, as if the line were not there (not in Select) |
| Wheel on the selected light | render view | intensity · Shift: size · Cmd: softness · Alt: distance (wheel up = closer) · Shift+Alt: stretch · Cmd+Alt: rotation – shape shows in the reflection at once, Octane renders when the wheel rests (0.54.1) |
| + / − | render view | intensity of the selected lights, ⅓ stop per press (0.52.0) |
| Dragging in the render view | render view | the kit shows the new reflection as light; Octane renders it when you let go |
| Pause Octane | render view | sketch: what you change on the lights is estimated over the still image (light and reflections from the materials, no shadows); resume Octane = render |
| Drag a light | Plan View | move it over the floor, the height stays (Orbit/Target keep aiming at their pivot, Free keeps its direction, HDR lights turn around the studio) |
| Drag a + (pivot or target) | Plan View | move the point the light aims at; the light stays |
| Closer or farther | Plan View | the reflection and brightness on the product stay, the light grows or shrinks (like Alt+wheel) |
| Alt+wheel on a light, wheel on a + | Plan View | height (Shift: fine) |
| Wheel / Shift / Cmd on a light | Plan View | size / stretch / softness, as everywhere (0.53.0) |
| Wheel on empty space | Plan View | zoom; drag on empty space = pan; double-click or F = fit |
| Esc while dragging | Plan View | back to where the drag began |

## Notes

- **HDR lights** are baked with the studio gradient into a lat-long HDR that
  the studio (a large emissive sphere around the scene) shows; the file is
  written to `SLK_bake/` next to the scene file.
  *Refresh Studio* re-bakes. **Area lights** (Softbox, Strip, Octa, Spot) are
  real Modo area lights that light the scene and cast shadows.
- **Area lights are OSL (0.54):** Softbox, Strip and Octa lights get an OSL
  texture in Octane's *Distribution* input (`osl/qkPanel.osl`): the shape and
  diffusor of the modifier, the lamps and flags on the light and the honeycomb
  grid – no baked lamp image, animatable. Right-click → *Modifier*: Softbox,
  Strip Box, Octabox, Beauty Dish, Flat Panel, *Grid 80°/60°/40°/20°*, or
  *Lamp Image (no OSL)* for the previous way. The modifier profiles are first
  estimates and will be matched to photos later. The colour stays on the light.
  The templates (`osl/qkPanel_template.lxo`, `osl/qkSpot_template.lxo`) ship
  with the kit since 0.54.1. Only after changing a shader: `studio.oslPanel
  mode:node` (or `studio.oslSpot mode:node`), *Browse…* on the node's form,
  pick the `.osl`, save the scene as the template. `studio.oslPanel mode:info`
  lists every light.
- **Scrims need flat surfaces**; curved surfaces are rejected.
- For large models the kit reads the geometry from the Octane render: Octane
  briefly renders position and normal passes, then your settings are restored.
- **Render settings come back:** wherever the kit switches render settings for
  a moment (geometry passes, the optional light passes of the sketch, the AI
  test render) it first notes the old values in a file. If something is left
  over – after a crash, a scene switch in the middle, or with the render view
  closed – it is put back when you come to that scene (checked on every scene
  switch and when the render view starts). `studio.restoreRender` puts back
  everything of the current scene at once.
- **Octane check:** when the render view starts, the kit checks once that the
  Octane commands, node types and channels it uses are there and names the
  affected features if not (e.g. after an Octane update). `studio.octaneCheck`
  runs it again (result in the Event Log).
- **Light Linking:** right-click an area light → *Light Linking* to let it
  light only some objects or all but some (*Only on / Not on* the object under
  the cursor or the selected objects). The kit uses Octane's light-pass IDs and
  mesh masks for this and leaves IDs of your own lights alone. Objects added
  later are lit by every light until *Refresh Links*. HDR lights can't be
  linked one by one. Command: `studio.lightLink`.
- **Drag timing:** the render view writes one line per drag to the Event Log
  (*Drag timing …*: mouse events, previews per second, time to compute and to
  draw). Turn it off in the display menu (⊘) → *Log Drag Timing*.
- *Remove Studio* deletes everything the kit created (lights, flags, backdrop
  plane, studio); the environment stays. Undoable.

Known limits: Windows untested; Paint in Render needs a rendering Octane
viewport; restart Modo after every install or update.


## License

MIT © 2026 Leonard Billeke. See [LICENSE](LICENSE).
