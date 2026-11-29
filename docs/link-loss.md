# A lost link: the stop, the walk back, the question

What the robot does when the laptop goes silent, and how to see it on the laptop
with no robot. The watchdog itself, and how to copy it to the robot:
[onboard/README.md](../onboard/README.md). The plan and what is open:
[plans/2026-11-28-link-loss-walk-back.md](plans/2026-11-28-link-loss-walk-back.md).

## The stop: the watchdog (`--relay`)

With the watchdog running on the robot's own
computer, medbot sends through it. It stops the robot when medbot goes
silent, also when the laptop dies or loses wifi. See `onboard/README.md`.
Run on Cerber by hand on 2026-11-28 (PR #23's version): it stopped the
robot after a staged cut and on 9 real link breaks. It does not start at
boot yet (issue #2). Optional, off by default: a shared key on the relay
link (`MEDBOT_RELAY_KEY_FILE` here, `--key-file` on the watchdog) and a
sender list (`--allow-from`). See "Who may send" in `onboard/README.md`.

**A stop that fails stays due.** When a stop, or a write while the robot
walks, does not leave the laptop in full, medbot counts the robot as
walking. It refuses stand/sit and sends the stop again every 100 ms until
one goes out. The watchdog does the same towards the controller.

## Walking back after a lost link

The watchdog's `--walk-back`, issue #11.
The robot stops after 500 ms of silence. After 4 s more of silence it walks
back the way it came, from a record of its last 4 s of movement (at most
2.4 m; until 2026-11-29: 2 s and 10 s). The walk back is blind behind the
robot, so these small values are the defaults: slowly
(0.15 m/s), in legs of about 1 m with a 5 s listen for the link after each,
and never farther than the robot can have walked forward. It stops as soon
as the link is back. Then the page asks the person: stay in teleop,
or let the robot look for connection for 3 s in a direction they choose (it
comes back if it finds none). Until the answer, nothing drives the robot: a
key that is still held does nothing, and Stand / Sit is refused. A rest of
5 s with the link up starts a new record: the robot never walks back past
a place where it stood and heard us. With the watchdog, medbot also stops
sending when the watchdog has not answered for 0.5 s, and `--events FILE`
writes each loss and what the robot did, one JSON object a line.
**On Cerber once, 2026-11-28, with a staged cut over Tailscale** (the
watchdog on the robot's motion computer; the relay's datagrams dropped on
the Jetson, both ways; not a real wifi loss). The stop came 0.4 s after
the cut, and the walk back ran and then waited. But it went 3.34 m back
after 2.47 m forward. The legs, the slow pace and the honest record above
are the fix (PR #37). They are seen end to end on the laptop, not yet on
Cerber: the watchdog on the robot is still PR #23's. medbot from `main`
works with that old watchdog (the leg rides in the state's high byte, and
the old watchdog sends 0). Do not run `--walk-back` on the floor until the
new watchdog is copied to the robot and one run is seen with a person at
the pad. Copy it with the numbered deploy list in `onboard/README.md`
(stop-only first, `--walk-back` later); its first floor test, whether the
vendor's pad wins during a walk back, has no result yet.
`scripts/staged-link-loss.py` still stages a loss with the watchdog on the
laptop.

## The phone on the robot holds the walk back

The watchdog's `--phone-link`. Off by default; bench only, no phone, cable or Jetson has run it. The phone
is on a USB cable to the Jetson; `onboard/phone_bridge.py` passes its state
on to the watchdog. When the link is lost while the phone interviews a
person, the robot stays until the interview ends (or the phone is silent for
10 s, or 600 s pass). Then it waits for the person's answer: no walk back
after a hold. The page says "stays with the person:
interview" and offers "Drive now". Something near ahead, from the phone's
LiDAR, ends a leg that goes forward or a look forward; a normal walk back
goes backwards, where the phone does not look. The phone never starts a
movement. Contract and setup: [phone-robot-link.md](phone-robot-link.md).
medbot from `main` works with an older watchdog (it never sends
`hold`); an older medbot refuses to drive while a new watchdog holds.

## A lost link, without the robot


```bash
uv run scripts/fake-robot.py --floor                                                          # terminal 1
uv run medbot --relay-insecure --host 127.0.0.1 --relay 127.0.0.1:43990 --camera rtsp://127.0.0.1:8554/fake   # terminal 2
```

Open http://127.0.0.1:8000 and, next to it, http://127.0.0.1:8001: a picture
of the floor. The link ends 2 m ahead (`--edge`). Hold W. The real watchdog
runs in the first terminal with a simulated robot behind it. `--strip 1`
makes the dead zone a strip 1 m wide, so "look for connection" can find the
link on its far side.

`--space spaces/space-v1` walks it in the space every simulation shares
(docs/mapping.md section 8): the robot starts at the space's start, stops at
the walls of its closed map, and the link is the twin's signal model from its
access point, lost at -88 dBm as the twin's. In space-v1 that is never reached
(the weakest place is about -77 dBm), so add `--lost-dbm -50` to see a walk back.

Seen on 2026-11-28 in headless Chrome, with `--edge 0.5`: W held across the
edge, the robot stopped 7 cm past it, walked back 15 cm and stood inside; the
question appeared; W, still held, did nothing; "Stay in teleop" gave the pad
back; "Look for connection, Forward" walked to 0.45 m past the edge, came
back and asked again; Space during a look inside the coverage ended it at
once. **STOP cannot end a look once the robot is outside the coverage**: no
stop reaches it there. The look ends by time, or when the link is found.

`uv run scripts/walk-back-sweep.py` runs the same thing thousands of times
with an imperfect robot. What it shows, at 0.3 m/s: the walk back after a
loss works for every robot tried. "Look for connection" comes back only when
the robot keeps its heading: with a turn of 0.05 rad/s by itself a 3 s look
still comes back, a 5 s look does not. At 0.6 m/s (`--speed 0.6`) both get
worse. That is why the page's look is 3 s and never faster than 0.3 m/s.
The numbers of the real Lite3 are not measured yet.
