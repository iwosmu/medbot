# Places: exits, ways in and emergency equipment on the map

A rescuer needs to know where the exits are and where the nearest AED is.
medbot keeps these as **places** beside each map. The operator adds them in
the panel. A building plan or a scan can bring them too.

A place is information only. It is not an obstacle and not a goal: nothing
in `src/medbot/places.py` reaches the drive.

## The kinds

The list is `KINDS` in `src/medbot/places.py`. A new kind is one line there,
and one line in `static/places-icons.js` for its own picture.

| Group | Kinds, in the panel's order |
|---|---|
| Emergency equipment | AED, Stop the bleed kit, First aid kit, Stretcher, Fire extinguisher, Fire alarm |
| Ways out and in | Exit, Entry for rescuers, Assembly point, Stairs, Elevator |

AED and the Stop the bleed kit come first in "Add place" and in the list.
The AED sign is a white heart with a bolt on green; the bleed kit is a red
drop with a white cross. Ways out are white on green, as exit signs are.

## The file

`<map stem>.places.json`, beside the map's YAML:

```json
{"schema": "medbot.places/1",
 "places": [{"id": "<uuid>", "kind": "exit", "name": "Main entrance",
             "x": 1.2, "y": 3.4, "note": "", "source": "operator"}]}
```

- `x`, `y`: metres in the map's frame (the frame of the robot's pose and the tags).
- `source`: `operator` (put or checked by the operator), `plan` (from a
  building plan, not checked), `scan` (from a scan, not checked).
- No file: no places. A file medbot cannot read does **not** stop medbot
  (the drive page and STOP must start): it starts with no places, says so
  loudly on the console and in the panel, and refuses to write over the
  file until it is fixed or moved away.
- A change that would make the file larger than it may be (2 MB) is refused
  (422), so medbot never writes a file it would refuse at the next start.
- Each change writes a new file and renames it over the old one: a crash
  leaves the old file or the new one, never half of one.

## The nearest one, by path

`GET /api/places/nearest?kinds=aed&x=&y=` gives the nearest place of those
kinds **by path** on the map, its length and the path. The path is the walk
planner's (`src/medbot/nav/planner.py`), for the robot's body with no extra
margin. The 5 places nearest in a straight line are tried.

- **Which map.** When the map has a space beside it (`spaces/<name>/`), the
  planner uses the space's closed map (`planned_on: "closed"`): the raw scan
  has gaps and loose walls. The closed map has floor from the building plan
  that nobody scanned. When the path crosses it, the answer says so
  (`guessed: true`, `guessed_m`: how many metres), and the panel says
  "crosses floor from the plan, not scanned". Such a path is a guide on the
  plan, not a way the robot has seen. A real walk plans on the scanned map
  only (`nav/walk.py`). Today the closed map is used by the simulated
  Cerber (`twin/`) and by this answer, nowhere else.
- **Off the floor.** A person or a place up to 1 m off the allowed floor (by
  a wall, on a wall) is joined to it by a straight piece. The piece may leave
  the wall the point is in, on either side, but never cross another wall: a
  person in a closet is not joined to the corridor behind its wall. An AED on
  a wall is tried from the floor on each side, and the shorter way is kept.
- **Never in the way of a STOP.** The search is pure Python and takes up to
  a few seconds on a large floor. It runs in a separate process
  (`places.PathWorker`), never on the server's event loop, so `/api/stop` and
  the drive page never wait for it. One question of a kind at a time: while
  one runs, the same question gets the last answer marked `stale: true`, or
  503 when there is none yet. A search gives up after 3 million cells or
  10 s. `tests/test_places_load.py` measures it: 27 searches asked at
  once on a 40 m floor, the event loop late by under 50 ms, a STOP answered
  within 150 ms (seen: 1 ms and 1 ms; with the search in a thread: 152 ms and
  up to 416 ms).
- **No map to plan on**: the answer is a straight line and says so (`by:
  "straight"`).

## In the panel

- The **Places** layer, on by default: a sign for each place in the 3D view
  and the top view. The name shows under the pointer.
- **Add place**: pick the kind, click the map, name it.
- Click a place in the list: the view flies there and the place opens.
  Change its name and note, **Move** it (click the new spot), or **Delete**
  it (asks first).
- A place from the plan or a scan shows "from the plan, not checked" in the
  list. **It is here** (or a move) marks it as checked by the operator.
- With a person tag selected, or else from the robot: "Nearest AED",
  "Nearest Stop the bleed kit" and "Nearest exit", each with its name and
  metres by path. Click a line to draw its path on the floor. In the
  simulation the lines follow Cerber by themselves. With the real robot they
  are asked only on a click (a person tag selected, "Ask again"): a search
  never competes with driving. An older line (the planner was busy) shows
  greyed.
- With none of a kind on the map, the line says "No AED on this map yet: add
  one". It starts "Add place" with that kind.
- The mission log says each change: "Place added", "Place moved", "Place
  checked", "Place removed".

The drive page's small map shows the signs too, read only, with "Hide places".

### Ways out

The **Ways out** layer shows the way out on the floor, as a building's
evacuation plan does, and alive: chevrons of light stream along the ways out
toward the nearest exit by walking, from everywhere on the floor. The switch
is there while the map has at least one place of kind `exit`, and is on at
the start; off, nothing of it is drawn and nothing moves. A way in for
rescuers, stairs and elevators do not count. A picture only: it plans no
walk and moves nothing.

- Worked out in the page, in a worker (`static/panel/evac/`): the map's cells
  on a grid of 0.4 m, plus the floor from the plan when there is one. A grid
  cell with any wall in it is not floor; with a plan floor, any cell that is
  not floor is a wall. Doors of 0.8 m or more pass. This is floor for people,
  not the robot's area with its radius.
- One Dijkstra from all exits at once (8 ways, never across a corner). An
  exit sits on a wall: it starts from the floor cell nearest to it, 2 m at
  most. A start about every 3 m (where the plan's arrows stand): corridors'
  middle lines first, a regular pattern in large rooms, about 1 m from the
  walls where the floor is wide enough. None within 1 m of an exit, none on
  floor no exit can be reached from.
- From each start a flow line runs down its way out (steepest descent on the
  distances, the chain of cells Dijkstra came by) to its exit's door. The
  farthest first; a line that meets one already drawn joins it there, so the
  lines make a tree: branches from the rooms, trunks along the corridors,
  into each exit. Smoothed, never onto a cell that is not floor: no line runs
  through a wall.
- Drawn in one draw call; the lines are made once for each answer of the
  worker, and only a time changes from picture to picture (a shader moves
  the pattern along the metres to the exit). Each pulse is a chevron whose
  tip points at the exit, a bright front and a fading tail. Near an exit the
  pulses run faster and spread apart; where many lines join and near the
  exit, the line is wider and stronger.
- About 30 pictures a second while the layer shows, through the scene's one
  render loop (as the routes' chevrons, `scene/fx/paths.js`); none when it is
  off or the tab is hidden. Reduced motion: the chevrons stand still, still
  pointing at the exits.
- Worked out again when an exit is added, moved or removed, and for each
  floor. With more than one floor only the current floor has it; the Stack
  view's other plates have none.
- Green (#00A651) in the light look, a grey in the ops look (`--evac-arrow`).
- On the made-up demo floor (about 2,700 m² of floor on its grid, three
  exits): about 280 starts, worked out in about 25 ms in the worker. On
  `hall-demo` (two exits): 100 starts, 75 lines, under 10 ms in all.

## The floor from the plan, not scanned

A scan seldom covers a whole building. A space (`spaces/<name>/`, see
`src/medbot/space.py`) can hold a closed map: the scan where it measured,
and elsewhere the floor of the building plan. `<name>.guessed.png` marks the
floor cells nobody scanned. Without them, places taken from the plan (an
exit at the far end) hang in empty space.

- The panel draws those cells as their own layer, **From the plan, not
  scanned**: a flat pale floor with thin 45° lines, in the 3D and top views.
  It never looks like scanned floor, and it has no walls: the plan's walls
  were not measured.
- Under the Layers switches: "Pale: from the building plan, not scanned", and
  once "Scanned: 569 m² of about 2,900 m²". Both numbers come from the two
  pictures: scanned floor cells, and the closed map's floor cells.
- The switch is there, on at the start, only when the space has a guessed
  map. Without one: no layer, no switch.
- Served by `GET /api/map/plan-floor` and `/api/map/plan-floor/cells`
  (`src/medbot/panel/planfloor.py`), behind the same guard.
- Information only. A real walk plans on the scanned map (`nav/walk.py`). The
  closed map is used today by the simulated Cerber (`twin/`) and by the
  nearest place by path (above), nowhere else.

## Rooms: the areas of the floor

`<map stem>.areas.json` beside the map holds the rooms and zones of the
floor as data, made from the building plan (`schema: "medbot.areas/1"`).
Each area has an `id`, `name`, `code` (as "A.14", or empty), `kind`, a
`polygon` in map metres, an optional `label` point, a `note`, a `source`
(`plan`, `operator` or `scan`) and free `facts` (kept and shown as they
are). Kinds: room, meeting room, kitchen, restroom, elevator, stairs,
corridor, open space, library, workshop, office, service desk, entrance,
atrium, zone, other (`KINDS` in `src/medbot/areas.py`: one line each).

- `Areas.load(map_yaml)`: no file is no areas; a bad file stops medbot at the
  start and says what and where. `.at(x, y)`: the area a point is in, the
  smallest when several hold it (a room inside a zone); a point on an edge is
  in. `.named(text)`: by name or code, exact matches first.
- `GET /api/areas` (read only in this version): the areas with `label_at`
  (where the name goes), `area_m2` and `kind_label`, and the kinds.
- The panel's **Rooms** layer, on at the start: each area's outline as a thin
  line on the floor and its name as a label, the code small under it, a small
  sign for a kitchen, restroom, elevator or stairs. Labels thin out: a label
  that would cover a larger area's is hidden, and so is the name of an area
  smaller on the screen than its label.
- Click a label (or a row in **Rooms (N)**, closed at the start, with a
  search box): the area's card opens. Name, code, kind, size, "from the plan,
  not checked", the note, the facts as a table, and the places in it.
- Where things are: a person tag ("Injured person 1 · in Kitchen"), Cerber
  ("at 0.4, 0.0 m · in Hall"), each place ("Exit · in Hall"), and the
  nearest lines ("Nearest exit: Main entrance (Hall), 16 m"). In the
  mission log, events with a point carry `area` (the name), and the line
  ends "· in Kitchen".
- Information only: an area never changes what the robot may do and is never
  an obstacle. Names, notes and facts come from a file: the panel puts them
  in as text, never as HTML.

## Try it

`examples/demo-floor/` is a made-up floor with a plan floor, 45 rooms and six
places (its README says how to start it). Nothing in it is a real building.

## What is not done

- Seen in the laptop browser against the stand-in robot and in tests only.
  Not on Cerber.
- Open from the review of PR #41 (issue #44; fixes in work):
  - The panel's automatic nearest-place searches can delay a STOP. Measured
    on the laptop: medbot's event loop was held up to 0.4 s with one panel
    tab and 1.45 s with three. **Do not drive the real robot with the panel
    open until the fix is merged.**
  - medbot writes a places file and then refuses that file at start.
  - A place put on a wall snaps through the wall.
  - Nearest plans across floor that nobody scanned.
- Leading a person to the nearest exit is another piece of work; it uses
  `Places.nearest` and `/api/places/nearest`.
- The drive page cannot add or change places.
- Areas cannot be edited in the panel yet; the file is made by hand or from
  the plan. The hub's resources do not carry the area name yet.
- The plan floor and the rooms were seen in the laptop browser on a scratch
  copy of a real space only; how well the plan fits the scan is not checked.
