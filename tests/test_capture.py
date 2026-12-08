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


# ---------------------------------------------------------------- open_capture order (auto)
class FakeCap:
    def __init__(self, name, black, log):
        self.name, self._black, self._log = name, black, log
        self.monitor = (0, 0, 4, 4)

    def grab_monitor(self):
        return np.zeros((4, 4, 3), np.uint8) + (0 if self._black else 90)

    def close(self):
        self._log.append(f"close {self.name}")


@pytest.fixture
def backends(monkeypatch):
    def install(spec, wayland=True, grim=True):
        log = []

        def maker(name):
            def make(*_a, **_k):
                kind = spec[name]
                if kind == "error":
                    raise RuntimeError(f"{name} broke")
                log.append(f"open {name}")
                return FakeCap(name, kind == "black", log)
            return make

        monkeypatch.setattr(capture, "MssCapture", maker("mss"))
        monkeypatch.setattr(capture, "GrimCapture", maker("grim"))
        monkeypatch.setattr(capture, "_portal", maker("portal"))
        monkeypatch.setattr(capture.shutil, "which", lambda n: "/usr/bin/grim" if grim else None)
        monkeypatch.setenv("XDG_SESSION_TYPE", "wayland" if wayland else "x11")
        if not wayland:
            monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
        return log
    return install


def test_gnome_wayland_uses_portal(backends):
    # Haz's case: mss only sees black, grim exits with an error, the portal works.
    log = backends({"mss": "black", "grim": "error", "portal": "ok"})
    cap = capture.open_capture("auto")
    assert cap.name == "portal"
    assert log == ["open mss", "open portal", "close mss"]


def test_black_mss_kept_when_nothing_better(backends):
    log = backends({"mss": "black", "grim": "error", "portal": "error"})
    assert capture.open_capture("auto").name == "mss"
    assert "close mss" not in log


def test_portal_not_tried_on_x11(backends):
    log = backends({"mss": "black", "grim": "error", "portal": "ok"}, wayland=False, grim=False)
    assert capture.open_capture("auto").name == "mss"
    assert "open portal" not in log


def test_explicit_backend_errors_are_clear(backends):
    backends({"mss": "ok", "grim": "ok", "portal": "error"})
    with pytest.raises(RuntimeError, match="portal capture failed: portal broke"):
        capture.open_capture("portal")


def test_all_fail_message_names_each(backends):
    backends({"mss": "error", "grim": "error", "portal": "error"})
    with pytest.raises(RuntimeError) as e:
        capture.open_capture("auto")
    assert "mss: mss broke" in str(e.value) and "grim: grim broke" in str(e.value)


# ---------------------------------------------------------------- portal helpers
def test_bgr_rows_padded_to_four_bytes():
    from fischmacro.portal import bgr_from_bytes
    w, h = 5, 2  # 15 bytes per row, padded to 16
    rows = [bytes(range(i * 15, i * 15 + 15)) + b"\0" for i in range(h)]
    img = bgr_from_bytes(b"".join(rows), w, h)
    assert img.shape == (2, 5, 3) and img[1, 0, 0] == 15 and img[1, 4, 2] == 29


def test_crop_pads_off_screen():
    from fischmacro.portal import crop
    frame = np.full((10, 10, 3), 7, np.uint8)
    out = crop(frame, (8, -2, 4, 4))
    assert out.shape == (4, 4, 3)
    assert out[2:, :2].min() == 7 and out[:2].max() == 0 and out[:, 2:].max() == 0


def test_import_gi_skips_other_python_versions(monkeypatch, tmp_path):
    from fischmacro import portal
    (tmp_path / "gi").mkdir()
    (tmp_path / "gi" / "_gi.cpython-29-x86_64-linux-gnu.so").write_text("")
    monkeypatch.setitem(sys.modules, "gi", None)  # make `import gi` fail
    monkeypatch.setattr(portal, "_system_site_dirs", lambda: [str(tmp_path)])
    with pytest.raises(RuntimeError, match="PyGObject"):
        portal.import_gi()
    assert str(tmp_path) not in sys.path
