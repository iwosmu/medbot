"""A small RTSP reader: the Opus packets of one sound path of MediaMTX, as they come.

It is the PLAY side of what the phone app does to publish: RTSP over one TCP
connection, with the RTP packets inside it. It reads from this laptop's own
MediaMTX only. Nothing is decoded here.
"""

from __future__ import annotations

import asyncio
import base64
import re
import struct
from typing import AsyncIterator
from urllib.parse import urlsplit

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


async def opus_packets(url: str, *, credentials: tuple[str, str] | None = None) -> AsyncIterator[tuple[int, int, bytes]]:
    """Yield (sequence number, timestamp, Opus packet) from the path at 'url' until the sound stops.

    Raises NotThere when nobody sends there, Lost when the sound ends.
    """
    parts = urlsplit(url)
    auth = None
    if credentials is not None:
        if parts.hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise NotThere("the station media credential is local")
        auth = "Basic " + base64.b64encode(":".join(credentials).encode()).decode("ascii")
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(parts.hostname, parts.port or 554), OPEN_S)
    except (OSError, asyncio.TimeoutError) as e:
        raise NotThere(f"no RTSP server: {type(e).__name__}") from None
    cseq = 0

    def ask(method: str, target: str, **headers: str) -> None:
        nonlocal cseq
        cseq += 1
        if auth is not None:
            headers["Authorization"] = auth
        lines = [f"{method} {target} RTSP/1.0", f"CSeq: {cseq}", "User-Agent: medbot"] + [f"{k.replace('_', '-')}: {v}" for k, v in headers.items()]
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
