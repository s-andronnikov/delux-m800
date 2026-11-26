#!/usr/bin/python3 -I
"""m800-batteryd: root service that exposes the mouse battery to UPower/GNOME.

Standalone (stdlib only) so it can be installed as ONE root-owned file.

Receives a single number 0..100 on a unix datagram socket (accepted only from
allowed UIDs, checked with SCM_CREDENTIALS) and presents it through a virtual
HID device (/dev/uhid). The kernel turns the HID Battery Strength usage into a
power_supply, which UPower lists (type "mouse") and GNOME Settings shows.

The virtual device declares a mouse (so udev/UPower classify it as one) but
only all-zero motion reports are ever sent: it can inject no input.
No value has been received  ->  no device exists (nothing is faked).
No value for STALE seconds  ->  device is removed.
"""
import os
import select
import signal
import socket
import struct
import sys
import time

UHID_DESTROY, UHID_START, UHID_STOP, UHID_OPEN, UHID_CLOSE = 1, 2, 3, 4, 5
UHID_GET_REPORT, UHID_GET_REPORT_REPLY, UHID_CREATE2, UHID_INPUT2 = 9, 10, 11, 12
BUS_VIRTUAL = 6
NAME = b"Delux M800 Pro"
UNIQ = b"m800pro-battery"
STALE = 900.0
RESEND_DELAY = 2.0   # re-send the value shortly after START: the kernel may not have
                     # registered the battery yet when START arrives (observed: capacity 0)
SOCKET_NAME = "m800.sock"

RDESC = bytes([
    0x05, 0x01, 0x09, 0x02, 0xA1, 0x01,          # GD / Mouse / Collection(App)
    0x85, 0x01,                                  #   Report ID 1
    0x09, 0x01, 0xA1, 0x00,                      #   Pointer / Collection(Phys)
    0x05, 0x09, 0x19, 0x01, 0x29, 0x01,          #     Button 1
    0x15, 0x00, 0x25, 0x01, 0x75, 0x01, 0x95, 0x01, 0x81, 0x02,
    0x75, 0x07, 0x95, 0x01, 0x81, 0x03,          #     padding
    0x05, 0x01, 0x09, 0x30, 0x09, 0x31,          #     X, Y
    0x15, 0x81, 0x25, 0x7F, 0x75, 0x08, 0x95, 0x02, 0x81, 0x06,
    0xC0,                                        #   End Physical
    0x05, 0x06, 0x09, 0x20,                      #   Generic Device Ctrls / Battery Strength
    0x15, 0x00, 0x25, 0x64, 0x75, 0x08, 0x95, 0x01, 0x81, 0x02,
    0x05, 0x85, 0x09, 0x44,                      #   Battery System / Charging (EXPERIMENT:
    0x15, 0x00, 0x25, 0x01, 0x75, 0x01, 0x95, 0x01, 0x81, 0x02,   # kernel support unverified)
    0x75, 0x07, 0x95, 0x01, 0x81, 0x03,          #   padding
    0xC0,                                        # End Application
])


def ev(etype: int, payload: bytes = b"") -> bytes:
    return struct.pack("<I", etype) + payload


def build_create2() -> bytes:
    p = struct.pack("<128s64s64sHHIIII", NAME, b"", UNIQ,
                    len(RDESC), BUS_VIRTUAL, 0, 0, 0, 0)
    return ev(UHID_CREATE2, p + RDESC.ljust(4096, b"\0"))


def report(percent: int, charging: bool = False) -> bytes:
    """id 1, buttons=0, dx=0, dy=0, battery, charging bit.
    Motion/buttons are ALWAYS zero."""
    return bytes([1, 0, 0, 0, percent, 1 if charging else 0])


def build_input2(percent: int, charging: bool = False) -> bytes:
    d = report(percent, charging)
    return ev(UHID_INPUT2, struct.pack("<H", len(d)) + d.ljust(4096, b"\0"))


def build_get_report_reply(req_id: int, percent: int, ok: bool, charging: bool = False) -> bytes:
    d = report(percent, charging) if ok else b""
    return ev(UHID_GET_REPORT_REPLY,
              struct.pack("<IHH", req_id, 0 if ok else 5, len(d)) + d.ljust(4096, b"\0"))


def parse_message(data: bytes):
    """b"85" or b"85 1" -> (85, True). Anything else -> None."""
    parts = data.strip().split(b" ")
    if len(parts) not in (1, 2):
        return None
    num = parts[0]
    if not (1 <= len(num) <= 3 and num.isdigit() and num.isascii()):
        return None
    v = int(num)
    if not 0 <= v <= 100:
        return None
    if len(parts) == 2 and parts[1] not in (b"0", b"1"):
        return None
    return v, len(parts) == 2 and parts[1] == b"1"


class Daemon:
    def __init__(self, open_uhid, allowed_uids, clock=time.monotonic, stale=STALE, log=print):
        self._open, self.allowed, self.clock, self.stale, self.log = \
            open_uhid, set(allowed_uids), clock, stale, log
        self.uhid = None
        self.percent = None
        self.charging = False
        self.last = None
        self.running = False
        self.resend_at = None

    # -- datagrams from the user's app ------------------------------------
    def handle_datagram(self, data: bytes, uid: int) -> bool:
        if uid not in self.allowed:
            self.log(f"rejected datagram from uid {uid}")
            return False
        msg = parse_message(data)
        if msg is None:
            self.log("rejected malformed datagram")
            return False
        pct, chg = msg
        changed = (pct, chg) != (self.percent, self.charging)
        self.percent, self.charging, self.last = pct, chg, self.clock()
        if self.uhid is None:
            self.uhid = self._open()
            self.running = False
            self.uhid.write(build_create2())
            self.log(f"device created, battery={pct}% charging={chg}")
        elif self.running:
            self.uhid.write(build_input2(pct, chg))
            if changed:
                self.log(f"battery={pct}% charging={chg}")
        return True

    # -- events from the kernel -------------------------------------------
    def handle_uhid_event(self, raw: bytes) -> None:
        if len(raw) < 4:
            return
        t = struct.unpack("<I", raw[:4])[0]
        if t == UHID_START:
            self.running = True
            if self.percent is not None:
                self.uhid.write(build_input2(self.percent, self.charging))
                self.resend_at = self.clock() + RESEND_DELAY
        elif t == UHID_OPEN:
            if self.percent is not None and self.running:
                self.uhid.write(build_input2(self.percent, self.charging))
        elif t == UHID_STOP:
            self.running = False
        elif t == UHID_GET_REPORT and len(raw) >= 10:
            rid, rnum, rtype = struct.unpack("<IBB", raw[4:10])
            ok = self.percent is not None and rnum == 1
            self.uhid.write(build_get_report_reply(rid, self.percent or 0, ok, self.charging))

    def tick(self) -> None:
        if self.resend_at is not None and self.clock() >= self.resend_at:
            self.resend_at = None
            if self.uhid is not None and self.running and self.percent is not None:
                self.uhid.write(build_input2(self.percent, self.charging))
        if self.uhid is not None and self.last is not None \
                and self.clock() - self.last > self.stale:
            self.log("no data for a while: removing device")
            self.destroy()

    def destroy(self) -> None:
        if self.uhid is not None:
            try:
                self.uhid.write(ev(UHID_DESTROY))
            finally:
                self.uhid.close()
                self.uhid = None
                self.running = False
                self.percent = None
                self.charging = False
                self.resend_at = None


class _Uhid:
    def __init__(self):
        self.fd = os.open("/dev/uhid", os.O_RDWR | os.O_CLOEXEC)

    def write(self, b): os.write(self.fd, b)
    def read(self): return os.read(self.fd, 8192)
    def fileno(self): return self.fd
    def close(self): os.close(self.fd)


def _creds(anc):
    for level, typ, data in anc:
        if level == socket.SOL_SOCKET and typ == socket.SCM_CREDENTIALS:
            _pid, uid, _gid = struct.unpack("3i", data[:12])
            return uid
    return None


def main() -> int:
    allowed = [int(x) for x in os.environ.get("M800_ALLOWED_UIDS", "").split(",") if x.strip()]
    if not allowed:
        print("M800_ALLOWED_UIDS is empty; refusing to start", file=sys.stderr)
        return 2
    rt = os.environ.get("RUNTIME_DIRECTORY", "/run/m800-battery")
    path = os.path.join(rt, SOCKET_NAME)
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    sock.bind(path)
    os.chmod(path, 0o666)          # uid is checked per datagram, not by file mode
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
    d = Daemon(_Uhid, allowed, log=lambda m: print(m, flush=True))
    stop = []
    signal.signal(signal.SIGTERM, lambda *_: stop.append(1))
    signal.signal(signal.SIGINT, lambda *_: stop.append(1))
    print(f"listening on {path}, allowed uids {sorted(allowed)}", flush=True)
    try:
        while not stop:
            fds = [sock] + ([d.uhid] if d.uhid is not None else [])
            try:
                r, _, _ = select.select(fds, [], [], 1.0)
            except InterruptedError:
                continue
            for f in r:
                if f is sock:
                    data, anc, _fl, _a = sock.recvmsg(64, socket.CMSG_SPACE(12))
                    uid = _creds(anc)
                    d.handle_datagram(data, -1 if uid is None else uid)
                else:
                    d.handle_uhid_event(d.uhid.read())
            d.tick()
    finally:
        d.destroy()
        sock.close()
        try:
            os.unlink(path)
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
