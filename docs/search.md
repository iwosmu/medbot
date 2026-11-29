# Search a room for a person

The ask: the robot scans a room with its camera and the LiDAR map, finds a
person, and as soon as it has found one it goes back to a place with a link
and reports.

What exists, on `main` (merged from `iwosmu/search-mission`, e25ecf8):

| Part | Where | State |
|---|---|---|
| Person detector | `src/medbot/detect/` | Built. Runs offline on the laptop: YOLOX-s, or our trained `yolo26x_spotter` when its file is there. Numbers below. |
| Where the person is | `src/medbot/search/locate.py` | Built. The camera's numbers are **ASSUMED**. |
| The sweep (viewpoints) | `src/medbot/search/sweep.py` | Built. |
| Where to report from | `src/medbot/search/ret.py` | Built. The threshold is **ASSUMED**. |
| The mission with the simulated Cerber | `src/medbot/twin/search.py`, panel | The simulator tests exercise both searches, collision clearance, partial coverage and link-loss pauses. |
| Exploring the unknown (issue #30) | `src/medbot/twin/explore.py` with `nav/explore.py` | The second start of the same simulated mission. |
| The mission with the real robot | `src/medbot/search/real.py` | Wired behind `--allow-search`. **Off by default. No real mission was run.** Seen on the bench only. |
| The mission on the Jetson | | Not built. What must move there is below. |

## 1. How the pieces fit

```
 map (--map) ──► sweep.plan ──► viewpoints, nearest first
                                   │
              ┌────────────────────┴─────────────────────┐
              ▼ simulation                                ▼ real robot (--allow-search)
     twin.goto + a turn on the spot              legs of at most 2 m, each a RealWalk
     at each viewpoint (twin/sim.py)             plan + start (nav/walk.py, every rule)
              │                                           │
     made-up boxes for the "Person               the camera's newest picture through
     (simulation)" tags in view and              detect/person.py, 4 a second
     in line of sight                                     │
              └───────────────┬───────────────────────────┘
                              ▼
               locate.place: pose + box bearing + range ──► Sighting (x, y, radius)
                              ▼
               locate.Finds: one person in many pictures = one find; 3 sightings confirm it
                              ▼
          simulation: turn to the person for the depth reading, then ret.report_point:
          the nearest place with signal ≥ −70 dBm, or the start when the signal is good everywhere
          real robot: report at once while the link is fresh; else walk back to the last pose
          with a fresh link; then back to the start
                              ▼
          incident "Injured person" with "radius" and a note (incidents/store.py), on the map
```

The existing pieces it uses:

- **nav/planner** (`GridPlanner`): the cells the robot may stand on
  (`allowed()`) are the sweep's candidates, and it plans each leg.
- **nav/walk.py `RealWalk`**: every real leg is a RealWalk plan and walk.
  The search adds no way to move the robot. It does not change a rule.
- **twin `sim.py` and `signal.py`**: the simulated Cerber walks the sweep
  with `goto`, turns with a new `spin()`, and the signal model decides
  where the find can be reported.
- **incidents and tags**: a new tag type, **Person (simulation)**, is a
  made-up person for the simulated search to find. The find becomes an
  **Injured person** incident with a new field `radius` (metres). The
  panel draws the radius as a ring.

## 2. What runs where

**On the laptop today**: everything. medbot, the panel, the twin, the
sweep, the detector (OpenCV's DNN on the CPU), the placing, and the real
search's mission loop. The camera picture, the phone's pose and the
commands all come over the robot's wifi.

**That is the weak point.** On the laptop, a lost link also stops the
commands: the dead-man stops the robot where it stands. The laptop cannot
walk the robot back to the link. So "go back to where there is a link"
works today only in the simulation, and on the real robot only while the
link holds.

**What must run on the Jetson** (Orin Nano Super, CUDA, ROS 2; docs/PLAN.md)
so that the mission survives a lost link:

1. **The mission loop**: `search/real.py` with `sweep.py`, `locate.py`
   and `ret.py`. They are plain Python and numpy. The loop already takes
   its link check as a function (`link=`): on the Jetson that is "the
   operator's laptop answered in the last second", not the camera.
2. **The walk with its rules**: `nav/walk.py`, `nav/follower.py`,
   `nav/planner.py` and the map. The follower's stops (stale pose, depth
   reading missing, something ahead) must run next to the motors.
3. **The detector**: the same ONNX file. On the Orin it can run on CUDA
   (OpenCV built with CUDA, or onnxruntime-gpu). Not tried. The trained
   `yolo26x_spotter` needs the GPU there: section 4.
4. **The camera**: read on the robot, at `rtsp://192.168.5.1:8554/medbot`
   with the camera's password (the Jetson side; `/test` is for the motion
   computer itself, onboard/README.md, "The camera's password"), not over wifi.
5. **The position**: the leg odometry from the ROS 2 topics
   (`onboard/jetson_odom_reader.py`), and the phone's pose sent to the
   Jetson instead of the laptop. Today the walk follows the phone and
   checks it against the odometry.
6. **The find is held** on the robot until the link is back, then sent to
   medbot's `POST /api/incidents`-like route. Not built.

### PR #23: the watchdog's walk back

PR #23 (branch `feat/11-link-loss-walk-back`, open, **read, not merged**)
adds `--walk-back` to the watchdog on the robot. After 0.5 s with no
command it stops; after 2 s more it walks back along a record of its last
10 s of movement until the link is back, then the page asks the person
what to do. It was tested in simulation and against the stand-in, not on
Cerber.

How it fits with the search:

- PR #23 is a **reflex** for teleop: no map, no plan, it retraces the last
  10 s. The search's return is **planned** on the map to a known place.
- Both need code on the robot. The watchdog is the right place for the
  last-resort stop and the retrace. The search's mission loop needs the
  planner, the map and the detector: that is the Jetson's job (above).
- While a search walks on the Jetson, the watchdog's walk-back must not
  fight it. One owner of the motors at a time, as `Driver` does on the
  laptop today.
- Both branches change `src/medbot/drive.py` and `src/medbot/app.py`
  (this one adds `Driver.stops` and the search's routes). Merging both
  needs a merge by hand.

## 3. The simulated mission (the panel)

Run it:

```bash
uv run scripts/sim-live.py                                          # space-v1, its hidden people, the stand-in robot; then /panel
uv run medbot --direct-insecure --host 127.0.0.1 --no-video --map maps/your-map.yaml   # or any map; then http://127.0.0.1:8000/panel
```

1. Optional: click **Person (simulation)** under Tags, then the map, one or more. A map
   with a space beside it (docs/mapping.md, section 8) has its own hidden
   test people too; the layer **Hidden people** shows them.
2. Optional: put an **Access point** tag away from the robot, so that some of the
   floor has a weak simulated signal.
3. Press **Search this room** or **Explore the building** on the Search
   card. Stop, Space and a click on the floor end it. Starting one ends the
   other.

**One mission, two starts.** They differ only in where the robot goes to
look from. Search this room visits viewpoints on the map it has (below).
Explore the building starts with an empty observation map. In the default
mode, the simulator uses the floor model to route to camera viewpoints
until it has searched the floor it can reach from its start. “Most new
floor a second” prioritizes larger unchecked patches. “Nearest first”
prioritizes the next nearby patch. With a 5, 10 or 20 minute limit, it
starts at the edge of the area its LiDAR has observed. Its
simulated LiDAR (360°, 4 m) maps where it can walk; only the simulated
camera's look (its field of view, 4 m) makes floor "searched", so it also
goes to look at floor it has mapped but not looked at. The card's legend
says the colours of that map. The progress bar measures camera coverage.
The card and downloadable report give the reachable area, how much the
camera searched, and how much remains when a time limit, a find, or a stop
cuts the search short. Disconnected rooms are outside that coverage figure.

**One list of people.** The search sees the space's hidden people
(`<map>.space.json`, "people") and the Person (simulation) tags in force,
with the same camera model.

**The walk back** (the Link-loss walk-back card, `twin/recovery.py`). With
"Walk back in legs" off, a search walks on where the simulated link is
gone and comes back (below): in this model the mission runs on the robot.
With it on, the robot's watchdog wins, as on Cerber: when the link goes the
twin's walk stops, the watchdog walks it back and waits for the person,
and the search pauses ("Paused: the watchdog has Cerber"; log
`search.paused`). When the watchdog drives again and the link is up:

- the watchdog had not moved the robot (the link came back within its
  pause, or the robot stood): the search goes on where it was;
- the watchdog walked it back and the person answered "Stay here": the
  search does not walk into the dead place again. It goes back to report
  what it holds, as after its last viewpoint (log `search.resumed` with
  `walked_back`, then `search.returning`).

Stop ends it at any time. A search does not start while the watchdog holds
the robot or the link is down. Its turns on the spot go through the
watchdog too, as the walk does.

What it does:

- **The sweep.** Viewpoints chosen greedily: from candidates 0.75 m apart
  on the floor the robot may stand on, take the one that sees the most
  floor not seen yet, until 95 % of the floor is in view (or a viewpoint
  adds less than 2 %). "Sees" is a ray cast on the map: 360 rays, out to
  4 m (ASSUMED reach of the detector for a person lying on the floor),
  stopped by cells in the way. They are visited nearest first. **Why not a
  lawn-mower sweep:** it ignores walls and furniture, so it walks lanes
  that see nothing new and misses what is behind a cabinet. Viewpoints walk
  less for the same cover. On the phone scan `phone-scan-144612`, 3
  viewpoints see 95 % of the floor.
- **Looking.** At each viewpoint the twin turns once on the spot. It takes
  5 pictures a second. A Person (simulation) tag is seen only when it is
  in the camera's field of view (ASSUMED 90°), within 4 m, and in line of
  sight on the map; then in 70 % of the pictures (ASSUMED). A seen person
  becomes a made-up detector box with noise, placed by the same
  `locate.place` the real robot uses.
- **The find.** Three sightings confirm a person. The twin then stops and
  turns to it for 1 s more of pictures: near the picture's middle the
  phone's depth reading gives the range. Without it, the foot point alone
  gave a 3.5 m radius at 4 m; with it, 0.56 m.
- **Report and return.** The find is held on the robot until its own
  simulated signal is −70 dBm or better (ASSUMED threshold). It walks to
  the nearest such place, along the floor (`ret.report_point`), or back
  to its start when the signal is good everywhere (or nowhere). The
  simulated link stop of a plain walk is off during a search: in this
  model the mission runs on the robot. With the walk back on, see above.
- **The incident.** An Injured person with `radius`, `"source": "sim"`
  and a note that starts "SIMULATION, not a real person", names the start,
  and says how sure it is. The list and the pin call it "(simulated)".
- **The log.** `search.started` (with `area`: room or building),
  `search.found` (where, the radius, how the range was found),
  `search.returning`, `search.reported` (how long the find was held),
  `search.returned` (how long, how far), `search.stopped`,
  `search.paused`, `search.resumed`. Each says `"source": "sim"`. The old
  exploration's own lines (`explore.*`) and routes are gone: it is a start
  of this search now, and its finds are incidents like the sweep's.

Seen in the browser on 2026-11-28 (Chromium, 1440 × 900): medbot on
127.0.0.1 with its own port and data folder, the map `phone-scan-144612`,
the access point tag at (12, 1), so the west corner is weak, a person at
(−6.5, −1.2). The search found the person at (−6.2, −1.1), 0.29 m from the
tag, within 0.56 m, 66 s after the start, at −76 dBm. It held the find for
5 s, walked 0.4 m to a place with −66 dBm, reported, and was done at 71 s.
Space stopped a second search at once. Pictures:
`/Users/iwosmura/medbot-screenshots/search/` (not in git).

## 4. The person detector

**YOLOX-s** (Megvii), the ONNX file of its release 0.1.1rc0, run by OpenCV's
DNN module (already a dependency). No torch, no network in the loop.

- Licences: YOLOX's code and weights are **Apache-2.0**. OpenCV is
  Apache-2.0. The test pictures are from Wikimedia Commons: public domain,
  CC0, CC BY 2.0, CC BY-SA 2.0 and 4.0, each with its author and source in
  `tests/fixtures/people/labels.json`.
- Get the model: `scripts/get-person-model.sh` (to `.tools/models/`, not
  in git; the SHA-256 is checked).
- A second look at the picture turned 90° finds people lying across it;
  the two looks are merged.
- Why not `assess/`'s RT-DETRv2: it needs torch. This runs on the laptop's
  CPU and can move to the Jetson as one ONNX file.

Numbers (`uv run python -m medbot.detect.evaluate`), 33 pictures, this
laptop's CPU, a hit is IoU ≥ 0.3:

| Model | Lying (16) | Sitting (10) | No person (7): false boxes | ms a frame | Frames a second |
|---|---|---|---|---|---|
| yolox_s, turned look (default without the trained one) | 14 | 9 | 0 | 78.5 | 12.7 |
| yolox_s, no turned look | 13 | | | | 25 |
| yolox_tiny, turned look | 9 | | | | 26.5 |
| yolox_nano, turned look | 10 | | | | 43 |
| **yolo26x_spotter**, one look (default when it is there) | 16 | 10 | 0 | 78.5 (CoreML, M4 MacBook) | 12.7 |
| yolo26x_spotter, turned look | 16 | 10 | 0 | 151 | 6.6 |

Missed by YOLOX-s: a person face down far away on grass, a person far away
on a pavement, a huddled person seen from behind (a coat on a trolley was
boxed instead). On the robot camera's frame `dogcam-now.jpg`: one box at
0.85 on the legs of two people standing close; the dark heap at the right
is not boxed. Only 6 of the 33 pictures are taken from as low as the
robot's camera.

### The trained detector: `yolo26x_spotter` (issue #5, 2026-11-29)

A YOLO26x (Ultralytics) trained further by us on survivors in a coal mine
(PST900, PST-RGB), fallen people seen by a patrol robot (E-FPDS) and 4,000
everyday pictures (COCO), with the pictures spoiled as a rescue does (dark,
noise, blur, a video link's squeeze). How it was trained and chosen among
about twenty runs is on the branch `feat/5-find-person` (its README;
`scripts/train-spotter.py`, `scripts/judge-spotter.py`).

- **When it is used.** `PersonDetector()` with no name, which is what the
  search, the lead and the walk's people watch make, takes it when
  `.tools/models/yolo26x_spotter.onnx` is there **and** onnxruntime has a
  fast way to run it (CoreML on a Mac, CUDA). Otherwise YOLOX-s, as before.
  A name given (`PersonDetector("yolox_s")`) is always kept.
- **Get it.** `scripts/get-person-model.sh yolo26x_spotter`: 213 MB from
  this repository's release `spotter-yolo26x-2026-11-29`, with `gh` signed
  in, SHA-256 checked. onnxruntime (MIT) comes with `uv sync` (the
  dependency group `detect`).
- **Why onnxruntime and not OpenCV's DNN.** OpenCV 5.1 loads the file and
  gives the same boxes, but on the laptop's CPU one look takes 1.8 s (the
  model is 7 times the work of YOLOX-s). onnxruntime on the CPU: 1.1 s. On
  CoreML: 80 ms, on an M4 MacBook. The search looks 4 times a second and
  the watch twice, so on a machine with no fast way the trained detector is
  not the default.
- **Loading.** The first load on a Mac takes 13 s: CoreML builds its own
  form of the model and keeps it in `.tools/models/coreml-cache/` (430 MB);
  after that a load is 0.6 s. The model is loaded once for all of medbot,
  and with `--allow-walk` medbot starts the load when it starts, so that
  the first walk's people watch does not wait for it while the robot walks.
  Until it is loaded the pages say "the person detector is loading".
- **Licence.** Its weights come from Ultralytics YOLO26: **AGPL-3.0**, not
  Apache-2.0 like YOLOX. medbot runs the ONNX file only, with no Ultralytics
  code. Before medbot is given to anyone outside, this has to be decided;
  until then YOLOX-s is one deleted file away.
- **No turned look.** It finds every lying person of the test pictures in
  one look; the turned look adds none and doubles the time.

On a clip from **Cerber's own camera** (2026-11-28: a person lying on the
floor of a lit corridor, the robot walking up to them; 300 frames, 10 a
second, a screen recording of the page; a hit is IoU ≥ 0.3 with the person
tracked through the clip), through this module:

| Model | Far (95 frames, the person under 0.5 % of the picture) | All 300 frames |
|---|---|---|
| yolox_s, turned look | 0 | 158 (53 %) |
| yolo26x_spotter | 93 (98 %) | 298 (99 %) |

On pictures no training run saw (average precision, 1.0 is perfect; with
Ultralytics on the same weights, `scripts/judge-spotter.py --part report`
on `feat/5-find-person`; YOLOX-s was not measured there):

| Set | YOLO26m as it comes | yolo26x_spotter |
|---|---|---|
| PST900 `test/`: a coal mine, recordings not trained on | 0.30 | 0.88 |
| PST-RGB: other robots' recordings | 0.45 | 0.80 |
| E-FPDS `test/`: fallen people | 0.97 | 0.99 |
| COCO val2017: everyday pictures | 0.88 | 0.86 |

Not known: anything in the dark on Cerber's camera, the time on Cerber's
Jetson (published for YOLO26x at 640 with TensorRT FP16 on the Orin Nano
Super: 33 ms; nothing is installed there), and how the search behaves with
it on the real robot: only the tests and the pictures above were run.
**The detector was not tried in a search on the robot.**

## 5. Where the person is

From the robot's pose on the map, the box's bearing in the picture, and a
range:

- **Bearing**: a pinhole camera; focal = (width / 2) / tan(hfov / 2).
- **Range**: the phone's depth reading straight ahead ("front"), when the
  box's middle is within 10° of the picture's middle. Else the box's foot
  point: range = camera height / tan(pitch + atan((row − h/2) / focal)).
  A box that reaches the picture's bottom gives half that range, ± half.
- **Error radius** = √(range error² + (range × bearing error)² + pose
  error² + 0.5²). The range error comes from the foot row ± the pixel
  error and the pitch ± its error. 0.5 m is half a body: the box's foot is
  the near edge of a lying person. The radius is not a probability: it is
  where the person is if each assumption is off by no more than its
  uncertainty.
- **One person, many pictures**: a sighting within 1 m (or within both
  radii) of a find is the same person. The place is the mean weighted by
  1 / radius². The radius is the smallest single sighting's, not less: the
  sightings share the same camera and pose, so their errors do not average
  away. Three sightings confirm a find.

ASSUMED until measured on Cerber (`locate.Camera`):

| Value | Used | Uncertainty used |
|---|---|---|
| Horizontal field of view | 90° | ±10° |
| Camera height, standing | 0.45 m (the user's measure) | |
| Camera pitch | 0° (level) | ±3° |
| Camera ahead of the body's centre | 0.30 m | |
| Box edge vs the person's edge | | 6 px in a 900 px picture |
| The depth reading is the person | when the box is near the middle | 0.15 m |
| Detector reach for a lying person | 4 m | |
| Report threshold | −70 dBm | |

## 6. The real robot: wired, off, not run

```bash
uv run medbot --direct-insecure … --allow-walk --allow-search [--search-leg-m 2] [--search-camera SOURCE] [--search-approach-m 1.5]
```

- `--allow-search` needs `--allow-walk`; medbot refuses to start
  without it.
- `POST /api/search/plan`: the viewpoints from where the robot stands.
  Nothing moves. This is the confirm: the start must name this plan's id,
  within 60 s, with the robot within 0.3 m of where the plan starts.
- `{"t": "search", "id": …}` on `/ws/walk` starts it. That page owns
  every leg, as it owns a walk: it must stay connected and keep pinging.
- Each leg is at most 2 m and is a RealWalk plan and start: the phone's
  pose, the depth reading, the margin that grows with the walk, 0.3 m/s,
  the check against the odometry, the map and the place. A leg the margin
  refuses is tried at 1 m and 0.5 m; a viewpoint none of them reaches is
  left out and logged.
- While a leg walks, the detector reads the camera (`--camera`, or
  `--search-camera`) 4 times a second. The stream is opened only while a
  search runs.
- A find stops the leg. While the link is fresh (the phone's pose and the
  camera's picture both under 1 s old) it is reported at once; else the
  robot walks back to the last pose with a fresh link and reports there.
  Then it walks back to where the search started.
- **The approach** (`--search-approach-m M`, 0.8 to 5, off by default). After a find that
  is reported, the robot does not walk back. It walks toward the person until its front is
  M metres from the person, and stays there (state `approaching`, then `done`; log
  `search.approaching`, `search.approached`). How it keeps the distance:
  - The distance is the camera's own: the foot of the person's box in the newest picture,
    which is the near edge of a lying body. The phone's depth reading is not used here: it
    is taken at the phone's height and can pass over a person on the floor, so the find's
    place on the map can be too far.
  - While it walks, every picture is read again (4 a second). A person within M metres of
    the camera, or cut by the picture's bottom, stops the leg.
  - The legs are walks with every rule of a walk. A person in the way doubles the guard's
    stop distance. A leg the guard ends, or a target with no way to it, ends the approach
    where the robot stands; the search still ends as done.
  - A find that was not reported at once (no fresh link) is walked back and reported, with
    no approach.
  - Limits: the camera's height (0.45 m), pitch and field of view are ASSUMED, so M is right
    within about 0.3 m at 1.5 m. Under 0.8 m the camera cannot see the foot of the body, so
    M cannot be less. The robot does not turn to keep the person in the picture.
- Stop in the panel, Space, `POST /api/search/stop`, `POST /api/walk/stop`,
  the drive page's stop and the dead-man end it. A leg that ends for any
  reason but its arrival ends the search. A stop between two legs ends it
  too (`Driver.stops`).
- The panel has no button for the real search yet: the routes and the
  socket message are there, the menu shows the simulated search only.
- The real robot does not turn on the spot to look round: RealWalk has no
  turn-only plan, and the search adds no way to move the robot. The camera
  sees what is ahead along the legs.

**Bench proof** (`uv run python -m medbot.nav.bench_walk --case search
search-empty --picture nav-local/search-pictures/dogcam-now.jpg`): medbot
itself, the stand-in robot (`scripts/fake-robot.py`), the phone placed on
the map, the odometry, a recorded camera picture, all on 127.0.0.1.

| Case | Picture | What happened |
|---|---|---|
| search | `dogcam-now.jpg`, a frame of the robot's camera (not in git) | 3 pictures, 143 ms each; found at 1.2 s; the leg stopped; reported; back 0.23 m from the start. The place is (8.5, 0.0), off the room: the stand-in's depth reading (6 m free ahead) was taken as the person's range. |
| search | `lying-08.jpg` (Commons) | 3 pictures, 94 ms each; found at 1.1 s by the foot point, radius 0.71 m; reported; back 0.19 m from the start. |
| search-empty | `none-05.jpg` (no person) | 1 viewpoint covers 99 % of the stand-in's room; 2 legs (out 2.0 m, back 1.86 m), 19 pictures, done in 22 s, 0.11 m from the start. Top speed 0.30 m/s, nothing sideways, 0.30 rad/s turning; nothing moved after the end. |

A still picture cannot say where a person is: in the bench the find's
place is not a real place. The bench proves the wiring: legs through the
walk's routes, the detector on the pictures, the stop at the find, the
report, the way back.

**No real mission was run. Nothing here moved Cerber.**

## 7. Not checked

- The detector in a search on the robot, and in the dark. On the robot's
  camera it was tried on recorded clips only (section 4): one lying person,
  one sitting, two standing, all in good light.
- Every ASSUMED value above. The real field of view and pitch would change
  every radius.
- The phone's depth reading as the person's range: it is the nearest thing
  ahead, which may be something else.
- The signal model and the −70 dBm threshold against the robot's real wifi.
- A whole real mission, the Jetson part, and PR #23 together with it.
- Many people at once: the simulated search stops at the first confirmed
  find, from either start.
- Explore the building's way back to report is planned on the twin's whole
  map, not only on what the exploration has seen: the twin's planner knows
  the closed space. Its stop on a frontier is a full turn, 12.6 s at the
  twin's turning speed.
- A sweep across several rooms joined by narrow doors: the twin uses the
  robot's own connected area; a viewpoint outside it is never chosen.
