"""Voice engine: speaker-mic audio <-> Opus/RTP multicast over the HaLow mesh.

Threads:
  capture  - reads 20 ms frames; while keyed, encodes and sends RTP; sends talk control
  rx-voice - receives RTP from peers into per-SSRC jitter buffers
  rx-ctrl  - receives talk control (SSRC -> ATAK UID/callsign)
  playout  - every 20 ms pulls one frame per stream, decodes, mixes, plays
"""
import array
import json
import logging
import random
import socket
import struct
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

from . import PROTOCOL_VERSION, jitter, rtp
from .bitrate import Tier
from .opus import Decoder, Encoder
from .talkers import Talker, TalkerRegistry

log = logging.getLogger("voice")
RTP_CLOCK = 48000  # RFC 7587: the Opus RTP clock is always 48 kHz
DSCP_EF = 0xB8


@dataclass
class VoiceConfig:
    sample_rate: int = 16000
    frame_ms: int = 20
    group_prefix: str = "239.77.0."
    voice_port: int = 47200
    ctrl_port: int = 47201
    multicast_ttl: int = 2
    multicast_loop: bool = False
    iface_ip: str = "0.0.0.0"
    talkgroup: int = 1
    half_duplex: bool = True       # mute the speaker while you transmit (speaker-mic feedback)
    tot_s: float = 60.0            # transmit time-out timer
    jitter_frames: int = 3         # 60 ms prebuffer
    volume: float = 1.0
    complexity: int = 5

    @property
    def frame_samples(self):
        return self.sample_rate * self.frame_ms // 1000


class _Stream:
    def __init__(self, cfg: VoiceConfig):
        self.jb = jitter.JitterBuffer(cfg.jitter_frames, max_frames=25, max_conceal=5)
        self.dec = Decoder(cfg.sample_rate)
        self.last_rx = time.monotonic()


def _mcast_rx_socket(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    # Linux delivers every group joined by *any* socket on the host to all sockets bound
    # to this port unless IP_MULTICAST_ALL is off. Without this, talkgroups leak.
    try:
        s.setsockopt(socket.IPPROTO_IP, getattr(socket, "IP_MULTICAST_ALL", 49), 0)
    except OSError:
        pass
    s.bind(("", port))
    s.settimeout(0.5)
    return s


def _membership(sock, group, iface_ip, add):
    mreq = struct.pack("4s4s", socket.inet_aton(group), socket.inet_aton(iface_ip))
    opt = socket.IP_ADD_MEMBERSHIP if add else socket.IP_DROP_MEMBERSHIP
    try:
        sock.setsockopt(socket.IPPROTO_IP, opt, mreq)
    except OSError as e:
        log.warning("multicast %s %s failed: %s", "join" if add else "leave", group, e)


class VoiceEngine:
    def __init__(self, cfg: VoiceConfig, audio, identity: Callable[[], tuple],
                 on_event: Callable[[str, dict], None]):
        """identity() -> (uid, callsign) of the paired ATAK user.
        on_event(kind, data): kind in {"tx", "talker"}."""
        self.cfg, self.audio, self.identity, self.on_event = cfg, audio, identity, on_event
        self.ssrc = random.getrandbits(32)
        self.tier = Tier.HIGH
        self._enc = Encoder(cfg.sample_rate, self.tier.bitrate, cfg.complexity)
        self._enc_lock = threading.Lock()
        self._streams = {}
        self._streams_lock = threading.Lock()
        self._rx_received = self._rx_lost = 0   # totals across finished streams
        self.registry = TalkerRegistry(self._talker_changed)

        self.tx_requested = False
        self.transmitting = False
        self.tot_tripped = False
        self._running = True

        self._tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        self._tx.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, cfg.multicast_ttl)
        self._tx.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, int(cfg.multicast_loop))
        self._tx.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, DSCP_EF)
        if cfg.iface_ip != "0.0.0.0":
            self._tx.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF,
                                socket.inet_aton(cfg.iface_ip))
        self._rx_voice = _mcast_rx_socket(cfg.voice_port)
        self._rx_ctrl = _mcast_rx_socket(cfg.ctrl_port)
        self.talkgroup = 0
        self.set_talkgroup(cfg.talkgroup)

        self._threads = [threading.Thread(target=f, name=n, daemon=True) for f, n in (
            (self._capture_loop, "capture"), (self._rx_voice_loop, "rx-voice"),
            (self._rx_ctrl_loop, "rx-ctrl"), (self._playout_loop, "playout"))]
        for t in self._threads:
            t.start()

    # ---- control ---------------------------------------------------------------

    @property
    def group(self):
        return f"{self.cfg.group_prefix}{self.talkgroup}"

    def set_talkgroup(self, tg: int):
        tg = max(1, min(254, int(tg)))
        if tg == self.talkgroup:
            return
        old = self.group if self.talkgroup else None
        self.talkgroup = tg
        for s in (self._rx_voice, self._rx_ctrl):
            if old:
                _membership(s, old, self.cfg.iface_ip, False)
            _membership(s, self.group, self.cfg.iface_ip, True)
        with self._streams_lock:
            self._streams.clear()
        log.info("talkgroup %d (%s)", tg, self.group)

    def set_tx(self, keyed: bool):
        self.tx_requested = keyed
        if not keyed:
            self.tot_tripped = False

    def set_tier(self, tier: Tier):
        with self._enc_lock:
            self._enc.set_bitrate(tier.bitrate)
            self._enc.set_fec(tier.fec, tier.loss_pct)
            self.tier = tier
        log.info("bitrate tier %s (%d bps, fec=%s)", tier.name, tier.bitrate, tier.fec)

    def rx_counters(self):
        """(frames received, frames lost) since start, for loss-based link estimation."""
        with self._streams_lock:
            return (self._rx_received + sum(s.jb.received for s in self._streams.values()),
                    self._rx_lost + sum(s.jb.lost for s in self._streams.values()))

    def stop(self):
        self._running = False
        self.set_tx(False)

    # ---- talk control ----------------------------------------------------------

    def _send_talk(self, talking, repeat=1):
        uid, callsign = self.identity()
        msg = json.dumps({"v": PROTOCOL_VERSION, "type": "talk", "state": int(talking),
                          "ssrc": self.ssrc, "uid": uid, "callsign": callsign,
                          "tg": self.talkgroup}).encode()
        for _ in range(repeat):
            try:
                self._tx.sendto(msg, (self.group, self.cfg.ctrl_port))
            except OSError as e:
                log.debug("ctrl send failed: %s", e)

    def _talker_changed(self, t: Talker):
        self.on_event("talker", t.as_dict())

    # ---- threads ---------------------------------------------------------------

    def _capture_loop(self):
        seq, ts, marker = random.getrandbits(16), random.getrandbits(32), True
        tx_start = last_ctrl = 0.0
        ts_step = RTP_CLOCK * self.cfg.frame_ms // 1000
        while self._running:
            try:
                pcm = self.audio.read_frame()
            except Exception as e:  # device unplugged etc.
                log.error("capture failed: %s", e)
                time.sleep(1)
                continue
            now = time.monotonic()
            want = self.tx_requested and not self.tot_tripped
            if want and not self.transmitting:
                self.transmitting, tx_start, last_ctrl, marker = True, now, now, True
                self._send_talk(True, repeat=3)
                self.on_event("tx", {"tx": True})
            elif self.transmitting and not want:
                self.transmitting = False
                self._send_talk(False, repeat=3)
                self.on_event("tx", {"tx": False, "tot": self.tot_tripped})
            if not self.transmitting:
                continue
            if now - tx_start > self.cfg.tot_s:
                log.warning("TOT: transmit exceeded %.0f s, un-keying", self.cfg.tot_s)
                self.tot_tripped = True
                continue  # next iteration sends the un-key
            if now - last_ctrl >= 1.0:
                self._send_talk(True)
                last_ctrl = now
            with self._enc_lock:
                payload = self._enc.encode(pcm)
            try:
                self._tx.sendto(rtp.build(marker, rtp.PT_OPUS, seq, ts, self.ssrc, payload),
                                (self.group, self.cfg.voice_port))
            except OSError as e:
                log.debug("voice send failed: %s", e)
            marker = False
            seq = (seq + 1) & 0xFFFF
            ts = (ts + ts_step) & 0xFFFFFFFF

    def _rx_voice_loop(self):
        while self._running:
            try:
                data, (ip, _) = self._rx_voice.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                time.sleep(0.1)
                continue
            p = rtp.parse(data)
            if p is None or p.payload_type != rtp.PT_OPUS or p.ssrc == self.ssrc:
                continue
            with self._streams_lock:
                st = self._streams.get(p.ssrc)
                if st is None:
                    st = self._streams[p.ssrc] = _Stream(self.cfg)
                st.jb.offer(p.seq, p.payload)
                st.last_rx = time.monotonic()
            self.registry.on_audio(p.ssrc, ip, time.monotonic())

    def _rx_ctrl_loop(self):
        while self._running:
            try:
                data, (ip, _) = self._rx_ctrl.recvfrom(2048)
                m = json.loads(data)
            except socket.timeout:
                continue
            except (OSError, ValueError):
                continue
            if not isinstance(m, dict) or m.get("type") != "talk" or m.get("ssrc") == self.ssrc:
                continue
            if m.get("tg") not in (None, self.talkgroup):
                continue
            try:
                ssrc = int(m["ssrc"])
            except (KeyError, TypeError, ValueError):
                continue
            self.registry.on_control(ssrc, m.get("uid"), m.get("callsign"), ip,
                                     bool(m.get("state")), time.monotonic())

    def _playout_loop(self):
        n = self.cfg.frame_samples
        silence = bytes(n * 2)
        while self._running:
            decoded = []
            now = time.monotonic()
            with self._streams_lock:
                polled = []
                for ssrc, st in list(self._streams.items()):
                    kind, payload = st.jb.poll()
                    if kind == jitter.NONE and not st.jb.playing and now - st.last_rx > 2.0:
                        self._rx_received += st.jb.received
                        self._rx_lost += st.jb.lost
                        del self._streams[ssrc]
                        continue
                    polled.append((st, kind, payload))
            for st, kind, payload in polled:
                try:
                    if kind == jitter.DATA:
                        decoded.append(st.dec.decode(payload, n))
                    elif kind == jitter.FEC:
                        decoded.append(st.dec.decode(payload, n, fec=True))
                    elif kind == jitter.PLC:
                        decoded.append(st.dec.decode(None, n))
                except Exception as e:
                    log.debug("decode error: %s", e)
            if self.transmitting and self.cfg.half_duplex:
                decoded = []
            out = self._mix(decoded, n) if decoded else silence
            try:
                self.audio.write_frame(out)
            except Exception as e:
                log.error("playback failed: %s", e)
                time.sleep(self.cfg.frame_ms / 1000)
            self.registry.tick(time.monotonic())

    def _mix(self, frames, n):
        vol = self.cfg.volume
        if len(frames) == 1 and vol == 1.0:
            return frames[0]
        acc = [0] * n
        for f in frames:
            a = array.array("h", f)
            for i in range(min(n, len(a))):
                acc[i] += a[i]
        out = array.array("h", (max(-32768, min(32767, int(v * vol))) for v in acc))
        return out.tobytes()
