"""Passive DPI-mode reader (receiver interface 2, input report id 5).

Observed on hardware (mouse with two DPI modes configured):
  05 06 01 04 01 1f 00 1f 00 ...   mode 1
  05 06 01 04 02 3f 00 3f 00 ...   mode 2
HYPOTHESIS (decode not yet confirmed against known DPI values):
  byte 4 = DPI mode slot (1-based, among enabled modes)
  bytes 5 and 7 = X / Y DPI as (DPI / 50) - 1
  CONFIRMED for 1600 -> 1f and 3200 -> 3f (user-reported blue=1600, pink=3200).
  NOT confirmed: other values. One byte covers up to 12800 DPI; the sensor goes to
  26000, so byte 6 (always 00 so far) probably holds the high bits (hypothesis).
Reports arrive only when the DPI button is pressed (nothing periodic), so the current
mode is unknown until the first press after start. Read-only: opens O_RDONLY.
"""
import json
import os
import select
import threading
import time
from dataclasses import dataclass

from .discovery import find_hidraw

REPORT_ID = 0x05
HEADER = bytes([0x06, 0x01, 0x04])     # bytes 1..3 of every observed report
MIN_DPI, MAX_DPI, STEP = 50, 26000, 50


@dataclass(frozen=True)
class DpiEvent:
    slot: int
    dpi_x: int
    dpi_y: int
    raw: bytes

    @property
    def dpi(self) -> int:
        return self.dpi_x


class DpiDecodeError(Exception):
    pass


def decode(buf: bytes) -> DpiEvent:
    buf = bytes(buf)
    if len(buf) < 8 or buf[0] != REPORT_ID or buf[1:4] != HEADER:
        raise DpiDecodeError("not a DPI report")
    slot, cx, cy = buf[4], buf[5], buf[7]
    if slot < 1:
        raise DpiDecodeError(f"bad slot {slot}")
    x, y = (cx + 1) * STEP, (cy + 1) * STEP
    if not (MIN_DPI <= x <= MAX_DPI and MIN_DPI <= y <= MAX_DPI):
        raise DpiDecodeError(f"DPI out of range: {x}/{y}")
    return DpiEvent(slot, x, y, buf)


class DpiReader:
    """Background thread: calls on_event(DpiEvent) for each DPI report."""

    def __init__(self, on_event, finder=None, opener=os.open, state_file=None):
        self._cb = on_event
        self._finder = finder or (lambda: find_hidraw(interface="02"))
        self._open = opener
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self.state_file = state_file
        self.last = None            # last DpiEvent
        self.last_ts = None
        self.available = False      # interface 2 readable
        self._load()

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _load(self):
        if not self.state_file:
            return
        try:
            with open(self.state_file) as f:
                d = json.load(f)
            self.last = decode(bytes.fromhex(d["raw"]))
            self.last_ts = float(d["ts"])
        except (OSError, ValueError, KeyError, DpiDecodeError):
            pass

    def _save(self, ev, ts):
        if not self.state_file:
            return
        try:
            os.makedirs(os.path.dirname(self.state_file), exist_ok=True)
            with open(self.state_file, "w") as f:
                json.dump({"raw": ev.raw.hex(), "ts": ts}, f)
        except OSError:
            pass

    def handle(self, data: bytes, now=None):
        try:
            ev = decode(data)
        except DpiDecodeError:
            return None
        now = time.time() if now is None else now
        self.last, self.last_ts = ev, now
        self._save(ev, now)
        self._cb(ev)
        return ev

    def _run(self):
        while not self._stop.is_set():
            path = self._finder()
            fd = None
            if path:
                try:
                    fd = self._open(path, os.O_RDONLY | os.O_NONBLOCK)
                except OSError:
                    fd = None
            self.available = fd is not None
            if fd is None:
                self._stop.wait(10)
                continue
            try:
                while not self._stop.is_set():
                    r, _, _ = select.select([fd], [], [], 1.0)
                    if r:
                        data = os.read(fd, 256)
                        if not data:
                            break
                        self.handle(data)
            except OSError:
                pass                     # unplugged: rediscover
            finally:
                os.close(fd)
                self.available = False
