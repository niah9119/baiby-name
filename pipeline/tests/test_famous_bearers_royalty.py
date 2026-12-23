"""Royalty is selected by what makes a person royal, not by their occupation (#180).

Everything here runs on recorded SPARQL responses: no network.
"""

import csv
from pathlib import Path

import pytest

from pipeline import generate_famous_bearers as gfb

COMMITTED_CSV = Path(gfb.__file__).resolve().parent / "data" / "famous_bearers" / "famous_bearers.csv"

UNIVERSE = {"Anne", "Carl", "Carlos", "Catherine", "Christian", "Edward", "Ernest", "Genghis",
            "Henry", "Karl", "Magnus", "Mehmed", "Avni", "Michael", "William"}


def row(qid, label, given, sitelinks, titles="", aliases=""):
    """One row of a SPARQL response."""
    return {"person": f"http://www.wikidata.org/entity/{qid}", "personLabel": label,
            "sitelinks": str(sitelinks), "givenNames": given, "aliases": aliases, "titles": titles}


def collect(*rows, **kwargs):
    seen = {}
    gfb.collect_royal(rows, UNIVERSE, seen, **kwargs)
    return {b["public_name"]: b for b in seen.values()}


# --- the queries --------------------------------------------------------------------


def test_the_query_asks_for_the_evidence_at_its_bar():
    assert "?person wdt:P53 wd:Q81589" in gfb.royal_query("house", "Q81589", 35)
    assert "?person (wdt:P39|wdt:P97) wd:Q18810062" in gfb.royal_query("position", "Q18810062", 25)
    assert "?sitelinks >= 25" in gfb.royal_query("position", "Q18810062", 25)


def test_every_launch_kingdom_has_its_monarchs_and_its_family():
    for realm in ("GB", "SE", "NO", "DK"):
        entries = [e for e in gfb.ROYAL_EVIDENCE if e[3] == realm]
        assert any(e[2].startswith("Monarch of") for e in entries), realm
        assert any(e[0] == "house" for e in entries), realm


@pytest.mark.parametrize("status,text", [(500, "error"), (200, "person,personLabel\n")])
def test_a_failed_or_empty_query_stops_the_run(monkeypatch, status, text):
    """A partial royal list would silently drop people from the CSV."""
    class Response:
        status_code = status
    Response.text = text
    monkeypatch.setattr(gfb.requests, "get", lambda *a, **k: Response)
    monkeypatch.setattr(gfb.time, "sleep", lambda s: None)
    with pytest.raises(RuntimeError, match="House of Windsor"):
        gfb.run_royal(("house", "Q81589", "House of Windsor", "GB", 35))


# --- who is included ----------------------------------------------------------------


def test_a_prince_with_no_occupation_is_included():
    got = collect(row("Q36812", "William, Prince of Wales", "William", 112, "Prince of Wales"), cc="GB")
    assert got["William, Prince of Wales"]["country"] == "GB"


def test_a_bearer_below_the_bar_is_excluded():
    got = collect(row("Q1", "Anne the Obscure", "Anne", 34), row("Q2", "Anne the Known", "Anne", 35),
                  cc="GB", bar=35)
    assert list(got) == ["Anne the Known"]


def test_a_bearer_with_no_name_in_the_universe_is_dropped():
    assert collect(row("Q1", "Xylophonium of Sweden", "Xylophonium", 90), cc="SE") == {}


def test_a_foreign_monarch_reached_through_a_launch_family_needs_the_worldwide_bar():
    hanover = row("Q162302", "Ernest Augustus, King of Hanover", "Ernest", 48,
                  "Prince of the United Kingdom|King of Hanover")
    assert collect(hanover | {"personLabel": "Ernest Augustus of Hanover"}, cc="GB") == {}


# --- names --------------------------------------------------------------------------


def test_a_regnal_alias_confirms_the_given_name():
    """Labelled "Carl XII", named "Karl": both count. "Carlos XII" is a translation."""
    got = collect(row("Q52934", "Carl XII of Sweden", "Karl", 81, "Monarch of Sweden",
                      "Karl XII|Carlos XII|Madman of the North"), cc="SE")
    assert set(got["Carl XII of Sweden"]["given_names"].split(";")) == {"Carl", "Karl"}


def test_mehmed_is_not_linked_to_his_pen_name():
    got = collect(row("Q34503", "Mehmed II", "Mehmed", 160, "", "Avni"))
    assert got["Mehmed II"]["given_names"] == "Mehmed"


# --- the country --------------------------------------------------------------------


@pytest.mark.parametrize("text,realm", [
    ("Queen of England", "GB"), ("King of Scotland", "GB"), ("Monarch of the United Kingdom", "GB"),
    ("King of Denmark", "DK"), ("Crown Princess of Sweden", "SE"), ("Harald V of Norway", "NO"),
    ("Duke of Edinburgh", None), ("", None),
])
def test_realm_of(text, realm):
    assert gfb.realm_of(text) == realm


@pytest.mark.parametrize("cc", ["GB", None])
def test_a_monarch_of_england_is_tagged_gb(cc):
    got = collect(row("Q38370", "Henry VIII of England", "Henry", 121, "Monarch of England|King of Ireland"),
                  row("Q37594", "William the Conqueror", "William", 121, "Duke of Normandy|Monarch of England"),
                  cc=cc)
    assert [b["country"] for b in got.values()] == ["GB", "GB"]


def test_the_realm_in_the_name_wins_over_the_query():
    """The wrong links of #180: each was tagged with the country its query ran for."""
    got = collect(
        row("Q930013", "Michael I of Romania", "Michael", 200, "King of Romania"),
        row("Q153940", "Christian I of Denmark", "Christian", 61, "Monarch of Sweden|Monarch of Denmark"),
        row("Q347954", "Magnus I of Sweden", "Magnus", 40, "Monarch of Sweden"),
        cc="GB")
    assert {n: b["country"] for n, b in got.items()} == {
        "Michael I of Romania": "WW", "Christian I of Denmark": "DK", "Magnus I of Sweden": "SE"}


def test_a_foreign_king_who_also_held_our_crown_is_not_ours():
    """Philip II of Spain was King of England by marriage, and has no "King of Spain" title."""
    assert gfb.royal_country("Philip II of Spain", ["Monarch of England", "King of Naples"], "GB") == "WW"


def test_a_bearer_whose_name_says_no_realm_takes_the_country_of_the_evidence():
    assert collect(row("Q590227", "Edward VIII", "Edward", 109), cc="GB")["Edward VIII"]["country"] == "GB"


def test_a_world_monarch_is_worldwide():
    assert collect(row("Q720", "Genghis Khan", "Genghis", 200))["Genghis Khan"]["country"] == "WW"


# --- the regression check -----------------------------------------------------------


@pytest.mark.parametrize("qid,name,wrong,right", [
    ("Q930013", "Michael I of Romania", "GB", "WW"),
    ("Q153940", "Christian I of Denmark", "SE", "DK"),
    ("Q347954", "Magnus I of Sweden", "DK", "SE"),
    ("Q1", "Someone of Norway", "GB", "NO"),
])
def test_a_country_that_contradicts_the_name_stops_the_run(qid, name, wrong, right):
    bearer = {"wikidata_id": qid, "public_name": name}
    gfb.check_realm_tags([bearer | {"country": right}])
    with pytest.raises(SystemExit, match=name):
        gfb.check_realm_tags([bearer | {"country": wrong}])


# --- the generated file and its diff ------------------------------------------------


def test_royalty_only_replaces_the_royal_rows_and_writes_the_diff(tmp_path, monkeypatch):
    def old(name, sub, given, cc, qid):
        return {"public_name": name, "subcategory": sub, "given_names": given, "country": cc, "wikidata_id": qid}
    out = tmp_path / "bearers.csv"
    star = old("Lionel Messi", "SPORTS_STAR", "Lionel;Leo", "WW", "Q615")
    with open(out, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(star))
        w.writeheader()
        w.writerows([old("Edward VIII", "ROYALTY", "Edward", "SE", "Q590227"),
                     old("Michael I of Romania", "ROYALTY", "Mihai", "GB", "Q930013"), star])
    monkeypatch.setattr(gfb, "_load_universe", lambda: UNIVERSE)
    monkeypatch.setattr(gfb, "ROYAL_EVIDENCE", [("house", "Q81589", "House of Windsor", "GB", 35)])
    monkeypatch.setattr(gfb, "run_royal", lambda evidence: [
        row("Q36812", "William, Prince of Wales", "William", 112), row("Q590227", "Edward VIII", "Edward", 109)])

    gfb.main(out, royalty_only=True)

    with open(out, encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert [r["public_name"] for r in rows] == ["William, Prince of Wales", "Edward VIII", "Lionel Messi"]
    assert rows[-1] == star
    diff = (tmp_path / "bearers.royalty-diff.txt").read_text(encoding="utf-8")
    assert "before: 2 (GB=1, SE=1)" in diff and "after:  2 (GB=2)" in diff
    added, rest = diff.split("== REMOVED")
    removed, changed = rest.split("== CHANGED")
    assert "William, Prince of Wales" in added and "house: House of Windsor" in added
    assert "Michael I of Romania" in removed
    assert "Edward VIII" in changed and "was SE" in changed


# --- the committed CSV --------------------------------------------------------------


@pytest.fixture(scope="module")
def committed():
    with open(COMMITTED_CSV, encoding="utf-8", newline="") as fh:
        return [r for r in csv.DictReader(fh) if r["subcategory"] == "ROYALTY"]


@pytest.mark.parametrize("name,country", [
    ("William", "GB"), ("Henry", "GB"), ("Harry", "GB"), ("Philip", "GB"),
    ("Anne", "GB"), ("Charlotte", "GB"), ("Catherine", "GB"), ("Diana", "GB"),
    ("Estelle", "SE"), ("Oscar", "SE"), ("Karl", "SE"), ("Erik", "SE"),
    ("Haakon", "NO"), ("Ingrid", "NO"),
    ("Mary", "DK"), ("Christian", "DK"),
])
def test_the_committed_csv_links_the_names_the_issue_asks_for(committed, name, country):
    assert name in {n for r in committed if r["country"] == country for n in r["given_names"].split(";")}


def test_the_committed_csv_has_no_wrong_links(committed):
    gfb.check_realm_tags(committed)
    assert not any("Avni" in r["given_names"].split(";") for r in committed)
