# Run the Florian demo on your laptop

This guide starts the simulated demo from the video on your own computer. It needs no robot, no account and no API key. Everything stays on 127.0.0.1.

You need macOS or Linux, `unzip` and [uv](https://docs.astral.sh/uv/getting-started/installation/). uv installs Python and the packages. Both ways below were run from zero on macOS on 2026-11-30.

## Start it

The short way is the file `florian-demo-standalone.zip` (32 MB) from the release. It holds the code and the hall map, and it needs no GitHub account. Unzip it, then run:

```sh
cd florian-demo
sh run-demo.sh
```

Open <http://127.0.0.1:8031/panel?theme=ops>. Press Ctrl-C in the terminal to stop it. If port 8031 is taken, run `PORT=8040 sh run-demo.sh` and open the page on that port.

To work from the repository, you need access to it, because it is private, and the [GitHub CLI](https://cli.github.com) signed in with `gh auth login`:

```sh
gh repo clone iwosmu/medbot
cd medbot
uv sync
gh release download demo-2026-11-29 -p florian-demo-kit.zip
unzip florian-demo-kit.zip
uv run medbot --direct-insecure --host 127.0.0.1 --no-video --no-auto-mode --port 8031 --map maps/hall-demo.yaml --data-dir demo-data
```

The kit is a 10 MB zip with the hall map from the video. Unzip it in the repository folder, so that its files land in `maps/`. The map is a demo copy of our scan of the event hall. Its emergency equipment is made up, and it is not for a real mission.

The folder `demo-data` keeps the incidents and the mission log. Delete it to start clean.

To run without the hall map, use the made-up floor in the repository. Replace `maps/hall-demo.yaml` with `examples/demo-floor/demo-floor.yaml`.

## What to try

The top of the menu says "Simulation". Cerber, its camera, its battery and its signal are simulated on this page.

| Scene | Steps |
|---|---|
| Walk | Click a free point on the floor. Cerber plans a path and walks it. |
| Search a room | Press **Person (simulation)** and click the map to hide a person. Then press **Search this room**. Cerber walks to viewpoints and looks round at each. A find becomes an Injured person incident. |
| Explore | Press **Explore the building**. Cerber maps the floor as it goes and reports the people it finds. |
| Nearest equipment | Open **Places** and press the nearest AED, kit or exit. The panel draws the path to it. |
| Lead to safety | Press **Lead to safety**, check the exit and the path, then press **Confirm**. |
| Blocked path | Press **Blocked path** and click a corridor. The next walk plans a path round it. |
| Lost link | Open **Link loss** and press **Cut link** during a mission. |
| Fire drill | Open **Fire drill** and press **Start a fire drill**. |

**Stop** or the Space key ends any mission. The buttons 1× to 8× set the speed of the simulation. **Model**, **Points**, **3D** and **Top** change the view of the hall.

What each card does is in [panel.md](panel.md).

## The medic workspace

On a Mac, double-click `Open MedBot Preview.command` in the repository folder. It starts three simulated robots, opens the workspace in your browser and prints the sign-in codes in Terminal. The steps are in [FLEET_SETUP.md](FLEET_SETUP.md#try-the-app-on-a-mac).

## What needs more than a laptop

- **Talk with the person** needs a Gradium key and a Gemini key ([voice.md](voice.md)).
- SMS sign-in codes need a Vonage account ([FLEET_SETUP.md](FLEET_SETUP.md)).
- The real robot is a DeepRobotics Lite3 with our watchdog installed on it ([OPERATIONS.md](OPERATIONS.md#run-with-cerber)).

At the event one laptop ran all of this. Nobody has set it up with a robot on a second machine yet, so expect to change addresses and wifi settings. [OPERATIONS.md](OPERATIONS.md#what-works-and-where-it-was-seen) lists what was seen working on the real robot and what ran in simulation only.

## The event data

The release [demo-2026-11-29](https://github.com/iwosmu/medbot/releases/tag/demo-2026-11-29) holds the data that is not in git. Only people with access to the repository can open it.

| File | Size | What it holds |
|---|---|---|
| `florian-demo-standalone.zip` | 32 MB | The code and the hall map in one folder, with `run-demo.sh`. Send this file to a person who has no access to the repository. |
| `florian-demo-kit.zip` | 10 MB | The hall map only, for a clone of the repository. |
| `florian-demo.mp4` | 77 MB | The demo video, 1 min 58 s. |
| `demo-footage-2026-11-29.tar` | 807 MB | Six screen recordings of the panel's missions, their raw takes and screenshots. |
| `maps-all-2026-11-29.tar.xz` | 51 MB | Every map made at the event. Unpack it in the repository folder. |
| `spaces-2026-11-29.tar.xz` | 10 MB | The simulation spaces. Unpack it in the repository folder. |
| `evidence-2026-11-29.tar.xz` | 185 MB | Test runs, benchmarks, robot session logs, scans and the phone's saved place. |

In the logs, network addresses, device ids and user names are replaced by placeholders such as `<lan-ip>`. Raw wifi and ping logs, the security scan results, voice recordings of people and two third-party test videos are not in the release.
