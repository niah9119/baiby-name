"""Drafting, with recorded sources and a stubbed model."""

import json
from pathlib import Path
from unittest import mock

import pytest

from pipeline.draft_descriptions import DraftFile, LlmError, ask_llm, draft_all, unsupported
from pipeline.fetch_wiktionary import WiktionaryClient

FIXTURES = Path(__file__).parent / "fixtures" / "wiktionary"
GOOD = 'Björn is a Swedish name from Old Norse, meaning "bear".'
NICLAS = 'Niclas is a variant of Niklas, from Greek words meaning "victory" and "people".'


@pytest.fixture
def client():
    session = mock.Mock()
    session.get.side_effect = AssertionError("test tried to use the network")
    return WiktionaryClient(cache_dir=FIXTURES, session=session)


def run(tmp_path, client, names, llm, **kwargs):
    path = tmp_path / "drafts.jsonl"
    draft_all(names, DraftFile(path), client, llm, model="stub", **kwargs)
    return {r["name"]: r for r in map(json.loads, path.read_text("utf-8").splitlines())}


def test_a_draft_records_its_text_facts_source_licence_and_model(tmp_path, client):
    record = run(tmp_path, client, ["Björn"], lambda _: GOOD)["Björn"]

    assert (record["status"], record["text"], record["language"]) == ("draft", GOOD, "en")
    assert record["model"] == "stub"
    assert "oldid=" in record["source_url"] and record["source_licence"] == "CC BY-SA 4.0"
    assert any("bear" in fact for fact in record["sources"][0]["facts"])


def test_the_model_is_given_the_facts(tmp_path, client):
    llm = mock.Mock(return_value=GOOD)

    run(tmp_path, client, ["Björn"], llm)

    assert "From Old Norse Bjǫrn" in llm.call_args.args[0][1]["content"]


@pytest.mark.parametrize("name", ["Andersson", "Kaia"])
def test_without_usable_facts_the_name_is_skipped_and_the_model_not_called(tmp_path, client, name):
    llm = mock.Mock()

    record = run(tmp_path, client, [name], llm)[name]

    assert record["status"] == "skipped" and record["text"] is None and record["reason"]
    llm.assert_not_called()


def test_an_invented_fact_is_sent_back_once_and_the_correction_kept(tmp_path, client):
    llm = mock.Mock(side_effect=["Björn was the name of a king of Finland in 1250.", GOOD])

    record = run(tmp_path, client, ["Björn"], llm)["Björn"]

    assert record["text"] == GOOD
    assert "Finland, 1250" in llm.call_args.args[0][-1]["content"]


def test_a_draft_that_keeps_inventing_is_skipped(tmp_path, client):
    llm = mock.Mock(return_value='Björn means "brave wolf".')

    record = run(tmp_path, client, ["Björn"], llm)["Björn"]

    assert record["status"] == "skipped" and "brave wolf" in record["reason"]
    assert llm.call_count == 3


def test_a_draft_without_the_known_meaning_is_sent_back(tmp_path, client):
    without = "Louisa is a latinized form of Louise."
    corrected = 'Louisa is a latinized form of Louise, from words meaning "loud; famous" and "battle".'
    llm = mock.Mock(side_effect=[without, corrected])

    record = run(tmp_path, client, ["Louisa"], llm)["Louisa"]

    assert (record["text"], record["has_meaning"]) == (corrected, True)
    assert '"loud; famous", "battle"' in llm.call_args.args[0][-1]["content"]


def test_a_draft_that_keeps_leaving_out_the_meaning_is_skipped(tmp_path, client):
    record = run(tmp_path, client, ["Louisa"], lambda _: "Louisa is a form of Louise.")["Louisa"]

    assert record["status"] == "skipped" and record["reason"] == "draft leaves out the meaning"


@pytest.mark.parametrize(
    "comment",
    [
        "The facts do say so, but here it is without:\n\nDaria is the feminine form of Darius.",
        "I can't add that. Daria is the feminine form of Darius.",
        "Daria is the feminine form of Darius. The facts give no meaning for the name.",
        "Daria is the feminine form of Darius. No meaning is given for the name.",
    ],
)
def test_a_reply_with_a_comment_by_the_model_is_sent_back(tmp_path, client, comment):
    text = "Daria is the feminine form of Darius, from Old Persian."
    llm = mock.Mock(side_effect=[comment, text])

    record = run(tmp_path, client, ["Daria"], llm)["Daria"]
    kept = run(tmp_path / "b", client, ["Daria"], lambda _: comment)["Daria"]

    assert (record["status"], record["text"]) == ("draft", text)
    assert (kept["status"], kept["text"]) == ("skipped", None)
    assert kept["reason"] == "draft contains a comment by the model"


def test_a_name_without_a_known_meaning_is_drafted_and_marked(tmp_path, client):
    text = "Daria is the feminine form of Darius, from Old Persian."

    record = run(tmp_path, client, ["Daria"], lambda _: text)["Daria"]
    invented = run(tmp_path / "b", client, ["Daria"], lambda _: 'Daria means "rich".')["Daria"]

    assert (record["status"], record["text"], record["has_meaning"]) == ("draft", text, False)
    assert invented["status"] == "skipped" and "rich" in invented["reason"]


def test_the_model_may_decline(tmp_path, client):
    record = run(tmp_path, client, ["Björn"], lambda _: "SKIP")["Björn"]

    assert record["status"] == "skipped" and record["text"] is None


def test_a_rerun_after_an_interruption_keeps_finished_drafts(tmp_path, client):
    with pytest.raises(LlmError):
        run(tmp_path, client, ["Björn", "Niclas"], mock.Mock(side_effect=[GOOD, LlmError("down")]))
    with open(tmp_path / "drafts.jsonl", "a", encoding="utf-8") as f:
        f.write('{"name": "Nicl')  # killed mid-write

    llm = mock.Mock(return_value=NICLAS)
    records = run(tmp_path, client, ["Björn", "Niclas"], llm)

    llm.assert_called_once()
    assert records["Björn"]["text"] == GOOD
    assert records["Niclas"]["text"] == NICLAS


def test_existing_records_are_replaced_only_on_request(tmp_path, client):
    run(tmp_path, client, ["Björn"], lambda _: GOOD)
    newer = 'Björn means "bear".'

    assert run(tmp_path, client, ["Björn"], lambda _: newer)["Björn"]["text"] == GOOD
    assert run(tmp_path, client, ["Björn"], lambda _: newer, redo=True)["Björn"]["text"] == newer


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_a_reviewed_record_is_never_drafted_again(tmp_path, client, decision):
    reviewed = {**run(tmp_path, client, ["Björn"], lambda _: GOOD)["Björn"], "status": decision, "review_note": "why"}
    DraftFile(tmp_path / "drafts.jsonl").save(reviewed)

    assert run(tmp_path, client, ["Björn"], lambda _: 'Björn means "bear".', redo=True)["Björn"] == reviewed


def test_supported_text_passes_the_check():
    facts = ["[Swedish] Etymology: From Old Norse Bjǫrn (“bear”). Revived since 1816."]

    assert unsupported('Björn comes from Old Norse "bear". In Sweden since 1816.', "Björn", facts) == []
    assert unsupported("Revived in Iceland since 1916.", "Björn", facts) == ["Iceland", "1916"]


def test_a_reply_cut_off_by_the_token_limit_is_an_error_not_a_draft():
    response = mock.Mock()
    response.json.return_value = {
        "choices": [{"finish_reason": "length", "message": {"content": "Björn is"}}]
    }
    with mock.patch("pipeline.draft_descriptions.requests.post", return_value=response):
        with pytest.raises(LlmError):
            ask_llm([])
