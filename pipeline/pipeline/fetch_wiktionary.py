"""Fetch what English Wiktionary says about the origin of a given name.

Wiktionary text is licensed CC BY-SA 4.0: anything adapted from it needs attribution and
the same licence, so every page keeps a permanent link to the revision that was read.

One page holds every word with that spelling in every language. Only senses that
Wiktionary itself labels "given name" are used; surnames, places and ordinary words with
the same spelling are ignored.
"""

import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import quote

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .config import OUTPUT_DIR

API_URL = "https://en.wiktionary.org/w/api.php"
LICENCE = "CC BY-SA 4.0"
RAW_DIR = OUTPUT_DIR.parent / "wiktionary" / "raw"

# Wikimedia asks automated clients to identify themselves. Deliberately generic: set the
# variable to add contact details rather than committing anyone's address here.
USER_AGENT = os.environ.get("WIKIMEDIA_USER_AGENT", "given-name-etymology-import/0.1")
# Wiktionary answered 429 after 15-20 requests a minute when this was written (2026-12-13).
REQUEST_INTERVAL_SECONDS = 4.0

# The languages of the five countries. The same spelling can be an unrelated name in
# another language, so other sections are not evidence about the name our users see.
LANGUAGES = (
    "English",
    "Swedish",
    "Danish",
    "Norwegian",
    "Norwegian Bokmål",
    "Norwegian Nynorsk",
)

_HEADING = re.compile(r"^(={2,6})\s*(.+?)\s*\1$")
_GIVEN_NAME = re.compile(r"\bgiven name\b", re.IGNORECASE)
_PLACEHOLDER = re.compile(r"\(This etymology is missing or incomplete\.[^)]*\)")
# A sentence the editors themselves doubt: "... . (Can this(+) etymology be sourced?)".
_DOUBTED = re.compile(r"[^.]*\.?\s*\(\s*Can (?:this|we)\b[^?]*\?\s*\)")
_KEPT_HEADINGS = {"Usage notes", "Related terms", "Alternative forms"}
# "variant of Niklas", "equivalent to English Nicholas", "From German Niklas."
_REFERENCE = re.compile(
    r"(?:(?:variant|form|spelling|diminutive|feminine|masculine|equivalent)\s+(?:of|to)"
    r"|\b[Ff]rom|\b[Bb]orrowed from)\s+"
    r"(?:the\s+)?(?:(?:male|female)\s+)?(?:(?:given\s+)?name\s+)?"
    r"(?:(?:English|Swedish|Danish|Norwegian|German|French|Dutch)\s+)?"
    r"([A-ZÅÄÖÆØÉ][\w'’-]+)(?=\s*(?:[.,;)\[(]|$))"
)
# "from Irish," names a language, but Irish, Danish and English also have given-name pages.
_NOT_REFERENCES = set(
    "Arabic Aramaic Bible Breton Catalan Celtic Cornish Czech Danish Dutch English Faroese "
    "Finnish Frankish French Gaelic Galician German Germanic Greek Hawaiian Hebrew Hindi "
    "Hungarian Icelandic Irish Italian Japanese Latin Lithuanian Norman Norse Norwegian "
    "Persian Polish Portuguese Punjabi Romanian Russian Sami Sanskrit Scots Scottish Slavic "
    "Spanish Swedish Turkish Ukrainian Urdu Welsh Yiddish".split()
)
# Wording that says where a name comes from, as opposed to "of modern usage".
_ORIGIN = re.compile(
    r"\b(from|variant of|form of|spelling of|equivalent to|diminutive of|clipping of)\b",
    re.IGNORECASE,
)


@dataclass
class NameFacts:
    """The origin facts found for one spelling, and where they came from."""

    title: str
    url: str
    facts: list[str] = field(default_factory=list)
    has_origin: bool = False
    references: list[str] = field(default_factory=list)


def _session() -> requests.Session:
    session = requests.Session()
    session.headers["User-Agent"] = USER_AGENT
    retry = Retry(total=4, backoff_factor=2, status_forcelist=(429, 500, 502, 503, 504))
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session


class WiktionaryClient:
    """Fetches pages at most once, pausing between real requests."""

    def __init__(
        self,
        cache_dir: Path = RAW_DIR,
        session: Optional[requests.Session] = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.cache_dir = cache_dir
        self.session = session or _session()
        self.sleep = sleep

    def page(self, title: str) -> Optional[dict]:
        """Return {title, revid, extract}, or None when Wiktionary has no such page."""
        path = self.cache_dir / f"{quote(title, safe='')}.json"
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
        else:
            data = self._download(title)
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            temp.replace(path)

        page = data["query"]["pages"][0]
        if page.get("missing") or not page.get("extract"):
            return None
        return {
            "title": page["title"],
            "revid": page["revisions"][0]["revid"],
            "extract": page["extract"],
        }

    def _download(self, title: str) -> dict:
        self.sleep(REQUEST_INTERVAL_SECONDS)
        response = self.session.get(
            API_URL,
            params={
                "action": "query",
                "format": "json",
                "formatversion": "2",
                "prop": "extracts|revisions",
                "explaintext": "1",
                "rvprop": "ids",
                "titles": title,
            },
            timeout=30,
        )
        response.raise_for_status()
        data = response.json()
        # MediaWiki reports errors with HTTP 200; caching one would hide the name for good.
        if "error" in data or not data.get("query", {}).get("pages"):
            raise requests.RequestException(f"Unexpected Wiktionary reply for {title!r}: {data}")
        return data


def _sections(extract: str) -> list[tuple[int, str, list[str]]]:
    """Split a plain-text page into (heading level, heading, lines)."""
    sections: list[tuple[int, str, list[str]]] = []
    for line in extract.splitlines():
        match = _HEADING.match(line.strip())
        if match:
            sections.append((len(match.group(1)), match.group(2), []))
        elif sections and line.strip():
            sections[-1][2].append(line.strip())
    return sections


def _entries(extract: str) -> list[tuple[str, list[tuple[int, str, list[str]]]]]:
    """Group sections into entries: one per language, or per numbered etymology.

    A page with "Etymology 1" and "Etymology 2" describes unrelated words, so the origin
    of one must never be attached to the other.
    """
    entries: list[tuple[str, list]] = []
    language = ""
    for level, heading, lines in _sections(extract):
        if level == 2:
            language = heading
            entries.append((language, []))
        elif re.fullmatch(r"Etymology \d+", heading):
            entries.append((language, [(level, "Etymology", lines)]))
        elif entries:
            entries[-1][1].append((level, heading, lines))
    return entries


def extract_facts(page: dict) -> NameFacts:
    """Pull the given-name facts out of a page. `facts` is empty if it has none."""
    title = page["title"]
    url = (
        "https://en.wiktionary.org/w/index.php?title="
        f"{quote(title.replace(' ', '_'))}&oldid={page['revid']}"
    )
    result = NameFacts(title=title, url=url)

    for language, sections in _entries(page["extract"]):
        if language not in LANGUAGES:
            continue
        definitions = [
            line
            for _, heading, lines in sections
            if heading in ("Proper noun", "Name", "Noun")
            for line in lines
            if _GIVEN_NAME.search(line)
        ]
        if not definitions:
            continue
        if any("surname" in line for line in definitions):
            # "transferred from the surname" explains nothing without the surname's origin.
            definitions += [
                line
                for _, heading, lines in sections
                if heading == "Proper noun"
                for line in lines
                if "surname" in line.lower() and line not in definitions
            ]

        etymology = []
        extras = []
        for _, heading, lines in sections:
            lines = [text for text in (_DOUBTED.sub("", line).strip() for line in lines) if text]
            if heading == "Etymology":
                etymology += [t for t in (_PLACEHOLDER.sub("", l).strip() for l in lines) if t]
            elif heading in _KEPT_HEADINGS:
                extras += [f"{heading}: {line}" for line in lines]

        result.facts += [f"[{language}] Definition: {line}" for line in definitions]
        result.facts += [f"[{language}] Etymology: {line}" for line in etymology]
        result.facts += [f"[{language}] {line}" for line in extras]

        for line in definitions + etymology:
            for reference in _REFERENCE.findall(line):
                if reference not in {title, *result.references, *_NOT_REFERENCES}:
                    result.references.append(reference)
        if etymology or any(
            _GIVEN_NAME.search(line) and _ORIGIN.search(line) for line in definitions
        ):
            result.has_origin = True

    return result


def gather_facts(name: str, client: WiktionaryClient, max_pages: int = 4) -> list[NameFacts]:
    """Facts for a name, followed by those of the names it is said to derive from.

    "Niclas" only says it is a variant of Niklas, so the origin is a link or two away.
    Returns an empty list unless the name itself has a given-name entry stating an origin.
    """
    page = client.page(name)
    if page is None:
        return []
    first = extract_facts(page)
    if not first.facts or not first.has_origin:
        return []

    found = [first]
    seen = {name, first.title}
    queue = list(first.references)
    while queue and len(found) < max_pages:
        title = queue.pop(0)
        if title in seen:
            continue
        seen.add(title)
        page = client.page(title)
        if page is None:
            continue
        related = extract_facts(page)
        if related.facts:
            found.append(related)
            queue += related.references
    return found
