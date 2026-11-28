# On the robot: medbot's watchdog

`medbot_watchdog.py` runs on Cerber's motion computer (`192.168.2.1`, an RK3588 board). It stops the robot
when medbot goes silent while the robot walks (issue #2). Standard library
only, Python 3.6 or newer.

Status: **built and tested on the laptop, not yet installed on the robot.**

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

## Try it on the laptop

```bash
uv run scripts/fake-robot.py                                              # the controller
python3 onboard/medbot_watchdog.py --listen 127.0.0.1:43990 --controller 127.0.0.1:43893
uv run medbot --host 127.0.0.1 --relay 127.0.0.1:43990 --camera rtsp://127.0.0.1:8554/fake
```

Tests: `python3 -m unittest onboard/test_watchdog.py` (also on the robot), and
`uv run pytest tests/test_watchdog.py`. The second one kills medbot with
`kill -9` while walking and checks that the watchdog's stop arrives.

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
