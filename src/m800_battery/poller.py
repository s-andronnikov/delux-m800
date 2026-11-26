"""Background polling thread. Posts a State snapshot to a callback."""
import errno
import threading
import time

from . import state as S
from .device import Device, DeviceError, NoReplyError
from .discovery import find_hidraw

INTERVAL = 20
BACKOFF = (2, 5, 15, 60)


class Poller:
    def __init__(self, on_update, interval=INTERVAL, clock=time.time,
                 finder=find_hidraw, device_factory=Device):
        self.state = S.State()
        self._cb, self._interval, self._clock = on_update, interval, clock
        self._finder, self._factory = finder, device_factory
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._fails = 0
        self._thread = threading.Thread(target=self._run, daemon=True)

    def set_interval(self, seconds: float):
        """Change the poll period; takes effect at once (the loop is woken for a poll)."""
        self._interval = seconds
        self._wake.set()

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._wake.set()

    def refresh(self):
        self._wake.set()

    def poll_once(self) -> S.State:
        st = self.state
        st.polling = True
        self._cb(st)
        now = self._clock()
        path = self._finder()
        if path is None:
            st.status, st.error = S.Status.NO_DEVICE, ""
        else:
            try:
                r = self._factory(path).read_battery()
                st.status, st.percent, st.charging_raw = S.Status.OK, r.percent, r.charging_raw
                st.online = r.online
                st.last_ok_ts, st.error = now, ""
                st.raw_history = (st.raw_history + [(now, r.raw.hex(" "))])[-5:]
            except NoReplyError as e:
                st.status, st.error = S.Status.UNKNOWN, str(e)
            except DeviceError as e:
                perm = isinstance(e.__cause__, PermissionError) or \
                    getattr(e.__cause__, "errno", None) in (errno.EACCES, errno.EPERM)
                st.status = S.Status.NO_PERMISSION if perm else S.Status.ERROR
                st.error = str(e)
        st.last_poll_ts = self._clock()
        st.polling = False
        self._fails = 0 if st.status is S.Status.OK else self._fails + 1
        self._cb(st)
        return st

    def _run(self):
        while not self._stop.is_set():
            st = self.poll_once()
            if st.status is S.Status.OK or st.status is S.Status.UNKNOWN:
                wait = self._interval
            else:
                wait = BACKOFF[min(self._fails - 1, len(BACKOFF) - 1)]
            self._wake.wait(wait)
            self._wake.clear()
