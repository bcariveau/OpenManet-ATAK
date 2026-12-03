"""Physical button inputs: speaker-mic PTT and optional talkgroup up/down.

Backends:
  evdev - buttons wired to a CM108/CM119 USB sound card's HID pins (vol+/vol-/mute)
          show up as a keyboard. We grab the device so they don't change system volume.
  gpio  - buttons wired to Pi GPIO pins (to ground; internal pull-ups used).
  stdin - press Enter to toggle PTT, for bench testing over SSH.

Each backend calls on_button(action, pressed) with action in {"ptt","tg_next","tg_prev"}.
"""
import logging
import sys
import threading
import time

log = logging.getLogger("buttons")
ACTIONS = {"ptt", "tg_next", "tg_prev"}


class EvdevButtons:
    def __init__(self, device, keymap, on_button):
        """device: /dev/input/eventN path, or a substring of the device name ('C-Media').
        keymap: {"KEY_VOLUMEDOWN": "ptt", "KEY_VOLUMEUP": "tg_next", ...}"""
        import evdev
        self._evdev = evdev
        self.device, self.on_button = device, on_button
        self.codes = {evdev.ecodes.ecodes[k]: a for k, a in keymap.items()}
        threading.Thread(target=self._run, name="evdev", daemon=True).start()

    def _open(self):
        ev = self._evdev
        if self.device.startswith("/dev/"):
            return ev.InputDevice(self.device)
        for path in ev.list_devices():
            d = ev.InputDevice(path)
            if self.device.lower() in d.name.lower() and ev.ecodes.EV_KEY in d.capabilities():
                return d
        return None

    def _run(self):
        ev = self._evdev
        while True:  # survive USB unplug/replug
            dev = None
            try:
                dev = self._open()
                if dev is None:
                    time.sleep(2)
                    continue
                dev.grab()
                log.info("evdev buttons on %s (%s)", dev.path, dev.name)
                for e in dev.read_loop():
                    if e.type == ev.ecodes.EV_KEY and e.code in self.codes and e.value in (0, 1):
                        self.on_button(self.codes[e.code], e.value == 1)
            except OSError as exc:
                log.warning("evdev device lost: %s", exc)
                self.on_button("ptt", False)  # never leave the mic keyed on unplug
                time.sleep(1)
            finally:
                if dev is not None:
                    try:
                        dev.close()
                    except OSError:
                        pass


class GpioButtons:
    def __init__(self, pinmap, on_button, bounce_s=0.02):
        """pinmap: {17: "ptt", 27: "tg_next", 22: "tg_prev"} (BCM numbering, button to GND)."""
        from gpiozero import Button  # preinstalled on Raspberry Pi OS
        self._buttons = []
        for pin, action in pinmap.items():
            b = Button(int(pin), pull_up=True, bounce_time=bounce_s)
            b.when_pressed = lambda a=action: on_button(a, True)
            b.when_released = lambda a=action: on_button(a, False)
            self._buttons.append(b)
        log.info("gpio buttons: %s", pinmap)


class StdinButtons:
    def __init__(self, on_button):
        self.on_button, self.keyed = on_button, False
        threading.Thread(target=self._run, name="stdin", daemon=True).start()

    def _run(self):
        print("stdin PTT: press Enter to toggle transmit", file=sys.stderr)
        for _ in sys.stdin:
            self.keyed = not self.keyed
            print("TX" if self.keyed else "RX", file=sys.stderr)
            self.on_button("ptt", self.keyed)
