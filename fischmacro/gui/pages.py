"""The three panels under the menu bar: Play, Settings and More."""
from __future__ import annotations

import os
import subprocess
import sys

from PySide6.QtCore import QEasingCurve, QProcess, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QComboBox, QCompleter, QFrame, QGraphicsOpacityEffect, QGridLayout, QHBoxLayout, QLabel,
                               QLineEdit, QScrollArea, QVBoxLayout, QWidget)

from .. import __version__
from ..config import save
from ..quest import SUB_MUTATIONS, Target
from . import theme
from .widgets import (Chip, Logo, PillButton, Segmented, Stepper, ToggleSwitch, anim, card, font, row, section,
                      separator)

PAGE_W = 520


def _page() -> tuple[QWidget, QVBoxLayout]:
    w = QWidget()
    w.setObjectName("page")
    lay = QVBoxLayout(w)
    lay.setContentsMargins(22, 20, 22, 22)
    lay.setSpacing(12)
    return w, lay


def _fmt_time(sec: float) -> str:
    sec = int(sec)
    h, m, s = sec // 3600, sec // 60 % 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


# --------------------------------------------------------------------------- Play
class StatTile(QFrame):
    def __init__(self, label: str, accent: str | None = None):
        super().__init__()
        self.setObjectName("card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(2)
        self.value = QLabel("0")
        self.value.setObjectName("statValue")
        if accent:
            self.value.setStyleSheet(f"color: {accent};")
        l = QLabel(label)
        l.setObjectName("statLabel")
        lay.addWidget(self.value)
        lay.addWidget(l)
        self._last = None

    def set(self, text: str):
        if text == self._last:
            return
        self._last = text
        self.value.setText(text)


class PlayPage(QWidget):
    start_requested = Signal()
    pause_requested = Signal()
    stop_requested = Signal()

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.setObjectName("page")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        body, lay = _page()
        outer.addWidget(body)

        head = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.title = QLabel("Ready to fish")
        self.title.setObjectName("title")
        self.subtitle = QLabel("")
        self.subtitle.setObjectName("subtitle")
        titles.addWidget(self.title)
        titles.addWidget(self.subtitle)
        head.addLayout(titles, 1)
        lay.addLayout(head)

        grid = QGridLayout()
        grid.setSpacing(10)
        self.t_caught = StatTile("Caught", theme.GREEN)
        self.t_escaped = StatTile("Escaped")
        self.t_rate = StatTile("Per minute")
        self.t_time = StatTile("Time")
        for i, t in enumerate((self.t_caught, self.t_escaped, self.t_rate, self.t_time)):
            grid.addWidget(t, 0, i)
        lay.addLayout(grid)

        opts, ol = card()
        cfg = app.cfg
        self.target = Stepper(int(cfg["general"]["target_fish"]), 0, 100000, 10, " fish", "No limit")
        self.minutes = Stepper(int(cfg["general"]["max_minutes"]), 0, 1440, 15, " min", "No limit")
        ol.addWidget(row("Stop after", self.target))
        ol.addWidget(separator())
        ol.addWidget(row("Time limit", self.minutes))
        self.rod = QComboBox()
        self.rod_row = row("Rod in hand", self.rod)
        self.rod_sep = separator()
        ol.addWidget(self.rod_sep)
        ol.addWidget(self.rod_row)
        self.quest = ToggleSwitch(bool(cfg["quest"]["enabled"]))
        self.quest_row = row("Quest stop", self.quest, " ")
        self.quest_sep = separator()
        ol.addWidget(self.quest_sep)
        ol.addWidget(self.quest_row)
        lay.addWidget(opts)
        self.target.valueChanged.connect(lambda v: self._set("general", "target_fish", v))
        self.minutes.valueChanged.connect(lambda v: self._set("general", "max_minutes", float(v)))
        self.quest.toggled.connect(lambda on: self._set("quest", "enabled", on))
        self.rod.currentIndexChanged.connect(self._rod_changed)

        btns = QHBoxLayout()
        btns.setSpacing(10)
        self.start_btn = PillButton("Start fishing", "primary", 44)
        self.pause_btn = PillButton("Pause", "secondary", 44)
        self.stop_btn = PillButton("Stop", "danger", 44)
        for b in (self.start_btn, self.pause_btn, self.stop_btn):
            btns.addWidget(b)
        self.pause_btn.hide()
        self.stop_btn.hide()
        lay.addLayout(btns)
        self.start_btn.clicked.connect(self.start_requested)
        self.pause_btn.clicked.connect(self.pause_requested)
        self.stop_btn.clicked.connect(self.stop_requested)

        self.hint = QLabel("")
        self.hint.setObjectName("faint")
        self.hint.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.hint)

        self.log_box = QVBoxLayout()
        self.log_box.setSpacing(3)
        self.log_labels = []
        for i in range(5):
            l = QLabel("")
            l.setObjectName("log")
            l.setTextInteractionFlags(Qt.TextSelectableByMouse)
            l.setStyleSheet(f"color: rgba(235,235,245,{0.66 - i * 0.12:.2f});")
            l.hide()
            self.log_box.addWidget(l)
            self.log_labels.append(l)
        self._fade = None
        lay.addLayout(self.log_box)
        self.lines: list[str] = []
        self.refresh()

    def _set(self, sec, key, val):
        self.app.cfg[sec][key] = val
        self.app.save_soon()
        self.refresh_subtitle()

    def _rod_changed(self, i):
        if i < 0 or getattr(self, "_filling", False):
            return
        self.app.cfg["rods"]["active"] = self.rod.itemData(i) or ""
        self.app.save_soon()
        self.refresh_subtitle()

    def refresh(self):
        """Reload options from the config (after Settings changed it)."""
        cfg = self.app.cfg
        self._filling = True
        self.rod.clear()
        self.rod.addItem("No profile", "")
        for r in cfg["rod"]:
            self.rod.addItem(f"{r['name']}  ·  key {r['key']}", r["name"])
        idx = max(0, self.rod.findData(cfg["rods"]["active"]))
        self.rod.setCurrentIndex(idx)
        self._filling = False
        self.rod_row.setVisible(bool(cfg["rod"]))
        self.rod_sep.setVisible(bool(cfg["rod"]))
        n = len(cfg["quest_fish"])
        self.quest_row.setVisible(n > 0)
        self.quest_sep.setVisible(n > 0)
        if self.app.active_tab == 0 and self.app.isVisible():
            self.app.relayout()
        self.quest.setCheckedInstant(bool(cfg["quest"]["enabled"]))
        names = ", ".join(Target.from_cfg(t).describe() for t in cfg["quest_fish"][:2])
        more = f" +{n - 2}" if n > 2 else ""
        self.quest_row.sub_label.setText(names + more)
        self.refresh_subtitle()

    def refresh_subtitle(self):
        cfg = self.app.cfg
        bits = []
        if cfg["rods"]["active"]:
            bits.append(cfg["rods"]["active"])
        bits.append("shake: " + cfg["shake"]["mode"])
        if cfg["quest"]["enabled"] and cfg["quest_fish"]:
            bits.append("quest on")
        if not self.app.engine.running:
            self.subtitle.setText("  ·  ".join(bits))
            keys = cfg["hotkeys"]
            self.hint.setText(f"{keys['menu']} shows or hides this menu  ·  {keys['pause']} pause  ·  "
                              f"{keys['stop']} stop")

    def set_state(self, state: str):
        """idle | starting | running | paused"""
        running = state in ("starting", "running", "paused")
        self.start_btn.setVisible(not running)
        self.pause_btn.setVisible(running)
        self.stop_btn.setVisible(running)
        self.pause_btn.setText("Resume" if state == "paused" else "Pause")
        self.pause_btn.setKind("success" if state == "paused" else "secondary")
        for w in (self.target, self.minutes, self.rod, self.quest):
            w.setEnabled(not running)
        self.title.setText({"idle": "Ready to fish", "starting": "Starting…", "running": "Fishing",
                            "paused": "Paused"}[state])
        if state == "starting":
            self.subtitle.setText("Click into Roblox. Casting begins in a few seconds.")
        elif state == "running":
            self.subtitle.setText("The menu hides while fishing. Bring it back any time.")
        else:
            self.refresh_subtitle()

    def update_stats(self, s: dict):
        self.t_caught.set(str(s["caught"]))
        self.t_escaped.set(str(s["escaped"]))
        self.t_rate.set(f"{s['rate']:.1f}")
        self.t_time.set(_fmt_time(s["elapsed"]))

    def add_log(self, line: str):
        self.lines.insert(0, line)
        del self.lines[len(self.log_labels):]
        grew = False
        for i, l in enumerate(self.log_labels):
            text = self.lines[i] if i < len(self.lines) else ""
            l.setText(text)
            if bool(text) != l.isVisible():
                l.setVisible(bool(text))
                grew = True
        # Fade the newest line in by easing its text colour up from transparent.
        if self._fade:
            self._fade.stop()
        top = self.log_labels[0]
        self._fade = QVariantAnimation(self)
        self._fade.setDuration(theme.DURATION)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(0.66)
        self._fade.setEasingCurve(QEasingCurve.OutCubic)
        self._fade.valueChanged.connect(lambda a: top.setStyleSheet(f"color: rgba(235,235,245,{a:.3f});"))
        self._fade.start()
        if grew and self.app.active_tab == 0 and self.app.isVisible():
            self.app.relayout()


# ----------------------------------------------------------------------- Settings
class SettingsPage(QWidget):
    changed = Signal()
    calibrate = Signal(list)  # extra CLI args for `calibrate`
    _catalog_done = Signal(str, bool)  # from the download thread
    _catalog_progress = Signal(int, int, str)

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.setObjectName("page")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.viewport().setAutoFillBackground(False)
        body, lay = _page()
        body.setObjectName("scrollBody")
        scroll.setWidget(body)
        outer.addWidget(scroll)
        self.lay = lay
        cfg = app.cfg

        t = QLabel("Settings")
        t.setObjectName("title")
        lay.addWidget(t)

        # Fishing
        lay.addWidget(section("Fishing"))
        c, cl = card()
        self.shake = Segmented(["UI navigation", "Click buttons"], "control")
        self.shake.setFixedWidth(230)
        self.shake.setIndex(0 if cfg["shake"]["mode"] == "navigation" else 1, animate=False)
        self.shake.changed.connect(lambda i: self._set("shake", "mode", ["navigation", "click"][i]))
        cl.addWidget(row("Shake", self.shake, "UI navigation is the most reliable"))
        cl.addWidget(separator())
        self.autotune = ToggleSwitch(bool(cfg["rods"]["autotune"]))
        self.autotune.toggled.connect(lambda on: self._set("rods", "autotune", on))
        cl.addWidget(row("Auto-tune reeling", self.autotune, "Learns the best timing for each rod"))
        cl.addWidget(separator())
        self.progress_label = QLabel()
        self.progress_label.setObjectName("muted")
        cl.addWidget(row("Exact catch count", self.progress_label, "Pick the progress bar when calibrating"))
        lay.addWidget(c)

        # Calibrate
        lay.addWidget(section("Calibrate"))
        c, cl = card()
        b1 = PillButton("Calibrate", "secondary", 30)
        b1.clicked.connect(lambda: self.calibrate.emit([]))
        cl.addWidget(row("Reel bar and colours", b1, "Have the reel minigame on screen"))
        cl.addWidget(separator())
        b2 = PillButton("Calibrate", "secondary", 30)
        b2.clicked.connect(lambda: self.calibrate.emit(["--catch"]))
        cl.addWidget(row("Catch popup", b2, "For the quest stop. Have a catch popup on screen"))
        lay.addWidget(c)

        # Quest
        lay.addWidget(section("Quest stop"))
        c, cl = card()
        self.quest_on = ToggleSwitch(bool(cfg["quest"]["enabled"]))
        self.quest_on.toggled.connect(lambda on: self._set("quest", "enabled", on))
        cl.addWidget(row("Stop when these are caught", self.quest_on))
        cl.addWidget(separator())
        self.when = Segmented(["All of them", "Any one"], "control")
        self.when.setFixedWidth(200)
        self.when.setIndex(0 if cfg["quest"]["stop_when"] == "all" else 1, animate=False)
        self.when.changed.connect(lambda i: self._set("quest", "stop_when", ["all", "any"][i]))
        cl.addWidget(row("Stop on", self.when))
        self.quest_list = QVBoxLayout()
        self.quest_list.setSpacing(0)
        cl.addLayout(self.quest_list)
        cl.addWidget(separator())
        form = QWidget()
        fl = QVBoxLayout(form)
        fl.setContentsMargins(14, 10, 12, 10)
        fl.setSpacing(8)
        r1 = QHBoxLayout()
        self.q_name = QLineEdit()
        self.q_name.setPlaceholderText("Fish name, e.g. Pike")
        self.q_mut = QLineEdit()
        self.q_mut.setPlaceholderText("Mutations, e.g. Albino")
        r1.addWidget(self.q_name, 3)
        r1.addWidget(self.q_mut, 3)
        add = PillButton("Add", "primary", 28)
        add.clicked.connect(self._add_quest)
        r1.addWidget(add)
        fl.addLayout(r1)
        r2 = QHBoxLayout()
        r2.setSpacing(6)
        self.chips = [Chip(m) for m in SUB_MUTATIONS]
        for ch in self.chips:
            r2.addWidget(ch)
        r2.addStretch(1)
        self.q_count = Stepper(1, 1, 999, 1, "×", label_width=40)
        r2.addWidget(self.q_count)
        fl.addLayout(r2)
        cl.addWidget(form)
        lay.addWidget(c)

        # Rods
        lay.addWidget(section("Rods"))
        c, cl = card()
        self.rod_list = QVBoxLayout()
        self.rod_list.setSpacing(0)
        cl.addLayout(self.rod_list)
        # Pick a rod from the Fischipedia list (type to search), then give its hotbar key.
        form = QWidget()
        fv = QVBoxLayout(form)
        fv.setContentsMargins(14, 10, 12, 10)
        fv.setSpacing(6)
        fr = QHBoxLayout()
        self.r_pick = QComboBox()
        self.r_pick.setEditable(True)
        self.r_pick.setInsertPolicy(QComboBox.NoInsert)
        self.r_pick.lineEdit().setPlaceholderText("Choose a rod, or type to search")
        self.r_pick.setMaxVisibleItems(12)
        self.r_key = QLineEdit("1")
        self.r_key.setPlaceholderText("Key")
        self.r_key.setMaxLength(9)
        self.r_key.setFixedWidth(56)
        self.r_key.setAlignment(Qt.AlignCenter)
        self.r_key.setToolTip("The hotbar key that equips this rod")
        addr = PillButton("Add", "primary", 28)
        addr.clicked.connect(self._add_rod)
        fr.addWidget(self.r_pick, 1)
        fr.addWidget(self.r_key)
        fr.addWidget(addr)
        fv.addLayout(fr)
        self.r_stats = QLabel("")
        self.r_stats.setObjectName("faint")
        self.r_stats.setWordWrap(True)
        fv.addWidget(self.r_stats)
        self.r_pick.currentTextChanged.connect(self._show_pick_stats)
        cl.addWidget(form)
        cl.addWidget(separator())
        self.catalog_btn = PillButton("Update", "secondary", 28)
        self.catalog_btn.clicked.connect(self._update_catalog)
        self.catalog_row = row("Rod list", self.catalog_btn, " ")
        cl.addWidget(self.catalog_row)
        self._load_catalog()
        cl.addWidget(separator())
        self.switch_n = Stepper(int(cfg["rods"]["switch_after_catches"]), 0, 1000, 5, " fish", "Never")
        self.switch_n.valueChanged.connect(lambda v: self._set("rods", "switch_after_catches", v))
        cl.addWidget(row("Switch rod after", self.switch_n, "Cycles through the rods above"))
        lay.addWidget(c)

        # Hotkeys
        lay.addWidget(section("Hotkeys"))
        c, cl = card()
        self.key_edits = {}
        for i, (k, label) in enumerate((("menu", "Show / hide menu"), ("pause", "Pause / resume"),
                                         ("stop", "Stop"))):
            e = QLineEdit(cfg["hotkeys"][k])
            e.setFixedWidth(90)
            e.setAlignment(Qt.AlignCenter)
            e.editingFinished.connect(lambda k=k, e=e: self._set_key(k, e))
            self.key_edits[k] = e
            if i:
                cl.addWidget(separator())
            cl.addWidget(row(label, e))
        lay.addWidget(c)
        self.key_note = QLabel("Hotkey changes apply after restarting Fischy.")
        self.key_note.setObjectName("faint")
        lay.addWidget(self.key_note)
        lay.addStretch(1)
        self._catalog_done.connect(self._on_catalog_done)
        self._catalog_progress.connect(self._on_catalog_progress)
        self.refresh()

    # -- helpers
    def _set(self, sec, key, val):
        self.app.cfg[sec][key] = val
        self.app.save_soon()
        self.changed.emit()

    def _set_key(self, k, e: QLineEdit):
        from ..keymap import key_code

        name = e.text().strip().upper()
        try:
            key_code(name)
        except ValueError:
            e.setText(self.app.cfg["hotkeys"][k])
            self.app.toast(f"Unknown key {name!r}")
            return
        e.setText(name)
        if name != self.app.cfg["hotkeys"][k]:
            self._set("hotkeys", k, name)

    def _clear(self, layout):
        while layout.count():
            it = layout.takeAt(0)
            if it.widget():
                it.widget().deleteLater()

    def _list_row(self, text: str, sub: str, on_remove) -> QWidget:
        w = QWidget()
        l = QVBoxLayout(w)
        l.setContentsMargins(0, 0, 0, 0)
        l.setSpacing(0)
        l.addWidget(separator())
        x = PillButton("Remove", "plain", 26, bold=False)
        x.clicked.connect(on_remove)
        l.addWidget(row(text, x, sub))
        return w

    def refresh(self):
        cfg = self.app.cfg
        self.quest_on.setCheckedInstant(bool(cfg["quest"]["enabled"]))
        self.autotune.setCheckedInstant(bool(cfg["rods"]["autotune"]))
        self.shake.setIndex(0 if cfg["shake"]["mode"] == "navigation" else 1, animate=False)
        self.when.setIndex(0 if cfg["quest"]["stop_when"] == "all" else 1, animate=False)
        self.switch_n.setValue(int(cfg["rods"]["switch_after_catches"]), emit=False)
        for k, e in self.key_edits.items():
            e.setText(cfg["hotkeys"][k])
        pc = cfg["progress"]
        self.progress_label.setText("On" if pc["enabled"] else "Not set up")
        self._clear(self.quest_list)
        for i, t in enumerate(cfg["quest_fish"]):
            tt = Target.from_cfg(t)
            self.quest_list.addWidget(self._list_row(tt.describe(), f"Catch {tt.count}",
                                                     lambda _=False, i=i: self._remove("quest_fish", i)))
        self._clear(self.rod_list)
        for i, r in enumerate(cfg["rod"]):
            if i:
                self.rod_list.addWidget(separator())
            x = PillButton("Remove", "plain", 26, bold=False)
            x.clicked.connect(lambda _=False, i=i: self._remove("rod", i))
            cal = PillButton("Calibrate", "secondary", 26, bold=False)
            cal.clicked.connect(lambda _=False, n=r["name"]: self.calibrate.emit(["--rod", n]))
            skip = ToggleSwitch(bool(r.get("skip_shake")))
            skip.setToolTip("Skip shake: don't press shake keys with this rod, just wait for the reel "
                            "(for rods that need no shaking, e.g. Polaris Serenade)")
            skip.toggled.connect(lambda on, i=i: self._set_rod(i, "skip_shake", on))
            skip_l = QLabel("No shake")
            skip_l.setObjectName("faint")
            box = QWidget()
            bl = QHBoxLayout(box)
            bl.setContentsMargins(0, 0, 0, 0)
            bl.setSpacing(6)
            bl.addWidget(skip_l)
            bl.addWidget(skip)
            bl.addSpacing(4)
            bl.addWidget(cal)
            bl.addWidget(x)
            from ..rodcatalog import describe, find

            info = find(getattr(self, "catalog", {}), r["name"])
            sub = f"Hotbar key {r['key']}" + (f"  ·  {describe(info)}" if info and describe(info) else "")
            self.rod_list.addWidget(row(r["name"], box, sub))
        if not cfg["rod"]:
            l = QLabel("No rods yet. Choose the one you use below. Each rod gets its own colours and tuning.")
            l.setObjectName("faint")
            l.setContentsMargins(14, 10, 14, 4)
            l.setWordWrap(True)
            self.rod_list.addWidget(l)

    def _set_rod(self, i, key, value):
        rods = self.app.cfg["rod"]
        if 0 <= i < len(rods):
            if value:
                rods[i][key] = value
            else:
                rods[i].pop(key, None)
            self.app.save_soon()

    def _remove(self, key, i):
        del self.app.cfg[key][i]
        if key == "rod":
            names = {r["name"] for r in self.app.cfg["rod"]}
            if self.app.cfg["rods"]["active"] not in names:
                self.app.cfg["rods"]["active"] = ""
            if len(names) < 2:
                self.app.cfg["rods"]["switch_after_catches"] = 0
                self.switch_n.setValue(0, emit=False)
        if key == "quest_fish" and not self.app.cfg["quest_fish"]:
            self.app.cfg["quest"]["enabled"] = False
            self.quest_on.setCheckedInstant(False)
        self.app.save_soon()
        self.refresh()
        self.changed.emit()

    def _add_quest(self):
        name = self.q_name.text().strip()
        if not name:
            self.q_name.setFocus()
            return
        muts = [m.strip() for m in self.q_mut.text().replace(";", ",").split(",") if m.strip()]
        subs = [c.text() for c in self.chips if c.isChecked()]
        self.app.cfg["quest_fish"].append({"name": name, "mutations": muts, "sub_mutations": subs,
                                           "count": self.q_count.value()})
        self.app.cfg["quest"]["enabled"] = True
        self.quest_on.setCheckedInstant(True)
        self.q_name.clear()
        self.q_mut.clear()
        for c in self.chips:
            c.setChecked(False)
        self.q_count.setValue(1, emit=False)
        self.app.save_soon()
        self.refresh()
        self.changed.emit()
        if len(self.app.cfg["quest"]["region"]) != 4:
            self.app.toast("Now calibrate the catch popup so it can read fish names")

    # -- rod catalogue
    def _load_catalog(self):
        from ..rodcatalog import load_catalog

        self.catalog = load_catalog()
        names = [r["name"] for r in self.catalog["rods"]]
        keep = self.r_pick.currentText()
        self.r_pick.blockSignals(True)
        self.r_pick.clear()
        self.r_pick.addItems(names)
        self.r_pick.setCurrentIndex(-1)
        self.r_pick.setEditText(keep)
        self.r_pick.blockSignals(False)
        comp = QCompleter(names, self.r_pick)
        comp.setCaseSensitivity(Qt.CaseInsensitive)
        comp.setFilterMode(Qt.MatchContains)
        comp.popup().setStyleSheet(self.r_pick.view().styleSheet())
        self.r_pick.setCompleter(comp)
        src = self.catalog.get("source", "bundled")
        when = self.catalog.get("fetched", "")
        where = "the list that came with Fischy" if src == "bundled" else f"{src}, {when}"
        if self.catalog.get("rod_pages_read"):
            where += f", stats from {self.catalog['rod_pages_read']} rod pages"
        self.catalog_row.sub_label.setText(f"{len(names)} rods from {where}")
        self._show_pick_stats(self.r_pick.currentText())

    def _show_pick_stats(self, name: str):
        from ..rodcatalog import describe, find

        rod = find(self.catalog, name) if name else None
        text = describe(rod) if rod else ""
        if rod and not text:
            text = "Stats appear after you update the rod list from Fischipedia"
        self.r_stats.setText(text)
        self.r_stats.setVisible(bool(text))

    def _update_catalog(self):
        import threading

        from ..rodcatalog import fetch_catalog

        self.catalog_btn.setEnabled(False)
        self.catalog_btn.setText("Updating…")

        def work():
            try:
                data = fetch_catalog(progress=self._catalog_progress.emit)
                self._catalog_done.emit(f"Got {len(data['rods'])} rods from {data['source']}, "
                                        f"stats from {data.get('rod_pages_read', 0)} rod pages", True)
            except Exception as e:
                self._catalog_done.emit(f"Couldn't reach Fischipedia: {str(e)[:120]}", False)

        threading.Thread(target=work, daemon=True).start()

    def _on_catalog_progress(self, done: int, total: int, msg: str):
        self.catalog_btn.setText(f"{done}/{total}" if total else "Updating…")
        self.catalog_row.sub_label.setText(msg + (f"  ({done} of {total})" if total else ""))

    def _on_catalog_done(self, msg: str, ok: bool):
        self.catalog_btn.setEnabled(True)
        self.catalog_btn.setText("Update")
        if ok:
            self._load_catalog()
            self.refresh()
        self.app.toast(msg, color=theme.GREEN if ok else theme.ORANGE)

    def _add_rod(self):
        from ..keymap import key_code
        from ..rodcatalog import find

        typed = self.r_pick.currentText().strip()
        key = self.r_key.text().strip().upper()
        if not typed or not key:
            (self.r_pick if not typed else self.r_key).setFocus()
            return
        known = find(self.catalog, typed)
        name = known["name"] if known else typed  # use the wiki's spelling when we know the rod
        try:
            key_code(key)
        except ValueError:
            self.app.toast(f"Unknown key {key!r}. Use a hotbar number like 1")
            return
        if any(r["name"].lower() == name.lower() for r in self.app.cfg["rod"]):
            self.app.toast("That rod is already in your list")
            return
        self.app.cfg["rod"].append({"name": name, "key": key})
        if not self.app.cfg["rods"]["active"]:
            self.app.cfg["rods"]["active"] = name
        self.r_pick.setCurrentIndex(-1)
        self.r_pick.setEditText("")
        self.r_key.setText("1")
        self.app.save_soon()
        self.refresh()
        self.changed.emit()
        if not known:
            self.app.toast(f"Added {name}. It isn't in the Fischipedia list, so it has no stats")


# --------------------------------------------------------------------------- More
class MorePage(QWidget):
    quit_requested = Signal()

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.setObjectName("page")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        body, lay = _page()
        outer.addWidget(body)

        about = QHBoxLayout()
        about.setSpacing(14)
        about.addWidget(Logo(56))
        tl = QVBoxLayout()
        tl.setSpacing(0)
        t = QLabel("Fischy")
        t.setObjectName("title")
        v = QLabel(f"Version {__version__}  ·  reads the screen, never the game's memory")
        v.setObjectName("subtitle")
        tl.addWidget(t)
        tl.addWidget(v)
        about.addLayout(tl, 1)
        lay.addLayout(about)

        c, cl = card()
        items = (
            ("Check setup", "See what was detected and anything that's missing", "Check", self._doctor),
            ("Test screenshot", "Shows where it looks for the reel and shake buttons", "Take", self._screenshot),
            ("Config file", "Every setting, with notes", "Open", self._open_config),
            ("Update", "Get the newest version from GitHub", "Update", self._update),
        )
        for i, (title, sub, btn, fn) in enumerate(items):
            if i:
                cl.addWidget(separator())
            b = PillButton(btn, "secondary", 30)
            b.clicked.connect(fn)
            cl.addWidget(row(title, b, sub))
        lay.addWidget(c)

        self.output = QLabel("")
        self.output.setObjectName("mono")
        self.output.setWordWrap(True)
        self.output.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.out_card, ol = card()
        ol.setContentsMargins(14, 10, 14, 10)
        ol.addWidget(self.output)
        self.out_card.hide()
        lay.addWidget(self.out_card)

        q = PillButton("Quit Fischy", "danger", 36)
        q.clicked.connect(self.quit_requested)
        lay.addWidget(q)
        self.proc: QProcess | None = None

    def _run(self, args: list[str], title: str, after=None):
        if self.proc and self.proc.state() != QProcess.NotRunning:
            return
        self.output.setText(f"{title}…")
        self.out_card.show()
        self.app.relayout()
        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        buf = []

        def read():
            buf.append(bytes(self.proc.readAll()).decode("utf-8", "replace"))
            text = "".join(buf).strip().splitlines()
            self.output.setText("\n".join(text[-14:]))
            self.app.relayout()

        def done(*_):
            read()
            if after:
                after()

        self.proc.readyRead.connect(read)
        self.proc.finished.connect(done)
        self.proc.start(sys.executable, ["-m", "fischmacro", *args])

    def _doctor(self):
        self._run(["doctor"], "Checking")

    def _screenshot(self):
        path = os.path.expanduser("~/fisch-macro-capture.png")

        def open_it():
            if os.path.exists(path):
                _open(path)

        self.app.hide_island()
        QTimer.singleShot(450, lambda: self._run(["test-capture", "--delay", "0", "--out", path],
                                                 "Taking a screenshot", after=lambda: (open_it(),
                                                                                       self.app.show_island())))

    def _open_config(self):
        self.app.save_now()
        _open(str(self.app.cfg_path))

    def _update(self):
        self._run(["update"], "Updating")


def _open(path: str):
    try:
        subprocess.Popen(["xdg-open", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


def _bold(size=13):
    return font(size, QFont.DemiBold)
