# Lead to safety

The ask: the robot stands by a person who can walk. The operator presses
**Lead to safety**. medbot picks the nearest exit by path, shows the route,
the metres and the exit's name, and waits for **Confirm**. Then the robot
walks there slowly, and after each leg it turns to look back for the
person. It stops 1.5 m before the exit point, says so, and logs each step.

| Part | Where | State |
|---|---|---|
| The lead's rules (one state machine) | `src/medbot/lead/machine.py` | Built. Every state and stop has a test. |
| The ways out | `src/medbot/lead/exits.py` | Built. Reads them through `medbot.places` (section 4). |
| The lead with the simulated Cerber | `src/medbot/twin/lead.py`, panel | Built. **Seen in the browser**, every state. |
| The lead with the real robot | `src/medbot/lead/real.py` | Wired behind `--allow-lead`. **Off by default. Never run on the robot.** Seen against the stand-in robot only. |
| The turn on the spot | `src/medbot/nav/follower.py` `Turner`, `RealWalk.turn` | Built. Tested against the stand-in robot. |

## 1. The flow in the panel

1. **Lead to safety** (the card under Search). With no exit on the map the
   button is off and says **Add an exit on the map first**.
2. **The plan card**: the exit's name, the metres by path, the number of
   legs, the path drawn on the map (one line from Cerber to the exit, as a
   walk's path is drawn, and a ring at the exit). While the lead is under way the
   line starts where Cerber stands, and the simulated person is a small square
   labelled "Person · 1.6 m behind". The routes to the nearest AED, kit and
   exit are not drawn during a lead. When the exit comes from the building
   plan, the card says **This exit comes from the building plan and was
   not checked on the floor**. Nothing moves yet.
3. **Confirm** or **Cancel**. For the simulated Cerber, pick the simulated
   person first: Follows, Stops a while, Stays behind, Nobody there.
4. **The status card**: the state, the metres and legs done, the person
   seen or not (and how far, and when), what the robot says, and one big
   button for the state (below).
5. **STOP** stays where it is, under the card. It always works.

| State | The big button | The others |
|---|---|---|
| walking | (none) | End the lead |
| turning, looking, waiting | Person follows | |
| person not following | Go back to the person | Go on anyway, End |
| going back | Person follows | |
| at the exit, ended | Done | |

**Person follows** works in every state where the robot looks: the
operator sees the camera and says the person is there. During a turn it
counts once the turn is done.

## 2. The states

```mermaid
stateDiagram-v2
    [*] --> planned: Lead to safety (nearest exit by path)
    planned --> [*]: Cancel, or 60 s old, or the robot moved 0.3 m
    planned --> walking: Confirm
    walking --> turning: a leg done, not the last
    walking --> at_exit: the last leg done (1.5 m before the exit)
    turning --> looking: the turn is done
    looking --> walking: person seen within 4 m, or Person follows
    looking --> waiting: not seen for 3 s
    waiting --> walking: person seen, or Person follows
    waiting --> not_following: not seen for 20 s
    not_following --> going_back: Go back to the person
    not_following --> walking: Go on anyway, or Person follows
    going_back --> walking: person seen on the way back (the robot stops that leg)
    going_back --> looking2: a leg back done
    looking2 --> going_back: not seen for 3 s, and path left behind
    looking2 --> not_following: back at the start of the path
    looking2 --> walking: person seen
    at_exit --> [*]
    walking --> ended: any stop
    turning --> ended: any stop
    looking --> ended: any stop
    waiting --> ended: any stop
    not_following --> ended: End, or any stop
    going_back --> ended: any stop
    walking --> paused: twin, walk back on: the link is lost
    turning --> paused: the same
    looking --> paused: the same
    paused --> walking: the person answered, no walk back (the state it held)
    paused --> not_following: the watchdog walked Cerber back
    paused --> ended: End, or any stop
    ended --> [*]
```

`looking2` is the state `looking` after a leg back: it looks for 3 s,
then walks the next leg back. The code has one state for both
(`Lead.after_back`). "Any stop" is in section 5. `paused` is only in
the twin with the walk back switched on (section 5, "The link"). A pause holds
any active state, not only the three drawn: it goes back to the state it held.

Each rule is in one place: `lead/machine.py` (`Lead`). It moves
nothing. It answers each event (`start`, `walked`, `turned`, `seen`,
`follows`, `tick`, `choose`, `stop`, `pause`, `resume`) with the commands to carry out:
`Walk`, `Turn`, `Look`, `Hold`, `Halt`, `Finish`. The twin
(`twin/lead.py`) and the real robot (`lead/real.py`) each carry them out
in their own way.

## 3. The numbers

| Number | Value | Option | Where it comes from |
|---|---|---|---|
| Longest leg | 3.0 m | `--lead-leg-m` (0.5 to 5) | The brief. **ASSUMED** good for a person. The legs are even: 12.9 m is 5 legs of 2.6 m. |
| Speed | 0.3 m/s at most | `--lead-mps` (0.05 to 0.3) | The brief, and the real walk's own top speed. A lead can only be slower than a walk. **ASSUMED** that a person who can walk keeps up. |
| Person "near" | 4.0 m | `--lead-near-m` | The brief. **ASSUMED**. |
| Wait for the person | 20 s | `--lead-wait-s` | The brief. **ASSUMED**. |
| Look before "Waiting for the person" | 3 s | (none) | **ASSUMED**: the first part of the 20 s. |
| Stop before the exit | 1.5 m, by path | (none) | The brief. The robot does not go through a door. |
| Turn speed | 0.3 rad/s | (none) | The real walk's own turn speed. |
| Plan too old / robot moved | 60 s / 0.3 m | (none) | The same as a walk's plan. |
| The turn ends | within 0.10 rad of the heading | (none) | **ASSUMED**. |
| The turn fails | the body moves 0.30 m, or the heading does not change for 6 s | (none) | **ASSUMED**. |
| Real robot: looks | 4 pictures a second; a picture older than 1 s is not used | (none) | **ASSUMED**, as the real search. |
| Real robot: a point of the path is reached | within 0.3 m | (none) | **ASSUMED**. A shorter leg (half, then a quarter) when the walk's margin refuses one. |
| Simulated person | 0.25 m/s, 1.5 m behind, seen in 90 % of the pictures, up to 6 m, in a 90° view | (none) | **ASSUMED**: made up for the simulation. |
| Simulated "Stops a while" | 60 s once, after the first leg | (none) | **ASSUMED**: longer than one wait, so "not following" comes. |
| Simulated "Stays behind" | follows again when Cerber comes 0.5 m back toward them | (none) | **ASSUMED**. |

**Measured on the bench** (the stand-in robot `scripts/fake-robot.py` on
127.0.0.1, `--lead-leg-m 1`, the detector on a recorded picture; not the
robot): 3 legs, 2.8 m in 46 s, top speed 0.299 m/s forward, 0 sideways,
0.30 rad/s turning; the person in the picture placed 1.7 m away (the
stand-in's depth reading is 3 m: a stand-in number, not a measured one).
With nobody in the picture (`lead-alone`): one leg, the turn, 3 s of
looking, 4 s of waiting (`--lead-wait-s 4` on the bench), "not
following", then End; 18 s. `POST /api/lead/stop` during the first turn
(`lead-stop`): ended at once. In all three the stand-in moved 0.0 m after
the end.

## 4. The exits

The ways out come from `<map stem>.places.json` beside the map, the file of
`medbot.places` ([places.md](places.md)). Add an exit in the panel's
Places layer, or in the file:

```json
{"schema": "medbot.places/1", "places": [
  {"id": "e1", "kind": "exit", "name": "Main entrance", "x": 0.81, "y": 12.15, "note": "", "source": "plan"}
]}
```

- Only the kinds **exit** and **entry** are ways out. An elevator is never
  one, and nor is any other kind.
- `source: "plan"` (from the building plan) gives the warning on the plan
  card.
- The nearest exit is the nearest **by path** (the planner's path, plus the
  last step to the exit point), not in a straight line. An exit no path
  reaches is listed under the others with why. With no exit at all:
  "Add an exit on the map first". With no reachable one: "No exit can be
  reached from here", with each exit's reason. Within 1.5 m of an exit:
  "already near".

The lead reads them through one function, `ways_out(map_file)` in
`lead/exits.py`: `Places.load(map).of_kind("exit", "entry")`, read again
only when the file changes. A file `medbot.places` refuses gives no exit,
and the card says why. (The first version of this work had its own small
reader of the same file; `medbot.places` replaced it when it reached main.)

## 5. Every stop

Each ends the lead (state **ended**, with the reason in the log and on the
card). Each has a test (`tests/test_twin_lead.py`, `tests/test_lead_real.py`).

| Stop | Simulated Cerber | Real robot |
|---|---|---|
| Stop in the panel, Space | yes | yes, also during a wait or a turn |
| `POST /api/lead/stop`, `POST /api/walk/stop` | | yes |
| The drive page's STOP, any teleop key | | yes (`Driver.stops`, `Driver.moving`) |
| The dead-man (300 ms) | | yes, through the walk under way |
| The page that started it closes, or says nothing for 3 s | the panel: nobody watched it for 3 s | yes |
| A leg or a turn that ends without arriving (blocked, stale pose, no depth reading, the phone and the odometry apart) | the way is blocked | yes: every rule of a real walk holds |
| A click on the floor, a teleport, a search, a new map | yes | |
| End (the operator) | yes | yes |

**The link.** When the link is lost, the robot stops as it always does: the
watchdog on the robot and the laptop's dead-man stop it (docs/autonomy.md).

- **Real robot:** the walk under way ends (the page's pings or the pose
  stop), and the lead with it. The real lead does not pause.
- **Twin, walk back off:** the simulated link loss ends the lead with "the
  simulated link was lost: the robot stopped, as the watchdog stops it".
- **Twin, walk back on** (the Link loss card, `twin/recovery.py`): the lead
  **pauses**, as the simulated search does. The real watchdog
  (`onboard/medbot_watchdog.py` on the twin's clock) has the robot: it waits,
  walks back in legs, and waits for the person's answer. No look counts and
  no timer runs during the pause. When the watchdog drives again and the
  link is up, the lead goes on:
  - The watchdog did not walk: the lead goes back to the state it held. A
    leg walks to its end again; a turn turns again; a look goes on with
    the time it had left.
  - The watchdog walked Cerber back: the robot is off its leg, and the
    person may be anywhere. The lead asks the operator (**Cerber was walked
    back**: Go back, Go on, End), from where Cerber stands on the path.

  End works during a pause. A plan and a confirm are refused while the
  watchdog has the robot or the link is down (`recovery`, `link`).

What the lead shares with the simulated search (`twin/search.py`,
`TwinSearch`): the twin's walk (`Twin.goto` with `own=True`), the turn on
the spot (`Twin.spin`, `spun`), `Twin.stop` as the one place that decides
pause or end, the watchdog's refusals (`HELD`, `Recovery.refuses`), and the
same pause rule (`_go_on`: wait while the watchdog holds the robot, note a
walk back). What stays the lead's own: the state machine
(`lead/machine.py`, which the real robot runs too), the simulated person
who follows, the look back for that person, and what a walk back means: the
search goes to report, the lead asks the operator.

The lead's own stop is the only one that does not end it: on the way back,
when the camera sees the person, the lead stops that leg and walks on to
the exit. It counts that stop as its own (`RealLead._own_stop`).

## 6. The routes

All are behind the Host and Origin guard.

| Route | What it does |
|---|---|
| `POST /api/twin/lead` `{"do": ...}` | The simulated Cerber: `plan`, `go` (with `id` and `person`), `cancel`, `clear`, `follows`, `back`, `on`, `end`. A refusal is `{"t": "rejected", "what": "lead", "reason", "detail"}`. The state is `lead` in the twin's state. |
| `GET /api/lead` | The real robot's lead: its report, or `{"state": "idle", "exits", "why_off", "allowed"}`. Also `lead` in `GET /api/walk`. |
| `POST /api/lead/plan` | The nearest exit from where the robot stands (the confirm). Nothing moves. 409 with the reason when refused. |
| `{"t": "lead", "id"}` on `/ws/walk` | Starts the confirmed plan. That page owns every leg and turn: it must stay and ping. |
| `POST /api/lead/do` `{"do": ...}` | `follows`, `back`, `on`, `end`, `cancel`, `clear`. 409 when it is not a choice now. |
| `POST /api/lead/stop` | Ends the lead. With none under way it still sends a stop. |

With `--fleet` (the medic sign-in): `POST /api/lead/plan` and
`/api/lead/do` need the robot's verification, as a walk does;
`POST /api/lead/stop` needs none, as every stop (`fleet.STOPS`). A stop
on `/ws/walk` reaches the lead before any check. The page's verification
goes into each leg and each turn, which check it on every tick; no new leg
or turn starts once it has ended ("Robot verification expired").

## 7. The log

Each line has the pose (`x`, `y`, `heading`) and `source` (`sim` or
`real`). The kinds: `lead.planned`, `lead.refused`, `lead.started`,
`lead.leg` (`back` for a leg back), `lead.person_seen` (`by`: camera
or operator, `distance_m`), `lead.waiting`, `lead.person_not_seen`,
`lead.going_back`, `lead.paused` (`why`, `was`; the twin only),
`lead.resumed` (`how`; after a pause also `walked_back`), `lead.arrived`,
`lead.ended` (`reason`). A real turn also logs `walk.turn`, and each real
leg logs a walk's own lines.

## 8. What the robot says

One table, `SAYS` in `lead/machine.py`. The card shows it. **No sound
yet**: nothing speaks it.

| State | Words |
|---|---|
| walking | Follow me. I walk slowly. |
| turning | I stop and look back for you. |
| looking | I wait for you. |
| waiting | I wait for you. Come to me. |
| not following | I wait for you here. |
| going back | I come back to you. |
| at the exit | This is the exit. |

## 9. What was seen, and where

| What | Twin in the browser | Bench with the stand-in | On the robot |
|---|---|---|---|
| Plan, path drawn, Confirm / Cancel | seen | seen (real card) | **never** |
| Building-plan warning (campus map) | seen | | **never** |
| Legs, turns, looks, at the exit | seen | seen, in the browser and in `bench_walk --case lead` | **never** |
| Waiting, person not following, End | seen | seen (`lead-alone`) | **never** |
| Go back to the person (walking back, looking) | seen | tests only (`tests/test_lead_real.py`) | **never** |
| The person seen on the way back, then on to the exit | tests only | tests only | **never** |
| Go on anyway | tests only | tests only | **never** |
| STOP during a turn | tests only | seen (`lead-stop`) | **never** |
| STOP during a wait and a leg, teleop, a page silent for 3 s | tests only | tests only | **never** |
| A page that closes | tests only | not tested on its own: the socket's close calls the same stop | **never** |
| Mobile size (390 × 844) | seen | | |
| Pause on a lost link and go on (walk back on), walked back then the operator chooses | seen (pause, walked back, Go on to the exit); a short loss that goes on: tests only | not in the real lead | **never** |

The campus map: the twin starts in a small closed pocket of
`campus-floor-v1`, where no exit can be reached. Put Cerber at
(0.2, 0.5) first. From there the nearest way out is the main entrance
(Garden), 14.3 m by path, 5 legs; it was reached in 95 simulated seconds
(a script run, not the browser). The pocket is a map matter, not the
lead's.

To run it:

```sh
uv run medbot --direct-insecure --host 127.0.0.1 --port 8011 --no-video --map <map>.yaml   # the twin: /panel
uv run python -m medbot.nav.bench_walk --case lead lead-alone lead-stop    # the real lead, stand-in robot
uv run python -m medbot.nav.bench_walk --serve 8012 --lead                 # the same, left open for the browser
```

The bench needs the detector model: `scripts/get-person-model.sh`.

## 10. Not done, not checked

- **No real lead was run.** No number above is from the robot.
- The real lead places a person with the phone's depth reading when the
  box is near the middle of the picture (`search/locate.py`). That is the
  person's distance only when the phone and the camera look the same way.
  Not checked on the robot.
- The robot's words have no sound.
- The real lead does not know which person it saw: any person within 4 m
  counts.
- The real lead does not pause on a link loss: it ends. Only the twin
  pauses, with the walk back switched on.
