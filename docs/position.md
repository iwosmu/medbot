# Position: the phone on the floor map

An iPhone with our app (`phone/`) tracks itself with ARKit and sends its
pose to the laptop 30 times a second. medbot listens, and the page shows the
phone on the floor map: a marker with a heading, and a trail.

```
 iPhone, Medbot Phone app ──UDP, "medbot phone pose v1"──► medbot --phone-pose 47800 ──► the marker on the map
```

Today the phone is in a person's hand. Later it is fixed to Cerber, and its
position is the robot's (docs/PLAN.md, section 3a).

## The short path: the phone places itself

When the map was made from a scan in our app, in a saved place, nobody
clicks. The map and the phone's pose are in one frame.

1. In the app: Start, wait for "Tracking well", **Scan for the map**. Walk
   the place slowly. Look at the floor and the lower walls.
2. Press **Save this place**. Do it before the export.
3. Press **Stop scan**, then **Export scan (PLY)**. Copy the file to the laptop.
4. Make the map. No options are needed: the script reads the file's header.
   ```bash
   uv run scripts/scan-to-map.py scans/medbot-scan-<date>.ply
   ```
   It prints `place      map x is scan +x, map y is scan -z, ...`. That line
   says the map knows the place's frame.
5. Start medbot with that map and the listener (step 1 below).
6. In the app, press **Load saved place** and look around. When the app has
   found the place, the dot is on the map by itself. The status line says
   **placed by itself from the saved place**.

You can still press **The phone is here** on such a map. The operator's
place wins until the phone starts a new session. **Use the saved place**
forgets the operator's place and goes back to the saved place.

## See the phone on the map

You need: the floor map of the place (docs/mapping.md), the app on the phone
(`phone/README.md`), and the laptop and the phone on the same wifi.

1. On the laptop, start medbot with the map and the listener:
   ```bash
   uv run medbot --map maps/scan-13-19-42.yaml --phone-pose 47800
   ```
   It prints `listening for the phone's pose on UDP 0.0.0.0:47800`. If macOS
   asks whether Python may accept connections, allow it. Only one program can
   listen on a port: stop `phone/receiver.py` first, or give another port.
   With the robot off, add `--host 127.0.0.1 --no-video`.
2. Find the laptop's wifi address:
   ```bash
   ipconfig getifaddr en0
   ```
3. In the app, type that address and the port 47800. Press **Start**.
4. Open http://127.0.0.1:8000. Under the map is one line of status. Wait for
   **Tracking well. Needs "The phone is here".**
5. Stand still, at a place you can find on the map: a door, a corner.
6. Press **The phone is here**. Click that place on the map. Then drag, or
   click a second time, toward where the phone's camera looks. **Esc** or
   **Cancel** leaves it as it was.
7. Walk. The marker follows, and it leaves a trail. **Clear trail** removes
   the trail.

When the marker is in the wrong place, do steps 5 and 6 again. You can do
them at any time.

## Which position the walk uses

The walk by itself (`src/medbot/nav/`, bench only) uses the same position
as the page: the phone's pose on the map, as this listener places it.
`nav.phone.PlacedPhone` reads it from the listener's `Tracker`. There is no
second socket and no second parser for the phone.

- Placed by itself from the saved place, or by the operator: the walk can start.
- Not placed, the place not found yet, or another place than the map's: the
  walk does not start, and its reason says why, in the page's words.
- Tracking not `normal`, or no pose for more than 0.5 s: the walk stops.
- `front` from the same pose: slow below 1 m, stand still below 0.5 m.
- The operator places the phone again during a walk: the walk stops, because
  its position changed under it.
- A new session in the saved place keeps the walk going when the place is
  found again within 0.5 s. With the operator's place, a new session stops it.
- With the robot's own odometry too (`--robot-odom`, below) the walk uses
  the fused pose ("The robot's one pose", below): the phone, carried between
  its poses by the odometry, and across a short gap without a good phone
  pose. Without it, the phone alone, as above.
- Nothing in the app starts a walk yet. Once something does, a pose is no
  longer only a marker: a spoofed pose from the wifi could steer a walk.

The bench proof: `tests/test_nav_placed.py`, and
`uv run python -m medbot.nav.bench --case phone-place`. Both make a map from
`fake-phone.py`'s scan in a saved place, and the stand-in robot walks a
planned path on the placed pose alone. Nobody presses "The phone is here".

## What the page shows

| Marker | Status line | What it means |
|---|---|---|
| Solid green | Tracking well | The position is fresh and ARKit tracks normally. |
| Hollow, amber outline | Tracking limited: *why* | The pose still comes, but ARKit says it is not sure: the phone is starting, moves too fast, sees too little, or is finding its place again. |
| Hollow, grey dashes | No position for N s | Nothing came for more than 0.5 s. The marker stays at the last place. |
| No marker | Needs "The phone is here" | medbot does not know where the phone's frame is on the map. |

The status line also says who placed the phone:

| Status line | What it means |
|---|---|
| … placed by itself from the saved place | The map is from our app, and the phone has found the saved place. |
| … placed by the operator | Somebody pressed "The phone is here". It wins over the saved place. |
| The phone has not found the saved place yet: press Load saved place in the app and look around. | The map is from our app, but the pose says `"map":"none"`. Load the place, or press "The phone is here". |
| This map was scanned without a saved place … | The scan was exported before "Save this place". Make the scan again, or press "The phone is here". |
| The phone is in another saved place than this map … | The map and the pose name different places. The app sends the place id (`"place"`) while relocalized, and our scans carry it in their header. Tests only: not seen with the real phone. |
| This map cannot place the phone by itself. | The map's place frame is not a turn and a shift of the phone's frame, for example after `--up` or `--units` by hand. Move the pointer over the status line for the reason. |

- **The dotted line with a bar** in front of the marker is `front`: the
  distance to the nearest thing ahead, from the phone's LiDAR, drawn to the
  map's scale. The status line gives it in metres. "No reading ahead" means
  no reading. It does not mean the way is clear.
- Move the pointer over the status line for the device name, the poses per
  second, the count of lost datagrams and the session.

## A new session

The phone starts a new session at every Start, at **Reset origin here**, and
after the camera was interrupted. A new session has a new origin, so the old
alignment is wrong. medbot drops it, the marker and the trail go, and the
page asks for "The phone is here" again. A restart of medbot drops the
alignment too: it is kept in memory only.

In a saved place this does not matter. Every session that has found the
place sends `"map":"relocalized"`, and its frame is the place's. On a map
from our app the dot comes back by itself.

## How it works

- **The listener** (`src/medbot/phonepose.py`). `--phone-pose [HOST:]PORT`
  binds one UDP port. Without a host it listens on every interface, because
  the phone is another machine. The only thing it sends is the ack (below).
  A port that is taken stops medbot at the start.
- **The ack: medbot answers the phone.** The phone cannot see whether its
  datagrams arrive: a wifi can drop them while the app shows "Sending
  30/s". So medbot sends `{"v":1,"t":"ack","session":…,"seq":…,"heard":…,"wall":…}`
  back, from the listening socket to the address and port the poses came
  from. `session` is spelled as the phone sent it, `seq` is the newest seq
  heard, `heard` the poses in the last second, `wall` the laptop's clock.
  Only a sender of a valid pose gets acks, never an address that sent only
  rubbish, so medbot is no reflector. At most one a second to each sender,
  at most 4 senders. Each sender address is its own path, with its own acks
  and its own `heard`. The app sends every pose over every path at once
  (Tailscale and the wifi), so one session can come from two addresses:
  both get acks, and each `heard` counts only what came over that path. A
  second copy of a pose already taken counts as `repeat`, not as `late`;
  `late` is a pose older than the newest one (really out of order). The
  acks go on for 10 minutes after the last valid
  pose, with `heard` 0: on one wifi the path from the phone came back only
  once the laptop spoke to the phone first (seen once, 2026-11-28). The app
  reads "no ack for 3 s" as "the laptop does not hear me"; an old medbot
  sends none, and the app keeps sending. `/api/pose` has `acks`: to whom,
  how many sent, how many the network refused. `fake-phone.py` prints
  whether acks come back, and `--need-ack SECONDS` makes it fail (exit 3)
  without them.
- **The decoder.** `parse()` takes one datagram. It accepts and refuses the
  same datagrams as the app's reference parser, `phone/receiver.py`. A
  datagram with another `v` or `t` is dropped. A broken one is counted.
- **From the pose to the floor.** `floor_pose()`. ARKit's frame is
  right-handed with y up, and the camera looks along its own -z. Seen from
  above, the floor point is (x, -z). The heading is the camera's -z axis
  laid flat on the floor. A phone that looks more than 70° down or up has no
  such direction: then the top edge of the picture gives the heading.
- **From the floor to the map.** `Alignment`: a turn about up, then a shift.
  No scale and no mirror. "The phone is here" gives the map place and
  heading for the phone's newest pose, and that fixes the turn and the
  shift. The map's frame is in docs/mapping.md: x right, y up the picture,
  a heading from +x toward +y. Walking forward moves the marker the way it
  points. A left turn turns it left. `tests/test_phonepose.py` checks both
  from what ARKit says about its frame.
- **From the saved place to the map.** `PlaceFrame`. `scan-to-map.py` writes
  the key `medbot_place` into the map's YAML when the scan comes from our
  app (docs/mapping.md). Its matrix takes an ARKit point to the map. medbot
  checks that the matrix is a turn about up and a shift of the floor frame
  (x, -z): no scale, no mirror, ARKit's y is up. Then it is an `Alignment`.
  It is used for a pose that says `"map":"relocalized"`, when the scan said
  `saved_place yes`, and when no operator's alignment is set. It is not
  stored: a pose that says `"map":"none"` again is not placed.
  `tests/test_place_chain.py` checks it in the map's cells: from the
  marker, the walls must be as far ahead, left and right as in the room.
- **The routes**, behind the same Host/Origin check as the others:

  | Route | What |
  |---|---|
  | `GET /api/pose` | `{"phone": null}` without `--phone-pose`. With it: `state` (`waiting`, `ok`, `limited`, `stale`), `age` in seconds on the laptop's clock, `track`, `front`, `session`, `rate`, `lost`, `late`, `repeat`, `paths` (the senders heard in the last second: `from`, `rate`, `session`, `seq`; two entries mean two paths), `floor` (x, y, heading in the phone's frame), `map` (the pose's `none` or `relocalized`), `aligned`, `alignment` (with `source`), `placed_by` (`place`, `operator` or null), `not_placed_why` (a word: `place_not_found`, `scan_not_in_saved_place`, `other_place`, `place_frame_unusable`, `map_has_no_place`), `place` (the map's place frame, or null), and `pose`: x, y in the map's metres and heading in radians, or null when not placed. |
  | `POST /api/pose/alignment` | `{"x", "y", "heading", "session"}`: the phone is at this map place, looking this way. 409 with the reason when there is no fresh pose, the tracking is limited, or the session is not the one that sends now. |
  | `DELETE /api/pose/alignment` | Forget the operator's alignment. On a map from our app the saved place takes over again. |

- **Polling, not a WebSocket.** The page asks `/api/pose` 15 times a second
  and moves the marker toward each answer on every frame, so it moves
  smoothly. Each answer goes through the same guard as every other route, so
  the login that comes (#3) covers it with no second socket to protect. A
  lost answer costs 1/15 s. Measured in Chrome on the laptop: 14.5 answers a
  second.
- **The page** (`src/medbot/static/map.js`, `showPhone`). Without
  `--phone-pose` it asks once and adds nothing to the page. The trail is
  kept in the page: a reload clears it.

## Try it without a phone

`scripts/fake-phone.py` walks a path on the map and sends the same datagrams
as the app. It knows nothing of the map either: each session starts at its
own origin.

```bash
uv run medbot --host 127.0.0.1 --no-video --map maps/scan-13-19-42.yaml --phone-pose 47800   # terminal 1
uv run scripts/fake-phone.py --map maps/scan-13-19-42.yaml --stand 0:15                      # terminal 2
```

It prints where the walk starts and which way the phone looks. Set that with
"The phone is here" while it stands (`--stand 0:15`: the first 15 s). The
default path is a loop through the first real scan. `--path "x,y x,y"` gives
another, in the map's metres.

| Option | What |
|---|---|
| `--limited AT:SECONDS` | Tracking limited for that long. The pose keeps coming. |
| `--silence AT:SECONDS` | Nothing is sent, as when the wifi drops. |
| `--new-session AT` | A new session: a new origin where the phone is then. |
| `--stand AT:SECONDS` | The walker stands still. |
| `--drift M_PER_MIN`, `--yaw-drift DEG_PER_MIN` | The position and the heading creep off. |
| `--front METRES` or `none` | A fixed `front`. With `--map` and without this, `front` is the distance to the map's nearest wall ahead, up to 5 m. |
| `--drop PERCENT` | Datagrams lost at random. |
| `--to HOST:PORT`, `--speed`, `--rate`, `--seconds` | Where to send, how fast to walk, poses a second, when to stop. |
| `--write-scan FILE.ply` | Write the scan the app would export in a saved place: a small room, the app's PLY header. Then stop. `--saved-place no` writes the other header. |
| `--place` | Send as the app does in a saved place: `"map":"relocalized"`, the pose in the place's frame. `--path` is then in the room's metres. |
| `--find-place SECONDS` | With `--place`: the first seconds of each session the place is not found yet (`"map":"none"`, `limited:relocalizing`). |
| `--place-frame TURN,X,Y` | Where the place's frame lies in the room. Give the same to `--write-scan` and `--place`. |
| `--need-ack SECONDS` | Fail (exit 3) when medbot's ack does not come for this long. For the tests. |
| `--place-id UUID` | Write `place <uuid>` into the scan and send `"place"` with the poses: the key medbot asks the app for. |

The whole chain with no phone and no scan, no click:

```bash
uv run scripts/fake-phone.py --write-scan scans/bench-place.ply
uv run scripts/scan-to-map.py scans/bench-place.ply
uv run medbot --host 127.0.0.1 --no-video --map maps/bench-place.yaml --phone-pose 47800   # terminal 1
uv run scripts/fake-phone.py --place --find-place 10 --map maps/bench-place.yaml             # terminal 2
```

For 10 s the page says the phone has not found the saved place. Then the
dot is on the map by itself. fake-phone.py prints where it should be
("marker should be at map x … y …").

## The robot's own odometry (`--robot-odom`)

The robot's Jetson publishes its leg odometry as ROS 2 topics: `/leg_odom2`
(odom → base_link, about 80 a second), `/imu/data` and
`/us_publisher/ultrasound_distance` (issue #10, docs/PLAN.md section 3a).
`onboard/jetson_odom_reader.py` subscribes to them on the Jetson and prints
one JSON line 10 times a second. medbot reads those lines and shows the
robot as a second marker on the map: a violet pentagon with its own trail
and its own status line. The phone stays a green drop.

```bash
# the reader over SSH, in your own script (no address or login goes in the repo):
sh nav-local/odom.sh | uv run medbot --map maps/room.yaml --robot-odom -
# or let medbot start it, and stop it when medbot stops:
uv run medbot --map maps/room.yaml --robot-odom "cmd:sh nav-local/odom.sh"
# or follow a file that another program appends to (read from its end on):
uv run medbot --map maps/room.yaml --robot-odom ~/odom.jsonl
```

`onboard/README.md` has the SSH command for `odom.sh`. medbot does not start
the command again when it ends: the reader stops by itself after 20
minutes, and the status line says "The source ended (exit N)".

- **Fresh or stale.** The reader prints a line every 0.1 s even when no
  odometry came; then `n` (the count of odometry messages) stays the same.
  Only a line whose `n` grew is fresh. No fresh odometry for 1 s and the
  marker turns hollow and dashed. One gap of 1.4 s was seen in 10 minutes.
  The time is the laptop's: the Jetson's clock is wrong (1970).
- **Standing or lying.** Lying, x = y = z = 0. Standing, z is about 0.32 m.
  Above 0.15 m counts as standing.
- **Placing on the map.** The odom frame starts where the robot stood up,
  so the robot must be placed once after each stand-up:
  - **The robot is here**: click its place, then click (or drag) toward
    where it faces.
  - **From the phone**: when the phone is placed and fixed on the robot,
    medbot takes the phone's pose at that moment. `--phone-mount FWD,LEFT,DEG`
    says where the phone sits on the robot (default: at its centre,
    looking forward).
  medbot refuses both while the robot lies, while the odometry is stale,
  and (From the phone) while the phone is stale, tracks with limits or is
  not placed. The placement is dropped when the robot lies down, stands up
  again or restarts. ASSUMED: only one stand-up was recorded.
- **Scale.** The odometry read 10 to 20 % shorter than the ultrasound on
  the one leg recorded, with no tape measure, and about 30 % shorter than
  the phone on 2026-11-29 (docs/autonomy.md). `--robot-odom-scale K`
  multiplies x and y (default 1.0, never measured). After a straight real
  walk of over 1.5 m the mission log offers a number: "the odometry reads
  N % of the phone" (`walk.odom_scale`, with the K that would match). It is
  never applied by itself.
- **Placed again after each real walk.** When a real walk ends and the
  robot stands, medbot places the odometry from the phone again
  (`walk.odom_placed`), as "From the phone" does. Not after a walk that the
  check against the phone stopped (`walk.odom_kept`). During a walk the
  check counts from the walk's start (docs/autonomy.md).
- **`/api/pose`** has a `robot` block (null without `--robot-odom`):
  `state` (`none`, `fresh`, `stale`), `age`, `stale_after`, `rate` (odometry
  messages a second on the robot), `standing`, `stand_ups`, `x`, `y`, `z`,
  `yaw` in the odom frame, `us`, `scale`, `placed_by` (`operator`, `phone`
  or null), `alignment`, `not_placed_why`, `dropped_why`, `pose` (x, y,
  heading on the map, or null), `walked_m` (metres walked while standing,
  from the odometry and its scale, since medbot started: steps under 2 cm
  and jumps over 1.5 m between two lines do not count), the line counts and
  `ended`. The routes:
  `POST /api/pose/robot/alignment` (`{"x","y","heading"}`),
  `POST /api/pose/robot/alignment/phone`, `DELETE /api/pose/robot/alignment`.
- **In the panel (`/panel`)** the 3D model is then the real robot, not
  the twin. It stands at `pose` and walks with it (Model, Scan and Points
  looks, 3D and Top). The state block is "Real robot", tagged "measured":
  standing, lying down, not placed or no odometry; where it is, its heading
  and `walked_m`. Battery and signal stay the twin's, tagged "simulated".
  - Not placed: no model at all, and "The robot is here" (click its place on
    the floor, then click toward where it faces; Esc cancels; a light model
    shows the placement) and "From the phone" when a phone pose came.
  - No fresh odometry (the server says stale, or the page did not hear from
    medbot for a second): a grey, see-through model at the last place, and
    how long ago the odometry stopped.
  - Stop, Space and the time scale are the twin's, so they are off, with the
    reason. A click on the floor walks nothing: the panel says to use the
    Drive page. The panel never drives the robot.
  - Without `--robot-odom` the panel is as it was: the twin, simulated.
  The code: `static/panel/odom.js` (the words and the look, tested in node by
  `tests/test_panel_odom.py`), `api.js` (asks `/api/pose` about 7 times a
  second, only with the option), `menu/cerber.js`, `scene/index.js`.
  Checked in a browser on the recording below only, at 1440 × 900 and
  390 × 844 (screenshots in `~/medbot-screenshots/panel-live/`): lying,
  standing and not placed, placing by clicks, placing from the phone (with
  `scripts/fake-phone.py`), the walk, stale after the source ended, no
  odometry yet, and no option. Not checked with the live robot. At 390 px the
  panel keeps its 320 px menu and the 3D view is narrow; the panel has no
  layout for phones.
- **On the bench**, play the real recording at its own pace:
  `--robot-odom "cmd:uv run python scripts/replay-odom.py REC.jsonl --from 380"`
  (the robot stands up about 20 s later).
- **The walk uses it through the fused pose** (next section), not on its
  own. `nav.odom.PlacedOdom` is a pose source in the same pattern as
  `PlacedPhone`, but nothing walks on it: the follower ends a walk when its
  source's frame changes, so a switch from one source to the other mid-walk
  would end the walk anyway. The fused pose is one source with one frame.
- **This is not `nav/reports.py`.** That one decodes the motion
  controller's own UDP reports, which nobody has seen from Cerber. This one
  reads the Jetson's ROS topics, which were seen and recorded.

Not checked on the robot: `onboard/jetson_odom_reader.py` as it is in the
repo (the run of 2026-11-28 used the same code with the timeout outside
it), the odometry's scale, what x and y do when the robot lies down after
a walk and stands up again, and `--robot-odom` against the live robot.

## The robot's one pose: the phone fused with the odometry

With both `--phone-pose` and `--robot-odom`, medbot keeps one pose of the
robot (`src/medbot/nav/fused.py`, issue #7). It is the tag bench's filter
(`localize/fusion.py`, an EKF on x, y and heading) with live inputs:

- **Prediction: the leg odometry.** Between two fresh odometry lines, the
  step in x and y of the odom frame, times `--robot-odom-scale`, and the turn
  from the IMU's yaw (`iyaw`; the odometry's own `yaw` when the IMU sent
  none). Not the body speeds `vx`, `vy`, `wz`: on 2026-11-28 they stayed
  non-zero while the robot stood still, so their sum walks a standing robot
  away. Not `gz` either: a rate read 10 times a second misses short turns.
  Nothing is stepped across a new odom frame (lying down, a new stand-up, a
  restart) or a jump over 1.5 m. A step needs no placement; a bridge (below)
  needs the odometry placed.
- **Correction: the placed phone**, the main absolute source, 30 times a
  second. Normal tracking: 5 cm and 3° (1 sigma). Limited: 4 times less sure
  (20 cm, 12°). A camera that is not level gives no heading. A pose far
  outside the filter's own uncertainty (4 sigma) is not taken; after 5 in a
  row over 1.5 s the filter starts again at the phone. It also starts again
  when the phone is placed again or a new session is placed: a walk on the
  old start then stops, as it does today.
- **Correction: tags**, when some code hands one in (`FusedPose.tag`). No
  camera feeds tags live yet (docs/localisation.md).

What the pose rests on now (`source`):

| `source` | When | A walk |
|---|---|---|
| `phone` | the last phone pose with normal tracking and a level camera is fresh (0.5 s) and was taken | as without the odometry |
| `odometry` | the phone is silent, limited or not level; the odometry is fresh, standing and placed; the last good phone pose is at most **2 s** old and at most **1 m** behind on the odometry | goes on at **half** its speed |
| `none` | anything else | stops at once (`lost pose`) |

The corridor check is unchanged: it takes the phone's depth report only when
the phone's own pose is fresh and tracks normally, and the app marks the
report not ok without normal tracking. So today a gap on the odometry holds
the robot still until the phone is back. The walk then waits up to the 2 s
of the bound for the depth report (not the usual 1 s) and ends after that.
What the gap buys today: a phone that drops out for under 2 s no longer ends
the walk. Plans and starts still need the phone fresh, placed and tracking
normally. A jump of the fused pose over 0.3 m (the phone back after a gap)
still stops the walk.

**`/api/pose`** has a `fused` block (null without both options): `ok`,
`source` (`phone`, `odometry`, `none`), `why` (why not the phone, or why
none), `x`, `y`, `yaw` (map, metres and radians), `sigma_xy` (metres, 1
sigma, the worst direction), `sigma_yaw` (radians), `since_phone_s` (since
the last good phone pose), `dead_m` (metres on the odometry since then),
`age` (since the newest input), the bounds `gap_s`, `gap_m`,
`bridge_speed`, and the counts `rejected` and `resets`. `GET /api/walk` says
`pose_source`: `fused` or `phone`.

**On the pages.** The drive page draws the fused pose as the robot's marker:
a dark arrow with a ring of 2 sigma (`static/fused.js`). Solid on the
phone, hollow amber on the odometry, grey and dashed with none. Its status
line says which, how long and how far since the phone, and why. The phone's
drop and the odometry's pentagon stay, quieter. In the panel the model of
the real robot stands at the fused pose, and the state block says what it
rests on (`static/panel/odom.js`).

**Guessed, not measured** (all in `nav/fused.py`): the phone's 5 cm and 3°,
the 4 times for limited tracking, the odometry's drift (0.12 m and 2° per
root metre, 3° per root radian), the drift with no input (5 cm and 2° per
root second), the gap bound of 2 s and 1 m, and the half speed.

**To measure on Cerber:**

- The odometry's scale and drift: walk a taped 5 m line and back, several
  times, with the phone placed; compare `dead_m` and the robot block's
  `walked_m` with the tape. That sets `--robot-odom-scale` and the drift.
- The IMU's yaw against the odometry's own yaw over a few turns on the
  spot: which one drifts less sets the turn's source.
- The phone's jitter and jumps when placed: the fused block's `rejected`
  over a few minutes of walking. Many: the phone's 5 cm is too tight.
- The gap: cover the phone's camera (tracking goes limited) for 1 s, then
  for 3 s, during a slow walk. Expect: covered 1 s, the robot holds still
  and walks on; covered 3 s, the walk ends at 2 s. Note how far the fused
  pose moved when the phone came back (the panel, or a stop for a jump).
- The delay of the odometry over SSH against the phone over the wifi: both
  are timed on arrival at the laptop, not when measured.

## Limits

- **Placing by itself was seen once with the real phone** (2026-11-28, the
  scan in docs/mapping.md, "With the real phone": the marker was placed from
  the saved place at once). Before that only on the bench, with
  fake-phone.py's scan and poses, in Chrome. Not tried: after an app restart
  on another day, and in a second saved place.
- **A place saved again after the map was made gives a new place id.** "Save
  this place" in a new session makes a new frame and a new id. medbot then
  says the phone is in another saved place than this map, and a real walk
  refuses (`nav/walk.py`). Tests or simulation only: not seen with the real
  phone. A map whose scan has no place id in its header cannot tell: there
  the dot goes to the wrong place, unseen. After you save the place again,
  scan and make the map again.
- **Seen with the real phone on the real robot** (2026-11-28): the phone,
  taped on Cerber, sent its pose to the drive page and the panel, next to the
  leg odometry, and two walks were measured (`docs/autonomy.md`). Before
  that the page was tried in Chrome against `fake-phone.py` and the first
  real scan's map.
- **The alignment is as good as the click.** A place 0.3 m off puts the whole
  walk 0.3 m off. A heading 5° off puts the marker 0.9 m off after 10 m.
  Stand still while you set it: medbot takes the phone's pose at that moment.
- **Drift is not corrected.** ARKit's position drifts with distance. Set the
  place again when the marker leaves the corridor. Tags that correct it are
  other work (`src/medbot/localize/`).
- **A mirrored map cannot be aligned.** The alignment turns and shifts; it
  does not mirror. Left and right of the first map were not checked against
  the real place (docs/mapping.md). If the marker turns left where you turn
  right, the map is mirrored.
- **The marker is the phone's camera, not the robot's centre.** The offset
  of the mount on the robot is not applied.
- **No scale.** The map and ARKit both work in metres. If the map's scale is
  wrong, the marker runs ahead or falls behind.
- **Anyone on the wifi can send a pose.** The format has no authentication.
  medbot takes datagrams from any sender on that port. One valid pose with
  a forged source address makes medbot send that address one ack a second
  for 10 minutes (about 600 small datagrams).
- **One phone.** The newest session wins.
- **`age` is the time since the laptop got the pose.** The delay inside the
  phone and on the wifi is not in it: the two clocks are not compared.
