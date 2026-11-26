#!/bin/bash
# Removes everything install.sh added. Safe to run twice.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "run with sudo" >&2; exit 1; }
systemctl disable --now m800-batteryd.service 2>/dev/null || true
rm -f /etc/systemd/system/m800-batteryd.service /etc/modules-load.d/m800-battery.conf \
      /etc/udev/rules.d/70-delux-m800.rules
rm -rf /usr/local/lib/m800-battery
systemctl daemon-reload
udevadm control --reload
udevadm trigger --subsystem-match=hidraw
echo "removed. (uhid module stays loaded until reboot; harmless)"
