"""Run medbot: `uv run medbot [--host 192.168.2.1]`, then open http://127.0.0.1:8000."""

from __future__ import annotations

import argparse
import logging
import math
import os
import sys
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

import uvicorn

from .app import create_app, load_map
from .events import Events
from .incidents import InUse
from .lite3 import RELAY_KEY_ENV, FullStick, Lite3Link, read_key
from .panel import load_cloud
from .nav.odom import RobotOdom
from .nav.phone import PhoneMount
from .nav.walk import WalkRules
from .nav.follower import Limits
from .search.real import SearchRules
from .lead.machine import LeadRules
from .panel.mesh import load_mesh
from .places import Places
from .areas import Areas
from .phonepose import PhonePose, listen, senders
from . import phonefind, phonescan
from .announce import SERVICE, Announcer
from .video import camera_source, public_url

CAMERA_PASS_ENV = "MEDBOT_CAMERA_PASS_FILE"
CAMERA_USER = "medbot"  # the robot's MediaMTX gives its camera path "medbot" to this user (onboard/robot-mediamtx-paths.yml)


def command_link(a: argparse.Namespace, env: dict | None = None) -> Lite3Link:
    """The robot's command link the options ask for. Secure by default (Aikido 1241658527, 1241658544):

    --relay needs the watchdog's key (--relay-key-file, else MEDBOT_RELAY_KEY_FILE) or --relay-insecure.
    Without --relay the commands go straight to the motion controller, which authenticates nothing:
    that needs --direct-insecure. Raises ValueError with what to do."""
    env = os.environ if env is None else env
    if a.relay:
        if a.direct_insecure:
            raise ValueError("--direct-insecure is for commands straight to the controller: with --relay use the watchdog's key")
        relay_host, _, relay_port = a.relay.rpartition(":")
        target = (relay_host, int(relay_port))
        key_file = a.relay_key_file or env.get(RELAY_KEY_ENV)
        if key_file and a.relay_insecure:
            raise ValueError(f"a relay key ({'--relay-key-file' if a.relay_key_file else RELAY_KEY_ENV}) and --relay-insecure: choose one")
        if not key_file and not a.relay_insecure:
            raise ValueError(f"--relay needs the watchdog's shared key: --relay-key-file FILE or {RELAY_KEY_ENV}=FILE "
                             "(onboard/README.md, \"The shared key\"); or --relay-insecure, for a watchdog started with --insecure-no-key")
        try:
            key = read_key(str(Path(key_file).expanduser())) if key_file else None
        except OSError as e:
            raise ValueError(f"the relay key: {e}") from None
        return Lite3Link(*target, FullStick(a.vx, a.vy, a.yaw), auto_mode=not a.no_auto_mode, relay=True, robot_net=a.robot_net,
                         key=key, insecure=key is None)  # fmt: skip
    if a.relay_insecure or a.relay_key_file:
        raise ValueError("--relay-insecure and --relay-key-file need --relay")
    if not a.direct_insecure:
        raise ValueError("without --relay medbot sends straight to the motion controller, and nothing there is authenticated: "
                         "any host on the robot's network can do the same. Use the watchdog: --relay HOST:43990 with its key; "
                         "or, on a bench or a closed network, --direct-insecure")  # fmt: skip
    return Lite3Link(a.host, a.cmd_port, FullStick(a.vx, a.vy, a.yaw), auto_mode=not a.no_auto_mode, relay=False, robot_net=a.robot_net, insecure=True)


def camera_url(a: argparse.Namespace, env: dict | None = None) -> str:
    """The camera's address for MediaMTX. Secure by default (Aikido 1241658518):

    --camera-pass-file FILE (else MEDBOT_CAMERA_PASS_FILE) puts the user "medbot" and the file's password into the
    address. The address goes to MediaMTX in its environment, never in a command line, and medbot logs it without them.
    A camera beyond this laptop with no password needs --camera-insecure. Raises ValueError with what to do."""
    env = os.environ if env is None else env
    url = a.camera.format(host=a.host)
    pass_file = a.camera_pass_file or env.get(CAMERA_PASS_ENV)
    try:
        parts = urlsplit(url)
        has_password = parts.password is not None
    except ValueError:
        raise ValueError("--camera: not a valid address") from None
    rtsp = parts.scheme.lower() in ("rtsp", "rtsps")
    if pass_file:
        which = "--camera-pass-file" if a.camera_pass_file else CAMERA_PASS_ENV
        if a.camera_insecure:
            raise ValueError(f"a camera password ({which}) and --camera-insecure: choose one")
        if not rtsp:
            raise ValueError(f"{which} needs an rtsp:// or rtsps:// camera")
        if "@" in parts.netloc:
            raise ValueError(f"--camera carries a user and {which} gives one too: take the user and password out of --camera")
        try:
            password = Path(pass_file).expanduser().read_text().strip()
        except (OSError, UnicodeDecodeError) as e:
            raise ValueError(f"the camera password ({which}): {e}") from None
        if not password:
            raise ValueError(f"the camera password file ({which}) is empty")
        return urlunsplit(parts._replace(netloc=f"{CAMERA_USER}:{quote(password, safe='')}@{parts.netloc}"))
    if rtsp and not has_password and not a.camera_insecure and camera_source(url) != "stand-in":
        raise ValueError(f"the camera {public_url(url)} is beyond this laptop and medbot has no password for it: "
                         f"give the robot camera's password with --camera-pass-file FILE or {CAMERA_PASS_ENV}=FILE "
                         "(onboard/README.md, \"The camera's password\"); or, on a bench or a closed network, --camera-insecure")  # fmt: skip
    return url


def main() -> None:
    if sys.argv[1:2] == ["hub"]:  # medbot hub ...: the capability hub's plugins and tokens (docs/ARCHITECTURE.md)
        from .hub.cli import main as hub_main

        raise SystemExit(hub_main(sys.argv[2:]))
    p = argparse.ArgumentParser(description="Stream Cerber's camera and walk it from this laptop.")
    p.add_argument("--host", default="192.168.2.1", help="the robot: 192.168.2.1 on its wifi, 192.168.1.120 on its Ethernet port")
    p.add_argument("--cmd-port", type=int, default=43893, help="the motion controller's UDP port")
    p.add_argument("--relay", metavar="HOST:PORT", help="send commands through the watchdog on the robot (onboard/medbot_watchdog.py), e.g. 192.168.2.1:43990")
    p.add_argument("--relay-key-file", metavar="FILE", help=f"with --relay: the watchdog's shared key (the file given to its --key-file); default: ${RELAY_KEY_ENV}")
    p.add_argument("--relay-insecure", action="store_true", help="with --relay: no key, for a watchdog started with --insecure-no-key. Any host on the network can then drive the robot and fake its acks")
    p.add_argument("--direct-insecure", action="store_true", help="without --relay: send straight to the motion controller, which authenticates nothing. A bench or a closed network only")
    p.add_argument("--robot-net", help="the robot's network; medbot refuses to send from elsewhere (default: --host's /24)")
    p.add_argument("--camera", default="rtsp://{host}:8554/medbot", help="the camera's RTSP address (default: the robot's path for others than itself, with a password)")
    p.add_argument("--camera-pass-file", metavar="FILE", help=f"the robot camera's password (user medbot), e.g. ~/.config/medbot/camera.pass; default: ${CAMERA_PASS_ENV}. "
                   "It goes to MediaMTX in its environment, never in a command line or a log")  # fmt: skip
    p.add_argument("--camera-insecure", action="store_true", help="read a camera beyond this laptop with no password: anyone who reaches it sees the picture. A bench or a closed network only")
    p.add_argument("--port", type=int, default=8000, help="this page, on 127.0.0.1")
    p.add_argument("--vx", type=float, default=0.6, help="m/s forward at full stick: the Speed slider at 100 %% (the watchdog clamps at 0.6)")
    p.add_argument("--vy", type=float, default=0.3, help="m/s sideways at full stick (the watchdog clamps at 0.3)")
    p.add_argument("--yaw", type=float, default=1.0, help="rad/s turning at full stick (the watchdog clamps at 1.0)")
    p.add_argument("--no-auto-mode", action="store_true", help="do not switch the robot to auto mode; do it in the vendor's app")
    p.add_argument("--deadman-ms", type=int, default=300, help="no command for this long and the robot gets a stop")
    p.add_argument("--no-video", action="store_true", help="do not start MediaMTX")
    p.add_argument("--events", type=Path, metavar="FILE", help="with --relay: append link events here, one JSON object a line (lost, back, what the robot did)")
    p.add_argument("--map", type=Path, metavar="FILE.yaml", help="a floor map to show next to the camera (made by scripts/scan-to-map.py, see docs/mapping.md)")
    # MEDBOT_DATA_DIR is for the tests (tests/conftest.py): one that forgets --data-dir must not write into the real log.
    p.add_argument("--data-dir", type=Path, default=Path(os.environ.get("MEDBOT_DATA_DIR") or "~/medbot-data/missions"), metavar="DIR",
                   help="where the panel keeps incidents and the mission log, in a folder for each map (default: ~/medbot-data/missions). One medbot at a time uses it")  # fmt: skip
    p.add_argument("--robot-odom", metavar="SOURCE", help='the robot\'s leg odometry as JSON lines from onboard/jetson_odom_reader.py: a file being appended, "-" for stdin, or "cmd:COMMAND" to start your own SSH command (see docs/position.md)')
    p.add_argument("--robot-odom-scale", type=float, default=1.0, metavar="K", help="multiply the odometry's x and y by this (default 1.0: the scale is not measured yet)")
    p.add_argument("--phone-mount", default="0,0,0", metavar="FWD,LEFT,DEG", help='where the phone sits on the robot, for "From the phone": metres forward and left of the robot\'s centre, and its look in degrees (default 0,0,0)')
    p.add_argument("--phone-pose", metavar="[HOST:]PORT", help="listen on this UDP port for the pose of the phone (the app in phone/) and show it on the map, e.g. 47800 (see docs/position.md)")
    p.add_argument("--phone-pose-from", metavar="ADDR[,ADDR]", help="take the phone's pose only from these addresses or networks, comma-separated, e.g. 100.64.0.0/10,192.168.1.23 (the phone's Tailscale and wifi addresses). Required when --phone-pose listens beyond loopback: the pose has no authentication (see docs/security.md)")
    p.add_argument("--announce", action="store_true", help="say on the local network (Bonjour, _medbot-laptop._udp) where the phone's pose and scan ports are, so the app finds the laptop with no address typed, over the wifi or the USB cable; needs --phone-pose (see phone/README.md)")
    p.add_argument("--phone-scan", metavar="[HOST:]PORT", help="listen on this TCP port for a scan from the phone app (Send scan to laptop), make it into a map in maps/ and show it on the page, e.g. 47801; needs --phone-pose (see docs/mapping.md)")
    p.add_argument("--phone-find", metavar="[HOST:]PORT", help="listen on this TCP port for what the phone gathered about a person while there was no connection (pictures, its place, the interview as text): it becomes an Injured person tag, an interview file and pictures in the data folder, e.g. 47802; needs --phone-pose (see phone/README.md)")
    p.add_argument("--fleet", action="store_true", help="the medic fleet (PR #38, docs/FLEET_SETUP.md): a medic signs in, then verifies the robot by SMS before driving; needs MEDBOT_MEDIC_* and VONAGE_* in the environment. Off by default: without it the page needs no sign-in")
    p.add_argument("--allow-walk", action="store_true", help="let the panel walk the REAL robot to a clicked point (docs/autonomy.md). Off by default")
    p.add_argument("--walk-max-m", type=float, default=5.0, metavar="M", help="with --allow-walk: the longest path a walk may have (default 5)")
    p.add_argument("--walk-gap-m", type=float, default=0.5, metavar="M",
                   help="with --allow-walk and --robot-odom: the fixed part of the gap allowed between the phone and the odometry, from the walk's start; "
                        "also the most they may be apart at a plan or a start (default 0.5)")  # fmt: skip
    p.add_argument("--walk-hold-s", type=float, default=2.5, metavar="S",
                   help="with --allow-walk: a gap this short in the phone's position or its view ahead holds the walk (the robot stands) and it goes on by itself; "
                        "a longer gap ends it (default 2.5; 0: end at once)")  # fmt: skip
    p.add_argument("--walk-speed", type=float, default=0.3, metavar="MPS",
                   help="with --allow-walk: the walk's top speed, 0.05 to 0.3 m/s (default 0.3). Lower it when a start is refused for a slow link")  # fmt: skip
    p.add_argument("--walk-need-ultrasound", action="store_true",
                   help="with --allow-walk: refuse a walk without a fresh reading from the robot's ultrasound (needs --robot-odom): the phone's depth does not see glass")  # fmt: skip
    p.add_argument("--walk-free", action="store_true",
                   help="with --allow-walk: the operator takes the walk's own checks on themselves: no depth reading needed (as --walk-no-front), no refusal for the odometry's turns, "
                        "for the phone and the odometry disagreeing or for a slow link, no extra room for positions that read short, any path up to 50 m. "
                        "Kept: the planner's own room from walls, the ultrasound's stop (--us-stop-m), the person check, Stop and the watchdog")  # fmt: skip
    p.add_argument("--walk-no-front", action="store_true",
                   help="with --allow-walk: plan and walk with NO depth reading from the phone. Nothing ahead of the robot is seen but by the ultrasound (--us-stop-m): a person at the robot and the Stop key are the safety")  # fmt: skip
    p.add_argument("--us-stop-m", type=float, default=0.5, metavar="M",
                   help="with --robot-odom: stop when the front ultrasound reads below this, in metres (default 0.5, 0 turns it off; lowering it leaves less room before glass)")  # fmt: skip
    p.add_argument("--walk-pose", choices=("phone", "odom"), default="phone",
                   help="with --allow-walk: where the walk's position comes from. phone (default): the placed phone, the odometry a check that stops "
                        "the walk. odom: the odometry placed on the map (needs --robot-odom, scaled by --robot-odom-scale), the phone for the view "
                        "ahead only, and the check a warning. In a turn on the spot the phone's position is not usable (docs/autonomy.md)")  # fmt: skip
    p.add_argument("--walk-gap-per-m", type=float, default=0.35, metavar="PART",
                   help="with --walk-gap-m: and this part of the distance walked (default 0.35, ASSUMED: the odometry read 30 %% short of the phone)")  # fmt: skip
    p.add_argument("--teleop-guard", action="store_true", help="also slow and stop the Drive page's forward motion when something is ahead, as a walk would (docs/autonomy.md). Off by default: the page only warns")
    p.add_argument("--allow-search", action="store_true", help="let the panel's API start a search with the REAL robot: legs of real walks and the person detector on the camera (docs/search.md). Needs --allow-walk. Off by default; never run on the robot yet")
    p.add_argument("--search-leg-m", type=float, default=2.0, metavar="M", help="with --allow-search: the longest leg of a search (default 2)")
    p.add_argument("--search-approach-m", type=float, default=None, metavar="M", help="with --allow-search: after a find is reported the robot walks toward the person, stops M metres short of where it saw the person and stays there, in place of the walk back to its start (0.8 to 5; off by default)")
    p.add_argument("--search-camera", metavar="SOURCE", help="with --allow-search: the camera the detector reads (default: --camera); a .jpg or .png stands for a camera that shows that picture (the bench)")
    p.add_argument("--allow-lead", action="store_true", help="let the panel lead a person to the nearest exit with the REAL robot: legs of real walks, turns on the spot, the person detector on the camera (docs/lead.md). Needs --allow-walk. Off by default; never run on the robot yet")
    p.add_argument("--lead-leg-m", type=float, default=3.0, metavar="M", help="lead to safety: the longest leg between two looks back (default 3)")
    p.add_argument("--lead-mps", type=float, default=0.3, metavar="M/S", help="lead to safety: the walking speed, at most 0.3 (default 0.3)")
    p.add_argument("--lead-near-m", type=float, default=4.0, metavar="M", help="lead to safety: a person seen this near follows (default 4)")
    p.add_argument("--lead-wait-s", type=float, default=20.0, metavar="S", help="lead to safety: how long the robot waits for the person before it asks the operator (default 20)")
    p.add_argument("--lead-camera", metavar="SOURCE", help="with --allow-lead: the camera the detector reads (default: --search-camera, then --camera); a .jpg or .png stands for a camera that shows that picture (the bench)")
    a = p.parse_args()
    if a.allow_lead and not a.allow_walk:
        p.error("--allow-lead needs --allow-walk: a lead walks in legs of real walks, with every rule of a walk")
    if not (0.5 <= a.lead_leg_m <= 5 and 0.05 <= a.lead_mps <= 0.3 and 0.5 <= a.lead_near_m <= 10 and 1 <= a.lead_wait_s <= 600):
        p.error("--lead-leg-m must be 0.5 to 5, --lead-mps 0.05 to 0.3, --lead-near-m 0.5 to 10 and --lead-wait-s 1 to 600")
    fleet_auth = None
    if a.fleet:
        from .fleet_auth import FleetAuth

        fleet_auth = FleetAuth.from_env()
        if not fleet_auth.configured:
            p.error("--fleet needs the enrolled medic and Vonage Verify: MEDBOT_MEDIC_USERNAME, MEDBOT_MEDIC_PASSWORD_HASH, "
                    "MEDBOT_MEDIC_PHONE, VONAGE_API_KEY and VONAGE_API_SECRET (docs/FLEET_SETUP.md). Without --fleet no sign-in is needed")
    if a.allow_search and not a.allow_walk:
        p.error("--allow-search needs --allow-walk: a search walks in legs of real walks, with every rule of a walk")
    if not 0.3 <= a.search_leg_m <= 5:
        p.error("--search-leg-m must be 0.3 to 5")
    if a.search_approach_m is not None and not (a.allow_search and 0.8 <= a.search_approach_m <= 5):
        p.error("--search-approach-m needs --allow-search and must be 0.8 to 5")
    if a.phone_pose_from and not a.phone_pose:
        p.error("--phone-pose-from needs --phone-pose: it limits who may send the phone's pose")
    if a.announce and not a.phone_pose:
        p.error("--announce needs --phone-pose: it announces the pose port")
    if a.phone_scan and not a.phone_pose:
        p.error("--phone-scan needs --phone-pose: medbot takes a scan only from a phone that sends its pose")
    if a.phone_find and not a.phone_pose:
        p.error("--phone-find needs --phone-pose: medbot takes a find only from the phone whose pose it follows")
    if not (0.1 <= a.walk_max_m <= 50 and 0.05 <= a.walk_gap_m <= 5 and 0 <= a.walk_gap_per_m <= 1):
        p.error("--walk-max-m must be 0.1 to 50, --walk-gap-m 0.05 to 5 and --walk-gap-per-m 0 to 1")
    if not (0 <= a.walk_hold_s <= 10 and 0.05 <= a.walk_speed <= 0.3):
        p.error("--walk-hold-s must be 0 to 10 and --walk-speed 0.05 to 0.3 (never faster than 0.3 m/s)")
    if a.walk_pose == "odom" and not a.robot_odom:
        p.error("--walk-pose odom needs --robot-odom: the walk's position comes from the robot's odometry")
    if a.walk_need_ultrasound and not a.robot_odom:
        p.error("--walk-need-ultrasound needs --robot-odom: the ultrasound comes with the robot's odometry")
    if not 0.0 <= a.us_stop_m <= 2.0:
        p.error("--us-stop-m must be 0 to 2 m (0 turns the ultrasound stop off)")
    if a.walk_need_ultrasound and a.us_stop_m == 0.0:
        p.error("--walk-need-ultrasound cannot be used with --us-stop-m 0")
    try:  # before any port is bound: a link the options do not allow stops medbot here
        link = command_link(a)
    except ValueError as e:
        p.error(str(e))
    target = link.address
    if a.map:
        try:
            m = load_map(a.map)  # a bad map stops medbot here, before anything starts
            load_cloud(a.map)  # and so does a bad point cloud beside it
            load_mesh(a.map)  # and a bad solid model
            Areas.load(a.map)  # and a bad areas file (rooms: docs/places.md)
        except ValueError as e:
            p.error(str(e))
        try:
            Places.load(a.map)
        except ValueError as e:
            # Not a stop: medbot (the drive page, STOP) must start. It goes on with no places and says so in the panel.
            print(f"medbot: WARNING: THE PLACES FILE CANNOT BE READ. medbot starts with no places and will not write over it.\n  {e}", file=sys.stderr)

    phone = None
    if a.phone_pose:
        try:
            allow = senders(a.phone_pose_from)  # a bad list stops medbot before it binds
            phone = PhonePose(listen(a.phone_pose), allow=allow)  # a taken port stops medbot here
        except ValueError as e:
            p.error(str(e))
    scan = None
    if a.phone_scan:
        if not phonescan.SCRIPT.is_file():
            p.error(f"--phone-scan: {phonescan.SCRIPT} is not there; run medbot from the repository")
        try:
            scan = phonescan.PhoneScan(phonescan.listen(a.phone_scan), phone, a.data_dir.expanduser() / "scans", Path("maps").resolve())
        except ValueError as e:
            p.error(str(e))

    find = None
    if a.phone_find:
        try:
            find = phonefind.PhoneFind(phonefind.listen(a.phone_find), phone, a.data_dir.expanduser() / "finds", a.data_dir.expanduser() / "interviews")
        except ValueError as e:
            p.error(str(e))

    try:
        fwd, left, look = (float(v) for v in a.phone_mount.split(","))
        mount = PhoneMount(fwd, left, math.radians(look))  # also for walks and the corridor check without --robot-odom
    except ValueError:
        p.error("--phone-mount: three numbers, FWD,LEFT,DEG")
    robot = None
    if a.robot_odom:
        try:
            robot = RobotOdom(a.robot_odom, scale=a.robot_odom_scale, mount=mount)
        except ValueError as e:
            p.error(f"--robot-odom: {e}")

    try:
        camera = camera_url(a)
    except ValueError as e:
        p.error(str(e))

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # the status poll, once a second
    try:
        app = create_app(link, camera, a.port, deadman_s=a.deadman_ms / 1000, spawn_video=not a.no_video, map_file=a.map, data_dir=a.data_dir.expanduser(), phone=phone, robot=robot,
                         walk_rules=WalkRules(allowed=a.allow_walk, max_plan_m=50.0 if a.walk_free else a.walk_max_m, gap_m=a.walk_gap_m, gap_per_m=a.walk_gap_per_m,
                                              free=a.walk_free, **({"margin_per_m": 0.0} if a.walk_free else {}),
                                              hold_s=a.walk_hold_s, need_ultrasound=a.walk_need_ultrasound, need_front=not (a.walk_no_front or a.walk_free), pose=a.walk_pose, limits=Limits(vx=a.walk_speed, vy=0.0, yaw=0.3)),
                         search_rules=SearchRules(allowed=a.allow_search, leg_m=a.search_leg_m, approach_m=a.search_approach_m), search_camera=a.search_camera,
                         lead_rules=LeadRules(leg_m=a.lead_leg_m, mps=a.lead_mps, near_m=a.lead_near_m, wait_s=a.lead_wait_s),
                         allow_lead=a.allow_lead, lead_camera=a.lead_camera,
                         events=Events(a.events), auth=fleet_auth, teleop_guard=a.teleop_guard, phone_mount=mount, us_stop_m=a.us_stop_m)  # fmt: skip
    except InUse as e:  # another medbot writes to this data folder: two would number the mission log's lines twice
        p.error(str(e))
    phonescan.mount(app, app.state.panel, scan)  # /api/scan, and the listener in the app's lifespan
    phonefind.mount(app, app.state.panel, find)  # /api/finds, and the listener in the app's lifespan
    if scan is not None:  # a real walk plans on --map: after a scan it refuses, and stops, until a restart with the new map
        app.state.walk.map_now = lambda: scan.current.file
    via = (f"via the watchdog at {target[0]}:{target[1]}" + (", HMAC on" if link.signed else ", NO KEY (--relay-insecure)")) if a.relay else f"direct to {target[0]}:{target[1]}, NOT AUTHENTICATED (--direct-insecure)"
    print(f"medbot: robot {a.host}, commands {via}, page http://127.0.0.1:{a.port}", flush=True)
    if a.map:
        print(f"medbot: map {m.get('display_name', m['name'])}, {m['width']} x {m['height']} cells of {m['resolution']} m", flush=True)
    if phone:
        print(f"medbot: listening for the phone's pose on UDP {phone.address}" + ("" if a.map or a.phone_scan else " (give --map to see it on the page)"), flush=True)
    if robot:
        print(f"medbot: reading the robot's odometry from {robot.kind}" + (f", scale {robot.scale}" if robot.scale != 1 else ""), flush=True)
    if scan:
        print(f"medbot: listening for scans from the phone on TCP {scan.address}; scans go to {scan.scans_dir}, maps to {scan.maps_dir}", flush=True)
    if a.allow_search:
        print(f"medbot: REAL searches allowed: legs of {a.search_leg_m} m, the person detector on {a.search_camera or 'the camera'}; a confirm starts each"
              + (f"; after a find it walks to {a.search_approach_m} m from the person and stays" if a.search_approach_m is not None else ""), flush=True)
    if a.allow_lead:
        print(f"medbot: REAL leads to safety allowed: legs of {a.lead_leg_m} m at {a.lead_mps} m/s, the person detector on {a.lead_camera or a.search_camera or 'the camera'}; a confirm starts each", flush=True)
    if a.allow_walk:
        print(f"medbot: REAL walks allowed from the panel: paths up to {a.walk_max_m} m, {a.walk_speed} m/s, position from the {a.walk_pose}" + ("" if phone else " (no --phone-pose: every walk is refused)"), flush=True)
        if mount.forward_m == 0.0 and mount.left_m == 0.0:
            print("medbot: WARNING: --phone-mount is 0,0,0: a turn on the spot then moves the phone's point, and a turn can end \"blocked\". "
                  "Measure where the phone sits (e.g. --phone-mount 0.3,0,0: 0.3 m ahead of the centre)", file=sys.stderr, flush=True)  # fmt: skip
        if not a.robot_odom:
            print("medbot: no --robot-odom: no ultrasound, so the robot does not see glass (the phone's depth sees through it)", file=sys.stderr, flush=True)
        elif a.us_stop_m < 0.5:
            note = "OFF" if a.us_stop_m == 0 else f"lowered to {a.us_stop_m:.2f} m (default 0.50 m)"
            print(f"medbot: WARNING: --us-stop-m is {note}: less stopping room before glass (the phone's depth sees through it)", file=sys.stderr, flush=True)
    if a.allow_walk:  # a walk's people watch, the search and the lead use the person detector
        from .detect.person import TRAINED, warm_up

        which = warm_up()
        print(f"medbot: person detector: {which}" + (" (ours, trained for the search; loading now)" if which == TRAINED else ""), flush=True)
    announcer = None
    if a.announce:
        announcer = Announcer(int(phone.address.rpartition(":")[2]), int(scan.address.rpartition(":")[2]) if scan else None)
        if announcer.start():
            cable, tail = announcer.facts
            print(f"medbot: announcing {SERVICE} as \"{announcer.name}\" on the local network (cable {','.join(cable) or 'none'}, Tailscale {tail or 'none'}; renewed when they change)", flush=True)
    try:
        uvicorn.run(app, host="127.0.0.1", port=a.port, log_level="warning", ws_max_size=4096)
    finally:
        if announcer:
            announcer.close()


if __name__ == "__main__":
    main()
