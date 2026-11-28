# On the robot: medbot's watchdog

`medbot_watchdog.py` runs on the computer on top of Cerber. It stops the robot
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
  nothing comes from medbot for 500 ms. One stop, not a stream.
- Never sends stand/sit by itself.
- One client at a time.

## Walking back after a lost link (`--walk-back`, issue #11)

Off unless the watchdog is started with `--walk-back`. Without it, everything
above is all it does.

- It remembers the last 10 s of movement (`--record-s`), one sample every 0.1 s.
- The link is lost while walking: the stop, as above. Then 2 s more of
  silence (`--pause-ms`). If medbot comes back in that time, driving goes on.
- Still silent: it walks back the way the robot came, the record backwards
  with every sign flipped. It stops **as soon as the link is back**: medbot
  heard 3 times within 1 s. If the link never returns, it stops when the
  record is used up. So 10 s is the most it ever walks back.
- Then it waits for the person's answer and drops all driving until it
  comes. A key that is still held cannot send the robot back out.
  - "Stay in teleop": driving goes on.
  - "Look for connection": it walks in the direction the person chose, for
    the time they chose (at most `--probe-max-s`, 10 s). Link found: driving
    goes on. No link at the end: it walks the same way back and waits again.
- A command from the person ends a "look for connection" at once.
- Every ack tells medbot which of these the watchdog is doing.

The watchdog cannot tell a dead spot from a dead laptop. With `--walk-back`
a crashed laptop also makes the robot walk back, for up to 10 s.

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

Not known yet, find out first (read only):

1. Which machine `192.168.2.1` is, and the login (ask the robot's owner; do not guess).
2. How port 43893 on `192.168.2.1` reaches the controller. Run there:
   `ip addr`, `ip route`, `ss -ulnp`, `sudo iptables -t nat -L -n`.
   The controller is `192.168.1.120` on the robot's internal network
   (the vendor's documents); check that the robot computer reaches it.
3. `python3 --version`, and whether systemd runs.

Then:

1. Copy the file: `scp onboard/medbot_watchdog.py <user>@192.168.2.1:~/`
2. Run it by hand first: `python3 ~/medbot_watchdog.py --controller 192.168.1.120:43893`
3. On the laptop: `uv run medbot --relay 192.168.2.1:43990`. The page must show "watchdog hears us".
4. Robot on a stand: `uv run scripts/silence-test.py --relay 192.168.2.1:43990`. The legs must stop about 0.5 s after "SILENT NOW".
5. Only then start it at boot (a systemd unit). Leave the vendor's services alone.
