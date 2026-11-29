"""Run an authenticated station simulator's native search, approach and fictional voice check-in.

Called by the end-to-end rehearsal with a logged-in httpx.Client and a private output directory.
The video is a rendered simulation replay made from sampled poses and station geometry.
"""

import base64
import io
import json
import math
import subprocess
import time
import wave
from bisect import bisect_right
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw


def now():
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def api(response):
    if not response.is_success:
        raise RuntimeError(
            f"{response.request.url.path} returned {response.status_code}: {response.text[:150]}"
        )
    return response.json()


def _candidate(walk, layout, pose):
    res = layout["resolution"]
    ox, oy = layout["origin"][:2]

    def clear(point):
        col = math.floor((point[0] - ox) / res)
        row = walk.shape[0] - 1 - math.floor((point[1] - oy) / res)
        return (
            0 <= row < walk.shape[0]
            and 0 <= col < walk.shape[1]
            and walk[row, col] == 2
        )

    for distance in (2.8, 2.4, 2.1, 1.8, 1.5):
        # Prefer looking straight ahead, then a visible sector on either side.
        for degrees in (0, 15, -15, 30, -30, 40, -40, 60, -60, 90, -90, 180):
            yaw = pose["yaw"] + math.radians(degrees)

            def point(d, direction=yaw):
                return pose["x"] + d * math.cos(direction), pose["y"] + d * math.sin(
                    direction
                )

            if all(
                clear(point(d))
                for d in np.linspace(0, distance, math.ceil(distance / (res / 2)) + 1)
            ):
                return point(distance), point(distance - 1.15)
    raise RuntimeError(
        "The current simulator pose has no clear line to a nearby participant."
    )


def seek_contact(client, out_dir):
    out_dir = Path(out_dir)
    out_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    overview = api(client.get("/api/fleet/cerber/overview"))
    if overview["site"]["simulated"] is not True or not overview["control"]:
        raise RuntimeError("A verified Cerber 01 simulator is required.")
    client.get("/api/fleet/cerber/clips").raise_for_status()
    layout = api(client.get("/api/map"))["map"]
    mask = client.get("/api/twin/walkable")
    mask.raise_for_status()
    walk = np.frombuffer(mask.content, np.uint8).reshape(
        layout["height"], layout["width"]
    )
    state = api(client.get("/api/twin/state"))
    if state["mode"] != "idle" or (state.get("search") or {}).get("phase") in {
        "walking",
        "looking",
        "returning",
        "facing",
    }:
        raise RuntimeError("Start the exercise with an idle simulator.")
    if any(
        i["type"] == "sim_person" and i["status"] not in {"resolved", "dismissed"}
        for i in api(client.get("/api/incidents"))["incidents"]
    ):
        raise RuntimeError(
            "An exercise participant is already active. Start a fresh simulator mission."
        )
    person, approach = _candidate(walk, layout, state["pose"])
    tag = api(
        client.post(
            "/api/incidents",
            json={
                "type": "sim_person",
                "x": person[0],
                "y": person[1],
                "name": "Exercise participant",
                "note": "Fictional person on the floor for the simulated voice check-in.",
            },
        )
    )
    samples = []

    def sample(state, phase):
        samples.append(
            {"at": now(), "sim_s": state["ts"], "pose": state["pose"], "phase": phase}
        )

    sample(state, "Station start")
    start = api(
        client.post(
            "/api/twin/search",
            json={"area": "building", "strategy": "gain", "budget_s": 300},
        )
    )
    if start.get("t") != "search":
        raise RuntimeError("The simulator refused to begin exploration.")
    try:
        for _ in range(400):
            state = api(client.get("/api/twin/state"))
            search = state["search"]
            sample(state, "Found participant" if search.get("find") else "Searching")
            if search["phase"] == "stopped":
                raise RuntimeError("The simulated search was stopped.")
            if search["phase"] == "done":
                break
            time.sleep(0.18)
        else:
            raise RuntimeError("The simulation did not report a nearby person in time.")
        if not search.get("reported") or not search["reported"]["id"]:
            raise RuntimeError("The search finished without a reported contact.")
        found = search["find"]
        if math.dist(person, (found["x"], found["y"])) > 1.25:
            raise RuntimeError("The search reported a different contact.")
        route = api(
            client.post("/api/twin/goto", json={"x": approach[0], "y": approach[1]})
        )
        if route.get("t") != "path":
            raise RuntimeError("No reachable approach to the simulated participant.")
        for _ in range(200):
            state = api(client.get("/api/twin/state"))
            sample(state, "Approaching participant")
            if state["mode"] == "idle" and not state["goal"]:
                break
            time.sleep(0.18)
        else:
            raise RuntimeError("The simulator did not arrive at the approach point.")
        distance = math.dist(person, (state["pose"]["x"], state["pose"]["y"]))
        if distance > 1.55:
            raise RuntimeError("The simulator did not get close enough for a check-in.")
    except BaseException:
        client.post("/api/twin/stop")
        raise
    trace = {
        "mission_id": overview["mission_id"],
        "person_tag": tag,
        "reported_incident": search["reported"],
        "approach": {
            "x": approach[0],
            "y": approach[1],
            "distance_to_person_m": round(distance, 2),
        },
        "person": person,
        "samples": samples,
        "search": search,
    }
    (out_dir / "encounter-track.json").write_text(json.dumps(trace, indent=2))
    return trace


def _surfaces(model):
    surfaces = []

    def prism(ring, height, side, top):
        bottom = [(x, y, 0) for x, y in ring]
        cap = [(x, y, height) for x, y in ring]
        for i in range(len(ring)):
            surfaces.append(([bottom[i - 1], bottom[i], cap[i], cap[i - 1]], side))
        surfaces.append((cap, top))

    for wall in model["walls"]:
        (ax, ay), (bx, by) = wall["a"], wall["b"]
        length = math.hypot(ax - bx, ay - by)
        if not length:
            continue
        dx, dy = (
            -(by - ay) * wall["t"] / (2 * length),
            (bx - ax) * wall["t"] / (2 * length),
        )
        prism(
            [
                (ax + dx, ay + dy),
                (bx + dx, by + dy),
                (bx - dx, by - dy),
                (ax - dx, ay - dy),
            ],
            wall.get("h", model["height"]),
            "#a0aeb0",
            "#bdc9ca",
        )
    for item in model["things"]:
        prism(item["outline"], item["h"], "#647d81", "#8aa0a0")
    return surfaces


def _frame(surfaces, sample, person, start_yaw):
    w, h = 640, 360
    focal = 365.0
    img = Image.new("RGB", (w, h), "#dce5e4")
    dr = ImageDraw.Draw(img)
    dr.rectangle((0, 154, w, h), fill="#7a8884")
    pose = sample["pose"]
    cx, cy, yaw = pose["x"], pose["y"], pose["yaw"]
    c, s = math.cos(yaw), math.sin(yaw)

    def camera(p):
        dx, dy = p[0] - cx, p[1] - cy
        return (dx * s - dy * c, p[2] - 0.64, dx * c + dy * s)

    def project(p):
        return (
            max(-4096, min(4096, w / 2 + focal * p[0] / p[2])),
            max(-4096, min(4096, 154 - focal * p[1] / p[2])),
        )

    def near_polygon(vertices):
        polygon = []
        for a, b in zip(vertices[-1:] + vertices[:-1], vertices):
            if (a[2] >= 0.12) != (b[2] >= 0.12):
                t = (0.12 - a[2]) / (b[2] - a[2])
                polygon.append(tuple(a[i] + t * (b[i] - a[i]) for i in range(3)))
            if b[2] >= 0.12:
                polygon.append(b)
        return polygon

    shapes = []
    for ring, fill in surfaces:
        vs = [camera(p) for p in ring]
        if all(p[2] < 0.12 for p in vs) or all(p[2] > 18 for p in vs):
            continue
        clipped = near_polygon(vs)
        if len(clipped) < 3:
            continue
        points = [project(p) for p in clipped]
        if max(x for x, _ in points) < 0 or min(x for x, _ in points) > w:
            continue
        shapes.append(
            (sum(p[2] for p in clipped) / len(clipped), "poly", points, fill, 0)
        )

    # Articulated exercise mannequin in the plane, with its body lying across the initial view.
    def joint(along, across, height=0.12):
        return camera(
            (
                person[0] - math.sin(start_yaw) * along + math.cos(start_yaw) * across,
                person[1] + math.cos(start_yaw) * along + math.sin(start_yaw) * across,
                height,
            )
        )

    joints = [
        ((-0.86, -0.16), (-0.47, -0.14), "#253c50", 0.115),
        ((-0.47, -0.14), (-0.08, -0.1), "#334d62", 0.15),
        ((-0.86, 0.22), (-0.49, 0.16), "#253c50", 0.115),
        ((-0.49, 0.16), (-0.08, 0.09), "#334d62", 0.15),
        ((-0.15, 0), (0.37, 0), "#d68947", 0.33),
        ((0.31, -0.12), (0.10, -0.31), "#cb864c", 0.1),
        ((0.10, -0.31), (-0.10, -0.38), "#d9a880", 0.08),
        ((0.32, 0.13), (0.51, 0.22), "#cb864c", 0.11),
        ((0.51, 0.22), (0.49, 0.38), "#d9a880", 0.08),
    ]
    for a, b, col, radius in joints:
        p, q = joint(*a), joint(*b)
        if min(p[2], q[2]) <= 0.15:
            continue
        z = (p[2] + q[2]) / 2
        shapes.append(
            (
                z,
                "limb",
                [project(p), project(q)],
                col,
                max(2, round(focal * radius / z)),
            )
        )
    p = joint(0.58, 0, 0.15)
    if p[2] > 0.15:
        shapes.append(
            (p[2], "head", project(p), "#e0b58b", max(2, int(focal * 0.113 / p[2])))
        )

    for _, kind, points, color, sz in sorted(shapes, key=lambda x: -x[0]):
        if kind == "poly":
            dr.polygon(points, fill=color, outline="#8d9b9b")
        elif kind == "limb":
            dr.line(points, fill=color, width=sz)
            for x, y in points:
                dr.ellipse((x - sz / 2, y - sz / 2, x + sz / 2, y + sz / 2), fill=color)
        else:
            x, y = points
            dr.ellipse((x - sz, y - sz, x + sz, y + sz), fill=color, outline="#996a51")
    dr.rectangle((0, 0, w, 28), fill="#172b33")
    dr.text((12, 8), "CERBER 01   /   SIMULATED CAMERA", fill="white")
    dr.text((w - 158, 8), sample["at"][11:23] + " UTC", fill="#c4d9d7")
    dr.rectangle((0, h - 29, w, h), fill="#172b33")
    dr.text(
        (12, h - 21), sample["phase"] + "    |    fictional participant", fill="white"
    )
    return img


def save_video(client, out_dir, trace):
    out_dir = Path(out_dir)
    surfaces = _surfaces(api(client.get("/api/map/model"))["model"])
    recorded = trace["samples"]
    times = [datetime.fromisoformat(sample["at"]).timestamp() for sample in recorded]
    fps = 5
    # Reconstruct the camera at wall-clock speed. Reuse the most recent measured pose
    # at each video timestamp and never fabricate robot motion between measurements.
    duration = times[-1] - times[0]
    frames = max(1, math.ceil(duration * fps))
    samples = [
        recorded[max(0, bisect_right(times, times[0] + i / fps) - 1)]
        for i in range(frames)
    ]
    start = recorded[0]["pose"]
    y0 = math.atan2(trace["person"][1] - start["y"], trace["person"][0] - start["x"])
    video_path = out_dir / "robot-camera.webm"
    still_path = out_dir / "selected-still.jpg"
    command = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        "640x360",
        "-framerate",
        str(fps),
        "-i",
        "pipe:0",
        "-c:v",
        "libvpx",
        "-deadline",
        "realtime",
        "-cpu-used",
        "6",
        "-b:v",
        "650k",
        "-an",
        str(video_path),
    ]

    # Capture a still from the exact same replay frames submitted to the gateway.
    def visibility(sample):
        p = sample["pose"]
        dx, dy = trace["person"][0] - p["x"], trace["person"][1] - p["y"]
        theta = math.atan2(dy, dx) - p["yaw"]
        angle = abs(math.atan2(math.sin(theta), math.cos(theta)))
        return angle * 6 + abs(math.hypot(dx, dy) - 2.2)

    best = min(range(len(samples)), key=lambda i: visibility(samples[i]))
    with subprocess.Popen(command, stdin=subprocess.PIPE) as encoder:
        for i, sample in enumerate(samples):
            img = _frame(surfaces, sample, trace["person"], y0)
            encoder.stdin.write(img.tobytes())
            if i == best:
                img.save(still_path, quality=90)
        encoder.stdin.close()
        if encoder.wait() != 0:
            raise RuntimeError("ffmpeg did not encode the simulated camera clip.")
    response = client.post(
        "/api/fleet/cerber/clips",
        params={
            "consent": "true",
            "width": 640,
            "height": 360,
            "frame_count": len(samples),
            "duration_ms": round(frames * 1000 / fps),
        },
        headers={"content-type": "video/webm"},
        content=video_path.read_bytes(),
    )
    clip = api(response)
    retrieved = client.get(clip["url"])
    retrieved.raise_for_status()
    if retrieved.content != video_path.read_bytes():
        raise RuntimeError(
            "The saved clip did not round-trip from private station storage."
        )
    return {
        "clip": clip,
        "clip_path": str(video_path),
        "still_path": str(still_path),
        "still_at": samples[best]["at"],
        "capture": {
            "kind": "synthetic_camera_replay",
            "geometry": "station planning model",
            "pose_source": "/api/twin/state",
            "frame_count": frames,
            "fps": fps,
            "capture_started_at": recorded[0]["at"],
            "capture_ended_at": recorded[-1]["at"],
            "recorded_pose_count": len(recorded),
            "video_duration_s": frames / fps,
        },
    }


def run_encounter(client, out_dir):
    out_dir = Path(out_dir)
    trace_path = out_dir / "encounter-track.json"
    if trace_path.exists():
        trace = json.loads(trace_path.read_text())
        overview = api(client.get("/api/fleet/cerber/overview"))
        if (
            not overview["control"]
            or overview["site"]["simulated"] is not True
            or overview["mission_id"] != trace["mission_id"]
        ):
            raise RuntimeError(
                "This recording directory belongs to a different or inaccessible simulator mission."
            )
        search = api(client.get("/api/twin/search"))
        if search.get("reported") != trace["reported_incident"]:
            raise RuntimeError(
                "The saved encounter is no longer the active simulated contact."
            )
    else:
        trace = seek_contact(client, out_dir)
    media_path = out_dir / "clip-receipt.json"
    if media_path.exists():
        media = json.loads(media_path.read_text())
        clip_path = out_dir / "robot-camera.webm"
        retrieved = client.get("/api/fleet/cerber/clips/" + media["clip"]["clip_id"])
        retrieved.raise_for_status()
        if retrieved.content != clip_path.read_bytes():
            raise RuntimeError(
                "The recorded simulator clip differs from the gateway copy."
            )
    else:
        media = save_video(client, out_dir, trace)
        media_path.write_text(json.dumps(media, indent=2))
    audio_path = out_dir / "check-in.wav"
    transcript_path = out_dir / "dialogue.json"
    if transcript_path.exists() and audio_path.is_file():
        dialogue = json.loads(transcript_path.read_text())
        if (dialogue["mission_id"], dialogue["incident_id"]) != (
            trace["mission_id"],
            trace["reported_incident"]["id"],
        ):
            raise RuntimeError(
                "The recorded voices belong to a different exercise contact."
            )
    else:
        dialogue = api(
            client.post(
                "/api/fleet/cerber/voice/simulated-check-in",
                params={
                    "drill_consent": "true",
                    "incident_id": trace["reported_incident"]["id"],
                },
                timeout=120,
            )
        )
        waveforms = [
            base64.b64decode(dialogue.pop(k), validate=True)
            for k in ("robot_audio", "participant_audio")
        ]
        with wave.open(str(audio_path), "wb") as output:
            output.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
            for index, data in enumerate(waveforms):
                with wave.open(io.BytesIO(data)) as voice:
                    if index:
                        output.writeframes(b"\0\0" * 24000)
                    output.writeframes(voice.readframes(voice.getnframes()))
        transcript_path.write_text(json.dumps(dialogue, indent=2, ensure_ascii=False))
    outcome = f"Fictional exercise. Cerber asked: {dialogue['robot_question']} Gradium transcribed the staged reply: {dialogue['participant_reply']}"
    return {
        "person_tag": trace["person_tag"],
        "reported_incident": trace["reported_incident"],
        "approach": trace["approach"],
        "mission_id": trace["mission_id"],
        "search": trace["search"],
        **media,
        "audio_path": str(audio_path),
        "transcript": dialogue,
        "conversation_outcome": outcome[:400],
    }
