# The operator panel: contracts

The panel is a second page of medbot, at `/panel`: a menu on the left, the
space in 3D on the right. The operator sees the LiDAR map, drops incident
tags on it, and walks a **simulated** Cerber through it by clicking. It
shows battery use and signal strength and keeps a mission log. A call card
(issue #6, `static/panel/voice/`) shows Cerber's camera, carries the voice
link to the person and writes the interview down as text (section 6, "The
call card").

Tracking: issue [#1](https://github.com/iwosmu/medbot/issues/1). This file
is what the packages are built against. It is frozen while they are in
work: to change it, ask the coordinator.

**It started as a simulation.** `src/medbot/twin/` must not import
`medbot.drive`, and from `medbot.lite3` nothing at all. The panel page
never opens `/ws/drive`: one tab drives at a time, and the panel would lock
the teleop page out. Four real things came later, each behind its own
rule: the real robot's place with `--robot-odom` (nothing goes to the
robot), a real walk to a clicked point only with `--allow-walk` (section 6,
`api.js`), the call card, which carries sound and the camera picture
and never moves the robot, and driving by hand from the panel
(`record-drive.js`): the drive bar of the Focus view
(`/panel?view=interview`), and the same keys on the plain panel with
nothing shown (W forward, S back, A and D turn, Q and E sideways, `-` and
`=` slower and faster, Space stops, P is Stand / Sit: the toggle of the Focus bar's button). That one file may open `/ws/drive`:
while the Focus view is up, or at a drive key or the bar's button. Loading
the page never does, so a panel nobody drives from still leaves the teleop
page alone. Once taken the socket is kept, as the teleop page keeps it:
with both open, the one that took it first drives and the other says so.
On the plain panel the arrow keys do not drive (they scroll and move in
lists), and no key drives while the operator types in a field.
`tests/test_panel_safety.py` holds all four.

## 1. Packages and who owns which files

| # | Package | Owns (only these) |
|---|---|---|
| T0 | Skeleton | everything below, as stubs, before the others start |
| T1 | Point cloud for the panel | `scripts/scan-to-map.py`, `tests/room.py`, `tests/test_cloud_export.py`, `docs/mapping.md` |
| T2 | Twin | `src/medbot/twin/**`, `tests/test_twin_*.py` |
| T3 | Incidents, mission log, wifi probe | `src/medbot/incidents/**`, `tests/test_incidents*.py`, `tests/test_wifi.py` |
| T4 | Menu and design system | `src/medbot/static/panel/{index.html,tokens.css,panel.css,ops.css,theme.js}`, `src/medbot/static/panel/menu/**` |
| T5 | 3D scene | `src/medbot/static/panel/scene/**` |
| T6 | Cerber model | `src/medbot/static/panel/robot/**` |
| T7 | Integration | `src/medbot/panel/**`, `src/medbot/static/panel/{main.js,state.js,api.js}`, and the frozen files below |
| #6 | Call card (added after the packages) | `src/medbot/static/panel/voice/**`, `src/medbot/voice/**`, `tests/test_voice*.py` |

Frozen for T1–T6: `src/medbot/app.py`, `src/medbot/__main__.py`,
`src/medbot/panel/**`, `pyproject.toml`, `uv.lock`, `README.md`,
`docs/PLAN.md`, `src/medbot/static/{index.html,app.js,map.js,style.css}`,
`src/medbot/static/panel/{main.js,state.js,api.js}`,
`src/medbot/static/vendor/**`, this file. No new dependency without asking.

**Your own test server.** Port 8000 is the user's. Start yours with
`--host 127.0.0.1 --no-video --port <yours>` and your own `--data-dir`:
T1 8101, T2 8102, T3 8103, T4 8104, T5 8105, T6 8106, T7 8107, T8 8108.

Repo rules (`docs/PLAN.md` §4–5): Conventional Commits; `uv run pytest`
green before you report; **no AI attribution in commits**; say what you
saw yourself and what you only assume.

## 2. The map

The map is the one medbot already loads: `uv run medbot --direct-insecure --map maps/room.yaml`,
a ROS `map_server` YAML and PNG made by `scripts/scan-to-map.py`
(`docs/mapping.md`). Any other source that writes these two files works.

- **Frame:** metres, right-handed, x to the right of the picture, y up the
  picture, z up from the floor, the floor at z = 0. Yaw in radians,
  counter-clockwise from +x.
- **In three.js** (y up): map `(x, y, z)` is three `(x, z, −y)`.
- **Cells** (`GET /api/map/cells`, already there): one byte for each cell,
  the top row first: `0` not seen, `1` floor seen, `2` in the way.
  Column `c`, row `r`: `x = origin_x + (c + 0.5)·res`, `y = origin_y + (height − r − 0.5)·res` for the cell's centre.
- **Walkable** means a cell with `1`. `0` and `2` both block the twin.

### The point cloud (optional, beside the YAML)

`scripts/scan-to-map.py --cloud` writes two more files next to `room.yaml`,
in the map's frame (same matrix as the map):

`room.cloud.json`

```json
{"schema": "medbot.cloud/1", "points": "room.points.bin", "count": 1140000,
 "min": [-8.2, -12.4, -0.2], "max": [16.9, 10.6, 3.3], "voxel": 0.03,
 "ceiling_z": 2.2,
 "ranges": {"coarse": 90000, "medium": 380000, "below_ceiling": 760000},
 "source": "Untitled_Scan_13_19_42.ply"}
```

`room.points.bin`, little-endian, no header:

1. `count` × 3 `uint16`: x, y, z, where `value = min + q / 65535 · (max − min)` for each axis;
2. `count` × 3 `uint8`: red, green, blue.

Order of the points, so the viewer draws a prefix and never sorts:
`[0, coarse)` one point for each 0.12 m voxel · `[coarse, medium)` the rest
of one for each 0.06 m voxel · `[medium, below_ceiling)` the remaining
points under `ceiling_z` · `[below_ceiling, count)` the points at or above
`ceiling_z`. Budget: `count` ≤ 2,000,000.

Served by T0, guarded like the other map routes:

- `GET /api/map/cloud` → `{"cloud": <the JSON above, "points" replaced by "/api/map/points">}` or `{"cloud": null}`.
- `GET /api/map/points` → the bytes. 404 when there is no cloud.

With no cloud the scene draws the cells with `2` as low blocks.

## 3. Server wiring (T0, T7)

`src/medbot/panel/__init__.py`:

```python
@dataclass
class PanelContext:
    guard: Callable[[Request], None]            # raises 403; call it first in every route
    trusted: Callable[[Any], bool]              # for WebSockets: trusted(ws.headers)
    floor_map: dict | None                      # app.load_map()'s result, None without --map
    map_file: Path | None
    data_dir: Path                              # --data-dir, default ~/medbot-data/missions
    startup: list[Callable[[], Awaitable[None]]]   # run in create_app's lifespan
    shutdown: list[Callable[[], Awaitable[None]]]
    emit: Callable[[str, dict], None]           # append to the mission log; a no-op until incidents sets it
    access_point: Callable[[], tuple[float, float] | None]   # where the Access point tag is; None until incidents sets it
    blocked: Callable[[], list[tuple[float, float]]]          # the Blocked path tags in force; set by incidents
    sim_people: Callable[[], list[tuple[float, float]]]       # the Person (simulation) tags in force; set by incidents
    report_find: Callable[[dict], dict | None]                # a search's find {x, y, radius, note, source} as an Injured person; set by incidents

def mount_panel(app: FastAPI, ctx: PanelContext) -> None:
    incidents.mount(app, ctx)   # sets ctx.emit and ctx.access_point
    twin.mount(app, ctx)
    # plus: GET /panel, /api/map/cloud, /api/map/points
```

Each of `medbot.twin` and `medbot.incidents` exports `mount(app, ctx)`.
Every route that changes anything calls `ctx.guard(request)`; the socket
closes with code 4403 when `ctx.trusted(ws.headers)` is false. There is a
test for that on every changing route.

## 4. The twin (T2)

Pure modules with the clock passed in, so tests need no sleep: the grid
with clearance, the planner, the follower, the simulated body, the battery
model, the signal model. One ticker at 20 Hz in the server.

**Numbers** (one place, `twin/params.py`): robot radius 0.40 m (a Lite3 is
about 0.61 × 0.37 m: confirm and say where you read it); comfort clearance
0.55 m; 0.3 m/s and 0.5 rad/s at most (the follower's limits in
`docs/PLAN.md` §3a); snap distance 0.75 m.

**Rules**

- A cell is allowed when its distance to the nearest not-walkable cell is
  ≥ the radius. Plan on the comfort clearance first, then on the radius.
- A* on 8 neighbours, no diagonal step between two blocked cells. Smoothing
  only by straight shortcuts, each checked cell by cell on the same mask.
- The follower turns in place at each corner and walks straight, so the
  pose is always on a checked segment. Each tick also refuses a pose whose
  cell is not allowed and reports `blocked`.
- A goal in a blocked or unseen place is moved to the nearest allowed cell
  in the robot's connected area within the snap distance (`snapped: true`),
  else rejected. A rejected goal leaves a walk under way alone.
- A new goal while walking plans from the current pose and replaces the path.
- `stop`: speed zero in the same tick, path cleared, from any tab.
- Nobody watching: when the last `/ws/twin` socket has been closed for 3 s
  during a walk, the twin stops with reason `silent`. A walk started over
  REST with no socket ever open is left alone. Pings are not counted: a
  hidden tab sends them late.
- Start pose: the allowed cell nearest to map (0, 0) in the largest area.
- `scale`: simulated time runs 1, 2, 4 or 8 times faster (a demo of a 20 m
  walk at 0.3 m/s takes 67 s otherwise). Limits are in simulated time.

**Proof that it never enters an obstacle** (must be in the tests): a
checker that does not use the planner's own masks: every pose, sampled
every quarter cell along every path and after every tick of random
goto/stop/replan/teleport episodes, has only walkable cells within the
robot's radius. One test breaks the line-of-sight check on purpose and the
suite must then fail. One test reads the package's imports and fails on
`medbot.drive` or `medbot.lite3`.

**Battery model:** watts = standing + per m/s walking; percent, watts,
minutes left, watt-hours used since the start. State the capacity and the
two numbers in `params.py` with where they come from; they are assumptions
until read from Cerber.

**Signal model:** from the access point (`ctx.access_point()`, else the
start pose) to the robot: `rssi = −38 − 20·log10(max(d, 1)) − 5·walls`.
`walls` = runs of cells with `2` that the straight line is inside for
0.10 m or more: on the real map every chair leg counted as a wall, the
count changed 38 times on one 3.5 m leg and the walk was stopped six times.
The reported `rssi` is smoothed over 1 s of simulated time and the bars
come from the smoothed value; `walls` is the raw count. Bars: 4 above −55,
3 above −65, 2 above −75, 1 above −85, else 0. At −88 or lower the twin
stops with reason `link` (as #2 does to the real robot), once for each
drop: it can stop again only after the signal has been above −75. A walk
started inside a dead spot goes on.

**Events** through `ctx.emit(kind, data)`: `twin.goto`, `twin.arrived`,
`twin.stopped`, `twin.rejected`, `twin.blocked`, `twin.teleport`,
`battery.low` (once, at 20 %), `signal.low` (once per drop under −75), the
search's `search.*` and the walk back's `recovery.*` (below). Each says
`"source": "sim"`.

### `WS /ws/twin`

Small JSON frames with `t`, as `/ws/drive` has them. Inbound frames stay
under 4096 bytes.

```
client → server
  {"t":"goto","id":7,"x":3.2,"y":-1.5}
  {"t":"stop"}
  {"t":"teleport","x":0,"y":0,"yaw":0}      // put the robot somewhere allowed; snapped like a goal
  {"t":"scale","value":4}
  {"t":"search"}                            // the simulated search (docs/search.md): Search this room, as {"t":"search","area":"room"}
  {"t":"search","area":"building","strategy":"gain","budget_s":"coverage"}   // gain or nearest. A numeric budget is 10 to 3600 simulated seconds.
  {"t":"ping"}                              // once a second; the server ignores it (it keeps proxies from closing the socket)

server → client
  {"t":"hello","v":1,"robot":{"radius":0.4,"length":0.61,"width":0.37,"v_max":0.3,"w_max":0.5},"scale":1,"map":0,"model":0,
   "hidden_people":[{"x":14.475,"y":2.825,"name":"person 1"}]}   // the space's test people (space.json), for the Hidden people layer
  {"t":"map","version":1,"model":1}         // a scan from the phone made a new map: load /api/map and the cloud again; a new twin follows (hello, state)
  {"t":"model","model":2}                   // the model beside the map was made after it: fetch /api/map/model again
  {"t":"state","seq":120,"ts":12.35,
   "pose":{"x":1.2,"y":0.4,"yaw":1.57},"v":0.3,"w":0.0,
   "mode":"idle|walking|turning|blocked",
   "goal":{"x":3.2,"y":-1.5}|null,"path_id":7|null,"odometer_m":14.2,"scale":1,"walkable_rev":1,
   "battery":{"pct":93.1,"watts":75,"eta_min":96,"used_wh":8.7,"source":"sim"},
   "signal":{"rssi":-61,"bars":3,"walls":1,"source":"sim"},
   "search":{"area":"room|building","phase":"starting|walking|looking|facing|paused|returning|done|stopped", …}|null,   // 10 times a second; "search": twin/search.py report()
   "lead":{"state":"idle|planned|walking|turning|looking|waiting|not_following|going_back|paused|at_exit|ended", …}}   // twin/lead.py report() (docs/lead.md)
  {"t":"path","id":7,"points":[[1.2,0.4],[2.0,0.4],[3.2,-1.5]],"length_m":3.4,"eta_s":14,"snapped":false,"goal":{"x":3.2,"y":-1.5}}
  {"t":"rejected","id":7,"reason":"occupied|unknown|unreachable|blocked|out_of_map|no_map|recovery|link","nearest":{"x":3.0,"y":-1.2}|null}
  {"t":"rejected","id":null,"reason":"no_map|unreachable|recovery|link","nearest":null,"what":"search"}   // only to the tab that asked
  {"t":"recovery", …}                       // the walk back's state, as GET /api/twin/recovery
  {"t":"stopped","reason":"operator|arrived|replaced|blocked|silent|link|map|search|lead"}   // map: a new map came; search: the search stopped its own walk to turn to a person; lead: the lead stopped its own walk (the person is seen on its way back, or the operator ended it)
```

`map` in `hello` is the panel's map version (0: the map medbot started
with), `model` the model's revision. `/api/map` has both too, as
`version` and `model_rev`: a tab whose map has another version loads it
again. The tabs stay connected over a new map.

### REST (the same things, for tests and scripts)

- `GET /api/twin/state` → the last `state` message plus `"path"` (the last `path` message or null).
- `POST /api/twin/goto` `{x, y}` → the `path` or `rejected` message. `POST /api/twin/stop`. `POST /api/twin/teleport` `{x, y, yaw}`.
- `POST /api/twin/search` accepts `{}` or `{"area":"room"}` for a room search and `{"area":"building"}` for a building search. Building searches default to `"strategy":"gain"` and `"budget_s":"coverage"`. A numeric `budget_s` sets a time limit. The response is the search report or a rejection. An invalid request returns HTTP 422. Starting a search replaces the current one. Stop, a new operator goal and repositioning the simulator also end it.
- `GET /api/twin/search` → the last search's report, plus `explore_report` (nav.explore.Mission's own report: the track, the map's size) for Explore the building: the card's "Report JSON". 404 before the first search.
- `GET /api/twin/search/grid` → gzip, one byte for each cell of Explore the building's growing map, top row first: `0` not seen, `1` seen by the simulated LiDAR, `2` looked at by the simulated camera, `3` a wall it found, `4` a frontier. Its size and place are the report's `explore.grid` (`width`, `height`, `resolution`, `origin`, `rev`); the page asks again when `rev` changes. 404 when the last search was not Explore the building.
- Gone since the two searches became one (2026-11-28): the exploration's own routes `GET /api/twin/explore`, `POST /api/twin/explore/start`, `/stop`, `/reset`, `GET /api/twin/explore/report`, `/grid`, and its `{"t":"explore"}` message. Start with `search`, end with Stop.
- `POST /api/twin/lead` `{"do": "plan" | "go" | "follows" | "back" | "on" | "end" | "cancel" | "clear", "id", "person"}` → `{"t":"lead", …the lead report}` or `{"t":"rejected","what":"lead","reason":"no_exit|unreachable|at_exit|busy|moving|gone|old|moved|none|not_now|no_map|recovery|link","detail":"…"}`. Lead to safety with the simulated Cerber (docs/lead.md). Stop, a goto of the operator's, a teleport and a search end a lead. Log kinds: `lead.planned`, `lead.refused`, `lead.started`, `lead.leg`, `lead.person_seen`, `lead.person_not_seen`, `lead.waiting`, `lead.going_back`, `lead.paused`, `lead.resumed`, `lead.arrived`, `lead.ended`, each with the pose and `"source":"sim"`.

The search report (`state.search`): `area`, `phase`, `reason` (why it stopped),
`seconds`, `paused_from` (the phase a pause holds), `points` and `next` (Search
this room's viewpoints; `[]` for a building), `covered`, `goal` (the frontier it
walks to), `why_back`, `explore` (Explore the building's numbers:
`strategy`, `budget_s`, `time_s`, `walked_m`, `seen_m2`, `searched_m2`,
`seen_fraction`, `coverage`, `frontiers`, `not_reached`, `grid`; null for a room), `see_m`,
`hfov_deg`, `looks`, `people` (how many simulated people there are to see),
`find`, `reported`, `report_to`, `start`, `report_dbm`. The log's kinds:
`search.started` (with `area`), `search.found`, `search.returning`,
`search.reported`, `search.returned`, `search.stopped`, `search.paused`,
`search.resumed`, each with `"source":"sim"`. docs/search.md has the rest.

For an untimed building search, the report's `explore.budget_s` is null.
`explore.coverage` gives `reachable_m2`, `searched_m2`, `remaining_m2`,
`fraction` and `complete` for the floor connected to the start. It separately
counts standable floor on other islands in `disconnected_m2`.

The search looks for one list of simulated people: the space's hidden people
(`hidden_people`) and the Person (simulation) tags in force. A find becomes an
Injured person incident with `radius` and `"source":"sim"` (§5), from either start.
- `GET /api/twin/walkable` → gzip, one byte for each cell, top row first: `0` not allowed, `1` allowed, `2` allowed and in the robot's connected area. The scene tints `2` and uses it for the pointer's look. Over a model's floor the tint's edge is drawn round (`scene/floor.js softMask`, 0.2 m): the picture only; a click is tested against the cells themselves.

Without `--map` the twin answers `no_map` and sends `state` with `mode: "idle"` at (0, 0).

`recovery` and `link` come only with the link-loss card's walk back switched on
(`src/medbot/twin/recovery.py`): the robot's own watchdog then sits between the
twin's follower and its body. `recovery`: the watchdog walks the robot back, or
holds it until the person answers. `link`: the simulated link is cut or the
signal is at -88 dBm or lower, and medbot does not drive without it.
`GET /api/twin/recovery` and the `{"t":"recovery", …}` message say the
watchdog's state (`drive|pause|back|listen|wait|probe`), its leg, its last log
line (`reason`), whether the link is up (`linked`), the record as places
(`trail`), whether the body is against a wall (`bumped`), and the watchdog's own
numbers (`watchdog`). `POST /api/twin/recovery/config` `{walk_back, cut}`,
`/resume`, `/probe` `{vx, vy, seconds}` are the card's buttons; an answer the
robot did not ask for, or one with the link down, is 409.

With the walk back on, a search's turn on the spot goes through the watchdog
too, and when the link goes the search pauses (`phase: "paused"`): the
watchdog has the robot. Once the watchdog drives again and the link is up
(the person answered "Stay here", or the link came back before the walk
back began), a search the watchdog did not move goes on where it was; one it
walked back goes back to report (`returning`), as after its last place to
look from. A search cannot start while the watchdog holds the robot or the
link is down (`rejected` `recovery` or `link`). A lead to safety
pauses in the same way (`state: "paused"`); one the watchdog walked back
asks the operator (`not_following` with `walked_back: true`), and a plan
or a confirm is refused with `recovery` or `link` (docs/lead.md §5). With the walk back off, a
search walks on where the link is gone and comes back: no `link` stop.

## 5. Incidents and the mission log (T3)

Stored under `ctx.data_dir` as an append-only JSONL file, behind a small
store class so another database (#12, ClickHouse) can take its place.
Everything survives a restart.

```
incident   {"id":"k3f9","type":"fire","name":"Fire 1","note":"","x":3.2,"y":-1.5,"z":0,
            "status":"open","outcome":"","created_at":"2026-11-28T15:02:11Z","updated_at":"…"}
type       fire · casualty · hazard · blocked · access_point · note · sim_person
radius     metres, only on an incident a search made: the find's error radius (the panel draws it as a ring)
source     "sim" on a find of the simulated search: the list and the pin say "(simulated)", the note says SIMULATION
status     open · confirmed · resolved · false_alarm
event      {"seq":41,"ts":"2026-11-28T15:02:11Z","kind":"incident.created","data":{…}}
```

- `GET /api/incident-types` → `[{"type":"fire","label":"Fire","plural":"Fires"}, …]` (labels: Fire, Injured person, Hazard, Blocked path, Access point, Note, Person (simulation)). A `sim_person` is a made-up person for the simulated search to find; it is not a find.
- `GET /api/incidents` → `{"incidents":[…]}`. `POST /api/incidents` `{type, x, y, name?, note?, z?}` → 201 and the incident; with no name it is the label and the next number ("Fire 2"). `PATCH /api/incidents/{id}` with any of `name, type, note, x, y, z, status, outcome`. `DELETE /api/incidents/{id}`.
- Only one `access_point`: making a second one moves the first.
- `GET /api/events?after=<seq>&limit=200` → `{"events":[…],"last":41}`. `GET /api/events/export` → the whole log as a JSON file to download.
- Event kinds from here: `incident.created`, `incident.updated` (with the changed fields), `incident.deleted`, `mission.started` (at each server start).
- `GET /api/wifi` → `{"wifi": {"rssi":-52,"noise":-90,"ssid_known":true,"on_robot_net":false,"age_s":3.1,"source":"measured"} | null}`. A thread asks macOS every 10 s (`system_profiler SPAirPortDataType -json` takes about 4.5 s); `null` on other systems, when wifi is off, or before the first answer. Never the network's name or password in the answer or the log.
- `GET /api/links` → `{"at": <unix s>, "links": [{"id","name","end","state","word","number","detail","todo","since_s"}, …], "first": {"id","name","state","todo"} | null}`. `state` is `up`, `stale`, `down`, `off` or `unknown`; `first` is the first link that is down (else stale) and has a `todo`. The camera's link also has `"source"`: `"robot"`, `"stand-in"` (a camera address on the loopback, e.g. scripts/fake-robot.py's test picture) or `"none"` (`--no-video`). `Cache-Control: no-store`. Read only; the README's "Connections" section says what each link means (src/medbot/links.py). The panel's section for it is named "Links".

## 6. The page (T4, T5, T6, T7)

Plain ES modules, no build step, nothing from the network: three.js is in
`src/medbot/static/vendor/three/`, found through the import map in
`index.html` (`three`, `three/addons/`). Only `scene/` and `robot/` import three.

```
static/panel/
  index.html      <aside id="menu"> and <main id="stage"><div id="scene"></div></main>
  tokens.css      the design tokens          panel.css   layout and components
  ops.css         the dark "ops" look, opt-in (see Design tokens)    theme.js   the menu's Dark / Light link
  state.js        the store                  api.js      REST, /ws/twin, mock mode
  main.js         creates everything and wires it
  menu/           the left side              scene/      the 3D view          robot/   the Cerber model
  voice/          the call card: Cerber's camera, the voice link, the interview as text, and the stand-in phone
```

### `state.js`

```js
export const state = {
  map: null,          // /api/map's "map" or null
  cloud: null,        // /api/map/cloud's "cloud" or null
  twin: null,         // the last "state" message
  robot: null,        // "hello".robot
  path: null,         // the last "path" message, null after a stop or arrival
  incidents: [],      // sorted by created_at
  types: [],          // /api/incident-types
  events: [],         // the mission log, oldest first
  wifi: null,         // /api/wifi's "wifi"
  selected: null,     // an incident id
  layers: { cloud: true, ceiling: false, walkable: true, path: true, labels: true, color: true, explore: true, hiddenPeople: false },
  online: false,      // /ws/twin is open
  spacePeople: [],    // "hello".hidden_people: the space's test people the simulated search looks for
  recovery: null,     // GET /api/twin/recovery and the "recovery" messages: the simulated walk back
  odom: null,         // /api/pose's "robot" (medbot --robot-odom), plus heard_at and phone; null without the option
  placing: null,      // "The robot is here" under way: {at: null}, then {at: {x, y}}
  walk: null,         // /api/walk's "walk", then /ws/walk's messages (src/medbot/nav/walk.py); null from a medbot without real walks
  walkNote: null,     // why the last plan or start was refused, or null; sent with the "walk" event
};
export const isReal                 // () => true with the real robot: --robot-odom, or real walks allowed
export function on(name, fn)      // returns a function that removes the listener
export function emit(name, data)
```

Events: `map` `cloud` `twin` `path` `incidents` `types` `events` `wifi`
`selected` `layers` `online` `odom` `placing` `walk` `spacePeople` `recovery` after the matching part of `state` changed;
and these, which carry what happened:

| Event | From | Data |
|---|---|---|
| `floor-click` | scene | `{x, y}`: a click on the floor, not a drag, not on a pin |
| `pin-click` | scene | `{id}` |
| `tag-drag` | menu | `{type, clientX, clientY, phase: "start" \| "move" \| "end" \| "cancel" \| "hover"}` while a chip from the palette is dragged; `"hover"` while a chip is armed for a click and the pointer is over the stage (the scene shows its ghost pin, the call card does not fade) |
| `tag-drop` | scene | `{type, x, y, clientX, clientY}` when a chip is let go over the floor |
| `pin-move` | scene | `{id, x, y}` when a pin is dragged to a new place |
| `rejected` | api | the `rejected` message |
| `stopped` | api | the `stopped` message |
| `fly-to` | menu | `{x, y}`: turn the camera to this place |
| `say` | anyone | `{text, kind: "info" \| "warn"}`: one line for the operator |
| `model` | api | the new `model_rev`: the clean model beside the map was made again (after a scan from the phone) |

### `api.js`

```js
export async function start()                       // loads everything, opens /ws/twin, fills state
export function goto(x, y)   export function stop()   export function teleport(x, y, yaw)   export function setScale(v)
export function search(opts)                        // {area: "room"} or {area: "building", strategy, budget_s}: the twin's search, over /ws/twin
export async function setRecovery({walk_back, cut})   resumeRecovery()   probeRecovery(vx, vy, seconds)   // the link-loss card
export async function createIncident({type, x, y, name})   updateIncident(id, patch)   deleteIncident(id)
export function setLayer(name, on)    export function select(id)    export function setPlacing(p)
export async function placeRobot(x, y, heading)    placeRobotFromPhone()   // the real robot's place on the map; nothing goes to the robot
export async function planWalk(x, y)   forgetWalk()   // a real walk's plan (medbot --allow-walk); nothing moves
export function goWalk(id)   stopWalk()               // starts that plan over /ws/walk, or stops the walk: the REAL robot moves
export async function stopAll()                       // Stop and Space: the twin, the real walk, and POST /api/walk/stop (a stop to the REAL robot)
```

Stop and Space call `stopAll` every time, in every mode: the twin's stop, the
real walk's `stop` on `/ws/walk` when it is open, and `POST /api/walk/stop`.
That route always sends the real robot a stop, with no walk too, and with
`--fleet` it needs no sign-in (app's stop routes). So a stop never depends on
what this page knows of a real walk, and the drive page's robot stops too: a
stop too many costs nothing. It is the one thing the panel sends the robot
outside a real walk; it can never make it move.

With `--robot-odom` the model, the state block and a click on the floor are
the real robot's, and the time scale is off (docs/position.md, "In
the panel"). Stop stays on: it sends the robot a stop.

With `--allow-walk` too, a click on the floor plans a real walk and draws its
path; "Walk here" starts it; Stop and Space stop it. api.js opens `/ws/walk`
only when `/api/walk` says walks are allowed, and pings it every second: the
walk ends when this page closes or goes quiet for 3 s (docs/autonomy.md,
"Click to walk in the panel"). The walk block also reads `GET /api/ahead`
(five times a second, only while it is shown) for the fan and the warning:
read only, it moves nothing (docs/autonomy.md, "Do not hit things").

### The call card (`voice/`, issue #6)

`main.js` puts the card on the stage. It shows Cerber's camera, and with
"Talk with the person" it opens the voice link to the phone on the robot.
On the simulated twin (not `isReal()`, and `/api/links`'s camera says
`"source": "stand-in"` or `"none"`) the picture's place shows the
**Simulated view** instead: the scene drawn from the twin's pose by the
scene's own renderer (`scene.setEye`), labelled so on the picture, at most
12 times a second, 640 x 360 (1280 x 720 when large); the camera is not watched then.
A camera sees the floor, not the map drawn on it, so the simulated view leaves
out the flat marks: the exploration's cells, the path and its goal, the search's
rings and fan, the lead's marks, the rooms' outlines and the path's effects. It
draws with fog the colour of its sky (`--eye-sky`) from 2.5 m to 18 m, so near
walls stand dark against a grey distance and the horizon reads, and its near
plane is 0.3 m, so a wall right at the eye is not cut open into a bright wedge.
The ops look shows it in black and white (`filter: grayscale(1) contrast(1.15)`
on `.call__sim`). The card's head in the ops look is one row of small
words (Record, Focus, Larger, Hide; sentence case, the interface face), no underlines; "Simulated view" is a quiet
caption on the picture. The source comes from the
Connections poller the menu runs anyway (`watchLinks`), so the view asks
for nothing. With the robot's camera (`"source": "robot"`) the card is as
before.
The card talks to this server only, under `/voice/`. The server passes each
WebRTC request on to medbot's MediaMTX (`src/medbot/voice/__init__.py`):

| Route | What |
|---|---|
| `POST /voice/operator/watch` (WHEP) | Cerber's camera, the same MediaMTX path as the drive page's `/whep`, as a viewer |
| `POST /voice/operator/listen` (WHEP) | the phone's microphone (`phone-mic`) |
| `POST /voice/operator/talk` (WHIP) | the operator's microphone to the phone (`phone-speaker`); one page at a time, a second one gets 409 |
| `POST /voice/operator/take` | ends the page that talks now, so this one can; only a press asks for it |
| `GET`, `POST /voice/operator/transcript` | the interview as text; `{"on": true}` starts it, `{"on": false}` ends and saves it |
| `GET /voice/phone` | a stand-in for the phone in a second tab of this laptop (the phone app's sound is not built) |
| `GET /api/voice` | what MediaMTX has on the two sound paths |

Every route that changes anything calls the guard, as the panel's do.

**What the safety test holds for the card** (`tests/test_panel_safety.py`):
the card's files are the only files of the page that may open an
`RTCPeerConnection`. They name no address of this server outside
`/voice/`, and the drive page's addresses (`/ws/drive`, `/api/stop`,
`/api/stand-sit`, `/api/status`, `/whep`) stay banned in every file of
the page but the drive bar and keys (`record-drive.js`, which names
`/ws/drive`, `/api/stop`, `/api/stand-sit` and its own `/api/record`).
No other file of the page names a `/voice/` route. The page opens three
sockets: `/ws/twin` and `/ws/walk` in `api.js`, and `/ws/drive` in the
drive bar.
`src/medbot/voice/` imports no drive code (`tests/test_voice.py`).

**The interview as text** (`src/medbot/voice/interview.py`, `stt.py`).
The card starts an interview when the operator starts the link, and ends it
with "End the voice link". The server then reads both sound paths itself
and sends them to **Gradium, a cloud service**: the sound of both people
leaves this laptop while the interview is on. The card says so above the
text. Nothing goes out before that, and nothing without a key: the key comes
from `GRADIUM_API_KEY` or the macOS keychain (item `gradium-api-key`), is
read only when the first interview starts, and is in no file of the repo.
With no key the card says "No transcript". An interview with no operator
for 60 s ends by itself. The words go to one file in the mission folder
(`interviews/`, mode 0600); the mission log gets the interview's id and
counts, never the words.

`/panel?mock=1` runs with no server data: a small built-in room, a twin
that walks a straight line to each click, incidents kept in memory. The
menu, the scene and the robot are built and shown against it.

### Modules

```js
// scene/index.js
export function createScene(container) -> {
  pickFloor(clientX, clientY) -> {x, y} | null,   // plane z = 0, pure math, never a ray test against points
  setRobot(robot),                                // what createRobot() returns
  dispose(),
}
// The scene reads state and listens to its events itself: cloud, walkable tint, path line, pins, fly-to, layers.
// Pins are DOM elements (CSS2DRenderer): <div class="pin pin--fire" data-id="…"><i></i><span>Fire 1</span></div>, styled by panel.css.

// robot/index.js
export function createRobot() -> {
  object,                                         // a THREE.Object3D in three's frame, origin on the floor under the body's centre, looking along +x of the map
  setPose(x, y, yaw),                             // map frame; the module converts
  setMotion(v, w),                                // m/s, rad/s: drives the gait
  update(dt),                                     // returns true while something still moves
}

// menu/index.js
export function createMenu(root)                  // builds the left side from state, sends tag-drag, fly-to, calls api
```

**Pointer rules.** A press and release within 5 px and 400 ms on the floor
is `floor-click`. Anything longer or farther is the camera. Rendering only
when something changed (a `requestRender()` inside the scene). Device pixel
ratio capped at 2.

**Gate for the scene:** on the real map's cloud, the first picture in
under 3 s and 95 % of frames under 16.7 ms during a 10 s orbit, on this
MacBook.

### Design tokens (`tokens.css`)

White and green, quiet, in the manner of Apple's own apps: white surfaces,
one green accent, hairlines, a lot of space, SF through the system font
stack, slow soft motion. Light by default. The names are fixed; T4 may tune the
values.

A second look, black and white and dense, for a control room and the demo
film: `ops.css`. White is the brand and "fine" there (`--accent` is white);
colour is only for what needs the operator (red, amber, yellow), so the fills
are light and the glyph on a disc is black (`--ops-ink`). It is on only under
`<html data-theme="ops">`: a small script in the head of `index.html` sets it
from `?theme=ops` (and keeps it in `localStorage` "medbot.theme"; `?theme=light`
clears it), before the stylesheets and before `main.js`, because the scene
reads the tokens once, when it is built (`scene/util.js` `rgbOf`). Every rule in
`ops.css` starts with `:root[data-theme="ops"]`, so the light look does not
change. It sets the same token names to dark values, plus its own few
(`--ops-ink`, `--ops-stop`, `--ops-mono`), and overrides the few places that
write a colour of their own (white words on a fill, the lead card's warning,
the drill's labels). A new rule that writes a colour by hand needs its line in
`ops.css` too. It also lays the menu out wider (`--menu-width` 400 px, 340 px
on a window under 1180 px) with battery and signal side by side.

The menu's structure is the same in both looks (`menu/index.js`, issue: the menu redesign):

- **Header**, one block (`menu/cerber.js`): CERBER and one mode badge, an outlined chip that says
  `Simulation`, `Real robot` (with `--robot-odom` or a real walk) or `Not connected`. Under it one
  quiet line: the map's name and the links ("1 link up, 5 not set up", or the first problem); a click
  on the links opens the Links section and scrolls to it. The page links (MedBot home, Hub, Light /
  Dark) are a small footer at the very end of the menu (`.menu__foot.head__links`; `theme.js` adds
  its link there).
- **Stop** and the time scale: first, sticky, Stop the only filled control.
- **Status**, one strip: battery, signal (bars and dBm), movement, each a label over a value, its
  detail lines small under it, with room kept for two lines so nothing moves when a value changes.
  The position and the laptop's own wifi are one line each under the strip.
- **Mission**: one row for each thing Cerber does: Search this room, Explore the building, Lead to
  safety (and Walk, with the real robot). The button at the left, the state at the right ("Ready",
  "Exploring 12 %", "Side door, 5.0 m"; `words.js` `searchRowState`, `leadRowState`). The help is
  the button's `title`. The options (Explore order, Until, Simulated person) are behind one small
  "Options" per action, closed at the start. What a running mission says, Confirm / Cancel of a
  planned lead and a refusal appear in place under that row. While a search runs both starts stay
  in place, off, and Stop shows under the running row.
- **Tags**: the chip grid.
- **Everything after** (Incidents, Places, Rooms, Layers, Links, Link loss, Fire drill, Mission log)
  is a section that opens and closes (`menu/fold.js`): one header, the name at the left, a count
  or a state at the right, a chevron. A module builds its section with a `.sec__head` as before;
  `fold()` turns the head into one button (counts and words go to its right, a link or button such
  as Export or Add place goes to the top of the body). Closed at the start; the operator's choice is
  kept in `localStorage` `medbot.menu.open.<key>`. A section opens by itself (`askOpen`, not saved)
  when it needs the operator: Incidents when a new one arrives (the first answer too, so a mission
  with incidents shows them) or one is selected, Places when a place is selected or a route picked
  (`state.nearestShown`), Rooms when a room is selected, Link loss when the simulated link is lost
  or cut. The places' two groups are closed at the start; a group opens for a place selected in it.

**Simulated marks.** With only the simulation on the page (`#menu[data-sim-only]`, set by the
header when `isReal()` is false) the badge says `Simulation` once and the per-reading "simulated"
words (and the fire drill's) are not shown. A reading the page measured keeps its framed "measured"
mark in both cases, and "real robot" stays. With the real robot on the page the per-reading marks
show as before, so a simulated number next to a real one is always marked.

In the ops look (the last two blocks of `ops.css`) the menu is one
column on one grid: space on 4 / 8 / 12 / 16 / 24 px, one left edge, hairlines only between the
top-level parts, no boxes inside boxes, square corners, outline buttons; the Mission buttons share one
width so their states line up. The chrome is quiet, after the unslop rules (github.com/heydamir/unslop,
CC BY 4.0, Damir Sokolovsky): labels are sentence case in the interface face (12 px, weight 500), section
names 13 px; mono is for figures and counts only; three text roles and two weights; no filled badges:
"simulated", "measured" and "real robot" are quiet words (the last line of each status column), and the
mode is a word with a small square beside the name; a tag chip is a 16 px glyph and a name, and only fire,
casualty and hazard have a hue. What Stop does is the button's title, not a paragraph. The map's switches
and the camera card's head use the same sentence case; the rooms' names on the map keep their capitals.
Every select and checkbox of the menu is drawn by the page, not the browser. No line in the menu
ends with one word alone (`text-wrap: pretty`).

**Less to read (2026-11-29).** The menu says a thing once. The map's name is the title of "Cerber". A reading's
details (minutes left, Wh used, walls crossed, where the robot is and how far it walked) are the title of its stat.
With the real robot the twin's battery and signal and the time scale are not shown: they are not the robot's. The
state's word ("Standing", "Not placed") stands beside its button; a line under it comes only for a placing under
way or missing odometry. The Walk row says "Click the floor" when idle, "Plan: 2.4 m" (", straight" for
`--walk-free`'s straight line) and shows a line only for a stop or a warning. A walk that ended without one step
says "The robot did not move. If it lies down, press P to stand it up.": the odometry keeps its last height, so
the menu cannot tell that the robot lies. The way ahead is one short line in the menu (`createAhead({ brief: true })`);
the Drive page keeps all of it. Rows carry no "real robot" mark (the badge says it), the Tags head has no idle hint,
a fold's head has no "Simulation" mark. `#stage` has `user-select: none`: a drag that turns the map selected the
rooms' names in Safari and drew them as marked text.

**The drive socket comes back by itself (2026-11-29).** A page that held the drive socket and lost it (the server restarted, the network dropped) says "Not connected to the robot's drive socket. Connecting again…" once and takes the socket again every 2 s until it has it, with no key and no reload. No key is held after a loss, so nothing moves. A socket closed because another tab drives (4409) or because access ended (4403) is not taken again.

The clean model's tones are worked out from the tokens (`scene/model.js`). A look
may name them itself: `--scene-floor`, `--scene-wall` (the walls' sides),
`--scene-wall-top` (where the walls are cut), `--scene-thing`,
`--scene-thing-side`. The ops look sets them, so the walls are a step lighter
than the dark floor; the light look sets none (`scene/util.js` `rgbOr`).
The same way a look may name the exploration map's colours
(`--explore-seen`, `--explore-searched`, `--explore-frontier`;
`scene/explore.js` keeps the alphas; the ops look's are grey, grey and white:
none of it is an alarm) and the simulated view's sky and fog (`--eye-sky`,
`scene/index.js`). It may also say how strong the walkable tint over a model's
floor is (`--scene-walkable`, 0 to 1, `scene/floor.js`): the ops look sets it
faint, so its floor reads as one plate.

### The search on the map (`scene/searchlook.js`, `search.js`, `explore.js`)

One visual language for both searches. `scene/searchlook.js` holds its rules as
plain functions (`tests/searchlook.test.mjs`):

| What | How it is drawn | When |
|---|---|---|
| not seen | nothing: the plain floor | Explore the building |
| seen by the LiDAR (and walls it found: the model shows the wall) | a faint tint | during and after the run |
| looked at by the camera (searched) | a stronger tint | during and after the run |
| frontier | a thin bright edge (amber in the light look, white in ops) | only while the search runs |
| where Cerber looks now | a pale fan with a crisp edge, cut at walls to a fraction of a cell | while it walks and looks |
| viewpoints still to visit | small hollow rings; the next one is left out while Cerber walks to it (the path's goal mark is there) | Search this room, while it runs |
| viewpoints looked from | small faint dots | Search this room, while it runs |
| the report point | a wide ring round the goal mark | only while Cerber walks back to report |
| the person found | the one loud mark: a filled ring of its error radius (0.6 m at least), an edge and a halo that grows with the camera's distance, in the casualty colour; its pin carries the label | from the find on |

The cells are filtered smoothly (`LinearFilter`), so their edges have no stair
steps. After a run ends, only what it found out stays: the tints and the find.

medbot serves `/static` with `Cache-Control: no-cache` (`app.py` `FreshStatic`):
the browser checks each file on each load, so a page after a pull is never a
mix of kept and new modules.

```
--surface #FFFFFF   --surface-2 #F5F5F7   --stage #FAFAFA   --line #E3E3E8
--text #1D1D1F      --text-2 #6E6E73      --text-3 #A1A1A6
--accent #1E9E52    --accent-strong #157A3E   --accent-soft #E6F5EC
--fire #FF453A  --casualty #FF9F0A  --hazard #BF5AF2  --blocked #8E8E93  --access-point #0A84FF  --note #1D1D1F
--warn #FF9F0A  --bad #FF453A
--radius 14px  --radius-s 8px  --space 8px (steps of it)  --menu-width 320px
--font -apple-system, "SF Pro Text", "Helvetica Neue", system-ui, sans-serif
--shadow 0 1px 2px rgb(0 0 0 / .04), 0 8px 24px rgb(0 0 0 / .06)
--ease cubic-bezier(.2, .8, .2, 1)   --fast 160ms   --slow 420ms
```

Green means the brand and "fine". It is never the colour of an incident.
Every simulated number is marked: by its own small "simulated" word, or, when
everything on the page is the simulation, by the header's one `Simulation` badge.
A measured one always says "measured".

## 7. Settled after the skeleton (T0)

Questions the skeleton raised, and the answers. Where this section and the
text above differ, this section holds.

1. **Addresses in `state`.** `state.map.cells` and `state.map.walkable` are
   addresses to `fetch()`, in real mode and in mock mode (`blob:` there).
   Both give one byte for each cell, the top row first.
2. **When the walkable mask changes.** The twin's `state` carries
   `walkable_rev`, a number that grows when the robot's connected area
   changes (a teleport). The scene fetches `state.map.walkable` again when
   the number it sees in a `twin` event differs from the one it drew.
3. **`tag-drop`.** The scene sends it; the menu listens, shows the name box
   at `clientX, clientY` and calls `createIncident`. The usual way is a click:
   a click on a chip arms it, and `main.js` asks `tagTakesClick(x, y)`
   (menu/tags.js) first on every `floor-click`; with a chip armed that click
   opens the same name box and walks nothing.
4. **The robot.** The scene owns the motion: it calls `setPose`,
   `setMotion` and `update(dt)` on what `setRobot` gave it.
5. **`state.robot`** is set at `hello`, before the first `twin` event. No event of its own.
6. **Replacing a walk.** The server sends `stopped` with `replaced`, then the new `path`.
7. **The cloud's JSON.** Required: `schema`, `points`, `count`, `min`,
   `max`, `ranges`, `ceiling_z`. `points` is relative to the JSON file.
8. **The guard** is on every panel route, the reads and `/panel` too.
9. **`data_dir`.** `medbot --data-dir` defaults to `~/medbot-data/missions`;
   `create_app` with none uses a scratch folder (tests never touch the real
   log). Whoever writes there makes the folder.
10. **`GET /api/events?after=&limit=`** gives the oldest `limit` events
    after `after`, oldest first. `last` is the last seq of the whole log:
    the page asks again until it has reached it.
11. **Small ones.** Plurals: Fires, Injured people, Hazards, Blocked paths,
    Access points, Notes. `PATCH` answers 200 with the incident, `DELETE`
    204. Errors are FastAPI's `{"detail": "…"}` with a plain sentence.
12. **Pins.** CSS2DRenderer puts the element's centre on the point. So the
    element is as large as its dot `<i>` only, and the label `<span>` is
    placed beside it with `position: absolute`: the dot's centre is the
    place. Classes the scene sets: `is-selected`, `is-dragging`, and
    `pin--ghost` for the pin shown while a chip is dragged or armed. In class and
    token names the type's `_` becomes `-` (`access_point` → `pin--access-point`, `--access-point`).
    Only the selected pin moves with the pointer (`pin-move`). A drag that starts on
    another pin, a place's sign or a room's name is the camera's: past a click's 5 px
    `scene/index.js` gives the canvas the press. The label is the name; the selected
    pin's says the room too. `scene/declutter.js` sets `is-crowded` on a pin's label,
    a place's sign (the `.place` element), a route's label or a room's name that lies on
    a more important thing; `panel.css` hides it with `visibility`, so its box stays.
    Discs never give way. Of two signs that meet, the kind that matters more stays (AED,
    Stop the bleed kit, exit, entry, assembly point, first aid kit, fire extinguisher,
    fire alarm, stretcher, stairs, elevator); the sign that is selected, under the
    pointer, or the end of the shown route (`is-target`, set by `scene/places.js`) always
    stays. A pin's name whose place is taken stands on another side of its dot first:
    `data-side` = `left`, `above` or `below` on the `<span>` (none: right); it gives way
    only when every side is taken. A route's label may lie over a sign.
    A route's label shows only while its path is the strong one, or warns.
13. **Spacing tokens.** `--space-1` 4px, `--space-2` 8px, `--space-3` 12px,
    `--space-4` 16px, `--space-5` 24px, `--space-6` 32px. T4 adds them.
14. **README and `docs/PLAN.md`** are T7's and the coordinator's.
15. **The twin, as built (T2).** A cell is allowed when the robot's whole
    circle is on floor anywhere inside it, so a doorway must be 0.85 m wide
    for the radius and 1.15 m for the comfort clearance. A frame the socket
    cannot read is answered with `rejected`, reason `invalid`. A tab that
    joins during a walk gets `hello`, the `path` under way, then `state`.
    A teleport during a walk sends `stopped` with `operator`. An empty
    battery does not stop the twin. `eta_s` counts the turning; `ts` is
    simulated seconds. The 3 s of "nobody watching" are real seconds.
16. **Integration, as built (T7).** `window.medbotPanel = { state, api, scene }`
    is on the page, for the console and for browser checks. A click that
    the twin moved to the nearest free place (`path.snapped`) is said in
    the one line, by `main.js`. The page reads the mission log right after
    anything it did or heard from the twin, and every 2 s; one pull at a
    time. A new `/ws/twin` socket (`hello`) sets `state.path` to null: a
    walk under way comes next as a `path` of its own, and a medbot that was
    started again has none. An incident keeps its place among those with
    the same `created_at` (whole seconds). The robot's model is made with
    `createRobot({ breathe: false })`, so the scene rests. The wheel over a
    pin is the camera's. Not on the page yet: `teleport` has no control
    (`api.teleport` and the REST route work), and a tag does not change
    where the twin may walk. The twin itself is not kept over a restart of
    medbot: its place, battery and odometer start again; incidents and the
    log are kept. Safety, as tests: `tests/test_panel_safety.py`.

## 8. Places (issue #10)

Exits, ways in and emergency equipment beside each map. What they are and
how the panel shows them: `docs/places.md`. Others build on this (leading a
person to the nearest exit): tell the coordinator before you change it.

**The file.** `<map stem>.places.json` beside the map's YAML:
`{"schema": "medbot.places/1", "places": [{"id", "kind", "name", "x", "y", "note", "source"}]}`.
`x`, `y` in metres in the map frame. `source` is `operator`, `plan` or `scan`.
No file is no places. A file that cannot be read is not a stop: medbot
starts with no places, `GET /api/places` says why in `error`, and writes are
refused (409) so nothing is written over it.

**Kinds.** `aed`, `bleeding_control_kit`, `exit`, `entry`,
`assembly_point`, `stairs`, `elevator`, `first_aid_kit`, `stretcher`,
`fire_extinguisher`, `fire_alarm`. The list and its order are `KINDS` in
`src/medbot/places.py`: read them from `GET /api/places`, do not copy them.

**Python** (`src/medbot/places.py`, imports nothing of the drive):

- `Place`: a frozen dataclass with the file's fields.
- `Places.load(map_yaml_path)`; `.all()`, `.get(id)`, `.of_kind(*kinds)`.
- `.add(kind, x, y, name=None, note="", source="operator")`,
  `.update(id, **changes)`, `.remove(id)`: each writes the file atomically.
  With no name, `add` gives the label and the next free number ("AED 2").
- `.nearest(kinds, x, y, path_length=callable | None)` → `(Place, metres)`
  or `None`. `path_length(start, goal)` gives metres or `None` (no way).
  Without it: the straight line.
  Only the 5 places nearest in a straight line are tried by path.
- `Routes.on(floor_map_dict, guessed=None)`: such a callable, on the walk
  planner (`nav/planner.py`), for the robot's body with no extra margin.
  `.route(start, goal)` gives `Route(length_m, points, guessed_m)` or `None`.
  Slow on a large map (seconds): the server never calls it on its event loop,
  it asks a `PathWorker` (another process). Call it from a thread or a
  process of your own, never from a coroutine.

**HTTP**, all behind the guard (Host and Origin, as every panel route):

| Route | Answer |
|---|---|
| `GET /api/places` | `{places, kinds: [{kind, label, group}], groups: {way, equipment}, editable, error}`. `editable` is false without a map or with a file that cannot be read; `error` says why it cannot be read, else null |
| `POST /api/places` | `{kind, x, y, name?, note?, source?}` → 201 with the place |
| `PATCH /api/places/{id}` | any of `kind, x, y, name, note, source` → 200 with the place. A move without `source` sets `source: "operator"`. `{"source": "operator"}` alone is the panel's "It is here" |
| `DELETE /api/places/{id}` | 204 |
| `GET /api/places/nearest?kinds=a,b&x=&y=` | `{place, path_m, path: [[x, y], …], by: "path" \| "straight" \| null, planned_on: "closed" \| "scanned" \| null, guessed, guessed_m, reason?, stale?}` in every answer (`guessed`, `guessed_m` with `by: "path"`). No place of the kinds: `place: null`, `by: null`, `planned_on: null`. None reachable: `place: null`, `by: "path"`. `guessed`: the path crosses floor from the building plan, not scanned; `guessed_m` how much. A search of this kind under way: the last answer with `stale: true`, or 503 when there is none |

Errors are 422 (a wrong field, or a file that would grow over 2 MB), 404 (no
such place), 409 (no map, or a places file that cannot be read), 503 (nearest
only: the planner is busy or starting; ask again). Nothing in these routes
moves the robot, and no path search runs on the server's event loop.

**Planning.** When the map has a space (`spaces/<name>/`, `medbot.space`),
`nearest` plans on the space's closed map (`planned_on: "closed"`), else on
the scanned map. A start or a place up to 1 m off the allowed floor is
joined to it by a straight piece that crosses no wall but the one the point
is in; a place is tried from the floor on each side of its wall. The answer
for leading a person (another worker's) should plan on the scanned map, as a
real walk does: `planned_on` and `guessed` say when this one did not.

**Mission log.** `place.added`, `place.changed`, `place.removed`, each
with `{id, kind, label, name, x, y, source, by: "operator"}`.
`place.changed` adds `changed` and `was` (only the fields that changed).

## 9. The floor from the plan, not scanned

`src/medbot/panel/planfloor.py`, behind the guard. Information only.

| Route | Answer |
|---|---|
| `GET /api/map/plan-floor` | `{"plan_floor": null}` with no space, no guessed map or nothing guessed; else `{"plan_floor": {width, height, resolution, origin: [x, y], cells: "/api/map/plan-floor/cells", version, scanned_m2, known_m2, guessed_m2}}` |
| `GET /api/map/plan-floor/cells` | gzip, one byte for each cell of the map, the top row first: 1 from the plan and not scanned, else 0. 404 with none |

The grid is the scanned map's. `scanned_m2`: floor cells of the scan;
`known_m2`: floor cells of the closed map; both from the pictures. The page
writes `state.planFloor` and `layers.planFloor` (only with a plan floor).

## 10. Areas (rooms and zones)

`<map stem>.areas.json`: `{"schema": "medbot.areas/1", "areas": [{id, name,
code, kind, polygon: [[x, y], …], label?: [x, y], note, source, facts}]}`.
Other top-level keys are kept. `src/medbot/areas.py`: `Areas.load`, `.all()`,
`.get(id)`, `.at(x, y)` (the smallest area holding the point, an edge is
in), `.named(text)`. A bad file stops medbot at the start.

| Route | Answer |
|---|---|
| `GET /api/areas` | `{areas: [… the file's fields, label_at, area_m2, kind_label], kinds: [{kind, label}], editable: false, made_from?}` |

Mission log: an event whose data has `x` and `y` (and no `area` of its own)
gets `area`: the name of the area the point is in. The tags' own events too
(`incident.created`, and `incident.updated` when it moves); `area` is not a
field of the tag. An event that already has `area` keeps its own: the simulated search's
`search.*` events use it for their scope (`room` or `building`), and the log does not say
"in" for them. Read only in this version; the page writes `state.areas`,
`areaKinds`, `areasMadeFrom`, `areaSelected` and `layers.areas` (only with areas).

## 11. Floors (more than one level)

`<map stem>.floors.json` beside the map medbot starts with: `{"schema": "medbot.floors/1",
"floors": [{id, name, level, map, offset?: {x, y, yaw_deg}}]}`. `src/medbot/floors.py`:
`Floors.load`, `.all()`, `.get(id)`, `.of_map(path)`, `.joins(places_of)`. A bad file, or a
floor whose map cannot be read, stops medbot at the start. [docs/floors.md](../floors.md) has
the fields and how to add a floor.

| Route | Answer |
|---|---|
| `GET /api/floors` | `{floors: [{id, name, level, offset, current, map: {…facts, cells}, map_file}], current, switch: {allowed, why}, joins}`; `floors: []` with no file |
| `POST /api/floors/current` | `{id}`: `ctx.use_map` with that floor's map, `map.changed` (`from: "floor"`) in the new floor's log; 409 while `ctx.real_robot()` says why |
| `GET /api/floors/{id}/cells` | as `/api/map/cells`, for any floor |

`PanelContext.real_robot`: a function, set by `create_app`, that says why the panel shows or
drives the real robot (`--relay`, `--robot-odom`, `--allow-walk`, a tab on `/ws/drive` or a
moving robot, a real walk, search or lead), or None.

The page: `floors.js` writes `state.floors` (null without two floors or more) and sends
`floors`, `floor-switch` {from, to} when a switch is asked for, `floor-switch-failed` when
medbot refused it. `scene/floors.js` draws the switch, the Stack button and the ghost
plates, and moves the scene's `here` group (the current floor, all of it) along its plate
during a glide; at rest `here` is the scene's frame, so `pickFloor` and every layer are as
before.

## 12. One route on the map

At any moment the map shows one prominent route, and each actor once. Who draws what:

| What | Module | When |
|---|---|---|
| A walk's path (a click on the floor, a new plan after a Blocked path tag) | `scene/marks.js` `setPath` | while the twin (or the real robot) walks a plan, **except during a lead** |
| The lead's line, the exit's ring, the led person | `scene/lead.js` | from the plan (`planned`) until the card's **Done** |
| The nearest AED, kit and exit | `scene/fx/paths.js` | only while Cerber is idle (below) |
| Cerber | `scene/marks.js` footprint ring (and the robot's model) | always |

- **During a lead** (`scene/lead.js`, `leadLive(report)`: `walking`, `turning`, `looking`, `waiting`,
  `not_following`, `going_back`, `paused`) the twin's own path to each leg's end is not drawn
  (`scene/index.js` `showPath`): it lay a little beside the lead's line. The lead's line is one line from
  Cerber to the exit point itself (`fx/geom.js` `leadLine`: the report's `path`, and on to `exit`, as Cerber
  stops 1.5 m short). What Cerber has walked is not drawn: the line starts where Cerber stands
  (`setRobot(pose)` each frame, `fx/geom.js` `project`). Same colour and look as a walk's path (`--accent`,
  5 px). No dots for the legs. At `at_exit` and `ended` the line goes and the exit's ring stays.
- **The led person** (twin only) is a small square in `--sim-person` on a halo of `--stage`, never a ring:
  Cerber is the ring. Its label, `.lead-person`, says "Person · 1.6 m behind" (`fx/geom.js` `personWords`:
  metres along the path when both stand within 1.5 m of it, else "m away" in a straight line; no number
  under 0.3 m). The label sits on the side of the square away from Cerber on the screen.
- **The nearest routes** (`fx/geom.js` `busyFrom`, `cerberBusy`, `routeMode`). Busy: a lead in any state but
  idle, the twin's search in any phase but `done` or `stopped`, the twin's `goal` set, or the real robot's
  walk `planned` or `walking`. Busy: none draws. Idle: only the one the operator picked in the Places list
  (`state.nearestShown`) draws, strong; with none picked, none draws. Asked from a selected person tag
  (`state.nearest.from.person`): all three draw, the picked one strong, the others thin, for the casualty's
  AED, kit and way out at a glance. A fire drill's way out (`state.drillRoute`) draws as before.
  `scene/fx/paths.js` reads the mode again on `twin` and `walk` and redraws only when it changes.

