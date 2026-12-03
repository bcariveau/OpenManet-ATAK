# HaLow PTT

Radio-style push-to-talk over a Wi-Fi HaLow mesh (Heltec HT-HD01 / Morse Micro MM6108),
with a speaker-mic on a Raspberry Pi Zero 2 W and an ATAK plugin for control and map callouts.

```
 Speaker-mic ─USB sound card─ Pi Zero 2 W ─┐
                                            ├─ 2.4 GHz Wi-Fi ─ HT-HD01 ═══ HaLow mesh ═══ teammates
 Android phone (ATAK + plugin) ─────────────┘
```

| Piece | Does |
|---|---|
| **`pi-node/`** (Python, Pi Zero 2 W) | The radio: PTT button → Opus/RTP multicast voice, jitter buffer with FEC/PLC, mixing, talkgroups, 60 s time-out, adaptive bitrate from HaLow link stats and measured voice loss |
| **`atak-plugin/`** (Java, ATAK) | The control panel: auto-discovers and pairs with your Pi; on-screen PTT, talkgroup ±, volume, link/bitrate readout, who's talking; pulsing ring around a teammate's map icon while they transmit |
| **`docs/protocol.md`** | Wire protocol for all three UDP channels |

All audio is handled on the Pi, so the plugin has no native code, audio permissions, or codec.
If the Pi is off, ATAK works as normal and the panel shows "searching".

## Hardware

* Raspberry Pi Zero 2 W running Raspberry Pi OS Lite (Bookworm or later), with its own battery
* A USB sound card with a CM108/CM119 chip (most cheap "USB audio" dongles), a micro-USB OTG adapter,
  and a speaker-mic wired to it
* PTT switch wired **either** to the sound card's volume-down button pads (read via `evdev`) **or**
  to a Pi GPIO pin and ground (read via `gpio`). Optionally, add two more buttons for talkgroup up/down.
* HT-HD01. The phone and the Pi both join its 2.4 GHz Wi-Fi.

## Pi setup

```bash
scp -r pi-node pi@<pi-ip>:
ssh pi@<pi-ip> 'cd pi-node && sudo ./install.sh'
sudo nano /etc/halowptt/node.toml     # sound card, PTT wiring, token, HD01 stats
sudo systemctl restart halowptt-node
journalctl -u halowptt-node -f
```

* Find the sound card name with `arecord -L`. Find the PTT key with `sudo evtest` and press the button.
* Bench test with no hardware: set `[audio] backend = "null"` and `[buttons] backend = "stdin"`,
  then run `python3 -m halowptt_node --config node.toml` and press Enter to key up.

### HaLow link stats from the HT-HD01

The bitrate adapts from two sources. Whichever is worse wins:

1. **Measured voice loss.** Always on and needs nothing from the dongle, but it only updates
   while someone else is talking.
2. **HT-HD01 station stats (SNR/MCS).** Only available if the dongle lets the Pi run `iw`
   on it. To check, from the Pi:
   ```bash
   ssh root@<hd01-ip> iw dev            # does it answer, and what is the HaLow interface called?
   ssh root@<hd01-ip> iw dev <iface> station dump
   ```
   If that works, set up a key login (`ssh-keygen` on the Pi as the `halowptt` user, then
   `ssh-copy-id`) and fill in `station_cmd` / `survey_cmd` in `node.toml`. The panel shows
   `Source hd01+voice` when it's working.

## ATAK plugin build

You need the ATAK-CIV SDK from tak.gov that matches your phone's exact ATAK version.

1. Copy the SDK's `plugintemplate` project and rename its package to `com.openmanet.halowptt`.
2. Replace its `app/src/main/java`, `res/layout`, `res/drawable`, `assets/plugin.xml`, and
   `res/values/strings.xml` with the ones here. Keep the template's `styles.xml`, which supplies
   `ATAKPluginTheme`.
3. Merge `AndroidManifest.xml`: keep the template's meta-data and change the package and label.
4. `./gradlew assembleCivDebug`, then install the APK and load it from ATAK's plugin manager.

The code was written without the SDK at hand. The ATAK APIs it uses are long-standing, but check
these against your SDK's javadoc on the first build. They're marked `VERIFY` in the source:
`Circle` (constructor and setters) and `MapView.getMapResolution()` in `SpeakerHighlighter`.
If your SDK's template uses the newer `IPlugin` entry point instead of `Lifecycle`/`Tool`,
keep the template's entry class and have it create `HalowPttMapComponent`.

## Field-test checklist

1. **Multicast across the HT-HD01s.** This is the biggest unknown, so test it first. Two Pis on
   two dongles, both on TG 1: does voice pass? If not, the dongle is probably routing or NAT-ing
   rather than bridging, or filtering multicast.
2. Pairing: give each phone/Pi pair its own `token`.
3. Walk out to range while watching the panel. The tier should drop to LOW before the audio breaks up.
4. Teammates' rings only appear if their marker is on your map (their ATAK is sharing position).

## Tests

```bash
cd pi-node && python3 -m unittest discover -s tests -t .   # needs libopus0
```

20 tests, covering:
- RTP parsing
- jitter buffer reordering, wraparound, FEC and loss recovery
- bitrate hysteresis
- `iw` output parsing
- Opus encoding at each tier
- two nodes talking over real multicast
- talkgroup isolation
- the time-out timer
- phone pairing and the PTT failsafe

The plugin's `NodeLink` has also been run against the Python node. The rest of the plugin
needs the ATAK SDK to compile.
