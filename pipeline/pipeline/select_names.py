"""Choose which given names get a description, from the canonical statistics CSVs.

Counts are never compared between countries: the USA alone would fill the list. Names are
ranked within each (country, sex) group instead, and a name is as important as its best
rank in any group. The list therefore takes every group's number 1, then every number 2,
and so on until the limit is reached.
"""

from pathlib import Path
from typing import Iterable

import pandas as pd

from .config import OUTPUT_DIR

DEFAULT_LIMIT = 2000
# Babies named before this are rarely the reason a parent looks a name up today.
DEFAULT_SINCE = 1980


def canonical_csvs(directory: Path = OUTPUT_DIR) -> list[Path]:
    """All canonical statistics files in a directory."""
    return sorted(directory.glob("*_canonical.csv"))


def select_names(
    paths: Iterable[Path], limit: int = DEFAULT_LIMIT, since: int = DEFAULT_SINCE
) -> list[str]:
    """Return the most common names, best rank first. Same input, same list."""
    paths = list(paths)
    if not paths:
        raise FileNotFoundError("No *_canonical.csv files to choose names from")

    stats = pd.concat(
        # keep_default_na: "Nan" and "Null" style names must not be read as missing values
        (pd.read_csv(p, keep_default_na=False, dtype={"name": str}) for p in paths),
        ignore_index=True,
    )
    stats = stats[stats["year"] >= since]

    totals = stats.groupby(["country", "sex", "name"], as_index=False)["count"].sum()
    totals["rank"] = totals.groupby(["country", "sex"])["count"].rank(
        method="min", ascending=False
    )
    best = totals.groupby("name").agg(best=("rank", "min"), groups=("rank", "size"))
    # Ties go to names used in more groups, then alphabetically so the order is stable.
    best = best.reset_index().sort_values(
        ["best", "groups", "name"], ascending=[True, False, True]
    )
    return best["name"].head(limit).tolist()
