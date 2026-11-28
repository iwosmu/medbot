# On the robot: medbot's watchdog

`medbot_watchdog.py` runs on Cerber's motion computer (`192.168.2.1`, an RK3588 board). It stops the robot
when medbot goes silent while the robot walks (issue #2). Standard library
only, Python 3.6 or newer.

Status: **runs on Cerber when started by hand; not installed (it does not start at boot).**
Seen on the real robot (2026-11-28, on the motion computer, a person at the pad): after a staged
cut the robot stood still about 0.4 s later; in a range walk it stopped the robot within 0.5 s on
each of 9 real link breaks (issue #2, PR #23). The rest of this file is tests or simulation only
unless a line says otherwise.

```
laptop: medbot ──UDP 43990──► robot computer: watchdog ──UDP 43893──► motion controller
              ◄──── ack ─────┘   (stop after 500 ms of silence while walking)
```

## What it does

- Passes on only known commands: the three velocities, heartbeat, auto and
  manual mode, stand/sit. Drops the rest.
- Clamps speed: 0.6 m/s forward, 0.3 m/s sideways, 1.0 rad/s turning (options).
- Acks every datagram, so the medbot page shows "watchdog hears us" or
  "watchdog silent". Without it, medbot cannot tell whether UDP arrives.
- Stops the robot (3 zeros, then manual mode) when the robot walks and
  no velocity comes from medbot for 500 ms. Pings and dropped datagrams do
  not count. One stop, not a stream.
- Never sends stand/sit by itself, and drops medbot's while the robot walks.
- One client at a time.

## Walking back after a lost link (`--walk-back`, issue #11)

Off unless the watchdog is started with `--walk-back`. Without it, everything
above is all it does.

- It remembers the last 10 s of movement (`--record-s`), one sample every 0.1 s.
  After the robot has stood for 5 s and still hears medbot, the record starts
  again from nothing: the link works there, so there is no way back past that
  place, and someone may have moved the robot with the vendor's pad meanwhile.
- The link is lost while walking: the stop, as above. Then 2 s more of
  silence (`--pause-ms`). If medbot comes back in that time, driving goes on.
- Still silent: it walks back the way the robot came, along the record's
  path, newest part first. **Slowly**: at most 0.15 m/s of ground
  (`--back-mps`) and 0.5 rad/s of turn (`--back-yaw`). It keeps the path's
  shape, not its speeds, so the walk back takes longer than the walk out.
- **In legs, with a listen**: it walks about 1 m (`--leg-m`), stands 5 s
  (`--listen-s`) and listens for the link, then walks the next leg, until the
  record is used up. Then it waits, as below.
- It stops **as soon as the link is back**, in a leg or in a listen: medbot
  heard 3 times within 1 s (the datagrams count across a leg and its listen).
  Then it waits for the person's answer. 10 s of record is the most it ever
  walks back.
- **Never farther than the robot came.** On Cerber (2026-11-28, a staged cut
  over Tailscale) the old walk back went 3.34 m after 2.47 m forward. Two
  causes, two fixes:
  - Backwards the robot covers more ground than forwards for the same
    command: 1.14 times as much in that walk back, 1.20 in teleop, both at
    0.3 m/s. The watchdog divides every backward command by `--back-gain`
    1.25, above both, so it errs short. One dog, one floor, one day, one
    speed: the gain at 0.15 m/s is not measured.
  - The record held what medbot asked, also when the robot did not walk it:
    the 0.5 s of silence before each of the watchdog's own stops, and full
    speed at once after each start from standing. Now the record holds what
    the robot can have walked: its speed follows the command with a lag of
    0.3 s (`--ramp-ms`, seen 0.25-0.3 s in the odometry), and a velocity
    counts only 0.25 s after it arrived (`--fresh-ms`). Backwards it counts
    with the gain. Replayed through this model, the commands of the run on
    Cerber give a record of 2.41 m (the old one: 3.00 m; the robot walked
    2.47 m), so the walk back would be 2.20-2.31 m.
  - With the robot's leg odometry (`--odom-link`, below) the walk back steers
    to the measured path instead and ends where the record began, whatever
    the gain. Without it the walk back is open loop: it errs short, and on a
    curve it can end up to a few tens of cm to the side.
- "Look for connection" walks at 0.3 m/s at most, whatever medbot asks:
  medbot's own cap for a look. The 0.6 m/s limit stays for medbot's own
  commands.
- The old walk back (0.3 m/s, one go, the record as asked) is still there:
  `--back-mps 0.3 --back-yaw 1 --back-gain 1 --leg-m 0 --ramp-ms 0 --fresh-ms 100000`.
- medbot pings every 50 ms while the watchdog is silent, walks the robot back
  or listens (every 200 ms otherwise), so the watchdog sees a returning link within about
  0.1 s: a hiccup of up to about 2 s while walking does not start a walk back.
- Then it waits for the person's answer and drops all driving until it
  comes. A key that is still held cannot send the robot back out.
  - "Stay in teleop": driving goes on.
  - "Look for connection": it walks in the direction the person chose, for
    the time they chose (at most `--probe-max-s`, 10 s). Link found: driving
    goes on. No link at the end: it walks the same way back and waits again.
- A velocity or a mode frame from medbot ends a "look for connection" at once.
  From the page that is STOP or Space: medbot refuses the driving keys while
  the watchdog looks. A stand/sit ends the look too and is not passed on.
  None of this reaches a robot that is outside the coverage: there the look
  ends by time, or when the link is found.
- Every ack tells medbot which of these the watchdog is doing, and in a walk
  back which leg. The page says "walking back, leg 2" or "listening for the
  link after leg 1"; the events carry `"leg"`.

The watchdog cannot tell a dead spot from a dead laptop. With `--walk-back`
a crashed laptop also makes the robot walk back: its last 10 s of record.
Driven at 0.3 m/s that is about 3 m: 20 s of walking in 3 legs, with 2
listens of 5 s.

## The phone on the robot (`--phone-link`, with `--walk-back`)

Off unless the watchdog is started with `--phone-link HOST:PORT`. Without it
the phone port is not opened, and the watchdog sends the same bytes as
before (`PhoneOffTest` in `test_watchdog.py`). The contract, the transport
and the setup steps are in `docs/phone-robot-link.md`.

```
phone (app, TCP 47810) ◄── USB cable, usbmuxd ──► Jetson: phone_bridge.py ──UDP 43991──► watchdog --phone-link
```

- `phone_bridge.py` runs on the Jetson. It reads the phone over the cable
  (usbmuxd; or any TCP stream with `--phone tcp:HOST:PORT`), passes each good
  frame on as one datagram (`MBWDphon`, port 43991, its own port: never
  medbot's), answers the phone, connects again by itself, and logs counts.
  `medbot-phone-bridge.service` starts it at boot; **not installed**.
- **Hold.** The link is lost, the walk back would start, and the phone said
  "interview running" in the last 2 s: the robot stays. The ack says `hold`
  (state 5); the page says "stays with the person: interview", also when the
  link is back, and offers "Drive now". The hold ends when the phone says
  "ended" or "none", after 10 s without "running" (`--phone-silent-s`), or
  after 600 s of holds in one lost link (`--interview-max-s`, ASSUMED). Then
  the walk back goes on, or, with the link back, the person answers.
- **Something ahead.** While the watchdog walks the robot by itself and the
  next step goes forward, a fresh report of something nearer than 0.6 m
  (`--phone-stop-m`) ends the leg (then a listen) or the look. **The phone
  looks forward and a normal walk back goes backwards: there it protects
  nothing.** A stale or missing report changes nothing.
- The stop on a lost link is never delayed. Nothing from the phone starts a
  movement or cancels a stop: it only holds or stops.
- `--phone-from <the Jetson>` takes phone datagrams from that host only. Bind
  `--phone-link` to the inner network's address, not to `0.0.0.0`.

Try it on the laptop (own ports):

```bash
uv run scripts/fake-robot.py --port 43998 --no-camera                                   # the controller
python3 onboard/medbot_watchdog.py --listen 127.0.0.1:43996 --controller 127.0.0.1:43998 --walk-back --phone-link 127.0.0.1:43997
uv run scripts/fake-phone-link.py --listen 127.0.0.1:8310                               # type: running, ended, ahead 0.4, silent ...
python3 onboard/phone_bridge.py --phone tcp:127.0.0.1:8310 --watchdog 127.0.0.1:43997
uv run medbot --host 127.0.0.1 --relay 127.0.0.1:43996 --port 8320 --no-video
```

Tests: `python3 -m unittest onboard/test_watchdog.py` (`HoldTest`, `BlockTest`,
`PhoneNeverStartsTest`, `PhoneOffTest`), `uv run pytest tests/test_phone_bridge.py
tests/test_phone_link.py` (the last one runs all five programs as processes).

## The robot's leg odometry (`--odom-link`, with `--walk-back`)

Off unless the watchdog is started with `--odom-link`. Without it the odometry
port is not opened and the watchdog does exactly what it did before.

```
Jetson: /leg_odom2 (+ /imu/data) ──ROS 2──► odom_bridge.py ──UDP 43992──► motion computer: watchdog --odom-link
```

Why: on Cerber (2026-11-28) the walk back went 3.34 m after 2.47 m forward. The
watchdog replays the velocities it was asked for, and backwards the robot covers
more ground than asked; `--back-gain 1.25` is a patch for one robot, one floor,
one speed. The robot measures its own movement: `/leg_odom2` (odom → base_link,
about 80 a second) on the Jetson, not on the motion computer, which has no ROS.

- `odom_bridge.py` runs on the Jetson, in the robot's ROS 2 environment. It
  only subscribes (`/leg_odom2`, `/imu/data`), publishes nothing, and sends the
  pose to the watchdog 25 times a second (`--rate`), only when the odometry sent
  something new: 56 bytes, magic `MBWDodom`, version 1, flags, seq, the
  odometry's stamp, x, y, z, yaw (the odom frame; m and rad). `--yaw imu` sends
  the IMU's yaw turned into the odom frame instead of the odometry's own. It
  logs counts, the age of the newest stamp and any jump every 10 s.
  `medbot-odom-bridge.service` runs it in the robot's ROS container at boot:
  **not installed**.
- **The record.** With fresh odometry, every step of the record also stores the
  pose where the step ended (the path, in step with the record: it ages, rests
  and empties with it).
- **The walk back by odometry.** When the link is lost and the path covers the
  whole record, the watchdog steers back along the measured path: to a point of
  the path 25 cm back, turning to the heading the path had there, at most
  `--back-mps` of measured ground, slower near the end, and it stops where the
  record began (2 cm, or as soon as it is past it). Still in legs of `--leg-m`
  measured ground, with the listens, the holds and "something ahead" as before.
  `--back-gain` is not used: the gain is measured as it walks (the log says
  "it walked 1.18 times what it was asked"). Until it is measured, the first
  second of the first leg can be that much faster than `--back-mps`.
- **Fallback, exactly the old walk back.** Odometry older than 300 ms
  (`--odom-stale-ms`, ASSUMED), silent for over 1 s, jumping (more than 0.2 m
  plus 1 m/s, or 0.5 rad plus 2 rad/s, between two readings, ASSUMED) or
  restarted (its seq goes back) while the record was made: the walk back is the
  velocity record's, with `--back-gain`. The same in the middle of a walk back:
  the rest goes by the velocity record. No progress by odometry for 6 s in a
  leg (a wall, a stuck robot): the walk back ends there and waits.
- **Dropped record.** medbot's stand/sit passed on to the robot, or the body
  lower than where the record began by `--odom-lie-m` (0.15 m, ASSUMED; z from
  `/leg_odom2`): the robot lay down or got up, the record (both) is dropped.
- The log says which way each walk back went: "the walk back by odometry: ..."
  or "the walk back by the velocity record: the odometry is stale (0.42 s old)".
- `--odom-from <the Jetson>` takes odometry from that host only. Bind
  `--odom-link` to the inner network's address, not to `0.0.0.0`; nothing
  forwards this port from Tailscale.

Run it (not done yet: nothing of this has run on Cerber):

```sh
# Jetson, in the robot's ROS 2 environment (as for jetson_odom_reader.py below):
python3 -u odom_bridge.py --watchdog <motion computer inner address>:43992
# motion computer:
python3 medbot_watchdog.py --controller 127.0.0.1:43893 --walk-back \
    --odom-link <motion computer inner address>:43992 --odom-from <jetson inner address>
```

The bridge can run from the laptop as the reader does, without copying anything:
`ssh ... "docker exec -i ... bash -c '. ...setup.bash; exec python3 -u - --watchdog <motion computer>:43992'" < onboard/odom_bridge.py`.

**To check on Cerber before the walk back by odometry is trusted** (a person
runs it, the robot on a stand first, a person at the pad):

1. The bridge's log: about 80 odometry messages a second, 25 datagrams a second,
   the newest stamp a few tens of ms old on the Jetson's clock (the topic's own
   latency; the inner network adds a little). The watchdog logs "the odometry
   is heard". That latency decides whether 300 ms is right for
   `--odom-stale-ms`.
2. **The scale while walking.** Walk 3 m forward and 3 m back over a taped
   line, measure with a tape: is `/leg_odom2`'s distance the true one, forwards
   and backwards, at 0.15 and 0.3 m/s? The walk back ends where the odometry
   says the start is: its error is the walk back's error.
3. **The yaw.** Turn 360 degrees on the spot: does `/leg_odom2`'s yaw come back
   to the start? And `/imu/data`'s? Pick `--yaw` from that.
4. **The frame at stand-up.** Sit the robot down and stand it up, power it up:
   does `/leg_odom2` reset to 0 (the bridge logs a jump), and what does its z do
   when the robot lies down? This decides `--odom-lie-m` and whether the jump
   check catches the reset.
5. Then B6/B7 of the plan with `--odom-link`: the walk back must end at the tape
   mark, also on a curve; the log must say "by odometry". Pull the bridge in the
   middle of a walk back: the log must say "goes on by the velocity record".

In simulation: `uv run scripts/walk-back-odom.py` (the watchdog against a
robot that walks farther backwards than asked, by the velocity record and by
odometry), `uv run scripts/fake-robot.py --floor --odom --back-gain 1.35`
(the floor page, from the medbot page), and the panel's link-loss card with
"By leg odometry".

## Try it on the laptop

```bash
uv run scripts/fake-robot.py                                              # the controller
python3 onboard/medbot_watchdog.py --listen 127.0.0.1:43990 --controller 127.0.0.1:43893
uv run medbot --host 127.0.0.1 --relay 127.0.0.1:43990 --camera rtsp://127.0.0.1:8554/fake
```

Tests: `python3 -m unittest onboard/test_watchdog.py` (also on the robot), and
`uv run pytest tests/test_watchdog.py`. The second one kills medbot with
`kill -9` while walking and checks that the watchdog's stop arrives, and with
`--walk-back` that the stop comes first and the walk back after the pause.

## Put it on the robot (not done yet)

Found on the robot, 2026-11-28 (read only; details in issue #10):

1. `192.168.2.1` is the motion computer itself. The vendor's controller
   (`jy_exe`) runs on it and listens on UDP 43893 on every interface. So
   the watchdog sends to `127.0.0.1:43893`. `192.168.1.120` does not exist
   on this robot.
2. Python 3.8.10 and systemd 245 are there. The login is the vendor's (ask
   the robot's owner). A unit that starts at boot needs `sudo`.
3. Not solved: a sender on the robot's wifi can still reach port 43893
   directly and go around the watchdog. Closing that needs a firewall rule.
4. The controller runs the gait on this machine. Keep the watchdog light,
   and check on the stand that the robot walks the same with it running.

Then:

1. Copy the file: `scp onboard/medbot_watchdog.py <user>@192.168.2.1:~/`
2. Run it by hand first: `python3 ~/medbot_watchdog.py --controller 127.0.0.1:43893`
3. On the laptop: `uv run medbot --relay 192.168.2.1:43990`. The page must show "watchdog hears us".
4. Robot on a stand: `uv run scripts/silence-test.py --relay 192.168.2.1:43990`. The legs must stop about 0.5 s after "SILENT NOW".
5. Only then start it at boot (a systemd unit). Leave the vendor's services alone.

# On the robot's Jetson: the odometry reader

`jetson_odom_reader.py` runs on the robot's second computer (the Jetson,
reached by SSH through the motion computer). It reads the robot's odometry
for medbot `--robot-odom` (docs/position.md).

- **It only subscribes**: `/leg_odom2`, `/imu/data` and
  `/us_publisher/ultrasound_distance`. It publishes nothing, calls no
  service, writes no file.
- **It installs nothing.** It runs from stdin with the Python and ROS 2 of
  a container that is already there. Nothing stays on the Jetson.
- **It exits by itself**: after `--seconds` (default 1200), and at once when
  nobody reads its output (the SSH pipe closed).
- It prints one JSON line 10 times a second (`--rate`). Keys of a topic that
  has sent nothing yet are left out.

Run it from the laptop. Put the command in a script that stays on your
laptop, for example `nav-local/odom.sh` (`nav-local/` is not in git), with
your own logins and addresses:

```sh
ssh -J <user>@<motion computer> <user>@<jetson> \
  "docker exec -i -e ROS_DOMAIN_ID=42 cerber-telemetry-bridge bash -c '. /opt/cerber_bridge/install/setup.bash; . /opt/cerber_receiver/install/setup.bash; exec timeout 1300 python3 -u - --seconds 1200'" \
  < onboard/jetson_odom_reader.py
```

If the motion computer does not allow `-J`, SSH to it and run the second
`ssh` from there. The container name, the domain id and the two setup files
are what worked on 2026-11-28 (issue #10). The outer `timeout` is the limit
that was proven on the robot; `--seconds` stops it from inside.

Then `sh nav-local/odom.sh | uv run medbot --robot-odom -`, or
`uv run medbot --robot-odom "cmd:sh nav-local/odom.sh"` (medbot stops it when
it stops).

Status: the same code ran on 2026-11-28 with the time limit outside it
(`timeout 1200`). **This file as it is has not run on the robot.** Tests:
`uv run pytest tests/test_jetson_odom_reader.py` drives it with a stand-in
rclpy.

# On the motion computer: the camera stream stays up

The vendor's `rtsp_stream/push_video.sh` sends the USB camera to the RTSP
server on port 8554. It runs once at boot. The USB camera drops for a moment
when the robot starts and when it stands up; the sender then dies and nothing
starts it again, so medbot shows no picture (seen three times on 2026-11-28).

`medbot-camera.service` runs the same pipeline in a loop: when the sender
ends, it starts again after 2 s. While the vendor's own sender still holds the
camera, the loop's attempt fails and waits; it takes over when that one dies.
It needs root, as the vendor's script does (the hardware encoder).

Install, on the motion computer:

```sh
sudo cp medbot-camera.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now medbot-camera.service
```

Remove:

```sh
sudo systemctl disable --now medbot-camera.service
sudo rm /etc/systemd/system/medbot-camera.service
sudo systemctl daemon-reload
```

It changes nothing else on the robot and leaves the vendor's files alone.

Status: the same loop was run by hand three times on 2026-11-28 and brought
the picture back each time. **The service is installed and enabled on the
robot** (2026-11-28, second try; the first one ended when the battery died):
`systemctl is-enabled` and `is-active` say yes, and the stream was read
after it (H.264, 1280 x 720). It was also there after the robot's next start.
