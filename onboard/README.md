# On the robot: medbot's watchdog

`medbot_watchdog.py` runs on Cerber's motion computer (`192.168.2.1`, an RK3588 board). It stops the robot
when medbot goes silent while the robot walks (issue #2). Standard library
only, Python 3.6 or newer.

Status (2026-11-29): **runs on Cerber with the relay key**, as the user systemd unit
`medbot-watchdog.service` on the motion computer (the watchdog from `main`, f452dab). Its
ExecStart is `python3 -u medbot_watchdog.py --controller 127.0.0.1:43893 --key-file relay.key --allow-from 192.168.5.100`;
its log says "HMAC: on". The laptop's medbot runs with `MEDBOT_RELAY_KEY_FILE=~/.config/medbot/relay.key`.
The firewall rules on the motion computer start at boot (the unit `medbot-cerber-fw.service`,
since 2026-11-29; to be replaced by this repo's `medbot-robot-fw`); the Jetson's forward only from the laptop (below, "Close port 43893"). The watchdog's own start at boot is not checked: a user unit needs `loginctl enable-linger`.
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
- A stop that does not reach the controller in full (its socket fails) stays
  due. The watchdog sends the whole stop again every 100 ms until one goes
  out. Until then it passes no velocity and no stand/sit, walks nothing by
  itself, and its ack says "moving". A velocity that does not reach the
  controller is followed by a stop. On shutdown it tries the stop 3 times.
- Never sends stand/sit by itself, and drops medbot's while the robot walks.
- One client at a time. Only a datagram medbot can send (a known frame, a
  ping, an answer) holds the client's place. Junk gets no ack and holds
  nothing.

## Who may send (`--listen`, `--allow-from`, `--key-file`)

`--key-file` is required: without it the watchdog refuses to start. Only
`--insecure-no-key` starts it with no key, for a bench on loopback; it then
logs "HMAC: OFF". `--listen` and `--allow-from` are optional. On the robot,
use all three together.

- `--listen ADDRESS:43990` binds the watchdog to one address, not to
  `0.0.0.0`.
- `--allow-from A,B/NN` takes datagrams only from these IPv4 addresses or
  networks. Others get no ack and change nothing. Over the Tailscale relay
  (`onboard/remote/`) the Jetson masquerades medbot's datagrams, so the
  watchdog sees the Jetson's inner address (`192.168.5.100` on Cerber). Add
  the laptop's wifi address if medbot also sends over the robot's wifi. A
  source address can be spoofed on the wifi, so this is not authentication.
- `--key-file FILE` puts an HMAC on every datagram. medbot needs the
  same key: start it with `MEDBOT_RELAY_KEY_FILE=FILE` or
  `--relay-key-file FILE`. medbot with `--relay` and no key refuses to
  start, unless `--relay-insecure` (a bench). With a key, medbot takes no
  ack without a valid HMAC. Each datagram from
  medbot carries a counter that only goes up and the watchdog's nonce for
  this run, so a copied datagram is dropped. Each ack carries an HMAC and the
  counter it answers, so medbot drops a copied ack. A watchdog with a key
  drops every datagram without one; medbot without the key then shows
  "watchdog silent". So set the key on both sides in the same step.

Make a key once, and copy the same file to the laptop and the robot:

```bash
python3 -c "import secrets; print(secrets.token_hex(32))" > relay.key && chmod 600 relay.key
scp relay.key <robot>:medbot/relay.key
# on the robot (deploy step 10): python3 medbot_watchdog.py --controller 127.0.0.1:43893 --key-file relay.key --allow-from 192.168.5.100
# on the laptop: MEDBOT_RELAY_KEY_FILE=relay.key uv run medbot --relay <jetson>:43990
```

medbot's counter starts from the laptop's clock. If the laptop's clock goes
back between two runs of medbot, the watchdog drops medbot as a replay until
the watchdog restarts. Its log then shows no client.

## Walking back after a lost link (`--walk-back`, issue #11)

Off unless the watchdog is started with `--walk-back`. Without it, everything
above is all it does.

- It remembers the last 4 s of movement (`--record-s`; 10 s before
  2026-11-29), one sample every 0.1 s.
  After the robot has stood for 5 s and still hears medbot, the record starts
  again from nothing: the link works there, so there is no way back past that
  place, and someone may have moved the robot with the vendor's pad meanwhile.
- The link is lost while walking: the stop, as above. Then 4 s more of
  silence (`--pause-ms`; 2 s before 2026-11-29). If medbot comes back in
  that time, driving goes on.
- Still silent: it walks back the way the robot came, along the record's
  path, newest part first. **Slowly**: at most 0.15 m/s of ground
  (`--back-mps`) and 0.5 rad/s of turn (`--back-yaw`). It keeps the path's
  shape, not its speeds, so the walk back takes longer than the walk out.
- **In legs, with a listen**: it walks about 1 m (`--leg-m`), stands 5 s
  (`--listen-s`) and listens for the link, then walks the next leg, until the
  record is used up. Then it waits, as below.
- It stops **as soon as the link is back**, in a leg or in a listen: medbot
  heard 3 times within 1 s (the datagrams count across a leg and its listen).
  Then it waits for the person's answer. The record (4 s) is the most it
  ever walks back: 2.4 m of ground at most, after full stick.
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
  - What odometry on the robot would add (not built): the leg odometry is ROS
    on the Jetson, the watchdog runs on the motion computer. A small node on
    the Jetson could send the pose over UDP to the watchdog. The record could
    then hold poses, and the walk back could steer to them and stop at the
    record's start whatever the gain, the floor or a push does. It would also
    measure the gain on every run. Without it the walk back is open loop: it
    errs short, and on a curve it can end up to a few tens of cm to the side.
- "Look for connection" walks at 0.3 m/s at most, whatever medbot asks:
  medbot's own cap for a look. The 0.6 m/s limit stays for medbot's own
  commands.
- The old walk back (0.3 m/s, one go, the record as asked) is still there:
  `--back-mps 0.3 --back-yaw 1 --back-gain 1 --leg-m 0 --ramp-ms 0 --fresh-ms 100000`.
- medbot pings every 50 ms while the watchdog is silent, walks the robot back
  or listens (every 200 ms otherwise), so the watchdog sees a returning link within about
  0.1 s: a relay gap shorter than 4.3 s while walking does not start a walk
  back (2.3 s with the old 2 s pause).
- Then it waits for the person's answer and drops all driving until it
  comes. A key that is still held cannot send the robot back out.
  - "Stay in teleop": driving goes on.
  - "Look for connection": it walks in the direction the person chose, for
    the time they chose (at most `--probe-max-s`, 10 s, and never more than
    `--record-s`). Link found: driving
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
a crashed laptop also makes the robot walk back: its last 4 s of record.
Driven at 0.3 m/s that is about 1.1 m: about 7 s of walking in 2 legs, with a
listen of 5 s between them. Nothing looks behind the robot while it does:
see "Put it on the robot" for the values to use in a hall with people.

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
  after 600 s of holding in one lost link (`--interview-max-s`, ASSUMED).
  Then the robot waits for the person's answer, with the link back or not:
  **never a walk back after a hold** (since 2026-11-29). Nothing behind the
  robot was checked while it held.
- **Something ahead.** While the watchdog walks the robot by itself and the
  next step goes forward, a fresh report of something nearer than 0.6 m
  (`--phone-stop-m`) ends the leg (then a listen) or the look. **The phone
  looks forward and a normal walk back goes backwards: there it protects
  nothing.** A stale or missing report changes nothing.
- The stop on a lost link is never delayed. Nothing from the phone starts a
  movement or cancels a stop: it only holds or stops.
- `--phone-from <the Jetson's address>` takes phone datagrams from that IPv4
  address only. A host name is refused at start (it would never match). Bind
  `--phone-link` to the inner network's address, not to `0.0.0.0`.

Try it on the laptop (own ports):

```bash
uv run scripts/fake-robot.py --port 43998 --no-camera                                   # the controller
python3 onboard/medbot_watchdog.py --insecure-no-key --listen 127.0.0.1:43996 --controller 127.0.0.1:43998 --walk-back --phone-link 127.0.0.1:43997
uv run scripts/fake-phone-link.py --listen 127.0.0.1:8310                               # type: running, ended, ahead 0.4, silent ...
python3 onboard/phone_bridge.py --phone tcp:127.0.0.1:8310 --watchdog 127.0.0.1:43997
uv run medbot --relay-insecure --host 127.0.0.1 --relay 127.0.0.1:43996 --port 8320 --no-video
```

Tests: `python3 -m unittest onboard/test_watchdog.py` (`HoldTest`, `BlockTest`,
`PhoneNeverStartsTest`, `PhoneOffTest`), `uv run pytest tests/test_phone_bridge.py
tests/test_phone_link.py` (the last one runs all five programs as processes).

## Try it on the laptop

```bash
uv run scripts/fake-robot.py                                              # the controller
python3 onboard/medbot_watchdog.py --insecure-no-key --listen 127.0.0.1:43990 --controller 127.0.0.1:43893
uv run medbot --relay-insecure --host 127.0.0.1 --relay 127.0.0.1:43990 --camera rtsp://127.0.0.1:8554/fake
```

Tests: `python3 -m unittest onboard/test_watchdog.py` (also on the robot), and
`uv run pytest tests/test_watchdog.py`. The second one kills medbot with
`kill -9` while walking and checks that the watchdog's stop arrives, and with
`--walk-back` that the stop comes first and the walk back after the pause.

## Put it on the robot

What is on the robot (2026-11-28, read only; details in issue #10):

1. The motion computer runs the vendor's controller (`jy_exe`). It listens
   on UDP 43893 on every interface, so the watchdog sends to
   `127.0.0.1:43893`.
2. Python 3.8.10 and systemd 245 are there. The login is the vendor's (ask
   the robot's owner). A unit that starts at boot needs `sudo`.
3. Not solved on the robot: a sender on the robot's wifi can still reach
   port 43893 directly and go around the watchdog. Close it with a firewall
   rule on the motion computer (below, "Close port 43893"). No code in this
   repo can do it.
4. The controller runs the gait on this machine. Keep the watchdog light,
   and check on the stand that the robot walks the same with it running.
5. The watchdog runs there now as the user systemd unit
   `medbot-watchdog.service` (since 2026-11-29), with the ExecStart in
   "Status" above: `systemctl --user status medbot-watchdog.service` shows
   it. `relay.key` (mode 600) is in its working folder. Before the unit,
   it was started by hand (`scripts/watchdog-on-robot.sh start`), with its
   log in `~/medbot/watchdog.log`.

### Deploy: one list, in this order

A person at the vendor's pad for all of it. `<robot>` is the vendor's login
on the motion computer, as `ssh` takes it; `<robot address>` is its address.
Steps 3 to 13 are on the motion computer. One change per restart: the new
file runs **stop-only** first, and `--walk-back` comes later, in step 14.
With the systemd user unit (Cerber today), step 7 is
`systemctl --user stop medbot-watchdog.service` and step 10 is
`systemctl --user start medbot-watchdog.service`: its ExecStart already
has the key. Since this version the watchdog refuses to start without
`--key-file`, so keep `relay.key` next to it.

1. On the laptop, in the checkout you deploy:
   `python3 -m unittest onboard/test_watchdog.py`. It must end in "OK".
2. Copy the new files under a new folder, so nothing that runs changes:
   `ssh <robot> mkdir -p medbot/new`, then
   `scp onboard/medbot_watchdog.py onboard/test_watchdog.py <robot>:medbot/new/`.
   (A new folder, not a new file name: the tests import `medbot_watchdog`.)
3. Run the tests on the robot's own Python:
   `cd ~/medbot/new && nice -n 19 python3 -m unittest test_watchdog.py`.
   It must end in "OK". If not: stop here. Nothing has changed on the robot.
4. Keep a copy of what runs now:
   `cp -p ~/medbot/medbot_watchdog.py ~/medbot/medbot_watchdog.py.bak` and
   `cp -p ~/medbot/test_watchdog.py ~/medbot/test_watchdog.py.bak`.
5. Write down how the old one was started:
   `pgrep -af medbot_watchdog.py > ~/medbot/old-start-line.txt`. Look at the
   file: one line, with its options.
6. Make the robot stand still. Nobody drives: close the medbot page's driving
   tab or stop medbot on the laptop. The robot stands (or lies) and does not
   walk. From here to step 10 no watchdog guards the robot.
7. Stop the old watchdog: `pgrep -f medbot_watchdog.py` gives its process
   number; `kill <that number>` (SIGTERM: it stops the robot if it walks,
   then ends). Then `pgrep -af medbot_watchdog.py` must print nothing. From
   the laptop, `scripts/watchdog-on-robot.sh stop` does the same.
8. Check that the port is free: `ss -ulnp | grep 43990` must print nothing.
   If something still listens there, do not start a second watchdog: find
   out what it is first.
9. Put the new files in place: `cp ~/medbot/new/medbot_watchdog.py ~/medbot/new/test_watchdog.py ~/medbot/`.
10. Start it **stop-only** (no `--walk-back`):
    `cd ~/medbot && nohup python3 medbot_watchdog.py --controller 127.0.0.1:43893 --key-file relay.key --allow-from 192.168.5.100 >> watchdog.log 2>&1 < /dev/null &`.
    Then `pgrep -af medbot_watchdog.py` shows one process, and
    `tail -n 5 ~/medbot/watchdog.log` shows no error.
11. On the laptop: `MEDBOT_RELAY_KEY_FILE=~/.config/medbot/relay.key uv run medbot --relay <robot address>:43990`. The page
    must show "watchdog hears us".
12. The silence test, the robot on a stand with its legs free:
    `uv run scripts/silence-test.py --relay <robot address>:43990`. The legs
    must stop about 0.5 s after "SILENT NOW". If not: roll back (below).
13. Drive normally. Stop-only is done. Write the date and the commit into
    `docs/PLAN.md`.
14. **Later, as a separate step** (not in the same restart, and not before
    the first floor test below has a result): `--walk-back`. Do steps 6 to
    8, then step 10 with `--walk-back --record-s 4 --pause-ms 4000` added
    (the defaults, written out so the log shows them), then steps 11 and 12
    again. Change nothing else in that restart.

The walk back is **blind behind the robot**: nothing checks the floor it
walks back onto. So the defaults are small, and in a hall with people they
are the only values to use (or smaller): `--record-s 4` or `3`,
`--pause-ms 4000`.

| | `--record-s 10 --pause-ms 2000` (before 2026-11-29) | `--record-s 4 --pause-ms 4000` (the defaults now) | `--record-s 3` |
|---|---|---|---|
| Ground in the record after full stick (0.6 m/s), the most it walks back | 6.0 m (5.8 m after 10 s from standing) | 2.4 m (2.2 m after 4 s from standing) | 1.8 m |
| The shortest relay gap that starts a walk back | 2.3 s | 4.3 s | 4.3 s |

Both rows are from the watchdog's own model on the laptop
(`SafeDefaultsTest` in `test_watchdog.py`), not from the robot. A gap
shorter than that heals by itself: the robot stops, and driving goes on.
`--probe-max-s` is capped at `--record-s`, so "look for connection" lasts
4 s at most with the defaults.

### Close port 43893 (robot side)

Status (2026-11-29): **Cerber runs the IPv4 rule set at boot.** The unit
`medbot-cerber-fw.service` (with `/usr/local/sbin/medbot-cerber-fw.sh`, put
on the robot by hand, not in this repo) starts at every boot. On the motion
computer, UDP 43893 (the controller), TCP 8554 (the camera) and UDP 43990
(the watchdog) then take datagrams and connections only from `lo` and
`192.168.5.100` (the Jetson). Everything else is dropped. IPv4 only. On the
Jetson, `medbot-remote-fw.sh` forwards no 43893, and forwards 8554 and 43990
only from the laptop's Tailscale address (`LAPTOP` at its top).

The controller (`jy_exe`) takes commands on UDP 43893 from every interface,
with no authentication. With these rules only loopback (the watchdog) and the
Jetson reach it. medbot's direct mode (`--direct-insecure`) sends the
vendor's frames to 43893 and stays a bench mode: from the robot's wifi it
reaches nothing.

The repo's version of the same rules is `medbot-robot-fw.sh` with
`medbot-robot-fw.service`: the same ports and senders, in a chain of its
own, with `status` and extra senders (`ALLOW`). It replaces
`medbot-cerber-fw` on Cerber when someone is at the pad. Install, check and
remove: the head of `medbot-robot-fw.sh`. **On Cerber set `IPV6=off` in
`/etc/default/medbot-robot-fw`**: its kernel has no `ip6_tables` module, so
no IPv6 rule can go in. `medbot-robot-fw` is not tried on the robot; it is
tried in Linux containers (`scripts/test-robot-fw.sh`). Before its start,
take the old unit out:

```sh
sudo systemctl disable --now medbot-cerber-fw.service   # its stop removes its rules
sudo rm /usr/local/sbin/medbot-cerber-fw.sh /etc/systemd/system/medbot-cerber-fw.service
sudo systemctl daemon-reload
```

Before either one, find out who sends to 43893 today:
`sudo timeout 30 tcpdump -ni any udp dst port 43893`, while the pad is used.
**If the vendor's pad sends from an address that is not loopback or the
Jetson, add it (`ALLOW`), or the pad stops working.** Check after: the pad
drives and stops the robot; medbot through the watchdog drives and stops it;
a datagram to `<robot>:43893` from the wifi does nothing.

### Close the camera port 8554 (robot side)

Part of the boot rules above since 2026-11-29. The robot's RTSP server gave
the camera to anyone on the robot's wifi, with no password (Aikido
1241658518). The rules keep only loopback (the camera sender publishes to
`127.0.0.1:8554`) and the Jetson (the Tailscale path). The password on the
camera itself is the next section.

Two cases need more:

- **IPv6.** The robot's MediaMTX listens on `*:8554` (both IPv4 and IPv6),
  and Cerber's kernel has no `ip6_tables` module, so no firewall rule covers
  IPv6: a machine on the robot's wifi reaches port 8554 at the robot's
  link-local address. **The camera's password paths are what close that
  path** (next section): `/test` answers loopback only, and `/medbot` needs
  the password.
- **medbot on the robot's own wifi** (`--camera rtsp://192.168.2.1:8554/medbot`,
  the default) needs the laptop's address on that wifi (`ipconfig getifaddr en0`
  on a Mac) let in. With `medbot-robot-fw`: `ALLOW=<laptop address>` in
  `/etc/default/medbot-robot-fw`. With `medbot-cerber-fw`: a rule before
  its DROP for 8554 (`sudo iptables -L INPUT --line-numbers` gives the number
  N; `sudo iptables -I INPUT N -p tcp --dport 8554 -s <laptop address> -j ACCEPT`;
  gone after a reboot; remove with `-D`). The robot's wifi hands that address
  out, so it can change. A source address can be copied on the wifi: it is no
  password; the camera's password is.

### The camera's password (robot side)

Status (2026-11-29): the paths section was tried on Cerber by hand and works.
**`robot-camera-auth.sh` itself has not run on the robot**; its tests run it
with stand-ins (`tests/test_camera_auth.py`).

The robot's own MediaMTX (v1.4.2, `~/rtsp_stream/mediamtx.yml` on the motion
computer, run by `rtsp_stream.service`) served the camera at `/test` with no
password (Aikido 1241658518). The vendor's camera sender publishes `/test`,
and the vendor's track app reads it, both on loopback; neither knows a
password. So `/test` stays as it is for this computer only, and everyone else
reads a copy, `/medbot`, as user `medbot` with a password:

| Path | Who |
|---|---|
| `test` | publish and read from `127.0.0.1` and `::1` only |
| `medbot` | reads `rtsp://127.0.0.1:8554/test` when the first reader comes (`sourceOnDemand`); readers need user `medbot` and the password |
| `all_others` | publish and read from loopback only |

| File | What it is |
|---|---|
| `robot-mediamtx-paths.yml` | The paths section, with `CAMERA_PASSWORD` where the password goes. Keep the IPv6 addresses quoted |
| `robot-camera-auth.sh` | Puts it in place: backs up `mediamtx.yml` (`mediamtx.yml.medbot-bak-<time>`), replaces its `paths:` section, checks the new file with `./mediamtx mediamtx.yml` (the backup comes back if MediaMTX refuses it), restarts `rtsp_stream.service`, then stops the `gst-launch-1.0` senders so their loops connect again (a config change stalls them). `--restore` puts the newest backup back |

Install:

1. On the laptop, make the password (the script takes 16 or more of
   letters, digits and `- . _ ~`):

   ```sh
   mkdir -p ~/.config/medbot && (umask 077; openssl rand -hex 24 > ~/.config/medbot/camera.pass)
   ```

2. Copy `camera.pass`, `robot-camera-auth.sh` and `robot-mediamtx-paths.yml`
   into one folder on the motion computer (e.g. `~/medbot/`).
3. On the motion computer, as the user that owns `~/rtsp_stream` (not with
   sudo; the script calls sudo itself): `sh robot-camera-auth.sh camera.pass`.
   Then `rm camera.pass`: the password is now in `mediamtx.yml`.
4. Check: the vendor's track app still shows the picture; medbot on the
   laptop with the password shows it (below); `rtsp://<robot>:8554/medbot`
   in VLC without the password asks for one; `/test` from another machine
   gets nothing.
5. Roll back: `sh robot-camera-auth.sh --restore`.

On the laptop, medbot reads `rtsp://<host>:8554/medbot` by default and
refuses to start without the password for a camera beyond the laptop:

```sh
export MEDBOT_CAMERA_PASS_FILE=~/.config/medbot/camera.pass   # or --camera-pass-file FILE
```

medbot puts the user `medbot` and the file's password into the address it
hands its own MediaMTX, in MediaMTX's environment (`MTX_PATHS_CAM_SOURCE`):
never in a command line, never in a log. Over Tailscale, give the Jetson's
address: `--camera rtsp://J:8554/medbot`. `--camera-insecure` reads a camera
with no password (a bench or a closed network).

### Roll back

1. The robot stands still; nobody drives (step 6).
2. Stop the new watchdog: `pgrep -f medbot_watchdog.py`, `kill <that number>`;
   `pgrep -af medbot_watchdog.py` prints nothing.
3. Put the old files back: `cp -p ~/medbot/medbot_watchdog.py.bak ~/medbot/medbot_watchdog.py`
   and `cp -p ~/medbot/test_watchdog.py.bak ~/medbot/test_watchdog.py`.
4. `ss -ulnp | grep 43990` prints nothing.
5. Start the old one with the line in `~/medbot/old-start-line.txt`, as in
   step 10 (`cd ~/medbot && nohup python3 medbot_watchdog.py <its options> >> watchdog.log 2>&1 < /dev/null &`).
6. Steps 11 and 12: "watchdog hears us", and the silence test.

### Floor tests, in this order

1. **Does the vendor's pad win during a walk back? Not tested.** In its own
   walk the watchdog sends the auto-mode frame and a heartbeat with every
   velocity, every 0.1 s (`drive_frames()` and `Watchdog._drive()`). Nobody
   has written down whether the pad can take the robot back meanwhile. Do
   not guess. Test it on the stand first: `--walk-back`, cut the link, and
   during the walk back take the robot with the pad. Write down what the
   robot does. Until there is a result, a person at the pad is not a sure
   stop during a walk back.
2. The walk back on the floor, with the defaults: plan B7 in
   `docs/plans/2026-11-28-link-loss-walk-back.md`.
3. A real dead spot: plan B8.
4. Start at boot: plan B9, only after the steps above.

Only then start it at boot. The user unit `medbot-watchdog.service` exists
since 2026-11-29; start at boot needs `loginctl enable-linger` and is not
checked. Leave the vendor's services alone.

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

Then `sh nav-local/odom.sh | uv run medbot --direct-insecure --robot-odom -`, or
`uv run medbot --direct-insecure --robot-odom "cmd:sh nav-local/odom.sh"` (medbot stops it when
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
