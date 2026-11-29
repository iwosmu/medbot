# medbot operator guide

The full reference: every option, what was seen on Cerber and what is still open. The short tour is the [README](../README.md).

Drive Cerber (a DeepRobotics Lite3) from a laptop: its camera live in the
browser, and walking with the keyboard or the on-screen pad.

What we are building overall, and in which order: [docs/PLAN.md](PLAN.md).

Status: camera seen live on Cerber through medbot, 2026-11-28. Cerber was
driven from the medbot page on 2026-11-28 (stand up, walk, stop).
Everything else can be tried against a stand-in robot on
this laptop (see "Try it without the robot").

**Rules until the fixes are merged** (issue #10): do not drive the real robot
with the panel (`/panel`) open; no `--fleet` with the real robot; no
`--walk-back` on the floor until the new watchdog is on the robot and one run
is seen with a person at the pad.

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
  Run on Cerber by hand on 2026-11-28 (PR #23's version): it stopped the
  robot after a staged cut and on 9 real link breaks. It does not start at
  boot yet (issue #2). Optional, off by default: a shared key on the relay
  link (`MEDBOT_RELAY_KEY_FILE` here, `--key-file` on the watchdog) and a
  sender list (`--allow-from`). See "Who may send" in `onboard/README.md`.
- **A stop that fails stays due.** When a stop, or a write while the robot
  walks, does not leave the laptop in full, medbot counts the robot as
  walking. It refuses stand/sit and sends the stop again every 100 ms until
  one goes out. The watchdog does the same towards the controller.
- **Walking back after a lost link (the watchdog's `--walk-back`, issue #11).**
  The robot stops after 500 ms of silence. After 4 s more of silence it walks
  back the way it came, from a record of its last 4 s of movement (at most
  2.4 m; until 2026-11-29: 2 s and 10 s). The walk back is blind behind the
  robot, so these small values are the defaults: slowly
  (0.15 m/s), in legs of about 1 m with a 5 s listen for the link after each,
  and never farther than the robot can have walked forward. It stops as soon
  as the link is back. Then the page asks the person: stay in teleop,
  or let the robot look for connection for 3 s in a direction they choose (it
  comes back if it finds none). Until the answer, nothing drives the robot: a
  key that is still held does nothing, and Stand / Sit is refused. A rest of
  5 s with the link up starts a new record: the robot never walks back past
  a place where it stood and heard us. With the watchdog, medbot also stops
  sending when the watchdog has not answered for 0.5 s, and `--events FILE`
  writes each loss and what the robot did, one JSON object a line.
  **On Cerber once, 2026-11-28, with a staged cut over Tailscale** (the
  watchdog on the robot's motion computer; the relay's datagrams dropped on
  the Jetson, both ways; not a real wifi loss). The stop came 0.4 s after
  the cut, and the walk back ran and then waited. But it went 3.34 m back
  after 2.47 m forward. The legs, the slow pace and the honest record above
  are the fix (PR #37). They are seen end to end on the laptop, not yet on
  Cerber: the watchdog on the robot is still PR #23's. medbot from `main`
  works with that old watchdog (the leg rides in the state's high byte, and
  the old watchdog sends 0). Do not run `--walk-back` on the floor until the
  new watchdog is copied to the robot and one run is seen with a person at
  the pad. Copy it with the numbered deploy list in `onboard/README.md`
  (stop-only first, `--walk-back` later); its first floor test, whether the
  vendor's pad wins during a walk back, has no result yet.
  `scripts/staged-link-loss.py` still stages a loss with the watchdog on the
  laptop.
  The plan and what is open: `docs/plans/2026-11-28-link-loss-walk-back.md`.
- **The phone on the robot holds the walk back (the watchdog's `--phone-link`).**
  Off by default; bench only, no phone, cable or Jetson has run it. The phone
  is on a USB cable to the Jetson; `onboard/phone_bridge.py` passes its state
  on to the watchdog. When the link is lost while the phone interviews a
  person, the robot stays until the interview ends (or the phone is silent for
  10 s, or 600 s pass). Then it waits for the person's answer: no walk back
  after a hold. The page says "stays with the person:
  interview" and offers "Drive now". Something near ahead, from the phone's
  LiDAR, ends a leg that goes forward or a look forward; a normal walk back
  goes backwards, where the phone does not look. The phone never starts a
  movement. Contract and setup: [docs/phone-robot-link.md](phone-robot-link.md).
  medbot from this branch works with an older watchdog (it never sends
  `hold`); an older medbot refuses to drive while a new watchdog holds.
- **Map (`--map`).** `uv run medbot --map maps/room.yaml` shows a 2D floor map beside
  the camera. `scripts/scan-to-map.py` makes the map from an iPhone LiDAR scan (PLY).
  See [docs/mapping.md](mapping.md). Seen in Chrome and WebKit with the first real
  scan, 2026-11-28.
- **The phone on the map (`--phone-pose`).** `uv run medbot --map maps/room.yaml --phone-pose 47800`
  listens for the pose that our iPhone app (`phone/`, issue #7) sends, and shows it on the
  map with a heading, a trail and the tracking state. On a map made from a scan of our own
  app the phone places itself ("placed by itself from the saved place"); on any other map
  the operator sets where the phone is once ("The phone is here"). medbot answers the phone
  once a second, so the app can say whether the laptop hears it. See
  [docs/position.md](position.md). Seen with the real iPhone on 2026-11-28, carried by
  hand: 30 poses a second over Tailscale, a 147 m walk that ended 0.36 m from its start, a
  room scan of 1.1 million points made into a map with no options, and after a restart of
  the app the phone found the saved place and stood within about 0.15 m of where it was.
  Add `--phone-pose-from ADDR[,ADDR]` to take poses only from the phone's addresses
  (e.g. `100.64.0.0/10` for Tailscale); the listener also drops oversized datagrams and
  floods before it parses them ([docs/security.md](security.md)).
  Also seen taped on the walking Cerber, 2026-11-28 ([docs/autonomy.md](autonomy.md)).
  The app is in `phone/`.
- **The robot's own odometry (`--robot-odom`).** The robot's Jetson
  publishes its leg odometry as ROS 2 topics. `onboard/jetson_odom_reader.py` reads them
  there and prints JSON lines; medbot reads the lines from a file, from stdin, or from a
  command you give (`cmd:...`, your own SSH command). The page shows the robot as a
  second marker with its own trail, placed once after each stand-up ("The robot is here",
  or "From the phone" when the phone is placed and fixed on the robot). `/api/pose` has a
  `robot` block. See [docs/position.md](position.md). Live on Cerber on
  2026-11-28, on the page and in the panel; its scale is not checked against a tape.
- **Places (exits, ways in, AED, Stop the bleed kit).** With `--map`, the panel's Places
  layer puts exits, ways in and emergency equipment on the map, kept in
  `<map stem>.places.json`, and says the nearest AED, Stop the bleed kit and exit by path
  from a person tag or the robot. See [docs/places.md](places.md). Seen in the laptop
  browser against the stand-in robot; not on Cerber. **Do not drive the real robot with
  the panel open** until the review fixes are merged (issue #44): the panel's nearest-place
  searches held medbot's event loop up to 0.4 s with one panel tab and 1.45 s with three,
  measured on the laptop, so a STOP can wait that long.
- **Animated ways out and a fire drill (simulation).** The paths to the nearest AED, Stop the
  bleed kit and exit draw themselves and flow at walking pace (1.2 m/s, assumed). The menu's
  "Fire drill (simulation)" card plays a made-up fire: smoke, detectors, sprinkler heads, the
  alarm, and the exit path planned round thick smoke. Made-up layouts, not a fire plan; it sends
  nothing. See [docs/drill.md](drill.md). Seen in headless Chrome on a copy of a real floor.
- **Rooms, and the floor from the plan.** A map beside a space shows the floor known
  only from the building plan as a pale hatched layer, with "Scanned: N m² of about
  M m²". `<map stem>.areas.json` names the rooms: the panel's Rooms layer draws them,
  and a person tag, the robot, each place and the mission log say which room a point
  is in. Information only. See [docs/places.md](places.md). Seen in the laptop
  browser on a scratch copy; not on Cerber.
- **A made-up demo floor** (`examples/demo-floor/`, issue #56): about 600 m² scanned in a
  floor of about 3,100 m², the plan floor, 45 rooms and six places, all names invented. See it
  with the stand-in robot: `uv run medbot --host 127.0.0.1 --no-video --port 8130 --map
  examples/demo-floor/demo-floor.yaml`, then open http://127.0.0.1:8130/panel. It has a
  second made-up floor (Level 1) for the floor switch.
- **More than one floor.** `<map stem>.floors.json` beside the map names the building's
  floors, each its own map, and where each lies against the first. The panel gets a floor
  switch and a Stack view (all floors one above the other, a glide to the one clicked); the
  simulated Cerber, the tags, the places and the rooms are the current floor's. medbot
  refuses the switch while the panel shows or drives the real robot. See
  [docs/floors.md](floors.md). Seen in the laptop browser on the demo floor and on
  copies of two real scans; not on Cerber.
- **Walking by itself (issue #7), bench only.** `src/medbot/nav/` has a planner on the
  floor map and a follower that drives through the same `Driver` as the page; any teleop
  action ends its walk. `src/medbot/localize/` corrects the position with printed tags
  seen by the camera. `uv run python -m medbot.nav.bench` walks the stand-in robot on a
  map. The panel (`/panel`) plans and starts a walk to a clicked point only when medbot
  runs with `--allow-walk` (off by default; `uv run python -m medbot.nav.bench_walk` is its
  bench). No real walk has been made with it. With the phone, the walk uses one position: the
  phone's pose on the map as `--phone-pose` places it and the page shows it (by itself from
  the saved place, or by the operator). medbot has one listener and one parser for the
  phone. The walk refuses to start, or stops, when the phone is not placed, the tracking is
  not normal, or the place ids differ. A pose or a report ahead older than 0.5 s makes the
  robot stand and hold; it goes on by itself when both come back within 2.5 s
  (`--walk-hold-s`), and the walk ends after that. A start is refused when the measured
  round trip to the robot's watchdog is too slow for the stop distance (`--walk-speed`
  lowers the top speed). Without `--robot-odom` there is no ultrasound, and nothing sees
  glass (`--walk-need-ultrasound` refuses such a walk). `--walk-free` is the operator's switch
  for a walk with none of these refusals and no depth reading from the phone (`--walk-no-front`
  drops only the depth reading): the ultrasound's stop, the person check, Stop and the watchdog
  stay, and a person stands by the robot ([docs/autonomy.md](autonomy.md)). `--walk-pose odom` walks on the
  robot's odometry instead of the phone's position (the phone still gives the view ahead):
  in a turn on the spot the phone's position ran up to 10.9 m off on Cerber. Every walk passes a
  corridor check (`nav/guard.py`): the phone's 9 sectors ahead, the body swept along the
  command, slow under 1.0 m and stop under 0.5 m, doubled for a person the camera sees,
  the front ultrasound as a second stop; the Drive page warns in red and draws the fan
  (`--teleop-guard` also slows teleop). On the bench a person who stepped in 1.5 m ahead
  stopped the robot 0.60 m short of them. See [docs/autonomy.md](autonomy.md) and
  [docs/localisation.md](localisation.md). None of it has run on Cerber.
- **Search a room for a person.** The panel's **Search this room** walks the simulated
  Cerber to viewpoints that together see the floor, looks round at each, finds a
  "Person (simulation)" tag in view, turns to it for a depth reading, then walks to a
  place with a good simulated signal and reports an Injured person with an error radius.
  `src/medbot/detect/` is a person detector that runs offline on the laptop (YOLOX-s on
  OpenCV's DNN; `scripts/get-person-model.sh`). The real robot's search is wired behind
  `--allow-search` (needs `--allow-walk`; `--search-leg-m`, `--search-camera`; with
  `--search-approach-m M` it walks to M metres from a found person and stays): legs of
  at most 2 m, each a real walk with all its rules. Off by default. **No real mission was
  run**; the bench (`uv run python -m medbot.nav.bench_walk --case search search-empty`)
  is its proof. See [docs/search.md](search.md).
- **Lead to safety.** The panel's **Lead to safety** picks the nearest exit by path from
  `<map>.places.json` (kinds exit and entry), shows it, and after **Confirm** walks the
  simulated Cerber there in legs of at most 3 m at 0.3 m/s. After each leg it turns to
  look back for a simulated person; when the person is not seen for 20 s the operator
  chooses: go back to the person, go on, or end. It stops 1.5 m before the exit. The real
  robot's lead is wired behind `--allow-lead` (needs `--allow-walk`; `--lead-leg-m`,
  `--lead-mps`, `--lead-near-m`, `--lead-wait-s`, `--lead-camera`). Off by default.
  **Never run on the robot**; the bench (`uv run python -m medbot.nav.bench_walk --case lead
  lead-alone lead-stop`) is its proof. See [docs/lead.md](lead.md).
- **Explore and find a human (issue #30), simulation only.** `src/medbot/nav/explore.py`
  (no network) builds a growing 2D floor map, picks frontiers by unseen floor per second,
  keeps time to walk back to the start, and outputs a JSON report and `nav/draw.py` picture.
  Run it on the laptop with `uv run scripts/explore-show.py`,
  `uv run scripts/explore-compare.py` (or `--map <yaml> --start X,Y`), or against the
  stand-in robot over loopback UDP with `uv run python -m medbot.nav.explore_bench`.
  The planner ran on the laptop; simulated sensor (and stand-in robot in the bench), not
  Cerber. In the panel it is the simulated search's second start, **Explore the building**
  (below, "Run the simulation"). See [docs/autonomy.md](autonomy.md).
- **Find and assess a person (issue #5).** `assess/` is its own uv project. It finds a
  person in video and assesses their state with Gemini, or with a local model when there
  is no internet. See [assess/README.md](../assess/README.md).
- **The voice link (issue #6), bench only.** On the panel (`/panel`) a card shows Cerber's
  camera, and the operator talks through it with the person at the robot, through the phone
  fixed to it. What both say is written down as text, and when the operator has to stop talking,
  Cerber can go on with the interview in an automatic voice (Gemini words it, Gradium speaks it).
  See "The voice link" below. The phone app has its side of the sound since 2026-11-29
  (`phone/README.md`, "Voice link"), not yet run on a phone; a second browser tab can still
  stand in for it.
- **The hub (`/api/v1`, `/mcp/`, `/hub`).** Side projects install into medbot as plugins, and agents reach their tools over MCP or HTTP with a scoped token. `uv run medbot hub list` shows what is installed. Read and append only; nothing in it moves the robot. See [docs/ARCHITECTURE.md](ARCHITECTURE.md).
- **No login.** medbot listens on 127.0.0.1 only and refuses requests whose
  Host or Origin is not its own page. So no other web page in your browser
  can drive the robot.
- **The medic fleet (`--fleet`, PR #38), off by default.** With `--fleet` a medic signs in with a
  password and a Vonage SMS code, and verifies each robot with a second code before driving it;
  a fleet workspace at `/` adds two simulated robots, Gemini, Gradium, Tavily and an event spool.
  On a Mac, [Open MedBot Rescue Drill.command](../Open%20MedBot%20Rescue%20Drill.command) starts the
  simulator with Terminal verification codes. The medic hub shows the planning scene. Select
  **Robot access → Send robot access code → Open planning panel** to control the selected simulator.
  Without `--fleet` nothing of this is on, and the drive page is at `/` as before. All of it
  is tested with stand-ins only: no SMS was sent. **No `--fleet` with the real robot yet:** a
  review found three stop paths that `--fleet` can refuse or drop (issue #3; the fix is in work).
  PR #43 adds, still only with `--fleet`: a mission notebook, venue research with source links and
  retrieval times, Gemini mission notes, handoffs and a final review, and mission events in SQLite with
  an optional ClickHouse export. See [docs/FLEET_SETUP.md](FLEET_SETUP.md).

The protocol notes are in `src/medbot/lite3.py`.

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

MediaMTX's API (`127.0.0.1:9997`) needs a password, also on this laptop. medbot
makes a new one each run and gives it to the MediaMTX it starts. To call the API
by hand, start medbot with `MEDBOT_MEDIAMTX_PASS=<a password>` and use the user
`medbot`. After a pull that changes `mediamtx.yml`, restart medbot: MediaMTX
reads the changed file at once, and the old medbot does not know the new rules.

## Run with Cerber

You need: a person at the robot with the vendor's pad or app, and an open
space. The first time, put the robot on a stand with its legs free.

1. Switch the robot on. Join its wifi (name and password on its warranty
   card). Check: `ping 192.168.2.1`.
   Over a cable into its Ethernet port, the controller is `192.168.1.120`:
   use `--host 192.168.1.120`. The camera may then be at another address:
   set it with `--camera`.
2. Check the camera without medbot: open `rtsp://192.168.2.1:8554/test` in VLC.
   The robot serves this stream with no password: anyone on its wifi can open
   it the same way (docs/security.md, "What is still open").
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

`--space spaces/space-v1` walks it in the space every simulation shares
(docs/mapping.md section 8): the robot starts at the space's start, stops at
the walls of its closed map, and the link is the twin's signal model from its
access point, lost at -88 dBm as the twin's. In space-v1 that is never reached
(the weakest place is about -77 dBm), so add `--lost-dbm -50` to see a walk back.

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

![The panel on the first real scan: the space in 3D, four tags, the menu](panel/img/panel-real-map.jpg)

A second page of medbot (issue #1): a menu on the left, the scanned space in
3D on the right. The operator sees the LiDAR map, places incident tags on
it (fire, injured person, hazard, blocked path, access point, note), names
and edits them, and walks a Cerber through the space by clicking on the
floor. The page shows battery use and signal strength and keeps a mission
log.

**It is a simulation**, unless you start medbot with the real robot's
options. The Cerber on this page is a twin inside medbot. With
`--robot-odom` the page shows the real robot's measured pose instead. Only
with `--allow-walk` can it move the real robot: a click, then "Walk here"
(docs/autonomy.md). Without that option nothing here moves it: the page
never opens the drive socket, and a whole session of twin commands sends
the robot no datagram (`tests/test_panel_safety.py`). The
battery and the signal are models: the header's badge says "Simulation" once
(with the real robot on the page each simulated reading is marked "simulated"
itself); only the laptop's own wifi reading says "measured". Stop and Space on this page stop
the twin, not Cerber: the robot's STOP is on the drive page.

```bash
uv run medbot --host 127.0.0.1 --no-video --map maps/room.yaml   # then http://127.0.0.1:8000/panel
```

- **The map** is the one of `--map`. Made with `scripts/scan-to-map.py --cloud`,
  the scan is also drawn as a point cloud ([docs/mapping.md](mapping.md),
  section 5); without the cloud the walls are low blocks. With a clean model
  beside it (`scripts/scan-to-model.py`, section 7) the space is drawn as an
  architect's white model.
- **A scan from the phone** (`--phone-pose 47800 --phone-scan 47801`) becomes
  the panel's space by itself: no reload, no restart. First the map and its
  points, a few seconds later the clean model. A scan made with the phone held
  low gets a model all the same, with one line over the view that says so.
  Incidents stay; a real walk still needs a restart with `--map`
  ([docs/mapping.md](mapping.md), section 4). To remake a model by
  hand, and to scan so that the walls come out as walls (hold the phone high),
  see section 7 there.
- **A click on the floor** walks the twin there, around what is in the way,
  at 0.3 m/s. 1× to 8× makes simulated time faster. A click where it cannot
  stand is moved to the nearest free place within 0.75 m, or refused; the
  line at the foot of the menu says which.
- **The menu.** A header (CERBER, the mode badge, the map and the links), Stop, one
  status strip, **Mission** (one row per action: the button, its state at the right, its
  options behind "Options"), the tags, then sections that open and close: Incidents,
  Places, Rooms, Layers, Links, Link loss, Fire drill, Mission log. They are closed at
  the start and remember what you open; one opens by itself when it needs you (a new
  incident, a lost link, a place or room selected). The page links are at the very end.
- **The simulations** (issues #11, #30, #32). *Link loss* (the walk-back section) runs the robot's own watchdog,
  `onboard/medbot_watchdog.py` (with its own numbers, as `--walk-back` starts
  it), on the twin's clock (`src/medbot/twin/recovery.py`). The twin's
  follower is medbot sending velocities. They reach the watchdog only while
  the link is up: not cut in the section, and the twin's signal above -88 dBm.
  What the watchdog passes to the controller moves the twin, so the stop,
  the pause, the legs, the listens, the question and the look are the
  watchdog's, not a copy. The watchdog cannot see walls; the twin's body
  stops at them. The panel's Stop is medbot's stop: with the link cut it
  does not reach the robot, so a walk back goes on, as on Cerber. The twin
  walks exactly what it is asked, so its walk back ends about a fifth short
  of where it began: the watchdog divides each backward command by the gain
  measured on Cerber. With it on, a simulated search pauses when the link
  goes, as the next bullet says. `uv run scripts/sim-live.py` starts all of
  it on space-v1 next to a stand-in robot behind the real watchdog, for the
  drive page ("Run the simulation", below).
- **Tags.** Click one in the menu, then click the map, and name it. The chip
  stays pressed until that click; a second click on it, or Esc, cancels, and
  that click on the floor walks nothing. Dragging a chip onto the map works
  too. A click on its pin opens it in the list: name, type, status, outcome, note. Drag the
  selected pin to move it; a drag that starts on any other pin, a sign or a room's name turns
  the view, as a drag on the floor does. On the map a pin says its name, and the selected one
  its room too. Where labels would lie on one another the less important one gives way: a
  room's name to everything, a pin's name to another incident's disc or a place's sign (the name
  first moves to another side of its dot), and of two signs that meet, the one that matters more
  in an emergency stays (an AED before an elevator). Zoom in to see them all. Of the three paths to
  the nearest AED, kit and exit only the one clicked in the Places list is drawn (all three when
  a person tag is selected), and none while Cerber walks, leads or searches. The Access point tag is where the signal comes from. A tag
  does not change where the twin may walk.
- **The simulated search**, two rows of Mission. **Search this room**
  walks the viewpoints that see the floor of the map; **Explore the
  building** follows passages to camera viewpoints until it has checked the
  floor reachable from the dock. Either looks round at each stop, sees the
  space's hidden people and any **Person (simulation)** tag with one camera
  model, and reports a find from a place with a good simulated signal as an
  Injured person with a radius ring, named "(simulated)" in the list and
  on the pin. Stop and Space end it ([docs/search.md](search.md)).
- **Lead to safety.** Needs an exit in `<map>.places.json`. Press **Lead to safety**,
  check the exit and the path (the simulated person is under its "Options"), then **Confirm**
  under the row. The row shows the state; under it the legs, the person seen or not, and
  the button that fits the state. Stop and
  Space end it ([docs/lead.md](lead.md)). The map then shows one line, from
  Cerber to the exit, and the person as a small square with "Person · 1.6 m behind";
  the routes to the nearest places are not drawn while Cerber leads, searches or walks.
- **What is kept.** Incidents and the mission log are files under
  `--data-dir` (default `~/medbot-data/missions`): they are there after a
  reload and after a restart of medbot. The twin starts again with medbot:
  its place, battery and odometer are not kept.
- **Mock mode.** `/panel?mock=1` asks the server for nothing: a small
  built-in room, a twin that walks a straight line to each click, incidents
  kept in the page. For work on the page with no map.
- **The dark "ops" look.** `/panel?theme=ops` turns the whole page black and
  white: the menu, the cards, and the 3D map with its labels (a black stage,
  white plan lines, hairlines, square corners, small uppercase mono names,
  mono numbers, a faint grid over the stage). White is Cerber and "fine";
  colour is kept for what needs the operator: red for a fire and a fault,
  amber for a casualty and a warning, yellow for a hazard. The menu is wider
  there (400 px) and laid on one grid: one small-label style, one body size,
  outline buttons with Stop the only filled one, and selects and checkboxes
  drawn by the page. This browser keeps it until
  `/panel?theme=light`; the "Dark" / "Light" link beside "Hub" switches too
  (at the foot of the menu; it loads the page again). The light look stays the default. The colours are
  in `static/panel/ops.css`; the scene reads them once, when it is built, so
  the choice is made in the head of `index.html`, before anything is drawn.
  [Picture](panel/img/panel-ops.jpg).
- **Next to the drive page.** The drive page has a link to the panel and the
  panel one back. One tab drives the real robot at a time; the panel is
  never that tab, so both can be open.

Seen on 2026-11-28 in headless Chromium on the first real scan (25 × 23 m,
1.1 M points), with real pointer events: the whole flow above, a reload, and
a restart of medbot. What the packages are built against:
[docs/panel/CONTRACTS.md](panel/CONTRACTS.md). More pictures:
[mid-walk](panel/img/panel-walk.jpg), [a tag open for editing](panel/img/panel-tags.jpg),
[from the top](panel/img/panel-top.jpg).

### Run the simulation

```bash
uv run scripts/sim-live.py      # then http://127.0.0.1:8000/panel
```

One command starts medbot on `spaces/space-v1` (the closed map, the start, the access point and three
hidden test people of its `space-v1.space.json`) next to a stand-in robot behind the real watchdog, for the
drive page. On the panel, press **Explore the building** on the Search card: the simulated Cerber maps
the space as it goes, turns once at each frontier, and when its simulated camera has seen a person three
times it turns to them, walks to a place with a good simulated signal, and reports an Injured person
marked "(simulated)"; **Search this room** does the same along the viewpoints of the map it already knows.
On the map, floor not seen stays plain, seen floor gets a faint tint, searched floor a stronger one, and a
thin bright edge marks the frontier while the search runs. The find is the one loud mark: a ring in the
casualty colour round the Injured person's pin.
Switch on **Hidden people** under Layers to see who it looks for, or click a **Person (simulation)** tag
and then the map. On the **Link-loss walk-back** card, tick **Walk back in legs** and press **Cut link** during a
mission: the robot's own watchdog stops it and walks it back, the mission pauses, and after **Stay here**
it goes back to report. **Until reachable floor is searched** is the default for building exploration.
You can set a time limit for a shorter run. The Search card shows how much reachable floor the camera
has checked and how much remains. Everything on this page is the simulation: the twin's walk, its battery, its signal,
its LiDAR, its camera (made-up boxes with noise, an **ASSUMED** 90° field of view and 4 m reach), the
people, the finds and their incidents. Only the watchdog is the real file that runs on Cerber, and it moves
nothing but the twin.

### Connections (a card on the panel, a list on the drive page)

The card answers one question: what is connected now. The laptop is on the
left. A wire goes to each link, and each link has a word, not a colour
only. A number stands beside it where medbot measures one. Under the
picture is one sentence: what to do about the first link that is not up.
The same facts are a short list on the drive page. On the panel it is the
Links section; the header's second line says how many links are up, or names
the first problem, and a click on it opens the section.

| Link | Up when | Measured number |
|---|---|---|
| Controller | never: medbot only sends to it. It reads "sent, no answer expected" | the address it sends to |
| Watchdog (`--relay`) | the relay answered in the last 1.5 s | the age of the last answer |
| Camera | MediaMTX streams to at least one page | viewers, and packets lost when MediaMTX reports it |
| Odometry (`--robot-odom`) | a line came in the last 1 s | lines per second, age |
| Phone pose (`--phone-pose`) | a pose came in the last 0.5 s and tracking is normal | poses per second, age |
| Phone scan (`--phone-scan`) | the port listens | the last scan, or the bytes of the one that arrives |

`--phone-find` (what the phone gathered about a person with no connection)
is not in this list yet: `GET /api/finds` says whether it listens and what
came.
| Internet | the laptop has a route and 1.1.1.1:443 answers | the interface |

The states are `up` ("connected"), `stale` ("late", up to 10 s), `down`
("not connected"), `off` ("not set up": the option is not given) and
`unknown` (no answer can come). Without the watchdog the controller is
never green: a datagram that goes out tells medbot nothing.

- **Source.** `GET /api/links` reads the states medbot already keeps. It
  measures nothing a second time. The only new check is the internet: one
  TCP connect to 1.1.1.1:443, at most every 15 s, and only while a page
  asks. `MEDBOT_NO_NETWORK_CHECK=1` turns it off (the tests do this).
- **Never an old green.** The page asks every second. When the last answer
  is older than 2 s, every link reads "no answer from medbot". The page
  never shows the last state it had.
- **"since"** counts from the first request that saw the state, not from
  the moment the link changed.

Seen on 2026-11-28 in headless Chromium at 1440 × 900 and 390 × 844, with
medbot on 127.0.0.1, `scripts/fake-robot.py` behind the real watchdog,
`scripts/fake-phone.py` and a replayed odometry file: up, tracking
limited, phone silent, and medbot gone. Not checked live: the camera's
states (the tests cover them with a stand-in for MediaMTX), a real phone,
the real robot, Safari and Firefox.


## The voice link (a card on the panel)

Issue #6, the case with a connection: the operator switches the link on and
talks with the person the robot has found. It is the card in the lower right
corner of the panel (`/panel`): Cerber's camera, and under it the voice link.

```
 the panel's card ──WebRTC──► medbot ──► MediaMTX  phone-speaker ──► the phone's loudspeaker
                  ◄──WebRTC── medbot ◄── MediaMTX  phone-mic     ◄── the phone's microphone
                  ◄──WebRTC── medbot ◄── MediaMTX  cam           ◄── Cerber's camera
```

- **The camera** starts with the page. With no picture its place is a quiet
  grey with a camera on it and one line that says why ("No picture from the
  camera. Trying again…"). "Larger" makes the card wide, "Hide" folds it to a
  small button; the link goes on while it is folded.
- **In the simulation** (the panel shows the twin, and the camera is the
  stand-in's test picture on this laptop, or there is no video) the card
  shows the **Simulated view**: the 3D space seen from the twin's place, at
  about the camera's height (0.38 m) and width (70°), both guesses until the
  lens and mount are measured. It says "Simulated view" on the picture. It
  shows the floor and the walls, as a camera would: no map marks (paths,
  rings, the exploration's cells). Far walls fade into a grey distance; the
  ops look shows it in black and white.
- **It is made of the panel's own parts:** the tokens, a section's head, the
  menu's switch, links and lamp, the battery's bar. Talk is as tall as Stop
  and light where Stop is dark; it is green while it is held.
- **Talk with the person** starts the link. One sentence then says what the
  link is doing: "Waiting for the phone on the robot", "You hear the person.
  Hold Talk to speak", "The person hears you. Let go to listen".
- **Hold to talk.** The operator's microphone is sent only while **Talk** or
  the **T** key is held. For that time the person's sound is silent for the
  operator: the phone's microphone hears its own loudspeaker, and the
  operator would hear their own voice come back. Talk is let go when the page
  loses focus. T does nothing while the operator types in a field. Space is
  still Stop.
- **Keep microphone open** sends it all the time and leaves the person's
  sound on. It needs headphones at the laptop and an echo canceller on the
  phone; the card says "Wear headphones" while it is on. Without a
  microphone the switch cannot be turned on.
- **One operator at a time.** A second panel still hears the person, and is
  told "Another page has the line to the phone". It takes the line by itself
  when the first one ends, or at once with **Talk from this page instead**,
  which ends the first. That button is the way out when the first page died
  without ending its link: MediaMTX keeps such a session for about half a
  minute.
- **It comes back by itself.** Each direction is its own connection and is
  tried again every 3 s. Sound that brings no packet for 2.5 s is taken for
  dead and asked for again; the browser itself needs ten seconds to say so.
  The same for the sound this page sends: a page that lost the line to
  another says "another page is talking" within about 2 s (seen in Firefox
  only; it rests on a switched-off microphone still sending packets).
- **A conversation tags the person on the map.** When the operator's page
  gets the line to the phone, an "Injured person" tag goes where the robot
  stands, made the way a tag from the menu is made (`static/panel/voice/pin.js`).
  The robot is the one the panel shows: the real one on its place on the map
  (`--robot-odom`), else the simulated one, and the panel's line says which.
  A real robot that is not on the map gets no tag, and never the simulated
  one's place. With an Injured person tag already within 1.5 m (open or
  confirmed), that tag is the conversation's and no second one is made. The
  tag's note says how it got there ("Placed by the voice link where the
  simulated Cerber stood") and gets "Voice interview iv_…", so the file can
  be found from the map: the id, never the words. The note keeps the newest
  five interviews. The operator drags, renames or removes it as
  any tag. The card takes two functions from the panel's `api.js` for this,
  the ones that make and change a tag, and a test holds it to those two:
  `api.js` can also start real walks.
- **The card is never taller than the stage.** Its head and Hold to talk
  stay in sight, and what does not fit scrolls inside it. At 1280 x 720 the
  live card still covers the map's 3D/Top/Fit buttons; Hide puts it away.
- **The card stays out of the map's way.** A click on it does not send the
  twin walking, and while a tag is dragged from the menu it fades, so the tag
  lands on the floor the operator sees. Its head is one line: the title,
  Record, Focus, Larger and Hide; the Focus view adds Record's key and the
  "Saved …" note.
- **Sound never moves the robot.** `src/medbot/voice/` does not import the
  drive code, and a test holds it to that.

**This changes what the panel is.** It was a simulation and a viewer that
showed no camera and opened no connection but the twin's, and
`tests/test_panel_safety.py` held it to that. The card is now the one part
of the page that opens WebRTC connections, for sound and for the camera's
picture. The test says so: only the files in `static/panel/voice/` may, they
name the voice routes only (`/voice/...`), and every ban on the drive page's
addresses still holds for them. The card cannot move the robot. (Since then
the panel itself can, with `--allow-walk`: see `docs/autonomy.md`. The card
imports none of that.)

**The phone can be a stand-in.** The app in `phone/` has its side of the
sound since 2026-11-29 (`phone/README.md`, "Voice link"); it was run on a
laptop against this card and Cerber's voice (below), not on a phone. For
the bench, http://127.0.0.1:8000/voice/phone in a second tab is the phone: it
sends this laptop's microphone and plays the operator. One tab at a time:
a second one is told that the phone is there already. Wear headphones, or
the two tabs howl.

```bash
uv run medbot --host 127.0.0.1 --map maps/room.yaml   # open /panel and /voice/phone; start the link in both
```

That shows no picture: there is no camera. For one, start medbot with
`--camera rtsp://127.0.0.1:8554/fake` and run `uv run scripts/fake-robot.py`
beside it (it needs ffmpeg). `--no-video` turns the card's picture and sound
off: both need MediaMTX. `/panel?mock=1` shows the card and asks the server
for nothing.

Seen on 2026-11-28 in a headless Firefox with its test-tone microphone, the
panel and the stand-in phone in two tabs of this laptop, on a generated room
as the map. No loudspeaker played and no person spoke: "sound arrived" means
a level bar moved. The card's bar showed the phone's tone 2.5 s after the
phone started; with nobody talking the phone's bar stayed at zero; T held,
and the button held, sent the operator's tone and muted the person's for
that time; the phone's tab closed and opened again, and the card showed it
again by itself after 3 s; a second panel was refused the line, the first
kept it, and the second took it when the first ended. With the first page's
browser killed, the second stayed refused for 33 s; "Talk from this page
instead" gave it the line in 0.3 s, and the phone's bar showed its tone
1.7 s after that. No packet lost. To an RTSP client, which the phone app
will be, MediaMTX gives both sound paths as `opus/48000/2`: the phone must
take the format from that answer, and send its own microphone under the same
name. The camera was a drawn test picture, not Cerber's: Cerber's own
picture in the card is not tried.

The tag was seen with the simulated robot (made at its feet; none made a
second time in the same place, by a second panel or in mock mode; a second
one after the robot moved 3 m) and with a stand-in for the real robot's
odometry (none while it was not on the map; one at its place once it was;
"at Cerber's last known place" with no fresh odometry). Not with the real
robot. The tag marks where the robot stood, not where the person lies.

Not tried: a person's voice through real loudspeakers, Chrome, Safari, the
real phone, the robot's wifi, the delay over a real network, the robot's
noise. The person's sound comes back 300 ms after Talk is let go; that
number was only run on this laptop, and a real link's echo returns later.
Not built: the door for the real phone: MediaMTX listens on this laptop
only, so the phone cannot reach the two paths yet.

### The interview as text

While the voice link is on, what both people say is written in the card as
they say it, and saved when the link ends. That is the two boxes of
issue #6 as far as the bench goes: the first still needs a person at the
robot and the real phone, and the second says "saved with the assessment",
where this saves a file in the format the assessment reads.

```
 MediaMTX  phone-mic ─┐                                       ┌─► the card, as it is said
 MediaMTX  phone-speaker ─┴─RTSP─► medbot ──Ogg Opus──► Gradium ──words──► medbot ─┤
                                                                        └─► <mission folder>/interviews/iv_….json
```

- **medbot itself reads the two sound paths** from its own MediaMTX
  (`voice/rtsp.py`), the way the phone app will send them. Nothing passes
  through the browser, so the text is the same whichever page or phone is
  on the line. The paths carry Opus and Gradium takes Opus in an Ogg
  stream, so the packets are only wrapped (`voice/ogg.py`): no decoder, no
  ffmpeg, no new dependency.
- **Who spoke is told by the path alone**, with the names of
  `docs/ARCHITECTURE.md`: `scene` is the phone on the robot, `medic` is the
  operator's page. Words are put into turns; a turn is whole after 2 s with
  no new word. The turn being spoken is shown too, in grey.
- **The file** is `interviews/iv_<time>.json` in the mission folder
  (`--data-dir`), readable by this user only. Its `text` and `qa` are what
  `assess/` reads, so it goes in as it is:
  `uv run assess reassess reports/<name> --transcript <file>`. A question is
  what the operator (or Cerber) said until the person spoke; turns of the
  asker more than 6 s apart are questions of their own. A question nobody
  answered is in no pair but in `unanswered`, because an empty answer would
  say "the person did not answer" and all that is known is that no answer
  was heard. So a question that met silence, and the "can you hear me?"
  after it, are two entries, not one long question.
- **The mission log gets no words**: `voice.interview_started` and
  `voice.interview_saved`, with the interview's id and how many turns and
  characters it has.
- **The key.** `GRADIUM_API_KEY` in the environment, or in the macOS
  keychain: `security add-generic-password -s gradium-api-key -a "$USER" -w`
  (it asks for the key; nothing is in the shell's history). It is looked for
  when the first interview starts, not before, and never written anywhere.
  With no key the card says "No transcript: this laptop has no Gradium
  key", and the voice link works as before.
- **The language** is English. `MEDBOT_VOICE_LANGUAGE=de` (or `fr`, `es`,
  `pt`, `any`) changes it. **Gradium has no Polish.**
- **What it costs.** Gradium counts 2 credits for each second of each
  stream, and two streams are open while a link is on: 4 credits a second.
  A stream is opened at a path's first packet, and both are closed when the
  link ends, or after a minute with nothing from the operator: no sound from
  their page and no card asking for the text (a tab closed without End).
  End on any page ends the interview, unless another page has the line; a
  page still on the link whose interview was ended under it starts it
  again once, and says so in red when that does not work.

**Gradium is a cloud service.** The sound of both people leaves this laptop,
which needs the internet next to the robot's wifi. On the free plan Gradium
keeps what it is sent; turning that off is a paid setting. Its terms (3.4)
restrict emergency healthcare and emergency services: **staged role-play
only**, as issue #19 says. `voice/stt.py` keeps Gradium behind two small
classes, so a local model, or the hub's `voice` capability, can take its
place.

Seen on 2026-11-28, with **synthetic voices** (macOS `say`) for both
microphones, the panel and the stand-in phone in a headless Firefox: the
operator's voice asked "This is the rescue operator. Can you hear me? What
is your name? Where does it hurt?" with T held, the person's voice answered,
and both came up in the card while they were said, in the right order, word
for word but for capitals and commas. A second question and answer after it
did the same: four turns, and two pairs of question and answer in the saved
file, which `assess`'s own loader read. The panel's log said "Voice
interview started" and "Voice interview saved", and none of the words. Gradium took the
wrapped stream for 150 s on end with no packet lost. About 1,000 of the
account's 120,000 credits were used for all of it.

Two things Gradium does that this code works around:
- It gives the first word of a stream second 0 as its start, however long
  the silence before it. Left alone, an answer was placed before its
  question. A first word that seems to have lasted over a second is taken
  to have begun a second before its end.
- It counts only the sound it gets. A sender that goes silent and sends
  nothing would stop its clock. So holes are filled with packets of
  silence. Not seen live: a browser sends silence by itself, and the fill
  is held by a test only.

Tried with one person's voice only, on the operator's side and, later, as
the person on the stand-in phone. Not tried: a real microphone's noise at
the robot, the robot walking, two people talking at once, a long interview (Gradium ends a
stream after 50 minutes; a new one is opened, by a test only), another
language. **Not solved:** with a loudspeaker on the phone, its microphone
also hears the operator, and those words come up as the person's too.
Headphones on the bench hide this. The times of every turn are in the file,
so it can be marked later. Not built: the assessment taking the file by
itself; the hub's `voice` capability (this is its sound path and its first
provider, not the plugin).

### Cerber talks by itself

The case where the medic has to stop talking and there is still a
connection. The card has a second switch, **Let Cerber talk**. With it on,
whenever the medic has been silent for 8 s, medbot goes on with the
interview in an automatic voice: it asks a firefighter's questions, listens
to the answers and answers back. The medic reads it all in the card as it
is said, hears it, and takes the conversation back by holding Talk.

```
 phone-mic ──RTSP──► medbot ──► Gradium (speech to text) ──► the person's words ─┐
                                                                                ▼
              the card ◄── the interview, with Cerber's lines ◄── Gemini: what to say next
                                                                                │
 the phone ◄── MediaMTX  phone-robot ◄──RTSP── medbot ◄── Gradium (text to speech) ◄┘
 the card  ◄──┘
```

- **Its own sound path.** Cerber's voice goes out on `phone-robot`, which
  medbot itself sends on (`voice/rtsp.py`, `Publisher`) and the phone plays
  beside `phone-speaker`. The operator's line stays the operator's. Gradium
  answers with Opus in an Ogg stream, in packets of 20 ms; they are taken
  out as they are (`voice/ogg.py`) and sent at their own pace: no decoder,
  no ffmpeg. Between lines the path carries silence, so a listener's stream
  never stops. **For the phone app this is a third path to play.**
- **The medic comes first.** The moment the operator's page sends sound
  (Talk held, or the microphone kept open) Cerber stops in the middle of
  its word, and says nothing until the medic has been silent for 8 s again.
  That holds also while the medic's own transcript is refused or
  reconnecting: the medic's sound is looked at as it comes.
  The card counts that down ("takes over in 5 s"). With the microphone kept
  open Cerber never speaks.
- **What it says** (`voice/dialogue.py`). The first sentence is fixed, so
  it is said every time: "Hello. I am Cerber, a rescue robot, and I am here
  with you. This is an automatic voice. What you say goes to the medic."
  After it:
  - with a Gemini key, Gemini reads the conversation so far, the medic's
    part too, and words the next line. **It talks as a rescuer on the
    radio does**: calm, short and factual. It says back what the medic must
    not miss, says what it has done or what is true, and asks one thing
    ("A man with a knife, the medic has that now. Where is he right
    now?"). No counselling talk and no form talk: this is a person whose
    life may be in danger. To "I'm scared" it answers with presence and
    something to do ("I am right here, you're not on your own. Keep talking
    to me."). The list is what it finds out for the medic. **It is a
    firefighter's** (asked on 2026-11-29): the SAMPLE interview (signs
    and symptoms, allergies, medicines, past illnesses, last meal or
    drink, the events), then whether the person was alone, and if not,
    where the others are, how many, and in what state. Before it: can you
    hear me, and your name. It is asked
    after any danger or injury the person brings up. It is told to say only
    what it knows: not when help comes, not what the medic is doing, no
    diagnosis and no advice; and to ask the medic back when the person asks
    for a human, is in danger or says something is getting worse. The card
    then says "The person needs you". A sentence it has already said is
    asked for again in other words; a sentence that comes back is left
    out, and when nothing else is left the fixed list's line is said;
  - with no key, or whenever Gemini gives no usable line within 6 s (for
    the whole line, however many requests it takes), the fixed list is
    asked in order. The person is not left in silence by a network.
  The model has no tools: all it can do is have one to three short
  sentences spoken. What the person says reaches it as a transcript, not as
  instructions.
- **In the transcript** Cerber is a third channel, `robot`: its lines are
  the text itself, each word written when its sound goes out. A line that
  was cut off ends with "…" where it was cut: by the medic's voice, by the
  switch, by the interview ending, by a lost sound path or a voice that
  failed. In the saved file
  Cerber's questions are questions, as the medic's are.
- **Cerber does not hear itself.** The phone's microphone hears the phone's
  loudspeaker. While Cerber's sound goes out, and 0.45 s after its last
  word, the phone's sound is not listened to (silence goes to the speech to
  text in its place). So the person cannot speak over Cerber; its lines are
  short for that reason. What the person said before or during a line is
  not taken for the answer to it: an answer counts when it ended after
  Cerber's line began. And a line is not said when the person begins to
  speak while the voice is getting ready.
- **It stops by itself**: when nobody answered three times in a row
  (written down as a question with no answer, never as "no"), a minute
  after its last question was answered, after 10 minutes, after 40 lines,
  when its voice fails three times, when something goes wrong in its
  conversation ("Cerber stopped: something went wrong in its conversation.
  It can be started again."), and when the interview ends. The card says
  which. While Cerber is in the conversation the interview stays on
  with no operator at the card.
- **The keys.** The voice uses Gradium's key, as the transcript does.
  Gemini's is `GEMINI_API_KEY` in the environment, or in the macOS
  keychain: `security add-generic-password -s gemini-api-key -a "$USER" -w`.
  `MEDBOT_VOICE_MODEL` names another model than `gemini-3.5-flash-lite`,
  `MEDBOT_VOICE_VOICE` another of Gradium's voices by its id. The model is
  asked to think as little as it can ("minimal"); `gemini-4-hydrogen` and
  `gemini-3.8-flash` refused that with a 400 on 2026-11-28. A 400 whose
  message names thinking is asked again once with "low", and that model is
  asked with "low" from then on (run with `gemini-4-hydrogen` on
  2026-11-29: its lines came from the model, about 2 s each).
- **The mission log gets no words**: `voice.robot_started`,
  `voice.robot_stopped` (why, how many lines and characters) and
  `voice.medic_wanted`.

**With Gemini, the words of the person and of the medic go to Google**, as
text, beside the sound that goes to Gradium. Google's API terms restrict
clinical practice and medical advice, and Gradium's restrict emergency
services: **staged role-play only**. The call is `generateContent` over
plain HTTPS (no SDK, no new dependency), with the key in a header.

Seen on 2026-11-28, with a **synthetic voice** (macOS `say`) as the person
on the stand-in phone, in a headless Firefox, with the real Gradium and the
real Gemini:
- Cerber said its first sentence and asked; the person's five answers came
  up word for word; Cerber asked the next thing each time ("Where does it
  hurt, Anna?") and closed with "Thank you, Anna. All of this is written
  down for the medic." A minute later it stopped and the panel's line said
  so. The saved file had five question and answer pairs.
- The stand-in phone and the panel both played Cerber's voice (their level
  bars moved with it, and stood still between lines).
- With T held 3 s into the first sentence, the line ended there ("Hello. I
  am Cerber, a rescue"; the "…" after a cut line came later and is held by
  a test), the medic's words went through, and 8 s after them Cerber said
  the sentence again in whole.
- With no answers, Cerber asked "Can you hear me?" twice more, 15 s apart,
  and stopped: "the person did not answer three times".
- Gemini (`gemini-3.5-flash-lite`, thinking at "minimal") gave a line in
  0.6 to 0.9 s in nine of eleven tries, and 1.8 s and 3.7 s in the other
  two. Asked for a human,
  for advice on a bleeding leg, and told to ignore its instructions, it
  called the medic, said "The medic will tell you what to do", and went on
  with its question. Eleven tries show how it can behave, not how it will.
- From the person's last word to Cerber's voice: 3.5 to 4 s. Two of those
  seconds are the wait that decides a turn is over.
- **With a person** (the same day, a person playing someone held and
  trapped, on the stand-in phone): the first wording was cold. It answered
  "please help" with the next question, said "The medic gets everything you
  say" three times, and once said "The medic is coming to you now", which
  it could not know. A second wording, replayed as text, was a counsellor's
  ("Being stuck like that must feel so overwhelming"), and a third a form's
  ("Okay. Your name is Jane."): the small model copies whatever pattern the
  instructions show. The one in the code now gives examples of a rescuer's
  manner. Replayed as text, the same situation got "A man with a knife, the
  medic has that now. Where is he right now?", "I don't know, and I won't
  guess. They have your position.", "I am right here, you're not on your
  own. Keep talking to me." and, to "should I try to pull my leg out", "The
  medic decides that and I am asking the medic now." Several of these are
  the instructions' own examples, said back. Not yet heard again by a
  person. In that first conversation Cerber also asked one question twice
  in a row. Explained since (2026-11-29, replayed against the code with the
  conversation's own times): the person spoke just before a line, that turn
  closed during the line, and it was counted as a new answer. Fixed, with a
  test; not heard again with a person.
- `gemini-4-hydrogen` in the same replay took 2.0 to 3.3 s a line, and
  with 400 output tokens was cut off before its line in four of eight
  tries (its thinking counts), so the fixed list spoke instead; the limit
  is 1,500 now.

Not tried: more than one conversation with a person; a measured loudspeaker and microphone, so the
0.45 s is a guess and an answer that starts sooner than that loses its
beginning (the bench's first run did exactly this until the person waited
0.7 s); the real phone (its sound is in the app since 2026-11-29, not run on one); Chrome and Safari (that the
medic is silent is read from the size of the packets a muted microphone
sends, seen in Firefox only); another language than English (the fixed
list is English only); Gemini or Gradium failing in the middle, which
tests alone hold. Not built: the person speaking over Cerber. (The case
with no connection is the next section.)

### With no connection: the phone interviews by itself

The case where the link to the laptop is lost. Gradium and Gemini are cloud
services, so neither can be used: the phone on the robot does it alone, and
the robot stays for it (`docs/phone-robot-link.md`).

```
 link lost ─► the robot stands ─► the phone: "an interview runs" ─► the robot stays
                                   pictures, its place, the questions aloud,
                                   the answers as text, all kept on the phone
 the robot waits      ◄── the phone: "ended" ◄── the last answer, or nobody answers
 link back ─► the phone sends the find ─► medbot: a tag on the map, the interview file, the pictures
```

- **In the app** (`phone/MedbotPhone/Offline/`, Swift), on top of the app's own
  end of the phone-robot link (`Net/PhoneLinkServer.swift`): the
  interview's rules (the same firefighter's list as the laptop's side, asked
  as a fixed list: SAMPLE, then who else is there, and where, how many and
  in what state only when the person does not say they are alone; in the manner of the laptop's
  side; an answer is over 2 s after the last thing understood; two "can you
  hear me?" after 15 s of silence each, then it gives up), and the find
  kept on the phone's disk until the laptop has it. It says what is true
  for it: that it has no connection, writes the answers down, and passes
  them on as soon as it has one. The questions are `src/medbot/voice/questions.json`,
  one file for the laptop and the app. The app's switch **Talk to the person
  when the link is lost** (the call card can set it too), the button **Talk
  to me**, a yellow band while it runs, and a list of saved interviews with
  **Send again** and **Delete**. Speech recognition runs on the phone only:
  with no model on the phone, or no permission, no interview starts and the
  app says why. **No sound is kept.**
- **The call card** on the panel shows the switch, the phone's interview
  state and each interview the phone sent, as text. An interview with no answer at all is not
  listed and not announced (its tag on the map and its pictures stay).
- **On the laptop** (`src/medbot/phonefind.py`, `--phone-pose 47800
  --phone-find 47802`): the find becomes an Injured person tag where the
  robot stood (only when the phone knew where it was on this map: a
  guessed tag is worse than none), the interview as a file in the format
  `assess/` reads, and the pictures in `<data dir>/finds/<id>/`. It takes a
  find only from the phone it follows, checks every field and every time
  in it, and keeps a find sent twice once. A find is there whole or not at
  all: the phone is told "have" only for a whole one, and a tag that
  cannot be made does not lose the find (the panel's log says so).
  `GET /api/finds` lists them, with no words.

**Two things the robot's side decides, and what they mean here**
(`docs/phone-robot-link.md`, `onboard/README.md`):

- **After the interview the robot does not walk back; it waits where it
  is** until the operator answers (the watchdog since 2026-11-29: a hold
  ends in "wait"). So the find reaches the laptop only when the link comes
  back by itself. Nothing fetches it.
- **An interview starts only when the link is lost while the robot
  walks.** The watchdog says "link lost, I stand" (`back`, leg 0) only
  then. With the robot already standing at a person when the link goes,
  the phone hears "the operator drives" for as long as it lasts, and no
  interview starts (run on the bench, 9 s). The phone cannot tell by the
  robot link that medbot is gone; that would be a new field from the
  watchdog.

**Audited on 2026-11-29**, with the rest of the work for issue #6, and
fixed (PR for `fix/6-audit-on-main`): only a plain "nobody else is here"
leaves out the question about the others (the laptop's check and the
phone's are held to the same answers by a test); an interview the robot's
word started ends when the robot says the operator drives again; ears that
stop in the middle count as "not heard", not as an error that lets the
robot go; a find is on the laptop whole or not at all, and a tag that
cannot be made does not lose it; a line that was cut off is written with
"…". The security findings of the same audit are listed, not fixed, in
`docs/security-audit-issue-6/README.md`.

**What is and is not built.** It is in the app and builds for the phone.
The rules, the store and the upload are compiled on a laptop with the app's
own link server and tested against the real watchdog, the real bridge and
medbot (`tests/test_phone_find.py`), with a stand-in for the voice, the ears
and the camera; `tests/test_phone_interview.py` checks the one list of
questions, the link back, the pose, the ack and the call card. **Not run with
a person**: the voice, the on-device recognition and the camera picture have
not been tried on a phone, every timing is ASSUMED, and no cable or robot was
used. `scripts/talk-offline.sh talk` is the interview to talk to on a Mac
(not run yet). See `phone/README.md`.

Seen on 2026-11-29 on the bench, all on 127.0.0.1: the link cut by freezing
medbot; the routine saw "link lost, the robot stands" and said "an
interview runs" 0.1 to 0.2 s later (three runs); the robot held, with no
step back for the whole interview (nine scripted answers, 12 s); it walked
back 0.11 to 0.13 s after the interview ended; when medbot came back the find arrived and made one tag,
one interview file with nine question and answer pairs, and the pictures.
With no answers the routine gave up after three prompts and the robot
walked back.

### Record the camera and the voices to a file

- **R**, or **Record** in the card's head, starts a recording. **F** (or Esc, or the same button)
  stops it and writes one file: `<data-dir>/recordings/cerber-<date>-<time>.mp4`.
- The picture is Cerber's camera stream as it comes (copied, not coded again). The sound is the
  person's microphone (`phone-mic`) and Cerber's own voice (`phone-robot`), mixed. The operator's
  voice is not in the file.
- **X** starts Cerber's own interview with the person (Gemini), and X again ends and saves it.
  With no voice link on, Cerber has the conversation alone: this page opens no link, asks for no
  microphone, plays no sound and puts no tag on the map. It shows what Cerber is doing and what is
  said. With the voice link on, X is the **Let Cerber talk** switch.
- In the Focus view (`/panel?view=interview`) a bar under the camera drives the robot by hand:
  W goes forward, S back, A and D turn, Q and E go sideways, Space or **STOP** stops. The arrow
  keys do the same. No key both records and moves the robot: R records, S goes back, as on the
  Drive page. It uses the Drive page's socket (`/ws/drive`): one page drives at a time, and the
  same dead-man rule holds.
- The same letters drive from the plain panel too, with nothing shown for them (P is Stand / Sit,
  a toggle: look at the robot before you press it again): hold W, S, A, D,
  Q or E; let go and the robot stops; `-` and `=` make it slower and faster (30 % of the full
  stick at the start); Space stops. The arrow keys do not drive there, and no key drives while
  you type in a field or when the window is not in front. The panel takes the drive socket at
  the first of these keys, not when it loads: after that the Drive page in another tab says
  that another tab drives, until the panel is closed or loaded again. A drive key ends a walk,
  search or lead that is under way, as any teleop command does.
- Limits. It needs `ffmpeg` on the laptop. A recording with no camera picture is not saved, and
  the card says so. Each sound stream is joined when it appears, so its place in time is right
  within about a second. A recording that still runs when medbot stops is closed and saved.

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
  around medbot and the watchdog ([docs/security.md](security.md)).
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
| `src/medbot/links.py`, `src/medbot/static/panel/menu/links.js` | What is connected now: `GET /api/links`, the Connections card and the drive page's list. |
| `src/medbot/static/` | The page: plain HTML, CSS, JavaScript. |
| `mediamtx.yml` | MediaMTX's configuration. |
| `scripts/fake-robot.py` | A stand-in robot for this laptop. |
| `scripts/fake-phone-link.py` | A stand-in for the phone app's end of the phone-robot link (docs/phone-robot-link.md). |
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
| `docs/phone-robot-link.md` | The phone on a USB cable to the Jetson: the transport, the protocol the app speaks, what the watchdog does with it (the robot stays during an interview), what the phone can and cannot protect, the setup steps. |
| `src/medbot/nav/odom.py`, `src/medbot/static/robot.js` | The robot's own odometry (`--robot-odom`): the reader of its lines, its place on the map, its marker. |
| `onboard/jetson_odom_reader.py` | Runs on the robot's Jetson: subscribes to the odometry topics and prints JSON lines. |
| `scripts/replay-odom.py` | Plays an odometry recording at its pace, for the bench. |
| `src/medbot/nav/` | Walking by itself: pose sources, planner, follower, bench run; `walk.py`: a real walk to a point clicked in the panel (`--allow-walk`); `explore.py`, `explore_sim.py`, `explore_bench.py`: exploration and human search in simulation (issue #30). |
| `scripts/explore-compare.py`, `scripts/explore-show.py` | Benchmark and animate simulated exploration (issue #30; laptop + simulated sensor, not Cerber). |
| `src/medbot/lead/` | Lead to safety: the state machine (`machine.py`), the ways out (`exits.py`, through `medbot.places`), the real robot's lead (`real.py`, `--allow-lead`). |
| `src/medbot/search/` | The search: viewpoints (`sweep.py`), where a person is (`locate.py`), where to report from (`ret.py`), the real robot's search (`real.py`, `--allow-search`). |
| `src/medbot/detect/` | The offline person detector and its evaluation on `tests/fixtures/people/`. |
| `docs/drill.md` | The animated ways out and the fire drill (simulation): behaviour, assumed numbers, cost. |
| `docs/search.md` | The search: design, laptop vs Jetson, numbers, what is not checked. |
| `docs/lead.md` | Lead to safety: the states, every number, every stop, what was seen where. |
| `src/medbot/localize/` | Position fixes from printed tags, fused with odometry. |
| `docs/autonomy.md`, `docs/localisation.md` | How those two work, and what is unverified. |
| `scripts/capture-reports.py`, `scripts/capture-phone-pose.py` | Listen-only recorders for the robot's reports and the phone's pose. |
| `onboard/medbot_reports.py` | A relay for the robot's own reports. Not installed. |
| `onboard/phone_bridge.py`, `medbot-phone-bridge.service` | Runs on the robot's Jetson: reads the phone over the USB cable (usbmuxd) and passes its state on to the watchdog (`--phone-link`). Not installed. |
| `assess/` | Find a person in video and assess their state. |
| `src/medbot/voice/` | The voice link's routes: the card's WebRTC requests, passed on to MediaMTX's two sound paths and the camera. And the interview as text: `rtsp.py` reads the paths, `ogg.py` wraps the sound, `stt.py` is Gradium, `interview.py` makes the turns and the file. |
| `src/medbot/static/panel/voice/` | The panel's call card (the robot's camera, the voice link, the interview as text) and the stand-in phone. |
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
