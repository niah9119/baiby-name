"""Fetch Sweden (SCB) newborn-name statistics from the PxWeb API.

Source: Statistics Sweden's PxWeb table **BE0001Nyfodda**, "Nyfödda, tilltalsnamn
efter namngivningsår och kön. År 1998 - 2022". It carries every spelling SCB
registered (13,135 name codes, both sexes, 25 years), unlike the static top-100
workbook the pipeline used before. SCB has stopped the name statistics, so 2022 is
the last year.

How the API behaves (verified against the live endpoint):

* The table metadata is a plain GET on the table URL. It lists every code of the
  `Tilltalsnamn` dimension; the code IS the name ("Oskar"). One unknown code in a
  POST fails the whole request (400), so the name list must come from the metadata.
* The data is a POST with an explicit selection per dimension. `*` is NOT accepted
  for the item filters. The response is json-stat2 with the dimensions ordered
  [Tilltalsnamn, Kon, ContentsCode, Tid]; suppressed cells (a name below SCB's
  threshold) come back as null in json-stat2 and as ".." in CSV.
* A chunk of 1,000 names x 2 sexes x 25 years takes about 3 seconds; a chunk of 2,900
  names hung for minutes. The API allows 30 calls per 10 s.
* The host also has IPv6 addresses. Where IPv6 does not work, every request waits for
  them to time out before trying IPv4, hence the short connect timeout and the single
  session, which keeps its connection open between chunks.
"""

import json
import math
import os
import time
from pathlib import Path
from typing import Optional

import requests
from requests.exceptions import RequestException

from .config import SCB_DATA_DIR

SCB_TABLE_URL = (
    "https://api.scb.se/OV0104/v1/doris/sv/ssd/BE/BE0001/BE0001D/BE0001Nyfodda"
)

# The name dimension; the code is the given name, e.g. "Oskar".
NAME_DIMENSION = "Tilltalsnamn"
SEX_DIMENSION = "Kon"
CONTENT_DIMENSION = "ContentsCode"
YEAR_DIMENSION = "Tid"

# Kon 1 = pojkar (boys), 2 = flickor (girls); 000004F5 = Antal (count).
BOY_CODE = "1"
GIRL_CODE = "2"
COUNT_CODE = "000004F5"

# 1,000 names per request is what the API handles quickly; larger chunks stall.
CHUNK_SIZE = 1000
SECONDS_BETWEEN_CALLS = 1
TIMEOUT = (5, 120)  # connect, read
# Deliberately generic (see #167).
USER_AGENT = os.environ.get("SCB_USER_AGENT", "newborn-name-statistics-import/0.1")

HEADERS = {"User-Agent": USER_AGENT}


def raw_dir(output_dir: Optional[Path] = None) -> Path:
    """Directory holding the cached metadata and chunk responses."""
    return (output_dir or SCB_DATA_DIR) / "pxweb"


def chunk_path(index: int, output_dir: Optional[Path] = None) -> Path:
    """Path of the cached response for chunk number `index`."""
    return raw_dir(output_dir) / f"chunk-{index:03d}.json"


def metadata_path(output_dir: Optional[Path] = None) -> Path:
    return raw_dir(output_dir) / "metadata.json"


def _read_json(path: Path) -> Optional[dict]:
    """The cached JSON document, or None when it is missing or unreadable."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return None


def _write_json(path: Path, payload: dict) -> None:
    """Write through a temporary file, so an interrupted run leaves no partial cache."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".part")
    partial.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    partial.replace(path)


def _planned_chunks(meta: dict) -> tuple[list[list[str]], list[str]]:
    """The name chunks and the years that make up the whole table."""
    return (
        chunk_names(_dimension_codes(meta, NAME_DIMENSION)),
        _dimension_codes(meta, YEAR_DIMENSION),
    )


def _holds(payload: Optional[dict], names: list[str], years: list[str]) -> bool:
    """Whether a json-stat2 payload is the complete answer for these names and years."""
    try:
        dimension = payload["dimension"]
        return (
            set(dimension[NAME_DIMENSION]["category"]["index"]) == set(names)
            and set(dimension[YEAR_DIMENSION]["category"]["index"]) == set(years)
            and set(dimension[SEX_DIMENSION]["category"]["index"]) == {BOY_CODE, GIRL_CODE}
            and len(payload["value"]) == math.prod(payload["size"])
        )
    except (KeyError, TypeError):
        return False


def load_dataset(output_dir: Optional[Path] = None) -> list[dict]:
    """Every chunk of the table, read from the cache.

    Raises:
        ValueError: the cache is incomplete. A missing chunk would otherwise mean missing
            names and wrong ranks for all the others.
    """
    meta = _read_json(metadata_path(output_dir))
    if meta is None:
        raise ValueError("No SCB metadata found; run `python -m pipeline.fetch_scb` first")
    chunks, years = _planned_chunks(meta)
    payloads = [_read_json(chunk_path(i, output_dir)) for i in range(len(chunks))]
    bad = [i for i, names in enumerate(chunks) if not _holds(payloads[i], names, years)]
    if bad:
        raise ValueError(
            f"SCB chunks {bad} are missing or do not match the metadata; "
            "run `python -m pipeline.fetch_scb` again"
        )
    return payloads


def chunk_names(names: list[str], chunk_size: int = CHUNK_SIZE) -> list[list[str]]:
    """Split the name list into chunks of at most `chunk_size` names."""
    if chunk_size < 1:
        raise ValueError("chunk_size must be positive")
    return [names[i : i + chunk_size] for i in range(0, len(names), chunk_size)]


def build_query(chunk: list[str], years: list[str]) -> dict:
    """The PxWeb POST body for one chunk: both sexes, the count table, all years.

    Every dimension gets an explicit item list; PxWeb rejects "*" here.
    """
    return {
        "query": [
            {
                "code": NAME_DIMENSION,
                "selection": {"filter": "item", "values": list(chunk)},
            },
            {
                "code": SEX_DIMENSION,
                "selection": {"filter": "item", "values": [BOY_CODE, GIRL_CODE]},
            },
            {
                "code": CONTENT_DIMENSION,
                "selection": {"filter": "item", "values": [COUNT_CODE]},
            },
            {
                "code": YEAR_DIMENSION,
                "selection": {"filter": "item", "values": list(years)},
            },
        ],
        "response": {"format": "json-stat2"},
    }


def _dimension_codes(meta: dict, code: str) -> list[str]:
    """The values of one variable in the table metadata."""
    for variable in meta.get("variables", []):
        if variable.get("code") == code and variable.get("values"):
            return list(variable["values"])
    raise ValueError(f"SCB metadata has no {code} dimension; is the table still BE0001Nyfodda?")


def download_metadata(
    session: requests.Session, output_dir: Optional[Path] = None, force: bool = False
) -> dict:
    """GET the table metadata (every name code and year), reusing a local copy."""
    target = metadata_path(output_dir)
    meta = None if force else _read_json(target)
    if meta is not None:
        print(f"Using local metadata: {target}")
        return meta

    print(f"Downloading SCB metadata from {SCB_TABLE_URL}")
    response = session.get(SCB_TABLE_URL, timeout=TIMEOUT, headers=HEADERS)
    response.raise_for_status()
    meta = response.json()
    _planned_chunks(meta)  # raises when this is not the expected table
    _write_json(target, meta)
    return meta


def download_chunk(
    session: requests.Session,
    names: list[str],
    years: list[str],
    index: int,
    output_dir: Optional[Path] = None,
) -> None:
    """POST one chunk and cache the json-stat2 response."""
    print(f"Downloading SCB chunk {index} ({len(names)} names)")
    response = session.post(
        SCB_TABLE_URL, json=build_query(names, years), timeout=TIMEOUT, headers=HEADERS
    )
    if response.status_code == 400:
        raise RequestException(
            f"SCB rejected chunk {index} (400). One unknown name fails the whole "
            "request; refresh the name list with --force."
        )
    response.raise_for_status()
    payload = response.json()
    if not _holds(payload, names, years):
        raise RequestException(
            f"SCB's answer to chunk {index} is not json-stat2 for the names requested"
        )
    _write_json(chunk_path(index, output_dir), payload)


def download_scb_dataset(
    output_dir: Optional[Path] = None, force: bool = False, sleep=time.sleep
) -> None:
    """Download the whole BE0001Nyfodda table, one chunk at a time.

    Chunks already on disk are skipped when they hold the names and years the metadata
    lists; anything else is downloaded again.
    """
    session = requests.Session()
    chunks, years = _planned_chunks(download_metadata(session, output_dir, force))
    print(f"{sum(map(len, chunks))} names in {len(chunks)} chunks of at most {CHUNK_SIZE}")

    for index, names in enumerate(chunks):
        if not force and _holds(_read_json(chunk_path(index, output_dir)), names, years):
            print(f"Using local chunk {index}")
            continue
        sleep(SECONDS_BETWEEN_CALLS)
        download_chunk(session, names, years, index, output_dir)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Fetch the SCB BE0001Nyfodda table")
    parser.add_argument(
        "--output-dir", type=str, help="Directory to cache the responses into"
    )
    parser.add_argument(
        "--force", action="store_true", help="Re-download even if responses exist"
    )
    args = parser.parse_args()

    download_scb_dataset(
        output_dir=Path(args.output_dir) if args.output_dir else None,
        force=args.force,
    )
