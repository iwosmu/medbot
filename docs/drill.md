# Animated ways out, and the fire drill (simulation)

Two pieces of the panel that show the way to safety. Both are pictures and words only: nothing here sends a
movement command, opens a socket, or touches a Stop path.

## 1. The ways to the nearest AED, Stop the bleed kit and exit

The panel asks `/api/places/nearest` for the nearest AED, Stop the bleed kit and exit, by path, from the
selected person tag or else from Cerber (docs/places.md). `scene/fx/paths.js` draws these answers.

- Each path has its sign's colour (`--place-route-aed`, `-bleed`, `-exit`). One route on the map
  (docs/panel/CONTRACTS.md, section 12): while Cerber walks a plan, leads or searches, none draws. Idle, only
  the one the operator clicked in "Nearest …" draws; asked from a selected person tag, all three draw.
- The path whose line the operator clicked is strong: a pale lane, a fine core, and chevrons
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

## 2. Fire drill (simulation)

A card in the menu, "Fire drill (simulation)", plays a made-up fire on the floor the panel shows. It is a
picture of how smoke, detectors, sprinkler heads and the alarm behave, for training and talk. It is **not**
the building's fire plan, and it is not a fire model to plan a building with. Every place it shows says so:

- the card has the SIMULATION mark and the note "made-up layout: this is not the building's fire plan";
- a banner over the scene has the same mark and note while the drill is on (on a phone: the mark and the time);
- every line of the drill's log has `simulated: true` and the SIM mark.

### How to use it

1. Open "Fire drill (simulation)" in the menu and press Start.
2. Click the floor where the fire starts. Esc or Cancel stops the choice. A click outside the floor says
   "no floor there: click inside the building".
3. The worker runs the whole ten minutes first (about 1 s on a real floor), then the drill plays at 4×.
4. Use play and pause, 1× to 8×, and the time line. The ticks on the time line are the events:
   "detector 1 · 0:41", "alarm · 0:51", "head 3 opens · 2:10". A click on a tick goes to it.
5. Reset ends the drill. The last log stays in the card.

### What the scene shows

- Smoke: three soft sheets under the ceiling, thicker where the smoke is thick, warm where it is hot.
- The fire: a warm pool of light on the floor and on the model's walls, and a label "Fire · 29 kW"
  ("Fire · out" when it has gone out).
- Smoke detectors and sprinkler heads, as small dots over the smoke. A detector that trips sends one ring.
  An open head drops a cone of water, and the floor under it gets a wet sheen.
- When the alarm sounds: a strobe at each `fire_alarm` place (once a second), and the exit signs breathe red.
- The nearest `fire_extinguisher` place to the fire gets a label "Nearest extinguisher · 3 m from the fire".
- Floor under thick smoke is hatched: it is closed for people.
- The exit path (part 1) is planned again round the closed floor. When the usual way goes through smoke,
  the label says "the usual way is in smoke". An exit with no clear way gets a mark "way in smoke". When no
  exit has a clear way, the label says "Exit · no clear way".

`prefers-reduced-motion`: no rings, no strobe flash, no breath. Steady marks show the same states.

### The model (`drill/model.js`)

A cellular model on a coarse grid of 0.4 m made from the map. A coarse cell is floor when any of its map
cells is in the twin's walkable mask (`/api/twin/walkable`), or, without the mask, when none is in the way
and half are seen free. Walls block; doors and gaps of 0.8 m or more pass.

- The fire grows as a t² fire of medium growth (Q = α t²). It stops at Q_MAX.
- Smoke and heat go into the hot layer under the ceiling, at the cells near the fire. They spread from cell
  to cell through openings only (a conservative exchange between free neighbours), fill closed rooms, and
  leak out slowly.
- The gas temperature near the fire comes from Alpert's ceiling jet, with the distance measured round walls.
  Farther away it comes from the layer's heat, less the losses to walls and ceiling.
- Detectors stand on a 7.5 m square grid, heads on a 3.5 m square grid (made-up layouts, by a rule). A
  detector trips when the smoke at it passes its threshold. The alarm sounds ALARM_DELAY_S after the first one.
- A head opens when the gas at it passes 68 °C. Heads open one by one, nearest first. An open head cools
  the gas round it. When an open head covers the fire, the fire stops growing and decays.
- The same seed gives the same run. The seed spreads the bulbs and the detectors a little.

Every number is a named constant at the top of `drill/model.js`. These are ASSUMED (not measured here, not
from a fire plan):

| Constant | Value | What it is |
|---|---|---|
| CELL_M | 0.4 m | the drill's grid |
| CEILING_M | 2.6 m | the ceiling's height |
| LAYER_M | 1.0 m | the depth of the hot layer |
| T_AMBIENT_C | 20 °C | the air before the fire |
| ALPHA_KW_S2 | 0.01172 kW/s² | t² fire, medium growth (1055 kW at 300 s) |
| Q_MAX_KW | 2500 kW | the largest fire |
| DECAY_TAU_S | 90 s | decay under an open head |
| CONVECTIVE | 0.7 | share of the heat in the hot gas |
| SMOKE_PER_KJ | 0.0095 | smoke made for each kJ |
| D_SMOKE_M2_S | 0.35 m²/s | how fast smoke and heat mix along the layer |
| SMOKE_LEAK_S | 0.0015 /s | smoke that leaks out |
| HEAT_LOSS_S | 0.015 /s | heat lost to walls and ceiling |
| SPRAY_COOL_S | 0.2 /s | more heat lost under an open head |
| HEAD_SPACING_M | 3.5 m | head grid (made-up layout) |
| DETECTOR_SPACING_M | 7.5 m | detector grid (made-up layout) |
| BULB_SPREAD_C | 1.5 °C | bulbs differ by this much |
| SPRAY_R_M | 2.5 m | one head covers this far |
| DETECTOR_OD | 0.1 /m | a detector trips at this smoke |
| DETECTOR_SPREAD | 10 % | detectors differ by this much |
| CLOSED_OD | 0.25 /m | smoke this thick closes the floor for people |
| ALARM_DELAY_S | 10 s | the alarm after the first detector |
| LEAVE_M (`drill/plan.js`) | 3 m | a person may walk this far through smoke to leave it |

BULB_C (68 °C) is the usual glass bulb. DURATION_S (600 s) and KEY_S (10 s) are choices of the panel.

### The worker and the planner

`drill/worker.js` runs the model in a module Web Worker. On Start it runs all ten minutes and keeps the whole
state every 10 s (keyframes), so the time line can jump. For each picture the page asks for a moment; the
worker loads the keyframe before it, steps to the moment, and sends back the smoke and heat as bytes over the
drill's box. Where module workers do not run, the same code runs in the page.

`drill/plan.js` plans the way out on the same grid: Dijkstra, 8 neighbours, no cutting of corners. It plans
from the selected person tag, or else from Cerber, to every `exit` place. Floor under thick smoke is closed,
except the first LEAVE_M from the start. The worker plans again when the closed floor or the start changes.
`drill/index.js` writes the answer into `state.drillRoute`; `scene/fx/paths.js` draws it in place of the
usual exit path.

### The log

The page has no way to write the mission log (the panel sends no writes for this, and the drill must send
nothing). So the drill keeps its log in the card, under "Drill log": `drill.started`, `drill.event`
(detector, alarm, head, controlled, smoky, no_way) and `drill.ended`, each with `simulated: true`.

### What it costs

Measured as in part 1 (copy of a real floor, grid 224 × 190, 270 heads, 69 detectors):

| Case | Result |
|---|---|
| Start: the worker's run of ten minutes | about 0.9 s, off the page's thread |
| Playing at 8×, with the exit flow | 32.5 pictures a second; `scene/fx/` 0.2 ms a picture at most |
| Long tasks while playing | none |
| Space pressed while playing | the stop leaves within 0.1 ms of the key |
| Paused | 0 pictures a second (CSS strobes only) |

### The hooks in other files

- `scene/index.js`: `createDrillFx` in the `fx` list.
- `scene/model.js`: `setFire(x, y, z, k)`, a warm light on the model's walls near the fire.
- `main.js`: a floor click goes to the drill first while it waits for the fire's place (`drillTakesClick`).
- `menu/index.js`: the drill's card, after the places.
- `state.js`: a comment that names `state.drill`, `state.drillFrame` and `state.drillRoute`.

### What it does not do

- It does not read a real fire plan: detector and head layouts are made up by a rule.
- It has no doors that close, no stairs, no floors above, and no wind or ventilation.
- It does not move anything, send anything, or write the mission log.
