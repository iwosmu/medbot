"""Run medbot: `uv run medbot [--host 192.168.2.1]`, then open http://127.0.0.1:8000."""

from __future__ import annotations

import argparse
import logging

import uvicorn

from .app import create_app
from .lite3 import FullStick, Lite3Link


def main() -> None:
    p = argparse.ArgumentParser(description="Stream Cerber's camera and walk it from this laptop.")
    p.add_argument("--host", default="192.168.2.1", help="the robot: 192.168.2.1 on its wifi, 192.168.1.120 on its Ethernet port")
    p.add_argument("--cmd-port", type=int, default=43893, help="the motion controller's UDP port")
    p.add_argument("--camera", default="rtsp://{host}:8554/test", help="the camera's RTSP address")
    p.add_argument("--port", type=int, default=8000, help="this page, on 127.0.0.1")
    p.add_argument("--vx", type=float, default=0.3, help="m/s forward at full stick")
    p.add_argument("--vy", type=float, default=0.15, help="m/s sideways at full stick")
    p.add_argument("--yaw", type=float, default=0.5, help="rad/s turning at full stick")
    p.add_argument("--no-auto-mode", action="store_true", help="do not switch the robot to auto mode; do it in the vendor's app")
    p.add_argument("--deadman-ms", type=int, default=300, help="no command for this long and the robot gets a stop")
    a = p.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # the status poll, once a second
    link = Lite3Link(a.host, a.cmd_port, FullStick(a.vx, a.vy, a.yaw), auto_mode=not a.no_auto_mode)
    app = create_app(link, a.camera.format(host=a.host), a.port, deadman_s=a.deadman_ms / 1000)
    print(f"medbot: robot {a.host}, page http://127.0.0.1:{a.port}", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=a.port, log_level="warning", ws_max_size=4096)


if __name__ == "__main__":
    main()
