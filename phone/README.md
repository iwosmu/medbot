# Medbot Phone

Our own iPhone app. It tracks the phone with ARKit and sends the phone's pose
to the laptop over UDP, 30 times a second. The phone is fixed to Cerber, so
its pose is the robot's position for issue #7 (the robot has no lidar).

```
 iPhone (on the robot)                          laptop
 ARKit world tracking ──UDP 47800, JSON──►  receiver.py   (later: medbot)
```

The app sends only to the address you type. It has no analytics and no
third-party code. It needs wifi, not the internet.

## Build and install

You need a Mac with Xcode 27, `xcodegen` (`brew install xcodegen`), an Apple
account signed in to Xcode (Settings > Accounts), and the iPhone on a cable,
paired, with Developer Mode on. The app needs iOS 26 or later.

1. Signing values stay out of git. Create the local file and fill it in:
   ```bash
   cd phone
   cp Config/Local.example.xcconfig Config/Local.xcconfig
   # team id = the OU= value printed by:
   security find-certificate -c "Apple Development" -p | openssl x509 -noout -subject
   ```
2. Make the Xcode project (it is not in git) and build:
   ```bash
   xcodegen generate
   xcodebuild -project MedbotPhone.xcodeproj -scheme MedbotPhone -configuration Debug \
     -destination 'generic/platform=iOS' -derivedDataPath build -allowProvisioningUpdates build
   ```
3. Unlock the phone. Then install and start:
   ```bash
   xcrun devicectl list devices                  # find the phone's identifier
   xcrun devicectl device install app --device <identifier> \
     build/Build/Products/Debug-iphoneos/MedbotPhone.app
   xcrun devicectl device process launch --device <identifier> --console \
     <your bundle id prefix>.medbot-phone
   ```
   `--console` keeps the command attached and prints one state line a second
   while the app streams (`medbot-phone state track=... rate=... link=...`).
   `--console` ties the command, and perhaps the app, to the cable. To carry
   the phone or put it on the robot, launch without it:
   ```bash
   xcrun devicectl device process launch --device <identifier> --terminate-existing \
     <your bundle id prefix>.medbot-phone -- -streamsWhenOpened YES
   ```
   `-streamsWhenOpened YES` makes the app start streaming at once, to the
   address it remembers, with nobody pressing Start.
4. Read what the app did, with the phone on the cable (it keeps one state
   line a second in a small file):
   ```bash
   xcrun devicectl device copy from --device <identifier> --domain-type appDataContainer \
     --domain-identifier <your bundle id prefix>.medbot-phone \
     --source Documents/medbot-phone.log --destination medbot-phone.log
   ```
   The times in it are UTC.

If the install says the device is locked, unlock it and run the command again.
If iOS says the developer is not trusted, open Settings > General > VPN &
Device Management on the phone and trust the developer. With a free Apple
account the app stops opening after 7 days: build and install again.

## Use

1. Put the laptop and the phone on the same wifi. On the laptop:
   ```bash
   ipconfig getifaddr en0                 # the laptop's wifi address
   python3 phone/receiver.py              # from the repo root; port 47800
   ```
2. Open **Medbot Phone**. Type the laptop's address, or tap one under the box
   that answered before, or plug the phone into the laptop with Personal
   Hotspot on and type nothing. The port is 47800. Both are remembered.
3. Press **Connect**. It tries every address at once (the box, the ones that
   answered before, and over the cable `172.20.10.2` to `.14`); the first
   that answers wins and is put in the box. The first time, allow **Camera**
   and **Local Network**. Without Local Network iOS lets nothing out.
4. Move the phone slowly until Tracking says "Tracking well".
5. **Reset origin here** makes the place and heading of the phone at that
   moment the new origin (a new `session`). It also leaves the saved place.
6. **Stop** ends the AR session and the sending.

**The app starts by itself.** On the robot nobody presses buttons. If the app
was streaming when it last closed, it streams again as soon as it is opened:
same address, ports and switches, and the saved place if one was in use.
Only the Stop button ends that. The top of the status panel says in large
letters `The laptop hears me: N/s` (green) or what is wrong (red, orange).
Whether the laptop hears the phone is known from the laptop's `ack` (see
the wire format). The row **This phone** shows the phone's own wifi address.

**The screen.** At the top, one state line in a colour: what the app does
now and, when something is wrong, the one thing to do. Below it the steps
**1 Connect, 2 Place, 3 Scan, 4 Send**, the done ones ticked, and one big
button for the next step. Smaller buttons below it (Stop, Scan more, Clear
scan). The right side shows, while there is a scan, the floor seen so far
from above with the phone and its look, and the numbers; else what the phone
is connected to. Settings and the raw numbers (tracking, rate, sessions,
links, the front distance, the camera picture) are behind **Details and
settings**. The screen stays awake while the app streams.

`receiver.py` prints one line a second:

```
 30.0/s lost 0 (0.0%) late 0 | seq 412 session 3f2504e0 | p [+0.012 -0.003 -1.204] m q [...] | from start 1.204 m | front 1.87 m | normal=30 map none age +12 ms
```

- `lost` comes from gaps in `seq`. `late` counts datagrams that came out of order.
- `from start` is the straight-line distance from the session's first pose.
- `age` is the laptop's clock minus `wall`. It means something only when both
  clocks are set from the network.
- `--save FILE` appends every raw datagram (receive time, tab, text). The
  file must be outside the repo or in `phone/captures/` (ignored by git).
- `--port`, `--bind`, `--seconds`: see `--help`.

### The same frame on every run: save and load a place

Without this, every Start has its own origin, and a start mark on the floor
would be needed. With it, the pose is in one frame on every run.

1. **Once:** press Start and walk the phone slowly through the place. Look at
   the floor, the lower walls and things with detail. When Place says the map
   is good to save, press **Save this place**. The app writes ARKit's world
   map (an `ARWorldMap`) to the phone. There is one saved place; saving again
   replaces it. From that moment this session sends `"map":"relocalized"`:
   its frame is the saved place's frame.
2. **Every later run:** press **Load saved place** (it also starts the
   stream). Show the phone what it saw when you saved. Until ARKit has found
   the place, every pose goes out with `"track":"limited:relocalizing"` and
   `"map":"none"`: such a pose is in no agreed frame, do not use it. Once
   ARKit has found the place the app sends `"map":"relocalized"`, and the
   pose is in the saved frame.

Rules for a receiver: use a pose on the map only when `map` is
`"relocalized"` and `track` is `"normal"`. `session` still changes at
every run; with `"map":"relocalized"` the origin is the saved place's all
the same.

After an interruption (a call, Control Centre) in a saved place, ARKit looks
for the place again by itself and reports `limited:relocalizing` meanwhile.

### Scan the place for the floor map

The app collects the LiDAR's points in the same frame as the pose. A floor
map made from them and the pose sent later then share one frame: no
alignment by hand.

The card "How to scan a floor well" (docs/mapping.md) shows before a scan.

1. Connect, wait for "Tracking well", press **Start scan**.
2. Walk the place slowly. Point the phone at the floor and the lower part of
   the walls (the map is made from what is 0.2 to 0.5 m above the floor).
   Keep within 4 m of what you scan.
3. **Save this place** before the scan (the guide asks for it): only then is
   the scan's frame a frame that a later run can find again. **Stop scan**
   saves the place again, in the same frame, so it covers the whole scan.
4. Press **Stop scan**, then **Send scan to laptop**. With medbot started with
   `--phone-scan` (docs/mapping.md, "One button"), the laptop makes the map
   and its page shows it at once. The line under the button says how far the
   upload is, then "Map made: W × H m", or why the laptop refused. The scan
   stays on the phone either way.
5. Or by hand: **Share** under Saved scans. The share sheet opens:
   AirDrop it to the laptop, or save it to Files and copy it over the cable.
   Neither needs the internet. Then, on the laptop:
   ```bash
   uv run scripts/scan-to-map.py scans/medbot-scan-<date>.ply
   ```
   No options are needed: the script reads the file's header (up is +y, metres,
   the session, the saved place and its id) and writes the place's frame into
   the map. `--up y --units m --yaw 0 --no-level` still work and still win.
   medbot then puts the phone on that map by itself once the app sends
   `"map":"relocalized"` with the same place id (see docs/position.md on
   `main`).

The file is a binary PLY: `x y z` as 32-bit floats, little-endian, metres,
ARKit's world frame (y up). Its header comments name the session and say
`saved_place yes` or `no`. A scan made in a saved place (the pose said
`"map":"relocalized"` at the export) has one more comment, `place <uuid>`:
the saved place's id. No colour.

How the points are chosen: every 0.15 s one depth picture, every second
pixel each way, high confidence only, nearer than 4 m, and only while
tracking is normal. At most one point is kept in each 4 cm cube, and at most
8 million points (about 96 MB, a floor of about 4,000 m²); then the scan is
full: a red bar across the screen and an error haptic, an amber bar and a
warning haptic at 85 %. **Start a new scan here** then goes on in a new scan
that keeps the full one's id (`follows` in its facts); Send sends them as
one map. Until 2026-11-28: 2 cm cubes and 6 M points, about 800 m², which a
whole-floor walk filled in 448 s (docs/mapping.md, "What one scan holds").

**Scan guide.** While a scan is on, the map from above shows where to scan
more: each open edge (floor that touches cells nobody has seen, with no wall
between) is an amber line with a dot, the nearest one bigger with its
distance; an arrow at the phone's dot points along the way to it; one line
says "Scan more: 6 open edges. Nearest: 7 m, to your left.", "Walls here are
only seen low: tilt up." or "No open edge left: this floor is closed. Press
Stop scan." **I cannot go there** skips the nearest edge (grey), saves it in
the scan's facts (`skipped`) and shows it in later scans of the same saved
place. Narrow gaps (0.4 to 0.8 m) are "small gaps": the floor is not
called closed while one is left. A scan in a saved place the phone has found
again goes on from the saved scans of that place: the app reads their points
from the disk in 4 MB slices ("Reading the earlier scan: 40 %") and the
guide then leads to the old scan's open edges; **Go on from this scan** in
Saved scans does it by hand. It runs on the phone alone, at most once a
second on a background task. The rules, the numbers and the cost:
docs/mapping.md, "Scan guide".

**Saved scans.** Every 5 s, and at every stop, the scan's new points are
appended to `Documents/Scans/<id>.xyz` (raw little-endian floats) and its
facts to `<id>.json` (`ScanDisk`). A PLY is made from the two when the scan
is sent or shared, so a big scan is never copied whole in memory, and the
upload reads the file in 256 KB slices. A new origin or a new start ends the
scan in hand and keeps it; a scan in a saved place goes on when a new session
finds that same place. **Saved scans on this phone** lists them: Send (again,
to any laptop that hears the phone), Share, Delete (with a confirm). **Clear
scan** begins a new scan; the old one stays unless you choose to delete it.

### The camera picture to the laptop (issue #5)

The app can also send what the camera sees, as H.264, to a MediaMTX on the
laptop. The pose stream does not wait for it.

1. On the laptop, from the repo root (`./scripts/get-mediamtx.sh` once):
   ```bash
   .tools/mediamtx phone/mediamtx-phone.yml
   ```
2. In the app, switch on **Send the camera picture** and set the port to
   **8564** (that config's port; the field starts at 8554, medbot's own).
   Then Start.
3. Watch on the laptop: http://127.0.0.1:8899/phone in a browser (WebRTC), or
   `ffplay -fflags nobuffer rtsp://127.0.0.1:8564/phone`.

The stream is `rtsp://<laptop>:<port>/phone`: H.264 Constrained Baseline,
960 x 720, 15 pictures a second, about 2 Mbit/s, a key frame every second,
no B-frames. It is the picture ARKit already has (`ARFrame.capturedImage`),
scaled down by the phone's hardware encoder. The app opens no second camera.

**Why RTSP over TCP.** MediaMTX takes a published stream as RTSP, WebRTC
(WHIP), SRT or RTMP. RTSP with RTP inside the TCP connection is the one this
app can speak with Apple's frameworks alone, in a few hundred lines. WHIP
needs a whole WebRTC stack (ICE, DTLS, SRTP) and SRT needs libsrt: both are
third-party code, and this app carries none. RTSP needs no internet, no STUN
server and no certificate, so it works on the robot's wifi. medbot's robot
camera goes into MediaMTX as RTSP already; the browser still gets WebRTC
from MediaMTX. The price of TCP: a lost packet is sent again, so on a bad
wifi the picture falls behind. When more than about 1.5 s of picture is
waiting, the app drops pictures up to the next key frame. It never queues
without limit.

**medbot's own MediaMTX does not take the phone yet.** `mediamtx.yml` in the
repo root listens for RTSP on 127.0.0.1 only and lets only this laptop
publish. To take the phone it needs `rtspAddress: :8554`, a `phone` path
with `source: publisher`, and a user entry that may publish to `phone` from
the wifi (as in `phone/mediamtx-phone.yml`). That file is not this
directory's to change.

There is no password on `phone`: anyone on the wifi can publish a picture
there. Only the laptop can watch.

### Find the laptop by itself: Bonjour and `mac-bridge`

A second way to reach the laptop, next to the typed address. The laptop
advertises a Bonjour service; the phone finds it. No address is typed.

On the laptop (the terminal must be allowed Local Network in System Settings):

```bash
cd phone/mac-bridge
swift build -c release
.build/release/mac-bridge            # forwards to 127.0.0.1:47800 (medbot or receiver.py)
```

In the app, switch on **Find the laptop by itself (no wifi needed)**, then
Start. `mac-bridge` advertises `_medbot-pose._udp` (name `medbot`), passes
every datagram on unchanged to UDP 127.0.0.1:47800, and passes the acks back
to the phone. medbot needs no change. It prints, once a second, the
interface and the datagrams each way. The camera picture still goes to the
typed address over the wifi.

Both ends allow Apple's peer-to-peer wifi (AWDL, what AirDrop uses;
`includePeerToPeer`). The system chooses the path. **It takes peer-to-peer
only when nothing better reaches the laptop.**

Seen on the real phone, 2026-11-28:

- Found over the **USB cable's network** (Mac `en10`, phone `en2`): 31
  poses a second, none lost, acks back, 80 to 89 ms on the clock comparison.
- After a relaunch, found over the **building's wifi** (`en0`): 30 to 32 a
  second, none lost.
- **Peer-to-peer alone did not connect.** With the connection held to the
  phone's `awdl0` interface (launch argument `-peerToPeerOnly YES`, made
  for this measurement), the phone saw the laptop's service on `awdl0` at
  once, and the connection then stayed "connecting" for 55 s and for 30 s
  in two tries (once with the service pinned to the interface, once with the
  interface required). No datagram arrived. The Mac's `awdl0` was active and
  the service was advertised on it. Why it does not complete is not known.
  So AWDL's rate, loss and delay are **not measured**, and "no wifi needed"
  is **not shown to work**. Both tries were with the phone on the cable and
  on the building's wifi; a try with no shared network at all is still open.

The app needs `NSBonjourServices` with `_medbot-pose._udp` and
`NSLocalNetworkUsageDescription` in its Info.plist (Apple's TN3179); both
are set (`Config/Info.plist`, `project.yml`).

### Over Tailscale

Use Tailscale when the phone and the laptop cannot reach each other on the
wifi, for example on a building wifi that drops traffic between clients.
Both must be signed in to the same tailnet in the Tailscale app. Type the
laptop's Tailscale address (`100.x.y.z`, or its `.ts.net` name) as the
laptop address. Run MediaMTX for the camera picture as usual.

- For an ordinary address the app forbids the mobile network, so it never
  sends over mobile data by mistake. For a Tailscale address
  (100.64.0.0/10, fd7a:115c:a1e0::/48, a name that ends in `.ts.net`) it
  forbids nothing: the packets must go into Tailscale's tunnel (a `utun`
  interface), and Tailscale picks the path. `Wire.isTailnet` holds the rule.
- Tailscale needs internet on both ends, to sign in and, without a direct
  path, to reach its relay. The robot's own wifi has no internet, so Tailscale
  does not work there unless the phone stays on mobile data and the laptop has
  a second link to the internet.
- On the building's wifi Tailscale found no direct path. All traffic went
  through Tailscale's relay (DERP) in Frankfurt.

Seen on 2026-11-28, iPhone 16 Pro Max to the laptop over the Frankfurt relay,
medbot's own reader (`/api/pose`) sampled 4 times a second, while a person
walked a loop of about 147 m through the building (out to 42 m from the start)
and back:

| What | Seen |
| --- | --- |
| Poses received | 29.97 per second over 3 min 36 s; 1 session, 1 sender |
| Lost (from `seq`) | 4 of 6 466, all in one moment |
| Late (out of order) | 0 |
| Tracking | `normal` the whole time |
| Longest silence seen | 0.49 s (the reader calls the stream stale after 0.5 s); 99 % of samples under 0.38 s |
| `tailscale ping`, round trip | 28 ms at best, 78 ms median, 293 ms at the 95th percentile, 632 ms worst |
| Camera picture | H.264 960 x 720 at 15 pictures per second, about 2.1 Mbit/s, arrived in MediaMTX |
| Back at the start point | 0.36 m from where the walk began |

Not measured over the relay: `wall` against the laptop's clock (medbot's
reader does not show it, and `receiver.py` could not listen on the same
port). The round trip above is an upper bound for the network part.

### Several laptop addresses: every pose to each

The laptop address field takes a list, commas between, for example the
laptop's Tailscale address and its plain wifi address (later also its address
on the robot's wifi). As a launch argument:
`-laptopHost "100.x.y.z, 192.168.x.y"`.

- The app opens one UDP link per address and sends **every pose to every
  address**: the same datagram, the same `seq`. medbot keeps the first copy
  of a `seq` and counts a repeat as `late`. Each sender address gets its
  own ack, so the app knows for each path whether it is heard.
- Why not one address at a time, with a switch when the acks stop: a
  Tailscale path that changed from direct to the relay was seen to drop 5 s
  of poses (2026-11-28, 166 poses), and a switch on lost acks adds 3 s more.
  The walker stops on a pose older than 0.5 s. With two paths at once, one
  path that dies costs no gap while the other lives. Two copies at 30 a
  second are a few kB a second.
- The screen shows one line per address: heard N/s, NOT heard (its answers
  stopped), no answer, or not ready. The large line says "The laptop hears
  me" when at least one path is heard.
- The camera picture (RTSP over TCP) goes to one address only: it stays on an
  address while that one is heard, and moves to the first heard address when
  its own has been silent for 3 s (`LinkRules.cameraAddress`). It starts on
  the first address in the list.
- A dead address costs next to nothing: its sends never wait, a link with no
  answer is never reopened, a link whose answers stopped is reopened at most
  every 5 s, and a link that fails waits 1, 2, 4, then 5 s before the next try.
- Each plain address may use any interface but the mobile network; a
  Tailscale address may use any (see "Over Tailscale").

### Over the USB cable: the phone's Personal Hotspot

With the phone on a USB cable and its Personal Hotspot on, the laptop is a
client of the phone's own network (the laptop gets an address such as
`172.20.10.2`; the phone is `172.20.10.1`). Put the laptop's hotspot address
in the list. The poses then go over the cable (`bridge100` on the phone): no
wifi and no internet needed, and no building wifi in the way.

Seen on 2026-11-28, with the list "hotspot address, robot-wifi address,
Tailscale address": medbot got every pose over the hotspot (sender
`172.20.10.1`, 30 a second) and over Tailscale (30 a second), 0 lost; the
hotspot link was heard at 30 a second with ack age -26 ms; the camera picture
went to the hotspot address, live in MediaMTX at 15 pictures a second. The
robot-wifi address got no answer (the phone was not on that wifi).

Before this, the app tied a plain address to the wifi interface. Then the
hotspot address was sent out on the wifi and never arrived. Now a plain
address may use any interface but the mobile network.

**With no address at all: medbot `--announce`.** Started with
`--phone-pose 47800 --announce`, medbot announces `_medbot-laptop._udp`
(Bonjour, through `dns-sd` on macOS) with its pose port and `scan=<port>`.
Connect looks for it on every link at once, beside the addresses it knows;
with nothing else to try, Connect waits up to 15 s for it and starts as soon
as it is found. This finds the laptop over the USB cable even with Personal
Hotspot off: the cable then carries a link-local network (the phone
`169.254.x.x` on `en2`, the Mac `169.254.y.y`), whose addresses nobody
can type ahead. Seen on 2026-11-28: with the box empty and nothing
remembered, the app found "medbot 47860" at once and medbot heard it from
the phone's link-local address at 30 a second. The name goes by IPv4 (medbot listens on
IPv4), and a scan goes to the announced scan port.

The announcement's TXT record says more (`src/medbot/announce.py`):
`scan=` the scan port, `pose=` the pose port, `cable=` the laptop's own
addresses on the cable (`169.254.x.x`, or `172.20.10.x` from the hotspot) and
`tail=` its Tailscale address. medbot reads its interfaces every 2 s and
announces again when these change: the cable's link-local address changes at
every replug. The app needs `cable=` because Bonjour on Apple's Network
framework may not look on a link-local-only interface: on the Mac,
`dns-sd -B` sees the service on the cable (`en12`) but `NWBrowser` and
`NWPathMonitor` list only the wifi and the tunnel (checked 2026-11-28).
Connect puts the cable's announced addresses first, then one link for each
interface the service was seen on; the cable gets 3 s to answer before
another path wins. A link-local address is never remembered and never left
in the box: the next plug-in gives the laptop another one.

Connect adds the hotspot's client addresses (`172.20.10.2` to `.14`) by
itself, only when this phone has a `172.20.10.x` interface, so nothing goes
to those addresses over the wifi. The ones that do not answer are closed once
one does. Each start logs the phone's interfaces (`interfaces ...` in the
state log).

### What the app does when something goes wrong

- **Tracking limited or lost:** the pose still goes out, with `track` saying so.
  The app never repeats an old pose. A pose with a number that is not finite
  is not sent.
- **App to the background:** iOS takes the camera away, so the app stops
  streaming. When it is back in front it starts again by itself, as a new
  session, and says so. iOS does not let it track or start in the background.
- **Camera interrupted in the foreground** (a call, Control Centre): nothing
  is sent meanwhile. Afterwards the app starts a new session, because the
  phone may have moved.
- **No MediaMTX, or it refuses:** the Camera picture row says why, and the
  app tries again every 2 s. The pose stream goes on.
- **Network errors:** poses that cannot be sent are dropped and counted, not
  queued. The app opens a new connection every second until one works. The
  AR session does not wait for the network. If `receiver.py` is not running,
  the laptop answers "connection refused"; the app shows it and keeps trying.

## The wire format: "medbot phone pose v1"

One UDP datagram = one UTF-8 JSON object, no newline needed, sent to the laptop at 30 per second (option 10 to 60), default port 47800:

```
{"v":1,"t":"pose","seq":<int, +1 per datagram, starts at 0 each session>,"session":"<uuid, new at every ARSession run or reset>","ts":<double, ARFrame.timestamp in seconds>,"wall":<double, unix time in seconds on the phone>,"p":[x,y,z],"q":[qx,qy,qz,qw],"track":"normal" | "limited:initializing" | "limited:excessive_motion" | "limited:insufficient_features" | "limited:relocalizing" | "not_available","map":"none" | "relocalized"}
```

p is the position in metres and q the rotation (unit quaternion) of ARFrame.camera.transform in ARKit's world frame: right-handed, y up along gravity, origin and heading where the session started (worldAlignment = .gravity). Nothing else is promised by v1. A receiver must ignore unknown keys, drop datagrams with another "v" or "t", and treat a new "session" as a new origin. A second message type for later use, same envelope:

```
{"v":1,"t":"hello","session":...,"device":"<model>","app":"<version>","rate":<per second>,"mount":"landscape_left|landscape_right|portrait"}
```

sent once a second.

### One more key, still v1: `front`

Every pose datagram also carries `"front"`: how far the robot can go
straight ahead, in metres, or `null` when there is no reading. A receiver
that does not know the key ignores it, so the format stays v1.

```
"front": <metres, 2 decimals> | null
```

- The source is the LiDAR depth picture of the same frame (`sceneDepth`,
  256 x 192 pixels). Each trusted pixel becomes a point in space, from the
  camera's intrinsics and its pose in ARKit's world (y up along gravity).
- Only a corridor counts: straight ahead along the camera's heading on the
  floor, 0.6 m wide, from 0.10 m to 0.80 m above the floor. So the floor and
  the ceiling are never an obstacle, and a tilted or rolled phone still looks
  along the floor. Width, top and the phone's height are options on the
  screen ("Obstacle corridor"), set before Start.
- The floor: ARKit's horizontal plane classified as floor (at least 0.5 m²),
  once it has found one. Until then the app takes the phone's height above
  the floor from the setting: 40 cm, the robot. In a hand the phone is about
  120 cm up; set that, or let ARKit find the floor first. The screen says
  which one is in use.
- The value is the distance along the floor, from the phone, to the nearest
  thing in the corridor: the distance that 1 % of the corridor's usable
  pixels (at least 8) are nearer than, to 1 cm. So a few noisy pixels are
  not an obstacle. Something smaller than that (a thin cable, a chair leg
  far away) can be missed.
- With nothing in the corridor the value is how far the corridor is seen
  clear: the floor's reach, about 4 to 5 m with the LiDAR. Either way it means
  "the robot can go this far". The screen says "Clear for ..." in that case.
- Pixels with low confidence are not used (medium and high are).
- `null` means: no LiDAR, no depth for this frame, the camera looks more than
  about 75 degrees up or down, or fewer than 150 usable pixels in the
  corridor. **`null` is "no reading", not "the way is clear".**
- Not seen: a step down or a hole (points below the floor are not
  obstacles), glass, mirrors and very dark surfaces (no LiDAR return).
  Smoke was not tried.
- Before 2026-11-28 the value came from a fixed window of the picture (the
  middle third, lower two thirds). That window held the floor, so `front`
  read about 1 to 2 m in open space. The corridor replaces it.

### One more key, still v1: `ahead`

About 10 times a second a pose also carries `"ahead"`: the nearest thing in
each of 9 sectors across the depth camera's whole view. The laptop's
corridor check (docs/autonomy.md, "Do not hit things") reads it. The object
has its own version; a receiver that does not know the key ignores it, and a
broken or unknown `ahead` is "no reading", never a reason to drop the pose.
`front` stays as it was.

```
"ahead": {"v":1, "age":0.043, "span":[32.6,-32.6],
          "d":[1.35,1.41,null,null,null,null,null,null,null],
          "seen":[1.42,5.39,5.26,5.09,5.01,5.09,5.26,5.52,5.92],
          "c":[0.79,0.66,0.58,0.58,0.58,0.58,0.58,0.58,0.62],
          "ok":true, "why":null}
```

| Key | Meaning |
|---|---|
| `v` | 1 |
| `age` | seconds from the depth picture to this pose's sending, on the phone |
| `span` | degrees left of the camera's heading: the left edge of the first sector, the right edge of the last (negative). The phone's own frame; the laptop turns it with `--phone-mount` |
| `d` | metres along the floor to the nearest thing in each sector, or `null`: nothing there |
| `seen` | metres each sector is seen (its farthest trusted pixel); 0: not seen |
| `c` | the share of each sector's pixels the LiDAR trusts, 0 to 1 |
| `ok` | `false`: do not trust this report; `why` says why |
| `why` | `null`, `"tracking"` (tracking not normal), `"no_depth"` (no depth picture), `"covered"` (half the picture nearer than 12 cm, or almost none of it trusted), `"tilted"` (even the top of the view meets the floor nearer than 1.5 m, ASSUMED) |

- Only points from the floor + 5 cm to 0.80 m above it count (the robot's
  height and a margin): a 4 cm step, the floor and a table top above the
  robot are not obstacles. The floor is ARKit's floor plane, or the phone's
  height setting until it finds one, as for `front`.
- A sector's distance needs 2 % of its trusted pixels, and at least 6, at
  that distance or nearer (to 2 cm): one noisy pixel is not a thing. A sector
  with fewer than 20 trusted pixels is not seen.
- Medium and high confidence pixels are trusted, as for `front`.
- The code is `MedbotPhone/Wire/AheadSectors.swift` (Foundation only).
  `tests/test_phone_ahead.py` compiles it with `Tests/AheadSample` on the
  Mac and checks it on ray-cast depth pictures: a bare floor, a box at the
  left edge, a low step, a table top, a table edge at body height, a covered
  lens, a phone looking down. CI on Linux skips it.
- Not seen yet: the report from the phone on the walking robot.

### One more key, still v1: `place`

While `"map"` is `"relocalized"`, every pose also carries the saved place's
id. With `"map":"none"` the key is not sent.

```
"place": "<uuid>"
```

- The id is made at **Save this place** and stored next to the map
  (`saved-place.id` beside `saved-place.arworldmap`). A save in a session
  with its own frame makes a new id. A save again in a session that is
  already in the saved place's frame (it loaded the place and found it, or
  saved it before) keeps the id: the frame is the same.
- A map saved before ids existed gets an id the first time it is loaded.
- The same id is in the scan's PLY header (`place <uuid>`). medbot places the
  phone on a map by itself only when the two ids match (or one is missing).
  So a place saved again in a new frame never puts the dot in the wrong spot
  on an old map without a warning.
- A receiver reads it leniently: a value that is not a uuid is no id, not a
  bad pose (`receiver.py` and medbot agree on this).

### One more key, still v1: `interview`

The state of the phone's own interview (see "Interview without connection"),
in every pose:

```
"interview": {"state": "none" | "running" | "ended", "why": "done" | "no_answer" | "operator" | null, "since": <unix seconds>}
```

`why` only with `"ended"`, in the cable link's words. `since`: when the state
last changed. A receiver reads it leniently: a broken value is no state, not a
bad pose (medbot's `phonepose.py`).

### The laptop's answer, still v1: `ack`

Laptop to phone, UDP, sent to the address and port the pose datagrams came
from, once a second while poses arrive:

```
{"v":1,"t":"ack","session":"<the session id last heard>","seq":<the newest seq heard>,"heard":<poses heard in the last second, int>,"wall":<laptop unix seconds>}
```

Unknown keys are ignored. UDP alone cannot tell the phone whether anything
arrives; this can. Once the call card's switch was set, the ack also carries
`"talk_when_lost": true|false` (see "Interview without connection").

The laptop goes on sending the ack, with `"heard":0`, for 10 minutes after
the last valid pose, to the last sender only, and never to an address that
has not sent a valid pose. The reason was seen on the building's wifi
(2026-11-28): after the phone roamed, it sent 30 poses a second and none
arrived, until the laptop sent something to the phone first. So the laptop
keeps speaking. The phone does its part too: when acks came before and have
stopped for 3 s, it opens a new UDP connection (at most every 5 s), which
looks the laptop up again. The phone sends the poses from one socket and reads the
acks on it. The large line on the phone's screen then says one of:

- **The laptop hears me: N/s** (green): an ack for this session came in the
  last 3 s. N is the laptop's `heard`.
- **Sending, but the laptop does NOT hear me** (red): acks came before and
  stopped for 3 s.
- **Sending ..., but no answer from the laptop (old medbot, or the network
  blocks it)** (orange): no ack ever came. The phone keeps sending: a
  receiver that sends no acks still gets every pose.
- **NOT sending: why** (red).

`receiver.py` sends acks (`--no-ack` turns that off). medbot's own reader
is `src/medbot/phonepose.py`, not in this directory.

### What the app does inside those rules

A receiver must not rely on more than the format above.

- `seq` counts pose datagrams only. `hello` has no `seq`. A pose the phone
  could not hand to the network still uses up its `seq`, so the receiver sees
  it as a loss.
- `wall` is the phone's clock at the moment the frame was taken, not at the
  moment of sending.
- `p` and `q` are 32-bit floats printed in full. `q` is a unit quaternion
  to about 1e-6. `q` and `-q` are the same rotation; the sign can flip.
- `map` is `"relocalized"` only in a saved place (see "The same frame on
  every run"); otherwise `"none"`.
- `mount` is always `"landscape_right"`: the app is locked to that
  orientation. See the next section.
- A limited reason that a later iOS adds and v1 has no word for goes out as
  `"not_available"`.

`receiver.py` is the reference parser. Its tests are
`tests/test_phone_wire.py` (`uv run pytest`). One of them compiles the app's
encoder (`MedbotPhone/Wire/Wire.swift`) on the Mac and parses what it prints,
so the two sides cannot drift apart unnoticed. The same test runs
`FrontCorridor` on ray-cast depth pictures (floor, box, tilted phone), checks
`PointCloud`'s thinning and `RTPPacketizer`'s bytes. `tests/test_phone_scandisk.py`
compiles the saved scans (`ScanDisk`), checks their PLY with medbot's own check,
and sends one with `ScanUpload` to a real medbot listener.

The video path can be run on the Mac, with made-up pictures of the camera's
size, against a MediaMTX:

```bash
cd phone/MedbotPhone/Video
swiftc -swift-version 6 -O -o /tmp/video-sample RTP.swift H264Encoder.swift RTSPPublisher.swift \
  VideoStreamer.swift ../../Tests/VideoSample/main.swift
/tmp/video-sample 127.0.0.1 8564 10        # host, port, seconds
```

## The scan's wire: "medbot phone scan v1"

**Send scan to laptop** opens one TCP connection to medbot's scan port: the
pose port + 1 (47800 -> 47801), the launch argument `-scanPort`, or the port
an announced medbot gives. It looks for the laptop again at each press and
tries each way one after another, best first: the cable, then the wifi, then
Tailscale (`Net/Routes.swift`, docs/mapping.md "Which way the scan goes"),
3 s each to connect. It first opens a pose link on each way not heard yet:
medbot takes a scan only from an address that sends poses. Like the poses,
it never uses the mobile network for a plain address; a Tailscale address
goes by its tunnel.
The app's half is `Wire/ScanWire.swift` and `Net/ScanUpload.swift`; medbot's
is `src/medbot/phonescan.py`.

```
phone  -> {"v":1,"t":"scan","session":"<uuid>","bytes":<n>}\n
laptop -> {"v":1,"t":"go"}\n            or {"v":1,"t":"refused","why":"..."}\n, and the end
phone  -> <n> bytes: the PLY file, as Export writes it
laptop -> {"v":1,"t":"received","bytes":<n>,"points":<count>}\n
laptop -> {"v":1,"t":"done","map":{"name","version","width_m","height_m","cloud","seconds"},"note":<text|null>}\n
          or {"v":1,"t":"failed","why":"..."}\n
```

- `session` is the session the poses carry now: medbot takes a scan only from
  the address and session it hears poses from.
- A refusal "this address sends no pose" makes the app try its next address
  (the poses may come by another path). Any other refusal ends the send.
- The app waits 15 s for "go", 30 s for each 256 kB, 330 s for each of the
  last two lines. It shows at most 300 characters of a reason, with no
  control characters.
- `tests/test_phonescan.py` compiles `ScanWire.swift` on the laptop and checks
  that medbot takes its header and that it reads medbot's answers.

## The cable to the robot: "medbot phone link v1"

The phone on the robot is plugged into the robot's Jetson with its USB cable.
The app is a TCP server on **port 47810** (`Net/PhoneLinkServer.swift`) from the
moment it opens, streaming or not. The Jetson's bridge
(`onboard/phone_bridge.py`) reaches it through usbmuxd, which connects to the
phone's own loopback address. A connection from any other address is closed at
once. The contract, the frames and the setup steps are in
`docs/phone-robot-link.md`.

- **Personal Hotspot off** when the phone is plugged into the robot. With it
  on, the Jetson took the phone's mobile data as its route and its control
  link broke (seen 2026-11-28). The app says so on its state line when the
  robot is connected and the hotspot serves the cable. Hotspot **on** is only
  for the cable to the laptop (above).
- **The app in front, the screen on.** While the robot is connected the app
  keeps the screen from locking. A locked phone sends nothing; the robot then
  hears silence.
- **What it sends**, 10 times a second, also when nothing changed:
  - `interview`: `none` until the app runs an interview; `running` while the
    interview without connection runs, then `ended` with its reason
    (`AppModel.interviewNow`; see "Interview without connection").
  - `ahead`: metres to the nearest thing in the 0.6 m corridor straight ahead,
    from the 9 sectors of the newest "ahead" report. A sector the phone does not
    see (under 20 % of its pixels trusted) counts as a thing at 0.12 m: **not
    seen is not clear**, as in medbot's corridor check. `"clear"` only when
    every sector is seen and nothing is in the corridor. `"unknown"` when the
    report is older than 0.5 s, cannot be trusted (covered, tilted, no depth),
    or tracking is not normal, and while the app does not stream.
  - `person`: always `null`: the phone has no person detector.
- **What it reads**: the robot's answer twice a second. The side panel shows
  "Robot hears the phone: 10/s. It stays: interview." and the like. No answer
  for 3 s: the app closes the connection and waits for the bridge's next one.
  A new connection replaces the old one.
- **Tested on the laptop** (`tests/test_phone_robot_link_app.py`): the app's
  frame is the contract's example byte for byte; its reader counts bad frames as
  the bridge does; the real bridge connected to the Swift server over TCP reads
  10 frames a second and the app reads the bridge's answers. Not tried with the
  cable, usbmuxd or the Jetson.

## Interview without connection (issue #6)

When the phone loses its link to the laptop near a person, it talks to the
person by itself: its own voice asks the fixed questions, it records the
answers, and it sends them to the laptop when the link is back. No network
is used in this mode, not even the phone's own: no cloud service hears it.

**When it starts.** The switch **Talk to the person when the link is lost**
(side panel, under the state rows) is on, the app streams, and acks came
before in this session. Then one of:

- no ack from the laptop for **10 s** (ASSUMED);
- the robot's answer on the cable says `back` with leg 0 (its own link to
  the laptop is lost and it walks back in 2 s unless an interview runs), and
  no ack for **1.5 s** (ASSUMED). This start is fast enough for the robot to
  stay with the person;
- or someone presses **Talk to me** (the big yellow button): it starts now,
  link or not.

One interview for each loss: a new one starts only after acks came again.
The call card on the laptop can turn the switch on or off: medbot sends it in
the ack (`talk_when_lost`); a change there wins over the phone's own switch.

**What it says.** First, every time, never cut short: "This is an automatic
voice. The connection to the medic is lost. I will ask you some questions and
pass your answers on." Then the five questions of issue #6, one at a time.
At the end: "Thank you. I stop the questions now. What you said goes to the
medic." When the link comes back: "The medic is back." The words are in
`src/medbot/voice/questions.json`, the one list the laptop asks too
(`voice/dialogue.py`); the app bundles that file (`project.yml`). A
rescuer's manner: no promise, no diagnosis, no advice.

**How** (`MedbotPhone/Voice/`):

- `InterviewLogic.swift` decides: when to speak, listen, give way, stop.
  Foundation only, tested on the Mac with a fake voice and a fake person.
- `OfflineInterview.swift` does: `AVSpeechSynthesizer` speaks (en-US);
  `SFSpeechRecognizer` writes down with `requiresOnDeviceRecognition`. With
  no on-device speech model for the language, or no permission, it records
  the sound only and says so in the file (`recognised_on_device: false`).
- **The sound is always recorded**, AAC mono, 32 kbit/s, in an `.m4a`.
  `AVAudioSession` `.playAndRecord` with `.voiceChat` (the echo canceller).
- **It does not listen while it speaks**, and not for a **0.6 s tail** after
  its own line: the phone does not hear itself.
- **The person can speak over a question** (not over the opening): loud for
  0.3 s while it speaks, and it stops its sentence and listens.
- **It stops by itself**: three questions in a row with no answer, every
  question asked, 10 minutes, or the link back. **Stop** on the screen stops it
  at once; a phone call stops it too. What was said is kept in each case.
- While it runs, a yellow band across the screen shows the line it says, in
  large type, and "Listening. Speak now." while it listens.

The numbers, all **ASSUMED** (none was measured with a person):

| What | Value |
|---|---|
| tail after its own line | 0.6 s |
| no sound and no words: no answer | 8 s |
| quiet after speech: the answer is whole | 1.5 s (+1 s when no words came yet) |
| longest answer | 30 s |
| speak over it | 0.3 s louder than −24 dBFS |
| someone speaks while it listens | louder than −38 dBFS |
| questions with no answer in a row: stop | 3 |
| the whole interview | 600 s |

**Stored on the phone.** `Documents/Interviews/<id>.json` in the laptop's
format (`medbot.interview/1`, the file `assess/` reads) with
`"made_without_connection": true`, `"recognised_on_device"`, `"ended_why"`
and, for each turn, where it starts in the sound (`audio_s`); beside it
`<id>.m4a`. File protection keeps both from other apps and from the phone
while it is locked after a restart. **Saved interviews on this phone** (under
Saved scans) lists them, with **Send again** and **Delete**.

**Sent to the laptop by itself.** When acks come again, the app sends each
interview the laptop does not have yet: on the scan port, behind the scan's
checks (a live pose sender of the session medbot follows), by the same ways as
a scan (the cable, the wifi, Tailscale). medbot files them in the mission
folder (`interviews/iv_<time>.json` and `.m4a`, this user only), shows them
in the call card ("Interview made without connection: 5 answers", with the
text), and writes `voice.offline_interview` to the mission log with counts,
never words. Sent again, the same interview is filed once. The wire is in
`src/medbot/voice/offline.py`.

**The robot** (decided 2026-11-28). The robot **stays** until the interview
ends, **then** walks back to where the link worked. The app does its part on
the cable (`docs/phone-robot-link.md`): `interview` is `running` in every
frame while it runs, then `ended` with its reason: `done` (every question
asked, or 10 minutes over), `no_answer`, `operator` (the medic came back, or
Stop). The same state goes to the laptop in each pose (`interview`). The
watchdog decides the rest; nothing here moves the robot.

**Tested on the Mac** (`tests/test_phone_interview.py`): the logic with a
fake voice and person (every answer, silence, speaking over a question, a short
sound, its own echo, sound only, the link back, the time limit, Stop, a long
answer); the file read by medbot's check and by `assess/`; the app's upload
code against a real medbot listener, sent twice. **Not tried on the phone with
a person yet**: the voice, the recogniser, the levels and the echo are not
measured. Staged role-play only: a real person's voice is health data.

**Limits.**

- English only (the questions are English). Polish needs its own lines.
- Foreground only. A locked phone or another app in front stops it.
- The recogniser can mishear; the sound file is the record.
- A person who answers before the question ends is heard only after 0.3 s
  of loud sound, and only from the moment it stops its sentence.

## Mount the phone on the robot

- **Rigid.** The phone must not swing or slide against the robot's body. Any
  play shows up as motion of the robot.
- **Landscape, one way only.** `landscape_right` means: when you look at the
  screen, the USB-C port is at your **right** hand and the screen content is
  upright. On the robot the screen faces back and the rear cameras face
  forward; seen from behind the robot, the USB-C port is on the right and the
  lenses are at the left end.
- **Looking forward**, level, with the floor and the walls in view. Do not
  point it at the ceiling or at the robot's own body.
- **Lens and LiDAR clear.** No tape, strap or case edge over the camera
  island. Clean the lenses.
- Mount it, then press **Reset origin here** with the robot standing where
  you want the origin.

In this orientation ARKit's camera axes are: +x toward the USB-C port (the
robot's right), +y up, +z out of the screen (the robot's back). The camera
looks along -z. This is ARKit's documented convention; it was not yet checked
against medbot's map. The pose is the camera's, not the robot's centre: the
receiver must add the offset of the mount.

## Seen on the real phone

iPhone 16 Pro Max (iPhone17,2), iOS 27.3, held in the hand at a desk, on the
building's wifi (phone and laptop both clients), 2026-11-28. Not on the robot.

| What | Seen |
|---|---|
| Pose at `receiver.py` | 1438 poses in 49.0 s = 29.4 a second (30 asked); 33 lost (2.2 %), none late, none invalid; all `normal` |
| `wall` against the laptop's clock | 80 ms median, 136 ms at the 95th percentile (it holds the clocks' difference too) |
| `hello` | `iPhone17,2`, app 0.1.0, 30 a second, `landscape_right` |
| `front` | a value in every pose, 0.08 to 0.78 m with a desk and a laptop ahead; not compared with a tape measure |
| Camera picture | live in MediaMTX from the phone: H.264 Baseline 960 x 720, 77 pictures in 5 s (15.4 a second), upright; 8 ms in the encoder; none left out; the pose stayed at 30 a second next to it |
| medbot | `medbot --phone-pose 47800` (from `main`) reads the same stream: state ok, 29 a second |
| First seconds | the first 58 poses were not sent ("Network is down", 2 s): the Local Network question was on the screen |

Seen later the same day:

- **The wifi stopped passing the phone's traffic**, twice. The phone sent 30
  poses a second and none arrived; its TCP to the laptop ended in "Host is
  down"; the laptop's ARP for the phone stayed incomplete. The first time it
  came back when the laptop pinged the phone. This is the building's wifi,
  not the app; the robot's own wifi is not tried.
- **`ack`:** against `receiver.py` the app showed "The laptop hears me",
  one ack a second, `heard` 30 to 32. Against a medbot with no acks it
  showed "no answer from the laptop" and kept sending.
- **Starting by itself:** launched from the laptop with no button pressed,
  it streamed; back from the background it started again by itself.

Seen in the afternoon (same phone, same building, by hand; medbot from
`main` with acks; laptop addresses: Tailscale and the plain wifi address):

- **Scan, save, map:** a scan of 1,104,083 points (13 MB PLY, `saved_place
  yes`) went through `scripts/scan-to-map.py` with no options, and medbot
  placed the phone on that map by itself ("placed by itself from the saved
  place").
- **Same frame after a restart:** the app came back from the background,
  loaded the saved place by itself and found it 47 s after its start
  (`"map":"relocalized"`, with its `place` id). The phone at the desk: map
  position (4.63, 7.00) before and (4.70, 6.83) after, about 0.2 m apart; the
  phone was put back by hand, not on a marked spot. The first try failed: the
  app ran 2 min with the phone flat on the desk, facing something close, and
  did not find the place.
- **Two paths:** every pose went to both addresses; both were heard (ack age
  -14 to +12 ms, so the two clocks agree within about 10 ms). medbot took
  most first copies from the wifi path. 3 lost in 3 min.
- **Wifi off for about 20 s (Control Center):** 23 s of poses lost. The app
  sent into the Tailscale tunnel (`utun`) the whole time without an error,
  but Tailscale delivered nothing: `tailscale ping` from the laptop timed out
  for the whole gap and came back over the wifi. So Tailscale had no working
  path over mobile data. Not yet known: whether mobile data was off for
  Tailscale, or Tailscale needs longer than 20 s to come up over it.
- **`front` with the corridor:** about 5 to 7 m "clear" in open space; walking
  to a wall it read 4.30, 3.73, 3.27, 2.27, then 0.86 m. Not compared with a
  tape measure.

Not seen yet: the pose over a measured distance, the delay of the camera
picture from lens to browser, a long run (heat, battery), anything on the
robot.

- **Send scan to laptop** (2026-11-28, on the robot's wifi): 552,462 points,
  6.6 MB, 3.96 s from the press to "received", "Map made: 9.3 × 13.6 m" on
  the screen at 4.27 s; the drive page showed the map 1.8 s later with no
  reload, and the phone was placed by itself. Two sends before that, to the
  laptop's new wifi address before the app was started with it, ended
  with "no answer while connecting" after 4 s each: Start with the right
  address first. (Start cleared the scan then; since then it never does.)
- **The first floor scan with the saved scans** (2026-11-28, 20:22): 1.69 M
  points in 2 minutes (about 226 m² of floor), 20 MB on the phone's disk,
  saved through a Stop, a new start and two app restarts. Its saved facts said
  0 m² at first: the area used ARKit's floor plane from a session not yet in
  the scan's frame; it now uses the scan's own points.
- **Over the cable** (2026-11-28, 20:25): Connect with the old wifi address in
  the box sent nothing to the laptop on the cable. Personal Hotspot was not
  serving it, so the cable had only its link-local network. At 21:01 the
  app, given the Mac's link-local address, was heard by medbot from the
  phone's link-local address at 30 a second; at 21:06 it found medbot by
  `--announce` with nothing typed.
- **Send failed on a guest wifi** (2026-11-28, 21:46, build 37a0eec): the
  floor scan (2,398,363 points, 356 m², 164 s) was saved, but Send said
  "unreachable": the laptop's wifi address gave "no answer while connecting"
  (the wifi passed the poses, UDP, and dropped TCP), and a link-local address
  remembered from an earlier plug-in gave "Host is down". The log said
  `cable=0` although `en2` held a link-local address: the app counted only
  the hotspot's `172.20.10.x`. Fixed after it (Send tries the cable first,
  from the announcement's `cable=`; `cable=en2` in the log); the fix is
  built and tested on the Mac, **not yet run on the phone**.

## Known limits

- **A new origin at every Start and reset**, unless a saved place is loaded.
- **Finding a saved place again can fail** when the place looks different
  (light, moved furniture, smoke) or the phone looks from another height or
  angle than when it was saved. The robot carries the phone low: save the
  place from that height. Then press Reset origin here to go on without it.
- **One saved place**, on this phone only. It is not sent anywhere.
- **The scan is not corrected afterwards.** Each point is placed with the
  pose of its moment. When ARKit's pose drifts on a long walk, walls come out
  double. Walk a loop no longer than needed, and scan before you save.
- **Drift.** ARKit's position drifts over distance, more in dark, smoky or
  featureless places, and on a walking robot that shakes the phone. How much
  on Cerber is not measured.
- **No mobile data, except through Tailscale.** The app refuses the mobile
  network on purpose for a plain address (the wifi and the USB hotspot are
  fine). A Tailscale address can use mobile data only
  through Tailscale, and only when Tailscale itself has a path (see above).
- **UDP.** Datagrams can be lost or come out of order. Nothing is sent again.
- **Send scan to laptop needs the pose stream**: connected, the laptop
  hearing it, not over peer-to-peer (Bonjour) wifi. A saved scan can be sent
  later, from any session the laptop hears. Send adds a pose link on the way
  it uses; it stays open (the laptop hears the phone on two ways) until Stop.
- **The cable without `--announce`**: the app cannot learn the laptop's
  link-local address, so Send uses the cable only when medbot announces it
  (or the phone's hotspot serves the cable).
- **Landscape only.** The mount, the pose's `mount` and the camera picture
  assume landscape right; the screen is not laid out for portrait.
- **One scan holds 8 M points** (about 96 MB on disk, 473 MB of memory at
  peak while scanning, measured on the Mac), a floor of about 4,000 m². Several scans of one saved place can be sent as one map
  (Saved scans); how well their frames line up on a real floor is not
  measured (docs/mapping.md, Limits). The scan port has no
  field on the screen: it is the pose port + 1 unless `-scanPort` says another.
- **At most 60 poses a second**, ARKit's frame rate. Rates that do not divide
  60 are met on average, with uneven spacing.
- **Foreground only.** A locked phone or another app in front stops the stream.
- **Heat and battery.** Camera, LiDAR and scene reconstruction run all the
  time. Not measured over a long run.
- **No authentication, no encryption.** Anyone on the wifi can read the pose
  or send a false one. v1 has no defence against that.
- The simulator has no ARKit world tracking. There the app shows a notice and
  Start is off.

## Layout

| Path | What |
|---|---|
| `project.yml` | The Xcode project's source (xcodegen). |
| `Config/` | Build settings. `Local.xcconfig` (signing) is ignored by git. |
| `MedbotPhone/Wire/Wire.swift` | The wire format. Foundation only. |
| `MedbotPhone/Wire/ScanWire.swift` | "medbot phone scan v1": the header the app sends, the answers it reads. Foundation only. |
| `MedbotPhone/Wire/FrontCorridor.swift` | The nearest thing in the corridor ahead, above the floor. Foundation only. |
| `MedbotPhone/Wire/AheadSectors.swift` | The "ahead" report: the nearest thing in each of 9 sectors across the view. Foundation only. |
| `MedbotPhone/Tracking/FrontDistance.swift` | Feeds an ARFrame's depth, intrinsics and pose to `FrontCorridor`. |
| `MedbotPhone/Net/UDPLink.swift` | UDP sending that never blocks the caller. |
| `MedbotPhone/Net/ScanUpload.swift` | Send scan to laptop: one TCP upload, each way to the laptop in turn, a time limit on every step. |
| `MedbotPhone/Wire/PhoneLinkWire.swift` | "medbot phone link v1", the cable to the robot: frames, CRC-32, the reader, "ahead" for the robot. Foundation only. |
| `MedbotPhone/Net/PhoneLinkServer.swift` | The robot link's TCP server, port 47810, loopback only: state out 10 a second, answers in. |
| `MedbotPhone/Net/Routes.swift` | The ways to the laptop, best first (cable, wifi, Tailscale); which interface is the cable. Foundation only. |
| `MedbotPhone/Tracking/Tracking.swift` | The ARKit configuration; tracking state to words. |
| `MedbotPhone/Tracking/PlaceStore.swift` | The saved place (ARWorldMap) on the phone's disk. |
| `MedbotPhone/Tracking/PoseStreamer.swift` | ARKit frames in, datagrams out. Sessions, rate, reset. |
| `MedbotPhone/Tracking/CameraPreview.swift` | The camera picture on the screen. |
| `MedbotPhone/Scan/PointCloud.swift` | Thinned points. Foundation only. |
| `MedbotPhone/Scan/Coverage.swift` | The scan from above in 20 cm cells, with 10 cm bands of height: the map on the screen, the floor area. Foundation only. |
| `MedbotPhone/Scan/ScanGuide.swift` | Scan guide: the open edges, the nearest, the way there, walls seen low. Foundation only. |
| `MedbotPhone/Scan/ScanDisk.swift` | Saved scans on the phone's disk, and the PLY made from them. Foundation only. |
| `MedbotPhone/Scan/ScanCollector.swift` | LiDAR depth to points in the world frame; retires a scan, never drops it. |
| `MedbotPhone/Video/RTP.swift` | H.264 to RTP packets, and the SDP. Foundation only. |
| `MedbotPhone/Video/H264Encoder.swift` | The hardware encoder (VideoToolbox). |
| `MedbotPhone/Video/RTSPPublisher.swift` | ANNOUNCE, SETUP, RECORD to MediaMTX; reconnects. |
| `MedbotPhone/Video/VideoStreamer.swift` | Pictures in, RTSP out. Knows nothing of ARKit. |
| `MedbotPhone/Net/LaptopFinder.swift` | Looks for medbot's own announcement (`medbot --announce`) on each interface; reads its TXT; resolves it afresh for a send. |
| `MedbotPhone/Net/WifiAddress.swift` | The phone's interfaces: the wifi address, the cable's interface, a Tailscale address; the hotspot's client addresses. |
| `MedbotPhone/Voice/InterviewLogic.swift` | The interview without connection's logic: when to speak, listen, give way, stop. Foundation only. |
| `MedbotPhone/Voice/InterviewFile.swift` | The interview on the phone's disk, in the laptop's format. Foundation only. |
| `MedbotPhone/Voice/OfflineInterview.swift` | The voice, the microphone, the on-device recogniser and the recording around the logic. |
| `MedbotPhone/Net/InterviewUpload.swift` | Sends a saved interview to medbot on the scan port. |
| `MedbotPhone/App/StateLog.swift` | The state lines in a file the laptop can fetch. |
| `MedbotPhone/App/` | The app, its state, the one screen. |
| `Tests/WireSample/` | Prints sample datagrams for the encoder-against-parser test. |
| `Tests/ScanSample/` | Saved scans, the coverage and a real upload, run on the Mac (`tests/test_phone_scandisk.py`). |
| `Tests/GuideSample/` | The scan guide on floors drawn in characters, run on the Mac (`tests/test_phone_guide.py`). |
| `Tests/LinkSample/` | The robot link's wire and server, run on the Mac against the bridge (`tests/test_phone_robot_link_app.py`). |
| `Tests/InterviewSample/` | The interview's logic with a fake voice and person, its file and a real upload, run on the Mac (`tests/test_phone_interview.py`). |
| `Tests/VideoSample/` | Runs the video path on the Mac against a MediaMTX. |
| `mediamtx-phone.yml` | A MediaMTX config that takes the phone's picture. |
| `mac-bridge/` | The laptop's end of the Bonjour link: a Swift command-line tool. |
| `receiver.py` | The laptop side: check, count, print, save. |

## With no connection: the phone interviews a person by itself (issue #6)

**Status: the logic is written and tested on a laptop. It is not in the app
yet**: nothing below is started by the app, and the parts that need an
iPhone are not written. This section is what exists and what is missing.

When the link to the laptop is lost and the robot stands, the phone runs
the interview alone, with nothing from the network, and the robot stays for
it (`docs/phone-robot-link.md`). When the link is back, the phone sends
what it gathered (a "find") to the laptop.

The Swift is in `phone/Offline/`, **beside the app's sources and not among
them**: it was compiled with the laptop's `swiftc` (Swift 6.1, Swift 6
language mode), never with Xcode under the app's settings (the main actor
by default), and a file that does not build there would break the app's
build. The types are marked `nonisolated` the way `Net/UDPLink.swift` and
`Net/ScanUpload.swift` are. To bring it in: move the files under
`MedbotPhone/`, build, and fix what Xcode says.

| File in `phone/Offline/` | What |
|---|---|
| `OfflineInterview.swift` | the interview's rules: what to say next (a firefighter's list: SAMPLE, then who else is there), when an answer is over, when to give up, when to start |
| `OfflineRoutine.swift` | ties the rules, the store and three small interfaces (`FindVoice`, `FindEars`, `FindEyes`) to the robot link, through two hooks: `tell` and `robot` |
| `FindStore.swift` | the finds on the phone's disk |
| `FindWire.swift`, `FindUpload.swift` | the find's record and its way to the laptop |
| `SpeechEars.swift` | `FindEars` with `SFSpeechRecognizer`, on the device only (`requiresOnDeviceRecognition`). Type-checks on a Mac; never run |
| `SpokenVoice.swift` | `FindVoice` with `AVSpeechSynthesizer`. Type-checks on a Mac; never run |

The robot link is the app's own (`Net/PhoneLinkServer.swift`); the routine
only sets what it says about the interview and reads the robot's answer.

`phone/Tests/FindSample/main.swift` is the routine as a command-line
program, with the app's `PhoneLinkServer` and stand-ins for the three
interfaces: `tests/test_phone_find.py` compiles it and runs it against the
real watchdog, bridge and medbot. `scripts/talk-offline.sh talk` is the
interview to talk to on a Mac, with `SpeechEars` and `SpokenVoice` on the
Mac's microphone and loudspeaker (`check` says what the Mac can do; on the
one it was written on, on-device recognition was there for US English and
not for Polish). `talk` has not been run.

**Missing, and it needs Xcode and a phone:**

- `SpeechEars` and `SpokenVoice` built for iOS and tried with a voice. The
  language's model must be on the phone before the link is lost. Not
  checked: whether Polish is offered on the device, and that the phone
  does not hear its own voice (it does not listen while it speaks).
- `FindEyes`: a JPEG of the AR session's current frame, the pose as the
  pose stream has it (with `map` and `place`), and, later, whether a person
  is ahead (Vision's person detector on the same frame).
- The app making an `OfflineRoutine` (`tell`: `interviewNow.set`; `robot`:
  `robotServer.status`'s answer and its age) and starting it, a line on the
  screen for it, a button to start and to end an interview by hand, and
  the upload when the laptop answers again (`routine.upload(hosts:port:)`
  with the addresses the scan upload uses).
- In `project.yml`: `NSMicrophoneUsageDescription` and
  `NSSpeechRecognitionUsageDescription`. Ask for both while a person is at
  the phone and it is online, not when the link is already lost.

**This changes what is kept on the phone.** Until now nothing about a
person was. A find is: where the phone was, up to 6 pictures, and the
interview as text (what the phone said, what it understood the person to
say), in `Documents/Finds/<id>/`. **No sound is kept.** A find stays on the
phone after the laptop has it (a file named `sent` marks it); nothing
deletes it yet.

### The find's wire: "medbot phone find v1"

TCP to medbot's `--phone-find` port, the pose port + 2 (47802). JSON lines,
then the bytes. The laptop's half and its checks: `src/medbot/phonefind.py`.

```
phone  -> {"v":1,"t":"find","session":"<uuid>","id":"<uuid>","bytes":<n>,"pictures":[<n1>,<n2>,...]}\n
laptop -> {"v":1,"t":"go"}\n  or  {"v":1,"t":"have","id":"<uuid>"}\n  or  {"v":1,"t":"refused","why":"..."}\n
phone  -> <n> bytes: the record, then each picture's bytes (JPEG), in order
laptop -> {"v":1,"t":"received","id":"<uuid>","tag":"<name>" or null,"pictures":<k>,"turns":<m>}\n
```

The record is one JSON object: `v`, `id`, `session`, `started` and `ended`
(the phone's clock, seconds since 1970), `reason` (`done`, `no_answer`,
`person_left`, `operator`, `error`), `language`, `hearing` (what turned the
speech into text), `place` (`p`, `q`, `map`, `place`, `track` as in a pose,
or `null`), `turns` (`channel` "robot" or "scene", `text`, `started`,
`ended`) and `pictures` (`name`, `wall`, `bytes`). At most 8 pictures of
2 MB, and a record of 256 kB.

The laptop takes a find only from the address whose poses it follows, so
the pose stream must be on. `have` means the laptop has this find already:
mark it sent. `tag` is `null` when the phone did not know where it was on
the laptop's map (`map` was not `relocalized`, or the map is of another
place): the find is kept all the same.

## Design, not built: audio both ways for the voice interview (issue #6)

The interview runs on the laptop (speech to text, the model, text to
speech). The phone is the robot's ear and mouth: its microphone goes to the
laptop, and the laptop's voice comes out of its speaker.

**Transport: two more paths on the same MediaMTX, RTSP as for the camera.**

| Direction | Path | Who publishes | Who reads |
|---|---|---|---|
| casualty to laptop | `phone-mic` | the app (ANNOUNCE, RECORD) | the interview app, from MediaMTX (RTSP or WebRTC) |
| laptop to casualty | `phone-speaker` | the interview app (for example with ffmpeg) | the app (DESCRIBE, SETUP, PLAY) |

- The reasons are the camera's: no third-party code, no internet, one server
  the laptop runs already. `RTSPPublisher` gains an audio media line; a
  small `RTSPReader` (the same connection code, the PLAY side) is new.
- Codec: **Opus**, 16 kHz mono, 20 ms packets, about 24 kbit/s
  (RTP per RFC 7587). iOS codes and decodes Opus itself (`AVAudioConverter`
  with `kAudioFormatOpus`), and MediaMTX passes Opus on to WebRTC with no
  recoding. If a tool on the laptop cannot read Opus, G.711 (PCMA) is the
  fallback: every tool reads it, at 64 kbit/s and telephone quality.
- Its own module, `MedbotPhone/Audio/`. It does not touch the AR session:
  ARKit has `providesAudioData`, but then the audio would stop and restart
  with every origin reset.

**On the phone.** One `AVAudioEngine`. `AVAudioSession` category
`.playAndRecord`, mode `.voiceChat`, options `.defaultToSpeaker`. Voice
processing on the input node (`setVoiceProcessingEnabled(true)`): the
phone's own echo canceller, so the laptop does not hear its own voice back
and interview itself. A tap on the input gives 20 ms buffers to the Opus
coder and the publisher; the reader's packets go through a jitter buffer of
about 60 ms to an `AVAudioPlayerNode`.

**New in the app:** the microphone permission (`NSMicrophoneUsageDescription`),
one switch "Voice link", a level meter for each direction, and "the laptop is
speaking" on the screen. The screen must show plainly when the microphone is
live.

**Open points, to settle on the real robot:**

- **Half or full duplex.** The echo canceller is made for a phone at the
  ear. With the speaker loud enough for a casualty a few metres off, next to
  a walking robot, it may fail. The fallback is half duplex: the microphone
  path is muted while the laptop speaks, and the interview app waits its turn.
- **Loudness.** The phone's speaker may be too quiet over the robot's motors
  and a fire alarm. A Bluetooth or wired speaker changes the audio route and
  the echo path. Measure before choosing.
- **The robot's own noise** in the microphone while it walks. The interview
  may need the robot to stand still when it listens.
- **Delay.** Target: under 300 ms each way on the wifi, so that turn-taking
  feels normal. TCP holds it only on a good link (see the camera). If it does
  not, audio is the first stream to move to RTP over UDP.
- **Screen locked.** Audio could go on in the background (the `audio`
  background mode); the pose cannot. Keep one rule: the app is in front.
- **Privacy.** A casualty's voice is health data. No sound is recorded on the
  phone. (With no connection the phone does keep the interview as text and
  pictures: see the section above.) What the laptop stores is the interview
  app's decision, and #12's.
