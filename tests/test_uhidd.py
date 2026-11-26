import os, struct, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from m800_battery import uhidd as U, bridge


class FakeUhid:
    def __init__(self): self.w, self.closed = [], False
    def write(self, b): self.w.append(bytes(b))
    def close(self): self.closed = True
    def types(self): return [struct.unpack("<I", b[:4])[0] for b in self.w]


class Clock:
    t = 0.0
    def __call__(self): return self.t


class DaemonTest(unittest.TestCase):
    def setUp(self):
        self.fake, self.clock = FakeUhid(), Clock()
        self.d = U.Daemon(lambda: self.fake, [1000], clock=self.clock, stale=900, log=lambda m: None)

    def test_no_value_no_device(self):
        self.assertIsNone(self.d.uhid)
        self.assertEqual(self.fake.w, [])

    def test_rejects_other_uid_and_garbage(self):
        for data, uid in ((b"50\n", 0), (b"50\n", 1001), (b"abc", 1000), (b"101", 1000),
                          (b"-5", 1000), (b"", 1000), (b"5000", 1000), (b"\xd9\xa5", 1000)):
            self.assertFalse(self.d.handle_datagram(data, uid), (data, uid))
        self.assertEqual(self.fake.w, [])

    def test_first_value_creates_device_then_start_sends_report(self):
        self.assertTrue(self.d.handle_datagram(b"85\n", 1000))
        self.assertEqual(self.fake.types(), [U.UHID_CREATE2])
        self.d.handle_uhid_event(struct.pack("<I", U.UHID_START))
        self.assertEqual(self.fake.types(), [U.UHID_CREATE2, U.UHID_INPUT2])
        self.assertEqual(self.fake.w[-1][6:11], bytes([1, 0, 0, 0, 85]))
        self.d.handle_datagram(b"70", 1000)
        self.assertEqual(self.fake.w[-1][6:11], bytes([1, 0, 0, 0, 70]))

    def test_value_resent_after_start_delay_and_on_open(self):
        self.d.handle_datagram(b"85", 1000)
        self.d.handle_uhid_event(struct.pack("<I", U.UHID_START))
        n = len(self.fake.w)
        self.d.tick()                                   # too early
        self.assertEqual(len(self.fake.w), n)
        self.clock.t = U.RESEND_DELAY + 0.1
        self.d.tick()                                   # resend once
        self.assertEqual(len(self.fake.w), n + 1)
        self.d.tick()
        self.assertEqual(len(self.fake.w), n + 1)
        self.d.handle_uhid_event(struct.pack("<I", U.UHID_OPEN))
        self.assertEqual(len(self.fake.w), n + 2)
        self.assertEqual(self.fake.types()[-1], U.UHID_INPUT2)

    def test_get_report_answered_with_current_value(self):
        self.d.handle_datagram(b"42", 1000)
        self.d.handle_uhid_event(struct.pack("<I", U.UHID_START))
        self.d.handle_uhid_event(struct.pack("<IIBB", U.UHID_GET_REPORT, 7, 1, 1))
        rid, err, size = struct.unpack("<IHH", self.fake.w[-1][4:12])
        self.assertEqual((rid, err, size), (7, 0, 6))
        self.assertEqual(self.fake.w[-1][12:18], bytes([1, 0, 0, 0, 42, 0]))

    def test_motion_and_buttons_always_zero(self):
        for v in range(0, 101):
            for c in (False, True):
                self.assertEqual(U.report(v, c)[:4], bytes([1, 0, 0, 0]))

    def test_charging_flag_parsed_and_sent(self):
        self.assertEqual(U.parse_message(b"85\n"), (85, False))
        self.assertEqual(U.parse_message(b"85 1\n"), (85, True))
        self.assertEqual(U.parse_message(b"85 0"), (85, False))
        for bad in (b"85 2", b"85 1 1", b"85  1", b"x 1", b"101 1", b" "):
            self.assertIsNone(U.parse_message(bad), bad)
        self.d.handle_datagram(b"50 1", 1000)
        self.d.handle_uhid_event(struct.pack("<I", U.UHID_START))
        self.assertEqual(self.fake.w[-1][6:12], bytes([1, 0, 0, 0, 50, 1]))
        self.d.handle_datagram(b"50 0", 1000)
        self.assertEqual(self.fake.w[-1][6:12], bytes([1, 0, 0, 0, 50, 0]))

    def test_stale_removes_device(self):
        self.d.handle_datagram(b"60", 1000)
        self.clock.t = 901
        self.d.tick()
        self.assertIn(U.UHID_DESTROY, self.fake.types())
        self.assertIsNone(self.d.uhid)
        self.assertTrue(self.fake.closed)

    def test_create2_size_and_virtual_bus(self):
        b = U.build_create2()
        self.assertEqual(len(b), 4 + 4372)
        bus, vid, pid = struct.unpack("<HII", b[4 + 128 + 64 + 64 + 2:][:10])
        self.assertEqual((bus, vid, pid), (U.BUS_VIRTUAL, 0, 0))

    def test_descriptor_has_no_keyboard(self):
        self.assertNotIn(bytes([0x09, 0x06]), U.RDESC)         # no GD Keyboard usage
        self.assertNotIn(bytes([0x05, 0x07]), U.RDESC)         # no Keyboard page


class Bridge(unittest.TestCase):
    def test_validation(self):
        for bad in (-1, 101, "5", 5.0):
            with self.assertRaises(ValueError):
                bridge.send_percent(bad)
        self.assertFalse(bridge.send_percent(50, False, "/nonexistent/sock"))


if __name__ == "__main__":
    unittest.main()
