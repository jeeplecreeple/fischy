"""Quest targets: read the catch popup and stop once the wanted fish have been caught.

A target is a `[[quest_fish]]` block in the config:

    [[quest_fish]]
    name = "Pike"
    mutations = ["Albino"]            # all of these must be on the fish ([] = any)
    sub_mutations = ["Shiny"]         # Big / Giant / Shiny / Sparkling ([] = any)
    count = 3

After each reel the macro screenshots the catch popup region, reads its text with
Tesseract OCR, and checks it against every target. OCR is imperfect, so words are
matched loosely (a letter or two wrong still matches).
"""
from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass, field
from difflib import SequenceMatcher

import numpy as np

SUB_MUTATIONS = ("Big", "Giant", "Shiny", "Sparkling")


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def _similar(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


def fuzzy_contains(text: str, phrase: str, threshold: float = 0.8) -> bool:
    """True if `phrase` (one or more words) appears in `text`, allowing small OCR mistakes."""
    words, want = _words(text), _words(phrase)
    if not want:
        return True
    n = len(want)
    target = " ".join(want)
    for i in range(len(words) - n + 1):
        window = " ".join(words[i:i + n])
        # Short words need to match exactly, or "Big" would match "Bag" etc.
        if window == target or (len(target) > 4 and _similar(window, target) >= threshold):
            return True
    # OCR sometimes glues words together ("ShinyPike").
    glued = "".join(words)
    return len(target) > 4 and target.replace(" ", "") in glued


@dataclass
class Target:
    name: str
    mutations: list[str] = field(default_factory=list)
    sub_mutations: list[str] = field(default_factory=list)
    count: int = 1
    caught: int = 0

    @classmethod
    def from_cfg(cls, d: dict) -> "Target":
        return cls(str(d["name"]), [str(m) for m in d.get("mutations", [])],
                   [str(m) for m in d.get("sub_mutations", [])], max(1, int(d.get("count", 1))))

    @property
    def done(self) -> bool:
        return self.caught >= self.count

    def matches(self, text: str) -> bool:
        return fuzzy_contains(text, self.name) and all(
            fuzzy_contains(text, m) for m in self.mutations + self.sub_mutations)

    def describe(self) -> str:
        parts = self.sub_mutations + self.mutations + [self.name]
        return " ".join(parts)


class Quest:
    def __init__(self, targets: list[dict], stop_when: str = "all"):
        self.targets = [Target.from_cfg(t) for t in targets]
        self.stop_when = stop_when

    def __bool__(self):
        return bool(self.targets)

    def record(self, text: str) -> list[Target]:
        """Count a catch whose popup read `text`. Returns the targets it counted towards."""
        hit = []
        for t in self.targets:
            if not t.done and t.matches(text):
                t.caught += 1
                hit.append(t)
        return hit

    @property
    def complete(self) -> bool:
        if not self.targets:
            return False
        if self.stop_when == "any":
            return any(t.done for t in self.targets)
        return all(t.done for t in self.targets)

    def progress(self) -> str:
        return ", ".join(f"{t.describe()} {t.caught}/{t.count}" for t in self.targets)


def split_catches(text: str) -> list[str]:
    """One entry per "You just caught a ..." in the text (a passive can add a second catch line).
    Text without any "caught" is returned as one entry, as before."""
    words = re.findall(r"\S+", text)
    def clean(w):
        return re.sub(r"[^a-z]", "", w.lower())

    # A new catch starts after "caught", or after "Extra!" (a rod passive's bonus fish), unless
    # that "Extra!" is just before a "caught" of its own.
    marks = []
    for i, w in enumerate(words):
        c = clean(w)
        if _similar(c, "caught") >= 0.75:
            if marks and marks[-1] >= i - 4 and clean(words[marks[-1]]) .startswith("extr"):
                marks.pop()
            marks.append(i)
        elif c in ("extra", "extr", "xtra") or (len(c) == 5 and _similar(c, "extra") >= 0.8):
            marks.append(i)
    if not marks:
        return [text] if text.strip() else []
    out = []
    for n, i in enumerate(marks):
        end = marks[n + 1] if n + 1 < len(marks) else len(words)
        seg = words[i + 1:end]
        # Drop the "You just" of the next line, which sits at the end of this segment.
        while seg and (_similar(clean(seg[-1]), "just") >= 0.75 or clean(seg[-1]) in ("you", "yau", "vou")):
            seg = seg[:-1]
        if seg and clean(seg[0]) in ("you", "just"):  # "Extra! You just ..." without "caught" read
            seg = [w for w in seg if clean(w) not in ("you", "just")]
        # Stop after the weight ("at 7kg!"): what follows is other UI or noise from the scene.
        kg = next((j for j, w in enumerate(seg) if "kg" in w.lower() or re.search(r"\dk[gqa9]", w.lower())), None)
        seg = seg[:kg + 1] if kg is not None else seg[:8]
        if seg:
            out.append(" ".join(seg))
    return out


def has_catch(text: str) -> bool:
    """True if the text has a "caught" in it (the catch popup is showing)."""
    return any(_is_marker(w) and _similar(re.sub(r"[^a-z]", "", w.lower()), "caught") >= 0.75
               for w in re.findall(r"\S+", text))


def main_catches(text: str) -> list[str]:
    """Catch lines from the reel itself: the ones before any "Extra!" (rod passive) line."""
    first = re.split(r"(?i)\bextra\b", text, maxsplit=1)[0]
    return split_catches(first) if has_catch(first) else []


def new_catches(before: list[str], now: list[str]) -> list[str]:
    """Catch lines in `now` that weren't in `before` (same line read twice counts once; two
    identical lines count twice)."""
    left = list(before)
    fresh = []
    for line in now:
        match = next((b for b in left if _similar(b.lower(), line.lower()) >= 0.85), None)
        if match is not None:
            left.remove(match)
        else:
            fresh.append(line)
    return fresh


def locate_catch_line(img: np.ndarray, timeout: float = 20.0) -> tuple[int, int, int, int] | None:
    """Find the "You just caught a ..." line in a screenshot with Tesseract. Returns a region
    (x, y, w, h) in image pixels around it: wide, since the line is centred and grows with
    mutations, and tall enough for a second catch line above or below it."""
    import cv2

    if img is None or img.size == 0:
        return None
    H, W = img.shape[:2]
    scale = min(1.5, 2400 / max(W, 1))
    big = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    # The popup text is white with a dark outline over the game: keeping only near-white pixels
    # removes most of the scene. Plain greyscale is the fallback.
    attempts = [255 - (big.min(axis=2) >= t).astype(np.uint8) * 255 for t in (200, 170)]
    attempts.append(cv2.cvtColor(big, cv2.COLOR_BGR2GRAY))
    for prepared in attempts:
        found = _find_caught_line(prepared, timeout)
        if found:
            break
    else:
        return None
    x0, x1, y, h = (v / scale for v in found)
    cx = (x0 + x1) / 2
    # Wide: the line is centred and grows with mutations, long names and an "Extra!" prefix.
    half = max((x1 - x0) * 1.5, W * 0.45)
    rx0, rx1 = max(0, int(cx - half)), min(W, int(cx + half))
    ry0, ry1 = max(0, int(y - 2.2 * h)), min(H, int(y + h + 2.2 * h))
    return rx0, ry0, rx1 - rx0, ry1 - ry0


def _find_caught_line(prepared: np.ndarray, timeout: float):
    import cv2

    ok, png = cv2.imencode(".png", prepared)
    if not ok:
        return None
    r = subprocess.run(["tesseract", "stdin", "stdout", "--psm", "11", "tsv"], input=png.tobytes(),
                       capture_output=True, timeout=timeout)
    rows = [l.split("\t") for l in r.stdout.decode("utf-8", "replace").splitlines()[1:]]
    words = [(c[11], *(int(v) for v in c[6:10])) for c in rows if len(c) >= 12 and c[11].strip()]
    best = None
    for text, x, y, w, h in words:
        if _similar(re.sub(r"[^a-z]", "", text.lower()), "caught") < 0.75:
            continue
        # The line: words at about the same height as "caught".
        cy = y + h / 2
        line = [(x2, y2, w2, h2) for _t, x2, y2, w2, h2 in words if abs((y2 + h2 / 2) - cy) < h * 0.6]
        x0 = min(v[0] for v in line)
        x1 = max(v[0] + v[2] for v in line)
        if best is None or (x1 - x0) > best[1] - best[0]:
            best = (x0, x1, y, h)
    return best


# ----------------------------------------------------------------------------- OCR
def tesseract_available() -> bool:
    return shutil.which("tesseract") is not None


def prepare_for_ocr(img: np.ndarray) -> np.ndarray:
    """Upscale and turn light popup text into black-on-white, which Tesseract reads best."""
    import cv2

    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    gray = cv2.resize(gray, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
    _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    # Text is usually light on a darker popup: make text black.
    if bw.mean() < 127:
        bw = 255 - bw
    return bw


def bright_text_mask(img: np.ndarray) -> np.ndarray:
    """Black-on-white image of only the bright pixels: popup text (white or coloured, with a dark
    outline) survives, most of the game scene behind it doesn't."""
    import cv2

    big = cv2.resize(img, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    mask = (big.max(axis=2) >= 190) & (big.min(axis=2) >= 120)
    return np.where(mask, 0, 255).astype(np.uint8)


def _tesseract(prepared: np.ndarray, timeout: float) -> str:
    import cv2

    ok, png = cv2.imencode(".png", prepared)
    if not ok:
        return ""
    try:
        r = subprocess.run(["tesseract", "stdin", "stdout", "--psm", "6"], input=png.tobytes(),
                           capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return ""
    return " ".join(r.stdout.decode("utf-8", "replace").split())


def outlined_text_mask(img: np.ndarray) -> np.ndarray:
    """Pixels of outlined popup text: bright, with a dark outline pixel close by. Bright parts of
    the game scene have no outline, so they drop out."""
    import cv2

    bright = (img.max(axis=2) >= 185) & (img.min(axis=2) >= 110)
    dark = (img.max(axis=2) <= 110).astype(np.uint8)
    near_dark = cv2.dilate(dark, np.ones((5, 5), np.uint8)) > 0
    return (bright & near_dark).astype(np.uint8)


def find_text_lines(img: np.ndarray) -> list[tuple[int, int, int, int]]:
    """Boxes (x, y, w, h) of the rows of outlined text in img, top to bottom.

    Text rows show up as bands of rows with many text pixels spread across a wide span; a fish
    sprite or a bright bit of scene is short and narrow by comparison."""
    mask = outlined_text_mask(img)
    h, w = mask.shape
    if not mask.any():
        return []
    rows = mask.sum(axis=1)
    on = rows >= max(4, int(rows.max() * 0.3))
    bands, start = [], None
    for y, v in enumerate(list(on) + [False]):
        if v and start is None:
            start = y
        elif not v and start is not None:
            bands.append((start, y))
            start = None
    # Bridge 1-2 row gaps inside a line (thin letter parts).
    joined = []
    for b in bands:
        if joined and b[0] - joined[-1][1] <= 3:
            joined[-1] = (joined[-1][0], b[1])
        else:
            joined.append(b)
    out = []
    for y0, y1 in joined:
        bh = y1 - y0
        if bh < 6 or bh > max(12, h * 0.4):
            continue
        colsum = mask[y0:y1].sum(axis=0)
        cols = np.flatnonzero(colsum >= 2)
        if cols.size == 0:
            continue
        # Text spans many columns; drop small stray specks far from the rest at either end.
        groups = [g for g in np.split(cols, np.flatnonzero(np.diff(cols) > bh * 3) + 1) if len(g) >= bh]
        if not groups:
            continue
        x0, x1 = int(groups[0][0]), int(groups[-1][-1]) + 1
        if x1 - x0 < bh * 4:
            continue
        out.append((x0, y0, x1 - x0, bh))
    return out


def _read_lines(img: np.ndarray, timeout: float) -> str:
    """Read each text line on its own: a big box with game scene around the text doesn't matter."""
    import cv2

    out = []
    H, W = img.shape[:2]
    for x, y, w, h in find_text_lines(img):
        pad = max(4, h // 3)
        crop = img[max(0, y - pad): min(H, y + h + pad), max(0, x - pad): min(W, x + w + pad)]
        mask = outlined_text_mask(crop)
        big = cv2.resize(np.where(mask > 0, 0, 255).astype(np.uint8), None, fx=2, fy=2,
                         interpolation=cv2.INTER_NEAREST)
        ok, png = cv2.imencode(".png", big)
        if not ok:
            continue
        try:
            r = subprocess.run(["tesseract", "stdin", "stdout", "--psm", "7"], input=png.tobytes(),
                               capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            continue
        t = " ".join(r.stdout.decode("utf-8", "replace").split())
        if t:
            out.append(t)
    return " ".join(out)


def _tsv_words(prepared: np.ndarray, timeout: float) -> list[tuple[str, int, int, int, int]]:
    import cv2

    ok, png = cv2.imencode(".png", prepared)
    if not ok:
        return []
    try:
        r = subprocess.run(["tesseract", "stdin", "stdout", "--psm", "11", "tsv"], input=png.tobytes(),
                           capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return []
    rows = [l.split("\t") for l in r.stdout.decode("utf-8", "replace").splitlines()[1:]]
    return [(c[11], *(int(v) for v in c[6:10])) for c in rows
            if len(c) >= 12 and c[11].strip() and c[10] not in ("-1",)]


def _is_marker(word: str) -> bool:
    c = re.sub(r"[^a-z]", "", word.lower())
    return _similar(c, "caught") >= 0.75 or (len(c) >= 4 and _similar(c, "extra") >= 0.8)


def _read_caught_lines(img: np.ndarray, timeout: float) -> str:
    """The catch lines anywhere in the region, read from Tesseract's sparse-text word list.

    Sparse mode finds words wherever they are, so a big box around the popup (room for long
    names, mutations and a second "Extra!" line) reads as well as a tight one. Words are put
    back into lines by height, and only lines with "caught" or "Extra" are kept."""
    import cv2

    attempts = [np.where(img.min(axis=2) >= t, 0, 255).astype(np.uint8) for t in (200, 170)]
    attempts.append(cv2.resize(prepare_for_ocr(img), None, fx=1 / 3, fy=1 / 3, interpolation=cv2.INTER_AREA))
    for prepared in attempts:
        words = _tsv_words(prepared, timeout)
        if not any(_is_marker(w[0]) for w in words):
            continue
        # Group words into lines by their bottom edge, which stays put even when a word's box
        # grows upwards into the scene behind it.
        hs = sorted(w[4] for w in words if len(re.sub(r"[^A-Za-z0-9]", "", w[0])) >= 2) or [10]
        tol = max(5, 0.7 * hs[min(len(hs) - 1, (3 * len(hs)) // 4)])
        lines = []
        for w in sorted(words, key=lambda w: w[2] + w[4]):
            bot = w[2] + w[4]
            if lines and bot - lines[-1]["first"] <= tol:
                lines[-1]["words"].append(w)
            else:
                lines.append({"first": bot, "top": w[2], "words": [w]})
        out = []
        for line in sorted(lines, key=lambda l: l["top"]):
            ws = sorted(line["words"], key=lambda w: w[1])
            if any(_is_marker(w[0]) for w in ws):
                out.append(" ".join(w[0] for w in ws))
        if out:
            return " ".join(out)
    return ""


def ocr_text(img: np.ndarray, timeout: float = 5.0) -> str:
    """Text of the catch popup region. Big regions work: the catch lines are found first and
    read from tight crops. Falls back to reading outlined text lines, then the whole region."""
    if img is None or img.size == 0:
        return ""
    caught = _read_caught_lines(img, timeout)
    if any(_similar(w, "caught") >= 0.75 for w in _words(caught)):
        return caught
    lines = _read_lines(img, timeout)
    if any(_similar(w, "caught") >= 0.75 for w in _words(lines)):
        return lines
    first = _tesseract(bright_text_mask(img), timeout)
    if any(_similar(w, "caught") >= 0.75 for w in _words(first)):
        return first
    second = _tesseract(prepare_for_ocr(img), timeout)
    return second if len(_words(second)) > len(_words(first)) and not first.strip() else (first or second)
