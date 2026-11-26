"""Mouse settings model + the `01 05` DPI-table packet (verified on hardware, see
docs/protocol.md section 4.2). Pure logic: no I/O except load/save of the JSON profile.

The mouse cannot report its settings, so this profile is only "what this app last applied".
"""
import json
import os
from dataclasses import dataclass, field, replace

LEVELS = 5
LED_COLOURS = ("red", "green", "blue", "pink", "yellow")      # fixed in hardware
DEFAULT_DPI = (400, 800, 1600, 3200, 5000)                    # vendor defaults
MIN_DPI, MAX_DPI, STEP = 50, 12800, 50                        # one-byte code range (verified)
HEADER = bytes([0x0C, 0x01, 0x05])
PROFILE_PATH = os.path.join(os.path.expanduser("~"), ".config", "m800-battery", "profile.json")


class SettingsError(ValueError):
    pass


@dataclass(frozen=True)
class DpiProfile:
    dpis: tuple = DEFAULT_DPI
    mask: int = 0x1F                  # bit i = level i enabled
    current: int = 0                  # level i (0-based) that is active

    def validate(self) -> "DpiProfile":
        if len(self.dpis) != LEVELS:
            raise SettingsError(f"need {LEVELS} DPI values")
        for d in self.dpis:
            if not (isinstance(d, int) and MIN_DPI <= d <= MAX_DPI and d % STEP == 0):
                raise SettingsError(f"DPI must be a multiple of {STEP} in {MIN_DPI}..{MAX_DPI}: {d}")
        if not (isinstance(self.mask, int) and 0 < self.mask <= 0x1F):
            raise SettingsError("at least one level must be enabled (mask 1..0x1F)")
        if not (0 <= self.current < LEVELS and self.mask >> self.current & 1):
            raise SettingsError("current level must be an enabled level")
        return self

    def enabled_levels(self):
        return [i for i in range(LEVELS) if self.mask >> i & 1]

    def level_of_slot(self, slot: int):
        """Slot (1-based, among enabled levels) from the DPI input report -> level or None."""
        lv = self.enabled_levels()
        return lv[slot - 1] if 1 <= slot <= len(lv) else None

    def with_current(self, level: int) -> "DpiProfile":
        return replace(self, current=level)


def build_packet(p: DpiProfile, seq: int) -> bytes:
    """The 33-byte `01 05` packet. Layout verified on hardware (docs/protocol.md 4.2)."""
    p.validate()
    if not 0 <= seq <= 255:
        raise SettingsError("seq out of range")
    data = bytes([(len(p.enabled_levels()) & 0x0F) | ((p.current + 1) << 4), p.mask])
    for d in p.dpis:
        data += (d // STEP - 1).to_bytes(2, "little")
    data += bytes(18 - len(data))
    pkt = HEADER + bytes([0x00, seq, 0x01, 0x12]) + data
    return pkt + bytes(33 - len(pkt))


POLLING_HEADER = bytes([0x0C, 0x01, 0x07])
POLLING_INTERVAL_MS = {125: 8, 250: 4, 500: 2, 1000: 1}      # verified: 500 -> 2.00 ms, 250 -> 4.00 ms


def build_polling_packet(hz: int, seq: int) -> bytes:
    """`01 07` polling rate: data = interval in ms. Verified on hardware (500 and 250 Hz)."""
    if hz not in POLLING_INTERVAL_MS:
        raise SettingsError(f"polling rate must be one of {sorted(POLLING_INTERVAL_MS)}")
    if not 0 <= seq <= 255:
        raise SettingsError("seq out of range")
    pkt = POLLING_HEADER + bytes([0x00, seq, 0x01, 0x01, POLLING_INTERVAL_MS[hz]])
    return pkt + bytes(33 - len(pkt))


POWER_HEADER = bytes([0x0C, 0x01, 0x0B])
WAKE_HEADER = bytes([0x0C, 0x01, 0x0C])
MIN_POWER_MINUTES, MAX_POWER_MINUTES = 1, 10     # UI control has 10 positions; range NOT verified


def build_power_packet(minutes: int, seq: int, lighting_off_on_move: int = 0) -> bytes:
    """`01 0B` power manager: buf[7] = power-down time in minutes (the vendor UI shows the stored
    number as "power down time: N minutes"), buf[8] = "lighting off while mouse move" flag
    (this mouse has no lighting, so 0). Decoded from the vendor code; not verified on hardware."""
    if not (isinstance(minutes, int) and MIN_POWER_MINUTES <= minutes <= MAX_POWER_MINUTES):
        raise SettingsError(f"power-down time must be {MIN_POWER_MINUTES}..{MAX_POWER_MINUTES} minutes")
    if lighting_off_on_move not in (0, 1) or not 0 <= seq <= 255:
        raise SettingsError("bad argument")
    pkt = POWER_HEADER + bytes([0x00, seq, 0x01, 0x02, minutes, lighting_off_on_move])
    return pkt + bytes(33 - len(pkt))


def build_wake_packet(enabled: bool, seq: int) -> bytes:
    """`01 0C` motion wake-up flag (vendor UI checkbox "Motion wake up"). Not verified."""
    if not 0 <= seq <= 255:
        raise SettingsError("seq out of range")
    pkt = WAKE_HEADER + bytes([0x00, seq, 0x01, 0x01, 1 if enabled else 0])
    return pkt + bytes(33 - len(pkt))


def is_allowed_packet(pkt: bytes) -> bool:
    """Whitelist of settings packets this program may ever send."""
    if len(pkt) != 33 or pkt[3] != 0:
        return False
    if pkt[:3] == POWER_HEADER:                              # power manager (UNVERIFIED on hardware)
        return (pkt[5:7] == bytes([1, 2]) and MIN_POWER_MINUTES <= pkt[7] <= MAX_POWER_MINUTES
                and pkt[8] in (0, 1) and not any(pkt[9:]))
    if pkt[:3] == WAKE_HEADER:                               # motion wake-up (UNVERIFIED)
        return pkt[5:7] == bytes([1, 1]) and pkt[7] in (0, 1) and not any(pkt[8:])
    if pkt[:3] == HEADER:                                    # DPI table
        return pkt[5:7] == bytes([0x01, 0x12])
    if pkt[:3] == POLLING_HEADER:                            # polling rate
        return pkt[5:8] in (bytes([1, 1, v]) for v in POLLING_INTERVAL_MS.values()) \
            and not any(pkt[8:])
    return False


def load(path: str = PROFILE_PATH) -> DpiProfile:
    try:
        with open(path) as f:
            d = json.load(f)
        return DpiProfile(tuple(d["dpis"]), int(d["mask"]), int(d["current"])).validate()
    except (OSError, ValueError, KeyError, TypeError, SettingsError):
        return DpiProfile()


def save(p: DpiProfile, path: str = PROFILE_PATH) -> None:
    p.validate()
    try:
        with open(path) as f:
            d = json.load(f)
        if not isinstance(d, dict):
            d = {}
    except (OSError, ValueError):
        d = {}
    d.update({"dpis": list(p.dpis), "mask": p.mask, "current": p.current})
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(d, f)


def infer_current(profile: DpiProfile, last_slot):
    """Active level to put into a write: the level of the last DPI-button event (slot among
    the *enabled* levels, so it is interpreted with the mask the mouse has now), else the
    stored one. Never returns a disabled level."""
    lv = profile.level_of_slot(last_slot) if last_slot else None
    return lv if lv is not None else profile.current


def apply_edit(profile: DpiProfile, enabled, dpis, last_slot) -> DpiProfile:
    """New profile from dialog values. `enabled` is a list of 5 bools, `dpis` a list of 5 ints.
    The active level is taken from the mouse's last reported slot (interpreted with the OLD mask);
    if that level is now disabled, the first enabled level becomes active."""
    cur = infer_current(profile, last_slot)
    mask = sum(1 << i for i, e in enumerate(enabled) if e)
    new = DpiProfile(tuple(int(d) for d in dpis), mask, cur)
    if mask and not (mask >> cur & 1):
        new = new.with_current(new.enabled_levels()[0])
    return new.validate()


def load_polling(path: str = PROFILE_PATH):
    """Last applied polling rate (Hz) or None if never applied by this app."""
    try:
        with open(path) as f:
            hz = json.load(f).get("polling_hz")
        return hz if hz in POLLING_INTERVAL_MS else None
    except (OSError, ValueError, AttributeError):
        return None


def save_polling(hz: int, path: str = PROFILE_PATH) -> None:
    if hz not in POLLING_INTERVAL_MS:
        raise SettingsError("bad polling rate")
    try:
        with open(path) as f:
            d = json.load(f)
        if not isinstance(d, dict):
            d = {}
    except (OSError, ValueError):
        d = {}
    d["polling_hz"] = hz
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(d, f)


def _load_key(key: str, path: str):
    try:
        with open(path) as f:
            return json.load(f).get(key)
    except (OSError, ValueError, AttributeError):
        return None


def _save_key(key: str, value, path: str) -> None:
    try:
        with open(path) as f:
            d = json.load(f)
        if not isinstance(d, dict):
            d = {}
    except (OSError, ValueError):
        d = {}
    d[key] = value
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(d, f)


def load_power_minutes(path: str = PROFILE_PATH):
    v = _load_key("power_minutes", path)
    return v if isinstance(v, int) and MIN_POWER_MINUTES <= v <= MAX_POWER_MINUTES else None


def save_power_minutes(m: int, path: str = PROFILE_PATH) -> None:
    if not (isinstance(m, int) and MIN_POWER_MINUTES <= m <= MAX_POWER_MINUTES):
        raise SettingsError("bad power-down time")
    _save_key("power_minutes", m, path)


def load_motion_wake(path: str = PROFILE_PATH):
    v = _load_key("motion_wake", path)
    return v if isinstance(v, bool) else None


def save_motion_wake(on: bool, path: str = PROFILE_PATH) -> None:
    _save_key("motion_wake", bool(on), path)


REFRESH_CHOICES = (5, 10, 20, 60)     # seconds between status polls (local app setting, no mouse write)
DEFAULT_REFRESH = 20


def load_refresh(path: str = PROFILE_PATH) -> int:
    v = _load_key("refresh_seconds", path)
    return v if v in REFRESH_CHOICES else DEFAULT_REFRESH


def save_refresh(seconds: int, path: str = PROFILE_PATH) -> None:
    if seconds not in REFRESH_CHOICES:
        raise SettingsError("bad refresh interval")
    _save_key("refresh_seconds", seconds, path)
