"""Screen capture through the desktop's screen-sharing portal (GNOME, KDE and other Wayland desktops).

On GNOME and KDE Wayland, ordinary X11 screen grabs (mss) only return black, and grim only works
on wlroots compositors. The xdg-desktop-portal ScreenCast API is the supported way in: the desktop
asks once which screen to share, then streams it over PipeWire, which GStreamer turns into frames.

Needs PyGObject plus GStreamer's PipeWire plugin, which most GNOME/KDE installs already have.
The venv the installer makes can't see the system's PyGObject, so `import_gi` borrows it from the
system site-packages when the Python versions match.
"""
from __future__ import annotations

import glob
import os
import sys
import threading
import time
import uuid
from pathlib import Path

import numpy as np

DEST = "org.freedesktop.portal.Desktop"
OBJ = "/org/freedesktop/portal/desktop"
IFACE = "org.freedesktop.portal.ScreenCast"
TOKEN_FILE = Path(os.environ.get("XDG_STATE_HOME", "~/.local/state")).expanduser() / "fisch-macro" / "screencast-token"


def install_hint() -> str:
    for mgr, cmd in (
        ("apt", "sudo apt install python3-gi gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 gstreamer1.0-pipewire"),
        ("dnf", "sudo dnf install python3-gobject gstreamer1-plugins-base pipewire-gstreamer"),
        ("pacman", "sudo pacman -S python-gobject gst-plugins-base gst-plugin-pipewire"),
        ("zypper", "sudo zypper install python3-gobject typelib-1_0-Gst-1_0 gstreamer-plugins-base gstreamer-plugin-pipewire"),
    ):
        if any(os.access(os.path.join(d, mgr), os.X_OK) for d in os.environ.get("PATH", "").split(":")):
            return cmd
    return "install PyGObject, GStreamer and GStreamer's PipeWire plugin from your distro"


def _system_site_dirs() -> list[str]:
    ver = f"python{sys.version_info.major}.{sys.version_info.minor}"
    dirs = ["/usr/lib/python3/dist-packages", f"/usr/lib/{ver}/site-packages",
            f"/usr/lib64/{ver}/site-packages", f"/usr/local/lib/{ver}/dist-packages"]
    return [d for d in dirs if d not in sys.path and os.path.isdir(os.path.join(d, "gi"))]


def import_gi():
    """`gi`, from this Python's own packages or else from the system's, if it's built for this Python."""
    try:
        import gi

        return gi
    except ImportError:
        pass
    tag = f"cpython-{sys.version_info.major}{sys.version_info.minor}"
    for d in _system_site_dirs():
        if not glob.glob(os.path.join(d, "gi", f"_gi.{tag}*.so")):
            continue  # built for a different Python version
        sys.path.append(d)
        try:
            import gi

            return gi
        except ImportError:
            sys.path.remove(d)
            for name in [m for m in sys.modules if m == "gi" or m.startswith("gi.")]:
                del sys.modules[name]
    raise RuntimeError(f"PyGObject (gi) is not available for Python {sys.version.split()[0]}. "
                       f"Install it with: {install_hint()}")


def _load_gst():
    gi = import_gi()
    try:
        gi.require_version("Gst", "1.0")
        from gi.repository import Gst
    except (ValueError, ImportError) as e:
        raise RuntimeError(f"GStreamer's Python bindings are missing ({e}). Install them with: {install_hint()}") from e
    Gst.init(None)
    if Gst.ElementFactory.find("pipewiresrc") is None:
        raise RuntimeError(f"GStreamer's PipeWire plugin is missing. Install it with: {install_hint()}")
    return Gst


def status() -> str:
    """One line for `doctor`: whether portal capture could work, without asking to share the screen."""
    try:
        import_gi()
        from gi.repository import Gio, GLib

        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        ver = bus.call_sync(DEST, OBJ, "org.freedesktop.DBus.Properties", "Get",
                            GLib.Variant("(ss)", (IFACE, "version")), None,
                            Gio.DBusCallFlags.NONE, 3000, None).unpack()[0]
    except RuntimeError as e:
        return f"unavailable - {e}"
    except Exception as e:
        return f"unavailable - no screen-sharing portal ({e})"
    try:
        _load_gst()
    except RuntimeError as e:
        return f"portal v{ver} found, but {e}"
    return f"OK (ScreenCast portal v{ver}, GStreamer PipeWire plugin found)"


class PortalCapture:
    """Frames from a portal screen-cast session. The first run shows the desktop's 'share screen' dialog."""

    name = "portal"

    def __init__(self, monitor_index: int = 1, dialog_timeout: float = 120.0, first_frame_timeout: float = 10.0):
        self._frame = None
        self._error = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._pipeline = None
        self._thread = None
        self._session = None
        Gst = _load_gst()
        from gi.repository import Gio, GLib

        self._Gio, self._GLib, self._Gst = Gio, GLib, Gst
        self._ctx = GLib.MainContext.new()
        self._ctx.push_thread_default()
        try:
            self._bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            node, fd = self._start_session(dialog_timeout)
        except Exception:
            self.close()
            raise
        finally:
            self._ctx.pop_thread_default()
        try:
            self._start_stream(fd, node, first_frame_timeout)
        except Exception:
            self.close()
            raise
        h, w = self._frame.shape[:2]
        self.monitor = (0, 0, w, h)
        self.virtual = (0, 0, w, h)

    # ------------------------------------------------------------------ portal (D-Bus)
    def _prop(self, name, default=0):
        try:
            return self._bus.call_sync(DEST, OBJ, "org.freedesktop.DBus.Properties", "Get",
                                       self._GLib.Variant("(ss)", (IFACE, name)), None,
                                       self._Gio.DBusCallFlags.NONE, 3000, None).unpack()[0]
        except Exception:
            return default

    def _request(self, method: str, args: tuple, signature: str, options: dict, timeout: float) -> dict:
        """Call a portal method that answers later through a Request object's Response signal."""
        GLib, Gio = self._GLib, self._Gio
        token = "fischy" + uuid.uuid4().hex[:12]
        options = dict(options, handle_token=GLib.Variant("s", token))
        sender = self._bus.get_unique_name().lstrip(":").replace(".", "_")
        path = f"{OBJ}/request/{sender}/{token}"
        box = {}

        def on_response(_conn, _sender, _path, _iface, _signal, params, *_):
            box["code"], box["results"] = params.unpack()

        sub = self._bus.signal_subscribe(None, "org.freedesktop.portal.Request", "Response", path,
                                         None, Gio.DBusSignalFlags.NONE, on_response)
        try:
            self._bus.call_sync(DEST, OBJ, IFACE, method, GLib.Variant(signature, (*args, options)),
                                None, Gio.DBusCallFlags.NONE, -1, None)
            deadline = time.monotonic() + timeout
            while "code" not in box:
                if time.monotonic() > deadline:
                    raise RuntimeError(f"screen-sharing portal didn't answer {method} in {timeout:.0f}s")
                if not self._ctx.iteration(False):
                    time.sleep(0.01)
        finally:
            self._bus.signal_unsubscribe(sub)
        if box["code"] == 1:
            raise RuntimeError("screen sharing was cancelled. Start again and pick your screen in the dialog")
        if box["code"] != 0:
            raise RuntimeError(f"screen-sharing portal refused {method}")
        return box["results"]

    def _start_session(self, timeout: float):
        GLib, Gio = self._GLib, self._Gio
        res = self._request("CreateSession", (), "(a{sv})",
                            {"session_handle_token": GLib.Variant("s", "fischy" + uuid.uuid4().hex[:12])}, 15)
        self._session = res["session_handle"]

        opts = {"types": GLib.Variant("u", 1), "multiple": GLib.Variant("b", False)}  # one monitor
        if self._prop("AvailableCursorModes") & 1:
            opts["cursor_mode"] = GLib.Variant("u", 1)  # hide the pointer so it never covers the bar
        if self._prop("version") >= 4:
            opts["persist_mode"] = GLib.Variant("u", 2)  # remember the choice: no dialog next time
            saved = _read_token()
            if saved:
                opts["restore_token"] = GLib.Variant("s", saved)
        self._request("SelectSources", (self._session,), "(oa{sv})", opts, 15)

        res = self._request("Start", (self._session, ""), "(osa{sv})", {}, timeout)
        if res.get("restore_token"):
            _write_token(res["restore_token"])
        streams = res.get("streams") or []
        if not streams:
            raise RuntimeError("screen-sharing portal returned no screen")
        node = streams[0][0]

        out, fds = self._bus.call_with_unix_fd_list_sync(
            DEST, OBJ, IFACE, "OpenPipeWireRemote", GLib.Variant("(oa{sv})", (self._session, {})),
            GLib.VariantType("(h)"), Gio.DBusCallFlags.NONE, -1, None, None)
        fd = fds.get(out.unpack()[0])
        return node, fd

    # ------------------------------------------------------------------ PipeWire stream (GStreamer)
    def _start_stream(self, fd: int, node: int, first_frame_timeout: float):
        src = self._Gst.ElementFactory.make("pipewiresrc", "src")
        src.set_property("fd", fd)
        src.set_property("path", str(node))
        for prop, value in (("always-copy", True), ("keepalive-time", 1000), ("do-timestamp", True)):
            if src.find_property(prop) is not None:
                src.set_property(prop, value)
        self._run_pipeline(src, first_frame_timeout)

    def _run_pipeline(self, src, first_frame_timeout: float):
        Gst = self._Gst
        pipeline = Gst.parse_launch(
            "videoconvert name=conv ! video/x-raw,format=BGR ! "
            "appsink name=sink max-buffers=1 drop=true sync=false")
        pipeline.add(src)
        if not src.link(pipeline.get_by_name("conv")):
            raise RuntimeError("couldn't connect the PipeWire stream to GStreamer")
        self._pipeline = pipeline
        self._sink = pipeline.get_by_name("sink")
        if pipeline.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
            raise RuntimeError("GStreamer couldn't start the screen stream")
        self._thread = threading.Thread(target=self._pump, name="portal-capture", daemon=True)
        self._thread.start()
        deadline = time.monotonic() + first_frame_timeout
        while self._frame is None:
            if self._error:
                raise RuntimeError(self._error)
            if time.monotonic() > deadline:
                raise RuntimeError("the shared screen sent no picture")
            time.sleep(0.02)

    def _pump(self):
        Gst = self._Gst
        bus = self._pipeline.get_bus()
        while not self._stop.is_set():
            msg = bus.pop_filtered(Gst.MessageType.ERROR | Gst.MessageType.EOS)
            if msg is not None:
                if msg.type == Gst.MessageType.ERROR:
                    err, _dbg = msg.parse_error()
                    self._error = f"screen stream error: {err.message}"
                else:
                    self._error = "screen sharing stopped"
                return
            sample = self._sink.emit("try-pull-sample", 200 * Gst.MSECOND)
            if sample is None:
                continue
            frame = sample_to_bgr(sample, Gst)
            if frame is not None:
                with self._lock:
                    self._frame = frame

    def grab(self, region) -> np.ndarray:
        if self._error:
            raise RuntimeError(self._error)
        with self._lock:
            frame = self._frame
        return crop(frame, region)

    def grab_monitor(self) -> np.ndarray:
        return self.grab(self.monitor)

    def close(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(1)
        if self._pipeline is not None:
            try:
                self._pipeline.set_state(self._Gst.State.NULL)
            except Exception:
                pass
            self._pipeline = None
        if self._session:
            try:
                self._bus.call_sync(DEST, self._session, "org.freedesktop.portal.Session", "Close",
                                    None, None, self._Gio.DBusCallFlags.NONE, 3000, None)
            except Exception:
                pass
            self._session = None


def sample_to_bgr(sample, Gst) -> np.ndarray | None:
    s = sample.get_caps().get_structure(0)
    w, h = s.get_value("width"), s.get_value("height")
    buf = sample.get_buffer()
    ok, info = buf.map(Gst.MapFlags.READ)
    if not ok:
        return None
    try:
        return bgr_from_bytes(info.data, w, h)
    finally:
        buf.unmap(info)


def bgr_from_bytes(data, w: int, h: int) -> np.ndarray:
    """GStreamer pads each BGR row to a multiple of 4 bytes."""
    a = np.frombuffer(data, np.uint8)
    stride = (w * 3 + 3) // 4 * 4
    if a.size < stride * h:
        stride = w * 3
    return a[: stride * h].reshape(h, stride)[:, : w * 3].reshape(h, w, 3).copy()


def crop(frame: np.ndarray, region) -> np.ndarray:
    """The region of the frame, padded with black where it runs off the edge, so the size is always exact."""
    x, y, w, h = (int(v) for v in region)
    out = np.zeros((h, w, 3), np.uint8)
    fh, fw = frame.shape[:2]
    x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + w, fw), min(y + h, fh)
    if x1 > x0 and y1 > y0:
        out[y0 - y:y1 - y, x0 - x:x1 - x] = frame[y0:y1, x0:x1]
    return out


def _read_token() -> str:
    try:
        return TOKEN_FILE.read_text().strip()
    except OSError:
        return ""


def _write_token(token: str):
    try:
        TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        TOKEN_FILE.write_text(token)
    except OSError:
        pass
