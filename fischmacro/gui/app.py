"""Fischy's floating menu: a glass bar at the top of the screen that drops down panels.

It is its own always-on-top window, separate from Roblox. A hotkey (F6 by default)
shows and hides it; while fishing it tucks away into a small click-through status pill.
"""
from __future__ import annotations

import os
import socket
import sys
from pathlib import Path

from PySide6.QtCore import (QEasingCurve, QObject, QParallelAnimationGroup, QPoint, QProcess, Qt, QTimer, Signal,
                            Property)
from PySide6.QtGui import QFont, QGuiApplication, QIcon
from PySide6.QtNetwork import QLocalServer
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ..config import load_or_init, save, validate
from . import theme
from .engine import Engine
from .pages import PAGE_W, MorePage, PlayPage, SettingsPage
from .widgets import FadeStack, GlassPanel, LogoButton, Segmented, StatusDot, anim, font, shadow

SHADOW_X, SHADOW_TOP, SHADOW_BOTTOM = 28, 12, 44
BAR_H = 56
GAP = 10
TOP_MARGIN = 14
TABS = ["Play", "Settings", "More"]


def socket_path() -> str:
    base = os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/fisch-macro-{os.getuid()}"
    Path(base).mkdir(parents=True, exist_ok=True)
    return str(Path(base) / "fischy-gui.sock")


def send_to_running_gui(cmd: str) -> bool:
    """Tell an already-running Fischy window to do `cmd` (show / hide / toggle). True if one answered."""
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(1.0)
        s.connect(socket_path())
        s.sendall(cmd.encode() + b"\n")
        s.close()
        return True
    except OSError:
        return False


class Bridge(QObject):
    """Hotkey threads call these; the signals hop over to the GUI thread."""

    toggle_menu = Signal()
    pause = Signal()
    stop = Signal()


# ----------------------------------------------------------------------- status pill
class StatusPill(QWidget):
    """Small click-through pill at the top while the menu is hidden: what's happening right now."""

    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(SHADOW_X, SHADOW_TOP, SHADOW_X, SHADOW_BOTTOM - 12)
        self.glass = GlassPanel(19)
        shadow(self.glass, 30, 130, 8)
        outer.addWidget(self.glass)
        lay = QHBoxLayout(self.glass)
        lay.setContentsMargins(14, 0, 16, 0)
        lay.setSpacing(9)
        self.dot = StatusDot()
        self.text = QLabel("")
        self.text.setFont(font(13, QFont.DemiBold))
        self.hint = QLabel("")
        self.hint.setObjectName("faint")
        lay.addWidget(self.dot)
        lay.addWidget(self.text)
        lay.addWidget(self.hint)
        self.glass.setFixedHeight(38)
        self._op = 0.0
        self._a = None
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(lambda: self.fade(False))
        self.sticky = False
        self._anchor = QPoint(0, 0)
        self._place()

    def getOp(self):
        return self._op

    def setOp(self, v):
        self._op = v
        self.setWindowOpacity(max(0.0, min(1.0, v)))
        x0 = self._anchor
        self.move(x0.x(), x0.y() - round(8 * (1 - v)))

    op = Property(float, getOp, setOp)

    def set(self, text: str, hint: str = "", color: str = theme.GREEN, pulsing=False):
        self.text.setText(text)
        self.hint.setText(hint)
        self.hint.setVisible(bool(hint))
        self.dot.setState(color, pulsing)
        self.adjustSize()
        self._place()

    def _place(self):
        scr = QGuiApplication.primaryScreen().availableGeometry()
        self._anchor = QPoint(scr.center().x() - self.width() // 2, scr.top() + TOP_MARGIN - SHADOW_TOP)
        if not self.isVisible():
            self.move(self._anchor)

    def fade(self, show: bool, duration_ms: int = 0):
        """Show (optionally only for duration_ms) or hide with a fade and a little drop."""
        self._hide_timer.stop()
        if show:
            self._place()
            if not self.isVisible():
                self._op = 0.0
                self.setWindowOpacity(0.0)
                self.show()
            if duration_ms:
                self._hide_timer.start(duration_ms)
        if self._a:
            self._a.stop()
        self._a = anim(self, b"op", 1.0 if show else 0.0, theme.DURATION if show else theme.FAST,
                       QEasingCurve.OutCubic)
        if not show:
            self._a.finished.connect(self.hide)
        self._a.start()


# ------------------------------------------------------------------------- the island
class Island(QWidget):
    def __init__(self, cfg_path=None):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("Fischy")
        self.setWindowIcon(QIcon(theme.LOGO))
        self.cfg, self.cfg_path = load_or_init(cfg_path)
        self.engine = Engine(self)
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.timeout.connect(self.save_now)
        self.state = "idle"
        self._panel_h = 0.0
        self._drop = 1.0  # 1 = fully shown
        self._open_anim = None
        self._vis_anim = None
        self.active_tab = -1

        root = QVBoxLayout(self)
        root.setContentsMargins(SHADOW_X, SHADOW_TOP, SHADOW_X, SHADOW_BOTTOM)
        root.setSpacing(GAP)

        # --- the bar
        self.bar = GlassPanel(BAR_H / 2)
        self.bar.setFixedHeight(BAR_H)
        shadow(self.bar)
        bl = QHBoxLayout(self.bar)
        bl.setContentsMargins(10, 0, 16, 0)
        bl.setSpacing(6)
        self.logo = LogoButton(34)
        self.logo.setToolTip("Fischy")
        self.logo.clicked.connect(lambda: self.open_tab(0 if self.active_tab < 0 else -1))
        bl.addWidget(self.logo)
        self.nav = Segmented(TABS, "nav", allow_none=True)
        self.nav.changed.connect(self.open_tab)
        bl.addWidget(self.nav)
        bl.addStretch(1)
        self.dot = StatusDot()
        self.status = QLabel("Idle")
        self.status.setObjectName("muted")
        self.status.setFont(font(13, QFont.Medium))
        bl.addWidget(self.dot)
        bl.addSpacing(2)
        bl.addWidget(self.status)
        root.addWidget(self.bar)

        # --- the drop-down panel
        self.panel = GlassPanel(24)
        shadow(self.panel, 50, 160, 16)
        pl = QVBoxLayout(self.panel)
        pl.setContentsMargins(0, 0, 0, 0)
        self.stack = FadeStack()
        pl.addWidget(self.stack)
        root.addWidget(self.panel)
        self.panel.setFixedHeight(0)
        self.panel.hide()
        root.addStretch(0)

        self.play = PlayPage(self)
        self.settings = SettingsPage(self)
        self.more = MorePage(self)
        for p in (self.play, self.settings, self.more):
            self.stack.add(p)
        self.play.start_requested.connect(self.start)
        self.play.pause_requested.connect(self.engine.toggle_pause)
        self.play.stop_requested.connect(self.engine.stop)
        self.settings.changed.connect(self.play.refresh)
        self.settings.calibrate.connect(self.calibrate)
        self.more.quit_requested.connect(self.quit)

        self.engine.log.connect(self._on_log)
        self.engine.started.connect(lambda: self._set_state("running"))
        self.engine.finished.connect(self._on_finished)
        self.engine.failed.connect(self._on_failed)

        self.pill = StatusPill()
        self.stats_timer = QTimer(self)
        self.stats_timer.timeout.connect(self._tick)
        self.stats_timer.start(250)

        self.bridge = Bridge()
        self.bridge.toggle_menu.connect(self.toggle_island)
        self.bridge.pause.connect(self.engine.toggle_pause)
        self.bridge.stop.connect(self.engine.stop)
        self.hotkeys = None
        self._start_hotkeys()
        self._start_server()

        self.setFixedWidth(PAGE_W + 2 * SHADOW_X)
        self._apply_geometry()
        self._set_state("idle")

    # -------------------------------------------------------------- persistence
    def save_soon(self):
        self._save_timer.start(400)

    def save_now(self):
        self._save_timer.stop()
        save(self.cfg, self.cfg_path)

    def reload(self):
        from ..config import load

        self.cfg, _ = load(self.cfg_path)
        self.play.refresh()
        self.settings.refresh()

    # --------------------------------------------------------------- hotkeys / IPC
    def _start_hotkeys(self):
        hk = self.cfg["hotkeys"]
        if not hk["enabled"]:
            return
        try:
            from ..hotkeys import Hotkeys

            self.hotkeys = Hotkeys(hk["pause"], hk["stop"], self.bridge.pause.emit, self.bridge.stop.emit,
                                   extra={hk["menu"]: self.bridge.toggle_menu.emit})
            if not self.hotkeys.start():
                self.hotkeys = None
        except Exception:
            self.hotkeys = None

    def _hotkey_note(self) -> str:
        stop = self.cfg["hotkeys"]["stop"]
        if not self.cfg["hotkeys"]["enabled"]:
            return "Hotkeys are off. Stop with the Stop button (open Fischy from your app menu)."
        if self.hotkeys and self.hotkeys.everywhere:
            return f"Stop key {stop} works in any window."
        return (f"Warning: {stop} only works while an X11 window (like this menu) has focus, not in Roblox. "
                "To fix it, run: sudo usermod -aG input $USER, then log out and back in. "
                "Until then, stop with the Stop button (open Fischy from your app menu).")

    def _start_server(self):
        path = socket_path()
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        self.server = QLocalServer(self)
        self.server.listen(path)

        def on_conn():
            c = self.server.nextPendingConnection()

            def read():
                cmd = bytes(c.readAll()).decode().strip()
                {"show": self.show_island, "hide": self.hide_island}.get(cmd, self.toggle_island)()
                c.disconnectFromServer()

            c.readyRead.connect(read)

        self.server.newConnection.connect(on_conn)

    # ------------------------------------------------------------------ geometry
    def _content_height(self) -> int:
        h = BAR_H
        if self._panel_h > 0.5:
            h += GAP + round(self._panel_h)
        return h

    def _apply_geometry(self):
        h = self._content_height() + SHADOW_TOP + SHADOW_BOTTOM
        self.setFixedHeight(h)
        scr = QGuiApplication.primaryScreen().availableGeometry()
        x = scr.center().x() - self.width() // 2
        y = scr.top() + TOP_MARGIN - SHADOW_TOP - round(14 * (1 - self._drop))
        self.move(x, y)

    def _page_height(self, i: int) -> int:
        scr = QGuiApplication.primaryScreen().availableGeometry()
        cap = scr.height() - BAR_H - TOP_MARGIN - GAP - SHADOW_BOTTOM - 40
        if i == 1:  # settings scrolls
            return min(cap, 620)
        page = self.stack.pages[i]
        page.setFixedWidth(PAGE_W)
        page.layout().activate()
        return min(cap, page.sizeHint().height())

    def relayout(self):
        """A page changed size (e.g. More's output box): ease the panel to the new height."""
        if self.active_tab >= 0:
            self._animate_panel(self._page_height(self.active_tab), theme.FAST)

    def getPanelH(self):
        return self._panel_h

    def setPanelH(self, v):
        self._panel_h = max(0.0, v)
        self.panel.setFixedHeight(round(self._panel_h))
        self.panel.setVisible(self._panel_h > 0.5)
        self._apply_geometry()

    panel_h = Property(float, getPanelH, setPanelH)

    def _animate_panel(self, target: float, duration=theme.DURATION + 60):
        if self._open_anim:
            self._open_anim.stop()
        curve = QEasingCurve(QEasingCurve.OutBack)
        curve.setOvershoot(0.6)
        self._open_anim = anim(self, b"panel_h", float(target), duration,
                               QEasingCurve.OutQuint if target < self._panel_h else curve)
        self._open_anim.start()

    def open_tab(self, i: int):
        """Open panel i (0 Play, 1 Settings, 2 More), or close the panel with -1."""
        if i == self.active_tab:
            return
        self.active_tab = i
        self.nav.setIndex(i)
        if i < 0:
            self._animate_panel(0)
            return
        self.stack.show_page(i, animate=self._panel_h > 0.5)
        self._animate_panel(self._page_height(i))

    # ------------------------------------------------------------- show / hide
    def getDrop(self):
        return self._drop

    def setDrop(self, v):
        self._drop = v
        self.setWindowOpacity(max(0.0, min(1.0, v)))
        self._apply_geometry()

    drop = Property(float, getDrop, setDrop)

    def show_island(self):
        if self._vis_anim:
            self._vis_anim.stop()
        if not self.isVisible():
            self._drop = 0.0
            self.setWindowOpacity(0.0)
            self._apply_geometry()
            self.show()
        self.raise_()
        self.activateWindow()
        self.pill.fade(False)
        self._vis_anim = anim(self, b"drop", 1.0, theme.DURATION, QEasingCurve.OutCubic)
        self._vis_anim.start()

    def hide_island(self):
        if not self.isVisible():
            return
        if self._vis_anim:
            self._vis_anim.stop()
        self._vis_anim = anim(self, b"drop", 0.0, theme.FAST + 40, QEasingCurve.InCubic)

        def done():
            self.hide()
            if self.engine.running:
                self._refresh_pill()
                self.pill.fade(True)

        self._vis_anim.finished.connect(done)
        self._vis_anim.start()

    def toggle_island(self):
        if self.isVisible() and self._drop > 0.5:
            self.hide_island()
        else:
            self.show_island()

    # ------------------------------------------------------------------ fishing
    def start(self):
        if self.engine.running:
            return
        self.save_now()
        errs = validate(self.cfg)
        if errs:
            self.toast(errs[0], color=theme.ORANGE)
            return
        if self.cfg["quest"]["enabled"]:
            from ..quest import tesseract_available

            if not tesseract_available():
                self.toast("The quest stop needs Tesseract OCR (see More → Check setup)", color=theme.ORANGE)
                return
        self._set_state("starting")
        self.engine.start(self.cfg)
        self._on_log(self._hotkey_note())
        QTimer.singleShot(650, self.hide_island)

    def _set_state(self, state: str):
        self.state = state
        self.play.set_state(state)
        color, text, pulse = {
            "idle": ("#8E8E93", "Idle", False),
            "starting": (theme.ORANGE, "Starting", True),
            "running": (theme.GREEN, "Fishing", True),
            "paused": (theme.ORANGE, "Paused", False),
        }[state]
        self.dot.setState(color, pulse)
        self.status.setText(text)
        self._refresh_pill()

    def _tick(self):
        if not self.engine.running:
            return
        s = self.engine.stats()
        self.play.update_stats(s)
        if self.engine.paused and self.state != "paused":
            self._set_state("paused")
        elif not self.engine.paused and self.state == "paused":
            self._set_state("running")
        if self.state in ("running", "paused"):
            self.status.setText(f"{'Paused' if self.state == 'paused' else 'Fishing'}  ·  {s['caught']}")
        self._refresh_pill()

    def _refresh_pill(self):
        if not self.engine.running or self.pill.sticky:
            return
        s = self.engine.stats()
        key = self.cfg["hotkeys"]["menu"]
        if self.state == "starting":
            self.pill.set(self._last_log or "Starting…", f"{key} menu", theme.ORANGE, True)
        elif self.state == "paused":
            self.pill.set(f"Paused  ·  {s['caught']} caught", f"{self.cfg['hotkeys']['pause']} resume",
                          theme.ORANGE, False)
        else:
            self.pill.set(f"Fishing  ·  {s['caught']} caught  ·  {s['rate']:.1f}/min", f"{key} menu",
                          theme.GREEN, True)

    _last_log = ""

    def _on_log(self, line: str):
        self._last_log = line
        self.play.add_log(line)
        if self.state == "starting" and line.startswith("Starting in"):
            self._refresh_pill()

    def _on_finished(self, reason: str):
        self.play.update_stats(self.engine.stats())
        self._set_state("idle")
        self.pill.fade(False)
        self.show_island()
        if self.active_tab != 0:
            self.open_tab(0)
        self.toast(f"Finished: {reason}", color=theme.GREEN if "error" not in reason else theme.RED)

    def _on_failed(self, msg: str):
        self._set_state("idle")
        self.show_island()
        self.open_tab(2)
        self.toast("Couldn't start: " + msg.split(". ")[0], color=theme.RED)

    # --------------------------------------------------------------- calibrate
    def calibrate(self, extra: list):
        if self.engine.running:
            self.toast("Stop fishing before calibrating", color=theme.ORANGE)
            return
        self.save_now()
        self.hide_island()
        what = "the catch popup" if "--catch" in extra else "the reel minigame"
        self.pill.sticky = True
        self.pill.set(f"Calibrating: get {what} on screen", "6 s", theme.BLUE, True)
        self.pill.fade(True)
        countdown = {"n": 6}

        def tick():
            countdown["n"] -= 1
            if countdown["n"] > 0:
                self.pill.set(f"Calibrating: get {what} on screen", f"{countdown['n']} s", theme.BLUE, True)
            else:
                timer.stop()
                self.pill.fade(False)

        timer = QTimer(self)
        timer.timeout.connect(tick)
        timer.start(1000)
        proc = QProcess(self)
        args = ["-m", "fischmacro", "calibrate", "--delay", "6", *extra]
        if self.cfg_path:
            args += ["--config", str(self.cfg_path)]

        def done(code, _status):
            timer.stop()
            self.pill.sticky = False
            self.pill.fade(False)
            self.reload()
            self.show_island()
            out = bytes(proc.readAll()).decode("utf-8", "replace")
            if code == 0 and "Saved" in out:
                self.toast("Calibration saved", color=theme.GREEN)
            elif "Cancelled" in out or "nothing saved" in out:
                self.toast("Calibration cancelled")
            else:
                last = [l for l in out.strip().splitlines() if l.strip()][-1:] or ["Calibration ended"]
                self.toast(last[0][:90], color=theme.ORANGE)

        proc.setProcessChannelMode(QProcess.MergedChannels)
        proc.finished.connect(done)
        proc.start(sys.executable, args)
        self._cal_proc = proc

    # ------------------------------------------------------------------- misc
    def toast(self, text: str, color: str = theme.BLUE):
        """A short message in the status pill under the menu bar."""
        self.pill.sticky = True
        self.pill.set(text, "", color, False)
        # Under the bar when the menu is open, at the top when it's hidden.
        if self.isVisible():
            self.pill._anchor = QPoint(self.pill._anchor.x(),
                                       self.y() + SHADOW_TOP + self._content_height() + 4)
            self.pill.move(self.pill._anchor)
        self.pill.fade(True, 2800)
        QTimer.singleShot(3200, lambda: setattr(self.pill, "sticky", False))

    def quit(self):
        self.engine.stop()
        self.save_now()
        if self.hotkeys:
            self.hotkeys.stop()
        self.hide_island()
        QTimer.singleShot(300, QApplication.instance().quit)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            if self.active_tab >= 0:
                self.open_tab(-1)
            else:
                self.hide_island()
        else:
            super().keyPressEvent(e)


def _prefer_x11():
    """Use X11/XWayland when available: Wayland doesn't let apps place always-on-top windows."""
    if os.environ.get("DISPLAY") and not os.environ.get("QT_QPA_PLATFORM"):
        os.environ["QT_QPA_PLATFORM"] = "xcb"


def main(cfg_path=None, start_hidden=False) -> int:
    if send_to_running_gui("show"):
        return 0
    _prefer_x11()
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Fischy")
    app.setDesktopFileName("fischy")
    app.setWindowIcon(QIcon(theme.LOGO))
    app.setStyleSheet(theme.QSS)
    app.setQuitOnLastWindowClosed(False)
    w = Island(cfg_path)
    if not start_hidden:
        w.show_island()
        QTimer.singleShot(250, lambda: w.open_tab(0))
    return app.exec()
