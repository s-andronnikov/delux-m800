import argparse
import json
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


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="m800-battery")
    ap.add_argument("--once", action="store_true", help="read once, print JSON, exit")
    ap.add_argument("--dpi-in-panel", action="store_true",
                    help="show the DPI next to the percentage in the top bar")
    ap.add_argument("--headless", action="store_true",
                    help="no tray: poll the mouse and feed the m800-batteryd service")
    args = ap.parse_args(argv)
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
