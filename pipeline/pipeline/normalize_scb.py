"""Normalize Sweden (SCB) name statistics to the canonical CSV format.

The source is the PxWeb table BE0001Nyfodda, cached as one json-stat2 response per
1,000-name chunk (see fetch_scb). Three details of the table matter:

* Kon 1 = pojkar (Boy), 2 = flickor (Girl);
* a suppressed cell -- a name below SCB's threshold (fewer than 10 bearers in
  1998-2003, fewer than 2 from 2004) -- comes back as null in json-stat2 and as
  ".." in CSV. Both are skipped, never stored as 0;
* spellings are separate ("Oscar" and "Oskar", "Mohamed" and "Mohammed"), and the
  name code is the name itself, so å, ä and ö pass through unchanged.

The source has no rank, so ranks are computed per year and sex from the counts,
with ties sharing a rank the way the SSB importer does.
"""

import json
from pathlib import Path
from typing import Optional

import pandas as pd

from .config import OUTPUT_DIR, SCB_DATA_DIR, SWEDEN_COUNTRY_CODE
from .fetch_scb import (
    BOY_CODE,
    GIRL_CODE,
    NAME_DIMENSION,
    SEX_DIMENSION,
    YEAR_DIMENSION,
    load_cached_chunks,
)

DEFAULT_OUTPUT = OUTPUT_DIR / "scb_canonical.csv"

COLUMNS = ["name", "country", "sex", "year", "count", "rank"]


def _sex_from_code(code: str) -> Optional[str]:
    """Map an SCB Kon code to a canonical sex, or None if the code is unknown."""
    if code == BOY_CODE:
        return "Boy"
    if code == GIRL_CODE:
        return "Girl"
    return None


def _is_count(value) -> bool:
    """A cell holds a count unless it is null or the '..' suppression marker."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _records_from_payload(payload: dict) -> list[dict]:
    """Turn one chunk's json-stat2 payload into canonical records.

    The `value` list is addressed following the dimension order reported by the
    payload itself rather than a hardcoded guess.
    """
    order = payload["id"]
    sizes = payload["size"]
    values = payload["value"]

    name_axis = order.index(NAME_DIMENSION)
    sex_axis = order.index(SEX_DIMENSION)
    year_axis = order.index(YEAR_DIMENSION)

    strides = []
    for axis in range(len(sizes)):
        stride = 1
        for later in range(axis + 1, len(sizes)):
            stride *= sizes[later]
        strides.append(stride)

    name_index = payload["dimension"][NAME_DIMENSION]["category"]["index"]
    sex_index = payload["dimension"][SEX_DIMENSION]["category"]["index"]
    year_index = payload["dimension"][YEAR_DIMENSION]["category"]["index"]

    records = []
    for code, n in name_index.items():
        for kon, k in sex_index.items():
            sex = _sex_from_code(kon)
            if sex is None:
                continue
            for year, y in year_index.items():
                offset = (
                    n * strides[name_axis]
                    + k * strides[sex_axis]
                    + y * strides[year_axis]
                )
                count = values[offset]
                if not _is_count(count):
                    continue  # suppressed (".." / null): below the threshold
                records.append(
                    {
                        "name": code,
                        "country": SWEDEN_COUNTRY_CODE,
                        "sex": sex,
                        "year": int(year),
                        "count": int(count),
                    }
                )
    return records


def normalize_scb_dataset(
    file_paths: Optional[list[Path]] = None,
) -> pd.DataFrame:
    """Normalize the cached chunk responses to the canonical shape.

    Ranks are computed per year and sex from the counts. Ties share a rank ("min"
    method), matching the SSB importer.
    """
    paths = file_paths if file_paths is not None else load_cached_chunks()
    if not paths:
        raise ValueError(
            "No SCB chunk responses found; run `python -m pipeline.fetch_scb` first"
        )

    records: list[dict] = []
    for path in paths:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        found = _records_from_payload(payload)
        print(f"{path.name}: {len(found)} records")
        records.extend(found)

    df = pd.DataFrame(records, columns=COLUMNS[:5])
    if df.empty:
        return pd.DataFrame(columns=COLUMNS)

    df["rank"] = (
        df.groupby(["year", "sex"])["count"]
        .rank(method="min", ascending=False)
        .astype(int)
    )
    df = df.sort_values(["year", "sex", "rank", "name"]).reset_index(drop=True)
    return df[COLUMNS]


def normalize_to_csv(
    file_paths: Optional[list[Path]] = None, output: Optional[Path] = None
) -> Path:
    """Normalize the cached chunks and write the canonical CSV."""
    df = normalize_scb_dataset(file_paths)
    target = Path(output) if output else DEFAULT_OUTPUT
    target.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(target, index=False)

    print(f"Output written to: {target}")
    print("\nSummary:")
    print(f"  Total rows: {len(df)}")
    print(f"  Distinct names: {df['name'].nunique()}")
    if not df.empty:
        print(f"  Year range: {df['year'].min()} - {df['year'].max()}")
    return target


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Normalize the SCB PxWeb responses to canonical CSV"
    )
    parser.add_argument(
        "--input-dir", type=str, help="Directory with the cached chunk responses"
    )
    parser.add_argument("--output", type=str, help="Output CSV path")
    args = parser.parse_args()

    paths = None
    if args.input_dir:
        paths = sorted(Path(args.input_dir).glob("chunk-*.json"))
    normalize_to_csv(file_paths=paths, output=Path(args.output) if args.output else None)