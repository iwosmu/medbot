# Floors: more than one level of a building

The panel shows one floor at a time. A **floors file** beside the map tells it about the
building's other floors. Then the stage gets a floor switch at its right edge, and the
view buttons get **Stack**: every floor one above the other with an exaggerated gap, the
current floor full, the others as quiet ghost plates with their names.

A click on a plate, its name or the switch makes that floor current. The plates slide,
the current floor rides its own plate, and the camera follows (a cut with
prefers-reduced-motion). Thin green lines join stairs and elevators that lie near the same
x, y on two levels next to each other.

It is a viewer and a simulation. medbot **refuses the switch** while the panel shows or
drives the real robot (see "When the floor stays").

## How to add a floor

1. Scan the new floor with the phone. You get its map, for example
   `maps/scan-YYYYMMDD-HHMMSS.yaml` and its `.png` (and `.model.json`, `.cloud.json`,
   `.places.json`, `.areas.json` when you have them). Keep each floor's files in the same
   folder as the first floor's map.
2. Write `<first map stem>.floors.json` beside the map you start medbot with:

   ```json
   {"schema": "medbot.floors/1",
    "floors": [
     {"id": "level-0", "name": "Level 0", "level": 0, "map": "hall.yaml"},
     {"id": "level-1", "name": "Level 1", "level": 1, "map": "scan-YYYYMMDD-HHMMSS.yaml",
      "offset": {"x": 0.0, "y": 0.0, "yaw_deg": 0.0}}
    ]}
   ```

3. Line the floors up: set `offset` so that the new floor lies over the first one. Put a
   stairs or an elevator place on both floors (Places, "Add place"): when the two lines of
   the Stack view stand straight up, the offset is right. Start with `yaw_deg` (the turn,
   in degrees, counter-clockwise), then `x` and `y` in metres.
4. Start medbot with the first floor's map, as before:

   ```sh
   uv run medbot --direct-insecure --host 127.0.0.1 --port 8052 --no-video --map maps/hall.yaml --data-dir <a folder>
   ```

   Open `/panel`, press **Stack**, click the other floor.

## The file

`<map stem>.floors.json`, schema `medbot.floors/1`, in `src/medbot/floors.py`:

| Field | What it is |
|---|---|
| `id` | 1 to 64 letters, digits, `-` or `_`; one for each floor |
| `name` | what the panel shows, e.g. "Level 0"; 60 characters at most |
| `level` | a whole number; one floor to a level; the Stack view orders the floors by it |
| `map` | the floor's map YAML, relative to the floors file |
| `offset` | where the floor's map frame lies in the first floor's frame: a point p of the floor is Rot(`yaw_deg`) p + (`x`, `y`) there. Each part is optional, 0 by default |

Rules: the first floor in the list is the building's frame, so its offset is 0. One floor
is the map the file sits beside. medbot reads every floor's map at the start: a bad floors
file, or a floor whose map cannot be read, stops medbot at the start with a sentence that
says what is wrong. Other top-level keys (`made_from`) are kept.

The floors are the ones beside the map medbot started with. They stay when the panel's map
changes. Start medbot with the first floor's map: a floors file beside another floor's map
is not read after a switch.

## What follows a switch

A switch is `PanelContext.use_map`, as a new map from the phone is. Each of these is the
new floor's at once:

- the map, the cloud, the clean model, the scan's surface, the plan floor;
- the simulated Cerber: a new twin on the new floor, at the start of the floor's space
  (`<map stem>.space.json`) when it has one;
- the tags and the mission log: each floor's map has its own mission, so a tag on Level 0
  does not show on Level 1, and shows again on the way back;
- the places, the nearest-place routes and the rooms (areas).

What does **not** follow a switch yet:

- the phone's pose and the real robot's odometry stay placed on the map medbot started
  with. That is one reason the switch is refused with the real robot;
- a real walk, search or lead plans on the map medbot started with (`--allow-walk`);
- a scan from the phone during the session makes a map that is not one of the floors:
  the switch then shows no floor as current, and a click goes back to a floor;
- the Stack view draws the other floors from their cells (floor and walls), not from their
  clean model; their tags, places and rooms are not drawn.

## When the floor stays

`POST /api/floors/current` answers 409 with the reason, and the switch is greyed out, while
any of these holds (`ctx.real_robot`, set in `app.py`):

- medbot sends to the robot through the watchdog (`--relay`);
- the panel shows the real robot's odometry (`--robot-odom`);
- real walks are allowed (`--allow-walk`);
- a tab drives the real robot (`/ws/drive`), or the robot moves;
- a real walk, search or lead is under way.

To show another floor of the real robot, restart medbot with that floor's `--map`.

## Routes

Behind the same guard as the other panel routes.

| Route | Answer |
|---|---|
| `GET /api/floors` | `{floors: [{id, name, level, offset: {x, y, yaw_deg}, current, map: {name, display_name, resolution, origin, width, height, cells}, map_file}], current: id \| null, switch: {allowed, why}, joins: [{kind, name, a: {floor, x, y}, b: {floor, x, y}}]}`. With no floors file: `floors: []` and the panel shows nothing new |
| `POST /api/floors/current` | `{"id": "level-1"}`: that floor becomes the panel's map; the same answer as GET. 400 without an id, 404 for an unknown floor, 409 with the real robot |
| `GET /api/floors/{id}/cells` | gzip, one byte for each cell of that floor's map, as `/api/map/cells` |

`joins`: places of kind `stairs` or `elevator` on two levels next to each other, each paired
with the nearest one of its kind within 2 m, in the building's frame. The mission log gets
`map.changed` with `from: "floor"`, `floor` and `floor_name`, in the new floor's log.

## The example

`examples/demo-floor/` has a made-up building with two floors: `demo-floor.yaml` (Level 0)
and `demo-floor-1.yaml` (Level 1, made by `scripts/make-demo-floor-1.py`). Level 1's map has
a frame of its own, turned a quarter and moved, as a second scan would; its offset puts it
back. Its three elevators lie over Level 0's, so the Stack view joins them.

```sh
uv run medbot --direct-insecure --host 127.0.0.1 --no-video --port 8130 --map examples/demo-floor/demo-floor.yaml --data-dir <a folder>
```
