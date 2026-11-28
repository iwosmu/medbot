"""Play a recording of the robot's odometry lines at its own pace, for medbot --robot-odom on the bench.

    uv run medbot --host 127.0.0.1 --robot-odom "cmd:uv run python scripts/replay-odom.py REC.jsonl --from 390"

The recording is what onboard/jetson_odom_reader.py printed, with "wall" (the laptop's time
when each line came) added by the recorder. Lines are written when their time comes; lines
without "wall" (noise) at once. --speed 2 plays twice as fast. --from skips the first seconds.
It ends at the end of the recording, as the real reader ends after its time.
"""

import argparse
import json
import sys
import time


def main() -> int:
    p = argparse.ArgumentParser(description="Play an odometry recording at its pace.")
    p.add_argument("recording")
    p.add_argument("--from", dest="start", type=float, default=0.0, metavar="SECONDS", help="skip this much of the recording")
    p.add_argument("--speed", type=float, default=1.0)
    a = p.parse_args()
    first = began = None
    with open(a.recording, encoding="utf-8") as f:
        for line in f:
            wall = None
            if line.startswith("{"):
                try:
                    wall = float(json.loads(line)["wall"])
                except (ValueError, KeyError, TypeError):
                    wall = None
            if wall is not None:
                if first is None:
                    first = wall
                t = wall - first
                if t < a.start:
                    continue
                if began is None:
                    began = time.monotonic() - (t - a.start) / a.speed
                wait = began + (t - a.start) / a.speed - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
            try:
                sys.stdout.write(line)
                sys.stdout.flush()
            except BrokenPipeError:
                return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
