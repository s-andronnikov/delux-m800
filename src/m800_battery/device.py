"""Device access. This is the ONLY module that touches ioctl, and it has
exactly one write path (_send_query) that sends protocol.build_query()."""
import fcntl
import os
import time

from . import protocol, settings
from .protocol import REPORT_LEN, REPORT_ID, ProtocolError, Reading

_IOC_RW = 3 << 30


def _hid_ioctl(nr: int, length: int) -> int:
    return _IOC_RW | (length << 16) | (ord("H") << 8) | nr


HIDIOCSFEATURE = _hid_ioctl(0x06, REPORT_LEN)
HIDIOCGFEATURE = _hid_ioctl(0x07, REPORT_LEN)


class DeviceError(Exception):
    pass


class NoReplyError(DeviceError):
    """Device opened fine but never produced a valid reply (asleep/off/stale)."""


class Device:
    def __init__(self, path, ioctl=fcntl.ioctl, opener=os.open, closer=os.close,
                 sleep=time.sleep):
        self.path = path
        self._ioctl, self._open, self._close, self._sleep = ioctl, opener, closer, sleep
        # Start at a time-derived value: the receiver may ignore a repeated seq
        # (unconfirmed), and each process start must not reuse the previous one.
        self._seq = int(time.time() * 1000) % 256
        self._fd = None

    def _next_seq(self) -> int:
        self._seq = (self._seq + 1) % 256
        return self._seq

    def _send_query(self, seq: int) -> None:
        pkt = protocol.build_query(seq)
        assert len(pkt) == REPORT_LEN and pkt[:4] == protocol.HEADER
        self._ioctl(self._fd, HIDIOCSFEATURE, pkt)

    def write_dpi_table(self, profile: "settings.DpiProfile") -> bytes:
        """Send the verified `01 05` DPI table. Returns the packet that was sent."""
        return self._write_settings(lambda seq: settings.build_packet(profile, seq))

    def write_polling_rate(self, hz: int) -> bytes:
        """Send the verified `01 07` polling-rate command. Returns the packet that was sent."""
        return self._write_settings(lambda seq: settings.build_polling_packet(hz, seq))

    def write_power_time(self, minutes: int) -> bytes:
        """`01 0B` power-down time (UNVERIFIED on hardware, see docs/protocol.md 4.1)."""
        return self._write_settings(lambda seq: settings.build_power_packet(minutes, seq))

    def write_motion_wake(self, enabled: bool) -> bytes:
        """`01 0C` motion wake-up (UNVERIFIED on hardware)."""
        return self._write_settings(lambda seq: settings.build_wake_packet(enabled, seq))

    def _write_settings(self, make_packet) -> bytes:
        """The only settings write path: builds one packet, checks the whitelist, sends it."""
        try:
            self._fd = self._open(self.path, os.O_RDWR | os.O_NONBLOCK)
        except OSError as e:
            raise DeviceError(f"open {self.path}: {e}") from e
        try:
            pkt = make_packet(self._next_seq())
            if not settings.is_allowed_packet(pkt):
                raise DeviceError("packet is not on the settings whitelist")
            self._ioctl(self._fd, HIDIOCSFEATURE, pkt)
            return pkt
        except OSError as e:
            raise DeviceError(f"I/O error: {e}") from e
        finally:
            self._close(self._fd)
            self._fd = None

    def _get_report(self) -> bytes:
        buf = bytearray(REPORT_LEN)
        buf[0] = REPORT_ID
        self._ioctl(self._fd, HIDIOCGFEATURE, buf, True)
        return bytes(buf)

    def read_battery(self, attempts: int = 10, delay: float = 0.1, resends: int = 1) -> Reading:
        """SET the status query, then GET until a valid reply. Like the vendor application, if no
        valid reply arrives the query is sent AGAIN with a new seq (`resends` extra times)."""
        try:
            self._fd = self._open(self.path, os.O_RDWR | os.O_NONBLOCK)
        except OSError as e:
            raise DeviceError(f"open {self.path}: {e}") from e
        try:
            last = None
            per = max(1, attempts // (resends + 1))
            for _ in range(resends + 1):
                seq = self._next_seq()
                self._send_query(seq)
                for _ in range(per):
                    self._sleep(delay)
                    try:
                        return protocol.parse_response(self._get_report(), seq)
                    except ProtocolError as e:
                        last = e
            raise NoReplyError(f"no valid reply: {last}")
        except OSError as e:
            raise DeviceError(f"I/O error: {e}") from e
        finally:
            self._close(self._fd)
            self._fd = None
