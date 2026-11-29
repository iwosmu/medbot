<div align="center">

# Florian

**A rescue robot dog. A medic signs in from anywhere, drives it, finds the injured person and talks to them.**

Built on Cerber, a DeepRobotics Lite3, in 48 hours at Big Berlin Hack, 28 and 29 November 2026. The repository and the command are called `medbot`.

[florianbot.com](https://florianbot.com)

![Cerber beside a person in the corridor, asking the interview questions](site/media/points/03-interview-large.jpg)

</div>

## What it does

A medic opens Florian in a browser and sees Cerber's camera and a 3D scan of the building. They drive the robot or send it to a point on the map. Cerber searches the floor, finds a person, asks a firefighter's questions and leads people who can walk to the nearest exit. When the wifi drops, the robot stops, walks back into coverage, and the phone on its back finishes the interview offline.

## Drive it from a browser

![The drive page with Cerber's live camera and the floor map](docs/readme/drive.jpg)

Cerber's camera streams over WebRTC with no re-encoding. Hold W, A, S or D to walk and let go to stop. A 300 ms dead-man on the laptop and a watchdog on the robot stop Cerber when the laptop goes silent. The watchdog stopped it within 0.5 s on each of 9 real link breaks.

## See the building in 3D

![Cerber walks through a LiDAR scan of our building in the operator panel](docs/panel/img/panel-walk.jpg)

An iPhone on Cerber's back scans the building with LiDAR. One press turns the scan into a floor map. The phone sends its pose 30 times a second, so the robot sits on the map where it stands in the room. Click a tag, then the map, to mark a fire, an injured person, a hazard or a blocked path.

![The operator panel on a whole floor, with rooms, exits and the ways out](docs/readme/panel.jpg)

Rooms, exits, stairs and lifts come from the building plan and sit on top of the scan. Green arrows on the floor flow to the nearest exit.

## Find people

![Cerber's camera with a person detected at 90 % confidence](site/media/points/04-incident-large.jpg)

"Explore the building" sends Cerber along open passages until its camera has seen all the floor it can reach. A detector we fine-tuned on rescue pictures checks every frame. Cerber reports the find, walks up to the person and stays near.

![Cerber explores the building and marks the floor its camera has seen](docs/readme/explore.jpg)

## Talk with the person

The medic holds Talk to speak through the phone on Cerber. When the medic is silent for 8 s, Cerber carries on with the interview. Gradium hears and speaks, Gemini words the next question, and the answer comes 3.5 to 4 s after the person's last word. With no connection the phone runs the same questions with Apple's on-device speech and sends the answers when the link is back.

## Lead people out

![Lead to safety in the ops look, with the path to the nearest exit](docs/panel/img/panel-ops.jpg)

Cerber picks the nearest exit by walking distance and goes there in legs of 3 m at 0.3 m/s. After each leg it turns round to check that the person still follows. The fire drill spreads smoke and heat from a point you click and plans the way out around the thick smoke.

## Medic workspace

![The medic workspace with three robots and the station map](docs/readme/fleet.jpg)

Medics sign in with a password and an SMS code. Each robot needs its own fresh code. Stop always works, with or without a sign-in.

## Partners

| Partner | What it does in Florian |
|---|---|
| Vonage | Two-step sign-in with Verify SMS codes, and a separate code for every robot |
| Gradium | Streaming speech to text and text to speech for the interview |
| Gemini (Google DeepMind) | The interview's next question, the person's assessment from camera frames, mission notes, the handoff brief and the mission review |
| Tavily | Venue research from the station's GPS fix, each fact with its source |
| ClickHouse | Every mission event in one table, with a timeline and a comparison of trials |
| Aikido | A scan on every push and pull request |

No model can move the robot. Model output goes to the medic as text, and every movement comes from a person or the planner.

## Run it

Everything here stays on 127.0.0.1 and needs no robot.

```sh
uv sync
uv run medbot --direct-insecure --host 127.0.0.1 --no-video --port 8130 --map examples/demo-floor/demo-floor.yaml
```

Open <http://127.0.0.1:8130/panel>. Click the floor to walk Cerber, drop tags, start a search or the fire drill. Add `?theme=ops` for the control-room look.

For the medic workspace with three robots, double-click `Open MedBot Preview.command` on a Mac.

With the real Cerber, follow the [operator guide](docs/OPERATIONS.md#run-with-cerber) and its rules for the robot.

## In numbers

- 708 commits and 107 merged pull requests in two days
- About 1,800 automated tests
- A 21.7 million point scan made into a 25 × 23 m floor map
- A 147 m walk with the phone that ended 0.36 m from its start

## Team

Iwo Smura, greg (Bukareszt), Paweł Litwin (Pewciu6), Tymon Drop (Kimoworwa) and Iwo Wojtakajtis.

## More

[Website](https://florianbot.com) · [Closing slides](docs/slides/closing.html) · [Operator guide](docs/OPERATIONS.md) · [Architecture](docs/ARCHITECTURE.md) · [Panel](docs/panel.md) · [Voice](docs/voice.md) · [Link loss](docs/link-loss.md) · [Search](docs/search.md) · [Security](docs/security.md) · [Phone app](phone/README.md)

MIT, see [LICENSE](LICENSE). The fine-tuned YOLO26 weights come from Ultralytics YOLO26, which is AGPL-3.0.
