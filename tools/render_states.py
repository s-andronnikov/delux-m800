#!/usr/bin/env python3
"""Render docs/status-states.png: every top-bar state exactly as state.describe() chooses it,
drawn with the stock Adwaita symbolic icons on a dark and a light panel.
Usage: PYTHONPATH=src python3 tools/render_states.py [out.png]"""
import os
import re
import sys
import tempfile

import gi
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf
from PIL import Image, ImageDraw, ImageFont

from m800_battery import state as S

ICON_DIRS = ["/usr/share/icons/Adwaita/symbolic/devices", "/usr/share/icons/Adwaita/symbolic/status",
             "/usr/share/icons/Adwaita/symbolic/legacy", "/usr/share/icons/Adwaita/symbolic/actions"]
SIZE = 48


def find_icon(name):
    for d in ICON_DIRS:
        p = os.path.join(d, name + ".svg")
        if os.path.exists(p):
            return p
    raise FileNotFoundError(name)


def icon_image(name, colour):
    svg = open(find_icon(name)).read()
    svg = re.sub(r"fill=\"#[0-9a-fA-F]{3,6}\"", f'fill="{colour}"', svg)
    svg = re.sub(r"fill:#[0-9a-fA-F]{3,6}", f"fill:{colour}", svg)
    with tempfile.NamedTemporaryFile(suffix=".svg", delete=False) as f:
        f.write(svg.encode())
    pb = GdkPixbuf.Pixbuf.new_from_file_at_size(f.name, SIZE, SIZE)
    os.unlink(f.name)
    return Image.frombytes("RGBA" if pb.get_has_alpha() else "RGB", (pb.get_width(), pb.get_height()),
                           pb.get_pixels(), "raw", "RGBA" if pb.get_has_alpha() else "RGB", pb.get_rowstride())


def scenarios():
    mk = lambda **k: S.State(**{"status": S.Status.OK, "percent": 85, "charging_raw": 0,
                                "online": True, "last_ok_ts": 0.0, **k})
    return [
        ("Normal", mk()),
        ("Low (<=20%)", mk(percent=18)),
        ("Critical (<=10%)", mk(percent=8)),
        ("Charging", mk(percent=55, charging_raw=1)),
        ("Charged", mk(percent=100, charging_raw=2)),
        ("Asleep", mk(online=False)),
        ("Asleep + low", mk(percent=15, online=False)),
        ("Stale (>10 min)", mk()),
        ("Not responding", S.State(status=S.Status.UNKNOWN)),
        ("Receiver missing", S.State(status=S.Status.NO_DEVICE)),
        ("No permission", S.State(status=S.Status.NO_PERMISSION)),
        ("Error", S.State(status=S.Status.ERROR, error="timeout")),
    ]


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else "docs/status-states.png"
    ttf = os.environ.get("M800_FONT") or "/usr/share/fonts/truetype/ubuntu/Ubuntu[wdth,wght].ttf"
    try:                                   # a real font (the default bitmap font has no em dash)
        font, small = ImageFont.truetype(ttf, 15), ImageFont.truetype(ttf, 12)
    except OSError:
        font, small = ImageFont.load_default(size=15), ImageFont.load_default(size=12)
    rows = scenarios()
    w, h = 760, 20 + 62 * len(rows)
    img = Image.new("RGB", (w, h), (245, 245, 245))
    d = ImageDraw.Draw(img)
    d.text((16, 6), "state", fill=(90, 90, 90), font=small)
    d.text((250, 6), "dark panel", fill=(90, 90, 90), font=small)
    d.text((420, 6), "light panel", fill=(90, 90, 90), font=small)
    d.text((590, 6), "menu line", fill=(90, 90, 90), font=small)
    y = 24
    for title, st in rows:
        now = 11 * 60 if title.startswith("Stale") else 1.0
        icon, label, line = S.describe(st, now)
        d.text((16, y + 20), title, fill=(30, 30, 30), font=font)
        for x0, bg, fg in ((240, (30, 30, 30), "#ffffff"), (410, (235, 235, 235), "#2e3436")):
            d.rounded_rectangle((x0, y, x0 + 160, y + 52), 8, fill=bg)
            im = icon_image(icon, fg)
            im = im.resize((28, 28), Image.LANCZOS)
            img.paste(im, (x0 + 12, y + 12), im if im.mode == "RGBA" else None)
            d.text((x0 + 48, y + 16), label, fill=tuple(int(fg[i:i + 2], 16) for i in (1, 3, 5)), font=font)
        d.text((590, y + 20), line[:30], fill=(60, 60, 60), font=small)
        y += 62
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    img.save(out)
    print("wrote", out, img.size)


if __name__ == "__main__":
    main()
