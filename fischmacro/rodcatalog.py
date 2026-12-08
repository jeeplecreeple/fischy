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
CATEGORIES = ["Category:Rods", "Category:Fishing Rods", "Category:Fishing rods"]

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
def _api(opener, api: str, params: dict, timeout: float) -> dict:
    url = api + "?" + urllib.parse.urlencode({**params, "format": "json"})
    data = json.loads(opener(url, timeout))
    if "error" in data:
        raise RuntimeError(data["error"].get("info", "API error"))
    return data


def _list_page(opener, api, timeout) -> tuple[str, list[dict]]:
    """Rods (with whatever stats its tables show) from the wiki's rods overview page."""
    errors = []
    for page in PAGES:
        try:
            data = _api(opener, api, {"action": "parse", "page": page, "prop": "text", "redirects": 1}, timeout)
            text = data["parse"]["text"]
            rods = parse_rod_tables(text["*"] if isinstance(text, dict) else text)
            if len(rods) >= 5:
                return page, rods
            errors.append(f"{page}: no rod tables found")
        except Exception as e:
            errors.append(f"{page}: {e}")
    raise RuntimeError("; ".join(errors))


def _query_all(opener, api, params: dict, key: str, timeout) -> list[dict]:
    """Run a list query and follow `continue` until every result is in."""
    out, cont = [], {}
    for _ in range(20):
        data = _api(opener, api, {"action": "query", **params, **cont}, timeout)
        out += data.get("query", {}).get(key, [])
        if "continue" not in data:
            break
        cont = {k: v for k, v in data["continue"].items()}
    return out


def _category_rods(opener, api, timeout, extra_categories=()) -> list[str]:
    names = []
    for cat in list(CATEGORIES) + [c for c in extra_categories if c not in CATEGORIES]:
        try:
            members = _query_all(opener, api, {"list": "categorymembers", "cmtitle": cat, "cmlimit": 500,
                                               "cmnamespace": 0}, "categorymembers", timeout)
            names += [m["title"] for m in members]
        except Exception:
            continue
    return names


def _infobox_and_categories(opener, api, sample: list[str], timeout) -> tuple[str | None, list[str]]:
    """Look at a few known rod pages: which template is their infobox, and which rod-ish
    categories are they in. Every page using that template is a rod, whatever it's called."""
    try:
        data = _api(opener, api, {"action": "query", "prop": "revisions|categories", "rvprop": "content",
                                  "rvslots": "main", "titles": "|".join(sample[:5]), "redirects": 1,
                                  "cllimit": 50, "formatversion": 2}, timeout)
    except Exception:
        return None, []
    counts: dict[str, int] = {}
    cats: set[str] = set()
    for pg in data.get("query", {}).get("pages", []):
        for c in pg.get("categories", []):
            if re.search(r"\brods?\b", c["title"], re.I):
                cats.add(c["title"])
        revs = pg.get("revisions") or []
        if not revs:
            continue
        rev = revs[0]
        text = rev.get("slots", {}).get("main", {}).get("content") or rev.get("content") or ""
        name = infobox_template_name(text)
        if name:
            counts[name] = counts.get(name, 0) + 1
    best = max(counts, key=counts.get) if counts else None
    return best, sorted(cats)


def _template_users(opener, api, template: str, timeout) -> list[str]:
    title = template if template.lower().startswith("template:") else "Template:" + template
    try:
        pages = _query_all(opener, api, {"list": "embeddedin", "eititle": title, "einamespace": 0,
                                         "eilimit": 500}, "embeddedin", timeout)
    except Exception:
        return []
    return [p["title"] for p in pages]


def fetch_catalog(timeout: float = 20.0, opener=None, progress=None, per_page_delay: float = 0.15) -> dict:
    """Download the rod list, then every rod's own page for its stats.

    progress(done, total, message) is called as it goes. Raises RuntimeError if no wiki works.
    """
    opener = opener or _http_get
    say = progress or (lambda *a: None)
    errors = []
    for label, api in SOURCES:
        try:
            say(0, 0, f"Reading the rod list from {label}")
            page, rods = _list_page(opener, api, timeout)
        except Exception as e:
            errors.append(f"{label}: {e}")
            continue
        # The overview tables don't list every rod (event and limited rods are often missing),
        # so also take every page that uses the rod infobox, and every page in the rod categories.
        by_name = {_norm(r["name"]): r for r in rods}
        say(0, 0, "Finding every rod page")
        template, cats = _infobox_and_categories(opener, api, [r["name"] for r in rods], timeout)
        found = (_template_users(opener, api, template, timeout) if template else []) \
            + _category_rods(opener, api, timeout, cats)
        for title in found:
            if not _skip_title(title):
                by_name.setdefault(_norm(title), {"name": title})
        rods = list(by_name.values())
        pages_read = _fill_from_rod_pages(opener, api, rods, timeout, say, per_page_delay)
        out = {"source": label, "page": page, "fetched": time.strftime("%Y-%m-%d"),
               "infobox": template,
               "rod_pages_read": pages_read, "rods": sorted(rods, key=lambda r: r["name"].lower())}
        save_catalog(out)
        return out
    raise RuntimeError("; ".join(errors[-3:]))


def _fill_from_rod_pages(opener, api, rods: list[dict], timeout, say, delay) -> int:
    """Read each rod's own page. Wikitext in batches of 50 first, then the rendered page for any
    rod whose infobox couldn't be read that way. Returns how many rod pages gave stats."""
    total = len(rods)
    by_title = {r["name"]: r for r in rods}
    got: set[str] = set()
    titles = list(by_title)
    for i in range(0, total, 50):
        batch = titles[i:i + 50]
        say(i, total, "Reading rod pages")
        try:
            data = _api(opener, api, {"action": "query", "prop": "revisions", "rvprop": "content",
                                      "rvslots": "main", "titles": "|".join(batch), "redirects": 1,
                                      "formatversion": 2}, timeout)
        except Exception:
            continue
        q = data.get("query", {})
        back = {}  # page title -> the name we asked for
        for m in q.get("normalized", []) + q.get("redirects", []):
            back[m["to"]] = back.get(m["from"], m["from"])
        for pg in q.get("pages", []):
            revs = pg.get("revisions") or []
            if not revs:
                continue
            rev = revs[0]
            text = rev.get("slots", {}).get("main", {}).get("content") or rev.get("content") or rev.get("*", "")
            stats = parse_infobox_wikitext(text)
            asked = back.get(pg["title"], pg["title"])
            rod = by_title.get(asked) or by_title.get(pg["title"])
            if rod is not None and stats:
                rod.update(stats)
                got.add(rod["name"])
        time.sleep(delay)
    missing = [t for t in titles if t not in got]
    for n, title in enumerate(missing):
        say(total - len(missing) + n, total, f"Reading {title}")
        try:
            data = _api(opener, api, {"action": "parse", "page": title, "prop": "text", "redirects": 1}, timeout)
            text = data["parse"]["text"]
            stats = parse_infobox_html(text["*"] if isinstance(text, dict) else text)
        except Exception:
            stats = {}
        if stats:
            by_title[title].update(stats)
            got.add(title)
        time.sleep(delay)
    say(total, total, "Done")
    return len(got)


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


# --------------------------------------------------------------- rod page infoboxes
def _clean_wikitext(v: str) -> str:
    v = re.sub(r"<ref[^>]*/>|<ref[^>]*>.*?</ref>", "", v, flags=re.S | re.I)
    v = re.sub(r"<!--.*?-->", "", v, flags=re.S)
    v = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", v)  # [[link|text]] -> text
    v = re.sub(r"\{\{[^{}|]*\|([^{}]*)\}\}", r"\1", v)  # {{tpl|x}} -> x
    v = re.sub(r"\{\{([^{}]*)\}\}", r"\1", v)
    v = re.sub(r"<[^>]+>", " ", v)
    v = v.replace("\'\'\'", "").replace("\'\'", "")
    return " ".join(v.split())


def _skip_title(title: str) -> bool:
    """Overview and list pages that sit in rod categories but aren't a rod."""
    return _norm(title) in {_norm(p) for p in PAGES} or bool(
        re.search(r"(^|\s)(list|tier|guide|enchant|skin|bobber)s?(\s|$)|/", title, re.I))


def infobox_template_name(text: str) -> str | None:
    """Name of the first template with several named parameters (the page's infobox)."""
    i = 0
    while True:
        start = (text or "").find("{{", i)
        if start < 0:
            return None
        m = re.match(r"\{\{\s*([^|{}]+?)\s*(\||\}\})", text[start:])
        if m and len(_parse_template_at(text, start)) >= 3:
            return m.group(1).replace("_", " ").strip()
        i = start + 2


def _parse_template_at(text: str, start: int) -> dict[str, str]:
    """Named parameters of the template that opens at text[start] ("{{")."""
    depth, j, parts, cur = 0, start, [], []
    while j < len(text):
        two = text[j:j + 2]
        if two in ("{{", "[["):
            depth += 1
            cur.append(two)
            j += 2
            continue
        if two in ("}}", "]]"):
            depth -= 1
            if depth == 0:
                break
            cur.append(two)
            j += 2
            continue
        if text[j] == "|" and depth == 1:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(text[j])
        j += 1
    parts.append("".join(cur))
    params = {}
    for part in parts[1:]:
        if "=" in part:
            k, v = part.split("=", 1)
            params[k.strip().lower()] = v.strip()
    return params


def _template_params(text: str) -> dict[str, str]:
    """Named parameters of the page's infobox: the first template with several of them."""
    best: dict[str, str] = {}
    i = 0
    while True:
        start = text.find("{{", i)
        if start < 0:
            return best
        params = _parse_template_at(text, start)
        if len(params) >= 4:
            return params
        if len(params) > len(best):
            best = params
        i = start + 2


def _stats_from_pairs(pairs) -> dict:
    out = {}
    for label, value in pairs:
        f = _field(label.replace("_", " "))
        if not f or f == "name" or f in out:
            continue
        if f in NUMERIC:
            n = _num(value)
            if n is not None:
                out[f] = n
        elif value:
            out[f] = value
    return out


def parse_infobox_wikitext(text: str) -> dict:
    params = _template_params(text or "")
    return _stats_from_pairs((k, _clean_wikitext(v)) for k, v in params.items())


def parse_infobox_html(html: str) -> dict:
    """Stats from a rendered rod page: Fandom-style portable infobox, or a label/value table."""
    pairs = []
    for m in re.finditer(r'<h3[^>]*pi-data-label[^>]*>(.*?)</h3>\s*<div[^>]*pi-data-value[^>]*>(.*?)</div>',
                         html, re.S | re.I):
        pairs.append(tuple(" ".join(re.sub(r"<[^>]+>", " ", g).split()) for g in m.groups()))
    if not pairs:
        p = _Tables()
        p.feed(html)
        for t in p.tables:
            pairs += [(r[0], r[1]) for r in t if len(r) == 2]
    return _stats_from_pairs(pairs)


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())
