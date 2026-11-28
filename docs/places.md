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
