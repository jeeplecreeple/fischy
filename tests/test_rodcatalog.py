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
