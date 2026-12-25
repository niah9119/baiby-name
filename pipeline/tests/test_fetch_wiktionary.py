"""Wiktionary extraction, run against recorded replies (see fixtures/wiktionary/README.md)."""

import json
from pathlib import Path
from unittest import mock

import pytest
import requests

from pipeline.fetch_wiktionary import WiktionaryClient, extract_facts, extract_source_facts, gather_facts

FIXTURES = Path(__file__).parent / "fixtures" / "wiktionary"


@pytest.fixture
def recorded():
    """A client that can only read the recordings."""
    session = mock.Mock()
    session.get.side_effect = AssertionError("test tried to use the network")
    return WiktionaryClient(cache_dir=FIXTURES, session=session)


def page(extract, title="Testa"):
    return {"title": title, "revid": 1, "extract": extract}


def reply(body):
    response = mock.Mock()
    response.json.return_value = body
    return response


def found(title, extract="text"):
    return {
        "query": {"pages": [{"title": title, "revisions": [{"revid": 7}], "extract": extract}]}
    }


def test_reads_origin_meaning_and_a_permanent_link(recorded):
    facts = extract_facts(recorded.page("Björn"))

    assert any("Old Norse" in f and "“bear”" in f for f in facts.facts)
    assert facts.url.startswith("https://en.wiktionary.org/w/index.php?title=Bj%C3%B6rn&oldid=")
    assert all(not f.startswith(("[German]", "[Icelandic]")) for f in facts.facts)


def test_a_variant_is_followed_to_the_name_it_comes_from(recorded):
    assert [p.title for p in gather_facts("Niclas", recorded)] == ["Niclas", "Niklas", "Nicholas"]


@pytest.mark.parametrize(
    "name, titles, meanings",
    [
        # "a latinized form of Louise"
        ("Louisa", ["Louisa", "Louise", "Louis"], ["loud; famous", "battle"]),
        # "one of the modern spelling variants of Caitlin"
        ("Kaitlyn", ["Kaitlyn", "Caitlin", "Catherine"], ["pure"]),
        # "A diminutive of the male given names Zachariah, Zacharias, and Zachary."
        ("Zach", ["Zach", "Zachariah", "Zacharias", "Zachary"], ["Yahweh has remembered"]),
        # Sigrid only says "From Old Norse Sigríðr."; the Old Norse entry has the meaning.
        ("Siri", ["Siri", "Sigrid", "Sigríðr"], ["victory", "beautiful"]),
        # The Greek name in Simon's etymology means "snub-nosed", the Hebrew one does not.
        ("Simone", ["Simone", "Simon", "שמעון"], ["snub-nosed", "to hear, listen"]),
    ],
)
def test_a_name_is_followed_until_its_meaning_is_found(recorded, name, titles, meanings):
    pages = gather_facts(name, recorded)

    assert [p.title for p in pages][: len(titles)] == titles
    assert set(meanings) <= {m for p in pages for m in p.meanings}


@pytest.mark.parametrize(
    "etymology, meanings",
    [
        ("From Latin gloria (“glory”).", ["glory"]),
        ('A Frankish prototheme Ermin- "entire".', ["entire"]),
        ("From Slavic mil 'grace, beloved'.", ["grace, beloved"]),
        ("An early saints' name, one of the Normans' favourites.", []),
        ("From English Jane (“female given name”).", []),
        ("From Hebrew (yiská, “Iscah in Genesis 11:29”).", []),
    ],
)
def test_meanings_are_recognised_in_any_quotes(etymology, meanings):
    extract = f"== English ==\n=== Etymology ===\n{etymology}\n=== Proper noun ===\nTesta\nA given name."

    assert extract_facts(page(extract)).meanings == meanings


def test_a_name_without_a_known_meaning_has_none(recorded):
    pages = gather_facts("Daria", recorded)

    assert [p.title for p in pages] == ["Daria", "Darius"]
    assert [m for p in pages for m in p.meanings] == []


def test_a_surname_sense_does_not_describe_the_given_name(recorded):
    facts = " ".join(extract_facts(recorded.page("Zach")).facts)

    assert "diminutive of the male given names" in facts and "surname" not in facts


def test_only_the_original_languages_entry_for_a_name_is_read():
    extract = """== Latin ==
=== Etymology ===
From a verb (“to run”).
=== Noun ===
testa
a shell
== Old Norse ==
=== Etymology ===
From testr (“brave”).
Alternatively from another word (“hyena”).
=== Proper noun ===
Testa
a female given name
"""
    assert extract_source_facts(page(extract), "Old Norse").meanings == ["brave"]
    assert extract_source_facts(page(extract), "Latin").facts == []


@pytest.mark.parametrize(
    "etymology, source",
    [
        ("From Latin Dārīus.", ("Latin", "Darius")),
        ("From Old Norse Sigríðr.", ("Old Norse", "Sigríðr")),
        ("Ultimately from Biblical Hebrew לֵוִי (lēwî).", ("Hebrew", "לוי")),
        ("From Arabic أَحْمَد (ʔaḥmad).", ("Arabic", "أحمد")),
        ("From Russian Никола́й.", ("Russian", "Николай")),
        ("From Latin olīva.", None),
        ("From Middle High German Testa.", None),
    ],
)
def test_the_original_name_is_looked_up_under_its_page_title(etymology, source):
    extract = f"== English ==\n=== Etymology ===\n{etymology}\n=== Proper noun ===\nTesta\nA given name."

    facts = extract_facts(page(extract))

    assert facts.sources == ([source] if source else [])
    assert facts.references == []


def test_a_page_that_only_describes_a_surname_is_not_used(recorded):
    assert recorded.page("Andersson") is not None
    assert gather_facts("Andersson", recorded) == []


def test_a_given_name_entry_without_an_origin_is_not_used():
    extract = "== Swedish ==\n=== Proper noun ===\nTesta\n\na female given name of modern usage"

    facts = extract_facts(page(extract))

    assert facts.facts and not facts.has_origin


def test_places_with_the_same_spelling_are_left_out(recorded):
    facts = " ".join(extract_facts(recorded.page("Mason")).facts)

    assert "transferred from the surname" in facts and "stonemason" in facts
    assert "Illinois" not in facts


def test_a_language_is_not_followed_as_if_it_were_a_name(recorded):
    # "A male given name from Irish, ..." and Wiktionary has a page for the name Irish.
    assert "Irish" not in extract_facts(recorded.page("Liam")).references


def test_a_sentence_wiktionary_itself_doubts_is_left_out():
    extract = """== English ==
=== Etymology ===
From the plant. Once the sign of an alehouse. (Can this(+) etymology be sourced?)
=== Proper noun ===
Testa
A female given name.
"""
    facts = " ".join(extract_facts(page(extract)).facts)

    assert "plant" in facts and "alehouse" not in facts


def test_numbered_etymologies_are_not_mixed():
    extract = """== English ==
=== Etymology 1 ===
From a river.
==== Proper noun ====
Testa
A surname.
=== Etymology 2 ===
From Latin testa (“shell”).
==== Proper noun ====
Testa
A female given name.
"""
    facts = " ".join(extract_facts(page(extract)).facts)

    assert "shell" in facts and "river" not in facts


@pytest.mark.parametrize("name", ["D'Angelo", "Björn"])
def test_special_characters_reach_wiktionary_intact_and_are_cached(tmp_path, name):
    session = mock.Mock()
    session.get.return_value = reply(found(name))
    sleep = mock.Mock()

    for _ in range(2):
        result = WiktionaryClient(tmp_path, session, sleep).page(name)
        assert result == {"title": name, "revid": 7, "extract": "text"}

    session.get.assert_called_once()
    sleep.assert_called_once()
    assert session.get.call_args.kwargs["params"]["titles"] == name


def test_a_missing_page_is_remembered(tmp_path):
    session = mock.Mock()
    session.get.return_value = reply({"query": {"pages": [{"title": "Xyzzy", "missing": True}]}})
    client = WiktionaryClient(tmp_path, session, mock.Mock())

    assert client.page("Xyzzy") is None and client.page("Xyzzy") is None
    session.get.assert_called_once()


def test_an_api_error_sent_with_status_200_is_not_cached(tmp_path):
    session = mock.Mock()
    session.get.return_value = reply({"error": {"code": "maxlag"}})

    with pytest.raises(requests.RequestException):
        WiktionaryClient(tmp_path, session, mock.Mock()).page("Anna")
    assert list(tmp_path.iterdir()) == []


def test_recordings_are_whole_api_replies():
    for path in FIXTURES.glob("*.json"):
        assert json.loads(path.read_text(encoding="utf-8"))["query"]["pages"]
