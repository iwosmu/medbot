"""A small RTSP reader and sender: the Opus packets of one sound path of MediaMTX, as they come and as they go.

RTSP over one TCP connection, with the RTP packets inside it. The reader
is the PLAY side of what the phone app does to publish; the sender
(Publisher) is that publishing itself, for the robot's own voice. Both
speak to this laptop's own MediaMTX only. Nothing is decoded or encoded here.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import re
import secrets
import struct
from typing import AsyncIterator
from urllib.parse import unquote, urlsplit, urlunsplit

KEEP_ALIVE_S = 20.0  # an OPTIONS this often: a session nobody speaks in is closed by the server after a minute
OPEN_S = 5.0  # a server that does not answer within this is taken for gone
SILENT_S = 30.0  # so is a path that sends nothing at all for this long: MediaMTX itself closes a path whose sender left


class NotThere(Exception):
    """Nobody sends on this path now (or the server is not up). Try again later."""


class Lost(Exception):
    """The sound was there and has stopped: the sender left, or was changed for another."""


def rtp_payload(packet: bytes) -> tuple[int, int, bytes] | None:
    """(sequence number, timestamp, payload) of one RTP packet; None for one that is not whole.

    Before the payload there may be more than the 12 fixed bytes: a list of
    sources, and a header extension (a browser sends one with every packet).
    After it there may be padding.
    """
    if len(packet) < 12 or packet[0] >> 6 != 2:
        return None
    first = packet[0]
    at = 12 + 4 * (first & 0x0F)
    if first & 0x10:  # a header extension: its length is counted in words of 4 bytes
        if len(packet) < at + 4:
            return None
        at += 4 + 4 * struct.unpack(">H", packet[at + 2 : at + 4])[0]
    end = len(packet)
    if first & 0x20:  # padding: its last byte says how long it is
        end -= packet[-1]
    if at > end:
        return None
    sequence, timestamp = struct.unpack(">HI", packet[2:8])
    return sequence, timestamp, packet[at:end]


async def _answer(reader: asyncio.StreamReader) -> tuple[int, dict[str, str], bytes]:
    """Read one RTSP answer: (status, headers with lower-case names, body)."""
    head = await reader.readuntil(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    match = re.match(r"RTSP/1\.0 (\d{3})", lines[0])
    if not match:
        raise Lost(f"not an RTSP answer: {lines[0][:40]!r}")
    headers = {}
    for line in lines[1:]:
        name, _, value = line.partition(":")
        if value:
            headers[name.strip().lower()] = value.strip()
    body = await reader.readexactly(int(headers.get("content-length", 0)))
    return int(match.group(1)), headers, body


def credentials(url: str) -> tuple[str, dict[str, str]]:
    """(the URL without user and password, the Authorization header they make). MediaMTX wants a user for every
    path (mediamtx.yml): it goes in a Basic header on each request, never in the request line."""
    parts = urlsplit(url)
    if parts.username is None:
        return url, {}
    host = parts.hostname or ""
    if parts.port:
        host += f":{parts.port}"
    token = base64.b64encode(f"{unquote(parts.username)}:{unquote(parts.password or '')}".encode()).decode()
    return urlunsplit((parts.scheme, host, parts.path, parts.query, parts.fragment)), {"Authorization": f"Basic {token}"}


async def opus_packets(url: str) -> AsyncIterator[tuple[int, int, bytes]]:
    """Yield (sequence number, timestamp, Opus packet) from the path at 'url' until the sound stops.

    Raises NotThere when nobody sends there, Lost when the sound ends.
    """
    url, auth = credentials(url)
    parts = urlsplit(url)
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(parts.hostname, parts.port or 554), OPEN_S)
    except (OSError, asyncio.TimeoutError) as e:
        raise NotThere(f"no RTSP server: {type(e).__name__}") from None
    cseq = 0

    def ask(method: str, target: str, **headers: str) -> None:
        nonlocal cseq
        cseq += 1
        lines = [f"{method} {target} RTSP/1.0", f"CSeq: {cseq}", "User-Agent: medbot"] + [f"{k.replace('_', '-')}: {v}" for k, v in (headers | auth).items()]
        writer.write(("\r\n".join(lines) + "\r\n\r\n").encode())

    try:
        ask("DESCRIBE", url, Accept="application/sdp")
        status, headers, body = await asyncio.wait_for(_answer(reader), OPEN_S)
        if status != 200:
            raise NotThere(f"DESCRIBE answered {status}")
        base = headers.get("content-base", url).rstrip("/")
        # The first sound track that is Opus, and the address the answer gives for it.
        control = None
        for media in body.decode("latin-1").split("\nm=")[1:]:
            if media.startswith("audio") and re.search(r"a=rtpmap:\d+ opus/48000", media, re.I):
                found = re.search(r"a=control:(\S+)", media)
                control = found.group(1) if found else None
                break
        if control is None:
            raise NotThere("the path has no Opus sound")
        track = control if control.startswith("rtsp://") else f"{base}/{control}"
        ask("SETUP", track, Transport="RTP/AVP/TCP;unicast;interleaved=0-1")
        status, headers, _ = await asyncio.wait_for(_answer(reader), OPEN_S)
        if status != 200:
            raise NotThere(f"SETUP answered {status}")
        session = headers.get("session", "").split(";")[0]
        ask("PLAY", base + "/", Session=session, Range="npt=0.000-")
        status, _, _ = await asyncio.wait_for(_answer(reader), OPEN_S)
        if status != 200:
            raise NotThere(f"PLAY answered {status}")
        await writer.drain()

        async def keep_alive() -> None:
            while True:
                await asyncio.sleep(KEEP_ALIVE_S)
                ask("OPTIONS", base + "/", Session=session)
                await writer.drain()

        alive = asyncio.create_task(keep_alive())
        try:
            while True:
                first = await asyncio.wait_for(reader.readexactly(1), SILENT_S)
                if first != b"$":  # the answer to a keep-alive, between two packets
                    rest = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), OPEN_S)
                    length = re.search(rb"content-length:\s*(\d+)", rest, re.I)
                    if length:
                        await reader.readexactly(int(length.group(1)))
                    continue
                channel, size = struct.unpack(">BH", await asyncio.wait_for(reader.readexactly(3), SILENT_S))
                data = await asyncio.wait_for(reader.readexactly(size), SILENT_S)
                if channel != 0:  # 1 is RTCP: reports, not sound
                    continue
                parsed = rtp_payload(data)
                if parsed and parsed[2]:
                    yield parsed
        finally:
            alive.cancel()
    except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError, asyncio.LimitOverrunError) as e:
        raise Lost(type(e).__name__) from None
    finally:
        writer.close()


class Publisher:
    """Sends Opus packets onto one sound path: the RECORD side. open() first, then send() for each packet, at the
    packet's own pace (the caller keeps the clock), then close().

    The path is told "opus/48000/2", as every Opus path is (RFC 7587); the packets say themselves whether they
    hold one channel or two. Raises NotThere when the server will not take a sender there (the server is not up,
    or the path has one already) and Lost when the connection ends.
    """

    PAYLOAD_TYPE = 111

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._reader, self._writer = reader, writer
        self._sequence = secrets.randbits(16)
        self._timestamp = secrets.randbits(32)
        self._source = secrets.randbits(32)
        self._drain: asyncio.Task | None = None

    @classmethod
    async def open(cls, url: str) -> "Publisher":
        url, auth = credentials(url)
        parts = urlsplit(url)
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(parts.hostname, parts.port or 554), OPEN_S)
        except (OSError, asyncio.TimeoutError) as e:
            raise NotThere(f"no RTSP server: {type(e).__name__}") from None
        cseq = 0

        async def ask(method: str, target: str, body: bytes = b"", **headers: str) -> tuple[int, dict[str, str]]:
            nonlocal cseq
            cseq += 1
            lines = [f"{method} {target} RTSP/1.0", f"CSeq: {cseq}", "User-Agent: medbot"] + [f"{k.replace('_', '-')}: {v}" for k, v in (headers | auth).items()]
            if body:
                lines.append(f"Content-Length: {len(body)}")
            writer.write(("\r\n".join(lines) + "\r\n\r\n").encode() + body)
            await writer.drain()
            status, answered, _ = await asyncio.wait_for(_answer(reader), OPEN_S)
            return status, answered

        try:
            sdp = "\r\n".join([
                "v=0", "o=- 0 0 IN IP4 127.0.0.1", "s=medbot", "c=IN IP4 0.0.0.0", "t=0 0",
                f"m=audio 0 RTP/AVP {cls.PAYLOAD_TYPE}", f"a=rtpmap:{cls.PAYLOAD_TYPE} opus/48000/2", "a=control:trackID=0", "",
            ]).encode()  # fmt: skip
            status, _ = await ask("ANNOUNCE", url, sdp, Content_Type="application/sdp")
            if status != 200:
                raise NotThere(f"ANNOUNCE answered {status}")
            status, headers = await ask("SETUP", f"{url}/trackID=0", Transport="RTP/AVP/TCP;unicast;interleaved=0-1;mode=record")
            if status != 200:
                raise NotThere(f"SETUP answered {status}")
            session = headers.get("session", "").split(";")[0]
            status, _ = await ask("RECORD", url, Session=session, Range="npt=0.000-")
            if status != 200:
                raise NotThere(f"RECORD answered {status}")
        except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError, asyncio.LimitOverrunError) as e:
            writer.close()
            raise NotThere(type(e).__name__) from None
        except (NotThere, Lost):
            writer.close()
            raise
        self = cls(reader, writer)
        self._drain = asyncio.create_task(self._read_away())
        return self

    async def _read_away(self) -> None:
        """What the server sends back (its reports on what it got) is read and dropped, so it never piles up."""
        with contextlib.suppress(Exception):
            while await self._reader.read(4096):
                pass

    def skip(self, samples: int) -> None:
        """Move the sound's clock on by 'samples' with nothing sent: a listener sees a jump (robot.py, a line that was cut)."""
        self._timestamp = (self._timestamp + samples) & 0xFFFFFFFF

    def send(self, packet: bytes, samples: int) -> None:
        """One Opus packet that holds 'samples' of sound. Raises Lost when the server has gone."""
        if self._writer.is_closing() or (self._drain is not None and self._drain.done()):
            raise Lost("the sound server closed the connection")
        rtp = struct.pack(">BBHII", 0x80, self.PAYLOAD_TYPE, self._sequence, self._timestamp, self._source) + packet
        self._sequence = (self._sequence + 1) & 0xFFFF
        self._timestamp = (self._timestamp + samples) & 0xFFFFFFFF
        self._writer.write(b"$\x00" + struct.pack(">H", len(rtp)) + rtp)

    async def close(self) -> None:
        if self._drain is not None:
            self._drain.cancel()
        self._writer.close()
        with contextlib.suppress(Exception):
            await self._writer.wait_closed()
