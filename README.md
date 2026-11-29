<div align="center">

# MedBot

**A rescue robot dog that a remote medic can sign into, drive, and use to find and talk to an injured person.**

Built on Cerber, a DeepRobotics Lite3, in 48 hours on 28 and 29 November 2026.

![Cerber walks through a LiDAR scan of our building in the operator panel](docs/panel/img/panel-walk.jpg)

</div>

## What it does

A volunteer at the station or a medic anywhere opens MedBot in a browser. They see Cerber's camera and a 3D scan of the building, and they send the robot through it. Cerber searches the building for people, talks with the person it finds, and walks people who can walk to the nearest exit. If the wifi drops, the robot stops by itself and the phone on its back carries on the interview offline.

## Proven on the real robot

- **Driven from a browser.** Cerber stood up, walked and stopped from the MedBot page, with its camera live beside the keys.
- **It stops by itself.** The watchdog on the robot stopped Cerber within 0.5 s on each of 9 real link breaks.
- **It walks back.** After a cut link Cerber walked back along its own track and waited for the operator's answer. That run is why the walk back is now slower and in legs.
- **The iPhone is its eyes.** Taped on the walking robot, the phone sent its pose 30 times a second, its camera, and a LiDAR scan that became the floor map with one press.
- **It knows where it is.** The leg odometry from the robot's Jetson is live on the map and in the 3D panel.
- **From anywhere in the building.** Camera, odometry and driving over the guest wifi and Tailscale, 35 to 110 ms away.

The missions below (search, lead to safety, the fire drill) run today in the panel on real scans, with a simulated Cerber; the real robot's versions are wired in and switched on by an option. What ran where, part by part: the [operator guide](docs/OPERATIONS.md#what-works-and-where-it-was-seen).

## Drive Cerber from a browser

![The drive page with Cerber's live camera and the floor map](docs/readme/drive.jpg)

The robot's camera streams to the page over WebRTC with no re-encoding. Hold W, A, S or D to walk and let go to stop. A 300 ms dead-man on the laptop and a watchdog on the robot's own computer stop Cerber when the laptop goes silent.

## The operator panel

<table>
<tr>
<td><img src="docs/panel/img/panel-real-map.jpg" alt="The panel on our first real scan, in 3D"></td>
<td><img src="docs/panel/img/panel-tags.jpg" alt="A tag for an injured person, with its status and outcome"></td>
</tr>
</table>

The panel draws the iPhone LiDAR scan as a coloured point cloud. Click a tag, then the map, to mark a fire, an injured person, a hazard or a blocked path. Every change goes into the mission log.

## Whole buildings, every floor

<table>
<tr>
<td><img src="docs/readme/panel-building.jpg" alt="The demo building in the light look"></td>
<td><img src="docs/readme/ops-search.jpg" alt="The same building in the ops look after a search"></td>
</tr>
</table>

Rooms, exits, stairs and lifts come from the building plan and sit on top of the scan. A floor switch and a Stack view show each level. Add `?theme=ops` to the address for the black and white control-room look.

## Search a building for people

![Cerber explores the floor and marks what its camera has seen](docs/readme/explore.jpg)

"Explore the building" sends Cerber along open passages until its camera has seen all the floor it can reach. A person detector checks the camera frames. Cerber reports a find from the nearest spot with good signal, then walks up to the person and stays near.

## Lead people to safety

![Lead to safety in the ops look, with the path to the nearest exit](docs/panel/img/panel-ops.jpg)

Cerber picks the nearest exit by walking distance and goes there in legs of at most 3 m at 0.3 m/s. After each leg it turns round to check that the person still follows.

## Fire drill

![A simulated fire held by a sprinkler head](docs/readme/drill.jpg)

Click where a fire starts. Smoke and heat spread, detectors trip, sprinkler heads open and the alarm sounds. The route out avoids thick smoke.

## Talk with the person

```mermaid
flowchart LR
  P([Person]) <-- voice --> PH[iPhone on Cerber]
  PH <-- RTSP, Opus --> MB[MedBot]
  MB <-- WebRTC --> MD([Medic's browser])
  MB -- the person's words --> STT[Gradium<br/>speech to text]
  STT --> GM[Gemini<br/>next question]
  GM --> TTS[Gradium<br/>text to speech]
  TTS -- Cerber's voice --> MB
```

The medic holds Talk to speak through the phone on Cerber. If the medic is silent for 8 s, Cerber carries on with a firefighter's questions and the medic reads each line as it is said. Holding Talk hands the conversation back to the medic. With no connection, the phone runs the same interview with Apple's on-device speech. It keeps the answers and pictures and sends them as a tag on the map when the link comes back.

The whole pipeline ran against the live Gradium and Gemini: from the person's last word to Cerber's voice in 3.5 to 4 s ([docs/voice.md](docs/voice.md)). Use it for staged role-play only: Gradium's and Google's terms restrict emergency services and medical advice.

## Medic fleet console

![The fleet console with three robots and the planning scene](docs/readme/fleet.jpg)

<table>
<tr>
<td width="32%"><img src="docs/readme/login-code.jpg" alt="Sign-in, second step: the SMS code"></td>
<td><img src="docs/readme/robot-code.jpg" alt="A separate code for each robot"></td>
</tr>
</table>

Medics sign in with a password and an SMS code. Each robot needs its own fresh code, so a code for Cerber 01 does not open Cerber 02. Stop always works, with or without a sign-in.

Start it with `--fleet`, or try it in one double-click with three simulated robots ([docs/FLEET_SETUP.md](docs/FLEET_SETUP.md)).

## Side challenges

| Partner | What we built | Code | Key |
|---|---|---|---|
| **Vonage** | Two-step sign-in with Verify v2 SMS codes, and a separate code for every robot connection | [`fleet_auth.py`](src/medbot/fleet_auth.py) | `VONAGE_API_KEY`, `VONAGE_API_SECRET` |
| **Gradium** | Streaming speech to text and text to speech for the patient interview, Opus from end to end with no transcoding | [`voice/`](src/medbot/voice/) | `GRADIUM_API_KEY` |
| **Gemini** | The interview's next question, person assessment from camera frames, mission notes, the medic handoff brief and the after-action review | [`dialogue.py`](src/medbot/voice/dialogue.py), [`fleet_partners.py`](src/medbot/fleet_partners.py), [`assess/`](assess/) | `GEMINI_API_KEY` |
| **Tavily** | Venue research from the station's GPS fix: visitor access, event schedules and public notices, each with its source | [`fleet_partners.py`](src/medbot/fleet_partners.py), [`medbot-research`](plugins/medbot-research/) | `TAVILY_API_KEY` |
| **ClickHouse** | Every mission event in one append-only table, buffered on the laptop and exported in batches, with a timeline and a comparison of trials | [`fleet_events.py`](src/medbot/fleet_events.py), [`provision_clickhouse.py`](scripts/provision_clickhouse.py) | `CLICKHOUSE_URL`, `CLICKHOUSE_USER`, `CLICKHOUSE_PASSWORD` |
| **Aikido** | A scan on every push and pull request, next to our own CI with pip-audit, osv-scanner, semgrep, bandit and gitleaks | [`workflows/`](.github/workflows/), [`security.md`](docs/security.md) | `AIKIDO_CLIENT_API_KEY`, an Actions secret |

Gradium, Gemini, Tavily and ClickHouse ran against the live services ([docs/voice.md](docs/voice.md), PR #72); the preview shows Vonage's codes in the terminal. Only `--fleet` needs keys to start: with none, MedBot still drives the robot, and a part with no key says so on the page.

<table>
<tr>
<td width="50%" valign="top">
<img src="docs/readme/venue.jpg" alt="Tavily venue research">
<br><br>
<img src="docs/readme/activity.jpg" alt="The mission timeline from ClickHouse events">
</td>
<td valign="top"><img src="docs/readme/handoff.jpg" alt="The Gemini handoff brief and mission notebook"></td>
</tr>
</table>

## Models

| Model | From | Used for | Runs on |
|---|---|---|---|
| `gemini-4-neon`, falls back to `gemini-4-hydrogen` | Google | Person assessment, mission notes, handoff brief, after-action review | Cloud |
| `gemini-3.5-flash-lite` | Google | Cerber's next line in the interview | Cloud |
| Gradium `default` speech to text and text to speech | Gradium | The interview's voice | Cloud |
| YOLOX-s, ONNX | Megvii, Apache-2.0 | Person detector during the search | Laptop |
| `PekingU/rtdetr_v2_r50vd`, pinned commit | Hugging Face, Apache-2.0 | Finding people in video before an assessment | Laptop |
| Qwen3.5 9B, MLX 4-bit and 8-bit | Alibaba | Assessment with no network | Laptop |
| YOLO26x and YOLO26m, fine-tuned by us | Ultralytics base | Person detection on rescue pictures: thermal-site, fallen-person and COCO sets ([weights](https://github.com/iwosmu/medbot/releases/tag/spotter-yolo26x-2026-11-29)) | Laptop |
| Apple Speech | Apple | The offline interview | iPhone |

No model can move the robot. Model output goes to the medic as text, and every movement comes from a person or from the planner.

## How it fits together

```mermaid
flowchart TB
  subgraph Browsers
    direction LR
    OP([Operator<br/>panel, drive page])
    MD([Medic<br/>fleet console])
    AG([AI agents<br/>over MCP])
  end
  subgraph Laptop
    direction LR
    MTX[MediaMTX]
    MB[MedBot server]
  end
  CL[Vonage, Gradium, Gemini,<br/>Tavily, ClickHouse]
  subgraph Cerber
    direction LR
    CAM[Camera]
    PH[iPhone<br/>LiDAR, pose, voice]
    J[Jetson<br/>leg odometry]
    WD[Watchdog] --> CTRL[Motion controller]
  end
  Browsers <-- HTTP, WebSocket --> MB
  MTX -- WebRTC video --> Browsers
  MB <--> CL
  CAM -- RTSP --> MTX
  PH -- pose 30 a second, scans --> MB
  J -- odometry --> MB
  MB -- UDP commands --> WD
```

## Run it

Everything here stays on 127.0.0.1 and needs no robot.

```sh
uv sync
./scripts/get-mediamtx.sh     # once: MediaMTX, for the camera and the voice
```

**The operator panel on a made-up building:**

```sh
uv run medbot --direct-insecure --host 127.0.0.1 --no-video --port 8130 --map examples/demo-floor/demo-floor.yaml
```

Open <http://127.0.0.1:8130/panel>. Click the floor to walk the simulated Cerber, drop tags, start a search, a lead to safety or the fire drill, and switch the floor.

**The drive page with a stand-in robot** (the test picture needs `ffmpeg`):

```sh
uv run medbot --direct-insecure --host 127.0.0.1 --camera rtsp://127.0.0.1:8554/fake   # terminal 1
uv run scripts/fake-robot.py                                         # terminal 2
```

Open <http://127.0.0.1:8000> and hold W. `fake-robot.py` prints every command it gets.

**A lost link.** The link ends 2 m ahead. Hold W: the real watchdog stops the stand-in robot and walks it back, and the page asks what to do. <http://127.0.0.1:8001> shows the floor.

```sh
uv run scripts/fake-robot.py --floor                                                          # terminal 1
uv run medbot --relay-insecure --host 127.0.0.1 --relay 127.0.0.1:43990 --camera rtsp://127.0.0.1:8554/fake   # terminal 2
```

**On Cerber**, through the watchdog with the relay key (onboard/README.md, "Who may send"). medbot refuses `--relay` without a key, and `--phone-pose` beyond loopback without `--phone-pose-from`:

```sh
MEDBOT_RELAY_KEY_FILE=~/.config/medbot/relay.key MEDBOT_CAMERA_PASS_FILE=~/.config/medbot/camera.pass uv run medbot --port 8010 --host <robot address> \
  --relay <robot address>:43990 --robot-net 100.64.0.0/10 --camera rtsp://<robot address>:8554/medbot \
  --phone-pose 47850 --phone-pose-from 100.64.0.0/10,169.254.0.0/16,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16 --phone-scan 47851 --phone-find 47852 --announce
```

`--direct-insecure` (no watchdog, no key), `--relay-insecure` (a watchdog with `--insecure-no-key`) and `--camera-insecure` (a camera with no password) are for a bench on this laptop.

**The medic console** with three simulated robots: on a Mac, double-click `Open MedBot Preview.command`. The password and the SMS codes appear in the terminal.

Run the tests:

```sh
uv run --locked pytest
node --test tests/*.test.cjs tests/*.test.mjs
```

## With the real robot

Cerber is a robot that walks. The steps are in the [operator guide](docs/OPERATIONS.md#run-with-cerber). Its rules:

- A person stands at the robot with the vendor's pad or app, in an open space. The first time, the robot is on a stand with its legs free.
- **Do not drive the real robot with the panel (`/panel`) open.**
- **No `--fleet` with the real robot.**
- **No `--walk-back` on the floor** until the new watchdog is on the robot and one run is seen with a person at the pad.
- No driving beyond the robot's own wifi unless the watchdog runs on the robot.

**Once before a demo, on the operator's laptop.** medbot finds people with a person detector. The detector runs on the laptop, inside medbot, not on the robot.

```sh
uv sync                                                # onnxruntime for the trained detector
scripts/get-person-model.sh yolox_s yolo26x_spotter    # yolo26x_spotter needs gh signed in
uv run python -m medbot.detect.evaluate                # the first load (13 s on a Mac) happens now, not in the demo
```

The third command loads the detector once. CoreML keeps its own form of the model in `.tools/models/coreml-cache/`, so later loads take 0.6 s.

Check which detector medbot picked:

- The last line of `medbot.detect.evaluate` shows `"model": "yolo26x_spotter"`.
- medbot with `--allow-walk` prints `medbot: person detector: yolo26x_spotter` when it starts.

`yolox_s` there means the trained file is missing or the laptop has no fast way to run it (CoreML or CUDA): [search.md](docs/search.md#the-trained-detector-yolo26x_spotter-issue-5-2026-11-29).

What is still open on the robot: the [operator guide](docs/OPERATIONS.md#not-known-yet).

## In numbers

- 597 commits and 72 merged pull requests in two days
- About 1,700 automated tests: 1,603 in Python and 85 in JavaScript
- 30 phone poses a second, and a 147 m walk that ended 0.36 m from its start
- A 21.7 million point scan made into a 25 × 23 m floor map
- The watchdog stopped Cerber within 0.5 s on each of 9 real link breaks

## What we brought and what we built

Cerber's command format, the MediaMTX setup and the page's video code come from `robot-bridge`, our earlier tool that walked Cerber on 26 November. Everything else in this repository was written during the hackathon. LiDAR scans, the hall map, the simulation space and the detector weights are GitHub [pre-releases](https://github.com/iwosmu/medbot/releases).

## Keys

The repository holds no keys. Copy `.env.example` to `.env`, which git ignores, and fill in the services you use. CI runs gitleaks on every push.

## License

MIT, see [LICENSE](LICENSE). The YOLOX and RT-DETRv2 weights are Apache-2.0. The YOLO26 weights we fine-tuned (`yolo26x_spotter`) come from Ultralytics YOLO26, which is AGPL-3.0: decide about that before giving medbot to others. Each partner service has its own terms.

## Team

Iwo Smura, greg (Bukareszt), Paweł Litwin (Pewciu6), Tymon Drop (Kimoworwa) and Iwo Wojtakajtis.

## More docs

| Doc | About |
|---|---|
| [Operator guide](docs/OPERATIONS.md) | The rules, what was seen where, every part and its options, what is still open |
| [Plan](docs/PLAN.md) | The scenario and the build order |
| [Architecture](docs/ARCHITECTURE.md) | The hub, its plugins and the MCP tools for agents |
| [Fleet setup](docs/FLEET_SETUP.md) | The medic console and the partner services |
| [Side challenges](docs/SIDE_CHALLENGES.md) | The design for each partner integration |
| [Security](docs/security.md) | Threat model, scans and fixes |
| [Panel](docs/panel.md), [Voice](docs/voice.md), [Link loss](docs/link-loss.md) | The operator panel, the call with the person, the stop and the walk back |
| [Search](docs/search.md), [Lead](docs/lead.md), [Drill](docs/drill.md) | How each mission works |
| [Mapping](docs/mapping.md), [Position](docs/position.md), [Autonomy](docs/autonomy.md) | Scans, maps and walking by itself |
| [Phone app](phone/README.md) | The iPhone app on Cerber's back |
