import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from m800_battery import protocol, device, discovery
from m800_battery.protocol import ProtocolError

REAL = bytes.fromhex("0c 01 20 00 01 01 10 00 4d 38 30 32 29 01 00 95 02 ff 64 00 ff 01 00 00 37 b0 0f 22 ff f4 6f 2d 39")


class Protocol(unittest.TestCase):
    def test_query_fixed_shape_all_seq(self):
        for s in range(256):
            q = protocol.build_query(s)
            self.assertEqual(len(q), 33)
            self.assertEqual(q[:4], bytes([0x0C, 1, 0x20, 0]))
            self.assertEqual(q[4], s)
            self.assertEqual(q[5:], bytes(28))

    def test_parse_real_sample(self):
        r = protocol.parse_response(REAL, 1)
        self.assertEqual((r.percent, r.charging_raw), (100, 0))

    def test_full_flag_forces_100(self):
        full = REAL[:18] + bytes([73, 2]) + REAL[20:]            # battery 73, cable flag 2
        r = protocol.parse_response(full, 1)
        self.assertEqual((r.percent, r.charging_raw), (100, 2))
        notfull = REAL[:18] + bytes([73, 1]) + REAL[20:]
        self.assertEqual(protocol.parse_response(notfull, 1).percent, 73)

    def test_bad_replies(self):
        cases = [
            (REAL, 2),                                    # stale seq
            (REAL[:30], 1),                               # short
            (bytes(33), 1),                               # all zero
            (REAL[:5] + bytes(28), 1),                    # empty payload -> never 0%
            (REAL[:18] + b"\x65" + REAL[19:], 1),         # percent > 100
        ]
        for buf, seq in cases:
            with self.assertRaises(ProtocolError):
                protocol.parse_response(buf, seq)


class DeviceTest(unittest.TestCase):
    def make(self, replies):
        calls = []
        def ioctl(fd, req, buf, mut=False):
            calls.append((req, bytes(buf)))
            if req == device.HIDIOCGFEATURE:
                buf[:] = replies.pop(0)
            return 33
        d = device.Device("/dev/x", ioctl=ioctl, opener=lambda p, f: 7,
                          closer=lambda fd: None, sleep=lambda s: None)
        d._seq = 0  # next seq == 1, matches REAL
        return d, calls

    def test_only_one_write_and_gets(self):
        d, calls = self.make([bytes(33), REAL])
        r = d.read_battery()
        self.assertEqual(r.percent, 100)
        sets = [c for c in calls if c[0] == device.HIDIOCSFEATURE]
        self.assertEqual(len(sets), 1)
        self.assertEqual(sets[0][1], protocol.build_query(1))

    def test_resend_with_new_seq_when_empty(self):
        # vendor behaviour: empty replies to the first query -> send again with the next seq
        empty = bytes(33)
        real2 = REAL[:4] + bytes([2]) + REAL[5:]
        d, calls = self.make([empty] * 5 + [real2])
        d._seq = 0                                    # first query seq=1, resend seq=2
        r = d.read_battery()
        self.assertEqual(r.percent, 100)
        sets = [c[1] for c in calls if c[0] == device.HIDIOCSFEATURE]
        self.assertEqual([x[4] for x in sets], [1, 2])
        self.assertTrue(all(x == protocol.build_query(x[4]) for x in sets))

    def test_no_valid_reply(self):
        d, _ = self.make([bytes(33)] * 10)
        with self.assertRaises(device.DeviceError):
            d.read_battery()

    def test_ioctl_write_only_in_device_module(self):
        src = os.path.join(os.path.dirname(__file__), "..", "src", "m800_battery")
        hits = []
        for f in os.listdir(src):
            if f.endswith(".py") and "HIDIOCSFEATURE" in open(os.path.join(src, f)).read():
                hits.append(f)
        self.assertEqual(hits, ["device.py"])


class Discovery(unittest.TestCase):
    def test_finds_interface_1_with_renumbering(self):
        with tempfile.TemporaryDirectory() as t:
            sysr = os.path.join(t, "class", "hidraw"); os.makedirs(sysr)
            for n, iface in (("hidraw5", "00"), ("hidraw7", "01")):
                usb = os.path.join(t, "dev", f"usb-{iface}"); hid = os.path.join(usb, "hid")
                os.makedirs(hid)
                open(os.path.join(usb, "bInterfaceNumber"), "w").write(iface + "\n")
                open(os.path.join(hid, "uevent"), "w").write("HID_ID=0003:0000248A:00005B2F\n")
                os.makedirs(os.path.join(sysr, n))
                os.symlink(hid, os.path.join(sysr, n, "device"))
            self.assertEqual(discovery.find_hidraw(sysr, "/dev"), "/dev/hidraw7")

    def test_none(self):
        self.assertIsNone(discovery.find_hidraw("/nonexistent"))


class Presentation(unittest.TestCase):
    def test_unknown_never_a_number(self):
        from m800_battery import state as S
        for status in (S.Status.UNKNOWN, S.Status.ERROR, S.Status.NO_DEVICE, S.Status.NO_PERMISSION):
            st = S.State(status=status, percent=0)
            self.assertFalse(any(ch.isdigit() for ch in S.describe(st, 100.0)[1]))   # never a number

    def test_fresh_stale_dropped(self):
        from m800_battery import state as S
        st = S.State(status=S.Status.OK, percent=85, last_ok_ts=0.0)
        self.assertEqual(S.describe(st, 10)[1], "85%")
        self.assertEqual(S.describe(st, 11 * 60)[1], "85%?")
        self.assertFalse(any(ch.isdigit() for ch in S.describe(st, 31 * 60)[1]))   # dropped: no number
        self.assertIsNotNone(S.last_known_line(st, 31 * 60))

    def test_charging_presentation(self):
        from m800_battery import state as S
        mk = lambda p, c, ts=0.0: S.State(status=S.Status.OK, percent=p, charging_raw=c, last_ok_ts=ts)
        self.assertEqual(S.describe(mk(62, 1), 1),
                         ("battery-level-60-charging-symbolic", "62%", "Charging: 62%"))
        self.assertEqual(S.describe(mk(100, 1), 1)[0], "object-select-symbolic")
        self.assertEqual(S.describe(mk(62, 0), 1)[0], "input-mouse-symbolic")
        self.assertEqual(S.describe(mk(62, 2), 1)[0], "battery-level-60-charging-symbolic")  # 2 = full per vendor app
        self.assertEqual(S.describe(mk(62, 3), 1)[0], "input-mouse-symbolic")   # unknown value
        self.assertEqual(S.describe(mk(62, 1), 11 * 60)[1], "62%?")               # stale: no charging claim
        self.assertNotIn("charging", S.describe(mk(62, 1), 11 * 60)[0])

    def test_asleep_note(self):
        from m800_battery import state as S
        st = S.State(status=S.Status.OK, percent=80, last_ok_ts=0.0, online=False)
        self.assertIn("mouse asleep", S.describe(st, 1)[2])
        st.online = True
        self.assertNotIn("asleep", S.describe(st, 1)[2])
        st.online = None
        self.assertNotIn("asleep", S.describe(st, 1)[2])

    def test_status_bar_states_priorities(self):
        from m800_battery import state as S
        mk = lambda p, c=0, online=True, status=S.Status.OK: S.State(
            status=status, percent=p, charging_raw=c, online=online, last_ok_ts=0.0)
        d = lambda st: S.describe(st, 1)
        self.assertEqual(d(mk(85))[:2], ("input-mouse-symbolic", "85%"))                  # normal
        self.assertEqual(d(mk(85, online=False))[:2], ("weather-clear-night-symbolic", "85%"))  # asleep: moon + number
        self.assertEqual(d(mk(55, 1))[:2], ("battery-level-50-charging-symbolic", "55%"))  # charging
        self.assertEqual(d(mk(100, 1))[:2], ("object-select-symbolic", "100%"))  # charged: check mark
        self.assertEqual(d(mk(100, 2))[:2], ("object-select-symbolic", "100%"))
        self.assertEqual(d(mk(18))[:2], ("battery-level-20-symbolic", "18%"))              # low
        self.assertEqual(d(mk(8))[:2], ("battery-caution-symbolic", "8%"))                 # critical: "!" is in the icon
        # priorities: the cable beats sleep; low/critical beat sleep
        self.assertEqual(d(mk(55, 1, online=False))[0], "battery-level-50-charging-symbolic")
        self.assertEqual(d(mk(15, online=False))[0], "battery-level-20-symbolic")
        self.assertEqual(d(mk(8, online=False))[0], "battery-caution-symbolic")
        # no number for the non-battery states
        for status, icon in ((S.Status.NO_DEVICE, "battery-missing-symbolic"),
                             (S.Status.NO_PERMISSION, "dialog-warning-symbolic"),
                             (S.Status.ERROR, "dialog-error-symbolic"),
                             ):
            st = S.State(status=status)
            self.assertEqual(S.describe(st, 1)[:2], (icon, ""))
        self.assertEqual(S.describe(S.State(status=S.Status.UNKNOWN), 1)[:2], ("input-mouse-symbolic", "—"))
        # stale: the number stays, marked with "?", no sleep/charging claims
        st = mk(85, 1, online=False); st.last_ok_ts = 0.0
        icon, label, _ = S.describe(st, 11 * 60)
        self.assertEqual((icon, label), ("input-mouse-symbolic", "85%?"))

    def test_low_icons(self):
        from m800_battery import state as S
        mk = lambda p: S.State(status=S.Status.OK, percent=p, last_ok_ts=0.0)
        self.assertEqual(S.describe(mk(20), 1)[0], "battery-level-20-symbolic")
        self.assertEqual(S.describe(mk(10), 1)[0], "battery-caution-symbolic")
        self.assertEqual(S.describe(mk(50), 1)[0], "input-mouse-symbolic")


class PollerTest(unittest.TestCase):
    def test_poll_states(self):
        from m800_battery import state as S, poller
        from m800_battery.device import NoReplyError, DeviceError
        from m800_battery.protocol import Reading
        class Dev:
            def __init__(s, path): pass
            def read_battery(s): return nxt.pop(0)
        def fac(path):
            d = Dev(path)
            return d
        out = []
        class D2(Dev):
            def read_battery(s):
                v = nxt.pop(0)
                if isinstance(v, Exception): raise v
                return v
        nxt = [Reading(80, 0, b"x"), NoReplyError("x"), DeviceError("boom")]
        p = poller.Poller(lambda st: None, finder=lambda: "/dev/h", device_factory=D2)
        self.assertEqual(p.poll_once().status, S.Status.OK)
        self.assertEqual(p.poll_once().status, S.Status.UNKNOWN)
        self.assertEqual(p.state.percent, 80)           # last good kept
        self.assertEqual(p.poll_once().status, S.Status.ERROR)
        p2 = poller.Poller(lambda st: None, finder=lambda: None)
        self.assertEqual(p2.poll_once().status, S.Status.NO_DEVICE)


class NotifierTest(unittest.TestCase):
    def mk(self, status, pct=None, polling=False):
        from m800_battery import state as S
        return S.State(status=status, percent=pct, polling=polling)

    def test_no_notice_on_first_reading_then_once_per_threshold(self):
        from m800_battery.notifier import Notifier
        from m800_battery import state as S
        n = Notifier()
        self.assertEqual(n.feed(self.mk(S.Status.OK, 15)), [])        # first reading: silent
        self.assertEqual(n.feed(self.mk(S.Status.OK, 25)), [])
        ev = n.feed(self.mk(S.Status.OK, 20))
        self.assertEqual([e[0] for e in ev], ["Mouse battery low"])
        self.assertEqual(n.feed(self.mk(S.Status.OK, 19)), [])        # not repeated
        ev = n.feed(self.mk(S.Status.OK, 10))
        self.assertEqual([e[0] for e in ev], ["Mouse battery critically low"])
        self.assertTrue(ev[0][2])                                     # urgent
        self.assertEqual(n.feed(self.mk(S.Status.OK, 31)), [])        # re-arm above 30
        self.assertEqual(len(n.feed(self.mk(S.Status.OK, 20))), 1)

    def test_disconnect_after_three_failures_once(self):
        from m800_battery.notifier import Notifier
        from m800_battery import state as S
        n = Notifier()
        n.feed(self.mk(S.Status.OK, 80))
        self.assertEqual(n.feed(self.mk(S.Status.UNKNOWN)), [])
        self.assertEqual(n.feed(self.mk(S.Status.UNKNOWN)), [])
        ev = n.feed(self.mk(S.Status.UNKNOWN))
        self.assertEqual([e[0] for e in ev], ["Mouse disconnected"])
        self.assertEqual(n.feed(self.mk(S.Status.UNKNOWN)), [])       # once per outage


class StatusFieldsTest(unittest.TestCase):
    def test_sensor_and_online(self):
        from m800_battery import protocol
        real = bytes.fromhex("0c 01 20 00 01 01 10 00 4d 38 30 32 29 01 00 95 02 ff 64 00 ff 01 00 00 37 b0 0f 22 ff f4 6f 2d 39")
        r = protocol.parse_response(real, 1)
        self.assertEqual((r.sensor, r.online), ("PAW3395", True))
        off = real[:21] + b"\x00" + real[22:]
        self.assertFalse(protocol.parse_response(off, 1).online)


class DpiTest(unittest.TestCase):
    R1 = bytes.fromhex("05 06 01 04 01 1f 00 1f 00 00 00 00 00 00 00 00 ff 01 f1 01 53 ff 00 ff 37 b0 0f 22 ff f4 6f 2d 39")
    R2 = bytes.fromhex("05 06 01 04 02 3f 00 3f 00 00 00 00 00 00 00 00 ff 01 f1 01 53 ff 00 ff 37 b0 0f 22 ff f4 6f 2d 39")

    def test_decode_observed_reports(self):
        from m800_battery import dpi
        a, b = dpi.decode(self.R1), dpi.decode(self.R2)
        self.assertEqual((a.slot, a.dpi_x, a.dpi_y), (1, 1600, 1600))
        self.assertEqual((b.slot, b.dpi_x, b.dpi_y), (2, 3200, 3200))

    def test_polling_in_report(self):
        from m800_battery import dpi
        self.assertEqual(dpi.decode(self.R1).polling_hz, 250)             # byte 3 = 04
        for iv, hz in ((8, 125), (4, 250), (2, 500), (1, 1000)):
            self.assertEqual(dpi.decode(self.R1[:3] + bytes([iv]) + self.R1[4:]).polling_hz, hz)
        with self.assertRaises(dpi.DpiDecodeError):                        # unknown interval byte
            dpi.decode(self.R1[:3] + b"\x03" + self.R1[4:])

    def test_rejects_garbage(self):
        from m800_battery import dpi
        for bad in (b"", self.R1[:6], bytes([9]) + self.R1[1:], self.R1[:4] + b"\x00" + self.R1[5:],
                    self.R1[:1] + b"\x07" + self.R1[2:]):          # wrong report kind
            with self.assertRaises(dpi.DpiDecodeError):
                dpi.decode(bad)

    def test_reader_handles_and_persists(self):
        import json, tempfile
        from m800_battery import dpi
        got = []
        with tempfile.TemporaryDirectory() as t:
            f = os.path.join(t, "s", "dpi.json")
            r = dpi.DpiReader(got.append, finder=lambda: None, state_file=f)
            self.assertIsNone(r.last)
            self.assertIsNone(r.handle(b"junk"))
            ev = r.handle(self.R2, now=100.0)
            self.assertEqual(ev.dpi, 3200)
            r2 = dpi.DpiReader(lambda e: None, finder=lambda: None, state_file=f)
            self.assertEqual((r2.last.dpi, r2.last_ts), (3200, 100.0))

    def test_menu_block(self):
        from m800_battery import dpi, state as S
        ev = dpi.decode(self.R1)
        b = S.menu_block("Battery 85%", None, ev, 250, 1, True)
        self.assertEqual(b, ["Battery 85%", "DPI: 1600", "Polling rate: 250 Hz", "Power-down: 1 min",
                             "Motion wake up: on"])
        b = S.menu_block("Battery unknown.", "Last known: 85% (4 min ago)", None, None, None, None)
        self.assertEqual(b[:2], ["Battery unknown.", "Last known: 85% (4 min ago)"])
        self.assertEqual(len(b), 6)

    def test_settings_lines(self):
        from m800_battery import dpi, state as S
        ev = dpi.decode(self.R1)
        self.assertEqual(S.settings_lines(ev, 250, 1, True),
                         ["DPI: 1600", "Polling rate: 250 Hz", "Power-down: 1 min", "Motion wake up: on"])
        self.assertEqual(S.settings_lines(None, None, None, None),
                         ["DPI: —", "Polling rate: —", "Power-down: —", "Motion wake up: —"])
        self.assertEqual(S.settings_lines(ev, 1000, 10, False)[3], "Motion wake up: off")
        for line in S.settings_lines(ev, 250, 1, True):
            self.assertNotIn("last seen", line)


class SettingsTest(unittest.TestCase):
    # the two packets that were really sent to the mouse and verified (seq values as sent)
    SENT_3300 = bytes.fromhex("0c 01 05 00 03 01 12 32 0c 07 00 0f 00 1f 00 41 00 63 00" + " 00" * 14)
    SENT_3200 = bytes.fromhex("0c 01 05 00 0c 01 12 32 0c 07 00 0f 00 1f 00 3f 00 63 00" + " 00" * 14)

    def test_golden_packets(self):
        from m800_battery import settings as T
        p = T.DpiProfile((400, 800, 1600, 3300, 5000), 0x0C, 2)
        self.assertEqual(T.build_packet(p, 3), self.SENT_3300)
        p = T.DpiProfile((400, 800, 1600, 3200, 5000), 0x0C, 2)
        self.assertEqual(T.build_packet(p, 0x0C), self.SENT_3200)
        self.assertTrue(T.is_allowed_packet(self.SENT_3300))

    def test_polling_golden_and_whitelist(self):
        from m800_battery import settings as T
        sent500 = bytes.fromhex("0c 01 07 00 77 01 01 02" + " 00" * 25)     # really sent, measured 2.00 ms
        sent250 = bytes.fromhex("0c 01 07 00 88 01 01 04" + " 00" * 25)     # really sent, measured 4.00 ms
        self.assertEqual(T.build_polling_packet(500, 0x77), sent500)
        self.assertEqual(T.build_polling_packet(250, 0x88), sent250)
        self.assertTrue(T.is_allowed_packet(sent500) and T.is_allowed_packet(sent250))
        for hz in (0, 100, 2000, 1001):
            with self.assertRaises(T.SettingsError):
                T.build_polling_packet(hz, 1)
        for bad in (sent500[:32], sent500[:8] + b"\x01" + sent500[9:],            # trailing data
                    sent500[:7] + b"\x03" + sent500[8:],                          # interval 3
                    bytes.fromhex("0c 01 0b 00 01 01 02 00" + " 00" * 25),         # other command
                    bytes.fromhex("0c 01 20 00 01" + " 00" * 28),                   # status is a read, not a settings write
                    bytes.fromhex("09 81 55" + " 00" * 30)):
            self.assertFalse(T.is_allowed_packet(bad), bad.hex())

    def test_power_and_wake_packets_and_whitelist(self):
        from m800_battery import settings as T
        p = T.build_power_packet(3, 0x10)
        self.assertEqual(p, bytes.fromhex("0c 01 0b 00 10 01 02 03 00" + " 00" * 24))
        w = T.build_wake_packet(True, 0x20)
        self.assertEqual(w, bytes.fromhex("0c 01 0c 00 20 01 01 01" + " 00" * 25))
        self.assertTrue(T.is_allowed_packet(p) and T.is_allowed_packet(w))
        self.assertEqual(T.build_wake_packet(False, 1)[7], 0)
        for m in (0, 11, -1, 3.0, "3"):
            with self.assertRaises(T.SettingsError):
                T.build_power_packet(m, 1)
        for bad in (p[:7] + bytes([0]) + p[8:], p[:7] + bytes([11]) + p[8:],       # minutes out of range
                    p[:8] + bytes([2]) + p[9:], p[:9] + b"\x01" + p[10:],            # flag / trailing data
                    w[:7] + bytes([2]) + w[8:], w[:8] + b"\x01" + w[9:],
                    bytes.fromhex("0c 01 0a 00 01 01 01 02" + " 00" * 25)):          # debounce: not whitelisted
            self.assertFalse(T.is_allowed_packet(bad), bad.hex())

    def test_power_wake_stored_next_to_profile(self):
        import tempfile
        from m800_battery import settings as T
        with tempfile.TemporaryDirectory() as t:
            f = os.path.join(t, "p.json")
            self.assertEqual((T.load_power_minutes(f), T.load_motion_wake(f)), (None, None))
            T.save_power_minutes(5, f); T.save_motion_wake(False, f); T.save_polling(500, f)
            T.save(T.DpiProfile(T.DEFAULT_DPI, 0x0C, 2), f)
            self.assertEqual((T.load_power_minutes(f), T.load_motion_wake(f), T.load_polling(f)), (5, False, 500))
            for bad in (0, 11):
                with self.assertRaises(T.SettingsError):
                    T.save_power_minutes(bad, f)

    def test_refresh_setting_and_poller_interval(self):
        import tempfile
        from m800_battery import settings as T, poller
        with tempfile.TemporaryDirectory() as t:
            f = os.path.join(t, "p.json")
            self.assertEqual(T.load_refresh(f), T.DEFAULT_REFRESH)          # default 20 s
            for sec in T.REFRESH_CHOICES:
                T.save_refresh(sec, f)
                self.assertEqual(T.load_refresh(f), sec)
            for bad in (0, 3, 30, "5"):
                with self.assertRaises(T.SettingsError):
                    T.save_refresh(bad, f)
            T.save(T.DpiProfile(T.DEFAULT_DPI, 0x0C, 2), f)                  # other keys survive
            self.assertEqual(T.load_refresh(f), 60)
        p = poller.Poller(lambda st: None, interval=20, finder=lambda: None)
        p.set_interval(5)
        self.assertEqual(p._interval, 5)

    def test_polling_stored_next_to_dpi_profile(self):
        import tempfile
        from m800_battery import settings as T
        with tempfile.TemporaryDirectory() as t:
            f = os.path.join(t, "p.json")
            self.assertIsNone(T.load_polling(f))
            T.save_polling(500, f)
            T.save(T.DpiProfile((400, 800, 1600, 3300, 5000), 0x0C, 2), f)   # must keep polling
            self.assertEqual(T.load_polling(f), 500)
            self.assertEqual(T.load(f).dpis[3], 3300)
            T.save_polling(250, f)
            self.assertEqual(T.load(f).mask, 0x0C)

    def test_validation(self):
        from m800_battery import settings as T
        for bad in (T.DpiProfile((400, 800, 1600, 3200), 0x0C, 2),            # 4 values
                    T.DpiProfile((400, 800, 1600, 3225, 5000), 0x0C, 2),      # not a multiple of 50
                    T.DpiProfile((400, 800, 1600, 12850, 5000), 0x0C, 2),     # too high
                    T.DpiProfile((0, 800, 1600, 3200, 5000), 0x0C, 2),
                    T.DpiProfile(T.DEFAULT_DPI, 0, 0),                        # nothing enabled
                    T.DpiProfile(T.DEFAULT_DPI, 0x20, 0),                     # bit outside 5 levels
                    T.DpiProfile(T.DEFAULT_DPI, 0x0C, 0)):                    # current not enabled
            with self.assertRaises(T.SettingsError):
                bad.validate()

    def test_slot_mapping(self):
        from m800_battery import settings as T
        p = T.DpiProfile(T.DEFAULT_DPI, 0x0C, 2)
        self.assertEqual([p.level_of_slot(1), p.level_of_slot(2), p.level_of_slot(3)], [2, 3, None])

    def test_infer_current_and_apply_edit(self):
        from m800_battery import settings as T
        old = T.DpiProfile(T.DEFAULT_DPI, 0x0C, 2)
        self.assertEqual(T.infer_current(old, 2), 3)          # slot 2 of levels [2,3] -> level 3
        self.assertEqual(T.infer_current(old, None), 2)       # unknown -> stored
        self.assertEqual(T.infer_current(old, 9), 2)          # out of range -> stored
        new = T.apply_edit(old, [False, False, True, True, False], [400, 800, 1700, 3200, 5000], 2)
        self.assertEqual((new.mask, new.current, new.dpis[2]), (0x0C, 3, 1700))
        new = T.apply_edit(old, [True, False, False, True, False], T.DEFAULT_DPI, 1)
        self.assertEqual((new.mask, new.current), (0x09, 0))   # level 2 disabled -> first enabled
        with self.assertRaises(T.SettingsError):
            T.apply_edit(old, [False] * 5, T.DEFAULT_DPI, 1)    # nothing enabled

    def test_load_save_roundtrip_and_bad_file(self):
        import tempfile
        from m800_battery import settings as T
        with tempfile.TemporaryDirectory() as t:
            f = os.path.join(t, "a", "profile.json")
            self.assertEqual(T.load(f), T.DpiProfile())               # missing -> defaults
            p = T.DpiProfile((400, 800, 1600, 3300, 5000), 0x0C, 3)
            T.save(p, f)
            self.assertEqual(T.load(f), p)
            open(f, "w").write("{broken")
            self.assertEqual(T.load(f), T.DpiProfile())

    def test_device_writes_only_the_allowed_packet(self):
        from m800_battery import settings as T, device as D
        calls = []
        d = D.Device("/dev/x", ioctl=lambda fd, req, buf, *a: calls.append((req, bytes(buf))) or 33,
                     opener=lambda p, f: 7, closer=lambda fd: None, sleep=lambda s: None)
        pkt = d.write_dpi_table(T.DpiProfile((400, 800, 1600, 3300, 5000), 0x0C, 2))
        self.assertEqual(calls, [(D.HIDIOCSFEATURE, pkt)])
        self.assertTrue(T.is_allowed_packet(pkt))


class UndefinedNames(unittest.TestCase):
    """Catches NameError-class bugs in code the tests never execute (e.g. the GUI)."""

    def test_no_undefined_global_names(self):
        import ast, builtins
        src = os.path.join(os.path.dirname(__file__), "..", "src", "m800_battery")
        for fn in sorted(os.listdir(src)):
            if not fn.endswith(".py"):
                continue
            tree = ast.parse(open(os.path.join(src, fn)).read(), fn)
            defined = set(dir(builtins)) | {"__file__", "__name__"}
            for n in ast.walk(tree):
                if isinstance(n, (ast.Import, ast.ImportFrom)):
                    defined |= {(a.asname or a.name).split(".")[0] for a in n.names}
                elif isinstance(n, (ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)):
                    defined.add(n.name)
                    if not isinstance(n, ast.ClassDef):
                        a = n.args
                        for x in a.args + a.kwonlyargs + a.posonlyargs + [a.vararg, a.kwarg]:
                            if x is not None:
                                defined.add(x.arg)
                elif isinstance(n, ast.Lambda):
                    a = n.args
                    for x in a.args + a.kwonlyargs + a.posonlyargs + [a.vararg, a.kwarg]:
                        if x is not None:
                            defined.add(x.arg)
                elif isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
                    defined.add(n.id)
                elif isinstance(n, ast.ExceptHandler) and n.name:
                    defined.add(n.name)
                elif isinstance(n, ast.arg):
                    defined.add(n.arg)
            used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
            self.assertEqual(sorted(used - defined), [], f"undefined names in {fn}")


if __name__ == "__main__":
    unittest.main()
