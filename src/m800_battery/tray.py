"""GTK3 + AyatanaAppIndicator3 front end. All logic lives in state.py / poller.py."""
import logging
import os
import signal
import threading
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
from .notifier import Notifier
from . import settings as T
from .device import Device, DeviceError
from .discovery import find_hidraw
from .dpi import DpiReader
from .poller import Poller

log = logging.getLogger("m800")
APP = "Delux M800 Pro"


class Tray:
    def __init__(self, dpi_in_panel: bool = False):
        Notify.init(APP)
        self.ind = AppIndicator.Indicator.new(
            "m800-battery", "input-mouse-symbolic",
            AppIndicator.IndicatorCategory.HARDWARE)
        self.ind.set_status(AppIndicator.IndicatorStatus.ACTIVE)
        self.notifier = Notifier()
        self._build_menu()
        self.dpi_in_panel = dpi_in_panel
        self.session_start = time.time()
        self.dpi = DpiReader(lambda ev: GLib.idle_add(self._on_dpi_event, ev),
                             state_file=os.path.join(os.path.expanduser('~'), '.local', 'state',
                                                     'm800-battery', 'dpi.json'))
        self.poller = Poller(lambda st: GLib.idle_add(self._on_update))
        self.poller.start()
        self.dpi.start()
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
        self.row_dpi = self._item("DPI: …")
        self.menu.append(Gtk.SeparatorMenuItem())
        self.row_refresh = self._item("Refresh now", True, lambda *_: self.poller.refresh())
        self._item("DPI settings…", True, lambda *_: self._open_dpi_dialog())
        self._build_polling_menu()
        self._build_power_menu()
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

    # -- polling rate submenu (verified `01 07`) ------------------------------
    def _build_polling_menu(self):
        top = Gtk.MenuItem(label="Polling rate")
        sub = Gtk.Menu()
        top.set_submenu(sub)
        self.menu.append(top)
        self.poll_items = {}
        stored = T.load_polling()
        for hz in sorted(T.POLLING_INTERVAL_MS):
            it = Gtk.CheckMenuItem(label=f"{hz} Hz")
            it.set_draw_as_radio(True)
            it.set_active(hz == stored)
            it.connect("toggled", self._on_polling_toggled, hz)
            sub.append(it)
            self.poll_items[hz] = it
        hint = Gtk.MenuItem(label="(updated from the mouse on each DPI-button press)")
        hint.set_sensitive(False)
        sub.append(hint)

    # -- power-down time submenu (verified `01 0B`: minutes) ---------------------
    POWER_CHOICES = (1, 2, 3, 5, 10)

    def _build_power_menu(self):
        top = Gtk.MenuItem(label="Power-down time")
        sub = Gtk.Menu()
        top.set_submenu(sub)
        self.menu.append(top)
        self.power_items = {}
        stored = T.load_power_minutes()
        for m in self.POWER_CHOICES:
            it = Gtk.CheckMenuItem(label=f"{m} minute" + ("s" if m > 1 else ""))
            it.set_draw_as_radio(True)
            it.set_active(m == stored)
            it.connect("toggled", self._on_power_toggled, m)
            sub.append(it)
            self.power_items[m] = it
        hint = Gtk.MenuItem(label="(the mouse cannot report it; shows what was applied last)")
        hint.set_sensitive(False)
        sub.append(hint)

    def _on_power_toggled(self, item, minutes):
        if getattr(self, "_power_busy", False) or not item.get_active():
            return
        path = find_hidraw()
        if path is None:
            self._notify("Receiver not found.")
            item.set_active(False)
            return
        self._power_busy = True
        threading.Thread(target=self._write_power, args=(path, minutes), daemon=True).start()

    def _write_power(self, path, minutes):
        try:
            pkt = Device(path).write_power_time(minutes)
            T.save_power_minutes(minutes)
            with open(os.path.join(os.path.expanduser("~"), ".local", "state", "m800-battery",
                                   "writes.log"), "a") as f:
                f.write(f"{time.strftime('%F %T')} 01 0B {pkt.hex(' ')}\n")
            msg, ok = f"Power-down time set to {minutes} min.", True
        except (DeviceError, OSError) as e:
            msg, ok = f"Could not set power-down time: {e}", False

        def done():
            stored = T.load_power_minutes()
            for m, it in self.power_items.items():
                it.set_active(m == (minutes if ok else stored))
            self._power_busy = False
            self._notify(msg)
            return False
        GLib.idle_add(done)

    def _sync_polling_radio(self, hz):
        self._polling_busy = True               # do not treat this as a user click
        try:
            for h, it in self.poll_items.items():
                it.set_active(h == hz)
        finally:
            self._polling_busy = False

    def _on_dpi_event(self, ev):
        """A DPI-button report also carries the mouse's current polling rate (byte 3)."""
        hz = ev.polling_hz
        if hz is not None:
            try:
                T.save_polling(hz)
            except (OSError, T.SettingsError):
                pass
            self._sync_polling_radio(hz)
        self._render()
        return False

    def _on_polling_toggled(self, item, hz):
        if getattr(self, "_polling_busy", False) or not item.get_active():
            return
        path = find_hidraw()
        if path is None:
            self._notify("Receiver not found.")
            item.set_active(False)
            return
        self._polling_busy = True
        threading.Thread(target=self._write_polling, args=(path, hz), daemon=True).start()

    def _notify(self, msg):
        n = Notify.Notification.new(APP, msg, "input-mouse-symbolic")
        try:
            n.show()
        except GLib.Error:
            pass

    def _write_polling(self, path, hz):
        try:
            pkt = Device(path).write_polling_rate(hz)
            T.save_polling(hz)
            with open(os.path.join(os.path.expanduser("~"), ".local", "state", "m800-battery",
                                   "writes.log"), "a") as f:
                f.write(f"{time.strftime('%F %T')} 01 07 {pkt.hex(' ')}\n")
            msg, ok = f"Polling rate set to {hz} Hz.", True
        except (DeviceError, OSError) as e:
            msg, ok = f"Could not set polling rate: {e}", False

        def done():
            self._polling_busy = True              # block re-entry while radio state is synced
            for h, it in self.poll_items.items():
                it.set_active(ok and h == hz or (not ok and h == T.load_polling()))
            self._polling_busy = False
            self._notify(msg)
            return False
        GLib.idle_add(done)

    # -- DPI settings dialog (writes the verified 01 05 table) ---------------
    def _open_dpi_dialog(self):
        if getattr(self, "_dpi_dialog", None):
            self._dpi_dialog.present()
            return
        prof = T.load()
        dlg = Gtk.Dialog(title="DPI settings — Delux M800 Pro")
        self._dpi_dialog = dlg
        dlg.set_resizable(False)
        dlg.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dlg.add_button("Apply", Gtk.ResponseType.OK)
        box = dlg.get_content_area()
        box.set_spacing(8)
        box.set_border_width(12)
        note = Gtk.Label(label="The mouse cannot report its settings. The values below are what this "
                               "app applied last (defaults on first run).\nFirst time: make them match "
                               "your mouse, then Apply.")
        note.set_line_wrap(True)
        note.set_xalign(0)
        box.pack_start(note, False, False, 0)
        grid = Gtk.Grid(column_spacing=12, row_spacing=6)
        checks, spins = [], []
        for i, colour in enumerate(T.LED_COLOURS):
            chk = Gtk.CheckButton(label=f"Level {i + 1} · {colour}")
            chk.set_active(bool(prof.mask >> i & 1))
            spin = Gtk.SpinButton.new_with_range(T.MIN_DPI, T.MAX_DPI, T.STEP)
            spin.set_value(prof.dpis[i])
            grid.attach(chk, 0, i, 1, 1)
            grid.attach(spin, 1, i, 1, 1)
            grid.attach(Gtk.Label(label="DPI"), 2, i, 1, 1)
            checks.append(chk)
            spins.append(spin)
        box.pack_start(grid, False, False, 0)
        err = Gtk.Label(label="")
        err.set_xalign(0)
        box.pack_start(err, False, False, 0)
        box.show_all()

        def on_response(d, resp):
            if resp != Gtk.ResponseType.OK:
                self._dpi_dialog = None
                d.destroy()
                return
            try:
                new = T.apply_edit(prof, [c.get_active() for c in checks],
                                   [int(sp.get_value()) for sp in spins],
                                   self.dpi.last.slot if self.dpi.last else None)
            except T.SettingsError as e:
                err.set_text(str(e))
                return
            path = find_hidraw()
            if path is None:
                err.set_text("Receiver not found.")
                return
            d.set_sensitive(False)
            threading.Thread(target=self._write_dpi, args=(path, new, d), daemon=True).start()

        dlg.connect("response", on_response)
        dlg.connect("destroy", lambda *_: setattr(self, "_dpi_dialog", None))
        dlg.show()

    def _write_dpi(self, path, new, dlg):
        try:
            pkt = Device(path).write_dpi_table(new)
            T.save(new)
            with open(os.path.join(os.path.expanduser("~"), ".local", "state", "m800-battery",
                                   "writes.log"), "a") as f:
                f.write(f"{time.strftime('%F %T')} 01 05 {pkt.hex(' ')}\n")
            msg = "DPI settings applied."
        except (DeviceError, OSError) as e:
            msg = f"Could not apply: {e}"

        def done():
            n = Notify.Notification.new(APP, msg, "input-mouse-symbolic")
            try:
                n.show()
            except GLib.Error:
                pass
            if self._dpi_dialog is not None:
                self._dpi_dialog.destroy()
            return False
        GLib.idle_add(done)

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
        if self.dpi_in_panel and label and self.dpi.last is not None:
            label = f"{label} · {self.dpi.last.dpi}"
        self.ind.set_label(label, "100% · 26000")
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
        self.row_dpi.set_label(S.fmt_dpi(self.dpi.last, self.dpi.last_ts, now,
                                         self.dpi.available, self.session_start))
        self.row_err.set_label("Last error: " + (st.error or "none"))


def run(dpi_in_panel: bool = False) -> int:
    logging.basicConfig(level=logging.INFO)
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    Tray(dpi_in_panel=dpi_in_panel)
    Gtk.main()
    return 0
