"""MssCapture backend fallback, with a fake mss module."""
import copy
import sys
import types
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fischmacro import capture  # noqa: E402


class FakeShot:
    def __init__(self, w, h, value):
        self._a = np.full((h, w, 4), value, np.uint8)

    def __array__(self, dtype=None, copy=None):
        return self._a if dtype is None else self._a.astype(dtype)


def make_fake_mss(behaviour, closed):
    """behaviour: backend -> 'black' | 'ok' | 'error' | 'open-error'."""
    mod = types.ModuleType("mss")

    class Sct:
        monitors = [{"left": 0, "top": 0, "width": 40, "height": 30}] * 2

        def __init__(self, backend):
            if behaviour[backend] == "open-error":
                raise OSError("cannot open")
            self.backend = backend

        def grab(self, r):
            kind = behaviour[self.backend]
            if kind == "error":
                raise RuntimeError("XShm failed")
            return FakeShot(r["width"], r["height"], 0 if kind == "black" else 120)

        def close(self):
            closed.append(self.backend)

    mod.MSS = lambda backend=None: Sct(backend or "xshmgetimage")
    return mod


@pytest.fixture
def fake(monkeypatch):
    def install(behaviour):
        closed = []
        monkeypatch.setitem(sys.modules, "mss", make_fake_mss(behaviour, closed))
        return closed
    return install


def test_first_good_backend_used(fake):
    closed = fake({"xshmgetimage": "ok", "xgetimage": "ok", "xlib": "ok"})
    cap = capture.MssCapture(1, "auto")
    assert cap.backend == "xshmgetimage" and closed == []
    assert cap.grab((0, 0, 5, 4)).shape == (4, 5, 3)


def test_falls_back_past_black_and_errors(fake):
    closed = fake({"xshmgetimage": "black", "xgetimage": "error", "xlib": "ok"})
    cap = capture.MssCapture(1, "auto")
    assert cap.backend == "xlib" and cap.name == "mss (xlib)"
    assert sorted(closed) == ["xgetimage", "xshmgetimage"]
    assert not capture.looks_black(cap.grab_monitor())


def test_all_black_keeps_first(fake):
    closed = fake({"xshmgetimage": "black", "xgetimage": "black", "xlib": "open-error"})
    cap = capture.MssCapture(1, "auto")
    assert cap.backend == "xshmgetimage" and closed == ["xgetimage"]


def test_all_fail_raises(fake):
    fake({"xshmgetimage": "error", "xgetimage": "open-error", "xlib": "error"})
    with pytest.raises(RuntimeError, match="xgetimage: cannot open"):
        capture.MssCapture(1, "auto")


def test_forced_backend(fake):
    fake({"xshmgetimage": "ok", "xgetimage": "ok", "xlib": "ok"})
    assert capture.MssCapture(1, "xgetimage").backend == "xgetimage"


def test_config_validates_mss_backend():
    from fischmacro.config import DEFAULTS, validate
    cfg = copy.deepcopy(DEFAULTS)
    assert not any("mss_backend" in e for e in validate(cfg))
    cfg["backend"]["mss_backend"] = "bogus"
    assert any("mss_backend" in e for e in validate(cfg))
