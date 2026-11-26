"""Tray front end on libayatana-appindicator-glib (no GTK). Logic is in state.py,
poller.py and notifier.py; this module only draws."""
import logging
import os
import signal
import time

import gi
gi.require_version("Notify", "0.7")
gi.require_version("AyatanaAppIndicatorGlib", "2.0")
from gi.repository import AyatanaAppIndicatorGlib as AppIndicator
from gi.repository import Gio, GLib, Notify

from . import state as S
from .bridge import send_percent
from .notifier import Notifier
from .poller import Poller

log = logging.getLogger("m800")
APP = "Delux M800 Pro"
DIAG_FILE = os.path.join(os.path.expanduser("~"), ".local", "state", "m800-battery", "diagnostics.txt")


class Tray:
    def __init__(self):
        Notify.init(APP)
        self.ind = AppIndicator.Indicator.new(
            "m800-battery", "input-mouse-symbolic", AppIndicator.IndicatorCategory.HARDWARE)
        self.ind.set_title(APP)
        self.ind.set_status(AppIndicator.IndicatorStatus.ACTIVE)
        self.notifier = Notifier()
        self._lines = None
        self._setup_actions()
        self.menu = Gio.Menu()
        self.ind.set_menu(self.menu)
        self.poller = Poller(lambda st: GLib.idle_add(self._on_update))
        self.poller.start()
        GLib.timeout_add_seconds(1, self._tick)
        self._render()

    # -- actions ------------------------------------------------------------
    def _setup_actions(self):
        self.actions = Gio.SimpleActionGroup()
        for name, cb, enabled in (("refresh", lambda *_: self.poller.refresh(), True),
                                  ("save_diag", self._save_diag, True),
                                  ("quit", lambda *_: self.quit(), True),
                                  ("info", None, False)):      # disabled -> greyed-out rows
            a = Gio.SimpleAction.new(name, None)
            a.set_enabled(enabled)
            if cb:
                a.connect("activate", cb)
            self.actions.add_action(a)
        self.refresh_action = self.actions.lookup_action("refresh")
        self.ind.set_actions(self.actions)

    def quit(self):
        self.poller.stop()
        GLib.MainLoop.quit(self.loop)

    def _diag_text(self):
        st = self.poller.state
        lines = [f"status={st.status.value} error={st.error or '-'}"]
        lines += [f"{time.strftime('%H:%M:%S', time.localtime(ts))}  {raw}"
                  for ts, raw in st.raw_history]
        return "\n".join(lines) + "\n"

    def _save_diag(self, *_):
        os.makedirs(os.path.dirname(DIAG_FILE), exist_ok=True)
        with open(DIAG_FILE, "w") as f:
            f.write(self._diag_text())
        n = Notify.Notification.new(APP, f"Diagnostics saved to {DIAG_FILE}", "input-mouse-symbolic")
        try:
            n.show()
        except GLib.Error as e:
            log.warning("notify failed: %s", e)

    # -- updates ------------------------------------------------------------
    def _on_update(self):
        st = self.poller.state
        if st.status is S.Status.OK and not st.polling and st.percent is not None:
            send_percent(st.percent, S.is_charging(st))     # feeds m800-batteryd if installed
        for title, body, urgent in self.notifier.feed(st):
            n = Notify.Notification.new(title, body, "input-mouse-symbolic")
            if urgent:
                n.set_urgency(Notify.Urgency.CRITICAL)
            try:
                n.show()
            except GLib.Error as e:
                log.warning("notify failed: %s", e)
        self._render()
        return False

    def _tick(self):
        self._render()
        return True

    def _menu_lines(self, st, now):
        _icon, label, line = S.describe(st, now)
        batt = line if S.trusted_percent(st, now) is None else f"Battery  {label}"
        age = "Not updated yet" if st.last_poll_ts is None \
            else f"Last updated {S.fmt_age(now - st.last_poll_ts)}"
        known = S.last_known_line(st, now)
        recv = "Receiver: " + ("not found" if st.status is S.Status.NO_DEVICE else "found") \
            + f" · Last poll: {st.status.value}"
        raw = "Raw response: " + (st.raw_history[-1][1] if st.raw_history else "No response yet")
        err = "Last error: " + (st.error or "none")
        return batt, age, known, recv, raw, err, st.polling

    def _rebuild_menu(self, lines):
        batt, age, known, recv, raw, err, polling = lines
        m = self.menu
        m.remove_all()
        info = lambda t: m.append(t, "indicator.info")
        info(APP)
        info(batt)
        info(age)
        if known:
            info(known)
        m.append_section(None, self._section(lambda s: s.append("DPI: not available yet", "indicator.info")))
        m.append_section(None, self._section(
            lambda s: s.append("Refreshing…" if polling else "Refresh now",
                               "indicator.info" if polling else "indicator.refresh")))
        diag = Gio.Menu()
        for t in (recv, raw, err):
            diag.append(t, "indicator.info")
        diag.append("Save diagnostics to file", "indicator.save_diag")
        m.append_submenu("Diagnostics", diag)
        m.append_section(None, self._section(lambda s: s.append("Quit", "indicator.quit")))

    @staticmethod
    def _section(fill):
        s = Gio.Menu()
        fill(s)
        return s

    def _render(self):
        st, now = self.poller.state, time.time()
        icon, label, line = S.describe(st, now)
        self.ind.set_icon(icon, line)
        self.ind.set_label(label, "100%?")
        self.ind.set_tooltip(icon, APP, line)
        lines = self._menu_lines(st, now)
        if lines != self._lines:               # rebuild only when something changed
            self._lines = lines
            self._rebuild_menu(lines)


def run() -> int:
    logging.basicConfig(level=logging.INFO)
    t = Tray()
    t.loop = GLib.MainLoop()
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, lambda: t.loop.quit() or False)
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, lambda: t.loop.quit() or False)
    t.loop.run()
    t.poller.stop()
    return 0
