"""Audio backends. Both read and write exactly one frame and block for ~one frame time,
which paces the capture and playout loops."""
import math
import struct
import time


class AlsaAudio:
    """USB sound card (e.g. CM108) via pyalsaaudio (apt: python3-alsaaudio).
    Use 'plughw:...' device names so ALSA resamples to our rate if the card can't do it."""

    def __init__(self, capture_device, playback_device, rate, frame_samples):
        import alsaaudio
        self._alsa = alsaaudio
        self.rate, self.frame_samples = rate, frame_samples
        self._bytes = frame_samples * 2
        common = dict(channels=1, rate=rate, format=alsaaudio.PCM_FORMAT_S16_LE,
                      periodsize=frame_samples, periods=4)
        self._cap = alsaaudio.PCM(type=alsaaudio.PCM_CAPTURE, mode=alsaaudio.PCM_NORMAL,
                                  device=capture_device, **common)
        self._play = alsaaudio.PCM(type=alsaaudio.PCM_PLAYBACK, mode=alsaaudio.PCM_NORMAL,
                                   device=playback_device, **common)
        self._buf = b""

    def read_frame(self) -> bytes:
        while len(self._buf) < self._bytes:
            n, data = self._cap.read()
            if n < 0:           # overrun: drop what we had and continue
                self._buf = b""
                continue
            self._buf += data
        out, self._buf = self._buf[:self._bytes], self._buf[self._bytes:]
        return out

    def write_frame(self, pcm: bytes):
        self._play.write(pcm)

    def close(self):
        self._cap.close()
        self._play.close()


class NullAudio:
    """Clock-paced fake device for tests and headless debugging: captures a tone (or
    silence) and records what is played."""

    def __init__(self, rate, frame_samples, tone_hz=None, keep_playback=False):
        self.rate, self.frame_samples = rate, frame_samples
        self._dt = frame_samples / rate
        self._next_r = self._next_w = time.monotonic()
        self._phase = 0
        self.tone_hz = tone_hz
        self.keep_playback = keep_playback
        self.played = []

    @staticmethod
    def _pace(deadline):
        delay = deadline - time.monotonic()
        if delay > 0:
            time.sleep(delay)

    def read_frame(self) -> bytes:
        self._next_r += self._dt
        self._pace(self._next_r)
        if not self.tone_hz:
            return bytes(self.frame_samples * 2)
        samples = [int(8000 * math.sin(2 * math.pi * self.tone_hz * (self._phase + i) / self.rate))
                   for i in range(self.frame_samples)]
        self._phase += self.frame_samples
        return struct.pack(f"<{self.frame_samples}h", *samples)

    def write_frame(self, pcm: bytes):
        if self.keep_playback:
            self.played.append(pcm)
        self._next_w += self._dt
        self._pace(self._next_w)

    def close(self):
        pass
