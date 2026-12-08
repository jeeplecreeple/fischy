"""Offscreen tests for the Fischy app: builds the real window and drives it."""
import os
import random
import sys
import tempfile
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["XDG_RUNTIME_DIR"] = tempfile.mkdtemp()
os.environ["XDG_CACHE_HOME"] = tempfile.mkdtemp()  # use the bundled rod list
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtCore import QCoreApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from fischmacro import config as C  # noqa: E402
from fischmacro.gui import theme  # noqa: E402

try:
    from test_sim import FakeGame  # noqa: E402
except ImportError:  # run from another directory
    FakeGame = None


@pytest.fixture(scope="module")
def app():
    a = QApplication.instance() or QApplication([])
    a.setStyleSheet(theme.QSS)
    return a


def _pump(seconds: float):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QCoreApplication.processEvents()
        time.sleep(0.01)


@pytest.fixture
def island(app, tmp_path):
    from fischmacro.gui.app import Island

    w = Island(tmp_path / "config.toml")
    w.show()
    yield w
    w.engine.stop()
    w.hotkeys and w.hotkeys.stop()
    w.pill.hide()
    w.server.close()
    w.close()
    w.deleteLater()
    _pump(0.05)


def test_tabs_open_and_close(island):
    assert island.active_tab == -1 and island.panel.height() == 0
    for i in (0, 1, 2):
        island.open_tab(i)
        _pump(0.7)
        assert island.stack.current == i
        assert island.panel.height() > 200
        assert island.stack.pages[i].isVisible()
    island.open_tab(-1)
    _pump(0.6)
    assert island.panel.height() == 0 and not island.panel.isVisible()


def test_settings_add_quest_and_rod_saves_config(island):
    s = island.settings
    s.q_name.setText("Pike")
    s.q_mut.setText("Albino, Mossy")
    s.chips[2].setChecked(True)  # Shiny
    s.q_count.setValue(2)
    s._add_quest()
    assert s.r_pick.count() > 100  # the bundled Fischipedia rod list
    s.r_pick.setEditText("lucky rod")  # typed loosely
    assert "Luck 177%" in s.r_stats.text()
    s.r_key.setText("2")
    s._add_rod()
    island.save_now()
    cfg, _ = C.load(island.cfg_path)
    assert cfg["quest_fish"] == [{"name": "Pike", "mutations": ["Albino", "Mossy"], "sub_mutations": ["Shiny"],
                                  "count": 2}]
    assert cfg["quest"]["enabled"] is True
    assert cfg["rod"] == [{"name": "Lucky Rod", "key": "2"}] and cfg["rods"]["active"] == "Lucky Rod"
    assert island.play.rod_row.isVisibleTo(island.play)  # Play page offers the rod now
    s._remove("rod", 0)
    assert island.cfg["rods"]["active"] == ""


@pytest.mark.skipif(FakeGame is None, reason="needs tests/test_sim.py")
def test_engine_runs_the_macro_in_the_background(island):
    """Start fishing from the app against the simulated game and let it reach its target."""
    game = FakeGame(random.Random(11))
    cfg = island.cfg
    cfg["general"].update(start_delay=0, after_catch_delay=0.05, target_fish=2)
    cfg["cast"].update(hold_seconds=0.05, wait_after_cast=0.05, bite_timeout=5)
    cfg["shake"]["interval"] = 0.02
    cfg["rods"]["autotune"] = False
    done = []
    island.engine.finished.connect(done.append)
    island.engine.start(cfg, open_backends=lambda c: (game, game))
    end = time.monotonic() + 30
    while not done and time.monotonic() < end:
        _pump(0.1)
    assert done == ["target reached"]
    assert island.engine.stats()["caught"] == 2
    assert island.state == "idle"
    assert any("Caught #2" in line for line in island.play.lines)


def test_hotkeys_accept_extra_keys():
    from fischmacro.hotkeys import Hotkeys

    fired = []
    hk = Hotkeys("F7", "F8", lambda: fired.append("pause"), lambda: fired.append("stop"),
                 extra={"F6": lambda: fired.append("menu")})
    hk._fire(64)  # F6
    hk._fire(65)  # F7
    hk._fire(66)  # F8
    assert fired == ["menu", "pause", "stop"]


def test_rod_list_update_uses_downloaded_list(island, monkeypatch):
    from fischmacro import rodcatalog

    def fake_fetch(progress=None):
        progress and progress(1, 1, "Reading rod pages")
        data = {"source": "Fischipedia", "fetched": "2026-12-08",
                "rods": [{"name": "Brand New Rod", "luck": 300, "lure_speed": 50}]}
        rodcatalog.save_catalog(data)
        return data

    monkeypatch.setattr(rodcatalog, "fetch_catalog", fake_fetch)
    s = island.settings
    try:
        s._update_catalog()
        end = time.monotonic() + 5
        while s.r_pick.count() != 1 and time.monotonic() < end:
            _pump(0.05)
        assert s.r_pick.itemText(0) == "Brand New Rod"
        assert "Fischipedia" in s.catalog_row.sub_label.text()
    finally:
        rodcatalog.cache_path().unlink(missing_ok=True)
