"""Pixel analysis for the shake buttons and the reel minigame, plus the reel controller."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


def color_mask(img: np.ndarray, rgb, tol: int) -> np.ndarray:
    """Pixels within `tol` (per channel) of an [R, G, B] colour. img is BGR."""
    target = np.array([rgb[2], rgb[1], rgb[0]], dtype=np.int16)
    diff = np.abs(img.astype(np.int16) - target).max(axis=2)
    return diff <= int(tol)


def _groups(cols: np.ndarray, max_gap: int) -> list[np.ndarray]:
    if cols.size == 0:
        return []
    splits = np.flatnonzero(np.diff(cols) > max_gap) + 1
    return np.split(cols, splits)


@dataclass
class ReelReading:
    bar: tuple[float, float] | None  # left, right column of the player bar
    fish: float | None  # column of the fish marker
    width: int

    @property
    def present(self) -> bool:
        return self.bar is not None

    def describe(self) -> str:
        if not self.present:
            return "no reel bar"
        l, r = self.bar
        f = "?" if self.fish is None else f"{self.fish:.0f}"
        inside = self.fish is not None and l <= self.fish <= r
        return f"bar {l:.0f}-{r:.0f}  fish {f}  {'IN' if inside else 'out'}"


def read_reel(img: np.ndarray, rc: dict) -> ReelReading:
    h, w = img.shape[:2]

    bar_mask = color_mask(img, rc["bar_color"], rc["bar_tolerance"])
    bar_cols = np.flatnonzero(bar_mask.sum(axis=0) >= max(1, int(h * rc["bar_min_fill"])))
    bar = None
    gap = max(2, int(rc["bar_max_gap"] * w))
    groups = _groups(bar_cols, gap)
    if groups:
        g = max(groups, key=lambda g: g[-1] - g[0])
        span = g[-1] - g[0] + 1
        if rc["bar_min_width"] * w <= span <= rc["bar_max_width"] * w:
            bar = (float(g[0]), float(g[-1]))

    fish_mask = color_mask(img, rc["fish_color"], rc["fish_tolerance"])
    fish_cols = np.flatnonzero(fish_mask.sum(axis=0) >= max(1, int(h * rc["fish_min_fill"])))
    fish = None
    fgroups = _groups(fish_cols, 3)
    if fgroups:
        g = max(fgroups, key=len)
        fish = float(g.mean())

    return ReelReading(bar, fish, w)


def progress_fraction(img: np.ndarray, pc: dict) -> float:
    h = img.shape[0]
    mask = color_mask(img, pc["fill_color"], pc["tolerance"])
    cols = mask.sum(axis=0) >= max(1, int(h * 0.3))
    return float(cols.mean()) if cols.size else 0.0


def find_shake_buttons(img: np.ndarray, sc: dict) -> list[tuple[float, float, int]]:
    """Return (x, y, area) of white round-ish blobs, biggest first, in region coords."""
    import cv2

    rh, rw = img.shape[:2]
    region_area = rw * rh
    white = (img.min(axis=2) >= sc["white_threshold"]).astype(np.uint8)
    white = cv2.morphologyEx(white, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    n, _labels, stats, _cents = cv2.connectedComponentsWithStats(white, connectivity=8)
    found = []
    for i in range(1, n):
        x, y, w, h, area = (int(v) for v in stats[i])
        if not (sc["min_area"] * region_area <= area <= sc["max_area"] * region_area):
            continue
        if not (0.6 <= w / max(h, 1) <= 1.6):
            continue
        if area / max(w * h, 1) < 0.25:
            continue
        found.append((x + w / 2, y + h / 2, area))
    found.sort(key=lambda t: -t[2])
    return found


class ReelController:
    """Bang-bang controller with velocity prediction.

    Holding the mouse accelerates the player bar right, releasing lets it fall
    left. We predict where bar and fish will be `lookahead` seconds from now and
    hold/release to keep the fish near the bar centre. Inside the dead zone we
    oppose the bar's current motion so it hovers instead of oscillating.

    When the fish marker drops out of the reading (it blends into the bar, a
    splash covers it, a frame is torn), we keep tracking an estimate: the fish
    carries on at its last speed, slowing down, for up to `coast` seconds, then
    stays where it was last estimated until it is seen again.
    """

    def __init__(self, deadzone: float = 0.12, lookahead: float = 0.10, smoothing: float = 0.5,
                 coast: float = 0.6):
        self.deadzone = deadzone
        self.lookahead = lookahead
        self.smoothing = smoothing
        self.coast = coast
        self.reset()

    def reset(self):
        self.prev_t = None
        self.prev_c = None
        self.prev_fish = None
        self.bar_v = 0.0
        self.fish_v = 0.0
        self.fish_seen_t = None  # last time the fish was actually detected
        self.fish_seen_x = None
        self.missing = 0.0  # seconds the fish has been out of sight

    def _estimate_fish(self, t: float, track_w: float | None) -> float:
        dt_seen = t - self.fish_seen_t
        self.missing = dt_seen
        tau = max(self.coast, 1e-3)
        # Distance covered by a velocity that decays exponentially, capped at `coast` seconds.
        span = min(dt_seen, self.coast)
        x = self.fish_seen_x + self.fish_v * tau * (1 - np.exp(-span / tau))
        if track_w is not None:
            x = min(max(x, 0.0), float(track_w))
        return float(x)

    def update(self, t: float, bar: tuple[float, float], fish: float | None,
               track_w: float | None = None) -> bool:
        left, right = bar
        c = (left + right) / 2.0
        w = max(right - left, 1.0)
        dt = max(t - self.prev_t, 1e-3) if self.prev_t is not None else None
        a = self.smoothing
        if dt is not None:
            self.bar_v = a * (c - self.prev_c) / dt + (1 - a) * self.bar_v

        if fish is not None:
            if self.fish_seen_t is not None and dt is not None:
                # Speed since the last real sighting, so a gap doesn't read as a jump.
                gap = max(t - self.fish_seen_t, 1e-3)
                self.fish_v = a * (fish - self.fish_seen_x) / gap + (1 - a) * self.fish_v
            self.fish_seen_t, self.fish_seen_x = t, fish
            self.missing = 0.0
            fish_v = self.fish_v
        elif self.fish_seen_t is not None:
            fish = self._estimate_fish(t, track_w)
            fish_v = self.fish_v * float(np.exp(-self.missing / max(self.coast, 1e-3)))
            if self.missing > self.coast:
                fish_v = 0.0
        else:
            fish, fish_v = c, 0.0  # never seen yet: hold the bar where it is
        self.prev_t, self.prev_c, self.prev_fish = t, c, fish

        err = (fish + fish_v * self.lookahead) - (c + self.bar_v * self.lookahead)
        dz = self.deadzone * w
        if err > dz:
            return True
        if err < -dz:
            return False
        return self.bar_v < 0
