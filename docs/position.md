# Position: the phone on the floor map

An iPhone with our app (`phone/`) tracks itself with ARKit and sends its
pose to the laptop 30 times a second. medbot listens, and the page shows the
phone on the floor map: a marker with a heading, and a trail.

```
 iPhone, Medbot Phone app ──UDP, "medbot phone pose v1"──► medbot --phone-pose 47800 ──► the marker on the map
```

Today the phone is in a person's hand. Later it is fixed to Cerber, and its
position is the robot's (docs/PLAN.md, section 3a).

## See the phone on the map

You need: the floor map of the place (docs/mapping.md), the app on the phone
(`phone/README.md`), and the laptop and the phone on the same wifi.

1. On the laptop, start medbot with the map and the listener:
   ```bash
   uv run medbot --map maps/scan-13-19-42.yaml --phone-pose 47800
   ```
   It prints `listening for the phone's pose on UDP 0.0.0.0:47800`. If macOS
   asks whether Python may accept connections, allow it. Only one program can
   listen on a port: stop `phone/receiver.py` first, or give another port.
   With the robot off, add `--host 127.0.0.1 --no-video`.
2. Find the laptop's wifi address:
   ```bash
   ipconfig getifaddr en0
   ```
3. In the app, type that address and the port 47800. Press **Start**.
4. Open http://127.0.0.1:8000. Under the map is one line of status. Wait for
   **Tracking well. Needs "The phone is here".**
5. Stand still, at a place you can find on the map: a door, a corner.
6. Press **The phone is here**. Click that place on the map. Then drag, or
   click a second time, toward where the phone's camera looks. **Esc** or
   **Cancel** leaves it as it was.
7. Walk. The marker follows, and it leaves a trail. **Clear trail** removes
   the trail.

When the marker is in the wrong place, do steps 5 and 6 again. You can do
them at any time.

## What the page shows

| Marker | Status line | What it means |
|---|---|---|
| Solid green | Tracking well | The position is fresh and ARKit tracks normally. |
| Hollow, amber outline | Tracking limited: *why* | The pose still comes, but ARKit says it is not sure: the phone is starting, moves too fast, sees too little, or is finding its place again. |
| Hollow, grey dashes | No position for N s | Nothing came for more than 0.5 s. The marker stays at the last place. |
| No marker | Needs "The phone is here" | medbot does not know where the phone's frame is on the map. |

- **The dotted line with a bar** in front of the marker is `front`: the
  distance to the nearest thing ahead, from the phone's LiDAR, drawn to the
  map's scale. The status line gives it in metres. "No reading ahead" means
  no reading. It does not mean the way is clear.
- Move the pointer over the status line for the device name, the poses per
  second, the count of lost datagrams and the session.

## A new session

The phone starts a new session at every Start, at **Reset origin here**, and
after the camera was interrupted. A new session has a new origin, so the old
alignment is wrong. medbot drops it, the marker and the trail go, and the
page asks for "The phone is here" again. A restart of medbot drops the
alignment too: it is kept in memory only.

## How it works

- **The listener** (`src/medbot/phonepose.py`). `--phone-pose [HOST:]PORT`
  binds one UDP port. Without a host it listens on every interface, because
  the phone is another machine. It only listens: it sends nothing. A port
  that is taken stops medbot at the start.
- **The decoder.** `parse()` takes one datagram. It accepts and refuses the
  same datagrams as the app's reference parser, `phone/receiver.py`. A
  datagram with another `v` or `t` is dropped. A broken one is counted.
- **From the pose to the floor.** `floor_pose()`. ARKit's frame is
  right-handed with y up, and the camera looks along its own -z. Seen from
  above, the floor point is (x, -z). The heading is the camera's -z axis
  laid flat on the floor. A phone that looks more than 70° down or up has no
  such direction: then the top edge of the picture gives the heading.
- **From the floor to the map.** `Alignment`: a turn about up, then a shift.
  No scale and no mirror. "The phone is here" gives the map place and
  heading for the phone's newest pose, and that fixes the turn and the
  shift. The map's frame is in docs/mapping.md: x right, y up the picture,
  a heading from +x toward +y. Walking forward moves the marker the way it
  points. A left turn turns it left. `tests/test_phonepose.py` checks both
  from what ARKit says about its frame.
- **The routes**, behind the same Host/Origin check as the others:

  | Route | What |
  |---|---|
  | `GET /api/pose` | `{"phone": null}` without `--phone-pose`. With it: `state` (`waiting`, `ok`, `limited`, `stale`), `age` in seconds on the laptop's clock, `track`, `front`, `session`, `rate`, `lost`, `floor` (x, y, heading in the phone's frame), `aligned`, `alignment`, and `pose`: x, y in the map's metres and heading in radians, or null with no alignment. |
  | `POST /api/pose/alignment` | `{"x", "y", "heading", "session"}`: the phone is at this map place, looking this way. 409 with the reason when there is no fresh pose, the tracking is limited, or the session is not the one that sends now. |
  | `DELETE /api/pose/alignment` | Forget the alignment. |

- **Polling, not a WebSocket.** The page asks `/api/pose` 15 times a second
  and moves the marker toward each answer on every frame, so it moves
  smoothly. Each answer goes through the same guard as every other route, so
  the login that comes (#3) covers it with no second socket to protect. A
  lost answer costs 1/15 s. Measured in Chrome on the laptop: 14.5 answers a
  second.
- **The page** (`src/medbot/static/map.js`, `showPhone`). Without
  `--phone-pose` it asks once and adds nothing to the page. The trail is
  kept in the page: a reload clears it.

## Try it without a phone

`scripts/fake-phone.py` walks a path on the map and sends the same datagrams
as the app. It knows nothing of the map either: each session starts at its
own origin.

```bash
uv run medbot --host 127.0.0.1 --no-video --map maps/scan-13-19-42.yaml --phone-pose 47800   # terminal 1
uv run scripts/fake-phone.py --map maps/scan-13-19-42.yaml --stand 0:15                      # terminal 2
```

It prints where the walk starts and which way the phone looks. Set that with
"The phone is here" while it stands (`--stand 0:15`: the first 15 s). The
default path is a loop through the first real scan. `--path "x,y x,y"` gives
another, in the map's metres.

| Option | What |
|---|---|
| `--limited AT:SECONDS` | Tracking limited for that long. The pose keeps coming. |
| `--silence AT:SECONDS` | Nothing is sent, as when the wifi drops. |
| `--new-session AT` | A new session: a new origin where the phone is then. |
| `--stand AT:SECONDS` | The walker stands still. |
| `--drift M_PER_MIN`, `--yaw-drift DEG_PER_MIN` | The position and the heading creep off. |
| `--front METRES` or `none` | A fixed `front`. With `--map` and without this, `front` is the distance to the map's nearest wall ahead, up to 5 m. |
| `--drop PERCENT` | Datagrams lost at random. |
| `--to HOST:PORT`, `--speed`, `--rate`, `--seconds` | Where to send, how fast to walk, poses a second, when to stop. |

## Limits

- **Not seen with a real phone yet.** The page was tried in Chrome against
  `fake-phone.py` and the first real scan's map, 2026-11-28. No datagram from
  the app has gone through it.
- **The alignment is as good as the click.** A place 0.3 m off puts the whole
  walk 0.3 m off. A heading 5° off puts the marker 0.9 m off after 10 m.
  Stand still while you set it: medbot takes the phone's pose at that moment.
- **Drift is not corrected.** ARKit's position drifts with distance. Set the
  place again when the marker leaves the corridor. Tags that correct it are
  other work (`src/medbot/localize/`).
- **A mirrored map cannot be aligned.** The alignment turns and shifts; it
  does not mirror. Left and right of the first map were not checked against
  the real place (docs/mapping.md). If the marker turns left where you turn
  right, the map is mirrored.
- **The marker is the phone's camera, not the robot's centre.** The offset
  of the mount on the robot is not applied.
- **No scale.** The map and ARKit both work in metres. If the map's scale is
  wrong, the marker runs ahead or falls behind.
- **Anyone on the wifi can send a pose.** The format has no authentication.
  medbot takes datagrams from any sender on that port.
- **One phone.** The newest session wins.
- **`age` is the time since the laptop got the pose.** The delay inside the
  phone and on the wifi is not in it: the two clocks are not compared.
