#!/bin/bash
# Installs the ROOT part: udev rule, uhid module autoload, m800-batteryd service.
# Usage: sudo ./install.sh        (run from a normal user's sudo, not a root shell)
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "run with sudo" >&2; exit 1; }
USER_NAME="${SUDO_USER:-}"
[ -n "$USER_NAME" ] && [ "$USER_NAME" != root ] || { echo "run via sudo from your own user" >&2; exit 1; }
UID_NUM="$(id -u "$USER_NAME")"
HERE="$(cd "$(dirname "$0")" && pwd)"

install -d -m 0755 -o root -g root /usr/local/lib/m800-battery
install -m 0755 -o root -g root "$HERE/src/m800_battery/uhidd.py" /usr/local/lib/m800-battery/m800-uhidd.py
sed "s/__UID__/${UID_NUM}/" "$HERE/packaging/m800-batteryd.service" > /etc/systemd/system/m800-batteryd.service
chmod 0644 /etc/systemd/system/m800-batteryd.service
install -m 0644 "$HERE/packaging/m800-battery-modules.conf" /etc/modules-load.d/m800-battery.conf
install -m 0644 "$HERE/packaging/70-delux-m800.rules" /etc/udev/rules.d/70-delux-m800.rules

modprobe uhid
udevadm control --reload
udevadm trigger --subsystem-match=hidraw
systemctl daemon-reload
systemctl enable m800-batteryd.service
systemctl restart m800-batteryd.service   # restart: "enable --now" would keep an old process running
echo "installed for user $USER_NAME (uid $UID_NUM)."
echo "next (as your user): ./install-user.sh   then see README.md 'Verify'"
