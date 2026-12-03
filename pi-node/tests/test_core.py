import math
import struct
import unittest

from halowptt_node import jitter, rtp
from halowptt_node.bitrate import BitratePolicy, LinkSample, Peer, Tier, aggregate
from halowptt_node.iwparse import parse_station_dump, parse_survey_noise
from halowptt_node.opus import Decoder, Encoder
from halowptt_node.talkers import TalkerRegistry

STATION_DUMP = """Station 0c:bf:74:00:00:01 (on wlan0)
\tinactive time:\t140 ms
\trx bytes:\t123456
\tsignal:  \t-84 [-84] dBm
\tsignal avg:\t-82 dBm
\ttx bitrate:\t1.3 MBit/s MCS 2
\trx bitrate:\t0.6 MBit/s MCS 1
Station 0C:BF:74:00:00:02 (on wlan0)
\tinactive time:\t90000 ms
\tsignal:  \t-70 dBm
\ttx bitrate:\t7.8 MBit/s S1G-MCS 7 NSS 1
"""
SURVEY = """Survey data from wlan0
\tfrequency:\t\t915 MHz
\tnoise:\t\t\t-99 dBm
Survey data from wlan0
\tfrequency:\t\t917 MHz [in use]
\tnoise:\t\t\t-103 dBm
"""


class Rtp(unittest.TestCase):
    def test_round_trip(self):
        p = rtp.parse(rtp.build(True, 111, 65535, 0xFFFFFFF0, 0xDEADBEEF, b"\x01\x02\x03"))
        self.assertEqual((p.marker, p.payload_type, p.seq, p.timestamp, p.ssrc, p.payload),
                         (True, 111, 65535, 0xFFFFFFF0, 0xDEADBEEF, b"\x01\x02\x03"))

    def test_rejects_garbage(self):
        self.assertIsNone(rtp.parse(b"\x80" * 5))
        self.assertIsNone(rtp.parse(b"\x40" + bytes(19)))
        self.assertIsNone(rtp.parse(b"\x8f" + bytes(19)))

    def test_extension_and_padding(self):
        b = bytearray(25)
        b[0], b[1], b[15] = 0x80 | 0x20 | 0x10, 111, 1
        b[20:23], b[-1] = b"\x09\x08\x07", 2
        self.assertEqual(rtp.parse(bytes(b)).payload, b"\x09\x08\x07")


class Jitter(unittest.TestCase):
    def test_in_order_after_prebuffer(self):
        jb = jitter.JitterBuffer(3)
        jb.offer(10, b"a"); jb.offer(11, b"b")
        self.assertEqual(jb.poll(), (jitter.NONE, None))
        jb.offer(12, b"c")
        self.assertEqual([jb.poll()[1] for _ in range(3)], [b"a", b"b", b"c"])

    def test_reorder_and_fec(self):
        jb = jitter.JitterBuffer(3)
        for s, p in ((2, b"2"), (0, b"0"), (3, b"3")):
            jb.offer(s, p)
        self.assertEqual(jb.poll(), (jitter.DATA, b"0"))
        self.assertEqual(jb.poll(), (jitter.FEC, b"2"))
        self.assertEqual(jb.poll(), (jitter.DATA, b"2"))
        self.assertEqual(jb.poll(), (jitter.DATA, b"3"))
        self.assertEqual(jb.lost, 1)

    def test_seq_wrap(self):
        jb = jitter.JitterBuffer(2)
        for s, p in ((65534, b"1"), (65535, b"2"), (0, b"3"), (1, b"4")):
            jb.offer(s, p)
        self.assertEqual([jb.poll()[1] for _ in range(4)], [b"1", b"2", b"3", b"4"])

    def test_late_drain_restart(self):
        jb = jitter.JitterBuffer(1, max_conceal=2)
        jb.offer(5, b"5"); jb.poll()
        jb.offer(4, b"4")
        self.assertEqual(jb.late_drops, 1)
        self.assertEqual([jb.poll()[0] for _ in range(3)], [jitter.PLC, jitter.PLC, jitter.NONE])
        self.assertEqual(jb.lost, 0, "end-of-spurt drain is not loss")
        jb.offer(100, b"x")
        self.assertEqual(jb.poll(), (jitter.DATA, b"x"))

    def test_overflow_bounded(self):
        jb = jitter.JitterBuffer(2, max_frames=4)
        for i in range(10):
            jb.offer(i, bytes([i]))
        self.assertEqual((len(jb.frames), jb.overflow_skips), (4, 6))
        self.assertEqual(jb.poll()[1], b"\x06")


class Bitrate(unittest.TestCase):
    def test_hysteresis(self):
        p = BitratePolicy()
        bad, good = LinkSample(snr_db=5), LinkSample(snr_db=25)
        self.assertEqual(p.update(bad), Tier.HIGH)
        self.assertEqual(p.update(bad), Tier.LOW)
        for _ in range(4):
            p.update(good)
        self.assertEqual(p.current, Tier.LOW)
        self.assertEqual(p.update(good), Tier.MEDIUM)
        p.update(bad)
        for _ in range(4):
            p.update(good)
        self.assertEqual(p.current, Tier.MEDIUM)
        self.assertEqual(p.update(good), Tier.HIGH)
        self.assertEqual(p.update(LinkSample()), Tier.HIGH)

    def test_worst_vote_wins(self):
        p = BitratePolicy()
        self.assertEqual(p.classify(LinkSample(30, 0)), Tier.LOW)
        self.assertEqual(p.classify(LinkSample(30, 2)), Tier.MEDIUM)
        self.assertEqual(p.classify(LinkSample(mcs=7)), Tier.HIGH)
        self.assertEqual(p.classify(LinkSample(30, 7, loss_pct=12)), Tier.LOW)
        self.assertEqual(p.classify(LinkSample(loss_pct=4)), Tier.MEDIUM)

    def test_aggregate(self):
        peers = [Peer("a", 8, 1, 100), Peer("b", 22, 4, 100), Peer("c", 40, 7, 60000)]
        self.assertEqual(aggregate(peers, "best").snr_db, 22)
        self.assertEqual(aggregate(peers, "best").active_peers, 2)
        self.assertEqual(aggregate(peers, "worst").snr_db, 8)
        self.assertTrue(math.isnan(aggregate([], "best").snr_db))


class IwParse(unittest.TestCase):
    def test_station_dump(self):
        a, b = parse_station_dump(STATION_DUMP, -101)
        self.assertEqual((a.mac, a.signal_dbm, a.snr_db, a.tx_mcs, a.inactive_ms),
                         ("0c:bf:74:00:00:01", -82, 19, 2, 140))
        self.assertEqual((b.mac, b.tx_mcs, b.tx_bitrate_mbps), ("0c:bf:74:00:00:02", 7, 7.8))
        self.assertEqual(aggregate([a, b], "best").snr_db, 19)  # b is stale

    def test_survey(self):
        self.assertEqual(parse_survey_noise(SURVEY), -103)
        self.assertIsNone(parse_survey_noise("nothing"))


class Talkers(unittest.TestCase):
    def test_lifecycle(self):
        ev = []
        r = TalkerRegistry(lambda t: ev.append((t.ssrc, t.callsign, t.speaking)))
        r.on_control(2, "UID-2", "VIPER", "10.0.0.9", True, 0)
        r.on_audio(2, "10.0.0.9", 0.05)
        r.on_audio(1, "10.0.0.7", 0.0)
        r.tick(0.3)
        self.assertEqual(len(r.speaking()), 2)
        r.tick(0.6)  # ssrc 1 silent > 0.4 s; ssrc 2 too
        r.on_audio(2, "10.0.0.9", 0.61)
        r.on_control(2, "UID-2", "VIPER", "10.0.0.9", False, 0.62)
        self.assertEqual(ev, [(2, "VIPER", True), (1, None, True), (2, "VIPER", False),
                              (1, None, False), (2, "VIPER", True), (2, "VIPER", False)])


class Opus(unittest.TestCase):
    def test_round_trip_and_tiers(self):
        n = 320
        tone = struct.pack(f"<{n}h", *[int(8000 * math.sin(2 * math.pi * 440 * i / 16000))
                                       for i in range(n)])
        enc, dec = Encoder(16000, 32000), Decoder(16000)
        sizes = {}
        for tier in Tier:
            enc.set_bitrate(tier.bitrate)
            enc.set_fec(tier.fec, tier.loss_pct)
            pkts = [enc.encode(tone) for _ in range(50)]
            sizes[tier] = sum(map(len, pkts[10:])) / 40
            out = dec.decode(pkts[-1], n)
            self.assertEqual(len(out), n * 2)
            self.assertGreater(max(abs(v) for v in struct.unpack(f"<{n}h", out)), 1000)
        self.assertGreater(sizes[Tier.HIGH], sizes[Tier.LOW] * 1.8)  # ~80 B vs ~30 B
        self.assertEqual(len(dec.decode(None, n)), n * 2)                # PLC
        self.assertEqual(len(dec.decode(pkts[-1], n, fec=True)), n * 2)  # FEC


if __name__ == "__main__":
    unittest.main()
