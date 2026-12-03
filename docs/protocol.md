# HaLow PTT wire protocol (v1)

```
  ATAK phone ──Wi-Fi──┐                                   ┌──Wi-Fi── teammate's Pi + phone
                      ├── HT-HD01 ══ HaLow mesh ══ HT-HD01 ┤
  Pi Zero 2 W ─Wi-Fi──┘                                   └── ...
  (speaker-mic)
```

The phone and the Pi are both Wi-Fi clients of the same HT-HD01. There are three UDP
channels. JSON messages are UTF-8, one object per datagram, with `"v": 1`. JSON can't carry
NaN, so unknown numbers are sent as `null`.

## 1. Phone <-> Pi node control (local, unicast)

The node listens on **`47100/udp`**. The phone sends `hello` every 2 s to the configured node
IP and to `255.255.255.255:47100`, then locks onto the first node that answers.

**Pairing:**
- A node serves one phone (identified by ATAK UID) at a time. While that phone is active,
  `hello` messages from other UIDs are ignored, and commands are accepted only from addresses
  that completed a `hello`.
- If `token` is set, every message in both directions must carry it. **Use a different token
  for each phone/Pi pair.** On a bridged mesh, broadcasts can reach teammates' Pis, and
  tokens stop your phone from pairing with someone else's speaker-mic.

### phone -> node
```jsonc
{"v":1,"type":"hello","app":"halow-ptt","uid":"ANDROID-abc","callsign":"VIPER","token":"…"}
{"v":1,"type":"ptt","state":1}   // on-screen PTT. Re-sent every 500 ms while held;
                                  // the node releases if no refresh arrives for 1.5 s.
{"v":1,"type":"tg","action":"next"}            // or "prev", or "set" with "value":N
{"v":1,"type":"volume","value":100}            // speaker volume %, 0..200
```

### node -> phone
```jsonc
// 1 Hz, and immediately on any change
{"v":1,"type":"status","node":"pi-ptt-1","tx":false,"tot":false,"ptt_source":null,
 "tg":1,"tier":"MEDIUM","bitrate":20000,"volume":100,
 "link":{"snr_db":14.0,"mcs":2,"loss_pct":4.1,"peers":3,"source":"hd01+voice","hd01_ok":true},
 "talkers":[{"ssrc":305419896,"uid":"ANDROID-def","callsign":"BRAVO","ip":"10.0.0.12","speaking":true}]}

// on each talker start/stop edge (drives the map rings)
{"v":1,"type":"talker","ssrc":305419896,"uid":"ANDROID-def","callsign":"BRAVO","ip":"10.0.0.12","speaking":true}
```

`ptt_source` is `"hw"` (speaker-mic button), `"phone"` (on-screen), or `null`.
`link.source` shows which inputs are feeding the bitrate decision: `hd01`, `voice`, both, or `none`.

## 2. Voice (mesh-wide multicast, node <-> node)

* Talkgroup `N` (1..254) uses multicast group `239.77.0.N`.
* RTP on port **`47200`**: RFC 3550 header, RFC 7587 Opus payload, PT 111, 48 kHz RTP clock.
* 20 ms frames, mono, 16 kHz audio, 12–32 kbps (adaptive), Opus in-band FEC at the lower tiers.
* Packets are marked DSCP EF (`0xB8`).
* The marker bit is set on the first packet of each talk-spurt.
* There's a 60 s transmit time-out; the operator must release PTT to reset it.

| Tier | Bitrate | FEC | Chosen when (worst input wins) |
|---|---|---|---|
| HIGH | 32 kbps | off | SNR ≥ 18 dB, MCS ≥ 3, loss < 3 % |
| MEDIUM | 20 kbps | on, 10 % | SNR 10–18 dB, MCS 1–2, loss 3–10 % |
| LOW | 12 kbps | on, 25 % | SNR < 10 dB, MCS 0, loss ≥ 10 % |

The tier drops after 2 consecutive bad samples, straight to the tier needed. It climbs one
tier at a time after 5 consecutive good samples. Samples arrive every 2 s.

## 3. Talker control (mesh-wide multicast)

On the same group, port **`47201`**:

```jsonc
{"v":1,"type":"talk","state":1,"ssrc":305419896,"uid":"ANDROID-abc","callsign":"VIPER","tg":1}
```

Sent 3x at key-up, every 1 s while transmitting, and 3x at release (`state:0`).
`uid` and `callsign` are those of the phone paired with the transmitting node, so receivers
can find that teammate's marker on the ATAK map.
