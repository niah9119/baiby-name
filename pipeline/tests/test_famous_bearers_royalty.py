"""Royalty is selected by what makes a person royal, not by their occupation (#180).

Every test here runs on recorded SPARQL responses: no network, no Wikidata.
"""

import csv
from pathlib import Path

import pytest

from pipeline import generate_famous_bearers as gfb

COMMITTED_CSV = Path(gfb.__file__).resolve().parent.parent / "data" / "famous_bearers" / "famous_bearers.csv"


def row(**overrides):
    """One row of a recorded SPARQL response, in the CSV shape the parser reads."""
    base = {
        "person": "http://www.wikidata.org/entity/Q1",
        "personLabel": "Someone of Denmark",
        "sitelinks": "100",
        "evidence": "house",
        "title": "",
        "matched": "",
        "givenNames": "Someone",
        "aliases": "",
        "realm": "",
    }
    base.update(overrides)
    return base


UNIVERSE = {"Someone", "William", "Henry", "Victoria", "Anne", "Charlotte", "Mary", "Christian"}


# --- the query itself ---------------------------------------------------------------


def test_a_query_is_built_for_every_kind_of_royal_evidence():
    """The old selection asked for an occupation only; that is what left out every
    prince, princess and consort."""
    kinds = {kind for kind, _qid, _label, _thr in gfb.royal_queries()}
    assert kinds == {"house", "office", "title"} or kinds == {"house", "occupation", "title"}
    queries = {label: gfb.royal_query(kind, qid, label, thr)
               for kind, qid, label, thr in gfb.royal_queries()}
    # royal house: membership in the house is the evidence
    assert "wdt:P53" in queries["House of Bernadotte"]
    # royal title: a noble title whose English label we know
    assert "wdt:P97" in queries["Prince of Wales"]
    # royal office: the matched occupation is proved with a label triple
    assert "wdt:P106" in queries["monarch"]


def test_the_english_kingdoms_are_mapped_to_gb_in_the_realm_words():
    """Henry VIII and William the Conqueror held no UK citizenship: their realm can only
    come from the title they bear."""
    assert gfb.realm_of("Queen of England") == "GB"
    assert gfb.realm_of("King of Scotland") == "GB"
    assert gfb.realm_of("Monarch of the United Kingdom") == "GB"
    assert gfb.realm_of("Crown Prince of Denmark") == "DK"
    assert gfb.realm_of("Crown Princess of Sweden") == "SE"
    assert gfb.realm_of("Duke of Edinburgh") is None


# --- selection ----------------------------------------------------------------------


def test_a_monarch_of_england_is_tagged_gb(monkeypatch):
    """The realm in the title fixes the country tag, not the bearer's citizenship."""
    monkeypatch.setattr(gfb, "COUNTRIES_BY_QID", {"Q145": "GB"})
    seen = {}
    rows = [row(evidence="office", personLabel="Henry VIII of England",
                givenNames="Henry", realm="http://www.wikidata.org/entity/Q21",
                title="King of England|King of France")]
    assert gfb.collect_royal(rows, UNIVERSE, seen) == 1
    bearer = next(iter(seen.values()))
    assert bearer["country"] == "GB"
    assert bearer["realm"] == "GB"


def test_a_prince_with_no_occupation_is_included(monkeypatch):
    """William, Prince of Wales: a noble title and a royal house, no royal occupation."""
    monkeypatch.setattr(gfb, "COUNTRIES_BY_QID", {"Q145": "GB"})
    seen = {}
    rows = [row(person="http://www.wikidata.org/entity/Q2", personLabel="William, Prince of Wales",
                givenNames="William", title="Prince of Wales",
                realm="http://www.wikidata.org/entity/Q145", sitelinks="400")]
    assert gfb.collect_royal(rows, UNIVERSE, seen) == 1
    assert next(iter(seen.values()))["country"] == "GB"


def test_a_bearer_below_the_bar_is_excluded(monkeypatch):
    """A distant member of a royal house has to be notable on their own."""
    monkeypatch.setattr(gfb, "COUNTRIES_BY_QID", {"Q34": "SE"})
    seen = {}
    below = row(person="http://www.wikidata.org/entity/Q3", personLabel="A Remote Cousin",
                givenNames="Anne", sitelinks=str(gfb.ROYAL_BAR["house"] - 1),
                realm="http://www.wikidata.org/entity/Q34")
    at_the_bar = row(person="http://www.wikidata.org/entity/Q4", personLabel="Princess Anne",
                     givenNames="Anne", sitelinks=str(gfb.ROYAL_BAR["house"]),
                     realm="http://www.wikidata.org/entity/Q34")
    assert gfb.collect_royal([below, at_the_bar], UNIVERSE, seen) == 1
    assert [b["public_name"] for b in seen.values()] == ["Princess Anne"]


def test_a_prince_title_with_no_realm_needs_world_wide_notability(monkeypatch):
    """Curated list: a title alone, with no house and no realm, must clear a high bar."""
    monkeypatch.setattr(gfb, "COUNTRIES_BY_QID", {})
    seen = {}
    obscure = row(person="http://www.wikidata.org/entity/Q5", personLabel="A Minor Prince",
                  givenNames="William", evidence="title", title="Prince of Wales",
                  sitelinks=str(gfb.ROYAL_BAR["global"] - 1))
    assert gfb.collect_royal([obscure], UNIVERSE, seen) == 0


def test_a_bearer_with_no_name_in_the_universe_is_dropped():
    """Given-name links stay restricted to the Name Universe, as they always were."""
    seen = {}
    rows = [row(givenNames="Xylophonium", aliases="")]
    assert gfb.collect_royal(rows, UNIVERSE, seen) == 0
    assert seen == {}


def test_the_wrong_links_are_never_reproduced(monkeypatch):
    """A title naming another realm wins over the citizenship the query was run for:
    Michael I of Romania was tagged GB, Christian I of Denmark SE, Magnus I of Sweden DK."""
    monkeypatch.setattr(gfb, "COUNTRIES_BY_QID", {"Q145": "GB", "Q34": "SE", "Q20": "NO"})
    seen = {}
    rows = [
        row(person="http://www.wikidata.org/entity/Q6", personLabel="Michael I of Romania",
            givenNames="Michael", evidence="office", matched="monarch",
            title="King of Romania", realm="http://www.wikidata.org/entity/Q145"),
        row(person="http://www.wikidata.org/entity/Q7", personLabel="Christian I of Denmark",
            givenNames="Christian", evidence="house",
            title="King of Denmark", realm="http://www.wikidata.org/entity/Q34"),
        row(person="http://www.wikidata.org/entity/Q8", personLabel="Magnus I of Sweden",
            givenNames="Magnus", evidence="house",
            title="King of Sweden", realm="http://www.wikidata.org/entity/Q20"),
    ]
    gfb.collect_royal(rows, {"Michael", "Christian", "Magnus"}, seen)
    countries = {b["public_name"]: b["country"] for b in seen.values()}
    assert countries == {"Michael I of Romania": "WW",
                         "Christian I of Denmark": "DK",
                         "Magnus I of Sweden": "SE"}


# --- the regression check -----------------------------------------------------------


def test_a_country_tag_that_contradicts_the_title_stops_the_run():
    with pytest.raises(SystemExit) as excinfo:
        gfb.check_realm_tags([{"public_name": "Someone", "country": "SE", "realm": "DK"}])
    assert "realm tag mismatch" in str(excinfo.value)


def test_consistent_tags_pass_the_check():
    gfb.check_realm_tags([{"public_name": "Henry VIII", "country": "GB", "realm": "GB"},
                          {"public_name": "Cleopatra", "country": "WW", "realm": None}])


def test_the_known_wrongly_tagged_bearers_are_called_out():
    with pytest.raises(SystemExit):
        gfb.check_realm_tags([{"public_name": "Michael I of Romania", "country": "GB",
                               "realm": None}])


# --- the committed CSV --------------------------------------------------------------

@pytest.mark.parametrize("name,country", [
    ("William", "GB"), ("Henry", "GB"), ("Harry", "GB"),
    ("Anne", "GB"), ("Charlotte", "GB"), ("Catherine", "GB"),
    ("Estelle", "SE"), ("Oscar", "SE"),
    ("Haakon", "NO"), ("Ingrid", "NO"),
    ("Mary", "DK"), ("Christian", "DK"),
])
def test_the_generated_csv_links_the_names_the_issue_asks_for(name, country):
    """The acceptance criterion, read off the committed CSV: after the change the list
    links these given names to a royal bearer of this country."""
    with open(COMMITTED_CSV, encoding="utf-8") as fh:
        rows = [r for r in csv.DictReader(fh) if r["subcategory"] == "ROYALTY"]
    linked = {n for r in rows if r["country"] == country
              for n in r["given_names"].split(";")}
    assert name in linked, f"{name} ({country}) has no royal bearer in {COMMITTED_CSV.name}"