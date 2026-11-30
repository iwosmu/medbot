<div align="center">

# Florian

**Florian is a rescue robot dog. A medic drives it from a browser, finds the injured person and talks to them.**

[florianbot.com](https://florianbot.com)

![Cerber beside a person in the corridor, asking the interview questions](site/media/points/03-interview-large.jpg)

</div>

Built on Cerber, a DeepRobotics Lite3, at Big Berlin Hack on 28 and 29 November 2026. The repository and the command are called `medbot`.

## Drive and map

![The operator panel with the floor in 3D, Cerber on it, and arrows to the nearest exit](site/media/app/panel-3d-large.jpg)

The medic sees Cerber's camera and a 3D scan of the building in a browser. They hold W, A, S or D to walk, or click a point on the map. An iPhone on Cerber's back makes the scan with LiDAR and sends its pose 30 times a second. Rooms, exits and stairs come from the building plan, and arrows on the floor point to the nearest exit.

When the laptop goes silent, a watchdog on the robot stops Cerber within 0.5 s. It did so on each of 9 real link breaks.

## Find and talk

![Cerber's camera with a person detected at 90 % confidence](site/media/points/04-incident-large.jpg)

"Explore the building" sends Cerber through the floor until its camera has seen all it can reach. A detector we fine-tuned on rescue pictures checks every frame. Cerber reports the person, walks up and stays near.

The medic holds Talk to speak through the phone on Cerber. When the medic is silent for 8 s, Cerber asks a firefighter's questions itself. With no connection the phone asks the same questions on its own and sends the answers when the link is back.

Cerber then leads people who can walk to the nearest exit, 3 m at a time, and turns round after each leg to check that they follow.

## Medic workspace

![The medic workspace with three robots and the station map](site/media/app/workspace-large.jpg)

Medics sign in with a password and an SMS code, and each robot needs its own code. Stop works with or without a sign-in.

## Partners

| Partner | What it does in Florian |
|---|---|
| Vonage | Sign-in with SMS codes, and a code for every robot |
| Gradium | Speech to text and text to speech for the interview |
| Gemini (Google DeepMind) | The next interview question, the assessment from camera frames, the handoff brief and the mission review |
| Tavily | Venue research from the station's GPS fix, each fact with its source |
| ClickHouse | Every mission event, with a timeline and a comparison of trials |
| Aikido | A security scan of the repository |

Only a person or the route planner can move the robot.

## Run it

This runs on 127.0.0.1 and needs no robot.

```sh
uv sync
uv run medbot --direct-insecure --host 127.0.0.1 --no-video --port 8130 --map examples/demo-floor/demo-floor.yaml
```

Open <http://127.0.0.1:8130/panel?theme=ops>. To run the hall from the demo video, follow the [demo guide](docs/DEMO.md). For the medic workspace, double-click `Open MedBot Preview.command` on a Mac. With the real Cerber, follow the [operator guide](docs/OPERATIONS.md#run-with-cerber).

## Team

Iwo Smura, greg (Bukareszt), Paweł Litwin (Pewciu6), Tymon Drop (Kimoworwa) and Iwo Wojtakajtis. 717 commits and 111 merged pull requests in two days.

[Closing slides](docs/slides/closing.html) · [Operator guide](docs/OPERATIONS.md) · [Architecture](docs/ARCHITECTURE.md) · [Voice](docs/voice.md) · [Security](docs/security.md) · [Phone app](phone/README.md)

MIT, see [LICENSE](LICENSE). The fine-tuned YOLO26 weights come from Ultralytics YOLO26, which is AGPL-3.0.
