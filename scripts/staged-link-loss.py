#!/usr/bin/env python3
"""Stage a lost link with the real Cerber, when the watchdog cannot run on the robot.

The watchdog belongs on the robot's own computer. While we cannot put it
there, this runs it on this laptop and passes its commands on to the real
robot over wifi. The link that is "lost" is the one between medbot and the
watchdog, both on this laptop. The real wifi to the robot stays up.

    uv run scripts/staged-link-loss.py                      # terminal 1
    uv run medbot --relay 127.0.0.1:43990                   # terminal 2, then http://127.0.0.1:8000

Two ways to lose the link:
  * walk the robot --edge metres ahead of where it started. The script guesses
    the robot's place from the commands it passed on. Put tape on the floor there.
  * press Enter in this terminal. Enter again brings the link back.

What is real: the robot stops, waits, walks back the way it came, and the page
asks the person. What is not: the loss itself. If the real wifi drops, nothing
here can help, because the watchdog is on the wrong side of it. Say "staged
link loss, watchdog on the laptop" wherever this is shown.

THE ROBOT WALKS BY ITSELF HERE: backwards for up to --record-s seconds after
a loss, and forwards for "look for connection" (3 s from the page, at most
0.3 m/s). How to stop it:
  * STOP or Space on the page. It goes through the staged loss and ends it:
    the link is up everywhere until the next Enter.
  * Ctrl-C in this terminal: the stop goes out, the script ends.
  * the vendor's pad.

First time: the robot on a stand, legs free (then --edge means nothing; use
Enter). On the floor only after that, with clear space behind and ahead. A
person at the vendor's pad, always. Run it yourself; never from a script.
Try it first against the stand-in: `uv run scripts/fake-robot.py` and
`--robot 127.0.0.1:43893`.
"""

import argparse
import ipaddress

from medbot.floor import run_floor
from medbot.lite3 import source_for


def host_port(text: str) -> tuple[str, int]:
    host, _, port = text.rpartition(":")
    return host, int(port)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--robot", default="192.168.2.1:43893", help="the motion controller")
    p.add_argument("--listen", default="127.0.0.1:43990", help="where medbot's --relay points")
    p.add_argument("--edge", type=float, default=2.0, help="the link is lost this many metres ahead of the start")
    p.add_argument("--strip", type=float, default=0.0, help="only a strip this wide is dead, coverage again behind it")
    p.add_argument("--pause-ms", type=int, default=4000, help="silence after the stop before the walk back (the watchdog's default)")
    p.add_argument("--record-s", type=float, default=4.0, help="the most the robot ever walks back (the watchdog's default)")
    p.add_argument("--picture-port", type=int, default=8001)
    a = p.parse_args()

    robot = host_port(a.robot)
    net = ipaddress.ip_network(f"{robot[0]}/24", strict=False)
    try:
        source = source_for(*robot)
    except OSError as e:
        raise SystemExit(f"no route to {robot[0]}: {e}") from None
    if ipaddress.ip_address(source) not in net:
        raise SystemExit(f"this laptop is not on the robot's network {net} (it would send from {source}): not started")

    print(f"The watchdog runs HERE and sends to {robot[0]}:{robot[1]}. The link loss is staged: edge at {a.edge} m, or Enter.")
    print("With the real wifi lost, nothing here stops the robot.")
    if input("Robot on a stand, legs free, a person at the pad? Type 'yes': ").strip() != "yes":
        raise SystemExit("not started")
    run_floor(host_port(a.listen), a.edge, a.strip, forward=robot, picture_port=a.picture_port, enter_cuts=True,
              pause_s=a.pause_ms / 1000, record_s=a.record_s)  # fmt: skip


if __name__ == "__main__":
    main()
