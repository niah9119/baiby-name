"""Reviewing and loading drafted descriptions, against a real PostgreSQL."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
import sqlalchemy
from sqlalchemy import text
from testcontainers.community.postgres import PostgresContainer

from pipeline.review_descriptions import (
    decide,
    decide_all,
    error_rate,
    load_descriptions,
    select_sample,
    wilson_interval,
    write_sample,
)

from .test_pipeline import _load_flyway_schema

MIGRATIONS = (
    "V2__core_schema.sql",
    "V7__famous_bearer_wikidata_id.sql",
    "V10__name_description.sql",
)

TEXT = 'Elsa is a short form of Elizabeth, from Hebrew "god is my oath".'
OTHER = 'Marie is from Miriam, an old Hebrew name.'


def record(name, status="draft", language="en", text=TEXT, url="https://en.wiktionary.org/wiki/Elsa?oldid=1"):
    return {
        "name": name,
        "language": language,
        "status": status,
        "reason": None,
        "text": text,
        "source_url": url,
        "source_licence": "CC BY-SA 4.0" if url else None,
        "sources": [],
        "model": "stub",
    }


def write_drafts(path, *records):
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")
    return path


def rows(db_url, language="en"):
    engine = sqlalchemy.create_engine(db_url)
    with engine.connect() as conn:
        return conn.execute(
            text(
                """
                SELECT g.name, d.language, d.text, d.source_url, d.source_licence, d.reviewed_at
                FROM name_description d JOIN given_name g ON g.id = d.given_name_id
                WHERE d.language = :language ORDER BY g.name
                """
            ),
            {"language": language},
        ).fetchall()


@pytest.fixture(scope="module")
def db_url():
    with PostgresContainer("postgres:15-alpine") as postgres:
        url = postgres.get_connection_url()
        engine = sqlalchemy.create_engine(url)
        migration_dir = Path(__file__).resolve().parent.parent.parent / "src" / "main" / "resources" / "db" / "migration"
        with engine.connect() as conn:
            for name in MIGRATIONS:
                conn.execute(text((migration_dir / name).read_text()))
            conn.commit()
        yield url


@pytest.fixture
def database(db_url):
    engine = sqlalchemy.create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE name_description, given_name RESTART IDENTITY CASCADE"))
        conn.execute(text("INSERT INTO given_name (name) VALUES ('Elsa'), ('Marie'), ('Björn')"))
    return db_url


# ---------------------------------------------------------------- sample


def sample_records():
    out = []
    for i in range(250):
        out.append(record(f"Name{i:03d}"))
    out.append(record("Skipped", status="skipped", text=None, url=None))
    return out


def test_the_sample_is_random_reproducible_and_capped():
    records = sample_records()

    first = [r["name"] for r in select_sample(records, 100, seed=42)]
    again = [r["name"] for r in select_sample(list(reversed(records)), 100, seed=42)]
    other = [r["name"] for r in select_sample(records, 100, seed=43)]

    assert len(first) == 100 and len(set(first)) == 100
    assert first != other  # the seed really picks the sample
    assert first == again  # and the same seed and records always give the same sample


def test_only_drafted_records_in_the_reviewed_language_can_be_sampled():
    records = sample_records()

    names = [r["name"] for r in select_sample(records, 1000, seed=1)]

    assert "Skipped" not in names and len(names) == 250


def test_the_review_file_puts_the_verdict_next_to_the_text_facts_and_link(tmp_path):
    drafted = record("Elsa")
    drafted["sources"] = [{"title": "Elsa", "url": drafted["source_url"], "facts": ['From Elizabeth']}]
    path = tmp_path / "sample.jsonl"

    write_sample([drafted], path)

    reviewed = json.loads(path.read_text("utf-8"))
    assert reviewed["text"] == TEXT
    assert reviewed["sources"][0]["facts"] == ["From Elizabeth"]
    assert reviewed["source_url"] == drafted["source_url"]
    assert reviewed["verdict"] is None and reviewed["note"] is None


# ---------------------------------------------------------------- error rate


def reviewed(verdict):
    return [{"name": "Elsa", "verdict": verdict, "note": None}]


def test_the_error_rate_of_a_known_sample_is_correct():
    sample = reviewed("correct") * 17 + reviewed("wrong") * 3 + reviewed(None) * 5 + [{"name": "x", "verdict": "dubious", "note": "wrong, means Danish"}]

    stats = error_rate(sample)

    assert stats["total"] == 26 and stats["checked"] == 21 and stats["unreviewed"] == 5
    assert (stats["wrong"], stats["correct"]) == (4, 17)
    assert stats["error_rate"] == pytest.approx(4 / 21)
    assert stats["ci_low"] < stats["error_rate"] < stats["ci_high"]
    assert stats["verdicts"] == {"correct": 17, "wrong": 3, "dubious": 1, "unreviewed": 5}


def test_an_unreviewed_sample_has_no_rate():
    stats = error_rate(reviewed(None) * 3)

    assert stats["error_rate"] is None and stats["checked"] == 0


@pytest.mark.parametrize(
    "k, n, low, high",
    [(0, 100, 0.0, 0.037), (5, 10, 0.237, 0.763), (0, 0, 0.0, 1.0), (10, 10, 0.722, 1.0)],
)
def test_the_wilson_interval_brackets_the_rate(k, n, low, high):
    p = k / n if n else 0.0
    lo, hi = wilson_interval(k, n)
    assert lo <= p <= hi + 1e-9  # at k = n the upper bound is 1 to within rounding
    assert lo == pytest.approx(low, abs=0.01) and hi == pytest.approx(high, abs=0.01)


# ---------------------------------------------------------------- decisions


def test_a_decision_is_recorded_in_the_draft_file_and_only_on_drafts(tmp_path):
    drafts_file = write_drafts(tmp_path / "drafts.jsonl", record("Elsa"), record("Kaia", status="skipped", text=None, url=None))

    from pipeline.draft_descriptions import DraftFile

    drafts = DraftFile(drafts_file)
    decide("Elsa", "approve", drafts, "checked against Etymologiebank")
    counts = decide_all(["Kaia", "Björn"], "approve", drafts)

    assert drafts.records["Elsa"]["status"] == "approve" and drafts.records["Elsa"]["reviewed_at"]
    assert DraftFile(drafts_file).records["Elsa"]["review_note"] == "checked against Etymologiebank"
    assert DraftFile(drafts_file).records["Kaia"]["status"] == "skipped"
    assert counts == {"done": 0, "missing": 1, "not a draft": 1}


# ---------------------------------------------------------------- load


def approved(*names):
    """Approve a drafted record, keeping the text, source and licence that were reviewed."""
    out = []
    for name in names:
        r = record(name, text=TEXT if name == "Elsa" else OTHER)
        r["status"] = "approve"
        out.append(r)
    return out




def test_only_approved_records_reach_the_database(database):
    records = approved("Elsa", "Marie")
    records += [record("Skipped", status="skipped"), record("Rejected", status="reject"), record("Draft", status="draft")]

    report = load_descriptions(records, database)

    assert report["loaded"] == 2 and report["skipped_not_approved"] == 3
    assert [r[0] for r in rows(database)] == ["Elsa", "Marie"]
    assert all(r[4] == "CC BY-SA 4.0" and r[5] is not None for r in rows(database))


def test_loading_the_same_file_twice_leaves_the_same_rows(database):
    records = approved("Elsa", "Marie")

    first, second = load_descriptions(records, database), load_descriptions(records, database)

    assert first["loaded"] == 2 and (second["loaded"], second["skipped_existing"]) == (0, 2)
    assert len(rows(database)) == 2


def test_a_rerun_does_not_overwrite_reviewed_text_unless_told_to(database):
    load_descriptions(approved("Elsa"), database)
    changed = record("Elsa", status="approve", text='Elsa comes from Elizabeth, a Greek form.')

    load_descriptions([changed], database)
    assert rows(database)[0][2] == TEXT
    report = load_descriptions([changed], database, overwrite=True)

    assert report["overwritten"] == 1
    assert rows(database)[0][2] == changed["text"] and len(rows(database)) == 1


def test_a_failure_partway_through_leaves_the_database_unchanged(database):
    # 'Björn' exists but its source is not a URL, so the database rejects the last row;
    # 'Nobody' does not exist at all.
    records = approved("Elsa", "Marie", "Björn")
    records[-1]["source_url"] = "not a url"
    records.append(record("Nobody", status="approve", text=OTHER, url="https://en.wiktionary.org/wiki/X?oldid=1"))

    with pytest.raises(sqlalchemy.exc.DBAPIError):
        load_descriptions(records, database)

    assert rows(database) == []


def test_names_missing_from_given_name_are_reported_not_created(database):
    records = approved("Elsa", "Nobody")

    report = load_descriptions(records, database)

    assert report["loaded"] == 1 and report["unmatched"] == ["Nobody"]
    assert [r[0] for r in rows(database)] == ["Elsa"]
    engine = sqlalchemy.create_engine(database)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM given_name WHERE name = 'Nobody'")).scalar() == 0


def test_a_record_in_another_language_is_not_loaded_as_english(database):
    report = load_descriptions([record("Elsa", status="approve", language="sv", text=OTHER)], database)

    assert report["loaded"] == 0 and report["unusable"][0][0] == "Elsa"
    assert rows(database) == []


# ---------------------------------------------------------------- command line


def test_the_load_command_writes_the_same_rows(database, tmp_path):
    drafts = write_drafts(tmp_path / "drafts.jsonl", *approved("Elsa", "Marie"))

    run = subprocess.run(
        [sys.executable, "-m", "pipeline.review_descriptions", "load", "--drafts", str(drafts), "--db-url", database],
        capture_output=True, text=True, check=True,
    )

    assert "Loaded 2 new" in run.stdout
    assert [r[0] for r in rows(database)] == ["Elsa", "Marie"]