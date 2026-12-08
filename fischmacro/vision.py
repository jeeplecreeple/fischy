"""Pixel analysis for the shake buttons and the reel minigame, plus the reel controller."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


def color_mask(img: np.ndarray, rgb, tol: int) -> np.ndarray:
    """Pixels within `tol` (per channel) of an [R, G, B] colour. img is BGR."""
    target = np.array([rgb[2], rgb[1], rgb[0]], dtype=np.int16)
    diff = np.abs(img.astype(np.int16) - target).max(axis=2)
    return diff <= int(tol)


def profile_mask(img: np.ndarray, profile, tol: int) -> np.ndarray:
    """Like color_mask, but with one colour per row (top to bottom) for bars with a vertical gradient.
    `profile` is a list of [R, G, B] rows; it is stretched to the image height."""
    h = img.shape[0]
    prof = np.asarray(profile, dtype=np.int16)[:, ::-1]  # RGB -> BGR
    rows = np.minimum((np.arange(h) * len(prof)) // max(h, 1), len(prof) - 1)
    diff = np.abs(img.astype(np.int16) - prof[rows][:, None, :]).max(axis=2)
    return diff <= int(tol)


def column_profile(crop: np.ndarray, x: int, half_width: int = 8, rows: int = 24) -> list[list[int]]:
    """The bar's colour down each row at column x (median over a few columns, so an icon on the
    bar matters less), as [R, G, B] rows."""
    h, w = crop.shape[:2]
    strip = crop[:, max(0, x - half_width): min(w, x + half_width + 1)].astype(np.float32)
    med = np.median(strip, axis=1)  # h x 3, BGR
    idx = np.linspace(0, h - 1, num=min(rows, h)).round().astype(int)
    return [[int(c[2]), int(c[1]), int(c[0])] for c in med[idx]]


def fit_fish_tolerance(crop: np.ndarray, fish_rgb, fish_x: int, default: int = 12) -> int:
    """A fish tolerance tight enough that the rest of the strip (e.g. a dark track nearly the same
    colour as the marker) doesn't match, but never below 4."""
    target = np.array(fish_rgb[::-1], dtype=np.int16)
    diff = np.abs(crop.astype(np.int16) - target).max(axis=2)
    away = np.ones(crop.shape[1], bool)
    away[max(0, fish_x - 10): fish_x + 11] = False
    rest = diff[:, away]
    if rest.size == 0:
        return default
    near = np.percentile(rest, 5)
    return int(max(4, min(default, near - 1)))


def auto_detect_progress(shot: np.ndarray, reel_region, offset=(0, 0)):
    """Find the catch progress bar: a thin strip just under the reel, white where it is filled and
    dark where it isn't. Returns (region [x, y, w, h] in screen coordinates, fill [R, G, B]) or None."""
    rx, ry, rw, rh = (int(v) for v in reel_region)
    ox, oy = offset
    y0 = ry - oy + rh
    y1 = min(shot.shape[0], y0 + max(3 * rh, 30))
    x0, x1 = max(0, rx - ox), min(shot.shape[1], rx - ox + rw)
    band = shot[y0:y1, x0:x1].astype(np.int16)
    if band.size == 0:
        return None
    white = band.min(axis=2) >= 170
    dark = band.max(axis=2) <= 70
    good_rows = []
    for y in range(band.shape[0]):
        ok = white[y] | dark[y]
        # Longest run of bar pixels in this row, and is it white-then-dark (a filling bar)?
        best = (0, 0, 0)
        start = None
        for x, v in enumerate(list(ok) + [False]):
            if v and start is None:
                start = x
            elif not v and start is not None:
                if x - start > best[0]:
                    best = (x - start, start, x)
                start = None
        length, a, b = best
        if length < 0.35 * rw:
            continue
        w_run, d_run = white[y, a:b], dark[y, a:b]
        first_dark = int(np.argmax(d_run)) if d_run.any() else b - a
        # White only at the start (the filled part), dark after it.
        if w_run[first_dark:].mean() > 0.05 or (d_run.sum() + w_run.sum()) < 0.9 * (b - a):
            continue
        good_rows.append((y, a, b))
    if not good_rows:
        return None
    # The biggest group of consecutive rows: the bar (2-14 px tall).
    groups, cur = [], [good_rows[0]]
    for r in good_rows[1:]:
        if r[0] == cur[-1][0] + 1:
            cur.append(r)
        else:
            groups.append(cur)
            cur = [r]
    groups.append(cur)
    g = max(groups, key=len)
    if not 2 <= len(g) <= 14:
        return None
    gy0, gy1 = g[0][0], g[-1][0] + 1
    ga = int(np.median([r[1] for r in g]))
    gb = int(np.median([r[2] for r in g]))
    whites = band[gy0:gy1, ga:gb][white[gy0:gy1, ga:gb]]
    fill = [int(c) for c in np.median(whites, axis=0)[::-1]] if whites.size else [235, 235, 235]
    region = [x0 + ga + ox, y0 + gy0 + oy, gb - ga, gy1 - gy0]
    return region, fill


def _otsu(values: np.ndarray) -> float:
    v = np.sort(values.astype(np.float64))
    best, thr = -1.0, float(v.mean())
    for t in np.unique(v)[1:]:
        lo, hi = v[v < t], v[v >= t]
        score = lo.size * hi.size * (lo.mean() - hi.mean()) ** 2
        if score > best:
            best, thr = score, float(t)
    return thr


def auto_detect_reel(crop: np.ndarray, base_rc: dict) -> dict | None:
    """Find the bar and the fish in a screenshot of the reel strip without any clicks.

    The bar is the widest run of columns brighter than the track (icons on it are bridged);
    its colours are taken row by row as a median over the whole bar, so icons don't matter.
    The fish is a narrow line that stands out from the pixels on both sides of it down most of
    its height. Returns the settings to use, or None if either can't be found.
    """
    h, w = crop.shape[:2]
    if h < 4 or w < 40:
        return None
    img = crop.astype(np.int16)
    col_lum = np.median(img.mean(axis=2), axis=0)
    if col_lum.max() - col_lum.min() < 40:
        return None
    bright = np.flatnonzero(col_lum >= _otsu(col_lum))
    groups = _groups(bright, max(2, int(0.12 * w)))
    if not groups:
        return None
    g = max(groups, key=lambda g: g[-1] - g[0])
    b0, b1 = int(g[0]), int(g[-1])
    if not (base_rc["bar_min_width"] * w <= b1 - b0 + 1 <= base_rc["bar_max_width"] * w):
        return None
    bar_cols = g
    med = np.median(img[:, bar_cols], axis=1)  # h x 3 BGR
    idx = np.linspace(0, h - 1, num=min(24, h)).round().astype(int)
    profile = [[int(c[2]), int(c[1]), int(c[0])] for c in med[idx]]
    mid = med[h // 2]
    bar_color = [int(mid[2]), int(mid[1]), int(mid[0])]

    # Fish: differs from the pixels k columns left AND right of it, down most of the column.
    # Several k, as the line is a few pixels wide on one screen and more on a bigger one.
    frac = np.zeros(w)
    for k in (3, 6, 10, 16, 24):
        if w <= 2 * k + 1:
            break
        left = np.abs(img[:, k:-k] - img[:, :-2 * k]).max(axis=2) > 40
        right = np.abs(img[:, k:-k] - img[:, 2 * k:]).max(axis=2) > 40
        frac[k:-k] = np.maximum(frac[k:-k], (left & right).mean(axis=0))
    cand = np.flatnonzero(frac >= 0.7)
    best = None
    for fg in _groups(cand, 1):
        if len(fg) > max(3, int(base_rc.get("fish_max_width", 0.04) * w)):
            continue
        # While reeling the fish is usually in the bar; the strip's own frame lines are not.
        score = frac[fg].mean() + (1.0 if b0 <= fg.mean() <= b1 else 0.0)
        if fg[0] < 0.03 * w or fg[-1] > 0.97 * w:
            score -= 1.0
        if best is None or score > best[0]:
            best = (score, fg)
    if best is None:
        return None
    fg = best[1]
    fx = int(round(fg.mean()))
    pix = img[:, fg].reshape(-1, 3)
    fc = np.median(pix, axis=0)
    fish_color = [int(fc[2]), int(fc[1]), int(fc[0])]
    found = {"bar_color": bar_color, "bar_profile": profile, "fish_color": fish_color,
             "fish_tolerance": fit_fish_tolerance(crop, fish_color, fx)}
    check = read_reel(crop, dict(base_rc, **found))
    if not check.present or check.fish is None or abs(check.fish - fx) > 3:
        return None
    return found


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


DEFAULT_BAR = [241, 241, 241]
DEFAULT_FISH = [67, 75, 91]


def _find_bar(img, rc, mask, gap_frac):
    h, w = img.shape[:2]
    bar_cols = np.flatnonzero(mask.sum(axis=0) >= max(1, int(h * rc["bar_min_fill"])))
    groups = _groups(bar_cols, max(2, int(gap_frac * w)))
    if groups:
        g = max(groups, key=lambda g: g[-1] - g[0])
        span = g[-1] - g[0] + 1
        if rc["bar_min_width"] * w <= span <= rc["bar_max_width"] * w:
            return (float(g[0]), float(g[-1]))
    return None


def _find_fish(img, rc, color, tol):
    h, w = img.shape[:2]
    fill = color_mask(img, color, tol).sum(axis=0)
    if not fill.any():
        return None
    # Columns nearly as full as the best one: the marker line, not icons or a patchy background.
    is_fish = fill >= max(1, int(h * rc["fish_min_fill"]), int(0.7 * fill.max()))
    # The fish marker is a narrow line. A wide run of matching columns is background (e.g. a dark
    # track the same colour as the marker), so only narrow runs with non-matching sides count.
    max_w = max(3, int(rc.get("fish_max_width", 0.04) * w))
    best = None
    for g in _groups(np.flatnonzero(is_fish), 1):
        if len(g) > max_w:
            continue
        left, right = g[0] - 3, g[-1] + 3
        if (left >= 0 and is_fish[left]) or (right < w and is_fish[right]):
            continue
        score = fill[g].mean()
        if best is None or score > best[0]:
            best = (score, g)
    return float(best[1].mean()) if best is not None else None


def read_reel(img: np.ndarray, rc: dict) -> ReelReading:
    """Find the player bar and the fish. The calibrated colours come first; if they find nothing,
    the plain bar colour and then the game's standard white bar / grey fish are tried, so a rod
    calibrated for a fancy bar (e.g. Serenade) doesn't blind the macro to the normal one."""
    h, w = img.shape[:2]
    tol = rc["bar_tolerance"]
    tries = []
    if rc.get("bar_profile"):
        tries.append((profile_mask(img, rc["bar_profile"], tol), max(rc["bar_max_gap"], 0.12)))
    tries.append((color_mask(img, rc["bar_color"], tol), rc["bar_max_gap"]))
    if rc.get("standard_fallback", True) and list(rc["bar_color"]) != DEFAULT_BAR:
        tries.append((color_mask(img, DEFAULT_BAR, 18), rc["bar_max_gap"]))
    bar = None
    for mask, gap_frac in tries:
        bar = _find_bar(img, rc, mask, gap_frac)
        if bar:
            break

    fish = _find_fish(img, rc, rc["fish_color"], rc["fish_tolerance"])
    if fish is None and rc.get("standard_fallback", True) and list(rc["fish_color"]) != DEFAULT_FISH:
        fish = _find_fish(img, rc, DEFAULT_FISH, 12)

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
