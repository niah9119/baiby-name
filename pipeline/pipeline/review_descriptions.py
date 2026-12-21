"""Review drafted origin-and-meaning texts: pick a sample, check error rates, load the approved.

Three steps, all offline (ADR 0001 admits LLM-written text only through a reviewed import):

1. ``select-sample`` picks a random, reproducible sample of drafts and writes it as JSON
   Lines with the draft text next to the facts and link it was written from, plus a
   ``verdict`` field for the reviewer.
2. After checking a sample against an independent source, fill in each ``verdict`` and run
   ``error-rate`` to get the error rate and its confidence interval.
3. Review every record (``approve`` or ``reject``, with a note), then ``load`` writes the
   approved ones to ``name_description``. Drafts, rejected and skipped records are never
   loaded, and names missing from ``given_name`` are reported, not created.

The loader is transactional and idempotent: all rows commit together or not at all, re-running
writes nothing twice, and text already in the database is left alone unless ``--overwrite``.
"""

import argparse
import json
import math
import random
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import sqlalchemy
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from .config import get_database_url
from .draft_descriptions import DRAFTS_PATH, DraftFile

# A name may have a text in several languages; only this one is reviewed and loaded.
DEFAULT_LANGUAGE = "en"

VERDICTS = {"correct", "wrong"}
DECISIONS = {"approve", "reject", "skip"}
REVIEW_STATUSES = VERDICTS | {"dubious"} | DECISIONS

# z for a two-sided 95% interval, so no statistics package is needed.
Z95 = 1.959964


# ---------------------------------------------------------------- sample


def select_sample(records: list[dict], count: int, seed: int, language: str = DEFAULT_LANGUAGE) -> list[dict]:
    """A deterministic random sample of records, in draft-file order.

    The same records and seed always give the same sample, whoever runs it and whatever order
    the records arrive in, so two people reviewing the same seed review the same names.
    """
    eligible = [r for r in records if r.get("status") == "draft" and r.get("language", language) == language]
    eligible.sort(key=lambda r: r["name"])
    seed = seed & 0xFFFFFFFF
    for index, record in enumerate(eligible):
        # Fixed-width keys keep the sort stable across Python versions (no SipRandomNode).
        rank = random.Random(f"{seed}:{index}:{record['name']}").randrange(2**32)
        eligible[index] = (rank, record)
    picked = [record for _, record in sorted(eligible, key=lambda pair: pair[0])[:count]]
    return sorted(picked, key=lambda r: r["name"])


def write_sample(records: list[dict], path: Path) -> None:
    """Write review records: the draft next to its facts, and a blank verdict."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for record in records:
            review = dict(record)
            review.pop("reason", None)
            review["verdict"] = None
            review["note"] = None
            f.write(json.dumps(review, ensure_ascii=False) + "\n")


def read_reviewed(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


# ---------------------------------------------------------------- error rate


def wilson_interval(k: int, n: int, z: float = Z95) -> tuple[float, float]:
    """Wilson score interval for k wrong out of n; well behaved at n = 0 and k = 0 or n."""
    if n == 0:
        return 0.0, 1.0
    p = k / n
    denominator = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denominator
    spread = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominator
    return max(0.0, centre - spread), min(1.0, centre + spread)


def error_rate(records: list[dict]) -> dict:
    """Error statistics for a reviewed sample.

    Only verdicts count; unreviewed records are reported separately and left out. A record is
    wrong when its verdict is ``wrong``, or it is ``dubious`` and the reviewer called it
    ``wrong`` in the note, since a dubious text that is wrong should count against the draft.
    """
    wrong = sum(r.get("verdict") == "wrong" or (r.get("verdict") == "dubious" and "wrong" in (r.get("note") or "").lower()) for r in records)
    checked = sum(r.get("verdict") in REVIEW_STATUSES for r in records)
    low, high = wilson_interval(wrong, checked)
    return {
        "total": len(records),
        "checked": checked,
        "unreviewed": len(records) - checked,
        "correct": checked - wrong,
        "wrong": wrong,
        "error_rate": wrong / checked if checked else None,
        "ci_low": low,
        "ci_high": high,
        "verdicts": dict(Counter(r.get("verdict") or "unreviewed" for r in records)),
    }


def format_error_rate(stats: dict) -> str:
    rate = "n/a" if stats["error_rate"] is None else f"{stats['error_rate']:.1%}"
    low = "n/a" if stats["error_rate"] is None else f"{stats['ci_low']:.1%}"
    high = "n/a" if stats["error_rate"] is None else f"{stats['ci_high']:.1%}"
    verdicts = ", ".join(f"{k}: {v}" for k, v in sorted(stats["verdicts"].items()))
    return (
        f"Checked {stats['checked']} of {stats['total']} records ({stats['unreviewed']} unreviewed).\n"
        f"Wrong: {stats['wrong']}, correct: {stats['correct']}.\n"
        f"Error rate: {rate} (95% confidence interval {low} - {high}).\n"
        f"Verdicts: {verdicts}"
    )


# ---------------------------------------------------------------- decisions


def decide(name: str, decision: str, drafts: DraftFile, note: Optional[str] = None) -> dict:
    """Mark one drafted record approved, rejected or skipped in the draft file."""
    if decision not in DECISIONS:
        raise ValueError(f"Unknown decision '{decision}'; use one of {sorted(DECISIONS)}")
    record = drafts.records.get(name)
    if record is None:
        raise KeyError(f"{name} has no draft record")
    if record["status"] != "draft":
        raise ValueError(f"{name} is '{record['status']}', not a draft, so it cannot be reviewed")
    record["status"] = decision
    record["reviewed_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    record["review_note"] = note
    drafts.save(record)
    return record


def format_load_report(report: dict) -> str:
    lines = [
        f"Loaded {report['loaded']} new, {report['overwritten']} overwritten.",
        f"Skipped {report['skipped_existing']} already in the database, "
        f"{report['skipped_not_approved']} not approved.",
        f"Unmatched (no row in given_name, not created): {len(report['unmatched'])}"
        + (f" - {', '.join(report['unmatched'][:20])}{' ...' if len(report['unmatched']) > 20 else ''}" if report["unmatched"] else ""),
    ]
    if report["unusable"]:
        lines.append("Unusable approved records:" + "".join(f"\n  {n}: {why}" for n, why in report["unusable"]))
    return "\n".join(lines)


def decide_all(names: list[str], decision: str, drafts: DraftFile, note: Optional[str] = None) -> dict[str, int]:
    """Apply ``decide`` to every name, reporting rather than stopping at the first problem."""
    counts = {"done": 0, "missing": 0, "not a draft": 0}
    for name in names:
        if name not in drafts.records:
            counts["missing"] += 1
            print(f"{name}: missing, no draft record", flush=True)
        elif drafts.records[name]["status"] != "draft":
            counts["not a draft"] += 1
            print(f"{name}: not a draft ('{drafts.records[name]['status']}')", flush=True)
        else:
            decide(name, decision, drafts, note)
            counts["done"] += 1
    return counts


# ---------------------------------------------------------------- load


def existing_texts(conn, language: str) -> dict[str, dict]:
    rows = conn.execute(
        text(
            """
            SELECT g.name, d.text, d.source_url
            FROM name_description d JOIN given_name g ON g.id = d.given_name_id
            WHERE d.language = :language
            """
        ),
        {"language": language},
    ).all()
    return {name: {"text": t, "source_url": u} for name, t, u in rows}


def load_descriptions(
    records: list[dict],
    db_url: str,
    language: str = DEFAULT_LANGUAGE,
    overwrite: bool = False,
) -> dict:
    """Write approved records to ``name_description`` in one transaction.

    Only records whose status is ``approve`` are considered; everything else is skipped. A
    name with no row in ``given_name`` is reported as unmatched and not created. Anything
    already in the database is skipped, unless ``overwrite`` is set. The whole load commits
    at once, so a failure anywhere leaves the database exactly as it was.
    """
    engine = sqlalchemy.create_engine(db_url)
    now = datetime.now(timezone.utc)
    approved = [r for r in records if r.get("status") == "approve"]
    report = {
        "loaded": 0,
        "overwritten": 0,
        "skipped_not_approved": sum(r.get("status") != "approve" for r in records),
        "skipped_existing": 0,
        "unmatched": [],
        "unusable": [],
    }

    with engine.begin() as conn:
        known = {name for (name,) in conn.execute(text("SELECT name FROM given_name"))}
        # Snapshot of what is already stored; loading never changes it within one run.
        stored = existing_texts(conn, language)
        table = sqlalchemy.Table(
            "name_description", sqlalchemy.MetaData(), autoload_with=conn, resolve_fks=False
        )
        for record in approved:
            name, lang = record["name"], record.get("language", language)
            if lang != language:
                report["unusable"].append((name, f"language '{lang}', not '{language}'"))
            elif name not in known:
                report["unmatched"].append(name)
            elif not record.get("text") or not record.get("source_url") or not record.get("source_licence"):
                report["unusable"].append((name, "approved record has no text, source or licence"))
            elif name in stored and not overwrite:
                # Reviewed text stays until a reviewer says to replace it.
                report["skipped_existing"] += 1
            else:
                # An existing row is replaced in place; created_at stays as it was.
                overwrite_existing = name in stored
                row = {
                    "given_name_id": conn.execute(
                        text("SELECT id FROM given_name WHERE name = :name"), {"name": name}
                    ).scalar_one(),
                    "language": lang,
                    "text": record["text"],
                    "source_url": record["source_url"],
                    "source_licence": record["source_licence"],
                    "reviewed_at": now,
                }
                conn.execute(
                    pg_insert(table)
                    .values(**row)
                    .on_conflict_do_update(
                        index_elements=["given_name_id", "language"],
                        set_={
                            c: sqlalchemy.literal(row[c])
                            for c in ("text", "source_url", "source_licence", "reviewed_at")
                        },
                    )
                )
                report["overwritten" if overwrite_existing else "loaded"] += 1
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Review drafted origin and meaning texts")
    sub = parser.add_subparsers(dest="command", required=True)

    s = sub.add_parser("select-sample", help="Write a random, reproducible review sample")
    s.add_argument("--drafts", type=Path, default=DRAFTS_PATH)
    s.add_argument("--output", type=Path, required=True)
    s.add_argument("--count", type=int, default=100)
    s.add_argument("--seed", type=int, required=True, help="Same seed, same sample")

    e = sub.add_parser("error-rate", help="Error rate of a reviewed sample")
    e.add_argument("--reviewed", type=Path, required=True)

    d = sub.add_parser("decide", help="Approve, reject or skip names in the draft file")
    d.add_argument("--drafts", type=Path, default=DRAFTS_PATH)
    d.add_argument("names", nargs="+")
    d.add_argument("decision", choices=sorted(DECISIONS))
    d.add_argument("--note")

    l = sub.add_parser("load", help="Write approved records to name_description")
    l.add_argument("--drafts", type=Path, default=DRAFTS_PATH)
    l.add_argument("--db-url")
    l.add_argument("--language", default=DEFAULT_LANGUAGE)
    l.add_argument("--overwrite", action="store_true", help="Replace text already in the database")

    args = parser.parse_args()

    if args.command == "select-sample":
        drafts = DraftFile(args.drafts)
        sample = select_sample(list(drafts.records.values()), args.count, args.seed)
        write_sample(sample, args.output)
        print(f"Sampled {len(sample)} of {len(drafts.records)} records (seed {args.seed}) to {args.output}")
    elif args.command == "error-rate":
        print(format_error_rate(error_rate(read_reviewed(args.reviewed))))
    elif args.command == "decide":
        counts = decide_all(args.names, args.decision, DraftFile(args.drafts), args.note)
        print(f"Done: {counts["done"]} recorded as {args.decision}, {counts['not a draft']} not a draft, {counts['missing']} missing")
    elif args.command == "load":
        print(format_load_report(load_descriptions(
            list(DraftFile(args.drafts).records.values()),
            args.db_url or get_database_url(),
            args.language,
            args.overwrite,
        )))


if __name__ == "__main__":
    main()