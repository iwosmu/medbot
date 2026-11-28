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
- Still silent: it walks back the way the robot came, the record backwards
  with every sign flipped. It stops **as soon as the link is back**: medbot
  heard 3 times within 1 s. If the link never returns, it stops when the
  record is used up. So 10 s of record is the most it ever walks back.
- It walks by itself (back, or looking for connection) at 0.3 m/s at most,
  whatever medbot asks: medbot's own cap for a look. A part driven faster is
  walked back slower and for longer, over the same distance: at the 0.6 m/s
  limit, 10 s of record takes 20 s. The 0.6 m/s limit stays for medbot's own
  commands.
- medbot pings every 50 ms while the watchdog is silent or walks the robot back
  (every 200 ms otherwise), so the watchdog sees a returning link within about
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
- Every ack tells medbot which of these the watchdog is doing.

The watchdog cannot tell a dead spot from a dead laptop. With `--walk-back`
a crashed laptop also makes the robot walk back: its last 10 s of record,
for up to 20 s.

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
