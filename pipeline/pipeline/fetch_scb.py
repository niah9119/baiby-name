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
* A chunk of 1,000 names x 2 sexes x 25 years takes about 2.5 minutes, so the
  throttle is generous: one call at a time, with a pause between them (the API
  allows 30 calls per 10 s).
"""

import json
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
# The live API asks for at most 30 calls per 10 s; we stay far below that.
MIN_SECONDS_BETWEEN_CALLS = 3.5
REQUEST_TIMEOUT = 900

# Deliberately generic (see #167).
USER_AGENT = os.environ.get(
    "SCB_USER_AGENT", "baiby-name-pipeline/1.0 (+https://github.com/baiby-name)"
)

HEADERS = {"User-Agent": USER_AGENT}

METADATA_FILENAME = "metadata.json"


def raw_dir(output_dir: Optional[Path] = None) -> Path:
    """Directory holding the cached metadata and chunk responses."""
    return (output_dir or SCB_DATA_DIR) / "pxweb"


def chunk_path(index: int, output_dir: Optional[Path] = None) -> Path:
    """Path of the cached response for chunk number `index`."""
    return raw_dir(output_dir) / f"chunk-{index:03d}.json"


def metadata_path(output_dir: Optional[Path] = None) -> Path:
    return raw_dir(output_dir) / METADATA_FILENAME


def load_name_codes(output_dir: Optional[Path] = None) -> list[str]:
    """Read the Tilltalsnamn codes from the cached metadata.

    Raises:
        FileNotFoundError: the metadata has not been downloaded yet.
        ValueError: the metadata does not describe the expected table.
    """
    path = metadata_path(output_dir)
    if not path.exists():
        raise FileNotFoundError(
            f"{path} not found; run `python -m pipeline.fetch_scb` first"
        )
    meta = json.loads(path.read_text(encoding="utf-8"))
    return _dimension_codes(meta, NAME_DIMENSION, origin=path)


def load_cached_chunks(output_dir: Optional[Path] = None) -> list[Path]:
    """Every cached chunk response, in chunk order."""
    directory = raw_dir(output_dir)
    if not directory.is_dir():
        return []
    return sorted(directory.glob("chunk-*.json"))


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


def download_metadata(output_dir: Optional[Path] = None, force: bool = False) -> Path:
    """GET the table metadata (the list of every name code), reusing a local copy."""
    target = metadata_path(output_dir)
    if target.exists() and target.stat().st_size > 0 and not force:
        print(f"Using local metadata: {target}")
        return target

    target.parent.mkdir(parents=True, exist_ok=True)
    print(f"Downloading SCB metadata from {SCB_TABLE_URL}")
    response = requests.get(SCB_TABLE_URL, timeout=120, headers=HEADERS)
    response.raise_for_status()
    payload = response.json()
    _validate_metadata(payload, origin=SCB_TABLE_URL)
    target.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote {target.stat().st_size} bytes to {target}")
    return target


def _validate_metadata(payload: dict, origin: str) -> None:
    """Raise unless the metadata lists the name dimension."""
    _dimension_codes(payload, NAME_DIMENSION, origin=origin)


def _dimension_codes(meta: dict, code: str, origin) -> list[str]:
    """The values of one variable in a PxWeb metadata document."""
    for variable in meta.get("variables", []):
        if variable.get("code") == code and variable.get("values"):
            return list(variable["values"])
    raise ValueError(
        f"{origin} has no {code} dimension; is the table still BE0001Nyfodda?"
    )


def download_chunk(
    chunk: list[str], years: list[str], index: int, output_dir: Optional[Path] = None
) -> Path:
    """POST one chunk and cache the json-stat2 response."""
    target = chunk_path(index, output_dir)
    print(f"Downloading SCB chunk {index} ({len(chunk)} names)")
    response = requests.post(
        SCB_TABLE_URL, json=build_query(chunk, years), timeout=REQUEST_TIMEOUT,
        headers=HEADERS,
    )
    if response.status_code == 400:
        raise RequestException(
            f"SCB rejected chunk {index} (400). One unknown name fails the whole "
            "request; re-download the metadata, as its codes are the only names "
            "the API accepts."
        )
    response.raise_for_status()
    payload = response.json()
    if "value" not in payload or "dimension" not in payload:
        raise RequestException(
            f"SCB chunk {index} is missing 'value'/'dimension' -- not json-stat2"
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote {target.stat().st_size} bytes to {target}")
    return target


def download_scb_dataset(
    output_dir: Optional[Path] = None, force: bool = False, sleep=time.sleep
) -> list[Path]:
    """Download the whole BE0001Nyfodda table, reusing cached chunks.

    GETs the metadata once, then POSTs the names in chunks of at most CHUNK_SIZE,
    one at a time with a pause in between. Chunks already on disk are skipped.

    Returns:
        The path of every chunk response, in chunk order.
    """
    download_metadata(output_dir=output_dir, force=force)
    names = load_name_codes(output_dir)
    years = _load_years(output_dir)
    chunks = chunk_names(names)
    already = {p.name for p in load_cached_chunks(output_dir)}
    print(f"{len(names)} names in {len(chunks)} chunks of at most {CHUNK_SIZE}")

    results: list[Path] = []
    for index, chunk in enumerate(chunks):
        target = chunk_path(index, output_dir)
        if target.name in already and not force:
            print(f"Using local chunk {index}: {target}")
            results.append(target)
            continue
        results.append(download_chunk(chunk, years, index, output_dir=output_dir))
        if index + 1 < len(chunks):
            sleep(MIN_SECONDS_BETWEEN_CALLS)
    return results


def _load_years(output_dir: Optional[Path] = None) -> list[str]:
    """The Tid codes from the cached metadata, in metadata order."""
    path = metadata_path(output_dir)
    meta = json.loads(path.read_text(encoding="utf-8"))
    return _dimension_codes(meta, YEAR_DIMENSION, origin=path)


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