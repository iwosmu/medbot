# Localisation: where the robot is on the floor map

Part of issue #7. The robot has no lidar. Its position comes from odometry,
and odometry drifts. Printed tags at known places, seen by the robot's own
camera, give absolute position fixes that remove the drift. The package
`src/medbot/localize/` finds the tags, turns each one into a fix, and fuses
the fixes with odometry. It gives one thing to the rest of medbot: the best
estimate of the robot's pose on the map.

Everything runs on the laptop. Nothing is installed on the robot, and this
package sends nothing to it.

## State (2026-11-28)

- Built and tested on the bench: detection, the pose chain, the filter, the
  calibration tool, the mount tool, the tag printer, the bench run.
- **No picture from the robot's camera has been used.** Every picture in the
  tests and in the bench run is drawn by `render.py` from a known camera.
- Reading RTSP was run once, against MediaMTX on this laptop (port 18554)
  with the bench video. It was not run against the robot's stream.
- The lens numbers, the camera's place on the robot, and the odometry drift
  figures are guesses until a person measures them (see "At the next robot
  session").

## Try it: the bench run

```bash
uv sync                                  # installs the "localize" group too
mkdir -p maps                            # the scan's map is not in git:
cp <where the map is>/scan-13-19-42.{yaml,png} maps/
uv run python -m medbot.localize bench   # about 10 s
```

It writes `out/localize/bench-run.png` (true path, odometry-only path, fused
path, the tags, the error over time), `bench-run.json` (the numbers),
`bench-camera.mp4` (what the simulated camera saw) and `bench-tags.yaml`.
`out/` and `maps/` are not in git.

What the run does:

1. It loads the real scan's map and picks a walk through free floor: 27 m
   between the two free places that are farthest apart. This small router is
   for the bench only. It is not medbot's planner.
2. It places tags on straight pieces of wall that the walk sees (5 on this
   map). These tags do not hang in the real building.
3. It simulates the walk at 0.3 m/s with drifting odometry: 3 % long, a turn
   of 0.35 degrees per metre, and noise. These figures are assumptions.
4. It draws the camera's pictures at 5 per second: lens distortion, body nod
   and roll of 1.5 degrees, motion blur, pixel noise. A tag behind a wall is
   not drawn. The real tags hang 2 cm and 2 degrees off their map places.
5. The pictures go through H.264 at 2 Mbit/s and come back through the same
   reader that reads a video file.
6. The filter gets a start pose (8 cm and 3 degrees wrong), the odometry
   increments, and each picture's fixes 0.25 s late. It never gets the true
   pose.

Result with the default seed (7):

| Camera and mount | Estimate | Mean error | Largest | At the end | Mean yaw error |
|---|---|---|---|---|---|
| any | odometry only | 1.20 m | 2.57 m | 2.57 m | 8.1 deg |
| calibrated | odometry + tags | 0.10 m | 0.44 m | 0.44 m | 1.7 deg |
| not calibrated (a lucky guess) | odometry + tags | 0.24 m | 0.44 m | 0.43 m | 3.5 deg |
| bad lens guess | odometry + tags | 0.54 m | 0.75 m | 0.70 m | 4.7 deg |

443 pictures, 199 tags found, 97 of them too small and 10 blurred, 91 fixes
used, 1 rejected (calibrated). The largest error is at the end of the walk:
the last 8 m are an open hall with no wall near enough for a tag. The
filter's own sigma grows there too.

The three cases:

- **Calibrated**: lens numbers within 0.5 % of the true ones, the mount
  within 1 cm and 0.6 degrees. The true error was inside 3 sigma for 100 %
  of the walk.
- **Not calibrated**: the guessed 70 degree lens with no distortion, and the
  default mount (2 cm, 1 cm and 3 degrees off). The simulated lens has strong
  distortion, and its focal length happens to be only 4 % from the guess.
  Inside 3 sigma for 99 % of the walk. **This is a lucky guess.**
- **Bad lens guess**: a 95 degree guess, 33 % off in focal length. Every
  distance to a tag is a third too short. The filter is told 10 %, so it is
  too sure: the true error was inside 3 sigma for only 53 % of the walk. For
  the first 30 s it was worse than odometry alone. Over the whole walk it
  was still better (0.54 m against 1.20 m), because the error of a fix stays
  bounded and odometry's does not.

The real lens is not known, so the real "not calibrated" case can be either
of the last two. Calibrate before trusting the pose. Other seeds (1, 2) gave
0.10 to 0.11 m calibrated and 0.16 to 0.19 m with the lucky guess.

Options: `--seed`, `--waypoints 1.0,2.0 4.0,2.0`, `--tags <tag map>`,
`--spacing`, `--map`, `--fps`, `--bitrate`, `--out`.

## For the code that needs the pose

```python
from medbot.localize.camera import Camera
from medbot.localize.frames import Mount
from medbot.localize.fusion import OdomIncrement, increment_between
from medbot.localize.localizer import Localizer, SourcePicker
from medbot.localize.tagmap import TagMap

loc = Localizer(TagMap.load("out/tags.yaml"), Camera.load("out/camera.yaml"), Mount.load("out/mount.yaml"),
                picker=SourcePicker(("arkit", "legs", "commanded")))
loc.set_pose(x, y, yaw)                          # the operator's start pose, map metres and radians
loc.odometry(OdomIncrement(stamp, dx, dy, dyaw, source="arkit"))   # as it comes
loc.frame(picture, stamp)                        # a BGR or grey picture and the time it was taken
est = loc.estimate()
```

`est` is plain data (`est.as_dict()` for JSON):

| Field | Meaning |
|---|---|
| `ok` | False until there is a start pose |
| `x`, `y`, `yaw` | the robot on the map: metres, radians counter-clockwise from +x |
| `cov`, `sigma_xy`, `sigma_yaw` | the uncertainty: 3x3 covariance, and 1 sigma in metres and radians |
| `stamp` | the time the pose is for |
| `sources` | what fed it in the last 5 s, e.g. `("arkit", "tags")` |
| `last_fix_stamp`, `last_fix_tag`, `distance_since_fix` | the last tag fix, and metres walked on odometry alone since |
| `fixes_accepted`, `fixes_rejected`, `rejected_in_a_row` | counts |
| `lost` | 5 or more fixes in a row, over at least 1.5 s, disagreed with the pose. Stop walking by yourself and ask the operator. One tag that is wrong in the tag map can cause this too: `loc.filter.rejections` shows which tag |

Rules of the interface:

- **Frames.** Map: x to the right of the map picture, y up the picture.
  Robot: x forward, y left; its origin is on the floor under the middle of
  the body.
- **Odometry is plain data.** An `OdomIncrement` is the step since the last
  one of the same source, in the robot's frame: `dx` ahead, `dy` left,
  `dyaw`, and the time at the end of the step. A source that gives poses
  (ARKit) uses `increment_between(pose_before, pose_now, stamp, "arkit")`.
  Only the step is used, so the source's own frame need not be the map.
- **One clock.** Odometry stamps and picture stamps must be on the same
  clock, the laptop's. `stream.frames()` uses `time.time()` minus a guessed
  delay; `frames(url, clock=time.monotonic)` changes the clock.
- **One source at a time.** Two sources at once would count every step
  twice. `SourcePicker` lets through the first live source in its order.
- **It works with odometry only.** Give a start pose; the uncertainty grows
  with the distance walked.
- **A rejected fix changes nothing.** It is counted, kept in
  `loc.filter.rejections` with the reason and by how many sigmas, and
  returned by `loc.frame()`. The pose is never reset silently: after
  `lost`, a person calls `set_pose` again.
- `fusion.py`, `frames.py` and the package import need numpy only. OpenCV
  loads when a `Localizer` is made.

### Odometry sources

| Source name | What | Role | Drift the filter assumes (`fusion.NOISE`) |
|---|---|---|---|
| `arkit` | an iPhone 16 Pro Max fixed to the robot, our own ARKit app: a pose 30 times a second with a tracking-state flag | main | 0.03 m and 0.7 deg per root metre |
| `legs` | the controller's leg odometry | second | 0.08 m and 2 deg per root metre |
| `commanded` | the speeds medbot sent, times the time | last resort | 0.20 m and 5 deg per root metre |

"Per root metre": the variances add up, so 0.08 m per root metre is 0.08 m
after 1 m and 0.25 m after 10 m. These figures are starting points. None was
measured on Cerber. A source can also send its own covariance (`cov`), or
`trust` below 1 when its tracking is limited: the noise grows by 1 / trust
squared, and under 0.3 `SourcePicker` falls back to the next source.

The phone's pose is the phone's, not the body centre's. When the robot turns,
a phone 0.2 m ahead of the centre moves sideways. Whoever makes the ARKit
increments must move the pose to the robot's origin first.

**With `medbot.nav`** (branch 7-autonomy-bench, read on 2026-11-28, not
imported here). Its `Pose2D` has the same frames and units as this package:
metres, radians, body x forward and y left, map x right and y up. Its
`PoseSample.at` is `time.monotonic()`, so read the camera with
`clock=time.monotonic`. A sample becomes an increment like this:

```python
from medbot.localize.fusion import Stepper
step = Stepper("arkit")                      # one per source
s = source.latest()                          # a medbot.nav PoseSample
inc = step(s.pose.x, s.pose.y, s.pose.yaw, s.at, ok=s.ok, frame=s.frame)
if inc is not None:
    loc.odometry(inc)
```

`Stepper` gives no increment for the first pose, and none across a change
of `frame` (a new ARKit session has a new origin). `ok=False` gives
`trust` 0.1, and `SourcePicker` then falls back to the next source.
`MapAnchor` is not needed on this path: the filter holds the map pose.

### Live in medbot: the fused pose (`nav/fused.py`)

The same `PoseFilter` runs live in medbot when it has both the phone
(`--phone-pose`) and the leg odometry (`--robot-odom`): the odometry's steps
(and the IMU's yaw) predict, the placed phone corrects as an absolute fix
(`update_pose`), weaker when its tracking is limited. It is not the
`Localizer` above: the phone is a fix there, not an odometry source, because
it is placed on the map. Tag fixes go into the same filter through
`FusedPose.tag(fix)`, but nothing reads the robot's camera live yet. The
walk, `/api/pose`'s `fused` block, the guessed numbers and what to measure
on Cerber: docs/position.md, "The robot's one pose".

## How a tag becomes a fix

```
robot on map = tag on map  x  (tag in camera)^-1  x  (camera on robot)^-1
                 tag map        detection             mount file
```

1. **Detection** (`detect.py`). OpenCV's ArUco detector with the AprilTag
   36h11 dictionary, corners refined to sub-pixel. For each tag: id, 4
   corners, the pose of the tag in the camera's frame, and quality figures.
   A detection is not used when the tag is small (side under 28 px), far
   (over 6 m), oblique (over 65 degrees), blurred (edges wider than 0.8 of a
   tag cell), cut by the picture's edge, does not fit a flat square (over
   2 px), or is not in the tag map. The reason is reported. All limits are
   fields of `DetectorOptions`.
2. **Two possible poses.** A square seen head-on from far away fits two poses
   almost equally: the true one, and one turned the other way. The tag's
   centre is nearly the same in both; its turn is not. So a fix always
   carries the tag's centre in the robot's frame (2 numbers). It carries the
   tag's turn (a third number) only when the second pose fits 2.5 times
   worse and the tag is at least 45 px wide. In the synthetic test at 3 m
   head-on, the centre was within 6 cm in every picture. With two or more
   tags in one picture, one joint solve over all corners settles the turn of
   each.
3. **Uncertainty.** Corner noise (0.5 px, or the fit error if larger) goes
   through the whole chain numerically. Added to it: the focal length's
   uncertainty from the camera file (1 % calibrated, 10 % guessed), and 4 cm
   and 3 degrees for how well a person places a tag.
4. **The filter** (`fusion.py`). An extended Kalman filter on (x, y, yaw).
   An odometry step moves the pose and grows the covariance. A fix shrinks
   it. A fix farther than the 99.9 % limit from what the filter expects is
   rejected. A fix is applied at the time its picture was taken: the filter
   keeps 3 s of odometry, goes back, applies the fix, and walks forward
   again. This matters because the stream is late.
5. **No start pose.** The first fix that carries the tag's turn sets the
   pose. Until then, odometry is dropped and `ok` is False.

## The tags

**Detector and licence.** `cv2.aruco` from the wheel
`opencv-python-headless` 5.1.0.95. OpenCV's licence is Apache 2.0 (the
wheel's metadata and its LICENSE-3RD-PARTY.txt). The wheel's packaging
scripts are MIT. The wheel also carries FFmpeg (LGPL), which we use to read
the video; we do not change it or pass it on. We use and do not sell or
redistribute any of them, so all are fine for our use. The AprilTag library
itself is not used: the 36h11 patterns come from OpenCV's own dictionary.
Other packages in the `localize` group: numpy (BSD-3-Clause), Pillow
(MIT-CMU), PyYAML (MIT).

**Print them.**

```bash
uv run python -m medbot.localize sheet --ids 0 1 2 3 4 5 --size 0.16     # out/localize/tags.pdf
uv run python -m medbot.localize sheet --tags out/tags.yaml             # one page per tag in a tag map
```

One A4 page per tag: the tag, a white margin one cell wide, centre marks, the
id under it, and a 100 mm bar. Print at 100 %, with "fit to page" off. Measure
the bar. Measure the black square too: its side, edge to edge, is the `size`
in the tag map. Print with this tool, so the patterns are the ones the
detector knows. Matt paper; no lamination (glare hides the tag).

A 160 mm tag is used up to about 5 m (it is 28 px wide there, for a lens of
about 70 degrees). For more range use A3 and a larger `--size`.

**Where to tape them.**

- On walls, at the camera's height: about 0.35 m above the floor (the
  centre). Flat, upright, not on a door that moves.
- On walls the robot **walks toward**: the end of a corridor, the wall
  opposite a doorway, both walls of a corner. The robot sees these head-on
  for a long time.
- A tag on a corridor's side wall is seen only at a steep angle and for
  about a metre of walking (1.5 to 2 m before the robot passes it). Use side
  walls where there is nothing else, and put them every 3 m then.
- One tag every 3 to 4 m of the way. The uncertainty grows about 0.25 m per
  10 m on leg odometry, less on ARKit.
- Where you can, two tags in one view (side by side, 0.5 to 1 m apart, or one
  above the other). Two tags fix the heading too.
- At places where the heading matters: before a doorway, before a turn.
- Not behind glass, not in direct lamp glare, not where smoke or people
  will hide them all. Every id once only.

**The tag map.** A YAML file, one entry per tag. The example is
`src/medbot/localize/example-tags.yaml` (`uv run python -m medbot.localize
example`). Real tag maps show a real place: keep them in `out/`.

```yaml
family: tag36h11
size: 0.16          # side of the black square, metres (default for all)
height: 0.35        # centre above the floor, metres (default for all)
tags:
  - {id: 0, x: 2.00, y: 0.00, facing: 180, note: end of the corridor}
```

`x`, `y`: the tag's centre in the floor map's metres. `facing`: degrees on
the map, the way the printed side looks, away from the wall (0 along +x,
90 along +y). To get `x` and `y`, measure with a tape from two walls or a
corner that the map shows. A tag placed 5 cm wrong moves every fix from it by
5 cm. A `facing` that is 5 degrees wrong moves the robot 26 cm sideways at
3 m, when the fix uses the tag's turn.

## The camera: intrinsics

Without calibration the lens is a guess: 70 degrees wide, no distortion.

```bash
uv run python -m medbot.localize board                       # out/localize/board.pdf, A4 on its side
uv run python -m medbot.localize calibrate calib.mp4         # writes out/localize/camera.yaml
uv run python -m medbot.localize calibrate rtsp://192.168.2.1:8554/test   # or straight from the stream
```

The board is a ChArUco board, 7 x 5 squares of 35 mm. A plain checkerboard is
not supported: ChArUco also works when part of the board is outside the
picture, which is needed to cover the corners. Print it at 100 %, measure one
square (`--square 0.0348` if it is not 35 mm), and glue it to something flat
and stiff.

The video: 30 to 60 s from the robot's stream, at the stream's own size
(1280x720). Move the board, not the robot. Show it near (0.3 m) and far
(0.8 m), tilted each way, and in every corner of the picture. Move slowly.

The tool keeps the views that differ, calibrates, and prints the fit error
(rms; under 0.5 px is good), how much of the picture the board visited, and a
verdict. It needs 8 views at least; 25 or more is good.

## The camera: its place on the robot

The mount file holds: `forward`, `left`, `height` (the lens in the robot's
frame, metres; height is above the floor while the robot stands), `tilt`
(up is positive), `roll`, `pan` (degrees). Without one, the default is a
guess: 0.30 m forward, 0.35 m high, level.

**Set it.** Stand the robot up, square to a wall. Tape the calibration board
to the wall, upright, in front of the camera. Measure: the distance from the
point on the floor under the middle of the body to the wall, and the height
of the board's centre above the floor.

```bash
uv run python -m medbot.localize mount rtsp://192.168.2.1:8554/test \
    --camera out/localize/camera.yaml --distance 1.00 --height 0.40 --write out/localize/mount.yaml
```

The pan it gives is only as good as how square the robot stands to the wall:
1 degree off square is 1 degree of pan. Use a floor line or measure both
front feet to the wall.

**Check it.** The same command with `--mount out/localize/mount.yaml` and no
`--write` prints the difference to the file. While walking, every picture's
report has `height_errors`: the height each tag is seen at, minus its height
in the tag map. The same error on every tag means the mount's height or tilt
is wrong. The robot's standing height changes with its posture: set the
mount in the posture it walks in.

## What accuracy to expect

All figures below are from synthetic pictures (a 160 mm tag, a lens of about
70 degrees with strong distortion, 1280x720). The real camera will differ.

| | Calibrated camera and measured mount | Guessed camera and mount |
|---|---|---|
| Robot position from one tag, seen from the side, at 1.5 m | 2 cm | not measured alone |
| The same at 3 m | 5 to 6 cm | about 10 % of the distance, more near the picture's edge |
| Robot heading from one tag seen from the side | 1 to 1.5 deg | several degrees |
| Tag seen head-on at 3 m | centre within 6 cm; heading from the filter, not from the tag | |
| Farthest usable tag | about 5 m | about 5 m |
| Bench walk of 27 m, mean error | 0.10 m | 0.24 m (focal guess 4 % off) to 0.54 m (33 % off) |

What the errors in each file do:

- **Focal length** wrong by 4 %: every distance to a tag is wrong by 4 %
  (12 cm at 3 m). Wrong by 33 %: 1 m at 3 m.
- **Distortion** ignored: tags near the picture's edge are placed some
  degrees off.
- **Pan** wrong by 1 degree: the heading is wrong by 1 degree, which is 5 cm
  sideways at 3 m. **Tilt or height** wrong: mostly harmless for x and y,
  and it shows in `height_errors`. **Forward** wrong by 2 cm: the pose is
  2 cm off along the heading.

The filter is told how good the camera file is (`focal_sigma`: 10 % for a
guess, about 1 % after calibration), so with a guessed lens it trusts each
fix less. That covers a guess that is up to about 10 % off. It does not
cover a guess that is 33 % off: then the pose is wrong by about 0.5 m and the
reported sigma is too small (the third bench case). Without calibration, do
not use the pose for walking by itself.

## Not verified against the real camera

- The lens: its field of view, its distortion, whether the stream crops or
  scales the sensor's picture.
- The mount: where the camera really is on Cerber, and how much it nods when
  the robot walks. The bench assumes 1.5 degrees.
- The stream: its bitrate, its delay (the bench assumes 0.25 s; `frames()`
  assumes 0.2 s), and how blurred a tag is while the robot turns.
- Detection on real pictures: lighting, glare on the paper, shadows.
- The odometry drift figures for ARKit, the legs and the commanded speeds.
- RTSP reading against the robot. It was run against MediaMTX on the laptop.
- The live loop on the laptop at 30 pictures a second. Detection took 2 to
  3 ms per picture here; the RTSP decode was not timed.

## At the next robot session

A person does these. Reading the camera does not move the robot, and this
package sends it nothing. The rules in section 4 of `docs/PLAN.md` hold.

1. Before joining the robot's wifi: `uv sync`, then print the board
   (`board`) and 6 to 10 tags (`sheet --ids 0 1 2 3 4 5 6 7`) at 100 %.
   Measure the 100 mm bar on each page, one board square, and one tag's black
   square. Glue the board to something stiff.
2. Switch the robot on and join its wifi. Stand it up.
3. Record the calibration video while a second person moves the board in
   front of the camera for 60 s (near, far, tilted, every corner):
   `ffmpeg -rtsp_transport tcp -i rtsp://192.168.2.1:8554/test -t 60 -c copy out/localize/calib.mp4`
4. `uv run python -m medbot.localize calibrate out/localize/calib.mp4`.
   Read the verdict. Record again if the rms is over 1 px or the cover is
   under 75 %.
5. Set the mount: the robot standing, square to a wall, the board on the
   wall. Measure the distance and the board's height. Run `mount ... --write
   out/localize/mount.yaml`. Measure the camera's height with a tape too and
   compare.
6. Tape the tags (see "Where to tape them"). Measure each tag's place and
   write the tag map in `out/`.
7. Check one tag: put the robot at a spot you measured, then
   `uv run python -m medbot.localize detect rtsp://192.168.2.1:8554/test --tags out/tags.yaml --camera out/localize/camera.yaml --mount out/localize/mount.yaml`.
   Compare `robot_on_map` with the tape measure. `height_errors` must be
   near zero.
8. Record 2 minutes of the stream while a person walks the robot past the
   tags with the vendor's pad or medbot's teleop, and note how many pictures
   have a usable tag (`detect` on the recording). This is the first real
   data for the limits in `DetectorOptions`.
9. Measure the stream's delay: point the camera at a clock that shows
   hundredths, and compare with the laptop's clock in the recording.

## Layout

| Path | What |
|---|---|
| `src/medbot/localize/fusion.py` | The filter and its plain data: `OdomIncrement`, `TagFix`, `Estimate`, `Stepper`. numpy only. |
| `src/medbot/localize/frames.py` | Frames, and the camera's place on the robot (`Mount`). numpy only. |
| `src/medbot/localize/localizer.py` | `Localizer` (all in one object) and `SourcePicker`. |
| `src/medbot/localize/detect.py` | Tags in a picture, with pose and quality. |
| `src/medbot/localize/pose.py` | From a detection to the robot's pose and to a fix. |
| `src/medbot/localize/camera.py`, `tagmap.py` | The camera file and the tag map file. |
| `src/medbot/localize/calibrate.py` | Intrinsics from a board video; the mount from the board on a wall. |
| `src/medbot/localize/sheet.py` | Tags and the board as true-size pages. |
| `src/medbot/localize/stream.py` | Pictures from RTSP (over TCP, newest picture only) or a video file. |
| `src/medbot/localize/render.py` | Draws tags and the board through a known lens. Tests and bench only. |
| `src/medbot/localize/bench.py` | The bench run. |
| `src/medbot/localize/example-tags.yaml` | An example tag map. |
| `tests/test_localize_*.py` | 56 tests. No robot, no real map, no network. |

Dependencies: the group `localize` in `pyproject.toml` (numpy,
opencv-python-headless, pyyaml, pillow), installed by default with `uv sync`.
The bench run and one test also need the `ffmpeg` program.
