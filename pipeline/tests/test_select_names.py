"""Names are chosen by rank within each country, never by comparing counts across them."""

import pytest

from pipeline.select_names import canonical_csvs, select_names

HEADER = "name,country,sex,year,count,rank\n"


def write(path, *rows):
    path.write_text(HEADER + "".join(f"{row}\n" for row in rows), encoding="utf-8")
    return path


def test_a_large_country_does_not_crowd_out_a_small_one(tmp_path):
    us = write(
        tmp_path / "us_canonical.csv",
        "Liam,US,Boy,2020,90000,1",
        "Noah,US,Boy,2020,80000,2",
        "Elijah,US,Boy,2020,70000,3",
    )
    dk = write(tmp_path / "dk_canonical.csv", "Aksel,DK,Boy,2020,50,1", "Bo,DK,Boy,2020,40,2")

    assert select_names([us, dk], limit=4) == ["Aksel", "Liam", "Bo", "Noah"]


def test_ranks_by_the_sum_over_years_and_ignores_years_before_the_cutoff(tmp_path):
    path = write(
        tmp_path / "se_canonical.csv",
        "Gustaf,SE,Boy,1950,99999,1",
        "Gustaf,SE,Boy,2000,1,9",
        "Erik,SE,Boy,2000,60,2",
        "Erik,SE,Boy,2001,60,2",
        "Oscar,SE,Boy,2000,100,1",
    )

    assert select_names([path], since=1980) == ["Erik", "Oscar", "Gustaf"]


def test_a_name_that_looks_like_a_missing_value_is_kept(tmp_path):
    path = write(tmp_path / "gb_canonical.csv", "Nan,GB,Girl,2020,10,1")

    assert select_names([path]) == ["Nan"]


def test_only_canonical_files_are_read_and_none_is_an_error(tmp_path):
    (tmp_path / "test_scb.csv").write_text(HEADER)

    assert canonical_csvs(tmp_path) == []
    with pytest.raises(FileNotFoundError):
        select_names(canonical_csvs(tmp_path))
