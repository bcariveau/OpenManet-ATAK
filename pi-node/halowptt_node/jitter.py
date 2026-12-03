"""Fixed-delay jitter buffer for one stream of 20 ms Opus frames (not thread-safe)."""
DATA, FEC, PLC, NONE = "data", "fec", "plc", "none"


def unwrap(seq, ref):
    """Extend a 16-bit sequence number to the value nearest ref."""
    if ref < 0:
        return seq + 65536
    cand = (ref & ~0xFFFF) | seq
    if cand - ref > 32768:
        cand -= 65536
    elif ref - cand > 32768:
        cand += 65536
    return cand


class JitterBuffer:
    """poll() every 20 ms returns (kind, payload):
    DATA -> decode; FEC -> decode payload (the next frame) with fec=True to recover the
    lost frame; PLC -> decode(None) to conceal; NONE -> output silence."""

    def __init__(self, target_frames=3, max_frames=25, max_conceal=5):
        self.target, self.max_frames, self.max_conceal = target_frames, max_frames, max_conceal
        self.frames = {}
        self.highest = -1
        self.next = -1
        self.concealed = 0
        self.late_drops = self.overflow_skips = self.lost = self.received = 0

    def offer(self, seq, payload):
        ext = unwrap(seq & 0xFFFF, self.highest)
        if self.next >= 0 and ext < self.next:
            self.late_drops += 1
            return
        self.received += 1
        self.highest = max(self.highest, ext)
        self.frames[ext] = payload
        while len(self.frames) > self.max_frames:
            del self.frames[min(self.frames)]
            self.overflow_skips += 1
            if self.next >= 0:
                self.next = min(self.frames)

    def poll(self):
        if self.next < 0:
            if len(self.frames) < self.target:
                return NONE, None
            self.next = min(self.frames)
        p = self.frames.pop(self.next, None)
        if p is not None:
            self.next += 1
            self.concealed = 0
            return DATA, p
        if not self.frames:
            self.concealed += 1
            if self.concealed > self.max_conceal:
                self.reset()
                return NONE, None
            # Draining at the end of a talk-spurt: conceal, but don't count as loss.
            self.next += 1
            return PLC, None
        self.lost += 1
        self.concealed += 1
        nxt = self.frames.get(self.next + 1)
        self.next += 1
        if self.concealed > self.max_conceal:
            self.next = min(self.frames)
            self.concealed = 0
        return (FEC, nxt) if nxt is not None else (PLC, None)

    @property
    def playing(self):
        return self.next >= 0

    def reset(self):
        self.frames.clear()
        self.next = -1
        self.concealed = 0
