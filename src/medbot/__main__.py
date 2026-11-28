"""Run medbot: `uv run medbot [--host 192.168.2.1]`, then open http://127.0.0.1:8000."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import uvicorn

from .app import create_app, load_map
from .lite3 import FullStick, Lite3Link
from .video import CAMERA_HERE, ROOT


def main() -> None:
    p = argparse.ArgumentParser(description="Stream Cerber's camera and walk it from this laptop.")
    p.add_argument("--host", default="192.168.2.1", help="the robot: 192.168.2.1 on its wifi, 192.168.1.120 on its Ethernet port")
    p.add_argument("--cmd-port", type=int, default=43893, help="the motion controller's UDP port")
    p.add_argument("--relay", metavar="HOST:PORT", help="send commands through the watchdog on the robot (onboard/medbot_watchdog.py), e.g. 192.168.2.1:43990")
    p.add_argument("--robot-net", help="the robot's network; medbot refuses to send from elsewhere (default: --host's /24)")
    p.add_argument("--camera", default="rtsp://{host}:8554/test", help="the camera's RTSP address")
    p.add_argument("--port", type=int, default=8000, help="this page, on 127.0.0.1")
    p.add_argument("--vx", type=float, default=0.6, help="m/s forward at full stick: the Speed slider at 100 %% (the watchdog clamps at 0.6)")
    p.add_argument("--vy", type=float, default=0.3, help="m/s sideways at full stick (the watchdog clamps at 0.3)")
    p.add_argument("--yaw", type=float, default=1.0, help="rad/s turning at full stick (the watchdog clamps at 1.0)")
    p.add_argument("--no-auto-mode", action="store_true", help="do not switch the robot to auto mode; do it in the vendor's app")
    p.add_argument("--deadman-ms", type=int, default=300, help="no command for this long and the robot gets a stop")
    p.add_argument("--no-video", action="store_true", help="do not start MediaMTX")
    p.add_argument("--map", type=Path, metavar="FILE.yaml", help="a floor map to show next to the camera (made by scripts/scan-to-map.py, see docs/mapping.md)")
    p.add_argument("--spot", action="store_true", help="find people in the camera picture and box them on the page (needs `uv run --group spotter medbot`)")
    p.add_argument("--spot-model", metavar="NAME", help="the spotter's detector weights (see `python -m medbot.spotter --help`)")
    p.add_argument("--spot-source", metavar="URL", help="what the spotter looks at (default: the camera, through medbot's MediaMTX)")
    p.add_argument("--spot-save", type=Path, metavar="DIR", default=ROOT / "sightings", help="where the spotter keeps the best pictures of each person seen (default: sightings/ here, not in git)")
    a = p.parse_args()
    if a.spot and a.no_video and not a.spot_source:
        p.error("--spot reads the camera from MediaMTX: drop --no-video or give --spot-source")
    if a.map:
        try:
            m = load_map(a.map)  # a bad map stops medbot here, before anything starts
        except ValueError as e:
            p.error(str(e))

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # the status poll, once a second
    if a.relay:
        relay_host, _, relay_port = a.relay.rpartition(":")
        target = (relay_host, int(relay_port))
    else:
        target = (a.host, a.cmd_port)
    link = Lite3Link(*target, FullStick(a.vx, a.vy, a.yaw), auto_mode=not a.no_auto_mode, relay=bool(a.relay), robot_net=a.robot_net)
    spotter = None
    if a.spot:
        spotter = [sys.executable, "-m", "medbot.spotter", "--source", a.spot_source or CAMERA_HERE, "--save", str(a.spot_save)]
        if a.spot_model:
            spotter += ["--model", a.spot_model]
    app = create_app(
        link, a.camera.format(host=a.host), a.port, deadman_s=a.deadman_ms / 1000, spawn_video=not a.no_video, map_file=a.map, spotter=spotter,
        sightings_dir=a.spot_save if a.spot else None,
    )
    via = f"via the watchdog at {target[0]}:{target[1]}" if a.relay else f"direct to {target[0]}:{target[1]}"
    print(f"medbot: robot {a.host}, commands {via}, page http://127.0.0.1:{a.port}", flush=True)
    if a.map:
        print(f"medbot: map {m['name']}, {m['width']} x {m['height']} cells of {m['resolution']} m", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=a.port, log_level="warning", ws_max_size=4096)


if __name__ == "__main__":
    main()
