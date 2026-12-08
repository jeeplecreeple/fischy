"""Rod profiles, switching between rods, and per-rod auto-tuning of the reel controller.

A rod profile is a `[[rod]]` entry in the config:

    [[rod]]
    name = "Rapid Rod"
    key = "2"                 # hotbar key that equips it
    fish_color = [67, 75, 91] # optional: any [reel] setting can be overridden per rod

Auto-tuning watches how well each reel goes (the share of time the fish stayed in
your bar) and tries small changes to `lookahead` and `deadzone` a few reels at a
time, keeping a change only if it scores better. What it learns is saved per rod
in tuning.toml next to the config, so the next run starts from the best values.
"""
from __future__ import annotations

import copy
import random
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib  # type: ignore

import tomli_w

from .config import config_dir

# [reel] settings a rod profile may override.
ROD_OVERRIDES = (
    "bar_color", "bar_profile", "bar_tolerance", "bar_max_gap", "fish_color", "fish_max_width", "fish_tolerance", "deadzone", "lookahead",
    "invert", "catch_min_inside", "fish_coast", "skip_shake",
)

# Bounds for what the tuner may try.
TUNE_BOUNDS = {"lookahead": (0.02, 0.40), "deadzone": (0.03, 0.40)}
TUNE_STEP = {"lookahead": 0.03, "deadzone": 0.03}


def tuning_path() -> Path:
    return config_dir() / "tuning.toml"


def load_tuning(path: Path | None = None) -> dict:
    p = path or tuning_path()
    if not p.exists():
        return {}
    try:
        with open(p, "rb") as f:
            return tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def save_tuning(data: dict, path: Path | None = None) -> None:
    p = path or tuning_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text("# Learned by fisch-macro's auto-tuner. Safe to delete to start over.\n"
                   + tomli_w.dumps(data))
    tmp.replace(p)


def find_rod(cfg: dict, name: str) -> dict | None:
    for rod in cfg.get("rod", []):
        if rod.get("name", "").lower() == name.lower():
            return rod
    return None


def reel_settings(cfg: dict, rod: dict | None, tuning: dict | None = None) -> dict:
    """The [reel] settings to use with `rod`: base config, then rod overrides, then tuned values."""
    rc = copy.deepcopy(cfg["reel"])
    if rod:
        for k in ROD_OVERRIDES:
            if k in rod:
                rc[k] = copy.deepcopy(rod[k])
        if tuning and cfg["rods"]["autotune"]:
            learned = tuning.get(rod_key(rod), {})
            for k in TUNE_BOUNDS:
                if k in learned:
                    rc[k] = float(learned[k])
    return rc


def rod_key(rod: dict | None) -> str:
    return rod["name"] if rod else "default"


class AutoTuner:
    """Noisy hill-climb over lookahead/deadzone, a few reels per trial."""

    def __init__(self, params: dict, state: dict | None = None, reels_per_trial: int = 3,
                 rng: random.Random | None = None):
        self.rng = rng or random.Random()
        self.n = max(1, reels_per_trial)
        state = state or {}
        self.best = {k: float(state.get(k, params[k])) for k in TUNE_BOUNDS}
        self.best_score = state.get("score")  # running mean of the incumbent
        self.best_reels = int(state.get("reels", 0))
        self.trial: dict | None = None
        self.trial_scores: list[float] = []
        self.incumbent_scores: list[float] = []

    def params(self) -> dict:
        return dict(self.trial or self.best)

    def _new_trial(self):
        k = self.rng.choice(list(TUNE_BOUNDS))
        lo, hi = TUNE_BOUNDS[k]
        cand = dict(self.best)
        cand[k] = round(min(hi, max(lo, cand[k] + self.rng.choice((-1, 1)) * TUNE_STEP[k])), 3)
        self.trial = cand if cand != self.best else None
        self.trial_scores = []

    def record(self, score: float) -> str | None:
        """Feed one reel's score (0-1). Returns a log message when the settings change."""
        if self.trial is None:
            self.incumbent_scores.append(score)
            if len(self.incumbent_scores) >= self.n:
                mean = sum(self.incumbent_scores) / len(self.incumbent_scores)
                if self.best_score is None:
                    self.best_score = mean
                else:  # keep the incumbent's score current, it drifts with fish and bait
                    self.best_score = 0.5 * self.best_score + 0.5 * mean
                self.best_reels += len(self.incumbent_scores)
                self.incumbent_scores = []
                self._new_trial()
                if self.trial:
                    return f"Auto-tune: trying {self._fmt(self.trial)}"
            return None
        self.trial_scores.append(score)
        if len(self.trial_scores) < self.n:
            return None
        mean = sum(self.trial_scores) / len(self.trial_scores)
        tried = self.trial
        self.trial = None
        if self.best_score is None or mean > self.best_score + 0.01:
            old = self.best_score
            self.best, self.best_score = tried, mean
            was = "untested" if old is None else f"{old:.0%}"
            return f"Auto-tune: keeping {self._fmt(tried)} (fish in bar {mean:.0%}, was {was})"
        return f"Auto-tune: back to {self._fmt(self.best)} ({mean:.0%} was not better than {self.best_score:.0%})"

    def state(self) -> dict:
        out = {k: v for k, v in self.best.items()}
        if self.best_score is not None:
            out["score"] = round(float(self.best_score), 4)
        out["reels"] = self.best_reels
        return out

    @staticmethod
    def _fmt(p: dict) -> str:
        return f"lookahead {p['lookahead']:.2f}, deadzone {p['deadzone']:.2f}"
