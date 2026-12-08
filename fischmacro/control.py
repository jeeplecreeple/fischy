"""Pause/stop state shared between hotkeys, signals, the control file and the macro."""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path


def control_path() -> Path:
    base = os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/fisch-macro-{os.getuid()}"
    Path(base).mkdir(parents=True, exist_ok=True)
    return Path(base) / "fisch-macro.ctl"


def send_command(cmd: str) -> None:
    control_path().write_text(cmd + "\n")


class Control:
    def __init__(self, path: Path | None = None):
        self.path = path or control_path()
        self._lock = threading.Lock()
        self.paused = False
        self.stop = False
        self._next_poll = 0.0
        self.clear()

    def clear(self):
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass

    def toggle_pause(self):
        with self._lock:
            self.paused = not self.paused

    def request_stop(self):
        with self._lock:
            self.stop = True

    def poll(self):
        now = time.monotonic()
        if now < self._next_poll:
            return
        self._next_poll = now + 0.2
        try:
            cmd = self.path.read_text().strip().lower()
        except (FileNotFoundError, OSError):
            return
        self.clear()
        with self._lock:
            if cmd == "stop":
                self.stop = True
            elif cmd == "pause":
                self.paused = True
            elif cmd == "resume":
                self.paused = False
            elif cmd == "toggle":
                self.paused = not self.paused
