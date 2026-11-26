"""GTK3 + AyatanaAppIndicator3 front end. All logic lives in state.py / poller.py."""
import logging
import signal
import time

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Notify", "0.7")
gi.require_version("AyatanaAppIndicator3", "0.1")
from gi.repository import AyatanaAppIndicator3 as AppIndicator
from gi.repository import Gdk, GLib, Gtk, Notify

from . import state as S
from .bridge import send_percent
from .poller import Poller

log = logging.getLogger("m800")
APP = "Delux M800 Pro"


class Notifier:
    """Low-battery notices: once per discharge cycle per threshold, with hysteresis."""
    def __init__(self):
        self.armed = {20: True, 10: True}
        self.prev = None
        self.fails = 0
        self.disc_sent = False
        self.had_ok = False

    def feed(self, st: S.State):
        events = []
        if st.status is S.Status.OK and st.percent is not None:
            p = st.percent
            if self.prev is not None:          # never on first reading
                if p <= 10 and self.armed[10]:
                    events.append(("Mouse battery critically low", f"{p}% remaining. Charge soon.", True))
                    self.armed[10] = self.armed[20] = False
                elif p <= 20 and self.armed[20]:
                    events.append(("Mouse battery low", f"{p}% remaining.", False))
                    self.armed[20] = False
            if p > 30:
                self.armed = {20: True, 10: True}
            self.prev, self.fails, self.disc_sent, self.had_ok = p, 0, False, True
        elif not st.polling and st.status is not S.Status.OK:
            self.fails += 1
            if self.had_ok and self.fails >= 3 and not self.disc_sent:
                self.disc_sent = True
                events.append(("Mouse disconnected", "The receiver can't reach the mouse.", False))
        return events


class Tray:
    def __init__(self, path):
        Notify.init(APP)
        self.ind = AppIndicator.Indicator.new(
            "m800-battery", "input-mouse-symbolic",
            AppIndicator.IndicatorCategory.HARDWARE)
        self.ind.set_status(AppIndicator.IndicatorStatus.ACTIVE)
        self.notifier = Notifier()
        self._build_menu()
        self.poller = Poller(lambda st: GLib.idle_add(self._on_update))
        self.poller.start()
        GLib.timeout_add_seconds(1, self._tick)
        self._render()

    def _item(self, text, sensitive=False, cb=None):
        it = Gtk.MenuItem(label=text)
        it.set_sensitive(sensitive)
        if cb:
            it.connect("activate", cb)
        self.menu.append(it)
        return it

    def _build_menu(self):
        self.menu = Gtk.Menu()
        self._item(APP)
        self.row_batt = self._item("Battery  Unknown")
        self.row_age = self._item("Not updated yet")
        self.row_known = self._item("")
        self.menu.append(Gtk.SeparatorMenuItem())
        self._item("DPI: not available yet")
        self.menu.append(Gtk.SeparatorMenuItem())
        self.row_refresh = self._item("Refresh now", True, lambda *_: self.poller.refresh())
        diag = Gtk.MenuItem(label="Diagnostics")
        sub = Gtk.Menu()
        diag.set_submenu(sub)
        self.menu.append(diag)
        self.row_recv = Gtk.MenuItem(label="Receiver: …"); self.row_recv.set_sensitive(False)
        self.row_raw = Gtk.MenuItem(label="Raw response: No response yet"); self.row_raw.set_sensitive(False)
        self.row_err = Gtk.MenuItem(label="Last error: none"); self.row_err.set_sensitive(False)
        copy = Gtk.MenuItem(label="Copy diagnostics")
        copy.connect("activate", self._copy_diag)
        for w in (self.row_recv, self.row_raw, self.row_err, copy):
            sub.append(w)
        self.menu.append(Gtk.SeparatorMenuItem())
        self._item("Quit", True, lambda *_: Gtk.main_quit())
        self.menu.show_all()
        self.row_known.hide()
        self.ind.set_menu(self.menu)

    def _diag_text(self):
        st = self.poller.state
        lines = [f"status={st.status.value} error={st.error or '-'}"]
        lines += [f"{time.strftime('%H:%M:%S', time.localtime(ts))}  {raw}" for ts, raw in st.raw_history]
        return "\n".join(lines)

    def _copy_diag(self, *_):
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(self._diag_text(), -1)

    def _on_update(self):
        st0 = self.poller.state
        if st0.status is S.Status.OK and not st0.polling and st0.percent is not None:
            send_percent(st0.percent, S.is_charging(st0))      # feeds m800-batteryd if installed
        for title, body, urgent in self.notifier.feed(self.poller.state):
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

    def _render(self):
        st, now = self.poller.state, time.time()
        icon, label, line = S.describe(st, now)
        self.ind.set_icon_full(icon, line)
        self.ind.set_label(label, "100%?")
        self.row_batt.set_label(line if S.trusted_percent(st, now) is None else
                                f"Battery  {label}")
        known = S.last_known_line(st, now)
        self.row_known.set_label(known or "")
        self.row_known.set_visible(bool(known))
        self.row_age.set_label("Not updated yet" if st.last_poll_ts is None
                               else f"Last updated {S.fmt_age(now - st.last_poll_ts)}")
        self.row_refresh.set_sensitive(not st.polling)
        self.row_refresh.set_label("Refreshing…" if st.polling else "Refresh now")
        self.row_recv.set_label("Receiver: " + ("not found" if st.status is S.Status.NO_DEVICE
                                                else "found") +
                                f" · Last poll: {st.status.value}")
        self.row_raw.set_label("Raw response: " + (st.raw_history[-1][1] if st.raw_history
                                                    else "No response yet"))
        self.row_err.set_label("Last error: " + (st.error or "none"))


def run(path) -> int:
    logging.basicConfig(level=logging.INFO)
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    Tray(path)
    Gtk.main()
    return 0
