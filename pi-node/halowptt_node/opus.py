"""Minimal ctypes binding to the system libopus (apt: libopus0). No pip dependency."""
import ctypes
import ctypes.util

OPUS_APPLICATION_VOIP = 2048
OPUS_SET_BITRATE = 4002
OPUS_SET_COMPLEXITY = 4010
OPUS_SET_INBAND_FEC = 4012
OPUS_SET_PACKET_LOSS_PERC = 4014
OPUS_SET_SIGNAL = 4024
OPUS_SIGNAL_VOICE = 3001
MAX_PACKET = 1275

_lib = None


def _load():
    global _lib
    if _lib is None:
        lib = ctypes.CDLL(ctypes.util.find_library("opus") or "libopus.so.0")
        lib.opus_encoder_create.restype = ctypes.c_void_p
        lib.opus_encoder_create.argtypes = [ctypes.c_int32, ctypes.c_int, ctypes.c_int,
                                            ctypes.POINTER(ctypes.c_int)]
        lib.opus_encode.restype = ctypes.c_int32
        lib.opus_encode.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int,
                                    ctypes.c_char_p, ctypes.c_int32]
        lib.opus_encoder_destroy.argtypes = [ctypes.c_void_p]
        lib.opus_decoder_create.restype = ctypes.c_void_p
        lib.opus_decoder_create.argtypes = [ctypes.c_int32, ctypes.c_int,
                                            ctypes.POINTER(ctypes.c_int)]
        lib.opus_decode.restype = ctypes.c_int
        lib.opus_decode.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int32,
                                    ctypes.c_char_p, ctypes.c_int, ctypes.c_int]
        lib.opus_decoder_destroy.argtypes = [ctypes.c_void_p]
        lib.opus_strerror.restype = ctypes.c_char_p
        lib.opus_strerror.argtypes = [ctypes.c_int]
        _lib = lib
    return _lib


class OpusError(RuntimeError):
    def __init__(self, code):
        super().__init__(f"opus error {code}: {_load().opus_strerror(code).decode()}")


class Encoder:
    """Mono 16-bit PCM in, Opus packets out."""

    def __init__(self, sample_rate=16000, bitrate=32000, complexity=5):
        lib = _load()
        err = ctypes.c_int()
        self._st = lib.opus_encoder_create(sample_rate, 1, OPUS_APPLICATION_VOIP, ctypes.byref(err))
        if err.value != 0:
            raise OpusError(err.value)
        self._out = ctypes.create_string_buffer(MAX_PACKET)
        self._ctl(OPUS_SET_SIGNAL, OPUS_SIGNAL_VOICE)
        self._ctl(OPUS_SET_COMPLEXITY, complexity)
        self.set_bitrate(bitrate)

    def _ctl(self, request, value):
        # opus_encoder_ctl is variadic; pass the int explicitly typed.
        rc = _load().opus_encoder_ctl(ctypes.c_void_p(self._st), ctypes.c_int(request),
                                      ctypes.c_int32(value))
        if rc != 0:
            raise OpusError(rc)

    def set_bitrate(self, bps):
        self._ctl(OPUS_SET_BITRATE, bps)

    def set_fec(self, enabled, loss_pct):
        self._ctl(OPUS_SET_INBAND_FEC, 1 if enabled else 0)
        self._ctl(OPUS_SET_PACKET_LOSS_PERC, loss_pct)

    def encode(self, pcm: bytes) -> bytes:
        n = _load().opus_encode(self._st, pcm, len(pcm) // 2, self._out, MAX_PACKET)
        if n < 0:
            raise OpusError(n)
        return self._out.raw[:n]

    def close(self):
        if self._st:
            _load().opus_encoder_destroy(self._st)
            self._st = None

    __del__ = close


class Decoder:
    def __init__(self, sample_rate=16000):
        lib = _load()
        err = ctypes.c_int()
        self._st = lib.opus_decoder_create(sample_rate, 1, ctypes.byref(err))
        if err.value != 0:
            raise OpusError(err.value)
        self._pcm = ctypes.create_string_buffer(5760 * 2)

    def decode(self, packet, frame_samples, fec=False) -> bytes:
        """packet=None runs packet-loss concealment. fec=True recovers the *previous*
        frame from this packet's in-band FEC data."""
        n = _load().opus_decode(self._st, packet, len(packet) if packet else 0,
                                self._pcm, frame_samples, 1 if fec else 0)
        if n < 0:
            raise OpusError(n)
        return self._pcm.raw[:n * 2]

    def close(self):
        if self._st:
            _load().opus_decoder_destroy(self._st)
            self._st = None

    __del__ = close
