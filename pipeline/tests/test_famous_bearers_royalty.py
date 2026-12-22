"""Royalty is selected by what makes a person royal, not by their occupation (#180).

Every test here runs on recorded SPARQL responses: no network, no Wikidata. The row shape
is the one `royal_query` asks for and the endpoint answers -- person, label, sitelinks,
given names, aliases, and the labels of the royal titles the bearer holds.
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
        "personLabel": "Someone",
        "sitelinks": "200",
        "givenNames": "Someone",
        "aliases": "",
        "titles": "",
    }
    base.update(overrides)
    return base


UNIVERSE = {"Someone", "William", "Henry", "Victoria", "Anne", "Charlotte", "Mary",
            "Christian", "Haakon", "Ingrid", "Estelle", "Oscar"}


# --- the query itself ---------------------------------------------------------------


def test_a_query_is_built_for_every_kind_of_royal_evidence():
    """The old selection asked for an occupation only; that is what left out every prince,
    princess and consort."""
    kinds = {kind for kind, _qid, _label, _cc, _thr in gfb.royal_queries()}
    assert kinds == {"house", "occupation", "position", "title"}
    queries = {(kind, qid): gfb.royal_query(kind, qid, thr)
               for kind, qid, _label, _cc, thr in gfb.royal_queries()}
    # royal house: membership in the house is the evidence (P53)
    assert "wdt:P53 wd:Q201625" in queries[("house", "Q201625")]
    # royal office: the occupation is the evidence (P106)
    assert "wdt:P106 wd:Q116" in queries[("occupation", "Q116")]
    # royal position: the office held is the evidence (P39)
    assert "wdt:P39 wd:Q113879628" in queries[("position", "Q113879628")]
    # royal title: the title is the evidence (P97), and the bearer's other title labels
    # come back with it, because those labels are what name the realm
    assert "wdt:P97 wd:Q18810062" in queries[("title", "Q18810062")]
    assert "STR(?title)" in queries[("title", "Q18810062")]
    assert "?titles" in queries[("house", "Q201625")]


def test_every_qid_we_query_for_is_one_we_vouched_for():
    """A QID that is not what its comment says is how Michael I of Romania ended up under
    Great Britain. Every QID the royalty pass queries must be one of the four lists that
    carry a verified English label."""
    known = ({qid for qid, _label, _realms in gfb.ROYAL_HOUSES}
             | {qid for qid, _label in gfb.ROYAL_OCCUPATIONS}
             | {qid for qid, _label in gfb.ROYAL_POSITIONS}
             | {qid for qid, _label in gfb.ROYAL_TITLES})
    for kind, qid, _label, _cc, _thr in gfb.royal_queries():
        assert qid in known, f"{kind} {qid} is queried but is on no verified list"


def test_the_english_kingdoms_are_mapped_to_gb_in_the_realm_words():
    """Henry VIII and William the Conqueror held no UK citizenship: their realm can only
    come from the title they bear."""
    assert gfb.realm_of("Queen of England") == "GB"
    assert gfb.realm_of("King of Scotland") == "GB"
    assert gfb.realm_of("Monarch of the United Kingdom") == "GB"
    assert gfb.realm_of("King of Denmark") == "DK"
    assert gfb.realm_of("Crown Princess of Sweden") == "SE"
    assert gfb.realm_of("Duke of Edinburgh") is None
    assert gfb.realm_of("") is None


# --- selection ----------------------------------------------------------------------


def test_a_monarch_of_england_is_tagged_gb():
    """The realm in the bearer's own titles fixes the country tag, not the citizenship the
    query happened to be run for."""
    seen = {}
    rows = [row(personLabel="Henry VIII of England", givenNames="Henry",
                titles="King of England|King of France|Duke of Lancaster",
                sitelinks="120")]
    assert gfb.collect_royal(rows, UNIVERSE, seen) == 1
    bearer = next(iter(seen.values()))
    assert bearer["country"] == "GB"
    assert bearer["realm"] == "GB"


def test_a_monarch_of_england_with_no_uk_citizenship_is_still_gb():
    """William the Conqueror: a king of England, on no modern country's citizen list."""
    seen = {}
    rows = [row(person="http://www.wikidata.org/entity/Q9",
                personLabel="William the Conqueror",
                givenNames="William", titles="King of England", sitelinks="100")]
    assert gfb.collect_royal(rows, UNIVERSE, seen, cc=None) == 1
    assert next(iter(seen.values()))["country"] == "GB"


def test_a_prince_with_no_occupation_is_included():
    """William, Prince of Wales: a royal house and a title, no royal occupation at all."""
    seen = {}
    rows = [row(person="http://www.wikidata.org/entity/Q2", personLabel="William, Prince of Wales",
                givenNames="William", titles="Prince of Wales|Duke of Cambridge",
                sitelinks="112")]
    assert gfb.collect_royal(rows, UNIVERSE, seen, cc="GB") == 1
    bearer = next(iter(seen.values()))
    assert bearer["country"] == "GB"
    # The realm is read from the title, so a title that names a realm the list covers
    # ("Prince of Wales" -> Wales -> GB) fixes the tag; a house alone would not.
    assert bearer["sitelinks"] == "112"


def test_a_bearer_below_the_bar_is_excluded():
    """A distant member of a royal house has to be notable on their own."""
    seen = {}
    below = row(person="http://www.wikidata.org/entity/Q3", personLabel="A Remote Cousin",
                givenNames="Anne",
                sitelinks=str(gfb.ROYAL_BAR["global"] + gfb.ROYAL_BAR["house"] - 1))
    at_the_bar = row(person="http://www.wikidata.org/entity/Q4", personLabel="Princess Anne",
                     givenNames="Anne",
                     sitelinks=str(gfb.ROYAL_BAR["global"] + gfb.ROYAL_BAR["house"]))
    assert gfb.collect_royal([below, at_the_bar], UNIVERSE, seen) == 1
    assert [b["public_name"] for b in seen.values()] == ["Princess Anne"]


def test_a_title_alone_is_curated_as_tightly_as_a_house():
    """The title lists are named one by one, so a bearer of one of them is as curated as a
    member of a royal house -- while anyone reached by no list at all needs more."""
    assert gfb.ROYAL_BAR["title"] <= gfb.ROYAL_BAR["global"]
    assert gfb.ROYAL_BAR["house"] <= gfb.ROYAL_BAR["global"]
    assert gfb.ROYAL_BAR["office"] <= gfb.ROYAL_BAR["global"]


def test_a_bearer_with_no_name_in_the_universe_is_dropped():
    """Given-name links stay restricted to the Name Universe, as they always were."""
    seen = {}
    rows = [row(givenNames="Xylophonium", aliases="")]
    assert gfb.collect_royal(rows, UNIVERSE, seen) == 0
    assert seen == {}


def test_a_bearer_whose_names_are_all_outside_the_universe_is_dropped():
    """Princess Märtha of Sweden is spelled Märtha here and Martha in the name
    statistics; a bearer with nothing to link to is not a bearer."""
    seen = {}
    rows = [row(personLabel="Princess Märtha of Sweden", givenNames="Märtha",
                aliases="Martha", titles="Princess of Norway", sitelinks="49")]
    assert gfb.collect_royal(rows, UNIVERSE, seen, cc="NO") == 0
    assert seen == {}


def test_a_bearer_of_a_realm_we_do_not_tag_is_worldwide_not_gb():
    """The regression this issue was filed for, in one bearer: Michael I of Romania was
    tagged GB because the old query keyed on citizenship. His own title says Romania,
    which is no launch country, so he is worldwide -- and never GB."""
    seen = {}
    rows = [row(person="http://www.wikidata.org/entity/Q6", personLabel="Michael I of Romania",
                givenNames="Michael", titles="King of Romania", sitelinks="800")]
    gfb.collect_royal(rows, {"Michael"}, seen, cc="GB")
    assert [b["country"] for b in seen.values()] == ["WW"]


def test_the_wrong_links_are_never_reproduced():
    """A title naming another realm wins over the country the query was run for: Michael I
    of Romania was tagged GB, Christian I of Denmark SE and Magnus I of Sweden DK, all
    three because the old query keyed on citizenship instead of on the royal office."""
    seen = {}
    rows = [   # noqa: the realm of each title is read back by `collect_royal`
        row(person="http://www.wikidata.org/entity/Q6", personLabel="Michael I of Romania",
            givenNames="Michael", titles="King of Romania", sitelinks="800"),
        row(person="http://www.wikidata.org/entity/Q7", personLabel="Christian I of Denmark",
            givenNames="Christian", titles="King of Denmark", sitelinks="700"),
        row(person="http://www.wikidata.org/entity/Q8", personLabel="Magnus I of Sweden",
            givenNames="Magnus", titles="King of Sweden", sitelinks="600"),
    ]
    # The query was run for GB, exactly as the old citizenship-keyed query was.
    gfb.collect_royal(rows, {"Michael", "Christian", "Magnus"}, seen, cc="GB")
    countries = {b["public_name"]: b["country"] for b in seen.values()}
    assert countries == {"Michael I of Romania": "WW",
                         "Christian I of Denmark": "DK",
                         "Magnus I of Sweden": "SE"}


def test_a_bearer_with_no_title_naming_a_realm_takes_the_country_of_the_evidence():
    """Catherine, Princess of Wales: House of Windsor, and no title we can read a realm
    out of. The house is the reason she is on the list; GB is her country."""
    seen = {}
    rows = [row(personLabel="Catherine, Princess of Wales", givenNames="Catherine",
                titles="Duchess of Cambridge|Princess of the United Kingdom", sitelinks="109")]
    assert gfb.collect_royal(rows, UNIVERSE | {"Catherine"}, seen, cc="GB") == 1
    assert next(iter(seen.values()))["country"] == "GB"


def test_a_bearer_reached_without_any_country_is_worldwide():
    seen = {}
    rows = [row(personLabel="Genghis Khan", givenNames="Genghis", sitelinks="300")]
    assert gfb.collect_royal(rows, {"Genghis"}, seen, cc=None) == 1
    assert next(iter(seen.values()))["country"] == "WW"


# --- the regression check -----------------------------------------------------------


def test_a_country_tag_that_contradicts_the_title_stops_the_run():
    with pytest.raises(SystemExit) as excinfo:
        gfb.check_realm_tags([{"public_name": "Someone", "country": "SE", "realm": "DK"}])
    assert "realm tag mismatch" in str(excinfo.value)


def test_consistent_tags_pass_the_check():
    gfb.check_realm_tags([{"public_name": "Henry VIII", "country": "GB", "realm": "GB"},
                          {"public_name": "Cleopatra", "country": "WW", "realm": None}])


def test_the_known_wrongly_tagged_bearers_are_called_out():
    """Michael I of Romania was tagged GB once; a bearer on that list is a regression,
    wherever he is tagged now."""
    with pytest.raises(SystemExit) as excinfo:
        gfb.check_realm_tags([{"public_name": "Michael I of Romania", "country": "WW",
                               "realm": None}])
    assert "Michael I of Romania" in str(excinfo.value)


# --- the hand-over diff -------------------------------------------------------------


def test_the_diff_reports_the_before_and_after_counts(tmp_path):
    """The issue asks for the new ROYALTY count per country, with the before/after diff."""
    old = tmp_path / "old.csv"
    with open(old, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["public_name", "subcategory", "given_names",
                                           "country", "wikidata_id"])
        w.writeheader()
        w.writerow({"public_name": "Edward VIII", "subcategory": "ROYALTY",
                    "given_names": "Edward", "country": "GB", "wikidata_id": "Q1"})
        w.writerow({"public_name": "Michael I of Romania", "subcategory": "ROYALTY",
                    "given_names": "Michael", "country": "GB", "wikidata_id": "Q2"})
        w.writerow({"public_name": "Lionel Messi", "subcategory": "SPORTS_STAR",
                    "given_names": "Lionel", "country": "US", "wikidata_id": "Q3"})
    diff = tmp_path / "diff.txt"
    gfb.write_royalty_diff(
        [{"public_name": "Edward VIII", "subcategory": "ROYALTY", "given_names": "Edward",
          "country": "GB", "wikidata_id": "Q1", "sitelinks": "109", "realm": None,
          "evidence": "house:Q81589:GB"},
         {"public_name": "William, Prince of Wales", "subcategory": "ROYALTY",
          "given_names": "William", "country": "GB", "wikidata_id": "Q4", "sitelinks": "112",
          "realm": None, "evidence": "house:Q81589:GB"}],
        old, out_path=diff, universe={"Edward", "William"})
    text = diff.read_text(encoding="utf-8")
    assert "before: GB=2" in text and "after:  GB=2" in text
    assert "Q4" in text and "William, Prince of Wales" in text      # added
    assert "Michael I of Romania" in text                            # removed
    assert "Messi" not in text                                       # not royalty
    assert (diff.with_suffix(".royalty.csv")).exists()               # the review file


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