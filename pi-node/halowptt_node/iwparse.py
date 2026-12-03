"""Parsers for `iw dev <if> station dump` and `iw dev <if> survey dump` output.

Tolerant of driver differences: Morse Micro S1G drivers may format bitrate lines
differently from 802.11n/ac ones, so we only look for 'MCS <n>' anywhere on the line.
"""
import math
import re
from typing import List, Optional

from .bitrate import Peer

_STATION = re.compile(r"^Station\s+([0-9a-fA-F:]{17})")
_SIGNAL = re.compile(r"^\s*signal:\s*(-?\d+)")
_SIGNAL_AVG = re.compile(r"^\s*signal avg:\s*(-?\d+)")
_TXRATE = re.compile(r"^\s*tx bitrate:\s*([\d.]+)\s*MBit/s(.*)$")
_MCS = re.compile(r"MCS\s+(\d+)")
_INACTIVE = re.compile(r"^\s*inactive time:\s*(\d+)\s*ms")
_NOISE = re.compile(r"^\s*noise:\s*(-?\d+)\s*dBm")


def parse_station_dump(text: str, noise_dbm: Optional[float]) -> List[Peer]:
    peers, cur = [], None
    for line in text.splitlines():
        m = _STATION.match(line)
        if m:
            cur = Peer(mac=m.group(1).lower())
            peers.append(cur)
            continue
        if cur is None:
            continue
        if (m := _SIGNAL_AVG.match(line)):
            cur.signal_dbm = float(m.group(1))       # prefer the average
        elif (m := _SIGNAL.match(line)) and math.isnan(cur.signal_dbm):
            cur.signal_dbm = float(m.group(1))
        elif (m := _TXRATE.match(line)):
            cur.tx_bitrate_mbps = float(m.group(1))
            if (mm := _MCS.search(m.group(2))):
                cur.tx_mcs = int(mm.group(1))
        elif (m := _INACTIVE.match(line)):
            cur.inactive_ms = int(m.group(1))
    if noise_dbm is not None:
        for p in peers:
            if not math.isnan(p.signal_dbm):
                p.snr_db = p.signal_dbm - noise_dbm
    return peers


def parse_survey_noise(text: str) -> Optional[float]:
    """Noise floor of the in-use channel, if the driver reports one."""
    in_use = False
    for line in text.splitlines():
        if "frequency:" in line:
            in_use = "[in use]" in line
        elif in_use and (m := _NOISE.match(line)):
            return float(m.group(1))
    return None
