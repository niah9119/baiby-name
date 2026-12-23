"""Review drafted origin and meaning texts, and load the approved ones into the database.

ADR 0001 admits LLM-written text only through an offline, human-reviewed import. This is it:

1. ``select-sample`` writes a random, reproducible sample of drafts for a person to check.
2. ``error-rate`` reports how many of the checked texts were wrong.
3. ``apply-sample`` approves or rejects the sampled drafts as marked, and ``approve-rest``
   approves the others once a person has decided the error rate is good enough. ``decide``
   sets or changes the decision for single names.
4. ``load`` writes the approved texts to ``name_description``.

Decisions live in the draft file, so nothing touches the database until ``load``.
"""

import argparse
import json
import math
import random
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Optional

import sqlalchemy
from sqlalchemy import text

from .config import get_database_url
from .draft_descriptions import DECISIONS, DRAFTS_PATH, DraftFile

# The only language drafted so far.
LANGUAGE = "en"

VERDICTS = ("correct", "wrong")

# z for a two-sided 95% interval, so no statistics package is needed.
Z95 = 1.959964


class ReviewError(Exception):
    """Something the reviewer has to put right before the command can go on."""


# ---------------------------------------------------------------- sample


def select_sample(records: Iterable[dict], count: int, seed: int) -> list[dict]:
    """A random sample of the undecided drafts, sorted by name.

    A name's place in the draw depends only on the seed and the name, so adding or deciding
    a few drafts changes only a few names in the sample.
    """
    drafts = [r for r in records if r["status"] == "draft" and r["language"] == LANGUAGE]
    drafts.sort(key=lambda r: (random.Random(f"{seed}:{r['name']}").random(), r["name"]))
    return sorted(drafts[:count], key=lambda r: r["name"])


def write_sample(records: list[dict], path: Path) -> None:
    """Write the texts with their facts and room for a verdict. Never replaces a file."""
    sample = [
        {
            "name": r["name"],
            "text": r["text"],
            "source_url": r["source_url"],
            "sources": r["sources"],
            "verdict": None,
            "note": None,
        }
        for r in records
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(path, "x", encoding="utf-8") as f:
            f.write(json.dumps(sample, ensure_ascii=False, indent=2) + "\n")
    except FileExistsError:
        raise ReviewError(f"{path} already exists and may hold verdicts; choose another name") from None


def read_sample(path: Path) -> list[dict]:
    """Read a sample back, refusing any verdict that is not one of ``VERDICTS`` or null."""
    try:
        sample = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ReviewError(f"{path} is not valid JSON: {e}") from None
    bad = [f"{r['name']}: {r['verdict']!r}" for r in sample if r["verdict"] not in (None, *VERDICTS)]
    if bad:
        raise ReviewError(f"Verdicts must be {' or '.join(VERDICTS)}, or null: " + ", ".join(bad))
    return sample


# ---------------------------------------------------------------- error rate


def wilson_interval(wrong: int, checked: int) -> tuple[float, float]:
    """95% Wilson score interval, which stays meaningful at zero errors."""
    p = wrong / checked
    denominator = 1 + Z95**2 / checked
    centre = (p + Z95**2 / (2 * checked)) / denominator
    spread = Z95 * math.sqrt(p * (1 - p) / checked + Z95**2 / (4 * checked**2)) / denominator
    return max(0.0, centre - spread), min(1.0, centre + spread)


def format_error_rate(sample: list[dict]) -> str:
    """The error rate among the checked texts; unchecked ones are counted but left out."""
    verdicts = Counter(r["verdict"] for r in sample)
    wrong, checked = verdicts["wrong"], verdicts["wrong"] + verdicts["correct"]
    lines = [f"Checked {checked} of {len(sample)}: {verdicts['correct']} correct, {wrong} wrong."]
    if checked:
        low, high = wilson_interval(wrong, checked)
        lines.append(f"Error rate: {wrong / checked:.1%} (95% confidence interval {low:.1%} - {high:.1%}).")
    else:
        lines.append("Error rate: none yet, nothing is checked.")
    return "\n".join(lines)


# ---------------------------------------------------------------- decisions


def _decided(record: dict, status: str, note: Optional[str]) -> dict:
    """A copy of the record with the decision on it, or without one if it is a draft again."""
    result = {k: v for k, v in record.items() if k not in ("reviewed_at", "review_note")}
    result["status"] = status
    if status in DECISIONS:
        result["reviewed_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        result["review_note"] = note
    return result


def decide(names: list[str], status: str, drafts: DraftFile, note: Optional[str] = None) -> None:
    """Set or change the decision for these names: all of them, or none if one can't be."""
    problems = []
    for name in names:
        record = drafts.records.get(name)
        if record is None:
            problems.append(f"{name} has no record")
        elif record["status"] == "skipped":
            problems.append(f"{name} was skipped and has no text")
    if problems:
        raise ReviewError("Nothing changed: " + "; ".join(problems))
    drafts.save_all([_decided(drafts.records[name], status, note) for name in names])


def apply_sample(sample: list[dict], drafts: DraftFile) -> dict:
    """Approve the drafts marked correct and reject those marked wrong.

    A name that is already decided keeps its decision, and a text that is no longer the one
    the reviewer read is left alone; both are reported.
    """
    report = {"approve": 0, "reject": 0, "unchecked": 0, "already decided": [], "text changed": []}
    decided = []
    for entry in sample:
        record = drafts.records.get(entry["name"])
        if entry["verdict"] is None:
            report["unchecked"] += 1
        elif record is None or record["text"] != entry["text"]:
            report["text changed"].append(entry["name"])
        elif record["status"] in DECISIONS:
            report["already decided"].append(entry["name"])
        else:
            status = "approve" if entry["verdict"] == "correct" else "reject"
            decided.append(_decided(record, status, entry["note"]))
            report[status] += 1
    drafts.save_all(decided)
    return report


def approve_rest(sample: list[dict], drafts: DraftFile) -> int:
    """Approve every remaining draft on the strength of a fully checked and applied sample."""
    if not sample:
        raise ReviewError("The sample is empty")
    unchecked = [r["name"] for r in sample if r["verdict"] is None]
    if unchecked:
        raise ReviewError(f"{len(unchecked)} sampled texts have no verdict: {_some(unchecked)}")
    undecided = [r["name"] for r in sample if drafts.records.get(r["name"], {}).get("status") == "draft"]
    if undecided:
        raise ReviewError(
            f"{len(undecided)} sampled names are still drafts: {_some(undecided)}. "
            "Run apply-sample, and decide any it leaves"
        )
    wrong = sum(r["verdict"] == "wrong" for r in sample)
    note = f"not read; approved on a sample with {wrong} wrong of {len(sample)}"
    rest = [r for r in drafts.records.values() if r["status"] == "draft"]
    drafts.save_all([_decided(r, "approve", note) for r in rest])
    return len(rest)


def _some(names: list[str]) -> str:
    return ", ".join(names[:20]) + (" ..." if len(names) > 20 else "")


# ---------------------------------------------------------------- load


def load_descriptions(
    records: Iterable[dict], db_url: str, overwrite: bool = False, remove_rejected: bool = False
) -> dict:
    """Write the approved records to ``name_description``, all in one transaction."""
    report = {
        "loaded": 0,
        "overwritten": 0,
        "unchanged": 0,
        "kept": [],
        "not approved": 0,
        "unmatched": [],
        "unusable": [],
        "rejected but stored": [],
        "removed": 0,
    }
    with sqlalchemy.create_engine(db_url).begin() as conn:
        name_ids = {name: id_ for name, id_ in conn.execute(text("SELECT name, id FROM given_name"))}
        stored = {
            row.given_name_id: (row.text, row.source_url, row.source_licence, row.reviewed_at)
            for row in conn.execute(
                text("SELECT * FROM name_description WHERE language = :language"), {"language": LANGUAGE}
            )
        }
        for record in records:
            name, name_id = record["name"], name_ids.get(record["name"])
            if record["status"] != "approve":
                report["not approved"] += 1
                # An older, approved text may be stored for a name whose new draft was rejected.
                if record["status"] == "reject" and name_id in stored and stored[name_id][0] == record["text"]:
                    if remove_rejected:
                        conn.execute(
                            text("DELETE FROM name_description WHERE given_name_id = :id AND language = :language"),
                            {"id": name_id, "language": LANGUAGE},
                        )
                        report["removed"] += 1
                    else:
                        report["rejected but stored"].append(name)
                continue
            missing = [k for k in ("text", "source_url", "source_licence", "reviewed_at") if not record.get(k)]
            if record["language"] != LANGUAGE:
                report["unusable"].append(f"{name} (language {record['language']})")
                continue
            if missing:
                report["unusable"].append(f"{name} (no {', '.join(missing)})")
                continue
            if name_id is None:
                report["unmatched"].append(name)
                continue
            reviewed_at = datetime.fromisoformat(record["reviewed_at"])
            row = (record["text"], record["source_url"], record["source_licence"], reviewed_at)
            if stored.get(name_id) == row:
                report["unchanged"] += 1
                continue
            if name_id in stored and not overwrite:
                report["kept"].append(name)
                continue
            conn.execute(
                text(
                    """
                    INSERT INTO name_description
                        (given_name_id, language, text, source_url, source_licence, reviewed_at)
                    VALUES (:id, :language, :text, :source_url, :source_licence, :reviewed_at)
                    ON CONFLICT (given_name_id, language) DO UPDATE SET
                        text = EXCLUDED.text, source_url = EXCLUDED.source_url,
                        source_licence = EXCLUDED.source_licence, reviewed_at = EXCLUDED.reviewed_at
                    """
                ),
                {
                    "id": name_id,
                    "language": LANGUAGE,
                    "text": record["text"],
                    "source_url": record["source_url"],
                    "source_licence": record["source_licence"],
                    "reviewed_at": reviewed_at,
                },
            )
            report["overwritten" if name_id in stored else "loaded"] += 1
    return report


def format_load_report(report: dict) -> str:
    lines = [
        f"Loaded {report['loaded']} new, {report['overwritten']} overwritten, {report['removed']} removed.",
        f"Skipped {report['not approved']} not approved, {report['unchanged']} already loaded.",
    ]
    for key, meaning in (
        ("kept", "Database has another version, kept (--overwrite replaces it)"),
        ("unmatched", "Unmatched, no such name in given_name"),
        ("unusable", "Approved but unusable"),
        ("rejected but stored", "Rejected but still in the database (--remove-rejected deletes it)"),
    ):
        if report[key]:
            lines.append(f"{meaning}: {len(report[key])} - {_some(report[key])}")
    return "\n".join(lines)


# ---------------------------------------------------------------- command line


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Review and load origin and meaning texts")
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name: str, help: str, drafts: bool = True, sample: bool = False) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=help)
        if drafts:
            sub.add_argument("--drafts", type=Path, default=DRAFTS_PATH)
        if sample:
            sub.add_argument("--sample", type=Path, required=True, help="File written by select-sample")
        return sub

    select = command("select-sample", "Write a random, reproducible sample to check")
    select.add_argument("--output", type=Path, required=True)
    select.add_argument("--count", type=int, default=100)
    select.add_argument("--seed", type=int, required=True)

    command("error-rate", "Report the error rate of a checked sample", drafts=False, sample=True)
    command("apply-sample", "Approve or reject the sampled drafts as marked", sample=True)
    command("approve-rest", "Approve all remaining drafts, given a checked sample", sample=True)

    single = command("decide", "Set or change the decision for single names")
    single.add_argument("decision", choices=[*DECISIONS, "draft"], help="draft takes a decision back")
    single.add_argument("names", nargs="+")
    single.add_argument("--note")

    load = command("load", "Write the approved texts to the database")
    load.add_argument("--db-url", help="Default: DATABASE_URL")
    load.add_argument("--overwrite", action="store_true", help="Replace differing text already stored")
    load.add_argument("--remove-rejected", action="store_true", help="Delete stored text since rejected")
    return parser


def _run(args: argparse.Namespace) -> str:
    if args.command == "error-rate":
        return format_error_rate(read_sample(args.sample))

    if not args.drafts.exists():
        raise ReviewError(f"No draft file at {args.drafts}")
    drafts = DraftFile(args.drafts)
    if args.command == "select-sample":
        sample = select_sample(drafts.records.values(), args.count, args.seed)
        write_sample(sample, args.output)
        return f"Wrote {len(sample)} drafts to check to {args.output}"
    if args.command == "apply-sample":
        report = apply_sample(read_sample(args.sample), drafts)
        lines = [f"{report['approve']} approved, {report['reject']} rejected, {report['unchecked']} not checked."]
        for key in ("already decided", "text changed"):
            if report[key]:
                lines.append(f"Left alone, {key}: {len(report[key])} - {_some(report[key])}")
        return "\n".join(lines)
    if args.command == "approve-rest":
        sample = read_sample(args.sample)
        return f"Approved {approve_rest(sample, drafts)} remaining drafts.\n{format_error_rate(sample)}"
    if args.command == "decide":
        decide(args.names, args.decision, drafts, args.note)
        return f"{len(args.names)} set to {args.decision}."
    return format_load_report(
        load_descriptions(
            drafts.records.values(), args.db_url or get_database_url(), args.overwrite, args.remove_rejected
        )
    )


def main() -> None:
    parser = _parser()
    try:
        print(_run(parser.parse_args()))
    except ReviewError as e:
        parser.exit(1, f"{e}\n")


if __name__ == "__main__":
    main()
