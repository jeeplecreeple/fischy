#!/usr/bin/env bash
# Remove fisch-macro. Also works piped:
#   curl -fsSL https://raw.githubusercontent.com/jeeplecreeple/fischy/main/uninstall.sh | bash
set -euo pipefail
TTY=""
if [ -t 0 ]; then TTY=/dev/stdin; elif (exec </dev/tty) 2>/dev/null; then TTY=/dev/tty; fi
APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/fisch-macro"
CFG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/fisch-macro"

rm -f "$HOME/.local/bin/fisch-macro" "$HOME/.local/bin/fischy"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
rm -f "$DATA_HOME/applications/fischy.desktop" "$DATA_HOME/icons/hicolor/scalable/apps/fischy.svg"
rm -rf "$APP_DIR"
echo "Removed program files."

if [ -n "$TTY" ]; then
  read -r -p "Delete your config in $CFG_DIR too? [y/N] " a <"$TTY" || a=""
  case "$a" in [yY]*) rm -rf "$CFG_DIR"; echo "Config removed." ;; esac
  if [ -e /etc/udev/rules.d/60-fisch-macro-uinput.rules ]; then
    read -r -p "Remove the uinput udev rule (needs sudo)? [y/N] " a <"$TTY" || a=""
    case "$a" in [yY]*)
      sudo rm -f /etc/udev/rules.d/60-fisch-macro-uinput.rules /etc/modules-load.d/fisch-macro-uinput.conf
      sudo udevadm control --reload-rules
      echo "Rule removed. To leave the input group: sudo gpasswd -d $USER input" ;;
    esac
  fi
fi
echo "Uninstalled."
