# The phone and the robot: a direct link over a USB cable

Status: **designed and built on the bench, not on the robot.** Seen end to
end on a laptop (below). The bridge
(`onboard/phone_bridge.py`), the watchdog's `--phone-link` and a stand-in phone
(`scripts/fake-phone-link.py`) run on a laptop on 127.0.0.1. The app's side is
built (`phone/MedbotPhone/Net/PhoneLinkServer.swift`, phone/README.md) and
tested on the laptop against the real bridge over TCP; it has not run on the
phone with the cable. Nothing here has touched the real phone, the Jetson or
the motion computer.

## Why

The phone on the robot talks only to the laptop. The watchdog on the robot
talks only to the laptop. When the laptop link is lost, the robot knows
nothing of what the phone sees or does. Two decisions (2026-11-28):

1. When the link is lost near a person, the phone interviews the person by
   itself. The robot **stays** until the interview ends. It does **not** walk
   back after that (changed 2026-11-29, after a review: a hold can last 10 min,
   and nothing checks the floor behind the robot meanwhile). It waits for the
   person's answer, as after a walk back.
2. The phone and the robot get a direct link: a USB cable from the phone to the
   Jetson. No wifi, no internet. The cable also charges the phone.

A bonus on the same link: "something is in the way" from the phone's LiDAR
stops the robot's own walking, also when the laptop is gone.

```
phone (medbot app)                 Jetson                              motion computer
TCP server, port 47810  <-- USB cable, usbmuxd -->  phone_bridge.py  --UDP 43991-->  medbot_watchdog.py --phone-link
  "medbot phone link v1"                             "MBWDphon"  <--- "MBWDpack" ---  (stays, or ends a leg)
```

## The transport: usbmuxd over the cable (chosen)

Two ways to carry bytes over the cable were compared.

| | (a) usbmuxd + a TCP port of the app | (b) the iPhone's USB network (Personal Hotspot over USB, `ipheth`) |
|---|---|---|
| IP network | none. usbmuxd carries one TCP connection to a port the app listens on | yes: the phone is a router, and the Jetson gets an address from the phone's hotspot |
| Mobile plan | not needed | needed: Personal Hotspot is on only when the carrier and the plan allow it (Apple support) |
| The phone's settings | none | Personal Hotspot on, every time |
| Jetson software | `usbmuxd` from Ubuntu's archive (also `libusbmuxd-tools` for `iproxy`, `libimobiledevice-utils` for `idevicepair`) | the kernel's `ipheth` module, **and** usbmuxd for the trust (ipheth needs a paired phone). NVIDIA's forum: Jetson kernels may lack `CONFIG_USB_IPHETH`; then the kernel must be rebuilt |
| "Trust this computer" | once, with the phone unlocked; the pair record stays in `/var/lib/lockdown` | the same |
| The app | listens on a TCP port; in front, screen on | the same (iOS suspends an app in the background, and a suspended app accepts nothing) |
| Side effects | none | the phone routes the Jetson to the mobile network; the Jetson may take it as its default route |

**Chosen: (a).** It needs no plan, no setting on the phone, no kernel
module, and puts the Jetson on no new network. (b) stays possible: the bridge
takes "a byte stream to the phone" (`--phone usbmux:47810` or
`--phone tcp:<the phone's hotspot address>:47810`), so swapping is one option. `iproxy 47810 47810`
with `--phone tcp:127.0.0.1:47810` is a third way, through libimobiledevice's
own tool, if the bridge's own usbmuxd client fails on the robot.

What (a) needs, and what was found (sources at the end):

- **usbmuxd on the Jetson.** Ubuntu ships it (24.04: `usbmuxd` 1.1.1,
  `libusbmuxd-tools` 2.0.2 with `iproxy`). udev starts it when a phone is
  plugged in and stops it when the last one goes. It serves `/var/run/usbmuxd`,
  the same protocol as on macOS. The bridge speaks that protocol itself
  (Python's `plistlib`): `ListDevices`, then `Connect` with the device id and the
  port (network byte order). After a result 0 the socket carries the app's TCP
  connection. Read from usbmuxd's source (`src/client.c`, `src/usbmuxd-proto.h`).
- **The trust prompt.** usbmuxd pairs by itself when a phone without a pair
  record is plugged in: it starts the pairing and the phone shows "Trust This
  Computer?" (usbmuxd's `src/preflight.c`). The phone must be unlocked to
  answer, and asks for its passcode. The pair record stays on the Jetson; after
  that no prompt. Whether a port connect works before the trust is not settled
  by any source found: **pair first**.
- **The phone unlocked, the app in front.** iOS suspends an app soon after it
  leaves the screen, and a suspended app cannot accept or answer a connection
  (Apple's TN2277 and DTS answers on the developer forums). The app runs ARKit
  anyway, which also needs the foreground. So: the app in front, the screen
  never locks (the app keeps the idle timer off while it runs).
- **The screen locks anyway** (a button pressed): the app is suspended, the
  stream stops, the bridge sees silence and connects again every second. The
  watchdog sees the phone silent: a hold ends after 10 s, and no "ahead" stops
  anything. When the phone is unlocked and the app is in front again, the link
  comes back by itself.
- **USB Restricted Mode.** After the phone has been locked for more than an
  hour, it allows no new USB data connection until it is unlocked (Apple
  Platform Security). It still charges. With the app in front this does not
  arise; after a long lock, unlock the phone once.
- **The cable pulled and put back.** usbmuxd drops the device and adds it
  again; the bridge's connection breaks and it connects again every second
  (`--retry-s`). The app must accept a new connection at any time.

## The protocol: "medbot phone link v1" (the app's contract)

One TCP connection. The phone is the server: the app listens on **TCP port
47810**, on its loopback address (usbmux arrives there). With transport (b)
it must listen on the hotspot's interface too. The bridge connects. Both sides
send **frames**.

### A frame

| Bytes | Field |
|---|---|
| 0-3 | magic, ASCII `MBPL` |
| 4 | version, `1` |
| 5 | kind: `1` the phone's state (phone to robot), `2` the robot's answer (robot to phone) |
| 6-7 | N, the body's length in bytes, unsigned 16-bit little-endian, at most 1024 |
| 8 to 8+N-1 | the body: one JSON object, UTF-8 |
| 8+N to 8+N+3 | CRC-32 (IEEE, as zlib's `crc32`) of bytes 0 to 8+N-1, unsigned 32-bit little-endian |

A receiver checks magic, version, length, CRC and that the body is a JSON
object. A frame that fails is **dropped and counted**; the receiver then looks
for the next `MBPL` in the stream. A frame of another version is dropped and
counted too. Unknown keys in a body are ignored. An unknown kind is skipped.

### Kind 1: the phone's state (phone to robot)

Sent **5 to 10 times a second, every 100 to 200 ms, also when nothing
changed**. The frame is the heartbeat: the robot side judges silence by its
own clock. Every field has a "not known"; send it rather than leave a frame
out.

| Key | Value | Not known |
|---|---|---|
| `seq` | integer, +1 per frame, from 0 when the app starts, 0 to 2^32-1 | (required: a frame without a valid `seq` is dropped and counted) |
| `clock` | the phone's monotonic clock in seconds (`ProcessInfo.systemUptime`) when the frame is sent. For logs only | `null` |
| `interview` | `"none"` no interview now, `"running"` the phone interviews a person now, `"ended"` the last interview has ended | `"unknown"` |
| `reason` | with `"ended"` only: `"done"` (all questions asked), `"no_answer"` (the person did not answer), `"person_left"`, `"operator"` (the operator ended it), `"error"` | `"unknown"` |
| `since` | seconds since `interview` last changed (it started, or it ended): "when" | `null` |
| `ahead` | metres along the floor to the nearest thing in the corridor ahead (the 9 sectors' corridor), 2 decimals | `"unknown"` |
|  | or `"clear"`: nothing in the corridor as far as it is seen |  |
| `person` | `true`: the nearest thing ahead is a person; `false`: it is not | `null` |
| `ahead_age` | seconds from the depth frame that `ahead` comes from to the sending | `null` |

Rules for the app:

- Send `"running"` in every frame while the interview runs. The robot holds
  only on a `"running"` heard in the last 2 s.
- Send `"ended"` (with a reason) for as long as no new interview starts. The
  robot reads "ended" or "none" as the end of the hold.
- `ahead` is `"unknown"` when the depth is older than 0.5 s, when there is no
  reading, or when tracking is lost. **`"unknown"` is not `"clear"`.**
- An `ahead` number without an `ahead_age` number counts as not known on the robot.
- The app accepts one connection at a time. A new connection replaces the old
  one (after a pull the old one may be half dead).
- No robot answer for 3 s: the app closes the connection and listens again.

Example, 116 bytes (a running interview, a person 1.27 m ahead):

```
4d42504c 01 01 6800 {"seq":42,"clock":812.25,"interview":"running","since":31.5,"ahead":1.27,"person":true,"ahead_age":0.08} 60431a1c
```

(header `4d42504c 01 01 6800`, then the 104 body bytes as written, then the CRC
bytes `60 43 1a 1c`.)

### Kind 2: the robot's answer (robot to phone)

The bridge sends it twice a second, at once after the first good frame, and
at once when the watchdog's state changes.

| Key | Value |
|---|---|
| `seq` | the newest phone `seq` the bridge heard; `null` before the first |
| `heard` | good frames from the phone in the last second |
| `bad` | frames dropped since the bridge started |
| `watchdog` | `"hears"`: the watchdog answered in the last 1.5 s; `"silent"` |
| `state` | the watchdog's state: `"drive"`, `"back"`, `"wait"`, `"probe"`, `"listen"`, `"hold"`; `"unknown"` when the watchdog is silent |
| `leg` | the leg of the walk back in `back`, `listen`, `hold` (0: before the first leg) |

What the app can show: "robot hears the phone: N/s" while answers come with
`heard` above 0, and the robot's state. `"back"` with `leg` 0 means: the
laptop link is lost, the robot stood still, and it walks back after the
watchdog's pause (`--pause-ms`, 4 s by default) unless an interview runs. That is the moment for the app to start its interview when a
person is there (the interview logic is the app's).

The app does so (phone/README.md, "Interview without connection"): with its
switch "Talk to the person when the link is lost" on, it starts the interview
when this answer says `back` with leg 0 and the laptop's acks stopped for
1.5 s, or when the acks stopped for 10 s (both ASSUMED). It sends `running`
from the first line it says, in every frame, then `ended` with `done`,
`no_answer` or `operator` (the medic came back, or Stop on the phone). It
never sends `person_left`. It sends `error` when its ears cannot start at all (no permission, no speech model on the phone).

```
4d42504c 01 02 4700 {"seq":42,"heard":10,"bad":0,"watchdog":"hears","state":"hold","leg":0} de4d46b5
```

## Bridge to watchdog, on the robot's inner network

The bridge sends one UDP datagram per good phone frame to the watchdog's
`--phone-link` address, **port 43991** on the motion computer's inner address
(not medbot's port 43990, and not forwarded from Tailscale by
`medbot-remote-fw.sh`). A port of its own means a phone datagram never counts
as medbot, never brings "the link" back, and never takes medbot's place as the
one client. Little-endian, 26 bytes:

| Field | Type | Values |
|---|---|---|
| magic | 8 bytes | `MBWDphon` |
| version | u8 | 1 |
| interview | u8 | 0 not known, 1 none, 2 running, 3 ended |
| reason | u8 | 0 not known or no end, 1 done, 2 no_answer, 3 person_left, 4 operator, 5 error |
| person | u8 | 0 not known, 1 no, 2 yes |
| ahead | f32 | metres; NaN not known; +inf clear |
| ahead's age | u16 | ms; 65535 not known |
| interview's age | u32 | ms (`since`); 2^32-1 not known |
| seq | u32 | the phone's seq |

The watchdog answers each one to its sender: `MBWDpack`, version (u8, 1), its
state (u16, the leg in the high byte, as in medbot's ack) and the phone
datagrams it heard (u32). `--phone-from` makes it take phone datagrams from the
Jetson's address only.

## What the watchdog does with it (`--phone-link`, off by default)

Without `--phone-link` the watchdog is as before: the phone port is not
opened, and every existing test runs unchanged. `--phone-link` needs
`--walk-back`: it only holds or stops the walk back.

- **The stop on a lost link is not delayed.** Nothing here touches it.
- **HOLD.** The walk back would start (the pause is over, a listen
  ends, or the next step of a leg is due), and the phone said "interview
  running" in the last 2 s: the robot stays (a stop first, when it was in a
  leg). The ack says `hold` (state 5, the leg in the high byte). The hold
  ends at the first of:
  - the phone says "ended" or "none";
  - no "interview running" for `--phone-silent-s` (10 s): the phone is
    silent, or says "unknown";
  - `--interview-max-s` (600 s, **ASSUMED**) of holding in this lost link.

  Then the robot **always** waits for the person's answer (`wait`), with the
  link back or not. **No walk back after a hold**, not even the rest of a leg:
  the hold can end up to 600 s later, and the walk back is blind behind the
  robot. With the link back, the page asks ("Stay in teleop" or "Look for
  connection"). Without it, the robot stands until the link is back.
  (Before 2026-11-29 the walk back went on after a hold; a watchdog of that
  version is still understood by medbot.)
- **The link comes back during a hold.** The robot still stays, and the ack
  still says `hold`: the page shows "stays with the person: interview". The
  person on the page can drive again ("Drive now", the `MBWDresu` answer): the
  hold ends and medbot drives. The driving keys alone do nothing.
- **BLOCK.** While the watchdog walks the robot by itself (a leg of the walk
  back, a "look for connection"), and the next step goes **forward**, a fresh
  report of something nearer than `--phone-stop-m` (0.6 m) ahead ends it:
  - in a leg: a stop, then a listen (5 s); at the end of the listen, still
    something there: one more listen; else the next leg;
  - in a look: a stop; the look ends as when its time is up (link heard:
    driving; link lost in the look: the walk back).

  Fresh: it arrived in the last 0.5 s and its depth is at most 0.5 s old.
  **A stale or missing report changes nothing in this version**: the walk back
  goes over floor the robot walked in the last `--record-s` (4 s by default).
- **The phone never starts a movement and never cancels a stop.** Its
  datagrams send nothing to the controller, change no state by themselves,
  and do not count as medbot. A hold ends in `wait`, where nothing moves
  until the person answers. Tested (`onboard/test_watchdog.py`,
  `PhoneNeverStartsTest`, `HoldTest.test_after_a_hold_the_phone_starts_nothing`).

## What the phone can and cannot see, state by state

The phone looks **forward**: its corridor is straight ahead of the robot,
0.6 m wide, 0.10 to 0.80 m above the floor, to about 5 m (`phone/README.md`,
"front"). It sees nothing behind or beside the robot.

| State | What the robot does | What the phone protects |
|---|---|---|
| drive | the operator drives | nothing here: the watchdog does not use `ahead` when the operator drives (the laptop shows the camera and `front`) |
| back, leg 0 (the pause), listen, wait, hold | stands | nothing to protect |
| back, a leg | walks the record backwards, newest part first | **Almost nothing in a normal walk back.** The robot walked out forwards, so it walks back **backwards**: the phone looks the other way. Only a part of the record that was walked backwards comes back forwards; there a thing ahead ends the leg. Turns: the corridor turns with the robot, but the body's corners sweep where the phone does not look. Sideways steps: not seen. |
| probe forward | walks forward (0.3 m/s at most) | **Yes**: a thing nearer than 0.6 m in the corridor ends the look. |
| probe back or sideways | walks back or sideways | **No.** |

What no state protects against, phone or not: glass, mirrors and very dark
surfaces (no LiDAR return), a step down or a hole, things thinner than the
corridor's 1 % share of pixels, smoke (not tried), anything outside the
corridor. And a report that is late or missing: the robot then walks as
without the phone. The walk back's real protection is still that it goes over
floor the robot walked in the last `--record-s` (4 s by default), slowly, in legs.

## Seen on the bench (2026-11-28, a laptop, 127.0.0.1 only)

`scripts/fake-robot.py` as the motion controller, the real watchdog
(`--walk-back --phone-link`), the bridge (`--phone tcp:...`), the stand-in phone
and medbot, each a process of its own (ports 43996 to 43998, 8310, 8320). The
link was cut by killing medbot (`kill -9`) or freezing it (`SIGSTOP`, then
`SIGCONT` brings it back). Driven from medbot's drive socket at 0.3 m/s.

| Run | Seen |
|---|---|
| Cut while "interview running" | the stop 0.41 s after the cut, as without the phone; "hold" on the phone 2.5 s after the cut (after the 2 s pause); no walk back for 6 s; the walk back 0.05 s after "ended" (**old behaviour**; since 2026-11-29: `wait` on the phone within 3 s of "ended", and no step back) |
| The phone silent in the hold | the walk back 10.04 s after the phone went silent (**old**; now the hold ends in `wait` 9.5-11.5 s after, no step back) |
| "running" for ever, `--interview-max-s 5` | the walk back 4.99 s after the hold began (**old**; now `wait` 3.5-5 s after the hold began with `--interview-max-s 4`, no step back) |
| A look forward, then "ahead 0.4" | the stop 0.08 s later, no step forward after it, medbot drives again (the link held) |
| Backed out 3 s (the walk back goes forward), "ahead 0.4" | no step forward for 6 s; "clear": the next leg at the end of the listen (`--listen-s 2`); "ahead 0.3" in that leg: the stop 0.15 s later |
| The link back during a hold | medbot's status says `hold`, leg 0; "ended": `wait`; no step back at all |

The first five are also tests: `tests/test_phone_link.py`. The "now" parts
of the first three rows are what those tests check (2026-11-29, all passed);
the rest of the table is from the 2026-11-28 runs. The watchdog's own:
`HoldTest`, `BlockTest`, `PhoneNeverStartsTest` and `PhoneOffTest` in
`onboard/test_watchdog.py` (standard library, also on the robot's Python).
The bridge: `tests/test_phone_bridge.py`.

## Assumed, and not done

- ASSUMED: `--interview-max-s` 600 s (no interview has been timed).
- ASSUMED: 0.6 m to stop (`--phone-stop-m`), 0.5 s for "fresh", 2 s for
  "running". Not tried on the robot: at 0.3 m/s the robot needs some
  centimetres to stand; how many is not measured.
- The app's side is built and tested on the laptop only
  (`tests/test_phone_robot_link_app.py`: the real bridge against the app's
  Swift server over TCP). The bridge's usbmuxd client was tested against a
  stand-in usbmuxd written from usbmuxd's source, not against the real one. No
  cable, no phone, no Jetson was used. The app's `interview` comes from its
  interview without connection (in the app; not run with a person); `person` is always null.
- Not done: authentication. Anyone who can send to port 43991 on the inner
  network can make the robot hold (at most `--interview-max-s`) or end a leg.
  Bind `--phone-link` to the inner address and use `--phone-from`.
- Not done: the person flag changes nothing on the robot; it is passed on and
  logged.

## The interview that uses the link (2026-11-29: in the app, not run with a person)

The app's end of the link is `Net/PhoneLinkServer.swift`. It sends
`interview` "none" until the interview with no connection (issue #6) sets it
to "running" and "ended". That interview is in `phone/MedbotPhone/Offline/`
and the app runs it from the moment it opens:

| File | What |
|---|---|
| `Offline/OfflineInterview.swift` | the interview's rules, and when to start one: the robot's answer says `back`, leg 0, freshly, once for each lost link |
| `Offline/OfflineRoutine.swift` | ties them to the link through two hooks: `tell` (`AppModel.interviewNow.set`) and `robot` (the server's newest answer and its age). "running" is told before anything is said or heard; "ended" with its reason when it is over; then the find is saved |

Seen (`tests/test_phone_find.py`, all on 127.0.0.1): with the app's own
`PhoneLinkServer`, the real watchdog (`--walk-back --phone-link`), the real
bridge and medbot, the link cut by freezing medbot, the routine said
"running" 0.1 to 0.2 s after it saw `back`, leg 0 (three runs); the
watchdog held for the whole interview (12 s) and walked back 0.11 to
0.13 s after it ended. That was the watchdog before 2026-11-29; since then
the robot waits after a hold, and the same test checks that it waits and
takes no step back.

`person` is still `null`: nothing sees a person. So an interview starts at
every lost link when the switch **Talk to the person when the link is lost**
is on (`OfflineStart.Rule.everyLoss`), and by hand only when it is off
(`.byHand`); `.personSeen` waits for a detector. With no on-device speech
recognition, or no permission, the app starts none.

Not done: no run with the phone, the cable or the Jetson, and none with a
person. See `phone/README.md`.

## To set it up on the robot

For a person at the robot. One action per step.

Before you start: the new watchdog runs on the motion computer **with
`--walk-back`**, set up and checked with the numbered list in
`onboard/README.md` ("Put it on the robot"), its step 14 included.
`--phone-link` needs `--walk-back`. Do not switch on `--walk-back` and
`--phone-link` in the same restart: one change at a time.

1. Copy `onboard/phone_bridge.py` and `onboard/medbot-phone-bridge.service` to the Jetson.
2. On the Jetson: `sudo apt install usbmuxd libimobiledevice-utils`.
3. Unlock the phone. In Settings, switch **Personal Hotspot off**: with it on,
   the Jetson takes the phone's mobile data as its route and its own control
   link breaks (seen 2026-11-28). The app warns when it is on.
4. Plug the phone into the Jetson's USB port with its cable.
5. On the phone, tap **Trust**, then type the phone's passcode.
6. On the Jetson: `idevicepair validate`. It must say "SUCCESS".
7. Open the medbot app on the phone and keep it in front.
8. Restart the watchdog on the motion computer with the phone options added
   and nothing else changed. Follow steps 6 to 10 of the list in
   `onboard/README.md` (robot standing, stop the old process, ports free,
   start), with its `--walk-back` start line plus
   `--phone-link <its inner address>:43991 --phone-from <the Jetson's inner address>`.
   `--phone-from` takes an IPv4 address; the watchdog refuses a host name.
   Port 43991 must be free too: `ss -ulnp | grep 43991` prints nothing.
9. On the laptop: the medbot page shows "watchdog hears us" again.
10. Only now, on the Jetson: `python3 phone_bridge.py --watchdog <motion computer's inner address>:43991`.
    It must log "phone: connected" and "phone: first good frame". (Started
    before the watchdog listens, it logs "cannot send" for every frame.)
11. Look at the bridge's log: "watchdog: heard". The app shows "robot hears the phone".
12. Pull the cable for 5 s, then plug it in again. The bridge logs "connecting again", then "phone: connected".
13. To start the bridge at boot, follow the lines at the top of
    `medbot-phone-bridge.service`: the script to `/usr/local/lib/medbot/`, the
    watchdog's address to `/etc/default/medbot-phone-bridge`, the service on.

To take the phone link out again: stop the bridge (Ctrl-C, or
`sudo systemctl stop medbot-phone-bridge`), then restart the watchdog
without `--phone-link` and `--phone-from` (steps 6 to 10 of the list in
`onboard/README.md`).

If step 10 says "the phone refused port 47810": the app is not open or not in
front. If it says "no phone on the cable": check the cable and step 5. If
the bridge's own usbmuxd client fails: `sudo apt install libusbmuxd-tools`,
run `iproxy 47810 47810`, and start the bridge with `--phone tcp:127.0.0.1:47810`.

## Sources (read 2026-11-28)

- usbmuxd's source: `README.md` ("connect to any listening localhost socket
  on the device"; pair records in `/var/lib/lockdown`), `src/preflight.c` (the
  trust dialog is started by usbmuxd), `src/client.c` and `src/usbmuxd-proto.h`
  (`ListDevices`, `Connect`, `PortNumber` in network byte order, the 16-byte
  header), `udev/39-usbmuxd.rules.in` (started on plug-in, stopped on the last
  removal). github.com/libimobiledevice/usbmuxd.
- Ubuntu 24.04 packages: `libusbmuxd-tools` 2.0.2 (iproxy, man page
  `iproxy(1)`), `usbmuxd` 1.1.1.
- Apple: "Apple Platform Security", USB Restricted Mode (no new data
  connection after an hour locked; charging goes on). Apple support, Personal
  Hotspot (the carrier and the plan must allow it; "Trust This Computer?" for
  USB). TN2277 and Apple developer forum answers on sockets of suspended apps.
- Linux: `drivers/net/usb/ipheth.c` history (NCM support added in 2023);
  NVIDIA developer forum threads on iPhone tethering on Jetson Orin
  (`CONFIG_USB_IPHETH` may need a kernel rebuild).
