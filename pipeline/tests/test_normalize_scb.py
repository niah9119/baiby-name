"""Tests for the Sweden (SCB) PxWeb normalizer.

The recorded response in this file has the shape of a real BE0001Nyfodda chunk:
both sexes, two years, a suppressed cell (null in json-stat2), names with å/ä/ö,
and a tie in the counts. Ranks must come out per year and sex with ties sharing
a rank, and the suppressed cell must not become a row.
"""

import json

import pandas as pd
import pytest

from pipeline.normalize_scb import (
    _is_count,
    _records_from_payload,
    _sex_from_code,
    normalize_scb_dataset,
    normalize_to_csv,
)

NAME_DIMENSION = "Tilltalsnamn"
SEX_DIMENSION = "Kon"
COUNT_CODE = "000004F5"
YEAR_DIMENSION = "Tid"

YEARS = ["1998", "2022"]


def _payload(counts):
    """A json-stat2 chunk body; `counts` maps (name, kon, year) -> value."""
    names = sorted({name for name, _, _ in counts})
    sexes = ["1", "2"]
    flat = []
    for name in names:
        for kon in sexes:
            for year in YEARS:
                flat.append(counts.get((name, kon, year)))
    return {
        "id": [NAME_DIMENSION, SEX_DIMENSION, COUNT_CODE, YEAR_DIMENSION],
        "size": [len(names), len(sexes), 1, len(YEARS)],
        "value": flat,
        "dimension": {
            NAME_DIMENSION: {
                "category": {
                    "index": {n: i for i, n in enumerate(names)},
                    "label": {n: n for n in names},
                }
            },
            SEX_DIMENSION: {"category": {"index": {"1": 0, "2": 1}}},
            COUNT_CODE: {"category": {"index": {"000004F5": 0}}},
            YEAR_DIMENSION: {"category": {"index": {y: i for i, y in enumerate(YEARS)}}},
        },
    }


def _write_chunks(tmp_path, *payloads):
    paths = []
    for i, payload in enumerate(payloads):
        path = tmp_path / f"chunk-{i:03d}.json"
        path.write_text(json.dumps(payload, ensure_ascii=False))
        paths.append(path)
    return paths


class TestSexFromCode:
    def test_one_is_boys(self):
        assert _sex_from_code("1") == "Boy"

    def test_two_is_girls(self):
        assert _sex_from_code("2") == "Girl"

    def test_unknown_code_is_rejected(self):
        assert _sex_from_code("3") is None


class TestSuppression:
    def test_null_and_dots_are_not_counts(self):
        assert _is_count(10)
        assert _is_count(0)
        assert not _is_count(None)
        assert not _is_count("..")
        assert not _is_count(True)

    @pytest.mark.parametrize("suppressed", [None, ".."])
    def test_suppressed_cell_produces_no_record(self, suppressed):
        payload = _payload({("Oskar", "1", "1998"): 545, ("Oskar", "1", "2022"): suppressed})
        records = _records_from_payload(payload)
        assert [(r["year"], r["count"]) for r in records] == [(1998, 545)]


class TestRecordsFromPayload:
    def test_maps_name_sex_year_and_count(self):
        payload = _payload({("Oskar", "1", "1998"): 545, ("Alice", "2", "2022"): 706, ("Omaima", "2", "1998"): 9})
        records = _records_from_payload(payload)
        by_key = {(r["sex"], r["year"]): (r["name"], r["count"]) for r in records}
        assert by_key == {
            ("Girl", 1998): ("Omaima", 9),
            ("Girl", 2022): ("Alice", 706),
            ("Boy", 1998): ("Oskar", 545),
        }

    def test_swedish_letters_are_preserved(self):
        payload = _payload({("Björk", "1", "1998"): 12, ("SällE", "2", "1998"): 3})
        records = _records_from_payload(payload)
        assert {r["name"] for r in records} == {"Björk", "SällE"}

    def test_records_follow_the_payloads_own_dimension_order(self):
        """A chunk whose dimensions arrive in another order still decodes correctly."""
        payload = _payload({("Gustaf", "1", "2022"): 300})
        names = ["Gustaf"]
        sexes = ["1", "2"]
        # [contents][year][kon][name], row-major: 1998 x boys x Gustaf = 300.
        flat = [300] + [None] * 7
        payload["id"] = [COUNT_CODE, YEAR_DIMENSION, SEX_DIMENSION, NAME_DIMENSION]
        payload["size"] = [1, len(YEARS), len(sexes), len(names)]
        payload["value"] = flat
        records = _records_from_payload(payload)
        assert records == [
            {"name": "Gustaf", "country": "SE", "sex": "Boy", "year": 1998, "count": 300}
        ]


class TestDataset:
    def test_ranks_are_per_year_and_sex_with_shared_ties(self, tmp_path):
        payload = _payload(
            {
                # Boys 1998: Oskar 545, Gustaf 545 (tie), Knut 10
                ("Oskar", "1", "1998"): 545,
                ("Gustaf", "1", "1998"): 545,
                ("Knut", "1", "1998"): 10,
                # Girls 1998: Alice 700 -- a separate ranking
                ("Alice", "2", "1998"): 700,
                # Boys 2022: Oskar 20 -- ranked again, independently
                ("Oskar", "1", "2022"): 20,
            }
        )
        paths = _write_chunks(tmp_path, payload)
        df = normalize_scb_dataset(paths)

        rows = {(r["name"], r["sex"], r["year"]): (r["count"], r["rank"]) for r in df.to_dict("records")}
        assert rows[("Oskar", "Boy", 1998)] == (545, 1)
        assert rows[("Gustaf", "Boy", 1998)] == (545, 1)
        assert rows[("Knut", "Boy", 1998)] == (10, 3)
        assert rows[("Alice", "Girl", 1998)] == (700, 1)
        assert rows[("Oskar", "Boy", 2022)] == (20, 1)
        assert list(df.columns) == ["name", "country", "sex", "year", "count", "rank"]

    def test_several_chunks_are_combined(self, tmp_path):
        first = _payload({("Oskar", "1", "1998"): 545})
        second = _payload({("Alice", "2", "1998"): 700})
        paths = _write_chunks(tmp_path, first, second)
        df = normalize_scb_dataset(paths)
        assert set(df["name"]) == {"Oskar", "Alice"}
        assert set(df["sex"]) == {"Boy", "Girl"}

    def test_missing_chunks_are_reported(self, tmp_path):
        with pytest.raises(ValueError, match="fetch_scb"):
            normalize_scb_dataset([])

    def test_normalize_to_csv_writes_the_canonical_file(self, tmp_path):
        payload = _payload({("Oskar", "1", "1998"): 545, ("Omaima", "2", "1998"): 9})
        paths = _write_chunks(tmp_path, payload)
        out = tmp_path / "out" / "scb_canonical.csv"
        normalize_to_csv(paths, out)

        df = pd.read_csv(out)
        assert list(df.columns) == ["name", "country", "sex", "year", "count", "rank"]
        assert len(df) == 2
        assert set(df["country"]) == {"SE"}