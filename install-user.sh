#!/bin/bash
# Installs the USER part (no sudo). Choose ONE way to poll the mouse:
#   ./install-user.sh --headless   background feeder, no tray icon (default)
#   ./install-user.sh --tray       tray icon, autostarted at login
#   ./install-user.sh --remove     remove both
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
MODE="${1:---headless}"
UNIT_DIR="$HOME/.config/systemd/user"
AUTOSTART="$HOME/.config/autostart/m800-battery.desktop"
remove() {
  systemctl --user disable --now m800-battery.service 2>/dev/null || true
  rm -f "$UNIT_DIR/m800-battery.service" "$AUTOSTART"
  systemctl --user daemon-reload
}
case "$MODE" in
  --remove) remove; echo removed; exit 0 ;;
  --headless)
    remove
    mkdir -p "$UNIT_DIR"
    cat > "$UNIT_DIR/m800-battery.service" <<UNIT
[Unit]
Description=Delux M800 Pro battery feeder

[Service]
Environment=PYTHONPATH=$HERE/src
ExecStart=/usr/bin/python3 -m m800_battery --headless
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
UNIT
    systemctl --user daemon-reload
    systemctl --user enable --now m800-battery.service
    echo "headless feeder running" ;;
  --tray)
    remove
    mkdir -p "$(dirname "$AUTOSTART")"
    cat > "$AUTOSTART" <<DESK
[Desktop Entry]
Type=Application
Name=Delux M800 Pro battery
Exec=env PYTHONPATH=$HERE/src /usr/bin/python3 -m m800_battery --dpi-in-panel
X-GNOME-Autostart-enabled=true
DESK
    echo "tray autostart installed (starts at next login). Start now with:"
    echo "  PYTHONPATH=$HERE/src python3 -m m800_battery &" ;;
  *) echo "usage: $0 [--headless|--tray|--remove]" >&2; exit 1 ;;
esac
