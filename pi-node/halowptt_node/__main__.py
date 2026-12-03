"""Entry point: python3 -m halowptt_node --config /etc/halowptt/node.toml"""
import argparse
import logging
import signal
import socket
import threading
import tomllib

from .audio_io import AlsaAudio, NullAudio
from .bitrate import BitratePolicy, PolicyConfig
from .buttons import EvdevButtons, GpioButtons, StdinButtons
from .link_monitor import LinkMonitor
from .phone_link import PhoneLink
from .voice import VoiceConfig, VoiceEngine

log = logging.getLogger("node")


class Node:
    def __init__(self, cfg: dict):
        node, audio_c = cfg.get("node", {}), cfg.get("audio", {})
        mesh, btn = cfg.get("mesh", {}), cfg.get("buttons", {})
        phone_c, link_c = cfg.get("phone", {}), cfg.get("link", {})

        vc = VoiceConfig(**{k: v for k, v in mesh.items() if k in VoiceConfig.__dataclass_fields__})
        for k in ("sample_rate", "half_duplex", "volume", "complexity", "jitter_frames"):
            if k in audio_c:
                setattr(vc, k, audio_c[k])

        if audio_c.get("backend", "alsa") == "null":
            self.audio = NullAudio(vc.sample_rate, vc.frame_samples, audio_c.get("test_tone_hz"))
        else:
            self.audio = AlsaAudio(audio_c.get("capture_device", "plughw:CARD=Device,DEV=0"),
                                   audio_c.get("playback_device", "plughw:CARD=Device,DEV=0"),
                                   vc.sample_rate, vc.frame_samples)

        self.hw_ptt = False
        self.engine = self.link = None
        self.phone = PhoneLink(phone_c.get("port", 47100), phone_c.get("token", ""),
                               self.status, self._phone_ptt, self._tg, self._volume,
                               node.get("name", socket.gethostname()))
        self.engine = VoiceEngine(vc, self.audio, self.phone.identity, self._event)
        self.link = LinkMonitor(
            self.engine, link_c.get("station_cmd", ""), link_c.get("survey_cmd", ""),
            link_c.get("noise_floor_dbm", -101.0), link_c.get("mode", "best"),
            link_c.get("interval_s", 2.0), self.phone.push_status,
            BitratePolicy(PolicyConfig(**link_c.get("policy", {}))))

        backend = btn.get("backend", "none")
        if backend == "evdev":
            self.buttons = EvdevButtons(btn.get("device", "C-Media"),
                                        btn.get("keys", {"KEY_VOLUMEDOWN": "ptt"}), self._button)
        elif backend == "gpio":
            self.buttons = GpioButtons(btn.get("pins", {17: "ptt"}), self._button)
        elif backend == "stdin":
            self.buttons = StdinButtons(self._button)

    # ---- inputs ----------------------------------------------------------------

    def _apply_ptt(self):
        self.engine.set_tx(self.hw_ptt or self.phone.ptt)
        self.phone.push_status()

    def _button(self, action, pressed):
        if action == "ptt":
            self.hw_ptt = pressed
            self._apply_ptt()
        elif pressed and action in ("tg_next", "tg_prev"):
            self._tg("next" if action == "tg_next" else "prev", 0)

    def _phone_ptt(self, keyed):
        self._apply_ptt()

    def _tg(self, action, value):
        tg = self.engine.talkgroup
        if action == "next":
            tg = tg % 254 + 1
        elif action == "prev":
            tg = (tg - 2) % 254 + 1
        else:
            tg = value
        self.engine.set_talkgroup(tg)
        self.phone.push_status()

    def _volume(self, v):
        self.engine.cfg.volume = v
        self.phone.push_status()

    def _event(self, kind, data):
        if kind == "talker":
            self.phone.send(dict(data, type="talker"))
        else:
            self.phone.push_status()

    # ---- status ----------------------------------------------------------------

    def status(self) -> dict:
        e = self.engine
        if e is None:
            return {"node": socket.gethostname(), "starting": True}
        ptt_src = "hw" if self.hw_ptt else "phone" if self.phone.ptt else None
        return {"node": socket.gethostname(), "tx": e.transmitting, "tot": e.tot_tripped,
                "ptt_source": ptt_src, "tg": e.talkgroup, "tier": e.tier.name,
                "bitrate": e.tier.bitrate, "volume": round(e.cfg.volume * 100),
                "link": self.link.status() if self.link else {},
                "talkers": [t.as_dict() for t in e.registry.speaking()]}


def main():
    ap = argparse.ArgumentParser(prog="halowptt_node")
    ap.add_argument("--config", default="/etc/halowptt/node.toml")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    with open(args.config, "rb") as f:
        cfg = tomllib.load(f)
    if "pins" in cfg.get("buttons", {}):  # TOML keys are strings
        cfg["buttons"]["pins"] = {int(k): v for k, v in cfg["buttons"]["pins"].items()}
    Node(cfg)
    log.info("halowptt node running")
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    try:
        stop.wait()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
