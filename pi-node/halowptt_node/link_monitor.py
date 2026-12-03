"""Link quality -> bitrate tier.

Sources (combined, worst wins):
  hd01  - station stats pulled from the HT-HD01 by a configurable command, typically
          `ssh root@<hd01> iw dev <iface> station dump` (if its firmware allows SSH).
  voice - loss measured on received voice frames (works with any radio, but only
          while someone else is talking).
"""
import logging
import math
import shlex
import subprocess
import threading
import time
from typing import Optional

from .bitrate import BitratePolicy, LinkSample, Peer, aggregate
from .iwparse import parse_station_dump, parse_survey_noise

log = logging.getLogger("link")


class LinkMonitor:
    def __init__(self, engine, station_cmd: str = "", survey_cmd: str = "",
                 noise_floor_dbm: float = -101.0, mode: str = "best",
                 interval_s: float = 2.0, on_change=None, policy: Optional[BitratePolicy] = None):
        self.engine = engine
        self.station_cmd = shlex.split(station_cmd) if station_cmd else None
        self.survey_cmd = shlex.split(survey_cmd) if survey_cmd else None
        self.noise_floor = noise_floor_dbm
        self.mode, self.interval = mode, interval_s
        self.on_change = on_change or (lambda: None)
        self.policy = policy or BitratePolicy()
        self.sample = LinkSample()
        self.peers = []
        self.source = "none"
        self.hd01_ok = None
        self._noise: Optional[float] = None
        self._noise_at = 0.0
        self._last_counts = (0, 0)
        self._loss: float = math.nan
        self._loss_at = 0.0
        threading.Thread(target=self._run, name="link", daemon=True).start()

    def _cmd(self, argv) -> Optional[str]:
        try:
            r = subprocess.run(argv, capture_output=True, text=True, timeout=5)
            if r.returncode == 0:
                return r.stdout
            log.debug("%s failed: %s", argv[0], r.stderr.strip())
        except (OSError, subprocess.TimeoutExpired) as e:
            log.debug("%s failed: %s", argv[0], e)
        return None

    def _hd01_sample(self) -> LinkSample:
        if not self.station_cmd:
            return LinkSample()
        now = time.monotonic()
        if self.survey_cmd and now - self._noise_at > 30:
            out = self._cmd(self.survey_cmd)
            self._noise = parse_survey_noise(out) if out else None
            self._noise_at = now
        out = self._cmd(self.station_cmd)
        ok = out is not None
        if ok != self.hd01_ok:
            log.info("HT-HD01 stats %s", "available" if ok else "UNAVAILABLE")
            self.hd01_ok = ok
        if not ok:
            return LinkSample()
        noise = self._noise if self._noise is not None else self.noise_floor
        self.peers = parse_station_dump(out, noise)
        return aggregate(self.peers, self.mode)

    def _voice_loss(self) -> float:
        rx, lost = self.engine.rx_counters()
        d_rx, d_lost = rx - self._last_counts[0], lost - self._last_counts[1]
        self._last_counts = (rx, lost)
        now = time.monotonic()
        if d_rx + d_lost >= 25:  # need >= 0.5 s of audio for a meaningful number
            self._loss = 100.0 * d_lost / (d_rx + d_lost)
            self._loss_at = now
        elif now - self._loss_at > 20:
            self._loss = math.nan
        return self._loss

    def _run(self):
        while True:
            s = self._hd01_sample()
            s.loss_pct = self._voice_loss()
            srcs = [n for n, ok in (("hd01", not math.isnan(s.snr_db) or s.mcs >= 0),
                                    ("voice", not math.isnan(s.loss_pct))) if ok]
            self.source = "+".join(srcs) or "none"
            self.sample = s
            before = self.policy.current
            tier = self.policy.update(s)
            if tier != before:
                self.engine.set_tier(tier)
                self.on_change()
            time.sleep(self.interval)

    def status(self) -> dict:
        s = self.sample
        return {"snr_db": round(s.snr_db, 1), "mcs": s.mcs, "loss_pct": round(s.loss_pct, 1),
                "peers": s.active_peers, "source": self.source, "hd01_ok": self.hd01_ok}
