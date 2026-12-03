"""Two VoiceEngines over real multicast on loopback, plus a fake ATAK phone on PhoneLink."""
import json
import socket
import struct
import time
import unittest

from halowptt_node.audio_io import NullAudio
from halowptt_node.bitrate import Tier
from halowptt_node.phone_link import PhoneLink
from halowptt_node.voice import VoiceConfig, VoiceEngine


def cfg(**kw):
    return VoiceConfig(iface_ip="127.0.0.1", multicast_loop=True, voice_port=47290,
                       ctrl_port=47291, **kw)


def peak(pcm):
    return max(abs(v) for v in struct.unpack(f"<{len(pcm) // 2}h", pcm))


class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.events_b = []
        self.audio_a = NullAudio(16000, 320, tone_hz=440)
        self.audio_b = NullAudio(16000, 320, keep_playback=True)
        self.a = VoiceEngine(cfg(), self.audio_a, lambda: ("UID-A", "ALPHA"), lambda k, d: None)
        self.b = VoiceEngine(cfg(), self.audio_b, lambda: ("UID-B", "BRAVO"),
                             lambda k, d: self.events_b.append((k, d)))

    def tearDown(self):
        self.a.stop(); self.b.stop()
        time.sleep(0.1)

    def heard(self):
        return [p for p in self.audio_b.played if peak(p) > 1000]

    def test_voice_and_talker_identity(self):
        self.a.set_tx(True)
        time.sleep(0.6)
        self.a.set_tx(False)
        time.sleep(0.8)
        self.assertGreater(len(self.heard()), 15, "B should have played ~25 frames of tone")
        talkers = [d for k, d in self.events_b if k == "talker"]
        self.assertEqual(talkers[0]["uid"], "UID-A")
        self.assertEqual(talkers[0]["callsign"], "ALPHA")
        self.assertTrue(talkers[0]["speaking"])
        self.assertFalse(talkers[-1]["speaking"])

    def test_low_tier_still_works_and_talkgroups_isolate(self):
        self.a.set_tier(Tier.LOW)
        self.b.set_talkgroup(2)
        self.a.set_tx(True); time.sleep(0.5); self.a.set_tx(False); time.sleep(0.3)
        self.assertEqual(self.heard(), [], "different talkgroup must not be heard")
        self.audio_b.played.clear()
        self.a.set_talkgroup(2)
        self.a.set_tx(True); time.sleep(0.5); self.a.set_tx(False); time.sleep(0.5)
        self.assertGreater(len(self.heard()), 10)

    def test_time_out_timer(self):
        self.a.cfg.tot_s = 0.3
        self.a.set_tx(True)
        time.sleep(0.6)
        self.assertTrue(self.a.tot_tripped)
        self.assertFalse(self.a.transmitting)
        self.a.set_tx(False)
        self.assertFalse(self.a.tot_tripped)


class PhoneControl(unittest.TestCase):
    def test_hello_ptt_failsafe(self):
        keyed = []
        link = PhoneLink(47299, "s3cret", lambda: {"tx": bool(keyed and keyed[-1])},
                         keyed.append, lambda a, v: None, lambda v: None, "node")
        phone = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        phone.settimeout(1)
        send = lambda m: phone.sendto(json.dumps(m).encode(), ("127.0.0.1", 47299))
        send({"v": 1, "type": "hello", "uid": "UID-X", "callsign": "XRAY", "token": "nope"})
        with self.assertRaises(socket.timeout):
            phone.recvfrom(4096)                      # wrong token ignored
        send({"v": 1, "type": "hello", "uid": "UID-X", "callsign": "XRAY", "token": "s3cret"})
        status = json.loads(phone.recvfrom(4096)[0])
        self.assertEqual(status["type"], "status")
        self.assertEqual(link.identity(), ("UID-X", "XRAY"))
        send({"v": 1, "type": "ptt", "state": 1, "token": "s3cret"})
        time.sleep(0.2)
        self.assertEqual(keyed, [True])
        time.sleep(1.8)                                # no refresh -> auto release
        self.assertEqual(keyed, [True, False])

    def test_pairing_ignores_other_phones(self):
        keyed = []
        link = PhoneLink(47298, "", lambda: {}, keyed.append, lambda a, v: None,
                         lambda v: None, "node")
        mine, other = (socket.socket(socket.AF_INET, socket.SOCK_DGRAM) for _ in range(2))
        mine.sendto(json.dumps({"type": "hello", "uid": "MINE"}).encode(), ("127.0.0.1", 47298))
        time.sleep(0.2)
        other.sendto(json.dumps({"type": "hello", "uid": "OTHER"}).encode(), ("127.0.0.1", 47298))
        other.sendto(json.dumps({"type": "ptt", "state": 1}).encode(), ("127.0.0.1", 47298))
        time.sleep(0.2)
        self.assertEqual(link.identity()[0], "MINE")
        self.assertEqual(keyed, [], "unpaired phone must not key the mic")
        mine.sendto(json.dumps({"type": "ptt", "state": 1}).encode(), ("127.0.0.1", 47298))
        time.sleep(0.2)
        self.assertEqual(keyed, [True])


if __name__ == "__main__":
    unittest.main()
