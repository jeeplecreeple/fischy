"""Screen capture backends. All return BGR numpy arrays (OpenCV order)."""
from __future__ import annotations

import os
import shutil
import subprocess

import numpy as np


class MssCapture:
    """X11 / XWayland capture via mss (fast, ~2 ms for a small region)."""

    name = "mss"

    def __init__(self, monitor_index: int = 1):
        import mss

        self._sct = mss.mss()
        mons = self._sct.monitors
        if monitor_index >= len(mons):
            monitor_index = 1
        m = mons[monitor_index]
        v = mons[0]
        self.monitor = (m["left"], m["top"], m["width"], m["height"])
        self.virtual = (v["left"], v["top"], v["width"], v["height"])

    def grab(self, region) -> np.ndarray:
        x, y, w, h = region
        shot = self._sct.grab({"left": int(x), "top": int(y), "width": int(w), "height": int(h)})
        return np.asarray(shot)[:, :, :3]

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


def open_capture(kind: str = "auto", monitor_index: int = 1):
    errors = []
    if kind in ("auto", "mss"):
        try:
            cap = MssCapture(monitor_index)
            if kind == "auto" and looks_black(cap.grab_monitor()) and shutil.which("grim"):
                cap.close()
                return GrimCapture(monitor_index)
            return cap
        except Exception as e:  # no X display etc.
            if kind == "mss":
                raise RuntimeError(f"mss capture failed: {e}") from e
            errors.append(f"mss: {e}")
    if kind in ("auto", "grim"):
        try:
            return GrimCapture(monitor_index)
        except Exception as e:
            if kind == "grim":
                raise RuntimeError(f"grim capture failed: {e}") from e
            errors.append(f"grim: {e}")
    hint = ""
    if os.environ.get("XDG_SESSION_TYPE") == "wayland":
        hint = (" On Wayland, run Sober through XWayland (see README) so mss can see it,"
                " or install grim if you use a wlroots compositor.")
    raise RuntimeError("No screen capture backend works (" + "; ".join(errors) + ")." + hint)
