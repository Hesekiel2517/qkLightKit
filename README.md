# qkLightKit

Photographic studio lighting for Modo and Octane. Instead of positioning lamps
by numbers, you place lights by their **effect on the product**: paint a
highlight, outline where a reflection should sit, aim a spot, cast a flag
shadow. The kit builds the matching lights and keeps them editable in the
render view, in the Light Studio window and in the Mixer.

![A studio set lit with a softbox, a strip light, an octabox and a spot, all placed with qkLightKit](docs/images/studio_render.png)

## Features

- **Paint in Render** – work directly in the Octane render view: click on the
  product to place a light, draw the area a reflection should cover, or paint
  light onto the surface and let the kit turn the stroke into a light.
- **Real studio light types** – HDR lights baked into the studio dome, and
  Modo area lights (Softbox, Strip, Octa, Beauty Dish, Flat Panel, Grid, Spot)
  with OSL modifiers, lamps and honeycomb grids. Animatable.
- **Flags and scrims** – black cards to shape shadows, scrims on flat
  surfaces.
- **Light Studio window** – Dome View (all lights on a map of the studio),
  Plan View (the set from above), an Inspector and a Mixer.
- **Looks and light sets** – several lighting looks per scene, versions,
  presets you can share, and one look per render pass with *Render All*.
- **Sketch mode** – pause Octane and see your light changes estimated over
  the still image instantly.
- **Light linking** – light only some objects, or all but some.

![The Light Studio window with Dome View and Mixer](docs/images/light_studio.png)

## Requirements

- Modo 17.1 with Octane for Modo
- macOS arm64 (tested); Windows untested

## Installation

1. Download `qkLightKit_0.55.1.lpk` from the
   [latest release](https://github.com/Hesekiel2517/qkLightKit/releases/latest).
2. Drag the `.lpk` into the Modo viewport and confirm.
3. Restart Modo (the light package registers only at startup).

Remove an old *StudioLightKit* first; it uses the same `studio.*` commands.

## Quick start

1. Open your product scene with a render camera, open the Octane viewport and
   start rendering.
2. In the **Studio Light** popover (end of the modes toolbar) click
   **Set Up Studio** and pick a **Light Type**.
3. Click **✎ Paint in Render**. A small toolbar appears in the render view:

   | Key | Tool | Use it to |
   |---|---|---|
   | 1 | ✦ Light | select, move and place lights; click the product to put a light there |
   | 2 | ⬠ Area | outline where a reflection should be; the kit fits the light |
   | 3 | ✎ Paint | paint light onto the product; the stroke becomes a light |
   | 4 | ▮ Flag | drag where a shadow should fall; a black card appears |
   | 5 | ◫ Backdrop | add lamps on the backdrop |

4. Shape the selected light with the mouse wheel: **wheel** = intensity,
   **Shift** = size, **Cmd** = softness, **Alt** = distance. **S** solos,
   **M** mutes, **?** shows every gesture.
5. Open **Light Studio** for an overview of all lights, the Mixer and looks.

Every tool, gesture and option is described in
[docs/REFERENCE.md](docs/REFERENCE.md).

## Good to know

- Paint in Render needs a rendering Octane viewport.
- HDR lights are baked into `SLK_bake/` next to the scene file;
  *Refresh Studio* re-bakes them.
- Scrims need flat surfaces.
- Wherever the kit briefly changes render settings, it notes the old values
  and puts them back, even after a crash (`studio.restoreRender`).
- *Remove Studio* deletes everything the kit created; the environment stays.
- Restart Modo after every install or update.

## License

MIT © 2026 Leonard Billeke. See [LICENSE](LICENSE).
