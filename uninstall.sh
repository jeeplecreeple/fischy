#!/usr/bin/env bash
set -euo pipefail
APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/fisch-macro"
CFG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/fisch-macro"

rm -f "$HOME/.local/bin/fisch-macro"
rm -rf "$APP_DIR"
echo "Removed program files."

if [ -t 0 ]; then
  read -r -p "Delete your config in $CFG_DIR too? [y/N] " a
  case "$a" in [yY]*) rm -rf "$CFG_DIR"; echo "Config removed." ;; esac
  if [ -e /etc/udev/rules.d/60-fisch-macro-uinput.rules ]; then
    read -r -p "Remove the uinput udev rule (needs sudo)? [y/N] " a
    case "$a" in [yY]*)
      sudo rm -f /etc/udev/rules.d/60-fisch-macro-uinput.rules /etc/modules-load.d/fisch-macro-uinput.conf
      sudo udevadm control --reload-rules
      echo "Rule removed. To leave the input group: sudo gpasswd -d $USER input" ;;
    esac
  fi
fi
echo "Uninstalled."
