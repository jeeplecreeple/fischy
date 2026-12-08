"""Runs the macro in a background thread and reports back to the GUI with Qt signals."""
from __future__ import annotations

import copy
import threading

from PySide6.QtCore import QObject, Signal

from ..control import Control


class Engine(QObject):
    log = Signal(str)
    started = Signal()
    finished = Signal(str)  # reason
    failed = Signal(str)  # could not start (no capture / input backend...)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.macro = None
        self.control: Control | None = None
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def paused(self) -> bool:
        return bool(self.control and self.control.paused)

    def start(self, cfg: dict, *, open_backends=None, macro_factory=None):
        """Start fishing with a copy of `cfg`. `open_backends`/`macro_factory` are for tests."""
        if self.running:
            return
        cfg = copy.deepcopy(cfg)
        self.control = Control()
        self._thread = threading.Thread(target=self._run, args=(cfg, open_backends, macro_factory),
                                        daemon=True)
        self._thread.start()

    def _run(self, cfg, open_backends, macro_factory):
        from ..macro import Macro

        cap = inp = None
        try:
            if open_backends:
                cap, inp = open_backends(cfg)
            else:
                from ..capture import open_capture
                from ..inputs import open_input

                cap = open_capture(cfg["backend"]["capture"], int(cfg["backend"]["monitor"]),
                                   cfg["backend"].get("mss_backend", "auto"))
                inp = open_input(cfg["backend"]["input"], cap.virtual)
        except Exception as e:
            self.failed.emit(str(e))
            self._close(cap, inp)
            return
        self.log.emit(f"Capture: {cap.name}   Input: {inp.name}")
        try:
            from ..capture import looks_black

            if looks_black(cap.grab_monitor()):
                self.log.emit("Warning: the screen capture is black. Run More → Check setup and "
                              "try backend.mss_backend = \"xgetimage\" in the config.")
        except Exception as e:
            self.log.emit(f"Warning: test screen grab failed: {e}")
        try:
            factory = macro_factory or Macro
            self.macro = factory(cfg, cap, inp, self.control, self.log.emit)
            self.started.emit()
            reason = self.macro.run()
        except Exception as e:  # never let a crash leave the mouse held down
            reason = f"error: {e}"
            self.log.emit(reason)
        finally:
            try:
                inp.mouse_up()
            except Exception:
                pass
            self._close(cap, inp)
        self.finished.emit(reason)

    @staticmethod
    def _close(cap, inp):
        for obj in (inp, cap):
            try:
                if obj is not None:
                    obj.close()
            except Exception:
                pass

    def toggle_pause(self):
        if self.control and self.running:
            self.control.toggle_pause()

    def stop(self):
        if self.control:
            self.control.request_stop()

    def stats(self) -> dict:
        m = self.macro
        if not m:
            return {"caught": 0, "escaped": 0, "rate": 0.0, "elapsed": 0.0}
        return {"caught": m.caught, "escaped": m.escaped, "rate": m.rate(), "elapsed": m.elapsed()}
