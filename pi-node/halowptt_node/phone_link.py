"""Control channel between the Pi node and the ATAK plugin (UDP 47100, unicast JSON).

phone -> node: hello (identity), ptt (on-screen PTT), tg, volume
node -> phone: status (1 Hz + on change), talker (speaking edges)
"""
import json
import logging
import math
import socket
import threading
import time
from typing import Callable, Dict, Tuple

from . import PROTOCOL_VERSION

log = logging.getLogger("phone")
CLIENT_TIMEOUT_S = 10.0
PTT_REFRESH_TIMEOUT_S = 1.5   # on-screen PTT must be refreshed or it auto-releases


def _clean(o):
    """JSON can't carry NaN; send null instead."""
    if isinstance(o, float) and math.isnan(o):
        return None
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_clean(v) for v in o]
    return o


class PhoneLink:
    def __init__(self, port: int, token: str, status: Callable[[], dict],
                 on_ptt: Callable[[bool], None], on_tg: Callable[[str, int], None],
                 on_volume: Callable[[float], None], default_callsign: str):
        self.token, self.status = token or None, status
        self.on_ptt, self.on_tg, self.on_volume = on_ptt, on_tg, on_volume
        self.clients: Dict[Tuple[str, int], float] = {}
        self.uid, self.callsign = None, default_callsign
        self.ptt = False
        self._ptt_refreshed = 0.0
        self._lock = threading.Lock()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("", port))
        self.sock.settimeout(0.25)
        threading.Thread(target=self._rx_loop, name="phone-rx", daemon=True).start()
        threading.Thread(target=self._status_loop, name="phone-status", daemon=True).start()

    def identity(self):
        return self.uid, self.callsign

    def send(self, msg: dict, addr=None):
        msg = dict(msg, v=PROTOCOL_VERSION)
        if self.token:
            msg["token"] = self.token
        data = json.dumps(_clean(msg)).encode()
        with self._lock:
            targets = [addr] if addr else list(self.clients)
        for a in targets:
            try:
                self.sock.sendto(data, a)
            except OSError as e:
                log.debug("send to %s failed: %s", a, e)

    def push_status(self):
        self.send(dict(self.status(), type="status"))

    def _set_ptt(self, keyed):
        if keyed != self.ptt:
            self.ptt = keyed
            self.on_ptt(keyed)

    def _rx_loop(self):
        while True:
            try:
                data, addr = self.sock.recvfrom(4096)
                m = json.loads(data)
            except socket.timeout:
                continue
            except (OSError, ValueError):
                continue
            if not isinstance(m, dict) or (self.token and m.get("token") != self.token):
                continue
            kind = m.get("type")
            now = time.monotonic()
            if kind == "hello":
                uid = m.get("uid")
                with self._lock:
                    owner_active = any(now - t < CLIENT_TIMEOUT_S for t in self.clients.values())
                    if owner_active and self.uid and uid and uid != self.uid:
                        # Paired to another phone that's still around. On a bridged mesh,
                        # a teammate's broadcast hello can reach us: ignore it.
                        continue
                    if uid and uid != self.uid:
                        self.clients.clear()   # new owner: drop the previous phone's addresses
                    new = addr not in self.clients
                    self.clients[addr] = now
                self.uid = uid or self.uid
                self.callsign = m.get("callsign") or self.callsign
                if new:
                    log.info("phone %s connected (%s / %s)", addr[0], self.callsign, self.uid)
                    self.push_status()
                continue
            with self._lock:
                if addr not in self.clients:
                    continue           # commands only from the paired phone
                self.clients[addr] = now
            if kind == "ptt":
                keyed = bool(m.get("state"))
                if keyed:
                    self._ptt_refreshed = time.monotonic()
                self._set_ptt(keyed)
            elif kind == "tg":
                try:
                    self.on_tg(m.get("action", "set"), int(m.get("value", 0)))
                except (TypeError, ValueError):
                    pass
            elif kind == "volume":
                try:
                    self.on_volume(max(0.0, min(2.0, float(m["value"]) / 100.0)))
                except (KeyError, TypeError, ValueError):
                    pass

    def _status_loop(self):
        while True:
            time.sleep(0.25)
            now = time.monotonic()
            if self.ptt and now - self._ptt_refreshed > PTT_REFRESH_TIMEOUT_S:
                log.warning("phone PTT not refreshed; releasing")
                self._set_ptt(False)
            with self._lock:
                for a, seen in list(self.clients.items()):
                    if now - seen > CLIENT_TIMEOUT_S:
                        del self.clients[a]
                        log.info("phone %s timed out", a[0])
            if int(now * 4) % 4 == 0:  # ~1 Hz
                try:
                    self.push_status()
                except Exception:
                    log.exception("status push failed")
