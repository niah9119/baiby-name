"""Tests for the Sweden (SCB) PxWeb normalizer."""

import json
from pathlib import Path

import pandas as pd
import pytest

from pipeline import fetch_scb
from pipeline.normalize_scb import _records_from_payload, normalize_scb_dataset, normalize_to_csv
from tests.scb_fixtures import scb_cache, scb_metadata, scb_payload

# SCB's own answer for eight names in 1998 and 2022, without its contact details.
RECORDED = json.loads(
    (Path(__file__).parent / "fixtures" / "scb_be0001nyfodda.json").read_text(encoding="utf-8")
)
EXPECTED = {
    ("Oskar", "Boy", 1998, 545, 1), ("Björn", "Boy", 1998, 67, 2),
    ("Björn", "Boy", 2022, 211, 1), ("Oskar", "Boy", 2022, 165, 2), ("Åke", "Boy", 2022, 25, 3),
    ("Alice", "Girl", 1998, 389, 1), ("Märta", "Girl", 1998, 29, 2), ("Åsa", "Girl", 1998, 13, 3),
    ("Alice", "Girl", 2022, 539, 1), ("Märta", "Girl", 2022, 181, 2), ("Estelle", "Girl", 2022, 74, 3),
    ("Hjördis", "Girl", 2022, 14, 4),
}



def test_the_recorded_response(tmp_path):
    names = list(RECORDED["dimension"]["Tilltalsnamn"]["category"]["index"])
    fetch_scb._write_json(fetch_scb.metadata_path(tmp_path), scb_metadata(names))
    fetch_scb._write_json(fetch_scb.chunk_path(0, tmp_path), RECORDED)

    output = normalize_to_csv(tmp_path, tmp_path / "out" / "scb_canonical.csv")

    df = pd.read_csv(output)
    assert list(df.columns) == ["name", "country", "sex", "year", "count", "rank"]
    assert set(df["country"]) == {"SE"}
    assert {tuple(r) for r in df.drop(columns="country").itertuples(index=False)} == EXPECTED


def test_ties_share_a_rank_within_a_year_and_sex(tmp_path):
    scb_cache(tmp_path, {
        ("Oskar", "1", "1998"): 545, ("Gustaf", "1", "1998"): 545, ("Knut", "1", "1998"): 10,
        ("Alice", "2", "1998"): 700, ("Oskar", "1", "2022"): 20,
    })
    df = normalize_scb_dataset(tmp_path)
    ranks = {(n, s, y): r for n, s, y, r in zip(df["name"], df["sex"], df["year"], df["rank"])}
    assert ranks == {
        ("Oskar", "Boy", 1998): 1, ("Gustaf", "Boy", 1998): 1, ("Knut", "Boy", 1998): 3,
        ("Alice", "Girl", 1998): 1, ("Oskar", "Boy", 2022): 1,
    }


def test_ranks_span_all_chunks(tmp_path):
    counts = {(f"Name{i:04d}", "1", "1998"): 5000 - i for i in range(1500)}
    scb_cache(tmp_path, counts)
    df = normalize_scb_dataset(tmp_path)
    assert list(df["rank"]) == list(range(1, 1501))


def test_an_incomplete_download_is_refused(tmp_path):
    """Without the missing chunk, names would vanish and every rank would be wrong."""
    scb_cache(tmp_path, {(f"Name{i:04d}", "1", "1998"): 10 for i in range(1500)})
    fetch_scb.chunk_path(0, tmp_path).unlink()
    with pytest.raises(ValueError, match=r"chunks \[0\]"):
        normalize_scb_dataset(tmp_path)


@pytest.mark.parametrize("suppressed", [None, ".."])
def test_a_suppressed_cell_gives_no_row(suppressed):
    payload = scb_payload(["Oskar"], {("Oskar", "1", "1998"): 545, ("Oskar", "1", "2022"): suppressed})
    assert [(r["year"], r["count"]) for r in _records_from_payload(payload)] == [(1998, 545)]


def test_the_payloads_own_dimension_order_is_followed():
    payload = scb_payload(["Gustaf"])
    payload["id"] = ["ContentsCode", "Tid", "Kon", "Tilltalsnamn"]
    payload["size"] = [1, 2, 2, 1]
    payload["value"] = [None, None, 300, None]    # 2022, boys
    assert _records_from_payload(payload) == [
        {"name": "Gustaf", "country": "SE", "sex": "Boy", "year": 2022, "count": 300}
    ]
