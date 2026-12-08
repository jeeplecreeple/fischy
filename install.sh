#!/usr/bin/env bash
# fisch-macro installer.
#
# One line, nothing to download first:
#   curl -fsSL https://raw.githubusercontent.com/jeeplecreeple/fischy/main/install.sh | bash
# or from a checkout:
#   ./install.sh [--with-uinput | --no-uinput]
#
# Run it again any time to update.
set -euo pipefail

REPO_ARCHIVE="${FISCH_MACRO_SOURCE:-https://github.com/jeeplecreeple/fischy/archive/refs/heads/${FISCH_MACRO_BRANCH:-main}.tar.gz}"
# When piped from curl there is no source folder: install straight from GitHub instead.
SRC_DIR=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "$(dirname "${BASH_SOURCE[0]}")/pyproject.toml" ]; then
  SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi
# Questions are read from the terminal, so they still work under `curl | bash`.
TTY=""
if [ -t 0 ]; then TTY=/dev/stdin; elif (exec </dev/tty) 2>/dev/null; then TTY=/dev/tty; fi
APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/fisch-macro"
BIN_DIR="$HOME/.local/bin"
PY="${PYTHON:-python3}"
UINPUT_CHOICE="ask"
for a in "$@"; do
  case "$a" in
    --with-uinput) UINPUT_CHOICE="yes" ;;
    --no-uinput)   UINPUT_CHOICE="no" ;;
    -h|--help) echo "Usage: install.sh [--with-uinput|--no-uinput]"; exit 0 ;;
    *) echo "Unknown option: $a"; exit 1 ;;
  esac
done

bold() { printf '\033[1m%s\033[0m\n' "$*"; }
warn() { printf '\033[33m! %s\033[0m\n' "$*"; }
die()  { printf '\033[31mx %s\033[0m\n' "$*"; exit 1; }

distro_hint() {
  if command -v apt >/dev/null; then echo "sudo apt install $1"
  elif command -v dnf >/dev/null; then echo "sudo dnf install $2"
  elif command -v pacman >/dev/null; then echo "sudo pacman -S --needed $3"
  elif command -v zypper >/dev/null; then echo "sudo zypper install $2"
  else echo "install: $1"; fi
}

bold "== fisch-macro installer =="

command -v "$PY" >/dev/null || die "python3 not found. $(distro_hint python3 python3 python)"
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)' \
  || die "Python 3.10+ required (found $("$PY" -V 2>&1))"
"$PY" -c 'import venv, ensurepip' 2>/dev/null \
  || die "Python venv support missing. $(distro_hint python3-venv python3 python)"

mkdir -p "$APP_DIR"
if [ -x "$APP_DIR/venv/bin/pip" ]; then
  bold "-> Updating the existing install in $APP_DIR/venv"
else
  bold "-> Creating virtualenv in $APP_DIR/venv"
  "$PY" -m venv "$APP_DIR/venv"
fi
VPIP="$APP_DIR/venv/bin/pip"
"$VPIP" install --quiet --upgrade pip wheel

if [ -n "$SRC_DIR" ]; then
  bold "-> Installing fisch-macro from $SRC_DIR"
  PKG="$SRC_DIR"
else
  bold "-> Downloading and installing fisch-macro from GitHub"
  PKG="$REPO_ARCHIVE"
fi
# Reinstall the package itself even if the version number didn't change, then its dependencies.
"$VPIP" install --quiet --force-reinstall --no-deps "$PKG"
"$VPIP" install --quiet "$PKG"

bold "-> Installing evdev (for Wayland input + hotkeys)"
if ! "$VPIP" install --quiet "evdev>=1.6"; then
  warn "evdev failed to build. Wayland/uinput input and evdev hotkeys won't work until you install"
  warn "a compiler + headers and re-run this script:"
  warn "  $(distro_hint 'gcc python3-dev linux-libc-dev' 'gcc python3-devel kernel-headers' 'base-devel linux-api-headers')"
fi

if [ "${XDG_SESSION_TYPE:-}" = wayland ]; then
  PORTAL="$("$APP_DIR/venv/bin/python" -c 'from fischmacro.portal import status; print(status())' 2>/dev/null || true)"
  case "$PORTAL" in
    OK*) ;;
    *) warn "Screen capture on GNOME/KDE Wayland uses screen sharing, which isn't ready yet:"
       warn "  $PORTAL" ;;
  esac
fi

mkdir -p "$BIN_DIR"
ln -sf "$APP_DIR/venv/bin/fisch-macro" "$BIN_DIR/fisch-macro"
ln -sf "$APP_DIR/venv/bin/fischy" "$BIN_DIR/fischy"
bold "-> Installed commands: fischy (the app) and fisch-macro"

# --- app launcher ------------------------------------------------------------
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
ICON_SRC="$("$APP_DIR/venv/bin/python" -c 'from fischmacro.gui import theme; print(theme.LOGO)' 2>/dev/null || true)"
if [ -n "$ICON_SRC" ] && [ -f "$ICON_SRC" ]; then
  mkdir -p "$DATA_HOME/icons/hicolor/scalable/apps" "$DATA_HOME/applications"
  cp "$ICON_SRC" "$DATA_HOME/icons/hicolor/scalable/apps/fischy.svg"
  cat > "$DATA_HOME/applications/fischy.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Fischy
GenericName=Fisch auto-fisher
Comment=Floating menu for the Fisch macro. Press F6 to show or hide it.
Exec=$APP_DIR/venv/bin/fischy
Icon=fischy
Terminal=false
Categories=Game;Utility;
StartupWMClass=fischy
DESKTOP
  command -v update-desktop-database >/dev/null && update-desktop-database "$DATA_HOME/applications" 2>/dev/null || true
  bold "-> Added Fischy to your app menu"
fi

# Qt's X11 plugin needs libxcb-cursor on some distros.
if command -v ldconfig >/dev/null && ! ldconfig -p 2>/dev/null | grep -q libxcb-cursor; then
  warn "The app may need libxcb-cursor: $(distro_hint libxcb-cursor0 xcb-util-cursor xcb-util-cursor)"
fi
case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) warn "$BIN_DIR is not on your PATH. Add this to ~/.bashrc or ~/.zshrc:"
     warn "  export PATH=\"\$HOME/.local/bin:\$PATH\"" ;;
esac

# --- optional uinput permissions ---------------------------------------------
setup_uinput() {
  bold "-> Setting up /dev/uinput access (needs sudo)"
  echo 'KERNEL=="uinput", GROUP="input", MODE="0660", OPTIONS+="static_node=uinput"' \
    | sudo tee /etc/udev/rules.d/60-fisch-macro-uinput.rules >/dev/null
  echo uinput | sudo tee /etc/modules-load.d/fisch-macro-uinput.conf >/dev/null
  sudo modprobe uinput || true
  sudo udevadm control --reload-rules
  sudo udevadm trigger --name-match=uinput 2>/dev/null || sudo udevadm trigger
  sudo usermod -aG input "$USER"
  warn "Added $USER to the 'input' group. LOG OUT AND BACK IN (or reboot) for it to apply."
}

NEED_UINPUT=0
if [ "${XDG_SESSION_TYPE:-}" = "wayland" ]; then NEED_UINPUT=1; fi
if [ -w /dev/uinput ] && id -nG | grep -qw input; then
  bold "-> uinput access already OK"
elif [ "$UINPUT_CHOICE" = "yes" ]; then
  setup_uinput
elif [ "$UINPUT_CHOICE" = "ask" ] && [ -n "$TTY" ]; then
  echo
  if [ "$NEED_UINPUT" = 1 ]; then
    echo "You're on Wayland: the macro needs /dev/uinput to send mouse/keyboard input to Roblox."
  else
    echo "Optional on X11: uinput gives an input path that also works on Wayland, plus global hotkeys."
  fi
  echo "This adds a udev rule and puts you in the 'input' group. Note: programs in that group"
  echo "can read keyboard events, so only do this on a machine you trust."
  read -r -p "Set up uinput now? [y/N] " ans <"$TTY" || ans=""
  case "$ans" in [yY]*) setup_uinput ;; *) echo "Skipped. Re-run with --with-uinput later." ;; esac
fi

if ! command -v tesseract >/dev/null; then
  echo
  warn "Optional: the quest stop (stop on a specific fish) needs Tesseract OCR:"
  warn "  $(distro_hint tesseract-ocr tesseract 'tesseract tesseract-data-eng')"
fi

echo
bold "Done! Next steps:"
echo "  Open Fischy from your app menu (or run: fischy)."
echo "  F6 shows or hides its menu, F7 pauses, F8 stops."
echo "  First time: Settings > Calibrate, with the reel minigame on screen."
echo "Update later from More > Update in the app."
echo "In-game settings: https://github.com/jeeplecreeple/fischy#in-game-setup-fisch"
