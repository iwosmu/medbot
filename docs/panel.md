# The operator panel (`/panel`)

![The panel on the first real scan: the space in 3D, four tags, the menu](panel/img/panel-real-map.jpg)

A second page of medbot (issue #1): a menu on the left, the scanned space in
3D on the right. The operator sees the LiDAR map, places incident tags on
it (fire, injured person, hazard, blocked path, access point, note), names
and edits them, and walks a Cerber through the space by clicking on the
floor. The page shows battery use and signal strength and keeps a mission
log.

**It is a simulation**, unless you start medbot with the real robot's
options. The Cerber on this page is a twin inside medbot. With
`--robot-odom` the page shows the real robot's measured pose instead. The
battery and the signal are models: the header's badge says "Simulation" once
(with the real robot on the page each simulated reading is marked "simulated"
itself); only the laptop's own wifi reading says "measured".

The page can reach the real robot in three ways only, and
`tests/test_panel_safety.py` holds it to them:

- **A walk to a clicked point**, only with `--allow-walk`: a click, then
  "Walk here" ([autonomy.md](autonomy.md)). A search and a lead need
  `--allow-search` and `--allow-lead` on top.
- **The drive keys** (W A S D, Q E; the drive bar of the Focus view,
  `/panel?view=interview`). One file, `static/panel/record-drive.js`, takes
  the drive page's socket, and only at a drive key, the bar's button or in
  the Focus view, never by loading the page. The socket's rules are the
  drive page's: one owner, the dead-man, the watchdog
  ([voice.md](voice.md), "Record the camera and the voices to a file").
- **Stop and Space** send the real robot a stop each time
  (`POST /api/walk/stop`), together with the twin's stop.

A whole session of twin commands sends the robot no datagram.

```bash
uv run medbot --direct-insecure --host 127.0.0.1 --no-video --map maps/room.yaml   # then http://127.0.0.1:8000/panel
```

`maps/` is not in git: a real map shows a real place. From a clean clone, use
the made-up floor: `--map examples/demo-floor/demo-floor.yaml`
([examples/demo-floor/README.md](../examples/demo-floor/README.md)).

- **The map** is the one of `--map`. Made with `scripts/scan-to-map.py --cloud`,
  the scan is also drawn as a point cloud ([mapping.md](mapping.md),
  section 5); without the cloud the walls are low blocks. With a clean model
  beside it (`scripts/scan-to-model.py`, section 7) the space is drawn as an
  architect's white model.
- **A scan from the phone** (`--phone-pose 47800 --phone-scan 47801`) becomes
  the panel's space by itself: no reload, no restart. First the map and its
  points, a few seconds later the clean model. A scan made with the phone held
  low gets a model all the same, with one line over the view that says so.
  Incidents stay; a real walk still needs a restart with `--map`
  ([mapping.md](mapping.md), section 4). To remake a model by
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
  on the pin. Stop and Space end it ([search.md](search.md)).
- **Lead to safety.** Needs an exit in `<map>.places.json`. Press **Lead to safety**,
  check the exit and the path (the simulated person is under its "Options"), then **Confirm**
  under the row. The row shows the state; under it the legs, the person seen or not, and
  the button that fits the state. Stop and
  Space end it ([lead.md](lead.md)). The map then shows one line, from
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
  panel one back. One tab drives the real robot at a time. The panel becomes
  that tab only at its first drive key or in the Focus view; until then both
  can be open and the drive page drives.

Seen on 2026-11-28 in headless Chromium on the first real scan (25 × 23 m,
1.1 M points), with real pointer events: the whole flow above, a reload, and
a restart of medbot. What the packages are built against:
[panel/CONTRACTS.md](panel/CONTRACTS.md). More pictures:
[mid-walk](panel/img/panel-walk.jpg), [a tag open for editing](panel/img/panel-tags.jpg),
[from the top](panel/img/panel-top.jpg).

## Run the simulation

```bash
uv run scripts/sim-live.py      # then http://127.0.0.1:8000/panel
```

It needs `spaces/space-v1`, which is not in git (a real space shows a real
place): make one from a scan with `scripts/make-space.py`
([mapping.md](mapping.md), section 8).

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

## Connections (a card on the panel, a list on the drive page)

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
| Internet | the laptop has a route and 1.1.1.1:443 answers | the interface |

`--phone-find` (what the phone gathered about a person with no connection)
is not in this list yet: `GET /api/finds` says whether it listens and what
came.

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

## The call card

The card in the panel's lower right corner (Cerber's camera, the voice link,
the interview as text, Record) has its own page: [voice.md](voice.md).
