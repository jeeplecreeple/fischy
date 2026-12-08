"""Screen capture backends. All return BGR numpy arrays (OpenCV order)."""
from __future__ import annotations

import os
import shutil
import subprocess

import numpy as np


MSS_BACKENDS = ("xshmgetimage", "xgetimage", "xlib")


def _new_mss(backend: str | None):
    """An mss instance, on the given Linux backend when this mss version supports choosing one."""
    import mss

    factory = getattr(mss, "MSS", None)  # mss >= 10.2
    if factory is None:
        return mss.mss()
    if backend:
        return factory(backend=backend)
    return factory()


class MssCapture:
    """X11 / XWayland capture via mss (fast, ~2 ms for a small region).

    mss 10.2 switched Linux to a new shared-memory (XShm) backend by default. Where that
    gives black frames, `backend="auto"` falls back to the older, slower ways of grabbing.
    """

    name = "mss"

    def __init__(self, monitor_index: int = 1, backend: str = "auto"):
        import mss

        order = [None] if not hasattr(mss, "MSS") else (
            list(MSS_BACKENDS) if backend in ("auto", "", None) else [backend])
        errors = []
        self._sct = None
        for b in order:
            try:
                sct = _new_mss(b)
            except Exception as e:
                errors.append(f"{b or 'default'}: {e}")
                continue
            try:
                self._setup(sct, monitor_index)
                frame = self._grab_with(sct, self.monitor)
            except Exception as e:
                errors.append(f"{b or 'default'}: {e}")
                sct.close()
                continue
            if self._sct is not None and looks_black(frame):
                sct.close()  # already holding a working one; this one is no better
                continue
            if self._sct is not None:
                self._sct.close()
            self._sct, self.backend = sct, b or "default"
            if not looks_black(frame):
                break  # first backend that shows a real picture wins
        if self._sct is None:
            raise RuntimeError("; ".join(errors) or "mss could not open the display")
        self._setup(self._sct, monitor_index)
        self.name = f"mss ({self.backend})" if self.backend != "default" else "mss"

    def _setup(self, sct, monitor_index):
        mons = sct.monitors
        if monitor_index >= len(mons):
            monitor_index = 1
        m = mons[monitor_index]
        v = mons[0]
        self.monitor = (m["left"], m["top"], m["width"], m["height"])
        self.virtual = (v["left"], v["top"], v["width"], v["height"])

    @staticmethod
    def _grab_with(sct, region) -> np.ndarray:
        x, y, w, h = region
        shot = sct.grab({"left": int(x), "top": int(y), "width": int(w), "height": int(h)})
        # Copy: with the shared-memory backend the buffer can be reused by the next grab.
        return np.array(shot, dtype=np.uint8)[:, :, :3].copy()

    def grab(self, region) -> np.ndarray:
        return self._grab_with(self._sct, region)

    def grab_monitor(self) -> np.ndarray:
        return self.grab(self.monitor)

    def close(self):
        try:
            self._sct.close()
        except Exception:
            pass


class GrimCapture:
    """wlroots Wayland (Sway, Hyprland, river...) capture via the `grim` tool.

    Slower than mss (tens of ms per frame) but works for native Wayland windows.
    """

    name = "grim"

    def __init__(self, monitor_index: int = 1):
        if not shutil.which("grim"):
            raise RuntimeError("grim is not installed")
        full = self._run([])
        h, w = full.shape[:2]
        self.monitor = (0, 0, w, h)
        self.virtual = (0, 0, w, h)

    @staticmethod
    def _run(extra) -> np.ndarray:
        import cv2

        out = subprocess.run(
            ["grim", "-s", "1", "-t", "ppm", *extra, "-"],
            check=True, capture_output=True, timeout=5,
        ).stdout
        img = cv2.imdecode(np.frombuffer(out, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise RuntimeError("grim returned an unreadable image")
        return img

    def grab(self, region) -> np.ndarray:
        x, y, w, h = (int(v) for v in region)
        return self._run(["-g", f"{x},{y} {w}x{h}"])

    def grab_monitor(self) -> np.ndarray:
        return self._run([])

    def close(self):
        pass


def looks_black(img: np.ndarray) -> bool:
    return img.size == 0 or float(img.mean()) < 2.0


KINDS = ("auto", "mss", "grim", "portal")


def _portal(monitor_index):
    from .portal import PortalCapture

    return PortalCapture(monitor_index)


def open_capture(kind: str = "auto", monitor_index: int = 1, mss_backend: str = "auto"):
    """Open a capture backend. `auto` tries mss, then grim, then the screen-sharing portal (Wayland),
    and keeps the first that shows a real picture. If all of them only see black, the first that
    opened is returned anyway, so the caller can warn about it."""
    makers = {
        "mss": lambda: MssCapture(monitor_index, mss_backend),
        "grim": lambda: GrimCapture(monitor_index),
        "portal": lambda: _portal(monitor_index),
    }
    if kind != "auto":
        if kind not in makers:
            raise RuntimeError(f"unknown capture backend {kind!r}")
        try:
            return makers[kind]()
        except Exception as e:
            raise RuntimeError(f"{kind} capture failed: {e}") from e

    order = ["mss"]
    if shutil.which("grim"):
        order.append("grim")
    if os.environ.get("WAYLAND_DISPLAY") or os.environ.get("XDG_SESSION_TYPE") == "wayland":
        order.append("portal")
    errors, black = [], None
    for name in order:
        try:
            cap = makers[name]()
            ok = not looks_black(cap.grab_monitor())
        except Exception as e:
            errors.append(f"{name}: {e}")
            continue
        if ok:
            if black is not None:
                black.close()
            return cap
        errors.append(f"{name}: only black")
        if black is None:
            black = cap
        else:
            cap.close()
    if black is not None:
        return black
    hint = ""
    if os.environ.get("XDG_SESSION_TYPE") == "wayland":
        hint = " On GNOME or KDE Wayland, the screen-sharing portal is needed; see `fisch-macro doctor`."
    raise RuntimeError("No screen capture backend works (" + "; ".join(errors) + ")." + hint)
