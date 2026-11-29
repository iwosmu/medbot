# Mapping: from an iPhone LiDAR scan to the map on the page

The space is scanned with an iPhone. A script turns the scan into a 2D floor
map. medbot shows the map next to the camera.

```
 iPhone LiDAR ──► point cloud (.ply) ──► scripts/scan-to-map.py ──► map.png + map.yaml ──► uv run medbot --direct-insecure --map map.yaml
```

## 1. Scan

**With our app (`phone/`), the better way.** The scan is in the same frame
as the phone's pose. Then the phone's dot is on the map with no click.

The screen shows the steps **1 Connect, 2 Place, 3 Scan, 4 Send** and one
big button for the next one. A line at the top says what the app is doing
and, when something is wrong, what to do.

1. **Connect.** The app tries, at the same time, the address in the box, the
   addresses that answered before, the laptop's addresses over the cable
   (the phone's Personal Hotspot, `172.20.10.2` to `.14`), and a medbot
   that announces itself (`medbot ... --phone-pose 47800 --phone-pose-from 100.64.0.0/10,169.254.0.0/16,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16 --phone-scan 47801
   --announce`, which also works over the bare USB cable). The first that
   answers wins. With a saved place it starts in it.
2. **Place.** Wait until it has found the saved place, or press **Save this
   place** in the room where you start.
3. **Scan.** Read the card below, press **Start scan**, walk the floor. A map
   from above shows what is seen so far, with the floor area, the time, the
   mesh blocks and the points. Warnings say when to slow down, turn slower,
   switch the lights on or aim at a wall with detail.
4. **Stop scan**, then **Send scan to laptop**. Stop scan saves the place
   again, so the saved place covers the whole scan. medbot, started with
   `--phone-scan`, makes the map and the page shows it with no restart:
   section 4, "One button". With the USB cable in and medbot started with
   `--announce`, the scan goes over the cable by itself; when nothing takes
   it, the app says "Plug in the cable and press Send again".

**A scan is never lost.** It is written to the phone every 5 s and at every
stop. Connect, Stop, a new origin and closing the app do not throw it away.
**Saved scans on this phone** lists every scan: send it again (to another
laptop, as often as needed), share the PLY, or delete it (with a confirm).
**Clear scan** begins a new, empty scan and keeps the old one unless you
choose to delete it. A scan in a saved place goes on when a later session
finds that place again. A failed send says what failed and keeps the scan.

By hand instead: **Share** a saved scan (AirDrop, Files), then
`uv run scripts/scan-to-map.py scans/medbot-scan-<date>.ply`. No options needed.

### How to scan a floor well

The app shows this card before a scan starts (`ScanTips` in
`phone/MedbotPhone/App/ContentView.swift`; keep the two the same).

1. Begin in the room where the place is saved; end there too, after a loop.
2. Walk slowly, half your normal pace, and turn slowly.
3. Hold the phone at chest height. At each wall, tilt it up once to the top of the wall, then back down to the floor.
4. Go through each door slowly and straight; look back into the room from the door.
5. Glass and mirrors fool the depth sensor: walk past them, do not scan into them.
6. Lights on. Aim at walls with things on them, not at blank walls.
7. Follow the amber marks on the map: each is an open edge, where the scan stops. Go there until it goes. Stop only when the map says the floor is closed.
8. One scan holds a floor of about 4,000 m²; when it is full, Start a new scan here: Send joins them.

**Scan guide.** While a scan is on, the map on the right says where to scan
more (`ScanGuide` in `phone/MedbotPhone/Scan/ScanGuide.swift`). It needs no
laptop.

- **Open edge** (amber line with a dot): floor the walker can reach that
  touches cells nobody has seen, with no wall between. The nearest one is
  bigger and shows its distance along the floor seen ("7 m"). An arrow at the
  phone's dot points along the way there, 1.5 m on, so it leads round
  corners. Walk there and look: the cells fill and the mark goes by itself.
- **Small gap** (faint amber, no dot): an open edge shorter than 0.8 m and
  at least 2 cells (0.4 m) long, such as a narrow door or a gap between
  posts. The guide does not lead to it, but the floor is not called closed
  while one is left. A single cell alone is not counted.
- **Wall end**: a wall line that stops with not-seen cells beyond it. It
  joins the open edge beside it.
- **The line of words**, one of: "Scan more: 6 open edges. Nearest: 7 m, to
  your left." (with "And 2 small gaps under 0.8 m." when there are some) /
  "3 small gaps left (under 0.8 m). Look into them or press Stop scan." /
  "No open edge left: this floor is closed. Press Stop scan." When the walls
  near the phone are seen only low, "Walls here are only seen low: tilt up."
  follows the edge words; it never hides them.
- **I cannot go there** (a locked door, a glass wall) shows only when the
  line names an edge. The nearest edge turns grey and the guide moves to the
  next. Skipped edges are saved in the scan's facts (`skipped` in
  `<id>.json`) and shown grey, and not asked for again, in later scans of the
  same saved place.
- **The phone's position** goes to the guide only while tracking is normal
  and the saved place is not being looked for; before the place is found the
  position is in another frame.

**Go on from the saved scans of this place.** When a scan is on in a saved
place that the phone has found again ("map relocalized"), and saved scans of
that place are on the phone, the app reads their points from the disk on a
background task, about 4 MB at a time, never a whole file in memory. It adds
what they saw to the scan in hand's coverage. The line says "Reading the
earlier scan: 40 %". Then the guide runs on the old and the new scans
together, at once: the first screen after the read shows the arrow and the
distance to the nearest open edge of the old scan. The new scan goes on from
the newest saved scan of the place (`follows`), so **Send** joins them into
one map. **Saved scans on this phone** also has **Go on from this scan** on
each scan of a saved place; it is off, with one line why, while that place
is not loaded and found. While the phone looks for the saved place, the line
says "The phone has not found the saved place yet: walk to where you saved
it and look around." Nothing is read then: frames are never mixed.

Old scans (2 cm cubes, before 2026-11-28) and new ones (4 cm cubes) read
back to the same cells as the collector made (`tests/test_phone_guide.py`).
The laptop joins a 2 cm scan and a 4 cm scan into one cloud. The joined
PLY's header names one cube size, the app's current 4 cm, so
`scan-to-map.py` asks one point for a floor cell in the 2 cm part too. That
is a little looser there, and it is not a blocker.

The rules, on the 20 cm cells of the map:

| Rule | Value | Status |
|---|---|---|
| A cell is floor | a point under floor + 0.25 m, none from 0.5 to 1.8 m | as the map (Coverage) |
| A cell is a wall | a point from floor + 0.5 to 1.8 m | ceiling points above 1.8 m make no wall |
| A cell is a thing | points only from floor + 0.25 to 0.5 m (a low box) | stops edges, as a wall does |
| Floor the walker can reach | joined over floor cells from where the phone has been | floor seen through glass beyond a wall line is not reachable: no edge there |
| Shortest edge led to | 0.8 m | ASSUMED |
| Small gap | 0.4 to 0.8 m (2 cells or more) | ASSUMED |
| A hole counted as seen | under 0.5 m², seen cells all round | ASSUMED |
| Long edges cut in pieces of | about 3 m | ASSUMED |
| "Walls seen low" | more than half the wall cells within 3 m that face the floor reached and have nothing seen behind them end under 2 m | ASSUMED |
| "Closed" | no open edge and no small gap (skipped ones not counted), at least 4 m² of floor reached, walls not "seen low" | |

What counts as closed: floor bounded all round by walls and things, with no
gap of 0.4 m or more. A doorway into a room nobody entered stays an open
edge (0.8 m or wider) or a small gap (0.4 to 0.8 m) until the room is
scanned or the edge is skipped. A gap of one cell (0.2 m) does not count. A
wall seen only below 0.5 m counts as floor, so its far side shows as an open
edge: tilt up there.

Cost, measured on the laptop only (`phone/Tests/GuideSample`); nothing of
it is measured on the phone yet:

- The guide: at most once a second, on a background task, one at a time (a
  second that comes while one runs is skipped). A floor of 44 × 55 m (about
  62,000 cells): 1.5 ms built optimised, 50 ms built for debugging (the build
  that goes on the phone now). The state log line says
  `guide=<open>open/<skipped>skipped/<ms>ms` each second.
- What the scan pays: once a second the app takes a copy of the coverage for
  the map and the guide. The next point the collector adds then copies the
  cell table, on the AR queue, under the collector's lock. A floor of
  4,000 m² is about 100,000 floor cells; a chain of scans keeps all of its
  cells. For 240,000 cells the copy took 1.6 ms on the laptop.
- Reading saved scans: 6 M points (72 MB) in 0.23 s built optimised, 1.9 s
  built for debugging; peak memory 33 MB for the read alone (240,000 cells).
  Adding them to the scan in hand: 17 ms optimised, 39 ms for debugging.

These tests need macOS and swiftc; CI on Linux skips them.

A scan that goes on from a full one (Start a new scan here) keeps the full
one's coverage and its skipped edges, so the guide does not ask again for
the floor the full scan has. "Floor seen" then counts the scans joined, and
Saved scans says so ("m² of floor with the scans it goes on from").

**What one scan holds.** One point in each 4 cm cube, at most 8 M points
(about 96 MB): a floor of about 4,000 m², or about 3,000 m² when it is all
narrow corridors with high walls. Measured: the second floor scan of
2026-11-28 reached the old cap (6 M points in 2 cm cubes) at 872 m²; thinned
to 4 cm cubes it keeps 29 % of its points (1.74 M), so 8 M points hold
about 872 × 8 / 1.74 ≈ 4,000 m². A generated corridor ring 2 m wide with
2.6 m walls filled 8 M points at 3,061 m². Until 2026-11-28 the app kept a
point in each 2 cm cube and stopped at 6 M points, about 800 m²: the
whole-floor walk ran full after 448 s and lost its end.

**When a scan is full** a red bar across the whole screen says "This scan
is full. Press Stop scan, then Start a new scan here: the two are joined",
and the phone gives an error haptic. At 85 % an amber bar and a warning
haptic say it first. After Stop scan the big button is **Start a new scan
here**: the full scan stays saved, and the new one goes on from it in the
same saved place (it keeps the full one's id, `follows`). **Send** then
sends the new scan and every full scan before it as one map (up to 300 MB:
three full scans).

**4 cm cubes give the same map and model** (2026-11-28, the two real floor
scans thinned from 2 cm to 4 cm, `scan-to-map.py` with `--yaw` fixed, then
`scan-to-model.py`):

| | 2 cm (old) | 4 cm (now) |
|---|---|---|
| 2206 scan, points | 6,000,000 | 1,742,802 |
| map: wall cells | 17,321 | 14,044 (99.0 % of the 2 cm wall cells have one within 5 cm) |
| map: free floor | 569 m² | 614 m² (97 % of the 2 cm free cells are free) |
| model: walls | 137, 164 m | 139, 173 m |
| model: floor | 734 m² | 775 m² |
| scan-to-model memory | 1.18 GB | 0.71 GB |
| 2146 scan, model walls | 50, 63 m | 49, 65 m |

A floor is one layer of points: a 5 cm cell holds about 6 of them at 2 cm
and 1.5 at 4 cm. So `scan-to-map.py` reads the cube from the scan's header
("at most one in each 0.04 m cube") and lets a floor cell count with 1 point
in cubes over 2 cm; a wall cell (the 0.2 to 0.5 m slice, several layers)
still needs 3. Without that, the 4 cm floor would lose 43 % of its free
cells. Older scans (2 cm) are read as before.

Why tip 3 tilts up: the clean 3D model needs the walls seen to 2 m or more,
or the walls come out low. Section 7, "How to scan so the model comes out
well".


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
of the right thing.

The script reads a regular file only (not a device or a pipe), at most
8 GB, and a binary PLY whose header promises more points than the file
holds is refused before any memory is set aside. A cloud more than 2 km
tall is refused before the floor search: check `--units`, or give
`--floor`. The PNG's file name goes into the YAML through the YAML
library, quoted when it needs to be, so a name cannot add a key.
medbot reads the picture only from the YAML file's folder or a folder
below it; a map inside `maps/` may also name a picture elsewhere in
`maps/`. An absolute path, `..` out of that folder, or a link that
points out is refused, and so is anything but a regular file.

For the first scan:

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
   is levelled. On large scans where ARKit drifts vertically in a loop (not
   one flat plane), it also tracks a smooth local floor surface on 1 m tiles
   from the global floor along gentle slopes (at most 9 cm per 1 m tile,
   about 5°). Steps, curbs, stairs, benches, tables and cabinets jump faster
   than that and stay obstacles. In double-pass loop-closure overlap zones,
   both smoothly connected floor sheets are tracked so the return pass does
   not turn walkable floor black. The 4×4 matrix in `medbot_place` stays the
   exact rigid + plane transform, so saved-place alignment never shifts.
5. **Cuts** the cloud between `--z-min` and `--z-max` above the local floor
   (the robot's height) and looks at it from above.
6. **Turns** the map so the walls are square to the picture's edges.
7. **Marks each cell** (5 cm by default):
   - **occupied** (black, 0): 3 or more points in the cut;
   - **free** (white, 254): 3 or more floor points (1 on 4 cm app scans) and not occupied;
   - **unknown** (grey, 205): the rest. Nobody saw it.
8. **Cleans noise safely** (disable with `--no-smooth`):
   - removes isolated low-support occupied specks (at most 0.02 m², strictly
     surrounded by free floor, total slice points at most `2 × --min-points`)
     so stray points do not block A* planning; real walls, glass frames,
     posts and table legs have higher support or touch unknown and stay occupied;
   - fills tiny unknown floor pinholes (at most 0.04 m², strictly surrounded
     by free floor, no occupied neighbours);
   - trims ragged 1-cell free whiskers protruding into unknown (at least 3
     unknown 4-neighbours and 6 unknown 8-neighbours, no occupied neighbours)
     and tiny detached free puddles under 0.25 m²; occupied cells, walls and
     doorways are never eroded.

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
| `--no-level` | off | Do not correct a leaning or drifting floor |
| `--no-local-floor` | off | Disable local floor surface tracking (use only the global floor plane) |
| `--no-smooth` | off | Disable isolated speck, pinhole and fringe cleaning |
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
uv run medbot --direct-insecure --map maps/room.yaml
```

The map is under the controls, beside the camera. On a phone it is under
the controls too, so STOP stays where it was. Without `--map` the page is
as before. Move the pointer over the map: the line under it shows that
place in metres.

- medbot reads the `--map` map once, at the start. After you make the map
  again by hand, start medbot again. A map made from a scan the app sends
  (below) needs no restart, on this page or on the panel.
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

### One button: the scan from the app to the page

```bash
uv run medbot --direct-insecure --map maps/old.yaml --phone-pose 47800 --phone-pose-from 100.64.0.0/10,169.254.0.0/16,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16 --phone-scan 47801   # --map is optional
```

In the app: **Stop scan**, then **Send scan to laptop**. The app sends the
same PLY file that Export writes to medbot's scan port: the pose port + 1
(the launch argument `-scanPort` sets another, and an announced medbot says
its own). Under the button it shows the way it uses ("Sending over the
cable (169.254.x.x)"), the progress, then "Map made: 14.5 × 12.2 m", or the
laptop's reason for a refusal. The scan stays on the phone; send it again or
export it.

**Which way the scan goes.** At each press of Send the app looks for the
laptop again (a replug gives the laptop a new address on the cable) and tries
every way it finds, one after another, 3 s each to connect:

1. **the cable**: the laptop's addresses on the USB cable that medbot
   `--announce` says in its announcement (`cable=`, renewed within 2 s of a
   replug), and medbot's announcement resolved on the phone's cable
   interface;
2. **the wifi**: the announcement resolved on the wifi, the address that
   answers the poses, the address in the box;
3. **Tailscale**: the laptop's Tailscale address (announced as `tail=`, or
   typed or used before), only when the phone itself is in the tailnet.

medbot takes a scan only from an address that sends it poses. So the app
first opens a pose link on each way not heard yet and gives the best one up
to 3 s to be heard. When no way takes the scan, the first line says what to
do: "Not sent. Plug in the cable and press Send again." (or, when the cable
was tried: check that medbot runs with `--phone-scan`, plug the cable in
again). The lines under it say what each way answered.

Why (2026-11-28, the first floor scan): on a guest wifi that passes UDP but
drops TCP between its clients, the poses arrived and the scan did not: "no
answer while connecting" on the wifi, and "Host is down" on a link-local
address remembered from an earlier plug-in. The app had never tried the
cable's current address. It no longer remembers link-local addresses.

medbot then, off the request path:

1. writes the file as `<data dir>/scans/scan-<time>.ply` (medbot chooses the
   name);
2. runs `scripts/scan-to-map.py <scan> --cloud -o maps/scan-<time>`
   (`maps/` under the folder medbot runs in), and makes that map the
   **current map**, version 1, 2, 3, ...;
3. puts the phone on it from its `medbot_place`, when the scan was made in a
   saved place; an operator's "The phone is here" from the old map is
   dropped;
4. answers the phone ("done" and the size);
5. then runs `scripts/scan-to-model.py <scan> --map maps/scan-<time>.yaml`:
   the clean model beside the map (section 7). The phone does not wait for
   it.

The drive page asks `/api/scan` every 2 s. When the current map's version
changes, it fetches the new cells (`/api/scan/map/cells`) and draws the new
map in place of the old one, with no reload: the phone's marker and the
robot's (robot.js) go on through `window.medbotMap`, which keeps its object
and gets the new numbers. A page opened later shows the newest map.

**The panel takes the new map by itself too, and then its clean model.**
No reload, no restart, no option. When the map is made, medbot makes it the
panel's map (`PanelContext.use_map`): `/api/map`, its cells and picture,
the cloud, the mesh and the model routes all answer for the new map, and a
new twin stands on it (its grid, mask, planner and signal model are built
anew, in 0.07 s on a 66 x 27 m map). An open panel hears `{"t":"map"}` on
`/ws/twin`, loads the new map and its points, and says "New map from the
phone". When the model is made a moment later, it hears `{"t":"model"}` and
draws the clean model in place of the points. A tab whose socket was closed
meanwhile catches up from the versions in its next `hello`. The mission log
writes `map.changed`.

What does not change with the map:

- **Incidents and the mission log** stay in the folder of the map medbot
  started with (or of "no map"). Tags placed before the scan keep their
  places. With a scan made in the saved place, the new map has the same
  frame and they stand right; with a scan made without it they may not.
- **A walk of the twin under way stops** ("a new map came"): its path was
  on the old map. The new twin starts where a twin starts on the new map.
- **A real walk (`--allow-walk`) still plans on the map medbot started
  with**, and refuses after a scan (docs/autonomy.md, "One map"). On
  purpose: the real robot should not walk on a map that nobody has looked
  at yet. Restart medbot with `--map` of the new map to walk on it.

Seen in the browser (2026-11-28, medbot on 127.0.0.1 with no `--map`, the
panel open, scans sent as the app sends them): the generated floor (27 MB)
was the clean model in the panel 1.4 s after the send; then the same floor
seen low, and then the first real app scan, each in place of the one
before, with the low-scan sentence over the view.

**Not the solid mesh** (section 6): `scripts/scan-to-mesh.py` needs the
points' normals, which the app's PLY does not have, and open3d, which is
not in medbot's environment.

`/api/scan` (behind the same Host/Origin check as every route):

| key | |
|---|---|
| `listening` | the TCP address |
| `state` | `idle`, `receiving`, `checking`, `making` (the map), `modelling` (the clean model) |
| `received`, `of` | bytes so far, while receiving |
| `last` | the last upload's end: `done` with `map` and `model`, `failed` or `refused` with `why` |
| `map` | the current map's facts as `/api/map` gives them, plus `version`; `null` before the first |

**What medbot takes, and what it refuses.** The port is open to the
network, so the listener (`src/medbot/phonescan.py`) trusts nothing:

- Only from an address that sent a valid pose in the last 5 s, and only
  for the session that address sends now and medbot follows (`--phone-pose`
  is needed). Anyone else gets a refusal and nothing more.
- One upload at a time, from the first byte to the end of the model.
- At most 300 MB, counted while reading; the header within 10 s, no pause
  over 20 s, the whole upload within 15 minutes, each script within 300 s.
- The file is checked before anything reads it: the app's own format only
  (binary little-endian, float x y z, the app's header comment, the length
  the header says, finite points within 1 km). A file that fails is
  deleted. Nothing in it is run.

The wire, "medbot phone scan v1", is in phone/README.md.

Timings, laptop only (`tests/room.py`'s generated room as the fake phone
sends it, 362,364 points, 4.3 MB, over 127.0.0.1): received and checked in
0.01 s, map made 0.17 s later, the page showed it 1.7 s after that (it asks
every 2 s).

With the real phone (2026-11-28, iPhone 16 Pro Max on the robot's wifi, a
45 s scan of a small area, saved place first): 552,462 points, 6.6 MB.
From the press to "received" 3.96 s (about 13 Mbit/s), map made 0.31 s
later, "Map made: 9.3 × 13.6 m" on the phone 4.27 s after the press, the
drive page showed the new map 1.8 s after that, with no reload, and the
phone's marker was "placed by itself from the saved place" at once. The
clean model failed on that scan ("no wall found": the area had no wall
the scan saw up to 2 m); the map was not affected. Since then a scan that
low gets a model all the same (section 7, "A scan that does not reach 2 m").

## 5. The point cloud for the 3D panel

The operator panel (`/panel`, `docs/panel/CONTRACTS.md`) shows the space in
3D. The scan itself is too large for a browser: 1.7 GB, 21.7 M points. With
`--cloud` the script also writes the scan thinned to about a million
coloured points, 10 MB, in the map's frame.

```bash
uv run scripts/scan-to-map.py scans/room.ply --cloud    # also maps/room.cloud.json and maps/room.points.bin
uv run medbot --direct-insecure --map maps/room.yaml                      # medbot finds the two files beside room.yaml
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

## 6. The solid model for the 3D panel

A cloud of points reads as a place only to someone who knows point clouds.
`scripts/scan-to-mesh.py` closes the scan's points into surfaces, and the
panel then shows the space as a solid, lit model: walls, tables and the
real floor. The point cloud stays one click away (Model / Points, at the
top right of the 3D view).

```bash
uv run scripts/scan-to-map.py scans/room.ply --cloud               # first the map (and the cloud)
uv run scripts/scan-to-mesh.py scans/room.ply --map maps/room.yaml # then maps/room.mesh.glb and maps/room.mesh.json
uv run medbot --direct-insecure --map maps/room.yaml                                 # medbot finds the two files beside room.yaml
```

The script's tools (`open3d`, `scipy`, `trimesh`) are named at its own top,
so `uv run` fetches them for the script alone. medbot does not need them
and `pyproject.toml` does not name them. The first run downloads about
150 MB; that one needs the internet, medbot does not.

A map with no `.mesh.json` beside it works as before: the panel draws the
point cloud, or the blocks.

What the script does:

1. **Reads the points with their normals and colours.** The normals
   (`nx ny nz`) must be in the file: 3d Scanner App's PLY has them. A file
   without them is refused, with that reason.
2. **Puts everything through the map's matrix**, read from the comments of
   `room.yaml`. So the model stands exactly where the map, the cloud, the
   path and the robot are: metres, z up, the floor at z = 0. Points outside
   the map's picture are left out.
3. **Thins the scan** to one point for each 1.5 cm cube (`--voxel`): the
   mean place, normal and colour.
4. **Makes one surface** that fits the points and their normals (Poisson
   reconstruction, `--depth 10`: cells of 2.5 cm in a 25 m space).
5. **Cuts away what the solver made up.** Poisson closes every hole with a
   smooth guess. A vertex with no scan point within 2.5 voxels (`--trim`)
   is such a guess, and so are pieces of fewer than 200 triangles.
6. **Darkens the corners** (ambient occlusion): for each vertex, 24 rays
   into the half-space in front of it, 0.6 m long; the share that hits
   something near is stored with the vertex. The viewer uses it to give
   the surfaces a shape. `--no-occlusion` leaves it out.
7. **Puts the triangles under the ceiling first** (`--ceiling`, by default
   the cloud's `ceiling_z`), so the viewer leaves the ceiling out by
   drawing the start of the file, as it does for the cloud.

The two files:

`room.mesh.json`

```json
{"schema": "medbot.mesh/1", "mesh": "room.mesh.glb", "bytes": 67740204,
 "vertices": 1570926, "triangles": 3026680,
 "min": [-7.724, -11.818, -0.237], "max": [16.434, 11.032, 3.571],
 "ceiling_z": 2.05, "colours": "vertex", "source": "Untitled_Scan_13_19_42.ply",
 "ranges": {"below_ceiling": 5780142}}
```

`mesh` is the name of the other file, beside this one, and `bytes` its
size: medbot refuses two files that are not from the same run. `min` and
`max` are the model's bounds in the map's frame, metres. `ranges.below_ceiling`
is how many indices (three for each triangle) lie under `ceiling_z`; it is
left out when the model has several parts. `colours` is `vertex` or
`picture`.

`room.mesh.glb` is binary glTF 2.0, so any glTF viewer opens it (Blender,
Quick Look). What is in it:

- **The frame is glTF's:** y up, metres. Map (x, y, z) is written as
  (x, z, −y). That is three.js's frame too, so the panel draws the file as
  it is.
- **Places** as whole numbers 0 to 65535 over the model's largest side,
  with the node's `scale` and `translation` (`KHR_mesh_quantization`):
  0.4 mm steps over 25 m. One scale for the three axes.
- **Normals** as bytes, **colours** (`COLOR_0`) as 16-bit linear light, as
  glTF wants them, and beside each colour the corner shade as `_AO`, 0
  closed to 1 open.
- With `--textured`: the texture coordinates and the picture, inside the file.

medbot serves the two files behind the same guard as the map:
`GET /api/map/mesh` gives the JSON (`{"mesh": null}` when there is none),
`GET /api/map/mesh.glb` the bytes. A wrong file stops medbot at the start
and says what is wrong. The panel's own reader (`static/panel/scene/glb.js`)
reads what this script writes; it does not read compressed glTF (Draco,
meshopt) or files with their parts outside.

On the first scan (the paths made short):

```
file       Untitled_Scan_13_19_42.ply: PLY ascii, 21,662,406 points (7.2 s)
points     21,660,986 of 21,662,406 with a normal, inside the map; one for each 0.015 m cube: 3,989,199 (5.2 s)
surface    Poisson at depth 10: 3,798,414 triangles; 728,285 cut away farther than 0.0375 m from every point, 43,449 in pieces under 200 triangles; 3,026,680 left (31.2 s)
corners    ambient occlusion for each vertex: 24 rays, 0.6 m; the mean is 0.90 of open (2.8 s)
model      1,570,926 vertices, 3,026,680 triangles: 1,926,714 under 2.05 m, then 1,099,966 at or above it
wrote      maps/space.mesh.json and maps/space.mesh.glb (67.7 MB), 47 s in all
```

In the panel, on the laptop (Apple M4 Pro, headless Chromium, 2560 × 1600
pixels): the point cloud is shown first, 0.1 s after the page is opened,
and the model takes its place at 0.3 to 0.9 s. All 1201 frames of a 10 s
orbit come in under 16.7 ms (median 8.3 ms: the screen's own 120 a
second); one picture of the model takes the graphics card 1.9 ms.
`static/panel/scene/perf.html?real=1` measures it.

How the panel draws it:

- **The scan's own colours**, with the corners darkened and a soft light
  from above. The scan's floor is pressed flat, and the walkable area lies
  over it as a light green.
- **Colour off** (the menu's layer) gives the same surfaces in one pale
  tone: a clay model of the place.
- **A surface seen from behind** (a wall from outside the room) is drawn
  paler: the scan saw one side only.
- **Ceiling off** cuts the model at `ceiling_z`, cleanly.
- Clicks and tag drops are still plane math on z = 0. Nothing is tested
  against the model.

### A textured mesh from the scanner app

```bash
uv run scripts/scan-to-mesh.py --textured export.glb --map maps/room.yaml   # or export.obj, with its .mtl and pictures beside it
```

The scanner app can also export its own mesh with photo textures, which is
sharper than colours on vertices. `--textured` takes such a file, puts it
through the same matrix and writes the same two files, pictures kept. The
file must be in the scan's own frame: exported from the same scan as the
PLY the map was made from, and not moved or scaled on the way.

**This path is not tried on a real export: we do not have one yet.** It was
run on a made-up textured piece (as GLB and as OBJ), which came out at the
right place, the right way round, with its picture. A real export may be
split into many parts or have large pictures; the panel takes 256 MB at
the most.

Things to know about the model:

- **It is as sharp as the scan.** The colours sit on the vertices, about
  2.5 cm apart: a poster is a blur, a face is a smudge. `--depth 11` halves
  that, takes about four times as long (two minutes for the surface) and gives 12.6 M triangles (279 MB,
  over the panel's limit): add `--triangles 4000000`. On the first scan it
  looked only a little sharper.
- **People and things that moved are in it**, as the phone saw them. The
  first scan has people at desks. It shows a real place: keep the files out
  of git, as the scan.
- **Holes are honest.** Where the phone saw nothing (under desks, behind
  things) the model has a hole and the stage shows through.
- **Glass and mirrors** give wrong surfaces, as they give wrong points.
- **One thread.** With more, open3d's Poisson (0.20) stopped on the first
  scan with "Failed to close loop". So the surface takes half a minute.
- **Memory:** 8.2 GB at the most on the first scan (12 GB with `--depth 11`).

## 7. The clean model for the 3D panel

The scan, even as surfaces, looks like a scan: ragged edges, blobs, the
colours of a photo. `scripts/scan-to-model.py` reads the building out of
it and writes it down clean: straight walls with a thickness, the floor as
polygons with straight edges, and low solids where things stand in the
way. The panel builds an architect's white model from that, and shows it
first. The scan itself stays one click away, as a surface and as points
(Model / Scan / Points, at the top right of the 3D view).

```bash
uv run scripts/scan-to-map.py scans/room.ply --cloud                # first the map
uv run scripts/scan-to-model.py scans/room.ply --map maps/room.yaml # then maps/room.model.json
uv run medbot --direct-insecure --map maps/room.yaml                                  # medbot finds it beside room.yaml
```

The script needs `numpy` and `opencv-python-headless`, named at its own
top. Both are in this repo's environment already, so the tests run it. A
map with no `.model.json` beside it works as before. Add
`--picture over.png` to see what it read, drawn over the map: the floor
blue, things orange, walls red, screens purple. Add `--compare both.png`
to see the scan from above beside the model from above, at one scale.

### What comes from where

The twin plans on the map's cells, and the model must not say anything
else. So only the walls are read anew from the scan. The floor and the
things are the map's own cells, redrawn.

**Walls, from the scan.**

1. The points go through the map's matrix (the comments of `room.yaml`).
   On large scans with non-planar vertical drift, the script subtracts the
   same smooth local floor offset as `scan-to-map.py` (`--no-local-floor`
   disables it), so scan reach, wall tops and thing heights stay true to the
   local floor. The points are then sorted into the map's cells and into
   steps of 10 cm of height.
   Only how upright a surface is, is taken from the normals (`nx ny nz`):
   a floor, a table top and the ceiling are no walls. A file without
   normals works too; every point then counts as upright.
2. A cell holds an **upright surface** when nearly every step from 0.9 m to
   1.9 m has it, looked at over the cell and the eight around it (a wall
   that leans by a few centimetres is in one cell lower down and in the
   next higher up). Not from the floor: a wall behind a desk is seen above
   it only. It is **tall** when it goes on above 2 m (`--wall-top`).
   People, cabinets and open door leaves end under that; walls do not. A
   wall behind shelves, seen from 1.5 m up only, counts too.
3. **Lines** are fitted to the cells' points: the line with the most cells
   on it first, its cells taken away, then the next (a Hough transform, in
   which each cell votes only for lines that run as the cells around it
   do: those within 0.14 m, else those within 0.3 m. The wider look finds
   the way of a thin wall seen from both sides, whose two faces fill a
   band two or three cells wide). A line within a few degrees of the map's axes is put on the axis:
   the map's matrix has put the walls square. A line that stays oblique is
   kept when it is 0.6 m long.
4. **Pieces of one wall are joined.** A hole under 0.7 m (`--opening`) is
   closed: the scan left it. A wider one stays open, with two exceptions
   where something stood in front of the wall: the scan has the wall up
   high there (a header) and the map has no floor in the hole; or the hole
   is under 2 m and the map has something standing in it and no floor. A
   door has floor in it and stays open.
5. **What is tall is a wall.** A run that is not tall is kept as a wall of
   its own height when it is a screen (floor on both sides, 1 m long) or a
   row of cupboards (1.5 m long). Anything shorter (a cabinet's side, an
   open door's leaf) is no wall.
6. **Thickness.** Two faces back to back, up to 0.45 m apart, are the two
   sides of one wall. A face alone gets 0.1 m (`--thickness`) behind it:
   away from the side where the map has floor. The face the scan saw stays
   where the scan has it. A face left over inside another wall (a door on
   one side cut it into a shorter piece) is dropped.
7. **Corners are closed.** An end within 0.4 m of another wall's line goes
   on to meet it. Pieces under 0.6 m that meet nothing are dropped. Small
   tall blobs away from every wall are kept as posts.

**A scan that does not reach 2 m.** A phone held low, or the robot, sees
the walls only to a little above its own height. Then nothing stands to
above 2 m, and the steps above would find no wall. So the script first
measures how high the scan reaches: the height under which 99.5 % of its
points over the map lie (the same number as scan-to-map.py's `height`
line). A wall must be seen 0.2 m above the wall top to be told from a
cabinet. When the reach is less than 2.2 m, the wall top becomes 0.2 m
under the reach, down to the tenth of a metre, and 0.8 m at the least
(lower, desks and counters would be walls). The model is made with it,
and says so: the log has a `height` and a `note` line, and the file has
`walls_from` and `note`. The panel shows the note in one line at the top
left of the 3D view, while it shows the model. A scan in which nothing
stands upright even then gets the floor and the things alone, with a note
that says so. The script fails only when there is nothing at all to draw.

On the first scan from the app (phone held low, 9.3 x 13.55 m):

```
height     the scan reaches 1.39 m above the floor (99.5% of its points are lower); walls are read to above 1.1 m, not 2 m
ceiling    1.40 m above the floor; 578 cells hold an upright surface, 578 of them to above 1.1 m
walls      11 from 7 straight pieces (0 of them screens under 1.1 m, 6 posts); 6.5 m in all; holes under 0.7 m closed
note       A low scan: it reaches only 1.4 m high, so walls are what stands to above 1.1 m, not 2 m.
```

This is the same model as one made by hand with `--wall-top 1.1`. In a
low scan, a cabinet that is taller than the scan reaches looks like a wall:
nothing tells the two apart below the reach.

**Floor, from the map.** Every cell the map has seen, with unseen patches
under 0.6 m closed, plus small enclosed unseen pockets (up to 6 m², such as
under cabinets or columns; larger voids like central courtyards or unvisited
rooms stay holes). Its edge is traced, simplified, and put straight: a side
that runs along a wall goes onto the wall's middle line (the floor ends under
the wall), any other long side that is nearly along an axis is put along it.

**Things, from the map.** The cells the map calls "in the way" that are
not within 15 cm of a wall. Cells closer than 0.4 m grow together; a
pocket the scan never saw with things around it is the inside of one (a
cabinet); nothing is ever drawn over a cell where the robot fits (0.4 m
of floor all round, the twin's own rule). The outline is drawn on a grid
of about 0.25 m (scaled to the map's resolution), squared off, and stops at
walls. Each solid has one height:
what the scan has there (the lower third of it: a desk's top, not the
screen on it), to 10 cm, 1 m at the most. Blobs under 0.05 m² are dropped:
a chair's leg is not drawn. A blob in which the scan saw nothing standing
is dropped too: it is unseen floor in a doorway, between two wall ends.

### The file

`room.model.json`, one line, in the map's frame (metres, x right, y up the
picture):

```json
{"schema": "medbot.model/1", "source": "room.ply", "height": 2.57,
 "min": [1.19, -2.05, 0.0], "max": [6.39, 2.67, 2.57],
 "walls":  [{"a": [1.19, 2.62], "b": [6.39, 2.62], "t": 0.1},
            {"a": [3.1, 0.2], "b": [4.6, 0.9], "t": 0.06, "h": 1.8}],
 "floor":  [{"outline": [[6.34, 2.62], [1.24, 2.62], [1.24, -1.48], …], "holes": []}],
 "things": [{"outline": [[1.25, 1.2], [2.0, 1.2], [2.0, 2.6], [1.25, 2.6]], "holes": [], "h": 1.0}]}
```

- `walls`: each wall's middle line from `a` to `b`, and its thickness `t`.
  `h` is there for a wall lower than the ceiling (a screen); the others
  are `height` high. In Python: `medbot.panel.model.wall_segments(model)`
  gives `((ax, ay), (bx, by), t)` for each.
- `floor` and `things`: an outline and holes, each a list of corners; an
  outline runs counter-clockwise. A thing has its height `h`.
- `height` is the ceiling's level, `min` and `max` the model's bounds.
- `walls_from`: how the walls were read. `wall_top` is the one used,
  `asked` the one asked for (`--wall-top`, 2.0 by default), `reach` how
  high the scan reaches, `why` why they differ (null when they do not).
- `note`: only in a fallback model (a low scan, or no walls). One plain
  sentence. The panel gives it as the hint on its Model and Points
  buttons, not as text over the map.

medbot serves it behind the same guard as the map: `GET /api/map/model`
gives `{"model": <the JSON>}`, or `{"model": null}` when there is none. A
wrong file stops medbot at the start and says what is wrong. Keep it out
of git, as the map: it is the plan of a real place.

On the first scan (the paths made short):

```
scan       Untitled_Scan_13_19_42.ply: PLY ascii, 21,662,406 points, read in 6.0 s
height     the scan reaches 3.24 m above the floor (99.5% of its points are lower); walls are read to above 2 m
ceiling    3.17 m above the floor; 3,692 cells hold an upright surface, 2,865 of them to above 2.0 m
walls      51 from 52 straight pieces (5 of them screens under 2.0 m, 21 posts); 72.2 m in all; holes under 0.7 m closed
floor      1 polygons, 257.1 m2; the map has seen 232.2 m2
things     56 solids, 47.0 m2; the map has 20.8 m2 in the way
wrote      maps/space.model.json (15,387 bytes) in 7.3 s
```

Nearly all of the time is reading the file; 2.2 GB of memory at the most.

### A whole floor

`tests/floor.py` generates a whole floor: five rooms and a corridor, six
doors, glass between a room and the corridor, furniture, an open door leaf,
and two edges where the scan just ends (the corridor runs on past the
building, and a room's far end was not scanned). `tests/test_floor_model.py`
checks the model against its true plan, once with the ceiling seen and once
seen to 1.4 m only:

- every stretch of true wall has a model wall on it, and the walls between
  rooms are one wall each, 0.12 m thick, as built;
- the six doors stay open, and open floor has no wall and no thing;
- no wall is drawn across an edge where the scan ends: the floor just ends;
- the glass is closed: its frame and the wall above it say a wall stands
  there, as the map does;
- the sofa, the counter, the cabinet and the box are low blocks; the tables
  on legs are not drawn (as before); the open door leaf is a small block.

Seen to 1.4 m, things taller than that (a 1.8 m cabinet, a 2 m shelf, the
door leaf) are drawn as short walls: below the reach nothing tells them
from a wall.

Before this test, walls between rooms (two faces 0.12 m apart) came out as
low blocks, not walls. Only walls seen from one side were found.

Time and memory on this laptop, for the generated floor as the app writes
it, and for the real scans:

| scan | points | file | map (`--cloud`) | model |
|---|---|---|---|---|
| generated floor, 22 x 13 m | 2.3 M | 27 MB | 1.1 s | 0.3 s |
| the same, denser | 4.2 M | 50 MB | 1.5 s, 0.7 GB | 0.4 s, 0.35 GB |
| the same, denser | 8.3 M | 100 MB | 3.6 s, 1.2 GB | 0.6 s, 0.7 GB |
| the same, denser | 12.5 M | 150 MB | 5.5 s, 1.8 GB | 0.7 s, 0.9 GB |
| six floors side by side, 66 x 27 m | 10.9 M | 130 MB | 8.3 s, 1.6 GB | 2.6 s, 1.2 GB |
| first app scan, 9.3 x 13.6 m | 0.55 M | 6.6 MB | 0.4 s, 0.18 GB | 0.1 s |
| first scan (another app, ASCII) | 21.7 M | | 10.4 s, 3.4 GB | 7.9 s |

medbot gives each step 300 s (`JOB_S` in `phonescan.py`) and takes 300 MB at
most: far from both.

### How the panel draws it

All solids are built in the browser from the JSON (`static/panel/scene/model.js`):
one geometry of about 3,200 triangles, no file of triangles to load. On
the laptop it is drawn 0.15 s after the page is opened, and all frames of
a 10 s orbit come in under 16.7 ms.

- **White and near-white**, in the panel's own tokens. The walls' tops are
  a shade darker, so from above the plan reads as a drawing does.
- **The walls are cut at 1.1 m**, as a doll's house is open at the top:
  the operator sees into every room, and things (1 m at the most) stay
  under the cut. The menu's **Ceiling** layer gives the walls their full
  height.
- **One soft light, from the south-west.** The shadows are not computed
  each frame: the shadow of an upright solid on a flat floor is its
  footprint pushed away from the light, so it is drawn once into a small
  picture, blurred, and laid on the floor. It cannot shimmer.
- **The walkable area** lies over the floor as a light green, cell for
  cell as the twin has it; only its edge is drawn smooth. The path, the
  pins and Cerber are where they were. Clicks and tag drops are still
  plane math on z = 0.
- The scan's surface (section 6) is now fetched only when its look is
  chosen: 68 MB that the clean look does not need.

### Things to know about the clean model

- **It shows what the scan saw, tidied, not the architect's plan.** A wall
  the phone never saw above 1.5 m is not a wall here. Where the map blocks
  and no wall was read, a low solid stands in for it: on the first scan,
  parts of the hall's walls are such solids.
- **Glass.** The large room's side to the hall has no points between 0.6
  and 2.3 m. It is open in the model, as it is free in the map. Whether
  there is glass, nobody has checked.
- **Walls are straight; buildings and scans are not quite.** A wall that
  bends or that the scan drew 5 cm off is drawn straight, so its face can
  be a cell or two from the map's black cells. `--picture` shows where.
- **A closed door is a wall**, an open leaf is a thing or nothing.
- **Furniture is not recognised.** A solid says "the map blocks here, and
  the scan is about this high". A table on thin legs is not drawn at all:
  the map has only its legs, and those are specks.
- **Thresholds are numbers, tried on three real scans, a generated room
  and a generated floor.** The tests (`tests/test_scan_to_model.py`,
  `tests/test_floor_model.py`) check them against the known shapes.
- **On the real scans many walls are still missing.** On the first app
  scan (phone held low), most walls were seen only to about 0.9 m: they are
  low blocks, not walls. On the first scan (another app, the ceiling seen)
  some long walls that the scan clearly has are not found, for example
  where shelves stand along them. `--compare` shows where.

### Remake a model by hand

Any saved scan, one line, from the folder medbot runs in:

```bash
uv run scripts/scan-to-model.py ~/medbot-data/missions/scans/scan-<time>.ply --map maps/scan-<time>.yaml --compare maps/scan-<time>.compare.png
```

- medbot keeps each scan the phone sends in `<data dir>/scans/`
  (`--data-dir`, `~/medbot-data/missions` by default) and its map in
  `maps/`, with the same `scan-<time>` name.
- The script writes `maps/scan-<time>.model.json` over the old one, and
  prints the same report as medbot's log.
- `--compare` is optional: the scan and the model from above, side by
  side. Look at it before you trust the model.
- `--wall-top 1.5` reads walls as what stands to above 1.5 m. Leave it
  out: the script lowers it by itself when the scan is low, and says so.
- A running medbot does not see a model made by hand. Restart it with
  `--map maps/scan-<time>.yaml`, or send a new scan from the phone.

### How to scan so the model comes out well

The model finds a wall where the scan has an upright surface to above the
wall top: 2 m by default. The map needs only the band from 0.2 to 0.5 m
above the floor. So a scan can make a good map and a poor model.

What the two real scans show:

| | first app scan (phone held low) | first scan (another app) |
|---|---|---|
| reach (99.5% of points lower) | 1.39 m | 3.24 m |
| points above 1.5 m | 0.1% | 42% |
| wall cells: half are seen no higher than | 0.77 m | 2.61 m |
| wall cells seen to above 1 m | 38% | 74% |
| wall cells seen to above 1.5 m | 6% | 71% |
| wall cells seen to above 2 m | none | 68% |
| model | walls read to above 1.1 m; most walls are low blocks | walls read to above 2 m; 51 walls |

"Wall cells" are the 5 cm cells where the scan has points 0.2 to 0.5 m
high: what the map blocks, walls and furniture both. On the app scan the
phone looked down at the floor and the foot of the walls, and almost
never at the walls above chest height. (Measured with the script's own
reader, over all points of each file.)

So, when you scan for the model:

1. Hold the phone at chest or head height. Tilt it up from time to time,
   so the camera sees each wall to the ceiling, or at least to 2.2 m.
2. Walk slowly along each wall, about 1 to 2 m from it. LiDAR on the
   phone sees to about 5 m; far walls come out thin and ragged.
3. Scan interior walls from both rooms. A wall seen from both sides is
   one wall in the model; a wall seen from one side only is still found,
   but its thickness is a guess.
4. Sweep low too, for the map: the floor and the foot of every wall,
   furniture included.
5. Save the place first (section 1), so the next runs line up with this
   scan.
6. After the send, open the panel. A low scan says so in one line at the
   top left of the 3D view. Then make the compare picture (above) and
   look where walls are missing.

A scan that reaches 1.4 m still gives a model: walls are read lower and
the panel says so. But things taller than the reach (a cabinet, a shelf,
a door leaf) then look like short walls. Only a high scan tells them apart.

## 8. One space for every simulation (issue #32)

Every simulation (the panel's twin, explore and find a human, the walk
back, the nav bench) starts from the same space: one folder made from one
scan by one command.

```bash
uv run scripts/make-space.py scans/scan.ply --out spaces/space-v1   # about 1.5 min with the mesh; --no-mesh: 20 s
uv run medbot --direct-insecure --host 127.0.0.1 --no-video --map spaces/space-v1/space-v1.yaml   # the panel shows it; the twin walks in it
```

The folder, every file named after it:

| File | What |
|---|---|
| `space-v1.yaml` + `.png` | the map as scanned (sections 2 and 3), cut 0.08 to 0.60 m above the floor (`--z-min`, `--z-max`). What the operator sees and what a real walk plans on |
| `.cloud.json` + `.points.bin`, `.mesh.json` + `.mesh.glb`, `.model.json` | the 3D panel's pieces (sections 5 to 7) |
| `space-v1.closed.yaml` + `.png` | **the true world for simulations**: floor or wall, nothing unknown |
| `space-v1.guessed.png` | which floor of the closed map the scan did not see (white): guessed, not scanned |
| `space-v1.space.json` | the rest, below |

**The closed map.** What the scan saw as floor is floor, what it saw in the
way is wall. What it did not see is floor when it lies inside the clean
model's floor outline (section 7) and under none of its walls, and wall
everywhere else. So a simulated robot cannot leave through an open corridor
end, and a strip the scan missed between two rooms does not cut one off.
The guessed cells stay apart in their own file: a simulation may treat them
as it likes, and the panel may draw them apart. Without a clean model
nothing is guessed: every cell not seen as floor is wall.

**`space-v1.space.json`** (`medbot.space`):

| Key | What | Default |
|---|---|---|
| `scanned_map`, `closed_map`, `guessed_map` | the three files above, inside the folder | |
| `start` | where Cerber stands at the start: x, y, yaw in degrees | the cell the twin starts on in the closed map without one: the allowed cell nearest to map (0, 0), where the phone began the scan. `--start x,y,yaw` |
| `access_point` | where the wifi is: the twin's signal model starts from it until an Access point tag on the panel says another place | the start. `--access-point x,y` |
| `people` | test people, for the simulated search: both its starts look for them (docs/search.md, section 3) | 3, spread as far apart as can be on seen floor the robot reaches from the start, 1.5 m from anything the scan missed (`--keep-off`). `--people N`, or `--person x,y` as often as wanted |
| `made_from` | the scan's name and SHA-256, when, the commit, the cut | |
| `checked_against_building` | false until a person compared one door and one corner with the real building and set it by hand | false |

**In code.** A simulation reads a space with
`medbot.space.load_space(folder)` (also the space's JSON, or the YAML of
its scanned or closed map) and gets a `Space`: `scanned_map`,
`closed_map`, `guessed_map`, `start`, `access_point`, `people`,
`made_from`, `checked_against_building`. `space.closed()` gives the true
world as arrays of the map's shape, row 0 at the top: `walls`, `guessed`,
`resolution`, `origin`.

**In medbot.** With `--map` on a space's scanned map, the twin walks in the
closed map, starts at `start` and takes `access_point`. The page still
draws the map as scanned. `GET /api/map/space` gives the space, or
`{"space": null}`. A bad space file, or a closed map of another size than
the scanned one, stops medbot at the start, as a bad map does. A map with
no space file works as before.

**The walk back after a lost link** (#11, #14): `uv run scripts/fake-robot.py
--floor --space spaces/space-v1` (`medbot.sim.SpaceWorld`). The robot starts
at `start`, its body (the twin's, 0.40 m) stops at the closed map's walls, and
the link is the twin's signal model from `access_point`: lost at -88 dBm or
lower, as the twin stops. Never reached in space-v1 (about -77 dBm at worst):
`--lost-dbm` sets another. How the real robot meets a wall is a guess.

`spaces/` is not in git: a space shows a real place. Share it as a release
asset, as the scan is.

**The first space, `space-v1`**, from `scan-2026-11-28`: 204 m² of floor
seen, 27 m² guessed inside the building. The robot (0.40 m around its
centre) reaches 80 m² of it from the start: the cross-shaped corridor and
its arms. Most of the big furnished room on the left stays out of reach:
not for a hole in the scan any more, but because the gaps between its
furniture are narrower than the robot (with the cut at 0.20 to 0.50 m it
reaches 91 m²). Not checked against the building.

## Limits

- **A real walk from the panel (`--allow-walk`) refuses after a scan**, and
  stops one under way, until medbot restarts with `--map` of the new map
  (docs/autonomy.md, "One map").
- **Maps made from the phone pile up** in `maps/` and the scans in
  `<data dir>/scans/`, one set for each send. Nothing deletes them.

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
- **A whole floor, measured on the laptop (2026-11-28)**, generated floors in
  the app's PLY. `scan-to-map.py --cloud`: 3 M points (36 MB) 0.95 s and
  0.54 GB; 6 M points (72 MB, the app's limit) 2.3 s and 1.0 GB; 12 M points
  (144 MB) 6.1 s and 1.8 GB. The upload from the app's own code into medbot's
  listener, map included, over loopback: 72 MB in 2.5 s, 144 MB in 5.9 s. Over
  wifi at the 13 Mbit/s seen on 2026-11-28: about 45 s for 72 MB. medbot's
  limits (300 MB, 15 min for the upload, 20 s with no data, 300 s for the
  map) leave room for both. On the phone, 6 M points took about 320 MB of
  memory and 8 M points (the cap since 2026-11-28) take 473 MB at peak,
  0.04 µs for each point offered (measured with the app's `PointCloud` and
  `Coverage` on the Mac).
- **One scan holds 8 M points, a floor of about 4,000 m²** (section 1, "What
  one scan holds"). Past that the app adds nothing, and a red bar and a
  haptic say so; at 85 % an amber bar. A bigger floor: Stop scan, then
  **Start a new scan here**; Send joins the full scans and the new one. Under
  Saved scans, **Send the N scans of one place as one map** also joins them
  on the way into one PLY (one header, then each scan's points) and medbot
  makes one map. The app refuses to join scans
  of different saved places, or a scan not in a saved place: their frames
  differ. Up to 300 MB together (medbot's limit), about 25 M points.
- **How well joined scans line up is not measured.** Each scan's session
  found the saved place again, so its frame is the place's frame, the same
  rule the robot's pose relies on. Tested on the laptop only: a generated room
  split in two scans makes the same map as the room in one scan. On a real
  floor, how far apart two sessions' frames come out (a few centimetres, or
  more on a long walk) is not measured: compare a wall seen in both scans on
  the map before you trust the join.
- **Drift on a large floor scan.** Non-planar vertical drift (up to ~0.9 m
  over a 55 × 40 m loop) and double-pass vertical floor overlap are tracked
  and corrected by the local floor surface in `scan-to-map.py` and
  `scan-to-model.py`. Horizontal (x/y) loop-closure drift on a second pass
  is not corrected: a wall scanned twice after a long loop can appear as a
  double line a few decimetres apart, and both stay occupied for safety.

## Try it without a scan

`scripts/fake-phone.py --write-scan scans/bench-place.ply` writes a scan as
our app exports it, header and all (docs/position.md, "Try it without a
phone").

```bash
uv run python tests/room.py scans/room.ply      # a generated room, as a phone would give it
uv run scripts/scan-to-map.py scans/room.ply
uv run medbot --direct-insecure --host 127.0.0.1 --camera rtsp://127.0.0.1:8554/fake --map maps/room.yaml
```

The tests (`tests/test_scan_to_map.py`, `tests/test_map_page.py`) run the
script on this room and check the cells against its known shape. The room's
surfaces each have a colour of their own, and `tests/test_cloud_export.py`
checks the cloud against the room and against the map made from it.
