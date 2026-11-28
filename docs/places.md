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
- No file: no places. A bad file stops medbot at the start and says what is
  wrong and where.
- Each change writes a new file and renames it over the old one: a crash
  leaves the old file or the new one, never half of one.

## The nearest one, by path

`GET /api/places/nearest?kinds=aed&x=&y=` gives the nearest place of those
kinds **by path** on the map, its length and the path. The path is the walk
planner's (`src/medbot/nav/planner.py`), for the robot's body with no extra
margin: a way the robot can lead a person along. When the map has a space
beside it (`spaces/<name>/`), the planner uses the space's closed map; the
raw scan has gaps and loose walls. A person or a place up to 1 m off the
allowed floor (by a wall, on a wall) is joined to it by a straight piece.
With no map to plan on, the answer is a straight line and says so (`by:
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
  metres by path. Click a line to draw its path on the floor.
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
