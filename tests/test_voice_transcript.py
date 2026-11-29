"""The interview as text (issue #6): the Ogg wrapper, the RTSP reader, the turns, the file, the routes.

Nothing here reaches Gradium, the keychain or a real MediaMTX: the service is
a fake, the sound paths are queues, and the one real socket is to a server
this file starts on this laptop.
"""

from __future__ import annotations

import asyncio
import json
import stat
import struct

import pytest
import websockets
from fastapi.testclient import TestClient

from medbot.app import create_app
from medbot.lite3 import FullStick, Lite3Link
from medbot.voice import interview as iv
from medbot.voice import ogg, rtsp, stt
from medbot.voice.interview import MEDIC, ROBOT, SCENE, SILENCE, Interview, Transcripts

HOST = {"host": "127.0.0.1:8000"}
OPUS = bytes([0x78]) + b"\x01" * 40  # an Opus packet: one frame of 20 ms, 41 bytes


# --- Ogg ------------------------------------------------------------------------------------


def slow_crc(data: bytes) -> int:
    """Ogg's CRC written the long way, bit by bit, to check the table against."""
    r = 0
    for byte in data:
        r ^= byte << 24
        for _ in range(8):
            r = ((r << 1) ^ 0x04C11DB7) & 0xFFFFFFFF if r & 0x80000000 else (r << 1) & 0xFFFFFFFF
    return r


def pages(stream: bytes) -> list[dict]:
    """Take an Ogg stream apart: each page's kind, granule, number and packet. Fails on a page that is not whole."""
    out, at = [], 0
    while at < len(stream):
        assert stream[at : at + 4] == b"OggS", f"no page at {at}"
        version, kind, granule, serial, number, crc, segments = struct.unpack("<BBqIIIB", stream[at + 4 : at + 27])
        lacing = stream[at + 27 : at + 27 + segments]
        size = sum(lacing)
        end = at + 27 + segments + size
        page = stream[at:end]
        assert version == 0 and len(page) == 27 + segments + size
        assert slow_crc(page[:22] + bytes(4) + page[26:]) == crc, "the page's checksum is wrong"
        assert lacing[-1] < 255, "the packet does not end on this page"
        out.append({"kind": kind, "granule": granule, "serial": serial, "number": number, "packet": page[27 + segments :]})
        at = end
    return out


def test_an_ogg_stream_starts_with_its_two_heads_and_numbers_its_pages():
    stream = ogg.OggOpus(serial=0xDEADBEEF, channels=2)
    got = pages(stream.head() + stream.page(OPUS, 960) + stream.page(OPUS, 1920))
    assert [p["number"] for p in got] == [0, 1, 2, 3] and {p["serial"] for p in got} == {0xDEADBEEF}
    assert got[0]["kind"] == 2 and got[0]["packet"] == b"OpusHead" + struct.pack("<BBHIhB", 1, 2, 0, 48000, 0, 0)
    assert got[1]["packet"].startswith(b"OpusTags") and got[1]["kind"] == 0
    assert [p["granule"] for p in got] == [0, 0, 960, 1920] and got[2]["packet"] == OPUS


@pytest.mark.parametrize("size", [1, 3, 254, 255, 256, 510, 1275])
def test_a_packet_of_any_size_comes_back_whole(size):
    packet = bytes(range(256)) * 5
    got = pages(ogg.OggOpus(serial=1).page(packet[:size], 960))
    assert got[0]["packet"] == packet[:size]  # 255 and 510 need a last lacing value of 0


def test_the_checksum_is_oggs_and_not_zlibs():
    import zlib

    assert ogg.crc(b"OggS") == slow_crc(b"OggS") != zlib.crc32(b"OggS")


@pytest.mark.parametrize(
    "packet, samples",
    [
        (b"\xfc\xff\xfe", 960),  # what a browser sends for silence: 20 ms
        (iv.SILENCE, iv.SILENCE_SAMPLES),
        (bytes([0x78]) + b"x", 960),  # 20 ms, one frame
        (bytes([0x79]) + b"xx", 1920),  # two frames
        (bytes([0x7B, 0x03]) + b"xxx", 2880),  # three frames, counted in the second byte
        (bytes([0x00]) + b"x", 480),  # 10 ms
        (bytes([0x18]) + b"x", 2880),  # 60 ms
        (bytes([0x80]) + b"x", 120),  # 2.5 ms
        (b"", 0),
        (bytes([0x7B]), 0),  # says "count follows" and has none
    ],
)
def test_how_much_sound_a_packet_holds(packet, samples):
    assert ogg.samples(packet) == samples


# --- RTP and RTSP ----------------------------------------------------------------------------


def rtp(sequence: int, timestamp: int, payload: bytes, *, sources: int = 0, extension: bytes | None = None, padding: int = 0) -> bytes:
    first = 0x80 | sources | (0x10 if extension is not None else 0) | (0x20 if padding else 0)
    out = struct.pack(">BBHII", first, 111, sequence, timestamp, 0x1234) + bytes(4 * sources)
    if extension is not None:
        out += struct.pack(">HH", 0xBEDE, len(extension) // 4) + extension
    out += payload
    if padding:
        out += bytes(padding - 1) + bytes([padding])
    return out


def test_the_payload_is_found_behind_whatever_the_header_carries():
    assert rtsp.rtp_payload(rtp(7, 960, OPUS)) == (7, 960, OPUS)
    assert rtsp.rtp_payload(rtp(8, 1920, OPUS, extension=b"\x10\x05\x00\x00")) == (8, 1920, OPUS)  # a browser sends one with every packet
    assert rtsp.rtp_payload(rtp(9, 2880, OPUS, sources=2, extension=b"\x00" * 8, padding=4)) == (9, 2880, OPUS)
    assert rtsp.rtp_payload(rtp(1, 0, OPUS)[:11]) is None
    assert rtsp.rtp_payload(b"\x00" + rtp(1, 0, OPUS)[1:]) is None  # not version 2
    assert rtsp.rtp_payload(rtp(1, 0, b"", extension=b"\x00" * 4)[:14]) is None  # the extension is cut off


SDP = "v=0\r\ns= \r\nm=audio 0 RTP/AVP 96\r\na=control:trackID=0\r\na=rtpmap:96 opus/48000/2\r\na=fmtp:96 sprop-stereo=1\r\n"


async def fake_rtsp(after_play, describe: int = 200, sdp: str = SDP):
    """A server that answers as MediaMTX does, and after PLAY sends what the test gives. Returns (url, what it was asked, close)."""
    asked: list[str] = []

    async def serve(reader, writer):
        try:
            while True:
                head = (await reader.readuntil(b"\r\n\r\n")).decode()
                method, target = head.split(" ")[:2]
                cseq = next(line.split(":")[1].strip() for line in head.split("\r\n") if line.lower().startswith("cseq"))
                asked.append(f"{method} {target}")
                if method == "DESCRIBE":
                    body = sdp.encode() if describe == 200 else b""
                    writer.write(f"RTSP/1.0 {describe} X\r\nCSeq: {cseq}\r\nContent-Base: {target}/\r\nContent-Length: {len(body)}\r\n\r\n".encode() + body)
                elif method == "SETUP":
                    assert "interleaved=0-1" in head
                    writer.write(f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\nSession: abc123;timeout=60\r\n\r\n".encode())
                elif method == "PLAY":
                    assert "Session: abc123" in head
                    writer.write(f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\n\r\n".encode())
                    for piece in after_play:
                        writer.write(piece)
                    await writer.drain()
                    break
        finally:
            writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    return f"rtsp://127.0.0.1:{server.sockets[0].getsockname()[1]}/phone-mic", asked, server.close


def framed(channel: int, data: bytes) -> bytes:
    return b"$" + struct.pack(">BH", channel, len(data)) + data


async def test_the_reader_plays_the_path_and_gives_its_opus_packets():
    sent = [
        framed(0, rtp(1, 0, OPUS, extension=b"\x00" * 4)),
        framed(1, b"\x80\xc8" + bytes(26)),  # a report, not sound
        b"RTSP/1.0 200 OK\r\nCSeq: 9\r\n\r\n",  # the answer to a keep-alive, between two packets
        framed(0, rtp(2, 960, b"\xfc\xff\xfe")),
    ]
    url, asked, close = await fake_rtsp(sent)
    got = []
    with pytest.raises(rtsp.Lost):  # the server closes after what it had: the sound has stopped
        async for packet in rtsp.opus_packets(url):
            got.append(packet)
    close()
    assert got == [(1, 0, OPUS), (2, 960, b"\xfc\xff\xfe")]
    assert asked == [f"DESCRIBE {url}", f"SETUP {url}/trackID=0", f"PLAY {url}/"]


async def test_a_path_nobody_sends_on_is_not_there():
    url, _, close = await fake_rtsp([], describe=404)
    with pytest.raises(rtsp.NotThere):
        async for _ in rtsp.opus_packets(url):
            pass
    close()
    with pytest.raises(rtsp.NotThere):  # and neither is a server that is not up
        async for _ in rtsp.opus_packets("rtsp://127.0.0.1:9/phone-mic"):
            pass


async def test_a_path_with_no_opus_sound_is_not_read():
    url, asked, close = await fake_rtsp([], sdp="v=0\r\nm=video 0 RTP/AVP 96\r\na=control:trackID=0\r\na=rtpmap:96 H264/90000\r\n")
    with pytest.raises(rtsp.NotThere):
        async for _ in rtsp.opus_packets(url):
            pass
    close()
    assert asked == [f"DESCRIBE {url}"]


# --- the turns -------------------------------------------------------------------------------


def said(interview: Interview, channel: str, at: float, *words: str, close: bool = True) -> None:
    for i, word in enumerate(words):
        interview.word(channel, word, at + i * 0.3)
        interview.spoke_until(channel, at + i * 0.3 + 0.25)
    if close:
        interview.close(channel)


def test_turns_are_in_the_order_they_were_spoken_across_the_two_channels():
    it = Interview(1000.0, "en", "fake")
    said(it, MEDIC, 1001.0, "Can", "you", "hear", "me?", close=False)
    said(it, SCENE, 1003.0, "Yes.", close=False)  # the person starts before the operator's turn is closed
    it.close(MEDIC), it.close(SCENE)
    assert [(t["channel"], t["text"]) for t in it.turns] == [(MEDIC, "Can you hear me?"), (SCENE, "Yes.")]
    assert [t["id"] for t in it.turns] == ["t_1", "t_2"] and all(t["final"] for t in it.turns)


def test_a_first_word_the_service_puts_at_second_zero_is_put_where_it_ended():
    """Seen with Gradium: the first word of a stream starts at 0.0, however long the silence before it."""
    it = Interview(1000.0, "en", "fake")
    began = 1000.0  # both streams began here
    said(it, MEDIC, began + 4.0, "Where", "does", "it", "hurt?")
    it.word(SCENE, "My", began + 0.0)  # the person's first word, spoken at about 9 s, given second 0
    it.spoke_until(SCENE, began + 9.3)
    it.word(SCENE, "leg.", began + 9.3)
    it.spoke_until(SCENE, began + 9.7)
    it.close(SCENE)
    assert [t["channel"] for t in it.turns] == [MEDIC, SCENE]  # not the answer before its question
    assert it.turns[1]["started"] == pytest.approx(began + 9.3 - iv.LONGEST_WORD_S) and it.turns[1]["text"] == "My leg."


def test_the_file_is_what_assess_reads_and_keeps_the_words_as_they_came():
    it = Interview(1000.0, "en", "fake")
    said(it, SCENE, 1001.0, "Hello?", "Is", "anyone", "there?")  # before any question
    said(it, MEDIC, 1005.0, "This", "is", "the", "operator.")
    said(it, MEDIC, 1009.0, "Can", "you", "hear", "me?")  # two turns of the operator: one question
    said(it, SCENE, 1012.0, "yes,", "I", "can.")
    said(it, SCENE, 1016.0, "My", "leg", "hurts.")
    said(it, MEDIC, 1020.0, "Can", "you", "move", "it?")  # nobody answers
    said(it, SCENE, 1030.0, "still", "talking", close=False)  # a turn that is not whole is in no file
    it.ended = 1040.0
    file = it.as_file()
    assert file["schema"] == "medbot.interview/1" and file["id"] == "iv_19700101T001640Z" and file["provider"] == "fake"
    assert file["text"] == "Said by the person before any question: Hello? Is anyone there?"
    assert file["qa"] == [{"question": "This is the operator. Can you hear me?", "answer": "yes, I can. My leg hurts."}]
    # A question with no answer is in no pair: an empty answer would say "did not answer", and silence is unknown.
    assert file["unanswered"] == ["Can you move it?"] and all(pair["answer"] for pair in file["qa"])
    assert [t["channel"] for t in file["turns"]] == [SCENE, MEDIC, MEDIC, SCENE, SCENE, MEDIC]
    assert file["turns"][0] == {"id": "t_1", "channel": SCENE, "started": "1970-01-01T00:16:41.000Z", "ended": "1970-01-01T00:16:42.150Z", "text": "Hello? Is anyone there?"}
    json.dumps(file)  # nothing in it that JSON cannot carry


def test_a_question_that_met_silence_is_not_made_one_with_the_next():
    """Joined, "Are you allergic to anything? I am still here. Can you hear me?" has the answer "yes", and a line the
    medic cut off is one question with its own repeat: no question ever shows as not answered."""
    it = Interview(1000.0, "en", "fake")
    for at, long, channel, text in [
        (1, 2, ROBOT, "Are you allergic to anything?"),
        (18, 3, ROBOT, "I am still here. Can you hear me? Say something if you can."),  # 15 s of silence after the question
        (22, 1, SCENE, "yes"),
        (30, 1, ROBOT, "Where does it hurt, Ja…"),  # the medic spoke over it
        (31, 2, MEDIC, "Jane, this is the medic."),
        (33 + iv.SAME_QUESTION_S - 0.5, 1, MEDIC, "Stay where you are."),  # a breath between two sentences: one turn each
        (33.5 + iv.SAME_QUESTION_S + 8.5, 2, ROBOT, "Where does it hurt, Jane?"),  # the robot again, when the medic has been silent for a while
        (60, 1, SCENE, "my leg"),
        (70, 2, MEDIC, "Can you move it?"),
        (72 + iv.SAME_QUESTION_S + 0.5, 2, MEDIC, "Can you move your leg?"),  # asked again after a silence: another question
    ]:
        it.word(channel, text, 1000.0 + at)
        it.close(channel, 1000.0 + at + long)
    file = it.as_file()
    assert file["qa"] == [
        {"question": "I am still here. Can you hear me? Say something if you can.", "answer": "yes"},
        {"question": "Where does it hurt, Jane?", "answer": "my leg"},
    ]
    assert file["unanswered"] == ["Are you allergic to anything?", "Where does it hurt, Ja… Jane, this is the medic. Stay where you are.", "Can you move it?", "Can you move your leg?"]
    assert 2.0 < iv.SAME_QUESTION_S < 8.0  # over the pause that parts two turns (GAP_S), under the wait before the robot speaks after the medic (robot.TAKE_OVER_S)


# --- the listeners, with a fake service and fake paths ---------------------------------------------


class FakeSession:
    def __init__(self, language: str):
        self.language, self.sent, self.closed = language, [], False
        self.heard: asyncio.Queue = asyncio.Queue()

    async def send(self, data: bytes) -> None:
        self.sent.append(data)

    async def events(self):
        while True:
            event = await self.heard.get()
            if isinstance(event, Exception):
                raise event
            if event is None:
                return
            yield event

    async def close(self) -> None:
        self.closed = True

    def pages(self) -> list[dict]:
        return pages(b"".join(self.sent))


class FakeService:
    name = "fake"

    def __init__(self):
        self.sessions: list[FakeSession] = []
        self.refuse: str | None = None
        self.asked = 0  # how often a stream was asked for
        self.hold: asyncio.Event | None = None  # a service that is slow to open: it answers when this is set

    async def open(self, language: str) -> FakeSession:
        self.asked += 1
        if self.hold is not None:
            await self.hold.wait()
        if self.refuse:
            raise stt.Refused(self.refuse)
        self.sessions.append(FakeSession(language))
        return self.sessions[-1]


@pytest.fixture
def paths(monkeypatch):
    """The two sound paths as queues: put (timestamp, packet) or an exception. A path with no queue has no sender."""
    queues: dict[str, asyncio.Queue] = {}

    async def fake_packets(url: str):
        queue = queues.get(url.rsplit("/", 1)[-1])
        if queue is None:
            raise rtsp.NotThere("nobody sends")
        sequence = 0
        while True:
            item = await queue.get()
            if isinstance(item, Exception):
                raise item
            sequence += 1
            yield sequence, item[0], item[1]

    monkeypatch.setattr(iv, "opus_packets", fake_packets)
    monkeypatch.setattr(iv, "RETRY_S", 0.01)
    monkeypatch.setattr(iv, "REFUSED_S", 0.01)
    return queues


@pytest.fixture
def service(monkeypatch):
    fake = FakeService()
    monkeypatch.setattr(stt, "make_provider", lambda: fake)
    return fake


async def until(check, seconds: float = 2.0):
    for _ in range(int(seconds / 0.01)):
        if check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("it did not happen in time")


async def test_an_interview_from_the_first_packet_to_the_saved_file(tmp_path, paths, service):
    logged = []
    paths["phone-mic"], paths["phone-speaker"] = asyncio.Queue(), asyncio.Queue()
    t = Transcripts(tmp_path / "interviews", lambda kind, data: logged.append((kind, data)))
    await t.start()
    assert t.on and t.states == {SCENE: "waiting", MEDIC: "waiting"} and service.sessions == []  # no stream is open, or paid for, before a packet
    for n in range(8):
        paths["phone-mic"].put_nowait((5000 + 960 * n, OPUS))
    await until(lambda: service.sessions and len(service.sessions[0].pages()) >= 10)
    scene = service.sessions[0]
    assert t.states[SCENE] == "listening" and t.states[MEDIC] == "waiting" and scene.language == "en"
    got = scene.pages()[:10]
    assert got[0]["packet"].startswith(b"OpusHead") and got[1]["packet"].startswith(b"OpusTags")
    assert [p["packet"] for p in got[2:]] == [OPUS] * 8 and [p["granule"] for p in got[2:]] == [960 * n for n in range(1, 9)]

    scene.heard.put_nowait(("word", "My", 0.5))
    scene.heard.put_nowait(("end", 0.8))
    scene.heard.put_nowait(("word", "leg", 0.8))
    await until(lambda: t.snapshot()["turns"])
    assert t.snapshot()["turns"] == [{"id": "t_1", "channel": SCENE, "text": "My leg", "final": False, "started": pytest.approx(t.interview.turns[0]["started"], abs=0.001)}]
    assert t.file is None  # a turn still being spoken is on the screen and in no file
    scene.heard.put_nowait(("end", 1.1))
    scene.heard.put_nowait(("heard", 1.1 + iv.GAP_S - 0.1))  # not long enough yet
    scene.heard.put_nowait(("word", "hurts.", 2.9))
    scene.heard.put_nowait(("end", 3.3))
    scene.heard.put_nowait(("heard", 3.3 + iv.GAP_S))
    await until(lambda: t.file is not None)
    saved = json.loads(t.file.read_text())
    assert [turn["text"] for turn in saved["turns"]] == ["My leg hurts."] and saved["ended"] is None
    assert stat.S_IMODE(t.file.stat().st_mode) == 0o600  # a person's words about their own state: this user only
    assert t.snapshot()["turns"][0]["final"] is True and t.snapshot()["file"] == t.file.name

    await t.stop()
    assert not t.on and scene.closed and t.states == {SCENE: "off", MEDIC: "off"}
    assert json.loads(t.file.read_text())["ended"] is not None and list((tmp_path / "interviews").iterdir()) == [t.file]
    kinds = [kind for kind, _ in logged]
    assert kinds == ["voice.interview_started", "voice.interview_saved"]
    assert logged[1][1] == {"interview_id": t.interview.id, "turns": 1, "scene_turns": 1, "medic_turns": 0, "robot_turns": 0, "chars": 13, "seconds": pytest.approx(0, abs=3), "saved": True}
    assert "leg" not in json.dumps(logged)  # the mission log says how much was said, never what


async def test_a_pause_in_the_packets_is_filled_with_silence(tmp_path, paths, service):
    """A muted sender sends few packets or none; the service counts only what it gets. The stream must run with the clock."""
    paths["phone-mic"] = asyncio.Queue()
    t = Transcripts(tmp_path, lambda *_: None)
    await t.start()
    paths["phone-mic"].put_nowait((0, OPUS))
    paths["phone-mic"].put_nowait((960 * 10, OPUS))  # nine packets' worth of nothing between the two
    await until(lambda: service.sessions and len(service.sessions[0].pages()) >= 13)
    got = service.sessions[0].pages()[2:13]
    assert [p["packet"] for p in got] == [OPUS] + [iv.SILENCE] * 9 + [OPUS]
    assert [p["granule"] for p in got] == [960 * n for n in range(1, 12)]
    # And with no packet at all, silence up to now (less a little, so a late packet finds its place free).
    before = len(service.sessions[0].pages())
    await asyncio.sleep(0.8)
    filled = service.sessions[0].pages()[before:]
    assert all(p["packet"] == iv.SILENCE for p in filled) and 10 <= len(filled) <= 45, len(filled)
    granules = [p["granule"] for p in service.sessions[0].pages()[2:]]
    assert granules == sorted(set(granules))
    await t.stop()
    assert t.file is None  # nothing was said: no file


async def test_a_new_sender_gets_a_new_stream_and_the_turn_in_hand_is_closed(tmp_path, paths, service):
    paths["phone-mic"] = asyncio.Queue()
    t = Transcripts(tmp_path, lambda *_: None)
    await t.start()
    for n in range(4):
        paths["phone-mic"].put_nowait((960 * n, OPUS))
    await until(lambda: len(service.sessions) == 1 and service.sessions[0].sent)
    service.sessions[0].heard.put_nowait(("word", "Help", 0.2))
    await until(lambda: t.snapshot()["turns"])
    paths["phone-mic"].put_nowait(rtsp.Lost("the phone went away"))
    await until(lambda: service.sessions[0].closed and t.snapshot()["turns"][0]["final"])
    paths["phone-mic"].put_nowait((77_000, OPUS))  # it is back, with another clock
    await until(lambda: len(service.sessions) == 2 and service.sessions[1].sent)
    assert service.sessions[1].pages()[0]["packet"].startswith(b"OpusHead")  # a new Ogg stream from its start
    assert service.sessions[1].pages()[0]["serial"] != service.sessions[0].pages()[0]["serial"]
    await t.stop()


async def test_a_stream_the_service_ends_is_opened_again(tmp_path, paths, service):
    paths["phone-mic"] = asyncio.Queue()
    t = Transcripts(tmp_path, lambda *_: None)
    await t.start()
    paths["phone-mic"].put_nowait((0, OPUS))
    await until(lambda: len(service.sessions) == 1)
    service.sessions[0].heard.put_nowait(None)  # its longest time is over

    async def sound_goes_on():
        for n in range(1, 400):
            paths["phone-mic"].put_nowait((960 * n, OPUS))
            await asyncio.sleep(0.01)

    going = asyncio.create_task(sound_goes_on())
    await until(lambda: len(service.sessions) == 2 and service.sessions[1].sent)
    going.cancel()
    assert service.sessions[0].closed and t.problem is None and t.states[SCENE] == "listening"
    await t.stop()


async def test_a_service_that_refuses_is_said_in_one_sentence(tmp_path, paths, service):
    paths["phone-mic"] = asyncio.Queue()
    service.refuse = "Gradium refused the key"
    t = Transcripts(tmp_path, lambda *_: None)
    await t.start()
    paths["phone-mic"].put_nowait((0, OPUS))
    await until(lambda: t.problem is not None)
    assert t.problem == "No transcript: Gradium refused the key." and t.snapshot()["channels"][SCENE] in ("refused", "waiting")
    service.refuse = None  # it is asked again, and when it takes the stream the sentence goes

    async def sound_goes_on():  # the path is read while the service refuses: what comes then is dropped, not kept for later
        for n in range(1, 400):
            paths["phone-mic"].put_nowait((960 * n, OPUS))
            await asyncio.sleep(0.01)

    going = asyncio.create_task(sound_goes_on())
    await until(lambda: t.states[SCENE] == "listening" and t.problem is None)
    going.cancel()
    await t.stop()


async def test_with_no_key_there_is_no_interview_and_the_card_is_told(tmp_path, paths, monkeypatch):
    monkeypatch.setattr(stt, "make_provider", lambda: None)
    t = Transcripts(tmp_path, lambda *_: None)
    await t.start()
    assert not t.on and t.problem == "No transcript: this laptop has no Gradium key." and t.snapshot()["turns"] == []
    await t.stop()  # nothing to stop, and it says nothing


async def test_the_interview_ends_by_itself_when_the_operators_path_is_silent(tmp_path, paths, service, monkeypatch):
    """The page was closed without End: the phone is still there, and nobody must pay to listen to it."""
    monkeypatch.setattr(iv, "IDLE_S", 0.3)
    monkeypatch.setattr(iv, "IDLE_LOOK_S", 0.05)
    paths["phone-mic"], paths["phone-speaker"] = asyncio.Queue(), asyncio.Queue()
    t = Transcripts(tmp_path, lambda *_: None)
    await t.start()
    for n in range(40):  # the operator's page sends for a while: the interview stays on
        paths["phone-speaker"].put_nowait((960 * n, OPUS))
        paths["phone-mic"].put_nowait((960 * n, OPUS))
        await asyncio.sleep(0.01)
    assert t.on
    for n in range(40, 100):  # then only the phone does
        paths["phone-mic"].put_nowait((960 * n, OPUS))
        await asyncio.sleep(0.01)
    await until(lambda: not t.on)
    assert all(s.closed for s in service.sessions)


async def test_an_operator_who_only_listens_keeps_the_interview_on(tmp_path, paths, service, monkeypatch):
    """No microphone, or a second page: nothing comes on the operator's path, but their card asks for the text."""
    monkeypatch.setattr(iv, "IDLE_S", 0.8)
    monkeypatch.setattr(iv, "IDLE_LOOK_S", 0.05)
    paths["phone-mic"] = asyncio.Queue()
    t = Transcripts(tmp_path, lambda *_: None)
    await t.start()
    for n in range(120):  # 1.2 s and more: longer than IDLE_S
        paths["phone-mic"].put_nowait((960 * n, OPUS))
        if n % 5 == 0:  # the card asks far more often than IDLE_S
            t.asked()
        await asyncio.sleep(0.01)
    assert t.on
    await until(lambda: not t.on)  # and when the card stops asking, it ends


def test_the_language_comes_from_the_environment_and_only_one_the_service_has(tmp_path, monkeypatch):
    assert Transcripts(tmp_path, lambda *_: None).language == "en"
    monkeypatch.setenv("MEDBOT_VOICE_LANGUAGE", "DE")
    assert Transcripts(tmp_path, lambda *_: None).language == "de"
    monkeypatch.setenv("MEDBOT_VOICE_LANGUAGE", "pl")  # Gradium has no Polish
    assert Transcripts(tmp_path, lambda *_: None).language == "en"


async def test_while_the_robot_speaks_the_phones_sound_is_silence_to_the_service(tmp_path, paths, service):
    """The phone's microphone hears the phone's loudspeaker: the robot's own voice must not come back as the person's words."""
    paths["phone-mic"] = asyncio.Queue()
    t = Transcripts(tmp_path, lambda kind, data: None)
    deaf = False
    t.scene_deaf = lambda at: deaf  # robot.py sets this: true while its sound goes out, and a moment after
    await t.start()
    for i in range(4):
        await paths["phone-mic"].put((960 * i, OPUS))
    await until(lambda: service.sessions and len(service.sessions[0].pages()) == 2 + 4)
    deaf = True
    for i in range(4, 8):
        await paths["phone-mic"].put((960 * i, OPUS))
    await until(lambda: len(service.sessions[0].pages()) == 2 + 8)
    deaf = False
    for i in range(8, 12):
        await paths["phone-mic"].put((960 * i, OPUS))
    await until(lambda: len(service.sessions[0].pages()) == 2 + 12)
    await t.stop()
    sound = [page["packet"] for page in service.sessions[0].pages()[2:14]]
    assert sound == [OPUS] * 4 + [SILENCE] * 4 + [OPUS] * 4  # the stream keeps its time: silence stands where the robot's voice was
    assert [page["granule"] for page in service.sessions[0].pages()[2:14]] == [960 * (i + 1) for i in range(12)]


async def test_the_medic_is_talking_when_their_page_sends_sound_and_not_when_it_sends_silence(tmp_path, paths, service):
    paths["phone-speaker"] = asyncio.Queue()
    t = Transcripts(tmp_path, lambda kind, data: None)
    await t.start()
    assert t.medic_at == 0.0
    for i in range(5):
        await paths["phone-speaker"].put((960 * i, SILENCE))  # Talk is not held: the page sends packets of silence
    await until(lambda: service.sessions and len(service.sessions[0].pages()) >= 2 + 4)
    assert t.medic_at == 0.0
    await paths["phone-speaker"].put((960 * 5, OPUS))  # Talk is held
    await until(lambda: t.medic_at > 0)
    await t.stop()


async def test_the_medic_is_heard_to_talk_while_the_service_refuses_their_stream(tmp_path, paths, service, monkeypatch):
    """The transcript may be down. That the medic is talking must not be: it is what stops the robot's own voice."""
    monkeypatch.setattr(iv, "REFUSED_S", 30.0)
    paths["phone-speaker"] = asyncio.Queue()
    service.refuse = "too many sessions"
    t = Transcripts(tmp_path, lambda kind, data: None)
    await t.start()
    t._operator_at = 0.0
    await paths["phone-speaker"].put((0, OPUS))
    await until(lambda: t.states[MEDIC] == "refused")
    first = t.medic_at
    assert first > 0 and t._operator_at == first and t.problem == "No transcript: too many sessions."
    await asyncio.sleep(0.05)
    for i in range(1, 6):  # the medic goes on talking: the path is still read, and the service is not asked for every packet
        await paths["phone-speaker"].put((960 * i, OPUS))
    await until(lambda: t.medic_at > first and paths["phone-speaker"].empty())
    assert service.asked == 1 and t.states[MEDIC] == "refused"
    await t.stop()


async def test_the_medic_is_heard_to_talk_before_the_service_has_opened_their_stream(tmp_path, paths, service):
    paths["phone-speaker"] = asyncio.Queue()
    service.hold = asyncio.Event()  # a slow service: seconds can pass before it says "ready"
    t = Transcripts(tmp_path, lambda kind, data: None)
    await t.start()
    for i in range(3):
        await paths["phone-speaker"].put((960 * i, OPUS))
    await until(lambda: t.medic_at > 0)
    assert service.asked == 1 and service.sessions == [] and t.states[MEDIC] == "waiting"  # noted when the packet came, not when the stream was open
    service.hold.set()
    await until(lambda: service.sessions and len(service.sessions[0].pages()) == 2 + 3)
    assert [page["packet"] for page in service.sessions[0].pages()[2:]] == [OPUS] * 3  # and what came meanwhile is not lost
    await t.stop()


async def test_the_medic_is_heard_to_talk_after_the_service_closed_their_stream(tmp_path, paths, service, monkeypatch):
    monkeypatch.setattr(iv, "REFUSED_S", 30.0)
    paths["phone-speaker"] = asyncio.Queue()
    t = Transcripts(tmp_path, lambda kind, data: None)
    await t.start()
    for i in range(4):
        await paths["phone-speaker"].put((960 * i, SILENCE))
    await until(lambda: service.sessions and service.sessions[0].sent)
    service.sessions[0].heard.put_nowait(stt.Refused("the service closed the stream: Session produced no output for 120 seconds"))
    await until(lambda: t.states[MEDIC] == "refused")  # seen at the next silence that was to be sent
    assert t.medic_at == 0.0 and service.sessions[0].closed
    await paths["phone-speaker"].put((960 * 100, OPUS))  # now the medic holds Talk
    await until(lambda: t.medic_at > 0)
    assert service.asked == 1  # the service is asked again after REFUSED_S, not before
    await t.stop()


async def test_sound_that_comes_late_and_all_at_once_does_not_put_the_stream_ahead_of_the_clock(tmp_path, paths, service):
    """The link stalls and then gives all it held (TCP over wifi). The hole was filled with silence as the clock went:
    what comes for a place that is taken is dropped. Appended, every later word would be written that much late."""
    clock = [1000.0]
    paths["phone-mic"] = asyncio.Queue()
    t = Transcripts(tmp_path, lambda *_: None, now=lambda: clock[0])
    await t.start()
    for n in range(5):
        paths["phone-mic"].put_nowait((960 * n, OPUS))
    await until(lambda: service.sessions and len(service.sessions[0].pages()) == 2 + 5)
    clock[0] += 2.0  # the stall: silence is sent up to the clock, less LATE_S
    filled = int((2.0 - iv.LATE_S) * 50)
    await until(lambda: len(service.sessions[0].pages()) == 2 + filled)
    for n in range(5, 105):  # the 2 s of sound that were made meanwhile
        paths["phone-mic"].put_nowait((960 * n, OPUS))
    await until(lambda: paths["phone-mic"].empty())
    await asyncio.sleep(0.3)
    got = service.sessions[0].pages()[2:]
    assert [page["packet"] for page in got] == [OPUS] * 5 + [SILENCE] * (filled - 5) + [OPUS] * (105 - filled)  # the part whose place was still free is kept
    assert [page["granule"] for page in got] == [960 * (n + 1) for n in range(105)]  # 2.1 s of stream for 2.1 s of sound: with the clock
    await t.stop()


async def test_a_sender_whose_own_clock_stood_still_while_it_sent_nothing_is_not_dropped_for_long(tmp_path, paths, service, monkeypatch):
    """It numbers its packets and not its seconds: after a silence its sound comes for places long filled. That is
    not a burst of old sound: it comes as fast as it is made, and after a moment it is taken again."""
    monkeypatch.setattr(iv, "TICK_S", 0.5)  # the clock here is the test's: no tick of the real one between two of its packets
    clock = [1000.0]
    paths["phone-mic"] = asyncio.Queue()
    t = Transcripts(tmp_path, lambda *_: None, now=lambda: clock[0])
    await t.start()
    for n in range(5):
        paths["phone-mic"].put_nowait((960 * n, OPUS))
    await until(lambda: service.sessions and len(service.sessions[0].pages()) == 2 + 5)
    clock[0] += 2.0  # it sends nothing for 2 s
    await until(lambda: len(service.sessions[0].pages()) == 2 + int((2.0 - iv.LATE_S) * 50))
    for n in range(5, 55):  # and goes on, a packet every 20 ms, where its own clock stood
        clock[0] += 0.02
        paths["phone-mic"].put_nowait((960 * n, OPUS))
        await asyncio.sleep(0.003)
    await asyncio.sleep(0.7)  # past one tick: what was still in hand has gone to the service
    got = [page["packet"] for page in service.sessions[0].pages()[2:]]
    taken = sum(packet == OPUS for packet in got[5:])
    assert got[:5] == [OPUS] * 5 and got[5:] == [SILENCE] * (len(got) - 5 - taken) + [OPUS] * taken  # silence for the pause, then its sound and nothing between
    assert 50 - iv.LATE_S * 50 - 3 <= taken < 50  # all of it but the first LATE_S, give or take
    granules = [page["granule"] for page in service.sessions[0].pages()[2:]]
    assert granules == [960 * (n + 1) for n in range(len(granules))] and abs(granules[-1] / 48000 - (3.0 - iv.LATE_S)) < 0.1  # and the stream is where the clock is
    await t.stop()


def test_what_the_robot_asked_is_a_question_in_the_file_as_what_the_medic_asked_is():
    interview = Interview(1000.0, "en", "fake")
    said(interview, ROBOT, 1.0, "Can", "you", "hear", "me?")
    said(interview, SCENE, 3.0, "yes")
    said(interview, MEDIC, 5.0, "What", "is", "your", "name?")
    said(interview, SCENE, 7.0, "Anna")
    said(interview, ROBOT, 9.0, "Where", "does", "it", "hurt?")
    file = interview.as_file()
    assert file["qa"] == [{"question": "Can you hear me?", "answer": "yes"}, {"question": "What is your name?", "answer": "Anna"}]
    assert file["unanswered"] == ["Where does it hurt?"] and [turn["channel"] for turn in file["turns"]] == [ROBOT, SCENE, MEDIC, SCENE, ROBOT]
    assert "robot is what the robot's own automatic voice said" in file["note"]
    turn = interview.close(SCENE)
    assert turn is None and not interview.speaking(ROBOT)
    interview.word(ROBOT, "Hello", 20.0)
    assert interview.speaking(ROBOT) and interview.close(ROBOT, 22.5)["ended"] == 22.5  # a line ends when its sound has gone out


async def test_a_stop_that_lands_while_a_listener_tidies_up_still_ends_it(tmp_path, paths, service, monkeypatch):
    """Seen once with a real End (2026-11-29): the cancel came while the listener waited for its own reader of the
    path to be gone, was swallowed with that reader's, the listener went on, and stop() never came back."""
    tidying = asyncio.Event()

    async def slow_to_go(self, channel: str, url: str, arrived: asyncio.Queue) -> None:
        try:
            await arrived.put(rtsp.NotThere("nobody sends"))  # the listener goes to tidy up at once
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            tidying.set()
            await asyncio.sleep(0.3)  # the reader takes a moment to be gone: the stop lands in this wait
            raise

    monkeypatch.setattr(Transcripts, "_pump", slow_to_go)
    t = Transcripts(tmp_path, lambda kind, data: None)
    await t.start()
    await asyncio.wait_for(tidying.wait(), 2)
    await asyncio.wait_for(t.stop(), 2)  # it used to wait for ever here
    assert not t.on


# --- the service's client, against a server on this laptop ----------------------------------------


async def fake_gradium(monkeypatch, script, status: int | None = None):
    """A WebSocket server that speaks as Gradium does. 'script(ws, setup)' runs after the setup message. Returns what it saw."""
    seen = {"headers": None, "setup": None, "audio": []}

    async def serve(ws):
        seen["headers"] = dict(ws.request.headers)
        seen["setup"] = json.loads(await ws.recv())
        await script(ws, seen)

    def refuse(connection, request):
        return connection.respond(status, "no\n") if status else None

    server = await websockets.serve(serve, "127.0.0.1", 0, process_request=refuse)
    monkeypatch.setattr(stt, "GRADIUM", f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/api/speech/asr")
    return seen, server


async def test_the_client_speaks_to_gradium_as_its_own_client_does(monkeypatch):
    async def script(ws, seen):
        await ws.send(json.dumps({"type": "ready", "request_id": "r1", "delay_in_frames": 10}))
        seen["audio"].append(json.loads(await ws.recv()))
        for message in [
            {"type": "step", "vad": [], "step_idx": 1, "step_duration_s": 0.08, "total_duration_s": 0.08},
            {"type": "text", "text": "yes,", "start_s": 0.0, "stream_id": 0},
            {"type": "end_text", "stop_s": 9.04, "stream_id": 0},
            {"type": "something new", "x": 1},
            "not json",
            {"type": "text"},  # a word with no text: left out, the stream goes on
            {"type": "end_of_stream"},
        ]:
            await ws.send(message if isinstance(message, str) else json.dumps(message))
        seen["last"] = json.loads(await ws.recv())

    seen, server = await fake_gradium(monkeypatch, script)
    session = await stt.Gradium("the-secret-key").open("de")
    await session.send(b"OggS-and-so-on")
    events = [event async for event in session.events()]
    await session.close()
    server.close()
    assert seen["headers"]["x-api-key"] == "the-secret-key"
    assert seen["setup"] == {"type": "setup", "model_name": "default", "input_format": "opus", "json_config": '{"language": "de"}'}
    assert seen["audio"] == [{"type": "audio", "audio": "T2dnUy1hbmQtc28tb24="}]
    assert events == [("heard", 0.08), ("word", "yes,", 0.0), ("end", 9.04)]
    assert seen["last"] == {"type": "end_of_stream"}


@pytest.mark.parametrize("status, says", [(401, "Gradium refused the key"), (403, "Gradium refused the key"), (500, "Gradium answered 500")])
async def test_a_refused_key_is_said_without_the_key(monkeypatch, status, says):
    async def script(ws, seen):
        pass

    _, server = await fake_gradium(monkeypatch, script, status=status)
    with pytest.raises(stt.Refused) as refused:
        await stt.Gradium("the-secret-key").open("en")
    server.close()
    assert str(refused.value) == says and "the-secret-key" not in repr(refused.value)


async def test_an_error_from_the_service_ends_the_stream_with_its_words(monkeypatch):
    async def script(ws, seen):
        await ws.send(json.dumps({"type": "ready"}))
        await ws.send(json.dumps({"type": "error", "message": "no credits left", "code": 402}))

    _, server = await fake_gradium(monkeypatch, script)
    session = await stt.Gradium("k").open("en")
    with pytest.raises(stt.Refused, match="no credits left"):
        async for _ in session.events():
            pass
    server.close()

    async def not_ready(ws, seen):
        await ws.send(json.dumps({"type": "error", "message": "unknown language"}))

    _, server = await fake_gradium(monkeypatch, not_ready)
    with pytest.raises(stt.Refused, match="unknown language"):
        await stt.Gradium("k").open("xx")
    server.close()


async def test_no_gradium_at_all_is_said_plainly(monkeypatch):
    monkeypatch.setattr(stt, "GRADIUM", "ws://127.0.0.1:9/api/speech/asr")
    with pytest.raises(stt.Refused, match="cannot be reached"):
        await stt.Gradium("k").open("en")


def test_the_key_is_taken_from_the_environment_first(monkeypatch):
    called = []
    monkeypatch.setattr(stt.subprocess, "run", lambda *a, **k: called.append(a) or (_ for _ in ()).throw(OSError()))
    monkeypatch.setenv("GRADIUM_API_KEY", "  from-the-environment  ")
    assert stt.find_key() == "from-the-environment" and called == []  # the keychain is not asked
    monkeypatch.delenv("GRADIUM_API_KEY")
    assert stt.find_key() is None  # no key anywhere, and a keychain that cannot be asked: None, not an error


# --- the routes ------------------------------------------------------------------------------------


@pytest.fixture
def client(monkeypatch, tmp_path, paths):
    made = []
    monkeypatch.setattr(stt, "make_provider", lambda: made.append(1) or FakeService())
    monkeypatch.setattr("medbot.video.WHEP", "http://127.0.0.1:9/cam/whep")
    monkeypatch.setattr("medbot.voice.MEDIAMTX", "http://127.0.0.1:9")
    monkeypatch.setattr("medbot.voice.API", "http://127.0.0.1:9")
    link = Lite3Link("127.0.0.1", 9, FullStick(), auto_mode=False, insecure=True)
    app = create_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False, data_dir=tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8000") as c:
        c.made, c.folder = made, tmp_path
        yield c


def test_the_card_starts_and_ends_the_interview_and_reads_it(client):
    first = client.get("/voice/operator/transcript", headers=HOST).json()
    assert first.pop("robot")["on"] is False  # the robot's own side of the conversation: tests/test_voice_robot.py
    assert first == {"on": False, "problem": None, "language": "en", "channels": {"scene": "off", "medic": "off"}, "id": None, "file": None, "turns": []}
    assert client.made == []  # medbot started, pages were served, the transcript was read: nobody asked for a key
    on = client.post("/voice/operator/transcript", json={"on": True}, headers=HOST).json()
    assert on["on"] is True and on["id"].startswith("iv_") and on["channels"] == {"scene": "waiting", "medic": "waiting"} and client.made == [1]
    assert client.post("/voice/operator/transcript", json={"on": True}, headers=HOST).json()["id"] == on["id"]  # a second page, or a reload: the same interview
    off = client.post("/voice/operator/transcript", json={"on": False}, headers=HOST).json()
    assert off["on"] is False and off["file"] is None and not (client.folder / "interviews").exists()  # nothing was said: no file
    kinds = [e["kind"] for e in client.get("/api/events", headers=HOST).json()["events"]]
    assert kinds[-2:] == ["voice.interview_started", "voice.interview_saved"]  # in the mission log, by id and counts


@pytest.mark.parametrize("body", [b"", b"{}", b'{"on": "yes"}', b'{"on": 1}', b"[true]", b"not json", b"[" * 60000])
def test_a_wrong_body_starts_nothing(client, body):
    r = client.post("/voice/operator/transcript", content=body, headers={**HOST, "content-type": "application/json"})
    assert r.status_code == 422 and client.made == []


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_another_page_in_the_browser_cannot_read_or_start_an_interview(client, method):
    for evil in ({"origin": "http://evil.example"}, {"host": "evil.example"}):
        r = client.request(method, "/voice/operator/transcript", json={"on": True}, headers={**HOST, **evil})
        assert r.status_code == 403
    assert client.made == []


def test_the_phones_end_has_no_transcript_route(client):
    assert client.get("/voice/phone/transcript", headers=HOST).status_code in (404, 405)
    assert client.post("/voice/phone/transcript", json={"on": True}, headers=HOST).status_code == 404 and client.made == []


def test_the_card_shows_the_words_as_text_and_names_only_its_own_route(client):
    code = client.get("/static/panel/voice/transcript.js", headers=HOST).text
    assert '"/voice/operator/transcript"' in code and "innerHTML" not in code  # words from a microphone are never markup
    # The operator is told, on the card, that the sound leaves the laptop while the interview is on.
    assert "a cloud service" in code and "leaves this laptop" in code and "cloud.hidden = !s.on" in code
    assert 'import { createTranscript } from "./transcript.js"' in client.get("/static/panel/voice/index.js", headers=HOST).text
