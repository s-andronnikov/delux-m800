# m800-battery

> **Disclaimer:** this is an independent, unofficial project, **not affiliated with, endorsed by or
> sponsored by Delux**. "Delux" and "M800 Pro" are trademarks of their respective owners and are
> used here only to identify the compatible hardware. The protocol was determined by testing the
> device; no vendor software or code is included.

Shows the battery of a **Delux M800 Pro** (2.4 GHz receiver, USB `248a:5b2f`) on
Ubuntu 26.04 / GNOME 50 (Wayland), in two ways:

1. **Native**: the battery appears in *Settings -> Power* and GNOME's low-battery
   notifications, through UPower (type "mouse").
2. **Tray icon** (optional): percent in the top bar, with a diagnostics menu.

<p align="center">
  <img src="docs/app-screen.png" alt="m800-battery tray menu in the GNOME top bar" width="335">
</p>

> Status: written and unit-tested; the root service path (`/dev/uhid`) has been
> exercised only through a prototype. Treat everything below as a draft that needs
> human review before wider use. Review `install.sh` and `src/m800_battery/uhidd.py`
> before running anything with sudo.

## Architecture

```
mouse --2.4GHz--> receiver --USB--> /dev/hidrawN (iface 1)
                                        |  (as your user, udev "uaccess")
                          m800-battery (tray or --headless)  polls every 20 s
                                        |  one number 0..100, unix datagram
                          /run/m800-battery/m800.sock
                                        |
                          m800-batteryd (root, hardened systemd service)
                                        |  /dev/uhid: virtual HID mouse w/ Battery Strength
                          kernel power_supply -> UPower -> GNOME Settings
```

* The **only** thing ever written to the mouse is the one verified query packet
  (`src/m800_battery/device.py`, enforced by a test).
* The root service accepts **only** `<0..100>` or `<0..100> <0|1>` (percent, cable flag),
  **only** from the allowed UID (checked via `SCM_CREDENTIALS`). The virtual device declares a mouse so UPower
  classifies it as one, but only all-zero motion/button reports are ever sent.
* No value yet -> no virtual device exists. No value for 15 min -> it is removed.
  Unknown is never shown as 0% or 100%.

## What is verified and what is not

Verified on hardware (one mouse, first revision):

* Receiver exposes 3 hidraw nodes; interface 1 has vendor feature report `0x0C`.
* Query: `SET_FEATURE 0C 01 20 00 <seq> 00...` (33 bytes), then `GET_FEATURE 0C`.
* Reply byte 18 = battery percent (observed 100, mouse fully charged).
* A repeated `seq` can produce an empty reply (header+seq echoed, zero payload), so
  `seq` starts from a time-derived value and increments. An empty reply is treated
  as "unknown", never 0%.
* A virtual HID device with a Battery Strength usage becomes a UPower device;
  declaring a mouse makes UPower report type 5 (mouse). Touchpad kept working.

**Not verified** (do not rely on it):

* Reply byte 19 follows the USB-C cable: `00` unplugged -> `01` plugged (mouse at 100%)
  -> `00` unplugged again (`notes/cable_plugged.txt`, `notes/cable_unplugged.txt`).
  Confirmed in both directions. The value `2` ("full") from the web source was never
  seen: at 100% with the cable it stays `1`. The UI still hides the charging state.
* Reply byte 16 was `02`, then `01` with the cable, and stayed `01` after unplugging, so
  it is NOT tied to the cable. Its meaning is unknown (the "connection mode" guess was
  not supported by the data).
* DPI mode (read-only, passive): input report id 5 on receiver interface 2 (`hidraw`
  node with interface number 02) is sent when the DPI button is pressed (never
  periodically). Decode: byte 4 = mode slot (1-based among enabled modes), bytes 5 and 7 =
  `DPI/50 - 1`. Confirmed on two points only: `1f -> 1600` and `3f -> 3200`
  (user-reported: blue = 1600, pink = 3200). Other values are an extrapolation; one byte
  covers up to 12800 DPI, byte 6 probably holds the high bits (hypothesis). Because the
  mouse sends nothing until the first press, the DPI row says "press the DPI button to
  detect" after a start; the last seen value is kept in `~/.local/state/m800-battery/dpi.json`.
* Meaning of other reply bytes. Observations: bytes 8-11 are ASCII `M802`;
  byte 21 was seen as both `01` and `00`; bytes 24-32 are constant. DPI: unknown.
  `notes/dpi1600.txt` is a baseline at 1600 DPI for a before/after comparison.
* That GNOME 50's top bar cannot show peripheral batteries natively: checked in
  `ui/status/system.js` (it binds to UPower `DisplayDevice` only), so the top bar
  needs the tray icon or a Shell extension.
* Behaviour when the mouse is off/asleep (expected: empty reply -> "unknown").
* The GET_REPORT-based startup (device created only after the first value) is
  designed to avoid UPower skipping a device that has no data yet; the earlier
  prototype needed `systemctl restart upower`. Verify per "Verify" below.

## Requirements

* Ubuntu 26.04, GNOME Shell with the `ubuntu-appindicators` extension (default).
* `sudo apt install gir1.2-ayatanaappindicator3-0.1` (tray icon only).
* Python 3 with PyGObject (preinstalled on Ubuntu desktop).

## Install

```bash
cd ~/tmp/m800-battery-prod            # keep the repo here; user units point into it
python3 -I -m unittest discover -s tests          # sanity check, no hardware needed

sudo ./install.sh                     # root part: udev rule, uhid autoload, service
./install-user.sh --tray              # tray icon (autostart at login), OR
./install-user.sh --headless          # no tray, background feeder only
```

Use **one** of `--tray` / `--headless` (both poll the mouse). For `--tray`, start it now:

```bash
PYTHONPATH=$PWD/src python3 -m m800_battery &
```

If a previous prototype is still running, stop it first (Ctrl+C in its terminal).
If the old `uhid_battery_proto*.py` prototype is running, stop it (it uses another device).

## Known behaviour

* Tried: porting the tray to libayatana-appindicator-glib (no deprecation warning). The
  icon showed, but the Ubuntu top bar did NOT open its menu or tooltip (it exports the
  menu as GMenuModel, which the Ubuntu appindicator extension did not render). Reverted
  to the older `AyatanaAppIndicator3` (works; prints a harmless deprecation warning).
  See commit 5689754 for the glib version.
* The mouse is polled every 20 s (`INTERVAL` in `poller.py`; the vendor app polls about every
  21 s), so plugging or unplugging the cable shows up with a delay of up to ~20 s. Observed:
  after unplugging, `charging=False` reached the service at the next poll and sysfs went to
  `Discharging`. The effect of the poll rate on the mouse's battery life was not measured; the
  status query is answered by the receiver and a 1 s poll did not keep the mouse awake.
* Kernel 7.0 maps the virtual Charging bit to `/sys/class/power_supply/hid-*/status`
  (`Charging` / `Discharging`, verified). UPower may still say `fully-charged` at 100%.

## Updating

Client and service must be updated together, **service first**: a new client sends
`NN 0|1`, which an old service rejects as malformed (journal: `rejected malformed
datagram`). Order: `sudo ./install.sh` (it restarts the service), then restart the
tray/headless feeder.

## Verify

```bash
PYTHONPATH=src python3 -m m800_battery --once       # {"status":"OK","percent":...}
systemctl status m800-batteryd                      # active (running)
journalctl -u m800-batteryd -n 20 --no-pager        # "device created, battery=NN%"
upower -e | grep -i m800                            # a battery_hid_... path
upower -i "$(upower -e | grep -i m800)"             # percentage, model Delux M800 Pro
gdbus call --system --dest org.freedesktop.UPower \
  --object-path "$(upower -e | grep -i m800)" \
  --method org.freedesktop.DBus.Properties.Get org.freedesktop.UPower.Device Type
# expect (<uint32 5>,)  = mouse
```

Then open *Settings -> Power* and look for "Delux M800 Pro".

If `upower -e` does not list it although `/sys/class/power_supply/hid-*` exists with a
valid `capacity`, UPower probably skipped it at creation: `sudo systemctl restart upower`
(and please report it, the service is meant to avoid this).

## Top-bar states

Stock Adwaita symbolic icons + the number (preview: `docs/status-states.png`, regenerate with
`PYTHONPATH=src python3 tools/render_states.py`). Priority: cable > critical > low > asleep > normal.

| State | Icon | Label |
|---|---|---|
| normal | mouse | `85%` |
| charging | battery with bolt (level) | `55%` |
| charged (cable, full) | check mark | `100%` |
| asleep (status byte 21 = 0) | moon | `85%` |
| low (<= 20%) / critical (<= 10%) | half-empty battery / battery with "!" | `18%` / `8%` |
| stale data (> 10 min) | mouse | `85%?` |
| mouse not answering | mouse | `—` |
| receiver missing / no permission / error | battery "?" / warning / error | none |

## Tray menu

Top bar: battery percent only. Open menu: one block (a single multi-line item) with the battery line and the state of
the settings (DPI, polling rate, power-down time, Motion wake up; "—" = unknown), then the
controls: DPI settings…, Polling rate, Power-down time, Motion wake up, Refresh rate (how often the
receiver is polled: 5 s, 10 s, 20 s default, 1 min; a local setting, nothing is written to the mouse). Values are what the mouse
reported (DPI and polling rate on each DPI-button press) or what this app applied last. The Motion wake up switch sends the
`01 0C` flag, but no effect was observed in tests (see `notes/motion_wake_test.txt`), so what it
really controls is unknown.

## Changing DPI settings

The mouse cannot report its settings, so the app keeps `~/.config/m800-battery/profile.json`
("what was applied last", defaults on first run). Before the first Apply make the profile
match your mouse (which levels are enabled, their DPI), otherwise the defaults (all five
levels) are written.

* Tray menu -> **DPI settings…**: enable/disable the five levels (fixed LED colours: red,
  green, blue, pink, yellow) and set each DPI (multiples of 50, 50..12800), then Apply.
* CLI (dry run unless `--apply`):
  ```bash
  PYTHONPATH=src python3 -m m800_battery --show-profile
  PYTHONPATH=src python3 -m m800_battery --set-dpi 400,800,1600,3200,5000 --enable 2,3 --current 2 --apply
  ```
* The packet (`01 05`) was verified on hardware. Every write is logged to
  `~/.local/state/m800-battery/writes.log`. The active level written is taken from the last DPI
  button event, so a write should not switch the mode (the nibble's effect was only tested with
  the mode that was active).

## Polling rate

Tray menu -> **Polling rate** (125/250/500/1000 Hz), or
`PYTHONPATH=src python3 -m m800_battery --set-polling 500 --apply` (dry run without `--apply`).
Verified on hardware by measuring the report interval (`notes/polling_rate_test.txt`). The mouse
cannot report the current value, so the menu shows what was applied last. Reading the report
rate needs access to receiver interface 0 (udev rule; see Install).

## DPI in the tray

The menu row `DPI: 1600 (mode 1)` appears after the first DPI-button press. The
top bar shows only the battery. To also show the DPI next to the percentage, start the tray with
`--dpi-in-panel` (add it to the `Exec=` line of `~/.config/autostart/m800-battery.desktop`). Reading interface 2
needs the updated udev rule: rerun `sudo ./install.sh` (then replug the receiver or
reboot, `udevadm trigger` alone may not refresh the access list of an open device).

## Useful commands

```bash
ls /sys/class/power_supply/                     # hid-m800pro-battery-battery appears (name: hid-<uniq>-battery; not yet confirmed)
cat /sys/class/power_supply/hid-*/capacity
systemctl --user status m800-battery            # headless feeder
sudo systemctl restart m800-batteryd
sudo journalctl -u m800-batteryd -f             # watch accepted/rejected datagrams
ls -l /dev/hidraw*                              # the vendor node has a "+" (ACL)
getfacl /dev/hidraw3 | grep user:               # your user listed
```

## Troubleshooting

| Symptom | Likely cause / check |
|---|---|
| `--once` prints `NO_DEVICE` | receiver unplugged; `lsusb \| grep 248a` |
| `--once` prints `ERROR ... Permission` | udev rule not applied: `sudo udevadm trigger --subsystem-match=hidraw`, replug the receiver |
| `--once` prints `no valid reply` | mouse asleep/off; move it, retry |
| Service refuses to start | `M800_ALLOWED_UIDS` empty; rerun `sudo ./install.sh` from your user |
| Tray shows `--`/no number | state is "unknown" by design; open the menu -> Diagnostics |
| Nothing in Settings -> Power | see Verify; check `journalctl -u m800-batteryd`, UPower restart |
| `ImportError AyatanaAppIndicator3` | `sudo apt install gir1.2-ayatanaappindicator3-0.1` |

## Uninstall

```bash
./install-user.sh --remove
sudo ./uninstall.sh
```

## Security notes

* `install.sh` grants your user ACL access to **one** hidraw node (receiver interface 1)
  and creates a root service. Review `packaging/m800-batteryd.service` (sandboxing).
* The service never gives users `/dev/uhid`. It cannot create keyboards: the
  descriptor has no keyboard usages (covered by a test).
* Any process running as the allowed user can send a number to the socket, which only
  changes the displayed percentage.

## Development

```bash
python3 -I -m unittest discover -s tests
PYTHONPATH=src python3 -m m800_battery --once
```

Layout: `protocol.py` (pure), `discovery.py`, `device.py` (only module with ioctl),
`state.py`, `poller.py`, `notifier.py`, `tray.py`, `bridge.py` (client), `uhidd.py` (root service).

## Open items

* DPI is not decoded (see "Not verified").
* Charging state unconfirmed.
* Charging in UPower is an EXPERIMENT: the virtual device declares a Battery System /
  Charging bit; whether kernel 7.0 turns it into `status=Charging` is unverified.
  Check: plug the cable, then `cat /sys/class/power_supply/hid-*/status`.
* Optional: a GNOME Shell extension reading the UPower device for a native-looking
  top-bar item.
