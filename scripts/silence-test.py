#!/usr/bin/env python3
"""What does Cerber do when commands just stop? (issue #2, step 1)

It walks the robot slowly for --walk-s, then sends NOTHING: no zero, no
manual mode. That is what the robot sees when the laptop's wifi drops. Watch
the legs and note how long they keep walking. After --window-s the script
sends the stop anyway. Ctrl-C sends the stop at once.

    MEDBOT_RELAY_KEY_FILE=~/.config/medbot/relay.key uv run scripts/silence-test.py --relay 192.168.2.1:43990
    uv run scripts/silence-test.py --insecure       # direct to the controller, 192.168.2.1:43893, no authentication

The robot on a stand, legs free, a person at the vendor's pad. Run it
yourself; never from a script.
"""

import argparse
import time

from medbot.lite3 import FullStick, Lite3Link


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--host", default="192.168.2.1")
    p.add_argument("--port", type=int, default=43893)
    p.add_argument("--relay", metavar="HOST:PORT", help="go through the watchdog instead")
    p.add_argument("--insecure", action="store_true", help="send with no key: direct to the controller, or to a watchdog started with --insecure-no-key")
    p.add_argument("--speed", type=float, default=0.1, help="m/s forward while walking")
    p.add_argument("--walk-s", type=float, default=1.0)
    p.add_argument("--window-s", type=float, default=5.0, help="silence, then the stop")
    a = p.parse_args()

    host, port = (a.relay.rpartition(":")[0], int(a.relay.rpartition(":")[2])) if a.relay else (a.host, a.port)
    try:  # the relay's key comes from MEDBOT_RELAY_KEY_FILE
        link = Lite3Link(host, port, FullStick(a.speed, 0.0, 0.0), auto_mode=True, relay=bool(a.relay), insecure=a.insecure)
    except (OSError, ValueError) as e:
        raise SystemExit(f"silence-test: {e}")
    print(f"Target {host}:{port} ({'watchdog' if a.relay else 'controller, direct'}). Forward {a.speed} m/s for {a.walk_s} s,")
    print(f"then silence for {a.window_s} s, then the stop.")
    if input("Robot on a stand, legs free, a person at the pad? Type 'yes': ").strip() != "yes":
        raise SystemExit("not started")

    t0 = time.monotonic()
    try:
        while time.monotonic() - t0 < a.walk_s:
            if not link.send(1.0, 0.0, 0.0):
                raise SystemExit(f"not sent: {link.last_error}")
            time.sleep(0.1)
        silent_at = time.monotonic()
        print("SILENT NOW. Watch the legs. Note when they stop.", flush=True)
        while time.monotonic() - silent_at < a.window_s:
            time.sleep(0.5)
            print(f"  silent for {time.monotonic() - silent_at:4.1f} s", flush=True)
    except KeyboardInterrupt:
        print("Ctrl-C")
    finally:
        sent = link.stop()
        print("stop sent" if sent else f"STOP NOT SENT: {link.last_error}")
    if a.relay:
        print("Expected: the watchdog stops the legs about 0.5 s after SILENT NOW.")
    print("Write down: how long the legs kept walking, and whether the pad works after.")


if __name__ == "__main__":
    main()
