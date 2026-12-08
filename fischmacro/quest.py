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


def ocr_text(img: np.ndarray, timeout: float = 5.0) -> str:
    import cv2

    if img is None or img.size == 0:
        return ""
    ok, png = cv2.imencode(".png", prepare_for_ocr(img))
    if not ok:
        return ""
    r = subprocess.run(["tesseract", "stdin", "stdout", "--psm", "6"], input=png.tobytes(),
                       capture_output=True, timeout=timeout)
    return " ".join(r.stdout.decode("utf-8", "replace").split())
