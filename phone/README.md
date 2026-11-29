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
   **Find the place with the phone in your hand, then mount it.** Hold the
   phone at chest height and look slowly around the place you scanned. Mount
   it on the robot after the place is found. From the robot's low view (about
   40 cm) a place saved from a hand often matches nothing: on the robot the
   search ran 90 s with `limited:relocalizing` and found nothing. After 30 s
   with no find the app says this on the screen. **New place here…** ends
   the search for the saved place; its confirmation says so while the search
   runs.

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
          "ok":true, "why":null, "h":0.41, "floor":"plane"}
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
| `h` | metres: the phone's height above the floor the sectors used. Not sent in an untrusted report, nor by an app from before 2026-11-29. Check it against the mount's height (`--phone-mount`) |
| `floor` | where `h` came from: `"plane"` (a floor plane ARKit holds now), `"setting"` (no floor plane yet: the app's phone-height setting), `"floor_unknown"` (a floor plane gives a height outside 0.05 to 2.5 m, which cannot be right: the setting is used). Not a `why`: the sectors stay usable. medbot shows both in `/api/pose` (`phone.ahead_height`, `phone.ahead_floor`) |

- Only points from the floor + 5 cm to 0.80 m above it count (the robot's
  height and a margin): a 4 cm step, the floor and a table top above the
  robot are not obstacles. The floor is the lowest floor plane ARKit holds
  now (at least 0.5 m²), or the phone's height setting until it finds one, as
  for `front` (`Wire/FloorLevel.swift`). When the saved place is found the
  world frame jumps: the floor is then taken again from the planes the
  session holds, in the new frame. Before 2026-11-29 the app kept the lowest
  floor ever seen in a run; after a relocalization on the robot that left the
  phone "0.26 m below the floor", and every sector read an obstacle at about
  2.4 m.
- A sector's distance is the first distance where one of two rules holds
  (in steps of 2 cm): one noisy pixel is not a thing, and a sector with fewer
  than 20 trusted pixels is not seen.
  - **A big thing:** 2 % of the sector's trusted pixels, and at least 6, lie at
    that distance or nearer.
  - **A small thing** (since 2026-11-29): within the last 10 cm of depth lie at
    least half the pixels a thing 6 cm wide and 5 cm high would show there
    (it reaches 10 cm, 5 cm over the floor line): about 68 at 1 m, 17 at 2 m,
    8 at 3 m, never fewer than 6 and never more than the big-thing rule.
    Before, a drink can 2 m ahead was missed on the robot: the 2 % rule needs
    about 100 pixels and the can shows about 30.
  - ASSUMED: 6 x 5 cm, half, 10 cm. The floor line at 5 cm tolerates a floor
    plane up to about 4 cm off; more than that and the floor itself becomes
    a small thing far away. Tested on ray-cast pictures only.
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

The state of the phone's own interview (see "With no connection"),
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
`"talk_when_lost": true|false` (see "With no connection").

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
    (`AppModel.interviewNow`; see "With no connection").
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
| medbot | `medbot --phone-pose 47800 --phone-pose-from <the phone's address>` (from `main`) reads the same stream: state ok, 29 a second |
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
  angle than when it was saved. Find the place with the phone in your hand
  at chest height, then mount it on the robot. Still nothing: press New place
  here… to go on without it (it ends the search).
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
| `MedbotPhone/Audio/` | The voice link: Opus in RTP, the RTSP sender and listener, the rules of when it runs (Foundation only); Apple's Opus coder and the sound engine (see "Voice link"). |
| `MedbotPhone/Net/LaptopFinder.swift` | Looks for medbot's own announcement (`medbot --announce`) on each interface; reads its TXT; resolves it afresh for a send. |
| `MedbotPhone/Net/WifiAddress.swift` | The phone's interfaces: the wifi address, the cable's interface, a Tailscale address; the hotspot's client addresses. |
| `MedbotPhone/Offline/` | The interview without connection: its rules, voice, ears, store and upload (see "With no connection"). |
| `MedbotPhone/App/AppEyes.swift` | The interview's camera picture and pose. |
| `MedbotPhone/App/StateLog.swift` | The state lines in a file the laptop can fetch. |
| `MedbotPhone/App/` | The app, its state, the one screen. |
| `Tests/WireSample/` | Prints sample datagrams for the encoder-against-parser test. |
| `Tests/ScanSample/` | Saved scans, the coverage and a real upload, run on the Mac (`tests/test_phone_scandisk.py`). |
| `Tests/GuideSample/` | The scan guide on floors drawn in characters, run on the Mac (`tests/test_phone_guide.py`). |
| `Tests/LinkSample/` | The robot link's wire and server, run on the Mac against the bridge (`tests/test_phone_robot_link_app.py`). |
| `Tests/InterviewSample/` | The interview's questions as the app reads them, the link back, the pose and the ack, run on the Mac (`tests/test_phone_interview.py`). |
| `Tests/FindSample/` | The interview's routine as a program, run on the Mac against the watchdog, the bridge and medbot (`tests/test_phone_find.py`). |
| `Tests/TalkSample/` | The interview to talk to on a Mac (`scripts/talk-offline.sh`). |
| `Tests/VideoSample/` | Runs the video path on the Mac against a MediaMTX. |
| `Tests/VoiceSample/` | The voice link's path on the Mac against a MediaMTX, with a tone (`tests/test_phone_voice.py`). |
| `mediamtx-phone.yml` | A MediaMTX config that takes the phone's picture. |
| `mac-bridge/` | The laptop's end of the Bonjour link: a Swift command-line tool. |
| `receiver.py` | The laptop side: check, count, print, save. |

## With no connection: the phone interviews a person by itself (issue #6)

**Status: in the app, built for the phone, not run with a person.** The
rules, the store, the upload and the robot link are tested on a laptop. The
voice, the speech recognition and the camera picture have not been tried on a
phone with a person.

When the link to the laptop is lost near a person, the phone talks to the
person by itself. Its own voice asks the fixed questions. The phone's own
speech recognition writes the answers down. When the link is back, the phone
sends what it gathered (a "find") to the laptop. The robot stays for it
(`docs/phone-robot-link.md`). No network is used in this mode, not even the
phone's own: no cloud service hears the person. **No sound is kept.**

**When it starts.** The switch **Talk to the person when the link is lost**
(side panel) is on, and the phone can listen (next paragraph). Then one of:

- the robot's answer on the cable says `back` with leg 0, and the answer is
  under 1.5 s old: the robot's own link to the laptop is lost, and it walks
  back in 2 s unless an interview runs. The routine looks 5 times a second,
  so it starts within 0.2 s and the robot stays;
- no ack from the laptop for **10 s** while the app streams (ASSUMED): for a
  phone with no robot on its cable;
- someone presses **Talk to me** (the big yellow button): it starts now, link
  or not.

One interview for each loss: after one, the robot must say `drive` again (or
acks must come again) before the next starts by itself. The call card on the
laptop can turn the switch on or off: medbot sends it in the ack
(`talk_when_lost`); a change there wins over the phone's own switch.

**When the phone cannot listen, no interview starts.** The speech
recognition must run on the phone (`requiresOnDeviceRecognition`): the
language's model must be on the phone, and the app needs the microphone and
speech recognition permissions. The app asks for both when the switch is
turned on or **Talk to me** is pressed: do it while a person is at the phone
and it is online. Without them no interview starts, by itself or by hand, and
the side panel says why in one line, for example "No interview without
connection: speech recognition for en-US needs the network on this device:
its model is not installed." There is no sound-only fallback.

**What it says.** First the opening: "Hello. I am Cerber, a rescue robot.
This is an automatic voice. I have no connection to the rescue team right
now, so I am writing down what you tell me, to pass it on to them." Then
a firefighter's questions (2026-11-29), one at a time: can you hear me, the
name, the SAMPLE interview, whether anyone else is there, and only when there
are others, where they are, how many, and in what state. Each answer gets a
short "Okay." or "Got it." At the end it says it passes on what it heard as
soon as it has a connection. When the link comes back while it asks, it says "The connection
to the rescue team is back." and ends (reason `operator`). The questions are
in `src/medbot/voice/questions.json`, the one list the laptop's robot asks
too (`voice/dialogue.py`); the app bundles that file (`project.yml`).
Change the questions there and nowhere else. A rescuer's manner: no promise,
no diagnosis, no advice.

The numbers (`OfflineInterview.Timing`), all **ASSUMED** (none was measured
with a person):

| What | Value |
|---|---|
| an answer is over | 2 s after the last word understood |
| longest answer | 45 s |
| no word after a question: it asks whether the person hears | 15 s |
| times it asks that before it gives up (`no_answer`) | 2 |
| the whole interview; then the next line is the last | 420 s (the robot holds at most 600 s) |
| a line the voice does not finish: an error | 60 s |
| pictures | 6 |

While it runs, a yellow band across the screen shows the question in large
type, what the phone has understood so far, and **Stop**.

**Kept on the phone.** Until now nothing about a person was. A find is: where
the phone was, up to 6 pictures (JPEG of the camera, 1280 px on the long
side), and the interview as text (what the phone said, what it understood the
person to say), in `Documents/Finds/<id>/`. **No sound.** **Saved interviews
on this phone** (under Saved scans) lists them with **Send** or **Send again**,
and **Delete** (it asks first). A find stays on the phone after the laptop has
it (a file named `sent` marks it); only Delete removes it.

**Sent to the laptop by itself.** When the laptop answers the poses again,
the app sends each find the laptop does not have yet to medbot's
`--phone-find` port (the pose port + 2), at the addresses that hear its
poses now. Not sent: it tries again 30 s later. medbot (`phonefind.py`)
makes an Injured person tag when the place is on its map, writes the
interview into the mission folder (`interviews/<id>.json`, the format
`assess/` reads), and the call card on the panel shows it: "Interview made
without connection: N answers", with the questions and answers as text, how
it ended, and the picture count.

**The robot.** The robot **stays** until the interview ends, then waits
where it is for the person's answer on the page: no walk back after the
interview (the watchdog since 2026-11-29). The phone's last line says it
passes on what it heard as soon as it has a connection. The app does its part on the cable
(`docs/phone-robot-link.md`): `interview` is `running` in every frame from
the start, then `ended` with its reason: `done`, `no_answer`, `operator`
(the link came back, or Stop), `person_left` or `error`. The same state goes
to the laptop in each pose (`interview`), and the call card shows it.
Nothing here moves the robot.

| File | What |
|---|---|
| `Offline/OfflineInterview.swift` | the rules: what to say next, when an answer is over, when to give up, when to start. The questions come from the bundled `questions.json` |
| `Offline/OfflineRoutine.swift` | ties the rules, the store and three small interfaces (`FindVoice`, `FindEars`, `FindEyes`) to the robot link, through two hooks: `tell` and `robot` |
| `Offline/FindStore.swift` | the finds on the phone's disk |
| `Offline/FindWire.swift`, `Offline/FindUpload.swift` | the find's record and its way to the laptop |
| `Offline/SpeechEars.swift` | `FindEars` with `SFSpeechRecognizer`, on the device only |
| `Offline/SpokenVoice.swift` | `FindVoice` with `AVSpeechSynthesizer` (en-GB) |
| `Offline/PhoneSound.swift` | the phone's sound set for speaking through the loudspeaker and recording, before the first line is spoken (the same category and options as the voice link's). Compiled for Mac Catalyst; not run on a phone |
| `App/AppEyes.swift` | `FindEyes`: the camera picture and the pose; no person detector (`person()` is nil) |
| `App/AppModel.swift` | makes the routine, the switch, the permissions check, the 10 s rule, the link back, the sending |

**Tested on the laptop.** `tests/test_phone_find.py`: the rules, and end
to end with the real watchdog, bridge and medbot (`phone/Tests/FindSample`,
the routine as a command-line program with stand-ins for the voice, the ears
and the eyes). `tests/test_phone_interview.py`: one list of questions, the
app reads it and starts nothing without it, the link back, the pose and the
ack, the call card (`phone/Tests/InterviewSample`). `scripts/talk-offline.sh
talk` is the interview to talk to on a Mac, with `SpeechEars` and
`SpokenVoice`; it has not been run.

**Not done, and ASSUMED.**

- **Not run with a person.** The voice, the recognition, the levels, the echo
  and every number above are not measured. Staged role-play only: a real
  person's voice is health data.
- English only (the questions are English). Polish needs its own lines and
  a model on the phone; whether iOS offers Polish on the device is not checked.
- The app in front, the screen on. A locked phone or another app in front
  stops it.
- The recognition can mishear, and there is no sound to check it against.
- The phone cannot tell whether a person is ahead, so the rule "only when a
  person is seen" is not used.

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

## Voice link: the live call's sound (issue #6)

The live call with the rescue team, in the app: the phone's microphone goes
to the laptop, and the operator's voice and the robot's own voice come out
of the phone's loudspeaker. One switch, **Voice link**, in the side panel.

| Direction | Path on medbot's MediaMTX | Who sends | Who listens |
|---|---|---|---|
| the person to the laptop | `phone-mic` | the app (ANNOUNCE, SETUP, RECORD) | the operator's card; medbot's interview as text |
| the operator to the person | `phone-speaker` | the operator's card (WebRTC) | the app (DESCRIBE, SETUP, PLAY) |
| the robot's voice to the person | `phone-robot-ahead` | medbot ("Cerber talks by itself"), each line as soon as it is made | the app |
| the robot's voice, at its own pace | `phone-robot` | medbot | the operator's card, the recorder; an app from before 2026-11-29 |

- **The store before the loudspeaker** (`Audio/OpusRTP.swift`, `Playout`;
  `Audio/VoiceLink.swift`, `Ear`). The robot's voice comes a whole line ahead
  of its time; the app holds it (up to 30 s) and plays it evenly, and drops
  what it holds when the sender cuts the line (a jump of the RTP clock by
  more than 5 s, `FlushWatch`). The operator's voice is live: 120 ms to
  start, 1 s at most, and after a stall of the network it shrinks back to
  200 ms in the speaker's own pauses, so no word is dropped for it. Before
  2026-11-29 both held 60 ms and dropped what came later than 200 ms, which
  broke the voice over a relayed link.
- **Transport.** RTSP over TCP to medbot's own MediaMTX, port 8554, with the
  RTP inside the same connection: the camera's reasons (no third-party code,
  no internet, a server the laptop runs already). `Audio/RTSPSound.swift`
  is one connection, as a sender or as a listener. It tries again every 2 s
  until the switch is off. A listener on a path nobody speaks on yet waits
  ("not connected"), so it can come in up to 2 s after the sender.
- **Codec.** Opus, 48 kHz, one channel, 20 ms packets, 24 kbit/s (RTP per
  RFC 7587, `Audio/OpusRTP.swift`). Apple codes and decodes it
  (`AVAudioConverter` with `kAudioFormatOpus`, `Audio/OpusCoder.swift`).
  The app takes any Opus that MediaMTX names in its answer (`opus/48000/2`,
  the payload type it says); a stereo packet comes out as one channel. No
  PCMA or PCMU.
- **On the phone** (`Audio/VoiceLink.swift`). One `AVAudioEngine`.
  `AVAudioSession` category `.playAndRecord`, mode `.voiceChat`, option
  `.defaultToSpeaker`. Voice processing on the microphone
  (`setVoiceProcessingEnabled(true)`): Apple's echo canceller takes what
  the loudspeaker plays out of what the microphone hears. The operator and
  the robot each have an `AVAudioPlayerNode`; both go to the loudspeaker.
  After a gap the player waits for 60 ms of sound, and drops sound that is
  more than 200 ms late (`Playout`).
- **Speak in turns** (a switch, off at first): the microphone sends silence
  while the operator's or the robot's voice plays, and 0.3 s after it. For
  when the laptop hears its own voice back over the full-duplex link.
- **Where to.** The laptop address that hears the phone's poses now, as for
  the camera picture; it moves when that address stops answering. It needs
  Connect, a typed or found address (not "Find the laptop by itself"), and
  the microphone permission (asked when the switch is turned on).
- **On the screen.** A red band across the top while the microphone's
  sound goes out: "Microphone live: the rescue team hears this phone", with
  its level. A grey band "Microphone held" while it waits its turn. In the
  side panel: the switch, one line on the state, and a level for each of
  the three paths ("not connected" for a path that is not open).
- **The interview without connection wins.** While it runs, the voice link
  is off: the two never hold the microphone and the loudspeaker together.
  "Talk to me", a lost link, or the robot's word stops the voice link first;
  it starts again by itself when the interview ends and the laptop hears
  the phone.
- **No sound is kept on the phone.** The microphone's frames go to the coder
  and the network; what comes is played and dropped.

### Deploy: let the phone into MediaMTX

Until now medbot's MediaMTX took RTSP on loopback only, so the phone could
not reach its paths. `mediamtx.yml` now listens on every interface on TCP
8554 and lets a private network (the wifi, the phone's Personal Hotspot
cable, link-local, the tailnet) do these things only: send on `phone-mic`,
listen to `phone-speaker`, `phone-robot` and `phone-robot-ahead`. Not the camera, not the
other paths, not the API. On loopback too, `cam`, `phone-mic` and `phone-robot`
need medbot's password (since 2026-11-29); medbot's own readers and senders sign in. On the
laptop that runs medbot, after the merge:

1. Pull `main`.
2. Restart medbot. It starts MediaMTX with the new file; a MediaMTX that
   runs already keeps the old one.
3. If macOS asks whether `mediamtx` may accept incoming connections:
   Allow. If it is blocked, the app's voice line stays at "Connecting to
   the laptop's sound".
4. Check from another device on the wifi: `ffprobe rtsp://<laptop>:8554/cam`
   must fail with 401 Unauthorized. In the app, switch Voice link on and
   Connect: the line says "The laptop hears this phone".

To undo: set `rtspAddress` back to `127.0.0.1:8554` and restart medbot.
**The risk** (docs/security.md): there is no password. Anyone on these
networks can send on `phone-mic` (and push the phone off it), and hear the
operator and the robot.

### Tested, and not

On this Mac, `tests/test_phone_voice.py` with `phone/Tests/VoiceSample`
(the app's `Audio/` code, a made-up tone in place of the microphone and
the loudspeaker), against a real MediaMTX run with medbot's
`mediamtx.yml` on a port of its own, on loopback:

- the phone's tone on `phone-mic` reaches medbot's own reader (the
  interview's, `voice/rtsp.py`) with no packet lost, and decodes at its
  pitch;
- a stereo Opus sender with its own payload type (ffmpeg, as a browser may
  send) and medbot's own sender (the robot's voice) reach the app's listener
  at their pitch; the listener waits while nobody speaks and comes in once
  someone does;
- with 127.0.0.1 given the network's rights, the phone may send on
  `phone-mic` and listen to `phone-speaker`, `phone-robot` and
  `phone-robot-ahead`; it may not send on those three or on `fake`, nor
  listen to `phone-mic` or `fake`
  (401);
- the RTP bytes, the SDP, the RTSP reader, the playout and the rules of
  when the link runs (never beside the interview without connection).

The app builds for the phone. **Not run on the phone**: the engine, the
echo canceller, the loudspeaker, the levels and the bands are not seen.
Not run with a person, nor on the robot, nor with the operator's card on a
real network.

**Open points, to settle on the real robot:**

- **Full duplex or in turns.** The echo canceller is made for a phone at the
  ear. With the loudspeaker loud enough for a person a few metres off, next
  to a walking robot, it may fail. Then switch Speak in turns on.
- **Loudness.** The phone's loudspeaker may be too quiet over the robot's
  motors and a fire alarm. A Bluetooth or wired speaker changes the route
  and the echo path; the engine starts again on a new route.
- **The robot's own noise** in the microphone while it walks.
- **Delay.** Target: under 300 ms each way. TCP holds it only on a good
  link: a slow link drops the microphone's sound after about 1 s waiting,
  and the player drops sound more than 200 ms late.
- **Screen locked or the app in the background:** the voice link stops with
  the pose stream (the app must be in front).
- **Privacy.** A person's voice is health data. No sound is recorded on the
  phone. What the laptop stores is medbot's decision (the interview as
  text).
