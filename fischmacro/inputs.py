"""Input backends: uinput (any session, needs /dev/uinput access) and X11 XTest."""
from __future__ import annotations

import os
import time

from .keymap import EVDEV_CODES, key_code


class UinputInput:
    """Virtual keyboard + absolute pointer through /dev/uinput (works on Wayland and X11)."""

    name = "uinput"

    def __init__(self, virtual_screen):
        from evdev import AbsInfo, UInput
        from evdev import ecodes as e

        self.e = e
        self.left, self.top, self.w, self.h = virtual_screen
        self.kbd = UInput({e.EV_KEY: sorted(set(EVDEV_CODES.values()))}, name="fisch-macro-keyboard")
        self.ptr = UInput(
            {
                e.EV_KEY: [e.BTN_LEFT, e.BTN_RIGHT, e.BTN_MIDDLE],
                e.EV_ABS: [
                    (e.ABS_X, AbsInfo(0, 0, max(1, self.w - 1), 0, 0, 0)),
                    (e.ABS_Y, AbsInfo(0, 0, max(1, self.h - 1), 0, 0, 0)),
                ],
            },
            name="fisch-macro-pointer",
        )
        time.sleep(0.7)  # let the compositor pick up the new devices

    def _btn(self, down: bool):
        self.ptr.write(self.e.EV_KEY, self.e.BTN_LEFT, 1 if down else 0)
        self.ptr.syn()

    def mouse_down(self):
        self._btn(True)

    def mouse_up(self):
        self._btn(False)

    def move(self, x, y):
        self.ptr.write(self.e.EV_ABS, self.e.ABS_X, int(x - self.left))
        self.ptr.write(self.e.EV_ABS, self.e.ABS_Y, int(y - self.top))
        self.ptr.syn()

    def click(self, x, y):
        self.move(x, y)
        time.sleep(0.03)
        self.mouse_down()
        time.sleep(0.03)
        self.mouse_up()

    def key_tap(self, name, hold=0.03):
        code = key_code(name)
        self.kbd.write(self.e.EV_KEY, code, 1)
        self.kbd.syn()
        time.sleep(hold)
        self.kbd.write(self.e.EV_KEY, code, 0)
        self.kbd.syn()

    def close(self):
        for dev in (getattr(self, "ptr", None), getattr(self, "kbd", None)):
            try:
                dev.close()
            except Exception:
                pass


class X11Input:
    """XTest fake input. Works on X11 sessions and for XWayland windows."""

    name = "x11"

    def __init__(self):
        from Xlib import X, display
        from Xlib.ext import xtest

        self.X = X
        self.xtest = xtest
        self.d = display.Display()
        if not self.d.has_extension("XTEST"):
            raise RuntimeError("X server has no XTEST extension")

    def _fake(self, ev, detail=0, **kw):
        self.xtest.fake_input(self.d, ev, detail, **kw)
        self.d.sync()

    def mouse_down(self):
        self._fake(self.X.ButtonPress, 1)

    def mouse_up(self):
        self._fake(self.X.ButtonRelease, 1)

    def move(self, x, y):
        self._fake(self.X.MotionNotify, x=int(x), y=int(y))

    def click(self, x, y):
        self.move(x, y)
        time.sleep(0.03)
        self.mouse_down()
        time.sleep(0.03)
        self.mouse_up()

    def key_tap(self, name, hold=0.03):
        kc = key_code(name) + 8  # evdev -> X keycode
        self._fake(self.X.KeyPress, kc)
        time.sleep(hold)
        self._fake(self.X.KeyRelease, kc)

    def close(self):
        try:
            self.d.close()
        except Exception:
            pass


def uinput_available() -> tuple[bool, str]:
    if not os.path.exists("/dev/uinput"):
        return False, "/dev/uinput does not exist (sudo modprobe uinput)"
    if not os.access("/dev/uinput", os.W_OK):
        return False, "no write access to /dev/uinput (re-run the installer with --with-uinput, then log out/in)"
    try:
        import evdev  # noqa: F401
    except ImportError:
        return False, "python 'evdev' module not installed"
    return True, "ok"


def open_input(kind: str, virtual_screen):
    wayland = os.environ.get("XDG_SESSION_TYPE") == "wayland" or (
        os.environ.get("WAYLAND_DISPLAY") and os.environ.get("XDG_SESSION_TYPE") != "x11"
    )
    order = {"uinput": ["uinput"], "x11": ["x11"]}.get(
        kind, ["uinput", "x11"] if wayland else ["x11", "uinput"]
    )
    errors = []
    for k in order:
        if k == "uinput":
            ok, why = uinput_available()
            if not ok:
                errors.append(f"uinput: {why}")
                continue
            try:
                return UinputInput(virtual_screen)
            except Exception as ex:
                errors.append(f"uinput: {ex}")
        else:
            if not os.environ.get("DISPLAY"):
                errors.append("x11: no DISPLAY")
                continue
            try:
                inp = X11Input()
                if wayland:
                    print("  note: using X11 input on a Wayland session - this only reaches "
                          "XWayland windows. Set up uinput if Roblox ignores the input.")
                return inp
            except Exception as ex:
                errors.append(f"x11: {ex}")
    raise RuntimeError("No input backend available (" + "; ".join(errors) + ")")
