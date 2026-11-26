"""Find the receiver's vendor interface (USB interface 1) without hardcoding hidrawN."""
import os

HID_ID = "0003:0000248A:00005B2F"
INTERFACE = "01"


def find_hidraw(sys_root: str = "/sys/class/hidraw", dev_root: str = "/dev",
                interface: str = INTERFACE):
    try:
        names = sorted(os.listdir(sys_root))
    except OSError:
        return None
    for name in names:
        dev = os.path.realpath(os.path.join(sys_root, name, "device"))
        try:
            with open(os.path.join(dev, "uevent")) as f:
                ids = [l.strip().split("=", 1)[1] for l in f if l.startswith("HID_ID=")]
            with open(os.path.join(os.path.dirname(dev), "bInterfaceNumber")) as f:
                iface = f.read().strip()
        except (OSError, IndexError):
            continue
        if ids and ids[0].upper() == HID_ID and iface == interface:
            return os.path.join(dev_root, name)
    return None
