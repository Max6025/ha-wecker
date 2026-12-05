#!/bin/bash
# Gibt den seriellen Anschluss des Raspberry Pi Pico (USB-Kennung 2e8a) frei,
# so wie es 99-esp32-serial.rules schon fuer die ESP32-Boards tut. Einmal noetig.
[ "$(id -u)" = 0 ] || exec sudo "$0" "$@"
set -e
cat > /etc/udev/rules.d/99-pico-serial.rules <<'REGEL'
# Raspberry Pi Pico: serieller Anschluss und USB-Zugriff (picotool) ohne Gruppenwechsel
SUBSYSTEM=="tty", ATTRS{idVendor}=="2e8a", MODE="0666"
SUBSYSTEM=="usb", ATTRS{idVendor}=="2e8a", MODE="0666"
REGEL
udevadm control --reload-rules
udevadm trigger --subsystem-match=tty --action=change
udevadm trigger --subsystem-match=usb --attr-match=idVendor=2e8a --action=change
sleep 1
ls -l /dev/ttyACM* 2>/dev/null || echo "kein Pico am USB"
