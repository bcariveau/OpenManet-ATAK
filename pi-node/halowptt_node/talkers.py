"""Who's talking: RTP SSRC -> ATAK UID/callsign (from talk control packets). Thread-safe."""
import threading
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional


@dataclass
class Talker:
    ssrc: int
    uid: Optional[str] = None
    callsign: Optional[str] = None
    ip: Optional[str] = None
    last_audio: float = 0.0
    last_control: float = 0.0
    speaking: bool = False

    def as_dict(self):
        return {"ssrc": self.ssrc, "uid": self.uid, "callsign": self.callsign,
                "ip": self.ip, "speaking": self.speaking}


class TalkerRegistry:
    def __init__(self, on_change: Callable[[Talker], None], silence_s=0.4, forget_s=60.0):
        self._by_ssrc: Dict[int, Talker] = {}
        self._lock = threading.Lock()
        self._on_change = on_change
        self.silence_s, self.forget_s = silence_s, forget_s

    def _get(self, ssrc):
        t = self._by_ssrc.get(ssrc)
        if t is None:
            t = self._by_ssrc[ssrc] = Talker(ssrc)
        return t

    def on_control(self, ssrc, uid, callsign, ip, talking, now):
        with self._lock:
            t = self._get(ssrc)
            changed = (t.uid, t.callsign) != (uid, callsign)
            t.uid, t.callsign, t.ip, t.last_control = uid, callsign, ip, now
            if not talking and t.speaking:
                t.speaking, changed = False, True
            elif not t.speaking:
                changed = False  # identity is reported when audio starts
        if changed:
            self._on_change(t)

    def on_audio(self, ssrc, ip, now):
        with self._lock:
            t = self._get(ssrc)
            t.ip, t.last_audio = ip, now
            started = not t.speaking
            t.speaking = True
        if started:
            self._on_change(t)

    def tick(self, now):
        stopped = []
        with self._lock:
            for ssrc, t in list(self._by_ssrc.items()):
                if t.speaking and now - t.last_audio > self.silence_s:
                    t.speaking = False
                    stopped.append(t)
                if not t.speaking and now - max(t.last_audio, t.last_control) > self.forget_s:
                    del self._by_ssrc[ssrc]
        for t in stopped:
            self._on_change(t)

    def speaking(self) -> List[Talker]:
        with self._lock:
            return [t for t in self._by_ssrc.values() if t.speaking]
