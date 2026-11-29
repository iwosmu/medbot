# medbot: the master plan

Search and rescue with Cerber, a DeepRobotics Lite3 quadruped. The robot
goes into a space a person cannot safely enter, finds a casualty, assesses
their state, talks to them, and sends all of it to a medical operator.

Whiteboard, 2026-11-28: "Main Quest: Ratujemy życie" (we save lives).

This file is the brief for whoever coordinates the work, human or agent.
Tracking issue: [#10](https://github.com/iwosmu/medbot/issues/10) (pinned).
The GitHub issues hold the details; this file holds the whole picture.
Keep it current: when an issue closes or a decision is made, update it here.

The [partner integration guide](SIDE_CHALLENGES.md) defines station control, medic login and a fresh verification for each remote robot connection, plus the voice, research, mission data and security work. The design is documented; implementation and validation are tracked separately.

## 1. The demo we are building toward

### The scenario (added 2026-11-28)

The building we work in: a room or a corridor here, so we can show it and
record the demo on the spot. There is smoke. The robot is off; its control
hangs on the wall. A person who happens to be there takes the control and
drives the robot (#8). The robot gathers information and sends it to a
database (#12). An operator sits at the other end and sees that
information. At any moment the operator can log in with 2FA (#3) and take
control of the robot. The 2FA is a specific side-quest product (#12).

So there are two kinds of driver: a passer-by with a limited control, and an
operator with 2FA who can take over. And two ways to move: teleop, which is
the main one, and walking without a person (#7, #11) for when it is needed,
first of all when the link is lost.

When the link is lost, the robot must not "die" in the dead spot. It walks
back the way it came until the link returns (#11). Then it asks the person:
look for connection in a direction you choose and come back after X s if
there is none, or stay in teleop.

The side-quest technologies each do a real job in this: Gradium, Gemini,
Aikido, ClickHouse (#12).

### The steps

1. Before the mission, an operator logs in with 2FA (#3).
2. The space is mapped with an iPhone LiDAR scan (#1). The map is on the medbot page.
3. The operator walks the robot in by teleop, or sends it to a point on the map (#7).
   An iPhone fixed to the robot tells medbot where the robot is (section 3a).
4. The robot finds a person in its camera or the phone's camera (#5).
5. The robot talks to the person: a short rescue interview by voice (#6).
   When the link to the laptop is lost, the phone on the robot asks the fixed
   questions itself, with no network, writes the answers down (no sound) and
   sends them when the link is back ("interview without connection", decided
   2026-11-28). The robot stays until that interview ends, then waits for the
   person's answer; it does not walk back after it (changed 2026-11-29).
6. A model assesses the person's state from image/video and the interview (#5).
7. The medical operator sees the map, the person's position, the assessment and the transcript.
8. If the wifi link drops at any moment, the robot stops by itself (#2).
   Then it walks back to where the link worked and asks the person what to do (#11).
9. Everything the robot gathers is in one database, and the operator's screen reads from it (#12).

## 2. Where we are (2026-11-28)

| Part | State | Evidence |
|---|---|---|
| Camera in the browser | **works on Cerber** | 1280×720 H.264 through MediaMTX/WebRTC, seen live 2026-11-28 |
| Teleop: hold-to-walk, stop, stand/sit | **works on Cerber** (stand up, walk, stop, 2026-11-28) | command bytes equal robot-bridge's, which walked Cerber 2026-11-26; driven from the medbot page on 2026-11-28, also through the watchdog (issue #10) |
| Laptop-side stops (key release, focus loss, tab close, 300 ms dead-man, Ctrl-C) | built, tested | `tests/`, browser runs against `scripts/fake-robot.py` |
| Refuse to send off the robot's network | built, tested | `tests/test_lite3.py` |
| Watchdog on the robot's computer (#2) | **runs on Cerber with the relay key** (2026-11-29): the user systemd unit `medbot-watchdog.service` on the motion computer, the watchdog from `main` (f452dab), `--controller 127.0.0.1:43893 --key-file relay.key --allow-from 192.168.5.100`, log "HMAC: on"; the laptop's medbot with `MEDBOT_RELAY_KEY_FILE`. Start at boot not checked (a user unit needs linger). Firewall on the motion computer: UDP 43893, TCP 8554, UDP 43990 only from `lo` and the Jetson, at boot (`medbot-cerber-fw.service`, 2026-11-29); the Jetson forwards 8554 and 43990 only from the laptop, and no 43893 | **Seen on the real robot** (2026-11-28, on the floor, a person at the pad, the watchdog on the motion computer): after a staged cut (medbot's UDP dropped on the Jetson) the robot stood still about 0.4 s later, 5 cm past the cut; in a range walk over the guest wifi it stopped the robot within 0.5 s on each of 9 real link breaks (PR #23, `onboard/remote/README.md`). **Tests or simulation only:** `onboard/`, the `kill -9` test in `tests/test_watchdog.py`. Not done: the start at boot, the choice motion computer or Jetson, the silence test with no watchdog |
| LiDAR map (#1) | **built; first real scan mapped and on the page** | `scripts/scan-to-map.py` on the 21.7 M point scan: 25 × 23 m, 211 m² of floor; seen on the page in Chrome and WebKit against the stand-in robot, 2026-11-28. Left/right not yet checked against the real space. The scan is a release asset (`scan-2026-11-28`). **A whole-floor scan with our app** (2026-11-28, phone carried by hand, no robot): 448 s, it hit the old limit of 6 M points; map 43.95 × 54.85 m, 569 m² of floor seen, with holes (about 8 m of the corridor ring, rooms not entered). The app now keeps 4 cm cubes, 8 M points, about 4,000 m² a scan, and shows where to scan more (the scan guide, PR #40); the guide has not been used on a floor yet |
| Speed slider (#9) | **fixed on the bench**, on `main` | In a real browser the speed that arrives follows the slider. The range is now 0.06 to 0.60 m/s (was 0.06 to 0.30). Not tried on Cerber |
| Walking by itself (#7) | **bench part built** (`src/medbot/nav/`, `src/medbot/localize/`, `docs/autonomy.md`, `docs/localisation.md`) | On the real scan's map the stand-in robot walks a 16.3 m route in 54 s and ends 0.11 m from the goal with clean odometry, and 0.62 m off with a phone-like drift. With a made-up larger drift (3 %, 1.5° per metre) it says "arrived" 3 m off and through a wall: position is the limit, not planning. Printed tags bring a simulated 1.20 m error down to 0.10 m with a calibrated camera. A teleop command, STOP, lost reports, lost phone tracking and an obstacle ahead each end the walk. The planner and the follower ran against the stand-in only. Since then: the phone and the leg odometry were both live on the map with the phone taped on the walking Cerber (2026-11-28, `docs/autonomy.md`). Click a point, then "Walk here" (`--allow-walk`, off by default) is on `main`: seen against the stand-in only, **never walked on Cerber**. The real robot's search (`--allow-search`, `docs/search.md`) is on `main`, off by default; no real mission was run. Every walk now passes a corridor check: the phone's 9 sectors ahead, slow under 1.0 m and stop under 0.5 m along the way, doubled for a person, the ultrasound as a second stop; on the bench a person stepping in 1.5 m ahead stopped the robot 0.60 m short (`docs/autonomy.md`, "Do not hit things"; not on Cerber). **Do not drive the real robot with the panel open** until the places review fixes are merged (#44) |
| iPhone app (`phone/`, #7) | **runs on the real iPhone**, on `main` since 2026-11-28 | Seen 2026-11-28, phone carried by hand: pose at 30 a second and the camera at 15 pictures a second over Tailscale (147 m walk, 4 poses lost, back 0.36 m from the start); a room scan (1.1 M points) exported and made into a map; the place saved and found again after a restart, position within about 0.15 m; medbot's answer read by the app; every pose sent to every laptop address at once (Tailscale and the phone's USB hotspot, 30 a second each, 0 lost). A Tailscale route change cost 5.5 s of poses on one route, which is why two routes are used. Since then: the phone taped on the walking Cerber (2026-11-28); a whole-floor scan carried by hand. **Send failed on the building's wifi** (it does not pass traffic between its clients; the cable gave stale link-local addresses); the scan was copied over the cable by hand. Send now tries the cable, then the wifi, then the tailnet: not run on the phone yet |
| The phone places itself on the map (#7) | **works with the real phone**, on `main` | `scripts/scan-to-map.py` writes `medbot_place` from our app's scan; the page showed "placed by itself from the saved place" with no click, before and after a restart of the app. The walker does not use this position yet (in work) |
| Places: exits, ways in, AED, Stop the bleed kit (#44) | **built on the bench**, on `main` (PR #41) | `docs/places.md`. Add, change and remove in the panel; the nearest AED, Stop the bleed kit and exit by path from a person tag or the robot, path drawn on the floor; signs on the drive page's map. Seen in the laptop browser against the stand-in robot, and in `tests/test_places.py`. Not on Cerber. Open from its review (fixes on `fix/places-review`): the panel's nearest-place searches held medbot's event loop up to 0.4 s with one panel tab and 1.45 s with three (measured on the laptop), so a STOP can wait that long; a places file medbot writes and then refuses at start; a place on a wall snaps through it; nearest plans across floor nobody scanned. **Do not drive the real robot with the panel open until that is merged.** Leading a person to the exit: #45, in work |
| Rooms and the floor from the plan (#10) | **built on the bench**, branch `feat/plan-floor-layer` | `docs/places.md`. The floor known only from the building plan as a pale hatched layer with "Scanned: N m² of about M m²"; rooms from `<map stem>.areas.json` as outlines and names; tags, the robot, places and the mission log say the room. Information only: the walk planner's map does not change. Seen in the laptop browser on a scratch copy, and in `tests/test_areas.py` and `tests/test_plan_floor.py`. Not on Cerber |
| Security pass (#12, Aikido) | **done on the bench** | `docs/security.md`: Aikido's 4 findings and the scanners' fixed; 0 HIGH/MEDIUM in pip-audit, osv-scanner, semgrep, bandit, gitleaks; the watchdog's timeout no longer held by pings; CI workflow added. Since 2026-11-29 (bench only): failed stops stay due and are sent again, in medbot and in the watchdog; the watchdog link has an optional HMAC key and a sender list. Since the final pass (2026-11-29) the defaults are secure: the watchdog and medbot `--relay` refuse to start without the key, direct mode needs `--direct-insecure`, MediaMTX gives no path to a reader without a password, `--phone-pose` beyond loopback needs `--phone-pose-from`, the panel's SVG is built without `innerHTML`. Since 2026-11-29 the firewall on Cerber starts at boot, and medbot reads the robot's camera at `/medbot` with a password (`--camera-pass-file`; the robot-side script not yet run there). Open: vendor credentials; no key on the phone pose UDP |
| Find and assess a person (#5) | **bench module built** (`assess/`) | Seen running on the laptop on open test video: finds people (RT-DETRv2, 64 ms a frame), assesses the person and writes a report with the source images. Two model providers behind one interface: **Gemini** (`gemini-4-neon` for new demo runs: pictures of the person go to Google and the laptop needs internet next to the robot's wifi) and a local model (Qwen3.5 9B, no network). The earlier six-case benchmark measured Gemini 4 Hydrogen and Qwen. Both matched 36 of 36 findings at 14 s per assessment on average. 99 tests. Not tried: the robot's camera, Polish, Vertex AI. Not on the page |
| Walk back after a lost link (#11, #14) | **on `main` (PR #23); seen once on Cerber, and it walks back too far** | **Seen on the real robot** (2026-11-28, about 20:46, a staged cut, a person at the pad, numbers from the leg odometry): the stop within about 0.7 s, the walk back from 3.0 s after the cut for the whole 10 s record, straight (the heading changed 0.2°), then the page asked. It walked back 3.34 m after 2.47 m forward: 0.87 m (35 %) too far, onto floor it had not walked. **Tests or simulation only:** the real watchdog and the real page against a simulated floor, in Chrome; run again end to end with the stand-in robot, the watchdog and medbot as separate processes over UDP: the stop, the walk back at 0.3 m/s at most, the question and both answers, a 2 s hiccup that heals without a walk back; two bugs fixed on the way (late ticks stretched the walk back; a returning link was seen up to 0.6 s late). Not tried on the robot: the link coming back during a walk back, a look for connection, the vendor's pad against a walk back, a real wifi loss with `--walk-back`. The slower walk back in legs is on `main` (PR #37), simulation only: the watchdog on Cerber is still PR #23's, and medbot from `main` works with it. **Do not run `--walk-back` on the floor** until the new watchdog is copied to the robot (a person decides) and one run is seen with a person at the pad. Deploy with the numbered list in `onboard/README.md`: stop-only first, `--walk-back` in a later restart. Since 2026-11-29 the defaults are `--record-s 4 --pause-ms 4000` (at most 2.4 m back; a relay gap under 4.3 s starts no walk back), and a phone hold ends in the question, never in a walk back. First floor test, **not tested**: does the vendor's pad win during a walk back? That fix: at most 0.15 m/s, legs of about 1 m with a 5 s listen for the link, a backward gain of 1.25 and a record of what the robot can have walked; seen end to end on the laptop. `scripts/staged-link-loss.py` stages a loss with the real robot from the laptop. Plan: `docs/plans/2026-11-28-link-loss-walk-back.md` |
| Phone-robot link over a USB cable (#11, #6) | **bench part built** (`feat/phone-robot-link`) | `docs/phone-robot-link.md`: usbmuxd chosen over the USB hotspot; protocol v1 for the app; `onboard/phone_bridge.py` on the Jetson; the watchdog's `--phone-link` (off by default): the robot stays while the phone runs an interview, then waits for the person's answer (no walk back after a hold, since 2026-11-29); something near ahead ends a leg or a look that goes forward. Seen end to end on the laptop with the stand-in robot, the real watchdog, the bridge, a stand-in phone and medbot as separate processes. The app's side is built (TCP server on port 47810, loopback only; "ahead" from the 9 sectors, not seen is not clear; a warning when Personal Hotspot is on with the robot connected) and tested against the real bridge on the laptop. Not done: any run with the phone, the cable or the Jetson. The app's interview state comes from the interview without connection (below; in the app, not run with a person). 600 s for the longest hold is ASSUMED |
| Lead to safety (#10) | **built for the simulated Cerber; the real robot's wired behind `--allow-lead`, off by default, never run on the robot** (branch `feat/lead-to-safety`) | The nearest exit by path from `<map>.places.json` (exit and entry only), a confirm, legs of at most 3 m at 0.3 m/s, a turn on the spot to look back after each leg, 20 s to wait, then the operator chooses: back to the person, go on, end. It stops 1.5 m before the exit. **Seen in the browser** with the twin, every state, and on the campus map with the building-plan warning. **Seen against the stand-in robot** (`scripts/fake-robot.py` on 127.0.0.1, the detector on a recorded picture): at the exit in 3 legs, nobody there → not following → End, STOP during a turn. Every number is ASSUMED except the bench's. The exits come from `medbot.places`. `docs/lead.md` |
| Voice link (#6, with a connection) | **bench part built**, on `main` | a card on the operator's panel (`/panel`): the operator sees the robot's camera, hears the phone's microphone and holds a key to talk, over two sound paths on medbot's MediaMTX (`phone-mic`, `phone-speaker`). One operator's page has the line at a time; a second one can take it with a press. The panel's safety test now lets the card, and only the card, open sound and picture connections. Seen in a headless Firefox with a test tone against a stand-in phone in a second tab, 2026-11-28. The phone app has its side of the sound since 2026-11-29 and MediaMTX lets it in (`phone/README.md`, "Voice link"); not run on a phone. **The interview as text**: medbot reads the two sound paths itself and sends them to Gradium; both people's words come up in the card as they are said and are saved in the mission folder in the format `assess/` reads. Seen with synthetic voices only, English only (Gradium has no Polish). Staged role-play only (Gradium's terms). A conversation puts an Injured person tag where the robot the panel shows stands (PR #36; with the real robot seen on a stand-in for its odometry only). **Cerber talks by itself** (PR #39, merged without a review of ours): a switch on the card hands the conversation over; whenever the medic is silent for 8 s medbot goes on with the interview in an automatic voice on a third sound path (`phone-robot`), Gemini wording the lines in a rescuer's manner and Gradium speaking them, and the medic's voice stops it at once. Seen with a synthetic person on the stand-in phone, and once with a person, whose findings changed the wording; the new wording was replayed as text only. With Gemini the conversation's words go to Google. **With no connection** (PR #60, in the app with `iwosmu/offline-interview`): the phone interviews the person by itself while the robot stays (the phone-robot link), keeps pictures, its place and the answers as text (no sound), and sends them when the link is back; medbot (`--phone-find`) makes the tag, the interview file and the pictures of it, and the call card shows the interview and has the switch. One list of questions (`voice/questions.json`) for the laptop and the app. Run on a laptop against the real watchdog and bridge; the app builds for the phone. **Not run with a person**, no phone or robot used; with no on-device speech recognition the app starts no interview. An audit of all the work for #6 (2026-11-29) found defects in it: the logic ones are fixed (branch `fix/6-audit-on-main`), the security ones are listed in `docs/security-audit-issue-6/README.md` and not fixed. Open: the phone's loudspeaker heard by its own microphone |
| Login (#3) | **the medic fleet sign-in, opt-in** (`--fleet`, PR #38) | A password and a Vonage SMS code; a second code per robot. Off by default: plain `medbot` has no sign-in. Seen with stand-in SMS inboxes in tests only (docs/FLEET_SETUP.md); no SMS was sent, and there is no Vonage API key yet. **No `--fleet` with the real robot yet:** a review found three stop paths it can refuse or drop (fix in work, `fix/fleet-stops`). Side quests (#12): PR #38 also brings Gemini, Gradium, Tavily and a ClickHouse event spool, tested with stand-ins only. PR #43 adds the mission notebook, venue research (Tavily, Wikimedia), Gemini notes and reviews, and the ClickHouse export, all behind `--fleet`; tests with stand-ins only |
| Rescuer talks (#4), passer-by control (#8) | not started | the issues below |

Robot facts (read from Cerber over SSH, 2026-11-28; the full list is in
issue #10): on its wifi the robot is `192.168.2.1`. That machine is the
motion computer itself: a Rockchip RK3588 board, 4 GB memory, Ubuntu 20.04,
Python 3.8, systemd, no PyTorch, no ROS. The vendor's controller runs on it
and listens on UDP 43893 (format in `src/medbot/lite3.py`), so commands go
straight in. Camera `rtsp://192.168.2.1:8554/test`, served by a MediaMTX on
the robot. A second computer is at `192.168.5.100` on the robot's internal
cable: an NVIDIA Jetson Orin Nano Super (8 GB, CUDA, Docker, Ubuntu 24.04).
The team has its login since 2026-11-28. The robot's own reports go there,
and a service of the robot's owner publishes them as ROS 2 topics (leg
odometry and joints at 79 Hz, IMU at 158 Hz, the front ultrasound). `192.168.1.120` from the vendor's
documents does not exist on this robot. The robot's wifi has no internet:
the laptop needs a second link (a phone hotspot works) or switches networks.

## 3. The work

| # | Work | Must-have | Needs the real robot | Can start now |
|---|---|---|---|---|
| [#1](https://github.com/iwosmu/medbot/issues/1) | iPhone LiDAR map → 2D floor map on the page | yes | no | **done on the bench**, on `main`. Left: check left/right against the real space; a better scan. Owners: `iwosmu`, `Bukareszt` |
| [#2](https://github.com/iwosmu/medbot/issues/2) | Robot stops by itself when the link is lost | yes (safety) | yes, to install and test | the silence test, then install. Owner: `Pewciu6` |
| [#3](https://github.com/iwosmu/medbot/issues/3) | 2FA login before a mission | yes | only to change the robot's own credentials | yes. Owner: `Kimoworwa` |
| [#4](https://github.com/iwosmu/medbot/issues/4) | Talk to rescuers | yes | no | yes (people, not code) |
| [#5](https://github.com/iwosmu/medbot/issues/5) | Find a person, assess their state (phone on the robot + model) | yes | partly | **bench module done** (`assess/`), Gemini included (#12). Left: the phone's camera from our app as its input (#7), the result on the page, the join with #6's transcript. Owner: `iwosmu` |
| [#6](https://github.com/iwosmu/medbot/issues/6) | Rescue interview by voice (Gradium); without connection, the phone asks the fixed questions itself | yes | no | yes. The interview without connection: in the app (PR #60, `iwosmu/offline-interview`), not run with a person. Owner: `iwowojtakajtis` |
| [#7](https://github.com/iwosmu/medbot/issues/7) | Autonomous walking next to teleop, with the iPhone as the robot's eyes | **the main effort now** (2026-11-28) | yes, to test | in work on the bench: section 3a. Owner: `iwosmu` (workers) |
| [#8](https://github.com/iwosmu/medbot/issues/8) | Emergency mode for passers-by (CITO) | it is the scenario now (section 1); check it with #4 | no | the limits of the passer-by's control, yes |
| [#9](https://github.com/iwosmu/medbot/issues/9) | Speed slider barely changes speed | bug | yes, for the last check | **bench part done**, on `main`. Left: the on-robot check. Owner: `iwosmu` |
| [#11](https://github.com/iwosmu/medbot/issues/11) | Robot walks back into coverage when the link is lost, then asks the person | to decide | yes, to test | on the laptop with the fake robot, yes. Owner: `Pewciu6` |
| [#12](https://github.com/iwosmu/medbot/issues/12) | Side quests: Gradium, Gemini, Aikido, ClickHouse; the mission database | yes (side quests) | no | yes. Owner: `Kimoworwa` |
| [#44](https://github.com/iwosmu/medbot/issues/44) | Places: exits, ways in, AED and Stop the bleed kit on the map | safety: the review fixes first | no | **on `main`** (PR #41); the review fixes in work. Owner: `iwosmu` |
| [#45](https://github.com/iwosmu/medbot/issues/45) | Lead a person to safety | to decide | yes, to test | in work on the bench (`feat/lead-to-safety`). Owner: `iwosmu` |
| [#46](https://github.com/iwosmu/medbot/issues/46) | Do not hit people or things: obstacle stop from the phone's LiDAR | yes (safety) | yes, to test | in work (`iwosmu/obstacle-sectors`). Owner: `iwosmu` |
| [#47](https://github.com/iwosmu/medbot/issues/47) | Panel: live paths to the AED and the exit, a fire drill simulation | no | no | just started (`feat/panel-fx`). Owner: `iwosmu` |
| [#48](https://github.com/iwosmu/medbot/issues/48) | Rooms as data from the building plan; the floor "from the plan, not scanned" | no | no | in work (`feat/plan-floor-layer`). Owner: `iwosmu` |

### Order

- **Done on the bench:** #1 (map), #9 (slider).
- **Now, in parallel:** #7 (the iPhone app first, then walking on the bench),
  #5, #2 (silence test and watchdog install, with a person at the robot),
  #3, #6, #11 on the laptop, #12, #4 (book the rescuer conversations).
- **Next, one prepared session at the robot** (on a stand, a person at the
  pad). Where it stands after 2026-11-28: the silence test (#2): not done;
  the watchdog by hand (#2): done, on the floor, seen on the real robot; the
  slider check (#9): not done; the phone fixed to the robot and driven along
  a measured line (#7): done, measured in shoe lengths, seen on the real
  robot; one captured report from the controller (#7): not needed, the
  Jetson publishes the leg odometry.
- **Then:** #7 and #11 on the robot (both need the watchdog running on the
  robot; today it is started by hand, not at boot), #8 (the passer-by's
  control; check with #4).

### Split for parallel workers

Bench work, no robot needed. Workers of this checkout's coordinator, each
in its own directory: the iPhone app (`phone/`), walking (`src/medbot/nav/`,
`onboard/medbot_reports.py`), tag fixes and fusion (`src/medbot/localize/`),
assessment (`assess/`). Teammates, on their own branches: #6 interview app
(`iwowojtakajtis`), #3 login in medbot and #12 (`Kimoworwa`), #2 and #11
(`Pewciu6`). Shared files, one owner at a time: the medbot page
(`src/medbot/static/`, `app.py`) and `onboard/medbot_watchdog.py`. The map
(#1) is merged; #3 and the robot's position on the map (#7) both need the
page next, so agree the order with `Kimoworwa`.

Also bench work: #11 in `onboard/` against the fake robot, #12 the database
and the operator's screen.

Robot work goes through one person at the robot, never a worker alone: #2
install and tests, #9 on-robot check, #7, #11 on-robot tests.

## 3a. Walking by itself: the iPhone is the robot's eyes (decided 2026-11-28)

The robot has no lidar. When this was decided, its second computer (a
Jetson) could not be logged in to, so the plan does not depend on it. Since
2026-11-28 the team has the login and reads it; nothing on it is changed.
Do not reflash it: that wipes the software of the robot's owner on it.

- **Position.** An iPhone 16 Pro Max is fixed to the robot: rigid,
  landscape, looking forward. Our own app (`phone/`) tracks it with ARKit
  and sends its pose to the laptop 30 times a second (UDP, "medbot phone
  pose v1", written out in `phone/README.md`).
- **Next in the app, in this order:** the distance to the nearest thing
  ahead from the phone's LiDAR; the same frame after a restart (a saved
  ARKit world map); the scan for the floor map made in our app, so map and
  position share one frame; the phone's camera on the medbot page (#5);
  voice (#6).
- **Second source.** The controller's own reports (leg odometry, IMU). They
  go to the Jetson, and the Jetson already publishes them as ROS 2 topics
  (`/leg_odom2`, `/imu/data`, `/joint_states`,
  `/us_publisher/ultrasound_distance`; Humble, domain 42). Reading them
  changes nothing on the robot. Open: the way from the Jetson to the laptop,
  and how good the leg odometry is while the robot walks (not measured).
  The older way, a relay on the motion computer
  (`onboard/medbot_reports.py`) with one line changed in the controller's
  `network.toml`, is not needed if the topics are enough.
- **Drift.** Printed tags at known places, seen by the robot's camera,
  correct the position (`src/medbot/localize/`).
- **Last resort.** A guess from the commands sent, for 2 m at most.
- **Compute.** The planner, the follower and the models run on the laptop.
  Commands go from the laptop to the motion computer, as in teleop.
- **The follower's limits.** 0.3 m/s at most, whatever the slider says. It
  stops when the position is stale or jumps, and when the phone sees
  something closer than 0.5 m. Any key, STOP, a closed tab or a lost link
  ends the walk, and it does not start again by itself.
- **Not known.** Whether ARKit holds its position on a walking, shaking
  Lite3. Nobody has measured it. The first robot test is the phone on the
  robot, driven by hand along a measured line.
- **#11 and #7.** #11 walks back by time, on the robot, with no link. #7
  walks to a point by position, from the laptop, with a link. Both move the
  robot with nobody holding a key: one set of limits for both.

## 4. Rules for anyone who touches the robot

- A person stands at the robot with the vendor's pad for every command test.
  The first time anything new moves it, the robot is on a stand, legs free.
- No agent sends a movement or stand/sit command to the real robot on its
  own. It prepares the script; a person runs it.
- Stand/sit is a toggle and nobody can see the posture in software. Look at
  the robot before sending it. Never repeat it automatically.
- Switching the vendor's app to manual mode takes the robot back.
- The walk back in #11 is the first time the robot moves with nobody holding
  a key. It is short (at most 10 s), slow, and any command from the person
  ends it. It is tested on the stand first, like everything else.
- Do not change the vendor's services on the robot. Install nothing on it
  without the user's go-ahead.
- The robot's wifi and SSH still use credentials we did not set (#3). Do not
  write passwords, keys or private addresses into the repo or the issues.

## 5. How we work

- Repo: `github.com/iwosmu/medbot`, private. `main` is the branch to start from.
- One branch per issue, e.g. `feat/1-lidar-map`. Conventional Commit
  messages (`feat:`, `fix:`, `docs:`, …). No AI attribution in commits or PRs.
- `uv sync`, `uv run pytest` before every push. The robot side of #2 also
  runs `python3 -m unittest onboard/test_watchdog.py`.
- Say what was seen on the real robot and what only on the stand-in. They
  are different claims.
- Update the README, the part's page in `docs/` and this file with each change in behaviour.
- The security workflow must pass before a merge. Do not add an ignore or a `# nosec`
  without a reason a reviewer can check (`docs/security.md`).

## 6. Open questions

- What does the robot do when commands just stop? (#2, `scripts/silence-test.py`)
- ~~Which machine is `192.168.2.1`, and how does port 43893 reach the controller?~~ Answered 2026-11-28: it is the motion computer, the controller listens there. New: the controller listens on every interface, so the wifi can go around the watchdog. (#2)
- ~~Which Jetson is the second computer (`192.168.5.100`), and what is its login?~~ Answered 2026-11-28: a Jetson Orin Nano Super, 8 GB; the team has the login. The facts are in issue #10.
- How do the Jetson's topics get to the laptop, and does the leg odometry hold while the robot walks? (#7)
- Does the watchdog go on the Jetson (sudo without a password, reaches the controller) and not on the motion computer? (#2)
- Does ARKit on a phone fixed to the walking robot hold its position? (#7)
- Do two clients on the robot's wifi reach each other (the phone and the laptop)? (#7)
- Is a speaker or a microphone connected to the robot's sound card? (#6)
- Does medbot's hold-to-walk, which switches auto/manual mode on every key press, upset the robot? (#9)
- 2FA or open emergency mode? Both, as of 2026-11-28: a passer-by drives with a limited control, an operator takes over with 2FA (section 1). Still ask the rescuers in #4, with the paired volunteer station and the two remote verification gates of [the partner guide](SIDE_CHALLENGES.md). (#3, #8)
- The operator sits somewhere else. medbot listens on 127.0.0.1 only today. How does the operator reach the robot and the database? (#3, #12)
- What is the control on the wall: a phone, a tablet, a pad? What may a passer-by do with it, and what not? (#8)
- Does a replay backwards really bring the Lite3 back the way it came? (#11)
- Where does ClickHouse run, when the robot's wifi has no internet? (#12)
- ~~How do we put the robot's own position on the map?~~ Decided 2026-11-28: section 3a. In work on the bench, none of it tried on the robot. (#7)
- Whiteboard words we could not read: "Migi" (#5), the GPS incident note (#8).
