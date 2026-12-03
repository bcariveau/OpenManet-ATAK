"""Minimal RFC 3550 RTP header handling."""
import struct
from typing import NamedTuple, Optional

PT_OPUS = 111
HEADER = struct.Struct("!BBHII")


class RtpPacket(NamedTuple):
    marker: bool
    payload_type: int
    seq: int
    timestamp: int
    ssrc: int
    payload: bytes


def build(marker, pt, seq, ts, ssrc, payload) -> bytes:
    return HEADER.pack(0x80, (0x80 if marker else 0) | (pt & 0x7F),
                       seq & 0xFFFF, ts & 0xFFFFFFFF, ssrc & 0xFFFFFFFF) + payload


def parse(data: bytes) -> Optional[RtpPacket]:
    n = len(data)
    if n < 12:
        return None
    b0, b1, seq, ts, ssrc = HEADER.unpack_from(data)
    if b0 >> 6 != 2:
        return None
    off = 12 + (b0 & 0x0F) * 4
    if off > n:
        return None
    if b0 & 0x10:  # header extension
        if off + 4 > n:
            return None
        off += 4 + struct.unpack_from("!H", data, off + 2)[0] * 4
        if off > n:
            return None
    end = n
    if b0 & 0x20:  # padding
        pad = data[-1]
        if pad == 0 or off + pad > n:
            return None
        end -= pad
    return RtpPacket(bool(b1 & 0x80), b1 & 0x7F, seq, ts, ssrc, bytes(data[off:end]))
