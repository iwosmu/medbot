# medbot

Drive Cerber (a DeepRobotics Lite3) from a laptop: its camera live in the
browser, and walking with the keyboard or the on-screen pad.

What we are building overall, and in which order: [docs/PLAN.md](docs/PLAN.md).

Status: camera seen live on Cerber through medbot, 2026-11-28. Walking
tried against a stand-in robot on this laptop (see "Try it without the
robot"). The command bytes are the same as robot-bridge's, which walked
Cerber on 2026-11-26.

## How it works

```
 browser ──http/ws──► medbot (127.0.0.1:8000) ──UDP 43893──► Cerber's motion controller
    ▲                     │ starts
    └──WebRTC─── MediaMTX ◄──RTSP── Cerber's camera (rtsp://<robot>:8554/test)
```

- **Camera.** The robot's camera already sends H.264 over RTSP. MediaMTX
  passes it on to the browser over WebRTC, with no re-encoding. It opens the
  camera when the page opens and lets go about 10 s after the page closes.
- **Walking.** While a key is held, the page sends stick values (-1 to 1)
  ten times a second over one WebSocket. medbot turns each one into the
  robot's UDP datagrams at once.
- **Stops.** The robot gets a stop (3 zeros, then manual mode) when:
  the last key is let go; the tab loses focus or closes; no command comes
  for 300 ms (the dead-man); Space or STOP is pressed; medbot gets Ctrl-C.
- **Auto mode.** On our robot, velocities did nothing until it was in auto
  mode. So every velocity goes out with a heartbeat and the auto-mode frame,
  and every stop ends with the manual-mode frame. The robot is in auto mode
  only while medbot drives. `--no-auto-mode` turns this off.
- **Stand / Sit** is one toggle frame. medbot cannot see the posture. Look at
  the robot before you press it. It is refused while the robot walks.
- **Wrong network.** medbot refuses to send when this laptop is not on
  the robot's network (default: `--host`'s /24). Off the robot's wifi,
  `192.168.2.1` routes to the internet, and UDP would "succeed".
- **Watchdog (`--relay`).** With the watchdog running on the robot's own
  computer, medbot sends through it. It stops the robot when medbot goes
  silent, also when the laptop dies or loses wifi. See `onboard/README.md`.
  Built and tested on the laptop; not yet on the robot.
- **Map (`--map`).** `uv run medbot --map maps/room.yaml` shows a 2D floor map beside
  the camera. `scripts/scan-to-map.py` makes the map from an iPhone LiDAR scan (PLY).
  See [docs/mapping.md](docs/mapping.md). Seen in Chrome and WebKit with the first real
  scan, 2026-11-28. The robot's position is not on the map yet.
- **No login.** medbot listens on 127.0.0.1 only and refuses requests whose
  Host or Origin is not its own page. So no other web page in your browser
  can drive the robot.

The protocol notes are in `src/medbot/lite3.py`.

## Set up

Do this before you join the robot's wifi: that network has no internet.

```bash
uv sync
./scripts/get-mediamtx.sh     # once: MediaMTX into .tools/
uv run pytest                 # 75 tests, no robot needed
```

For the spotter (below), also once, with internet: `uv sync --group spotter`,
then start it one time so that it downloads its model into `.tools/` (42 MB).

## Run with Cerber

You need: a person at the robot with the vendor's pad or app, and an open
space. The first time, put the robot on a stand with its legs free.

1. Switch the robot on. Join its wifi (name and password on its warranty
   card). Check: `ping 192.168.2.1`.
   Over a cable into its Ethernet port, the controller is `192.168.1.120`:
   use `--host 192.168.1.120`. The camera may then be at another address:
   set it with `--camera`.
2. Check the camera without medbot: open `rtsp://192.168.2.1:8554/test` in VLC.
3. Start medbot:
   ```bash
   uv run medbot                  # robot at 192.168.2.1
   ```
   Open http://127.0.0.1:8000. The picture appears in a few seconds.
4. Stand the robot up: the vendor's app, or **Stand / Sit** on the page.
5. Hold **W** for a short step. Let go. The robot must stop.

| Key | Move |
|---|---|
| W / S | forward / back |
| Q / E | step left / right |
| A / D | turn left / right |
| Space | stop |

Full stick is 0.6 m/s forward, 0.3 m/s sideways, 1.0 rad/s turning. The
Speed slider sets 10 % to 100 % of that, in steps of 10. It starts at 30 %:
0.18 m/s forward. The page shows the speed it sends for the keys held, in
m/s or rad/s; with no key held it shows forward.

Above 50 % is not tried on the robot yet. Cerber has walked at up to
0.30 m/s only, and that is now 50 %. The page says so when the slider is
above 50 %. Try the higher speeds in an open space, a step at a time.

Change full stick with `--vx`, `--vy`, `--yaw`. The watchdog on the robot
clamps at the same three numbers unless you change its options, so a larger
full stick does nothing through it. All options: `uv run medbot --help`.

To take the robot back by hand, switch the vendor's app to manual mode.

## Try it without the robot

```bash
uv run medbot --host 127.0.0.1 --camera rtsp://127.0.0.1:8554/fake   # terminal 1
uv run scripts/fake-robot.py                                         # terminal 2
```

`fake-robot.py` prints every command it gets, decoded, and sends a moving
test picture as the camera. Seen working on 2026-11-28 in Chrome on macOS:
live picture; W and its release; D held, then the tab closed while turning;
Stop; Stand / Sit; Ctrl-C on medbot while walking; the dead-man (stop 308 ms
after the last command, socket left open). Each stop sent 3 zeros and manual
mode. Stand / Sit then Space, and a double click on Stand / Sit, sent one
toggle only, in Chrome and WebKit. A second toggle within 8 s is refused.

## The spotter: people in the camera picture

Issue #5, first step. It helps the person who drives to notice a person. It
can miss one, and it can box something that is not a person.

```bash
uv run --group spotter medbot --spot
```

A second process (`src/medbot/spotter.py`) reads the camera from medbot's
MediaMTX and runs a person detector on the newest frame. The page draws a
yellow box around each person and says "person seen" in the header. "Seen"
means 3 of the last 5 frames had a person; it ends after 5 frames with none.
With `--spot` the camera stays open while medbot runs, page open or not.

- `--spot-model NAME` picks the detector (default `yolo26m.pt`, an
  Ultralytics YOLO model trained on everyday pictures, COCO). A smaller one
  for a slower machine: `yolo26n.pt`.
- The spotter alone, on a file or a webcam, printing one JSON line for each
  frame: `uv run --group spotter python -m medbot.spotter --source clip.mp4`
- Without the robot: `uv run scripts/fake-robot.py --video clip.mp4` sends a
  video file as the camera.

Seen working on 2026-11-28 on a MacBook (Apple GPU), against the stand-in
robot sending a street picture: 4 people boxed, 14 frames a second, in
Firefox. Not tried on Cerber's camera. Not measured: how often it misses a
person lying down, in bad light, or seen from the robot's height.

**The best detector so far (2026-11-29)** is a `yolo26x` trained further on
the mine, the fallen-person and the everyday pictures (below), with the
pictures spoiled as a rescue does. Its weights are not in git (119 MB); they
are a release of this repository:

```bash
gh release download spotter-yolo26x-2026-11-29 --repo iwosmu/medbot --dir .tools
uv run --group spotter medbot --spot --spot-model .tools/yolo26x-spotter-2026-11-29.pt
```

On a 44-second clip from Cerber's own camera (a person lying on the floor of
a lit corridor, the robot walking up to them; a screen recording of the
page, 10 frames a second), the share of frames with a box on the person,
confidence 0.35:

| Detector | Far (first 10 s, the person under 0.5 % of the picture) | All 300 frames with the person in view | "Person seen" lights after |
|---|---|---|---|
| `yolo26m.pt` as it comes (the default) | 12 % | 70 % | 8.1 s |
| `yolo26m` trained on 2026-11-28 ("more data") | 69 % | 90 % | 0.4 s |
| `yolo26m`, the best of 2026-11-29 (in the release as `yolo26m-spotter-2026-11-29.pt`) | 72 % | 91 % | 0.6 s |
| `yolo26x`, the release | 94 % | 98 % | 0.4 s |

Close to the person all four box them in every frame. One clip, one person,
good light: no darkness.

**The runs of 2026-11-29, compared.** About twenty training runs were
compared, so the pictures that chose between them are not the pictures of
this table (`scripts/judge-spotter.py`: `--part choose` is PST900's four
held-back recordings, PST-RGB's recordings 24, 25, 67, 70, E-FPDS `valid/`
and 500 held-back COCO pictures; `--part report` is PST900 `test/`, PST-RGB's
recordings 23, 64-66, 68, 69, 71, E-FPDS `test/` and COCO val2017). On the
report pictures, measured once, average precision (1.0 is perfect) and in
brackets the part of the people boxed at confidence 0.35:

| Detector | PST900 test | PST-RGB, other robots | E-FPDS test (fallen) | COCO val2017 (larger people) |
|---|---|---|---|---|
| `yolo26m.pt` as it comes | 0.30 (22 %) | 0.45 (40 %) | 0.97 (89 %) | 0.88 (91 %) |
| `yolo26m` of 2026-11-28 ("more data", 20 epochs) | 0.80 (68 %) | 0.64 (51 %) | 0.99 (96 %) | 0.84 (89 %) |
| `yolo26m`, 10 epochs, last 4 averaged (`yolo26m-spotter-2026-11-29.pt`) | 0.81 (68 %) | 0.76 (59 %) | 0.99 (96 %) | 0.86 (90 %) |
| `yolo26m`, spoiled pictures, scaling 0.25 to 1.5 | 0.81 (62 %) | 0.66 (49 %) | 0.99 (96 %) | 0.85 (88 %) |
| `yolo26l`, spoiled pictures, 10 epochs | 0.78 (59 %) | 0.88 (70 %) | 0.99 (97 %) | 0.86 (90 %) |
| `yolo26x`, spoiled pictures, 20 epochs (`yolo26x-spotter-2026-11-29.pt`) | **0.88 (74 %)** | 0.80 (61 %) | 0.99 (98 %) | 0.86 (90 %) |

And on the clips from Cerber's camera:

| Detector | Lying person far away: frames with a box (95) | Two people standing: frames with a box on a reflection (294) | Time for a picture: Jetson, published / an M4 MacBook, measured |
|---|---|---|---|
| `yolo26m.pt` as it comes | 12 % | 9 | 14 ms / 75 ms |
| `yolo26m-spotter-2026-11-29.pt` | 72 % | 7 | 14 ms / 75 ms |
| `yolo26m`, spoiled pictures, scaling 0.25 to 1.5 | 98 % | 7 | 14 ms / 75 ms |
| `yolo26l`, spoiled pictures | 90 % | 6 | 17 ms / not measured |
| `yolo26x-spotter-2026-11-29.pt` | 94 % | 0 | 33 ms / 160 ms |

The `yolo26x` is the one to use: the best in the unseen mine recordings,
second on the other robots, no box on the reflection, 94 % on the far lying
person. It is the slowest: 6 pictures a second on an M4 MacBook, where the
`yolo26m` does 13. The default of `--spot-model` stays `yolo26m.pt` (it
downloads by itself); the trained weights are given by name.

On `main` the same weights, as an ONNX file, are the person detector of the
search, the lead to safety and the walk's people watch since PR #116
(`medbot.detect.person`, `scripts/get-person-model.sh yolo26x_spotter`): on
the operator's laptop, not on the robot. Through that module the clip above
gives 93 of the 95 far frames, where `main`'s YOLOX-s gives 0.

What the runs showed, each on the choose-on pictures:

- Two runs of one recipe differ by up to 0.04 (mine) and 0.07 (other robots)
  of average precision. Smaller differences were not believed.
- 10 epochs are better than 20 for `yolo26m`: on other robots the score
  peaks around epochs 5 to 11 and then falls by 0.07.
- Freezing the backbone is right: nothing frozen is worse on all four sets,
  only the head trained learns nothing.
- 12,000 COCO pictures in place of 4,000 make the mine worse (0.72 from 0.87).
- A larger model is better on other cameras; spoiling the pictures helps the
  larger models there (`yolo26x` 0.82 to 0.87 with it, 0.77 without).
- A wider scaling (0.25 to 1.5, `--scale`) lifted `yolo26m` on the far lying
  person from 88 % to 98 %, but not on the report pictures: one clip is one
  scene. Without the spoiled pictures it changed nothing on the choose-on
  pictures either. Worth a second look with more clips from Cerber.
- Other families: RF-DETR Medium (Apache-2.0, `rfdetr`) as it comes boxes
  96 % of fallen people where `yolo26m` boxes 89 %, but trained on our
  pictures it stayed about 0.1 behind in the mine (576 px square pictures;
  backbone frozen or not). RT-DETR-l with our recipe got worse on other robots and on everyday
  pictures than it was.
  The scripts for RF-DETR are not in the repo.

Not done: the same run once more with the choose-on recordings added
(`train-spotter.py --final`), and anything in the dark on Cerber's camera.

Measured on 2026-11-28 with `scripts/eval-spotter.py` on the test set of
E-FPDS (973 pictures from a patrol robot about 0.8 m tall, clean rooms and
good light; 391 fallen people, 830 upright), at confidence 0.35, the
spotter's default:

| Model | Fallen people boxed | Upright people boxed | Pictures with a fallen person that got any box | Boxes on no labelled person, per 100 pictures |
|---|---|---|---|---|
| `yolo26n.pt` | 58.8 % | 92.4 % | 66.2 % | 4.2 |
| `yolo26s.pt` | 87.2 % | 98.2 % | 94.8 % | 5.1 |
| `yolo26m.pt` | 88.7 % | 99.2 % | 95.1 % | 7.3 |
| `yolo26x.pt` | 91.3 % | 99.8 % | 95.9 % | 6.2 |

**Our validation set is PST900**: 885 pictures from a robot in a coal mine
and dark rooms, with 360 "survivors" (a person or a warm dummy, lying or
sitting) in 345 of them. Measured on 2026-11-28 with
`scripts/eval-spotter.py --set pst900`, at confidence 0.35:

| Model | Survivors boxed (IoU 0.5) | Survivors boxed loosely (IoU 0.3) | Pictures with a survivor that got any box | Boxes in pictures with no survivor, per 100 |
|---|---|---|---|---|
| `yolo26n.pt` | 22.5 % | 23.9 % | 27.5 % | 4.8 |
| `yolo26s.pt` | 30.8 % | 35.0 % | 39.7 % | 2.4 |
| `yolo26m.pt` | 35.8 % | 40.8 % | 45.8 % | 2.0 |
| `yolo26l.pt` | 40.6 % | 44.7 % | 49.3 % | 2.4 |
| `yolo26x.pt` | 47.5 % | 51.9 % | 56.5 % | 2.0 |

In the mine every model misses most survivors: the largest finds about
half, the smallest about a quarter. These detectors, as they come, are not
enough for a dark, cluttered place.

Where they fail is the survivor's size in the picture
(`scripts/sweep-spotter.py`; all 885 pictures, confidence 0.35, picture size
640, a loose box counted, IoU 0.3):

| Model | Small: under 1 % of the picture (101) | Medium: 1 to 5 % (117) | Large: over 5 % (142) |
|---|---|---|---|
| `yolo26n.pt` | 0 % | 3 % | 58 % |
| `yolo26s.pt` | 3 % | 18 % | 72 % |
| `yolo26m.pt` | 6 % | 29 % | 75 % |
| `yolo26l.pt` | 6 % | 31 % | 84 % |
| `yolo26x.pt` | 10 % | 42 % | 90 % |

Close to the person the larger models work; from far away none does. A
larger picture size (960, 1280) or a lower confidence moves these by a few
points, not more. So the robot has to come close, or the detector has to be
trained for such pictures.

**Next to the detectors of `assess/`.** `assess/` on `main` finds people
with RT-DETRv2 r50 at threshold 0.5, and can use RT-DETRv2 r18 and D-FINE.
`scripts/compare-assess-detectors.py` ran its detector code on the same
pictures with the same rule (2026-11-28). A confidence of one family is not
the confidence of the other, so each model is shown where it makes about 2
to 6 boxes in 100 pictures with nobody. PST900, all 885 pictures, a loose
box counted (IoU 0.3):

| Model (threshold) | Survivors found | Small | Medium | Large | Boxes in pictures with nobody, per 100 |
|---|---|---|---|---|---|
| `yolo26x` (0.15) | 56.9 % | 16 % | 48 % | 94 % | 4.4 |
| RT-DETRv2 r50 (0.5), the default of `assess/` | 51.9 % | 16 % | 41 % | 87 % | 4.3 |
| `yolo26x` (0.35) | 51.9 % | 10 % | 42 % | 90 % | 2.0 |
| D-FINE large (0.5) | 47.8 % | 13 % | 31 % | 87 % | 4.8 |
| `yolo26m` (0.15) | 47.2 % | 11 % | 37 % | 82 % | 6.1 |
| `yolo26m` (0.35), the spotter's default | 40.8 % | 6 % | 29 % | 75 % | 2.0 |
| D-FINE small (0.5) | 39.7 % | 13 % | 19 % | 76 % | 6.3 |
| RT-DETRv2 r18 (0.5) | 33.6 % | 7 % | 22 % | 62 % | 5.7 |

RT-DETRv2 r50 is between `yolo26m` and `yolo26x`. On E-FPDS's test set it
boxes 91.0 % of the fallen people and 99.3 % of the upright ones, with 11.1
boxes on no labelled person per 100 pictures (`yolo26x` at 0.35: 91.3 %,
99.8 %, 6.2; `yolo26m`: 88.7 %, 99.2 %, 7.4). A lower threshold does not
help it: at 0.15 it marks 90 % of the pictures with a survivor and makes 119
boxes in 100 pictures with nobody. The code and weights of RT-DETRv2 and
D-FINE are Apache-2.0. None of these four was trained further; the one
below was.

**A detector trained for the mine.** `scripts/train-spotter.py` trains
`yolo26m.pt` a little further on PST900's training recordings with a third of
E-FPDS's training pictures mixed in (20 epochs, 8 minutes on an RTX 4090).
Measured on 2026-11-28 on the 5 recordings of PST900 that the training never
saw (288 pictures, 125 survivors) and on E-FPDS's test set, at confidence
0.35 and picture size 640:

| Model | Mine: survivors boxed (IoU 0.5) | Mine: pictures with a survivor that got any box | E-FPDS: fallen boxed | E-FPDS: upright boxed |
|---|---|---|---|---|
| `yolo26m.pt` as it comes | 22.4 % | 30.4 % | 88.7 % | 99.2 % |
| `yolo26x.pt` as it comes | 33.6 % | 35.2 % | not run | not run |
| `yolo26m.pt` trained | 68.8 % | 73.6 % | 96.9 % | 96.1 % |

By size, on those unseen recordings (35 small, 61 medium, 29 large): the
detector as it comes finds 9 %, 16 % and 76 %; trained, 63 %, 67 % and
100 %. The trained one is best at picture size 640: at 960, the size it was
trained at, it boxes 52.8 % of the survivors, at 1280 32.0 %. Why is not
known.

No box in the 163 mine pictures with nobody, before or after. What this does
not show: the unseen recordings are from the same mine and rooms as the
training ones, and E-FPDS's test pictures are like its training ones. On
everyday pictures the trained detector is worse: in the library's street
photo it boxes 2 of 4 people (the one as it comes: 4). So it is not the
spotter's default. To use it: `medbot --spot --spot-model PATH/best.pt`.
A first try, with the library's own training settings, unlearnt people
altogether; the script's notes say what was changed.

**What the training cost and what it gave elsewhere** (2026-11-28,
confidence 0.35, picture size 640):

| Check | `yolo26m.pt` as it comes | `yolo26m.pt` trained |
|---|---|---|
| COCO val2017, everyday pictures: people of 1 % of the picture or more, boxed | 91.4 % | 61.3 % |
| COCO val2017: smaller people, boxed | 58.3 % | 18.9 % |
| PST-RGB, the 2,465 pictures that are not PST900's: survivors boxed (IoU 0.5) | 60.8 % | 70.7 % |
| PST-RGB, the building `b227` only (211 survivors) | 74.9 % | 82.0 % |
| PST-RGB: boxes in pictures with nobody, per 100 | 3.9 | 2.3 |

So the trained detector has unlearnt a third of the people in everyday
pictures: **do not use it where people stand and walk in good light.** In
other recordings of the mine project it gains 10 points, not the 46 it gains
on PST900's own unseen recordings.

**The second training: more kinds of pictures** (2026-11-28). `yolo26m.pt`
again, now also with PST-RGB's other recordings (`b227`, `no9_cell`,
`nexus5`, `no9_mine`, and `levine`, `biomed`, `stix` with nobody) and 4,000
of COCO's everyday pictures with all their classes
(`train-spotter.py --pstrgb ... --coco ...`; 27 minutes on an RTX 4090).
A second run added `--augment`. Confidence 0.35, picture size 640:

| Set | As it comes | First training | Second: more pictures | Second, with `--augment` |
|---|---|---|---|---|
| PST900, unseen recordings: survivors boxed | 22.4 % | 68.8 % | 68.0 % | 61.6 % |
| PST-RGB, `exyn` and `ghost` (never trained on): survivors boxed | 45.8 % | 57.8 % | 55.4 % | 52.2 % |
| E-FPDS test: fallen boxed | 88.7 % | 96.9 % | 95.7 % | 96.7 % |
| E-FPDS test: upright boxed | 99.2 % | 96.1 % | 98.8 % | 99.5 % |
| COCO val2017: larger people boxed | 91.4 % | 61.3 % | 89.4 % | 89.1 % |
| COCO val2017: smaller people boxed | 58.3 % | 18.9 % | 58.9 % | 54.7 % |
| COCO val2017: boxes on no labelled person, per 100 pictures | 15.3 | 6.9 | 19.3 | 15.6 |

"More pictures" keeps the people of everyday pictures and the gain in the
mine: it is the best single detector here. It is still not the spotter's
default: `medbot --spot --spot-model PATH/best.pt`.

Spoiled pictures (`scripts/spoil-spotter.py`: each picture made dark, noisy,
blurred by movement or hazy, at one fixed strength), part boxed:

| Set, detector | Clean | Dark | Noise | Blur | Haze | Dark and noise |
|---|---|---|---|---|---|---|
| PST900 unseen, as it comes | 22.4 % | 17.6 % | 20.0 % | 18.4 % | 21.6 % | 15.2 % |
| PST900 unseen, more pictures | 68.0 % | 33.6 % | 28.8 % | 44.8 % | 41.6 % | 23.2 % |
| PST900 unseen, with `--augment` | 61.6 % | 32.0 % | 34.4 % | 48.8 % | 52.8 % | 20.8 % |
| E-FPDS fallen, as it comes | 88.7 % | 66.8 % | 44.5 % | 55.5 % | 84.7 % | 12.3 % |
| E-FPDS fallen, more pictures | 95.7 % | 77.2 % | 69.6 % | 84.4 % | 95.4 % | 23.5 % |
| E-FPDS fallen, with `--augment` | 96.7 % | 81.8 % | 87.5 % | 94.6 % | 95.7 % | 40.2 % |

`--augment` helps in clean rooms when the picture is spoiled, and against
haze in the mine. It costs 6 points on the mine's clean pictures, and on
`exyn` and `ghost` it is no better spoiled than without it. One run of each:
8 survivors of 125 are those 6 points. Every detector loses a lot when a
dark picture gets darker and noisy.

**Two detectors together** (`scripts/stack-spotter.py`: every box of either,
overlapping ones merged). The one as it comes with the first training's:
PST900 unseen 68.8 %, `exyn`/`ghost` 63.5 %, COCO's larger people 91.6 %: the
better of the two everywhere, and the boxes on nobody of both added (COCO:
23.3 per 100 pictures). With "more pictures" in place of the first
training's, together gives little more than "more pictures" alone
(`exyn`/`ghost` 59.0 %, COCO 92.5 %).

**The datasets and what each is for.** None is in git; the scripts' notes
say where each comes from.

| Set | What it is | Trained on | To pick the epoch | To measure only |
|---|---|---|---|---|
| PST900 | a robot in a coal mine and dark rooms, 885 pictures | 23 recordings, 458 pictures | 4 recordings, 139 pictures | 5 recordings, 288 pictures, 125 survivors |
| E-FPDS | fallen and upright people from a patrol robot, clean rooms | each third picture of train/, 1,603 | each third of valid/, 392 | test/, 973 pictures |
| PST-RGB without PST900 | the same project: other rooms, tunnels and cameras, 2,465 pictures, 546 survivors | `b227`, `no9_cell`, `nexus5`, `no9_mine`, `levine`, `biomed`, `stix`: 1,499 pictures, 297 survivors (second training only) | no | `exyn`, `ghost`, `darpa_yt`: 966 pictures, 249 survivors |
| COCO val2017 | everyday pictures, 4,773 without a crowd | no | no | all: "does it still know people" |
| COCO train2017 | everyday pictures, every class marked | 4,000 chosen at random (second training only) | 500 others | no |

What no set here has: a camera 30 cm above the floor, rubble, smoke or dust
with people marked, and a person in other clothes than the yellow vest the
survivor wears in PST900 and PST-RGB. Most tunnels of PST-RGB are the same
mine as PST900's.

On E-FPDS the smallest model misses about 4 of 10 fallen people; from the small one
up, the models are close. These numbers are kinder than a rescue: no rubble,
smoke or dark, and the camera is higher than Cerber's. The dataset's test
set is for reporting only, not for tuning.

**Sightings.** A sighting is one stretch of time with a person in view. The
spotter keeps up to 3 pictures of each: the sharpest ones with the surest
box, at least a second apart, because a walking robot gives blurred frames.
They go to `sightings/` here (`--spot-save DIR` for another place), one
folder for each sighting, with the times and boxes in `sighting.json`. The
folder is not in git: these are pictures of people. The page lists the
sightings under the camera, the newest first, with the pictures, the time,
and a note the operator can write (kept as `note.txt` in the folder).
Sightings of earlier runs stay in the list. Seen working on 2026-11-28
against the stand-in robot sending a clip where people come and go, in
Firefox: a sighting for each stretch, the sharp frames kept and the blurred
ones not, a note typed and saved; typing W, A, S, D in a note sent nothing to
the robot. While the cursor is in a note, Space does not stop the robot: use
the STOP button.

Not built yet: the phone's camera, the
person's place on the map, the spotter on the robot's Jetson, the assessment.

The detector library (Ultralytics) has the AGPL-3.0 licence. That is fine
for our own use; check it before medbot is given to anyone else.

## Not known yet

From robot-bridge's first run, still open:

- What the robot does when commands stop with no zero (medbot crashed, wifi
  lost). Find out with `scripts/silence-test.py`, the robot on the stand.
- Whether the camera's address is the same over the Ethernet cable.
- Hold-to-move switches the robot to auto mode at every key press and back
  to manual at every release. robot-bridge's walk did this once per leg, not
  many times a second. Check on the stand that quick taps do not upset it.
- "Stop sent" means the datagrams left this laptop. UDP cannot tell whether
  the robot got them.
- The robot's wifi and SSH login still have the vendor's defaults. Anyone in
  range can join and send commands.
- Whether the map's left and right match the real space. Compare one door or corner.
- Which end of the scan is up is not detected; the positive end is taken (`--up` sets it).

Not built: Safari was not tried with medbot (robot-bridge's Safari fix is
copied in); the robot's own reports (who holds the pad) are not read.

## Layout

| Path | What |
|---|---|
| `src/medbot/lite3.py` | The robot's UDP commands. |
| `src/medbot/drive.py` | One driver at a time, the dead-man, stops. |
| `src/medbot/video.py` | Starts MediaMTX; passes the page's WebRTC request on. |
| `src/medbot/spotter.py` | Finds people in the camera picture; its own process. |
| `src/medbot/app.py` | The web server. |
| `src/medbot/static/` | The page: plain HTML, CSS, JavaScript. |
| `mediamtx.yml` | MediaMTX's configuration. |
| `scripts/fake-robot.py` | A stand-in robot for this laptop. |
| `scripts/eval-spotter.py` | Measures person detectors on the E-FPDS and PST900 pictures (issue #5). |
| `scripts/sweep-spotter.py` | PST900 in more detail: by picture size and by the survivor's size. |
| `scripts/compare-assess-detectors.py` | The detectors of `assess/` on the same pictures, with the same rule. |
| `scripts/judge-spotter.py` | Several detectors on the same pictures: one part to choose between training runs, another to report. |
| `scripts/stack-spotter.py` | Two detectors together, measured on the four sets. |
| `scripts/spoil-spotter.py` | The detectors on pictures made dark, noisy, blurred, hazy. |
| `scripts/train-spotter.py` | Trains a detector further on PST900 and E-FPDS, on a machine with a strong GPU. |
| `scripts/silence-test.py` | What the robot does when commands stop (issue #2). |
| `scripts/scan-to-map.py` | A LiDAR point cloud (PLY) to a 2D floor map (PNG + map_server YAML). |
| `src/medbot/static/map.js` | The floor map on the page. |
| `docs/mapping.md` | How to scan, make the map and show it. |
| `tests/room.py` | A generated room as a point cloud, for the map tests. |
| `onboard/` | The watchdog for the robot's own computer. |
| `docs/PLAN.md` | The master plan. |

Built from parts of `robot-bridge` (Cerber's command format, the MediaMTX
setup, the page's video code), rewritten smaller for one robot and one laptop.
