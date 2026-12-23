"""Builds an SCB download cache for the tests, in the shape of the real responses."""

from pipeline import fetch_scb


def scb_metadata(names, years=("1998", "2022")):
    return {
        "variables": [
            {"code": fetch_scb.NAME_DIMENSION, "values": list(names)},
            {"code": fetch_scb.SEX_DIMENSION, "values": ["1", "2"]},
            {"code": fetch_scb.CONTENT_DIMENSION, "values": [fetch_scb.COUNT_CODE]},
            {"code": fetch_scb.YEAR_DIMENSION, "values": list(years)},
        ]
    }


def scb_payload(names, counts=None, years=("1998", "2022")):
    """A json-stat2 response; `counts` maps (name, kon, year) to a count, the rest is null."""
    counts = counts or {}
    axes = {
        fetch_scb.NAME_DIMENSION: list(names),
        fetch_scb.SEX_DIMENSION: ["1", "2"],
        fetch_scb.CONTENT_DIMENSION: [fetch_scb.COUNT_CODE],
        fetch_scb.YEAR_DIMENSION: list(years),
    }
    return {
        "id": list(axes),
        "size": [len(codes) for codes in axes.values()],
        "dimension": {
            axis: {"category": {"index": {code: i for i, code in enumerate(codes)}}}
            for axis, codes in axes.items()
        },
        "value": [counts.get((n, kon, y)) for n in names for kon in ("1", "2") for y in years],
    }


def scb_cache(directory, counts):
    """Write a complete cache holding these counts."""
    names = sorted({name for name, _, _ in counts})
    fetch_scb._write_json(fetch_scb.metadata_path(directory), scb_metadata(names))
    for i, chunk in enumerate(fetch_scb.chunk_names(names)):
        fetch_scb._write_json(fetch_scb.chunk_path(i, directory), scb_payload(chunk, counts))
