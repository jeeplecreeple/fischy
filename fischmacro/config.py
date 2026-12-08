from __future__ import annotations

import copy
import os
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib  # type: ignore

import tomli_w


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "fisch-macro"


def default_config_path() -> Path:
    return config_dir() / "config.toml"


# Default regions as fractions of the monitor (x, y, w, h), taken from a
# 1920x1080 fullscreen Roblox window.  Run `fisch-macro calibrate` to set exact ones.
DEFAULT_SHAKE_FRACTION = (0.207, 0.163, 0.586, 0.462)
DEFAULT_REEL_FRACTION = (0.298, 0.842, 0.403, 0.028)

DEFAULTS: dict = {
    "general": {
        "target_fish": 100,
        "max_minutes": 0.0,
        "start_delay": 5.0,
        "after_catch_delay": 1.2,
        "max_failed_casts": 6,
        "only_when_focused": True,
        "on_finish_command": "",
        "log_file": "",
    },
    "backend": {
        "capture": "auto",
        "input": "auto",
        "monitor": 1,
        "mss_backend": "auto",
    },
    "hotkeys": {
        "enabled": True,
        "pause": "F7",
        "stop": "F8",
        "menu": "F6",
    },
    "cast": {
        "hold_seconds": 0.9,
        "wait_after_cast": 0.8,
        "bite_timeout": 30.0,
    },
    "shake": {
        "mode": "navigation",
        "nav_key": "BACKSLASH",
        "nav_toggle": True,
        "confirm_key": "ENTER",
        "interval": 0.08,
        "region": [],
        "white_threshold": 225,
        "min_area": 0.002,
        "max_area": 0.08,
        "repeat_click_distance": 12,
    },
    "reel": {
        "region": [],
        "bar_color": [241, 241, 241],
        "bar_profile": [],
        "bar_tolerance": 18,
        "bar_min_fill": 0.35,
        "bar_min_width": 0.04,
        "bar_max_width": 0.9,
        "bar_max_gap": 0.03,
        "fish_color": [67, 75, 91],
        "fish_tolerance": 12,
        "fish_min_fill": 0.25,
        "fish_max_width": 0.04,
        # If the calibrated colours find nothing, also try the normal white bar and grey fish
        # (so a rod calibrated on a custom bar still plays rods with the standard bar).
        "standard_fallback": True,
        "deadzone": 0.15,
        "lookahead": 0.15,
        "fish_coast": 0.6,
        "invert": False,
        "catch_min_inside": 0.5,
        "end_after_missing": 0.7,
        "max_duration": 90.0,
        "loop_hz": 120,
    },
    "rods": {
        "active": "",
        "autotune": True,
        "reels_per_trial": 3,
        "switch_after_catches": 0,
        "switch_after_minutes": 0.0,
        "equip_delay": 1.5,
    },
    "rod": [],
    "quest": {
        "enabled": False,
        "region": [],
        "stop_when": "all",
        "read_delay": 0.5,
        "read_tries": 3,
        "watch_seconds": 2.5,
        "watch_always": True,
        "verify_catches": True,
        "poll_seconds": 2.0,
        "same_popup_seconds": 6.0,
    },
    "quest_fish": [],
    "progress": {
        "enabled": False,
        "region": [],
        "fill_color": [255, 255, 255],
        "tolerance": 40,
        "success_fraction": 0.85,
    },
}

COMMENTS = {
    "general": "General behaviour",
    "general.target_fish": "Stop after catching this many fish (0 = no limit)",
    "general.max_minutes": "Stop after this many minutes (0 = no limit)",
    "general.start_delay": "Seconds to wait after starting, so you can click into Roblox",
    "general.after_catch_delay": "Pause after each reel so the catch popup clears",
    "general.max_failed_casts": "Stop if this many casts in a row get no bite (something is wrong)",
    "general.only_when_focused": "Pause all input while another window has focus, so keys never go to other apps\n# (works for X11/XWayland windows; can't tell on native Wayland windows)",
    "general.on_finish_command": "Shell command run when finished. {caught}, {minutes}, {reason} are filled in.\n# e.g. \"notify-send 'Fisch macro' 'Done: {caught} fish ({reason})'\"",
    "general.log_file": "Also append the log to this file (empty = off)",
    "backend": "auto | mss | grim | portal  (capture)   and   auto | uinput | x11  (input)",
    "backend.monitor": "Monitor index for default regions/calibration (1 = primary)",
    "backend.mss_backend": "How mss grabs the screen: auto | xshmgetimage | xgetimage | xlib\n# auto tries them in that order and keeps the first that is not black",
    "hotkeys": "Global hotkeys (physical key names). Also: `fisch-macro pause|resume|stop` from any terminal/shortcut",
    "cast.hold_seconds": "How long to hold left mouse to charge the cast",
    "cast.wait_after_cast": "Wait after releasing before looking for shakes",
    "cast.bite_timeout": "Recast if the reel minigame hasn't started after this many seconds",
    "shake.mode": "navigation (UI-navigation key + Enter, most reliable) | click (find & click SHAKE buttons) | none",
    "shake.nav_key": "Roblox 'UI Navigation Toggle' key. BACKSLASH = US '\\' key = UK '#' key (left of Enter)",
    "shake.nav_toggle": "Press nav_key on before shaking and off after (set false if you leave UI navigation on yourself)",
    "shake.region": "[x, y, w, h] where SHAKE buttons appear (click mode). [] = default",
    "shake.white_threshold": "Click mode: min R,G,B for a pixel to count as part of the white SHAKE button",
    "shake.min_area": "Click mode: min/max button size as a fraction of the shake region area",
    "reel": "Reel minigame. Colours are [R, G, B]. Use `fisch-macro calibrate` to pick them",
    "reel.region": "[x, y, w, h] thin strip covering the reel bar. [] = default",
    "reel.bar_color": "Colour of YOUR bar (the light/white box you move)",
    "reel.bar_profile": "Bar colour row by row, top to bottom, for bars with a gradient (e.g. Serenade rods).\n# Filled in by calibrate; empty = use bar_color",
    "reel.fish_color": "Colour of the fish marker (thin dark line/icon)",
    "reel.deadzone": "Fraction of the bar width the fish may drift from centre before correcting",
    "reel.lookahead": "Seconds of motion prediction (raise if it overshoots late, lower if it jitters)",
    "reel.fish_coast": "When the fish marker drops out of sight, keep predicting its path for this many seconds",
    "reel.invert": "Set true if holding the mouse moves your bar LEFT for you",
    "reel.catch_min_inside": "Without a progress bar: a reel counts as a catch if the fish was inside your bar\n# at least this fraction of the time (0-1). Ignored when [progress] is enabled",
    "reel.end_after_missing": "Minigame counts as over once the bar is gone this many seconds",
    "reel.loop_hz": "Max control loop rate",
    "rods": "Rods. Add a [[rod]] block per rod (see below), then pick one with `active` or `run --rod NAME`.\n# Keep the active rod equipped when you start: the macro only presses a rod's key to SWITCH to it",
    "rods.active": "Name of the rod you have equipped when starting (\"\" = no profile, use [reel] as is)",
    "rods.autotune": "Learn the best reel.lookahead and reel.deadzone for each rod while fishing (saved in tuning.toml)",
    "rods.reels_per_trial": "Auto-tune: reels to judge each setting over (more = slower but steadier)",
    "rods.switch_after_catches": "Switch to the next rod in the list after this many catches on one rod (0 = never)",
    "rods.switch_after_minutes": "Switch to the next rod after this many minutes on one rod (0 = never)",
    "rods.equip_delay": "Seconds to wait after pressing a rod's key before casting",
    "rod": "One block per rod. name and key (its hotbar key) are required; any reel colour or tuning\n# setting can be added to override [reel] for that rod. Example:\n#   [[rod]]\n#   name = \"Rapid Rod\"\n#   key = \"2\"\n#   fish_color = [67, 75, 91]\n# `fisch-macro calibrate --rod NAME` fills in the colours for you",
    "quest": "Quest stop: read the catch popup with OCR (needs `tesseract`) and stop once the\n# [[quest_fish]] below are caught. `fisch-macro calibrate --catch` sets the region",
    "quest.region": "[x, y, w, h] of the catch popup text (the fish name and its mutations)",
    "quest.stop_when": "all = stop when every [[quest_fish]] is done, any = when the first one is",
    "quest.read_delay": "Seconds after the reel ends before reading the popup",
    "quest.verify_catches": "Once the popup area is set, use 'You just caught' to fix reels miscounted as escapes,\n# even with the quest stop off",
    "quest.watch_always": "Also glance at the popup between casts, for fish a rod passive lands at random times",
    "quest.poll_seconds": "How often to glance at the popup between casts",
    "quest.same_popup_seconds": "A line read again within this many seconds is the same catch, not a new one",
    "quest.watch_seconds": "Keep reading the popup this long after a catch, for extra fish from rod passives",
    "quest.read_tries": "Read the popup up to this many times (0.3 s apart) until a fish name shows",
    "quest_fish": "One block per fish you want. Words are matched loosely to allow OCR mistakes.\n# The name matches anywhere in the popup, so \"Pike\" also matches \"Northern Pike\": use the full name.\n#   [[quest_fish]]\n#   name = \"Pike\"\n#   mutations = [\"Albino\"]        # all must be on the fish, [] = any\n#   sub_mutations = [\"Shiny\"]     # Big / Giant / Shiny / Sparkling, [] = any\n#   count = 2",
    "progress": "Read the progress bar to tell catches from escapes exactly. `calibrate` sets this up.\n# Off = estimate from how long the fish stayed in your bar (reel.catch_min_inside)",
}


def deep_merge(base: dict, over: dict) -> dict:
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            deep_merge(base[k], v)
        else:
            base[k] = v
    return base


def load(path: str | os.PathLike | None = None) -> tuple[dict, Path]:
    p = Path(path) if path else default_config_path()
    cfg = copy.deepcopy(DEFAULTS)
    if p.exists():
        with open(p, "rb") as f:
            deep_merge(cfg, tomllib.load(f))
    return cfg, p


def dumps(cfg: dict) -> str:
    out = [
        "# fisch-macro configuration",
        "# Regions are [x, y, width, height] in screen pixels; [] means use the automatic default.",
        "# Key names are physical keys: ENTER, BACKSLASH, F7, A, SPACE ...",
        "",
    ]
    tables = {k: v for k, v in cfg.items() if isinstance(v, dict)}
    arrays = {k: v for k, v in cfg.items() if isinstance(v, list) and v and all(isinstance(i, dict) for i in v)}
    # Plain top-level keys must come before the first [table] in TOML.
    for k, v in cfg.items():
        if k in tables or k in arrays:
            continue
        if c := COMMENTS.get(k):
            out.append(f"# {c}")
        out.append(tomli_w.dumps({k: v}).strip())
        out.append("")
    for section, values in tables.items():
        if c := COMMENTS.get(section):
            out.append(f"# {c}")
        out.append(f"[{section}]")
        for k, v in values.items():
            if c := COMMENTS.get(f"{section}.{k}"):
                out.append(f"# {c}")
            out.append(tomli_w.dumps({k: v}).strip())
        out.append("")
    for name, items in arrays.items():
        if c := COMMENTS.get(name):
            out.append(f"# {c}")
        # Always write [[name]] blocks: tomli_w may pick an inline array, which TOML would
        # then put inside the previous [table].
        for item in items:
            out.append(f"[[{name}]]")
            for k, v in item.items():
                out.append(tomli_w.dumps({k: v}).strip())
            out.append("")
    return "\n".join(out)


def save(cfg: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(dumps(cfg))
    tmp.replace(path)


def load_or_init(path=None) -> tuple[dict, Path]:
    cfg, p = load(path)
    if not p.exists():
        save(cfg, p)
    return cfg, p


def resolve_region(value, default_fraction, monitor) -> tuple[int, int, int, int] | None:
    """monitor = (left, top, width, height). Returns absolute (x, y, w, h)."""
    if value and len(value) == 4 and value[2] > 0 and value[3] > 0:
        return tuple(int(v) for v in value)  # type: ignore[return-value]
    if default_fraction is None:
        return None
    left, top, w, h = monitor
    fx, fy, fw, fh = default_fraction
    return (left + int(fx * w), top + int(fy * h), max(4, int(fw * w)), max(4, int(fh * h)))


def validate(cfg: dict) -> list[str]:
    errors = []
    if cfg["shake"]["mode"] not in ("navigation", "click", "none"):
        errors.append("shake.mode must be navigation, click or none")
    if cfg["backend"]["capture"] not in ("auto", "mss", "grim", "portal"):
        errors.append("backend.capture must be auto, mss, grim or portal")
    if cfg["backend"].get("mss_backend", "auto") not in ("auto", "xshmgetimage", "xgetimage", "xlib"):
        errors.append("backend.mss_backend must be auto, xshmgetimage, xgetimage or xlib")
    if cfg["backend"]["input"] not in ("auto", "uinput", "x11"):
        errors.append("backend.input must be auto, uinput or x11")
    for key in ("bar_color", "fish_color"):
        c = cfg["reel"][key]
        if not (isinstance(c, list) and len(c) == 3):
            errors.append(f"reel.{key} must be [R, G, B]")
    if cfg["progress"]["enabled"] and len(cfg["progress"]["region"]) != 4:
        errors.append("progress.enabled is true but progress.region is not set (run calibrate)")
    from .keymap import key_code
    for name in ("nav_key", "confirm_key"):
        try:
            key_code(cfg["shake"][name])
        except ValueError as e:
            errors.append(f"shake.{name}: {e}")
    names = set()
    for i, rod in enumerate(cfg["rod"]):
        if not isinstance(rod, dict) or not rod.get("name") or not rod.get("key"):
            errors.append(f"rod #{i + 1} needs a name and a key")
            continue
        if rod["name"].lower() in names:
            errors.append(f"two rods are called {rod['name']!r}")
        names.add(rod["name"].lower())
        try:
            key_code(str(rod["key"]))
        except ValueError as e:
            errors.append(f"rod {rod['name']!r} key: {e}")
    q = cfg["quest"]
    if q["enabled"]:
        if len(q["region"]) != 4:
            errors.append("quest.enabled is true but quest.region is not set (run calibrate --catch)")
        if not cfg["quest_fish"]:
            errors.append("quest.enabled is true but no [[quest_fish]] are listed")
        if q["stop_when"] not in ("all", "any"):
            errors.append("quest.stop_when must be all or any")
    for i, t in enumerate(cfg["quest_fish"]):
        if not isinstance(t, dict) or not str(t.get("name", "")).strip():
            errors.append(f"quest_fish #{i + 1} needs a name")
        elif not isinstance(t.get("mutations", []), list) or not isinstance(t.get("sub_mutations", []), list):
            errors.append(f"quest_fish {t['name']!r}: mutations and sub_mutations must be lists")
    active = cfg["rods"]["active"]
    if active and active.lower() not in names:
        errors.append(f"rods.active is {active!r} but there is no [[rod]] with that name")
    if (cfg["rods"]["switch_after_catches"] or cfg["rods"]["switch_after_minutes"]) and len(names) < 2:
        errors.append("rod switching is on but fewer than two [[rod]] blocks are set up")
    for name in ("pause", "stop", "menu"):
        try:
            key_code(cfg["hotkeys"][name])
        except ValueError as e:
            errors.append(f"hotkeys.{name}: {e}")
    return errors
