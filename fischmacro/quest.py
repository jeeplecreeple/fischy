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
        kg = next((j for j, w in enumerate(seg) if "kg" in w.lower()), None)
        seg = seg[:kg + 1] if kg is not None else seg[:8]
        if seg:
            out.append(" ".join(seg))
    return out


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


def ocr_text(img: np.ndarray, timeout: float = 5.0) -> str:
    """Text of the catch popup region. Tries the bright-text mask first (works over a busy game
    scene and in a tall region), then the plain threshold."""
    if img is None or img.size == 0:
        return ""
    first = _tesseract(bright_text_mask(img), timeout)
    if any(_similar(w, "caught") >= 0.75 for w in _words(first)):
        return first
    second = _tesseract(prepare_for_ocr(img), timeout)
    return second if len(_words(second)) > len(_words(first)) and not first.strip() else (first or second)
