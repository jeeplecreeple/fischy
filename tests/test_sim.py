"""Offline tests: run the real macro loop against a simulated Fisch screen.

    python -m pytest tests/   (or just: python tests/test_sim.py)
"""
import math
import random
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fischmacro import config as C  # noqa: E402
from fischmacro.control import Control  # noqa: E402
from fischmacro.macro import Macro  # noqa: E402
from fischmacro.vision import ReelController, find_shake_buttons, read_reel  # noqa: E402

W, H = 1920, 1080
BG = (40, 60, 120)  # BGR dark-blue track


class FakeGame:
    """Simulates cast -> shakes -> reel minigame with simple bar physics."""

    def __init__(self, rng, fish_speed=1.0):
        self.rng = rng
        self.fish_speed = fish_speed
        self.reset()

    def reset(self):
        self.state = "idle"
        self.mouse = False
        self.t_state = time.monotonic()
        self.shakes_needed = 0
        self.inside_frames = 0
        self.frames = 0
        self.result = []

    # --- input side
    def mouse_down(self):
        self.mouse = True
        if self.state == "idle":
            self._go("casting")

    def mouse_up(self):
        if self.mouse and self.state == "casting":
            self._go("shaking")
            self.shakes_needed = self.rng.randint(2, 5)
        self.mouse = False

    def key_tap(self, name, hold=0.0):
        if name == "ENTER" and self.state == "shaking":
            self.shakes_needed -= 1
            if self.shakes_needed <= 0:
                self._start_reel()

    def click(self, x, y):
        if self.state == "shaking" and math.dist((x, y), self.button) < 50:
            self.key_tap("ENTER")
            self.button = (self.rng.randint(500, 1400), self.rng.randint(250, 650))

    def move(self, x, y):
        pass

    def close(self):
        pass

    def _go(self, s):
        self.state = s
        self.t_state = time.monotonic()

    def _start_reel(self):
        self._go("reel")
        self.track_w = 773
        self.bar_w = 180
        self.bar_x = 300.0
        self.bar_v = 0.0
        self.fish_x = 400.0
        self.fish_target = 400.0
        self.progress = 0.3
        self.last = time.monotonic()

    def _step(self):
        now = time.monotonic()
        dt = min(now - self.last, 0.05)
        self.last = now
        acc = 1400.0 if self.mouse else -1400.0
        self.bar_v = max(-700, min(700, self.bar_v + acc * dt))
        self.bar_x += self.bar_v * dt
        if self.bar_x < 0:
            self.bar_x, self.bar_v = 0, 0
        if self.bar_x > self.track_w - self.bar_w:
            self.bar_x, self.bar_v = self.track_w - self.bar_w, 0
        if abs(self.fish_x - self.fish_target) < 5 or self.rng.random() < 0.01:
            self.fish_target = self.rng.uniform(10, self.track_w - 10)
        step = 260 * self.fish_speed * dt
        self.fish_x += max(-step, min(step, self.fish_target - self.fish_x))
        inside = self.bar_x <= self.fish_x <= self.bar_x + self.bar_w
        self.frames += 1
        self.inside_frames += inside
        self.progress += (0.35 if inside else -0.25) * dt
        if self.progress >= 1 or self.progress <= 0:
            self.result.append((self.progress >= 1, self.inside_frames / max(self.frames, 1)))
            self._go("idle")
            self.inside_frames = self.frames = 0

    # --- capture side
    monitor = (0, 0, W, H)
    virtual = (0, 0, W, H)
    name = "fake"
    button = (900, 400)

    def grab(self, region):
        x, y, w, h = region
        img = np.zeros((h, w, 3), np.uint8)
        img[:] = (30, 90, 30)
        if self.state == "reel":
            self._step()
        rx, ry, rw, rh = C.resolve_region([], C.DEFAULT_REEL_FRACTION, self.monitor)
        if self.state == "reel" and (x, y, w, h) == (rx, ry, rw, rh):
            img[:] = BG
            b0, b1 = int(self.bar_x), int(self.bar_x + self.bar_w)
            img[:, b0:b1] = (241, 241, 241)
            f = int(self.fish_x)
            img[2:-2, max(0, f - 2): f + 3] = (91, 75, 67)  # BGR of [67,75,91]
        if self.state == "shaking":
            bx, by = self.button[0] - x, self.button[1] - y
            yy, xx = np.ogrid[:h, :w]
            img[(xx - bx) ** 2 + (yy - by) ** 2 < 45 ** 2] = (250, 250, 250)
        return img

    def grab_monitor(self):
        return self.grab(self.monitor)


def _cfg(**over):
    import copy

    cfg = copy.deepcopy(C.DEFAULTS)
    cfg["general"].update(start_delay=0, after_catch_delay=0.05, target_fish=5)
    cfg["cast"].update(hold_seconds=0.05, wait_after_cast=0.05, bite_timeout=5)
    cfg["shake"]["interval"] = 0.02
    for k, v in over.items():
        sec, key = k.split("__")
        cfg[sec][key] = v
    return cfg


def test_read_reel_synthetic():
    img = np.zeros((30, 773, 3), np.uint8)
    img[:] = BG
    img[:, 200:380] = (241, 241, 241)
    img[3:-3, 298:303] = (91, 75, 67)
    r = read_reel(img, C.DEFAULTS["reel"])
    assert r.present and abs(r.bar[0] - 200) <= 1 and abs(r.bar[1] - 379) <= 1
    assert abs(r.fish - 300) <= 1
    empty = np.zeros((30, 773, 3), np.uint8)
    assert not read_reel(empty, C.DEFAULTS["reel"]).present


def test_shake_detection():
    img = np.zeros((499, 1125, 3), np.uint8)
    yy, xx = np.ogrid[:499, :1125]
    img[(xx - 600) ** 2 + (yy - 250) ** 2 < 45 ** 2] = 250
    found = find_shake_buttons(img, C.DEFAULTS["shake"])
    assert found and abs(found[0][0] - 600) < 3 and abs(found[0][1] - 250) < 3


def _controller_sim(seed=1, drop_p=0.0, burst=0, n=6000, deadzone=0.15, lookahead=0.15):
    """Pure physics sim, no screen. Returns the fraction of time the fish was inside the bar.

    With drop_p > 0, the fish marker goes missing for `burst` frames at a time.
    """
    rng = random.Random(seed)
    ctrl = ReelController(deadzone, lookahead)
    bar_x, bar_v, bw, tw = 300.0, 0.0, 180, 773
    fish, target = 400.0, 400.0
    inside = hidden = 0
    dt = 1 / 100
    for i in range(n):
        t = i * dt
        if hidden <= 0 and rng.random() < drop_p:
            hidden = burst
        seen = None if hidden > 0 else fish
        hidden -= 1
        hold = ctrl.update(t, (bar_x, bar_x + bw), seen, tw)
        bar_v = max(-700, min(700, bar_v + (1400 if hold else -1400) * dt))
        bar_x = min(max(bar_x + bar_v * dt, 0), tw - bw)
        if bar_x in (0, tw - bw):
            bar_v = 0
        if abs(fish - target) < 5 or rng.random() < 0.01:
            target = rng.uniform(10, tw - 10)
        fish += max(-2.6, min(2.6, target - fish))
        inside += bar_x <= fish <= bar_x + bw
    return inside / n


def test_controller_tracks_fish():
    ratio = _controller_sim()
    print(f"controller: fish inside bar {ratio:.1%}")
    assert ratio > 0.9


def test_controller_keeps_tracking_when_fish_drops_out():
    """The fish marker vanishes for 0.4 s at a time. Holding its last position scored ~59%."""
    ratio = sum(_controller_sim(seed, drop_p=0.03, burst=40) for seed in range(3)) / 3
    print(f"controller with dropouts: fish inside bar {ratio:.1%}")
    assert ratio > 0.8


def _run_macro(cfg, game):
    log_lines = []
    import tempfile

    ctl = Control(Path("/tmp/fisch-test.ctl"))
    tune = Path(tempfile.mkdtemp()) / "tuning.toml"
    m = Macro(cfg, game, game, ctl, lambda s: log_lines.append(s), tuning_path=tune)
    reason = m.run()
    return m, reason, log_lines


def test_full_loop_navigation():
    game = FakeGame(random.Random(2))
    m, reason, log = _run_macro(_cfg(), game)
    wins = [r for r in game.result if r[0]]
    print(f"navigation: reason={reason}, caught={m.caught}, escaped={m.escaped}, "
          f"real wins={len(wins)}/{len(game.result)}, inside={[f'{r[1]:.0%}' for r in game.result]}")
    assert reason == "target reached" and m.caught == 5
    assert len(wins) == len(game.result)


def test_full_loop_click_shake():
    game = FakeGame(random.Random(3))
    m, reason, _ = _run_macro(_cfg(shake__mode="click", general__target_fish=3), game)
    assert reason == "target reached" and m.caught == 3


def test_stop_on_no_bites():
    game = FakeGame(random.Random(4))
    game.key_tap = lambda *a, **k: None  # shakes never land -> never bites
    cfg = _cfg(general__max_failed_casts=2, cast__bite_timeout=0.3)
    m, reason, _ = _run_macro(cfg, game)
    assert "without a bite" in reason and m.caught == 0


def test_escapes_are_not_counted():
    """A bar that runs away from the fish loses every reel: those must count as escapes."""
    game = FakeGame(random.Random(5))
    cfg = _cfg(reel__invert=True, general__max_minutes=0.12, general__target_fish=0)
    m, reason, _ = _run_macro(cfg, game)
    wins = sum(1 for r in game.result if r[0])
    losses = len(game.result) - wins
    print(f"escapes: caught={m.caught} escaped={m.escaped} real wins={wins} losses={losses}")
    assert reason == "time limit" and losses >= 1
    assert m.caught == wins and m.escaped >= losses


def test_autotune_improves_bad_settings():
    """Start from settings that track badly; the tuner should find better ones."""
    from fischmacro.rods import AutoTuner

    tuner = AutoTuner({"lookahead": 0.02, "deadzone": 0.03}, reels_per_trial=3, rng=random.Random(7))
    start = _controller_sim(seed=100, n=1500, **tuner.params())
    for reel in range(150):
        tuner.record(_controller_sim(seed=reel, n=1500, **tuner.params()))
    end = _controller_sim(seed=100, n=1500, **tuner.best)
    print(f"autotune: {start:.1%} -> {end:.1%} with {tuner.best}")
    assert end > start + 0.03
    state = tuner.state()
    again = AutoTuner({"lookahead": 0.1, "deadzone": 0.1}, state)
    assert again.best == tuner.best  # learned values carry over to the next run


def test_rods_switch_after_catches():
    game = FakeGame(random.Random(6))
    keys = []
    real_tap = game.key_tap
    game.key_tap = lambda name, hold=0.0: (keys.append(name), real_tap(name, hold))
    cfg = _cfg(general__target_fish=5, rods__switch_after_catches=2, rods__equip_delay=0.05,
               rods__active="Basic")
    cfg["rod"] = [{"name": "Basic", "key": "1"}, {"name": "Rapid", "key": "2", "lookahead": 0.12}]
    assert not C.validate(cfg)
    m, reason, log = _run_macro(cfg, game)
    assert reason == "target reached" and m.caught == 5
    switches = [k for k in keys if k in ("1", "2")]
    print(f"rod keys pressed: {switches}")
    assert switches == ["2", "1"]  # Basic -> Rapid after 2, Rapid -> Basic after 4
    assert any("Switching to Rapid" in line for line in log)


def test_rod_config_validation():
    import copy

    cfg = copy.deepcopy(C.DEFAULTS)
    cfg["rod"] = [{"name": "Basic", "key": "1"}]
    cfg["rods"]["active"] = "Nope"
    cfg["rods"]["switch_after_catches"] = 3
    errs = " ".join(C.validate(cfg))
    assert "no [[rod]] with that name" in errs and "fewer than two" in errs


def test_quest_matching():
    from fischmacro.quest import Quest, Target, fuzzy_contains

    t = Target.from_cfg({"name": "Pike", "mutations": ["Albino"], "sub_mutations": ["Shiny"], "count": 2})
    assert t.matches("You caught a Shiny Albino Pike!")
    assert t.matches("Shiny A1bino Pike (2.4kg)")  # OCR slip in a long word
    assert not t.matches("Albino Pike")  # missing Shiny
    assert not t.matches("Shiny Abyssal Pike")
    assert not fuzzy_contains("Bag Pike", "Big")  # short words must be exact
    assert fuzzy_contains("ShinyAlbinoPike", "Albino")  # glued words
    q = Quest([{"name": "Pike", "count": 2}, {"name": "Great White Shark"}], "all")
    q.record("Pike")
    q.record("Great Whlte Shark")
    assert not q.complete
    q.record("Mossy Pike")
    assert q.complete, q.progress()


def test_quest_ocr_reads_popup():
    """Render popup-like text and read it back with the real Tesseract, if installed."""
    import shutil

    import cv2

    from fischmacro.quest import Target, ocr_text

    if not shutil.which("tesseract"):
        print("tesseract not installed, skipping")
        return
    img = np.zeros((60, 520, 3), np.uint8)
    img[:] = (60, 40, 30)
    cv2.putText(img, "Sparkling Albino Pike", (10, 42), cv2.FONT_HERSHEY_DUPLEX, 1.1, (255, 255, 255), 2)
    text = ocr_text(img)
    print(f"ocr: {text!r}")
    assert Target.from_cfg({"name": "Pike", "mutations": ["Albino"], "sub_mutations": ["Sparkling"]}).matches(text)


def test_quest_stops_the_run():
    game = FakeGame(random.Random(8))
    popups = iter(["Mossy Bass", "Albino Pike", "Pike", "Shiny Albino Pike"] + ["Trout"] * 20)
    cfg = _cfg(general__target_fish=0, quest__enabled=True, quest__region=[100, 100, 300, 40],
               quest__read_delay=0.01, quest__read_tries=1, quest__watch_seconds=0,
               quest__watch_always=False)
    cfg["quest_fish"] = [{"name": "Pike", "mutations": ["Albino"], "count": 2}]
    assert not C.validate(cfg)
    log_lines = []
    import tempfile

    m = Macro(cfg, game, game, Control(Path("/tmp/fisch-test.ctl")), log_lines.append,
              tuning_path=Path(tempfile.mkdtemp()) / "t.toml", ocr=lambda img: next(popups))
    reason = m.run()
    print(f"quest: {reason}, caught {m.caught}")
    assert reason.startswith("quest complete") and m.caught == 4


def test_config_roundtrip(tmp_path=None):
    import copy
    import tempfile

    d = Path(tempfile.mkdtemp())
    p = d / "config.toml"
    cfg = copy.deepcopy(C.DEFAULTS)
    cfg["reel"]["region"] = [1, 2, 3, 4]
    cfg["rod"] = [{"name": "Rapid Rod", "key": "2", "fish_color": [1, 2, 3]}]
    cfg["rods"]["active"] = "Rapid Rod"
    cfg["quest_fish"] = [{"name": "Pike", "mutations": ["Albino"], "sub_mutations": [], "count": 2}]
    cfg["rod"].append({"name": "Plain", "key": "3"})  # short entries are the ones tomli_w inlines
    C.save(cfg, p)
    loaded, _ = C.load(p)
    assert loaded == cfg
    assert not C.validate(loaded)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            t = time.monotonic()
            fn()
            print(f"PASS {name} ({time.monotonic() - t:.1f}s)")


def test_stops_when_capture_is_black():
    game = FakeGame(random.Random(5))
    game.grab_monitor = lambda: np.zeros((50, 50, 3), np.uint8)
    taps = []
    game.key_tap = lambda name, hold=0.0: taps.append(name)
    m, reason, _ = _run_macro(_cfg(), game)
    assert reason == "the screen capture is black" and taps == []


def test_no_input_while_other_window_focused():
    game = FakeGame(random.Random(6))
    taps = []
    real_tap = game.key_tap

    class Focus:
        state = False  # another app has focus

        def game_focused(self):
            return self.state

    focus = Focus()

    def tap(name, hold=0.0):
        assert focus.state is not False, "typed into another app"
        taps.append(name)
        real_tap(name, hold)

    game.key_tap = tap
    import threading
    threading.Timer(0.6, lambda: setattr(focus, "state", True)).start()  # user clicks back into Roblox
    cfg = _cfg(general__target_fish=1)
    log_lines = []
    m = Macro(cfg, game, game, Control(Path("/tmp/fisch-test.ctl")), log_lines.append)
    m.focus = focus
    assert m.run() == "target reached" and taps
    assert any("isn't the focused window" in s for s in log_lines)


def _serenade_like(bar_x, bar_w, fish_x, w=1200, h=60):
    """Gradient bar with an icon in its middle, on a dark track close to the fish's colour."""
    img = np.zeros((h, w, 3), np.uint8)
    img[:] = (46, 26, 8)  # BGR dark navy track
    top, bottom = np.array([241, 227, 77]), np.array([199, 115, 5])  # BGR cyan -> blue
    grad = (top + (bottom - top) * np.linspace(0, 1, h)[:, None]).astype(np.uint8)
    img[:, bar_x:bar_x + bar_w] = grad[:, None, :]
    c = bar_x + bar_w // 2
    img[h // 4:, c - 50:c + 50] = (240, 212, 65)  # the butterfly icon
    img[h // 3: 2 * h // 3, bar_x + 40: bar_x + 70] = (38, 23, 2)  # the arrow, fish-coloured
    img[:, fish_x:fish_x + 6] = (40, 23, 1)
    return img


def test_gradient_bar_after_calibration():
    import copy

    from fischmacro.vision import column_profile, fit_fish_tolerance

    rc = copy.deepcopy(C.DEFAULTS["reel"])
    sample = _serenade_like(100, 700, 300)
    assert not read_reel(sample, rc).present  # one bar colour can't match a gradient
    rc["bar_profile"] = column_profile(sample, 150)
    rc["bar_color"] = [77, 227, 241]
    rc["fish_color"] = [1, 23, 40]
    rc["fish_tolerance"] = fit_fish_tolerance(sample, rc["fish_color"], 302)
    for bar_x, fish_x in ((100, 300), (50, 900), (450, 200), (400, 1150), (0, 360)):
        r = read_reel(_serenade_like(bar_x, 700, fish_x), rc)
        assert r.present and abs(r.bar[0] - bar_x) <= 2 and abs(r.bar[1] - (bar_x + 699)) <= 2, r.describe()
        assert r.fish is not None and abs(r.fish - (fish_x + 2.5)) <= 2, r.describe()


def test_auto_calibration_finds_bar_and_fish():
    import copy

    from fischmacro.vision import auto_detect_reel

    base = copy.deepcopy(C.DEFAULTS["reel"])
    classic = np.zeros((30, 773, 3), np.uint8)
    classic[:] = BG
    classic[:, 200:380] = (241, 241, 241)
    classic[3:-3, 298:303] = (91, 75, 67)
    for img, bar, fish in ((classic, (200, 379), 300), (_serenade_like(100, 700, 400), (100, 799), 402.5)):
        found = auto_detect_reel(img, base)
        assert found, "auto-calibration found nothing"
        r = read_reel(img, dict(base, **found))
        assert abs(r.bar[0] - bar[0]) <= 2 and abs(r.bar[1] - bar[1]) <= 2, r.describe()
        assert abs(r.fish - fish) <= 2, r.describe()
    blank = np.zeros((30, 773, 3), np.uint8)
    blank[:] = BG
    assert auto_detect_reel(blank, base) is None


def test_split_catch_lines():
    from fischmacro.quest import new_catches, split_catches

    assert split_catches("You just caught a Frilled Shark at 7kg! (1/8) Extra! You just caught a Pike at 2kg!") == [
        "a Frilled Shark at 7kg!", "a Pike at 2kg!"]
    assert split_catches("noise You just caught a Shiny Pike at 2kg! (1/3) SS ee") == ["a Shiny Pike at 2kg!"]
    assert split_catches("Frilled Shark") == ["Frilled Shark"]
    assert new_catches(["a Pike at 2kg!"], ["a Pike at 2kg!", "a Pike at 3kg!"]) == ["a Pike at 3kg!"]
    assert new_catches(["a Pike at 2kg!"], ["a Pike at 2kg!"]) == []


def test_passive_extra_fish_counts_for_the_quest():
    game = FakeGame(random.Random(9))
    first = "You just caught a Albino Pike at 2kg! (1/8)"
    both = first + " Extra! You just caught a Albino Pike at 4kg!"
    reads = iter([first, first, both, both] + ["You just caught a Trout at 1kg!"] * 50)
    cfg = _cfg(general__target_fish=0, quest__enabled=True, quest__region=[100, 100, 300, 40],
               quest__read_delay=0.01, quest__read_tries=1, quest__watch_seconds=2,
               quest__watch_always=False)
    cfg["quest_fish"] = [{"name": "Pike", "mutations": ["Albino"], "count": 2}]
    log_lines = []
    import tempfile

    m = Macro(cfg, game, game, Control(Path("/tmp/fisch-test.ctl")), log_lines.append,
              tuning_path=Path(tempfile.mkdtemp()) / "t.toml", ocr=lambda img: next(reads))
    reason = m.run()
    assert reason.startswith("quest complete") and m.caught == 2, (reason, m.caught)
    assert any("Another catch line" in s for s in log_lines)


def test_catch_text_reads_in_a_big_box():
    import shutil

    import cv2
    import pytest

    from fischmacro.quest import ocr_text, split_catches

    if not shutil.which("tesseract"):
        pytest.skip("tesseract not installed")
    rng = np.random.default_rng(3)
    img = cv2.GaussianBlur(rng.integers(0, 160, (420, 1600, 3), dtype=np.uint8), (9, 9), 0)

    def draw(text, y):
        (tw, _), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_DUPLEX, 1.2, 2)
        x = (1600 - tw) // 2
        cv2.putText(img, text, (x, y), cv2.FONT_HERSHEY_DUPLEX, 1.2, (0, 0, 0), 7, cv2.LINE_AA)
        cv2.putText(img, text, (x, y), cv2.FONT_HERSHEY_DUPLEX, 1.2, (255, 255, 255), 2, cv2.LINE_AA)

    draw("You just caught a Shiny Sparkling Albino Frilled Shark at 7kg! (1/8)", 200)
    draw("Extra! You just caught a Pike at 2kg! (1/3)", 250)
    lines = split_catches(ocr_text(img))
    assert len(lines) == 2, lines
    assert "Frilled" in lines[0] and "Pike" in lines[1]


def test_passive_fish_between_reels_counts():
    """A passive catch can pop up at any time, e.g. while waiting for a bite."""
    game = FakeGame(random.Random(10))
    t0 = time.monotonic()

    def ocr(_img):
        # A passive Albino Pike shows up ~0.3 s in and stays up for 3 s; reel catches are Trout.
        if 0.3 <= time.monotonic() - t0 <= 3.3:
            return "Extra! You just caught a Albino Pike at 4kg!"
        return "You just caught a Trout at 1kg!"

    cfg = _cfg(general__target_fish=0, general__max_minutes=0.15, quest__enabled=True,
               quest__region=[100, 100, 300, 40], quest__read_delay=0.01, quest__read_tries=1,
               quest__watch_seconds=0.2, quest__poll_seconds=0.2)
    cfg["quest_fish"] = [{"name": "Pike", "mutations": ["Albino"], "count": 1}]
    log_lines = []
    import tempfile

    m = Macro(cfg, game, game, Control(Path("/tmp/fisch-test.ctl")), log_lines.append,
              tuning_path=Path(tempfile.mkdtemp()) / "t.toml", ocr=ocr)
    reason = m.run()
    assert reason.startswith("quest complete"), reason
    # Read many times while it was up, counted once.
    assert sum("Albino Pike" in s and s.startswith("Catch popup") for s in log_lines) == 1


def test_standard_bar_found_with_custom_rod_colours():
    """Colours calibrated on a custom bar (Polaris Serenade) must not hide the normal white bar."""
    rc = dict(C.DEFAULTS["reel"], bar_color=[60, 200, 230], fish_color=[1, 23, 40], fish_tolerance=6,
              bar_profile=[[60, 200, 230]] * 30)
    img = np.zeros((30, 773, 3), np.uint8)
    img[:] = BG
    img[:, 200:380] = (241, 241, 241)
    img[3:-3, 298:303] = (91, 75, 67)
    r = read_reel(img, rc)
    assert r.present and abs(r.bar[0] - 200) <= 1 and abs(r.fish - 300) <= 1
    assert not read_reel(img, dict(rc, standard_fallback=False)).present


def test_progress_bar_auto_detect():
    from fischmacro.vision import auto_detect_progress, progress_fraction

    shot = np.zeros((300, 900, 3), np.uint8)
    shot[:] = (90, 70, 60)
    shot[100:130, 50:850] = BG  # reel
    shot[150:155, 200:700] = (20, 20, 25)  # empty part
    shot[150:155, 200:330] = (240, 240, 240)  # filled part
    found = auto_detect_progress(shot, [1050, 1100, 800, 30], offset=(1000, 1000))
    assert found, "progress bar not found"
    (x, y, w, h), fill = found
    assert abs(x - 1200) <= 1 and abs(y - 1150) <= 1 and abs(w - 500) <= 2 and h == 5
    crop = shot[y - 1000: y - 1000 + h, x - 1000: x - 1000 + w]
    assert abs(progress_fraction(crop, {"fill_color": fill, "tolerance": 40}) - 0.26) < 0.02


def test_popup_turns_a_wrong_escape_into_a_catch():
    """No quest, but the popup area is set: a reel scored as an escape that the game says was
    caught is counted as a catch. A passive "Extra!" line alone is not."""
    game = FakeGame(random.Random(5))
    names = ["Trout", "Pike", "Carp", "Bass", "Perch", "Salmon", "Eel", "Cod"]

    def ocr(_img):
        # Each reel ends with a different fish; one popup also gets a passive "Extra!" line.
        if game.state == "idle" and game.result and game.result[-1][0] is False:
            k = len(game.result)
            text = f"You just caught a {names[k % len(names)]} at {k}kg! (1/8)"
            return text + (" Extra! You just caught a Goldfish at 9kg!" if k == 2 else "")
        return ""

    cfg = _cfg(reel__invert=True, general__max_minutes=0.12, general__target_fish=0,
               quest__region=[100, 100, 300, 40], quest__read_delay=0.01, quest__read_tries=1,
               quest__watch_seconds=0.1, quest__watch_always=False)
    log_lines = []
    import tempfile

    m = Macro(cfg, game, game, Control(Path("/tmp/fisch-test.ctl")), log_lines.append,
              tuning_path=Path(tempfile.mkdtemp()) / "t.toml", ocr=ocr)
    m.run()
    reels = len(game.result)
    assert reels >= 2 and m.escaped == 0, (m.caught, m.escaped, log_lines)
    assert m.caught == reels + 1, (m.caught, reels, log_lines)  # + the Extra fish
    assert any("catch after all" in s for s in log_lines)


def test_main_catch_ignores_passive_line():
    from fischmacro.quest import main_catches

    assert main_catches("You just caught a Pike at 2kg! (1/8) Extra! You just caught a Eel at 1kg!") == \
        ["a Pike at 2kg!"]
    assert main_catches("Extra! You just caught a Eel at 1kg!") == []
