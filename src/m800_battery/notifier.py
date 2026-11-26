"""Low-battery / disconnect notification logic (pure, no GUI imports)."""
from . import state as S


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
