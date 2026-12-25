"""Draft short origin-and-meaning texts for the most common names, for human review.

Writes one JSON record per name to a JSON Lines file. Nothing here touches the database:
ADR 0001 lets LLM-written content in only through a reviewed import.

The LLM only rewords facts taken from Wiktionary. It is not called for a name without
usable facts, and a draft that mentions something the facts do not is rejected. A missing
text is fine; a confidently wrong one is not.
"""

import argparse
import json
import os
import re
import unicodedata
from pathlib import Path
from typing import Callable, Iterable, Optional

import requests

from .config import OUTPUT_DIR
from .fetch_wiktionary import LICENCE, NameFacts, WiktionaryClient, gather_facts
from .select_names import DEFAULT_LIMIT, DEFAULT_SINCE, canonical_csvs, select_names

DRAFTS_PATH = OUTPUT_DIR.parent / "descriptions" / "drafts.jsonl"
LLM_ENDPOINT = os.environ.get("LLM_ENDPOINT", "http://localhost:8000/v1/chat/completions")
LLM_MODEL = os.environ.get("LLM_MODEL", "qwen4-35b-a3b")
LLM_API_KEY = os.environ.get("LLM_API_KEY", "dummy")

ATTEMPTS = 3

SYSTEM_PROMPT = """\
You write short, factual texts about given names for parents choosing a baby name.

Use ONLY the facts you are given. You know nothing else about names: if a fact is not in
the list, leave it out. Never guess a meaning, date, country or person.

- Write 1 to 4 plain sentences in English, 90 words at most. With few facts, write one.
- Start with the name. Cover its origin and meaning first, then history, variants and
  nicknames, but only those the facts mention.
- The meaning is what parents want to know most. If the facts give the meaning of the name,
  of the name it comes from, or of the parts either is built from, always include it. If
  they give none, do not mention that.
- A reference to a book, chapter or Bible version is not a meaning, even in quotes.
- If the facts give more than one origin or meaning, or call one possible or uncertain, say
  so. Never present one of several as the only one.
- The facts under the name itself come first. Facts under other names only explain where
  the name comes from; say which name they belong to. Ignore any that contradict the
  name's own facts or describe a different word.
- The facts are grouped by language in [brackets]. If the languages give the name
  different origins, say so rather than merging them.
- Put the meaning of a word in double quotes, copied exactly from the facts. Use quotes for
  nothing else: reword definitions instead of quoting them.
- Add nothing of your own: no conclusions, associations, explanations of words, or
  strengthening words such as "long" or "always".
- Write for parents, not linguists. Say "related to" instead of "doublet" or "cognate", and
  leave out surnames and trivia. Never print a reconstructed root (marked with *), but do
  give its meaning: from Germanic words meaning "loud; famous" and "battle".
- Say nothing about how popular the name is now; that goes out of date. Past decades are fine.
- Do not mention well-known people, Wiktionary or these instructions.
- Reply with the text only. If the facts do not say where the name comes from, reply SKIP.
"""

# A country and its language may stand in for each other; nothing else may.
_SAME = [
    {"sweden", "swedish"},
    {"denmark", "danish"},
    {"norway", "norwegian"},
    {"england", "english"},
]
_QUOTED = re.compile(r"[\"“]([^\"”]+)[\"”]")
# The model answering us rather than writing for parents: "The facts give no meaning."
_COMMENT = re.compile(r"\bfacts\b|\bno meaning is given\b|\bavailable information\b", re.IGNORECASE)


class LlmError(RuntimeError):
    """The model could not be reached or gave no usable reply. Says nothing about the name."""


def ask_llm(messages: list[dict]) -> str:
    """Send a chat request and return the reply text."""
    try:
        response = requests.post(
            LLM_ENDPOINT,
            headers={"Authorization": f"Bearer {LLM_API_KEY}"},
            json={
                "model": LLM_MODEL,
                "messages": messages,
                "temperature": 0,
                "max_tokens": 4000,
            },
            timeout=300,
        )
        response.raise_for_status()
        choice = response.json()["choices"][0]
        content = choice["message"].get("content")
    except (requests.RequestException, ValueError, KeyError, IndexError) as exc:
        raise LlmError(f"LLM request to {LLM_ENDPOINT} failed: {exc}") from exc
    if not content or choice.get("finish_reason") == "length":
        raise LlmError(f"LLM gave no complete reply (finish_reason={choice.get('finish_reason')})")
    return content.strip()


def _normalise(text: str) -> str:
    text = unicodedata.normalize("NFC", text).casefold().replace("’", "'")
    return " ".join(text.split())


def _words(text: str) -> set[str]:
    words = set(re.findall(r"[^\W\d_]+|\d+", _normalise(text)))
    for group in _SAME:
        if words & group:
            words |= group
    return words


def unsupported(text: str, name: str, facts: Iterable[str]) -> list[str]:
    """Names, numbers and quoted meanings in a text that do not occur in its facts.

    Catches invented people, places, languages, dates and glosses. It cannot catch a false
    statement built only from words in the facts, which is why a human still reviews.
    """
    source = " ".join(facts)
    known = _words(source) | _words(name)
    problems = []
    for match in re.finditer(r"[^\W\d_]+|\d+", text):
        word = match.group()
        if not (word[0].isupper() or word[0].isdigit()):
            continue
        before = text[: match.start()].rstrip(" \"“(")
        starts_sentence = not before or before[-1] in ".!?:"
        if starts_sentence and not word[0].isdigit():
            continue  # capitalised only because of its position
        if not _words(word) & known:
            problems.append(word)
    plain_source = _normalise(source)
    for quoted in _QUOTED.findall(text):
        if _normalise(quoted).strip(" .,;") not in plain_source:
            problems.append(f'"{quoted}"')
    return problems


def has_comment(text: str, name: str) -> bool:
    """Whether the reply holds more than the text itself, such as a remark on the request.

    A text is one paragraph that starts with the name, as the prompt asks. A reply that argues
    with a correction starts with something else, and often gives the text in a second paragraph.
    """
    return (
        "\n" in text
        or not _normalise(text).startswith(_normalise(name))
        or bool(_COMMENT.search(text))
    )


def gives_meaning(text: str, meanings: Iterable[str]) -> bool:
    """Whether the text quotes at least one of the meanings, or part of one."""
    known = [_normalise(m) for m in meanings]
    quoted = [_normalise(q).strip(" .,;") for q in _QUOTED.findall(text)]
    return any(q and q in m for q in quoted for m in known)


def draft_text(
    name: str, pages: list[NameFacts], llm: Callable[[list[dict]], str]
) -> tuple[Optional[str], str]:
    """Return (text, ""), or (None, reason) when no trustworthy text could be written."""
    listing = "\n\n".join(
        f"Facts under {page.title}:\n" + "\n".join(f"- {fact}" for fact in page.facts)
        for page in pages
    )
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"Name: {name}\n\n{listing}"},
    ]
    allowed = [fact for page in pages for fact in [page.title, *page.facts]]
    meanings = [meaning for page in pages for meaning in page.meanings]
    reason = ""
    for _ in range(ATTEMPTS):
        text = llm(messages)
        if text.strip(" .").upper() == "SKIP":
            return None, "model found no origin in the facts"
        problems = unsupported(text, name, allowed)
        if has_comment(text, name):
            reason = "draft contains a comment by the model"
            request = (
                "Reply with the text for parents only: one paragraph that starts with the name. "
                "Do not comment on the request, the facts or what they lack."
            )
        elif problems:
            reason = "draft not supported by the facts: " + ", ".join(problems)
            request = f"These are not in the facts: {', '.join(problems)}. Write the text again without them."
        elif meanings and not gives_meaning(text, meanings):
            reason = "draft leaves out the meaning"
            request = (
                "The text does not say what the name means. The facts give these meanings: "
                + ", ".join(f'"{m}"' for m in dict.fromkeys(meanings))
                + ". Write the text again with those that explain this name, in double quotes."
            )
        else:
            return text, ""
        messages = messages + [
            {"role": "assistant", "content": text},
            {"role": "user", "content": request},
        ]
    return None, reason


def build_record(
    name: str, client: WiktionaryClient, llm: Callable[[list[dict]], str], model: str
) -> dict:
    """Research and draft one name."""
    pages = gather_facts(name, client)
    record = {
        "name": name,
        "language": "en",
        "status": "skipped",
        "reason": "no given-name entry with an origin in Wiktionary",
        "text": None,
        "has_meaning": False,
        "source_url": pages[0].url if pages else None,
        "source_licence": LICENCE if pages else None,
        "sources": [{"title": p.title, "url": p.url, "facts": p.facts} for p in pages],
        "model": None,
    }
    if pages:
        text, reason = draft_text(name, pages, llm)
        record.update(
            status="draft" if text else "skipped",
            reason=reason or None,
            text=text,
            has_meaning=bool(text) and gives_meaning(text, [m for p in pages for m in p.meanings]),
            model=model,
        )
    return record


# Statuses a reviewer gives a draft (review_descriptions.py). Drafting never replaces these.
DECISIONS = ("approve", "reject")


class DraftFile:
    """A JSON Lines file holding at most one record per name."""

    def __init__(self, path: Path):
        self.path = path
        self.records: dict[str, dict] = {}
        if not path.exists():
            return
        lines = path.read_text(encoding="utf-8").splitlines()
        for number, line in enumerate(lines, start=1):
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                if number < len(lines):
                    raise ValueError(f"{path}:{number} is not valid JSON") from None
                # A run killed mid-write leaves half a last line. Drop it and redo that name.
                self._rewrite()
                break
            self.records[record["name"]] = record

    def save(self, record: dict) -> None:
        replacing = record["name"] in self.records
        self.records[record["name"]] = record
        if replacing:
            self._rewrite()
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    def save_all(self, records: Iterable[dict]) -> None:
        """Save many records in one write, so an interruption leaves all or none of them."""
        self.records.update({r["name"]: r for r in records})
        self._rewrite()

    def _rewrite(self) -> None:
        temp = self.path.with_suffix(".tmp")
        temp.write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in self.records.values()),
            encoding="utf-8",
        )
        temp.replace(self.path)


def draft_all(
    names: Iterable[str],
    drafts: DraftFile,
    client: WiktionaryClient,
    llm: Callable[[list[dict]], str] = ask_llm,
    model: str = LLM_MODEL,
    redo: bool = False,
) -> dict[str, int]:
    """Draft every name that has no record yet. Stops on the first network or LLM failure.

    ``redo`` also replaces existing records, except those a reviewer has decided on.
    """
    counts = {"draft": 0, "skipped": 0, "kept": 0, "no meaning": 0}
    for name in names:
        existing = drafts.records.get(name)
        if existing and (not redo or existing["status"] in DECISIONS):
            counts["kept"] += 1
            continue
        record = build_record(name, client, llm, model)
        drafts.save(record)
        counts[record["status"]] += 1
        counts["no meaning"] += record["status"] == "draft" and not record["has_meaning"]
        reason = f" ({record['reason']})" if record["reason"] else ""
        print(f"{name}: {record['status']}{reason}", flush=True)
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description="Draft origin and meaning texts for review")
    parser.add_argument("names", nargs="*", help="Only these names (default: the most common)")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="How many names")
    parser.add_argument("--since", type=int, default=DEFAULT_SINCE, help="First year counted")
    parser.add_argument("--stats-dir", type=Path, default=OUTPUT_DIR, help="Canonical CSVs")
    parser.add_argument("--output", type=Path, default=DRAFTS_PATH)
    parser.add_argument("--redo", action="store_true", help="Replace existing records, except approved and rejected ones")
    args = parser.parse_args()

    names = args.names or select_names(canonical_csvs(args.stats_dir), args.limit, args.since)
    counts = draft_all(names, DraftFile(args.output), WiktionaryClient(), redo=args.redo)
    print(
        f"Done: {counts['draft']} drafted ({counts['no meaning']} without a meaning, as Wiktionary "
        f"gives none), {counts['skipped']} skipped, "
        f"{counts['kept']} already done. Review file: {args.output}"
    )


if __name__ == "__main__":
    main()
