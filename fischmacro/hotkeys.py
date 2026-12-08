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
        self._threads = []
        self._last = {}
        self.backend = None

    def _codes(self) -> set[int]:
        return {self.pause_code, self.stop_code, *self.extra}

    def _fire(self, code):
        # Several backends can see the same press: act on it once.
        now = time.monotonic()
        if now - self._last.get(code, 0.0) < 0.3:
            return
        self._last[code] = now
        if code in self.extra:
            self.extra[code]()
        elif code == self.pause_code:
            self.on_pause()
        elif code == self.stop_code:
            self.on_stop()

    # evdev ---------------------------------------------------------------
    def _open_keyboards(self, evdev, ecodes, skip: set) -> tuple[list, bool]:
        """Open input devices that have our keys. Returns (devices, could_open_any)."""
        found, any_ok = [], False
        for path in evdev.list_devices():
            if path in skip:
                continue
            try:
                d = evdev.InputDevice(path)
            except OSError:
                continue
            any_ok = True
            keys = d.capabilities().get(ecodes.EV_KEY, [])
            if d.name.startswith("fisch-macro") or not (self._codes() & set(keys)):
                d.close()
                continue
            found.append(d)
        return found, any_ok

    def _start_evdev(self) -> bool:
        try:
            import evdev
            from evdev import ecodes
        except ImportError:
            return False
        devices, any_ok = self._open_keyboards(evdev, ecodes, set())
        if not any_ok:
            return False  # no permission to read /dev/input (not in the 'input' group yet)

        def loop():
            import select

            devs = list(devices)
            next_scan = time.monotonic() + 2
            while self._running:
                # Keyboards that reconnect (wireless, Bluetooth, after sleep) come back as new
                # devices: look for them every couple of seconds instead of only at start.
                if time.monotonic() >= next_scan:
                    next_scan = time.monotonic() + 2
                    new, _ = self._open_keyboards(evdev, ecodes, {d.path for d in devs})
                    devs.extend(new)
                if not devs:
                    time.sleep(0.3)
                    continue
                try:
                    r, _, _ = select.select(devs, [], [], 0.3)
                except (OSError, ValueError):
                    for d in list(devs):
                        try:
                            d.fd  # noqa: B018
                        except Exception:
                            devs.remove(d)
                    continue
                for d in r:
                    try:
                        for ev in d.read():
                            if ev.type == ecodes.EV_KEY and ev.value == 1:
                                self._fire(ev.code)
                    except OSError:
                        devs.remove(d)
                        try:
                            d.close()
                        except Exception:
                            pass
            for d in devs:
                d.close()

        self._running = True
        self._thread = threading.Thread(target=loop, daemon=True)
        self._thread.start()
        self.backend = f"evdev ({len(devices)} keyboard device(s), watching for more)"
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
        """Start every backend that works. evdev sees keys whatever window has focus; the X11 grab
        only while an X11/XWayland window has focus, so it is a fallback."""
        names = []
        if self._start_evdev():
            names.append(self.backend)
            self._threads.append(self._thread)
        if self._start_x11():
            names.append(self.backend)
            self._threads.append(self._thread)
        self.backend = " + ".join(names) or None
        return bool(names)

    @property
    def everywhere(self) -> bool:
        """True if the keys work whichever window has focus (evdev)."""
        return bool(self.backend and "evdev" in self.backend)

    def stop(self):
        self._running = False
