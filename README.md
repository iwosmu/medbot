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
- **Walking back after a lost link (the watchdog's `--walk-back`, issue #11).**
  The robot stops after 500 ms of silence. After 2 s more of silence it walks
  back the way it came, from a record of its last 10 s of movement, and stops
  as soon as the link is back. Then the page asks the person: stay in teleop,
  or let the robot look for connection for 3 s in a direction they choose (it
  comes back if it finds none). Until the answer, nothing drives the robot: a
  key that is still held does nothing, and Stand / Sit is refused. A rest of
  5 s with the link up starts a new record: the robot never walks back past
  a place where it stood and heard us. With the watchdog, medbot also stops
  sending when the watchdog has not answered for 0.5 s, and `--events FILE`
  writes each loss and what the robot did, one JSON object a line.
  **Seen in simulation only** (below), in Chrome: not on Cerber. The
  watchdog is not installed on the robot's own computer yet (we have its
  login since 2026-11-28; the steps are Part B of the plan). Until then,
  `scripts/staged-link-loss.py` runs it on the laptop with the real robot
  and stages the loss; a real wifi loss is not handled that way.
  The plan and what is open: `docs/plans/2026-11-28-link-loss-walk-back.md`.
- **Map (`--map`).** `uv run medbot --map maps/room.yaml` shows a 2D floor map beside
  the camera. `scripts/scan-to-map.py` makes the map from an iPhone LiDAR scan (PLY).
  See [docs/mapping.md](docs/mapping.md). Seen in Chrome and WebKit with the first real
  scan, 2026-11-28.
- **The phone on the map (`--phone-pose`).** `uv run medbot --map maps/room.yaml --phone-pose 47800`
  listens for the pose that our iPhone app (`phone/`, issue #7) sends, and shows it on the
  map with a heading, a trail and the tracking state. On a map made from a scan of our own
  app the phone places itself ("placed by itself from the saved place"); on any other map
  the operator sets where the phone is once ("The phone is here"). medbot answers the phone
  once a second, so the app can say whether the laptop hears it. See
  [docs/position.md](docs/position.md). Seen with the real iPhone on 2026-11-28, carried by
  hand: 30 poses a second over Tailscale, a 147 m walk that ended 0.36 m from its start, a
  room scan of 1.1 million points made into a map with no options, and after a restart of
  the app the phone found the saved place and stood within about 0.15 m of where it was.
  Not tried: the phone fixed to the walking robot. The app is on the branch
  `iwosmu/phone-app`, not on `main` yet.
- **The robot's own odometry (`--robot-odom`), bench only.** The robot's Jetson
  publishes its leg odometry as ROS 2 topics. `onboard/jetson_odom_reader.py` reads them
  there and prints JSON lines; medbot reads the lines from a file, from stdin, or from a
  command you give (`cmd:...`, your own SSH command). The page shows the robot as a
  second marker with its own trail, placed once after each stand-up ("The robot is here",
  or "From the phone" when the phone is placed and fixed on the robot). `/api/pose` has a
  `robot` block. See [docs/position.md](docs/position.md). Tried with a real 10-minute
  recording played at its pace; not against the live robot.
- **Walking by itself (issue #7), bench only.** `src/medbot/nav/` has a planner on the
  floor map and a follower that drives through the same `Driver` as the page; any teleop
  action ends its walk. `src/medbot/localize/` corrects the position with printed tags
  seen by the camera. `uv run python -m medbot.nav.bench` walks the stand-in robot on a
  map. Nothing on the page starts a walk. With the phone, the walk uses one position: the
  phone's pose on the map as `--phone-pose` places it and the page shows it (by itself from
  the saved place, or by the operator). medbot has one listener and one parser for the
  phone. The walk refuses to start, or stops, when the phone is not placed, the pose is
  older than 0.5 s, the tracking is not normal, or the place ids differ. See [docs/autonomy.md](docs/autonomy.md) and
  [docs/localisation.md](docs/localisation.md). None of it has run on Cerber.
- **Find and assess a person (issue #5).** `assess/` is its own uv project. It finds a
  person in video and assesses their state with Gemini, or with a local model when there
  is no internet. See [assess/README.md](assess/README.md).
- **No login.** medbot listens on 127.0.0.1 only and refuses requests whose
  Host or Origin is not its own page. So no other web page in your browser
  can drive the robot.

The protocol notes are in `src/medbot/lite3.py`.

## Set up

Do this before you join the robot's wifi: that network has no internet.

```bash
uv sync
./scripts/get-mediamtx.sh     # once: MediaMTX into .tools/
uv run pytest                 # 851 tests, about 3 minutes, no robot needed
```

If `uv sync` refuses `exclude-newer = "7 days"` in `pyproject.toml`, the uv is too old:
run `uv self update`. It was tried with uv 0.11.30. With that setting uv takes a package
version only after it has been public for 7 days. `get-mediamtx.sh` checks the download
against a pinned SHA-256 and refuses a file that does not match.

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

The page has the panel's look (it loads `static/panel/tokens.css`). The
controls are on the left: STOP, always in sight, the pad, Speed and
Stand / Sit. The camera and, with `--map`, the floor map fill the rest. On a
phone the page is one column, and STOP stays at the top when you scroll.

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

### A lost link, without the robot

```bash
uv run scripts/fake-robot.py --floor                                                          # terminal 1
uv run medbot --host 127.0.0.1 --relay 127.0.0.1:43990 --camera rtsp://127.0.0.1:8554/fake   # terminal 2
```

Open http://127.0.0.1:8000 and, next to it, http://127.0.0.1:8001: a picture
of the floor. The link ends 2 m ahead (`--edge`). Hold W. The real watchdog
runs in the first terminal with a simulated robot behind it. `--strip 1`
makes the dead zone a strip 1 m wide, so "look for connection" can find the
link on its far side.

Seen on 2026-11-28 in headless Chrome, with `--edge 0.5`: W held across the
edge, the robot stopped 7 cm past it, walked back 15 cm and stood inside; the
question appeared; W, still held, did nothing; "Stay in teleop" gave the pad
back; "Look for connection, Forward" walked to 0.45 m past the edge, came
back and asked again; Space during a look inside the coverage ended it at
once. **STOP cannot end a look once the robot is outside the coverage**: no
stop reaches it there. The look ends by time, or when the link is found.

`uv run scripts/walk-back-sweep.py` runs the same thing thousands of times
with an imperfect robot. What it shows, at 0.3 m/s: the walk back after a
loss works for every robot tried. "Look for connection" comes back only when
the robot keeps its heading: with a turn of 0.05 rad/s by itself a 3 s look
still comes back, a 5 s look does not. At 0.6 m/s (`--speed 0.6`) both get
worse. That is why the page's look is 3 s and never faster than 0.3 m/s.
The numbers of the real Lite3 are not measured yet.

## The operator panel (`/panel`)

![The panel on the first real scan: the space in 3D, four tags, the menu](docs/panel/img/panel-real-map.jpg)

A second page of medbot (issue #1): a menu on the left, the scanned space in
3D on the right. The operator sees the LiDAR map, drags incident tags onto
it (fire, injured person, hazard, blocked path, access point, note), names
and edits them, and walks a Cerber through the space by clicking on the
floor. The page shows battery use and signal strength and keeps a mission
log.

**It is a simulation.** The Cerber on this page is a twin inside medbot.
Nothing here knows where the real robot is (#7) and nothing here can move
it: the page never opens the drive socket, and a whole session of twin
commands sends the robot no datagram (`tests/test_panel_safety.py`). The
battery and the signal are models, each marked "simulated"; only the
laptop's own wifi reading says "measured". Stop and Space on this page stop
the twin, not Cerber: the robot's STOP is on the drive page.

```bash
uv run medbot --host 127.0.0.1 --no-video --map maps/room.yaml   # then http://127.0.0.1:8000/panel
```

- **The map** is the one of `--map`. Made with `scripts/scan-to-map.py --cloud`,
  the scan is also drawn as a point cloud ([docs/mapping.md](docs/mapping.md),
  section 5); without the cloud the walls are low blocks.
- **A click on the floor** walks the twin there, around what is in the way,
  at 0.3 m/s. 1× to 8× makes simulated time faster. A click where it cannot
  stand is moved to the nearest free place within 0.75 m, or refused; the
  line at the foot of the menu says which.
- **Tags.** Drag one from the menu onto the map and name it. A click on its
  pin opens it in the list: name, type, status, outcome, note. Drag the pin
  to move it. The Access point tag is where the signal comes from. A tag
  does not change where the twin may walk.
- **What is kept.** Incidents and the mission log are files under
  `--data-dir` (default `~/medbot-data/missions`): they are there after a
  reload and after a restart of medbot. The twin starts again with medbot:
  its place, battery and odometer are not kept.
- **Mock mode.** `/panel?mock=1` asks the server for nothing: a small
  built-in room, a twin that walks a straight line to each click, incidents
  kept in the page. For work on the page with no map.
- **Next to the drive page.** The drive page has a link to the panel and the
  panel one back. One tab drives the real robot at a time; the panel is
  never that tab, so both can be open.

Seen on 2026-11-28 in headless Chromium on the first real scan (25 × 23 m,
1.1 M points), with real pointer events: the whole flow above, a reload, and
a restart of medbot. What the packages are built against:
[docs/panel/CONTRACTS.md](docs/panel/CONTRACTS.md). More pictures:
[mid-walk](docs/panel/img/panel-walk.jpg), [a tag open for editing](docs/panel/img/panel-tags.jpg),
[from the top](docs/panel/img/panel-top.jpg).

## Not known yet

From robot-bridge's first run, still open:

- What the robot does when commands stop with no zero (medbot crashed, wifi
  lost). Find out with `scripts/silence-test.py`, the robot on the stand.
- Whether the real Lite3 comes back the same way when its commands are replayed
  backwards, and how much it turns by itself while it walks. Until that is
  measured, the walk back is a result from simulation.
- Whether the robot minds the heartbeat numbers the watchdog sends by itself
  during a walk back, and whether the vendor's pad wins against a walk back.
- Whether the camera's address is the same over the Ethernet cable.
- Hold-to-move switches the robot to auto mode at every key press and back
  to manual at every release. robot-bridge's walk did this once per leg, not
  many times a second. Check on the stand that quick taps do not upset it.
- "Stop sent" means the datagrams left this laptop. UDP cannot tell whether
  the robot got them.
- The robot's wifi and SSH login still have the vendor's defaults, and the controller's
  UDP port is open on every interface of the robot. Anyone in range can join and drive it,
  around medbot and the watchdog ([docs/security.md](docs/security.md)).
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
| `src/medbot/app.py` | The web server. |
| `src/medbot/static/` | The page: plain HTML, CSS, JavaScript. |
| `mediamtx.yml` | MediaMTX's configuration. |
| `scripts/fake-robot.py` | A stand-in robot for this laptop. |
| `scripts/silence-test.py` | What the robot does when commands stop (issue #2). |
| `src/medbot/sim.py` | A robot on a flat floor and the real watchdog against it, on a fake clock. |
| `src/medbot/floor.py` | The same on real UDP and in real time, for the page; a picture of the floor. |
| `scripts/walk-back-sweep.py` | How often an imperfect robot gets back into coverage. |
| `scripts/staged-link-loss.py` | The watchdog on the laptop with the real robot; the link loss is staged. |
| `src/medbot/events.py` | Link events as JSON lines (`--events`), for the mission database. |
| `docs/plans/` | Plans of single pieces of work. |
| `scripts/scan-to-map.py` | A LiDAR point cloud (PLY) to a 2D floor map (PNG + map_server YAML). |
| `src/medbot/static/map.js` | The floor map on the page. |
| `docs/mapping.md` | How to scan, make the map and show it. |
| `src/medbot/phonepose.py` | Listens for the phone's pose and puts it in the map's frame. |
| `scripts/fake-phone.py` | A stand-in for the iPhone app: sends poses in the same format. |
| `docs/position.md` | How to see the phone, and the robot's own odometry, on the map. |
| `src/medbot/nav/odom.py`, `src/medbot/static/robot.js` | The robot's own odometry (`--robot-odom`): the reader of its lines, its place on the map, its marker. |
| `onboard/jetson_odom_reader.py` | Runs on the robot's Jetson: subscribes to the odometry topics and prints JSON lines. |
| `scripts/replay-odom.py` | Plays an odometry recording at its pace, for the bench. |
| `src/medbot/nav/` | Walking by itself: pose sources, planner, follower, bench run. |
| `src/medbot/localize/` | Position fixes from printed tags, fused with odometry. |
| `docs/autonomy.md`, `docs/localisation.md` | How those two work, and what is unverified. |
| `scripts/capture-reports.py`, `scripts/capture-phone-pose.py` | Listen-only recorders for the robot's reports and the phone's pose. |
| `onboard/medbot_reports.py` | A relay for the robot's own reports. Not installed. |
| `assess/` | Find a person in video and assess their state. |
| `src/medbot/panel/` | The operator panel's wiring: the page at `/panel`, the point cloud's routes. |
| `src/medbot/twin/` | The simulated Cerber of the panel: where it may stand, planner, follower, battery and signal models, `/ws/twin`. |
| `src/medbot/incidents/` | Incidents, the mission log (a JSONL file under `--data-dir`), the laptop's wifi reading. |
| `src/medbot/static/panel/` | The panel's page: `main.js`, `api.js`, `state.js`, the menu, the 3D scene, the Cerber model. |
| `src/medbot/static/vendor/three/` | three.js, kept in the repo: the robot's wifi has no internet. |
| `docs/panel/CONTRACTS.md` | What the panel's packages are built against. |
| `docs/panel/img/` | Pictures of the panel. |
| `tests/test_panel_safety.py` | The panel sends the robot nothing and leaves the drive page alone. |
| `tests/room.py` | A generated room as a point cloud, for the map tests. |
| `onboard/` | The watchdog for the robot's own computer. |
| `docs/PLAN.md` | The master plan. |
| `docs/security.md` | Threat model, what listens where, scans, fixes, what is open. |
| `.github/workflows/security.yml` | Tests, dependency audit, secrets scan and static analysis on every PR and push to `main`. |

Built from parts of `robot-bridge` (Cerber's command format, the MediaMTX
setup, the page's video code), rewritten smaller for one robot and one laptop.
