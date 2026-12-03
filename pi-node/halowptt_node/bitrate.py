"""Adaptive Opus bitrate from HaLow link quality, with hysteresis.

Inputs, used in combination (worst wins):
  * SNR / MCS of the HT-HD01's HaLow peers (when the dongle exposes station stats)
  * measured packet loss on received voice (always available while others talk)
"""
import math
from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional


class Tier(Enum):
    # (bitrate, inband FEC, expected loss % told to the encoder)
    HIGH = (32000, False, 0)
    MEDIUM = (20000, True, 10)
    LOW = (12000, True, 25)

    @property
    def bitrate(self): return self.value[0]
    @property
    def fec(self): return self.value[1]
    @property
    def loss_pct(self): return self.value[2]
    @property
    def rank(self): return list(Tier).index(self)


@dataclass
class LinkSample:
    snr_db: float = math.nan       # NaN = unknown
    mcs: int = -1                  # -1 = unknown
    loss_pct: float = math.nan     # NaN = unknown
    active_peers: int = 0


@dataclass
class Peer:
    mac: str
    snr_db: float = math.nan
    tx_mcs: int = -1
    inactive_ms: int = 0
    signal_dbm: float = math.nan
    tx_bitrate_mbps: float = math.nan


def aggregate(peers: List[Peer], mode="best", max_inactive_ms=5000) -> LinkSample:
    """'best' rates on your best neighbour (if even that is poor you're at the edge);
    'worst' on your weakest active neighbour (conservative)."""
    active = [p for p in peers if p.inactive_ms <= max_inactive_ms]
    if not active:
        return LinkSample()

    def score(p):
        if not math.isnan(p.snr_db):
            return p.snr_db
        return p.tx_mcs * 3.0 if p.tx_mcs >= 0 else -1000

    pick = (max if mode == "best" else min)(active, key=score)
    return LinkSample(pick.snr_db, pick.tx_mcs, math.nan, len(active))


@dataclass
class PolicyConfig:
    high_snr_db: float = 18
    med_snr_db: float = 10
    low_mcs_max: int = 0
    med_mcs_max: int = 2
    med_loss_pct: float = 3
    low_loss_pct: float = 10
    down_samples: int = 2
    up_samples: int = 5


class BitratePolicy:
    def __init__(self, cfg: Optional[PolicyConfig] = None):
        self.cfg = cfg or PolicyConfig()
        self.current = Tier.HIGH
        self._down = self._up = 0

    def classify(self, s: LinkSample) -> Optional[Tier]:
        c = self.cfg
        votes = []
        if not math.isnan(s.snr_db):
            votes.append(Tier.HIGH if s.snr_db >= c.high_snr_db
                         else Tier.MEDIUM if s.snr_db >= c.med_snr_db else Tier.LOW)
        if s.mcs >= 0:
            votes.append(Tier.LOW if s.mcs <= c.low_mcs_max
                         else Tier.MEDIUM if s.mcs <= c.med_mcs_max else Tier.HIGH)
        if not math.isnan(s.loss_pct):
            votes.append(Tier.LOW if s.loss_pct >= c.low_loss_pct
                         else Tier.MEDIUM if s.loss_pct >= c.med_loss_pct else Tier.HIGH)
        return max(votes, key=lambda t: t.rank) if votes else None

    def update(self, s: Optional[LinkSample]) -> Tier:
        want = self.classify(s) if s else None
        if want is None or want == self.current:
            self._down = self._up = 0
        elif want.rank > self.current.rank:
            self._up = 0
            self._down += 1
            if self._down >= self.cfg.down_samples:
                self.current, self._down = want, 0
        else:
            self._down = 0
            self._up += 1
            if self._up >= self.cfg.up_samples:
                self.current, self._up = list(Tier)[self.current.rank - 1], 0
        return self.current
