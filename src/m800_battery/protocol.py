"""Pure protocol functions, no I/O.

VERIFIED on hardware (one sample, mouse at 100%):
  query   : feature report 0x0C, 33 bytes = 0C 01 20 00 <seq> + zeros
  response: same report; byte 4 echoes seq, byte 18 = battery percent.
Byte 19: 0 unplugged, 1 plugged (verified with the cable); 2 = full per the vendor
application (not yet seen).  Byte 15 = sensor id, byte 21 = online flag (vendor application).
"""
from dataclasses import dataclass

REPORT_ID = 0x0C
REPORT_LEN = 33
HEADER = bytes([REPORT_ID, 0x01, 0x20, 0x00])
SEQ_OFFSET = 4
PERCENT_OFFSET = 18
CHARGING_OFFSET = 19
SENSOR_OFFSET = 15
ONLINE_OFFSET = 21
# Sensor ids as the vendor application maps them (byte value -> PixArt model); ours is 0x95.
SENSORS = {0x25: "PAW3325", 0x27: "PAW3327", 0x35: "PAW3335", 0x60: "PAW3360",
           0x70: "PAW3370", 0x89: "PAW3389", 0x95: "PAW3395"}


class ProtocolError(Exception):
    pass


@dataclass(frozen=True)
class Reading:
    percent: int
    charging_raw: int   # 0 unplugged, 1 plugged/charging (verified), 2 full (vendor app, not seen)
    raw: bytes

    @property
    def sensor(self):
        """Sensor model from byte 15 (vendor application's mapping; 0x95 -> PAW3395)."""
        return SENSORS.get(self.raw[SENSOR_OFFSET]) if len(self.raw) > SENSOR_OFFSET else None

    @property
    def online(self):
        """Byte 21: 1 while the mouse is awake, 0 when it has gone to sleep (verified by timing
        against the power-down time); None if the buffer is too short."""
        return self.raw[ONLINE_OFFSET] != 0 if len(self.raw) > ONLINE_OFFSET else None


def build_query(seq: int) -> bytes:
    """The only packet this program is allowed to send."""
    if not 0 <= seq <= 255:
        raise ValueError("seq out of range")
    return HEADER + bytes([seq]) + bytes(REPORT_LEN - len(HEADER) - 1)


def parse_response(buf: bytes, seq: int) -> Reading:
    buf = bytes(buf)
    if len(buf) != REPORT_LEN:
        raise ProtocolError(f"short reply: {len(buf)} bytes")
    if buf[:4] != HEADER:
        raise ProtocolError("unexpected header")
    if buf[SEQ_OFFSET] != seq:
        raise ProtocolError("stale reply (seq mismatch)")
    if not any(buf[SEQ_OFFSET + 1:]):
        # Header+seq echoed but empty payload: mouse asleep/off or stale buffer.
        # Must never be shown as 0%.
        raise ProtocolError("empty payload (mouse asleep/off or stale)")
    pct = buf[PERCENT_OFFSET]
    if pct > 100:
        raise ProtocolError(f"percent out of range: {pct}")
    if buf[CHARGING_OFFSET] == 2:       # vendor application: cable flag 2 = full, shows 100%
        pct = 100
    return Reading(percent=pct, charging_raw=buf[CHARGING_OFFSET], raw=buf)
