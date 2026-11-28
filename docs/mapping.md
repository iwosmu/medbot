# Mapping: from an iPhone LiDAR scan to the map on the page

The space is scanned with an iPhone. A script turns the scan into a 2D floor
map. medbot shows the map next to the camera.

```
 iPhone LiDAR ──► point cloud (.ply) ──► scripts/scan-to-map.py ──► map.png + map.yaml ──► uv run medbot --map map.yaml
```

## 1. Scan

**With our app (`phone/`), the better way.** The scan is in the same frame
as the phone's pose. Then the phone's dot is on the map with no click.

1. Start, wait for "Tracking well", press **Scan for the map**, walk the place.
2. Press **Save this place**. Do it before the export.
3. Press **Stop scan**, then **Export scan (PLY)**. Copy the file to the laptop.
4. `uv run scripts/scan-to-map.py scans/medbot-scan-<date>.ply`. No options needed.
5. In the app, **Load saved place** before each run. docs/position.md has the rest.

**With another app**, as for the first scan:

- Phone: iPhone 16 Pro Max. App: **3d Scanner App**.
- Walk the space slowly. Point the phone at the lower part of the walls and
  at the floor: the map is made from what is 0.2 to 0.5 m above the floor.
  A wall the phone saw only higher up is not on the map.
- Export the scan as a **point cloud in PLY**.
- Put the file in `scans/` in the repo, or leave it where it is. `scans/`, `maps/`, `*.ply` and `*.pcd`
  are ignored by git: the files are large and they show a real place.

The first scan (2026-11-28, `Untitled_Scan_13_19_42.ply`), as read from the file:

| | |
|---|---|
| Format | PLY, ASCII, header comment "PCL generated" |
| Size | 1.7 GB, 21,662,406 points |
| Each point | x y z, red green blue, nx ny nz, curvature |
| Frame | y is up, metres, the floor at about y = 0 |
| Extent | about 25 × 22 m, 3.2 m floor to ceiling |

Not checked, write them here after the next scan: the app's scan and export
settings, how long the scan took, whether a lower point density is enough.

## 2. Make the map

```bash
uv sync                                         # once: numpy for the script
uv run scripts/scan-to-map.py scans/room.ply    # writes maps/room.png and maps/room.yaml
```

The script prints what it found. Read it: it is the check that the map is
of the right thing. For the first scan:

```
file       Untitled_Scan_13_19_42.ply: PLY ascii, 21,662,406 points, properties: x y z red green blue nx ny nz curvature
bounds     x -10.33 to 14.29, y -0.3908 to 3.591, z -11.07 to 10.74 (file units)
up axis    +y (detected: share of points in the two fullest flat slabs is x 3%, y 39%, z 3%)
units      m (detected: the cloud is 3.333 high in file units, 3.33 m in m)
floor      0.01191 in file units along y (detected: the lower of two flat levels 3.20 m apart; the positive end is taken as up, --up sets it), leaning 0.25 deg, levelled
height     the cloud reaches 3.23 m above the floor
turn       -21.10 deg about up, to put the walls square (detected; --yaw 0 keeps the scan's own x and y)
slice      0.2 to 0.5 m above the floor, 1,110,847 points
map        502 x 461 cells of 0.05 m = 25.10 x 23.05 m
cells      8,310 occupied, 84,575 free (211.4 m2), 138,537 unknown
origin     [-8.200, -12.400, 0]: the map's lower-left corner; map (0, 0) is the scan's own origin
```

That run took 7 to 10 s and 2.4 GB of memory on the laptop. The PNG is 8 kB.

### What the script does

1. **Reads the file.** PLY, ASCII or binary, either byte order. Only the
   points' x, y, z are used (with `--cloud` the colours too, section 5).
   One function per file type (`READERS` in the script): PCD is not read
   yet, and that is the place to add it.
2. **Finds the up axis.** A floor and a ceiling put many points at two
   heights. The axis with the fullest two thin layers is up.
3. **Finds the units.** m, cm or mm: the one that makes the cloud about as
   high as a room.
4. **Finds the floor.** The lowest strong flat level, not the lowest point.
   Then it fits a plane to the floor points, so a scan that leans a little
   is levelled.
5. **Cuts** the cloud between `--z-min` and `--z-max` above the floor (the
   robot's height) and looks at it from above.
6. **Turns** the map so the walls are square to the picture's edges.
7. **Marks each cell** (5 cm by default):
   - **occupied** (black, 0): 3 or more points in the cut;
   - **free** (white, 254): 3 or more floor points and not occupied;
   - **unknown** (grey, 205): the rest. Nobody saw it.

### Options

| Option | Default | What |
|---|---|---|
| `-o, --out` | `maps/<scan name>` | Where to write, without `.png`/`.yaml` |
| `--resolution` | 0.05 | Metres for one cell |
| `--z-min`, `--z-max` | 0.2, 0.5 | The cut, metres above the floor |
| `--up` | detect | `x`, `y`, `z`, `-x`, `-y`, `-z`: the up direction in the file |
| `--units` | detect | `m`, `cm`, `mm`, `in`, `ft` |
| `--floor` | detect | The floor's place along the up axis, in the file's units |
| `--yaw` | detect | Turn the map by this many degrees. `--yaw 0` keeps the scan's own x and y |
| `--min-points` | 3 | Points a cell needs to count |
| `--no-level` | off | Do not correct a leaning floor |
| `--cloud` | off | Also write the point cloud for the 3D panel (section 5) |
| `--cloud-voxel` | 0.03 | With `--cloud`: one point is kept for each cube of this many metres |
| `--ceiling` | 2.2 | With `--cloud`: points at or above this height (metres above the floor) go last in the file |

A higher cut shows more: `--z-max 1.5` puts desks and table tops on the map.
That is the map for a person, not for the robot, which walks under them.

## 3. The files

`maps/room.yaml` is what ROS `map_server` reads:

```yaml
image: room.png
resolution: 0.05            # metres for one pixel
origin: [-8.2, -12.4, 0]    # the map point of the picture's lower-left corner: x, y, yaw
negate: 0
occupied_thresh: 0.65
free_thresh: 0.196
```

The frame is right-handed: x to the right of the picture, y up the picture,
z up from the floor, metres. A pixel at column c, row r (row 0 at the top)
of a picture h rows high is at

```
x = origin_x + c * resolution
y = origin_y + (h - r) * resolution
```

Map (0, 0) is the scan's own origin. The comments at the top of the YAML
file hold what was detected and a 4×4 matrix that takes a point of the scan
to the map: `[x, y, height above the floor, 1] = M @ [scan x, scan y, scan z, 1]`.
Later work needs it to put something seen in the scan's frame on the map.

### A scan from our app: `medbot_place`

The script knows our app's PLY by its header comments:

```
comment medbot phone scan, app 0.1.0, iPhone17,2
comment frame: ARKit world, right-handed, y up along gravity, metres
comment session 3F2504E0-4F89-41D3-9A0C-0305E82C3301
comment saved_place yes: the same frame as poses sent with map relocalized
```

Then it takes up as +y and the units as metres from the header (`--up` and
`--units` still win), and it adds one key to the YAML:

```yaml
medbot_place:
  frame: arkit_world          # the scan's points are in the app's ARKit world frame
  app: "medbot phone scan, app 0.1.0, iPhone17,2"
  saved_place: true           # the header said "saved_place yes": the saved place's frame
  session: "3f2504e0-..."     # the AR session that made the scan
  place: null                 # the saved place's id: the app does not write one yet
  up: "+y"                    # the scan axis that is up
  map_x: "+x"                 # the scan axes that became map x and y, before the turn
  map_y: "-z"
  turn_deg: -21.1             # the turn about up the script made (from +x toward +y)
  metres_per_unit: 1
  matrix:                     # map [x, y, height, 1] = matrix @ [ARKit x, y, z, 1]
    - [0.933, 0.0, 0.360, 0.0]
    - ...
```

- The matrix is the one the points went through. The words are checked
  against it before the file is written. A reader needs only the matrix.
- Levelling a leaning floor changes only the height row. `--yaw` and the
  turn found for square walls are in the matrix.
- `map_server` and medbot's map loader ignore the key. Other scans get no key.
- `saved_place: false`: the scan was exported before "Save this place".
  Its frame was one session's only, so medbot does not place the phone by
  itself on that map.

## 4. The map on the page

```bash
uv run medbot --map maps/room.yaml
```

The map is under the controls, beside the camera. On a phone it is under
the controls too, so STOP stays where it was. Without `--map` the page is
as before. Move the pointer over the map: the line under it shows that
place in metres.

- medbot reads the map once, at the start. After you make the map again,
  start medbot again.
- A map file with a mistake stops medbot at the start, with the reason.
- The picture must be an 8-bit PNG, not interlaced. A `.pgm` map from ROS
  must be converted first.
- `/api/map` gives the page `resolution`, `origin`, `width`, `height` and the
  thresholds. `/api/map/cells` is the map itself: one byte for each cell,
  the top row first, 0 not seen, 1 floor seen, 2 in the way. medbot sorts
  the pixels by the thresholds, as `map_server` does. `/api/map/image` is
  the PNG as it is. All three are behind the same Host/Origin check as the
  other routes.
- The page paints the cells in its own colours. Drawn smaller than the map,
  several cells share one dot, and a wall among them wins. So thin walls
  stay in view, and small things look larger than they are.
- In the page's JavaScript, `window.medbotMap` has `toPixel(x, y)` and
  `toWorld(column, row)`. The robot's and a person's position (#5, #7)
  go on the map through these. The phone's position is drawn this way:
  docs/position.md.

## 5. The point cloud for the 3D panel

The operator panel (`/panel`, `docs/panel/CONTRACTS.md`) shows the space in
3D. The scan itself is too large for a browser: 1.7 GB, 21.7 M points. With
`--cloud` the script also writes the scan thinned to about a million
coloured points, 10 MB, in the map's frame.

```bash
uv run scripts/scan-to-map.py scans/room.ply --cloud    # also maps/room.cloud.json and maps/room.points.bin
uv run medbot --map maps/room.yaml                      # medbot finds the two files beside room.yaml
```

Without `--cloud` nothing changes: the same two files, byte for byte, and
the colours are not even read.

What `--cloud` does:

1. **Reads the colours** with the points: `red green blue` (also `r g b`
   and `diffuse_red …`). A file with no colours gives grey (200) points,
   and the report says so.
2. **Puts each point through the map's matrix**, the one in the YAML's
   comments. So a point of the cloud at (x, y, z) is over the map's cell
   that holds (x, y), and z is its height above the floor. Points outside
   the map's picture are left out.
3. **Keeps one point for each voxel** (a cube of `--cloud-voxel`, 3 cm):
   the mean place and the mean colour of the scan points in it.
4. **Stays under 2,000,000 points**, the panel's budget. A scan that gives
   more gets larger voxels, and the report says which size was used.
5. **Orders the points coarse to fine**, so the viewer draws the start of
   the file and never sorts:

   | Range | Points |
   |---|---|
   | `[0, coarse)` | one for each 0.12 m voxel (4 × the voxel): the fullest 3 cm voxel in it |
   | `[coarse, medium)` | the rest of one for each 0.06 m voxel (2 × the voxel) |
   | `[medium, below_ceiling)` | the other points under `--ceiling` |
   | `[below_ceiling, count)` | the points at or above `--ceiling`: the ceiling, the tops of the walls |

   The first three ranges hold only points under the ceiling. A viewer
   that leaves the ceiling out stops at `below_ceiling`.

The two files:

`room.cloud.json`

```json
{"schema": "medbot.cloud/1", "points": "room.points.bin", "count": 1100532,
 "min": [-7.688, -11.914, -0.397], "max": [16.418, 10.65, 3.574], "voxel": 0.03,
 "ceiling_z": 2.2,
 "ranges": {"coarse": 52329, "medium": 194586, "below_ceiling": 737869},
 "source": "Untitled_Scan_13_19_42.ply"}
```

`points` is the name of the other file, beside this one. `min` and `max`
are the cloud's bounds in metres, rounded outwards to a millimetre.
`ranges` holds where each range ends.

`room.points.bin`, little-endian, no header, 9 bytes for each point:

1. `count` × 3 `uint16`: x, y, z. A value `q` is `min + q / 65535 · (max − min)`
   metres on its axis: steps of 0.4 mm over 25 m.
2. `count` × 3 `uint8`: red, green, blue.

The frame is the map's: x to the right of the picture, y up the picture,
z up from the floor. In three.js, which has y up, map (x, y, z) is
(x, z, −y).

On the first scan, the report's two more lines (the paths made short):

```
cloud      1,100,532 points, one for each 0.03 m voxel; the ranges end at 52,329 (coarse, 0.12 m), 194,586 (medium, 0.06 m), 737,869 (all under 2.2 m), then 362,663 at or above it; 11,853 scan points outside the map left out
wrote      maps/space.cloud.json and maps/space.points.bin (9.9 MB)
```

| | Map only | With `--cloud` |
|---|---|---|
| Time on the laptop | 7.3 s | 10.5 s |
| Memory at the most | 2.4 GB | 3.2 GB |
| Files | PNG 7.6 kB, YAML 1.6 kB | and JSON 0.3 kB, points 9.9 MB |

Things to know about the cloud:

- **The ceiling is told by height only.** A beam or a lowered ceiling under
  `--ceiling` stays in the first three ranges and hides the floor under it
  from above. The first scan has such a layer at about 2.1 to 2.2 m in
  places; `--ceiling 2.05` puts it with the ceiling.
- **Points under the floor are kept.** The first scan has some down to
  0.4 m under it. Reflections in the floor, most likely: not checked.
- **A point is a mean.** It can sit up to a voxel away from the scan's
  points, and its place is rounded to the 0.4 mm steps. So a point near a
  cell's edge may be read back in the next cell.
- **Each run rounds the bounds itself.** Two clouds of the same scan made
  with another cut are not point for point the same: the map's turn
  differs a little (−21.10° and −20.95° on the first scan).

## Limits

- **Which end is up is not detected.** A floor and a ceiling look the same
  to the script. It takes the positive end of the up axis as up, as scan
  files have it. If the map shows the ceiling, give `--up -y`.
- **The up axis can be wrong** in a narrow space whose walls are square to
  the scan's axes and larger than its floor. Give `--up`.
- **Inches and feet are not detected.** Give `--units`.
- **Free means "the phone saw floor here".** The file does not say where
  the phone was, so the script cannot tell empty space from unseen space
  in any other way. Floor under a low thing, or behind something, is unknown.
- **A wall is on the map only where the phone saw it in the cut.** Glass
  and mirrors give no points or wrong ones. On the first scan, parts of
  the corridor walls are missing: free cells there end at unknown cells,
  with no black line. Read such an edge as "not seen", not as "open".
- **Left and right were not checked against the real place.** The script
  keeps the scan's handedness (a test on a generated room checks this).
  Compare one feature that is not symmetric, a door or a corner, with the
  real space before you trust the map for directions.
- **One floor only.** Stairs and a second level are not handled.
- **The position needs a click on maps from other apps.** The map's frame is
  the scan's frame. The phone's frame is tied to it by the operator, with
  "The phone is here" on the page (docs/position.md). A map from our app,
  scanned in a saved place, needs no click.
- **A place saved again makes the map's place frame wrong.** The app has
  one saved place. Saving it again in a new session makes a new frame, and
  nothing in the files tells. Make the scan and the map again after that.
- **Drift is not measured.** Whether a phone scan stays true over a whole
  floor is still open (issue #1). The first scan is one piece, 25 × 22 m.
- **Memory.** The whole cloud is in memory: about 110 bytes for each point,
  150 with `--cloud`.

## Try it without a scan

`scripts/fake-phone.py --write-scan scans/bench-place.ply` writes a scan as
our app exports it, header and all (docs/position.md, "Try it without a
phone").

```bash
uv run python tests/room.py scans/room.ply      # a generated room, as a phone would give it
uv run scripts/scan-to-map.py scans/room.ply
uv run medbot --host 127.0.0.1 --camera rtsp://127.0.0.1:8554/fake --map maps/room.yaml
```

The tests (`tests/test_scan_to_map.py`, `tests/test_map_page.py`) run the
script on this room and check the cells against its known shape. The room's
surfaces each have a colour of their own, and `tests/test_cloud_export.py`
checks the cloud against the room and against the map made from it.
