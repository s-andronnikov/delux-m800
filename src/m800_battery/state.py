"""Single source of truth + pure presentation logic (no GTK imports)."""
from dataclasses import dataclass, field
from enum import Enum

STALE_AFTER = 10 * 60       # show "85%?" after this
DROP_AFTER = 30 * 60        # forget last good value after this


class Status(Enum):
    OK = "ok"
    UNKNOWN = "unknown"        # receiver found, mouse gave no valid data
    NO_DEVICE = "no_device"
    NO_PERMISSION = "no_permission"
    ERROR = "error"


@dataclass
class State:
    status: Status = Status.UNKNOWN
    percent: int | None = None
    charging_raw: int | None = None
    online: bool | None = None          # status byte 21: False = the mouse is asleep
    last_ok_ts: float | None = None
    last_poll_ts: float | None = None
    polling: bool = False
    error: str = ""
    raw_history: list = field(default_factory=list)   # (ts, hex) newest last, max 5


def fmt_age(seconds: float) -> str:
    s = int(seconds)
    if s < 5:
        return "just now"
    if s < 60:
        return f"{s} s ago"
    if s < 3600:
        return f"{s // 60} min ago"
    return "over 1 h ago"


def trusted_percent(st: State, now: float):
    """A number only when status is OK and the value is fresh. Never otherwise."""
    if st.status is Status.OK and st.percent is not None and st.last_ok_ts is not None \
            and 0 <= st.percent <= 100 and now - st.last_ok_ts <= DROP_AFTER:
        return st.percent
    return None


def is_charging(st: State) -> bool:
    """Reply byte 19: 1 was seen exactly when the USB-C cable was plugged in (verified both
    directions); 2 means "full" in the vendor application's code (never observed here).
    Both mean "cable connected"."""
    return st.charging_raw in (1, 2)


ICON_MOUSE = "input-mouse-symbolic"
ICON_MOON = "weather-clear-night-symbolic"          # asleep
ICON_CRITICAL = "battery-caution-symbolic"           # <= 10 %
ICON_LOW = "battery-level-20-symbolic"               # <= 20 %
ICON_CHARGED = "object-select-symbolic"             # plugged in and full: a check mark


def describe(st: State, now: float):
    """-> (icon, panel_label, status_line) using stock Adwaita symbolic icons.
    The label is the number whenever a trusted reading exists (also while asleep), "—" when the mouse
    does not answer, empty for the receiver/permission/error states.
    Priority: cable (charging/charged) > critical > low > asleep > normal."""
    pct = trusted_percent(st, now)
    if pct is not None:
        stale = now - st.last_ok_ts > STALE_AFTER
        label = f"{pct}%" + ("?" if stale else "")
        if is_charging(st) and not stale:
            if pct >= 100:
                return ICON_CHARGED, label, "Fully charged"
            return (f"battery-level-{10 * (pct // 10)}-charging-symbolic", label,
                    f"Charging: {pct}%")
        asleep = st.online is False and not stale
        note = " (stale)" if stale else (" · mouse asleep" if asleep else "")
        if pct <= 10:
            return ICON_CRITICAL, label, f"Battery critically low: {pct}%" + note
        if pct <= 20:
            return ICON_LOW, label, f"Battery low: {pct}%" + note
        if asleep:
            return ICON_MOON, label, f"Battery {pct}% · mouse asleep"
        return ICON_MOUSE, label, f"Battery {pct}%" + note
    if st.status is Status.NO_DEVICE:
        return "battery-missing-symbolic", "", "Receiver not found. Plug in the USB receiver."
    if st.status is Status.NO_PERMISSION:
        return "dialog-warning-symbolic", "", "No permission to access the device."
    if st.status is Status.ERROR:
        return "dialog-error-symbolic", "", f"Can't read the mouse. {st.error}".strip()
    return ICON_MOUSE, "—", "Battery unknown. The mouse is not answering."


def last_known_line(st: State, now: float):
    if st.percent is not None and st.last_ok_ts is not None and trusted_percent(st, now) is None:
        return f"Last known: {st.percent}% ({fmt_age(now - st.last_ok_ts)})"
    return None


def settings_lines(dpi_event, polling_hz, power_minutes, motion_wake):
    """Short state of the mouse settings for the menu. Values are what the mouse reported
    (DPI, polling rate on each DPI-button press) or what this app applied last; "—" = unknown."""
    dash = "—"
    dpi = f"DPI: {dpi_event.dpi}" if dpi_event is not None else f"DPI: {dash}"
    poll = f"Polling rate: {polling_hz} Hz" if polling_hz else f"Polling rate: {dash}"
    power = f"Power-down: {power_minutes} min" if power_minutes else f"Power-down: {dash}"
    wake = "Motion wake up: " + dash if motion_wake is None else \
        "Motion wake up: " + ("on" if motion_wake else "off")
    return [dpi, poll, power, wake]


def menu_block(battery_line, last_known, dpi_event, polling_hz, power_minutes, motion_wake):
    """All lines of the single informational menu item: battery (+ last known value when the
    reading is not trusted), then the settings."""
    lines = [battery_line]
    if last_known:
        lines.append(last_known)
    return lines + settings_lines(dpi_event, polling_hz, power_minutes, motion_wake)
