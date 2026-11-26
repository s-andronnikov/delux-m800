"""Client for the root service m800-batteryd: sends "<0..100> <0|1>"."""
import os
import socket

SOCKET_PATH = "/run/m800-battery/m800.sock"


def send_percent(percent: int, charging: bool = False, path: str = SOCKET_PATH) -> bool:
    """Best effort. Returns False if the service is not running."""
    if not isinstance(percent, int) or not 0 <= percent <= 100:
        raise ValueError("percent must be an int 0..100")
    s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    try:
        s.settimeout(0.5)
        s.sendto(f"{percent} {int(bool(charging))}\n".encode(), path)
        return True
    except OSError:
        return False
    finally:
        s.close()
