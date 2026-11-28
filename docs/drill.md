# Animated ways out, and the fire drill (simulation)

Two pieces of the panel that show the way to safety. Both are pictures and words only: nothing here sends a
movement command, opens a socket, or touches a Stop path.

## 1. The ways to the nearest AED, Stop the bleed kit and exit

The panel asks `/api/places/nearest` for the nearest AED, Stop the bleed kit and exit, by path, from the
selected person tag or else from Cerber (docs/places.md). `scene/fx/paths.js` draws these answers.

- All three paths show at once, each in its sign's colour (`--place-route-aed`, `-bleed`, `-exit`).
- The path whose line the operator clicked in "Nearest …" is strong: a pale lane, a fine core, and chevrons
  that flow toward the place at walking pace. A soft ring pulses at the place's sign. The others are thin.
- A new path draws itself from the start to the place in about 600 ms. When the start moves (Cerber walks,
  another person tag is selected), the path slides to its new shape in about 450 ms. It does not blink.
- A label rides each path's middle: "AED · 23 m · about 20 s". Where two labels would sit on the same spot,
  the later one moves along its path.
- A path over floor that comes from the plan, not from the scan (`"guessed": true` in the answer; a missing
  field is false) is dashed, and its label says "not scanned".
- The walk time uses **1.2 m/s, ASSUMED**: a normal walking pace, not measured in this building. The chevrons
  flow at the same pace.
- `prefers-reduced-motion`: no drawing, no sliding, no flow, no pulse. The paths stand still, with their labels.

### What it costs

The scene draws on demand (`scene/index.js`). Each module in `scene/fx/` says, after each picture, when it
wants the next one: at once while a path draws or slides, every 24 ms while chevrons flow (about 30 pictures a
second, with the wait for the screen's next frame), and never at rest. The flow rests after 60 s of the same
path; a click on its line wakes it. A hidden tab draws nothing. The ring pulses in CSS (transform and
opacity), so it costs the scene no picture.

Measured in headless Chrome (Metal GPU, Apple M5 Pro) on a copy of a real floor of 1785 x 1519 cells,
the clean model look, 1440 x 900:

| Case | Pictures a second | Work in `scene/fx/` a picture | Long tasks |
|---|---|---|---|
| No path selected | 0 (the scene rests) | – | none |
| Exit path selected: draw, then flow | 31 | 0.1 ms (max 0.1) | none |
| Cerber walking, the paths sliding, flow | 60 (the robot's own glide) | 0.2 ms (max 0.7) | none |
| Space pressed during that | – | – | the stop leaves 0 to 0.2 ms after the key |

Loading the page shows the same long tasks as `main` (about 77 ms and 52 ms: three.js and the model). In
software GL (SwiftShader) the first picture with the paths takes about 30 ms more: the shader is compiled.
`drawMs` in `scene.probe.stats()` is the time to hand a picture to the GPU, not the GPU's own time.

### The hooks in other files

- `scene/places.js`: `createPlaceSigns({ …, drawRoutes })`. With `drawRoutes: false` it no longer draws the
  dashed route; `scene/fx/paths.js` does.
- `scene/index.js`: a list `fx` of modules that move on their own, their `update()` before each picture,
  and a timer for the flow's own pace.
