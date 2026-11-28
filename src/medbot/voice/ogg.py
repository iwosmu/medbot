"""Opus packets into an Ogg stream (RFC 7845) and out of one, without touching the sound.

The sound paths carry Opus, and the speech-to-text service takes Opus in an
Ogg stream. So the packets are wrapped as they come: no decoder, no ffmpeg.
One packet a page, so each page can go out the moment its packet arrives.
The other way round, text to speech answers with an Ogg stream, and its
packets are taken out as they are (OggPackets) to go onto a sound path.
"""

from __future__ import annotations

import struct

RATE = 48_000  # Opus's clock, whatever the sound inside was recorded at


def _crc_table() -> list[int]:
    table = []
    for i in range(256):
        r = i << 24
        for _ in range(8):
            r = ((r << 1) ^ 0x04C11DB7) & 0xFFFFFFFF if r & 0x80000000 else (r << 1) & 0xFFFFFFFF
        table.append(r)
    return table


_CRC = _crc_table()


def crc(data: bytes) -> int:
    """Ogg's own CRC-32: not zlib's (no reflection, starts at 0, nothing flipped at the end)."""
    r = 0
    for b in data:
        r = ((r << 8) & 0xFFFFFFFF) ^ _CRC[(r >> 24) ^ b]
    return r


# How long one frame is, in samples at 48 kHz, for each of the 32 configurations of the first byte (RFC 6716, 3.1).
_FRAME = [480, 960, 1920, 2880] * 3 + [480, 960] * 2 + [120, 240, 480, 960] * 4


def samples(packet: bytes) -> int:
    """How much sound an Opus packet holds, in samples at 48 kHz. 0 for a packet that is not one."""
    if not packet:
        return 0
    toc = packet[0]
    code = toc & 3
    if code == 0:
        frames = 1
    elif code in (1, 2):
        frames = 2
    else:
        if len(packet) < 2:
            return 0
        frames = packet[1] & 0x3F
    return frames * _FRAME[toc >> 3]


class OggOpus:
    """One Ogg stream. head() first, then page() for each packet, in order."""

    def __init__(self, serial: int, channels: int = 2) -> None:
        self.serial = serial & 0xFFFFFFFF
        self.channels = channels
        self._sequence = 0

    def _page(self, packet: bytes, granule: int, kind: int = 0) -> bytes:
        lacing = bytes([255] * (len(packet) // 255) + [len(packet) % 255])  # a packet of n * 255 bytes ends with a 0
        if len(lacing) > 255:
            raise ValueError("an Opus packet larger than one Ogg page")
        head = b"OggS" + struct.pack("<BBqIIIB", 0, kind, granule, self.serial, self._sequence, 0, len(lacing)) + lacing
        self._sequence += 1
        page = head + packet
        return page[:22] + struct.pack("<I", crc(page)) + page[26:]

    def head(self) -> bytes:
        """The two pages every Ogg Opus stream starts with: what it is, and an empty list of tags."""
        opus_head = b"OpusHead" + struct.pack("<BBHIhB", 1, self.channels, 0, RATE, 0, 0)
        vendor = b"medbot"
        opus_tags = b"OpusTags" + struct.pack("<I", len(vendor)) + vendor + struct.pack("<I", 0)
        return self._page(opus_head, 0, kind=2) + self._page(opus_tags, 0)

    def page(self, packet: bytes, granule: int) -> bytes:
        """One packet as one page. 'granule': the samples of the stream up to this packet's end."""
        return self._page(packet, granule)


class OggPackets:
    """The Opus packets of an Ogg stream that comes in pieces: feed() gives the packets that are whole so far.

    The stream's two first packets (what it is, its tags) are not sound and are left out. The checksums are not
    looked at: the stream came over TLS a moment ago. A piece that is not Ogg raises ValueError.
    """

    def __init__(self) -> None:
        self._data = b""
        self._part = b""  # a packet that goes on in the next page
        self._seen = 0

    def feed(self, data: bytes) -> list[bytes]:
        self._data += data
        out: list[bytes] = []
        while len(self._data) >= 27:
            if self._data[:4] != b"OggS":
                raise ValueError("not an Ogg page")
            segments = self._data[26]
            if len(self._data) < 27 + segments:
                break
            lacing = self._data[27 : 27 + segments]
            end = 27 + segments + sum(lacing)
            if len(self._data) < end:
                break
            at = 27 + segments
            for size in lacing:
                self._part += self._data[at : at + size]
                at += size
                if size < 255:  # a piece shorter than 255 bytes ends its packet
                    self._seen += 1
                    if self._seen > 2 and self._part:
                        out.append(self._part)
                    self._part = b""
            self._data = self._data[end:]
        return out
