"""The app's voice link (phone/MedbotPhone/Audio/) against a real MediaMTX: Opus in RTP, Apple's Opus coder,
the RTSP sender and listener, and medbot's own reader and sender on the other end.

phone/Tests/VoiceSample is the app's code with a made-up tone in place of the microphone and the loudspeaker.
MediaMTX runs with medbot's mediamtx.yml on a port of its own, on loopback, without the camera path. Needs swiftc
on macOS and MediaMTX in .tools/ (./scripts/get-mediamtx.sh); the browser-like sender needs ffmpeg with libopus.
Nothing here uses a microphone, a loudspeaker, a phone or the robot.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import yaml

from medbot import voice
from medbot.video import MEDIAMTX, MEDIAMTX_CONFIG
from medbot.voice.ogg import OggPackets, samples
from medbot.voice.robot import FLUSH_SAMPLES
from medbot.voice.rtsp import NotThere, Publisher, opus_packets

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "phone" / "MedbotPhone"
SOURCES = [*sorted((APP / "Audio").glob("*.swift")), APP / "Video" / "RTP.swift", *sorted((APP / "Wire").glob("*.swift")),
           ROOT / "phone" / "Tests" / "VoiceSample" / "main.swift"]  # fmt: skip
PHONE_PATHS = (voice.MIC, voice.SPEAKER, voice.ROBOT, voice.ROBOT_AHEAD)

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin" or shutil.which("swiftc") is None,
    reason="needs the Swift compiler on macOS",
)
needs_mediamtx = pytest.mark.skipif(not MEDIAMTX.exists(), reason="MediaMTX is missing: run ./scripts/get-mediamtx.sh")


def has_libopus() -> bool:
    if shutil.which("ffmpeg") is None:
        return False
    encoders = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    return "libopus" in encoders


@pytest.fixture(scope="module")
def sample(tmp_path_factory) -> Path:
    binary = tmp_path_factory.mktemp("voice") / "voice-sample"
    subprocess.run(["swiftc", "-swift-version", "6", "-o", str(binary), *map(str, SOURCES)], check=True)
    return binary


def run(sample: Path, *args: str) -> dict:
    out = subprocess.run([str(sample), *args], check=True, capture_output=True, text=True, timeout=60).stdout
    return json.loads(out.splitlines()[-1])


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def mediamtx(tmp_path: Path, as_the_phone: bool = False):
    """medbot's mediamtx.yml on a free port, on loopback, with no camera, WebRTC or API.

    Loopback here sends and hears every sound path with no password, as medbot does with its own: these tests are
    about the sound. Who may do what, with which password, is tests/test_mediamtx_auth.py.
    as_the_phone: 127.0.0.1 gets the rights the phone gets from the network, and only those.
    """
    config = yaml.safe_load(MEDIAMTX_CONFIG.read_text())
    port = free_port()
    config["rtspAddress"] = f"127.0.0.1:{port}"
    config["webrtc"] = config["api"] = False
    config["paths"].pop("cam")  # its source is the robot's camera: never opened from a test
    *laptop_users, phone = config["authInternalUsers"]  # medbot, reader, loopback, then the phone (mediamtx.yml)
    if as_the_phone:
        for user in laptop_users:
            user["ips"] = ["::1"]
        phone["ips"] = ["127.0.0.1"]
    else:
        loopback = next(u for u in laptop_users if u["user"] == "any")
        loopback["permissions"] += [{"action": a, "path": p} for p in PHONE_PATHS for a in ("publish", "read")]
    (tmp_path / "mediamtx.yml").write_text(yaml.safe_dump(config))
    proc = subprocess.Popen([str(MEDIAMTX), str(tmp_path / "mediamtx.yml")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return proc, f"rtsp://127.0.0.1:{port}"
        time.sleep(0.05)
    proc.terminate()
    raise RuntimeError("MediaMTX did not start")


@pytest.fixture
def server(tmp_path):
    proc, url = mediamtx(tmp_path)
    yield url
    proc.terminate()
    proc.wait(10)


@pytest.fixture
def phone_server(tmp_path):
    proc, url = mediamtx(tmp_path, as_the_phone=True)
    yield url
    proc.terminate()
    proc.wait(10)


def later(seconds: float, work) -> threading.Thread:
    def go() -> None:
        time.sleep(seconds)
        work()

    thread = threading.Thread(target=go)
    thread.start()
    return thread


def python_sends(url: str, hertz: int, seconds: float) -> None:
    """medbot's own sender (the robot's voice, voice/robot.py): Opus packets from an Ogg file, at their own pace."""
    ogg = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", f"sine=frequency={hertz}:sample_rate=48000",
         "-t", str(seconds), "-ac", "1", "-c:a", "libopus", "-b:a", "24k", "-frame_duration", "20", "-f", "ogg", "-"],
        capture_output=True, check=True,
    ).stdout  # fmt: skip

    async def send() -> None:
        out = await Publisher.open(url)
        start, at = time.monotonic(), 0.0
        for packet in OggPackets().feed(ogg):
            size = samples(packet) or 960
            out.send(packet, size)
            at += size / 48_000
            await asyncio.sleep(max(0.0, start + at - time.monotonic()))
        await out.close()

    asyncio.run(send())


def python_reads(url: str, seconds: float) -> list[int]:
    """medbot's own reader (the interview's, voice/interview.py): the sequence numbers that came."""
    got: list[int] = []

    async def read() -> None:
        while True:
            try:
                async for sequence, _, _ in opus_packets(url):
                    got.append(sequence)
            except NotThere:
                await asyncio.sleep(0.2)

    async def main() -> None:
        try:
            await asyncio.wait_for(read(), seconds)
        except asyncio.TimeoutError:
            pass

    asyncio.run(main())
    return got


# The pieces, with no network.


def test_rtp_packets_carry_opus_on_a_48_khz_clock(sample):
    lines = subprocess.run([str(sample), "units"], check=True, capture_output=True, text=True).stdout.splitlines()
    got = {line["case"]: line for line in map(json.loads, lines)}
    rtp = got["rtp"]
    # Version 2, payload type 111, sequence 0xffff, timestamp 0xffffff00, the source, the payload.
    assert rtp["first"] == "806fffffffffff0001020304aabb"
    assert rtp["second"] == "80ef0000000002c001020304fcfffe"  # the marker; both numbers wrapped; 960 more
    assert rtp["sequence"] == 1 and rtp["timestamp"] == (0xFFFFFF00 + 4 * 960) % 2**32  # two frames skipped still count
    parse = got["parse"]
    assert parse["plain_payload"] == "aabb" and parse["plain_type"] == 111 and parse["plain_sequence"] == 0xFFFF
    # A browser's packet: one more source, a header extension and padding around the sound.
    assert parse["dressed_payload"] == "112233" and parse["dressed_marker"] and parse["dressed_timestamp"] == 960
    assert parse["short"] and parse["not_v2"]


def test_the_sdp_names_opus_and_the_reader_finds_it_beside_a_picture(sample):
    lines = subprocess.run([str(sample), "units"], check=True, capture_output=True, text=True).stdout.splitlines()
    sdp = next(line for line in map(json.loads, lines) if line["case"] == "sdp")
    assert "m=audio 0 RTP/AVP 111\r\na=rtpmap:111 opus/48000/2\r\n" in sdp["sdp"]  # RFC 7587, as voice/rtsp.py's Publisher
    assert (sdp["ours_type"], sdp["ours_control"]) == (111, "trackID=0")
    assert (sdp["browser_type"], sdp["browser_control"]) == (111, "trackID=1")  # the sound, not the picture before it
    assert sdp["pcmu"]  # no Opus, no track: PCMA and PCMU are not taken
    assert sdp["url_relative"] == sdp["url_slash"] == "rtsp://h:1/p/trackID=1"
    assert sdp["url_whole"] == "rtsp://h:1/p/x" and sdp["url_none"] == "rtsp://h:1/p"


def test_the_connection_is_split_into_answers_frames_and_requests_whatever_the_pieces(sample):
    lines = subprocess.run([str(sample), "units"], check=True, capture_output=True, text=True).stdout.splitlines()
    inbox = next(line for line in map(json.loads, lines) if line["case"] == "inbox")
    assert inbox["items"] == [
        "answer 200 OK session=abc;timeout=60 body=body",
        "frame 1 010203",
        "request OPTIONS * RTSP/1.0",
        "answer 404 Not Found session= body=",
    ]


def test_playout_waits_after_a_gap_and_drops_what_is_too_late(sample):
    lines = subprocess.run([str(sample), "units"], check=True, capture_output=True, text=True).stdout.splitlines()
    playout = next(line for line in map(json.loads, lines) if line["case"] == "playout")
    assert playout["given"] == [[], [], [1, 2, 3], [4], [5], []]  # 3 to start; at most 5 waiting to be played
    assert playout["dropped"] == 1
    assert playout["after_gap"] == [[], [], [7, 8, 9]]  # all played: it waits for 3 again
    assert playout["queued"] == 3


def test_a_late_voice_catches_up_in_its_pauses_and_silence_never_starts_the_playing(sample):
    lines = subprocess.run([str(sample), "units"], check=True, capture_output=True, text=True).stdout.splitlines()
    calm = next(line for line in map(json.loads, lines) if line["case"] == "playout_keep")
    # 1 is quiet with nothing to play: left out. 3 is quiet inside a start: kept. 5 is quiet with 3 waiting: left out.
    assert calm["given"] == [[], [], [2, 3], [4], [], [6]]
    assert (calm["skipped"], calm["dropped"], calm["queued"]) == (2, 0, 3)


def test_the_phone_sees_the_cut_of_a_line_sent_ahead(sample):
    lines = subprocess.run([str(sample), "units"], check=True, capture_output=True, text=True).stdout.splitlines()
    flush = next(line for line in map(json.loads, lines) if line["case"] == "flush")
    assert flush["cuts"] == [False, False, False, True, False, False]  # 10 s forward is a cut; 2 s forward is not
    assert flush["back"] is False and flush["after_reset"] is False  # a clock that goes back, a new sender: not a cut


def test_apples_opus_coder_keeps_a_tone(sample):
    lines = subprocess.run([str(sample), "units"], check=True, capture_output=True, text=True).stdout.splitlines()
    coder = next(line for line in map(json.loads, lines) if line["case"] == "coder")
    assert coder["packets"] == 50 and coder["largest"] < 200  # 1 s of 20 ms frames, small at 24 kbit/s
    assert abs(coder["pitch"] - 440) <= 5
    assert 0.15 < coder["level"] < 0.25  # 0.3 peak: 0.21 root mean square
    assert coder["silence_samples"] == 960  # the browser's silent packet is 20 ms
    assert coder["wrong_size"]


def test_the_link_runs_where_the_laptop_hears_the_phone_and_never_beside_the_interview(sample):
    lines = subprocess.run([str(sample), "units"], check=True, capture_output=True, text=True).stdout.splitlines()
    rules = next(line for line in map(json.loads, lines) if line["case"] == "rules")
    assert rules["first_heard"] == "on laptop.wifi"
    assert rules["stays"] == "on laptop.tailnet"  # where it is, while that address is heard
    assert rules["moves"] == "on laptop.wifi"  # that address is not heard any more: to one that is
    assert rules["switch_off"] == "off Off."
    assert rules["interview"] == "off Paused: the phone talks to the person by itself."  # the interview without connection wins
    assert rules["no_mic"].startswith("off The microphone is not allowed")
    assert rules["stopped"] == "off Starts with Connect."
    assert rules["peer"].startswith("off Needs the laptop's address")
    assert rules["nobody_hears"] == "off Waits until the laptop hears the phone."
    assert rules["nobody_hears_stays"] == "on laptop.wifi"  # it tries again there by itself


# Against MediaMTX.


@needs_mediamtx
@pytest.mark.skipif(not has_libopus(), reason="needs ffmpeg with libopus")
def test_the_phone_hears_a_browser_like_sender_that_comes_after_it(sample, server):
    url = f"{server}/{voice.SPEAKER}"
    # A stereo Opus stream with its own payload type, as a browser's may be. It starts 1.5 s after the phone listens.
    ffmpeg = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-re", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
              "-t", "5", "-ac", "2", "-c:a", "libopus", "-b:a", "32k", "-f", "rtsp", "-rtsp_transport", "tcp", url]  # fmt: skip
    sender = later(1.5, lambda: subprocess.run(ffmpeg, check=True, timeout=30))
    got = run(sample, "listen", url, "7.5")
    sender.join()
    assert got["states"][0] == f'not connected: Nobody speaks on "{voice.SPEAKER}" now. Trying again.'
    assert any(s.startswith("listening to ") for s in got["states"])
    # It asks again every 2 s (RTSPSound.retryDelay): it may come up to 2 s after the sender. Then it misses nothing.
    assert got["packets"] >= 140 and got["gaps"] == 0  # 3 s or more of 20 ms frames; TCP loses none
    assert abs(got["pitch"] - 440) <= 8 and got["level"] > 0.03
    assert got["losses"] == 1  # the sender left once


@needs_mediamtx
def test_the_phones_microphone_reaches_medbots_interview_reader(sample, server):
    url = f"{server}/{voice.MIC}"
    read: list[list[int]] = []
    reader = later(0.5, lambda: read.append(python_reads(url, 4)))
    listened: list[dict] = []
    listener = later(0.5, lambda: listened.append(run(sample, "listen", url, "4")))
    sent = run(sample, "send", url, "5", "660")
    reader.join()
    listener.join()
    assert sent["live"] and sent["error"] == "" and sent["dropped"] == 0
    assert sent["packets"] >= sent["frames"] - 10  # the first frames before the path is open are not sent
    sequences = read[0]
    assert len(sequences) >= 150
    assert all(b == (a + 1) % 65536 for a, b in zip(sequences, sequences[1:]))
    assert listened[0]["types"] == [111] and abs(listened[0]["pitch"] - 660) <= 5


@needs_mediamtx
@pytest.mark.skipif(not has_libopus(), reason="needs ffmpeg with libopus")
def test_the_robots_voice_from_medbots_sender_reaches_the_phone(sample, server):
    url = f"{server}/{voice.ROBOT}"
    sender = later(1.0, lambda: python_sends(url, 880, 4))
    got = run(sample, "listen", url, "6.5")
    sender.join()
    assert got["packets"] >= 90 and got["gaps"] == 0 and got["types"] == [111]  # up to 2 s late, as above
    assert abs(got["pitch"] - 880) <= 8


@needs_mediamtx
def test_a_line_sent_ahead_of_its_time_passes_mediamtx_whole_with_the_senders_clock(server):
    url = f"{server}/{voice.ROBOT_AHEAD}"
    speech, silence = bytes([0x78]) + b"\x02" * 40, b"\xfc\xff\xfe"

    async def go() -> list[tuple[int, bytes]]:
        got: list[tuple[int, bytes]] = []

        async def read() -> None:
            while True:
                try:
                    async for _, timestamp, payload in opus_packets(url):
                        got.append((timestamp, payload))
                except NotThere:
                    await asyncio.sleep(0.1)

        reader = asyncio.create_task(read())
        out = await Publisher.open(url)
        for _ in range(250):  # silence at its own pace until the listener is there
            out.send(silence, 960)
            await asyncio.sleep(0.02)
            if got:
                break
        for at in range(0, 500, 25):  # 10 s of sound in 1 s, as voice/robot.py sends a line (AHEAD_BURST, AHEAD_GAP_S)
            for _ in range(25):
                out.send(speech, 960)
            await asyncio.sleep(0.05)
        out.skip(FLUSH_SAMPLES)  # the line is cut
        out.send(silence, 960)
        for _ in range(300):
            if got and got[-1][1] == silence and sum(1 for _, p in got if p == speech) == 500:
                break
            await asyncio.sleep(0.02)
        reader.cancel()
        await out.close()
        return got

    got = asyncio.run(go())
    first = next(i for i, (_, payload) in enumerate(got) if payload == speech)
    line = got[first - 1 :]
    assert [p for _, p in line] == [silence] + [speech] * 500 + [silence]  # none lost, none added, in order
    steps = [(b[0] - a[0]) & 0xFFFFFFFF for a, b in zip(line, line[1:])]
    assert steps == [960] * 500 + [FLUSH_SAMPLES + 960]  # the clock is the sender's own: the phone sees the cut


@needs_mediamtx
def test_from_the_network_the_phone_gets_its_sound_paths_and_nothing_else(sample, phone_server):
    # 127.0.0.1 has here what the phone has from the wifi, the cable or the tailnet.
    sent = run(sample, "send", f"{phone_server}/{voice.MIC}", "1.5", "660")
    assert sent["live"] and sent["packets"] > 0

    async def refused(coro) -> str:
        try:
            await coro
        except NotThere as e:
            return str(e)
        return "taken"

    async def first(url: str):
        async for _ in opus_packets(url):
            break

    async def checks() -> list[str]:
        return [
            await refused(Publisher.open(f"{phone_server}/{voice.SPEAKER}")),  # the operator's line is the operator's
            await refused(Publisher.open(f"{phone_server}/{voice.ROBOT}")),
            await refused(Publisher.open(f"{phone_server}/{voice.ROBOT_AHEAD}")),
            await refused(Publisher.open(f"{phone_server}/fake")),  # a picture in place of the camera's
            await refused(first(f"{phone_server}/{voice.MIC}")),  # what the person says is the laptop's to hear
            await refused(first(f"{phone_server}/fake")),
        ]

    assert asyncio.run(checks()) == ["ANNOUNCE answered 401"] * 4 + ["DESCRIBE answered 401"] * 2
    # Listening to the operator and the robot is let in: nobody speaks there, so 404 and not 401.
    for path in (voice.SPEAKER, voice.ROBOT, voice.ROBOT_AHEAD):
        got = run(sample, "listen", f"{phone_server}/{path}", "0.5")
        assert got["states"] == [f'not connected: Nobody speaks on "{path}" now. Trying again.']
    # A sender the server refuses is told why.
    got = run(sample, "send", f"{phone_server}/{voice.SPEAKER}", "0.5", "440")
    assert not got["live"] and "401" in got["error"] and "MediaMTX must allow this phone" in got["error"]


def test_the_config_lets_the_network_in_to_the_phones_paths_only():
    config = yaml.safe_load(MEDIAMTX_CONFIG.read_text())
    api_user, reader, laptop, phone = config["authInternalUsers"]  # medbot first, then the recorder: tests/test_mediamtx_auth.py
    assert laptop["ips"] == ["127.0.0.1", "::1"]
    assert sorted((p["action"], p.get("path")) for p in phone["permissions"]) == [
        ("publish", voice.MIC), ("read", voice.ROBOT), ("read", voice.ROBOT_AHEAD), ("read", voice.SPEAKER),
    ]  # fmt: skip
    assert all(ip.startswith(("10.", "172.16.", "192.168.", "169.254.", "100.64.", "fd00:", "fe80:")) for ip in phone["ips"])
    assert set(PHONE_PATHS) <= set(config["paths"])
