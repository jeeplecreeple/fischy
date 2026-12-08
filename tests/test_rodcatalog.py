"""Rod list: parsing wiki tables in both layouts, the download fallbacks, and lure-speed timing."""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["XDG_CACHE_HOME"] = tempfile.mkdtemp()

from fischmacro import rodcatalog as R  # noqa: E402

# One rod per row, like most MediaWiki wikis.
ROWS_HTML = """
<table class="wikitable sortable">
<tr><th>Name</th><th>Price</th><th>Lure Speed</th><th>Luck</th><th>Control</th><th>Resilience</th>
<th>Max Kg</th><th>Passive</th></tr>
<tr><td><a href="/wiki/Lucky_Rod"><img alt="Lucky Rod.png" src="x"></a> Lucky Rod</td><td>4,500C$</td>
<td>20%</td><td>177%</td><td>0.07</td><td>7%</td><td>175</td><td>None</td></tr>
<tr><td>Fast Rod<sup>[1]</sup></td><td>4,000C$</td><td>70%</td><td>10%</td><td>0.05</td><td>&minus;5%</td>
<td>175</td><td>None</td></tr>
<tr><td>Long Rod</td><td>3,000C$</td><td>20%</td><td>80%</td><td>-0.1</td><td>20%</td><td>250</td>
<td>Increase rope length</td></tr>
</table>
<table><tr><th>Bait</th><th>Luck</th></tr><tr><td>Worm</td><td>10</td></tr></table>
"""

# Rods across, one stat per row (the Fandom wiki's layout).
COLS_HTML = """
<table class="article-table">
<tr><th>Name</th><th>Steady Rod</th><th>Fortune Rod</th><th>Rapid Rod</th></tr>
<tr><th>Lure Speed (%)</th><td>-10</td><td>-15</td><td>45</td></tr>
<tr><th>Luck (%)</th><td>35</td><td>145</td><td>-30</td></tr>
<tr><th>Control</th><td>0.05</td><td>0</td><td>0.03</td></tr>
<tr><th>Resilience (%)</th><td>30</td><td>5</td><td>-20</td></tr>
<tr><th>Passive</th><td>None</td><td>None</td><td>None</td></tr>
</table>
"""


def test_parses_one_rod_per_row():
    rods = {r["name"]: r for r in R.parse_rod_tables(ROWS_HTML)}
    assert set(rods) == {"Lucky Rod", "Fast Rod", "Long Rod"}  # bait table ignored
    assert rods["Lucky Rod"]["luck"] == 177 and rods["Lucky Rod"]["control"] == 0.07
    assert rods["Fast Rod"]["resilience"] == -5  # unicode minus
    assert rods["Long Rod"]["passive"] == "Increase rope length"
    assert rods["Lucky Rod"]["price"] == "4,500C$"


def test_parses_rods_across_columns():
    rods = {r["name"]: r for r in R.parse_rod_tables(COLS_HTML)}
    assert set(rods) == {"Steady Rod", "Fortune Rod", "Rapid Rod"}
    assert rods["Rapid Rod"]["lure_speed"] == 45 and rods["Fortune Rod"]["luck"] == 145


def test_fetch_falls_back_to_next_source_and_caches():
    tried = []

    def opener(url, timeout):
        tried.append(url)
        if "fischipedia" in url:
            raise OSError("connection refused")
        return json.dumps({"parse": {"text": {"*": ROWS_HTML + COLS_HTML}}})

    try:
        data = R.fetch_catalog(opener=opener)
        assert data["source"] == "Fisch Fandom wiki" and len(data["rods"]) == 6
        assert any("fischipedia.org" in u for u in tried)
        assert R.load_catalog()["source"] == "Fisch Fandom wiki"  # cached and used from now on
    finally:
        R.cache_path().unlink(missing_ok=True)


def test_fetch_reports_every_failure():
    def opener(url, timeout):
        raise OSError("offline")

    try:
        R.fetch_catalog(opener=opener)
    except RuntimeError as e:
        assert "offline" in str(e)
    else:
        raise AssertionError("expected an error")


def test_bundled_list_and_lookup():
    cat = R.load_catalog()
    assert cat["source"] == "bundled" and len(cat["rods"]) > 100
    lucky = R.find(cat, "lucky  rod")
    assert lucky and "Luck 177%" in R.describe(lucky)


def test_bite_timeout_follows_lure_speed():
    assert R.bite_timeout_for({"lure_speed": 70}, 30) < 30 < R.bite_timeout_for({"lure_speed": -10}, 30)
    assert R.bite_timeout_for({"name": "x"}, 30) == 30
    assert R.bite_timeout_for(None, 30) == 30


# A rod page's source, as MediaWiki returns it (Fischipedia/Fandom style infobox template).
LUCKY_WIKITEXT = """{{Rod Infobox
|image = Lucky Rod.png
|price = 4,500{{C$}}
|lure_speed = 20%
|luck = 177%<ref>Patch notes</ref>
|control = 0.07
|resilience = 7%
|max_kg = 175
|passive = [[Passives|None]]
}}
The '''Lucky Rod''' is a rod sold at [[Moosewood]]."""

FANDOM_INFOBOX = """<aside class="portable-infobox"><h2 class="pi-title">Steady Rod</h2>
<div class="pi-item pi-data"><h3 class="pi-data-label pi-secondary-font">Lure Speed</h3>
<div class="pi-data-value pi-font">-10%</div></div>
<div class="pi-item pi-data"><h3 class="pi-data-label">Luck</h3><div class="pi-data-value">35%</div></div>
<div class="pi-item pi-data"><h3 class="pi-data-label">Control</h3><div class="pi-data-value">0.05</div></div>
</aside>"""

TABLE_INFOBOX = """<table class="infobox"><tr><th colspan="2">Rapid Rod</th></tr>
<tr><th>Lure Speed</th><td>45%</td></tr><tr><th>Luck</th><td>&minus;30%</td></tr>
<tr><th>Resilience</th><td>-20%</td></tr></table>"""


def test_reads_rod_page_infoboxes():
    w = R.parse_infobox_wikitext(LUCKY_WIKITEXT)
    assert w == {"price": "4,500C$", "lure_speed": 20, "luck": 177, "control": 0.07, "resilience": 7,
                 "max_kg": 175, "passive": "None"}
    assert R.parse_infobox_html(FANDOM_INFOBOX) == {"lure_speed": -10, "luck": 35, "control": 0.05}
    assert R.parse_infobox_html(TABLE_INFOBOX) == {"lure_speed": 45, "luck": -30, "resilience": -20}


def test_fetch_reads_every_rod_page():
    """List page gives names only; stats come from each rod's own page (wikitext, then HTML)."""
    from urllib.parse import parse_qs, urlparse

    names_only = ("<table><tr><th>Name</th><th>Price</th><th>Location</th></tr>"
                  + "".join(f"<tr><td>{n}</td><td>1C$</td><td>Moosewood</td></tr>"
                            for n in ("Lucky Rod", "Steady Rod", "Rapid Rod", "Fast Rod", "Long Rod"))
                  + "</table>")
    seen = []

    def opener(url, timeout):
        q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
        assert "fischipedia.org" in url
        seen.append(q)
        if q["action"] == "parse" and q["page"] == "Fishing_Rods":
            return json.dumps({"parse": {"text": names_only}})
        if q["action"] == "query" and q.get("list") == "categorymembers":
            return json.dumps({"query": {"categorymembers": [{"title": "Trident Rod"}]}})
        if q["action"] == "query" and q.get("prop") == "revisions":
            asked = q["titles"].split("|")
            pages = [{"title": "Lucky Rod", "revisions": [{"slots": {"main": {"content": LUCKY_WIKITEXT}}}]}]
            pages += [{"title": t, "revisions": [{"slots": {"main": {"content": "No infobox here."}}}]}
                      for t in asked if t != "Lucky Rod"]
            return json.dumps({"query": {"pages": pages}})
        if q["action"] == "parse":
            html = {"Steady Rod": FANDOM_INFOBOX, "Rapid Rod": TABLE_INFOBOX}.get(q["page"], "<p>stub</p>")
            return json.dumps({"parse": {"text": {"*": html}}})
        raise AssertionError(q)

    steps = []
    try:
        data = R.fetch_catalog(opener=opener, progress=lambda d, t, m: steps.append((d, t)),
                               per_page_delay=0)
    finally:
        R.cache_path().unlink(missing_ok=True)
    rods = {r["name"]: r for r in data["rods"]}
    assert data["source"] == "Fischipedia" and data["rod_pages_read"] == 3
    assert set(rods) == {"Lucky Rod", "Steady Rod", "Rapid Rod", "Fast Rod", "Long Rod", "Trident Rod"}
    assert rods["Lucky Rod"]["luck"] == 177 and rods["Steady Rod"]["luck"] == 35
    assert rods["Rapid Rod"]["lure_speed"] == 45 and rods["Fast Rod"]["location"] == "Moosewood"
    batch = [q for q in seen if q.get("prop") == "revisions"]
    assert len(batch) == 1 and len(batch[0]["titles"].split("|")) == 6  # one request for all pages
    assert steps[-1] == (6, 6)


def test_finds_rods_missing_from_the_overview_tables():
    """Rods that only have their own page (e.g. event rods) come from the infobox's users and the
    rod categories the known rods are in."""
    from urllib.parse import parse_qs, urlparse

    overview = ("<table><tr><th>Name</th><th>Luck</th><th>Lure</th><th>Control</th></tr>"
                + "".join(f"<tr><td>{n}</td><td>1</td><td>1</td><td>0</td></tr>"
                          for n in ("Lucky Rod", "Fast Rod", "Long Rod", "Steady Rod", "Rapid Rod"))
                + "</table>")
    pages_src = {t: LUCKY_WIKITEXT.replace("Lucky Rod", t) for t in
                 ("Lucky Rod", "Fast Rod", "Long Rod", "Steady Rod", "Rapid Rod", "Rod of Serenades",
                  "Serenade of the Sirens", "Harvest Scythe")}
    seen = []

    def opener(url, timeout):
        q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
        seen.append(q)
        if q["action"] == "parse" and q["page"] == "Fishing_Rods":
            return json.dumps({"parse": {"text": overview}})
        if q.get("prop") == "revisions|categories":
            return json.dumps({"query": {"pages": [
                {"title": t, "revisions": [{"slots": {"main": {"content": pages_src[t]}}}],
                 "categories": [{"title": "Category:Rods"}, {"title": "Category:Event Rods"},
                                {"title": "Category:Moosewood"}]}
                for t in q["titles"].split("|")]}})
        if q.get("list") == "embeddedin":
            assert q["eititle"] == "Template:Rod Infobox"
            if "eicontinue" not in q:  # two pages of results
                return json.dumps({"query": {"embeddedin": [{"title": "Lucky Rod"}, {"title": "Rod of Serenades"}]},
                                   "continue": {"eicontinue": "x", "continue": "-||"}})
            return json.dumps({"query": {"embeddedin": [{"title": "Serenade of the Sirens"}]}})
        if q.get("list") == "categorymembers":
            if q["cmtitle"] == "Category:Event Rods":
                return json.dumps({"query": {"categorymembers": [{"title": "Harvest Scythe"},
                                                                 {"title": "Rod Tier List"}]}})
            return json.dumps({"query": {"categorymembers": []}})
        if q.get("prop") == "revisions":
            return json.dumps({"query": {"pages": [
                {"title": t, "revisions": [{"slots": {"main": {"content": pages_src.get(t, "")}}}]}
                for t in q["titles"].split("|")]}})
        return json.dumps({"parse": {"text": "<p>stub</p>"}})

    try:
        data = R.fetch_catalog(opener=opener, per_page_delay=0)
    finally:
        R.cache_path().unlink(missing_ok=True)
    names = {r["name"] for r in data["rods"]}
    assert {"Rod of Serenades", "Serenade of the Sirens", "Harvest Scythe"} <= names
    assert "Rod Tier List" not in names and len(names) == 8
    assert data["infobox"] == "Rod Infobox"
    serenade = next(r for r in data["rods"] if r["name"] == "Rod of Serenades")
    assert serenade["luck"] == 177  # its own page was read for stats
    assert not any(q.get("cmtitle") == "Category:Moosewood" for q in seen)  # only rod categories
