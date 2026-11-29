# A made-up demo floor

A floor to see the panel's plan floor and Rooms layers on, from a clean clone
(issue #56). It is **not a real building**: the shapes are invented, every
name is made up, and the scan carries no colour.

What it has, at the scale of a real floor:

- `demo-floor.yaml` + `.png`: the scanned map, about 600 m² of floor seen.
- `demo-floor.closed.yaml` + `.png` and `demo-floor.guessed.png`: the floor
  of about 3,100 m² with the plan's part, so the panel draws the floor from the
  plan, not scanned (docs/places.md).
- `demo-floor.cloud.json` + `.points.bin`: 281,056 points, grey by height.
- `demo-floor.model.json`: walls, the floor outline and the things in the way.
- `demo-floor.areas.json`: 45 rooms and zones with kinds and facts.
- `demo-floor.places.json`: three exits and three elevators.
- `demo-floor.space.json`: the space that ties them together.
- `demo-floor-1.*`: a second floor, Level 1 (map, model, 33 rooms, seven places, space),
  made by `scripts/make-demo-floor-1.py`. Its map has a frame of its own, turned a quarter.
- `demo-floor.floors.json`: the two floors and where Level 1 lies (docs/floors.md). With it
  the panel has a floor switch and the Stack view.

Show it with the stand-in robot:

```sh
uv run medbot --direct-insecure --host 127.0.0.1 --no-video --port 8130 --map examples/demo-floor/demo-floor.yaml
```

Then open http://127.0.0.1:8130/panel. Add `--data-dir <a folder>` to keep
the mission log out of the default folder. A place you add or move is written
to `demo-floor.places.json`: `git checkout examples/demo-floor` puts it back.

It lives in `examples/` and not in `spaces/`: `.gitignore` keeps every
`spaces/` folder out of git, because a real space shows a real place.
