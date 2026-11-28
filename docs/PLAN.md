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

1. Before the mission, an operator logs in with 2FA (#3).
2. The space is mapped with an iPhone LiDAR scan (#1). The map is on the medbot page.
3. The operator walks the robot in by teleop, or sends it to a point on the map (#7).
4. The robot finds a person in its camera or the phone's camera (#5).
5. The robot talks to the person: a short rescue interview by voice (#6).
6. A model assesses the person's state from image/video and the interview (#5).
7. The medical operator sees the map, the person's position, the assessment and the transcript.
8. If the wifi link drops at any moment, the robot stops by itself (#2).

## 2. Where we are (2026-11-28)

| Part | State | Evidence |
|---|---|---|
| Camera in the browser | **works on Cerber** | 1280×720 H.264 through MediaMTX/WebRTC, seen live 2026-11-28 |
| Teleop: hold-to-walk, stop, stand/sit | built; walking tried on a **stand-in** robot only | command bytes equal robot-bridge's, which walked Cerber 2026-11-26 |
| Laptop-side stops (key release, focus loss, tab close, 300 ms dead-man, Ctrl-C) | built, tested | `tests/`, browser runs against `scripts/fake-robot.py` |
| Refuse to send off the robot's network | built, tested | `tests/test_lite3.py` |
| Watchdog on the robot's computer (#2) | built, tested on the laptop; **not installed on the robot** | `onboard/`, `kill -9` test in `tests/test_watchdog.py` |
| LiDAR scan (#1) | first scan made with the iPhone; not yet processed | ask the user where the file is |
| Everything else | not started | the issues below |

Robot facts: on its wifi the robot is `192.168.2.1`. Camera
`rtsp://192.168.2.1:8554/test`. Commands are UDP to port 43893 (format in
`src/medbot/lite3.py`). The motion controller is `192.168.1.120` on the
robot's internal network. The robot's wifi has no internet: the laptop
switches networks to push code.

## 3. The work

| # | Work | Must-have | Needs the real robot | Can start now |
|---|---|---|---|---|
| [#1](https://github.com/iwosmu/medbot/issues/1) | iPhone LiDAR map → 2D floor map on the page | yes (**first**) | no | yes: the scan exists |
| [#2](https://github.com/iwosmu/medbot/issues/2) | Robot stops by itself when the link is lost | yes (safety) | yes, to install and test | the silence test, then install |
| [#3](https://github.com/iwosmu/medbot/issues/3) | 2FA login before a mission | yes | only to change the robot's own credentials | yes |
| [#4](https://github.com/iwosmu/medbot/issues/4) | Talk to rescuers | yes | no | yes (people, not code) |
| [#5](https://github.com/iwosmu/medbot/issues/5) | Find a person, assess their state (phone on the robot + model) | yes | partly | yes: model and phone stream on the bench |
| [#6](https://github.com/iwosmu/medbot/issues/6) | Rescue interview by voice (Gradium speech API) | yes | no | yes |
| [#7](https://github.com/iwosmu/medbot/issues/7) | Autonomous walking next to teleop | no | yes | after #1 and #2 |
| [#8](https://github.com/iwosmu/medbot/issues/8) | Emergency mode for passers-by (CITO) | no, decide first | no | decide with #4 |
| [#9](https://github.com/iwosmu/medbot/issues/9) | Speed slider barely changes speed | bug | yes | the fake-robot check, yes |

### Order

- **Now, in parallel:** #1 (map from the scan), #2 (silence test and
  watchdog install, with a person at the robot), #4 (book the rescuer
  conversations), #6 (interview prototype on a laptop).
- **Next:** #5 (needs #6's transcript and #1's map for the person's position),
  #3, #9.
- **Then:** #7 (needs #1 and #2 installed), decide #8 (needs #4).

### Split for parallel workers

Bench work, no robot needed, one worker each: #1 map pipeline (`scripts/`,
page view of the map), #6 interview app, #5 assessment model and phone
stream, #3 login in medbot. Each has its own files; the shared file is the
medbot page (`src/medbot/static/`): one owner at a time for it.

Robot work goes through one person at the robot, never a worker alone: #2
install and tests, #9 on-robot check, #7.

## 4. Rules for anyone who touches the robot

- A person stands at the robot with the vendor's pad for every command test.
  The first time anything new moves it, the robot is on a stand, legs free.
- No agent sends a movement or stand/sit command to the real robot on its
  own. It prepares the script; a person runs it.
- Stand/sit is a toggle and nobody can see the posture in software. Look at
  the robot before sending it. Never repeat it automatically.
- Switching the vendor's app to manual mode takes the robot back.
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
- Update the README and this file with each change in behaviour.

## 6. Open questions

- What does the robot do when commands just stop? (#2, `scripts/silence-test.py`)
- Which machine is `192.168.2.1`, and how does port 43893 reach the controller? (#2)
- Does medbot's hold-to-walk, which switches auto/manual mode on every key press, upset the robot? (#9)
- Validate the paired volunteer station and two remote verification gates with rescuers (#3, #8, #4).
- How do we put the robot's own position on the map? (#1, #7)
- Whiteboard words we could not read: "Migi" (#5), the GPS incident note (#8).
