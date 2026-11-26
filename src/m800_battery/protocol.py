"""Pure protocol functions, no I/O.

VERIFIED on hardware (one sample, mouse at 100%):
  query   : feature report 0x0C, 33 bytes = 0C 01 20 00 <seq> + zeros
  response: same report; byte 4 echoes seq, byte 18 = battery percent.
UNVERIFIED (single unconfirmed source): byte 19 = charging state
  0 discharging, 1 charging, 2 full.  Exposed as `charging_raw` only.
"""
from dataclasses import dataclass

REPORT_ID = 0x0C
REPORT_LEN = 33
HEADER = bytes([REPORT_ID, 0x01, 0x20, 0x00])
SEQ_OFFSET = 4
PERCENT_OFFSET = 18
CHARGING_OFFSET = 19


class ProtocolError(Exception):
    pass


@dataclass(frozen=True)
class Reading:
    percent: int
    charging_raw: int  # UNVERIFIED meaning, see module docstring
    raw: bytes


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
    return Reading(percent=pct, charging_raw=buf[CHARGING_OFFSET], raw=buf)
