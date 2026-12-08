"""The list of Fisch rods to pick from, with their stats.

A copy ships with Fischy (data/rods.json). "Update from Fischipedia" downloads the
Fishing Rods page from the Fischipedia wiki on your computer, reads its tables and
saves the result in ~/.cache/fisch-macro/rods.json, which is used from then on.
The old Fandom wiki is tried if Fischipedia can't be reached.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

BUNDLED = Path(__file__).resolve().parent / "data" / "rods.json"
USER_AGENT = "Fischy/1.3 (Fisch rod list for a desktop app)"

# (label, MediaWiki api.php) tried in order.
SOURCES = [
    ("Fischipedia", "https://fischipedia.org/api.php"),
    ("Fischipedia", "https://fischipedia.org/w/api.php"),
    ("Fisch Fandom wiki", "https://fisch.fandom.com/api.php"),
]
PAGES = ["Fishing_Rods", "Rods", "Fishing_Rod"]

# Table header text -> our field name.
FIELDS = [
    (re.compile(r"lure", re.I), "lure_speed"),
    (re.compile(r"luck", re.I), "luck"),
    (re.compile(r"control", re.I), "control"),
    (re.compile(r"resil", re.I), "resilience"),
    (re.compile(r"max\s*(kg|weight)|weight", re.I), "max_kg"),
    (re.compile(r"passive|abilit", re.I), "passive"),
    (re.compile(r"price|cost|obtain", re.I), "price"),
    (re.compile(r"location|where", re.I), "location"),
]
NUMERIC = {"lure_speed", "luck", "control", "resilience", "max_kg"}


def cache_path() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "fisch-macro" / "rods.json"


def load_catalog() -> dict:
    """The newest list we have: downloaded if there is one, else the bundled copy."""
    for p in (cache_path(), BUNDLED):
        try:
            data = json.loads(p.read_text())
            if data.get("rods"):
                return data
        except (OSError, ValueError):
            continue
    return {"source": "none", "rods": []}


def find(catalog: dict, name: str) -> dict | None:
    n = _norm(name)
    for r in catalog.get("rods", []):
        if _norm(r["name"]) == n:
            return r
    return None


def describe(rod: dict) -> str:
    """One line of stats, e.g. 'Lure 20% · Luck 177% · Control 0.07 · Resilience 7% · 175 kg'."""
    bits = []
    if "lure_speed" in rod:
        bits.append(f"Lure {rod['lure_speed']:g}%")
    if "luck" in rod:
        bits.append(f"Luck {rod['luck']:g}%")
    if "control" in rod:
        bits.append(f"Control {rod['control']:g}")
    if "resilience" in rod:
        bits.append(f"Resilience {rod['resilience']:g}%")
    if "max_kg" in rod:
        bits.append(f"{rod['max_kg']:g} kg")
    if rod.get("passive") and rod["passive"].lower() not in ("none", "-", "n/a"):
        bits.append(rod["passive"])
    return "  ·  ".join(bits)


def bite_timeout_for(rod: dict | None, base: float) -> float:
    """Slower lures take longer to get a bite: scale the recast timeout by the rod's lure speed."""
    if not rod or "lure_speed" not in rod:
        return base
    lure = float(rod["lure_speed"])
    return round(base * min(2.0, max(0.6, 100.0 / max(100.0 + lure, 1.0))), 1)


# ----------------------------------------------------------------------- download
def fetch_catalog(timeout: float = 20.0, opener=None) -> dict:
    """Download and parse the rods page. Raises RuntimeError with every attempt's error."""
    opener = opener or _http_get
    errors = []
    for label, api in SOURCES:
        for page in PAGES:
            url = api + "?" + urllib.parse.urlencode(
                {"action": "parse", "page": page, "prop": "text", "format": "json", "redirects": 1})
            try:
                body = opener(url, timeout)
                data = json.loads(body)
                if "error" in data:
                    errors.append(f"{label} {page}: {data['error'].get('info', 'error')}")
                    continue
                html = data["parse"]["text"]["*"] if isinstance(data["parse"]["text"], dict) \
                    else data["parse"]["text"]
                rods = parse_rod_tables(html)
            except Exception as e:  # network, JSON, layout
                errors.append(f"{label} {page}: {e}")
                continue
            if len(rods) >= 5:
                out = {"source": label, "page": page, "fetched": time.strftime("%Y-%m-%d"), "rods": rods}
                save_catalog(out)
                return out
            errors.append(f"{label} {page}: no rod tables found")
        # One working page per site is enough; if the whole site failed, try the next.
    raise RuntimeError("; ".join(errors[-4:]))


def save_catalog(data: dict, path: Path | None = None):
    p = path or cache_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")


def _http_get(url: str, timeout: float) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


# ------------------------------------------------------------------------ parsing
class _Tables(HTMLParser):
    """Collects every <table> as a grid of cell texts (rowspan/colspan ignored)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[str]]] = []
        self._stack: list[list[list[str]]] = []
        self._cell: list[str] | None = None
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self._stack.append([])
        elif tag == "tr" and self._stack:
            self._stack[-1].append([])
        elif tag in ("td", "th") and self._stack:
            self._cell = []
        elif tag in ("style", "script", "sup"):
            self._skip += 1
        elif tag == "br" and self._cell is not None:
            self._cell.append(" ")
        elif tag == "img" and self._cell is not None:
            alt = dict(attrs).get("alt") or ""
            if alt and not alt.lower().endswith((".png", ".gif", ".jpg", ".webp")):
                self._cell.append(alt)

    def handle_endtag(self, tag):
        if tag in ("style", "script", "sup"):
            self._skip = max(0, self._skip - 1)
        elif tag in ("td", "th") and self._cell is not None and self._stack:
            if self._stack[-1]:
                self._stack[-1][-1].append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "table" and self._stack:
            t = self._stack.pop()
            self.tables.append([r for r in t if r])

    def handle_data(self, data):
        if self._cell is not None and not self._skip:
            self._cell.append(data)


def _field(label: str) -> str | None:
    if re.fullmatch(r"\s*(name|rod|rods|fishing rod)\s*", label, re.I):
        return "name"
    for rx, f in FIELDS:
        if rx.search(label):
            return f
    return None


def _num(text: str):
    m = re.search(r"[-+−]?\d[\d,]*(\.\d+)?|[-+−]?\.\d+", text.replace("−", "-"))
    if not m:
        return None
    v = float(m.group(0).replace(",", "").replace("−", "-"))
    return int(v) if v.is_integer() else v


def _records(table: list[list[str]]) -> list[dict]:
    """Rows of field -> text, whichever way round the table is."""
    if len(table) < 2:
        return []
    head = [_field(c) for c in table[0]]
    if head and head[0] == "name" and sum(1 for h in head if h and h != "name") >= 2:
        # one rod per row, stats across
        return [{head[i]: c for i, c in enumerate(row) if i < len(head) and head[i]} for row in table[1:]]
    first_col = [_field(r[0]) if r else None for r in table]
    if first_col[0] == "name" and sum(1 for f in first_col if f and f != "name") >= 2:
        # transposed: rods across, one stat per row (the Fandom layout)
        names = table[0][1:]
        recs = [{"name": n} for n in names]
        for r, f in zip(table[1:], first_col[1:]):
            if not f or f == "name":
                continue
            for i, cell in enumerate(r[1:len(names) + 1]):
                recs[i][f] = cell
        return recs
    return []


def parse_rod_tables(html: str) -> list[dict]:
    p = _Tables()
    p.feed(html)
    rods: dict[str, dict] = {}
    for t in p.tables:
        for rec in _records(t):
            name = (rec.get("name") or "").strip()
            if not name or len(name) > 60 or _field(name) == "name":
                continue
            rod = {"name": name}
            for k, v in rec.items():
                if k == "name" or v is None:
                    continue
                if k in NUMERIC:
                    n = _num(v)
                    if n is not None:
                        rod[k] = n
                elif v.strip():
                    rod[k] = v.strip()
            rods.setdefault(_norm(name), rod).update(rod)
    return list(rods.values())


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())
