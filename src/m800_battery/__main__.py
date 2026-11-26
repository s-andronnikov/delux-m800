import argparse
import json
import os
import sys

from .device import Device, DeviceError
from .discovery import find_hidraw


def run_headless() -> int:
    import signal
    import threading
    from . import state as S
    from .bridge import send_percent
    from .poller import Poller

    def cb(st):
        if st.status is S.Status.OK and not st.polling and st.percent is not None:
            send_percent(st.percent, S.is_charging(st))

    p = Poller(cb)
    done = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: done.set())
    p.start()
    done.wait()
    p.stop()
    return 0


def power_command(args) -> int:
    import time
    from . import settings as T
    try:
        if args.set_power_time is not None:
            kind, value = "01 0B", args.set_power_time
            pkt = T.build_power_packet(value, 0)
        else:
            kind, value = "01 0C", args.motion_wake == "on"
            pkt = T.build_wake_packet(value, 0)
    except T.SettingsError as e:
        print(json.dumps({"status": "INVALID", "error": str(e)}))
        return 3
    if not args.apply:
        print(json.dumps({"command": kind, "value": value, "dry_run_packet": pkt.hex(" "),
                          "status": "DRY_RUN (add --apply to write)"}))
        return 0
    path = find_hidraw()
    if path is None:
        print(json.dumps({"status": "NO_DEVICE"}))
        return 2
    try:
        dev = Device(path)
        pkt = dev.write_power_time(value) if kind == "01 0B" else dev.write_motion_wake(value)
    except DeviceError as e:
        print(json.dumps({"status": "ERROR", "error": str(e)}))
        return 1
    (T.save_power_minutes if kind == "01 0B" else T.save_motion_wake)(value)
    log = os.path.join(os.path.expanduser("~"), ".local", "state", "m800-battery", "writes.log")
    os.makedirs(os.path.dirname(log), exist_ok=True)
    with open(log, "a") as f:
        f.write(f"{time.strftime('%F %T')} {kind} {pkt.hex(' ')}\n")
    print(json.dumps({"command": kind, "value": value, "status": "APPLIED", "packet": pkt.hex(" ")}))
    return 0


def polling_command(args) -> int:
    import time
    from . import settings as T
    try:
        pkt = T.build_polling_packet(args.set_polling, 0)
    except T.SettingsError as e:
        print(json.dumps({"status": "INVALID", "error": str(e)}))
        return 3
    if not args.apply:
        print(json.dumps({"polling_hz": args.set_polling, "dry_run_packet": pkt.hex(" "),
                          "status": "DRY_RUN (add --apply to write)"}))
        return 0
    path = find_hidraw()
    if path is None:
        print(json.dumps({"status": "NO_DEVICE"}))
        return 2
    try:
        pkt = Device(path).write_polling_rate(args.set_polling)
    except DeviceError as e:
        print(json.dumps({"status": "ERROR", "error": str(e)}))
        return 1
    T.save_polling(args.set_polling)
    log = os.path.join(os.path.expanduser("~"), ".local", "state", "m800-battery", "writes.log")
    os.makedirs(os.path.dirname(log), exist_ok=True)
    with open(log, "a") as f:
        f.write(f"{time.strftime('%F %T')} 01 07 {pkt.hex(' ')}\n")
    print(json.dumps({"polling_hz": args.set_polling, "status": "APPLIED", "packet": pkt.hex(" ")}))
    return 0


def dpi_command(args) -> int:
    import dataclasses
    import time
    from . import settings as T
    prof = T.load()
    try:
        if args.set_dpi:
            prof = dataclasses.replace(prof, dpis=tuple(int(x) for x in args.set_dpi.split(",")))
        if args.enable:
            mask = 0
            for x in args.enable.split(","):
                lv = int(x)
                if not 0 <= lv < T.LEVELS:
                    raise T.SettingsError(f"level must be 0..{T.LEVELS - 1}: {lv}")
                mask |= 1 << lv
            prof = dataclasses.replace(prof, mask=mask)
            if not mask >> prof.current & 1:
                prof = prof.with_current(min(prof.enabled_levels()))
        if args.current is not None:
            prof = prof.with_current(args.current)
        prof.validate()
    except (ValueError, T.SettingsError) as e:
        print(json.dumps({"status": "INVALID", "error": str(e)}))
        return 3
    out = {"dpis": list(prof.dpis), "enabled_levels": prof.enabled_levels(), "current": prof.current}
    if args.show_profile and not (args.set_dpi or args.enable or args.current is not None):
        print(json.dumps(out))
        return 0
    if not args.apply:
        out["dry_run_packet"] = T.build_packet(prof, 0).hex(" ")
        out["status"] = "DRY_RUN (add --apply to write)"
        print(json.dumps(out))
        return 0
    path = find_hidraw()
    if path is None:
        print(json.dumps({"status": "NO_DEVICE"}))
        return 2
    try:
        pkt = Device(path).write_dpi_table(prof)
    except DeviceError as e:
        print(json.dumps({"status": "ERROR", "error": str(e)}))
        return 1
    T.save(prof)
    log = os.path.join(os.path.expanduser("~"), ".local", "state", "m800-battery", "writes.log")
    os.makedirs(os.path.dirname(log), exist_ok=True)
    with open(log, "a") as f:
        f.write(f"{time.strftime('%F %T')} 01 05 {pkt.hex(' ')}\n")
    out.update(status="APPLIED", packet=pkt.hex(" "))
    print(json.dumps(out))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="m800-battery")
    ap.add_argument("--once", action="store_true", help="read once, print JSON, exit")
    ap.add_argument("--dpi-in-panel", action="store_true",
                    help="show the DPI next to the percentage in the top bar")
    ap.add_argument("--show-profile", action="store_true",
                    help="print the stored DPI profile (what this app last applied)")
    ap.add_argument("--set-dpi", metavar="D0,D1,D2,D3,D4",
                    help="DPI of the 5 levels (red,green,blue,pink,yellow), multiples of 50")
    ap.add_argument("--enable", metavar="L,L", help="enabled levels, e.g. 2,3")
    ap.add_argument("--current", type=int, metavar="L", help="active level 0..4")
    ap.add_argument("--set-polling", type=int, metavar="HZ",
                    help="polling rate: 125, 250, 500 or 1000 (dry run unless --apply)")
    ap.add_argument("--set-power-time", type=int, metavar="MIN",
                    help="power-down time in minutes (1..10; only 1 was tested on hardware)")
    ap.add_argument("--motion-wake", choices=("on", "off"),
                    help="wake the mouse on motion (dry run unless --apply)")
    ap.add_argument("--apply", action="store_true",
                    help="really write the DPI table to the mouse (default: dry run)")
    ap.add_argument("--headless", action="store_true",
                    help="no tray: poll the mouse and feed the m800-batteryd service")
    args = ap.parse_args(argv)
    if args.set_power_time is not None or args.motion_wake:
        return power_command(args)
    if args.set_polling is not None:
        return polling_command(args)
    if args.show_profile or args.set_dpi or args.enable or args.current is not None:
        return dpi_command(args)
    path = find_hidraw()
    if path is None:
        print(json.dumps({"status": "NO_DEVICE"}))
        return 2
    if args.once:
        try:
            r = Device(path).read_battery()
        except DeviceError as e:
            print(json.dumps({"status": "ERROR", "error": str(e)}))
            return 1
        print(json.dumps({"status": "OK", "path": path, "percent": r.percent,
                          "charging_raw": r.charging_raw, "raw": r.raw.hex(" ")}))
        return 0
    if args.headless:
        return run_headless()
    from .tray import run  # needs AppIndicator typelib
    return run(dpi_in_panel=args.dpi_in_panel)


if __name__ == "__main__":
    sys.exit(main())
