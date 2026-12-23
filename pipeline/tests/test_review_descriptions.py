"""Reviewing and loading drafted descriptions, against a real PostgreSQL."""

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
import sqlalchemy
from sqlalchemy import text
from testcontainers.community.postgres import PostgresContainer

from pipeline.draft_descriptions import DraftFile
from pipeline.review_descriptions import load_descriptions, select_sample, wilson_interval

from .test_pipeline import _load_flyway_schema

V10 = Path(__file__).parents[2] / "src/main/resources/db/migration/V10__name_description.sql"
REVIEWED_AT = "2026-01-02T03:04:05+00:00"


def record(name, status="draft", **changes):
    result = {
        "name": name,
        "language": "en",
        "status": status,
        "reason": None,
        "text": f"{name} is an old name.",
        "source_url": f"https://en.wiktionary.org/w/index.php?title={name}&oldid=1",
        "source_licence": "CC BY-SA 4.0",
        "sources": [{"title": name, "url": "https://example.org", "facts": ["An old name"]}],
        "model": "stub",
    }
    if status in ("approve", "reject"):
        result.update(reviewed_at=REVIEWED_AT, review_note=None)
    return {**result, **changes}


@pytest.fixture
def drafts(tmp_path):
    """Write records to a draft file and return its path."""

    def write(*records):
        path = tmp_path / "drafts.jsonl"
        path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")
        return path

    return write


def cli(*args, ok=True):
    run = subprocess.run(
        [sys.executable, "-m", "pipeline.review_descriptions", *map(str, args)], capture_output=True, text=True
    )
    assert (run.returncode == 0) == ok, run.stdout + run.stderr
    return run.stdout if ok else run.stderr


def statuses(path):
    return {name: r["status"] for name, r in DraftFile(path).records.items()}


def write_sample(path, verdicts, **changes):
    """A sample as select-sample writes it, with the reviewer's verdicts filled in."""
    entries = [{**record(n), "verdict": v, "note": f"note on {n}", **changes} for n, v in verdicts.items()]
    path.write_text(json.dumps(entries, ensure_ascii=False), encoding="utf-8")
    return path


# ---------------------------------------------------------------- sample


def names_of(records):
    return [r["name"] for r in records]


def test_the_sample_is_random_and_reproducible():
    records = [record(f"Name{i:03d}") for i in range(250)]

    first = names_of(select_sample(records, 100, seed=42))

    assert len(set(first)) == 100
    assert names_of(select_sample(records[::-1], 100, seed=42)) == first
    assert names_of(select_sample(records, 100, seed=43)) != first


def test_removing_one_draft_changes_at_most_one_name_in_the_sample():
    records = [record(f"Name{i:03d}") for i in range(250)]

    before = set(names_of(select_sample(records, 100, seed=42)))
    after = set(names_of(select_sample(records[1:], 100, seed=42)))

    assert len(before - after) <= 1


def test_only_undecided_english_drafts_are_sampled():
    records = [
        record("Elsa"),
        record("Swedish", language="sv"),
        *(record(s, status=s) for s in ("skipped", "approve", "reject")),
    ]

    assert names_of(select_sample(records, 10, seed=1)) == ["Elsa"]


def test_the_sample_file_shows_text_facts_and_link_and_is_never_overwritten(drafts, tmp_path):
    path, sample = drafts(record("Elsa"), record("Björn")), tmp_path / "sample.json"
    command = ("select-sample", "--drafts", path, "--seed", 1, "--output", sample)

    cli(*command)
    written = sample.read_text("utf-8")

    entry = json.loads(written)[0]
    assert entry["name"] == "Björn" and entry["text"] == "Björn is an old name."
    assert entry["sources"][0]["facts"] == ["An old name"] and "oldid=1" in entry["source_url"]
    assert entry["verdict"] is None and entry["note"] is None

    assert "already exists" in cli(*command, ok=False)
    assert sample.read_text("utf-8") == written


# ---------------------------------------------------------------- error rate


def test_the_error_rate_of_a_known_sample_is_correct(tmp_path):
    verdicts = {f"N{i}": "wrong" if i < 3 else "correct" for i in range(100)} | {"Unchecked": None}

    out = cli("error-rate", "--sample", write_sample(tmp_path / "s.json", verdicts))

    assert "Checked 100 of 101: 97 correct, 3 wrong." in out
    assert "Error rate: 3.0% (95% confidence interval 1.0% - 8.5%)." in out


def test_an_unchecked_sample_has_no_rate(tmp_path):
    assert "none yet" in cli("error-rate", "--sample", write_sample(tmp_path / "s.json", {"Elsa": None}))


@pytest.mark.parametrize("verdict", ["Wrong", "reject", "dubious", ""])
def test_an_unknown_verdict_is_an_error_naming_the_record(tmp_path, verdict):
    sample = write_sample(tmp_path / "s.json", {"Elsa": verdict, "Marie": "correct"})

    error = cli("error-rate", "--sample", sample, ok=False)

    assert f"Elsa: {verdict!r}" in error and "Marie" not in error


@pytest.mark.parametrize("wrong, checked, low, high", [(0, 100, 0.0, 0.037), (5, 10, 0.237, 0.763), (10, 10, 0.722, 1.0)])
def test_the_interval_matches_published_wilson_values(wrong, checked, low, high):
    assert wilson_interval(wrong, checked) == pytest.approx((low, high), abs=0.001)


# ---------------------------------------------------------------- decisions


def test_decide_takes_several_names_and_records_time_and_note(drafts):
    path = drafts(record("Elsa"), record("Marie"), record("Björn"))

    cli("decide", "--drafts", path, "approve", "Elsa", "Marie", "--note", "checked")

    assert statuses(path) == {"Elsa": "approve", "Marie": "approve", "Björn": "draft"}
    elsa = DraftFile(path).records["Elsa"]
    assert elsa["review_note"] == "checked"
    age = datetime.now(timezone.utc) - datetime.fromisoformat(elsa["reviewed_at"])
    assert abs(age.total_seconds()) < 60


def test_a_decision_can_be_changed_and_taken_back(drafts):
    path = drafts(record("Elsa", "approve"))

    cli("decide", "--drafts", path, "reject", "Elsa")
    assert statuses(path) == {"Elsa": "reject"}

    cli("decide", "--drafts", path, "draft", "Elsa")
    assert DraftFile(path).records["Elsa"] == record("Elsa")


def test_decide_changes_nothing_if_one_name_cannot_be_decided(drafts):
    path = drafts(record("Elsa"), record("Kaia", "skipped", text=None))

    error = cli("decide", "--drafts", path, "approve", "Elsa", "Kaia", "Nobody", ok=False)

    assert "Kaia was skipped" in error and "Nobody has no record" in error
    assert statuses(path) == {"Elsa": "draft", "Kaia": "skipped"}


def test_apply_sample_approves_correct_and_rejects_wrong(drafts, tmp_path):
    path = drafts(record("Elsa"), record("Marie"), record("Björn"), record("Outside"))
    sample = write_sample(tmp_path / "s.json", {"Elsa": "correct", "Marie": "wrong", "Björn": None})

    out = cli("apply-sample", "--drafts", path, "--sample", sample)

    assert "1 approved, 1 rejected, 1 not checked" in out
    assert statuses(path) == {"Elsa": "approve", "Marie": "reject", "Björn": "draft", "Outside": "draft"}
    assert DraftFile(path).records["Marie"]["review_note"] == "note on Marie"


def test_apply_sample_leaves_changed_texts_and_earlier_decisions_alone(drafts, tmp_path):
    path = drafts(record("Elsa", text="Drafted again since."), record("Marie", "reject"))
    sample = write_sample(tmp_path / "s.json", {"Elsa": "correct", "Marie": "correct"})

    out = cli("apply-sample", "--drafts", path, "--sample", sample)

    assert "text changed: 1 - Elsa" in out and "already decided: 1 - Marie" in out
    assert statuses(path) == {"Elsa": "draft", "Marie": "reject"}


def test_approve_rest_approves_only_remaining_drafts_and_says_why(drafts, tmp_path):
    path = drafts(record("Elsa", "approve"), record("Marie", "reject"), record("Björn"), record("Kaia", "skipped"))
    sample = write_sample(tmp_path / "s.json", {"Elsa": "correct", "Marie": "wrong"})

    assert "Approved 1 remaining" in cli("approve-rest", "--drafts", path, "--sample", sample)

    assert statuses(path) == {"Elsa": "approve", "Marie": "reject", "Björn": "approve", "Kaia": "skipped"}
    assert "not read; approved on a sample with 1 wrong of 2" == DraftFile(path).records["Björn"]["review_note"]


@pytest.mark.parametrize("verdict, reason", [(None, "no verdict"), ("wrong", "still drafts")])
def test_approve_rest_refuses_an_unfinished_sample(drafts, tmp_path, verdict, reason):
    path = drafts(record("Elsa"), record("Björn"))
    sample = write_sample(tmp_path / "s.json", {"Elsa": verdict})

    assert reason in cli("approve-rest", "--drafts", path, "--sample", sample, ok=False)

    assert statuses(path) == {"Elsa": "draft", "Björn": "draft"}


def test_a_missing_draft_file_is_an_error(tmp_path):
    assert "No draft file" in cli("load", "--drafts", tmp_path / "typo.jsonl", ok=False)


# ---------------------------------------------------------------- load


@pytest.fixture(scope="module")
def db_url():
    with PostgresContainer("postgres:15-alpine") as postgres:
        url = postgres.get_connection_url()
        engine = sqlalchemy.create_engine(url)
        _load_flyway_schema(engine)
        with engine.begin() as conn:
            conn.execute(text(V10.read_text()))
        yield url


@pytest.fixture
def database(db_url):
    with sqlalchemy.create_engine(db_url).begin() as conn:
        conn.execute(text("TRUNCATE name_description, given_name RESTART IDENTITY CASCADE"))
        conn.execute(text("INSERT INTO given_name (name) VALUES ('Elsa'), ('Marie'), ('Björn')"))
    return db_url


def rows(db_url):
    with sqlalchemy.create_engine(db_url).connect() as conn:
        return {
            r.name: r
            for r in conn.execute(
                text("SELECT g.name, d.* FROM name_description d JOIN given_name g ON g.id = d.given_name_id")
            )
        }


def test_only_approved_records_reach_the_database(drafts, database):
    path = drafts(record("Elsa", "approve"), record("Marie", "reject"), record("Björn"))

    out = cli("load", "--drafts", path, "--db-url", database)

    assert "Loaded 1 new" in out and "Skipped 2 not approved" in out
    stored = rows(database)
    assert list(stored) == ["Elsa"]
    assert (stored["Elsa"].language, stored["Elsa"].text) == ("en", "Elsa is an old name.")
    assert stored["Elsa"].source_licence == "CC BY-SA 4.0" and "title=Elsa" in stored["Elsa"].source_url


def test_the_stored_review_time_is_that_of_the_decision(database):
    load_descriptions([record("Elsa", "approve")], database)

    assert rows(database)["Elsa"].reviewed_at == datetime.fromisoformat(REVIEWED_AT)


@pytest.mark.parametrize("overwrite", [False, True])
def test_loading_twice_leaves_the_same_rows(database, overwrite):
    records = [record("Elsa", "approve"), record("Marie", "approve")]
    load_descriptions(records, database)
    before = rows(database)

    report = load_descriptions(records, database, overwrite=overwrite)

    assert (report["loaded"], report["overwritten"], report["unchanged"]) == (0, 0, 2)
    assert rows(database) == before


def test_a_rerun_does_not_overwrite_reviewed_text_unless_told_to(database):
    load_descriptions([record("Elsa", "approve")], database)
    changed = record("Elsa", "approve", text="Another text.")

    assert load_descriptions([changed], database)["kept"] == ["Elsa"]
    assert rows(database)["Elsa"].text == "Elsa is an old name."

    assert load_descriptions([changed], database, overwrite=True)["overwritten"] == 1
    assert rows(database)["Elsa"].text == "Another text."


def test_a_text_rejected_after_loading_is_reported_and_removed_only_on_request(database):
    load_descriptions([record("Elsa", "approve"), record("Marie", "approve")], database)
    # Marie's rejected draft is not the text that was approved and stored.
    records = [record("Elsa", "reject"), record("Marie", "reject", text="A newer draft.")]

    assert load_descriptions(records, database)["rejected but stored"] == ["Elsa"]
    assert set(rows(database)) == {"Elsa", "Marie"}

    assert load_descriptions(records, database, remove_rejected=True)["removed"] == 1
    assert set(rows(database)) == {"Marie"}


def test_a_failure_partway_through_leaves_the_database_unchanged(database):
    # The database refuses the last row, after two that are fine.
    records = [record("Elsa", "approve"), record("Marie", "approve"), record("Björn", "approve", source_url="no url")]

    with pytest.raises(sqlalchemy.exc.IntegrityError):
        load_descriptions(records, database)

    assert rows(database) == {}


def test_names_missing_from_given_name_are_reported_not_created(database):
    report = load_descriptions([record("Elsa", "approve"), record("Nobody", "approve")], database)

    assert report["loaded"] == 1 and report["unmatched"] == ["Nobody"]
    with sqlalchemy.create_engine(database).connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM given_name")).scalar() == 3


@pytest.mark.parametrize("changes", [{"language": "sv"}, {"reviewed_at": None}, {"source_licence": None}])
def test_an_unusable_approved_record_is_reported_not_loaded(database, changes):
    report = load_descriptions([record("Elsa", "approve", **changes)], database)

    assert report["unusable"][0].startswith("Elsa (")
    assert rows(database) == {}
