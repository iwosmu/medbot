# medbot operator guide

The full reference: every option, what was seen on Cerber and what is still open. The short tour is the [README](../README.md).

medbot is the operator's side of Cerber, a DeepRobotics Lite3 four-legged
robot. It runs on a laptop and shows, in a browser: the robot's camera, the
keys to walk it, a floor map made from an iPhone LiDAR scan, the mission in
3D, and the conversation with the person the robot found. When the link to
the laptop is lost, a watchdog on the robot stops it, walks it back and asks
the person what to do.

| In this repo | What |
|---|---|
| `src/medbot/` | The laptop's side: the drive page (`/`), the operator panel (`/panel`), the voice link, the hub, the medic fleet. |
| `onboard/` | What runs on the robot: the watchdog, the odometry reader, the phone bridge, the way to reach the robot beyond its own wifi. |
| `phone/` | Our iPhone app. Fixed on the robot it is the robot's eyes: its pose, a LiDAR scan, what is ahead, the voice. |
| `assess/` | Its own project: find a person in video and assess their state. |
| `docs/` | One page for each part; this guide is the way in. The plan and its order: [PLAN.md](PLAN.md). |

## Rules for the real robot

Cerber is a robot that walks.

- A person stands at the robot with the vendor's pad or app, in an open space.
- **Do not drive the real robot with the panel (`/panel`) open.**
- **No `--fleet` with the real robot.**
- **No `--walk-back` on the floor** until the new watchdog is on the robot
  and one run is seen with a person at the pad.
- No driving beyond the robot's own wifi unless the watchdog runs on the
  robot ([onboard/remote/README.md](../onboard/remote/README.md)).

The three in bold were set "until the fixes are merged" (issue #10). Two of
the fixes are merged: PR #50 (the panel's nearest-place searches run in
their own process and no longer hold up a STOP,
[places.md](places.md)) and PR #49 (no stop is refused or dropped
with `--fleet`, `tests/test_fleet_stops.py`). Neither fix was seen with the
real robot, and issue #10 still lists the panel rule and the walk-back rule.

## What works, and where it was seen

Each part says how far it got: **on Cerber** (the real robot), with a
**stand-in robot** on the laptop (`scripts/fake-robot.py`), in
**simulation**, or in **tests only**. Nothing is called "seen" that was not.

| Part | Seen where | Read more |
|---|---|---|
| The camera in the browser | **On Cerber**, live, 2026-11-28 | [How it works](#how-it-works) |
| Drive from the page: stand up, walk, stop | **On Cerber**, 2026-11-28. Above 50 % of the Speed slider: not tried on the robot | [Run with Cerber](#run-with-cerber) |
| Stop on a lost link (the watchdog, `--relay`) | **On Cerber**, started by hand, 2026-11-28: it stopped the robot after a staged cut and on 9 real link breaks. It does not start at boot yet | [link-loss.md](link-loss.md) |
| Walk back after a lost link (`--walk-back`) | **On Cerber once**, with a staged cut: 3.34 m back after 2.47 m forward, too far. The fix (slower, in legs) is seen with the stand-in robot only | [link-loss.md](link-loss.md) |
| The robot beyond its own wifi (guest wifi and Tailscale) | **On Cerber**, 2026-11-28: the camera and the odometry; driven through it with the watchdog | [onboard/remote/README.md](../onboard/remote/README.md) |
| A floor map from an iPhone LiDAR scan (`--map`) | A real scan, on the page in Chrome and WebKit. Left and right are not checked against the real space | [mapping.md](mapping.md) |
| The phone on the map (`--phone-pose`) | The real iPhone, carried by hand: a 147 m walk that ended 0.36 m from its start. Also taped on the walking Cerber, 2026-11-28 | [position.md](position.md) |
| The robot's own odometry on the map (`--robot-odom`) | **On Cerber**, live, 2026-11-28. Its scale is not checked against a tape | [position.md](position.md) |
| The operator panel (`/panel`) | Headless Chromium on the first real scan. A simulation, unless medbot is started with the real robot's options | [panel.md](panel.md) |
| Places, rooms, floors, the fire drill | The laptop's browser with the stand-in robot. Not on Cerber | [places](places.md), [floors](floors.md), [drill](drill.md) |
| Walk to a clicked point (`--allow-walk`) | Stand-in robot. docs/autonomy.md says in one place that no real walk was made, and in others records walks on Cerber, 2026-11-29, that ended early: one on a late pose, one on a watchdog that did not answer | [autonomy.md](autonomy.md) |
| Search a room for a person (`--allow-search`) | Simulation and stand-in robot; docs/search.md says no real mission was run. One search leg on Cerber, 2026-11-29, ended close in front of a glass wall that nothing on the robot saw | [search.md](search.md) |
| Lead a person to safety (`--allow-lead`) | Simulation and stand-in robot. Never run on the robot | [lead.md](lead.md) |
| Explore a building and find a person | Simulation only | [autonomy.md](autonomy.md) |
| Find and assess a person (`assess/`) | One Mac, test video; Gemini against a live account. Not joined to the page | [assess/README.md](../assess/README.md) |
| The voice link and the interview as text | A browser tab as the phone, synthetic voices, the real Gradium | [voice.md](voice.md) |
| Cerber talks by itself | A browser tab as the phone, the real Gradium and Gemini; one conversation with a person | [voice.md](voice.md) |
| The interview with no connection | The bench, all on 127.0.0.1. Not run with a person, not on a phone | [voice.md](voice.md) |
| The iPhone app (`phone/`) | The real iPhone: pose, camera, scan, the saved place. Its voice link and its interview: not run on the phone | [phone/README.md](../phone/README.md) |
| The hub: plugins, and tools for agents | Tests only | [ARCHITECTURE.md](ARCHITECTURE.md) |
| The medic fleet (`--fleet`) | Simulated robots only. No SMS was sent | [FLEET_SETUP.md](FLEET_SETUP.md) |

## Set up

Do this before you join the robot's wifi: that network has no internet.

```bash
uv sync
./scripts/get-mediamtx.sh     # once: MediaMTX into .tools/
uv run pytest -m "not slow"   # the fast run while you work: about 1 minute, no robot needed
uv run pytest                 # every test, about 4 minutes: before a merge into main (CI runs this)
```

If `uv sync` refuses `exclude-newer = "7 days"` in `pyproject.toml`, the uv is too old:
run `uv self update`. It was tried with uv 0.11.30. With that setting uv takes a package
version only after it has been public for 7 days. `get-mediamtx.sh` checks the download
against a pinned SHA-256 and refuses a file that does not match.

For a demo, once on the operator's laptop (it needs the internet and `gh` signed in):

```bash
scripts/get-person-model.sh yolox_s yolo26x_spotter   # the person detectors; yolo26x_spotter is ours, 213 MB, from this repository's release
uv run python -m medbot.detect.evaluate               # loads the trained one once: about 13 s the first time on a Mac, under 1 s after
```

With `--allow-walk` medbot then says `medbot: person detector: yolo26x_spotter` at its
start. `yolox_s` there means the file is missing or the laptop has no fast way to run
the model (Apple's CoreML, or an NVIDIA GPU). Do the first load before the demo: it
prepares the model for the Mac's GPU and keeps the result in `.tools/models/coreml-cache/`.

MediaMTX's API (`127.0.0.1:9997`) needs a password, also on this laptop. medbot
makes a new one each run and gives it to the MediaMTX it starts. To call the API
by hand, start medbot with `MEDBOT_MEDIAMTX_PASS=<a password>` and use the user
`medbot`. After a pull that changes `mediamtx.yml`, restart medbot: MediaMTX
reads the changed file at once, and the old medbot does not know the new rules.

Only some parts need more: `ffmpeg` (the stand-in robot's test picture, and
recording), `node` (the pages' own tests: `node --test tests/*.test.cjs
tests/*.test.mjs`), Xcode and `xcodegen` (the iPhone app,
[phone/README.md](../phone/README.md)). `assess/` has its own `uv sync`.

## Try it without the robot

Everything here stays on 127.0.0.1. Nothing can reach Cerber.

**The operator panel on a made-up floor.** Works from a clean clone:

```bash
uv run medbot --direct-insecure --host 127.0.0.1 --no-video --port 8130 --map examples/demo-floor/demo-floor.yaml
```

Open http://127.0.0.1:8130/panel. Click the floor to walk the simulated
Cerber, drop tags, press **Search this room**, **Lead to safety** or the
fire drill, switch the floor. `/panel?theme=ops` is the dark look. What
each card does: [panel.md](panel.md). The hall from the demo video and the
event's data: [DEMO.md](DEMO.md).

**The drive page with a stand-in robot:**

```bash
uv run medbot --direct-insecure --host 127.0.0.1 --camera rtsp://127.0.0.1:8554/fake   # terminal 1
uv run scripts/fake-robot.py                                         # terminal 2
```

Open http://127.0.0.1:8000. `fake-robot.py` prints every command it gets,
decoded, and sends a moving test picture as the camera. Seen working on
2026-11-28 in Chrome on macOS: live picture; W and its release; D held, then
the tab closed while turning; Stop; Stand / Sit; Ctrl-C on medbot while
walking; the dead-man (stop 308 ms after the last command, socket left
open). Each stop sent 3 zeros and manual mode. Stand / Sit then Space, and a
double click on Stand / Sit, sent one toggle only, in Chrome and WebKit. A
second toggle within 8 s is refused.

**A lost link:**

```bash
uv run scripts/fake-robot.py --floor                                                          # terminal 1
uv run medbot --relay-insecure --host 127.0.0.1 --relay 127.0.0.1:43990 --camera rtsp://127.0.0.1:8554/fake   # terminal 2
```

Open http://127.0.0.1:8000 and, next to it, http://127.0.0.1:8001: a picture
of the floor. The link ends 2 m ahead. Hold W: the real watchdog stops the
stand-in robot, walks it back and the page asks what to do
([link-loss.md](link-loss.md)).

**The medic fleet, on a Mac:** double-click
[Open MedBot Preview.command](../Open%20MedBot%20Preview.command). Three
simulated robots; the sign-in codes come in Terminal
([FLEET_SETUP.md](FLEET_SETUP.md)).

`uv run scripts/sim-live.py` starts all of it at once, but on
`spaces/space-v1`, which is not in git: `maps/`, `spaces/` and scans show a
real place. Make your own with [mapping.md](mapping.md).

## Run with Cerber

You need: a person at the robot with the vendor's pad or app, and an open
space. The first time, put the robot on a stand with its legs free.

1. Switch the robot on. Join its wifi (name and password on its warranty
   card). Check: `ping 192.168.2.1`.
   Over a cable into its Ethernet port, the controller is `192.168.1.120`:
   use `--host 192.168.1.120`. The camera may then be at another address:
   set it with `--camera`.
2. Check the camera without medbot: open `rtsp://192.168.2.1:8554/medbot` in
   VLC, user `medbot`, the password in `~/.config/medbot/camera.pass`
   (onboard/README.md, "The camera's password"). On Cerber a firewall rule
   (at boot) lets only loopback and the Jetson reach port 8554, so from the
   wifi this check needs the laptop's rule (onboard/README.md, "Close the
   camera port 8554").
3. Start medbot:
   ```bash
   MEDBOT_CAMERA_PASS_FILE=~/.config/medbot/camera.pass uv run medbot --direct-insecure   # robot at 192.168.2.1
   ```
   medbot refuses a camera beyond the laptop with no password;
   `--camera-insecure` reads one anyway (a closed network).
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

## How it works

```
 browser ──http/ws──► medbot (127.0.0.1:8000) ──UDP 43893──► Cerber's motion controller
    ▲                     │ starts
    └──WebRTC─── MediaMTX ◄──RTSP── Cerber's camera (rtsp://<robot>:8554/medbot)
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
  silent, also when the laptop dies or loses wifi
  ([link-loss.md](link-loss.md), [onboard/README.md](../onboard/README.md)).
  A shared key on the relay link is required (`MEDBOT_RELAY_KEY_FILE` or
  `--relay-key-file` here, `--key-file` on the watchdog); `--relay-insecure`
  and the watchdog's `--insecure-no-key` are for a bench. A sender list
  (`--allow-from`) is optional. See "Who may send" in `onboard/README.md`.
  Direct mode (no `--relay`) needs `--direct-insecure`: the vendor's frames
  carry no key.
- **A stop that fails stays due.** When a stop, or a write while the robot
  walks, does not leave the laptop in full, medbot counts the robot as
  walking. It refuses stand/sit and sends the stop again every 100 ms until
  one goes out. The watchdog does the same towards the controller.
- **No login.** medbot listens on 127.0.0.1 only and refuses requests whose
  Host or Origin is not its own page. So no other web page in your browser
  can drive the robot. (`--fleet` adds a sign-in; see below.)

The protocol notes are in `src/medbot/lite3.py`. What can reach medbot and
the robot, and what is still open: [security.md](security.md).

## The parts

Each part is off until its option is given. The state of each is in the
table above; the numbers, the limits and what was seen are in its page.

### When the link is lost

- **The stop (`--relay`).** The watchdog on the robot stops it after 500 ms
  of silence.
- **The walk back (the watchdog's `--walk-back`, issue #11).** After 4 s
  more of silence the robot walks back the way it came, slowly and in legs,
  until the link is back. Then the page asks the person: stay in teleop, or
  look for connection in a direction they choose. `--events FILE` writes
  each loss and what the robot did.
- **The phone holds it (the watchdog's `--phone-link`).** While the phone on
  the robot interviews a person, the robot stays. The phone never starts a
  movement ([phone-robot-link.md](phone-robot-link.md)).

All three, and how to see them on the laptop: [link-loss.md](link-loss.md).

### The map and where the robot is

- **Map (`--map FILE.yaml`).** `scripts/scan-to-map.py` makes a 2D floor map
  from an iPhone LiDAR scan (PLY); the page shows it beside the camera
  ([mapping.md](mapping.md)).
- **The phone on the map (`--phone-pose 47800`).** The pose our iPhone app
  sends, with a heading, a trail and the tracking state. On a map made from
  our own app's scan the phone places itself; on any other map the operator
  sets it once. `--phone-scan 47801` takes a scan from the app and makes it
  the map with no restart; `--announce` lets the app find the laptop;
  `--phone-pose-from ADDR[,ADDR]` takes poses only from the phone's
  addresses or networks (recommended: `100.64.0.0/10,169.254.0.0/16,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16`,
  i.e. Tailscale, the USB cable and the wifi); it is required unless
  `--phone-pose` listens on `127.0.0.1`
  ([position.md](position.md), [phone/README.md](../phone/README.md)).
- **The robot's own odometry (`--robot-odom SOURCE`).**
  `onboard/jetson_odom_reader.py` reads the leg odometry on the robot's
  Jetson; the page shows the robot as a second marker
  ([position.md](position.md)).
- **Places, rooms, floors.** Files beside the map: `<map stem>.places.json`
  (exits, ways in, AED, Stop the bleed kit; the panel says the nearest by
  path), `<map stem>.areas.json` (rooms, and the floor known only from the
  building plan), `<map stem>.floors.json` (more than one floor, a floor
  switch and a Stack view). Information only
  ([places.md](places.md), [floors.md](floors.md)).
- **A made-up demo floor** in `examples/demo-floor/` (issue #56): about
  600 m² scanned in a floor of about 3,100 m², 45 rooms, six places, a second
  level. All names are invented.

### The operator panel (`/panel`)

A menu on the left, the scanned space in 3D on the right (issue #1). The
operator places incident tags, walks a simulated Cerber by clicking the
floor, and runs the simulated missions: search a room, explore the building,
lead a person to the nearest exit, a link loss with the robot's real
watchdog, a fire drill with animated ways out. The Links section says what
is connected now. Incidents and the mission log are kept under `--data-dir`
(default `~/medbot-data/missions`).

The panel is a simulation and a viewer. It reaches the real robot in three
ways only (`tests/test_panel_safety.py`): a walk with `--allow-walk`; the
drive keys W A S D, Q E, which take the drive page's socket at the first key;
and Stop and Space, which send the real robot a stop each time. All of it:
[panel.md](panel.md), [drill.md](drill.md); what its
packages are built against: [panel/CONTRACTS.md](panel/CONTRACTS.md).

### Walking by itself

All off by default. The search and the lead each need `--allow-walk` too.

- **Walk to a clicked point (`--allow-walk`, issue #7).** A planner on the
  floor map and a follower that drives through the same `Driver` as the
  page; any teleop action ends the walk. The position is the phone's pose on
  the map. `--walk-pose odom` walks on the robot's odometry instead: in a
  turn on the spot the phone's position ran up to 10.9 m off on Cerber. Every
  walk passes a corridor check (`nav/guard.py`): the phone's 9 sectors
  ahead, slow under 1.0 m, stop under 0.5 m, the front ultrasound as a second
  stop. A late pose or view ahead makes the robot stand and hold
  (`--walk-hold-s`). Nothing sees glass but the ultrasound
  (`--walk-need-ultrasound`). `src/medbot/localize/` corrects the position
  with printed tags seen by the camera
  ([autonomy.md](autonomy.md), [localisation.md](localisation.md)).
- **Search a room for a person (`--allow-search`, issue #5).** Legs of at
  most 2 m to viewpoints that together see the floor, a look round at each,
  an offline person detector on the camera (`src/medbot/detect/`, YOLOX-s on
  OpenCV's DNN; `scripts/get-person-model.sh`; with
  `scripts/get-person-model.sh yolo26x_spotter` it is our own detector,
  trained for people lying far away and in a mine, [search.md](search.md)
  section 4, its weights are AGPL-3.0), then a report from a place
  with a good signal. With `--search-approach-m M` the robot walks to
  M metres from the person and stays ([search.md](search.md)).
- **Lead to safety (`--allow-lead`, issue #45).** The nearest exit by path,
  a confirm, legs of at most 3 m at 0.3 m/s, a look back for the person
  after each; it stops 1.5 m before the exit ([lead.md](lead.md)).
- **Explore and find a human (issue #30), simulation only.**
  `src/medbot/nav/explore.py` builds a growing map, picks frontiers and
  keeps time to walk back: `uv run scripts/explore-show.py`,
  `uv run scripts/explore-compare.py`, or **Explore the building** in the
  panel ([autonomy.md](autonomy.md)).

The benches, with the stand-in robot: `uv run python -m medbot.nav.bench`,
and `uv run python -m medbot.nav.bench_walk --case search search-empty lead
lead-alone lead-stop`.

### Find, assess and talk to the person

- **Find and assess (`assess/`, issue #5).** Its own uv project. It finds a
  person in video and assesses their state with Gemini, or with a local
  model when there is no internet. The assessment helps a human; it does not
  replace one ([assess/README.md](../assess/README.md)).
- **The voice link (issue #6).** A card on the panel shows Cerber's camera;
  the operator holds **Talk** and speaks with the person through the phone
  fixed to the robot. What both say is written down as text and saved in the
  format `assess/` reads.
- **Cerber talks by itself.** When the operator has to stop talking, Cerber
  goes on with the interview in an automatic voice: a firefighter's SAMPLE
  questions. Gemini words the next line, Gradium speaks it. The operator
  takes the conversation back by holding Talk.
- **With no connection** (`--phone-find 47802`) the phone on the robot asks
  the fixed questions itself, writes the answers down and sends them when
  the link is back: a tag on the map, the interview, the pictures.
- **Record** writes the camera and the voices to one file.

All of it, with what was said, heard and measured: [voice.md](voice.md).
**Staged role-play only:** Gradium's and Google's terms restrict emergency
services and medical advice, and the sound and the words leave the laptop.

### The hub and the medic fleet

- **The hub (`/api/v1`, `/mcp/`, `/hub`).** Side projects install into
  medbot as plugins, and agents reach their tools over MCP or HTTP with a
  scoped token. `uv run medbot hub list` shows what is installed. Read and
  append only; nothing in it moves the robot
  ([ARCHITECTURE.md](ARCHITECTURE.md)).
- **The medic fleet (`--fleet`, issue #3), off by default.** A medic signs
  in with a password and a Vonage SMS code, and verifies each robot with a
  second code before driving it. A fleet workspace at `/` adds two simulated
  robots, a mission notebook, venue research with source links and retrieval
  times (Tavily), handoffs and a final review (Gemini), and mission events
  in SQLite with an export to ClickHouse. Without `--fleet` none of it is
  on, and the drive page is at `/` as before
  ([FLEET_SETUP.md](FLEET_SETUP.md), [FLEET_EVENTS.md](FLEET_EVENTS.md)).

## Partner technologies

Each does one job. The keys go in the environment or a private `.env`
(`.env.example` lists them; `uv run --env-file .env medbot --direct-insecure ...`); the voice
link also reads the macOS keychain. None is needed to drive the robot.

| Partner | Its job | Where | Key | Seen live |
|---|---|---|---|---|
| **Gemini** (Google) | Words Cerber's next line in the interview. Assesses a person from pictures and the transcript. In the fleet: cited handoffs, mission notes and reviews | `src/medbot/voice/dialogue.py`, `assess/src/assess/providers/gemini.py`, `src/medbot/fleet_partners.py` | `GEMINI_API_KEY` | The interview: the real Gemini, 2026-11-28 ([voice.md](voice.md)). `assess`: a live account ([assess/README.md](../assess/README.md)). The fleet: a cited handoff in PR #72's own check |
| **Gradium** | Speech to text of both sides of the call, and Cerber's voice | `src/medbot/voice/stt.py`, `src/medbot/voice/tts.py` | `GRADIUM_API_KEY` | The real Gradium with synthetic voices, 2026-11-28: a stream of 150 s with no packet lost ([voice.md](voice.md)) |
| **Tavily** | Venue research for a handoff: public sources with links and retrieval times. Also the hub tool `research.venue` | `src/medbot/fleet_partners.py`, `plugins/medbot-research/` | `TAVILY_API_KEY` | Five public sources for a venue in PR #72's own check. The tests use fixtures |
| **ClickHouse** | The mission's events: a local SQLite spool that a background task sends on; the Activity view and the review read it back | `src/medbot/fleet_events.py`, `scripts/check_fleet_clickhouse.py`, `compose.clickhouse.yml` | `CLICKHOUSE_URL`, `CLICKHOUSE_USER`, `CLICKHOUSE_PASSWORD` | ClickHouse Cloud returned a mission's events in PR #72's own check ([FLEET_EVENTS.md](FLEET_EVENTS.md)) |
| **Vonage** | The SMS codes (Verify v2) of the medic's sign-in and of each robot's verification | `src/medbot/fleet_auth.py` | `VONAGE_API_KEY`, `VONAGE_API_SECRET` | **No SMS was sent.** Tests use stand-in inboxes; the preview shows the codes in Terminal |
| **Aikido** | Scans the repo; its findings were fixed | `.github/workflows/aikido.yml`, [security.md](security.md) | `AIKIDO_CLIENT_API_KEY` (an Actions secret) | Its first 4 findings (1 HIGH, 1 MEDIUM, 2 LOW) fixed on 2026-11-28, more in a second pass on 2026-11-29. docs/security.md lists each finding, its fix and what is still open |

The design each was built to: [SIDE_CHALLENGES.md](SIDE_CHALLENGES.md). The models, and where each runs: the [README](../README.md#models).

Also used: FastAPI and uvicorn (the server), MediaMTX (RTSP to WebRTC, the
sound paths), three.js (the panel's 3D, kept in the repo: the robot's wifi
has no internet), NumPy, Pillow and OpenCV (maps, the person detector, tags),
the MCP SDK (the hub), the ffmpeg command, RT-DETRv2 and a local vision-language model
(`assess/`), Swift with ARKit and AVFoundation (the iPhone app), ROS 2 topics
on the robot's Jetson (the odometry), Tailscale (the robot beyond its wifi),
uv and pytest. CI (`.github/workflows/security.yml`) runs the tests,
pip-audit, gitleaks, semgrep, bandit and zizmor on every pull request.

## Not known yet

From robot-bridge's first run, still open:

- What the robot does when commands stop with no zero (medbot crashed, wifi
  lost). Find out with `scripts/silence-test.py`, the robot on the stand.
- How far the real Lite3 walks backwards at the walk back's 0.15 m/s. At 0.3 m/s
  it covered 1.14-1.20 times the ground asked (2026-11-28, one run); the
  watchdog assumes 1.25. How much it turns by itself on a long walk.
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
  around medbot and the watchdog ([security.md](security.md)).
- Whether the map's left and right match the real space. Compare one door or corner.
- Which end of the scan is up is not detected; the positive end is taken (`--up` sets it).

Not built: Safari was not tried with medbot (robot-bridge's Safari fix is
copied in); the robot's own reports (who holds the pad) are not read.

## Layout

| Path | What |
|---|---|
| `src/medbot/lite3.py`, `drive.py`, `video.py`, `app.py` | The core: the robot's UDP commands; one driver at a time, the dead-man, the stops; MediaMTX and the page's WebRTC request; the web server. |
| `src/medbot/static/` | The pages: plain HTML, CSS and JavaScript. `static/panel/` is the panel (the menu, the 3D scene, the call card in `voice/`); `static/vendor/three/` is three.js. |
| `src/medbot/panel/`, `twin/`, `incidents/` | The panel's routes; the simulated Cerber (planner, follower, battery and signal models, the missions, `/ws/twin`); incidents and the mission log (a JSONL file under `--data-dir`). |
| `src/medbot/links.py` | What is connected now: `GET /api/links`, the Connections card. |
| `src/medbot/mapfile.py`, `places.py`, `areas.py`, `floors.py`, `space.py` | The map and the files beside it. |
| `src/medbot/phonepose.py`, `phonescan.py`, `phonefind.py`, `announce.py` | What the phone sends: its pose, a scan, a find made with no connection; Bonjour, so the app finds the laptop. |
| `src/medbot/nav/`, `localize/` | Walking by itself: pose sources, the odometry reader, planner, follower, the corridor check, the real walk (`walk.py`), exploration, the benches. Position fixes from printed tags. |
| `src/medbot/search/`, `lead/`, `detect/` | The search, lead to safety, the offline person detector. |
| `src/medbot/voice/`, `recorder.py` | The voice link's routes, the interview as text (`rtsp.py`, `ogg.py`, `stt.py`, `interview.py`), Cerber's own voice (`dialogue.py`, `tts.py`, `robot.py`), the one list of questions (`questions.json`); the recording. |
| `src/medbot/hub/`, `plugins/` | The hub and its plugins. |
| `src/medbot/fleet*.py`, `static/fleet*` | The medic fleet (`--fleet`). |
| `src/medbot/sim.py`, `floor.py`, `events.py` | The real watchdog against a robot on a flat floor, on a fake clock and in real time; link events as JSON lines (`--events`). |
| `onboard/` | For the robot: `medbot_watchdog.py`, `jetson_odom_reader.py`, `phone_bridge.py`, `medbot_reports.py` (not installed), the camera service, `remote/` (the robot beyond its wifi). |
| `phone/` | The iPhone app (Swift), its Mac bridge and its tests. |
| `assess/` | Find a person in video and assess their state. |
| `scripts/fake-robot.py`, `fake-phone.py`, `fake-phone-link.py`, `replay-odom.py` | Stand-ins for the robot, the app's pose, the app's end of the phone-robot link, and a recorded odometry. |
| `scripts/scan-to-map.py`, `scan-to-model.py`, `scan-to-mesh.py`, `make-space.py` | A LiDAR point cloud to a floor map, a clean model, a mesh, and one space for every simulation. |
| `scripts/silence-test.py`, `staged-link-loss.py`, `walk-back-sweep.py`, `sim-live.py` | What the robot does when commands stop (issue #2); a staged loss with the real robot; how often an imperfect robot gets back into coverage; the whole simulation in one command. |
| `scripts/explore-show.py`, `explore-compare.py` | Animate and benchmark the simulated exploration (issue #30). |
| `scripts/capture-reports.py`, `capture-phone-pose.py` | Listen-only recorders for the robot's reports and the phone's pose. |
| `scripts/preview_fleet.py`, `check_partner_services.py`, `check_fleet_clickhouse.py`, the `.command` files | The fleet preview and the checks of its partner services. |
| `examples/demo-floor/` | A made-up floor for a clean clone. |
| `tests/` | The tests. `tests/test_panel_safety.py`: what the panel may send the robot. `tests/room.py`: a generated room as a point cloud. |
| `mediamtx.yml` | MediaMTX's configuration. |
| `.github/workflows/` | `security.yml`: tests, dependency audit, secrets scan and static analysis on every PR and push to `main`. `aikido.yml`: Aikido's scan of each push. |

Built from parts of `robot-bridge` (Cerber's command format, the MediaMTX
setup, the page's video code), rewritten smaller for one robot and one laptop.
