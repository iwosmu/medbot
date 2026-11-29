# Walking to a point on the map (issue #7)

The operator picks a point on the floor map. The robot walks there. Teleop
takes over at any moment. This file says what exists, how to run it on the
bench, what is not verified, and what the first robot session must check.

Status, 2026-11-28: everything below runs against a **stand-in robot** on
this laptop. Nothing here has moved Cerber. No datagram from Cerber's
controller and none from a real phone has been seen yet. The panel can now
plan and start a walk to a clicked point, behind `--allow-walk` (below):
it, too, ran only against the stand-in.

## What exists

```
 pose source ──► MapAnchor ──► Follower ──sticks──► drive.Driver ──► lite3.Lite3Link ──UDP──► robot
 (reports | phone | guess)        ▲                     ▲
                    planner: map + start + goal         teleop: any command or stop ends the goal
```

| Path | What |
|---|---|
| `src/medbot/nav/pose.py` | `PoseSource`, `PoseSample`, `Pose2D`, and `MapAnchor`: the one place a source pose becomes a map pose. |
| `src/medbot/nav/reports.py` | Source 1. Decodes the controller's state reports. Listener for UDP 43897. |
| `src/medbot/nav/phone.py` | Source 2. `PlacedPhone`: the phone's pose on the map, as medbot's one phone listener (`phonepose.py`) places it. `PhoneMount`: the phone on the robot. |
| `src/medbot/nav/deadreckon.py` | Source 3. A guess from the velocities medbot sends. |
| `src/medbot/nav/odom.py` | Source 4. `RobotOdom`: the leg odometry from the Jetson's ROS topics (`--robot-odom`), placed on the map by the operator or from the phone. `PlacedOdom` for the follower; no walk uses it yet (docs/position.md). |
| `src/medbot/nav/floor.py`, `planner.py` | The map as a grid. `Planner.plan(floor, start, goal)`; `GridPlanner` is A*. |
| `src/medbot/nav/follower.py` | Walks a path through the `Driver`. |
| `src/medbot/nav/bench.py`, `draw.py`, `track.py` | The bench run, its pictures, and the phone-track picture. |
| `src/medbot/nav/explore.py`, `explore_sim.py`, `explore_bench.py` | Explore an unknown space and find a human (issue #30): growing map, frontiers, mission, report (`explore.py`, no network); simulated world (`explore_sim.py`); stand-in robot bench (`explore_bench.py`). |
| `src/medbot/drive.py` | New: `engage`, `auto_command`, `release`. Teleop kills the token. |
| `scripts/fake-robot.py` | New options: a pose, reports in the vendor's format, phone poses, drift. Off by default. `--phone-place TURN,X,Y`: relocalized poses in fake-phone.py's saved place. |
| `scripts/capture-reports.py`, `scripts/capture-phone-pose.py` | Listen-only. Save raw datagrams. Anyone on the wifi can send to them, so each has limits: the file stops at `--max-mb` (100 MB for poses, 500 MB for reports), at most `--max-rate` datagrams a second are saved (500 and 5000), a bad datagram is noted and skipped, and text from a datagram is printed with control characters made visible (`\x1b`). The report capture counts at most 64 kinds apart. Bind to one address with `--bind` to keep other networks out. |
| `onboard/medbot_reports.py` | A relay for the robot's computer: copies the reports to the laptop. Not installed. |

### The pose-source interface

```python
class PoseSource(Protocol):
    name: str
    def latest(self) -> PoseSample | None: ...

PoseSample(pose: Pose2D,        # x, y, yaw in the SOURCE's own frame; metres, radians, yaw left
           at: float,           # receive time, time.monotonic()
           ok: bool,            # False: the source says do not trust this (phone tracking limited)
           quality: str | None, # the source's own words
           frame: str,          # the frame's name; a new name voids the anchor (new ARKit session)
           guess_m: float|None, # not None: a guess, with the metres moved on it
           sigma_m: float|None, # the source's own error estimate, when it has one
           front_m: float|None) # metres to the nearest thing ahead, when the source sees that
```

A source never knows the map. `MapAnchor.at(start_on_map, sample)` ties the
operator's start pose to what the source said at that moment.
`anchor.to_map(pose)` is the only transform. The fusion in
`src/medbot/localize/` (another branch) can be one more `PoseSource`, or
can replace the anchor with its own map pose: give the follower a source
whose frame is the map and an anchor of two equal poses.

### The follower's rules

- **Its own speed cap**: 0.3 m/s forward, 0.15 m/s sideways, 0.5 rad/s
  (`Limits`). Full stick only turns a speed into a stick value. A higher
  full stick does not make it faster. A lower one makes it slower.
- **Fresh pose or stop**: the newest good sample is at most 0.5 s old
  (`max_age_s`). A jump of more than 0.30 m or 0.60 rad between two samples
  stops it. A new frame name stops it. All three end with "lost pose".
- **Teleop wins**: a command or stop from the driving tab, `POST /api/stop`,
  a closed socket, server shutdown and the dead-man all kill the follower's
  token inside the `Driver`. The follower then sends nothing more, not even
  a stop: teleop's own frames are already out. A dead goal never resumes.
- **Dead-man**: every command passes the `Driver`. A follower that hangs is
  stopped after 300 ms like a tab.
- **Something ahead**: the corridor check (below, "Do not hit things") slows
  it below 1.0 m along the way and stands it still below 0.5 m; held still for
  3 s ends with "blocked".
- **A guess is for short moves**: on dead reckoning alone it walks 2 m at
  most (`guess_limit_m`), then "lost pose".
- It ends with **arrived** (within 0.15 m, the normal stop sent),
  **cancelled**, **blocked** or **lost pose**. It never sends stand/sit.
- A goal is refused while teleop moves the robot, and while another goal runs.

### The planner

Cells are 0.05 m. The robot's centre may be only where everything within
0.46 m is seen, free floor: 0.36 m is the circle around the robot's corners
(0.61 x 0.37 m), 0.10 m is the margin (`margin_m`). Cells in the way, cells
not seen and the map's edge all block. Cells with less than 0.40 m to spare
cost more, so a path keeps to the middle. The answer is a path in map
metres, 0.10 m between points, or one of: "start blocked", "goal blocked",
"no path", "start off the map", "goal off the map".

Every point of a path passed the clearance check. A start that is too
close to something, but within 0.30 m (`start_snap_m`) of allowed floor, is
moved: the path starts at the nearest allowed cell's centre, not at the
start as given. `Plan.moved_start_m` says how far, and `Plan.detail` says
why. The follower brings the robot onto the path with its usual rules
(at most 0.60 m off the path).

On the real scan (`scan-13-19-42`): the hall, the east corridor and the
south corridor are one piece at 0.46 m. Two goals were tried outside it,
from the east corridor: (-2.5, 5.5) in the upper-left room and (14, 3) at
the far east end. Both are "no path" at 0.46 m and get a path at 0.36 m
(`--margin 0`). The rooms on the left are full of furniture and of floor
the scan did not see.

Nav2 is not used. `Planner` is the seam for it.

## Do not hit things: the corridor check

Every walk medbot commands runs through one check: `src/medbot/nav/guard.py`.
That is the click-walk in the panel, each leg of a search (legs are walks),
and the stand-in benches (`nav/bench.py`, `nav/explore_bench.py`). There is
the lead to safety too (docs/lead.md): its legs are `RealWalk` walks and its
turns on the spot are `Turner`s of the same walk, so both get the check. The follower asks the check before it
sends each command and multiplies its speeds by the answer.

### What the phone sends

The app sends an "ahead" report about 10 times a second, inside the pose
(phone/README.md, "ahead"). 9 sectors across the depth camera's whole view.
Each holds the nearest distance along the floor to a point between the floor
+ 5 cm and the robot's height + margin (0.80 m), the share of trusted pixels,
and the report's age. A thing counts when it fills 2 % of its sector, or,
since 2026-11-29, when it shows as many pixels as a small thing (about a drink
can) would at that distance: a can on the floor 2 m ahead counts. The report says when it cannot be trusted: tracking not
normal, no depth picture, the lens covered, the phone tilted down at the floor.
The old `front` number stays in every pose.

### The check

- **The body.** 0.61 × 0.37 m (nav/floor.py; no vendor drawing is in the
  repo) grown by a 0.10 m margin on every side (ASSUMED).
- **The corridor.** The grown body is swept along the command: forward,
  sideways and turning, in steps of 2 cm at the corner that moves most. The
  distance is how far it goes before a point the phone sees is inside it.
- **Slow and stop.** Nearer than 1.0 m along the way: slower, in proportion,
  to 25 % at least. Nearer than 0.5 m: stand still.
- **Not seen is not clear.** A sector with under 20 % of its pixels trusted
  (a dark or glass thing, or open space past LiDAR range) may hold a thing at
  the phone's near limit, 0.12 m: the check puts one there, so any motion
  whose path crosses it stops (`stop: a sector ahead along the way is not
  seen`). A report that does not see straight ahead is no reading, and so is
  one narrower than 40° (ASSUMED; the app's is about 65°). A distance of 0 m
  counts as a thing at the body, never as clear.
  - **Brief flicker on an edge sector (2026-11-29).** Seen on Cerber: with
    `--phone-mount 0.3,0,0`, a far open hall at 5–6 m in the leftmost sector
    flickered under 20 % confidence many times a second, putting its 0.12 m
    point inside the grown body and latching `"something was 0.00 m ahead"`.
    Now: (1) a non-centre sector last seen clear past `slow_m` (1.0 m) keeps
    its last distance (shrunk by `top_speed × dt`) for up to `0.5 s`
    (`unseen_hold_s`) while the pose frame stays the same and the heading
    turns at most 2.5 half-widths; straight ahead is never held. (2) A stop
    that comes **only** from unseen sectors does **not** latch: the robot
    still stands immediately, and ends `"blocked"` if it stays unseen for
    3 s, but resumes if the sector reads clear again.
  - **What stays unprotected:** if a dark or glass object enters a side
    sector that was clear past 1.0 m less than 0.5 s ago and yields no depth
    return at all, the robot can continue for up to 0.5 s (0.15 m at 0.3 m/s)
    before stopping; and an unseen sector that flickers in and out faster
    than 3 s will pause repeatedly rather than latching permanently.
- **Blind sides.** Moving where the phone does not look (sideways, back):
  half speed at most. A turn on the spot too: **the phone does not see the
  sides in a turn**, and the body's corners sweep 0.49 m from its centre.
  Things the phone saw are kept for 1.5 s on the pose's frame (ASSUMED), each
  report once, so a turn just after it saw something still counts it. A walk's
  first turn has nothing in that memory.
- **A near stop holds.** A walk stopped for a thing **seen** nearer than the
  stop distance does not go on by itself: the walk ends "blocked" after 3 s. A
  thing that near can drop under the view's lower edge while its sector reads
  the floor beyond as clear (sectors have no height). The operator starts a new
  walk. A stop from unseen sectors alone is not held (above), a slow-down is
  not held, and the Drive page's check does not hold.
- **A person.** The person detector (`detect/person.py`) runs on the camera
  picture about twice a second while a walk runs. A person within 20° of the
  way of motion (ASSUMED), seen in the last 1.5 s, doubles both distances
  (ASSUMED): slow under 2.0 m, stop under 1.0 m. The camera is taken as
  looking forward, 90° wide (ASSUMED, `search/locate.py`). Without the model
  file the person check is off and the pages say so; the rest of the check
  runs as before.
- **The ultrasound.** The robot's front ultrasound
  (`/us_publisher/ultrasound_distance`, read with `--robot-odom` as `us`) is a
  second stop on its own: under 0.50 m the robot stands, whatever the phone
  says. 0.50 m, not 0.30 m as before 2026-11-29: at 0.3 m/s the robot moves
  0.3 × (0.40 stop + 0.5 reading age + 0.05 tick + 0.05 link) + 0.10 noise
  = 0.39 m before it stands, more than 0.30 m. It is the only sensor that
  sees glass: the phone's depth sees through it (seen on 2026-11-29). Without
  `--robot-odom` there is no ultrasound: medbot says so at start, and the walk
  says "No ultrasound: the robot does not see glass." `--walk-need-ultrasound`
  refuses a walk without a fresh reading. `--walk-no-front` goes the other way:
  it plans and walks with no depth reading from the phone at all, and
  `--walk-free` drops the walk's other refusals with it (the odometry's turns,
  the phone and the odometry disagreeing, a slow link, the extra room for
  positions that read short; paths up to 50 m). With `--walk-free` a click the
  map gives no path to (the start or the goal "blocked", off the map, no path)
  is no refusal either: the plan is one straight line to the click, and its
  `direct` field says why the map gave none. Both are the operator's
  choice to walk with nothing seen ahead: **what stays** is the ultrasound's
  stop, the person check, Stop and the watchdog; without `--walk-free`, the
  planner's own room from walls too. Not run on Cerber yet (2026-11-29). `--us-stop-m M` sets the ultrasound
  stop threshold (0 to 2 m, default 0.50; 0 turns the ultrasound stop off;
  refused with `--walk-need-ultrasound`). **Seen on Cerber (2026-11-29):** at
  a start corner (walls 0.72 m side, 0.62 m back) the wide beam reads 0.43 m
  and blocks every start at 0.50 m. **What stays unprotected:** lowering
  `--us-stop-m` below 0.50 m leaves less than 0.39 m stopping room before
  glass at 0.3 m/s (and 0 disables the only sensor that sees glass); medbot
  prints a warning at start whenever `--us-stop-m` is below 0.50 m.
  **Seen on Cerber (2026-11-29, a search leg):** the robot ended close in
  front of a glass wall. The phone's sectors read 3.5–6.5 m through the
  glass, and the ultrasound read 4.5 m (no echo: the glass stood at an
  angle to the beam). Nothing on the robot saw the glass; only the map
  could have stopped it, and the operator's placement was more than 1 m
  wrong. **Near glass, trust only a placement "by place" (the phone
  relocalised in a saved place).** A placement by hand (matching the
  sectors to a wall) is still allowed, but it is ambiguous along a plain
  wall and the sectors see through glass.
- **After a turn on the spot (today).** The follower turns on the spot while
  the way is more than 0.7 rad (40°) off its heading, at up to 0.3 rad/s.
  Within 40° it goes forward at once, at up to 0.3 m/s (times cos² of the
  error). Before the turn the sectors may not cover the new way at all (the
  phone sees about ±31°). The first forward command needs a fresh report
  (0.5 s at most, its own age included) that sees straight ahead; that
  report can be from the end of the turn. There is no pause for new
  reports and no slow start. Proposed, not built: stand after a turn until
  3 fresh reports taken after it have come, then go at most 0.15 m/s for
  the first 0.5 m. Only backing straight away from it is let through. It is taken as
  pointing straight forward from the robot's front, with readings from 0.03 to
  4.0 m (both ASSUMED: neither is in the repo). A reading older than 0.5 s, or
  outside that range, is no reading.
- **No report, no walk.** No plan and no start without a fresh report. A walk
  under way stops when the report is older than 0.5 s, untrusted, or missing.
  It holds (the robot stands) and goes on by itself when a fresh report comes
  back within 2.5 s (`--walk-hold-s`); after that it ends "blocked". With
  `--walk-hold-s 0` it ends after 1 s, as before.
- **Blocked.** Held still longer than 3 s: the walk ends "blocked", with the
  reason, for example "stop: something was 0.48 m ahead along the way; a thing
  that near can leave the phone's view, so the walk does not go on by itself,
  for 3 s".

### The stop distance at top speed

| Part | Seconds | Source |
|---|---|---|
| The robot stands after a stop command | 0.40 | measured on Cerber |
| A thing can wait this long for the next report | 0.10 | the report rate |
| The oldest report the check takes (the depth picture on the phone, and since it came) | 0.50 | `max_age_s` |
| The wifi to the laptop | 0.05 | ASSUMED (the floor: the measured delay replaces it when larger) |
| The follower's tick | 0.05 | the code |
| **Sum** | **1.10** | |

**The link's real delay (2026-11-29).** Through the relay the link was
40 ms most of the time, with spikes of 0.3–2 s. A report's age does not
hold the time it spent on the way, so at the start of a walk medbot
measures the delay it can:

- **Measured:** the round trip to the watchdog on the robot
  (`Lite3Link.round_trip`). medbot pings the watchdog while the robot
  stands. A ping counts only when nothing else is in flight (every datagram
  acked, or older than 2 s and taken as lost), so the first ack after it is
  its own. No synced clock is needed. The median of the pings of the last
  minute counts; 3 at least. An ack counts from when it is read (each 0.05 s),
  so the time can be up to 0.05 s long: on the safe side.
- **ASSUMED:** the delay is the same each way (half the round trip). The
  phone's poses and reports come the same way, through the same relay, so
  the same one-way delay is added for them. Not measured: the phone's clock
  is not the laptop's.
- The start adds the one-way delay twice (the phone's report coming, the
  stop command going) and refuses when the robot then needs more than the
  0.5 m stop distance: "the link to the robot is slow (round trip 0.80 s):
  at 0.30 m/s the robot needs 0.66 m to stand … start medbot with
  --walk-speed 0.21 or less". `--walk-speed` (0.05 to 0.3, default 0.3)
  lowers the walk's top speed; it can never raise it.
- Spikes are not in the median. A spike longer than 0.5 s makes the pose or
  the report stale, and the robot stands (the hold, below). The robot's own
  dead-man (0.3 s without a command) stops it when the commands stop coming.
- With no relay (`--relay` not set) nothing is measured: the table above
  stands, and `GET /api/walk` says `"measured": false` in its `link` block.

At the walk's top speed, 0.3 m/s, the robot covers 0.3 × 1.1 = 0.33 m before
it stands. With 0.10 m for noise (ASSUMED) it needs 0.43 m. The stop
distance is 0.5 m, from the grown body, so 0.6 m from the body itself.
`GuardRules.check()` refuses a stop distance below that sum, so a faster top
speed cannot be set without a longer stop distance. The follower refuses a
speed cap above the check's top speed, and `--teleop-guard` caps the forward
stick at it.

### Teleop

The Drive page's keys are not held back. The page shows a red "Obstacle 0.4 m
ahead" box and the fan whenever something is within the slow distance of the
way straight ahead (and "(ultrasound)" for the ultrasound). `--teleop-guard`
(off by default) also slows and stops the forward stick as a walk would, and
caps it at the walk's top speed, 0.3 m/s; back, sideways and turning stay as
they are.

### On the pages

`GET /api/ahead` gives the fan (each sector: bearing, width, distance,
colour), the warning, the stop and slow distances in force, whether a person
is ahead, and whether the person check runs. The Drive page shows it under
STOP; the panel shows it in the walk block. Green: clear past the slow
distance. Amber: the robot slows. Red: it stands. Grey: not seen now. The
colours count from the grown body, as the check does.

### No detour

A blocked walk ends; it does not go round. A detour would need: the
obstacle drawn into the planner's map (the sectors give a bearing and a
distance, not a shape), a new plan from where the robot stands that keeps the
growing margin, a rule for how often it may try again, and a person watching,
because the map then holds things nobody has looked at.

### Seen on the bench (127.0.0.1, the stand-in robot, no real phone)

- `tests/test_nav_guard.py`: the corridor forward, sideways and turning, the
  stop distance at top speed, a person with a stand-in detector, the
  ultrasound stop, every stale or missing report, the pages' warning, teleop.
- `tests/test_phone_ahead.py`: the app's own sector code on ray-cast depth
  pictures: a bare floor is clear; a box at the left edge is in the left
  sectors only; a 4 cm step and a table top at 0.9 m are clear; a table edge at
  0.6 m is an obstacle; a covered lens and a phone looking down say so.
- **A person steps in from the side.** `scripts/fake-robot.py --phone-sectors
  --phone-person 1.0,1.5,1.2,1.0`: 1 s into the walk a person stands 1.5 m in
  front of the robot and 1.2 m to its left, and walks onto its line at 1 m/s.
  The robot slowed and stood still **0.60 m from the person** (the body's
  front to the person), after 0.65 m walked; the walk ended "blocked" 3 s
  later. Seen twice through medbot's own routes and the panel in a browser,
  and in `tests/test_nav_placed.py` (0.61 m). The person detector was not in
  this run (no model file in the worktree): the stop came from the sectors.

### Not verified

- The sectors from the real phone on the walking robot. The code ran on
  ray-cast pictures and in the app on the desk only.
- The ultrasound's direction and range, and its rate.
- The 0.05 s picture delay, the phone's one-way delay (taken as half the
  measured round trip to the robot), and the 1.5 s memory.
- The person check on the real camera during a walk.

## Click to walk in the panel (`--allow-walk`)

Added 2026-11-28. **No real walk was made with it.** Everything in this
section ran against the stand-in robot (`scripts/fake-robot.py`) on this
laptop. Nothing reached Cerber: no SSH, no robot address.

### The route

1. Start medbot with the phone, the robot's odometry and the option:
   `uv run medbot --direct-insecure --phone-pose ... --robot-odom ... --allow-walk`. medbot
   prints a notice that the panel can walk the REAL robot. Without
   `--allow-walk` every walk route refuses and says how to switch it on.
2. Place the robot on the map (part 1: "The robot is here" or "From the
   phone").
3. Click the floor in `/panel`. medbot plans (`POST /api/walk/plan`).
   Nothing moves. The panel draws the path and shows its length, or the
   reason it is refused.
4. Press **Walk here**. The page sends `{"t":"go","id":…}` over `/ws/walk`.
   medbot checks everything again and starts the walk. The panel shows how
   far it is along, the time, and the gap between the phone and the
   odometry.
5. **Stop** or **Space** ends it (`{"t":"stop"}`, or `POST /api/walk/stop`).
   The drive page's STOP and any teleop key end it too.

A new click replaces the plan, also when the new click is refused: "Walk
here" never walks to a goal clicked before. A plan expires after 60 s, or
when the robot is more than 0.3 m from the plan's start.

| Route | What it does |
|---|---|
| `GET /api/walk` | The state: allowed or why not, rules, plan, progress, check, result. |
| `POST /api/walk/plan` `{x, y}` | Plans from the robot's pose. Nothing moves. 409 with the reason when refused. |
| `DELETE /api/walk/plan` | Forgets the plan. |
| `POST /api/walk/stop` | Stops the walk under way. |
| `WS /ws/walk` | The state 5 times a second. Takes `go`, `stop`, `ping`, `search` (with `--allow-search`) and `lead` (with `--allow-lead`). |
| `GET /api/search`, `POST /api/search/plan`, `POST /api/search/stop` | The real robot's search (`--allow-search`): its state, its viewpoints from where the robot stands (the confirm), its stop. |
| `GET /api/lead`, `POST /api/lead/plan`, `POST /api/lead/do`, `POST /api/lead/stop` | The real robot's lead to safety (`--allow-lead`): its state, the nearest exit by path (the confirm), the operator's buttons, its stop. |

The search walks in legs of at most 2 m, each a plan and a start of this
walk with every rule above; it adds no way to move the robot. See
[search.md](search.md), section 6. **No real search was run.**

Lead to safety walks in the same way: legs of at most 3 m (`--lead-leg-m`),
each a plan and a start of this walk, never faster than it (`--lead-mps`,
at most 0.3 m/s). Between legs it turns on the spot to look back:
`RealWalk.turn` and the follower's `Turner`, with every check of a walk,
and two more (the body must not move 0.3 m, and the heading must change
within 6 s). It adds rules and removes none. When the link is lost, the
watchdog and the dead-man stop the robot as always, and the lead ends. See
[lead.md](lead.md). **No real lead was run.**

All of them sit behind the Host and Origin guard. The code is
`src/medbot/nav/walk.py`; the panel's part is `static/panel/menu/walk.js`
and `api.js`.

### The rules, each with a test (`tests/test_nav_walk.py`)

- **Off by default.** `--allow-walk` switches it on.
- **The follower's rules all stay.** Any teleop or the drive page's STOP
  ends the walk, also during a hold. The pose must be fresh (0.5 s) and must
  not jump.
- **Hold on a short gap, do not end (2026-11-29).** One walk on Cerber ended
  "lost pose: the newest good pose is 0.50 s old": the link through the
  relay has spikes of 0.3–2 s. Now a pose older than 0.5 s, or no fresh
  report ahead, makes the robot stand at once (zero speed; the walk keeps the
  robot). The walk says "Holding: no fresh position" or "Holding: no fresh
  view ahead" (`progress.holding` in `GET /api/walk`, the panel's line, the
  log's `walk.holding` and `walk.resumed`). **The robot does not answer**
  holds the same way: with the relay, no ack from the watchdog for 0.5 s
  (seen on Cerber: a walk ended 0.8 s after its start with "the watchdog on
  the robot does not answer"; the acks came back 50 ms later, and relay pings
  had spikes of 400–490 ms). The walk keeps the robot and sends zeros; it
  says "Holding: the robot does not answer" and goes on when the acks are
  back. The robot stands in that case anyway: the watchdog stops it after
  0.5 s with nothing heard, and its dead-man after 0.3 s without a command.
  After `--walk-hold-s` the walk ends "cancelled", as before. Without
  `--walk-hold-s` (0) a silent watchdog ends the walk at once, as before. It goes on by itself only when
  all of these hold: the gap stayed under 2.5 s (`--walk-hold-s`, ASSUMED),
  the pose is of the same session and frame, it moved at most 0.30 m during
  the gap, the report ahead is fresh, and no stop for a thing seen near is
  latched. Else the walk ends as before. Legs of a search and of a lead are
  walks, so they hold the same way. Seen on the bench only (the `gap` and
  `stale` cases below).
- **The page that started the walk must stay.** A closed socket ends the
  walk. So does a page that sends nothing for 3 s (it pings every second).
- **Refuse to plan or start** when the robot is not placed, the pose is
  stale, or the phone's tracking is not normal.
- **Refuse a goal** on a blocked or unseen cell, closer than 0.46 m to
  something, or with a path longer than 5 m (`--walk-max-m`).
- **A margin that grows with the walk.** At each point of the path the room
  to anything not floor must be 0.46 m plus 25 % of the distance walked to
  that point. Off the map counts as a wall. The coordinator asked for 25 %
  of the remaining distance. I used the distance walked so far, because the
  position error grows with the distance walked. At the goal this is 25 % of
  the whole walk.
- **Slow.** 0.3 m/s forward, 0.3 rad/s turning (the follower's own default
  is 0.5), no sideways. `--walk-speed` lowers the forward speed (for a slow
  link, above); nothing raises it.
- **Where the position comes from: `--walk-pose`** (2026-11-29). `phone`
  (the default) is as below: no change. `odom` (needs `--robot-odom`) walks
  on the odometry placed on the map (`nav/odom.py` `OdomWithView`), scaled
  by `--robot-odom-scale`. With `odom`:
  - the phone still gives the sectors ahead (and the camera to the search).
    The report keeps its own time and tracking, and the guard ages it from
    when the phone sent it. No fresh report still means no plan, no start,
    and a hold, then an end, while walking;
  - the check against the phone (below) is a **warning** on the page
    ("Warning: …", `walk.warning` once a walk), never a stop. A plan or a
    start with the two more than 0.5 m apart is not refused: it warns;
  - after a walk the odometry is **not** placed again from the phone;
  - an odometry that is not placed, is stale (1.0 s), or was dropped by a
    new stand-up refuses a plan and a start; a new stand-up during a walk
    ends it (a new frame), as before;
  - **the position grows less certain with the angle turned**: 0.05 m per
    90° turned since the odometry was placed (ASSUMED, from one measurement
    below). The plan's margin adds what was turned since the placement and
    the turns the path will make (to its first heading, then at each bend).
    Over 0.5 m (`--walk-gap-m`) a plan, a start and a turn are refused:
    "place the robot again". The page says "Position from the odometry, up
    to X m off after N° turned";
  - every stop rule stays: teleop, Stop, the dead-man, the corridor check,
    the ultrasound, the holds and their limits, the follower's jump check.
  Why: in a turn on the spot the phone's position is not usable (measured
  below), and with `phone` the check ends every route with a turn on the
  spot.
- **The phone is the position source** (`--walk-pose phone`). The odometry is a cross-check only,
  never fused. Everything counts **from the walk's start**: how far apart
  the two are at the first check is the zero (`nav/walk.py` `CrossCheck`).
  The walk stops:
  - when the two **drift** apart by more than 0.5 m (`--walk-gap-m`, the
    fixed part) plus 35 % of the distance walked (`--walk-gap-per-m`, the
    longer of the two distances). ASSUMED: the odometry read 30 % short of
    the phone on Cerber (2026-11-29), 10 to 25 % before (below). So a scale
    difference alone does not stop a walk; a heading that drifts does;
  - when the **phone's position jumps** (a relocalisation): the gap changes
    between two checks by more than 0.15 m plus 0.6 m/s (ASSUMED: the
    robot's top speed) times the time between them, or the time since the
    odometry's last line when that is longer. The odometry counts as fresh
    for 1 s, and after a pause its next line catches up the whole pause: a
    0.7 s pause read as a jump before (0.24 m against 0.21 m). A stale phone
    pose is left out of the check, so its catch-up after a gap counts over
    the whole gap too. "the phone's position
    jumped". The follower's own check (0.30 m between two phone samples)
    still holds;
  - when one moves less than half of the other over the last metre.

  A plan and a start are still refused when the two are more than 0.5 m
  apart (absolute). So that the next plan is not refused for the walk
  before, **the odometry is placed from the phone again when a walk ends**
  (`walk.odom_placed`), with the robot standing. A jump while the robot
  stands is then seen at the next plan or start, against the new
  placement. **Not** after a walk this check stopped (a drift, a jump, the
  ratio): then the operator decides which one to believe
  (`walk.odom_kept`). Drift from teleop is not cleared by itself: press
  "From the phone".
  The walk's `check` block (in `GET /api/walk` while it walks, and in
  the result) says what each source walked (`phone_m`, `odom_m`), the gap
  and its limit (`gap_m`, `limit_m`), the gap at the start
  (`start_gap_m`) and `odom_of_phone`. After a straight walk of over
  1.5 m the log says "the odometry reads N % of the phone"
  (`walk.odom_scale`, with the `--robot-odom-scale` that would match). It
  is never applied by itself.
  A walk without odometry runs without this check, and the panel says so.
- **The phone's sectors ahead** (or the old `front`) go through the corridor
  check ("Do not hit things"): slower below 1.0 m along the way, held below
  0.5 m; held for 3 s ends the walk. **A missing reading is not "nothing
  ahead".** No reading: no plan and no start. No reading while walking: the
  robot holds; after 2.5 s (`--walk-hold-s`) the walk ends "blocked".
- **One map.** The walk plans on the map medbot started with (`--map`).
  A scan sent from the phone (`--phone-scan`) makes a new map and places
  the phone on it, and the panel shows it at once (docs/mapping.md,
  section 4). The real walk does not follow: from then on it refuses to
  plan or start, and a walk under way stops: "a new map came from the
  phone: restart medbot with --map <that map>". On purpose: the real robot
  should not walk on a map that nobody has looked at yet. The walk also
  refuses and stops when the phone's pose names another saved place than
  the map's `medbot_place`.
- **No hidden scale correction for the phone.** `--robot-odom-scale`
  exists for the odometry; the phone's distances are used as they come.
- **The phone's mount.** `--phone-mount` is where the phone sits on the
  robot. On Cerber it sits 0.3 m ahead of the centre (`--phone-mount
  0.3,0,0`). At 0,0,0 the steered point circles in a turn on the spot, and
  a turn ends "blocked: the steered point moved X m in a turn (limit 0.30 m):
  is --phone-mount right?". medbot prints a warning at start when
  `--allow-walk` runs with the mount at 0,0,0.
- **The mission log** writes `walk.planned`, `walk.refused`,
  `walk.started`, `walk.holding`, `walk.resumed`, `walk.ended`,
  `walk.odom_scale`, `walk.odom_placed` and `walk.odom_kept`, each with
  `"source": "real"`. The panel
  reads them as "Real Cerber …".

### Measured on 2026-11-28 (one walk each, shoe lengths, not a tape)

| Source | Said | True (7 shoe lengths, ±0.1 m) | Short by |
|---|---|---|---|
| Leg odometry | 1.80 m | about 2.03 m | about 11 % |
| Phone | 1.63 m | about 2.03 m | about 20 % |

In the first walk the phone read 27 % short against the odometry. Both
sources read short, so the robot is farther along than either says. This is
why the margin grows with the walk. On the recording of that walk
(`tests/fixtures/walk-2026-11-28-pose-cut.jsonl`) the gap between the two
reached 0.55 m at about 23 s. The old fixed 0.5 m stopped it there; the
check that grows with the walk lets it pass (limit 1.17 m at that point):
the gap was the two scales, not a fault.

### Measured on 2026-11-29 (Cerber, the dog session)

- A walk ended after 0.22 m with "the phone and the odometry disagree by
  0.50 m (limit 0.50 m)". Between the placement and that stop the phone
  (ARKit, tracking normal, 21–30 poses a second, through a relay, so
  0.2–0.3 s late) said the robot moved 1.22 m and turned 47°; the
  odometry said 0.85 m and 37°. The odometry read about 30 % short
  (`--robot-odom-scale` 1.0, never measured), and `--phone-mount` was
  0,0,0 (not measured). The gap was absolute since the placement, so
  earlier drift used the whole 0.5 m before the walk started. This is why
  the check now counts from the walk's start.
- Another walk, from the session log (4 lines a second, in
  `tests/fixtures/walk-2026-11-29-cerber.jsonl`, numbers only): the phone
  walked 0.96 m and the odometry 0.56 m in 8 s; the gap from the start
  reached 0.29 m. The ratio rule stopped it ("over the last 1.0 m the
  phone says 1.01 m and the odometry 0.48 m"). In its last 0.75 s the
  odometry stood still while the phone moved about 0.3 m back toward the
  start. Not explained: a phone that slid back, or odometry that stopped.

- **Turns on the spot (measured 2026-11-29, Cerber, four 360° turns through
  `/ws/drive`, each closed on the odometry's yaw).** The phone was mounted
  0.3 m ahead of the centre, so its true path is a circle of 0.3 m.

  | Turn | Rate | Odometry turned | Phone heading turned | Odometry moved | Phone position ended from its start |
  |---|---|---|---|---|---|
  | 1 | 0.4 rad/s | 361.0° | 359.6° | 0.06 m | 1.14 m |
  | 2 | 0.4 rad/s | 360.7° | 361.7° | 0.07 m | 10.87 m (path 47 m, one step of 15 m; tracking "limited: excessive motion" for 3 s) |
  | 3 | 0.2 rad/s | 360.4° | 354.7° | 0.13 m | 3.25 m (path 30 m, 67 steps over 0.15 m; tracking "normal" all the time) |
  | 4 | 0.4 rad/s | 360.7° | 357.5° | 0.05 m | 2.12 m |

  Reading: in a turn on the spot the phone's heading stays within 1–6°,
  but its ARKit **position** is not usable, and its tracking state does not
  say so. The odometry closes the turn within 1° and 5–13 cm.
- **But the robot slides more than the odometry says.** After turn 4, the
  centre of the robot on the floor (measured by hand) had moved 8 cm back
  and 15 cm to the right: 17 cm. The odometry said 0.051 m. So the odometry
  under-reads the slide in a turn about 3 times (one measurement). Hence
  0.05 m per 90° turned (ASSUMED, until measured again).
- **The odometry's distance scale is ASSUMED** (`--robot-odom-scale`
  1.0): it read about 30 % short of the phone once (above), 10–25 % before.

**For a first real walk:** 1–2 m, in open floor, a person at the robot with
the drive page open. Keep the 5 m cap.

### Bench results

`uv run python -m medbot.nav.bench_walk` runs each case through medbot's
real routes (`/api/walk/plan`, `/ws/walk`) against the stand-in robot, on
a map made from fake-phone.py's scan (`bench-place`). Start (1, 1), goal
(3, 2), plan 2.24 m. Pictures and `numbers.json` go to
`nav-local/bench-walk/`. `--serve PORT` leaves the arrive case running for
a browser.

| Case | Outcome | Walked | Note |
|---|---|---|---|
| `arrive` | arrived | 2.14 m, 7.4 s | 0.11 m from the goal (true) |
| `stop`: Stop in the panel at 4 s | cancelled | 1.14 m | |
| `closed`: the page closes at 4 s | cancelled | 1.14 m | "the page that started the walk closed" |
| `stale`: the phone stops sending | lost pose | 1.29 m | held 2.5 s, then "the newest good pose is 2.51 s old … did not come back" (2026-11-29) |
| `gap`: the phone is silent for 1 s at 3 s | arrived | 2.15 m, 8.0 s | `walk.holding`, `walk.resumed`; 0.11 m from the goal (2026-11-29) |
| `diverge`: the phone's heading drifts 60° a metre | lost pose | 1.45 m | drifted 1.03 m apart, limit 1.01 m (2026-11-29) |
| `odom`: as `diverge`, with `--walk-pose odom` | arrived | 2.17 m, 7.5 s | 0.09 m from the goal (true); one `walk.warning`, the phone 1.97 m off at most (2026-11-29) |
| `short`: odometry reads 30 % short | arrived | 2.09 m (phone) | "the odometry reads 69 % of the phone", then placed again (2026-11-29) |
| `jump`: the phone's position jumps 0.25 m at 3 s | lost pose | | "the phone's position jumped" (2026-11-29) |
| `depth`: the depth reading stops | blocked | 1.15 m | held, then "no reading ahead from the phone, for 2.5 s" (2026-11-29) |
| `passer`: something 1.3 m ahead for 3 s | arrived | 2.14 m, 9.2 s | slowed, waited, walked on |
| `far`: goal (4.6, 2.9) | refused | | the growing margin: 1.30 m of room, 1.32 m needed |
| `off`: no `--allow-walk` | refused | | "start medbot with --allow-walk" |

In every case: top speed [0.3, 0.0, 0.3], nothing moved after the end, 0
stand/sit frames.

The panel was checked in a browser against `--serve` at 1440×900 and
390×844: plan, refusal, walking, arrived, Space, the mission log, and the
"off" state.

### Not tried

- **A real walk.** Not one. The robot, its controller's answer to these
  commands, and the real phone on the walking robot are untested.
- The depth reading and the sectors from the real phone during a walk.
- The 25 % margin against a real wall. The numbers above are one walk each.
- The panel has no phone layout. At 390 px the menu keeps its width and the
  3D view is narrow. This was so before this work.

## Run it on the bench

```bash
uv sync
uv run pytest                                  # 123 tests, no robot needed, about 95 s
mkdir -p nav-local/maps                        # nav-local/ ignores itself in git
cp <the map's .yaml and .png> nav-local/maps/
uv run python -m medbot.nav.bench              # all cases at once, about 1 minute
uv run python -m medbot.nav.bench --case clean drift --start 10,5.2,180 --goal 4.6,-7.0
```

Each case starts `scripts/fake-robot.py` as its own process on free loopback
ports. Commands go through `Lite3Link` and `Driver` in the robot's real
frames. Poses come back in the vendor's report format or in phone pose v1.
The stand-in writes its true pose to a file; the follower never sees it.
Pictures and `numbers.json` go to `nav-local/bench/`.

Results on `scan-13-19-42`, start (10.0, 5.2) facing west in the east
corridor, goal (4.6, -7.0) in the south corridor, plan 16.3 m:

| Case | Outcome | Walked | True error at the end | Note |
|---|---|---|---|---|
| `clean`: odometry with no error | arrived | 16.1 m, 54 s | 0.11 m | |
| `drift`: 3 % long, 1.5 deg/m heading, 1 cm jitter | "arrived" | 15.6 m, 52 s | **about 3 m** | believed 0.15 m; the true body crossed a wall |
| `teleop`: the tab turns the robot at 8 s | cancelled | 2.4 m | | nothing moved after teleop let go |
| `stop`: the stop route at 8 s | cancelled | 2.4 m | | |
| `cut`: the reports stop at 8 s | lost pose | 2.6 m | | stopped 0.53 s after the last report |
| `guess`: dead reckoning only | lost pose | 2.0 m | | the 2 m limit |
| `phone`: 0.5 % long, 0.3 deg/m, short losses | arrived | 16.0 m, 53 s | 0.62 m | |
| `phone-lost`: tracking limited for 2 s | lost pose | 2.2 m | | |
| `phone-reset`: the ARKit session restarts | lost pose | 2.7 m | | |
| `phone-obstacle`: something 1.6 m ahead stays | blocked | 2.9 m | | stood 0.49 m from it |
| `phone-passer`: something ahead for 5 s | arrived | 16.1 m, 55 s | 0.11 m | slowed, waited, walked on |

The phone rows above were measured before the walk used the placed pose
(2026-11-28, own listener). After that change, on a map made from
fake-phone.py's scan (`bench-place`, start (2.2, -0.5), goal (5.5, 1.0),
plan 3.6 m; the first scan's map was not on the laptop):

| Case | Outcome | Walked | True error at the end | Note |
|---|---|---|---|---|
| `clean` | arrived | 3.5 m, 12 s | 0.11 m | |
| `phone`: placed by the operator at the start | arrived | 3.5 m, 12 s | 0.11 m | |
| `phone-lost` | lost pose | 2.2 m | | "limited:insufficient_features" |
| `phone-obstacle` | blocked | 2.5 m | | stood 0.48 m from it along the way (the grown body), with the corridor check |
| `phone-reset` | lost pose | 2.8 m | | "the phone is not placed on the map" |
| `phone-place`: placed by itself, the session restarts at 6 s | arrived | 4.1 m, 14 s | 0.11 m | its own start and goal in the room; no click |

`uv run python -m medbot.nav.bench --case phone-place` makes its own map.
The other cases need `--map`.

Stand/sit frames in all runs: 0. The drift numbers are made up: nobody has
measured Cerber's odometry. The `drift` row shows what the system cannot
see by itself, not what Cerber will do.

## Not verified against the real robot

1. **The report format.** The layout is from the vendor's public header
   (`DeepRoboticsLab/Lite3_ROS`, `protocol.hpp`). A test compiles the
   header's structs and compares sizes and offsets: 220 bytes for the state,
   the payload at offset 12, 4 padding bytes after the three ints. That
   proves the decoder matches the header on this laptop's compiler. It does
   not prove Cerber sends that. Not known: whether the controller's build
   packs the same way, the header's `size` and type fields, the rate (the
   stand-in sends 100 a second: assumed), the meaning of the state numbers,
   the units and sign of yaw (the vendor's code treats it as degrees), and
   whether port 43897 carries other frames (the MotionSDK uses the same port).
   The decoder accepts exactly 220 bytes with code 2305 and finite, sane
   numbers. Everything else is counted and ignored.
2. **What `pos_world` is.** Whether it and yaw share one frame, where its
   zero is, whether it resets (on stand-up, on a mode change), how much it
   drifts.
3. **That the reports can reach the laptop at all.** Today they go to the
   second computer. See the relay below.
4. **Phone pose v1.** Written from the format's text. No real datagram seen.
   The mount takes the heading from where the camera looks, so the landscape
   side does not matter; this is tested with made-up rotations only.
5. **How the robot follows commands**: its delay, whether it holds 0.3 m/s,
   how it turns on the spot, what a 0.10 m/s command does. The stand-in's
   answers are guesses (0.15 s lag, stop 0.5 s after the last command).
6. **The speed cap on the robot.** The cap is tested on the wire. The
   watchdog's own clamps are another branch's.
7. **The map against the building.** Furniture moves. The scan has holes.
8. `onboard/medbot_reports.py` ran on loopback only.

## The first robot session: answer these in this order

A person stands at the robot with the vendor's pad. The robot is on the
stand until step 5. Plan section 4 applies.

1. **Do the reports reach us?** Decide how (the relay below, or the
   controller's target changed to the laptop). Run
   `python3 scripts/capture-reports.py`. Which sizes and codes come, how
   many a second? Is there a 220-byte frame with code 2305?
2. **Does the decoded state make sense, robot standing still?** Battery near
   what the pad shows, roll and pitch near 0, position steady. Pick the
   robot up and turn it by hand 90 degrees to the left: does yaw go up by 90?
3. **Does the pose follow the robot?** Walk it with the pad along a tape
   measure: 2.0 m forward, 1.0 m to the left, a full turn. Compare with the
   capture: scale, sign of y, sign of yaw, and whether x points where the
   robot faced at power-on.
4. **Does the pose reset or jump?** Sit, stand, switch auto and manual, and
   watch `pos_world`.
5. **How much does it drift?** Walk a 5 m square by pad, back to a tape mark.
   The gap is the number the `drift` case needs.
6. **Phone, no robot needed:** walk the phone through the scanned rooms with
   `scripts/capture-phone-pose.py`, start and end on one mark, then
   `python -m medbot.nav.track`. Does the track stay inside the walls?
7. **Only then, the follower.** On the stand first: does it send what the
   bench shows, does a key press end it? Then on a clear floor, 1 m straight
   ahead, a person at the pad. Watch the watchdog (#2) is installed first.

## The relay on the robot (needs the user's go-ahead and a person at the robot)

**Read this first (2026-11-28).** The second computer, a Jetson, already
publishes the same reports as ROS 2 topics: `/leg_odom2`
(`nav_msgs/Odometry`, 79 Hz), `/imu/data` (158 Hz), `/joint_states`,
`/us_publisher/ultrasound_distance`; Humble, domain 42, CycloneDDS. Reading
them changes nothing on the robot. The relay below changes the vendor's
configuration, so use it only if the topics are not enough. Not measured:
the leg odometry while the robot walks.

`onboard/medbot_reports.py` installs nothing by itself. The steps below
change the vendor's configuration. Do not do them without the user's
go-ahead. The file's place and the restart commands are from the vendor's
MotionSDK README (`DeepRoboticsLab/Lite3_MotionSDK`) and are **not checked
on Cerber**: look first.

1. Find the file: `find ~ -name network.toml 2>/dev/null` (the vendor's notes
   say `~/jy_exe/conf/network.toml`). Read it. It names the target address
   and port (today 192.168.5.100 and 43897).
2. Back it up: `cp network.toml network.toml.before-medbot-$(date +%F)`.
3. Copy `onboard/medbot_reports.py` to the robot's computer (as `ysc`,
   anywhere in its home). Start it first, in a terminal that stays open:
   `python3 medbot_reports.py`. It listens on 127.0.0.1:43897, sends every
   datagram on to 192.168.5.100:43897, and to a laptop that subscribes.
   To let only the laptop subscribe, add `--subscribe-from <laptop address>`
   (or the Jetson's `192.168.5.100` for the Tailscale path). Default: any
   address, as before.
4. The one-line change: the target address in `network.toml` becomes
   `127.0.0.1`. The port stays.
5. Restart the controller so it reads the file. The vendor's notes use
   `sudo ./stop.sh` and `sudo ./restart.sh` in `~/jy_exe/scripts`; we have
   no sudo so far. Switching the robot off and on does it too. The robot
   lies down for this: it must not stand when the controller restarts.
6. Check: the relay prints "received" going up and "to old target" equal to
   it. On the laptop: `ReportListener().start("0.0.0.0", subscribe=("192.168.2.1", 43899))`.
   The listener then takes reports from the relay's address only. It binds
   to loopback by default, and a bind to another address needs one sender:
   `subscribe` with an IP address, or `only_from`. Otherwise it refuses to
   start. The reports have no authentication.
   or, with `--laptop <address>:43897` on the relay,
   `python3 scripts/capture-reports.py`.
7. The relay does not start at boot. After a reboot, with nobody starting
   it, the second computer gets no reports. Starting it at boot needs a
   decision (a systemd user unit, or root).
8. Undo: copy the backup over `network.toml`, restart the controller, stop
   the relay.

Open points: whether this file's target is the one for the 2305 state
reports; whether the vendor's software on the second computer minds that
the datagrams now come from another source port.

## The phone as a pose source

- **One position.** The walk uses the phone's pose on the map as
  `src/medbot/phonepose.py` places it: by itself from the saved place (a
  map from a scan in our app), or by the operator ("The phone is here").
  That is the position the page shows. `PlacedPhone` reads it from the
  listener's `Tracker`. nav has no parser and no socket for the phone.
  Its frame is the map, so the follower's anchor is the identity
  (`PlacedPhone.anchor()`).
- **The rules are the page's.** No position when the phone is not placed,
  has not found the saved place, or is in another place than the map's:
  the follower does not start, and says why. A pose older than 0.5 s
  (`phonepose.STALE_S`) or with tracking not `normal` stops it. When the
  operator places the phone again, the frame's name changes and the walk
  stops.
- Wire format: "medbot phone pose v1", JSON over UDP, 30 a second
  (phone/README.md). The optional `front` key is the distance ahead from
  the phone's LiDAR. The follower reads it from the same pose.
- `PhoneMount` holds everything about the phone on the robot: the offset
  from the robot's centre, the direction it looks, and the projection to x,
  y, yaw on the floor (X = ARKit x, Y = -ARKit z; heading = where the camera
  looks, on the floor). A camera more than 60 degrees from level is not
  trusted for heading.
- ARKit's origin and heading are those of the phone when the session
  started. With the operator's place, a new session drops the place
  (phonepose), and the follower stops. In a saved place every session that
  has found the place is in the same frame, and the walk goes on.
- iOS gives the camera to one app at a time. While our pose app runs ARKit,
  no other app can stream the phone's camera. Pose and the video for issue
  #5 must come from the same app.
- Draw a capture: `uv run python -m medbot.nav.track <capture.jsonl> --map
  <map.yaml> --start X,Y,DEG`. The scan's own origin is map (0, 0).

## Explore and find a human (issue #30), simulation only

**In the panel** this is the simulated search's second start, **Explore the
building** (`src/medbot/twin/explore.py`; docs/search.md, section 3): the
twin walks the frontiers this `Mission` picks, its simulated camera (not the
range check below) sees the people, and a find becomes a simulated Injured
person incident, as "Search this room" makes one.

**What ran where:** the planner ran on the laptop; simulated range sensor and
simulated person detector (and the stand-in robot over loopback UDP in the
bench), not Cerber. Nothing here has moved Cerber, read live iPhone LiDAR
scans, or run a real person detector.

### How it works

`src/medbot/nav/explore.py` has no network imports and does not talk to a
robot. It sits on top of `FloorMap`, `GridPlanner` and `draw.py`:

- **`GrowingMap`**: a grid where each cell is not seen, floor, or wall, plus a
  `searched` mask for floor cells checked within the camera's shorter detection
  reach (`detect_range`, default 3.0 m vs range sensor 4.0 m). Floor seen by
  the range sensor between 3 m and 4 m can be planned across immediately, while
  staying unsearched until the camera looks at it too. `GrowingMap.save` writes
  a `map_server` PNG + YAML that `FloorMap.load` reads back.
- **Frontiers**: searched floor cells next to not-seen or unsearched cells, in
  connected groups. At each step `Mission` picks the reachable frontier that
  shows the most new area within `detect_range` per second of walking
  (`gain / (metres / speed + stop_s)`). `nearest_first=True` picks the nearest
  frontier instead, as a baseline.
- **`Mission`**: phases `explore`, `return`, `done`. It heads home on its own
  growing map when a person is found, when no worthwhile frontier is left, or
  when the remaining time budget is down to `home_margin * seconds_home + home_spare_s`.
  Frontiers the robot's body cannot reach (e.g. behind a narrow gap) are listed
  in `not_reached`.
- **Report and picture**: `Mission.report()` returns JSON-safe values — phase,
  reason, `found`, `people`, `time_s`, `walked_m`, `seen_m2`, `searched_m2`,
  `seen_fraction` (fraction of the map grid mapped so far), `home`,
  `not_reached`, `track`, and map metadata. `draw_mission` draws the grown map,
  route, start, people, and unreachable frontiers with `nav/draw.py`.

Two runners exercise `Mission` without a real robot:

- `src/medbot/nav/explore_sim.py`: `World` (a hidden true map, or
  `World.from_floor_map` from any `map_server` YAML), a simulated 360° range
  sensor, and a line-of-sight person detector. The robot moves along planned
  paths with no physics and perfect position.
- `src/medbot/nav/explore_bench.py`: drives `scripts/fake-robot.py` over
  loopback UDP through `Lite3Link`, `Driver`, `ReportListener` and `Follower`
  (the team's walk), replanning as the map grows. Teleop cancels the mission
  immediately and never sends stand/sit.

### How to run it

```bash
uv run pytest tests/test_explore.py
uv run scripts/explore-compare.py                                           # 8-room building, gain/s vs nearest-first
uv run scripts/explore-compare.py --map nav-local/maps/scan-13-19-42.yaml --start 10.0,5.2
uv run scripts/explore-show.py                                              # writes nav-local/explore/explore.gif, .png and -map.png
uv run python -m medbot.nav.explore_bench                                   # stand-in robot over loopback UDP
```

### Measured in simulation (2026-11-28, laptop only)

All runs below used 0.3 m/s walking speed, 4.0 m simulated range sensor, 3.0 m
simulated camera detection reach, and 40 random person positions (0.3 m clear
of walls).

Simulated 8-room corridor building (`20 m × 12 m`, `228 m²` of floor):

| Strategy | Found after (mean) | Worst | Not found | Nobody there: time | Walked | Floor seen |
|---|---|---|---|---|---|---|
| `gain per second` | 98 s | 282 s | 0 / 40 | 601 s | 179 m | 100.0 % |
| `nearest first` (baseline) | 128 s | 328 s | 0 / 40 | 367 s | 109 m | 100.0 % |

Real LiDAR scan used as the hidden world (`scan-13-19-42.yaml`, `25.1 m × 23.1 m`,
`207 m²` of connected floor, start `(10.0, 5.2)` in the east corridor):

| Strategy | Found after (mean) | Worst | Not found | Nobody there: time | Walked | Floor seen |
|---|---|---|---|---|---|---|
| `gain per second` | 63 s | 192 s | 12 / 40 | 413 s | 120 m | 60.5 % |
| `nearest first` (baseline) | 59 s | 195 s | 12 / 40 | 258 s | 73 m | 61.0 % |

On `scan-13-19-42.yaml`, both strategies miss the same 12 places and see about
61 % of the connected floor because the rooms on the left are filled with
furniture and narrow passages that the 0.46 m inflated planner cannot enter;
those edges are reported in `not_reached`.

Against the stand-in robot (`uv run python -m medbot.nav.explore_bench`,
6 m × 4 m two-room world, person at `(4.8, 2.5)`): found the person after 2.2 s
and returned to the start in 9.6 s (1.08 m walked, 2 legs, 0 stand/sit frames).

### Not verified (issue #30)

- **Real sensors.** Neither the iPhone LiDAR scan stream nor the person
  detector (#5) feeds `GrowingMap` or `Mission` yet.
- **Position drift.** `explore_sim` assumes perfect position and
  `explore_bench` uses drift-free stand-in reports. Real drift will bend the
  growing map.
- **2D and guessed ranges.** The map is 2D (a person behind a table can be
  hidden), and the 4 m / 3 m sensor ranges are guesses until measured.
- **Panel and real out-of-contact.** The panel button/report display (panel has
  its own owner) and running the planner on the Jetson with no link are not
  built here.
- **Cerber.** Nothing here has run on the real robot.

## Limits to keep in mind

- With the robot's reports only, nothing corrects drift. The `drift` case
  ends about 3 m from the goal while reporting "arrived". Short goals, a person
  watching, and position fixes from another source (camera tags, the phone)
  are what make this usable.
- Without the phone's report ahead, a real walk does not start. The bench's
  odometry-only sources walk without it (`Guard(require=False)`): they are
  blind to anything not on the map.
- The follower runs on the laptop. When the link is lost it stops sending,
  and the watchdog on the robot (#2, #11) decides what the robot does.
- One map loader: `nav/floor.py` reads through `app.load_map`. It imports
  it inside `FloorMap.load`, because `app.py` will import `nav` for the
  "click a point" routes. The loader should move to its own module.
