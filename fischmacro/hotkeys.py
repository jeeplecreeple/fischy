"""Global hotkeys: evdev (any session, needs 'input' group) or X11 key grabs."""
from __future__ import annotations

import os
import threading
import time

from .keymap import key_code


class Hotkeys:
    def __init__(self, pause_key: str, stop_key: str, on_pause, on_stop, extra: dict | None = None):
        """`extra` maps more key names to callbacks, e.g. {"F6": toggle_menu}."""
        self.pause_code = key_code(pause_key)
        self.stop_code = key_code(stop_key)
        self.on_pause = on_pause
        self.on_stop = on_stop
        self.extra = {key_code(k): cb for k, cb in (extra or {}).items()}
        self._running = False
        self._thread = None
        self.backend = None

    def _codes(self) -> set[int]:
        return {self.pause_code, self.stop_code, *self.extra}

    def _fire(self, code):
        if code in self.extra:
            self.extra[code]()
        elif code == self.pause_code:
            self.on_pause()
        elif code == self.stop_code:
            self.on_stop()

    # evdev ---------------------------------------------------------------
    def _start_evdev(self) -> bool:
        try:
            import evdev
            from evdev import ecodes
        except ImportError:
            return False
        devices = []
        for path in evdev.list_devices():
            try:
                d = evdev.InputDevice(path)
            except OSError:
                continue
            keys = d.capabilities().get(ecodes.EV_KEY, [])
            if d.name.startswith("fisch-macro") or not (self._codes() & set(keys)):
                d.close()
                continue
            devices.append(d)
        if not devices:
            return False

        def loop():
            import select

            devs = list(devices)
            while self._running and devs:
                try:
                    r, _, _ = select.select(devs, [], [], 0.3)
                except (OSError, ValueError):
                    break
                for d in r:
                    try:
                        for ev in d.read():
                            if ev.type == ecodes.EV_KEY and ev.value == 1:
                                self._fire(ev.code)
                    except OSError:
                        devs.remove(d)
            for d in devs:
                d.close()

        self._running = True
        self._thread = threading.Thread(target=loop, daemon=True)
        self._thread.start()
        self.backend = f"evdev ({len(devices)} keyboard device(s))"
        return True

    # X11 -----------------------------------------------------------------
    def _start_x11(self) -> bool:
        if not os.environ.get("DISPLAY"):
            return False
        try:
            from Xlib import X, display, error
        except ImportError:
            return False
        try:
            d = display.Display()
            root = d.screen().root
            catch = error.CatchError(error.BadAccess)
            codes = {c + 8: c for c in self._codes()}
            for kc in codes:
                for mod in (0, X.Mod2Mask, X.LockMask, X.Mod2Mask | X.LockMask):
                    root.grab_key(kc, mod, True, X.GrabModeAsync, X.GrabModeAsync, onerror=catch)
            d.sync()
            if catch.get_error():
                d.close()
                return False
        except Exception:
            return False

        def loop():
            while self._running:
                while d.pending_events():
                    ev = d.next_event()
                    if ev.type == X.KeyPress and ev.detail in codes:
                        self._fire(codes[ev.detail])
                time.sleep(0.05)
            d.close()

        self._running = True
        self._thread = threading.Thread(target=loop, daemon=True)
        self._thread.start()
        self.backend = "X11 key grab"
        return True

    def start(self) -> bool:
        return self._start_evdev() or self._start_x11()

    def stop(self):
        self._running = False
